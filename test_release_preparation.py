"""Exercise release version checks and note generation without publishing."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import check_versions, release_notes


def test_tag_validation_and_build_identity():
    with TemporaryDirectory() as root, patch.object(check_versions, "ROOT", Path(root)), \
            patch.object(check_versions, "versions", return_value={"app": "1.9.0"}), \
            redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        path = Path(root, "platinumspoon.py")
        source = 'CURRENT_VERSION = "v1.9.0"\nAPP_VERSION = CURRENT_VERSION\n'
        path.write_text(source, encoding="utf-8")
        for tag in ("v1.8.1", "v1.9.0-", "v1.9.0-rc..1", "v1.9.0-rc/1", 'v1.9.0-rc"'):
            assert check_versions.main(["--tag", tag, "--stamp-prerelease"]) == 1
        assert check_versions.main(["--tag", "v1.9.0", "--stamp-prerelease"]) == 0
        assert check_versions.main(["--tag", "v1.9.0-rc1"]) == 0
        assert path.read_text(encoding="utf-8") == source
        assert check_versions.main(["--tag", "v1.9.0-rc.2", "--stamp-prerelease"]) == 0
        stamped = path.read_text(encoding="utf-8")
        assert 'APP_VERSION = "v1.9.0-rc.2"' in stamped
        assert 'CURRENT_VERSION = "v1.9.0"' in stamped


def test_release_notes_use_candidate_links_and_only_matching_section():
    with TemporaryDirectory() as root:
        changelog = Path(root, "CHANGELOG.md")
        changelog.write_text("## [v1.9.0]\n[Guide](docs/usage.md)\n## [v1.8.1]\nPrevious\n",
                             encoding="utf-8")
        for tag in ("v1.9.0", "v1.9.0-rc1"):
            result = StringIO()
            with redirect_stdout(result):
                assert release_notes.main([tag, "--changelog", str(changelog)]) == 0
            assert f"/blob/{tag}/docs/usage.md" in result.getvalue()
            assert "Previous" not in result.getvalue()


if __name__ == "__main__":
    for name, test in sorted(globals().copy().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
