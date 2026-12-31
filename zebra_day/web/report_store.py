"""Actor-specific support receipts in the hosted fleet's global TapDB store."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

from dayhoff_asterism import Claim, Issue, Receipt, Report, Route
from dayhoff_asterism.tapdb import reference_preconditions
from daylily_tapdb.external_references import (
    ExternalIdentifierTarget,
    ExternalLinkSpec,
    ExternalReferenceService,
)
from daylily_tapdb.factory.instance import IdentityClaimOutcome, IdentityScope
from daylily_tapdb.models.instance import generic_instance as Instance
from daylily_tapdb.services.object_operations import ObjectSelector, update_object
from fastapi import HTTPException
from sqlalchemy import select

from zebra_day.client import TapDBFleetRepository

TEMPLATE = "support/github-issue-receipt/generic/1.0"
SERVICE = "Zebra"


class FleetReports:
    """Use the fleet session's human attribution and global issuance assignment."""

    def __init__(self, repository: TapDBFleetRepository, subject: str) -> None:
        self.fleet = repository
        self.subject = subject

    def _key(self, key: UUID) -> str:
        value = json.dumps([self.subject, str(key)]).encode()
        return "zebra.support.github:" + hashlib.sha256(value).hexdigest()

    def _mine(self):
        fields = Instance.json_addl["properties"]
        return select(Instance).where(
            Instance.category == "support",
            Instance.type == "github-issue-receipt",
            Instance.subtype == "generic",
            Instance.version == "1.0",
            Instance.is_deleted.is_(False),
            Instance.tenant_id.is_(None),
            fields["actor"].as_string() == self.subject,
            fields["service"].as_string() == SERVICE,
        )

    def _claim(self, row, *, created: bool = False) -> Claim:
        values = row.json_addl["properties"]
        if values["actor"] != self.subject or values["service"] != SERVICE:
            raise HTTPException(404, "Report not found")
        return Claim(
            Receipt.model_validate(values["receipt"]),
            UUID(values["reference"]),
            created=created,
        )

    def _get(self, db, key: UUID, *, lock: bool = False):
        query = self._mine().where(Instance.identity_key == self._key(key))
        row = db.scalars(query.with_for_update() if lock else query).one_or_none()
        if row is None:
            raise HTTPException(404, "Report not found")
        return row

    def reserve(self, report: Report, route: Route, release: str) -> Claim:
        if route.service != SERVICE:
            raise HTTPException(503, "Report destination is not configured for Zebra")
        receipt = Receipt(
            request_key=report.request_key,
            status="pending",
            gui_url=route.gui_url,
            gui_repository=route.gui_repository,
            page=report.page,
            control=report.control,
            release=release,
            created_at=datetime.now(UTC).isoformat(),
        )
        digest = report.fingerprint()
        with self.fleet._session(commit=True) as db:
            db.connection()
            result = self.fleet._instance_factory.claim_instance_by_identity(
                db,
                template_code=TEMPLATE,
                identity_key=self._key(report.request_key),
                scope=IdentityScope.GLOBAL,
                tenant_id=None,
                name="Zebra support receipt",
                properties={
                    "actor": self.subject,
                    "service": SERVICE,
                    "reference": str(uuid4()),
                    "digest": digest,
                    "receipt": receipt.model_dump(mode="json"),
                },
                create_children=False,
            )
            claim = self._claim(
                result.instance, created=result.outcome == IdentityClaimOutcome.CREATED
            )
            if result.instance.json_addl["properties"]["digest"] != digest:
                raise HTTPException(409, "This key already identifies a different report")
            return claim

    def lookup(self, key: UUID) -> Claim:
        with self.fleet._session(commit=False) as db:
            return self._claim(self._get(db, key))

    def history(self) -> list[Receipt]:
        created = Instance.json_addl["properties"]["receipt"]["created_at"].as_string()
        with self.fleet._session(commit=False) as db:
            return [
                self._claim(row).receipt for row in db.scalars(self._mine().order_by(created.desc()))
            ]

    def finish(self, key: UUID, issue: Issue | None) -> Receipt:
        with self.fleet._session(commit=True) as db:
            row = self._get(db, key, lock=True)
            current = self._claim(row)
            if current.receipt.status != "pending":
                return current.receipt
            if issue is not None:
                # Global here is the fleet database's identifier scope. GitHub
                # and the reporting API retain their own access checks.
                target = ExternalIdentifierTarget(
                    namespace="github", kind="issue", value=issue.identifier,
                    scope="public_global", canonical_uri=issue.url,
                )
                relation = "zebra.support.github_issue"
                ExternalReferenceService(db).attach(
                    row,
                    ExternalLinkSpec(
                        target=target,
                        relationship_type=relation,
                        assertion_authority="zebra.support.asterism",
                        asserted_at=datetime.now(UTC),
                        assertion_provenance=json.dumps({"report": str(current.issue_id)}),
                    ),
                    **reference_preconditions(db, row, target, relation),
                )
            completed = current.receipt.model_copy(
                update={"issue": issue, "status": "delivered" if issue else "rejected"}
            )
            properties = dict(row.json_addl["properties"])
            properties["receipt"] = completed.model_dump(mode="json")
            update_object(
                db,
                ObjectSelector(uid=row.uid, record_type="instance"),
                {"json_addl": {**row.json_addl, "properties": properties}},
                actor=self.fleet.settings.tapdb_client_id,
                dry_run=False,
                expected_revision=row.record_revision,
            )
            return completed
