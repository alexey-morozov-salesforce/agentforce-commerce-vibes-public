"""Reconcile exact Preview packages. No registry mutation or credentials here."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

NAME = "salesforce-commerce-vibes"
TARGETS = {"darwin-arm64", "darwin-x64", "linux-arm64", "linux-x64", "win32-x64"}
GALLERY = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery?api-version=3.0-preview.1"
OVSX = "https://open-vsx.org/api/salesforce/" + NAME


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def read(url, body=None):
    req = Request(url, data=json.dumps(body).encode() if body else None)
    if body:
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json;api-version=3.0-preview.1")
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def numeric(version):
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "Invalid registry version")
    return tuple(map(int, version.split(".")))


def marketplace(stable, version):
    result = read(GALLERY, {"filters": [{"criteria": [
        {"filterType": 7, "value": "salesforce." + NAME}]}], "flags": 19})
    extension, = result["results"][0]["extensions"]
    require(extension["publisher"]["publisherName"] == "salesforce" and
            extension["extensionName"] == NAME, "Unexpected Marketplace listing")
    released = []
    found = {}
    for row in extension["versions"]:
        current = row["version"]
        require(numeric(current) <= numeric(version), "Newer Marketplace release exists")
        preview = any(p["key"] == "Microsoft.VisualStudio.Code.PreRelease" and
                      str(p.get("value", "")).lower() == "true" for p in row.get("properties") or [])
        if not preview:
            released.append(current)
        if current == version:
            target = row["targetPlatform"]
            require(preview and target in TARGETS and target not in found,
                    f"Wrong channel or unexpected Marketplace target {target}")
            asset, = [f for f in row["files"] if f["assetType"] == "Microsoft.VisualStudio.Services.VSIXPackage"]
            found[target] = asset["source"]
    require(max(released, key=numeric) == stable, "Marketplace stable changed")
    return found


def openvsx(stable, version):
    # Open VSX may assign both "latest" and "pre-release" to a Preview.
    # Only explicit per-platform version records establish channel membership.
    found = {}
    for target in sorted(TARGETS):
        base = f"{OVSX}/{target}"
        catalog = read(base)
        require(catalog["targetPlatform"] == target and catalog["namespace"] == "salesforce"
                and catalog["name"] == NAME, f"Unexpected Open VSX catalog for {target}")
        versions = set(catalog["allVersions"]) - {"latest", "pre-release"}
        require(stable in versions, f"Open VSX stable changed for {target}")
        require(catalog["version"] in versions, f"Incomplete Open VSX catalog for {target}")
        for candidate in sorted(versions, key=numeric, reverse=True):
            require(numeric(candidate) <= numeric(version), f"Newer Open VSX release for {target}")
            row = read(f"{base}/{candidate}")
            require(row["targetPlatform"] == target and row["version"] == candidate
                    and row["namespace"] == "salesforce" and row["name"] == NAME
                    and type(row.get("preRelease")) is bool,
                    f"Invalid Open VSX metadata for {target} {candidate}")
            if not row["preRelease"]:
                require(candidate == stable, f"Open VSX stable changed for {target}")
                break
            require(candidate != stable, f"Open VSX stable marked as Preview for {target}")
            if candidate == version:
                found[target] = row["files"]["download"]
    return found


def plan(registry, stable, version, hashes, wait=False):
    require(set(hashes) == TARGETS and numeric(version) > numeric(stable), "Invalid Preview marker")
    query = {"vscode": marketplace, "openvsx": openvsx}[registry]
    for attempt in range(20 if wait else 1):
        if attempt:
            time.sleep(30)
        found = query(stable, version)
        if not wait or set(found) == TARGETS:
            break
    else:
        raise SystemExit(f"{registry} not fully visible yet. Retry after indexing.")
    for target, url in found.items():
        host = urlsplit(url)
        require(host.scheme == "https" and (host.hostname in
                ("open-vsx.org", "marketplace.visualstudio.com") or
                (host.hostname or "").endswith((".vsassets.io", ".gallerycdn.vsassets.io"))),
                "Unrecognized package URL")
        with urlopen(url, timeout=120) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        require(digest == hashes[target], f"{registry} {target} bytes differ. Stop.")
    missing = sorted(TARGETS - found.keys())
    print(f"{registry}: verified {sorted(found)}, missing {missing}", flush=True)
    return missing


if __name__ == "__main__":
    registry, phase, stable_tag, tag = sys.argv[1:]
    version = tag.removeprefix("preview-v")
    hashes = json.loads(os.environ["HASHES"])
    missing = plan(registry, stable_tag.removeprefix("v"), version, hashes, phase == "after")
    if phase == "before":
        directory = Path(os.environ["RUNNER_TEMP"])
        paths = [str(directory / "preview" / f"{NAME}-{target}-{version}.vsix") for target in missing]
        (directory / "pending").write_text("".join(p + "\n" for p in paths))
