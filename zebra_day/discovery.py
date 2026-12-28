"""Discovery results and registration outcomes are separate facts."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace

from zebra_day import device_metadata, hardware
from zebra_day.printer_protocol import probe_targets

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Probe:
    """A serial response has no registered identity yet."""

    lab: str
    ip_address: str
    serial: str
    euid: str = ""


def register_replies(client, lab, replies, *, scope, cancelled=lambda: False):
    known = [p for p in client.repository.list_printers() if p.lab in scope]
    counts = Counter(r["serial"].casefold() for r in replies if r["serial"])
    flagged = set()

    def flag(reply, reason):
        # Preserve assignments and history. Only a clean match clears the review.
        for printer in known:
            if printer.lab != lab or printer.euid in flagged:
                continue
            same_serial = (
                reply["serial"] and printer.serial.casefold() == reply["serial"].casefold()
            )
            if not same_serial and printer.ip_address != reply["ip_address"]:
                continue
            if printer.identity_review != reason:
                client.repository.upsert_printer(
                    replace(
                        printer,
                        device_manifest={
                            **(printer.device_manifest or {}),
                            "identity_review": reason,
                        },
                    )
                )
            flagged.add(printer.euid)

    for reply in replies:
        if cancelled():
            break
        serial = reply["serial"].casefold()
        result = {**reply, "outcome": "review"}
        if not serial or reply["notes"] != "zpl":
            yield result | {"reason": "Unverified response. No registration."}, None
            continue
        matches = [p for p in known if serial == p.serial.casefold()]
        if counts[serial] != 1 or len(matches) > 1:
            try:
                flag(reply, "Duplicate serial")
            except Exception:
                log.exception("Could not record duplicate printer identity")
                yield (
                    result
                    | {
                        "outcome": "save_failed",
                        "reason": "Could not save duplicate serial conflict",
                    },
                    None,
                )
                continue
            yield result | {"outcome": "conflict", "reason": "Duplicate serial"}, None
            continue
        previous = matches[0] if matches else None
        if previous and previous.lab != lab:
            yield (
                result | {"outcome": "conflict", "reason": "Already assigned. Request sharing."},
                None,
            )
            continue
        try:
            probe = _Probe(lab=lab, ip_address=reply["ip_address"], serial=reply["serial"])
            fields = device_metadata.read(probe)["fields"]
            result["markers"] = fields
            marker = fields["zebra_euid"]
            if marker and (not previous or previous.euid != marker):
                raise hardware.ChassisConflict("P2 and serial disagree. Resolve identity first.")
            if cancelled():
                break
            record = client.repository.reconcile_discovery(
                lab, {**reply, "zebra_euid": marker, "scope": list(scope)}
            )
            outcome = (
                "draft"
                if not previous
                else ("moved" if previous.ip_address != record.ip_address else "known")
            )
            yield (
                result
                | {
                    "outcome": outcome,
                    "euid": record.euid,
                    "status": record.status,
                    "revision": record.record_revision,
                },
                record,
            )
        except hardware.ChassisConflict as error:
            try:
                flag(reply, str(error))
            except Exception:
                log.exception("Could not record printer identity conflict")
                yield (
                    result
                    | {"outcome": "save_failed", "reason": "Could not save identity conflict"},
                    None,
                )
                continue
            yield result | {"outcome": "conflict", "reason": str(error)}, None
        except OSError as error:
            yield result | {"reason": str(error)}, None
        except Exception:
            log.exception("Failed to register discovery response")
            yield result | {"outcome": "save_failed", "reason": "Could not save this reply"}, None


def scan(client, lab, targets, *, scope, http_port=None, cancelled=lambda: False):
    checked = 0

    def progress(event):
        nonlocal checked
        if cancelled():
            raise InterruptedError("Scan canceled")
        checked = event["checked"] if event["kind"] == "checked" else checked

    replies = probe_targets(
        targets,
        scan_wait=client.settings.default_scan_wait_seconds,
        scan_http_port=http_port,
        progress_callback=progress,
    )
    rows = [r for r, _ in register_replies(client, lab, replies, scope=scope, cancelled=cancelled)]
    return {
        "checked": checked,
        "replied": len(replies),
        "results": rows,
        "state": "canceled"
        if cancelled()
        else "partial"
        if any(r["outcome"] == "save_failed" for r in rows)
        else "complete",
    }


def scan_lab(client, lab, groups=None):
    """Select authorized targets once, so overlap cannot produce duplicate chassis."""
    from zebra_day.fleet_access import policy
    from zebra_day.fleet_store import store

    access = policy(client)
    scope = access.require(lab, "manage")
    targets, networks = scope.scan_selection(groups)
    if not targets:
        raise ValueError("No live discovery targets configured for this lab")
    with store(client, True) as db:
        db.bind_scope(lab, scope)
    report = scan(client, lab, targets, scope=access.organization(lab), http_port=scope.http_port)
    for row in report["results"]:
        row["groups"] = [k for k, ips in networks.items() if row["ip_address"] in ips]
    report["groups"] = [
        {
            "name": name,
            "targets": len(ips),
            "replied": sum(name in row["groups"] for row in report["results"]),
        }
        for name, ips in networks.items()
    ]
    return report


def activate(client, lab, selection):
    from daylily_tapdb.revisions import RevisionConflict

    return activate_drafts(client, lab, selection, conflict_type=RevisionConflict)


def activate_drafts(client, lab, selection, *, conflict_type):
    """Use the supplied fleet's revision conflict type for each selected draft."""
    results = []
    for item in selection:
        try:
            p = client.repository.get_printer_by_euid(item["euid"])
            if (
                not p
                or p.lab != lab
                or p.status != "draft"
                or not p.serial
                or p.identity_review
                or p.discovery_source != "zpl"
            ):
                raise ValueError("A verified draft in this home lab is required")
            updated = client.repository.upsert_printer(
                replace(
                    p,
                    status="active",
                    record_revision=item["revision"],
                    printer_name=item.get("name") or p.printer_name,
                    lab_location=item.get("location", p.lab_location),
                )
            )
            results.append({"euid": updated.euid, "status": updated.status})
        except (ValueError, conflict_type) as error:
            results.append({"euid": item["euid"], "status": "review", "reason": str(error)})
    return results
