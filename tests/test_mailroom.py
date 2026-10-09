"""The mailroom tree on a synthetic shelf (mailroom/fakes.py): every branch, dedup across
sweeps and across a restart, escalation routing, and no package handled twice."""

import asyncio
import sys
from pathlib import Path

import pytest
from py_trees.common import Status

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from mailroom import fakes, recipient  # noqa: E402
from mailroom.registry import Registry  # noqa: E402
from mailroom.tree import Config, Context, sweep  # noqa: E402

Z = {1: 200.0, 2: 550.0, 3: 900.0, 4: 1250.0, 5: 1600.0}


def shelf():
    P = fakes.FakePackage
    return [
        P("a", "shelf-a", 3, -300, Z[3], "Alex Moreno", "ENG-2 / 214", "SL1"),
        P("b", "shelf-a", 3, 100, Z[3], "Alex Okafor", "OPS-1 / 102", "SL2"),
        P("c", "shelf-a", 4, 0, Z[4], "Wei Zhang", "ENG-1 / 105", "SL3", read="garbled"),
        P("d", "shelf-a", 4, 350, Z[4], "Jo Smith", "FIN-1 / 118", "SL4", label_visible=False),
        P("e", "shelf-a", 5, 200, Z[5], "Grace Whitfield", "EXEC / 401", "SL5", read="nothing"),
        P("f", "shelf-a", 2, 0, Z[2], "Ben Carter", "OPS-2 / 205", "SL6"),          # below reach
        P("g", "shelf-a", 5, -350, Z[5], "Priya Raman", "ENG-2 / 207", "SL7", read="tracking_only"),
    ]


def make(world, reg_path, **cfg):
    vps = world.viewpoints("shelf-a", (2, 3, 4, 5), (-300.0, 300.0), Z.get)
    return Context(**fakes.ports(world), registry=Registry(reg_path),
                   people=recipient.load_roster(recipient.FICTIONAL), viewpoints=vps, config=Config(**cfg))


def run(ctx):
    return asyncio.run(sweep(ctx, tick_s=0))


def notices(world):
    return [p for p in world.posts if p.startswith(":package:")]


def test_first_sweep_routes_every_package(tmp_path):
    w = fakes.FakeWorld(shelf())
    ctx = make(w, tmp_path / "reg.json")
    assert run(ctx) == Status.SUCCESS
    sent = notices(w)
    assert len(sent) == 2 and "Alex Moreno" in sent[0] + sent[1] and "Alex Okafor" in sent[0] + sent[1]
    s = ctx.stats
    assert s["packages"] == 6                          # f is on level 2, below reach: never seen
    assert s["escalated_low_confidence"] == 2          # garbled name, tracking only
    assert s["escalated_not_visible"] == 1
    assert s["escalated_unreadable"] == 1
    assert s["viewpoints_unreachable"] == 2             # level 2: never seen, so not a package


def test_level_below_reach_is_not_reported_as_a_package(tmp_path):
    w = fakes.FakeWorld(shelf())
    ctx = make(w, tmp_path / "reg.json")
    run(ctx)
    assert not any("Ben Carter" in p for p in w.posts)


def test_second_sweep_sends_nothing_new(tmp_path):
    w = fakes.FakeWorld(shelf())
    run(make(w, tmp_path / "reg.json"))
    before = list(w.posts)
    ctx = make(w, tmp_path / "reg.json")                # a new process: registry from disk
    run(ctx)
    new = w.posts[len(before):]
    assert not [p for p in new if p.startswith((":package:", ":grey_question:"))]
    assert ctx.stats["known"] == 2


def test_moved_package_is_reread_but_not_renotified(tmp_path):
    w = fakes.FakeWorld(shelf())
    run(make(w, tmp_path / "reg.json"))
    w.packages[0].y_mm += 200                          # someone shifted it along the shelf
    ctx = make(w, tmp_path / "reg.json")
    run(ctx)
    assert ctx.stats["already_notified"] == 1 and ctx.stats["notified"] == 0


def test_restart_mid_sweep_never_double_notifies(tmp_path):
    w = fakes.FakeWorld(shelf())
    ctx = make(w, tmp_path / "reg.json")

    async def cut_short():
        task = asyncio.create_task(sweep(ctx, tick_s=0))
        while not notices(w):
            await asyncio.sleep(0)
        task.cancel()                                   # killed right after the first notice
    asyncio.run(cut_short())
    assert len(notices(w)) == 1
    run(make(w, tmp_path / "reg.json"))
    names = [p.split("*")[1] for p in notices(w)]
    assert sorted(names) == ["Alex Moreno", "Alex Okafor"]


def test_slack_failure_escalates_then_retries_next_sweep(tmp_path):
    w = fakes.FakeWorld(shelf()[:1])
    w.fail_posts = 1
    ctx = make(w, tmp_path / "reg.json")
    run(ctx)
    assert ctx.stats["escalated_notify_failed"] == 1 and not notices(w)
    run(make(w, tmp_path / "reg.json"))
    assert len(notices(w)) == 1


def test_escalations_are_posted_once(tmp_path):
    w = fakes.FakeWorld(shelf())
    run(make(w, tmp_path / "reg.json"))
    run(make(w, tmp_path / "reg.json"))
    q = [p for p in w.posts if p.startswith(":grey_question:")]
    assert len(q) == 4


def test_holding_at_start_stops_the_sweep(tmp_path):
    w = fakes.FakeWorld(shelf())
    w.holding = True
    ctx = make(w, tmp_path / "reg.json")
    assert run(ctx) == Status.FAILURE
    assert w.moves == 0 and w.posts[0].startswith(":warning:")


def test_picked_up_after_two_sweeps_unseen(tmp_path):
    w = fakes.FakeWorld(shelf())
    run(make(w, tmp_path / "reg.json"))
    w.packages = [p for p in w.packages if p.id != "a"]
    run(make(w, tmp_path / "reg.json"))
    ctx = make(w, tmp_path / "reg.json")
    run(ctx)
    assert ctx.stats["picked_up"] == 1
    reg = Registry(tmp_path / "reg.json")
    assert reg.entries["trk:SL1"].status == "picked_up"
    assert reg.entries["trk:SL2"].status == "notified"


@pytest.mark.parametrize("lines,want", [
    (["Alex Moreno", "ENG-2 / 214"], "Alex Moreno"), (["Alex"], None), (["Wei Zhng"], None),
    (["Wei Zhng", "OPS-1 / 109"], "Wei Zheng"), (["C. Dubois", "EXEC / 4O5"], "Charlotte Dubois"),
    (["J. Smith"], None), (["J. Smith", "FIN-1 / 118"], "Jo Smith"), (["Nobody Here"], None)])
def test_recipient_matching(lines, want):
    m = recipient.resolve(lines, recipient.load_roster(recipient.FICTIONAL))
    assert (m.person.name if m.person else None) == want


def test_same_person_same_spot_read_two_ways_is_one_package(tmp_path):
    """Live (gen1 trial 1): one mailer's label seen from two views 100 mm apart became two
    candidates; one read got the tracking barcode, the other only the name, so the keys
    differed. Same person, same spot: already notified."""
    from mailroom.model import Candidate
    from mailroom.registry import key_for
    reg = Registry(tmp_path / "r.json")
    a = Candidate("a", "shelf-a", 4, 0, [557.0, -194.0, 1340.0], [100.0, 150.0], True, fingerprint="f0f0f0f0f0f0f0f0")
    b = Candidate("b", "shelf-a", 4, 0, [647.0, -145.0, 1341.0], [100.0, 150.0], True, fingerprint="0f0f0f0f0f0f0f0f")
    reg.mark_notified(key_for("", "v02", a), a, "v02", "Alex Okafor", "")
    assert not reg.notified(key_for("PW6542913439935701", "v02", b))
    assert reg.notified_near(b, "v02", 200.0) is not None
    assert reg.notified_near(b, "v01", 200.0) is None          # someone else's package there
    far = Candidate("c", "shelf-a", 4, 1, [600.0, 150.0, 1340.0], [100.0, 150.0], True)
    assert reg.notified_near(far, "v02", 200.0) is None


# --- pick and turn (FakeHandler) ------------------------------------------------------------

def make_turning(world, reg_path):
    vps = world.viewpoints("shelf-a", (3, 4), (-300.0, 300.0), Z.get)
    return Context(**fakes.ports(world, handler=True), registry=Registry(reg_path),
                   people=recipient.load_roster(recipient.FICTIONAL), viewpoints=vps)


def hidden(**kw):
    return fakes.FakePackage("d", "shelf-a", 4, 350, Z[4], "Jo Smith", "FIN-1 / 118", "SL4",
                             label_visible=False, **kw)


def test_a_hidden_label_is_read_by_turning_put_back_and_not_turned_again(tmp_path):
    w = fakes.FakeWorld([hidden(label_side="side_0")])
    ctx = make_turning(w, tmp_path / "r.json")
    assert run(ctx) == Status.SUCCESS
    h = ctx.handler
    assert [n for n in notices(w) if "Jo Smith" in n] and h.picks == 1 and h.put_backs == 1
    assert not w.holding
    e = next(iter(ctx.registry.entries.values()))
    assert e.status == "notified" and e.label_hidden
    ctx2 = make_turning(w, tmp_path / "r.json")
    ctx2.handler = h
    assert run(ctx2) == Status.SUCCESS
    assert h.picks == 1 and ctx2.stats["known"] == 1 and len(notices(w)) == 1


@pytest.mark.parametrize("why", ["too_heavy", "too_deep", "too_small", "no_grip"])
def test_a_package_that_cannot_be_turned_is_posted_once_and_not_retried(tmp_path, why):
    w = fakes.FakeWorld([hidden(pick=why)])
    ctx = make_turning(w, tmp_path / "r.json")
    run(ctx)
    assert ctx.stats[f"escalated_{why}"] == 1 and len(w.posts) == 2      # escalation + summary
    ctx2 = make_turning(w, tmp_path / "r.json")
    ctx2.handler = ctx.handler
    run(ctx2)
    assert ctx.handler.picks == 1 and len(w.posts) == 3                 # just the summary


def test_a_drop_is_escalated_and_nothing_is_held(tmp_path):
    w = fakes.FakeWorld([hidden(pick="drop", label_side="back")])
    ctx = make_turning(w, tmp_path / "r.json")
    run(ctx)
    assert ctx.stats["escalated_dropped"] == 1 and not w.holding and ctx.handler.put_backs == 0
    assert any("DROPPED" in p for p in w.posts)


def test_no_label_on_any_side_is_put_back_and_escalated(tmp_path):
    w = fakes.FakeWorld([hidden(label_side="bottom")])
    ctx = make_turning(w, tmp_path / "r.json")
    run(ctx)
    assert ctx.handler.put_backs == 1 and not w.holding
    assert ctx.stats["escalated_unread_turned"] == 1 and not notices(w)
    ctx2 = make_turning(w, tmp_path / "r.json")
    ctx2.handler = ctx.handler
    run(ctx2)
    assert ctx.handler.picks == 1                                        # not turned again
