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

And of each Pod what was in it when it was last read (``saw``, ``seen``), for the Pods window to show
at once - and for one on a drive that isn't connected.

Plain Python, no Qt. Making the links is services/pod_links.py, reading a Pod services/pod_info.py.
"""
from __future__ import annotations

import json
import os
from typing import Dict, Iterable, List, Optional, Tuple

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
    def __init__(self, store: JsonStore, bus: EventBus, seen: Optional[JsonStore] = None) -> None:
        """``seen``: where to keep what was in each (else it is forgotten when the app closes)."""
        self._store = store
        self._bus = bus
        self._pods: Dict[str, str] = {folder_key(p): p for p in (store.load(default=[]) or []) if isinstance(p, str)}
        self._seen_store = seen
        known = seen.load(default={}) if seen is not None else {}
        self._seen: Dict[str, dict] = {key: facts for key, facts in (known if isinstance(known, dict) else {}).items()
                                       if key in self._pods and isinstance(facts, dict)}

    def is_pod(self, path: str) -> bool:
        return bool(self._pods) and folder_key(path) in self._pods

    def all(self) -> List[str]:
        """Their paths, as they are written (on Windows, where that makes no difference, "D:\\Photos" and not "d:\\photos")."""
        return [self._pods[key] for key in sorted(self._pods)]

    def originals(self, paths: Iterable[str]) -> List[str]:
        """For who reads files, wherever they are: what the items of a Pod lead to, and the other paths as they are."""
        return [original(path) if self.is_pod(os.path.dirname(path)) else path for path in paths]

    def add(self, path: str) -> None:
        self.add_all([path])

    def add_all(self, paths: Iterable[str]) -> List[str]:
        """Those that weren't known."""
        new = {folder_key(p): os.path.normpath(p) for p in paths}
        new = {key: p for key, p in new.items() if key not in self._pods}
        if new:
            self._pods.update(new)
            self._save()
            self._bus.publish(Topics.PODS_CHANGED, path=next(iter(new.values())))
        return list(new.values())

    def forget(self, path: str) -> None:
        """(The folder isn't touched. Opened again, a Pod is known again.)"""
        key = folder_key(path)
        if key in self._pods:
            del self._pods[key]
            self._save()
            if self._seen.pop(key, None) is not None:
                self._save_seen()
            self._bus.publish(Topics.PODS_CHANGED, path=path)

    def renamed(self, pairs: Iterable[Tuple[str, str]]) -> None:
        """Pods (or folders that hold some) have other names now: (old, new)."""
        if not self._pods:
            return
        names = {folder_key(old): new for old, new in pairs}
        moved = {}
        for key, pod in self._pods.items():
            above = key
            while above not in names and above != os.path.dirname(above):
                above = os.path.dirname(above)
            if above in names:
                moved[key] = os.path.normpath(names[above]) + os.path.normpath(pod)[len(above):]
        if moved:
            self._pods = {folder_key(path): path for path in (moved.get(key, pod) for key, pod in self._pods.items())}
            self._save()
            seen = [(folder_key(new), self._seen.pop(key)) for key, new in moved.items() if key in self._seen]
            if seen:
                self._seen.update(seen)
                self._save_seen()
            self._bus.publish(Topics.PODS_CHANGED, path=next(iter(moved.values())))

    # -- what was in them ------------------------------------------------------------------
    def seen(self, path: str) -> dict:
        """What was in a Pod when it was last read (services/pod_info.py: ``facts``), {} if it never was."""
        return self._seen.get(folder_key(path), {})

    def saw(self, facts: Dict[str, dict]) -> None:
        """{Pod: what is in it}. (Nothing is announced: whoever read them knows.)"""
        new = {folder_key(path): f for path, f in facts.items()}
        new = {key: f for key, f in new.items() if key in self._pods and self._seen.get(key) != f}
        if new:
            self._seen.update(new)
            self._save_seen()

    def spelled(self, path: str, right: str) -> None:
        """A list made by an older version, on Windows, has the paths in lower case: this one is really ``right``."""
        key = folder_key(path)
        if self._pods.get(key, right) != right and folder_key(right) == key:
            self._pods[key] = right
            self._save()

    def _save(self) -> None:
        self._store.save(self.all())

    def _save_seen(self) -> None:
        if self._seen_store is not None:
            self._seen_store.save(self._seen)
