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
import uuid
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ...core.paths import folder_key, hide, make_private, prune
from ..disk_kind import disk_of
from ..lineup import Side
from ..safe_replace import SafeTarget

log = logging.getLogger(__name__)

MARKER = ".pyexplorer-sync"
NOTE = ("PyExplorer left this file here when it synchronised this folder: it recognises it by it. If you delete it, "
        "the next sync treats the folders as new to each other: it deletes nothing, and asks about files that differ.")
KEPT_SYNCS = 20                          # in one folder's marker
NUMBERED = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "f2fs", "jfs", "ntfs", "refs"}     # disks whose folders keep theirs
KEPT_FOR = 3 * 365 * 24 * 3600           # seconds a memory is kept without being used

Seen = Tuple[int, float, Optional[int]]  # a file in one of the folders: size, date, its number on the disk (if known)
Items = Dict[str, Tuple[Seen, ...]]      # the way to it -> what it was in each folder (a folder: ())


class Memory:
    def __init__(self, items: Optional[Items] = None, when: float = 0.0, sure: bool = False, sync_id: str = "",
                 trouble: str = "") -> None:
        self.items = items or {}
        self.when = when                 # 0: never synchronised
        self.sure = sure                 # these are the folders that were synchronised then
        self.id = sync_id
        self.trouble = trouble           # why the next two-way sync won't know what was deleted, if it won't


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
                best = Memory(_items(data, numbers, key), data["when"], True, sync_id)
        if best is not None:
            return best
        data = self._load(_by_path(sides))
        if data is not None:
            at = {folder_key(f): n for n, f in enumerate(data["folders"])}
            numbers = [at.get(folder_key(side.root), -1) for side in sides]
            if sorted(numbers) == list(range(len(data["folders"]))):
                return Memory(_items(data, numbers, key), data["when"], False, _by_path(sides))
        return Memory()

    def _load(self, sync_id: str) -> Optional[dict]:
        try:
            with gzip.open(self._path(sync_id), "rt", encoding="utf-8") as fh:
                data = json.load(fh)
            if data["version"] == 1 and isinstance(data["items"], list) and data["folders"]:
                data["when"] = float(data["when"])
                return data
        except FileNotFoundError:
            pass
        except (OSError, EOFError, ValueError, KeyError, TypeError):
            log.warning("What was synchronised last can't be read: %s", sync_id, exc_info=True)
        return None

    def _path(self, sync_id: str) -> str:
        return os.path.join(self._folder, f"{hashlib.sha1(sync_id.encode('utf-8')).hexdigest()}.json.gz")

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
        self._write(sync_id, data)
        prune(self._folder, KEPT_FOR)
        if not marked:
            return Memory(when=data["when"], sync_id=sync_id)
        for n, side in enumerate(sides):
            try:
                write_marker(side, sync_id, data["run"], n)
            except OSError as exc:
                log.info("No note can be left in %s: %s", side.root, exc)
                self._write(_by_path(sides), data)                # (so much can be known without it)
                return Memory(when=data["when"], sync_id=_by_path(sides), trouble=f"No note could be left in {side.root} "
                              f"({exc.strerror or exc}): next time, what was deleted can't be told from what is new")
        return Memory(when=data["when"], sure=True, sync_id=sync_id)

    def _write(self, sync_id: str, data: dict) -> None:
        path = self._path(sync_id)
        with gzip.open(path + ".new", "wt", encoding="utf-8", compresslevel=1) as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(path + ".new", path)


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
