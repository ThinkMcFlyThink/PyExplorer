"""
Pins - files and folders pinned to the top of their folder.

Pinned items come first in their folder whatever the sort order; among
themselves they follow it (by name, size, date... and folders first if that is
on), like a small group above the rest. Right-click -> Pin to top / Unpin.

Stored in pins.json as {folder: [name, ...]}: by folder, so a tab only looks up
its own folder's few names once per listing (cheap even with 100,000 items),
and a pin follows its item when it is renamed in PyExplorer.

Plain Python, no Qt.
"""
from __future__ import annotations

import os
from typing import Dict, FrozenSet, Iterable, List, Set, Tuple

from .events import EventBus, Topics
from .storage import JsonStore

EMPTY: FrozenSet[str] = frozenset()


def folder_key(folder: str) -> str:
    if "://" in folder:
        return folder.rstrip("/") or folder
    return os.path.normcase(os.path.normpath(folder))


def split(path: str) -> Tuple[str, str]:
    """'/a/b/c.txt' -> ('/a/b', 'c.txt'); 'sftp://h/x/y' -> ('sftp://h/x', 'y'); archive paths too."""
    if "://" in path:
        trimmed = path.rstrip("/")
        folder, _, name = trimmed.rpartition("/")
        if folder.endswith("!"):                       # the top of an archive: archive:///x.zip!/name
            folder += "/"
        return folder, name
    trimmed = os.path.normpath(path)
    return os.path.dirname(trimmed), os.path.basename(trimmed)


class Pins:
    def __init__(self, store: JsonStore, bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        raw = store.load(default={}) or {}
        self._pins: Dict[str, Set[str]] = {folder_key(k): set(v) for k, v in raw.items() if v}
        self._frozen: Dict[str, FrozenSet[str]] = {}
        self._keys: Dict[str, str] = {}

    def _key(self, folder: str) -> str:
        key = self._keys.get(folder)
        if key is None:
            if len(self._keys) > 4096:
                self._keys.clear()
            key = self._keys[folder] = folder_key(folder)
        return key

    # -- reading ------------------------------------------------------------------
    def has_any(self) -> bool:
        return bool(self._pins)

    def names_in(self, folder: str) -> FrozenSet[str]:
        """The names pinned in ``folder`` (an empty set for most folders)."""
        if not self._pins or not folder:
            return EMPTY
        key = self._key(folder)
        frozen = self._frozen.get(key)
        if frozen is None:
            frozen = self._frozen[key] = frozenset(self._pins.get(key, ()))
        return frozen

    def is_pinned(self, path: str) -> bool:
        if not self._pins:
            return False
        folder, name = split(path)
        return name in self.names_in(folder)

    def contains(self, entry) -> bool:
        """Is this FileEntry pinned? (Its parent folder is known: no path splitting.)"""
        return bool(self._pins) and entry.name in self.names_in(entry.parent)

    def all(self) -> Dict[str, List[str]]:
        return {k: sorted(v) for k, v in self._pins.items()}

    # -- changing -------------------------------------------------------------------
    def set_pinned(self, paths: Iterable[str], pinned: bool) -> None:
        folders = set()
        for path in paths:
            folder, name = split(path)
            if not name:
                continue
            key = self._key(folder)
            names = self._pins.setdefault(key, set())
            (names.add if pinned else names.discard)(name)
            if not names:
                del self._pins[key]
            self._frozen.pop(key, None)
            folders.add(folder)
        if folders:
            self._save()
            self._bus.publish(Topics.PINS_CHANGED, folders=sorted(folders))

    def rename(self, old: str, new: str) -> None:
        """A pinned item was renamed or moved inside PyExplorer: the pin goes with it."""
        if not self.is_pinned(old):
            return
        self.set_pinned([old], False)
        self.set_pinned([new], True)

    def _save(self) -> None:
        self._store.save({k: sorted(v) for k, v in self._pins.items()})
