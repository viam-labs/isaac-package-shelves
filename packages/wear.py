"""Make packages look handled: damaged shipping labels, other stickers, tape, grime, marks.

Every function returns an RGBA PIL image; transparency is real (alpha), so a torn label
shows the carton behind it and tape shows the label under it. All randomness comes from
the rng passed in, so a restock seed reproduces the same mess.

The degradation applied to a shipping label is returned as a dict and goes into the
manifest: a reader's success rate means little unless we know how damaged each label was.

Classes the vision datasets use:
  shipping_label - the label that says who the package is for (possibly damaged)
  other_label    - anything else printed and stuck on: handling stickers, inventory
                   barcodes, packing-list pouches, an old label marked VOID
Tape, grime and handwriting are not labels; they are what makes the labels hard to see.
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import zxingcpp
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
FONTS = HERE / "fonts"
DPI = 300


def _font(bold: bool, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / ("LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf")), px)


def _fit(d, text, bold, max_w, px):
    """The largest font no bigger than px that fits text into max_w."""
    while px > 12 and d.textlength(text, font=_font(bold, px)) > max_w:
        px -= 4
    return _font(bold, px)


def transparent(size=(8, 8)) -> Image.Image:
    return Image.new("RGBA", size, (0, 0, 0, 0))


# ---------------------------------------------------------------------------
# damage to a shipping label
# ---------------------------------------------------------------------------

def _blob_mask(rng: random.Random, w: int, h: int, n: int, rmin: float, rmax: float) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    for _ in range(n):
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.uniform(rmin, rmax) * min(w, h)
        pts = [(cx + r * rng.uniform(0.6, 1.2) * math.cos(a), cy + r * rng.uniform(0.6, 1.2) * math.sin(a))
               for a in np.linspace(0, 2 * math.pi, 14, endpoint=False)]
        d.polygon(pts, fill=rng.randint(60, 200))
    return m.filter(ImageFilter.GaussianBlur(min(w, h) * 0.02))


def _tear(rng: random.Random, alpha: Image.Image, scale: float = 1.0) -> Tuple[Image.Image, float]:
    """Cut a ragged piece off a corner or an edge. Returns the new alpha and the fraction
    of the label removed."""
    w, h = alpha.size
    cut = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(cut)
    edge = rng.choice(["corner", "corner", "edge"])
    if edge == "corner":
        cx, cy = rng.choice([(0, 0), (w, 0), (0, h), (w, h)])
        rx, ry = min(0.7, rng.uniform(0.12, 0.4) * scale) * w, min(0.6, rng.uniform(0.08, 0.3) * scale) * h
        sx, sy = (1 if cx == 0 else -1), (1 if cy == 0 else -1)
        pts = [(cx, cy), (cx + sx * rx, cy)]
        steps = 12
        for i in range(1, steps):
            t = i / steps
            pts.append((cx + sx * rx * (1 - t) + rng.uniform(-0.03, 0.03) * w,
                        cy + sy * ry * t + rng.uniform(-0.03, 0.03) * h))
        pts.append((cx, cy + sy * ry))
    else:
        side = rng.choice(["top", "bottom", "left", "right"])
        depth = min(0.4, rng.uniform(0.05, 0.2) * scale)
        a, b = sorted(rng.uniform(0, 1) for _ in range(2))
        b = max(b, a + 0.25)
        if side in ("top", "bottom"):
            y0 = 0 if side == "top" else h
            sy = 1 if side == "top" else -1
            pts = [(a * w, y0)] + [(x * w, y0 + sy * depth * h * rng.uniform(0.5, 1.3))
                                   for x in np.linspace(a, min(b, 1), 10)] + [(min(b, 1) * w, y0)]
        else:
            x0 = 0 if side == "left" else w
            sx = 1 if side == "left" else -1
            pts = [(x0, a * h)] + [(x0 + sx * depth * w * rng.uniform(0.5, 1.3), y * h)
                                   for y in np.linspace(a, min(b, 1), 10)] + [(x0, min(b, 1) * h)]
    d.polygon(pts, fill=255)
    before = np.asarray(alpha, dtype=np.float32).sum()
    out = ImageChops.subtract(alpha, cut)
    after = np.asarray(out, dtype=np.float32).sum()
    return out, float(1 - after / max(before, 1))


def degrade_label(img: Image.Image, rng: random.Random, level: float) -> Tuple[Image.Image, Dict]:
    """Wear a clean label. level 0 = pristine, 1 = barely legible. Returns RGBA + a record."""
    rec: Dict = {"level": round(level, 3)}
    rgb = img.convert("RGB")
    w, h = rgb.size
    arr = np.asarray(rgb, dtype=np.float32) / 255.0

    # thermal fade / low contrast: pull ink towards paper
    fade = rng.uniform(0.2, 0.8) * level
    if fade > 0.02:
        arr = 1 - (1 - arr) * (1 - fade)
        rec["fade"] = round(fade, 2)
    # Paper is never white. Every label gets a paper tone (thermal stock is cream to grey);
    # wear yellows it further and sometimes casts it (faded pink/blue thermal, sun-bleached).
    tone = np.array([rng.uniform(0.84, 0.94), rng.uniform(0.81, 0.91), rng.uniform(0.70, 0.86)])
    tone *= np.array([1.0, 1.0 - rng.uniform(0, 0.06) * level, 1.0 - rng.uniform(0, 0.16) * level])
    if rng.random() < 0.35 * level:
        cast = rng.choice([(1.0, 0.9, 0.93), (0.9, 0.95, 1.0), (1.0, 0.97, 0.85), (0.92, 0.92, 0.92)])
        tone *= np.array(cast)
        rec["cast"] = cast
    arr = arr * tone
    rec["paper"] = [round(float(v), 2) for v in tone]
    # handling grime: a soft, uneven darkening over the whole label (hands, other boxes)
    mott = np.asarray(Image.effect_noise((max(8, w // 40), max(8, h // 40)), 64)
                      .resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(w / 30)),
                      dtype=np.float32)[..., None] / 255.0
    arr = arr * (1 - (0.06 + 0.16 * level) * (1 - mott))
    # dirt and coffee rings
    if rng.random() < 0.3 + 0.7 * level:
        m = np.asarray(_blob_mask(rng, w, h, rng.randint(1, 3 + int(5 * level)), 0.05, 0.35),
                       dtype=np.float32)[..., None] / 255.0
        stain = np.array(rng.choice([(0.55, 0.42, 0.28), (0.25, 0.23, 0.2), (0.6, 0.55, 0.4), (0.45, 0.3, 0.15)]))
        k = rng.uniform(0.4, 1.0) * level
        arr = arr * (1 - m * k) + stain * m * k
        rec["stains"] = True
    # creases: a darker line with a light edge
    if rng.random() < 0.6 * level + 0.1:
        rgbimg = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8))
        d = ImageDraw.Draw(rgbimg, "RGBA")
        for _ in range(rng.randint(1, 3)):
            x0, y0 = rng.uniform(0, w), rng.uniform(0, h)
            ang = rng.uniform(0, math.pi)
            L = max(w, h)
            x1, y1 = x0 + L * math.cos(ang), y0 + L * math.sin(ang)
            x0, y0 = x0 - L * math.cos(ang), y0 - L * math.sin(ang)
            d.line([(x0, y0), (x1, y1)], fill=(0, 0, 0, int(110 * level + 30)), width=max(3, w // 200))
            d.line([(x0 + 4, y0 + 4), (x1 + 4, y1 + 4)], fill=(255, 255, 255, 110), width=max(3, w // 250))
            # wrinkle shading on one side of the fold
            band = Image.new("L", (w, h), 0)
            ImageDraw.Draw(band).line([(x0, y0), (x1, y1)], fill=int(90 * level), width=max(20, w // 15))
            band = band.filter(ImageFilter.GaussianBlur(w / 60))
            rgbimg = Image.composite(Image.new("RGB", (w, h), (40, 40, 40)), rgbimg, band)
            d = ImageDraw.Draw(rgbimg, "RGBA")
        arr = np.asarray(rgbimg, dtype=np.float32) / 255.0
        rec["creases"] = True
    out = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8))
    d = ImageDraw.Draw(out, "RGBA")
    # pen scribble / strike through part of the address
    if rng.random() < 0.55 * level:
        y = rng.uniform(0.3, 0.6) * h
        pts = [(x, y + rng.uniform(-0.02, 0.02) * h) for x in np.linspace(0.1 * w, rng.uniform(0.4, 0.9) * w, 14)]
        d.line(pts, fill=rng.choice([(20, 30, 120, 220), (10, 10, 10, 220), (160, 20, 20, 220)]), width=max(4, w // 120))
        rec["scribble"] = True
    # mailroom marks: a highlighter swipe, a marker tick or circled number, a smudged thumb
    if rng.random() < 0.5 * level + 0.1:
        y = rng.uniform(0.25, 0.7) * h
        col = rng.choice([(250, 235, 60, 90), (120, 230, 120, 80), (250, 140, 190, 80), (120, 200, 250, 80)])
        d.rectangle([rng.uniform(0.02, 0.2) * w, y, rng.uniform(0.5, 0.95) * w, y + rng.uniform(0.04, 0.08) * h], fill=col)
        rec["highlighter"] = True
    if rng.random() < 0.5 * level + 0.1:
        ink = rng.choice([(10, 10, 10, 230), (20, 40, 150, 230), (170, 20, 20, 230), (20, 110, 40, 230)])
        cx, cy, r = rng.uniform(0.6, 0.9) * w, rng.uniform(0.15, 0.85) * h, rng.uniform(0.05, 0.1) * w
        if rng.random() < 0.5:
            d.ellipse([cx - r, cy - r * 0.8, cx + r, cy + r * 0.8], outline=ink, width=max(5, w // 90))
            d.text((cx - r * 0.4, cy - r * 0.5), str(rng.randint(1, 99)), fill=ink)
        else:
            d.line([(cx - r, cy), (cx - r * 0.3, cy + r * 0.7), (cx + r, cy - r)], fill=ink, width=max(6, w // 80))
        rec["marker"] = True
    if rng.random() < 0.4 * level:
        m = _blob_mask(rng, w, h, 1, 0.04, 0.09).filter(ImageFilter.GaussianBlur(w / 80))
        out = Image.composite(Image.new("RGB", (w, h), (70, 62, 55)), out,
                              m.point(lambda v: int(v * rng.uniform(0.25, 0.45))))
        d = ImageDraw.Draw(out, "RGBA")
        rec["thumb"] = True
    # ink smear / missing print band (thermal head fault)
    if rng.random() < 0.3 * level:
        x = rng.uniform(0.1, 0.9) * w
        d.rectangle([x, 0, x + rng.uniform(0.005, 0.03) * w, h], fill=(255, 255, 255, 230))
        rec["print_gap"] = True
    # water damage: ink bleeds and the paper bubbles in a patch
    if rng.random() < 0.4 * level:
        m = _blob_mask(rng, w, h, 1, 0.15, 0.35)
        out = Image.composite(out.filter(ImageFilter.GaussianBlur(w / 150)), out, m)
        d = ImageDraw.Draw(out, "RGBA")
        rec["water_damage"] = True
    alpha = Image.new("L", (w, h), 255)
    torn = 0.0
    for _ in range(1 + int(rng.random() < level)):
        if rng.random() < 0.2 + 0.7 * level:
            alpha, frac = _tear(rng, alpha, scale=0.5 + level)
            torn = 1 - (1 - torn) * (1 - frac)
    if torn:
        rec["torn_fraction"] = round(torn, 3)
    # a little blur from wear
    if level > 0.5 and rng.random() < 0.5:
        out = out.filter(ImageFilter.GaussianBlur(w / 1200 * level))
        rec["blur"] = True
    out.putalpha(alpha)
    return out, rec


# ---------------------------------------------------------------------------
# other labels (class: other_label)
# ---------------------------------------------------------------------------

def _rounded(size, fill, radius, outline=None, width=0) -> Image.Image:
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius, fill=fill,
                                         outline=outline, width=width)
    return im


def sticker(rng: random.Random, kind: str | None = None) -> Tuple[Image.Image, str]:
    """A non-shipping label. Returns (RGBA image, kind)."""
    kind = kind or rng.choice(["fragile", "this_side_up", "handle_with_care", "do_not_stack",
                               "inventory", "packing_list", "void_label", "priority"])
    if kind == "fragile":
        im = _rounded((900, 420), (215, 30, 35, 255), 30)
        d = ImageDraw.Draw(im)
        d.text((50, 50), "FRAGILE", font=_fit(d, "FRAGILE", True, 800, 210), fill="white")
        d.text((60, 300), "HANDLE WITH CARE", font=_fit(d, "HANDLE WITH CARE", True, 780, 70), fill="white")
    elif kind == "this_side_up":
        im = _rounded((520, 640), (250, 250, 245, 255), 20, outline=(20, 20, 20, 255), width=10)
        d = ImageDraw.Draw(im)
        for x in (140, 380):
            d.polygon([(x, 90), (x - 90, 260), (x - 35, 260), (x - 35, 420), (x + 35, 420), (x + 35, 260), (x + 90, 260)], fill="black")
        d.text((40, 470), "THIS SIDE UP", font=_fit(d, "THIS SIDE UP", True, 440, 64), fill="black")
    elif kind == "handle_with_care":
        im = _rounded((600, 600), (255, 210, 40, 255), 24)
        d = ImageDraw.Draw(im)
        d.polygon([(200, 120), (400, 120), (360, 330), (240, 330)], outline="black", width=14)
        d.line([(300, 330), (300, 460)], fill="black", width=14)
        d.line([(220, 460), (380, 460)], fill="black", width=14)
        d.text((40, 500), "HANDLE WITH CARE", font=_fit(d, "HANDLE WITH CARE", True, 520, 54), fill="black")
    elif kind == "do_not_stack":
        im = _rounded((700, 300), (255, 255, 255, 255), 16, outline=(200, 20, 20, 255), width=16)
        d = ImageDraw.Draw(im)
        d.text((40, 90), "DO NOT STACK", font=_fit(d, "DO NOT STACK", True, 620, 100), fill=(200, 20, 20))
    elif kind == "inventory":
        im = _rounded((900, 360), (255, 255, 255, 255), 10)
        code = "".join(rng.choice("0123456789ABCDEF") for _ in range(12))
        bc = np.asarray(zxingcpp.create_barcode(code, zxingcpp.BarcodeFormat.Code128).to_image(scale=3))
        bci = Image.fromarray(bc).convert("RGBA").resize((800, 180))
        im.paste(bci, (50, 40))
        ImageDraw.Draw(im).text((50, 250), f"ASSET {code}", font=_font(False, 60), fill="black")
    elif kind == "packing_list":
        im = _rounded((1000, 700), (240, 240, 235, 170), 14, outline=(180, 180, 180, 220), width=8)
        d = ImageDraw.Draw(im)
        d.text((80, 260), "PACKING LIST", font=_font(True, 120), fill=(180, 20, 20, 230))
        d.text((240, 400), "ENCLOSED", font=_font(True, 100), fill=(180, 20, 20, 230))
    elif kind == "priority":
        im = _rounded((800, 280), (20, 60, 160, 255), 20)
        d = ImageDraw.Draw(im)
        d.text((40, 50), "PRIORITY", font=_fit(d, "PRIORITY", True, 720, 160), fill="white")
    else:  # void_label: an old shipping label, crossed out
        im = _rounded((900, 600), (250, 248, 240, 255), 6)
        d = ImageDraw.Draw(im)
        d.text((40, 30), "SHIP TO:", font=_font(True, 50), fill="black")
        d.text((40, 100), rng.choice(["MARGOT HALE", "D. OKONKWO", "STEVEN PRATT", "R. VASQUEZ"]),
               font=_font(True, 90), fill="black")
        d.text((40, 220), "1200 INDUSTRIAL PKWY", font=_font(False, 55), fill="black")
        bc = np.asarray(zxingcpp.create_barcode("VOID" + str(rng.randint(10**8, 10**9)), zxingcpp.BarcodeFormat.Code128).to_image(scale=3))
        im.paste(Image.fromarray(bc).convert("RGBA").resize((820, 150)), (40, 320))
        d.line([(0, 0), (900, 600)], fill=(10, 10, 10, 255), width=26)
        d.line([(0, 600), (900, 0)], fill=(10, 10, 10, 255), width=26)
        d.text((260, 480), "VOID", font=_font(True, 110), fill=(200, 20, 20))
    # stickers wear too
    w, h = im.size
    if rng.random() < 0.4:
        a = im.getchannel("A")
        a, _ = _tear(rng, a)
        im.putalpha(a)
    if rng.random() < 0.5:
        m = np.asarray(_blob_mask(rng, w, h, rng.randint(1, 3), 0.05, 0.2), dtype=np.float32)[..., None] / 255.0
        arr = np.asarray(im, dtype=np.float32)
        arr[..., :3] = arr[..., :3] * (1 - 0.4 * m) + np.array([90, 75, 55]) * 0.4 * m
        im = Image.fromarray(arr.astype(np.uint8), "RGBA")
    return im, kind


# ---------------------------------------------------------------------------
# tape, grime, handwriting (not labels)
# ---------------------------------------------------------------------------

def tape(rng: random.Random, length_px: int = 2400, width_px: int = 300) -> Image.Image:
    """A strip of packing tape: clear (mostly transparent, glossy streaks) or brown."""
    kind = rng.choice(["clear", "clear", "brown", "printed"])
    if kind == "brown":
        base = (176, 132, 82, 225)
    elif kind == "printed":
        base = (205, 165, 110, 230)
    else:
        base = (235, 235, 230, 55)
    im = Image.new("RGBA", (length_px, width_px), base)
    d = ImageDraw.Draw(im)
    for _ in range(rng.randint(4, 12)):  # streaks / wrinkles
        y = rng.uniform(0, width_px)
        d.line([(0, y), (length_px, y + rng.uniform(-20, 20))], fill=(255, 255, 255, rng.randint(25, 70)), width=rng.randint(2, 8))
    if kind == "printed":
        for x in range(60, length_px, 700):
            d.text((x, width_px * 0.25), "FRAGILE  ", font=_font(True, int(width_px * 0.45)), fill=(150, 20, 20, 230))
    # ragged torn ends
    a = im.getchannel("A")
    cut = Image.new("L", im.size, 0)
    dc = ImageDraw.Draw(cut)
    for x0 in (0, length_px):
        pts = [(x0, 0)] + [(x0 + (1 if x0 == 0 else -1) * rng.uniform(0, 25), y) for y in np.linspace(0, width_px, 9)] + [(x0, width_px)]
        dc.polygon(pts, fill=255)
    im.putalpha(ImageChops.subtract(a, cut))
    return im


def grime(rng: random.Random, size=(1024, 1024), level: float = 0.5) -> Image.Image:
    """Scuffs, dust and stains to lay over a box face."""
    w, h = size
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    if level <= 0.02:
        return im
    arr = np.zeros((h, w, 4), dtype=np.float32)
    m = np.asarray(_blob_mask(rng, w, h, rng.randint(2, 8), 0.04, 0.3), dtype=np.float32) / 255.0
    col = np.array(rng.choice([(70, 55, 40), (40, 38, 36), (110, 95, 70)]), dtype=np.float32)
    arr[..., :3] = col
    arr[..., 3] = m * 200 * level
    # scuff streaks
    im = Image.fromarray(arr.astype(np.uint8), "RGBA")
    d = ImageDraw.Draw(im)
    for _ in range(int(rng.randint(2, 10) * level)):
        x0, y0 = rng.uniform(0, w), rng.uniform(0, h)
        d.line([(x0, y0), (x0 + rng.uniform(-300, 300), y0 + rng.uniform(-60, 60))],
               fill=(60, 50, 40, rng.randint(40, 110)), width=rng.randint(3, 14))
    return im.filter(ImageFilter.GaussianBlur(1.2))


def handwriting(rng: random.Random, size=(1024, 512)) -> Image.Image:
    """Marker notes on a box: room numbers, arrows, initials, a phone number."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    color = rng.choice([(15, 15, 15, 235), (20, 40, 150, 235), (170, 20, 20, 235)])
    text = rng.choice(["RM 214", "#3", "KEEP DRY", "B. OK", "x4471", "->", "2 of 3", "LAB", "RETURN?", "OPS"])
    f = _font(True, rng.randint(110, 200))
    tmp = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(tmp).text((rng.uniform(20, 200), rng.uniform(20, 200)), text, font=f, fill=color)
    tmp = tmp.rotate(rng.uniform(-18, 18), resample=Image.BICUBIC)
    im = Image.alpha_composite(im, tmp)
    if rng.random() < 0.5:
        d = ImageDraw.Draw(im)
        pts = [(rng.uniform(0, size[0]), rng.uniform(0, size[1])) for _ in range(5)]
        d.line(pts, fill=color, width=rng.randint(8, 16), joint="curve")
    return im


def alpha_bbox_uv(img: Image.Image) -> List[float] | None:
    """The visible part of an RGBA texture as [u0, v0, u1, v1] in 0..1 (v up, as the
    decal's st coordinates run). None if nothing is visible."""
    a = np.asarray(img.getchannel("A"))
    ys, xs = np.nonzero(a > 40)
    if len(xs) == 0:
        return None
    h, w = a.shape
    return [xs.min() / w, 1 - (ys.max() + 1) / h, (xs.max() + 1) / w, 1 - ys.min() / h]
