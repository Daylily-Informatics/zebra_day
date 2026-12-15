"""Explicit file selections for isolated Zebra settings and CLI fixtures."""

import json
from pathlib import Path

import yaml

from zebra_day.settings import build_default_config_template


def select_config(monkeypatch, root: Path, deployment: str) -> Path:
    path = root / "config" / "zebra_day" / f"zebra-day-config-{deployment}.yaml"
    monkeypatch.setenv("ZEBRA_DAY_CONFIG_PATH", str(path))
    monkeypatch.setenv("ZEBRA_DAY_DEPLOYMENT_CODE", deployment)
    monkeypatch.delenv("DEPLOYMENT_CODE", raising=False)
    monkeypatch.delenv("LSMC_DEPLOYMENT_CODE", raising=False)
    monkeypatch.delenv("CONDA_DEFAULT_ENV", raising=False)
    return path


def configured_data(root: Path, deployment: str) -> dict:
    payload = yaml.safe_load(build_default_config_template(deployment))
    payload["tapdb"].update(
        config_path=str(root / "tapdb.yaml"),
        domain_registry_path=str(root / "domains.json"),
        prefix_ownership_registry_path=str(root / "prefixes.json"),
    )
    return payload


def tapdb_target(settings, monkeypatch):
    """Mount the TapDB 18 host bridge and DAG v2 without starting a database."""
    import shutil

    from daylily_tapdb.web.bridge import TapdbHostBridgeMount
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    etc = Path(__file__).resolve().parents[1] / "zebra_day" / "etc"
    shutil.copyfile(etc / "domain_code_registry.json", settings.tapdb_domain_registry_path)
    shutil.copyfile(
        etc / "prefix_ownership_registry.json", settings.tapdb_prefix_ownership_registry_path
    )
    config = {
        "meta": {
            "config_version": 4,
            "issuance_profile": json.loads((etc / "meridian_simulator_profile.json").read_text()),
            "governance_authorization": {
                "deployment_environment": "test",
                "reserved_for": "Meridian Registry",
            },
            "client_id": settings.tapdb_client_id,
            "database_name": settings.tapdb_database_name,
            "owner_repo_name": settings.tapdb_owner_repo_name,
            "domain_registry_path": str(settings.tapdb_domain_registry_path),
            "prefix_ownership_registry_path": str(settings.tapdb_prefix_ownership_registry_path),
        },
        "target": {
            "engine_type": "local",
            "host": "localhost",
            "port": 5533,
            "ui_port": 8000,
            "user": "tapdb_runtime",
            "password": "",
            "database": "zebra_day",
            "schema_name": settings.tapdb_schema_name,
            "domain_code": settings.tapdb_domain_code,
            "tenant_id": None,
            "additional_tenant_ids": [],
            "allow_global_claims": True,
        },
        "safety": {"safety_tier": "local", "destructive_operations": "confirm_required"},
    }
    settings.tapdb_config_path.write_text(yaml.safe_dump(config))
    settings.tapdb_config_path.chmod(0o600)
    embedded = FastAPI()

    @embedded.get("/", response_class=HTMLResponse)
    def home():
        return "<h1>Zebra Day TapDB</h1>"

    monkeypatch.setattr(
        "zebra_day.web.tapdb_surfaces.create_tapdb_gui_app",
        lambda *, config_path, host_bridge: TapdbHostBridgeMount(embedded, host_bridge),
    )
    return config
