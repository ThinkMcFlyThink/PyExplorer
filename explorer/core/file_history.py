"""
FileHistory - what PyExplorer did to your files (the History tab, Ctrl+H).

    rec = history.record("rename", [{"src": "/x/a.txt", "dst": "/x/b.txt"}])
    history.records()            -> newest first
    history.pending(rec)         -> indexes of items that can still be undone
    history.mark_undone(rec.id, [0])

Every record is one user action: a rename, a move, a copy, a new folder,
a trip to the trash... Its ``items`` are the files/folders it touched:

    {"src": old path or None, "dst": new path or None, "dir": bool,
     "undone": bool, "blocked": "why this one can't be undone" (optional),
     "bin": where it is in the trash (optional; services/trash.py)}

What a plan did (a sync, merged copies, an archive extracted) is one record of several kinds of
change: each item says which in "act" (core/changes.py), and has some more to undo it by
(services/plan.py). ``about`` is what has to be known of the whole.

What can be undone (the work itself is FileOperations.undo):
    rename  -> rename back             move   -> move back
    copy    -> trash the copies        create -> trash the new item
    trash   -> restore it              delete -> no (only listed)
    access  -> the owner and the bits as they were ("access": [mode, uid, gid])
    sync, merge, extract -> each item the way it was (services/plan_undo.py)

Kept between sessions in history.json, within a size budget: the newest
records are saved until SAVE_BUDGET_ITEMS paths are used, so a 100k-file
bulk rename stays in memory for this session but never bloats the file.
Records older than MAX_AGE_DAYS (or what Settings says) are dropped. Turning off "Keep after
closing" (setting history.keep) deletes the file and stops saving.

Plain Python, UI thread only: background code hands records over through
the dispatcher (see app.py).
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from .changes import OVERWRITE

MAX_RECORDS = 1000              # in memory (oldest dropped first)...
SAVE_BUDGET_ITEMS = 20_000      # paths written to history.json (a few MB at most)
MAX_AGE_DAYS = 30               # ...both unless Settings -> Utilities -> History says otherwise (``limits``)

# kind -> (past-tense label, undo button label or "" when it can't be undone)
KINDS: Dict[str, tuple] = {
    "rename": ("Renamed", "Rename back"),
    "move": ("Moved", "Move back"),
    "copy": ("Copied", "Remove the copies"),
    "create": ("Created", "Remove"),
    "trash": ("Moved to trash", "Restore"),
    "delete": ("Deleted permanently", ""),
    "access": ("Changed permissions", "Put back"),
    "sync": ("Synchronised", "Put back as it was"),
    "merge": ("Merged", "Put back as it was"),
    "extract": ("Extracted", "Remove what was extracted"),
}
PLANS = ("sync", "merge", "extract")                # their items say what happened to each ("act")


def can_undo_kind(kind: str) -> bool:
    return bool(KINDS.get(kind, ("", ""))[1])


@dataclass
class Record:
    id: str
    kind: str
    time: float
    items: List[dict]
    source: str = ""                    # e.g. "Rename tab", "Drag and drop" (shown as a hint)
    undone_at: float = 0.0              # last time some of it was undone
    about: dict = field(default_factory=dict)
    session_only: bool = field(default=False, compare=False)   # too big to save
    _counted: Optional[Tuple[int, int]] = field(default=None, compare=False, repr=False)      # (see counts)

    @property
    def label(self) -> str:
        return KINDS.get(self.kind, (self.kind.title(), ""))[0]

    @property
    def undo_label(self) -> str:
        return KINDS.get(self.kind, ("", ""))[1]

    def pending(self) -> List[int]:
        """Indexes of items that can still be undone."""
        if not can_undo_kind(self.kind):
            return []
        return [i for i, it in enumerate(self.items) if not it.get("undone") and not it.get("blocked")]

    def counts(self) -> Tuple[int, int]:
        """(how many can still be undone, how many have been). Remembered: a list of what was done asks for every row it
        draws, and a sync may have 20,000 items."""
        if self._counted is None:
            self._counted = len(self.pending()), sum(1 for it in self.items if it.get("undone"))
        return self._counted

    def changed(self) -> None:
        """Something about its items did."""
        self._counted = None

    @property
    def undone(self) -> bool:
        """Everything that could be undone has been."""
        return bool(self.undone_at) and not self.counts()[0]

    @property
    def partly_undone(self) -> bool:
        return all(self.counts())

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "time": self.time, "items": self.items,
                "source": self.source, "undone_at": self.undone_at, **({"about": self.about} if self.about else {})}

    @classmethod
    def from_dict(cls, d: dict) -> Optional["Record"]:
        try:
            items = [dict(it) for it in d["items"] if isinstance(it, dict)]
            return cls(str(d["id"]), str(d["kind"]), float(d["time"]), items,
                       str(d.get("source") or ""), float(d.get("undone_at") or 0), dict(d.get("about") or {}))
        except (KeyError, TypeError, ValueError):
            return None


class FileHistory:
    def __init__(self, store=None, keep: Callable[[], bool] = lambda: True,
                 on_change: Optional[Callable[[], None]] = None,
                 limits: Callable[[], Tuple[int, int]] = lambda: (MAX_AGE_DAYS, MAX_RECORDS)) -> None:
        self._store = store             # core.storage.JsonStore, or None (tests / never saved)
        self._keep = keep
        self._limits = limits           # -> (days, records); 0 days: however old
        self._on_change = on_change
        self._records: List[Record] = []          # oldest first
        self.dirty = False
        self.load()

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------
    def records(self) -> List[Record]:
        """Newest first."""
        return list(reversed(self._records))

    def get(self, record_id: str) -> Optional[Record]:
        for rec in self._records:
            if rec.id == record_id:
                return rec
        return None

    def __len__(self) -> int:
        return len(self._records)

    # ------------------------------------------------------------------
    # Changing
    # ------------------------------------------------------------------
    def record(self, kind: str, items: Iterable[dict], source: str = "", about: Optional[dict] = None) -> Optional[Record]:
        items = [dict(it) for it in items]
        if not items:
            return None
        rec = Record(uuid.uuid4().hex[:12], kind, time.time(), items, source, about=dict(about or {}))
        self._records.append(rec)
        del self._records[:-max(1, self._limits()[1])]
        self._changed()
        return rec

    def mark_undone(self, record_id: str, indexes: Iterable[int]) -> None:
        rec = self.get(record_id)
        if rec is None:
            return
        any_done = False
        for i in indexes:
            if 0 <= i < len(rec.items):
                rec.items[i]["undone"] = True
                any_done = True
        if any_done:
            rec.undone_at = time.time()
            rec.changed()
            self._changed()

    def restored(self, places: Iterable[str], origins: Iterable[str] = ()) -> None:
        """These came out of the trash some other way than by undoing: nothing is left to undo there.
        ``places``: where each was in it; ``origins``: for systems that don't say (the last to go by that path)."""
        back: Dict[str, List[int]] = {}
        changed = False
        for rec, i, it in self._in_trash(places, origins):
            if it.get("act") == OVERWRITE:                   # (an old version is back, but the new one is still there)
                it["blocked"] = "The old version was taken out of the trash"
                rec.changed()
                changed = True
            else:
                back.setdefault(rec.id, []).append(i)
        for record_id, indexes in back.items():
            self.mark_undone(record_id, indexes)
        if changed:
            self._changed()

    def gone_from_trash(self, places: Iterable[str], origins: Iterable[str] = ()) -> None:
        """These were deleted from the trash: they can't be brought back any more."""
        found = list(self._in_trash(places, origins, all_of_them=True))
        for rec, _i, it in found:
            it["blocked"] = "Deleted from the trash"
            rec.changed()
        if found:
            self._changed()

    def _in_trash(self, places: Iterable[str], origins: Iterable[str], all_of_them: bool = False) -> Iterator[Tuple[Record, int, dict]]:
        """The items that went to the trash and are still to be undone, newest record first: those at ``places``
        in it, and, where the system didn't say, those from ``origins`` (the last one each, or all of them)."""
        places, origins = set(places), set(origins)
        for rec in reversed(self._records):
            if rec.kind != "trash" and rec.kind not in PLANS:
                continue
            here = set()
            for i, it in enumerate(rec.items):
                if it.get("undone") or it.get("blocked") or rec.kind != "trash" and "bin" not in it:
                    continue
                origin = it.get("dst") if it.get("act") == OVERWRITE else it.get("src")
                if it.get("bin") in places if it.get("bin") else origin in origins:
                    here.add(origin)
                    yield rec, i, it
            if not all_of_them:
                origins -= here

    def remove(self, record_ids: Iterable[str]) -> None:
        ids = set(record_ids)
        before = len(self._records)
        self._records = [r for r in self._records if r.id not in ids]
        if len(self._records) != before:
            self._changed()

    def clear(self) -> None:
        if self._records:
            self._records = []
            self._changed()

    def _changed(self) -> None:
        self.dirty = True
        if self._on_change:
            self._on_change()

    # ------------------------------------------------------------------
    # Saving
    # ------------------------------------------------------------------
    def _to_save(self) -> List[Record]:
        """The newest records that fit in the budget (and are recent enough)."""
        cutoff = self._cutoff()
        budget = SAVE_BUDGET_ITEMS
        keep: List[Record] = []
        for rec in reversed(self._records):
            rec.session_only = rec.time < cutoff or len(rec.items) > budget      # (smaller, older ones may still fit)
            if not rec.session_only:
                budget -= len(rec.items)
                keep.append(rec)
        keep.reverse()
        return keep

    def _cutoff(self) -> float:
        """Older than this isn't kept."""
        days = self._limits()[0]
        return time.time() - days * 86400 if days else 0.0

    def limits_changed(self) -> None:
        """Fewer actions are wanted now (or more: those that are gone stay gone)."""
        del self._records[:-max(1, self._limits()[1])]
        self._changed()

    def update_session_only(self) -> None:
        """Refresh each record's ``session_only`` flag (shown in the History tab)."""
        if self._keep():
            self._to_save()
        else:
            for rec in self._records:
                rec.session_only = True

    def save(self) -> None:
        if self._store is None:
            return
        if not self._keep():
            self.forget_saved()
            return
        records = self._to_save()
        self.dirty = False
        self._store.save_long(lambda: {"version": 1, "records": [
            {**r.to_dict(), "items": [dict(it) for it in r.items]} for r in records]})     # (written by another thread)

    def forget_saved(self) -> None:
        """Delete history.json (used when "Keep after closing" is turned off)."""
        self.dirty = False
        if self._store is not None:
            self._store.remove()

    def load(self) -> None:
        if self._store is None or not self._keep():
            return
        data = self._store.load(default=None) or {}
        cutoff, most = self._cutoff(), max(1, self._limits()[1])
        records = [Record.from_dict(d) for d in data.get("records") or [] if isinstance(d, dict)]
        self._records = [r for r in records if r is not None and r.time >= cutoff][-most:]
        self.dirty = False
