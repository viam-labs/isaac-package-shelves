# Mailroom behavior tree: plan (draft 1, 2026-10-08)

The next round after PLAN.md rev 4, which left label reading, recipient lookup, Slack and
picking out of scope. Goal: scan the shelves for packages, find each one's label, skip
packages already handled, read the recipient, post to Slack. When the label can't be seen,
take the package to the work area, turn it until the label shows, read it, put it back.

## Ground rules

**No oracle in the robot path.** The sim knows the answers; the robot must not.

| Robot may use | Scoring only (never an input to the tree) |
|---|---|
| `wrist-cam` / `overview-cam` images | stocker `manifest` (recipients, poses) |
| vision services (`packages`, `labels` models) | stocker `obstacles` (built from the manifest) |
| barcode decode (Code128 tracking, carrier 2D codes) | the label DataMatrix (it holds the sim's package id) |
| OCR of the label text | world `raycast`, `prop_poses`, `prim_poses` |
| `arm`, `gripper`, `motion`, static obstacles (shelves, table, floor) | `probes/viam_client.package_world_state()` |
| the Slack directory / roster names (matching only) | |

The planner's obstacles for packages come from what the tree has perceived, not from
`obstacles`. Every phase is scored against the manifest after the run.

**Known limits, stated up front:**

- Reach: from the table the arm reaches levels 3-5 of the faced shelf (G3). Levels 1-2
  and other shelves are reported as out of reach until the mobile base exists.
- The wrist camera is RGB only (`get_point_cloud` raises). Reading labels is fine; picking
  needs a 3D pose of the package's front face (see Gate D).
- Code128 is not readable at 300 mm (G6). Reading the tracking number needs a close view
  (~120 mm) or OCR of the printed `TRK#` line.
- Suction picks have only been tested top-down on the table (G5a). Picking from the shelf
  front is horizontal and untested (Gate H).

## The tree

Framework: **py_trees** (BSD, mature, Python; Viam has no BT). Leaves wrap async Viam SDK
calls: a leaf starts an `asyncio` task on its first tick and returns RUNNING until the task
finishes, then SUCCESS or FAILURE. Ticks at ~10 Hz. Every leaf has a timeout.

```
Root: Repeat (until stopped)
└── Sequence "sweep"
    ├── Survey                                   # build/refresh the package list
    │   └── ForEach viewpoint in reachable_viewpoints(shelves)
    │       ├── MoveCamera(viewpoint)
    │       ├── Capture
    │       ├── Detect(packages, labels)         # vision services
    │       └── Associate                        # labels -> packages, image -> shelf position
    ├── ForEach package in blackboard.packages (nearest first)
    │   └── Selector "handle one"
    │       ├── IsKnown                          # tier 1: seen here before, already notified -> skip
    │       ├── Sequence "read in place"
    │       │   ├── LabelVisible
    │       │   ├── MoveCloseToLabel(~120 mm, square to label)
    │       │   ├── ReadLabel                    # barcode + OCR -> tracking, ship_to text
    │       │   └── Deliver                      # (below)
    │       ├── Sequence "take it to the table"
    │       │   ├── Reachable ∧ Graspable        # exposed front face, nothing on top, size ok
    │       │   ├── EstimateFacePose             # Gate D
    │       │   ├── PickFromShelf
    │       │   ├── PlaceOnWorkArea
    │       │   ├── Retry(max 4) Sequence
    │       │   │   ├── Selector [LabelVisibleOnTable, Reorient(next maneuver)]
    │       │   │   ├── MoveCloseToLabel
    │       │   │   └── ReadLabel
    │       │   ├── Deliver
    │       │   ├── PickFromWorkArea
    │       │   ├── PlaceBack                    # original spot, label facing out
    │       │   └── VerifyPlaced
    │       └── Escalate                         # post "couldn't read: shelf-a L3, bay 2" + image
    └── SaveRegistry

Deliver = Sequence
    ├── ResolveRecipient                         # fuzzy match ship_to -> roster / directory
    ├── Selector [AlreadyNotified(tracking), Notify]   # tier 2 dedup: tracking number
    └── MarkDone
```

A failed manipulation step after the pick (drop, failed place) goes to a recovery
branch: release over the table, re-detect, then Escalate. The tree never leaves a package
held by the gripper at the end of a sweep.

## Leaves

| Leaf | Viam calls | Blackboard |
|---|---|---|
| `reachable_viewpoints` | motion `get_pose`, planner feasibility check per bay | reads shelf geometry (`configs/cell.json`); writes viewpoints, `unreachable` bays |
| `MoveCamera` / `MoveCloseToLabel` | `motion.move` (component `wrist-cam`), static obstacles + perceived packages | reads target |
| `Capture` | `wrist-cam.get_image` (PNG) | writes image, camera pose |
| `Detect` | `vision.get_detections` on `packages` and `labels` | writes detections |
| `Associate` | none (geometry) | label box inside package box → pairing; projects onto the known deck plane → shelf, level, bay, approx position |
| `IsKnown` | none | registry lookup by shelf/level/bay + appearance (colour histogram / embedding) + size |
| `LabelVisible` | none | a `shipping_label` detection paired with this package, facing within ~60° |
| `ReadLabel` | `wrist-cam.get_image`, zxing-cpp, OCR | writes tracking, carrier, ship_to text, confidences |
| `ResolveRecipient` | none | fuzzy match against the roster (sim) or the Slack directory (real); confidence threshold, below it → Escalate |
| `AlreadyNotified` / `MarkDone` | none | registry keyed by tracking number |
| `Notify` / `Escalate` | `scripts/slack_notify.py` → private channel | appends to the registry |
| `EstimateFacePose` | `wrist-cam` (+ depth if Gate D picks it) | writes face centre + normal |
| `PickFromShelf` / `PickFromWorkArea` | `motion.move` approach → straight-line in → `gripper.grab` → retreat | checks `gripper.is_holding_something` |
| `PlaceOnWorkArea` / `PlaceBack` | `motion.move`, `gripper.open` | place pose: table spot (`SPOT_MM` in `probes/grip_check.py`) / recorded shelf spot |
| `Reorient` | regrasp sequence (below) | which faces have been checked |
| `VerifyPlaced` | `Capture` + `Detect` | package detected at the placed spot |

`MoveBase` is a no-op leaf now, the place where the mobile base slots in.

## New or already scanned

Two tiers, because the cheap check has to happen before reading the label:

1. **Spatial re-ID (tier 1, `IsKnown`).** A package at the same shelf/level/bay, of
   similar size and appearance as a registry entry that was notified, is skipped without
   moving closer. Tolerant of small shifts; a package that moved counts as new, and is
   re-read.
2. **Tracking number (tier 2, `AlreadyNotified`).** After a read, the tracking number is
   the authoritative key. A known tracking number updates the entry's position and is not
   notified again.

The registry is a JSON file (later Viam data) that survives restarts: tracking number,
recipient, notified time, last-seen shelf position, size, appearance. Entries not seen for
N sweeps are marked "picked up".

## Reading the recipient

1. Barcode first (zxing-cpp, already in both venvs): Code128 tracking number on our labels;
   UPS MaxiCode / FedEx PDF417 on real ones, which can include the ship-to address.
2. OCR of the SHIP TO block for the name and mailstop. Model chosen by the OCR benchmark
   (PaddleOCR as the main reader, a vision-language model for low-confidence crops).
3. Fuzzy match the name against a closed list (roster in the sim, Slack directory on a
   real site). The roster has deliberate collisions (two Alexes, J. Smith / Jo Smith); the
   mailstop breaks ties.
4. Carrier API (FedEx) is optional enrichment: weight, service, handling flags. Never
   needed for the recipient.

## Reorienting with a suction cup

What each maneuver exposes, for a carton on the table:

| Maneuver | Exposes | Notes |
|---|---|---|
| none (as placed) | top + the face toward the camera | camera can orbit for 3 more sides if reach allows |
| grasp top, yaw 90° / 180° / 270°, release | the 4 sides | the main loop |
| grasp a side, lift, rotate 90° about the horizontal, set down (tip) | the bottom | needs a side grasp and clearance; Gate T |
| flat mail face down | the other face | no clean suction primitive; slide to the table edge? Escalate for now |

The retry loop tries the cheapest maneuver first and records faces checked; after all
reachable faces, Escalate.

## Phases and gates

| Phase | Builds | Gate (scored against the manifest) |
|---|---|---|
| P0 | tree + all leaves as fakes, unit tests (like `tests/test_restock.py`'s `FakeEngine`) | every branch reachable; retry bounds hold; no double notify across a registry restart |
| P1 | Survey, ReadInPlace, Deliver against the real cell; stubs for the models until they exist | ≥ 90 % of packages with a visible label notified to the right person; second sweep sends 0 notices; out-of-reach packages listed, not failed |
| Gate D | depth: add aligned depth to the engine camera (worktree change; the D455 asset has it), or monocular box + known deck plane | face pose within ±10 mm, ±5° on 20 packages |
| Gate H | probe: horizontal suction pick from the shelf front | 10/10 pick-and-return on levels 3-5 |
| Gate T | probe: tip a carton 90° on the table | 8/10 |
| P2 | manipulation branch + recovery | packages without a visible label read or escalated; none dropped or left held |
| P3 | clutter layouts (stacked, tilted); picks only from the top of a stack | same metrics on clutter restocks |

P1 alone delivers the end-to-end goal (scan → read → Slack) for most packages.

## Dependencies

- `packages` / `labels` models: gen1 is generating now; training follows.
- OCR model: the benchmark on generated label crops (not run yet).
- Depth (Gate D) for any picking.
- The mobile base for levels 1-2 and other shelves.

## Decisions for Brandon

1. **Where it goes back.** The original spot (as asked), or a "scanned" area with the label
   facing out, which makes later sweeps trivial. Default: the original spot, label facing
   out.
2. **Where the runner lives.** Start as a client script (`probes/mailroom.py`) for fast
   iteration, then move into `module/` as `package-shelf:mailroom`, a generic service with
   DoCommand `start` / `stop` / `status`, beside `stocker`. Default: script first.
3. **py_trees** as the framework. Default: yes.
