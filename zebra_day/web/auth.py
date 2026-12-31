"""Cognito 4 browser authentication and scoped integration credentials."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from time import time
from typing import Any, Literal
from urllib.parse import quote, unquote, urlencode
from uuid import uuid4

import httpx
from daylily_auth_cognito.browser import Cognito, Login
from daylily_auth_cognito.errors import AccessDenied, InvalidCredentials, Unavailable
from daylily_auth_cognito.runtime import CognitoVerifier, VerifiedLogin
from daylily_auth_cognito.sessions import Session, SessionProfile, SignedCookieSessions, Subject
from daylily_auth_cognito.web import Browser
from daylily_tapdb.security_context import (
    Attribution,
    reset_invocation_attribution,
    set_invocation_attribution,
)
from fastapi import Request, status
from itsdangerous import BadData, URLSafeTimedSerializer
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from zebra_day.client import attribution_scope
from zebra_day.documentation import DOCUMENTATION_PATH
from zebra_day.logging_config import get_logger
from zebra_day.origins import login_origin
from zebra_day.rbac import parse_groups, roles_from_groups
from zebra_day.settings import DEFAULT_ALLOWED_EMAIL_DOMAINS, ZebraDaySettings
from zebra_day.web.ai_agent_access import (
    AgentTokenError,
    is_ai_agent_token,
    validate_ai_agent_request,
)
from zebra_day.web.login_transactions import LoginTransactions

_log = get_logger(__name__)


class LoginRejected(AccessDenied):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


PUBLIC_PATHS = ["/healthz", "/readyz", "/login"]
EXTERNAL_BROKER_CALLBACK_PATH = "/auth/lsmc/callback"
AUTH_PATHS = [
    "/auth/login",
    "/auth/callback",
    EXTERNAL_BROKER_CALLBACK_PATH,
    "/auth/logout",
    "/auth/error",
    "/login",
]
STRUCTURED_PATHS = {
    "/health",
    "/obs_services",
    DOCUMENTATION_PATH,
    "/api_health",
    "/endpoint_health",
    "/db_health",
    "/my_health",
    "/auth_health",
    "/openapi.json",
    "/docs",
    "/api/docs",
    "/redoc",
    "/api/redoc",
}
LOCAL_DOCS_PATHS = {"/openapi.json", "/docs", "/api/docs", "/redoc", "/api/redoc"}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _email_domain(email: str) -> str:
    _, _, domain = str(email or "").strip().lower().partition("@")
    return domain


def build_user_identity(claims: dict[str, Any], settings: ZebraDaySettings) -> dict[str, Any]:
    merged_claims = dict(claims)
    email = _clean(merged_claims.get("email")).lower()
    domain = _email_domain(email)
    allowed_domains = getattr(settings, "allowed_email_domains", DEFAULT_ALLOWED_EMAIL_DOMAINS)
    if not email or domain not in {item.lower() for item in allowed_domains}:
        raise LoginRejected(
            "blocked_domain",
            "Email domain is not allowed",
        )
    groups = parse_groups(merged_claims.get("cognito:groups"))
    roles = roles_from_groups(groups, settings.cognito_group_role_map)
    merged_claims["cognito_groups"] = groups
    merged_claims["roles"] = roles
    return {
        "sub": _clean(merged_claims.get("sub")),
        "email": email,
        "name": _clean(
            merged_claims.get("name")
            or merged_claims.get("cognito:username")
            or merged_claims.get("username")
        ),
        "roles": roles,
        "cognito_groups": groups,
        "auth_mode": "cognito_session",
        "service_principal": False,
    }


def build_external_broker_identity(
    user: dict[str, Any],
    settings: ZebraDaySettings,
) -> dict[str, Any]:
    email = _clean(user.get("email")).lower()
    if not email:
        raise LoginRejected(
            "auth_error",
            "External broker handoff omitted email",
        )
    domain = _email_domain(email)
    allowed_domains = getattr(settings, "allowed_email_domains", DEFAULT_ALLOWED_EMAIL_DOMAINS)
    if domain not in {item.lower() for item in allowed_domains}:
        raise LoginRejected(
            "blocked_domain",
            "Email domain is not allowed",
        )
    if user.get("verification_state") == "disabled":
        raise LoginRejected("not_authorized", "Disabled broker identity")
    groups = [str(group).strip() for group in user.get("groups") or [] if str(group).strip()]
    service_id = settings.external_broker_service_id
    roles = {str(role).strip().upper() for role in user.get("roles") or [] if str(role).strip()}
    if "lsmc:global-admin" in groups or f"lsmc:{service_id}:admin" in groups:
        roles.add("ADMIN")
    for entitlement in user.get("service_entitlements") or []:
        if not isinstance(entitlement, dict):
            continue
        if _clean(entitlement.get("service")) != service_id:
            continue
        roles.update(
            str(role).strip().upper()
            for role in entitlement.get("roles") or []
            if str(role).strip()
        )
    if "ADMIN" in roles:
        roles.add("OPERATOR")
    if not roles:
        raise LoginRejected(
            "not_authorized",
            "External broker user has no Zebra Day role",
        )
    if not _clean(user.get("canonical_user_id")):
        raise LoginRejected(
            "auth_error",
            "External broker handoff omitted stable subject",
        )
    return {
        "sub": _clean(user.get("canonical_user_id")),
        "email": email,
        "name": _clean(user.get("display_name") or user.get("name") or email),
        "roles": sorted(roles),
        "cognito_groups": groups,
        "auth_mode": "external_broker",
        "service_principal": False,
    }


def _require_cognito_runtime_settings(settings: ZebraDaySettings) -> None:
    missing = [
        name
        for name, value in (
            ("COGNITO_REGION", settings.cognito_region),
            ("COGNITO_USER_POOL_ID", settings.cognito_user_pool_id),
            ("COGNITO_APP_CLIENT_ID", settings.cognito_app_client_id),
            ("COGNITO_DOMAIN", settings.cognito_domain),
        )
        if not _clean(value)
    ]
    if missing:
        raise ValueError("Missing zebra_day Cognito runtime settings: " + ", ".join(missing))


def _require_external_broker_runtime_settings(settings: ZebraDaySettings) -> None:
    missing = [
        name
        for name, value in (
            ("LSMC_AUTH_BROKER_SERVICE_ID", settings.external_broker_service_id),
            ("LSMC_AUTH_BROKER_LOGIN_URL", settings.external_broker_login_url),
            (
                "LSMC_AUTH_BROKER_HANDOFF_EXCHANGE_URL",
                settings.external_broker_handoff_exchange_url,
            ),
            ("LSMC_AUTH_BROKER_SERVICE_TOKEN", settings.external_broker_service_token),
            ("LSMC_AUTH_BROKER_CALLBACK_URL", settings.external_broker_callback_url),
        )
        if not _clean(value)
    ]
    if missing:
        raise ValueError("Missing zebra_day external broker settings: " + ", ".join(missing))
    if settings.external_broker_service_id != "zebra-day":
        raise ValueError("The registered service ID must be zebra-day")


def _profile(user: dict[str, Any], issuer: str, *, until: int | None = None) -> SessionProfile:
    return SessionProfile(
        Subject(issuer, user["sub"]),
        context={field: user[field] for field in PROFILE_FIELDS},
        valid_until=until,
    )


PROFILE_FIELDS = frozenset({"email", "name", "roles", "cognito_groups"})
BROKER_FIELDS = PROFILE_FIELDS | {"staff_child_id", "browser_generation"}
SESSION_LIFETIME = 12 * 60 * 60
LOGIN_LIFETIME = 300


def local_target(path: str) -> str:
    decoded = unquote(path)
    if (
        not decoded.startswith("/")
        or decoded.startswith("//")
        or "\\" in decoded
        or any(ord(c) < 32 or ord(c) == 127 for c in decoded)
    ):
        raise LoginRejected("invalid_state", "A local destination is required")
    return path


def resolve_direct(evidence: VerifiedLogin, settings: ZebraDaySettings) -> SessionProfile:
    access = evidence.access
    if access is None:
        raise AccessDenied("Cognito access evidence required")
    identity = evidence.identity
    user = build_user_identity(
        {
            "sub": identity.subject,
            "email": identity.claims.get("email"),
            "name": identity.claims.get("name"),
            "cognito:username": identity.claims.get("cognito:username"),
            "cognito:groups": access.claims.get("cognito:groups", []),
        },
        settings,
    )
    return _profile(user, identity.issuer, until=min(identity.expires_at, access.expires_at))


def _authorize(record: Session, issuer: str, settings: ZebraDaySettings) -> bool:
    ctx = record.context
    if settings.auth_mode == "external_broker":
        if set(ctx) != BROKER_FIELDS or not ctx.get("staff_child_id") or not record.valid_until:
            return False
    elif set(ctx) != PROFILE_FIELDS:
        return False
    if record.identity.issuer != issuer:
        return False
    if _email_domain(str(ctx["email"])) not in {
        domain.lower() for domain in settings.allowed_email_domains
    }:
        return False
    if settings.auth_mode == "cognito":
        groups = ctx["cognito_groups"]
        if not isinstance(groups, list) or not all(isinstance(group, str) for group in groups):
            return False
        return (
            roles_from_groups([str(group) for group in groups], settings.cognito_group_role_map)
            == ctx["roles"]
        )
    return bool(ctx["roles"])


@dataclass(frozen=True)
class BrowserAuth:
    browser: Browser
    login: Login | None
    callback: str
    logout: str
    scope: str

    def direct(self) -> Login:
        if self.login is None:
            raise AccessDenied("Direct authentication is disabled")
        return self.login


def setup_browser(settings: ZebraDaySettings) -> BrowserAuth | None:
    if settings.auth_mode == "none":
        return None
    origin = login_origin()
    login = None
    if settings.auth_mode == "cognito":
        _require_cognito_runtime_settings(settings)
        verifier = CognitoVerifier(
            region=settings.cognito_region,
            user_pool_id=settings.cognito_user_pool_id,
            client_id=settings.cognito_app_client_id,
        )
        issuer = verifier.keys.issuer
        audience = settings.cognito_app_client_id
        provider = Cognito(verifier=verifier, domain=settings.cognito_domain)
        callback = origin + settings.callback_path
        logout = provider.logout_url(logout_uri=origin + "/login")
        login = Login(
            name="zebra-day",
            provider=provider,
            callback_url=callback,
            transactions=LoginTransactions(settings.state_dir),
            lifetime=LOGIN_LIFETIME,
            scopes=("openid", "email", "profile"),
            resolve=lambda evidence: resolve_direct(evidence, settings),
        )
    elif settings.auth_mode == "external_broker":
        _require_external_broker_runtime_settings(settings)
        issuer = settings.external_broker_login_url
        audience = settings.external_broker_service_id
        callback = settings.external_broker_callback_url
        if callback != origin + EXTERNAL_BROKER_CALLBACK_PATH:
            raise ValueError(
                "The registered broker callback must match the Zebra Day HTTPS origin and /auth/lsmc/callback"
            )
        logout = "/login?signed_out=1"
    else:
        raise ValueError("Unsupported authentication mode")
    scope = json.dumps(
        [
            "zebra-day",
            settings.deployment_code,
            settings.tapdb_database_name,
            settings.tapdb_schema_name,
            settings.auth_mode,
            issuer,
            audience,
            callback,
        ]
    )
    sessions = SignedCookieSessions(
        signing_key=settings.session_secret_key.encode(),
        scope=scope,
        context_fields=BROKER_FIELDS if login is None else PROFILE_FIELDS,
        lifetime=SESSION_LIFETIME,
        absolute_lifetime=SESSION_LIFETIME,
        authorize=lambda record: _authorize(record, issuer, settings),
    )
    browser = Browser(sessions=sessions, cookie="__Host-" + settings.session_cookie_name)
    return BrowserAuth(browser, login, callback, logout, scope)


def _broker_binding(
    auth: BrowserAuth, settings: ZebraDaySettings, state: str
) -> tuple[str, URLSafeTimedSerializer]:
    digest = hashlib.sha256(state.encode()).hexdigest()
    return (
        auth.browser.cookie + "." + digest,
        URLSafeTimedSerializer(
            settings.session_secret_key,
            salt="zebra-broker-v5:" + auth.scope + digest,
            signer_kwargs={"digest_method": hashlib.sha256},
        ),
    )


def _generation(request: Request, auth: BrowserAuth) -> str | None:
    # Simultaneous first attempts share the absent value. Only logout writes
    # this cookie, so an in-flight callback cannot undo a later sign-out.
    return request.cookies.get(auth.browser.cookie + ".generation")


def _generation_matches(expected: object, current: str | None) -> bool:
    # Trust the deadline in the signed attempt or session. Never accept a
    # different marker, even when the earlier one's deadline has passed.
    if current is not None or expected is None:
        return current == expected
    if not isinstance(expected, str):
        return False
    match = re.fullmatch(r"([0-9]{1,12})\.[A-Za-z0-9_-]{43}", expected)
    return match is not None and int(match.group(1)) <= time()


def _bound_record(request: Request, auth: BrowserAuth) -> Session:
    record = auth.browser.current(request)
    if auth.login is None and not _generation_matches(
        record.context["browser_generation"], _generation(request, auth)
    ):
        raise InvalidCredentials("Sign-in predates Zebra Day sign-out")
    return record


def start_external_broker_login(
    request: Request, settings: ZebraDaySettings, next_path: str
) -> RedirectResponse:
    auth: BrowserAuth = request.app.state.browser_auth
    state = secrets.token_urlsafe(32)
    name, signer = _broker_binding(auth, settings, state)
    response = RedirectResponse(
        url=settings.external_broker_login_url
        + "?"
        + urlencode(
            {
                "service": settings.external_broker_service_id,
                "next": next_path,
                "callback_url": auth.callback,
                "state": state,
            }
        ),
        status_code=302,
    )
    response.set_cookie(
        name,
        signer.dumps([next_path, _generation(request, auth)]),
        max_age=LOGIN_LIFETIME,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


async def _broker_request(settings: ZebraDaySettings, body: dict[str, Any]) -> tuple[int, Any]:
    try:
        ca_bundle = settings.external_broker_ca_bundle
        async with httpx.AsyncClient(
            timeout=10.0, verify=ssl.create_default_context(cafile=ca_bundle) if ca_bundle else True
        ) as client:
            result = await client.post(
                settings.external_broker_handoff_exchange_url,
                json=body,
                headers={
                    "Authorization": f"Bearer {settings.external_broker_service_token}",
                    "X-LSMC-Service-ID": settings.external_broker_service_id,
                },
            )
        if result.status_code >= 500:
            raise Unavailable("Login unavailable")
        return result.status_code, result.json()
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise Unavailable("Login unavailable") from exc


async def _staff_operation(
    settings: ZebraDaySettings, record: Session, action: Literal["introspect", "revoke"]
) -> None:
    child = record.context["staff_child_id"]
    subject = record.identity.subject
    status_code, receipt = await _broker_request(
        settings, {"session": {"action": action, "child_id": child, "subject": subject}}
    )
    if status_code == 401 and receipt == {"detail": "staff_session_ended"}:
        if action == "revoke":
            return
        raise InvalidCredentials("Zebra Day session ended")
    if status_code == 403 and receipt == {"detail": "staff_access_denied"}:
        raise AccessDenied("Zebra Day access denied")
    expected: dict[str, Any]
    if action == "revoke":
        expected = {"child_id": child, "status": "revoked"}
    else:
        expected = {
            "staff_session": {
                "child_id": child,
                "subject": subject,
                "service": settings.external_broker_service_id,
                "expires_at": record.valid_until,
            }
        }
    if status_code != 200 or receipt != expected:
        # An unrecognized response, including a service credential error,
        # cannot authorize work or establish that sign-out succeeded.
        raise Unavailable("Login could not confirm the Zebra Day session")


async def complete_external_broker_callback(
    request: Request,
    settings: ZebraDaySettings,
    *,
    code: str | None,
    state: str | None,
) -> RedirectResponse:
    auth: BrowserAuth = request.app.state.browser_auth
    if not code or not state or str(request.url).partition("?")[0] != auth.callback:
        raise LoginRejected("invalid_state", "Invalid broker callback")
    name, signer = _broker_binding(auth, settings, state)
    try:
        path, generation = signer.loads(request.cookies.get(name, ""), max_age=LOGIN_LIFETIME)
        target = local_target(path)
    except BadData as exc:
        raise LoginRejected("invalid_state", "Broker state mismatch") from exc
    if not _generation_matches(generation, _generation(request, auth)):
        raise LoginRejected("invalid_state", "Sign-in predates Zebra Day sign-out")
    status_code, payload = await _broker_request(settings, {"code": code})
    if status_code != 200:
        raise LoginRejected("auth_error", "Broker handoff refused")
    if (
        not isinstance(payload, dict)
        or payload.get("service") != settings.external_broker_service_id
        or payload.get("return_url") != auth.callback
        or payload.get("access_purpose") is not None
        or payload.get("recipient_identity") is not None
        or payload.get("buyer_identity") is not None
        or not isinstance(payload.get("user"), dict)
    ):
        raise LoginRejected("auth_error", "Invalid broker destination or identity")
    user = build_external_broker_identity(payload["user"], settings)
    binding = payload.get("staff_session")
    if (
        not isinstance(binding, dict)
        or set(binding) != {"child_id", "subject", "service", "expires_at"}
        or binding["service"] != settings.external_broker_service_id
        or binding["subject"] != user["sub"]
        or not isinstance(binding["child_id"], str)
        or not 1 <= len(binding["child_id"]) <= 128
        or binding["child_id"].strip() != binding["child_id"]
        or type(binding["expires_at"]) is not int
    ):
        raise LoginRejected("auth_error", "Missing or mismatched Zebra Day session")
    profile = _profile(user, settings.external_broker_login_url, until=binding["expires_at"])
    response = RedirectResponse(url=target, status_code=302)
    try:
        auth.browser.establish(
            request,
            response,
            profile.subject,
            context={
                **profile.context,
                "staff_child_id": binding["child_id"],
                "browser_generation": generation,
            },
            valid_until=profile.valid_until,
        )
    except InvalidCredentials as exc:
        raise LoginRejected("session_expired", "Zebra Day session ended") from exc
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


async def _session_user(request: Request) -> dict[str, Any] | None:
    auth: BrowserAuth = request.app.state.browser_auth
    if auth.login is None and request.headers.get("authorization"):
        # An explicit machine credential must stand on its own restricted scope.
        return None
    if auth.browser.cookie not in request.cookies:
        return None
    try:
        record = _bound_record(request, auth)
    except (AccessDenied, InvalidCredentials):
        if auth.login is None:
            raise InvalidCredentials("Zebra Day session ended") from None
        request.state.cognito_auth_reason = "session_expired"
        return None
    if auth.login is None:
        await _staff_operation(request.app.state.settings, record, "introspect")
    return {
        **{field: record.context[field] for field in PROFILE_FIELDS},
        "sub": record.identity.subject,
        "auth_mode": "cognito_session" if auth.login else "external_broker",
        "service_principal": False,
        "expires_at": datetime.fromtimestamp(record.expires_at, timezone.utc).isoformat(),
    }


def _has_internal_api_key(request: Request) -> bool:
    settings = getattr(request.app.state, "settings", None)
    expected = _clean(getattr(settings, "internal_api_key", ""))
    if not expected:
        return False
    auth_header = _clean(request.headers.get("authorization"))
    if not auth_header.lower().startswith("bearer "):
        return False
    token = auth_header.split(" ", 1)[1].strip()
    return token == expected


def _is_public(request: Request) -> bool:
    path = request.url.path
    if path in PUBLIC_PATHS or path in AUTH_PATHS:
        return True
    return (
        path.startswith("/static")
        or path.startswith("/files")
        or (
            path.startswith("/generated/")
            and request.app.state.settings.auth_mode != "external_broker"
        )
        or path.startswith("/etc")
    )


def _is_loopback_request(request: Request) -> bool:
    client = request.client
    if client is None or not client.host:
        return False
    try:
        return ipaddress.ip_address(client.host).is_loopback
    except ValueError:
        return client.host == "localhost"


def _requires_json_response(request: Request) -> bool:
    path = request.url.path
    if path.startswith("/api/") or path in STRUCTURED_PATHS:
        return True
    accept = _clean(request.headers.get("accept")).lower()
    return "application/json" in accept and "text/html" not in accept


def _staff_failure(
    request: Request, error: InvalidCredentials | AccessDenied | Unavailable
) -> Response:
    if isinstance(error, (Unavailable, AccessDenied)) and not _requires_json_response(request):
        denied = isinstance(error, AccessDenied)
        message = "Zebra Day access denied." if denied else "Sign-in is unavailable."
        page = HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Zebra Day sign-in</title><main><h1>' + message + '</h1>'
            '<a href="/auth/login">Return to sign-in</a> · '
            '<a href="mailto:support@lsmc.bio">Email support</a></main></html>',
            status_code=403 if denied else 503,
            headers={"Cache-Control": "no-store"},
        )
        if denied:
            request.app.state.browser_auth.browser.logout(request, page)
        return page
    if isinstance(error, Unavailable):
        return JSONResponse(
            {"detail": "staff_session_unavailable"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    response: Response
    if isinstance(error, AccessDenied):
        response = JSONResponse({"detail": "staff_access_denied"}, status_code=403)
    elif request.method == "GET" and request.url.path == "/auth/logout":
        response = RedirectResponse("/login?signed_out=1", status_code=303)
    elif request.method == "GET" and not _requires_json_response(request):
        destination = request.url.path
        if request.url.query:
            destination += "?" + request.url.query
        response = RedirectResponse("/login?next=" + quote(destination, safe="/"), status_code=302)
    else:
        response = JSONResponse({"detail": "staff_session_ended"}, status_code=401)
    request.app.state.browser_auth.browser.logout(request, response)
    return response


def _logout_token(
    request: Request, settings: ZebraDaySettings, auth: BrowserAuth, expires_at: int
) -> str:
    # Bind the form to the exact cookie and verified local deadline. This lets
    # a submitted form prove its session even if it expired after rendering.
    body = json.dumps(
        [auth.scope, request.cookies[auth.browser.cookie], _generation(request, auth), expires_at]
    ).encode()
    tag = hmac.digest(settings.session_secret_key.encode(), b"zebra-day-sign-out:" + body, "sha256")
    return f"{expires_at}.{tag.hex()}"


async def external_broker_logout(request: Request, settings: ZebraDaySettings) -> Response:
    """Only a deliberate form submission can revoke the current hosted child."""
    auth: BrowserAuth = request.app.state.browser_auth
    confirmed_deadline = None
    try:
        if request.method == "GET":
            record = _bound_record(request, auth)
            await _staff_operation(settings, record, "introspect")
            confirmation: Response = request.app.state.templates.TemplateResponse(
                request,
                "modern/logout.html",
                {"csrf": _logout_token(request, settings, auth, record.expires_at)},
                headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
            )
            return confirmation
        if not request.cookies.get(auth.browser.cookie):
            return JSONResponse({"detail": "Current Zebra Day session required"}, status_code=401)
        submitted = (await request.form()).get("csrf")
        if (
            request.headers.get("origin") != login_origin()
            or not isinstance(submitted, str)
            or not re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{64}", submitted)
        ):
            return JSONResponse(
                {"detail": "Current Zebra Day sign-out form required"}, status_code=403
            )
        deadline = int(submitted.partition(".")[0])
        if not hmac.compare_digest(_logout_token(request, settings, auth, deadline), submitted):
            return JSONResponse(
                {"detail": "Current Zebra Day sign-out form required"}, status_code=403
            )
        confirmed_deadline = deadline
        record = _bound_record(request, auth)
        await _staff_operation(settings, record, "revoke")
    except InvalidCredentials as exc:
        if confirmed_deadline is None or confirmed_deadline > time():
            return _staff_failure(request, exc)
    except (AccessDenied, Unavailable) as exc:
        return _staff_failure(request, exc)
    response = RedirectResponse(url=auth.logout, status_code=303)
    auth.browser.logout(request, response)
    lifetime = SESSION_LIFETIME + LOGIN_LIFETIME
    response.set_cookie(
        auth.browser.cookie + ".generation",
        f"{int(time()) + lifetime}.{secrets.token_urlsafe(32)}",
        max_age=lifetime,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


class CognitoAuthMiddleware(BaseHTTPMiddleware):
    """Session-or-token auth middleware."""

    def __init__(self, app, cognito_auth: BrowserAuth | None, settings: ZebraDaySettings) -> None:
        super().__init__(app)
        self.cognito_auth = cognito_auth
        self.settings = settings

    async def _continue_authenticated(self, request: Request, call_next: Callable) -> Response:
        user = request.state.user
        mode = str(user.get("auth_mode") or "")
        if mode in {"cognito", "cognito_session"}:
            issuer = (
                f"https://cognito-idp.{self.settings.cognito_region}.amazonaws.com/"
                f"{self.settings.cognito_user_pool_id}"
            )
            subject = _clean(user.get("sub"))
            kind = "human"
        elif mode == "external_broker":
            issuer = _clean(self.settings.external_broker_login_url)
            subject = _clean(user.get("sub"))
            kind = "human"
        elif mode == "ai_agent_token":
            issuer = "zebra-day:ai-agent-token"
            subject = _clean(user.get("agent_id"))
            kind = "service"
        elif mode == "bloom_print":
            issuer = "zebra-day"
            subject = "bloom"
            kind = "service"
        elif mode in {"service_token", "dag_read", "atlas_labels", "fleet_observer"}:
            issuer = "zebra-day"
            subject = mode
            kind = "service"
        else:
            return Response(
                content='{"detail":"Unsupported actor identity"}',
                media_type="application/json",
                status_code=401,
            )
        if not issuer or not subject:
            return Response(
                content='{"detail":"Stable actor identity required"}',
                media_type="application/json",
                status_code=401,
            )
        actor = Attribution(
            actor_kind=kind,
            actor_issuer=issuer,
            actor_subject=subject,
            service_identity="zebra-day",
            request_id=str(uuid4()),
            operation_id=str(uuid4()),
        )
        token = set_invocation_attribution(actor)
        try:
            with attribution_scope(actor, roles=user.get("roles") or ()):
                return await call_next(request)  # type: ignore[no-any-return]
        finally:
            reset_invocation_attribution(token)

    async def _report_actor(self, request: Request, call_next: Callable) -> Response:
        """Exchange the workforce pair only for the support API's human actor."""
        headers = request.headers
        fields = ("authorization", "x-lsmc-id-token", "x-lsmc-provider")
        if (
            request.app.state.browser_auth.browser.cookie in request.cookies
            or any(len(headers.getlist(field)) != 1 for field in fields)
            or not headers["authorization"].startswith("Bearer ")
        ):
            return JSONResponse({"detail": "Use a single workforce token pair"}, status_code=401)
        try:
            status_code, grant = await _broker_request(
                self.settings,
                {"delegation": {
                    "action": "zebra_report_actor",
                    "provider": headers["x-lsmc-provider"],
                    "access_token": headers["authorization"][7:],
                    "id_token": headers["x-lsmc-id-token"],
                }},
            )
        except Unavailable:
            return JSONResponse({"detail": "Login unavailable"}, status_code=503)
        if status_code in {400, 401, 403}:
            return JSONResponse({"detail": "Staff report access denied"}, status_code=status_code)
        if (
            status_code != 200
            or not isinstance(grant, dict)
            or grant.get("service") != self.settings.external_broker_service_id
            or not grant.get("subject")
            or not grant.get("roles")
        ):
            return JSONResponse({"detail": "Missing staff authorization"}, status_code=503)
        request.state.report_workforce = True
        request.state.auth_mode = "external_broker"
        request.state.user = {
            "auth_mode": "external_broker", "sub": grant["subject"], "roles": grant["roles"]
        }
        return await self._continue_authenticated(request, call_next)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if self.settings.auth_mode == "none" or _is_public(request):
            return await call_next(request)  # type: ignore[no-any-return]

        if request.url.path in LOCAL_DOCS_PATHS and _is_loopback_request(request):
            return await call_next(request)  # type: ignore[no-any-return]

        if (
            request.url.path.startswith("/api/v1/support/")
            and getattr(request.app.state, "staff_report_options", None) is not None
            and any(
                key in request.headers
                for key in ("authorization", "x-lsmc-id-token", "x-lsmc-provider")
            )
        ):
            return await self._report_actor(request, call_next)

        try:
            session_user = await _session_user(request)
        except (InvalidCredentials, AccessDenied, Unavailable) as exc:
            return _staff_failure(request, exc)
        if session_user is not None:
            request.state.user = session_user
            request.state.auth_mode = str(session_user.get("auth_mode") or "session")
            request.state.authorized_by_email = session_user.get("email") or session_user.get(
                "user_id"
            )
            response = await self._continue_authenticated(request, call_next)
            if self.settings.auth_mode == "external_broker":
                response.headers["Cache-Control"] = "private, no-store"
            return response

        auth_reason = _clean(getattr(request.state, "cognito_auth_reason", ""))
        if auth_reason == "session_expired" and not _requires_json_response(request):
            return RedirectResponse(url="/auth/error?reason=session_expired", status_code=302)

        dag_path = request.url.path == "/api/dag/manifest" or request.url.path.startswith(
            "/api/dag/v2/"
        )
        if dag_path:
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
                expected = str(self.settings.dag_read_service_token or "")
                if expected and hmac.compare_digest(token, expected):
                    request.state.user = {"dag_read_principal": True, "auth_mode": "dag_read"}
                    request.state.auth_mode = "dag_read"
                    return await self._continue_authenticated(request, call_next)

        print_hash = os.environ.get("ZEBRA_BLOOM_PRINT_TOKEN_SHA256", "")
        header = request.headers.get("authorization", "")
        observer = os.environ.get("ZEBRA_FLEET_OBSERVER_SHA256", "")
        if (
            observer
            and header.startswith("Bearer ")
            and hmac.compare_digest(hashlib.sha256(header[7:].encode()).hexdigest(), observer)
        ):
            if request.method != "GET" or request.url.path not in {
                "/health",
                "/obs_services",
                DOCUMENTATION_PATH,
                "/api_health",
                "/endpoint_health",
                "/db_health",
                "/auth_health",
                "/my_health",
            }:
                return Response(status_code=403)
            request.state.user = {"service_principal": True, "auth_mode": "fleet_observer"}
            request.state.auth_mode = "fleet_observer"
            return await self._continue_authenticated(request, call_next)
        atlas_hash = os.environ.get("ZEBRA_ATLAS_LABEL_TOKEN_SHA256", "")
        if (
            atlas_hash
            and header.startswith("Bearer ")
            and hmac.compare_digest(hashlib.sha256(header[7:].encode()).hexdigest(), atlas_hash)
        ):
            path = request.url.path
            allowed = (
                request.method == "POST"
                and path
                in {
                    "/api/v1/private-labels/render/png",
                    "/api/v1/private-labels/render/pdf",
                    "/api/v1/private-labels/print",
                }
            ) or (request.method == "GET" and re.fullmatch(r"/api/v1/labs/[^/]+/printers", path))
            if not allowed:
                return Response(status_code=403)
            request.state.user = {"service_principal": True, "auth_mode": "atlas_labels"}
            request.state.auth_mode = "atlas_labels"
            return await self._continue_authenticated(request, call_next)

        if (
            print_hash
            and header.startswith("Bearer ")
            and hmac.compare_digest(hashlib.sha256(header[7:].encode()).hexdigest(), print_hash)
        ):
            path, method = request.url.path, request.method
            allowed = (
                method == "GET"
                and (
                    path in {"/api/v1/labs", "/api/v1/label-profiles"}
                    or re.fullmatch(r"/api/v1/labs/[^/]+/printers", path)
                    or re.fullmatch(r"/api/v1/print/jobs/[0-9a-f-]{36}", path)
                )
                or method == "POST"
                and path == "/api/v1/print"
            )
            if not allowed:
                return Response(
                    content='{"detail":"Print credential scope denied"}',
                    media_type="application/json",
                    status_code=403,
                )
            request.state.user = {"service_principal": True, "auth_mode": "bloom_print"}
            request.state.auth_mode = "bloom_print"
            return await self._continue_authenticated(request, call_next)

        if _has_internal_api_key(request):
            request.state.user = {"service_principal": True, "auth_mode": "service_token"}
            request.state.auth_mode = "service_token"
            return await self._continue_authenticated(request, call_next)

        auth_header = _clean(request.headers.get("authorization"))
        if auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1].strip()
            if is_ai_agent_token(token):
                try:
                    grant = validate_ai_agent_request(request, token)
                except AgentTokenError as exc:
                    return Response(
                        content=json.dumps({"detail": exc.detail}),
                        media_type="application/json",
                        status_code=exc.status_code,
                        headers={"WWW-Authenticate": "Bearer"}
                        if exc.status_code == status.HTTP_401_UNAUTHORIZED
                        else None,
                    )
                request.state.user = {
                    "service_principal": False,
                    "auth_mode": "ai_agent_token",
                    "user_id": f"ai-agent:{grant.agent_id}",
                    "email": grant.issued_by_email,
                    "roles": ["viewer"],
                    "groups": ["ai-agent"],
                    "agent_id": grant.agent_id,
                    "agent_token_id": grant.token_id,
                    "agent_endpoint_id": grant.endpoint_id,
                }
                request.state.auth_mode = "ai_agent_token"
                request.state.authorized_by_email = grant.issued_by_email
                return await self._continue_authenticated(request, call_next)
        if (
            self.cognito_auth
            and self.cognito_auth.login
            and auth_header.lower().startswith("bearer ")
        ):
            token = auth_header.partition(" ")[2]
            try:
                provider = self.cognito_auth.login.provider
                if not isinstance(provider, Cognito):
                    raise AccessDenied("Cognito required")
                verified = await run_in_threadpool(
                    provider.verifier.verify_access, token, required_scopes=frozenset()
                )
                user = build_user_identity(
                    {**verified.claims, "sub": verified.subject}, self.settings
                )
            except Unavailable:
                return Response(status_code=503)
            except AccessDenied:
                return Response(status_code=403)
            except InvalidCredentials:
                return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
            request.state.user = user
            request.state.auth_mode = "cognito"
            request.state.authorized_by_email = user["email"]
            return await self._continue_authenticated(request, call_next)

        if _requires_json_response(request):
            return Response(
                content='{"detail":"Authentication required"}',
                media_type="application/json",
                status_code=status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": "Bearer"},
            )

        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        return RedirectResponse(url=f"/login?next={quote(target, safe='/')}", status_code=302)
