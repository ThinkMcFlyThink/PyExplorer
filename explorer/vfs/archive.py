"""
ArchiveFileSystem - a zip, 7z, tar... shown as a folder.

    archive:///home/me/photos.zip!/            the archive's top level
    archive:///home/me/photos.zip!/2024/a.jpg  a file inside
    archive://C:\\Users\\me\\x.7z!/docs          (Windows)

Before "!/": the archive file on this computer. After it: the path inside,
"/"-separated. Listing, reading and copying out work as in any other place
(services/archives.py does the reading), so the views, the Search tab and the
transfer window need nothing special. Going up from the top level leads to the
folder that holds the archive.

Changing something file by file is refused, because each change writes the whole
archive anew. What you drop, paste, rename or delete in one is done in one go, by
services/archive_edit.py (see ui/archive_ops.py). ``why_closed`` says which
archives can be changed.
"""
from __future__ import annotations

import os
from typing import BinaryIO, Iterator, List, Optional, Tuple

from ..core.fileinfo import FileEntry
from ..services import archives
from .base import FileSystem

PREFIX = "archive://"
READ_ONLY = "This can't be done inside an archive: extract it first."


def _archive_like(path: str) -> bool:
    name = os.path.basename(path).lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    return archives.is_tar_name(name) or ext in archives.ZIP_EXTS or ext in archives.SEVEN_EXTS \
        or ext in archives.STREAM_EXTS


def archive_uri(archive_path: str, inner: str = "") -> str:
    return PREFIX + archive_path + archives.SEP + inner.strip("/")


def split_uri(uri: str) -> Tuple[str, str]:
    """archive:// path -> (archive file, path inside). Pure string work (no disk access).
    A "!/" may also appear in folder names: the split is at the first one that follows
    something named like an archive."""
    rest = uri[len(PREFIX):] if uri.startswith(PREFIX) else uri
    positions = []
    start = 0
    while True:
        at = rest.find(archives.SEP, start)
        if at < 0:
            break
        positions.append(at)
        start = at + 1
    if not positions:
        return rest.rstrip("!"), ""
    at = next((p for p in positions if _archive_like(rest[:p])), positions[-1])
    inner = rest[at + len(archives.SEP):].strip("/")
    return rest[:at], "/".join(p for p in inner.split("/") if p and p != ".")


def is_archive_path(path: str) -> bool:
    return path.startswith(PREFIX)


class ArchiveFileSystem(FileSystem):
    scheme = "archive"
    is_local = False
    can_watch = True
    can_trash = False
    read_only = True
    open_via_temp = True          # apps get a temporary copy of a file inside (services/remote_open.py)
    sep = "/"

    def __init__(self, local: Optional[FileSystem] = None) -> None:
        if local is None:
            from .local import LocalFileSystem
            local = LocalFileSystem()
        self._local = local

    # -- reading ------------------------------------------------------------------
    def _entry(self, archive: str, member: archives.Member) -> FileEntry:
        parent = member.name.rsplit("/", 1)[0] if "/" in member.name else ""
        name = member.basename
        return FileEntry(name, archive_uri(archive, member.name), archive_uri(archive, parent), member.is_dir,
                         member.size, member.mtime, hidden=name.startswith("."))

    def list_dir(self, path: str) -> Iterator[FileEntry]:
        archive, inner = split_uri(path)
        index = archives.read_index(archive)
        if inner:
            member = index.members.get(inner)
            if member is None:
                raise FileNotFoundError(f"{inner} is not in {os.path.basename(archive)}")
            if not member.is_dir:
                raise NotADirectoryError(inner)
        for member in index.list(inner):
            yield self._entry(archive, member)

    def stat(self, path: str) -> FileEntry:
        archive, inner = split_uri(path)
        if not inner:
            st = os.stat(archive)
            return FileEntry(os.path.basename(archive), archive_uri(archive), os.path.dirname(archive), True,
                             0, st.st_mtime)
        member = archives.read_index(archive).members.get(inner)
        if member is None:
            raise FileNotFoundError(f"{inner} is not in {os.path.basename(archive)}")
        return self._entry(archive, member)

    def changed_at(self, path: str) -> object:
        st = os.stat(split_uri(path)[0])
        return st.st_mtime_ns, st.st_size

    def open_read(self, path: str) -> BinaryIO:
        archive, inner = split_uri(path)
        return archives.open_member(archive, inner)

    # -- paths (pure string work) ------------------------------------------------------
    def join(self, folder: str, name: str) -> str:
        archive, inner = split_uri(folder)
        return archive_uri(archive, f"{inner}/{name}" if inner else name)

    def parent(self, path: str) -> Optional[str]:
        archive, inner = split_uri(path)
        if not inner:
            return os.path.dirname(archive) or None
        return archive_uri(archive, inner.rsplit("/", 1)[0] if "/" in inner else "")

    def basename(self, path: str) -> str:
        archive, inner = split_uri(path)
        return inner.rsplit("/", 1)[-1] if inner else os.path.basename(archive)

    def normalize(self, path: str) -> str:
        archive, inner = split_uri(path)
        return archive_uri(archive, inner)

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        archive, inner = split_uri(path)
        crumbs = self._local.breadcrumbs(os.path.dirname(archive)) if os.path.dirname(archive) else []
        crumbs.append((os.path.basename(archive), archive_uri(archive)))
        acc = ""
        for part in [p for p in inner.split("/") if p]:
            acc = f"{acc}/{part}" if acc else part
            crumbs.append((part, archive_uri(archive, acc)))
        return crumbs

    def display(self, path: str) -> str:
        """What the address bar shows to edit: a normal-looking path (typed back, it works too)."""
        archive, inner = split_uri(path)
        return os.path.join(archive, *inner.split("/")) if inner else archive

    def why_closed(self, path: str) -> str:
        from ..services.archive_edit import why_not
        return why_not(split_uri(path)[0])

    def archive_file(self, path: str) -> str:
        return split_uri(path)[0]

    # -- changing things: refused ---------------------------------------------------------
    def _refuse(self, *_args, **_kw):
        raise PermissionError(READ_ONLY)

    mkdir = rename = remove_file = remove_dir = open_write = _refuse

    def remove_tree(self, path: str, token=None) -> None:
        self._refuse()


def from_typed_path(text: str) -> Optional[str]:
    """'/home/me/x.zip/docs' or '/home/me/x.zip' (typed) -> 'archive:///home/me/x.zip!/docs'.
    None if no part of the path is an archive file. Only touches the disk when a part of
    the path is named like an archive (navigate() calls this for every folder opened)."""
    parts = text.replace("\\", "/").split("/")
    if not any(_archive_like(p) for p in parts if p):
        return None
    if os.path.isdir(text):
        return None
    path = text
    while path and os.path.dirname(path) != path:
        if os.path.isfile(path) and archives.kind_of(os.path.basename(path)):
            inner = os.path.relpath(text, path).replace(os.sep, "/")
            return archive_uri(path, "" if inner == "." else inner)
        path = os.path.dirname(path)
    return None
