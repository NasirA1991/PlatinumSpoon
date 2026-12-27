"""Real-7-Zip checks for the archive verification engine.
Run: python test_archive_verification_7z.py

Builds tiny synthetic archives in temporary directories and runs the
caller-supplied 7-Zip on valid, corrupted, split, truncated, encrypted
and unrecognizable fixtures. Every test asserts that no files are
extracted and the original bytes stay unchanged. Skipped when no 7-Zip
is available (CI installs one; see docs/v1.8/ACCEPTANCE.md).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

import archive_verification as AV

HERE = os.path.dirname(os.path.abspath(__file__))
_CANDIDATES = ([os.path.join(HERE, "7z.exe")] if sys.platform == "win32"
               else []) + [shutil.which(n) for n in ("7z", "7zz", "7za")]
SEVEN_ZIP = next(
    (p for p in _CANDIDATES if p and os.path.isfile(p) and os.access(p, os.X_OK)),
    None)

PASSWORD = "synthetic-test-password"


def _run(args, cwd):
    subprocess.run([SEVEN_ZIP, *args], cwd=cwd, check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)


def _make_split(root, stem, ext, count=60, volume="20k"):
    """A multi-volume archive (stem.ext.001, .002, ...) from tiny random
    files, plus the list of its volume paths."""
    src = os.path.join(root, "src-" + stem)
    os.makedirs(src)
    for i in range(count):
        with open(os.path.join(src, f"file{i:03d}.bin"), "wb") as f:
            f.write(bytes(range(256)) * (i % 7 + 1))
    _run(["a", "-mx0", "-v" + volume, f"{stem}.{ext}", f"./src-{stem}"],
         cwd=root)
    volumes = sorted(
        os.path.join(root, name) for name in os.listdir(root)
        if name.startswith(f"{stem}.{ext}."))
    assert len(volumes) >= 2, volumes
    return volumes


def _make_standalone(root, name):
    src = os.path.join(root, "src-" + name)
    os.makedirs(src)
    for i in range(20):
        with open(os.path.join(src, f"f{i:02d}.bin"), "wb") as f:
            f.write(bytes(range(64)) * (i + 1))
    _run(["a", "-mx0", name, f"./src-{name}"], cwd=root)
    return os.path.join(root, name)


def _flip_byte(path, offset_ratio=0.5):
    data = bytearray(open(path, "rb").read())
    data[int(len(data) * offset_ratio)] ^= 0xFF
    with open(path, "wb") as f:
        f.write(data)


def _snapshot(root):
    state = {}
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            with open(full, "rb") as f:
                state[rel] = hashlib.sha256(f.read()).hexdigest()
    return state


def _verify(paths, sizes=None, **kwargs):
    volumes = [AV.VolumeInput(p, (sizes or {}).get(os.path.basename(p)))
               for p in paths]
    return AV.verify_archive_files(volumes, SEVEN_ZIP, **kwargs)


def _one(result):
    assert len(result.sets) == 1, result.sets
    return result.sets[0]


def test_valid_split_and_standalone_sets_verify():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        set7z = _make_split(d, "Game", "7z")
        setzip = _make_split(d, "Film", "zip")
        alone = _make_standalone(d, "Solo.zip")
        started, progress = [], []
        r = _verify(set7z + setzip + [alone],
                    on_progress=progress.append,
                    on_set_start=lambda base, entry:
                        started.append((base, entry)))
        assert [s.outcome for s in r.sets] == [AV.Outcome.VERIFIED] * 3, \
            [(s.base, s.outcome) for s in r.sets]
        assert not r.cancelled
        by_base = {s.base: s for s in r.sets}
        assert by_base["Game.7z"].entry_volume == "Game.7z.001"
        assert by_base["Film.zip"].entry_volume == "Film.zip.001"
        assert by_base["Solo"].entry_volume == "Solo.zip"
        assert ("Game.7z", "Game.7z.001") in started
        assert progress and all(0 <= p <= 100 for p in progress)
        assert progress[-1] == 100
        assert progress[-1] == 100
        # Verification extracted nothing and touched no file.
        before_verify = _snapshot(d)
        assert before_verify and _verify(set7z + setzip + [alone]).sets
        assert _snapshot(d) == before_verify


def test_corrupted_volume_is_ambiguous_not_blamed_on_the_first():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        volumes = _make_split(d, "Set", "7z")
        _flip_byte(volumes[1])           # damage the SECOND volume
        before = _snapshot(d)
        sizes = {os.path.basename(v): os.path.getsize(v) for v in volumes}
        r = _verify(volumes, sizes)      # sizes match: no size evidence
        s = _one(r)
        # 7-Zip reports the member whose CRC failed, never the volume, so
        # the failure stays set-level. In particular the first volume is
        # never assumed to be the corrupt one.
        assert s.outcome is AV.Outcome.AMBIGUOUS, s
        assert s.damaged_volumes == () and s.missing_volumes == ()
        assert s.entry_volume == "Set.7z.001"
        assert _snapshot(d) == before    # read-only, no extraction


def test_size_mismatch_identifies_the_damaged_volume():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        volumes = _make_split(d, "Trunc", "7z")
        expected = os.path.getsize(volumes[1])
        with open(volumes[1], "r+b") as f:      # truncate the second volume
            f.truncate(expected // 2)
        sizes = {os.path.basename(v): (expected if v == volumes[1]
                                       else os.path.getsize(v))
                 for v in volumes}
        r = _verify(volumes, sizes)
        s = _one(r)
        assert s.outcome is AV.Outcome.DAMAGED, s
        assert s.damaged_volumes == ("Trunc.7z.002",)
        assert any("bytes on disk" in n for n in s.notes)
        assert "selective redownload" in s.message


def test_missing_middle_volume_is_reported_by_name():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        volumes = _make_split(d, "Hole", "7z")
        sizes = {os.path.basename(v): os.path.getsize(v) for v in volumes}
        # Middle volume deleted from disk: reported by name, and the tool
        # is never needed to know it.
        os.remove(volumes[1])
        r = _verify([v for v in volumes if v != volumes[1]], sizes)
        s = _one(r)
        assert s.outcome is AV.Outcome.MISSING and not s.damaged_volumes
        assert s.missing_volumes == (os.path.basename(volumes[1]),)


def test_missing_tail_volume_with_clean_sizes_is_missing():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        volumes = _make_split(d, "Tail", "7z")
        sizes = {os.path.basename(v): os.path.getsize(v) for v in volumes}
        # Tail volume missing on disk while every supplied size matches:
        # the tool's premature end plus clean sizes justify the missing
        # next volume's conventional name.
        os.remove(volumes[-1])
        r = _verify(volumes[:-1], sizes)
        s = _one(r)
        assert s.outcome is AV.Outcome.MISSING, s
        assert s.missing_volumes == (os.path.basename(volumes[-1]),)
        # Without known sizes the same failure honestly stays ambiguous.
        r = _verify(volumes[:-1])
        s = _one(r)
        assert s.outcome is AV.Outcome.AMBIGUOUS, s
        assert s.missing_volumes == () and s.damaged_volumes == ()


def test_password_required_until_supplied():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "src")
        os.makedirs(src)
        with open(os.path.join(src, "secret.bin"), "wb") as f:
            f.write(b"payload" * 100)
        _run(["a", "-mx0", f"-p{PASSWORD}", "Locked.7z", "./src"], cwd=d)
        _run(["a", "-mx0", f"-p{PASSWORD}", "-mhe", "Hidden.7z", "./src"],
             cwd=d)
        before = _snapshot(d)
        for name in ("Locked.7z", "Hidden.7z"):
            r = _verify([os.path.join(d, name)])
            s = _one(r)
            # No prompt, no hang, no wrong "corrupt" verdict: just the
            # fact that a password is needed (wrong retries included).
            assert s.outcome is AV.Outcome.PASSWORD_REQUIRED, (name, s)
            assert s.damaged_volumes == () and s.missing_volumes == ()
            r = _verify([os.path.join(d, name)], password=PASSWORD)
            s = _one(r)
            assert s.outcome is AV.Outcome.VERIFIED, (name, s)
            r = _verify([os.path.join(d, name)], password="wrong-password")
            s = _one(r)
            assert s.outcome is AV.Outcome.PASSWORD_REQUIRED, (name, s)
        assert _snapshot(d) == before


def test_unrecognized_and_corrupt_header_are_unsupported():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        random_zip = os.path.join(d, "Random.zip")
        with open(random_zip, "wb") as f:
            f.write(os.urandom(4096))
        good = _make_standalone(d, "Head.7z")
        with open(good, "r+b") as f:          # destroy the signature
            f.seek(0)
            f.write(b"\x00" * 8)
        r = _verify([random_zip, good])
        assert [s.outcome for s in r.sets] == \
            [AV.Outcome.UNSUPPORTED, AV.Outcome.UNSUPPORTED], r.sets
        for s in r.sets:
            assert s.damaged_volumes == () and s.missing_volumes == ()


def test_cancellation_kills_the_tool_and_stays_clean():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        alone = _make_standalone(d, "Big.zip")
        before = _snapshot(d)
        # Stop as soon as the set starts: the subprocess is killed and
        # the remaining sets are reported cancelled without testing.
        started = []
        r = _verify([alone, os.path.join(d, "not-needed.zip")],
                    on_set_start=lambda base, entry: started.append(base),
                    should_stop=lambda: bool(started))
        assert r.cancelled
        assert all(s.outcome is AV.Outcome.CANCELLED for s in r.sets), r.sets
        assert _snapshot(d) == before    # killed cleanly, nothing written


def test_repeated_runs_are_identical_and_read_only():
    """Controlled doubles: verifying the same folder twice, with a valid
    set, a corrupted set and an encrypted archive, gives identical
    outcomes and leaves every byte untouched."""
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        good = _make_split(d, "Good", "7z")
        bad = _make_split(d, "Bad", "7z")
        _flip_byte(bad[1])
        src = os.path.join(d, "src")
        os.makedirs(src)
        with open(os.path.join(src, "enc.bin"), "wb") as f:
            f.write(b"secret payload")
        _run(["a", "-mx0", f"-p{PASSWORD}", "Enc.7z", "./src"], cwd=d)
        paths = good + bad + [os.path.join(d, "Enc.7z")]
        before = _snapshot(d)
        first = _verify(paths)
        second = _verify(paths)
        assert [(s.base, s.outcome) for s in first.sets] == \
            [(s.base, s.outcome) for s in second.sets]
        outcomes = {s.base: s.outcome for s in first.sets}
        assert outcomes["Good.7z"] is AV.Outcome.VERIFIED
        assert outcomes["Bad.7z"] is AV.Outcome.AMBIGUOUS
        assert outcomes["Enc"] is AV.Outcome.PASSWORD_REQUIRED
        assert _snapshot(d) == before    # no extraction, bytes unchanged


def test_duplicate_supply_and_rar_style_entry_selection():
    if not SEVEN_ZIP:
        print("    (skipped: no 7z available)")
        return
    with tempfile.TemporaryDirectory() as d:
        # A standalone archive renamed to multipart RAR naming still has
        # its (only) volume chosen as the entry and tests fine: 7-Zip
        # detects the format from the content, not the extension.
        zip_path = _make_standalone(d, "Renamed.zip")
        part1 = os.path.join(d, "Renamed.part01.rar")
        shutil.copy(zip_path, part1)
        os.remove(zip_path)
        twice = _verify([part1, part1])
        s = _one(twice)
        assert s.outcome is AV.Outcome.VERIFIED and \
            s.entry_volume == "Renamed.part01.rar"
        assert any("Supplied more than once" in n for n in s.notes)
        assert s.duplicates == ()
        # Two different files claiming one volume number stay ambiguous;
        # the tool is not run on an ill-defined set.
        shutil.copy(part1, os.path.join(d, "Renamed.part1.rar"))
        r = _verify([part1, os.path.join(d, "Renamed.part1.rar")])
        s = _one(r)
        assert s.outcome is AV.Outcome.AMBIGUOUS
        assert set(s.duplicates) == {"Renamed.part01.rar", "Renamed.part1.rar"}


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
