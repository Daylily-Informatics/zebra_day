from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from time import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import yaml
from daylily_auth_cognito.errors import InvalidCredentials
from fastapi.testclient import TestClient

from tests.browser_auth import configure_cognito
from tests.fakes import sample_repository
from tests.runtime_config import configured_data, select_config, tapdb_target
from zebra_day import __version__
from zebra_day.client import ZebraDayClient
from zebra_day.settings import ZebraDaySettings
from zebra_day.web import auth as browser_auth
from zebra_day.web.app import create_app


def _set_xdg(monkeypatch, tmp_path, deployment="local") -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    select_config(monkeypatch, tmp_path, deployment)
    monkeypatch.setenv(
        "ZEBRA_DAY_SESSION_SECRET", f"isolated-test-signing-key-for-zebra-day-{deployment}"
    )
    config_path = tmp_path / "config" / "zebra_day" / f"zebra-day-config-{deployment}.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = configured_data(tmp_path, deployment)
    payload["authentication"]["allowed_email_domains"].append("example.com")
    payload["fleet"] = {
        "labs": {
            lab: {
                "organization": "test",
                "site": "office",
                "grants": {},
                "library": "existing",
                "role_grants": {
                    "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_Example": {
                        "ADMIN": ["view", "design", "activate", "manage", "print", "observe"],
                        "OPERATOR": ["view", "print"],
                    }
                },
                "discovery": [f"192.168.1.{n}" for n in range(1, 255)] if lab == "default" else [],
                "http_port": 80,
            }
            for lab in ("default", "ops")
        },
        "rates": {"office": {"updates": 3, "period_seconds": 60}},
    }
    config_path.write_text(
        yaml.safe_dump(payload, sort_keys=False),
        encoding="utf-8",
    )


def _seed_client(tmp_path, monkeypatch, deployment="local") -> ZebraDayClient:
    _set_xdg(monkeypatch, tmp_path, deployment=deployment)
    settings = ZebraDaySettings.from_context()
    tapdb_target(settings, monkeypatch)
    from contextlib import nullcontext

    db = SimpleNamespace(
        lab=lambda lab: lab,
        children=lambda *args: SimpleNamespace(all=lambda: []),
        grants=lambda *args: set(),
    )
    monkeypatch.setattr("zebra_day.label_library.store", lambda client: nullcontext(db))
    return ZebraDayClient(settings=settings, repository=sample_repository())


def _make_cognito_app(
    tmp_path, monkeypatch, *, claims: dict[str, object], profile_claims: dict[str, object]
):
    configure_cognito(monkeypatch, claims, profile_claims)
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    return create_app(auth="cognito", client=_seed_client(tmp_path, monkeypatch))


def _admin_app(tmp_path, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(
        "zebra_day.client.store",
        lambda _service: nullcontext(SimpleNamespace(grants=lambda lab, kind: set())),
    )
    return _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "admin", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Administrator"},
    )


def _cognito_client(app):
    return TestClient(app, base_url="https://localhost:8118")


def _runtime_inventory(app) -> tuple[set[tuple[str, str]], set[str]]:
    methods = {"GET", "POST", "PUT", "PATCH", "DELETE"}
    routes: set[tuple[str, str]] = set()
    mounts: set[str] = set()
    for route in app.routes:
        effective_contexts = getattr(route, "effective_route_contexts", None)
        if effective_contexts:
            for context in effective_contexts():
                path = str(getattr(context, "path", "") or "").strip()
                if not path:
                    continue
                route_methods = {
                    method for method in getattr(context, "methods", set()) if method in methods
                }
                routes.update((method, path) for method in route_methods)
            continue
        path = str(getattr(route, "path", "") or "").strip()
        if not path:
            continue
        route_methods = {method for method in getattr(route, "methods", set()) if method in methods}
        if route_methods:
            routes.update((method, path) for method in route_methods)
            continue
        if getattr(route, "app", None) is not None:
            mounts.add(path)
    return routes, mounts


def _authenticate_session(test_client: TestClient) -> None:
    login_response = test_client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlparse(login_response.headers["location"]).query)["state"][0]
    callback_response = test_client.get(
        f"/auth/callback?code=valid-code&state={state}",
        follow_redirects=False,
    )
    assert callback_response.status_code == 303
    assert callback_response.headers["location"] == "/"


def test_root_route_renders(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    app = create_app(auth="none", client=_seed_client(tmp_path, monkeypatch))
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "LOCAL" in response.text
    assert 'data-screen="dashboard"' in response.text
    assert "Overview · Zebra Day" in response.text


def test_runtime_route_inventory_covers_top_level_routes_and_mount_boundaries(
    monkeypatch, tmp_path
):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    base_app = create_app(auth="none", client=_seed_client(tmp_path, monkeypatch))
    base_routes, base_mounts = _runtime_inventory(base_app)
    expected_base_routes = {
        ("GET", "/api/dag/combined/v1/capabilities"),
        ("POST", "/api/dag/combined/v1/search"),
        ("GET", "/api/dag/manifest"),
        ("GET", "/api/dag/v2/data"),
        ("GET", "/api/dag/v2/object/{euid}"),
        ("GET", "/api/dag/v2/search"),
        ("GET", "/api/v1/fleet/scope"),
        ("GET", "/api/v1/fleet/{lab}"),
        ("GET", "/api/v1/fleet/{lab}/jobs"),
        ("GET", "/api/v1/fleet/{lab}/labels"),
        ("GET", "/api/v1/fleet/{lab}/migration"),
        ("GET", "/api/v1/labs/{lab}/printers/{printer_euid}/configurations"),
        ("GET", "/api/v1/print/jobs/{request_id}"),
        ("GET", "/discovery"),
        ("GET", "/jobs"),
        ("GET", "/printers/{lab}/recovery-cards.pdf"),
        ("GET", "/printers/{lab}/{printer_euid}"),
        ("GET", "/printers/{lab}/{printer_euid}/recovery-card.pdf"),
        ("POST", "/api/v1/fleet/{lab}/activate"),
        ("POST", "/api/v1/fleet/{lab}/bind"),
        ("POST", "/api/v1/fleet/{lab}/discovery"),
        ("POST", "/api/v1/fleet/{lab}/labels"),
        ("POST", "/api/v1/fleet/{lab}/labels/import"),
        ("POST", "/api/v1/fleet/{lab}/labels/{uid}/activate"),
        ("POST", "/api/v1/fleet/{lab}/labels/{uid}/share"),
        ("POST", "/api/v1/fleet/{lab}/migrate"),
        ("POST", "/api/v1/fleet/{lab}/preview"),
        ("POST", "/api/v1/fleet/{lab}/printers/{uid}/refresh"),
        ("POST", "/api/v1/fleet/{lab}/printers/{uid}/share"),
        ("POST", "/api/v1/fleet/{lab}/printers/{uid}/transfer"),
        ("POST", "/api/v1/fleet/{lab}/simulation"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/configurations"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/configurations/{snapshot}/compare"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/device-metadata"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/device-metadata/read"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/media"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/operations"),
        ("POST", "/api/v1/private-labels/print"),
        ("POST", "/api/v1/private-labels/render/{fmt}"),
        ("PUT", "/api/v1/fleet/{lab}/printers/{uid}/monitor"),
        ("PUT", "/api/v1/fleet/{lab}/rate"),
        ("GET", "/"),
        ("GET", "/admin"),
        ("GET", "/printers"),
        ("GET", "/printers/{lab}"),
        ("GET", "/templates"),
        ("GET", "/print"),
        ("GET", "/config"),
        ("GET", "/api/v1/me/preferences"),
        ("PUT", "/api/v1/me/preferences"),
        ("GET", "/api/v1/labs"),
        ("POST", "/api/v1/labs"),
        ("GET", "/api/v1/labs/{lab}/printers"),
        ("GET", "/api/v1/labs/{lab}/printers/{printer_euid}"),
        ("PATCH", "/api/v1/labs/{lab}/printers/{printer_euid}"),
        ("POST", "/api/v1/labs/{lab}/discover"),
        ("POST", "/api/v1/labs/{lab}/printers/{printer_euid}/sync"),
        ("GET", "/api/v1/templates"),
        ("GET", "/api/v1/templates/{template_name}"),
        ("POST", "/api/v1/templates"),
        ("DELETE", "/api/v1/templates/{template_name}"),
        ("GET", "/api/v1/label-profiles"),
        ("GET", "/api/v1/label-profiles/{profile_name}"),
        ("POST", "/api/v1/render"),
        ("POST", "/api/v1/render/png"),
        ("POST", "/api/v1/print/resolve"),
        ("POST", "/api/v1/print"),
        ("GET", "/api/v1/config"),
        ("GET", "/healthz"),
        ("GET", "/readyz"),
        ("GET", "/health"),
        ("GET", "/obs_services"),
        ("GET", "/api_health"),
        ("GET", "/endpoint_health"),
        ("GET", "/db_health"),
        ("GET", "/auth_health"),
        ("GET", "/auth/login"),
        ("GET", "/login"),
        ("GET", "/auth/callback"),
        ("GET", "/auth/lsmc/callback"),
        ("GET", "/auth/logout"),
        ("POST", "/auth/logout"),
        ("GET", "/config/scan/stream"),
        ("POST", "/config/scan/cancel"),
        ("GET", "/auth/error"),
        ("GET", "/openapi.json"),
        ("GET", "/docs"),
        ("GET", "/api/docs"),
        ("GET", "/redoc"),
        ("GET", "/api/redoc"),
    }
    expected_mounts = {"/static", "/generated", "/tapdb"}
    if (base_app.state.pkg_path / "etc").exists():
        expected_mounts.add("/etc")

    assert base_routes == expected_base_routes
    assert base_mounts == expected_mounts
    assert not any(path.startswith("/static/") for _method, path in base_routes)
    assert not any(path.startswith("/generated/") for _method, path in base_routes)
    assert not any(path.startswith("/etc/") for _method, path in base_routes)

    cognito_app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    cognito_routes, cognito_mounts = _runtime_inventory(cognito_app)

    assert cognito_routes == expected_base_routes | {
        ("GET", "/my_health"),
        ("GET", "/obs_documentation"),
    }
    assert cognito_mounts == expected_mounts


def test_health_and_observability_routes(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    app = create_app(auth="none", client=_seed_client(tmp_path, monkeypatch))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        payload = client.get("/obs_services").json()
    assert payload["contract_version"] == "v3"
    assert payload["service"] == "zebra-day"
    assert payload["extensions"] == ["zebra_day.observability_v1", "tapdb.dag_v2"]
    assert "/api/anomalies" not in {item["path"] for item in payload["endpoints"]}


def test_api_routes_use_tapdb_native_shapes(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    monkeypatch.setattr(
        "zebra_day.client.render_zpl_preview", lambda zpl, path: path.write_bytes(b"png")
    )
    monkeypatch.setattr("zebra_day.client.send_zpl_code", lambda zpl, ip: None)
    monkeypatch.setattr(
        ZebraDayClient, "observe_for_print", lambda *args: {"identity": {"dots_per_mm": 8}}
    )
    app = _admin_app(tmp_path, monkeypatch)
    with _cognito_client(app) as client:
        _authenticate_session(client)
        labs = client.get("/api/v1/labs")
        create_lab = client.post(
            "/api/v1/labs",
            json={"lab": "ops", "display_name": "Operations"},
        )
        printers = client.get("/api/v1/labs/default/printers")
        runtime = client.get("/api/v1/config")
        preview = client.post(
            "/api/v1/render", json={"template": "tube_2inX1in", "uid_barcode": "UID-1"}
        )
        submit = client.post(
            "/api/v1/print",
            json={"lab": "default", "printer_euid": "default-printer-0001", "uid_barcode": "UID-1"},
        )
        labs_after_create = client.get("/api/v1/labs")
    assert labs.json() == ["default"]
    assert create_lab.status_code == 201
    assert create_lab.json()["lab"] == "ops"
    assert create_lab.json()["display_name"] == "Operations"
    assert labs_after_create.json() == ["default", "ops"]
    assert printers.json()[0]["printer_euid"] == "default-printer-0001"
    assert "printer_id" not in printers.json()[0]
    assert "euid" not in printers.json()[0]
    assert printers.json()[0]["default_label_profile"] == "tube_2inX1in"
    assert runtime.json()["tapdb_database_name"] == "zebra-day-local"
    assert runtime.json()["version"] == __version__
    assert preview.json()["success"] is True
    assert submit.json()["success"] is True


def test_additional_api_routes_have_direct_smokes(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    monkeypatch.setattr(
        "zebra_day.client.render_zpl_preview", lambda zpl, path: path.write_bytes(b"png")
    )
    monkeypatch.setattr(
        "zebra_day.client.discover_printers",
        lambda **_kwargs: [
            {
                "printer_id": "printer-2",
                "ip_address": "192.168.1.60",
                "printer_name": "Discovery Printer",
                "model": "ZD421",
                "serial": "DISC-2",
                "notes": "zpl",
            }
        ],
    )

    monkeypatch.setattr(
        "zebra_day.device_metadata.read", lambda probe: {"fields": {"zebra_euid": ""}}
    )
    monkeypatch.setattr(
        "zebra_day.monitoring.refresh", lambda service, device: {"state": "updated"}
    )

    app = _admin_app(tmp_path, monkeypatch)
    with _cognito_client(app) as client:
        _authenticate_session(client)
        printer_detail = client.get("/api/v1/labs/default/printers/default-printer-0001")
        printer_patch = client.patch(
            "/api/v1/labs/default/printers/default-printer-0001",
            json={
                "printer_name": "Renamed Printer",
                "lab_location": "Bench 2",
                "expected_revision": printer_detail.json()["record_revision"],
            },
        )
        discover = client.post(
            "/api/v1/labs/default/discover",
            json={"ip_stub": "192.168.1", "scan_http_port": 80, "scan_wait": 0.2},
        )
        missing_lab_discover = client.post(
            "/api/v1/labs/SS/discover",
            json={"ip_stub": "192.168.1", "scan_http_port": 80},
        )
        sync = client.post("/api/v1/labs/default/printers/default-printer-0001/sync")
        template_list = client.get("/api/v1/templates")
        template_detail = client.get("/api/v1/templates/tube_2inX1in")
        template_save = client.post(
            "/api/v1/templates",
            json={"filename": "custom.zpl", "zpl_content": "^XA^XZ"},
        )
        template_delete = client.delete(
            "/api/v1/templates/custom",
            params={"expected_revision": template_save.json()["record_revision"]},
        )
        profile_list = client.get("/api/v1/label-profiles")
        profile_detail = client.get("/api/v1/label-profiles/tube_2inX1in")
        render_png = client.post(
            "/api/v1/render/png",
            json={"template": "tube_2inX1in", "uid_barcode": "UID-2"},
        )
        resolve = client.post(
            "/api/v1/print/resolve",
            json={"lab": "default", "printer_euid": "default-printer-0001", "uid_barcode": "UID-3"},
        )

    assert printer_detail.status_code == 200
    assert printer_detail.json()["printer_euid"] == "default-printer-0001"
    assert printer_detail.json()["record_revision"] == 0
    assert "printer_id" not in printer_detail.json()
    assert "euid" not in printer_detail.json()
    assert printer_patch.status_code == 200
    assert printer_patch.json()["printer_name"] == "Renamed Printer"
    assert printer_patch.json()["lab_location"] == "Bench 2"
    assert printer_patch.json()["record_revision"] == 1
    assert discover.status_code == 200
    assert discover.json()[0]["printer_euid"]
    assert "printer_id" not in discover.json()[0]
    assert "euid" not in discover.json()[0]
    assert discover.json()[0]["discovery_source"] == "zpl"
    assert missing_lab_discover.status_code == 404
    assert "Create the lab before scanning printers" in missing_lab_discover.json()["detail"]
    assert sync.status_code == 200
    assert sync.json()["printer_euid"] == "default-printer-0001"
    assert "euid" not in sync.json()
    assert template_list.status_code == 200
    assert "tube_2inX1in" in template_list.json()
    assert template_detail.status_code == 200
    assert template_detail.json()["template_name"] == "tube_2inX1in"
    assert template_save.status_code == 200
    assert template_save.json()["template_name"] == "custom"
    assert template_delete.status_code == 200
    assert template_delete.json()["success"] is True
    assert profile_list.status_code == 200
    assert profile_list.json()[0]["profile_name"] == "tube_2inX1in"
    assert profile_detail.status_code == 200
    assert profile_detail.json()["profile_name"] == "tube_2inX1in"
    assert render_png.status_code == 200
    assert render_png.headers["content-type"] == "image/png"
    assert render_png.content == b"png"
    assert resolve.status_code == 200
    assert resolve.json()["printer_euid"] == "default-printer-0001"
    assert "printer_id" not in resolve.json()
    assert "euid" not in resolve.json()
    assert resolve.json()["copies"] == 1


def test_printer_patch_requires_the_revision_from_original_get(monkeypatch, tmp_path):
    app = _admin_app(tmp_path, monkeypatch)
    path = "/api/v1/labs/default/printers/default-printer-0001"
    with _cognito_client(app) as client:
        _authenticate_session(client)
        original = client.get(path)
        revision = original.json()["record_revision"]
        missing = client.patch(path, json={"notes": "unversioned proposal"})
        accepted = client.patch(
            path, json={"notes": "first proposal", "expected_revision": revision}
        )
        stale = client.patch(path, json={"notes": "stale proposal", "expected_revision": revision})
        current = client.get(path)

    assert original.status_code == 200
    assert isinstance(revision, int)
    assert missing.status_code == 409
    assert accepted.status_code == 200
    assert stale.status_code == 409
    assert current.json()["notes"] == "first proposal"
    assert current.json()["record_revision"] == revision + 1


def test_config_and_templates_pages_are_tapdb_only(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    app = _admin_app(tmp_path, monkeypatch)
    with _cognito_client(app) as client:
        _authenticate_session(client)
        config_response = client.get("/config")
        templates_response = client.get("/templates")
    assert "Effective Config" in config_response.text
    assert "Active Config Path" in config_response.text
    assert "Backend Configuration" not in config_response.text
    assert "Add Lab Code" in config_response.text
    assert 'id="config-create-lab-form"' in config_response.text
    assert "/api/v1/labs" in config_response.text
    assert 'data-screen="templates"' in templates_response.text
    assert "Import Local Templates to DynamoDB" not in templates_response.text
    assert __version__ in config_response.text


def test_config_page_redacts_secrets_and_admin_footer_contains_git_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    monkeypatch.setenv("INTERNAL_API_KEY", "internal-secret-token")
    app = _admin_app(tmp_path, monkeypatch)

    with _cognito_client(app) as client:
        _authenticate_session(client)
        config_response = client.get("/config")
        admin_response = client.get("/admin")

    assert config_response.status_code == 200 and admin_response.status_code == 200
    assert app.state.settings.session_secret_key not in config_response.text
    assert "LSMC Login target" in admin_response.text
    assert "Login GUI target" in admin_response.text
    assert "4.12.2" in admin_response.text
    assert "4.12.1" in admin_response.text
    assert "internal-secret-token" not in config_response.text
    assert "configured" in config_response.text
    assert "Active Config Path" in config_response.text
    assert "ref " in admin_response.text
    assert "tag " in admin_response.text
    assert "commit " in admin_response.text
    assert __version__ in admin_response.text


def test_additional_gui_docs_and_auth_routes_have_direct_smokes(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    app = _admin_app(tmp_path, monkeypatch)
    with _cognito_client(app) as client:
        _authenticate_session(client)
        printers_by_lab = client.get("/printers/default")
        missing_lab = client.get("/printers/SS")
        print_page = client.get(
            "/print?lab=default&printer_euid=default-printer-0001&label_zpl_style=tube_2inX1in"
        )
        openapi = client.get("/openapi.json")
        docs = client.get("/docs")
        api_docs = client.get("/api/docs")
        redoc = client.get("/redoc")
        api_redoc = client.get("/api/redoc")
        assert client.get("/api/v1/labs/SS/printers").status_code == 404
        logout_get = client.get("/auth/logout", follow_redirects=False)
        logout_post = client.post("/auth/logout", follow_redirects=False)

    assert printers_by_lab.status_code == 200
    assert 'data-screen="printers"' in printers_by_lab.text
    assert 'data-lab="default"' in printers_by_lab.text
    assert missing_lab.status_code == 200
    assert 'data-lab="SS"' in missing_lab.text
    assert print_page.status_code == 200
    assert 'data-screen="print"' in print_page.text
    assert openapi.status_code == 200
    assert "/api/v1/print/resolve" in openapi.json()["paths"]
    assert docs.status_code == 200
    assert "SwaggerUIBundle" in docs.text
    assert api_docs.status_code == 200
    assert "SwaggerUIBundle" in api_docs.text
    assert redoc.status_code == 200
    assert "redoc.standalone.js" in redoc.text
    assert api_redoc.status_code == 200
    assert "redoc.standalone.js" in api_redoc.text
    assert logout_get.status_code == 302
    assert logout_get.headers["location"].startswith("https://example.com/logout?")
    assert logout_post.status_code == 302
    assert logout_post.headers["location"].startswith("https://example.com/logout?")


def test_printer_scan_stream_reports_progress_and_uses_wait(monkeypatch, tmp_path):
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    observed: dict[str, object] = {}

    def fake_discover(
        self, *, ip_stub, lab, scan_http_port=None, scan_wait=None, progress_callback=None
    ):
        del self
        observed.update(
            {
                "ip_stub": ip_stub,
                "lab": lab,
                "scan_http_port": scan_http_port,
                "scan_wait": scan_wait,
            }
        )
        assert progress_callback is not None
        progress_callback({"kind": "checking", "checked": 0, "total": 254, "ip": "127.0.0.1"})
        progress_callback(
            {
                "kind": "checked",
                "checked": 1,
                "total": 254,
                "ip": "127.0.0.1",
                "open": True,
                "source": "http(80)",
            }
        )
        progress_callback({"kind": "done", "checked": 254, "total": 254})
        return []

    monkeypatch.setattr(ZebraDayClient, "discover_printers", fake_discover)
    app = create_app(auth="none", client=_seed_client(tmp_path, monkeypatch))
    with TestClient(app) as client:
        response = client.get(
            "/config/scan/stream?ip_stub=127.0.0&lab=default&scan_wait=0.2&scan_http_port=80"
        )
        cancel = client.post("/config/scan/cancel?scan_id=missing")

    assert response.status_code == 200
    assert '"kind": "init"' in response.text
    assert '"kind": "checked"' in response.text
    assert '"source": "http(80)"' in response.text
    assert observed == {
        "ip_stub": "127.0.0",
        "lab": "default",
        "scan_http_port": 80,
        "scan_wait": 0.2,
    }
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelling"


def test_cognito_mode_redirects_html_when_unauthenticated(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/printers", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login?next=/printers")


def test_login_page_renders_canonical_auth_cta(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/login?next=/admin")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "location" not in response.headers
    assert "/auth/login?next=/admin" in response.text
    assert "LOCAL" in response.text
    assert "ref " in response.text
    assert "tag " in response.text
    assert "commit " in response.text


def test_cognito_mode_allows_local_docs_without_auth(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        response = test_client.get("/docs", follow_redirects=False)
    assert response.status_code == 200


def test_cognito_mode_still_gates_nonlocal_docs_without_auth(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with TestClient(app, client=("10.10.10.10", 50000)) as test_client:
        response = test_client.get("/docs", follow_redirects=False)
    assert response.status_code == 401


def test_auth_login_redirects_to_cognito_hosted_ui(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    assert app.state.browser_auth.browser.cookie == "__Host-zebra_day_session"
    with _cognito_client(app) as test_client:
        response = test_client.get("/auth/login?next=/admin", follow_redirects=False)
    assert response.status_code == 303
    assert "Secure" in response.headers["set-cookie"]
    assert response.headers["location"].startswith("https://example.com/oauth2/authorize")
    assert "state=" in response.headers["location"]
    assert (
        "redirect_uri=https%3A%2F%2Flocalhost%3A8118%2Fauth%2Fcallback"
        in response.headers["location"]
    )


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("LSMC_AUTH_BROKER_SERVICE_ID", "zebra-day")
    monkeypatch.setenv("ZEBRA_DAY_PUBLIC_BASE_URL", "https://localhost:8118")
    monkeypatch.setenv("LSMC_AUTH_BROKER_CALLBACK_URL", "https://localhost:8118/auth/lsmc/callback")
    monkeypatch.setenv(
        "LSMC_AUTH_BROKER_LOGIN_URL",
        "https://dev.login.lsmc.com:8916/auth/login",
    )
    monkeypatch.setenv(
        "LSMC_AUTH_BROKER_HANDOFF_EXCHANGE_URL",
        "https://dev.login.lsmc.com:8916/auth/handoff/consume",
    )
    monkeypatch.setenv("LSMC_AUTH_BROKER_SERVICE_TOKEN", "zebra-day-service-token")
    monkeypatch.setenv("ZEBRA_FLEET_OBSERVER_SHA256", hashlib.sha256(b"observer").hexdigest())
    binding = {
        "child_id": "zebra-child",
        "subject": "user",
        "service": "zebra-day",
        "expires_at": int(time()) + 600,
    }
    handoff = {
        "service": "zebra-day",
        "return_url": "https://localhost:8118/auth/lsmc/callback",
        "staff_session": binding,
        "user": {
            "canonical_user_id": "user",
            "email": "operator@lsmc.com",
            "display_name": "Operator",
            "groups": ["lsmc:global-admin"],
            "roles": [],
            "service_entitlements": [],
        },
    }
    decisions = {
        "introspect": Mock(return_value=httpx.Response(200, json={"staff_session": binding})),
        "revoke": Mock(
            return_value=httpx.Response(200, json={"child_id": "zebra-child", "status": "revoked"})
        ),
    }

    async def post(self, url, *, json, headers):
        assert url == "https://dev.login.lsmc.com:8916/auth/handoff/consume"
        assert headers == {
            "Authorization": "Bearer zebra-day-service-token",
            "X-LSMC-Service-ID": "zebra-day",
        }
        if json == {"code": "handoff-code"}:
            return httpx.Response(200, json=handoff)
        action = json["session"]["action"]
        assert json == {"session": {"action": action, "child_id": "zebra-child", "subject": "user"}}
        return decisions[action]()

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    app = create_app(auth="external_broker", client=_seed_client(tmp_path, monkeypatch))
    with TestClient(app, base_url="https://localhost:8118", follow_redirects=False) as client:
        yield SimpleNamespace(client=client, handoff=handoff, **decisions)


def _hosted_login(client):
    login = client.get("/auth/login?next=/printers")
    assert login.status_code == 302
    login_url = urlparse(login.headers["location"])
    assert f"{login_url.scheme}://{login_url.netloc}{login_url.path}" == (
        "https://dev.login.lsmc.com:8916/auth/login"
    )
    query = parse_qs(login_url.query)
    assert query["service"] == ["zebra-day"]
    assert query["next"] == ["/printers"]
    assert query["callback_url"] == ["https://localhost:8118/auth/lsmc/callback"]
    return f"/auth/lsmc/callback?code=handoff-code&state={query['state'][0]}"


@pytest.fixture
def operator(hosted):
    client = hosted.client
    callback = client.get(_hosted_login(client))
    assert callback.status_code == 302
    assert callback.headers["location"] == "/printers"
    assert "Secure" in callback.headers["set-cookie"]
    assert "HttpOnly" in callback.headers["set-cookie"]
    return hosted


@pytest.mark.parametrize(
    "mismatch",
    [
        {"service": "another-service"},
        {"return_url": "https://other.invalid/auth/lsmc/callback"},
        {"access_purpose": "commercial_buyer"},
        {"recipient_identity": {}},
        {"staff_session": None},
        {"staff_session": {"subject": "other"}},
        {"staff_session": {"service": "other"}},
        {"staff_session": {"expires_at": True}},
        {"staff_session": {"child_id": ""}},
        {"staff_session": {"parent_id": "unexpected"}},
    ],
)
def test_staff_handoff_rejects_mismatched_binding(hosted, mismatch):
    if isinstance(mismatch.get("staff_session"), dict):
        hosted.handoff["staff_session"].update(mismatch["staff_session"])
    else:
        hosted.handoff.update(mismatch)
    callback = hosted.client.get(_hosted_login(hosted.client))
    assert callback.headers["location"] == "/auth/error?reason=auth_error"
    assert hosted.client.get("/my_health").status_code == 401


def test_expired_staff_handoff_cannot_start_a_cookie(hosted):
    hosted.handoff["staff_session"]["expires_at"] = 1
    callback = hosted.client.get(_hosted_login(hosted.client))
    assert callback.headers["location"] == "/auth/error?reason=session_expired"
    assert hosted.client.get("/my_health").status_code == 401


def test_staff_sign_ins_are_isolated_and_accepted_sessions_are_rechecked(hosted):
    client = hosted.client
    first, second = _hosted_login(client), _hosted_login(client)
    assert client.get(first).headers["location"] == "/printers"
    assert client.get(first).headers["location"] == "/auth/error?reason=state_mismatch"
    hosted.handoff.pop("staff_session")
    assert client.get(second).headers["location"] == "/auth/error?reason=auth_error"
    health = client.get("/my_health")
    assert health.status_code == 200
    principal = health.json()["principal"]
    assert principal["email"] == "operator@lsmc.com"
    assert principal["roles"] == ["ADMIN", "OPERATOR"]
    assert principal["auth_mode"] == "external_broker"
    assert "zebra-child" not in health.text
    assert client.get("/printers").status_code == 200
    assert hosted.introspect.call_count == 2


@pytest.mark.parametrize("path", ["/printers", "/generated/preview.png", "/tapdb/"])
def test_ended_session_sends_protected_pages_to_deliberate_sign_in(operator, path):
    operator.introspect.return_value = httpx.Response(401, json={"detail": "staff_session_ended"})
    response = operator.client.get(path)
    assert response.headers["location"] == f"/login?next={path}"
    assert "LSMC Login" in operator.client.get(response.headers["location"]).text
    assert operator.client.get("/my_health").status_code == 401
    operator.introspect.assert_called_once()


@pytest.mark.parametrize(
    ("status", "detail"), [(401, "staff_session_ended"), (403, "staff_access_denied")]
)
def test_ended_or_denied_session_blocks_api_writes(operator, status, detail):
    operator.introspect.return_value = httpx.Response(status, json={"detail": detail})
    response = operator.client.post("/api/v1/print", json={})
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert operator.client.get("/my_health").status_code == 401
    operator.introspect.assert_called_once()


@pytest.mark.parametrize(
    "fault",
    [
        httpx.Response(401, json={"detail": "registered service credential required"}),
        httpx.Response(403, json={"detail": "registered service credential denied"}),
        httpx.Response(503),
        httpx.Response(200, json={"staff_session": {}}),
        httpx.Response(200, text="invalid"),
        httpx.ConnectError("offline"),
    ],
)
def test_uncertain_staff_authority_disallows_access_and_retains_retry(operator, fault):
    operator.introspect.side_effect = [fault]
    response = operator.client.get("/my_health")
    assert response.status_code == 503
    assert response.json() == {"detail": "staff_session_unavailable"}
    operator.introspect.side_effect = None
    assert operator.client.get("/my_health").status_code == 200


def test_machine_scope_is_independent_of_a_browser_cookie(operator):
    headers = {"Authorization": "Bearer observer"}
    assert operator.client.get("/obs_documentation", headers=headers).status_code == 200
    assert operator.client.post("/api/v1/print", headers=headers, json={}).status_code == 403
    operator.introspect.assert_not_called()


def test_hosted_sign_out_requires_current_form_and_matching_revocation_receipt(operator):
    client = operator.client
    path = "/auth/logout"
    form = client.get(path)
    assert form.status_code == 200
    csrf = re.search(r'name="csrf" value="([^"]+)"', form.text).group(1)
    headers = {"Origin": "https://localhost:8118"}
    assert client.post(path, data={"csrf": csrf}).status_code == 403
    assert client.post(path, headers=headers, data={"csrf": "other"}).status_code == 403
    operator.revoke.assert_not_called()
    operator.revoke.side_effect = [
        httpx.Response(200, json={"child_id": "other", "status": "revoked"}),
        httpx.ConnectError("broker offline"),
    ]
    for _ in range(2):
        assert client.post(path, headers=headers, data={"csrf": csrf}).status_code == 503
        assert "__Host-zebra_day_session.generation" not in client.cookies
    operator.revoke.side_effect = None
    result = client.post(path, headers=headers, data={"csrf": csrf})
    assert result.status_code == 303
    assert result.headers["location"] == "/login"
    assert client.get("/my_health").status_code == 401
    assert client.get(path).headers["location"] == "/login"


def test_sign_out_fences_both_pending_and_already_redeemed_callbacks(operator):
    client = operator.client
    pending = _hosted_login(client)
    late_cookie = next(c for c in client.cookies.jar if c.name == "__Host-zebra_day_session")
    form = client.get("/auth/logout")
    csrf = re.search(r'name="csrf" value="([^"]+)"', form.text).group(1)
    result = client.post(
        "/auth/logout", headers={"Origin": "https://localhost:8118"}, data={"csrf": csrf}
    )
    assert result.status_code == 303
    assert client.get(pending).headers["location"] == "/auth/error?reason=state_mismatch"
    # Deliver an older successful callback's session cookie after logout.
    client.cookies.jar.set_cookie(late_cookie)
    assert client.get("/my_health").status_code == 401
    operator.introspect.assert_called_once()
    assert client.get(_hosted_login(client)).headers["location"] == "/printers"
    assert client.get("/my_health").status_code == 200


def _logout_form(client):
    page = client.get("/auth/logout")
    return re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)


def _leave_hosted(client, csrf):
    return client.post(
        "/auth/logout", headers={"Origin": "https://localhost:8118"}, data={"csrf": csrf}
    )


@pytest.mark.parametrize("expired_locally", [False, True])
def test_confirmed_exit_fences_earlier_attempts_even_when_already_ended(
    operator, monkeypatch, expired_locally
):
    client = operator.client
    pending = _hosted_login(client)
    csrf = _logout_form(client)
    if expired_locally:
        deadline = int(csrf.partition(".")[0])
        monkeypatch.setattr(browser_auth, "time", lambda: deadline)
        monkeypatch.setattr(
            browser_auth, "_bound_record", Mock(side_effect=InvalidCredentials("expired"))
        )
    else:
        operator.revoke.return_value = httpx.Response(401, json={"detail": "staff_session_ended"})
    assert _leave_hosted(client, csrf.replace(".", ".x")).status_code == 403
    assert "__Host-zebra_day_session.generation" not in client.cookies
    assert _leave_hosted(client, csrf).status_code == 303
    assert "__Host-zebra_day_session.generation" in client.cookies
    assert "__Host-zebra_day_session" not in client.cookies
    assert client.get(pending).headers["location"] == "/auth/error?reason=state_mismatch"
    assert operator.revoke.call_count == (0 if expired_locally else 1)


def test_missing_session_cannot_confirm_sign_out(operator):
    client = operator.client
    csrf = _logout_form(client)
    client.cookies.delete("__Host-zebra_day_session")
    assert _leave_hosted(client, csrf).status_code == 401
    assert "__Host-zebra_day_session.generation" not in client.cookies
    operator.revoke.assert_not_called()


def test_later_login_and_pending_attempt_outlive_the_previous_marker(operator, monkeypatch):
    client = operator.client
    name = "__Host-zebra_day_session.generation"
    lifetime = browser_auth.SESSION_LIFETIME + browser_auth.LOGIN_LIFETIME
    monkeypatch.setattr(browser_auth, "time", lambda: time() - lifetime + 10)
    assert _leave_hosted(client, _logout_form(client)).status_code == 303
    deadline = int(client.cookies[name].partition(".")[0])
    monkeypatch.setattr(browser_auth, "time", lambda: deadline - 1)
    assert client.get(_hosted_login(client)).headers["location"] == "/printers"
    pending = _hosted_login(client)
    client.cookies.delete(name)
    monkeypatch.setattr(browser_auth, "time", lambda: deadline)
    assert client.get("/my_health").status_code == 200
    assert client.get(pending).headers["location"] == "/printers"
    assert name not in client.cookies
    assert client.get("/my_health").status_code == 200
    late = next(c for c in client.cookies.jar if c.name == "__Host-zebra_day_session")
    assert _leave_hosted(client, _logout_form(client)).status_code == 303
    client.cookies.jar.set_cookie(late)
    assert client.get("/my_health").status_code == 401


def test_early_marker_removal_cannot_reopen_access(operator):
    client = operator.client
    assert _leave_hosted(client, _logout_form(client)).status_code == 303
    assert client.get(_hosted_login(client)).headers["location"] == "/printers"
    client.cookies.delete("__Host-zebra_day_session.generation")
    assert client.get("/my_health").status_code == 401


def test_auth_error_page_does_not_render_dashboard(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/auth/error?reason=token_validation_failed")
    assert response.status_code == 401
    assert "Token validation failed" in response.text
    assert "LOCAL" in response.text
    assert 'data-testid="auth-error-card"' in response.text
    assert "Zebra Day Dashboard" not in response.text
    assert 'data-testid="auth-error-login"' in response.text
    assert "ref " in response.text
    assert "tag " in response.text


def test_auth_error_reason_auth_error_returns_sign_in_page(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/auth/error?reason=auth_error")
    assert response.status_code == 403
    assert "/auth/login" in response.text
    assert 'data-testid="auth-error-login"' in response.text


def test_auth_error_reason_blocked_domain_returns_domain_message(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/auth/error?reason=blocked_domain")
    assert response.status_code == 403
    assert "Email domain not allowed" in response.text


def test_auth_callback_redirects_to_blocked_domain_for_disallowed_email(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "atlas-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@gmail.com", "name": "Admin User"},
    )
    with _cognito_client(app) as test_client:
        login_response = test_client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(login_response.headers["location"]).query)["state"][0]
        response = test_client.get(
            f"/auth/callback?code=code-123&state={state}",
            follow_redirects=False,
        )
    assert response.status_code == 302
    assert response.headers["location"] == "/auth/error?reason=blocked_domain"


def test_environment_chrome_can_be_disabled_by_config(tmp_path, monkeypatch):
    _set_xdg(monkeypatch, tmp_path, deployment="qa-1")
    config_path = tmp_path / "config" / "zebra_day" / "zebra-day-config-qa-1.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        "ui:\n  show_environment_chrome: false\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    app = create_app(auth="none", client=_seed_client(tmp_path, monkeypatch, deployment="qa-1"))

    with TestClient(app) as client:
        response = client.get("/login")

    assert response.status_code == 200
    assert (
        "background: #21ca91; color: #ffffff; display: flex; align-items: center; justify-content: center; font-size: 0.65rem; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase;"
        not in response.text
    )


def test_auth_callback_persists_groups_and_roles(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "atlas-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Admin User"},
    )
    with _cognito_client(app) as test_client:
        _authenticate_session(test_client)
        response = test_client.get("/my_health")
    principal = response.json()["principal"]
    assert principal["email"] == "admin@example.com"
    assert principal["cognito_groups"] == ["zebra-day-admin"]
    assert principal["roles"] == ["ADMIN", "OPERATOR"]


def test_auth_callback_without_state_redirects_to_state_mismatch(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "atlas-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Admin User"},
    )
    with _cognito_client(app) as test_client:
        test_client.get("/auth/login?next=/printers", follow_redirects=False)
        response = test_client.get("/auth/callback?code=valid-code", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/auth/error?reason=state_mismatch"


def test_cognito_session_expired_after_signing_key_rotation_redirects_to_error(
    tmp_path, monkeypatch
):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "atlas-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Admin User"},
    )
    with _cognito_client(app) as test_client:
        _authenticate_session(test_client)
        binding = app.state.browser_auth
        sessions = replace(
            binding.browser.sessions, signing_key=b"rotated-signing-key-for-isolated-browser-test"
        )
        app.state.browser_auth = replace(
            binding, browser=replace(binding.browser, sessions=sessions)
        )
        response = test_client.get("/printers", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/auth/error?reason=session_expired"


def test_cognito_mode_keeps_api_routes_unauthorized_without_session(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com", "name": "Example User"},
    )
    with _cognito_client(app) as test_client:
        response = test_client.get("/api/v1/config")
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_cognito_sessions_are_isolated_across_clients(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "atlas-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Admin User"},
    )
    with _cognito_client(app) as client_a:
        client_b = _cognito_client(app)
        _authenticate_session(client_a)
        _authenticate_session(client_b)

        first_session = client_a.get("/my_health")
        second_session = client_b.get("/my_health")
        assert first_session.status_code == 200
        assert second_session.status_code == 200
        assert first_session.json()["principal"]["email"] == "admin@example.com"
        assert second_session.json()["principal"]["email"] == "admin@example.com"

        logout = client_a.get("/auth/logout", follow_redirects=False)
        assert logout.status_code == 302

        assert client_a.get("/my_health").status_code == 401
        assert client_b.get("/my_health").status_code == 200


def test_admin_route_requires_admin_role(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={
            "sub": "user",
            "username": "operator-user",
            "cognito:groups": ["zebra-day-operator"],
        },
        profile_claims={"email": "user@example.com", "name": "Standard User"},
    )
    with _cognito_client(app) as test_client:
        _authenticate_session(test_client)
        response = test_client.get("/admin", follow_redirects=False)
        denied = test_client.get("/auth/error?reason=not_authorized")
    assert response.status_code == 302
    assert response.headers["location"] == "/auth/error?reason=not_authorized"
    assert denied.status_code == 403
    assert "Admin access required" in denied.text


def test_admin_route_allows_admin_user(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "username": "admin-user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "admin@example.com", "name": "Admin User"},
    )
    with _cognito_client(app) as test_client:
        _authenticate_session(test_client)
        response = test_client.get("/admin")
    assert response.status_code == 200
    assert 'data-testid="admin-console-title"' in response.text


@pytest.mark.parametrize("failure,expected", [("nonce", 302), ("invalid", 302), ("offline", 503)])
def test_failed_login_never_issues_a_session(tmp_path, monkeypatch, failure, expected):
    from daylily_auth_cognito.errors import InvalidCredentials, Unavailable
    from daylily_auth_cognito.runtime import CognitoVerifier

    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "cognito:groups": ["zebra-day-admin"]},
        profile_claims={"email": "user@example.com", "nonce": "wrong"},
    )

    def fail(*args, **kwargs):
        raise Unavailable("outage") if failure == "offline" else InvalidCredentials("rejected")

    if failure != "nonce":
        monkeypatch.setattr(CognitoVerifier, "verify_login", fail)
    with _cognito_client(app) as client:
        start = client.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
        response = client.get(
            "/auth/callback", params={"code": "code", "state": state}, follow_redirects=False
        )
        assert response.status_code == expected
        if expected == 302:
            assert response.headers["location"] == "/auth/error?reason=token_validation_failed"
        assert app.state.browser_auth.browser.cookie not in client.cookies
        assert client.get("/my_health").status_code == 401


def test_operator_has_view_but_cannot_manage_printer(tmp_path, monkeypatch):
    app = _make_cognito_app(
        tmp_path,
        monkeypatch,
        claims={"sub": "user", "cognito:groups": ["zebra-day-operator"]},
        profile_claims={"email": "user@example.com"},
    )
    with _cognito_client(app) as client:
        _authenticate_session(client)
        path = "/api/v1/labs/default/printers/default-printer-0001"
        original = client.get(path)
        assert original.status_code == 200
        revision = original.json()["record_revision"]
        denied = client.patch(path, json={"expected_revision": revision, "notes": "denied change"})
        assert denied.status_code == 403
