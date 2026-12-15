"""Packaged operator material explicitly shared with Kahlo."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

from zebra_day import __version__

DOCUMENTATION_PATH = "/obs_documentation"
DOCUMENTATION_CONTRACT = "dayhoff.documentation.v1"

_GUIDES = (
    (
        "label-preview",
        "label_preview.md",
        "Choose a label and review the preview",
        "Select the intended lab and check the design and printer before dispatch.",
    ),
    (
        "print-receipts",
        "print_receipts.md",
        "Read a print receipt",
        "Find the original request and decide whether another dispatch is appropriate.",
    ),
)

_TERMS = (
    ("lab", "Lab", "The scope that determines which printers, labels and jobs you can use."),
    ("printer-euid", "Printer EUID", "The registered printer identity used to direct a job."),
    (
        "active-label-version",
        "Active label version",
        "The version of a label design selected for use in the lab.",
    ),
    ("preview", "Preview", "A rendering of the proposed label before dispatch."),
    ("request-id", "Request ID", "The caller's identifier for a single print request."),
    ("job-euid", "Job EUID", "The identifier assigned to the recorded print job."),
    (
        "dispatch-pending",
        "Dispatch pending",
        "The request is recorded and its final outcome is still unknown.",
    ),
    (
        "submitted",
        "Submitted",
        "Zebra Day completed the printer writes. Physical output still needs checking.",
    ),
    ("not-sent", "Not sent", "The request failed before a printer write began."),
    (
        "dispatch-unknown",
        "Dispatch unknown",
        "A write may have reached the printer. Inspect the output before requesting a copy.",
    ),
)


def documentation(service: str) -> dict[str, Any]:
    """Publish only these packaged guides and terms, independent of fleet state."""
    assets = files("zebra_day").joinpath("docs")
    return {
        "contract_version": DOCUMENTATION_CONTRACT,
        "service": service,
        "version": __version__,
        "documents": [
            {
                "id": slug,
                "title": title,
                "summary": summary,
                "body": assets.joinpath(filename).read_text(encoding="utf-8"),
            }
            for slug, filename, title, summary in _GUIDES
        ],
        "glossary": [
            {"id": slug, "term": term, "definition": definition}
            for slug, term, definition in _TERMS
        ],
    }
