"""Headless checks for the pure-Python queue filter rules.

Run: python test_queue_filters.py

Covers the explicit status-to-bucket mapping (including CAPTCHA waiting,
CAPTCHA timeout and extraction errors), live-search matching, host-only link
matching and the filter state the queue tree drives. Everything runs on
synthetic tasks; no Qt, no user state.
"""
import queue_filters as Q


class Task:
    """Minimal DownloadTask stand-in: only the fields the filter reads."""

    def __init__(self, filename, folder, status, link=""):
        self.filename = filename
        self.folder_name = folder
        self.status = status
        self.link = link


# Every status platinumspoon.py can set, with the bucket it must land in.
EXPECTED_BUCKETS = {
    "Queued": Q.FILTER_QUEUED,
    "Pending": Q.FILTER_QUEUED,
    "Starting...": Q.FILTER_ACTIVE,
    "Solving CAPTCHA...": Q.FILTER_ACTIVE,
    "Waiting for you to solve CAPTCHA": Q.FILTER_ACTIVE,
    "Downloading": Q.FILTER_ACTIVE,
    "Extracting...": Q.FILTER_ACTIVE,
    "Pausing...": Q.FILTER_PAUSED,
    "Paused": Q.FILTER_PAUSED,
    "Cancelled": Q.FILTER_PAUSED,
    "Completed": Q.FILTER_COMPLETED,
    "Extracted": Q.FILTER_COMPLETED,
    "Extract Cancelled": Q.FILTER_COMPLETED,
    "Error": Q.FILTER_ERRORS,
    "Error: 404 Not Found": Q.FILTER_ERRORS,
    "Extract Error (No extractor found)": Q.FILTER_ERRORS,
    "Extract Error (No File)": Q.FILTER_ERRORS,
    "Extract Error (Corrupt?)": Q.FILTER_ERRORS,
    "CAPTCHA Timeout": Q.FILTER_ERRORS,
}


def test_every_real_status_maps_explicitly():
    for status, bucket in EXPECTED_BUCKETS.items():
        got = Q.status_bucket(status)
        assert got == bucket, (status, got, bucket)


def test_captcha_waiting_is_active_timeout_is_error():
    assert Q.status_bucket("Waiting for you to solve CAPTCHA") == Q.FILTER_ACTIVE
    assert Q.status_bucket("Solving CAPTCHA...") == Q.FILTER_ACTIVE
    assert Q.status_bucket("CAPTCHA Timeout") == Q.FILTER_ERRORS


def test_extraction_statuses_split_across_buckets():
    assert Q.status_bucket("Extracting...") == Q.FILTER_ACTIVE
    assert Q.status_bucket("Extracted") == Q.FILTER_COMPLETED
    assert Q.status_bucket("Extract Cancelled") == Q.FILTER_COMPLETED
    assert Q.status_bucket("Extract Error (Corrupt?)") == Q.FILTER_ERRORS


def test_unknown_status_visible_only_under_all():
    assert Q.status_bucket("Some Future Status") is None
    state = Q.QueueFilterState()
    task = Task("mystery.bin", "batch", "Some Future Status")
    assert state.matches(task)                      # All shows it
    for bucket in Q.STATUS_FILTERS[1:]:
        state.set_bucket(bucket)
        assert not state.matches(task), bucket
    state.clear()
    assert state.matches(task)


def test_search_matches_filename_and_folder_case_insensitively():
    state = Q.QueueFilterState(query="HOLIDAY")
    assert state.matches(Task("photo.zip", "Holiday Photos", "Queued"))
    assert state.matches(Task("Holiday.zip", "other folder", "Queued"))
    assert not state.matches(Task("work.zip", "office", "Queued"))
    state.set_query("photos")
    assert state.matches(Task("PHOTO.ZIP", "Holiday Photos", "Queued"))


def test_multi_term_search_requires_every_term():
    state = Q.QueueFilterState(query="vacation part2")
    assert state.matches(Task("Vacation.Part2.RAR", "vacation", "Queued"))
    assert not state.matches(Task("Vacation.Part1.RAR", "vacation", "Queued"))
    state.set_query("   vacation   part2  ")
    assert state.matches(Task("Vacation.Part2.RAR", "vacation", "Queued"))


def test_search_matches_host_but_never_tokens_or_paths():
    task = Task("report.pdf", "docs", "Queued",
                "https://Files.Example.com/get?token=S3CRET#frag")
    state = Q.QueueFilterState(query="files.example.com")
    assert state.matches(task)
    state.set_query("example")
    assert state.matches(task)
    # The query string, token and path are not search data.
    for hidden in ("S3CRET", "token", "/get"):
        state.set_query(hidden)
        assert not state.matches(task), hidden


def test_host_of_handles_junk_links():
    assert Q.host_of("https://User:Pass@Host.EXAMPLE.com:8443/p?x=1") == "host.example.com"
    assert Q.host_of("") == ""
    assert Q.host_of("not a url") == ""
    assert Q.host_of(None) == ""


def test_search_and_status_filter_combine_with_and():
    task_ok = Task("photo.zip", "holiday", "Error")
    task_wrong_status = Task("photo2.zip", "holiday", "Completed")
    state = Q.QueueFilterState(query="photo", bucket=Q.FILTER_ERRORS)
    assert state.matches(task_ok)
    assert not state.matches(task_wrong_status)


def test_filter_state_active_and_clear():
    state = Q.QueueFilterState()
    assert not state.is_active()
    state.set_bucket(Q.FILTER_ERRORS)
    assert state.is_active()
    state.set_bucket(Q.FILTER_ALL)
    assert not state.is_active()
    state.set_query("  ")
    assert not state.is_active() and not state.query.strip()
    state.set_query("x")
    assert state.is_active()
    state.clear()
    assert not state.is_active()
    assert state.bucket == Q.FILTER_ALL
    # An unknown bucket falls back to All instead of hiding everything.
    state.set_bucket("Nonsense")
    assert state.bucket == Q.FILTER_ALL


def test_bucket_counts_mirror_live_status_card():
    tasks = [
        Task("a.zip", "f", "Downloading"),
        Task("b.zip", "f", "Starting..."),
        Task("c.zip", "f", "Queued"),
        Task("d.zip", "f", "Pending"),
        Task("e.zip", "f", "Paused"),
        Task("f.zip", "f", "Cancelled"),
        Task("g.zip", "f", "Completed"),
        Task("h.zip", "f", "Extracted"),
        Task("i.zip", "f", "Extract Cancelled"),
        Task("j.zip", "f", "Error"),
        Task("k.zip", "f", "CAPTCHA Timeout"),
        Task("l.zip", "f", "Unknown Future Status"),
    ]
    counts = Q.bucket_counts(tasks)
    assert counts[Q.FILTER_ALL] == 12
    assert counts[Q.FILTER_ACTIVE] == 2     # matches the Live Status card
    assert counts[Q.FILTER_QUEUED] == 2
    assert counts[Q.FILTER_PAUSED] == 2
    assert counts[Q.FILTER_COMPLETED] == 3  # Extract Cancelled counts as Done
    assert counts[Q.FILTER_ERRORS] == 2
    assert sum(counts[b] for b in Q.STATUS_FILTERS[1:]) == 11  # unknown only under All
    assert Q.bucket_counts([]) == {b: 0 for b in Q.STATUS_FILTERS}


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
