# Mailroom web app: plan (draft 1, 2026-10-08)

A Viam app to watch and run the mailroom behavior tree (`docs/behavior-tree.md`): status,
the next action, start / pause / step / stop, the tree as it ticks, the wrist camera, the
package registry with each package's history, and the event log.

## Shape

```
Viam app (static, hosted by the registry)          package-shelf module (Python)
apps/mailroom/index.html  ──WebRTC, TS SDK──▶  mailroom  (generic service)  ── runs the tree
   polls DoCommand, streams cameras             mailroom-view (camera)      ── last frame + overlays
                                                stocker (existing)
```

- **The tree moves into the module** as `build-on-viam-remote:package-shelf:mailroom`, a generic
  service beside `stocker` (behavior-tree.md decision 2, now due). It owns the tree, the
  registry and the event log, and runs sweeps in a background task. `mailroom/run.py`
  stays for offline runs.
- **The app** is a `single_machine` Viam application in the module's `meta.json`
  (`"applications": [{"name": "mailroom", "type": "single_machine", "entrypoint":
  "apps/mailroom/index.html"}]`), like `cell-configure-webapp`. Credentials come from the
  cookie Viam sets for the machine, with URL parameters as the local-dev fallback.
- Stack: Vite + TypeScript + React + `@viamrobotics/sdk`, built to static files. D3 is used
  for layout only (`d3-hierarchy`); React renders the SVG, so no element has two owners.

## Service API (DoCommand on `mailroom`)

Read:

| Command | Returns |
|---|---|
| `status` | `state` (idle / running / pausing / paused / stopping / error), sweep number, current leaf + elapsed, current candidate, survey progress (viewpoint i/n), handle progress (candidate i/n), **next actions**, stats so far, last error, `tree_version`, `registry_version`, `event_seq` |
| `tree` | nodes `{id, name, kind, status, children, note}`, tip id; `note` carries a cursor's i/n and item. Sent only when `tree_version` changed |
| `events {since, limit}` | event log entries after `since`: leaf, ok, reason, seconds, candidate, evidence |
| `packages {status?}` | registry entries: key, status, reason, recipient, tracking, place, first/last seen, notified at, escalations |
| `package {key}` | one entry + its events + its Slack posts + the label crop (JPEG, base64) |
| `sweeps {limit}` | past sweep summaries |

Control:

| Command | Effect |
|---|---|
| `start {levels?}` | run one sweep (manual trigger only; no continuous mode for now) |
| `pause` / `resume` | stop ticking once the running leaf finishes; the arm is never left mid-move by a pause |
| `step` | while paused, run until the next leaf completes |
| `stop` | terminate now: cancels the leaf, `arm.stop()`, cleanup on the next start |
| `skip {candidate}` | drop a candidate from this sweep |
| `retry {key}` / `forget {key}` / `picked_up {key}` | reset an escalation budget / delete an entry / mark collected |
| `config {standoff_mm?, slack: live\|dry_run, summary?}` | runtime settings; **dry_run** posts to the event log only |

**Next actions** come from the tree: the running leaf, the remaining children of every
memory sequence on the path to it, and a peek at each cursor's next item. For example:
`LookAtLabel shelf-a/L4/03 → ReadLabel → Resolve → Deliver; then shelf-a/L4/04`.

**`mailroom-view` camera**: the frame the tree last used, with label and package boxes,
candidate ids, the label read and the match drawn on it. It's a normal Viam camera, so it
also shows in the machine's Control tab and can be data-captured.

Event log and sweep summaries are JSONL under the module's data directory, and the
registry is the existing JSON. Later they move to Viam data (tabular capture of `events`),
for history across restarts and machines.

## Screens

One page, four regions; panels collapse on narrow screens.

```
┌ header: machine · connection · state badge · [Sweep] [Pause] [Step] [Stop] · Slack: dry-run ┐
├─────────────── Now ────────────────┬──────────── Camera ──────────────┤
│ running: LookAtLabel  2.1 s         │  [wrist-cam | mailroom-view |     │
│ package: shelf-a L4 bay 3           │   overview-cam]  live stream      │
│ next: ReadLabel → Resolve → Deliver │  overlay: boxes, ids, read text   │
│ survey 6/6 · packages 4/11          │                                   │
│ notified 3 · known 2 · escalated 1  │                                   │
├──────────── Behavior tree ─────────┴───────────────────────────────────┤
│ collapsible tree; running = pulsing blue, success green, failure red,   │
│ not run grey; the tip is outlined; cursors show i/n; click a leaf → its │
│ recent events                                                           │
├──────────── Packages ─────────────────────┬──────────── Events ─────────┤
│ filter: all · notified · escalated ·       │ live log, newest first;     │
│ unreachable · picked up · search           │ filter by leaf / package /  │
│ status · recipient · tracking · place ·    │ failures; click → package   │
│ last seen · [retry][forget][picked up]     │                             │
│ row → drawer: label crop, history, posts   │                             │
└────────────────────────────────────────────┴─────────────────────────────┘
```

Tabs beside Packages: **Sweeps** (one row per sweep with its stats) and **Scoring (sim
only)**, which asks the stocker for the manifest and marks each notice right or wrong. That
tab is for evaluating the sim: it reads ground truth in the browser, never in the robot path,
and is hidden when the machine has no `stocker`.

## Polling

| What | How | Rate |
|---|---|---|
| status | DoCommand `status` | 4 Hz while running, 1 Hz idle |
| tree | DoCommand `tree`, only when `tree_version` changed | on change |
| events | DoCommand `events {since}` | 2 Hz |
| packages | DoCommand `packages`, only when `registry_version` changed | on change |
| camera | WebRTC stream (`StreamClient`); falls back to `getImages` at 2 Hz | live |

## Phases

| Phase | Builds | Done when |
|---|---|---|
| W0 | `mailroom` service in the module: background sweeps, the API above, tests through DoCommand with the fakes | all control commands tested on the fake shelf, including stop mid-move and pause/step |
| W1 | app, read-only: header, Now, tree, events, packages, wrist-cam stream | watching a live sweep, every panel updates |
| W2 | controls | sweep / pause / step / stop from the app, on the live cell |
| W3 | `mailroom-view` overlays, package drawer with label crops and posts | |
| W4 | Sweeps and Scoring tabs; 3D view of decks and candidates (Viam 3D scene, `viam-viz-helpers`) | |

## Decisions (Brandon, 2026-10-08)

1. Anyone with machine access may control it; one app, no read-only variant.
2. Sweeps are triggered manually from the app (`start`); no continuous mode for now.
3. Slack stays in **dry-run**: notices go to the event log and the app, not to Slack. The
   `config {slack}` switch exists in the service but the app doesn't offer `live` yet.
