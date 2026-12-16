"""List the steel shelving mesh's connected parts, so posts and decks can be told apart.

Any python with usd-core and numpy. Prints one line per part type.
"""
import glob
import sys
from collections import Counter

import numpy as np
from pxr import Usd, UsdGeom


def connected_components(n, i, j):
    """(count, labels) of the undirected graph on N vertices with edges I-J. Labels are
    numbered in order of each component's lowest vertex, as scipy's connected_components
    numbers them (min-label hooking with pointer jumping; numpy only)."""
    lab = np.arange(n)
    while True:
        li, lj = lab[i], lab[j]
        if np.array_equal(li, lj):
            break
        m = np.minimum(li, lj)
        np.minimum.at(lab, li, m)
        np.minimum.at(lab, lj, m)
        while True:
            nxt = lab[lab]
            if np.array_equal(nxt, lab):
                break
            lab = nxt
    roots, out = np.unique(lab, return_inverse=True)
    return len(roots), out.ravel()


def load(path):
    st = Usd.Stage.Open(path)
    mesh = next(p for p in st.Traverse() if p.GetName().endswith("_Frame"))
    g = UsdGeom.Mesh(mesh)
    P = np.array(g.GetPointsAttr().Get())
    cnt = np.array(g.GetFaceVertexCountsAttr().Get())
    idx = np.array(g.GetFaceVertexIndicesAttr().Get())
    return st, mesh, P, cnt, idx


def components(P, cnt, idx):
    face = np.repeat(np.arange(len(cnt)), cnt)
    # vertex graph: link each face's vertices to its first vertex
    first = np.repeat(idx[np.concatenate([[0], np.cumsum(cnt)[:-1]])], cnt)
    n = len(P)
    # weld coincident vertices too (meshes are often split at UV seams)
    key = np.round(P * 1e4).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    # map each vertex to a representative of its weld group
    rep = np.zeros(inv.max() + 1, dtype=np.int64)
    rep[inv] = np.arange(n)
    edges_i = np.concatenate([idx, np.arange(n)])
    edges_j = np.concatenate([first, rep[inv]])
    ncomp, lab = connected_components(n, edges_i, edges_j)
    return ncomp, lab, face


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else glob.glob(
        "assets/mirror/**/heavydutysteelshelving_a01.usd", recursive=True)[0]
    st, mesh, P, cnt, idx = load(path)
    ncomp, lab, face = components(P, cnt, idx)
    print("components", ncomp)
    kinds = Counter()
    rows = []
    for c in range(ncomp):
        pts = P[lab == c]
        mn, mx = pts.min(0), pts.max(0)
        sz = (mx - mn) * 1000
        rows.append((c, len(pts), mn * 1000, mx * 1000, sz))
    rows.sort(key=lambda r: -r[1])
    for c, n, mn, mx, sz in rows[:40]:
        print(f"{c:5d} pts={n:6d} size={sz.round(0)} min={mn.round(0)} max={mx.round(0)}")
    sizes = Counter(tuple((r[4] / 5).round().astype(int) * 5) for r in rows)
    print("distinct part sizes (mm, x5 rounding):", len(sizes))
    for s, k in sizes.most_common(25):
        print("  ", k, "x", s)
