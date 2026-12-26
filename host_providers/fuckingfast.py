"""FuckingFast (fuckingfast.co): a browser host with a session transfer.

Core stage: a thin wrapper — the page flow still lives in
``cf_turnstile.TurnstileSolver`` (per-host browser logic is migration work,
not core). This module only declares identity/kinds and routes resolution
through the single browser adapter, so the solver's behavior is preserved
1:1 while the registry becomes the routing source of truth.
"""
from .browser_adapter import resolve_with_browser
from .types import ResolutionKind, TransferMode


class FuckingFastProvider:
    __slots__ = ()
    name = "fuckingfast"
    domains = ("fuckingfast.co",)
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.SESSION

    def resolve(self, url, context):
        return resolve_with_browser(url, context, self.transfer_mode)


FUCKINGFAST = FuckingFastProvider()
