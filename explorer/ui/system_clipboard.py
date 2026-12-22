"""
Files on their way to other programs and back: on the SYSTEM clipboard, and while
they are dragged. So copy/cut/paste and dragging work between PyExplorer and other
file managers (Explorer, Finder, Dolphin, Nautilus...), mail programs...

    put_files(paths, cut), get_files()               the clipboard
    paths_to_mime(paths), paths_from_mime(mime)      what is dragged

We write the file list in every common format:
  * our own (INTERNAL_MIME)               - the exact paths, also of things that aren't local files
  * text/uri-list (file:// URLs)          - understood everywhere
  * x-special/gnome-copied-files          - GNOME/Nautilus/Thunar: "copy" or "cut"
  * application/x-kde-cutselection        - KDE/Dolphin: "1" means cut
  * Preferred DropEffect                  - Windows Explorer: 2 = move, 5 = copy
and read them back the same way.
"""
from __future__ import annotations

import os
import struct
from typing import List, Tuple
from urllib.parse import quote_from_bytes, unquote_to_bytes

from PySide6.QtCore import QByteArray, QMimeData, QUrl
from PySide6.QtGui import QGuiApplication

from ..core.platform_info import IS_WINDOWS
from ..vfs.archive import PREFIX as ARCHIVE
from ..vfs.trash import is_trash_path, real_path

INTERNAL_MIME = "application/x-pyexplorer-paths"
URLS = "text/uri-list"
GNOME = "x-special/gnome-copied-files"
KDE_CUT = "application/x-kde-cutselection"
WIN_EFFECT = 'application/x-qt-windows-mime;value="Preferred DropEffect"'
_UNTOUCHED = QByteArray(b"\n/!$&'()*+,;=:@")              # what QUrl leaves as it is in a path, and the line breaks between them


# -- a list of files, as our own programs and others want it --------------------------------------
def own_format(paths: List[str]) -> bytes:
    """(No name has a "\\0" in it. One that isn't valid UTF-8 comes back as it was.)"""
    return "\0".join(paths).encode("utf-8", "surrogateescape")


def _from_own(data) -> List[str]:
    return [p for p in bytes(data).decode("utf-8", "surrogateescape").split("\0") if p]


def _url(path: str) -> QUrl:
    """(Something in the trash: other programs get the file it really is.)"""
    if is_trash_path(path):
        path = real_path(path)
    if "://" in path:
        return QUrl(path)
    try:
        path.encode()
    except UnicodeEncodeError:                       # (a name that isn't valid UTF-8, on Linux: its very bytes)
        return QUrl.fromEncoded(b"file://" + quote_from_bytes(os.fsencode(path)).encode())
    return QUrl.fromLocalFile(path)


def _set_urls(mime: QMimeData, paths: List[str]) -> None:
    """In one go, if they are local files (Linux, macOS) whose names are nothing special: 50,000 are copied as well."""
    text = "\n" + "\n".join(paths)
    if text.count("\n") == text.count("\n/") == len(paths) and "\n//" not in text and "://" not in text:
        try:
            text.encode()
            mime.setData(URLS, QUrl.toPercentEncoding(text, _UNTOUCHED).replace(b"\n/", b"\nfile:///"))
            return
        except UnicodeEncodeError:
            pass
    mime.setUrls([_url(p) for p in paths])


# -- dragging -------------------------------------------------------------------------------------
def _has_archived(paths: List[str]) -> bool:
    return any([p.startswith(ARCHIVE) for p in paths])


def paths_to_mime(paths: List[str]) -> QMimeData:
    """Drag data: our own list of paths + standard file URLs other apps understand.

    No plain text, as with Explorer, Finder and Dolphin: an app that is offered text
    takes it, so an email client pasted the file's PATH into the message instead of
    attaching the file. (Windows: the URLs become CF_HDROP, the format mail apps attach.)"""
    if _has_archived(paths):
        from .archive_mime import ArchiveMime        # inside a zip: real files, made when an app asks
        return ArchiveMime(paths)
    mime = QMimeData()
    mime.setData(INTERNAL_MIME, own_format(paths))
    _set_urls(mime, paths)
    return mime


def paths_from_mime(mime: QMimeData) -> List[str]:
    if mime.hasFormat(INTERNAL_MIME):
        return _from_own(mime.data(INTERNAL_MIME))
    return [path for path in map(_path_of, mime.urls()) if path and ("://" not in path or path.startswith(("sftp:", "ftp:", "ftps:")))]


def _path_of(url: QUrl) -> str:
    if not url.isLocalFile():
        return url.toString()
    path = url.toLocalFile()
    if "\ufffd" in path and not IS_WINDOWS:          # (bytes that aren't UTF-8: Qt has no letter for them)
        return os.fsdecode(unquote_to_bytes(url.path(QUrl.ComponentFormattingOption.FullyEncoded)))
    return path


# -- the clipboard ----------------------------------------------------------------------------------
def put_files(paths: List[str], cut: bool) -> None:
    if _has_archived(paths):
        # Inside an archive: other apps get real files, extracted only if they paste them.
        from .archive_mime import ArchiveMime
        mime = ArchiveMime(paths, text=not IS_WINDOWS, gnome=not IS_WINDOWS)
        cut = False
    else:
        mime = paths_to_mime(paths)
        if not IS_WINDOWS:
            # Linux/macOS file managers put the paths as text too (paste into a terminal).
            # Windows Explorer doesn't, and mail apps there paste text in place of attaching.
            mime.setText("\n".join(paths))
        mime.setData(GNOME, (b"cut\n" if cut else b"copy\n") + bytes(mime.data(URLS)).replace(b"\r\n", b"\n").rstrip())
    mime.setData(KDE_CUT, b"1" if cut else b"0")
    mime.setData(WIN_EFFECT, struct.pack("<I", 2 if cut else 5))
    QGuiApplication.clipboard().setMimeData(mime)


def put_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def get_files() -> Tuple[List[str], bool]:
    """(paths, cut) from the system clipboard; ([], False) if it holds no files."""
    mime = QGuiApplication.clipboard().mimeData()
    if mime is None:
        return [], False
    paths: List[str] = []
    cut = False
    if mime.hasFormat(INTERNAL_MIME):              # put there by PyExplorer: the exact paths (archive:// too)
        paths = _from_own(mime.data(INTERNAL_MIME))
    if not paths and mime.hasFormat(GNOME):
        lines = bytes(mime.data(GNOME)).decode("utf-8", "replace").splitlines()
        if lines:
            cut = lines[0].strip() == "cut"
            paths = [_path_of(QUrl.fromEncoded(line.strip().encode())) for line in lines[1:]]
    if not paths and mime.hasUrls():
        paths = [_path_of(url) for url in mime.urls()]
    if not paths:
        return [], False
    if mime.hasFormat(KDE_CUT):
        cut = bytes(mime.data(KDE_CUT)).strip() == b"1"
    elif mime.hasFormat(WIN_EFFECT):
        data = bytes(mime.data(WIN_EFFECT))
        if len(data) >= 4:
            cut = struct.unpack("<I", data[:4])[0] & 2 == 2
    return [p for p in paths if p], cut
