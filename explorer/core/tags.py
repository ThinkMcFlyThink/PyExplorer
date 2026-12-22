"""
Tags - names with a colour that you can put on any file or folder: "Important", "Work"...

    tags.of(path) -> ("Work", "Urgent")        what an item has (cheap: asked for every row that is painted)
    tags.put(paths, "Work") / take(...)        give and take
    tags.paths("Work")                         everything that has it
    tags.define(name, colour), rename_tag, delete_tag, all()

Kept in tags.json: the tags themselves, and which item has which. That list is what is searched, so finding
everything tagged "Work" takes no time however many files there are.

On Linux and macOS the tags are ALSO written into the files (services/file_tags.py), in the way Dolphin and Finder do
it, so that they are the same there and go along when a file is copied or moved by another program. ``notice``
brings in what is found in files; an item that has nothing in it although it should ("in_file") lost its tags
somewhere else, and loses them here.

Plain Python, no Qt. UI thread only.
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from .events import EventBus, Topics
from .folder_colors import PALETTE
from .paths import folder_of, is_inside
from .storage import JsonStore

EMPTY: Tuple[str, ...] = ()
DEFAULTS = (("Important", "Red"), ("To do", "Orange"), ("Work", "Blue"), ("Personal", "Green"), ("Later", "Purple"))
COLOURS = dict(PALETTE)
SAVE_AT_ONCE = 5000              # more tagged items than this are saved now and then (``dirty``), not at every change


class Tag(NamedTuple):
    name: str
    colour: str


class _Item(NamedTuple):
    path: str
    names: Tuple[str, ...]
    in_file: bool                # the file itself says so, too


def problem_with(name: str) -> str:
    """Why this can't be a tag's name ("" if it can)."""
    if not name.strip():
        return "A tag needs a name"
    if "," in name or "\n" in name or "\0" in name:
        return "A tag's name can't have a comma in it"           # (between the tags in a file)
    return "" if len(name) <= 60 else "That name is too long"


def _key(path: str) -> str:
    return path.rstrip("/") if "://" in path else os.path.normcase(path)


class Tags:
    def __init__(self, store: JsonStore, bus: EventBus) -> None:
        self._store, self._bus = store, bus
        self.dirty = False
        self.changes = 0                                          # goes up with every change
        data = store.load(default=None) or {}
        known = data.get("tags")
        self._tags: Dict[str, str] = {n: COLOURS[c] for n, c in DEFAULTS} if known is None else \
            {str(t[0]): str(t[1]) for t in known if isinstance(t, (list, tuple)) and len(t) == 2}
        self._items: Dict[str, _Item] = {}
        self._having: Dict[str, Set[str]] = {}                    # tag -> keys of the items that have it
        for row in data.get("items") or []:
            try:
                path, names, in_file = row
                self._set(str(path), tuple(str(n) for n in names), bool(in_file))
            except (TypeError, ValueError):
                continue
        self.dirty = False

    # -- what an item has ------------------------------------------------------------
    def has_any(self) -> bool:
        return bool(self._items)

    def of(self, path: str) -> Tuple[str, ...]:
        if not self._items:                                       # (most people tag few things)
            return EMPTY
        item = self._items.get(_key(path))
        return item.names if item is not None else EMPTY

    def paths(self, name: str) -> List[str]:
        return [self._items[k].path for k in self._having.get(self.real_name(name) or name, ())]

    def count(self, name: str) -> int:
        return len(self._having.get(name, ()))

    def below(self, folder: str) -> List[str]:
        """The tagged items in ``folder``, at any depth."""
        return [i.path for i in self._items.values() if is_inside(i.path, folder)]

    # -- the tags themselves -----------------------------------------------------------
    def all(self) -> List[Tag]:
        return [Tag(n, c) for n, c in self._tags.items()]

    def colour(self, name: str) -> str:
        return self._tags.get(name, COLOURS["Grey"])

    def real_name(self, text: str) -> str:
        """"work" -> "Work": how that tag is written, "" if there is none."""
        if text in self._tags:
            return text
        low = text.casefold()
        return next((n for n in self._tags if n.casefold() == low), "")

    def free_colour(self) -> str:
        """One few tags have yet."""
        used = list(self._tags.values())
        return min(COLOURS.values(), key=used.count)

    def define(self, name: str, colour: str = "") -> str:
        """A new tag, or another colour for one. Returns its name as it is written. ValueError: it can't be called that."""
        name = " ".join(name.split())
        if problem_with(name):
            raise ValueError(problem_with(name))
        known = self.real_name(name)
        if known and not colour:
            return known
        self._tags[known or name] = colour or self.free_colour()
        self._changed(None)
        return known or name

    def rename_tag(self, old: str, new: str) -> List[str]:
        """Returns the items that have it, whose files have to be told."""
        new = " ".join(new.split())
        if problem_with(new):
            raise ValueError(problem_with(new))
        other = self.real_name(new)
        if other and other != old:
            raise ValueError(f"There is a tag called “{other}” already")
        if old not in self._tags or new == old:
            return []
        self._tags = {new if n == old else n: c for n, c in self._tags.items()}
        touched = [self._items[k] for k in self._having.get(old, ())]
        for item in touched:
            self._set(item.path, tuple(new if n == old else n for n in item.names), item.in_file)
        self._changed(None)
        return [i.path for i in touched]

    def delete_tag(self, name: str) -> List[str]:
        """Returns the items that had it."""
        self._tags.pop(name, None)
        touched = [self._items[k] for k in self._having.get(name, ())]
        for item in touched:
            self._set(item.path, tuple(n for n in item.names if n != name), item.in_file)
        self._changed(None)
        return [i.path for i in touched]

    def arrange(self, names: Iterable[str]) -> None:
        """The order they are listed in."""
        order = [n for n in names if n in self._tags]
        self._tags = {n: self._tags[n] for n in order + [n for n in self._tags if n not in order]}
        self._changed(None)

    # -- giving and taking ----------------------------------------------------------------
    def put(self, paths: Iterable[str], name: str) -> List[str]:
        """Returns those that didn't have it yet."""
        name = self.define(name)
        return self._change(paths, lambda names: names + (name,) if name not in names else names)

    def take(self, paths: Iterable[str], name: Optional[str] = None) -> List[str]:
        """``name`` None: all they have."""
        return self._change(paths, lambda names: tuple(n for n in names if name is not None and n != name))

    def _change(self, paths: Iterable[str], new) -> List[str]:
        changed = []
        for path in paths:
            names = self.of(path)
            wanted = new(names)
            if wanted != names:
                self._set(path, wanted, False)
                changed.append(path)
        if changed:
            self._changed(changed)
        return changed

    def written(self, paths: Iterable[str]) -> None:
        """The files themselves say it now, too."""
        for path in paths:
            item = self._items.get(_key(path))
            if item is not None and not item.in_file:
                self._items[_key(path)] = item._replace(in_file=True)
                self.dirty = True

    def notice(self, found: Iterable[Tuple[str, Tuple[str, ...]]]) -> None:
        """What files said when they were looked at: [(path, its tags)] - all that can say it, tagged or not."""
        changed = []
        for path, names in found:
            item = self._items.get(_key(path))
            if names:
                names = tuple(dict.fromkeys(self._known(n) for n in names))
                if item is None or item.names != names:
                    self._set(path, names, True)
                    changed.append(path)
                elif not item.in_file:
                    self._items[_key(path)] = item._replace(in_file=True)
                    self.dirty = True
            elif item is not None and item.in_file:               # (taken away by another program)
                self._set(path, EMPTY, True)
                changed.append(path)
        if changed:
            self._changed(changed)

    def _known(self, name: str) -> str:
        """A tag found in a file: another program's becomes one of ours."""
        known = self.real_name(name)
        if not known:
            self._tags[name] = self.free_colour()
            known = name
        return known

    # -- items that go somewhere else ---------------------------------------------------------
    def moved_many(self, pairs: Iterable[Tuple[str, str]], keep: bool = False) -> List[str]:
        """[(old, new)]: they were renamed or moved, with everything in them. ``keep``: copied, so the old ones
        have theirs still. Returns the new paths that got tags."""
        if not self._items:
            return []
        to = {_key(old.rstrip("/\\") or old): new.rstrip("/\\") for old, new in pairs}
        out: List[str] = []
        for item in list(self._items.values()):
            at = item.path                                        # (it, or the folder above it, and so on)
            while at:
                new = to.get(_key(at))
                if new is not None:
                    out += self._carry(item, new + item.path[len(at):], keep)
                    break
                above = folder_of(at)
                at = above if above != at else ""
        if out:
            self._changed(None)
        return out

    def _carry(self, item: _Item, new: str, keep: bool) -> List[str]:
        if _key(new) == _key(item.path):
            return []
        if not keep:
            self._set(item.path, EMPTY, False)
        self._set(new, item.names, item.in_file and not keep)
        return [new]

    def forget(self, paths: Iterable[str]) -> None:
        """Gone for good."""
        gone = [p for p in paths if _key(p) in self._items]
        for path in gone:
            self._set(path, EMPTY, False)
        if gone:
            self._changed(gone)

    # -- inside ------------------------------------------------------------------------------
    def _set(self, path: str, names: Tuple[str, ...], in_file: bool) -> None:
        key = _key(path)
        before = self._items.pop(key, None)
        for name in before.names if before else ():
            self._having.get(name, set()).discard(key)
        if names:
            self._items[key] = _Item(path, names, in_file)
            for name in names:
                self._having.setdefault(name, set()).add(key)
        self.dirty = True

    def _changed(self, paths: Optional[List[str]]) -> None:
        """``paths``: the items that changed; None: the tags themselves, or a lot."""
        self.changes += 1
        self.dirty = True
        if len(self._items) <= SAVE_AT_ONCE:
            self.save()
        self._bus.publish(Topics.TAGS_CHANGED, paths=paths)

    def save(self) -> None:
        tags, items = [list(t) for t in self.all()], list(self._items.values())
        self.dirty = False
        self._store.save_long(lambda: {"tags": tags, "items": [[i.path, list(i.names), i.in_file] for i in items]})
