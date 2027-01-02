"""Offline installation checks with tiny synthetic binary fixtures."""
import tempfile
from pathlib import Path
from unittest.mock import patch

import browser_health as health


def binary(path, prefix=b"demo"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(prefix + bytes(65536))
    path.chmod(0o700)
    return path


def test_packaged_files_and_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "playwright-chromium"
        chrome = binary(root / "chrome", b"\x7fELF")
        fallback = binary(Path(tmp) / "fallback")
        for name in ("icudtl.dat", "resources.pak", "locales/en-US.pak"):
            binary(root / name)
        assert not health.bundle_problems(root, "linux")
        chrome.write_bytes(b"broken")
        with patch.object(health, "bundle_root", return_value=root), patch.object(health.sys, "platform", "linux"):
            found, issues = health.checked_browsers([str(chrome), str(fallback)])
            assert found == [str(fallback)] and issues == ["chrome"]
            assert "Reinstall" in health.report(found, issues)
        binary(root / "chrome.exe", b"MZ")
        assert health.bundle_problems(root, "win32") == ["chrome.dll"]
        binary(root / "chrome.dll", b"MZ")
        assert not health.bundle_problems(root, "win32")
        (root / "resources.pak").write_bytes(b"")
        assert health.bundle_problems(root, "win32") == ["resources.pak"]


def test_mac_app_resources():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        contents = root / "Example.app/Contents"
        binary(contents / "MacOS/Example", b"\xcf\xfa\xed\xfe")
        resources = contents / "Frameworks/Example.framework/Resources"
        binary(resources / "resources.pak")
        assert health.bundle_problems(root, "darwin") == ["icudtl.dat"]
        binary(resources / "icudtl.dat")
        assert health.bundle_problems(root, "darwin") == []


def test_startup_and_recheck():
    from test_queue_filters_ui import app, window
    with patch.object(app, "browser_status", return_value=([], ["chrome"])):
        win = window()
        assert not win.browser_warning.isHidden()
        with patch.object(app.QMessageBox, "information") as info:
            win.browser_warning.click()
            assert "Reinstall" in info.call_args.args[-1]
    with patch.object(app, "browser_status", return_value=(["/test/browser"], [])):
        win.refresh_browser_health()
        assert win.browser_warning.isHidden()


if __name__ == "__main__":
    for test in (test_packaged_files_and_fallback, test_mac_app_resources, test_startup_and_recheck):
        test()
        print("ok", test.__name__)
