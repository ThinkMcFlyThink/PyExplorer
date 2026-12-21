"""
Transfer model - what the copy/move window shows, as plain data (no Qt, no I/O).

    Transfer      one copy or move the user started - or a sync or a merge, which copy to
                  several folders, rename and remove: what, where, when, how fast, and
                  one FileItem per file/folder with its state
    TransferLog   every transfer of this session (and earlier ones, from
                  transfers.json): the window doubles as a transfer history that
                  the user clears on demand

The engine (services/transfer_engine.py) fills these in from a worker thread;
the UI (ui/transfers/) only reads them, on a timer. Attribute writes are
atomic under the GIL, so no locks are needed for the display.

File states
-----------
    pending -> copying -> verifying -> verified        (green tick)
                                     -> verify_failed   (red cross: hashes differ)
                       -> copied        (verification off)
                       -> failed        (red cross, with the reason)
    moved       a whole item moved by renaming (same drive: nothing to verify)
    removed     (a sync) deleted, or put in the trash
    inside_failed  (a folder) something in it failed: red too, but it is that something which counts
    skipped     the user chose "skip" for a name conflict, or it was better left alone
    not_copied  never reached: the transfer was cancelled or a drive was full
"""
from __future__ import annotations

import time
import uuid
from collections import Counter
from operator import attrgetter
from typing import Dict, List, NamedTuple, Optional, Tuple

from .formatting import human_size, plural

PENDING, COPYING, VERIFYING = "pending", "copying", "verifying"
VERIFIED, COPIED, MOVED, REMOVED = "verified", "copied", "moved", "removed"
FAILED, VERIFY_FAILED, SKIPPED, NOT_COPIED = "failed", "verify_failed", "skipped", "not_copied"
INSIDE_FAILED = "inside_failed"

GOOD = {VERIFIED, COPIED, MOVED, REMOVED}
BAD = {FAILED, VERIFY_FAILED, INSIDE_FAILED}
FINAL = GOOD | BAD | {SKIPPED, NOT_COPIED}

STATE_LABELS: Dict[str, str] = {
    PENDING: "Waiting", COPYING: "Copying", VERIFYING: "Verifying", VERIFIED: "Verified", COPIED: "Copied",
    MOVED: "Moved", REMOVED: "Removed", FAILED: "Failed", INSIDE_FAILED: "Failed", VERIFY_FAILED: "Verification failed",
    SKIPPED: "Skipped", NOT_COPIED: "Not copied",
}

# A transfer's kind -> what it does, and did
KINDS: Dict[str, Tuple[str, str]] = {
    "copy": ("Copying", "Copied"), "move": ("Moving", "Moved"), "sync": ("Synchronising", "Synchronised"),
    "merge": ("Merging", "Merged"), "trash": ("Removing", "Removed"),
}

# Transfer states
PREPARING, RUNNING, PAUSED = "preparing", "running", "paused"
DONE, CANCELLED, NO_SPACE, ERROR = "done", "cancelled", "no_space", "error"
ACTIVE = {PREPARING, RUNNING, PAUSED}

COUNT_AT_ONCE = 2000              # so few files are counted whenever somebody asks (see Transfer.tally)
COUNT_SHARE = 20                  # more of them: at most 1/20 of the time goes into counting, while it runs

RECENT = 15                       # seconds: what the time left is worked out from
MAX_SAMPLES = 600                 # speed plot points kept per transfer (every 0.5 s: 5 minutes, then thinned)
SAVE_BUDGET_FILES = 50_000        # full file lists written to transfers.json, newest transfers first
MAX_BAD_ROWS = 10_000             # failed / not-copied rows always saved (per transfer), whatever the budget


class FileItem:
    __slots__ = ("src", "dst", "rel", "size", "is_dir", "state", "error", "action", "top", "replace", "mtime",
                 "exact", "expect")

    def __init__(self, src: str, dst: str, rel: str, size: int = 0, is_dir: bool = False,
                 action: str = "file", top: int = 0, state: str = PENDING, error: str = "",
                 replace: bool = False, mtime: float = 0.0, exact: bool = False, expect=None) -> None:
        self.src = src
        self.dst = dst
        self.rel = rel              # shown in the list: path below the copied item ("Photos/2024/a.jpg")
        self.size = size
        self.is_dir = is_dir
        self.action = action        # file | mkdir | rename | link | remove
        self.top = top              # which of the transfer's sources it belongs to
        self.state = state
        self.error = error
        self.replace = replace      # a file is there, and the user said it may be replaced
        self.mtime = mtime          # from the listing (a server isn't asked again; has it changed since?)
        self.exact = exact          # it gets this very name or none: never "photo (2).jpg"
        self.expect = expect        # (size, date) of what is replaced, renamed or removed: else it is left alone

    @property
    def label(self) -> str:
        """Its state in words."""
        if self.state == NOT_COPIED and self.action in ("remove", "rename"):
            return "Not removed" if self.action == "remove" else "Not renamed"
        return STATE_LABELS.get(self.state, self.state)

    def arrived_as(self, dst: str, name: str) -> None:
        """Its name was taken by the time it arrived, so it got another one ("photo (2).jpg")."""
        self.dst = dst
        self.rel = f"{self.rel.rpartition('/')[0]}/{name}".lstrip("/")

    def to_list(self) -> list:
        return [self.src, self.dst, self.rel, self.size, self.is_dir, self.state, self.error]

    @classmethod
    def from_list(cls, row: list) -> "FileItem":
        src, dst, rel, size, is_dir, state, error = row
        if state not in FINAL:
            state = NOT_COPIED                    # the app closed mid-transfer
        return cls(src, dst, rel, int(size), bool(is_dir), state=state, error=error)


class Tally(NamedTuple):
    files: Dict[str, int]         # state -> how many files are in it
    folders: Dict[str, int]       # the same for the folders


_state_of = attrgetter("state")


class Transfer:
    def __init__(self, kind: str, sources: List[str], dest: str, verify: bool = True, algorithm: str = "",
                 title: str = "") -> None:
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind                          # one of KINDS
        self.title = title                        # a sync's or a merge's name ("Work ⇄ NAS")
        self.sources = list(sources)
        self.dest = dest
        self.verify = verify
        self.algorithm = algorithm
        self.state = PREPARING
        self.message = ""                         # e.g. "Not enough space on Backup: needs 12 GB, 3 GB free"
        self.started = time.time()
        self.finished = 0.0
        self.files: List[FileItem] = []
        self.total_bytes = 0
        self.done_bytes = 0                       # bytes written (verification reads are not counted)
        self.current = ""                         # the file being worked on
        self.at = -1                              # ...and about where it is in ``files``
        self.samples: List[Tuple[float, float]] = []   # (seconds since start, bytes per second)
        self.files_trimmed = 0                    # loaded from disk without all its rows (budget)
        self.active_seconds = 0.0                 # time spent copying (pauses excluded): for the average speed
        self.job = None                           # core.tasks.Job (status bar + cancel), while running
        self._tally: Optional[Tally] = None       # the last count, and until when it is good enough
        self._tally_until = 0.0

    # -- numbers ------------------------------------------------------------------
    def tally(self) -> Tally:
        """How many files and folders there are, by state. Exact once the transfer has ended. While
        it runs the last count may be given again: the window asks several times a second, and going
        through half a million files each time left the copying hardly any time of its own (Python
        does one thing at a time) - it went 30 times slower."""
        now = time.monotonic()
        if self._tally is not None and now < self._tally_until and len(self.files) > COUNT_AT_ONCE:
            return self._tally
        files = self.files
        folders = Counter(f.state for f in files if f.is_dir)
        counts = Counter(map(_state_of, files))
        counts.subtract(folders)
        self._tally = Tally({state: n for state, n in counts.items() if n > 0}, dict(folders))
        took = time.monotonic() - now
        self._tally_until = now + took * COUNT_SHARE if self.active else float("inf")
        return self._tally

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def verb(self) -> str:
        return KINDS.get(self.kind, KINDS["copy"])[0 if self.active else 1]

    def counts(self) -> Dict[str, int]:
        """state -> how many files (folders aren't counted) are in it."""
        return dict(self.tally().files)

    @property
    def file_count(self) -> int:
        return sum(self.tally().files.values()) + self.files_trimmed

    @property
    def folder_count(self) -> int:
        return sum(self.tally().folders.values())

    @property
    def progress(self) -> float:
        if self.total_bytes:
            return min(1.0, self.done_bytes / self.total_bytes)
        tally = self.tally()
        counts = tally.files or tally.folders
        if not counts:
            return 1.0 if not self.active else 0.0
        return sum(n for state, n in counts.items() if state in FINAL) / sum(counts.values())

    @property
    def elapsed(self) -> float:
        return (self.finished or time.time()) - self.started

    @property
    def average_speed(self) -> float:
        seconds = self.active_seconds or self.elapsed
        return self.done_bytes / seconds if seconds > 0 else 0.0

    @property
    def current_speed(self) -> float:
        return self.samples[-1][1] if self.samples and self.active else 0.0

    @property
    def recent_speed(self) -> float:
        """Over the last RECENT seconds: steadier than current_speed, for the time that is left."""
        if not self.samples or not self.active:
            return 0.0
        since = self.samples[-1][0] - RECENT
        recent = []
        for at, speed in reversed(self.samples):
            if at < since:
                break
            recent.append(speed)
        return sum(recent) / len(recent)

    @property
    def eta(self) -> Optional[float]:
        speed = self.recent_speed or self.average_speed
        if not self.active or speed <= 0 or not self.total_bytes:
            return None
        return max(0.0, (self.total_bytes - self.done_bytes) / speed)

    @property
    def failed(self) -> int:
        """Files that failed, and folders that did so by themselves (one that can't be read or made)."""
        tally = self.tally()
        return sum(tally.files.get(s, 0) for s in BAD) + tally.folders.get(FAILED, 0)

    @property
    def ok(self) -> bool:
        """Finished, and every file arrived (verified where verification was on)."""
        return self.state == DONE and self.failed == 0 and not self.counts().get(NOT_COPIED)

    def did(self) -> str:
        """What a sync or a merge has done: "63 copied (84 MB), 2 renamed, 1 removed"."""
        c = self.counts()
        copied = c.get(VERIFIED, 0) + c.get(COPIED, 0)
        parts = [f"{copied:,} copied ({human_size(self.done_bytes)})"] if copied else []
        parts += [f"{c[state]:,} {word}" for state, word in ((MOVED, "renamed"), (REMOVED, "removed")) if c.get(state)]
        return ", ".join(parts) or "nothing to do"

    def outcome(self) -> str:
        """How it ended, in a line: "Copied 63 files (84 MB) at 112 MB/s - all verified"."""
        good = sum(n for state, n in self.counts().items() if state in GOOD)
        text = f"{self.verb} {self.title}: {self.did()}" if self.title else \
            f"{self.verb} {plural(good, 'file')} ({human_size(self.done_bytes)})"
        if self.done_bytes:
            text += f" at {human_size(self.average_speed)}/s"
        if self.state == NO_SPACE:
            return self.message.split(". ")[0] + (f" - {text}" if good else "")
        if self.state == CANCELLED:
            return f"Cancelled - {text}"
        if self.failed:
            return f"{text} - {self.failed:,} failed"
        return text + (" - all verified" if self.verify and good else "")

    def add_sample(self, speed: float) -> None:
        self.samples.append((self.elapsed, speed))
        if len(self.samples) > MAX_SAMPLES:          # long transfer: keep the whole curve, at half the detail
            self.samples = self.samples[::2]

    def finish(self, state: str, message: str = "") -> None:
        for f in self.files:
            if f.state not in FINAL:
                f.state = NOT_COPIED
        self.state = state
        if message:
            self.message = message
        self.finished = time.time()
        self.current = ""
        self._tally = None                        # (from now on the count is exact)

    # -- saving ------------------------------------------------------------------
    def to_dict(self, max_files: Optional[int] = None) -> dict:
        rows = self.files
        trimmed = self.files_trimmed
        if max_files is not None and len(rows) > max_files:
            bad = [f for f in rows if f.state in BAD or f.state == NOT_COPIED]
            rows = bad[:MAX_BAD_ROWS]                    # keep what the user needs to act on
            trimmed += len([f for f in self.files if not f.is_dir]) - len([f for f in rows if not f.is_dir])
        return {"id": self.id, "kind": self.kind, "title": self.title, "sources": self.sources, "dest": self.dest,
                "verify": self.verify,
                "algorithm": self.algorithm, "state": self.state if not self.active else CANCELLED,
                "message": self.message, "started": self.started, "finished": self.finished or time.time(),
                "total_bytes": self.total_bytes, "done_bytes": self.done_bytes, "active_seconds": self.active_seconds,
                "samples": self.samples[-120:], "files_trimmed": trimmed, "files": [f.to_list() for f in rows]}

    @classmethod
    def from_dict(cls, d: dict) -> Optional["Transfer"]:
        try:
            t = cls(d["kind"], d["sources"], d["dest"], bool(d.get("verify", True)), d.get("algorithm", ""),
                    d.get("title", ""))
            t.id = d["id"]
            t.state = d.get("state", DONE)
            t.message = d.get("message", "")
            t.started = float(d["started"])
            t.finished = float(d.get("finished") or t.started)
            t.total_bytes = int(d.get("total_bytes") or 0)
            t.done_bytes = int(d.get("done_bytes") or 0)
            t.active_seconds = float(d.get("active_seconds") or 0)
            t.samples = [tuple(s) for s in d.get("samples") or []]
            t.files_trimmed = int(d.get("files_trimmed") or 0)
            t.files = [FileItem.from_list(r) for r in d.get("files") or []]
            return t
        except (KeyError, TypeError, ValueError):
            return None


class TransferLog:
    """All transfers, newest last. ``store`` is a core.storage.JsonStore (or None)."""

    def __init__(self, store=None, keep=lambda: True) -> None:
        self._store = store
        self._keep = keep
        self.transfers: List[Transfer] = []
        self.dirty = False
        if store is not None and keep():
            data = store.load(default=None) or {}
            loaded = [Transfer.from_dict(d) for d in data.get("transfers") or [] if isinstance(d, dict)]
            self.transfers = [t for t in loaded if t is not None]

    def add(self, transfer: Transfer) -> None:
        self.transfers.append(transfer)
        self.dirty = True

    def get(self, transfer_id: str) -> Optional[Transfer]:
        return next((t for t in self.transfers if t.id == transfer_id), None)

    def active(self) -> List[Transfer]:
        return [t for t in self.transfers if t.active]

    def clear(self, transfer_ids: Optional[List[str]] = None) -> None:
        """Forget finished transfers (all, or the given ones). Running ones stay."""
        ids = set(transfer_ids) if transfer_ids is not None else None
        self.transfers = [t for t in self.transfers if t.active or (ids is not None and t.id not in ids)]
        self.dirty = True

    def save(self) -> None:
        if self._store is None:
            return
        if not self._keep():
            try:
                self._store.path.unlink()
            except OSError:
                pass
            self.dirty = False
            return
        budget = SAVE_BUDGET_FILES
        out = []
        for t in reversed(self.transfers):               # newest get their full file lists first
            d = t.to_dict(max_files=max(0, budget))
            budget -= len(t.files) if len(d["files"]) == len(t.files) else 0
            out.append(d)
        out.reverse()
        self._store.save({"version": 1, "transfers": out})
        self.dirty = False
