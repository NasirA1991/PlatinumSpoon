# PlatinumSpoon v1.7.2 project review

Reviewed on 2026-12-26 against local commit `acd514d` (v1.7.1 plus the dark-theme checkbox readability fix). The findings below describe that snapshot. The fixes were merged in PR #3 and shipped in v1.7.2.

**Release recommendation.** Prioritize reliable completion reporting and protection of existing files. A user can recover from a visible transfer error. A false success is harder to detect, particularly when the app immediately extracts a batch or shuts down.

## Fixes and validation

| Original finding | Change after review |
| --- | --- |
| Interrupted transfers | [Segmented downloads](../segmented.py) save the plan before writing, check complete range coverage and reject ambiguous progress. [Regression tests](../test_segmented.py) cover missing, damaged and inconsistent checkpoints. |
| File collisions | [Destination reservation](../transfer.py) creates new files exclusively, numbers conflicts and checks the recorded file identity before resuming. Legacy partials without identity remain on disk. |
| Worker overlap and destructive actions | The Qt timer tracks each task until its worker exits. Restart waits for pause acknowledgement. File deletion requires idle workers and force restart lists the affected paths. |
| Extraction, scheduling and connectivity | Batches use their full path and extraction considers only queued archive names. Cancelled tasks stay cancelled. Window checks also run after link resolution. The unrelated public connectivity probe was removed. |
| Bandwidth and CLI | Desktop transfers share one rate limiter. The CLI shares file reservation, range and final length checks, preserves resume records and reports failed batches via exit status. |
| Persistence and restore | Settings and history use atomic replacement. The GUI writes update timestamps. Restore validates portable fields, ignores unknown keys and rolls back settings if the statistics write fails. |
| Diagnostics and DLC | Copied errors omit raw logs and mask URLs. DLC key requests use HTTPS. |
| Updates and publishing | The Windows installer checks the version-specific ZIP against GitHub's checksum file before extraction. The publishing workflows require the CI test matrix. |

All 91 checks passed on Linux with Python 3.11, 3.13 and 3.14. The [integration checks](../test_reliability.py) use local files, a loopback server, offscreen Qt and simulated service responses. A separate desktop check paused a 16 MiB transfer, reopened the queue and compared the resumed output byte for byte. The published v1.7.1 Windows ZIP also passed verification and extraction on Linux.

Checks outside the automated suite include native Windows restart and rollback, macOS packaging and live file hosts. Checksums detect mismatches against the published manifest. They do not establish independent publisher identity.

## Original review

The sections below preserve the findings that motivated the v1.7.2 reliability work.

### What to keep

- The Qt-independent modules for scheduling, host classification, segmentation, statistics and extraction make focused tests practical. Continue separating decisions from UI updates.
- The direct downloader checks the starting offset of a resumed response and compares the final byte count when the size is known. Reuse these checks across transports.
- Persistent task IDs already distinguish duplicate URLs across restarts. They provide a good basis for tracking active workers.
- The Linux release workflow launches the bundled app, AppImage and Flatpak in smoke tests. The version checker and release-note generator also catch common release mistakes.

## High priority

### 1. Incomplete segmented downloads can report success

**Reproduced** in [segmented.py](../segmented.py), `_load_state`, `run` and `_finish`. A parallel transfer can write its last bytes early, so the file can have its final length while the middle is missing. The first checkpoint happens after workers start. When an existing checkpoint cannot be decoded or its total differs, the loader falls back to treating the file length as contiguous progress. Even a readable checkpoint can omit ranges.

Using a 32-byte placeholder and a URL that could not be fetched, each of these independent inputs made `run()` return true without a request.

| Progress file contents | Failure |
| --- | --- |
| Truncated JSON | The existing length counted as downloaded bytes. |
| A checkpoint for 64 bytes | The changed total was ignored. |
| Completed ranges covering only bytes 0–7 and 24–31 | The missing middle went unchecked. |

**Fix and acceptance tests.** Persist an initial plan before any parallel write. Require ordered, non-overlapping coverage of the entire file after sorting ranges, with valid positions backed by existing bytes. Preserve ambiguous files for recovery and offer a clean restart. Distinguish sequential partials from interrupted parallel transfers explicitly. Test all three inputs, interruption before the first periodic save, and the normal sequential-to-parallel resume path. Compare bytes against a known local fixture after every successful resume.

### 2. Multiple tasks can share an output file

**Reproduced path collision** in [DownloadTask and MainWindow](../platinumspoon.py). Two different URLs ending in `demo.zip` in the same batch produced the same destination. Manual paste accepts duplicates. File import filters identical URLs but distinct URLs can still resolve to one name. `_adopt_server_filename` can change that name after queuing. Concurrent writes and accidental replacement are risks inferred from the code.

**Fix and acceptance tests.** Reserve the normalized destination before writing and check again after adopting a server name. Offer to rename or skip conflicts. Never treat an unrelated existing file as a confirmed partial just because its length matches. Test duplicate paste, identical basenames from different hosts, server renames and an existing user file. Verify that neither file contents nor progress records are shared.

### 3. An active transfer can be started twice

**Reproduced state transition** in `MainWindow.start_downloads`. Starting a task in `Pausing...` immediately changed it to `Pending` and cleared its pause flag. The same method accepts active browser checks. `download_manager` starts pending tasks based on their status, without tracking the prior worker's exit. A second worker is possible. The timing-dependent write race was not exercised.

**Fix and acceptance tests.** Track one active worker per task ID until it exits. Queue a resume request during pausing and acknowledge cancellation before removing files. Use a blocked fake transfer to test rapid Pause → Start, repeated Start during verification and cancellation during a write. Assert one writer and no late status changes after cancellation.

### 4. Queue actions can discard more data than expected

**Code review.** `force_redownload_selected` decides whether to warn from progress and status. It skips the warning for an errored task even if the file exists, then removes the file and its progress record. `get_selected_tasks` prioritizes checked rows over a different right-clicked row. This combination makes mistakes costly.

**Fix and acceptance tests.** Base the warning on actual files and show the affected destinations. Make destructive actions identify their targets clearly. Test an error with saved bytes, zero recorded progress with an existing file, mixed selections and dismissal of the warning. Dismissal must leave every file intact.

## Other findings

The following observations come from source inspection. Each row includes a proposed verification step.

| Area | User impact and evidence | Suggested change and check |
| --- | --- | --- |
| Archive grouping | `check_extraction` groups by folder label and `extract_folder` uses the first task's directory. Two save locations named Photos can be treated as one. The scanner also considers older archives in that directory. | Group by full destination and select volumes owned by the batch. Test two roots with the same folder name and an unrelated ZIP. |
| Scheduled downloads | `_do_offpeak_open` restarts cancelled tasks. `_offpeak_close` skips active browser checks. A transfer can begin outside the requested window. | Define cancellation as persistent until explicit restart and recheck the window after resolution. Test a check that ends just after the cutoff. |
| Connectivity | [scheduler.py](../scheduler.py) tests a single address, `1.1.1.1:443`. A network that blocks it can still reach the file host. | Report why the queue is waiting and test a reachable local server with the probe unavailable. |
| Bandwidth | `_download_direct_file` has no rate limiter in its single-stream loop. The other paths divide the cap by configured slots, even when slots are idle. | Share a limiter across transports. Measure one and several transfers with and without range support. |
| Settings and history | `save_history` and `save_settings` truncate files before writing. [The updater](../update_logic.py) also writes settings independently. An interrupted save or overlapping update can lose state. | Use a single writer and the temporary-file replacement pattern in [user_stats.py](../user_stats.py). Simulate a failed write and an update check during a preference change. |
| Restore | `read_backup` checks for a dictionary but does not validate individual settings. Restore writes the new values before applying them and reports success even if persistence fails. | Validate types and bounds before replacing state. Test invalid worker counts, unknown preferences and an unwritable destination. |
| CLI | [downloader.py](../downloader.py) derives names independently from the GUI, does not check the returned range start or final length and can exit successfully after failures. | Reuse filename and transfer checks. Test a short response, a wrong offset and a failed batch with a nonzero exit code. |
| Diagnostics | `copy_error_log` includes the original URL and can include unrelated errors. [DLC import](../dlc.py) tries HTTP before HTTPS for the key request. | Redact private data by default, scope logs by task ID and prefer HTTPS. Test with dummy signed links and mocked service responses. |
| Windows updates | `_apply_downloaded_update` checks the extracted layout but does not compare the ZIP to the published checksum. | Check the expected release digest before installation. Test a modified ZIP and a mismatched version while retaining the current installation. |
| Release checks | [CI](../.github/workflows/ci.yml) runs tests independently from [Release](../.github/workflows/release.yml). A failed test can coexist with a published build. | Require the test job before publishing. Run the suite on the packaging Python version as well as the current CI version. Confirm a deliberately failing test prevents publication in a dry run. |

## Implementation order

1. Add regression fixtures for checkpoints and output collisions. Fix those paths before changing the threading model.
2. Move task transitions into a small queue controller. Keep Qt widget access on the GUI thread. Today the background manager reads `extract_checkbox` and mutates tasks shared with UI handlers. Send worker results through signals and test transitions without sleeps.
3. Share the transfer checks across the GUI and CLI. Then address scheduling, persistence and update handling in separate changes. Keep each change independently testable.

## Original verification and limits

- Ran all ten standalone test scripts on Linux with Python 3.14 and 7-Zip. All 76 checks passed. Standard unittest discovery found zero tests.
- Ran dependency, compilation, version and release-note checks. Verified the v1.7.1 asset names against GitHub and both package listings against the AUR.
- Used an isolated home directory, offscreen Qt and a local HTTP server to add a link, start a transfer, compare the saved bytes and confirm one completed download in statistics. Opened the revised tutorial and checked its text and horizontal fit.
- Used disposable files and local task objects for the reproductions above. No live host verification, native Windows or macOS testing, installed package testing, release publishing or full concurrent stress testing was performed.
