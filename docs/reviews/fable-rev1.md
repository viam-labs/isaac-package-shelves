# Fable review of PLAN.md rev 1 (2026-10-07)

Reviewer: Fable subagent, read-only against `viam-isaac-sim` (branch `gripper`) and
`viam-ufactory-xarm/arm/xarm6_kinematics.json`. All points are folded into rev 3.

## Must-fix
1. Reorder: obstacles and gripper before the reach sweep. Pre-compute the reach band offline.
2. Runtime rescale of pooled props is unsupported (`place_props` = position + yaw only; scale
   and mass only at spawn). Use fixed authored sizes. Cut leaning envelopes. Park on a hidden
   fixed tray, not under the ground plane, and exclude parked props from `obstacles`.
3. Frame-system obstacles via fake generic components are unexercised here. Smoke-test right
   after P1; `gen_obstacles.py` also emits a WorldState as the fallback.
4. The G6 decode gate is under-resolved: ~2.7 px/mm at 350 mm with a 69° lens; Code128
   needs ≥ 2 px/module. Use `get_image` PNG (`get_images` is hard-coded to JPEG q90).
5. Tool axis on xArm6 `link6` vs SVA `gripper_mount` (OV z:-1): compare the cup-prim world
   pose with `get_pose(gripper)`. Store offsets in the Viam EE frame and derive the Isaac
   ones through the measured transform.

## Should-fix
- G2: "Viam FK" = motion `get_pose`; measure the constant link6→EE rotation, then test the
  residual; run on the empty stage; the engine has no per-joint sign map.
- Set `joint_limits_deg` (the SVA allows ±359°).
- Reach band: shoulder ≈ table + 267 mm. Anything below the table top is dead. Commit to the
  horizontal front-face approach. Table height and front-face x are sweep parameters; the
  sweep can run on a fake arm without Isaac.
- Thin envelopes tunnel at 1/60 s: ≥ 15–20 mm collision proxy, CCD, and deck collider plates
  as a P1 deliverable.
- Texture swap needs one material per decal and a `Decals` scope; probe one swap first. Read
  the `end_effector_prim` path from the 6.1 stage.
- The RealSense body has no collision geometry: fold it into the gripper capsule.
- The G6 "manifest vs final pose" check is tautological: compare the layout plan with the
  settled pose.

## Nice-to-have
- Cut path tracing, stacking, and top-face labels this round.
- G5a negative test (cup 30 mm off → Open).
- Measure the shelf's native dims before anisotropic scaling.
- The gripper geometry is capsule-only.
- Label PNGs never in /tmp.
- [future] the shelf anchor vs a base-pose source once the arm rides a base.
- `Sensors/Intel/RealSense/rsd455.usd` is a better wrist-camera asset than the Kaya visual.
