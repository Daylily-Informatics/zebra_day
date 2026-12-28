"""Settings and configuration history for one in-memory simulator session."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from secrets import token_hex

from zebra_day import hardware
from zebra_day.recovery import PrinterRecovery


class SimulationSettings:
    """The session lock serializes capture and restore on its loopback fleet."""

    def _init_settings(self):
        self._snapshots: dict[tuple[str, str], dict[str, dict]] = {}

    def _settings_printer(self, printer):
        current = self.require_printer(printer.lab, printer.euid)
        if (
            current.ip_address != printer.ip_address
            or current.serial.casefold() != printer.serial.casefold()
        ):
            raise hardware.ChassisConflict("Virtual printer registration changed")
        return current

    def configurations(self, lab, printer_euid):
        self.require_printer(lab, printer_euid)
        saved = self._snapshots.get((lab, printer_euid), {})
        return [deepcopy(row) for row in reversed(saved.values())]

    def configuration(self, lab, printer_euid, snapshot):
        self.require_printer(lab, printer_euid)
        try:
            return deepcopy(self._snapshots[lab, printer_euid][snapshot])
        except KeyError:
            raise KeyError("Saved configuration does not belong to this printer") from None

    def retain_observation(self, printer, observation, *, capture):
        current = self._settings_printer(printer)
        identity = observation["identity"]
        if current.serial.casefold() != identity["serial"].casefold():
            raise hardware.ChassisConflict("Registration changed during the printer observation")
        if capture and (current.identity_review or current.status != "active"):
            raise hardware.ChassisConflict("Select an active, identified virtual printer")

        manifest = current.device_manifest
        observed_at = observation["observed_at"]
        if observed_at >= manifest.get("loaded_media", {}).get("observed_at", ""):
            media = {**observation["media"], "observed_at": observed_at}
            manifest.update(hardware=identity, loaded_media=media)
            if "network" in observation:
                manifest["network"] = observation["network"]
            self.upsert_printer(replace(current, device_manifest=manifest, model=identity["model"]))

        result = {**observation, "printer_euid": current.euid, "lab": current.lab}
        if capture:
            # The existing response keys carry only private session handles.
            handle = "sim-" + token_hex(8)
            saved = self._snapshots.setdefault((current.lab, current.euid), {})
            saved[handle] = {
                **deepcopy(observation),
                "kind": "saved_configuration",
                "configuration_euid": handle,
            }
            result["configuration_euid"] = handle
        return result

    compare_readings = staticmethod(PrinterRecovery.compare_readings)

    def _apply_settings(self, printer, request_id, action, snapshot):
        if action != "restore" or not snapshot:
            raise ValueError("Select a saved simulation configuration for restore")
        current = self._settings_printer(printer)
        # Reuse the serial, P2 and printhead checks and actual ZPL transport.
        # Configuration lookup and control receipts belong to this session.
        return PrinterRecovery._apply_settings(self, current, request_id, action, snapshot)
