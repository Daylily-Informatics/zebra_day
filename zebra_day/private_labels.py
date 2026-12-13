"""Render one square label in memory for a download or a physical Zebra printer."""

from io import BytesIO
from typing import Literal

from barcode.codex import Code128
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field


class LabelLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=512)
    emphasis: bool = False
    gap_before: bool = False


class SquareLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: Literal["2x2", "2x1"] = "2x2"
    barcode: str | None = Field(default=None, min_length=1, max_length=60, pattern=r"^[ -~]+$")
    lines: list[LabelLine] = Field(min_length=1, max_length=12)


def _wrap(text, font, width):
    """Prefer word breaks but allow a long unbroken identifier to occupy multiple lines."""
    pending = " ".join(text.split())
    while pending:
        end = len(pending)
        while end and font.getlength(pending[:end]) > width:
            end -= 1
        if not end:
            raise ValueError("A character cannot fit this label.")
        if end < len(pending):
            space = pending.rfind(" ", 0, end + 1)
            if space > 0:
                end = space
        yield pending[:end]
        pending = pending[end:].lstrip()


def square_image(label: SquareLabel, dpi: float) -> Image.Image:
    across, high = round(2 * dpi), round(dpi if label.size == "2x1" else 2 * dpi)
    margin = round(dpi * (0.06 if label.size == "2x1" else 0.10))
    width = across - 2 * margin
    image = Image.new("1", (across, high), 1)
    draw = ImageDraw.Draw(image)
    start = margin
    if label.barcode is not None:
        modules = Code128(label.barcode).build()[0]
        # Code 128 requires a quiet zone of ten modules at both ends.
        module = across // (len(modules) + 20)
        if module < 1:
            raise ValueError("The barcode does not fit this label.")
        left = (across - module * len(modules)) // 2
        bottom = start + round(dpi * (0.25 if label.size == "2x1" else 0.37))
        for i, bit in enumerate(modules):
            if bit == "1":
                draw.rectangle(
                    (left + i * module, start, left + (i + 1) * module - 1, bottom), fill=0
                )
        start = bottom + round(dpi * 0.06)

    for height in range(round(dpi * 0.12), round(dpi * 0.058) - 1, -1):
        rows, y = [], start
        fonts = {
            bold: ImageFont.truetype(
                "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", height + (2 if bold else 0)
            )
            for bold in (False, True)
        }
        for line in label.lines:
            if line.gap_before:
                y += round(dpi * 0.08)
            font = fonts[line.emphasis]
            ascent, descent = font.getmetrics()
            for part in _wrap(line.text, font, width):
                rows.append((y, part, font))
                y += ascent + descent + 2
        if y <= high - margin:
            for y, text, font in rows:
                draw.text((margin, y), text, font=font, fill=0)
            return image
    raise ValueError("These fields cannot fit legibly on one two-inch label.")


def download(image: Image.Image, fmt: Literal["png", "pdf"], dpi: int) -> bytes:
    out = BytesIO()
    if fmt == "pdf":
        # A palette image is losslessly encoded by Pillow's PDF writer.
        image.convert("P").save(out, format="PDF", resolution=dpi)
    else:
        image.save(out, format="PNG", dpi=(dpi, dpi))
    return out.getvalue()


def raster_zpl(image: Image.Image, *, tracking: str | None = None) -> str:
    # Each set bit in ^GFA means ink. Pillow stores black as zero.
    dots = ImageOps.invert(image.convert("L")).convert("1").tobytes()
    stride = (image.width + 7) // 8
    # Indexed media uses the printer's registered top of form and calibrated dimensions.
    indexed = tracking in {"GAP/NOTCH", "WEB", "MARK", "BLACK MARK"}
    geometry = "" if indexed else f"^PW{image.width}^LL{image.height}"
    return (
        f"^XA{geometry}^LH0,0^FO0,0^GFA,{len(dots)},{len(dots)},{stride},{dots.hex().upper()}^FS^XZ"
    )
