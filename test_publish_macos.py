"""Offline release asset and checksum tests."""
import json
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

from scripts import publish_macos as mac


def fixture(root):
    for arch in ("arm64", "x86_64"):
        for ext in ("zip", "dmg"):
            name = f"PlatinumSpoon-1.2.3-macOS-{arch}.{ext}"
            (root / name).write_bytes(name.encode())


def fake_release(remote, fail=False):
    def gh(command, tag, *args):
        assert tag == "v1.2.3"
        if command == "view":
            return json.dumps({"assets": [{"name": name, "digest": mac.digest(data),
                                           "state": "uploaded"} for name, data in remote.items()]})
        if command == "download":
            return remote["SHA256SUMS"]
        assert command == "upload"
        if "--clobber" in args:
            assert Path(args[0]).name == "SHA256SUMS"
            del remote["SHA256SUMS"]
            if fail:
                raise subprocess.CalledProcessError(1, "gh")
        for arg in args:
            if arg != "--clobber":
                assert Path(arg).name not in remote
                remote[Path(arg).name] = Path(arg).read_bytes()
    return gh


def test_publish_and_retry():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixture(root)
        remote = {"SHA256SUMS": b"a" * 64 + b"  core.zip\n"}
        original = remote["SHA256SUMS"]
        with patch.object(mac, "gh", side_effect=fake_release(remote, fail=True)):
            try:
                mac.publish("v1.2.3", "1.2.3", root, "arm64")
            except subprocess.CalledProcessError:
                assert remote["SHA256SUMS"] == original
            else:
                raise AssertionError("expected upload failure")
        with patch.object(mac, "gh", side_effect=fake_release(remote)):
            mac.publish("v1.2.3", "1.2.3", root, "arm64")
            mac.publish("v1.2.3", "1.2.3", root, "arm64")
            assert len(remote["SHA256SUMS"].splitlines()) == 3
            mac.publish("v1.2.3", "1.2.3", root, "x86_64")
        assert remote["SHA256SUMS"].startswith(original)
        assert len(remote["SHA256SUMS"].splitlines()) == 5
        for path in root.iterdir():
            assert (mac.digest(path.read_bytes())[7:] + "  " + path.name).encode() in remote["SHA256SUMS"]


def test_reject_missing_or_conflicting_packages():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixture(root)
        path = next(root.glob("*arm64.zip"))
        remote = {"SHA256SUMS": b"original", path.name: b"different"}
        with patch.object(mac, "gh", side_effect=fake_release(remote)):
            for tag in ("v1.2.4", "v1.2.3", "v1.2.3"):
                try:
                    mac.publish(tag, "1.2.3", root, "arm64")
                except ValueError:
                    assert len(remote) == 2 and remote["SHA256SUMS"] == b"original"
                else:
                    raise AssertionError("expected validation failure")
                if tag == "v1.2.3":
                    path.unlink(missing_ok=True)


if __name__ == "__main__":
    for test in (test_publish_and_retry, test_reject_missing_or_conflicting_packages):
        test()
        print("ok", test.__name__)
