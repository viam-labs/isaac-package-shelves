"""Random cell variants for the dataset generator: how many shelves, their sizes and level
heights, and how they stand. Each variant is a cell.json-shaped dict, so the stage builder,
the planner and the stocker take it unchanged.

    .venv/bin/python datagen/variants.py --seed 3        # print one
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "shelf"))
import spec  # noqa: E402

WIDTHS_MM = (762.0, 914.4, 1066.8, 1219.2)          # 30, 36, 42, 48 in
DEPTHS_MM = (457.2, 609.6)                           # 18, 24 in
HEIGHTS_MM = (1219.2, 1524.0, 1828.8, 2133.6)        # 4, 5, 6, 7 ft
MIN_GAP_MM = 300.0      # deck top to the next deck top: room for a package and the pan
TOP_MARGIN_MM = 60.0    # top level below the post tops


def levels_for(rng: random.Random, height_mm: float) -> tuple:
    """3-6 levels: the lowest near the floor, the top near the post tops, the rest spread
    with some unevenness (real shelving is rarely evenly spaced)."""
    top = height_mm - rng.uniform(TOP_MARGIN_MM, 150.0)
    low = rng.uniform(spec.PAN_DEPTH_MM + 5.0, 160.0)
    fit = int((top - low) // MIN_GAP_MM) + 1
    n = max(3, min(rng.randint(3, 6), fit))
    if n < 2 or (top - low) < MIN_GAP_MM * (n - 1):
        n = max(2, fit)
    step = (top - low) / (n - 1)
    out = [low]
    for i in range(1, n - 1):
        out.append(low + step * i + rng.uniform(-0.25, 0.25) * (step - MIN_GAP_MM))
    out.append(top)
    return tuple(round(v, 1) for v in out)


def random_cell(seed: int) -> dict:
    """1-3 shelves in a row along y, all facing -x, with gaps between them; sometimes a
    second row across the aisle facing +x. The station (table) stays at the first shelf:
    the stage builder needs one, and a table in some shots is realistic clutter."""
    rng = random.Random(seed)
    shelves = []
    n = rng.choices((1, 2, 3), weights=(2, 3, 2))[0]
    y = 0.0
    for i in range(n):
        w = rng.choice(WIDTHS_MM)
        h = rng.choice(HEIGHTS_MM)
        if i:
            y += w / 2 + rng.uniform(40.0, 450.0)
        shelves.append({"name": f"shelf-{chr(97 + i)}", "front_center_mm": [450.0, round(y, 1)],
                        "facing_deg": 180.0, "width_mm": w, "depth_mm": rng.choice(DEPTHS_MM),
                        "height_mm": h, "levels_mm": list(levels_for(rng, h))})
        y += w / 2
    if rng.random() < 0.3:   # the other side of an aisle, 1.6-2.4 m away
        w = rng.choice(WIDTHS_MM)
        h = rng.choice(HEIGHTS_MM)
        shelves.append({"name": f"shelf-{chr(97 + n)}",
                        "front_center_mm": [round(450.0 - rng.uniform(1600.0, 2400.0), 1),
                                            round(rng.uniform(-300.0, y + 300.0), 1)],
                        "facing_deg": 0.0, "width_mm": w, "depth_mm": rng.choice(DEPTHS_MM),
                        "height_mm": h, "levels_mm": list(levels_for(rng, h))})
    return {"shelves": shelves,
            "station": {"shelf": "shelf-a", "standoff_mm": rng.uniform(400.0, 700.0),
                        "lateral_mm": rng.uniform(-200.0, 200.0), "table_top_mm": 750.0,
                        "table_size_mm": [500.0, 600.0], "table_back_mm": 150.0},
            "extras": {"variant_seed": seed}}


def write(seed: int, path: Path) -> spec.Cell:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(random_cell(seed), indent=1))
    return spec.load(path)   # validates


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    print(json.dumps(random_cell(ap.parse_args().seed), indent=1))
