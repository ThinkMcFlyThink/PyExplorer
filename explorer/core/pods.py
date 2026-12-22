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
from typing import Iterable, List, Set, Tuple

from .events import EventBus, Topics
from .paths import folder_key, hide
from .storage import JsonStore

MARKER = ".pyexplorer-pod"


def write_marker(folder: str) -> None:
    marker = os.path.join(folder, MARKER)
    with open(marker, "w", encoding="utf-8") as fh:
        json.dump({"pod": 1, "note": "This folder is a PyExplorer Pod: its items are links to files and "
                                     "folders kept elsewhere. Deleting the Pod in PyExplorer removes the links "
                                     "only."}, fh)
    hide(marker)


def original(item: str) -> str:
    """What an item of a Pod leads to. (One saved straight into the Pod: itself.)"""
    folder, name = os.path.split(item)
    leads_to = os.path.realpath(item)
    return item if leads_to == os.path.join(os.path.realpath(folder), name) else leads_to


def is_marked(folder: str) -> bool:
    """(Asks the disk.) A Pod made elsewhere, or moved, isn't in the list of those we know: its marker says so."""
    return os.path.lexists(os.path.join(folder, MARKER))


class Pods:
    def __init__(self, store: JsonStore, bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        self._pods: Set[str] = {folder_key(p) for p in (store.load(default=[]) or [])}

    def is_pod(self, path: str) -> bool:
        return bool(self._pods) and folder_key(path) in self._pods

    def all(self) -> list:
        return sorted(self._pods)

    def originals(self, paths: Iterable[str]) -> List[str]:
        """For who reads files, wherever they are: what the items of a Pod lead to, and the other paths as they are."""
        return [original(path) if self.is_pod(os.path.dirname(path)) else path for path in paths]

    def add(self, path: str) -> None:
        key = folder_key(path)
        if key not in self._pods:
            self._pods.add(key)
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=path)

    def forget(self, path: str) -> None:
        key = folder_key(path)
        if key in self._pods:
            self._pods.discard(key)
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=path)

    def renamed(self, pairs: Iterable[Tuple[str, str]]) -> None:
        """Pods (or folders that hold some) have other names now: (old, new)."""
        if not self._pods:
            return
        names = {folder_key(old): new for old, new in pairs}
        moved = {}
        for pod in self._pods:
            above = pod
            while above not in names and above != os.path.dirname(above):
                above = os.path.dirname(above)
            if above in names:
                moved[pod] = folder_key(names[above]) + pod[len(above):]
        if moved:
            self._pods = {moved.get(pod, pod) for pod in self._pods}
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=next(iter(moved.values())))

    def _save(self) -> None:
        self._store.save(sorted(self._pods))
