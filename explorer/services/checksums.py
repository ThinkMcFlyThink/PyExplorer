"""
Checksum files: a list of every file in a folder with its checksum, to see later - or on another computer - whether
they are all still there and still the same. No Qt.

    gather(fs, paths) -> Files             what there is to read: the files in folders, or files one by one
    work_out(fs, rows, algorithm, ...)     each Row gets its digest (several at a time, as the disk likes it)
    write_list(path, rows, algorithm)      "photos.sha256": the format of sha256sum and md5sum, which can check it too
    read_list(path) -> Listed              that format, BSD's ("SHA256 (a.txt) = ...") and .sfv
    verify(fs, files, ...)                 each file in the list: is it still the same?
    not_listed(fs, path, files, ...)       what is there and isn't in the list
    is_list(name)                          "x.sha256", "SHA256SUMS", "md5sums.txt"...

A list may come from anywhere. The names in it are only looked up below the folder the list is in, and only ordinary
files are read (a name like /dev/zero would never end).
"""
from __future__ import annotations

import hashlib
import os
import re
import stat as stat_mod
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ..core.formatting import reason
from ..core.paths import is_inside
from ..core.tasks import Cancelled
from .disk_kind import AT_ONCE, SERVER, disk_of
from .hashing import read_into
from .walker import parallel_walk


class Algorithm(NamedTuple):
    name: str
    ext: str
    digits: int


ALGORITHMS: Dict[str, Algorithm] = {
    "sha256": Algorithm("SHA-256", ".sha256", 64), "md5": Algorithm("MD5", ".md5", 32), "sha1": Algorithm("SHA-1", ".sha1", 40),
    "sha512": Algorithm("SHA-512", ".sha512", 128), "blake2b": Algorithm("BLAKE2b", ".b2", 128),
    "sha384": Algorithm("SHA-384", ".sha384", 96), "sha224": Algorithm("SHA-224", ".sha224", 56),
    "crc32": Algorithm("CRC-32", ".sfv", 8),
}
OFFERED = ("sha256", "md5", "sha1", "sha512", "blake2b")                  # to make a list with; the others are only read
_BY_EXT = {a.ext: key for key, a in ALGORITHMS.items()} | {".sha2": "sha256", ".b2sum": "blake2b", ".blake2b": "blake2b"}
_LIST_NAME = re.compile(r"^(?:.*[-_.])?(md5|sha1|sha224|sha256|sha384|sha512|b2|blake2b?)(?:sums?|-?checksums?)?(?:\.txt)?$", re.IGNORECASE)
_HASH = re.compile(r"^[0-9a-fA-F]{8,128}$")
_LINE = re.compile(r"^(\\?)([0-9a-fA-F]{32,128}) [ *](.+)$")
_BSD = re.compile(r"^(\\?)([A-Za-z0-9-]+) ?\((.+)\) ?= ?([0-9a-fA-F]{8,128})$")
MAX_LIST = 200 * 1024 * 1024                                              # bytes: nobody's list is longer

WAITING, READING, DONE, SAME, CHANGED, MISSING, UNREAD, EXTRA, OUTSIDE = \
    "waiting", "reading", "done", "same", "changed", "missing", "unread", "extra", "outside"
BAD = {CHANGED, MISSING, UNREAD, OUTSIDE}


class Row:
    __slots__ = ("name", "path", "size", "digest", "wanted", "state", "error")

    def __init__(self, name: str, path: str, size: int = 0, wanted: str = "", state: str = WAITING) -> None:
        self.name = name                        # as in the list: "2024/a.jpg"
        self.path, self.size = path, size
        self.digest = ""                        # what it is now...
        self.wanted = wanted                    # ...and what the list says
        self.state, self.error = state, ""


@dataclass
class Files:
    base: str                                   # the folder the names are relative to
    rows: List[Row] = field(default_factory=list)
    links: int = 0                              # links aren't read: what they lead to is somewhere else


@dataclass
class Listed:
    algorithm: str
    entries: List[Tuple[str, str]] = field(default_factory=list)          # (digest, name)
    odd: int = 0                                # lines that make no sense


class _Crc:
    def __init__(self) -> None:
        self._value = 0

    def update(self, data) -> None:
        self._value = zlib.crc32(data, self._value)

    def hexdigest(self) -> str:
        return f"{self._value & 0xffffffff:08x}"


def hasher(algorithm: str):
    if algorithm == "crc32":
        return _Crc()
    try:
        return hashlib.new(algorithm, usedforsecurity=False)
    except TypeError:                           # (Python before 3.9)
        return hashlib.new(algorithm)


def is_list(name: str) -> bool:
    low = name.lower()
    return os.path.splitext(low)[1] in _BY_EXT or bool(_LIST_NAME.match(low)) or low in ("checksums.txt", "checksum.txt")


def algorithm_for(digits: int) -> str:
    """Which one makes checksums this long: the usual one, where two do."""
    return next((key for key, a in ALGORITHMS.items() if a.digits == digits), "")


# ======================================================================
# What there is to read
# ======================================================================
def gather(fs, paths: Sequence[str], token, hidden: bool = True, progress: Callable[[int], None] = lambda n: None) -> Files:
    """All files in ``paths`` (folders with everything in them), in the order people would list them."""
    from ..core.sorting import in_steps, natural_key
    single = len(paths) == 1 and fs.is_dir(paths[0])
    base = paths[0] if single else fs.parent(paths[0]) or paths[0]
    out, seen = Files(base), [0]
    prefix = base.rstrip("/\\") if base.rstrip("/\\") else base

    def add(e) -> None:
        if e.is_link:
            out.links += 1
        elif not e.is_dir and (hidden or not e.hidden):
            name = e.path[len(prefix):].lstrip("/\\")
            out.rows.append(Row(name.replace("\\", "/") if os.sep == "\\" and fs.is_local else name, e.path, e.size))

    def emit(batch) -> None:
        for e in batch:
            add(e)
        seen[0] += len(batch)
        progress(seen[0])

    for path in paths:
        if fs.is_dir(path):
            parallel_walk(fs, path, token, emit, skip=())
            token.check()
        else:
            add(fs.stat(path))
    out.rows = in_steps(out.rows, lambda r: [natural_key(part) for part in r.name.split("/")], token.check)[1]
    return out


def work_out(fs, rows: Iterable[Row], algorithm: str, token, pause=None, read: Callable[[int], None] = lambda n: None,
             settle: Callable[[Row], None] = lambda row: None) -> None:
    """The digest of every row. ``read(bytes)`` as it goes on, ``settle(row)`` when one is done - both from several
    threads. A file that can't be read gets the state UNREAD and the reason. Raises Cancelled."""
    rows = list(rows)
    if not rows:
        return
    kind = disk_of(os.path.dirname(rows[0].path)).kind if fs.is_local else SERVER
    at_once = min(max(1, AT_ONCE[kind]), os.cpu_count() or 1)

    def one(row: Row) -> None:
        token.check()
        row.state = READING
        try:
            if fs.is_local and not stat_mod.S_ISREG(os.stat(row.path).st_mode):
                raise OSError("It isn't an ordinary file")
            h = hasher(algorithm)
            read_into(h, row.path, token, read, pause, fs.open_read)
            row.digest, row.state = h.hexdigest(), DONE
        except Cancelled:
            row.state = WAITING
            raise
        except OSError as exc:
            row.state, row.error = UNREAD, reason(exc)
        settle(row)

    left = iter(rows)                            # (each thread takes the next one from it)

    def some() -> None:
        try:
            for row in left:
                one(row)
        except BaseException:
            for row in left:                     # (nobody goes on)
                pass
            raise

    with ThreadPoolExecutor(at_once, thread_name_prefix="px-checksum") as pool:
        for future in [pool.submit(some) for _ in range(min(at_once, len(rows)))]:
            future.result()


# ======================================================================
# The list
# ======================================================================
def _escape(name: str) -> Tuple[str, str]:
    """As sha256sum does it: a line break in a name is written "\\n", and the line starts with a backslash."""
    if "\\" not in name and "\n" not in name and "\r" not in name:
        return "", name
    return "\\", name.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def _unescape(name: str) -> str:
    return re.sub(r"\\([\\nr])", lambda m: {"\\": "\\", "n": "\n", "r": "\r"}[m.group(1)], name)


def list_text(rows: Iterable[Row]) -> str:
    out = []
    for r in rows:
        if r.digest:
            mark, name = _escape(r.name)
            out.append(f"{mark}{r.digest}  {name}\n")
    return "".join(out)


def write_list(path: str, rows: Iterable[Row]) -> str:
    """Written beside it first, then put in place: an old list isn't lost if this goes wrong."""
    data = list_text(rows).encode("utf-8", "surrogateescape")
    temporary = f"{path}.{os.getpid():x}.part"
    try:
        with open(temporary, "xb") as fh:
            fh.write(data)
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path


def parse_list(text: str, name: str = "") -> Listed:
    """ValueError if there is no checksum in it."""
    low = os.path.basename(name).lower()
    said = _BY_EXT.get(os.path.splitext(low)[1], "")
    m = _LIST_NAME.match(low)
    if not said and m:
        said = {"b2": "blake2b", "blake2": "blake2b"}.get(m.group(1), m.group(1))
    out = Listed(said)
    found: Dict[str, int] = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.rstrip("\r")
        if not line.strip() or line.lstrip().startswith((";", "#")):
            continue
        m = _LINE.match(line)
        if m:
            digest, file = m.group(2), _unescape(m.group(3)) if m.group(1) else m.group(3)
        else:
            m = _BSD.match(line)
            if m:
                digest, file = m.group(4), _unescape(m.group(3)) if m.group(1) else m.group(3)
                key = m.group(2).lower().replace("-", "").replace("blake2b512", "blake2b")
                if key in ALGORITHMS:
                    out.algorithm = key
            elif said == "crc32" and _HASH.match(line.rsplit(None, 1)[-1]) and len(line.rsplit(None, 1)) == 2:
                file, digest = line.rsplit(None, 1)
            elif _HASH.match(line.strip()) and name:                       # (only the checksum: "x.iso.sha256")
                digest, file = line.strip(), os.path.splitext(os.path.basename(name))[0]
            else:
                out.odd += 1
                continue
        key = algorithm_for(len(digest))
        if not key:
            out.odd += 1
            continue
        found[key] = found.get(key, 0) + 1
        out.entries.append((digest.lower(), file))
    if not out.entries:
        raise ValueError("There are no checksums in it")
    usual = max(found, key=lambda k: found[k])
    if not out.algorithm or ALGORITHMS[out.algorithm].digits != ALGORITHMS[usual].digits:
        out.algorithm = usual                                             # (the length tells, whatever the name says)
    digits = ALGORITHMS[out.algorithm].digits
    out.odd += sum(1 for d, _n in out.entries if len(d) != digits)
    out.entries = [e for e in out.entries if len(e[0]) == digits]
    return out


def read_list(fs, path: str) -> Listed:
    with fs.open_read(path) as fh:
        data = fh.read(MAX_LIST + 1)
    if len(data) > MAX_LIST:
        raise ValueError("It is too long to be a list of checksums")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        text = data.decode("utf-8-sig", "surrogateescape")
    return parse_list(text, fs.basename(path))


# ======================================================================
# Checking one
# ======================================================================
def rows_of(fs, path: str, listed: Listed, outside: bool = False) -> Files:
    """The files a list is about: where each is, and those that aren't there. ``outside``: also those that aren't
    below the folder the list is in - you said so. (On Windows, only asking for a file on somebody's server tells it
    who you are.)"""
    base = fs.parent(path) or path
    out = Files(base)
    for digest, name in listed.entries:
        parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")] if "\\" in name and \
            (os.sep == "\\" or "/" not in name and not fs.exists(fs.join(base, name))) else [p for p in name.split("/") if p not in ("", ".")]
        row = Row(name, base, wanted=digest)
        out.rows.append(row)
        absolute = name.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", name) is not None
        if absolute and fs.is_local:
            row.path = os.path.normpath(name)
        elif ".." in parts and not (outside and fs.is_local):
            row.state, row.error = OUTSIDE, "It is outside the folder the list is in"
            continue
        else:
            for part in parts:
                row.path = fs.join(row.path, part)
            row.path = fs.normalize(row.path)
        if absolute and not (fs.is_local and (outside or is_inside(row.path, base))):
            row.state, row.error = OUTSIDE, "It is outside the folder the list is in"
            continue
        try:
            e = fs.stat(row.path)
            if e.is_dir:
                raise OSError
            row.size = e.size
        except OSError:
            row.state = MISSING
    return out


def verify(fs, files: Files, algorithm: str, token, pause=None, read: Callable[[int], None] = lambda n: None) -> None:
    """Every row that is there is read and compared."""
    def settle(row: Row) -> None:
        if row.state == DONE:
            row.state = SAME if row.digest == row.wanted else CHANGED

    work_out(fs, [r for r in files.rows if r.state == WAITING], algorithm, token, pause, read, settle)


def not_listed(fs, path: str, files: Files, token) -> List[Row]:
    """What is in the folder, but not in its list: added since then."""
    known = {r.path for r in files.rows} | {path}
    folders_named = any("/" in r.name or "\\" in r.name for r in files.rows)
    if folders_named:
        there = gather(fs, [files.base], token).rows
    else:                                                                  # (a list of one folder's files: not of what is below)
        there = [Row(e.name, e.path, e.size) for e in fs.list_dir(files.base) if not e.is_dir and not e.is_link]
    out = [r for r in there if r.path not in known and not is_list(r.name.rpartition("/")[2])]
    for r in out:
        r.state = EXTRA
    return out


class Meter:
    """Bytes read so far, counted by several threads."""

    def __init__(self) -> None:
        self.done = 0
        self._lock = threading.Lock()

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n


def default_name(fs, paths: Sequence[str], files: Files, algorithm: str) -> str:
    """Where the list goes: into the folder it is about, so that it goes along with it."""
    ext = ALGORITHMS[algorithm].ext
    if len(paths) == 1:
        name = fs.basename(paths[0]) or "checksums"
        return fs.join(files.base, name + ext)
    return fs.join(files.base, (fs.basename(files.base) or "checksums") + ext)


def same_checksum(text: str) -> Optional[str]:
    """What somebody pasted to compare with, tidied ("SHA256: AB 12 ..." -> "ab12..."); None: it is no checksum."""
    for word in re.split(r"[\s:=*]+", text.strip()):
        if _HASH.match(word) and algorithm_for(len(word)):
            return word.lower()
    joined = re.sub(r"[\s:]", "", text).lower()
    return joined if _HASH.match(joined) and algorithm_for(len(joined)) else None
