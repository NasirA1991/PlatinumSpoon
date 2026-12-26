"""BZZHR (bzzhr.to): a browser host whose resolved link needs no cookies.

The solver still handles the Cloudflare page, but the file itself goes to
the direct downloader (resume, multiple connections, server file name) —
so the adapter drops the browser's cookies and User-Agent for this
provider, exactly as ``download_resolved_directly`` implies today.
"""
from .browser_adapter import resolve_with_browser
from .types import ResolutionKind, TransferMode


class BzzhrProvider:
    __slots__ = ()
    name = "bzzhr"
    domains = ("bzzhr.to",)
    resolution_kind = ResolutionKind.BROWSER
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        return resolve_with_browser(url, context, self.transfer_mode)


BZZHR = BzzhrProvider()
