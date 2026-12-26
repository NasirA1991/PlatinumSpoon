#!/usr/bin/env bash
# Build the SilverSpoon AppImage from the Linux bundle tarball.
#   ./packaging/appimage/build.sh VERSION [OUTDIR]
# Expects OUTDIR/SilverSpoon-VERSION-linux-x86_64.tar.gz (built by
# packaging/linux/build-bundle.sh) and downloads pinned appimagetool/runtime.
set -euo pipefail

version="${1:?usage: build.sh <version> [output-dir]}"
version="${version#v}"
out="${2:-dist}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

tarball="$out/SilverSpoon-${version}-linux-x86_64.tar.gz"
if [ ! -f "$tarball" ]; then
    echo "build.sh: $tarball not found; run packaging/linux/build-bundle.sh first" >&2
    exit 1
fi
mkdir -p "$out"

work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
tar -xzf "$tarball" -C "$work"
bundle="$work/SilverSpoon-${version}-linux-x86_64"
if [ ! -x "$bundle/SilverSpoon/SilverSpoon" ]; then
    echo "build.sh: incomplete bundle in $tarball" >&2
    exit 1
fi

appdir="$work/AppDir"
mkdir -p "$appdir/usr/bin" "$appdir/usr/share/applications" \
    "$appdir/usr/share/icons/hicolor/1024x1024/apps" \
    "$appdir/usr/share/metainfo" "$appdir/usr/share/licenses/silverspoon"
cp -a "$bundle/SilverSpoon/." "$appdir/usr/bin/"
ln -s SilverSpoon "$appdir/usr/bin/silverspoon"
install -Dm755 packaging/appimage/AppRun "$appdir/AppRun"
install -Dm644 "$bundle/io.github.billysams21.SilverSpoon.desktop" \
    "$appdir/io.github.billysams21.SilverSpoon.desktop"
install -Dm644 "$bundle/io.github.billysams21.SilverSpoon.desktop" \
    "$appdir/usr/share/applications/io.github.billysams21.SilverSpoon.desktop"
install -Dm644 "$bundle/io.github.billysams21.SilverSpoon.png" \
    "$appdir/io.github.billysams21.SilverSpoon.png"
install -Dm644 "$bundle/io.github.billysams21.SilverSpoon.png" \
    "$appdir/usr/share/icons/hicolor/1024x1024/apps/io.github.billysams21.SilverSpoon.png"
install -Dm644 "$bundle/io.github.billysams21.SilverSpoon.metainfo.xml" \
    "$appdir/usr/share/metainfo/io.github.billysams21.SilverSpoon.metainfo.xml"
install -Dm644 "$bundle/LICENSE" "$appdir/usr/share/licenses/silverspoon/LICENSE"
chmod -R a+rX "$appdir"

tool="${APPIMAGETOOL:-$work/appimagetool-1.9.1-x86_64.AppImage}"
if [[ -z "${APPIMAGETOOL:-}" ]]; then
    tool_version="1.9.1"
    sha256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
    curl -fsSL --retry 2 \
        "https://github.com/AppImage/appimagetool/releases/download/${tool_version}/appimagetool-x86_64.AppImage" \
        -o "$tool"
    printf '%s  %s\n' "$sha256" "$tool" | sha256sum -c -
    chmod +x "$tool"
fi

runtime="${APPIMAGE_RUNTIME_FILE:-$work/appimage-runtime-20251108-x86_64}"
if [[ -z "${APPIMAGE_RUNTIME_FILE:-}" ]]; then
    runtime_sha256="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"
    curl -fsSL --retry 2 \
        "https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64" \
        -o "$runtime"
    printf '%s  %s\n' "$runtime_sha256" "$runtime" | sha256sum -c -
fi

ARCH=x86_64 "$tool" --appimage-extract-and-run \
    --runtime-file "$runtime" "$appdir" \
    "$out/SilverSpoon-${version}-x86_64.AppImage"
echo "built $out/SilverSpoon-${version}-x86_64.AppImage"
