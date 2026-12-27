"""Append verified Mac downloads to an existing release without replacing packages."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def gh(*args):
    return subprocess.check_output(["gh", "release", *args])


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def assets(tag):
    release = json.loads(gh("view", tag, "--json", "assets"))
    return {a["name"]: a["digest"] for a in release["assets"] if a["state"] == "uploaded"}


def publish(tag, version, directory, arch):
    if arch not in ("arm64", "x86_64"):
        raise ValueError("Unsupported Mac architecture")
    if tag != f"v{version}" and not tag.startswith(f"v{version}-"):
        raise ValueError("Release tag does not match the package version")
    files = [directory / f"PlatinumSpoon-{version}-macOS-{arch}.{ext}"
             for ext in ("dmg", "zip")]
    expected = {}
    for path in files:
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"Missing or invalid package: {path.name}")
        with path.open("rb") as stream:
            expected[path.name] = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()

    original = gh("download", tag, "--pattern", "SHA256SUMS", "--output", "-")
    remote = assets(tag)
    if not original.strip() or remote.get("SHA256SUMS") != digest(original):
        raise ValueError("Cannot verify the existing checksum file")
    for name, checksum in expected.items():
        if name in remote and remote[name] != checksum:
            raise ValueError(f"Refusing to replace an existing package: {name}")
    missing = [str(path) for path in files if path.name not in remote]
    if missing:
        gh("upload", tag, *missing)
    remote = assets(tag)
    if any(remote.get(name) != value for name, value in expected.items()):
        raise ValueError("GitHub package digests do not match the local files")
    if remote.get("SHA256SUMS") != digest(original):
        raise ValueError("Release checksums changed during upload")

    lines = [line for line in original.decode().splitlines()
             if not any(line.endswith(("  " + name, " *" + name)) for name in expected)]
    lines.extend(f"{value.removeprefix('sha256:')}  {name}" for name, value in expected.items())
    updated = ("\n".join(lines) + "\n").encode()
    if updated != original:
        with tempfile.TemporaryDirectory() as temp:
            sums = Path(temp) / "SHA256SUMS"
            sums.write_bytes(updated)
            try:
                gh("upload", tag, str(sums), "--clobber")
            except subprocess.CalledProcessError:
                # gh deletes the original before replacing it. Restore it if absent.
                if "SHA256SUMS" not in assets(tag):
                    sums.write_bytes(original)
                    gh("upload", tag, str(sums))
                raise
        if assets(tag).get("SHA256SUMS") != digest(updated):
            raise ValueError("Could not verify the published checksum file")


if __name__ == "__main__":
    publish(sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4])
