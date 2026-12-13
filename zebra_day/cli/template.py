"""Template management commands backed by TapDB."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import typer
from cli_core_yo import ccyo_out
from cli_core_yo.runtime import get_context

from zebra_day.cli._commands import (
    REQUIRED_JSON,
    REQUIRED_MUTATING,
    REQUIRED_MUTATING_INTERACTIVE,
    REQUIRED_MUTATING_JSON,
    register_group_commands,
)
from zebra_day.client import ZebraDayClient, cli_attribution_scope

if TYPE_CHECKING:
    from cli_core_yo.registry import CommandRegistry
    from cli_core_yo.spec import CliSpec

template_app = typer.Typer(help="TapDB-backed template management")


def _read_template_source(content: str) -> str:
    candidate = Path(content)
    if candidate.exists() and candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return content


@template_app.command("list")
def list_templates() -> None:
    """List available ZPL templates."""
    client = ZebraDayClient.from_context()
    with cli_attribution_scope():
        names = client.list_templates()
    if get_context().json_mode:
        ccyo_out.emit_json(names)
        return
    if not names:
        ccyo_out.warning("No templates found")
        return
    for name in names:
        ccyo_out.bullet(name)


@template_app.command("show")
def show(template_name: str = typer.Argument(..., help="Template name")) -> None:
    """Print the raw ZPL for one template."""
    client = ZebraDayClient.from_context()
    with cli_attribution_scope():
        template = client.get_template(template_name)
    if template is None:
        ccyo_out.error(f"Template not found: {template_name}")
        raise typer.Exit(1)
    if get_context().json_mode:
        ccyo_out.emit_json(template)
        return
    ccyo_out.print_text(str(template.get("zpl_content") or ""))


@template_app.command("save")
def save(
    filename: str = typer.Argument(..., help="Template name or filename"),
    content: str = typer.Option(..., "--content", "-c", help="Raw ZPL or path to a .zpl file"),
    expected_revision: int | None = typer.Option(
        None, "--expected-revision", help="Revision returned by template show --json when replacing."
    ),
) -> None:
    """Create or replace a stored ZPL template."""
    client = ZebraDayClient.from_context()
    stem = filename[:-4] if filename.endswith(".zpl") else filename
    if not stem.strip():
        ccyo_out.error("filename is required")
        raise typer.Exit(1)
    with cli_attribution_scope():
        client.save_template(
            stem, _read_template_source(content), source="user",
            expected_revision=expected_revision,
        )
    ccyo_out.success(f"Saved template: {stem}")


@template_app.command("delete")
def delete(
    template_name: str = typer.Argument(..., help="Template name"),
    force: bool = typer.Option(False, "--force", help="Skip confirmation"),
    expected_revision: int | None = typer.Option(
        None, "--expected-revision", help="Revision returned by template show --json."
    ),
) -> None:
    """Delete a stored ZPL template."""
    if not force and not typer.confirm(f"Delete template '{template_name}' from TapDB?"):
        raise typer.Abort()
    client = ZebraDayClient.from_context()
    with cli_attribution_scope():
        client.delete_template(template_name, expected_revision=expected_revision)
    ccyo_out.success(f"Deleted template: {template_name}")


@template_app.command("preview")
def preview(
    template_name: str = typer.Argument(..., help="Template name"),
    uid_barcode: str = typer.Option("", "--uid-barcode", help="UID barcode value"),
) -> None:
    """Render a preview for one template."""
    client = ZebraDayClient.from_context()
    with cli_attribution_scope():
        _zpl_string, png_url = client.render_label(template=template_name, uid_barcode=uid_barcode)
    if get_context().json_mode:
        ccyo_out.emit_json({"template_name": template_name, "png_url": png_url})
        return
    ccyo_out.success(f"Rendered preview: {png_url}")


@template_app.command("public")
def public_templates() -> None:
    """List importable public revisions and packaged styles requiring owner review."""
    from zebra_day.label_library import catalogue, packaged_styles

    public, review = catalogue(), packaged_styles()
    if get_context().json_mode:
        ccyo_out.emit_json({"public": public, "review": review})
        return
    for key, entry in public.items():
        art = entry["art"]
        ccyo_out.bullet(
            f"{key} · revision {entry['revision']} · {art['name']} · "
            f"{art['width']} × {art['height']} mm · {art['density']} dots/mm"
        )
    ccyo_out.heading("Owner review required for size, density and assets")
    for item in review:
        ccyo_out.bullet(" · ".join([item["name"], *item["graphics"], *item["commands"]]))


@template_app.command("import-public")
def import_label(
    key: str,
    lab: str = typer.Option(..., "--lab"),
    revision: int = typer.Option(..., "--revision"),
    previous: str | None = typer.Option(None, "--previous", help="Latest private edition ID"),
    activate: bool = typer.Option(False, "--activate", help="Activate only in the selected lab"),
) -> None:
    """Copy the selected public revision into a private design."""
    from zebra_day.label_library import import_public

    with cli_attribution_scope():
        result = import_public(
            ZebraDayClient.from_context(), lab, key, previous, activate, revision=revision
        )
    if get_context().json_mode:
        ccyo_out.emit_json(result)
    else:
        state = "activated" if result["active"] else "saved as draft"
        ccyo_out.success(f"{lab} · {result['id']} · version {result['number']} {state}")


@template_app.command("activate")
def activate(edition: str, lab: str = typer.Option(..., "--lab")) -> None:
    """Activate a saved edition in this lab only."""
    from zebra_day.label_library import activate_version
    with cli_attribution_scope():
        receipt = activate_version(ZebraDayClient.from_context(), lab, edition)
    if get_context().json_mode:
        ccyo_out.emit_json(receipt)
    else:
        ccyo_out.success(f"Activated {edition} in {lab}")


@template_app.command("library")
def library(lab: str = typer.Option(..., "--lab")) -> None:
    """Show shared designs and this lab's activated versions."""
    from zebra_day.label_library import library as versions
    with cli_attribution_scope():
        rows = versions(ZebraDayClient.from_context(), lab)
    if get_context().json_mode:
        ccyo_out.emit_json(rows)
    else:
        for row in rows:
            ccyo_out.bullet(f"{row['name']} · active {row['active']} · " +
                            ", ".join(v["id"] for v in row["versions"]))


@template_app.command("migration")
def migration(lab: str = typer.Option(..., "--lab")) -> None:
    """Report the source revisions, graphics, mapped profiles and defaults for one lab."""
    with cli_attribution_scope():
        from zebra_day.library_migration import inventory
        report = inventory(ZebraDayClient.from_context(), lab)
    if get_context().json_mode:
        ccyo_out.emit_json(report)
    else:
        for name, route in report["routes"].items():
            ccyo_out.bullet(f"{name} → {route['source']} · {route['status']}")
        for row in report["printers"]:
            ccyo_out.bullet(f"{row['printer']} · default {row['default'] or 'Unassigned'}")


@template_app.command("import-existing")
def import_existing(lab: str = typer.Option(..., "--lab"),
                    source: Path = typer.Option(..., "--file", exists=True, dir_okay=False)) -> None:
    """Import one reviewed migration JSON document as an inactive private version."""
    from zebra_day.library_migration import ImportSource, import_source
    with cli_attribution_scope():
        result = import_source(ZebraDayClient.from_context(), lab,
                               ImportSource.model_validate_json(source.read_bytes()))
    if get_context().json_mode:
        ccyo_out.emit_json(result)
    else:
        ccyo_out.success(f"Saved private version {result['id']}. Activation is separate.")


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    _ = spec
    register_group_commands(
        registry,
        "template",
        "Template operations",
        [
            ("public", public_templates, REQUIRED_JSON),
            ("import-public", import_label, REQUIRED_MUTATING_JSON),
            ("activate", activate, REQUIRED_MUTATING_JSON),
            ("migration", migration, REQUIRED_JSON),
            ("import-existing", import_existing, REQUIRED_MUTATING),
            ("library", library, REQUIRED_JSON),
            ("list", list_templates, REQUIRED_JSON),
            ("show", show, REQUIRED_JSON),
            ("save", save, REQUIRED_MUTATING),
            ("delete", delete, REQUIRED_MUTATING_INTERACTIVE),
            ("preview", preview, REQUIRED_JSON),
        ],
    )
