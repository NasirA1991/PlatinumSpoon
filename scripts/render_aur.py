"""Render one Arch binary package from a release tag and its Linux asset digest."""
from pathlib import Path
import re
import sys

TEMPLATE = Path(__file__).resolve().parents[1] / "packaging/aur/PKGBUILD.in"
STABLE = "platinumspoon-bin"
BETA = "platinumspoon-beta-bin"


def render(repo, tag, version, digest):
    match = re.fullmatch(r"v([0-9]+\.[0-9]+\.[0-9]+)(?:-(beta|rc)\.?([0-9]+))?", tag)
    if not match or match[1] != version:
        raise ValueError("Expected a matching stable, beta or RC tag")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid GitHub repository")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid Linux bundle SHA-256")

    # Arch orders 1.9.0beta1 < 1.9.0rc1 < 1.9.0. The archive uses 1.9.0.
    preview = bool(match[2])
    fields = {
        "REPO": repo, "TAG": tag, "VERSION": version, "SHA256": digest,
        "PKGNAME": BETA if preview else STABLE,
        "OTHER": STABLE if preview else BETA,
        "CHANNEL": "beta binary" if preview else "binary release",
        "PKGVER": version + (match[2] + match[3] if preview else ""),
    }
    text = TEMPLATE.read_text(encoding="utf-8")
    for key, value in fields.items():
        text = text.replace(f"@{key}@", value)
    return fields["PKGNAME"], text


if __name__ == "__main__":
    name, recipe = render(*sys.argv[1:])
    folder = TEMPLATE.parent / name
    folder.mkdir(exist_ok=True)
    (folder / "PKGBUILD").write_text(recipe, encoding="utf-8")
    print(name)
