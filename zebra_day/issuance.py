"""Keep the Zebra database scope separate from the Meridian issuance site."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from zebra_day.settings import ZebraDaySettings


def template_pack(settings: ZebraDaySettings, cfg: Mapping[str, Any]) -> str:
    """Select definitions for the enrolled role after TapDB resolves its registry."""
    domain = cfg["domain_code"]
    if domain != settings.tapdb_domain_code or domain not in {"M", "Z"}:
        raise ValueError("Zebra Day TapDB target domain does not match service settings")
    if cfg["owner_repo_name"] != settings.tapdb_owner_repo_name or cfg["owner_repo_name"] != "zebra-day":
        raise ValueError("Zebra Day TapDB target owner does not match service settings")

    # The simulator keeps the Z database domain and its original sequences.
    # The M web profile must never select a simulator definition or vice versa.
    simulator = domain == "Z"
    if (settings.tapdb_database_name == "zebra-day-simulation" and not simulator) or (
        settings.tapdb_database_name == "zebra-day-day" and simulator
    ):
        raise ValueError("Zebra Day deployment and database scope disagree")
    roles = ("ZGX", "ZTX", "ZEX") if simulator else ("ZG", "ZX", "ZE")
    profile = cfg["issuance_profile"]
    if (
        profile.get("version") != 2
        or profile.get("site") != "M"
        or profile.get("role_prefixes") != {
            "generic": roles[0], "template": roles[1], "lineage": roles[2], "instances": {}
        }
    ):
        raise ValueError("Zebra Day requires the enrolled sequences and Meridian v2 site M")

    # TapDB has already evaluated the assigned registry and its approval tokens.
    # The worker is limited to its own test grant even if a web grant is valid.
    authority = cfg.get("governance_authorization")
    if (
        not isinstance(authority, Mapping)
        or authority.get("reserved_for") != "LSMC"
        or authority.get("deployment_environment") != ("test" if simulator else "production")
        or (simulator and settings.deployment_is_production)
    ):
        raise ValueError("Zebra Day requires separate web production and simulator test grants")
    return "tapdb_templates" if simulator else "tapdb_day_templates"
