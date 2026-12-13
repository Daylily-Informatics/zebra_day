"""Typed TapDB records, immutable events and native lineage for the fleet workspace."""
from __future__ import annotations

from uuid import uuid4
from contextlib import contextmanager
from sqlalchemy import text
from daylily_tapdb.models.lineage import generic_instance_lineage as Edge
from daylily_tapdb.services import object_operations as ops

KINDS = {"printer-grant": "fleet", "reading": "fleet", "monitor": "fleet",
         "site-rate": "fleet", "design": "labels", "edition": "labels",
         "activation": "labels", "design-grant": "labels", "organization": "fleet",
         "site": "fleet"}


def properties(row):
    return row.json_addl["properties"]


def lock(db, name):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
               {"key": "zebra-day/" + name})


class Store:
    def __init__(self, repository, session):
        self.repo, self.db = repository, session
        self.model = repository._generic_instance
        self.factory = repository._instance_factory

    def rows(self, kind):
        from zebra_day.client import ZEBRA_DAY_TYPE_CATEGORIES
        cls = self.model
        category = KINDS[kind] if kind in KINDS else ZEBRA_DAY_TYPE_CATEGORIES[kind]
        return self.db.query(cls).filter(cls.category == category, cls.type == kind,
                                         cls.subtype == "generic", cls.is_deleted.is_(False))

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
            self.db, f"{KINDS[kind]}/{kind}/generic/1.0/",
            name or f"{kind}/{uuid4().hex}", properties=values)
        self.db.flush()
        for parent, relation in parents:
            self.link(parent, row, relation)
        return row

    def link(self, parent, child, relation):
        self.factory.link_instances(self.db, parent, child, relation)
        self.db.flush()

    def children(self, parent, relation, kind):
        return self.rows(kind).join(Edge, Edge.child_instance_uid == self.model.uid).filter(
            Edge.parent_instance_uid == parent.uid, Edge.relationship_type == relation,
            Edge.is_deleted.is_(False))

    def parents(self, child, relation, kind):
        return self.rows(kind).join(Edge, Edge.parent_instance_uid == self.model.uid).filter(
            Edge.child_instance_uid == child.uid, Edge.relationship_type == relation,
            Edge.is_deleted.is_(False))

    def update(self, row, values):
        data = {**row.json_addl, "properties": values}
        ops.update_object(self.db, ops.ObjectSelector(uid=row.uid, record_type="instance"),
                          {"json_addl": data}, actor=self.repo.settings.tapdb_client_id,
                          dry_run=False, expected_revision=row.record_revision)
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
        return {self.parents(r, "grants_access", kind).one().euid for r in
                self.children(lab, "receives_access", grant) if properties(r)["enabled"]}

    def share(self, row, recipient, enabled):
        lab = self.lab(recipient)
        kind = row.type + "-grant"
        name = f"{kind}/{row.uid}/{lab.uid}"
        lock(self.db, name)
        self.singleton(kind, name, {"enabled": enabled},
                       [(row, "grants_access"), (lab, "receives_access")])

    def bind_home(self, printer, code):
        home = self.lab(code)
        parent = self.parents(printer, "owns_printer", "lab").one_or_none()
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
            site = self.create("site", {"code": scope.site}, name=scope.site,
                               parents=[(org, "has_site")])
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
