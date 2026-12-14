"""Operator edits to the three physical Zebra identity settings."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from zebra_day import hardware
from zebra_day.cmd_mgr import ZebraPrinter

SETTINGS = {
    "location": "device.location",
    "aquarium_id": "device.user_p1",
    "zebra_euid": "device.user_p2",
}


def _get(channel, key):
    """Only an explicit empty quoted response means unassigned."""
    command = f'! U1 getvar "{SETTINGS[key]}"\r\n'
    channel.sendall(command.encode("ascii"))
    reply = bytearray()
    while True:
        chunk = channel.recv(4096)
        if not chunk:
            raise hardware.PrinterUnavailable(f"Incomplete response for {SETTINGS[key]}")
        reply.extend(chunk)
        value = bytes(reply).strip(b"\r\n \t")
        if not value:
            continue
        if value in (b"?", b'"?"'):
            return None
        if not value.startswith(b'"') or len(value) > 130:
            raise hardware.PrinterUnavailable(f"Invalid response for {SETTINGS[key]}")
        if len(value) >= 2 and value.endswith(b'"'):
            if not re.fullmatch(rb"[\x20-\x21\x23-\x7e]*", value[1:-1]):
                raise hardware.PrinterUnavailable(f"Unreadable response for {SETTINGS[key]}")
            return value[1:-1].decode("ascii")


def require_matching_marker(channel, euid):
    """Unavailable fields cannot prove identity. A conflicting P2 must stop a write."""
    try:
        owner = _get(channel, "zebra_euid")
    except TimeoutError:
        # This connection cannot be reused after a missing SGD answer.
        raise hardware.PrinterUnavailable("Printer did not complete its P2 reply") from None
    if owner and owner != euid:
        raise hardware.ChassisConflict("P2 identifies a different printer")


def read(printer):
    values = dict.fromkeys(SETTINGS)
    with hardware.connection(printer.ip_address, ZebraPrinter.DEFAULT_TIMEOUT) as channel:
        identity = hardware.identify(channel, printer.serial)
        # Older printers may not answer a location query. Preserve prior replies
        # but never attribute a delayed reply to a different field.
        for key in ("zebra_euid", "aquarium_id", "location"):
            try:
                values[key] = _get(channel, key)
            except TimeoutError:
                break
    return {
        "serial": identity["serial"],
        "printer_euid": printer.euid,
        "lab": printer.lab,
        "fields": values,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _changes(printer, expected, location, aquarium_id, assign_euid):
    updates = {}
    if location is not None:
        if (
            not location.strip()
            or not re.fullmatch(r"[ -~]{1,128}", location)
            or any(c in location for c in '"\\^~')
        ):
            raise ValueError(
                "Use 1 to 128 printable ASCII characters without quotes, "
                "backslashes, carets or tildes for location"
            )
        updates["location"] = location
    if aquarium_id is not None:
        if not re.fullmatch(r"[1-9][0-9]{0,19}", aquarium_id):
            raise ValueError("Enter the positive numeric Aquarium printer ID, up to 20 digits")
        updates["aquarium_id"] = aquarium_id
    if assign_euid:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,20}", printer.euid):
            raise ValueError("The complete Zebra Day printer EUID cannot be encoded in P2")
        if expected.get("zebra_euid") != "":
            raise hardware.ChassisConflict("P2 can only be assigned when empty")
        updates["zebra_euid"] = printer.euid
    if not updates or updates.keys() != expected.keys():
        raise ValueError("Supply the observed value for each selected setting")
    return updates


def _json_response(channel, sent):
    # A Link-OS JSON set returns the resulting values in the write response itself.
    buf = bytearray()
    while True:
        chunk = channel.recv(4096)
        if not chunk:
            raise hardware.PrinterUnavailable("Missing JSON set response")
        buf.extend(chunk)
        data = bytes(buf).strip()
        if not data:
            continue
        if not data.startswith(b"{") or len(data) > 4096:
            raise hardware.PrinterUnavailable("Invalid JSON set response")
        if data.endswith(b"}"):
            break
    try:
        response = json.loads(data)
    except (UnicodeError, ValueError) as exc:
        raise hardware.PrinterUnavailable("Unreadable JSON set response") from exc
    if not isinstance(response, dict):
        raise hardware.PrinterUnavailable("Unexpected JSON set response")
    different = [name for name, value in sent.items() if response.get(name) != value]
    if different:
        return "dispatch_unknown", "Printer did not confirm " + ", ".join(different)
    return "sent", "Printer returned the requested values for " + ", ".join(sent)


def apply(repo, printer, request_id, expected, location, aquarium_id, assign_euid):
    updates = _changes(printer, expected, location, aquarium_id, assign_euid)
    claimed, receipt = repo.claim_control(
        printer,
        request_id,
        "device_metadata",
        None,
        metadata={"expected": expected, "requested": updates},
    )
    if not claimed:
        return receipt
    sending = False
    try:
        with hardware.connection(printer.ip_address, ZebraPrinter.DEFAULT_TIMEOUT) as channel:
            identity = hardware.identify(channel, printer.serial)
            if "zebra_euid" not in expected:
                owner = _get(channel, "zebra_euid")
                if owner and owner != printer.euid:
                    raise hardware.ChassisConflict("P2 identifies a different printer")
            for key in expected:
                current = _get(channel, key)
                if current is None:
                    raise hardware.ChassisConflict(f"{SETTINGS[key]} is unavailable")
                if current != expected[key]:
                    raise hardware.ChassisConflict(f"{SETTINGS[key]} changed. Read settings again")
            sent = {SETTINGS[k]: v for k, v in updates.items() if v != expected[k]}
            if not sent:
                raise hardware.ChassisConflict("Selected values are unchanged")
            # The GK series uses line-oriented SGD. Link-OS ZT and ZD printers
            # support JSON set with a response, including multiple settings.
            link_os = re.search(r"\b(?:ZT230|ZD421|ZD621)\b", identity["model"], re.I)
            if link_os:
                command = "{}" + json.dumps(sent, separators=(",", ":")) + "\r\n"
            else:
                command = "".join(f'! U1 setvar "{k}" "{v}"\r\n' for k, v in sent.items())
            sending = True
            channel.sendall(command.encode("ascii"))
            if link_os:
                state, detail = _json_response(channel, sent)
            else:
                state, detail = "sent", "SGD sent. The printer does not acknowledge line-mode sets."
    except (OSError, hardware.ChassisConflict) as error:
        state, detail = ("dispatch_unknown" if sending else "not_sent"), str(error)
    return repo.finish_control(printer, request_id, state, detail)
