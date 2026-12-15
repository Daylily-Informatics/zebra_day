"""TapDB-backed zebra_day clients."""

from __future__ import annotations

import importlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import requires
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import httpx
import yaml
from cli_core_yo.runtime import get_context

from zebra_day import paths as xdg
from zebra_day.fleet_access import policy
from zebra_day.fleet_store import store
from zebra_day.logging_config import get_logger
from zebra_day.printer_protocol import (
    build_zpl,
    discover_printers,
    render_zpl_preview,
    send_zpl_code,
)
from zebra_day.recovery import PrinterRecovery, RecoveryRepository
from zebra_day.settings import ZebraDaySettings

_log = get_logger(__name__)
_write_attribution: ContextVar[Any | None] = ContextVar("zebra_write_attribution", default=None)


_authenticated_roles: ContextVar[tuple[str, ...]] = ContextVar("zebra_roles", default=())


@contextmanager
def attribution_scope(actor, *, roles=()):
    """Bind one verified HTTP or CLI initiator to this execution context."""
    security = _tapdb_import("daylily_tapdb.security_context")
    if not isinstance(actor, security.Attribution) or actor.service_identity != "zebra-day":
        raise ValueError("Zebra Day requires an explicit attribution envelope")
    token = _write_attribution.set(actor)
    role_token = _authenticated_roles.set(tuple(roles) if actor.actor_kind == "human" else ())
    try:
        yield actor
    finally:
        _authenticated_roles.reset(role_token)
        _write_attribution.reset(token)


@contextmanager
def cli_attribution_scope():
    """Read the supplied native CLI envelope once, before any database work."""
    path = get_context().invocation.get("attribution")
    if not isinstance(path, str) or not path.strip():
        raise RuntimeError("Zebra Day CLI database writes require --attribution")
    security = _tapdb_import("daylily_tapdb.security_context")
    actor = security.Attribution(**json.loads(Path(path).read_text(encoding="utf-8")))
    with attribution_scope(actor):
        yield actor


def require_write_attribution() -> None:
    if _write_attribution.get() is None:
        raise RuntimeError("Zebra Day TapDB write requires explicit invocation attribution")


LAB_TEMPLATE_CODE = "fleet/lab/generic/1.0/"
PRINTER_TEMPLATE_CODE = "fleet/printer/generic/1.0/"
LABEL_PROFILE_TEMPLATE_CODE = "labels/profile/generic/1.0/"
LABEL_TEMPLATE_TEMPLATE_CODE = "labels/template/generic/1.0/"
OBSERVATION_TEMPLATE_CODE = "fleet/printer-observation/generic/1.0/"
DRIFT_TEMPLATE_CODE = "fleet/metadata-drift/generic/1.0/"
PRINT_JOB_TEMPLATE_CODE = "printing/print-job/generic/1.0/"
ZEBRA_DAY_TYPE_CATEGORIES = {
    "lab": "fleet",
    "printer": "fleet",
    "printer-observation": "fleet",
    "metadata-drift": "fleet",
    "profile": "labels",
    "template": "labels",
    "print-job": "printing",
}


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _stable_name(lab: str, printer_id: str) -> str:
    return f"{lab}/{printer_id}"


def _timestamp_slug() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _declared_dependency_version(dependency_name: str) -> str:
    for dependency in requires("zebra-day") or []:
        name, separator, pin = dependency.partition("==")
        if separator and name.partition("[")[0] == dependency_name:
            return pin
    raise RuntimeError(f"Missing pinned dependency: {dependency_name}")


_DAYLILY_TAPDB_VERSION = _declared_dependency_version("daylily-tapdb")


def _tapdb_import(module_name: str):
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise ImportError(
            f"daylily-tapdb=={_DAYLILY_TAPDB_VERSION} is required for this zebra_day installation"
        ) from exc


def _public_printer_payload(record: PrinterRecord) -> dict[str, Any]:
    payload = record.to_payload()
    payload["printer_euid"] = _clean(payload.pop("euid", ""))
    payload.pop("printer_id", None)
    return payload


def _with_printer_euid(
    payload: dict[str, Any], printer_euid: str, record_revision: int | None = None
) -> dict[str, Any]:
    normalized = dict(payload)
    normalized["printer_euid"] = _clean(printer_euid)
    if record_revision is not None:
        normalized["record_revision"] = record_revision
    return normalized


@dataclass
class PrinterRecord:
    printer_id: str
    lab: str
    ip_address: str
    printer_name: str = ""
    lab_location: str = ""
    manufacturer: str = "zebra"
    model: str = ""
    serial: str = ""
    label_profiles: list[str] | None = None
    default_label_profile: str = ""
    print_method: str = "socket"
    notes: str = ""
    lsmc_euid: str = ""
    state: str = "Unknown"
    status: str = "active"
    discovery_source: str = ""
    device_manifest: dict[str, Any] | None = None
    euid: str = ""
    record_revision: int | None = None

    @property
    def identity_review(self) -> str:
        return str((self.device_manifest or {}).get("identity_review") or "")

    def to_payload(self) -> dict[str, Any]:
        return {
            "printer_id": self.printer_id,
            "lab": self.lab,
            "ip_address": self.ip_address,
            "printer_name": self.printer_name,
            "lab_location": self.lab_location,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "serial": self.serial,
            "label_profiles": list(self.label_profiles or []),
            "default_label_profile": self.default_label_profile,
            "print_method": self.print_method,
            "notes": self.notes,
            "lsmc_euid": self.lsmc_euid,
            "state": self.state,
            "status": self.status,
            "discovery_source": self.discovery_source,
            "device_manifest": dict(self.device_manifest or {}),
            "euid": self.euid,
            "record_revision": self.record_revision,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> PrinterRecord:
        printer_id = _clean(payload.get("printer_id"))
        printer_euid = _clean(payload.get("printer_euid"))
        if not printer_euid:
            raise ValueError("printer_euid is required")
        return cls(
            printer_id=printer_id,
            lab=_clean(payload.get("lab")),
            ip_address=_clean(payload.get("ip_address")),
            printer_name=_clean(payload.get("printer_name")),
            lab_location=_clean(payload.get("lab_location")),
            manufacturer=_clean(payload.get("manufacturer") or "zebra"),
            model=_clean(payload.get("model")),
            serial=_clean(payload.get("serial")),
            label_profiles=list(payload.get("label_profiles") or []),
            default_label_profile=_clean(payload.get("default_label_profile")),
            print_method=_clean(payload.get("print_method") or "socket"),
            notes=_clean(payload.get("notes")),
            lsmc_euid=_clean(payload.get("lsmc_euid")),
            state=_clean(payload.get("state") or "Unknown"),
            status=_clean(payload.get("status") or "active"),
            discovery_source=_clean(payload.get("discovery_source")),
            device_manifest=dict(payload.get("device_manifest") or {}),
            euid=printer_euid,
            record_revision=payload.get("record_revision"),
        )


class FleetRepository(Protocol):
    def list_labs(self) -> list[str]: ...
    def upsert_lab(
        self,
        lab: str,
        payload: dict[str, Any] | None = None,
        *,
        expected_revision: int | None = None,
    ) -> dict[str, Any]: ...
    def list_printers(self, lab: str | None = None) -> list[PrinterRecord]: ...
    def get_printer(self, lab: str, printer_id: str) -> PrinterRecord | None: ...
    def get_printer_by_euid(self, printer_euid: str) -> PrinterRecord | None: ...
    def upsert_printer(self, printer: PrinterRecord) -> PrinterRecord: ...
    def reconcile_discovery(self, lab: str, payload: dict) -> PrinterRecord: ...
    def retain_observation(
        self, printer: PrinterRecord, observation: dict, *, capture: bool
    ) -> dict: ...
    def recovery_card_records(
        self, lab: str, printer_euid: str | None = None
    ) -> list[tuple[PrinterRecord, str | None]]: ...
    def configurations(self, lab: str, printer_euid: str) -> list[dict]: ...
    def configuration(self, lab: str, printer_euid: str, snapshot: str) -> dict: ...
    def claim_control(
        self,
        printer: PrinterRecord,
        request_id: str,
        action: str,
        snapshot: str | None,
        *,
        metadata: dict | None = None,
    ) -> tuple: ...
    def finish_control(
        self, printer: PrinterRecord, request_id: str, state: str, detail: str
    ) -> dict: ...
    def list_templates(self) -> list[dict[str, Any]]: ...
    def get_template(self, template_name: str) -> dict[str, Any] | None: ...
    def upsert_template(
        self,
        template_name: str,
        zpl_content: str,
        source: str = "package",
        expected_revision: int | None = None,
    ) -> None: ...
    def list_label_profiles(self) -> list[dict[str, Any]]: ...
    def upsert_label_profile(
        self, profile_name: str, payload: dict[str, Any], *, expected_revision: int | None = None
    ) -> None: ...
    def get_label_profile(self, profile_name: str) -> dict[str, Any] | None: ...
    def record_observation(self, payload: dict[str, Any]) -> None: ...
    def record_drift(self, payload: dict[str, Any]) -> None: ...
    def create_print_job(self, payload: dict[str, Any]) -> None: ...
    def claim_print_job(self, request_id: str, payload: dict[str, Any]) -> tuple[bool, dict]: ...
    def get_print_job(self, request_id: str) -> dict | None: ...
    def finish_print_job(self, request_id: str, payload: dict[str, Any]) -> dict: ...


class TapDBFleetRepository(RecoveryRepository):
    """TapDB-backed fleet repository."""

    def __init__(self, settings: ZebraDaySettings) -> None:
        self.settings = settings
        if not settings.tapdb_config_path.exists():
            raise FileNotFoundError(f"TapDB config not found: {settings.tapdb_config_path}")
        self._connection = self._build_connection()
        self._tapdb = _tapdb_import("daylily_tapdb")
        self._template_manager = self._tapdb.TemplateManager()
        self._instance_factory = _tapdb_import("daylily_tapdb.factory").InstanceFactory(
            self._template_manager, domain_code=self.settings.tapdb_domain_code
        )
        self._generic_instance = _tapdb_import("daylily_tapdb.models.instance").generic_instance

    def close(self) -> None:
        self._connection.close()

    def _build_connection(self):
        from daylily_tapdb.performance import runtime_options

        tapdb_mod = _tapdb_import("daylily_tapdb")
        db_config_mod = _tapdb_import("daylily_tapdb.cli.db_config")
        cfg = db_config_mod.get_db_config(
            config_path=str(self.settings.tapdb_config_path),
            client_id=self.settings.tapdb_client_id,
            database_name=self.settings.tapdb_database_name,
        )
        root = yaml.safe_load(self.settings.tapdb_config_path.read_text(encoding="utf-8"))
        target = root.get("target") if isinstance(root, dict) else None
        required_policy = ("tenant_id", "additional_tenant_ids", "allow_global_claims")
        if not isinstance(target, dict) or any(key not in target for key in required_policy):
            raise RuntimeError(
                "Zebra Day TapDB target must explicitly declare tenant_id, "
                "additional_tenant_ids, and allow_global_claims"
            )
        if cfg["domain_code"] != self.settings.tapdb_domain_code:
            raise RuntimeError("Zebra Day TapDB target domain does not match service settings")
        if cfg["owner_repo_name"] != self.settings.tapdb_owner_repo_name:
            raise RuntimeError("Zebra Day TapDB target owner does not match service settings")
        self.database_identity = (cfg["database"], cfg["user"])
        db_hostname = f"{cfg['host']}:{cfg['port']}"
        connection_engine_type = str(cfg["engine_type"])
        region = str(cfg.get("region") or "").strip()
        if connection_engine_type == "aurora" and not region:
            raise RuntimeError("TapDB Aurora config is missing region")
        iam_auth = str(cfg.get("iam_auth") or "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        return tapdb_mod.TAPDBConnection(
            app_username=self.settings.tapdb_client_id,
            db_hostname=db_hostname,
            db_hostaddr=str(cfg.get("hostaddr") or "").strip() or None,
            db_user=cfg["user"],
            db_pass=cfg["password"],
            db_name=cfg["database"],
            schema_name=cfg["schema_name"],
            pool_size=4,
            max_overflow=0,
            echo_sql=False,
            engine_type=connection_engine_type,
            region=region,
            iam_auth=iam_auth,
            aws_profile=cfg.get("aws_profile") or None,
            sslrootcert=cfg.get("sslrootcert") or None,
            server_port=int(cfg["server_port"]) if "server_port" in cfg else None,
            secret_arn=str(cfg.get("secret_arn") or "").strip() or None,
            domain_code=self.settings.tapdb_domain_code,
            owner_repo_name=self.settings.tapdb_owner_repo_name,
            issuance_profile=cfg["issuance_profile"],
            config_identity=str(cfg["config_path"]),
            tenant_id=str(cfg["tenant_id"] or "") or None,
            additional_tenant_ids=tuple(cfg["additional_tenant_ids"]),
            allow_global_rows=cfg["allow_global_claims"],
            **runtime_options(cfg),
        )

    @contextmanager
    def _session(self, *, commit: bool):
        security = _tapdb_import("daylily_tapdb.security_context")
        actor = _write_attribution.get()
        if commit and actor is None:
            raise RuntimeError("Zebra Day TapDB write requires explicit invocation attribution")
        attribution = replace(actor, operation_id=str(uuid4())) if actor is not None else None
        token = security.set_invocation_attribution(attribution)
        try:
            with self._connection.session_scope(commit=commit) as session:
                yield session
        finally:
            security.reset_invocation_attribution(token)

    def _template_for_code(self, session, code: str):
        template = self._template_manager.get_template(
            session,
            code,
            domain_code=self.settings.tapdb_domain_code,
        )
        if template is None:
            raise RuntimeError(f"TapDB template not seeded: {code}")
        return template

    def _query_instances(self, session, type_name: str):
        category = ZEBRA_DAY_TYPE_CATEGORIES[type_name]
        return (
            session.query(self._generic_instance)
            .filter(
                self._generic_instance.category == category,
                self._generic_instance.type == type_name,
                self._generic_instance.subtype == "generic",
                self._generic_instance.is_deleted.is_(False),
            )
            .all()
        )

    def _upsert_instance(
        self,
        *,
        template_code: str,
        subtype: str,
        name: str,
        payload: dict[str, Any],
        bstatus: str = "active",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._session(commit=True) as session:
            return self._upsert_in_session(
                session,
                template_code=template_code,
                subtype=subtype,
                name=name,
                payload=payload,
                bstatus=bstatus,
                expected_revision=expected_revision,
            )

    def _upsert_in_session(
        self, session, *, template_code, subtype, name, payload, bstatus, expected_revision
    ) -> dict[str, Any]:
        from daylily_tapdb.revisions import RevisionConflict

        existing = (
            session.query(self._generic_instance)
            .filter(
                self._generic_instance.category == ZEBRA_DAY_TYPE_CATEGORIES[subtype],
                self._generic_instance.type == subtype,
                self._generic_instance.subtype == "generic",
                self._generic_instance.name == name,
                self._generic_instance.is_deleted.is_(False),
            )
            .first()
        )
        if existing is None:
            if expected_revision is not None:
                raise RevisionConflict(
                    f"{subtype} changed since it was read; reread before updating"
                )
            self._template_for_code(session, template_code)
            existing = self._instance_factory.create_instance(
                session=session,
                template_code=template_code,
                name=name,
                properties={
                    key: value for key, value in payload.items() if key != "record_revision"
                },
            )
        elif expected_revision is None:
            raise RevisionConflict(f"existing {subtype} requires its observed record_revision")
        operations = _tapdb_import("daylily_tapdb.services.object_operations")
        revision = expected_revision if expected_revision is not None else existing.record_revision
        stored_payload = {key: value for key, value in payload.items() if key != "record_revision"}
        operations.update_object(
            session,
            operations.ObjectSelector(uid=existing.uid, record_type="instance"),
            {"json_addl": stored_payload, "bstatus": bstatus},
            actor=self.settings.tapdb_client_id,
            dry_run=False,
            expected_revision=revision,
        )

        stored = dict(existing.json_addl or {})
        stored["euid"] = _clean(getattr(existing, "euid", ""))
        stored["record_revision"] = existing.record_revision
        return stored

    def list_labs(self) -> list[str]:
        with self._session(commit=False) as session:
            labs = {
                _clean((item.json_addl or {}).get("lab"))
                for item in self._query_instances(session, "printer")
            }
            labs.update(
                _clean((item.json_addl or {}).get("lab") or getattr(item, "name", ""))
                for item in self._query_instances(session, "lab")
            )
            return sorted(lab for lab in labs if lab)

    def upsert_lab(
        self,
        lab: str,
        payload: dict[str, Any] | None = None,
        *,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        normalized = _clean(lab)
        if not normalized:
            raise ValueError("lab is required")
        body = {
            "lab": normalized,
            "display_name": normalized.replace("-", " ").title(),
            "description": "",
            **(payload or {}),
        }
        body["lab"] = normalized
        return self._upsert_instance(
            template_code=LAB_TEMPLATE_CODE,
            subtype="lab",
            name=normalized,
            payload=body,
            bstatus="active",
            expected_revision=expected_revision,
        )

    def list_printers(self, lab: str | None = None) -> list[PrinterRecord]:
        with self._session(commit=False) as session:
            items: list[PrinterRecord] = []
            for instance in self._query_instances(session, "printer"):
                payload = dict(instance.json_addl or {})
                record = PrinterRecord.from_payload(
                    _with_printer_euid(
                        payload, _clean(getattr(instance, "euid", "")), instance.record_revision
                    )
                )
                if lab is None or record.lab == lab:
                    items.append(record)
            return sorted(items, key=lambda item: (item.lab, item.printer_id))

    def get_printer(self, lab: str, printer_id: str) -> PrinterRecord | None:
        with self._session(commit=False) as session:
            instance = (
                session.query(self._generic_instance)
                .filter(
                    self._generic_instance.category == ZEBRA_DAY_TYPE_CATEGORIES["printer"],
                    self._generic_instance.type == "printer",
                    self._generic_instance.subtype == "generic",
                    self._generic_instance.name == _stable_name(lab, printer_id),
                    self._generic_instance.is_deleted.is_(False),
                )
                .first()
            )
            if instance is None:
                return None
            payload = dict(instance.json_addl or {})
            return PrinterRecord.from_payload(
                _with_printer_euid(
                    payload, _clean(getattr(instance, "euid", "")), instance.record_revision
                )
            )

    def get_printer_by_euid(self, printer_euid: str) -> PrinterRecord | None:
        with self._session(commit=False) as session:
            instance = (
                session.query(self._generic_instance)
                .filter(
                    self._generic_instance.category == ZEBRA_DAY_TYPE_CATEGORIES["printer"],
                    self._generic_instance.type == "printer",
                    self._generic_instance.subtype == "generic",
                    self._generic_instance.euid == printer_euid,
                    self._generic_instance.is_deleted.is_(False),
                )
                .first()
            )
            if instance is None:
                return None
            payload = dict(instance.json_addl or {})
            return PrinterRecord.from_payload(
                _with_printer_euid(
                    payload, _clean(getattr(instance, "euid", "")), instance.record_revision
                )
            )

    def upsert_printer(self, printer: PrinterRecord) -> PrinterRecord:
        payload = printer.to_payload()
        stored = self._upsert_instance(
            template_code=PRINTER_TEMPLATE_CODE,
            subtype="printer",
            name=_stable_name(printer.lab, printer.printer_id),
            payload=payload,
            bstatus=printer.status or "active",
            expected_revision=printer.record_revision,
        )
        return PrinterRecord.from_payload(
            _with_printer_euid(stored, stored.get("euid", ""), stored.get("record_revision"))
        )

    def list_templates(self) -> list[dict[str, Any]]:
        with self._session(commit=False) as session:
            rows: list[dict[str, Any]] = []
            for instance in self._query_instances(session, "template"):
                payload = dict(instance.json_addl or {})
                payload["euid"] = _clean(getattr(instance, "euid", ""))
                payload["record_revision"] = instance.record_revision
                if _clean(payload.get("source")) == "deleted" or not _clean(
                    payload.get("zpl_content")
                ):
                    continue
                rows.append(payload)
            return sorted(rows, key=lambda item: _clean(item.get("template_name")))

    def get_template(self, template_name: str) -> dict[str, Any] | None:
        with self._session(commit=False) as session:
            instance = (
                session.query(self._generic_instance)
                .filter(
                    self._generic_instance.category == ZEBRA_DAY_TYPE_CATEGORIES["template"],
                    self._generic_instance.type == "template",
                    self._generic_instance.subtype == "generic",
                    self._generic_instance.name == template_name,
                    self._generic_instance.is_deleted.is_(False),
                )
                .first()
            )
            if instance is None:
                return None
            payload = dict(instance.json_addl or {})
            payload["euid"] = _clean(getattr(instance, "euid", ""))
            payload["record_revision"] = instance.record_revision
            return payload

    def upsert_template(
        self,
        template_name: str,
        zpl_content: str,
        source: str = "package",
        expected_revision: int | None = None,
    ) -> None:
        self._upsert_instance(
            template_code=LABEL_TEMPLATE_TEMPLATE_CODE,
            subtype="template",
            name=template_name,
            payload={
                "template_name": template_name,
                "zpl_content": zpl_content,
                "source": source,
            },
            expected_revision=expected_revision,
        )

    def list_label_profiles(self) -> list[dict[str, Any]]:
        with self._session(commit=False) as session:
            rows: list[dict[str, Any]] = []
            for instance in self._query_instances(session, "profile"):
                payload = dict(instance.json_addl or {})
                payload["euid"] = _clean(getattr(instance, "euid", ""))
                payload["record_revision"] = instance.record_revision
                rows.append(payload)
            return sorted(rows, key=lambda item: _clean(item.get("profile_name")))

    def upsert_label_profile(
        self, profile_name: str, payload: dict[str, Any], *, expected_revision: int | None = None
    ) -> None:
        full_payload = dict(payload)
        full_payload.pop("record_revision", None)
        provided_name = _clean(full_payload.get("profile_name"))
        if provided_name and provided_name != profile_name:
            raise ValueError("label profile payload profile_name must match request profile_name")
        full_payload["profile_name"] = profile_name
        self._upsert_instance(
            template_code=LABEL_PROFILE_TEMPLATE_CODE,
            subtype="profile",
            name=profile_name,
            payload=full_payload,
            expected_revision=expected_revision,
        )

    def get_label_profile(self, profile_name: str) -> dict[str, Any] | None:
        with self._session(commit=False) as session:
            instance = (
                session.query(self._generic_instance)
                .filter(
                    self._generic_instance.category == ZEBRA_DAY_TYPE_CATEGORIES["profile"],
                    self._generic_instance.type == "profile",
                    self._generic_instance.subtype == "generic",
                    self._generic_instance.name == profile_name,
                    self._generic_instance.is_deleted.is_(False),
                )
                .first()
            )
            if instance is None:
                return None
            payload = dict(instance.json_addl or {})
            payload["euid"] = _clean(getattr(instance, "euid", ""))
            payload["record_revision"] = instance.record_revision
            return payload

    def record_observation(self, payload: dict[str, Any]) -> None:
        name = (
            f"{_clean(payload.get('lab'))}/{_clean(payload.get('printer_id'))}/{_timestamp_slug()}"
        )
        self._upsert_instance(
            template_code=OBSERVATION_TEMPLATE_CODE,
            subtype="printer-observation",
            name=name,
            payload=dict(payload),
        )

    def record_drift(self, payload: dict[str, Any]) -> None:
        name = (
            f"{_clean(payload.get('lab'))}/"
            f"{_clean(payload.get('printer_id'))}/drift/{_timestamp_slug()}"
        )
        self._upsert_instance(
            template_code=DRIFT_TEMPLATE_CODE,
            subtype="metadata-drift",
            name=name,
            payload=dict(payload),
        )

    def create_print_job(self, payload: dict[str, Any]) -> None:
        job_id = _clean(payload.get("job_id")) or _timestamp_slug()
        self._upsert_instance(
            template_code=PRINT_JOB_TEMPLATE_CODE,
            subtype="print-job",
            name=job_id,
            payload=dict(payload),
            bstatus=_clean(payload.get("status") or "submitted"),
        )

    @staticmethod
    def _job_properties(metadata):
        # TapDB wraps identity claims. Zebra's direct print records use the root.
        return metadata["properties"] if "identity_claim" in metadata else metadata

    @classmethod
    def _job_value(cls, row):
        return {
            **cls._job_properties(row.json_addl),
            "job_id": row.name,
            "job_euid": row.euid,
            "record_revision": row.record_revision,
        }

    def claim_print_job(self, request_id, payload):
        from uuid import UUID

        from daylily_tapdb.factory.instance import IdentityClaimOutcome, IdentityScope

        tenant = self._connection.tenant_id
        with self._session(commit=True) as session:
            claim = self._instance_factory.claim_instance_by_identity(
                session,
                template_code=PRINT_JOB_TEMPLATE_CODE,
                identity_key="print-request:" + request_id,
                name=request_id,
                scope=IdentityScope.TENANT if tenant else IdentityScope.GLOBAL,
                tenant_id=UUID(str(tenant)) if tenant else None,
                properties=payload,
            )
            created = claim.outcome == IdentityClaimOutcome.CREATED
            if created:
                from zebra_day.fleet_store import Store

                db = Store(self, session)
                db.link(db.lab(payload["lab"]), claim.instance, "submitted_job")
                db.link(
                    db.by_id("printer", payload["printer_euid"]), claim.instance, "received_job"
                )
                if version := payload.get("version"):
                    db.link(
                        db.by_id("activation", version["activation"]),
                        claim.instance,
                        "printed_using",
                    )
                    db.link(db.by_id("edition", version["version"]), claim.instance, "rendered_job")
            return created, self._job_value(claim.instance)

    def _print_job_row(self, session, request_id):
        model = self._generic_instance
        return (
            session.query(model)
            .filter(
                model.category == "printing",
                model.type == "print-job",
                model.subtype == "generic",
                model.name == request_id,
                model.is_deleted.is_(False),
            )
            .one_or_none()
        )

    def get_print_job(self, request_id):
        with self._session(commit=False) as session:
            row = self._print_job_row(session, request_id)
            return self._job_value(row) if row is not None else None

    def finish_print_job(self, request_id, payload):
        operations = _tapdb_import("daylily_tapdb.services.object_operations")
        with self._session(commit=True) as session:
            row = self._print_job_row(session, request_id)
            if row is None:
                raise KeyError(f"Print job not found: {request_id}")
            metadata = deepcopy(row.json_addl)
            properties = self._job_properties(metadata)
            properties["status"] = payload["status"]
            if "rendered_zpl" in payload:
                properties["rendered_zpl"] = payload["rendered_zpl"]
            operations.update_object(
                session,
                operations.ObjectSelector(uid=row.uid, record_type="instance"),
                {"json_addl": metadata, "bstatus": payload["status"]},
                actor=self.settings.tapdb_client_id,
                dry_run=False,
                expected_revision=payload["record_revision"],
            )
            return self._job_value(row)


class ZebraDayClient(PrinterRecovery):
    """Direct TapDB client used by the zebra_day service and admin tooling."""

    def __init__(
        self,
        settings: ZebraDaySettings | None = None,
        repository: FleetRepository | None = None,
    ) -> None:
        self.settings = settings or ZebraDaySettings.from_context()
        self._owned_repository: TapDBFleetRepository | None = None
        self.repository: FleetRepository | TapDBFleetRepository
        if repository is None:
            self._owned_repository = TapDBFleetRepository(self.settings)
            self.repository = self._owned_repository
        else:
            self.repository = repository

    def close(self) -> None:
        """Release the engine created for this client. Injected repositories stay caller-owned."""
        if self._owned_repository is not None:
            self._owned_repository.close()

    @classmethod
    def from_context(
        cls,
        deployment: str | None = None,
        repository: FleetRepository | None = None,
    ) -> ZebraDayClient:
        return cls(settings=ZebraDaySettings.from_context(deployment), repository=repository)

    def list_labs(self) -> list[str]:
        allowed = policy(self).visible()
        return [code for code in self.repository.list_labs() if code in allowed]

    def create_lab(
        self,
        lab: str,
        *,
        display_name: str = "",
        description: str = "",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        normalized = _clean(lab)
        if not normalized:
            raise ValueError("lab is required")
        payload = {
            "display_name": _clean(display_name) or normalized.replace("-", " ").title(),
            "description": _clean(description),
        }
        policy(self).require(normalized, "manage")
        return self.repository.upsert_lab(normalized, payload, expected_revision=expected_revision)

    def list_printers(self, lab: str | None = None) -> list[PrinterRecord]:
        access = policy(self)
        if lab is None:
            allowed = access.visible()
            return [p for p in self.repository.list_printers() if p.lab in allowed]
        access.require(lab, "view")
        with store(self) as db:
            granted = db.grants(lab, "printer")
        homes = access.organization(lab)
        return [
            p
            for p in self.repository.list_printers()
            if p.lab == lab or (p.lab in homes and p.euid in granted and p.status == "active")
        ]

    def get_printer(self, printer_euid: str, lab: str | None = None) -> PrinterRecord | None:
        candidate = self.repository.get_printer_by_euid(printer_euid)
        if candidate is None:
            return None
        access = policy(self)
        access.require(lab or candidate.lab, "view")
        if lab is not None and candidate.lab != lab:
            if candidate.lab not in access.organization(lab) or candidate.status != "active":
                return None
            with store(self) as db:
                if candidate.euid not in db.grants(lab, "printer"):
                    return None
        return candidate

    def _existing_write(self):
        access = policy(self)
        self._existing_library("design")
        for code, scope in access.fleet.labs.items():
            if scope.library == "existing":
                access.require(code, "activate")

    def _existing_library(self, permission="view"):
        access = policy(self)
        if not any(access.fleet.labs[x].library == "existing" for x in access.visible(permission)):
            raise PermissionError("Select a lab with access to the original template library")

    def list_template_records(self) -> list[dict[str, Any]]:
        self._existing_library()
        return self.repository.list_templates()

    def list_templates(self) -> list[str]:
        return sorted(_clean(item.get("template_name")) for item in self.list_template_records())

    def get_template(self, template_name: str) -> dict[str, Any] | None:
        self._existing_library()
        return self.repository.get_template(template_name)

    def save_template(
        self,
        template_name: str,
        zpl_content: str,
        *,
        source: str = "user",
        expected_revision: int | None = None,
    ) -> None:
        self._existing_write()
        self.repository.upsert_template(
            template_name, zpl_content, source=source, expected_revision=expected_revision
        )

    def delete_template(self, template_name: str, *, expected_revision: int | None = None) -> None:
        self._existing_write()
        existing = self.repository.get_template(template_name)
        if existing is None or _clean(existing.get("source")) == "deleted":
            raise KeyError(f"Template not found: {template_name}")
        self.repository.upsert_template(
            template_name, "", source="deleted", expected_revision=expected_revision
        )

    def list_label_profiles(self) -> list[dict[str, Any]]:
        self._existing_library()
        return self.repository.list_label_profiles()

    def get_label_profile(self, profile_name: str) -> dict[str, Any] | None:
        self._existing_library()
        return self.repository.get_label_profile(profile_name)

    def _resolve_template_name(self, profile_or_template: str) -> tuple[str, dict[str, Any] | None]:
        profile = self.repository.get_label_profile(profile_or_template)
        if profile is None:
            return profile_or_template, None
        template_name = _clean(profile.get("template_name")) or profile_or_template
        return template_name, profile

    def build_label(
        self,
        *,
        template: str | None = None,
        zpl_content: str | None = None,
        **fields: str,
    ) -> tuple[str, str]:
        if zpl_content:
            return zpl_content, _clean(template)

        template_key = _clean(template)
        if not template_key:
            raise ValueError("A template name or raw zpl_content is required")

        template_name, _profile = self._resolve_template_name(template_key)
        self._existing_library()
        template_record = self.repository.get_template(template_name)
        if template_record is None or _clean(template_record.get("source")) == "deleted":
            raise KeyError(f"Template not found: {template_name}")
        zpl_string = build_zpl(
            _clean(template_record.get("zpl_content")),
            template_name=template_key,
            **fields,
        )
        return zpl_string, template_name

    def resolve_print_request(
        self,
        *,
        lab: str,
        printer_euid: str,
        label_zpl_style: str | None = None,
        zpl_content: str | None = None,
        copies: int = 1,
        **fields: str,
    ) -> dict[str, Any]:
        access = policy(self)
        scope = access.require(lab, "print")
        if zpl_content:
            access.require(lab, "raw")
        printer_record = self.get_printer(printer_euid, lab=lab)
        if printer_record is None:
            raise KeyError(f"Printer not found: {lab}/{printer_euid}")

        if printer_record.identity_review or not printer_record.serial:
            raise ValueError("Resolve the printer identity in Discovery before printing")
        if printer_record.status != "active" or printer_record.print_method != "socket":
            raise ValueError("Select an active network printer")
        resolved_style = _clean(label_zpl_style) or _clean(printer_record.default_label_profile)
        if not resolved_style and not zpl_content:
            raise KeyError(f"No label profile configured for printer: {lab}/{printer_record}")

        version = None
        if not zpl_content and scope.library == "versioned":
            from zebra_day.label_library import resolve
            from zebra_day.monitoring import latest

            observation = latest(self, printer_record)
            density = observation["identity"].get("dots_per_mm")
            zpl_string, version = resolve(self, lab, resolved_style, density, fields)
            template_name = version["name"]
            width = observation["media"].get("configured_print_width_dots")
            if width and round(version["width"] * density) > width:
                raise ValueError("Artwork exceeds the reported print width")
        else:
            zpl_string, template_name = self.build_label(
                template=resolved_style or None, zpl_content=zpl_content, **fields
            )
        return {
            "version": version,
            "lab": lab,
            "printer_id": printer_record.printer_id,
            "printer_euid": printer_record.euid,
            "printer_ip": printer_record.ip_address,
            "printer": _public_printer_payload(printer_record),
            "template_name": template_name if not zpl_content else "",
            "label_style": resolved_style if not zpl_content else "",
            "zpl_content": zpl_string,
            "copies": int(copies),
        }

    def render_label(
        self,
        *,
        template: str | None = None,
        zpl_content: str | None = None,
        **fields: str,
    ) -> tuple[str, str]:
        zpl_string, template_name = self.build_label(
            template=template,
            zpl_content=zpl_content,
            **fields,
        )
        png_filename = f"zpl_render_{template_name or 'custom'}_{_timestamp_slug()}.png"
        png_path = xdg.get_generated_files_dir() / png_filename
        render_zpl_preview(zpl_string, png_path)
        return zpl_string, f"/generated/{png_filename}"

    def print_label(
        self,
        *,
        lab: str,
        printer_euid: str,
        label_zpl_style: str | None = None,
        zpl_content: str | None = None,
        copies: int = 1,
        client_ip: str = "unknown",
        **fields: str,
    ) -> str:
        job = self.tracked_print_job(
            str(uuid4()),
            lab=lab,
            printer_euid=printer_euid,
            label_zpl_style=label_zpl_style,
            zpl_content=zpl_content,
            copies=copies,
            client_ip=client_ip,
            **fields,
        )
        if job["status"] != "submitted":
            raise RuntimeError(f"Print request {job['job_id']} ended with {job['status']}")
        return str(job["rendered_zpl"])

    def submit_print_job(self, **kwargs: Any) -> str:
        return self.print_label(**kwargs)

    def tracked_print_job(
        self,
        request_id,
        *,
        lab,
        printer_euid,
        label_zpl_style,
        zpl_content,
        copies,
        client_ip,
        private_label_key=None,
        media_observed=False,
        preview=None,
        **fields,
    ):
        from daylily_tapdb.revisions import RevisionConflict

        require_write_attribution()
        policy(self).require(lab, "print")
        if zpl_content:
            policy(self).require(lab, "raw")
        intent = {
            "lab": lab,
            "printer_euid": printer_euid,
            "label_zpl_style": label_zpl_style,
            "zpl_content": zpl_content,
            "copies": copies,
            "fields": fields,
        }
        preview_fields = ("printer_euid", "printer_ip", "version", "zpl_content", "copies")
        if preview is not None:
            intent["preview"] = {k: preview.get(k) for k in preview_fields}
        if private_label_key:
            intent["private_label_key"] = private_label_key
        retained = self.repository.get_print_job(request_id)
        if retained is not None:
            if retained.get("intent") != intent:
                raise RevisionConflict("Print request ID belongs to a different label")
            return retained
        resolved = self.resolve_print_request(
            lab=lab,
            printer_euid=printer_euid,
            label_zpl_style=label_zpl_style,
            zpl_content=zpl_content,
            copies=copies,
            **fields,
        )
        if preview is not None:
            fields_changed = {
                "printer_euid": "printer",
                "printer_ip": "address",
                "version": "version",
                "zpl_content": "label content",
                "copies": "copy count",
            }
            changed = [fields_changed[k] for k in preview_fields if preview.get(k) != resolved[k]]
            if changed:
                raise RevisionConflict(f"Changed {', '.join(changed)}. Preview the job again.")
        created, job = self.repository.claim_print_job(
            request_id,
            {
                "version": resolved["version"],
                "submitted_by": policy(self).key,
                "intent": intent,
                "status": "dispatch_pending",
                "lab": lab,
                "printer_euid": printer_euid,
                "printer_id": resolved.get("printer_id", ""),
                "template": resolved.get("template_name") or "",
                "client_ip": client_ip,
                "copies": copies,
                "submitted_at": _utcnow(),
            },
        )
        if job.get("intent") != intent:
            raise RevisionConflict("Print request ID belongs to a different label")
        if not created:
            return job
        if not media_observed:
            try:
                observation = self.observe_for_print(lab, printer_euid)
                if resolved["version"] and (
                    not observation
                    or observation["identity"]["dots_per_mm"] != resolved["version"]["density"]
                ):
                    raise ValueError("Printhead density changed after preview")
            except Exception:
                # No socket write has begun. A failed read or observation save must
                # settle this claim without replaying it, even on a repeat request.
                _log.exception(
                    "Printer observation failed before dispatch for %s/%s", lab, printer_euid
                )
                job["status"] = "not_sent"
                return self.repository.finish_print_job(request_id, job)
        try:
            for _ in range(copies):
                send_zpl_code(resolved["zpl_content"], resolved["printer_ip"])
        except Exception:
            job["status"] = "dispatch_unknown"
        else:
            job["status"] = "submitted"
            job["rendered_zpl"] = resolved["zpl_content"]
        return self.repository.finish_print_job(request_id, job)

    def discover_printers(
        self,
        *,
        ip_stub: str,
        lab: str,
        scan_http_port: int | None = None,
        scan_wait: float | None = None,
        progress_callback=None,
    ) -> list[PrinterRecord]:
        require_write_attribution()
        if lab not in self.list_labs():
            raise KeyError(f"Lab '{lab}' not found. Create the lab before scanning printers.")
        resolved_scan_wait = (
            float(scan_wait) if scan_wait is not None else self.settings.default_scan_wait_seconds
        )
        from zebra_day.discovery import register_replies
        from zebra_day.fleet_access import policy

        access = policy(self)
        access.require(lab, "manage")
        access.check_range(lab, ip_stub, scan_http_port)
        replies = discover_printers(
            ip_stub=ip_stub,
            scan_wait=resolved_scan_wait,
            scan_http_port=scan_http_port,
            progress_callback=progress_callback,
        )
        found = []
        for outcome, stored in register_replies(self, lab, replies, scope=access.organization(lab)):
            if stored:
                found.append(stored)
            elif progress_callback:
                progress_callback({"kind": "registration", **outcome})
            elif outcome["outcome"] in {"conflict", "save_failed"}:
                raise ValueError(outcome["reason"])
        if progress_callback:
            progress_callback(
                {"kind": "done", "checked": 254, "total": 254, "registered": len(found)}
            )
        return found

    def sync_printer_metadata(self, printer_euid: str, lab: str) -> PrinterRecord:
        from zebra_day.monitoring import refresh

        device = self._registered_device(lab, printer_euid)
        result = refresh(self, device)
        if result["state"] != "updated":
            raise RuntimeError(
                f"Printer sync {result['state']}. Next eligible {result.get('next', 'unknown')}"
            )
        return self._registered_device(lab, printer_euid)

    def update_printer_metadata(
        self, lab: str, printer_euid: str, *, expected_revision: int, **changes: Any
    ) -> PrinterRecord:
        from daylily_tapdb.revisions import RevisionConflict

        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 0
        ):
            raise RevisionConflict("printer metadata requires an observed expected_revision")
        printer = self.repository.get_printer_by_euid(printer_euid)
        if printer is None:
            raise KeyError(f"Printer not found: {lab}/{printer_euid}")
        if printer.lab != lab:
            raise KeyError(f"Printer not found: {lab}/{printer_euid}")
        policy(self).require(lab, "manage")
        if (
            changes.get("status") == "active"
            and printer.status != "active"
            and (printer.identity_review or not printer.serial or printer.discovery_source != "zpl")
        ):
            raise ValueError("Activate only serial-verified drafts")
        if "status" in changes and changes["status"] not in {"active", "draft", "inactive"}:
            raise ValueError("Invalid printer status")
        editable = {
            "printer_name",
            "lab_location",
            "manufacturer",
            "label_profiles",
            "default_label_profile",
            "print_method",
            "notes",
            "lsmc_euid",
            "state",
            "status",
        }
        reserved = changes.keys() - editable
        if reserved:
            raise ValueError(
                "Hardware identity and address come from discovery. "
                "Unsupported metadata fields: " + ", ".join(sorted(reserved))
            )
        payload = printer.to_payload()
        payload.update({key: value for key, value in changes.items() if value is not None})
        payload["printer_euid"] = _clean(payload.get("euid", ""))
        payload["record_revision"] = expected_revision
        return self.repository.upsert_printer(PrinterRecord.from_payload(payload))

    def runtime_summary(self) -> dict[str, Any]:
        return {
            "deployment_code": self.settings.deployment_code,
            "tapdb_client_id": self.settings.tapdb_client_id,
            "tapdb_owner_repo_name": self.settings.tapdb_owner_repo_name,
            "tapdb_domain_code": self.settings.tapdb_domain_code,
            "tapdb_database_name": self.settings.tapdb_database_name,
            "tapdb_target": "target",
            "tapdb_config_path": str(self.settings.tapdb_config_path),
            "tapdb_domain_registry_path": str(self.settings.tapdb_domain_registry_path),
            "tapdb_prefix_ownership_registry_path": str(
                self.settings.tapdb_prefix_ownership_registry_path
            ),
            "lab_count": len(self.list_labs()),
            "printer_count": len(self.list_printers()),
            "template_count": len(self.list_templates()),
            "label_profile_count": len(self.list_label_profiles()),
        }


class ZebraDayApiClient:
    """Remote API client for downstream consumers of shared zebra_day state."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        verify_ssl: bool = True,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        headers = {"accept": "application/json"}
        if api_key:
            headers["authorization"] = f"Bearer {api_key}"
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(
            base_url=self.base_url,
            verify=verify_ssl,
            headers=headers,
            follow_redirects=True,
            timeout=30.0,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ZebraDayApiClient:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def list_labs(self) -> list[str]:
        return list(self._json("GET", "/api/v1/labs"))

    def create_lab(
        self, lab: str, *, display_name: str = "", description: str = ""
    ) -> dict[str, Any]:
        return dict(
            self._json(
                "POST",
                "/api/v1/labs",
                json={
                    "lab": lab,
                    "display_name": display_name,
                    "description": description,
                },
            )
        )

    def list_printers(
        self, lab: str | None = None, *, serial: str | None = None, model: str | None = None
    ) -> list[PrinterRecord]:
        if lab is None:
            return [
                printer
                for name in self.list_labs()
                for printer in self.list_printers(name, serial=serial, model=model)
            ]
        params = {k: v for k, v in {"serial": serial, "model": model}.items() if v}
        rows = self._json("GET", f"/api/v1/labs/{lab}/printers", params=params)
        return [PrinterRecord.from_payload(item) for item in rows]

    def get_printer(self, printer_euid: str, lab: str) -> PrinterRecord:
        payload = self._json("GET", f"/api/v1/labs/{lab}/printers/{printer_euid}")
        return PrinterRecord.from_payload(payload)

    def observe_printer(self, lab: str, printer_euid: str, *, capture: bool = False) -> dict:
        path = "configurations" if capture else "media"
        return dict(self._json("POST", f"/api/v1/labs/{lab}/printers/{printer_euid}/{path}"))

    def configurations(self, lab: str, printer_euid: str) -> list[dict]:
        return list(self._json("GET", f"/api/v1/labs/{lab}/printers/{printer_euid}/configurations"))

    def compare_configuration(self, lab: str, printer_euid: str, configuration_euid: str) -> dict:
        return dict(
            self._json(
                "POST",
                f"/api/v1/labs/{lab}/printers/{printer_euid}/configurations/{configuration_euid}/compare",
            )
        )

    def operate_printer(
        self,
        lab: str,
        printer_euid: str,
        action: str,
        request_id,
        configuration_euid: str | None = None,
    ) -> dict:
        return dict(
            self._json(
                "POST",
                f"/api/v1/labs/{lab}/printers/{printer_euid}/operations",
                json={
                    "action": action,
                    "request_id": str(request_id),
                    "configuration_euid": configuration_euid,
                },
            )
        )

    def update_printer_metadata(
        self, lab: str, printer_euid: str, *, expected_revision: int, **changes: Any
    ) -> PrinterRecord:
        payload = {"expected_revision": expected_revision, **changes}
        result = self._json("PATCH", f"/api/v1/labs/{lab}/printers/{printer_euid}", json=payload)
        return PrinterRecord.from_payload(result)

    def list_templates(self) -> list[str]:
        return list(self._json("GET", "/api/v1/templates"))

    def get_template(self, template_name: str) -> dict[str, Any]:
        payload = self._json("GET", f"/api/v1/templates/{template_name}")
        return dict(payload)

    def list_label_profiles(self) -> list[dict[str, Any]]:
        payload = self._json("GET", "/api/v1/label-profiles")
        return [dict(item) for item in payload]

    def get_label_profile(self, profile_name: str) -> dict[str, Any]:
        payload = self._json("GET", f"/api/v1/label-profiles/{profile_name}")
        return dict(payload)

    def render_label(
        self,
        *,
        template: str | None = None,
        zpl_content: str | None = None,
        **fields: str,
    ) -> dict[str, Any]:
        payload = {"template": template, "zpl_content": zpl_content, **fields}
        return dict(self._json("POST", "/api/v1/render", json=payload))

    def resolve_print_request(
        self,
        *,
        lab: str,
        printer_euid: str,
        label_zpl_style: str | None = None,
        zpl_content: str | None = None,
        copies: int = 1,
        **fields: str,
    ) -> dict[str, Any]:
        payload = {
            "lab": lab,
            "printer_euid": printer_euid,
            "label_zpl_style": label_zpl_style,
            "zpl_content": zpl_content,
            "copies": copies,
            **fields,
        }
        return dict(self._json("POST", "/api/v1/print/resolve", json=payload))

    def print_label(
        self,
        *,
        lab: str,
        printer_euid: str,
        label_zpl_style: str | None = None,
        zpl_content: str | None = None,
        copies: int = 1,
        **fields: str,
    ) -> str:
        resolved = self.resolve_print_request(
            lab=lab,
            printer_euid=printer_euid,
            label_zpl_style=label_zpl_style,
            zpl_content=zpl_content,
            copies=copies,
            **fields,
        )
        for _ in range(int(resolved.get("copies") or copies or 1)):
            send_zpl_code(str(resolved["zpl_content"]), str(resolved["printer_ip"]))
        return str(resolved["zpl_content"])

    def submit_print_job(
        self,
        *,
        lab: str,
        printer_euid: str,
        label_zpl_style: str | None = None,
        zpl_content: str | None = None,
        copies: int = 1,
        **fields: str,
    ) -> dict[str, Any]:
        payload = {
            "lab": lab,
            "printer_euid": printer_euid,
            "label_zpl_style": label_zpl_style,
            "zpl_content": zpl_content,
            "copies": copies,
            **fields,
        }
        return dict(self._json("POST", "/api/v1/print", json=payload))
