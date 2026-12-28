"""Live queue search and status-filter rules for PlatinumSpoon.

Pure Python, no Qt: the MainWindow owns the widgets and calls these helpers
to decide which rows a filter shows. Keeping the rules here makes them
testable headless and keeps host/URL handling out of the view layer.

Search data is deliberately limited to the filename, the batch folder name
and the link's host name. Raw URLs, query strings, tokens and cookies are
never matched, so they cannot leak into the view.
"""
from urllib.parse import urlsplit

FILTER_ALL = "All"
FILTER_ACTIVE = "Active"
FILTER_QUEUED = "Queued"
FILTER_PAUSED = "Paused"
FILTER_COMPLETED = "Completed"
FILTER_ERRORS = "Errors"

# Order shown in the status dropdown.
STATUS_FILTERS = (
    FILTER_ALL, FILTER_ACTIVE, FILTER_QUEUED, FILTER_PAUSED,
    FILTER_COMPLETED, FILTER_ERRORS,
)

# Explicit mapping of every status the app sets (see platinumspoon.py) to a
# filter bucket. The buckets deliberately mirror the LIVE STATUS counters:
# Active, Queued and Done(=Completed here) use the same status sets.
_ACTIVE_STATUSES = frozenset({
    "Downloading", "Starting...", "Solving CAPTCHA...",
    "Waiting for you to solve CAPTCHA", "Extracting...",
})
_QUEUED_STATUSES = frozenset({"Queued", "Pending"})
_PAUSED_STATUSES = frozenset({"Paused", "Pausing...", "Cancelled"})
_COMPLETED_STATUSES = frozenset({"Completed", "Extracted", "Extract Cancelled"})
_ERROR_STATUSES = frozenset({"CAPTCHA Timeout"})
_ERROR_PREFIXES = ("Error", "Extract Error")

# Batch folder rows ("Active", "Contains Errors", ...) are never bucketed:
# a folder is visible exactly when one of its tasks is visible.


def status_bucket(status):
    """Return the filter bucket a task status belongs to, or None.

    None means "unknown status": such a row stays visible only under All,
    so a future status can never silently vanish from the default view.
    """
    if status in _ACTIVE_STATUSES:
        return FILTER_ACTIVE
    if status in _QUEUED_STATUSES:
        return FILTER_QUEUED
    if status in _PAUSED_STATUSES:
        return FILTER_PAUSED
    if status in _COMPLETED_STATUSES:
        return FILTER_COMPLETED
    if status in _ERROR_STATUSES or (
        isinstance(status, str)
        and status.startswith(_ERROR_PREFIXES)
    ):
        return FILTER_ERRORS
    return None


def host_of(link):
    """Lower-cased host name of a link, or "".

    Only the host is kept: credentials, paths, query strings and fragments
    stay out of the search data. Never displayed, only matched.
    """
    try:
        host = urlsplit(link).hostname
    except (ValueError, AttributeError, TypeError):
        return ""
    return (host or "").lower()


def normalize_query(query):
    """Split a search into lower-cased terms; every term must match."""
    if not query:
        return ()
    return tuple(query.strip().lower().split())


class QueueFilterState:
    """The queue view's active search text plus status bucket.

    Matching changes visibility only. The caller never reorders, removes or
    mutates tasks because of this state.
    """

    def __init__(self, query="", bucket=FILTER_ALL):
        self._query = ""
        self._bucket = bucket if bucket in STATUS_FILTERS else FILTER_ALL
        self._terms = ()
        self.set_query(query)

    @property
    def query(self):
        return self._query

    @property
    def bucket(self):
        return self._bucket

    def set_query(self, query):
        self._query = query or ""
        self._terms = normalize_query(self._query)

    def set_bucket(self, bucket):
        if bucket in STATUS_FILTERS:
            self._bucket = bucket

    def clear(self):
        self.set_query("")
        self._bucket = FILTER_ALL

    def is_active(self):
        """True when the filter hides anything at all."""
        return bool(self._terms) or self._bucket != FILTER_ALL

    def matches(self, task):
        """Whether a task row should be visible under this filter.

        Works on anything DownloadTask-like: reads filename, folder_name,
        status and link.
        """
        if self._bucket != FILTER_ALL and status_bucket(
                getattr(task, "status", "")) != self._bucket:
            return False
        if not self._terms:
            return True
        filename = (getattr(task, "filename", "") or "").lower()
        folder = (getattr(task, "folder_name", "") or "").lower()
        host = host_of(getattr(task, "link", "") or "")
        return all(
            any(term in field for field in (filename, folder, host))
            for term in self._terms
        )


def bucket_counts(tasks):
    """Per-bucket task counts for the status dropdown.

    All always equals the full queue; tasks with an unknown status are
    counted only under All.
    """
    counts = {name: 0 for name in STATUS_FILTERS}
    counts[FILTER_ALL] = len(tasks)
    for task in tasks:
        bucket = status_bucket(getattr(task, "status", ""))
        if bucket is not None:
            counts[bucket] += 1
    return counts
