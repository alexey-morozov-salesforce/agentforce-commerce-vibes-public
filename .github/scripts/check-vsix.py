"""Validate VSIX files as data. Never extract or execute extension code."""
import os
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

TARGETS = ("darwin-arm64", "darwin-x64", "linux-arm64", "linux-x64", "win32-x64")
NAME = "salesforce-commerce-vibes"
FLAG = "Microsoft.VisualStudio.Code.PreRelease"


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def check(path, version, target, preview):
    with ZipFile(path) as archive:
        for name in ("extension.vsixmanifest", "extension/package.json"):
            require(archive.namelist().count(name) == 1, f"Missing or duplicate {name}")
        xml = ET.fromstring(archive.read("extension.vsixmanifest"))
        pkg = json.loads(archive.read("extension/package.json"))
    identities = xml.findall("./{*}Metadata/{*}Identity")
    require(len(identities) == 1, "Expected one VSIX identity")
    for key, expected in dict(Id=NAME, Version=version, Publisher="salesforce",
                              TargetPlatform=target).items():
        require(identities[0].get(key) == expected, f"Wrong {key}: {path}")
    require((pkg["publisher"], pkg["name"], pkg["version"]) ==
            ("salesforce", NAME, version), f"Wrong package.json: {path}")
    flags = [p.get("Value") for p in xml.findall("./{*}Metadata/{*}Properties/{*}Property")
             if p.get("Id") == FLAG]
    require(flags == (["true"] if preview else []), f"Wrong channel: {path}")


if __name__ == "__main__":
    import sys

    version, directory = sys.argv[2:]
    require(re.fullmatch(r"(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}", version), "Bad version")
    hashes = json.loads(os.environ["HASHES"])
    require(set(hashes) == set(TARGETS), "Unexpected targets")
    for target in TARGETS:
        path = Path(directory) / f"{NAME}-{target}-{version}.vsix"
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        require(digest == hashes[target], f"Hash mismatch for {target}")
        check(path, version, target, True)
