"""packages/people.py: free spots and placements, off-sim."""
import asyncio
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "packages"), str(ROOT / "shelf")]

import people  # noqa: E402
import spec  # noqa: E402
import stocker  # noqa: E402

needs_pool = pytest.mark.skipif(not stocker.POOL_JSON.exists(), reason="build the pool first")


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


@needs_pool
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


@needs_pool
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
    assert ev["action"] == "move"
    assert ((ev["to"]["shelf"], ev["to"]["level"]) != (before["shelf"], before["level"])
            or abs(pp.placed[m]["x_local"] - before["x_local"]) > 100)
    assert [e["i"] for e in pp.events] == list(range(len(pp.events)))
    assert all("wall_ms" in e for e in pp.events)
    assert w.poses[people.PERSON]["position_mm"][0] < -1350          # the person went home


@needs_pool
def test_lookalike_put_matches_size():
    pp, w = make(), FakeWorld()
    rng = random.Random(9)
    ev = asyncio.run(pp.put(w, rng, slot="carton_03", person_s=0, settle_s=0))
    assert not ev.get("skipped")
    ev2 = asyncio.run(pp.put(w, rng, like="carton_03", person_s=0, settle_s=0))
    if not ev2.get("skipped"):
        a, b = pp.by_name["carton_03"]["dims_mm"], ev2["dims_mm"]
        assert all(abs(x - y) <= people.LOOKALIKE_MM for x, y in zip(a, b))


@pytest.fixture
def fast(monkeypatch):
    """No real waiting: the actions' person / settle sleeps and the timeline's gaps."""
    real = asyncio.sleep

    async def _sleep(_s, *a, **k):
        await real(0)
    monkeypatch.setattr(people.asyncio, "sleep", _sleep)


def test_drop_none_is_recursive_and_copies():
    ev = {"a": None, "to": {"settled_mm": None, "level": 2}, "xs": [{"t": None, "u": 0}], "z": 0}
    out = people.drop_none(ev)
    assert out == {"to": {"level": 2}, "xs": [{"u": 0}], "z": 0}
    assert ev["to"]["settled_mm"] is None          # the original is untouched


@needs_pool
def test_unknown_shelves_and_levels_are_refused(fast):
    pp, w = make(), FakeWorld()
    rng = random.Random(1)
    names = [s.name for s in pp.cell.shelves]
    with pytest.raises(ValueError, match="unknown shelves .*typo.*valid") as e:
        asyncio.run(pp.put(w, rng, shelves=["typo"], person_s=0, settle_s=0))
    assert all(n in str(e.value) for n in names)
    with pytest.raises(ValueError, match="unknown levels"):
        asyncio.run(pp.move(w, rng, levels=[99], person_s=0, settle_s=0))
    with pytest.raises(ValueError, match="unknown shelves"):
        asyncio.run(pp.timeline(w, 0, actions=3, gap_s=(0, 0), shelves=["typo"]))
    pp.validate([names[0]], [1])                   # valid names pass


@needs_pool
def test_put_of_a_placed_slot_is_refused():
    pp, w = make(), FakeWorld()
    rng = random.Random(2)
    ev = asyncio.run(pp.put(w, rng, slot="carton_03", person_s=0, settle_s=0))
    assert not ev.get("skipped")
    with pytest.raises(ValueError, match="already on"):
        asyncio.run(pp.put(w, rng, slot="carton_03", person_s=0, settle_s=0))


@needs_pool
def test_timeline_ends_when_every_attempt_is_skipped(fast):
    pp, w = make(), FakeWorld()
    pp.free_spots = lambda *a, **k: []             # nothing fits anywhere
    with pytest.raises(people.TimelineStalled, match="skipped"):
        asyncio.run(pp.timeline(w, 4, actions=5, gap_s=(0, 0)))
    assert not pp.placed and not pp.events


@needs_pool
def test_stop_ends_a_timeline_after_the_current_action(fast):
    pp, w = make(), FakeWorld()
    seen = []

    def on_event(ev):
        seen.append(ev)
        if len(seen) == 2:
            pp.stop()
    done = asyncio.run(pp.timeline(w, 6, actions=10, fill=0, gap_s=(0, 0), on_event=on_event))
    assert len(done) == 2 and pp.stopped
    # a new timeline starts fresh
    done = asyncio.run(pp.timeline(w, 7, actions=1, gap_s=(0, 0)))
    assert len(done) == 1 and not pp.stopped


@needs_pool
def test_people_stop_command_without_the_lock(fast):
    """people_stop works while the timeline task holds the stocker's lock."""
    sys.path.insert(0, str(ROOT / "module"))
    main = pytest.importorskip("main")

    class World:
        def __init__(self):
            self.fake = FakeWorld()

        async def do_command(self, cmd):
            return await self.fake(cmd)

    async def go():
        s = main.Stocker("stocker")
        s._world = World()
        pp = s._pp()
        pp._dress = _no_dress.__get__(pp)
        with pytest.raises(ValueError, match="unknown shelves"):
            await s.do_command({"command": "people", "seed": 1, "actions": 50, "shelves": ["typo"]})
        assert (await s.do_command({"command": "people", "seed": 1, "actions": 50, "gap_s": [0, 0]}))["started"]
        for _ in range(200):
            if pp.events:
                break
            await asyncio.sleep(0)
        assert s._lock.locked()
        assert (await s.do_command({"command": "clear"}))["ok"] is False
        got = await s.do_command({"command": "people_stop"})
        assert got == {"ok": True, "was_running": True}
        await asyncio.wait_for(s._people_task, 5)
        st = await s.do_command({"command": "people_status"})
        assert not st["running"] and st["stopped"] and st["error"] == ""
        assert 0 < len(st["events"]) < 50
        assert all(v is not None for e in st["events"] for v in e.values())
    asyncio.run(go())


@needs_pool
def test_put_reply_drops_unknown_values(fast):
    """No sim clock and no settled pose: the keys are absent from the reply, not 0."""
    sys.path.insert(0, str(ROOT / "module"))
    main = pytest.importorskip("main")

    class Blind:
        async def do_command(self, cmd):
            if cmd["command"] == "status":
                raise RuntimeError("no clock")
            if cmd["command"] == "prop_poses":
                return {"props": {}}
            return {}

    async def go():
        s = main.Stocker("stocker")
        s._world = Blind()
        pp = s._pp()
        pp._dress = _no_dress.__get__(pp)
        ev = await s.do_command({"command": "put", "seed": 3})
        assert ev["action"] == "put" and "sim_time" not in ev
        assert "settled_mm" not in ev["to"] and "tilt_deg" not in ev["to"]
        st = await s.do_command({"command": "people_status"})
        assert "world_mm" not in st["placed"][ev["slot"]]
    asyncio.run(go())


@needs_pool
def test_fill_places_what_fits_then_exactly_the_actions(fast):
    pp, w = make(), FakeWorld()
    cartons = len(pp.parked())
    done = asyncio.run(pp.timeline(w, 8, actions=5, fill=cartons + 50, gap_s=(0, 0)))
    filled = [e for e in done[:-5]]
    assert all(e["action"] == "put" for e in filled) and len(filled) <= cartons
    assert len(done) == len(filled) + 5


@needs_pool
def test_slot_checks_and_take_keeps_state_when_the_sim_fails():
    pp, w = make(), FakeWorld()
    rng = random.Random(4)
    for bad in (lambda: pp.take(w, rng, "nope", person_s=0), lambda: pp.move(w, rng, "nope", person_s=0)):
        with pytest.raises(ValueError, match="unknown slot"):
            asyncio.run(bad())
    flat = next(n for n in pp.by_name if not n.startswith("carton"))
    with pytest.raises(ValueError, match="cartons only"):
        asyncio.run(pp.put(w, rng, slot=flat, person_s=0, settle_s=0))
    ev = asyncio.run(pp.put(w, rng, person_s=0, settle_s=0))

    async def broken(cmd):
        if cmd["command"] == "place_props" and cmd["props"][0]["name"] == ev["slot"]:
            raise RuntimeError("sim down")
        return await w(cmd)
    with pytest.raises(RuntimeError):
        asyncio.run(pp.take(broken, rng, ev["slot"], person_s=0))
    assert ev["slot"] in pp.placed


@needs_pool
def test_restock_is_refused_while_a_timeline_runs(fast):
    sys.path.insert(0, str(ROOT / "module"))
    main = pytest.importorskip("main")

    class World:
        def __init__(self):
            self.fake = FakeWorld()

        async def do_command(self, cmd):
            return await self.fake(cmd)

    async def go():
        s = main.Stocker("stocker")
        s._world = World()
        pp = s._pp()
        pp._dress = _no_dress.__get__(pp)
        await s.do_command({"command": "people", "seed": 2, "actions": 50, "gap_s": [0, 0]})
        for _ in range(200):
            if pp.events:
                break
            await asyncio.sleep(0)
        got = await s.do_command({"command": "restock", "seed": 1})
        assert got["ok"] is False and "timeline" in got["reason"]
        assert pp.events                                  # the truth log survives
        await s.do_command({"command": "people_stop"})
        await asyncio.wait_for(s._people_task, 5)
    asyncio.run(go())
