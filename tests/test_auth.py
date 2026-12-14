"""
Tests for the zebra_day authentication module.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.runtime_config import configured_data, select_config
from zebra_day.web import auth


def _set_xdg(monkeypatch, tmp_path, deployment: str = "local") -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    select_config(monkeypatch, tmp_path, deployment)


def _write_explicit_config(tmp_path, deployment: str = "local") -> Path:
    config_path = tmp_path / "config" / "zebra_day" / f"zebra-day-config-{deployment}.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = configured_data(tmp_path, deployment)
    payload["tapdb"]["physical_database"] = f"tapdb_{deployment}"
    config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return config_path


class TestPublicPaths:
    """Tests for PUBLIC_PATHS configuration."""

    def test_public_paths_is_list(self):
        """Test PUBLIC_PATHS is a list."""
        assert isinstance(auth.PUBLIC_PATHS, list)

    def test_public_paths_contains_healthz(self):
        """Test PUBLIC_PATHS includes /healthz."""
        assert "/healthz" in auth.PUBLIC_PATHS

    def test_public_paths_does_not_expose_docs(self):
        """Docs are gated in the modern auth contract."""
        assert "/docs" not in auth.PUBLIC_PATHS


def test_build_user_identity_normalizes_cognito_groups_to_roles():
    settings = SimpleNamespace(
        cognito_group_role_map={
            "zebra-day-admin": "ADMIN",
            "zebra-day-operator": "OPERATOR",
        },
        allowed_email_domains=["example.com"],
    )

    identity = auth.build_user_identity(
        {
            "sub": "abc123",
            "email": "user@example.com",
            "name": "Example User",
            "cognito:groups": ["zebra-day-admin"],
        },
        settings,
    )

    assert identity["cognito_groups"] == ["zebra-day-admin"]
    assert identity["roles"] == ["ADMIN", "OPERATOR"]


def test_build_user_identity_rejects_email_domain_outside_allowlist():
    settings = SimpleNamespace(
        cognito_group_role_map={
            "zebra-day-admin": "ADMIN",
            "zebra-day-operator": "OPERATOR",
        },
        allowed_email_domains=["lsmc.com"],
    )

    with pytest.raises(auth.LoginRejected) as exc_info:
        auth.build_user_identity(
            {
                "sub": "abc123",
                "email": "user@example.com",
                "name": "Example User",
                "cognito:groups": ["zebra-day-admin"],
            },
            settings,
        )

    assert exc_info.value.reason == "blocked_domain"


def test_load_daycog_contract_uses_explicit_file(monkeypatch, tmp_path):
    from zebra_day.cli.daycog_config import load_daycog_contract

    config = tmp_path / "daycog.yaml"
    config.write_text(
        "COGNITO_REGION: us-west-2\nCOGNITO_USER_POOL_ID: pool-123\n"
        "COGNITO_APP_CLIENT_ID: client-123\nCOGNITO_DOMAIN: example.auth.us-west-2.amazoncognito.com\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ZEBRA_DAY_DAYCOG_CONFIG_PATH", str(config))
    monkeypatch.setenv("COGNITO_REGION", "us-east-1")
    contract = load_daycog_contract()
    assert contract["cognito_domain"] == "example.auth.us-west-2.amazoncognito.com"
    assert contract["region"] == "us-west-2"
    assert contract["user_pool_id"] == "pool-123"
    assert contract["app_client_id"] == "client-123"


def test_load_daycog_contract_rejects_schemeful_domain(monkeypatch, tmp_path):
    from zebra_day.cli.daycog_config import load_daycog_contract

    config = tmp_path / "daycog.yaml"
    config.write_text(
        "COGNITO_REGION: us-west-2\nCOGNITO_USER_POOL_ID: pool-123\n"
        "COGNITO_APP_CLIENT_ID: client-123\nCOGNITO_DOMAIN: https://example.auth.us-west-2.amazoncognito.com\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ZEBRA_DAY_DAYCOG_CONFIG_PATH", str(config))
    with pytest.raises(ValueError, match="bare host"):
        load_daycog_contract()


def test_load_daycog_contract_requires_explicit_file(monkeypatch):
    from zebra_day.cli.daycog_config import load_daycog_contract

    monkeypatch.delenv("ZEBRA_DAY_DAYCOG_CONFIG_PATH", raising=False)
    with pytest.raises(ValueError, match="ZEBRA_DAY_DAYCOG_CONFIG_PATH"):
        load_daycog_contract()


def _direct_settings(monkeypatch, tmp_path):
    from tests.browser_auth import configure_cognito
    from zebra_day.settings import ZebraDaySettings

    _set_xdg(monkeypatch, tmp_path)
    _write_explicit_config(tmp_path)
    monkeypatch.setenv("ZEBRA_DAY_SESSION_SECRET", "isolated-cognito-browser-secret-for-unit-tests")
    configure_cognito(
        monkeypatch,
        {"sub": "verified-user", "cognito:groups": ["zebra-day-operator"]},
        {"email": "user@lsmc.bio", "name": "Example", "cognito:groups": ["zebra-day-admin"]},
    )
    return ZebraDaySettings.from_context()


def test_direct_login_uses_runtime_origin_and_single_use_pkce(monkeypatch, tmp_path):
    from urllib.parse import parse_qs, urlsplit

    from daylily_auth_cognito.errors import InvalidCredentials

    settings = _direct_settings(monkeypatch, tmp_path)
    binding = auth.setup_browser(settings)
    assert binding.callback == "https://localhost:8118/auth/callback"
    assert parse_qs(urlsplit(binding.logout).query)["logout_uri"] == [
        "https://localhost:8118/login"
    ]
    login = binding.direct()
    attempt = login.start(return_path="/printers")
    params = parse_qs(urlsplit(attempt.url).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == [binding.callback]
    # A second worker sharing the state directory must be able to consume it once.
    second = auth.setup_browser(settings).direct()
    args = {"state": attempt.state, "binding": attempt.binding, "code": "one-use-code"}
    result = second.finish(**args)
    assert result.return_path == "/printers"
    assert result.subject.subject == "verified-user"
    assert result.context == {
        "email": "user@lsmc.bio",
        "name": "Example",
        "roles": ["OPERATOR"],
        "cognito_groups": ["zebra-day-operator"],
    }
    with pytest.raises(InvalidCredentials):
        login.finish(**args)


def test_direct_identity_needs_verified_access_and_expires_with_shorter_token(
    monkeypatch, tmp_path
):
    from time import time

    from daylily_auth_cognito.errors import AccessDenied
    from daylily_auth_cognito.runtime import VerifiedAccess, VerifiedIdentity, VerifiedLogin

    settings = _direct_settings(monkeypatch, tmp_path)
    exp = int(time()) + 1800
    identity = VerifiedIdentity("issuer", "joe", "client", exp + 300, {"email": "joe@lsmc.bio"})
    with pytest.raises(AccessDenied):
        auth.resolve_direct(VerifiedLogin(identity, None), settings)
    access = VerifiedAccess(
        "issuer", "joe", "client", exp, frozenset(), {"email": "other@lsmc.bio"}
    )
    session = auth.resolve_direct(VerifiedLogin(identity, access), settings)
    assert session.valid_until == exp
    assert session.context["email"] == "joe@lsmc.bio"


@pytest.mark.parametrize(
    "invalid",
    [
        "//elsewhere.invalid",
        "/%2felsewhere.invalid",
        "/%5Celsewhere.invalid",
        "https://elsewhere.invalid",
        "/%0areturn",
    ],
)
def test_login_return_path_requires_local_destination(invalid):
    with pytest.raises(auth.LoginRejected):
        auth.local_target(invalid)


def test_direct_login_rejects_missing_pool_and_short_cookie_key(monkeypatch, tmp_path):
    from dataclasses import replace

    settings = _direct_settings(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="COGNITO_USER_POOL_ID"):
        auth.setup_browser(replace(settings, cognito_user_pool_id=""))
    with pytest.raises(ValueError, match="signing key"):
        auth.setup_browser(replace(settings, session_secret_key="short"))


def test_broker_uses_only_target_entitlements_and_requires_enabled_stable_subject():
    settings = SimpleNamespace(
        allowed_email_domains=["example.com"], external_broker_service_id="zebra-day"
    )
    user = {
        "email": "alice@example.com",
        "canonical_user_id": "alice",
        "service_entitlements": [
            {"service": "zebra-day", "roles": ["operator"]},
            {"service": "another-service", "roles": ["admin"]},
        ],
    }
    identity = auth.build_external_broker_identity(user, settings)
    assert identity["roles"] == ["OPERATOR"]
    assert identity["sub"] == "alice"
    for change in (
        {"canonical_user_id": ""},
        {"verification_state": "disabled"},
        {"service_entitlements": []},
        {"email": "alice@other.invalid"},
    ):
        with pytest.raises(auth.LoginRejected):
            auth.build_external_broker_identity(user | change, settings)
