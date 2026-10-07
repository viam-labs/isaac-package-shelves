"""Connect to the package-shelf machine: the local viam-server, or the cloud machine.

Local (default): insecure dial to localhost, no credentials (the local config has no auth).
Cloud: set VIAM_ADDRESS, VIAM_API_KEY_ID and VIAM_API_KEY, or point PKGSHELF_SECRETS at a
JSON file holding {"address", "api_key_id", "api_key"}.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# The SDK makes proxy sockets with tempfile; keep them out of /tmp on this machine.
_TMP = Path(__file__).resolve().parent.parent / ".scratch" / "tmp"
_TMP.mkdir(parents=True, exist_ok=True)
os.environ["TMPDIR"] = str(_TMP)
import tempfile  # noqa: E402

tempfile.tempdir = str(_TMP)

# Imported before connecting on purpose: RobotClient builds clients only for resource types
# already imported when it connects, so a service type imported later "does not exist".
import viam.services.generic  # noqa: E402,F401
from viam.robot.client import RobotClient  # noqa: E402
from viam.rpc.dial import DialOptions

LOCAL = "localhost:8097"


async def connect(address: str | None = None) -> RobotClient:
    secrets = os.environ.get("PKGSHELF_SECRETS")
    if secrets:
        s = json.loads(Path(secrets).read_text())
        os.environ.setdefault("VIAM_ADDRESS", s["address"])
        os.environ.setdefault("VIAM_API_KEY_ID", s["api_key_id"])
        os.environ.setdefault("VIAM_API_KEY", s["api_key"])
    address = address or os.environ.get("VIAM_ADDRESS") or LOCAL
    key_id, key = os.environ.get("VIAM_API_KEY_ID"), os.environ.get("VIAM_API_KEY")
    if key_id and key and address != LOCAL:
        opts = RobotClient.Options.with_api_key(api_key=key, api_key_id=key_id)
    else:
        opts = RobotClient.Options(dial_options=DialOptions(insecure=True, disable_webrtc=True))
    opts.timeout = 60
    return await RobotClient.at_address(address, opts)


async def package_world_state(robot):
    """The placed packages as a motion WorldState, from the stocker service. Packages are
    dynamic, so they are not in the frame system: a planned move that is not given them
    plans straight through them (and the arm then shoves them off the shelf)."""
    from viam.proto.common import (Geometry, GeometriesInFrame, Pose, RectangularPrism,
                                   Vector3, WorldState)
    from viam.services.generic import Generic

    boxes = (await Generic.from_robot(robot, "stocker").do_command({"command": "obstacles"}))["obstacles"]
    return WorldState(obstacles=[GeometriesInFrame(reference_frame="world", geometries=[
        Geometry(center=Pose(x=b["center_mm"][0], y=b["center_mm"][1], z=b["center_mm"][2],
                             o_x=0, o_y=0, o_z=1, theta=b["yaw_deg"]),
                 box=RectangularPrism(dims_mm=Vector3(x=b["dims_mm"][0], y=b["dims_mm"][1],
                                                      z=b["dims_mm"][2])),
                 label=b["label"]) for b in boxes])])
