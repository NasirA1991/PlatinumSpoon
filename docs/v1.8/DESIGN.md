# Provider core — design proposal

**Status — proposal, not implementation.** This document is the exact API and
migration proposal requested by [ARCHITECTURE.md](ARCHITECTURE.md). No
production code accompanies it. Mistral Large 4 reviews it, Codex and the
maintainer approve or amend the contract, and the accepted revision is recorded
here before the core stage starts. Nothing below is implemented yet; every code
block is a sketch of the contract, not working code.

## 1. Current behavior (verified against the v1.7.2 code in this worktree)

| Input | Resolution today | Desktop transfer today |
| --- | --- | --- |
| Ordinary HTTP(S) file | none — `needs_resolution()` false in `providers.py` | `_download_direct_file` (platinumspoon.py:4704): urllib, range probe → `SegmentedDownload`, single-connection fallback, resume |
| FileKeeper (`filekeeper.net`) | `resolve_form_link` (providers.py): open page, countdown, POST `op=download2`, read redirect | same direct downloader, fed the resolved URL |
| BZZHR (`bzzhr.to`) | `TurnstileSolver.get_direct_link` (cf_turnstile.py:854) — browser, Cloudflare challenge, htmx GET → `HX-Redirect` | direct downloader **without** browser cookies (`download_resolved_directly`) |
| FuckingFast (`fuckingfast.co`), DataNodes (`datanodes.to`) | same solver (`get_direct_link`) | session-aware curl transport: `self.dl_session` (curl_cffi, chrome impersonation) with solver cookies + UA, HEAD size probe, streamed GET |
| Application update | none — `task.is_update` short-circuits `download_worker` (platinumspoon.py:4950) before any host logic | direct path; on completion `extract_verified_update` (update_logic.py:170) verifies SHA256SUMS before extracting |

Dispatch points that all routing must keep consistent:

1. **Worker** — `download_worker` (platinumspoon.py:4945): `is_update` OR not
   `needs_resolution` → direct path (with `_resolve_form_link` first for form
   hosts); else solver; then `download_resolved_directly` picks direct vs curl
   transport. Retry policy: auto-retry ≤3 only when `auto_retry_errors` is set;
   **never** for `CAPTCHA Timeout` and never when paused/cancelled.
2. **Scanner** — `WebpageLinkScraperThread.run` (platinumspoon.py:897):
   `needs_resolution(link) or needs_form_resolution(link) or _looks_like_download(link)`
   (archive-extension heuristic on path/fragment).
3. **CLI** — `downloader.py` sends *every* line of `link.txt` to
   `solver.get_direct_link` with no routing at all; its documented scope is
   "browser-resolved links".
4. **Solver-internal** — `_resolve_direct_link_async` (cf_turnstile.py:806)
   dispatches by **substring** (`"datanodes.to" in link.lower()` … else
   FuckingFast) and `_navigate` (cf_turnstile.py:386) re-checks page origin with
   hardcoded host strings. Two extra host lists that must not survive
   migration as independent sources of truth.

Other invariants confirmed in code:

- `providers._host_matches` matches parsed hostnames (case-normalized, `www.`
  stripped, port/userinfo ignored, exact or dot-boundary suffix) — the registry
  keeps these exact semantics so `test_providers.py` assertions keep passing.
- `task._dl_url`/`_dl_cookies`/`_dl_user_agent` are session-only:
  `DownloadTask.to_dict` (platinumspoon.py:1540) never persists them; "Copy
  Direct Link" reads them; `transfer.diagnostic_text` redacts URLs/credentials.
- The solver holds `_browser_lock` only inside resolution; transfers never run
  under it. Failed resolutions tear the browser down (`_resolve_with_cleanup`).
- 91 baseline checks: `test_button_style` 5, `test_dlc` 5, `test_extraction` 5,
  `test_linkfiles` 6, `test_providers` 11, `test_reliability` 13,
  `test_scheduler` 18, `test_segmented` 10, `test_turnstile` 3,
  `test_update_logic` 8, `test_user_stats` 7 = 91.

## 2. Goals and non-goals

**Goals.** One Qt-free registry maps a URL to a provider; providers describe
identity and resolve through an injected context; the worker keeps owning
state, retries, paths and transfers; the existing public helpers in
`providers.py` survive until their consumers migrate; every stage is
independently revertible with no data migration.

**Non-goals.** No new hosts, no new dependencies, no dynamic plugin loading, no
transfer-engine rewrite, no UI changes, no release/publishing changes. The
package is standard-library only (`dataclasses`, `typing`, `urllib`, `re`,
`html`, `http.cookiejar`); curl_cffi, nodriver and PyQt6 stay exactly where they
are today.

## 3. Module layout — options compared

The constraint: `providers.py` already exists and must not coexist with a
`providers/` package of the same import name during a gradual migration.

**Option A (chosen): internal package `host_providers/` + `providers.py` as a
thin compatibility facade.**

- Consumers (`platinumspoon.py`, `downloader.py`, `test_providers.py` and any
  external importer of `providers`) keep their imports untouched during the
  core stage; each PR stays reversible by `git revert`.
- File ownership matches the work order: GLM owns the facade/registry/types,
  DeepSeek owns the host modules — no two stages edit the same file.
- PyInstaller follows the static imports from the facade automatically.
- Cost: the AUR PKGBUILD needs one extra install line (§11); two names exist
  (facade vs package) until migration thins the facade.

**Option B (rejected): rename `providers.py` into a `providers/` package.**
A directory named `providers` and a module named `providers.py` cannot both
resolve in one sys.path entry, so the rename deletes the old module in the same
commit that adds the package. That forces every consumer — including
`test_providers.py`'s `import providers as P` — to switch simultaneously,
against the brief's "introduce the API alongside working code before switching
consumers" and "keep each PR reversible". A single bad import breaks all three
entry points at startup, and rollback is a full revert instead of a thinning
step.

**Option C (rejected): extend `providers.py` in place, no package.**
Zero packaging cost and simplest imports, but the one file would be edited by
two owners on two branches (registry now, host adapters + browser separation
later), inviting conflicts exactly where the work order splits ownership; the
host page flows (large JS snippets, ~450 lines in cf_turnstile.py today) have
nowhere to live as "host modules"; the migration deliverable "browser
separation" cannot land cleanly.

Chosen layout (target state after migration; the core stage ships the same
shape with the browser hosts as thin wrappers, §10):

```text
providers.py                  compatibility facade: re-exports the public helpers, Qt-free
host_providers/
    __init__.py               public API: default_registry(), provider list, re-exports
    types.py                  TransferMode, ResolvedLink, ResolveContext protocol, error classes
    registry.py               ProviderRegistry: domain matching, overlap rules, fallback
    naming.py                 filename_from_link, filename_from_content_disposition (moved, re-exported)
    direct.py                 DirectProvider: valid unclaimed HTTP(S) → direct transfer
    filekeeper.py             form host: countdown + op=download2 (implementation moves here)
    fuckingfast.py            browser host → SESSION transfer
    datanodes.py              browser host → SESSION transfer
    bzzhr.py                  browser host → DIRECT transfer (no browser cookies)
```

Naming-conflict resolution: **`providers.py` remains the public module name**;
the new package is `host_providers`. The facade keeps importing cleanly for
every current consumer, and the package name cannot shadow or be shadowed by
it. `RESOLVER_HOSTS`, `FORM_HOSTS` and `DIRECT_AFTER_SOLVE_HOSTS` stop being
independent lists: the facade derives them from the registry's registered
providers, so there is exactly one host list in the codebase (§7).

## 4. Dependency direction

```text
platinumspoon.py (Qt, worker, scanner)     downloader.py (CLI)
        │                                            │
        ▼                                            ▼
        providers.py (facade, stdlib-only)  ──►  host_providers/
                                                    │ types, registry, naming, direct,
                                                    │ filekeeper, fuckingfast, datanodes, bzzhr
                                                    ▼
                                  standard library only — no Qt, no nodriver, no curl_cffi
```

- The facade imports the package; the package **never** imports the facade, the
  app, or each other's internals beyond `types`/`base`. No cycles are possible.
- Browser hosts receive the solver through `context.browser` (§6); they do not
  import `cf_turnstile`. The app constructs the solver and the context.
- Providers never import `transfer.py` or `segmented.py`: file ownership, range
  probing and the segmented engine stay with the worker.
- `cf_turnstile.py` keeps browser lifecycle (startup, serialization loop,
  visibility, shutdown, stray-process cleanup) and, after migration, exposes a
  narrow `BrowserSession` seam instead of per-host methods (§10).

## 5. The typed contract (`host_providers/types.py`)

```python
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping, Optional, Protocol


class TransferMode(Enum):
    DIRECT = "direct"    # urllib/segmented path: range probing, resume, server filename
    SESSION = "session"  # curl_cffi session transport with solver cookies + UA


@dataclass(frozen=True)
class ResolvedLink:
    url: str                                  # absolute direct URL, session-scoped
    mode: TransferMode
    filename: Optional[str] = None             # hint only; the worker still owns naming
    request_headers: Mapping[str, str] = field(default_factory=dict)   # e.g. User-Agent
    cookies: Mapping[str, str] = field(default_factory=dict)           # never logged/persisted
```

Error hierarchy — cancellation, timeout and unavailability are distinct, and a
cancellation never becomes an automatic retry:

```python
class ProviderError(Exception):
    """Base for all resolution failures. str() is user-presentable."""

class UnsupportedLink(ProviderError):        # malformed or not HTTP(S)
class OperationCancelled(ProviderError):    # user paused/cancelled during resolution
class ProviderTimeout(ProviderError):      # "not completed after N seconds" family
class FileUnavailable(ProviderError):      # expired/removed/password/captcha-required page
class TransientProviderError(ProviderError):  # browser/navigation/network hiccups
```

The context providers resolve through — ordinary Python objects, injected by
the app, faked in tests:

```python
class BrowserService(Protocol):
    def get_direct_link(self, link: str, notify: Optional[Callable[[bool], None]] = None) -> dict:
        """{'direct_url': str, 'cookies': dict, 'user_agent': str} — cf_turnstile.TurnstileSolver
        already satisfies this shape; the core stage does not change cf_turnstile."""

class ResolveContext(Protocol):
    def should_cancel(self) -> bool: ...
    def wait(self, seconds: float) -> bool:
        """Cancellable sleep in 0.25 s slices. False means: raise OperationCancelled now."""
    def notify_user(self, waiting: bool) -> None:
        """A human check is required (True) / no longer required (False)."""
    def require_browser(self) -> BrowserService:
        """The browser service wired by the app; raises ProviderError if absent."""
```

Providers:

```python
class Provider(Protocol):
    name: str                    # stable id, e.g. "filekeeper"
    domains: tuple[str, ...]     # lowercase registrable domains, e.g. ("filekeeper.net",)
    def resolve(self, url: str, context: ResolveContext) -> ResolvedLink: ...
```

Two registries-level calls (exact signatures):

```python
class ProviderRegistry:
    def register(self, provider: Provider) -> None
        # Duplicate exact domain → ValueError at import time (fail fast in CI).
    def supports(self, url: str) -> bool
        # True iff a *named* provider (FileKeeper/BZZHR/DataNodes/FuckingFast) claims
        # the URL. The direct fallback claims nothing: scanner-safe.
    def lookup(self, url: str) -> Provider
        # The claiming provider; DirectProvider for valid, unclaimed HTTP(S);
        # raises UnsupportedLink for malformed/non-HTTP(S) input.

def default_registry() -> ProviderRegistry
    # Module-level singleton built from an explicit, static registration list.

DEFAULT_PROVIDERS: tuple[Provider, ...]   # the one host list in the codebase
```

Domain matching (identical to today's `_host_matches`, so every
`test_providers.py` assertion survives): parse with `urllib.parse.urlparse`,
take `.hostname` (lowercased, port/userinfo dropped), strip a leading `www.`,
then `host == d or host.endswith("." + d)`. Overlaps are deterministic: the
**longest matching domain wins** (a provider registering `cdn.datanodes.to`
would outrank `datanodes.to` for that host); exact-duplicate registrations are
rejected at import. The submitted URL string is passed to `resolve()` verbatim,
including query and fragment — no re-serialization. IDN/punycode normalization
is out of scope (no new dependencies).

## 6. Example call sites

App wiring (once, at startup — the solver keeps its existing construction):

```python
from host_providers import default_registry
from host_providers.types import ResolveContext, OperationCancelled

self.registry = default_registry()

def _make_context(task) -> ResolveContext:
    return ResolveContext(
        should_cancel=lambda: task.pause_flag or task.cancel_flag,
        wait=lambda s: _cancellable_wait(task, s),          # 0.25 s slices, False on stop
        notify_user=lambda waiting: setattr(
            task, "status",
            "Waiting for you to solve CAPTCHA" if waiting else "Solving CAPTCHA..."),
        browser=self.turnstile_solver,                      # duck-typed BrowserService
    )
```

Worker dispatch (migration stage; replaces the `needs_resolution` branch in
`download_worker`):

```python
def download_worker(self, task):
    if task.is_update:                       # §9: updates bypass host resolution entirely
        task._dl_url = task.link
        self._download_direct_file(task)
        return
    try:
        provider = self.registry.lookup(task.link)          # may raise UnsupportedLink
        resolved = provider.resolve(task.link, _make_context(task))
    except OperationCancelled:
        return                               # status already Paused/Cancelled; never retried
    except ProviderTimeout:
        task.status = "CAPTCHA Timeout"; task.error_message = ...; return
    except FileUnavailable as e:
        task.status = "Error"; task.error_message = f"Could not get the direct download link. {e}"; return
    except TransientProviderError as e:
        _maybe_auto_retry(task, e)           # existing ≤3-retry policy, off for timeouts/cancels
        return
    task._dl_url = resolved.url               # session-only, as today
    if resolved.mode is TransferMode.DIRECT:
        self._download_direct_file(task, resolved.url)
    else:
        self._download_session_file(task, resolved)   # today's curl path, cookies+UA applied
```

Scanner filter (`WebpageLinkScraperThread.run`):

```python
supported = [link for link in page_links
             if self.registry.supports(link) or self._looks_like_download(link)]
```

CLI (`downloader.py`) — supported inputs unchanged (the three browser hosts),
but routing becomes explicit and fail-fast instead of mis-dispatching every
line into the solver:

```python
provider = registry.lookup(link)
if provider.mode is not TransferMode.SESSION:          # only browser hosts here
    print(f"Skipped {link}: not a browser-host link; use the desktop app.", file=sys.stderr)
    continue
resolved = provider.resolve(link, cli_context)         # cli_context wraps the CLI solver
```

Today the CLI burns a browser launch and a full solver timeout on any
non-host link (it routes everything to the FuckingFast flow by default). The
registry turns that into an immediate, honest error. No new capability is
added and nothing silently resolves through a host flow.

### 6.1 Walk-through: FileKeeper, import → completion

`https://filekeeper.net/16moao3mygr6/Game.part01.rar`

1. Import: `host_providers/__init__.py` statically imports `filekeeper` and
   registers its provider for `filekeeper.net`; the facade derives
   `FORM_HOSTS = ("filekeeper.net",)` from it.
2. Worker: `lookup` parses the hostname `filekeeper.net`, dot-boundary match →
   FileKeeperProvider. `supports()` is also True (scanner may pick the link up
   even without an archive extension).
3. `resolve(url, ctx)`: stdlib opener + CookieJar GETs the page, sets the
   `file_code` cookie, reads `#download-countdown`. A captcha/password/missing
   button raises `FileUnavailable` with today's exact message text.
4. Countdown: `ctx.wait(countdown + 1)` — 0.25 s slices; pause/cancel makes it
   return False → `OperationCancelled`. (Today's `sleep=` injection in
   `resolve_form_link` and its cancel loop are preserved behind `ctx.wait`.)
5. POST `op=download2`; a missing redirect → `FileUnavailable` ("didn't return
   a download link (HTTP …)"); success → `ResolvedLink(url, TransferMode.DIRECT)`.
6. Worker: `_download_direct_file(task, resolved.url)` → reserve path →
   segmented probe / single connection → completion. The CookieJar dies with the
   call; nothing session-shaped is persisted, logged or copied to history.
7. Retry on a later attempt re-resolves from the page (fresh signed URL), as
   today.

### 6.2 Walk-through: BZZHR, import → completion

`https://bzzhr.to/hjcobfz259jz`

1. Import: `bzzhr` registers `("bzzhr.to",)`; the facade derives
   `RESOLVER_HOSTS` and `DIRECT_AFTER_SOLVE_HOSTS` from the registry.
2. Worker: `lookup` → BzzhrProvider. `supports()` True.
3. `resolve`: `ctx.require_browser().get_direct_link(url, notify=ctx.notify_user)`
   — the app's `TurnstileSolver`, unchanged in the core stage. The notify
   callback drives the existing "Waiting for you to solve CAPTCHA" status; the
   solver's window reveal/hide, partner-site referrer retry and Cloudflare
   deadline all behave exactly as today.
4. Result dict → `ResolvedLink(url=direct_url, mode=TransferMode.DIRECT)` — no
   cookies attached, preserving the "direct downloader without browser cookies"
   behavior. A "check was not completed after N seconds" failure raises
   `ProviderTimeout` → status `CAPTCHA Timeout`, which is excluded from
   auto-retry and can be restarted manually, exactly as today.
5. Worker: `_download_direct_file` with the resolved URL; the task's filename
   starts as `hjcobfz259jz` (no extension) and is replaced by the server's
   Content-Disposition name via `_adopt_server_filename` before any write.
6. The browser lock was held only inside `resolve()`; the transfer runs free.
   Resolution happens once per attempt; a paused→resumed task re-solves.

FuckingFast/DataNodes are identical to BZZHR except `mode=SESSION`: the worker
keeps using the curl transport with the solver's cookies and UA
(`_download_session_file`), which no browser-host link ever reaches through
the direct path.

## 7. Compatibility strategy

- `providers.py` remains importable with today's full public surface:
  `needs_resolution`, `needs_form_resolution`, `download_resolved_directly`,
  `filename_from_link`, `filename_from_content_disposition`,
  `parse_countdown`, `resolve_form_link(link, sleep=..., timeout=...)`,
  `ResolveError`, `RESOLVER_HOSTS`, `FORM_HOSTS`, `DIRECT_AFTER_SOLVE_HOSTS`.
  Each helper delegates to the package; signatures and semantics are
  unchanged. (`resolve_form_link`'s `sleep` parameter stays so
  `test_providers.py` passes unmodified.)
- The three host tuples are **derived** from the registry, never hand-written:
  `RESOLVER_HOSTS` = domains of browser-host providers; `FORM_HOSTS` = domains
  of the form provider; `DIRECT_AFTER_SOLVE_HOSTS` = domains of browser
  providers with `mode == DIRECT`. One list, three views.
- `platinumspoon.py`'s current import of `RESOLVER_HOSTS` is in fact unused in
  the module body; the facade keeps exporting it until migration drops the
  import.
- History/settings compatibility: `DownloadTask.to_dict`/`from_dict` are
  untouched by the core stage. No serialized format changes anywhere in this
  milestone — that is what makes every stage revertible without data migration.
- Session scope: `ResolvedLink` lives in worker scope; the task's
  `_dl_url`/`_dl_cookies`/`_dl_user_agent` stay session-only attrs, excluded
  from `to_dict` and redacted by `diagnostic_text`. Provider modules log
  identity and error kind only — never URLs, cookies or tokens.
- CLI: no new inputs. A links file containing only browser-host links behaves
  identically; anything else fails fast with a clear message instead of a
  solver timeout (§6).

## 8. Cancellation and error semantics

| Exception | Raised when (legacy signal) | Worker outcome | Auto-retry |
| --- | --- | --- | --- |
| `OperationCancelled` | pause/cancel flag observed at a wait point (form countdown; solver wrapper boundary) | status stays Paused/Cancelled; no error message | never |
| `ProviderTimeout` | the "…after N seconds" message family (Turnstile not completed, FuckingFast no link) | status `CAPTCHA Timeout` | never (existing explicit rule; manual restart allowed) |
| `FileUnavailable` | `ResolveError` today: password, CAPTCHA demanded, no download button, no redirect target, 4xx no-link | status `Error` with today's message text | **never — proposed change** (see below) |
| `TransientProviderError` | browser disconnect, navigation failure, tab hijack, network errors | existing auto-retry policy (≤3, only when `auto_retry_errors` on) | yes |
| `UnsupportedLink` | malformed/non-HTTP(S) URL at `lookup` | status `Error`, "unsupported link" message | never |

The string-sniffing heuristic in `get_direct_link`'s error handling
(`"after " in str(e) and " seconds" in str(e)`, platinumspoon.py:4693) is
replaced by these types; the solver's messages stay as the `str()` payloads, so
user-visible text is unchanged.

**Proposed deviation, flagged for review:** today `_resolve_form_link` retries
unavailable files (e.g. password-protected) up to three times, each retry
burning a countdown wait. The brief requires unavailability to be modeled
distinctly; the proposal excludes `FileUnavailable` from auto-retry. Same
terminal status and message, fewer wasted cycles. If reviewers prefer strict
v1.7.2 parity, keeping retry-on-`FileUnavailable` costs one `except` clause and
changes nothing else in the contract.

Cancellation never becomes a retry in any path (already true today via the
`cancel_flag`/`pause_flag` checks; the types make it unambiguous).

## 9. Application updates — the standing exception

`task.is_update` is checked **before** any registry call. Rationale: update
URLs are signed GitHub release assets; they must never enter host resolution,
the scanner, or a session transport, and their completion path is
`extract_verified_update`'s checksum verification, not the queue's extraction
flow. The guard is structural (a task flag), not host-based, so even if a
future provider ever claimed a GitHub domain, update tasks would still bypass
resolution. `_make_update_task`, `_check_update_task_done`, the install
prompt and the checksum flow are untouched by this milestone.

## 10. Migration order and ownership

| Stage | Branch | Files it may add/modify | Deliverable |
| --- | --- | --- | --- |
| Core (GLM) | `feature/provider-core` | `host_providers/**`, `providers.py` (→ facade), `test_provider_core.py`, `packaging/aur/platinumspoon-git/PKGBUILD.in` (install line only) | Registry, types, facade, working wrappers for all four hosts + direct, core tests, this design. Consumers untouched; behavior identical. |
| Migration (DeepSeek) | `feature/provider-migration` | `platinumspoon.py`, `downloader.py`, `cf_turnstile.py`, `host_providers/**` (host adapters), `packaging/linux|macos|aur` as needed | Consumers switch to the registry API; per-host page flows move out of cf_turnstile into provider modules behind a `BrowserSession` seam (navigate/evaluate/network-handler primitives); facade thins to re-exports; PyInstaller/AUR verified. |
| Tests (GLM 5.3 Flash) | `feature/provider-tests` | `test_provider_behavior*.py`, fixtures only | Black-box regression suite against the public contract. |
| Documentation (Flash) | `feature/provider-documentation` | `docs/v1.8/PROVIDER_GUIDE.md`, README links | Runnable fictional-host example. |
| Audit (Codex) | `develop/v1.8.0` | none | Audit report, regression evidence, integration PR to `develop/v1.8.0`; final integration PR to `main` only. |

Browser separation seam (defined now so migration is guided): the core-stage
browser providers call the existing `get_direct_link` through
`BrowserService`; migration replaces that with a narrower `BrowserSession`
protocol (start/navigate with an expected-origin allow-list, evaluate JS,
register a network-response listener, reveal/hide window, teardown). Host
modules then own their page flows and navigation expectations (today hardcoded
in `_navigate`); cf_turnstile keeps only browser lifecycle. No stage holds the
browser lock during a transfer, and the app's shutdown path keeps calling
`solver.stop()`.

Rollback per stage — no stage changes serialized formats, so every rollback is
`git revert` with no data migration:

- **Core:** revert restores the monolithic `providers.py`. Even without a
  revert, the facade delegates to identical behavior, so the package is inert
  until consumers switch. AUR fix reverts with the same commit.
- **Migration:** revert returns consumers to the facade helpers (which still
  exist and still work); the package remains but is unused by consumers.
- **Tests/Docs:** additive files; revert is trivial.

## 11. Tests

- **Baseline.** All 91 existing checks keep running under the standalone loop
  (`python scripts/check_versions.py; python -m compileall -q *.py scripts; for t in test_*.py; do python "$t"; done`) on Python 3.11 and 3.13. `test_providers.py`
  passes unchanged against the facade. No assertion is weakened.
- **Core stage — `test_provider_core.py` (new, GLM-owned):**
  registry matching matrix — mixed case, explicit ports, userinfo,
  intended subdomains (`cdn.datanodes.to`), `www.`, malformed input,
  lookalikes (`notfuckingfast.co.evil.com`, `mydatanodes.to.example.com`),
  host name in path/query only, duplicate registration raising at import,
  longest-domain overlap, `supports()` false for direct links (scanner safety),
  `lookup()` direct fallback for valid HTTP(S), `UnsupportedLink` otherwise;
  context contract — `wait` slicing and cancel propagation, `notify_user`
  passthrough, `require_browser` failure mode; wrapper mapping — fake
  `BrowserService` returns the solver dict shape → `ResolvedLink` with the
  right mode; error taxonomy — each typed error maps to the intended worker
  branch; facade derivation — `RESOLVER_HOSTS`/`FORM_HOSTS`/`DIRECT_AFTER_SOLVE_HOSTS`
  equal today's tuples.
- **Behavior stage (Flash, post-migration, against the public contract):**
  offline success and failure per host using local HTTP fixtures (the
  `_mock_form_host` pattern) and fixture pages; transport selection per mode;
  expired links; cancellation mid-countdown; timeout classification; retry
  classification; scanner filtering of ordinary pages; CLI fail-fast; update
  bypass; session-scope assertions (no cookies/URLs in `to_dict`, history,
  logs); the fictional-host worked example from PROVIDER_GUIDE.md must pass
  without touching Qt or the transfer engine.

## 12. Packaging

- **AUR** (`packaging/aur/platinumspoon-git/PKGBUILD.in`): today's
  `install -Dm0644 -t "$_dir" $(ls *.py | grep -v '^test_')` installs root-level
  modules only. Core adds one explicit line, e.g.
  `install -Dm0644 -t "$_dir/host_providers" host_providers/*.py`, so the first
  PR stays installable. This is the minimal packaging fix assigned to the core
  stage; it touches no version sources or credentials.
- **PyInstaller (Windows `build_exe.bat`, Linux `build-bundle.sh`, macOS
  `build-app.sh`):** entry point stays `platinumspoon.py`; the facade's and
  registry's imports are static, so module discovery needs no `--hidden-import`
  and no dynamic loading exists to defeat it. Acceptance still exercises
  imports from a staged install and a frozen package.
- **AppImage / Flatpak:** both repackage the Linux PyInstaller bundle, so they
  inherit the static-import behavior; validation stays in their existing
  workflows.
- No new dependencies: `requirements.txt` is unchanged.

## 13. Answers to ARCHITECTURE.md's questions

- **Exact modules** — §3; **dependency direction** — §4; **signatures and
  result fields** — §5; **cancellation flow and error mapping** — §6, §8.
- **One FileKeeper and one BZZHR link walked from import to completion** — §6.1, §6.2.
- **How a future contributor adds a documented API host:** implement one module
  exporting a `Provider` (name, domains, `resolve`), add it to the static
  `DEFAULT_PROVIDERS` tuple, register nothing else — the facade tuples and the
  solver's origin allow-list derive from the registry. Offline test with a
  fake context/browser or local fixture; no Qt, no transfer-engine, no
  packaging edits. PROVIDER_GUIDE.md carries the runnable version.
- **Which files each branch may edit** — §10's table; the core stage touches
  only `host_providers/**`, the facade, `test_provider_core.py` and the single
  AUR install line.
- **What needs compatibility wrappers** — §7: the full `providers.py` public
  surface, retained until the migration stage switches the worker, CLI and
  scanner; the facade is removed only after all consumers use the registry.
- **How to revert a failed stage without data migration** — §10: every stage is
  additive or delegating, no serialized format changes, rollback is `git revert`.
- **`providers.py` naming conflict; compare alternatives and pick one** — §3
  (Option A chosen; B and C rejected with reasons). No circular imports
  (§4) and no two independent host lists (§7).
- **Both cf_turnstile navigation checks and resolver dispatch audited** — §1.4
  and §10: substring dispatch and the hardcoded origin allow-list are replaced
  by registry routing plus per-provider expected-origin lists in migration.
- **Scanner must not adopt every page link** — `supports()` never returns True
  for direct links (§5); the extension heuristic stays in the scanner (§6).
- **AUR subpackage install step; PyInstaller static imports; Linux/Windows/
  macOS/AppImage/Flatpak build paths** — §12.
- **Standalone tests runnable at every merge; API alongside working code;
  reversible PRs** — §10, §11.

## 14. Trade-offs and open review questions

1. **Facade-first vs big-bang rename** — chosen facade-first (§3). Cost: a
   transitional period with two names for one concept. Acceptable because the
   facade thins mechanically and disappears after migration.
2. **`FileUnavailable` excluded from auto-retry** (§8) — small, deliberate
   deviation from v1.7.2 form-host behavior; needs reviewer sign-off or a
   one-clause revert to parity.
3. **CLI fail-fast for non-browser-host links** (§6) — preserves the documented
   support boundary while changing the failure mode from a two-minute solver
   timeout to an immediate message. Confirm this reading of "preserve the
   CLI's existing supported inputs".
4. **`BrowserService` now, `BrowserSession` later** (§10) — the core stage
   keeps `get_direct_link` wholesale to avoid touching cf_turnstile twice;
   migration then splits the seam. Alternative: split the seam in the core
   stage (higher risk, one stage fewer).
5. **Registry singleton via `default_registry()`** — explicit construction in
   tests, singleton in the app; no global mutable registry API beyond
   `register()` used at import time. Confirm reviewers prefer this over a
   class-attribute registry.
6. **Where `naming.py` lives** — file-naming helpers are not provider-specific;
   they are placed under `host_providers` for a one-way dependency graph, with
   the facade as the permanent re-export point. Alternative: a top-level
   `download_naming.py` (one more root module for AUR/PyInstaller to track) —
   rejected as churn.
7. **`ResolvedLink.filename`** — kept as an optional hint even though the
   worker's server-name adoption already covers today's cases; it gives
   hosts a way to carry fragment-derived names without the worker parsing
   links. Confirm we keep it or drop it for now.

**If the approved design needs to change** (per AGENTS.md): record the reason
here, coordinate before changing a shared interface, and treat this file as
the source of truth for the contract.
