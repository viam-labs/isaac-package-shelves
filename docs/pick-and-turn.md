# Pick and turn

The mailroom's manipulation branch: a package whose shipping label isn't visible from the
shelf front is drawn off the shelf by the face it shows, turned in front of a fixed
inspection camera until its label is read, and put back where it was. Built on the vacuum
model (docs/vacuum.md) and tested with random package masses.

## The station

`inspect-cam`, Isaac's D455 (1920 x 1080, 50 deg, colour and depth), on a 40 mm post clamped
to the table's -y edge at (250, -285) mm, looking +y at the presentation spot (250, 150, 1150)
mm over the table (configs/cell.json `extras.inspect`). Held with the cup axis +x, four wrist rolls show the package's four side faces to the
camera; with the cup axis toward the camera (-y), its back. Every one of those poses is
reachable there (measured). The face the cups hold is the one the survey saw, which has no
label, so the five views cover every face but the gripped one. A lamp lights the spot;
the post and camera are one planner keep-out box, and fixed props.

## The tree

```
one package (Selector)
├── IsKnown                         also: a package read by turning, at the same place
├── read in place
├── pick and turn (Sequence)
│   ├── Turnable                    no label seen, or a "label" read in place without a name
│   │                               (often carton print); not already found untransformable
│   ├── PickPackage                 too_small | too_deep | too_heavy | no_grip | unreachable
│   ├── ReadHeld                    each view; every label-like region; first roster name
│   ├── PutBack                     the way it came out
│   ├── Resolved
│   ├── DeliverKey
│   └── AlreadyNotified | Notify
└── Escalate                        dropped is posted loudly; the rest once, never retried
```

## How a pick goes (mailroom/viam_io.py `Handler`)

1. **Plan from the survey depth.** The front face is a plane fitted to the package's
   nearest points: its width, height, outward normal, and (when the camera saw the top)
   its depth front to back. Refused before moving: a face the cups don't fit (under 55 mm),
   a face turned more than ~45 deg away, or a package too deep to clear the shelf front
   from this station.
2. **Roll and grip height.** The cups' long side (122.5 mm) vertical when the face is tall
   enough (half again the margin of across), else across; gripped as low as the deck lets
   the cup array clear it. Either roll direction: the wrist camera sits on one side.
3. **Approach square to the face**, touch, grab. No sealed cup: no grip.
4. **Judge the weight.** Lift 10 mm and read the hold margin. Below 2.0 it is set back down
   as too heavy (the swing to the camera peeled cartons that lifted at 1.5 and 1.9).
5. **Draw it out rising.** The arm reaches back further higher up (cup x 400 at 980 mm,
   200 at 1140, 150 at 1380), so it lifts as far as the next deck's underside allows, then
   pulls straight out. In the bay every move is straight (segmented; a failed segment is
   halved, then held only in orientation).
6. **Show it.** Out of the bay the planner is given the held package (a box on the cups).
   Five views; in each, the labels model's best three boxes (down to 0.2: it is unsure of
   labels this close and square on), straightened from the depth, then the whole frame.
   A view counts only when the text names someone on the roster.
7. **Put it back** the way it came, release, retract. The registry remembers it was read
   by turning: its label still faces away, so next sweep it is recognised by place.

## Results (2026-10-09)

Scripted (probes/pick_turn.py), one carton at a time on level 3, label to a side or back:
carton_01 (left), carton_04 (right), carton_19 (back), carton_20 (back) each read correctly
(the tracking number from the barcode too) and put back within 5 mm.

Six tree trials (probes/mailroom_trials.py, 10 cartons requested, levels 3-4, 35 % of
labels to a side and 35 % to the back, four with random masses; 26 placed):

| Outcome | Packages |
|---|---|
| notified, right person (one of them read by turning) | 11 |
| notified, wrong person | 0 |
| label away, too deep to draw clear of the shelf from this station | 6 |
| label away, out of reach (wrist camera against the deck, the package's own second obstacle, no face measured) | 4 |
| label away, picked, then peeled during the swing to the camera | 2 |
| label away, not reported | 3 |

Fixed after: too heavy below 2.0 (was 1.3), the other roll when the wrist camera meets the
deck, the package's own obstacle boxes ignored.

What limits it most here is the station, not the gripper: the arm base is 450 mm from the
shelf front, so with the tool horizontal the cups only come back to x = 150-400 mm, and a
package deeper than the gap between that and the shelf front can't come out. A station
closer to the shelf, or a rail, would change that more than anything in the software.
