"""
Checksums of files, all in one place: copying, Duplicates, Sync, the Info panel and Properties.

    new_hasher("blake2b")              something with update() and digest(), by the name Settings uses
    full_hash(path, ...)               the checksum of a whole file, read now
    checksum(path, ...)                the same, remembered for the session while the file is unchanged
    partial_hash(path, size)           its first and last 64 KB: files that differ nearly always differ there
    sha256_file(path, token)           as text (all of them let other threads run while they compute)
"""
from __future__ import annotations

import hashlib
import os
import threading
from typing import Callable, Dict, List, Optional

try:                                     # (optional: much less work for the processor than BLAKE2b)
    import xxhash as _xxhash
except ImportError:                      # pragma: no cover - depends on what is installed
    _xxhash = None

FASTEST = "xxh3" if _xxhash is not None else "blake2b"            # for comparing files with each other
FASTEST_NAME = "xxHash3" if _xxhash is not None else "BLAKE2b"    # ...as people know it
PART = 64 * 1024                         # bytes read at each end of a file by partial_hash
CHUNK = 1024 * 1024
REMEMBERED = 500_000                     # checksums kept at most


def new_hasher(name: str = FASTEST):
    """An unknown name, or xxh3 without the xxhash package: BLAKE2b."""
    if name == "xxh3" and _xxhash is not None:
        return _xxhash.xxh3_128()
    try:
        return hashlib.new(name)
    except (ValueError, TypeError):
        return hashlib.blake2b()


def partial_hash(path: str, size: int, open_read: Optional[Callable] = None) -> bytes:
    """The first and last 64 KB (the whole file, when that's all it is). ``open_read``: as for full_hash."""
    h = hashlib.blake2b(digest_size=16)
    with open_read(path) if open_read is not None else open(path, "rb") as fh:
        if size <= 2 * PART:
            h.update(fh.read())
        else:
            h.update(fh.read(PART))
            fh.seek(-PART, os.SEEK_END)
            h.update(fh.read(PART))
    return h.digest()


def full_hash(path: str, token=None, read: Optional[Callable[[int], None]] = None, pause=None,
              open_read: Optional[Callable] = None, name: str = FASTEST) -> bytes:
    """The checksum of the whole file (read now; see checksum() for the remembered one).
    ``read(bytes)``: called as it goes on. ``open_read``: how to open it, if it isn't a local file."""
    h = new_hasher(name)
    read_into(h, path, token, read, pause, open_read)
    return h.digest()


def read_into(h, path: str, token=None, read: Optional[Callable[[int], None]] = None, pause=None,
              open_read: Optional[Callable] = None) -> None:
    """Give all of a file to ``h`` (see full_hash)."""
    with open_read(path) if open_read is not None else open(path, "rb") as fh:
        while True:
            if token is not None:
                token.check()
            if pause is not None:
                pause.wait()
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            if read is not None:
                read(len(block))


_known: Dict[tuple, bytes] = {}
_lock = threading.Lock()


def checksum(path: str, token=None, read: Optional[Callable[[int], None]] = None, pause=None,
             reads: Optional[List[int]] = None, remote: Optional[tuple] = None) -> bytes:
    """The whole file's checksum, remembered for the session by (path, size, time): a file that was
    read already isn't read again while it is unchanged. ``reads``: bytes really read are added to
    reads[0]. ``remote``: (how to open it, its size, its time), for a file on a server."""
    if remote is None:
        st = os.stat(path)
        open_read, size, when = None, st.st_size, st.st_mtime_ns
    else:
        open_read, size, when = remote
    key = (path, size, when)
    with _lock:
        hit = _known.get(key)
    if hit is not None:
        if read is not None:
            read(size)
        return hit
    digest = full_hash(path, token, read, pause, open_read)
    if reads is not None:
        reads[0] += size
    with _lock:
        if len(_known) >= REMEMBERED:
            _known.clear()
        _known[key] = digest
    return digest


def forget_checksums() -> None:
    with _lock:
        _known.clear()


def sha256_file(path: str, token=None) -> str:
    return full_hash(path, token, name="sha256").hex()
