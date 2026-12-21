"""
TrashFileSystem - the trash as a folder: trash:///

    trash:///                                        everything in it, from every drive
    trash:///%2Fhome%2Fme%2F...%2Ffiles%2Fx/x.txt    one thing: where it is in the trash, and what it was called
    trash:///.../Photos/2024/a.jpg                   inside a folder that is in the trash

The first part is the thing's real place (services/trash.TrashItem.id), so a path says all that is needed, and
nothing has to be looked up. Looking, opening and copying out work as in any folder. Changing things is done by
commands of its own: Restore, Delete permanently, Empty the trash (commands.py).
"""
from __future__ import annotations

import os
from typing import BinaryIO, Iterator, List, Optional, Tuple
from urllib.parse import quote, unquote

from ..core.fileinfo import FileEntry
from ..services import trash
from .base import FileSystem
from .local import LocalFileSystem, link_target

PREFIX = "trash://"
ROOT = "trash:///"


def is_trash_path(path: str) -> bool:
    return path.startswith(PREFIX)


def _split(path: str) -> Tuple[str, str, str]:
    """(the thing's place in the trash, its name, the path inside it) - all "" for the trash itself."""
    rest = path[len(PREFIX):].strip("/")
    if not rest:
        return "", "", ""
    first, _, rest = rest.partition("/")
    name, _, inner = rest.partition("/")
    return unquote(first), name, inner.strip("/")


def uri_of(item: trash.TrashItem) -> str:
    return f"{ROOT}{quote(item.id, safe='')}/{item.name}"


def id_of(path: str) -> str:
    return _split(path)[0]


def real_path(path: str) -> str:
    """The same thing as a file of this computer."""
    place, _name, inner = _split(path)
    return os.path.join(place, *inner.split("/")) if inner else place


class TrashFileSystem(FileSystem):
    scheme = "trash"
    read_only = True
    can_watch = True
    sep = "/"

    def __init__(self, local: Optional[LocalFileSystem] = None) -> None:
        self._local = local or LocalFileSystem()

    def _entry(self, item: trash.TrashItem) -> FileEntry:
        return FileEntry(item.name, uri_of(item), ROOT, item.is_dir, item.size, item.mtime, item.is_link,
                         extra={"origin": os.path.dirname(item.origin), "deleted": item.deleted, "trash": item,
                                **({"link_target": link_target(item.id)} if item.is_link else {})})

    def list_dir(self, path: str) -> Iterator[FileEntry]:
        place, _name, _inner = _split(path)
        if not place:
            for item in trash.items():
                yield self._entry(item)
            return
        for e in self._local.list_dir(real_path(path)):
            yield FileEntry(e.name, self.join(path, e.name), path, e.is_dir, e.size, e.mtime, e.is_link, e.hidden, e.extra)

    def stat(self, path: str) -> FileEntry:
        if not _split(path)[0]:
            return FileEntry("Trash", ROOT, ROOT, True, extra={"kind": "trash", "type_label": "Trash"})
        e = self._local.stat(real_path(path))
        return FileEntry(self.basename(path), path, self.parent(path) or ROOT, e.is_dir, e.size, e.mtime, e.is_link)

    def open_read(self, path: str) -> BinaryIO:
        return open(real_path(path), "rb")

    def real_path(self, path: str) -> Optional[str]:
        return real_path(path) or None

    def changed_at(self, path: str) -> object:
        return trash.changed() if not _split(path)[0] else os.stat(real_path(path)).st_mtime

    # -- paths (pure string work) ------------------------------------------------------
    def join(self, folder: str, name: str) -> str:
        return folder.rstrip("/") + "/" + name if _split(folder)[0] else ROOT + name

    def parent(self, path: str) -> Optional[str]:
        place, _name, inner = _split(path)
        if not place:
            return None
        return path.rstrip("/").rpartition("/")[0] if inner else ROOT

    def basename(self, path: str) -> str:
        _place, name, inner = _split(path)
        return inner.rpartition("/")[2] or name or "Trash"

    def normalize(self, path: str) -> str:
        return path.rstrip("/") if _split(path)[0] else ROOT

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        crumbs = [("Trash", ROOT)]
        place, name, inner = _split(path)
        if place:
            at = f"{ROOT}{quote(place, safe='')}/{name}"
            crumbs.append((name, at))
            for part in (p for p in inner.split("/") if p):
                at += "/" + part
                crumbs.append((part, at))
        return crumbs

    def disk_usage(self, path: str):
        return self._local.disk_usage(os.path.expanduser("~"))

    # -- changing things: not like this --------------------------------------------------
    def _refuse(self, *_args, **_kw):
        raise PermissionError("This is in the trash: restore it first")

    mkdir = rename = remove_file = remove_dir = open_write = remove_tree = _refuse
