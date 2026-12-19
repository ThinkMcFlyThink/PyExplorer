"""
What kind of disk a folder is on - for whoever is going to read or write a lot there.

    disk = disk_of("/media/me/Backup")      -> Disk(kind="spinning", id="sdb", system="ext4")

    kind      ssd | spinning | stick | network | memory | unknown (and server: an sftp://, ftp://...
              connection, which takes one file at a time)
    id        the physical disk: equal for two folders on one disk, also on two partitions of it.
              "" when the system doesn't say
    system    the file system, as the operating system calls it: "ext4", "fuseblk", "NTFS", "exFAT"...

Why it matters: they want opposite things. An SSD is fastest with several files at once. A spinning
disk wants ONE (with two, its head jumps between them all the time), and so does a USB stick. A
network wants several: each small file spends most of its time waiting for an answer.

``at_once(disks)`` is that number, for work that touches all of ``disks``: the least any of them wants.

No file is opened and no server is asked: Linux answers from /proc and /sys, Windows from the
drive's own properties (which needs no administrator). No Qt.
"""
from __future__ import annotations

import logging
import os
from typing import Iterable, NamedTuple, Optional, Tuple

from ..core.platform_info import IS_LINUX, IS_WINDOWS
from .devices import NETWORK_TYPES

log = logging.getLogger(__name__)

SSD, SPINNING, STICK, NETWORK, MEMORY, UNKNOWN = "ssd", "spinning", "stick", "network", "memory", "unknown"
SERVER = "server"

# Files at once. Python runs one thread at a time between the calls to the system. On Windows each of
# those calls takes several times longer (a virus scanner looks at every file), so more threads fit.
AT_ONCE = {SSD: 8 if IS_WINDOWS else 4, SPINNING: 1, STICK: 1, NETWORK: 4, MEMORY: 4, UNKNOWN: 2, SERVER: 1}

MEMORY_SYSTEMS = {"tmpfs", "ramfs", "devtmpfs"}


class Disk(NamedTuple):
    kind: str = UNKNOWN
    id: str = ""
    system: str = ""


def at_once(disks: Iterable[Disk]) -> int:
    return min((AT_ONCE[d.kind] for d in disks), default=1)


def disk_of(path: str) -> Disk:
    """The disk ``path`` (a folder that exists) is on. Never fails: ``Disk()`` when nothing is known."""
    try:
        if IS_WINDOWS:
            return _windows(path)
        if IS_LINUX:
            return _linux(path)
        return Disk(UNKNOWN, str(os.stat(path).st_dev))
    except Exception:  # noqa: BLE001  (only how fast it goes depends on this)
        log.debug("What kind of disk is %s on?", path, exc_info=True)
        return Disk()


# ======================================================================
# Linux
# ======================================================================
def _linux(path: str, mountinfo: str = "/proc/self/mountinfo", sys_dev: str = "/sys/dev/block") -> Disk:
    number = os.stat(path).st_dev
    key = f"{os.major(number)}:{os.minor(number)}"
    system, source = _mounted(os.path.realpath(path), key, mountinfo)
    if system in MEMORY_SYSTEMS:
        return Disk(MEMORY, key, system)
    if system in NETWORK_TYPES or system == "fuse.gvfsd-fuse" or system.startswith("fuse.rclone"):
        return Disk(NETWORK, source, system)
    node = os.path.join(sys_dev, key)
    if not os.path.exists(node) and source.startswith("/dev/"):      # (btrfs gives its folders numbers of their own)
        number = os.stat(source).st_rdev
        node = os.path.join(sys_dev, f"{os.major(number)}:{os.minor(number)}")
    if not os.path.exists(node):
        return Disk(UNKNOWN, key, system)                            # (several disks joined, an encrypted folder...)
    kind, disk = block_device(os.path.realpath(node))
    return Disk(kind, disk, system)


def _mounted(path: str, key: str, mountinfo: str) -> Tuple[str, str]:
    """(file system, what is mounted) for ``path``: by its device number, else by the longest mount point above it."""
    from ..core.platform_info import _unescape
    best = ("", "", "")
    with open(mountinfo, encoding="utf-8", errors="surrogateescape") as fh:
        for line in fh:
            left, _, right = line.partition(" - ")
            parts, rest = left.split(), right.split()
            if len(parts) < 5 or len(rest) < 2:
                continue
            system, source = rest[0], _unescape(rest[1])
            if parts[2] == key:
                return system, source
            point = _unescape(parts[4])
            if len(point) >= len(best[0]) and (path == point or path.startswith(point.rstrip("/") + "/")):
                best = (point, system, source)
    return best[1], best[2]


def _read(*parts: str) -> str:
    try:
        with open(os.path.join(*parts), encoding="ascii", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def block_device(node: str) -> Tuple[str, str]:
    """(kind, name of the physical disk) of a block device's folder in /sys. One made of others
    (encrypted, LVM, RAID) is as slow as its slowest: spinning if any of them is."""
    if os.path.exists(os.path.join(node, "partition")):
        node = os.path.dirname(node)
    name = os.path.basename(node)
    try:
        parts = sorted(os.listdir(os.path.join(node, "slaves")))
    except OSError:
        parts = []
    if parts:
        below = [block_device(os.path.realpath(os.path.join(node, "slaves", p))) for p in parts]
        kinds = {kind for kind, _ in below}
        kind = next((k for k in (STICK, SPINNING, UNKNOWN) if k in kinds), SSD)
        return kind, "+".join(sorted({disk for _, disk in below}))
    if _read(node, "removable") == "1" or name.startswith("mmcblk"):
        return STICK, name
    return {"0": SSD, "1": SPINNING}.get(_read(node, "queue", "rotational"), UNKNOWN), name


# ======================================================================
# Windows
# ======================================================================
DRIVE_REMOVABLE, DRIVE_REMOTE, DRIVE_RAMDISK = 2, 4, 6
IOCTL_STORAGE_QUERY_PROPERTY, IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x2D1400, 0x2D1080
DEVICE_PROPERTY, SEEK_PENALTY_PROPERTY = 0, 7                # STORAGE_PROPERTY_ID
BUS_USB = 7                                                 # STORAGE_BUS_TYPE


def _windows(path: str) -> Disk:
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    root = ctypes.create_unicode_buffer(1024)
    if not kernel32.GetVolumePathNameW(ctypes.c_wchar_p(path), root, len(root)):     # (also a drive mounted in a folder)
        raise ctypes.WinError(ctypes.get_last_error())
    where = root.value if root.value.endswith("\\") else root.value + "\\"
    drive = kernel32.GetDriveTypeW(ctypes.c_wchar_p(where))
    if drive == DRIVE_REMOTE or where.startswith("\\\\") and not where.startswith(("\\\\?\\", "\\\\.\\")):
        return Disk(NETWORK, where.lower())                                          # (nothing more is asked of a server)
    name = ctypes.create_unicode_buffer(64)
    kernel32.GetVolumeInformationW(ctypes.c_wchar_p(where), None, 0, None, None, None, name, len(name))
    if drive == DRIVE_RAMDISK:
        return Disk(MEMORY, where.lower(), name.value)
    number, seeks, usb = _ask_drive(kernel32, where)
    return Disk(windows_kind(drive == DRIVE_REMOVABLE, seeks, usb), where.lower() if number is None else f"disk{number}",
                name.value)


def windows_kind(removable: bool, seeks: Optional[bool], usb: Optional[bool]) -> str:
    """``seeks``: does the disk lose time moving its head? None if it doesn't say, as most USB
    enclosures don't: those are taken for a spinning one."""
    if seeks:
        return SPINNING
    if removable:
        return STICK
    if seeks is None:
        return SPINNING if usb else UNKNOWN
    return SSD


def _ask_drive(kernel32, root: str) -> Tuple[Optional[int], Optional[bool], Optional[bool]]:
    """(number of the physical disk, does it seek, is it on USB) - None for what isn't answered.
    The volume is opened without any access rights, which is enough to ask about it."""
    import ctypes
    from ctypes import wintypes
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                         wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    volume = ctypes.create_unicode_buffer(64)
    if not kernel32.GetVolumeNameForVolumeMountPointW(ctypes.c_wchar_p(root), volume, len(volume)):
        return None, None, None
    handle = kernel32.CreateFileW(volume.value.rstrip("\\"), 0, 3, None, 3, 0, None)     # share read + write, existing
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return None, None, None

    def ask(code: int, question: bytes, room: int) -> bytes:
        given = ctypes.create_string_buffer(question, max(1, len(question)))
        answer, got = ctypes.create_string_buffer(room), wintypes.DWORD(0)
        ok = kernel32.DeviceIoControl(handle, code, given if question else None, len(question), answer, room,
                                      ctypes.byref(got), None)
        return answer.raw[:got.value] if ok else b""

    def prop(which: int, room: int) -> bytes:
        return ask(IOCTL_STORAGE_QUERY_PROPERTY, which.to_bytes(4, "little") + bytes(8), room)

    try:
        numbers = ask(IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 12)        # DeviceType, DeviceNumber, PartitionNumber
        seeks = prop(SEEK_PENALTY_PROPERTY, 12)                       # Version, Size, IncursSeekPenalty (one byte)
        about = prop(DEVICE_PROPERTY, 1024)                           # ...BusType at byte 28
    finally:
        kernel32.CloseHandle(handle)
    return (int.from_bytes(numbers[4:8], "little") if len(numbers) >= 8 else None,
            bool(seeks[8]) if len(seeks) >= 9 else None,
            int.from_bytes(about[28:32], "little") == BUS_USB if len(about) >= 32 else None)
