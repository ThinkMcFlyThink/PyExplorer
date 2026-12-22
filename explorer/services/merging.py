"""
Merging copies of a folder into one (the Merge page of the Duplicates utility, ui/duplicates/merge_page.py). No Qt.

    copies = MergePlan.read([path_a, path_b, path_c])           # reads the copies (fresh, not the index)
    copies.check_contents(token, progress)                      # quick: size and date, a sample where dates differ
    copies.check_contents(token, progress, full=True)           # checksums, and renamed / moved files found
    d = copies.decide(entry, target, rule, picks)               # what the merged folder keeps of one file
    plan = copies.plan(target, rule, naming, picks, old=old)    # a plan like any other (plan.py): shown, then
    duplicates.carry_out(engine, "merge", title, folders, plan)     # ...done by the copy engine

Reading the copies side by side is lineup.py, making a plan is plan.py: both shared with Sync (sync/), which goes
by where a file is and what it was like the last time. A merge goes by what is in it: it knows no last time.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..core.formatting import reason
from ..core.paths import folder_key, folder_of, is_inside, name_of
from ..core.tasks import Cancelled, Pause
from ..core.transfer_model import FileItem
from ..vfs.local import LocalFileSystem
from . import hashing
from .duplicates import DEFAULT_IGNORE, Ignore, norm_name
from .hashing import PART
from .lineup import UNREADABLE, Entry, Side, Version, check_unchanged, line_up, read_checksums
from .old_versions import OldVersions
from .plan import Plan, PlanMaker
from .safe_replace import SAME_TIME

LOCAL = LocalFileSystem()
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
RULES = (("newest", "the newest version"), ("largest", "the largest version"),
         ("target", "{L}'s version (the copy you merge into)"),
         ("all", "every version (the extra ones renamed)"), ("manual", "the version I click in the table"))
NAMINGS = (("letter", "add the copy's letter: report (B).pdf"), ("date", "add the date: report (2025-06-02).pdf"),
           ("folder", "put them in a folder: Other versions\\B\\report.pdf"))


class MergeEntry(Entry):
    """A file or folder of the merged folder: what each copy has at that place. (``left_out``: a file on
    the Ignore list.)"""
    __slots__ = ()

    @property
    def size(self) -> int:
        if self.is_dir:
            return sum(c.size for c in self.children)
        return max((v.size for v in self.versions if v is not None), default=0)

    def level(self) -> str:
        """How surely the copies of this file are known to be the same or not: d (checksums) | q (a sample)
        | s (size and date) - the weakest of its groups of one size - or z (no two of one size: they differ)."""
        levels = [self.group_level(self.versions[i] for i in idx) for idx in self.size_groups() if len(idx) > 1]
        if not levels:
            return "z"
        return "s" if "s" in levels else "q" if "q" in levels else "d"

    def comparison(self) -> Tuple[str, bool]:
        """How the copies of this file compare, in words, and whether that is sure:
        ("identical (checksum)", True), ("probably identical (same size and date)", False),
        ("different (size)", True)..."""
        present = self.present
        if len(present) < 2:
            return ("", True)
        ids = self.content_ids()
        level = self.level()
        if len({ids[i] for i in present}) == 1:
            return {"d": ("identical (checksum)", True), "q": ("probably identical (start and end match)", False)}.get(
                level, ("probably identical (same size and date)", False))
        if level == "z":
            return ("different (size)", True)              # no two of one size
        if level == "s" and len(self.size_groups()) == 1:
            return ("probably different (date)", False)    # (until the quick comparison has looked)
        method = {"d": "checksum", "q": "start or end", "s": "size"}[level]
        sure = level == "d" or len({ids[i] for i in present}) == len(present)
        return (f"different ({method})", sure)


@dataclass
class Decision:
    kind: str                         # same | copy | diff | ign | out (left out) | moved (renamed / moved)
    keep: List[int]                   # the copies whose version the merged folder holds
    result: str
    waiting: bool = False             # "the one I click": still to be picked
    own: bool = False                 # picked by hand (not the rule)
    differ: bool = False


def _how_moved(e: Entry, other: Entry) -> str:
    same_folder = os.path.dirname(e.rel) == os.path.dirname(other.rel)
    same_name = norm_name(e.name) == norm_name(other.name)
    return "renamed" if same_folder else "moved" if same_name else "renamed and moved"


class MergePlan:
    """Copies of one folder, side by side, and what merging them into one would do."""

    def __init__(self, roots: List[str], top: Entry, ignore: Ignore) -> None:
        self.roots = roots
        self.top = top
        self.ignore = ignore
        self.checked = False                       # compared well enough to decide (the quick check done)
        self.level = "none"                        # none | quick | full (checksums; renamed / moved found)
        self.errors: List[str] = []
        self.passed_over: List[str] = []           # links and special files: they aren't merged
        self.read_bytes = 0                        # bytes read to compare (not counting remembered checksums)
        self._moved: List[List[Tuple["Entry", int]]] = []     # the same content at more than one place
        self._same_as: Dict[int, Dict[str, Tuple["Entry", int, bool]]] = {}

    @property
    def count(self) -> int:
        return len(self.roots)

    def nested(self) -> List[Tuple[int, int]]:
        """(outer, inner) copies that are one inside the other: they can't be merged (merging would
        move one to the trash with the other in it, or trash the folder it is merged into)."""
        keys = [folder_key(os.path.abspath(r)) for r in self.roots]
        return [(i, j) for i, a in enumerate(keys) for j, b in enumerate(keys) if i != j and is_inside(b, a)]

    # -- reading --------------------------------------------------------------------------------
    @classmethod
    def read(cls, roots: Sequence[str], ignore: Optional[Ignore] = None, token=None) -> "MergePlan":
        """Raises OSError if one of the copies can't be read at all."""
        ignore = ignore or Ignore(DEFAULT_IGNORE, 0)
        roots = list(roots)
        lined = line_up([Side(LOCAL, root) for root in roots], token, MergeEntry,
                        leave_out=lambda _rel, name, is_dir: not is_dir and ignore(name, 1 << 62))
        plan = cls(roots, lined.top, ignore)
        plan.errors = [f"{path}: {why}" for _i, path, why in lined.unread]
        for folder in lined.top.walk():
            if not folder.is_dir:
                continue
            for c in folder.children:
                for i in c.present:
                    if c.versions[i].odd and not c.is_dir:         # a link, a socket...
                        plan.passed_over.append(c.versions[i].path)
                        c.versions[i] = None
            folder.children = [c for c in folder.children if c.present]
        return plan

    def files(self) -> Iterable[Entry]:
        return (e for e in self.top.walk() if not e.is_dir)

    # -- comparing contents ----------------------------------------------------------------------------
    def to_check(self) -> List[Entry]:
        """The quick check's work: files the same size in more than one copy whose times differ (more
        than 2 s) and that aren't one file (hard links). Those are sampled; the rest are taken as the same."""
        return [e for e, _vs in self._to_sample()]

    def _to_sample(self) -> List[Tuple[Entry, List[Version]]]:
        out = []
        for e in self.files():
            if e.left_out:
                continue
            for idx in e.size_groups():
                vs = [e.versions[i] for i in idx]
                if len(vs) < 2 or e.group_level(vs) != "s":
                    continue
                if len({v.inode for v in vs}) == 1 and vs[0].inode is not None:
                    continue                               # hard links: one file
                if max(v.mtime for v in vs) - min(v.mtime for v in vs) > SAME_TIME:
                    out.append((e, vs))
        return out

    def assumed_same(self) -> int:
        """Files in more than one copy taken as the same without their checksums."""
        n = 0
        for e in self.files():
            if e.left_out or len(e.present) < 2:
                continue
            ids = e.content_ids()
            for idx in e.size_groups():
                if len(idx) > 1 and e.group_level(e.versions[i] for i in idx) != "d" and \
                        len({ids[i] for i in idx}) < len(idx):
                    n += 1
                    break
        return n

    def check_contents(self, token=None, progress: Optional[Callable[[int, int], None]] = None,
                       pause: Optional[Pause] = None, full: bool = False) -> None:
        """Compare the copies' files. Quick (the default): only files the same size whose times differ
        are read, 64 KB at each end. ``full``: checksums of every file in more than one copy, and of
        every file that has a twin of the same size elsewhere (renamed or moved) - files of a size no
        other file has are never read."""
        if full:
            self._check_full(token, progress, pause)
            return
        todo = self._to_sample()
        total = sum(min(v.size, 2 * PART) for _e, vs in todo for v in vs) or 1
        done = 0
        for _e, vs in todo:
            for v in vs:
                if token is not None and token.cancelled:
                    raise Cancelled()
                if pause is not None:
                    pause.wait()
                try:
                    v.sample = hashing.partial_hash(v.path, v.size)
                except OSError as exc:
                    self.errors.append(f"{v.path}: {reason(exc)}")
                    v.sample = UNREADABLE + v.path.encode("utf-8", "replace")
                done += min(v.size, 2 * PART)
                self.read_bytes += min(v.size, 2 * PART)
                if progress is not None:
                    progress(done, total)
        self.checked = True
        if self.level == "none":
            self.level = "quick"
        if progress is not None:
            progress(total, total)

    def _check_full(self, token, progress, pause) -> None:
        files = [e for e in self.files() if not e.left_out]
        sides = [Side(LOCAL, root) for root in self.roots]
        jobs: Dict[int, Tuple[Side, Version]] = {}       # id(version) -> (its folder, version), to checksum
        for e in files:                                  # 1. the same place, the same size, in two copies or more
            for idx in e.size_groups():
                if len(idx) > 1:
                    for i in idx:
                        v = e.versions[i]
                        if v.digest is None:
                            jobs[id(v)] = (sides[i], v)
        by_size: Dict[int, List[Tuple[Entry, int]]] = defaultdict(list)     # 2. twins elsewhere
        for e in files:
            for i in e.present:
                by_size[e.versions[i].size].append((e, i))
        for size, items in by_size.items():
            if size == 0 or len({id(e) for e, _i in items}) < 2:
                continue                                 # a size only one file has: never read
            if not any(len(e.present) < self.count for e, _i in items):
                continue                                 # every one is in every copy at its place
            samples: Dict[bytes, List[Tuple[Entry, int]]] = defaultdict(list)
            for e, i in items:
                v = e.versions[i]
                if v.sample is None and v.digest is None:
                    try:
                        v.sample = hashing.partial_hash(v.path, v.size)
                        self.read_bytes += min(size, 2 * PART)
                    except OSError as exc:
                        self.errors.append(f"{v.path}: {reason(exc)}")
                        continue
                samples[v.sample or v.digest].append((e, i))
            for same in samples.values():
                if len({id(e) for e, _i in same}) > 1:
                    for e, i in same:
                        v = e.versions[i]
                        if v.digest is None:
                            jobs[id(v)] = (sides[i], v)
        self.read_bytes += read_checksums(jobs.values(), token, progress, pause, self.errors)
        # the same content at more than one place
        where: Dict[bytes, List[Tuple[Entry, int]]] = defaultdict(list)
        for e in files:
            for i in e.present:
                d = e.versions[i].digest
                if d is not None and not d.startswith(UNREADABLE):
                    where[d].append((e, i))
        self._moved = [items for items in where.values() if len({id(e) for e, _i in items}) > 1]
        self._same_as = {}
        self.checked = True
        self.level = "full"
        if progress is not None:
            progress(1, 1)

    def same_as(self, target: int) -> Dict[str, Tuple["Entry", int, bool]]:
        """Files the kept copy lacks at their place but has (or will have) under another name or in
        another folder: rel -> (the other file, the copy it is in, whether that is the kept copy)."""
        hit = self._same_as.get(target)
        if hit is not None:
            return hit
        out: Dict[str, Tuple[Entry, int, bool]] = {}
        for items in self._moved:
            in_target = sorted((e for e, i in items if i == target), key=lambda e: e.rel.lower())
            entries = sorted({id(e): e for e, _i in items}.values(), key=lambda e: e.rel.lower())
            if in_target:
                anchor, copy, kept = in_target[0], target, True
            else:
                anchor = entries[0]
                copy, kept = next(i for e, i in items if e is anchor), False
            for e in entries:
                if e is not anchor and not e.has(target):
                    out[e.rel] = (anchor, copy, kept)
        self._same_as[target] = out
        return out

    def moved(self, target: int) -> int:
        return len(self.same_as(target))

    # -- figures ----------------------------------------------------------------------------------------
    def coverage(self) -> List[float]:
        """Each copy's share of everything (by size; ignored files left out)."""
        total, own = 0, [0] * self.count
        for e in self.files():
            if e.left_out:
                continue
            ids = e.content_ids()
            kinds: Dict[tuple, int] = {}
            for i in e.present:
                kinds.setdefault(ids[i], e.versions[i].size)
            total += sum(kinds.values())
            for i in e.present:
                own[i] += e.versions[i].size
        return [o / total if total else 0.0 for o in own]

    def totals(self) -> Tuple[int, int, int, int]:
        """(files in every copy, files in any copy, bytes in every copy, bytes in any copy)."""
        fa = fy = ba = by = 0
        for e in self.files():
            if e.left_out:
                continue
            fy += 1
            by += e.size
            ids = e.content_ids()
            if len(e.present) == self.count and len({ids[i] for i in e.present}) == 1:
                fa += 1
                ba += e.size
        return fa, fy, ba, by

    def only_in(self, i: int) -> Tuple[int, int, int]:
        """(files only this copy has, their bytes, files where this copy has the newest version)."""
        files = size = newest = 0
        for e in self.files():
            if e.left_out:
                continue
            if e.present == [i]:
                files += 1
                size += e.versions[i].size
            elif e.has(i) and len(e.present) > 1:
                ids = e.content_ids()
                if len({ids[j] for j in e.present}) > 1 and \
                        max(e.present, key=lambda j: e.versions[j].mtime) == i:
                    newest += 1
        return files, size, newest

    def newest_change(self, i: int) -> float:
        return max((e.versions[i].mtime for e in self.files() if e.has(i)), default=0.0)

    def folder_bytes(self, i: int) -> int:
        return sum(e.versions[i].size for e in self.files() if e.has(i))

    def folder_files(self, i: int) -> int:
        return sum(1 for e in self.files() if e.has(i))

    def suggested(self) -> int:
        cov = self.coverage()
        return max(range(self.count), key=lambda i: (round(cov[i], 4), self.newest_change(i)))

    # -- deciding -----------------------------------------------------------------------------------------
    def decide(self, e: Entry, target: int, rule: str = "newest", picks: Optional[Dict[str, List[int]]] = None,
               naming: str = "letter") -> Decision:
        """What the merged folder holds of one file (see Decision)."""
        picks = picks or {}
        own = picks.get(e.rel)
        if own is None:                                 # a folder left out leaves out what is in it
            up = e.parent
            while up is not None and own is None:
                folder_pick = picks.get(up.rel) if up.rel else None
                if folder_pick == []:
                    own = []
                up = up.parent
        has = e.present
        ids = e.content_ids()
        kinds = []
        for i in has:
            if ids[i] not in kinds:
                kinds.append(ids[i])
        differ = len(kinds) > 1
        t = target
        L = LETTERS
        if e.left_out:
            return Decision("ign", [t] if e.has(t) else [], "On the Ignore list: left as it is")
        if not differ:
            src = t if e.has(t) else (has[0] if has else t)
            if own == []:
                return Decision("out", [], "Not kept: goes to the trash", own=True)
            if own is None and not e.has(t) and self.level == "full":
                twin = self.same_as(t).get(e.rel)
                if twin is not None:
                    other, j, kept = twin
                    how = _how_moved(e, other)
                    text = (f"Already in {L[t]} as {other.rel} ({how}): not copied again" if kept else
                            f"Identical to {L[j]}'s {other.rel} ({how}), which is copied in: not copied twice")
                    return Decision("moved", [], text)
            if e.has(t):
                return Decision("same", [t], f"Already in {L[t]}", own=own is not None)
            others = [L[i] for i in has if i != src]
            same_in = f" (identical in {', '.join(others)})" if others else ""
            return Decision("copy", [src], f"Copy into {L[t]} from {L[src]}{same_in}", own=own is not None)
        if own is not None:
            keep = [i for i in range(self.count) if i in own and e.has(i)]
        elif rule == "manual":
            return Decision("diff", [], "Choose a version: click it", waiting=True, differ=True)
        elif rule == "all":
            keep = [next(i for i in has if ids[i] == k) for k in kinds]
        elif rule == "target" and e.has(t):
            keep = [t]
        elif rule == "largest":
            keep = [max(has, key=lambda i: (e.versions[i].size, e.versions[i].mtime))]
        else:
            keep = [max(has, key=lambda i: (e.versions[i].mtime, e.versions[i].size))]
        if not keep:
            return Decision("out", [], "Not kept: every version goes to the trash", own=True, differ=True)
        if own is None and e.has(t):                    # the winner is what the copy merged into has already
            keep = [t if ids[i] == ids[t] else i for i in keep]
            keep = sorted(set(keep))
        main = t if t in keep else keep[0]
        if main == t:
            text = f"Keep {L[t]}'s version"
        elif e.has(t):
            text = f"Replace {L[t]}'s version with {L[main]}'s"
        else:
            text = f"Copy {L[main]}'s version into {L[t]}"
        why = {"newest": "newest", "largest": "largest", "target": "the copy you merge into"}.get(rule, "")
        if own is not None:
            text += " (your choice)"
        elif rule in ("newest", "largest", "target") and len(keep) == 1:
            text += f" ({why})"
        more = [i for i in keep if i != main]
        if more:
            text += "; also keep " + ", ".join(f"{L[i]}'s as {self.extra_name(e, i, naming)}" for i in more)
        return Decision("diff", keep, text, own=own is not None, differ=True)

    def extra_name(self, e: Entry, i: int, naming: str = "letter") -> str:
        """The name a second version gets when both are kept (relative to the merged folder's folder)."""
        name = e.name
        dot = name.rfind(".")
        stem, ext = (name[:dot], name[dot:]) if dot > 0 else (name, "")
        v = e.versions[i]
        if naming == "date" and v is not None:
            return f"{stem} ({time.strftime('%Y-%m-%d', time.localtime(v.mtime))}){ext}"
        if naming == "folder":
            return os.path.join("Other versions", LETTERS[i], name)
        return f"{stem} ({LETTERS[i]}){ext}"

    # -- what merging does ---------------------------------------------------------------------------------
    def plan(self, target: int, rule: str = "newest", naming: str = "letter", picks: Optional[Dict[str, List[int]]] = None,
             into: str = "", old: Optional[OldVersions] = None) -> Plan:
        """What is to be done, in order: the copies, what replaces another file, and last the other copies of the
        folder to the trash - each only if it is still what was compared, and none if a single copy failed.
        ``into``: a new folder that everything goes into (then every copy of the folder goes)."""
        dest = into or self.roots[target]
        going = [i for i in range(self.count) if into or i != target]
        inside = next((self.roots[i] for i in going if is_inside(dest, self.roots[i])), None)
        if inside is not None:
            raise OSError(f"{dest} is inside {inside}, which goes to the trash afterwards: nothing was done")
        make = PlanMaker(old)
        made: Set[str] = set()                              # folders, by their way from ``dest``

        def folder(rel: str, there: Callable[[], bool]) -> None:
            if rel not in made and not there():
                make.make_folder(dest, os.path.join(dest, rel) if rel else dest, rel or name_of(dest))
            made.add(rel)

        def folders_above(e: Entry) -> None:
            chain = []
            up = e.parent
            while up is not None and up.rel not in made:
                chain.append(up)
                up = up.parent
            for up in reversed(chain):
                folder(up.rel, lambda: not up.rel and os.path.isdir(dest) if into else up.has(target))

        for e in self.files():
            d = self.decide(e, target, rule, picks, naming)
            there = None if into else e.versions[target]
            if d.kind == "out" and there is not None:
                make.remove(dest, there.path, e.rel, there)
            if d.kind in ("ign", "out") or not d.keep:
                continue
            main = target if target in d.keep else d.keep[0]
            if into or d.keep != [target]:
                folders_above(e)
            if into or main != target:
                make.copy(dest, self.roots[main], e.versions[main], os.path.join(dest, e.rel), e.rel, there)
            for i in d.keep:
                if i == main:
                    continue
                rel = os.path.join(os.path.dirname(e.rel), self.extra_name(e, i, naming))
                if naming == "folder":
                    for way in _folders_to(os.path.dirname(e.rel), os.path.dirname(rel)):
                        folder(way, lambda: os.path.isdir(os.path.join(dest, way)))
                make.copy(dest, self.roots[i], e.versions[i], os.path.join(dest, rel), rel)
        for i in going:
            make.remove(folder_of(self.roots[i]), self.roots[i], self.roots[i], is_dir=True)
        numbers = {root: i for i, root in enumerate(self.roots)}

        def unchanged(f: FileItem) -> None:
            if f.src in numbers:
                check_unchanged(LOCAL, self.top, numbers[f.src], self.passed_over)

        return make.plan(whole=unchanged)

    def summary(self, target: int, rule: str = "newest", picks=None) -> Tuple[int, int, int, int, int]:
        """(files copied in, bytes copied in, files replaced, bytes freed, files waiting)."""
        copied = size = replaced = waiting = 0
        for e in self.files():
            d = self.decide(e, target, rule, picks)
            if d.waiting:
                waiting += 1
            if not d.keep or d.kind in ("ign", "same"):
                continue
            for i in d.keep:
                if i != target:
                    copied += 1
                    size += e.versions[i].size
            if e.has(target) and target not in d.keep:
                replaced += 1
        freed = sum(self.folder_bytes(i) for i in range(self.count) if i != target)
        return copied, size, replaced, freed, waiting


def _folders_to(top: str, folder: str) -> List[str]:
    """The folders below ``top``, down to ``folder`` and with it (ways from the merged folder)."""
    chain: List[str] = []
    while folder != top:
        chain.append(folder)
        folder = os.path.dirname(folder)
    return chain[::-1]
