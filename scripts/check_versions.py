#!/usr/bin/env python3
"""Fail if the shipped version sources disagree with CURRENT_VERSION."""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _search(path: str, pattern: str) -> str:
    text = (ROOT / path).read_text(encoding="utf-8")
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        raise SystemExit(f"could not find version in {path}")
    return match.group(1)


def versions() -> dict[str, str]:
    metainfo = ET.parse(
        ROOT / "packaging/linux/io.github.NasirA1991.PlatinumSpoon.metainfo.xml"
    )
    release = metainfo.find("./releases/release")
    if release is None or not release.get("version"):
        raise SystemExit("could not find the first release in metainfo.xml")
    return {
        "platinumspoon.py": _search("platinumspoon.py", r'^CURRENT_VERSION = "v([^"]+)"'),
        "metainfo.xml": release.get("version", ""),
        "platinumspoon-git/PKGBUILD.in": _search(
            "packaging/aur/platinumspoon-git/PKGBUILD.in", r"^pkgver=([^\s]+)"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="release tag such as v1.7.0")
    args = parser.parse_args(argv)
    found = versions()
    unique = set(found.values())
    if len(unique) != 1:
        for name, value in found.items():
            print(f"{name:32} {value}", file=sys.stderr)
        print("version sources disagree", file=sys.stderr)
        return 1
    version = unique.pop()
    if args.tag:
        tag_version = args.tag.removeprefix("v").split("-", 1)[0]
        if tag_version != version:
            print(f"tag {args.tag} does not match CURRENT_VERSION {version}", file=sys.stderr)
            return 1
    print(f"version sources agree: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
