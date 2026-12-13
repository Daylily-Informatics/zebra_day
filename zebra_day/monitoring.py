"""Observation state and site-wide update admission. Never poll hardware to render a page."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import text

from zebra_day import hardware
from zebra_day.cmd_mgr import ZebraPrinter
from zebra_day.fleet_access import SiteRate, policy
from zebra_day.fleet_store import lock, properties, store


def now():
    return datetime.now(timezone.utc)


def read_record(db, printer):
    row = db.by_name("reading", "reading/" + printer.euid)
    if row:
        return properties(row)
    manifest = printer.device_manifest or {}
    loaded = manifest.get("loaded_media", {})
    return {
        "identity": manifest.get("hardware", {}),
        "media": loaded,
        "observed_at": loaded.get("observed_at"),
        "faults": {},
        "last_attempt": None,
    }


def latest(client, printer):
    with store(client) as db:
        return read_record(db, printer)


def _differences(db, printer, record):
    if not record.get("report_fields"):
        return None
    from zebra_day.recovery import SAVED

    parent = db.by_id("printer", printer.euid)
    saved = db.repo._linked_observations(db.db, parent, SAVED).order_by(db.model.uid.desc()).first()
    if not saved:
        return None
    baseline = properties(saved)["report_fields"]
    return [
        k
        for k in hardware.restore_settings(baseline, printer.model)
        if k != "feed_actions" and baseline.get(k) != record["report_fields"].get(k)
    ]


def _record(db, printer, values):
    key = "reading/" + printer.euid
    lock(db.db, key)
    parent = db.by_id("printer", printer.euid)
    if (
        parent.json_addl["ip_address"] != printer.ip_address
        or parent.json_addl["serial"] != printer.serial
    ):
        raise hardware.ChassisConflict("Printer moved during collection")
    prior = read_record(db, printer)
    if (prior.get("last_attempt") or "") > values["last_attempt"]:
        return prior
    current = {**prior, **values}
    db.singleton("reading", key, current, [(parent, "has_reading")])
    return current


def save_reading(client, printer, observation):
    with store(client, True) as db:
        return _record(
            db,
            printer,
            {
                **observation,
                "last_attempt": observation["observed_at"],
                "error": None,
                "waiting_until": None,
            },
        )


def rates(db, access, site):
    row = db.by_name("site-rate", "rate/" + site)
    if row:
        return SiteRate.model_validate(properties(row)["rate"])
    return access.fleet.rates[site]


def interval(db, printer):
    row = db.by_name("monitor", "monitor/" + printer.euid)
    return properties(row)["seconds"] if row else None


def configure(client, lab, printer, seconds):
    policy(client).require(lab, "manage")
    if printer.lab != lab:
        raise PermissionError("Only the home lab can change collection")
    with store(client, True) as db:
        key = "monitor/" + printer.euid
        lock(db.db, key)
        db.singleton(
            "monitor",
            key,
            {"seconds": seconds},
            [(db.by_id("printer", printer.euid), "monitored_by")],
        )


def configure_site(client, lab, rate):
    access = policy(client)
    site = access.require(lab, "manage").site
    if any(
        x.site == site and not access.allows(code, "manage")
        for code, x in access.fleet.labs.items()
    ):
        raise PermissionError("Rate changes require management of the entire site")
    with store(client, True) as db:
        lock(db.db, "rate/" + site)
        row = db.by_name("site-rate", "rate/" + site)
        history = properties(row)["starts"] if row else []
        parent = db.by_name("site", site)
        if not parent:
            db.bind_scope(lab, access.fleet.labs[lab])
            parent = db.by_name("site", site)
        db.singleton(
            "site-rate",
            "rate/" + site,
            {"rate": rate.model_dump(), "starts": history},
            [(parent, "sets_rate")],
        )


def _admit(client, printer, site, started):
    with store(client, True) as db:
        key = "rate/" + site
        lock(db.db, key)
        rate = rates(db, policy(client), site)
        row = db.by_name("site-rate", key)
        period = timedelta(seconds=rate.period_seconds)
        starts = (
            []
            if row is None
            else [
                s for s in properties(row)["starts"] if datetime.fromisoformat(s) + period > started
            ]
        )
        if len(starts) >= rate.updates:
            due = datetime.fromisoformat(starts[-rate.updates]) + period
            return due.isoformat()
        parent = db.by_name("site", site)
        if not parent:
            db.bind_scope(printer.lab, policy(client).fleet.labs[printer.lab])
            parent = db.by_name("site", site)
        db.singleton(
            "site-rate",
            key,
            {"rate": rate.model_dump(), "starts": sorted(starts + [started.isoformat()])},
            [(parent, "sets_rate")],
        )
    return None


def can_refresh(printer):
    return (
        printer.status == "active"
        and bool(printer.serial)
        and bool(printer.ip_address)
        and printer.print_method == "socket"
        and not printer.identity_review
    )


def refresh(client, printer, *, periodic=False, timeout=ZebraPrinter.DEFAULT_TIMEOUT):
    """One outstanding request per chassis. The read lock ends with its transaction."""
    if not can_refresh(printer):
        raise ValueError("Choose an active network printer with a verified serial and address")
    access = policy(client)
    site = access.fleet.labs[printer.lab].site
    requested = now()
    with store(client, True) as db:
        claimed = db.db.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k,0))"),
            {"k": "zebra-day/poll/" + printer.euid},
        ).scalar()
        if not claimed:
            return {"state": "in progress"}
        old = read_record(db, printer)
        last = old.get("last_attempt")
        seconds = interval(db, printer)
        if periodic and seconds is None and not old.get("waiting_until"):
            return {"state": "manual"}
        if (
            last
            and not old.get("waiting_until")
            and datetime.fromisoformat(last) + timedelta(seconds=seconds if periodic else 0)
            > requested
        ):
            return {"state": "current"}
        if old.get("waiting_until") and datetime.fromisoformat(old["waiting_until"]) > requested:
            return {"state": "waiting", "next": old["waiting_until"]}
        due = _admit(client, printer, site, requested)
        if due:
            _record(db, printer, {"waiting_until": due, "last_attempt": last or ""})
            return {"state": "waiting", "next": due}
        try:
            report = hardware.observed(
                printer.ip_address, printer.serial, timeout, expected_marker=printer.euid
            )
            values = {**report, "error": None}
        except (OSError, hardware.ChassisConflict) as error:
            values = {
                "error": "Identity conflict"
                if isinstance(error, hardware.ChassisConflict)
                else "Unreachable"
            }
        _record(
            db, printer, {**values, "last_attempt": requested.isoformat(), "waiting_until": None}
        )
        return {"state": values["error"] or "updated"}


def view(db, printer, access, *, public=False):
    scope = access.fleet.labs[printer.lab]
    record = read_record(db, printer)
    media = record["media"]
    identity = record["identity"]
    flags = record.get("faults", {})
    faults = [k.replace("_", " ") for k, v in flags.items() if v]
    seconds = interval(db, printer)
    limit = rates(db, access, scope.site)
    stale = (limit.stale_seconds or seconds * 2) if seconds else limit.manual_stale_seconds
    stamp = record.get("observed_at")
    age = round((now() - datetime.fromisoformat(stamp)).total_seconds()) if stamp else None
    state = record.get("error")
    if printer.identity_review:
        state = "Identity conflict"
    elif printer.status != "active":
        state = printer.status.title()
    elif not state:
        if age is None:
            state = "Never read"
        elif stale is not None and age > stale:
            state = "Stale"
        elif faults:
            state = "Blocked"
        elif not stale or not flags or any(v is None for v in flags.values()):
            state = "Last read"
        else:
            state = "Ready"
    due = record.get("waiting_until")
    if not due and seconds and record.get("last_attempt"):
        due = (
            datetime.fromisoformat(record["last_attempt"]) + timedelta(seconds=seconds)
        ).isoformat()
    row = {
        "name": printer.printer_name,
        "id": printer.euid,
        "home": printer.lab,
        "organization": scope.organization,
        "site": scope.site,
        "location": printer.lab_location,
        "model": printer.model,
        "serial": printer.serial,
        "state": state,
        "faults": faults,
        "flags": flags,
        "status": printer.status,
        "observed_at": stamp,
        "last_attempt": record.get("last_attempt"),
        "differences": _differences(db, printer, record),
        "age_seconds": age,
        "interval_seconds": seconds,
        "next": due,
        "waiting": bool(record.get("waiting_until")),
        "media": media,
        "stale_seconds": stale,
        "density": identity.get("dots_per_mm"),
        "firmware": identity.get("firmware"),
        "path": "/printers/" + quote(printer.lab, safe="") + "/" + quote(printer.euid, safe=""),
    }
    if not public:
        row.update(
            address=printer.ip_address,
            revision=printer.record_revision,
            refreshable=can_refresh(printer),
            default=printer.default_label_profile,
            source=printer.discovery_source,
        )
    return row


def snapshot(client):
    access = policy(client)
    labs = access.visible("observe")
    if not labs:
        return None
    with store(client) as db:
        rows = [
            view(db, p, access, public=True)
            for p in client.repository.list_printers()
            if p.lab in labs
        ]
    return {
        "version": 1,
        "captured_at": now().isoformat(),
        "counts": dict(Counter(r["state"] for r in rows)),
        "printers": rows,
    }


def fleet_row(db, printer, access, lab):
    """Project the same stored observation and visibility rules for CLI and web."""
    access.require(lab, "view")
    row = view(db, printer, access)
    row["shared"] = printer.lab != lab
    if row["shared"] or not access.allows(lab, "manage"):
        for key in ("address", "path", "revision"):
            row.pop(key)
    return row


def collect(client):
    """One sweep by an explicitly configured service actor. No recurring work at startup."""
    access = policy(client)
    allowed = access.visible("collect")
    if not allowed:
        raise PermissionError("No collection grant")
    rows = {}
    for p in client.repository.list_printers():
        if p.lab in allowed and can_refresh(p):
            rows[p.euid] = refresh(client, p, periodic=True)
    return rows
