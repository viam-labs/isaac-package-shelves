"""Cut the Isaac steel shelving asset into reusable parts: four corner posts and one level.

`heavydutysteelshelving_a01` is a single fused mesh (frame) plus a deck-plate mesh. Its
connected components are clean: four 70 x 70 x 1829 angle-iron posts, and per level a
steel pan (beams + side rails) with a deck plate on top. A shelf of any width, depth,
height and level spacing is then assembled from these parts (shelf/build_shelf.py), so
the photoreal look survives while the dimensions become parameters.

Output: assets/authored/shelf_parts.usdc (not committed: it is NVIDIA's mesh) with
  /Parts/Post_<xs><ys>   one per corner (xs, ys in {n, p}); origin at the post's OUTER
                         corner on the floor, so it can be dropped on any footprint corner
  /Parts/Level           the level-2 pan + its deck plate; origin at the pan's centre,
                         top of the deck plate at z = 0
  /Parts/Looks/Steel     the asset's painted-steel OmniPBR, copied by value

Mesh-native axes are kept: x across the width, y across the depth, z up.

    .venv/bin/python shelf/extract_parts.py      (any python with usd-core and numpy)

The source comes from the Isaac 6.1 assets: scripts/mirror_assets.py --list
assets/mirror_list.txt mirrors it into $PKGSHELF_DATA/mirror (default assets/mirror).
"""

from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec  # noqa: E402
from split_components import components  # noqa: E402

OUT = spec.AUTHORED / "shelf_parts.usdc"      # where shelf/build_stage.py reads it
META = spec.AUTHORED / "shelf_parts.json"
SOURCE = "heavydutysteelshelving_a01.usd"

# The level used as the template: level 2 is one connected pan (beams welded to the
# rails), so it reads as one piece. Its deck plate is the Shelf-mesh faces in this band.
LEVEL_Z_BAND = (0.405, 0.495)


def mesh_arrays(prim):
    g = UsdGeom.Mesh(prim)
    st = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
    return dict(
        P=np.array(g.GetPointsAttr().Get()),
        cnt=np.array(g.GetFaceVertexCountsAttr().Get()),
        idx=np.array(g.GetFaceVertexIndicesAttr().Get()),
        N=np.array(g.GetNormalsAttr().Get()),
        st=np.array(st.Get()),
        st_idx=np.array(st.GetIndices()) if st.IsIndexed() else None,
    )


def submesh(m, face_mask, origin):
    """The faces in FACE_MASK as a standalone mesh, points shifted by -ORIGIN."""
    cnt, idx = m["cnt"], m["idx"]
    starts = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    fv_mask = np.repeat(face_mask, cnt)  # face-vertex level
    sub_idx = idx[fv_mask]
    used, new_idx = np.unique(sub_idx, return_inverse=True)
    out = dict(
        P=m["P"][used] - origin,
        cnt=cnt[face_mask],
        idx=new_idx.ravel(),
        N=m["N"][fv_mask] if len(m["N"]) == len(idx) else m["N"][used],
    )
    if m["st_idx"] is not None:
        st_used, st_new = np.unique(m["st_idx"][fv_mask], return_inverse=True)
        out["st"], out["st_idx"] = m["st"][st_used], st_new.ravel()
    else:
        out["st"], out["st_idx"] = m["st"][fv_mask], None
    del starts
    return out


def write_mesh(stage, path, sub, material):
    g = UsdGeom.Mesh.Define(stage, path)
    g.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(sub["P"].astype(np.float32)))
    g.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(sub["cnt"].astype(np.int32)))
    g.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(sub["idx"].astype(np.int32)))
    g.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(sub["N"].astype(np.float32)))
    g.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
    g.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    pv = UsdGeom.PrimvarsAPI(g).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
    pv.Set(Vt.Vec2fArray.FromNumpy(sub["st"].astype(np.float32)))
    if sub["st_idx"] is not None:
        pv.SetIndices(Vt.IntArray.FromNumpy(sub["st_idx"].astype(np.int32)))
    lo, hi = sub["P"].min(0), sub["P"].max(0)
    g.CreateExtentAttr([Gf.Vec3f(*lo.tolist()), Gf.Vec3f(*hi.tolist())])
    UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(material)
    return lo, hi


def copy_material(src_stage, stage):
    src = UsdShade.Shader(src_stage.GetPrimAtPath(
        "/heavydutysteelshelving_a01/Looks/opaque__metal__heavydutyrack_painted/Shader"))
    mat = UsdShade.Material.Define(stage, "/Parts/Looks/Steel")
    sh = UsdShade.Shader.Define(stage, "/Parts/Looks/Steel/Shader")
    sh.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    sh.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    for inp in src.GetInputs():
        if inp.Get() is not None:
            sh.CreateInput(inp.GetBaseName(), inp.GetTypeName()).Set(inp.Get())
    mat.CreateSurfaceOutput("mdl").ConnectToSource(sh.ConnectableAPI(), "out")
    return mat


def main():
    found = glob.glob(str(spec.MIRROR / "**" / SOURCE), recursive=True)
    if not found:
        raise SystemExit(f"{SOURCE} not found under {spec.MIRROR}: mirror the Isaac assets first "
                         "(scripts/mirror_assets.py --list assets/mirror_list.txt)")
    src_path = found[0]
    src = Usd.Stage.Open(src_path)
    base = "/heavydutysteelshelving_a01/SM_HeavyDutySteelShelving_A01_01/"
    frame = mesh_arrays(src.GetPrimAtPath(base + "M_HeavyDutySteelShelving_A01_Frame"))
    deck = mesh_arrays(src.GetPrimAtPath(base + "M_HeavyDutySteelShelving_A01_Shelf"))

    ncomp, lab, _ = components(frame["P"], frame["cnt"], frame["idx"])
    starts = np.concatenate([[0], np.cumsum(frame["cnt"])[:-1]])
    face_comp = lab[frame["idx"][starts]]  # every vertex of a face shares its component

    OUT.parent.mkdir(parents=True, exist_ok=True)
    stage = Usd.Stage.CreateNew(str(OUT))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root = UsdGeom.Xform.Define(stage, "/Parts")
    stage.SetDefaultPrim(root.GetPrim())
    mat = copy_material(src, stage)
    meta = {"source": "assets/mirror/" + str(Path(src_path).relative_to(spec.MIRROR)), "posts": {}, "level": {}}

    # Posts: the tall components. Origin at each post's outer corner on the floor.
    for c in range(ncomp):
        pts = frame["P"][lab == c]
        lo, hi = pts.min(0), pts.max(0)
        if hi[2] - lo[2] < 1.5:
            continue
        sx = "p" if lo[0] > 0 else "n"
        sy = "p" if lo[1] > 0 else "n"
        corner = np.array([hi[0] if sx == "p" else lo[0], hi[1] if sy == "p" else lo[1], 0.0])
        sub = submesh(frame, face_comp == c, corner)
        plo, phi = write_mesh(stage, f"/Parts/Post_{sx}{sy}", sub, mat)
        meta["posts"][sx + sy] = {"outer_corner_m": corner.round(5).tolist(),
                                  "min_m": plo.round(5).tolist(), "max_m": phi.round(5).tolist()}
    assert len(meta["posts"]) == 4, meta["posts"]

    # Level: the frame components inside the band, plus the deck-plate faces inside it.
    def in_band(m, face_z):
        return (face_z > LEVEL_Z_BAND[0]) & (face_z < LEVEL_Z_BAND[1])

    comp_z = np.array([frame["P"][lab == c][:, 2].mean() for c in range(ncomp)])
    comp_h = np.array([np.ptp(frame["P"][lab == c][:, 2]) for c in range(ncomp)])
    level_comps = [c for c in range(ncomp)
                   if comp_h[c] < 0.2 and LEVEL_Z_BAND[0] < comp_z[c] < LEVEL_Z_BAND[1]]
    frame_mask = np.isin(face_comp, level_comps)
    d_starts = np.concatenate([[0], np.cumsum(deck["cnt"])[:-1]])
    d_face_z = np.array([deck["P"][deck["idx"][s:s + n]][:, 2].mean()
                         for s, n in zip(d_starts, deck["cnt"])])
    deck_mask = in_band(deck, d_face_z)
    deck_top = deck["P"][np.unique(deck["idx"][np.repeat(deck_mask, deck["cnt"])])][:, 2].max()
    lvl_pts = frame["P"][np.unique(frame["idx"][np.repeat(frame_mask, frame["cnt"])])]
    centre = np.array([(lvl_pts[:, 0].min() + lvl_pts[:, 0].max()) / 2,
                       (lvl_pts[:, 1].min() + lvl_pts[:, 1].max()) / 2, deck_top])
    UsdGeom.Xform.Define(stage, "/Parts/Level")
    flo, fhi = write_mesh(stage, "/Parts/Level/Pan", submesh(frame, frame_mask, centre), mat)
    dlo, dhi = write_mesh(stage, "/Parts/Level/Deck", submesh(deck, deck_mask, centre), mat)
    meta["level"] = {
        "components": level_comps,
        "deck_faces": int(deck_mask.sum()),
        "pan_min_m": flo.round(5).tolist(), "pan_max_m": fhi.round(5).tolist(),
        "deck_min_m": dlo.round(5).tolist(), "deck_max_m": dhi.round(5).tolist(),
        "native_deck_top_z_m": round(float(deck_top), 5),
    }
    # The source unit's outer footprint, from the posts' outer corners.
    xs = [abs(p["outer_corner_m"][0]) for p in meta["posts"].values()]
    ys = [abs(p["outer_corner_m"][1]) for p in meta["posts"].values()]
    meta["native_outer_m"] = [round(2 * max(xs), 5), round(2 * max(ys), 5)]
    stage.GetRootLayer().Save()
    META.write_text(json.dumps(meta, indent=1))
    print(json.dumps(meta, indent=1))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KiB)")


if __name__ == "__main__":
    main()
