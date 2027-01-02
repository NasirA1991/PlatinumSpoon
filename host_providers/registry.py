"""The provider registry (design rev 2, decision 4).

Qt-free, standard library only. One registry maps a parsed hostname to a
provider:

- explicit imports only — the default registry is built from
  ``DEFAULT_PROVIDERS`` in ``host_providers/__init__.py``; there is no
  directory scan, no entry point, no executable configuration, so frozen
  builds (PyInstaller) follow the imports statically;
- validated HTTP(S) input — malformed URLs, non-HTTP(S) schemes, missing
  hosts and invalid ports raise ``UnsupportedLink`` from ``lookup`` (and
  return False from ``supports``) *before* any scanner extension heuristic
  is consulted;
- longest dot-boundary match — the most specific registered domain wins;
  exact-duplicate registrations are rejected at registration time;
- read-only default — the shared registry is frozen; ``register`` on it
  raises, so no consumer can mutate routing at runtime.

Matching semantics are identical to the legacy ``providers._host_matches``
so the existing ``test_providers.py`` matrix keeps passing through the
facade.
"""
import re

from .types import ResolutionKind, TransferMode, UnsupportedLink, _parse_validated

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def normalize_host(host):
    """Normalize a hostname for registry and navigation matching."""
    host = str(host or "").lower().removesuffix(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def _host_suffixes_normalized(host):
    """Yield the normalized host and each dot-boundary suffix."""
    parts = host.split(".")
    for start in range(len(parts)):
        yield ".".join(parts[start:])


def host_matches(host, domain):
    """True when *host* equals *domain* or is a dot-boundary subdomain."""
    host = normalize_host(host)
    expected = str(domain or "").lower().removesuffix(".")
    if not host or not expected:
        return False
    return expected in _host_suffixes_normalized(host)


def _host_key(parsed):
    """The matching key for a parsed URL: lower-cased hostname (port and
    userinfo already dropped by urllib) with a leading 'www.' stripped —
    exactly the legacy ``_host_matches`` normalization."""
    return normalize_host(parsed.hostname)


class ProviderRegistry:
    """Maps validated HTTP(S) URLs to providers by longest dot-boundary
    domain match, with a direct fallback for unclaimed links."""

    def __init__(self, direct=None):
        # Import here to keep registry free of module cycles at import time.
        from .direct import DirectProvider
        self._direct = direct if direct is not None else DirectProvider()
        self._providers = []
        self._domain_map = {}
        self._frozen = False

    # -- construction -------------------------------------------------------
    def register(self, provider):
        """Register one provider explicitly. Raises ValueError for an
        invalid provider or a duplicate domain, and TypeError once the
        registry is frozen (the default registry is read-only)."""
        if self._frozen:
            raise TypeError("This registry is read-only.")
        name = getattr(provider, "name", None)
        if not isinstance(name, str) or not name:
            raise ValueError("A provider needs a non-empty name string.")
        domains = getattr(provider, "domains", None)
        if not isinstance(domains, (tuple, list)) or not domains:
            raise ValueError(
                f"Provider {name} needs a non-empty domains tuple.")
        for attr, enum in (("resolution_kind", ResolutionKind), ("transfer_mode", TransferMode)):
            if not isinstance(getattr(provider, attr, None), enum):
                raise ValueError(f"Provider {name} requires a valid {attr}.")
        if not callable(getattr(provider, "resolve", None)):
            raise ValueError(f"Provider {name} has no callable resolve().")
        claimed = {}
        for domain in domains:
            if not isinstance(domain, str):
                raise ValueError(f"Provider {name} has a non-string domain.")
            key = domain.strip().lower().removesuffix(".")
            if not all(_LABEL.fullmatch(label) for label in key.split(".")):
                raise ValueError(
                    f"Provider {name} declares an invalid domain: {domain!r}.")
            if key.startswith("www."):
                raise ValueError(
                    f"Provider {name} must declare {key[4:]!r} without 'www.' "
                    "(matching strips 'www.' from the host).")
            if key in self._domain_map or key in claimed:
                raise ValueError(
                    f"Duplicate provider domain: {key} "
                    f"(already claimed by "
                    f"{getattr(self._domain_map.get(key), 'name', 'another provider')}).")
            claimed[key] = provider
        self._domain_map.update(claimed)
        self._providers.append(provider)

    def freeze(self):
        """Seal the registry: further register() calls raise TypeError.
        The default registry is frozen right after construction."""
        self._frozen = True

    # -- queries ------------------------------------------------------------
    @property
    def providers(self):
        """The registered named providers, in registration order."""
        return tuple(self._providers)

    @property
    def direct(self):
        """The direct fallback provider for valid, unclaimed HTTP(S) links."""
        return self._direct

    def lookup(self, url):
        """The provider that owns ``url``.

        Returns the claiming named provider, or the direct fallback for a
        valid HTTP(S) URL no provider claims. Raises UnsupportedLink for
        malformed input, non-HTTP(S) schemes, missing hosts and invalid
        ports — callers never get a host provider for a misleading URL.
        """
        parsed = _parse_validated(url)
        host = _host_key(parsed)
        # Longest dot-boundary match: try the full host first, then drop the
        # leftmost label. "cdn.datanodes.to" beats "datanodes.to" when both
        # are registered; a bare "to" never matches a registrable domain.
        for candidate in _host_suffixes_normalized(host):
            provider = self._domain_map.get(candidate)
            if provider is not None:
                # A share host may also serve ordinary file URLs. Keep this
                # distinction in the provider, before desktop/CLI dispatch.
                is_direct = getattr(provider, "is_direct_download", None)
                if is_direct is not None and is_direct(parsed):
                    return self._direct
                return provider
        return self._direct

    def supports(self, url):
        """True iff a *named* provider claims the URL — never True for the
        direct fallback, so the scanner can use this without turning every
        valid page link into a candidate. False for malformed input."""
        try:
            return self.lookup(url) is not self._direct
        except UnsupportedLink:
            return False
