"""Can the AS1200 hold each pool package? The suction statics (engine vacuum.py) over the
pool, for the picks the mailroom would make:

  front    a carton by its front face from the shelf, cup axis horizontal: weight is
           shear, its centre of mass sits half the depth out along the cup axis
  top      a carton or flat mail by its top face, cup axis down: weight is a straight pull

Static margins, and with a 3 m/s^2 sideways acceleration (pull-out and turn), for the
array's long side (cups at +-42 mm) vertical and horizontal. Masses are the pool's, and the
random-mass range the trials draw from (PLAN.md 4.1).

    .venv/bin/python probes/vacuum_statics.py [--retained carton=0.6,envelope=0.85,mailer=0.95]
"""

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
sys.path.insert(0, str(Path.home() / "viam" / "wt-isaac-sim-xarm6" / "src"))
import pool  # noqa: E402
from isaac_module.asset_catalog import AS1200  # noqa: E402
from isaac_module.vacuum import array_from_spec, hold  # noqa: E402

G = 9.80665
ACC = 3.0
RANGES = {"small": (0.3, 1.5), "medium": (1.0, 3.0), "large": (2.0, 4.0),
          "envelope": (0.05, 0.2), "mailer": (0.1, 0.5)}


def margins(arr, kind, retained, depth_m, mass, long_vertical=True):
    r = [retained] * 5
    out = {}
    if kind in ("small", "medium", "large"):
        # front pick: tool +z into the face; gravity down is tool -y if the long side
        # (y) is vertical, else tool -x. The gripper holds the weight up: F = m(0, +g, 0)
        up = (0.0, 1.0, 0.0) if long_vertical else (1.0, 0.0, 0.0)
        side = (1.0, 0.0, 0.0) if long_vertical else (0.0, 1.0, 0.0)
        com = (0.0, 0.0, depth_m / 2)
        st = hold(arr, [True] * 5, r, tuple(mass * G * u for u in up), com)
        dyn = min((hold(arr, [True] * 5, r, tuple(mass * (G * u + s * ACC * sd) for u, sd in zip(up, side)), com)
                   for s in (-1, 1)), key=lambda h: h.margin)
        pull = hold(arr, [True] * 5, r, tuple(mass * G * u + (-mass * ACC if i == 2 else 0) for i, u in enumerate(up)), com)
        out["front"] = (st, min(dyn, pull, key=lambda h: h.margin))
    # top pick: gravity along the cup axis (a pull), com half the height under the face
    com = (0.0, 0.0, depth_m / 2)
    st = hold(arr, [True] * 5, r, (0.0, 0.0, -mass * G), com)
    dyn = hold(arr, [True] * 5, r, (mass * ACC, 0.0, -mass * G), com)
    out["top"] = (st, dyn)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retained", default="carton=0.6,envelope=0.85,mailer=0.95")
    a = ap.parse_args()
    ret = {k: float(v) for k, v in (x.split("=") for x in a.retained.split(","))}
    arr = array_from_spec(AS1200)
    print(f"AS1200: 5 cups r {arr.radius_m * 1000:.0f} mm, {arr.vacuum_pa / 1000:.0f} kPa, "
          f"{arr.cup_force_n():.1f} N/cup rated; retained vacuum {ret}; friction {arr.friction}")
    print(f"{'package':12} {'kind':8} {'mass':>5} {'depth':>5}  {'front st':>8} {'front dyn':>9} {'(long horiz)':>12}  "
          f"{'top st':>6} {'top dyn':>7}  max kg front/top")
    for s in pool.slots():
        kind = s.kind
        mat = "carton" if kind in ("small", "medium", "large") else kind
        rv = ret.get(mat, 0.9)
        depth = (s.dims_mm[1] if mat == "carton" else s.dims_mm[2]) / 1000.0
        height = s.dims_mm[2] / 1000.0
        m = margins(arr, kind, rv, depth, s.mass_kg)
        mh = margins(arr, kind, rv, depth, s.mass_kg, long_vertical=False)
        mt = margins(arr, kind, rv, height, s.mass_kg)

        def maxkg(view):
            lo, hi = 0.0, 10.0
            for _ in range(30):
                mid = (lo + hi) / 2
                mm = margins(arr, kind, rv, depth if view == "front" else height, mid)
                ok = view in mm and mm[view][1].margin >= 1.0
                lo, hi = (mid, hi) if ok else (lo, mid)
            return lo
        f = m.get("front")
        fh = mh.get("front")
        fs = f"{f[0].margin:8.2f} {f[1].margin:9.2f} {fh[1].margin:12.2f}" if f else f"{'-':>8} {'-':>9} {'-':>12}"
        mk = f"{maxkg('front'):.1f}/{maxkg('top'):.1f}" if f else f"-/{maxkg('top'):.1f}"
        print(f"{s.name:12} {kind:8} {s.mass_kg:5.2f} {depth * 1000:5.0f}  {fs}  {mt['top'][0].margin:6.2f} {mt['top'][1].margin:7.2f}  {mk}")


if __name__ == "__main__":
    main()
