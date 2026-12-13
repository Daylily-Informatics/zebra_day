"""TapDB passthrough commands for zebra_day."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from cli_core_yo import ccyo_out
from cli_core_yo.runtime import get_context

from zebra_day.cli._registry_v2 import REQUIRED_MUTATING, register_group_commands
from zebra_day.settings import ZebraDaySettings

if TYPE_CHECKING:
    from cli_core_yo.registry import CommandRegistry
    from cli_core_yo.spec import CliSpec

tapdb_app = typer.Typer(help="TapDB lifecycle wrappers")
bootstrap_app = typer.Typer(help="TapDB bootstrap wrappers")
tapdb_app.add_typer(bootstrap_app, name="bootstrap")
_PASSTHROUGH_ARGS = typer.Argument(None, metavar="ARGS...")


def _require_absolute_path(value: str, *, label: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        ccyo_out.error(f"{label} must be an absolute path: {path}")
        raise typer.Exit(1)
    return path


def _run_tapdb(settings: ZebraDaySettings, args: list[str]) -> None:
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
    attribution = get_context().invocation.get("attribution")
    result = subprocess.run(
        [
            "tapdb",
            "--config",
            str(tapdb_config_path),
            *(["--attribution", str(attribution)] if attribution else []),
            *args,
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.stdout:
        ccyo_out.print_text(result.stdout.rstrip())
    if result.returncode != 0:
        if result.stderr:
            ccyo_out.error(result.stderr.strip())
        raise typer.Exit(result.returncode)


def _ensure_local_tapdb_namespace_config(settings: ZebraDaySettings) -> None:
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
    tapdb_config_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["MERIDIAN_DOMAIN_CODE"] = str(settings.tapdb_domain_code)
    env["TAPDB_OWNER_REPO"] = str(settings.tapdb_owner_repo_name)
    env["TAPDB_DOMAIN_CODE"] = str(settings.tapdb_domain_code)
    env["TAPDB_DOMAIN_REGISTRY_PATH"] = str(domain_registry_path)
    env["TAPDB_PREFIX_REGISTRY_PATH"] = str(prefix_registry_path)
    init_result = subprocess.run(
        [
            "tapdb",
            "--config",
            str(tapdb_config_path),
            "db-config",
            "init",
            "--client-id",
            str(settings.tapdb_client_id),
            "--database-name",
            str(settings.tapdb_database_name),
            "--schema-name",
            str(settings.tapdb_schema_name),
            "--owner-repo-name",
            str(settings.tapdb_owner_repo_name),
            "--domain-code",
            str(settings.tapdb_domain_code),
            "--domain-registry-path",
            str(domain_registry_path),
            "--prefix-ownership-registry-path",
            str(prefix_registry_path),
            "--engine-type",
            "local",
            "--host",
            "localhost",
            "--port",
            str(settings.tapdb_local_db_port),
            "--ui-port",
            str(settings.tapdb_local_ui_port),
            "--user",
            "postgres",
            "--database",
            str(settings.tapdb_physical_database or settings.tapdb_database_name),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    if init_result.stdout:
        ccyo_out.print_text(init_result.stdout.rstrip())
    if init_result.returncode != 0:
        if init_result.stderr:
            ccyo_out.error(init_result.stderr.strip())
        raise typer.Exit(init_result.returncode)

    update_result = subprocess.run(
        [
            "tapdb",
            "--config",
            str(tapdb_config_path),
            "--client-id",
            str(settings.tapdb_client_id),
            "--database-name",
            str(settings.tapdb_database_name),
            "db-config",
            "update",
            "--owner-repo-name",
            str(settings.tapdb_owner_repo_name),
            "--domain-code",
            str(settings.tapdb_domain_code),
            "--domain-registry-path",
            str(domain_registry_path),
            "--prefix-ownership-registry-path",
            str(prefix_registry_path),
            "--engine-type",
            "local",
            "--host",
            "localhost",
            "--port",
            str(settings.tapdb_local_db_port),
            "--ui-port",
            str(settings.tapdb_local_ui_port),
            "--database",
            str(settings.tapdb_physical_database or settings.tapdb_database_name),
            "--schema-name",
            str(settings.tapdb_schema_name),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    if update_result.stdout:
        ccyo_out.print_text(update_result.stdout.rstrip())
    if update_result.returncode != 0:
        if update_result.stderr:
            ccyo_out.error(update_result.stderr.strip())
        raise typer.Exit(update_result.returncode)


@bootstrap_app.command("local")
def bootstrap_local(
    no_gui: bool = typer.Option(True, "--no-gui/--gui", help="Skip or start the TapDB GUI"),
) -> None:
    """Bootstrap a local TapDB runtime for zebra_day."""
    args = ["bootstrap", "local"]
    if no_gui:
        args.append("--no-gui")
    settings = ZebraDaySettings.from_context()
    _ensure_local_tapdb_namespace_config(settings)
    _run_tapdb(settings, args)


@tapdb_app.command("db")
def db_passthrough(
    args: list[str] = _PASSTHROUGH_ARGS,
) -> None:
    """Pass through to `tapdb db ...`."""
    resolved_args = list(args or [])
    if not resolved_args:
        ccyo_out.error("Missing tapdb db arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["db", *resolved_args])


@tapdb_app.command("prepare-templates")
def prepare_templates() -> None:
    """Seed core and Zebra Day templates through TapDB's operator connection."""
    settings = ZebraDaySettings.from_context()
    pack = Path(__file__).resolve().parents[1] / "etc" / "tapdb_templates"
    if not (pack / "zebra_day" / "templates.json").is_file():
        raise FileNotFoundError(f"Zebra Day TapDB template pack is missing: {pack}")
    _run_tapdb(settings, ["db", "data", "seed", "--config", str(pack), "--include-workflow"])


@tapdb_app.command("pg")
def pg_passthrough(
    args: list[str] = _PASSTHROUGH_ARGS,
) -> None:
    """Pass through to `tapdb pg ...`."""
    resolved_args = list(args or [])
    if not resolved_args:
        ccyo_out.error("Missing tapdb pg arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["pg", *resolved_args])


@tapdb_app.command("aurora")
def aurora_passthrough(
    args: list[str] = _PASSTHROUGH_ARGS,
) -> None:
    """Pass through to `tapdb aurora ...`."""
    resolved_args = list(args or [])
    if not resolved_args:
        ccyo_out.error("Missing tapdb aurora arguments")
        raise typer.Exit(1)
    _run_tapdb(ZebraDaySettings.from_context(), ["aurora", *resolved_args])


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    _ = spec
    registry.add_group("tapdb", help_text="TapDB lifecycle wrappers")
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
        policy=REQUIRED_MUTATING,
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
        policy=REQUIRED_MUTATING,
    )
    registry.add_command(
        "tapdb",
        "aurora",
        aurora_passthrough,
        help_text="Pass through to `tapdb aurora ...`.",
        policy=REQUIRED_MUTATING,
    )
