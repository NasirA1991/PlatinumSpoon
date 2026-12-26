"""The direct fallback provider (design rev 2, decision 4).

Claims no domain: ``supports`` is never True for it, so the scanner and the
CLI treat unclaimed links as ordinary files (desktop) or unsupported (CLI).
``lookup`` returns it for any valid HTTP(S) URL no named provider claims.
"""
from .types import ResolutionKind, ResolvedLink, TransferMode


class DirectProvider:
    __slots__ = ()
    name = "direct"
    domains = ()
    resolution_kind = ResolutionKind.DIRECT
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        """The URL is the file: hand it straight to the direct downloader
        (range probing, resume, server filename), with no cookies and the
        downloader's own User-Agent, as today."""
        context.check_cancelled()
        return ResolvedLink(url=url, mode=self.transfer_mode)


DIRECT = DirectProvider()
