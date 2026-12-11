"""Printer fleet commands for zebra_day."""

from __future__ import annotations

import socket
from typing import TYPE_CHECKING, Any, cast

import typer
from cli_core_yo import ccyo_out
from cli_core_yo.runtime import get_context

from zebra_day.cli._registry_v2 import (
    REQUIRED_JSON,
    REQUIRED_MUTATING_JSON,
    register_group_commands,
)
from zebra_day.client import ZebraDayClient, cli_attribution_scope
from zebra_day.cmd_mgr import get_cached_status

if TYPE_CHECKING:
    from cli_core_yo.registry import CommandRegistry
    from cli_core_yo.spec import CliSpec

printer_app = typer.Typer(help="TapDB-backed printer fleet commands")


def _local_ip_stub() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("8.8.8.8", 80))
        return ".".join(probe.getsockname()[0].split(".")[:-1])


def _public_printer_payload(printer) -> dict[str, Any]:
    payload = cast(dict[str, Any], printer.to_payload())
    payload["printer_euid"] = payload.pop("euid", "")
    payload.pop("printer_id", None)
    return payload


@printer_app.command("list")
def list_printers(
    lab: str | None = typer.Option(None, "--lab", help="Filter printers by lab"),
    live: bool = typer.Option(False, "--live", help="Fetch current live printer state"),
    timeout: float = typer.Option(2.0, "--timeout", help="Live status timeout"),
) -> None:
    """List tracked printers, optionally with live status."""
    client = ZebraDayClient.from_context()
    rows: list[dict[str, Any]] = []
    for printer in client.list_printers(lab):
        payload = _public_printer_payload(printer)
        if live and payload["ip_address"]:
            status = get_cached_status(payload["ip_address"], timeout=timeout)
            payload["live_status"] = status
            payload["online"] = bool(status.get("online"))
        rows.append(payload)

    if get_context().json_mode:
        ccyo_out.emit_json(rows)
        return

    if not rows:
        ccyo_out.warning("No printers found")
        return

    for row in rows:
        header = f"{row['lab']}/{row['printer_euid']}  {row['ip_address']}"
        ccyo_out.bullet(header)
        ccyo_out.detail(
            f"name={row['printer_name'] or '-'} model={row['model'] or '-'} serial={row['serial'] or '-'}"
        )
        ccyo_out.detail(
            f"default_profile={row['default_label_profile'] or '-'} "
            f"profiles={','.join(row['label_profiles']) or '-'} "
            f"status={row['status'] or '-'} state={row['state'] or '-'}"
        )
        if live:
            live_status = row.get("live_status") or {}
            flags = []
            for name in ("paused", "paper_out", "head_up", "ribbon_out", "buffer_full"):
                value = live_status.get(name)
                flags.append(f"{name}={value if value is not None else 'unknown'}")
            ccyo_out.detail(f"live_online={bool(live_status.get('online'))} " + " ".join(flags))


@printer_app.command("scan")
def scan(
    lab: str = typer.Option("default", "--lab", help="Lab to assign discovered printers to"),
    ip_stub: str | None = typer.Option(
        None,
        "--ip-stub",
        help="IP stub to scan, e.g. 192.168.1",
    ),
    scan_http_port: int | None = typer.Option(
        None,
        "--scan-http-port",
        help="Optional HTTP port to probe alongside ZPL",
    ),
) -> None:
    """Discover reachable Zebra printers on the local network."""
    client = ZebraDayClient.from_context()
    resolved_ip_stub = ip_stub or _local_ip_stub()
    with cli_attribution_scope():
        found = client.discover_printers(
            ip_stub=resolved_ip_stub,
            lab=lab,
            scan_http_port=scan_http_port,
        )
    payload = [_public_printer_payload(printer) for printer in found]
    if get_context().json_mode:
        ccyo_out.emit_json(payload)
        return
    ccyo_out.success(f"Discovered {len(found)} printer(s) in lab '{lab}'")
    for printer in found:
        ccyo_out.bullet(
            f"{printer.euid} {printer.ip_address} {printer.model or '-'} {printer.serial or '-'}"
        )


@printer_app.command("sync")
def sync(
    lab: str = typer.Option(..., "--lab", help="Lab containing the printer"),
    printer_euid: str = typer.Argument(..., help="Printer EUID to sync"),
) -> None:
    """Refresh one printer's metadata from the live device."""
    client = ZebraDayClient.from_context()
    with cli_attribution_scope():
        printer = client.sync_printer_metadata(printer_euid, lab)
    payload = _public_printer_payload(printer)
    if get_context().json_mode:
        ccyo_out.emit_json(payload)
        return
    ccyo_out.success(f"Synchronized {lab}/{printer_euid}")
    ccyo_out.detail(f"Model: {payload['model'] or '-'}")
    ccyo_out.detail(f"Serial: {payload['serial'] or '-'}")


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    _ = spec
    register_group_commands(
        registry,
        "printer",
        "Printer fleet operations",
        [
            ("list", list_printers, REQUIRED_JSON),
            ("scan", scan, REQUIRED_MUTATING_JSON),
            ("sync", sync, REQUIRED_MUTATING_JSON),
        ],
    )
