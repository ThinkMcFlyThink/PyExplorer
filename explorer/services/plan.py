"""
A plan: what is to happen to which files, worked out before anything is touched. No Qt.

    maker = PlanMaker(old)                                  old: where replaced and removed files go
    maker.copy(folder, source, version, to, rel, there)     ...and make_folder, rename, remove, in any order
    plan = maker.plan()
    engine.start_plan("sync", title, folders, lambda transfer: plan)

One list does for all of it. A plan's FileItems are what is shown first (ui/plan/), what the copy engine then
does (transfer_engine.py), what Transfers lists meanwhile, and what History keeps, to undo it (plan_undo.py).
Sync, merging copies of a folder, extracting and renaming (bulk_rename.py) all go this way. What each kind of change is called,
and its colour: core/changes.py.

Nothing is left to chance: an item says what it expects to find where it goes (this size and this date, or
nothing at all). What changed since the plan was made is left as it is.
"""
from __future__ import annotations

import os
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Set, Tuple

from ..core.changes import DELETE, NEW, OVERWRITE, kind_of
from ..core.paths import folder_of
from ..core.transfer_model import GOOD, INSIDE_FAILED, FileItem, Transfer
from .lineup import inode_of
from .old_versions import IN_TRASH, OldVersions


@dataclass
class Leg:
    """Files of one transfer that go to one place: ``files`` one after the other, each folder before
    what it holds. The order of those that are still to come may change on the way (core/transfer_order.py)."""
    dest: str
    sources: List[str]                               # where they come from (which disks: how many at once)
    files: List[FileItem]
    first: int = 0                                   # the place of the first one in the transfer's whole list
    found: Optional[List[FileItem]] = None           # ``files`` as they were found, before they were put in order
    taken: int = 0                                   # so many of them were begun
    made: List[FileItem] = field(default_factory=list)       # the folders that weren't there before
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def one_by_one(self) -> Iterator[Tuple[int, FileItem]]:
        """(its place in the transfer's whole list, the file): each time the next one by then."""
        while True:
            with self.lock:
                n = self.taken
                if n >= len(self.files):
                    return
                f, self.taken = self.files[n], n + 1
            yield self.first + n, f

    def put_in_order(self, arrange: Callable[[List[FileItem]], List[FileItem]]) -> None:
        """Those that are still to come. ``arrange``: given them as they were found."""
        with self.lock:
            begun, found = self.files[:self.taken], self.found or self.files
            if begun:
                gone = set(map(id, begun))
                self.files = begun + arrange([f for f in found if id(f) not in gone])
            else:
                self.files = arrange(found)
            self.found = found


class Seen(NamedTuple):
    """What a file is like where it arrived."""
    size: int
    mtime: float
    inode: Optional[int] = None                      # its number on this computer (lineup.inode_of)


@dataclass
class Plan:
    """What a transfer does that isn't simply "these items into that folder"."""
    legs: List[Leg] = field(default_factory=list)
    removals: List[Tuple[str, FileItem]] = field(default_factory=list)     # (the folder being synchronised, what goes)
    old: Optional[OldVersions] = None                # where replaced and removed files go (None: nowhere)
    whole: Optional[Callable[[FileItem], None]] = None     # before a folder goes with all that is in it: OSError if
                                                           # there is something in it that wasn't compared
    changed: List[str] = field(default_factory=list)       # folders to show anew
    listed: Optional[Callable[[List[FileItem]], None]] = None      # (worker thread) before anything is done, with
                                                           # all its files in the order they will be done in
    finished: Optional[Callable[[Transfer, Dict[str, Seen]], None]] = None     # (worker thread) once it has ended,
                                                           # however it did, with what arrived
    note: Optional[Callable[[FileItem], dict]] = None      # what History should keep about one of them besides
    about: dict = field(default_factory=dict)              # ...and about all of it
    own: Optional[Callable[[Transfer], None]] = None       # work that isn't copying file by file (an archive that is
    own_files: List[FileItem] = field(default_factory=list)        # extracted): it goes through these, marks each, and
    own_needs: Tuple[str, int] = ("", 0)                   # calls checkpoint() and count(). (Folder, bytes) it will take

    def files(self) -> List[FileItem]:
        """All of them, in the order they are done."""
        return [*self.own_files, *(f for leg in self.legs for f in leg.files), *(f for _root, f in self.removals)]


class PlanMaker:
    """Collects what is to be done, and puts it in the order it can be done in: in each folder the new folders,
    what is renamed, what is copied - and last of all what goes. (The engine lets nothing go unless all the rest
    went well.) ``root``: the folder that is synchronised, or merged into; ``rel``: the way to the item, for the list."""

    def __init__(self, old: Optional[OldVersions] = None) -> None:
        self._old = old
        self._parts: Dict[str, Tuple[List[FileItem], List[FileItem], List[FileItem]]] = {}
        self._sources: Dict[str, Dict[str, None]] = defaultdict(dict)      # (a dict: no two, and in order)
        self._removals: List[Tuple[str, FileItem]] = []
        self._changed: Set[str] = set()

    def _add(self, root: str, part: int, item: FileItem) -> FileItem:
        self._parts.setdefault(root, ([], [], []))[part].append(item)
        self._shows(root, item.dst)
        return item

    def _shows(self, root: str, path: str) -> None:
        """The folder ``path`` is in will look different."""
        folder = folder_of(path)
        self._changed.add(root if len(folder) <= len(root) < len(path) else folder)      # (written as it was given)

    def make_folder(self, root: str, path: str, rel: str) -> FileItem:
        return self._add(root, 0, FileItem("", path, rel, 0, True, "mkdir", exact=True))

    def rename(self, root: str, there, to: str, rel: str, is_dir: bool = False) -> FileItem:
        """``there``: what it is like now (path, size, mtime)."""
        self._shows(root, there.path)
        return self._add(root, 1, FileItem(there.path, to, rel, there.size, is_dir, "rename", exact=True,
                                           expect=None if is_dir else (there.size, there.mtime)))

    def copy(self, root: str, source: str, new, to: str, rel: str, there=None) -> FileItem:
        """``new``: the version that is copied, from ``source``. ``there``: the one it replaces, if it does."""
        self._sources[root][source] = None
        return self._add(root, 2, FileItem(new.path, to, rel, new.size, replace=there is not None, mtime=new.mtime,
                                           exact=True, expect=(there.size, there.mtime) if there is not None else None))

    def remove(self, root: str, path: str, rel: str, there=None, is_dir: bool = False) -> FileItem:
        """``there``: what was seen of a file. A folder goes with all that is in it (see Plan.whole)."""
        seen = (there.size, there.mtime) if there is not None and not is_dir else None
        return self._goes(root, FileItem(path, "", rel, seen[0] if seen else 0, is_dir, "remove", expect=seen))

    def remove_emptied(self, root: str, path: str, rel: str) -> FileItem:
        """A folder that has nothing in it any more, once what goes before it has gone."""
        return self._goes(root, FileItem(path, "", rel, 0, True, "mkdir"))

    def _goes(self, root: str, item: FileItem) -> FileItem:
        self._shows(root, item.src)
        self._removals.append((root, item))
        return item

    def plan(self, **more) -> Plan:
        """``more``: the other fields of Plan."""
        legs = [Leg(root, list(self._sources[root]) or [root], folders + renames + copies)
                for root, (folders, renames, copies) in self._parts.items()]
        return Plan(legs, self._removals, self._old, changed=sorted(self._changed - {""}), **more)


class OwnToken:
    """For ``Plan.own``: a token that whatever does the work looks at now and then. It waits there while the transfer
    is paused, and is stopped (Cancelled) once it was cancelled."""

    def __init__(self, engine, transfer: Transfer) -> None:
        self._engine, self._transfer = engine, transfer

    def check(self) -> None:
        self._engine.checkpoint(self._transfer)

    @property
    def cancelled(self) -> bool:
        self.check()
        return False


# ----------------------------------------------------------------------------------------------------
# Afterwards
# ----------------------------------------------------------------------------------------------------
def arrived(files: Iterable[FileItem], resolve: Callable) -> Dict[str, Seen]:
    """What the files that were made, or renamed, are like now. A server is asked for a folder at a time."""
    out: Dict[str, Seen] = {}
    folders: Dict[str, List[str]] = defaultdict(list)
    for f in files:
        if f.is_dir or not f.dst or f.state not in GOOD or f.action == "remove":
            continue
        fs = resolve(f.dst)
        if not fs.is_local:
            folders[fs.parent(f.dst) or f.dst].append(f.dst)
            continue
        try:
            st = os.stat(f.dst)
            out[f.dst] = Seen(st.st_size, st.st_mtime, inode_of(st))
        except OSError:
            pass
    for folder, paths in folders.items():
        try:
            there = {e.path: e for e in resolve(folder).list_dir(folder)}
        except OSError:
            continue
        out.update((path, Seen(there[path].size, there[path].mtime)) for path in paths if path in there)
    return out


def what_was_done(files: Iterable[FileItem], there: Dict[str, Seen], keeps: bool = True,
                  note: Optional[Callable[[FileItem], dict]] = None) -> List[dict]:
    """For History (core/file_history.py): an item for each thing that was done, in the order it was, with what
    it takes to undo it (plan_undo.py):

        act                 what happened to it: one of core/changes.py
        src, dst, dir       from where, to where, is it a folder?
        size, mtime         what arrived: it is only taken back if it is still like that
        bin | kept          where the old version is: its id in the trash ("": the system didn't say) | a path
        blocked             why it can't be undone

    ``keeps``: old versions are kept somewhere."""
    out = []
    for f in files:
        if f.state not in GOOD and not (f.is_dir and f.state == INSIDE_FAILED):
            continue
        kind = kind_of(f)
        if kind == OVERWRITE and keeps and not f.kept:
            kind = NEW                                       # (there was nothing to replace any more)
        gone = kind == DELETE
        item = {"act": kind, "src": f.src or None, "dst": None if gone else f.dst, "dir": f.is_dir}
        seen = there.get(f.dst) if kind in (NEW, OVERWRITE) and not f.is_dir else None
        if seen is not None:
            item["size"], item["mtime"] = seen.size, seen.mtime
        if kind == OVERWRITE or gone and f.action == "remove":
            if f.kept.startswith(IN_TRASH):
                item["bin"] = f.kept[len(IN_TRASH):]
            elif f.kept:
                item["kept"] = f.kept
            else:
                item["blocked"] = "It wasn't kept" if gone else "The old version wasn't kept"
        if note is not None:
            item.update(note(f))
        out.append(item)
    return out
