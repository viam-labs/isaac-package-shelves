"""Sandbox probe: what each carrier's tracking API returns for a package, field by field.

Keys go in secrets/carriers.env (never committed); a carrier without keys is skipped:

    FEDEX_CLIENT_ID=...  FEDEX_CLIENT_SECRET=...     developer.fedex.com, sandbox project
    UPS_CLIENT_ID=...    UPS_CLIENT_SECRET=...       developer.ups.com, CIE app
    DHL_API_KEY=...                                  developer.dhl.com, Shipment Tracking - Unified
    EASYPOST_TEST_KEY=EZTK...                        easypost.com test-mode key

    .venv/bin/python carriers/probe.py               # raw replies -> .scratch/carriers/

USPS is left out: its test environment needs a USPS business account, and since April 2026
tracking someone else's Mailer ID needs a paid IP agreement (docs/carrier-apis.md).
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / ".scratch" / "carriers"

# FedEx sandbox numbers from FedEx's Track Postman collection: each is a canned scenario.
FEDEX_NUMBERS = {"delivered_ground": "613746411451", "delivered_express": "397839475951",
                 "in_transit": "771994867930", "label_created": "914150328466"}
UPS_NUMBERS = {"cie_sample": "1Z12345E0205271688"}     # CIE returns one sample for any number
DHL_NUMBERS = {"example": "7777777770"}
EASYPOST_NUMBERS = {"delivered": "EZ4000000004"}

# Where each carrier keeps the fields a mailroom wants (paths per the published specs).
FIELDS = {
    "fedex": {"recipient_name": None,      # no such field in the Track schema
              "recipient_address": "recipientInformation.address",
              "weight": "packageDetails.weightAndDimensions.weight",
              "dimensions": "packageDetails.weightAndDimensions.dimensions",
              "service": "serviceDetail.description",
              "special_handling": "packageDetails.specialHandlings",
              "signed_by": "deliveryDetails.receivedByName"},
    "ups": {"recipient_name": "packageAddress[].name",
            "recipient_address": "packageAddress[].address",
            "weight": "weight", "dimensions": "dimension", "service": "service.description",
            "special_handling": "additionalServices", "signed_by": "deliveryInformation.receivedBy"},
    "dhl": {"recipient_name": "details.receiver.name", "recipient_address": "details.receiver.address",
            "weight": "details.weight", "dimensions": "details.dimensions",
            "service": "service", "special_handling": "details.valueAddedServices",
            "signed_by": "details.proofOfDelivery.signed.name"},
    "easypost": {"recipient_name": None, "recipient_address": "carrier_detail.destination_location",
                 "weight": "weight", "dimensions": None, "service": "carrier_detail.service",
                 "special_handling": None, "signed_by": "signed_by"},
}


def load_env() -> dict:
    p = REPO / os.environ.get("PKGSHELF_CARRIERS", "secrets/carriers.env")
    env = {}
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"')
    return env


def http(method: str, url: str, headers: dict, body: bytes | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def oauth(url: str, cid: str, secret: str, basic: bool) -> str:
    form = {"grant_type": "client_credentials"}
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if basic:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
    else:
        form.update(client_id=cid, client_secret=secret)
    code, r = http("POST", url, headers, urllib.parse.urlencode(form).encode())
    if code != 200:
        raise RuntimeError(f"token {code}: {r}")
    return r["access_token"]


def get(obj, path: str):
    """Follow a dotted path; `name[]` maps over a list."""
    cur = [obj]
    for part in path.split("."):
        nxt = []
        for c in cur:
            many = part.endswith("[]")
            v = c.get(part[:-2] if many else part) if isinstance(c, dict) else None
            if v is None:
                continue
            nxt.extend(v if many and isinstance(v, list) else [v])
        cur = nxt
    return [c for c in cur if c not in ("", [], {})] or None


def fedex(env) -> dict:
    tok = oauth("https://apis-sandbox.fedex.com/oauth/token",
                env["FEDEX_CLIENT_ID"], env["FEDEX_CLIENT_SECRET"], basic=False)
    out = {}
    for name, n in FEDEX_NUMBERS.items():
        body = json.dumps({"includeDetailedScans": True,
                           "trackingInfo": [{"trackingNumberInfo": {"trackingNumber": n}}]}).encode()
        code, r = http("POST", "https://apis-sandbox.fedex.com/track/v1/trackingnumbers",
                       {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}, body)
        pkgs = get(r, "output.completeTrackResults[].trackResults[]") or []
        out[name] = (code, r, pkgs)
    return out


def ups(env) -> dict:
    tok = oauth("https://wwwcie.ups.com/security/v1/oauth/token",
                env["UPS_CLIENT_ID"], env["UPS_CLIENT_SECRET"], basic=True)
    out = {}
    for name, n in UPS_NUMBERS.items():
        code, r = http("GET", f"https://wwwcie.ups.com/api/track/v1/details/{n}?locale=en_US",
                       {"Authorization": f"Bearer {tok}", "transId": "pkgshelf-probe",
                        "transactionSrc": "pkgshelf"})
        out[name] = (code, r, get(r, "trackResponse.shipment[].package[]") or [])
    return out


def dhl(env) -> dict:
    out = {}
    for name, n in DHL_NUMBERS.items():
        code, r = http("GET", f"https://api-eu.dhl.com/track/shipments?trackingNumber={n}",
                       {"DHL-API-Key": env["DHL_API_KEY"]})
        out[name] = (code, r, get(r, "shipments[]") or [])
    return out


def easypost(env) -> dict:
    auth = "Basic " + base64.b64encode(f"{env['EASYPOST_TEST_KEY']}:".encode()).decode()
    out = {}
    for name, n in EASYPOST_NUMBERS.items():
        body = json.dumps({"tracker": {"tracking_code": n, "carrier": "USPS"}}).encode()
        code, r = http("POST", "https://api.easypost.com/v2/trackers",
                       {"Authorization": auth, "Content-Type": "application/json"}, body)
        out[name] = (code, r, [r] if code < 300 else [])
    return out


PROBES = {"fedex": (fedex, ("FEDEX_CLIENT_ID", "FEDEX_CLIENT_SECRET")),
          "ups": (ups, ("UPS_CLIENT_ID", "UPS_CLIENT_SECRET")),
          "dhl": (dhl, ("DHL_API_KEY",)),
          "easypost": (easypost, ("EASYPOST_TEST_KEY",))}


def main():
    env = load_env()
    OUT.mkdir(parents=True, exist_ok=True)
    for carrier, (fn, keys) in PROBES.items():
        if not all(env.get(k) for k in keys):
            print(f"{carrier}: skipped (no {', '.join(keys)} in secrets/carriers.env)")
            continue
        try:
            results = fn(env)
        except Exception as e:  # noqa: BLE001 - report and move on to the next carrier
            print(f"{carrier}: {e}")
            continue
        for name, (code, raw, pkgs) in results.items():
            (OUT / f"{carrier}_{name}.json").write_text(json.dumps(raw, indent=1))
            print(f"\n{carrier} {name}: HTTP {code}, {len(pkgs)} package(s)")
            for field, path in FIELDS[carrier].items():
                vals = [get(p, path) for p in pkgs] if path else []
                got = next((v for v in vals if v), None)
                shown = "no field in the API" if path is None else (json.dumps(got)[:90] if got else "-")
                print(f"  {field:18} {shown}")


if __name__ == "__main__":
    main()
