"""
Carrying out a sync: a Plan for the copy engine, and noting down what was done. No Qt.

    work = Work(found, old, memories)           found: a Comparison
    plan = work.plan()                          (services/plan.py) what happens, in the order it is done
    engine.start_plan("sync", title, roots, lambda transfer: plan)
    found.memory.trouble                        why the next sync won't know what was deleted ("")

What is deleted goes last of all, and only if everything else went well (transfer_engine.py). Only what was
compared is replaced, renamed or deleted: a file that changed since is left as it is.

When it has ended, however it did, ``_finished`` brings the comparison up to date with what arrived, and
writes the memory: every item that is the same everywhere now, as it is in each folder. What wasn't done
stays in the memory as it was, so that it comes up again.
"""
from __future__ import annotations

import logging
import time
from typing import Dict, List, NamedTuple, Optional, Tuple

from ...core.changes import DELETE, RENAME, kind_of
from ...core.pace import by_turns
from ...core.transfer_model import GOOD, FileItem, Transfer
from ..lineup import Version, check_unchanged
from ..old_versions import OldVersions
from ..plan import Plan, PlanMaker, Seen
from .compare import NUMBER, SAME, Comparison, Item, ours
from .memory import Memories
from .memory import Seen as Remembered
from .model import LETTERS, TWO_WAY

log = logging.getLogger(__name__)
STALE = ("These folders were synchronised, or a sync of them was undone, after they were compared. "
         "Nothing was changed: compare them again")


class Of(NamedTuple):
    """What one of the plan's FileItems is about."""
    item: Item
    folder: int                                  # which one it happens in
    before: Optional[Tuple[Remembered, ...]]     # what was remembered of the item until now
    was: Optional[Tuple[str, Optional[Tuple[Remembered, ...]]]]        # (renamed) the same of the item it was


class Work:
    def __init__(self, found: Comparison, old: OldVersions, memories: Memories) -> None:
        self.found = found
        self.of: Dict[int, Of] = {}              # id(FileItem) -> what it is about
        self.files: List[FileItem] = []          # (of which those are the ids)
        self.old = old
        self._memories = memories
        self._about: dict = {}
        self._plan: Optional[Plan] = None

    # -- what is to be done ---------------------------------------------------------------------------
    def plan(self, _transfer: Optional[Transfer] = None) -> Plan:
        """The same one every time, so that what was shown is what is done. OSError if something else was
        remembered since the folders were compared: going by the old memory, what was undone meanwhile would be
        written down as being everywhere - and the next sync would take it for deleted."""
        if not self._memories.still(self.found.memory):
            raise OSError(STALE)
        if self._plan is None:
            self._plan = self._make()
        return self._plan

    def _make(self) -> Plan:
        found = self.found
        maker = PlanMaker(self.old)
        changes = list(by_turns(found.changes()))
        for i, side in enumerate(found.sides):
            for item in by_turns(changes):
                act = item.acts[i]
                if not act or act == DELETE or item.into is not None and act == RENAME:      # (done as the item it becomes)
                    continue
                to, rel = found.path_in(item, i), f"{LETTERS[i]}: {item.rel}"
                if act == RENAME:
                    f = maker.rename(side.root, item.was.versions[i], to, rel)
                elif item.is_dir:
                    f = maker.make_folder(side.root, to, rel)
                else:
                    f = maker.copy(side.root, found.sides[item.src].root, item.versions[item.src], to, rel, item.versions[i])
                self._note(f, item, i)
            self._removals(maker, i)
        return maker.plan(whole=self._whole, finished=self._finished, note=self._for_history, about=self._about)

    def _note(self, f: FileItem, item: Item, i: int) -> None:
        self.files.append(f)
        was = item.was if f.action == "rename" else None
        self.of[id(f)] = Of(item, i, item.seen, None if was is None else (was.rel, was.seen))

    def _removals(self, maker: PlanMaker, i: int) -> None:
        """What goes from folder ``i``: a whole folder in one piece where the old versions are kept that way
        (it can be put back in one, too), else its files first and then, if it is empty, the folder."""
        side = self.found.sides[i]
        in_one_piece = self.old.in_one_piece(side.fs, side.root)
        stack: List[Tuple[Item, bool]] = [(c, False) for c in reversed(self.found.top.children)]
        while stack:
            item, after = stack.pop()
            rel, v = f"{LETTERS[i]}: {item.rel}", item.versions[i]
            if after:                                        # (what was in it has been dealt with)
                self._note(maker.remove_emptied(side.root, v.path, rel), item, i)
                continue
            goes = item.act(i) == DELETE and v is not None
            if item.is_dir:
                if goes and in_one_piece and any(c.act(i) == DELETE and not c.is_dir for c in item.walk()):
                    self._note(maker.remove(side.root, v.path, rel, is_dir=True), item, i)
                    continue
                if goes:
                    stack.append((item, True))
                if v is not None:
                    stack.extend((c, False) for c in reversed(item.children))
            elif goes:
                self._note(maker.remove(side.root, v.path, rel, v), item, i)

    def _whole(self, f: FileItem) -> None:
        of = self.of[id(f)]
        check_unchanged(self.found.sides[of.folder].fs, of.item, of.folder, unseen=ours)

    # -- what was done --------------------------------------------------------------------------------
    def _finished(self, _t: Transfer, arrived: Dict[str, Seen]) -> None:
        """(The transfer's thread.)"""
        self._note_down(arrived)
        self._remember()
        self._about.update(memory=self.found.memory.id, folders=[side.root for side in self.found.sides])

    def _for_history(self, f: FileItem) -> dict:
        """What undoing it has to put back into the memory. (What was deleted isn't in there any more. If it
        comes back, it counts as new: it was wanted back.)"""
        if kind_of(f) == DELETE:
            return {}
        of = self.of[id(f)]
        out = {"rel": of.item.rel, "seen": of.before}
        if of.was is not None:
            out["was"] = of.was
        return out

    def _note_down(self, arrived: Dict[str, Seen]) -> None:
        """Brings the comparison up to date with what the engine did."""
        found = self.found
        for f in self.files:
            if f.state not in GOOD:
                continue
            of = self.of[id(f)]
            item, i, kind = of.item, of.folder, kind_of(f)
            if kind == DELETE:
                for each in item.walk() if item.is_dir and f.action == "remove" else (item,):
                    each.versions[i] = None
            elif f.is_dir:
                item.versions[i] = Version(f.dst, mtime=time.time())
            else:
                seen = arrived.get(f.dst)
                v = Version(f.dst, "", *seen) if seen is not None else None      # (None: it isn't there any more)
                if kind == RENAME and v is not None:
                    item.was.versions[i] = None
                item.versions[i] = v
                source = item.versions[item.src]
                if v is not None and source is not None and v.size == source.size:
                    v.digest = source.digest                 # it was copied and checked: the same, whatever its date is
                    item.twins = {i, item.src} | (item.twins if item.twins and item.src in item.twins else set())
        for folder in found.top.walk():                      # (what is nowhere any more is no item)
            if any(not c.present for c in folder.children):
                folder.children = [c for c in folder.children if c.present]
        found.decide_all()

    def _remember(self) -> None:
        """Only what is the same in ALL the folders now is written down as having been in all of them. What
        isn't (a copy that failed, a file still to decide) keeps what the last sync knew - and knows nothing,
        if these weren't surely the same folders then: it would look deleted where it never was."""
        found = self.found
        items: List[Tuple[str, Tuple[Remembered, ...]]] = []
        for item in found.top.walk():
            if item is found.top or item.left_out:
                continue
            if None not in item.versions and not item.clash and not any(v.odd for v in item.versions) and \
                    (item.is_dir or item.kind == SAME):
                item.seen = () if item.is_dir else tuple(_remembered(v) for v in item.versions)
            elif not found.memory.sure:
                item.seen = None
            if item.seen is not None:
                items.append((item.rel, item.seen))
        if found.memory.sure:
            items += found.hidden
        found.memory = self._memories.keep(found.sides, items, found.setup.mode == TWO_WAY, found.memory)
        if found.memory.trouble:
            log.info(found.memory.trouble)


def _remembered(v: Version) -> Remembered:
    return v.size, v.mtime, v.inode & NUMBER if v.inode is not None else None
