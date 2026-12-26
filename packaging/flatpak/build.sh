#!/usr/bin/env bash
# Build the SilverSpoon Flatpak bundle.
#   ./packaging/flatpak/build.sh VERSION [OUTDIR]
# Requires flatpak + flatpak-builder plus org.kde.Platform/Sdk 6.12, and an
# extracted bundle in packaging/flatpak/bundle/ (see packaging/README.md).
set -euo pipefail

version="${1:?usage: build.sh <version> [output-dir]}"
version="${version#v}"
out="${2:-dist}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

declared="$(sed -n 's/^CURRENT_VERSION = "v\([^"]*\)"/\1/p' pyqt_downloader.py)"
if [ "$version" != "$declared" ]; then
    echo "build.sh: version $version does not match CURRENT_VERSION in pyqt_downloader.py ($declared)" >&2
    exit 1
fi
if [ ! -x packaging/flatpak/bundle/SilverSpoon/SilverSpoon ]; then
    echo "build.sh: packaging/flatpak/bundle is missing; extract SilverSpoon-${version}-linux-x86_64.tar.gz into it first" >&2
    exit 1
fi
mkdir -p "$out"

rm -rf flatpak-build flatpak-repo
flatpak-builder --force-clean --disable-rofiles-fuse \
    --repo=flatpak-repo flatpak-build \
    packaging/flatpak/io.github.billysams21.SilverSpoon.yml
flatpak build-bundle flatpak-repo \
    "$out/SilverSpoon-${version}-x86_64.flatpak" \
    io.github.billysams21.SilverSpoon
echo "built $out/SilverSpoon-${version}-x86_64.flatpak"
