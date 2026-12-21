from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from tests.fakes import sample_repository
from tests.runtime_config import configured_data, select_config
from zebra_day.client import (
    PrinterRecord,
    TapDBFleetRepository,
    ZebraDayApiClient,
    ZebraDayClient,
    cli_attribution_scope,
)
from zebra_day.settings import (
    DEFAULT_MERIDIAN_DOMAIN_CODE,
    DEFAULT_TAPDB_OWNER_REPO,
    ZebraDaySettings,
    build_default_config_template,
)


def test_printer_stale_read_proposal_keeps_original_revision(monkeypatch):
    from daylily_tapdb.revisions import RevisionConflict

    loaded = SimpleNamespace(
        uid="stored-printer", record_revision=4, json_addl={}, euid="stored-euid"
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return loaded

    class Session:
        def query(self, _model):
            return Query()

    @contextmanager
    def session_scope():
        yield Session()

    def update_object(_session, _selector, _changes, *, expected_revision, **_kwargs):
        assert expected_revision == 3  # Original read, not the fresh repository reload (4).
        raise RevisionConflict("stale revision: expected 3, current 4")

    repository = object.__new__(TapDBFleetRepository)
    repository.settings = SimpleNamespace(tapdb_client_id="zebra-day")
    repository._session = lambda *, commit: session_scope()
    repository._generic_instance = SimpleNamespace(
        category="category",
        type="type",
        subtype="subtype",
        name="name",
        is_deleted=SimpleNamespace(is_=lambda _value: None),
    )
    monkeypatch.setattr(
        "zebra_day.client._tapdb_import",
        lambda _module: SimpleNamespace(
            ObjectSelector=lambda **kwargs: kwargs,
            update_object=update_object,
        ),
    )
    proposal = PrinterRecord(
        printer_id="printer",
        lab="lab",
        ip_address="192.0.2.10",
        euid="stored-euid",
        record_revision=3,
    )
    with pytest.raises(RevisionConflict, match="stale revision"):
        repository.upsert_printer(proposal)


def test_existing_template_requires_its_original_observed_revision(monkeypatch):
    from daylily_tapdb.revisions import RevisionConflict

    loaded = SimpleNamespace(
        uid="template-uid", record_revision=4, json_addl={}, euid="template-euid"
    )

    class Query:
        def filter(self, *_conditions):
            return self

        def first(self):
            return loaded

    @contextmanager
    def session_scope():
        yield SimpleNamespace(query=lambda _model: Query())

    observed = []

    def update_object(_session, _selector, _changes, *, expected_revision, **_kwargs):
        observed.append(expected_revision)
        raise RevisionConflict("stale revision: expected 3, current 4")

    repository = object.__new__(TapDBFleetRepository)
    repository.settings = SimpleNamespace(tapdb_client_id="zebra-day")
    repository._session = lambda *, commit: session_scope()
    repository._generic_instance = SimpleNamespace(
        category="category",
        type="type",
        subtype="subtype",
        name="name",
        is_deleted=SimpleNamespace(is_=lambda _value: None),
    )
    monkeypatch.setattr(
        "zebra_day.client._tapdb_import",
        lambda _module: SimpleNamespace(
            ObjectSelector=lambda **kwargs: kwargs,
            update_object=update_object,
        ),
    )

    with pytest.raises(RevisionConflict, match="observed record_revision"):
        repository.upsert_template("tube", "new content")
    with pytest.raises(RevisionConflict, match="stale revision"):
        repository.upsert_template("tube", "stale content", expected_revision=3)
    assert observed == [3]


def test_repository_write_requires_explicit_scope_and_refreshes_operation_id():
    from daylily_tapdb.security_context import Attribution, invocation_attribution

    from zebra_day.client import attribution_scope

    observed = []

    @contextmanager
    def session_scope(*, commit):
        observed.append((commit, invocation_attribution()))
        yield object()

    repository = object.__new__(TapDBFleetRepository)
    repository.settings = SimpleNamespace(tapdb_client_id="zebra-day")
    repository._connection = SimpleNamespace(session_scope=session_scope)
    with pytest.raises(RuntimeError, match="explicit invocation attribution"):
        with repository._session(commit=True):
            pass
    with repository._session(commit=False):
        pass
    assert observed == [(False, None)]

    actor = Attribution(
        actor_kind="service",
        actor_issuer="zebra-day",
        actor_subject="zebra-day:collector",
        service_identity="zebra-day",
        request_id="invocation-1",
        operation_id="initial",
    )
    with attribution_scope(actor):
        with repository._session(commit=True):
            pass
        with repository._session(commit=True):
            pass

    assert all(commit for commit, _ in observed[1:])
    assert all(value.actor_subject == "zebra-day:collector" for _, value in observed[1:])
    assert observed[1][1].request_id == observed[2][1].request_id == "invocation-1"
    assert observed[1][1].operation_id != observed[2][1].operation_id
    assert invocation_attribution() is None


def test_cli_write_scope_requires_declared_native_envelope(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.client.get_context", lambda: SimpleNamespace(invocation={}))
    with pytest.raises(RuntimeError, match="--attribution"):
        with cli_attribution_scope():
            pass

    path = tmp_path / "attribution.json"
    path.write_text(
        json.dumps(
            {
                "actor_kind": "human",
                "actor_issuer": "https://issuer.example",
                "actor_subject": "canonical-user",
                "service_identity": "zebra-day",
                "request_id": "cli-invocation",
                "operation_id": "initial",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "zebra_day.client.get_context",
        lambda: SimpleNamespace(invocation={"attribution": str(path)}),
    )
    repository = object.__new__(TapDBFleetRepository)
    repository.settings = SimpleNamespace(tapdb_client_id="zebra-day")
    observed = []

    @contextmanager
    def session_scope(*, commit):
        from daylily_tapdb.security_context import invocation_attribution

        observed.append((commit, invocation_attribution()))
        yield object()

    repository._connection = SimpleNamespace(session_scope=session_scope)
    with cli_attribution_scope():
        with repository._session(commit=True):
            pass
        with repository._session(commit=True):
            pass
    assert [actor.actor_subject for _, actor in observed] == ["canonical-user", "canonical-user"]
    assert observed[0][1].request_id == observed[1][1].request_id == "cli-invocation"
    assert observed[0][1].operation_id != observed[1][1].operation_id


def test_unattributed_print_fails_before_printer_resolution():
    client = object.__new__(ZebraDayClient)
    client.resolve_print_request = lambda **_kwargs: pytest.fail("printer resolution was reached")
    with pytest.raises(RuntimeError, match="explicit invocation attribution"):
        client.print_label(lab="lab", printer_euid="printer-euid")


def _set_xdg(monkeypatch, tmp_path, deployment="local") -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    select_config(monkeypatch, tmp_path, deployment)
    monkeypatch.setenv("ZEBRA_DAY_SESSION_SECRET", f"test-secret-{deployment}")
    config_path = tmp_path / "config" / "zebra_day" / f"zebra-day-config-{deployment}.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        yaml.safe_dump(configured_data(tmp_path, deployment), sort_keys=False),
        encoding="utf-8",
    )


def _write_config(path: Path, deployment: str, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_direct_client_fails_fast_without_tapdb(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path)
    settings = ZebraDaySettings.from_context()
    with pytest.raises(FileNotFoundError):
        ZebraDayClient(settings=settings)


def _tenant_policy():
    return {"tenant_id": None, "additional_tenant_ids": [], "allow_global_claims": True}


def _target_details(settings):
    return {
        **_tenant_policy(),
        "config_path": settings.tapdb_config_path,
        "domain_code": settings.tapdb_domain_code,
        "owner_repo_name": settings.tapdb_owner_repo_name,
        "issuance_profile": {
            "mode": "canonical", "version": 2, "site": "M",
            "role_prefixes": {"generic": "ZGX", "template": "ZTX", "lineage": "ZEX", "instances": {}},
        },
        "governance_authorization": {"reserved_for": "LSMC", "deployment_environment": "test"},
    }


def test_tapdb_fleet_repository_builds_connection_with_zebra_scope(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path)
    config_path = Path(tmp_path / "config" / "zebra-day-config-local.yaml")
    tapdb_config_path = tmp_path / "tapdb" / "zebra-day" / "zebra-day-local" / "tapdb-config.yaml"
    domain_registry_path = tmp_path / "tapdb-registry" / "domain_code_registry.json"
    prefix_registry_path = tmp_path / "tapdb-registry" / "prefix_ownership_registry.json"
    payload = yaml.safe_load(build_default_config_template("local").decode("utf-8"))
    payload["tapdb"].update(
        {
            "config_path": str(tapdb_config_path),
            "domain_registry_path": str(domain_registry_path),
            "prefix_ownership_registry_path": str(prefix_registry_path),
        }
    )
    _write_config(config_path, "local", payload)
    tapdb_config_path.parent.mkdir(parents=True, exist_ok=True)
    tapdb_config_path.write_text(yaml.safe_dump({"target": _tenant_policy()}))
    monkeypatch.setenv("ZEBRA_DAY_CONFIG_PATH", str(config_path))
    settings = ZebraDaySettings.from_context()

    captured: dict[str, object] = {}

    def fake_import(module_name: str):
        if module_name == "daylily_tapdb":

            class _TapdbModule:
                @staticmethod
                def TAPDBConnection(**kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(session_scope=lambda commit=False: None)

            return _TapdbModule
        if module_name == "daylily_tapdb.cli.db_config":
            return SimpleNamespace(
                get_db_config=lambda *_args, **_kwargs: {
                    "host": "localhost",
                    "port": "5533",
                    "user": "postgres",
                    "password": "pw",
                    "database": "zebra_day",
                    "schema_name": settings.tapdb_schema_name,
                    **_target_details(settings),
                    "engine_type": "local",
                }
            )
        raise AssertionError(f"unexpected import request: {module_name}")

    monkeypatch.setattr("zebra_day.client._tapdb_import", fake_import)

    repository = object.__new__(TapDBFleetRepository)
    repository.settings = settings
    repository._build_connection()

    assert captured["allow_global_rows"] is True
    assert captured["config_identity"] == str(tapdb_config_path)
    assert captured["domain_code"] == DEFAULT_MERIDIAN_DOMAIN_CODE
    assert captured["owner_repo_name"] == DEFAULT_TAPDB_OWNER_REPO
    assert captured["schema_name"] == settings.tapdb_schema_name
    assert captured["app_username"] == settings.tapdb_client_id
    assert captured["iam_auth"] is False
    assert captured["secret_arn"] is None
    assert "domain_registry_path" not in captured
    assert "prefix_registry_path" not in captured


def test_tapdb_fleet_repository_uses_explicit_compose_target(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path)
    config_path = Path(tmp_path / "config" / "zebra-day-config-local.yaml")
    tapdb_config_path = tmp_path / "tapdb" / "tapdb-config.yaml"
    domain_registry_path = tmp_path / "tapdb-registry" / "domain_code_registry.json"
    prefix_registry_path = tmp_path / "tapdb-registry" / "prefix_ownership_registry.json"
    payload = yaml.safe_load(build_default_config_template("local").decode("utf-8"))
    payload["tapdb"].update(
        {
            "config_path": str(tapdb_config_path),
            "domain_registry_path": str(domain_registry_path),
            "prefix_ownership_registry_path": str(prefix_registry_path),
        }
    )
    _write_config(config_path, "local", payload)
    tapdb_config_path.parent.mkdir(parents=True, exist_ok=True)
    tapdb_config_path.write_text(yaml.safe_dump({"target": _tenant_policy()}))
    monkeypatch.setenv("ZEBRA_DAY_CONFIG_PATH", str(config_path))
    settings = ZebraDaySettings.from_context()
    captured: dict[str, object] = {}
    get_db_calls: list[dict[str, object]] = []

    def fake_import(module_name: str):
        if module_name == "daylily_tapdb":

            class _TapdbModule:
                @staticmethod
                def TAPDBConnection(**kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(session_scope=lambda commit=False: None)

            return _TapdbModule
        if module_name == "daylily_tapdb.cli.db_config":
            return SimpleNamespace(
                get_db_config=lambda **kwargs: (
                    get_db_calls.append(kwargs)
                    or {
                        **_target_details(settings),
                        "engine_type": "compose",
                        "host": "postgres",
                        "port": "5432",
                        "user": "dayhoff",
                        "password": "pw",
                        "database": "dayhoff_compose",
                        "schema_name": "tapdb_zebra_day_compose",
                    }
                )
            )
        raise AssertionError(f"unexpected import request: {module_name}")

    monkeypatch.setattr("zebra_day.client._tapdb_import", fake_import)
    repository = object.__new__(TapDBFleetRepository)
    repository.settings = settings

    repository._build_connection()

    assert captured["db_hostname"] == "postgres:5432"
    assert captured["engine_type"] == "compose"
    assert captured["iam_auth"] is False
    assert captured["secret_arn"] is None
    assert get_db_calls == [
        {
            "config_path": str(tapdb_config_path),
            "client_id": settings.tapdb_client_id,
            "database_name": settings.tapdb_database_name,
        }
    ]


def test_tapdb_fleet_repository_passes_explicit_aurora_auth_fields(monkeypatch, tmp_path):
    from daylily_tapdb import ExecutionConfig

    _set_xdg(monkeypatch, tmp_path)
    config_path = Path(tmp_path / "config" / "zebra-day-config-local.yaml")
    tapdb_config_path = tmp_path / "tapdb" / "tapdb-config.yaml"
    domain_registry_path = tmp_path / "tapdb-registry" / "domain_code_registry.json"
    prefix_registry_path = tmp_path / "tapdb-registry" / "prefix_ownership_registry.json"
    payload = yaml.safe_load(build_default_config_template("local").decode("utf-8"))
    payload["tapdb"].update(
        {
            "config_path": str(tapdb_config_path),
            "domain_registry_path": str(domain_registry_path),
            "prefix_ownership_registry_path": str(prefix_registry_path),
        }
    )
    _write_config(config_path, "local", payload)
    tapdb_config_path.parent.mkdir(parents=True, exist_ok=True)
    tapdb_config_path.write_text(yaml.safe_dump({"target": _tenant_policy()}))
    monkeypatch.setenv("ZEBRA_DAY_CONFIG_PATH", str(config_path))
    settings = ZebraDaySettings.from_context()
    captured: dict[str, object] = {}

    def fake_import(module_name: str):
        if module_name == "daylily_tapdb":

            class _TapdbModule:
                @staticmethod
                def TAPDBConnection(**kwargs):
                    captured.update(kwargs)
                    return SimpleNamespace(session_scope=lambda commit=False: None)

            return _TapdbModule
        if module_name == "daylily_tapdb.cli.db_config":
            return SimpleNamespace(
                get_db_config=lambda **_kwargs: {
                    **_target_details(settings),
                    "engine_type": "aurora",
                    "execution": {"processes": 1, "workers": 4, "total_pool_size": 4},
                    "host": "db.example.com",
                    "hostaddr": "10.0.1.23",
                    "port": "5432",
                    "user": "dayhoff",
                    "password": "pw",
                    "database": "dayhoff",
                    "schema_name": "tapdb_zebra_day_inf5",
                    "region": "us-east-1",
                    "iam_auth": "false",
                    "secret_arn": "",
                }
            )
        raise AssertionError(f"unexpected import request: {module_name}")

    monkeypatch.setattr("zebra_day.client._tapdb_import", fake_import)
    repository = object.__new__(TapDBFleetRepository)
    repository.settings = settings

    repository._build_connection()

    assert captured["db_hostname"] == "db.example.com:5432"
    assert captured["db_hostaddr"] == "10.0.1.23"
    assert captured["engine_type"] == "aurora"
    assert captured["execution"] == ExecutionConfig(processes=1, workers=4, total_pool_size=4)
    assert (captured["pool_size"], captured["max_overflow"]) == (4, 0)
    assert captured["region"] == "us-east-1"
    assert captured["iam_auth"] is False
    assert captured["secret_arn"] is None


def test_registry_requires_a_preassigned_zebra_prefix(tmp_path):
    from daylily_tapdb.governance import assert_prefix_owner_repo_name

    path = tmp_path / "ownership.json"
    path.write_text(
        json.dumps(
            {"version": "0.4.0", "ownership": {"Z": {"SYS": {"issuer_app_code": "daylily-tapdb"}}}}
        )
    )
    with pytest.raises(ValueError):
        assert_prefix_owner_repo_name("Z", "ZGX", "zebra-day", path=path)
    assert "ZGX" not in json.loads(path.read_text())["ownership"]["Z"]


def test_registry_rejects_conflicting_owner():
    from daylily_tapdb.governance import assert_prefix_owner_repo_name

    path = (
        Path(__file__).resolve().parents[1] / "zebra_day" / "etc" / "prefix_ownership_registry.json"
    )
    assert assert_prefix_owner_repo_name("Z", "ZGX", "zebra-day", path=path) == "zebra-day"
    with pytest.raises(ValueError, match="owned by"):
        assert_prefix_owner_repo_name("Z", "ZGX", "other-app", path=path)


def test_packaged_registry_fixtures_match_zebra_prefix_ownership():
    fixture_dir = Path(__file__).resolve().parents[1] / "zebra_day" / "etc"
    domain_registry = json.loads(
        (fixture_dir / "domain_code_registry.json").read_text(encoding="utf-8")
    )
    prefix_registry = json.loads(
        (fixture_dir / "prefix_ownership_registry.json").read_text(encoding="utf-8")
    )

    assert domain_registry["domains"] == {
        "Z": {"status": "reserved", "reserved_for": "Meridian Registry"}
    }
    assert prefix_registry["version"] == "1"
    assert prefix_registry["ownership"] == {
        "Z": {role: {"issuer_app_code": "zebra-day"} for role in ("ZGX", "ZTX", "ZEX")}
    }


@pytest.mark.parametrize(
    ("profile_name", "site", "roles", "revision"),
    [
        ("day", "M", ("ZG", "ZX", "ZE"), "31a796b44bbd9b767eea81edb41dc71e521e5556"),
        ("simulator", "Z", ("ZGX", "ZTX", "ZEX"), "zebra-day-isolated-fixture-1"),
    ],
)
def test_seed_templates_delegates_registry_and_attribution_to_tapdb(
    monkeypatch, tmp_path, profile_name, site, roles, revision
):
    from daylily_tapdb.issuance import IssuanceProfile

    from zebra_day.cli import tapdb

    _set_xdg(monkeypatch, tmp_path)
    etc = Path(__file__).resolve().parents[1] / "zebra_day" / "etc"
    profile = IssuanceProfile.from_mapping(
        json.loads((etc / f"meridian_{profile_name}_profile.json").read_text())
    )
    assert profile.version == 2 and profile.mode == "canonical"
    assert profile.spec_version == "2.0.0" and profile.site == site
    assert profile.registry_revision == revision
    assert profile.to_dict()["role_prefixes"] == {
        "generic": roles[0],
        "template": roles[1],
        "lineage": roles[2],
        "instances": {},
    }
    path = Path(os.environ["ZEBRA_DAY_CONFIG_PATH"])
    payload = yaml.safe_load(path.read_text())
    payload["tapdb"]["domain_code"] = site
    path.write_text(yaml.safe_dump(payload))
    monkeypatch.setattr(
        "daylily_tapdb.cli.db_config.get_db_config",
        lambda **kwargs: {
            # TapDB has already authorized the assigned revision. Only the
            # historic simulator database scope and role sequences carry over.
            "issuance_profile": {
                "version": 2, "mode": "canonical", "site": "M",
                "role_prefixes": profile.to_dict()["role_prefixes"],
            },
            "governance_authorization": {
                "reserved_for": "LSMC",
                "deployment_environment": "test" if profile_name == "simulator" else "production",
            },
            "domain_code": site,
            "owner_repo_name": "zebra-day",
        },
    )
    settings = ZebraDaySettings.from_context()
    calls = []
    attribution = str(tmp_path / "actor.json")
    monkeypatch.setattr(
        tapdb, "get_context", lambda: SimpleNamespace(invocation={"attribution": attribution})
    )

    def capture(cmd, env):
        calls.append((cmd, env))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tapdb.subprocess, "run", capture)
    tapdb.prepare_templates()
    ((command, env),) = calls
    assert command[:9] == [
        "tapdb",
        "--config",
        str(settings.tapdb_config_path),
        "--client-id",
        settings.tapdb_client_id,
        "--database-name",
        settings.tapdb_database_name,
        "--attribution",
        attribution,
    ]
    assert command[9:13] == ["db", "data", "seed", "--config"]
    pack = Path(command[13]) / "zebra_day" / "templates.json"
    assert {row["instance_prefix"] for row in json.loads(pack.read_text())["templates"]} == {
        roles[0]
    }
    assert command[14:] == ["--include-workflow", "--skip-existing"]
    assert env["TAPDB_PREFIX_REGISTRY_PATH"] == str(settings.tapdb_prefix_ownership_registry_path)
    assert env["TAPDB_OWNER_REPO"] == settings.tapdb_owner_repo_name
    assert env["TAPDB_DOMAIN_CODE"] == settings.tapdb_domain_code


@pytest.mark.parametrize(
    ("site", "domain", "owner"),
    [("M", "M", "zebra-day"), ("Z", "M", "zebra-day"), ("Z", "Z", "other-app")],
)
def test_seed_templates_rejects_crossed_targets(monkeypatch, tmp_path, site, domain, owner):
    from zebra_day.cli import tapdb

    _set_xdg(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "daylily_tapdb.cli.db_config.get_db_config",
        lambda **kwargs: {
            "issuance_profile": {"site": site},
            "domain_code": domain,
            "owner_repo_name": owner,
        },
    )
    monkeypatch.setattr(tapdb, "_run_tapdb", lambda *args: pytest.fail("Unexpected seed"))
    with pytest.raises(ValueError, match="domain does not match|owner does not match"):
        tapdb.prepare_templates()


def test_simulator_rejects_web_grants_web_sequences_and_historical_site(monkeypatch, tmp_path):
    from zebra_day.issuance import template_pack

    _set_xdg(monkeypatch, tmp_path, "simulation")
    settings = ZebraDaySettings.from_context()
    cfg = _target_details(settings)
    assert template_pack(settings, cfg) == "tapdb_templates"
    cfg["governance_authorization"]["deployment_environment"] = "production"
    with pytest.raises(ValueError, match="simulator test grants"):
        template_pack(settings, cfg)
    cfg["governance_authorization"]["deployment_environment"] = "test"
    cfg["issuance_profile"]["site"] = "Z"
    with pytest.raises(ValueError, match="site M"):
        template_pack(settings, cfg)
    cfg["issuance_profile"]["site"] = "M"
    cfg["issuance_profile"]["role_prefixes"] = {
        "generic": "ZG", "template": "ZX", "lineage": "ZE", "instances": {}
    }
    with pytest.raises(ValueError, match="enrolled sequences"):
        template_pack(settings, cfg)


def test_template_lookup_uses_explicit_domain_code(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path)
    repo = object.__new__(TapDBFleetRepository)
    repo.settings = ZebraDaySettings.from_context()
    captured: dict[str, object] = {}

    class _TemplateManager:
        def get_template(self, session, template_code, *, domain_code=None):
            captured["session"] = session
            captured["template_code"] = template_code
            captured["domain_code"] = domain_code
            return object()

    repo._template_manager = _TemplateManager()

    sentinel_session = object()
    result = repo._template_for_code(sentinel_session, "labels/template/generic/1.0/")

    assert result is not None
    assert captured["session"] is sentinel_session
    assert captured["template_code"] == "labels/template/generic/1.0/"
    assert captured["domain_code"] == "Z"


def test_api_client_lists_labs_and_submits_print_job(monkeypatch):
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/v1/labs":
            return httpx.Response(200, json=["default"])
        if request.url.path == "/api/v1/print":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "message": "Print request sent successfully",
                    "zpl_content": "^XA^XZ",
                },
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url.path}")

    transport = httpx.MockTransport(handler)
    client = httpx.Client(base_url="https://example.test", transport=transport)
    api_client = ZebraDayApiClient("https://example.test", client=client)

    assert api_client.list_labs() == ["default"]
    response = api_client.submit_print_job(
        lab="default", printer_euid="default-printer-0001", uid_barcode="UID-1"
    )

    assert response["success"] is True
    assert calls == [("GET", "/api/v1/labs"), ("POST", "/api/v1/print")]


def test_api_client_forwards_original_printer_revision():
    observed = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "printer_euid": "printer-from-service",
                    "lab": "default",
                    "ip_address": "192.0.2.10",
                    "record_revision": 3,
                },
            )
        observed.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "printer_euid": "printer-from-service",
                "lab": "default",
                "ip_address": "192.0.2.10",
                "record_revision": 4,
            },
        )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(base_url="https://example.test", transport=transport)
    api_client = ZebraDayApiClient("https://example.test", client=client)
    original = api_client.get_printer("printer-from-service", "default")
    updated = api_client.update_printer_metadata(
        "default",
        "printer-from-service",
        expected_revision=original.record_revision,
        notes="curated",
    )
    assert observed == [{"expected_revision": 3, "notes": "curated"}]
    assert updated.record_revision == 4


def test_api_client_direct_print_uses_remote_resolution(monkeypatch):
    repository = sample_repository()
    resolution = {
        "lab": "default",
        "printer_euid": "default-printer-0001",
        "printer_ip": "192.168.1.50",
        "printer": {
            "printer_euid": repository.get_printer("default", "printer-1").euid,
            **{
                key: value
                for key, value in repository.get_printer("default", "printer-1")
                .to_payload()
                .items()
                if key != "euid"
            },
        },
        "template_name": "tube_2inX1in",
        "label_style": "tube_2inX1in",
        "zpl_content": "^XA^FO30,30^FDSAMPLE-1^FS^XZ",
        "copies": 2,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/print/resolve":
            return httpx.Response(200, json=resolution)
        raise AssertionError(f"Unexpected request: {request.method} {request.url.path}")

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "zebra_day.client.send_zpl_code",
        lambda zpl_code, printer_ip: sent.append((zpl_code, printer_ip)),
    )

    transport = httpx.MockTransport(handler)
    client = httpx.Client(base_url="https://example.test", transport=transport)
    api_client = ZebraDayApiClient("https://example.test", client=client)

    zpl = api_client.print_label(
        lab="default", printer_euid="default-printer-0001", uid_barcode="SAMPLE-1"
    )

    assert zpl == resolution["zpl_content"]
    assert sent == [
        (resolution["zpl_content"], "192.168.1.50"),
        (resolution["zpl_content"], "192.168.1.50"),
    ]
