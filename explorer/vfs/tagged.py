"""
TaggedFileSystem - everything that has a tag, wherever it is: tag:///Work

It only lists: the entries are the real files and folders, in their real places (like the drives in Computer), so
opening, copying, renaming and deleting them is the same as anywhere. tag:/// lists the tags.

An item that isn't there any more is left out (its drive may be unplugged; the tag stays). One on a server is shown
only while there is a connection to it: looking at a tag never asks for a password.
"""
from __future__ import annotations

from typing import Callable, Iterator, List, Optional, Tuple
from urllib.parse import quote, unquote

from ..core.fileinfo import FileEntry
from .base import FileSystem

PREFIX = "tag://"
ROOT = "tag:///"


def is_tag_path(path: str) -> bool:
    return path.startswith(PREFIX)


def uri_of(name: str) -> str:
    return ROOT + quote(name, safe=" ")


def name_in(path: str) -> str:
    return unquote(path[len(PREFIX):].strip("/"))


class TaggedFileSystem(FileSystem):
    scheme = "tag"
    can_watch = True
    read_only = True

    def __init__(self, resolve: Callable[[str], FileSystem], connected: Callable[[str], bool]) -> None:
        self._resolve, self._connected = resolve, connected
        self.tags = None                          # core.tags.Tags, once there is one

    def list_dir(self, path: str) -> Iterator[FileEntry]:
        if self.tags is None:
            return
        name = name_in(path)
        if not name:
            for tag in self.tags.all():
                yield FileEntry(tag.name, uri_of(tag.name), ROOT, True,
                                extra={"kind": "tag", "type_label": f"{self.tags.count(tag.name):,} tagged", "colour": tag.colour})
            return
        for item in list(self.tags.paths(name)):
            if not self._connected(item):
                continue
            try:
                yield self._resolve(item).stat(item)
            except OSError:
                continue

    def stat(self, path: str) -> FileEntry:
        name = name_in(path)
        return FileEntry(name or "Tags", path, ROOT, True, extra={"kind": "tag", "type_label": "Tag"})

    def changed_at(self, path: str) -> object:
        return self.tags.changes if self.tags is not None else 0

    def join(self, folder: str, name: str) -> str:
        return folder.rstrip("/") + "/" + name

    def parent(self, path: str) -> Optional[str]:
        return ROOT if name_in(path) else None

    def basename(self, path: str) -> str:
        return name_in(path) or "Tags"

    def normalize(self, path: str) -> str:
        return uri_of(name_in(path)) if name_in(path) else ROOT

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        name = name_in(path)
        return [("Tags", ROOT)] + ([(name, uri_of(name))] if name else [])
