"""AprilTag 36h11 textures for the slat tags (shelf/slats.py), from OpenCV's own tag family
table (no download). Each PNG is the 8 x 8 tag (6 x 6 data inside a black border) inside a
one-cell white margin: 10 cells across the 25.4 mm slat end, 2.54 mm a cell, the black
square 20.3 mm.

    .venv/bin/python shelf/tags.py      (also called by build_stage.py)
"""
from __future__ import annotations

import json
from pathlib import Path

try:
    from . import slats, spec
except ImportError:
    import slats  # type: ignore[no-redef]
    import spec  # type: ignore[no-redef]

OUT = spec.GENERATED / "tags"
CELL_PX = 24


def tag_png(tag_id: int, out_dir: Path = OUT) -> Path:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
    inner = cv2.aruco.generateImageMarker(d, int(tag_id), 8 * CELL_PX)
    img = np.full((10 * CELL_PX, 10 * CELL_PX), 255, np.uint8)
    img[CELL_PX:9 * CELL_PX, CELL_PX:9 * CELL_PX] = inner
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"tag36h11_{int(tag_id):03d}.png"
    cv2.imwrite(str(path), img)
    return path


def build(cell: spec.Cell) -> list:
    tags = slats.all_tags(cell)
    ids = [t["id"] for t in tags]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"duplicate tag ids: {sorted(i for i in ids if ids.count(i) > 1)}")
    for t in tags:
        t["png"] = str(tag_png(t["id"]))
    (spec.GENERATED / "tags.json").write_text(json.dumps(
        {"_doc": "AprilTag 36h11 on slat end faces (shelf/slats.py): world mm, outward normal, image up",
         "family": "36h11", "tags": tags}, indent=1))
    return tags


if __name__ == "__main__":
    print(len(build(spec.load())), "tags in", spec.GENERATED / "tags.json")
