"""GROUND-TRUTH MODE: stand-ins that read the simulator's answers. Opt-in, for proving the
rest of the pipeline (motion, close views, reading, matching, dedup, notices) before the
vision models exist. Never used unless the mailroom service's `ground_truth` attribute
names them; the service only imports this file then, and the app shows a warning badge.

This is the one file in mailroom/ the no-oracle lint exempts (tests/test_no_oracle.py).

  perception  candidates from the stocker's manifest: each package's shipping-label
              centre and facing, instead of the labels / packages vision models
  reader      the label's text from the manifest, instead of barcodes + OCR
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, List, Optional

from .model import Candidate, Frame, Reading

BAY_MM = 300.0
FOV_HALF_MM = 260.0       # a viewpoint covers packages within this of its y
MIN_FACING = 0.3          # label normal . (-look) above this counts as visible


def _rot(q, v):
    w, x, y, z = q
    ix = w * v[0] + y * v[2] - z * v[1]
    iy = w * v[1] + z * v[0] - x * v[2]
    iz = w * v[2] + x * v[1] - y * v[0]
    iw = -x * v[0] - y * v[1] - z * v[2]
    return [ix * w - iw * x - iy * z + iz * y,
            iy * w - iw * y - iz * x + ix * z,
            iz * w - iw * z - ix * y + iy * x]


def label_of(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """World centre and normal of a package's shipping label, or None."""
    d = next((d for d in p.get("decals", []) if d.get("class") == "shipping_label"), None)
    if d is None:
        return None
    q, c = p["settled_wxyz"], p["settled_mm"]
    off = _rot(q, d["centre_mm"])
    u, v = _rot(q, d["u"]), _rot(q, d["v"])
    centre = [c[i] + off[i] for i in range(3)]
    corners = [[centre[i] + su * u[i] * d["w"] / 2 + sv * v[i] * d["h"] / 2 for i in range(3)]
               for su in (-1, 1) for sv in (-1, 1)]
    return {"centre": centre, "normal": _rot(q, d["normal"]), "size": [d["w"], d["h"]],
            "corners": corners}


class Manifest:
    def __init__(self, stocker):
        self.stocker = stocker

    async def packages(self) -> List[Dict[str, Any]]:
        m = await self.stocker.do_command({"command": "manifest"})
        return [p for p in (m or {}).get("packages", []) if p.get("ok", True)]


class GroundTruthPerception:
    def __init__(self, manifest: Manifest, decks):
        self.manifest = manifest
        self.dks = {(d.shelf, d.level): d for d in decks}
        self.by_fp: Dict[str, Dict[str, Any]] = {}     # fingerprint -> package (for the reader)

    async def locate(self, frame: Frame) -> List[Candidate]:
        vp = frame.viewpoint
        d = self.dks[(vp.shelf, vp.level)]
        look = vp.look
        out = []
        for p in await self.manifest.packages():
            if p["shelf"] != vp.shelf or int(p["level"]) != vp.level:
                continue
            if abs(p["settled_mm"][1] - vp.eye_mm[1]) > FOV_HALF_MM:
                continue
            lab = label_of(p)
            fp = hashlib.sha1(p["label"]["tracking"].encode()).hexdigest()[:16]
            self.by_fp[fp] = p
            if lab:
                n = lab["normal"]
                facing = -sum(n[i] * look[i] for i in range(3))
                pos, visible, size = lab["centre"], facing >= MIN_FACING, lab["size"]
            else:
                pos, visible, n, size = list(p["settled_mm"]), False, [-1.0, 0.0, 0.0], p["dims_mm"][:2]
            box = None
            if lab and frame.camera_pose is not None and getattr(frame.image, "width", None):
                from .viam_io import project_box
                box = project_box(frame, lab["corners"])
            out.append(Candidate("", vp.shelf, vp.level, int((pos[1] - d.y_min) // BAY_MM),
                                 [round(v, 1) for v in pos], [round(s, 1) for s in size], visible,
                                 label_normal=[round(v, 4) for v in n],
                                 fingerprint=fp if visible else "", pixel_box=box))
        return out


class GroundTruthReader:
    def __init__(self, perception: GroundTruthPerception):
        self.perception = perception

    async def read(self, frame: Frame, c: Candidate) -> Reading:
        p = self.perception.by_fp.get(c.fingerprint)
        if p is None:
            return Reading()
        lab = p["label"]
        return Reading(tracking=lab["tracking"], carrier=lab.get("carrier", ""),
                       ship_to=[lab["recipient"].upper(), f"MAILSTOP {lab['mailstop']}"])
