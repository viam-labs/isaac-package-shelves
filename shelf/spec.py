"""The cell's geometry, in one place: shelves, the station (table + arm) and mount offsets.

`configs/cell.json` is the user-editable source. Everything that needs a dimension (the
Isaac stage, the Viam frames and obstacles, the stocker's level heights) reads it through
this module, so a shelf's levels or height change in one place.

Conventions
- World: origin on the floor, z up, millimetres here (the stage builder converts to metres).
- A shelf's LOCAL frame: origin at the centre of its FRONT edge on the floor; +x along the
  width (left to right as seen from the front), +y into the shelf (front to back), z up.
  So the front face is the plane y = 0, and the shelf occupies 0 <= y <= depth.
- A shelf is placed by `front_center_mm` [x, y] and `facing_deg`, the world direction its
  front face looks out of. A shelf facing 180 looks down -x, i.e. at an arm sitting at the
  origin. Its local +y (into the shelf) points opposite the facing direction.
- `levels_mm` are the heights of each level's TOP surface (the deck a package stands on).
"""

from __future__ import annotations

import json
import os
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

REPO = Path(__file__).resolve().parent.parent
CELL_JSON = REPO / "configs" / "cell.json"
# Where downloaded (mirror/) and built (generated/) assets live. On a machine running the
# registry module this is PKGSHELF_DATA (set in the module's env, e.g. /opt/pkgshelf/data);
# in a checkout it defaults to the repo's assets/ directory.
DATA = Path(os.environ.get("PKGSHELF_DATA") or (REPO / "assets"))
MIRROR = DATA / "mirror"
GENERATED = DATA / "generated"
AUTHORED = REPO / "assets" / "authored"   # shipped with the code

# Measured from the Isaac steel shelving asset (assets/authored/shelf_parts.json).
POST_MM = 70.0          # angle-iron post footprint, square
PAN_DEPTH_MM = 75.0     # height of a level's steel pan, deck top to rail bottom


@dataclass(frozen=True)
class Shelf:
    name: str
    front_center_mm: Tuple[float, float]
    facing_deg: float
    width_mm: float = 914.4
    depth_mm: float = 609.6
    height_mm: float = 1828.8
    levels_mm: Tuple[float, ...] = (80.0, 490.0, 940.0, 1400.0, 1810.0)

    def __post_init__(self):
        if any(b <= a for a, b in zip(self.levels_mm, self.levels_mm[1:])):
            raise ValueError(f"{self.name}: levels_mm must increase: {self.levels_mm}")
        if self.levels_mm[0] < PAN_DEPTH_MM:
            raise ValueError(f"{self.name}: lowest level {self.levels_mm[0]} mm is below the "
                             f"pan depth {PAN_DEPTH_MM} mm")
        if self.levels_mm[-1] > self.height_mm:
            raise ValueError(f"{self.name}: top level above the posts ({self.height_mm} mm)")

    @property
    def yaw_deg(self) -> float:
        """Rotation of the local frame about world z. Local +y (into the shelf) is the
        reverse of the facing direction, so local +x sits 90 degrees clockwise of it."""
        return (self.facing_deg + 90.0) % 360.0

    def to_world(self, local_mm) -> Tuple[float, float, float]:
        x, y, z = local_mm
        a = math.radians(self.yaw_deg)
        fx, fy = self.front_center_mm
        return (fx + x * math.cos(a) - y * math.sin(a), fy + x * math.sin(a) + y * math.cos(a), z)

    def clear_heights_mm(self) -> List[float]:
        """Headroom above each level: to the underside of the next pan (or the post top)."""
        tops = list(self.levels_mm)
        ceil = [t - PAN_DEPTH_MM for t in tops[1:]] + [self.height_mm + 300.0]
        return [c - t for t, c in zip(tops, ceil)]

    def obstacle_boxes(self) -> List[Dict]:
        """Collision boxes in the shelf's LOCAL frame (mm): one per post, one per level pan.
        The sim's colliders and Viam's obstacles are both built from this list."""
        w, d, h, p = self.width_mm, self.depth_mm, self.height_mm, POST_MM
        boxes = []
        for sx, x in (("l", -w / 2 + p / 2), ("r", w / 2 - p / 2)):
            for sy, y in (("f", p / 2), ("b", d - p / 2)):
                boxes.append({"label": f"post-{sy}{sx}", "center": [x, y, h / 2],
                              "dims": [p, p, h]})
        for i, top in enumerate(self.levels_mm, start=1):
            boxes.append({"label": f"level-{i}", "center": [0.0, d / 2, top - PAN_DEPTH_MM / 2],
                          "dims": [w, d, PAN_DEPTH_MM]})
        return boxes


@dataclass(frozen=True)
class Station:
    """The fixed table carrying the arm, parked in front of one shelf."""
    shelf: str                       # which shelf it faces
    standoff_mm: float = 450.0       # arm base axis to the shelf's front face
    lateral_mm: float = 0.0          # along the shelf's width, from its centre
    table_top_mm: float = 750.0
    table_size_mm: Tuple[float, float] = (600.0, 600.0)   # (along facing, across)
    table_back_mm: float = 150.0     # table extends this far behind the arm base


@dataclass(frozen=True)
class Cell:
    shelves: Tuple[Shelf, ...]
    station: Station
    extras: Dict = field(default_factory=dict)

    def shelf(self, name: str) -> Shelf:
        for s in self.shelves:
            if s.name == name:
                return s
        raise KeyError(f"no shelf named {name!r}; have {[s.name for s in self.shelves]}")

    def arm_base_mm(self) -> Tuple[Tuple[float, float, float], float]:
        """World position of the arm base (on the table top) and its yaw: the arm's +x points
        at the shelf it faces."""
        s = self.shelf(self.station.shelf)
        f = math.radians(s.facing_deg)
        # front-centre, shifted along the width, then out along the facing direction
        lx, ly, _ = s.to_world((self.station.lateral_mm, 0.0, 0.0))
        x = lx + self.station.standoff_mm * math.cos(f)
        y = ly + self.station.standoff_mm * math.sin(f)
        return (x, y, self.station.table_top_mm), (s.facing_deg + 180.0) % 360.0

    def table_box_mm(self) -> Dict:
        """The table as one box in world mm (centre, dims, yaw)."""
        (ax, ay, top), yaw = self.arm_base_mm()
        along, across = self.station.table_size_mm
        a = math.radians(yaw)
        # the table extends table_back_mm behind the arm and the rest in front of it
        shift = along / 2 - self.station.table_back_mm
        cx, cy = ax + shift * math.cos(a), ay + shift * math.sin(a)
        return {"label": "table", "center": [cx, cy, top / 2], "dims": [along, across, top],
                "yaw_deg": yaw}


def load(path: Path = CELL_JSON) -> Cell:
    raw = json.loads(Path(path).read_text())
    shelves = tuple(Shelf(**{k: tuple(v) if isinstance(v, list) else v for k, v in s.items()})
                    for s in raw["shelves"])
    st = raw["station"]
    station = Station(**{k: tuple(v) if isinstance(v, list) else v for k, v in st.items()})
    cell = Cell(shelves=shelves, station=station, extras=raw.get("extras", {}))
    cell.shelf(station.shelf)  # fail early on a typo
    return cell
