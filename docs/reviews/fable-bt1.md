# Fable review of docs/behavior-tree.md draft 1 (2026-10-08)

Reviewer: Fable subagent, read-only against PLAN.md rev 4, `packages/stocker.py`,
`module/main.py`, `probes/label_read.py`, `probes/grip_check.py`, `probes/viam_client.py`,
`configs/cell.json`. Isaac not run.

## Blocking

1. **Deliver sits inside both selector branches, and before PlaceBack.** A low-confidence
   `ResolveRecipient` fails "read in place", so the Selector falls through and *picks a package
   whose label was read fine*. In the table branch, a Slack error after `PlaceOnWorkArea` fails
   the sequence → Escalate → the package stays on the table. "Never leaves a package held" is a
   sentence, not a structure. Change: `Selector[IsKnown, Sequence[Selector[ReadInPlace,
   TakeToTableAndRead], Deliver], Escalate]`; the table branch ends `PlaceBack → VerifyPlaced`
   *before* Deliver; add an unconditional cleanup sub-tree at sweep start and end (holding, or
   a package detected at `SPOT_MM` → place back, else Escalate). Notify's location string comes
   from VerifyPlaced, never the pre-pick survey.
2. **Oracle leaks remain.** (a) The plan's own table makes the DataMatrix scoring-only, but
   `ReadLabel` = "barcode" and `label_read.decode` returns every format zxing finds; the
   DataMatrix carries `PKG-{seed}-{n}`. Change: a format allowlist (Code128, PDF417, MaxiCode);
   DataMatrix text is dropped and never a registry key. (b) `.scratch/generated/labels/r*/`
   holds `manifest.json` with every label's full `LabelData`; `pool.json` holds every slot's
   dims and decal layout; `label_read.py` globs the manifest today. Change: the runner never
   imports `stocker`, `pool.json` or `spec.GENERATED`/`LABEL_ROOT`; shelf geometry comes from
   the machine's frame system (the `shelf-a-level-N` fake components), as a real site would
   expose it. Add `tests/test_no_oracle.py` that AST-walks the runner package and fails on
   those imports, on `package_world_state`, and on the string literals `manifest`,
   `obstacles`, `prop_poses`, `prim_poses`, `raycast`, `place_props`, `.scratch`.
   (c) `stocker.obstacles` and `viam_client.package_world_state` are manifest-derived. Change:
   the tree builds `perceived_world_state` from Associate and passes only that to `motion.move`.
3. **Perceived obstacles vs the 15 mm gap.** Monocular deck-plane projection is ±10–20 mm;
   `GAP_MM` is 15. Inflated neighbour boxes overlap the target (planner refuses) or uninflated
   ones get clipped. Change: drop the target from the obstacle set for its own pick, inflate
   neighbours, approach as a short linear-constrained move along the perceived face normal, and
   add a disturbance gate scored from `prop_poses` after the run: neighbours move < 10 mm on
   10/10. Gate H as written checks the pick, not the neighbours.
4. **Ordering and re-planning.** `ForEach package in blackboard.packages` iterates a snapshot
   that manipulation invalidates; "nearest first" interleaves perception with disturbance.
   Change: two passes per sweep: pass A perception-only (every in-place read), pass B
   manipulation. After each PlaceBack or recovery re-survey that bay only and mark its
   neighbours stale. Replace ForEach with a cursor: "next unhandled candidate from the current
   belief". Define "bay" (the stocker is continuous in x); a fixed grid per level is enough.

## Should fix

5. **Boolean failure can't route.** Label visible but OCR low-confidence → the table won't help;
   unreachable at 120 mm → almost certainly unreachable for the pick. Change: leaves write a
   reason code (`not_visible`, `unreachable`, `unreadable`, `low_confidence`); each branch
   starts with a guard on the reason.
6. **Tier-1 key collides.** Cartons share base assets (`SM_CardBoxC_01` serves several slots), so
   a colour histogram is near-identical across the pool. Change: fingerprint the label/decal
   crop (pHash) when visible, the package crop otherwise. After PlaceBack, update the entry from
   VerifyPlaced's detection: the package now faces label-out, so the pre-pick appearance would
   call it new every sweep. Never age out unreachable or escalated entries; give escalated ones
   a retry budget.
7. **Registry durability contradicts the P0 gate.** "No double notify across a restart" vs
   `SaveRegistry` once per sweep. Change: write-ahead on every Notify and MarkDone.
8. **The reorientation table ignores the shelf → table face mapping.** A horizontal pick holds
   the front face, the one face known *not* to carry the label; after set-down the candidates
   are the four sides and the bottom, and yaw-90° maneuvers add nothing a camera orbit doesn't.
   Change: enumerate candidate faces from the pick, not "as placed"; add **Gate V**: the wrist
   cam views all four sides of the largest carton at `SPOT_MM` at 120–150 mm (unmeasured; the
   base sits 286 mm away and the table is 500 × 600, so check a 450 mm carton even fits); Gate T
   becomes the only maneuver. Flat mail: oblique look-down in place (G6 got 1/3), else Escalate;
   say so in `Graspable`.
9. **Pick reach ≠ scan reach.** `cell.json` puts the level-5 deck at 1720; the band at the front
   face is table −180 … +700 ≈ 570–1450. G3 measured scan poses at 250–350 mm only. Change:
   reach per action (scan, approach-120, pick, pull-out) per level; Gate H must include the
   pull-out (depth + clearance, cup ends near x ≈ 70) and the 90° reorientation to the table
   (cup at ~1250 mm for a 450 mm carton), plus a torque check for 4 kg cantilevered on the cups.
10. **Code128 at 120 mm is unmeasured** (0/13 at 300; ~3 px/module expected, marginal). Change:
    one `label_read.py --standoff 120` and `150` run before the tracking number becomes the
    tier-2 key; define the fallback key (recipient + bay + label pHash) now.
11. **Suction is optimistic in Isaac**: the surface gripper attaches on any raycast hit within
    20 mm, any angle, any material. Change: the grab leaf rejects when cup axis vs perceived
    normal > ~10°, and Gate H/T report the angle. Any learned policy will exploit this.
12. **py_trees traps.** A memoryless `Sequence` re-ticks earlier children every tick, which
    re-initialises async leaves and restarts moves: use `memory=True` for action sequences and
    keep conditions instantaneous. `terminate()` must cancel the task *and* call `arm.stop()`
    (verify the isaac arm's `stop` halts an in-flight `motion.move`). There is no ForEach.
    Settle ~0.4 s before Capture, as `label_read.py` does. If the sync tick model chafes, a
    ~100-line async Sequence/Selector/Retry/Timeout is honest; py_trees buys printouts and the
    blackboard, nothing else here.

## Nice to have

- Escalate "+ image" needs `files:write` and the two-step upload; `slack_notify.py` only posts
  text.
- Precompute viewpoints from the G3 success map; planner feasibility per bay at runtime is slow.
- Capture-while-moving via `Parallel` later; serial is right for P1.
- Runner as a script first is fine; log every leaf transition to JSONL so the scorer can replay.

## Phasing and stubs

Inject protocols into leaves, the same seam as `FakeEngine`: `Mover`, `Camera`, `Detector`,
`Reader`, `Gripper`, `Notifier`, `Registry`. P0 fakes run over a small synthetic world dict
that also scores the test. P1 without models: `packages` is not needed for in-place reads
(label box → deck plane → bay). For `labels` before the model lands, a clearly marked
placeholder localiser (zxing symbol *position*, content discarded) that the lint removes when
the model arrives. Don't block on the OCR benchmark: `Reader` is a protocol, the first
implementation is whatever OCR installs in the venv. Split the gate: **P1a** locate + dedup +
post location (with image once `slack_notify.py` can upload); **P1b** recipient ≥ 90 %.

## Learned leaves

Candidates, in order: clutter grasp-point affordance (directly supervised from sim trials;
motion stays model-based); Gate T tip, only if model-based fails; active viewpoint, heuristic
first. Envelope flip: the 15 mm collision proxy makes a learned flip unrealistic; keep Escalate.
Model-based forever: planning, survey, registry/dedup, matching, Slack, verify, holding checks.
Interface now: `Skill.run(obs, goal, deadline) → Outcome{status, reason, evidence}`. `obs` =
wrist image, joints, EE pose, `is_holding`, perceived target box; action = short EE deltas via
constrained `motion.move` (or joint targets) + suction; success from robot sensors only.
`prop_poses` / `place_props` are reward and reset in the trainer, never in `obs` (same lint).
Demonstrations = run the scripted leaf and log obs/action through data capture.

## First version scope

- Prerequisite: finish the G3 sweep map (PLAN.md calls it partial; no full map exists).
- Leaf protocols + fakes; P0 unit tests including the restart test and the no-oracle lint.
- Survey of levels 3–5 from the G3 viewpoints; Associate to bay via the deck plane, with
  level heights read from the frame system.
- IsKnown on label pHash + bay + size; write-ahead registry.
- MoveCloseToLabel at the standoff `label_read.py --standoff 120/150` proves.
- ReadLabel: format allowlist + venv OCR; reason codes.
- Deliver after location is verified; Notify/Escalate to the private channel.
- Cleanup sub-tree at sweep start/end.
- No manipulation. Gates D, H, T, V stay probes until P1a is scored.
