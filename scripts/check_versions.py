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
    parser.add_argument("--stamp-prerelease", action="store_true",
                        help="record the validated preview tag in a disposable build checkout")
    args = parser.parse_args(argv)
    found = versions()
    unique = set(found.values())
    if len(unique) != 1:
        for name, value in found.items():
            print(f"{name:32} {value}", file=sys.stderr)
        print("version sources disagree", file=sys.stderr)
        return 1
    version = unique.pop()
    if args.stamp_prerelease and not args.tag:
        parser.error("--stamp-prerelease requires --tag")
    if args.tag is not None:
        tag_version, separator, suffix = args.tag.removeprefix("v").partition("-")
        if tag_version != version:
            print(f"tag {args.tag} does not match CURRENT_VERSION {version}", file=sys.stderr)
            return 1
        if separator and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9][A-Za-z0-9-]*)*", suffix):
            print("Invalid prerelease suffix", file=sys.stderr)
            return 1
        if separator and args.stamp_prerelease:
            path = ROOT / "platinumspoon.py"
            source = path.read_text(encoding="utf-8")
            marker = "APP_VERSION = CURRENT_VERSION"
            if source.count(marker) != 1:
                raise SystemExit("Build checkout has no unique APP_VERSION marker")
            path.write_text(source.replace(marker, f'APP_VERSION = "v{version}-{suffix}"'), encoding="utf-8")
    print(f"version sources agree: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
