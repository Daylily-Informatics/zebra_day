"""HTML UI router for the TapDB-backed zebra_day web interface."""

from __future__ import annotations

import json
import time
from contextvars import copy_context
from queue import Empty, Queue
from threading import Thread
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

from zebra_day.label_library import library
from zebra_day.rbac import ADMIN_ALLOWED_ROLES, has_any_role
from zebra_day.web.chrome import build_effective_config_rows, deployment_details

router = APIRouter()


class _ScanCancelled(RuntimeError):
    """Raised inside the scan worker when an operator cancels a stream."""


def _scan_state(request: Request) -> dict[str, dict[str, bool]]:
    state = getattr(request.app.state, "network_scans", None)
    if state is None:
        state = {}
        request.app.state.network_scans = state
    return state


def _sse(payload: dict[str, Any]) -> str:
    return "data: " + json.dumps(payload, sort_keys=True) + "\n\n"


def get_modern_context(request: Request, active_page: str = "", **kwargs) -> dict[str, Any]:
    """Build common context for modern templates."""
    user = getattr(request.state, "user", {}) or {}
    settings = request.app.state.settings
    chrome = getattr(request.app.state, "chrome_context", {})
    git_metadata = getattr(request.app.state, "git_metadata", {})
    reports = getattr(request.app.state, "staff_report_options", None)
    return {
        "request": request,
        "report_options": reports(request, active_page) if reports else None,
        "active_page": active_page,
        "api_base": "/api/v1",
        "local_ip": request.app.state.local_ip,
        "version": getattr(request.app.state, "version", "unknown"),
        "git_metadata": git_metadata,
        "cache_bust": str(int(time.time())),
        "auth_mode": settings.auth_mode,
        "auth_enabled": settings.auth_mode != "none",
        "is_authenticated": bool(user),
        "user_name": str(user.get("name") or user.get("email") or user.get("sub") or ""),
        "user_roles": list(user.get("roles") or []),
        "is_admin": has_any_role(list(user.get("roles") or []), ADMIN_ALLOWED_ROLES),
        "service_principal": bool(user.get("service_principal", False)),
        "storage_mode": "tapdb",
        "tapdb_namespace": settings.tapdb_database_name,
        "deployment_code": settings.deployment_code,
        "deployment": chrome.get("deployment", settings.deployment),
        "environment_chrome": chrome.get("region", {}),
        "show_environment_chrome": bool(chrome.get("show_environment_chrome", True)),
        **kwargs,
    }


def _templates(request: Request):
    return request.app.state.templates


def _client(request: Request):
    return request.app.state.zebra_day


def workbench(request, page, lab=""):
    context = get_modern_context(request, active_page=page, home_lab=lab)
    return _templates(request).TemplateResponse(request, "modern/workspace.html", context)


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    return workbench(request, "dashboard")


@router.get("/discovery", response_class=HTMLResponse)
def discovery(request: Request):
    return workbench(request, "discovery")


@router.get("/jobs", response_class=HTMLResponse)
def jobs(request: Request):
    return workbench(request, "jobs")


@router.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    user = getattr(request.state, "user", {}) or {}
    if not has_any_role(list(user.get("roles") or []), ADMIN_ALLOWED_ROLES):
        return RedirectResponse(url="/auth/error?reason=not_authorized", status_code=302)

    client = _client(request)
    settings = request.app.state.settings
    labs = client.list_labs()
    context = get_modern_context(
        request,
        active_page="admin",
        deployment_details=deployment_details(settings, request.app.state.git_metadata),
        labs=labs,
        printer_count=len(client.list_printers()),
        template_count=sum(len(library(client, lab)) for lab in labs),
        config_rows=build_effective_config_rows(settings),
        auth_summary={
            "mode": settings.auth_mode,
            "enabled": settings.auth_mode != "none",
            "has_internal_api_key": bool(settings.internal_api_key),
        },
        observability_links=[
            "/health",
            "/obs_services",
            "/api_health",
            "/endpoint_health",
            "/db_health",
            "/my_health",
            "/auth_health",
        ],
    )
    return _templates(request).TemplateResponse(request, "modern/admin.html", context)


@router.get("/printers", response_class=HTMLResponse)
def printers_index(request: Request):
    return workbench(request, "printers")


@router.get("/printers/{lab}", response_class=HTMLResponse)
def printers_by_lab(request: Request, lab: str):
    return workbench(request, "printers", lab)


def _recovery_card_download(request: Request, lab: str, printer_euid: str | None = None):
    from zebra_day.fleet_access import policy
    from zebra_day.origins import recovery_card_origin
    from zebra_day.recovery_cards import recovery_cards_pdf

    policy(_client(request)).require(lab, "manage")
    records = _client(request).repository.recovery_card_records(lab, printer_euid)
    if not records:
        raise HTTPException(
            404,
            "Printer is not registered in this lab"
            if printer_euid
            else "No registered printers in this lab",
        )
    try:
        origin = recovery_card_origin()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    def printer_url(printer):
        path = request.app.url_path_for(
            "printer_recovery_page",
            lab=quote(printer.lab, safe=""),
            printer_euid=quote(printer.euid, safe=""),
        )
        return origin + str(path)

    pdf = recovery_cards_pdf(records, printer_url)
    name = (
        f"{lab}-{printer_euid}-recovery-card.pdf" if printer_euid else f"{lab}-recovery-cards.pdf"
    )
    filename = quote(name, safe="")
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/printers/{lab}/recovery-cards.pdf", response_class=Response)
def lab_recovery_cards(request: Request, lab: str):
    """Download a recovery card for every registered printer in this lab."""
    return _recovery_card_download(request, lab)


@router.get("/printers/{lab}/{printer_euid}/recovery-card.pdf", response_class=Response)
def printer_recovery_card(request: Request, lab: str, printer_euid: str):
    """Download a single registered printer's recovery card."""
    return _recovery_card_download(request, lab, printer_euid)


@router.get("/printers/{lab}/{printer_euid}", response_class=HTMLResponse)
def printer_recovery_page(request: Request, lab: str, printer_euid: str):
    from zebra_day.fleet_access import policy

    policy(_client(request)).require(lab, "manage")
    printer = _client(request).get_printer(printer_euid, lab=lab)
    if printer is None or printer.lab != lab:
        raise HTTPException(404, "Printer is not registered in this lab")
    from zebra_day.monitoring import latest

    last = latest(_client(request), printer)
    manifest = {
        **(printer.device_manifest or {}),
        "hardware": last["identity"],
        "loaded_media": {**last["media"], "observed_at": last.get("observed_at")},
    }
    context = get_modern_context(
        request, active_page="printers", printer=printer, manifest=manifest
    )
    return _templates(request).TemplateResponse(request, "modern/printer_recovery.html", context)


@router.get("/templates", response_class=HTMLResponse)
def templates_page(request: Request):
    return workbench(request, "templates")


@router.get("/print", response_class=HTMLResponse)
def print_page(
    request: Request,
    lab: str | None = None,
    printer_euid: str | None = None,
    label_zpl_style: str | None = None,
):
    return workbench(request, "print", lab or "")


@router.get("/config", response_class=HTMLResponse)
def config_page(request: Request):
    settings = request.app.state.settings
    runtime = _client(request).runtime_summary()
    context = get_modern_context(
        request,
        active_page="config",
        labs=_client(request).list_labs(),
        runtime=runtime,
        config_path=str(settings.config_path),
        tapdb_config_path=str(settings.tapdb_config_path),
        config_rows=build_effective_config_rows(settings),
    )
    return _templates(request).TemplateResponse(request, "modern/config.html", context)


@router.get("/config/scan/stream")
async def config_scan_stream(
    request: Request,
    ip_stub: str,
    lab: str = "default",
    scan_wait: float | None = None,
    scan_http_port: int | None = None,
):
    """Stream printer discovery progress for the operator UI."""
    resolved_wait = request.app.state.settings.default_scan_wait_seconds
    if scan_wait is not None:
        if scan_wait <= 0 or scan_wait > 30:
            raise HTTPException(status_code=400, detail="scan_wait must be > 0 and <= 30 seconds")
        resolved_wait = scan_wait
    if scan_http_port is not None and not 1 <= scan_http_port <= 65535:
        raise HTTPException(status_code=400, detail="scan_http_port must be between 1 and 65535")

    scan_id = str(uuid4())
    scans = _scan_state(request)
    scans[scan_id] = {"cancelled": False}
    events: Queue[dict[str, Any] | None] = Queue()
    client = _client(request)

    def progress(message: dict[str, Any]) -> None:
        if scans.get(scan_id, {}).get("cancelled"):
            raise _ScanCancelled()
        events.put(dict(message))

    def worker() -> None:
        try:
            client.discover_printers(
                ip_stub=ip_stub,
                lab=lab,
                scan_http_port=scan_http_port,
                scan_wait=resolved_wait,
                progress_callback=progress,
            )
        except _ScanCancelled:
            events.put({"kind": "done", "checked": 0, "total": 254, "cancelled": True})
        except KeyError as exc:
            events.put({"kind": "error", "message": str(exc).strip("'")})
        except ValueError as exc:
            events.put({"kind": "error", "message": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive event boundary
            events.put({"kind": "error", "message": f"Printer scan failed: {exc}"})
        finally:
            scans.pop(scan_id, None)
            events.put(None)

    actor_context = copy_context()

    def stream():
        yield _sse({"kind": "init", "scan_id": scan_id, "total": 254})
        thread = Thread(
            target=actor_context.run, args=(worker,), name=f"zebra-day-scan-{scan_id}", daemon=True
        )
        thread.start()
        while True:
            try:
                event = events.get(timeout=15)
            except Empty:
                yield ": keepalive\n\n"
                continue
            if event is None:
                break
            yield _sse(event)

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.post("/config/scan/cancel")
async def config_scan_cancel(request: Request, scan_id: str) -> dict[str, str]:
    scans = _scan_state(request)
    state = scans.get(scan_id)
    if state is not None:
        state["cancelled"] = True
    return {"status": "cancelling", "scan_id": scan_id}
