"""
Is a path that isn't there gone - or is the drive it was on not connected?

    drives = Drives()                       what is mounted now (ask once for a lot of paths)
    drives.away("/media/me/Backup/x")       "Backup": the name of a drive that isn't here. "" if it isn't that
    lost(path, drives)                      ("missing", ""), ("away", "Backup"), ("found", "") or ("closed", why)

Linux: a USB drive has a folder in /media/<you> or /run/media/<you> while it is plugged in, and one in /mnt, or in
/etc/fstab, has one that is empty while it isn't mounted. macOS: /Volumes. Windows: its letter, or its server, isn't there.

Plain Python, no Qt. It asks the disk (and, on Windows, maybe a server): for a worker thread.
"""
from __future__ import annotations

import errno
import os
from typing import Dict, Iterable, List, Optional, Tuple

from ..core.paths import is_inside, name_of
from ..core.platform_info import IS_LINUX, IS_MAC, IS_WINDOWS, fstab_network_entries, gvfs_root, read_mounts

FOUND, MISSING, AWAY, CLOSED = "found", "missing", "away", "closed"
NOT_THERE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)
_WINDOWS_AWAY = (21, 53, 64, 67, 1167, 1219, 1231)        # not ready; no such server, share or device; no network


class Drives:
    def __init__(self, mounted: Optional[Iterable[str]] = None, holders: Optional[List[str]] = None,
                 always: Optional[Iterable[str]] = None) -> None:
        """``mounted``: where drives are now. ``holders``: folders with one for each drive in them. ``always``: folders
        that are a drive, by /etc/fstab. (None: as this computer has it.)"""
        self._mounted = set(mounted) if mounted is not None else {point for point, _kind in read_mounts()} if IS_LINUX else set()
        self._holders = holders if holders is not None else self._usual_holders()
        if always is None:
            always = [e["mountpoint"] for e in fstab_network_entries()] if IS_LINUX else []
        self._always = [p.rstrip("/") for p in always if p.rstrip("/")]
        self._known: Dict[str, bool] = {}                  # place of a drive -> it isn't here

    @staticmethod
    def _usual_holders() -> List[str]:
        if IS_LINUX:
            me = os.environ.get("USER") or os.path.basename(os.path.expanduser("~"))
            gvfs = gvfs_root()
            return [f"/media/{me}", "/media", f"/run/media/{me}", "/mnt", *([gvfs] if gvfs else [])]
        return ["/Volumes"] if IS_MAC else []

    def away(self, path: str) -> str:
        """What the drive of ``path`` is called, if it isn't connected."""
        place = self._place(path)
        if not place:
            return ""
        gone = self._known.get(place)
        if gone is None:
            gone = self._known[place] = self._is_away(place)
        return self.called(place) if gone else ""

    def _place(self, path: str) -> str:
        """The folder (or the letter) its drive has, if it isn't one that is always there."""
        if IS_WINDOWS:
            drive = os.path.splitdrive(path)[0]
            return drive + "\\" if drive else ""
        for place in self._always:
            if is_inside(path, place):
                return place
        for holder in self._holders:                       # (/media/me before /media)
            if path.startswith(holder + "/"):
                return holder + "/" + path[len(holder) + 1:].split("/", 1)[0]
        return ""

    def _is_away(self, place: str) -> bool:
        if IS_WINDOWS:
            return not os.path.exists(place)
        if place in self._mounted:
            return False
        try:
            with os.scandir(place) as it:                  # (one with something in it is just a folder)
                return next(it, None) is None
        except FileNotFoundError:
            return True
        except OSError:
            return False

    @staticmethod
    def called(place: str) -> str:
        if place.startswith("\\\\"):
            server, _, share = place.strip("\\").partition("\\")
            return f"{share} on {server}" if share else server
        return place.rstrip("\\") if place[1:2] == ":" else name_of(place)


def lost(path: str, drives: Drives, exc: Optional[OSError] = None) -> Tuple[str, str]:
    """What became of ``path``: (FOUND, MISSING, AWAY or CLOSED; the drive, or why it can't be read). ``exc``: what was
    said when it was opened, if it has been."""
    if exc is None:
        try:
            os.stat(path)
            return FOUND, ""
        except OSError as said:
            exc = said
    if exc.errno in NOT_THERE or getattr(exc, "winerror", None) in _WINDOWS_AWAY:
        drive = drives.away(path)
        return (AWAY, drive) if drive else (MISSING, "")
    return CLOSED, exc.strerror or str(exc)
