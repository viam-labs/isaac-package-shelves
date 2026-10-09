# Mailroom end-to-end trials

The behavior tree on the live cell with real perception: no ground truth anywhere in the
loop. Each trial resets the mailroom, restocks shelf-a from a seed, runs one sweep through
the mailroom service (as the web app does), and scores its notices and escalations against
the stocker's manifest (`probes/mailroom_trials.py`, `probes/score_mailroom.py`).

## gen1, 2026-10-09

Perception: the gen1 `labels` and `packages` detectors (docs/training-runs.md) on the wrist
camera, labels placed in 3D from the D455's depth, OCR on the straightened label. Six
trials, seeds 21-26, 4-12 packages requested each (clutter places fewer: some don't
settle). 32 packages placed, 26 minutes of sweeping.

| | tidy, levels 3-4 | clutter, levels 3-4 | level 5 (both) |
|---|---|---|---|
| packages | 12 | 15 | 5 |
| notified, right person | **7** | 0 | 0 |
| notified, wrong person | **0** | **0** | 0 |
| label on a side/back/underneath: escalated "no label visible" | 5 | 4 | 1 |
| label on the back: not reported | | 2 | 2 (side) |
| label on top (flat mail, mostly stacked): not reported | | 5 | |
| label toward the arm, not read | | 1 not detected, 1 tracking read but no SHIP TO | |
| close view unreachable | | 2 | 2 |
| duplicate escalations (`extra`) | 1 | 2 | |

- **Tidy shelves: every package whose label faced the arm was read and notified
  correctly (7 of 7). The other 5 had their label on a side and were all escalated
  for turning.** All 10 notices across the six trials landed within 34 mm of a
  package addressed to that person: no wrong notices and no phantom ones.
- **Clutter: nothing read, nothing wrong.** 7 of the 15 were never reported: stacked
  envelopes and mailers whose labels lie under the one on top (5), and cartons facing
  away that weren't told apart from a neighbour (2; the not-visible merge radius is
  250 mm). Two top labels were out of reach for a close view, and one was read for its
  tracking number but not its SHIP TO block (a 65 deg view).
- **Level 5 is out of the cell's reach**: its deck is at 1720 mm and the wrist camera
  can't go above ~1500 mm, so the camera looks up at those packages and can't approach.
- The `extra` reports are a package escalated twice (two sightings not merged), not
  phantoms.
- Scoring matches each report to at most one package: the nearest on its level, measured
  to the label centre or the package centre, whichever is nearer, within 250 mm. Trials
  1-5 were rescored against a re-restock of the same seed (the plan is seeded; settling
  varies by a few mm).
- The reader OCRs the label straightened onto its plane when the depth gives a clean
  plane, else a crop; the trial events don't record which read won.

Fixes made during the trials: survey views aimed into their own bay (the top level was
looking at the one below), one notice per person per spot (a mailer read twice from two
views got two notices), vision calls take a ViamImage.

What would move the numbers, in order:

1. The pick-and-turn branch (P2): 11 of the 27 packages on levels 3-4 had their label on a
   side, the back or underneath.
2. Unstacking: the stacked flat mail can only be read by moving the top piece.
3. A carrier lookup by tracking number when SHIP TO isn't read (the 65 deg read had one).
4. Packages detector on clutter: training on more piles (gen1's packages AP was 0.37 for
   mailers).
5. Level 5: a camera pose that reaches it (or a taller arm mount) - a cell limit.
