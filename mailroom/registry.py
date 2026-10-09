"""What the robot has already handled, kept across restarts.

Keyed by tracking number once a label is read (tier 2); when no tracking number could be
read, by recipient + place + label fingerprint. Each entry keeps where and how the package
was last seen, so the next sweep can skip it without reading again (tier 1). Every change
is written through immediately (temp file + rename), so a restart between posting and
saving can't cause a second notice.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .fingerprint import hamming
from .model import Candidate


@dataclass
class Entry:
    key: str
    shelf: str
    level: int
    bay: int
    position_mm: List[float]
    size_mm: List[float]
    fingerprint: str
    status: str                       # notified | escalated | unreachable | picked_up
    recipient_id: Optional[str] = None
    recipient: str = ""
    tracking: str = ""
    reason: str = ""
    notified_at: Optional[float] = None
    escalations: int = 0
    sweeps_unseen: int = 0
    label_hidden: bool = False        # read by turning it: on the shelf its label still faces away
    updated_at: float = field(default_factory=time.time)


def key_for(tracking: str, recipient_id: Optional[str], c: Candidate) -> str:
    if tracking:
        return f"trk:{tracking}"
    return f"fp:{recipient_id or '?'}:{c.shelf}:{c.level}:{c.bay}:{c.fingerprint}"


class Registry:
    MAX_ESCALATIONS = 1      # post about the same unreadable package at most this often

    def __init__(self, path: Path):
        self.path = Path(path)
        self.entries: Dict[str, Entry] = {}
        self.version = 0                  # bumped on every write (the app re-fetches on change)
        if self.path.exists():
            self.entries = {k: Entry(**e) for k, e in json.loads(self.path.read_text()).items()}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: asdict(e) for k, e in self.entries.items()}, indent=1))
        os.replace(tmp, self.path)
        self.version += 1

    def _put(self, e: Entry) -> Entry:
        e.updated_at = time.time()
        e.sweeps_unseen = 0
        self.entries[e.key] = e
        self._save()
        return e

    def _from(self, key: str, c: Candidate, status: str, **kw) -> Entry:
        old = self.entries.get(key)
        e = Entry(key, c.shelf, c.level, c.bay, list(c.position_mm), list(c.size_mm),
                  c.fingerprint, status, **kw)
        if old:
            e.notified_at = old.notified_at
            e.escalations = old.escalations
        return e

    def reset(self) -> int:
        """Forget everything (a fresh trial). Returns how many entries were dropped."""
        n = len(self.entries)
        self.entries = {}
        self._save()
        return n

    # tier 2 -------------------------------------------------------------------------
    def notified(self, key: str) -> bool:
        e = self.entries.get(key)
        return bool(e and e.notified_at)

    def notified_near(self, c: Candidate, recipient_id: str, within_mm: float) -> Optional[Entry]:
        """A notified entry for this person on the same level within `within_mm`."""
        hits = [e for e in self.entries.values()
                if e.notified_at and e.recipient_id == recipient_id and e.shelf == c.shelf
                and e.level == c.level and math.dist(e.position_mm, c.position_mm) <= within_mm]
        return min(hits, key=lambda e: math.dist(e.position_mm, c.position_mm)) if hits else None

    def mark_notified(self, key: str, c: Candidate, recipient_id: str, recipient: str,
                      tracking: str, label_hidden: bool = False) -> Entry:
        e = self._from(key, c, "notified", recipient_id=recipient_id, recipient=recipient,
                       tracking=tracking, label_hidden=label_hidden)
        e.notified_at = e.notified_at or time.time()
        return self._put(e)

    def seen_again(self, key: str, c: Candidate) -> Entry:
        """A known package seen (and read) again: refresh where it is and how it looks."""
        old = self.entries[key]
        e = self._from(key, c, old.status, recipient_id=old.recipient_id,
                       recipient=old.recipient, tracking=old.tracking, reason=old.reason,
                       label_hidden=old.label_hidden and not c.label_visible)
        return self._put(e)

    # escalation and out of reach --------------------------------------------------------
    def place_key(self, c: Candidate) -> str:
        return f"place:{c.shelf}:{c.level}:{c.bay}:{c.fingerprint}"

    def should_escalate(self, c: Candidate) -> bool:
        e = self.entries.get(self.place_key(c))
        return not e or e.escalations < self.MAX_ESCALATIONS

    def mark_escalated(self, c: Candidate, reason: str, posted: bool) -> Entry:
        e = self._from(self.place_key(c), c, "unreachable" if reason == "unreachable" else "escalated",
                       reason=reason)
        e.escalations += int(posted)
        return self._put(e)

    # tier 1 -------------------------------------------------------------------------
    def match(self, c: Candidate, max_shift_mm: float = 60.0, max_size_mm: float = 30.0,
              max_bits: int = 10) -> Optional[Entry]:
        """A notified package at about the same place, size and look. Exactly one candidate,
        or None (then the caller reads the label). Without a fingerprint (its label faces
        away), only a package read by turning it, at the same place: it was put back as found."""
        if not c.fingerprint:
            hits = [e for e in self.entries.values()
                    if e.status == "notified" and e.label_hidden and e.shelf == c.shelf
                    and e.level == c.level
                    and math.dist(e.position_mm, c.position_mm) <= max_shift_mm]
            return hits[0] if len(hits) == 1 else None
        hits = [e for e in self.entries.values()
                if e.status == "notified" and e.shelf == c.shelf and e.level == c.level
                and sum((a - b) ** 2 for a, b in zip(e.position_mm, c.position_mm)) ** 0.5 <= max_shift_mm
                and all(abs(a - b) <= max_size_mm for a, b in zip(e.size_mm, c.size_mm))
                and hamming(e.fingerprint, c.fingerprint) <= max_bits]
        return hits[0] if len(hits) == 1 else None

    def end_sweep(self, seen: set, surveyed: set, gone_after: int = 2) -> List[Entry]:
        """Notified entries in a surveyed (shelf, level) that weren't seen age out after
        `gone_after` sweeps. Escalated and unreachable entries never age out: nobody has
        looked at them properly."""
        gone = []
        for k, e in self.entries.items():
            if e.status != "notified" or (e.shelf, e.level) not in surveyed or k in seen:
                continue
            e.sweeps_unseen += 1
            if e.sweeps_unseen >= gone_after:
                e.status = "picked_up"
                gone.append(e)
        self._save()
        return gone
