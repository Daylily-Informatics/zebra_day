"""Printable recovery cards built from the lab's saved printer records."""

from __future__ import annotations

from importlib.resources import files
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import KeepInFrame, Paragraph, Spacer, Table, TableStyle

_ACCENT = colors.HexColor("#185E58")
_INK = colors.HexColor("#182B35")
_MUTED = colors.HexColor("#53616A")
_RULE = colors.HexColor("#CDD7D6")
_WIDTH = 532

_FONTS = files("reportlab").joinpath("fonts")
pdfmetrics.registerFont(TTFont("CardSans", str(_FONTS.joinpath("Vera.ttf"))))
pdfmetrics.registerFont(TTFont("CardSansBold", str(_FONTS.joinpath("VeraBd.ttf"))))
pdfmetrics.registerFontFamily("CardSans", normal="CardSans", bold="CardSansBold")


def _text(value, unknown="Unreported"):
    return escape(str(value)) if value is not None and value != "" else unknown


def _paragraph(text, size=10.5, *, bold=False, color=_INK):
    style = ParagraphStyle(
        "card",
        fontName="CardSansBold" if bold else "CardSans",
        fontSize=size,
        leading=size * 1.28,
        textColor=color,
        splitLongWords=1,
    )
    return Paragraph(text, style)


def _facts(rows, widths):
    table = Table(rows, colWidths=widths, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _qr(url):
    code = QrCodeWidget(url)
    x0, y0, x1, y1 = code.getBounds()
    width = 76
    drawing = Drawing(width, width, transform=[width / (x1 - x0), 0, 0, width / (y1 - y0), 0, 0])
    drawing.add(code)
    return drawing


def _value_with_unit(value, unit):
    return f"{_text(value)} {unit}" if value is not None else "Unreported"


def _card_content(printer, snapshot, url):
    manifest = printer.device_manifest or {}
    media = manifest.get("loaded_media") or {}
    identity = manifest.get("hardware") or {}
    interfaces = (manifest.get("network") or {}).get("interface_macs") or {}
    header = [
        _paragraph(f"{_text(printer.lab)}  /  ZEBRA DAY", 9, color=_ACCENT),
        Spacer(1, 8),
        _paragraph(_text(printer.printer_name or printer.euid), 25, bold=True),
        _paragraph("Printer recovery and label loading", 12),
    ]
    story = [_facts([[header, _qr(url)]], [_WIDTH - 78, 78]), Spacer(1, 9)]
    cells = [
        ("Chassis model", _text(printer.model)),
        ("Physical serial", _text(printer.serial)),
        ("Zebra Day printer ID", _text(printer.euid)),
        ("Registered address", _text(printer.ip_address)),
        ("Saved configuration", _text(snapshot, "None saved")),
        ("Registration", _text(printer.status)),
    ]

    def fact(label, value):
        return [_paragraph(label, 8.5, color=_MUTED), _paragraph(value, 11, bold=True)]

    story.append(
        _facts([[fact(k, v) for k, v in cells[i : i + 3]] for i in (0, 3)], [178, 177, 177])
    )
    macs = ", ".join(f"{_text(k)} {_text(v)}" for k, v in sorted(interfaces.items()))
    story.extend(
        [
            _paragraph("Interface MACs  " + (macs or "Unreported"), 9.5),
            Spacer(1, 13),
            _paragraph("What this printer reported", 15, bold=True, color=_ACCENT),
        ]
    )
    if media.get("observed_at"):
        story.append(
            _paragraph("Last media reading  " + _text(media["observed_at"]), 9, color=_MUTED)
        )
        sensor = " / ".join(_text(v) for v in (media.get("sensor"), media.get("sensor_type")) if v)
        length = " / ".join(
            (
                _value_with_unit(media.get("reported_length_mm"), "mm"),
                _value_with_unit(media.get("reported_length_dots"), "dots"),
            )
        )
        density = " / ".join(
            (
                _value_with_unit(identity.get("dots_per_mm"), "dots/mm"),
                _value_with_unit(identity.get("dpi"), "dpi"),
            )
        )
        fields = [
            ("Label length along feed", length),
            (
                "Configured print width",
                _value_with_unit(media.get("configured_print_width_dots"), "dots"),
            ),
            ("Printhead density", density),
            ("Media tracking", _text(media.get("tracking"))),
            ("Sensor selection", sensor or "Unreported"),
            ("Print method", _text(media.get("thermal_method"))),
            ("On head close", _text(media.get("head_close_action"))),
        ]
        story.append(
            _facts(
                [
                    [_paragraph(k, 9.5, color=_MUTED), _paragraph(v, 10, bold=True)]
                    for k, v in fields
                ],
                [183, 349],
            )
        )
    else:
        story.append(
            _paragraph(
                "No media observation has been saved. Open the printer while it is reachable to read its settings."
            )
        )
    story.extend(
        [
            Spacer(1, 13),
            _paragraph("Load labels", 15, bold=True, color=_ACCENT),
            _paragraph(
                "Load the labels and any required ribbon. Align the guides and sensor, then close the head. If a single feed positions the next label correctly, resume printing. If it skips, choose <b>Calibrate loaded labels</b>. Once the printer is ready, choose <b>Read printer</b>."
            ),
            Spacer(1, 12),
            _paragraph("After a reset or loss of network", 15, bold=True, color=_ACCENT),
        ]
    )
    for number, step in enumerate(
        (
            "Match the case serial. Connect the approved Ethernet port or restore Wi-Fi locally using the panel or an authorized USB setup station.",
            "Read the address from the panel or network report. For DHCP, the site network owner can reserve the routed address for the active interface MAC.",
            "Open the lab in Zebra Day. If the address changed, scan the routed subnet and find this serial and its issued printer ID. Refer a conflicting registration to the fleet owner.",
            "Select the saved configuration and <b>Compare with printer</b>. Choose <b>Restore saved settings</b> when ready. Align the loaded labels and advance one label.",
        ),
        1,
    ):
        story.extend([Spacer(1, 3), _paragraph(f"<b>{number}.</b>  {step}", 10)])
    return story


def recovery_cards_pdf(records, printer_url):
    """Render one US Letter page per record, with an offline-readable recovery checklist."""
    output = BytesIO()
    canvas = Canvas(output, pagesize=letter, pageCompression=1)
    canvas.setTitle("Zebra Day printer recovery cards")
    canvas.setAuthor("Zebra Day")
    for page, (printer, snapshot) in enumerate(records, 1):
        url = printer_url(printer)
        canvas.setFillColor(_ACCENT)
        canvas.rect(0, 781, 612, 11, stroke=0, fill=1)
        content = KeepInFrame(_WIDTH, 681, _card_content(printer, snapshot, url), mode="shrink")
        _, height = content.wrapOn(canvas, _WIDTH, 681)
        content.drawOn(canvas, 40, 757 - height)
        canvas.setStrokeColor(_RULE)
        canvas.line(40, 65, 572, 65)
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(_ACCENT)
        canvas.drawString(40, 45, "Open saved printer record")
        canvas.linkURL(url, (38, 40, 155, 58), relative=0)
        canvas.setFillColor(_MUTED)
        canvas.drawRightString(572, 45, f"{page} / {len(records)}")
        canvas.showPage()
    canvas.save()
    return output.getvalue()
