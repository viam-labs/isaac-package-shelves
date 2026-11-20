# Review: hallway monitor plan (draft 1)

Reviewed: `docs/hallway-monitor-plan.md` against `configs/cell.json`, `shelf/`, `scripts/gen_machine_config.py`, `packages/stocker.py`, the engine worktree (`~/viam/wt-isaac-sim-xarm6`, 17fc3c0) and package-buddy (`feature/hallway-monitor`, 0180208). Nothing was run; every claim below is from reading code and doing the arithmetic. Items I could not settle from the code are marked "not verified".

## Verdict: go with changes

- P1 to P3 (hallway, infeed off, people actions, noise) are sound in outline. They need the fixes in findings 3, 5, 6, 8 and 9.
- P4 and P5 (the monitor and its gates) are not ready to build as written:
  - the registry merge the plan relies on does not exist (finding 1);
  - the event names collide with the ledger's existing meanings (finding 2);
  - the gates cannot be measured as stated (finding 4);
  - segment-and-track fights the stocker's own 15 mm gaps (finding 7).
- Render cost (finding 5) looks moderate, not blocking, but it needs a floor in P1.
- Recommended order: fix section 5 and the gates on paper first, then start P1. P1 to P3 do not depend on those decisions, apart from the event log format in P2.

## Arithmetic (camera at x -1300, z 2200, aimed at x 600, z 850, portrait 42 x 69 deg)

| quantity | plan | computed |
|---|---|---|
| slant range to the aim point | ~2.0 m | 2.33 m (1900 across, 1350 down); pitch 35.4 deg down |
| straight-line range to the unit's top front edge / deck-1 front edge | - | 1.79 m / 2.75 m |
| depth along the optical axis to the same two points (what pixel scale and depth noise depend on) | - | 1.64 m / 2.65 m |
| focal length (1280 px over 69 deg) | - | 931 px; 0.57 px/mm at the top, 0.40 at the aim point, 0.35 at deck 1 |
| width seen at the shelf front (x 450) | ~1.5 m | 1.26 m at z 1829, 1.31 m at the level-5 deck, 1.70 m at z 850, 2.04 m at deck 1 (1.79 m at the aim point itself) |
| vertical | floor to top | rays from 0.9 to 69.9 deg below horizontal; the unit needs 6 to 51 deg |
| 4 in label width | ~45 px | 58 px (top) to 36 px (deck 1), 41 px at the aim point |

- **Coverage holds.** A 914 mm unit fits with 170 mm to spare each side at its narrowest (the top). Each camera also sees 90 to 475 mm into each neighbouring unit, so a box near a unit's edge will be seen by two cameras (finding 10).
- **The label claim holds.** No barcode or OCR reads at that size.
- **The aim wastes rows.** The bottom 370 of 1280 rows see only hallway floor, and there are 120 spare rows above the tallest package. Aiming at z of about 1150 centres the unit. Minor.
- **Deck surface visible under the deck above** (75 mm pans, slat tops 25 mm above the pan, shelf-a levels):

  | level | visible depth of 610 mm |
  |---|---|
  | 1 | ~300 mm |
  | 2 | ~390 mm |
  | 3 | ~560 mm |
  | 4, 5 | all |

  Front faces at the stocker's 20 to 150 mm setback are visible on every level. A second row is not visible on levels 1 and 2. The plan says this.
- **The table hides more than the arm.** The table (x -150..350, top 750) blocks everything on shelf-a's front below z of about 660 across its 600 mm width. That is level 1 entirely and most of level 2, permanently. The sweep covers levels 3 to 5 only (`gen_machine_config.py:469`). Nothing watches shelf-a levels 1 and 2 in the middle. The plan mentions only the arm.

## Plan claims checked that hold

- 914.4 mm units at 1000 mm pitch leave 85.6 mm between neighbours. Fronts at x 450 and a wall at x -1350 make a 1.8 m hallway. The arm base is at x 0 and the table spans x -150..350, so both fit.
- The config gates for removing the infeed already exist: `add_staging` returns when there is no staging (`build_stage.py:157-159`), the staging and infeed obstacles are conditional (`gen_machine_config.py:118-125`), and `fork_block` returns `None` without a fork or staging (`:428-429`). The photo cameras are gated by `photo_cams_active`.
- `add_lights` loops over the shelves (`build_stage.py:238-245`).
- 0.74x matches commit afc1bb8.
- Depth is distance to the image plane from the same frame as the colour image, quantised to 1 mm (`sim_manager.py:3352`, `camera.py:59`).
- Not found: the plan's statement that the fork's tines made the close sweep viewpoints collide on 2026-11-19. `docs/fork-infeed-plan.md` does not record it. It does not affect the plan either way.

## Findings

Ranges in the findings are depths along the optical axis (1.64 m at the unit's top, 2.33 m at the aim point, 2.65 m at deck 1) unless they say otherwise.

### 1. The identity merge the plan relies on does not exist (blocks P4)

- **Problem.** Section 5.5 says the registry's "existing matching (match / inside)" merges a `cam:<id>` entry with what the sweep reads. Neither function can.
- **Evidence.**
  - `Registry.match` (`sweep/registry.py:329-345`) needs status `notified`, the same level, position within 60 mm, size within 30 mm and a dhash within 10 bits. The stored fingerprint is a label crop from the wrist camera at 150 mm. The monitor's fingerprint is a front-face patch from 2.3 m at 35 deg. They will not be within 10 bits.
  - `Registry.inside` (`:347-363`) needs `box_mm`, which only the fork set, and status `notified`.
  - `_resolve_escalation` (`:167-182`) only closes `place:` keys.
  - `Entry` needs `bay`, `position_mm` (the label's centre), `size_mm` (the label's size) and a label `fingerprint` (`:31-57`). A monitor track has none of those in that sense.
  - The sweep will also create its own `place:` or `trk:` entry for every package it sees on shelf-a, so each package there gets two entries.
- **Change.**
  - Keep monitor tracks in their own store, not as `Entry` rows.
  - Link a track to a registry key by geometry only: the read label's world position lies on the track's front face or inside its volume, with a margin that covers the extrinsic error.
  - Require exactly one candidate, as `match` does (`:345`). Otherwise leave it unlinked.
  - Write this as a new, tested function. Section 5.5 should describe it rather than cite `match`/`inside`.

### 2. Monitor events collide with the ledger's event set and statuses (blocks P4 and the app)

- **Evidence.**
  - `nudged` is not in `EVENTS` (`ledger.py:30-31`). `Ledger.emit` raises `ValueError` (`:78-79`).
  - `moved` maps to status `notified` (`ledger.py:39`). An unidentified package that moves would show as "recipient notified".
  - `gone` maps to `picked_up` (`ledger.py:40`), and the app prints "picked up" and "left after ..." (`PackagesApp.tsx:49, 210`). The ledger's own rule is that a never-notified package that disappears is `missing`, not a pickup (`ledger.py:45-46`, `registry.py:394-401`).
  - `unseen` already exists and means "not seen on the last sweep, probably gone", status `checking` (`ledger.py:43-44`). The plan's `unseen` means the opposite: occluded, assume still there.
  - `Registry._emit` hardcodes `source="sweep"` (`registry.py:89`).
  - On shelf-a two writers decide the same fact on different clocks: `end_sweep` after two sweeps (`registry.py:365-405`) and the monitor after 60 s. `seen_again` emits `returned` for a `picked_up` entry (`:227-232`), so disagreement shows up as gone/returned flapping in the app.
- **Change.** Add a table to section 5 with one row per monitor event: ledger event, status, app wording.
  - Occlusion stays internal to the monitor. It never becomes a ledger `unseen`.
  - Unidentified packages get their own statuses (for example `on_shelf` and `removed`), so `picked_up` and `notified` keep meaning what they mean now.
  - The monitor calls `ledger.emit` directly with `source="monitor"`.
  - State the precedence on shelf-a. Suggested: the sweep stays the authority for identified packages on levels 3 to 5, and a monitor change there triggers a sweep of that level instead of writing status.
  - Update `docs/package-ledger.md` and any cloud query that repeats the STATUS map (not verified: I did not read it).

### 3. Portrait mounting and camera frames are not supported the way the plan assumes (blocks P1)

- **Evidence.**
  - A fixed camera is aimed by `target`, and `look_at_quat` has yaw and pitch only (`spatial.py:140-154`). There is no roll.
  - A `frame` on the component is folded into spawn attributes (`models/utils.py:50-58`). The `target` branch wins over it (`sim_manager.py:3310` before `:3317`). Without `target`, the frame's orientation is read as a +X-forward, +Z-up camera (`:3317-3320`), not Viam's z-forward camera. A frame written the Viam way is 90 deg off.
  - No fixed camera has a frame today. Photo cameras have none (`gen_machine_config.py:356-363`). The inspection camera's pose reached package-buddy as config (`:462-464`).
  - Package-buddy's back-projection takes (eye, look) with no roll, one `fx` and a centred principal point (`sweep/fork.py:117-121`). The sweep camera's pose comes from the mover, not the frame system (`sweep/viam_io.py:236`).
- **Change.** Pick one and write it down.
  - **Simplest:** render 720 x 1280 with `fov_deg: 42`. The engine's `fov_deg` is horizontal and pixels stay square (`sim_manager.py:3325-3338`). No roll, and by reading the code no engine change (not run). Pass each camera's eye and target to the monitor as config generated from `cell.json`, as the inspection camera did.
  - **If a visible D435 body on the wall matters:** mount it the inspection-camera way (`body_usd`, `parent_prim: /World`, rpy; `gen_machine_config.py:369-379`), and rotate the image in the monitor.
  - Either way, add a P1 gate with noise off: a known point (a deck's front corner) back-projected through each hall camera's configured pose lands within 5 mm of `cell.json`. `probes/camera_frame.py` does this for the wrist camera.
  - In the noise table, the IR-shadow band is "left of near edges" only for a landscape sensor. Portrait puts it above or below.

### 4. The P4/P5 gates cannot be measured as written

- **No event-matching rule.** The plan does not say what counts as a detected add: which deck, how far off in position, how late. Without that, 95 % is not a number.
- **Two clocks.**
  - Ground truth is "sim time". The stocker waits in wall time (`stocker.py:445, 552`).
  - The registry and ledger stamp `time.time()` (`registry.py:103, 113`; `ledger.py:82`).
  - The sim runs at 0.74x now and will be slower (finding 5).
  - The monitor's "2 s", "30 s" and "60 s" have no stated clock. At 0.3x, 60 wall seconds is 18 sim seconds.
- **Too few trials.** P2's "20 random actions" is about 5 of each kind. One miss is 80 %. A 95 % gate needs on the order of 60 or more adds/removes and 40 or more moves. "At most 1 false event per 30 min" from a single 30-minute run is one sample.
- **"P2's recorded frames" do not exist.** P2 has no recording task. The hall cameras are a P1 deliverable, and the noise arrives in P3, so anything recorded in P2 is clean.
- **Nothing scores identity.** A `moved` that carries the wrong tracking number counts as a success (finding 11).
- **Change.**
  - The stocker logs both `wall_ms` and `sim_time` per action. The world's `status` already returns `sim_time` (`sim_manager.py:2333`).
  - The monitor runs on wall time, since it is the robot. Scoring is in wall time.
  - Define a match: same unit and deck, within 150 mm across, within T seconds.
  - Add a recording task: clean RGB-D from the four cameras plus truth, several seeds.
  - Write the noise as a pure function `apply(rgb, depth, intrinsics, seed)`. P4's offline replay then applies it per seed. Extrinsic error is applied offline by perturbing the assumed pose.
  - State the action counts per class.
  - Add two measures: identity carried correctly through moves, and wrong identity transfers (target 0).

### 5. Render cost: the projection is moderate, but the fallback is unbuilt engine work and the measurement belongs in P1

- **Evidence.**
  - Every configured camera renders on every rendered step: `world.step(render=...)` (`sim_manager.py:329-331`). The engine has no per-camera pause (no render-product handling in `sim_manager.py`).
  - `cell.json` contradicts itself. `_photo_cams_doc` says "render only when asked". `_photo_cams_active_doc` records the measured truth: 20 cameras held the L4 to 3 to 5 steps/s.
  - Commit afc1bb8 removed three cameras (overview-cam at 1280 x 720, photo-infeed and photo-place at 1920 x 1080) and the sim went from 0.50x to 0.74x. That is about 0.65 wall seconds per sim second for 5.1 megapixels of colour.
  - Four 720p cameras are 3.7 megapixels. Scaling by pixels or by camera count gives roughly 0.45x to 0.55x. This is an estimate: none of the three removed cameras rendered depth, and I do not know what the depth output adds.
  - At that speed a 30 sim-minute P5 run is about an hour of wall time per attempt.
- **Change.**
  - Move the speed measurement into P1, with a gate (for example at least 0.5x with all four cameras configured). The plan's "could halve" is about right; what is missing is a floor that decides whether the fallback is needed.
  - If it is needed, budget the engine work: enable a camera's render product, wait the frames RTX needs to produce a valid image, grab, disable.
  - A 2 s cadence is more than a shelf monitor needs. One capture per camera every 5 to 10 s gives the same adds and removes, and it is the cheaper fix if on-demand rendering exists.

### 6. Depth noise: the formula is right in form, but the magnitude undermines the monitor's thresholds

- **Formula.** sigma_z = z^2 x 0.08 / (f x 50 mm) is the standard stereo model. The focal length must be the depth imager's, not the colour camera's:

  | f used | sigma at 2.33 m | sigma at 2.65 m |
  |---|---|---|
  | colour, 931 px | 9 mm | 12 mm |
  | D435 depth at 1280 (about 674 px) | 13 mm | 17 mm |
  | D435 depth at 848 (about 447 px), the plan's fallback resolution | 19 mm | 25 mm |

  Section 6 does not say which f.
- **Against the thresholds.** Section 5 uses "deck top + 15 mm", "height > 15 mm" and 10 mm cells. At 1 to 1.5 sigma the empty deck produces occupied cells unless frames are averaged.
- **Flat mail.** Envelopes are 15 mm thick and mailers 25 to 40 mm (`assets/generated/packages/pool.json`: 20 of 48 slots). They are below or at the noise. The gen1 detector is weak on exactly those classes: envelope AP50 0.64, mailer 0.37 (`docs/training-runs.md:76-82`). A 95 % gate cannot hold if `people` puts flat mail.
- **Independent per-pixel noise is the easy case.** Real stereo error is correlated over the matching window and averages away much more slowly.
- **Baseline.** "Every depth camera" gets 50 mm, but the vacuum-tool wrist camera is the D455 asset with a 95 mm baseline (`gen_machine_config.py:338`).
- **Minimum range is missing.** A D455 returns nothing closer than about 0.4 to 0.5 m at 1280 x 720 (from memory; check the datasheet). The sweep's close views are at 150 mm (`gen_machine_config.py:469`). That is the largest realism gap for the wrist camera. `DepthSource.min_range_mm` exists for it (`sweep/depth.py:8-9, 45`), and turning it on may change the P3 gate's result.
- **D435 at this range.** The D435 is the short-baseline RealSense. A D455 halves the noise, and the repo already mounts one. The user said "RealSense", not a model.
- **Change.**
  - State f and the baseline per camera.
  - Apply the noise in disparity on a coarse grid (3 to 5 px), then upsample, so it is correlated.
  - Decide min range on purpose, per camera.
  - Derive the monitor's thresholds from sigma (at least 3 sigma after temporal median), not fixed 15 mm.
  - Declare flat mail out of the depth monitor's scope for v1, or detected from RGB only with its own, lower gate.

### 7. Segment-and-track is the hard way; the stocker's own layout defeats it

- **Evidence.**
  - The stocker packs neighbours 15 mm apart (`stocker.py:34`, `GAP_MM`). At 0.35 to 0.57 px/mm and 13 to 25 mm of depth noise, a 15 mm gap is not resolvable in a 10 mm height map. Merged blobs are the normal case, not the "touching boxes" edge case of section 8.
  - The split depends on the gen1 detector. Its training images came from the Replicator generator's base- and arm-camera viewpoints (`docs/training-runs.md:23, 47`). Not verified: I did not read the generator's camera distances or resolution. The plan itself says it never saw portrait views at 2 m.
  - A 150 mm carton is 55 to 85 px in a hall-camera frame, before the frame is resized to the detector's input. Not verified: I did not find the input size. Managed tflite detectors are usually 320 to 384 px square, which would leave that carton about 15 to 25 px.
  - The detector also runs on 4 CPU threads of an 8-vCPU VM (`gen_machine_config.py:498`; `scripts/cloud_vm/vm.env:7`) that is running Isaac.
  - The connected-components, Hungarian and K-of-N machinery is built on those blobs.
- **Simpler alternative for v1: change detection on a per-deck profile.**
  - For each deck and each 10 mm bin across the unit, keep the front x and top height, median-filtered over N frames.
  - An event is an interval of bins that changes and stays changed: empty to occupied is added, occupied to empty is removed.
  - A removed and an added interval of similar width and height within the window is moved.
  - A box added touching another is still a changed interval, so no instance segmentation is needed.
  - The detector becomes optional: it can label the kind for the app.
- This is also what the user asked for: "where boxes are and when they move / get added / get removed".

### 8. The stocker places packages into the slats (likely blocks P2)

- **Evidence.**
  - `plan()` puts a package at `levels_mm[i] + 3 mm` (`stocker.py:159-160`).
  - Every deck of every shelf now carries 25.4 mm slats with box colliders (`shelf/slats.py:44-57`, `build_stage.py:147-153`).
  - `packages/` has no changes between `package-buddy-sweep` and `hallway`, so the stocker predates the slats.
  - A placement counts as `ok` only when it settles within 10 mm of the planned height (`stocker.py:468, 479`). A package pushed up onto the slats is about 22 mm high, so it is not `ok`: restock re-places it up to three times and reports `all_ok` false (`:550-560`).
  - Not run. If restocks on the slatted cell have been reporting `all_ok` true, I am missing an offset somewhere.
- **Change.** Either:
  - place at slat top + drop, and use the slat top as "deck top" in the monitor; or
  - drop the slats. They exist for the fork. With the fork removed, 4 units x 5 levels x 15 slats is 300 visuals and 300 colliders that cost render time and put shelf-a's decks in a state the vacuum sweep and the gen1 detectors (trained 2026-10-09, before slats) were not validated on. Config-gate them like staging.
- Related: `take` of the base of a stack moves the box on top. P2's gate "nothing else moves" then fails by physics. Refuse it, or log the secondary motion as truth.

### 9. Tag calibration as planned does not fit, and it is a hard dependency

- **Size of the error.** N(0, 0.4 deg) per axis is 16 to 19 mm at the shelf. That dominates the 8 mm translation. A 2 sigma draw shifts points about 35 mm and tilts a deck plane 8 to 13 mm across the unit. The fixed deck thresholds do not survive that. The correction is therefore required for P4, not optional.
- **The tags do not fit.**
  - Posts are 70 mm square (`shelf/spec.py:38`). An 80 mm tag does not fit.
  - The existing slat tags are about 20 mm, which is 7 to 11 px for the hall cameras: unusable.
  - An 80 mm 36h11 tag at 1.64 to 2.65 m is 45 to 28 px, or 5.6 to 3.5 px per module. With 0.6 px blur and JPEG that is at the edge of detection on the lower half of the unit.
- **Ids.** A slat tag's id is `100 * shelf_index + 10 * level + k` (`shelf/slats.py:11, 49, 53`). It follows list order, not the name. Putting shelf-d first in `cell.json` renumbers shelf-a's tags. Append the new units after shelf-a and shelf-b, and give new tags an id range clear of 0 to 460.
- **Change.** Fit each camera's pose to the shelf itself from depth and colour: deck front edges at known x and z, post edges at known y. It needs no tags, and it is what a real install would do. If tags are kept, use 120 mm or larger on placards, with a multi-tag fit of the tag centres.
- **Gate.** The fitted pose is within X mm and Y deg of the camera's `pose` DoCommand (`camera.py:157`). That command is ground truth: scoring may use it, the monitor must not.
- **Scope.** The error is "drawn once per boot", so "every N minutes" recalibration tests nothing. Fit once at start.

### 10. The occlusion rule is worded backwards, and several monitor cases are missing

- **Wording.** Section 5.3 says a region is visible when "the cells it covered have depth returns in front of where it was, i.e. not occluded". Returns in front of where it was mean an occluder. Define it per ray, for the pixels the track's face projected to:
  - measured depth beyond expected + margin: empty;
  - within the margin: present;
  - nearer than expected - margin: occluded;
  - 0 (dropout, IR shadow): unknown, treated as occluded.
- **The arm.** The tool at a bay front can become an occupied blob. K=3 at 2 s is 6 s, and a close view may dwell longer (not measured: neither the dwell nor whether the tool enters the over-deck volume). Package-buddy knows when a sweep is at a level: freeze shelf-a transitions for that level, or mask the arm's volume.
- **Restart.** Tracks are not persisted in the plan. A module restart re-announces every package on four units as `arrived`. Persist tracks, or start silently from the stored state.
- **Overlap.** A box at a unit's edge is seen by two cameras (each sees 90 to 475 mm into its neighbours). The plan filters to "the unit the camera faces", which is correct. Say it is by the box's world y, so that a box on a neighbour's edge is not dropped by both cameras or announced twice.
- **People never occlude.** Actions are teleports. The case section 8 calls hardest (something in front of the shelf for several seconds) is only exercised by the arm, at one unit. A plain box "person" prop parked in front of a unit for a few seconds around each action is cheap. It tests more than arm joint noise or light flicker does.
- **Event loop.** The sweep runs as an asyncio task on the service's loop (`sweep/core.py:166`). Four 720p back-projections plus detector calls every cycle must run in a thread. Otherwise they stall the sweep and gRPC.
- **Name.** Package-buddy already has a `monitor` attribute, `MonitorSettings`, `MonitorLoop` and `_build_monitor`. They are the status display (`service.py:103-133, 321-324, 640-666`). Call the new thing something else (`shelf_watch`), with its own attribute block.

### 11. A false `moved` transfers a tracking number

- **Problem.** Section 5.4 matches a missing track to a new one by "size + fingerprint within 30 s" and carries the identity across.
- **Evidence.**
  - The pool has many look-alike cartons: 125, 150, 180 and 210 mm cubes, and several 250 x 250 fronts (`pool.json`).
  - Size is measured with 13 to 25 mm noise at 2 to 3 mm per pixel.
  - A dhash of a brown carton face at 60 px does not separate them.
  - A `take` followed within 30 s by a `put` of a similar carton is read as one move. The app then tells a recipient their package is at shelf-c level 2.
- **Change.**
  - Carry identity only when the match is unique among every candidate in the window.
  - Otherwise emit removed plus added, with the new one unidentified.
  - Put look-alike take-then-put pairs in the `people` timeline on purpose, and gate on wrong transfers (finding 4).
  - Cross-unit identity transfer can be cut from v1 without losing what was asked for.

### 12. P1 gate fails as written: photo-hero is behind the new wall

- **Evidence.**
  - `photo-hero` is at x -1.65 and `photo-wide` at x -1.9 (`cell.json`, `photo_cams`). The opposite wall is at x -1.35.
  - Not verified: whether RTX would cull a single-sided wall for a camera behind it.
  - From inside a 1.8 m hallway no 56 deg camera sees four units square-on.
- **Change.** Move the hero camera to the hallway's end, looking along it. Or author the wall so cameras behind it see through, and confirm with a photograph.
- **What is fine.** The stocker's park grid starts at x -2600 (`stocker.py:40`), so parked packages end up hidden behind the wall. The floor and back wall are already +-12 m (`build_stage.py:212-229`), so the "extended to cover" work is not needed. Only the opposite wall is new.

### 13. Tool switch and the pre-fork sweep: the path exists; the claim "as before the fork" needs a number

- **Verified.**
  - With `extras.tool.kind` other than `fork`, the generator emits the AS1200 gripper and the D455 wrist camera with its measured frame (`gen_machine_config.py:166-172, 304-354`; hfov 90 at `:468`).
  - `sweep` drops the fork port (`sweep/core.py:151`). `infeed` without a fork returns "no fork configured (sweep.fork)" (`:183-184`). That is the plan's behaviour with different wording.
  - "Flipping disabled" holds by absence. `turn` defaults to true when there is no fork (`service.py:262`), but with no `extras.inspect` there is no handler, and the tree treats that as not enabled (`sweep/tree.py:75, 495`). Setting `turn: False` explicitly in `sweep_service` would make it deliberate.
  - The sweep-path diff since `feature/shelf-sweep` is small (tree.py 7 lines, viam_io.py 4).
- **Not the same cell as before the fork.**
  - Shelf-a now has slatted decks. Fine levels 3 and 4 are 30 separate planner boxes (`gen_machine_config.py:102-110`).
  - The inspection station is gone.
  - Stocker placements sit on or in slats (finding 8).
- **Change.**
  - Split P1. P1a: tool swap and infeed off on today's two-unit cell, gated on a sweep that reads at least N of M labels against the manifest, compared with the last vacuum result in `docs/mailroom-trials.md`. P1b: the hallway, the cameras and the speed gate. That isolates the "config drift" risk the plan itself lists.
  - Give P3's "still reads labels with noise on" the same number.

### 14. Over-scope to cut or default off

- `nudged` events: a 30 to 150 mm shift against 13 to 25 mm noise and unresolved extrinsics is the first source of false events. Record position updates on the track without a ledger event.
- Stacking in `people`: it adds physics topples and base-removal cases before the basic events are scored.
- Arm joint-reading noise: `_settle` and the stall logic read the same joint positions (`arm.py:189-222`, tolerance 0.5 deg at `:81`). The risk is small and so is the value for an arm that only carries a camera. Keep it off by default until the monitor passes.
- Lighting flicker, the app's camera filter, periodic recalibration.
- The wrist-mount error: the wrist frame is measured from the lens prim by `probes/camera_frame.py`. Re-running the probe would absorb the error. Say the probe must run with noise off.
- "Seeded, so results stay reproducible": per-frame noise is reproducible only offline. Live capture times follow the wall clock.
- Apply the noise in both `_encode` and `_encode_rgbd` (`camera.py:99, 114`), or streams and `get_image` callers see clean frames.

## Suggested phase order

| phase | work | gate |
|---|---|---|
| P1a | infeed off, vacuum tool back, slats decided (finding 8), on the two-unit cell | sweep reads at least N of M labels |
| P1b | hallway, four cameras (720 x 1280), hero camera moved, on-demand rendering | every unit in view; camera pose check within 5 mm; sim speed at or above the agreed floor |
| P2 | `put`/`take`/`move` with wall and sim time in the log; recording of clean frames + truth | 20 actions land where logged; a recorded set of at least 5 seeds exists |
| P3 | noise as a pure function + engine hook; extrinsic error; structure-based pose fit | noise statistics tests; fitted pose within X mm / Y deg; sweep still reads N of M |
| P4 | change-detection monitor, own store, ledger table (finding 2), link rule (finding 1), offline replay over seeds | stated counts per event class; match rule; wrong identity transfers = 0 |
| P5 | live run, app | as P4, live, at the measured sim speed |
