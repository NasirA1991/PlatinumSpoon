<p align="center"><img src="PlatinumSpoon.png" width="80" alt=""></p>

# PlatinumSpoon

PlatinumSpoon is a desktop download manager for Windows, Linux and macOS. Paste a list of links, download several files at once and pick up where you left off. You can [schedule downloads](docs/usage.md#schedule-downloads) for later and unpack archives automatically.

**[Download](#install)** · [Quick start](#quick-start) · [Supported hosts](#supported-hosts) · [User guide](docs/usage.md) · [Troubleshooting](docs/usage.md#troubleshooting)

## What’s new in 1.9.0

### Downloads and queue

- **Four more hosts.** Download from Gofile, FileDitch, FilesYard and Yandex Disk. Choose files from nested Gofile folders or save a public Yandex folder as a ZIP.
- **Import links.** Paste a complete [supported PrivateBin link](docs/usage.md#add-links) to queue unique downloads. Drag the divider to resize the link box.
- **Find and reorder files.** Press **Ctrl+F** to search filenames, folders and hosts. Filter by status, then use [Manage Queue](docs/usage.md#manage-queue) to move files or batches with undo.
- **Clear Done.** Remove completed entries from the filtered view or clear completed and cancelled entries across the entire queue. Both options keep files on disk.
- **Speed control.** Set a [shared bandwidth limit](docs/usage.md#adjust-speed-and-background-behavior) in KB/s. Existing limits keep their previous rate.

### Archives and recovery

- **Check Archive Parts** spots gaps and duplicate part numbers before downloading. The Gofile picker also warns when you leave out a known part.
- **[Verify Integrity](docs/usage.md#check-archives)** tests finished archives and marks them with a ✓. Back up and redownload individual damaged parts when identified, or enable verification before **Auto-Extract**.
- **Restart and Keep Partial** starts a new file while preserving the original. If a download link changes, checking the saved data before resuming can use additional bandwidth.
- **File protection.** Review which files **Delete** and **Force Redownload** will remove. [Recovery copies](docs/usage.md#backups-and-local-data) help restore your queue and preferences.

**Short on disk space?** [Extract & Delete One by One](docs/usage.md#extract-and-delete-one-by-one) removes each archive part as it goes. Split RARs require `unrar`. Use a fresh folder and keep PlatinumSpoon open until the last part finishes. Closing it early can mean downloading earlier parts again.

### Desktop and browser

- **Background checks.** Click **Open verification browser** when needed. Use **Help → Browser Health** for repair instructions. FileKeeper now explains refused downloads and waits longer between retries when the server is busy.
- **Desktop controls.** The compact toolbar fits narrower windows. Try the new [Nord, Pine and Linen themes](#themes), or open **Help → Tutorial** for a walkthrough.

[Release notes](https://github.com/NasirA1991/PlatinumSpoon/releases/tag/v1.9.0) · [Full changelog](CHANGELOG.md)

## Install

Choose a ready-to-run download below or [build from source](#build-from-source). Ready-to-run bundles include Python, Chromium and 7-Zip. For other versions, open **Assets** on the [latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest).

| System | Best for | Download v1.9.0 | Installation |
| --- | --- | --- | --- |
| **Windows x86-64** | Intel and AMD PCs | [ZIP][win] | Choose **Extract All**, open the extracted folder and run **PlatinumSpoon.exe**. Keep the folder together. |
| **Linux x86-64** | Most distributions | [AppImage][linux] | In the file's properties, allow it to run as a program, then open it. |
| | Systems with Flatpak | [Flatpak][flatpak] | Follow the [Flatpak instructions](docs/usage.md#linux-installation-options) to install the KDE runtime and the app. |
| | Running from a folder | [Portable .tar.gz][portable] | Extract the archive and run **PlatinumSpoon** inside the **PlatinumSpoon** folder. Keep the folder together. |
| | Arch Linux and derivatives | [platinumspoon-bin](https://aur.archlinux.org/packages/platinumspoon-bin) | Run `paru -S platinumspoon-bin` and launch **PlatinumSpoon** from the application menu. |
| **macOS** | Apple Silicon (arm64) | Not available yet | [Run from source](#build-from-source). |
| | Intel (x86-64) | Not available yet | [Run from source](#build-from-source). |

**Arch Linux** · If you used `platinumspoon-git`, [switch to a prebuilt package](docs/usage.md#linux-installation-options). For stable releases use `paru -S platinumspoon-bin`. To test betas and release candidates use [`paru -S platinumspoon-beta-bin`](https://aur.archlinux.org/packages/platinumspoon-beta-bin).

**Which Mac do I have?** Open **Apple menu → About This Mac**. Choose Apple Silicon for an Apple M-series chip or Intel for an Intel processor.

**Mac startup.** When available, Mac builds are ad-hoc signed and have no Apple notarization. macOS may block first launch. Use the [published SHA-256 checksums][sums] to verify your download.

### Build from source

On Windows, Linux or macOS, clone the repository for the latest code or download the [v1.9.0 source archive][source] for the released version.

```sh
git clone https://github.com/NasirA1991/PlatinumSpoon.git
cd PlatinumSpoon
```

If you downloaded the source archive, extract it and open the **PlatinumSpoon-1.9.0** folder instead. Follow the [setup steps for your system](CONTRIBUTING.md#run-from-source) to create a Python environment, install dependencies and run the app. To make a standalone package, follow the [local build instructions](packaging/README.md#local-builds-development-only).

## Quick start

1. Set **Save To** to the folder where you want the files.
2. Paste one link per line in the top box. Click **Add to Queue** and confirm a new batch folder name. Put all parts of the same archive in one batch.
3. Check the files you want and click **Start / Resume**. If the queue asks for verification, click **Open verification browser** and complete the check.
4. When a file shows **Completed**, right-click it and choose **Open Folder**.

**Already have a link list?** Drop a `.txt`, `.html` or `.dlc` file onto the window. Use **Scan Web Page** to find links on a page or in a supported PrivateBin paste. [More ways to import links](docs/usage.md#add-links).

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

The **Source** column shows the host for each file. Browser checks run in the background by default. To see the browser from the start, turn on **Show the CAPTCHA browser window** in **Tools → Settings → Downloads**.

## More features

- [Schedule downloads](docs/usage.md#schedule-downloads) for a single window or a weekly routine.
- Keep transfers running in the system tray, enable desktop notifications or shut down after the queue finishes.
- Track lifetime download totals and [move settings and statistics](docs/usage.md#backups-and-local-data) to another computer.

## Help and updates

- [Manage downloads, extract archives and schedule the queue](docs/usage.md#manage-the-queue)
- [Back up settings and statistics](docs/usage.md#backups-and-local-data) · [Update PlatinumSpoon](docs/usage.md#updates)
- [Troubleshoot common problems](docs/usage.md#troubleshooting) · [Report a problem](CONTRIBUTING.md#report-a-problem)
- [Test your changes](CONTRIBUTING.md#test-your-changes) · [Release instructions](MAINTAINING.md#releasing)

PlatinumSpoon is an independent community fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon) v1.6.0 by billysams21. It has no affiliation with the file hosts. [Contributors and upstream work](MAINTAINING.md#upstream-work-included-through-v171) · [GNU GPLv3](LICENSE)

<!-- release downloads -->

[win]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/PlatinumSpoon-1.9.0-windows-x86_64.zip
[linux]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/PlatinumSpoon-1.9.0-x86_64.AppImage
[flatpak]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/PlatinumSpoon-1.9.0-x86_64.flatpak
[portable]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/PlatinumSpoon-1.9.0-linux-x86_64.tar.gz
[source]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/PlatinumSpoon-1.9.0-source.tar.gz
[sums]: https://github.com/NasirA1991/PlatinumSpoon/releases/download/v1.9.0/SHA256SUMS

<!-- end release downloads -->
