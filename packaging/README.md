# Packaging

For installation, see the [user guide](../README.md#install). GitHub Actions builds
release packages. The local commands below are for testing packaging changes.

## Release assets

`.github/workflows/release.yml` builds these on `v*` tags and on manual
dispatch (a tag creates the GitHub release). After the main release
is published, the release workflow calls `macOS package` for Apple Silicon
(`macos-15`) and Intel (`macos-15-intel`). Each read-only build verifies
its DMG and launches the app from its ZIP. A separate job then publishes
that pair immediately, even if the other Mac runner is unavailable.
The upload jobs take turns updating `SHA256SUMS` to preserve both sets of
checksums. Use **Re-run failed jobs** on **Release** to retry a failed build
or upload. Manually dispatching **macOS package** alone builds a test
artifact without publishing it.

A tag such as `v1.9.0-rc1` creates a GitHub prerelease. The app and release
notes show the full tag. Package filenames retain the base version, so keep
preview and stable downloads in separate directories. The README and stable
AUR package stay on the published stable release.

| Asset | Description |
|---|---|
| `PlatinumSpoon-<ver>-source.tar.gz` | source tarball of the release commit |
| `PlatinumSpoon-<ver>-linux-x86_64.tar.gz` | portable bundle: PyInstaller app + Playwright Chromium + static 7-Zip + desktop file, icon and license |
| `PlatinumSpoon-<ver>-x86_64.AppImage` | single-file AppImage built from that bundle |
| `PlatinumSpoon-<ver>-x86_64.flatpak` | Flatpak bundle (requires `org.kde.Platform//6.12`) |
| `PlatinumSpoon-<ver>-windows-x86_64.zip` | portable Windows build with Chromium and 7-Zip |
| `PlatinumSpoon-<ver>-macOS-<arch>.dmg` | macOS disk image with the `.app` (arm64 or x86_64, ad-hoc signed without notarization) |
| `PlatinumSpoon-<ver>-macOS-<arch>.zip` | zipped `.app` |
| `SHA256SUMS` | checksums for the main release workflow assets |

The version comes from `CURRENT_VERSION` in `platinumspoon.py`; the tag (if
any) must be `v<version>` or start with `v<version>-` (pre-release suffix).
`scripts/check_versions.py` verifies the version sources and
`scripts/release_notes.py` renders the release notes from `CHANGELOG.md`.

Once the release succeeds, the AUR job uses its Linux bundle and SHA-256 digest.
Stable tags such as `v1.9.0` publish `platinumspoon-bin`. Tags such as
`v1.9.0-beta1` and `v1.9.0-rc.2` publish `platinumspoon-beta-bin` with
Arch versions `1.9.0beta1` and `1.9.0rc2`. Use increasing preview numbers.
Other suffixes fail the AUR job without changing either channel.
The archive and its inner directory use the base version in both cases.
Both packages share `packaging/aur/PKGBUILD.in` and conflict with each other.

### AUR setup

Configure these GitHub Actions settings for the target repository.

- variable `AUR_ENABLED=true`
- secrets `AUR_USERNAME`, `AUR_EMAIL`, `AUR_SSH_PRIVATE_KEY`

The public key registered on your AUR account must match the private key. Use
an unencrypted key (or one without a passphrase): the deploy action cannot
prompt for a passphrase.

```sh
gh secret set AUR_USERNAME -R NasirA1991/PlatinumSpoon --body 'your-aur-username'
gh secret set AUR_EMAIL -R NasirA1991/PlatinumSpoon --body 'you@example.com'
gh secret set AUR_SSH_PRIVATE_KEY -R NasirA1991/PlatinumSpoon < ~/.ssh/aur_platinumspoon
gh variable set AUR_ENABLED -R NasirA1991/PlatinumSpoon --body true
```

Use the **Release** workflow's **Re-run failed jobs** option to retry a failed
AUR upload. Pushing to `main` does not publish packages. To inspect the
recipe locally, run `python3 scripts/render_aur.py OWNER/REPO TAG BASE_VERSION SHA256`
with the Linux archive digest. Run `makepkg --printsrcinfo` and `makepkg` in the
generated package directory. With `AUR_ENABLED` disabled, the AUR job is skipped.

## Local builds (development only)

Use a fresh checkout and an activated [virtual environment](../CONTRIBUTING.md#run-from-source).
Run from the repository root. The build scripts download additional tools.

```sh
python -m pip install -r requirements.txt pyinstaller playwright
python -m playwright install chromium
python scripts/check_versions.py
```

### Linux

Set the version to match the previous command's output. The AppImage and
Flatpak builds both consume the portable archive. Flatpak also needs
`flatpak-builder`, `org.kde.Platform` and `org.kde.Sdk` 6.12.

```sh
version=1.7.2
./packaging/linux/build-bundle.sh "$version" dist
./packaging/appimage/build.sh "$version" dist

mkdir -p packaging/flatpak/bundle
tar -xzf "dist/PlatinumSpoon-${version}-linux-x86_64.tar.gz" \
  -C packaging/flatpak/bundle --strip-components=1
./packaging/flatpak/build.sh "$version" dist
```

### Windows

Save work and close PlatinumSpoon first. The batch script stops running app
processes. Run `.\build_exe.bat` from PowerShell and check for
`dist\PlatinumSpoon\PlatinumSpoon.exe` and its sibling `playwright-chromium`
folder. Distribute the entire `PlatinumSpoon` directory.

### macOS

On a Mac, run `./packaging/macos/build-app.sh 1.8.0 dist`, replacing the example
version with the one reported by the version check.

## Screenshots

```sh
python scripts/generate_screenshots.py
```

renders `assets/screenshot1.png` … `assets/screenshot3.png` from the real UI
using Qt's offscreen platform and demo data. It needs the normal runtime
dependencies (PyQt6).
