"""Native ZPL identity, reported media, and serial-bound configuration writes."""

from __future__ import annotations

import re
import socket
from contextlib import contextmanager
from datetime import datetime, timezone
from time import monotonic
from typing import Any


class ChassisConflict(ValueError):
    """The target is not the uniquely registered physical device."""


class PrinterUnavailable(OSError):
    """A complete device reply could not be obtained."""


def host_identity(reply: str) -> dict[str, Any] | None:
    fields = [part.strip() for part in reply.strip().strip("\x02\x03").split(",")]
    if len(fields) < 4 or not fields[0]:
        return None
    density = fields[2]
    dots_per_mm = int(density) if density.isdecimal() and int(density) > 0 else None
    return {
        "model": fields[0],
        "firmware": fields[1],
        "dots_per_mm": dots_per_mm,
        "dpi": round(dots_per_mm * 25.4, 2) if dots_per_mm else None,
        "memory": fields[3],
        "options": ",".join(fields[4:]),
    }


def hardware_serial(reply: str) -> str | None:
    lines = reply.strip().strip("\x02\x03").splitlines()
    entries = [
        line.strip() for line in lines if line.strip() and "SERIAL NUMBER" not in line.upper()
    ]
    if len(entries) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,79}", entries[0]):
        return None
    if entries[0].upper() in {"UNKNOWN", "NONE", "NULL", "N/A"}:
        return None
    return entries[0]


@contextmanager
def connection(ip: str, timeout: float):
    try:
        with socket.create_connection((ip, 9100), timeout=timeout) as channel:
            yield channel
    except OSError as error:
        raise PrinterUnavailable(f"Printer {ip}: {error}") from error


def query(channel, command: str) -> str:
    channel.sendall(command.encode("ascii"))
    data = bytearray()
    timeout = channel.gettimeout()
    deadline = monotonic() + timeout
    while b"\x03" not in data:
        remaining = deadline - monotonic()
        if remaining <= 0 or len(data) >= 65536:
            raise PrinterUnavailable(f"Incomplete reply to {command}")
        channel.settimeout(remaining)
        chunk = channel.recv(4096)
        if not chunk:
            raise PrinterUnavailable(f"Incomplete reply to {command}")
        data.extend(chunk)
        # ~HI is a single comma-separated line. Some firmware emits it without STX/ETX.
        if (
            command == "~HI"
            and not data.lstrip().startswith(b"\x02")
            and b"\n" in data.lstrip(b"\r\n")
        ):
            break
    channel.settimeout(timeout)
    return data.split(b"\x03", 1)[0].decode("ascii", "replace").strip().removeprefix("\x02").strip()


def identify(channel, expected_serial: str) -> dict[str, Any]:
    identity = host_identity(query(channel, "~HI"))
    serial = hardware_serial(query(channel, "~HQSN"))
    return verified_identity(identity, serial, expected_serial)


def verified_identity(identity, serial, expected_serial) -> dict[str, Any]:
    if identity is None or not serial:
        raise PrinterUnavailable("The printer did not return a model and serial")
    if not expected_serial or serial.casefold() != expected_serial.casefold():
        raise ChassisConflict(f"Expected serial {expected_serial!r}, device reported {serial!r}")
    return {**identity, "serial": serial}


def configuration_and_serial(channel):
    """Use the native serial reply as the end marker for the multiline configuration.

    ^HH can be plain terminal text. ~HQSN always finishes with an ETX frame.
    Request the serial after the configuration starts so the printer orders the two replies.
    """
    channel.sendall(b"^XA^HH^XZ")
    timeout = channel.gettimeout()
    deadline = monotonic() + timeout
    data = bytearray(channel.recv(4096))
    if not data:
        raise PrinterUnavailable("Empty configuration report")
    channel.sendall(b"~HQSN")
    while len(data) < 131072:
        start = data.rfind(b"\x02")
        end = data.find(b"\x03", start + 1)
        if start >= 0 and end > start:
            serial = hardware_serial(data[start + 1 : end].decode("ascii", "replace"))
            if serial:
                channel.settimeout(timeout)
                return report_fields(
                    data[:start].decode("ascii", "replace").strip("\r\n\x02\x03")
                ), serial
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        channel.settimeout(remaining)
        part = channel.recv(4096)
        if not part:
            break
        data.extend(part)
    raise PrinterUnavailable("Printer did not finish the configuration and serial report")


# Only named fields may leave a configuration report or become restore input.
_REPORT_FIELDS = {
    "DARKNESS": "darkness",
    "PRINT SPEED": "speed",
    "PRINT MODE": "print_mode",
    "MEDIA TYPE": "tracking",
    "PRINT METHOD": "method",
    "SENSOR SELECT": "sensor",
    "SENSOR TYPE": "sensor_type",
    "PRINT WIDTH": "width",
    "LABEL LENGTH": "length",
    "LABEL TOP": "label_top",
    "LEFT POSITION": "left_position",
    "TEAR OFF": "tear_off",
    "HEAD CLOSE": "head_close",
    "MEDIA POWER UP": "power_up",
}


def report_fields(reply: str) -> dict[str, str]:
    values = {}
    for line in reply.splitlines():
        for label, key in _REPORT_FIELDS.items():
            match = re.fullmatch(
                r"(.+?)\s{2,}" + re.escape(label), line.strip(), flags=re.IGNORECASE
            )
            if match:
                values[key] = match[1].strip()
                break
    if not values:
        raise PrinterUnavailable("Printer returned no recognized configuration fields")
    return values


def dots(value: str | None) -> int | None:
    match = re.fullmatch(r"(\d+)(?:\s+DOTS)?", value or "", flags=re.IGNORECASE)
    return int(match[1]) if match else None


def observed(
    ip: str, serial: str, timeout: float, *, network: bool = False, expected_marker=None
) -> dict[str, Any]:
    from zebra_day.cmd_mgr import ZebraPrinter

    with connection(ip, timeout) as channel:
        host = host_identity(query(channel, "~HI"))
        fields, physical_serial = configuration_and_serial(channel)
        identity = verified_identity(host, physical_serial, serial)
        if expected_marker:
            from zebra_day.device_metadata import require_matching_marker

            require_matching_marker(channel, expected_marker)
    status = ZebraPrinter(ip).get_host_status(timeout=timeout) or {}
    length = dots(fields.get("length"))
    density = identity["dots_per_mm"]
    media = {
        "tracking": fields.get("tracking"),
        "sensor": fields.get("sensor"),
        "sensor_type": fields.get("sensor_type"),
        "thermal_method": fields.get("method"),
        "paper_out": status.get("paper_out"),
        "ribbon_out": status.get("ribbon_out"),
        "reported_length_dots": length,
        "reported_length_mm": round(length / density, 3)
        if length is not None and density
        else None,
        "configured_print_width_dots": dots(fields.get("width")),
        "head_close_action": fields.get("head_close"),
        "power_up_action": fields.get("power_up"),
        "remaining_labels": None,
    }
    result = {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "identity": identity,
        "media": media,
        "report_fields": fields,
        "faults": {
            key: status.get(key)
            for key in ("paper_out", "ribbon_out", "paused", "head_up", "buffer_full")
        },
    }
    if network:
        interfaces = {}
        for name, setting in (("wired", "internal_wired.mac_addr"), ("wireless", "wlan.mac_addr")):
            with connection(ip, timeout) as channel:
                channel.sendall(f'! U1 getvar "{setting}"\r\n'.encode("ascii"))
                raw = bytearray()
                try:
                    while raw.count(b'"') < 2 and len(raw) < 256:
                        chunk = channel.recv(128)
                        if not chunk or b"\n" in raw:
                            break
                        raw.extend(chunk)
                except TimeoutError:
                    pass  # Older firmware can omit an unsupported SGD response.
            value = raw.decode("ascii", "ignore").strip().strip('"').upper()
            if re.fullmatch(r"(?:[0-9A-F]{2}[:-]){5}[0-9A-F]{2}", value):
                if value.replace("-", ":") != "00:00:00:00:00:00":
                    interfaces[name] = value.replace("-", ":")
        result["network"] = {"ip_address": ip, "interface_macs": interfaces}
    return result


_TRACKING = {"CONTINUOUS": "N", "GAP/NOTCH": "W", "WEB": "W", "MARK": "M", "BLACK MARK": "M"}
_METHOD = {
    "DIRECT-THERMAL": "D",
    "DIRECT THERMAL": "D",
    "THERMAL-TRANS.": "T",
    "THERMAL TRANS": "T",
    "THERMAL TRANSFER": "T",
}
_MODE = {
    "TEAR OFF": "T",
    "TEAR-OFF": "T",
    "PEEL OFF": "P",
    "PEEL-OFF": "P",
    "CUTTER": "C",
    "REWIND": "R",
    "APPLICATOR": "A",
}
_FEED = {"NO MOTION": "N", "FEED": "F", "CALIBRATION": "C", "LENGTH": "L", "SHORT CAL": "S"}


def restore_settings(fields: dict[str, str], model: str) -> dict[str, str]:
    """Return named settings with strictly encoded ZPL, excluding job geometry and networking."""
    commands = {}
    for key, prefix, choices in (
        ("tracking", "^MN", _TRACKING),
        ("method", "^MT", _METHOD),
        ("print_mode", "^MM", _MODE),
    ):
        if fields.get(key) in choices:
            commands[key] = prefix + choices[fields[key]]
    family = model.upper().split("-")[0].split()[0]
    sensor = {"TRANSMISSIVE": "T", "REFLECTIVE": "R"}.get(fields.get("sensor", ""))
    if family in {"ZT230", "ZD421", "ZD621"} and sensor:
        commands["sensor"] = "^JS" + sensor
    dark = re.fullmatch(r"\+?(\d{1,2}(?:\.\d)?)", fields.get("darkness", ""))
    if dark and float(dark[1]) <= 30:
        commands["darkness"] = "~SD" + dark[1]
    speed = re.fullmatch(r"(\d{1,2})(?:\.0)?\s*IPS", fields.get("speed", ""))
    if speed and 0 < int(speed[1]) <= 30:
        commands["speed"] = "^PR" + speed[1]
    if fields.get("power_up") in _FEED and fields.get("head_close") in _FEED:
        commands["feed_actions"] = (
            "^MF" + _FEED[fields["power_up"]] + "," + _FEED[fields["head_close"]]
        )
    for key, prefix in (("label_top", "^LT"), ("left_position", "^LS"), ("tear_off", "~TA")):
        value = fields.get(key, "")
        if re.fullmatch(r"[+-]?\d{1,4}", value):
            commands[key] = prefix + str(int(value))
    return commands
