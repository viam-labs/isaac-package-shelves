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


@pytest.mark.parametrize("seed,turn", [(0, 90), (1, 270), (2, 180)])
def test_rotated_label(reader, seed, turn):
    """Labels on top of flat mail lie at any angle."""
    d = labels.draw_label_data(random.Random(seed), ROSTER, f"PKG-R-{seed}")
    im = labels.render_label(d).convert("RGB").rotate(turn, expand=True)
    w = 520 if turn == 180 else 360
    from PIL import Image
    im = im.resize((w, int(im.height * w / im.width)))
    canvas = Image.new("RGB", (1280, 720) if turn == 180 else (1280, 900), (150, 120, 90))
    canvas.paste(im.crop((0, 0, w, min(im.height, canvas.height - 20))), (380, 10))
    r = reader._read(canvas)
    m = recipient.resolve(r.ship_to, PEOPLE)
    assert m.person and m.person.id == d.recipient_id, (r.ship_to, m.reason)


def _oblique(label_img, tip_deg: float, yaw_deg: float, dist_mm: float = 180.0):
    """A label lying flat (on top of flat mail), turned `yaw_deg` in its plane, seen from
    `dist_mm` with the view tipped `tip_deg` from its normal toward the arm: the frame and
    its depth, rendered by ray casting with the cell's camera model (mailroom/geometry.py)."""
    import math
    import numpy as np
    from mailroom import geometry as geo
    from mailroom.model import Candidate
    P = np.array([800.0, 0.0, 400.0])
    n = np.array([0.0, 0.0, 1.0])
    y = math.radians(yaw_deg)
    a = np.array([math.cos(y), math.sin(y), 0.0])          # label's width axis
    b = np.cross(a, n)                                      # its height axis (a x b = -n: not mirrored)
    w_mm, h_mm = 102.0, 152.0
    t = math.radians(tip_deg)
    v = n * math.cos(t) + np.array([-1.0, 0, 0]) * math.sin(t)
    eye, look = P + v * dist_mm, -v
    W, H, fx = 1280, 720, 640.0
    f, r, d = geo.basis(look)
    uu, vv = np.meshgrid(np.arange(W), np.arange(H))
    dirs = f[None, None] + ((uu - W / 2) / fx)[..., None] * r + ((vv - H / 2) / fx)[..., None] * d
    tt = ((P - eye) @ n) / (dirs @ n)
    hit = eye + tt[..., None] * dirs
    la = (hit - P) @ a / w_mm + 0.5
    lb = (hit - P) @ b / h_mm + 0.5
    lab = np.asarray(label_img.convert("RGB"))
    inside = (la >= 0) & (la < 1) & (lb >= 0) & (lb < 1)
    img = np.empty((H, W, 3), np.uint8)
    img[:] = (150, 120, 90)
    li = (la[inside] * lab.shape[1]).astype(int)
    lj = (lb[inside] * lab.shape[0]).astype(int)
    img[inside] = lab[lj, li]
    from PIL import Image
    depth = np.round(tt).astype(np.uint16)                 # along the optical axis: dirs @ f = 1
    frame = Frame(image=Image.fromarray(img), viewpoint=None, camera_pose=((tuple(eye), tuple(look)), fx),
                  depth=depth)
    cand = Candidate("t", "shelf-a", 3, 0, list(P), [w_mm, h_mm], True, label_normal=list(n))
    return frame, cand


@pytest.mark.parametrize("tip,yaw", [(35, 0), (50, 25), (55, -60), (20, 90)])
def test_oblique_label_is_straightened_and_read(reader, tip, yaw):
    """A label on flat mail, seen tipped and turned in its plane: found by projecting the
    candidate, straightened from the depth, levelled, read."""
    import asyncio
    d = labels.draw_label_data(random.Random(tip * 7 + yaw), ROSTER, f"PKG-O-{tip}")
    frame, cand = _oblique(labels.render_label(d), tip, yaw)
    r = asyncio.run(reader.read(frame, cand))
    m = recipient.resolve(r.ship_to, PEOPLE)
    assert m.person and m.person.id == d.recipient_id, (r.ship_to, m.reason)
    assert r.marks[0]["kind"] == "label" and "straightened" in r.marks[0]["text"]


def test_label_from_depth_recovers_the_plane():
    import numpy as np
    from mailroom import geometry as geo
    d = labels.draw_label_data(random.Random(3), ROSTER, "PKG-G")
    frame, cand = _oblique(labels.render_label(d), 40, 20)
    from mailroom.viam_io import project_box
    half = 60.0
    corners = [[cand.position_mm[0] + sx * half, cand.position_mm[1] + sy * half, cand.position_mm[2]]
               for sx in (-1, 1) for sy in (-1, 1)]
    box = project_box(frame, corners)
    c, n, size = geo.label_from_depth(frame, box)
    assert np.linalg.norm(np.asarray(c) - cand.position_mm) < 20.0   # the box centre is not the label centre in perspective
    assert n @ np.array([0, 0, 1.0]) > 0.995


def test_reader_finds_the_label_with_a_vision_service():
    """With a labels service: the label is found in the close frame (detections take a
    ViamImage, as the real client does) and a sticker beside it is blanked."""
    import asyncio
    from types import SimpleNamespace
    from viam.media.video import ViamImage
    from mailroom import geometry as geo
    from mailroom.viam_io import project_box

    d = labels.draw_label_data(random.Random(5), ROSTER, "PKG-V")
    frame, cand = _oblique(labels.render_label(d), 30, 10)
    a, b = geo.in_plane_axes(cand.label_normal, frame.camera_pose[0][1])
    corners = [[cand.position_mm[i] + sa * 85 * a[i] + sb * 85 * b[i] for i in range(3)] for sa in (-1, 1) for sb in (-1, 1)]
    x0, y0, x1, y1 = project_box(frame, corners)

    class Labels:
        async def get_detections(self, image):
            assert isinstance(image, ViamImage)
            return [SimpleNamespace(class_name="shipping_label", confidence=0.9, x_min=x0, y_min=y0, x_max=x1, y_max=y1),
                    SimpleNamespace(class_name="other_label", confidence=0.8, x_min=5, y_min=5, x_max=200, y_max=120)]
    r = asyncio.run(Reader(Labels()).read(frame, cand))
    m = recipient.resolve(r.ship_to, PEOPLE)
    assert m.person and m.person.id == d.recipient_id, (r.ship_to, m.reason)
