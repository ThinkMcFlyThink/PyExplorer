"""
Changing an archive: putting files into it, taking some out, renaming what is in it. No Qt.

    why_not(path) -> ""                      can this archive be changed? else the reason
    edit = Edit(); edit.add(...); edit.remove(...); edit.rename(...)
    change(path, edit, ...) -> Changed       does all of it in one go

An archive is one file, so every change writes a new one beside it; what is in it already is copied over as it is,
without unpacking and packing it again (zip, tar - a compressed tar has to be). The new archive is checked: every
file put into it is read back and compared. Only then does it take the old one's place, in one step. Until that
moment the old archive isn't touched, so a full drive, a cancel or a power cut costs nothing but the new one.

    zip     the records are copied byte for byte (_Zip). With a password on it, 7-Zip adds the new files
    tar     the same, record by record; .tar.gz, .tar.xz... through their compression
    7z      by 7-Zip, which works in the same way

Other kinds (rar, iso, a single .gz...) can only be read.
"""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import os
import shutil
import stat as stat_mod
import struct
import tarfile
import tempfile
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from ..core.fileinfo import ext_of
from ..core.tasks import Cancelled
from . import archives
from .safe_replace import beside, put_in_place

CHUNK = 1024 * 1024
Progress = Callable[[int, int, str], None]


class Put(NamedTuple):
    path: str                                  # the file on this computer; "" for an empty file or folder
    name: str                                  # its name in the archive: "docs/a.txt"
    is_dir: bool = False
    size: int = 0


@dataclass
class Edit:
    adds: List[Put] = field(default_factory=list)             # one that is there already is replaced
    removes: Set[str] = field(default_factory=set)            # a folder stands for everything in it
    renames: Dict[str, str] = field(default_factory=dict)     # the same; old name -> new one
    copies: Dict[str, str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.adds or self.removes or self.renames or self.copies)

    def goes(self, name: str) -> bool:
        """Is ``name`` taken out, by itself or with a folder above it?"""
        return _in_any(name, self.removes)

    def new_name(self, name: str) -> str:
        return _moved(name, self.renames)


@dataclass
class Changed:
    added: int = 0
    removed: int = 0
    errors: List[str] = field(default_factory=list)           # files that couldn't be read: the rest went in
    done: List[str] = field(default_factory=list)             # the files (on this computer) that are in it now, checked


def _in_any(name: str, folders: Iterable[str]) -> bool:
    while name:
        if name in folders:
            return True
        name = name.rpartition("/")[0]
    return False


def _moved(name: str, moves: Dict[str, str]) -> str:
    at = name
    while at:
        if at in moves:
            return moves[at] + name[len(at):]
        at = at.rpartition("/")[0]
    return name


def family(path: str) -> str:
    """zip | tar | 7z: who can change it; "" for nobody."""
    name = os.path.basename(path)
    kind = archives.kind_of(name)
    if kind in ("zip", "tar"):
        return kind
    return "7z" if kind == "7z" and ext_of(name) in ("7z", "cb7") else ""


def why_not(path: str) -> str:
    """"" if the archive can be changed, else why it can't."""
    name = os.path.basename(path)
    if not family(path):
        return f"{(ext_of(name) or 'These').upper()} archives can only be read: extract it, and compress it again" \
            if ext_of(name) != "7z" else "Changing 7z archives needs 7-Zip"
    if name.lower().endswith((".tar.lzma", ".tlz")):
        return "This kind of archive can only be read"
    if not os.access(path, os.W_OK) or not os.access(os.path.dirname(path) or ".", os.W_OK):
        return "You may not write to this archive, or to the folder it is in"
    return ""


_locks: Dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()


def _lock_for(path: str) -> threading.Lock:
    with _locks_lock:
        return _locks.setdefault(os.path.realpath(path), threading.Lock())


def change(path: str, edit: Edit, level: int = 5, password: str = "", token=None,
           progress: Optional[Progress] = None) -> Changed:
    """Raises OSError (nothing has changed then) or Cancelled. One change of an archive at a time: the next waits."""
    reason = why_not(path)
    if reason:
        raise PermissionError(reason)
    if edit.empty:
        return Changed()
    with _lock_for(path):
        from ..vfs.local import LocalFileSystem
        fs = LocalFileSystem()
        path = os.path.realpath(path)                          # (a link to an archive stays a link)
        kind = family(path)
        result = Changed()
        new = beside(fs, path, "part")
        try:
            if kind == "7z" or (kind == "zip" and edit.adds and archives.read_index(path).encrypted):
                _with_7z(path, new, edit, level, password, token, progress, result)
            elif kind == "zip":
                _Zip(path).write(new, edit, level, token, progress, result)
            else:
                _tar(path, new, edit, level, token, progress, result)
            with open(new, "rb+") as fh:                       # on the disk before it counts
                os.fsync(fh.fileno())
            fs.copy_access(path, new)
            put_in_place(fs, new, path, patience=5.0)
        except BaseException:
            try:
                os.unlink(new)
            except OSError:
                pass
            raise
        return result


class _Meter:
    def __init__(self, total: int, token, progress: Optional[Progress]) -> None:
        self.done, self.total, self._token, self._progress = 0, max(1, total), token, progress
        self._last = 0.0

    def add(self, n: int, name: str = "") -> None:
        self.done += n
        if self._token is not None:
            self._token.check()
        now = time.monotonic()
        if self._progress is not None and now - self._last > 0.05:
            self._last = now
            self._progress(min(self.done, self.total), self.total, name)


def _copy_range(src: BinaryIO, start: int, end: int, dst: BinaryIO, meter: _Meter, name: str = "") -> None:
    """Bytes ``start``..``end`` of ``src`` to where ``dst`` is. By the system itself where it can (on some file
    systems that shares the blocks instead of copying them)."""
    left = end - start
    if left > CHUNK and hasattr(os, "copy_file_range"):
        dst.flush()
        at, to = start, dst.tell()
        try:
            while left:
                n = os.copy_file_range(src.fileno(), dst.fileno(), min(left, 32 * CHUNK), at, to)
                if not n:
                    break
                at, to, left = at + n, to + n, left - n
                meter.add(n, name)
        except (OSError, ValueError):
            pass
        start = at
        dst.seek(to)
    src.seek(start)
    while left:
        block = src.read(min(CHUNK, left))
        if not block:
            raise OSError("The archive ends too early: it is damaged")
        dst.write(block)
        left -= len(block)
        meter.add(len(block), name)


# ======================================================================
# zip
# ======================================================================
_LOCAL, _CENTRAL, _END = b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06"
_END64, _LOCATOR, _DESCRIPTOR = b"PK\x06\x06", b"PK\x06\x07", b"PK\x07\x08"
_MAX32, _MAX16 = 0xFFFFFFFF, 0xFFFF
_UTF8 = 0x800


class _Record:
    """One thing in a zip, by its entry in the list at the end ("central directory")."""
    __slots__ = ("head", "raw_name", "extra", "comment", "name", "packed", "size", "offset", "end", "crc")

    def __init__(self, head: tuple, raw_name: bytes, extra: bytes, comment: bytes) -> None:
        self.head, self.raw_name, self.extra, self.comment = head, raw_name, extra, comment
        self.crc, self.packed, self.size, self.offset = head[6], head[7], head[8], head[15]
        self.end = 0                              # where its record ends in the archive
        text = raw_name.decode("utf-8" if head[2] & _UTF8 else "cp437", "replace")
        self.name = archives.clean_name(text) or ""

    @property
    def is_dir(self) -> bool:
        return self.raw_name.endswith((b"/", b"\\"))


def _extras(extra: bytes) -> List[Tuple[int, bytes]]:
    out, at = [], 0
    while at + 4 <= len(extra):
        kind, size = struct.unpack_from("<HH", extra, at)
        out.append((kind, extra[at + 4:at + 4 + size]))
        at += 4 + size
    return out


def _pack_extras(parts: Iterable[Tuple[int, bytes]]) -> bytes:
    return b"".join(struct.pack("<HH", kind, len(data)) + data for kind, data in parts)


class _Zip:
    """A zip file taken apart into its records, which are copied into the new one as they are."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.comment = b""
        self.front = 0                                          # what comes before the first record, in bytes
        self.records: List[_Record] = []
        with open(path, "rb") as fh:
            self._read(fh)

    def _read(self, fh: BinaryIO) -> None:
        damaged = f"{os.path.basename(self.path)} is damaged, or in several parts: it was left as it is"
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        if size == 0:
            return                                              # (an empty file becomes a zip)
        tail_at = max(0, size - 22 - 65535)
        fh.seek(tail_at)
        tail = fh.read()
        at = tail.rfind(_END)
        while at >= 0 and len(tail) - at < 22:
            at = tail.rfind(_END, 0, at)
        if at < 0:
            raise OSError(damaged)
        disk, cd_disk, _here, count, cd_size, cd_offset, comment = struct.unpack_from("<4x4H2LH", tail, at)
        self.comment = tail[at + 22:at + 22 + comment]
        end = tail_at + at
        if tail[max(0, at - 20):at - 16 if at >= 16 else 0] == _LOCATOR:
            where = struct.unpack_from("<4xLQL", tail, at - 20)[1]
            for place in (where, end - 20 - 56):                # (also with something in front of the zip)
                fh.seek(max(0, place))
                big = fh.read(56)
                if big[:4] == _END64:
                    disk, cd_disk, _here, count, cd_size, cd_offset = struct.unpack_from("<4x8x4x2L4Q", big)
                    end = place
                    break
            else:
                raise OSError(damaged)
        if disk or cd_disk:
            raise OSError("This archive is in several parts: it can only be read")
        shift = end - cd_size - cd_offset                       # (what is in front: a self-extracting zip)
        if shift < 0:
            raise OSError(damaged)
        fh.seek(end - cd_size)
        listing = fh.read(cd_size)
        at = 0
        while at + 46 <= len(listing) and listing[at:at + 4] == _CENTRAL:
            head = struct.unpack_from("<4x6H3L5H2L", listing, at)
            n, x, c = head[9], head[10], head[11]
            r = _Record(head, listing[at + 46:at + 46 + n], listing[at + 46 + n:at + 46 + n + x],
                        listing[at + 46 + n + x:at + 46 + n + x + c])
            for kind, data in _extras(r.extra):
                if kind == 1:                                   # sizes that need more than 32 bits
                    values = list(struct.unpack(f"<{len(data) // 8}Q", data[:len(data) // 8 * 8]))
                    if r.size == _MAX32 and values:
                        r.size = values.pop(0)
                    if r.packed == _MAX32 and values:
                        r.packed = values.pop(0)
                    if r.offset == _MAX32 and values:
                        r.offset = values.pop(0)
            r.offset += shift
            self.records.append(r)
            at += 46 + n + x + c
        if len(self.records) != count and count != _MAX16:
            raise OSError(damaged)
        starts = sorted(r.offset for r in self.records) + [end - cd_size]
        following = {a: b for a, b in zip(starts, starts[1:])}
        for r in self.records:
            fh.seek(r.offset)
            local = fh.read(30)
            if local[:4] != _LOCAL:
                raise OSError(damaged)
            n, x = struct.unpack_from("<HH", local, 26)
            r.end = r.offset + 30 + n + x + r.packed
            if r.head[2] & 0x8:                                 # its sizes follow the data, once more
                r.end = min(r.end + 24, following.get(r.offset, r.end + 24))
            if r.end > end - cd_size:
                raise OSError(damaged)
        self.front = min(starts)

    # -- writing ---------------------------------------------------------------------------
    def write(self, new: str, edit: Edit, level: int, token, progress, result: Changed) -> None:
        replaced = {p.name for p in edit.adds if not p.is_dir}
        keep: List[Tuple[_Record, str]] = []
        for r in self.records:
            if edit.goes(r.name) or (r.name in replaced and not r.is_dir):
                result.removed += 1
            else:
                keep.append((r, edit.new_name(r.name)))
        extra = [(r, _moved(r.name, edit.copies)) for r in self.records if _moved(r.name, edit.copies) != r.name]
        there = {name for r, name in keep if r.is_dir}
        meter = _Meter(self.front + sum(r.end - r.offset for r, _n in keep + extra) + 2 * sum(p.size for p in edit.adds),
                       token, progress)
        entries: List[bytes] = []
        with open(self.path, "rb") as src, open(new, "xb") as dst:
            os.chmod(new, 0o600)
            _copy_range(src, 0, self.front if self.records else 0, dst, meter)
            run: Optional[List[int]] = None                     # records next to each other: copied in one go

            def flush() -> None:
                if run is not None:
                    _copy_range(src, run[0], run[1], dst, meter)

            at = dst.tell()
            for r, name in keep + extra:
                entries.append(self._entry(r, at, name))
                if name == r.name:
                    if run is not None and run[1] == r.offset:
                        run[1] = r.end
                    else:
                        flush()
                        run = [r.offset, r.end]
                    at += r.end - r.offset
                else:
                    flush()
                    run = None
                    at += self._renamed(src, r, name, dst, meter)
            flush()
            added: List[Tuple[Put, int, int]] = []
            for p in edit.adds:
                if p.is_dir and (p.name in there or not p.name):
                    continue
                start = dst.tell()
                try:
                    entry, crc = _add_to_zip(dst, p, level, meter)
                except (OSError, ValueError) as exc:
                    dst.seek(start)                              # (this one couldn't be read: as if it had never been)
                    dst.truncate()
                    result.errors.append(f"{p.path or p.name}: {getattr(exc, 'strerror', None) or exc}")
                    continue
                entries.append(entry)
                if not p.is_dir:
                    added.append((p, crc, start))
            cd = dst.tell()
            for entry in entries:
                dst.write(entry)
            _finish_zip(dst, cd, len(entries), self.comment)
        self._check(new, len(entries), added, meter, result)

    def _entry(self, r: _Record, offset: int, name: str) -> bytes:
        """Its line in the list at the end, with where it is now."""
        head = list(r.head)
        raw_name, parts = r.raw_name, [(k, d) for k, d in _extras(r.extra) if k != 1]
        if name != r.name:
            raw_name, utf8 = _zip_name(name, r.is_dir)
            head[2] = head[2] & ~_UTF8 | utf8
            parts = [(k, d) for k, d in parts if k != 0x7075]   # (the old name, once more in Unicode)
        big = b""
        for value, at in ((r.size, 8), (r.packed, 7), (offset, 15)):
            if value >= _MAX32:
                big += struct.pack("<Q", value)
                head[at] = _MAX32
            else:
                head[at] = value
        if big:
            parts.insert(0, (1, big))
            head[1] = max(head[1], 45)
        extra = _pack_extras(parts)
        head[9], head[10], head[11] = len(raw_name), len(extra), len(r.comment)
        return _CENTRAL + struct.pack("<6H3L5H2L", *head) + raw_name + extra + r.comment

    @staticmethod
    def _renamed(src: BinaryIO, r: _Record, name: str, dst: BinaryIO, meter: _Meter) -> int:
        """Its record with another name in it. Returns how long it is."""
        src.seek(r.offset)
        local = bytearray(src.read(30))
        n, x = struct.unpack_from("<HH", local, 26)
        src.seek(r.offset + 30 + n)
        extra = _pack_extras((k, d) for k, d in _extras(src.read(x)) if k != 0x7075)
        raw_name, utf8 = _zip_name(name, r.is_dir)
        flags = struct.unpack_from("<H", local, 6)[0] & ~_UTF8 | utf8
        struct.pack_into("<H", local, 6, flags)
        struct.pack_into("<HH", local, 26, len(raw_name), len(extra))
        dst.write(bytes(local) + raw_name + extra)
        _copy_range(src, r.offset + 30 + n + x, r.end, dst, meter, name)
        return 30 + len(raw_name) + len(extra) + r.end - (r.offset + 30 + n + x)

    def _check(self, new: str, count: int, added: List[Tuple[Put, int, int]], meter: _Meter, result: Changed) -> None:
        """Read the new archive as anybody would, and every file that was put into it."""
        made = _Zip(new)
        if len(made.records) != count:
            raise OSError("The new archive isn't complete. The old one was left as it is")
        by_place = {r.offset: r for r in made.records}
        with open(new, "rb") as fh:
            for p, crc, start in added:
                r = by_place.get(start)
                if r is None or r.name != p.name or _crc_in_zip(fh, r, meter) != crc:
                    raise OSError(f"“{p.name}” didn't arrive in the archive as it was. The old archive was left as it is")
                result.added += 1
                if p.path:
                    result.done.append(p.path)


def _zip_name(name: str, is_dir: bool) -> Tuple[bytes, int]:
    text = name + ("/" if is_dir else "")
    try:
        return text.encode("ascii"), 0
    except UnicodeEncodeError:
        return text.encode("utf-8", "surrogateescape"), _UTF8


def _dos_time(when: float) -> Tuple[int, int]:
    t = time.localtime(max(when, 0))
    year = min(max(t.tm_year, 1980), 2107)
    if year != t.tm_year:
        return 0, (year - 1980) << 9 | 1 << 5 | 1
    return t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2, (year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday


def _add_to_zip(dst: BinaryIO, p: Put, level: int, meter: _Meter) -> Tuple[bytes, int]:
    """Write ``p`` at the end. Returns its line for the list, and the checksum of what was read."""
    mode, when, size = (0o040755 if p.is_dir else 0o100644), time.time(), 0
    src: Optional[BinaryIO] = None
    if p.path:
        st = os.stat(p.path)
        mode, when, size = st.st_mode, st.st_mtime, 0 if p.is_dir else st.st_size
        if not p.is_dir:
            if not stat_mod.S_ISREG(st.st_mode):
                raise OSError("It isn't an ordinary file")
            src = open(p.path, "rb")
    raw_name, utf8 = _zip_name(p.name, p.is_dir)
    if len(raw_name) > _MAX16:
        raise ValueError("Its name is too long")
    clock, date = _dos_time(when)
    method = 8 if src is not None and level and ext_of(p.name) not in _PACKED else 0
    big = size >= _MAX32 - _MAX32 // 16                         # (it may grow while it is read, and packing may add a little)
    start = dst.tell()
    extra = struct.pack("<HHQQ", 1, 16, 0, 0) if big else b""
    version = 45 if big else 20

    def local(crc: int, packed: int, plain: int) -> bytes:
        sizes = (_MAX32, _MAX32) if big else (packed, plain)
        more = struct.pack("<HHQQ", 1, 16, plain, packed) if big else b""
        return _LOCAL + struct.pack("<5H3L2H", version, utf8, method, clock, date, crc, *sizes, len(raw_name), len(extra)) + raw_name + more

    dst.write(local(0, 0, 0))
    crc, plain, packed = 0, 0, 0
    if src is not None:
        with src:
            pack = zlib.compressobj(max(1, min(9, level)), zlib.DEFLATED, -15) if method else None
            while True:
                block = src.read(CHUNK)
                if not block:
                    break
                crc = zlib.crc32(block, crc)
                plain += len(block)
                out = pack.compress(block) if pack else block
                dst.write(out)
                packed += len(out)
                meter.add(len(block), p.name)
            if pack:
                out = pack.flush()
                dst.write(out)
                packed += len(out)
    if not big and max(plain, packed) >= _MAX32:
        raise OSError("It grew while it was read: try again")
    end = dst.tell()
    dst.seek(start)
    dst.write(local(crc, packed, plain))
    dst.seek(end)
    values = b"".join(struct.pack("<Q", v) for v in (plain, packed, start) if v >= _MAX32)
    more = struct.pack("<HH", 1, len(values)) + values if values else b""
    cut = [min(v, _MAX32) for v in (packed, plain, start)]
    attributes = (mode & 0xFFFF) << 16 | (0x10 if p.is_dir else 0)
    entry = _CENTRAL + struct.pack("<6H3L5H2L", 3 << 8 | version, max(version, 45 if values else 0), utf8, method, clock, date, crc,
                                   cut[0], cut[1], len(raw_name), len(more), 0, 0, 0, attributes, cut[2]) + raw_name + more
    return entry, crc


# Packed already: packing them again only takes time.
_PACKED = {"zip", "7z", "rar", "gz", "bz2", "xz", "zst", "tgz", "jpg", "jpeg", "png", "gif", "webp", "heic", "avif", "mp3", "m4a", "aac",
           "ogg", "opus", "flac", "mp4", "mkv", "avi", "mov", "webm", "m4v", "wmv", "docx", "xlsx", "pptx", "epub", "apk", "jar", "cbz"}


def _finish_zip(dst: BinaryIO, cd: int, count: int, comment: bytes) -> None:
    size = dst.tell() - cd
    if count >= _MAX16 or cd >= _MAX32 or size >= _MAX32:
        at = dst.tell()
        dst.write(_END64 + struct.pack("<Q2H2L4Q", 44, 45, 45, 0, 0, count, count, size, cd))
        dst.write(_LOCATOR + struct.pack("<LQL", 0, at, 1))
    dst.write(_END + struct.pack("<4H2LH", 0, 0, min(count, _MAX16), min(count, _MAX16), min(size, _MAX32), min(cd, _MAX32),
                                 len(comment)) + comment)


def _crc_in_zip(fh: BinaryIO, r: _Record, meter: _Meter) -> int:
    """The checksum of a file in the archive, unpacked again (-1: it can't be)."""
    fh.seek(r.offset + 26)
    n, x = struct.unpack("<HH", fh.read(4))
    fh.seek(n + x, os.SEEK_CUR)
    left, crc, plain = r.packed, 0, 0
    unpack = zlib.decompressobj(-15) if r.head[3] == 8 else None
    try:
        while left:
            block = fh.read(min(CHUNK, left))
            if not block:
                return -1
            left -= len(block)
            out = unpack.decompress(block) if unpack else block
            crc, plain = zlib.crc32(out, crc), plain + len(out)
            meter.add(len(out), r.name)
        if unpack:
            out = unpack.flush()
            crc, plain = zlib.crc32(out, crc), plain + len(out)
    except zlib.error:
        return -1
    return crc if plain == r.size and crc == r.crc else -1


# ======================================================================
# tar
# ======================================================================
def _packing(path: str) -> str:
    """gz | bz2 | xz | "": by what the archive really is (an empty one: by its name)."""
    found = {"gzip": "gz", "bzip2": "bz2", "XZ": "xz"}.get(archives._tar_compression(path), "")
    if not found and os.path.getsize(path) == 0:
        low = path.lower()
        found = next((c for c, ends in (("gz", (".gz", ".tgz")), ("bz2", (".bz2", ".tbz", ".tbz2")), ("xz", (".xz", ".txz")))
                      if low.endswith(ends)), "")
    return found


def _open_plain(path: str, packing: str) -> BinaryIO:
    """The tar itself, unpacked as it is read."""
    return {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open, "": open}[packing](path, "rb")


def _create_packed(path: str, packing: str, level: int) -> BinaryIO:
    if packing == "gz":
        return gzip.GzipFile(path, "xb", compresslevel=max(1, min(9, level or 1)))
    if packing == "bz2":
        return bz2.open(path, "xb", compresslevel=max(1, min(9, level or 1)))
    if packing == "xz":
        return lzma.open(path, "xb", preset=max(0, min(9, level)))
    return open(path, "xb")


def _tar(path: str, new: str, edit: Edit, level: int, token, progress, result: Changed) -> None:
    packing = _packing(path)
    members: List[tarfile.TarInfo] = []
    front = 0
    if os.path.getsize(path):
        with _open_plain(path, packing) as fh, archives.open_tar(mode="r:", fileobj=fh) as tf:
            for info in tf:
                if token is not None:
                    token.check()
                members.append(info)
            front = members[0].offset if members else 0
    replaced = {p.name for p in edit.adds if not p.is_dir}
    names = [archives.clean_name(m.name) or "" for m in members]
    gone = {m.name for m, name in zip(members, names) if edit.goes(name) or (name in replaced and not m.isdir())}
    lost = next((m for m, name in zip(members, names) if m.islnk() and m.linkname in gone and m.name not in gone), None)
    if lost is not None:                                       # (a second name for the same file, without a copy of its own)
        raise OSError(f"“{lost.name}” is only another name for “{lost.linkname}” in this archive. Take both out, or extract it")
    size = sum(_end_of(m) - m.offset for m in members)
    meter = _Meter(2 * size + 2 * sum(p.size for p in edit.adds), token, progress)
    sums: List[Tuple[Put, int]] = []
    with _create_packed(new, packing, level) as out:
        os.chmod(new, 0o600)
        at = [0]

        class Counted:
            """(tarfile asks where it is)"""

            def write(self, data) -> int:
                out.write(data)
                at[0] += len(data)
                return len(data)

            def tell(self) -> int:
                return at[0]

            def close(self) -> None:
                pass

        sink = Counted()
        if members:
            with _open_plain(path, packing) as src:
                _skip_to(src, 0, front, sink, meter, True)
                where = front
                for m, name in zip(members, names):
                    if m.name in gone and (edit.goes(name) or name in replaced):
                        result.removed += 1
                        continue
                    moved = edit.new_name(name)
                    link = m.linkname
                    if m.islnk() and edit.renames:
                        link = edit.new_name(archives.clean_name(link) or link)
                    if moved == name and link == m.linkname:
                        _skip_to(src, where, m.offset, None, meter, False)
                        _skip_to(src, m.offset, _end_of(m), sink, meter, True, name)
                    else:
                        _skip_to(src, where, m.offset_data, None, meter, False)
                        sink.write(_tar_head(m, moved, link))
                        _skip_to(src, m.offset_data, _end_of(m), sink, meter, True, moved)
                    where = _end_of(m)
        if edit.copies:
            _tar_copies(path, packing, members, names, edit, sink, meter)
        there = {edit.new_name(n) for m, n in zip(members, names) if m.isdir()}
        writer = tarfile.open(fileobj=sink, mode="w", format=tarfile.PAX_FORMAT)
        for p in edit.adds:
            if p.is_dir and p.name in there:
                continue
            try:
                crc = _add_to_tar(writer, p, meter)
            except (OSError, ValueError) as exc:
                if getattr(exc, "halfway", False):
                    raise
                result.errors.append(f"{p.path or p.name}: {getattr(exc, 'strerror', None) or exc}")
                continue
            if not p.is_dir:
                sums.append((p, crc))
        writer.close()                                         # (the two empty blocks at the end)
    _check_tar(new, packing, sums, meter, result)


def _end_of(m: tarfile.TarInfo) -> int:
    data = m.size if m.isreg() or m.type not in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.DIRTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE,
                                                 tarfile.FIFOTYPE) else 0
    if m.sparse is not None:
        data = getattr(m, "_packed_size", m.size)
    return m.offset_data + -(-data // 512) * 512


def _skip_to(src: BinaryIO, start: int, end: int, sink, meter: _Meter, keep: bool, name: str = "") -> None:
    """Read ``src`` from ``start`` (where it is) to ``end``, into ``sink`` or nowhere: a packed tar can only be
    read onwards."""
    left = end - start
    while left > 0:
        block = src.read(min(CHUNK, left))
        if not block:
            raise OSError("The archive ends too early: it is damaged")
        left -= len(block)
        if keep:
            sink.write(block)
        meter.add(len(block), name)


def _tar_head(m: tarfile.TarInfo, name: str, linkname: str) -> bytes:
    import copy
    info = copy.copy(m)
    info.name, info.linkname = name, linkname
    info.pax_headers = {k: v for k, v in m.pax_headers.items() if k not in ("path", "linkpath", "size")}
    return info.tobuf(tarfile.PAX_FORMAT, "utf-8", "surrogateescape")


def _tar_copies(path: str, packing: str, members, names, edit: Edit, sink, meter: _Meter) -> None:
    with _open_plain(path, packing) as src:
        where = 0
        for m, name in zip(members, names):
            moved = _moved(name, edit.copies)
            if moved == name:
                continue
            _skip_to(src, where, m.offset_data, None, meter, False)
            sink.write(_tar_head(m, moved, m.linkname))
            _skip_to(src, m.offset_data, _end_of(m), sink, meter, True, moved)
            where = _end_of(m)


def _add_to_tar(writer: tarfile.TarFile, p: Put, meter: _Meter) -> int:
    if not p.path:
        info = tarfile.TarInfo(p.name)
        info.type, info.mode, info.mtime = (tarfile.DIRTYPE, 0o755, int(time.time())) if p.is_dir else (tarfile.REGTYPE, 0o644, int(time.time()))
        writer.addfile(info, io.BytesIO())
        return 0
    if p.is_dir:
        writer.addfile(writer.gettarinfo(p.path, p.name))
        return 0
    if not stat_mod.S_ISREG(os.stat(p.path).st_mode):
        raise OSError("It isn't an ordinary file")
    with open(p.path, "rb") as fh:
        info = writer.gettarinfo(arcname=p.name, fileobj=fh)
        if not info.isreg():                                   # (a second name of a file added before: give it its own copy)
            info.type, info.linkname, info.size = tarfile.REGTYPE, "", os.fstat(fh.fileno()).st_size
        crc = [0]

        class Seen:
            def read(self, n: int = -1) -> bytes:
                block = fh.read(n)
                crc[0] = zlib.crc32(block, crc[0])
                meter.add(len(block), p.name)
                return block
        try:
            writer.addfile(info, Seen())
        except OSError as exc:                                 # (its size is written already: there is no way back)
            error = OSError(f"“{p.path}” couldn't be read to its end: {exc.strerror or exc}. The old archive was left as it is")
            error.halfway = True                               # type: ignore[attr-defined]
            raise error from exc
    return crc[0]


def _check_tar(new: str, packing: str, sums: List[Tuple[Put, int]], meter: _Meter, result: Changed) -> None:
    wanted = {p.name: (p, crc) for p, crc in sums}
    with _open_plain(new, packing) as fh, archives.open_tar(mode="r:", fileobj=fh) as tf:
        for info in tf:
            found = wanted.get(info.name) if info.isreg() else None
            if found is None:
                continue
            data, crc = tf.extractfile(info), 0
            while True:
                block = data.read(CHUNK)
                if not block:
                    break
                crc = zlib.crc32(block, crc)
                meter.add(len(block), info.name)
            if crc != found[1]:
                break
            del wanted[info.name]
            result.added += 1
            if found[0].path:
                result.done.append(found[0].path)
    if wanted:
        raise OSError(f"“{next(iter(wanted))}” didn't arrive in the archive as it was. The old archive was left as it is")


# ======================================================================
# 7z, and zips with a password
# ======================================================================
def _with_7z(path: str, new: str, edit: Edit, level: int, password: str, token, progress, result: Changed) -> None:
    """7-Zip works on a copy, so that the old archive stays until the new one was checked."""
    if not archives.seven_zip():
        raise OSError("This needs 7-Zip")
    index = archives.read_index(path) if not password else None
    if index is not None and index.encrypted and edit.adds:
        raise NeedsPassword("What is in this archive has a password: the new files should have the same one")
    total = os.path.getsize(path) + 2 * sum(p.size for p in edit.adds)
    meter = _Meter(total, token, progress)
    name_7z = new + ".7z" if family(path) == "7z" else new + ".zip"      # (it goes by the ending)
    stage = tempfile.mkdtemp(prefix=".pyexplorer-pack-", dir=os.path.dirname(path))
    try:
        with open(path, "rb") as src, open(name_7z, "xb") as dst:
            os.chmod(name_7z, 0o600)
            _copy_range(src, 0, os.path.getsize(path), dst, meter)
        if password and not _password_fits(name_7z, password, token):
            raise NeedsPassword("That isn't the password of this archive")
        run = lambda verb, args, names: _seven(verb, args, name_7z, names, stage, password, token, meter)      # noqa: E731
        replaced = sorted(p.name for p in edit.adds if not p.is_dir)
        if edit.removes:
            run("d", [], sorted(edit.removes))
            result.removed = len(edit.removes)
        for old, name in edit.renames.items():
            run("rn", [], [old, name])
        if edit.copies:
            raise OSError("In a 7z archive nothing can be duplicated: extract it, and add it again")
        if edit.adds:
            tops = _stage(edit.adds, stage, result)
            kind = family(path)
            args = [f"-mx={level}"] + (["-mem=AES256"] if kind == "zip" and password else [])
            if replaced:                                        # (7-Zip only adds what is newer: take the old ones out first)
                there = archives.read_index(path).members if not password else None
                old = [n for n in replaced if there is None or n in there]
                if old:
                    run("d", [], old)
            run("a", args, tops)
            _check_7z(name_7z, edit.adds, password, token, meter, result)
        os.replace(name_7z, new)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        try:
            os.unlink(name_7z)
        except OSError:
            pass


class NeedsPassword(OSError):
    """Ask for it, and try again."""


def _stage(adds: List[Put], stage: str, result: Changed) -> List[str]:
    """A folder that looks like what is to be added: 7-Zip takes the names from it. Links to the real files."""
    tops: Dict[str, None] = {}
    for p in adds:
        at = os.path.join(stage, *p.name.split("/"))
        os.makedirs(at if p.is_dir else os.path.dirname(at), exist_ok=True)
        tops[p.name.split("/")[0]] = None
        if p.is_dir:
            continue
        if not p.path:
            open(at, "xb").close()
            continue
        try:
            if not stat_mod.S_ISREG(os.stat(p.path).st_mode):
                raise OSError("It isn't an ordinary file")
            with open(p.path, "rb"):
                pass                                            # (can it be read at all?)
        except OSError as exc:
            result.errors.append(f"{p.path}: {exc.strerror or exc}")
            continue
        try:
            os.link(os.path.realpath(p.path), at)
        except OSError:
            try:
                os.symlink(os.path.abspath(p.path), at)         # (7-Zip packs what it leads to)
            except (OSError, NotImplementedError):
                shutil.copy2(p.path, at)
    return list(tops)


def _seven(verb: str, args: List[str], archive: str, names: List[str], cwd: str, password: str, token, meter: _Meter) -> None:
    many = None
    tail = ["--", archive] + names
    if len(names) > 200 and verb != "rn":                       # (a command line has an end)
        many = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False)
        many.write("\n".join(names) + "\n")
        many.close()
        tail = ["-scsUTF-8", f"-i@{many.name}", "--", archive]
    started = meter.done
    try:
        proc = archives._start_7z([verb, "-y", "-spd", "-bsp1", "-bb0", "-sccUTF-8", "-ssw", *args, *tail], password, create=True, cwd=cwd)
        err = archives._follow_7z(proc, token, lambda percent: meter.add(0))
        if proc.returncode not in (0, 1):
            raise OSError(archives._seven_error(err.decode("utf-8", "replace").strip().splitlines()))
    finally:
        meter.done = started
        if many is not None:
            os.unlink(many.name)


def _password_fits(archive: str, password: str, token) -> bool:
    """Can something in it be opened with this? (7-Zip would add files with any password.)"""
    try:
        listed = archives._start_7z(["l", "-slt", "-sccUTF-8", "--", archive], password)
        out, _err = listed.communicate(timeout=120)
    except OSError:
        return False
    if listed.returncode not in (0, 1):
        return False
    blocks = [dict(archives.pairs(b)) for b in out.decode("utf-8", "replace").partition("\n----------\n")[2].split("\n\n")]
    locked = [b for b in blocks if b.get("Encrypted") == "+"]
    if not locked:
        return True
    small = min(locked, key=lambda b: archives.to_int(b.get("Size")))
    test = archives._start_7z(["t", "-spd", "-sccUTF-8", "--", archive, small.get("Path", "")], password)
    test.communicate(timeout=600)
    if token is not None:
        token.check()
    return test.returncode == 0


def _check_7z(archive: str, adds: List[Put], password: str, token, meter: _Meter, result: Changed) -> None:
    """Their checksums, as 7-Zip says they are in the archive now, against the files."""
    proc = archives._start_7z(["l", "-slt", "-sccUTF-8", "--", archive], password)
    out, _err = proc.communicate(timeout=600)
    there = {}
    for block in out.decode("utf-8", "replace").partition("\n----------\n")[2].split("\n\n"):
        item = dict(archives.pairs(block))
        there[archives.clean_name(item.get("Path", "")) or ""] = item
    failed = {e.split(": ")[0] for e in result.errors}
    test = archives._start_7z(["t", "-bsp1", "-bb0", "-sccUTF-8", "--", archive], password)      # (and can it all be unpacked?)
    archives._follow_7z(test, token, lambda percent: meter.add(0))
    if test.returncode not in (0, 1):
        raise OSError("The new archive can't be unpacked. The old one was left as it is")
    for p in adds:
        if p.is_dir or p.path in failed:
            continue
        item, crc = there.get(p.name), 0
        if p.path:
            with open(p.path, "rb") as fh:
                while True:
                    block = fh.read(CHUNK)
                    if not block:
                        break
                    crc = zlib.crc32(block, crc)
                    meter.add(len(block), p.name)
        said = (item or {}).get("CRC", "")
        if item is None or (said and int(said, 16) != crc) or archives.to_int(item.get("Size")) != (os.path.getsize(p.path) if p.path else 0):
            raise OSError(f"“{p.name}” didn't arrive in the archive as it was. The old archive was left as it is")
        result.added += 1
        if p.path:
            result.done.append(p.path)


# ======================================================================
# What to add, and where there is something of that name
# ======================================================================
def gather(paths: Iterable[str], folder: str, token=None, called: Optional[Dict[str, str]] = None) -> Tuple[List[Put], List[str]]:
    """Everything in ``paths`` (files and folders of this computer), with the names it gets in ``folder`` ("" = the
    top) of the archive; and what was left out: links to folders, which could lead round in a circle. ``called``:
    other names for some of ``paths`` than the ones they have."""
    out: List[Put] = []
    left_out: List[str] = []
    prefix = folder.strip("/") + "/" if folder.strip("/") else ""
    for path in paths:
        name = (called or {}).get(path)
        path = os.path.abspath(path)
        top = prefix + (name or os.path.basename(path))
        if not os.path.isdir(path):
            out.append(Put(path, top, False, os.path.getsize(path)))
            continue
        out.append(Put(path, top, True))
        for at, subs, files in os.walk(path):
            if token is not None:
                token.check()
            rel = os.path.relpath(at, path)
            base = top if rel == "." else top + "/" + rel.replace(os.sep, "/")
            for name in sorted(subs):
                full = os.path.join(at, name)
                if os.path.islink(full):
                    left_out.append(full)
                else:
                    out.append(Put(full, f"{base}/{name}", True))
            subs[:] = sorted(s for s in subs if not os.path.islink(os.path.join(at, s)))
            for name in sorted(files):
                full = os.path.join(at, name)
                try:
                    out.append(Put(full, f"{base}/{name}", False, os.path.getsize(full)))
                except OSError:
                    left_out.append(full)                      # (a link to nothing)
    return out, left_out


def clashes(index, adds: Iterable[Put]) -> List[Put]:
    """Those whose name is taken by a file already - or by a folder, where a file should go."""
    return [p for p in adds if p.name in index.members and not (p.is_dir and index.members[p.name].is_dir)]


__all__ = ["Cancelled", "Changed", "Edit", "NeedsPassword", "Put", "change", "clashes", "family", "gather", "why_not"]
