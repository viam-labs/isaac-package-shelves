# Fable review: built fork / slat / staging geometry (fork-infeed 4924d2a, engine cc5f107)

Read-only, 2026-11-19. World mm. `gen_machine_config.py` lines are the working tree's (it has
uncommitted edits, as does `probes/infeed_story.py`).

## Blocking for R3/R4

**1. Two of the three "reachable" staging fork centres collide with built geometry.**
Slat centres are x 37.6 / 88.4 / 139.2 / 190 / 240.8 / 291.6 / 342.4; tines sit at centre
+-25.7 and +-77.1, 12 wide, z 875..891 when inserted.
- Centre 88.4: tine-0 spans x 5.3..17.3, inside the belt box (to x 20.9, z 835.4..895.4,
  y -460..-790; `slats.py:122-127`).
- Centre 291.6: tine-3 spans x 362.7..374.7, inside the rail (x 365.1..385.1, z 885.4..935.4,
  full slat length; `slats.py:106-108`).
- Only 139.2, 190 and 240.8 work. A box parked 2 mm off the rail (`infeed_story.py:84`) is
  centred at 363.1 - w/2, so from 240.8 it rides 122 - w/2 off the fork centre: 47 mm for a
  150 wide carton, with 39 mm past the outer tine.
- Fix: never use 88.4. Move the rail out one pitch (inner face >= 381, stand widened to suit)
  so 291.6 works. Emit the usable centres in `fork_block`.

**2. The reach evidence predates the slats.** `.scratch/reach.json` is 16:09; `cell.usda` with
slats is 16:15; the 92-component config is 16:18.
- The planner accepted tines overlapping slats: at y 140 they span 108.3..120.3 and 159.7..171.7
  against slats at 88.9..114.3 and 139.7..165.1; at y 280 a tine is dead on the 254 slat. Both
  say `inserted: true` at tine top = slat top - 4.4.
- `fork_block` spots (`gen_machine_config.py:439`) are snaps 12 and 26 mm from those points.
  None was planned against slat obstacles. The one on-grid point probed on level 3 (y 0) fails.
- Fix: re-run `fork_reach.py` on slat centres and staging 139.2/190/240.8 with the current
  config. Film insert/lift/withdraw as stored joint waypoints (plan 8.4).

**3. The wrist-cam Viam frame has no orientation.** `cell.json` has no `viam_frame_fork`, so
`gen_machine_config.py:216` falls back to translation only; `machine-vm.json` carries just
`{-67.5, 32.5, 28}`. The measured OV(0,0,1,-90) was never saved, so every camera-to-world
transform is rolled 90 deg about the view axis. Fix: run `probes/camera_frame.py`, commit, regenerate.

## Will fail or look wrong in the take

**4. The carry starts 2 mm from a rail taller than the lift.** After the 12.4 lift the box bottom
is 8 above the slats (903.4); the rail top is 935.4. The J1 swing from -y to +x pushes the box
toward +x, into the rail, until the box has left y < -450. A 290 deep box is still 72 mm inside
when the tine tips reach the slat ends. The planner has no carried-box geometry. Fix: raise
the box bottom above 945 before any J1 motion, or make the stop under 8 mm tall (the 8.1 comb).

**5. Box-to-camera clearance is 5 mm.** The box's near face is at -462 (`infeed_story.py:80`),
the plate face stops at -450, and the D435 glass is 7 proud of the plate (`build_tool.py:144`),
79 above the tine top. No heel bumper was built (8.3). Fix: near_y - 25, or add the bumper to
mesh, colliders and planner boxes.

**6. `load_rays` cannot tell "lifted" from "underneath".** Direction (link6 +x) and origin are
right, but the reach is 15 mm (`gen_machine_config.py:191`). Inserted, the resting box is 3.4 mm
above the origin, so `is_holding_something` is true before the lift and still true after the
lower at place. Static colliders also count (`gripper.py` `_fork_load`). Fix: origin +0.5,
distance 2, ignore hits with no rigid body.

## Lower

**7. The tool's 1.17 kg is probably not simulated.** link6 in xarm6.usd authors mass 0.17, COM
and inertia on the body; a body's explicit mass overrides its colliders' (`_author_tool` puts
MassAPI on the collider cubes). Not verified in PhysX. If so, F5's payload result is void. Fix:
fold the tool into link6's mass, COM and inertia; read it back.

**8. tags.json `size_mm` 25.4 includes the white margin** (`slats.py:103`); the black square is
20.32. A pose solver given 25.4 ranges every tag 25 % long. Add `tag_size_mm`.

**9. Rendering.** The rail floats: bottom 885.4, stand top 870 (`slats.py:106`). Belt and stand
overlap 6 mm in x. `r1/photo-tool-side.jpg` shows no tool and `photo-tool-front.jpg` is black.

**10.** The 37 slat boxes are static config, not tag-corrected WorldState (plan 7.4).

## Checked and fine

A fork on a slat centre puts all four tines in gaps on shelf and staging (clearance 5.8 at
worst, less than the 8 mm straight-move tolerance). The link6/EE flip, planner boxes vs
colliders, tag ids/normals/winding, belt top = slat top, and friction all check out.

## Open risk, not probed

The label scan pose: the tines lead the lens by 223 mm, and a straight-down top scan puts the
flange about 700 mm from the shoulder, at the xArm6's limit.
