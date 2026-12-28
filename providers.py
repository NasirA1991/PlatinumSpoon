"""Compatibility facade over the provider core (design rev 2, §7).

The Qt-free host classification and FileKeeper form resolution moved into
the ``host_providers`` package; this module keeps the **full legacy API for
all of v1.8** so existing consumers (platinumspoon.py, downloader.py,
test_providers.py and any external importer) work unchanged until the
migration stage switches them:

    needs_resolution, needs_form_resolution, download_resolved_directly,
    filename_from_link, filename_from_content_disposition,
    parse_countdown, resolve_form_link, ResolveError,
    source_label, RESOLVER_HOSTS, FORM_HOSTS, DIRECT_AFTER_SOLVE_HOSTS.

The host tuples are no longer independent lists: they are derived from the
frozen default registry's provider metadata (resolution_kind /
transfer_mode), so there is exactly one host list in the codebase. The
derived values cover every registered host in registration order:

    RESOLVER_HOSTS           = FuckingFast, DataNodes, BZZHR, Gofile,
                               FileDitch and FilesYard domains
    FORM_HOSTS               = ("filekeeper.net",)
    DIRECT_AFTER_SOLVE_HOSTS = BZZHR, FileDitch and FilesYard domains

Kept Qt-free (stdlib only): importing this module pulls in neither Qt, the
browser solver, nor curl, and starts nothing.
"""
from urllib.parse import urlsplit

from host_providers import default_registry
from host_providers.gofile import GOFILE
from host_providers.registry import host_matches
from host_providers.filekeeper import (ResolveError, parse_countdown,
                                       resolve_form_link)
from host_providers.naming import (filename_from_content_disposition,
                                   filename_from_link)
from host_providers.types import ResolutionKind, TransferMode, UnsupportedLink

_REGISTRY = default_registry()

_SOURCE_LABELS = {
    "fuckingfast": "FuckingFast",
    "datanodes": "DataNodes",
    "filekeeper": "FileKeeper",
    "bzzhr": "BZZHR",
    "direct": "Direct",
    "gofile": "Gofile",
    "fileditch": "FileDitch",
    "filesyard": "FilesYard",
    "yandex": "Yandex Disk",
}


def _provider_or_none(link):
    """The provider that owns ``link``, or None for malformed input — the
    legacy helpers answered False for those and must keep doing so."""
    try:
        return _REGISTRY.lookup(link)
    except UnsupportedLink:
        return None


def _domains_of(*, resolution_kind, transfer_mode=None):
    """Domains of registered providers matching the given metadata, in
    registration order (decision B1: facade views derive from metadata)."""
    domains = []
    for provider in _REGISTRY.providers:
        if provider.resolution_kind is not resolution_kind:
            continue
        if transfer_mode is not None and provider.transfer_mode is not transfer_mode:
            continue
        domains.extend(provider.domains)
    return tuple(domains)


# Hosts handled by the Turnstile/CAPTCHA solver (cf_turnstile). Derived from
# the registry's BROWSER providers; equals the historical tuple.
RESOLVER_HOSTS = _domains_of(resolution_kind=ResolutionKind.BROWSER)

# Solver hosts whose resolved link works without the browser's cookies, so the
# file goes through the direct downloader (resume, multiple connections).
DIRECT_AFTER_SOLVE_HOSTS = _domains_of(resolution_kind=ResolutionKind.BROWSER,
                                        transfer_mode=TransferMode.DIRECT)

# Hosts whose download page is a countdown followed by a form post
# (op=download2) that redirects to the file. No browser needed.
FORM_HOSTS = _domains_of(resolution_kind=ResolutionKind.FORM)


def needs_resolution(link):
    """True if the link's host must go through the Turnstile/CAPTCHA solver."""
    provider = _provider_or_none(link)
    return provider is not None and provider.resolution_kind is ResolutionKind.BROWSER


def download_resolved_directly(link):
    """True if the solver's resolved link can be fetched by the direct downloader."""
    provider = _provider_or_none(link)
    return (provider is not None
            and provider.resolution_kind is ResolutionKind.BROWSER
            and provider.transfer_mode is TransferMode.DIRECT)


def needs_form_resolution(link):
    """True if the link's host needs resolve_form_link before downloading."""
    provider = _provider_or_none(link)
    return provider is not None and provider.resolution_kind is ResolutionKind.FORM


def source_label(link):
    """Human-readable source label for a link, derived from the registry."""
    provider = _provider_or_none(link)
    if provider is None:
        return "Unknown"
    return _SOURCE_LABELS.get(provider.name, provider.name.replace("_", " ").title())


def direct_error_hint(link, status):
    """Explain a rejected storage link without guessing credentials or retrying it."""
    if status in (401, 403):
        parsed = urlsplit(link)
        if (host_matches(parsed.hostname, GOFILE.domains[0])
                and GOFILE.is_direct_download(parsed)):
            return ("Gofile denied access to this storage link. Paste the original "
                    "gofile.io/d/ share link so the browser can open a fresh session.")
    return None
