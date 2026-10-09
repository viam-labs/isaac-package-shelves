"""The mailroom service core on the fake shelf: controls, pause/step at action boundaries,
awaited stop, restart mid-sweep, the poll payload, and the service's declared dependencies."""

import asyncio
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
from mailroom import fakes  # noqa: E402
from mailroom.service import MailroomCore  # noqa: E402
from test_mailroom import Z, shelf  # noqa: E402


def core(tmp_path, w):
    vps = lambda levels: w.viewpoints("shelf-a", levels or (3, 4, 5), (-300.0, 300.0), Z.get)  # noqa: E731
    p = fakes.ports(w)
    notifier = p.pop("notifier")
    from mailroom import recipient
    return MailroomCore(lambda: dict(p), vps, tmp_path, notifier=notifier, tick_s=0,
                        people=recipient.load_roster(recipient.FICTIONAL))


async def until(pred, timeout=5.0):
    t0 = asyncio.get_running_loop().time()
    while not pred():
        assert asyncio.get_running_loop().time() - t0 < timeout, "timed out"
        await asyncio.sleep(0.001)


def test_sweep_runs_and_poll_reports(tmp_path):
    async def go():
        w = fakes.FakeWorld(shelf())
        c = core(tmp_path, w)
        r = await c.do_command({"command": "start", "client_id": "tab1"})
        assert r["ok"] and r["sweep_id"] == 1
        assert not (await c.do_command({"command": "start"}))["ok"]        # already running
        await until(lambda: c.ctx.root is not None)
        p = c.poll({"since": 0})
        assert p["state"] == "running" and "tree" in p and p["statuses"]
        assert "tree" not in c.poll({"since": 0, "tree_version": p["tree_version"]})
        await c.task
        p = c.poll({"since": 0})
        assert p["state"] == "idle" and p["result"] == "success"
        assert any(e["leaf"] == "Notify" for e in p["events"])
        assert any(e["leaf"] == "control" and e["evidence"]["client_id"] == "tab1" for e in p["events"])
        pk = c.packages({"status": "notified"})["packages"]
        assert {e["recipient"] for e in pk} == {"Alex Moreno", "Alex Okafor"}
    asyncio.run(go())


def test_pause_lands_on_an_action_boundary_and_step_runs_one(tmp_path):
    async def go():
        w = fakes.FakeWorld(shelf())
        w.move_s = 0.05
        c = core(tmp_path, w)
        await c.start({})
        await until(lambda: c.ctx.running is not None and c.ctx.running.name == "LookFrom")
        assert c.pause({})["ok"]
        assert c._status() == "pausing"                       # LookFrom still moving
        await until(lambda: c._status() == "paused")
        done = [e["leaf"] for e in c.log.since(0)]
        assert "LookFrom" in done and "CaptureLocate" not in done   # finished, reported, next held
        assert c.poll({})["current"]["leaf"] == "CaptureLocate"
        assert c.poll({})["next_ok"]                          # a preview exists while paused
        n = len(c.log.since(0))
        assert c.step({})["ok"]
        await until(lambda: len([e for e in c.log.since(n) if e["leaf"] != "control"]) == 1
                    and c._status() == "paused")
        assert [e["leaf"] for e in c.log.since(n) if e["leaf"] != "control"] == ["CaptureLocate"]
        assert c.resume({})["ok"]
        await c.task
        assert c.result == "success"
    asyncio.run(go())


def test_stop_mid_move_cancels_and_awaits_arm_stop(tmp_path):
    async def go():
        w = fakes.FakeWorld(shelf())
        w.move_s = 10.0
        c = core(tmp_path, w)
        await c.start({})
        await until(lambda: c.ctx.running is not None)
        r = await c.stop({})
        assert r["ok"] and w.stops == 1 and c._status() == "idle" and c.last_error == "stopped"
        assert c.task.done() and not (c.data / "sweep.lock").exists()
    asyncio.run(go())


def test_restart_mid_sweep_is_reported(tmp_path):
    (tmp_path / "sweep.lock").write_text("sweep 3")
    c = core(tmp_path, fakes.FakeWorld(shelf()))
    assert "restarted mid-sweep" in c.last_error and not (tmp_path / "sweep.lock").exists()


def test_events_seq_survives_a_restart(tmp_path):
    async def go():
        w = fakes.FakeWorld(shelf())
        c = core(tmp_path, w)
        await c.start({})
        await c.task
        n = c.log.seq
        c2 = core(tmp_path, w)
        assert c2.log.seq == n and c2.sweep_id == 1
        await c2.start({})
        await c2.task
        assert c2.log.since(n)[0]["seq"] == n
    asyncio.run(go())


def test_refused_controls_answer_not_raise(tmp_path):
    async def go():
        c = core(tmp_path, fakes.FakeWorld(shelf()))
        for name in ("pause", "resume", "step", "stop"):
            r = await c.do_command({"command": name})
            assert r["ok"] is False and r["status"] == "idle"
    asyncio.run(go())


def test_service_dependencies_never_include_ground_truth():
    from mailroom.service_viam import Mailroom, required_deps
    req, opt = required_deps({"labels_vision": "labels", "packages_vision": "packages"})
    assert not {"stocker", "sim-world"} & set(req + opt)
    assert Mailroom.MODEL.name == "mailroom"
    req, _ = required_deps({"ground_truth": ["perception"]})
    assert "stocker" in req                                   # only when asked for
    import pytest
    from mailroom.service_viam import ground_truth_parts
    with pytest.raises(ValueError):
        ground_truth_parts({"ground_truth": ["reader"]})
    with pytest.raises(ValueError):
        ground_truth_parts({"ground_truth": ["everything"]})


def test_perceived_packages_become_obstacles():
    from mailroom.model import Candidate
    from mailroom.viam_io import Deck, package_boxes
    deck = Deck("shelf-a", 3, 900.0, 450.0, -457.0, 457.0)
    front = Candidate("a", "shelf-a", 3, 1, [495.0, 0.0, 1000.0], [100.0, 150.0], True,
                      label_normal=[-1.0, 0.0, 0.0])
    top = Candidate("b", "shelf-a", 3, 2, [650.0, 200.0, 910.0], [100.0, 150.0], True,
                    label_normal=[0.0, 0.0, 1.0])
    f, t = package_boxes([front, top], [deck])
    assert abs((f["center"][0] - f["dims"][0] / 2) - 485.0) < 1e-6       # face just in front of the label
    assert f["center"][2] - f["dims"][2] / 2 == 900.0                      # from the deck up
    assert t["center"][2] + t["dims"][2] / 2 == 920.0                      # top label: up to 10 mm above it


def test_reset_forgets_packages_between_trials_but_not_mid_sweep(tmp_path):
    async def go():
        w = fakes.FakeWorld(shelf())
        c = core(tmp_path, w)
        await c.do_command({"command": "start"})
        assert not (await c.do_command({"command": "reset"}))["ok"]      # a sweep is running
        await c.task
        assert c.packages({"status": "notified"})["packages"]
        r = await c.do_command({"command": "reset"})
        assert r["ok"] and r["forgot"] >= 2
        assert not c.packages({})["packages"]
        await c.do_command({"command": "start"})
        await c.task
        assert len(c.packages({"status": "notified"})["packages"]) == 2  # notified afresh
    asyncio.run(go())
