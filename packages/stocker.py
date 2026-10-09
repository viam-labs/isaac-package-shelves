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


# Test-time random weights (restock masses="random"), per kind, within the xArm6's 5 kg
# payload less the AS1200's 0.61 kg. PLAN.md 4.1's ranges; the pool's own masses are the
# default ("pool").
MASS_RANGES_KG = {"small": (0.3, 1.5), "medium": (1.0, 3.0), "large": (2.0, 4.0),
                  "envelope": (0.05, 0.25), "mailer": (0.1, 0.5)}


def masses_for(placed: List[str], by_name: Dict[str, Dict[str, Any]], seed: int,
               mode: str = "pool") -> Dict[str, float]:
    """Each placed package's mass: the pool's, or ("random") drawn per kind from
    MASS_RANGES_KG, seeded by the restock seed so a trial repeats."""
    if mode not in ("pool", "random"):
        raise ValueError(f"masses must be 'pool' or 'random', not {mode!r}")
    rng = random.Random(seed * 104729 + 17)
    out = {}
    for name in placed:
        slot = by_name[name]
        if mode == "random":
            lo, hi = MASS_RANGES_KG[slot["kind"]]
            out[name] = round(rng.uniform(lo, hi), 3)
        else:
            out[name] = float(slot["mass_kg"])
    return out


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
    # clutter layout only: the full orientation it is dropped with, which layer of a pile
    # it is in (0 = on the deck), and what it was stacked on
    orientation_wxyz: Optional[List[float]] = None
    layer: int = 0
    on: Optional[str] = None
    pose: str = "upright"          # upright | tilted | side | end


def _label_dir(slot: Dict[str, Any], yaw_deg: float) -> List[float]:
    if slot["label_face"] == "+z":
        return [0.0, 0.0, 1.0]
    a = math.radians(yaw_deg)
    # local -y rotated by yaw
    return [round(math.sin(a), 4), round(-math.cos(a), 4), 0.0]


def plan(cell: spec.Cell, pool: List[Dict[str, Any]], seed: int, count: int,
         shelves: Optional[List[str]] = None, levels: Optional[List[int]] = None,
         kinds: Optional[List[str]] = None, sideways: bool = True,
         turn_p: Optional[float] = None, away_p: float = 0.0) -> List[Placement]:
    """Choose `count` slots and put each on a shelf level, packed along the width.

    Test-setup filters (a scene for a demo or a gate; defaults leave the seeded layout
    unchanged): `levels` (1-based) to use, `kinds` slot-name prefixes to choose from
    ("carton", "envelope", "mailer"), `sideways=False` to keep every label facing out."""
    rng = random.Random(seed)
    targets = [s for s in cell.shelves if not shelves or s.name in shelves]
    source = [p for p in pool if not kinds or any(p["name"].startswith(k) for k in kinds)]
    chosen = rng.sample(source, k=min(count, len(source)))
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
        turned = (not flat) and rng.random() < (SIDEWAYS_P if turn_p is None else turn_p) and sideways
        # label to the back (test-time, away_p > 0; the default draws nothing more, so the
        # seeded layouts are unchanged)
        away = (not flat) and (not turned) and away_p > 0 and rng.random() < away_p
        along, deep = (dy, dx) if turned else (dx, dy)
        options = []
        for s in targets:
            clears = s.clear_heights_mm()
            for i, top in enumerate(s.levels_mm):
                if dz + HEADROOM_MM > clears[i] or deep + SETBACK_MM[1] > s.depth_mm:
                    continue
                if levels and (i + 1) not in levels:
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
        yaw = s.facing_deg + 90.0 + jitter + (rng.choice((-90.0, 90.0)) if turned else 0.0) + (180.0 if away else 0.0)
        top = s.levels_mm[i]
        local = [round(x, 1), round(y, 1), round(top + DROP_MM, 1)]
        p = Placement(slot["name"], slot["kind"], s.name, i + 1, local, round(yaw % 360.0, 2),
                      turned or away, _label_dir(slot, yaw))
        p.world_mm = [round(v, 1) for v in s.to_world(local)]
        out.append(p)
    return out


# --------------------------------------------------------------------------- clutter

def _qmul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return [w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2, w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2]


def _qrot(q, v):
    w, x, y, z = q
    return [(1 - 2 * (y * y + z * z)) * v[0] + 2 * (x * y - w * z) * v[1] + 2 * (x * z + w * y) * v[2],
            2 * (x * y + w * z) * v[0] + (1 - 2 * (x * x + z * z)) * v[1] + 2 * (y * z - w * x) * v[2],
            2 * (x * z - w * y) * v[0] + 2 * (y * z + w * x) * v[1] + (1 - 2 * (x * x + y * y)) * v[2]]


def _qaxis(axis, deg):
    h = math.radians(deg) / 2
    n = math.sqrt(sum(a * a for a in axis))
    return [math.cos(h)] + [a / n * math.sin(h) for a in axis]


def _footprint(dims, pose):
    """(along x, along y, height) of a package lying in POSE, before yaw."""
    dx, dy, dz = dims
    if pose == "side":      # rolled 90 about its x axis: height becomes dy
        return dx, dz, dy
    if pose == "end":       # rolled 90 about its y axis
        return dz, dy, dx
    return dx, dy, dz


def plan_clutter(cell: spec.Cell, pool: List[Dict[str, Any]], seed: int, count: int,
                 shelves: Optional[List[str]] = None, levels: Optional[List[int]] = None,
                 kinds: Optional[List[str]] = None) -> List[Placement]:
    """A cluttered restock: any yaw, some tilted or lying on a side or end, packed tight two
    rows deep, smaller packages stacked on larger ones where the headroom allows, flat mail
    heaped. Physics settles it all; the manifest reports where things came to rest.
    `levels` / `kinds`: the same test-setup filters as plan()."""
    rng = random.Random(seed)
    targets = [s for s in cell.shelves if not shelves or s.name in shelves]
    source = [p for p in pool if not kinds or any(p["name"].startswith(k) for k in kinds)]
    chosen = rng.sample(source, k=min(count, len(source)))
    chosen.sort(key=lambda s: -s["dims_mm"][0] * s["dims_mm"][1])
    # ground items per (shelf, level): list of (x0, x1, y0, y1, height, placement)
    ground: Dict[tuple, list] = {(s.name, i): [] for s in targets for i in range(len(s.levels_mm))}
    out: List[Placement] = []

    def world_q(s, yaw_local, pose, tilt):
        # local package frame -> shelf frame: yaw about z; facing: label face (-y) out of
        # the shelf front is yaw_local = 0
        q = _qaxis((0, 0, 1), s.facing_deg + 90.0 + yaw_local)
        if pose == "side":
            q = _qmul(q, _qaxis((1, 0, 0), rng.choice((90, -90))))
        elif pose == "end":
            q = _qmul(q, _qaxis((0, 1, 0), rng.choice((90, -90))))
        elif pose == "tilted":
            q = _qmul(q, _qaxis((rng.uniform(-1, 1), rng.uniform(-1, 1), 0), tilt))
        return q

    def origin_for(s, centre_local, q, dz):
        """World origin (bottom centre in the package's own frame) that puts the box's
        centre at CENTRE_LOCAL (shelf frame) when turned by q."""
        cw = s.to_world(centre_local)
        off = _qrot(q, (0.0, 0.0, dz / 2))
        return [round(cw[i] - off[i], 1) for i in range(3)]

    for slot in chosen:
        flat = slot["label_face"] == "+z"
        r = rng.random()
        pose = "upright" if flat or r < 0.7 else ("tilted" if r < 0.88 else rng.choice(("side", "end")))
        tilt = rng.uniform(10, 35)
        fx, fy, fh = _footprint(slot["dims_mm"], pose)
        yaw_local = rng.uniform(-180, 180)
        # axis-aligned extent of the yawed footprint in the shelf frame
        c, sn = abs(math.cos(math.radians(yaw_local))), abs(math.sin(math.radians(yaw_local)))
        ex, ey = fx * c + fy * sn, fx * sn + fy * c
        placed = False
        # stack on something, sometimes (always worth trying for flat mail)
        if rng.random() < (0.6 if flat else 0.35):
            bases = [(k, g) for k, items in ground.items() for g in items
                     if g[5].pose in ("upright", "stacked") and g[1] - g[0] >= ex * 0.7
                     and g[3] - g[2] >= ey * 0.7]
            rng.shuffle(bases)
            for (sname, lvl), g in bases:
                s = cell.shelf(sname)
                clear = s.clear_heights_mm()[lvl]
                base_top = g[4]   # top of the base, above the deck
                if base_top + fh + HEADROOM_MM > clear:
                    continue
                bx, by = (g[0] + g[1]) / 2, (g[2] + g[3]) / 2
                centre = [bx + rng.uniform(-0.25, 0.25) * (g[1] - g[0]),
                          by + rng.uniform(-0.25, 0.25) * (g[3] - g[2]),
                          s.levels_mm[lvl] + base_top + 6.0 + fh / 2]
                q = world_q(s, yaw_local, "upright", 0)
                p = Placement(slot["name"], slot["kind"], s.name, lvl + 1, [round(v, 1) for v in centre],
                              0.0, False, [0, 0, 1] if flat else [0, -1, 0],
                              orientation_wxyz=[round(v, 6) for v in q], layer=g[5].layer + 1,
                              on=g[5].slot, pose="stacked")
                p.world_mm = origin_for(s, centre, q, slot["dims_mm"][2])
                out.append(p)
                # what sits on top can itself be a base, for 3-high piles
                ground[(sname, lvl)].append((centre[0] - ex / 2, centre[0] + ex / 2, centre[1] - ey / 2,
                                             centre[1] + ey / 2, base_top + fh, p))
                placed = True
                break
        if placed:
            continue
        # on the deck: tight, two rows deep
        for _ in range(40):
            s = rng.choice(targets)
            lvl = rng.randrange(len(s.levels_mm))
            if levels and (lvl + 1) not in levels:
                continue
            if fh + HEADROOM_MM > s.clear_heights_mm()[lvl]:
                continue
            x = rng.uniform(-s.width_mm / 2 + POST_CLEAR_MM + ex / 2, s.width_mm / 2 - POST_CLEAR_MM - ex / 2)
            y = rng.uniform(10 + ey / 2, s.depth_mm - 10 - ey / 2)
            gap = rng.uniform(0, 10)
            hit = any(not (x + ex / 2 + gap <= g[0] or x - ex / 2 - gap >= g[1] or
                           y + ey / 2 + gap <= g[2] or y - ey / 2 - gap >= g[3])
                      for g in ground[(s.name, lvl)] if g[5].layer == 0)
            if hit:
                continue
            # a tilted box is dropped from higher so its low corner clears the deck
            drop = DROP_MM + (0.45 * max(fx, fy) * math.sin(math.radians(tilt)) if pose == "tilted" else 0)
            centre = [x, y, s.levels_mm[lvl] + drop + fh / 2]
            q = world_q(s, yaw_local, pose, tilt)
            p = Placement(slot["name"], slot["kind"], s.name, lvl + 1, [round(v, 1) for v in centre],
                          0.0, False, [0, 0, 1] if flat else [0, -1, 0],
                          orientation_wxyz=[round(v, 6) for v in q], layer=0, pose=pose)
            p.world_mm = origin_for(s, centre, q, slot["dims_mm"][2])
            out.append(p)
            ground[(s.name, lvl)].append((x - ex / 2, x + ex / 2, y - ey / 2, y + ey / 2, fh, p))
            break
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


async def _place_in_layers(do_command, placements, by_name, truth, park_moves, settle_s, cell):
    """Clutter: drop the deck layer (and park the rest), let it settle, then put each higher
    layer on where its base actually came to rest, settle, and so on. Placed all at once, a
    stacked package would land where its base was planned to be, not where it slid to."""
    by_slot = {p.slot: p for p in placements}
    layers = sorted({p.layer for p in placements})
    for layer in layers:
        moves = list(park_moves) if layer == layers[0] else []
        for p in (p for p in placements if p.layer == layer):
            if p.on:
                base = by_slot[p.on]
                got = (await do_command({"command": "prop_poses", "names": [p.on]}))
                got = got.get("props", got).get(p.on, {})
                if got.get("position_mm") and got.get("orientation_wxyz"):
                    bdx, bdy, bdz = by_name[p.on]["dims_mm"]
                    top = max(got["position_mm"][2] + _qrot(got["orientation_wxyz"], (sx * bdx / 2, sy * bdy / 2, bdz))[2]
                              for sx in (-1, 1) for sy in (-1, 1))
                    shift = [got["position_mm"][i] - base.world_mm[i] for i in range(2)]
                    p.world_mm = [round(p.world_mm[0] + shift[0], 1), round(p.world_mm[1] + shift[1], 1),
                                  round(top + 6.0, 1)]
            moves.append({"name": p.slot, "position_mm": p.world_mm,
                          "orientation_wxyz": p.orientation_wxyz})
        if moves:
            await do_command({"command": "place_props", "props": moves})
        await asyncio.sleep(settle_s)
    # still moving? look twice
    first = await _survey(do_command, placements, by_name, truth, clutter=cell)
    await asyncio.sleep(0.8)
    manifest = await _survey(do_command, placements, by_name, truth, clutter=cell)
    before = {m["slot"]: m["settled_mm"] for m in first}
    for m in manifest:
        a, b = before.get(m["slot"]), m["settled_mm"]
        m["still_moving"] = bool(a and b and math.dist(a, b) > 2.0)
        m["ok"] = m["ok"] and not m["still_moving"]
    return manifest, {p.slot: 1 for p in placements}


async def _survey(do_command, placements, by_name, truth, clutter=None) -> List[Dict[str, Any]]:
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
            "layer": p.layer, "on": p.on, "pose": p.pose,
        })
        if clutter is not None and pos:
            # in a pile, where it was planned is not the test: it is on its shelf, above the
            # deck it was put on and below the next, not on the floor
            s = clutter.shelf(p.shelf)
            top = s.levels_mm[p.level - 1]
            manifest[-1]["ok"] = bool(pos[2] > top - 20 and pos[2] < top + s.clear_heights_mm()[p.level - 1])
    return manifest


async def restock(do_command: Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]],
                  seed: int, count: int = 12, shelves: Optional[List[str]] = None,
                  settle_s: float = 2.5, cell: Optional[spec.Cell] = None,
                  wear_scale: float = 1.0, layout: str = "tidy",
                  levels: Optional[List[int]] = None, kinds: Optional[List[str]] = None,
                  sideways: bool = True, masses: str = "pool", turn_p: Optional[float] = None,
                  away_p: float = 0.0) -> Dict[str, Any]:
    cell = cell or spec.load()
    pool = load_pool()
    by_name = {s["name"]: s for s in pool}
    if layout == "clutter":
        placements = plan_clutter(cell, pool, seed, count, shelves, levels, kinds)
    else:
        placements = plan(cell, pool, seed, count, shelves, levels, kinds, sideways, turn_p, away_p)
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

    # 2. weigh them (test-time: the robot never reads this), park everything not used, then
    #    place the chosen ones
    used = {p.slot for p in placements}
    weights = masses_for([p.slot for p in placements], by_name, seed, masses)
    if weights:
        got = await do_command({"command": "set_masses", "masses": weights})
        bad = {k: v for k, v in (got.get("masses") or {}).items() if v.get("error")}
        if bad:
            raise RuntimeError(f"set_masses failed: {bad}")
    parks = park_positions(pool)
    moves = [{"name": n, "position_mm": parks[n], "yaw_deg": 0.0, "upright": True}
             for n in by_name if n not in used]
    if layout == "clutter":
        manifest, attempts = await _place_in_layers(do_command, placements, by_name, truth, moves,
                                                    settle_s, cell)
    else:
        moves += [{"name": p.slot, "position_mm": p.world_mm, "yaw_deg": p.yaw_deg, "upright": True}
                  for p in placements]
        await do_command({"command": "place_props", "props": moves})

        # 3. let physics settle, read where everything actually is, and re-place what did
        #    not arrive (the first restock after boot has been seen to leave packages parked)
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
        m["mass_kg"] = weights.get(m["slot"])
    result = {"restock_id": restock_id, "seed": seed, "count": len(placements), "layout": layout,
              "masses": masses,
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

