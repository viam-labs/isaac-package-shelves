"""restock() end to end against a fake engine: every code path runs, nothing touches Isaac."""

import asyncio
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(REPO / "shelf"))
import stocker  # noqa: E402

pytestmark = pytest.mark.skipif(not stocker.POOL_JSON.exists(), reason="build the pool first")


class FakeEngine:
    """Props land exactly where they are placed and never move."""

    def __init__(self):
        self.poses = {}

    async def __call__(self, cmd):
        if cmd["command"] == "place_props":
            for p in cmd["props"]:
                x, y, z = p["position_mm"]
                q = p.get("orientation_wxyz") or [1.0, 0.0, 0.0, 0.0]
                self.poses[p["name"]] = {"position_mm": [x, y, z - stocker.DROP_MM], "orientation_wxyz": q}
            return {}
        if cmd["command"] == "prop_poses":
            return {"props": {n: self.poses[n] for n in cmd["names"] if n in self.poses}}
        return {}


@pytest.mark.parametrize("layout", ["tidy", "clutter"])
def test_restock_runs_and_reports(layout, tmp_path, monkeypatch):
    monkeypatch.setattr(stocker, "LABEL_ROOT", tmp_path)
    result = asyncio.run(stocker.restock(FakeEngine(), seed=3, count=12, settle_s=0.0, layout=layout))
    assert result["layout"] == layout and result["count"] == len(result["packages"]) > 0
    assert (tmp_path / result["restock_id"] / "manifest.json").exists()
    assert all(m["settled_mm"] for m in result["packages"])


def test_random_masses_are_set_seeded_and_in_range(tmp_path, monkeypatch):
    monkeypatch.setattr(stocker, "LABEL_ROOT", tmp_path)
    eng = FakeEngine()
    sent = []
    orig = eng.__call__

    async def call(cmd):
        if cmd["command"] == "set_masses":
            sent.append(cmd["masses"])
            return {"masses": {k: {"mass_kg": v} for k, v in cmd["masses"].items()}}
        return await orig(cmd)
    r1 = asyncio.run(stocker.restock(call, seed=5, count=10, settle_s=0.0, masses="random"))
    pool = {s["name"]: s for s in stocker.load_pool()}
    for m in r1["packages"]:
        lo, hi = stocker.MASS_RANGES_KG[pool[m["slot"]]["kind"]]
        assert lo <= m["mass_kg"] <= hi
    assert sent and set(sent[0]) == {m["slot"] for m in r1["packages"]}
    r2 = asyncio.run(stocker.restock(call, seed=5, count=10, settle_s=0.0, masses="random"))
    assert [m["mass_kg"] for m in r1["packages"]] == [m["mass_kg"] for m in r2["packages"]]
    r3 = asyncio.run(stocker.restock(call, seed=5, count=10, settle_s=0.0))
    assert all(m["mass_kg"] == pool[m["slot"]]["mass_kg"] for m in r3["packages"])
