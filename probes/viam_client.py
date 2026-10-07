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
