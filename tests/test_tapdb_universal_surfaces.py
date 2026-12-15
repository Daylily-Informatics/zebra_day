from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
import yaml
from fastapi.testclient import TestClient

from tests.fakes import sample_repository
from tests.runtime_config import configured_data, select_config, tapdb_target
from zebra_day.client import ZebraDayClient
from zebra_day.settings import ZebraDaySettings
from zebra_day.web.app import create_app


def _set_xdg(monkeypatch, tmp_path, deployment: str = "local") -> None:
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
        yaml.safe_dump(configured_data(tmp_path, deployment)),
        encoding="utf-8",
    )


def _route_paths(app) -> set[str]:
    paths: set[str] = set()
    for route in app.routes:
        effective_contexts = getattr(route, "effective_route_contexts", None)
        if effective_contexts:
            paths.update(
                str(getattr(context, "path", "") or "").strip()
                for context in effective_contexts()
                if str(getattr(context, "path", "") or "").strip()
            )
            continue
        path = str(getattr(route, "path", "") or "").strip()
        if path:
            paths.add(path)
    return paths


def _configured_app(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path)
    settings = ZebraDaySettings.from_context()
    tapdb_target(settings, monkeypatch)
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")
    return create_app(
        auth="none",
        client=ZebraDayClient(settings=settings, repository=sample_repository()),
    )


def test_configured_app_mounts_tapdb_web_and_root_dag(monkeypatch, tmp_path) -> None:
    app = _configured_app(monkeypatch, tmp_path)
    mounts = {
        str(getattr(route, "path", "")) for route in app.routes if getattr(route, "app", None)
    }
    paths = _route_paths(app)

    assert "/tapdb" in mounts
    assert "/api/dag/v2/search" in paths
    assert "/api/dag/manifest" in paths
    assert app.state.tapdb_universal_configured is True

    with TestClient(app) as client:
        tapdb = client.get("/tapdb/", follow_redirects=False)
        manifest = client.get("/api/dag/manifest")

    assert tapdb.status_code == 302
    assert tapdb.headers["location"] == "/login?next=/tapdb/"
    assert manifest.status_code == 200
    assert manifest.json()["service_id"] == "zebra-day"


def test_host_bridge_keeps_auth_while_inner_gui_runs_its_lifespan(monkeypatch, tmp_path):
    app = _configured_app(monkeypatch, tmp_path)
    gui = app.state.tapdb_gui.app
    events = []

    @asynccontextmanager
    async def gui_lifespan(application):
        assert application is gui
        events.append("startup")
        try:
            yield
        finally:
            events.append("shutdown")

    monkeypatch.setattr(gui.router, "lifespan_context", gui_lifespan)
    with TestClient(app) as client:
        assert events == ["startup"]
        response = client.get("/tapdb/api/dag/manifest")
        assert response.status_code == 401
        assert response.json()["detail"] == "host_session_required"
    assert events == ["startup", "shutdown"]


def test_anonymous_mode_cannot_supply_embedded_tapdb_write_identity():
    from types import SimpleNamespace

    from zebra_day.web.tapdb_surfaces import _host_user

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(auth_mode="none")))
    )
    assert _host_user(request) is None


def test_obs_services_advertises_tapdb_dag_when_configured(monkeypatch, tmp_path) -> None:
    app = _configured_app(monkeypatch, tmp_path)

    with TestClient(app) as client:
        response = client.get("/obs_services")

    assert response.status_code == 200
    payload = response.json()
    paths = {item["path"] for item in payload["endpoints"]}
    assert "/api/dag/v2/object/{euid}" in paths
    assert "/api/dag/v2/search" in paths
    assert payload["dag_v2"]["service_id"] == "zebra-day"
    assert payload["dag_v2"]["contract"] == "dag:v2"
    assert "tapdb.dag_v2" in payload["extensions"]
    assert payload["dag_v2"]["features"]["typed_external_identifiers"] is True


def test_missing_tapdb_config_blocks_startup(monkeypatch, tmp_path) -> None:
    _set_xdg(monkeypatch, tmp_path)
    settings = ZebraDaySettings.from_context()
    monkeypatch.setattr("zebra_day.web.app.get_local_ip", lambda: "192.168.1.10")

    with pytest.raises(FileNotFoundError, match="TapDB config file is required"):
        create_app(
            auth="none", client=ZebraDayClient(settings=settings, repository=sample_repository())
        )
