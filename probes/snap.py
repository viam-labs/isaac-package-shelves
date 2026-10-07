"""Save a PNG from each named camera (default: overview-cam, wrist-cam).

    .venv/bin/python probes/snap.py [--cams overview-cam wrist-cam] [--out .scratch/snaps] [--tag x]
"""

import argparse
import asyncio
import sys
from pathlib import Path

from viam.components.camera import Camera
from viam.media.video import CameraMimeType

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viam_client import connect  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cams", nargs="+", default=["overview-cam", "wrist-cam"])
    ap.add_argument("--out", default=".scratch/snaps")
    ap.add_argument("--tag", default="snap")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    robot = await connect()
    try:
        for name in a.cams:
            # SDK 0.80 has only get_images; the engine serves those as JPEG q90.
            images, _ = await Camera.from_robot(robot, name).get_images()
            img = images[0]
            ext = "png" if img.mime_type == CameraMimeType.PNG else "jpg"
            path = out / f"{a.tag}_{name}.{ext}"
            path.write_bytes(img.data)
            print("wrote", path)
    finally:
        await robot.close()


if __name__ == "__main__":
    asyncio.run(main())
