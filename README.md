# PlatinumSpoon

**A community-maintained fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon)** — a browser-assisted bulk downloader for file hosts used by FitGirl Repacks, SteamRIP and similar sites.

Paste a batch of links and PlatinumSpoon gets past each host's Cloudflare check or countdown, resolves the real download links, and downloads everything in parallel with pause, resume, scheduling and automatic extraction. Ordinary `http(s)` links can be queued alongside host links.

![PlatinumSpoon main window](assets/screenshot1.png)

## Why a fork?

SilverSpoon's last release was v1.6.0 in October 2026. PlatinumSpoon keeps the project moving:

- merges the useful community pull requests from upstream,
- carries download-integrity fixes (resume offsets, final-size checks),
- adds quality-of-life features (DLC import, extra themes, direct-link copying, more Linux/macOS browser detection),
- ships ready-to-install packages for **Linux, Windows and macOS**, built by GitHub Actions from every release tag.

Huge thanks to [billysams21](https://github.com/billysams21) and all upstream contributors. See [Credits](#credits) for the people whose work made this fork possible.

## Supported hosts

| Host | How links are resolved |
|---|---|
| `fuckingfast.co` | Built-in Cloudflare Turnstile solver (hidden Chromium browser), click-based DOWNLOAD flow |
| `datanodes.to` | Built-in solver, including DataNodes' two-step download page and countdown |
| `bzzhr.to` | Built-in solver for the site's Cloudflare check; the file then downloads with multiple connections |
| `filekeeper.net` | Plain HTTP: waits out the countdown and requests the link, no browser needed |
| Any other `http(s)` link | Downloaded directly, with multiple connections when the server allows it |

## Features

**Downloading**
* **Multi-Connection Downloads:** Direct links download over several parallel connections (default 4, `File -> Settings -> Connections per Download`; 1 turns it off). Each part is written straight into one file, and progress is saved beside it so pause and app restarts resume where every part stopped. Hosts that refuse extra connections are handled by carrying on with fewer.
* **Concurrent Queue:** Downloads several files at once (default 3, customizable in Settings) with a live global speed graph and per-file and per-batch ETAs.
* **Pause, Resume & Retry:** Pause anytime, recover from network drops, or retry failed links; resumes use HTTP `Range` requests. Optional auto-retry (up to 3 times).
* **Bandwidth Limiter:** A global speed limit in Settings reserves bandwidth for other apps.
* **Verified Downloads:** Resume offsets and final file sizes are checked; truncated or duplicate-appended downloads are no longer marked Completed. Corrupt partial files are removed so the next attempt starts clean.
* **Real File Names:** Links without a file name (such as `bzzhr.to/<id>`) use the name the server sends.
* **Copy Direct Links:** Right-click a task → **Copy Direct Link**, or press **Copy Links** to copy every resolved direct URL (one per line) for JDownloader2 or another downloader.

**Cloudflare & CAPTCHAs**
* **Background Solver:** A Chromium browser (via `nodriver`) passes Cloudflare Turnstile checks automatically. It runs off-screen, so no window pops up for every link.
* **Pops Up Only When Needed:** If a check wants a human click ("Verify you are human"), the browser window comes to the front, the task shows **Waiting for you to solve CAPTCHA**, and you get extra time to complete it; it hides again afterwards. `File -> Settings -> Show the CAPTCHA browser window` keeps it visible.
* **Self-Healing:** A failed resolution closes the browser instead of reusing a broken one, stale browser profile locks are cleared, and browser starts are retried.
* **Clean, Retried Starts:** Stray browser processes are cleaned up after a failed start and stale profile locks are cleared, so the solver relaunches reliably.

**Extraction**
* **Auto-Extract:** Tick **Auto-Extract** and each finished batch is extracted with the bundled 7-Zip on Windows, Linux and macOS packages, or a system `7z`/`7zz` when running from source.
* **Progress & Cancel:** A progress bar shows extraction progress for each task and batch; **Cancel** stops it, and **Extract Now** resumes later.
* **Skips Finished Work:** Auto-extract skips batches whose files are already on disk with the right sizes, and **Extract Now** asks before overwriting an extracted batch.

**Queue & Workflow**
* **Grouped Batch Folders:** Downloads are grouped into collapsible batch folders with aggregated progress, speed and ETA. A folder name is suggested so main parts and optional files land together.
* **Added Column & Size Units:** The queue shows when a batch was added, sortable from the header. Right-click the header to switch Size units between Auto/KB/MB/GB/TB.
* **Smart Clipboard & Import:** Paste text or rich HTML (e.g. a copied table) and PlatinumSpoon extracts the links, import a `.txt` list, or drop any link file (JDownloader `.dlc`, `.txt`, `.html`, `.json`, `.csv`, `.url`, ...) onto the window and PlatinumSpoon detects the format and queues the links. A DLC needs internet to fetch its decryption key. `File -> Import DLC Container...` is also available.
* **Download Scheduler:** Download automatically during an off-peak window (weekly or one-off), with optional Windows wake timers and sleep prevention.
* **Persistent History & Settings:** Your queue, progress, folders and preferences survive restarts. Existing SilverSpoon settings/history are copied over on first launch.
* **Single Instance:** Only one copy runs at a time, so two windows can't corrupt the shared queue.
* **Auto-Updater (Windows):** New releases are added to your download queue; when one finishes, choose **Install now** or **Install on next open**.
* **Diagnostics & Shortcuts:** Error tooltips, **Copy Error Details**, right-click actions (Extract Now, Open Folder, Copy Direct Link, Retry, Force Redownload, scheduling) and keyboard shortcuts (`Space` to pause/resume, `Delete` to remove).

**Appearance**
* **Five Themes:** Dark, Light, Navy, Coffee and Plum.
* **Resizable Live Status:** Drag the splitter to widen the live speed graph; it now keeps about 60 seconds of history.

## Install

Ready-made builds are attached to every [release](https://github.com/NasirA1991/PlatinumSpoon/releases), built on GitHub Actions. Version numbers below are examples for v1.7.0.

### Linux

| Package | Command / usage |
|---|---|
| **AppImage** (`PlatinumSpoon-1.7.0-x86_64.AppImage`) | `chmod +x PlatinumSpoon-1.7.0-x86_64.AppImage && ./PlatinumSpoon-1.7.0-x86_64.AppImage` |
| **Flatpak** (`PlatinumSpoon-1.7.0-x86_64.flatpak`) | `flatpak install ./PlatinumSpoon-1.7.0-x86_64.flatpak` (needs the Flathub remote and `org.kde.Platform//6.12`) |
| **Portable tarball** (`PlatinumSpoon-1.7.0-linux-x86_64.tar.gz`) | Extract and run `PlatinumSpoon/PlatinumSpoon` |
| **AUR** | `paru -S platinumspoon-bin` (release build) or `paru -S platinumspoon-git` (tracks `main`) |

The bundles include Python, PyQt6, curl_cffi, nodriver, cryptography, Playwright's Chromium and a static 7-Zip, so no system Python or browser is needed. A desktop environment with the usual X11/Wayland libraries is assumed (PyQt6 xcb/wayland plugins).

### Windows

Download `PlatinumSpoon-1.7.0-windows-x86_64.zip`, extract it, and run `PlatinumSpoon.exe`. Chromium and 7-Zip are included. The built-in Windows updater checks this repository's releases and downloads the Windows zip.

### macOS

Download `PlatinumSpoon-1.7.0-macOS-x86_64.dmg` (works on Intel Macs and on Apple Silicon through Rosetta 2), open it and drag PlatinumSpoon to Applications. A zipped `.app` is also attached.

The build is not Apple-notarised, so Gatekeeper may object on first launch. Right-click the app → **Open**, or run:

```sh
xattr -dr com.apple.quarantine /Applications/PlatinumSpoon.app
```

Chromium and 7-Zip are bundled; the CAPTCHA solver works on macOS as well.

### From source

Requirements: Python 3.10+, the packages in `requirements.txt`, and (for the CAPTCHA-hosted links) a Chromium-based browser. Releases bundle Chromium and 7-Zip; when running from source, install Playwright's Chromium or use a system Chrome/Chromium/Edge/Brave, and install `7zip`/`p7zip` on Linux, `brew install sevenzip` on macOS or use the bundled Windows `7z.exe`.

```sh
git clone https://github.com/NasirA1991/PlatinumSpoon.git
cd PlatinumSpoon
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m playwright install chromium   # optional if you already have a Chromium browser
python platinumspoon.py
```

## Usage

Launch the graphical interface (`python platinumspoon.py`, or the installed `PlatinumSpoon.exe` / `platinumspoon` command):

![App Screenshot 1](assets/screenshot1.png)

1. Click **Browse** to select your base save directory (or set a default in `File -> Settings`).
2. Copy the links you want to download from the game page (FuckingFast, DataNodes, FileKeeper, BZZHR on SteamRIP, or any direct link).
3. Paste your links into the top text box (one per line) or use `File -> Import Links from File...` / drag a `.dlc`, `.txt` or `.html` file onto the window. **Paste Clipboard** also extracts URLs from rich HTML.
![App Screenshot 2](assets/screenshot2.png)
4. Click **Add to Queue** and confirm the batch folder name, so all main and optional files go to the same place.
5. Click **Select All** (or tick individual boxes) for the files you want to download.
6. (Optional) Tick **Auto-Extract** to extract each batch automatically once all its parts are downloaded.
7. Click **Start / Resume** to begin downloading.
![App Screenshot 3](assets/screenshot3.png)
8. Use **Pause**, **Cancel** and **Start / Resume** to manage selected downloads at any time. If the CAPTCHA browser pops up, complete the check and the download continues.

### Useful settings (`File -> Settings`)

* **Max Concurrent Downloads**: how many files download at once.
* **Connections per Download**: parallel connections per file for direct links (1 = off).
* **Global Bandwidth Limit**: total speed cap.
* **CAPTCHA Solve Timeout** and **Show the CAPTCHA browser window**: how long the solver waits on its own, and whether its window stays visible.
* **Extract after download by default** and **Automatically retry failed downloads**.
* **Application Theme**: Dark, Light, Navy, Coffee or Plum.

### Download scheduler

Queue your links, then let PlatinumSpoon download them automatically during a chosen window (e.g. off-peak hours):

1. Add and select your links as usual, but leave them **paused/queued** (don't press Start).
2. Open `File -> Download Scheduler` (or right-click one or more downloads and choose **Schedule download at specific interval** to schedule only those).
3. Set the **Start** and **End** times using the hour / minute / AM–PM dropdowns. If the end is earlier than the start, the window crosses midnight (e.g. `11:00 PM`–`5:00 AM`).
4. Choose **Repeat weekly** (and pick the active days) or **Run once** on a specific date.
5. *(Optional, Windows)* Tick **Wake the computer to run downloads** to register a Windows wake timer that powers the PC on and launches PlatinumSpoon when the window starts. Leave **Keep the computer awake** on so it doesn't sleep mid-download.
6. Click **Add Schedule**. When the window opens, PlatinumSpoon verifies your connection and starts the scheduled downloads; when it closes, it pauses them and shows a summary (also saved to `~/.platinumspoon_offpeak_report.jsonl`).

> **Note:** The wake timer is Windows-only. On Linux/macOS the app still auto-starts and keeps the display awake while it is running, but it cannot power the machine on from a fully off state. If PlatinumSpoon is already open when the wake timer fires, the new launch exits quietly and the running window handles the schedule.

### Using the CLI

For servers or automation:

1. Put your links into `link.txt` (one per line).
2. Run the script:

   ```sh
   python downloader.py link.txt
   ```

*(Files are downloaded to the current working directory. The CLI handles the browser-solved hosts: FuckingFast, DataNodes and BZZHR. FileKeeper, plain direct links, multi-connection downloads and extraction are GUI-only.)*

## Building and releasing

Everything is built on GitHub Actions, so maintainers only touch code, docs and version numbers.

* **`CI`** (`.github/workflows/ci.yml`) runs on every push and pull request: compiles everything and runs the headless test suite.
* **`Release`** (`.github/workflows/release.yml`) runs on `v*` tags and by `workflow_dispatch`. It:
  * checks the tag/version against all version sources,
  * runs the test suite,
  * builds the source tarball, Linux bundle/AppImage/Flatpak and the Windows portable zip,
  * smoke-tests every Linux/macOS artifact,
  * attaches `SHA256SUMS` and generates release notes from the matching `CHANGELOG.md` section.
  Pushing a `v*` tag creates the GitHub release and publishes `platinumspoon-bin` to the AUR (when enabled).
* **`macOS package`** (`.github/workflows/macos.yml`) runs on tags and by manual dispatch; it builds the Intel macOS DMG/zip (works on Apple Silicon via Rosetta 2) and attaches it to the release. It is a separate workflow because GitHub's hosted macOS runners are capacity-constrained and would otherwise block releases.
* **`Publish AUR (git)`** (`.github/workflows/aur-git.yml`) publishes `platinumspoon-git` on every push to `main` (when enabled).

### Release checklist

1. Update `CURRENT_VERSION` in `platinumspoon.py`, the `<release>` in `packaging/linux/io.github.NasirA1991.PlatinumSpoon.metainfo.xml` and the fallback `pkgver` in `packaging/aur/platinumspoon-git/PKGBUILD.in` (verified by `python scripts/check_versions.py`).
2. Add a matching section to `CHANGELOG.md` (checked by `python scripts/release_notes.py <version>`).
3. Commit and push `main`.
4. Push a tag `v<version>`: `git tag v1.7.1 && git push origin v1.7.1`. The Release workflow does the rest.

AUR publishing needs these repository settings (same pattern as the ATK Control repository):

- variable `AUR_ENABLED` = `true`
- secrets `AUR_USERNAME`, `AUR_EMAIL`, `AUR_SSH_PRIVATE_KEY`

AUR package names in use: `platinumspoon-bin` (release tarball) and `platinumspoon-git` (source, tracks `main`).

Local packaging commands (only needed for development) are documented in [packaging/README.md](packaging/README.md). Screenshots can be regenerated with `python scripts/generate_screenshots.py`.

## Credits

- **Upstream:** [SilverSpoon](https://github.com/billysams21/SilverSpoon) by [billysams21](https://github.com/billysams21) — the original app, README, UI and test suite. PlatinumSpoon is based on v1.6.0.
- **Merged upstream pull requests:** [#37](https://github.com/billysams21/SilverSpoon/pull/37) (urYoru), [#39](https://github.com/billysams21/SilverSpoon/pull/39) (Def4ult0), [#52](https://github.com/billysams21/SilverSpoon/pull/52) and [#53](https://github.com/billysams21/SilverSpoon/pull/53) (ash-development), [#54](https://github.com/billysams21/SilverSpoon/pull/54) (AditSoni), [#55](https://github.com/billysams21/SilverSpoon/pull/55) and [#56](https://github.com/billysams21/SilverSpoon/pull/56) (this fork).
- **Fork additions:** solver robustness, stale-profile cleanup and direct-link copying ideas from [LordRifqi15/SilverSpoon](https://github.com/LordRifqi15/SilverSpoon); extra themes (Navy/Coffee/Plum) from [srmtjpg/SilverSpoon-Enhanced](https://github.com/srmtjpg/SilverSpoon-Enhanced).
- Other community forks ([Churma16/SilverSpoon-Reforged](https://github.com/Churma16/SilverSpoon-Reforged), [veritasfidei/BrassFork](https://github.com/veritasfidei/BrassFork)) were reviewed for ideas; their larger architectural changes and BitTorrent features are not part of this fork.

## Changelog

Detailed release notes and history of changes can be found in the [CHANGELOG.md](CHANGELOG.md) file.

## Disclaimer

This tool is provided for educational and automation purposes only. The authors are not responsible for the content downloaded using this tool. Please respect the terms of service of the file-hosting providers.
