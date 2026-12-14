"""Serial-based discovery and native TapDB history for printer recovery."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import UUID

from zebra_day import hardware

if TYPE_CHECKING:
    from zebra_day.client import PrinterRecord

SAVED = "has_saved_configuration"
CONTROL = "has_printer_operation"


def discovery_record(lab, rows, device):
    from zebra_day.client import PrinterRecord

    address, serial = device["ip_address"], device.get("serial", "").strip()
    same_serial = [r for r in rows if serial and r.serial.casefold() == serial.casefold()]
    same_address = [r for r in rows if r.ip_address == address]
    if len(same_serial) > 1 or len(same_address) > 1:
        raise hardware.ChassisConflict("Multiple records match the discovered chassis or address")
    matched = same_serial[0] if same_serial else None
    occupant = same_address[0] if same_address else None
    if occupant and (
        (matched and matched.euid != occupant.euid)
        or (serial and occupant.serial and occupant.serial.casefold() != serial.casefold())
    ):
        raise hardware.ChassisConflict(f"Address {address} belongs to another registered chassis")
    existing = matched or occupant
    source = device.get("notes", "")
    if existing:
        if not serial:
            return existing
        return replace(
            existing,
            ip_address=address,
            model=device.get("model") or existing.model,
            device_manifest={
                **(existing.device_manifest or {}),
                "identity_review": "",
                "hardware": device.get("identity")
                or (existing.device_manifest or {}).get("hardware", {}),
            },
            serial=serial,
            discovery_source=source,
        )
    return PrinterRecord(
        printer_id=("serial-" + serial if serial else address),
        lab=lab,
        ip_address=address,
        printer_name=device.get("printer_name") or address,
        model=device.get("model", ""),
        serial=serial,
        notes=source,
        status="draft",
        discovery_source=source,
        device_manifest={"hardware": device.get("identity", {})},
    )


class RecoveryRepository:
    def _chassis_query(self, session, lab):
        model = self._generic_instance
        return session.query(model).filter(
            model.category == "fleet",
            model.type == "printer",
            model.subtype == "generic",
            model.is_deleted.is_(False),
            model.json_addl["lab"].as_string() == lab,
        )

    def _chassis_row(self, session, lab, euid, *, lock=False):
        q = self._chassis_query(session, lab).filter(self._generic_instance.euid == euid)
        row = (q.with_for_update() if lock else q).one_or_none()
        if row is None:
            raise KeyError(f"Printer {euid} is not registered in {lab}")
        return row

    def reconcile_discovery(self, lab, device):
        from sqlalchemy import text

        from zebra_day.client import (
            OBSERVATION_TEMPLATE_CODE,
            PRINTER_TEMPLATE_CODE,
            PrinterRecord,
            _stable_name,
            _timestamp_slug,
            _utcnow,
        )

        with self._session(commit=True) as session:
            # Lock all home labs in stable order before matching a moving chassis.
            for other in sorted(set(device["scope"])):
                session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
                    {"name": "zebra-day/discovery/" + other},
                )
                if other != lab:
                    for row in self._chassis_query(session, other):
                        if (row.json_addl.get("serial") or "").casefold() == device[
                            "serial"
                        ].casefold():
                            raise hardware.ChassisConflict("Already assigned to another lab")
            rows = self._chassis_query(session, lab).with_for_update().all()
            known = [
                PrinterRecord.from_payload(
                    {**r.json_addl, "printer_euid": r.euid, "record_revision": r.record_revision}
                )
                for r in rows
            ]
            record = discovery_record(lab, known, device)
            marker = device.get("zebra_euid")
            if marker and marker != record.euid:
                raise hardware.ChassisConflict("P2 conflicts with the registered serial")
            if not any(record is previous for previous in known):
                data = self._upsert_in_session(
                    session,
                    template_code=PRINTER_TEMPLATE_CODE,
                    subtype="printer",
                    name=_stable_name(lab, record.printer_id),
                    payload=record.to_payload(),
                    bstatus=record.status,
                    expected_revision=record.record_revision,
                )
                record = PrinterRecord.from_payload({**data, "printer_euid": data["euid"]})
            parent = self._chassis_row(session, lab, record.euid)
            from zebra_day.fleet_store import Store

            Store(self, session).bind_home(parent, lab)
            child = self._instance_factory.create_instance(
                session,
                OBSERVATION_TEMPLATE_CODE,
                lab + "/discovery/" + _timestamp_slug(),
                properties={
                    "kind": "discovery",
                    "ip_address": device["ip_address"],
                    "serial": device.get("serial"),
                    "model": device.get("model"),
                    "source": device.get("notes"),
                    "observed_at": _utcnow(),
                },
                tenant_id=parent.tenant_id,
            )
            self._instance_factory.link_instances(
                session, parent, child, "has_discovery_observation"
            )
            return record

    def _linked_observations(self, session, parent, relation):
        from daylily_tapdb.models.lineage import generic_instance_lineage as edge

        model = self._generic_instance
        return (
            session.query(model)
            .join(edge, edge.child_instance_uid == model.uid)
            .filter(
                edge.parent_instance_uid == parent.uid,
                edge.relationship_type == relation,
                edge.is_deleted.is_(False),
                model.is_deleted.is_(False),
                model.category == "fleet",
                model.type == "printer-observation",
            )
        )

    def _saved_row(self, session, parent, snapshot):
        row = (
            self._linked_observations(session, parent, SAVED)
            .filter(self._generic_instance.euid == snapshot)
            .one_or_none()
        )
        if row is None:
            raise KeyError("Saved configuration does not belong to this printer")
        return row

    @staticmethod
    def _saved_value(row):
        return {**row.json_addl["properties"], "configuration_euid": row.euid}

    def recovery_card_records(self, lab, printer_euid=None):
        """Read the current registry and newest linked configuration for each selected printer."""
        from daylily_tapdb.models.lineage import generic_instance_lineage as edge
        from sqlalchemy.orm import aliased

        from zebra_day.client import PrinterRecord

        model = self._generic_instance
        saved = aliased(model)
        with self._session(commit=False) as session:
            latest = (
                session.query(saved.euid)
                .select_from(edge)
                .join(saved, saved.uid == edge.child_instance_uid)
                .filter(
                    edge.parent_instance_uid == model.uid,
                    edge.relationship_type == SAVED,
                    edge.is_deleted.is_(False),
                    saved.is_deleted.is_(False),
                    saved.category == "fleet",
                    saved.type == "printer-observation",
                )
                .order_by(saved.uid.desc())
                .limit(1)
                .correlate(model)
                .scalar_subquery()
            )
            selected = self._chassis_query(session, lab).add_columns(latest)
            if printer_euid is not None:
                selected = selected.filter(model.euid == printer_euid)
            cards = [
                (
                    PrinterRecord.from_payload(
                        {
                            **row.json_addl,
                            "printer_euid": row.euid,
                            "record_revision": row.record_revision,
                        }
                    ),
                    configuration,
                )
                for row, configuration in selected
            ]
            return sorted(cards, key=lambda item: (item[0].printer_name.casefold(), item[0].euid))

    def configurations(self, lab, printer_euid):
        with self._session(commit=False) as session:
            parent = self._chassis_row(session, lab, printer_euid)
            rows = self._linked_observations(session, parent, SAVED)
            return [self._saved_value(r) for r in rows.order_by(self._generic_instance.uid.desc())]

    def configuration(self, lab, printer_euid, snapshot):
        with self._session(commit=False) as session:
            parent = self._chassis_row(session, lab, printer_euid)
            return self._saved_value(self._saved_row(session, parent, snapshot))

    def retain_observation(self, printer, observation, *, capture):
        from daylily_tapdb.services import object_operations as ops

        from zebra_day.client import OBSERVATION_TEMPLATE_CODE, _timestamp_slug

        identity = observation["identity"]
        with self._session(commit=True) as session:
            row = self._chassis_row(session, printer.lab, printer.euid, lock=True)
            payload = deepcopy(row.json_addl)
            if (
                payload["ip_address"] != printer.ip_address
                or payload.get("serial", "").casefold() != identity["serial"].casefold()
            ):
                raise hardware.ChassisConflict(
                    "Registration changed during the printer observation"
                )
            manifest = payload.setdefault("device_manifest", {}) or {}
            media = {**observation["media"], "observed_at": observation["observed_at"]}
            if media["observed_at"] >= (manifest.get("loaded_media") or {}).get("observed_at", ""):
                manifest.update(hardware=identity, loaded_media=media)
                if "network" in observation:
                    manifest["network"] = observation["network"]
                payload.update(device_manifest=manifest, model=identity["model"])
                ops.update_object(
                    session,
                    ops.ObjectSelector(uid=row.uid, record_type="instance"),
                    {"json_addl": payload},
                    actor=self.settings.tapdb_client_id,
                    dry_run=False,
                    expected_revision=row.record_revision,
                )
            result = {**observation, "printer_euid": printer.euid, "lab": printer.lab}
            if capture:
                child = self._instance_factory.create_instance(
                    session,
                    OBSERVATION_TEMPLATE_CODE,
                    printer.lab + "/configuration/" + _timestamp_slug(),
                    properties={"kind": "saved_configuration", **observation},
                    tenant_id=row.tenant_id,
                )
                self._instance_factory.link_instances(session, row, child, SAVED)
                result["configuration_euid"] = child.euid
            return result

    @staticmethod
    def _control_value(row):
        return {**row.json_addl["properties"], "operation_euid": row.euid}

    def claim_control(self, printer, request_id, action, snapshot, *, metadata=None):
        from daylily_tapdb.factory.instance import IdentityClaimOutcome, IdentityScope

        from zebra_day.client import OBSERVATION_TEMPLATE_CODE, _utcnow

        with self._session(commit=True) as session:
            parent = self._chassis_row(session, printer.lab, printer.euid, lock=True)
            source = self._saved_row(session, parent, snapshot) if snapshot else None
            intent = {"lab": printer.lab, "registered_serial": printer.serial, "action": action}
            if metadata is not None:
                if (
                    parent.json_addl.get("serial") != printer.serial
                    or parent.json_addl.get("ip_address") != printer.ip_address
                    or parent.json_addl.get("status") != "active"
                ):
                    raise hardware.ChassisConflict("Registration changed before the metadata edit")
                intent["metadata"] = metadata
            tenant = self._connection.tenant_id
            claim = self._instance_factory.claim_instance_by_identity(
                session,
                template_code=OBSERVATION_TEMPLATE_CODE,
                name=request_id,
                identity_key="printer-control:" + request_id,
                scope=IdentityScope.TENANT if tenant else IdentityScope.GLOBAL,
                tenant_id=UUID(str(tenant)) if tenant else None,
                properties={
                    **intent,
                    "request_id": request_id,
                    "status": "dispatch_pending",
                    "requested_at": _utcnow(),
                },
            )
            row = claim.instance
            created = claim.outcome == IdentityClaimOutcome.CREATED
            if created:
                self._instance_factory.link_instances(session, parent, row, CONTROL)
                if source:
                    self._instance_factory.link_instances(session, source, row, "used_for_restore")
            else:
                bound = (
                    self._linked_observations(session, parent, CONTROL)
                    .filter(self._generic_instance.uid == row.uid)
                    .one_or_none()
                )
                same_source = (
                    not source
                    or self._linked_observations(session, source, "used_for_restore")
                    .filter(self._generic_instance.uid == row.uid)
                    .one_or_none()
                    is not None
                )
                if (
                    not bound
                    or not same_source
                    or any(row.json_addl["properties"].get(k) != v for k, v in intent.items())
                ):
                    raise hardware.ChassisConflict(
                        "Request ID is already bound to another operation"
                    )
            return created, self._control_value(row)

    def finish_control(self, printer, request_id, state, detail):
        from daylily_tapdb.services import object_operations as ops

        from zebra_day.client import _utcnow

        with self._session(commit=True) as session:
            parent = self._chassis_row(session, printer.lab, printer.euid)
            row = (
                self._linked_observations(session, parent, CONTROL)
                .filter(self._generic_instance.name == request_id)
                .one()
            )
            payload = deepcopy(row.json_addl)
            payload["properties"].update(status=state, detail=detail, finished_at=_utcnow())
            ops.update_object(
                session,
                ops.ObjectSelector(uid=row.uid, record_type="instance"),
                {"json_addl": payload, "bstatus": state},
                actor=self.settings.tapdb_client_id,
                dry_run=False,
                expected_revision=row.record_revision,
            )
            return self._control_value(row)


class PrinterRecovery:
    if TYPE_CHECKING:

        def get_printer(
            self, printer_euid: str, lab: str | None = None
        ) -> PrinterRecord | None: ...

    def read_device_metadata(self, lab, euid):
        from zebra_day.device_metadata import read

        return read(self._registered_device(lab, euid))

    def set_device_metadata(
        self, lab, euid, request_id, expected, location, aquarium_id, assign_euid
    ):
        from zebra_day.client import require_write_attribution
        from zebra_day.device_metadata import apply

        require_write_attribution()
        printer = self._registered_device(lab, euid)
        if printer.identity_review:
            raise hardware.ChassisConflict("Resolve the printer identity in Discovery first")
        if printer.status != "active":
            raise hardware.ChassisConflict("Activate this printer before changing its settings")
        return apply(
            self.repository,
            printer,
            str(UUID(str(request_id))),
            expected,
            location,
            aquarium_id,
            assign_euid,
        )

    def _registered_device(self, lab, euid) -> PrinterRecord:
        from zebra_day.fleet_access import policy

        policy(self).require(lab, "manage")
        printer = self.get_printer(euid, lab=lab)
        if printer is None or printer.lab != lab:
            raise KeyError(f"Unknown printer {lab}/{euid}")
        if not printer.serial or not printer.ip_address or printer.print_method != "socket":
            raise hardware.ChassisConflict(
                "A registered TCP printer with a physical serial is required"
            )
        return printer

    def observe_printer(self, lab, euid, *, capture=False, for_print=False):
        from zebra_day.client import require_write_attribution
        from zebra_day.cmd_mgr import ZebraPrinter

        require_write_attribution()
        from zebra_day.fleet_access import policy
        from zebra_day.monitoring import save_reading

        if for_print:
            policy(self).require(lab, "print")
            device = self.get_printer(euid, lab=lab)
            if not device or device.identity_review or device.status != "active" or capture:
                raise hardware.ChassisConflict("Printer unavailable")
        else:
            device = self._registered_device(lab, euid)
        report = hardware.observed(
            device.ip_address,
            device.serial,
            ZebraPrinter.DEFAULT_TIMEOUT,
            network=capture,
            expected_marker=device.euid if for_print else None,
        )
        save_reading(self, device, report)
        if capture:
            return self.repository.retain_observation(device, report, capture=True)
        return {**report, "printer_euid": device.euid, "lab": lab}

    def observe_for_print(self, lab, euid):
        # A printer without a registered physical identity has no serial-bound observation yet.
        printer = self.get_printer(euid, lab=lab)
        if printer is None:
            raise KeyError(f"Unknown printer {lab}/{euid}")
        if not printer.serial or printer.print_method != "socket":
            return
        return self.observe_printer(lab, euid, for_print=True)

    def compare_configuration(self, lab, euid, snapshot):
        self._registered_device(lab, euid)
        saved = self.repository.configuration(lab, euid, snapshot)
        live = self.observe_printer(lab, euid)
        return self.compare_readings(saved, live, snapshot)

    @staticmethod
    def compare_readings(saved, live, snapshot):
        if any(
            saved["identity"][key] != live["identity"][key]
            for key in ("model", "serial", "dots_per_mm")
        ):
            raise hardware.ChassisConflict(
                "Saved configuration belongs to a different chassis or printhead"
            )
        before, now = saved["report_fields"], live["report_fields"]
        permitted = hardware.restore_settings(before, saved["identity"]["model"])
        return {
            "configuration_euid": snapshot,
            "observed_at": live["observed_at"],
            "fields": {
                key: {
                    "saved": before.get(key),
                    "current": now.get(key),
                    "can_restore": (
                        key in permitted
                        or key in {"head_close", "power_up"}
                        and "feed_actions" in permitted
                    ),
                }
                for key in sorted(before.keys() | now.keys())
            },
        }

    def operate_printer(self, lab, euid, action, request_id, snapshot=None):
        from zebra_day.client import require_write_attribution

        require_write_attribution()
        request_id = str(UUID(str(request_id)))
        if action not in {"restore", "calibrate"} or (action == "restore") != bool(snapshot):
            raise ValueError(
                "Restore requires a saved configuration. Calibration takes no configuration."
            )
        printer = self._registered_device(lab, euid)
        return self._apply_settings(printer, request_id, action, snapshot)

    def _apply_settings(self, printer, request_id, action, snapshot):
        from zebra_day.cmd_mgr import ZebraPrinter

        if printer.identity_review:
            raise hardware.ChassisConflict("Resolve the printer identity in Discovery first")
        if printer.status != "active":
            raise hardware.ChassisConflict("Activate this printer before changing its settings")
        saved = (
            self.repository.configuration(printer.lab, printer.euid, snapshot) if snapshot else None
        )
        command = "~JC"
        if saved:
            settings = hardware.restore_settings(saved["report_fields"], saved["identity"]["model"])
            if not settings or not saved["identity"].get("dots_per_mm"):
                raise hardware.ChassisConflict(
                    "Snapshot has no restorable settings or native density"
                )
            command = "^XA" + "".join(settings.values()) + "^JUS^XZ"
        claimed, receipt = self.repository.claim_control(printer, request_id, action, snapshot)
        if not claimed:
            return receipt
        sending = False
        try:
            with hardware.connection(printer.ip_address, ZebraPrinter.DEFAULT_TIMEOUT) as channel:
                identity = hardware.identify(channel, printer.serial)
                from zebra_day.device_metadata import require_matching_marker

                require_matching_marker(channel, printer.euid)
                if saved and any(
                    saved["identity"][key] != identity[key]
                    for key in ("model", "serial", "dots_per_mm")
                ):
                    raise hardware.ChassisConflict(
                        "Chassis or printhead differs from the saved configuration"
                    )
                sending = True
                channel.sendall(command.encode("ascii"))
        except (OSError, hardware.ChassisConflict) as error:
            state, detail = ("dispatch_unknown" if sending else "not_sent"), str(error)
        else:
            state, detail = "sent", "Printer socket accepted the command"
        return self.repository.finish_control(printer, request_id, state, detail)
