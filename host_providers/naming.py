"""Download-naming helpers shared by the desktop app and the CLI.

Moved verbatim from ``providers.py`` (design rev 2 §3); the facade re-exports
them so ``from providers import filename_from_link`` keeps working. Kept
Qt-free (stdlib only).
"""
import re
import urllib.parse

# Characters Windows refuses in file names, plus ASCII control characters.
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _portable_name(name):
    # Windows device names remain reserved even with an extension.
    if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]",
                    name.partition(".")[0].rstrip(), re.I):
        name = "_" + name
    # Leave room for collision numbers and .segments.json. Preserve the
    # multipart suffix so adjacent archive volumes stay distinguishable.
    data = name.encode("utf-8")
    if len(data) > 224:
        suffix = re.search(r"(?:\.part\d+)?\.[a-z0-9]{1,12}(?:\.\d{3,6})?$", name, re.I)
        tail = suffix.group() if suffix and len(suffix.group()) <= 40 else ""
        name = data[:224 - len(tail.encode("utf-8"))].decode("utf-8", "ignore").rstrip(" .") + tail
    return name


def filename_from_content_disposition(value):
    """File name from a Content-Disposition header (RFC 6266/5987), or None."""
    if not value:
        return None
    m = re.search(r"filename\*\s*=\s*([\w-]+)'[^']*'([^;]+)", value, re.IGNORECASE)
    if m:
        try:
            raw = urllib.parse.unquote(m.group(2).strip().strip('"'), encoding=m.group(1))
        except LookupError:
            raw = urllib.parse.unquote(m.group(2).strip().strip('"'))
    else:
        m = re.search(r'filename\s*=\s*"([^"]*)"|filename\s*=\s*([^;]+)', value, re.IGNORECASE)
        if not m:
            return None
        raw = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    name = _INVALID_FILENAME_CHARS.sub("_", raw.replace("\\", "/").split("/")[-1]).strip(" .")
    return _portable_name(name) or None


def filename_from_link(link):
    """Local file name for a download link.

    FuckingFast-style links carry the name in the fragment (``.../id#name.rar``);
    otherwise it is the last path segment, ignoring any query string so signed
    or ``?id=`` style URLs don't produce names Windows can't create.
    """
    link = link.strip()
    try:
        parsed = urllib.parse.urlparse(link)
        host = (parsed.hostname or "").rstrip(".")
        if parsed.fragment and (host == "fuckingfast.co" or host.endswith(".fuckingfast.co")):
            raw = parsed.fragment
        else:
            raw = parsed.path.rstrip("/").split("/")[-1] or host
    except ValueError:
        raw = link.rstrip("/").split("/")[-1]
    name = _INVALID_FILENAME_CHARS.sub("_", urllib.parse.unquote(raw)).strip(" .")
    return _portable_name(name) or "download"
