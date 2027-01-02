# PlatinumSpoon user guide

[Install and start](../README.md#install) · [Add links](#add-links) · [Queue](#manage-the-queue) · [Scheduling](#schedule-downloads) · [Backups](#backups-and-local-data) · [Troubleshooting](#troubleshooting)

## Linux installation options

Choose one format from the [latest release](https://github.com/NasirA1991/PlatinumSpoon/releases/latest). Run the commands in a folder containing just the version you downloaded.

**AppImage** is the simplest option for most Linux desktops. To run it from a terminal, use

```sh
chmod +x PlatinumSpoon-*-x86_64.AppImage
./PlatinumSpoon-*-x86_64.AppImage
```

**Portable archive** works if your desktop cannot open AppImages. Choose the file ending in `linux-x86_64.tar.gz`. Keep the extracted folder together.

```sh
tar -xzf PlatinumSpoon-*-linux-x86_64.tar.gz
./PlatinumSpoon-*-linux-x86_64/PlatinumSpoon/PlatinumSpoon
```

**Flatpak** requires Flatpak and the KDE 6.12 runtime. If the runtime is missing and you have Flathub configured, install it with `flatpak install flathub org.kde.Platform//6.12`. The bundle can access your home directory. Choose a folder there for downloads.

```sh
flatpak install ./PlatinumSpoon-*-x86_64.flatpak
flatpak run io.github.NasirA1991.PlatinumSpoon
```

**Arch Linux** · Both AUR packages use prebuilt downloads with Chromium and 7-Zip included. Install one at a time.

| Channel | Install or switch |
| --- | --- |
| [Stable](https://aur.archlinux.org/packages/platinumspoon-bin) | `paru -S platinumspoon-bin` |
| [Beta and release candidates](https://aur.archlinux.org/packages/platinumspoon-beta-bin) | `paru -S platinumspoon-beta-bin` |

If you used `platinumspoon-git`, pause active transfers and quit PlatinumSpoon before switching. Accept the prompt to remove the conflicting package. The beta channel follows prereleases only. Switch to stable to follow final releases.

## Add links

New profiles use your system Downloads folder. Change **Save To** to choose another location. Each batch gets a subfolder there. For example, choosing `Downloads` and naming the batch `Holiday photos` saves the files in `Downloads/Holiday photos`. PlatinumSpoon groups files by their full destination folder. If a filename is already taken, the new download gets a number such as `photo (1).zip`. For multipart archives, use an empty folder so the names stay together.

| What you have | What to do |
| --- | --- |
| A list of URLs | Paste one per line, check for duplicates, then click **Add to Queue**. |
| Links copied from a web page | Click **Paste Clipboard**, review the box and keep one URL per line. Click **Add to Queue**. |
| A FitGirl PrivateBin paste | Paste the complete HTTPS address, including the part after `#`, into **Add Links** or **Scan Web Page**. A temporary headless browser reads the paste. Supported hosts go straight into the queue once. Gofile folders open the file picker. Downloads wait for **Start / Resume**. |
| A page listing downloads | Click **Scan Web Page**, enter the address and review the results. Click **Add to Queue**. The scanner may miss links loaded by scripts. |
| A text, HTML or DLC file | Drop the file onto the window or use **File → Import Links from File**. This adds items directly to the queue and skips URLs already queued. Multiple packages can create several batches. |

For Gofile, use the original **gofile.io/d/** share link. A copied storage URL
may require a session. PlatinumSpoon sends no browser cookies to pasted storage URLs.

**Gofile folders.** Paste a public folder link and click **Add to Queue**. The picker
shows filenames, subfolder paths and sizes. Choose **Select All** or check individual
files, name the batch and click **Add to Queue**. All selected files go into one
folder. Check that you have every part before enabling **Auto-Extract**. Extraction
waits for the whole batch to finish. Private or unavailable entries may be skipped.
For a folder with over 10,000 files or 250 folders, import smaller subfolders.

Opening a DLC container requires an internet connection. PlatinumSpoon sends a key request to JDownloader's service and reads the link list locally.

![Link entry box with example URLs](../assets/screenshot2.png)

## Manage the queue

**Checked files take priority over highlighted rows.** Clear other checkmarks before acting on one file. With no boxes checked, selecting a batch selects its contents for queue actions.

![Expanded batch with pending, paused and active downloads](../assets/screenshot3.png)

| Goal | Action |
| --- | --- |
| Find one entry quickly | Type in the **Search** box above the list (**Ctrl+F**) or pick a status from the dropdown next to it. **Esc** clears the search; **Reset** clears both. |
| Take a break | Click **Pause** and wait for **Paused** before clicking **Start / Resume**. Some servers restart from zero. |
| Recover after an error | Select the failed file and click **Retry**. **Force Redownload** lists files to delete separately from files to keep. If the existing file belongs to another download or ownership is unknown, the new download can use a numbered name. |
| Remove entries | **Clear Done → Clear Completed** removes completed and extracted downloads matching the current filters. It keeps cancelled entries and update installers. Choose **Clear Completed and Cancelled (Entire Queue)** to include cancelled entries, completed updates and hidden rows. Both options keep files on disk. Pause or cancel active work and wait for it to stop before deleting. **Delete** lists the selected files by folder. **Remove from queue** keeps the files. The disk option permanently deletes only the files or progress records listed in the **Disk option** column. **Queue only** leaves existing files alone. If the files change during review, check the selection again. Skipping confirmation only removes queue entries. |
| Change the order | Drag rows, or click a column heading to sort and click again to reverse it. |
| Find the files | Right-click and choose **Open Folder**. |
| Copy a link | After a download starts, right-click and choose **Copy Direct Link**. **Copy Links** copies every resolved URL in the queue. These links can expire or grant temporary access. Keep them private. |

If a server rejects a resume request with HTTP 416 and no Content-Range header, PlatinumSpoon keeps the partial file and retries once from the beginning under a numbered name. The same rule applies to command-line downloads and segmented transfers. Make sure there is space for both files.

HTTP 403 stops the current segmented attempt so a retry can request a fresh link. If a host uses 403 to limit connections, set **Connections per Download** to 1. HTTP 429 and 503 still reduce concurrency automatically.

Older progress files can still resume. The app leaves a checkpoint on disk when it cannot verify that the checkpoint belongs to the selected download.

### Manage Queue

Click **Manage Queue** to reorder the whole queue, including filtered rows.
Drag a batch or a file, or use **Top**, **Up**, **Down** and **Bottom**.
Files stay in their own batch. **Undo** reverses a move. **Apply Order**
saves the new order and turns off automatic sorting. **Cancel** discards
changes. Neither action interrupts active downloads.

### Search and filter the queue

The **Search** box above the queue list narrows the view as you type. It matches file names, batch folder names and host names, never the full links, so tokens stay out of the view. Press **Ctrl+F** to jump to the box and **Esc** to clear it.

The status dropdown next to it shows only tasks in one state, with live counts:

| Filter | Shows |
| --- | --- |
| **All** | All statuses matching the current search. |
| **Active** | Downloading, starting, solving or waiting for a CAPTCHA, and extracting. |
| **Queued** | Waiting for a free slot. |
| **Paused** | Pausing, paused and cancelled. |
| **Completed** | Completed, extracted and extract-cancelled. |
| **Errors** | Failed downloads, CAPTCHA timeouts and extraction errors. |

**Reset** clears both at once. While a filter is active, matching folders open automatically and groups without matches are hidden; clearing the filters brings back the previous expansion state and queue order.

Drag the divider above the queue search field to give the link box more room.

After reopening the app, use **Start / Resume**. If a host issues a new download address, **Checking partial** means the app is comparing the saved ranges against the new address before continuing. This can use as much bandwidth as downloading those ranges again. If the check fails, right-click the stopped download and choose **Restart and Keep Partial** to start from zero under a new name. The old file and its progress records stay on disk.

Filtering changes what is shown, nothing else. Checkmarks, the queue order and running downloads are untouched, and queue actions apply only to the rows you can see: a checked entry hidden by a filter is not started, paused, cancelled, retried, redownloaded or deleted until it is visible again. **Clear Completed** follows the filters. **Clear Completed and Cancelled (Entire Queue)** and **Copy Links** apply to the whole queue. Reset the filters before dragging rows to reorder them.

**Extract Now** needs the whole batch for multipart archives. If a batch includes hidden files, the app lists the affected batches and asks before including those files. Cancel to leave every batch untouched. Automatic extraction continues independently of filters.

### Extract and delete one by one

For limited disk space, enable **Extract & Delete One by One** above the queue and confirm the warning. This option starts off on each launch. It serializes downloads and takes precedence over Auto-Extract. Use a fresh batch folder because extraction can overwrite existing output. It applies to downloads started in this mode, including scheduled downloads. Updates and previously completed archives are excluded.

Standalone ZIP and RAR files are removed after successful extraction. For a split RAR such as `demo.part01.rar`, install `unrar` and queue all parts. One running extractor reads the volumes in order. The app removes each consumed volume when the extractor asks for the next one. You still need room for the extracted files and the current volume.

**Keep PlatinumSpoon running until the final volume finishes.** You can pause the next download. Closing the app, cancelling extraction, or a failure later in the set can require downloading all earlier parts again. A failed volume stays on disk. Use **Retry** after freeing disk space, or **Force Redownload** to replace a damaged volume. Password-protected archives, old `.r00` sets and split 7-Zip archives are unsupported in this mode.

Adapted from [SilverSpoon PR #68](https://github.com/billysams21/SilverSpoon/pull/68).

### Extract archives

Put every part of one archive in a fresh batch folder. For example, add `photos.part1.rar` and `photos.part2.rar` together. Enable **Auto-Extract** before the batch finishes, or right-click and choose **Extract Now** once all parts are present.

Extraction writes into the batch folder and can overwrite files there. Leave room for both the archives and the unpacked files. **Cancel** during extraction stops the whole batch's extraction and keeps the archives.

### Check archives

Select a batch or check every part of an archive. Right-click the selection and choose one of these actions.

- **Check Archive Parts** looks for missing or duplicate numbers in queued filenames. It works before downloading. A sequence without gaps could still be missing its last part.
- **Verify Integrity** checks finished files against known sizes and runs a read-only 7-Zip test. You can cancel without changing the queue. A passing test cannot establish who created the archive.

A successful test shows **Completed ✓** or **Extracted ✓** in the queue. A batch
gets a checkmark only when all its files passed. Badges last for this session and
clear if a checked part changes. PlatinumSpoon checks for empty files, HTML
responses, incorrect sizes and damaged ZIP, 7-Zip and RAR headers.

When the check identifies a specific damaged download, review the filenames
and choose **Redownload damaged files**. The app keeps the old copies alongside
the downloads with a `.damaged` suffix. Allow enough room for both copies.
Closing the report leaves the files alone. Files that have changed, belong to
another task, are hidden by a filter or have no recorded ownership cannot be
replaced through this dialog. A general CRC error can span several parts, so
it does not trigger an offer to replace a particular part.

The Gofile picker warns when you leave out a known part, including the last part.
You can still download a subset.

For an automatic check, enable **Tools → Settings → Downloads → Verify archives before Auto-Extract**.
This is off by default. With **Auto-Extract** enabled, PlatinumSpoon tests the batch
with 7-Zip before unpacking. This takes extra time. If a test fails, extraction stops
and the downloaded files stay in place. Hover over the error for details. After
fixing the problem, use **Verify Integrity** again. **Extract Now** runs without
the automatic check.

The checks themselves are read-only. An ambiguous result means the check could not identify a specific bad part. Encrypted archives require a separate password-aware tool.

### Adjust speed and background behavior

In **Tools → Settings → Downloads**, **Max Concurrent Downloads** controls how many files run at once. **Connections per Download** controls how many parts of an eligible file transfer in parallel. If a host keeps rejecting connections, try one file and one connection. **Global Bandwidth Limit** sets a shared budget in kilobytes per second (1 KB/s = 1,000 bytes per second) across active desktop downloads. Set it to **Unlimited** to remove the cap.

In **Tools → Settings → General**, enable **Minimize to system tray when closing** to keep the app running on desktops with a tray. Use **File → Exit** to quit.

**Auto Shutdown** can turn off the computer even if a download failed or was cancelled. Save other work before enabling it.

## Schedule downloads

Open **Tools → Download Scheduler** for the queue, or right-click selected files and choose **Schedule download at specific interval**. Set a one-time or weekly window. For an overnight window such as Friday 23:00 to Saturday 06:00, select Friday.

Keep the app running and the computer awake. Windows also offers a wake option. Cancelled files stay cancelled until you restart them. A browser check may take time to close, but the scheduled transfer pauses at the end of its window.

## Backups and local data

Open **Tools → Statistics...**, then click **Back Up Settings & Stats...**. The JSON backup contains preferences and lifetime totals. Copy your downloads and queue history separately. **Restore Backup...** replaces saved preferences and totals, so use your own backups and check the save directory after changing computers.

To locate the local files, open your home folder (`%USERPROFILE%` on Windows or `~` on Linux and macOS). Show hidden files if necessary. Close PlatinumSpoon before copying queue data.

| File | Contents |
| --- | --- |
| `.platinumspoon_settings.json` | Preferences and schedule |
| `.platinumspoon_settings.json.recovery` | Fallback preferences if the settings file is unreadable. Pending installers are excluded. |
| `.platinumspoon_history.json` | Queue, original links and paths |
| `.platinumspoon_history.json.recovery` | Local copy of the current queue for unreadable history. Invalid individual rows are skipped on startup. |
| `.platinumspoon_stats.json` | Lifetime totals |
| `.platinumspoon_offpeak_report.jsonl` | Scheduled download summaries |
| `.platinumspoon.log` | Diagnostic messages |

Keep each `.segments.json` file beside its unfinished download. It records which parts have arrived. The displayed file size alone can be misleading. If a progress file is damaged, the app stops and keeps the partial file. Use **Force Redownload** for a clean start.

When upgrading from v1.7.1 or earlier, a partial file may lack the information needed to identify it. In that case the app keeps the original and starts a numbered copy. Check available space before resuming large batches.

## Updates

Use **Help → Check for Updates**. Packaged builds also check GitHub automatically.

- **Windows portable** can download an update into the queue. Installation requires internet access to check the ZIP against the release checksum. If verification fails, the app keeps your current version. Choose **Install now** to restart or **Install on next open** to defer it.
- **Linux** users can download the new version in the same format or update through their AUR helper.
- **Source installations** can update their checkout and repeat the [dependency installation](../CONTRIBUTING.md#run-from-source).

## Troubleshooting

**Help → Browser Health** checks local Chromium components and executable permissions.
If the bundled browser is incomplete, PlatinumSpoon skips it and tries an available
system browser. Click the warning for repair instructions. This check does not
start a browser or install software.

| Symptom | What to try |
| --- | --- |
| Nothing starts | Check the intended files and click **Start / Resume**. Adding links alone leaves them queued. |
| A browser check needs attention | Click **Open verification browser** above the queue. The check starts again in a visible window, which closes after the check. Enable **Show the CAPTCHA browser window** to start visible from the beginning. |
| FileKeeper returns HTTP 401 or 503 | Click **Retry** to request a fresh link after a 401. For a 503, wait before trying again. Automatic transfer retries wait at least 15, 30 and 60 seconds respectively. |
| A browser check times out | Under **Tools → Settings → Downloads**, enable **Show the CAPTCHA browser window**, increase **CAPTCHA Solve Timeout**, save and restart the app. Click **Retry** and complete the check. |
| I downloaded a web page | Get the actual file URL or try **Scan Web Page**. Only the [listed hosts](../README.md#supported-hosts) have special handling. |
| An archive will not open | Check that every part completed in the same folder. If available, compare each file with the publisher's checksum. If progress data was lost or a file is damaged, keep a copy and use **Force Redownload** on the affected file. |
| Extraction cannot find a program | Keep the entire release folder together. For source installations, install 7-Zip and restart PlatinumSpoon. |

Still stuck? Select the failed item, click **Copy Error Details** and [report the problem](../CONTRIBUTING.md#report-a-problem). The app omits raw logs and masks URLs. Review the text for other private details before posting.
