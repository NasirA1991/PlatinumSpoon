# Changelog

All notable changes to this project will be documented in this file.

## [v1.7.0] - 2026-12-26

### Highlights

**PlatinumSpoon** is the new name of this community-maintained fork of SilverSpoon. It is based on upstream v1.6.0 and gathers the community pull requests that made sense, the download-integrity fixes, and cross-platform packages built entirely by GitHub Actions. Existing SilverSpoon settings and history are copied to the new `~/.platinumspoon_*` files on first launch.

### Merged upstream pull requests

* **FuckingFast click-based solving, browser retries and cleanup (#53):** when the host page shows the htmx DOWNLOAD link (no classic Turnstile widget), the solver clicks it, reads the `HX-Redirect` header and never lets the browser download the file. Popup attempts are blocked. A failed browser start is retried up to three times, stray browsers holding the profile are killed, and the unclear "Bundled Playwright Chromium was not found" error was replaced with actionable browser instructions.
* **Newer nodriver compatibility (#54):** `tab.evaluate()` results are unwrapped whether nodriver returns a plain value or a `RemoteObject`, so the URL check and FuckingFast fetch no longer fail with "Tab hijacked" or "Unexpected fetch result type".
* **Linux Brave detection and clearer browser errors (#55):** Arch's `brave-bin` package (and the Brave snap) install `brave`, not `brave-browser`; both names plus the official Brave tarball path are now probed.
* **UI improvements (#52):** right-click the queue header to switch size units (Auto/KB/MB/GB/TB, saved in settings); a sortable **Added** column on batch rows; distinct progress-bar colours for parent vs. child rows; the Live Status card sits in a resizable splitter; the speed graph keeps about 60 seconds of history.
* **DLC container and link-file import (#37):** drag and drop or import JDownloader `.dlc` containers (decrypted through JDownloader's key service; needs internet) and any text-like link file (`.txt`, `.html`, `.json`, `.csv`, `.url`, ...). One-package imports ask for the folder name, duplicates are skipped, and `File -> Import DLC Container...` was added. Adds the `cryptography` dependency.
* **Headless updater tests (#39):** unit tests for version parsing/comparison.

### Download integrity

* **Resume offset validation:** a `206` response is only appended when its `Content-Range` starts at the requested offset; if the server sends the whole file from byte 0 the download restarts cleanly instead of appending a duplicate copy. Impossible offsets remove the corrupt partial and fail with a clear message (issues #43 and #47).
* **Final-size verification:** both the urllib and curl download paths compare the final on-disk size with the expected total before marking a file **Completed**; short files keep their partial for resume, oversized files are treated as corrupt and removed.
* **HTTP 416 handling:** uses the server's total (`bytes */total`) instead of trusting the local file size, so full or oversized partials are handled correctly.
* **Progress never passes 100%.**
* **Fragment-free `/go` headers:** FuckingFast verification requests strip the `#filename` fragment from `HX-Current-URL`/`Referer`.
* **Packaged 7-Zip lookup:** the app now finds a bundled `7zz` next to the frozen executable, so the Linux tarball/AppImage/Flatpak and macOS app extract archives without system 7-Zip.

### Solver & platform support

* **Stale browser profile locks are cleared** before a new Chromium session starts; orphaned `SingletonLock`/`SingletonSocket` files no longer make launches fail with "Failed to connect to browser".
* **Cleaner solver shutdown:** pending asyncio tasks are cancelled and an awaitable browser stop is given a timeout with a process-kill fallback, avoiding zombie browsers and shutdown hangs.
* **macOS browser discovery:** the solver finds the bundled Playwright Chromium `.app`, the macOS Playwright cache (`~/Library/Caches/ms-playwright`) and system Chrome/Chromium/Edge/Brave in `/Applications`. The macOS app builder bundles Chromium, so all resolver hosts work there once packaged.
* **Windows updater:** release lookups now select the Windows zip asset specifically (so a macOS zip in the same release can't be chosen), and the update/restart logic uses the new executable name.
* **Legacy migration:** first launch copies `~/.silverspoon_settings.json` and `~/.silverspoon_history.json` to the new `~/.platinumspoon_*` names.

### New features in this fork

* **Copy Direct Links:** resolved URLs are stored on each task; right-click → **Copy Direct Link**, or press **Copy Links** to copy every resolved link (one per line).
* **Three new themes:** Navy, Coffee and Plum join Dark and Light (from SilverSpoon Enhanced).
* **New icon and branding:** PlatinumSpoon name, app ID `io.github.NasirA1991.PlatinumSpoon`, new rounded platinum-spoon icon, and fresh screenshots.

### Packaging & CI

* **Linux:** AppImage (pinned appimagetool/runtime), Flatpak (org.kde.Platform 6.12), portable tarball (PyInstaller + Chromium + static 7-Zip) and source tarball.
* **Windows:** portable zip with PyInstaller onedir, bundled Chromium and 7-Zip.
* **macOS (paused):** `packaging/macos/build-app.sh` builds an x86_64 `.app`/DMG (runs on Apple Silicon via Rosetta 2) with bundled Chromium, 7-Zip and icon. The hosted macOS workflow is currently disabled by default because GitHub's macOS runners are capacity-constrained; set `MACOS_ENABLED=true` and dispatch it manually to re-enable.
* **AUR:** `platinumspoon-bin` (release tarball) and `platinumspoon-git` (tracks `main`), published by the workflows when `AUR_ENABLED` and the AUR secrets are configured.
* **Workflows split by task:** `CI` runs the tests; `Release` builds the source tarball, Linux bundle/AppImage/Flatpak and Windows zip, attaches `SHA256SUMS`, writes release notes from this changelog and publishes the AUR binary package; `Flatpak validation` checks the Flatpak on demand or on a labelled PR; `Publish AUR (git)` updates the git package on `main`; the `macOS package` workflow is manual-only and disabled by default.
* **Tests:** CI installs `cryptography` for the DLC/link-file tests; new tests cover the Content-Range parser.
* **Docs:** rewritten README, packaging guide, maintainer notes and refreshed screenshots.

### Fixes & improvements

* Clearer error when the solver cannot start, with actionable next steps (#53).
* **View → Themes** now lists all five themes; the settings dialog offers them too.
* No regressions to extraction, scheduler or updater; all headless tests pass.

## [v1.6.0] - 2026-10-17

### New Features
* **BZZHR (`bzzhr.to`) Support**: BZZHR links get through the site's Cloudflare check with the built-in solver (the browser pops up only if the check needs a click), then download with the direct downloader: multiple connections and resume. Uploads bzzhr only serves to visitors from the uploader's partner site are reopened with that site as the referrer, as a click there would. BZZHR links carry no file name, so the name the server sends is used (and kept across restarts) instead of the link's ID.
* **Multi-Connection Downloads**: Direct links (FileKeeper and any plain download URL) are fetched over several parallel connections when the server supports it — 4 by default, set under `File -> Settings -> Connections per Download` (1 turns it off). Each connection writes its own part straight into one file (sparse on Windows, so there's no slow pre-allocation or merge step), idle connections take over half of a slower one's remaining work, and progress is saved beside the file so pause and app restarts resume every part where it stopped. Hosts that refuse extra connections are handled by carrying on with fewer; the global bandwidth limit now also applies to direct downloads.
* **FileKeeper (`filekeeper.net`) Support**: FileKeeper links are resolved automatically over plain HTTP (no browser): PlatinumSpoon waits out the host's countdown, requests the direct link the way the page's "Free download" button does, and downloads it with resume/pause/progress. A fresh link is fetched every time a download starts or resumes, so expired links don't get stuck; files that need a CAPTCHA or password fail with a clear message.
* **Extraction Progress Bar**: Auto-extraction and "Extract Now" show live progress in the task and batch rows (a violet bar, so it reads differently from a download). Folders with several archives are weighted by unpacked size so the bar moves evenly.
* **Skip Already-Extracted Archives**: Before auto-extracting, PlatinumSpoon checks the archive contents against the folder. If every file is already there with the right size (extracted earlier, outside the app, or before the history was reset), the batch is simply marked **Extracted** instead of being unpacked again. A partial or interrupted extraction is still redone.
* **Cancel Extraction**: **Cancel** (or Delete) on an extracting task stops the extractor and marks it **Extract Cancelled**; auto-extract won't restart it, and **Extract Now** can resume it later.
* **Re-extract Confirmation**: **Extract Now** on a batch that's already extracted asks before overwriting the existing files.
* **General Direct-URL Downloads**: Any link whose host isn't a Cloudflare/Turnstile provider (FuckingFast, DataNodes) now downloads straight over HTTP with resume/pause/progress — the queue is no longer limited to those providers. FuckingFast and DataNodes links still go through the Turnstile solver.
* **Single Instance**: Opening PlatinumSpoon while it's already running shows a notice instead of starting a second copy that could corrupt the shared queue and partial files. Scheduled wake launches exit silently if the app is already open.
* **Linux Browser Detection**: The Turnstile solver finds Playwright's Chromium on Linux (current `chrome-linux64` / `chrome-linux-arm64` and older `chrome-linux` layouts) and falls back to system Chrome, Chromium, Brave or Edge.

### Fixes & Improvements
* **CAPTCHA Browser Stays Out of the Way**: The browser that solves Cloudflare checks for FuckingFast and DataNodes now runs off-screen instead of popping up for every link. If a check needs a human click, the window comes to the front, the task shows **Waiting for you to solve CAPTCHA** and you get an extra 90 seconds; it hides again once the check passes. `File -> Settings -> Show the CAPTCHA browser window` keeps it visible.
* **DataNodes Downloads Fixed**: DataNodes changed its download page to a two-step flow ("Continue to Download", then Turnstile, "Free Download", a countdown and "Start Download"); links were timing out on every attempt. The solver now follows the new flow and no longer lets its own browser start downloading the file. A Turnstile that never passes is reported as a CAPTCHA Timeout, like FuckingFast.
* **Updates download in the queue (no more crash):** The auto-updater no longer uses a separate modal downloader (which could crash mid-download on large releases). A new version is now added to your normal download queue — start it when you like, and pause/resume it like any other download; it saves to your Save-To folder. When it finishes, choose **Install now** (restart) or **Install on next open**; a deferred update is offered again the next time you launch. Update downloads skip the Cloudflare/CAPTCHA step and are never auto-extracted.
* **Solver No Longer Spawns Endless Browsers**: A failed link resolution now tears the browser down instead of leaving a broken one to be reused, so Chromium no longer keeps re-spawning without ever reaching the download page; CAPTCHA timeouts are no longer auto-retried.
* **Safe Filenames for Direct Links**: Direct links with a query string (signed CDN URLs, `?id=` links) no longer produce file names Windows can't create, and a port or user name in a FuckingFast/DataNodes link no longer skips the solver.
* **Batch Status While Extracting**: A batch that's extracting now shows **Extracting...** instead of falling back to **Queued**.
* **Status Pill Overflow**: The STATUS tag no longer overflows into the PROGRESS column for long statuses (e.g. "Solving CAPTCHA...") — it's clamped to its column and elided.
* **Release CI**: Fixed the Windows build workflow so it actually produces and attaches the release `.zip` (added `contents: write` permission; resolve bundled Chromium via Playwright's own path instead of a fragile glob; verify the bundle before zipping).

## [v1.5.1] - 2026-08-22

### New Features
* **DataNodes (`datanodes.to`) Provider Support**: Added native support for downloading from `datanodes.to` links. PlatinumSpoon automatically bypasses Cloudflare Turnstile, handles the countdown sequence, and captures direct CDN download links with resume and chunk streaming support.
* **Smart URL & Filename Decoding**: Added automatic percent-encoding unquoting to ensure downloaded files and batch folder suggestions have clean, readable names across all supported providers.

### Fixes & Improvements
* **Build Size Reduction**: Excluded unused packages (`cv2`, `numpy`, `matplotlib`, `scipy`, `pandas`, `torch`, `PIL`, `PyQt6.QtPdf`, etc.) and pruned unnecessary Chromium locales and background service binaries, saving ~187 MB uncompressed.
* **Build Process Safety**: Added automatic termination of active instances in `build_exe.bat` to prevent file-locking permissions errors during PyInstaller compilation.

## [v1.5.0] - 2026-08-21

### New Features
* **Bento Grid UI & Dual Theme Engine**: Redesigned the application layout with a clean industrial Bento Card interface and introduced full Dark and Light theme support (switchable via `View -> Theme`), complete with bundled high-contrast checkbox and radio assets.
* **Live Speed Graph**: Added an interactive rolling download speed graph widget inside the Live Status card that renders real-time bandwidth metrics with smooth antialiased gradients.
* **Download Scheduler**: Added a `File -> Download Scheduler` dialog to define download windows (repeating weekly on chosen days, or a one-off date; windows may cross midnight) with clear 12-hour AM/PM time pickers. Individual tasks can also be scheduled via right-click **Schedule download at specific interval**. Includes a dedicated "Remove Schedule" button, date/day validation guards, Windows wake timers, and keep-awake power management.
* **Armed Schedule Indicator**: Added a compact, theme-aware mini clock indicator to the Live Status header that displays the active schedule details on hover and opens the scheduler dialog on click.

### Fixes & Improvements
* **Smart Clipboard Link Extractor**: Pasting from clipboard now automatically parses rich HTML data to extract valid `http` download links from formatted webpage tables or text selections.
* **Smart Startup Queue Folding**: Completed and extracted download batches are now collapsed by default when opening the application, keeping the active queue clean and organized.
* **Build & Packaging**: Updated the PyInstaller build configuration to bundle `theme_assets/` and added GitHub Actions CI workflows for automated headless test execution and code compilation.



## [v1.4.0] - 2026-08-03

### New Features
* **Bundled Playwright Chromium**: The application now ships with a bundled version of Playwright Chromium for the CAPTCHA solver to function.
* **Auto-Retry Failed Downloads**: Added an "Automatically retry failed downloads" option in Settings that will transparently requeue a failed or timed-out download up to 3 times before giving up.
* **Custom CAPTCHA Timeout**: Added a new setting to explicitly define how long the background browser should wait for a Cloudflare Turnstile token before timing out (defaults to 10 seconds).
* **Open Folder**: Added an "Open Folder" action to the right-click context menu to quickly launch the download directory in your system's file explorer.
* **Bandwidth Limiter**: Added a new setting to cap global download speed, letting you reserve network bandwidth for other applications.
* **CAPTCHA Solver Integration**: Replaced cloudscraper with a automated Chromium browser (but sometimes you need to check the box) to solve Cloudflare Turnstile challenges invisibly. 
* **Inline Progress Bars**: Download progress bars are now painted behind the filename and folder text directly within the tree view.
* **Manual Extraction**: Added an "Extract Now" option to the right-click context menu, allowing you to trigger archive extraction manually on selected batches.

### Fixes & Improvements
* **Resume Paused Stability**: Fixed a bug where a task could become stuck in a "Pausing..." state if the application was closed during a transition, and allowed "CAPTCHA Timeout" states to properly resume via the Start button.
* **Stable Speed & ETA**: Replaced per-chunk speed swings with a 3-second rolling average, yielding much more accurate ETA calculations for files and batches.
* **Smart Folder Names**: Improved the default folder naming logic when adding new links, automatically trimming out generic site-name prefixes.

## [v1.3.0] - 2026-07-17

### New Features
* **Auto-Updater**: Implemented a built-in automatic updater for Windows executables that seamlessly downloads, replaces the binary, and restarts the application.
* **VPN Warning Dialog**: Added a welcome dialog to warn users about aggressive Cloudflare blocking of known VPN IPs, which can cause persistent download failures.
* **Smart Default Save Directory**: The default save location now automatically detects and falls back to the user's "Downloads" folder on Windows (or the current directory otherwise).
* **Reset Settings**: Added a "Reset Defaults" button in the Settings menu to easily revert all configurations (including UI sizes and warning dialog visibility) to their factory defaults.
* **Spacebar Toggle**: You can now conveniently toggle pause and resume for selected downloads using the `Space` key.

### Fixes & Improvements
* **Directory Creation Stability**: Improved error handling when creating save directories during downloads, preventing crashes if the path is invalid or restricted.

## [v1.2.1] - 2026-07-16

### New Features
* **Cross-Platform Extraction**: Added extraction support for Linux and macOS (`/usr/bin/7z` / `p7zip`) alongside Windows (`7-Zip`/`WinRAR`).
* **Context Menu & Keyboard Shortcuts**: Added a right-click context menu to the download table and handy keyboard shortcuts for starting (`S`), pausing (`P`), cancelling (`C`), retrying (`R`), redownloading (`F`), and deleting (`Delete`/`Backspace`) tasks.
* **Force Redownload**: Added a "Force Redownload" button/action to easily delete an existing downloaded file and restart the task from scratch.
* **Error Diagnostics & Logging**: Added descriptive hover tooltips (`HTTP status codes`, timeouts, disconnection reasons) on errored tasks, background error logging (`~/.platinumspoon.log`), and a dedicated "Copy Error Details" button for easy troubleshooting.
* **License**: Added the `GNU General Public License v3.0` (`GPLv3`).

## [v1.2.0] - 2026-07-15

### New Features
* **Persistent Download History**: Automatically saves and restores your task queue, progress, and folder groupings across sessions.
* **Grouped Batch Folders**: Replaced the flat table with a collapsible tree view. Downloads are automatically grouped by batch, showing aggregated progress, speed, and ETA for the entire folder.
* **Live Speed & ETAs**: Added a real-time global download speed tracker and estimated time remaining (ETA) for individual files and entire batches.
* **Customizable UI**: Interactive, resizable columns that save their state so your layout is preserved across app restarts.
* **Paste from Clipboard**: Added a dedicated button to paste links safely as unstyled plain text.
* **Task & File Deletion**: Added a "Delete" button and keyboard shortcut support (`Delete`/`Backspace`) to remove tasks, complete with an option to permanently delete associated physical downloaded files.
* **Retry Action**: Added a dedicated "Retry Error" button to quickly restart failed downloads.

### Changes
* **Improved Selection Logic**: Added `Shift/Ctrl+Click` highlighting support and visually moved the selection column to the far left.
* **Extractor Thread Safety**: Fixed race conditions that could cause extraction threads to overlap when multiple batches finish or are loaded from history.
* **UI Polish**: Removed dotted focus boxes when clicking cells for a cleaner, modern look.


## [v1.1.0] - 2026-07-05

### New Features
* **Top Menu Bar**: Added a new top menu bar for easier navigation and quick access to tools.
* **Persistent Settings**: Added a Settings page (`File -> Settings`) with persistent configurations for your Base Save Directory, Max Concurrent Downloads, and Auto-extract preference.
* **Import Links**: You can now import links directly from `.txt` files via the File menu.
* **Batch Folder Prompt**: Automatically groups main game parts and optional files into the exact same folder when adding links, keeping your downloads perfectly organized.
* **Help Menu**: Added a Help menu containing quick links to the GitHub Repository, Contact Us (Issues), a Contributing Guide, and an About page.

### Changes
* **Action Buttons**: Consolidated 'Start' and 'Resume' into a single, smarter action button for a cleaner interface.