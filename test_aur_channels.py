"""Offline checks for the Arch release channels and the shared Linux archive."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from scripts.render_aur import BETA, STABLE, render

DIGEST = "a" * 64
REPO = "example/PlatinumSpoon"


def test_binary_channels():
    for suffix, version, name, other in (
        ("", "1.9.0", STABLE, BETA),
        ("-beta1", "1.9.0beta1", BETA, STABLE),
        ("-rc1", "1.9.0rc1", BETA, STABLE),
        ("-rc.2", "1.9.0rc2", BETA, STABLE),
    ):
        tag = "v1.9.0" + suffix
        package, text = render(REPO, tag, "1.9.0", DIGEST)
        assert package == name and f"pkgname={name}\n" in text
        assert f"pkgver={version}\n" in text
        assert f"conflicts=('platinumspoon' 'platinumspoon-git' '{other}')" in text
        assert f"/releases/download/{tag}/PlatinumSpoon-1.9.0-linux-x86_64.tar.gz" in text
        assert '_bundle="$srcdir/PlatinumSpoon-1.9.0-linux-x86_64"' in text
        assert f"sha256sums=('{DIGEST}')" in text and not re.search(r"@[A-Z]+@", text)
        if shutil.which("makepkg"):
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, "PKGBUILD").write_text(text, encoding="utf-8")
                info = subprocess.check_output(["makepkg", "--printsrcinfo"], cwd=folder, text=True)
                assert f"pkgname = {name}\n" in info and f"pkgver = {version}\n" in info


def test_reject_invalid_release_inputs():
    for tag in ("v1.8.1", "v1.9.0-", "v1.9.0-preview1", "v1.9.0-rc1/other", "v1.9.0\n"):
        try:
            render(REPO, tag, "1.9.0", DIGEST)
        except ValueError:
            continue
        raise AssertionError(tag)
    for repo, digest in ((REPO, "SKIP"), ("example/$(cmd)", DIGEST)):
        try:
            render(repo, "v1.9.0", "1.9.0", digest)
        except ValueError:
            continue
        raise AssertionError("Accepted invalid package metadata")


if __name__ == "__main__":
    for test in (test_binary_channels, test_reject_invalid_release_inputs):
        test()
        print("ok", test.__name__)
