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

Merged open upstream pull requests:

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
- macOS browser discovery plus a macOS app/DMG build script (the hosted workflow is paused — see below), Windows portable packaging, Linux AppImage / Flatpak / tarball, AUR `platinumspoon-bin` and `platinumspoon-git`.
- Rebranding, settings/history migration, new icon, rewritten docs and
  screenshots.

Our upstream pull requests are open, not merged: #55, #56 and #57–#62.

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
git checkout main
git cherry-pick <commit>...        # or merge selected work
```

Review upstream PRs/issues the same way: merge what is clearly useful, resolve
conflicts carefully, run the tests, and update `CHANGELOG.md`.

## Releasing

1. Update the version in `platinumspoon.py`, the metainfo release and the
   fallback `pkgver` in `packaging/aur/platinumspoon-git/PKGBUILD.in`.
2. Add the matching section to `CHANGELOG.md`.
3. Run `python scripts/check_versions.py` and
   `python scripts/release_notes.py <version>`.
4. Commit and push `main`.
5. Push a tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.

The `Release` workflow builds the Linux/Windows packages and publishes the
GitHub release; CI runs the tests on every push and tag. `main` pushes update
`platinumspoon-git`, and (when enabled) `platinumspoon-bin` on tags. The
`Flatpak validation` workflow can build the Flatpak on demand or on a PR labelled
`flatpak`. The `macOS package` workflow is manual-only and disabled unless the
repository variable `MACOS_ENABLED` is `true` — GitHub's hosted macOS runners are
heavily capacity-constrained and were blocking releases.

## AUR configuration

Add these to the repository settings:

- variable `AUR_ENABLED` = `true`
- secrets `AUR_USERNAME`, `AUR_EMAIL`, `AUR_SSH_PRIVATE_KEY`

The exact `gh` commands are in
[packaging/README.md](packaging/README.md#aur-setup). The AUR account's public
key must match the private key; avoid passphrases because the deploy action
cannot prompt for one.

Without the variable both AUR jobs are skipped. The package names
`platinumspoon-bin` and `platinumspoon-git` must be free on the AUR (they were
at the time of the rename; the established `silverspoon` / `silverspoon-git`
packages belong to another maintainer and are unrelated).

## Screenshots

`python scripts/generate_screenshots.py` renders the three README screenshots
from the real Qt UI with `QT_QPA_PLATFORM=offscreen` and demo data (requires the
normal runtime dependencies, including PyQt6).
