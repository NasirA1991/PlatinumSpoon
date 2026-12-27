# Adding a download provider

Start with the [worked example](#4-worked-example) to add a fictional
API host in a disposable copy of the repository. You'll write one module,
register it, extend two registry assertions and run five offline checks.
The GUI and download engine stay unchanged.

For reference, see the [provider contract](#3-the-contract-you-implement),
[browser flows](#9-browser-providers), [test instructions](#13-testing-your-provider)
and [submission checklist](#14-submission-checklist). [DESIGN.md](DESIGN.md)
explains the architecture. [ACCEPTANCE.md](ACCEPTANCE.md) lists release checks.

## 1. Do you need a provider at all?

The desktop app already downloads ordinary HTTP(S) files directly: the
direct fallback provider claims every valid link no named provider claims,
and the worker gives it range probing, resume, multiple connections and
the server's file name. **Add a provider only when a host needs extra
handling before the file URL exists.** The shipped providers are:

| Provider | Domains | `resolution_kind` | `transfer_mode` | What resolution does |
| --- | --- | --- | --- | --- |
| `direct` (fallback) | — claims nothing | `DIRECT` | `DIRECT` | nothing: the URL is the file |
| `filekeeper` | `filekeeper.net` | `FORM` | `DIRECT` | countdown + `op=download2` form post over plain HTTP |
| `bzzhr` | `bzzhr.to` | `BROWSER` | `DIRECT` | solver browser passes Cloudflare, reads an `HX-Redirect` |
| `datanodes` | `datanodes.to` | `BROWSER` | `SESSION` | browser walks the download steps, captures the direct URL |
| `fuckingfast` | `fuckingfast.co` | `BROWSER` | `SESSION` | browser clicks through, reads the `HX-Redirect` |
| `gofile` | `gofile.io` | `BROWSER` | `SESSION` | page signs the content request with `generateWT`; folder selection keeps stable IDs and resolves each file afresh |
| `fileditch` | `fileditchfiles.st` and siblings | `BROWSER` | `DIRECT` | follows the origin referrer, clicks Download, reads the signed URL |
| `filesyard` | `filesyard.com` | `BROWSER` | `DIRECT` | waits out the countdown (Turnstile if required) and posts to `/downloading` |
| `yandex` | `disk.yandex.ru`, `disk.yandex.com`, `yadi.sk` | `DIRECT` | `DIRECT` | calls the public Yandex Disk API; folders resolve to a ZIP |

The two axes are independent declarations:

- `resolution_kind` — **how the link is resolved**: `DIRECT` (ordinary links or a simple API request),
  `FORM` (countdown + form, plain HTTP) or `BROWSER` (a solver browser is
  required). The CLI also requires explicit `cli_enabled = True`. Adding
  browser support to the desktop app leaves CLI eligibility unchanged.
- `transfer_mode` — **which desktop transport runs after resolution**:
  `DIRECT` (urllib/segmented downloader, resume, server file name) or
  `SESSION` (curl_cffi transport carrying the browser's cookies and
  User-Agent). Declare `SESSION` only if the resolved URL genuinely needs
  browser credentials; BZZHR resolves through a browser yet downloads
  without cookies.

## 2. Where everything lives

```text
host_providers/                 the Qt-free provider core (stdlib only)
    __init__.py                 public API + DEFAULT_PROVIDERS — the ONE host list
    types.py                    kinds, ResolvedLink, WorkerContext, typed errors
    registry.py                 URL validation, domain matching, duplicate rejection
    direct.py                   the direct fallback (claims no domain)
    filekeeper.py               the FORM host (also hosts the legacy resolve_form_link)
    fuckingfast.py              a BROWSER + SESSION host (page flow lives here)
    datanodes.py                a BROWSER + SESSION host (page flow lives here)
    bzzhr.py                    a BROWSER + DIRECT host (page flow lives here)
    browser_adapter.py          the single legacy-signal translation point,
                                the BrowserSession seam, cookie scoping and
                                the shared redirect/cookie policy
    naming.py                   file-name helpers shared with the CLI
providers.py                    compatibility facade: full legacy API for all
                                of v1.8; its host tuples derive from the registry
platinumspoon.py                Qt app: worker, scanner — consumes the registry
downloader.py                   CLI — consumes the registry (BROWSER links only)
cf_turnstile.py                 solver: browser lifecycle, lock, loop; NO host names
test_provider_core.py           contract tests (pins the provider set)
test_provider_behavior*.py      black-box behavior + browser-flow offline tests
```

Rules that keep this maintainable:

- **Dependency direction:** the app and CLI import `host_providers`; the
  package never imports the app, the facade, `cf_turnstile`, `transfer.py`
  or `segmented.py`. Providers receive everything they need (browser,
  cancellation, notifications) through the injected `WorkerContext`.
- **Standard library only inside `host_providers`.** Importing the package
  pulls in no Qt, no `nodriver`, no `curl_cffi`, and starts no thread or
  browser (asserted by `test_provider_core.py`). Explain any proposed
  dependency before adding one — there is none today.
- **Host behavior lives in host modules; browser lifecycle stays in
  `cf_turnstile`.** A provider never touches the asyncio loop, the browser
  lock or nodriver; it drives pages through the `BrowserSession` seam.
- **Never hold the browser lock during a transfer**, and never persist
  session data (see §10).

## 3. The contract you implement

A provider is an ordinary class with four attributes and one method.
Structural typing is enough — no base class, no registration decorator:

```python
class MyProvider:
    __slots__ = ()
    name = "myhost"                        # stable id, used in logs and tests
    domains = ("myhost.example",)          # lowercase registrable domains, no "www."
    resolution_kind = ResolutionKind.DIRECT   # DIRECT | FORM | BROWSER
    transfer_mode = TransferMode.DIRECT       # DIRECT | SESSION

    def resolve(self, url, context):       # url: str, context: WorkerContext
        ...
        return ResolvedLink(url=direct_url, mode=self.transfer_mode)
```

`resolve` receives the submitted URL **verbatim** (query and fragment
included) and a fresh `WorkerContext` built per attempt. It returns one
`ResolvedLink` or raises one of the typed errors. That is the whole
contract: file writes, retries, path reservation, state transitions and
transfers all stay with the worker.

**`ResolvedLink`** (frozen dataclass, `host_providers/types.py`):

```python
ResolvedLink(url=..., mode=..., user_agent=None, cookies={})
```

- `url` must be an absolute HTTP(S) URL — construction validates it.
- `cookies`/`user_agent` ride along **only for `SESSION` links**; a
  `DIRECT` link carrying either raises `ValueError`.
- `cookies` is defensively copied and exposed read-only; mutating the
  source afterwards cannot leak into a resolved link.
- `repr()` is redacted (no URL, cookies or User-Agent), so printing or
  logging a link can never leak a signed URL.

**`WorkerContext`** — what the provider may call:

| Member | Meaning |
| --- | --- |
| `check_cancelled()` | raises `OperationCancelled` if the worker is stopping |
| `should_cancel()` | the same check as a boolean, for polling loops |
| `wait(seconds)` | cancellable sleep in 0.25 s slices; `False` means cancelled — stop before your next side effect |
| `notify_user(waiting)` | forward a "human check needed" / "no longer needed" signal |
| `require_browser()` | the injected `BrowserService`, or `BrowserUnavailable` |

The worker's `should_cancel` folds in pause, cancel **and the scheduled
cutoff**, so honouring it covers all three.

**Typed errors** (`host_providers/types.py`) — raise these, never bare
`RuntimeError`, and keep messages user-presentable and free of the
submitted URL, the resolved URL, cookies and tokens:

| Error | Raise it when | Worker outcome | Auto-retry |
| --- | --- | --- | --- |
| `UnsupportedLink` | the input is malformed/not HTTP(S) | `Error`, no retry | never |
| `OperationCancelled` | the task was paused/cancelled mid-resolution | status stays Paused/Cancelled | never |
| `ProviderTimeout` | a check or page flow wasn't completed in time | `CAPTCHA Timeout`, counter untouched | never |
| `FileUnavailable` | expired, removed, password or CAPTCHA-demanded page | `Error` | yes (≤3, when enabled) |
| `TransientProviderError` | navigation/network hiccups | `Error` | yes (≤3, when enabled) |
| `BrowserUnavailable` | no browser found / browser couldn't start (subclass of `TransientProviderError`) | `Error` | yes (≤3, when enabled) |

## 4. Worked example

The fictional host `stashbox.example` maps a file page at `/d/<id>` to
`GET /api/v1/direct/<id>`. The tests use reserved names for routing and
send HTTP requests only to a local server on `127.0.0.1`.

| API answer | HTTP | Meaning |
| --- | --- | --- |
| `{"status": "ok", "url": "https://cdn.stashbox.example/get/<id>.rar?sig=…"}` | 200 | the signed CDN link |
| `{"error": "not_found"}` | 404 | file removed |
| `{"error": "expired"}` | 410 | link expired |
| `{"error": "password"}` | 403 | password-protected |
| `{"error": "rate_limited"}` | 429 | slow down |

Stashbox needs one plain HTTP request, no browser and no form, and its
CDN link needs no cookies — so it declares `DIRECT` + `DIRECT`, making it
desktop-only (the CLI stays browser-hosts only).

Use a disposable copy. From the repository root in Bash, run the following
with the project virtual environment already activated. Keep using this
shell for the rest of the example.

```sh
example_dir=$(mktemp -d) && git archive HEAD | tar -x -C "$example_dir" && cd "$example_dir"
```

**Step 1 — create `host_providers/stashbox.py`:**

```python
"""Resolve fictional Stashbox file pages with a single API request."""
import json
import urllib.error
import urllib.parse
import urllib.request

from .types import (FileUnavailable, ResolutionKind, ResolvedLink,
                    TransferMode, TransientProviderError)

_TIMEOUT = 30  # seconds, one plain HTTP round trip

# The API's documented failure codes and the fixed, user-presentable
# message for each. Never include the submitted URL or the API answer.
_UNAVAILABLE = {
    "not_found": "The file is no longer available on stashbox.example.",
    "expired": "The file link has expired on stashbox.example.",
    "password": "This file is password-protected.",
}


class StashboxProvider:
    __slots__ = ()
    name = "stashbox"
    domains = ("stashbox.example",)
    # Simple API request. Only BROWSER providers are eligible for the CLI.
    resolution_kind = ResolutionKind.DIRECT
    # The CDN's signed URL needs no cookies -> transfer mode DIRECT.
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        """Resolve one Stashbox page through the host's documented API."""
        # Checkpoint 1: a paused or cancelled task must not touch the network.
        context.check_cancelled()
        parsed = urllib.parse.urlparse(url)
        file_id = parsed.path.rstrip("/").split("/")[-1]
        api = urllib.parse.urlunparse(parsed._replace(
            path=f"/api/v1/direct/{file_id}", params="", query="", fragment=""))
        request = urllib.request.Request(api, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            # A late error never overrides a cancellation.
            try:
                context.check_cancelled()
                code = json.loads(exc.read().decode("utf-8", "replace")).get("error", "")
            except (ValueError, AttributeError, OSError):
                code = ""
            finally:
                exc.close()
            context.check_cancelled()
            if isinstance(code, str) and code in _UNAVAILABLE:
                raise FileUnavailable(_UNAVAILABLE[code]) from None
            if code == "rate_limited":
                raise TransientProviderError(
                    "Stashbox is rate-limiting downloads from this network. "
                    "Try again later.") from None
            raise TransientProviderError(
                "Stashbox could not resolve the download link.") from None
        except Exception:
            # Network errors and malformed answers are transient, and a
            # cancellation raised here still propagates untouched.
            context.check_cancelled()
            raise TransientProviderError(
                "Stashbox could not be reached.") from None
        # Checkpoint 2: a cancellation wins over a late successful answer.
        context.check_cancelled()
        direct = payload.get("url") if isinstance(payload, dict) else None
        if not isinstance(direct, str) or not direct:
            raise FileUnavailable(
                "Stashbox did not return a download link for this file.")
        # ResolvedLink validates the URL, refuses session data for DIRECT
        # mode, copies defensively and redacts its repr.
        try:
            return ResolvedLink(url=direct, mode=self.transfer_mode)
        except ValueError:
            raise TransientProviderError(
                "Stashbox returned an invalid download address.") from None


STASHBOX = StashboxProvider()
```

**Step 2 — register it in `host_providers/__init__.py`.** Registration is
explicit and static — no directory scans, no entry points, so frozen
builds follow the imports:

```python
from .stashbox import STASHBOX, StashboxProvider     # with the other host imports

# in __all__, with the other providers:
    "StashboxProvider", "STASHBOX",

# the one host list in the codebase — append:
DEFAULT_PROVIDERS = (FUCKINGFAST, DATANODES, BZZHR, FILEKEEPER, STASHBOX)
```

That single edit wires the host everywhere: the worker routes its links to
your `resolve`, the scanner picks its page links up even without an
archive extension, the CLI tells users to use the desktop app (because the
kind is not `BROWSER`), and `providers.py`'s legacy host tuples stay valid
because a `DIRECT`+`DIRECT` host appears in none of them (they cover
`BROWSER`, `FORM` and `BROWSER`+`DIRECT` providers only).

**Step 3 — extend the pinned provider set in `test_provider_core.py`.**
Two spots enumerate the default registry and fail loudly when it changes —
extend both (this is deliberate: it forces you to acknowledge a routing
change in CI):

```python
# in test_default_registry_is_frozen_singleton:
    assert [p.name for p in registry.providers] == [
        "fuckingfast", "datanodes", "bzzhr", "filekeeper", "stashbox"]

# in test_b1_providers_declare_both_kinds:
        "stashbox": (ResolutionKind.DIRECT, TransferMode.DIRECT),
```

**Step 4 — add `test_stashbox_provider.py`** at the repository root (any
`test_*.py` there runs in the standalone loop and CI automatically). The
fixture is a local HTTP server on the loopback interface; the provider
derives its API endpoint from the submitted URL's origin, so pointing it at
the fixture exercises the real code offline:

```python
"""Offline checks for the fictional Stashbox provider (PROVIDER_GUIDE.md).

Run: python test_stashbox_provider.py

The fake API answers only on the loopback interface. These checks exercise
docs/v1.8/PROVIDER_GUIDE.md end to end — routing, offline resolution, error
mapping, cancellation and result guarantees — with no Qt, no browser, no
live network and no change to the download engine.
"""
import json
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from host_providers import (STASHBOX, WorkerContext, default_registry,
                            ensure_declared_mode)
from host_providers.types import (FileUnavailable, OperationCancelled,
                                  ResolutionKind, TransferMode,
                                  TransientProviderError)
import providers  # the legacy facade


def _fixture_api(answers):
    """A local server standing in for the fictional Stashbox API.

    ``answers`` maps a file id to ``(status, body_dict)`` — the fake JSON
    responses from the guide. Returns the shared request log and the server.
    """
    state = types.SimpleNamespace(requests=[], answers=answers)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            state.requests.append(self.path)
            file_id = self.path.rstrip("/").split("/")[-1]
            status, body = state.answers.get(file_id, (404, {"error": "not_found"}))
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return state, server


def _context(cancelled=False):
    return WorkerContext(should_cancel=lambda: cancelled)


def test_registry_routes_stashbox_and_only_stashbox():
    registry = default_registry()
    assert registry.lookup("https://stashbox.example/d/game01.rar") is STASHBOX
    # Intended subdomains, mixed case and 'www.' route to the same provider.
    assert registry.lookup("https://files.stashbox.example/d/game01.rar") is STASHBOX
    assert registry.lookup("HTTPS://WWW.Stashbox.Example/d/game01.rar") is STASHBOX
    assert registry.supports("https://stashbox.example/d/game01.rar") is True
    # Lookalikes and misleading text in another URL's query never match.
    assert registry.lookup("https://stashbox.example.evil.com/d/x") is registry.direct
    assert registry.lookup("https://evil.com/?u=https://stashbox.example/d/x") \
        is registry.direct
    assert registry.supports("https://stashbox.example.evil.com/d/x") is False
    # The derived legacy facade views are unchanged by a DIRECT+DIRECT host.
    assert providers.RESOLVER_HOSTS == ("fuckingfast.co", "datanodes.to", "bzzhr.to")
    assert providers.FORM_HOSTS == ("filekeeper.net",)
    assert providers.DIRECT_AFTER_SOLVE_HOSTS == ("bzzhr.to",)
    # The CLI stays browser-hosts only: Stashbox is desktop-only.
    assert STASHBOX.resolution_kind is ResolutionKind.DIRECT


def test_resolve_success_against_local_fixture():
    state, server = _fixture_api({
        "game01": (200, {"status": "ok",
                         "url": "https://cdn.stashbox.example/get/game01.rar?sig=synthetic"}),
    })
    try:
        link = f"http://127.0.0.1:{server.server_port}/d/game01"
        resolved = ensure_declared_mode(STASHBOX, STASHBOX.resolve(link, _context()))
        # Exactly one API GET; the download URL itself is never fetched here.
        assert state.requests == ["/api/v1/direct/game01"]
        assert resolved.url == "https://cdn.stashbox.example/get/game01.rar?sig=synthetic"
        assert resolved.mode is TransferMode.DIRECT
        assert not resolved.cookies and resolved.user_agent is None
        # The frozen result redacts the URL in repr: no signed URL can leak
        # into logs or diagnostics by printing a resolved link.
        assert "DIRECT" in repr(resolved)
        assert "sig=synthetic" not in repr(resolved)
    finally:
        server.shutdown()
        server.server_close()


def test_error_mapping_offline():
    state, server = _fixture_api({
        "gone": (404, {"error": "not_found"}),
        "old": (410, {"error": "expired"}),
        "locked": (403, {"error": "password"}),
        "busy": (429, {"error": "rate_limited"}),
        "broken": (500, "unexpected JSON string"),
        "badcode": (400, {"error": []}),
        "badurl": (200, {"status": "ok", "url": "file:///invalid"}),
        "noisy": (200, {"status": "ok"}),  # success shape without a URL
    })
    try:
        port = server.server_port
        cases = (
            ("gone", FileUnavailable, "no longer available"),
            ("old", FileUnavailable, "expired"),
            ("locked", FileUnavailable, "password-protected"),
            ("busy", TransientProviderError, "rate-limiting"),
            ("broken", TransientProviderError, None),
            ("badcode", TransientProviderError, None),
            ("badurl", TransientProviderError, "invalid download address"),
            ("noisy", FileUnavailable, None),
        )
        for file_id, expected_type, text in cases:
            link = f"http://127.0.0.1:{port}/d/{file_id}"
            try:
                STASHBOX.resolve(link, _context())
            except expected_type as exc:
                message = str(exc)
            else:
                raise AssertionError(f"{file_id} did not raise {expected_type.__name__}")
            if text is not None:
                assert text in message, (file_id, message)
            # Never echo the submitted URL into a user-visible message.
            assert link not in message and "127.0.0.1" not in message
    finally:
        server.shutdown()
        server.server_close()


def test_cancellation_wins_without_network():
    state, server = _fixture_api({})
    try:
        link = f"http://127.0.0.1:{server.server_port}/d/game01"
        try:
            STASHBOX.resolve(link, _context(cancelled=True))
        except OperationCancelled:
            pass
        else:
            raise AssertionError("a cancelled context must raise OperationCancelled")
        # The checkpoint fired before any side effect: no request was made.
        assert state.requests == []
    finally:
        server.shutdown()
        server.server_close()


def test_no_qt_no_browser_no_curl_imports():
    for module in ("PyQt6", "PyQt6.QtCore", "nodriver", "curl_cffi"):
        assert module not in sys.modules, f"{module} leaked into the provider core"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
```

**Step 5 — run it.** From the repository root:

```sh
python test_stashbox_provider.py
```

Expected output (each check on its own line):

```text
ok  test_cancellation_wins_without_network
ok  test_error_mapping_offline
ok  test_no_qt_no_browser_no_curl_imports
ok  test_registry_routes_stashbox_and_only_stashbox
ok  test_resolve_success_against_local_fixture

5 passed
```

These five checks ran offline against the merged v1.8 tree in a disposable
copy of the checkout: no Qt, no browser, no network beyond the loopback
fixture, and no change to `platinumspoon.py`, `downloader.py`,
`cf_turnstile.py`, the transfer engine or any packaging file. The full
suite alongside them reported 170 passing checks (the 165-check v1.8
baseline plus these 5).

## 5. Domain handling

All routing goes through `ProviderRegistry` (`host_providers/registry.py`),
and matching is deliberately conservative:

- **Validation before matching.** `lookup()` requires an `http`/`https`
  scheme, a non-empty host and, when specified, a valid port; control characters,
  malformed input and `file://`/`ftp://`/`javascript:` raise
  `UnsupportedLink` (and `supports()` returns `False`) *before* any host
  comparison — and before the scanner's archive-extension heuristic.
- **Only the hostname matches.** The parsed hostname is lower-cased, a
  trailing dot and a leading `www.` are stripped, and port/userinfo are
  dropped. A host name in a query, path or fragment (`evil.com/?u=…`,
  `evil.com/d/myhost.example/file.rar`) matches nothing.
- **Dot-boundary matching.** A link's host matches a declared domain when
  it equals it or ends with `"." + domain` — so intended subdomains
  (`files.stashbox.example`) route to the same provider, while lookalikes
  (`stashbox.example.evil.com`, `notstashbox.example`) never do. When
  several registered domains match, the **longest wins**, so a future
  provider may claim `cdn.datanodes.to` away from `datanodes.to`
  deterministically.
- **Declare registrable domains without `www.`.** Registration rejects a
  `www.`-prefixed declaration (matching strips it from hosts), invalid
  labels, and **exact duplicates** (`ValueError`) — two providers claiming
  one domain fail fast in CI instead of racing at runtime.
- **The default registry is frozen.** `default_registry()` is a singleton
  sealed after construction; `register()` on it raises `TypeError`.
  Tests build their own `ProviderRegistry()` instances (see
  `fixture_registry` in `test_provider_behavior.py` for a fixture-host
  pattern on `127.0.0.1`).

## 6. Registration is global and immediate

Adding a provider to `DEFAULT_PROVIDERS` changes three consumers at once —
know what each will do:

- **Worker** (`platinumspoon.py`, `download_worker`): clears the task's
  session state, bypasses resolution entirely for update tasks, checks the
  stop predicate, then `lookup()` → `resolve()` →
  `ensure_declared_mode()`. A `BROWSER` kind sets the "Solving CAPTCHA…"
  status first. A `DIRECT` mode result goes to the direct downloader
  (own User-Agent, no cookies); `SESSION` goes to the curl transport with
  the link's cookies and User-Agent. Every error path lands in the table
  in §3; cancellation returns silently.
- **Scanner** (`WebpageLinkScraperThread.run`): keeps a link when a named
  provider claims it (even without an archive extension), or when the
  direct fallback claims it *and* it looks like a download. Because
  `supports()` is never true for the direct fallback, ordinary web pages
  never become candidates just by being valid.
- **CLI** (`downloader.py`) accepts only explicitly enabled browser providers
  (FuckingFast, DataNodes and BZZHR). Other providers stay desktop-only.
- **Direct downloads on a share host** can be identified by an optional
  `is_direct_download(parsed)` predicate. The registry calls it after matching
  the domain. Gofile uses it for storage paths so the original URL reaches
  the direct downloader without opening a browser.

The legacy facade `providers.py` keeps its full API for all of v1.8, but
its host tuples describe only the browser and form hosts; a new
`DIRECT`-kind provider is intentionally invisible to `needs_resolution()`
and friends. New consumers must use the registry.

## 7. Cancellation

The worker can stop a task at any moment — pause, cancel or the scheduled
cutoff — and a cancellation must never become an error or an automatic
retry. The context makes this mechanical:

- Call `context.check_cancelled()` **at entry**, **after every external
  call** (HTTP, browser flow) and **before any side effect** that commits
  you (form submission, clicking a button).
- For waiting, use `context.wait(seconds)` instead of `time.sleep` in
  providers: it sleeps in 0.25 s slices and returns `False` when the task
  is stopping — treat `False` as "stop now" and raise `OperationCancelled`
  (or let the next `check_cancelled()` do it). FileKeeper's countdown
  shows the pattern.
- Cancellation wins over late errors, late notifications and late
  success: the adapter and the worker check the flag before classifying
  any outcome, so a timeout or a result that arrives after a cancel is
  discarded. Never schedule retries of your own — the worker owns retry
  policy end to end.

## 8. Errors

Raise the typed errors from §3 and keep messages fixed and
user-presentable: no URLs, no headers, no exception text from an HTTP
client or driver (those can contain signed paths or local paths). Map the
host's own failure reasons to the right type — "file gone" answers are
`FileUnavailable` (still eligible for the user's optional auto-retry, at
most three retries), while plumbing failures are `TransientProviderError`.
The worker's `Error`/`CAPTCHA Timeout` statuses, retry policy and counter
behavior are pinned by `test_provider_behavior.py`; do not invent new
statuses.

For **browser providers**, raise typed errors directly from the flow:
already-typed `ProviderError`s pass through the adapter unwrapped. The
marker-based translation in `browser_adapter.translate_browser_exception`
exists only for the three migrated legacy flows' `RuntimeError` texts — a
new flow's "…after N seconds" string would not match a marker and would
degrade to `TransientProviderError`. Raise `ProviderTimeout` yourself
instead.

## 9. Browser providers

When a host needs the solver browser, declare `BROWSER` and write the page
flow as an `async def flow(session, link)` function in the host module. You
never touch nodriver, the asyncio loop or the lock; the flow runs inside
the solver under its shared lock and cleanup, and it sees only the
`BrowserSession` seam (`host_providers/browser_adapter.py`):

| Seam member | Use |
| --- | --- |
| `session.open(link)` / `session.navigate(link, referrer=…, fresh_tab=…)` | go to pages; the solver checks the destination hostname against your allowed domains |
| `session.evaluate(js, await_promise=…, timeout=…)` | probe and drive page state; install fetch hooks |
| `session.click(selector)` | click a page element |
| `session.listen_response_urls(cb)` | capture network response URLs (e.g. DataNodes' `dlproxy`) |
| `session.reveal()` / `session.hide()` | show the window for a human check, hide it after |
| `session.user_agent()` / `session.cookies_for(destination)` | what the wrapper returns for the resolved link |
| `session.stop_requested`, `session.revealed` | poll the solver's state |

Then resolve through the adapter:

```python
def resolve(self, url, context):
    return resolve_with_browser(
        url, context, self.transfer_mode,
        flow=resolve_myhost, expected_domains=self.domains)
```

**Typed timeouts.** Never hardcode seconds. Compute every deadline from
the seam's typed settings so the user's `captcha_timeout` setting and the
solver's attempt policy stay in charge:

- `session.token_timeout` — seconds a check gets to pass on its own (from
  the app's `captcha_timeout` setting, passed to `TurnstileSolver`);
- `session.max_attempts` — page-flow attempts the solver makes (2);
- `session.user_solve_time` — extra seconds once the window is revealed
  for the user (90).

For example, use a wait budget of `session.token_timeout * session.max_attempts +
session.user_solve_time` seconds. Add it to the current monotonic time to
get a deadline. Check `session.stop_requested` on each poll. When the deadline passes, raise
`ProviderTimeout` with a fixed message. Call `reveal()` after the silent
window elapses so the user can complete an interactive check, and `hide()`
once it passes — `reveal`/`hide` drive the same "Waiting for you to solve
CAPTCHA" status as v1.7.2.

**Allowed domains.** `expected_domains` becomes the navigation allow-list:
the solver checks the resulting hostname against your domains and
raises `UnexpectedNavigationOrigin` on a mismatch (a transient error carrying only
the origin). Catch it when the host legitimately redirects to a partner —
BZZHR reopens with the partner as referrer — otherwise let it propagate as
a safe failure.

**Offline testing.** Drive the real flows without a browser exactly the way
CI does: `test_provider_behavior_browser.py` shows the full pattern —
scripted pages answering JS probes, a `FakePageSession` implementing the
seam, a `FlowRunnerService` (deliberately without the legacy
`get_direct_link`, so a fallback fails the test), a virtual clock patching
`asyncio.sleep`, and an end-to-end run of the real solver against a fake
nodriver browser. Reuse those doubles for a new browser host; the
black-box contract checks in `test_provider_behavior.py` and the app-level
checks in `test_provider_behavior_app.py` cover worker, CLI and scanner
behavior you should not need to duplicate.

## 10. Session boundaries

Credentials a host flow earns are the most sensitive data in the app. The
architecture scopes them tightly — preserve every rule:

- Cookies and the browser User-Agent exist **only on `SESSION` links**.
  A `DIRECT` link carries neither (the direct downloader uses its own
  User-Agent and no cookies, exactly like v1.7.2 BZZHR), and
  `ResolvedLink` enforces this at construction.
- A `ResolvedLink` belongs to exactly one resolution attempt. The worker
  clears `task._dl_url`, `task._dl_cookies` and `task._dl_user_agent` at
  the start of every attempt, so a failed re-resolution never leaves a
  previous attempt's signed URL reachable through "Copy Direct Link".
  Those fields never persist in history or settings, are redacted in
  diagnostics, and update tasks never get them.
- Browser cookies are scoped to their destination before flattening:
  `scope_cookies` keeps host-only cookies on their exact host (a
  subdomain's cookie never travels to the parent), honors dotted
  parent-domain cookies, path specificity and the `Secure` flag.
- Redirects never widen a session: `request_with_safe_redirects` (the one
  shared redirect/cookie policy for desktop and CLI) discards response
  cookies on every hop (`discard_cookies=True` — the reason v1.8 requires
  `curl_cffi>=0.11.2`), validates every redirect target as HTTP(S),
  refuses missing `Location` headers and loops, and forwards the
  destination's cookies **only while the redirect stays on the same
  origin** (`same_origin`: scheme + host + port all equal).

## 11. Why subdomain routing and strict origin checks differ

For a link on `files.stashbox.example`, three checks serve different purposes.

1. **Routing** chooses a provider. A declaration for `stashbox.example`
   includes its subdomains unless a more specific provider claims one.
2. **Cookie selection** uses the destination host, path and scheme. A
   host-only cookie for `stashbox.example` stays on that host. A cookie
   scoped to `.stashbox.example` can also match its subdomains.
3. **Redirects** compare each hop to the resolved URL's original scheme,
   hostname and effective port. A redirect from `files.stashbox.example`
   to `stashbox.example` changes the origin. The session transport drops
   the supplied cookies on that hop even though both URLs route to the
   same provider.

## 12. Packaging

Nothing to edit for a new provider — but know why it stays that way:

- **AUR** (`packaging/aur/platinumspoon-git/PKGBUILD.in`) installs the
  root-level modules and the whole subpackage with
  `install -Dm0644 -t "$_dir/host_providers" host_providers/*.py` — the
  wildcard picks up a new module automatically. The core test checks that
  both modules share a directory. To verify an actual staged install, run Python from
  outside the checkout with the staged directory on `PYTHONPATH` and
  confirm both `providers.__file__` and `host_providers.__file__` point
  inside it.
- **PyInstaller / AppImage / Flatpak** follow the static imports from the
  facade and `__init__.py`; no `--hidden-import`, no dynamic loading.
  Keep imports static in your module too.
- **Dependencies.** `host_providers` stays standard-library only. v1.8's
  only `requirements.txt` change raised the existing `curl_cffi` floor to
  `>=0.11.2,<1.0` (the session transports need `discard_cookies` for
  cookie isolation); no new package was introduced. Explain any proposed
  dependency and its packaging cost before adding it.

## 13. Testing your provider

The suite is standalone scripts — plain `unittest` discovery finds zero
tests here. From the repository root, run the loop CI runs (needs 7-Zip
for the archive tests):

```sh
python scripts/check_versions.py
python -m compileall -q *.py scripts host_providers
for t in test_*.py; do
    echo "== $t =="
    python "$t" || exit 1
done
```

Conventions that keep the loop honest:

- Name your file `test_*.py` at the repository root and follow the
  standalone pattern from the worked example (functions + a `__main__`
  block printing `ok <name>`); CI (Python 3.11 and 3.13) picks it up with
  no registration.
- Test **offline only**: synthetic URLs, local HTTP fixtures on
  `127.0.0.1`, fake browser services, a disposable home. Keep credentials,
  cookies, raw logs, personal downloads and signed URLs out of tests and
  review messages. Never touch the user's browser profile or real queue.
- Cover at minimum: routing (exact host, subdomain, mixed case, `www.`,
  lookalike, misleading query text, direct fallback), success and each
  documented failure mode, cancellation before the first side effect, and
  the no-Qt/no-browser import guarantee.
- Extend the pinned provider set in `test_provider_core.py` (§4, step 3),
  and re-run the **whole** loop: the v1.8 baseline is 165 checks — never
  weaken an assertion to make a change pass.

## 14. Submission checklist

1. One host module in `host_providers/`, stdlib only, no Qt/nodriver/
   curl_cffi imports, typed errors only, cancellation checkpoints in place.
2. Registration in `DEFAULT_PROVIDERS` (and `__all__`), plus the two
   pinned spots in `test_provider_core.py`.
3. An offline `test_<provider>.py` covering routing, success, failures,
   cancellation.
4. The full loop green locally; document the Python version and the
   reported check count (165 + your new checks).
5. In the PR: supported domains, the host's documented download flow,
   expected errors, session requirements, whether a browser is needed,
   reproduction steps and test evidence. New hosts are their own project —
   coordinate before registering a production domain, and never register a
   fictional `.example` host outside a disposable checkout.
