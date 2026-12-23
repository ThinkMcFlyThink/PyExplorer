"""
FolderModel - the files listed in one tab, in order and filtered.

    How            which files are shown, and in what order
    Listing        files put in order that way, and the rows to show. Never changes once it is made
    listed()       makes one, in any thread; relisted() makes another one of it
    Arrivals       in the thread that reads a folder, or searches: makes one after the other while more arrive
    FolderModel    what a tab has: how its user wants the files, and the listing on show

This is plain Python (no Qt), so it is easy to test and reuse.

Performance notes (what keeps folders of 100,000 files snappy):
* The window's thread puts at most AT_ONCE files in order or filters them. More than that
  is done by a worker: the one that reads the folder (Arrivals), or one asked to
  (ui/views/host.py). All the window does is take the result - it never touches every
  file of a large folder.
* A listing isn't changed, but replaced by another. So two threads can use one
  without copying it.
* Hidden files are always kept in ``entries`` and just left out of the rows, so
  "show hidden" needs no reading.
"""
from __future__ import annotations

import time
from array import array
from itertools import filterfalse
from operator import attrgetter
from typing import AbstractSet, Callable, Iterable, List, NamedTuple, Optional, Sequence

from .fileinfo import FileEntry, same_files
from .grouping import Groups, arrange
from .pace import give_way
from .patterns import Patterns
from .query import Query
from .sorting import PIECE, InOrder
from .tasks import CancelToken

AT_ONCE = 5000               # so many files the window's thread puts in order itself: 5 to 10 ms

_HIDDEN = attrgetter("hidden")


class How(NamedTuple):
    """Which of the files are shown, and in what order."""
    sort_key: str = "name"
    reverse: bool = False
    folders_first: bool = True
    show_hidden: bool = False
    query: Optional[Query] = None
    pinned: AbstractSet[str] = frozenset()       # names at the top (core/pins.py), in the same order among themselves
    only: Optional[Callable[[FileEntry], bool]] = None     # just those it says yes to, hidden ones too: Git's "Changes only"
    groups: Optional[Groups] = None              # under headings (core/grouping.py)
    hide: Optional[Patterns] = None              # names that count as hidden too (view.hide_names)
    turn: int = 0                                # each change counts: ``only`` may say something else and look the same

    @property
    def order(self) -> tuple:
        return self[:3]


def hidden_names(names: Sequence[str]) -> Optional[Patterns]:
    """What ``How.hide`` takes, from the names in Settings."""
    names = [name for name in names or () if str(name).strip()]
    return Patterns(names) if names else None


class Rows:
    """The rows of a list, and which of them a path is in. A dict of 250,000 paths would take 18 MB, and longer to make
    than a frame lasts. Here it is eight bytes a row; looking through them takes less than a millisecond."""
    __slots__ = ("entries", "headings", "_marks")

    def __init__(self, entries: List[FileEntry], headings: Sequence[int] = ()) -> None:
        self.entries = entries
        self.headings = headings                 # the rows that are headings
        marks = array("q")
        for start in range(0, len(entries), PIECE):
            marks.extend([hash(e.path) for e in entries[start:start + PIECE]])
            give_way()
        self._marks = marks.tobytes()

    def find(self, path: str) -> Optional[int]:
        """The row ``path`` is in."""
        marks, mark = self._marks, array("q", [hash(path)]).tobytes()
        at = marks.find(mark)
        while at >= 0:
            if at % 8 == 0 and self.entries[at // 8].path == path:
                return at // 8
            at = marks.find(mark, at + 1)
        return None

    def find_all(self, paths: Iterable[str]) -> List[int]:
        """The rows of those that are here, from the top down."""
        paths = set(paths)
        wanted, entries = {hash(p) for p in paths}, self.entries
        return [row for row, mark in enumerate(memoryview(self._marks).cast("q")) if mark in wanted and entries[row].path in paths]


class Listing(NamedTuple):
    entries: List[FileEntry]                     # every file, in order
    visible: List[FileEntry]                     # those that are shown
    rows: Rows                                   # ...as they are shown: under their headings
    how: How
    by_name: Optional[List[FileEntry]] = None    # every file by name, if that is known: other orders begin with it


Check = Callable[[], None]                       # raises when nobody wants the result any more


def _nobody_asks() -> None:
    pass


def listed(entries: List[FileEntry], how: How, check: Check = _nobody_asks) -> Listing:
    """``entries``, shown that way."""
    return _shown(_in_order(entries, how, check), how, None, check)


def relisted(listing: Listing, how: How, check: Check = _nobody_asks) -> Listing:
    """The same files, shown another way."""
    was, entries, by_name = listing.how, listing.entries, listing.by_name
    if was.order != how.order:
        mixed = was.folders_first and not how.folders_first              # (folders among the files: not known from before)
        if was.sort_key == "name" and by_name is None:
            by_name = _turned(entries, was.folders_first) if was.reverse else entries
        if by_name is None or mixed:
            by_name = _in_order(entries, How(folders_first=how.folders_first), check)
        elif was.folders_first != how.folders_first:
            by_name = _folders_first(by_name)
        if was.sort_key == how.sort_key and was.folders_first == how.folders_first:
            entries = _turned(entries, how.folders_first)                # (a second click on a column's title)
        elif how.sort_key != "name":
            entries = _in_order(by_name, how, check, named=True)
        else:
            entries = _turned(by_name, how.folders_first) if how.reverse else by_name
    return _shown(entries, how, by_name, check)


def _shown(entries: List[FileEntry], how: How, by_name: Optional[List[FileEntry]], check: Check) -> Listing:
    """``entries`` are in order: which of them are shown, and under which headings."""
    visible, groups = _filtered(entries, how, check), how.groups
    rows = Rows(visible) if groups is None else Rows(*arrange(
        visible, groups.by, how.sort_key, how.reverse, groups.folded, how.pinned, groups.tags, groups.tag_order))
    return Listing(entries, visible, rows, how, by_name)


def _in_order(entries: List[FileEntry], how: How, check: Check, named: bool = False) -> List[FileEntry]:
    order = InOrder(*how.order, check, named)
    order.add(entries)
    return order.all()


def _turned(entries: List[FileEntry], folders_first: bool) -> List[FileEntry]:
    """The other way round - but folders still come first."""
    return _folders_first(entries[::-1]) if folders_first else entries[::-1]


def _folders_first(entries: List[FileEntry]) -> List[FileEntry]:
    return [e for e in entries if e.is_dir] + [e for e in entries if not e.is_dir]


def _filtered(entries: List[FileEntry], how: How, check: Check) -> List[FileEntry]:
    only, hide, match = how.only, how.hide, None if how.query is None or how.query.is_empty else how.query.match
    if only is None and match is None and how.show_hidden:
        out = entries
    else:
        out = []
        for start in range(0, len(entries), PIECE):
            check()
            some = iter(entries[start:start + PIECE])
            if only is not None:
                some = filter(only, some)
            elif not how.show_hidden:
                some = filterfalse(_HIDDEN, some)
                if hide is not None:
                    some = [e for e in some if not hide(e.name, e.name, e.is_dir)]
            out += some if match is None else filter(match, some)
            give_way()
        if len(out) == len(entries):
            out = entries                        # (all of them: no second list)
    if how.pinned:
        top = [e for e in out if e.name in how.pinned]
        if top:
            out = top + [e for e in out if e.name not in how.pinned]
    return out


class Arrivals:
    """What a thread reads or finds is put in order there, and shown now and then:

        arrivals = Arrivals(how, post, show)        a tab makes it
        arrivals.add(entries)                       the thread, again and again. (With nothing too: what waits may be due)
        arrivals.whole(rest)                        all of it: a Listing - or None if it is just as ``before``
        arrivals.close()                            whatever happened

    ``how()`` says how it is wanted: it is asked each time, so another order or filter counts at once. ``show(listing)``
    runs in the window's thread (``post``); None: nothing is shown until all is there.

    Each time everything that is there so far is filtered and shown again. So the more there is, the longer the next time
    is off: 10 ms for each 1,000 files, and three times what showing it took. (50,000 files shown every 40 ms were
    90 times.) Never before the window has taken the last one."""

    def __init__(self, how: Callable[[], How], post: Callable, show: Optional[Callable[[Listing], None]] = None,
                 first: float = 0.04, least: Callable[[int], float] = lambda count: 0.0,
                 before: Optional[List[FileEntry]] = None) -> None:
        self.token = CancelToken()               # cancelled: nothing more is shown
        self.count = 0                           # how many have come
        self._how, self._post, self._show = how, post, show
        self._first, self._least = first, least
        self._before = before
        self._order = InOrder()
        self._ordered: Optional[tuple] = None    # what ``_order`` puts them in order by
        self._new: List[FileEntry] = []          # those not in it yet
        self._last, self._cost = time.monotonic(), 0.0
        self._on_its_way = False

    # -- the thread that reads ---------------------------------------------------------------
    def add(self, entries: List[FileEntry]) -> None:
        self._new += entries
        self.count += len(entries)
        if self._show is None or self._on_its_way or not self._new:
            return
        wait = max(self._first, self._cost * 3, self.count / 100_000, self._least(self.count))
        if time.monotonic() - self._last >= min(3.0, wait):
            self._on_its_way = True
            self._post(self._arrived, self._listing())

    def whole(self, rest: Sequence[FileEntry] = ()) -> Optional[Listing]:
        self._new += rest
        self.count += len(rest)
        listing = self._listing()
        return None if self._before is not None and same_files(self._before, listing.entries) else listing

    def close(self) -> None:
        self._new = []
        self._order.let_go()

    def _listing(self) -> Listing:
        how = self._how()
        if self._ordered != how.order:
            self._new = self._order.all() + self._new
            self._order, self._ordered = InOrder(*how.order, self.token.check), how.order
        self._order.add(self._new)
        self._new = []
        self.token.check()
        return _shown(self._order.all(), how, None, self.token.check)

    # -- the window's thread --------------------------------------------------------------------
    def _arrived(self, listing: Listing) -> None:
        if not self.token.cancelled and self._show is not None:
            started = time.monotonic()
            self._show(listing)
            self._last = time.monotonic()
            self._cost = self._last - started
        self._on_its_way = False


class FolderModel:
    """How the user of a tab wants its files (``how``), and what is on show (``now``). For the window's thread.

    After ``change`` they differ until ``work_out`` - or, for a large folder, until ``take`` with what a worker has
    made of it: ``ready`` says so."""

    def __init__(self, **how) -> None:
        self.how = How(**how)
        self.now = listed([], self.how)

    def change(self, **how) -> None:
        """Another order, another filter..."""
        self.how = self.how._replace(turn=self.how.turn + 1, **how)

    @property
    def ready(self) -> bool:
        return self.now.how.turn == self.how.turn

    def take(self, listing: Listing) -> None:
        self.now = listing

    def work_out(self) -> None:
        self.now = relisted(self.now, self.how)

    def reset(self, entries: Sequence[FileEntry] = ()) -> None:
        """These, instead of all that was there."""
        self.now = listed(list(entries), self.how)

    @property
    def all_entries(self) -> List[FileEntry]:
        """The hidden ones too."""
        return self.now.entries

    @property
    def total(self) -> int:
        return len(self.now.entries)

    @property
    def visible(self) -> List[FileEntry]:
        """Those that are shown. (Worked out if need be: of a large folder a worker does that first.)"""
        if not self.ready:
            self.work_out()
        return self.now.visible
