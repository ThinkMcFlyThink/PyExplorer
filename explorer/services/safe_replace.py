"""
Putting a new version of a file where an old one is - without ever being left with neither.

Writing straight over the old file empties it first: cancelled, a full drive, a server that goes
away or a power cut half-way, and the old version is gone with nothing in its place. Instead:

    target = SafeTarget(fs, path)          # path may be free, or hold the file being replaced
    ... write to target.write_to ...       # path itself if it is free, else a new file beside it
    target.commit()                        # the new version takes the old one's place, in one step
    target.discard()                       # (or: give up - the old file was never touched)

``move_into_place(fs, src, dst)`` is the same for a move within one drive (a rename), and
``copy_link(src, dst)`` for a link copied as a link.

A file never takes the place of a folder, nor a folder that of a file: that would delete
everything in it. It is refused ("in the way"). Folders of the same name are merged by whoever
plans the copy or move, item by item.

Used by both ways of copying: services/transfer_engine.py and services/fileops.py. No Qt.
"""
from __future__ import annotations

import errno
import logging
import os
import secrets
import stat as stat_mod
from typing import Optional

from ..core.platform_info import IS_WINDOWS
from ..vfs.local import is_link_path

log = logging.getLogger(__name__)

FILE, FOLDER, UNKNOWN = "file", "folder", "unknown"


def in_the_way(fs, path: str, there: str) -> OSError:
    name = fs.basename(path)
    if there == FOLDER:
        return IsADirectoryError(f"A folder called “{name}” is in the way. It was left as it is")
    return NotADirectoryError(f"A file called “{name}” is in the way. It was left as it is")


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


def beside(fs, path: str, ending: str) -> str:
    """A free name in the same folder, hidden, that still says what it belongs to."""
    folder = fs.parent(path)
    return fs.join(folder, f".{fs.basename(path)[:40]}.{secrets.token_hex(4)}.{ending}")


def put_in_place(fs, new: str, path: str) -> None:
    """``new`` (in the same folder or drive) takes the place of the file ``path``. On failure both are still
    there, under their own names."""
    try:
        fs.replace(new, path)                            # one step: there is always one of the two
        return
    except OSError as exc:
        if IS_WINDOWS and fs.is_local and isinstance(exc, PermissionError):
            raise PermissionError(f"“{fs.basename(path)}” is open in a program, or protected. "
                                  "It was left as it is") from exc
        log.debug("%s can't be replaced in one step (%s): moving the old one aside", path, exc)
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
    def __init__(self, fs, path: str, src: str = "") -> None:
        """``src``: the local file being copied, if it is one."""
        self.fs, self.path, self.write_to = fs, path, path
        there = what_is_there(fs, path)
        self.replacing = there is not None
        if there == FOLDER:
            raise in_the_way(fs, path, FOLDER)
        if not self.replacing:
            return
        if fs.is_local:
            # A link: the file it leads to gets the new version, as when writing through it - unless
            # that is the very file being copied.
            if os.path.islink(path) and not (src and _same_file(src, path)):
                self.path = os.path.realpath(path)
            if there == FILE and not os.access(self.path, os.W_OK):
                raise PermissionError(errno.EACCES, "This file is read-only", self.path)
            self.write_to = beside(fs, self.path, "part")
            os.close(os.open(self.write_to, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            fs.copy_access(self.path, self.write_to)      # (before the copy, which brings its own mode)
        else:
            self.write_to = beside(fs, self.path, "part")

    def commit(self) -> None:
        if not self.replacing:
            return
        try:
            if not self.fs.is_local:
                self.fs.copy_access(self.path, self.write_to)
            put_in_place(self.fs, self.write_to, self.path)
        except BaseException:
            self.discard()
            raise

    def discard(self) -> None:
        """Remove what was written. The file being replaced, if there is one, isn't touched."""
        try:
            self.fs.remove_file(self.write_to)
        except OSError:
            pass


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


def move_into_place(fs, src: str, dst: str) -> None:
    """Rename ``src`` to ``dst`` on the same drive. A file there is replaced; a folder never is."""
    there = what_is_there(fs, dst, follow_links=False)
    if there is None or there == UNKNOWN:
        fs.rename(src, dst)
        return
    if there == FOLDER or what_is_there(fs, src, follow_links=False) == FOLDER:
        raise in_the_way(fs, dst, there)
    if fs.is_local:
        a, b = os.lstat(src), os.lstat(dst)
        if a.st_ino and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino):
            # Two names of one file. Renaming one to the other does nothing: drop the old name -
            # unless both are the same name, reached through a linked folder.
            if not _same_file(os.path.dirname(src), os.path.dirname(dst)):
                os.remove(src)
            return
    put_in_place(fs, src, dst)


def copy_link(fs, src: str, dst: str) -> None:
    """Copy the local link ``src`` as a link. A file or link at ``dst`` is replaced."""
    there = what_is_there(fs, dst, follow_links=False)
    if there == FOLDER:
        raise in_the_way(fs, dst, FOLDER)
    made = dst if there is None else beside(fs, dst, "part")
    os.symlink(os.readlink(src), made, target_is_directory=os.path.isdir(src))
    if made != dst:
        try:
            put_in_place(fs, made, dst)
        except BaseException:
            os.remove(made)
            raise
