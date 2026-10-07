"""Mirror Isaac 6.1 nucleus assets locally, fetching only what each stage uses.

Streaming nucleus assets during boot has corrupted physics before, and `%20` in a
sublayer path silently fails to resolve locally, so cells reference a local copy.

For each requested USD this walks sublayers, references, payloads and asset-valued
attributes (UsdUtils.ExtractExternalReferences), downloads each one, and recurses.
An .mdl pulls sibling textures by name, so its whole directory is fetched.

Run with the Isaac venv's python (it has pxr; no SimulationApp needed):
  ~/viam/isaac-arcade/.venv-isaac/bin/python scripts/mirror_assets.py Robots/Ufactory/xarm6/xarm6.usd ...
Paths are relative to Assets/Isaac/6.1/Isaac/. Output: $PKGSHELF_DATA/mirror/<same path>
(default: the repo's assets/mirror/). --list FILE reads the paths from a file.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from pxr import UsdUtils

BUCKET = "https://omniverse-content-production.s3-us-west-2.amazonaws.com/"
ROOT = "Assets/Isaac/6.1/Isaac/"
OUT = Path(os.environ.get("PKGSHELF_DATA") or (Path(__file__).resolve().parent.parent / "assets")) / "mirror"
USD_EXT = (".usd", ".usda", ".usdc", ".usdz")


def fetch(key: str) -> Path | None:
    dest = OUT / key[len(ROOT):]
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = BUCKET + urllib.parse.quote(key)
    try:
        data = urllib.request.urlopen(url, timeout=120).read()
    except Exception as exc:  # a missing texture should not abort the whole mirror
        print(f"  miss {key}: {exc}", file=sys.stderr)
        return None
    dest.write_bytes(data)
    return dest


def list_dir(prefix: str, recursive: bool = False) -> list[str]:
    keys, token = [], None
    while True:
        q = f"?list-type=2{'' if recursive else '&delimiter=/'}&prefix={urllib.parse.quote(prefix)}"
        if token:
            q += "&continuation-token=" + urllib.parse.quote(token)
        root = ET.fromstring(urllib.request.urlopen(BUCKET + q, timeout=60).read())
        ns = {"s": root.tag.split("}")[0][1:]}
        keys += [c.find("s:Key", ns).text for c in root.findall("s:Contents", ns)]
        t = root.find("s:NextContinuationToken", ns)
        if t is None:
            return keys
        token = t.text


def resolve(base_key: str, ref: str) -> str | None:
    ref = urllib.parse.unquote(ref.split("<")[0])  # drop UDIM tags, decode %20
    if not ref or ref.startswith(("omniverse:", "http")) and ROOT not in ref:
        return None
    if ROOT in ref:
        return ref[ref.index(ROOT):] if ref.startswith("http") else None
    if ref.startswith("/") or ("/" not in ref and ref.endswith(".mdl")):
        return None  # absolute, or a core MDL Kit ships (OmniPBR.mdl, ...)
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_key), ref))


def mirror(keys: list[str]) -> None:
    seen: set[str] = set()
    mdl_dirs: set[str] = set()
    todo = list(keys)
    while todo:
        key = todo.pop()
        if key in seen:
            continue
        seen.add(key)
        path = fetch(key)
        if path is None:
            continue
        if key.endswith(".mdl"):
            mdl_dirs.add(posixpath.dirname(key) + "/")
        if not key.endswith(USD_EXT):
            continue
        sub, refs, payloads = UsdUtils.ExtractExternalReferences(str(path))
        for ref in [*sub, *refs, *payloads]:
            child = resolve(key, ref)
            if child and child.startswith(ROOT):
                todo.append(child)
    for d in sorted(mdl_dirs):
        for key in list_dir(d):
            fetch(key)
            # An Isaac base material keeps its textures in a folder named after it
            # (Metals/Aluminum_Cast.mdl -> Metals/Aluminum_Cast/*.png).
            if key.endswith(".mdl"):
                for tex in list_dir(key[:-4] + "/", recursive=True):
                    fetch(tex)
    # The local resolver does not decode %20 in sublayer paths, so give every
    # directory with a space a %20 twin.
    for dirpath, dirnames, _ in os.walk(OUT):
        for name in dirnames:
            if " " in name:
                twin = Path(dirpath) / name.replace(" ", "%20")
                if not twin.exists():
                    twin.symlink_to(name)
    print(f"{len(seen)} files walked, {len(mdl_dirs)} mdl dirs; mirror at {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*", help="paths relative to Assets/Isaac/6.1/Isaac/")
    ap.add_argument("--list", help="a file of such paths, one per line (# comments)")
    a = ap.parse_args()
    paths = list(a.paths)
    if a.list:
        paths += [ln.split("#")[0].strip() for ln in Path(a.list).read_text().splitlines()
                  if ln.split("#")[0].strip()]
    mirror([ROOT + p for p in paths])
