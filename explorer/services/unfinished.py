"""
Tidying up after a copy that was cut off - by a power cut, a crash, or the program being killed.

While they are copied, files have temporary names (".photo.jpg.1a2b3c4d-7.part"), and get their own
once they are checked (services/group_copy.py, safe_replace.py). So nothing half-copied ever looks
like a copy. But the ones on their way when everything stopped stay behind, hidden. Therefore:

    note = Note(folder, "1a2b3c4d")       a transfer writes down where it puts temporary files
    note.add("/mnt/usb/photos", 3)        ...BEFORE the first one of group 3 goes there
    note.finished(3)                      every file of group 3 has its name, or is gone
    note.close()                          the transfer ended by itself: nothing is left over

    tidy_up(folder) -> files removed      when the program starts

Only files with the mark of such a transfer in their name are removed. It is a random number made
for that one transfer, so nothing else can have it. The note of a transfer that is still running, in
another window of the program, is left alone: it is locked. If a folder isn't there - its drive isn't
plugged in - the note is kept for another time, KEEP_DAYS at most.

A note that can't be written stops nothing: then the worst is a few hidden files. No Qt.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Dict, Set, Tuple

from ..core.paths import cache_dir, make_private
from ..core.platform_info import IS_WINDOWS

log = logging.getLogger(__name__)

KEEP_DAYS = 60
REWRITE_AFTER = 5000                 # lines: a transfer through many folders starts its note afresh now and then
MARK = re.compile(r"[0-9a-f]{8,32}")


def unfinished_dir() -> str:
    """Where the notes of this user are."""
    return os.path.join(cache_dir(), "unfinished")


class Note:
    def __init__(self, folder: str, mark: str) -> None:
        self.path = os.path.join(folder, f"{mark}.txt")
        self._lock = threading.Lock()
        self._file = None
        self._lines = 0
        self._where: Dict[int, Set[str]] = {}              # group -> folders with temporary files of it
        self._broken = False

    def add(self, folder: str, group: int = 0) -> None:
        if folder in self._where.get(group, ()):           # (nearly always: files come folder by folder)
            return
        with self._lock:
            self._where.setdefault(group, set()).add(folder)
            self._write([group, folder])

    def finished(self, group: int = 0) -> None:
        with self._lock:
            if self._where.pop(group, None) is None:
                return
            if self._lines < REWRITE_AFTER:
                self._write([group])
                return
            self._shut()
            for number, folders in self._where.items():
                for folder in folders:
                    self._write([number, folder])

    def close(self) -> None:
        with self._lock:
            self._where.clear()
            self._shut()
            try:
                os.remove(self.path)
            except OSError:
                pass

    def _write(self, line: list) -> None:
        if self._broken:
            return
        try:
            if self._file is None:
                make_private(os.path.dirname(self.path))
                self._file = open(self.path, "w", encoding="ascii")      # (json writes any name in plain letters)
                _lock(self._file)
                self._lines = 0
            self._file.write(json.dumps(line) + "\n")
            self._file.flush()                                           # (to the system: it outlives this program)
            self._lines += 1
        except OSError:
            log.warning("Couldn't note down where files are being copied to", exc_info=True)
            self._broken = True

    def _shut(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


def _lock(fh) -> bool:
    """Lock a note for as long as it is open. False: another window of the program has it. (Windows
    needs none: a file that is open there can't be removed or renamed by others.)"""
    if IS_WINDOWS:
        return True
    import fcntl
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def tidy_up(folder: str) -> int:
    """Remove what transfers that were cut off left behind. Returns how many files that were."""
    removed = 0
    try:
        names = [n for n in os.listdir(folder) if n.endswith((".txt", ".old"))]
    except OSError:
        return 0
    for name in names:
        mark = name.partition(".")[0]
        if not MARK.fullmatch(mark):
            continue                                                     # (not a note of ours)
        path = os.path.join(folder, name)
        try:
            if IS_WINDOWS and not name.endswith(".old"):
                os.rename(path, path + ".old")                           # (refused while it is in use)
                path += ".old"
            with open(path, encoding="ascii") as fh:
                if not _lock(fh):
                    continue
                found, all_seen = _remove_parts(_folders_in(fh), mark)
            removed += found
            if not all_seen and time.time() - os.path.getmtime(path) < KEEP_DAYS * 86400:
                continue                                                 # (a drive that isn't plugged in: another time)
        except (OSError, ValueError):
            continue
        try:
            os.remove(path)
        except OSError:
            pass
    if removed:
        log.info("Removed %d half-copied files of transfers that were cut off", removed)
    return removed


def _folders_in(fh) -> Set[str]:
    """The folders where there can still be temporary files."""
    where: Dict[int, Set[str]] = {}
    for text in fh:
        try:
            line = json.loads(text)
        except ValueError:
            continue                                                     # (the last line, cut off in the middle)
        if isinstance(line, list) and len(line) == 2 and isinstance(line[1], str):
            where.setdefault(line[0], set()).add(line[1])
        elif isinstance(line, list) and len(line) == 1:
            where.pop(line[0], None)
    return set().union(*where.values()) if where else set()


def _remove_parts(folders: Set[str], mark: str) -> Tuple[int, bool]:
    """(files removed, were all the folders there to look into)"""
    part = re.compile(r"\..*\." + mark + r"-[0-9a-z]+\.part", re.DOTALL)
    removed, all_seen = 0, True
    for folder in folders:
        try:
            with os.scandir(folder) as it:
                left = [e.path for e in it if part.fullmatch(e.name) and e.is_file(follow_symlinks=False)]
        except OSError:
            all_seen = False
            continue
        for path in left:
            try:
                os.remove(path)
                removed += 1
            except OSError:
                all_seen = False
    return removed, all_seen
