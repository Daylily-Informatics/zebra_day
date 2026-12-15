from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.runtime_config import configured_data, select_config
from zebra_day import paths as xdg
from zebra_day.settings import (
    ZebraDaySettings,
    _resolve_deployment_chrome,
    _stable_deployment_color_hex,
    build_default_config_template,
    validate_settings_yaml,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _set_xdg(monkeypatch, tmp_path, deployment="stage-1") -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    select_config(monkeypatch, tmp_path, deployment)
    monkeypatch.setenv("ZEBRA_DAY_SESSION_SECRET", f"test-secret-{deployment}")
    monkeypatch.setenv("CONDA_DEFAULT_ENV", f"ZEBRA_DAY-{deployment}")


def _default_payload(deployment: str) -> dict:
    return yaml.safe_load(build_default_config_template(deployment).decode("utf-8"))


def _write_config(path: Path, deployment: str, payload: dict | None = None) -> dict:
    resolved = payload or _default_payload(deployment)
    for field, value in configured_data(path.parent, deployment)["tapdb"].items():
        if field.endswith("_path") and resolved["tapdb"][field] == "":
            resolved["tapdb"][field] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(resolved, sort_keys=False), encoding="utf-8")
    return resolved


def test_default_config_template_is_valid_yaml(monkeypatch):
    monkeypatch.setenv("ZEBRA_DAY_SESSION_SECRET", "explicit-test-secret")
    content = build_default_config_template("dev").decode("utf-8")
    payload = yaml.safe_load(content)
    assert {
        f"tapdb.{field} is required"
        for field in ("config_path", "domain_registry_path", "prefix_ownership_registry_path")
    }.issubset(validate_settings_yaml(content))
    assert "database_name: zebra-day-dev" in content
    assert "zebra-day-admin: ADMIN" in content
    assert "deployment:" in content
    assert not payload["authentication"]["session_secret_key"]
    assert payload["authentication"]["cognito_region"] == ""
    assert payload["authentication"]["cognito_user_pool_id"] == ""
    assert payload["authentication"]["cognito_app_client_id"] == ""
    assert payload["authentication"]["cognito_domain"] == ""
    assert payload["authentication"]["external_broker"]["service_id"] == "zebra-day"
    assert payload["authentication"]["allowed_email_domains"] == [
        "lsmc.com",
        "lsmc.bio",
        "lsmc.life",
        "daylilyinformatics.com",
    ]
    assert payload["authentication"]["default_tenant_id"] == "00000000-0000-0000-0000-000000000000"
    assert payload["authentication"]["auto_provision_allowed_domains"] == ["lsmc.com"]
    assert payload["tapdb"]["owner_repo_name"] == "zebra-day"
    assert payload["tapdb"]["domain_code"] == "Z"
    assert "env" not in payload["tapdb"]
    assert payload["tapdb"]["config_path"] == ""
    assert payload["tapdb"]["physical_database"] == "tapdb_dev"
    assert isinstance(payload["tapdb"]["domain_registry_path"], str)
    assert isinstance(payload["tapdb"]["prefix_ownership_registry_path"], str)
    assert payload["ui"]["show_environment_chrome"] is True


def test_deployment_color_vectors_match_the_canonical_contract():
    assert _stable_deployment_color_hex("510x2") == "#4321ca"
    assert _stable_deployment_color_hex("inflec3") == "#7521ca"
    assert _stable_deployment_color_hex("production") == "#ca2183"


def test_settings_from_context_uses_env_paths(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="qa-1")
    explicit_config = tmp_path / "custom" / "zebra-day-config-qa-1.yaml"
    monkeypatch.setenv("ZEBRA_DAY_CONFIG_PATH", str(explicit_config))
    tapdb_config_path = tmp_path / "tapdb" / "zebra-day" / "zebra-day-qa-1" / "tapdb-config.yaml"
    domain_registry_path = tmp_path / "tapdb-registry" / "domain_code_registry.json"
    prefix_registry_path = tmp_path / "tapdb-registry" / "prefix_ownership_registry.json"
    payload = _default_payload("qa-1")
    payload["tapdb"]["config_path"] = str(tapdb_config_path)
    payload["tapdb"]["domain_registry_path"] = str(domain_registry_path)
    payload["tapdb"]["prefix_ownership_registry_path"] = str(prefix_registry_path)
    _write_config(explicit_config, "qa-1", payload)

    settings = ZebraDaySettings.from_context()

    assert settings.deployment_code == "qa-1"
    assert settings.deployment_name == "qa-1"
    assert settings.deployment_color == _stable_deployment_color_hex("qa-1")
    assert settings.deployment_is_production is False
    assert settings.config_path == explicit_config
    assert settings.tapdb_database_name == "zebra-day-qa-1"
    assert settings.tapdb_owner_repo_name == "zebra-day"
    assert settings.tapdb_domain_code == "Z"
    assert settings.tapdb_domain_registry_path == domain_registry_path
    assert settings.tapdb_prefix_ownership_registry_path == prefix_registry_path
    assert settings.tapdb_config_path == tapdb_config_path


def test_settings_merge_file_values(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="prodx")
    config_path = xdg.get_config_file_path()
    tapdb_config_path = tmp_path / "tapdb" / "tapdb-prod-custom.yaml"
    domain_registry_path = tmp_path / "tapdb-registry" / "domain_code_registry.json"
    prefix_registry_path = tmp_path / "tapdb-registry" / "prefix_ownership_registry.json"
    payload = _default_payload("prodx")
    payload["service"].update({"host": "localhost", "port": 8119})
    payload["authentication"].update(
        {
            "mode": "none",
            "cognito_region": "us-west-2",
            "cognito_user_pool_id": "pool-123",
            "cognito_app_client_id": "client-123",
            "cognito_domain": "example.auth.us-west-2.amazoncognito.com",
        }
    )
    payload["tapdb"].update(
        {
            "database_name": "zebra-day-prod-custom",
            "config_path": str(tapdb_config_path),
            "domain_registry_path": str(domain_registry_path),
            "prefix_ownership_registry_path": str(prefix_registry_path),
        }
    )
    payload["deployment"].update({"name": "sandbox-g", "color": "#123456"})
    _write_config(config_path, "prodx", payload)

    settings = ZebraDaySettings.from_context()

    assert settings.host == "localhost"
    assert settings.port == 8119
    assert settings.auth_mode == "none"
    assert settings.session_secret_key
    assert settings.cognito_region == "us-west-2"
    assert settings.cognito_user_pool_id == "pool-123"
    assert settings.cognito_app_client_id == "client-123"
    assert settings.cognito_domain == "example.auth.us-west-2.amazoncognito.com"
    assert settings.allowed_email_domains == [
        "lsmc.com",
        "lsmc.bio",
        "lsmc.life",
        "daylilyinformatics.com",
    ]
    assert settings.cognito_default_tenant_id == "00000000-0000-0000-0000-000000000000"
    assert settings.cognito_auto_provision_allowed_domains == ["lsmc.com"]
    assert settings.tapdb_database_name == "zebra-day-prod-custom"
    assert settings.tapdb_config_path == tapdb_config_path
    assert settings.tapdb_domain_registry_path == domain_registry_path
    assert settings.tapdb_prefix_ownership_registry_path == prefix_registry_path
    assert settings.tapdb_owner_repo_name == "zebra-day"
    assert settings.tapdb_domain_code == "Z"
    assert settings.ui_show_environment_chrome is True
    assert settings.deployment == {
        "name": "sandbox-g",
        "color": "#123456",
        "is_production": False,
    }


def test_settings_env_overrides_cognito_file_values(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="prodx")
    config_path = xdg.get_config_file_path()
    payload = _default_payload("prodx")
    payload["authentication"].update(
        {
            "cognito_region": "us-east-1",
            "cognito_user_pool_id": "pool-file",
            "cognito_app_client_id": "client-file",
            "cognito_domain": "example.file.auth.us-west-2.amazoncognito.com",
        }
    )
    _write_config(config_path, "prodx", payload)
    monkeypatch.setenv("COGNITO_REGION", "us-west-2")
    monkeypatch.setenv("COGNITO_USER_POOL_ID", "pool-env")
    monkeypatch.setenv("COGNITO_APP_CLIENT_ID", "client-env")
    monkeypatch.setenv("COGNITO_DOMAIN", "example.env.auth.us-west-2.amazoncognito.com")

    settings = ZebraDaySettings.from_context()

    assert settings.cognito_region == "us-west-2"
    assert settings.cognito_user_pool_id == "pool-env"
    assert settings.cognito_app_client_id == "client-env"
    assert settings.cognito_domain == "example.env.auth.us-west-2.amazoncognito.com"


def test_settings_accepts_external_broker_mode(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="broker")
    config_path = xdg.get_config_file_path()
    payload = _default_payload("broker")
    payload["authentication"]["mode"] = "external_broker"
    payload["authentication"]["external_broker"].update(
        {
            "service_id": "zebra-day",
            "login_url": "https://dev.login.lsmc.com/auth/login",
            "handoff_exchange_url": "https://dev.login.lsmc.com/auth/handoff/consume",
            "service_token": "zebra-day-service-token",
            "callback_url": "https://localhost:8118/auth/lsmc/callback",
            "logout_url": "https://dev.login.lsmc.com/auth/logout",
        }
    )
    _write_config(config_path, "broker", payload)

    settings = ZebraDaySettings.from_context()

    assert settings.auth_mode == "external_broker"
    assert settings.external_broker_service_id == "zebra-day"
    assert settings.external_broker_service_token == "zebra-day-service-token"
    assert settings.external_broker_login_url == "https://dev.login.lsmc.com/auth/login"
    assert settings.external_broker_callback_url == "https://localhost:8118/auth/lsmc/callback"


def test_settings_rejects_schemeful_cognito_domain(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="prodx")
    config_path = xdg.get_config_file_path()
    payload = _default_payload("prodx")
    payload["authentication"]["cognito_domain"] = "https://example.auth.us-west-2.amazoncognito.com"
    _write_config(config_path, "prodx", payload)

    with pytest.raises(ValueError, match="bare host"):
        ZebraDaySettings.from_context()


def test_validate_settings_yaml_requires_tapdb_config_path() -> None:
    content = (
        "service:\n"
        "  host: 0.0.0.0\n"
        "  port: 8118\n"
        "authentication:\n"
        "  mode: cognito\n"
        "  session_secret_key: secret\n"
        "  allowed_email_domains:\n"
        "    - lsmc.com\n"
        "  default_tenant_id: 00000000-0000-0000-0000-000000000000\n"
        "  auto_provision_allowed_domains:\n"
        "    - lsmc.com\n"
        "tapdb:\n"
        "  client_id: zebra-day\n"
        "  owner_repo_name: zebra-day\n"
        "  domain_code: Z\n"
        "  database_name: zebra-day-local\n"
        "  domain_registry_path: /explicit/tapdb/domain_code_registry.json\n"
        "  prefix_ownership_registry_path: /explicit/tapdb/prefix_ownership_registry.json\n"
    )

    assert "tapdb.config_path is required" in validate_settings_yaml(content)


def test_validate_settings_yaml_requires_tapdb_registry_paths() -> None:
    content = (
        "service:\n"
        "  host: 0.0.0.0\n"
        "  port: 8118\n"
        "authentication:\n"
        "  mode: cognito\n"
        "  session_secret_key: secret\n"
        "  allowed_email_domains:\n"
        "    - lsmc.com\n"
        "  default_tenant_id: 00000000-0000-0000-0000-000000000000\n"
        "  auto_provision_allowed_domains:\n"
        "    - lsmc.com\n"
        "tapdb:\n"
        "  client_id: zebra-day\n"
        "  owner_repo_name: zebra-day\n"
        "  domain_code: Z\n"
        "  database_name: zebra-day-local\n"
        "  config_path: /explicit/tapdb/zebra-day/zebra-day-local/tapdb-config.yaml\n"
    )

    errors = validate_settings_yaml(content)
    assert "tapdb.domain_registry_path is required" in errors
    assert "tapdb.prefix_ownership_registry_path is required" in errors


def test_production_flag_applies_to_day(monkeypatch, tmp_path):
    _set_xdg(monkeypatch, tmp_path, deployment="qa-1")
    config_path = xdg.get_config_file_path()
    payload = _default_payload("qa-1")
    payload["deployment"].update({"name": "day", "color": "", "is_production": True})
    payload["authentication"]["dag_read_actor"] = "zebra-test-reader"
    monkeypatch.setenv("ZEBRA_DAY_DAG_READ_SERVICE_TOKEN", "d" * 40)
    _write_config(config_path, "qa-1", payload)

    settings = ZebraDaySettings.from_context()

    assert settings.deployment == {
        "name": "day",
        "color": _stable_deployment_color_hex("day"),
        "is_production": True,
    }


def test_deployment_chrome_requires_name_or_deployment_code():
    with pytest.raises(ValueError, match="deployment.name is required"):
        _resolve_deployment_chrome(name="", color="", deployment_code="", is_production=False)


def test_repo_ships_tapdb_config_template(tmp_path):
    from daylily_tapdb.cli.db_config import get_db_config

    template_path = PROJECT_ROOT / "config" / "tapdb-config-zebra-day.yaml"
    payload = yaml.safe_load(template_path.read_text(encoding="utf-8"))

    assert template_path.is_file()
    assert payload["meta"]["config_version"] == 4
    assert payload["meta"]["client_id"] == "zebra-day"
    assert payload["meta"]["database_name"] == "zebra-day-local"
    assert payload["meta"]["owner_repo_name"] == "zebra-day"
    assert payload["target"]["domain_code"] == "Z"
    assert "environments" not in payload
    assert payload["target"]["port"] == "5544"
    assert payload["target"]["database"] == "tapdb_local"
    assert payload["target"]["schema_name"] == "tapdb_zebra_day_local"
    etc = PROJECT_ROOT / "zebra_day" / "etc"
    payload["meta"].update(
        domain_registry_path=str(etc / "domain_code_registry.json"),
        prefix_ownership_registry_path=str(etc / "prefix_ownership_registry.json"),
    )
    path = tmp_path / "tapdb.yaml"
    path.write_text(yaml.safe_dump(payload))
    path.chmod(0o600)
    cfg = get_db_config(config_path=path)
    assert cfg["issuance_profile"] == yaml.safe_load(
        (etc / "meridian_simulator_profile.json").read_text()
    )
    assert cfg["audit_log_euid_prefix"] == "ZGX"
    assert cfg["generic_template_euid_prefix"] == "ZTX"
    assert cfg["generic_instance_lineage_euid_prefix"] == "ZEX"


def test_web_and_simulator_declare_the_same_templates_for_their_own_generic_role():
    template_pack = yaml.safe_load(
        (PROJECT_ROOT / "config" / "tapdb_templates" / "zebra_day" / "templates.json").read_text(
            encoding="utf-8"
        )
    )
    prefixes = {template["instance_prefix"] for template in template_pack["templates"]}
    categories = {template["category"] for template in template_pack["templates"]}
    assert prefixes == {"ZGX"}
    assert categories == {"fleet", "labels", "printing"}
    day = (
        PROJECT_ROOT / "zebra_day" / "etc" / "tapdb_day_templates" / "zebra_day" / "templates.json"
    )
    assert yaml.safe_load(day.read_text())["templates"] == [
        dict(row, instance_prefix="ZG") for row in template_pack["templates"]
    ]
