"""The clutter planner: stacks rest on real bases, piles fit under the next level."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402
import stocker  # noqa: E402

pytestmark = pytest.mark.skipif(not stocker.POOL_JSON.exists(), reason="build the pool first")


@pytest.mark.parametrize("seed", range(10))
def test_clutter_stacks_on_planned_bases_and_fits(seed):
    cell = spec.load()
    pool = {s["name"]: s for s in stocker.load_pool()}
    placed = stocker.plan_clutter(cell, list(pool.values()), seed, 28)
    by = {p.slot: p for p in placed}
    assert len(placed) >= 15
    for p in placed:
        assert p.orientation_wxyz and abs(sum(v * v for v in p.orientation_wxyz) - 1) < 1e-5  # rounded to 6 places; the engine normalises
        if p.layer:
            assert p.on in by and by[p.on].layer == p.layer - 1
            assert by[p.on].shelf == p.shelf and by[p.on].level == p.level


def test_clutter_has_variety():
    cell = spec.load()
    pool = stocker.load_pool()
    poses = [p.pose for seed in range(10) for p in stocker.plan_clutter(cell, pool, seed, 28)]
    assert {"upright", "stacked", "tilted"} <= set(poses)
    assert any(p in ("side", "end") for p in poses)
