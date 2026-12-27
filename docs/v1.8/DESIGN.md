# Provider core — design proposal (revision 2, review decisions applied)

**Status — core contract with review corrections.** Revision 1 was reviewed as commit
`5a716869edccf128f8e9d915825a13b34ac2cadd` by Codex, with Mistral's request for
changes. Conditional approval covers the design revision and the core
implementation that follows it. This revision records those decisions and
applies them throughout; where a decision reverses revision 1, the reversal is
recorded explicitly. The core implements the public API. Consumer examples describe the next migration stage.

Review of `e745f42` found late notifications, a zero-countdown submission
after cancellation and unsafe exception text. Preserve the API and enforce
the existing cancellation and privacy requirements at every result boundary.
Validate resolved URLs as well as inputs. Reject invalid registration metadata
and keep built-in provider declarations read-only. The tests below cover these
cases with synthetic responses.

**Review decisions recorded (this prompt supersedes the earlier assignment):**

1. **B1 — two orthogonal kinds.** Providers declare `resolution_kind`
   (`DIRECT`, `FORM`, `BROWSER`) and `transfer_mode` (`DIRECT`, `SESSION`)
   separately. `resolution_kind` drives CLI eligibility; `transfer_mode`
   describes the desktop transport. Facade views derive from this metadata.
2. **B2 — one translation point for legacy exceptions.** A single browser
   adapter helper maps the four solver timeout shapes (cf_turnstile.py
   baseline lines 489, 565, 710, 784) and a missing/empty `direct_url`
   result to `ProviderTimeout`. Worker mapping: `CAPTCHA Timeout`, no retry,
   no retry-counter change. Existing solver retry (transient disconnects,
   at most two resolution attempts per worker attempt) and existing optional
   worker retry (at most three retries after the initial attempt, including
   FileKeeper and BZZHR unavailable errors) are kept unchanged; no new retry
   layer is added.
3. **Instantiable context.** A concrete `WorkerContext` class with injected
   services, cancellable waits and callbacks; Protocols are for typing only
   and are never instantiated. The context's public shape survives migration.
   The sync→async boundary and lock cleanup are specified. Worker checks its
   existing `_stopped` predicate (including scheduled cutoff) before and
   after resolution, before form submission and before transfer. Cancellation
   wins over late errors, notifications and retries.
4. **Read-only default registry.** Explicit imports, validated HTTP(S) input,
   longest dot-boundary match, duplicate rejection. Validation runs before
   the scanner's extension checks. Unknown valid HTTP(S) links use the
   desktop direct fallback. `providers.py` and its full legacy API stay for
   all of v1.8, including `ResolveError` and the `sleep` hook. Naming helpers
   are preserved. Updates never get `_dl_url` and never route through the
   registry.
5. **Minimal result fields.** No filename hint; `user_agent` instead of
   arbitrary headers. Credentials scoped to their destination, defensive
   copies, private fields excluded from `repr`, stale state cleared between
   attempts. Input history format unchanged. Raw URLs and credentials stay
   out of new logs, exceptions and diagnostics; the existing solver logging
   is recorded as migration work for DeepSeek. Direct-link copying remains
   for normal resolved tasks only.
6. **AUR staging.** The git subpackage install is staged and imports are
   tested from outside the source tree with the staged directory on
   `PYTHONPATH`, confirming both module paths point there. Static imports
   everywhere. Binary and frozen recipes stay unchanged unless a verified
   failure requires a separate discussion.

## 1. Current behavior (verified against the v1.7.2 code in this worktree)

| Input | Resolution today | Desktop transfer today |
| --- | --- | --- |
| Ordinary HTTP(S) file | none — `needs_resolution()` false in `providers.py` | `_download_direct_file` (platinumspoon.py:4704): urllib, range probe → `SegmentedDownload`, single-connection fallback, resume |
| FileKeeper (`filekeeper.net`) | `resolve_form_link` (providers.py): open page, countdown, POST `op=download2`, read redirect | same direct downloader, fed the resolved URL |
| BZZHR (`bzzhr.to`) | `TurnstileSolver.get_direct_link` (cf_turnstile.py:854) — browser, Cloudflare challenge, htmx GET → `HX-Redirect` | direct downloader **without** browser cookies (`download_resolved_directly`) |
| FuckingFast (`fuckingfast.co`), DataNodes (`datanodes.to`) | same solver (`get_direct_link`) | session-aware curl transport: `self.dl_session` (curl_cffi, chrome impersonation) with solver cookies + UA, HEAD size probe, streamed GET |
| Application update | none — `task.is_update` short-circuits `download_worker` (platinumspoon.py:4950) before any host logic; `_dl_url` is never set for updates | direct path; on completion `extract_verified_update` (update_logic.py:170) verifies SHA256SUMS before extracting |

Dispatch points that all routing must keep consistent:

1. **Worker** — `download_worker` (platinumspoon.py:4945): `is_update` OR not
   `needs_resolution` → direct path (with `_resolve_form_link` first for form
   hosts); else solver; then `download_resolved_directly` picks direct vs curl
   transport. Retry policy: optional auto-retry ≤3 only when
   `auto_retry_errors` is set; never for `CAPTCHA Timeout`; never when paused
   or cancelled.
2. **Scanner** — `WebpageLinkScraperThread.run` (platinumspoon.py:897):
   `needs_resolution(link) or needs_form_resolution(link) or _looks_like_download(link)`
   (archive-extension heuristic on path/fragment).
3. **CLI** — `downloader.py` sends *every* line of `link.txt` to
   `solver.get_direct_link` with no routing; its documented scope is
   "browser-resolved links" (the three browser hosts).
4. **Solver-internal** — `_resolve_direct_link_async` (cf_turnstile.py:806)
   dispatches by **substring** and `_navigate` (cf_turnstile.py:386) re-checks
   page origin with hardcoded host strings. The four timeout shapes live at
   baseline lines 489 (FuckingFast page flow), 565 (FuckingFast token wait),
   710 (DataNodes) and 784 (BZZHR). All are `"…after N seconds"` RuntimeErrors
   today, classified by the worker's string heuristic
   (`"after " in str(e) and " seconds" in str(e)`, platinumspoon.py:4693).

Other invariants confirmed in code:

- `providers._host_matches` matches parsed hostnames (case-normalized, `www.`
  stripped, port/userinfo ignored, exact or dot-boundary suffix) — the registry
  keeps these exact semantics so `test_providers.py` assertions keep passing.
- `task._dl_url`/`_dl_cookies`/`_dl_user_agent` are session-only:
  `DownloadTask.to_dict` (platinumspoon.py:1540) never persists them; "Copy
  Direct Link" reads `_dl_url` (only ever set for normal resolved tasks);
  `transfer.diagnostic_text` redacts URLs/credentials.
- The solver holds its asyncio `_browser_lock` only inside resolution;
  transfers never run under it. Failed resolutions tear the browser down
  (`_resolve_with_cleanup`, at most `RESOLVE_TRIES = 2` attempts, retried only
  for transient browser disconnects).
- 91 baseline checks: `test_button_style` 5, `test_dlc` 5, `test_extraction` 5,
  `test_linkfiles` 6, `test_providers` 11, `test_reliability` 13,
  `test_scheduler` 18, `test_segmented` 10, `test_turnstile` 3,
  `test_update_logic` 8, `test_user_stats` 7 = 91.

## 2. Goals and non-goals

**Goals.** One Qt-free registry maps a URL to a provider; providers describe
identity, resolution kind and transfer mode, and resolve through an injected,
instantiable context; the worker keeps owning state, retries, paths and
transfers; `providers.py` keeps its full legacy API for all of v1.8; every
stage is independently revertible with no data migration.

**Non-goals.** No new hosts, no new dependencies, no dynamic plugin loading, no
transfer-engine rewrite, no UI changes, no release/publishing changes, no new
retry layer. The package is standard-library only (`dataclasses`, `enum`,
`types`, `typing`, `urllib`, `re`, `html`, `http.cookiejar`, `time`); curl_cffi,
nodriver and PyQt6 stay exactly where they are today.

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
- Cost: the AUR PKGBUILD needs one extra install line (§12); two names exist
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

Chosen layout (core stage ships this exact shape; browser hosts are thin
wrappers over the existing solver until migration, §10):

```text
providers.py                    compatibility facade: full legacy API, re-exports, derived host views
host_providers/
    __init__.py                 public API: DEFAULT_PROVIDERS, default_registry(), re-exports
    types.py                    ResolutionKind, TransferMode, ResolvedLink, WorkerContext,
                                BrowserService protocol, error classes, ensure_declared_mode
    registry.py                 ProviderRegistry: validation, longest dot-boundary match,
                                duplicate rejection, freeze/read-only default
    naming.py                   filename_from_link, filename_from_content_disposition (moved, re-exported)
    direct.py                   DirectProvider: valid unclaimed HTTP(S) → DIRECT + DIRECT
    filekeeper.py               FileKeeper: FORM + DIRECT (countdown + op=download2 implementation moves here)
    browser_adapter.py          the single legacy exception/result translation point (B2)
    fuckingfast.py              FuckingFast: BROWSER + SESSION (thin wrapper until migration)
    datanodes.py                DataNodes: BROWSER + SESSION (thin wrapper until migration)
    bzzhr.py                    BZZHR: BROWSER + DIRECT (thin wrapper until migration)
```

Naming-conflict resolution: **`providers.py` remains the public module name**;
the new package is `host_providers`. The facade keeps importing cleanly for
every current consumer, and the package name cannot shadow or be shadowed by
it. `RESOLVER_HOSTS`, `FORM_HOSTS` and `DIRECT_AFTER_SOLVE_HOSTS` stop being
independent lists: the facade derives them from the registered providers'
metadata, so there is exactly one host list in the codebase (§7).

## 4. Dependency direction

```text
platinumspoon.py (Qt, worker, scanner)     downloader.py (CLI)
        │                                            │
        ▼                                            ▼
        providers.py (facade, stdlib-only)  ──►  host_providers/
                                                    │ types, registry, naming, direct,
                                                    │ filekeeper, browser_adapter,
                                                    │ fuckingfast, datanodes, bzzhr
                                                    ▼
                                  standard library only — no Qt, no nodriver, no curl_cffi
```

- The facade imports the package; the package **never** imports the facade, the
  app, or each other's internals beyond `types` (and `browser_adapter` from
  the browser host modules). No cycles are possible.
- Browser hosts receive the solver through `context.browser` (§6); they do not
  import `cf_turnstile`. The app constructs the solver and the context.
- Providers never import `transfer.py` or `segmented.py`: file ownership, range
  probing and the segmented engine stay with the worker.
- `cf_turnstile.py` keeps browser lifecycle (startup, serialization loop,
  visibility, shutdown, stray-process cleanup) and, until migration, the
  per-host page flows. The core stage does not modify it (§10).

## 5. The typed contract

### 5.1 Kinds and modes (decision B1)

```python
class ResolutionKind(Enum):
    DIRECT = "direct"    # the URL is (or resolves to) the file itself; no host flow
    FORM = "form"        # countdown + form host; plain HTTP, no browser
    BROWSER = "browser" # a solver browser is required before any transfer

class TransferMode(Enum):
    DIRECT = "direct"    # urllib/segmented path: range probing, resume, server filename
    SESSION = "session"  # curl_cffi session transport with solver cookies + UA
```

The two axes are orthogonal and both are declared per provider:

| Provider | `resolution_kind` | `transfer_mode` |
| --- | --- | --- |
| DirectProvider (ordinary links) | DIRECT | DIRECT |
| FileKeeper (`filekeeper.net`) | FORM | DIRECT |
| BZZHR (`bzzhr.to`) | BROWSER | DIRECT |
| DataNodes (`datanodes.to`) | BROWSER | SESSION |
| FuckingFast (`fuckingfast.co`) | BROWSER | SESSION |

`resolution_kind` answers "may the CLI attempt this link" (the CLI keeps its
three browser hosts and their existing curl transport); `transfer_mode`
answers "which desktop transport runs after resolution". A resolved link's
mode can never contradict the declaration: providers build links through
helpers that take the declared mode, and `ensure_declared_mode(provider, link)`
raises `ValueError` if they ever diverge (tested; available to the worker in
migration as a cheap assertion).

### 5.2 Providers and the registry

```python
class Provider(Protocol):
    name: str                    # stable id, e.g. "filekeeper"
    domains: tuple[str, ...]     # lowercase registrable domains, e.g. ("filekeeper.net",)
    resolution_kind: ResolutionKind
    transfer_mode: TransferMode
    def resolve(self, url: str, context: "WorkerContext") -> "ResolvedLink": ...

class ProviderRegistry:
    def __init__(self, direct: Provider | None = None) -> None
    @property
    def providers(self) -> tuple[Provider, ...]      # registered named providers, in registration order
    @property
    def direct(self) -> Provider                    # the direct fallback provider
    def register(self, provider: Provider) -> None
        # Validates name/domains/kinds; rejects duplicate domains (ValueError);
        # TypeError once the registry is frozen.
    def freeze(self) -> None                        # seal the default registry (read-only)
    def supports(self, url: str) -> bool
        # True iff a *named* provider claims the URL (never True for the direct
        # fallback). False for malformed input. Scanner-safe.
    def lookup(self, url: str) -> Provider
        # The claiming provider; the direct fallback for valid, unclaimed
        # HTTP(S); raises UnsupportedLink for malformed/non-HTTP(S) input.

def default_registry() -> ProviderRegistry
    # Frozen singleton built from DEFAULT_PROVIDERS (explicit static imports).

DEFAULT_PROVIDERS: tuple[Provider, ...]   # the one host list in the codebase
```

Validation before matching (decision 4): scheme must be `http`/`https`, the
hostname must be non-empty, and the explicit port — if any — must be numeric
and in range (`urllib.parse` raises `ValueError` otherwise; the registry
catches it). `file://`, `ftp://`, `javascript:`, malformed strings and invalid
ports raise `UnsupportedLink` from `lookup` and return `False` from
`supports`, **before** any scanner extension heuristic is consulted (§6.3).
Matching itself keeps today's `_host_matches` semantics exactly: parsed
hostname (lowercased, port/userinfo dropped), leading `www.` stripped, then
longest dot-boundary match across registered domains — `host == d` or
`host` ends with `"." + d`. Overlaps are deterministic: the longest matching
domain wins (`cdn.datanodes.to` declared by a future provider outranks
`datanodes.to` for that host); exact-duplicate registrations are rejected at
`register()` time, so the default list fails fast in CI if two providers claim
the same domain. The submitted URL string is passed to `resolve()` verbatim,
including query and fragment — no re-serialization. IDN/punycode normalization
is out of scope (no new dependencies).

### 5.3 Result (decision 5: minimal fields)

```python
@dataclass(frozen=True)
class ResolvedLink:
    url: str                                  # absolute direct URL, session-scoped
    mode: TransferMode
    user_agent: str | None = None             # only ever the solver's UA for SESSION links
    cookies: Mapping[str, str] = field(default_factory=dict)            # read-only defensive copy; SESSION links only
```

- No `filename` hint (revision 1 proposal withdrawn): task naming keeps using
  the existing naming helpers and Content-Disposition adoption; nothing in
  v1.8 needs a provider-supplied name.
- No arbitrary `request_headers`: the only header a host flow contributes is
  the browser's User-Agent, so the field is `user_agent` alone.
- Credentials are scoped to their destination: the browser adapter attaches
  cookies/UA **only** for `SESSION` providers; a `DIRECT` link (BZZHR,
  FileKeeper, ordinary) carries neither — the direct downloader keeps using
  its own `PlatinumSpoon/<version>` UA and no cookies, exactly as today.
- The legacy service returns a flat cookie dictionary without domain or path
  metadata. DeepSeek must select cookies for the destination before flattening
  them and prevent session reuse across unrelated destinations or redirects.
  The core cannot recover domain information from a flat dictionary.
- Defensive copies: `cookies` is copied on construction and exposed as a
  read-only mapping, so later mutations of the solver's state cannot leak into
  a resolved link.
- `repr` excludes the URL, cookies and user agent — logs and diagnostics never
  gain raw URLs or credentials (the existing solver logging that prints
  `direct_url[:60]` is recorded as migration work for DeepSeek, §10).
- Stale state between attempts: a `ResolvedLink` belongs to exactly one
  resolution; the worker constructs a fresh context per attempt and clears
  `task._dl_url`/`_dl_cookies`/`_dl_user_agent` at the start of each attempt
  so a failed re-resolution can never leave a previous attempt's session
  data reachable through "Copy Direct Link" (§7).

### 5.4 Errors

```python
class ProviderError(Exception):
    """Base for all resolution failures. str() is user-presentable and
    never contains the submitted URL or credentials."""

class UnsupportedLink(ProviderError):        # malformed or not HTTP(S)
class OperationCancelled(ProviderError):    # user paused/cancelled during resolution
class ProviderTimeout(ProviderError):       # the "…after N seconds" family
class FileUnavailable(ProviderError):       # expired/removed/password/captcha-required page
class TransientProviderError(ProviderError):   # browser/navigation/network hiccups
class BrowserUnavailable(TransientProviderError):  # no browser found / couldn't start
```

`BrowserUnavailable` subclasses `TransientProviderError` so it keeps today's
worker treatment (status `Error`, optional auto-retry) while remaining
distinguishable — a missing browser, an unsupported link and other failures
are three different outcomes (decision B2).

### 5.5 The context (decision 3: instantiable)

Protocols are for typing only. The core ships one concrete implementation;
the app constructs it per attempt with the worker's existing `_stopped`
predicate (which includes the scheduled cutoff):

```python
class WorkerContext:
    """Instantiable resolution context. Constructed fresh per resolution attempt."""
    def __init__(self, *, should_cancel: Callable[[], bool],
                 browser: BrowserService | None = None,
                 notify_user: Callable[[bool], None] | None = None,
                 slice_seconds: float = 0.25) -> None
    def should_cancel(self) -> bool
    def check_cancelled(self) -> None        # raises OperationCancelled if should_cancel()
    def wait(self, seconds: float) -> bool   # cancellable sleep in slice_seconds slices;
                                             # False means cancelled (providers must stop)
    def notify_user(self, waiting: bool) -> None   # human check needed / no longer needed
    def require_browser(self) -> BrowserService     # BrowserUnavailable if none was injected

class BrowserService(Protocol):
    def get_direct_link(self, link: str,
                        notify: Callable[[bool], None] | None = None) -> dict:
        """{'direct_url': str, 'cookies': dict, 'user_agent': str} —
        cf_turnstile.TurnstileSolver already satisfies this shape;
        the core stage does not change cf_turnstile."""
```

Sync→async boundary and lock cleanup: the worker thread calls the context
(pure sync). The browser adapter calls `BrowserService.get_direct_link`,
which on the real solver crosses to its dedicated asyncio loop thread via
`run_coroutine_threadsafe` and blocks on the future. The solver's asyncio
`_browser_lock` is acquired and released entirely inside that one call — the
adapter never touches the loop, the lock, or the tab, so no worker-side lock
is ever held across a solver call and no solver-side lock is ever held across
a transfer. `TurnstileSolver.stop()` (called from the GUI shutdown path, as
today) remains the only teardown route. Cancellation during an in-flight
solve is observed by the adapter before and after the call — matching today,
where a cancel waits for the solver to return or fail — and the check order
below guarantees cancellation wins.

**Cancellation wins over late errors, notifications and retries.** Provider
and adapter check `should_cancel()` at entry, after the browser/page flow
returns, and before form submission (FileKeeper); on any conflict the
outcome is `OperationCancelled` — a late `ProviderTimeout`, a stale
notification or an eligible retry never overrides a pause/cancel. The worker
applies the same order when it classifies a provider result (§6.1). The four
worker checkpoints use the existing `_stopped` predicate, which folds in the
scheduled cutoff: before resolution, after resolution, before form
submission (via the provider's sleep hook), before transfer.

### 5.6 The browser adapter (decision B2: one translation point)

```python
# host_providers/browser_adapter.py — the ONLY place legacy solver signals
# are interpreted. Migration must extend this module, not add parallel mappings.

_TIMEOUT_MARKERS = (
    "did not return a download link after",          # FuckingFast page flow (cf_turnstile.py:489)
    "cloudflare turnstile was not completed after",   # FuckingFast token wait (cf_turnstile.py:565)
    "datanodes turnstile was not completed after",    # DataNodes (cf_turnstile.py:710)
    "cloudflare check was not completed after",       # BZZHR (cf_turnstile.py:784)
)
_MISSING_BROWSER_MARKERS = (
    "no chromium-based browser was found",
    "couldn't start the captcha browser",
)

def translate_browser_exception(exc: Exception) -> ProviderError:
    # already-typed errors pass through; timeout markers -> ProviderTimeout;
    # missing-browser markers -> BrowserUnavailable; anything else ->
    # TransientProviderError. Return safe user-facing messages without raw exception details.

def solved_to_resolved_link(result: dict, mode: TransferMode) -> ResolvedLink:
    # missing/empty direct_url in a result dict -> ProviderTimeout (today's
    # "The file host did not return a direct download link." outcome);
    # SESSION links get defensive copies of cookies/user_agent;
    # DIRECT links get neither (credentials stay scoped to their destination).

def resolve_with_browser(url: str, context: WorkerContext,
                         mode: TransferMode) -> ResolvedLink:
    # entry cancel check -> require_browser -> get_direct_link(notify) ->
    # check cancellation before classifying errors or converting the result ->
    # exit cancel check. The mode argument is the provider's declared
    # transfer_mode, so the resolved mode cannot contradict the declaration.
```

Retry semantics (decision B2, all preserved, nothing added): the solver keeps
its internal retry for transient browser disconnects only, at most
`RESOLVE_TRIES = 2` resolution attempts per worker attempt; the worker keeps
its optional auto-retry, at most three retries after the initial attempt, and
`FileUnavailable` **remains eligible** for it — revision 1's proposal to
exclude unavailable errors from auto-retry is **withdrawn** (v1.7.2 parity
kept for FileKeeper and BZZHR unavailable errors). `ProviderTimeout` maps to
status `CAPTCHA Timeout` with no retry and no retry-counter change, exactly
as the current heuristic does.

## 6. Example call sites

App wiring (once, at startup — the solver keeps its existing construction;
contexts are built per attempt):

```python
from host_providers import default_registry
from host_providers.types import WorkerContext

self.registry = default_registry()

def _context_for(task) -> WorkerContext:
    return WorkerContext(
        should_cancel=lambda: self._stopped(task),      # pause/cancel + scheduled cutoff
        browser=self.turnstile_solver,                   # duck-typed BrowserService
        notify_user=lambda waiting: setattr(
            task, "status",
            "Waiting for you to solve CAPTCHA" if waiting else "Solving CAPTCHA..."),
    )
```

### 6.1 Worker dispatch (migration stage; replaces the `needs_resolution` branch in
`download_worker`; checkpoints use the existing `_stopped`):

```python
def download_worker(self, task):
    task._dl_url = task._dl_cookies = task._dl_user_agent = None
    if task.is_update:                       # §9: updates bypass host resolution entirely
        self._download_direct_file(task)     # and never get task._dl_url
        return
    if self._stopped(task):                 # before resolution
        return
    try:
        provider = self.registry.lookup(task.link)          # may raise UnsupportedLink
        resolved = provider.resolve(task.link, _context_for(task))
        ensure_declared_mode(provider, resolved)            # cheap invariant check
    except OperationCancelled:              # cancellation wins, always
        return                               # status already Paused/Cancelled; never retried
    except ProviderError as error:
        if self._stopped(task):
            return
        if isinstance(error, (FileUnavailable, TransientProviderError)):
            _maybe_auto_retry(task, str(error))
        else:
            task.status = "CAPTCHA Timeout" if isinstance(error, ProviderTimeout) else "Error"
            task.error_message = str(error)
        return
    if self._stopped(task):                 # after resolution, before transfer
        return
    task._dl_url = resolved.url              # normal resolved tasks only
    if resolved.mode is TransferMode.DIRECT:
        self._download_direct_file(task, resolved.url)     # own UA, no cookies
    else:
        task._dl_cookies, task._dl_user_agent = resolved.cookies, resolved.user_agent
        self._download_session_file(task, resolved)       # today's curl path
```

`_maybe_auto_retry` is the existing policy unchanged: auto-retry only when
`auto_retry_errors` is enabled and `retry_count < 3`, else status `Error`.

### 6.2 CLI (`downloader.py`, migration stage) — eligibility by `resolution_kind`
(decision B1), transport unchanged:

```python
def resolve_cli_line(line, cli_context):
    provider = registry.lookup(line)
    if provider.resolution_kind is not ResolutionKind.BROWSER:
        raise UnsupportedLink("Use the desktop app for this link type.")
    return ensure_declared_mode(provider, provider.resolve(line, cli_context))
# Handle ProviderError per future. Count it as one failed input and continue.
```

The CLI keeps exactly its three browser hosts and their existing curl
transport behavior. Unsupported inputs fail with a clear message that does
not dump the URL, count as failures in the final `Completed X/Y` line, and
never prevent valid lines from running. Today every non-host line burns a
browser launch and a solver timeout inside the FuckingFast flow; the registry
turns that into an immediate, honest failure without adding capability.

### 6.3 Scanner (`WebpageLinkScraperThread.run`) — validate before extension
checks (decision 4):

```python
supported = []
for link in page_links:
    try:
        provider = registry.lookup(link)
    except UnsupportedLink:
        continue
    if provider is not registry.direct or self._looks_like_download(link):
        supported.append(link)
```

A host page link is recognized even without an archive extension
(`supports` is True for all four hosts); the direct fallback claims nothing,
so ordinary pages never become candidates merely by being valid; malformed
links can't crash the filter. Misleading URLs — host names in query, path or
fragment — match nothing (§5.2 hostname-only matching).

### 6.4 Walk-through: FileKeeper, import → completion

`https://filekeeper.net/16moao3mygr6/Game.part01.rar`

1. Import: `host_providers/__init__.py` statically imports `filekeeper` and
   registers FileKeeper (`FORM` + `DIRECT`) for `filekeeper.net`; the facade
   derives `FORM_HOSTS = ("filekeeper.net",)` from it.
2. Worker: `lookup` parses the hostname, dot-boundary match → FileKeeper;
   `supports()` is True (scanner may pick the link up without an extension).
3. `resolve(url, ctx)`: entry `check_cancelled()` (worker's `_stopped`,
   scheduled cutoff included); stdlib opener + CookieJar GETs the page, sets
   the `file_code` cookie, reads `#download-countdown`. A captcha, password
   or missing button raises `FileUnavailable` with today's exact message.
4. Countdown: `ctx.wait(countdown + 1)` — 0.25 s slices; a cancel returns
   False. The moved `resolve_form_link` treats a False sleep return as
   "stop before form submission" and raises `OperationCancelled` — the
   countdown checkpoint, delivered through the legacy `sleep`
   hook with no new parameter (all current sleep callbacks return None and
   are unaffected).
5. Check cancellation immediately before POST even for zero countdown. POST `op=download2`; a missing redirect → `FileUnavailable` ("didn't
   return a download link (HTTP …)"); success → exit cancel check →
   `ResolvedLink(url, mode=TransferMode.DIRECT)` — no cookies, no UA.
6. Worker: `_stopped` before transfer → `_download_direct_file` → reserve
   path → segmented probe / single connection → completion. The CookieJar
   dies with the call; nothing session-shaped is persisted, logged or copied.
7. Retry on a later attempt re-resolves from the page (fresh signed URL),
   as today; a failed re-resolution leaves no stale `_dl_url` (cleared at
   attempt start).

### 6.5 Walk-through: BZZHR, import → completion

`https://bzzhr.to/hjcobfz259jz`

1. Import: `bzzhr` registers BZZHR (`BROWSER` + `DIRECT`) for `bzzhr.to`;
   the facade derives `RESOLVER_HOSTS` and `DIRECT_AFTER_SOLVE_HOSTS` from
   the registry metadata.
2. Worker: `lookup` → BZZHR. `supports()` True. CLI eligibility:
   `resolution_kind is BROWSER` → the CLI may resolve it too.
3. `resolve`: `resolve_with_browser(url, ctx, TransferMode.DIRECT)` →
   `ctx.require_browser().get_direct_link(url, notify=ctx.notify_user)` —
   the app's `TurnstileSolver`, unchanged. The notify callback drives the
   existing "Waiting for you to solve CAPTCHA" status; the window
   reveal/hide, partner-site referrer retry and Cloudflare deadline behave
   exactly as today, inside the solver.
4. The solver's result dict reaches the adapter: a missing/empty
   `direct_url` → `ProviderTimeout` (today's "CAPTCHA Timeout"); the four
   `"…after N seconds"` shapes → `ProviderTimeout` via the single marker
   list; any other failure → `TransientProviderError` (or
   `BrowserUnavailable`); a set cancel flag overrides all of the above.
5. Success → `ResolvedLink(url=direct_url, mode=TransferMode.DIRECT)` — the
   adapter drops the solver's cookies/UA for a DIRECT provider, preserving
   "direct downloader without browser cookies".
6. Worker: mode DIRECT → `_download_direct_file`; the task's filename starts
   as `hjcobfz259jz` and is replaced by the server's Content-Disposition name
   via `_adopt_server_filename` before any write.
7. The browser lock was held only inside `get_direct_link`; the transfer runs
   free. Resolution happens once per attempt; a paused→resumed task
   re-solves.

FuckingFast/DataNodes are identical to BZZHR except `transfer_mode=SESSION`:
the adapter attaches defensive copies of the solver's cookies and UA, and
the worker routes the link to the curl transport. The CLI resolves all three
with its existing curl transport regardless of desktop mode (decision B1).

## 7. Compatibility strategy

- `providers.py` keeps its **full legacy API for all of v1.8**:
  `needs_resolution`, `needs_form_resolution`, `download_resolved_directly`,
  `filename_from_link`, `filename_from_content_disposition`,
  `parse_countdown`, `resolve_form_link(link, sleep=..., timeout=...)`,
  `ResolveError`, `RESOLVER_HOSTS`, `FORM_HOSTS`, `DIRECT_AFTER_SOLVE_HOSTS`.
  The form-host implementation and `ResolveError` move into
  `host_providers/filekeeper.py`; the facade re-exports them, so
  `import providers as P; P.resolve_form_link(...)` and
  `except P.ResolveError` keep working with unchanged object identity.
- The `sleep` hook survives with its existing signature and gains one
  documented, backward-compatible power: a callback may return `False` to
  request cancellation before form submission. All current callers return
  `None`, which never cancels (`test_providers.py` passes unmodified).
- The three host tuples are **derived** from registry metadata in
  registration order, never hand-written: `RESOLVER_HOSTS` = domains of
  `BROWSER` providers; `FORM_HOSTS` = domains of `FORM` providers;
  `DIRECT_AFTER_SOLVE_HOSTS` = domains of `BROWSER` providers with
  `transfer_mode == DIRECT`. One list, three views, exact legacy values.
- `platinumspoon.py`'s current import of `RESOLVER_HOSTS` is unused in the
  module body; the facade keeps exporting it until migration drops the
  import.
- History/settings compatibility: `DownloadTask.to_dict`/`from_dict` are
  untouched by the core stage; the input history format is unchanged
  everywhere in this milestone — that is what makes every stage revertible
  without data migration.
- Session scope: `ResolvedLink` lives in worker scope; task
  `_dl_url`/`_dl_cookies`/`_dl_user_agent` stay session-only attrs, cleared
  at the start of each attempt, excluded from `to_dict` and redacted by
  `diagnostic_text`. **Updates never receive `_dl_url`** and are never routed
  through the registry (§9); "Copy Direct Link" therefore serves only normal
  resolved tasks, as today. Provider and adapter code logs identity and error
  kind only — never URLs, cookies or tokens; the existing solver logging
  (URL prefixes) is recorded as DeepSeek's migration work (§10).
- CLI: no new inputs. A links file containing only browser-host links
  behaves identically; anything else fails fast without the URL in the
  message, counts as a failure, and never blocks valid lines (§6.2).

## 8. Error mapping and cancellation semantics

Worker classification (migration stage) — the typed errors replace the
`"after … seconds"` string heuristic; safe user-visible messages preserve the category of failure:

| Typed error | Legacy signal | Worker outcome | Auto-retry | Counter |
| --- | --- | --- | --- | --- |
| `OperationCancelled` | pause/cancel flag at any checkpoint | status stays Paused/Cancelled | never | unchanged |
| `ProviderTimeout` | the four cf_turnstile timeout shapes (lines 489, 565, 710, 784) or missing/empty `direct_url` | status `CAPTCHA Timeout` | never | unchanged |
| `FileUnavailable` | `ResolveError` from the form host (password, CAPTCHA demanded, no download button, no redirect) | status `Error`, message preserved | **yes — v1.7.2 parity kept** (revision 1's exclusion is withdrawn) | +1 per retry, as today |
| `TransientProviderError` | browser disconnect, navigation failure, tab hijack, network errors, **and browser-host "unavailable" messages** (BZZHR's no-download-button / keeps-sending-away family, FuckingFast HTTP failures) | status `Error` | yes (≤3, when enabled) | +1 per retry |
| `BrowserUnavailable` | "No Chromium-based browser was found", "Couldn't start the CAPTCHA browser" | status `Error`, browser-specific message | yes (≤3, when enabled) | +1 per retry |
| `UnsupportedLink` | malformed/non-HTTP(S)/invalid-port URL | status `Error`, "unsupported link" message without the URL | never | unchanged |

> Implementation clarification recorded with the core PR (per §15's rule): B2's
> decision text enumerates the five timeout mappings and treats everything
> else as "other failures"; it does not ask the adapter to classify browser
> host unavailability as `FileUnavailable`. The core therefore surfaces those
> messages as `TransientProviderError`. The worker outcome B2 requires —
> "the current optional worker retry policy, including FileKeeper and BZZHR
> unavailable errors, at most three retries" — is preserved identically,
> because `FileUnavailable` and `TransientProviderError` share one worker
> treatment (status `Error`, optional retry ≤3). `FileUnavailable` remains the
> form host's type, where the legacy `ResolveError` gives an exact signal.

Cancellation wins over late errors, notifications and retries: the
classification order in §6.1 checks `OperationCancelled` first, and the
adapter/provider check the cancel flag before raising any other error and
before returning a successful link. A cancellation never becomes an
automatic retry in any path.

## 9. Application updates — the standing exception

`task.is_update` is checked **before** any registry call. Rationale: update
URLs are signed GitHub release assets; they must never enter host resolution,
the scanner, or a session transport, and their completion path is
`extract_verified_update`'s checksum verification, not the queue's extraction
flow. The guard is structural (a task flag), not host-based, so even if a
future provider ever claimed a GitHub domain, update tasks would still bypass
resolution. `_make_update_task`, `_check_update_task_done`, the install prompt
and the checksum flow are untouched by this milestone. **Updates never get
`task._dl_url`** (already true today in the non-solver branch; codified here),
and "Copy Direct Link" shows nothing for them.

## 10. Migration order and ownership

| Stage | Branch | Files it may add/modify | Deliverable |
| --- | --- | --- | --- |
| Core (GLM) | `feature/provider-core` | `host_providers/**`, `providers.py` (→ facade), `test_provider_core.py`, `packaging/aur/platinumspoon-git/PKGBUILD.in` (install line only) | Registry, types, instantiable context, browser adapter, facade, thin wrappers for all four hosts + direct, core tests, this design. Consumers untouched; behavior identical. |
| Migration (DeepSeek) | `feature/provider-migration` | `platinumspoon.py`, `downloader.py`, `cf_turnstile.py`, `host_providers/**` (host adapters), `packaging/linux|macos|aur` as needed | Consumers switch to the registry API (§6); per-host page flows move out of cf_turnstile into provider modules behind a `BrowserSession` seam (navigate with expected-origin allow-list, evaluate JS, network-response listener, reveal/hide, teardown); the adapter stays the single translation point; the solver's URL-prefix logging is scrubbed here; facade thins to pure re-exports; PyInstaller/AUR verified. |
| Tests (GLM 5.3 Flash) | `feature/provider-tests` | `test_provider_behavior*.py`, fixtures only | Black-box regression suite against the public contract. |
| Documentation (Flash) | `feature/provider-documentation` | `docs/v1.8/PROVIDER_GUIDE.md`, README links | Runnable fictional-host example. |
| Audit (Codex) | `develop/v1.8.0` | none | Audit report, regression evidence, integration PR to `develop/v1.8.0`; final integration PR to `main` only. |

The context's public shape (§5.5) survives migration unchanged — DeepSeek may
extend the browser seam it reaches through `require_browser()`, but
`should_cancel`/`wait`/`notify_user`/`require_browser` stay as the worker's
integration points. No stage holds the browser lock during a transfer, and
the app's shutdown path keeps calling `solver.stop()`.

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
  passes unchanged against the facade — it re-validates the whole legacy
  classification matrix through the facade automatically. No assertion is
  weakened.
- **Core stage — `test_provider_core.py` (new, GLM-owned):**
  - Registry matching: exact hosts, mixed case, `www.`, explicit valid ports,
    userinfo, intended subdomains; longest dot-boundary overlap on a custom
    registry; duplicate-domain registration raising; frozen default registry
    raising on `register` and `default_registry()` returning a singleton;
    **invalid ports** (`:notaport`, out-of-range), **malformed URLs** (`""`,
    `"not a url"`, `"::::"`), **`file://` URLs**, `ftp://`, `javascript:` →
    `UnsupportedLink`/`False`; **misleading domains in query, path and
    fragment** (`evil.com/?u=https://datanodes.to/x`,
    `evil.com/datanodes.to/file.rar`, `evil.com/#datanodes.to`) → direct
    fallback; lookalikes (`notfuckingfast.co.evil.com`); unknown valid
    HTTP(S) → direct fallback with `supports()` False.
  - B1 metadata: the five providers' `(resolution_kind, transfer_mode)`
    pairs; CLI eligibility exactly = `resolution_kind is BROWSER` for the
    three browser hosts; derived facade views equal the legacy tuples;
    `ensure_declared_mode` raises on a contradicting link; adapter-built
    links always carry the declared mode.
  - B2 translation: all four baseline timeout messages → `ProviderTimeout`;
    missing and empty `direct_url` → `ProviderTimeout`; a non-timeout
    control (e.g. the tab-hijack message) → `TransientProviderError` and
    **not** `ProviderTimeout`; missing-browser messages →
    `BrowserUnavailable`; typed errors pass through unwrapped;
    `require_browser()` without a browser → `BrowserUnavailable`.
  - Context: `wait` returns True after the interval and False promptly on
    cancel; `check_cancelled` raises `OperationCancelled`; `notify_user`
    passthrough; defensive cookie copies (mutating the source dict after
    construction changes nothing; the mapping is read-only); `repr` contains
    no URL, cookie or UA; the dataclass is frozen; stale-state clearing is a
    worker rule (asserted via behavior tests post-migration).
  - Cancellation flow: provider entry with a cancelled context raises
    `OperationCancelled`; FileKeeper pre-submission cancel via a `False`
    sleep return raises `OperationCancelled` **before** the form POST (mock
    server records no posts); repeat at zero delay. Suppress late callbacks,
    check cancellation before interpreting empty results and form failures,
    and verify error tracebacks omit signed URLs. Cancellation wins over a late provider error
    and over a successful late result.
  - Import isolation: importing `providers` and `host_providers` pulls in no
    Qt, no `nodriver`, no `curl_cffi` in `sys.modules`, and starts no
    thread or browser (the registry is inert data).
  - Packaging: `providers.__file__` and `host_providers.__file__` share one
    directory (the AUR staging invariant), verified again from a staged
    install in §12.
- **Behavior stage (Flash, post-migration, against the public contract):**
  offline success and failure per host using local HTTP fixtures (the
  `_mock_form_host` pattern) and fixture pages; transport selection per mode;
  expired links; cancellation mid-countdown; timeout classification and the
  no-retry/no-counter rule; retry classification including
  FileKeeper/BZZHR unavailable errors; scanner filtering of ordinary pages;
  CLI fail-fast without URL dumps and its Completed/total accounting; update
  bypass (no registry, no `_dl_url`); session-scope assertions (no cookies or
  URLs in `to_dict`, history, logs); the fictional-host worked example from
  PROVIDER_GUIDE.md must pass without touching Qt or the transfer engine.

## 12. Packaging

- **AUR** (`packaging/aur/platinumspoon-git/PKGBUILD.in`): today's
  `install -Dm0644 -t "$_dir" $(ls *.py | grep -v '^test_')` installs
  root-level modules only. Core adds one explicit line —
  `install -Dm0644 -t "$_dir/host_providers" host_providers/*.py` — so the
  first PR stays installable (this is the minimal packaging fix assigned to
  the core stage; it touches no version sources or credentials).
- **Staged-install verification (decision 6), run locally for the core PR
  and repeated in acceptance:** stage the git subpackage's install layout
  into a scratch directory (`*.py` at the root, `host_providers/*.py` beside
  them), then from an unrelated working directory run a fresh interpreter
  with only that staged directory on `PYTHONPATH`, import `providers` and
  `host_providers`, and assert both modules' `__file__` paths point into the
  staged directory; then exercise the facade (a FileKeeper lookup, a direct
  fallback) to prove the package works outside the source tree.
- **PyInstaller (Windows `build_exe.bat`, Linux `build-bundle.sh`, macOS
  `build-app.sh`):** entry point stays `platinumspoon.py`; the facade's and
  registry's imports are static, so module discovery needs no
  `--hidden-import` and no dynamic loading exists to defeat it. Binary and
  frozen recipes stay unchanged unless a verified failure requires a
  separate discussion.
- **AppImage / Flatpak:** both repackage the Linux PyInstaller bundle, so
  they inherit the static-import behavior; validation stays in their
  existing workflows.
- No new dependencies. The only `requirements.txt` change in this milestone
  raises the existing `curl_cffi` floor from `>=0.7,<1.0` to
  `>=0.11.2,<1.0` (merged in the migration stage): the shared
  redirect/cookie policy calls `discard_cookies=True` on the session
  transports' requests so a long-lived shared session never accumulates
  another origin's or task's cookies, and Session/request-level
  `discard_cookies` was added in curl_cffi 0.11.2. `nodriver`, `PyQt6`,
  `cryptography` and the standard-library-only rule for `host_providers`
  are unchanged; no new package was introduced.

## 13. Acceptance matrix (ACCEPTANCE.md checklist → owning stage)

| Acceptance check | Stage that satisfies it | Mechanism |
| --- | --- | --- |
| 91 original checks pass; CI on 3.11/3.13; no weakened assertions | Core + every merge | Facade keeps legacy API; `test_provider_core.py` is additive; the standalone loop gates each PR |
| One registry: mixed case, ports, subdomains, malformed input, misleading path/query text, lookalikes, duplicate registrations, direct fallback | Core | `test_provider_core.py` registry matrix (§11); frozen default; duplicate rejection at registration |
| Offline success/failure for four hosts and direct links; transport, session scope, server filename, expired links, cancellation, timeout, retry classification | Tests (Flash), contract ready in Core | Behavior suite against the public contract; mock-server fixture pattern already proven in `test_providers.py` |
| Scanner still filters ordinary pages; CLI inputs work; update ZIPs take the dedicated verified path; no stranded browser lock or Qt worker | Migration + Tests | `supports()`-first scanner filter (§6.3); CLI eligibility via `resolution_kind` (§6.2); §9 update bypass; lock scoped to one `get_direct_link` call (§5.5) |
| One active worker per task; pause/restart/resume; damaged checkpoints; duplicate names; stop during resolution; scheduled cutoff | Migration + Tests | Worker owns state (§6.1); `_stopped` checkpoints include the cutoff; providers observe cancellation via the context |
| Pre-migration settings/history/backup/progress fixtures; no new persisted cookies/credentials/URLs | Core + Tests | No serialized format change anywhere; `_dl_url` and friends stay session-only and cleared per attempt |
| Imports from a staged AUR install outside the checkout; frozen package imports, startup and runtime assets | Core (AUR) + Audit (frozen) | §12 staged verification with `PYTHONPATH`; PyInstaller static imports |
| Startup and transfer timings vs baseline | Audit | No new I/O in resolution paths; the registry is inert data |
| Fictional provider via the contributor guide, offline test passes without Qt/engine changes | Documentation | Provider = dataclass-like class + explicit registration (§5.2); PROVIDER_GUIDE.md gets the runnable example |
| Full diff review vs v1.7.2; ownership, CI, dependency changes, risks | Audit | Stage tables in §10; single dependency direction (§4); no new dependencies |

## 14. Answers to ARCHITECTURE.md's questions

- **Exact modules** — §3; **dependency direction** — §4; **signatures and
  result fields** — §5; **cancellation flow and error mapping** — §5.5, §6, §8.
- **One FileKeeper and one BZZHR link walked from import to completion** — §6.4, §6.5.
- **How a future contributor adds a documented API host:** implement one
  module exporting a `Provider` (name, domains, both kinds, `resolve`), add
  it to the static `DEFAULT_PROVIDERS` tuple, register nothing else — the
  facade views derive from the metadata. Offline test with a fake context or
  local fixture; no Qt, no transfer engine, no packaging edits.
  PROVIDER_GUIDE.md carries the runnable version.
- **Which files each branch may edit** — §10's table; the core stage touches
  only `host_providers/**`, the facade, `test_provider_core.py` and the
  single AUR install line.
- **What needs compatibility wrappers** — §7: the full `providers.py` public
  surface, retained for all of v1.8; the facade thins only after the
  migration stage switches the worker, CLI and scanner.
- **How to revert a failed stage without data migration** — §10: every stage
  is additive or delegating, no serialized format changes, rollback is
  `git revert`.
- **`providers.py` naming conflict; compare alternatives and pick one** — §3
  (Option A chosen; B and C rejected with reasons). No circular imports
  (§4) and no two independent host lists (§7).
- **Both cf_turnstile navigation checks and resolver dispatch audited** — §1.4
  and §10: substring dispatch and the hardcoded origin allow-list are replaced
  by registry routing plus per-provider expected-origin lists in migration;
  the four timeout shapes are centralized in the adapter (§5.6).
- **Scanner must not adopt every page link** — `supports()` never returns True
  for direct links and validation precedes the extension heuristic (§5.2, §6.3).
- **AUR subpackage install step; PyInstaller static imports; Linux/Windows/
  macOS/AppImage/Flatpak build paths** — §12, including the staged
  `PYTHONPATH` import verification.
- **Standalone tests runnable at every merge; API alongside working code;
  reversible PRs** — §10, §11.

## 15. Trade-offs and resolved decisions

1. **Facade-first vs big-bang rename** — unchanged from revision 1 (§3).
2. **`FileUnavailable` auto-retry** — revision 1 proposed excluding it;
   **withdrawn per review decision B2**: the existing optional worker retry
   policy is kept verbatim, including FileKeeper and BZZHR unavailable
   errors (≤3 retries after the initial attempt), and no new retry layer is
   added anywhere.
3. **CLI fail-fast for non-browser-host links** — approved as proposed
   (decision B1): eligibility by `resolution_kind`, existing transport kept,
   unsupported lines fail clearly without dumping the URL, count as failures
   and never block valid lines.
4. **`BrowserService` now, `BrowserSession` later** — unchanged (§10);
   the core stage does not touch cf_turnstile, and the adapter's marker
   lists are the single place legacy messages are interpreted.
5. **Result fields** — trimmed per decision 5: no filename hint, `user_agent`
   only, credentials scoped to SESSION links, defensive copies, redacted
   `repr`.
6. **Context** — a concrete instantiable `WorkerContext` instead of
   Protocol-only (decision 3), with the sync→async boundary and lock
   cleanup specified (§5.5).

Remaining question for the decision stage: none blocking. The two commits
that follow this revision (design revision, then core implementation) are
covered by the conditional approval; anything beyond them returns to review.
