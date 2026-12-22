"""
Tags written into the files themselves, as Dolphin (Linux) and Finder (macOS) do it. No Qt.

    read(path) -> ("Work",)      () = it has none; None = it can't say (the drive can't keep such things, Windows)
    write(path, names, colour)   False if it can't be done; the tags are then only in PyExplorer's own list
    read_folder(paths, token)    the same for many, giving up early on a drive that can't

Linux: the extended attribute "user.xdg.tags", the names with commas between them (freedesktop.org's common extended
attributes). macOS: "com.apple.metadata:_kMDItemUserTags", a property list of "name\\ncolour number". A link has no
attributes of its own; its tags stay in PyExplorer's list.
"""
from __future__ import annotations

import errno
import os
import plistlib
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..core.platform_info import IS_LINUX, IS_MAC

LINUX, MAC = "user.xdg.tags", "com.apple.metadata:_kMDItemUserTags"
# Finder's colours by their number, and the nearest of ours (core/folder_colors.PALETTE)
_FINDER = {"#8b949e": 1, "#57ab5a": 2, "#986ee2": 3, "#539bf5": 4, "#e3b341": 5, "#e5534b": 6, "#f0883e": 7,
           "#39c5bb": 4, "#e275ad": 3, "#a1785c": 1}
_NONE = {errno.ENODATA if hasattr(errno, "ENODATA") else 61, 93}                      # (macOS: ENOATTR)


class _Mac:
    """Extended attributes on macOS (Python only has them on Linux)."""

    def __init__(self) -> None:
        import ctypes
        self._c = ctypes
        self._lib = ctypes.CDLL(None, use_errno=True)

    def _path(self, path: str) -> bytes:
        return os.fsencode(path)

    def get(self, path: str, name: str) -> bytes:
        size = self._lib.getxattr(self._path(path), name.encode(), None, 0, 0, 0)
        if size >= 0:
            buf = self._c.create_string_buffer(size)
            size = self._lib.getxattr(self._path(path), name.encode(), buf, size, 0, 0)
            if size >= 0:
                return buf.raw[:size]
        number = self._c.get_errno()
        raise OSError(number, os.strerror(number), path)

    def set(self, path: str, name: str, value: Optional[bytes]) -> None:
        bad = self._lib.removexattr(self._path(path), name.encode(), 0) if value is None else \
            self._lib.setxattr(self._path(path), name.encode(), value, len(value), 0, 0)
        number = self._c.get_errno() if bad else 0
        if number and not (value is None and number in _NONE):
            raise OSError(number, os.strerror(number), path)


_mac: Optional[_Mac] = None


def _get(path: str) -> bytes:
    global _mac
    if IS_MAC:
        _mac = _mac or _Mac()
        return _mac.get(path, MAC)
    return os.getxattr(path, LINUX)


def _set(path: str, value: Optional[bytes]) -> None:
    global _mac
    if IS_MAC:
        _mac = _mac or _Mac()
        _mac.set(path, MAC, value)
    elif value is None:
        try:
            os.removexattr(path, LINUX)
        except OSError as exc:
            if exc.errno not in _NONE:
                raise
    else:
        os.setxattr(path, LINUX, value)


def possible() -> bool:
    return IS_MAC or (IS_LINUX and hasattr(os, "getxattr"))


def unpack(raw: bytes, mac: bool = IS_MAC) -> Tuple[str, ...]:
    if mac:
        try:
            names = [str(t).split("\n")[0] for t in plistlib.loads(raw)]
        except Exception:  # noqa: BLE001  (whatever another program left there)
            return ()
    else:
        names = raw.decode("utf-8", "replace").split(",")
    return tuple(dict.fromkeys(" ".join(n.split())[:60] for n in names if n.strip()))


def pack(names: Sequence[str], colour: Callable[[str], str] = lambda name: "", mac: bool = IS_MAC) -> Optional[bytes]:
    if not names:
        return None
    if mac:
        return plistlib.dumps([f"{n}\n{_FINDER.get(colour(n), 0)}" for n in names], fmt=plistlib.FMT_BINARY)
    return ",".join(names).encode("utf-8")


def read(path: str) -> Optional[Tuple[str, ...]]:
    if not possible():
        return None
    try:
        return unpack(_get(path))
    except OSError as exc:
        return () if exc.errno in _NONE else None


def write(path: str, names: Sequence[str], colour: Callable[[str], str] = lambda name: "") -> bool:
    if not possible() or os.path.islink(path):
        return False
    try:
        _set(path, pack(names, colour))
        return True
    except OSError:
        return False                                          # (not yours, or a drive that can't: PyExplorer knows it)


def write_many(wanted: Dict[str, Tuple[str, ...]], colour: Callable[[str], str]) -> List[str]:
    """(Worker thread) Returns those that took it."""
    return [path for path, names in wanted.items() if write(path, names, colour)]


def read_many(paths: Iterable[str], token=None, rest: Callable[[], None] = lambda: None) -> List[Tuple[str, Tuple[str, ...]]]:
    """(Worker thread) Every file that can say what tags it has, and what it says. A drive that can't keep them is
    known after the first file. ``rest()`` is called now and then."""
    out: List[Tuple[str, Tuple[str, ...]]] = []
    if not possible():
        return out
    for n, path in enumerate(paths):
        if n % 256 == 255:
            rest()
            if token is not None:
                token.check()
        try:
            out.append((path, unpack(_get(path))))
        except OSError as exc:
            if exc.errno in _NONE:
                out.append((path, ()))
            elif exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
                break
    return out
