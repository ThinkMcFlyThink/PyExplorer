"""
file_index - a compact, very fast index of every file under a folder.

This is what makes the Search tab feel like Voidtools' "Everything".

How Everything is fast, and how we copy it in Python
-----------------------------------------------------
Looping over a million files in Python and testing each name takes about a
second - far too slow to search as you type. So the index does NOT keep one
Python object per file. It keeps them in blocks of 2,048, each with one string
or array per field:

    names    ONE string with every name, one per line: "a.txt\\nb.jpg\\n...", and
             where each line starts                              name + 3 bytes each
    parent   the number of the folder each entry is in                 4 bytes each
    flags    folder? hidden? link? another drive? not a file? gone?     1 byte
    size     bytes - of a folder: its own number (0: never entered)     4 bytes (8 in
             a block with a file of 4 GB or more)
    alloc    what it takes on the disk, in units of 512 bytes           4 bytes, as size
             (Linux/macOS; for Disk usage)
    mtime    modification time, whole seconds (1970..2106)              4 bytes

and for each folder (``Folders``) which entry it is, which folder it is in and
where its own entries are: a folder's always follow one another. Paths aren't
kept: they are put together from the names on the way up.

Searching for "holiday" is then one ``str.find`` over each block's string - that
runs in C at gigabytes per second. Only the handful of lines that contain a
match are looked at in Python. Wildcards and ``ext:`` become a regular
expression, also run in C. Size/date/type filters run over the arrays. A
million files take about 40 MB, and a name search takes milliseconds.

Why blocks, and not one long string: a call into C keeps every other thread
waiting until it is done, the window too. Going through 60 million characters in
one call is a tenth of a second; through a block's, some microseconds. And a
block never changes once it is made: when a folder has changed, the index with
the change shares all blocks but a few with the one before
(services/index_build.py), instead of being a copy of all of them.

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
import pickle
import re
from array import array
from bisect import bisect_right
from itertools import accumulate, repeat
from typing import BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from ..core.fileinfo import FileEntry
from ..core.pace import give_way
from ..core.paths import is_inside

DIR, HIDDEN, LINK, MOUNT, SPECIAL, GONE = 1, 2, 4, 8, 16, 128     # bits in ``flags``
# LINK     a symlink - or on Windows a junction or a drive mounted in a folder: never entered
# MOUNT    a folder that is another drive mounted here (Linux/macOS: a different st_dev)
# SPECIAL  neither a file nor a folder: a socket, a pipe, a device
# GONE     not there any more: what a changed folder held is added again, as it is now
UNIT = 512                             # bytes in one of ``alloc``
BITS = 11
BLOCK = 1 << BITS                      # entries in a block. Entry i is in block i >> BITS, at the place i & PLACE
PLACE = BLOCK - 1
MAGIC = b"PyExplorer search index 7\n"   # first in a saved index: another number when the layout changes
_AS_GONE = bytes(f | GONE for f in range(256))
_WIDE = re.compile("[^\x00-\xff]")     # a character that makes a string 2-4 bytes per character
_LOWER = bytes(ord(chr(i).lower()) for i in range(256))
_FEW = BLOCK // 16
_PATHS_KEPT = 5000


def packed(values: Sequence[int]) -> array:
    """Whole numbers in 4 bytes each, or 8 if one of them needs it."""
    try:
        return array("I", values)
    except OverflowError:
        return array("q", values)


def _starts(names: List[str]) -> array:
    """Where each name starts in "\\n".join(names) + "\\n", plus one past the end."""
    starts = list(accumulate([len(name) + 1 for name in names], initial=0))
    return array("H" if starts[-1] <= 0xFFFF else "I", starts)


class Names:
    """The names of a block: one per line in ``text``, and where each line starts. A lower-case copy is made when a
    search first needs it, and kept until ``rest``.

    ``apart`` holds the few that aren't in the text (their line is empty), {place: name}. Python stores a whole string at
    the width of its widest character, so one "’" would make this one twice as big (four times for an emoji); only where
    many names have one (日本語...) they stay. And a name can have a line break in it."""
    __slots__ = ("text", "starts", "apart", "_lower")

    def __init__(self, text: str, starts: array, apart: Optional[Dict[int, str]] = None) -> None:
        self.text, self.starts, self.apart = text, starts, apart
        self._lower: Optional[Tuple[str, array]] = None

    @classmethod
    def of(cls, names: List[str]) -> "Names":
        text = "\n".join(names) + "\n"
        apart: Dict[int, str] = {}
        if text.count("\n") != len(names):
            apart = {k: name for k, name in enumerate(names) if "\n" in name}
        if not text.isascii() and _WIDE.search(text):
            wide = {k: name for k, name in enumerate(names) if _WIDE.search(name)}
            if len(wide) <= _FEW:
                apart.update(wide)
        if apart:
            names = ["" if k in apart else name for k, name in enumerate(names)]
            text = "\n".join(names) + "\n"
        return cls(text, _starts(names), apart or None)

    def get(self, k: int, lower: bool = False) -> str:
        text, starts = self._lowered() if lower else (self.text, self.starts)
        a, b = starts[k], starts[k + 1]
        if b - a > 1 or self.apart is None:
            return text[a:b - 1]
        name = self.apart.get(k, "")
        return name.lower() if lower else name

    def part(self, a: int, b: int) -> List[str]:
        """The names from the place ``a`` up to ``b``."""
        names = self.text[self.starts[a]:self.starts[b]].split("\n")
        names.pop()
        if self.apart is not None:
            for k, name in self.apart.items():
                if a <= k < b:
                    names[k - a] = name
        return names

    def _lowered(self) -> Tuple[str, array]:
        made = self._lower
        if made is None:
            text, starts = self.text, self.starts
            if text.isascii():
                lower = text.lower()
            else:
                try:                                       # (seven times as fast as lower(), and the same)
                    lower = text.encode("latin-1").translate(_LOWER).decode("latin-1")
                except UnicodeEncodeError:
                    lower = text.lower()
                    if len(lower) != len(text):            # "İ" becomes two characters
                        starts = _starts(lower.split("\n")[:-1])
            made = self._lower = (text if lower == text else lower, starts)
        return made

    def rest(self) -> None:
        self._lower = None

    def hits(self, pattern: "ScanPattern") -> List[int]:
        """The places of the names that match ``pattern``. The whole string is searched in C (``str.find`` or a regex);
        after a hit we jump to the start of the next line, so each name counts once."""
        text, starts = (self.text, self.starts) if pattern.case_sensitive else self._lowered()
        check = pattern.check
        out: List[int] = []
        if pattern.literal is not None:
            find, needle = text.find, pattern.literal
            hit = find(needle)
            while hit >= 0:
                k = bisect_right(starts, hit) - 1
                nxt = starts[k + 1]
                if check is None or check(text[starts[k]:nxt - 1]):
                    out.append(k)
                hit = find(needle, nxt)
        else:
            search, pos, end = pattern.regex.search, 0, len(text)
            while pos < end:
                m = search(text, pos)
                if m is None or m.start() >= end:
                    break
                k = bisect_right(starts, m.start()) - 1
                pos = starts[k + 1]
                if pos - starts[k] > 1:                    # (an empty line: the name is apart)
                    out.append(k)
        if self.apart is not None:
            out += self.test(pattern, self.apart)
        return out

    def test(self, pattern: "ScanPattern", places: Iterable[int]) -> List[int]:
        """Those of ``places`` whose name matches ``pattern`` too (to combine several patterns)."""
        test, lower, name = pattern.test, not pattern.case_sensitive, self.get
        return [k for k in places if test(name(k, lower))]


class Block:
    """Up to 2,048 entries, one array per field (all but an index's last block are full). It never changes: an index and
    the ones made from it share theirs."""
    __slots__ = ("names", "parent", "flags", "size", "mtime", "alloc", "gone")

    def __init__(self, names: Names, parent: array, flags: bytes, size: array, mtime: array,
                 alloc: Optional[array], gone: bool = False) -> None:
        self.names, self.parent, self.flags = names, parent, flags
        self.size, self.mtime, self.alloc = size, mtime, alloc     # (alloc is None: all are 0)
        self.gone = gone                                   # some of them are

    def __len__(self) -> int:
        return len(self.flags)

    def without(self, runs: Iterable[Tuple[int, int]]) -> "Block":
        """This block with those from place a up to b marked as gone, for each (a, b)."""
        flags = bytearray(self.flags)
        for a, b in runs:
            flags[a:b] = flags[a:b].translate(_AS_GONE)
        if min(flags) >= GONE:
            return EMPTY                                   # (nothing left: it leaves memory)
        return Block(self.names, self.parent, bytes(flags), self.size, self.mtime, self.alloc, True)

    def state(self) -> tuple:
        names = self.names
        return (names.text, *_bytes(names.starts), names.apart, self.parent.tobytes(), self.flags, *_bytes(self.size),
                self.mtime.tobytes(), *_bytes(self.alloc), self.gone)

    @classmethod
    def from_state(cls, state: tuple) -> "Block":
        text, starts_type, starts, apart, parent, flags, size_type, size, mtime, alloc_type, alloc, gone = state
        return cls(Names(text, _array(starts_type, starts), apart), _array("I", parent), flags, _array(size_type, size),
                   _array("I", mtime), _array(alloc_type, alloc) if alloc_type else None, gone)


def _bytes(a: Optional[array]) -> Tuple[str, bytes]:
    return ("", b"") if a is None else (a.typecode, a.tobytes())


def _array(typecode: str, data: bytes) -> array:
    a = array(typecode)
    a.frombytes(data)
    return a


EMPTY = Block(Names("", array("H", [0])), array("I"), b"", array("I"), array("I"), None)


class Folders:
    """What there is for each folder, by its number. 0 is the root; a folder's number is higher than that of the one it is
    in, and stays the same as long as the folder is there."""
    __slots__ = ("entry", "up", "first", "many", "hidden")

    def __init__(self) -> None:
        self.entry = array("i", [-1])      # the entry that is this folder (-1: the root, or gone)
        self.up = array("i", [0])          # the folder it is in
        self.first = array("i", [0])       # what is in it: the first entry...
        self.many = array("i", [0])        # ...and how many follow one another from there
        self.hidden = bytearray(1)         # 1: hidden, or inside a hidden folder

    def add(self, up: int, entry: int, hidden: int) -> int:
        self.entry.append(entry)
        self.up.append(up)
        self.first.append(0)
        self.many.append(0)
        self.hidden.append(1 if hidden or self.hidden[up] else 0)
        return len(self.up) - 1

    def __len__(self) -> int:
        return len(self.up)

    def copy(self) -> "Folders":
        new = Folders.__new__(Folders)
        for name in Folders.__slots__:
            setattr(new, name, getattr(self, name)[:])
        return new

    def state(self) -> tuple:
        return tuple(bytes(getattr(self, name)) for name in Folders.__slots__)

    @classmethod
    def from_state(cls, state: tuple) -> "Folders":
        new = cls.__new__(cls)
        for name, data in zip(cls.__slots__, state):
            setattr(new, name, bytearray(data) if name == "hidden" else _array("i", data))
        return new


class FileIndex:
    """Every entry under ``root``, as it was when it was read. It never changes, so any thread can read it."""

    def __init__(self, root: str, sep: str, blocks: List[Block], folders: Folders, count: int, built_at: float,
                 unreadable: Dict[int, str]) -> None:
        self.root = root
        self.sep = sep                       # "/" or "\\" (Windows) - how child paths are joined
        self.blocks = blocks
        self.folders = folders
        self.count = count                   # entries that are there (not those marked as gone)
        self.built_at = built_at
        self.unreadable = unreadable         # number of a folder -> why it couldn't be read
        self._paths: Dict[int, str] = {0: root}              # the folders asked for last
        self._within: Dict[tuple, Optional[bytearray]] = {}

    @property
    def worn(self) -> bool:
        """So much has changed since it was built that most of it is places of what is gone."""
        return len(self.blocks) * BLOCK > 2 * self.count + 100 * BLOCK

    def rest(self) -> None:
        """Nobody searches at the moment: what only makes the next search quicker leaves memory (a third of it all)."""
        for block in self.blocks:
            block.names.rest()

    # -- folders ---------------------------------------------------------------------------
    def folder(self, d: int) -> str:
        """The path of the folder with the number ``d``."""
        paths = self._paths
        path = paths.get(d)
        if path is None:
            way, up = [], self.folders.up
            while path is None:
                way.append(d)
                d = up[d]
                path = paths.get(d)
            if len(paths) > _PATHS_KEPT:
                paths = self._paths = {0: self.root}
            for d in reversed(way):
                i = self.folders.entry[d]
                path = paths[d] = self._base(path) + self.blocks[i >> BITS].names.get(i & PLACE)
        return path

    def _base(self, folder: str) -> str:
        return folder if folder.endswith(self.sep) else folder + self.sep

    def _runs(self, d: int) -> Iterator[Tuple[Block, int, int]]:
        """Where the entries of folder ``d`` are: (block, from, to)."""
        i, left = self.folders.first[d], self.folders.many[d]
        while left > 0:
            a = i & PLACE
            some = min(left, BLOCK - a)
            yield self.blocks[i >> BITS], a, a + some
            i, left = i + some, left - some

    def rows(self, d: int) -> Iterator[Tuple[str, int, int, int, int]]:
        """(name, flags, size, modified, units on the disk) of everything in folder ``d``. The size of a folder is its
        number; 0: it was never entered (a link, or one to leave out)."""
        for block, a, b in self._runs(d):
            yield from zip(block.names.part(a, b), block.flags[a:b], block.size[a:b], block.mtime[a:b],
                           repeat(0) if block.alloc is None else block.alloc[a:b])

    def folder_id(self, path: str) -> Optional[int]:
        """The number of the folder ``path``; None if this index doesn't hold that folder's contents
        (outside it, never entered - a link, a skipped folder - or gone since)."""
        same = os.path.normcase                               # Windows: c:\users == C:\Users
        if not is_inside(same(path), same(self.root)):
            return None
        below = path[len(self.root):]
        d = 0
        for part in (below.replace("/", "\\") if self.sep == "\\" else below).split(self.sep):
            if part:
                want = same(part)
                d = next((size for name, f, size, *_ in self.rows(d) if f & DIR and same(name) == want), 0)
                if not d:
                    return None
        return d

    def within(self, location: str, exclude: Sequence[str] = ()) -> Optional[bytearray]:
        """number of a folder -> 1 if it is ``location`` or inside it, and neither it nor one on the way there has a
        name that is in ``exclude``. None: all folders (then there is nothing to check)."""
        key, kept = (location, tuple(sorted(exclude))), self._within
        if key not in kept:
            if len(kept) > 32:
                kept = self._within = {}                      # (another thread may be reading the other one)
            kept[key] = self._find_within(location, exclude)
        return kept[key]

    def _find_within(self, location: str, exclude: Sequence[str]) -> Optional[bytearray]:
        top = self.folder_id(location)
        if top == 0 and not exclude:
            return None
        inside = bytearray(len(self.folders))
        if top is None:
            return inside
        left_out = set()
        for name in {n.lower() for n in exclude}:
            only = ScanPattern(literal=name, check=name.__eq__)
            for block, places in self.found([only]):
                left_out.update(block.size[k] for k in places if block.flags[k] & DIR)
        inside[top] = 1
        for d, up in enumerate(self.folders.up):
            if inside[up] and d > top and d not in left_out:
                inside[d] = 1
        return inside

    # -- searching -------------------------------------------------------------------------
    def found(self, patterns: Sequence["ScanPattern"], inside: Optional[bytearray] = None
              ) -> Iterator[Tuple[Block, Sequence[int]]]:
        """The entries whose names match all of ``patterns``, in the folders marked in ``inside`` (see ``within``):
        block after block, so that the caller can stop early."""
        if not patterns and inside is not None and inside.count(1) < len(inside) // 20:
            d = inside.find(1)                                # everything in a few folders
            while d >= 0:
                for block, a, b in self._runs(d):
                    yield block, range(a, b)
                d = inside.find(1, d + 1)
            return
        for block in self.blocks:
            give_way()
            places = block.names.hits(patterns[0]) if patterns else range(len(block))
            for pattern in patterns[1:]:
                places = block.names.test(pattern, places)
            if places and block.gone:
                flags = block.flags
                places = [k for k in places if flags[k] < GONE]
            if places and inside is not None:
                parent = block.parent
                places = [k for k in places if inside[parent[k]]]
            if places:
                yield block, places

    def entries(self, block: Block, places: Iterable[int]) -> List[FileEntry]:
        """What the app shows of those in ``places`` of a block."""
        parent, flags, size, mtime, name = block.parent, block.flags, block.size, block.mtime, block.names.get
        out, last = [], -1
        for k in places:
            d = parent[k]
            if d != last:
                folder, hidden, last = self.folder(d), self.folders.hidden[d], d
                base = self._base(folder)
            f, called = flags[k], name(k)
            out.append(FileEntry(called, base + called, folder, bool(f & DIR), 0 if f & DIR else size[k], mtime[k],
                                 bool(f & LINK), bool(f & HIDDEN or hidden)))
        return out

    # -- saving ----------------------------------------------------------------------------
    def write(self, fh: BinaryIO) -> None:
        """Save it: a small pickle for each block, so that neither this nor ``read`` keeps other threads waiting."""
        fh.write(MAGIC)
        pickle.dump({"root": self.root, "sep": self.sep, "count": self.count, "built_at": self.built_at,
                     "unreadable": self.unreadable, "folders": self.folders.state(), "blocks": len(self.blocks)}, fh, 5)
        for block in self.blocks:
            pickle.dump(block.state(), fh, 5)
            give_way()

    @staticmethod
    def write_changed(fh: BinaryIO, folders: Iterable[str]) -> None:
        """Behind a saved index: these folders have changed since."""
        pickle.dump(list(folders), fh, 5)

    @classmethod
    def read(cls, fh: BinaryIO) -> Tuple["FileIndex", List[str]]:
        """(a saved index, the folders that have changed since it was). ValueError: not one, or an old one."""
        if fh.read(len(MAGIC)) != MAGIC:
            raise ValueError("not a search index of this version")
        def load():
            return _PlainUnpickler(fh).load()                 # (one for each: it would mix up what they refer to)
        head = load()
        blocks = []
        for _ in range(head["blocks"]):
            blocks.append(Block.from_state(load()))
            give_way()
        changed: List[str] = []
        try:
            while True:
                changed += load()
        except (EOFError, pickle.UnpicklingError):
            pass                                              # (the end; or a power failure cut it short)
        return cls(head["root"], head["sep"], blocks, Folders.from_state(head["folders"]), head["count"],
                   head["built_at"], head["unreadable"]), changed


class _PlainUnpickler(pickle.Unpickler):
    """Reads a saved index - and nothing else. A pickle can name any Python function to call
    while it loads, so a file planted in the index folder could run code in PyExplorer. A saved
    index holds only plain dicts, lists, strings, bytes and numbers, which need no names at
    all: any name asked for is refused."""

    def find_class(self, module: str, name: str):
        raise pickle.UnpicklingError(f"a saved index doesn't name {module}.{name}")


# ---------------------------------------------------------------------------
# Name patterns for the fast scan
# ---------------------------------------------------------------------------
class ScanPattern:
    """Something every matching NAME must contain - run over a block's names
    at once. Either a plain ``literal`` (fastest) or a ``regex``."""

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
