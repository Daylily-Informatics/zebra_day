"""Versioned JSON API router for zebra_day."""

from __future__ import annotations

import os
from hashlib import sha256
from typing import Any, Literal, cast
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from daylily_tapdb.revisions import RevisionConflict
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from zebra_day import hardware
from zebra_day import paths as xdg
from zebra_day.client import PrinterRecord
from zebra_day.fleet_access import policy
from zebra_day.private_labels import SquareLabel, download, raster_zpl, square_image

router = APIRouter()
THEME_NAMES = {"original", "light", "dark", "ssf", "viridis", "viridis-dark"}


def _broker_preferences_contract(email: str) -> tuple[str, dict[str, str]]:
    raw_url = str(os.environ.get("LSMC_AUTH_BROKER_USER_PREFERENCES_URL") or "").strip()
    token = str(os.environ.get("LSMC_AUTH_BROKER_SERVICE_TOKEN") or "").strip()
    service_id = str(os.environ.get("LSMC_AUTH_BROKER_SERVICE_ID") or "zebra-day").strip()
    if not raw_url:
        raise HTTPException(status_code=503, detail="Broker user preferences URL is not configured")
    if not token:
        raise HTTPException(status_code=503, detail="Broker service token is not configured")
    if "{email}" not in raw_url:
        raise HTTPException(
            status_code=503,
            detail="Broker user preferences URL must include {email}",
        )
    return raw_url.replace("{email}", quote(email, safe="")), {
        "Authorization": f"Bearer {token}",
        "X-LSMC-Service-ID": service_id,
    }


def _authenticated_email(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict):
        raise HTTPException(status_code=401, detail="Authentication required")
    email = str(user.get("email") or "").strip()
    if not email:
        raise HTTPException(status_code=400, detail="Authenticated user email is required")
    return email


class PrinterInfo(BaseModel):
    printer_euid: str
    lab: str
    ip_address: str
    printer_name: str = ""
    lab_location: str = ""
    manufacturer: str = "zebra"
    model: str = ""
    serial: str = ""
    label_profiles: list[str] = Field(default_factory=list)
    default_label_profile: str = ""
    print_method: str = "socket"
    notes: str = ""
    lsmc_euid: str = ""
    state: str = "Unknown"
    status: str = "active"
    discovery_source: str = ""
    record_revision: int | None = None


class LabInfo(BaseModel):
    lab: str
    display_name: str = ""
    description: str = ""
    record_revision: int | None = None


class LabCreateRequest(BaseModel):
    lab: str
    display_name: str = ""
    description: str = ""
    expected_revision: int | None = Field(None, ge=0)


@router.get("/me/preferences")
async def current_user_preferences(request: Request) -> dict[str, Any]:
    url, headers = _broker_preferences_contract(_authenticated_email(request))
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(url, headers=headers)
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text)
    return cast(dict[str, Any], response.json())


@router.put("/me/preferences")
async def update_current_user_preferences(request: Request) -> dict[str, Any]:
    payload = await request.json()
    theme = str(payload.get("theme") or "").strip()
    if theme and theme not in THEME_NAMES:
        raise HTTPException(status_code=400, detail="Unknown theme")
    service_themes = payload.get("service_themes")
    if service_themes is not None:
        if not isinstance(service_themes, dict):
            raise HTTPException(status_code=400, detail="service_themes must be an object")
        for service_theme in service_themes.values():
            if service_theme is not None and str(service_theme).strip() not in THEME_NAMES:
                raise HTTPException(status_code=400, detail="Unknown theme")
    forward_payload = {}
    if "theme" in payload:
        forward_payload["theme"] = theme or None
    if service_themes is not None:
        forward_payload["service_themes"] = service_themes
    url, headers = _broker_preferences_contract(_authenticated_email(request))
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.put(url, headers=headers, json=forward_payload)
        if response.status_code < 400:
            response = await client.get(url, headers=headers)
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text)
    return cast(dict[str, Any], response.json())


class TemplateInfo(BaseModel):
    template_name: str
    zpl_content: str
    source: str = "user"
    euid: str = ""
    record_revision: int | None = None


class LabelProfileInfo(BaseModel):
    profile_name: str
    template_name: str = ""
    managed_by: str = ""
    euid: str = ""
    record_revision: int | None = None


class PrintRequest(BaseModel):
    request_id: UUID | None = None
    lab: str
    printer_euid: str
    label_zpl_style: str | None = None
    zpl_content: str | None = None
    uid_barcode: str = ""
    alt_a: str = ""
    alt_b: str = ""
    alt_c: str = ""
    alt_d: str = ""
    alt_e: str = ""
    alt_f: str = ""
    preview: dict | None = None
    values: dict[str, str] = Field(default_factory=dict)
    copies: int = Field(1, ge=1, le=100)

    def inputs(self):
        reserved = {
            "lab",
            "request_id",
            "printer_euid",
            "label_zpl_style",
            "zpl_content",
            "copies",
            "private_label_key",
            "media_observed",
            "template",
            "client_ip",
            "preview",
            "self",
        }
        if reserved.intersection(self.values):
            raise ValueError("Reserved print field")
        return {
            **{
                k: getattr(self, k)
                for k in ("uid_barcode", "alt_a", "alt_b", "alt_c", "alt_d", "alt_e", "alt_f")
            },
            **self.values,
        }


class PrintResponse(BaseModel):
    success: bool
    message: str
    zpl_content: str = ""
    job_id: str
    job_euid: str
    barcode_euid: str
    status: str


class ResolvePrintResponse(BaseModel):
    version: dict | None = None
    lab: str
    printer_euid: str
    printer_ip: str
    printer: PrinterInfo
    template_name: str = ""
    label_style: str = ""
    zpl_content: str
    copies: int


class RenderRequest(BaseModel):
    template: str | None = None
    zpl_content: str | None = None
    uid_barcode: str = ""
    alt_a: str = ""
    alt_b: str = ""
    alt_c: str = ""
    alt_d: str = ""
    alt_e: str = ""
    alt_f: str = ""


class RenderResponse(BaseModel):
    success: bool
    message: str
    zpl_content: str
    png_url: str


class DiscoverRequest(BaseModel):
    ip_stub: str
    scan_http_port: int | None = None
    scan_wait: float | None = Field(None, gt=0, le=30)


class TemplateSaveRequest(BaseModel):
    filename: str
    zpl_content: str
    expected_revision: int | None = Field(None, ge=0)


def _client(request: Request):
    return request.app.state.zebra_day


def _printer_info(record: PrinterRecord) -> PrinterInfo:
    payload = dict(record.to_payload())
    payload["printer_euid"] = payload.pop("euid", "")
    payload.pop("printer_id", None)
    return PrinterInfo(**payload)


@router.get("/labs", response_model=list[str])
def list_labs(request: Request) -> list[str]:
    return list(_client(request).list_labs())


@router.post("/labs", response_model=LabInfo, status_code=201)
def create_lab(request: Request, payload: LabCreateRequest) -> LabInfo:
    lab = payload.lab.strip()
    if not lab:
        raise HTTPException(status_code=400, detail="lab is required")
    try:
        stored = _client(request).create_lab(
            lab,
            display_name=payload.display_name,
            description=payload.description,
            expected_revision=payload.expected_revision,
        )
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return LabInfo(
        lab=lab,
        display_name=str(stored.get("display_name") or lab.replace("-", " ").title()),
        description=str(stored.get("description") or ""),
        record_revision=stored.get("record_revision"),
    )


@router.get("/labs/{lab}/printers", response_model=list[PrinterInfo])
def list_printers(
    request: Request, lab: str, serial: str | None = None, model: str | None = None
) -> list[PrinterInfo]:
    if lab not in _client(request).list_labs():
        raise HTTPException(
            status_code=404,
            detail=f"Lab '{lab}' not found. Create the lab before managing printers.",
        )
    return [
        _printer_info(item)
        for item in _client(request).list_printers(lab)
        if (not serial or item.serial.casefold() == serial.strip().casefold())
        and (not model or model.strip().casefold() in item.model.casefold())
    ]


@router.get("/labs/{lab}/printers/{printer_euid}", response_model=PrinterInfo)
def get_printer(request: Request, lab: str, printer_euid: str) -> PrinterInfo:
    printer = _client(request).get_printer(printer_euid, lab=lab)
    if printer is None:
        raise HTTPException(status_code=404, detail=f"Printer not found: {lab}/{printer_euid}")
    return _printer_info(printer)


@router.patch("/labs/{lab}/printers/{printer_euid}", response_model=PrinterInfo)
def patch_printer(
    request: Request,
    lab: str,
    printer_euid: str,
    payload: dict[str, Any],
) -> PrinterInfo:
    if "euid" in payload or "printer_euid" in payload:
        raise HTTPException(
            status_code=400,
            detail="printer_euid belongs in the URL path; do not send euid fields in the body",
        )
    expected_revision = payload.pop("expected_revision", None)
    if (
        isinstance(expected_revision, bool)
        or not isinstance(expected_revision, int)
        or expected_revision < 0
    ):
        raise HTTPException(
            status_code=409,
            detail="printer metadata PATCH requires an observed expected_revision",
        )
    try:
        updated = _client(request).update_printer_metadata(
            lab, printer_euid, expected_revision=expected_revision, **payload
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _printer_info(updated)


@router.post("/labs/{lab}/discover", response_model=list[PrinterInfo])
def discover_lab_printers(
    request: Request,
    lab: str,
    payload: DiscoverRequest,
) -> list[PrinterInfo]:
    try:
        rows = _client(request).discover_printers(
            ip_stub=payload.ip_stub,
            lab=lab,
            scan_http_port=payload.scan_http_port,
            scan_wait=payload.scan_wait,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return [_printer_info(item) for item in rows]


@router.post("/labs/{lab}/printers/{printer_euid}/sync", response_model=PrinterInfo)
def sync_printer(request: Request, lab: str, printer_euid: str) -> PrinterInfo:
    updated = _device_result(_management(request).sync_printer_metadata, printer_euid, lab)
    return _printer_info(updated)


def _management(request: Request):
    from zebra_day.rbac import OPERATOR_ALLOWED_ROLES, has_any_role

    user = getattr(request.state, "user", {}) or {}
    if user.get("auth_mode") != "service_token" and not has_any_role(
        [str(role).upper() for role in user.get("roles", [])], OPERATOR_ALLOWED_ROLES
    ):
        raise HTTPException(403, "Printer management requires an operator")
    return _client(request)


def _device_result(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (hardware.ChassisConflict, RevisionConflict) as exc:
        raise HTTPException(409, str(exc)) from exc
    except hardware.PrinterUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class DeviceMetadataEdit(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": False}

    request_id: UUID
    expected: dict[Literal["location", "aquarium_id", "zebra_euid"], str]
    location: str | None = None
    aquarium_id: str | None = None
    assign_euid: bool = Field(False, strict=True)


@router.post("/labs/{lab}/printers/{printer_euid}/device-metadata/read")
def read_device_metadata(request: Request, lab: str, printer_euid: str):
    return _device_result(_management(request).read_device_metadata, lab, printer_euid)


@router.post("/labs/{lab}/printers/{printer_euid}/device-metadata")
def write_device_metadata(request: Request, lab: str, printer_euid: str, body: DeviceMetadataEdit):
    return _device_result(
        _management(request).set_device_metadata,
        lab,
        printer_euid,
        body.request_id,
        body.expected,
        body.location,
        body.aquarium_id,
        body.assign_euid,
    )


@router.post("/labs/{lab}/printers/{printer_euid}/media")
def observe_media(request: Request, lab: str, printer_euid: str):
    from zebra_day.monitoring import latest, refresh

    service = _management(request)
    device = _device_result(service._registered_device, lab, printer_euid)
    result = refresh(service, device)
    return {**latest(service, device), "update": result, "printer_euid": printer_euid, "lab": lab}


@router.get("/labs/{lab}/printers/{printer_euid}/configurations")
def saved_configurations(request: Request, lab: str, printer_euid: str):
    policy(_client(request)).require(lab, "manage")
    return _device_result(_management(request).repository.configurations, lab, printer_euid)


@router.post("/labs/{lab}/printers/{printer_euid}/configurations", status_code=201)
def capture_configuration(request: Request, lab: str, printer_euid: str):
    return _device_result(_management(request).observe_printer, lab, printer_euid, capture=True)


@router.post("/labs/{lab}/printers/{printer_euid}/configurations/{snapshot}/compare")
def compare_configuration(request: Request, lab: str, printer_euid: str, snapshot: str):
    return _device_result(_management(request).compare_configuration, lab, printer_euid, snapshot)


class PrinterOperation(BaseModel):
    request_id: UUID
    action: Literal["restore", "calibrate"]
    configuration_euid: str | None = None


@router.post("/labs/{lab}/printers/{printer_euid}/operations")
def printer_operation(request: Request, lab: str, printer_euid: str, body: PrinterOperation):
    return _device_result(
        _management(request).operate_printer,
        lab,
        printer_euid,
        body.action,
        body.request_id,
        body.configuration_euid,
    )


@router.get("/templates", response_model=list[str])
def list_templates(request: Request) -> list[str]:
    return list(_client(request).list_templates())


@router.get("/templates/{template_name}", response_model=TemplateInfo)
def get_template(request: Request, template_name: str) -> TemplateInfo:
    template = _client(request).get_template(template_name)
    if template is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {template_name}")
    return TemplateInfo(**template)


@router.post("/templates", response_model=TemplateInfo)
def save_template(request: Request, payload: TemplateSaveRequest) -> TemplateInfo:
    raw_name = payload.filename.strip()
    if not raw_name:
        raise HTTPException(status_code=400, detail="filename is required")
    if "/" in raw_name or "\\" in raw_name:
        raise HTTPException(status_code=400, detail="filename must be a simple filename")
    stem = raw_name[:-4] if raw_name.endswith(".zpl") else raw_name
    _client(request).save_template(
        stem, payload.zpl_content, source="user", expected_revision=payload.expected_revision
    )
    template = _client(request).get_template(stem)
    assert template is not None
    return TemplateInfo(**template)


@router.delete("/templates/{template_name}")
def delete_template(
    request: Request, template_name: str, expected_revision: int | None = Query(None, ge=0)
) -> dict[str, Any]:
    try:
        _client(request).delete_template(template_name, expected_revision=expected_revision)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"success": True, "message": "Template deleted"}


@router.get("/label-profiles", response_model=list[LabelProfileInfo])
def list_label_profiles(request: Request) -> list[LabelProfileInfo]:
    return [LabelProfileInfo(**item) for item in _client(request).list_label_profiles()]


@router.get("/label-profiles/{profile_name}", response_model=LabelProfileInfo)
def get_label_profile(request: Request, profile_name: str) -> LabelProfileInfo:
    payload = _client(request).get_label_profile(profile_name)
    if payload is None:
        raise HTTPException(status_code=404, detail=f"Label profile not found: {profile_name}")
    return LabelProfileInfo(**payload)


@router.post("/render", response_model=RenderResponse)
def render_label(request: Request, render_req: RenderRequest) -> RenderResponse:
    if not render_req.template and not render_req.zpl_content:
        raise HTTPException(
            status_code=400, detail="Either 'template' or 'zpl_content' must be provided"
        )
    zpl_string, png_url = _client(request).render_label(
        template=render_req.template,
        zpl_content=render_req.zpl_content,
        uid_barcode=render_req.uid_barcode,
        alt_a=render_req.alt_a,
        alt_b=render_req.alt_b,
        alt_c=render_req.alt_c,
        alt_d=render_req.alt_d,
        alt_e=render_req.alt_e,
        alt_f=render_req.alt_f,
    )
    return RenderResponse(
        success=True,
        message="PNG rendered successfully",
        zpl_content=zpl_string,
        png_url=png_url,
    )


@router.post("/render/png")
def render_label_png(request: Request, render_req: RenderRequest):
    _zpl_string, png_url = _client(request).render_label(
        template=render_req.template,
        zpl_content=render_req.zpl_content,
        uid_barcode=render_req.uid_barcode,
        alt_a=render_req.alt_a,
        alt_b=render_req.alt_b,
        alt_c=render_req.alt_c,
        alt_d=render_req.alt_d,
        alt_e=render_req.alt_e,
        alt_f=render_req.alt_f,
    )
    filename = png_url.rsplit("/", 1)[-1]
    path = xdg.get_generated_files_dir() / filename
    return FileResponse(path=str(path), media_type="image/png", filename=filename)


class PrivatePrintRequest(BaseModel):
    request_id: UUID
    lab: str = Field(min_length=1, max_length=200)
    printer_euid: str = Field(min_length=1, max_length=100)
    dpi: Literal[203, 300, 600] | None = None
    label: SquareLabel


@router.post("/private-labels/render/{fmt}")
def private_label_render(fmt: Literal["png", "pdf"], label: SquareLabel):
    try:
        image = square_image(label, 203)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return Response(
        download(image, fmt, 203),
        media_type={"png": "image/png", "pdf": "application/pdf"}[fmt],
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


def _private_print_request(request: Request, body: PrivatePrintRequest) -> PrintRequest:
    client = _client(request)
    policy(client).require(body.lab, "raw")
    policy(client).require(body.lab, "print")
    request.state.private_label_key = sha256(body.model_dump_json().encode()).hexdigest()
    retained = client.repository.get_print_job(str(body.request_id))
    if retained and retained["intent"].get("private_label_key") is not None:
        if retained["intent"]["private_label_key"] != request.state.private_label_key:
            raise HTTPException(409, "Print request ID belongs to a different private label")
        return PrintRequest(
            request_id=body.request_id,
            lab=body.lab,
            printer_euid=body.printer_euid,
            zpl_content=retained["intent"]["zpl_content"],
        )
    printer = client.get_printer(body.printer_euid, lab=body.lab)
    if printer is None or printer.status != "active" or printer.print_method != "socket":
        raise HTTPException(409, "This physical printer is unavailable.")
    native, tracking = None, None
    if retained is None and printer.serial:
        try:
            current = client.observe_printer(body.lab, body.printer_euid, for_print=True)
        except hardware.ChassisConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except hardware.PrinterUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        native, tracking = current["identity"].get("dpi"), current["media"].get("tracking")
        request.state.media_observed = True
    if retained:
        # Older receipts contain the original nominal-DPI raster without a private request key.
        request.state.private_label_key = None
    if native and body.dpi and abs(native - body.dpi) > 0.03 * body.dpi:
        raise HTTPException(422, "Requested resolution differs from the recorded printhead")
    if not native and not body.dpi:
        raise HTTPException(422, "Read the printer media once or supply its nominal dpi")
    try:
        image = square_image(body.label, native or body.dpi)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return PrintRequest(
        request_id=body.request_id,
        lab=body.lab,
        printer_euid=body.printer_euid,
        zpl_content=raster_zpl(image, tracking=tracking),
    )


@router.post("/private-labels/print", response_model=PrintResponse)
async def private_label_print(request: Request, body: PrivatePrintRequest):
    print_request = await run_in_threadpool(_private_print_request, request, body)
    result = await print_label(request, print_request)
    return result.model_copy(update={"zpl_content": ""})


@router.post("/print/resolve", response_model=ResolvePrintResponse)
def resolve_print(request: Request, print_req: PrintRequest) -> ResolvePrintResponse:
    try:
        resolved = _client(request).resolve_print_request(
            lab=print_req.lab,
            printer_euid=print_req.printer_euid,
            label_zpl_style=print_req.label_zpl_style,
            zpl_content=print_req.zpl_content,
            **print_req.inputs(),
            copies=print_req.copies,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ResolvePrintResponse(
        version=resolved.get("version"),
        lab=str(resolved["lab"]),
        printer_euid=str(resolved["printer_euid"]),
        printer_ip=str(resolved["printer_ip"]),
        printer=PrinterInfo(**dict(resolved["printer"])),
        template_name=str(resolved.get("template_name") or ""),
        label_style=str(resolved.get("label_style") or ""),
        zpl_content=str(resolved["zpl_content"]),
        copies=int(resolved["copies"]),
    )


def print_response(job, *, include_content=True) -> PrintResponse:
    submitted = job["status"] == "submitted"
    return PrintResponse(
        success=submitted,
        message=(
            "Print request sent successfully"
            if submitted
            else "Label was not sent. Printer identity, media or observation storage could not be confirmed."
            if job["status"] == "not_sent"
            else "Dispatch outcome requires reconciliation"
        ),
        zpl_content=job.get("rendered_zpl", "") if include_content else "",
        job_id=job["job_id"],
        job_euid=job["job_euid"],
        status=job["status"],
        barcode_euid=job.get("intent", {}).get("fields", {}).get("uid_barcode", ""),
    )


@router.get("/print/jobs/{request_id}", response_model=PrintResponse)
def print_job(request: Request, request_id: UUID) -> PrintResponse:
    job = _client(request).repository.get_print_job(str(request_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Print request not found")
    policy(_client(request)).require(job["lab"], "view")
    return print_response(job, include_content=False)


@router.post("/print", response_model=PrintResponse)
async def print_label(request: Request, print_req: PrintRequest) -> PrintResponse:
    rate_limiter = request.app.state.print_rate_limiter
    client_ip = request.client.host if request.client else "unknown"
    allowed, reason = await rate_limiter.acquire(client_ip)
    if not allowed:
        raise HTTPException(status_code=429, detail=reason)
    try:
        result = await run_in_threadpool(
            _client(request).tracked_print_job,
            str(print_req.request_id or uuid4()),
            lab=print_req.lab,
            printer_euid=print_req.printer_euid,
            label_zpl_style=print_req.label_zpl_style,
            zpl_content=print_req.zpl_content,
            **print_req.inputs(),
            copies=print_req.copies,
            client_ip=client_ip,
            private_label_key=getattr(request.state, "private_label_key", None),
            media_observed=getattr(request.state, "media_observed", False),
            preview=print_req.preview,
        )
        return print_response(result)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        rate_limiter.release()


@router.get("/config")
def get_runtime_config(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    summary = dict(_client(request).runtime_summary())
    summary.update(
        {
            "version": getattr(request.app.state, "version", ""),
            "auth_mode": settings.auth_mode,
            "is_production": settings.deployment_is_production,
            "ui_show_environment_chrome": bool(settings.ui_show_environment_chrome),
            "internal_api_key_configured": bool(settings.internal_api_key),
            "config_path": str(settings.config_path),
        }
    )
    return summary
