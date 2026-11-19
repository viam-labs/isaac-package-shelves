# Fable review: fork-infeed-plan draft 1 (2026-11-19)

Verdict: not ready to build. Findings 1–3 change the cell layout, so settle them before authoring R2 geometry.

Reach numbers come from a numeric IK on `assets/authored/xarm6_kinematics.json` (scripts in `.scratch/fable-review/`). It reproduces the zero pose and the home pose noted in `gen_machine_config.py`. It models **no collisions**, so it is optimistic.

## 1. The staging area cannot work as drawn (§2.4, §3.3.5)

- **The belt cannot deliver the box to the stop.** A belt drives a box only while enough of it rests on the belt. On level slats the box stalls about half-off.
- **The stop blocks the lift.** It sits on the slat tops, across the gaps the tines are in. Lifting 25 mm raises the tines into it.
- **The withdraw drags the box into the stop.** The stop stands between the box and the fork plate; the box clears the slats by only 9–16 mm.
- **The wrist is in the table.** With the staging top at table + 25.4, the flange axis is 40 mm above the table top. The plate bottom scrapes the table, and the `wrist_link` planner box (150 × 100 × 125) is 10 mm into the table obstacle.

Fix: raise the staging deck at least 100 mm, or hang it off the table edge. Make the stop a comb (teeth on slat tops only) lower than the lift, and lift above it. Deliver the box fully onto the slats with a gravity incline or the `convey` DoCommand; decide before R3.

## 2. Only levels 3 and 4 are fork-reachable (§4 F2 says 2–5)

- **Level 5** (flange z ≈ 1784): no IK solution at any y or depth. **Level 1**: none.
- **Level 2**: every solution puts the arm inside the table box (x ≤ 350, z ≤ 750; flange z ≈ 555).
- **Level 3 centre**: a straight line from full insertion is joint-continuous only until the tips are 10 mm short of the shelf front (|y| ≤ 50). The pre-insert pose is not on that branch (0 of 12).
- Capacity is two decks. `sweep.levels` is still `[3, 4, 5]` (`gen_machine_config.py:416`).

Fix: make F2 an **offline** gate, before F1, sweeping standoff and table height with the planner, obstacles and a carried box. Kinematically, a 520 mm standoff restores the level-3 centre line.

## 3. The camera is blind and exposed when loaded (§0, §3.3.6)

- The D435 body bottom is 79 mm above the tine top, and its glass sits about 6 mm proud of the plate face (23.1 + 4.2 against 3 + 18). 27 of 28 pool cartons are taller than 79 mm: a box at the heel hits the camera and fills its view.
- So "localise the shelf tags" before a place, and "check with the camera that the box is there", cannot run with a box aboard.

Fix: localise tags and inspect the target spot with the **empty** fork before the pick. Add a heel bumper at least 15 mm proud. Verify the place after withdrawing.

## 4. Vertical budget and move tolerances (§0, §3.3.5–6)

- "Tines 40 mm below the slat tops" is 14.6 mm inside the deck. "10 mm under the slat tops" puts the tine bottom 0.6 mm into it. "Lift 25, 9 mm clear" contradicts §0 (15.6).
- The real vertical play is ±4.7 mm (16 in 25.4). Tags do not correct tool pitch: 1° over 230 mm is 4 mm.
- The existing straight move allows 8 mm and 4°, then falls back to orientation only (`package-buddy/src/package_buddy/sweep/viam_io.py:303-304`). 4° is 16 mm at the tips, against 6.7 lateral.

Fix: one dimensioned side-view table of every height. Insert with joint-interpolated waypoints verified by FK to ≤ 2 mm. F4 measures tip height error.

## 5. Label scan and "yaw the box" (§3.3.2, §3.5)

- The infeed-facing side scan needs the flange at y ≈ −800 to −1000 looking back: no IK solution.
- A fork has one entry direction. The arm-facing face at staging always becomes the shelf-front face; the box cannot be yawed.

Fix: scan the top and the arm-facing face. Keep the D455 post as a fixed staging camera for the far side.

## 6. Loaded carry and spot allocation (§3.3.4–5, §2.5)

- No orientation constraint keeps the tines level, and no box geometry is attached for the planner.
- Spot width uses box + 40. The fork is 166 wide and the plate 186; 6 cartons are narrower than 206, so the outer tines sweep the neighbours during the carry-in 15 mm above the slats.
- 12 of 28 cartons are deeper than the 230 mm tines.

Fix: spot width = max(box, 186) + margins. Carry tilted back 3–5° with an orientation constraint.

## 7. Ledger (§3.3.3)

- It notifies before the box is shelved; a failed place leaves a notified package with no location.
- `shelved` maps to status `delivered` (`package-buddy/src/package_buddy/ledger.py:38`), so the status regresses after `notified`.

Fix: arrived → shelved → notified, with the location in the message.

## 8. To measure, not assumed

- D435 colour lens: I believe it is **outboard** of the left imager (32.5 mm from centre), not toward the centre. Check the datasheet extrinsic sign.
- F1 "tine tips in view": tips sit 21.7° below the axis; the half vertical FOV is 21.25°.
- Seeing all three tags (610 mm span) needs the lens at least 440 mm back.

## 9. Sequencing

- R1 and R2 need no tag code: render both on the first VM boot, after the offline F2.
- R3 and R4 sit behind F4 (tag correction, 20 cycles per level). The sim has no pose error, so film them at nominal poses first.
- F7 ties R4 to two later sweeps and spot reuse. Split it.
