"""Copy a reviewed source into lab-owned versions without modifying the original."""

from __future__ import annotations

import base64
import io
import re
from typing import Literal

from daylily_tapdb.revisions import RevisionConflict
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from zebra_day import label_library as labels
from zebra_day.fleet_access import policy
from zebra_day.fleet_store import properties, store

GRAPHIC = re.compile(
    r"\^XG\s*((?:[A-Z]:)?[A-Z0-9_.-]+)(?:,([1-9]|10)?(?:,([1-9]|10)?)?)?\s*(?=\^FS)", re.I
)
DEPENDENCY = re.compile(r"\^(?:XG|XF|A@|CW|IL|IM|DF)|~(?:DG|DB|DT|DU|DY)", re.I)


class ImportSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    revision: int
    destination: str
    width: float
    height: float
    density: Literal[8, 12, 24]
    profiles: dict[str, int]
    graphics: dict[str, str] = Field(default_factory=dict)
    previous: str | None = None


def _access(client, lab):
    access = policy(client)
    access.require(lab, "view")
    access.require(lab, "design")
    if access.require(lab, "migrate").library != "existing":
        raise ValueError("Migration requires the original catalogue for this lab")
    return access


def _dependencies(source):
    names = sorted({match[1] for match in GRAPHIC.finditer(source)})
    unresolved = sorted(set(DEPENDENCY.findall(GRAPHIC.sub("", source))))
    return names, unresolved


def _embed(match, graphics):
    content = graphics[match[1]].removeprefix("data:image/png;base64,")
    with Image.open(io.BytesIO(base64.b64decode(content, validate=True)), formats=["PNG"]) as image:
        w, h = image.width * int(match[2] or 1), image.height * int(match[3] or 1)
        rgba = image.convert("RGBA")
        solid = Image.new("RGB", rgba.size, "white")
        solid.paste(rgba, mask=rgba.getchannel("A"))
        bitmap = (
            ImageOps.invert(solid.convert("L"))
            .convert("1")
            .resize((w, h), Image.Resampling.NEAREST)
        )
        data = bitmap.tobytes()
        return f"^GFA,{len(data)},{len(data)},{(w + 7) // 8},{data.hex().upper()}"


def inventory(client, lab):
    access = _access(client, lab)
    templates = {t["template_name"]: t for t in client.list_template_records()}
    profiles = {p["profile_name"]: p for p in client.list_label_profiles()}

    def target(key):
        profile = profiles.get(key)
        return (profile.get("template_name") or key).strip() if profile else key

    printers = client.list_printers(lab)
    references = set(templates) | set(profiles)
    defaults = []
    for printer in printers:
        default = printer.default_label_profile
        keys = set(printer.label_profiles or [])
        if default:
            keys.add(default)
        references.update(keys)
        defaults.append(
            {
                "printer": printer.printer_name or printer.printer_id,
                "default": default,
                "profiles": sorted(keys),
            }
        )
    entries, routes = [], {}
    with store(client) as db:
        for name in sorted(references):
            source = target(name)
            candidates = labels._named(db, lab, access, name)
            status = "Needs import" if source in templates else "Missing source"
            if len(candidates) == 1:
                _, selected = labels._choice(db, lab, candidates[0])
                status = "Activation required"
                if selected:
                    version = properties(selected)
                    origin = version.get("origin") or {}
                    if (
                        origin.get("kind") == "existing"
                        and origin.get("name") == source
                        and origin.get("revision")
                        == templates.get(source, {}).get("record_revision")
                    ):
                        status = "Active"
                    else:
                        status = "Review active source"
            elif candidates:
                status = "Ambiguous"
            routes[name] = {"source": source, "status": status}
        for name, row in templates.items():
            graphics, unresolved = _dependencies(row["zpl_content"])
            entries.append(
                {
                    "name": name,
                    "revision": row["record_revision"],
                    "profiles": {
                        k: p["record_revision"] for k, p in profiles.items() if target(k) == name
                    },
                    "graphics": graphics,
                    "unresolved": unresolved,
                    "shadowed": target(name) != name,
                }
            )
    return {"templates": entries, "routes": routes, "printers": defaults}


def import_source(client, lab, body: ImportSource):
    _access(client, lab)
    original = client.get_template(body.name)
    if not original or original.get("source") == "deleted":
        raise ValueError("Source template unavailable")
    if body.revision != original["record_revision"]:
        raise RevisionConflict("Source changed. Reopen the migration inventory.")
    source = original["zpl_content"]
    names, missing = _dependencies(source)
    if missing:
        raise ValueError(
            "Resolve external dependencies in the source before importing " + ", ".join(missing)
        )
    if sorted(body.graphics) != names:
        raise ValueError("Provide a PNG for every referenced graphic")
    try:
        source = GRAPHIC.sub(lambda m: _embed(m, body.graphics), source)
    except (OSError, ValueError) as error:
        raise ValueError("Use a valid PNG export of the referenced graphic") from error
    art = labels.Artwork(
        name=body.destination,
        mode="zpl",
        source=source,
        width=body.width,
        height=body.height,
        density=body.density,
    )
    return labels.save(
        client,
        lab,
        art,
        previous=body.previous,
        migration=body,
        origin={
            "kind": "existing",
            "name": body.name,
            "revision": body.revision,
            "profiles": body.profiles,
            "graphics": names,
        },
    )


def bind(db, lab, access, design, edition, body):
    """The source, copy and lab-specific name bindings share one write transaction."""
    source = db.by_name("template", body.name)
    if not source or source.record_revision != body.revision:
        raise RevisionConflict("Source changed. Reopen the migration inventory.")
    db.link(source, edition, "copied_as")
    for name in sorted({body.name, *body.profiles}):
        profile = db.by_name("profile", name)
        if profile:
            dest = (profile.json_addl.get("template_name") or name).strip()
            if dest != body.name:
                raise ValueError(f"Resolve the conflicting profile {name} before import")
            if profile.record_revision != body.profiles.get(name):
                raise RevisionConflict("Profile changed. Reopen the migration inventory.")
        elif name in body.profiles:
            raise RevisionConflict("Profile removed. Reopen the migration inventory.")
        if any(d.uid != design.uid for d in labels._named(db, lab, access, name)):
            raise ValueError(f"Resolve the duplicate design or mapped profile {name}")
        key = lab + "/" + name
        if not db.by_name("profile-binding", key):
            parents = [(db.lab(lab), "binds_profile"), (design, "routes_to_design")]
            if profile:
                parents.append((profile, "snapshot_profile"))
            db.create("profile-binding", {"name": name}, name=key, parents=parents)
        if profile:
            db.link(profile, edition, "profile_at_import")
