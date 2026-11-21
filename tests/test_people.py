"""packages/people.py: free spots and placements, off-sim."""
import asyncio
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "packages"), str(ROOT / "shelf")]

import people  # noqa: E402
import spec  # noqa: E402


class FakeWorld:
    def __init__(self):
        self.poses = {}

    async def __call__(self, cmd):
        c = cmd["command"]
        if c == "place_props":
            for p in cmd["props"]:
                self.poses[p["name"]] = {"position_mm": list(p["position_mm"]), "orientation_wxyz": [1, 0, 0, 0]}
            return {"placed": []}
        if c == "prop_poses":
            return {"props": {n: self.poses.get(n, {}) for n in cmd["names"]}}
        if c == "status":
            return {"sim_time": 1.0}
        return {}


def make():
    pp = people.People()
    pp._dress = _no_dress.__get__(pp)          # no texture writing in tests
    return pp


async def _no_dress(self, do, rng, slot):
    self.truth[slot] = {"recipient": "x", "tracking": "T" + slot}
    return self.truth[slot]


def test_to_local_inverts_to_world():
    cell = spec.load()
    for s in cell.shelves:
        for loc in ((0, 0, 0), (120.0, 300.0, 50.0), (-400.0, 10.0, 900.0)):
            back = people.to_local(s, s.to_world(loc))
            assert all(abs(a - b) < 1e-6 for a, b in zip(back, loc))


def test_puts_never_overlap_and_stay_off_the_posts():
    pp, w = make(), FakeWorld()
    rng = random.Random(3)
    for _ in range(30):
        asyncio.run(pp.put(w, rng, person_s=0, settle_s=0))
    assert len(pp.placed) >= 20
    by = {}
    for n, p in pp.placed.items():
        by.setdefault((p["shelf"], p["level"]), []).append((p["x_local"] - p["along"] / 2, p["x_local"] + p["along"] / 2))
        s = pp.cell.shelf(p["shelf"])
        assert abs(p["x_local"]) + p["along"] / 2 <= s.width_mm / 2 - 70.0 + people.ALONG_ERR_MM
    for iv in by.values():
        iv.sort()
        for (a0, a1), (b0, b1) in zip(iv, iv[1:]):
            assert b0 - a1 >= people.GAP_MM - 1e-6, iv


def test_take_move_and_the_log():
    pp, w = make(), FakeWorld()
    rng = random.Random(5)
    for _ in range(6):
        asyncio.run(pp.put(w, rng, person_s=0, settle_s=0))
    n = sorted(pp.placed)[0]
    ev = asyncio.run(pp.take(w, rng, n, person_s=0))
    assert ev["action"] == "take" and n not in pp.placed and w.poses[n]["position_mm"] == pp.parks[n]
    m = sorted(pp.placed)[0]
    before = dict(pp.placed[m])
    ev = asyncio.run(pp.move(w, rng, m, person_s=0, settle_s=0))
    assert ev["action"] == "move" and (ev["to"]["shelf"], ev["to"]["level"]) != (before["shelf"], before["level"]) \
        or abs(pp.placed[m]["x_local"] - before["x_local"]) > 100
    assert [e["i"] for e in pp.events] == list(range(len(pp.events)))
    assert all("wall_ms" in e for e in pp.events)
    assert w.poses[people.PERSON]["position_mm"][0] < -1350          # the person went home


def test_lookalike_put_matches_size():
    pp, w = make(), FakeWorld()
    rng = random.Random(9)
    ev = asyncio.run(pp.put(w, rng, slot="carton_03", person_s=0, settle_s=0))
    assert not ev.get("skipped")
    ev2 = asyncio.run(pp.put(w, rng, like="carton_03", person_s=0, settle_s=0))
    if not ev2.get("skipped"):
        a, b = pp.by_name["carton_03"]["dims_mm"], ev2["dims_mm"]
        assert all(abs(x - y) <= people.LOOKALIKE_MM for x, y in zip(a, b))
