# Provider architecture brief

**Status — proposed constraints for design review.** GLM 5.3 should write the exact API and migration proposal in DESIGN.md alongside this file. Mistral reviews that proposal before implementation. Record the accepted design revision and decisions in DESIGN.md. Use the reviewed contract as the source of truth.

## Current behavior to preserve

| Input | Resolution | Desktop transfer |
| --- | --- | --- |
| Ordinary HTTP(S) file | Direct URL | Direct downloader with range probing |
| FileKeeper | Countdown and form submission | Direct downloader |
| BZZHR | Browser | Direct downloader without browser cookies |
| DataNodes, FuckingFast | Browser | Session-aware curl transport |
| Application update | Dedicated update task | Existing direct path and checksum verification |

Multi-connection transfers depend on server support and size. The source CLI currently resolves the three browser hosts. Sharing routing should preserve the CLI's existing supported inputs. A web scanner may recognize a host page even without an archive extension. Direct fallback must not make every page link a scanner candidate.

## Suggested boundary

1. A Qt-free registry maps a parsed hostname to a provider. Normalize case and match domain boundaries, including intended subdomains. Handle overlapping domains deterministically. Validate HTTP(S) input before the direct fallback. Preserve the submitted URL for resolution, including query and fragment.
2. Providers describe identity and supported domains and resolve one URL through an injected context. The context gives access to cancellation, progress or user interaction callbacks and the specific HTTP or browser services needed. Prefer ordinary Python objects and functions. No discovery via directory scans or executable configuration.
3. A resolved result describes the URL, transfer mode, optional filename and required request context. Keep session data scoped to the transfer and out of logs, history and backups. Model cancellation, timeout and unavailable files distinctly. A cancellation should never become an automatic retry.
4. The existing worker owns state transitions, retry limits, path reservation, transfer and completion. Resolution should happen once per attempt. Re-resolve an expired link on a fresh attempt. Preserve session-only direct-link copying.
5. Keep browser startup, serialization, visibility, shutdown, timeouts and cleanup together. Host-specific navigation rules and page behavior belong to the appropriate provider. Never hold the browser lock for a file transfer. Keep the current user interaction and access checks.

## Repository constraints

- `providers.py` already exists. A separate internal package such as `host_providers/` plus a thin compatibility facade avoids two modules named `providers`. Compare alternatives and pick one. Avoid circular imports and two independent host lists.
- Audit both `cf_turnstile.py` navigation checks and resolver dispatch. Routing is also used by the GUI scanner, worker and CLI. Retain existing public helpers until their consumers migrate.
- AUR's development package currently installs root-level Python files only. A subpackage requires an explicit install step. Prefer static imports for PyInstaller. Check Linux, Windows, macOS, AppImage and Flatpak build paths.
- Keep the existing standalone tests runnable at every merge. Introduce the API alongside working code before switching consumers. Keep each PR reversible.

## Questions the proposal must answer

Show the exact modules, dependency direction, signatures, result fields, cancellation flow and error mapping. Walk one FileKeeper and one BZZHR link from import to completion. Explain how a future contributor would add a simple documented API host. Identify which files each branch may edit, what needs compatibility wrappers and how to revert a failed stage without data migration.
