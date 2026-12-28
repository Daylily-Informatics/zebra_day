"""The virtual printers and operation receipts owned by one simulator session.

The existing wire fields named euid carry short, random session handles only.
No handle names an object in the shared fleet. Session.run serializes updates.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from ipaddress import IPv4Address
from secrets import token_hex
from types import SimpleNamespace
from typing import Any

from zebra_day.hardware import ChassisConflict
from zebra_day.simulation_settings import SimulationSettings


def _handle() -> str:
    # P2 accepts at most twenty printable alphanumeric or hyphen characters.
    return "sim-" + token_hex(8)


@dataclass
class SimulationPrinter:
    printer_id: str
    lab: str
    ip_address: str
    printer_name: str = ""
    lab_location: str = ""
    manufacturer: str = "zebra"
    model: str = ""
    serial: str = ""
    label_profiles: list[str] = field(default_factory=list)
    default_label_profile: str = ""
    print_method: str = "socket"
    notes: str = ""
    lsmc_euid: str = ""
    state: str = "Unknown"
    status: str = "draft"
    discovery_source: str = ""
    device_manifest: dict[str, Any] = field(default_factory=dict)
    euid: str = ""
    record_revision: int | None = None

    @property
    def identity_review(self) -> str:
        return str(self.device_manifest.get("identity_review") or "")

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


class SimulationFleet(SimulationSettings):
    """In-memory implementation of the discovery and device operation interfaces."""

    def __init__(self):
        self.repository = self
        self.settings = SimpleNamespace(default_scan_wait_seconds=0.5)
        self._labs: dict[str, dict] = {}
        self._printers: dict[str, SimulationPrinter] = {}
        self._controls: dict[str, tuple[str, str | None, dict]] = {}
        self._init_settings()

    def upsert_lab(self, lab, payload=None, *, expected_revision=None):
        lab = lab.strip()
        if not lab:
            raise ValueError("lab is required")
        prior = self._labs.get(lab)
        if expected_revision != (prior["record_revision"] if prior else None):
            raise ValueError("Lab changed since it was read")
        self._labs[lab] = {
            "display_name": lab.replace("-", " ").title(),
            "description": "",
            **deepcopy(payload or {}),
            "lab": lab,
            "record_revision": prior["record_revision"] + 1 if prior else 1,
        }
        return deepcopy(self._labs[lab])

    def list_printers(self, lab=None):
        rows = [p for p in self._printers.values() if lab is None or p.lab == lab]
        return deepcopy(sorted(rows, key=lambda p: (p.lab, p.printer_id)))

    def get_printer_by_euid(self, printer_euid):
        return deepcopy(self._printers.get(printer_euid))

    def require_printer(self, lab, printer_handle):
        printer = self.get_printer_by_euid(printer_handle)
        if printer is None or printer.lab != lab:
            raise ChassisConflict("Select a printer from the current simulation")
        return printer

    def upsert_printer(self, printer: SimulationPrinter) -> SimulationPrinter:
        if not IPv4Address(printer.ip_address).is_loopback:
            raise ChassisConflict("Simulation printers must use a loopback address")
        if printer.euid:
            prior = self.require_printer(printer.lab, printer.euid)
            if (
                prior.printer_id != printer.printer_id
                or prior.record_revision is None
                or prior.record_revision != printer.record_revision
            ):
                raise ValueError("Printer changed since it was read. Scan again.")
            record = replace(printer, record_revision=prior.record_revision + 1)
        else:
            if printer.record_revision is not None or any(
                p.lab == printer.lab and p.printer_id == printer.printer_id
                for p in self._printers.values()
            ):
                raise ValueError("Use the current printer handle and revision")
            record = replace(printer, euid=_handle(), record_revision=1)
        self._printers[record.euid] = deepcopy(record)
        return record

    def reconcile_discovery(self, lab, device):
        """A serial can move. An occupied address cannot change owners."""
        serial = device["serial"].strip()
        address = device["ip_address"]
        if not serial or device["notes"] != "zpl":
            raise ChassisConflict("A verified ZPL reply with a serial is required")
        matched = occupant = None
        for row in self._printers.values():
            same_serial = row.serial.casefold() == serial.casefold()
            if row.lab != lab:
                if same_serial and row.lab in device["scope"]:
                    raise ChassisConflict("Already assigned to another lab")
                continue
            if same_serial:
                if matched is not None:
                    raise ChassisConflict("Multiple records match the discovered chassis")
                matched = row
            if row.ip_address == address:
                if occupant is not None:
                    raise ChassisConflict("Multiple records match the discovered address")
                occupant = row
        if occupant is not None and occupant is not matched:
            raise ChassisConflict(f"Address {address} belongs to another registered chassis")
        marker = device.get("zebra_euid")
        if marker and (matched is None or marker != matched.euid):
            raise ChassisConflict("P2 conflicts with the registered serial")
        if matched is None:
            record = SimulationPrinter(
                printer_id="serial-" + serial,
                lab=lab,
                ip_address=address,
                printer_name=device.get("printer_name") or address,
                model=device.get("model", ""),
                serial=serial,
                notes=device["notes"],
                discovery_source=device["notes"],
                device_manifest={"hardware": device.get("identity", {})},
            )
        else:
            record = replace(
                matched,
                ip_address=address,
                serial=serial,
                model=device.get("model") or matched.model,
                discovery_source=device["notes"],
                device_manifest={
                    **matched.device_manifest,
                    "identity_review": "",
                    "hardware": device.get("identity") or matched.device_manifest.get("hardware", {}),
                },
            )
        return self.upsert_printer(record)

    def claim_control(self, printer, request_id, action, snapshot, *, metadata=None):
        current = self.require_printer(printer.lab, printer.euid)
        if (
            current.serial != printer.serial
            or current.ip_address != printer.ip_address
            or current.status != "active"
        ):
            raise ChassisConflict("Registration changed before the device operation")
        if action == "restore" and snapshot and metadata is None:
            self.configuration(printer.lab, printer.euid, snapshot)
        elif action != "device_metadata" or snapshot is not None or metadata is None:
            raise ValueError("Select a virtual marker edit or a saved configuration")
        intent = {"lab": printer.lab, "registered_serial": printer.serial, "action": action}
        if metadata is not None:
            intent["metadata"] = deepcopy(metadata)
        if request_id in self._controls:
            handle, source, receipt = self._controls[request_id]
            if (
                handle != printer.euid
                or source != snapshot
                or any(receipt.get(k) != v for k, v in intent.items())
            ):
                raise ChassisConflict("Request ID is already bound to another operation")
            return False, deepcopy(receipt)
        receipt = {
            **intent,
            "operation_euid": _handle(),
            "request_id": request_id,
            "status": "dispatch_pending",
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        self._controls[request_id] = (printer.euid, snapshot, receipt)
        return True, deepcopy(receipt)

    def finish_control(self, printer, request_id, state, detail):
        handle, _, receipt = self._controls[request_id]
        if handle != printer.euid or receipt["lab"] != printer.lab:
            raise ChassisConflict("Request ID is already bound to another printer")
        receipt.update(status=state, detail=detail, finished_at=datetime.now(timezone.utc).isoformat())
        return deepcopy(receipt)
