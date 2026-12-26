"""DataNodes (datanodes.to): a browser host with a session transfer.

Core stage: a thin wrapper — the page flow still lives in
``cf_turnstile.TurnstileSolver`` (per-host browser logic is migration work,
not core). See ``fuckingfast.py`` for the shared rationale.
"""
from .browser_adapter import resolve_with_browser
from .types import ResolutionKind, TransferMode


class DataNodesProvider:
    __slots__ = ()
    name = "datanodes"
    domains = ("datanodes.to",)
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.SESSION

    def resolve(self, url, context):
        return resolve_with_browser(url, context, self.transfer_mode)


DATANODES = DataNodesProvider()
