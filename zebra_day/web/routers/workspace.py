"""Lab-scoped fleet, label library, jobs and simulator controls."""

from __future__ import annotations

import base64
import hashlib
import re
import tempfile
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from zebra_day import label_library as labels
from zebra_day import library_migration, monitoring
from zebra_day.discovery import activate, scan_lab
from zebra_day.fleet_access import SiteRate, policy
from zebra_day.fleet_store import store
from zebra_day.simulation import Control, Selection
from zebra_day.zpl_renderer import render_zpl_to_png

router = APIRouter(prefix="/fleet")


def client(request):
    return request.app.state.zebra_day


def require_printer(service, lab, uid):
    p = service.get_printer(uid, lab=lab)
    if p is None:
        raise HTTPException(404, "Printer unavailable")
    return p


@router.get("/scope")
def scopes(request: Request):
    service = client(request)
    access = policy(service)
    if not access.fleet:
        raise HTTPException(503, "Fleet configuration is missing. Configure labs and grants.")
    registered = set(service.repository.list_labs())
    return [
        {
            "code": key,
            "organization": row.organization,
            "site": row.site,
            "rights": sorted(access.permissions(key)),
            "library": row.library,
            "groups": [{"name": name, "targets": len(ips)} for name, ips in row.networks().items()]
            if access.allows(key, "manage")
            else [],
            "targets": len(row.discovery),
            "registered": key in registered,
            "simulator": bool(access.fleet.simulator_socket and access.allows(key, "simulate")),
        }
        for key, row in access.fleet.labs.items()
        if access.allows(key, "view")
    ]


@router.post("/{lab}/bind")
def bind(request: Request, lab: str):
    service = client(request)
    scope = policy(service).require(lab, "manage")
    if lab not in service.repository.list_labs():
        service.create_lab(lab)
    with store(service, True) as db:
        db.bind_scope(lab, scope)
    return {"lab": lab}


@router.get("/{lab}")
def fleet(request: Request, lab: str):
    service = client(request)
    access = policy(service)
    scope = access.require(lab, "view")
    printers = service.list_printers(lab)
    with store(service) as db:
        rows = [monitoring.fleet_row(db, p, access, lab) for p in printers]
        return {"printers": rows, "rate": monitoring.rates(db, access, scope.site)}


class DiscoverySelection(BaseModel):
    model_config = {"extra": "forbid"}
    groups: list[str] | None = None


@router.post("/{lab}/discovery")
def discovery(request: Request, lab: str, body: DiscoverySelection | None = None):
    return scan_lab(client(request), lab, body.groups if body else None)


@router.post("/{lab}/activate")
def register(request: Request, lab: str, body: list[Selection]):
    service = client(request)
    policy(service).require(lab, "manage")
    return activate(service, lab, [item.model_dump() for item in body])


class Share(BaseModel):
    recipient: str
    enabled: bool


@router.post("/{lab}/printers/{uid}/share")
def share_printer(request: Request, lab: str, uid: str, body: Share):
    service = client(request)
    access = policy(service)
    access.require(lab, "manage")
    printer = require_printer(service, lab, uid)
    if (
        lab == body.recipient
        or body.recipient not in access.organization(lab)
        or printer.lab != lab
        or (body.enabled and printer.status != "active")
    ):
        raise HTTPException(
            409, "Share an active printer from its home lab within this organization"
        )
    with store(service, True) as db:
        row = service.repository._chassis_row(db.db, lab, uid, lock=True)
        db.share(row, body.recipient, body.enabled)
    return body


class Transfer(BaseModel):
    destination: str
    expected_revision: int = Field(ge=0)


@router.post("/{lab}/printers/{uid}/transfer")
def transfer(request: Request, lab: str, uid: str, body: Transfer):
    from zebra_day.fleet_store import transfer_home

    return transfer_home(client(request), lab, uid, body.destination, body.expected_revision)


class Monitor(BaseModel):
    seconds: int | None = Field(gt=0)


@router.put("/{lab}/printers/{uid}/monitor")
def monitor(request: Request, lab: str, uid: str, body: Monitor):
    service = client(request)
    monitoring.configure(service, lab, require_printer(service, lab, uid), body.seconds)
    return body


@router.put("/{lab}/rate")
def rate(request: Request, lab: str, body: SiteRate):
    monitoring.configure_site(client(request), lab, body)
    return body


@router.post("/{lab}/printers/{uid}/refresh")
def refresh(request: Request, lab: str, uid: str):
    service = client(request)
    printer = require_printer(service, lab, uid)
    if not monitoring.can_refresh(printer):
        raise HTTPException(409, "Choose an active serial-identified network printer")
    return monitoring.refresh(service, printer)


@router.post("/{lab}/simulation")
def control(request: Request, lab: str, body: Control):
    service = client(request)
    access = policy(service)
    access.require(lab, "simulate")
    path = access.fleet.simulator_socket
    if not path:
        raise HTTPException(503, "No isolated simulation worker configured")
    # Only web policy determines the caller, lab and management permission.
    payload = {
        "actor": {"issuer": access.actor.actor_issuer, "subject": access.actor.actor_subject},
        "lab": lab,
        "admin": access.allows(lab, "manage"),
        "command": body.model_dump(exclude={"values"}),
    }
    if body.design:
        if body.action not in {"preview", "capture"} or not body.density:
            raise ValueError("Select a private design and virtual head for preview or capture")
        access.require(lab, "print")
        access.require(lab, "view")
        source, version = labels.resolve(service, lab, body.design, body.density, body.values)
        # Only the selected label and synthetic inputs cross the private socket.
        # The worker has neither credentials nor routes to the live registry.
        payload["private_job"] = {
            "name": body.design,
            "label": source,
            "revision": version["number"],
            "width": version["width"],
            "height": version["height"],
            "density": version["density"],
            # Invalidate an old preview on reactivation without sending a registry ID.
            "activation": hashlib.sha256(version["activation"].encode("utf-8")).hexdigest(),
        }
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=path), timeout=None) as rpc:
            response = rpc.post("http://simulation/control", json=payload)
    except httpx.TransportError as error:
        raise HTTPException(
            503, "Isolated simulator unavailable. No live connection attempted."
        ) from error
    if response.status_code >= 500:
        raise HTTPException(503, "Simulator could not complete the operation. Reopen the session.")
    result = response.json()
    if not response.is_success:
        raise HTTPException(response.status_code, result["detail"])
    return result


@router.get("/{lab}/labels")
def library(request: Request, lab: str):
    service = client(request)
    access = policy(service)
    scope = access.require(lab, "view")
    return {
        "designs": labels.library(service, lab),
        "public": labels.catalogue(),
        "review": labels.packaged_styles() if access.allows(lab, "design") else [],
        "existing": service.list_templates() if scope.library == "existing" else [],
    }


class Save(BaseModel):
    art: labels.Artwork
    previous: str | None = None
    activate: bool = False


class Import(BaseModel):
    key: str
    revision: int = Field(gt=0)
    previous: str | None = None
    activate: bool


@router.post("/{lab}/labels")
def save(request: Request, lab: str, body: Save):
    return labels.save(
        client(request), lab, body.art, previous=body.previous, activate=body.activate
    )


@router.post("/{lab}/labels/import")
def import_design(request: Request, lab: str, body: Import):
    return labels.import_public(
        client(request), lab, body.key, body.previous, body.activate, revision=body.revision
    )


@router.post("/{lab}/labels/{uid}/activate")
def choose(request: Request, lab: str, uid: str):
    return labels.activate_version(client(request), lab, uid)


@router.post("/{lab}/labels/{uid}/share")
def share_label(request: Request, lab: str, uid: str, body: Share):
    labels.share_design(client(request), lab, uid, body.recipient, body.enabled)
    return body


@router.post("/{lab}/preview")
def preview(request: Request, lab: str, art: labels.Artwork):
    policy(client(request)).require(lab, "view")
    source = art.compile(art.density)
    rendered = (
        art.render(art.density, art.samples) if art.samples or art.mode == "visual" else source
    )
    known = {
        "XA",
        "XZ",
        "FO",
        "FS",
        "FD",
        "BY",
        "CI",
        "GB",
        "GF",
        "B3",
        "BC",
        "BQ",
        "BX",
        "A0",
        "AD",
    }
    missing = sorted(set(re.findall(r"[\^~]([A-Z0-9]{2})", source)) - known)
    warnings = ["Preview omits " + code for code in missing]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "preview.png"
        render_zpl_to_png(
            rendered,
            path,
            width=round(art.width * art.density),
            height=round(art.height * art.density),
            warnings=warnings,
        )
        image = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"source": source, "image": image, "warnings": sorted(set(warnings))}


@router.get("/{lab}/jobs")
def jobs(request: Request, lab: str):
    service = client(request)
    policy(service).require(lab, "view")
    with store(service) as db:
        result = []
        for row in db.rows("print-job"):
            job = service.repository._job_value(row)
            if job.get("lab") == lab:
                result.append(
                    {
                        key: job.get(key)
                        for key in (
                            "job_id",
                            "submitted_at",
                            "printer_euid",
                            "template",
                            "copies",
                            "status",
                            "version",
                            "submitted_by",
                        )
                    }
                )
        return sorted(result, key=lambda r: r["submitted_at"] or "", reverse=True)


@router.get("/{lab}/migration")
def migration_inventory(request: Request, lab: str):
    return library_migration.inventory(client(request), lab)


@router.post("/{lab}/migrate")
def migrate(request: Request, lab: str, body: library_migration.ImportSource):
    return library_migration.import_source(client(request), lab, body)
