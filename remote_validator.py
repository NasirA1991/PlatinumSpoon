"""Qt-free HTTP remote representation validator and owned sidecar helpers.

Stdlib-only leaf module with zero internal imports, shared by segmented.py,
transfer.py, downloader.py, and platinumspoon.py to prevent circular imports.

Design decisions:
- Strong ETags only for If-Range (RFC 9110 §8.8.3 / §13.1.5). Empty quoted
  ETags ('""') are syntactically valid strong ETags and are accepted.
- Weak ETags (W/"...") are rejected by parse_strong_etag() and never sent in
  If-Range.
- Last-Modified is never sent in If-Range; when no strong ETag exists it may
  be stored solely as a negative change detector (verified remains False).
- Resource identity persists SHA-256 digests only (never raw URLs, query
  strings, cookies, or signed tokens). Query parameters are treated as
  identity-bearing by default; volatile parameters are excluded only for
  explicitly documented host rules.
- Legacy partial bytes are never silently promoted to verified=True.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import os
import re
import stat
import tempfile
import urllib.parse

META_SUFFIX = ".psmeta.json"
MAX_ETAG_LENGTH = 512
MAX_LAST_MODIFIED_LENGTH = 128
MAX_META_SIZE = 1024 * 1024

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# Documented volatile query parameters excluded from target_id ONLY when the
# post-redirect hostname matches an explicit rule below. All other hosts treat
# every query parameter as identity-bearing.
VOLATILE_QUERY_RULES = (
    (
        ("release-assets.githubusercontent.com", "objects.githubusercontent.com",
         ".blob.core.windows.net"),
        frozenset({
            "se", "sp", "sv", "sr", "sig", "skoid", "sktid", "skt", "ske",
            "sks", "skv", "st", "spr", "rscd", "rsct",
        }),
    ),
    (
        (".amazonaws.com", ".r2.cloudflarestorage.com", ".backblazeb2.com"),
        frozenset({
            "x-amz-algorithm", "x-amz-credential", "x-amz-date",
            "x-amz-expires", "x-amz-security-token", "x-amz-signature",
            "x-amz-signedheaders", "awsaccesskeyid", "signature", "expires",
        }),
    ),
)


class RemoteFileChanged(IOError):
    """The remote representation no longer matches the bound transfer state."""


class ValidatorState(str, Enum):
    UNBOUND = "unbound"
    STRONG_ETAG = "strong_etag"
    LEGACY_TAIL_ONLY = "legacy_tail_only"
    UNVALIDATED = "unvalidated"


def sync_parent_dir(path):
    """Flush directory entry updates on POSIX filesystems where supported."""
    if os.name == "nt":
        return
    parent = os.path.dirname(os.path.abspath(path)) or "."
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(parent, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def get_header(headers, name):
    """Case-insensitive header lookup across dict, HTTPMessage, and curl_cffi."""
    if headers is None:
        return None
    target = name.lower()
    getter = getattr(headers, "get", None)
    if callable(getter):
        val = getter(name)
        if val is not None:
            return val
        val = getter(target)
        if val is not None:
            return val
    items = getattr(headers, "items", None)
    if callable(items):
        for k, v in items():
            if isinstance(k, str) and k.lower() == target:
                return v
    return None


def parse_strong_etag(value):
    """Return canonical quoted strong ETag verbatim (including '""'), or None.

    Per RFC 9110 §8.8.3:
        entity-tag = [ weak ] opaque-tag
        opaque-tag = DQUOTE *etagc DQUOTE
        etagc      = %x21 / %x23-7E / obs-text
    """
    if not isinstance(value, str):
        return None
    # Strip HTTP OWS (SP / HTAB) only; CR/LF/other whitespace fail validation.
    s = value.strip(" \t")
    if len(s) < 2 or len(s) > MAX_ETAG_LENGTH:
        return None
    if s[:2] in ("W/", "w/"):
        return None
    if s[0] != '"' or s[-1] != '"':
        return None
    for ch in s[1:-1]:
        code = ord(ch)
        if not (code == 0x21 or 0x23 <= code <= 0x7E or 0x80 <= code <= 0xFF):
            return None
    return s


def parse_last_modified(value):
    """Return sanitized Last-Modified header string for change detection, or None."""
    if not isinstance(value, str):
        return None
    s = value.strip(" \t")
    if not s or len(s) > MAX_LAST_MODIFIED_LENGTH:
        return None
    for ch in s:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            return None
    return s


def extract_headers_validator(headers):
    """Return (strong_etag, last_modified) extracted from HTTP headers."""
    return (
        parse_strong_etag(get_header(headers, "ETag")),
        parse_last_modified(get_header(headers, "Last-Modified")),
    )


def response_final_url(response, fallback_url):
    """Best-effort post-redirect URL from urllib or curl_cffi responses."""
    geturl = getattr(response, "geturl", None)
    if callable(geturl):
        val = geturl()
        if isinstance(val, str) and val:
            return val
    url = getattr(response, "url", None)
    if isinstance(url, str) and url:
        return url
    return fallback_url


def _volatile_params_for_host(host):
    if not host:
        return frozenset()
    for patterns, params in VOLATILE_QUERY_RULES:
        for pat in patterns:
            if pat.startswith("."):
                if host.endswith(pat):
                    return params
            elif host == pat:
                return params
    return frozenset()


def _filter_volatile_query(raw_query, volatile):
    if not raw_query or not volatile:
        return raw_query
    kept = []
    for part in raw_query.split("&"):
        raw_key = part.split("=", 1)[0]
        decoded_key = urllib.parse.unquote_plus(raw_key).lower()
        if decoded_key not in volatile:
            kept.append(part)
    return "&".join(kept)


def _canonical_resource(url, *, strip_documented_volatile):
    if not isinstance(url, str) or not url.strip():
        return None
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    default_port = 80 if scheme == "http" else 443
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != default_port:
        netloc = f"{netloc}:{port}"
    path = parsed.path or "/"
    query = parsed.query
    if strip_documented_volatile:
        volatile = _volatile_params_for_host(host)
        if volatile:
            query = _filter_volatile_query(query, volatile)
    return f"{scheme}://{netloc}{path}" + (f"?{query}" if query else "")


def _hash_canonical(canonical):
    if canonical is None:
        return None
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def source_id(url):
    """SHA-256 digest of the canonical user-submitted URL (all query params kept)."""
    return _hash_canonical(_canonical_resource(url, strip_documented_volatile=False))


def target_id(url):
    """SHA-256 digest of the post-redirect target (origin, path, identity queries)."""
    return _hash_canonical(_canonical_resource(url, strip_documented_volatile=True))


def _valid_digest(value):
    return value is None or (isinstance(value, str) and bool(_DIGEST_RE.match(value)))


@dataclass(frozen=True)
class RemoteValidator:
    state: ValidatorState = ValidatorState.UNBOUND
    etag: str | None = None
    last_modified: str | None = None
    verified: bool = False
    source_id: str | None = None
    target_id: str | None = None

    def to_dict(self):
        return {
            "state": self.state.value,
            "etag": self.etag,
            "last_modified": self.last_modified,
            "verified": bool(self.verified),
            "source_id": self.source_id,
            "target_id": self.target_id,
        }

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("validator must be a dict")
        allowed = {"state", "etag", "last_modified", "verified", "source_id", "target_id"}
        if not set(data).issubset(allowed):
            raise ValueError("unexpected validator fields")
        raw_state = data.get("state")
        try:
            state = ValidatorState(raw_state)
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid validator state") from exc
        raw_etag = data.get("etag")
        if raw_etag is not None:
            etag = parse_strong_etag(raw_etag)
            if etag is None or etag != raw_etag:
                raise ValueError("invalid validator etag")
        else:
            etag = None
        raw_lm = data.get("last_modified")
        if raw_lm is not None:
            lm = parse_last_modified(raw_lm)
            if lm is None or lm != raw_lm:
                raise ValueError("invalid validator last_modified")
        else:
            lm = None
        verified = data.get("verified")
        if type(verified) is not bool:
            raise ValueError("validator verified must be bool")
        sid = data.get("source_id")
        tid = data.get("target_id")
        if not _valid_digest(sid) or not _valid_digest(tid):
            raise ValueError("invalid validator resource digest")
        if state is ValidatorState.STRONG_ETAG and (etag is None or not verified):
            raise ValueError("strong_etag requires etag and verified=True")
        if state is ValidatorState.LEGACY_TAIL_ONLY and (etag is None or verified):
            raise ValueError("legacy_tail_only requires etag and verified=False")
        if state in (ValidatorState.UNVALIDATED, ValidatorState.UNBOUND) and (
                etag is not None or verified):
            raise ValueError("unvalidated/unbound must have etag=None and verified=False")
        return cls(
            state=state,
            etag=etag,
            last_modified=lm,
            verified=verified,
            source_id=sid,
            target_id=tid,
        )


def if_range_value(validator):
    """Return strong ETag suitable for If-Range (including '""'), or None."""
    if validator is None or validator.etag is None:
        return None
    return validator.etag


def bind_or_verify(
    current,
    *,
    status,
    headers,
    final_url=None,
    source_url=None,
    sent_if_range=False,
    has_local_bytes=False,
    legacy_partial=False,
    allow_staged_full_body=False,
):
    """Bind a validator on first response or verify a subsequent response.

    Raises RemoteFileChanged on any validator, target, or source mismatch.
    Never promotes legacy or already-populated unvalidated bytes to verified=True.
    """
    resp_etag, resp_lm = extract_headers_validator(headers)
    resp_source = source_id(source_url) if source_url is not None else None
    resp_target = target_id(final_url) if final_url is not None else None

    if current is None or current.state is ValidatorState.UNBOUND:
        if legacy_partial or has_local_bytes:
            if resp_etag is not None:
                return RemoteValidator(
                    state=ValidatorState.LEGACY_TAIL_ONLY,
                    etag=resp_etag,
                    last_modified=resp_lm,
                    verified=False,
                    source_id=resp_source,
                    target_id=resp_target,
                )
            return RemoteValidator(
                state=ValidatorState.UNVALIDATED,
                etag=None,
                last_modified=resp_lm,
                verified=False,
                source_id=resp_source,
                target_id=resp_target,
            )
        if resp_etag is not None:
            return RemoteValidator(
                state=ValidatorState.STRONG_ETAG,
                etag=resp_etag,
                last_modified=resp_lm,
                verified=True,
                source_id=resp_source,
                target_id=resp_target,
            )
        return RemoteValidator(
            state=ValidatorState.UNVALIDATED,
            etag=None,
            last_modified=resp_lm,
            verified=False,
            source_id=resp_source,
            target_id=resp_target,
        )

    if current.source_id is not None and resp_source is not None and resp_source != current.source_id:
        raise RemoteFileChanged("Download source changed since the transfer started. Your partial file was kept.")
    if current.target_id is not None and resp_target is not None and resp_target != current.target_id:
        raise RemoteFileChanged("Remote file target changed since the transfer started. Your partial file was kept.")

    if current.etag is not None:
        if resp_etag != current.etag:
            raise RemoteFileChanged("Remote file changed since the download started. Your partial file was kept.")
        # Only sequential callers that stage and check the entire known-size
        # body may replace a partial. Probes and range workers must still fail.
        if (sent_if_range and status == 200 and (has_local_bytes or legacy_partial)
                and not (allow_staged_full_body and current.verified
                         and current.source_id and current.source_id == resp_source
                         and current.target_id and current.target_id == resp_target)):
            raise RemoteFileChanged("Remote server returned a full body instead of the requested range. Your partial file was kept.")
        return RemoteValidator(
            state=current.state,
            etag=current.etag,
            last_modified=current.last_modified if current.last_modified is not None else resp_lm,
            verified=current.verified,
            source_id=current.source_id if current.source_id is not None else resp_source,
            target_id=current.target_id if current.target_id is not None else resp_target,
        )

    # UNVALIDATED state: fail closed if an ETag unexpectedly appears or
    # Last-Modified changes.
    if resp_etag is not None:
        raise RemoteFileChanged("Remote file validator changed unexpectedly. Your partial file was kept.")
    if current.last_modified is not None and resp_lm is not None and resp_lm != current.last_modified:
        raise RemoteFileChanged("Remote file modification time changed since the download started. Your partial file was kept.")
    return RemoteValidator(
        state=ValidatorState.UNVALIDATED,
        etag=None,
        last_modified=current.last_modified if current.last_modified is not None else resp_lm,
        verified=False,
        source_id=current.source_id if current.source_id is not None else resp_source,
        target_id=current.target_id if current.target_id is not None else resp_target,
    )


# -- owned .psmeta.json desktop sidecar -------------------------------------

def meta_path(path):
    return path + META_SUFFIX


def _regular_stamp(path):
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def is_owned_meta(path, stamp, owner):
    """True only when path is a regular, non-symlink sidecar owned by owner."""
    if not stamp or not owner or not stamp[1] or stamp[2] > MAX_META_SIZE:
        return False
    try:
        with open(path, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != stamp[:2]:
                return False
            data = json.loads(stream.read(stamp[2]))
        return (
            isinstance(data, dict)
            and data.get("output_id") == owner
            and data.get("meta_id") == list(stamp[:2])
        )
    except (OSError, ValueError, RecursionError):
        return False


def _require_owned_or_absent(mp, output_id):
    if os.path.lexists(mp) and not is_owned_meta(mp, _regular_stamp(mp), list(output_id)):
        raise IOError("Refusing to overwrite unowned transfer metadata file.")


def save_transfer_meta(path, output_id, validator, total=0):
    """Synchronously and atomically persist an owned .psmeta.json sidecar."""
    if not output_id or len(output_id) != 2 or any(type(x) is not int for x in output_id):
        raise IOError("Missing output ownership id for transfer metadata.")
    if type(total) is not int or total < 0:
        raise IOError("Invalid transfer total for metadata.")
    mp = meta_path(path)
    _require_owned_or_absent(mp, output_id)
    parent = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            st = os.fstat(f.fileno())
            payload = {
                "output_id": list(output_id),
                "meta_id": [st.st_dev, st.st_ino],
                "total": total,
                "validator": validator.to_dict(),
            }
            json.dump(payload, f)
            f.flush()
            os.fsync(f.fileno())
        _require_owned_or_absent(mp, output_id)
        os.replace(tmp, mp)
        sync_parent_dir(mp)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_transfer_meta(path, output_id):
    """Load and validate an owned .psmeta.json sidecar -> (validator | None, total)."""
    mp = meta_path(path)
    if not os.path.lexists(mp):
        return None, 0
    stamp = _regular_stamp(mp)
    if not stamp or not output_id or not stamp[1] or stamp[2] > MAX_META_SIZE:
        raise IOError("Invalid transfer metadata file. Use Force Redownload to restart.")
    try:
        with open(mp, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (info.st_dev, info.st_ino) != stamp[:2]:
                raise ValueError("sidecar changed during read")
            data = json.loads(stream.read(stamp[2]))
        if (
            not isinstance(data, dict)
            or data.get("output_id") != list(output_id)
            or data.get("meta_id") != list(stamp[:2])
        ):
            raise ValueError("ownership mismatch")
        total = data.get("total", 0)
        if type(total) is not int or total < 0:
            raise ValueError("invalid total")
        validator = RemoteValidator.from_dict(data.get("validator"))
        return validator, total
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise IOError("Invalid transfer metadata file. Use Force Redownload to restart.") from exc


def remove_owned_meta(path, output_id):
    """Remove .psmeta.json only if it is a regular file owned by output_id."""
    mp = meta_path(path)
    if not os.path.lexists(mp):
        return False
    stamp = _regular_stamp(mp)
    if not is_owned_meta(mp, stamp, list(output_id) if output_id else None):
        return False
    os.remove(mp)
    sync_parent_dir(mp)
    return True
