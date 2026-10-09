# Suction: the AS1200 vacuum model

Isaac's surface gripper attaches any attachment point whose ray hits a body: at any angle,
half over an edge, on porous board as on poly. With its coaxial check off (it fires on
single-step spikes) it never lets go of a pull, and the cell's rig was one welded point,
which resists any moment. A 4 kg carton held by its front face, its weight 175 mm out,
never fell. The engine now has a vacuum model (`viam-isaac-sim` worktree,
`src/isaac_module/vacuum.py`, gripper attribute `vacuum_model`):

- **Seal**, checked when the gripper closes, per cup: 8 rays around the lip along the cup
  axis. A cup seals when every ray hits the same body, the hits lie on one face (normals
  within 10 deg of each other), within 6 mm of each other (the bellows conform), within
  12 mm of the cup, and the face is within 20 deg of the cup axis. No sealed cup, no grab:
  the plugin is never asked to close.
- **Force** per sealed cup: rated -55 kPa x pi (15 mm)^2 = 38.9 N, times the share of the
  vacuum the surface keeps (assumed: corrugated carton 0.6, paper envelope 0.85, poly
  mailer 0.95; keyed by the package's name).
- **Hold**, every physics step: the payload's load m(a - g) at its centre of mass (its
  acceleration from the live velocity, smoothed 30 ms), and its moment about the cups,
  shared over the sealed cups' lips as on a rigid plate. Margins for peel (a lip point
  pulled past its share), slip (sideways force against friction 0.5 x what the cups press
  with) and twist. When the smallest, averaged over 0.1 s, drops below 1 the gripper opens.
  `gripper` DoCommand `vacuum` reports cups, margin and what let go.

Test-time masses: `restock` takes `masses: "random"` (seeded per kind: small cartons
0.3-1.5 kg, medium 1-3, large 2-4, envelopes 0.05-0.25, mailers 0.1-0.5), set live with
the world's `set_masses` and recorded in the manifest for scoring. The robot never reads it.

## What it says the AS1200 can pick (probes/vacuum_statics.py)

By the **front face** from the shelf, with 3 m/s^2 of pull-out and turn: every small carton
(margin 2.4-13); medium cartons up to about 1.5-2.9 kg depending on depth; **no large
carton** (2.6-4 kg, margin 0.33-0.70): its weight is 125-210 mm out from cups at +-42 mm,
and the top cups peel. By the **top face**: everything in the pool, flat mail with huge
margins; but a carton's top is rarely reachable on the shelf (the tool is 165 mm long,
110-160 mm is left above a tall carton).

So the pick-and-turn branch escalates a package it judges too heavy for its face
("too heavy to pick by its face") rather than trying: the robot doesn't know the mass,
but its size from depth bounds it, and a pull that starts to peel can set it back down.

## Live checks (probes/vacuum_check.py, 2026-10-09)

| Case | Cups sealed | Min margin | Result | Statics |
|---|---|---|---|---|
| top, carton_03 0.5 kg | 5 | 15.8 | held through lift, hold, swing | |
| top, tilted 12 deg | 5 | 15.6 | held | within the bellows' 20 deg |
| top, tilted 30 deg | 0 | | no grab: 3 cups' lips 16 mm apart, 2 across the box's edge | |
| top, 60 mm toward an edge | 3 | 2.8 | held; 2 cups over the edge | |
| top, 6 kg (over the arm's payload) | 5 | 1.08 | held | 1.98 static |
| shelf front face, carton_11 (350 mm deep) 0.8 kg, long side vertical | 5 | 2.16 | held through the pull-out | 2.38 static |
| same, long side horizontal | 5 | 1.39 | held | |
| 1.6 kg, long side vertical | 5 | 1.07 | held, barely | 1.19 static |
| 1.6 kg, long side horizontal | 5 | | **peeled** during the pull-out | < 1 |
| 3.0 kg, long side horizontal | 5 | | **peeled** during the pull-out | < 1 |

The cups' long side (+-42 mm) vertical is worth half again in margin on a face pick, so the
pick uses that roll (OV theta 90 with the cup axis +x). The carry from the pull-out pose to
over the table needs a different arm configuration (the straight move hit the arm's own
base): the place leaf's work.
