"""Explicit file selections for isolated Zebra settings and CLI fixtures."""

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
