"""P4 (docs/hallway-monitor-plan.md): replay recorded hall-camera frames through package-buddy's
shelf_watch core, with the engine's camera noise applied offline per seed, and score its
events against the people log.

    .venv/bin/python probes/watch_replay.py .scratch/hall/rec/seed-* [--no-noise] [--json out.json]

Noise: the hall cameras' block of cell.json extras.noise through viam-isaac-sim's
isaac_module/noise.py (the same function the engine runs live); the pose error is applied by
giving the monitor a configured pose that is off by the drawn error, which calibration must
take out (gate: 10 mm, 0.3 deg).

A detection matches a truth action: same unit and level, within 150 mm along the deck, and
from 0 to 30 s (60 s for moves) after the action (wall time).
"""
import argparse
import io
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path[:0] = [str(REPO / "shelf"), str(REPO / "scripts"), str(Path.home() / "viam/package-buddy/src"),
                str(Path.home() / "viam/wt-isaac-sim-xarm6/src")]
import spec  # noqa: E402
from gen_machine_config import shelf_watch_config  # noqa: E402
from package_buddy.watch import core  # noqa: E402

try:
    from isaac_module import noise as engine_noise  # noqa: E402
except Exception as e:  # noqa: BLE001
    engine_noise = None
    NOISE_ERR = str(e)

ADD_S, MOVE_S, ALONG_MM = 30.0, 60.0, 150.0
TRANSIENT_S = 25.0      # about two capture rounds at the recorded ~11 s cadence


def truth_changes(events):
    """(kind, unit, level, y, t, slot, action index) for every add and removal in the log."""
    out = []
    for e in events:
        t = e["wall_ms"] / 1000.0
        if e["action"] in ("take", "move"):
            f = e["from"]
            out.append(("removed", f["shelf"], int(f["level"]), f["world_mm"][1], t, e["slot"], e["i"]))
        if e["action"] in ("put", "move"):
            to = e["to"]
            out.append(("added", to["shelf"], int(to["level"]), (to.get("settled_mm") or to["planned_mm"])[1], t,
                        e["slot"], e["i"]))
    return out


def score(events, dets, blind=(), armed_t=0.0):
    if isinstance(blind, tuple) and len(blind) == 2 and isinstance(blind[1], list):
        blind, spots = blind
    else:
        spots = []
    """`blind`: (unit, level) decks the cameras can't watch (seen < 40 % of captures);
    `armed_t`: before this the monitor was still adopting the starting state. Truth there is
    reported, not scored."""
    allt = truth_changes(events)
    # put and taken again within TRANSIENT_S (the person still in front for most of it): no
    # camera sees it; reported, not scored
    transient = set()
    for a in allt:
        if a[0] != "added":
            continue
        for b in allt:
            if b[0] == "removed" and b[5] == a[5] and 0 < b[4] - a[4] < TRANSIENT_S:
                transient |= {a, b}
    def hidden(tr):
        return (tr[1], tr[2]) in blind or any(u == tr[1] and lv == tr[2] and y0 - 60 <= tr[3] <= y1 + 60
                                               for u, lv, y0, y1 in spots)
    truth = [tr for tr in allt if not hidden(tr) and tr[4] >= armed_t and tr not in transient]
    unscored = [tr for tr in allt if tr not in truth]
    moves = {e["i"]: e for e in events if e["action"] == "move"}

    def ok(tr, unit, level, y, t, win):
        return tr[1] == unit and tr[2] == level and abs(tr[3] - y) <= ALONG_MM and 0 <= t - tr[4] <= win

    hit = {}                       # truth index -> detection
    used = set()
    wrong, moved_ok = [], 0
    for di, d in enumerate(dets):
        if d["kind"] == "moved":
            s = d["src"]
            src = next((k for k, tr in enumerate(truth) if k not in hit and tr[0] == "removed"
                        and ok(tr, s["unit"], s["level"], (s["y0"] + s["y1"]) / 2, d["t"], MOVE_S)), None)
            dst = next((k for k, tr in enumerate(truth) if k not in hit and tr[0] == "added"
                        and ok(tr, d["unit"], d["level"], d["y"], d["t"], MOVE_S)), None)
            if src is not None:
                hit[src] = di
            if dst is not None:
                hit[dst] = di
            if src is not None or dst is not None:
                used.add(di)
            if src is not None and dst is not None:
                if truth[src][5] != truth[dst][5]:
                    wrong.append((truth[src][5], truth[dst][5]))
                elif truth[src][6] == truth[dst][6]:
                    moved_ok += 1
            continue
        win = ADD_S
        k = next((k for k, tr in enumerate(truth) if k not in hit and tr[0] == d["kind"]
                  and ok(tr, d["unit"], d["level"], d["y"], d["t"], win)), None)
        if k is None:      # a slow one: a move's half is still within its window
            k = next((k for k, tr in enumerate(truth) if k not in hit and tr[0] == d["kind"]
                      and tr[6] in moves and ok(tr, d["unit"], d["level"], d["y"], d["t"], MOVE_S)), None)
        if k is not None:
            hit[k] = di
            used.add(di)
        elif any(tr[0] == d["kind"] and ok(tr, d["unit"], d["level"], d["y"], d["t"], MOVE_S) for tr in unscored):
            used.add(di)       # a true detection of something not scored (transient, before armed)
    callable_moves = [e for e in moves.values() if e["from"]["shelf"] == e["to"]["shelf"]
                      and e["wall_ms"] / 1000.0 >= armed_t
                      and all(any(tr[0] == half and tr[6] == e["i"] for tr in truth) for half in ("added", "removed"))]
    adds = [k for k, tr in enumerate(truth) if tr[0] == "added"]
    rems = [k for k, tr in enumerate(truth) if tr[0] == "removed"]
    return {
        "actions": len(events), "moves": len(callable_moves), "moves_all": len(moves),
        "adds": len(adds), "adds_found": sum(k in hit for k in adds),
        "removes": len(rems), "removes_found": sum(k in hit for k in rems),
        "moves_as_moves": moved_ok, "wrong_transfers": wrong,
        "false": [dets[i] for i in range(len(dets)) if i not in used],
        "missed": [truth[k] for k in range(len(truth)) if k not in hit],
        "unscored": unscored,
    }


def replay(rec: Path, cell, cfg, use_noise: bool, seed_offset: int = 0):
    cams = {c["name"]: c for c in cfg["cameras"]}
    units = [core.Unit.from_config(u) for u in cfg["units"]]
    planes = core.structure_planes(units, cfg.get("back_wall_x_mm"))
    sigma = core.Sigma(**cfg.get("sigma", {}))
    nz = (cell.extras.get("noise") or {})
    ncfg = engine_noise.NoiseConfig.from_attrs({"enabled": True, "seed": int(nz.get("seed", 0)) + seed_offset,
                                                **{k: v for k, v in nz.get("hall", {}).items() if not k.startswith("_")}}) \
        if use_noise else None
    hall = {}
    calib = {}
    # recorded with the engine's noise on: the frames already carry it (and the cameras their
    # pose error); the true poses are in poses.json
    poses = json.loads((rec / "poses.json").read_text()) if (rec / "poses.json").exists() else {}
    live_noise = any(p.get("pose_error") for p in poses.values())
    if live_noise:
        ncfg = None
    rounds = [json.loads(line) for line in (rec / "frames.jsonl").read_text().splitlines() if line.strip()]
    w = core.Watcher()
    dets = []
    t_obs = 0.0
    for r in rounds:
        for name, stem in r["files"].items():
            c = cams[name]
            depth = np.load(rec / "frames" / f"{stem}.npz")["depth"].astype(float)
            rgb = np.asarray(Image.open(rec / "frames" / f"{stem}.jpg").convert("RGB"))
            if ncfg is not None:
                rgb, dm = engine_noise.apply(rgb, depth / 1000.0, ncfg, ncfg.rng(name, r["round"]))
                depth = np.round(dm * 1000.0)
            if name not in hall:
                assumed = dict(c)
                if ncfg is not None and ncfg.pose_mm + ncfg.pose_deg > 0:
                    e2, t2, drawn = engine_noise.pose_error([v / 1000 for v in c["eye_mm"]],
                                                            [v / 1000 for v in c["target_mm"]], ncfg, name)
                    assumed = {**c, "eye_mm": [v * 1000 for v in e2], "target_mm": [v * 1000 for v in t2]}
                cam0 = core.HallCam.from_config(assumed)
                truth_cam = core.HallCam.from_config(c)
                if live_noise and name in poses:
                    p = poses[name]
                    truth_cam = core.HallCam(name, c["unit"], np.asarray(p["position_mm"], float),
                                             np.column_stack([p["x_axis"], [-v for v in p["y_axis"]],
                                                              [-v for v in p["z_axis"]]]),
                                             cam0.width, cam0.height, cam0.fx)
                fit = core.calibrate(cam0, depth, planes)
                cam = fit["camera"]
                dR = cam.R @ truth_cam.R.T
                calib[name] = {"before_mm": float(np.linalg.norm(cam0.eye - truth_cam.eye)),
                               "before_deg": math.degrees(math.acos(max(-1, min(1, (np.trace(cam0.R @ truth_cam.R.T) - 1) / 2)))),
                               "after_mm": float(np.linalg.norm(cam.eye - truth_cam.eye)),
                               "after_deg": math.degrees(math.acos(max(-1, min(1, (np.trace(dR) - 1) / 2)))),
                               "rms_mm": fit["rms_mm"], "points": fit["points"]}
                hall[name] = (cam, [d for u in units if u.name == c["unit"] for d in u.decks()])
            cam, decks = hall[name]
            t0 = time.time()
            obs = core.observe(cam, depth, rgb, decks, sigma)
            t_obs += time.time() - t0
            for ev in w.update(obs, r["wall_ms"] / 1000.0):
                dets.append(ev.as_dict())
    for ev in w.flush():
        dets.append(ev.as_dict())
    n_obs = {}
    for name, (cam, decks) in hall.items():
        for dk in decks:
            n_obs[(dk.unit, dk.level)] = len(rounds)
    blind = {k for k, ds in w.decks.items() if float(np.median(ds.seen)) < 0.4 * n_obs.get(k, 1)}
    # spots within a watched deck that are hidden most of the time (the arm in front of
    # shelf-a's middle): (unit, level, y0, y1)
    spots = []
    for k, ds in w.decks.items():
        if k in blind:
            continue
        dk = next(d for (cam, decks) in hall.values() for d in decks if (d.unit, d.level) == k)
        hidden = ds.seen < 0.4 * n_obs.get(k, 1)
        for a, b in core._runs(hidden, 1):
            spots.append((k[0], k[1], dk.y0 + a * 20.0, dk.y0 + b * 20.0))
    blind = (blind, spots)
    armed_t = rounds[min(len(rounds) - 1, w.m)]["wall_ms"] / 1000.0 if rounds else 0.0
    return dets, calib, len(rounds), t_obs, blind, armed_t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("recs", nargs="+")
    ap.add_argument("--no-noise", action="store_true")
    ap.add_argument("--json", default="")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    cell = spec.load()
    cfg = shelf_watch_config(cell)
    if not a.no_noise and engine_noise is None:
        raise SystemExit(f"engine noise unavailable: {NOISE_ERR}")
    tot = {"actions": 0, "moves": 0, "adds": 0, "adds_found": 0, "removes": 0, "removes_found": 0,
           "moves_as_moves": 0, "wrong_transfers": 0, "false": 0, "unscored": 0}
    worst = {"mm": 0.0, "deg": 0.0}
    report = []
    for i, rp in enumerate(a.recs):
        rec = Path(rp)
        if not (rec / "events.json").exists():
            print(f"{rec.name}: no events.json (still recording?)")
            continue
        events = json.loads((rec / "events.json").read_text())
        dets, calib, n, t_obs, blind, armed_t = replay(rec, cell, cfg, not a.no_noise, seed_offset=i)
        s = score(events, dets, blind, armed_t)
        for k in tot:
            tot[k] += len(s[k]) if isinstance(s[k], list) else s[k]
        for c in calib.values():
            worst["mm"] = max(worst["mm"], c["after_mm"])
            worst["deg"] = max(worst["deg"], c["after_deg"])
        print(f"{rec.name}: {s['actions']} actions ({s['moves']} moves), {n} rounds, observe {1000 * t_obs / max(1, 4 * n):.0f} ms/frame; "
              f"adds {s['adds_found']}/{s['adds']}, removes {s['removes_found']}/{s['removes']}, "
              f"moves {s['moves_as_moves']}/{s['moves']}, wrong {len(s['wrong_transfers'])}, false {len(s['false'])}; "
              f"unscored {len(s['unscored'])} (blind decks {sorted(blind[0])}, hidden spots {[(u, lv, round(a), round(b)) for u, lv, a, b in blind[1]]})")
        for name, c in calib.items():
            print(f"   calib {name}: {c['before_mm']:.1f} mm / {c['before_deg']:.2f} deg -> "
                  f"{c['after_mm']:.1f} mm / {c['after_deg']:.2f} deg (rms {c['rms_mm']:.1f}, {c['points']} pts)")
        if a.v:
            for m in s["missed"]:
                print("   missed", m)
            for f in s["false"]:
                print("   false", {k: (round(v, 1) if isinstance(v, float) else v) for k, v in f.items() if k in ("kind", "t", "unit", "level", "y", "height")})
            for wt in s["wrong_transfers"]:
                print("   wrong transfer", wt)
        report.append({"rec": rec.name, "score": {k: v for k, v in s.items()}, "calib": calib, "dets": dets})
    if tot["actions"]:
        ar = (tot["adds_found"] + tot["removes_found"]) / max(1, tot["adds"] + tot["removes"])
        mr = tot["moves_as_moves"] / max(1, tot["moves"])
        fr = tot["false"] / tot["actions"] * 100
        print(f"TOTAL {tot['actions']} actions: add/remove recall {ar:.1%} ({tot['adds_found'] + tot['removes_found']}/"
              f"{tot['adds'] + tot['removes']}), move recall {mr:.1%} ({tot['moves_as_moves']}/{tot['moves']}), "
              f"wrong transfers {tot['wrong_transfers']}, false {tot['false']} ({fr:.1f} per 100 actions), "
              f"unscored {tot['unscored']} (blind decks / before armed); "
              f"calibration worst {worst['mm']:.1f} mm / {worst['deg']:.2f} deg")
        gate = ar >= 0.95 and mr >= 0.85 and tot["wrong_transfers"] == 0 and fr <= 1.0 and worst["mm"] <= 10 and worst["deg"] <= 0.3
        print("GATE", "PASS" if gate else "FAIL")
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1, default=float))


if __name__ == "__main__":
    main()
