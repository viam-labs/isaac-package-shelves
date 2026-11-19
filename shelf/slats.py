"""Slatted decks, the staging area, the infeed and the AprilTags: one geometry for the stage
(shelf/build_stage.py), the planner (scripts/gen_machine_config.py) and package-buddy.

The fork (shelf/build_tool.py) lifts packages from underneath: its tines (12 wide, 16
thick, 51.4 mm pitch) go into the gaps between 1" x 1" slats laid 1" apart (50.8 mm pitch).
The fork centre sits over a slat centre, the four tines in the gaps either side of the
slats at -1, 0 and +1 from it (docs/fork-infeed-plan.md section 7.5).

Shelf slats run front to back (shelf-local +y), `count` of them centred across the shelf.
Every `tag_every`th slat from the shelf's left (as seen from the front: local -x) carries
an AprilTag 36h11 on its front end face, id = 100 * shelf_index + 10 * level + k.

The staging area (extras.staging) is a stand beside the table with the same slats running
along world y, away from the arm; the tines enter from the arm's side (-y). Boxes come in
along +x on the infeed belt (extras.infeed) and slide across the slats to the stop rail at
the stand's +x edge, out of the tines' path. Its tags (ids from staging.tag_base) are on
the slats' near (arm-side, +y) end faces.

Coordinates are world mm unless a name says local. A tag record gives its centre, the
outward normal of the face it is on, and its "up" (the tag image's top edge direction).
"""
from __future__ import annotations

from typing import Dict, List

try:
    from . import spec
except ImportError:          # shelf/ on sys.path (build_stage.py, gen_machine_config.py)
    import spec  # type: ignore[no-redef]

DEFAULTS = {"size_mm": 25.4, "pitch_mm": 50.8, "count": 15, "end_inset_mm": 5.0,
            "tag_every": 6, "tag_family": "36h11"}


def cfg(cell: spec.Cell) -> Dict:
    return {**DEFAULTS, **cell.extras.get("slats", {})}


def across_offsets(count: int, pitch: float) -> List[float]:
    """Slat centres across a deck, centred on 0."""
    return [(i - (count - 1) / 2) * pitch for i in range(count)]


def shelf_slats(cell: spec.Cell, shelf: spec.Shelf) -> List[Dict]:
    """Every slat on every level of SHELF, in the shelf's LOCAL frame (mm)."""
    c = cfg(cell)
    sz, inset = c["size_mm"], c["end_inset_mm"]
    length = shelf.depth_mm - 2 * inset
    si = [s.name for s in cell.shelves].index(shelf.name)
    out = []
    for lv, top in enumerate(shelf.levels_mm, start=1):
        for k, x in enumerate(across_offsets(c["count"], c["pitch_mm"])):
            tag = (100 * si + 10 * lv + k // c["tag_every"]) if k % c["tag_every"] == 0 else None
            out.append({"label": f"slat-{lv}-{k:02d}", "level": lv, "index": k,
                        "center": [x, shelf.depth_mm / 2, top + sz / 2],
                        "dims": [sz, length, sz], "tag": tag})
    return out


def shelf_tags(cell: spec.Cell) -> List[Dict]:
    c = cfg(cell)
    out = []
    for s in cell.shelves:
        for sl in shelf_slats(cell, s):
            if sl["tag"] is None:
                continue
            x, _, z = sl["center"]
            face_local = (x, c["end_inset_mm"], z)              # the slat's front end face
            out.append({"id": sl["tag"], "where": f"{s.name} level {sl['level']} slat {sl['index']}",
                        "shelf": s.name, "level": sl["level"], "slat": sl["index"],
                        "center_mm": list(s.to_world(face_local)),
                        "normal": _dir(s, (0.0, -1.0, 0.0)), "up": [0.0, 0.0, 1.0],
                        "size_mm": c["size_mm"], "tag_size_mm": round(c["size_mm"] * 0.8, 2)})
    return out


def _dir(s: spec.Shelf, v) -> List[float]:
    a = s.to_world((v[0], v[1], 0.0))
    o = s.to_world((0.0, 0.0, 0.0))
    return [round(a[0] - o[0], 9), round(a[1] - o[1], 9), float(v[2]) if len(v) > 2 else 0.0]


def staging(cell: spec.Cell) -> Dict | None:
    """The staging stand: its slats (world boxes), stop rail, stand body and tags."""
    st = cell.extras.get("staging")
    if not st:
        return None
    c = cfg(cell)
    sz = c["size_mm"]
    cx = float(st["center_x_mm"])
    near, far = float(st["near_y_mm"]), float(st["far_y_mm"])     # near: the arm's side
    top = float(st["stand_top_mm"])
    xs = [cx + o for o in across_offsets(int(st["count"]), c["pitch_mm"])]
    slats, tags = [], []
    for k, x in enumerate(xs):
        slats.append({"label": f"staging-slat-{k:02d}", "index": k,
                      "center": [x, (near + far) / 2, top + sz / 2],
                      "dims": [sz, abs(near - far), sz]})
        if k % c["tag_every"] == 0:
            tags.append({"id": int(st.get("tag_base", 90)) + k // c["tag_every"],
                         "where": f"staging slat {k}", "shelf": "staging", "level": 0, "slat": k,
                         "center_mm": [x, near, top + sz / 2], "normal": [0.0, 1.0, 0.0],
                         "up": [0.0, 0.0, 1.0], "size_mm": sz, "tag_size_mm": round(sz * 0.8, 2)})
    lo, hi = min(xs) - sz / 2, max(xs) + sz / 2
    rail = st.get("rail_mm", [20.0, 40.0])                       # thickness, height above slats
    # the rail's inner face one gap past the last slat's edge (26 mm): an outer tine of a
    # fork centred on the last-but-one slat clears it (Fable geometry review, finding 1)
    rail_in = hi + float(st.get("rail_gap_mm", 26.0))
    rail_box = {"label": "staging-rail", "center": [rail_in + rail[0] / 2, (near + far) / 2,
                                                     (top + top + sz + rail[1]) / 2],
                "dims": [rail[0], abs(near - far), sz + rail[1]]}      # stands on the stand
    stand = {"label": "staging-stand", "center": [(lo - 2.0 + rail_in + rail[0]) / 2, (near + far) / 2, top / 2],
             "dims": [rail_in + rail[0] - (lo - 2.0), abs(near - far) + 20.0, top]}
    # fork centres whose outer tines (centre +-83.1) clear the belt and the rail
    fork_x = [x for x in xs if x - 83.1 > lo + 2.0 and x + 83.1 < rail_in - 3.0]
    return {"slats": slats, "tags": tags, "rail": rail_box, "stand": stand,
            "slat_top_mm": top + sz, "x_range_mm": [lo, hi], "near_y_mm": near, "far_y_mm": far,
            "slat_x_mm": xs, "fork_x_mm": fork_x, "rail_x_mm": rail_in}


def infeed(cell: spec.Cell) -> Dict | None:
    """The infeed belt: a box whose top is level with the staging slat tops."""
    f = cell.extras.get("infeed")
    st = staging(cell)
    if not f or not st:
        return None
    x0, x1 = float(f["from_x_mm"]), st["x_range_mm"][0] - 4.0
    w, y = float(f["width_mm"]), float(f["y_mm"])
    top = st["slat_top_mm"]
    th = 60.0
    return {"belt": {"label": "infeed-belt", "center": [(x0 + x1) / 2, y, top - th / 2],
                     "dims": [x1 - x0, w, th]},
            "frame": {"label": "infeed-frame", "center": [(x0 + x1) / 2, y, (top - th) / 2],
                      "dims": [x1 - x0, w + 40.0, top - th]},
            "top_mm": top, "x_range_mm": [x0, x1], "y_mm": y, "width_mm": w,
            "drop_mm": [x0 + 250.0, y, top]}


def all_tags(cell: spec.Cell) -> List[Dict]:
    st = staging(cell)
    return shelf_tags(cell) + (st["tags"] if st else [])
