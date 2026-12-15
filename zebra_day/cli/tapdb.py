"""TapDB passthrough commands for zebra_day."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from cli_core_yo import ccyo_out
from cli_core_yo.runtime import get_context

from zebra_day.cli._commands import FORWARD, REQUIRED_MUTATING, register_group_commands
from zebra_day.settings import ZebraDaySettings

if TYPE_CHECKING:
    from cli_core_yo.registry import CommandRegistry
    from cli_core_yo.spec import CliSpec


def _require_absolute_path(value: str, *, label: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        ccyo_out.error(f"{label} must be an absolute path: {path}")
        raise typer.Exit(1)
    return path


def _run_tapdb(
    settings: ZebraDaySettings,
    args: list[str],
    *,
    initializing: bool = False,
) -> None:
    tapdb_config_path = _require_absolute_path(
        str(settings.tapdb_config_path),
        label="tapdb_config_path",
    )
    domain_registry_path = _require_absolute_path(
        str(settings.tapdb_domain_registry_path),
        label="tapdb_domain_registry_path",
    )
    prefix_registry_path = _require_absolute_path(
        str(settings.tapdb_prefix_ownership_registry_path),
        label="tapdb_prefix_ownership_registry_path",
    )
    env = os.environ.copy()
    env["MERIDIAN_DOMAIN_CODE"] = str(settings.tapdb_domain_code)
    env["TAPDB_OWNER_REPO"] = str(settings.tapdb_owner_repo_name)
    env["TAPDB_SCHEMA_NAME"] = str(settings.tapdb_schema_name)
    env["TAPDB_DOMAIN_CODE"] = str(settings.tapdb_domain_code)
    env["TAPDB_DOMAIN_REGISTRY_PATH"] = str(domain_registry_path)
    env["TAPDB_PREFIX_REGISTRY_PATH"] = str(prefix_registry_path)
    namespace = [
        "--client-id",
        settings.tapdb_client_id,
        "--database-name",
        settings.tapdb_database_name,
    ]
    attribution = get_context().invocation.get("attribution")
    result = subprocess.run(
        [
            "tapdb",
            "--config",
            str(tapdb_config_path),
            *([] if initializing else namespace),
            *(["--attribution", str(attribution)] if attribution else []),
            *args,
        ],
        env=env,
    )
    if result.returncode:
        raise typer.Exit(result.returncode)


def init_local(
    issuance_profile_json: str = typer.Option(..., "--issuance-profile-json"),
    runtime_user: str = typer.Option(..., "--runtime-user"),
    operator_user: str = typer.Option(..., "--operator-user"),
    tenant_id: str = typer.Option(
        ..., "--tenant-id", help="Fixed tenant UUID or empty for global-only"
    ),
    allow_global_claims: bool = typer.Option(..., "--allow-global-claims/--no-allow-global-claims"),
    governance_authorization_json: str | None = typer.Option(
        None, "--governance-authorization-json"
    ),
) -> None:
    """Initialize a new local target using TapDB's explicit issuance and access policy."""
    settings = ZebraDaySettings.from_context()
    settings.tapdb_config_path.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "db-config",
        "init",
        "--client-id",
        settings.tapdb_client_id,
        "--database-name",
        settings.tapdb_database_name,
        "--schema-name",
        settings.tapdb_schema_name,
        "--owner-repo-name",
        settings.tapdb_owner_repo_name,
        "--domain-code",
        settings.tapdb_domain_code,
        "--domain-registry-path",
        str(settings.tapdb_domain_registry_path),
        "--prefix-ownership-registry-path",
        str(settings.tapdb_prefix_ownership_registry_path),
        "--issuance-profile-json",
        issuance_profile_json,
        "--engine-type",
        "local",
        "--host",
        "localhost",
        "--port",
        str(settings.tapdb_local_db_port),
        "--ui-port",
        str(settings.tapdb_local_ui_port),
        "--user",
        runtime_user,
        "--operator-user",
        operator_user,
        "--tenant-id",
        tenant_id,
        "--allow-global-claims" if allow_global_claims else "--no-allow-global-claims",
        "--database",
        settings.tapdb_physical_database,
    ]
    if governance_authorization_json is not None:
        args.extend(["--governance-authorization-json", governance_authorization_json])
    _run_tapdb(settings, args, initializing=True)


def bootstrap_local(
    no_gui: bool = typer.Option(True, "--no-gui/--gui", help="Skip or start the TapDB GUI"),
) -> None:
    """Bootstrap a local TapDB runtime for zebra_day."""
    args = ["bootstrap", "local"]
    if no_gui:
        args.append("--no-gui")
    settings = ZebraDaySettings.from_context()
    if not settings.tapdb_config_path.is_file():
        raise typer.BadParameter(
            f"Missing TapDB target {settings.tapdb_config_path}. "
            "Use 'zday tapdb init-local' for a new local target."
        )
    _run_tapdb(settings, args)


def db_passthrough(
    ctx: typer.Context,
) -> None:
    """Pass through to `tapdb db ...`."""
    resolved_args = ctx.args
    if not resolved_args:
        ccyo_out.error("Missing tapdb db arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["db", *resolved_args])


def prepare_templates() -> None:
    """Insert missing templates for the configured issuance site, retaining existing rows."""
    from daylily_tapdb.cli.db_config import get_db_config

    settings = ZebraDaySettings.from_context()
    cfg = get_db_config(
        config_path=settings.tapdb_config_path,
        client_id=settings.tapdb_client_id,
        database_name=settings.tapdb_database_name,
    )
    site = cfg["issuance_profile"].get("site")
    packs = {"M": "tapdb_day_templates", "Z": "tapdb_templates"}
    if site not in packs or site != settings.tapdb_domain_code or site != cfg["domain_code"]:
        raise ValueError("Zebra Day template preparation requires the matching M or Z site")
    if cfg["owner_repo_name"] != settings.tapdb_owner_repo_name:
        raise ValueError("Zebra Day TapDB target owner does not match service settings")
    pack = Path(__file__).resolve().parents[1] / "etc" / packs[site]
    if not (pack / "zebra_day" / "templates.json").is_file():
        raise FileNotFoundError(f"Zebra Day TapDB template pack is missing: {pack}")
    _run_tapdb(
        settings,
        ["db", "data", "seed", "--config", str(pack), "--include-workflow", "--skip-existing"],
    )


def pg_passthrough(
    ctx: typer.Context,
) -> None:
    """Pass through to `tapdb pg ...`."""
    resolved_args = ctx.args
    if not resolved_args:
        ccyo_out.error("Missing tapdb pg arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["pg", *resolved_args])


def aurora_passthrough(
    ctx: typer.Context,
) -> None:
    """Pass through to `tapdb aurora ...`."""
    resolved_args = ctx.args
    if not resolved_args:
        ccyo_out.error("Missing tapdb aurora arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["aurora", *resolved_args])


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    _ = spec
    registry.add_group("tapdb", help_text="TapDB lifecycle wrappers")
    registry.add_command(
        "tapdb",
        "init-local",
        init_local,
        help_text="Create a new local TapDB target from the selected service configuration.",
        policy=REQUIRED_MUTATING,
    )
    register_group_commands(
        registry,
        "tapdb/bootstrap",
        "TapDB bootstrap wrappers",
        [
            ("local", bootstrap_local, REQUIRED_MUTATING),
        ],
    )
    registry.add_command(
        "tapdb",
        "db",
        db_passthrough,
        help_text="Pass through to `tapdb db ...`.",
        policy=FORWARD,
    )
    registry.add_command(
        "tapdb",
        "prepare-templates",
        prepare_templates,
        help_text="Seed Zebra Day templates with TapDB operator credentials.",
        policy=REQUIRED_MUTATING,
    )
    registry.add_command(
        "tapdb",
        "pg",
        pg_passthrough,
        help_text="Pass through to `tapdb pg ...`.",
        policy=FORWARD,
    )
    registry.add_command(
        "tapdb",
        "aurora",
        aurora_passthrough,
        help_text="Pass through to `tapdb aurora ...`.",
        policy=FORWARD,
    )
