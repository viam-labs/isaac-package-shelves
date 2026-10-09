"""Match the text read off a label's SHIP TO block to one person in a closed directory.

OCR text is noisy and names collide (the roster has two Alexes, Jordan / Jo Smith, Wei
Zhang / Wei Zheng, Ben / Benjamin Carter), so a match needs a margin over the runner-up;
the mailstop, when it can be read, breaks ties. Below the thresholds the answer is None
and the tree escalates rather than guessing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable, List, Optional

ROSTER = Path(__file__).resolve().parent.parent / "packages" / "roster.json"
FICTIONAL = ROSTER.with_name("roster-fictional.json")     # tests: deliberate name collisions
MAILSTOP_RE = re.compile(r"\b([A-Z0]{2,4})(?:\s*-\s*([\dO]))?\s*/\s*([\dOIl]{3})\b")
MIN_SCORE = 0.80     # best name similarity
MIN_MARGIN = 0.06    # best minus runner-up, unless the mailstop decides


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    mailstop: str = ""
    slack_user_id: Optional[str] = None


@dataclass
class Match:
    person: Optional[Person]
    score: float
    runner_up: Optional[Person]
    runner_up_score: float
    by_mailstop: bool
    reason: str


def load_roster(path: Path = ROSTER) -> List[Person]:
    return [Person(p["id"], p["name"], p.get("mailstop", ""), p.get("slack_user_id"))
            for p in json.loads(path.read_text())["people"]]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z ]", "", s.lower().replace("-", " ")).strip()


def _mailstop(s: str) -> str:
    """"ENG-2 / 214" or "EXEC / 401", forgiving O/0 and I/1 confusions in the right places."""
    m = MAILSTOP_RE.search(s.upper())
    if not m:
        return ""
    dept = m.group(1).replace("0", "O")
    room = m.group(3).replace("O", "0").replace("I", "1").replace("L", "1")
    return f"{dept}-{m.group(2).replace('O', '0')} / {room}" if m.group(2) else f"{dept} / {room}"


def name_score(text: str, name: str) -> float:
    """Similarity of one OCR'd line to a name. Exact tokens matter more than characters,
    so "J. Smith" stays below "Jordan Smith" vs "Jo Smith" ties instead of picking one."""
    a, b = _norm(text.replace(".", ". ")), _norm(name)
    if not a or not b:
        return 0.0
    at, bt = a.split(), b.split()
    if len(at) >= 2 and len(at[0]) == 1:
        # an initial: it must match the first name's initial, and then only the rest counts,
        # so "J. Smith" ties Jo Smith and Jordan Smith instead of picking the shorter name
        if at[0] != bt[0][:1]:
            return 0.0
        return SequenceMatcher(None, " ".join(at[1:]), " ".join(bt[1:])).ratio()
    return SequenceMatcher(None, a, b).ratio()


def resolve(lines: Iterable[str], people: List[Person]) -> Match:
    """`lines`: the SHIP TO block, one OCR line per entry (order not assumed)."""
    lines = [l for l in lines if l.strip()]
    stop = next((s for s in map(_mailstop, lines) if s), "")
    scored = sorted(((max((name_score(l, p.name) for l in lines), default=0.0), p) for p in people),
                    key=lambda t: -t[0])
    (s1, p1), (s2, p2) = scored[0], scored[1]
    if stop:
        at_stop = [(s, p) for s, p in scored if p.mailstop == stop]
        if at_stop and at_stop[0][0] >= MIN_SCORE - 0.15:
            s, p = at_stop[0]
            other = next(((t, q) for t, q in scored if q is not p), (0.0, None))
            return Match(p, s, other[1], other[0], True, f"mailstop {stop}")
    if s1 < MIN_SCORE:
        return Match(None, s1, p1, s2, False, f"best {p1.name} {s1:.2f} < {MIN_SCORE}")
    if s1 - s2 < MIN_MARGIN:
        return Match(None, s1, p2, s2, False, f"ambiguous: {p1.name} {s1:.2f} vs {p2.name} {s2:.2f}")
    return Match(p1, s1, p2, s2, False, "name")
