<p align="center"><img src="PlatinumSpoon.png" width="80" alt=""></p>

# PlatinumSpoon

PlatinumSpoon is a desktop download manager for Windows and Linux. Paste a list of links, choose a folder and download several files at once. You can pause and resume transfers, schedule a batch for later and unpack multipart archives when all the parts arrive.

**[Download the latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest)** · [First download](#quick-start) · [User guide](docs/usage.md) · [Troubleshooting](docs/usage.md#troubleshooting) · [What's new](CHANGELOG.md)

## Install

Open **Assets** on the [release page](https://github.com/NasirA1991/PlatinumSpoon/releases/latest). The ready-to-run downloads are for 64-bit Intel and AMD computers and include Python, Chromium and 7-Zip.

| Your system | What to do |
| --- | --- |
| **Windows** | Download the file ending in **windows-x86_64.zip**. Choose **Extract All**, open the extracted folder and run **PlatinumSpoon.exe**. Keep the folder together. |
| **Linux** | Download the **.AppImage**. In the file's properties, allow it to run as a program, then open it. |
| **Arch Linux and derivatives** | Install [platinumspoon-bin](https://aur.archlinux.org/packages/platinumspoon-bin) from the AUR. With paru, run `paru -S platinumspoon-bin`. Launch **PlatinumSpoon** from the application menu. |

Prefer [Flatpak or the portable Linux archive](docs/usage.md#linux-installation-options)? On macOS, [run from source](#build-from-source). There is currently no packaged Mac release.

## Quick start

1. Set **Save To** to the folder where you want the files.
2. Paste one link per line in the top box. Click **Add to Queue** and confirm a new batch folder name. Put all parts of the same archive in one batch.
3. Check the files you want and click **Start / Resume**. If a browser opens, complete the check there.
4. When a file shows **Completed**, right-click it and choose **Open Folder**.

**Already have a link list?** Drop a `.txt`, `.html` or `.dlc` file onto the window to add links directly to the queue. [More ways to import links](docs/usage.md#add-links).

![PlatinumSpoon showing grouped downloads, progress and queue controls with example data](assets/screenshot1.png)

## Supported hosts

- **FuckingFast** (`fuckingfast.co`), **DataNodes** (`datanodes.to`) and **BZZHR** (`bzzhr.to`) use a browser for verification. You may need to complete a CAPTCHA.
- **FileKeeper** (`filekeeper.net`) uses a countdown before the download starts.
- **Direct HTTP and HTTPS links** work when the URL returns the file itself. For a page containing several links, try **Scan Web Page**.

## Help and updates

- [Manage downloads, extract archives and schedule the queue](docs/usage.md#manage-the-queue)
- [Back up settings and statistics](docs/usage.md#backups-and-local-data) · [Update PlatinumSpoon](docs/usage.md#updates)
- [Troubleshoot common problems](docs/usage.md#troubleshooting) · [Report a problem](CONTRIBUTING.md#report-a-problem)

## Build from source

Follow the [source setup instructions](CONTRIBUTING.md#run-from-source) for Linux, Windows or macOS. Developers can also find [test instructions](CONTRIBUTING.md#test-your-changes), [packaging details](packaging/README.md) and [release instructions](MAINTAINING.md#releasing).

PlatinumSpoon is an independent community fork of [SilverSpoon](https://github.com/billysams21/SilverSpoon) v1.6.0 by billysams21. It has no affiliation with the file hosts. [Contributors and upstream work](MAINTAINING.md#upstream-work-included-through-v171) · [GNU GPLv3](LICENSE)
