"""Immutable private designs and per-lab activation. Artwork coordinates are millimeters."""

from __future__ import annotations

import base64
import io
import json
import re
from datetime import datetime, timezone
from functools import cache
from importlib.resources import files
from typing import Literal

from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, model_validator

from zebra_day.fleet_access import policy

FIELD = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["text", "barcode", "qr", "box", "line", "image"]
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    w: float = Field(gt=0)
    h: float = Field(gt=0)
    text: str = ""
    image: str = ""


class Artwork(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]*$")
    width: float = Field(gt=0, le=300)
    height: float = Field(gt=0, le=600)
    mode: Literal["visual", "zpl"]
    density: Literal[8, 12, 24]
    items: list[Item] = Field(default_factory=list)
    source: str = ""
    samples: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_layout(self):
        if self.mode == "zpl":
            if not self.source.strip():
                raise ValueError("Enter ZPL source")
            if self.items:
                raise ValueError("Source-mode drafts must retain the original ZPL only")
        elif self.source or not self.items:
            raise ValueError("Visual designs require objects and no raw source")
        for item in self.items:
            if item.x + item.w > self.width + 0.001 or item.y + item.h > self.height + 0.001:
                raise ValueError("An object extends past the label")
            if item.kind != "image" and any(c in item.text for c in "^~\r\n"):
                raise ValueError("Use the source editor for ZPL commands")
        return self

    def compile(self, density: int) -> str:
        if self.mode == "zpl":
            if density != self.density:
                raise ValueError("Source uses fixed dots. Choose a matching printhead.")
            return self.source
        lines = ["^XA", "^CI28"]
        for item in self.items:
            x, y, w, h = [round(v * density) for v in (item.x, item.y, item.w, item.h)]
            lines.append(f"^FO{x},{y}")
            if item.kind == "text":
                cmd = f"^A0N,{h},{max(1, round(h * 0.62))}^FB{w},1,0,L^FD{item.text}"
            elif item.kind == "barcode":
                cmd = f"^BY{max(1, round(density / 6))}^BCN,{h},N,N,N^FD{item.text}"
            elif item.kind == "qr":
                cmd = f"^BQN,2,{max(1, min(10, min(w, h) // 25))}^FDLA,{item.text}"
            elif item.kind in ("box", "line"):
                thickness = h if item.kind == "line" else max(1, round(density / 5))
                cmd = f"^GB{w},{h},{thickness}"
            else:
                content = item.image.removeprefix("data:image/png;base64,")
                with Image.open(
                    io.BytesIO(base64.b64decode(content, validate=True)), formats=["PNG"]
                ) as image:
                    bitmap = ImageOps.invert(image.convert("L").resize((w, h))).convert("1")
                    data = bitmap.tobytes()
                    cmd = f"^GFA,{len(data)},{len(data)},{(w + 7) // 8},{data.hex().upper()}"
            lines.append(cmd + "^FS")
        return "\n".join([*lines, "^XZ"])

    def render(self, density, fields):
        source = self.compile(density)

        def substitute(match):
            name = match[1]
            if name not in fields:
                raise ValueError(f"Missing field {name}")
            value = str(fields[name])
            if re.search(r"[\^~\x00-\x1f]", value):
                raise ValueError(f"Invalid control characters in {name}")
            return value

        return FIELD.sub(substitute, source)


def catalogue():
    root = files("zebra_day").joinpath("etc", "public_labels.json")
    return json.loads(root.read_text(encoding="utf-8"))


@cache
def packaged_styles():
    """Only reviewed public entries carry size and native density for import."""
    from zebra_day.library_migration import _dependencies

    root = files("zebra_day").joinpath("etc", "label_styles")
    styles = []
    for item in sorted(root.iterdir(), key=lambda entry: entry.name):
        if item.name.endswith(".zpl") and item.is_file():
            graphics, commands = _dependencies(item.read_text(encoding="utf-8"))
            styles.append({"name": item.name, "graphics": graphics, "commands": commands})
    return styles


def store(client, write=False):
    """Only private label operations open the shared fleet store."""
    from zebra_day.fleet_store import store as open_store

    return open_store(client, write)


def _visible(db, lab, access):
    home = db.lab(lab)
    owned = db.children(home, "owns_design", "design").all()
    granted = db.grants(lab, "design")
    organization = access.organization(lab)
    for uid in granted:
        design = db.by_id("design", uid)
        if db.parents(design, "owns_design", "lab").one().name in organization:
            owned.append(design)
    return owned


def _named(db, lab, access, name):
    visible = _visible(db, lab, access)
    matched = [d for d in visible if d.name.split("/", 1)[1] == name]
    binding = (
        db.children(db.lab(lab), "binds_profile", "profile-binding")
        .filter(db.model.name == lab + "/" + name)
        .one_or_none()
    )
    if binding:
        design = db.parents(binding, "routes_to_design", "design").one()
        if design not in visible:
            raise ValueError("The mapped design is no longer shared with this lab")
        if design not in matched:
            matched.append(design)
    return matched


def _editions(db, design):
    from zebra_day.fleet_store import properties

    return sorted(
        db.children(design, "has_edition", "edition").all(),
        key=lambda r: properties(r)["number"],
        reverse=True,
    )


def _choice(db, lab, design):
    from zebra_day.fleet_store import properties

    current = db.children(db.lab(lab), "activated", "activation").all()
    options = {v.uid for v in _editions(db, design)}
    for event in sorted(current, key=lambda r: properties(r)["at"], reverse=True):
        selected = db.parents(event, "uses_edition", "edition").one()
        if selected.uid in options:
            return event, selected
    return None, None


def _activate(db, lab, version, actor):
    from zebra_day.fleet_store import lock

    lock(db.db, "activate/" + lab)
    return db.create(
        "activation",
        {"at": datetime.now(timezone.utc).isoformat(), "by": actor},
        parents=[(db.lab(lab), "activated"), (version, "uses_edition")],
    )


def library(client, lab):
    from zebra_day.fleet_store import properties

    access = policy(client)
    access.require(lab, "view")
    with store(client) as db:
        result = []
        for design in _visible(db, lab, access):
            event, active = _choice(db, lab, design)
            can_review = access.allows(lab, "design") or access.allows(lab, "activate")
            versions = _editions(db, design) if can_review else ([active] if active else [])
            if not versions:
                continue
            owner = db.parents(design, "owns_design", "lab").one().name
            result.append(
                {
                    "name": design.name.split("/", 1)[1],
                    "id": design.euid,
                    "home": owner,
                    "active": active.euid if active else None,
                    "activation": event.euid if event else None,
                    "versions": [{"id": v.euid, **properties(v)} for v in versions],
                }
            )
        return result


def save(client, lab, art: Artwork, *, previous=None, activate=False, origin=None, migration=None):
    from daylily_tapdb.revisions import RevisionConflict

    from zebra_day.fleet_store import lock, properties

    access = policy(client)
    if not (activate and origin and "key" in origin):
        access.require(lab, "design")
    if activate:
        access.require(lab, "activate")
    with store(client, True) as db:
        lock(db.db, "labels/" + access.fleet.labs[lab].organization)
        existing = _named(db, lab, access, art.name)
        if any(d.name.split("/", 1)[1] != art.name for d in existing):
            raise ValueError("This name is reserved by a migrated profile")
        if len(existing) > 1:
            raise RevisionConflict("Resolve duplicate label names before saving")
        if existing:
            design = existing[0]
            latest = _editions(db, design)[0]
            if previous != latest.euid:
                raise RevisionConflict("A newer draft exists. Reopen it before saving changes.")
            saved = properties(latest)
            if [art.width, art.height] != [saved["art"]["width"], saved["art"]["height"]]:
                raise ValueError("Save a different physical size under a new design name")
            number = saved["number"] + 1
            origin = origin or saved["origin"]
        else:
            if previous:
                raise RevisionConflict("The original design is no longer shared with this lab")
            design = db.create(
                "design",
                {"owner": access.key},
                name=lab + "/" + art.name,
                parents=[(db.lab(lab), "owns_design")],
            )
            number = 1
        # Compile now so invalid embedded graphics cannot enter an active version.
        art.compile(art.density)
        edition = db.create(
            "edition",
            {
                "art": art.model_dump(),
                "number": number,
                "by": access.key,
                "at": datetime.now(timezone.utc).isoformat(),
                "origin": origin,
            },
            parents=[(design, "has_edition")],
        )
        if migration is not None:
            from zebra_day.library_migration import bind

            bind(db, lab, access, design, edition, migration)
        if activate:
            _activate(db, lab, edition, access.key)
        return {"id": edition.euid, "number": number, "active": activate}


def import_public(client, lab, key, previous, activate, *, revision):
    from daylily_tapdb.revisions import RevisionConflict

    entry = catalogue().get(key)
    if not entry or entry["revision"] != revision:
        raise RevisionConflict("The public label changed. Reopen its preview before importing.")
    return save(
        client,
        lab,
        Artwork.model_validate(entry["art"]),
        previous=previous,
        activate=activate,
        origin={"key": key, "revision": entry["revision"], "license": entry["license"]},
    )


def activate_version(client, lab, edition):
    access = policy(client)
    access.require(lab, "activate")
    with store(client, True) as db:
        version = db.by_id("edition", edition)
        design = db.parents(version, "has_edition", "design").one()
        if design not in _visible(db, lab, access):
            raise PermissionError("Design is not shared with the target lab")
        event = _activate(db, lab, version, access.key)
        return {"id": version.euid, "activation": event.euid}


def share_design(client, lab, uid, recipient, enabled):
    from zebra_day.fleet_store import lock

    access = policy(client)
    access.require(lab, "share")
    if recipient == lab or recipient not in access.organization(lab):
        raise ValueError("Choose a different lab within this organization")
    with store(client, True) as db:
        lock(db.db, "labels/" + access.fleet.labs[lab].organization)
        design = db.by_id("design", uid)
        if db.parents(design, "owns_design", "lab").one().name != lab:
            raise PermissionError("Share from the owning lab")
        if enabled and any(
            d.uid != design.uid for d in _named(db, recipient, access, design.name.split("/", 1)[1])
        ):
            raise ValueError("Target lab already has a design with this name")
        db.share(design, recipient, enabled)


def resolve(client, lab, name, density, fields):
    from zebra_day.fleet_store import properties

    access = policy(client)
    access.require(lab, "view")
    with store(client) as db:
        designs = _named(db, lab, access, name)
        if len(designs) != 1:
            raise ValueError("Select a unique label shared with this lab")
        event, edition = _choice(db, lab, designs[0])
        if not edition:
            raise ValueError("No active version for this lab")
        art = Artwork.model_validate(properties(edition)["art"])
        if not density:
            raise ValueError("Read the printer first to determine head density")
        if (properties(edition).get("origin") or {}).get("kind") == "existing":
            from zebra_day.printer_protocol import template_fields

            fields = template_fields(name, fields)
        return art.render(density, fields), {
            "name": art.name,
            "version": edition.euid,
            "activation": event.euid,
            "number": properties(edition)["number"],
            "width": art.width,
            "height": art.height,
            "density": density,
        }
