"""The Qt-free provider core (design rev 2 in docs/v1.8/DESIGN.md).

Public surface (the contract DeepSeek's migration stage and Flash's behavior
tests build against):

- ``DEFAULT_PROVIDERS`` — the one host list in the codebase, built from
  explicit static imports (no discovery, no directory scans);
- ``default_registry()`` — the frozen, read-only shared registry;
- ``ProviderRegistry`` — for tests and future explicit registrations;
- ``types`` — ResolutionKind, TransferMode, ResolvedLink, WorkerContext,
  the error classes, ensure_declared_mode, BrowserService/Provider
  protocols;
- re-exports of the implementation helpers (registry.lookup etc.) so the
  facade and consumers need one import.

Standard library only: importing this package pulls in no Qt, no nodriver
and no curl_cffi, and starts no thread or browser. The solver reaches
providers through the injected context, never the other way around.
"""
from . import types
from .bzzhr import BZZHR, BzzhrProvider
from .datanodes import DATANODES, DataNodesProvider
from .direct import DIRECT, DirectProvider
from .filekeeper import (FILEKEEPER, FileKeeperProvider, ResolveError,
                         parse_countdown, resolve_form_link)
from .fileditch import FILEDITCH, FileDitchProvider
from .filesyard import FILESYARD, FilesYardProvider
from .fuckingfast import FUCKINGFAST, FuckingFastProvider
from .gofile import GOFILE, GofileProvider
from .naming import filename_from_content_disposition, filename_from_link
from .registry import ProviderRegistry
from .types import (BrowserUnavailable, BrowserService, FileUnavailable,
                    OperationCancelled, Provider, ProviderError,
                    ProviderTimeout, ResolutionKind, ResolvedLink,
                    TransferMode, TransientProviderError, UnsupportedLink,
                    WorkerContext, ensure_declared_mode)
from .yandex import YANDEX, YandexProvider

__all__ = [
    "DEFAULT_PROVIDERS",
    "ProviderRegistry",
    "default_registry",
    "types",
    # providers
    "DirectProvider", "DIRECT",
    "FileKeeperProvider", "FILEKEEPER",
    "FuckingFastProvider", "FUCKINGFAST",
    "DataNodesProvider", "DATANODES",
    "BzzhrProvider", "BZZHR",
    "GofileProvider", "GOFILE",
    "FileDitchProvider", "FILEDITCH",
    "FilesYardProvider", "FILESYARD",
    "YandexProvider", "YANDEX",
    # contract types
    "ResolutionKind", "TransferMode", "ResolvedLink", "WorkerContext",
    "Provider", "BrowserService", "ensure_declared_mode",
    "ProviderError", "UnsupportedLink", "OperationCancelled",
    "ProviderTimeout", "FileUnavailable", "TransientProviderError",
    "BrowserUnavailable",
    # legacy helpers that moved under the package (facade re-exports)
    "ResolveError", "parse_countdown", "resolve_form_link",
    "filename_from_link", "filename_from_content_disposition",
]

# The explicit registration list (decision 4): the single source of truth
# every facade view derives from. Order matters only for the derived legacy
# tuples, in registration order:
#   RESOLVER_HOSTS            = the browser hosts plus Gofile, FileDitch,
#                               FilesYard
#   FORM_HOSTS                = ("filekeeper.net",)
#   DIRECT_AFTER_SOLVE_HOSTS  = BZZHR, FileDitch and FilesYard
DEFAULT_PROVIDERS = (
    FUCKINGFAST, DATANODES, BZZHR, FILEKEEPER,
    GOFILE, FILEDITCH, FILESYARD, YANDEX,
)

_DEFAULT_REGISTRY = None


def default_registry():
    """The shared, frozen (read-only) registry (decision 4).

    A singleton built once from DEFAULT_PROVIDERS: registering on it raises
    TypeError, so routing can never mutate at runtime. Tests build their own
    ``ProviderRegistry()`` instances instead.
    """
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        registry = ProviderRegistry(direct=DIRECT)
        for provider in DEFAULT_PROVIDERS:
            registry.register(provider)
        registry.freeze()
        _DEFAULT_REGISTRY = registry
    return _DEFAULT_REGISTRY
