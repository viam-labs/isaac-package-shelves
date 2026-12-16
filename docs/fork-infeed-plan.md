# Fork, slatted shelves and infeed: plan (draft 1, 2026-11-19)

Brandon's brief, in short:

- A **fork** (`fork_xarm850.stl`) replaces the vacuum gripper. It picks packages from underneath.
- Every shelf deck gets **1" × 1" slats about 1" apart**, so the tines go between the slats and under the box.
- Every 6th slat carries a **unique AprilTag**, which identifies the shelf and gives its orientation.
- A **staging area** with the same slats sits on the table next to the arm, at the end of an **infeed**. Boxes arrive on the infeed. The arm scans the label, the package is catalogued, and the arm picks the box up and places it on a shelf.
- Shelf sweeps then only **track** packages: moved from where we recorded them, or picked up (which opens a spot).
- **Package flipping is disabled.**
- A **D435** on UFACTORY's standard RealSense bracket replaces the D455 wrist camera.
- Review gates for Brandon:
  - **R1**: a picture of the fork, bracket and camera;
  - **R2**: a picture of the shelves;
  - **R3**: a video of label scanning and pickup at the infeed;
  - **R4**: a video of the box placement.
- A Fable advisor reviews adversarially: this plan, along the way, and the working sim.

## 0. What was measured (2026-11-19)

**Fork** (`fork_xarm850.stl`, OpenSCAD, mm, watertight, 434 cm³):

- The mounting plate is 186.2 × 80 × 18 thick. Four Ø6.6 holes sit on a Ø50 circle around the plate centre (0, 40), which is the xArm flange pattern (ISO 9409-1-50-4-M6).
- It has 4 tines, each 12 wide × 16 thick (in STL z, 0..16) × ~230 long past the plate.
- The tine centres are at x = ±25.7 and ±77.1, a pitch of **51.4 mm**.
- The tines all lie on one side of the flange axis. Their top surface is 24 mm below the axis; their centreline is 32 mm below it.
- Mass is **1.17 kg** in aluminium or about 0.3 kg in PLA. Which material it's made of is open question Q1.

**Slat fit:** with a 1" slat and a 1" gap, the gap pitch is 50.8.

- The 12 mm tines leave **6.7 mm** of clearance each side in a 25.4 gap.
- Across the four tines, the 0.6 mm per pitch mismatch adds up to 0.9 mm at the outer tines.
- The tines are 16 thick under a 25.4 slat top, which leaves 9.4 mm to lift into before the tine top meets the box.

**Bracket** (STEP, one part, MM0154): a 3 mm plate. It is a Ø75 ring around a Ø~35 bore, plus a tab reaching **75 mm** out from the bore centre, with the camera's slots at the tab end. The plate sits between the flange and the tool.

- Brandon's screenshot gives the D435's **left IR imager** relative to the bracket's mate connector (at the bore): (−17.5, 23.1, −67.5) mm.
- Read with the meshed STEP, that means:
  - **67.5** along the tab;
  - **23.1** in front of the plate, along the tool axis;
  - **17.5** across, along the camera's long axis (the left imager is 17.5 from the D435's centre).
- So the camera looks along the tool axis (the tines' direction), from 67.5 mm off the axis.
- R1 confirms all of this by eye.

**Camera:** Isaac 6.1 ships no D435 asset, only the D455, D457 and D555.

- A D435 body is authored to its real size: 90 × 25 × 25, rounded.
- An Isaac camera is set to the D435's colour stream: 1920 × 1080 at 69.4° × 42.5°. Its depth map comes from the same frame.
- The colour lens sits about 15 mm from the left imager, toward the camera's centre side. The depth-to-colour extrinsic (about 15 mm) is taken from the D435 datasheet.

**Proposed fork orientation:**

- The tines sit on the flange's "down" side.
- The bracket tab points the other way ("up"), so the camera sits about 92 mm above the tine top. That places it on the opposite side of the flange, and 67.5 > 40 keeps it clear of the fork plate.
- The camera looks out over the tines at whatever is in front of them.
- The bracket's alternative roll (tab sideways) would hit the 186 mm-wide fork plate, so it is ruled out.

## 1. Engine (`~/viam/wt-isaac-sim-xarm6`, branch xarm6-package-shelf)

1. **`fork` tool spec** in `asset_catalog.py`. It is passive: there is no suction and nothing actuates.
   - Authored under link6 **before** the articulation is built, like the QC hook (`sim_manager._author_hook`).
   - The visual is the STL (`assets/authored/tool/fork_xarm850.stl`) converted to a USD mesh by `shelf/build_tool.py`, written to `generated/tool/fork_tool.usda`.
   - The colliders are **5 boxes**: the plate and 4 tines. Cubes with `boundingCube` approximation, not the mesh: thin convex hulls of a fork are wrong.
   - Its mass comes from Q1. Friction is set on a physics material (μ 0.6 for steel or aluminium on corrugated board, to be measured).
   - The bracket plate and D435 body come along as visuals (bracket mesh) plus one collider (camera box).
2. **`gripper` model `fork`.**
   - `open` and `grab` do nothing and return true.
   - `is_holding_something` is true when a package prop rests on the tines: a raycast up from each tine, the same mechanism as the vacuum's reach check.
   - `get_geometries` serves the 5 boxes plus the camera.
   - The vacuum code stays and the AS1200 stays in the catalogue; the cell config just stops using them.
3. **Infeed belt.** I prefer a kinematic belt body with `PhysxSurfaceVelocityAPI`, and will measure that it moves a 2 kg carton on 6.1. If it doesn't, the fallback is a world DoCommand `convey` that steps a prop's pose along the belt.
   - The DoCommand goes after `add_usd`, per the CLAUDE.md rule.
4. Engine unit tests: the fork spec geometry, the gripper model's `is_holding_something`, and the convey step.

## 2. Cell (`isaac-package-shelf`)

1. **`configs/cell.json`** gains:
   - `tool: {kind: "fork", ...}`;
   - `wrist_cam` for the bracket and D435;
   - `slats` per shelf: 25.4 square, 25.4 gap, running **front to back** the full deck depth less 10 mm, laid out across the usable span ±379 → **15 slats** per deck, with the pattern centred;
   - `tags`: AprilTag 36h11, ~20 mm black square on the 25.4 slat front end face (white margin 2.7). One tag per 6th slat from the left: slat 0, 6, 12 → 3 per deck;
   - `staging` and `infeed`.
   - **inspect** is removed. Its post, camera and keepout go.
2. **Tag IDs**: `id = shelf_index*100 + level*10 + k` (k = 0..2 along the deck), plus 90..99 for staging.
   - Each ID maps, in the cell file, to the tag's world pose. The cell file is the single source.
   - `packages/` gets a tag-texture generator. Rendering 36h11 needs the tag bitmaps: they are generated from the family's published codes, with no download, using OpenCV's `aruco.DICT_APRILTAG_36h11`, which is already a package-buddy dependency.
3. **`shelf/build_stage.py`**:
   - slats as steel mesh boxes with **box colliders**;
   - tag quads with textures on the slat front faces;
   - the staging table and the infeed belt visual.
4. **Staging and infeed:**
   - The table grows a **staging extension** on the arm's −y side, where the inspection post was: the same slats, running along y, top at table height + 25.4.
   - An **end stop** sits on the slat tops at the arm end. It stops the box, and the tines pass beneath it inside the gaps.
   - The **infeed belt** runs +y into the far end of the staging slats. The belt top is level with the slat tops, so a box slides off the belt onto the slats and up to the stop.
   - The tines enter from the arm side (−y direction).
   - The slat ends at the stop carry tags 90..92.
5. **`scripts/gen_machine_config.py`:**
   - the gripper becomes `model: fork`, with its frame at the **tine top, centred across the tines, 115 mm (mid-tine) out from the plate face**;
   - the wrist cam becomes the D435 at the bracket pose;
   - the inspect camera and post are removed;
   - planner obstacles: **each slat is its own box** (15 per deck, staging included). Then the tines can be planned into gaps honestly, rather than through a solid "slat bed" box;
   - the belt and staging table become obstacles.
6. `probes/camera_frame.py` re-measures the wrist-cam Viam frame from the new lens prim, as now.

## 3. Package-buddy (`feature/shelf-sweep`, later branch `feature/fork-infeed`)

1. **Turn off pick-and-turn.**
   - `sweep_config turn` defaults to false.
   - The `inspect` station config goes. `PickPackage` and `ReadHeld` stay unreachable rather than deleted, until Brandon says so.
2. **Tag localisation** (`sweep/tags.py`):
   - Detect 36h11 in the wrist image.
   - Solve each tag's pose with depth and corners (PnP on the 4 corners, using the tag size).
   - Compare it with the cell file's pose, and correct the shelf (or staging) frame by the mean offset, translation plus yaw.
   - This runs before every insertion. A tine-to-gap budget of ±6.7 mm is the reason.
   - Tested in sim by perturbing a shelf by 5 mm / 1° in `cell.json` and not telling package-buddy.
3. **Intake flow** (a new tree, `intake.py`; the old `intake.py` is mail intake, so the new one is `sweep/intake_tree.py`):
   1. **Wait** until a box reaches the stop (depth over the staging area, or the belt's DoCommand state in sim).
   2. **Scan**: the wrist cam over the staging area looks at the top, then the infeed-facing side. It reads the label (the existing `ReadLabel`, DataMatrix + OCR) and resolves the recipient.
   3. **Catalogue**: ledger `delivered` (tracking, recipient, dims from depth), then `notified` (Slack dry run).
   4. **Choose a spot**: from the occupancy map (the ledger's shelved packages plus the last sweep's measured free spans), pick a level and a y span that fits the box width + 2 × 20 mm. The tines must land in gaps, so the target's y is snapped so that the fork's centre sits on the gap grid. The box itself may sit off-centre on the tines by up to ±(the tine span / 2 − 30 mm).
   5. **Pick**:
      - localise the staging tags;
      - move to a pre-insert pose with the tines level, 40 mm below the slat tops, 30 mm short of the box;
      - insert straight along the gaps;
      - lift 25 mm (the box is now 9 mm clear of the slats);
      - check `is_holding_something`;
      - withdraw;
      - carry with the joint acceleration lowered (the carry profile).
   6. **Place**:
      - localise the shelf level's tags;
      - make a pre-insert approach above slat top + 15 mm;
      - insert straight to the chosen depth (box front 25 mm back from the deck edge);
      - lower until the tine tops are 10 mm under the slat tops (the box rests on the slats);
      - withdraw straight;
      - check with the camera that the box is there.
      - Ledger `shelved` with shelf, level and y.
4. **Sweep = tracking only.** For each package the ledger has shelved:
   - look at its recorded spot (depth occupancy + fingerprint, and the label where it can be seen);
   - **present** → seen;
   - found elsewhere (fingerprint or label) → `moved`;
   - not found → `unseen` → after 2 sweeps `gone` (picked up), and the spot opens. The registry's `end_sweep` already does this.
   - A box nobody shelved appears → `needs_attention` ("arrived without intake").
   - No picking during a sweep.
5. **Labels.** Restock today puts labels on carton fronts. On the infeed, labels are wherever the stocker puts them: top or a side face.
   - If a label is on a side face, the place step yaws the box so the label faces the shelf front. Shelf sweeps can then re-read it.
   - A top label can't be re-read on the shelf (410 mm level pitch). The sweep tracks those by spot + fingerprint + size.
6. **Envelopes and flat mail:** a fork can't lift a soft envelope from slats.
   - This round takes cartons and rigid mailers only.
   - An envelope at staging is catalogued and notified, then marked `needs_attention: "hand-shelve"`.
   - Brandon decides the long-term answer (Q3).
7. Unit tests:
   - spot selection and gap snapping;
   - tag-pose correction;
   - the intake tree with fakes;
   - the tracking-only sweep.

## 4. Gates, measured before moving on

| Gate | What passes |
|---|---|
| F1 | **R1 still**: fork, bracket and D435 on link6 at the measured offsets; the wrist image shows the tine tips. Geometry check: in the stage, the tine pitch is 51.4 and the camera lens sits 67.5 / 23.1 / 17.5 from the bore |
| F2 | **Reach map**: tines level and pointing +x at levels 2–5 of shelf-a, insert depth 0..230, across ±379. Record which (level, y) can be reached, as the vacuum work did for scanning. A box taller than the clearance under the next deck, less the lift, is refused |
| F3 | **R2 still**: slats, tags, staging and belt; the tags decode from the wrist cam at the scan pose (all 3 per level at the reachable levels) |
| F4 | Tine-in-gap: 20 insert/withdraw cycles per reachable level with no slat contact (contact report on the slat colliders), with the shelf perturbed by ±5 mm / 1° and corrected by tags |
| F5 | Fork pick at staging: 10/10 lift-carry-hold for 0.3–3 kg cartons; slip < 5 mm over the carry profile |
| F6 | **R3 video**: a box arrives on the belt, stops, is scanned and catalogued (ledger + app), picked |
| F7 | **R4 video**: carried and placed in a chosen open spot; tracked by the next sweep; one box taken away by hand becomes `gone` after 2 sweeps and its spot is reused by the next intake |
| F8 | Fable review of the running sim; fixes; package-buddy tests green |

Fable adversarial reviews run at: this plan, after F1 and F3 (the geometry), after F5 (the first physical picks), and after F7.

## 5. Compute and constraints

- Isaac runs on GCP **pkgshelf-cell3** (L4, asia-southeast1-b, stopped now), because the local 12 GB GPU OOMs.
- Snapshot it again once F3 passes.
- The usual rules apply:
  - the guard, one Isaac at a time;
  - no /tmp;
  - no secrets committed;
  - Slack dry run;
  - no pushing branches without approval;
  - VMs named pkgshelf-*.

## 6. Open questions for Brandon (defaults in bold, used until answered)

- **Q1** Fork material: **aluminium, 1.17 kg** (payload left ≈ 3.7 kg after the bracket, camera and fork), or PLA?
- **Q2** Fork roll: **tines below the flange axis and the camera above**, as in §0?
- **Q3** Envelopes: **catalogue and flag for hand-shelving**, or a rigid tray they ride in?
- **Q4** The infeed in the real cell: a belt, or a roller table pushed by hand? The sim uses **a belt**.
- **Q5** Label position on arriving boxes: **random top or side**, as the stocker does?

## 7. Revisions after the advisor pass (supersede the sections above where they differ)

1. **Vertical budget.** With slats on the deck, the gap is 25.4 deep and the tine is 16 thick, so there are 9.4 mm of vertical travel in all.
   - **Insert:** tine bottom at deck + 5, so tine top = slat top − 4.4.
   - **Lift:** 12.4, so tine top = slat top + 8 and the box is 8 clear.
   - **Place:** insert with tine top at slat top + 10, lower 15, withdraw at tine bottom = deck + 5.
   - The margin is about ±4 mm vertical. F4 measures the vertical error after tag correction as well as the lateral error.
2. **Staging sits on a riser.** The tine bottom is the fork plate's bottom, 40 mm below the flange axis. The bracket ring (r 37.5) and the wrist housing would hit a table-level slat bed, so the staging slats sit on a ~120 mm riser on the table's −y side. Before authoring, measure link5/link6 clearance in the reach check.
3. **The camera is blind while carrying.** The box sits in front of the lens. Tag localisation of the destination level, and the check that the spot is empty, both run **before** the pick. After withdrawing, the camera confirms the placement.
4. **Tag correction against the planner.** The slat obstacles for insert and withdraw are sent as **WorldState in the tag-corrected frame**, not as static config boxes. The static config keeps one slat-bed box per deck for coarse planning, and the insert/withdraw segments drop it. The perturbation test builds the stage from a perturbed cell and the machine config from the nominal one.
5. **Gap grid.** The tines sit at ±25.7 and ±77.1 from the fork centre. With 15 slats centred on the deck, the gaps are at ±25.4 and ±76.2 around a slat centre, so **the fork centre snaps to a slat centre**, not a gap.
6. **Carry** is a joint-space move: a J1 swing at a fixed wrist attitude, so the tines stay level. It is not a free-space plan.
7. **Reach first.** Before authoring staging or slats, run a cheap IK check of level-tine poses at levels 2–5 and at staging. Expect levels 3–4 only.
8. **Order.**
   - R1 first: fork, bracket and D435 only.
   - Then the IK reach check, then slats, tags and staging (R2).
   - R3 can place the box on the infeed by `place_props`; the belt physics (`PhysxSurfaceVelocityAPI`) is deferred until after R4.
9. `gen_machine_config.py:344` hard-codes the wrist `hfov_deg: 90`; the D435 colour stream is 69.4°.
10. Branches, so the vacuum demo stays reproducible:
    - this repo: `fork-infeed` (from `package-buddy-sweep`);
    - engine: `xarm6-fork` (from `xarm6-package-shelf`);
    - package-buddy: `feature/fork-infeed` (from `feature/shelf-sweep`).
11. **Q6, the bracket stack-up** (new, blocks the camera roll):
    - The fork bolts on PCD 50 at 0/90/180/270° about its plate axes.
    - The bracket has M6 clearance holes on PCD 63 at 0° and 180° (in line with the tab), and a Ø6.1 locating-pin hole on PCD 50 at 90°. Its other PCD 50 holes sit at −67° and −113°, next to a connector cutout.
    - The fork's PCD 50 holes would land on solid bracket at 0° and 180°, so how the two stack on the flange isn't settled.
    - R1 renders the default (tab opposite the tines, camera above) and asks.

## 8. After the Fable review (docs/reviews/fable-fork-plan.md), 2026-11-19

These take precedence over §2–§4 and §7 where they differ.

1. **Staging.**
   - The deck sits on a riser at least 100 mm high, or overhangs the table edge (§7.2).
   - The **stop is a comb**: teeth on the slat tops only, lower than the lift height. The lift clears it before the withdraw.
   - The box is delivered **fully onto the slats**, by a short gravity incline or the `convey` step, not left half on a belt.
2. **Capacity is levels 3 and 4** (offline IK; levels 1, 2 and 5 have no fork pose that clears the table).
   - F2 becomes an **offline** reach gate with the planner and obstacles, run before R2 geometry is fixed.
   - Sweep standoff, table height and a carried box. The level-3 centre line needs a ~520 mm standoff.
   - `sweep.levels` becomes [3, 4].
3. **The camera is blind with a box aboard, and the box can hit it.**
   - The D435 body's bottom is 79 mm above the tine top, and its glass sits about 6 mm proud of the fork plate.
   - Add a **heel bumper** at least 15 mm proud of the plate face, so boxes stop short of the camera.
   - All tag localisation and spot inspection happens with the empty fork, before the pick.
4. **Heights.** One dimensioned side-view table of every height (§7.1).
   - Insert, lift and lower are joint-interpolated waypoints, checked by FK to ≤ 2 mm.
   - Tool pitch matters as much as offset: 1° over 230 mm is 4 mm.
   - The existing straight move (8 mm / 4°, `viam_io.py:303`) is too loose for tines in gaps.
5. **Scan the top and the arm-facing face only.**
   - The arm-facing face at staging always becomes the shelf-front face, so the box cannot be yawed.
   - A far-side label needs a fixed camera at staging; the D455 post can be re-used there.
6. **Spot width** = max(box, 186 mm plate) + margins. Boxes deeper than 230 mm overhang the tine tips (12 of the 28 pool cartons); place them only where the deck is deep enough.
7. **Ledger order** is arrived → shelved (with location) → notified. `shelved` must not regress the status to `delivered` (`ledger.py:38`).
8. **Measured at R1 (VM, 2026-11-19):**
   - roll 0 puts the tines 32 mm below the flange axis and the camera 67.5 above;
   - the tine pitch in the stage is 51.4;
   - the wrist image is upright, and the tine tips are just out of view, as predicted.
9. **R3 and R4 are filmed at nominal poses**: the sim has no pose error. Tag correction (F4) is a later gate. F7 is split: R4 is placement; tracking and spot reuse come after.

## 9. Status after R1–R4 (2026-11-19, evening)

- **Speed.** The pauses were the simulator, not the planner: plans take about 1.5 s. Twenty cameras at 1080p rendered on every physics step held the L4 sim to about 3–5 steps/s, and an arm path advances one tick per step.
  - Configuring only the cameras the cell uses (`extras.photo_cams_active`) cut one infeed from about 15 minutes to 4.5.
  - Rendering every 4th step (engine `render_every`) let a carried carton slide on the tines, twice in a row; it stays at 1.
- **Straight moves** are one plan per line, halved only on refusal. All seven lines in a pick and place planned whole.
- **The loaded carry** replays a stored joint path (engine `record`) when it starts from the same place with the same box size.
- **Tags** (`package-buddy sweep/tags.py`): the staging and shelf tags locate their slats to within 0.7 mm of `cell.json`, with a spread of 0.3 mm or less. `tag_mode` stays `check` in the sim, where the shelf is exact; set it to `apply` on real hardware.
- **After placing**, the infeed looks from the sweep's own viewpoint and stores what the sweep sees, so a later sweep knows the package without reading it again.
- **Flat mail** (under 25 mm) is read and catalogued, then escalated as `hand_shelve`. The infeed can also wait for an arrival (`wait_s`).

## 10. Reliability (2026-11-20)

Runs are scored by how far the carton moves on the tines (`--trace`, `.scratch/fork-tools/score.py`), not by "shelved": a carton that slid 70 mm still counted as shelved, off-centre.

- **The staging carton was invisible to the camera planner.** The swing to the shelf-tag look knocked it 65 mm along the slats. The pick, planned from the earlier measure, left it short on the tines and it fell off in the carry (1 of 6 runs). It is now an obstacle for the camera's moves from Measure to the pick (package-buddy f392689).
- **Cartons slid only when watched.** With the page recorders streaming cameras, cartons walked 24–34 mm along the tines in the withdraw and up to 100 mm sideways in the carry, against 2–8 and 0–21 mm unwatched. Roll and pitch stayed under 4°, so tilt was not the cause.
  - The cause was the engine's `_replay`: it advanced the path by wall-clock ticks and queued each target to the sim thread. When the sim loop slowed, a varying number of physics steps fell between targets, and the arm moved stop-go in sim time.
  - The engine now walks paths from a physics callback, one target per physics step in sim time (engine 17fc3c0). Recorded drift is now 0–3 mm.
  - The same cause explains §9's `render_every` slide. With the fix, rendering every 3rd step is safe and one infeed takes 176–202 s.
- **Results:** 4 of 4 recorded runs with the fix at `render_every 1`, and 2 of 2 at `render_every 3`; drift 8 mm or less in every one. R3/R4 v4 are cut from the first `render_every 3` run.
