# PlatinumSpoon development rules for v1.8

Read [the design brief](docs/v1.8/ARCHITECTURE.md), [the work order](docs/v1.8/ROADMAP.md) and [the acceptance checks](docs/v1.8/ACCEPTANCE.md). Follow the current assignment. If the approved design needs to change, record the reason and coordinate before changing a shared interface.

## Scope

- Preserve v1.7.2 behavior for the four supported hosts and ordinary HTTP(S) files. This milestone reorganizes the existing providers. New hosts, UI redesigns, a plugin marketplace and new account flows are separate projects.
- Keep host logic out of Qt. Keep task state, file ownership, network transfer, scheduling, integrity checks, update verification and extraction outside providers. Use the existing browser lifecycle and user verification flow.
- Keep the existing CLI support boundary. Do not silently route unfamiliar pages into a host-specific resolver. Keep compatibility for existing imports, settings, history, partial files and backups.
- Prefer standard-library code and explicit imports. Explain any proposed dependency and its packaging cost before adding it.
- Use synthetic URLs, local fixtures and temporary files. Keep credentials, cookies, raw logs, personal downloads, signed URLs and local configuration out of Git and review messages. Use a disposable home for app tests. Never change the user's browser profile or real queue.
- No release changes during this work. Leave version sources, tags, publishing credentials and AUR deployment alone. Keep each task on its assigned branch and in its own worktree. Worktrees share Git refs. Do not reset another branch, run a repository-wide cleanup or overwrite someone else's changes.

## Delivery

Start with `git status -sb` and confirm the expected directory and branch. Read the current files before editing. Preserve all 91 baseline checks. New tests must run under the existing standalone script loop in CI and AUR. Use the steps in ACCEPTANCE.md. Do not weaken checks to make a migration pass.

Commit only the assigned files. Return the branch, commit ID, changed paths, tests with results, remaining risks and next dependency. No push, PR creation, merge, tag or deployment unless explicitly authorized. All feature PRs target `develop/v1.8.0`. Require review and passing checks before merging. Only the final integration PR targets `main`.
