"""
Camera RAW photos - the JPEG preview the camera stores inside them (every maker does: it is what the
camera's own screen shows), found without a RAW decoder.

    embedded_preview(path, pixels)  -> (JPEG bytes, orientation) or None

Every JPEG in the file's first megabytes is looked at - their headers say how big each is - and the
biggest one is taken. Sensor data packed as "lossless JPEG" is skipped: it is no picture to show. The
orientation (EXIF 1-8; 0 when not known) comes from the TIFF header most RAW formats are built on;
the previews themselves rarely carry one.
"""
from __future__ import annotations

import struct
from typing import List, Optional, Tuple

RAW_EXTS = frozenset("3fr ari arw bay cr2 cr3 crw dcr dcs dng erf fff iiq k25 kdc mdc mef mos mrw nef nrw orf pef "
                     "raf raw rw2 rwl sr2 srf srw x3f".split())
FIRST_READ = 4 * 1024 * 1024               # most previews are near the start...
MOST_READ = 24 * 1024 * 1024               # ...but not all: then this much
_SOI = b"\xff\xd8\xff"
_PICTURES = (0xC0, 0xC1, 0xC2)              # baseline, extended, progressive: what a JPEG reader shows
_NOT_PICTURES = {0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}    # lossless (sensor data), arithmetic


def embedded_preview(path: str, pixels: int = 0) -> Optional[Tuple[bytes, int]]:
    """The biggest JPEG in a RAW file and the photo's orientation; None if there is none. One at least
    ``pixels`` on its shorter side is enough to stop reading further into the file."""
    with open(path, "rb") as fh:
        data = fh.read(FIRST_READ)
        best = _biggest(data)
        if best is None or min(best[0], best[1]) < pixels:
            more = fh.read(MOST_READ - len(data))
            if more:
                data += more
                best = _biggest(data)
    if best is None:
        return None
    _w, _h, start, end = best
    return data[start:end], orientation(data)


def _biggest(data: bytes) -> Optional[Tuple[int, int, int, int]]:
    """(width, height, start, end) of the biggest whole JPEG picture in ``data``."""
    found: List[Tuple[int, int, int, int]] = []
    pos = data.find(_SOI)
    while pos >= 0 and len(found) < 64:
        jpeg = _jpeg_at(data, pos)
        if jpeg is not None:
            found.append(jpeg)
        pos = data.find(_SOI, pos + 3)
    return max(found, key=lambda j: j[0] * j[1], default=None)


def _jpeg_at(data: bytes, start: int) -> Optional[Tuple[int, int, int, int]]:
    """The JPEG starting at ``start``, if it is a picture and ends in ``data``."""
    i, size = start + 2, None
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                               # (fill bytes before a marker)
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker in (0xD8, 0xD9):                       # another start, or the end before any picture
            return None
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if length < 2:
            return None
        if marker in _NOT_PICTURES:
            return None
        if marker in _PICTURES and i + 9 <= len(data):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            size = (width, height)
        if marker == 0xDA:                               # the picture data: it runs to the end marker
            if size is None or not size[0] or not size[1]:
                return None
            end = data.find(b"\xff\xd9", i + 2 + length)     # (inside it, 0xFF is always followed by 0 or a restart)
            return (size[0], size[1], start, end + 2) if end >= 0 else None
        i += 2 + length
    return None


def orientation(data: bytes) -> int:
    """The Orientation tag (EXIF 1-8) of a TIFF-based file's first directory; 0 when there is none. (ORF and
    RW2 are TIFF with a magic number of their own.)"""
    if data[:2] not in (b"II", b"MM") or len(data) < 8:
        return 0
    order = "<" if data[:2] == b"II" else ">"
    offset = struct.unpack(order + "I", data[4:8])[0]
    if not 8 <= offset <= len(data) - 2:
        return 0
    count = struct.unpack(order + "H", data[offset:offset + 2])[0]
    for n in range(min(count, 512)):
        entry = offset + 2 + n * 12
        if entry + 12 > len(data):
            return 0
        tag, kind = struct.unpack(order + "HH", data[entry:entry + 4])
        if tag == 0x0112 and kind == 3:
            value = struct.unpack(order + "H", data[entry + 8:entry + 10])[0]
            return value if 1 <= value <= 8 else 0
    return 0
