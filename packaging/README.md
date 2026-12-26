# Packaging

Everything is built by GitHub Actions — maintainers never compile packages by
hand.

## Release assets

`.github/workflows/release.yml` builds these on `v*` tags and on manual
dispatch (a tag creates the GitHub release). The macOS artifacts are built by
`.github/workflows/macos.yml`, which is manual-only and disabled unless the
repository variable `MACOS_ENABLED` is set to `true`, because hosted macOS
runners are capacity-constrained:

| Asset | Description |
|---|---|
| `PlatinumSpoon-<ver>-source.tar.gz` | source tarball of the release commit |
| `PlatinumSpoon-<ver>-linux-x86_64.tar.gz` | portable bundle: PyInstaller app + Playwright Chromium + static 7-Zip + desktop file, icon and license |
| `PlatinumSpoon-<ver>-x86_64.AppImage` | single-file AppImage built from that bundle |
| `PlatinumSpoon-<ver>-x86_64.flatpak` | Flatpak bundle (requires `org.kde.Platform//6.12`) |
| `PlatinumSpoon-<ver>-windows-x86_64.zip` | portable Windows build with Chromium and 7-Zip |
| `PlatinumSpoon-<ver>-macOS-x86_64.dmg` | macOS disk image with the `.app` (Chromium + 7-Zip bundled; runs on Apple Silicon via Rosetta 2) — when the manual macOS workflow is enabled |
| `PlatinumSpoon-<ver>-macOS-x86_64.zip` | zipped `.app` — when the manual macOS workflow is enabled |
| `SHA256SUMS` | checksums for all release assets |

The version comes from `CURRENT_VERSION` in `platinumspoon.py`; the tag (if
any) must be `v<version>` or start with `v<version>-` (pre-release suffix).
`scripts/check_versions.py` verifies the version sources and
`scripts/release_notes.py` renders the release notes from `CHANGELOG.md`.

On a `v*` tag the workflow also publishes `platinumspoon-bin` to the AUR when
`vars.AUR_ENABLED == 'true'`. `platinumspoon-git` is published by
`.github/workflows/aur-git.yml` on pushes to `main` under the same variable.

### AUR setup

Add the same repository configuration used by the ATK Control repository:

- variable `AUR_ENABLED=true`
- secrets `AUR_USERNAME`, `AUR_EMAIL`, `AUR_SSH_PRIVATE_KEY`

The public key registered on your AUR account must match the private key. Use
an unencrypted key (or one without a passphrase): the deploy action cannot
prompt for a passphrase.

```sh
gh variable set AUR_ENABLED -R NasirA1991/PlatinumSpoon --body true
gh secret set AUR_USERNAME -R NasirA1991/PlatinumSpoon --body 'nasir91'
gh secret set AUR_EMAIL -R NasirA1991/PlatinumSpoon --body 'you@example.com'
gh secret set AUR_SSH_PRIVATE_KEY -R NasirA1991/PlatinumSpoon < ~/.ssh/aur_platinumspoon
```

After the key is accepted by AUR, publish the packages:

```sh
gh workflow run release.yml -R NasirA1991/PlatinumSpoon --ref v1.7.1
gh workflow run aur-git.yml -R NasirA1991/PlatinumSpoon --ref main
```

Without the variable both AUR jobs are skipped.

## Local builds (development only)

Prerequisites: Python with `requirements.txt`, `pyinstaller` and `playwright`
installed, and `python -m playwright install chromium` already run.

```sh
python -m pip install -r requirements.txt pyinstaller playwright
python -m playwright install chromium

# Linux bundle -> dist/PlatinumSpoon-<ver>-linux-x86_64.tar.gz
./packaging/linux/build-bundle.sh 1.7.1 dist

# AppImage (extracts the bundle above)
./packaging/appimage/build.sh 1.7.1 dist

# Flatpak (needs flatpak + org.kde.Platform/Sdk 6.12)
mkdir -p packaging/flatpak/bundle
tar -xzf dist/PlatinumSpoon-1.7.1-linux-x86_64.tar.gz \
  -C packaging/flatpak/bundle --strip-components=1
./packaging/flatpak/build.sh 1.7.1 dist

# macOS app + dmg (run on macOS)
./packaging/macos/build-app.sh 1.7.1 dist

# Windows (run on Windows from the repo root; or use build_exe.bat)
python -m pip install -r requirements.txt pyinstaller playwright
python -m playwright install chromium
pyinstaller --noconfirm --clean --noconsole --onedir --icon="PlatinumSpoon.ico" ^
  --add-binary "7z.exe;." --add-binary "7z.dll;." ^
  --add-data "PlatinumSpoon.ico;." --add-data "PlatinumSpoon.png;." ^
  --add-data "theme_assets;theme_assets" --add-data "CHANGELOG.md;." ^
  --copy-metadata "curl_cffi" ^
  --name "PlatinumSpoon" platinumspoon.py
# then copy Playwright Chromium into dist\PlatinumSpoon\playwright-chromium
```

The version argument must match `CURRENT_VERSION` in `platinumspoon.py`.

## Screenshots

```sh
python scripts/generate_screenshots.py
```

renders `assets/screenshot1.png` … `assets/screenshot3.png` from the real UI
using Qt's offscreen platform and demo data. It needs the normal runtime
dependencies (PyQt6).
