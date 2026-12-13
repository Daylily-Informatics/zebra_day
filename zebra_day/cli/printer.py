"""Printer fleet commands for zebra_day."""

from __future__ import annotations

import json
from uuid import UUID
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


def _public_printer_payload(printer) -> dict[str, Any]:
    payload = cast(dict[str, Any], printer.to_payload())
    payload["printer_euid"] = payload.pop("euid", "")
    payload.pop("printer_id", None)
    return payload


@printer_app.command("list")
def list_printers(
    lab: str | None = typer.Option(None, "--lab", help="Filter printers by lab"),
    serial: str | None = typer.Option(None, "--serial", help="Exact chassis serial"),
    model: str | None = typer.Option(None, "--model", help="Part of the model name"),
    live: bool = typer.Option(False, "--live", help="Fetch current live printer state"),
    timeout: float = typer.Option(2.0, "--timeout", help="Live status timeout"),
) -> None:
    """List tracked printers, optionally with live status."""
    client = ZebraDayClient.from_context()
    rows: list[dict[str, Any]] = []
    with cli_attribution_scope():
        printers = client.list_printers(lab)
    for printer in printers:
        if serial and printer.serial.casefold() != serial.strip().casefold():
            continue
        if model and model.strip().casefold() not in printer.model.casefold():
            continue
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
    lab: str = typer.Option(..., "--lab", help="Lab to assign discovered printers to"),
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
    from zebra_day.discovery import scan as site_scan
    from zebra_day.fleet_access import policy
    with cli_attribution_scope():
        access = policy(client)
        scope = access.require(lab, "manage")
        if ip_stub:
            found = client.discover_printers(ip_stub=ip_stub, lab=lab, scan_http_port=scan_http_port)
        else:
            if not scope.discovery:
                raise ValueError("No addresses configured for this site")
            if scan_http_port and scan_http_port != scope.http_port:
                raise ValueError("Use the configured site HTTP port")
            result = site_scan(client, lab, [str(ip) for ip in scope.discovery],
                               scope=access.organization(lab), http_port=scope.http_port)
            _show(result)
            return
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


def _show(value) -> None:
    if get_context().json_mode:
        ccyo_out.emit_json(value)
    else:
        ccyo_out.detail(json.dumps(value, indent=2, ensure_ascii=False))


@printer_app.command("media")
def media(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Read the printer and retain its timestamped loaded-media report."""
    with cli_attribution_scope():
        _show(ZebraDayClient.from_context().observe_printer(lab, printer_euid))


@printer_app.command("capture")
def capture(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Save the working settings for the registered serial."""
    with cli_attribution_scope():
        _show(ZebraDayClient.from_context().observe_printer(lab, printer_euid, capture=True))


@printer_app.command("configurations")
def configurations(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """List saved configurations linked to this printer."""
    from zebra_day.fleet_access import policy
    with cli_attribution_scope():
        client = ZebraDayClient.from_context()
        policy(client).require(lab, "manage")
        _show(client.repository.configurations(lab, printer_euid))


@printer_app.command("compare")
def compare(printer_euid: str, configuration_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Compare a saved configuration with reported settings."""
    with cli_attribution_scope():
        _show(ZebraDayClient.from_context().compare_configuration(lab, printer_euid, configuration_euid))


def _control(lab, printer_euid, action, request_id, configuration=None) -> None:
    with cli_attribution_scope():
        receipt = ZebraDayClient.from_context().operate_printer(
            lab, printer_euid, action, request_id, configuration)
    _show(receipt)
    if receipt["status"] != "sent":
        raise typer.Exit(code=1)


@printer_app.command("restore")
def restore(printer_euid: str, configuration_euid: str, lab: str = typer.Option(..., "--lab"),
            request_id: UUID = typer.Option(..., "--request-id")) -> None:
    """Send the saved device settings to this chassis. Reuse the request UUID for a retry."""
    _control(lab, printer_euid, "restore", request_id, configuration_euid)


@printer_app.command("calibrate")
def calibrate(printer_euid: str, lab: str = typer.Option(..., "--lab"),
              request_id: UUID = typer.Option(..., "--request-id")) -> None:
    """Run printer calibration. The printer may feed blank labels."""
    _control(lab, printer_euid, "calibrate", request_id)


@printer_app.command("transfer")
def transfer(printer_euid: str, lab: str = typer.Option(..., "--lab"),
             destination: str = typer.Option(..., "--destination"),
             revision: int = typer.Option(..., "--expected-revision")) -> None:
    """Move a printer to a new home. Ends printer sharing and clears lab-specific defaults."""
    from zebra_day.fleet_store import transfer_home
    with cli_attribution_scope():
        _show(transfer_home(ZebraDayClient.from_context(), lab, printer_euid, destination, revision))


@printer_app.command("collect")
def collect(wake_seconds: int | None = typer.Option(None, "--wake-seconds", min=1)) -> None:
    """Collect once, or run the foreground collector at the supplied cadence."""
    from time import sleep
    from zebra_day.monitoring import collect as run
    client = ZebraDayClient.from_context()
    while True:
        with cli_attribution_scope():
            _show(run(client))
        if wake_seconds is None:
            break
        sleep(wake_seconds)


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    _ = spec
    register_group_commands(
        registry,
        "printer",
        "Printer fleet operations",
        [
            ("transfer", transfer, REQUIRED_MUTATING_JSON),
            ("collect", collect, REQUIRED_MUTATING_JSON),
            ("list", list_printers, REQUIRED_JSON),
            ("scan", scan, REQUIRED_MUTATING_JSON),
            ("sync", sync, REQUIRED_MUTATING_JSON),
            ("media", media, REQUIRED_MUTATING_JSON),
            ("capture", capture, REQUIRED_MUTATING_JSON),
            ("configurations", configurations, REQUIRED_JSON),
            ("compare", compare, REQUIRED_MUTATING_JSON),
            ("restore", restore, REQUIRED_MUTATING_JSON),
            ("calibrate", calibrate, REQUIRED_MUTATING_JSON),
        ],
    )
