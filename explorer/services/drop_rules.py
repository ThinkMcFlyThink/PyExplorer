"""
What dropping files somewhere does - ONE answer, asked while the mouse moves (the cursor, the
highlight and the hint show it) and again when the button is let go. No Qt.

    rules = DropRules(vfs, paths, is_pod)
    plan = rules.plan("/mnt/usb/Photos", "auto")     -> Plan("copy", "")
    plan = rules.plan(paths[0], "auto")              -> Plan(None, "")          nothing would happen

The rules, first match wins:
    * onto an item that is being dragged itself, or into a folder inside one: nothing. (A drag that
      slips a few pixels with three folders selected must not put two of them into the third.)
    * a place nothing can be put in (Computer, an archive, a drive that isn't mounted): nothing
    * into a Pod: links
    * Ctrl ("copy"): copied - in the folder they are already in, a second copy of each
    * where they all are already: nothing
    * a whole drive or share is never moved: copied, and nothing with Shift
    * Shift ("move"): moved
    * no key ("auto"): moved within one drive, copied to another - as Explorer, Finder and Nemo do. Or always one of
      them: ``usual``, from Settings -> Files -> Opening and dragging

It is asked many times a second, so it must be quick and never wait for a server: answers are
remembered per folder, network places are told apart by name only, and a huge selection is
looked at by the folders its items are in.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..core.platform_info import IS_LINUX, IS_WINDOWS, gvfs_root, read_mount_specs
from .devices import DEVICE_PREFIX, NETWORK_TYPES

NOWHERE = ("computer://", DEVICE_PREFIX)
TRASH, TAG, ARCHIVE = "trash://", "tag://", "archive://"


class Plan(NamedTuple):
    op: Optional[str]            # copy | move | link | trash | tag | None (nothing happens)
    why: str = ""                # None: the reason, when it isn't obvious


class DropRules:
    def __init__(self, vfs, paths: Sequence[str], is_pod: Callable[[str], bool] = lambda path: False,
                 mounts: Optional[List[Tuple[str, str, str]]] = None, usual: str = "auto") -> None:
        self._vfs = vfs
        self._usual = usual
        self.paths = list(paths)
        self._is_pod = is_pod
        self._mounts = mounts
        self._answers: Dict[tuple, Plan] = {}
        self._volumes: Dict[str, object] = {}
        self._dragged = {self._same(p) for p in self.paths}
        self._folders: Dict[str, str] = {}                  # folder (as compared) -> as written
        for path in self.paths:
            folder = self._folder_of(path)
            if folder is not None:
                self._folders.setdefault(self._same(folder), folder)

    # -- helpers --------------------------------------------------------------------------
    @staticmethod
    def _same(path: str) -> str:
        """A path in the form two spellings of it share."""
        if "://" in path:
            return path.rstrip("/")
        return os.path.normcase(path.rstrip("/\\" if IS_WINDOWS else "/") or path)

    def _folder_of(self, path: str) -> Optional[str]:
        if "://" not in path:
            return os.path.dirname(path.rstrip("/\\" if IS_WINDOWS else "/")) or None      # (quick: no file system asked)
        try:
            return self._vfs.resolve(path).parent(path)
        except OSError:
            return None

    def all_in(self, folder: Optional[str]) -> bool:
        """Is ``folder`` where every item is already?"""
        return folder is not None and bool(self._folders) and set(self._folders) == {self._same(folder)}

    def _onto_itself(self, dest: str) -> bool:
        """``dest`` is one of the items, or inside one."""
        at: Optional[str] = dest
        for _ in range(512):
            if at is None:
                return False
            if self._same(at) in self._dragged:
                return True
            above = self._folder_of(at)
            if above is None or above == at:
                return False
            at = above
        return False

    # -- drives ---------------------------------------------------------------------------
    def _mount_of(self, path: str) -> Tuple[str, str]:
        """(mount point, type) ``path`` is on, from the system's list: nothing on it is touched."""
        if self._mounts is None:
            self._mounts = read_mount_specs()
        best = ("/", "")
        for _source, point, kind in self._mounts:
            if len(point) >= len(best[0]) and (path == point or path.startswith(point.rstrip("/") + "/")):
                best = (point, kind)
        return best

    def volume(self, path: str) -> object:
        """Something equal for two local folders on one drive."""
        known = self._volumes.get(path)
        if known is None:
            known = self._volumes[path] = self._find_volume(path)
        return known

    def _find_volume(self, path: str) -> object:
        if IS_WINDOWS:
            return os.path.splitdrive(path)[0].lower()                      # "c:" or "\\server\share"
        if IS_LINUX:
            point, kind = self._mount_of(path)
            if kind in NETWORK_TYPES or kind.startswith("fuse"):
                return "mount", point, gvfs_share(path)                     # (asking a server that is off would hang)
        try:
            return "device", os.stat(path).st_dev
        except OSError:
            return "unknown", path

    def _is_root(self, path: str) -> bool:
        """A whole drive, mount or share."""
        if "://" in path:
            return self._folder_of(path) is None
        if IS_WINDOWS:
            return os.path.splitdrive(path)[1].strip("\\/") == ""
        if path.rstrip("/") == "" or (gvfs_root() and os.path.dirname(path.rstrip("/")) == gvfs_root()):
            return True
        if os.path.dirname(path.rstrip("/")) == "/Volumes":                 # (macOS)
            return True
        return IS_LINUX and self._mount_of(path)[0] == (path.rstrip("/") or "/")

    def _one_volume(self, dest: str) -> bool:
        dest_fs = self._vfs.resolve(dest)
        if dest_fs.is_local:
            here = self.volume(dest)
            return all("://" not in f and self.volume(f) == here for f in self._folders.values())
        return all(self._vfs.resolve(f) is dest_fs and dest_fs.same_volume(f, dest) for f in self._folders.values())

    # -- the answer -----------------------------------------------------------------------
    def plan(self, dest: Optional[str], op: str = "auto") -> Plan:
        """``op``: auto | copy | move - what the keys held (or the caller) ask for."""
        if not dest or not self.paths:
            return Plan(None)
        key = (dest, op)
        answer = self._answers.get(key)
        if answer is None:
            try:
                answer = self._plan(dest, op)
            except OSError as exc:
                answer = Plan(None, str(exc))
            self._answers[key] = answer
        return answer

    def _plan(self, dest: str, op: str) -> Plan:
        if dest.startswith(NOWHERE):
            return Plan(None, "Nothing can be put here" if dest.startswith("computer://") else "This drive isn't mounted")
        if dest.startswith(TRASH):
            if self._folders and all(f.startswith(TRASH) for f in self._folders.values()):
                return Plan(None)
            if any(not self._vfs.resolve(p).is_local or self._is_root(p) for p in self.paths[:200]):
                return Plan(None, "There is no trash for this")
            return Plan("trash") if dest == TRASH + "/" else Plan(None, "Nothing in here can be changed")
        if dest.startswith(TAG):
            taken = [p for p in self.paths if "://" not in p or self._vfs.is_remote(p)]
            return Plan("tag") if taken and len(dest) > len(TAG) + 1 else Plan(None)
        closed = self._closed(dest)
        if closed:
            return Plan(None, closed)
        if self._onto_itself(dest):
            inside = self._same(dest) not in self._dragged
            return Plan(None, "A folder can't go inside itself" if inside else "")
        if self._is_pod(dest):
            return Plan("link")
        if self._folders and all(f == TRASH + "/" for f in self._folders.values()):
            return Plan("copy" if op == "copy" else "move")      # out of the trash: that restores it, to here
        if dest.startswith(ARCHIVE):
            same = all(f.split("!/")[0] == dest.split("!/")[0] for f in self._folders.values())
            if op != "copy" and self.all_in(dest):
                return Plan(None)
            return Plan(op if op != "auto" else "move" if same else "copy")       # (moved inside it; else copied into it)
        if any(self._vfs.resolve(f).read_only for f in self._folders.values()):
            if op != "move" or any(self._closed(f) for f in self._folders.values()):
                op = "copy"                                     # out of an archive: copied, unless you ask to move
        if op == "copy":
            return Plan("copy")
        if self.all_in(dest):
            return Plan(None)
        if any(self._is_root(p) for p in self.paths[:200]):
            return Plan("copy") if op == "auto" else Plan(None, "A whole drive can't be moved")
        if op == "auto" and self._usual in ("copy", "move"):
            op = self._usual
        if op != "auto":
            return Plan(op)
        return Plan("move" if self._one_volume(dest) else "copy")

    def _closed(self, folder: str) -> str:
        return self._vfs.resolve(folder).why_closed(folder)

    def to_transfer(self, dest: str, op: str) -> List[str]:
        """The items to hand on: without those already in ``dest``, unless a copy of them was asked for."""
        if op != "auto":
            return self.paths
        here = self._same(dest)
        return [p for p in self.paths if self._same(self._folder_of(p) or "") != here]


def gvfs_share(path: str) -> str:
    """The share of the desktop's network folder (GVFS) ``path`` is on, or "". All of them are one
    mount with one device number, but moving between two is moving between two servers."""
    root = gvfs_root()
    if not root or not path.startswith(root + "/"):
        return ""
    return path[len(root) + 1:].split("/", 1)[0]
