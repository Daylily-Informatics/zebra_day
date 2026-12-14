"""Run the packaged editor in Chromium using only intercepted local resources."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, expect

SCRIPTS = Path(__file__).resolve().parents[1] / "zebra_day" / "static" / "js"


def test_edit_copy_and_zpl_preserve_literal_label_content(page: Page):
    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/templates":
            route.fulfill(
                content_type="text/html",
                body="""
                <div id="studio" data-screen="templates"><div id="page"></div></div>
                <div id="zd-error"></div><div id="zd-status"></div>
                <dialog id="zd-dialog"><form id="dialog-form" method="dialog"></form></dialog>
                <script type="module">
                    import {state} from "/workbench.js"
                    import {labels} from "/designer.js"
                    state.lab={code:"lab", rights:["design"], library:"versioned"}
                    await labels()
                </script>""",
            )
        elif path in {"/workbench.js", "/designer.js"}:
            route.fulfill(content_type="text/javascript", path=SCRIPTS / path[1:])
        elif path == "/api/v1/fleet/lab/labels":
            route.fulfill(json={"public": {}, "designs": [], "review": [], "existing": []})
        elif path == "/api/v1/fleet/lab/preview":
            route.fulfill(json={"source": "^XA\n^FD{sample}^FS\n^XZ"})
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("https://zebra.invalid/templates")
    page.get_by_role("button", name="New design").click()
    name = 'Panel "A" & <small>B</small>'
    page.locator("#name").fill(name)
    page.locator("#name").blur()
    page.get_by_role("button", name="Text", exact=True).click()
    page.locator("#prop-text").fill("Run {sample}")
    page.locator("#prop-text").blur()
    sample = "<b>R&D</b>"
    page.locator("#data-sample").fill(sample)
    page.locator("#data-sample").blur()
    expect(page.locator("#stage svg text")).to_have_text("Run " + sample)
    expect(page.locator("#stage svg b")).to_have_count(0)
    page.get_by_role("button", name="Copy to size").click()
    expect(page.locator("#newName")).to_have_value(name + " copy")
    page.get_by_role("button", name="Copy", exact=True).click()
    expect(page.locator("h1")).to_have_text(name + " copy")
    expect(page.locator("h1 small")).to_have_count(0)
    page.get_by_role("button", name="ZPL source").click()
    page.get_by_role("button", name="Edit source").click()
    source = "^XA\n^FD{sample} " + sample + "^FS\n^XZ"
    page.locator("#source").fill(source)
    page.get_by_role("button", name="Copy to size").click()
    page.get_by_role("button", name="Copy", exact=True).click()
    expect(page.locator("#source")).to_have_value(source)
    expect(page.locator("#data-sample")).to_have_value(sample)
