"""The stocker's layout: deterministic, inside the shelves, never overlapping, labels out."""

import math
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402
import stocker  # noqa: E402

pytestmark = pytest.mark.skipif(not stocker.POOL_JSON.exists(),
                                reason="build the pool first: packages/pool.py")


def footprint(p, slot):
    dx, dy, _ = slot["dims_mm"]
    along = dy if p.sideways else dx
    return p.local_mm[0] - along / 2, p.local_mm[0] + along / 2


@pytest.mark.parametrize("seed", range(20))
def test_layout_fits_and_never_overlaps(seed):
    cell = spec.load()
    pool = {s["name"]: s for s in stocker.load_pool()}
    placed = stocker.plan(cell, list(pool.values()), seed, 14)
    assert len(placed) >= 10
    by_level = {}
    for p in placed:
        shelf = cell.shelf(p.shelf)
        slot = pool[p.slot]
        lo, hi = footprint(p, slot)
        assert lo >= -shelf.width_mm / 2 + 70 and hi <= shelf.width_mm / 2 - 70
        assert slot["dims_mm"][2] + stocker.HEADROOM_MM <= shelf.clear_heights_mm()[p.level - 1]
        by_level.setdefault((p.shelf, p.level), []).append((lo, hi))
    for spans in by_level.values():
        spans.sort()
        for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
            assert b0 - a1 >= stocker.GAP_MM - 1e-6


def test_layout_is_deterministic():
    cell = spec.load()
    pool = stocker.load_pool()
    a = [(p.slot, p.world_mm, p.yaw_deg) for p in stocker.plan(cell, pool, 5, 12)]
    b = [(p.slot, p.world_mm, p.yaw_deg) for p in stocker.plan(cell, pool, 5, 12)]
    assert a == b


def test_carton_labels_face_out_of_their_shelf():
    cell = spec.load()
    pool = {s["name"]: s for s in stocker.load_pool()}
    for p in stocker.plan(cell, list(pool.values()), 3, 14):
        if pool[p.slot]["label_face"] != "-y" or p.sideways:
            continue
        f = math.radians(cell.shelf(p.shelf).facing_deg)
        out = (math.cos(f), math.sin(f))
        assert out[0] * p.label_face_world[0] + out[1] * p.label_face_world[1] > math.cos(math.radians(6))
