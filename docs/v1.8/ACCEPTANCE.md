# Acceptance and final review

## Local checks

Use a virtual environment with `requirements.txt` and 7-Zip available. From the repository root in Bash, run the following in a subshell. Each test script is a separate process. Plain unittest discovery can find zero tests here.

```bash
(
  set -e
  export QT_QPA_PLATFORM=offscreen
  python scripts/check_versions.py
  python -m compileall -q *.py scripts
  for t in test_*.py; do python "$t"; done
)
```

Use a temporary home directory for any GUI runs. The local workspace helper does this automatically. Compare test names as well as counts against v1.7.2. Record the Python version, branch, commit and actual results.

## Required evidence

- [ ] All 91 original checks still pass. CI passes on Python 3.11 and 3.13. No disabled assertions, removed checks or test-only production branches.
- [ ] One registry handles valid domain matching. Test mixed case, explicit ports, intended subdomains, malformed input, misleading path/query text, lookalikes, duplicate registrations and direct fallback.
- [ ] Offline success and failure tests cover all four existing hosts and direct links. Verify the appropriate transport, session scope, server filename handling, expired links, cancellation, timeout and retry classification.
- [ ] The scanner still filters ordinary web pages. Existing CLI inputs work. Update ZIPs take the dedicated verified path. User interactions and shutdown do not strand a browser lock or Qt worker.
- [ ] Confirm one active worker per task. Pause, restart and resume a local transfer, compare bytes and verify a single completion. Test damaged checkpoints, duplicate output names, stop during resolution and scheduled cutoff.
- [ ] Load pre-migration settings, history, backup and progress fixtures. Compare serialized output and verify no new cookies, request credentials or resolved URLs are persisted.
- [ ] Exercise imports from a staged AUR install outside the checkout. Check frozen package imports, startup and runtime assets. Record platforms that still need native validation. No production deployment during tests.
- [ ] Compare startup and local transfer timings against the baseline using the same machine, payload, settings and repeat count. Investigate material regressions.
- [ ] Add a fictional provider following the contributor guide in a disposable checkout. Confirm its offline test passes without changing Qt or the download engine.
- [ ] Review the complete diff against v1.7.2 and any intervening main changes. Check PR ownership, CI results, dependency changes and remaining risks. Identify blockers separately from follow-ups. Leave tagging and publication to a separate release decision.
