"""Exercise the private worker without a deployment, physical printers or TapDB."""

import re
import sys
from contextlib import nullcontext
from ipaddress import ip_address
from itertools import count
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from zebra_day import hardware, printer_protocol, simulation
from zebra_day.cmd_mgr import ZebraPrinter
from zebra_day.simulator import SimulatedPrinter, _build_zpl_response

PROFILE = {"model": "ZD421", "density": 8}
OWNER = {"issuer": "staff", "subject": "operator"}
OTHER = {"issuer": "staff", "subject": "colleague"}
PRIVATE = {
    "name": "Private label",
    "label": "^XA^FDExample^FS^XZ",
    "width": 40,
    "height": 20,
    "revision": 1,
    "activation": "a" * 64,
    "density": 8,
}


class _Channel:
    """Use the simulator's real ZPL responses in place of a TCP connection."""

    def __init__(self, profile, timeout):
        self.profile, self.timeout, self.buffer = profile, timeout, b""

    def gettimeout(self):
        return self.timeout

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendall(self, data):
        reply = _build_zpl_response(data.decode().strip(), self.profile)
        if reply:
            self.buffer += reply.encode()

    def recv(self, size):
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data


@pytest.fixture
def devices(monkeypatch):
    """All protocol endpoints are session-owned loopback profiles in this process."""
    profiles = {}
    numbers = count(1)

    def start(device):
        assert ip_address(device.host).is_loopback
        profiles[device.host] = device.profile

    # A worker gets no TapDB runtime, registry allocator, production client or config.
    blocked = {"daylily_tapdb", "meridian_euid", "zebra_day.client"}
    blocked.update(name for name in sys.modules if name.partition(".")[0] in blocked)
    for name in blocked:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delenv("ZEBRA_DAY_CONFIG_PATH", raising=False)
    monkeypatch.delenv("ZEBRA_DAY_DEPLOYMENT_CODE", raising=False)
    # Distinct address blocks keep concurrent virtual listeners deterministic.
    monkeypatch.setattr(simulation, "uuid4", lambda: UUID(int=next(numbers) << 112))
    monkeypatch.setattr(SimulatedPrinter, "start", start)
    monkeypatch.setattr(SimulatedPrinter, "stop", lambda device: profiles.pop(device.host))
    monkeypatch.setattr(printer_protocol, "sleep", lambda elapsed: None)
    monkeypatch.setattr(
        ZebraPrinter,
        "send_command",
        lambda printer, command, timeout: _build_zpl_response(command, profiles[printer.ip_address]),
    )
    monkeypatch.setattr(
        hardware,
        "connection",
        lambda ip, timeout: nullcontext(_Channel(profiles[ip], timeout)),
    )
    monkeypatch.setattr(
        printer_protocol,
        "_http_probe",
        lambda ip, port, timeout: {"source": "http"} if profiles[ip].web_only else None,
    )
    return profiles


def _send(
    http,
    action,
    session="",
    *,
    status=200,
    actor=OWNER,
    lab="lab",
    admin=False,
    private_job=None,
    **fields,
):
    payload = {
        "actor": actor,
        "lab": lab,
        "admin": admin,
        "command": {"action": action, "session": session, **fields},
    }
    if private_job is not None:
        payload["private_job"] = private_job
    response = http.post("/control", json=payload)
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def worker(devices):
    with TestClient(simulation.build_worker()) as http:
        yield http
    assert not devices


def _start(http, count=1, **fields):
    return _send(http, "start", profiles=[PROFILE] * count, **fields)["session"]


def _drafts(http, session):
    report = _send(http, "scan", session)["report"]
    assert report["state"] == "complete"
    assert all(item["outcome"] == "draft" for item in report["results"])
    return [{"euid": row["euid"], "revision": row["revision"]} for row in report["results"]]


def _activate(http, session):
    selected = _drafts(http, session)
    result = _send(http, "activate", session, selected=selected)
    assert result["activation"] == [
        {"euid": row["euid"], "status": "active"} for row in selected
    ]
    return selected


def test_private_worker_has_no_public_docs_or_live_database_contract(worker):
    assert {(r.path, m) for r in worker.app.routes for m in r.methods} == {("/control", "POST")}
    payload = {"actor": OWNER, "lab": "lab", "admin": False, "command": {"action": "list"}}
    for invalid in (
        {"database": ["name", "login"]},
        {"actor": {"subject": "operator"}},
        {"admin": "true"},
        {"private_job": PRIVATE},
    ):
        assert worker.post("/control", json=payload | invalid).status_code == 422
    for field in ("actor", "lab", "admin"):
        body = {key: value for key, value in payload.items() if key != field}
        assert worker.post("/control", json=body).status_code == 422
    _send(worker, "start", status=422, profiles=[PROFILE | {"ip_address": "192.0.2.1"}])
    _send(worker, "start", status=422, profiles=[PROFILE | {"serial": "user-supplied"}])
    _send(worker, "start", status=409, profiles=[])
    assert _send(worker, "list") == {"sessions": []}


def test_worker_entrypoint_uses_only_the_named_unix_socket(monkeypatch, tmp_path):
    import uvicorn

    path = tmp_path / "simulator.sock"
    listener = object()
    bind = Mock(return_value=nullcontext(listener))
    server = Mock()
    monkeypatch.setattr(sys, "argv", ["simulation", "--socket", str(path)])
    monkeypatch.setattr(simulation.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(simulation.os, "umask", Mock(return_value=0o077))
    monkeypatch.setattr(simulation.socket, "if_nameindex", lambda: [(1, "lo")])
    monkeypatch.setattr(simulation, "private_listener", bind)
    monkeypatch.setattr(uvicorn, "Server", server)
    simulation.main()
    bind.assert_called_once_with(path)
    server.return_value.run.assert_called_once_with(sockets=[listener])


@pytest.mark.parametrize(
    ("uid", "interfaces", "path"),
    [
        (0, ["lo"], "/private.sock"),
        (1000, ["lo", "eth0"], "/private.sock"),
        (1000, ["lo"], "relative.sock"),
    ],
)
def test_worker_rejects_unsafe_launch_before_binding(monkeypatch, uid, interfaces, path):
    bind = Mock()
    monkeypatch.setattr(sys, "argv", ["simulation", "--socket", path])
    monkeypatch.setattr(simulation.os, "geteuid", lambda: uid)
    monkeypatch.setattr(simulation.os, "umask", Mock(return_value=0o077))
    monkeypatch.setattr(simulation.socket, "if_nameindex", lambda: list(enumerate(interfaces, 1)))
    monkeypatch.setattr(simulation, "private_listener", bind)
    with pytest.raises(SystemExit):
        simulation.main()
    bind.assert_not_called()


def test_owner_lab_and_issuer_isolation_and_bounded_manager_access(worker):
    session = _start(worker)
    summary = {"session": session, "lab": "lab", "devices": 1}
    assert _send(worker, "list")["sessions"] == [summary | {"can_reopen": True}]
    for actor in (OTHER, OWNER | {"issuer": "other"}):
        assert _send(worker, "list", actor=actor)["sessions"] == []
        _send(worker, "status", session, actor=actor, status=404)
        _send(worker, "stop", session, actor=actor, status=404)
    assert _send(worker, "list", lab="other", admin=True)["sessions"] == []
    _send(worker, "stop", session, lab="other", admin=True, status=404)
    assert _send(worker, "list", actor=OTHER, admin=True)["sessions"] == [
        summary | {"can_reopen": False}
    ]
    for action in ("status", "scan", "cancel", "capture"):
        _send(worker, action, session, actor=OTHER, admin=True, status=404)
    assert _send(worker, "stop", session, actor=OTHER, admin=True)["state"] == "stopped"
    _send(worker, "status", session, status=404)
    assert _send(worker, "list")["sessions"] == []


def test_separate_sessions_never_share_drafts_p2_or_labels(worker):
    first, second = _start(worker), _start(worker)
    selected = _activate(worker, first)
    other = _drafts(worker, second)
    uid = selected[0]["euid"]
    assert re.fullmatch("sim-[0-9a-f]{16}", uid)
    assert uid != other[0]["euid"]
    _send(worker, "activate", second, selected=selected, status=409)
    active = _send(worker, "assign", first)
    assert active["devices"][0]["profile"]["zebra_euid"] == uid
    assert active["devices"][0]["handle"] == uid
    assert re.fullmatch("sim-[0-9a-f]{16}", active["metadata"]["operation_euid"])
    _send(worker, "assign", first, status=409)
    _send(worker, "capture", first, label="^XA^FDExample^FS^XZ")
    untouched = _send(worker, "status", second)
    assert untouched["printers"][0]["status"] == "draft"
    assert untouched["devices"][0]["profile"]["zebra_euid"] == ""
    assert untouched["captures"] == []
    _send(worker, "stop", first)
    assert _send(worker, "status", second)["printers"] == untouched["printers"]


def test_worker_restart_drops_printers_snapshots_and_captures(devices):
    with TestClient(simulation.build_worker()) as http:
        session = _start(http)
        _activate(http, session)
        _send(http, "backup", session)
        _send(http, "capture", session, label="^XA^FDExample^FS^XZ")
    assert not devices
    with TestClient(simulation.build_worker()) as http:
        assert _send(http, "list") == {"sessions": []}
        _send(http, "status", session, status=404)


def test_stale_draft_cannot_activate_and_moved_serial_keeps_its_handle(worker):
    session = _start(worker)
    (draft,) = _drafts(worker, session)
    stale = draft | {"revision": draft["revision"] + 1}
    result = _send(worker, "activate", session, selected=[stale])
    assert result["activation"][0]["status"] == "review"
    assert result["printers"][0]["status"] == "draft"
    _send(worker, "activate", session, selected=[draft])
    moved = _send(worker, "move", session)
    assert moved["report"] is None
    result = _send(worker, "scan", session)
    assert result["report"]["results"][0]["outcome"] == "moved"
    (printer,) = result["printers"]
    assert printer["euid"] == draft["euid"] and printer["status"] == "active"
    assert printer["ip_address"] == moved["devices"][0]["address"]


def test_conflict_duplicate_and_replaced_device_are_not_registration_success(worker):
    session = _start(worker, 2, scenario="duplicate")
    scan = _send(worker, "scan", session)
    assert scan["printers"] == []
    assert [row["outcome"] for row in scan["report"]["results"]] == ["conflict", "conflict"]
    session = _start(worker, scenario="occupied")
    _activate(worker, session)
    assert _send(worker, "scan", session)["report"]["results"][0]["outcome"] == "conflict"


def test_scan_requires_zpl_identity_and_cancellation_does_not_destroy_session(worker):
    ready = _send(
        worker,
        "start",
        profiles=[PROFILE | {"state": "web_only"}, PROFILE | {"state": "silent"}],
    )
    session = ready["session"]
    assert _send(worker, "cancel", session)["state"] == "cancel_requested"
    result = _send(worker, "scan", session)
    assert result["report"]["checked"] == 2
    assert result["report"]["replied"] == 1
    assert result["report"]["results"][0]["outcome"] == "review"
    assert result["printers"] == []


def test_marker_assignment_is_virtual_and_requires_an_empty_supported_field(worker):
    session = _start(worker, scenario="unsupported")
    _activate(worker, session)
    _send(worker, "assign", session, status=409)
    session = _start(worker)
    _activate(worker, session)
    _send(worker, "assign", session)
    cleared = _send(worker, "reset", session)
    assert cleared["devices"][0]["profile"]["zebra_euid"] == ""
    assert cleared["report"] is None


def test_refresh_reads_selected_device_faults_without_creating_a_backup(worker):
    session = _start(worker)
    _activate(worker, session)
    _send(worker, "change", session, profiles=[PROFILE | {"state": "paper_out"}])
    device = _send(worker, "refresh", session)["devices"][0]
    assert device["observation"]["faults"]["paper_out"] is True
    assert _send(worker, "configurations", session)["snapshots"] == []


def test_wrong_marker_blocks_capture_and_registration(worker):
    session = _start(worker, 2)
    _activate(worker, session)
    _send(worker, "conflict", session)
    _send(worker, "capture", session, label="^XA^XZ", status=409)
    assert _send(worker, "scan", session)["report"]["results"][0]["outcome"] == "conflict"


def test_capture_requires_a_current_preview_for_this_device_and_session(worker):
    session = _start(worker, 2)
    _activate(worker, session)
    preview = _send(worker, "preview", session, sample="tube-id")["preview"]
    key = preview["preview_id"]
    _send(worker, "capture", session, preview_id=key, device=1, status=409)
    other = _start(worker)
    _activate(worker, other)
    _send(worker, "capture", other, preview_id=key, status=409)
    saved = _send(worker, "capture", session, preview_id=key)
    assert saved["captured"] == preview["label"]
    assert saved["captures"][0]["device"] == saved["devices"][0]["handle"]
    _send(worker, "capture", session, preview_id=key, status=409)
    _send(worker, "change", session, profiles=[PROFILE | {"state": "silent"}])
    _send(worker, "preview", session, sample="tube-id", status=409)


def test_private_activation_is_bound_to_preview_without_exposing_the_pin(worker):
    session = _start(worker)
    _activate(worker, session)
    params = {"density": 8, "design": PRIVATE["name"], "private_job": PRIVATE}
    _send(worker, "preview", session, design=PRIVATE["name"], density=8, status=422)
    _send(worker, "preview", session, status=422, **(params | {"design": "Another label"}))
    _send(worker, "preview", session, status=422, **(params | {"density": 12}))
    result = _send(worker, "preview", session, **params)
    assert "activation" not in result["preview"]
    key = result["preview"]["preview_id"]
    changed = params | {"private_job": PRIVATE | {"activation": "b" * 64}}
    _send(worker, "capture", session, preview_id=key, status=409, **changed)
    captured = _send(worker, "capture", session, preview_id=key, **params)
    assert captured["captured"] == PRIVATE["label"]
    assert "activation" not in captured["captures"][0]


def test_snapshot_comparison_restore_and_scope_are_session_local(worker):
    session = _start(worker, 2)
    _activate(worker, session)
    first = _send(worker, "backup", session)["backup"]["configuration_euid"]
    assert re.fullmatch("sim-[0-9a-f]{16}", first)
    changed = PROFILE | {"tracking": "MARK", "sensor": "REFLECTIVE"}
    _send(worker, "change", session, profiles=[changed])
    second = _send(worker, "backup", session)["backup"]["configuration_euid"]
    rows = _send(worker, "configurations", session)["snapshots"]
    assert [item["configuration_euid"] for item in rows] == [second, first]
    comparison = _send(worker, "compare", session, snapshot=first)["comparison"]
    assert comparison["fields"]["tracking"]["saved"] == "GAP/NOTCH"
    assert comparison["fields"]["tracking"]["current"] == "MARK"
    _send(worker, "restore", session, snapshot=first, device=1, status=409)
    other = _start(worker)
    _activate(worker, other)
    _send(worker, "compare", other, snapshot=first, status=409)
    restored = _send(worker, "restore", session, snapshot=first)
    assert restored["devices"][0]["profile"]["tracking"] == "GAP/NOTCH"
    _send(worker, "change", session, profiles=[PROFILE | {"density": 12}])
    _send(worker, "compare", session, snapshot=first, status=409)
