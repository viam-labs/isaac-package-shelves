"""Survey views with real perception, saved for inspection: each view's frame with the
labels and packages detections drawn, every candidate's 3D placement (from depth), and
each candidate projected back into the frame (a check of the camera model).

    PKGSHELF_SECRETS=secrets/cloud.json .venv/bin/python probes/survey_check.py --levels 3,4 \\
        [--out .scratch/eval/survey]
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from mailroom import viam_io as io  # noqa: E402
from PIL import ImageDraw  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", default="3,4")
    ap.add_argument("--shelf", default="shelf-a")
    ap.add_argument("--out", default=str(REPO / ".scratch" / "eval" / "survey"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    robot = await io.connect()
    try:
        dks = await io.decks(robot, a.shelf)
        vps = io.viewpoints(dks, [int(x) for x in a.levels.split(",")])
        p = io.ports_from_robot(robot, dks, "labels-vision", "packages-vision")
        mover, cam, per = p["mover"], p["camera"], p["perception"]
        for i, vp in enumerate(vps):
            o = await mover.look_from(vp)
            if not o.ok:
                print(i, "unreachable", o.evidence)
                continue
            f = await cam.capture(vp)
            cands = await per.locate(f)
            im = f.image.copy()
            d = ImageDraw.Draw(im)
            for det in await per.labels.get_detections(io._viam(f.image)):
                if det.confidence >= 0.3:
                    d.rectangle([det.x_min, det.y_min, det.x_max, det.y_max], outline=(0, 255, 0) if det.class_name == "shipping_label" else (255, 0, 255), width=2)
                    d.text((det.x_min + 3, det.y_max + 2), f"{det.class_name} {det.confidence:.2f}", fill=(0, 255, 0))
            for det in await per.packages.get_detections(io._viam(f.image)):
                if det.confidence >= 0.3:
                    d.rectangle([det.x_min, det.y_min, det.x_max, det.y_max], outline=(255, 160, 0), width=2)
                    d.text((det.x_min + 3, det.y_min + 3), f"{det.class_name} {det.confidence:.2f}", fill=(255, 160, 0))
            rows = []
            for c in cands:
                px = io.project(f, c.position_mm)
                if px:
                    d.ellipse([px[0] - 8, px[1] - 8, px[0] + 8, px[1] + 8], outline=(255, 0, 0), width=3)
                rows.append({"level": c.level, "visible": c.label_visible, "pos": c.position_mm,
                             "normal": c.label_normal, "size": c.size_mm, "box": c.pixel_box, "reproj": px})
            im.save(out / f"view{i}_L{vp.level}.jpg", quality=88)
            if f.depth is not None:
                import numpy as np
                dep = f.depth.astype(float)
                vis = (255 * np.clip(dep / 2000.0, 0, 1)).astype("uint8")
                from PIL import Image
                Image.fromarray(vis).save(out / f"view{i}_L{vp.level}_depth.png")
            print(i, vp.level, json.dumps(rows))
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
