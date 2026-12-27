# Archive verification engine

**Status — v1.8 feature, implemented on `feature/archive-verification`.**
Qt-free, standard-library-only, read-only module `archive_verification.py`
with standalone tests (`test_archive_verification.py`,
`test_archive_verification_7z.py`). The GUI (owned by GLM) is the intended
next consumer; this file is the integration contract.

## What it does

- `analyze_filenames(files)` — *before downloading*: group the queued
  filenames into multipart sets and report missing volume numbers. Pure
  name analysis, no disk access.
- `verify_archive_files(volumes, seven_zip, ...)` — *after downloading*:
  check completed local files (existence, known sizes), then run one
  `7z t` per archive set through the caller-supplied 7-Zip. Never
  extracts, writes, deletes, retries or re-downloads anything.

## Public API

```python
from archive_verification import (
    QueuedFile, analyze_filenames,                      # pre-download
    VolumeInput, verify_archive_files,                  # post-download
    Outcome, SequenceKind, SequenceAnalysis, FilenameAnalysis,
    SetVerification, VerificationResult, SequenceVolume,
)

# Pre-download: which volume numbers is the queue missing?
analysis = analyze_filenames([QueuedFile(folder=t.save_dir, filename=t.filename)
                              for t in tasks])
for s in analysis.sets:
    if s.missing_initial or s.missing_intermediate:
        warn(f"{s.base}: missing volumes {s.missing_filenames} "
             f"(+{s.missing_more} more)")

# Post-download: is the downloaded set intact?
result = verify_archive_files(
    [VolumeInput(t.filepath, t.expected_size) for t in tasks],
    seven_zip,                        # e.g. _find_extractor()[2]
    password=None,                    # set after asking the user
    on_progress=lambda pct: ...,      # overall 0..100 int
    on_set_start=lambda base, entry: ...,
    should_stop=lambda: cancel_flag,
)
for s in result.sets:
    show(s.folder, s.base, s.outcome, s.message, s.notes)
```

`SetVerification` fields: `folder`, `kind`, `base`, `volumes` (supplied
basenames), `entry_volume` (what was tested), `outcome`, `message`
(user-presentable), `missing_volumes`, `damaged_volumes`, `duplicates`,
`notes` (evidence). All names are **basenames** — no absolute paths or
URLs appear in any result, message or note.

## Outcomes and what to do with them

| Outcome | Meaning | Suggest redownload of |
| --- | --- | --- |
| `VERIFIED` | all volumes present, sizes matched where known, 7-Zip read the whole set and every checksum passed | — |
| `MISSING` | `missing_volumes` are absent (not on disk, gap in numbering, or proved by the tool) | the missing ones (queue them) |
| `DAMAGED` | `damaged_volumes` are clearly identified (size mismatch, or tool error naming that volume) | `damaged_volumes` only, **after user confirmation** |
| `AMBIGUOUS` | the set failed but the damaged volume could not be identified | nothing selective — re-verify or redownload the whole set |
| `PASSWORD_REQUIRED` | encrypted; run again with `password=` after asking the user | — |
| `UNSUPPORTED` | 7-Zip could not open it (unknown/unsupported format, or a damaged entry header — indistinguishable) | nothing automatic |
| `TOOL_UNAVAILABLE` | no usable 7-Zip executable was supplied | — |
| `CANCELLED` | `should_stop` fired; nothing was concluded | — |

A passing test proves the set **on disk** is complete and internally
consistent. It does not prove server size metadata was honest for volumes
whose size was unknown, that extraction will succeed for non-integrity
reasons (disk space, path limits, unsupported methods), or that a
different-but-valid archive was not substituted upstream.

## Evidence rules (why a volume is never blamed without evidence)

- A **member-level CRC error** ("CRC Failed : src/file.bin") proves some
  volume in the set is damaged, never which one → `AMBIGUOUS`. The engine
  deliberately does **not** assume the first volume is corrupt.
- A tool error that **names a set volume's basename** → `DAMAGED` for it.
- A **known-size mismatch** on one file → clearly identified damage for
  that file, even when the tool's failure is set-level; if the tool then
  *passes*, the verdict is `VERIFIED` with a "recorded size may be stale"
  note instead.
- **"Unexpected end of archive"** with every supplied size known and
  matching → the next volume (conventional name synthesized) is
  `MISSING`; with unknown sizes the same output honestly stays
  `AMBIGUOUS` (a truncated last volume looks the same).
- **"Cannot open the file as archive"** → `UNSUPPORTED`, with a note that
  a damaged entry header is indistinguishable from an unsupported format.
  The entry volume is never blamed for this.
- Filename analysis never infers a final volume and never claims
  completeness: a consecutive run of parts proves nothing about volumes
  that were never supplied. Only the `7z t` pass establishes completeness.

## GUI integration notes

- **Worker ownership**: the engine is synchronous; the GUI owns the
  thread/worker, the cancel button (`should_stop`), and all dialogs.
  Cancellation kills the subprocess, reaps it, and returns `CANCELLED`
  results — never an exception, never a retry.
- **Tool**: pass the existing discovered 7-Zip (`_find_extractor()[2]`
  in platinumspoon.py). The engine never searches for or launches anything
  else. With no tool, sizes are still checked and remaining sets return
  `TOOL_UNAVAILABLE`.
- **Prompts are impossible**: the engine closes stdin and always passes
  `-p` (empty when no password is given), so an encrypted archive yields
  `PASSWORD_REQUIRED` instead of a hang or a false pass. Ask the user and
  re-run with `password=...`.
- **Progress**: `on_progress` receives the overall percentage (0..100),
  `on_set_start(base, entry_basename)` fires once per set before testing.
- **Redownload**: only `damaged_volumes` (and queued `missing_volumes`)
  are identified precisely enough for selective redownload; the user
  confirms in the GUI. The engine never deletes, retries or downloads.
- **Folders**: the tool reads sibling volumes from the entry volume's
  folder, so pass every file of the batch. Files the grouping does not
  recognize are returned in `ignored` (basenames), not silently dropped.

## Limitations

- Supported multipart naming: `name.partNN.rar` (any padding, mixed case),
  `name.{7z,zip,rar}.NNN`, bare three-digit `name.NNN` splits, plus
  standalone archives (`.rar .zip .7z .iso .tar .gz .xz .zst .tgz .bz2`).
  Old-style `name.rar` + `name.r00…` sets are **not** grouped; bare 4+
  digit suffixes (`backup.2023`) are deliberately not treated as volumes.
- Multipart RAR could not be exercised with real RAR fixtures (7-Zip only
  *reads* RAR), so RAR-set behavior relies on the same `7z t` path; entry
  selection and grouping are covered by the standalone tests, including a
  renamed single-volume `part01.rar` fixture.
- No run timeout: a wedged tool can only be stopped through `should_stop`;
  keep the cancel affordance enabled while verifying.
- `UNSUPPORTED` can also mean a damaged header volume; the note says so,
  but the engine cannot tell them apart.
