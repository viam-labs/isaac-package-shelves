"""Restock the shelves: a seeded layout, fresh labels, placement, settling, and a manifest.

Pure layout (`plan`) is deterministic from a seed and testable without a sim. `restock`
drives the erh:isaac-sim world through its DoCommand (`do_command` is any async callable
taking a dict), so the same code runs from a probe script or inside the Viam module.

The manifest is ground truth for scoring later rounds (who each package is for, where it
ended up after physics). It is never an input to a robot program.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "shelf"))
import labels  # noqa: E402
import spec  # noqa: E402

POOL_JSON = spec.GENERATED / "packages" / "pool.json"
LABEL_ROOT = spec.GENERATED / "labels"

POST_CLEAR_MM = 78.0       # keep packages off the posts (70 mm post + margin)
GAP_MM = 15.0              # between neighbours on a level
SETBACK_MM = (20.0, 70.0)  # front face this far behind the shelf's front edge
HEADROOM_MM = 25.0         # under the next level's pan
DROP_MM = 3.0              # placed this far above the deck, then physics settles it
SIDEWAYS_P = 0.10          # share of cartons turned so the label faces along the shelf
YAW_JITTER_DEG = 5.0
PARK_ORIGIN_MM = (-2600.0, -2400.0)   # behind the station, out of every camera's view


def load_pool(path: Path = POOL_JSON) -> List[Dict[str, Any]]:
    return json.loads(path.read_text())["slots"]


@dataclass
class Placement:
    slot: str
    kind: str
    shelf: str
    level: int
    local_mm: List[float]          # shelf frame: x along width, y depth, z deck top + drop
    yaw_deg: float                 # world yaw of the package frame
    sideways: bool
    label_face_world: List[float]  # unit vector the label looks along (world)
    world_mm: List[float] = field(default_factory=list)


def _label_dir(slot: Dict[str, Any], yaw_deg: float) -> List[float]:
    if slot["label_face"] == "+z":
        return [0.0, 0.0, 1.0]
    a = math.radians(yaw_deg)
    # local -y rotated by yaw
    return [round(math.sin(a), 4), round(-math.cos(a), 4), 0.0]


def plan(cell: spec.Cell, pool: List[Dict[str, Any]], seed: int, count: int,
         shelves: Optional[List[str]] = None) -> List[Placement]:
    """Choose `count` slots and put each on a shelf level, packed along the width."""
    rng = random.Random(seed)
    targets = [s for s in cell.shelves if not shelves or s.name in shelves]
    chosen = rng.sample(pool, k=min(count, len(pool)))
    # big things first, so they get space
    chosen.sort(key=lambda s: -s["dims_mm"][0] * s["dims_mm"][1])
    # free intervals along the width, per (shelf, level)
    free: Dict[tuple, List[List[float]]] = {}
    for s in targets:
        for i in range(len(s.levels_mm)):
            free[(s.name, i)] = [[-s.width_mm / 2 + POST_CLEAR_MM, s.width_mm / 2 - POST_CLEAR_MM]]
    out: List[Placement] = []
    for slot in chosen:
        dx, dy, dz = slot["dims_mm"]
        flat = slot["label_face"] == "+z"
        sideways = (not flat) and rng.random() < SIDEWAYS_P
        along, deep = (dy, dx) if sideways else (dx, dy)
        options = []
        for s in targets:
            clears = s.clear_heights_mm()
            for i, top in enumerate(s.levels_mm):
                if dz + HEADROOM_MM > clears[i] or deep + SETBACK_MM[1] > s.depth_mm:
                    continue
                for lo, hi in free[(s.name, i)]:
                    if hi - lo >= along:
                        options.append((s, i, lo, hi))
        if not options:
            continue
        s, i, lo, hi = rng.choice(options)
        x0 = rng.uniform(lo, hi - along)
        x = x0 + along / 2
        # cut the interval
        ivals = free[(s.name, i)]
        for iv in ivals:
            if iv[0] == lo and iv[1] == hi:
                ivals.remove(iv)
                break
        if x0 - GAP_MM - lo > 30:
            ivals.append([lo, x0 - GAP_MM])
        if hi - (x0 + along + GAP_MM) > 30:
            ivals.append([x0 + along + GAP_MM, hi])
        setback = rng.uniform(*SETBACK_MM)
        y = setback + deep / 2
        jitter = rng.uniform(-YAW_JITTER_DEG, YAW_JITTER_DEG)
        # package local -y (its label face) looks out of the shelf front: yaw = facing + 90
        yaw = s.facing_deg + 90.0 + jitter + (rng.choice((-90.0, 90.0)) if sideways else 0.0)
        top = s.levels_mm[i]
        local = [round(x, 1), round(y, 1), round(top + DROP_MM, 1)]
        p = Placement(slot["name"], slot["kind"], s.name, i + 1, local, round(yaw % 360.0, 2),
                      sideways, _label_dir(slot, yaw))
        p.world_mm = [round(v, 1) for v in s.to_world(local)]
        out.append(p)
    return out


def park_positions(pool: List[Dict[str, Any]]) -> Dict[str, List[float]]:
    """Where each slot waits when it is not on a shelf: a grid on the floor."""
    out = {}
    for k, slot in enumerate(pool):
        row, col = divmod(k, 6)
        out[slot["name"]] = [PARK_ORIGIN_MM[0] - row * 550.0, PARK_ORIGIN_MM[1] + col * 650.0, DROP_MM]
    return out


def _tilt_deg(q_wxyz) -> float:
    w, x, y, z = q_wxyz
    # the body's z axis' angle from world z
    zz = 1 - 2 * (x * x + y * y)
    return math.degrees(math.acos(max(-1.0, min(1.0, zz))))


def _letterbox(img, w_mm: float, h_mm: float, px_per_mm: float = 6.0):
    """Fit IMG into a slot of w x h mm without distortion; transparent margins."""
    from PIL import Image  # noqa: PLC0415

    W, H = max(8, int(w_mm * px_per_mm)), max(8, int(h_mm * px_per_mm))
    im = img.copy()
    im.thumbnail((W, H), Image.LANCZOS)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(im.convert("RGBA"), ((W - im.width) // 2, (H - im.height) // 2))
    return out


def _covers(a: Dict[str, Any], b: Dict[str, Any], n: int = 15) -> float:
    """Fraction of decal a's rectangle that decal b's rectangle covers (same face only)."""
    if a["face"] != b["face"]:
        return 0.0
    import numpy as np  # noqa: PLC0415

    ca, ua, va = (np.array(a[k]) for k in ("centre_mm", "u", "v"))
    cb, ub, vb = (np.array(b[k]) for k in ("centre_mm", "u", "v"))
    hit = 0
    for i in range(n):
        for j in range(n):
            p = ca + ua * a["w"] * ((i + 0.5) / n - 0.5) + va * a["h"] * ((j + 0.5) / n - 0.5)
            q = p - cb
            hit += abs(q @ ub) <= b["w"] / 2 and abs(q @ vb) <= b["h"] / 2
    return hit / (n * n)


def dress(rng: random.Random, slot: Dict[str, Any], label_img, out_dir: Path, stem: str,
          wear_scale: float = 1.0) -> List[Dict[str, Any]]:
    """Choose what goes in each decal slot of one package and write its textures.

    Returns one record per slot: its texture file, and for anything visible its class
    (shipping_label / other_label / tape / grime / handwriting), what it is, the visible
    part of the slot in uv (the alpha box: a torn corner shrinks it), and for the shipping
    label the damage done to it."""
    import wear  # noqa: PLC0415

    decals = [dict(d) for d in slot["decals"]]
    blank = str(Path(load_pool_meta()["blank"]))
    label_slots = [d for d in decals if d["role"] == "label"]
    # the shipping label: usually square-on at the front, sometimes not
    ship_ok = [d for d in label_slots if d.get("ship_ok")]
    weights = {"F0": 0.5, "F1": 0.12, "F2": 0.1, "F3": 0.1, "T0": 0.08, "L0": 0.05, "R0": 0.05,
               "T1": 0.15, "T2": 0.15, "T3": 0.1}
    ship = rng.choices(ship_ok, weights=[weights.get(d["name"], 0.2) for d in ship_ok])[0]
    level = min(1.0, (rng.random() ** 1.6) * wear_scale)
    worn, record = wear.degrade_label(label_img, rng, level)
    ship.update({"class": "shipping_label", "kind": "shipping", "wear": record,
                 "image": _letterbox(worn, ship["w"], ship["h"])})
    # other labels: 0-3 of them, in slots other than the shipping label's
    # a sticker may overlap the shipping label's edge (it happens) but not bury it
    free = [d for d in label_slots if d is not ship and _covers(ship, d) <= 0.25]
    rng.shuffle(free)
    for d in free[:rng.choices([0, 1, 2, 3], weights=[0.25, 0.35, 0.25, 0.15])[0]]:
        im, kind = wear.sticker(rng)
        d.update({"class": "other_label", "kind": kind, "image": _letterbox(im, d["w"], d["h"])})
    # handwriting in one more free slot, sometimes
    rest = [d for d in free if "image" not in d]
    if rest and rng.random() < 0.3:
        d = rest[0]
        d.update({"class": "handwriting", "kind": "marker",
                  "image": _letterbox(wear.handwriting(rng), d["w"], d["h"])})
    for d in decals:
        if d["role"] == "tape" and rng.random() < (0.7 if d["name"] == "TAPE_TOP" else 0.3):
            d.update({"class": "tape", "kind": "tape",
                      "image": wear.tape(rng, int(d["w"] * 4), int(d["h"] * 4))})
        elif d["role"] == "grime":
            g = rng.random() * 0.9 * wear_scale
            if g > 0.15:
                d.update({"class": "grime", "kind": "grime", "level": round(g, 2),
                          "image": wear.grime(rng, (768, max(64, int(768 * d["h"] / max(d["w"], 1)))), g)})
    for d in decals:
        im = d.pop("image", None)
        if im is None:
            d["file"] = blank
            continue
        f = out_dir / f"{stem}_{d['name']}.png"
        im.save(f)
        d["file"] = str(f)
        d["uv_bbox"] = [round(v, 4) for v in (wear.alpha_bbox_uv(im) or [0, 0, 0, 0])]
    return decals


def load_pool_meta(path: Path = POOL_JSON) -> Dict[str, Any]:
    return json.loads(path.read_text())


def _prune_old_restocks(keep: int = 3) -> None:
    """Restocks write ~10-20 MB of textures each; keep the last few (Isaac may still be
    reading the current one)."""
    import shutil  # noqa: PLC0415

    dirs = sorted((p for p in LABEL_ROOT.glob("r*") if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for p in dirs[:-keep]:
        shutil.rmtree(p, ignore_errors=True)


async def _survey(do_command, placements, by_name, truth) -> List[Dict[str, Any]]:
    poses = await do_command({"command": "prop_poses", "names": [p.slot for p in placements]})
    poses = poses.get("props", poses)
    manifest = []
    for p in placements:
        got = poses.get(p.slot, {})
        pos = got.get("position_mm")
        q = got.get("orientation_wxyz")
        tilt = _tilt_deg(q) if q else None
        err = math.dist(pos[:2], p.world_mm[:2]) if pos else None
        dz = (pos[2] - (p.world_mm[2] - DROP_MM)) if pos else None
        manifest.append({
            "slot": p.slot, "kind": p.kind, "dims_mm": by_name[p.slot]["dims_mm"],
            "shelf": p.shelf, "level": p.level, "sideways": p.sideways,
            "label": truth[p.slot], "label_face_world": p.label_face_world,
            "planned_mm": p.world_mm, "planned_yaw_deg": p.yaw_deg,
            "settled_mm": [round(v, 1) for v in pos] if pos else None,
            "settled_wxyz": [round(v, 5) for v in q] if q else None,
            "xy_err_mm": round(err, 1) if err is not None else None,
            "z_err_mm": round(dz, 1) if dz is not None else None,
            "tilt_deg": round(tilt, 2) if tilt is not None else None,
            "ok": bool(pos) and err < 10 and abs(dz) < 10 and tilt < 5,
        })
    return manifest


async def restock(do_command: Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]],
                  seed: int, count: int = 12, shelves: Optional[List[str]] = None,
                  settle_s: float = 2.5, cell: Optional[spec.Cell] = None,
                  wear_scale: float = 1.0) -> Dict[str, Any]:
    cell = cell or spec.load()
    pool = load_pool()
    by_name = {s["name"]: s for s in pool}
    placements = plan(cell, pool, seed, count, shelves)
    restock_id = f"r{seed}-{int(time.time())}"
    rng = random.Random(seed * 7919 + 1)
    roster = labels.load_roster()
    out_dir = LABEL_ROOT / restock_id

    # 1. dress every placed package: fresh textures under new file names (RTX caches by
    #    path), set on both the colour and the coverage input of each decal slot
    textures, truth, dressing = [], {}, {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for n, p in enumerate(placements):
        slot = by_name[p.slot]
        data = labels.draw_label_data(rng, roster, f"PKG-{seed:04d}-{n:02d}", slot["label_stock"])
        truth[p.slot] = asdict(data)
        decals = dress(rng, slot, labels.render_label(data), out_dir, f"{n:02d}_{p.slot}", wear_scale)
        dressing[p.slot] = decals
        for d in decals:
            for inp in ("diffuse_texture", "opacity_texture"):
                textures.append({"shader": f"/World/{p.slot}/{d['shader']}", "input": inp,
                                 "file": d["file"]})
    if textures:
        await do_command({"command": "set_textures", "textures": textures})
    _prune_old_restocks(keep=3)

    # 2. park everything not used, then place the chosen ones
    used = {p.slot for p in placements}
    parks = park_positions(pool)
    moves = [{"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True}
             for n in by_name if n not in used]
    moves += [{"name": p.slot, "position_mm": p.world_mm, "yaw_deg": p.yaw_deg, "upright": True}
              for p in placements]
    placed = await do_command({"command": "place_props", "props": moves})
    placed = placed.get("placed", placed)
    placed = placed.get("placed", placed) if isinstance(placed, dict) else placed

    # 3. let physics settle, read where everything actually is, and re-place what did not
    #    arrive (the first restock after boot has been seen to leave packages parked)
    attempts = {p.slot: 1 for p in placements}
    for attempt in range(3):
        await asyncio.sleep(settle_s)
        manifest = await _survey(do_command, placements, by_name, truth)
        bad = [m["slot"] for m in manifest if not m["ok"]]
        if not bad or attempt == 2:
            break
        redo = [{"name": p.slot, "position_mm": p.world_mm, "yaw_deg": p.yaw_deg, "upright": True}
                for p in placements if p.slot in bad]
        await do_command({"command": "place_props", "props": redo})
        for n in bad:
            attempts[n] += 1
    for m in manifest:
        m["attempts"] = attempts[m["slot"]]
        m["decals"] = dressing[m["slot"]]
    result = {"restock_id": restock_id, "seed": seed, "count": len(placements),
              "place_report": placed if not isinstance(placed, list) else
              {"n": len(placed), "sample": placed[:2]},
              "label_dir": str(out_dir), "packages": manifest,
              "all_ok": all(m["ok"] for m in manifest)}
    (out_dir / "manifest.json").write_text(json.dumps(result, indent=1))
    return result


def obstacle_boxes(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each settled package as a world box {label, center_mm, dims_mm, yaw_deg}: what a motion
    request passes as WorldState, since packages are dynamic and not in the frame system."""
    out = []
    for m in manifest["packages"]:
        if not m.get("settled_mm") or not m.get("settled_wxyz"):
            continue
        w, x, y, z = m["settled_wxyz"]
        yaw = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
        cx, cy, cz = m["settled_mm"]
        out.append({"label": f"pkg-{m['slot']}", "center_mm": [cx, cy, cz + m["dims_mm"][2] / 2],
                    "dims_mm": list(m["dims_mm"]), "yaw_deg": round(yaw, 2)})
    return out

