"""Offline archive verification engine (Qt-free, standard library only).

Two read-only helpers for the download pipeline:

* :func:`analyze_filenames` inspects the filenames a queue is *about* to
  download and reports gaps inside known multipart sequences
  (``name.partNN.rar``, ``name.7z.001``, ``name.zip.001``, ``name.rar.001``
  and bare three-digit splits like ``name.001``). It works from names
  alone, before anything is on disk, and never claims a set is complete:
  a consecutive run of parts proves nothing about volumes that were never
  supplied.
* :func:`verify_archive_files` checks *completed local files*: known sizes
  first, then one ``7z t`` run (no extraction) per archive set through a
  caller-supplied 7-Zip executable. It never writes, deletes, retries or
  re-downloads anything, and source files are left untouched.

Boundary rules agreed for this milestone:

* No Qt, no network, no download-engine or GUI imports. The GUI owns
  worker threads, progress display and confirmation dialogs; this module
  only computes typed results.
* No specific volume is blamed unless the evidence names it: a known-size
  mismatch on that file, or a tool error naming that volume's basename. A
  failed test is never attributed to the entry volume or to an archived
  member's filename - a member-level CRC error proves that *some* volume in
  the set is damaged, never which one.
* Diagnostics carry basenames only - never absolute paths or URLs.

The tool-output classification was written against observed 7-Zip
behavior; docs/archive-verification.md holds the full mapping table and
the GUI integration notes.
"""
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable, List, Optional, Tuple

__all__ = [
    "Outcome", "SequenceKind", "QueuedFile", "SequenceVolume",
    "SequenceAnalysis", "FilenameAnalysis", "VolumeInput", "SetVerification",
    "VerificationResult", "analyze_filenames", "verify_archive_files",
]

# Hide the console window the tool would otherwise open on Windows.
_CREATIONFLAGS = 0x08000000 if sys.platform == "win32" else 0
_PERCENT_RE = re.compile(rb"(\d{1,3})%")
# Bounded capture of tool output: enough to classify long error listings,
# harmless if a tool misbehaves and floods.
_OUTPUT_CAP = 256 * 1024
# How many missing volume numbers to enumerate before summarizing the rest.
_MAX_MISSING_SHOWN = 50

# Standalone (single-volume) archive extensions, mirroring the app's own
# archive lists in platinumspoon.py.
STANDALONE_EXTENSIONS = (
    ".rar", ".zip", ".7z", ".iso", ".tar", ".gz", ".xz", ".zst", ".tgz", ".bz2",
)

# name.partNN.rar  (padding may vary between volumes of one set)
_RAR_PART_RE = re.compile(r"^(?P<base>.+)\.part(?P<num>\d+)\.rar$",
                           re.IGNORECASE)
# name.7z.001 / name.zip.001 / name.rar.001 (3+ digit numeric suffix)
_SPLIT_RE = re.compile(r"^(?P<base>.+)\.(?P<ext>7z|zip|rar)\.(?P<num>\d{3,})$",
                       re.IGNORECASE)
# Bare three-digit split part: name.001 (exactly three digits, so ordinary
# names like "backup.2023" are not mistaken for volumes).
_BARE_SPLIT_RE = re.compile(r"^(?P<base>.+)\.(?P<num>\d{3})$", re.IGNORECASE)

# Tool-output evidence patterns (7-Zip / p7zip, observed on 7-Zip 26.06).
_PASSWORD_RE = re.compile(r"wrong password|enter password|cannot open encrypted",
                           re.IGNORECASE)
_BREAK_RE = re.compile(r"break signaled", re.IGNORECASE)
_UNEXPECTED_END_RE = re.compile(r"unexpected end of (?:archive|data|file)",
                                re.IGNORECASE)
_CANNOT_OPEN_RE = re.compile(r"cannot open the file as\b.*archive", re.IGNORECASE)
_NO_SUCH_FILE_RE = re.compile(r"errno=2\b|no such file", re.IGNORECASE)
_DATA_ERROR_RE = re.compile(
    r"crc (?:failed|error)|data error|headers? error|is corrupt", re.IGNORECASE)


class Outcome(Enum):
    """What verification established for one archive set.

    VERIFIED          every supplied volume was present, sizes matched where
                      known, and 7-Zip read the whole set with every archived
                      member's checksum passing,
    MISSING           a volume the set needs is not there (absent from disk,
                      a gap in the numbering, or proved absent by the tool),
    DAMAGED           confirmed damage with clearly identified file(s) - a
                      known-size mismatch on that file, or a tool error
                      naming that volume's basename,
    AMBIGUOUS         the set failed verification but the damaged volume
                      could not be identified (set-level failure),
    PASSWORD_REQUIRED the archive is encrypted and no usable password was
                      supplied,
    UNSUPPORTED       the archive could not be tested by this 7-Zip build
                      (or a volume name is unsafe to pass to the tool),
    TOOL_UNAVAILABLE  no usable 7-Zip executable was supplied,
    CANCELLED         stopped by the caller before or during the test.
    """

    VERIFIED = "verified"
    MISSING = "missing"
    DAMAGED = "damaged"
    AMBIGUOUS = "ambiguous"
    PASSWORD_REQUIRED = "password-required"
    UNSUPPORTED = "unsupported"
    TOOL_UNAVAILABLE = "tool-unavailable"
    CANCELLED = "cancelled"


class SequenceKind(Enum):
    """Which multipart naming convention a set uses."""

    RAR_PART = "rar-part"            # name.partNN.rar
    SPLIT_7Z = "split-7z"            # name.7z.NNN
    SPLIT_ZIP = "split-zip"          # name.zip.NNN
    SPLIT_RAR = "split-rar"          # name.rar.NNN
    SPLIT_GENERIC = "split-generic"  # bare name.NNN (three digits)
    STANDALONE = "standalone"        # single-volume archive


# ---------------------------------------------------------------------------
# Filename classification and grouping (shared by both public functions)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class QueuedFile:
    """One file whose name should be analyzed before downloading.

    ``folder`` is the download folder (or "" when unknown); files in
    different folders are never grouped into one set.
    """

    folder: str
    filename: str


@dataclass(frozen=True)
class _NameParts:
    """Parsed shape of one archive-like filename."""

    base: str               # display base ("Game" or "Game.7z")
    key_base: str           # case-folded base for grouping
    kind: SequenceKind
    number: Optional[int]   # volume number, None for standalone archives
    padding: int            # digits in the numeric suffix as written


def _classify_filename(name):
    """Parse one filename into its multipart shape, or None when it is not
    a recognizable archive volume name."""
    match = _SPLIT_RE.match(name)
    if match:
        base = match.group("base") + "." + match.group("ext")
        kind = {"7z": SequenceKind.SPLIT_7Z,
                "zip": SequenceKind.SPLIT_ZIP,
                "rar": SequenceKind.SPLIT_RAR}[match.group("ext").lower()]
        num = match.group("num")
        return _NameParts(base, base.lower(), kind, int(num), len(num))
    match = _RAR_PART_RE.match(name)
    if match:
        num = match.group("num")
        return _NameParts(match.group("base"), match.group("base").lower(),
                          SequenceKind.RAR_PART, int(num), len(num))
    match = _BARE_SPLIT_RE.match(name)
    if match:
        num = match.group("num")
        return _NameParts(match.group("base"), match.group("base").lower(),
                          SequenceKind.SPLIT_GENERIC, int(num), len(num))
    stem, ext = os.path.splitext(name)
    if ext.lower() in STANDALONE_EXTENSIONS and stem:
        return _NameParts(stem, name.lower(), SequenceKind.STANDALONE, None, 0)
    return None


@dataclass
class _Volume:
    """One grouped volume (internal, shared by both public functions)."""

    filename: str                    # basename as supplied
    number: Optional[int]            # volume number, None for standalone
    padding: int
    path: Optional[str] = None       # absolute path (verify only)
    known_size: Optional[int] = None  # expected size (verify only)
    on_disk: Optional[bool] = None
    found_size: Optional[int] = None


@dataclass
class _Set:
    """One archive set under construction (internal)."""

    folder: str
    kind: SequenceKind
    key_base: str
    base: str               # display base, from the first volume seen
    volumes: List[_Volume] = field(default_factory=list)
    padding: int = 0

    @property
    def sort_key(self):
        return (self.folder, self.base.lower(), self.kind.value)

    def numbers(self):
        """Sorted unique volume numbers (empty for standalone sets)."""
        return sorted({v.number for v in self.volumes if v.number is not None})


def _synth_name(archive_set, number):
    """The basename a volume with this number would conventionally take,
    given the naming observed in this set (the server may of course spell
    it with different padding or case)."""
    digits = str(number).zfill(archive_set.padding)
    if archive_set.kind is SequenceKind.RAR_PART:
        return f"{archive_set.base}.part{digits}.rar"
    return f"{archive_set.base}.{digits}"


def _group_volumes(items):
    """Group classified items into sets. ``items`` yields tuples of
    (folder, filename, _NameParts, path, known_size); path and known_size
    are None for the name-only analysis. Returns (sets, ignored filenames)."""
    groups = {}
    ignored = []
    for folder, filename, parts, path, known_size in items:
        if parts is None:
            ignored.append(filename)
            continue
        key = (folder, parts.key_base, parts.kind)
        group = groups.get(key)
        if group is None:
            group = groups[key] = _Set(folder, parts.kind, parts.key_base,
                                       parts.base)
        group.volumes.append(_Volume(filename, parts.number, parts.padding,
                                      path, known_size))
        group.padding = max(group.padding, parts.padding)
    for group in groups.values():
        group.volumes.sort(key=lambda v: (v.number is None,
                                          v.number if v.number is not None else 0,
                                          v.filename.lower()))
    ordered = [groups[key] for key in
               sorted(groups, key=lambda k: (k[0], k[1], k[2].value))]
    return ordered, tuple(sorted(set(ignored)))


def _missing_numbers(present):
    """(initial, intermediate, more) missing volume numbers, given the
    sorted unique numbers that exist. Numbering conventionally starts at
    1, so numbers before the first present one are missing; nothing is
    inferred after the highest number present - a consecutive list never
    proves a set complete. At most ``_MAX_MISSING_SHOWN`` numbers are
    enumerated and the rest are counted, so huge numeric suffixes cost
    O(1), never a huge list."""
    shown = []
    more = 0

    def gap(lo, hi):
        nonlocal more
        count = hi - lo
        if count <= 0:
            return
        room = _MAX_MISSING_SHOWN - len(shown)
        take = min(count, room) if room > 0 else 0
        if take:
            shown.extend(range(lo, lo + take))
        more += count - take

    if present:
        gap(1, present[0])
        for a, b in zip(present, present[1:]):
            gap(a + 1, b)
    first = present[0] if present else 0
    initial = tuple(n for n in shown if n < first)
    return initial, tuple(n for n in shown if n >= first), more


def _repeated_names(volumes):
    """Filenames whose volume number is supplied more than once, in any
    spelling (name-only analysis: any duplicate supply is worth a look,
    even when both entries spell the volume identically)."""
    by_number = {}
    for vol in volumes:
        by_number.setdefault(vol.number, []).append(vol.filename)
    names = set()
    for group in by_number.values():
        if len(group) > 1:
            names.update(group)
    return tuple(sorted(names))


def _conflicting_names(volumes):
    """Filenames whose volume number is claimed by more than one distinct
    file on disk (verification: the same path supplied twice is harmless
    bookkeeping, two different files cannot both be the volume)."""
    by_number = {}
    for vol in volumes:
        by_number.setdefault(vol.number, []).append(vol)
    names = set()
    for group in by_number.values():
        if len({v.path for v in group}) > 1:
            names.update(v.filename for v in group)
    return tuple(sorted(names))


# ---------------------------------------------------------------------------
# analyze_filenames: pre-download numbering analysis
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SequenceVolume:
    """One supplied volume of a multipart sequence (or a standalone file)."""

    filename: str           # basename as supplied
    number: Optional[int]   # volume number, None for standalone archives


@dataclass(frozen=True)
class SequenceAnalysis:
    """Numbering analysis for one archive set, from names alone.

    ``missing_filenames`` are the conventional names for the missing volume
    numbers (observed base and padding); the server may spell them
    differently. ``missing_initial`` / ``missing_intermediate`` enumerate
    at most ``_MAX_MISSING_SHOWN`` numbers; ``missing_more`` counts the
    rest. A set with no missing numbers is *not* thereby complete: nothing
    computed here can know whether further volumes were simply never
    supplied, so completeness is never claimed.
    """

    folder: str
    kind: SequenceKind
    base: str
    volumes: Tuple[SequenceVolume, ...]
    numbers_present: Tuple[int, ...]
    missing_initial: Tuple[int, ...]
    missing_intermediate: Tuple[int, ...]
    missing_more: int
    missing_filenames: Tuple[str, ...]
    duplicates: Tuple[str, ...]

    def __repr__(self):
        missing = len(self.missing_initial) + len(self.missing_intermediate)
        return (f"SequenceAnalysis(folder={self.folder!r}, "
                f"kind={self.kind.value!r}, base={self.base!r}, "
                f"volumes={len(self.volumes)}, missing={missing}"
                f"+{self.missing_more}, duplicates={len(self.duplicates)})")


@dataclass(frozen=True)
class FilenameAnalysis:
    """All archive sets found among the supplied filenames."""

    sets: Tuple[SequenceAnalysis, ...]
    ignored: Tuple[str, ...]   # supplied names that are not archive volumes

    def __repr__(self):
        return (f"FilenameAnalysis(sets={len(self.sets)}, "
                f"ignored={len(self.ignored)})")


def analyze_filenames(files: Iterable[QueuedFile]) -> FilenameAnalysis:
    """Analyze supplied filenames BEFORE downloading for missing numbers
    within known multipart sequences.

    Supports ``name.partNN.rar`` with any padding, ``name.7z.001``,
    ``name.zip.001``, ``name.rar.001`` and bare three-digit ``name.001``
    splits, with mixed case and per-volume padding differences. Files in
    different folders, or with different bases or kinds, form separate
    sets; unrelated archives and folders are never merged.

    Reports missing initial parts (numbering conventionally starts at 1)
    and gaps between supplied numbers, enumerating at most
    ``_MAX_MISSING_SHOWN`` of them and counting the rest, so huge numeric
    suffixes never allocate huge lists. Duplicates - two filenames claiming
    the same number, in any spelling - are reported as such. The final
    volume is never inferred and completeness is never claimed from a
    consecutive list alone.

    Pure and read-only: no disk access, no network, no state.
    """
    sets, ignored = _group_volumes(
        (qf.folder, qf.filename, _classify_filename(qf.filename), None, None)
        for qf in files)
    analyses = []
    for archive_set in sorted(sets, key=lambda s: s.sort_key):
        present = archive_set.numbers()
        initial, intermediate, more = _missing_numbers(present)
        analyses.append(SequenceAnalysis(
            folder=archive_set.folder,
            kind=archive_set.kind,
            base=archive_set.base,
            volumes=tuple(SequenceVolume(v.filename, v.number)
                          for v in archive_set.volumes),
            numbers_present=tuple(present),
            missing_initial=initial,
            missing_intermediate=intermediate,
            missing_more=more,
            missing_filenames=tuple(_synth_name(archive_set, n)
                                    for n in initial + intermediate),
            duplicates=_repeated_names(archive_set.volumes),
        ))
    return FilenameAnalysis(tuple(analyses), ignored)


# ---------------------------------------------------------------------------
# Tool runner and output classification
# ---------------------------------------------------------------------------

def _run_tool(cmd, on_percent, should_stop):
    """Run the test command, returning (returncode, output_text, stopped).

    Output is captured into a bounded buffer (its last ``_OUTPUT_CAP``
    bytes); progress percentages are forwarded while the tool reports them.
    ``should_stop`` kills the process (polled every 0.2 s, so it works even
    when the tool prints nothing). The process is always reaped and its
    pipe closed before returning.
    """
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=_CREATIONFLAGS,
    )
    stopped = threading.Event()
    if should_stop is not None:
        def watch():
            while proc.poll() is None:
                if should_stop():
                    stopped.set()
                    proc.kill()
                    return
                time.sleep(0.2)
        threading.Thread(target=watch, daemon=True).start()
    buffer = b""
    try:
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            buffer = (buffer + chunk)[-_OUTPUT_CAP:]
            if on_percent is not None:
                found = _PERCENT_RE.findall(chunk)
                if found:
                    on_percent(min(100, int(found[-1])))
    finally:
        if stopped.is_set() and proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()
    return proc.returncode, buffer.decode("utf-8", "replace"), stopped.is_set()


def _quoted(text, scrub=(), limit=80):
    """A short, cleaned quote of a tool line for notes and messages.

    Starts at the first 'ERROR' marker (tool progress noise precedes it on
    the same physical line), strips control characters, and replaces every
    known absolute path with its basename so diagnostics never expose
    paths. ``scrub`` is an iterable of (find, replace) pairs."""
    line = text
    marker = line.upper().find("ERROR")
    if marker >= 0:
        line = line[marker:]
    line = "".join(ch if ch >= " " or ch == "\t" else " " for ch in line)
    for find, replace in sorted(scrub, key=lambda p: -len(p[0])):
        line = line.replace(find, replace)
    line = " ".join(line.split())
    if len(line) > limit:
        line = line[:limit - 1] + "…"
    return line


def _first_data_error_line(text):
    for line in text.splitlines():
        if _DATA_ERROR_RE.search(line):
            return line
    return None


def _name_in_text(basename, text):
    """True when the volume basename appears as a standalone filename
    token in the text (so 'src/Game.7z.002.bin' does not match
    'Game.7z.002')."""
    pattern = r"(?<![\w.\-])" + re.escape(basename) + r"(?![\w.\-])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _classify_tool_failure(text, volume_basenames, next_missing_name,
                           sizes_verified, scrub=()):
    """Map a failed ``7z t`` run to an evidence-based outcome.

    ``volume_basenames``: every volume basename of the set.
    ``next_missing_name``: the conventional name of the volume after the
    highest supplied number, or None when the set has no numbering.
    ``sizes_verified``: True when every supplied volume was present with a
    known size that matched - which rules out truncation and makes a
    premature end attributable to a missing volume. ``scrub``: path
    replacements applied to quoted tool lines.

    Returns (outcome, focus_basenames, notes). ``focus`` holds the
    basenames the outcome is about: the damaged volume(s) for DAMAGED, the
    missing volume name(s) for MISSING, empty otherwise. Attribution
    rules: damage is pinned on a volume only when the tool's error line
    names that volume's basename; a member-level CRC error never is - it
    only proves some volume in the set is damaged. The entry volume is
    never blamed merely for being the entry point (7-Zip reports several
    failure kinds against whatever file it was asked to open).
    """
    notes = []
    if _PASSWORD_RE.search(text):
        return Outcome.PASSWORD_REQUIRED, (), notes
    if _BREAK_RE.search(text):
        notes.append("7-Zip stopped early ('Break signaled'); nothing was "
                     "verified.")
        return Outcome.AMBIGUOUS, (), notes

    if _UNEXPECTED_END_RE.search(text):
        if next_missing_name and sizes_verified:
            notes.append("7-Zip reached the end of the supplied volumes "
                         "before the archive's end marker, and every "
                         "supplied volume matched its known size, so the "
                         "next volume is missing.")
            return Outcome.MISSING, (next_missing_name,), notes
        notes.append("7-Zip reached the end of the archive data prematurely: "
                     "the set is truncated or a volume is missing; the "
                     "volume at fault could not be identified.")
        return Outcome.AMBIGUOUS, (), notes

    if _CANNOT_OPEN_RE.search(text):
        notes.append("This can mean the format is beyond this 7-Zip build, "
                     "or that the entry volume's header is damaged; the two "
                     "cannot be distinguished from the tool's output.")
        return Outcome.UNSUPPORTED, (), notes

    if _NO_SUCH_FILE_RE.search(text):
        for name in volume_basenames:
            if _name_in_text(name, text):
                notes.append(f"7-Zip could not open {name!r}: the file "
                             "disappeared or cannot be read.")
                return Outcome.MISSING, (name,), notes

    named = []
    for line in text.splitlines():
        if not _DATA_ERROR_RE.search(line):
            continue
        for name in volume_basenames:
            if name not in named and _name_in_text(name, line):
                named.append(name)
    if named:
        notes.append("7-Zip reported a data error naming this volume.")
        return Outcome.DAMAGED, tuple(named), notes

    error_line = _first_data_error_line(text)
    if error_line:
        notes.append(f"7-Zip reported data errors (e.g. "
                     f"{_quoted(error_line, scrub)!r}) but did not identify "
                     "which volume is damaged: the name in the error is an "
                     "archived member, and its data may span volumes.")
        return Outcome.AMBIGUOUS, (), notes

    notes.append("7-Zip failed with an unrecognized error; the set was not "
                 "verified.")
    return Outcome.AMBIGUOUS, (), notes


def _tool_path(seven_zip):
    """Absolute path of a usable 7-Zip executable, or None."""
    if not isinstance(seven_zip, str) or not seven_zip.strip():
        return None
    path = os.path.abspath(seven_zip)
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        return None
    return path


# ---------------------------------------------------------------------------
# verify_archive_files: size checks + one `7z t` run per set
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class VolumeInput:
    """One completed local file to verify.

    ``known_size`` is the size the download was expected to produce (the
    server's content length), when the caller knows it.
    """

    path: str
    known_size: Optional[int] = None


@dataclass(frozen=True)
class SetVerification:
    """Verification result for one archive set.

    All names are basenames - no absolute paths or URLs appear here, in
    any field or in ``message``. ``missing_volumes`` lists the basenames
    the set needs but could not be tested with; ``damaged_volumes`` lists
    basenames with clearly identified damage - only these are candidates
    for a selective redownload. ``notes`` carries supporting evidence and
    caveats.
    """

    folder: str
    kind: SequenceKind
    base: str
    volumes: Tuple[str, ...]
    entry_volume: str
    outcome: Outcome
    message: str
    missing_volumes: Tuple[str, ...] = ()
    damaged_volumes: Tuple[str, ...] = ()
    duplicates: Tuple[str, ...] = ()
    notes: Tuple[str, ...] = ()

    def __repr__(self):
        return (f"SetVerification(folder={self.folder!r}, "
                f"base={self.base!r}, outcome={self.outcome.value!r}, "
                f"missing={len(self.missing_volumes)}, "
                f"damaged={len(self.damaged_volumes)})")


@dataclass(frozen=True)
class VerificationResult:
    """Verification results for every archive set found in the input."""

    sets: Tuple[SetVerification, ...]
    ignored: Tuple[str, ...]   # supplied names that are not archive volumes
    cancelled: bool

    def __repr__(self):
        return (f"VerificationResult(sets={len(self.sets)}, "
                f"ignored={len(self.ignored)}, "
                f"cancelled={self.cancelled})")


def _natural_key(name):
    """Sort key ordering embedded numbers by value (part2 before part03)."""
    return [int(token) if token.isdigit() else token.lower()
            for token in re.split(r"(\d+)", name)]


def _precheck(archive_set):
    """Existence, size and numbering evidence for one set, before any tool
    run. Returns (missing_basenames, size_mismatches, sizes_verified,
    entry, unsafe_names); ``entry`` is (basename, path) of the volume to
    test, or None when no testable entry volume is present."""
    missing = []
    mismatches = []       # (basename, expected, found)
    sizes_verified = True
    unsafe = []

    # Numbering gaps over everything the caller said belongs to the set:
    # a supplied-but-absent volume is reported under its own name, a gap
    # between supplied numbers under the conventional synthesized name.
    supplied = sorted({v.number for v in archive_set.volumes
                       if v.number is not None})
    initial, intermediate, _more = _missing_numbers(supplied)
    for number in initial + intermediate:
        for vol in archive_set.volumes:
            if vol.number == number and not vol.on_disk:
                missing.append(vol.filename)
                break
        else:
            missing.append(_synth_name(archive_set, number))

    for vol in archive_set.volumes:
        if not vol.on_disk:
            if vol.filename not in missing:
                missing.append(vol.filename)
            sizes_verified = False
            continue
        if "*" in vol.filename or "?" in vol.filename:
            unsafe.append(vol.filename)
        if vol.known_size is None:
            sizes_verified = False
        elif vol.found_size != vol.known_size:
            mismatches.append((vol.filename, vol.known_size, vol.found_size))
            sizes_verified = False
    missing.sort(key=_natural_key)

    entry = None
    for vol in archive_set.volumes:
        if vol.on_disk and vol.number == 1:
            entry = (vol.filename, vol.path)
            break
    if entry is None and archive_set.kind is SequenceKind.STANDALONE:
        for vol in archive_set.volumes:
            if vol.on_disk:
                entry = (vol.filename, vol.path)
                break
    return missing, mismatches, sizes_verified, entry, unsafe


def verify_archive_files(volumes: Iterable[VolumeInput],
                         seven_zip: Optional[str], *,
                         password: Optional[str] = None,
                         on_progress: Optional[Callable[[int], None]] = None,
                         on_set_start: Optional[Callable[[str, str], None]] = None,
                         should_stop: Optional[Callable[[], bool]] = None
                         ) -> VerificationResult:
    """Verify completed local archive files, read-only.

    Every archive set among ``volumes`` (grouped by folder and multipart
    naming - the same patterns :func:`analyze_filenames` uses) is checked
    in three steps:

    1. Volumes absent from disk and gaps in the multipart numbering are
       reported as missing; the tool is not run for that set.
    2. Known sizes are compared with the files on disk; a mismatch is
       clearly identified evidence of damage for that file.
    3. Otherwise the caller-supplied ``seven_zip`` executable tests the
       entry volume ONCE with ``7z t`` (no extraction): an argument list
       with no shell, stdin closed and an explicit ``-p`` switch so 7-Zip
       can never prompt or hang, an absolute path so options and @list
       files cannot be injected (volume names containing wildcards are
       refused instead of passed), bounded output capture, progress via
       ``on_progress`` (overall 0-100), per-set notice via
       ``on_set_start(base, entry_basename)``, and ``should_stop`` killing
       the subprocess and cancelling the remaining sets.

    ``password`` (optional) is passed to 7-Zip for encrypted archives; a
    missing or wrong password yields PASSWORD_REQUIRED, never a hang.

    A VERIFIED outcome proves: every supplied volume was present with the
    expected size where one was known, and 7-Zip read the entire set and
    every archived member's checksum passed. It cannot prove that size
    metadata was honest for volumes whose size was unknown, that
    extraction will succeed for reasons unrelated to integrity (disk
    space, path limits, unsupported compression methods), or that a
    valid-but-different archive was not substituted upstream.

    Nothing is written, deleted, retried or re-downloaded; source files
    are left untouched.
    """
    entries = []
    ignored = []
    for volume in volumes:
        path = os.path.abspath(volume.path)
        name = os.path.basename(path)
        parts = _classify_filename(name)
        if parts is None:
            ignored.append(name)
            continue
        known = volume.known_size
        if not isinstance(known, int) or isinstance(known, bool) or known < 0:
            known = None
        entries.append((os.path.dirname(path), name, parts, path, known))

    sets, _ = _group_volumes(entries)

    # Stat every supplied file once (read-only), before any set is judged.
    for archive_set in sets:
        for vol in archive_set.volumes:
            vol.on_disk = os.path.isfile(vol.path)
            vol.found_size = os.path.getsize(vol.path) if vol.on_disk else None

    tool = _tool_path(seven_zip)
    results: List[SetVerification] = []
    cancelled = False
    ordered = sorted(sets, key=lambda s: s.sort_key)
    total = len(ordered)

    def progress(done, percent=None):
        if on_progress is not None and total:
            if percent is None:
                on_progress(min(100, int(done * 100 / total)))
            else:
                on_progress(min(100, int((done + percent / 100) * 100 / total)))

    for index, archive_set in enumerate(ordered):
        if should_stop is not None and should_stop():
            cancelled = True
        if cancelled:
            results.append(_result(
                archive_set, "", Outcome.CANCELLED,
                "Verification was cancelled before this set was tested."))
            continue

        missing, mismatches, sizes_verified, entry, unsafe = \
            _precheck(archive_set)
        duplicates = _conflicting_names(archive_set.volumes)
        supplied_twice = sorted({
            vol.filename for vol in archive_set.volumes
            if sum(1 for other in archive_set.volumes
                   if other.path == vol.path) > 1})
        notes = []
        if supplied_twice:
            notes.append("Supplied more than once: "
                         + ", ".join(supplied_twice) + ".")
        for name, expected, found in mismatches:
            notes.append(f"{name} is {found} bytes on disk but {expected} "
                         "was expected.")

        entry_name = entry[0] if entry else ""
        if on_set_start is not None:
            on_set_start(archive_set.base, entry_name)

        if missing:
            results.append(_result(
                archive_set, entry_name, Outcome.MISSING,
                "This archive set is missing volume(s): " + ", ".join(missing)
                + ". The set cannot be integrity-tested until they are "
                  "present.",
                missing_volumes=missing, duplicates=duplicates, notes=notes))
            progress(index + 1)
            continue

        if duplicates:
            notes.append("Two supplied files claim the same volume number, "
                         "so the set cannot be tested safely: the tool "
                         "might read either one.")
            results.append(_result(
                archive_set, entry_name, Outcome.AMBIGUOUS,
                "This archive set has duplicate volume numbers ("
                + ", ".join(duplicates) + "); resolve them before "
                  "verifying.",
                duplicates=duplicates, notes=notes))
            progress(index + 1)
            continue

        if unsafe:
            notes.append("The volume name contains characters 7-Zip treats "
                         "as wildcards, so it was not passed to the tool.")
            results.append(_result(
                archive_set, entry_name, Outcome.UNSUPPORTED,
                "This archive set was not tested: a volume name contains "
                "characters the tool may treat as wildcards.",
                notes=notes))
            progress(index + 1)
            continue

        if entry is None:
            results.append(_result(
                archive_set, "", Outcome.MISSING,
                "No testable entry volume is present for this set.",
                notes=notes))
            progress(index + 1)
            continue

        if tool is None:
            if mismatches:
                results.append(_result(
                    archive_set, entry_name, Outcome.DAMAGED,
                    "Size mismatch confirmed damage in "
                    + ", ".join(name for name, _, _ in mismatches)
                    + ", and no usable 7-Zip executable was supplied to "
                      "cross-check the content.",
                    damaged_volumes=[n for n, _, _ in mismatches],
                    duplicates=duplicates, notes=notes))
            else:
                results.append(_result(
                    archive_set, entry_name, Outcome.TOOL_UNAVAILABLE,
                    "No usable 7-Zip executable was supplied, so the content "
                    "could not be tested; sizes were checked where known.",
                    duplicates=duplicates, notes=notes))
            progress(index + 1)
            continue

        # Absolute path and explicit switches before the archive name:
        # options and @list files cannot be injected, and prompts are
        # impossible (stdin is closed, -p is always present).
        cmd = [tool, "t", "-y", "-bsp1", "-bso0", "-sccUTF-8",
               ("-p" + password) if password is not None else "-p",
               entry[1]]
        try:
            returncode, output, stopped = _run_tool(
                cmd, lambda percent: progress(index, percent), should_stop)
        except OSError:
            tool = None
            results.append(_result(
                archive_set, entry_name, Outcome.TOOL_UNAVAILABLE,
                "The 7-Zip executable could not be started, so the content "
                "could not be tested.",
                duplicates=duplicates, notes=notes))
            progress(index + 1)
            continue

        if stopped:
            results.append(_result(
                archive_set, entry_name, Outcome.CANCELLED,
                "Verification was cancelled while this set was being tested.",
                duplicates=duplicates, notes=notes))
            cancelled = True
            continue

        if returncode == 0 and not _PASSWORD_RE.search(output) \
                and not _BREAK_RE.search(output):
            verified_notes = notes + [
                "A passing test proves the set on disk is complete and "
                "internally consistent; it cannot detect a different but "
                "valid archive substituted upstream."]
            if mismatches:
                verified_notes.extend(
                    f"{name} is {found} bytes on disk but {expected} was "
                    f"expected; the archive still tested OK, so the recorded "
                    f"size may be stale."
                    for name, expected, found in mismatches)
            results.append(_result(
                archive_set, entry_name, Outcome.VERIFIED,
                f"7-Zip tested {entry_name} and every checksum passed: the "
                "volumes on disk form a complete, internally consistent set.",
                duplicates=duplicates, notes=verified_notes))
            progress(index + 1)
            continue

        volume_basenames = [vol.filename for vol in archive_set.volumes]
        # Replace absolute paths with basenames in any quoted tool line, so
        # diagnostics never expose paths.
        scrub = [(vol.path, vol.filename) for vol in archive_set.volumes]
        scrub.append((archive_set.folder + os.sep, ""))
        next_missing = None
        numbers = archive_set.numbers()
        if numbers and archive_set.kind is not SequenceKind.STANDALONE:
            next_missing = _synth_name(archive_set, numbers[-1] + 1)
        outcome, focus, tool_notes = _classify_tool_failure(
            output, volume_basenames, next_missing, sizes_verified, scrub)
        notes = notes + tool_notes

        if outcome is Outcome.DAMAGED:
            damaged = list(focus)
            for name, _expected, _found in mismatches:
                if name not in damaged:
                    damaged.append(name)
            results.append(_result(
                archive_set, entry_name, Outcome.DAMAGED,
                "Confirmed damage in " + ", ".join(damaged) + ". Only these "
                "files are identified clearly enough for a selective "
                "redownload.",
                damaged_volumes=damaged, duplicates=duplicates, notes=notes))
        elif outcome is Outcome.MISSING:
            results.append(_result(
                archive_set, entry_name, Outcome.MISSING,
                "7-Zip could not complete the test: volume(s) "
                + ", ".join(focus) + " are missing.",
                missing_volumes=focus, duplicates=duplicates, notes=notes))
        elif outcome is Outcome.AMBIGUOUS and mismatches:
            # The tool failed without naming a volume, but a size mismatch
            # clearly identifies a wrong file: damage is confirmed for it.
            results.append(_result(
                archive_set, entry_name, Outcome.DAMAGED,
                "Confirmed damage in "
                + ", ".join(name for name, _, _ in mismatches)
                + " (size mismatch). The tool also reported a set-level "
                  "failure it could not attribute to a volume. Only these "
                  "files are identified clearly enough for a selective "
                  "redownload.",
                damaged_volumes=[n for n, _, _ in mismatches],
                duplicates=duplicates, notes=notes))
        else:
            results.append(_result(
                archive_set, entry_name, outcome,
                _outcome_message(outcome, entry_name, output, scrub, notes),
                duplicates=duplicates, notes=notes))
        progress(index + 1)

    if not cancelled and total:
        progress(total)
    return VerificationResult(tuple(results), tuple(ignored), cancelled)


def _outcome_message(outcome, entry_name, output, scrub=(), notes=()):
    """A user-presentable, basename-only message for a tool outcome."""
    if outcome is Outcome.AMBIGUOUS:
        detail = notes[0] if notes else None
        if detail is None:
            # No classification note: quote the tool's own error line, but
            # never a bare line that merely names the entry volume (7-Zip
            # reports several failure kinds against whatever it was asked
            # to open, which would misattribute the failure to it).
            data_line = _first_data_error_line(output)
            line = (data_line if data_line else
                    next((line for line in output.splitlines()
                           if "ERROR" in line.upper()
                           and entry_name not in line),
                          "an unidentified error"))
            detail = f"7-Zip reported: {_quoted(line, scrub)!r}."
        return ("This archive set failed verification, but the damaged "
                f"volume could not be identified. {detail}")
    if outcome is Outcome.PASSWORD_REQUIRED:
        return ("The archive is encrypted and needs a password before it "
                "can be tested.")
    if outcome is Outcome.UNSUPPORTED:
        return (f"7-Zip could not open {entry_name}: the format may be "
                "unsupported by this 7-Zip build, or the entry volume's "
                "header may be damaged.")
    if outcome is Outcome.TOOL_UNAVAILABLE:
        return ("No usable 7-Zip executable was supplied, so the content "
                "could not be tested.")
    return "Verification of this set did not complete."


def _result(archive_set, entry, outcome, message, missing_volumes=(),
            damaged_volumes=(), duplicates=(), notes=()):
    return SetVerification(
        folder=archive_set.folder,
        kind=archive_set.kind,
        base=archive_set.base,
        volumes=tuple(vol.filename for vol in archive_set.volumes),
        entry_volume=entry,
        outcome=outcome,
        message=message,
        missing_volumes=tuple(missing_volumes),
        damaged_volumes=tuple(damaged_volumes),
        duplicates=tuple(duplicates),
        notes=tuple(notes),
    )
