"""Pull the Slack workspace directory for recipient matching.

Writes the active, non-bot people (Slack id, display name, real name, title) to
.scratch/slack/directory.json, which is gitignored: real names stay out of the repo, the
generated labels and the datasets. The token comes from secrets/slack.env (SLACK_TOKEN,
scope users:read).

    .venv/bin/python scripts/slack_directory.py
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / ".scratch" / "slack" / "directory.json"


def token() -> str:
    for line in (REPO / "secrets" / "slack.env").read_text().splitlines():
        if line.startswith("SLACK_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def call(method: str, tok: str, **params) -> dict:
    url = f"https://slack.com/api/{method}?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read())
    if not out.get("ok"):
        raise SystemExit(f"{method}: {out.get('error')} (needed: {out.get('needed', '-')})")
    return out


def main():
    tok = token()
    if not tok:
        raise SystemExit("SLACK_TOKEN is empty in secrets/slack.env")
    who = call("auth.test", tok)
    print(f"workspace {who['team']} as {who['user']}")
    people, cursor = [], ""
    while True:
        page = call("users.list", tok, limit=200, **({"cursor": cursor} if cursor else {}))
        for m in page["members"]:
            if m.get("deleted") or m.get("is_bot") or m["id"] == "USLACKBOT":
                continue
            p = m.get("profile", {})
            people.append({"slack_user_id": m["id"],
                           "real_name": p.get("real_name") or m.get("real_name", ""),
                           "display_name": p.get("display_name", ""),
                           "title": p.get("title", ""),
                           "guest": bool(m.get("is_restricted") or m.get("is_ultra_restricted"))})
        cursor = page.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            break
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(people, indent=1))
    OUT.chmod(0o600)
    print(f"{len(people)} people ({sum(p['guest'] for p in people)} guests) -> {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()
