"""
A sync while it runs, and what became of it: the list that was compared, with how far each file is. No Qt.

    run = Run(work)                  work: services/sync/work.py
    run.transfer = engine.start_plan("sync", title, folders, run.make)
    run.look()                       several times a second: brings it up to date. Did anything change?
    run.rows(TO_GO, closed, sort)    the rows, and what they say: cell, between, tip (as look.Compared has them)
    run.headline(), figures(), now() what the panel at the foot says (foot.py)

Its rows are Lines: what was to happen to an item, as it was before anything did. When a sync has ended, the
comparison is brought up to date (work.py) and says that all is the same; these lines still say what was done.

It has to be cheap: the same processor copies the files. A sync goes through its list in order, so ``look`` only
looks at the few it can be busy with, and every file is counted once for each step it takes: for its row, and
for the folders above it. Nothing is ever counted anew, however long the list is. (Which order that is, is up to
core/transfer_order.py, and may change on the way. The rows stay where they are.)
"""
from __future__ import annotations

import os
import time
from collections import deque
from typing import Container, Deque, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from ...core import transfer_model as tm
from ...core.changes import DELETE, NEW, OVERWRITE, RENAME
from ...core.formatting import human_size, human_time, plural, time_left, time_taken
from ...core.transfer_model import FileItem, Transfer
from ...services.old_versions import BIN, NOWHERE, TRASH
from ...services.plan import Plan
from ...services.sync.compare import CHANGES as CHANGE_KINDS
from ...services.sync.compare import DECIDE, SKIP, Item
from ...services.sync.model import LETTERS
from ...services.sync.work import Work
from . import look
from .look import Between, Cell

EVERYTHING, TO_GO, DONE, FAILED = "everything", "to go", "done", "failed"
SHOW = ((EVERYTHING, "Everything"), (TO_GO, "To go"), (DONE, "Done"), (FAILED, "Failed"))
LINGER = 0.7                                                 # seconds a finished row stays in "To go"
AHEAD = 5000                                                 # so many files waiting in a row: nothing is done after them yet
SYNCHRONISING, PAUSED, CANCELLING = "Synchronising", "Paused", "Cancelling…"

# How far a file is. What is done and what isn't, for the numbers:
WAITING, COPYING, CHECKING, ARRIVED, LOST, HELD = range(6)
LEVEL = {tm.PENDING: WAITING, tm.NOT_COPIED: WAITING, tm.COPYING: COPYING, tm.VERIFYING: CHECKING,
         tm.VERIFIED: ARRIVED, tm.COPIED: ARRIVED, tm.MOVED: ARRIVED, tm.REMOVED: ARRIVED, tm.INSIDE_FAILED: ARRIVED,
         tm.FAILED: LOST, tm.VERIFY_FAILED: LOST, tm.SKIPPED: HELD}
_BUSY = (0, 1, 1, 0, 0, 0)
_COPIED = (0, 0, 1, 1, 0, 0)


class Sum:
    """What happens in one folder of one side."""
    __slots__ = ("change", "gone", "done", "failed", "held", "busy", "bytes", "copied", "checked")

    def __init__(self) -> None:
        self.change = self.gone = self.done = self.failed = self.held = self.busy = 0
        self.bytes = self.copied = self.checked = 0


class Line:
    """A row: an item, as it was before the sync. (It can stand in for one: look.cell and look.between ask the same.)"""
    __slots__ = ("item", "up", "rel", "name", "is_dir", "children", "kind", "acts", "src", "versions", "before", "counted",
                 "files", "left", "outcome", "ended", "sums", "todo", "done", "failed")
    choice, why, was = None, "", None

    def __init__(self, item: Item, up: "Optional[Line]", count: int) -> None:
        self.item, self.up = item, up
        self.rel, self.name, self.is_dir = item.rel, item.name, item.is_dir
        self.kind, self.src = item.kind, item.src
        self.acts: Sequence[str] = tuple(item.acts) if item.acts is not None else ("",) * count
        self.versions = tuple(look.shown_version(item, i) for i in range(count))
        self.before = look.name_text(item, self.acts.index(RENAME)) if RENAME in self.acts else ""     # "old → new"
        self.counted = item.counted
        self.files: Sequence[Optional[FileItem]] = ()        # what is done about it in each folder
        self.left = 0                                        # ...and how much of that isn't yet
        self.outcome = ""                                    # DONE | FAILED | "": not done
        self.ended = 0.0                                     # when that was
        # A folder: what is in it.
        self.children: "Sequence[Line]" = [] if item.is_dir else ()
        self.sums: Optional[List[Sum]] = [Sum() for _ in range(count)] if item.is_dir else None
        self.todo = self.done = self.failed = 0              # lines in it that are to go, went well, didn't

    def act(self, i: int) -> str:
        return self.acts[i]


class Goes(NamedTuple):
    """What is said of files that are deleted in one of the folders."""
    doing: str
    done: str
    now: str                                                 # (with the file's name and the folder's letter)


class Run:
    def __init__(self, work: Work) -> None:
        self.work, self.found = work, work.found
        self.transfer: Optional[Transfer] = None
        self.ready = False                                   # is it laid out?
        self.shown = False                                   # (somebody has it on show)
        self.over = False                                    # it has ended, and the comparison is up to date
        self.top: Optional[Line] = None
        self.count = self.done = self.failed = 0             # lines
        self.order: List[Line] = []                          # all of them, each folder before what is in it
        self.copying = self.checking = 0                     # files that are being worked on
        self.front: Optional[Line] = None                    # the first of them
        self._sorted: look.Sort = None
        self._files: List[FileItem] = []                     # as the transfer has them
        self._at: List[Tuple[Line, int]] = []                # the line and the folder each is about
        self._line_of: Dict[int, Tuple[Line, int]] = {}      # (the same by id, until their order is known)
        self._levels = bytearray()
        self._covers: Dict[int, List[Line]] = {}             # a folder that goes in one piece -> the lines in it
        self._first = 0                                      # those before it are done with
        self._busy: List[int] = []
        self._ended: Deque[Line] = deque()                   # (those that are still to disappear from "To go")
        self._goes: List[Goes] = []
        self._last = ""                                      # what was being done when somebody asked last
        self._ending = ""                                    # how it went

    # ==================================================================
    # Laying it out (the transfer's thread, before anything is done)
    # ==================================================================
    def make(self, _transfer: Optional[Transfer] = None) -> Plan:
        """The plan, for the copy engine - which says what order it goes in, and then all is ready."""
        plan = self.work.plan()
        if not self.ready:
            self._lay_out(plan)
            plan.listed = self._listed
        return plan

    def _lay_out(self, plan: Plan) -> None:
        found, of, count, all_files = self.found, self.work.of, self.found.count, plan.files()
        self._goes = [self._where(i) for i in range(count)]
        mine: Dict[int, List[Optional[FileItem]]] = {}
        for f in all_files:
            what = of[id(f)]
            mine.setdefault(id(what.item), [None] * count)[what.folder] = f
        self.top = Line(found.top, None, count)
        lines = {id(found.top): self.top}
        whole: Dict[int, List[Optional[FileItem]]] = {}      # (a folder that goes in one piece: all in it goes with it)
        nothing = [None] * count
        for item in found.changes():
            files = mine.get(id(item), nothing)
            above = whole.get(id(item.parent))
            if above is not None:
                files = [f or (above[i] if item.act(i) == DELETE else None) for i, f in enumerate(files)]
            if not any(files):
                continue                                     # (a file that is renamed: it is on the line of its new name)
            line = lines[id(item)] = Line(item, self._place(item.parent, lines, count), count)
            line.up.children.append(line)
            line.files = tuple(files)
            if item.is_dir:
                pieces = [f if f is not None and f.action == "remove" else None for f in files]
                if any(pieces):
                    whole[id(item)] = pieces
            if line.counted:
                self._count_in(line)
        self._line_of = {id(f): (lines[id(of[id(f)].item)], of[id(f)].folder) for f in all_files}
        self._lay_in_order(None)

    def _listed(self, files: List[FileItem]) -> None:
        """The order they will be done in."""
        self._files, self._levels = files, bytearray(len(files))
        self._at = [self._line_of[id(f)] for f in files]
        self._line_of = {}
        number = {id(f): n for n, (f, (line, _i)) in enumerate(zip(files, self._at)) if f.action == "remove" and line.is_dir}
        if number:
            for line in self.order:
                for f in line.files:
                    if line.counted and id(f) in number:
                        self._covers.setdefault(number[id(f)], []).append(line)
        self.ready = True

    def _in_another_order(self, files: List[FileItem]) -> None:
        """What was still to come goes in another order now. (What is deleted stays where it is in the list: at its end.)"""
        before = {id(f): n for n, f in enumerate(self._files)}
        places = [before[id(f)] for f in files]
        self._files, self._at = files, [self._at[n] for n in places]
        self._levels = bytearray([self._levels[n] for n in places])
        self._first, self._busy = 0, []

    def _place(self, folder: Item, lines: Dict[int, Line], count: int) -> Line:
        """The line of a folder. (Nothing may happen to the folder itself.)"""
        missing = []
        while id(folder) not in lines:
            missing.append(folder)
            folder = folder.parent
        line = lines[id(folder)]
        for folder in reversed(missing):
            up, line = line, Line(folder, line, count)
            up.children.append(line)
            lines[id(folder)] = line
        return line

    def _count_in(self, line: Line) -> None:
        self.count += 1
        parts = [(i, f) for i, f in enumerate(line.files) if f is not None]
        line.left = len(parts)
        up = line.up
        while up is not None:
            up.todo += 1
            for i, f in parts:
                total = up.sums[i]
                if line.acts[i] == DELETE:
                    total.gone += 1
                else:
                    total.change += 1
                    if f.action == "file":
                        total.bytes += f.size
            up = up.up

    def _where(self, i: int) -> Goes:
        side, old = self.found.sides[i], self.work.old
        if old.how == NOWHERE:
            return Goes("Deleting…", "Deleted", "Deleting “{}” from {}")
        if old.how == TRASH and old.uses_trash(side.fs, side.root):
            return Goes("To the trash…", "In the trash", "Moving “{}” from {} to the trash")
        name = BIN if old.how == TRASH else os.path.basename(old.folder.rstrip("/\\")) or old.folder
        return Goes("Moving away…", f"In “{name}”", f"Moving “{{}}” from {{}} to “{name}”")

    def _lay_in_order(self, sort: look.Sort) -> None:
        self._sorted, self.order = sort, []
        stack = [iter(look.in_order(self.top.children, sort, _version))]
        while stack:
            line = next(stack[-1], None)
            if line is None:
                stack.pop()
                continue
            self.order.append(line)
            if line.children:
                stack.append(iter(look.in_order(line.children, sort, _version)))

    # ==================================================================
    # Following it
    # ==================================================================
    @property
    def going(self) -> bool:
        return not self.over

    @property
    def cancelling(self) -> bool:
        return self.going and self.transfer.job is not None and self.transfer.job.token.cancelled

    @property
    def to_go(self) -> int:
        return self.count - self.done - self.failed

    @property
    def lingering(self) -> bool:
        """Are finished rows still to disappear from "To go"?"""
        return bool(self._ended)

    def look(self) -> bool:
        if not self.ready:
            return False
        if self.transfer is not None and self.transfer.files is not self._files:
            self._in_another_order(self.transfer.files)
        files, levels, going, now = self._files, self._levels, self.going, time.monotonic()
        changed, busy, waiting, counted = False, [], 0, [0, 0, 0]
        n, end = self._first, len(files)
        while n < end:
            level = LEVEL[files[n].state]
            if level != levels[n]:
                self._step(n, level, now)
                changed = True
            if level == WAITING:
                waiting += 1
                if waiting > AHEAD and going:
                    break
            else:
                waiting = 0
                if level < ARRIVED:
                    counted[level] += 1
                    busy.append(n)
            n += 1
        while self._first < end and levels[self._first] >= ARRIVED:
            self._first += 1
        at = self.transfer.at if self.transfer is not None else -1
        if going and not busy and self._first <= at < end and levels[at] == WAITING:
            busy = [at]                                      # (what is being deleted has no state of its own)
        self.copying, self.checking = counted[COPYING], counted[CHECKING]
        front = self._at[busy[0]][0] if busy else None
        changed = changed or front is not self.front
        self._busy, self.front = busy, front
        return changed or bool(busy) and files[busy[0]].done > 0

    def _step(self, n: int, new: int, now: float) -> None:
        """File ``n`` got further: that counts on its line, and in every folder above it."""
        old, self._levels[n] = self._levels[n], new
        (line, i), f = self._at[n], self._files[n]
        busy, size = _BUSY[new] - _BUSY[old], f.size if f.action == "file" else 0
        copied = size * (_COPIED[new] - _COPIED[old])
        checked = size * ((new == ARRIVED) - (old == ARRIVED)) if self.transfer is not None and self.transfer.verify else 0
        ended = (new >= ARRIVED) - (old >= ARRIVED)
        if busy or copied or checked:
            up = line.up
            while up is not None:
                total = up.sums[i]
                total.busy += busy
                total.copied += copied
                total.checked += checked
                up = up.up
        if not ended:
            return
        if not line.counted and not self._covers.get(n):
            if new == LOST and not line.sums[i].failed:      # (a folder that couldn't be made, or deleted: it is one more)
                self._ends(line, i, LOST, now)
                self.count += 1
            return
        for each in self._covers.get(n, (line,)):
            each.left -= 1
            self._ends(each, i, new, now)

    def _ends(self, line: Line, i: int, level: int, now: float) -> None:
        up, name = line.up, ("done", "failed", "held")[level - ARRIVED]
        while up is not None:
            setattr(up.sums[i], name, getattr(up.sums[i], name) + 1)
            up = up.up
        if line.left > 0:
            return
        levels = {LEVEL[f.state] for f in line.files if f is not None}
        line.outcome = FAILED if LOST in levels else "" if HELD in levels else DONE
        if not line.outcome:
            return                                           # (it wasn't deleted this time: it is still to go)
        line.ended = now
        self._ended.append(line)
        good = line.outcome == DONE
        self.done += good
        self.failed += not good
        up = line.up
        while up is not None:
            up.todo -= line.counted
            up.done += good
            up.failed += not good
            up.ended = now
            up = up.up

    def now_in(self, line: Line, i: int) -> str:
        """Where folder ``i`` has it by now, or ""."""
        f = line.files[i] if line.files else None
        if f is not None and LEVEL[f.state] == ARRIVED:
            return "" if line.acts[i] == DELETE else f.dst
        return line.versions[i].path if line.versions[i] is not None else ""

    # ==================================================================
    # The list
    # ==================================================================
    def folders(self) -> Set[str]:
        return {line.rel for line in self.order if line.is_dir}

    def rows(self, show: str, closed: Container[str], sort: look.Sort = None) -> List[Line]:
        if sort != self._sorted:
            self._lay_in_order(sort)
        out: List[Line] = []
        shut, since = "", time.monotonic() - LINGER
        for line in self.order:
            if shut:
                if line.rel.startswith(shut):
                    continue
                shut = ""
            if show != EVERYTHING:
                if line.is_dir and not line.counted:
                    wanted = line.todo > 0 or line.ended > since if show == TO_GO else line.done > 0 if show == DONE else \
                        line.failed > 0 or line.outcome == FAILED
                else:
                    wanted = not line.outcome or line.ended > since if show == TO_GO else line.outcome == show
                if not wanted:
                    continue
            out.append(line)
            if line.is_dir and line.rel in closed:
                shut = line.rel + "/"
        return out

    def has_gone(self) -> bool:
        """Has the time of a finished row in "To go" run out since this was asked last?"""
        ended, since, gone = self._ended, time.monotonic() - LINGER, False
        while ended and ended[0].ended <= since:
            ended.popleft()
            gone = True
        return gone

    def _is_now(self, f: FileItem) -> bool:
        """Is it what is being deleted?"""
        return self.going and len(self._busy) == 1 and self._files[self._busy[0]] is f

    def cell(self, line: Line, i: int) -> Cell:
        if line.is_dir and not line.counted:
            return self._folder(line, i)
        f, cell = line.files[i], look.cell(line, i)
        if line.before and line.acts[i] == RENAME:
            cell = cell._replace(name=line.before)
        if f is None:                                        # nothing happens to it here: it is the version that is used
            return cell if line.outcome != DONE else cell._replace(mark="", bold=False, name_ink="fg" if cell.there else "dim", ink="fg")
        level = LEVEL[f.state]
        if level == WAITING:
            return cell._replace(when=self._goes[i].doing, says=True) if self._is_now(f) else cell
        if level in (COPYING, CHECKING):
            when = "Renaming…" if f.action == "rename" else "Writing…" if level == COPYING and f.done >= f.size > 0 else \
                f"{'Copying' if level == COPYING else 'Checking'}{f' {int(f.part * 100)} %' if f.done else '…'}"
            return cell._replace(when=when, says=True, mark="⋯", ink="fg", name_ink="fg", mark_ink="fg", italic=False,
                                 done=(1.0, f.part) if level == CHECKING else (f.part, 0.0))
        if level == ARRIVED:
            if line.acts[i] == DELETE:
                return cell._replace(when=self._goes[i].done, says=True, mark="✓", mark_ink="ok", ink="dim", name_ink="dim", fill="")
            v = line.versions[line.src] or line.versions[i]
            return Cell(line.name, "" if line.is_dir else human_size(v.size), "" if line.is_dir else human_time(v.mtime), "✓", mark_ink="ok",
                        fill="folder" if line.is_dir else "")
        if level == LOST:
            why = "Copy didn't match" if f.state == tm.VERIFY_FAILED else f.error or f.label
            return cell._replace(when=why, says=True, mark="✗", ink="bad_ink", name_ink="bad_ink", mark_ink="bad_ink",
                                 fill="bad", italic=False, struck=False)
        return cell._replace(when="Not deleted this time" if line.acts[i] == DELETE else f.error, says=True, mark="↷", ink="held",
                             name_ink="fg", mark_ink="held", fill="", struck=False)

    def _folder(self, line: Line, i: int) -> Cell:
        total, f = line.sums[i], line.files[i] if line.files else None
        there, own = line.versions[i] is not None, LEVEL[f.state] if f is not None else WAITING
        gone = line.acts[i] == DELETE
        text, ink = _how_far(total)
        cell = Cell(line.name if there else "–", mark=look.OPEN if line.children else "", mark_ink="dim", name_ink="fg" if there else "dim",
                    fill="folder", bold=True, struck=gone and own in (WAITING, ARRIVED), there=there, about=text, about_ink=ink)
        if own == LOST and not total.failed:                 # (else what is in it says why)
            cell = cell._replace(about=f.error or f.label, about_ink="bad_line")
        elif own == ARRIVED and gone:
            cell = cell._replace(name_ink="dim")
        elif own == ARRIVED:
            cell = cell._replace(name=line.name, name_ink="fg", there=True)
        if total.busy and total.bytes and self.going:
            copied, checked = total.copied, total.checked
            first = self._files[self._busy[0]] if self._busy else None
            if first is not None and first.done and self._under(line, i):     # (a big one, on its way)
                if first.state == tm.COPYING:
                    copied += first.done
                else:
                    checked += first.done
            cell = cell._replace(busy=(copied / total.bytes, checked / total.bytes))
        return cell

    def _under(self, folder: Line, i: int) -> bool:
        """Is the file that is worked on in this folder?"""
        line, side = self._at[self._busy[0]]
        while line is not None and line is not folder:
            line = line.up
        return line is not None and side == i

    def between(self, line: Line, i: int) -> Between:
        way = look.on_its_way(line, i) if line.counted else 0
        if not way:
            return look.between(line, i)
        files = [f for f in (line.files[i + 1:] if way > 0 else line.files[:i + 1]) if f is not None]
        levels = {LEVEL[f.state] for f in files}
        waiting = look.between(line, i)
        tip = waiting.tip.partition(". Click")[0]
        if LOST in levels:
            return Between(waiting.sign, "bad_line", tip)
        if self.going and (COPYING in levels or CHECKING in levels or any(map(self._is_now, files))):
            return Between("›››" if way > 0 else "‹‹‹", "ok" if CHECKING in levels else "accent", tip, True)
        if levels == {ARRIVED}:
            return Between("=", "dim", "The same on both sides")
        return waiting._replace(tip=tip)

    def tip(self, line: Line, i: int) -> str:
        f = line.files[i] if line.files else None
        said = [f"{LETTERS[i]}: {line.rel}"]
        if f is not None:
            level = LEVEL[f.state]
            what = f.label if level != ARRIVED or line.acts[i] != DELETE else self._goes[i].done
            said.append(f"{what}: {f.error}" if f.error else what)
            if level == ARRIVED and line.acts[i] == OVERWRITE and f.kept:
                said.append(f"The old version: {'in the trash' if f.kept.startswith('trash:') else f.kept}")
        v = line.versions[i]
        if v is not None and not line.is_dir and line.acts[i] not in (NEW, OVERWRITE):
            said.append(look.details(v))
        return "\n".join(said)

    # ==================================================================
    # The panel at the foot
    # ==================================================================
    def headline(self) -> Tuple[str, str]:
        """(what it says, the key of its colour)"""
        t = self.transfer
        if self.cancelling:
            return CANCELLING, "held"
        if t.state == tm.PAUSED:
            return PAUSED, "held"
        if self.going:
            return SYNCHRONISING, "fg"
        if t.state == tm.NO_SPACE:
            return "✗ Not enough space", "bad_line"
        if t.state == tm.ERROR:
            return "✗ Nothing was done" if not self.done else "✗ It was stopped by an error", "bad_line"
        if t.state == tm.CANCELLED:
            return f"Cancelled{f', {self.failed:,} failed' if self.failed else ''}", "held"
        if self.failed:
            return f"✗ {plural(self.failed, 'file')} failed", "bad_line"
        return "✓ The folders are the same" if self.all_the_same() else "✓ Synchronised", "ok"

    def all_the_same(self) -> bool:
        counts = self.found.counts
        return not any(counts[kind] for kind in (*CHANGE_KINDS, DECIDE, SKIP))

    def figures(self) -> str:
        t = self.transfer
        text = f"{self.done:,} of {plural(self.count, 'file')}" if self.count else ""
        if t.total_bytes:
            text += f" · {human_size(t.done_bytes)} of {human_size(t.total_bytes)}"
        return text

    def why_empty(self, show: str) -> str:
        """There is nothing to show: why."""
        if show == DONE:
            return "Nothing is done yet" if self.going else "Nothing was done"
        if show == FAILED:
            return "Nothing failed"
        if self.over and self.all_the_same():
            return "✓ Nothing left to do: the folders are the same" if self.count else "Nothing had to be done: the folders are the same"
        return "Nothing left to do"

    def time_text(self) -> str:
        t = self.transfer
        if self.over:
            return time_taken(t.elapsed)
        left = time_left(t.eta) if t.state == tm.RUNNING and not self.cancelling else ""
        return f"{left} left" if left else ""

    def now(self) -> str:
        """What is being done, or how it went."""
        t = self.transfer
        if self.over:
            self._ending = self._ending or self._how_it_went()
            return self._ending
        if not t.active:
            return "Noting down what is where now…"
        if t.state == tm.PREPARING or not self.ready:
            return t.current or "Working out what to do…"
        if self._busy:
            self._last = self._doing()
        return self._last

    def _doing(self) -> str:
        n = self._busy[0]
        f, (line, i) = self._files[n], self._at[n]
        letter, level = LETTERS[i], LEVEL[f.state]
        if level == WAITING:
            return self._goes[i].now.format(line.name, letter)
        if f.action == "rename":
            return f"Renaming “{line.name}” in {letter}"
        if f.done or len(self._busy) == 1:
            if level == CHECKING:
                return f"Checking “{line.name}”: reading it back from {letter}"
            return f"Writing “{line.name}” to the disk of {letter}" if f.done >= f.size > 0 else f"Copying “{line.name}” to {letter}"
        many = f"{len(self._busy):,} small files"
        return f"Copying {many} to {letter}" if self.copying else f"Checking {many} in {letter}"

    def _how_it_went(self) -> str:
        t = self.transfer
        if t.state in (tm.NO_SPACE, tm.ERROR):
            return t.message
        said = [self._did()]
        bad = next((f for f in self._files if LEVEL[f.state] == LOST), None)
        if bad is not None:
            held = any(f.state == tm.SKIPPED for f in self._files)
            name = self._at[self._files.index(bad)][0].name
            said.append(f"“{name}” failed" + (f", and {plural(self.failed - 1, 'other')}" if self.failed > 1 else "") +
                        (", so nothing was deleted." if held else f": {bad.error}"))
        elif t.state == tm.CANCELLED:
            said.append("The rest is as it was, and no half-written files are left." if self.done else "No half-written files are left.")
        elif t.verify and t.done_bytes:
            said.append("Every copy was checked.")
        left = self.found.counts[DECIDE]
        if left and t.state == tm.DONE:
            said.append(f"{plural(left, 'file')} {'is' if left == 1 else 'are'} still to decide.")
        return " ".join(said)

    def _did(self) -> str:
        """"63 copied (84 MB), 2 renamed, 1 deleted." (As the rows count: a folder that went in one piece is all the
        files that were in it.)"""
        copied = made = renamed = deleted = 0
        for line in self.order:
            for act, f in zip(line.acts, line.files) if line.counted else ():
                if f is not None and LEVEL[f.state] == ARRIVED:
                    renamed += act == RENAME
                    deleted += act == DELETE
                    copied += act in (NEW, OVERWRITE) and not line.is_dir
                    made += act == NEW and line.is_dir
        said = [text for n, text in ((copied, f"{copied:,} copied ({human_size(self.transfer.done_bytes)})"),
                                     (made, f"{plural(made, 'folder')} made"), (renamed, f"{renamed:,} renamed"),
                                     (deleted, f"{deleted:,} deleted")) if n]
        return ", ".join(said) + "." if said else "Nothing was changed." if self.count else "Nothing had to be changed."

    def summary(self) -> str:
        """For the header."""
        t = self.transfer
        if self.going:
            word = self.headline()[0]
            return f"{word} · {self.done:,} of {self.count:,} done" if self.ready and self.count else word
        when = human_time(t.finished)
        if self.failed:
            return f"Synchronised, but {plural(self.failed, 'file')} failed · {when}"
        if not t.ok:
            return f"{'Cancelled' if t.state == tm.CANCELLED else 'Not synchronised'} · {when}"
        everywhere = "the same in both" if self.found.count == 2 else "the same everywhere"
        return f"{look.counts_text(self.found)}{f', {everywhere}' if self.all_the_same() else ''} · synchronised: {when}"


def _version(line: Line, i: int):
    return line.versions[i]


def _how_far(total: Sum) -> Tuple[str, str]:
    """What is said after a folder's name, and the key of its colour."""
    count, ended = total.change + total.gone, total.done + total.failed + total.held
    if not count:
        return "", "dim"
    if not ended:
        return ", ".join(f"{n:,} {word}" for n, word in ((total.change, "to change"), (total.gone, "to delete")) if n), "dim"
    failed = f", {total.failed:,} failed" if total.failed else ""
    if ended < count:
        return f"{total.done:,} of {count:,} done{failed}", "bad_line" if failed else "dim"
    if failed:
        return f"{total.done:,} done{failed}", "bad_line"
    if total.held:
        return f"{f'{total.done:,} done, ' if total.done else ''}{total.held:,} not deleted", "held"
    return f"✓ {total.done:,} done", "ok"
