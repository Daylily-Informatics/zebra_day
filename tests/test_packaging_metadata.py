from __future__ import annotations

import tomllib
from pathlib import Path


def test_pyproject_pins_release_train_dependencies() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))

    from zebra_day.web.login_contract import LOGIN_SERVICE_VERSION

    assert LOGIN_SERVICE_VERSION == "4.5.18"
    dependencies = data["project"]["dependencies"]
    assert "cli-core-yo==3.0.3" in dependencies
    assert "meridian-euid==2.0.2" in dependencies
    assert "daylily-auth-cognito[web,cli]==4.0.0" in dependencies
    assert "daylily-tapdb==15.0.2.1" in dependencies
    assert all("daylily-cognito" not in dependency for dependency in dependencies)
