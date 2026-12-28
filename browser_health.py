"""Read-only startup checks for the packaged Chromium runtime."""
import os
from pathlib import Path
import sys


def bundle_root():
    executable = sys.executable if getattr(sys, "frozen", False) else __file__
    return Path(executable).absolute().parent / "playwright-chromium"


def _valid(path, minimum, signatures=()):
    try:
        if not path.is_file() or path.stat().st_size < minimum:
            return False
        with path.open("rb") as stream:
            header = stream.read(16)
        return bool(header.strip(b"\0")) and (not signatures or header.startswith(signatures))
    except OSError:
        return False


def bundle_problems(root, platform):
    """Identify missing, unreadable or obviously truncated components."""
    root = Path(root)
    if platform == "darwin":
        binaries = list(root.glob("*.app/Contents/MacOS/*"))
        magic = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
        if not any(_valid(p, 4096, magic) and os.access(p, os.X_OK) for p in binaries):
            return ["Chromium app executable"]
        resources = list(root.glob("*.app/Contents/Frameworks/*.framework/Resources"))
        if not resources:
            resources = list(root.glob("*.app/Contents/Frameworks/*.framework/Versions/*/Resources"))
        return [name for name in ("icudtl.dat", "resources.pak")
                if not any(_valid(folder / name, 4096) for folder in resources)]
    windows = platform == "win32"
    exe = root / ("chrome.exe" if windows else "chrome")
    problems = []
    if not _valid(exe, 65536, (b"MZ" if windows else b"\x7fELF",)) or not os.access(exe, os.X_OK):
        problems.append(exe.name)
    if windows and not _valid(root / "chrome.dll", 65536, (b"MZ",)):
        problems.append("chrome.dll")
    for name in ("icudtl.dat", "resources.pak"):
        if not _valid(root / name, 4096):
            problems.append(name)
    if not any(_valid(path, 1024) for path in (root / "locales").glob("*.pak")):
        problems.append("language resources")
    return problems


def checked_browsers(candidates):
    root = bundle_root()
    packaged = getattr(sys, "frozen", False) or root.exists()
    problems = bundle_problems(root, sys.platform) if packaged else []
    usable = []
    for path in candidates:
        if problems and root in Path(path).absolute().parents:
            continue
        if os.access(path, os.X_OK):
            usable.append(path)
    return usable, problems


def report(candidates, problems):
    if problems:
        message = "Bundled Chromium has missing or damaged components (" + ", ".join(problems) + ")."
        if candidates:
            message += " A fallback browser is available."
        return message + ("\n\nReinstall PlatinumSpoon using your package manager or download "
                          "and extract the complete package for your system. Keep the "
                          "playwright-chromium folder with the app, then restart.")
    if not candidates:
        return ("No compatible browser was found. Install Chrome, Chromium, Brave or Edge, "
                "then restart PlatinumSpoon. For a source install, you can also run "
                "python -m playwright install chromium.")
    return ("Browser files are available. The first browser PlatinumSpoon will try is "
            + Path(candidates[0]).name + ".\n\nThis checks local files and permissions. "
            "It does not test a file host or a CAPTCHA.")
