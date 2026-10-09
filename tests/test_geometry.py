"""Depth geometry on synthetic frames: a package's front face measured from survey depth."""

import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mailroom import geometry as geo  # noqa: E402
from mailroom.model import Frame  # noqa: E402


class _Img:
    width, height = 1280, 720


def _box_frame(size, centre, yaw_deg, eye=(150.0, 0.0, 1230.0), target=(650.0, 0.0, 960.0)):
    """Depth of an upright box (size x, y, z; yawed about z) seen by the survey camera."""
    look = np.subtract(target, eye)
    fx = 640.0
    f, r, d = geo.basis(look)
    W, H = 1280, 720
    uu, vv = np.meshgrid(np.arange(W), np.arange(H))
    dirs = f[None, None] + ((uu - W / 2) / fx)[..., None] * r + ((vv - H / 2) / fx)[..., None] * d
    t = math.radians(yaw_deg)
    R = np.array([[math.cos(t), -math.sin(t), 0], [math.sin(t), math.cos(t), 0], [0, 0, 1]])
    o = (np.asarray(eye) - centre) @ R               # into the box frame
    dl = dirs @ R
    half = np.asarray(size) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        t1, t2 = (-half - o) / dl, (half - o) / dl
    tmin = np.nanmax(np.minimum(t1, t2), axis=-1)
    tmax = np.nanmin(np.maximum(t1, t2), axis=-1)
    hit = (tmax >= tmin) & (tmax > 0)
    depth = np.where(hit, np.round(np.maximum(tmin, 0)), 0).astype(np.uint16)
    return Frame(image=_Img(), viewpoint=None, camera_pose=((tuple(eye), tuple(look)), fx), depth=depth)


@pytest.mark.parametrize("yaw", [0.0, 20.0, -25.0])
def test_a_turned_package_is_measured_across_its_face(yaw):
    deck, size = 900.0, (210.0, 210.0, 210.0)
    t = math.radians(yaw)
    front_mid = np.array([480.0, 30.0, deck + 105.0])
    centre = front_mid + 105.0 * np.array([math.cos(t), math.sin(t), 0.0])
    fr = _box_frame(size, centre, yaw)
    got = geo.package_from_depth(fr, (0, 0, 1279, 719), deck, 450.0)
    assert got is not None
    assert abs(got["width"] - 210) < 20 and abs(got["height"] - 210) < 12, got
    n_yaw = math.degrees(math.atan2(-got["normal_y"], -got["normal_x"]))
    assert abs(n_yaw - yaw) < 4, got
    assert got["depth"] is not None and abs(got["depth"] - 210) < 25, got
