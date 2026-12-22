"""
Files inside an archive, handed to OTHER apps as real files.

Dragging (or copying) something out of a zip into another app - the desktop,
an email, another file manager - needs a real file. ``ArchiveMime`` offers the
usual file formats but only extracts when an app actually asks for them (at
the drop or the paste), into a temporary folder that is kept, like Windows
Explorer does, because some apps only read the file later. PyExplorer itself
reads the archive:// paths it put in directly, so its own drops and pastes
never extract anything twice.
"""
from __future__ import annotations

import os
import tempfile
from typing import List, Optional

from PySide6.QtCore import QByteArray, QMetaType, QMimeData, QUrl

from ..services import archives
from ..services.extracting import RENAME, extract, plan_extract
from ..services.platform_ops import temp_download_dir
from ..vfs.archive import is_archive_path, split_uri
from .system_clipboard import GNOME, INTERNAL_MIME, own_format


def export(paths: List[str]) -> List[str]:
    """Extract each archive:// path (file or folder) to a new temporary folder; their local paths."""
    folder = tempfile.mkdtemp(prefix="from-archive-", dir=temp_download_dir())
    out = []
    for path in paths:
        if not is_archive_path(path):
            out.append(path)
            continue
        archive, inner = split_uri(path)
        index = archives.read_index(archive)
        base = inner.rsplit("/", 1)[0] if "/" in inner else ""
        what = plan_extract(index, folder, roots=[inner], base=base, policy=RENAME)
        extract(what)
        top = next((i.rel for i in what.items if "/" not in i.rel), inner.rsplit("/", 1)[-1])
        out.append(os.path.join(folder, top))
    return out


class ArchiveMime(QMimeData):
    """``paths`` (some inside archives) for drags and the clipboard. PyExplorer itself reads its own format.
    ``text``: also offer the paths as text (the Linux clipboard convention); never for drags (mail apps
    would paste the text)."""

    def __init__(self, paths: List[str], text: bool = False, gnome: bool = False) -> None:
        super().__init__()
        self._paths = list(paths)
        self._local: Optional[List[str]] = None
        self.setData(INTERNAL_MIME, own_format(paths))
        self._lazy = ["text/uri-list"] + ([GNOME] if gnome else []) + (["text/plain"] if text else [])

    def local_paths(self) -> List[str]:
        if self._local is None:
            try:
                self._local = export(self._paths)
            except Exception:  # noqa: BLE001 - an app asking for the files must never crash us
                self._local = []
        return self._local

    def formats(self):
        own = list(super().formats())
        return own + [f for f in self._lazy if f not in own]

    def hasFormat(self, mimetype: str) -> bool:      # noqa: N802
        return mimetype in self.formats()

    def retrieveData(self, mimetype: str, preferred):  # noqa: N802
        if mimetype not in self._lazy:
            return super().retrieveData(mimetype, preferred)
        urls = [QUrl.fromLocalFile(p) for p in self.local_paths()]
        if mimetype == "text/uri-list":
            if preferred.id() == QMetaType.Type.QVariantList.value:
                return urls                                  # QMimeData.urls() / Windows' CF_HDROP
            return QByteArray(b"\r\n".join(bytes(u.toEncoded()) for u in urls))
        if mimetype == GNOME:
            return QByteArray(b"copy" + b"".join(b"\n" + bytes(u.toEncoded()) for u in urls))
        return "\n".join(self.local_paths())
