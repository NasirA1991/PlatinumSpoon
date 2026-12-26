#!/usr/bin/env bash
# Build the self-contained Linux bundle used by the tarball, AppImage and
# Flatpak packages: a PyInstaller onedir build plus Playwright's Chromium and
# a static 7-Zip binary.
#
#   ./packaging/linux/build-bundle.sh VERSION [OUTDIR]
#
# Prerequisites: Python with requirements.txt, pyinstaller and playwright
# installed, and `python -m playwright install chromium` already run (the
# release workflow does all of this on the runner).
set -euo pipefail

version="${1:?usage: build-bundle.sh <version> [output-dir]}"
version="${version#v}"
out="${2:-dist}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

declared="$(sed -n 's/^CURRENT_VERSION = "v\([^"]*\)"/\1/p' platinumspoon.py)"
if [ "$version" != "$declared" ]; then
    echo "build-bundle.sh: version $version does not match CURRENT_VERSION in platinumspoon.py ($declared)" >&2
    exit 1
fi
mkdir -p "$out"
out="$(cd "$out" && pwd)"

work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

# Static 7-Zip: lets the packaged app extract archives without a system 7z.
seven_archive="7z2606-linux-x64.tar.xz"
seven_sha="2b539cf067b2ad48e1baa5093dbaa8818b73542d1222a0ffde9dc5f2922ea62e"
curl -fsSL --retry 2 \
    "https://github.com/ip7z/7zip/releases/download/26.06/$seven_archive" \
    -o "$work/$seven_archive"
printf '%s  %s\n' "$seven_sha" "$work/$seven_archive" | sha256sum -c -
tar -xJf "$work/$seven_archive" -C "$work" 7zz
chmod +x "$work/7zz"

pyinstaller --noconfirm --clean --noconsole --onedir \
    --name "PlatinumSpoon" \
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

bundle="$out/PlatinumSpoon"

# Chromium for the Turnstile solver, laid out where find_browsers() looks.
chromium_exe="$(python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()')"
if [ ! -x "$chromium_exe" ]; then
    echo "build-bundle.sh: Playwright Chromium not found ($chromium_exe); run 'python -m playwright install chromium'" >&2
    exit 1
fi
rm -rf "$bundle/playwright-chromium"
mkdir -p "$bundle/playwright-chromium"
cp -a "$(dirname "$chromium_exe")/." "$bundle/playwright-chromium/"
find "$bundle/playwright-chromium/locales" -type f -name '*.pak' \
    ! -name 'en-US.pak' ! -name 'en-GB.pak' -delete
chmod +x "$bundle/PlatinumSpoon" "$bundle/playwright-chromium/chrome"

# Fail loudly instead of shipping an incomplete bundle.
for f in "$bundle/PlatinumSpoon" "$bundle/playwright-chromium/chrome" "$bundle/_internal/7zz"; do
    [ -x "$f" ] || { echo "build-bundle.sh: bundle incomplete: $f missing" >&2; exit 1; }
done
if ! ls -d "$bundle/_internal"/curl_cffi-*.dist-info >/dev/null 2>&1; then
    echo "build-bundle.sh: curl_cffi metadata missing from _internal" >&2
    exit 1
fi

stage="$work/stage/PlatinumSpoon-${version}-linux-x86_64"
mkdir -p "$stage"
cp -a "$bundle" "$stage/PlatinumSpoon"
install -m644 packaging/linux/io.github.NasirA1991.PlatinumSpoon.desktop "$stage/"
install -m644 packaging/linux/io.github.NasirA1991.PlatinumSpoon.metainfo.xml "$stage/"
install -m644 packaging/linux/io.github.NasirA1991.PlatinumSpoon.png "$stage/"
install -m644 LICENSE "$stage/"
tar -C "$work/stage" -czf "$out/PlatinumSpoon-${version}-linux-x86_64.tar.gz" \
    "PlatinumSpoon-${version}-linux-x86_64"
echo "built $out/PlatinumSpoon-${version}-linux-x86_64.tar.gz"
