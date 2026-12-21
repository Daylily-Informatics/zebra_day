"""Shared GUI chrome helpers for zebra_day."""

from __future__ import annotations

import colorsys
import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zebra_day.settings import ZebraDaySettings


@dataclass(frozen=True)
class GitMetadata:
    branch: str
    tag: str
    commit: str

    @property
    def short_commit(self) -> str:
        return self.commit[:12] if self.commit and self.commit != "unknown" else self.commit

    def model_dump(self) -> dict[str, str]:
        return {
            "branch": self.branch,
            "tag": self.tag,
            "commit": self.commit,
            "short_commit": self.short_commit,
        }


def _stable_color_hex(name: str, *, lightness: float, saturation: float, hue_shift: int = 0) -> str:
    digest = hashlib.sha256(str(name or "").encode("utf-8")).digest()
    hue = (int.from_bytes(digest[:8], "big") + hue_shift) % 360
    red, green, blue = colorsys.hls_to_rgb(hue / 360.0, lightness, saturation)
    return f"#{round(red * 255):02x}{round(green * 255):02x}{round(blue * 255):02x}"


def deployment_color(name: str) -> str:
    return _stable_color_hex(name, lightness=0.46, saturation=0.72)


def region_color(name: str) -> str:
    return _stable_color_hex(name, lightness=0.62, saturation=0.45, hue_shift=180)


def resolve_git_metadata(repo_root: Path | None = None) -> GitMetadata:
    env_branch = os.environ.get("ZEBRA_DAY_GIT_BRANCH", "").strip()
    env_tag = os.environ.get("ZEBRA_DAY_GIT_TAG", "").strip()
    env_commit = os.environ.get("ZEBRA_DAY_GIT_COMMIT", "").strip()
    if any((env_branch, env_tag, env_commit)):
        if not all((env_branch, env_tag, env_commit)):
            raise RuntimeError(
                "ZEBRA_DAY_GIT_BRANCH, ZEBRA_DAY_GIT_TAG, and ZEBRA_DAY_GIT_COMMIT "
                "must be set together."
            )
        return GitMetadata(branch=env_branch, tag=env_tag, commit=env_commit)

    root = repo_root or Path(__file__).resolve().parents[2]

    def _git(*args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return ""
        return result.stdout.strip()

    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    commit = _git("rev-parse", "HEAD") or "unknown"
    tag = _git("describe", "--tags", "--exact-match", "HEAD") or "unreleased"
    return GitMetadata(branch=branch, tag=tag, commit=commit)


def build_chrome_context(settings: ZebraDaySettings) -> dict[str, Any]:
    deployment_name = str(settings.deployment_name or settings.deployment_code or "").strip()
    region_name = str(settings.deployment_code or "").strip()
    return {
        "show_environment_chrome": bool(getattr(settings, "ui_show_environment_chrome", True)),
        "deployment": {
            "name": deployment_name,
            "label": deployment_name.upper(),
            "color": deployment_color(deployment_name) if deployment_name else "",
            "is_production": bool(settings.deployment_is_production),
        },
        "region": {
            "name": region_name,
            "label": region_name.upper(),
            "color": region_color(region_name) if region_name else "",
        },
    }


def deployment_details(settings: ZebraDaySettings, git: dict[str, str]) -> list[tuple[str, str]]:
    """An explicit allowlist shared by administrator pages and zday info."""
    from importlib.metadata import version

    from zebra_day.client import _declared_dependency_version
    from zebra_day.web.login_contract import LOGIN_GUI_VERSION, LOGIN_SERVICE_VERSION

    rows = [
        ("Installed Zebra Day", version("zebra-day")),
        ("Build tag", git["tag"]),
        ("Build commit", git["commit"]),
        ("Build branch", git["branch"]),
        ("Deployment", settings.deployment_code),
        ("Production", str(settings.deployment_is_production).lower()),
        ("Config file", str(settings.config_path)),
        ("Configured listener", f"{settings.host}:{settings.port}"),
        ("TapDB config", str(settings.tapdb_config_path)),
        ("TapDB namespace", settings.tapdb_database_name),
        ("TapDB physical database", settings.tapdb_physical_database),
        ("TapDB schema", settings.tapdb_schema_name),
        ("Authentication", settings.auth_mode),
        ("LSMC Login target", LOGIN_SERVICE_VERSION),
        ("Login GUI target", LOGIN_GUI_VERSION),
        (
            "Broker service",
            settings.external_broker_service_id
            if settings.auth_mode == "external_broker"
            else "Inactive",
        ),
        ("DAG reader", "Configured" if settings.dag_read_service_token else "Absent"),
        ("Internal API key", "Configured" if settings.internal_api_key else "Absent"),
        (
            "Simulation worker",
            "Configured" if settings.fleet and settings.fleet.simulator_socket else "Absent",
        ),
    ]
    for package in ("daylily-tapdb", "cli-core-yo", "meridian-euid", "daylily-auth-cognito"):
        rows.append(
            (
                package,
                f"{version(package)} installed · {_declared_dependency_version(package)} pinned",
            )
        )
    return rows


def build_effective_config_rows(settings: ZebraDaySettings) -> list[dict[str, str]]:
    deployment_name = str(settings.deployment_name or settings.deployment_code or "").strip()
    region_name = str(settings.deployment_code or "").strip()
    return [
        {"label": "Active Config Path", "value": str(settings.config_path)},
        {"label": "Deployment Code", "value": settings.deployment_code},
        {"label": "Deployment Name", "value": deployment_name},
        {"label": "Production Deployment", "value": str(settings.deployment_is_production).lower()},
        {"label": "Deployment Chrome Color", "value": deployment_color(deployment_name)},
        {
            "label": "UI Environment Chrome",
            "value": "enabled" if settings.ui_show_environment_chrome else "disabled",
        },
        {"label": "Region Label", "value": region_name},
        {"label": "Region Chrome Color", "value": region_color(region_name)},
        {"label": "TapDB Client ID", "value": settings.tapdb_client_id},
        {"label": "TapDB Owner Repo", "value": settings.tapdb_owner_repo_name},
        {"label": "TapDB Domain Code", "value": settings.tapdb_domain_code},
        {"label": "TapDB Database Name", "value": settings.tapdb_database_name},
        {"label": "TapDB Target", "value": "target"},
        {
            "label": "TapDB Domain Registry",
            "value": str(settings.tapdb_domain_registry_path),
        },
        {
            "label": "TapDB Prefix Registry",
            "value": str(settings.tapdb_prefix_ownership_registry_path),
        },
        {"label": "Auth Mode", "value": settings.auth_mode},
        {"label": "Session Cookie Name", "value": settings.session_cookie_name},
        {
            "label": "Session Secret Key",
            "value": "configured" if settings.session_secret_key else "absent",
        },
        {
            "label": "Internal API Key",
            "value": "configured" if settings.internal_api_key else "absent",
        },
        {
            "label": "Allowed Email Domains",
            "value": ", ".join(settings.allowed_email_domains),
        },
        {
            "label": "Default Tenant ID",
            "value": settings.cognito_default_tenant_id,
        },
        {
            "label": "Auto Provision Domains",
            "value": ", ".join(settings.cognito_auto_provision_allowed_domains),
        },
        {"label": "Callback Path", "value": settings.callback_path},
        {"label": "Logout Path", "value": settings.logout_path},
    ]
