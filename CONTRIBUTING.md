# Contributing to PlatinumSpoon

First off, thank you for considering contributing to PlatinumSpoon! It's people like you that make such tools better.

## How to Contribute

### 1. Branching strategy
* `main` is the active development branch. Branch off `main` with a descriptive name (for example `feature/add-new-host` or `bugfix/fix-extraction-error`).
* Open pull requests against **`main`**.
* Keep pull requests focused; one feature/fix per PR makes review and the release changelog much easier.

### 2. Making changes
* Follow the existing code style and conventions.
* Keep commits atomic and write clear, concise commit messages.
* Avoid new dependencies unless necessary; if you add one, update `requirements.txt` and the packaging scripts.
* No local compilation is needed: GitHub Actions runs the tests and builds the Linux and Windows packages (the macOS workflow is currently paused).

### 3. Testing
* Run the headless suite before pushing:
  ```sh
  python -m pip install 'cryptography>=42'
  for t in test_*.py; do python "$t" || break; done
  ```
  `test_extraction.py` also needs 7-Zip (`7zip`/`p7zip`) installed.
* Since the app talks to live file hosts, also exercise the affected flow manually (adding links, pausing/resuming, extraction, updates, settings, solver browser).
* If you add UI code, regenerate or update the screenshots with `python scripts/generate_screenshots.py` (or attach a screenshot to the PR).

### 4. Version numbers and the changelog
* Normal PRs do **not** bump the version. Maintainers bump it for a release.
* A release bump updates **all** of these (checked by `python scripts/check_versions.py`):
  * `CURRENT_VERSION` in `platinumspoon.py`
  * the first `<release version="...">` in `packaging/linux/io.github.NasirA1991.PlatinumSpoon.metainfo.xml`
  * the fallback `pkgver=` in `packaging/aur/platinumspoon-git/PKGBUILD.in`
* Add a `## [vX.Y.Z] - YYYY-MM-DD` section to `CHANGELOG.md`; the Release workflow turns it into the GitHub release notes (`python scripts/release_notes.py X.Y.Z`).

### 5. Submitting a pull request
* Push your branch to your fork and open a PR against `main`.
* Describe the problem, the fix and how you tested it. Screenshots are very welcome for UI changes.

### 6. Reporting bugs and requesting features
* Check existing [issues](https://github.com/NasirA1991/PlatinumSpoon/issues) first.
* Open a new issue with steps to reproduce, expected vs. actual behaviour, OS and app version, and relevant log lines (`~/.platinumspoon.log`).

### 7. Releases (maintainers)
See [MAINTAINING.md](MAINTAINING.md) and [packaging/README.md](packaging/README.md). In short: bump the version sources, add the changelog section, push `main`, then push a `v<version>` tag. GitHub Actions runs the tests, builds the Linux/Windows packages, creates the release, attaches checksums and publishes to the AUR when enabled. The Flatpak validation workflow can be dispatched manually or triggered with the `flatpak` PR label.
