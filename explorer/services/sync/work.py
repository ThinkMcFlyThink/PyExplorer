"""
Carrying out a sync: a Plan for the copy engine, and noting down what was done. No Qt.

    work = Work(found, old, memories)           found: a Comparison
    engine.start_plan("sync", title, roots, work.plan)
    found.memory.trouble                        why the next sync won't know what was deleted ("")

For each folder the engine gets, in this order: the folders to make, the renames, the copies. What is
deleted goes last of all, and only if everything else went well (transfer_engine.py). Only what was
compared is replaced, renamed or deleted: a file that changed since is left as it is.

When it has ended, however it did, ``_finished`` looks at what arrived, brings the comparison up to
date, and writes the memory: every item that is the same everywhere now, as it is in each folder. What
wasn't done stays in the memory as it was, so that it comes up again.
"""
from __future__ import annotations

import logging
import os
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from ...core.transfer_model import GOOD, FileItem, Transfer
from ..lineup import Version, check_unchanged, inode_of
from ..old_versions import OldVersions
from ..transfer_engine import Leg, Plan
from .compare import DELETED, NEW, NUMBER, RENAMED, REPLACED, SAME, Comparison, Item, ours
from .memory import Memories, Seen
from .model import LETTERS, TWO_WAY

log = logging.getLogger(__name__)


class Work:
    def __init__(self, found: Comparison, old: OldVersions, memories: Memories) -> None:
        self.found = found
        self.old = old
        self._memories = memories
        self._made: List[Tuple[FileItem, Item, int, str]] = []    # (for the engine, what it is of, which folder, the act)
        self._of: Dict[int, Tuple[Item, int]] = {}                # id(FileItem) -> (what it is of, which folder)

    # -- what is to be done ---------------------------------------------------------------------------
    def plan(self, _transfer: Optional[Transfer] = None) -> Plan:
        found = self.found
        legs: List[Leg] = []
        removals: List[Tuple[str, FileItem]] = []
        changes = list(found.changes())
        for i, side in enumerate(found.sides):
            folders, renames, copies = [], [], []
            sources = set()
            for item in changes:
                act = item.acts[i]
                if not act or item.into is not None and act == RENAMED:      # (done as the item it becomes)
                    continue
                if act == RENAMED:
                    old = item.was.versions[i]
                    renames.append(self._file(item, i, act, old.path, found.path_in(item, i), old.size,
                                              "rename", expect=(old.size, old.mtime)))
                elif act == NEW and item.is_dir:
                    folders.append(self._file(item, i, act, item.versions[item.src].path, found.path_in(item, i), 0, "mkdir"))
                elif act in (NEW, REPLACED):
                    v, there = item.versions[item.src], item.versions[i]
                    sources.add(item.src)
                    copies.append(self._file(item, i, act, v.path, there.path if there else found.path_in(item, i), v.size,
                                             "file", mtime=v.mtime, replace=there is not None,
                                             expect=(there.size, there.mtime) if there else None))
            if folders or renames or copies:
                legs.append(Leg(side.root, [found.sides[s].root for s in sorted(sources)] or [side.root],
                                folders + renames + copies))
            removals += [(side.root, f) for f in self._removals(i)]
        return Plan(legs, removals, self.old, self._whole, self._folders(), self._finished)

    def _file(self, item: Item, i: int, act: str, src: str, dst: str, size: int, action: str, **more) -> FileItem:
        f = FileItem(src, dst, f"{LETTERS[i]}: {item.rel}", size, item.is_dir, action, exact=True, **more)
        self._made.append((f, item, i, act))
        self._of[id(f)] = item, i
        return f

    def _removals(self, i: int) -> List[FileItem]:
        """What goes from folder ``i``: a whole folder in one piece where the old versions are kept that way
        (it can be put back in one, too), else its files first and then, if it is empty, the folder."""
        out: List[FileItem] = []
        in_one_piece = self.old.in_one_piece(self.found.sides[i].fs, self.found.sides[i].root)
        stack: List[Tuple[Item, bool]] = [(c, False) for c in reversed(self.found.top.children)]
        while stack:
            item, after = stack.pop()
            if after:                                        # (what was in it has been dealt with)
                out.append(self._file(item, i, DELETED, item.versions[i].path, "", 0, "mkdir"))
                continue
            goes = item.act(i) == DELETED and item.versions[i] is not None
            if item.is_dir:
                if goes and in_one_piece and any(c.act(i) == DELETED and not c.is_dir for c in item.walk()):
                    out.append(self._file(item, i, DELETED, item.versions[i].path, "", 0, "remove"))
                    continue
                if goes:
                    stack.append((item, True))
                if item.versions[i] is not None:
                    stack.extend((c, False) for c in reversed(item.children))
            elif goes:
                v = item.versions[i]
                out.append(self._file(item, i, DELETED, v.path, "", v.size, "remove", expect=(v.size, v.mtime)))
        return out

    def _whole(self, f: FileItem) -> None:
        item, i = self._of[id(f)]
        check_unchanged(self.found.sides[i].fs, item, i, unseen=ours)

    def _folders(self) -> List[str]:
        """The folders in which something changes, to show them anew."""
        out = set()
        for _f, item, i, act in self._made:
            parent = self.found.path_in(item.parent, i)
            out.add(parent)
            if act == RENAMED:
                out.add(self.found.path_in(item.was.parent, i))
        return sorted(out)

    # -- what was done --------------------------------------------------------------------------------
    def _finished(self, _t: Transfer) -> None:
        """(The transfer's thread.)"""
        self._note_down()
        self._remember()

    def _note_down(self) -> None:
        """Brings the comparison up to date with what the engine did."""
        found = self.found
        done = [(f, item, i, act) for f, item, i, act in self._made if f.state in GOOD]
        arrived = self._look([(i, f.dst) for f, _item, i, act in done if act != DELETED and not f.is_dir])
        for f, item, i, act in done:
            if act == DELETED:
                for each in item.walk() if item.is_dir and f.action == "remove" else (item,):
                    each.versions[i] = None
            elif f.is_dir:
                item.versions[i] = Version(f.dst, mtime=time.time())
            else:
                v = arrived.get((i, f.dst))
                if act == RENAMED and v is not None:
                    item.was.versions[i] = None
                item.versions[i] = v                         # (None: it isn't there any more)
                source = item.versions[item.src]
                if v is not None and source is not None and v.size == source.size:
                    v.digest = source.digest                 # it was copied and checked: the same, whatever its date is
                    item.twins = {i, item.src} | (item.twins if item.twins and item.src in item.twins else set())
        self._made, self._of = [], {}
        for folder in found.top.walk():                      # (what is nowhere any more is no item)
            if any(not c.present for c in folder.children):
                folder.children = [c for c in folder.children if c.present]
        found.decide_all()

    def _look(self, files: List[Tuple[int, str]]) -> Dict[Tuple[int, str], Version]:
        """How the files that arrived are there now. Servers are asked for a folder at a time."""
        out: Dict[Tuple[int, str], Version] = {}
        folders: Dict[Tuple[int, str], List[str]] = defaultdict(list)
        for i, path in files:
            fs = self.found.sides[i].fs
            if not fs.is_local:
                folders[(i, fs.parent(path) or path)].append(path)
                continue
            try:
                st = os.stat(path)
                out[(i, path)] = Version(path, "", st.st_size, st.st_mtime, inode_of(st))
            except OSError:
                pass
        for (i, folder), paths in folders.items():
            try:
                there = {e.path: e for e in self.found.sides[i].fs.list_dir(folder)}
            except OSError:
                continue
            for path in paths:
                e = there.get(path)
                if e is not None:
                    out[(i, path)] = Version(path, "", e.size, e.mtime)
        return out

    def _remember(self) -> None:
        """Only what is the same in ALL the folders now is written down as having been in all of them. What
        isn't (a copy that failed, a file still to decide) keeps what the last sync knew - and knows nothing,
        if these weren't surely the same folders then: it would look deleted where it never was."""
        found = self.found
        items: List[Tuple[str, Tuple[Seen, ...]]] = []
        for item in found.top.walk():
            if item is found.top or item.left_out:
                continue
            if None not in item.versions and not item.clash and not any(v.odd for v in item.versions) and \
                    (item.is_dir or item.kind == SAME):
                item.seen = () if item.is_dir else tuple(_seen(v) for v in item.versions)
            elif not found.memory.sure:
                item.seen = None
            if item.seen is not None:
                items.append((item.rel, item.seen))
        if found.memory.sure:
            items += found.hidden
        found.memory = self._memories.keep(found.sides, items, found.setup.mode == TWO_WAY, found.memory)
        if found.memory.trouble:
            log.info(found.memory.trouble)


def _seen(v: Version) -> Seen:
    return v.size, v.mtime, v.inode & NUMBER if v.inode is not None else None
