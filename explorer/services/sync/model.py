"""
What is synchronised, and how - as data (no Qt, no files touched).

    SyncSetup      the folders and the choices: two-way, mirror or update, what it leaves out...
    SavedSyncs     the ones that were given a name, with how each went last time (syncs.json)
"""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Dict, List, Optional, Sequence

from ...core.paths import folder_key, is_inside, name_of
from ...core.transfer_order import ORDERS
from ..old_versions import FOLDER, NOWHERE, TRASH

TWO_WAY, MIRROR, UPDATE = "two", "mirror", "update"
ASK, NEWEST = "ask", "newest"
BY_DATE, BY_CONTENT = "date", "content"
LETTERS = "ABCDE"
MOST = len(LETTERS)                      # folders at once

# Never worth a place in another folder: what systems and programs leave behind for themselves.
LEAVE_OUT = ["Thumbs.db", "ehthumbs.db", "desktop.ini", ".DS_Store", "._*", ".localized", "~$*", ".~lock.*#",
             "$RECYCLE.BIN/", "System Volume Information/", ".Trash-*/", ".Trashes/", ".Spotlight-V100/", ".fseventsd/",
             "lost+found/"]


@dataclass
class SyncSetup:
    folders: List[str] = field(default_factory=list)
    mode: str = TWO_WAY                  # two: every change goes to the others | mirror: the others become exact
                                         # copies of one | update: new and newer files go from one to the others
    source: int = 0                      # (mirror, update) the number of that one
    rule: str = ASK                      # (two) a file that changed in more than one folder: ask | newest
    compare: str = BY_DATE               # date: size and date | content: checksums
    leave_out: List[str] = field(default_factory=lambda: list(LEAVE_OUT))
    old: str = TRASH                     # where replaced and deleted files go (services/old_versions.py)
    old_folder: str = ""
    order: str = ""                      # which files go first: one of ORDERS ("": as in Settings)
    name: str = ""                       # (a saved one)
    id: str = ""
    last: Dict = field(default_factory=dict)             # how it went last time: {"when", "text", "ok"}

    @property
    def from_one(self) -> bool:
        return self.mode != TWO_WAY

    @property
    def title(self) -> str:
        return self.name or title_of(self)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Optional[SyncSetup]":
        known = {f.name for f in fields(cls)}
        try:
            setup = cls(**{k: v for k, v in data.items() if k in known})
        except TypeError:
            return None
        if not isinstance(setup.folders, list) or not all(isinstance(f, str) for f in setup.folders):
            return None
        setup.folders = setup.folders[:MOST]
        setup.mode = setup.mode if setup.mode in (TWO_WAY, MIRROR, UPDATE) else TWO_WAY
        setup.rule = setup.rule if setup.rule in (ASK, NEWEST) else ASK
        setup.compare = setup.compare if setup.compare in (BY_DATE, BY_CONTENT) else BY_DATE
        setup.old = setup.old if setup.old in (TRASH, FOLDER, NOWHERE) else TRASH
        setup.order = setup.order if setup.order in ORDERS else ""
        setup.source = setup.source if isinstance(setup.source, int) and 0 <= setup.source < len(setup.folders) else 0
        return setup


def problem_with(folders: Sequence[str], letters: Sequence[str] = LETTERS) -> str:
    """Why these can't be synchronised, or "". (Whether they are there is found out by reading them.)"""
    if len(folders) < 2 or not all(folders):
        return "Choose at least two folders"
    keys = [folder_key(f) for f in folders]
    for i, a in enumerate(keys):
        for j, b in enumerate(keys):
            if i < j and a == b:
                return f"{letters[i]} and {letters[j]} are the same folder"
            if i != j and a != b and is_inside(b, a):
                return f"{letters[j]} is inside {letters[i]}: they can't be synchronised with each other"
    return ""


def short_names(folders: Sequence[str]) -> List[str]:
    """What to call each of them: its name, and where two have the same one, what tells them apart:
    ["Work (D:)", "Work (backup)"]."""
    parts = [[p for p in re.split(r"[/\\]+", f) if p] or [f] for f in folders]
    names = [name_of(f) for f in folders]
    out = []
    for i, name in enumerate(names):
        twins = [j for j, other in enumerate(names) if j != i and other == name]
        if twins:
            for k in range(2, len(parts[i]) + 1):
                mine = parts[i][-k]
                if all(len(parts[j]) < k or parts[j][-k] != mine for j in twins):
                    name = f"{name} ({mine})"
                    break
            else:
                name = f"{name} ({LETTERS[i]})"
        out.append(name)
    return out


def title_of(setup: SyncSetup) -> str:
    names = short_names(setup.folders)
    if not setup.from_one or len(names) < 2:
        return " ⇄ ".join(names)
    return f"{names[setup.source]} → " + ", ".join(n for i, n in enumerate(names) if i != setup.source)


class SavedSyncs:
    """``store``: a core.storage.JsonStore."""

    def __init__(self, store) -> None:
        self._store = store
        data = store.load(default=None) or {}
        found = [SyncSetup.from_dict(d) for d in data.get("syncs") or [] if isinstance(d, dict)]
        self.syncs: List[SyncSetup] = [s for s in found if s is not None and s.id and len(s.folders) > 1]

    def get(self, sync_id: str) -> Optional[SyncSetup]:
        return next((s for s in self.syncs if s.id == sync_id), None)

    def put(self, setup: SyncSetup) -> None:
        """A new one, or the new state of one that is there (by its id)."""
        setup.id = setup.id or uuid.uuid4().hex[:12]
        kept = SyncSetup.from_dict(setup.to_dict())
        for n, s in enumerate(self.syncs):
            if s.id == setup.id:
                self.syncs[n] = kept
                break
        else:
            self.syncs.append(kept)
        self._save()

    def remove(self, sync_id: str) -> None:
        self.syncs = [s for s in self.syncs if s.id != sync_id]
        self._save()

    def note(self, sync_id: str, last: dict) -> None:
        setup = self.get(sync_id)
        if setup is not None:
            setup.last = last
            self._save()

    def _save(self) -> None:
        self._store.save({"version": 1, "syncs": [s.to_dict() for s in self.syncs]})
