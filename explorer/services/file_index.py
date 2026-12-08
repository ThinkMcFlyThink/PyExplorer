"""
file_index - a compact, very fast index of every file under a folder.

This is what makes the Search tab feel like Voidtools' "Everything".

How Everything is fast, and how we copy it in Python
-----------------------------------------------------
Looping over a million files in Python and testing each name takes about a
second - far too slow to search as you type. So the index does NOT keep one
Python object per file. Instead it keeps:

    narrow   ONE big string with every name, one per line:  "a.txt\\nb.jpg\\n..."
             plus where each name starts, and a lower-case copy (for
             case-insensitive search)
    wide     the same for the few names with a character beyond "ÿ" (’, ł, 日...);
             their line in ``narrow`` is left empty. Python stores a whole string
             at the width of its widest character, so one "’" among three million
             names would make ``narrow`` twice as big (four times for an emoji).
    parent   which folder each entry is in (index into ``dirs``)     4 bytes each
    flags    folder? hidden? link? another drive? not a file?         1 byte
    size     bytes                                                    8 bytes
    alloc    bytes it takes on the disk (Linux/macOS; for Disk usage) 8 bytes
    mtime    modification time, whole seconds (1970..2106)            4 bytes
    dirs     the full path of every folder (a normal list), and
    dir_entry  folder id -> the entry that is that folder
    unreadable  folder id -> why it couldn't be read (no permission...)

Searching for "holiday" is then ONE ``str.find`` over the big string - that
runs in C at gigabytes per second. Only the handful of lines that contain a
match are looked at in Python. Wildcards and ``ext:`` become a regular
expression, also run in C over the whole string. Size/date/type filters run
over the compact arrays. A million files take about 60 MB and a name search
takes milliseconds.

Building: ``build_local`` reads the disk (``os.scandir`` + one stat per entry
for size/date). Remote folders (SFTP, SMB...) are read through the app's file
systems with ``build_from_entries``. Both fill a ``Columns``.

Keeping it current: ``FileIndex.patched`` re-reads just the folders that
changed and returns a new index (the old one keeps serving searches until
the new one is swapped in). See services/index_manager.py.

Shared with Disk usage: one reading of the disk serves both. Disk usage builds
its folder tree from an index (services/disk_usage.from_index), and its own
scans are index builds that Search then uses. That is why the index keeps a
few things searching alone wouldn't need: the space each file takes on the
disk, which folders are other drives mounted inside (MOUNT), what is neither
a file nor a folder (SPECIAL), and which folders couldn't be read.

Plain Python - no Qt - so it can be tested and benchmarked on its own.
"""
from __future__ import annotations

import os
import re
import threading
import time
from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from itertools import accumulate
from operator import itemgetter
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

from ..core.fileinfo import FileEntry

DIR, HIDDEN, LINK, MOUNT, SPECIAL = 1, 2, 4, 8, 16     # bits in ``flags``
# LINK     a symlink - or on Windows a junction or a drive mounted in a folder: never entered
# MOUNT    a folder that is another drive mounted here (Linux/macOS: a different st_dev)
# SPECIAL  neither a file nor a folder: a socket, a pipe, a device
FORMAT_VERSION = 6                     # bump when the on-disk layout changes
IS_WINDOWS = os.name == "nt"
_WIN_HIDDEN = 0x2                      # FILE_ATTRIBUTE_HIDDEN
_WIN_LINK_TAGS = (0xA000000C, 0xA0000003)   # IO_REPARSE_TAG_SYMLINK, _MOUNT_POINT (junctions, mounted drives)
HAS_ALLOC = not IS_WINDOWS             # st_blocks: the space a file takes on the disk
_WIDE = re.compile("[^\x00-\xff]")     # a character that makes a string 2-4 bytes per character
_MAX_TIME = 0xFFFFFFFF
_size_of = itemgetter(2)               # the size in a _list_local row


class Cancelled(Exception):
    pass


class BuildStatus:
    """How far a build has got. The building thread updates it; others read it
    to show progress (e.g. Disk usage waiting for a Search that reads the same folder)."""
    __slots__ = ("entries", "folders", "bytes", "current")

    def __init__(self) -> None:
        self.entries = 0             # items read so far (files and folders)
        self.folders = 0
        self.bytes = 0               # size of the files read so far
        self.current = ""            # the folder being read


def seconds(t) -> int:
    """A modification time as the index keeps it: whole seconds, 1970..2106."""
    t = int(t)
    return 0 if t < 0 else t if t <= _MAX_TIME else _MAX_TIME


def _offsets(names: List[str]) -> array:
    """Where each name starts in "\\n".join(names) + "\\n", plus one past the end."""
    def sums():
        return accumulate(map((1).__add__, map(len, names)), initial=0)     # all in C
    try:
        return array("I", sums())          # 4 bytes each: up to 4 GB of names
    except OverflowError:
        return array("q", sums())


class _Lines:
    """Names, one per line, in one string; where each line starts; and a
    lower-case copy with its own offsets."""
    __slots__ = ("text", "starts", "lower", "lstarts")

    def __init__(self, text: str, starts: array) -> None:
        self.text, self.starts = text, starts
        self.lower = text.lower()
        # lower() keeps every character one character long - except "İ" (-> "i̇").
        self.lstarts = starts if "İ" not in text else _offsets(self.lower.split("\n")[:-1])

    @classmethod
    def of(cls, names: List[str]) -> "_Lines":
        return cls("\n".join(names) + "\n" if names else "", _offsets(names))

    def get(self, k: int, lower: bool = False) -> str:
        text, starts = (self.lower, self.lstarts) if lower else (self.text, self.starts)
        return text[starts[k]:starts[k + 1] - 1]

    def all(self) -> List[str]:
        return self.text.split("\n")[:-1]

    def hits(self, pattern: "ScanPattern") -> Iterator[int]:
        """Line numbers whose name matches ``pattern``, in order. The whole string is
        searched in C (``str.find`` or a regex); after a hit we jump to the start of
        the next line, so each name counts once."""
        blob, starts = (self.text, self.starts) if pattern.case_sensitive else (self.lower, self.lstarts)
        check = pattern.check
        pos, last = 0, len(starts) - 1
        if pattern.literal is not None:
            find, needle = blob.find, pattern.literal
            while True:
                hit = find(needle, pos)
                if hit < 0:
                    return
                k = bisect_right(starts, hit) - 1
                nxt = starts[k + 1]
                if check is None or check(blob[starts[k]:nxt - 1]):
                    yield k
                pos = nxt
        search, n = pattern.regex.search, len(blob)
        while pos < n:
            m = search(blob, pos)
            if m is None:
                return
            k = bisect_right(starts, m.start()) - 1
            if k >= last:
                return
            nxt = starts[k + 1]
            if nxt - starts[k] > 1:              # an empty line keeps a wide name's place
                yield k
            pos = nxt


def _pack(a: array) -> Tuple[str, bytes]:
    return a.typecode, a.tobytes()


def _unpack(packed: Tuple[str, bytes]) -> array:
    a = array(packed[0])
    a.frombytes(packed[1])
    return a


class FileIndex:
    """An immutable snapshot of every entry under ``root``. Thread-safe to read."""

    def __init__(self, root: str, sep: str, dirs: List[str], dir_entry: array, narrow: _Lines, wide: _Lines,
                 wide_ids: array, parent: array, flags: bytearray, size: array, mtime: array,
                 built_at: float, alloc: Optional[array] = None, unreadable: Optional[Dict[int, str]] = None
                 ) -> None:
        self.root = root
        self.sep = sep                  # "/" or "\\" (Windows) - how child paths are joined
        self.dirs = dirs                # folder id -> full path (id 0 = root)
        self.dir_entry = dir_entry      # folder id -> the entry that is that folder (-1: the root, or gone)
        self.narrow = narrow            # every name (an empty line for a wide one)
        self.wide = wide                # names with a character beyond "ÿ"...
        self.wide_ids = wide_ids        # ...and their entry ids (ascending)
        self.parent = parent            # entry -> folder id
        self.flags = flags              # entry -> DIR | HIDDEN | LINK | MOUNT | SPECIAL
        self.size = size                # entry -> bytes
        self.alloc = alloc              # entry -> bytes on the disk (None: the system doesn't say)
        self.mtime = mtime              # entry -> whole seconds since 1970
        self.unreadable = unreadable or {}   # folder id -> why it couldn't be read
        self.built_at = built_at
        self.count = len(parent)
        self._hidden_dirs: Optional[bytearray] = None
        self._subtree_cache: Dict[Tuple, Optional[Set[int]]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_columns(cls, cols: "Columns", sep: str, built_at: float) -> "FileIndex":
        names = cols.names
        text = "\n".join(names) + "\n" if names else ""
        starts = _offsets(names)
        wide_ids, wide = array("I"), []
        if not text.isascii():
            m = _WIDE.search(text)
            while m:
                k = bisect_right(starts, m.start()) - 1
                wide_ids.append(k)
                m = _WIDE.search(text, starts[k + 1])
            if wide_ids:
                names = list(names)
                wide = [names[k] for k in wide_ids]
                for k in wide_ids:
                    names[k] = ""
                text = "\n".join(names) + "\n"
                starts = _offsets(names)
        return cls(cols.root, sep, cols.dirs, cols.dir_entry, _Lines(text, starts), _Lines.of(wide), wide_ids,
                   cols.parent, cols.flags, cols.size, cols.mtime, built_at, cols.alloc, cols.unreadable)

    # -- reading entries ---------------------------------------------------------
    def name(self, i: int, lower: bool = False) -> str:
        lines = self.narrow
        text, starts = (lines.lower, lines.lstarts) if lower else (lines.text, lines.starts)
        a, b = starts[i], starts[i + 1]
        if b - a > 1:
            return text[a:b - 1]
        k = bisect_left(self.wide_ids, i)              # names are never empty: it's a wide one
        return self.wide.get(k, lower) if k < len(self.wide_ids) and self.wide_ids[k] == i else ""

    def names(self) -> List[str]:
        """Every name, in entry order."""
        out = self.narrow.all()
        for k, name in zip(self.wide_ids, self.wide.all()):
            out[k] = name
        return out

    def path(self, i: int) -> str:
        folder = self.dirs[self.parent[i]]
        return folder + self.name(i) if folder.endswith(self.sep) else folder + self.sep + self.name(i)

    def entry(self, i: int) -> FileEntry:
        name = self.name(i)
        folder = self.dirs[self.parent[i]]
        path = folder + name if folder.endswith(self.sep) else folder + self.sep + name
        f = self.flags[i]
        return FileEntry(name, path, folder, bool(f & DIR), self.size[i], self.mtime[i],
                         is_link=bool(f & LINK), hidden=self.is_hidden(i))

    def is_hidden(self, i: int) -> bool:
        """Hidden itself, or inside a hidden folder (e.g. anything in ~/.cache)."""
        return bool(self.flags[i] & HIDDEN) or bool(self.hidden_dirs()[self.parent[i]])

    def hidden_dirs(self) -> bytearray:
        """folder id -> 1 if that folder is hidden or inside a hidden folder."""
        if self._hidden_dirs is None:
            hidden = bytearray(len(self.dirs))
            flags, parent = self.flags, self.parent
            for d, i in enumerate(self.dir_entry):     # ids grow downwards: parents come first
                if i >= 0 and (flags[i] & HIDDEN or hidden[parent[i]]):
                    hidden[d] = 1
            self._hidden_dirs = hidden
        return self._hidden_dirs

    def folder_id(self, path: str) -> Optional[int]:
        """The folder id of ``path``; None if this index doesn't hold that folder's contents
        (outside it, never entered - a link, a skipped folder - or gone since)."""
        def live(d: int) -> bool:          # (a folder removed and made again can have an old, dead id too)
            return d == 0 or self.dir_entry[d] >= 0

        bare = path.rstrip("/\\") or path
        for candidate in dict.fromkeys((path, bare, bare + self.sep)):
            d = -1
            while True:
                try:
                    d = self.dirs.index(candidate, d + 1)     # in C: the usual case
                except ValueError:
                    break
                if live(d):
                    return d
        if IS_WINDOWS:
            want = os.path.normcase(bare)                     # Windows: c:\users == C:\Users
            for d, p in enumerate(self.dirs):
                if os.path.normcase(p.rstrip("/\\") or p) == want and live(d):
                    return d
        return None

    # -- which folders a search may look in --------------------------------------
    def folders_under(self, location: str, exclude_names: Sequence[str] = ()) -> Optional[Set[int]]:
        """Folder ids inside ``location`` (including it), minus any folder whose
        name is in ``exclude_names`` and everything below those. ``None`` means
        "all folders" (cheapest: no check needed)."""
        key = (location, tuple(sorted(exclude_names)))
        with self._lock:
            if key in self._subtree_cache:
                return self._subtree_cache[key]
        whole = _same_path(location, self.root)
        if whole and not exclude_names:
            result = None
        else:
            sep = self.sep
            base = location.rstrip("/\\")
            prefix = base + sep
            excluded = {n.lower() for n in exclude_names}
            result = set()
            for d, folder in enumerate(self.dirs):
                if not whole and folder != base and folder != location and not folder.startswith(prefix):
                    continue
                if excluded:
                    rel = folder[len(base):] if not whole else folder[len(self.root.rstrip('/\\')):]
                    if any(part.lower() in excluded for part in rel.split(sep) if part):
                        continue
                result.add(d)
        with self._lock:
            if len(self._subtree_cache) > 32:
                self._subtree_cache.clear()
            self._subtree_cache[key] = result
        return result

    # -- the fast name scan --------------------------------------------------------
    def scan(self, pattern: "ScanPattern", chunk: int = 20000) -> Iterator[List[int]]:
        """Entry ids whose name matches ``pattern``, delivered in chunks - so the
        caller can stop early (e.g. after enough results) and a one-letter search
        doesn't have to collect two million hits first."""
        out: List[int] = []
        for k in self.narrow.hits(pattern):
            out.append(k)
            if len(out) >= chunk:
                yield out
                out = []
        ids = self.wide_ids
        out.extend(ids[k] for k in self.wide.hits(pattern))
        if out:
            yield out

    def test(self, pattern: "ScanPattern", ids: Iterable[int]) -> List[int]:
        """Keep the ids whose name matches ``pattern`` (to combine several patterns)."""
        test, lower, name = pattern.test, not pattern.case_sensitive, self.name
        return [i for i in ids if test(name(i, lower))]

    # -- keeping it current ------------------------------------------------------------
    def patched(self, changed_folders: Iterable[str], skip: Iterable[str] = (), now: float = 0.0,
                lister: Optional[Callable] = None) -> "FileIndex":
        """A copy with ``changed_folders`` re-read from disk: their direct
        contents are replaced; NEW sub-folders are read completely; REMOVED
        sub-folders disappear with everything inside them; unchanged
        sub-folders keep their (already indexed) contents."""
        lister = lister or _list_local
        skip = {os.path.normcase(s) for s in skip}
        dir_index = {p: d for d, p in enumerate(self.dirs)}
        entry_of, parent = self.dir_entry, self.parent
        children: Dict[int, List[int]] = defaultdict(list)          # folder id -> sub-folder ids
        for d, i in enumerate(entry_of):
            if i >= 0:
                children[parent[i]].append(d)

        def subtree(d: int) -> List[int]:
            out, todo = [], [d]
            while todo:
                d = todo.pop()
                out.append(d)
                todo.extend(children.get(d, ()))
            return out

        drop: Set[int] = set()              # folders whose entries go (re-listed, or removed)
        failed: Dict[int, str] = {}         # folders that are there but can't be read now
        listings = []
        for folder in set(changed_folders):
            d = dir_index.get(folder)
            if d is None:
                continue                                              # not in this index
            try:
                listing = lister(folder)
            except OSError as exc:
                drop.update(subtree(d))                               # the folder itself is gone...
                if not isinstance(exc, FileNotFoundError):
                    failed[d] = exc.strerror or str(exc)              # ...or no longer readable
                continue
            drop.add(d)
            present = {item[0] for item in listing if item[1] & DIR and not item[1] & LINK}
            for sub in children.get(d, ()):
                if self.name(entry_of[sub]) not in present:           # removed: drop all below it
                    drop.update(subtree(sub))
            listings.append((d, listing))

        # Copy what stays (folder ids stay the same: ``dirs`` is shared, folders gone keep their slot).
        keep = [i for i in range(self.count) if parent[i] not in drop]
        names = self.names()
        cols = Columns(self.root)
        cols.dirs = list(self.dirs)
        cols.names = [names[i] for i in keep]
        cols.parent = array("I", [parent[i] for i in keep])
        cols.flags = bytearray(self.flags[i] for i in keep)
        cols.size = array("q", [self.size[i] for i in keep])
        cols.alloc = None if self.alloc is None else array("q", [self.alloc[i] for i in keep])
        cols.mtime = array("I", [self.mtime[i] for i in keep])
        cols.dir_entry = array("i", [-1]) * len(self.dirs)
        for d, i in enumerate(entry_of):
            if i >= 0 and parent[i] not in drop:
                cols.dir_entry[d] = bisect_left(keep, i)
        cols.unreadable = {d: why for d, why in self.unreadable.items() if d not in drop}
        cols.unreadable.update(failed)
        # Then the re-read folders' contents.
        listed = {d for d, _ in listings}
        fresh: List[Tuple[int, str]] = []                             # (folder id, path) to read completely
        for d, listing in listings:
            folder = self.dirs[d]
            base = folder if folder.endswith(self.sep) else folder + self.sep
            for name, fl, sz, mt, al, _dev in listing:
                sub = -1
                if fl & DIR and not fl & LINK:
                    child = base + name
                    sub = dir_index.get(child, -1)
                    if sub >= 0 and (entry_of[sub] >= 0 or sub in listed):
                        pass                                          # known: its contents are kept
                    elif os.path.normcase(child) in skip:
                        sub = -1                                      # listed, not entered (as build_local)
                    else:                                             # new, or removed earlier and made again
                        if sub < 0:
                            sub = cols.add_folder(child)
                        fresh.append((sub, child))
                cols.add(name, d, fl, sz, mt, sub, al)
        for sub, path in fresh:
            cols.graft(build_local(path, skip=skip), sub)
        return cols.index(self.sep, now or time.time())

    # -- saving --------------------------------------------------------------------------
    def to_state(self) -> dict:
        return {"version": FORMAT_VERSION, "root": self.root, "sep": self.sep, "dirs": self.dirs,
                "dir_entry": _pack(self.dir_entry), "names": self.narrow.text, "starts": _pack(self.narrow.starts),
                "wide": self.wide.text, "wide_starts": _pack(self.wide.starts), "wide_ids": _pack(self.wide_ids),
                "parent": _pack(self.parent), "flags": bytes(self.flags), "size": _pack(self.size),
                "alloc": None if self.alloc is None else _pack(self.alloc), "unreadable": dict(self.unreadable),
                "mtime": _pack(self.mtime), "built_at": self.built_at}

    @classmethod
    def from_state(cls, state: dict) -> "FileIndex":
        if state.get("version") != FORMAT_VERSION:
            raise ValueError("old index format")
        alloc = state.get("alloc")
        return cls(state["root"], state["sep"], state["dirs"], _unpack(state["dir_entry"]),
                   _Lines(state["names"], _unpack(state["starts"])),
                   _Lines(state["wide"], _unpack(state["wide_starts"])), _unpack(state["wide_ids"]),
                   _unpack(state["parent"]), bytearray(state["flags"]), _unpack(state["size"]),
                   _unpack(state["mtime"]), state["built_at"], None if alloc is None else _unpack(alloc),
                   state.get("unreadable") or {})


class Columns:
    """An index being built: one list or array per field (see FileIndex)."""

    def __init__(self, root: str, alloc: bool = False) -> None:
        self.root = root
        self.dirs: List[str] = [root]
        self.dir_entry = array("i", [-1])
        self.names: List[str] = []
        self.parent = array("I")
        self.flags = bytearray()
        self.size = array("q")
        self.alloc: Optional[array] = array("q") if alloc else None
        self.mtime = array("I")
        self.unreadable: Dict[int, str] = {}

    def add_folder(self, path: str) -> int:
        """A new folder id for ``path`` (its entry is added with ``add``)."""
        self.dirs.append(path)
        self.dir_entry.append(-1)
        return len(self.dirs) - 1

    def add(self, name: str, parent: int, flags: int, size: int, mtime: int, folder: int = -1,
            alloc: int = 0) -> None:
        """One entry in the folder ``parent``. ``folder``: its folder id, if it is one."""
        if folder >= 0:
            self.dir_entry[folder] = len(self.names)
        self.names.append(name)
        self.parent.append(parent)
        self.flags.append(flags)
        self.size.append(size)
        if self.alloc is not None:
            self.alloc.append(alloc)
        self.mtime.append(mtime)

    def graft(self, part: FileIndex, folder: int) -> None:
        """Add everything in ``part`` (an index of the folder ``folder``) below that folder."""
        remap = [folder] + [self.add_folder(p) for p in part.dirs[1:]]       # part's folder 0 is ``folder``
        folder_of = {i: d for d, i in enumerate(part.dir_entry) if i >= 0}
        alloc = part.alloc
        for j, name in enumerate(part.names()):
            d = folder_of.get(j)
            self.add(name, remap[part.parent[j]], part.flags[j], part.size[j], part.mtime[j],
                     -1 if d is None else remap[d], 0 if alloc is None else alloc[j])
        for d, why in part.unreadable.items():
            self.unreadable[remap[d]] = why

    def index(self, sep: str, built_at: float) -> FileIndex:
        return FileIndex.from_columns(self, sep, built_at)


def _same_path(a: str, b: str) -> bool:
    return a.rstrip("/\\") == b.rstrip("/\\") or a == b


# ---------------------------------------------------------------------------
# Name patterns for the fast scan
# ---------------------------------------------------------------------------
class ScanPattern:
    """Something every matching NAME must contain - run over the whole name
    string at once. Either a plain ``literal`` (fastest) or a ``regex``."""

    def __init__(self, literal: Optional[str] = None, regex: Optional["re.Pattern"] = None,
                 case_sensitive: bool = False, check: Optional[Callable[[str], object]] = None) -> None:
        self.literal = literal          # fast scan for this text...
        self.regex = regex              # ...or for this regex (when there is no literal part)
        self.case_sensitive = case_sensitive
        self.check = check              # optional exact test of a candidate name (e.g. a wildcard)

    def test(self, name: str) -> bool:
        if self.literal is not None:
            return self.literal in name and (self.check is None or bool(self.check(name)))
        return self.regex.search(name) is not None

    @property
    def weight(self) -> int:
        """Rough selectivity: longer literals match fewer names (scan those first)."""
        return len(self.literal) * 10 if self.literal is not None else 5

    def __repr__(self) -> str:
        return f"ScanPattern({self.literal!r})" if self.literal is not None else f"ScanPattern(/{self.regex.pattern}/)"


def pattern_for(kind: str, value: str, case_sensitive: bool) -> ScanPattern:
    """Turn a query term (see core/query.scan_terms) into a ScanPattern.

    "literal"  plain text                       -> find it anywhere in the name
    "wildcard" e.g. "*.jpg", "IMG_????.*"       -> scan for its longest plain part,
                                                   then check the whole name
    "ext"      "jpg;png"                        -> scan for ".jpg"/".png", check the ending
    "regex"    a regular expression             -> run over all names at once
    """
    flags = re.MULTILINE | (0 if case_sensitive else re.IGNORECASE)
    if kind == "literal":
        return ScanPattern(literal=value if case_sensitive else value.lower(), case_sensitive=case_sensitive)
    if kind == "wildcard":
        rx = re.compile(wildcard_regex(value), flags)
        pieces = [p for p in re.split(r"[*?]", value) if p]
        longest = max(pieces, key=len) if pieces else ""
        if longest:
            return ScanPattern(literal=longest if case_sensitive else longest.lower(),
                               case_sensitive=case_sensitive, check=rx.search)
        return ScanPattern(regex=rx, case_sensitive=case_sensitive)
    if kind == "ext":
        exts = [x for x in value.split(";") if x]
        ends = tuple("." + (x if case_sensitive else x.lower()) for x in exts)
        if len(exts) == 1:
            return ScanPattern(literal=ends[0], case_sensitive=case_sensitive,
                               check=lambda name, ends=ends: name.endswith(ends))
        rx = re.compile(r"\.(?:%s)$" % "|".join(re.escape(x) for x in exts), flags)
        return ScanPattern(regex=rx, case_sensitive=case_sensitive)
    if kind == "alternatives":                     # "jpg|png" - each part may hold wildcards
        parts = []
        for alt in (a for a in value.split("|") if a):
            parts.append(wildcard_regex(alt) if ("*" in alt or "?" in alt) else re.escape(alt))
        return ScanPattern(regex=re.compile("|".join(f"(?:{p})" for p in parts), flags),
                           case_sensitive=case_sensitive)
    return ScanPattern(regex=re.compile(value, flags), case_sensitive=case_sensitive)


def wildcard_regex(pattern: str) -> str:
    """"*.jpg" -> a regex for a WHOLE name (one line of the name string)."""
    out = []
    for ch in pattern:
        if ch == "*":
            out.append("[^\\n]*")
        elif ch == "?":
            out.append("[^\\n]")
        else:
            out.append(re.escape(ch))
    return "^" + "".join(out) + "$"


# ---------------------------------------------------------------------------
# Building an index from disk
# ---------------------------------------------------------------------------
def _device(folder: str) -> int:
    """The drive (st_dev) a folder is on; -1 if unknown - and always on Windows, where
    os.scandir doesn't say and a drive mounted in a folder is a reparse point instead."""
    if IS_WINDOWS:
        return -1
    try:
        return os.stat(folder).st_dev
    except OSError:
        return -1


def _list_local(folder: str, dev: Optional[int] = None) -> List[Tuple[str, int, int, int, int, int]]:
    """[(name, flags, size, mtime, bytes on disk, device)] of one folder (raises OSError
    if unreadable). ``dev``: the folder's own drive (looked up if not given), to spot
    other drives mounted in it. Kept tight on purpose: it runs once per file on the whole disk."""
    if dev is None:
        dev = _device(folder)
    out = []
    append = out.append
    with os.scandir(folder) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = st.st_mode & 0o170000
            name = e.name
            alloc = 0
            if mode == 0o100000:                                 # a file
                f = 0
                if HAS_ALLOC:
                    alloc = st.st_blocks * 512
            elif mode == 0o040000:                               # folder
                f = DIR
                if IS_WINDOWS:
                    if getattr(st, "st_reparse_tag", 0) in _WIN_LINK_TAGS:
                        f = DIR | LINK                           # a junction, or a drive mounted here
                elif dev >= 0 and st.st_dev != dev:
                    f = DIR | MOUNT                              # another drive mounted here
            elif mode == 0o120000:                               # symlink: to a folder counts as a folder
                try:
                    f = LINK | (DIR if e.is_dir() else 0)
                except OSError:
                    f = LINK
            else:
                f = SPECIAL                                      # a socket, a pipe, a device
            if name[0] == "." or (IS_WINDOWS and getattr(st, "st_file_attributes", 0) & _WIN_HIDDEN):
                f |= HIDDEN
            mt = int(st.st_mtime)
            append((name, f, 0 if f & DIR else st.st_size, mt if 0 <= mt <= _MAX_TIME else seconds(mt),
                    alloc, st.st_dev))
    return out


def build_local(root: str, skip: Iterable[str] = (), workers: int = 1, token=None,
                progress: Optional[Callable[[BuildStatus], None]] = None, now: float = 0.0,
                status: Optional[BuildStatus] = None) -> FileIndex:
    """Read everything under ``root`` from the local disk (blocking; run in a
    worker thread). ``skip``: folders not to enter (e.g. /proc, network mounts).
    One thread is fastest on local disks: the work is Python-bound, and more
    threads only take turns (measured: 1 thread 113k entries/s, 4 threads 36k/s).
    ``status`` is kept up to date, and ``progress(status)`` is called a few times a
    second. Raises Cancelled."""
    sep = "\\" if IS_WINDOWS else "/"
    skip_set = {os.path.normcase(s) for s in skip}
    cols = Columns(root, alloc=HAS_ALLOC)
    status = status if status is not None else BuildStatus()
    dirs, names, dir_entry, add_folder, unreadable = cols.dirs, cols.names, cols.dir_entry, cols.add_folder, \
        cols.unreadable
    devices = [_device(root)]                    # folder id -> its drive (to spot drives mounted inside)
    # Columns.add, inlined: this loop runs once per file on the whole disk.
    appends = (names.append, cols.parent.append, cols.flags.append, cols.size.append, cols.mtime.append,
               cols.alloc.append if cols.alloc is not None else None, devices.append)
    pending = deque([0])
    busy = [0]
    cond = threading.Condition()
    lock = threading.Lock()
    last_report = [0, time.monotonic()]

    def work() -> None:
        while True:
            with cond:
                while not pending and busy[0] and not (token is not None and token.cancelled):
                    cond.wait(0.05)
                if (token is not None and token.cancelled) or (not pending and not busy[0]):
                    cond.notify_all()
                    return
                d = pending.popleft()
                busy[0] += 1
            folder = dirs[d]
            why = ""
            try:
                listing = _list_local(folder, devices[d])
            except OSError as exc:
                listing, why = [], exc.strerror or str(exc) or "can't be read"
            with lock:
                if why:
                    unreadable[d] = why
                base = folder if folder.endswith(sep) else folder + sep
                new_dirs = []
                add_name, add_parent, add_flags, add_size, add_mtime, add_alloc, add_device = appends
                for name, fl, sz, mt, al, dv in listing:
                    if fl & DIR and not fl & LINK:
                        child = base + name
                        if os.path.normcase(child) not in skip_set:    # skipped ones stay listed, unentered
                            sub = add_folder(child)
                            add_device(dv)
                            dir_entry[sub] = len(names)
                            new_dirs.append(sub)
                    add_name(name)
                    add_parent(d)
                    add_flags(fl)
                    add_size(sz)
                    add_mtime(mt)
                    if add_alloc is not None:
                        add_alloc(al)
                count = len(names)
                status.entries = count
                status.folders += len(new_dirs)
                status.bytes += sum(map(_size_of, listing))
                status.current = folder
            if progress is not None and (count - last_report[0] >= 20000 or
                                         time.monotonic() - last_report[1] >= 0.25):
                last_report[0], last_report[1] = count, time.monotonic()
                progress(status)
            with cond:
                pending.extend(new_dirs)
                busy[0] -= 1
                cond.notify_all()

    threads = [threading.Thread(target=work, name=f"px-index-{k}", daemon=True) for k in range(max(1, workers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if token is not None and token.cancelled:
        raise Cancelled()
    return cols.index(sep, now or time.time())


def build_from_entries(root: str, sep: str, walk: Callable[[Callable[[List[FileEntry]], None]], None],
                       now: float = 0.0) -> FileIndex:
    """Build an index from the app's own folder walker (for SFTP/SMB/FTP...).
    ``walk(emit)`` must call ``emit(batch_of_FileEntry)`` for everything below ``root``."""
    rows: List[FileEntry] = []
    lock = threading.Lock()

    def emit(batch: List[FileEntry]) -> None:
        with lock:
            rows.extend(batch)

    walk(emit)
    cols = Columns(root)
    ids = {root: 0, root.rstrip("/\\"): 0}
    # Folder ids parents first (shallowest first): a parallel walk can deliver a folder after its contents.
    for e in sorted((e for e in rows if e.is_dir), key=lambda e: e.path.count(sep)):
        if e.path not in ids:
            ids[e.path] = cols.add_folder(e.path)
    for e in rows:
        p = ids.get(e.parent)
        if p is None:
            p = ids.get(e.parent.rstrip("/\\"), 0)
        f = (DIR if e.is_dir else 0) | (LINK if e.is_link else 0) | (HIDDEN if e.hidden or e.name.startswith(".") else 0)
        cols.add(e.name, p, f, 0 if e.is_dir else max(0, int(e.size or 0)), seconds(e.mtime or 0),
                 ids.get(e.path, -1) if e.is_dir else -1)
    return cols.index(sep, now or time.time())
