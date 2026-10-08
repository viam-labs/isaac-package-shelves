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
