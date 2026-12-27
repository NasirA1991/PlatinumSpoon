"""Yandex Disk (disk.yandex.ru and aliases): public API resolution.

Yandex's public API returns a download URL for a shared file, and a
server-generated ZIP for a shared folder.  No browser or account is needed;
the API request and the download both use the direct transfer path.
"""
import json
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .types import (FileUnavailable, ResolutionKind, ResolvedLink,
                    TransferMode, TransientProviderError)

_API_BASE = "https://cloud-api.yandex.net/v1/disk/public/resources/download"
_TIMEOUT = 30
_MAX_RESPONSE = 256 * 1024
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)


def _download_href(public_key):
    query = urllib.parse.urlencode({"public_key": public_key})
    request = urllib.request.Request(
        f"{_API_BASE}?{query}",
        headers={"Accept": "application/json", "User-Agent": _BROWSER_UA})
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise TransientProviderError(
            "Yandex Disk returned an unexpectedly large response.")
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, UnicodeError):
        raise TransientProviderError(
            "Yandex Disk returned an unexpected response.") from None
    if not isinstance(payload, dict):
        raise TransientProviderError(
            "Yandex Disk returned an unexpected response.")
    if payload.get("error"):
        raise FileUnavailable(
            "The Yandex Disk link could not be opened. It may be invalid, "
            "private or password-protected.")
    href = payload.get("href")
    if not isinstance(href, str) or not href:
        raise FileUnavailable(
            "Yandex Disk did not return a download link for this public link.")
    return href


class YandexProvider:
    __slots__ = ()
    name = "yandex"
    domains = ("disk.yandex.ru", "disk.yandex.com", "yadi.sk")
    resolution_kind = ResolutionKind.DIRECT
    transfer_mode = TransferMode.DIRECT

    def resolve(self, url, context):
        context.check_cancelled()
        try:
            direct = _download_href(url)
        except (FileUnavailable, TransientProviderError):
            context.check_cancelled()
            raise
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            context.check_cancelled()
            if status == 404:
                raise FileUnavailable(
                    "The Yandex Disk link was not found. It may be invalid or "
                    "the file has been removed.") from None
            if status in (401, 403):
                raise FileUnavailable(
                    "This Yandex Disk link is private or password-protected.") from None
            if status == 429:
                raise TransientProviderError(
                    "Yandex Disk is rate-limiting requests. Try again later.") from None
            raise TransientProviderError(
                f"Yandex Disk returned HTTP {status} while resolving the link.") from None
        except Exception as exc:
            context.check_cancelled()
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise TransientProviderError(
                    "Yandex Disk certificate verification failed. Check the "
                    "system clock and trusted certificates.") from None
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise TransientProviderError(
                    "The connection to Yandex Disk timed out.") from None
            if isinstance(exc, urllib.error.URLError):
                raise TransientProviderError(
                    "Could not connect to Yandex Disk. Check your network "
                    "connection.") from None
            raise TransientProviderError(
                "Yandex Disk could not resolve the download link.") from None
        context.check_cancelled()
        return ResolvedLink(url=direct, mode=self.transfer_mode)


YANDEX = YandexProvider()
