"""Isolate Cognito's provider I/O while exercising the real v4 browser flow."""

from time import time

from daylily_auth_cognito.browser import Cognito
from daylily_auth_cognito.runtime import (
    CognitoVerifier,
    VerifiedAccess,
    VerifiedIdentity,
    VerifiedLogin,
)


def configure_cognito(monkeypatch, claims, profile_claims):
    for key, value in {
        "COGNITO_REGION": "us-west-2",
        "COGNITO_USER_POOL_ID": "us-west-2_Example",
        "COGNITO_APP_CLIENT_ID": "client",
        "COGNITO_DOMAIN": "example.com",
        "ZEBRA_DAY_PUBLIC_BASE_URL": "https://localhost:8118",
    }.items():
        monkeypatch.setenv(key, value)
    authorize = Cognito._authorize
    nonce = None

    def start(provider, params, *, renewable):
        nonlocal nonce
        nonce = params["nonce"]
        return authorize(provider, params, renewable=renewable)

    def exchange(provider, fields):
        assert fields["code_verifier"] and fields["code"]
        return {"access_token": "access-token", "id_token": "id-token"}

    def verify(verifier, id_token, access_token, *, required_scopes):
        assert (id_token, access_token) == ("id-token", "access-token")
        principal = (verifier.keys.issuer, claims["sub"], verifier.client_id, int(time()) + 3600)
        return VerifiedLogin(
            VerifiedIdentity(*principal, {"nonce": nonce, **profile_claims}),
            VerifiedAccess(*principal, required_scopes, claims),
        )

    monkeypatch.setattr(Cognito, "_authorize", start)
    monkeypatch.setattr(Cognito, "_redeem", exchange)
    monkeypatch.setattr(CognitoVerifier, "verify_login", verify)
