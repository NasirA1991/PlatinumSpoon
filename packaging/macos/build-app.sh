#!/usr/bin/env bash
# Build the macOS .app and .dmg from a PyInstaller onedir build.
#   ./packaging/macos/build-app.sh VERSION [OUTDIR]
#
# Prerequisites: macOS runner with Python, requirements.txt, pyinstaller and
# playwright installed, and `python -m playwright install chromium` already run
# (the release workflow does all of this on the runner).
set -euo pipefail

version="${1:?usage: build-app.sh <version> [output-dir]}"
version="${version#v}"
out="${2:-dist}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "build-app.sh: must run on macOS" >&2
    exit 1
fi

declared="$(sed -n 's/^CURRENT_VERSION = "v\([^"]*\)"/\1/p' platinumspoon.py)"
if [ "$version" != "$declared" ]; then
    echo "build-app.sh: version $version does not match CURRENT_VERSION in platinumspoon.py ($declared)" >&2
    exit 1
fi
mkdir -p "$out"
out="$(cd "$out" && pwd)"

work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

arch="$(uname -m)"
case "$arch" in
    arm64)
        seven_archive="7z2606-mac.tar.xz"
        seven_sha="b6f17920b4240940461dac8ef4009891881ac44d2a5ead625ede2ec8472185dd"
        macos_arch="arm64"
        ;;
    x86_64)
        seven_archive="7z2606-mac-x64.tar.xz"
        seven_sha="3af68b124052da7fc2a246c96b0bea6a68bfee389baa788f4cead1a133445586"
        macos_arch="x86_64"
        ;;
    *)
        echo "build-app.sh: unsupported architecture $arch" >&2
        exit 1
        ;;
esac

# Static 7-Zip: lets the packaged app extract archives without a system 7z.
curl -fsSL --retry 2 \
    "https://github.com/ip7z/7zip/releases/download/26.06/$seven_archive" \
    -o "$work/$seven_archive"
printf '%s  %s\n' "$seven_sha" "$work/$seven_archive" | shasum -a 256 -c -
tar -xJf "$work/$seven_archive" -C "$work" 7zz
chmod +x "$work/7zz"

pyinstaller --noconfirm --clean --windowed --onedir \
    --name "PlatinumSpoon" \
    --icon "$root/PlatinumSpoon.icns" \
    --osx-bundle-identifier "io.github.NasirA1991.PlatinumSpoon" \
    --distpath "$out" --workpath "$work/pyinstaller-build" --specpath "$work" \
    --add-data "$root/PlatinumSpoon.ico:." --add-data "$root/PlatinumSpoon.png:." \
    --add-data "$root/theme_assets:theme_assets" \
    --add-data "$root/CHANGELOG.md:." \
    --add-binary "$work/7zz:." \
    --copy-metadata "curl_cffi" \
    --exclude-module "cv2" --exclude-module "numpy" \
    --exclude-module "matplotlib" --exclude-module "scipy" \
    --exclude-module "pandas" --exclude-module "torch" \
    --exclude-module "torchvision" --exclude-module "IPython" \
    --exclude-module "PIL" --exclude-module "Pillow" \
    --exclude-module "tkinter" --exclude-module "unittest" \
    --exclude-module "pytest" --exclude-module "PyQt6.QtPdf" \
    "$root/platinumspoon.py"

app="$out/PlatinumSpoon.app"
if [ ! -x "$app/Contents/MacOS/PlatinumSpoon" ]; then
    echo "build-app.sh: PyInstaller did not produce $app" >&2
    exit 1
fi

# Chromium for the Turnstile solver. Copy the whole Google Chrome for Testing /
# Chromium .app bundle where find_browsers() searches on macOS.
chromium_exe="$(python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()')"
if [ ! -x "$chromium_exe" ]; then
    echo "build-app.sh: Playwright Chromium not found ($chromium_exe); run 'python -m playwright install chromium'" >&2
    exit 1
fi
chromium_app="$(python - "$chromium_exe" <<'PY'
import sys
from pathlib import Path
exe = Path(sys.argv[1])
for parent in [exe, *exe.parents]:
    if parent.suffix == ".app":
        print(parent)
        break
PY
)"
if [ -z "$chromium_app" ] || [ ! -d "$chromium_app" ]; then
    echo "build-app.sh: could not find the Chromium .app bundle for $chromium_exe" >&2
    exit 1
fi
browser_dir="$app/Contents/MacOS/playwright-chromium"
mkdir -p "$browser_dir"
rm -rf "$browser_dir/$(basename "$chromium_app")"
# Chrome for Testing can arrive unsigned. Seal nested code before the
# enclosing bundle, preserving a valid vendor signature when present.
browser_copy="$browser_dir/$(basename "$chromium_app")"
ditto "$chromium_app" "$browser_copy"
if ! codesign --verify --deep "$browser_copy" 2>/dev/null; then
    codesign --force --deep --sign - "$browser_copy"
fi
codesign --verify --deep "$browser_copy"
codesign --force --sign - "$app"
codesign --verify "$app"

# Fail loudly instead of shipping an incomplete app.
if ! find "$app" -type d -name 'curl_cffi-*.dist-info' | grep . >/dev/null; then
    echo "build-app.sh: curl_cffi metadata missing from the app bundle" >&2
    exit 1
fi
if ! find "$app" -type f -name 7zz | grep . >/dev/null; then
    echo "build-app.sh: bundled 7zz missing from the app bundle" >&2
    exit 1
fi

# DMG with the usual Applications shortcut, plus a zipped .app for CLI users.
stage="$work/dmg"
mkdir -p "$stage"
cp -R "$app" "$stage/PlatinumSpoon.app"
ln -s /Applications "$stage/Applications"
hdiutil create -volname "PlatinumSpoon" -srcfolder "$stage" -ov -format UDZO \
    "$out/PlatinumSpoon-${version}-macOS-${macos_arch}.dmg"
ditto -c -k --keepParent "$app" "$out/PlatinumSpoon-${version}-macOS-${macos_arch}.zip"
echo "built $out/PlatinumSpoon-${version}-macOS-${macos_arch}.dmg"
echo "built $out/PlatinumSpoon-${version}-macOS-${macos_arch}.zip"
