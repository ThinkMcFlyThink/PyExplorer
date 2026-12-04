"""
Pods - folders of links.

A Pod is a normal folder, with one difference: what you copy, paste or drop
into it is not copied - PyExplorer puts a LINK there to the original (a
symbolic link; on Windows a directory junction for folders, a symbolic or hard
link for files). Every program sees the items as if they were in the Pod, but
they stay where they are. Deleting a Pod removes the links only: the originals
are never touched. A Pod can be coloured, pinned, put in the sidebar... like any
folder; its icon has a small mark to tell it apart.

What makes a folder a Pod: a small hidden marker file inside it (MARKER), so it
stays a Pod when it is moved or renamed, even by another program. PyExplorer
also keeps a list of the Pods it knows, so it can mark them in a listing without
looking inside every folder; a Pod it didn't know is noticed when it is opened.

Plain Python, no Qt. Making the links is services/pod_links.py.
"""
from __future__ import annotations

import json
import os
from typing import Iterable, Set

from .events import EventBus, Topics
from .storage import JsonStore

MARKER = ".pyexplorer-pod"


def _key(path: str) -> str:
    if "://" in path:
        return path.rstrip("/") or path
    return os.path.normcase(os.path.normpath(path))


def write_marker(folder: str) -> None:
    marker = os.path.join(folder, MARKER)
    with open(marker, "w", encoding="utf-8") as fh:
        json.dump({"pod": 1, "note": "This folder is a PyExplorer Pod: its items are links to files and "
                                     "folders kept elsewhere. Deleting the Pod in PyExplorer removes the links "
                                     "only."}, fh)
    if os.name == "nt":                               # hidden, like the dot hides it elsewhere
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(marker, 0x2)
        except (AttributeError, OSError):
            pass


def has_marker(folder: str) -> bool:
    return os.path.isfile(os.path.join(folder, MARKER))


class Pods:
    def __init__(self, store: JsonStore, bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        self._pods: Set[str] = {_key(p) for p in (store.load(default=[]) or [])}

    def is_pod(self, path: str) -> bool:
        return bool(self._pods) and _key(path) in self._pods

    def all(self) -> list:
        return sorted(self._pods)

    def add(self, path: str) -> None:
        key = _key(path)
        if key not in self._pods:
            self._pods.add(key)
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=path)

    def forget(self, path: str) -> None:
        key = _key(path)
        if key in self._pods:
            self._pods.discard(key)
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=path)

    def rename(self, old: str, new: str) -> None:
        """A Pod was renamed or moved in PyExplorer (or a folder holding Pods was)."""
        old_key, new_key = _key(old), _key(new)
        moved = {p for p in self._pods if p == old_key or p.startswith(old_key + os.sep)}
        if not moved:
            return
        self._pods -= moved
        self._pods |= {new_key + p[len(old_key):] for p in moved}
        self._save()
        self._bus.publish(Topics.PODS_CHANGED, path=new)

    def notice(self, folder: str, names: Iterable[str]) -> None:
        """A folder was listed: if it holds the marker, it is a Pod (made elsewhere, or moved)."""
        if MARKER in names and not self.is_pod(folder):
            self.add(folder)

    def _save(self) -> None:
        self._store.save(sorted(self._pods))
