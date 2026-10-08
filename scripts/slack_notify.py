"""Package notifications to Slack. The sim posts every notice to one private channel instead of
DMing people: the roster is fictional, and nobody gets pinged about a package that doesn't exist.

Token: secrets/slack.env (SLACK_TOKEN, a bot token with groups:read, groups:write, chat:write).
The channel is created private on first use and the users in SLACK_INVITE (comma-separated
Slack ids, same file) are invited; a bot sees only private channels it is in.

    .venv/bin/python scripts/slack_notify.py --test        # create/find the channel, post a test
"""

from __future__ import annotations

import argparse
import functools
import json
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CHANNEL = "build-package-notifier-sim-msgs"


def setting(key: str) -> str:
    for line in (REPO / "secrets" / "slack.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"')
    return ""


def token() -> str:
    return setting("SLACK_TOKEN") or exit("SLACK_TOKEN missing in secrets/slack.env")


def call(method: str, **body) -> dict:
    data = urllib.parse.urlencode({k: str(v).lower() if isinstance(v, bool) else v
                                   for k, v in body.items()}).encode()
    req = urllib.request.Request(f"https://slack.com/api/{method}", data=data,
                                 headers={"Authorization": f"Bearer {token()}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read())
    if not out.get("ok"):
        raise RuntimeError(f"{method}: {out.get('error')} (needed: {out.get('needed', '-')})")
    return out


@functools.cache
def channel_id(name: str = CHANNEL) -> str:
    """The private channel's id: found if the bot is already in it, created otherwise. Either
    way the SLACK_INVITE users are invited (already-members are fine). SLACK_CHANNEL_ID skips all
    that: a channel made by hand that the bot was invited to needs only chat:write."""
    if setting("SLACK_CHANNEL_ID"):
        return setting("SLACK_CHANNEL_ID")
    cid, cursor = "", ""
    while not cid:
        page = call("conversations.list", types="private_channel", exclude_archived=True,
                    limit=1000, **({"cursor": cursor} if cursor else {}))
        cid = next((c["id"] for c in page["channels"] if c["name"] == name), "")
        cursor = page.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            break
    if not cid:
        cid = call("conversations.create", name=name, is_private=True)["channel"]["id"]
    for user in filter(None, setting("SLACK_INVITE").split(",")):
        try:
            call("conversations.invite", channel=cid, users=user.strip())
        except RuntimeError as e:
            if "already_in_channel" not in str(e):
                raise
    return cid


def notify(recipient: str, tracking: str = "", carrier: str = "", where: str = "",
           extra: str = "") -> None:
    """One package notice. The recipient is plain text, never an @-mention."""
    lines = [f":package: Package for *{recipient}*"]
    if carrier or tracking:
        lines.append(f"{carrier} {tracking}".strip())
    if where:
        lines.append(f"Location: {where}")
    if extra:
        lines.append(extra)
    call("chat.postMessage", channel=channel_id(), text="\n".join(lines))


def post(text: str) -> None:
    call("chat.postMessage", channel=channel_id(), text=text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    if ap.parse_args().test:
        cid = channel_id()
        post(":wave: Package-shelf sim notifier connected. Sim package notices will be posted "
             "here; recipients are fictional.")
        print(f"#{CHANNEL} ({cid}): test posted")
