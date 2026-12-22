"""
What a careful copy needs from a disk that Python has no (quick) call for. Local files only.

    Flusher().flush(paths)        what was written to these files is on the disk itself now
    open_from_disk(fs, path)      open for reading: what comes back is read from the disk, not from memory
    KeepUp(fileno).wrote(size)    a big file that is flushed in the end is written to the disk while it is copied
    will_need(reader)             have the system read this open file in the background (Linux: CAN_TELL)
    read_whole(fs, path)          a small file, read into memory
    rename_new(old, new)          rename, but never over something that is there (FileExistsError)
    set_date(fileno, ns)          the date of a file that is still open for writing
    is_disk_full(error)           did this fail because nothing more fits?

Flushing together
-----------------
The system keeps what is written in memory for a while. "Flush" means: wait until the disk has it. That
wait is about as long for 1 KB as for a few MB - a spinning disk turns several times, an SSD empties its
own memory - so flushing a thousand small files one by one takes a thousand waits, and that was most of
the time of a copy of small files. Flushed together it is hardly more than one, and just as safe:

    Linux                   syncfs() writes out everything the file system holds, then fsync() of one file
                            has the disk empty its own memory. (NTFS through ntfs-3g and exFAT through
                            exfat-fuse keep nothing themselves, and flush the whole disk whenever one file is.)
    ...ext4 and XFS, while  that would wait for the data of those too, which can be many GB. So all of ours
    other programs write    begin to be written out, and then each is flushed: the first flush has the
    a lot                   journal written, for all of them, and the others find it done.
    Windows, NTFS and ReFS  each file's data is written out (several at once, so that the disk can put them
                            in a good order), then one full flush makes the disk keep it, with NTFS's record
                            of all the files. Git stores its objects this way.
    otherwise               file by file, as before: network drives, file systems that aren't known to do
                            the above.

No Qt. Blocking: for worker threads.
"""
from __future__ import annotations

import errno
import io
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Sequence

from ..core.platform_info import IS_LINUX, IS_WINDOWS
from .disk_kind import SPINNING, Disk, at_once, disk_of

log = logging.getLogger(__name__)

EACH_LINUX = {"ext3", "ext4", "xfs"}              # one flush covers all, and it is quick to flush each
WHOLE_LINUX = {"ext2", "btrfs", "bcachefs", "f2fs", "jfs", "reiserfs", "nilfs2", "zfs", "ntfs3", "exfat", "vfat",
               "msdos", "hfs", "hfsplus", "udf", "fuseblk", "tmpfs", "ramfs", "overlay"}    # one flush covers all
WHOLE_WINDOWS = {"NTFS", "ReFS"}
OTHERS_MOST = 64 * 1024 * 1024     # other programs' data that waits to be written: so much may be flushed with ours
FLUSH_THREADS = 8                  # flushes that a spinning disk is asked for at once: it answers them together
DISK_FULL_WINERRORS = {39, 112}    # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL


def is_disk_full(exc: BaseException) -> bool:
    if getattr(exc, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
        return True
    if getattr(exc, "winerror", None) in DISK_FULL_WINERRORS:
        return True
    text = str(exc).lower()
    return "no space left" in text or "disk full" in text or "quota exceeded" in text


def can_flush_together(disk: Disk) -> bool:
    if IS_LINUX:
        return disk.system in EACH_LINUX or disk.system in WHOLE_LINUX and _syncfs_tells()
    return IS_WINDOWS and disk.system in WHOLE_WINDOWS


def _syncfs_tells() -> bool:
    """Does the flush of a whole file system report that something couldn't be written? (Since Linux 5.8.)"""
    try:
        version = tuple(int(n) for n in os.uname().release.split("-")[0].split(".")[:2])
    except ValueError:
        return False
    return version >= (5, 8) and hasattr(_libc(), "syncfs")


def _others_wait(size: int) -> bool:
    """Is much more than ``size`` (our files) waiting to be written, to any disk?"""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            waiting = sum(int(line.split()[1]) for line in fh if line.startswith(("Dirty:", "Writeback:"))) * 1024
    except (OSError, ValueError, IndexError):
        return True
    return waiting - size > OTHERS_MOST


class Flusher:
    """Remembers which folder is on which disk, so that asking costs nothing per file."""

    def __init__(self) -> None:
        self._folders: Dict[str, int] = {}               # folder -> its device number
        self._disks: Dict[int, Disk] = {}

    def disk(self, folder: str) -> Disk:
        device = self._device(folder)
        disk = self._disks.get(device)
        if disk is None:
            disk = self._disks[device] = disk_of(folder)
        return disk

    def _device(self, folder: str) -> int:
        device = self._folders.get(folder)
        if device is None:
            if len(self._folders) > 10_000:
                self._folders.clear()
            device = self._folders[folder] = os.stat(folder).st_dev
        return device

    def flush(self, paths: Sequence[str], size: int = 0) -> Dict[str, OSError]:
        """Make sure these files (of ``size`` bytes together) are on the disk. Returns the ones that
        aren't, with the reason."""
        return self._by_disk(paths, _flush_volume, _flush_written_out, _flush_each, _others_wait(size) if IS_LINUX else False)

    def flush_names(self, paths: Sequence[str]) -> Dict[str, OSError]:
        """The same for their names: ``paths`` were just renamed to what they are called now."""
        return self._by_disk(paths, _flush_volume_names, _flush_folders, _flush_folders, True)

    def _by_disk(self, paths: Sequence[str], whole: Callable, each: Callable, otherwise: Callable,
                 busy: bool) -> Dict[str, OSError]:
        # (nearly always one disk - but a folder in the copy can be a link to another one)
        groups: Dict[int, List[str]] = {}
        bad: Dict[str, OSError] = {}
        for path in paths:
            try:
                groups.setdefault(self._device(os.path.dirname(path)), []).append(path)
            except OSError as exc:
                bad[path] = exc
        for group in groups.values():
            disk = self.disk(os.path.dirname(group[0]))
            if IS_LINUX and disk.system in EACH_LINUX and (busy or not _syncfs_tells()):
                bad.update(each(group, disk))
                continue
            if can_flush_together(disk):
                try:
                    whole(group)
                    continue
                except OSError as exc:
                    log.warning("%d files couldn't be flushed together (%s)", len(group), exc)
                    if disk.system == "fuseblk":            # its driver tells once, and not which file it was
                        bad.update(dict.fromkeys(group, exc))
                        continue
            bad.update((each if disk.system in EACH_LINUX else otherwise)(group, disk))     # (this says which file it is)
        return bad


def bytes_written(disk: Disk) -> int:
    """What was written to this disk since the computer started, by all programs (0: not known)."""
    if not IS_LINUX or not disk.id:
        return 0
    try:
        with open(f"/sys/class/block/{disk.id}/stat", encoding="ascii") as fh:
            return int(fh.read().split()[6]) * 512
    except (OSError, ValueError, IndexError):
        return 0


def _flush_volume(paths: Sequence[str]) -> None:
    if IS_WINDOWS:
        _flush_volume_windows(paths)
        return
    fd = os.open(paths[-1], os.O_RDONLY)
    try:
        if _libc().syncfs(fd):
            number = _errno()
            raise OSError(number, os.strerror(number))
        os.fsync(fd)
    finally:
        os.close(fd)


def _flush_volume_names(paths: Sequence[str]) -> None:
    """Their data is on the disk already. (NTFS keeps a record of every change in order, and a full
    flush of one file writes out all of it up to there: the new names of the others too.)"""
    if IS_WINDOWS:
        _windows().flush(paths[-1])
    else:
        _flush_volume(paths)


def _each(paths: Sequence[str], threads: int, work: Callable[[str], None]) -> Dict[str, OSError]:
    """Do ``work(path)`` for each of them, ``threads`` at once. Returns {path: error}."""
    bad: Dict[str, OSError] = {}

    def one(path: str) -> None:
        try:
            work(path)
        except OSError as exc:
            bad[path] = exc
    if threads < 2 or len(paths) < 2:
        for path in paths:
            one(path)
        return bad
    with ThreadPoolExecutor(min(threads, len(paths)), thread_name_prefix="px-flush") as pool:
        list(pool.map(one, paths))
    return bad


def _flush_one(path: str) -> None:
    if IS_WINDOWS:
        _windows().flush(path)
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _flush_each(paths: Sequence[str], disk: Disk) -> Dict[str, OSError]:
    return _each(paths, at_once([disk]), _flush_one)


def _write_out(path: str) -> None:
    """Have the system begin to write what it holds of this file. Nothing waits for that."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return                                              # (the flush will say what is wrong)
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        pass
    finally:
        os.close(fd)


def _flush_written_out(paths: Sequence[str], disk: Disk) -> Dict[str, OSError]:
    for path in paths:
        _write_out(path)
    return _each(paths, FLUSH_THREADS if disk.kind == SPINNING else 1, _flush_one)


def _flush_folders(paths: Sequence[str], disk: Disk) -> Dict[str, OSError]:
    if IS_WINDOWS:                                          # (a folder can't be flushed there: its files are)
        return _flush_each(paths, disk)
    folders: Dict[str, List[str]] = {}
    for path in paths:
        folders.setdefault(os.path.dirname(path), []).append(path)

    def flush(folder: str) -> None:
        try:
            _flush_one(folder)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOSYS, errno.EBADF):     # (some can't flush a folder: no news)
                raise
    bad = _each(list(folders), at_once([disk]), flush)
    return {path: exc for folder, exc in bad.items() for path in folders[folder]}


class KeepUp:
    """A big file is copied to memory in no time, and then its flush takes as long as the disk needs for all of
    it: half of the time nothing seems to happen. This has the disk begin with each piece as soon as it is there,
    and has the copy wait when the disk is more than a piece behind. So "copied" is what the disk has, nearly;
    and as it writes while the next piece is read, the whole takes less time than one after the other.
    (Linux. Elsewhere it does nothing, and the flush at the end does it all.)"""
    WAIT_BEFORE, WRITE, WAIT_AFTER = 1, 2, 4                 # sync_file_range's own
    SMALLEST, LARGEST = 4 << 20, 64 << 20                    # bytes in a piece: about what the disk writes in...
    QUICK, SLOW = 0.1, 0.4                                   # ...so many seconds

    def __init__(self, fileno: int, one_head: bool = False) -> None:
        """``one_head``: the file it is copied from is on the same spinning disk. Then the two take turns,
        in large pieces, instead of pulling its head to and fro."""
        self._fd, self._one_head = fileno, one_head
        self._piece = self.LARGEST if one_head else 4 * self.SMALLEST
        self._written = self._begun = 0                      # to memory; and the disk was told to write so much of it
        self._before = (0, 0)                                # the piece it was told about last
        self._works = IS_LINUX and hasattr(_libc(), "sync_file_range")

    def wrote(self, size: int) -> None:
        """``size`` more bytes were written. (The last few KB may still be in Python's buffer: they come with the
        flush at the end.) OSError if the disk couldn't write an earlier piece."""
        self._written += size
        if not self._works or self._written - self._begun < self._piece:
            return
        piece = (self._begun, self._written - self._begun)
        self._begun = self._written
        self._ask(piece, self.WRITE)
        behind, self._before = (piece if self._one_head else self._before), piece
        if behind[1]:
            began = time.monotonic()
            self._ask(behind, self.WAIT_BEFORE | self.WRITE | self.WAIT_AFTER)
            took = time.monotonic() - began
            if took < self.QUICK:
                self._piece = min(self._piece * 2, self.LARGEST)
            elif took > self.SLOW and not self._one_head:
                self._piece = max(self._piece // 2, self.SMALLEST)

    def _ask(self, piece, flags: int) -> None:
        import ctypes
        if self._works and _libc().sync_file_range(self._fd, ctypes.c_int64(piece[0]), ctypes.c_int64(piece[1]), flags):
            number = _errno()
            if number in (errno.EIO, errno.ENOSPC, errno.EDQUOT):      # (said once, here: the flush wouldn't any more)
                raise OSError(number, os.strerror(number))
            self._works = False                              # (this file system can't)


# ======================================================================
# Reading what is on the disk, not what is in memory
# ======================================================================
CAN_TELL = IS_LINUX and hasattr(os, "posix_fadvise")


def will_need(reader) -> None:
    """Tell the system that this file will be read: it begins now, beside whatever else it reads."""
    if CAN_TELL:
        try:
            os.posix_fadvise(reader.fileno(), 0, 0, os.POSIX_FADV_WILLNEED)
        except (AttributeError, OSError, ValueError):
            pass


def read_whole(fs, path: str) -> io.BytesIO:
    """The file, read into memory now, to be read from there. Its ``stat``: what it was like then."""
    with fs.open_read(path) as fh:
        st = os.fstat(fh.fileno())
        whole = io.BytesIO(fh.read())
    whole.stat = st
    return whole


def open_from_disk(fs, path: str):
    """``fs.open_read(path)``, past the system's memory of the file. It must have been flushed."""
    if IS_WINDOWS and fs.is_local:
        try:
            return _Uncached(path)
        except OSError as exc:
            log.debug("%s can't be read past the cache: %s", path, exc)
    reader = fs.open_read(path)
    try:
        os.posix_fadvise(reader.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)        # Linux: forget it
    except (AttributeError, OSError, ValueError):
        pass
    return reader


# ======================================================================
# Renaming without replacing
# ======================================================================
AT_FDCWD, RENAME_NOREPLACE = -100, 1


def rename_new(old: str, new: str) -> None:
    """Rename ``old`` to ``new``. FileExistsError when there is something called that: it is left alone."""
    if IS_WINDOWS:
        os.rename(old, new)                                  # (Windows never replaces here)
        return
    if IS_LINUX and hasattr(_libc(), "renameat2"):
        if not _libc().renameat2(AT_FDCWD, os.fsencode(old), AT_FDCWD, os.fsencode(new), RENAME_NOREPLACE):
            return
        number = _errno()
        if number not in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP):          # (a file system without it)
            raise OSError(number, os.strerror(number), new)
    if os.path.lexists(new):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), new)
    os.rename(old, new)


# ======================================================================
# The date of an open file
# ======================================================================
def set_date(fileno: int, ns: int) -> bool:
    """Set when the file was last changed (nanoseconds since 1970), through the open file itself.
    False where that doesn't work: then by name, after it is closed - Windows would put the
    present time there when a file written to is closed, unless the date came this way."""
    try:
        if not IS_WINDOWS:
            if os.utime not in os.supports_fd:
                return False
            os.utime(fileno, ns=(ns, ns))
            return True
        import msvcrt
        calls = _windows()
        date = calls.w.FILETIME()
        ticks = ns // 100 + 116_444_736_000_000_000         # (Windows counts tenths of microseconds since 1601)
        date.dwLowDateTime, date.dwHighDateTime = ticks & 0xFFFFFFFF, ticks >> 32
        pointer = calls.ctypes.byref(date)
        return bool(calls.kernel32.SetFileTime(calls.w.HANDLE(msvcrt.get_osfhandle(fileno)), None, pointer, pointer))
    except OSError:
        return False


# ======================================================================
# The system's own calls
# ======================================================================
_libc_loaded = None


def _libc():
    global _libc_loaded
    if _libc_loaded is None:
        import ctypes
        _libc_loaded = ctypes.CDLL(None, use_errno=True)
    return _libc_loaded


def _errno() -> int:
    import ctypes
    return ctypes.get_errno()


PATIENCE = 2.0                            # seconds to wait for a file that another program has open for a moment
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
SHARE_ALL, OPEN_EXISTING = 7, 3
NO_BUFFERING, SEQUENTIAL = 0x20000000, 0x08000000
FLUSH_FILE_DATA_ONLY = 1                  # NtFlushBuffersFileEx: the data goes out; no wait for the disk's own memory
ERROR_SHARING_VIOLATION, ERROR_HANDLE_EOF = 32, 38

_windows_loaded = None


class _WindowsCalls:
    """kernel32 and ntdll, with the types of what they take."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w
        self.ctypes, self.w = ctypes, w
        k = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = w.HANDLE
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
        k.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.LPDWORD, w.LPVOID]
        k.FlushFileBuffers.argtypes = [w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]
        self.flush_ex = getattr(ctypes.WinDLL("ntdll"), "NtFlushBuffersFileEx", None)       # Windows 8 and later
        if self.flush_ex is not None:
            self.flush_ex.restype = ctypes.c_long
            self.flush_ex.argtypes = [w.HANDLE, w.ULONG, w.LPVOID, w.ULONG, w.LPVOID]

    def error(self, path: str) -> OSError:
        number = self.ctypes.get_last_error()
        return OSError(0, self.ctypes.FormatError(number).strip(), path, number)

    def open(self, path: str, access: int, flags: int = 0):
        """(Virus scanners like to open a file that was just written, some without letting others in.)"""
        waited = 0.0
        while True:
            # (a long path needs the "\\?\" in front; Python adds it by itself only in its own calls)
            handle = self.kernel32.CreateFileW(long_path(path), access, SHARE_ALL, None, OPEN_EXISTING, flags, None)
            if handle is not None and handle != self.w.HANDLE(-1).value:
                return handle
            if self.ctypes.get_last_error() != ERROR_SHARING_VIOLATION or waited >= PATIENCE:
                raise self.error(path)
            pause = min(max(waited, 0.01), 0.5)
            time.sleep(pause)
            waited += pause

    def flush(self, path: str) -> None:
        """Everything about this file - and all that NTFS noted down before - is on the disk after this."""
        handle = self.open(path, GENERIC_WRITE)
        try:
            if not self.kernel32.FlushFileBuffers(handle):
                raise self.error(path)
        finally:
            self.kernel32.CloseHandle(handle)


def _windows() -> _WindowsCalls:
    global _windows_loaded
    if _windows_loaded is None:
        _windows_loaded = _WindowsCalls()
    return _windows_loaded


def long_path(path: str) -> str:
    """Windows: the form of a full path that may be longer than 260 characters."""
    if len(path) < 248 or path.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    path = os.path.abspath(path)
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def _flush_volume_windows(paths: Sequence[str]) -> None:
    calls = _windows()
    if calls.flush_ex is None:
        raise OSError(errno.ENOSYS, "This Windows can't flush the data of a file alone")

    def data_out(path: str) -> None:
        handle = calls.open(path, GENERIC_WRITE)
        try:
            answer = calls.ctypes.create_string_buffer(2 * calls.ctypes.sizeof(calls.ctypes.c_void_p))   # IO_STATUS_BLOCK
            status = calls.flush_ex(handle, FLUSH_FILE_DATA_ONLY, None, 0, answer)
            if status < 0:
                raise OSError(errno.EIO, f"Windows couldn't write it out (0x{status & 0xFFFFFFFF:08X})", path)
        finally:
            calls.kernel32.CloseHandle(handle)
    bad = _each(paths, FLUSH_THREADS, data_out)
    if bad:
        raise next(iter(bad.values()))
    calls.flush(paths[-1])


class _Uncached:
    """A file read straight from the disk: Windows leaves its own memory out of it. It wants to be
    asked for whole sectors, into memory that begins at a page - one such piece per thread is kept."""
    ROOM = 1024 * 1024
    _mine = threading.local()

    def __init__(self, path: str) -> None:
        self._calls, self._path, self._end = _windows(), path, False
        self._handle = self._calls.open(path, GENERIC_READ, NO_BUFFERING | SEQUENTIAL)
        if getattr(self._mine, "memory", None) is None:
            import mmap
            self._mine.memory = mmap.mmap(-1, self.ROOM)
            self._mine.address = self._calls.ctypes.addressof(self._calls.ctypes.c_char.from_buffer(self._mine.memory))

    def read(self, _size: int = -1) -> memoryview:
        """The next piece (up to ROOM), or nothing at the end. Good until the next read in this thread."""
        if self._end:
            return memoryview(b"")
        got = self._calls.w.DWORD(0)
        if not self._calls.kernel32.ReadFile(self._handle, self._mine.address, self.ROOM,
                                             self._calls.ctypes.byref(got), None):
            if self._calls.ctypes.get_last_error() != ERROR_HANDLE_EOF:
                raise self._calls.error(self._path)
        # A short piece is the last one. (Asking on from there, in the middle of a sector, is an error.)
        self._end = got.value < self.ROOM
        return memoryview(self._mine.memory)[:got.value]

    def close(self) -> None:
        if self._handle is not None:
            self._calls.kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

