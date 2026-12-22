"""
Putting a new version of a file where an old one is - without ever being left with neither.

Writing straight over the old file empties it first: cancelled, a full drive, a server that goes
away or a power cut half-way, and the old version is gone with nothing in its place. Instead:

    target = SafeTarget(fs, path, replace=True)      # path may be free, or hold the file being replaced
    with target.open() as writer: ...                # path itself if it is free, else a new file beside it
    target.commit()                                  # the new version takes the old one's place, in one step
    target.discard()                                 # (or: give up - the old file was never touched)
    target.path                                      # what it is called in the end

``move_into_place(fs, src, dst, replace)`` is the same for a move within one drive (a rename), and
``copy_link(fs, src, dst, replace)`` for a link copied as a link.

``replace`` is True only for a file the user agreed to replace. Without it, whatever has the name by
now is kept and the new one gets the next free name ("photo (2).jpg"): another program was quicker,
two files of one name were picked from different folders, or their names differ only in capitals and
the drive doesn't tell those apart. (Two such files moved into one folder left only the second.)

A file never takes the place of a folder, nor a folder that of a file: that would delete
everything in it. It is refused ("in the way"). Folders of the same name are merged by whoever
plans the copy or move, item by item.

When two folders are made the same (Sync), a file has to get exactly the name it has in the other
one, and what may be replaced or removed is what was compared, not what is there by now:

    exact=True          taken by something else since: refused, instead of "photo (2).jpg"
    expect=(size, date) the file there isn't the one that was compared any more: left alone (as_expected)
    keep_old=...        called just before the old version loses its name, to put it in the trash

Used by services/transfer_engine.py and services/group_copy.py. No Qt.
"""
from __future__ import annotations

import errno
import itertools
import logging
import os
import re
import secrets
import stat as stat_mod
import time
from typing import BinaryIO, Callable, Optional, Tuple

from ..core.paths import numbered
from ..core.platform_info import IS_WINDOWS
from ..vfs.local import is_link_path
from .disk_io import rename_new

log = logging.getLogger(__name__)

FILE, FOLDER, UNKNOWN = "file", "folder", "unknown"
SAME_TIME = 2.0                   # seconds: FAT drives, some servers and copy tools keep times no more exactly than this


def in_the_way(fs, path: str, there: str) -> OSError:
    name = fs.basename(path)
    if there == FOLDER:
        return IsADirectoryError(f"A folder called “{name}” is in the way. It was left as it is")
    return NotADirectoryError(f"A file called “{name}” is in the way. It was left as it is")


def as_expected(fs, path: str, expect: Optional[Tuple[int, float]]) -> None:
    """OSError unless the file at ``path`` still has the size and date it had when it was decided what
    happens to it."""
    if expect is None:
        return
    try:
        if fs.is_local:
            st = os.stat(path)
            size, mtime = st.st_size, st.st_mtime
        else:
            entry = fs.stat(path)
            size, mtime = entry.size, entry.mtime
    except FileNotFoundError:
        raise OSError(f"“{fs.basename(path)}” isn't there any more") from None
    if size != expect[0] or abs(mtime - expect[1]) > SAME_TIME:
        raise OSError(f"“{fs.basename(path)}” was changed in the meantime. It was left as it is")


def what_is_there(fs, path: str, follow_links: bool = True) -> Optional[str]:
    """None (nothing), FILE or FOLDER. UNKNOWN when the answer didn't come (a server's error): it
    has to be treated as if something were there. ``follow_links`` False: a link is a FILE."""
    try:
        if fs.is_local:
            if not follow_links and is_link_path(path):
                return FILE
            return FOLDER if stat_mod.S_ISDIR(os.stat(path).st_mode) else FILE
        entry = fs.stat(path)
        return FOLDER if entry.is_dir and (follow_links or not entry.is_link) else FILE
    except FileNotFoundError:
        return None
    except OSError as exc:
        return None if exc.errno == errno.ENOENT else UNKNOWN


def unique_name(fs, folder: str, name: str, is_dir: bool = False, first: int = 2) -> str:
    """'report.pdf' -> 'report (2).pdf' (the first one that doesn't exist; ``first``: from this number on)."""
    names = numbered(name, is_dir, first)
    return next(n for n in (itertools.chain([name], names) if first == 2 else names) if not _taken(fs, fs.join(folder, n)))


def _taken(fs, path: str) -> bool:
    return fs.exists(path) or (fs.is_local and os.path.lexists(path))       # (a link that leads nowhere has a name too)


def free_path(fs, path: str, is_dir: bool = False, first: int = 2) -> str:
    """``path``, or the next free name beside it ("photo (2).jpg")."""
    folder = fs.parent(path)
    return fs.join(folder, unique_name(fs, folder, fs.basename(path), is_dir, first))


def beside(fs, path: str, ending: str, mark: str = "") -> str:
    """A free name in the same folder, hidden, that still says what it belongs to."""
    folder = fs.parent(path)
    return fs.join(folder, f".{fs.basename(path)[:40]}.{mark or secrets.token_hex(4)}.{ending}")


_TEMPORARY = re.compile(r"\..*\.[0-9a-f]{8,32}(-r?[0-9a-f]+)?\.(part|old)", re.DOTALL)


def is_temporary(name: str) -> bool:
    """A name made by beside(): a file of ours on its way, or left over from a crash."""
    return _TEMPORARY.fullmatch(name) is not None


def take_name(fs, new: str, path: str, is_dir: bool = False, patience: float = 0.0, exact: bool = False) -> str:
    """``new`` is called ``path`` from now on - or, if something has that name, the next free one
    (``exact``: refused): nothing is replaced. Returns the name it got. ``patience``: seconds to wait
    while Windows says it is in use (a virus scanner or the search index often has a new file open
    for a moment)."""
    wanted, taken, waited = path, 0, 0.0
    while True:
        try:
            if fs.is_local:
                rename_new(new, path)
            elif what_is_there(fs, path) in (None, UNKNOWN):      # (a server says no itself if it exists)
                fs.rename(new, path)
            else:
                raise FileExistsError(errno.EEXIST, "It exists", path)
            return path
        except FileExistsError:
            taken += 1
            if exact or taken > 1000:
                raise in_the_way(fs, path, what_is_there(fs, path) or FILE) from None
            path = free_path(fs, wanted, is_dir, 2 if taken == 1 else taken + 1)
        except PermissionError:
            if not IS_WINDOWS or waited >= patience:
                raise
            waited += _wait(waited)


def _wait(waited: float) -> float:
    pause = min(max(waited, 0.01), 0.5)
    time.sleep(pause)
    return pause


def put_in_place(fs, new: str, path: str, patience: float = 0.0) -> None:
    """``new`` (in the same folder or drive) takes the place of the file ``path``. On failure both are still
    there, under their own names. ``patience``: see take_name."""
    waited = 0.0
    while True:
        try:
            fs.replace(new, path)                        # one step: there is always one of the two
            return
        except OSError as exc:
            if IS_WINDOWS and fs.is_local and isinstance(exc, PermissionError):
                if waited < patience:
                    waited += _wait(waited)
                    continue
                raise PermissionError(f"“{fs.basename(path)}” is open in a program, or protected. "
                                      "It was left as it is") from exc
            log.debug("%s can't be replaced in one step (%s): moving the old one aside", path, exc)
            break
    # Some servers (and some mounted ones) don't rename over an existing file: the old one steps
    # aside, and comes back if the new one can't take its place.
    aside = beside(fs, path, "old")
    try:
        fs.rename(path, aside)
    except OSError:
        if what_is_there(fs, path) is not None:
            raise
        fs.rename(new, path)                              # (there was nothing there after all)
        return
    try:
        fs.rename(new, path)
    except BaseException as exc:
        try:
            fs.rename(aside, path)
        except OSError:
            raise OSError(f"{exc}. The old version is still there, now called “{fs.basename(aside)}”") from exc
        raise
    try:
        fs.remove_file(aside)
    except OSError:
        log.warning("The replaced file could not be removed: %s", aside)


class SafeTarget:
    def __init__(self, fs, path: str, src: str = "", replace: bool = False, mark: str = "",
                 free: bool = False, exact: bool = False, expect: Optional[Tuple[int, float]] = None,
                 keep_old: Optional[Callable[[str], None]] = None) -> None:
        """``src``: the local file being copied, if it is one. ``replace``: the user agreed to
        replace what is there. ``mark``: write beside it even when the name is free, with this in
        the temporary name - then only a whole, checked file is ever called ``path``. ``free``:
        nothing has that name, so it needn't be asked (a folder just made on a server). ``exact``,
        ``expect``, ``keep_old``: see the top of this file."""
        self.fs, self.path, self.write_to = fs, path, path
        self._wanted = path
        self._exact, self._expect, self._keep_old = exact, expect, keep_old
        self.replacing = False
        self._private = bool(src)                    # (until it gets the permissions of ``src``)
        self._made = False
        there = what_is_there(fs, path) if replace or not (mark or free) else None     # (marked: commit() finds out)
        if replace and there is not None:
            self.replacing = True
            if there == FOLDER:
                raise in_the_way(fs, path, FOLDER)
            as_expected(fs, path, expect)
            if fs.is_local:
                # A link: the file it leads to gets the new version, as when writing through it - unless
                # that is the very file being copied.
                if os.path.islink(path) and not (src and _same_file(src, path)):
                    self.path = os.path.realpath(path)
                if there == FILE and not os.access(self.path, os.W_OK):
                    raise PermissionError(errno.EACCES, "This file is read-only", self.path)
            self.write_to = beside(fs, self.path, "part", mark)
        elif mark or there == UNKNOWN:
            self.write_to = beside(fs, path, "part", mark)
        elif there is not None:                      # something took the name since the user was asked
            if exact:
                raise in_the_way(fs, path, there)
            self.path = self.write_to = free_path(fs, path)

    def open(self) -> BinaryIO:
        """The new file, to write to. It is always a new one: if something takes the name at this
        very moment, it keeps it and the next free one is used."""
        tries = 0
        while True:
            try:
                self._made = not self.fs.is_local                 # (a server may have made it and then fail)
                writer = self.fs.open_new(self.write_to, self._private or self.replacing)
                break
            except FileExistsError:
                tries += 1
                if self.write_to != self.path or self._exact or tries > 1000:
                    raise
                self.path = self.write_to = free_path(self.fs, self._wanted, first=tries + 1)
        self._made = True
        if self.replacing and self.fs.is_local:
            self.fs.copy_access(self.path, self.write_to)         # (before the copy, which brings its own mode)
        return writer

    def commit(self) -> None:
        """It is finished: from now on it is called ``path``, and discard() leaves it alone."""
        try:
            if self.replacing:
                as_expected(self.fs, self.path, self._expect)     # (it may have taken a while to get here)
                if not self.fs.is_local:
                    self.fs.copy_access(self.path, self.write_to)
                if self._keep_old is not None:
                    self._keep_old(self.path)
                put_in_place(self.fs, self.write_to, self.path, patience=0.5)
            elif self.write_to != self.path:
                self.path = take_name(self.fs, self.write_to, self.path, patience=2.0, exact=self._exact)
        except BaseException:
            self.discard()
            raise
        self._made = False

    def discard(self) -> None:
        """Remove what was written - if anything was: never something that isn't ours. The file
        being replaced, if there is one, isn't touched."""
        if not self._made:
            return
        self._made = False
        try:
            self.fs.remove_file(self.write_to)
        except PermissionError:
            if IS_WINDOWS and self.fs.is_local:                   # (it has the "read-only" of its original by now)
                try:
                    os.chmod(self.write_to, stat_mod.S_IWRITE)
                    os.remove(self.write_to)
                except OSError:
                    pass
        except OSError:
            pass


def look_at(reader, path: str):
    """What an original is like (os.stat) at the moment it is read: from the open file, which is
    quicker and surely the same one. None if it isn't a local file (``path`` empty)."""
    if not path:
        return None
    try:
        return getattr(reader, "stat", None) or os.fstat(reader.fileno())
    except (AttributeError, OSError, ValueError):
        try:
            return os.stat(path)
        except OSError:
            return None


def remove_original(fs, path: str, seen, size: int, mtime: float) -> None:
    """The end of a move: its copy is safe, so ``path`` goes - unless it changed since it was copied
    (a download that is still running, a program that just saved it). ``seen``: look_at() when it
    was read; ``size`` and ``mtime``: from the listing before that. Unchanged since either is enough."""
    if fs.is_local and seen is not None:
        now = os.stat(path)
        if (now.st_size, now.st_mtime_ns) != (seen.st_size, seen.st_mtime_ns) and \
                (now.st_size, now.st_mtime) != (size, mtime):
            raise OSError(errno.EBUSY, "it was changed while it was being moved. Both are there now")
    fs.remove_file(path)


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def same_folder(src_fs, a: Optional[str], dst_fs, b: str) -> bool:
    """Is ``a`` the folder ``b`` - also when written differently (a link to it, or on Windows
    other capitals)?"""
    if a is None or src_fs is not dst_fs:
        return False
    return src_fs.normalize(a) == dst_fs.normalize(b) or (src_fs.is_local and _same_file(a, b))


def is_real_folder(fs, entry) -> bool:
    """A folder whose items can be taken out of it: not a link (or a Windows junction) to one."""
    return entry.is_dir and not entry.is_link and not (fs.is_local and is_link_path(entry.path))


def _one_thing(a: str, b: str) -> bool:
    """Two names of one file (hard links), or one name reached by two ways. Links themselves, not where they lead."""
    x, y = os.lstat(a), os.lstat(b)
    return bool(x.st_ino) and (x.st_dev, x.st_ino) == (y.st_dev, y.st_ino)


def _not_onto_its_own(fs, src: str, dst: str) -> None:
    """A link put in the place of the very file it leads to would leave a link to itself, and no file."""
    if fs.is_local and is_link_path(src) and not is_link_path(dst) and _same_file(src, dst):
        raise OSError(f"This is a link to the “{fs.basename(dst)}” that is there. Both were left as they are")


def move_into_place(fs, src: str, dst: str, replace: bool = False, exact: bool = False) -> str:
    """Rename ``src`` to ``dst`` on the same drive. A file there is replaced if the user agreed
    (``replace``), otherwise both are kept (``exact``: it is refused); a folder is never replaced.
    Returns the name it got."""
    there = what_is_there(fs, dst, follow_links=False)
    if not fs.is_local and there in (None, UNKNOWN):
        fs.rename(src, dst)
        return dst
    is_dir = what_is_there(fs, src, follow_links=False) == FOLDER
    if fs.is_local and there in (FILE, FOLDER) and _one_thing(src, dst):
        # Renaming one name of a file to the other does nothing: drop the old name - unless both
        # are the same name, reached through a linked folder.
        if not is_dir and not _same_file(os.path.dirname(src), os.path.dirname(dst)):
            os.remove(src)
        return dst
    if there in (None, UNKNOWN) or not replace:
        return take_name(fs, src, dst, is_dir, exact=exact)
    if there == FOLDER or is_dir:
        raise in_the_way(fs, dst, there)
    _not_onto_its_own(fs, src, dst)
    put_in_place(fs, src, dst)
    return dst


def copy_link(fs, src: str, dst: str, replace: bool = False) -> str:
    """Copy the local link ``src`` as a link. A file or link at ``dst`` is replaced if the user
    agreed (``replace``), otherwise both are kept. Returns the name it got."""
    there = what_is_there(fs, dst, follow_links=False)
    if there is not None and not replace:
        dst, there = free_path(fs, dst), None
    if there == FOLDER:
        raise in_the_way(fs, dst, FOLDER)
    if there is not None:
        _not_onto_its_own(fs, src, dst)
    made = dst if there is None else beside(fs, dst, "part")
    os.symlink(os.readlink(src), made, target_is_directory=os.path.isdir(src))
    if made != dst:
        try:
            put_in_place(fs, made, dst)
        except BaseException:
            os.remove(made)
            raise
    return dst
