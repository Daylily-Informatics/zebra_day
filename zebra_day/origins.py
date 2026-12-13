"""Operator-selected browser and recovery card origins."""

from __future__ import annotations

import os
from ipaddress import ip_address
from urllib.parse import urlsplit

_PUBLIC_BASE_URL_ENV = "ZEBRA_DAY_PUBLIC_BASE_URL"


def _origin(*, for_card: bool) -> str:
    configured = os.environ.get(_PUBLIC_BASE_URL_ENV, "").strip()
    if for_card:
        message = f"Set {_PUBLIC_BASE_URL_ENV} to the Zebra Day HTTP or HTTPS origin before exporting recovery cards."
    else:
        message = f"Set {_PUBLIC_BASE_URL_ENV} to the HTTPS origin registered for Zebra Day login."
    try:
        parts = urlsplit(configured)
        port = parts.port
    except ValueError as exc:
        raise ValueError(message) from exc
    if (
        parts.scheme not in ({"https", "http"} if for_card else {"https"})
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or port == 0
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or "\\" in configured
        or any(char.isspace() for char in configured)
    ):
        raise ValueError(message)
    host = parts.hostname.lower().rstrip(".")
    if not host or (for_card and (host == "localhost" or host.endswith(".localhost"))):
        raise ValueError(message)
    try:
        address = ip_address(host)
    except ValueError:
        pass  # The browser resolves the configured DNS name.
    else:
        endpoint = getattr(address, "ipv4_mapped", None) or address
        if endpoint.is_unspecified or (for_card and endpoint.is_loopback):
            raise ValueError(message)
    return f"{parts.scheme}://{parts.netloc}"


def login_origin() -> str:
    return _origin(for_card=False)


def recovery_card_origin() -> str:
    return _origin(for_card=True)
