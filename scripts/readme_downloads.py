"""Refresh only published, checksummed downloads from GitHub's latest release."""
import json
from pathlib import Path
import re
import subprocess

REPO = "NasirA1991/PlatinumSpoon"
README = Path(__file__).resolve().parents[1] / "README.md"
CORE = {
    "win": "windows-x86_64.zip",
    "linux": "x86_64.AppImage",
    "flatpak": "x86_64.flatpak",
    "portable": "linux-x86_64.tar.gz",
    "source": "source.tar.gz",
}
MACS = {"arm": ("Apple Silicon (arm64)", "arm64"), "intel": ("Intel (x86-64)", "x86_64")}
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"


def replace_once(text, pattern, replacement):
    result, count = re.subn(pattern, lambda _: replacement, text, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"Expected one README match for {pattern}, found {count}")
    return result


def render(text, release, checksums):
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not re.fullmatch("v" + VERSION, tag):
        raise ValueError("Expected a stable vX.Y.Z release")
    version = tag[1:]
    current = re.search(r"\| Download v(" + VERSION + r") \|", text)
    if not current:
        raise ValueError("Missing README download version")
    if tuple(map(int, version.split("."))) < tuple(map(int, current[1].split("."))):
        raise ValueError("Refusing to downgrade README downloads")

    base = f"https://github.com/{REPO}/releases/download/{tag}/"
    assets = {a["name"]: a for a in release["assets"]
              if a["state"] == "uploaded" and a["size"] > 0
              and a["browser_download_url"] == base + a["name"]}
    hashes = {name: "sha256:" + digest for digest, name in
              re.findall(r"^([0-9a-f]{64}) [ *](\S+)$", checksums, re.MULTILINE)}
    links = {}

    def add(key, suffix):
        name = f"PlatinumSpoon-{version}-{suffix}"
        if name not in assets or name not in hashes:
            return False
        if assets[name].get("digest") and assets[name]["digest"] != hashes[name]:
            raise ValueError(f"Checksum mismatch for {name}")
        links[key] = base + name
        return True

    for key, suffix in CORE.items():
        if not add(key, suffix):
            raise ValueError(f"Missing upload or checksum for {suffix}")
    if "SHA256SUMS" not in assets:
        raise ValueError("Missing SHA256SUMS")
    links["sums"] = base + "SHA256SUMS"

    for key, (label, arch) in MACS.items():
        choices = [f"[{ext.upper()}][{key}-{ext}]" for ext in ("dmg", "zip")
                   if add(f"{key}-{ext}", f"macOS-{arch}.{ext}")]
        if choices:
            download = " · ".join(choices)
            action = "Move **PlatinumSpoon** to **Applications**."
            if len(choices) == 2:
                action = "Open the DMG or unzip the app, then move **PlatinumSpoon** to **Applications**."
            else:
                action = ("Open the DMG. " if "DMG" in download else "Unzip the app. ") + action
        else:
            download = "Not available yet"
            action = "[Run from source](#build-from-source)."
        row = "| **macOS**" if key == "arm" else "|"
        prefix = f"{row} | {label} | "
        text = replace_once(text, "^" + re.escape(prefix) + ".*$", f"{prefix}{download} | {action} |")

    text = replace_once(text, r"\| Download v" + VERSION + r" \|", f"| Download {tag} |")
    text = replace_once(text, r"\[v" + VERSION + r" source archive\]", f"[{tag} source archive]")
    text = replace_once(text, r"\*\*PlatinumSpoon-" + VERSION + r"\*\*", f"**PlatinumSpoon-{version}**")
    refs = "\n".join(f"[{key}]: {url}" for key, url in links.items())
    start, end = "<!-- release downloads -->", "<!-- end release downloads -->"
    text = replace_once(text, f"^{start}(?s:.*?){end}$", f"{start}\n\n{refs}\n\n{end}")
    if set(re.findall(r"\]\[([\w-]+)\]", text)) != links.keys():
        raise ValueError("README download references do not match the published assets")
    return text


def main():
    release = json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/releases/latest"]))
    sums = next((a for a in release["assets"] if a["name"] == "SHA256SUMS"
                 and a["state"] == "uploaded"), None)
    if not sums:
        raise SystemExit("No uploaded SHA256SUMS for the latest release")
    checksums = subprocess.check_output([
        "gh", "api", f"repos/{REPO}/releases/assets/{int(sums['id'])}",
        "-H", "Accept: application/octet-stream",
    ]).decode("utf-8")
    original = README.read_text(encoding="utf-8")
    updated = render(original, release, checksums)
    if updated != original:
        README.write_text(updated, encoding="utf-8")
    print("Checked README downloads for", release["tag_name"])


if __name__ == "__main__":
    main()
