<p align="center">
  <img src="PlatinumSpoon.png" width="96" alt="">
</p>

<h1 align="center">PlatinumSpoon</h1>

<p align="center">
  <strong>Bulk downloads from file hosts, without the busywork.</strong><br>
  Paste your links, let PlatinumSpoon handle the CAPTCHA checks and parallel downloads, and extract when done.
</p>

<p align="center">
  <a href="https://github.com/NasirA1991/PlatinumSpoon/releases/latest"><img src="https://img.shields.io/github/v/release/NasirA1991/PlatinumSpoon?label=release" alt="Latest release"></a>
  <a href="https://aur.archlinux.org/packages/platinumspoon-bin"><img src="https://img.shields.io/aur/version/platinumspoon-bin?label=AUR" alt="Arch User Repository"></a>
  <a href="https://github.com/NasirA1991/PlatinumSpoon/actions/workflows/ci.yml"><img src="https://github.com/NasirA1991/PlatinumSpoon/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/NasirA1991/PlatinumSpoon" alt="GPL-3.0"></a>
</p>

<p align="center">
  <a href="#install"><strong>Install</strong></a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick start</a> &nbsp;·&nbsp;
  <a href="#screenshots">Screenshots</a> &nbsp;·&nbsp;
  <a href="#supported-hosts">Supported hosts</a> &nbsp;·&nbsp;
  <a href="#faq">FAQ</a> &nbsp;·&nbsp;
  <a href="CHANGELOG.md">Release history</a>
</p>

<p align="center">
  <img src="assets/screenshot1.png" width="760" alt="PlatinumSpoon download queue">
  <br><sub>Python + PyQt6 · Bundled Chromium and 7-Zip in releases · No account or telemetry</sub>
</p>

PlatinumSpoon is a community-maintained fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon) by [billysams21](https://github.com/billysams21). It keeps the original Python/PyQt6 bulk downloader and adds the community pull requests, download-integrity fixes and quality-of-life features that had not shipped upstream, with ready-to-use packages built by GitHub Actions.

## What this fork adds

- **Community fixes and features** — merged upstream pull requests plus additions inspired by the SilverSpoon Enhanced and SilverSpoon Reforged forks.
- **Queue and desktop tools** — five themes, reversible column sorting, drag-and-drop reordering, system tray, desktop notifications, optional auto-shutdown and Start with Windows.
- **Lifetime stats and backup** — **Tools → Statistics...** shows total downloaded data and completed downloads, and can back up/restore settings plus statistics.
- **Imports and discovery** — DLC containers, text/HTML link files and a built-in web-page link scanner.
- **Verified downloads** — resume ranges and final sizes are checked, short files resume, corrupt oversized partials are removed, and progress never passes 100%.
- **A sturdier solver** — click-based FuckingFast solving, newer nodriver support, Linux Brave detection, transient browser-disconnect retries, stale profile cleanup and broader macOS/Linux browser discovery.
- **Ready packages** — Windows portable zip, Linux AppImage, Flatpak, portable tarball and AUR packages. macOS packaging is currently paused (see [FAQ](#faq)).

## Install

[Download the latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest) or use a package:

| If you use… | Start here |
| --- | --- |
| **Windows** | Download `PlatinumSpoon-<version>-windows-x86_64.zip`, extract it and run `PlatinumSpoon.exe` |
| Arch Linux, CachyOS or another Arch derivative | `paru -S platinumspoon-bin` (release) or `paru -S platinumspoon-git` (tracks `main`) |
| Another Linux desktop | Download the **AppImage** (`chmod +x` and run), the **Flatpak** bundle (`flatpak install ./PlatinumSpoon-*.flatpak`), or the **portable tarball** |
| A local checkout | [Build from source](#build-from-source) |

**Is your distro not shown? [Build from source](#build-from-source)** — it runs on any desktop Linux (and Windows or macOS) with Python. The release bundles include Python, PyQt6, curl_cffi, nodriver, cryptography, Chromium and a static 7-Zip, so no system Python or browser is needed. Linux desktops are assumed to have the usual X11/Wayland libraries.

### Build from source

Requires Python 3.10+ and the packages in `requirements.txt`. Install Playwright's Chromium (or use a system Chrome/Chromium/Edge/Brave) for CAPTCHA-protected hosts, and 7-Zip if you want auto-extraction.

```sh
git clone https://github.com/NasirA1991/PlatinumSpoon.git
cd PlatinumSpoon
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m playwright install chromium   # optional if a Chromium browser is already installed
python platinumspoon.py
```

## Quick start

1. **Add links** — paste them into the top box, use **File → Import Links from File…**, drop a `.dlc`, `.txt` or `.html` file onto the window, or press **Scan Web Page** to pull supported links out of a web page. **Paste Clipboard** also extracts URLs from copied text/HTML.
2. **Choose Save To**, then press **Add to Queue** and confirm the batch folder name (related files then land together).
3. **Select** the files you want, optionally tick **Auto-Extract** or **Auto Shutdown**, and press **Start / Resume**.
4. If the CAPTCHA browser pops up, complete the check and the download continues. Pause, cancel, retry and force-redownload are on the action bar or right-click menu.
5. Right-click a task → **Copy Direct Link**, or press **Copy Links**, to copy every resolved direct URL for another downloader. Drag rows to reorder them, click a column heading to sort, and use **View → Arrange by** for more options.

**Tools → Settings** covers concurrency, connections per download, bandwidth limit, CAPTCHA timeout/window, tray, notifications, theme and more. **Tools → Statistics…** shows lifetime totals and backs up settings plus stats. **Tools → Download Scheduler…** can start and pause the queue during a weekly or one-off window; the summary is saved to `~/.platinumspoon_offpeak_report.jsonl`.

### Command line

Put links in `link.txt` (one per line) and run:

```sh
python downloader.py link.txt
```

The CLI handles the browser-solved hosts (FuckingFast, DataNodes, BZZHR). FileKeeper, plain direct links, multi-connection downloads and extraction are GUI-only.

## Screenshots

| Paste and import links | Expanded batch with live progress |
| :---: | :---: |
| ![Paste box with a list of links](assets/screenshot2.png) | ![Expanded batch with mixed task states](assets/screenshot3.png) |

All screenshots use demo data. The app also supports Dark, Light, Navy, Coffee and Plum themes.

## Supported hosts

| Host | How links are resolved |
| --- | --- |
| `fuckingfast.co` | Built-in Cloudflare Turnstile solver (hidden Chromium browser), click-based DOWNLOAD flow |
| `datanodes.to` | Built-in solver, including DataNodes' two-step download page and countdown |
| `bzzhr.to` | Built-in solver for the site's Cloudflare check; the file then downloads with multiple connections |
| `filekeeper.net` | Plain HTTP: waits out the countdown and requests the link, no browser needed |
| Any other `http(s)` link | Downloaded directly, with multiple connections when the server allows it |

## FAQ

**The CAPTCHA browser appeared.** Some checks need a human click. Complete it in the window; this only happens when the automatic solve cannot finish on its own. You can keep the window visible with `Tools → Settings → Show the CAPTCHA browser window`.

**Can I use my own browser instead of the bundled Chromium?** Yes. PlatinumSpoon looks for Chrome, Chromium, Edge or Brave (including Linux `brave` and macOS application bundles) and Playwright's Chromium. The release packages bundle Chromium so this is optional.

**Where are my settings, history and logs?** `~/.platinumspoon_settings.json`, `~/.platinumspoon_history.json` and `~/.platinumspoon.log`. Old SilverSpoon files are copied over the first time the renamed app starts.

**Why is there no macOS download?** Hosted macOS runners are heavily capacity-constrained, so the macOS workflow is temporarily disabled to keep releases reliable. The macOS builder remains in `packaging/macos/` and can be run locally on a Mac; the macOS browser lookup is already implemented.

**How do updates work?** **Help → Check for Updates…** checks this repository's releases on every platform. On Windows, the new zip is added to your queue and installed when you choose **Install now** or **Install on next open**. On Linux and macOS, PlatinumSpoon opens the release page so you can download the package for your platform (or update through your package manager/AUR).

## Development and releases

Everything is built by GitHub Actions — no local packaging required:

- **CI** runs the headless tests on pushes and pull requests.
- **Release** runs on `v*` tags and manual dispatch: builds the source tarball, Linux bundle/AppImage/Flatpak and the Windows zip, records `SHA256SUMS`, writes release notes from `CHANGELOG.md`, and publishes `platinumspoon-bin` to the AUR when enabled.
- **Flatpak validation** builds the bundle on demand or on a PR labelled `flatpak`.
- **Publish AUR (git)** keeps `platinumspoon-git` in sync on every push to `main` when enabled.

Releasing is: bump the version in the three checked places, add a `CHANGELOG.md` section, push `main`, then push a `v<version>` tag. See [CONTRIBUTING.md](CONTRIBUTING.md), [MAINTAINING.md](MAINTAINING.md) and [packaging/README.md](packaging/README.md) for the details.

## Credits

- **Upstream:** [SilverSpoon](https://github.com/billysams21/SilverSpoon) by [billysams21](https://github.com/billysams21); PlatinumSpoon is based on v1.6.0.
- **Merged upstream pull requests:** [#37](https://github.com/billysams21/SilverSpoon/pull/37), [#39](https://github.com/billysams21/SilverSpoon/pull/39), [#52](https://github.com/billysams21/SilverSpoon/pull/52), [#53](https://github.com/billysams21/SilverSpoon/pull/53), [#54](https://github.com/billysams21/SilverSpoon/pull/54), [#55](https://github.com/billysams21/SilverSpoon/pull/55) and [#56](https://github.com/billysams21/SilverSpoon/pull/56).
- **Fork additions:** solver robustness and direct-link ideas from [LordRifqi15/SilverSpoon](https://github.com/LordRifqi15/SilverSpoon); queue/desktop and theme features inspired by [srmtjpg/SilverSpoon-Enhanced](https://github.com/srmtjpg/SilverSpoon-Enhanced) and [Churma16/SilverSpoon-Reforged](https://github.com/Churma16/SilverSpoon-Reforged).

PlatinumSpoon is an independent community project under the [GNU GPLv3](LICENSE) and is not affiliated with any file host.
