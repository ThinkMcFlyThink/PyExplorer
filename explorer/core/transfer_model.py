"""
Transfer model - what the copy/move window shows, as plain data (no Qt, no I/O).

    Transfer      one copy or move the user started - or a sync, a merge, an archive extracted,
                  many files renamed: what, where, when, how fast, and one FileItem per
                  file/folder with its state
    TransferLog   every transfer of this session (and earlier ones): the window doubles as a
                  transfer history that the user clears on demand. In transfers.json is what the
                  list of transfers shows; the files of each are in the folder "transfers",
                  and are read when somebody looks at that transfer

The engine (services/transfer_engine.py) fills these in from a worker thread;
the UI (ui/transfers/, ui/sync/) only reads them, on a timer. Attribute writes are
atomic under the GIL, so no locks are needed for the display.

A verified file is gone through twice: written, then read back. Both count as work, so the progress
and the time left don't stand still while a big file is checked - and don't stop at 100 % for it.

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
from functools import partial
from itertools import islice
from operator import attrgetter
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from .forecast import Forecast
from .formatting import human_size, plural
from .storage import RowStore

PENDING, COPYING, VERIFYING = "pending", "copying", "verifying"
VERIFIED, COPIED, MOVED, REMOVED = "verified", "copied", "moved", "removed"
FAILED, VERIFY_FAILED, SKIPPED, NOT_COPIED = "failed", "verify_failed", "skipped", "not_copied"
INSIDE_FAILED = "inside_failed"

GOOD = {VERIFIED, COPIED, MOVED, REMOVED}
BAD = {FAILED, VERIFY_FAILED, INSIDE_FAILED}
FINAL = GOOD | BAD | {SKIPPED, NOT_COPIED}

STATE_LABELS: Dict[str, str] = {
    PENDING: "Waiting", COPYING: "Copying", VERIFYING: "Checking", VERIFIED: "Verified", COPIED: "Copied",
    MOVED: "Moved", REMOVED: "Deleted", FAILED: "Failed", INSIDE_FAILED: "Failed", VERIFY_FAILED: "Verification failed",
    SKIPPED: "Skipped", NOT_COPIED: "Not copied",
}

# A transfer's kind -> what it does, and did
KINDS: Dict[str, Tuple[str, str]] = {
    "copy": ("Copying", "Copied"), "move": ("Moving", "Moved"), "sync": ("Synchronising", "Synchronised"),
    "merge": ("Merging", "Merged"), "trash": ("Deleting", "Deleted"),
    "extract": ("Extracting", "Extracted"), "rename": ("Renaming", "Renamed"),
}

COPIES = {"copy", "move", "sync", "merge"}        # those that go file by file: in an order you can choose

# Transfer states
PREPARING, RUNNING, PAUSED = "preparing", "running", "paused"
DONE, CANCELLED, NO_SPACE, ERROR = "done", "cancelled", "no_space", "error"
ACTIVE = {PREPARING, RUNNING, PAUSED}

COUNT_AT_ONCE = 2000              # so few files are counted whenever somebody asks (see Transfer.tally)
COUNT_SHARE = 20                  # more of them: at most 1/20 of the time goes into counting, while it runs

MAX_SAMPLES = 600                 # speed plot points kept per transfer (every 0.5 s: 5 minutes, then thinned)
SAMPLES_SAVED = 120
SOURCES_SAVED = 20                # of what was selected, so many names are kept, and how many there were
SAVE_BUDGET_FILES = 50_000        # rows of full file lists that are saved, newest transfers first
MAX_BAD_ROWS = 10_000             # failed / not-copied rows always saved (per transfer), whatever the budget


class FileItem:
    __slots__ = ("src", "dst", "rel", "size", "is_dir", "state", "error", "action", "top", "replace", "mtime",
                 "exact", "expect", "done", "kept")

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
        self.done = 0               # bytes of it copied - or, while it is checked, checked (big files: they go one by one)
        self.kept = ""              # where what it replaced or removed is now (services/old_versions.py); "": nowhere

    @property
    def part(self) -> float:
        """How much of what is done with it now is done: 0..1."""
        return min(1.0, self.done / self.size) if self.size > 0 else 0.0

    @property
    def label(self) -> str:
        """Its state in words - and how far it is, if that takes a while."""
        if self.state == NOT_COPIED and self.action in ("remove", "rename"):
            return "Not deleted" if self.action == "remove" else "Not renamed"
        words = STATE_LABELS.get(self.state, self.state)
        if self.state in (COPYING, VERIFYING):
            if self.action == "rename":
                return "Renaming"
            if self.done and self.state == COPYING and self.done >= self.size:
                return "Writing it to the disk"
            if self.done:
                return f"{words} {int(self.part * 100)} %"
        return words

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
        self.items = len(self.sources)            # (an earlier session's: more than there are names)
        self.dest = dest
        self.verify = verify
        self.algorithm = algorithm
        self.order = "auto"                       # which files go first: one of transfer_order.ORDERS
        self.state = PREPARING
        self.message = ""                         # e.g. "Not enough space on Backup: needs 12 GB, 3 GB free"
        self.started = time.time()
        self.finished = 0.0
        self._files: Optional[List[FileItem]] = []            # None: not read yet (see files)
        self._read: Callable[[], List[list]] = list
        self.stored_rows = 0                      # ...and how many are saved
        self.total_bytes = 0
        self.done_bytes = 0                       # bytes written...
        self.checked_bytes = 0                    # ...and read back, to verify them
        self.current = ""                         # the file being worked on
        self.at = -1                              # ...and about where it is in ``files``
        self.forecast = Forecast()                # how long the rest will take
        self.samples: List[Tuple[float, float, float]] = []   # (seconds since start, bytes per second written, and checked)
        self.files_trimmed = 0                    # files nobody has counted: a list an older version shortened
        self.active_seconds = 0.0                 # time spent copying (pauses excluded): for the average speed
        self.job = None                           # core.tasks.Job (status bar + cancel), while running
        self._tally: Optional[Tally] = None       # the last count, and until when it is good enough
        self._tally_until = 0.0
        self._was: Optional[Tally] = None         # of an earlier session: what was counted then

    # -- its files ----------------------------------------------------------------
    @property
    def files(self) -> List[FileItem]:
        """Those of an earlier session are read when somebody asks for them. (In any thread: 50,000 take a while. See
        ``loaded``.)"""
        if self._files is None:
            files = self.fetch()
            if self._was is not None and len(files) == sum(map(sum, (counted.values() for counted in self._was))):
                self._was = None                  # (all are there: they say it better, should the app have crashed)
            self._files = files
        return self._files

    @files.setter
    def files(self, files: List[FileItem]) -> None:
        self._files = files

    def stored(self, read: Callable[[], List[list]], listed: int) -> None:
        """An earlier session's: ``read()`` gets its files, ``listed`` of them."""
        self._files, self._read, self.stored_rows = None, read, listed

    @property
    def loaded(self) -> bool:
        return self._files is not None

    def fetch(self) -> List[FileItem]:
        """Its files, without keeping them here."""
        return [FileItem.from_list(row) for row in self._read()] if self._files is None else self._files

    @property
    def listed(self) -> int:
        """How many rows ``files`` has."""
        return self.stored_rows if self._files is None else len(self._files)

    # -- numbers ------------------------------------------------------------------
    def tally(self) -> Tally:
        """How many files and folders there are, by state. Exact once the transfer has ended. While
        it runs the last count may be given again: the window asks several times a second, and going
        through half a million files each time left the copying hardly any time of its own (Python
        does one thing at a time) - it went 30 times slower."""
        if self._was is not None:
            return self._was                      # (its list may have been shortened since)
        now, running = time.monotonic(), self.active
        last = self._tally
        if last is not None and now < self._tally_until and len(self.files) > COUNT_AT_ONCE:
            return last
        files = self.files
        folders = Counter(f.state for f in files if f.is_dir)
        counts = Counter(map(_state_of, files))
        counts.subtract(folders)
        tally = Tally({state: n for state, n in counts.items() if n > 0}, dict(folders))
        self._tally_until = now + (time.monotonic() - now) * COUNT_SHARE if running else float("inf")
        self._tally = tally                       # (if it ended while they were counted, they are counted again)
        return tally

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
    def work(self) -> Tuple[int, int]:
        """(bytes gone through, bytes to go through): what is verified is written, and then read back."""
        if self.verify:
            return self.done_bytes + self.checked_bytes, self.total_bytes * 2
        return self.done_bytes, self.total_bytes

    @property
    def shares(self) -> Tuple[float, float]:
        """(copied, checked), 0..1 each: the two layers of the progress bar."""
        if self.total_bytes:
            return self.done_bytes / self.total_bytes, self.checked_bytes / self.total_bytes
        return self.progress, 0.0

    @property
    def progress(self) -> float:
        if self.total_bytes:
            done, total = self.work
            return max(0.0, min(1.0, done / total))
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
    def current_speed(self) -> Tuple[float, float]:
        """Bytes per second just now: (written, checked)."""
        return self.samples[-1][1:] if self.samples and self.active else (0.0, 0.0)

    @property
    def eta(self) -> Optional[float]:
        """Seconds that are left. (By the bytes, and by the files: see forecast.py.)"""
        done, total = self.work
        if not self.active or not total:
            return None
        left = self.forecast.seconds(total - done, len(self.files) - self.at if self.at >= 0 else 0)
        if left is None and done > 0 and self.active_seconds:
            left = max(0, total - done) * self.active_seconds / done
        return left

    @property
    def can_reorder(self) -> bool:
        """May what is left of it go in another order?"""
        return self.active and self.kind in COPIES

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
        """What a plan has done: "63 copied (84 MB), 2 renamed, 1 deleted". (A folder may be deleted in one piece,
        with all that is in it: then it says so.)"""
        files, folders = self.tally()
        copied, made = (sum(n.get(state, 0) for state in (VERIFIED, COPIED)) for n in (files, folders))
        parts = [f"{copied:,} copied ({human_size(self.done_bytes)})"] if copied else [f"{plural(made, 'folder')} made"] if made else []
        if files.get(MOVED) or folders.get(MOVED):
            parts.append(f"{files.get(MOVED, 0) + folders.get(MOVED, 0):,} renamed")
        gone = [plural(n, word) for n, word in ((files.get(REMOVED), "file"), (folders.get(REMOVED), "folder")) if n]
        if gone:
            parts.append(" and ".join(gone) + " deleted" if folders.get(REMOVED) else f"{files[REMOVED]:,} deleted")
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

    def add_sample(self, written: float, checked: float = 0.0) -> None:
        self.samples.append((self.elapsed, written, checked))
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
    def to_dict(self) -> dict:
        """All but its files."""
        files, folders = self.tally()
        return {"id": self.id, "kind": self.kind, "title": self.title, "sources": self.sources[:SOURCES_SAVED],
                "items": self.items, "dest": self.dest, "verify": self.verify, "algorithm": self.algorithm, "order": self.order,
                "state": CANCELLED if self.active else self.state, "message": self.message,
                "started": self.started, "finished": self.finished or time.time(),
                "total_bytes": self.total_bytes, "done_bytes": self.done_bytes, "checked_bytes": self.checked_bytes,
                "active_seconds": self.active_seconds,
                "samples": [(round(at, 1), int(copied), int(checked)) for at, copied, checked in self.samples[-SAMPLES_SAVED:]],
                "files_trimmed": self.files_trimmed, "counts": [dict(files), dict(folders)]}

    @classmethod
    def from_dict(cls, d: dict) -> Optional["Transfer"]:
        try:
            t = cls(d["kind"], d["sources"], d["dest"], bool(d.get("verify", True)), d.get("algorithm", ""),
                    d.get("title", ""))
            if str(d["id"]).isalnum():                # (its files are in a file of this name)
                t.id = str(d["id"])
            t.items = int(d.get("items") or len(t.sources))
            t.state = d.get("state", DONE)
            t.message = d.get("message", "")
            t.order = str(d.get("order") or "auto")
            t.started = float(d["started"])
            t.finished = float(d.get("finished") or t.started)
            t.total_bytes = int(d.get("total_bytes") or 0)
            t.done_bytes = int(d.get("done_bytes") or 0)
            t.checked_bytes = int(d.get("checked_bytes", t.done_bytes if t.verify else 0))     # (older logs didn't say)
            t.active_seconds = float(d.get("active_seconds") or 0)
            t.samples = [(s[0], s[1], s[2] if len(s) > 2 else 0.0) for s in d.get("samples") or []]
            t.files_trimmed = int(d.get("files_trimmed") or 0)
            if "counts" in d:
                t._was = Tally(*({state: int(n) for state, n in _ended(counted).items()} for counted in d["counts"]))
            else:                                     # (written by an older version: its files are in there too)
                t._files = [FileItem.from_list(row) for row in d.get("files") or []]
            return t
        except (KeyError, TypeError, ValueError, AttributeError):
            return None


def _ended(counts: Dict[str, int]) -> Counter:
    """What was still to be done when the app closed never was."""
    out: Counter = Counter()
    for state, n in counts.items():
        out[state if state in FINAL else NOT_COPIED] += n
    return out


class TransferLog:
    """All transfers, newest last. ``store`` is a core.storage.JsonStore (or None)."""

    def __init__(self, store=None, keep=lambda: True) -> None:
        self._store = store
        self._rows = RowStore(store.path.with_suffix("")) if store is not None else None      # transfers.json: transfers/
        self._keep = keep
        self._saved: Dict[str, Optional[bool]] = {}      # id -> all its files are saved (or only what went wrong)
        self.transfers: List[Transfer] = []
        self.dirty = False
        if store is not None and keep():
            data = store.load(default=None) or {}
            for d in data.get("transfers") or []:
                t = Transfer.from_dict(d) if isinstance(d, dict) else None
                if t is None:
                    continue
                self.transfers.append(t)
                if "counts" in d:
                    self._saved[t.id] = True
                    t.stored(partial(self._rows.read, t.id), int(d.get("listed") or 0))
                else:
                    self.dirty = True             # (from now on its files are kept apart)
            self._rows.known.update(self._saved)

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
        """Written by the store's thread; the window only says that it should be."""
        if self._store is not None:
            self.dirty = False
            self._store.writer.put(self._write)

    def _write(self) -> None:
        try:
            if self._keep():
                self._write_all()
            else:
                self._forget()
        except BaseException:
            self.dirty = True                     # (it is tried again)
            raise

    def _write_all(self) -> None:
        """The files of a transfer are written while it runs, once more when it has ended - and never again."""
        transfers = list(self.transfers)
        budget, entries = SAVE_BUDGET_FILES, []
        for t in reversed(transfers):                        # newest get their full file lists first
            running, listed = t.active, t.listed
            whole = listed <= budget
            if running or self._saved.get(t.id) is not whole:
                rows = t.fetch()
                if not whole:                                # (what the user needs to act on)
                    rows = list(islice((f for f in rows if f.state in BAD or f.state == NOT_COPIED), MAX_BAD_ROWS))
                self._rows.write(t.id, (f.to_list() for f in rows))
                self._saved[t.id] = None if running else whole
                t.stored_rows = len(rows)
            if whole:
                budget -= listed
            entries.append({**t.to_dict(), "listed": t.stored_rows})
        entries.reverse()
        self._store.write_long({"version": 2, "transfers": entries})
        self._rows.keep_only({t.id for t in transfers})      # (last: until now the old list spoke of them)

    def _forget(self) -> None:
        for t in self.transfers:
            t.files                               # (what is only on the disk now is still wanted in this session)
        self._saved.clear()
        self._store.path.unlink(missing_ok=True)
        self._rows.keep_only(set())
