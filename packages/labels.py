"""Shipping labels for the shelf's packages, as PNGs the sim applies as decals.

A label carries what a mailroom robot has to read: a fictional carrier block, the sender,
the recipient's name and mailstop, a Code128 tracking number, and a DataMatrix holding the
package id. The plain-text recipient is the thing a later round must read. The DataMatrix
lets that round compare reading by barcode against reading by OCR on the same package.

Carriers and senders are fictional; recipients and the site come from packages/roster.json
(for now six Viam people at headquarters; the fictional roster is roster-fictional.json).
No real carrier marks.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import zxingcpp
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONTS = HERE / "fonts"
DPI = 300

# Label stock, inches (width, height): 4x6 thermal for cartons, 4x3 for envelopes.
STOCK_IN = {"4x6": (4.0, 6.0), "4x3": (4.0, 3.0)}


def load_roster(path: Path = HERE / "roster.json") -> dict:
    return json.loads(path.read_text())


@dataclass(frozen=True)
class LabelData:
    package_id: str
    recipient_id: str
    recipient: str
    mailstop: str
    tracking: str
    carrier: str
    service: str
    sender: dict
    site: dict
    stock: str = "4x6"


def draw_label_data(rng: random.Random, roster: dict, package_id: str,
                    stock: str = "4x6") -> LabelData:
    person = rng.choice(roster["people"])
    carrier = rng.choice(roster["carriers"])
    digits = "".join(rng.choice("0123456789") for _ in range(16))
    return LabelData(
        package_id=package_id,
        recipient_id=person["id"],
        recipient=person["name"],
        mailstop=person["mailstop"],
        tracking=f"{carrier['prefix']}{digits}",
        carrier=carrier["name"],
        service=rng.choice(carrier["service"]),
        sender=rng.choice(roster["senders"]),
        site=roster["site"],
        stock=stock,
    )


def _font(name: str, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), px)


def _barcode(text: str, fmt, scale: int) -> Image.Image:
    bc = zxingcpp.create_barcode(text, fmt)
    img = np.asarray(bc.to_image(scale=scale, add_quiet_zones=True))
    return Image.fromarray(img).convert("L")


def render_label(data: LabelData) -> Image.Image:
    """The label as an RGB image at 300 dpi."""
    w_in, h_in = STOCK_IN[data.stock]
    W, H = int(w_in * DPI), int(h_in * DPI)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    m = int(0.12 * DPI)
    rule = 6
    big = data.stock == "4x6"

    # Carrier band: a big service letter block plus the carrier name.
    band_h = int((1.0 if big else 0.6) * DPI)
    d.rectangle([m, m, m + band_h, m + band_h], fill="black")
    letter = data.service[0]
    f = _font("LiberationSans-Bold.ttf", int(band_h * 0.8))
    tw = d.textlength(letter, font=f)
    d.text((m + (band_h - tw) / 2, m + band_h * 0.02), letter, font=f, fill="white")
    d.text((m + band_h + 30, m + 4), data.carrier,
           font=_font("LiberationSans-Bold.ttf", int(band_h * 0.42)), fill="black")
    d.text((m + band_h + 30, m + band_h * 0.55), data.service,
           font=_font("LiberationSans-Regular.ttf", int(band_h * 0.3)), fill="black")
    y = m + band_h + 20
    d.rectangle([m, y, W - m, y + rule], fill="black")
    y += rule + 16

    # Sender, small.
    s = data.sender
    fs = _font("LiberationSans-Regular.ttf", 34 if big else 26)
    sender_lines = (("FROM: " + s["name"], s["street"], f"{s['city']} {s['state']} {s['zip']}")
                    if big else (f"FROM: {s['name']}, {s['city']} {s['state']}",))
    for line in sender_lines:
        d.text((m, y), line, font=fs, fill="black")
        y += fs.size + 4
    y += 14 if big else 6

    # Recipient, the part that matters: name biggest, then mailstop.
    d.text((m, y), "SHIP TO:", font=_font("LiberationSans-Bold.ttf", 34 if big else 28), fill="black")
    y += 44 if big else 36
    fn = _font("LiberationSans-Bold.ttf", 92 if big else 66)
    name = data.recipient.upper()
    while d.textlength(name, font=fn) > W - 2 * m and fn.size > 40:
        fn = _font("LiberationSans-Bold.ttf", fn.size - 4)
    d.text((m, y), name, font=fn, fill="black")
    y += fn.size + 10
    fa = _font("LiberationSans-Regular.ttf", 50 if big else 36)
    site = data.site
    stop = [f"MAILSTOP {data.mailstop}"] if data.mailstop else []
    address = ((*stop, site["company"], site["street"],
                f"{site['city']} {site['state']} {site['zip']}") if big else
               ("  ·  ".join(stop + [site["company"]]),
                f"{site['street']}, {site['city']} {site['state']} {site['zip']}"))
    for line in address:
        d.text((m, y), line, font=fa, fill="black")
        y += fa.size + 6
    y += 10 if big else 2
    d.rectangle([m, y, W - m, y + rule], fill="black")
    y += rule + (20 if big else 12)

    # Codes: DataMatrix (package id) at right, Code128 (tracking) across the bottom.
    dm = _barcode(data.package_id, zxingcpp.BarcodeFormat.DataMatrix, 16 if big else 12)
    if big:
        im.paste(dm, (W - m - dm.width, y))
        d.text((m, y + 10), "PKG", font=_font("LiberationSans-Bold.ttf", 40), fill="black")
        d.text((m, y + 60), data.package_id, font=_font("LiberationMono-Regular.ttf", 48), fill="black")
        y += dm.height + 20
    code = _barcode(data.tracking, zxingcpp.BarcodeFormat.Code128, 4)
    target_w = W - 2 * m - (dm.width + 20 if not big else 0)
    ft = _font("LiberationMono-Regular.ttf", 40 if big else 30)
    bar_h = int(1.0 * DPI) if big else H - m - y - ft.size - 12
    if bar_h < 0.3 * DPI:
        raise ValueError(f"{data.package_id}: no room for the tracking barcode ({bar_h}px)")
    code = code.resize((target_w, bar_h), Image.NEAREST)
    im.paste(code, (m, y))
    if not big:
        im.paste(dm, (W - m - dm.width, y))
    tracking = " ".join(data.tracking[i:i + 4] for i in range(0, len(data.tracking), 4))
    d.text((m, y + bar_h + 8), "TRK# " + tracking, font=ft, fill="black")
    return im


def write_label(data: LabelData, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{data.package_id}.png"
    render_label(data).save(path)
    (out_dir / f"{data.package_id}.json").write_text(json.dumps(asdict(data), indent=1))
    return path


if __name__ == "__main__":
    import sys
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent / ".scratch" / "labels")
    rng = random.Random(7)
    roster = load_roster()
    for i, stock in enumerate(["4x6", "4x6", "4x3"]):
        print(write_label(draw_label_data(rng, roster, f"PKG-{i:04d}", stock), out))
