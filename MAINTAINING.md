# Maintaining PlatinumSpoon

PlatinumSpoon is a community-maintained fork of
[billysams21/SilverSpoon](https://github.com/billysams21/SilverSpoon). This file
records how the fork was assembled, what was deliberately left out, and how to
keep it up to date.

## Repository layout

- `main` — active development branch and default branch.
- `upstream` remote (optional) — `https://github.com/billysams21/SilverSpoon.git`
  for cherry-picking future upstream work.
- `origin` remote — `https://github.com/NasirA1991/PlatinumSpoon.git`.

## Upstream work included through v1.7.1

Changes integrated into this fork from upstream pull requests

- [#55](https://github.com/billysams21/SilverSpoon/pull/55) — Linux Brave detection
- [#54](https://github.com/billysams21/SilverSpoon/pull/54) — RemoteObject unwrap
- [#53](https://github.com/billysams21/SilverSpoon/pull/53) — FuckingFast click solving + browser launch retries
- [#52](https://github.com/billysams21/SilverSpoon/pull/52) — size units, Added column, bar colours, resizable Live Status
- [#39](https://github.com/billysams21/SilverSpoon/pull/39) — updater version tests
- [#37](https://github.com/billysams21/SilverSpoon/pull/37) — DLC container / link-file import

Extra fixes and features:

- Download integrity (upstream issues #43 / #47, published upstream as
  [#56](https://github.com/billysams21/SilverSpoon/pull/56)): Content-Range
  start validation on resume, final file-size verification, removal of corrupt
  oversized partials, 100% progress cap, correct HTTP 416 handling.
- Transient browser/CDP disconnect retry during link resolution (upstream
  issue #32; published upstream as
  [#58](https://github.com/billysams21/SilverSpoon/pull/58)).
- Lifetime download statistics and portable settings/statistics backup
  (upstream issue #42; published upstream as
  [#61](https://github.com/billysams21/SilverSpoon/pull/61)).
- Stale browser profile lock cleanup, safer solver shutdown and fragment-free
  `/go` headers (ideas and code adapted from
  [LordRifqi15/SilverSpoon](https://github.com/LordRifqi15/SilverSpoon)).
- Direct-link copy actions (context menu + **Copy Links** button).
- Queue UX (reversible sorting, safer selection, drag reordering, persistent
  layout; published upstream as
  [#59](https://github.com/billysams21/SilverSpoon/pull/59)).
- System tray, desktop notifications, auto-shutdown, Start with Windows and
  tabbed Settings (inspired by
  [srmtjpg/SilverSpoon-Enhanced](https://github.com/srmtjpg/SilverSpoon-Enhanced);
  published upstream as [#60](https://github.com/billysams21/SilverSpoon/pull/60)).
- Menu/dialog refresh, scrollable Tutorial, buttonless About/Contributing,
  web-page link scanner, in-app changelog viewer and Navy/Coffee/Plum themes
  (published upstream as [#62](https://github.com/billysams21/SilverSpoon/pull/62)).
- Cross-platform release check that opens the release page on Linux/macOS
  while keeping self-install Windows-only (published upstream as
  [#57](https://github.com/billysams21/SilverSpoon/pull/57)).
- macOS browser discovery plus a macOS app/DMG build script (independent manual workflow), Windows portable packaging, Linux AppImage / Flatpak / tarball, AUR `platinumspoon-bin` and `platinumspoon-git`.
- Rebranding, settings/history migration, new icon, rewritten docs and
  screenshots.

These entries describe what shipped in this fork. Check the linked pull requests for their current upstream status.

## Deliberately not merged

- [#38](https://github.com/billysams21/SilverSpoon/pull/38) Dockerized web UI —
  large architectural rewrite that conflicts with the UI PRs; keep it separate
  until upstream reviews it.
- [#34](https://github.com/billysams21/SilverSpoon/pull/34) CAPTCHA auto-solver
  via a Chrome Web Store extension — adds an external extension dependency.
- [#1](https://github.com/billysams21/SilverSpoon/pull/1) `build_exe.bat` —
  obsolete; the current build script already avoids the hardcoded Python path.
- Other forks: BrassFork's BitTorrent client and SilverSpoon-Reforged's full
  restructure were not adopted wholesale. Its useful queue/UI/notification
  ideas were ported, as were Enhanced's tray, notifications, auto-shutdown,
  Start with Windows, sorting, settings, dialog and theme work. Reforged's
  SeleniumBase path is intentionally excluded because SilverSpoon already has
  a built-in nodriver-based solver.

## Pulling future upstream changes

```sh
git remote add upstream https://github.com/billysams21/SilverSpoon.git  # once
git fetch upstream
git switch -c integrate-upstream main
# Review the upstream changes and cherry-pick the selected commits.
```

Review upstream PRs/issues the same way: merge what is clearly useful, resolve
conflicts carefully, run the tests, and update `CHANGELOG.md`.

## Releasing

1. Update the version in `platinumspoon.py`, the metainfo release and the
   fallback `pkgver` in `packaging/aur/platinumspoon-git/PKGBUILD.in`.
2. Add the matching section to `CHANGELOG.md`.
3. Run `python scripts/check_versions.py` and
   `python scripts/release_notes.py <version>`.
4. Run the [test suite](CONTRIBUTING.md#test-your-changes), commit and push `main`.
   Check that CI passed for the exact commit you plan to tag. The release
   and AUR workflows also require the reusable CI tests before publication.
5. Push a tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.

After tagging, check the [release assets](packaging/README.md#release-assets)
and compare the uploaded files against `SHA256SUMS`. Test launching the packaged
app, adding a direct link and extracting a small archive. Verify both AUR jobs
if publishing is enabled.

The optional Flatpak validation workflow runs on manual dispatch or a PR
labelled `flatpak`. See [packaging](packaging/README.md) for macOS builds,
[AUR setup](packaging/README.md#aur-setup) and [screenshots](packaging/README.md#screenshots).

### README downloads

**Refresh README downloads** reads the latest stable GitHub release after the
Release workflow finishes, on release publication or edits, and every four
hours. It commits only changed download instructions and links in `README.md`
to `main`. The Actions token needs permission to push to that branch.

Keep the Windows, Linux and source filenames consistent with the
[release asset list](packaging/README.md#release-assets). A missing required
file or checksum, a conflicting digest or an older version stops the update.
Each Mac download appears once its file and checksum are both published.
After attaching Mac builds and updating `SHA256SUMS`, use **Run workflow**
on `main` for an immediate refresh or wait for the scheduled check.

To preview locally with the GitHub CLI, run `python scripts/readme_downloads.py`
and inspect `git diff -- README.md`. The script edits only the local README.

## Review notes

The [v1.7.2 project review](docs/review.md) records observed behavior,
priorities and the regression checks added after review.
