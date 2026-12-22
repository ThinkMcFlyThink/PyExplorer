"""
Groups - a folder's items under headings: Today, Yesterday, Last week... (View → Group by).

    rows, headers = arrange(entries, "modified", ...)     the items with a heading in front of each group

``GROUPS`` lists the ways to group. Each gives an item a (place, title): items with the same title are one group, and
the groups follow their places. Inside a group the items keep the order they had (the folder's own sorting), so
nothing is sorted twice.

A heading is a FileEntry of kind "group", so it takes a row in every view; it stands for no file, and can't be
selected. Plain Python, no Qt.
"""
from __future__ import annotations

import time
import unicodedata
from datetime import date, datetime, timedelta
from typing import AbstractSet, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from .fileinfo import FileEntry

Placed = Tuple[object, str]                    # (where the group goes, its title)
PREFIX = "group://"


class Way(NamedTuple):
    label: str
    key: Callable[[FileEntry], Placed]
    sort_key: str                              # sorted by that, descending or not: the groups go the same way round
    newest_first: bool = False                 # ...and else: from the top (biggest, newest) down


def _by_name(e: FileEntry) -> Placed:
    first = e.name[:1].casefold()
    if first.isdigit():
        return (0, ""), "0 – 9"
    if first.isalpha():
        plain = unicodedata.normalize("NFD", first)[0]         # (Äpfel is with A)
        return (1, plain), plain.upper()
    return (2, ""), "Other"


def _by_type(e: FileEntry) -> Placed:
    label = e.type_label
    return (not e.is_dir, label.casefold()), "Folders" if e.is_dir and label == "Folder" else label


_SIZES = ((0, "Empty"), (16 * 1024, "Tiny  (up to 16 KB)"), (1024 ** 2, "Small  (16 KB – 1 MB)"), (128 * 1024 ** 2, "Medium  (1 – 128 MB)"),
          (1024 ** 3, "Large  (128 MB – 1 GB)"), (4 * 1024 ** 3, "Huge  (1 – 4 GB)"))


def _by_size(e: FileEntry) -> Placed:
    if e.is_dir:
        return 99, "Folders"                   # (first, from the top down)
    for n, (most, title) in enumerate(_SIZES):
        if e.size <= most:
            return n, title
    return len(_SIZES), "Gigantic  (over 4 GB)"


class Dates:
    """Which group a date is in, as seen from today. (Made anew for every listing: "today" ends at midnight.)"""

    def __init__(self, now: Optional[float] = None) -> None:
        self.today = date.fromtimestamp(now if now is not None else time.time())
        self._known: Dict[int, Placed] = {}     # day -> group (a folder has many files of few days)

    def __call__(self, stamp: float) -> Placed:
        if not stamp:
            return (date.min.toordinal(), ""), "No date"
        try:
            day = datetime.fromtimestamp(stamp).date()
        except (OverflowError, OSError, ValueError):
            return (date.min.toordinal(), ""), "No date"
        key = day.toordinal()
        found = self._known.get(key)
        if found is None:
            found = self._known[key] = self._place(day)
        return found

    def _place(self, day: date) -> Placed:
        today = self.today
        monday = today - timedelta(days=today.weekday())
        first = today.replace(day=1)
        before = (first - timedelta(days=1)).replace(day=1)
        for start, title in ((today + timedelta(days=1), "In the future"), (today, "Today"), (today - timedelta(days=1), "Yesterday"),
                             (monday, "Earlier this week"), (monday - timedelta(days=7), "Last week"), (first, "Earlier this month"),
                             (before, "Last month"), (today.replace(month=1, day=1), "Earlier this year")):
            if day >= start:
                return (start.toordinal(), title), title
        return (date(day.year, 1, 1).toordinal(), str(day.year)), str(day.year)


def _by_date(e: FileEntry) -> Placed:          # (``arrange`` puts Dates in its place)
    raise NotImplementedError


def _by_tag(e: FileEntry) -> Placed:           # (``arrange`` knows the tags)
    raise NotImplementedError


GROUPS: Dict[str, Way] = {
    "name": Way("Name", _by_name, "name"),
    "type": Way("Type", _by_type, "type"),
    "size": Way("Size", _by_size, "size", True),
    "modified": Way("Date modified", _by_date, "modified", True),
    "tags": Way("Tags", _by_tag, "tags"),
}
NONE = "none"


class Groups(NamedTuple):
    """How a tab wants its items grouped: what ``arrange`` is asked."""
    by: str
    folded: AbstractSet[str] = frozenset()                         # titles of the groups whose items aren't shown
    tags: Optional[Callable[[str], Sequence[str]]] = None          # the tags of a path
    tag_order: Sequence[str] = ()


def heading(title: str, count: int, folded: bool) -> FileEntry:
    return FileEntry(title, PREFIX + title, "", False, extra={"kind": "group", "count": count, "folded": folded, "type_label": ""})


def is_heading(entry: Optional[FileEntry]) -> bool:
    return entry is not None and entry.extra is not None and entry.extra.get("kind") == "group"


def arrange(entries: Sequence[FileEntry], by: str, sort_key: str = "", descending: bool = False, folded: AbstractSet[str] = frozenset(),
            pinned: AbstractSet[str] = frozenset(), tags: Optional[Callable[[str], Sequence[str]]] = None,
            tag_order: Iterable[str] = (), now: Optional[float] = None) -> Tuple[List[FileEntry], List[int]]:
    """(the items with their headings, the rows the headings are in). ``folded``: titles of groups whose items aren't
    shown. ``pinned``: names that stay on top, as a group of their own. Unknown ``by``: as they are."""
    way = GROUPS.get(by)
    if way is None or not entries:
        return list(entries), []
    key = way.key
    if by == "modified":
        dates = Dates(now)
        key = lambda e: dates((e.extra or {}).get("deleted") or e.mtime)                     # noqa: E731  (in the trash: when it went)
    elif by == "tags":
        order = {name: n for n, name in enumerate(tag_order)}

        def key(e: FileEntry) -> Placed:
            names = tags(e.path) if tags is not None else ()
            first = min(names, key=lambda n: order.get(n, len(order))) if names else ""
            return (order.get(first, len(order)) if first else len(order) + 1, first), first or "No tag"
    groups: Dict[str, List[FileEntry]] = {}
    places: Dict[str, object] = {}
    top: List[FileEntry] = []
    for e in entries:
        if pinned and e.name in pinned:
            top.append(e)
            continue
        place, title = key(e)
        group = groups.get(title)
        if group is None:
            group = groups[title] = []
            places[title] = place
        group.append(e)
    backwards = descending if sort_key == way.sort_key else way.newest_first
    order_ = sorted(groups, key=lambda title: places[title], reverse=backwards)                # type: ignore[arg-type,return-value]
    rows: List[FileEntry] = []
    headers: List[int] = []
    for title, items in ([("Pinned", top)] if top else []) + [(t, groups[t]) for t in order_]:
        headers.append(len(rows))
        shut = title in folded
        rows.append(heading(title, len(items), shut))
        if not shut:
            rows.extend(items)
    return rows, headers
