"""Offline checks for release download updates."""
import re

from scripts.readme_downloads import README, REPO, render

ORIGINAL = README.read_text(encoding="utf-8")
VERSION = "9999.10.20"
DIGEST = "a" * 64
MACS = ["macOS-arm64.dmg", "macOS-arm64.zip", "macOS-x86_64.dmg", "macOS-x86_64.zip"]


def fixture(mac_files=()):
    files = ["windows-x86_64.zip", "linux-x86_64.tar.gz", "x86_64.AppImage",
             "x86_64.flatpak", "source.tar.gz", *mac_files]
    names = [f"PlatinumSpoon-{VERSION}-{suffix}" for suffix in files]
    sums = "".join(f"{DIGEST}  {name}\n" for name in names)
    base = f"https://github.com/{REPO}/releases/download/v{VERSION}/"
    assets = [dict(name=name, state="uploaded", size=1, digest="sha256:" + DIGEST,
                   browser_download_url=base + name) for name in names + ["SHA256SUMS"]]
    return dict(tag_name="v" + VERSION, assets=assets, draft=False, prerelease=False), sums


def rejected(release, sums, message, text=ORIGINAL):
    try:
        render(text, release, sums)
    except ValueError as error:
        assert message in str(error), error
    else:
        raise AssertionError(message)
    print("ok", message)


def main():
    full, sums = fixture(MACS)
    result = render(ORIGINAL, full, sums)
    assert render(result, full, sums) == result
    assert f"Download v{VERSION}" in result and f"**PlatinumSpoon-{VERSION}**" in result
    assert f"[v{VERSION} source archive]" in result
    assert set(re.findall(r"^\[.+?\]: (\S+)", result, re.M)) == {
        asset["browser_download_url"] for asset in full["assets"]}
    assert result.split("## Quick start")[1].split("<!-- release downloads -->")[0] == (
        ORIGINAL.split("## Quick start")[1].split("<!-- release downloads -->")[0])
    print("ok complete release and repeat run")

    pending = render(result, *fixture())
    assert pending.count("Not available yet") == 2 and "-macOS-" not in pending
    partial, partial_sums = fixture([MACS[0], MACS[-1]])
    partial_text = render(pending, full, partial_sums)
    assert partial_text == render(pending, partial, sums)
    assert "[DMG][arm-dmg]" in partial_text and "[ZIP][intel-zip]" in partial_text
    assert "intel-dmg" not in partial_text and "arm-zip" not in partial_text
    assert render(partial_text, full, sums) == result
    print("ok delayed Mac uploads and checksums in either order")

    rejected(dict(full, draft=True), sums, "stable")
    rejected(dict(full, prerelease=True), sums, "stable")
    rejected(dict(full, tag_name="v0.0.1"), sums, "downgrade", result)
    rejected(full, "", "Missing upload")
    rejected(full, sums.replace(DIGEST, "b" * 64), "Checksum mismatch")
    rejected(full, sums, "Expected one", ORIGINAL.replace("<!-- release downloads -->", ""))
    for field, value in [("browser_download_url", "https://example.invalid/file"),
                         ("size", 0), ("state", "starter")]:
        release, checksums = fixture()
        release["assets"][0][field] = value
        rejected(release, checksums, "Missing upload")


if __name__ == "__main__":
    main()
