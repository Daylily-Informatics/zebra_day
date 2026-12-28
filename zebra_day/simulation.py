"""One trusted worker owns isolated simulator sessions. Serve only on a private Unix socket."""

from __future__ import annotations

import argparse
import os
import socket
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event, RLock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from zebra_day.discovery import activate_drafts, scan
from zebra_day.simulation_fleet import SimulationFleet
from zebra_day.simulator import PrinterProfile, SimulatedPrinter


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: Literal["GK420t", "ZD421", "ZD621", "ZT230"]
    density: Literal[8, 12]
    state: Literal[
        "ready", "silent", "paper_out", "ribbon_out", "head_up", "paused", "buffer_full", "web_only"
    ] = "ready"
    length: int = Field(default=240, gt=0, le=65535)
    width: int = Field(default=800, gt=0, le=65535)
    tracking: Literal["GAP/NOTCH", "MARK", "CONTINUOUS"] = "GAP/NOTCH"
    method: Literal["THERMAL-TRANS.", "DIRECT-THERMAL"] = "THERMAL-TRANS."
    sensor: Literal["TRANSMISSIVE", "REFLECTIVE"] = "TRANSMISSIVE"


class Selection(BaseModel):
    euid: str
    revision: int
    name: str = ""
    location: str = ""


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "start",
        "list",
        "status",
        "change",
        "move",
        "scan",
        "activate",
        "refresh",
        "assign",
        "reset",
        "conflict",
        "preview",
        "capture",
        "stop",
        "cancel",
        "backup",
        "compare",
        "restore",
        "configurations",
    ]
    session: str = ""
    scenario: Literal["custom", "duplicate", "occupied", "unsupported"] = "custom"
    profiles: list[Profile] = Field(default_factory=list, max_length=254)
    device: int = Field(default=0, ge=0)
    selected: list[Selection] = Field(default_factory=list)
    label: str = ""
    sample: str = ""
    preview_id: str = ""
    design: str = ""
    density: Literal[8, 12, 24] | None = None
    values: dict[str, str] = Field(default_factory=dict)
    snapshot: str = ""


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = Field(min_length=1)
    subject: str = Field(min_length=1)


class PrivateLabel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str
    label: str
    revision: int = Field(gt=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    density: Literal[8, 12, 24]
    activation: str = Field(pattern=r"^[0-9a-f]{64}$")


class Envelope(BaseModel):
    """The authorized web service supplies the caller and resolves private artwork."""

    model_config = ConfigDict(extra="forbid")
    actor: Actor
    lab: str = Field(min_length=1)
    admin: StrictBool
    command: Control
    private_job: PrivateLabel | None = None

    @model_validator(mode="after")
    def bind_artwork(self):
        command, artwork = self.command, self.private_job
        if not command.design and artwork is None:
            return self
        if (
            command.action not in {"preview", "capture"}
            or not command.design
            or artwork is None
            or artwork.name != command.design
            or artwork.density != command.density
        ):
            raise ValueError("Select the authorized private design for this virtual printhead")
        return self


class Session:
    def __init__(self, owner, lab, command):
        if not command.profiles:
            raise ValueError("Add at least one simulated printer")
        self.key = uuid4().hex
        self.lab = "simulation_" + self.key
        self.client = SimulationFleet()
        self.owner, self.origin = owner, lab
        self.devices = []
        self.lock = RLock()
        self.cancel = Event()
        self.report = None
        self.observations = {}
        self.previews = {}
        self.captures = []
        self.closed = False
        self.scenario = command.scenario
        # Never accept an address or a physical identifier from the browser.
        self.space = int(self.key[:4], 16)
        try:
            for i, entry in enumerate(command.profiles):
                index = 0 if i == 1 and self.scenario == "duplicate" else i
                profile = PrinterProfile(serial=f"SIM{self.key[:8]}{index}")
                self.apply(profile, entry)
                if self.scenario == "unsupported":
                    profile.location = profile.aquarium_id = profile.zebra_euid = None
                self.devices.append(self.listen(i + 1, profile))
            self.client.repository.upsert_lab(
                self.lab, {"display_name": "Simulation " + self.key[:8]}
            )
        except Exception:
            self.close()
            raise

    @staticmethod
    def apply(profile, entry):
        profile.model = entry.model + " ZPL"
        profile.dots_per_mm = entry.density
        profile.method, profile.sensor = entry.method, entry.sensor
        profile.length, profile.width, profile.tracking = entry.length, entry.width, entry.tracking
        for flag in (
            "silent",
            "paper_out",
            "ribbon_out",
            "head_up",
            "paused",
            "buffer_full",
            "web_only",
        ):
            setattr(profile, flag, flag == entry.state)

    def listen(self, slot, profile):
        host = f"127.{self.space >> 8}.{self.space & 255}.{slot}"
        dev = SimulatedPrinter(host=host, zpl_port=9100, http_port=18080, profile=profile)
        dev.start()
        return dev

    def close(self):
        self.cancel.set()
        with self.lock:
            self.closed = True
            with ThreadPoolExecutor() as pool:
                list(pool.map(lambda d: d.stop(), self.devices))

    def summary(self):
        return {"session": self.key, "lab": self.origin, "devices": len(self.devices)}

    def run(self, command, private_job=None):
        if command.action == "cancel":
            self.cancel.set()
            return {"state": "cancel_requested"}
        with self.lock:
            if self.closed:
                raise ValueError("Session stopped")
            action = command.action
            data = self.summary()
            if action == "scan":
                if self.scenario == "occupied" and self.report and self.report.get("replied"):
                    # A different chassis takes the old address between the two scans.
                    self.devices[0].profile.serial = "REPLACEMENT" + self.key[:8]
                    self.scenario = "custom"
                self.cancel.clear()
                self.report = None
                try:
                    self.report = scan(
                        self.client,
                        self.lab,
                        [d.host for d in self.devices],
                        scope=[self.lab],
                        http_port=18080,
                        cancelled=self.cancel.is_set,
                    )
                except InterruptedError:
                    self.report = {"state": "canceled", "results": []}
            elif action == "activate":
                verified = {
                    r["euid"]
                    for r in (self.report or {}).get("results", [])
                    if r["outcome"] in {"draft", "known", "moved"}
                }
                if any(item.euid not in verified for item in command.selected):
                    raise ValueError("Scan the simulated fleet and choose a verified draft")
                data["activation"] = activate_drafts(
                    self.client,
                    self.lab,
                    [x.model_dump() for x in command.selected],
                    conflict_type=ValueError,
                )
            elif action not in {"start", "status"}:
                if command.device >= len(self.devices):
                    raise ValueError("Unknown virtual device")
                dev = self.devices[command.device]
                profile = dev.profile
                if action == "move":
                    occupied = {int(d.host.split(".")[-1]) for d in self.devices}
                    free = next(n for n in range(1, 256) if n not in occupied)
                    replacement = self.listen(free, profile)
                    self.devices[command.device] = replacement
                    if dev.host in self.observations:
                        self.observations[replacement.host] = self.observations.pop(dev.host)
                    dev.stop()
                    self.report = None
                elif action == "change":
                    if len(command.profiles) != 1:
                        raise ValueError("Select a device profile")
                    self.apply(profile, command.profiles[0])
                    self.report = None
                elif action == "reset":
                    for field in ("location", "aquarium_id", "zebra_euid"):
                        if getattr(profile, field) is not None:
                            setattr(profile, field, "")
                    self.report = None
                else:
                    rows = self.client.repository.list_printers(self.lab)
                    matched = next(
                        (
                            r
                            for r in rows
                            if r.ip_address == dev.host and r.serial == profile.serial
                        ),
                        None,
                    )
                    if not matched:
                        raise ValueError("Discover the device at its current address first")
                    if action == "conflict":
                        other = next((r for r in rows if r.euid != matched.euid), None)
                        if not other:
                            raise ValueError("Register a second virtual device first")
                        profile.zebra_euid = other.euid
                        self.report = None
                    elif action == "assign":
                        if profile.zebra_euid != "":
                            raise ValueError("P2 must be empty")
                        if matched.status != "active":
                            raise ValueError("Activate this virtual printer first")
                        from zebra_day.device_metadata import apply

                        data["metadata"] = apply(
                            self.client.repository,
                            matched,
                            str(uuid4()),
                            {"zebra_euid": ""},
                            None,
                            None,
                            True,
                        )
                    elif action == "configurations":
                        data["snapshots"] = self.client.repository.configurations(
                            self.lab, matched.euid
                        )
                    elif action == "restore":
                        if not command.snapshot:
                            raise ValueError("Select a saved simulation configuration")
                        data["recovery"] = self.client._apply_settings(
                            matched, str(uuid4()), "restore", command.snapshot
                        )
                    elif action in {"refresh", "backup", "compare"}:
                        from zebra_day.cmd_mgr import ZebraPrinter
                        from zebra_day.hardware import observed

                        current = observed(
                            dev.host,
                            matched.serial,
                            ZebraPrinter.DEFAULT_TIMEOUT,
                            expected_marker=matched.euid,
                        )
                        self.observations[dev.host] = current
                        if action == "backup":
                            if matched.identity_review or matched.status != "active":
                                raise ValueError("Select an active, identified virtual printer")
                            data["backup"] = self.client.repository.retain_observation(
                                matched, current, capture=True
                            )
                        elif action == "compare":
                            saved = self.client.repository.configuration(
                                self.lab, matched.euid, command.snapshot
                            )
                            data["comparison"] = self.client.compare_readings(
                                saved, current, command.snapshot
                            )
                    elif action in {"preview", "capture"}:
                        if matched.status != "active" or profile.silent or profile.web_only:
                            raise ValueError("Select an active and responding virtual printer")
                        if matched.identity_review or (
                            profile.zebra_euid and profile.zebra_euid != matched.euid
                        ):
                            raise ValueError("Resolve the identity conflict")
                        # Capture is local. There is deliberately no live dispatch route.
                        destination = (dev.host, matched.euid, profile.dots_per_mm, profile.width)
                        if (
                            private_job is not None
                            and private_job["density"] != profile.dots_per_mm
                        ):
                            raise ValueError("The virtual printhead changed. Preview again.")
                        if action == "preview":
                            if private_job is not None:
                                preview = {
                                    k: v for k, v in private_job.items() if k != "activation"
                                }
                                preview["private"] = True
                            else:
                                from zebra_day.label_library import Artwork, catalogue

                                entry = catalogue()[command.sample]
                                art = Artwork.model_validate(entry["art"])
                                preview = {
                                    "name": art.name,
                                    "revision": entry["revision"],
                                    "width": art.width,
                                    "height": art.height,
                                    "density": profile.dots_per_mm,
                                    "label": art.render(profile.dots_per_mm, art.samples),
                                }
                            if round(preview["width"] * profile.dots_per_mm) > profile.width:
                                raise ValueError("This label exceeds the virtual print width")
                            preview["preview_id"] = uuid4().hex
                            self.previews[command.device] = (destination, preview, private_job)
                            data["preview"] = preview
                        else:
                            if command.preview_id:
                                pending = self.previews.get(command.device)
                                if (
                                    not pending
                                    or pending[0] != destination
                                    or pending[1]["preview_id"] != command.preview_id
                                    or pending[2] != private_job
                                ):
                                    raise ValueError("Preview this virtual destination again")
                                _, captured, _ = self.previews.pop(command.device)
                            else:
                                if private_job is not None or not command.label.strip():
                                    raise ValueError("Supply a format to capture")
                                captured = {
                                    "name": "One-off ZPL",
                                    "revision": None,
                                    "label": command.label,
                                }
                            profile.last_format = captured["label"]
                            self.captures.append({**captured, "device": matched.euid})
                            data["captured"] = captured["label"]
            from zebra_day.label_library import catalogue

            printers = self.client.repository.list_printers(self.lab)
            # The wire field euid contains only this session's virtual printer handle.
            handles = {(p.ip_address, p.serial): p.euid for p in printers}
            data.update(
                report=self.report,
                captures=self.captures,
                examples={k: v["art"]["name"] for k, v in catalogue().items()},
                devices=[
                    {
                        "address": dev.host,
                        "handle": handles.get((dev.host, dev.profile.serial)),
                        "profile": asdict(dev.profile),
                        "observation": self.observations.get(dev.host),
                    }
                    for dev in self.devices
                ],
                printers=[p.to_payload() for p in printers],
            )
            return data


def build_worker():
    sessions = {}
    guard = RLock()

    @asynccontextmanager
    async def lifecycle(app):
        try:
            yield
        finally:
            for session in list(sessions.values()):
                session.close()
            sessions.clear()

    app = FastAPI(lifespan=lifecycle, docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/control")
    def control(payload: Envelope):
        command = payload.command
        owner = (payload.actor.issuer, payload.actor.subject)
        lab = payload.lab
        try:
            with guard:
                if command.action == "list":
                    return {
                        "sessions": [
                            {**s.summary(), "can_reopen": s.owner == owner}
                            for s in sessions.values()
                            if s.origin == lab and (s.owner == owner or payload.admin)
                        ]
                    }
                if command.action == "start":
                    target = Session(owner, lab, command)
                    sessions[target.key] = target
                else:
                    target = sessions.get(command.session)
                    if (
                        target is None
                        or lab != target.origin
                        or (
                            target.owner != owner
                            and not (payload.admin and command.action == "stop")
                        )
                    ):
                        raise HTTPException(404, "Session unavailable")
                if command.action == "stop":
                    sessions.pop(target.key)
            if command.action == "stop":
                target.close()
                return {"state": "stopped"}
            private_job = payload.private_job.model_dump() if payload.private_job else None
            return target.run(command, private_job)
        except (ValueError, OSError, KeyError) as error:
            raise HTTPException(409, str(error)) from error

    return app


@contextmanager
def private_listener(path: Path):
    """Keep the control socket private, including during restarts after a worker exit."""
    import fcntl

    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        # The only writer owns this directory for the lifetime of the listener.
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(mode):
                raise ValueError("Simulator socket path is occupied by a non-socket")
            path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            try:
                os.chmod(path, 0o600)
                listener.listen()
                yield listener
            finally:
                path.unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Isolated Zebra Day printer simulator")
    parser.add_argument("--socket", type=Path, required=True)
    args = parser.parse_args()
    if not args.socket.is_absolute():
        parser.error("Use an absolute private socket path")
    if os.geteuid() != 1000 or {name for _, name in socket.if_nameindex()} != {"lo"}:
        parser.error("Run as UID 1000 with only the loopback network interface")
    os.umask(0o077)
    with private_listener(args.socket) as listener:
        uvicorn.Server(uvicorn.Config(build_worker())).run(sockets=[listener])


if __name__ == "__main__":
    main()
