"""Optional hosted support integration. Only the interactive web app enables it."""

from __future__ import annotations

import hmac
from pathlib import Path

from dayhoff_asterism.day import register
from fastapi import Depends, FastAPI, HTTPException, Request

from zebra_day.origins import login_origin
from zebra_day.web.report_store import SERVICE, FleetReports

ENDPOINT = "/api/v1/support/reports"
REPOSITORY = "https://github.com/Daylily-Informatics/zebra_day"
PAGES = {
    "dashboard": "/",
    "printers": "/printers",
    "discovery": "/discovery",
    "templates": "/templates",
    "print": "/print",
    "jobs": "/jobs",
    "admin": "/admin",
    "config": "/config",
    "tapdb": "/tapdb/",
}
NAVIGATION = {
    "Overview": "overview",
    "Fleet": "fleet",
    "Discovery": "discovery",
    "Labels": "labels",
    "Print": "print",
    "Jobs": "jobs",
}
SCOPE = {"Organization": "organization", "Site": "site", "Lab": "lab"}


def _browser_staff(request: Request) -> bool:
    user = getattr(request.state, "user", None)
    return bool(
        user
        and user.get("auth_mode") == "external_broker"
        and user.get("sub")
        and user.get("roles")
        and user.get("email", "").casefold().endswith("@lsmc.com")
    )


def _staff(request: Request) -> str:
    if _browser_staff(request) or getattr(request.state, "report_workforce", False):
        return request.state.user["sub"]
    raise HTTPException(403, "A signed-in staff account is required for reports")


def install(app: FastAPI, credentials: Path) -> None:
    settings = app.state.settings
    if settings.auth_mode != "external_broker":
        raise ValueError("The hosted reporter requires the external broker")
    origin = login_origin()

    def csrf(request: Request) -> str:
        cookie = request.cookies[app.state.browser_auth.browser.cookie]
        return hmac.digest(
            settings.session_secret_key.encode(), b"zebra-report:" + cookie.encode(), "sha256"
        ).hex()

    def protect(request: Request, subject: str = Depends(_staff)) -> None:
        if getattr(request.state, "report_workforce", False):
            return
        if request.headers.get("origin") != origin or not hmac.compare_digest(
            request.headers.get("x-csrf-token", ""), csrf(request)
        ):
            raise HTTPException(403, "Use the report form from this session")

    def store(request: Request, subject: str = Depends(_staff)) -> FleetReports:
        return FleetReports(request.app.state.zebra_day.repository, subject)

    urls = {page: origin + path for page, path in PAGES.items()}
    links = {}
    for page, url in urls.items():
        controls = {} if page == "tapdb" else NAVIGATION.copy()
        if page not in {"tapdb", "config", "admin"}:
            controls.update(SCOPE)
        links[page] = {
            label: f"{url}#asterism-{anchor}" for label, anchor in controls.items()
        }
    integration = register(
        app,
        service=SERVICE,
        release=app.version,
        gui_repository=REPOSITORY,
        pages={page: frozenset(controls) for page, controls in links.items()},
        links=links,
        page_urls=urls,
        credential_path=credentials,
        store_for_staff=store,
        protect_write=protect,
        endpoint=ENDPOINT,
    )

    @app.get("/api/v1/support/pages", tags=["Bug reports"], dependencies=[Depends(_staff)])
    def pages():
        """Return the server-defined page and control names for reports."""
        return {
            page: {
                "page": page, "service": SERVICE, "release": app.version,
                "gui_url": urls[page], "gui_repository": REPOSITORY,
                "controls": sorted(links[page]), "links": links[page],
            }
            for page in PAGES
        }

    def browser_options(request: Request, page: str):
        if page in PAGES and _browser_staff(request):
            return integration.settings(page, csrf(request))
        return None

    app.state.staff_report_options = browser_options
