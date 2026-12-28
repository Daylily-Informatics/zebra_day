"""The authorized web service is the sole gateway to its private worker."""

from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from zebra_day.fleet_access import Access
from zebra_day.simulation import Control
from zebra_day.web.routers import workspace


@pytest.fixture
def gateway(monkeypatch):
    rights = {"simulate"}
    lab = SimpleNamespace(grants={"staff|operator": rights}, role_grants={})
    fleet = SimpleNamespace(labs={"lab": lab}, simulator_socket="/run/private/simulator.sock")
    actor = SimpleNamespace(actor_kind="human", actor_issuer="staff", actor_subject="operator")
    # Deliberately provide no database identity or access to the physical fleet.
    service = SimpleNamespace(settings=SimpleNamespace(fleet=fleet))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(zebra_day=service)))
    monkeypatch.setattr(workspace, "policy", lambda selected: Access(selected.settings, actor))
    transport = Mock()
    client = MagicMock()
    post = client.return_value.__enter__.return_value.post
    post.return_value = httpx.Response(200, json={"sessions": []})
    monkeypatch.setattr(
        workspace,
        "httpx",
        SimpleNamespace(
            HTTPTransport=transport, Client=client, TransportError=httpx.TransportError
        ),
    )
    lookup = Mock()
    monkeypatch.setattr(workspace.labels, "resolve", lookup)

    def invoke(**command):
        return workspace.control(request, "lab", Control.model_validate(command))

    return SimpleNamespace(
        invoke=invoke,
        rights=rights,
        fleet=fleet,
        lookup=lookup,
        post=post,
        client=client,
        transport=transport,
    )


def test_web_uses_configured_private_socket_and_authenticated_scope(gateway):
    assert gateway.invoke(action="list") == {"sessions": []}
    gateway.transport.assert_called_once_with(uds=gateway.fleet.simulator_socket)
    assert gateway.client.call_args.kwargs["transport"] is gateway.transport.return_value
    assert gateway.post.call_args.args == ("http://simulation/control",)
    data = gateway.post.call_args.kwargs["json"]
    assert set(data) == {"actor", "lab", "admin", "command"}
    assert data["actor"] == {"issuer": "staff", "subject": "operator"}
    assert data["lab"] == "lab" and data["admin"] is False
    gateway.rights.add("manage")
    gateway.invoke(action="list")
    assert gateway.post.call_args.kwargs["json"]["admin"] is True
    gateway.rights.remove("simulate")
    with pytest.raises(PermissionError, match="simulate"):
        gateway.invoke(action="list")
    assert gateway.post.call_count == 2


@pytest.mark.parametrize("key", ["actor", "lab", "admin", "database", "private_job", "address"])
def test_browser_cannot_supply_worker_authority_or_destination(gateway, key):
    with pytest.raises(ValidationError):
        gateway.invoke(action="start", **{key: "untrusted"})
    gateway.transport.assert_not_called()


def test_private_label_requires_web_grants_and_opaque_activation_pin(gateway):
    preview = {"action": "preview", "design": "Artwork", "density": 8, "session": "session"}
    for permission in ("print", "view"):
        with pytest.raises(PermissionError, match=permission):
            gateway.invoke(**preview)
        gateway.rights.add(permission)
    gateway.lookup.assert_not_called()
    gateway.post.assert_not_called()
    gateway.lookup.return_value = (
        "^XA^FDExample^FS^XZ",
        {"number": 7, "width": 40, "height": 20, "density": 8, "activation": "original-pin"},
    )
    gateway.invoke(**preview)
    job = gateway.post.call_args.kwargs["json"]["private_job"]
    assert job == {
        "name": "Artwork",
        "label": "^XA^FDExample^FS^XZ",
        "revision": 7,
        "width": 40,
        "height": 20,
        "density": 8,
        "activation": sha256(b"original-pin").hexdigest(),
    }


def test_no_live_fleet_route_when_simulation_is_unavailable(gateway):
    gateway.post.side_effect = httpx.ConnectError("private worker unavailable")
    with pytest.raises(HTTPException) as unavailable:
        gateway.invoke(action="list")
    assert unavailable.value.status_code == 503
    gateway.fleet.simulator_socket = None
    with pytest.raises(HTTPException) as missing:
        gateway.invoke(action="list")
    assert missing.value.status_code == 503
    gateway.post.assert_called_once()
