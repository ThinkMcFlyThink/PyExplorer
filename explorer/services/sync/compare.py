"""
What differs between the folders, and what a sync does about it. No Qt.

    found = read(setup, sides, memories, token, report)     (a worker thread) reads the folders and works it out
    found.top                     an Item for the folders themselves; below it one for each file and folder
    found.choose(items, 1)        use the version of folder B everywhere. LEAVE: leave them alone;
                                  None: back to what was worked out
    found.decide_again()          after a change of ``setup``: two-way, mirror, whose changes...
    found.totals, found.counts    what changes in each folder; how many items there are of each kind

An item's ``kind``
------------------
    same        the same everywhere
    new         copied to the folders that don't have it            these four (core/changes.py): something
    overwrite   an older (or not chosen) version is replaced        happens, and ``acts`` says what in each
    rename      gets the name it got in another folder              folder
    delete      gone from one folder, so deleted in the others
    decide      changed in more than one folder: you choose
    skip        left alone, and ``why``
    out         on the list of what is left out

Two-way goes by the memory of the last sync (memory.py): a file that isn't what it was has changed, one
that isn't there any more was deleted. Without a memory nothing is known about before: what is in one
folder only is new, and where two versions differ you choose. So the first sync never deletes anything.

Left alone, always: links; what can't be read, and everything missing in a folder that can't; a file
here that is a folder there; two names in one folder that differ only in capitals, unless every one of
the folders can tell them apart; names one of the folders can't hold. Another drive mounted inside a
folder isn't entered: were it not plugged in next time, its files would look deleted.

A file that was renamed or moved is, to a comparison, a file that is gone and a new one. They are taken
for one if the new one has the size and the date of the one that is gone, AND it is the same file on the
disk, or has the same name in another folder, or the same beginning and end.
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from typing import Callable, Dict, Hashable, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

from ...core.changes import DECIDE, DELETE, DOES_SOMETHING, NEW, OVERWRITE, RENAME, SKIP
from ...core.cloud import ONLINE
from ...core.formatting import human_size, reason
from ...core.pace import by_turns
from ...core.paths import is_inside, name_problem
from ...core.patterns import Patterns
from ...core.platform_info import IS_LINUX, IS_WINDOWS
from ...core.sorting import natural_key
from .. import hashing
from ..disk_kind import disk_of
from ..lineup import UNREADABLE, Entry, Side, Version, line_up, read_checksums
from ..old_versions import BIN
from ..safe_replace import SAME_TIME, is_temporary
from .memory import MARKER, Memories, Memory, Seen
from .model import BY_CONTENT, LETTERS, MIRROR, NEWEST, TWO_WAY, UPDATE, SyncSetup, problem_with

SAME, OUT = "same", "out"
KINDS = (NEW, OVERWRITE, RENAME, DELETE, DECIDE, SAME, SKIP, OUT)
CHANGES = (NEW, OVERWRITE, RENAME, DELETE, DECIDE)
_STRONGEST = (DELETE, OVERWRITE, NEW, RENAME)                # what an item is called when several things happen to it

LEAVE = -1                                                   # a choice: leave it alone
NUMBER = (1 << 64) - 1                                       # (of lineup.inode_of: without the device, whose number changes)
CAPITALS = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "f2fs", "tmpfs", "reiserfs", "jfs", "bcachefs", "overlay"}
FAT = {"vfat", "msdos", "fat", "fat32"}                      # they keep local time: an hour off after the clocks change
WINDOWS_NAMES = FAT | {"exfat", "smb"}                       # ...and they refuse names with : or ? in them
MANY = 10                                                    # files deleted: from here on half of a folder is "much"
FEW = 1000                                                   # items chosen at once that are worked out right away


class Item(Entry):
    """A file or folder, and what happens to it."""
    __slots__ = ("kind", "acts", "src", "why", "choice", "seen", "was", "into", "sums", "twins")

    def __init__(self, rel: str, name: str, is_dir: bool, versions: List[Optional[Version]], parent=None) -> None:
        super().__init__(rel, name, is_dir, versions, parent)
        self.kind = SAME
        self.acts: Optional[List[str]] = None        # what happens in each folder ("": nothing); None: nothing anywhere
        self.src = -1                                # whose version is used
        self.why = ""                                # ...it is left alone
        self.choice: Optional[int] = None            # yours: a folder's version, or LEAVE
        self.seen: Optional[Tuple[Seen, ...]] = None # what it was in each folder after the last sync
        self.was: Optional["Item"] = None            # renamed: the item that gets this one's name
        self.into: Optional["Item"] = None           # ...and for that one: this
        self.sums: Optional[List[List[int]]] = None  # (a folder) for each side [files that change, that go]; [to decide]
        self.twins: Optional[Set[int]] = None        # folders that have the same version for sure: it was copied

    def act(self, i: int) -> str:
        return self.acts[i] if self.acts is not None else ""

    def older(self, i: int) -> bool:
        """What replaces it in folder ``i`` is older than what is there."""
        there, v = self.versions[i], self.versions[self.src]
        return there.mtime > v.mtime and not self.same_time(there.mtime, v.mtime)

    @property
    def counted(self) -> bool:
        """Does it count as something that happens? A folder does only by itself: with nothing in it that does."""
        return self.kind in CHANGES and (not self.is_dir or self.sums is None or not any(map(any, self.sums)))


class FatItem(Item):
    """One of the folders is on a FAT drive: exactly an hour apart is the same time."""
    __slots__ = ()

    @staticmethod
    def same_time(a: float, b: float) -> bool:
        apart = abs(a - b)
        return apart <= SAME_TIME or abs(apart - 3600) <= SAME_TIME


class Total:
    """What changes in one of the folders."""
    __slots__ = (NEW, OVERWRITE, RENAME, DELETE, "copy", "older", "files_gone")

    def __init__(self) -> None:
        self.new = self.overwrite = self.rename = self.delete = 0       # files, and folders with nothing in them
        self.files_gone = 0                                             # ...of the deleted ones
        self.copy = 0                                                   # bytes copied there
        self.older = 0                                                  # replaced by a version older than it

    def __bool__(self) -> bool:
        return bool(self.new or self.overwrite or self.rename or self.delete)

    def counts(self) -> Dict[str, int]:
        return {kind: getattr(self, kind) for kind in DOES_SOMETHING}


# ======================================================================
# Reading
# ======================================================================
def read(setup: SyncSetup, sides: Sequence[Side], memories: Memories, token=None,
         report: Optional[Callable[[str], None]] = None) -> "Comparison":
    """Reads the folders (and the files, if ``setup`` compares by content). Raises OSError if one of them
    can't be read, Cancelled, or ValueError if they can't be synchronised at all."""
    problem = problem_with([side.root for side in sides])
    if problem:
        raise ValueError(problem)
    for i, side in enumerate(sides):
        if side.fs.read_only:
            raise OSError(f"Nothing can be changed in {LETTERS[i]}: {side.root}")
        try:
            side.fs.stat(side.root)
        except FileNotFoundError:
            raise OSError(f"{LETTERS[i]} isn't there: {side.root}. Is its drive plugged in?") from None
        except OSError as exc:
            raise OSError(f"{LETTERS[i]} can't be read: {side.root} ({reason(exc)})") from exc
    local = [i for i, side in enumerate(sides) if side.fs.is_local]
    problem = problem_with([os.path.realpath(sides[i].root) for i in local], [LETTERS[i] for i in local]) if len(local) > 1 else ""
    if problem:                                              # (one of them reached through a link)
        raise ValueError(problem)
    tell = report or (lambda text: None)
    systems = [_system(side) for side in sides]
    key = way_key(all(s in CAPITALS for s in systems))
    lined = line_up(sides, token, FatItem if any(s in FAT for s in systems) else Item, key, "/",
                    Patterns(setup.leave_out), ours, True,
                    lambda n, path: tell(f"{n:,} items · {path}"), natural_key)
    found = Comparison(setup, sides, lined.top, lined.unread, memories.find(sides, key), systems, key)
    if setup.compare == BY_CONTENT:
        found.read_contents(token, tell)
    tell("Working out what to do…")
    found.decide_all(token)
    return found


def _system(side: Side) -> str:
    if not side.fs.is_local:
        return side.fs.scheme
    if IS_LINUX:
        return disk_of(side.root).system.lower()
    return disk_of(side.root).system.lower() if IS_WINDOWS else "apfs"


def ours(name: str) -> bool:
    """Files of PyExplorer's own, which take no part and aren't shown."""
    return name in (MARKER, BIN) or is_temporary(name)


def way_key(capitals: bool) -> Callable[[str], str]:
    """How names (and ways) are written to compare them: accents in one way - macOS splits them - and
    capitals only where every one of the folders tells them apart."""
    if capitals:
        return lambda name: name if name.isascii() else unicodedata.normalize("NFC", name)
    return lambda name: name.casefold() if name.isascii() else unicodedata.normalize("NFC", name).casefold()


class Comparison:
    def __init__(self, setup: SyncSetup, sides: Sequence[Side], top: Item, unread: List[Tuple[int, str, str]],
                 memory: Memory, systems: Sequence[str], key: Callable[[str], str]) -> None:
        self.setup = setup
        self.sides = list(sides)
        self.top = top
        self.unread = unread
        self.memory = memory
        self.files = 0                                       # files compared
        self.alike = 0                                       # files that differ only in their date: the same, perhaps?
        self.counts: Dict[str, int] = dict.fromkeys(KINDS, 0)
        self.totals: List[Total] = []
        self._differ: List[Item] = []                        # what isn't simply the same everywhere, folders first
        self._known: Set[int] = set()                        # ...their ids
        self._key = key
        self._mates: Dict[int, Item] = {}                    # the other half of a renamed file that you chose something for
        self._closed: Dict[Tuple[int, int], str] = {}        # (folder, side) -> why nothing can go into it there
        self._windows_names = [s in WINDOWS_NAMES or side.fs.is_local and IS_WINDOWS for s, side in zip(systems, sides)]
        self.hidden: List[Tuple[str, Tuple[Seen, ...]]] = [] # remembered, but nothing is known about it now: see below
        if memory.items:
            shut = []
            for item in top.walk():
                seen = memory.items.pop(key(item.rel), None)
                if seen is not None and bool(seen) != item.is_dir:       # (a folder now, a file then: not the same thing)
                    item.seen = seen
                if item.is_dir and any(v is not None and v.odd for v in item.versions):
                    shut.append(key(item.rel) + "/")
            # (What is left over isn't anywhere any more - unless it is in a folder that couldn't be read.)
            self.hidden = [(way, seen) for way, seen in memory.items.items() if any(way.startswith(s) for s in shut)]
            memory.items = {}                                # (each item has its own now)

    @property
    def count(self) -> int:
        return len(self.sides)

    @property
    def differing(self) -> Sequence[Item]:
        """What isn't simply the same everywhere, each folder before what it holds."""
        return self._differ

    def much_goes(self, i: int) -> str:
        """Would a sync delete so much of folder ``i`` that it had better be asked about? In words, or ""."""
        gone, there = self.totals[i].files_gone, self.there[i]
        if gone and (gone >= there or gone >= MANY and gone * 2 >= there):
            return f"{gone:,} of the {there:,} files in {LETTERS[i]}"
        return ""

    def read_contents(self, token=None, tell: Callable[[str], None] = lambda text: None) -> None:
        """The checksums of all files that are there with the same size in more than one of the folders."""
        jobs = []
        for item in self.top.walk():
            if item.is_dir or item.left_out or item.clash:
                continue
            for group in item.size_groups():
                versions = [item.versions[i] for i in group]
                if len(group) > 1 and versions[0].size and not any(v.odd or v.cloud == ONLINE for v in versions):
                    jobs += [(self.sides[i], item.versions[i]) for i in group]
        read_checksums(jobs, token, lambda done, total: tell(f"Comparing contents: {human_size(done)} of {human_size(total)}"))
        for _side, v in jobs:
            if v.digest is not None and v.digest.startswith(UNREADABLE):
                v.odd, v.digest = "It can't be read", None

    # ==================================================================
    # Deciding
    # ==================================================================
    def decide_all(self, token=None) -> None:
        """Looks at everything once, and remembers what isn't the same everywhere."""
        self._differ = []
        self.files = 0
        self.there = [0] * self.count                        # files in each folder
        everywhere = range(self.count)
        for item in self.top.walk():
            if token is not None:
                token.check()
            if item.is_dir:
                item.sums = [[0, 0] for _ in everywhere] + [[0]]
                if item is self.top:
                    continue
            versions = item.versions
            if not item.is_dir and not item.left_out:
                self.files += 1
                for i in everywhere:
                    if versions[i] is not None:
                        self.there[i] += 1
            if not (item.left_out or item.clash or any(v is None or v.odd for v in versions)) and \
                    (item.is_dir or self._one_version(item)):
                if item.kind != SAME:                        # (after a sync)
                    item.was = item.into = None
                    self._set(item, SAME)
                continue                                     # (the same everywhere, whatever the setup says)
            self._differ.append(item)
        self._known = {id(item) for item in self._differ}
        self.decide_again(token)

    def decide_again(self, token=None, look: bool = True) -> None:
        """Works out anew what to do about what isn't the same. Your choices stay. ``look``: files may be
        read, to tell whether one was renamed (in a worker thread, then)."""
        self.counts = dict.fromkeys(KINDS, 0)
        self.totals = [Total() for _ in self.sides]
        self.alike = 0
        folders = []
        for item in by_turns(self._differ):
            item.was = item.into = None
            up = item.parent
            while up is not None and up.sums is not None and any(map(any, up.sums)):
                up.sums = [[0, 0] for _ in self.sides] + [[0]]
                up = up.parent
        for item in by_turns(self._differ):
            if item.is_dir:
                folders.append(item)
            else:
                self._decide_file(item)
        if self.setup.mode != UPDATE:
            self._find_renames(token, look)
        for item in by_turns(self._differ):
            if not item.is_dir:
                self._count(item, 1)
        for item in reversed(folders):                       # (from the bottom up: what is in them is decided)
            self._decide_folder(item)
            self._count(item, 1)
        self.counts[SAME] = sum(1 for item in by_turns(self.top.walk()) if not item.is_dir and item.kind == SAME and item.into is None)

    # -- files ------------------------------------------------------------------------------------
    def _unchanged(self, item: Item, i: int) -> bool:
        """Is it, in folder ``i``, what it was after the last sync?"""
        v = item.versions[i]
        return v is not None and item.seen is not None and len(item.seen) > i and item.seen[i][0] == v.size and \
            item.same_time(item.seen[i][1], v.mtime)

    def _versions(self, item: Item) -> List[Optional[tuple]]:
        """Which folders have the same version of it. Compared by date, two that are both what they were
        after the last sync are the same, whatever their dates say (some servers don't keep them)."""
        ids = item.content_ids()
        if self.setup.compare != BY_CONTENT and item.seen:
            still = [i for i in item.present if self._unchanged(item, i)]
            for i in still[1:]:
                ids = [ids[still[0]] if x == ids[i] else x for x in ids]
        if item.twins is not None:
            first, *others = sorted(item.twins)
            for i in others:
                ids = [ids[first] if x == ids[i] else x for x in ids]
        return ids

    def _one_version(self, item: Item) -> bool:
        """(It is in every folder.)"""
        first = item.versions[0]
        if self.setup.compare != BY_CONTENT and \
                all(v.size == first.size and item.same_time(v.mtime, first.mtime) for v in item.versions):
            return True                                      # (nearly all of them: no need to look closer)
        ids = self._versions(item)
        return all(x == ids[0] for x in ids)

    def _why_left(self, item: Item) -> str:
        """Why it can't take part, or ""."""
        if item.clash:
            files = [c for c in item.parent.children if c is not item and self._key(c.name) == self._key(item.name)]
            if any(c.is_dir != item.is_dir for c in files):
                return "It is a file in one folder and a folder in another"
            return "There are two here whose names differ only in capitals, and not every one of the folders can tell them apart"
        for i, v in enumerate(item.versions):
            if v is not None and v.odd:
                return f"{v.odd} in {LETTERS[i]}"
            why = self._why_closed(item.parent, i)
            if why:
                return why
            if v is None and self._windows_names[i]:
                problem = name_problem(item.name, windows=True)
                if problem:
                    return f"It can't have this name in {LETTERS[i]}: {problem}"
        return ""

    def _why_closed(self, folder: Optional[Item], i: int) -> str:
        """Why nothing can be put into ``folder`` in side ``i``, or be known about what is in it there. ("": it can.)"""
        chain = []
        while folder is not None and (id(folder), i) not in self._closed:
            chain.append(folder)
            folder = folder.parent
        why = self._closed[(id(folder), i)] if folder is not None else ""
        for folder in reversed(chain):                       # (from the top down)
            v = folder.versions[i]
            if not why and folder.clash:
                why = f"“{folder.name}”, the folder it is in, is left alone"
            elif not why and v is not None and v.odd:        # is it there, or not? Nobody knows
                why = f"“{folder.name}”, the folder it is in, can't be looked into in {LETTERS[i]}: {v.odd}"
            elif not why and v is None and self._windows_names[i]:
                problem = name_problem(folder.name, windows=True)
                why = f"“{folder.name}”, the folder it is in, can't have this name in {LETTERS[i]}: {problem}" if problem else ""
            self._closed[(id(folder), i)] = why
        return why

    def _set(self, item: Item, kind: str, acts: Optional[List[str]] = None, src: int = -1, why: str = "") -> None:
        item.kind, item.acts, item.src, item.why = kind, acts, src, why

    def _spread(self, item: Item, src: int, ids: List[Optional[tuple]]) -> None:
        """``src``'s version everywhere - or nowhere, if it has none."""
        acts = ["" if x == ids[src] else DELETE if ids[src] is None else NEW if x is None else OVERWRITE for x in ids]
        self._set(item, next((k for k in _STRONGEST if k in acts), SAME), acts, src)

    def _decide_file(self, item: Item) -> None:
        if item.left_out:
            self._set(item, OUT)
            return
        why = self._why_left(item)
        if why:
            self._set(item, SKIP, why=why)
            return
        if item.choice == LEAVE:
            self._set(item, SKIP, why="You chose to leave it alone")
            return
        ids = self._versions(item)
        if item.choice is not None and item.choice < self.count:
            self._spread(item, item.choice, ids)
        elif self.setup.mode == TWO_WAY:
            self._two_way(item, ids)
        elif self.setup.mode == MIRROR:
            self._spread(item, self.setup.source, ids)
        else:
            self._update(item, ids)

    def _two_way(self, item: Item, ids: List[Optional[tuple]]) -> None:
        versions = item.versions
        there = item.present
        newest = max(there, key=lambda i: versions[i].mtime)
        kinds = {ids[i] for i in there}
        if not (self.memory.sure and item.seen):             # nothing is known about before
            if len(kinds) == 1:
                self._spread(item, self._nearest(there), ids)
                return
            why = "It differs, and it isn't known what was changed: these folders haven't been synchronised yet" \
                if not self.memory.sure else "There is a new file of this name in more than one folder"
            changed = there
        else:
            changed = [i for i in there if not self._unchanged(item, i)]
            gone = [i for i in range(self.count) if i not in there]
            if not changed and gone:
                self._spread(item, gone[0], ids)             # deleted
                return
            if changed and not gone and len({ids[i] for i in changed}) == 1:
                self._spread(item, self._nearest(changed), ids)
                return
            why = f"Changed in {_and(changed)}, deleted in {_and(gone)}" if gone else f"Changed in {_and(changed)}" if changed \
                else "What is in it differs, though its size and date are what they were"
        if self.setup.rule == NEWEST and \
                not any(ids[i] != ids[newest] and item.same_time(versions[i].mtime, versions[newest].mtime) for i in there):
            self._spread(item, newest, ids)
            return
        if len({versions[i].size for i in there}) == 1 and len(there) > 1 and self.setup.compare != BY_CONTENT:
            self.alike += 1
        self._set(item, DECIDE, why=why)

    def _update(self, item: Item, ids: List[Optional[tuple]]) -> None:
        src = self.setup.source
        mine = item.versions[src]
        if mine is None:
            self._set(item, SKIP, why=f"Only in {_and(item.present)}: an update deletes nothing")
            return
        acts, why = [""] * self.count, ""
        for i, v in enumerate(item.versions):
            if ids[i] == ids[src]:
                continue
            if v is None:
                acts[i] = NEW
            elif mine.mtime > v.mtime and not item.same_time(mine.mtime, v.mtime):
                acts[i] = OVERWRITE
            elif item.same_time(mine.mtime, v.mtime):
                why = why or f"Not the same file as in {LETTERS[i]}, but with the same date: which one is newer isn't known"
            else:
                why = why or f"The one in {LETTERS[i]} is newer"
        if any(acts):
            self._set(item, OVERWRITE if OVERWRITE in acts else NEW, acts, src)
        else:
            self._set(item, SKIP, why=why)

    def _nearest(self, among: Sequence[int]) -> int:
        """Of folders with the same version: the one to copy it from."""
        return min(among, key=lambda i: not self.sides[i].fs.is_local)

    # -- files that were renamed or moved -----------------------------------------------------------
    def _find_renames(self, token, look: bool) -> None:
        """A file that is gone and one that is new, and are the same: renamed in the others, not copied.
        (What you chose a version of: only with its other half, see choose.)"""
        gone = [i for i in self._differ if i.kind == DELETE and not i.is_dir]
        new = [i for i in self._differ if i.kind == NEW and not i.is_dir and i.versions[i.src].size]
        if not gone or not new:
            return
        # What both must have in common, by what it is told from. The surest first.
        for sign in (self._mate, self._number, self._name, self._ends):
            by_sign: Dict[Hashable, List[Item]] = defaultdict(list)
            if sign == self._ends:                           # (files are read: only those that can be one at all)
                if not look:
                    sign = self._ends_known
                near = range(-int(SAME_TIME), int(SAME_TIME) + 1)
                both = {(o.versions[_where(o)].size, int(self._when(o)) + d) for o in gone for d in near}
                new = [i for i in new if (i.versions[i.src].size, int(i.versions[i.src].mtime)) in both]
                both = {(i.versions[i.src].size, int(i.versions[i.src].mtime) + d) for i in new for d in near}
                gone = [o for o in gone if (o.versions[_where(o)].size, int(self._when(o))) in both]
            for old in gone:
                found = sign(old, True)
                if found is not None:
                    by_sign[(old.versions[_where(old)].size, found)].append(old)
                if token is not None:
                    token.check()
            left = []
            for item in new:
                v = item.versions[item.src]
                found = sign(item, False) if by_sign else None
                old = next((o for o in by_sign.get((v.size, found), ()) if o.into is None and o.choice == item.choice and
                            item.same_time(self._when(o), v.mtime) and
                            any(o.acts[i] == DELETE and item.acts[i] == NEW for i in range(self.count))), None) \
                    if found is not None else None
                if old is None:
                    left.append(item)
                    continue
                item.was, old.into = old, item
                for i in range(self.count):
                    if old.acts[i] == DELETE and item.acts[i] == NEW:
                        old.acts[i] = item.acts[i] = RENAME
                item.kind = next(k for k in _STRONGEST if k in item.acts)
                if DELETE not in old.acts:
                    old.kind = SAME                          # (it is in the new one's row)
                if token is not None:
                    token.check()
            new = left
            gone = [o for o in gone if o.into is None]

    def _when(self, old: Item) -> float:
        """The date of a file that is gone, where it was renamed: from the memory, if it is in there."""
        return old.seen[old.src][1] if old.seen and len(old.seen) > old.src else old.versions[_where(old)].mtime

    def _mate(self, item: Item, gone: bool) -> Optional[int]:
        """You chose something for a renamed file: its halves were found to be the same then."""
        mate = self._mates.get(id(item))
        return None if mate is None else id(item) if gone else id(mate)

    @staticmethod
    def _number(item: Item, gone: bool) -> Optional[int]:
        """The disk gives a file a number, which it keeps when it is renamed. (Windows doesn't say it in a listing.)"""
        if gone:
            return item.seen[item.src][2] if item.seen and len(item.seen) > item.src else None
        inode = item.versions[item.src].inode
        return inode & NUMBER if inode is not None else None

    @staticmethod
    def _name(item: Item, gone: bool) -> str:
        """The same name in another folder: it was moved. (As sure as any comparison by size and date.)"""
        return item.name

    def _ends(self, item: Item, gone: bool) -> Optional[bytes]:
        """Its first and last 64 KB."""
        i = _where(item) if gone else item.src
        v = item.versions[i]
        if v.sample is None:
            fs = self.sides[i].fs
            try:
                v.sample = hashing.partial_hash(v.path, v.size, None if fs.is_local else fs.open_read)
            except (OSError, ValueError, NotImplementedError):
                return None
        return v.sample

    @staticmethod
    def _ends_known(item: Item, gone: bool) -> Optional[bytes]:
        return item.versions[_where(item) if gone else item.src].sample

    # -- folders --------------------------------------------------------------------------------------
    def _decide_folder(self, item: Item) -> None:
        """What is in it is decided already. It is made where something goes into it, or where it is new
        itself; it goes where it was deleted elsewhere, once nothing is left in it."""
        if item.left_out:
            self._set(item, OUT)
            return
        acts = [""] * self.count
        for i in range(self.count):
            if item.versions[i] is None and any(c.act(i) in (NEW, RENAME) and c.into is None for c in item.children):
                acts[i] = NEW
        why = self._why_left(item)
        setup, choice = self.setup, item.choice
        if not why and choice != LEAVE:
            there = item.present
            gone = [i for i in range(self.count) if item.versions[i] is None]
            if choice is not None and choice < self.count:
                new, goes = item.has(choice), not item.has(choice)
            elif setup.mode == TWO_WAY:
                goes = self.memory.sure and item.seen is not None
                new = not goes
            else:
                new = item.has(setup.source)
                goes = not new and setup.mode == MIRROR
            if new:
                for i in gone:
                    acts[i] = NEW
            elif goes and gone:
                for i in there:
                    if all(c.act(i) == DELETE or c.act(i) == RENAME and c.into is not None or
                           c.versions[i] is None and not c.act(i) for c in item.children):
                        acts[i] = DELETE
        if not any(acts):
            self._set(item, SKIP if why or choice == LEAVE else SAME, why=why or ("You chose to leave it alone" if choice == LEAVE else ""))
            return
        kind = NEW if NEW in acts else DELETE
        src = self._nearest(item.present) if kind == NEW else next(i for i in range(self.count) if item.versions[i] is None)
        self._set(item, kind, acts, src)

    # -- counting ---------------------------------------------------------------------------------------
    def _count(self, item: Item, n: int) -> None:
        """Adds it to the figures (``n`` 1), or takes it out again (-1)."""
        if item.into is not None and item.kind == SAME:      # (counted as the item it becomes)
            return
        if item.is_dir and item.sums is not None and any(map(any, item.sums)):
            return                                           # (what is in it counts)
        if item.is_dir and item.kind == SAME:
            return
        self.counts[item.kind] += n
        if item.acts is not None:
            v = item.versions[item.src]
            for i, act in enumerate(item.acts):
                if not act:
                    continue
                total = self.totals[i]
                setattr(total, act, getattr(total, act) + n)
                if act == DELETE and not item.is_dir:
                    total.files_gone += n
                if act in (NEW, OVERWRITE) and v is not None:
                    total.copy += n * v.size
                if act == OVERWRITE and item.older(i):
                    total.older += n
        elif item.kind != DECIDE:
            return
        up = item.parent
        while up is not None and up.sums is not None:
            if item.kind == DECIDE:
                up.sums[-1][0] += n
            else:
                for i, act in enumerate(item.acts):
                    if act:
                        up.sums[i][1 if act == DELETE else 0] += n
            up = up.parent

    # ==================================================================
    # Your choices
    # ==================================================================
    def may_choose(self, item: Item) -> bool:
        """Can you choose a version of it, or to leave it alone? Not of what can't take part."""
        return item is not self.top and not item.left_out and not self._why_left(item)

    def choose(self, items: Iterable[Item], choice: Optional[int]) -> bool:
        """For those items; a folder stands for all that is in it. (There is nothing to choose for what is the
        same everywhere.) See the top of this file. False: so much has to be worked out again that a worker
        thread should do it - call decide_again()."""
        chosen: Dict[int, Item] = {}
        for item in items:
            for each in item.walk() if item.is_dir else (item,):
                if id(each) in self._known and id(each) not in chosen and self.may_choose(each):
                    chosen[id(each)] = each
        halves = False
        for each in list(chosen.values()):
            mate = each.was or each.into or self._mates.get(id(each))     # (the other half of a renamed file)
            if mate is not None:
                halves = True
                chosen[id(mate)] = mate
                self._mates[id(each)], self._mates[id(mate)] = mate, each
        if halves or len(chosen) > FEW:
            for item in chosen.values():
                item.choice = choice
            if len(self._differ) > FEW * 10:
                return False
            self.decide_again(look=False)
            return True
        # The usual click. It touches these items and the folders they are in, nothing else.
        folders: Dict[int, Tuple[int, Item]] = {}
        for item in chosen.values():
            up = item if item.is_dir else item.parent
            while up is not None and id(up) not in folders:
                folders[id(up)] = up.rel.count("/") if up.rel else -1, up
                up = up.parent
        touched = [f for _depth, f in sorted(folders.values(), key=lambda d: d[0]) if id(f) in self._known]
        files = [item for item in chosen.values() if not item.is_dir]
        for item in touched + files:                         # (out of the figures: the folders first, from the top down)
            self._count(item, -1)
        for item in chosen.values():
            item.choice = choice
        for item in files:
            self._decide_file(item)
            self._count(item, 1)
        for item in reversed(touched):                       # (and in again from the bottom up, as in decide_again)
            self._decide_folder(item)
            self._count(item, 1)
        return True

    def leave_out_too(self, name: str) -> None:
        """One more name for the list of what is left out, without reading the folders again."""
        listed = Patterns([name])
        for item in self.top.walk():
            if item is not self.top and not item.left_out and listed(item.rel, item.name, item.is_dir):
                item.left_out = True
                if item.is_dir:
                    item.children = []
        self.decide_all()

    def forget_choices(self) -> None:
        for item in self._differ:
            item.choice = None
        self._mates.clear()

    def changes(self) -> Iterator[Item]:
        """Everything that is to be done, each folder before what it holds."""
        return (item for item in self.top.walk() if item.acts is not None and any(item.acts))

    def path_in(self, item: Item, i: int) -> str:
        """Where it is in folder ``i``, or will be."""
        v = item.versions[i]
        if v is not None:
            return v.path
        return self.sides[i].fs.join(self.path_in(item.parent, i), item.name)

    def still_so(self, folder: str) -> bool:
        """(Worker thread.) Something was changed in ``folder``, perhaps: are its files still as they were compared?"""
        for i, side in enumerate(self.sides):
            item = self.top if is_inside(folder, side.root) else None
            for name in re.split(r"[/\\]+", folder[len(side.root):].strip("/\\")) if folder != side.root else ():
                item = next((c for c in item.children if c.versions[i] is not None and c.versions[i].name == name), None) \
                    if item is not None and not item.left_out else None
            if item is None or item.left_out:
                continue                                     # (it takes no part, or is new: then the folder it is in has changed)
            known = {v.name: (c, v) for c in item.children if (v := c.versions[i]) is not None}
            try:
                for e in side.fs.list_dir(folder):
                    c, v = known.pop(e.name, (None, None))
                    if ours(e.name) or c is not None and (c.left_out or v.odd or (c.is_dir if e.is_dir else e.size == v.size and
                                                                                  c.same_time(e.mtime, v.mtime))):
                        continue
                    return False
            except OSError:
                return False
            if known:
                return False
        return True


def _and(numbers: Sequence[int]) -> str:
    letters = [LETTERS[i] for i in numbers]
    return " and ".join([", ".join(letters[:-1]), letters[-1]] if len(letters) > 1 else letters)


def _where(old: Item) -> int:
    """One of the folders a file that is gone elsewhere is still in."""
    return next(i for i, v in enumerate(old.versions) if v is not None)
