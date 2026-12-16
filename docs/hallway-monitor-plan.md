# Hallway monitor: plan (draft 2, 2026-11-20)

Brandon, 2026-11-20: four shelf units instead of two, as a hallway with shelves on one side;
four RealSense cameras looking at the shelves to monitor where boxes are and when they are
added, moved or removed; boxes placed on shelves by people again; the infeed station removed;
noise on the perception sensors and elsewhere so the sim is more realistic. The arm stays, in
front of one unit (his answer to the arm question).

Draft 2 folds in the Fable review (docs/reviews/fable-hallway-plan.md, "go with changes"):
slats off, portrait by rendering 720 x 1280, D455-like cameras, change detection instead of
segment-and-track, the monitor's own store and ledger events, a geometry link to identities,
a structure-based pose fit instead of tags, wall-clock scoring with stated counts, P1 split.

## 1. The hallway

- Four units on one wall, all facing -x, fronts at x = 450 mm, 1000 mm pitch along y. New units
  are appended after shelf-a and shelf-b in cell.json (tag/prim ids follow list order):

  | unit | front centre y | build |
  |---|---|---|
  | shelf-a | 0 | unchanged: the arm's unit |
  | shelf-b | +1000 | unchanged spec (1524 tall, 4 levels), moved from y 1250 |
  | shelf-c | +2000 | shelf-a's spec (1829 tall, 5 levels) |
  | shelf-d | -1000 | shelf-a's spec |

- Opposite wall at x = -1350 (a 1.8 m hallway; the floor and back wall are already +-12 m).
- The arm and table stay in front of shelf-a. The table hides shelf-a levels 1-2 from its hall
  camera (finding: x -150..350, top 750); the arm's sweep covers levels 3-5. Shelf-a L1-2 are
  watched only at their ends; stated in the results, not fixed.
- Hero camera moves to the hallway's +y end looking back along it (photo-hero is behind the
  new wall today).

## 2. Removing the infeed and the slats

- extras.staging, extras.infeed and extras.slats removed from cell.json; the code paths are
  already config-gated (build_stage add_staging, gen_machine_config obstacles, fork_block), and
  the slats get the same gate. Bringing the fork back is restoring the keys.
- The slats existed for the fork. Without them the decks are the plain pans the stocker places
  on (+3 mm) and the gen1 detectors were trained on; 300 colliders/visuals fewer to render.
- The tool goes back to the AS1200 vacuum tool with the D455 wrist camera
  (extras.tool.kind != fork), `turn: false` set explicitly in the sweep config. The arm's job at
  shelf-a is the camera sweep (survey, read labels, catalogue, notify).

## 3. People place the boxes

New stocker DoCommands that leave everything else where it is:

| command | does |
|---|---|
| `put` {slot?, shelves?, levels?} | dress one parked carton, put it at a free spot (random, or asked for) with placement error; refused for a slot already placed |
| `take` {slot?} | park one placed package (no stacking in v1, so nothing can be on top) |
| `move` {slot?, shelves?, levels?} | lift one placed package and put it elsewhere |
| `people` {seed, actions, fill, mix, lookalike_p, gap_s, shelves, same_unit_p} | a timeline of the above, in the background |
| `people_status` / `people_stop` / `people_reset` | the log and state / end a timeline after its current action / park everything |

- Placement error: +-40 mm along the deck, setback 20-150 mm, yaw +-12 deg, the restock's
  turn/sideways odds. No stacking in v1.
- A "person": a plain 0.45 x 0.3 x 1.7 m box prop stands in front of the unit for a few seconds
  around each action, so the monitor sees real occlusion (not just teleports).
- Ground truth: every action appended to the people log (`people_status` `events`) with
  `wall_ms`, `sim_time` (world status), slot, action, size, from, to, and where it actually
  settled. Unknown values (no settled pose, no sim time) are left out, not sent as null.
- Unknown shelf names or levels are an error; a timeline whose attempts are all skipped
  (nothing fits, nothing placed) ends after `MAX_SKIPS` in a row with an error in
  `people_status`.
- `people` deliberately includes look-alike take-then-put pairs (`lookalike_p`) to test
  identity transfer.
- v1 is cartons only; flat mail (15-40 mm thick, below the depth noise at 2.5 m) is out of the
  depth monitor's scope and excluded from the timelines.

## 4. Four RealSense cameras

- D455-like: colour 1280 x 720; depth aligned to colour; 95 mm baseline; depth imager f at 1280
  of ~674 px (87 deg). Rendered as 720 x 1280 with `fov_deg` 65 (the colour's vertical FOV,
  horizontal in portrait): square pixels, no roll, no engine change.
- On the opposite wall at x = -1300, z = 2200, centred on each unit's y, aimed at
  (600, unit y, 1150) so the unit fills the frame. Each camera sees well into its neighbours;
  a box belongs to the camera whose unit contains its world y.
- Names `hall-cam-a/b/c/d`. Each camera's eye/target goes to the monitor as config generated
  from cell.json (as the inspection camera's did), not via the frame system.
- At ~2 m a shipping label is 40-60 px: no reads. The cameras see packages, not identities.
- Render cost: measured in P1b with a floor of 0.5x real time. Captures every 5-10 s per camera
  (a shelf doesn't need 2 s). If below the floor: on-demand render products in the engine
  (enable, wait for a valid frame, grab, disable), budgeted then.

## 5. shelf_watch (package-buddy)

A new loop in package-buddy-main with its own attribute block `shelf_watch` (the name
`monitor` is the status display). Off when unconfigured. Runs its numpy in a thread.

1. **Calibrate (once at start).** Each camera's pose is fitted to the shelf structure: depth
   points near the deck front faces and post faces (known from cell.json) -> point-to-plane ICP
   from the configured pose, a few iterations, accepted if the residual is small and the
   correction is under 50 mm / 3 deg. The fitted pose is used from then on.
2. **Per capture.** Depth -> world points with the fitted pose; for each deck of the camera's
   unit, a profile across y in 10 mm bins: the nearest front x and the top height of what
   stands on the deck (between pan top + threshold and the next deck's underside), plus a
   per-bin state from the ray test: `empty` (measured beyond the deck's back), `occupied`,
   `occluded` (something nearer than the shelf front: the arm, a person), `unknown` (no return).
   Temporal median over the last N=3 captures per bin. Thresholds from the noise:
   3 sigma of the median at that range.
3. **Change detection.** Compared with the stored deck state: an interval of bins that goes
   empty->occupied and stays for M=2 captures is `added`; occupied->empty (bins visible and
   empty, never occluded/unknown) for M is `removed`. Occluded/unknown bins never change state.
   An added and a removed interval with matching width and height (within 3 sigma) inside 60 s
   wall time, unique among all open candidates, is `moved`; otherwise removed + added.
   Position shifts under 100 mm with the same width/height update the track silently.
4. **Store.** Tracks in `module-data/shelf_watch/tracks.json` (unit, level, y span, front x,
   height, first/last seen, linked key). Restart resumes from it: no re-announcing.
5. **Arm.** While the sweep is at a level of shelf-a, that level's transitions are frozen.
6. **Link to identity.** New tested function: a track is linked to a registry key when exactly
   one registry entry's label position lies on the track's front face (y span +-30 mm, z within
   the height, x within 80 mm). Identity follows a `moved` only when that match was unique.
7. **Ledger events** (`source: "monitor"`), new statuses so `notified`/`picked_up` keep their
   meaning:

   | monitor event | ledger event | status (unidentified / identified) | app text |
   |---|---|---|---|
   | added | `appeared` | `on_shelf` / unchanged | "package added at shelf-c level 2" |
   | removed | `removed` | `removed` / `picked_up` if it had been notified, else `missing` | "taken from shelf-c level 2" |
   | moved | `moved` | unchanged | "moved from shelf-a L3 to shelf-b L2" |

   `moved` no longer maps to `notified`. On shelf-a L3-5 the sweep stays the authority for
   identified packages: a monitor change there requests a sweep of that level instead of
   writing the identified status (no gone/returned flapping).
8. **App**: monitor events in recent activity; unidentified packages in the table as
   "unidentified package" with their place. `docs/package-ledger.md` (in the package-buddy
   repository) updated.

## 6. Noise and realism

One pure function in the engine, `noise.apply(rgb, depth, intrinsics, cfg, rng)`, used by
both `_encode` and `_encode_rgbd`, unit-tested off-sim, also importable for offline replay.
Config per camera: `noise: {enabled, seed, baseline_mm, depth_f_px, min_range_mm, ...}`.

| where | model |
|---|---|
| depth axial | disparity noise sigma_d = 0.08 px on a 4 px grid (correlated, like the matching window), upsampled: sigma_z = z^2 sigma_d / (f_depth B). D455 at 2.33 m: ~7 mm, 2.65 m: ~9 mm. |
| depth edges | flying pixels: 1-2 px band on > 40 mm jumps mixed between near and far |
| depth holes | 0.3 % random; an IR-shadow band beside near edges on the baseline side (portrait: above/below); 30 % dropout on very dark pixels |
| depth range | 0 below `min_range_mm` (D455 ~520 mm at 1280 x 720; wrist camera decided in P3 against the sweep's close views) and above 6 m |
| colour | Poisson-Gaussian (read sigma 2 DN), 0.6 px blur |
| fixed-camera extrinsics | the rendered camera's true pose = configured pose + N(0, 8 mm), N(0, 0.4 deg), drawn once per boot from the seed; the camera's `pose` DoCommand reports the true pose (scoring only) |
| people | placement error and the person prop (section 3) |

Off by default, cut from v1: arm joint noise, wrist-mount error (the camera_frame probe would
absorb it), lighting flicker, stacking, nudge events.

## 7. Phases and gates

| phase | work | gate |
|---|---|---|
| P1a | infeed + slats off, vacuum tool back, on today's two-unit cell | a sweep of shelf-a after a restock: every label facing out on levels 3-4 read with the right recipient, none wrong (level 5 is out of reach, docs/mailroom-trials.md). **Passed 2026-11-20: 4 of 4 on L3-4, 0 wrong; L5 2 unread (1 unreachable); one duplicate 'unreadable' escalation** |
| P1b | hallway, four cameras, hero moved | every unit in its camera; a deck corner back-projected through each configured pose lands within 5 mm (noise off); sim speed >= 0.5x. **Passed 2026-11-20: max 3.4 mm (probes/hall_cam_check.py); 0.76x at render_every 6 with the cameras at 480 x 768 (four 720 x 1280 cameras at render_every 3: 0.43x; the cost is per camera more than per pixel). hall-cam-a sees shelf-a L3-5 only (the table)** |
| P2 | put/take/move/people + person prop + truth log; recording task: clean RGB-D of the four cameras + truth | 20 actions land where logged and nothing else moves; >= 5 recorded seeds |
| P3 | noise function + engine hook + extrinsic error | noise statistics tests (sigma within 15 % of model at 3 ranges); sweep still reads every facing label on L3-4, none wrong, with noise on |
| P4 | shelf_watch: calibration, profiles, change detection, store, link, ledger events; offline replay with noise applied per seed | over the recorded seeds (>= 60 adds/removes, >= 40 moves): add/remove recall >= 95 %, move recall >= 85 %, wrong identity transfers = 0, false events <= 1 per 100 actions; fitted pose within 10 mm / 0.3 deg of truth |
| P5 | live run with noise, monitor + sweeps, the app | the P4 numbers live on >= 40 actions; app activity matches truth; a video of the app |
| P6 | Fable review of the result; docs | findings resolved or stated |

A detected event matches a truth action when it is the same unit and level, within 150 mm in y,
and within 30 s wall time after the action settled (60 s for moves).

## 8. Risks

- Render cost (section 4) and the depth output's unknown share of it.
- Merged neighbours (15 mm gaps) are fine for change detection but make a box added flush
  against another look like a widening; handled as an `added` interval only if its width
  matches a package (>= 80 mm), else a silent update.
- Calibration failing on the lower decks' noise: fit on the upper decks and posts.
- The arm sweep after the tool swap (P1a isolates it).

## 9. Results (2026-11-20, corrected after the Fable results review)

The plan's `shelf_watch` is `hall_watch` in package-buddy (the old single-camera `watch_shelf`
owns the other name). Branches: isaac-package-shelf `hallway`, viam-isaac-sim `xarm6-hallway`,
package-buddy `feature/hallway-monitor` (latest 213bd76). Review: docs/reviews/fable-hallway-results.md.

| phase | result | gate |
|---|---|---|
| P1a | sweep of shelf-a: 4 of 4 facing labels on L3-4, right recipients, none wrong; L5 out of reach | pass |
| P1b | four units, opposite wall, 4 hall cameras (D455-like, 480 x 768 portrait, 65 x 91 deg), hero at the hallway's end; poses within 3.4 mm of the render; 0.76x real time at render_every 6 (720 x 1280 at render_every 3: 0.43x - the cost is per camera) | pass |
| P2 | people put/take/move + person prop + truth log: 28 of 28 actions where logged, nothing else moved | pass |
| P3 | noise: unit tests within 15 % of the model (near-circular: the test checks the function against its own formula); live spread 0.89-0.93 of the model at 1.5-3.5 m, 3-5 % no return. Sweep with noise: 4 of 5 facing labels on L3-4 right, 1 escalated unreadable, none wrong; same with the 520 mm minimum range | partial |
| P4 | offline replay, 9 recordings used while tuning (6 clean + offline noise, live-11..13 with engine noise; 306 actions, 383 shelf changes of which 83 unscored): add/remove 298/300, one-unit moves 19/28, wrong transfers 1, false 6 (2.0 per 100 actions). Held out (live-14, live-15, never used for tuning; 68 actions): add/remove 64/64, moves 5/8, wrong 0, false 2 (2.9 per 100). Calibration worst 9.9 mm / 0.05 deg (passes by 0.1 mm) | add/remove and calibration pass; moves, wrong, false fail |
| P5 | live, first deployed version, 4 seeds, 136 actions: add/remove 93.8 % (fails 95 %), moves 8/24, wrong 0, false 1.5 per 100. Live, final version before the review fixes, 1 seed (34 actions, short of the gate's 40): add/remove 37/37, moves 3/4, wrong 0, false 0. 0.52x real time with noise + monitor + a recording | not met as a gate |

Moves, all of them: the 9 tuning recordings hold 77 moves; 38 stay within one unit, of which 28
are scorable. Moves across units are never reported as moves (by design: a removal and an
add), so of all moves about a quarter are reported as moves. The move-order rule was written
from the two wrong transfers it removes and scored on the same recordings; with it off the
replay gives 20/28 moves and 3 wrong transfers (not the "88 %" first written here). The one
wrong transfer left is a take followed 14 s later by an unrelated arrival in the same unit.

Unscored, and why: shelf-a levels 1-2 (behind the table) and shelf-a level 3's middle (behind
the arm at home): 17 % of the people's changes are on shelf-a levels 1-3; a carton put and
taken within ~25 s while the person stands in front; actions before the monitor had adopted
the starting state.

Decided along the way (measured): moves only within one unit (the appearance grid didn't
separate cartons at ~5 mm per pixel); colour by chromaticity only (brightness differs 36-65 %
between levels); swaps in place by a height change; calibration to deck lips and tops, floor,
back wall and post flanges (the end camera is weakest along the hallway).

Fixed after the review (package-buddy 213bd76, with tests): frozen captures no longer make
shelf-a's swept levels unwatchable; a neighbour put more than a capture round later is its own
package; held events and seen counts survive a restart; an identified package seen leaving is
"unseen, the next sweep decides" instead of picked up (plan 5.7), and a move between levels
carries the label's height.

Open (review's ranking): a fresh evaluation set with the code frozen (restocked start, sweeps
running, longer dwell, a 30 min idle run, scored from the ledger per hour); move pairing by
interval ordering; the per-deck swap counter (blips on two boxes can confirm a swap); a box
half-hidden longer than the window announced twice; noise edge artefacts only along the
baseline axis, no persistent per-frame error, no roll in the pose error; identity linking
(`_link`) and the freeze not exercised live.
