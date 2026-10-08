"""The live Reader (barcodes + RapidOCR) on rendered labels, clean and worn: what a close
wrist-camera view would give it, minus the camera. Labels come from packages/labels.py
(test-side only; the robot code never imports it)."""

import random
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "packages"))
pytest.importorskip("rapidocr_onnxruntime")
import labels  # noqa: E402
import wear  # noqa: E402
from mailroom import recipient  # noqa: E402
from mailroom.model import Frame  # noqa: E402
from mailroom.viam_io import Reader  # noqa: E402

ROSTER = labels.load_roster()
PEOPLE = recipient.load_roster()


@pytest.fixture(scope="module")
def reader():
    return Reader()


def _photo(img, px_wide=520):
    """Roughly what a 1280 px frame at ~150 mm gives a 4x6 label: ~500 px across."""
    from PIL import Image
    w = px_wide
    im = img.convert("RGB").resize((w, int(img.height * w / img.width)), Image.BILINEAR)
    canvas = Image.new("RGB", (1280, 720), (150, 120, 90))
    canvas.paste(im.crop((0, 0, w, min(im.height, 700))), (380, 10))
    return canvas


@pytest.mark.parametrize("seed", range(6))
def test_clean_label(reader, seed):
    d = labels.draw_label_data(random.Random(seed), ROSTER, f"PKG-T-{seed}")
    r = reader._read(_photo(labels.render_label(d)))
    m = recipient.resolve(r.ship_to, PEOPLE)
    assert m.person and m.person.id == d.recipient_id, (r.ship_to, m.reason)
    assert d.package_id not in " ".join(r.ship_to)


@pytest.mark.parametrize("seed", range(6))
def test_worn_label_never_names_the_wrong_person(reader, seed):
    rng = random.Random(100 + seed)
    d = labels.draw_label_data(rng, ROSTER, f"PKG-W-{seed}")
    img, _ = wear.degrade_label(labels.render_label(d), rng, 1.0)
    bg = img.convert("RGBA")
    from PIL import Image
    flat = Image.new("RGBA", bg.size, (255, 255, 255, 255))
    flat.alpha_composite(bg)
    r = reader._read(_photo(flat))
    m = recipient.resolve(r.ship_to, PEOPLE)
    assert m.person is None or m.person.id == d.recipient_id, (r.ship_to, m.reason)
