"""Bounded structural probes for individual downloaded archive volumes.

Only identify damage from positive evidence. Unrecognized signatures,
encrypted content, split streams and unusual layouts still go to 7-Zip.
"""
import os
import re
import struct
import zlib


def _rar_problem(stream, header):
    if header.startswith(b"Rar!\x1a\x07\x00"):
        # RAR 4 headers store the low 16 bits of CRC32, excluding HEAD_CRC.
        if len(header) < 14:
            return "Truncated RAR header"
        crc, kind, _, size = struct.unpack_from("<HBHH", header, 7)
        if kind != 0x73 or size < 13:
            return "Invalid RAR main header"
        stream.seek(9)
        block = stream.read(size - 2)
        if len(block) != size - 2 or zlib.crc32(block) & 0xffff != crc:
            return "Damaged RAR main header"
    elif header.startswith(b"Rar!\x1a\x07\x01\x00"):
        # RAR 5 includes the variable-length size field in its header CRC.
        # https://www.rarlab.com/technote.htm
        size = 0
        for index, byte in enumerate(header[12:15]):
            size |= (byte & 127) << (7 * index)
            if byte < 128:
                break
        else:
            return "Invalid or truncated RAR5 header length"
        length = size + index + 1
        stream.seek(12)
        block = stream.read(length)
        if not size or len(block) != length or zlib.crc32(block) != int.from_bytes(header[8:12], "little"):
            return "Damaged RAR5 header"
    return None


def _zip_problem(stream, size):
    # Search only the maximum ZIP comment plus the end record. ZIP64 and
    # spanned archives require the full verifier.
    length = min(size, 65535 + 22)
    stream.seek(-length, os.SEEK_END)
    tail = stream.read(length)
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(tail):
        return "Truncated ZIP or missing end of central directory"
    disk, start, _, count, span, offset, comment = struct.unpack_from("<4H2IH", tail, pos + 4)
    if disk or start or count == 65535 or 0xffffffff in (span, offset):
        return None
    if pos + 22 + comment != len(tail):
        return None  # archive comment may itself contain an end marker
    if offset + span > size - length + pos:
        return "ZIP central directory extends past the archive"
    if count and span < count * 46:
        return "Invalid ZIP central directory length"
    if count and offset + span == size - length + pos:
        stream.seek(offset)
        if stream.read(4) != b"PK\x01\x02":
            return "Damaged ZIP central directory header"
    return None


def inspect_volume(path, *, standalone, first):
    """Return a short reason or None. Never expose file contents."""
    with open(path, "rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size == 0:
            return "Empty archive volume"
        header = stream.read(4096)
        text = header.removeprefix(b"\xef\xbb\xbf").lstrip()
        if re.match(rb"(?i)(?:<!doctype\s+html\b|<html(?:\s|>)|<head(?:\s|>))", text):
            # A raw split can begin inside a stored HTML file.
            if first or standalone or (b"\x00" not in text and
                                       re.search(rb"(?i)<(?:/html|title|body)(?:\s|>)", text)):
                return "HTML page received instead of archive data"
        if path.lower().endswith(".rar"):
            return _rar_problem(stream, header)
        if first and header.startswith(b"7z\xbc\xaf\x27\x1c"):
            if len(header) < 32:
                return "Truncated 7-Zip header" if standalone else None
            if zlib.crc32(header[12:32]) != int.from_bytes(header[8:12], "little"):
                return "Damaged 7-Zip start header"
            offset, length = struct.unpack_from("<QQ", header, 12)
            if standalone and 32 + offset + length > size:
                return "Truncated 7-Zip archive"
        if standalone and path.lower().endswith(".zip") and header.startswith(b"PK\x03\x04"):
            return _zip_problem(stream, size)
    return None
