"""Typed TapDB records, immutable events and native lineage for the fleet workspace."""

from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

from daylily_tapdb.models.lineage import generic_instance_lineage as Edge
from daylily_tapdb.services import object_operations as ops
from sqlalchemy import text

KINDS = {
    "printer-grant": "fleet",
    "reading": "fleet",
    "monitor": "fleet",
    "site-rate": "fleet",
    "design": "labels",
    "edition": "labels",
    "activation": "labels",
    "design-grant": "labels",
    "organization": "fleet",
    "site": "fleet",
    "profile-binding": "labels",
}


def properties(row):
    return row.json_addl["properties"]


def lock(db, name):
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": "zebra-day/" + name},
    )


class Store:
    def __init__(self, repository, session):
        self.repo, self.db = repository, session
        self.model = repository._generic_instance
        self.factory = repository._instance_factory

    def rows(self, kind):
        from zebra_day.client import ZEBRA_DAY_TYPE_CATEGORIES

        cls = self.model
        category = KINDS[kind] if kind in KINDS else ZEBRA_DAY_TYPE_CATEGORIES[kind]
        return self.db.query(cls).filter(
            cls.category == category,
            cls.type == kind,
            cls.subtype == "generic",
            cls.is_deleted.is_(False),
        )

    def by_name(self, kind, name):
        return self.rows(kind).filter(self.model.name == name).one_or_none()

    def by_id(self, kind, euid):
        row = self.rows(kind).filter(self.model.euid == euid).one_or_none()
        if not row:
            raise KeyError(f"Missing {kind} in this registry")
        return row

    def lab(self, code):
        row = self.by_name("lab", code)
        if row is None:
            raise KeyError(f"Register lab {code} first")
        return row

    def create(self, kind, values, *, name=None, parents=()):
        row = self.factory.create_instance(
            self.db,
            f"{KINDS[kind]}/{kind}/generic/1.0/",
            name or f"{kind}/{uuid4().hex}",
            properties=values,
        )
        self.db.flush()
        for parent, relation in parents:
            self.link(parent, row, relation)
        return row

    def link(self, parent, child, relation):
        self.factory.link_instances(self.db, parent, child, relation)
        self.db.flush()

    def children(self, parent, relation, kind):
        return (
            self.rows(kind)
            .join(Edge, Edge.child_instance_uid == self.model.uid)
            .filter(
                Edge.parent_instance_uid == parent.uid,
                Edge.relationship_type == relation,
                Edge.is_deleted.is_(False),
            )
        )

    def parents(self, child, relation, kind):
        return (
            self.rows(kind)
            .join(Edge, Edge.parent_instance_uid == self.model.uid)
            .filter(
                Edge.child_instance_uid == child.uid,
                Edge.relationship_type == relation,
                Edge.is_deleted.is_(False),
            )
        )

    def update(self, row, values):
        data = {**row.json_addl, "properties": values}
        ops.update_object(
            self.db,
            ops.ObjectSelector(uid=row.uid, record_type="instance"),
            {"json_addl": data},
            actor=self.repo.settings.tapdb_client_id,
            dry_run=False,
            expected_revision=row.record_revision,
        )
        self.db.flush()

    def singleton(self, kind, name, values, parents):
        row = self.by_name(kind, name)
        if row is None:
            return self.create(kind, values, name=name, parents=parents)
        self.update(row, values)
        return row

    def grants(self, code, kind):
        grant = kind + "-grant"
        lab = self.lab(code)
        return {
            self.parents(r, "grants_access", kind).one().euid
            for r in self.children(lab, "receives_access", grant)
            if properties(r)["enabled"]
        }

    def share(self, row, recipient, enabled):
        lab = self.lab(recipient)
        kind = row.type + "-grant"
        name = f"{kind}/{row.uid}/{lab.uid}"
        lock(self.db, name)
        self.singleton(
            kind, name, {"enabled": enabled}, [(row, "grants_access"), (lab, "receives_access")]
        )

    def bind_home(self, printer, code):
        home = self.lab(code)
        parent = (
            self.parents(printer, "owns_printer", "lab")
            .filter(Edge.bstatus == "active")
            .one_or_none()
        )
        if parent and parent.uid != home.uid:
            raise ValueError("Printer belongs to another home lab")
        if not parent:
            self.link(home, printer, "owns_printer")

    def bind_scope(self, code, scope):
        lock(self.db, "scope")
        org = self.by_name("organization", scope.organization)
        if not org:
            org = self.create("organization", {"code": scope.organization}, name=scope.organization)
        site = self.by_name("site", scope.site)
        if not site:
            site = self.create(
                "site", {"code": scope.site}, name=scope.site, parents=[(org, "has_site")]
            )
        elif self.parents(site, "has_site", "organization").one().uid != org.uid:
            raise ValueError("Site belongs to a different organization")
        lab = self.lab(code)
        current = self.parents(lab, "has_lab", "site").one_or_none()
        if current and current.uid != site.uid:
            raise ValueError("Lab belongs to a different site")
        if not current:
            self.link(site, lab, "has_lab")
        for row in self.repo._chassis_query(self.db, code).with_for_update().all():
            self.bind_home(row, code)


@contextmanager
def store(client, write=False):
    with client.repository._session(commit=write) as session:
        yield Store(client.repository, session)


def transfer_home(client, source, uid, destination, revision):
    """Transfer one chassis and its history without changing any device setting."""
    from zebra_day.client import _stable_name
    from zebra_day.fleet_access import policy

    access = policy(client)
    origin = access.require(source, "manage")
    target = access.require(destination, "manage")
    if source == destination or origin.organization != target.organization:
        raise ValueError("Choose another lab in the same organization")
    with store(client, True) as db:
        lock(db.db, "scope")
        for code in sorted((source, destination)):
            lock(db.db, "discovery/" + code)
        device = client.repository._chassis_row(db.db, source, uid, lock=True)
        current = dict(device.json_addl)
        if not current.get("serial") or (current.get("device_manifest") or {}).get(
            "identity_review"
        ):
            raise ValueError("Resolve the printer identity before transferring it")
        src, dest = db.lab(source), db.lab(destination)
        for row in client.repository._chassis_query(db.db, destination):
            other = row.json_addl
            if (
                other["ip_address"] == current["ip_address"]
                or other["printer_id"] == current["printer_id"]
                or other.get("serial", "").casefold() == current["serial"].casefold()
            ):
                raise ValueError("The destination already has this address, key or serial")
        db.bind_scope(source, origin)
        db.bind_scope(destination, target)
        links = db.db.query(Edge).filter(
            Edge.child_instance_uid == device.uid,
            Edge.relationship_type == "owns_printer",
            Edge.is_deleted.is_(False),
        )
        old = links.filter(Edge.parent_instance_uid == src.uid, Edge.bstatus == "active").one()
        prior = links.filter(Edge.parent_instance_uid == dest.uid).one_or_none()

        def set_state(edge, status):
            ops.update_object(
                db.db,
                ops.ObjectSelector(uid=edge.uid, record_type="lineage"),
                {"bstatus": status},
                actor=access.key,
                dry_run=False,
                expected_revision=edge.record_revision,
            )

        # Keep historic ownership edges, configuration history and original job lineage.
        set_state(old, "transferred")
        if prior is None:
            db.link(dest, device, "owns_printer")
        else:
            set_state(prior, "active")
        for grant in db.children(device, "grants_access", "printer-grant"):
            if properties(grant)["enabled"]:
                db.update(grant, {"enabled": False})
        if current["ip_address"] not in {str(ip) for ip in target.discovery}:
            current["device_manifest"] = {
                **(current.get("device_manifest") or {}),
                "identity_review": "Rediscover in the new home lab",
            }
        current.update(
            lab=destination, lab_location="", default_label_profile="", label_profiles=[]
        )
        ops.update_object(
            db.db,
            ops.ObjectSelector(uid=device.uid, record_type="instance"),
            {"name": _stable_name(destination, current["printer_id"]), "json_addl": current},
            actor=access.key,
            dry_run=False,
            expected_revision=revision,
        )
        return {
            "printer_euid": device.euid,
            "from_lab": source,
            "lab": destination,
            "needs_discovery": bool((current.get("device_manifest") or {}).get("identity_review")),
        }
