"""
Album art - the picture inside a music file, read with Python alone (no FFmpeg needed):

    MP3, WAV, AIFF    ID3v2 tags (2.2, 2.3, 2.4): an APIC / PIC frame
    FLAC              a PICTURE metadata block
    M4A, M4B, MP4     the "covr" item of the iTunes metadata
    Ogg, Opus         METADATA_BLOCK_PICTURE in the Vorbis comments

    embedded_cover(path)      the front cover (or else the first picture), bytes; None if it has none
    folder_cover(path)        the folder's own cover: cover.jpg, folder.jpg, front.png... (a path), or None

``embedded_cover`` raises ``NotRead`` for a format it doesn't read (WMA, APE...): FFmpeg may.
Files come from anywhere, so every size read from them is capped.
"""
from __future__ import annotations

import base64
import os
import struct
import threading
from typing import BinaryIO, Dict, List, Optional, Tuple

MAX_TAG = 32 * 1024 * 1024                # the most read of a tag or a picture
FRONT_COVER = 3                           # the picture type ID3 and FLAC give the front cover
COVER_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartlarge")
COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")


class NotRead(Exception):
    """A format these readers don't know."""


def embedded_cover(path: str) -> Optional[bytes]:
    with open(path, "rb") as fh:
        magic = fh.read(12)
        fh.seek(0)
        if magic[:3] == b"ID3":
            return _id3(fh)
        if magic[:4] == b"fLaC":
            return _flac(fh)
        if magic[4:8] == b"ftyp":
            return _mp4(fh)
        if magic[:4] == b"OggS":
            return _ogg(fh)
        if magic[:4] == b"RIFF" and magic[8:12] == b"WAVE" or magic[:4] == b"FORM" and magic[8:12] in (b"AIFF", b"AIFC"):
            return _id3_chunk(fh, big_endian=magic[:4] == b"FORM")
        if magic[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
            return None                       # an MP3 with no ID3v2 tag at its start: no picture
    raise NotRead(path)


# -- ID3v2 -----------------------------------------------------------------------------------
def _syncsafe(b: bytes) -> int:
    return (b[0] & 0x7F) << 21 | (b[1] & 0x7F) << 14 | (b[2] & 0x7F) << 7 | (b[3] & 0x7F)


def _id3(fh: BinaryIO) -> Optional[bytes]:
    head = fh.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return None
    major, flags, size = head[3], head[5], _syncsafe(head[6:10])
    data = fh.read(min(size, MAX_TAG))
    if major < 4 and flags & 0x80:                       # 2.2 / 2.3: the whole tag "unsynchronised"
        data = data.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and major >= 3:                      # an extended header
        pos = _syncsafe(data[:4]) if major == 4 else 4 + struct.unpack(">I", data[:4])[0]
    pictures: List[Tuple[int, bytes]] = []
    id_len, head_len = (3, 6) if major == 2 else (4, 10)
    while pos + head_len <= len(data):
        frame_id = data[pos:pos + id_len]
        if not frame_id.strip(b"\0"):
            break                                        # the padding after the last frame
        if major == 2:
            frame_size = int.from_bytes(data[pos + 3:pos + 6], "big")
            frame_flags = 0
        else:
            raw = data[pos + 4:pos + 8]
            frame_size = _syncsafe(raw) if major == 4 else struct.unpack(">I", raw)[0]
            frame_flags = data[pos + 9]
        body = data[pos + head_len:pos + head_len + frame_size]
        pos += head_len + frame_size
        if frame_size <= 0:
            break
        if frame_id not in (b"APIC", b"PIC"):
            continue
        if major == 4:
            if frame_flags & 0x01:                       # a data length indicator first
                body = body[4:]
            if frame_flags & 0x02:                       # this frame unsynchronised
                body = body.replace(b"\xff\x00", b"\xff")
        picture = _apic(body, major)
        if picture is not None:
            pictures.append(picture)
    return _best(pictures)


def _apic(body: bytes, major: int) -> Optional[Tuple[int, bytes]]:
    """(picture type, picture) of an APIC frame (PIC in ID3v2.2)."""
    if len(body) < 4:
        return None
    encoding = body[0]
    if major == 2:                                       # 3-letter format ("JPG"), not a MIME type
        pos = 4
    else:
        end = body.find(b"\0", 1)
        if end < 0:
            return None
        pos = end + 1
    if pos >= len(body):
        return None
    kind = body[pos]
    pos += 1
    if encoding in (1, 2):                               # UTF-16: the description ends with two zero bytes
        end = pos
        while end + 1 < len(body) and body[end:end + 2] != b"\0\0":
            end += 2
        pos = end + 2
    else:
        end = body.find(b"\0", pos)
        if end < 0:
            return None
        pos = end + 1
    picture = body[pos:]
    return (kind, picture) if picture else None


def _id3_chunk(fh: BinaryIO, big_endian: bool) -> Optional[bytes]:
    """WAV (RIFF) and AIFF keep an ID3 tag in a chunk of its own: "id3 " / "ID3 "."""
    fh.seek(12)
    order = ">I" if big_endian else "<I"
    for _ in range(4096):
        head = fh.read(8)
        if len(head) < 8:
            return None
        size = struct.unpack(order, head[4:8])[0]
        if head[:4].lower() == b"id3 ":
            data = fh.read(min(size, MAX_TAG))
            import io
            return _id3(io.BytesIO(data))
        fh.seek(size + (size & 1), os.SEEK_CUR)          # (chunks are padded to an even size)
    return None


# -- FLAC (and the same block inside Ogg) -----------------------------------------------------
def _flac(fh: BinaryIO) -> Optional[bytes]:
    fh.seek(4)
    pictures = []
    for _ in range(1024):
        head = fh.read(4)
        if len(head) < 4:
            break
        last, kind, size = head[0] & 0x80, head[0] & 0x7F, int.from_bytes(head[1:4], "big")
        if kind == 6:
            picture = _picture_block(fh.read(min(size, MAX_TAG)))
            if picture is not None:
                pictures.append(picture)
        else:
            fh.seek(size, os.SEEK_CUR)
        if last:
            break
    return _best(pictures)


def _picture_block(block: bytes) -> Optional[Tuple[int, bytes]]:
    """A FLAC PICTURE block: type, MIME type, description, size, colours, the picture."""
    try:
        kind, mime_len = struct.unpack(">II", block[:8])
        pos = 8 + mime_len
        desc_len = struct.unpack(">I", block[pos:pos + 4])[0]
        pos += 4 + desc_len + 16
        length = struct.unpack(">I", block[pos:pos + 4])[0]
    except struct.error:
        return None
    picture = block[pos + 4:pos + 4 + length]
    return (kind, picture) if picture else None


# -- MP4 / M4A ---------------------------------------------------------------------------------
def _boxes(fh: BinaryIO, start: int, end: int):
    """(type, where its contents start, where it ends) of the boxes between ``start`` and ``end``."""
    pos = start
    for _ in range(100000):
        if pos + 8 > end:
            return
        fh.seek(pos)
        head = fh.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I", head[:4])[0], head[4:8]
        body = pos + 8
        if size == 1:
            size = struct.unpack(">Q", fh.read(8))[0]
            body += 8
        elif size == 0:
            size = end - pos
        if size < body - pos:
            return
        yield kind, body, min(pos + size, end)
        pos += size


def _mp4(fh: BinaryIO) -> Optional[bytes]:
    fh.seek(0, os.SEEK_END)
    end = fh.tell()
    path = (b"moov", b"udta", b"meta", b"ilst", b"covr")
    start = 0
    for wanted in path:
        found = next(((body, stop) for kind, body, stop in _boxes(fh, start, end) if kind == wanted), None)
        if found is None:
            return None
        start, end = found
        if wanted == b"meta":
            start += 4                                   # (a "full box": version and flags first)
    for kind, body, stop in _boxes(fh, start, end):
        if kind == b"data" and stop - body > 8:
            fh.seek(body + 8)                            # (type and locale, then the picture)
            return fh.read(min(stop - body - 8, MAX_TAG))
    return None


# -- Ogg (Vorbis, Opus) ------------------------------------------------------------------------
def _ogg_packets(fh: BinaryIO, wanted: int) -> List[bytes]:
    """The first ``wanted`` packets of the first stream (their size capped)."""
    packets: List[bytes] = []
    current = bytearray()
    for _ in range(100000):
        head = fh.read(27)
        if len(head) < 27 or head[:4] != b"OggS":
            break
        lacing = fh.read(head[26])
        data = fh.read(sum(lacing))
        pos = 0
        for value in lacing:
            current += data[pos:pos + value]
            pos += value
            if value < 255:
                packets.append(bytes(current))
                current = bytearray()
                if len(packets) >= wanted:
                    return packets
        if len(current) > MAX_TAG:
            break
    return packets


def _ogg(fh: BinaryIO) -> Optional[bytes]:
    packets = _ogg_packets(fh, 2)
    if len(packets) < 2:
        return None
    comments = packets[1]
    if comments.startswith(b"\x03vorbis"):
        pos = 7
    elif comments.startswith(b"OpusTags"):
        pos = 8
    else:
        return None
    try:
        vendor = struct.unpack("<I", comments[pos:pos + 4])[0]
        pos += 4 + vendor
        count = struct.unpack("<I", comments[pos:pos + 4])[0]
        pos += 4
        pictures = []
        for _ in range(min(count, 10000)):
            length = struct.unpack("<I", comments[pos:pos + 4])[0]
            text = comments[pos + 4:pos + 4 + length]
            pos += 4 + length
            key, _, value = text.partition(b"=")
            if key.upper() == b"METADATA_BLOCK_PICTURE":
                picture = _picture_block(base64.b64decode(value, validate=False))
                if picture is not None:
                    pictures.append(picture)
    except (struct.error, ValueError):
        return None
    return _best(pictures)


def _best(pictures: List[Tuple[int, bytes]]) -> Optional[bytes]:
    """The front cover, or else the first picture."""
    front = next((p for kind, p in pictures if kind == FRONT_COVER), None)
    return front or (pictures[0][1] if pictures else None)


# -- the folder's own cover --------------------------------------------------------------------
_folders: Dict[Tuple[str, float], Optional[str]] = {}
_folders_lock = threading.Lock()


def folder_cover(path: str) -> Optional[str]:
    """The cover picture of the folder a music file is in (cover.jpg, folder.jpg, front.png...), or None.
    Each folder is looked at once (until it changes), however many songs it holds."""
    folder = os.path.dirname(path)
    try:
        key = (folder, os.stat(folder).st_mtime)
    except OSError:
        return None
    with _folders_lock:
        if key in _folders:
            return _folders[key]
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    by_stem = {}
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() in COVER_EXTS:
            by_stem.setdefault(stem.lower(), name)
    found = next((os.path.join(folder, by_stem[stem]) for stem in COVER_NAMES if stem in by_stem), None)
    with _folders_lock:
        if len(_folders) > 256:
            _folders.clear()
        _folders[key] = found
    return found
