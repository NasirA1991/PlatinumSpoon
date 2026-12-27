"""Locate trust roots when a frozen build runs outside its build distribution."""
import os
import ssl
import sys
from pathlib import Path


_SYSTEM_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/ssl/cert.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
)


def _usable_verify_paths(paths):
    cafile = getattr(paths, "cafile", None)
    capath = getattr(paths, "capath", None)
    if cafile and os.path.isfile(cafile) and os.access(cafile, os.R_OK):
        return True
    if capath and os.path.isdir(capath) and os.access(
            capath, os.R_OK | os.X_OK):
        return True
    return False


def configure_packaged_tls():
    """Fill a missing frozen-build CA path without overriding explicit settings."""
    if not getattr(sys, "frozen", False) or sys.platform not in ("linux", "darwin"):
        return
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return
    try:
        defaults = ssl.get_default_verify_paths()
    except Exception:
        defaults = None
    if _usable_verify_paths(defaults):
        return
    candidates = [Path(path) for path in _SYSTEM_CA_FILES]
    if getattr(sys, "_MEIPASS", None):
        candidates.append(Path(sys._MEIPASS) / "certifi" / "cacert.pem")
    for path in candidates:
        if path.is_file() and os.access(path, os.R_OK):
            os.environ["SSL_CERT_FILE"] = str(path)
            return
