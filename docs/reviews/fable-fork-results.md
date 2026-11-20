# Fable review 3: the fork infeed result

Paths are under `package-buddy/src/package_buddy/sweep/` unless stated. Frames: R3/R4 every 15 s.

## Verdict

The recorded run is real for one case and unproven beyond it. Since the slow-carry deploy (deploy5, 17:44) the count is 2/2 (fork-2, fork-3). Before it, the same build went 1/2 (rehearsal2 ok, fork-1 tumbled). Every run used one carton (190 x 190 x 95, 0.5 kg), one teleported square pose, one spot (L3, y -254), on a shelf that sits exactly where the config says. Plan gates F4 (20 cycles, perturbed shelf, contact report) and F5 (10/10, 0.3-3 kg) are unmet.

Frames: nothing visibly wrong. The box rides level, ends flat on L3 with the label toward the shelf front, and no interpenetration is visible. Tine-to-slat contact cannot be resolved at this resolution and no contact report was read, so it is unverified.

## High

1. **A dropped box is reported as shelved.** `fork.py:270-284` never checks `_holding()` after the carry or before lowering. The only check is after withdrawal, when the rays see nothing wherever the box went. `_holding` also returns False on any exception (`:295-299`). fork-1 failed only because the arm did not settle. Fix: require `_holding()` after `carry` and after `insert`; after withdrawing, look at the spot and confirm with depth (plan section 9.3).

2. **The next sweep cannot recognise an infeed entry without re-reading it, and declares it picked up if the read fails.** Reproduced offline against `Registry`:
   - `match()` returns None. The infeed writes no fingerprint (`infeed.py:191-193`), so `hamming` is 64, and it writes the box face (190 x 95) as `size_mm` where the sweep compares label size (`perception.py:199`, `registry.py:328`).
   - If the label reads, the tracking key matches and nobody is told twice, but `seen_again` emits a false `moved from shelf-a/3/1`: the infeed's bay is 1-based on 304.8 (`infeed.py:190`), the sweep's is 0-based on 300 (`perception.py:199`). Slack said "bay 1"; the sweep calls it bay 0.
   - If the label does not read, the box gets a second `place:` entry needing attention, and the infeed entry goes `unseen`, then `gone` (picked up) after two sweeps.
   - Fix: after withdrawing, run the sweep's own perception on the placed box and store its candidate (position, size, fingerprint, bay). One bay function for both.

3. **The slow carry fails open and leaves no trace.** `_speed` swallows every error and logs nothing (`fork.py:286-293`). An arm without `set_speed` carries at full speed, the measured failure. Fix: check the returned speed, refuse to lift otherwise, put it in the evidence.

4. **A loaded fork may be planned without the level constraint.** `_free` retries unconstrained while `held` is set (`fork.py:175-179`). ForkPick took 61-245 s across runs (a different plan each time); no log says which branch ran. Fix: no unconstrained retry while loaded; log the branch.

5. **The fallback line tolerance exceeds the margins.** 4 mm / 2 deg (`fork.py:185`) is about 8 mm at the tip of a 230 mm tine, against 4.4 mm vertical and 5.8 mm lateral. Fix: drop the fallback inside the slat field, or fail the step.

6. **Failure, stop and no-spot leave a loaded fork that the code forgets.**
   - The spot is chosen after the pick (`infeed.py:210-218`), from the registry alone, with no look at the shelf. `NO_SPOT` strands the box; a box the registry does not know gets rammed.
   - `ForkHandler` is rebuilt per command (`service.py:562`), so `held` is lost. After a stop, `core.py:171` and `:143` start an infeed or sweep whose first camera move tilts the tines.
   - No failure path in `place_shelf` (`fork.py:276`) or at lift (`:226`) resets the speed; the next sweep runs at 15 deg/s.
   - fork-1 left the ledger at `delivered, staging` with the box on the floor and nobody told.
   - Fix: choose and inspect the spot before the pick; at start, refuse if `_holding()`; `try/finally` speed reset; on any failure after Catalogue, escalate ("hand-shelve").

7. **Untracked packages for one recipient share a key.** `fp:v05:staging:0:0:` (fork-2, rehearsal) is constant, so the second arrival overwrites the first, already shelved. Fix: a unique infeed id in the key, re-keyed at shelving.

## Medium

8. **Margins are untested against error.** Measure's near face ranged -464 to -479 for one true pose, and height 94-99. `carry_mm` 12 has only met 0.5 kg; the probe allows 3 kg. `under_tines >= 0.5 x depth` (`fork.py:217`) admits a centre of mass at the tine tips; use 0.65 and check shelf depth.
9. **`choose_spot` widths.** Sweep entries carry label width and label-centre y (`infeed.py:213`); the 186 mm floor hides this until a package is wider than the plate.
10. **Measure takes 20 s** in every run: a per-pixel Python `ray()` loop on the event loop (`fork.py:114`). Vectorise.
11. **Tests cover geometry only** (`tests/test_fork.py`).

## Low

12. Stale overlays: "INFEED PLACE ... moving..." stays after Notify (last R4 frame; `infeed.py:222-230` never redraws); "no sweep yet (sweep_start)" shows while the infeed runs.
13. `infeed.py:197` passes x as y and y as x for the staging position.

## Gaps against the brief

- **Tags:** rendered, read by nothing (no `sweep/tags.py`). All fork geometry is open-loop from `cell.json`.
- **Envelope:** below `min_height_mm` 8 it is `NO_BOX` and the run stops before reading; the plan's catalogue-and-hand-shelve path is absent.
- **Sweeps tracking moves and pickups:** no sweep has been run after an infeed (see 2).
- **Wait for arrival:** absent; the probe starts the infeed.
- Flipping is off with a fork (`service.py:262`): met.

Checked and not flagged: the held-box frame axes; a live-frame race (`_with_live` wraps pick and place only).
