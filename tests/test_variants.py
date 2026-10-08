"""Cell variants for the dataset generator are valid cells the planners can fill."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "datagen"))
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "shelf"))
import stocker  # noqa: E402
import variants  # noqa: E402


@pytest.mark.parametrize("seed", range(40))
def test_variant_is_a_valid_cell(seed, tmp_path):
    cell = variants.write(seed, tmp_path / "cell.json")
    for s in cell.shelves:
        gaps = [b - a for a, b in zip(s.levels_mm, s.levels_mm[1:])]
        assert min(gaps) >= variants.MIN_GAP_MM - 1e-6
        assert s.levels_mm[-1] <= s.height_mm


@pytest.mark.skipif(not stocker.POOL_JSON.exists(), reason="build the pool first")
@pytest.mark.parametrize("seed", range(12))
def test_planners_fill_a_variant(seed, tmp_path):
    cell = variants.write(seed, tmp_path / "cell.json")
    pool = stocker.load_pool()
    assert stocker.plan(cell, pool, seed, 12, None)
    assert stocker.plan_clutter(cell, pool, seed, 20, None)
