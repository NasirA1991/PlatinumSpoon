"""Headless checks for the archive verification engine (no 7-Zip needed).
Run: python test_archive_verification.py

Covers filename grouping and missing-number evidence, the tool-output
classifier against canned 7-Zip texts, and the verification pre-checks
(missing files, size mismatches, duplicate conflicts, cancellation, no
mutation) with an intentionally unusable tool path.
"""
import os
import tempfile
import subprocess
import sys
from unittest.mock import patch

import archive_verification as AV

NOT_A_TOOL = os.path.join(os.sep, "definitely", "not", "a", "tool", "7z")


def _set_for(analysis, folder, base, kind):
    for s in analysis.sets:
        if s.folder == folder and s.base.lower() == base.lower() \
                and s.kind is kind:
            return s
    raise AssertionError(f"no {kind.value} set {base!r} in {folder!r}")


# ---------------------------------------------------------------------------
# analyze_filenames: grouping and missing-number evidence
# ---------------------------------------------------------------------------

def test_analyze_groups_sequences_and_separates_unrelated():
    files = [
        AV.QueuedFile("/dl/game", "Game.7z.001"),
        AV.QueuedFile("/dl/game", "Game.7z.002"),
        AV.QueuedFile("/dl/game", "GAME.7Z.003"),        # mixed case joins in
        AV.QueuedFile("/dl/movie", "Film.zip.001"),      # other folder
        AV.QueuedFile("/dl/movie", "Film.zip.002"),
        AV.QueuedFile("/dl/game", "Game.7z.rar.001"),    # same stem, other kind
        AV.QueuedFile("/dl/game", "game.part1.rar"),      # same stem, rar-part
        AV.QueuedFile("/dl/game", "game.part2.rar"),
        AV.QueuedFile("/dl/game", "setup.exe"),          # not an archive
    ]
    a = AV.analyze_filenames(files)
    sets = {(s.folder, s.kind, s.base.lower()) for s in a.sets}
    assert sets == {
        ("/dl/game", AV.SequenceKind.SPLIT_7Z, "game.7z"),
        ("/dl/movie", AV.SequenceKind.SPLIT_ZIP, "film.zip"),
        ("/dl/game", AV.SequenceKind.SPLIT_RAR, "game.7z.rar"),
        ("/dl/game", AV.SequenceKind.RAR_PART, "game"),
    }, sets
    assert a.ignored == ("setup.exe",), a.ignored
    game = _set_for(a, "/dl/game", "Game.7z", AV.SequenceKind.SPLIT_7Z)
    assert game.numbers_present == (1, 2, 3)
    assert [v.filename for v in game.volumes] == [
        "Game.7z.001", "Game.7z.002", "GAME.7Z.003"]
    assert game.missing_initial == () and game.missing_intermediate == ()
    assert game.missing_filenames == () and game.missing_more == 0
    part = _set_for(a, "/dl/game", "game", AV.SequenceKind.RAR_PART)
    assert part.numbers_present == (1, 2)   # variable padding still groups


def test_analyze_reports_missing_initial_and_intermediate():
    files = [
        AV.QueuedFile("/d", "A.7z.002"),   # initial .001 missing
        AV.QueuedFile("/d", "A.7z.004"),   # intermediate .003 missing
        AV.QueuedFile("/d", "B.part2.rar"),   # part01/part1 missing
        AV.QueuedFile("/d", "B.part03.rar"),
        AV.QueuedFile("/d", "C.001"),          # bare split, gap at .003
        AV.QueuedFile("/d", "C.002"),
        AV.QueuedFile("/d", "C.004"),
    ]
    a = AV.analyze_filenames(files)
    a_set = _set_for(a, "/d", "A.7z", AV.SequenceKind.SPLIT_7Z)
    assert a_set.missing_initial == (1,)
    assert a_set.missing_intermediate == (3,)
    assert a_set.missing_filenames == ("A.7z.001", "A.7z.003")
    b_set = _set_for(a, "/d", "B", AV.SequenceKind.RAR_PART)
    # padding follows the widest observed (part03 -> 2 digits)
    assert b_set.missing_initial == (1,)
    assert b_set.missing_filenames == ("B.part01.rar",)
    c_set = _set_for(a, "/d", "C", AV.SequenceKind.SPLIT_GENERIC)
    assert c_set.missing_intermediate == (3,)
    assert c_set.missing_filenames == ("C.003",)
    # Nothing after the highest number is ever reported: a consecutive run
    # claims nothing about completeness (there is no such field at all).
    assert not hasattr(a_set, "is_complete")
    complete = AV.analyze_filenames([AV.QueuedFile("/d", "D.7z.001"),
                                     AV.QueuedFile("/d", "D.7z.002")])
    d_set = _set_for(complete, "/d", "D.7z", AV.SequenceKind.SPLIT_7Z)
    assert (d_set.missing_initial, d_set.missing_intermediate,
            d_set.missing_more, d_set.missing_filenames) == ((), (), 0, ())


def test_analyze_reports_duplicates():
    a = AV.analyze_filenames([
        AV.QueuedFile("/d", "G.part01.rar"),
        AV.QueuedFile("/d", "g.PART1.rar"),     # same number, other spelling
        AV.QueuedFile("/d", "G.part02.rar"),
        AV.QueuedFile("/d", "G.part02.rar"),    # supplied twice verbatim
    ])
    s = _set_for(a, "/d", "G", AV.SequenceKind.RAR_PART)
    assert s.numbers_present == (1, 2)
    assert s.duplicates == ("G.part01.rar", "G.part02.rar", "g.PART1.rar"), \
        s.duplicates


def test_analyze_large_numbers_are_safe():
    huge = 10 ** 12
    a = AV.analyze_filenames([
        AV.QueuedFile("/d", f"H.part{huge}.rar"),
        AV.QueuedFile("/d", "H.part1.rar"),
    ])
    s = _set_for(a, "/d", "H", AV.SequenceKind.RAR_PART)
    # 1 is present, everything up to the huge number is missing, but only
    # _MAX_MISSING_SHOWN numbers are enumerated and the rest are counted.
    assert len(s.missing_intermediate) == AV._MAX_MISSING_SHOWN
    assert s.missing_intermediate[0] == 2
    assert s.missing_more == huge - 2 - AV._MAX_MISSING_SHOWN
    assert len(s.missing_filenames) == AV._MAX_MISSING_SHOWN
    # Ordinary four-digit names are not mistaken for volumes.
    b = AV.analyze_filenames([AV.QueuedFile("/d", "backup.2023.rar")])
    assert b.ignored == ("backup.2023.rar",) or (
        _set_for(b, "/d", "backup.2023", AV.SequenceKind.STANDALONE))


# ---------------------------------------------------------------------------
# Tool-output classification against canned 7-Zip texts
# ---------------------------------------------------------------------------

def _classify(text, volumes=("Set.7z.001", "Set.7z.002", "Set.7z.003")):
    return AV._classify_tool_failure(text, list(volumes))


def test_classify_password_required():
    outcome, focus, notes = _classify(
        "ERROR: CRC Failed in encrypted file. Wrong password? : src/a.bin\n"
        "ERROR: CRC Failed in encrypted file. Wrong password? : src/b.bin\n")
    assert outcome is AV.Outcome.PASSWORD_REQUIRED and focus == ()
    outcome, _, _ = _classify("ERROR: E.7z\nCannot open encrypted archive. "
                              "Wrong password?\n")
    assert outcome is AV.Outcome.PASSWORD_REQUIRED


def test_classify_unexpected_end_is_ambiguous():
    text = ("ERROR: Set.7z.001\nSet.7z\n"
            "Open ERROR: Cannot open the file as [7z] archive\n"
            "ERRORS:\nUnexpected end of archive\n")
    outcome, focus, notes = _classify(text)
    assert outcome is AV.Outcome.AMBIGUOUS and focus == ()
    # A standalone archive has no "next volume" to synthesize.
    outcome, focus, _ = _classify("ERRORS:\nUnexpected end of data\n",
                                 volumes=("One.zip",))
    assert outcome is AV.Outcome.AMBIGUOUS and focus == ()


def test_classify_cannot_open_is_unsupported_not_damage():
    outcome, focus, notes = _classify(
        "ERROR: Rand.zip\nOpen ERROR: Cannot open the file as [zip] archive\n"
        "ERRORS:\n")
    # Not damage: an unopenable entry is honestly ambiguous between an
    # unsupported format and a damaged header, so no volume is blamed.
    assert outcome is AV.Outcome.UNSUPPORTED and focus == ()
    assert any("cannot be distinguished" in n for n in notes)


def test_classify_data_errors_do_not_identify_volumes():
    volumes = ("Game.7z.001", "Game.7z.002", "Game.7z.003")
    outcome, focus, _ = _classify(
        "ERROR: Data error in Game.7z.002\n", volumes=volumes)
    assert outcome is AV.Outcome.AMBIGUOUS and focus == ()
    # A member-level CRC error never identifies the damaged volume, and a
    # member whose name merely contains a volume basename is not that volume.
    outcome, focus, notes = _classify(
        "ERROR: CRC Failed : src/Game.7z.002.bin\n", volumes=volumes)
    assert outcome is AV.Outcome.AMBIGUOUS and focus == ()
    outcome, focus, notes = _classify(
        "ERROR: CRC Failed : src/file256.bin\n", volumes=volumes)
    assert outcome is AV.Outcome.AMBIGUOUS and focus == ()
    assert "did not identify" in notes[0]


def test_classify_missing_entry_file():
    outcome, focus, _ = _classify(
        "ERROR: errno=2 : No such file or directory\nNoSuch.7z\n"
        "System ERROR:\nerrno=2 : No such file or directory\n",
        volumes=("NoSuch.7z",))
    assert outcome is AV.Outcome.MISSING and focus == ("NoSuch.7z",)


def test_classify_break_signaled_is_not_verified():
    outcome, _, notes = _classify("\nBreak signaled\n")
    assert outcome is AV.Outcome.AMBIGUOUS
    assert any("Break" in n for n in notes)


def test_quoted_strips_paths_and_noise():
    line = ("  0M Scan/tmp/x/W1/Set.7z.001\b\b\b\b 0% 1 Open\b\b\b  ERROR: "
            "CRC Failed : /tmp/x/W1/src/file256.bin is corrupt")
    scrub = [("/tmp/x/W1/Set.7z.001", "Set.7z.001"),
             ("/tmp/x/W1/", "")]
    out = AV._quoted(line, scrub)
    assert out.startswith("ERROR:") and "/tmp" not in out and "\b" not in out
    assert out == ("ERROR: CRC Failed : src/file256.bin is corrupt")


# ---------------------------------------------------------------------------
# verify_archive_files pre-checks (tool intentionally unusable)
# ---------------------------------------------------------------------------

def _verify(paths, sizes=None, seven_zip=NOT_A_TOOL, **kwargs):
    volumes = [AV.VolumeInput(p, (sizes or {}).get(os.path.basename(p)))
              for p in paths]
    return AV.verify_archive_files(volumes, seven_zip, **kwargs)


def _one(result):
    assert len(result.sets) == 1, result.sets
    return result.sets[0]


def test_implausible_suffixes_are_ignored():
    for digits in ("000", "0" * 5000 + "1", "9" * 5000):
        for name in ("Game.7z." + digits, "Game.part" + digits + ".rar"):
            report = AV.analyze_filenames([AV.QueuedFile("", name)])
            assert report.ignored == (name,) and not report.sets


def test_public_verification_does_not_blame_members_or_infer_tail():
    with tempfile.TemporaryDirectory() as d:
        names = ["Game.7z.001", "Game.7z.002"]
        paths = [os.path.join(d, name) for name in names]
        for path in paths:
            with open(path, "wb") as stream:
                stream.write(b"x")
        for text in ("ERROR: CRC Failed : src/Game.7z.002",
                     "ERROR: CRC Failed : Game.7z.002", "Unexpected end of archive"):
            with patch.object(AV, "_run_tool", return_value=(2, text, False)) as run:
                result = _one(_verify(paths, dict.fromkeys(names, 1), sys.executable))
                assert result.outcome is AV.Outcome.AMBIGUOUS
                assert not result.missing_volumes and not result.damaged_volumes
                assert [arg for arg in run.call_args.args[0] if arg.startswith("-p")] == ["-p"]
                mismatch = _one(_verify(paths, {names[1]: 2}, sys.executable))
                assert mismatch.damaged_volumes == (names[1],)


def test_progress_exception_reaps_writer():
    cmd = [sys.executable, "-c", "import sys; print('12%', flush=True); sys.stdout.write('x'*2000000)"]
    def fail(percent):
        raise RuntimeError("stop progress")
    real = subprocess.Popen
    with patch.object(AV.subprocess, "Popen") as launch:
        children = []
        def spawn(*args, **kwargs):
            child = real(*args, **kwargs)
            children.append(child)
            return child
        launch.side_effect = spawn
        try:
            AV._run_tool(cmd, fail, None)
        except RuntimeError as exc:
            assert str(exc) == "stop progress"
        else:
            raise AssertionError("progress exception swallowed")
        assert children[0].returncode is not None and children[0].stdout.closed


def test_verify_reports_missing_files_without_a_tool():
    with tempfile.TemporaryDirectory() as d:
        present = os.path.join(d, "A.7z.001")
        with open(present, "wb") as f:
            f.write(b"x" * 10)
        r = _verify([present, os.path.join(d, "A.7z.002"),
                    os.path.join(d, "A.7z.004")])
        s = _one(r)
        assert s.outcome is AV.Outcome.MISSING
        # .002/.004 were supplied but are absent; .003 was never supplied
        # and is reported under its conventional name.
        assert s.missing_volumes == ("A.7z.002", "A.7z.003", "A.7z.004")
        assert s.entry_volume == "A.7z.001"   # entry still identified
        # A set whose first volume is absent has no testable entry at all.
        r = _verify([os.path.join(d, "B.part2.rar"),
                     os.path.join(d, "B.part03.rar")])
        s = _one(r)
        assert s.outcome is AV.Outcome.MISSING
        assert s.missing_volumes == ("B.part01.rar", "B.part2.rar",
                                     "B.part03.rar")
        assert s.entry_volume == ""


def test_verify_size_mismatch_is_identified_damage_without_a_tool():
    with tempfile.TemporaryDirectory() as d:
        vol = os.path.join(d, "S.zip")
        with open(vol, "wb") as f:
            f.write(b"x" * 100)
        r = _verify([vol], {"S.zip": 250})
        s = _one(r)
        assert s.outcome is AV.Outcome.DAMAGED
        assert s.damaged_volumes == ("S.zip",)
        assert any("250" in n and "100" in n for n in s.notes), s.notes
        # Matching sizes without a tool stay unverified, not damaged.
        r = _verify([vol], {"S.zip": 100})
        s = _one(r)
        assert s.outcome is AV.Outcome.TOOL_UNAVAILABLE
        assert s.damaged_volumes == ()
        # A directory passed as the tool is equally unusable.
        r = _verify([vol], {"S.zip": 100}, seven_zip=d)
        assert _one(r).outcome is AV.Outcome.TOOL_UNAVAILABLE


def test_verify_duplicate_volume_numbers_are_ambiguous():
    with tempfile.TemporaryDirectory() as d:
        for name in ("D.part01.rar", "D.part02.rar", "D.part2.rar"):
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"x" * 10)
        r = _verify([os.path.join(d, n) for n in
                     ("D.part01.rar", "D.part02.rar", "D.part2.rar")])
        s = _one(r)
        assert s.outcome is AV.Outcome.AMBIGUOUS
        assert set(s.duplicates) == {"D.part2.rar", "D.part02.rar"}
        assert s.damaged_volumes == () and s.missing_volumes == ()
        # The very same path supplied twice is harmless bookkeeping.
        twice = os.path.join(d, "D.part01.rar")
        r = _verify([twice, twice])
        s = _one(r)
        assert s.outcome is AV.Outcome.TOOL_UNAVAILABLE
        assert s.duplicates == ()
        assert any("Supplied more than once" in n for n in s.notes)


def test_verify_wildcard_names_are_not_passed_to_the_tool():
    with tempfile.TemporaryDirectory() as d:
        vol = os.path.join(d, "Arc*hive.zip")
        with open(vol, "wb") as f:
            f.write(b"x" * 10)
        r = _verify([vol])
        s = _one(r)
        assert s.outcome is AV.Outcome.UNSUPPORTED
        assert any("wildcards" in n for n in s.notes)


def test_verify_cancels_without_testing():
    with tempfile.TemporaryDirectory() as d:
        vol = os.path.join(d, "C.zip")
        with open(vol, "wb") as f:
            f.write(b"x" * 10)
        r = _verify([vol], should_stop=lambda: True)
        s = _one(r)
        assert s.outcome is AV.Outcome.CANCELLED and r.cancelled
        assert s.damaged_volumes == () and s.missing_volumes == ()


def test_verify_progress_and_set_callbacks():
    with tempfile.TemporaryDirectory() as d:
        names = []
        with open(os.path.join(d, "P.7z.001"), "wb") as f:
            f.write(b"x" * 10)
        with open(os.path.join(d, "Q.zip"), "wb") as f:
            f.write(b"y" * 10)
        progress = []
        r = _verify([os.path.join(d, "P.7z.001"),
                     os.path.join(d, "Q.zip")],
                    on_progress=progress.append,
                    on_set_start=lambda base, entry: names.append((base, entry)))
        assert len(r.sets) == 2
        assert names == [("P.7z", "P.7z.001"), ("Q", "Q.zip")], names
        assert progress and all(0 <= p <= 100 for p in progress)
        assert progress[-1] == 100


def test_verify_ignores_non_archives_and_empty_input():
    with tempfile.TemporaryDirectory() as d:
        readme = os.path.join(d, "readme.txt")
        with open(readme, "wb") as f:
            f.write(b"hello")
        r = _verify([readme])
        assert r.sets == () and r.ignored == ("readme.txt",)
        r = _verify([])
        assert r.sets == () and r.ignored == () and not r.cancelled


def test_verify_never_mutates_inputs_or_files():
    with tempfile.TemporaryDirectory() as d:
        vol = os.path.join(d, "M.zip")
        with open(vol, "wb") as f:
            f.write(b"original bytes")
        before = open(vol, "rb").read()
        stat_before = os.stat(vol)
        supplied = [AV.VolumeInput(vol, 999)]
        AV.verify_archive_files(supplied, NOT_A_TOOL,
                                on_progress=lambda p: None)
        assert open(vol, "rb").read() == before
        assert os.stat(vol).st_mtime_ns == stat_before.st_mtime_ns
        assert os.listdir(d) == ["M.zip"]          # nothing extracted/written
        assert supplied == [AV.VolumeInput(vol, 999)]  # inputs untouched
        # ... and a cancelled run leaves everything untouched as well.
        AV.verify_archive_files(supplied, NOT_A_TOOL,
                                should_stop=lambda: True)
        assert open(vol, "rb").read() == before
        assert os.listdir(d) == ["M.zip"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
