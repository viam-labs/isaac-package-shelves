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
| label faces side/back/down: escalated "no label visible" | 4 | 2 | 1 |
| label faces side/back: not reported at all | 1 | 4 | 2 |
| label faces top (flat mail, mostly stacked): not reported | | 4 | |
| label toward the arm, not read | | 1 not detected, 1 tracking read but no SHIP TO, 1 top label not detected | |
| close view unreachable | | 2 | 2 |
| reports matching no package (`extra`) | 2 | 3 | |

- **Tidy shelves: every package whose label faced the arm was read and notified
  correctly (7 of 7), with no wrong notices.** The rest had their label on a side
  and were escalated for turning (4) or not reported (1).
- **Clutter: nothing read, nothing wrong.** Of the 15, 8 were never reported: stacked
  envelopes and mailers whose labels lie under the one on top, and cartons facing away
  that the packages detector didn't separate from their neighbours. Two top labels were
  out of reach for a close view, and one was read for its tracking number but not its
  SHIP TO block (a 65 deg view).
- **Level 5 is out of the cell's reach**: its deck is at 1720 mm and the wrist camera
  can't go above ~1500 mm, so the camera looks up at those packages and can't approach.
- Scoring matches each report to at most one package (nearest label, 250 mm). Trials 1-5
  were rescored against a re-restock of the same seed (the plan is seeded; settling
  varies by a few mm).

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
