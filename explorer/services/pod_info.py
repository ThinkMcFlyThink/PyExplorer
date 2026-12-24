"""
What is in a Pod, and whether its links still lead somewhere (for the Pods window, ui/pods). No Qt.

    info = read_pod("/home/me/Trip")        its items, each with where its original is
    info.missing, info.away, info.own       the links that lead nowhere; to a drive that isn't connected; no links at all
    info.state                              FOUND, or why there is nothing to say about the Pod itself (services/away.py)
    folder_sizes(info, token, known)        what the folders it links to add up to, one after the other
    facts(info, before)                     what is remembered of it (core/pods.py: ``saw``)

A link whose drive isn't connected is not missing: nothing is wrong with it, and it works again when the drive is back.

Windows: a hard link (what a file gets where symbolic links aren't allowed) says nothing about where the file's other
name is; ``other_names`` asks the drive.
"""
from __future__ import annotations

import os
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from heapq import nsmallest
from typing import Callable, Dict, List, Optional, Tuple

from ..core.fileinfo import FileEntry
from ..core.paths import outermost
from ..core.platform_info import IS_WINDOWS
from ..core.pods import MARKER
from ..core.tasks import CancelToken
from .away import AWAY, CLOSED, FOUND, MISSING, Drives, lost

OWN = "own"                                    # not a link: saved straight into the Pod
NOT_OURS = {MARKER, "desktop.ini", "Thumbs.db", ".directory", ".DS_Store"}      # made by the system, not put there by anyone
STATES = (MISSING, CLOSED, AWAY, FOUND, OWN)
FEW = 4                                        # pictures on a card
SHOWS_BEST = {"image": 0, "video": 0, "document": 1, "folder": 2}


@dataclass
class PodItem:
    entry: FileEntry                           # as it is in the Pod
    state: str
    original: str = ""                         # what it leads to ("": itself, or a hard link that doesn't tell)
    note: str = ""                             # AWAY: the drive. CLOSED: why it can't be read

    @property
    def is_link(self) -> bool:
        return self.state != OWN

    @property
    def folder(self) -> str:
        """Where the original is."""
        return os.path.dirname(self.original)


@dataclass
class PodInfo:
    path: str
    state: str = FOUND
    note: str = ""
    items: List[PodItem] = field(default_factory=list)
    made: float = 0.0
    changed: float = 0.0

    @cached_property
    def _by_state(self) -> Dict[str, List[PodItem]]:
        out: Dict[str, List[PodItem]] = {state: [] for state in STATES}
        for item in self.items:
            out[item.state].append(item)
        return out

    @property
    def found(self) -> List[PodItem]:
        return self._by_state[FOUND]

    @property
    def missing(self) -> List[PodItem]:
        return self._by_state[MISSING]

    @property
    def away(self) -> List[PodItem]:
        return self._by_state[AWAY]

    @property
    def closed(self) -> List[PodItem]:
        return self._by_state[CLOSED]

    @property
    def own(self) -> List[PodItem]:
        return self._by_state[OWN]

    @cached_property
    def links(self) -> int:
        return sum(1 for item in self.items if item.is_link)

    @cached_property
    def drives(self) -> List[str]:
        """That aren't connected, the one with most of the originals first."""
        return [name for name, _count in Counter(item.note for item in self.away).most_common()]

    @cached_property
    def places(self) -> List[str]:
        """The folders the originals are in, the one with most of them first."""
        return [folder for folder, _count in Counter(i.folder for i in self.items if i.is_link and i.original).most_common()]


    @cached_property
    def first(self) -> List[PodItem]:
        """The few that show best what is in it: pictures, then documents, folders, and the rest."""
        there = (item for item in self.items if item.state not in (MISSING, CLOSED))
        return nsmallest(FEW, there, key=lambda item: (SHOWS_BEST.get(item.entry.category, 3), item.entry.name.lower()))


# -- reading --------------------------------------------------------------------------------
def read_pod(path: str, drives: Optional[Drives] = None, token: Optional[CancelToken] = None) -> PodInfo:
    """(Worker thread: it asks every original whether it is there.)"""
    from ..vfs.local import LocalFileSystem
    drives = drives or Drives()
    info = PodInfo(path)
    try:
        entries = [e for e in LocalFileSystem().list_dir(path) if e.name not in NOT_OURS]
        info.changed = os.stat(path).st_mtime
    except OSError as exc:
        info.state, info.note = lost(path, drives, exc)
        return info
    try:
        info.made = os.lstat(os.path.join(path, MARKER)).st_mtime
    except OSError:                                          # (its marker was deleted. It is still a folder with links)
        pass
    for entry in entries:
        if token is not None:
            token.check()
        info.items.append(_look(entry, drives))
    return info


def _look(entry: FileEntry, drives: Drives) -> PodItem:
    if not entry.is_link:
        others = other_names(entry.path) if IS_WINDOWS and not entry.is_dir else None
        return PodItem(entry, OWN) if others is None else PodItem(entry, FOUND, others[0] if others else "")
    original = leads_to(entry.path, (entry.extra or {}).get("link_target", ""))
    try:
        os.stat(entry.path)
        return PodItem(entry, FOUND, original)
    except OSError as exc:
        state, note = lost(original or entry.path, drives, exc)
    if state != FOUND:
        entry.size = 0                                       # (what is listed is the link's own)
    return PodItem(entry, state, original, note)


def leads_to(link: str, target: str) -> str:
    """What a link says, as a whole path."""
    if target.startswith(("\\\\?\\UNC\\", "\\??\\UNC\\")):   # (Windows writes them in its own way)
        target = "\\\\" + target[8:]
    elif target.startswith(("\\\\?\\", "\\??\\")):
        target = target[4:]
    return os.path.normpath(os.path.join(os.path.dirname(link), target)) if target else ""


def other_names(path: str) -> Optional[List[str]]:
    """Windows: the other names of a file with several, [] if the drive won't tell, None if this is its only one."""
    try:
        if os.stat(path).st_nlink < 2:
            return None
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        names = [drive + name for name in _names_on_drive(path)]
    except (OSError, AttributeError, ValueError):
        return []
    here = os.path.normcase(os.path.abspath(path))
    return [name for name in names if os.path.normcase(name) != here]


def _names_on_drive(path: str) -> List[str]:
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    first, following, close = kernel.FindFirstFileNameW, kernel.FindNextFileNameW, kernel.FindClose
    first.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR]
    first.restype = wintypes.HANDLE
    following.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR]
    following.restype = wintypes.BOOL
    close.argtypes = [wintypes.HANDLE]
    room = 32768                                              # (as long as a path can be)
    text = ctypes.create_unicode_buffer(room)
    handle = first(path, 0, ctypes.byref(wintypes.DWORD(room)), text)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return []
    names = [text.value]
    try:
        while len(names) < 1024 and following(handle, ctypes.byref(wintypes.DWORD(room)), text):
            names.append(text.value)
    finally:
        close(handle)
    return names


# -- how big --------------------------------------------------------------------------------
def folder_sizes(info: PodInfo, token: CancelToken, known: Dict[str, int],
                 skip: Callable[[str], bool] = lambda folder: False) -> Dict[str, int]:
    """{folder: bytes} of each folder in the Pod that is there (its original; one that is no link: itself), except those
    to ``skip``. ``known``: what was worked out before, and what is now is put in it."""
    from ..vfs.local import LocalFileSystem
    from .walker import folder_size
    fs, out = LocalFileSystem(), {}
    for item in info.found + info.own:
        folder = item.original or item.entry.path
        if not item.entry.is_dir or skip(folder):
            continue
        if folder not in known:
            size = folder_size(fs, folder, token)[0]
            token.check()                                     # (stopped half-way: it isn't its size)
            known[folder] = size
        out[folder] = known[folder]
    return out


def total_size(info: PodInfo, folders: Dict[str, int]) -> Tuple[int, bool]:
    """(bytes, is that all?) of the originals, each counted once: not again what is in a folder that is linked too."""
    sizes = {(item.original or item.entry.path): folders.get(item.original or item.entry.path) if item.entry.is_dir
             else item.entry.size for item in info.found + info.own}
    counted = [sizes[path] for path in outermost(sizes)]
    return sum(size for size in counted if size is not None), None not in counted


# -- what is remembered ------------------------------------------------------------------------
SEEN_EVERY = 6 * 3600                                         # seconds: no need to write it down more often


def facts(info: PodInfo, before: dict, size: Optional[Tuple[int, bool]] = None) -> dict:
    """What is to be known of a Pod when it can't be read, or hasn't been yet. ``size``: total_size, if it was worked
    out now; else it is what it was ``before`` (size_is_old says whether that still holds)."""
    now = time.time()
    new = {"links": info.links, "missing": len(info.missing), "own": len(info.own), "made": round(info.made),
           "changed": round(info.changed), "first": [[item.entry.name, item.entry.is_dir] for item in info.first]}
    if size is not None:
        new |= {"size": size[0], "whole": size[1], "size_at": round(now), "size_of": new["changed"]}
    else:
        new |= {key: before[key] for key in ("size", "whole", "size_at", "size_of") if key in before}
    same = all(before.get(key) == value for key, value in new.items())
    new["at"] = before["at"] if same and now - before.get("at", 0) < SEEN_EVERY else round(now)
    return new


def size_is_old(seen: dict, info: PodInfo, after: float = 24 * 3600) -> bool:
    """Is it time to work out again how big it is?"""
    return "size" not in seen or seen.get("size_of") != round(info.changed) or time.time() - seen.get("size_at", 0) > after
