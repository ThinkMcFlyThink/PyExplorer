"""
What the folders held when they were last synchronised. No Qt.

It answers two questions that looking at the folders can't:

    a file is in A and not in B     new in A, or deleted from B?
    a file differs in A and B       changed in A, in B, or in both?

Kept in PyExplorer's own configuration folder (sync/), one file for each set of folders: for every
item that was the same everywhere, its size and date in each of them.

When it may be trusted
----------------------
What isn't there any more counts as deleted - and is then deleted in the other folders - only if it is
surely the same folders that were synchronised last. Another stick at the same letter, a mount point
with nothing mounted, or a folder put back from a backup would otherwise look as if you had deleted
everything. So each two-way sync leaves a small hidden file, ``.pyexplorer-sync``, in every folder, with
a new random word in it, and that word is in the memory too. Only if all of them agree is the memory
``sure``. If not, the folders are new to each other: nothing is deleted.

The file also holds the number the disk gave the folder. A copy of the folder has the file as well, but
another number - and who knows whether everything was copied.

Mirror and update never ask what was deleted, so they leave no file in your folders. Their memory, found
by the folders' paths, only tells that a file hasn't changed since it was copied, for servers that
don't keep a file's date.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import secrets
import time
import unicodedata
import uuid
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ...core.formatting import reason
from ...core.paths import folder_key, hide, is_inside, make_private, prune
from ..disk_kind import disk_of
from ..lineup import Side
from ..safe_replace import SafeTarget

log = logging.getLogger(__name__)

MARKER = ".pyexplorer-sync"
ENDING = ".json.gz"
NOTE = ("PyExplorer left this file here when it synchronised this folder: it recognises it by it. If you delete it, "
        "the next sync treats the folders as new to each other: it deletes nothing, and asks about files that differ.")
KEPT_SYNCS = 20                          # in one folder's marker
NUMBERED = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "f2fs", "jfs", "ntfs", "refs"}     # disks whose folders keep theirs
KEPT_FOR = 3 * 365 * 24 * 3600           # seconds a memory is kept without being used

Seen = Tuple[int, float, Optional[int]]  # a file in one of the folders: size, date, its number on the disk (if known)
Items = Dict[str, Tuple[Seen, ...]]      # the way to it -> what it was in each folder (a folder: ())


class Memory:
    def __init__(self, items: Optional[Items] = None, when: float = 0.0, sure: bool = False, sync_id: str = "",
                 trouble: str = "", stamp: str = "", written: Optional[tuple] = None) -> None:
        self.items = items or {}
        self.when = when                 # 0: never synchronised
        self.sure = sure                 # these are the folders that were synchronised then
        self.id = sync_id
        self.trouble = trouble           # why the next two-way sync won't know what was deleted, if it won't
        self.stamp = stamp               # another one each time something is written into it...
        self.written = written           # ...and the file it was in then (both for Memories.still)


class Memories:
    def __init__(self, folder: str) -> None:
        self._folder = folder

    # -- finding it -------------------------------------------------------------------------------
    def find(self, sides: Sequence[Side], key: Callable[[str], str] = str) -> Memory:
        """The memory of these folders, in whatever order they were then. Empty, if there is none.
        ``key(way)``: how ways are written to look them up."""
        notes = [read_marker(side) for side in sides]
        best: Optional[Memory] = None
        for sync_id in set(notes[0]).intersection(*notes[1:]):
            data = self._load(sync_id)
            numbers = [note[sync_id][1] for note in notes]
            if data is None or sorted(numbers) != list(range(len(data["folders"]))) or \
                    any(note[sync_id][0] != data["run"] for note in notes):
                continue
            if best is None or data["when"] > best.when:
                best = Memory(_items(data, numbers, key), data["when"], True, sync_id, stamp=_stamp(data), written=data["written"])
        if best is not None:
            return best
        data = self._load(_by_path(sides))
        if data is not None:
            at = {folder_key(f): n for n, f in enumerate(data["folders"])}
            numbers = [at.get(folder_key(side.root), -1) for side in sides]
            if sorted(numbers) == list(range(len(data["folders"]))):
                return Memory(_items(data, numbers, key), data["when"], False, _by_path(sides), stamp=_stamp(data),
                              written=data["written"])
        return Memory()

    def still(self, memory: Memory) -> bool:
        """Is that what is remembered? Not if these folders were synchronised, or a sync of them was undone,
        since ``memory`` was read. (Usually a look at the file's date.)"""
        if not memory.stamp or memory.written is not None and memory.written == _written(self._path(memory.id)):
            return True                                           # (never synchronised, or nobody wrote anything since)
        data = self._load(memory.id)
        return data is not None and _stamp(data) == memory.stamp

    def _load(self, sync_id: str) -> Optional[dict]:
        return self._read(self._path(sync_id))

    @staticmethod
    def _read(file: str) -> Optional[dict]:
        try:
            at = _written(file)
            with gzip.open(file, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
            if data["version"] == 1 and isinstance(data["items"], list) and data["folders"]:
                data["when"], data["written"] = float(data["when"]), at
                return data
        except FileNotFoundError:
            pass
        except (OSError, EOFError, ValueError, KeyError, TypeError):
            log.warning("What was synchronised last can't be read: %s", file, exc_info=True)
        return None

    def _path(self, sync_id: str) -> str:
        return os.path.join(self._folder, hashlib.sha1(sync_id.encode("utf-8")).hexdigest() + ENDING)

    # -- writing it down ---------------------------------------------------------------------------
    def keep(self, sides: Sequence[Side], items: Iterable[Tuple[str, Tuple[Seen, ...]]], two_way: bool,
             known: Optional[Memory] = None, when: Optional[float] = None) -> Memory:
        """``items`` are the same in all of ``sides`` now. ``known``: the memory they had before. Returns the
        new one (without the items)."""
        marked = two_way or (known is not None and known.sure)
        sync_id = known.id if known is not None and known.sure else uuid.uuid4().hex if two_way else _by_path(sides)
        data = {"version": 1, "run": secrets.token_hex(8), "when": when or time.time(),
                "folders": [side.root for side in sides],
                "items": [[way, *(part for seen in versions for part in seen)] for way, versions in items]}
        make_private(self._folder)
        written = _save(self._path(sync_id), data)
        prune(self._folder, KEPT_FOR)
        if not marked:
            return Memory(when=data["when"], sync_id=sync_id, stamp=data["run"], written=written)
        for n, side in enumerate(sides):
            try:
                write_marker(side, sync_id, data["run"], n)
            except OSError as exc:
                log.info("No note can be left in %s: %s", side.root, exc)
                written = _save(self._path(_by_path(sides)), data)          # (so much can be known without it)
                return Memory(when=data["when"], sync_id=_by_path(sides), stamp=data["run"], written=written,
                              trouble=f"No note could be left in {side.root} "
                              f"({reason(exc)}): next time, what was deleted can't be told from what is new")
        return Memory(when=data["when"], sure=True, sync_id=sync_id, stamp=data["run"], written=written)

    # -- a sync that is undone -----------------------------------------------------------------------
    def undoing(self, about: dict, items: Sequence[dict]) -> Callable[[Sequence[dict]], None]:
        """Those ``items`` of a sync (as History has them, with Work's notes) are about to be undone. What is
        remembered of them goes back to what it was before the sync, and this first of all: a file that was
        copied, and is gone again, would otherwise look deleted - and the next sync would delete it in the other
        folders too. Any other memory of a folder it is in (it may have been synchronised with a third one since)
        forgets it, for the same reason. Returns what has to be called afterwards, with the items that couldn't be
        undone. Raises OSError."""
        own = about.get("memory") or ""
        now = self._exchange(own, about.get("folders") or [], _before(items))
        self._forget([it["dst"] for it in items if it.get("dst")], besides=own)

        def afterwards(failed: Sequence[dict]) -> None:
            back = {way: now[way] for way in _before(failed) if way in now}
            if back:
                self._exchange(own, about["folders"], back)
        return afterwards

    def _exchange(self, sync_id: str, folders: Sequence[str], entries: Dict[str, Optional[Sequence[Seen]]]) \
            -> Dict[str, Optional[Sequence[Seen]]]:
        """Remembers this of those items instead (None: nothing), and returns what it was until now. What an
        item was is given for each of ``folders``, in their order."""
        data = self._load(sync_id) if sync_id and entries else None
        if data is None:
            return {}                                             # (nothing is known: then nothing looks deleted)
        theirs, mine = [folder_key(f) for f in data["folders"]], [folder_key(f) for f in folders]
        known = sorted(theirs) == sorted(mine)                    # (else: which is which isn't sure any more)
        rows = {row[0]: row for row in data["items"]}
        written = {_folded(way): way for way in rows}             # (one of them may write it in other capitals)
        before: Dict[str, Optional[Sequence[Seen]]] = {}
        for way, seen in entries.items():
            row = rows.pop(way if way in rows else written.get(_folded(way)), None)
            parts = None if row is None else [tuple(row[1 + 3 * n:4 + 3 * n]) for n in range(len(row) // 3)]
            before[way] = [parts[theirs.index(f)] for f in mine] if parts and known else () if parts == [] else None
            if seen is not None and (known or not seen):
                rows[way] = [way, *(part for f in theirs for part in seen[mine.index(f)])] if seen else [way]
        self._rewrite(self._path(sync_id), data, rows.values())
        return before

    def _forget(self, paths: Sequence[str], besides: str) -> None:
        """Nothing is remembered any more of what is at ``paths``, in any memory but that one."""
        try:
            files = [os.path.join(self._folder, name) for name in os.listdir(self._folder) if name.endswith(ENDING)]
        except OSError:
            return
        for file in files:
            data = self._read(file) if paths and file != self._path(besides) else None
            if data is None:
                continue
            ways = {_folded(path[len(folder.rstrip("/\\")) + 1:].replace("\\", "/"))
                    for folder in data["folders"] for path in paths if is_inside(path, folder)}
            left = [row for row in data["items"] if _folded(row[0]) not in ways] if ways else data["items"]
            if len(left) < len(data["items"]):
                self._rewrite(file, data, left)

    def _rewrite(self, file: str, data: dict, items: Iterable[list]) -> None:
        data["items"], data["stamp"] = list(items), secrets.token_hex(8)
        data.pop("written", None)
        _save(file, data)


def _save(file: str, data: dict) -> Optional[tuple]:
    with gzip.open(file + ".new", "wt", encoding="utf-8", compresslevel=1) as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(file + ".new", file)
    return _written(file)


def _written(file: str) -> Optional[tuple]:
    """Which file that is, and when it was written. (Another one takes its place each time: _save.)"""
    try:
        st = os.stat(file)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def _stamp(data: dict) -> str:
    return data.get("stamp") or data["run"]


def _folded(way: str) -> str:
    return way.casefold() if way.isascii() else unicodedata.normalize("NFC", way).casefold()


def _before(items: Iterable[dict]) -> Dict[str, Optional[Sequence[Seen]]]:
    """The way to each item -> what was remembered of it before the sync (work.Work._for_history)."""
    out: Dict[str, Optional[Sequence[Seen]]] = {}
    for it in items:
        if "rel" in it:
            out[it["rel"]] = it.get("seen")
        if it.get("was"):
            out[it["was"][0]] = it["was"][1]
    return out


def _by_path(sides: Sequence[Side]) -> str:
    return "paths " + json.dumps(sorted(folder_key(side.root) for side in sides))


def _items(data: dict, numbers: List[int], key: Callable[[str], str]) -> Items:
    """``numbers[i]``: which folder of the memory the one that is number i now was."""
    out: Items = {}
    for way, *parts in data["items"]:
        out[key(way)] = tuple((parts[3 * n], parts[3 * n + 1], parts[3 * n + 2]) for n in numbers) if parts else ()
    return out


# -- the hidden file in each folder --------------------------------------------------------------------
def _number(side: Side) -> Optional[int]:
    """The folder's number on its disk, where it keeps it for good."""
    if not side.fs.is_local or disk_of(side.root).system.lower() not in NUMBERED:
        return None
    return os.stat(side.root).st_ino or None


def read_marker(side: Side) -> Dict[str, Tuple[str, int]]:
    """{sync: (the word of its last time, which of its folders this is)}"""
    try:
        with side.fs.open_read(side.fs.join(side.root, MARKER)) as fh:
            data = json.loads(fh.read(256 * 1024).decode("utf-8"))
        number = _number(side)
        if number is not None and data.get("folder") not in (None, number):
            return {}                                             # (it came here with a copy of the folder)
        return {sync_id: (str(word), int(n)) for sync_id, (word, n) in data["syncs"].items()}
    except Exception:  # noqa: BLE001  (not there, not ours, a server's error: then nothing is known)
        return {}


def write_marker(side: Side, sync_id: str, word: str, number: int) -> None:
    syncs = {k: list(v) for k, v in read_marker(side).items() if k != sync_id}
    syncs[sync_id] = [word, number]
    for old in list(syncs)[:-KEPT_SYNCS]:
        del syncs[old]
    path = side.fs.join(side.root, MARKER)
    target = SafeTarget(side.fs, path, replace=True)
    try:
        with target.open() as fh:
            fh.write(json.dumps({"note": NOTE, "folder": _number(side), "syncs": syncs}, ensure_ascii=False,
                                indent=1).encode("utf-8"))
        target.commit()
    except BaseException:
        target.discard()
        raise
    if side.fs.is_local:
        hide(path)
