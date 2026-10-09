"""Camera geometry for the wrist camera: projecting, back-projecting with depth, fitting a
label's plane, and straightening a label for OCR.

The camera model is the one the mover commands (viam_io): pinhole, principal point at the
image centre, square pixels, and level, so image right is look x up and image down is
look x right. A frame's `camera_pose` is ((eye_mm, look), fx_px); its `depth`, when the
camera serves one, is (H, W) uint16 millimetres along the optical axis, 0 = no return.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

import numpy as np

Vec = Sequence[float]


def unit(v: Vec) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def basis(look: Vec) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(look, right, down) unit vectors. A look within ~10 deg of vertical has no level
    roll, so the mover never commands one (label_views)."""
    f = unit(look)
    r = np.cross(f, (0.0, 0.0, 1.0))
    if np.linalg.norm(r) < 0.17:
        raise ValueError(f"look {tuple(np.round(f, 3))} is too close to vertical for a level camera")
    r = r / np.linalg.norm(r)
    return f, r, np.cross(f, r)


def project(frame, point: Vec) -> Optional[Tuple[float, float]]:
    """World point (mm) to pixel, or None when behind the camera."""
    (eye, look), fx = frame.camera_pose
    f, r, d = basis(look)
    p = np.asarray(point, float) - np.asarray(eye, float)
    z = p @ f
    if z <= 1e-3:
        return None
    return (frame.image.width / 2 + fx * (p @ r) / z, frame.image.height / 2 + fx * (p @ d) / z)


def ray(frame, u: float, v: float) -> Tuple[np.ndarray, np.ndarray]:
    """(eye, direction) of the pixel's ray; direction has unit length along the optical axis,
    so eye + depth_mm * direction is the point at that depth."""
    (eye, look), fx = frame.camera_pose
    f, r, d = basis(look)
    return (np.asarray(eye, float),
            f + (u - frame.image.width / 2) / fx * r + (v - frame.image.height / 2) / fx * d)


def points_in_box(frame, box: Vec, shrink: float = 0.2, step: int = 3) -> np.ndarray:
    """World points (N x 3, mm) of the depth pixels inside `box` (x0, y0, x1, y1), the box
    shrunk by `shrink` of its size on each side so edges (the deck, a neighbour) stay out."""
    if frame.depth is None:
        return np.zeros((0, 3))
    dep = frame.depth
    H, W = dep.shape
    sx, sy = dep.shape[1] / frame.image.width, dep.shape[0] / frame.image.height
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * shrink, (y1 - y0) * shrink
    us = np.arange(max(0, int((x0 + dx) * sx)), min(W, int((x1 - dx) * sx) + 1), step)
    vs = np.arange(max(0, int((y0 + dy) * sy)), min(H, int((y1 - dy) * sy) + 1), step)
    if not len(us) or not len(vs):
        return np.zeros((0, 3))
    uu, vv = np.meshgrid(us, vs)
    z = dep[vv, uu].astype(float)
    ok = z > 0
    uu, vv, z = uu[ok] / sx, vv[ok] / sy, z[ok]
    (eye, look), fx = frame.camera_pose
    f, r, d = basis(look)
    W2, H2 = frame.image.width / 2, frame.image.height / 2
    dirs = f[None] + ((uu - W2) / fx)[:, None] * r[None] + ((vv - H2) / fx)[:, None] * d[None]
    return np.asarray(eye, float)[None] + z[:, None] * dirs


def fit_plane(pts: np.ndarray, toward: Vec, min_pts: int = 12):
    """(centre, unit normal facing `toward`, rms mm) of the points' best plane, or None. Points
    more than 3x the median residual off the first fit are dropped and the plane refit, so a
    stray edge pixel doesn't tilt a label."""
    if len(pts) < min_pts:
        return None
    for _ in range(2):
        c = np.median(pts, axis=0)
        _, _, vt = np.linalg.svd(pts - c, full_matrices=False)
        n = vt[2]
        res = np.abs((pts - c) @ n)
        keep = res <= max(3 * np.median(res), 2.0)
        if keep.sum() < min_pts or keep.all():
            break
        pts = pts[keep]
    if n @ np.asarray(toward, float) < 0:
        n = -n
    return c, n, float(np.sqrt(np.mean(((pts - c) @ n) ** 2)))


def plane_hit(eye: np.ndarray, d: np.ndarray, c: Vec, n: Vec) -> Optional[np.ndarray]:
    den = d @ np.asarray(n, float)
    if abs(den) < 1e-6:
        return None
    t = ((np.asarray(c, float) - eye) @ np.asarray(n, float)) / den
    return eye + t * d if t > 0 else None


def in_plane_axes(n: Vec, look: Vec) -> Tuple[np.ndarray, np.ndarray]:
    """Axes (a, b) in the plane: a along image right, b along image down, as nearly as the
    plane allows, so the straightened crop keeps the camera's rough orientation."""
    _, r, _ = basis(look)
    n = unit(n)
    a = r - (r @ n) * n
    if np.linalg.norm(a) < 1e-3:
        a = np.cross(n, (0.0, 0.0, 1.0))
    a = a / np.linalg.norm(a)
    b = np.cross(n, a)
    _, _, down = basis(look)
    if b @ down < 0:
        b = -b
    return a, b


def homography(src: List[Vec], dst: List[Vec]) -> np.ndarray:
    """3x3 H with dst ~ H @ src for four point pairs."""
    A = []
    for (x, y), (u, v) in zip(src, dst):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.asarray(A, float))
    H = vt[-1].reshape(3, 3)
    return H / H[2, 2]


def apply_h(H: np.ndarray, x: float, y: float) -> Tuple[float, float]:
    p = H @ (x, y, 1.0)
    return float(p[0] / p[2]), float(p[1] / p[2])


def rectify(frame, box: Vec, margin: float = 0.12, px_per_mm: float = 5.0,
            max_side: int = 1400):
    """The label in `box` straightened onto its own plane, from the depth inside it.

    Returns (image, H, info): H maps a pixel of the straightened image back into the frame
    (for drawing what was read), or None when there is no depth or no clean plane; the
    caller then falls back to a plain crop."""
    pts = points_in_box(frame, box)
    (eye, look), _ = frame.camera_pose
    fit = fit_plane(pts, -np.asarray(unit(look)))
    if fit is None:
        return None
    c, n, rms = fit
    if rms > 6.0:                  # not one flat face: a corner, or two packages
        return None
    a, b = in_plane_axes(n, look)
    x0, y0, x1, y1 = box
    corners = []
    for u, v in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        e, d = ray(frame, u, v)
        p = plane_hit(e, d, c, n)
        if p is None:
            return None
        corners.append(((p - c) @ a, (p - c) @ b))
    us, vs = [p[0] for p in corners], [p[1] for p in corners]
    w, h = max(us) - min(us), max(vs) - min(vs)
    u0, u1 = min(us) - margin * w, max(us) + margin * w
    v0, v1 = min(vs) - margin * h, max(vs) + margin * h
    s = min(px_per_mm, max_side / max(u1 - u0, v1 - v0))
    W, Hh = max(8, int((u1 - u0) * s)), max(8, int((v1 - v0) * s))
    src = [(0, 0), (W - 1, 0), (W - 1, Hh - 1), (0, Hh - 1)]
    dst = []
    for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
        q = project(frame, c + u * a + v * b)
        if q is None:
            return None
        dst.append(q)
    Hm = homography(src, dst)
    from PIL import Image
    im = frame.image.transform((W, Hh), Image.Transform.PERSPECTIVE, tuple(Hm.ravel()[:8]),
                               resample=Image.Resampling.BICUBIC)
    tilt = math.degrees(math.acos(min(1.0, abs(float(n @ -unit(look))))))
    return im, Hm, {"normal": [round(float(x), 3) for x in n], "rms_mm": round(rms, 2),
                    "size_mm": [round(w, 1), round(h, 1)], "tilt_deg": round(tilt, 1),
                    "px_per_mm": round(s, 2)}


def label_from_depth(frame, box: Vec):
    """(centre, normal, [w, h] mm) of a label seen in `box`, from the depth inside it, or None."""
    pts = points_in_box(frame, box)
    (eye, look), _ = frame.camera_pose
    fit = fit_plane(pts, -unit(look))
    if fit is None:
        return None
    c, n, _ = fit
    a, b = in_plane_axes(n, look)
    x0, y0, x1, y1 = box
    corners = []
    for u, v in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        e, d = ray(frame, u, v)
        p = plane_hit(e, d, c, n)
        if p is not None:
            corners.append(((p - c) @ a, (p - c) @ b))
    if len(corners) < 4:
        return None
    w = max(p[0] for p in corners) - min(p[0] for p in corners)
    h = max(p[1] for p in corners) - min(p[1] for p in corners)
    # the box's centre ray on the plane: the centroid of the shrunk box can sit off-centre
    e, d = ray(frame, (x0 + x1) / 2, (y0 + y1) / 2)
    mid = plane_hit(e, d, c, n)
    return (mid if mid is not None else c), n, [w, h]


def depth_at(frame, box: Vec) -> Optional[np.ndarray]:
    """The median world point of the depth inside `box` (a package seen without its label)."""
    pts = points_in_box(frame, box, shrink=0.3)
    return np.median(pts, axis=0) if len(pts) >= 6 else None


def package_from_depth(frame, box: Vec, deck_top_mm: float, front_x_mm: float):
    """What the survey's depth says about a package seen without its label: its front face
    (a plane fitted to the points nearest the arm, so a package standing at an angle is
    measured across its face, not across a 25 mm slice of it), that face's width and
    height (height from the deck up), its outward normal (horizontal), and its depth front
    to back when the camera saw its top. None without depth or points."""
    pts = points_in_box(frame, box, shrink=0.05, step=2)
    if len(pts) < 20:
        return None
    pts = pts[pts[:, 2] > deck_top_mm + 5]                        # off the deck
    pts = pts[pts[:, 0] > front_x_mm - 80]                        # on the shelf, not before it
    if len(pts) < 20:
        return None
    x0 = float(np.percentile(pts[:, 0], 3))
    top = float(np.percentile(pts[:, 2], 98))
    # the front face: below the top (so the top face doesn't tilt the fit), near the front
    near = pts[(pts[:, 0] <= x0 + 90) & (pts[:, 2] <= top - 12)]
    fit = fit_plane(near, (-1.0, 0.0, 0.0)) if len(near) >= 20 else None
    if fit is None:
        return None
    c, n, _ = fit
    n = np.array([n[0], n[1], 0.0])                               # a face stands upright
    if np.linalg.norm(n) < 0.5:
        return None
    n = n / np.linalg.norm(n)
    face = near[np.abs((near - c) @ n) <= 12.0]
    if len(face) < 10:
        return None
    a = np.cross(n, (0.0, 0.0, 1.0))
    along = face @ a
    lo, hi = np.percentile(along, [2, 98])
    mid = c + a * ((lo + hi) / 2 - c @ a)
    h = top - deck_top_mm
    topf = pts[pts[:, 2] >= top - 15]
    depth = float(np.percentile(-(topf - c) @ n, 98)) if len(topf) >= 10 else None
    return {"front_x": float(mid[0]), "y": float(mid[1]), "width": float(hi - lo), "height": h,
            "depth": depth if depth and depth > 30 else None,
            "normal_x": float(n[0]), "normal_y": float(n[1])}
