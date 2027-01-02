<p align="center"><img src="PlatinumSpoon.png" width="80" alt=""></p>

# PlatinumSpoon

PlatinumSpoon is a desktop download manager for Windows, macOS and Linux. Paste a list of links, choose a folder and download several files at once. You can pause and resume transfers, schedule a batch for later and unpack multipart archives when all the parts arrive.

**[Download the latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest)** · [What’s different?](#what-platinumspoon-adds) · [First download](#quick-start) · [User guide](docs/usage.md) · [Troubleshooting](docs/usage.md#troubleshooting) · [What's new](CHANGELOG.md)

## What PlatinumSpoon adds

PlatinumSpoon builds on [SilverSpoon v1.6.0](https://github.com/billysams21/SilverSpoon/releases/tag/v1.6.0). It keeps parallel downloads, scheduling and automatic extraction, and adds the file hosts and features below. Here’s what’s new in the fork.

- **More supported hosts.** Download from [FuckingFast, DataNodes, BZZHR, FileKeeper, Gofile, FileDitch, FilesYard and Yandex Disk](#supported-hosts), plus direct HTTP(S) links.
- **[Archive checks](docs/usage.md#check-archives).** Spot missing parts, test archives with 7-Zip and redownload identified damaged parts.
- **macOS.** Check [Install](#install) for Apple Silicon and Intel availability. You can also [run from source](#build-from-source).
- **Ready-to-run Linux packages.** Choose an [AppImage, Flatpak, portable archive or AUR package](docs/usage.md#linux-installation-options).
- **More ways to add links.** [Scan a web page](docs/usage.md#add-links) for downloads or drop a DLC container or HTML file onto the queue.
- **Queue controls.** Search filenames and batches, filter by status and use [Manage Queue](docs/usage.md#manage-queue) to reorder files or batches with undo.
- **Desktop integration.** Keep downloads running in the system tray, get desktop notifications or set the computer to shut down when the queue finishes.
- **Lifetime statistics and backups.** See how much you’ve downloaded and [move your settings and totals](docs/usage.md#backups-and-local-data) to another computer.
- **File protection.** New downloads get a numbered name if a file already exists. If the progress record for a parallel download is damaged, the app stops and keeps the partial file.

## Install

Choose a ready-to-run download below or [build from source](#build-from-source). Ready-to-run bundles include Python, Chromium and 7-Zip. For other versions, open **Assets** on the [latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest).

| System | Best for | Download v1.8.1 | Installation |
| --- | --- | --- | --- |
| **Windows x86-64** | Intel and AMD PCs | [ZIP][win] | Choose **Extract All**, open the extracted folder and run **PlatinumSpoon.exe**. Keep the folder together. |
| **Linux x86-64** | Most distributions | [AppImage][linux] | In the file's properties, allow it to run as a program, then open it. |
| | Systems with Flatpak | [Flatpak][flatpak] | Follow the [Flatpak instructions](docs/usage.md#linux-installation-options) to install the KDE runtime and the app. |
| | Running from a folder | [Portable .tar.gz][portable] | Extract the archive and run **PlatinumSpoon** inside the **PlatinumSpoon** folder. Keep the folder together. |
| | Arch Linux and derivatives | [platinumspoon-bin](https://aur.archlinux.org/packages/platinumspoon-bin) | Run `paru -S platinumspoon-bin` and launch **PlatinumSpoon** from the application menu. |
| **macOS** | Apple Silicon (arm64) | [DMG][arm-dmg] · [ZIP][arm-zip] | Open the DMG or unzip the app, then move **PlatinumSpoon** to **Applications**. |
| | Intel (x86-64) | [DMG][intel-dmg] · [ZIP][intel-zip] | Open the DMG or unzip the app, then move **PlatinumSpoon** to **Applications**. |

**Arch Linux** · Choose one prebuilt package. For stable releases use `paru -S platinumspoon-bin`. To test betas and release candidates use [`paru -S platinumspoon-beta-bin`](https://aur.archlinux.org/packages/platinumspoon-beta-bin).

**Which Mac do I have?** Open **Apple menu → About This Mac**. Choose Apple Silicon for an Apple M-series chip or Intel for an Intel processor.

**Mac startup.** When available, Mac builds are ad-hoc signed and have no Apple notarization. macOS may block first launch. Use the [published SHA-256 checksums][sums] to verify your download.

### Build from source

On Windows, Linux or macOS, clone the repository for the latest code or download the [v1.8.1 source archive][source] for the released version.

```sh
git clone https://github.com/NasirA1991/PlatinumSpoon.git
cd PlatinumSpoon
```

If you downloaded the source archive, extract it and open the **PlatinumSpoon-1.8.1** folder instead. Follow the [setup steps for your system](CONTRIBUTING.md#run-from-source) to create a Python environment, install dependencies and run the app. To make a standalone package, follow the [local build instructions](packaging/README.md#local-builds-development-only).

## Quick start

1. Set **Save To** to the folder where you want the files.
2. Paste one link per line in the top box. Click **Add to Queue** and confirm a new batch folder name. Put all parts of the same archive in one batch.
3. Check the files you want and click **Start / Resume**. If a browser opens, complete the check there.
4. When a file shows **Completed**, right-click it and choose **Open Folder**.

**Already have a link list?** Drop a `.txt`, `.html` or `.dlc` file onto the window to add links directly to the queue. [More ways to import links](docs/usage.md#add-links).

![PlatinumSpoon showing grouped downloads, progress and queue controls with example data](assets/screenshot1.png)

## Themes

Choose **View → Themes** to switch colours without restarting. Here’s the same live status panel in each theme.

![Eight PlatinumSpoon themes. Top row — Dark, Navy, Nord and Light. Bottom row — Plum, Coffee, Pine and Linen.](assets/themes.png)

## Supported hosts

| File host | Domains | Browser needed? | What to expect |
| --- | --- | --- | --- |
| **FuckingFast** | `fuckingfast.co` | Yes; CAPTCHA if shown | Follows the download button and uses the page session for the transfer. |
| **DataNodes** | `datanodes.to` | Yes; Turnstile if shown | Walks the ready page and download steps, then fetches the direct link. |
| **BZZHR** | `bzzhr.to` | Yes; Cloudflare check | Passes the browser check, then downloads without browser cookies. |
| **FileKeeper** | `filekeeper.net` | No | Waits out the countdown and submits the download form. CAPTCHA and password-protected files are not supported. |
| **Gofile** | `gofile.io` | Yes; automatic page signing | Paste a file or public folder link. Choose individual files or **Select All** to queue one batch, including files in subfolders. |
| **FileDitch** | `fileditchfiles.st`, `itsfileditchfiles.st`, `fileditchfiles.me`, `fileditchvids.st`, `fileditchvids.me` | Yes; automatic browser check | Follows the page's short-lived signed download link. |
| **FilesYard** | `filesyard.com` | Yes; Turnstile if shown | Waits out the page timer, then requests the signed download URL. |
| **Yandex Disk** | `disk.yandex.ru`, `disk.yandex.com`, `yadi.sk` | No | Uses Yandex's public API; a shared folder downloads as a ZIP archive. |
| **Direct HTTP(S)** | Any other host that returns the file itself | No | Uses the built-in direct downloader with resume and parallel connections when the server supports them. |

The **Source** column in the queue shows which file host each link belongs to; batch folders show the shared source or **Multiple**. Browser checks run in the background, and the window comes forward only when a CAPTCHA needs a click. For a web page containing several download links, try **Scan Web Page**.

## Help and updates

- [Manage downloads, extract archives and schedule the queue](docs/usage.md#manage-the-queue)
- [Back up settings and statistics](docs/usage.md#backups-and-local-data) · [Update PlatinumSpoon](docs/usage.md#updates)
- [Troubleshoot common problems](docs/usage.md#troubleshooting) · [Report a problem](CONTRIBUTING.md#report-a-problem)
- [Test your changes](CONTRIBUTING.md#test-your-changes) · [Release instructions](MAINTAINING.md#releasing)

PlatinumSpoon is an independent community fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon) v1.6.0 by billysams21. It has no affiliation with the file hosts. [Contributors and upstream work](MAINTAINING.md#upstream-work-included-through-v171) · [GNU GPLv3](LICENSE)

<!-- release downloads -->

[win]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-windows-x86_64.zip
[linux]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-x86_64.AppImage
[flatpak]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-x86_64.flatpak
[portable]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-linux-x86_64.tar.gz
[source]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-source.tar.gz
[sums]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/SHA256SUMS
[arm-dmg]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-macOS-arm64.dmg
[arm-zip]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-macOS-arm64.zip
[intel-dmg]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-macOS-x86_64.dmg
[intel-zip]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.8.1/PlatinumSpoon-1.8.1-macOS-x86_64.zip

<!-- end release downloads -->
