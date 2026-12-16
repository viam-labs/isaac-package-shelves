# Review: hallway monitor results (plan draft 2, section 9)

Reviewed 2026-11-20: `docs/hallway-monitor-plan.md` section 9 against the code on `hallway` (bd72c73), `xarm6-hallway` (41a41a4) and `feature/hallway-monitor` (4a05024), the recordings under `.scratch/hall/rec/` and `.scratch/hall/replay-all.json`.

How each claim was checked is marked: **(run)** = I ran it, **(read)** = from reading code or data only. Nothing on the VM or the Viam machine was contacted, so the live P5 numbers and the P1a/P1b/P2/P3 live gates are **not verified**; only what is on disk is.

What I ran:

- the three unit suites: 5, 9 and 4 tests pass;
- `probes/watch_replay.py` on all 11 recordings with the original noise seeds;
- the six clean recordings again with a different noise seed (offset 40);
- all 11 again with the move-order rule switched off (patched in memory);
- six synthetic `Watcher` cases (in memory, no files).

## Verdict: accept with changes

- **Accept:** the hallway, infeed/slats removal, people actions, noise function, calibration, and add/remove detection. The add/remove number reproduces and holds on two recordings the tuning never saw.
- **Not accepted as done:** moves, identity (linking and transfer), and the false-event rate. Section 9 already says these fail; they are further from the gate than the table reads (findings 1, 2, 4).
- **Fix before anyone relies on it:** four state-machine bugs that the test timelines happen not to trigger (findings 5 to 8), and the registry writes that contradict plan section 5.7 (finding 3).
- **Section 9 needs corrections** (finding 1). One changes a verdict: P5 "add/remove pass" is not established (34 actions against the gate's 40; the 136-action live run failed at 93.8 %). The rest are numbers described as something they are not.

## Numbers I reproduced

| set | add/remove | one-unit moves | wrong transfers | false events |
|---|---|---|---|---|
| section 9, "10 seeds, 306 actions" | 296/300 | 18/28 | 1 | 6 |
| my re-run, the 9 recordings in `replay-all.json` (seed-1..6, live-11..13) | 296/300 | 18/28 | 1 | 6 |
| held out: live-14 and live-15 (not in `replay-all.json`) | 63/64 | 5/8 | 0 | 2 |
| six clean recordings, original noise seeds | 191/192 | 6/8 | 1 | 1 |
| six clean recordings, different noise seed | 192/194 | 8/8 | 1 | 2 |

- The re-run matches section 9 exactly, recording by recording. **(run)**
- The held-out pair gives 98.4 % add/remove (n = 64), consistent with the tuned set. Its false rate is 2.9 per 100 actions against 2.0 on the tuned set. **(run)**
- Move recall on the clean recordings goes from 6/8 to 8/8 on the noise draw alone: 8 moves is too few to carry a percentage. **(run)**
- Blind decks and hidden spots were the same in every run but one: shelf-a levels 1 and 2, and shelf-a level 3's middle. **(run)**

## Findings

### 1. Section 9 misstates what was measured (correct the text)

| section 9 says | what the data shows |
|---|---|
| "10 seeds (6 clean + 4 recorded with the engine's noise; 306 actions)" | 9 recordings: 6 clean + 3 live. 306 = 9 x 34. `replay-all.json` is stamped 19:15; live-14 finished at 19:19 and live-15 at 19:36. **(run)** |
| "83 of 306 actions" not scored | 83 of 383 add/remove changes (22 %). 65 are shelf-a levels 1 to 3; 18 are before-armed or put-then-taken. **(run)** |
| "one-unit move recall 64 % (18/28)" | 18 of 28 scored. The 9 recordings hold 77 moves: 38 within one unit, 39 across units. The gate asked for at least 40 moves at 85 %. Of all moves a person made, 23 % were reported as moves. **(run)** |
| P5 "add/remove pass" | Rests on seed 15 alone: 34 actions, under the gate's 40. The 136-action live run was 93.8 %, a fail. Not verified (live ledger). |
| order rule "costs recall (88 % -> 64 %)" | With the rule off, the same 9 recordings give 20/28 (71 %) and 3 wrong transfers; with it on, 18/28 and 1. Held out: 7/8 off, 5/8 on, 0 wrong either way. The 88 % is not reproduced by switching that rule off alone (commit f9c0d25 bundled four changes). **(run)** |
| transient: "while the person still stands in front of it" | The person stands about 5 s (`people.py` `person_s` 2.0, `settle_s` 2.5). The 25 s is the confirmation delay: two captures in a row at a 6 to 9 s cadence. The comment at `watch_replay.py:41` says 11 s; the recordings measure 5.7 to 8.7 s median. **(run)** |
| calibration "worst 9.9 mm" pass | True, by 0.1 mm, on 7 pose draws. All live recordings share one draw (the seed and camera name fix it at every boot). See finding 10. **(run)** |

**Change:** rewrite the P4 and P5 rows with these counts, and add the held-out row.

### 2. Moves and identity do not work yet, and the remaining wrong transfer is not fixable by the order rule

- **The wrong transfer (seed-4) is a plain take followed by an unrelated arrival.** carton_11 (350 wide, 175 tall) is taken from shelf-c level 5 at 369 s; carton_12 arrives on shelf-c level 1 from shelf-a at 384 s. The removal came first, so the order rule (`core.py:573`) passes it. It survives a different noise seed. **(run)**
- **The match is loose.** Width within 70 mm, height within 40 mm, chromaticity within 0.06 (`core.py:389`). The pool has 28 cartons between 125 and 437 mm wide, and brown cartons share a chromaticity.
- **Exposure in the test set:** 77 pairs of a removal and an unrelated add in the same unit within 40 s, across the 9 recordings. Wrong transfers: 3 with the order rule off, 1 with it on. **(run)**
- **The order rule measures the wrong moment.** `onset` is when a bin first reads differently while visible (`core.py:433`), not when the change happened. It is quantised to the capture cadence (6 to 9 s) against a 2 s tolerance, and a person in front delays it. It rejected 2 true moves on the tuned set and 2 of 8 on the held-out pair. Swap events get the confirmation time as their onset, later still (`core.py:493-496`). **(run / read)**
- **The rule was written from the two failures it removes** (comment at `core.py:575-576`) and is scored on the same recordings. That is train/test leakage for the "wrong" and "moves" columns specifically.
- **Cross-unit moves are never moves** (`core.py:567`). This is stated in section 9, but it means "when they move" from the request is met for under a quarter of moves.

**Change:**
- Replace the order test with intervals: each half has a last time it was seen unchanged and a first time it was seen changed. Reject only when the add's interval ends before the removal's begins.
- Do not carry a registry identity across a monitor move until wrong transfers are 0 on a set the tuning has not seen. Emit the move as a hint and let the sweep confirm.
- Decide with Brandon whether "removed here, added there" is an acceptable answer for cross-unit moves. If not, it needs a different sensor cue (the label, or tracking the carried box), not a looser match.

### 3. The monitor writes identified status directly; plan 5.7 said it would request a sweep

- **Evidence.** `loop.py:161-162` calls `reg.monitor_removed`, which sets `picked_up` or `missing` at once (`registry.py:409-423`). There is no sweep request anywhere in `loop.py`. **(read)**
- **Consequence 1.** A notified package carried to another unit (half of all moves in the test timelines) is recorded as "picked up (seen leaving)" while it sits on the next unit as an unidentified package.
- **Consequence 2.** A false removal on shelf-a levels 3 to 5 followed by a sweep that sees the box emits `returned` (`registry.py:227-232`): the gone/returned flapping the plan review warned of.
- **`monitor_moved` does not do what its docstring says.** It updates y only (`registry.py:434`). The sweep's matchers use the 3D distance and the same level (`registry.py:143, 263, 338`). After a move to another level, z is off by a deck (about 410 mm), so the next sweep cannot find the entry there and will call it gone. **(read)**
- **`ledger.KEEPS_STATUS` applies to every source** (`ledger.py:52, 105`). The sweep's own `moved` (`registry.py:236`) used to set `notified`; it now keeps whatever status the key had. Probably harmless, but it is a behaviour change to the sweep made in passing. **(read)**
- **None of this ran.** Section 9 says the sweep and the people timeline were never run together, so `_link`, `monitor_removed`, `monitor_moved` and the freeze have no live evidence, and no unit test (`tests/test_hall_watch.py` covers the core and the ledger statuses only). The plan called the link "a new tested function".

- **Linking and keys (`loop.py`, read):**
  - `_link` has no height test, though the plan said "z within the height" (`:204-206`). The level stands in for it.
  - A link is never undone (`:202-203`), even when the registry entry is later closed or re-keyed.
  - A removal whose registry key is no longer in the registry falls through to a fresh `cam:` key (`:161-165`): a `removed` row for a key that never `appeared`.

**Change:** on shelf-a levels 3 to 5, request a sweep of the level instead of writing status; elsewhere keep `checking` until a second signal. Update all of `position_mm` and the level in `monitor_moved`, or drop it. Add tests for `_publish` and `_link` with a fake registry.

### 4. The false-event rate is understated by its unit, and the test set is the easy case

Verdict on each scoring exclusion:

| exclusion | defensible? |
|---|---|
| blind decks (shelf-a levels 1, 2) | Yes: physically hidden, and the plan said so. Fix the list from geometry, not from the watcher's own counts. |
| hidden spot (shelf-a level 3 middle, +-60 mm) | Partly: real, but new since the plan, and it is 40 to 60 % of that deck (finding 12). |
| put-then-taken within 25 s | Yes as a limit of a 6 to 9 s cadence with two-capture confirmation. The stated reason is wrong (finding 1). |
| before armed (third round; 30 s live) | Yes. |
| windows (30 s, 60 s for moves; 150 mm) | As the plan set them. Live scoring measures to confirmation, not publication (below). |
| move denominator (one unit, both ends visible) | No as a gate number: it drops 49 of 77 moves (finding 1). |

- **Per hour, not per action.** The 9 recordings are 85 minutes: 6 false events is about 4 an hour with people acting every 16 s. There is no idle run, so the rate with nobody there is unknown. A shelf monitor runs all day; per hour is the number that matters.
- **Replay and ledger differ.** 5 of the 8 false events (all 11 recordings) are `removed` with no track. `loop.py:163-167` never publishes those. Equally, up to 6 removals the replay credits (the 9 recordings) have no track and would not reach the ledger. The replay scores the core; the user sees the ledger. **(run)**
- **Scoring leniencies** (`watch_replay.py`), each small:
  - a `moved` with one end matching truth and the other matching nothing is neither false nor wrong (`:101-102`);
  - detections near unscored truth are absorbed without one-to-one matching (`:118-119`);
  - blind decks and hidden spots come from the watcher's own `seen` counts (`:200-210`), so the denominator moves with the monitor. With the other noise seed, shelf-a level 2 stopped being blind in seed-5 and one more add was scored (and missed). **(run)**
  - live scoring uses `seen_s`, the confirmation time (`watch_live_score.py:40`). An add is published up to 20 s later, after the move window (`core.py:544, 591-596`).
- **What the timelines never contain** (`people.py`, `run.sh`, `live.sh`) **(run / read)**:
  - a stocked shelf at the start: every recording begins empty, so every package has a track;
  - density: at most 12 to 21 cartons on 19 decks; about 1 add in 10 has a neighbour within 330 mm;
  - the arm moving: no sweep ran, so the freeze and arm occlusion are untested;
  - a person staying longer than one capture: 5 s against a 6 to 9 s cadence;
  - flat mail and stacks (out of scope by plan).

**Change:** freeze the code, then record a fresh set never used for tuning: start from a restock, run sweeps during it, person dwell 5 to 60 s, plus a 30 minute idle run. Report false events per hour from the ledger. Score a one-ended `moved` as false.

### 5. Two packages put side by side within 20 s become one (bug)

- **Evidence.** `core.py:527-535` extends any held add within 40 mm. People leave 25 mm (`people.py` `GAP_MM`), the restock 15 mm.
- **Reproduced (run).** Two boxes one bin apart, 14 s apart: one `added` 100..440 mm. Taking the first removes the whole track. Taking the second is a `removed` with no track, which the ledger drops.
- **Why the gate missed it.** Sparse shelves (finding 4).
- **Change.** Extend only when the new bins were occluded or unknown while the first part was confirmed. Otherwise it is a second package.

### 6. A sweep silences shelf-a levels 3 to 5 afterwards (bug)

- **Evidence.** While frozen, `n_obs` grows (`core.py:413`) and `seen` does not (`:419-422`). `_watchable` needs `seen >= 0.4 * n_obs` (`:468`). `sweep_at` freezes all three levels for the whole sweep (`service.py:513-517`).
- **Reproduced (run).** 10 captures, then 30 frozen, then a box added and seen 6 times: no event (`seen` 16 of 46).
- **When it bites.** Only when the frozen captures exceed about 1.5 times the captures seen before: a sweep soon after a start or restart (finding 7 resets the counters), or sweeping more than about 60 % of the time. After an hour of watching, one sweep does nothing.
- The fraction is cumulative and never forgets. Recovery takes about 0.67 x frozen - seen captures; the event then arrives late rather than never.
- **Change.** Do not count frozen captures in `n_obs`, and use a sliding window (the last 50 captures).

### 7. Restart loses held events and re-opens hidden bins (bug)

- **Evidence.** `dump` saves tracks, states and heights only (`core.py:622-627`). Held adds and removals, `seen`, `n_obs` and `onset` are dropped. `_save` runs every step (`loop.py:123`).
- **Reproduced (run).** A restart while an add is held: the track exists, `appeared` is never published.
- After a restart `_watchable` is true for every bin for 6 captures (`core.py:466-467`), so the hidden bins behind the arm and table can fire.
- **Change.** Persist the held halves and the seen counters; flush held halves on shutdown.

### 8. Swap detection confirms across different packages; a half-hidden box is announced twice (bugs)

- **`swap_run` is one counter per deck** (`core.py:382, 486`). A one-capture height blip on one box, then on another box of the same deck, confirms a swap. **Reproduced (run).** Keep the counter per stretch.
- **A box half behind a person for longer than the window gives two `added`** of 80 mm each. **Reproduced (run).** The extension in finding 5 only covers 20 s. Join a new run to an adjacent track when the new bins had no verdict before.
- **First sight is not "seen alike"** (`core.py:425-429`): the count is of valid captures, not of agreeing ones. **Reproduced (run)**; low impact.

### 9. Removals of packages that predate the watch are invisible in the app

- **Evidence.** A removal with no track and no key gets no ledger row (`loop.py:166-167`, commit 59c58a6). A move of such a package shows as an add only (`core.py:569-570`). **(read)**
- A first start on a stocked mailroom, or any lost track (findings 5, 7), means "taken" events go missing. The request was "when they get removed".
- **Change.** On first start, create tracks for the adopted occupied runs (unannounced), so later removals have something to close.

### 10. Calibration: passes, but the along-hallway axis is weak and the gate margin is 0.1 mm

- hall-cam-d, the end camera: 24.2 -> 9.9 mm, 12.1 -> 9.4, 8.3 -> 8.3, 6.0 -> 6.7 (worse). **(run)**
- The same live pose gives 4.2 to 8.3 mm depending on which first frame it fitted. The fit runs once, on whatever is in view (`loop.py:112-113`), including a person or the arm.
- The pose error has no roll (`noise.py`, `pose_error`: yaw and pitch only). The fit has three rotation axes, but roll is never tested. A real bracket has roll.
- A rejected fit falls back to the configured pose without stopping (`loop.py:92-93`): the monitor then runs with the whole pose error (17 to 24 mm and up to 1 deg in these draws).
- **Change.** Fit on the median of several frames; add roll to the error model; refuse to arm (status error) when the fit is rejected. 8 mm along the deck is under half a bin, so this does not threaten add/remove; it matters for the +-30 mm link.

### 11. Noise model: sound in form, with gaps that favour the monitor

- **Correct (read):** disparity-domain noise with sigma_z = z^2 s / (f B); the shadow on the far side of a near edge with width f B (1/z_near - 1/z_far), on the left for a left-reference sensor; range limits; noise applied in both encode paths.
- **Magnitude is conservative.** f is 405 px (768 px across 87 deg) with 0.08 px, which gives 11 mm at 2.33 m. The plan table said 7 mm (674 px). Fine; say so in section 6.
- **Edges only along the baseline axis** (`noise.py`, `np.diff(a, axis=1)`). In portrait that is image-vertical. A box's left and right edges get no flying pixels at all, and those edges set the width used for move matching. Real sensors also fatten near edges by about half the matching window; not modelled.
- **Shadow direction in portrait is a mounting choice** (`shadow_sign` -1: above near edges). The other mounting puts the shadow under each deck lip, into the bay. About 2 px here; untested.
- **No noise that persists between frames.** Every frame is an independent draw, so two captures agreeing (M = 2) removes it. Real depth has fixed-pattern error and a scale bias that calibration to planes only partly absorbs.
- **The sigma test is close to circular.** The field is rescaled to the target sigma per frame (`noise.py`, `field_ *= ...`), then tested against the same formula. It checks the code runs, not the physics. The live check (0.89 to 0.93 of model) is the better evidence; not verified here.
- **Change.** Flying pixels and one pixel of edge fattening on both axes; a fixed per-camera low-frequency disparity bias; run the replay with `shadow_sign` +1.

### 12. Coverage: 17 % of what people did is where no camera looks

- shelf-a levels 1 and 2 (the table) and the middle of level 3 (the arm at home): 65 of 383 changes. **(run)**
- Stated in section 9, and the plan accepted levels 1 and 2. Level 3's middle is new: the hidden spot plus the scoring margin is roughly y -200 to 240 of a 724 mm usable deck.
- The sweep covers levels 3 to 5, so level 3 has a second look; levels 1 and 2 have none.
- **Change.** Either park the arm clear of level 3 between sweeps, or let hall-cam-b and hall-cam-d contribute shelf-a's end bays (each sees well into it). Say in the app that shelf-a levels 1 and 2 are not watched.

### 13. Smaller items

- **P1a and P3 gates are one sweep of 4 or 5 labels each.** "4 of 4" then "4 of 5" cannot separate the noise from run-to-run variation. Repeat each three times. Not verified.
- **0.52x real time** with noise, monitor and recording is at the 0.5 floor, at 480 x 768 and `render_every` 6. Reported honestly; there is no headroom for the sweep on top.
- **`configs/machine-vm.json` has an uncommitted change** (wrist `min_range_mm` 0 -> 520). The committed file disagrees with `cell.json`.
- **`Sigma` defaults to 405 px** (`core.py:238`), right only for this camera size. The config sets it; the default should not exist.
- **`score()`'s docstring sits after code** (`watch_replay.py:60-63`), and the `blind` argument is overloaded as a set or a tuple.
- **App:** unidentified packages show only shelf, level and bay; the width and height appear in the activity line only. Fine for v1.

## The request against what was delivered

| asked for | delivered |
|---|---|
| four units as a hallway, shelves on one side | Yes (not verified live; config and the app frame agree). |
| four RealSense cameras watching the shelves | Yes: D455-like, 480 x 768, reduced from 720 x 1280 for render cost. |
| where boxes are | Unit, level and position along the deck, as unidentified packages. No identity: linking never ran. |
| added / removed | Yes where a camera can see: 98 % on tuned and held-out sets. Not for stock present at start (finding 9), not shelf-a levels 1 to 3 middle. |
| moved | Within one unit only, 64 %; 23 % of all moves. |
| boxes placed by people | Yes: put, take, move, a person prop. Cartons only, sparse shelves, 5 s dwell. |
| infeed removed | Yes (`cell.json` has no staging, infeed or slats; kept in `cell-fork-infeed.json`). |
| noise on perception sensors | Depth and colour on all five cameras; gaps in finding 11. |
| noise "elsewhere" | Only the fixed cameras' pose error and people's placement error. Arm joints, wrist mount, lighting were cut by the plan. |
| the arm stays at one unit | Yes; its sweep was gated once without and once with noise, never alongside the monitor. |

## What to do next, ranked

1. **Correct section 9** (finding 1) and add the held-out row. An hour.
2. **Fix the four state-machine bugs** (findings 5 to 8) with a unit test each; the synthetic cases above are the tests.
3. **Stop the monitor writing identified status** (finding 3): sweep request on shelf-a, `checking` elsewhere; fix or drop `monitor_moved`; test `_publish` and `_link`.
4. **Freeze the code, then record a fresh evaluation set** (finding 4): restocked start, sweeps running, longer person dwell, idle 30 minutes. Score from the ledger, per hour. This is the first run that exercises linking and the freeze.
5. **Rework move pairing** (finding 2): interval ordering, identity as a hint. Re-score on the fresh set only.
6. **Ask Brandon** whether cross-unit moves as "taken here, added there" is acceptable, and whether shelf-a levels 1 and 2 may stay unwatched.
7. **Noise realism** (finding 11) and calibration robustness (finding 10).
8. Tracks for stock present at first start (finding 9).
