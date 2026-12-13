"""Printer fleet commands for zebra_day."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Annotated, Any, cast
from uuid import UUID

import typer
from cli_core_yo import ccyo_out
from cli_core_yo.runtime import get_context

from zebra_day import monitoring
from zebra_day.cli._commands import (
    COLLECT,
    REQUIRED_JSON,
    REQUIRED_MUTATING_JSON,
    register_group_commands,
)
from zebra_day.client import ZebraDayClient, cli_attribution_scope
from zebra_day.cmd_mgr import ZebraPrinter
from zebra_day.fleet_access import policy
from zebra_day.fleet_store import store

if TYPE_CHECKING:
    from cli_core_yo.registry import CommandRegistry
    from cli_core_yo.spec import CliSpec


def _public_printer_payload(printer) -> dict[str, Any]:
    payload = cast(dict[str, Any], printer.to_payload())
    payload["printer_euid"] = payload.pop("euid", "")
    payload.pop("printer_id", None)
    return payload


def list_printers(
    lab: str | None = typer.Option(None, "--lab", help="Filter printers by lab"),
    serial: str | None = typer.Option(None, "--serial", help="Exact chassis serial"),
    model: str | None = typer.Option(None, "--model", help="Part of the model name"),
    live: bool = typer.Option(False, "--live", help="Fetch current live printer state"),
    timeout: float = typer.Option(
        ZebraPrinter.DEFAULT_TIMEOUT, "--timeout", help="Live status timeout in seconds"
    ),
) -> None:
    """List tracked printers, optionally with live status."""
    if live and timeout <= 0:
        raise typer.BadParameter("Live status timeout must be positive")
    client = ZebraDayClient.from_context()
    rows: list[dict[str, Any]] = []
    with cli_attribution_scope():
        access = policy(client)
        printers = [
            p
            for p in client.list_printers(lab)
            if (not serial or p.serial.casefold() == serial.strip().casefold())
            and (not model or model.strip().casefold() in p.model.casefold())
        ]
        updates = {}
        if live:
            for printer in printers:
                updates[printer.euid] = (
                    monitoring.refresh(client, printer, timeout=timeout)
                    if monitoring.can_refresh(printer)
                    else {"state": "ineligible"}
                )
        if printers:
            with store(client) as db:
                for printer in printers:
                    reading = monitoring.fleet_row(db, printer, access, lab or printer.lab)
                    payload = _public_printer_payload(printer)
                    if "address" not in reading:
                        for key in ("ip_address", "device_manifest", "record_revision", "notes"):
                            payload.pop(key, None)
                    payload["state"] = reading["state"]
                    payload["observation"] = reading
                    if live:
                        payload["update"] = updates[printer.euid]
                    rows.append(payload)

    if get_context().json_mode:
        ccyo_out.emit_json(rows)
        return

    if not rows:
        ccyo_out.warning("No printers found")
        return

    for row in rows:
        header = f"{row['lab']}/{row['printer_euid']}  {row.get('ip_address', '')}".rstrip()
        ccyo_out.bullet(header)
        ccyo_out.detail(
            f"name={row['printer_name'] or '-'} model={row['model'] or '-'} serial={row['serial'] or '-'}"
        )
        ccyo_out.detail(
            f"default_profile={row['default_label_profile'] or '-'} "
            f"profiles={','.join(row['label_profiles']) or '-'} "
            f"status={row['status'] or '-'} state={row['state'] or '-'}"
        )
        observation = row["observation"]
        ccyo_out.detail(
            f"last_good={observation['observed_at'] or '-'} "
            f"last_attempt={observation['last_attempt'] or '-'} "
            f"faults={', '.join(observation['faults']) or '-'} "
            f"next={observation['next'] or '-'}"
        )
        if live:
            ccyo_out.detail(f"refresh={row['update']['state']}")


def scan(
    lab: str = typer.Option(..., "--lab", help="Lab to assign discovered printers to"),
    group: Annotated[
        list[str] | None, typer.Option("--group", help="Named network. Repeat to combine groups.")
    ] = None,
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
    from zebra_day.discovery import scan_lab

    with cli_attribution_scope():
        access = policy(client)
        scope = access.require(lab, "manage")
        if ip_stub and group:
            raise typer.BadParameter("Choose --group or --ip-stub, not both")
        if ip_stub:
            found = client.discover_printers(
                ip_stub=ip_stub, lab=lab, scan_http_port=scan_http_port
            )
        else:
            if scan_http_port and scan_http_port != scope.http_port:
                raise ValueError("Use the configured site HTTP port")
            result = scan_lab(client, lab, group or None)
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


def media(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Read the printer and retain its timestamped loaded-media report."""
    with cli_attribution_scope():
        client = ZebraDayClient.from_context()
        device = client._registered_device(lab, printer_euid)
        update = monitoring.refresh(client, device)
        _show({**monitoring.latest(client, device), "update": update})


def capture(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Save the working settings for the registered serial."""
    with cli_attribution_scope():
        _show(ZebraDayClient.from_context().observe_printer(lab, printer_euid, capture=True))


def configurations(printer_euid: str, lab: str = typer.Option(..., "--lab")) -> None:
    """List saved configurations linked to this printer."""
    with cli_attribution_scope():
        client = ZebraDayClient.from_context()
        policy(client).require(lab, "manage")
        _show(client.repository.configurations(lab, printer_euid))


def compare(
    printer_euid: str, configuration_euid: str, lab: str = typer.Option(..., "--lab")
) -> None:
    """Compare a saved configuration with reported settings."""
    with cli_attribution_scope():
        _show(
            ZebraDayClient.from_context().compare_configuration(
                lab, printer_euid, configuration_euid
            )
        )


def _control(lab, printer_euid, action, request_id, configuration=None) -> None:
    with cli_attribution_scope():
        receipt = ZebraDayClient.from_context().operate_printer(
            lab, printer_euid, action, request_id, configuration
        )
    _show(receipt)
    if receipt["status"] != "sent":
        raise typer.Exit(code=1)


def restore(
    printer_euid: str,
    configuration_euid: str,
    lab: Annotated[str, typer.Option("--lab")],
    request_id: Annotated[UUID, typer.Option("--request-id")],
) -> None:
    """Send the saved device settings to this chassis. Reuse the request UUID for a retry."""
    _control(lab, printer_euid, "restore", request_id, configuration_euid)


def calibrate(
    printer_euid: str,
    lab: Annotated[str, typer.Option("--lab")],
    request_id: Annotated[UUID, typer.Option("--request-id")],
) -> None:
    """Run printer calibration. The printer may feed blank labels."""
    _control(lab, printer_euid, "calibrate", request_id)


def transfer(
    printer_euid: str,
    lab: str = typer.Option(..., "--lab"),
    destination: str = typer.Option(..., "--destination"),
    revision: int = typer.Option(..., "--expected-revision"),
) -> None:
    """Move a printer to a new home. Ends printer sharing and clears lab-specific defaults."""
    from zebra_day.fleet_store import transfer_home

    with cli_attribution_scope():
        _show(
            transfer_home(ZebraDayClient.from_context(), lab, printer_euid, destination, revision)
        )


def collect(wake_seconds: int | None = typer.Option(None, "--wake-seconds", min=1)) -> None:
    """Collect once, or run the foreground collector at the supplied cadence."""
    from time import sleep

    from zebra_day.monitoring import collect as run

    context = get_context()
    if context.json_mode and wake_seconds is not None:
        raise typer.BadParameter("Use --jsonl for recurring collection or omit --wake-seconds")
    client = ZebraDayClient.from_context()
    while True:
        with cli_attribution_scope():
            result = run(client)
        if context.jsonl_mode:
            ccyo_out.emit_jsonl(result)
        else:
            _show(result)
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
            ("collect", collect, COLLECT),
            ("list", list_printers, REQUIRED_MUTATING_JSON),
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
