# SilverSpoon fork notes

`main` and `dev` mirror `billysams21/SilverSpoon`. The curated branch is
`integration/community-fixes` (based on upstream `dev`); it merges the open
pull requests below and adds fixes for valid open issues.

## Merged upstream pull requests

- [#55](https://github.com/billysams21/SilverSpoon/pull/55) fix(solver): detect Linux Brave installs that ship a "brave" binary
- [#54](https://github.com/billysams21/SilverSpoon/pull/54) fix(turnstile): unwrap RemoteObject returned by tab.evaluate
- [#53](https://github.com/billysams21/SilverSpoon/pull/53) fix(solver): click FuckingFast's DOWNLOAD link and retry browser launch
- [#52](https://github.com/billysams21/SilverSpoon/pull/52) feat(ui): size units, Added column, parent/child bar colors, resizable Live Status
- [#39](https://github.com/billysams21/SilverSpoon/pull/39) test: add headless updater version tests
- [#37](https://github.com/billysams21/SilverSpoon/pull/37) feat: import DLC containers and drop any link file

## Additional fixes

- Size/resume validation (upstream PR [#56](https://github.com/billysams21/SilverSpoon/pull/56)): fixes #43 and #47 — validate Content-Range offsets and the final file size, remove corrupt oversized partials, and cap progress at 100%.

## Deliberately not merged

- [#38](https://github.com/billysams21/SilverSpoon/pull/38) dockerized web UI — large architectural rewrite; keep separate until reviewed upstream.
- [#34](https://github.com/billysams21/SilverSpoon/pull/34) CAPTCHA auto solver via Chrome Web Store extension — adds an external extension dependency and conflicts.
- [#1](https://github.com/billysams21/SilverSpoon/pull/1) Update build_exe.bat — obsolete; the current build script already avoids the hardcoded Python path.

## Issues covered by the merged changes

- #41 (size units / Added column) — #52
- #50, #51, #32 (solver continuation / browser start / link retry) — #53 and #54
- #43, #47 (wrong size / progress past 100%) — #56 fix

## Linux packaging

`.github/workflows/release-linux.yml` builds the Linux artifacts on GitHub
runners (no local compilation):

- source tarball
- portable tarball (PyInstaller bundle + Playwright Chromium + static 7-Zip)
- AppImage
- Flatpak (org.kde.Platform//6.12)
- AUR `silverspoon-bin` (only when `vars.AUR_ENABLED == 'true'`, with the
  `AUR_USERNAME`, `AUR_EMAIL` and `AUR_SSH_PRIVATE_KEY` secrets)

`workflow_dispatch` builds the artifacts without creating a release (once the
workflow is on the default branch); pushing a tag such as `v1.6.0` or
`v1.6.0-fork.1` creates the release and checksums. The AUR names
`silverspoon` and `silverspoon-git` belong to another maintainer, so this fork
publishes `silverspoon-bin` instead. See `packaging/README.md`.

## Keeping in sync

```sh
git fetch origin
git checkout integration/community-fixes
git merge origin/dev
git push fork integration/community-fixes
```

Mirror branches:

```sh
git push fork origin/main:main origin/dev:dev
```
