"""
Sort keys for file listings, and putting a great many files in order.

"Natural" sorting means "file2" comes before "file10" (a plain text sort
would put "file10" first). The key is the name with each number written so
that text sorts it by its value: how many digits it has, then the digits.

A key is ONE string: Python sorts strings three times as fast as tuples of
pieces, and each takes a third of the memory (a folder may hold 100,000 files).

``InOrder`` is for the threads that read folders, ``in_steps`` for any other list. To Python
all of a sort is one step, in which no other thread gets a turn: with 250,000 files the window
stood still for 200 ms. Sorted in pieces of a few thousand it never waits longer than for one
of them, and the whole takes hardly longer.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from operator import attrgetter
from typing import Any, Callable, Dict, List, Tuple

from .fileinfo import FileEntry
from .pace import give_way, let_go

_NUMBERS = re.compile(r"(\d{1,400})")
# How many digits, as one character that comes before any text (so "file 2" comes before "file a").
_LENGTH = [chr(n) if n < 31 else "\x1f" + chr(n) for n in range(401)]

Key = Callable[[FileEntry], object]


def natural_key(name: str) -> str:
    parts = _NUMBERS.split(name.casefold())              # text, number, text, number... text
    count = len(parts)
    if count == 1:
        return parts[0]
    if count == 3:
        digits = str(int(parts[1]))                      # (without zeros in front: "007" is 7)
        return parts[0] + _LENGTH[len(digits)] + digits + parts[2]
    for i in range(1, count, 2):
        digits = str(int(parts[i]))
        parts[i] = _LENGTH[len(digits)] + digits
    return "".join(parts)


_key_of_name: Callable[[str], str] = natural_key         # how the names in a list of files are compared


def configure(natural: bool = True) -> None:
    """Lists of files: numbers in names by their value, or digit by digit (Settings -> Views -> Sorting and groups).
    What goes through names to pair them up, or to put pages in order, always takes them by their value."""
    global _key_of_name
    _key_of_name = natural_key if natural else str.casefold


def _name(e: FileEntry) -> str:
    return _key_of_name(e.name)


def _by_folder(folder_of: Callable[[FileEntry], str]) -> Key:
    """Many files share a folder: its key is worked out once."""
    known: Dict[str, str] = {}

    def key(e: FileEntry) -> str:
        folder = folder_of(e)
        found = known.get(folder)
        if found is None:
            found = known[folder] = _key_of_name(folder)
        return found
    return key


# What files are sorted by. (Those with the same size, type... come by name.)
_KEYS: Dict[str, Callable[[], Key]] = {
    "size": lambda: attrgetter("size"),
    "type": lambda: lambda e: e.type_label.casefold(),
    "modified": lambda: attrgetter("mtime"),
    "deleted": lambda: lambda e: (e.extra or {}).get("deleted") or 0.0,
    "location": lambda: _by_folder(lambda e: e.parent or ""),
    "origin": lambda: _by_folder(lambda e: (e.extra or {}).get("origin") or ""),             # (in the trash: where it was)
}
ORDERS = ("name", *_KEYS)


def key_func(sort_key: str, named: bool = False) -> Key:
    """``named``: for files that are in the order of their names already. Sorting leaves those with the same key as they
    stand, so the names needn't be looked at - that is most of the work."""
    if sort_key not in _KEYS:
        return _name
    key = _KEYS[sort_key]()
    return key if named else lambda e: (key(e), _key_of_name(e.name))


# -- many of them -------------------------------------------------------------------------------
PIECE = 4000                 # files sorted in one step: about a millisecond
_SAMPLE = 64                 # every so manieth key says where to cut

_Run = Tuple[list, list]     # keys in order, and the files they belong to


def _in_step(keys: list, entries: list) -> _Run:
    order = sorted(range(len(keys)), key=keys.__getitem__)
    return [keys[i] for i in order], [entries[i] for i in order]


def _runs(items: list, key: Callable[[Any], object], check: Callable[[], None]) -> List[_Run]:
    runs = []
    for start in range(0, len(items), PIECE):
        check()
        piece = items[start:start + PIECE]
        runs.append(_in_step([key(item) for item in piece], piece))
        give_way()
    return runs


def _merged(runs: List[_Run]) -> _Run:
    """One run of several, about PIECE files at a time: from each run those up to the same key, sorted together."""
    if len(runs) < 2:
        return runs[0] if runs else ([], [])
    cuts = sorted([key for keys, _ in runs for key in keys[::_SAMPLE]])[PIECE // _SAMPLE::PIECE // _SAMPLE]
    out_keys: list = []
    out: list = []
    at = [0] * len(runs)
    for cut in cuts + [None]:
        keys, entries, parts = [], [], 0
        for i, (run_keys, run) in enumerate(runs):
            start = at[i]
            end = at[i] = len(run) if cut is None else bisect_right(run_keys, cut, start)
            if end > start:
                keys += run_keys[start:end]
                entries += run[start:end]
                parts += 1
        if parts > 1:
            keys, entries = _in_step(keys, entries)
        out_keys += keys
        out += entries
        give_way()
    return out_keys, out


def in_steps(items: list, key: Callable[[Any], object], check: Callable[[], None] = lambda: None) -> _Run:
    """(their keys, the items), both in the order of the keys; those with the same key stay as they stand."""
    return _merged(_runs(items, key, check))


class InOrder:
    """Folders and files in the order asked for, any number added at a time. ``check()`` is called now and then:
    it raises when nobody wants them any more. ``named``: they come in the order of their names (see ``key_func``)."""

    def __init__(self, sort_key: str = "name", reverse: bool = False, folders_first: bool = True,
                 check: Callable[[], None] = lambda: None, named: bool = False) -> None:
        self._key = key_func(sort_key, named)
        self._reverse, self._folders_first = reverse, folders_first
        self._check = check
        self._folders: _Run = ([], [])                   # (none in it unless they come first)
        self._files: _Run = ([], [])

    def add(self, entries: List[FileEntry]) -> None:
        if self._folders_first:
            self._folders = self._with(self._folders, [e for e in entries if e.is_dir])
            entries = [e for e in entries if not e.is_dir]
        self._files = self._with(self._files, entries)

    def _with(self, run: _Run, more: List[FileEntry]) -> _Run:
        return _merged([run, *_runs(more, self._key, self._check)]) if more else run

    def let_go(self) -> None:
        """Nobody adds to them any more: the keys go from memory."""
        boxes = [[part] for run in (self._folders, self._files) for part in run]
        self._folders = self._files = ([], [])
        for box in boxes:
            let_go(box)

    def all(self) -> List[FileEntry]:
        """(A list of its own: it stays as it is when more are added.)"""
        folders, files = self._folders[1], self._files[1]
        return folders[::-1] + files[::-1] if self._reverse else folders + files
