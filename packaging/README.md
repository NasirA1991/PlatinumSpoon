# Linux packaging

`.github/workflows/release-linux.yml` builds the Linux packages on GitHub
runners, so nothing has to be compiled locally:

| Asset | Description |
|---|---|
| `SilverSpoon-<ver>-source.tar.gz` | source tarball of the release commit |
| `SilverSpoon-<ver>-linux-x86_64.tar.gz` | portable bundle: PyInstaller app + Playwright Chromium + static 7-Zip + desktop file, icon and license |
| `SilverSpoon-<ver>-x86_64.AppImage` | single-file AppImage built from that bundle |
| `SilverSpoon-<ver>-x86_64.flatpak` | Flatpak bundle (requires `org.kde.Platform//6.12`) |
| `SHA256SUMS` | checksums for all release assets |

Pushing a tag `v<version>` (or a fork tag such as `v1.6.0-fork.1`) whose
`v<version>` matches `CURRENT_VERSION` in `pyqt_downloader.py` builds
everything, creates the GitHub release and (when enabled, see below) publishes
the AUR package. `workflow_dispatch` builds the artifacts without creating a
release (the workflow has to exist on the default branch for that trigger).

## AUR

The workflow publishes the binary package `silverspoon-bin` to the AUR (the
names `silverspoon` and `silverspoon-git` already belong to another maintainer
and are not touched). It needs the same repository configuration as the ATK
Control repository:

- variables: `AUR_ENABLED=true`
- secrets: `AUR_USERNAME`, `AUR_EMAIL`, `AUR_SSH_PRIVATE_KEY`

Without `AUR_ENABLED=true` the AUR job is skipped.

## Local build (optional)

```sh
python -m pip install -r requirements.txt pyinstaller playwright
python -m playwright install chromium

# Bundle (PyInstaller + Chromium + 7-Zip) -> dist/SilverSpoon-<ver>-linux-x86_64.tar.gz
./packaging/linux/build-bundle.sh 1.6.0 dist

# AppImage (wraps the bundle)
./packaging/appimage/build.sh 1.6.0 dist

# Flatpak (needs flatpak + org.kde.Platform/Sdk 6.12)
mkdir -p packaging/flatpak/bundle
tar -xzf dist/SilverSpoon-1.6.0-linux-x86_64.tar.gz \
  -C packaging/flatpak/bundle --strip-components=1
./packaging/flatpak/build.sh 1.6.0 dist
```

The version argument must match `CURRENT_VERSION` in `pyqt_downloader.py`.
