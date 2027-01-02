# Changelog

All notable changes to this project will be documented in this file.

## [v1.9.0] - 2027-01-02

### Download recovery and disk space

- Desktop browser checks start without opening a window by default. If a check needs your attention, click **Open verification browser** to restart the check in a visible window.
- FileKeeper downloads report HTTP 401 and 503 more clearly and stop repeating refused probes. Automatic retries back off after a 503. Live FileKeeper downloads and resume still need confirmation.
- When a host changes its download address, PlatinumSpoon checks saved ranges before resuming. This can use as much bandwidth as downloading those ranges again. **Restart and Keep Partial** starts a new file and preserves the old one.
- The compact queue toolbar and **Clear Done** menu are back. Drag the divider to resize the link box. Supported PrivateBin pages can now be scanned for links.
- **Extract & Delete One by One** is optional and starts off each session. It removes archive volumes as extraction progresses. Use a fresh folder and keep the app open until the last part finishes. Interrupting a split RAR extraction can require downloading earlier volumes again. See the [one-by-one guide](docs/usage.md#extract-and-delete-one-by-one).

### Downloads and queue

- Added desktop support for Gofile, FileDitch, FilesYard and Yandex Disk. Paste a public Gofile share link to choose files from nested folders. Selected files save together in one batch.
- Search by filename, folder or host with **Ctrl+F**, filter by status with live counts and use **Manage Queue** to reorder batches or individual files with undo.
- Set a shared bandwidth limit in KB/s. Existing limits keep their original rate.

### Archive checks and file safety

- **Verify Integrity** checks for missing parts, truncated files and damaged archives. A checkmark identifies verified downloads. When the damaged part can be identified, you can back it up and redownload just that file.
- Enable verification before **Auto-Extract** to catch problems before unpacking. **Extract Now** asks before including hidden files and prevents duplicate extraction jobs.
- **Delete** and **Force Redownload** check file ownership and detect changes made during confirmation. If a server rejects a resume request without a size header, the app keeps the partial and retries under a numbered name.
- Queue history and settings have recovery copies. An invalid queue entry no longer prevents other downloads from loading.

### Desktop and browser

- Added Nord, Pine and Linen themes, improved keyboard focus and contrast, and made the controls fit narrower windows. Find the tutorial under **Help**.
- **Open Folder** uses your desktop file manager. **Reset Defaults** uses your system Downloads folder.
- Added Chromium installation checks, isolated temporary browser profiles and quicker cancellation while resolving links. Fixed stalled browser checks and downloads with HTTP compression.

### Imports and queue actions

- The Gofile picker shows nested paths, file sizes and warnings about omitted archive parts or duplicate names. Public Yandex Disk folders download as ZIPs.
- FitGirl PrivateBin imports use a separate temporary browser, skip duplicate links and open the Gofile picker for shared folders. Pasting links no longer adds extra blank lines.
- **Clear Completed** follows active filters. **Clear Completed and Cancelled (Entire Queue)** includes hidden entries. Neither removes files from disk. **Manage Queue** can reorder the entire queue without interrupting transfers.
- **Check Archive Parts** detects gaps and duplicates in queued part numbers before download. Verification marks clear when a checked file changes. Targeted repair saves the old copy with a `.damaged` suffix.

### Compatibility and reliability

- Desktop and command-line downloads keep partial files when a server rejects a resume request without reporting the file size. Parallel transfers reduce connections on HTTP 429 or 503 and stop the attempt on 403 so a retry can request a fresh link.
- Long filenames retain archive suffixes where possible. Reserved Windows filenames are adjusted. The app checks for user-installed browsers and additional Windows extractor locations.
- **Help → Browser Health** checks the browser installation and offers repair instructions. Linux **Open Folder** follows desktop preferences, including the Flatpak portal.
- Arch Linux now offers prebuilt stable and beta channels. Users of `platinumspoon-git` can [switch packages](docs/usage.md#linux-installation-options). Mac downloads are built and verified separately for Intel and Apple Silicon. The updater recognizes the stable version as newer than its release candidates.

See the [user guide](docs/usage.md) for the new controls and recovery options.

## [v1.8.1] - 2026-12-27

### Download fixes

- DataNodes: recognizes the current “Your download is ready” page and its short **Continue** button, skips hidden or stale controls, and bounds stalled browser waits instead of timing out silently.
- FileKeeper: frozen Linux/macOS builds now locate a usable system or bundled CA bundle when the bundled OpenSSL default paths do not exist; network, TLS and HTTP failures show clear, redacted messages.
- FuckingFast: parses file IDs from the URL path safely, follows relative redirect targets, and reports host HTTP failures with safe status-only messages.

### Queue

- Added a **Source** column showing whether a queued link is from FuckingFast, DataNodes, FileKeeper, BZZHR or a direct link. Batch folders show the shared source or **Multiple** for mixed folders.

## [v1.8.0] - 2026-12-27

### More reliable link handling

- The desktop app, web page scanner and command line now identify file hosts by domain. A host name in a filename, query or fragment can no longer send a download to the wrong resolver.
- The scanner skips malformed links. The command line reports unsupported lines without opening a browser and continues processing supported links.
- Pausing a download or reaching the scheduled cutoff stops late resolution results from restarting a transfer. Browser verification timeouts leave the retry counter unchanged.

### Privacy and compatibility

- Browser downloads send cookies only to matching destinations. Redirects to a different origin drop the supplied cookies, and separate downloads no longer inherit response cookies.
- Download errors and diagnostics hide sensitive links and session details.
- The same four file hosts and direct HTTP(S) downloads remain supported. Existing settings, queue history and partial downloads keep their formats.
- Source users should update their dependencies with `python -m pip install -r requirements.txt`. Cookie isolation requires `curl_cffi` 0.11.2 or newer.

### For contributors

- The [provider guide](docs/v1.8/PROVIDER_GUIDE.md) walks through adding a host and testing it offline without changing the desktop interface or download engine.

## [v1.7.2] - 2026-12-26

### Reliability and recovery

- Interrupted parallel transfers now keep their progress records and reject incomplete or inconsistent checkpoints.
- Downloads preserve existing files by choosing numbered names on conflicts. Older partials without a recorded file identity stay on disk while a new copy downloads.
- Rapid pause and resume waits for the previous transfer to stop. Force Redownload shows the files it would delete.
- Extraction follows the batch destination. Scheduled downloads respect cancellations and stop at the window boundary. Desktop transfers share the configured bandwidth budget.
- Settings and queue saves use atomic file replacement. Restore checks backup values before applying them.
- Copied diagnostics omit raw logs, DLC requests use HTTPS and Windows updates verify release checksums.
- The command line checks resumed ranges and file sizes and reports failures through its exit status.

### User interface

- **Readable checkboxes** — Queue-row checkboxes now have an explicit outline and blue checked state, and dialog checkbox outlines have higher contrast in dark themes so they no longer disappear into the background. Light-theme outlines were strengthened to match; screenshots were regenerated.

### Documentation

- The [user guide](docs/usage.md) and in-app tutorial explain setup, recovery and queue controls.

## [v1.7.1] - 2026-12-26

### Added

- **Lifetime download statistics** — **Tools → Statistics...** shows the total bytes downloaded, the number of completed downloads, and the first and most recent completion times. The totals survive task/file deletion, and the first launch seeds them from completed entries already in your history.
- **Settings and statistics backup** — the Statistics dialog can export a portable JSON backup and restore settings plus lifetime stats on a new machine.

### Fixed

- **Transient solver disconnects** — if the browser/CDP connection drops while a link is being resolved (for example "no close frame received or sent"), the solver now tears down the browser and retries once with a fresh one. CAPTCHA timeouts and host HTTP errors are not retried.

## [v1.7.0] - 2026-12-26

### Highlights

**PlatinumSpoon** is a community-maintained fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon) v1.6.0. It brings together the useful community pull requests, download-integrity fixes, and features inspired by the community forks [SilverSpoon Enhanced](https://github.com/srmtjpg/SilverSpoon-Enhanced) and [SilverSpoon Reforged](https://github.com/Churma16/SilverSpoon-Reforged).

### Added

- **Queue tools** — reversible sorting from column headings or View → Arrange by, drag-and-drop queue reordering, direct-link copying, and a web-page link scanner.
- **Desktop integration** — system tray, desktop notifications, optional auto-shutdown when the queue finishes, and Start with Windows.
- **Comfort features** — five themes (Dark, Light, Navy, Coffee, Plum), tabbed Settings, a responsive layout that restores window size and position, and an in-app changelog viewer.
- **Imports and cleanup** — JDownloader .dlc and link-file import, size units, an Added column, safer extraction, and clearer resume handling.
- **Reliable downloads** — merged upstream improvements to the browser solver (click-based FuckingFast solving, newer nodriver support, Linux Brave detection), plus verified resume ranges and final file sizes.

### Fixed

- Short or oversized partial files are detected and handled instead of being marked complete.
- Progress never exceeds 100%.
- Stale browser-profile locks are cleared and the solver shuts down cleanly.
- Selecting rows no longer changes which downloads are checked.
- macOS and Linux browser discovery is broader.

### Downloads

Windows zip, Linux AppImage, Flatpak, portable tarball and source tarball. Arch users can install `platinumspoon-bin` or `platinumspoon-git` from the AUR. macOS packaging is paused while hosted runners are capacity-constrained.

### Credits

Upstream SilverSpoon by [billysams21](https://github.com/billysams21) and its contributors; features inspired by [SilverSpoon Enhanced](https://github.com/srmtjpg/SilverSpoon-Enhanced) by srmtjpg and [SilverSpoon Reforged](https://github.com/Churma16/SilverSpoon-Reforged) by Churma16.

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
