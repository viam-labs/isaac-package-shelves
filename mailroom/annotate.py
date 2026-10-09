"""The mailroom-view overlay: the frame the tree last used, with what it found and read.

Drawn by the service onto the very frame the detections and reads came from, so boxes line
up; served as a normal Viam camera (mailroom-view), so the Viam app's Control tab and the
web app show it live. Nothing is added after the fact.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).resolve().parent.parent / "packages" / "fonts"
COLORS = {"package": (255, 210, 40), "label": (60, 220, 90), "label_hidden": (160, 160, 160),
          "ocr": (70, 200, 255), "barcode": (255, 120, 40), "known": (150, 150, 255)}


def _font(px: int, bold: bool = False):
    try:
        return ImageFont.truetype(str(FONTS / ("LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf")), px)
    except OSError:
        return ImageFont.load_default()


def render(image: Image.Image, header: List[str], marks: List[Dict], footer: str = "",
           footer_color=(255, 255, 255)) -> Image.Image:
    """`marks`: {box: [x0, y0, x1, y1], text, kind}. Header lines go in a bar at the top,
    the footer (the outcome) in a bar at the bottom."""
    im = image.convert("RGB").copy()
    d = ImageDraw.Draw(im, "RGBA")
    w, h = im.size
    small, big = _font(max(14, h // 45)), _font(max(18, h // 32), bold=True)
    for m in marks:
        x0, y0, x1, y1 = m["box"]
        col = COLORS.get(m.get("kind", ""), (255, 255, 255))
        d.rectangle([x0, y0, x1, y1], outline=col + (255,), width=3)
        t = m.get("text", "")
        if t:
            tw = d.textlength(t, font=small)
            ty = y0 - small.size - 6 if y0 > small.size + 8 else y1 + 2
            d.rectangle([x0, ty, x0 + tw + 8, ty + small.size + 4], fill=(0, 0, 0, 170))
            d.text((x0 + 4, ty + 1), t, font=small, fill=col)
    if header:
        bar = big.size + 10 + (small.size + 4) * (len(header) - 1) + 8
        d.rectangle([0, 0, w, bar], fill=(0, 0, 0, 185))
        d.text((12, 6), header[0], font=big, fill=(255, 255, 255))
        for i, line in enumerate(header[1:]):
            d.text((12, 10 + big.size + i * (small.size + 4)), line, font=small, fill=(210, 210, 210))
    if footer:
        d.rectangle([0, h - big.size - 16, w, h], fill=(0, 0, 0, 185))
        d.text((12, h - big.size - 10), footer, font=big, fill=footer_color)
    return im


def stamp_age(im: Image.Image, age_s: float) -> Image.Image:
    """The frame's age, top right: a stale frame must read as stale."""
    im = im.copy()
    d = ImageDraw.Draw(im, "RGBA")
    f = _font(max(14, im.height // 45))
    t = f"frame {age_s:.0f} s old" if age_s >= 1 else "live frame"
    tw = d.textlength(t, font=f)
    d.rectangle([im.width - tw - 18, 6, im.width - 6, 10 + f.size + 4], fill=(0, 0, 0, 170))
    d.text((im.width - tw - 12, 8), t, font=f, fill=(255, 255, 255) if age_s < 10 else (255, 180, 60))
    return im


def jpeg(im: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def placeholder(text: str, size=(1280, 720)) -> Image.Image:
    im = Image.new("RGB", size, (24, 26, 30))
    d = ImageDraw.Draw(im)
    f = _font(36, bold=True)
    d.text(((size[0] - d.textlength(text, font=f)) / 2, size[1] / 2 - 20), text, font=f, fill=(200, 200, 200))
    return im
