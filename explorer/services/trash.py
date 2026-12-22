"""
The trash: putting things in, seeing what is in it, and getting them back. No Qt.

    put(path) -> id               into the trash. The id finds it again later (undo); "" where the system
                                  doesn't say what it made of it (Windows: see find)
    items() -> [TrashItem]        everything in it, from every drive
    find(origin, when)            what was at ``origin`` and went to the trash at about ``when``
    restore(item, to, copy)       back to where it was, or to ``to``. Never over something that is there
    erase(item)                   gone for good
    has_trash(path)               would the trash keep what is deleted there?

Each system keeps a trash of its own making, and we use that one, so the desktop's trash, the Recycle Bin or
Finder show the same things:

    Linux     the freedesktop.org Trash specification: ~/.local/share/Trash for your home's drive, and
              .Trash-1000 (or .Trash/1000) at the top of every other one; in each, files/ with the things
              and info/ with where each was and when it went
    Windows   $Recycle.Bin on every built-in drive, a folder for each user in it: $Rxxxxxx.txt is the file,
              $Ixxxxxx.txt says where it was
    macOS     ~/.Trash, and .Trashes on other drives. Where something was is only known for what
              PyExplorer put there (History); anything else can be taken out to a folder you choose

What a drive says about its own trash isn't believed blindly: it may come from somebody else. A trash folder
that is a link is ignored, and something can only be "put back" onto the drive it is on.
"""
from __future__ import annotations

import errno
import logging
import os
import stat as stat_mod
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import quote, unquote_to_bytes

from ..core.paths import is_inside
from ..core.platform_info import IS_MAC, IS_WINDOWS, read_mount_specs
from .devices import NETWORK_TYPES
from .disk_io import rename_new

try:
    from send2trash import send2trash as _send2trash         # (Windows and macOS; Linux needs nothing)
except ImportError:
    _send2trash = None

log = logging.getLogger(__name__)

SEARCH_BACK = 6 * 3600             # seconds: a big folder can take a while to get to the trash
PATIENCE = 3.0                     # seconds a network drive gets to say what is in its trash
A_MOMENT = 1.0                     # seconds for which it is known where the trash folders are


@dataclass
class TrashItem:
    id: str                        # where it is now: a path inside the trash
    name: str                      # what it was called
    origin: str                    # where it was ("" = not known)
    deleted: float
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    is_link: bool = False
    record: str = ""               # the file that says all this


def _look(path: str, name: str, origin: str, deleted: float, record: str = "") -> Optional[TrashItem]:
    try:
        st = os.lstat(path)
    except OSError:
        return None                                           # (a note about something that is gone)
    is_dir = stat_mod.S_ISDIR(st.st_mode)
    return TrashItem(path, name, origin, deleted or st.st_ctime, is_dir, 0 if is_dir else st.st_size, st.st_mtime,
                     stat_mod.S_ISLNK(st.st_mode), record)


def _real_folder(path: str) -> bool:
    try:
        return stat_mod.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _remove(path: str) -> None:
    """Delete a thing in the trash, with all in it. Folders you may not write to are opened up first
    (they are yours, and on their way out)."""
    from ..vfs.local import LocalFileSystem
    local = LocalFileSystem()
    try:
        local.remove_tree(path)
    except PermissionError:
        if not _real_folder(path):
            raise
        for folder, subs, _files in os.walk(path):             # (never through links: os.walk doesn't follow them)
            for name in [""] + subs:
                inner = os.path.join(folder, name) if name else folder
                if _real_folder(inner):
                    os.chmod(inner, 0o700)
        local.remove_tree(path)


class _Bin:
    """What the systems' trashes have in common."""

    def put(self, path: str) -> str:
        raise NotImplementedError

    def items(self) -> List[TrashItem]:
        raise NotImplementedError

    def changed(self) -> object:
        """Something else whenever there may be something else in the trash."""
        raise NotImplementedError

    def forget(self, item: TrashItem) -> None:
        """``item`` isn't in the trash any more."""
        if item.record:
            try:
                os.unlink(item.record)
            except FileNotFoundError:
                pass

    def restore(self, item: TrashItem, to: str = "", copy: Optional[Callable[[str, str], str]] = None) -> str:
        dest = to or item.origin
        if not dest:
            raise OSError(f"It isn't known where “{item.name}” was: restore it to a folder you choose")
        folder = os.path.dirname(dest)
        os.makedirs(folder, exist_ok=True)
        try:
            rename_new(item.id, dest)
        except FileExistsError:
            raise FileExistsError(errno.EEXIST, f"There is something called “{os.path.basename(dest)}” in {folder} again") \
                from None
        except OSError as exc:
            if exc.errno != errno.EXDEV or copy is None:
                raise
            copy(item.id, dest)                                # (to another drive: copied, checked, then removed)
        self.forget(item)
        return dest

    def erase(self, item: TrashItem) -> None:
        _remove(item.id)
        self.forget(item)


# ======================================================================
# Linux
# ======================================================================
class FreedesktopTrash(_Bin):
    _NOT_DRIVES = {"proc", "sysfs", "cgroup", "cgroup2", "devpts", "devtmpfs", "securityfs", "debugfs", "tracefs", "pstore",
                   "bpf", "autofs", "mqueue", "hugetlbfs", "fusectl", "configfs", "efivarfs", "binfmt_misc", "ramfs",
                   "squashfs", "nsfs", "rpc_pipefs", "fuse.gvfsd-fuse", "fuse.portal", "fuse.snapfuse", "selinuxfs"}

    def __init__(self, home: str = "", mounts: Callable[[], List[Tuple[str, str, str]]] = read_mount_specs,
                 uid: Optional[int] = None) -> None:
        self._home_bin = home
        self._mounts = mounts
        self._uid = os.getuid() if uid is None else uid
        self._read: Dict[str, Tuple[int, str, str, float]] = {}    # note -> (its date, name, origin, when)
        self._places: Tuple[float, List[Tuple[str, str]], Dict[Tuple[str, int], str]] = (-1e9, [], {})

    @property
    def home(self) -> str:
        return self._home_bin or os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "Trash")

    # -- where they are ----------------------------------------------------------------
    def _of_drive(self, top: str) -> Iterator[str]:
        """The trash folders a drive may have, the preferred one first."""
        shared = os.path.join(top, ".Trash")
        try:
            st = os.lstat(shared)
            if stat_mod.S_ISDIR(st.st_mode) and st.st_mode & stat_mod.S_ISVTX:        # (as the specification wants it)
                yield os.path.join(shared, str(self._uid))
        except OSError:
            pass
        yield os.path.join(top, f".Trash-{self._uid}")

    def _bins(self, network: bool = True) -> List[Tuple[str, str]]:
        """[(trash folder, top of its drive)] - "" for the home's, whose notes hold whole paths."""
        out = [(self.home, "")] if _real_folder(self.home) else []
        slow, found = [], []

        def look(top: str, into: list) -> None:
            into.extend((path, top) for path in self._of_drive(top) if _real_folder(path))

        for _source, top, kind in self._mounts():
            if kind in self._NOT_DRIVES or top.startswith(("/proc/", "/sys/", "/run/user/", "/snap/")):
                continue
            if kind in NETWORK_TYPES or kind.startswith("fuse."):
                slow.append(top)                               # (a server that is off would hold up the rest)
            else:
                look(top, out)
        if network and slow:
            threads = [threading.Thread(target=look, args=(top, found), daemon=True) for top in slow]
            for t in threads:
                t.start()
            until = time.monotonic() + PATIENCE
            for t in threads:
                t.join(max(0.0, until - time.monotonic()))
            out += list(found)
        return list(dict.fromkeys(out))

    def _known(self) -> Tuple[List[Tuple[str, str]], Dict[Tuple[str, int], str]]:
        """The trash folders that answer at once, and the tops of drives found so far (_top_of), as they were a moment
        ago. (When a thousand files went in, all drives were looked at a thousand times: half of the time it took.)"""
        now = time.monotonic()
        if now - self._places[0] > A_MOMENT:
            self._places = (now, self._bins(network=False), {})
        return self._places[1:]

    # -- what is in them ---------------------------------------------------------------
    def items(self) -> List[TrashItem]:
        out: List[TrashItem] = []
        for folder, top in self._bins():
            out += self._items_in(folder, top)
        return out

    def _items_in(self, folder: str, top: str) -> List[TrashItem]:
        files, info = os.path.join(folder, "files"), os.path.join(folder, "info")
        if not _real_folder(files):
            return []
        out, noted = [], set()
        try:
            notes = [e for e in os.scandir(info) if e.name.endswith(".trashinfo")] if _real_folder(info) else []
        except OSError:
            notes = []
        for note in notes:
            stem = note.name[:-len(".trashinfo")]
            noted.add(stem)
            try:
                stamp = note.stat(follow_symlinks=False).st_mtime_ns
            except OSError:
                continue
            known = self._read.get(note.path)
            if known is None or known[0] != stamp:
                known = self._read[note.path] = (stamp, *self._read_note(note.path, top))
            _stamp, name, origin, when = known
            if 0 <= stamp / 1e9 - when < 2:                    # (the note itself only says the second)
                when = stamp / 1e9
            item = _look(os.path.join(files, stem), name or stem, origin, when, note.path)
            if item is not None:
                out.append(item)
        try:
            lost = [n for n in os.listdir(files) if n not in noted]
        except OSError:
            lost = []
        for name in lost:                                      # (put there without a note: it can still be taken out)
            item = _look(os.path.join(files, name), name, "", 0.0)
            if item is not None:
                out.append(item)
        return out

    @staticmethod
    def _read_note(path: str, top: str) -> Tuple[str, str, float]:
        """(name, where it was, when it went) - "" for what can't be read, or can't be right."""
        origin, when = "", 0.0
        try:
            with open(path, "rb") as fh:
                lines = fh.read(64 * 1024).split(b"\n")
        except OSError:
            return "", "", 0.0
        for line in lines:
            key, _, value = line.partition(b"=")
            if key == b"Path" and not origin:
                origin = os.fsdecode(unquote_to_bytes(value.strip()))
            elif key == b"DeletionDate" and not when:
                try:
                    when = datetime.strptime(value.strip().decode("ascii")[:19], "%Y-%m-%dT%H:%M:%S").timestamp()
                except (ValueError, OverflowError, OSError):
                    pass
        name = os.path.basename(origin.rstrip("/"))
        if "\0" in origin or name in (".", ".."):
            return "", "", when
        if top:                                                # (a drive's own: paths on that drive, and no others)
            origin = os.path.normpath(os.path.join(top, origin)) if origin else ""
            if origin and not is_inside(origin, top):
                origin = ""
        return name, os.path.normpath(origin) if os.path.isabs(origin) else "", when

    def changed(self) -> object:
        out = []
        for folder, _top in self._bins(network=False):
            for part in ("files", "info"):
                try:
                    out.append(os.stat(os.path.join(folder, part)).st_mtime_ns)
                except OSError:
                    out.append(0)
        return tuple(out)

    def forget(self, item: TrashItem) -> None:
        super().forget(item)
        self._read.pop(item.record, None)

    # -- putting things in -------------------------------------------------------------
    def put(self, path: str) -> str:
        path = os.path.abspath(path)
        st = os.lstat(path)
        bins, tops = self._known()
        for folder, _top in bins:
            if is_inside(path, folder) or is_inside(folder, path):
                raise OSError("It is in the trash already, or the trash is in it")
        home = self.home
        problem: Optional[OSError] = None
        if self._device_of(home) == st.st_dev:
            try:
                return self._put_into(path, home, "", st)
            except OSError as exc:
                if exc.errno != errno.EXDEV:                   # (one device, mounted in two places)
                    raise
        here = (os.path.dirname(path), st.st_dev)
        if here not in tops:
            tops[here] = self._top_of(path, st.st_dev)
        top = tops[here]
        for folder in self._of_drive(top):
            try:
                return self._put_into(path, folder, top, st)
            except OSError as exc:
                problem = exc
        raise OSError(problem.errno if problem else errno.EIO,
                      f"The drive it is on has no trash, and none can be made there ({problem.strerror if problem else top}). "
                      "It can only be deleted permanently")

    @staticmethod
    def _device_of(path: str) -> int:
        """The device ``path`` is on, or will be once it is made."""
        while True:
            try:
                return os.stat(path).st_dev
            except OSError:
                above = os.path.dirname(path)
                if above == path:
                    return -1
                path = above

    def _top_of(self, path: str, device: int) -> str:
        """The top folder of the drive ``path`` is on."""
        mounted = max((top for _s, top, _k in self._mounts() if is_inside(path, top) and top != path), key=len, default="/")
        at = os.path.dirname(path)
        while at != mounted and os.path.dirname(at) != at:     # (a btrfs subvolume isn't in the list)
            try:
                if os.lstat(os.path.dirname(at)).st_dev != device:
                    break
            except OSError:
                break
            at = os.path.dirname(at)
        return at

    def _put_into(self, path: str, folder: str, top: str, st) -> str:
        files, info = os.path.join(folder, "files"), os.path.join(folder, "info")
        for part in (folder, files, info):
            if not _real_folder(part):
                self._places = (-1e9, [], {})                  # (one more than there were)
                os.makedirs(part, 0o700, exist_ok=False)
        if os.lstat(files).st_dev != st.st_dev:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        where = os.path.relpath(path, top) if top else path
        note = ("[Trash Info]\nPath=" + quote(os.fsencode(where)) + "\nDeletionDate=" +
                datetime.now().strftime("%Y-%m-%dT%H:%M:%S") + "\n").encode("ascii")
        for name in self._names(os.path.basename(path)):
            target, record = os.path.join(files, name), os.path.join(info, name + ".trashinfo")
            if os.path.lexists(target):
                continue
            try:
                fd = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)      # (it reserves the name)
            except FileExistsError:
                continue
            with os.fdopen(fd, "wb") as fh:
                fh.write(note)
            try:
                rename_new(path, target)
            except FileExistsError:
                os.unlink(record)
                continue
            except OSError:
                os.unlink(record)
                raise
            return target
        raise OSError("No free name in the trash")             # (not reached: the names don't end)

    @staticmethod
    def _names(name: str) -> Iterator[str]:
        """photo.jpg, photo.2.jpg, photo.3.jpg... - short enough for the note's name to fit, too."""
        stem, ext = os.path.splitext(name)
        if len(os.fsencode(ext)) > 40:
            stem, ext = name, ""
        room = 255 - len(".trashinfo") - len(os.fsencode(ext)) - 8
        while len(os.fsencode(stem)) > room:
            stem = stem[:-1]
        yield stem + ext
        n = 2
        while True:
            yield f"{stem}.{n}{ext}"
            n += 1


# ======================================================================
# Windows
# ======================================================================
_EPOCH = 11_644_473_600                                        # seconds from 1601 (Windows) to 1970
_DRIVE_FIXED = 3


def read_recycle_note(data: bytes) -> Tuple[str, float]:
    """A $I file -> (where the thing was, when it went). Windows 10 writes the path's length before it;
    older ones always leave 260 characters for it."""
    version, _size, stamp = struct.unpack_from("<qqq", data)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2:
        length = struct.unpack_from("<i", data, 24)[0]
        raw = data[28:28 + 2 * max(0, min(length, 32768))]
    else:
        raise ValueError(f"an unknown kind of note ({version})")
    return raw.decode("utf-16-le", "replace").split("\0")[0], stamp / 10_000_000 - _EPOCH


class RecycleBin(_Bin):
    def __init__(self, roots: Optional[Callable[[], List[str]]] = None, sid: str = "",
                 send: Optional[Callable[[str], None]] = None) -> None:
        self._roots = roots or self._fixed_drives
        self._sid = sid
        self._send = send or _to_recycle_bin

    @staticmethod
    def _fixed_drives() -> List[str]:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        bits = kernel32.GetLogicalDrives()
        roots = [f"{chr(65 + n)}:\\" for n in range(26) if bits & (1 << n)]
        return [r for r in roots if kernel32.GetDriveTypeW(r) == _DRIVE_FIXED]

    def _bins(self) -> List[Tuple[str, str]]:
        if not self._sid:
            self._sid = current_sid()
        out = []
        for root in self._roots():
            folder = os.path.join(root, "$Recycle.Bin", self._sid)
            if self._sid and os.path.isdir(folder):
                out.append((folder, root))
        return out

    def items(self) -> List[TrashItem]:
        out = []
        for folder, root in self._bins():
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            there = set(names)
            for name in names:
                if not name.startswith("$I"):
                    continue
                thing = "$R" + name[2:]
                if thing not in there:
                    continue
                note = os.path.join(folder, name)
                try:
                    with open(note, "rb") as fh:
                        origin, when = read_recycle_note(fh.read(70_000))
                except (OSError, ValueError, struct.error):
                    origin, when = "", 0.0
                called = origin.replace("\\", "/").rstrip("/").rpartition("/")[2]
                if origin and not is_inside(origin.lower(), root.lower()):
                    origin = ""
                item = _look(os.path.join(folder, thing), called or thing, origin, when, note)
                if item is not None:
                    out.append(item)
        return out

    def changed(self) -> object:
        out = []
        for folder, _root in self._bins():
            try:
                out.append(os.stat(folder).st_mtime_ns)
            except OSError:
                out.append(0)
        return tuple(out)

    def put(self, path: str) -> str:
        self._send(path)
        return ""                                              # (it doesn't say what it made of it: find() will)

    def forget(self, item: TrashItem) -> None:
        super().forget(item)
        try:                                                   # the bin on the desktop: full or empty?
            import ctypes
            ctypes.windll.shell32.SHUpdateRecycleBinIcon()
        except (AttributeError, OSError, ImportError):
            pass


def current_sid() -> str:
    """Windows: your account's number ("S-1-5-21-..."): the name of your folder in each Recycle Bin."""
    import ctypes
    from ctypes import wintypes
    advapi32, kernel32 = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x8, ctypes.byref(token)):       # TOKEN_QUERY
        raise ctypes.WinError()
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))                         # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError()
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError()
        try:
            return text.value or ""
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def _to_recycle_bin(path: str) -> None:
    if _send2trash is not None:
        _send2trash(path)
        return
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"            # must be double-NUL terminated
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0:
        raise OSError(f"Could not move to Recycle Bin (error {result})")


# ======================================================================
# macOS
# ======================================================================
class MacTrash(_Bin):
    def __init__(self, home: str = "", volumes: str = "/Volumes", uid: Optional[int] = None) -> None:
        self._home = home or os.path.expanduser("~/.Trash")
        self._volumes = volumes
        self._uid = uid if uid is not None else os.getuid()

    def _bins(self) -> List[str]:
        out = [self._home]
        try:
            out += [os.path.join(self._volumes, v, ".Trashes", str(self._uid)) for v in os.listdir(self._volumes)
                    if not os.path.islink(os.path.join(self._volumes, v))]
        except OSError:
            pass
        return [p for p in out if _real_folder(p)]

    def items(self) -> List[TrashItem]:
        out = []
        for folder in self._bins():
            try:
                names = os.listdir(folder)
            except OSError as exc:
                if folder == self._home:                       # (macOS guards it: PyExplorer must be allowed to look)
                    raise OSError(exc.errno, "macOS doesn't let PyExplorer look into the trash. Allow it in System Settings "
                                  "→ Privacy & Security → Full Disk Access") from None
                continue
            found = (_look(os.path.join(folder, n), n, "", 0.0) for n in names if n not in (".DS_Store", ".localized"))
            out += [item for item in found if item is not None]
        return out

    def changed(self) -> object:
        return tuple(os.stat(p).st_mtime_ns for p in self._bins())

    def put(self, path: str) -> str:
        if _send2trash is not None:
            _send2trash(path)
            return ""
        # The path is handed to the script as an ARGUMENT, never written into its text: a name
        # holding a quote (allowed on a Mac) would otherwise end the string and add commands.
        done = subprocess.run(["osascript", "-e", "on run argv", "-e",
                               'tell application "Finder" to set gone to delete (POSIX file (item 1 of argv))',
                               "-e", "return POSIX path of (gone as alias)", "-e", "end run", os.path.abspath(path)],
                              check=True, capture_output=True, timeout=30)
        return os.fsdecode(done.stdout).strip().rstrip("/")


# ======================================================================
# What the rest of PyExplorer uses
# ======================================================================
_bin: Optional[_Bin] = None


def trash_bin() -> _Bin:
    global _bin
    if _bin is None:
        _bin = RecycleBin() if IS_WINDOWS else MacTrash() if IS_MAC else FreedesktopTrash()
    return _bin


def use(other: Optional[_Bin]) -> None:
    """Another trash than the system's (the tests', so yours is never touched)."""
    global _bin
    _bin = other


def has_trash(path: str) -> bool:
    """Does the trash keep what is deleted at this local path? Windows has a Recycle Bin on built-in
    drives only: on a stick, a memory card or a network drive "move it to the Recycle Bin" deletes it
    for good, without a word. (Linux and macOS say so when they can't.)"""
    if not IS_WINDOWS:
        return True
    import ctypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == _DRIVE_FIXED
    except (AttributeError, OSError):
        return False


def put(path: str) -> str:
    return trash_bin().put(path)


def items() -> List[TrashItem]:
    return trash_bin().items()


def restore(item: TrashItem, to: str = "", copy: Optional[Callable[[str, str], str]] = None) -> str:
    return trash_bin().restore(item, to, copy)


def erase(item: TrashItem) -> None:
    trash_bin().erase(item)


def changed() -> object:
    return trash_bin().changed()


def find(origin: str, when: float = 0.0, among: Optional[List[TrashItem]] = None) -> Optional[TrashItem]:
    """The thing that was at ``origin``: the last one to go by ``when`` (the same name may have gone to the
    trash several times), or the last one of all."""
    same = [i for i in (items() if among is None else among) if i.origin and os.path.normcase(i.origin) == os.path.normcase(origin)]
    if when:
        same = [i for i in same if when - SEARCH_BACK <= i.deleted <= when + 60]
    return max(same, key=lambda i: i.deleted, default=None)

