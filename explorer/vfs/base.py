"""
The FileSystem interface that every location type implements.

Paths are plain strings:
    local  : "/home/me/file.txt" or "C:\\Users\\me\\file.txt"
    remote : "sftp://me@host:22/var/www/index.html"
    special: "computer://"   (list of drives + saved connections)

All methods may be slow (network!) so they are only ever called from worker
threads, never from the UI thread.
"""
from __future__ import annotations

import posixpath
from typing import BinaryIO, Iterator, List, Optional, Tuple

from ..core.fileinfo import FileEntry


def plain_name(name: str, backslash: bool = False) -> bool:
    """Is ``name``, from a server's listing, ONE plain name? A server can send anything:
    "../../.bashrc", "a/b", "" or "." - joined to a folder (copying it to this computer,
    say), such a name would lead out of that folder. Listings leave those out.
    ``backslash``: also refuse "\\" (SMB, where it separates folders)."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\0" not in name \
        and not (backslash and "\\" in name)


class FileSystem:
    scheme = ""            # "" for local, "sftp", "ftp"...
    is_local = False       # True when paths are real OS paths (open with apps, terminal cd...)
    can_watch = False      # cheap to poll for changes?
    can_trash = False      # supports "move to recycle bin"?
    read_only = False      # True: nothing can be created, renamed or deleted here (inside an archive)
    can_seek = True        # what open_read gives can jump around in the file (FTP's can't)
    open_via_temp = False  # True: programs get a temporary copy of a file here (services/remote_open.py)
    conn: dict = {}        # a server: how it is reached ("host", "user"...)

    # -- listing -----------------------------------------------------------
    def list_dir(self, path: str) -> Iterator[FileEntry]:
        """Yield the entries of a folder (including hidden ones; the model
        decides whether to show them). Raise OSError on failure."""
        raise NotImplementedError

    def stat(self, path: str) -> FileEntry:
        raise NotImplementedError

    def exists(self, path: str) -> bool:
        try:
            self.stat(path)
            return True
        except OSError:
            return False

    def is_dir(self, path: str) -> bool:
        try:
            return self.stat(path).is_dir
        except OSError:
            return False

    def changed_at(self, path: str) -> object:
        """For a folder that ``can_watch``: something that is different once what is in it has changed. OSError if
        it can't be told."""
        raise OSError("Not known")

    # -- path helpers (pure string work, safe on any thread) ----------------
    def real_path(self, path: str) -> Optional[str]:
        """The same thing as a file of this computer, if it is one (the trash shows such files by another name)."""
        return path if self.is_local else None

    def join(self, folder: str, name: str) -> str:
        raise NotImplementedError

    def parent(self, path: str) -> Optional[str]:
        raise NotImplementedError

    def basename(self, path: str) -> str:
        raise NotImplementedError

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        """[(label, path)] from the root down to ``path`` - used by the address bar."""
        raise NotImplementedError

    def normalize(self, path: str) -> str:
        return path

    def is_inside(self, path: str, folder: str) -> bool:
        """True if ``path`` is ``folder`` or somewhere below it."""
        sep = "/" if "://" in folder else self.sep
        folder = folder.rstrip("/\\") + sep
        return path == folder[:-1] or path.startswith(folder)

    sep = "/"

    # -- changing things -----------------------------------------------------
    def mkdir(self, path: str) -> None:
        raise NotImplementedError

    def rename(self, src: str, dst: str) -> None:
        raise NotImplementedError

    def replace(self, src: str, dst: str) -> None:
        """Rename ``src`` to ``dst``, taking the place of a file there IN ONE STEP. OSError if this
        file system can't (services/safe_replace.py then moves the old file aside first)."""
        raise OSError("Replacing in one step isn't supported here")

    def copy_access(self, src: str, dst: str) -> None:
        """Give ``dst`` the owner and permissions of ``src`` (both here), as far as possible."""

    def why_closed(self, path: str) -> str:
        """Why nothing can be put into this folder; "" if it can. (An archive takes files, but all at once: the
        commands that do it are in ui/archive_ops.py.)"""
        return "Nothing in here can be changed" if self.read_only else ""

    has_access = False     # True: read_access / set_mode / set_owner work here (services/permissions.py)

    def read_access(self, path: str) -> Tuple[int, int, int]:
        """(mode, user number, group number) - of what it leads to, for a link."""
        raise OSError("Permissions aren't known here")

    def set_mode(self, path: str, mode: int) -> None:
        raise OSError("Permissions can't be changed here")

    def set_owner(self, path: str, uid: int, gid: int) -> None:
        """-1: that one stays."""
        raise OSError("The owner can't be changed here")

    def remove_file(self, path: str) -> None:
        raise NotImplementedError

    def remove_dir(self, path: str) -> None:
        """Remove an EMPTY directory."""
        raise NotImplementedError

    def remove_tree(self, path: str, token=None) -> None:
        """Delete a file or a whole folder tree. Generic version works for any
        FileSystem; LocalFileSystem overrides it with a faster one."""
        entry = self.stat(path)
        if not entry.is_dir or entry.is_link:
            self.remove_file(path)
            return
        for child in list(self.list_dir(path)):
            if token is not None:
                token.check()
            self.remove_tree(child.path, token)
        self.remove_dir(path)

    def open_read(self, path: str) -> BinaryIO:
        raise NotImplementedError

    def open_write(self, path: str) -> BinaryIO:
        raise NotImplementedError

    def open_new(self, path: str, private: bool = False) -> BinaryIO:
        """open_write for a file that isn't there yet: FileExistsError if it is, where the file
        system can tell. ``private``: closed to other users until it is given its permissions."""
        return self.open_write(path)

    def set_mtime(self, path: str, mtime: float) -> None:
        """Best effort; used to preserve dates when copying."""

    def disk_usage(self, path: str) -> Optional[Tuple[int, int, int]]:
        """(total, used, free) in bytes, or None if unknown."""
        return None

    def same_volume(self, a: str, b: str) -> bool:
        """Can ``rename`` move a -> b directly (instead of copy + delete)?"""
        return False

    def display(self, path: str) -> str:
        """Text shown in the address bar edit box."""
        return path

    def close(self) -> None:
        pass


class RemoteFileSystem(FileSystem):
    """Shared path logic for URI-based remote file systems.
    Internally they work with POSIX paths; outside they use full URIs."""

    def __init__(self, prefix: str, conn: dict) -> None:
        self.prefix = prefix          # e.g. "sftp://bob@host:22"
        self.conn = conn

    def to_remote(self, uri: str) -> str:
        if uri.startswith(self.prefix):
            rest = uri[len(self.prefix):]
        elif "://" in uri:
            # Same server written differently (e.g. without the port): take just the path part.
            from urllib.parse import unquote, urlsplit
            rest = unquote(urlsplit(uri).path)
        else:
            rest = uri
        remote = posixpath.normpath(rest or "/")
        if not remote.startswith("/"):
            remote = "/" + remote
        return "/" + remote.lstrip("/")      # posix normpath keeps a leading "//"

    def to_uri(self, remote: str) -> str:
        return self.prefix + (remote if remote.startswith("/") else "/" + remote)

    def join(self, folder: str, name: str) -> str:
        return self.to_uri(posixpath.join(self.to_remote(folder), name))

    def parent(self, path: str) -> Optional[str]:
        remote = self.to_remote(path)
        if remote == "/":
            return None
        return self.to_uri(posixpath.dirname(remote))

    def basename(self, path: str) -> str:
        return posixpath.basename(self.to_remote(path)) or self.conn.get("name") or self.prefix

    def normalize(self, path: str) -> str:
        return self.to_uri(self.to_remote(path))

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        label = self.conn.get("name") or self.prefix.split("://", 1)[1]
        crumbs = [(label, self.prefix + "/")]
        acc = ""
        for part in [p for p in self.to_remote(path).split("/") if p]:
            acc += "/" + part
            crumbs.append((part, self.to_uri(acc)))
        return crumbs

    def same_volume(self, a: str, b: str) -> bool:
        return a.startswith(self.prefix) and b.startswith(self.prefix)
