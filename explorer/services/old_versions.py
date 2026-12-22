"""
Where a file goes when a sync replaces or deletes it. No Qt.

    "trash"    the trash. Where there is none that would keep it - on a server or a network drive, on
               Windows also on a stick - a hidden folder ".sync-trash" at the top of the folder that is
               synchronised, with a folder in it for each time
    "folder"   a folder of your choice, with the date in each name: "report (2026-12-19 184002).pdf"
    "none"     nowhere: it is gone for good

    old = OldVersions(vfs, "trash", copy=engine.copy_to)
    old.put(fs, path, root, replaced=True)      ``path`` is about to be replaced by its new version
    old.put(fs, path, root)                     ``path`` goes away
    old.in_one_piece(fs, root)                  may ``path`` be a folder with everything in it?

``put`` says where it is now, so that it can be taken back from there (History, services/plan_undo.py):
"trash:" and the trash's own name for it, a path, or "" for nowhere.

A file about to be replaced is linked into its new place where the drive can do that, so that it keeps
its name until the new version takes it in one step. Otherwise it is moved. If anything goes wrong,
put() raises OSError and the file is still there: then it isn't replaced, or deleted, either.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, Optional, Set

from ..core.paths import hide, name_of, separators
from .disk_kind import NETWORK, disk_of
from . import trash
from .safe_replace import free_path

TRASH, FOLDER, NOWHERE = "trash", "folder", "none"
BIN = ".sync-trash"
IN_TRASH = "trash:"                      # (what put() returns begins with it)


class OldVersions:
    def __init__(self, vfs, how: str = TRASH, folder: str = "", copy: Optional[Callable[[str, str], str]] = None,
                 when: Optional[float] = None) -> None:
        """``copy(path, to)``: for a "folder" on another drive."""
        self._vfs, self.how, self.folder, self._copy = vfs, how, folder, copy
        self.stamp = time.strftime("%Y-%m-%d %H%M%S", time.localtime(when))
        self._trashes: Dict[str, bool] = {}                      # root -> does the trash keep what is in it?
        self._made: Set[str] = set()

    def uses_trash(self, fs, root: str) -> bool:
        known = self._trashes.get(root)
        if known is None:
            known = self._trashes[root] = self.how == TRASH and fs.is_local and fs.can_trash and trash.has_trash(root) and \
                disk_of(root).kind != NETWORK
        return known

    def in_one_piece(self, fs, root: str) -> bool:
        return self.how == TRASH

    def words(self, fs, root: str) -> str:
        """Where what goes from ``root`` can be found afterwards."""
        if self.how == NOWHERE:
            return ""
        if self.how == FOLDER:
            return self.folder
        return "the trash" if self.uses_trash(fs, root) else fs.join(fs.join(root, BIN), self.stamp)

    def put(self, fs, path: str, root: str, replaced: bool = False) -> str:
        """Returns where it is now (see the top of this file)."""
        if self.how == NOWHERE:
            if not replaced:                                      # (else the new version simply takes its place)
                fs.remove_file(path)
            return ""
        if self.uses_trash(fs, root):
            return IN_TRASH + (trash.put(path) or "")
        parts = [p for p in _below(path, root).replace("\\", "/").split("/") if p]
        if self.how == TRASH:
            return self._move(fs, path, fs, self._folder_for(fs, root, [BIN, self.stamp, *parts[:-1]]), parts[-1], replaced)
        stem, ext = os.path.splitext(parts[-1])
        to_fs = self._vfs.resolve(self.folder)
        return self._move(fs, path, to_fs, self._folder_for(to_fs, self.folder, [name_of(root), *parts[:-1]]),
                          f"{stem} ({self.stamp}){ext}", replaced)

    def _folder_for(self, fs, top: str, parts) -> str:
        """The folder ``parts`` below ``top``, made if need be."""
        path = top
        for part in parts:
            path = fs.join(path, part)
            if path in self._made:
                continue
            try:
                fs.mkdir(path)
                if part == BIN and fs.is_local:
                    hide(path)
            except OSError:
                if not fs.is_dir(path):                           # (else it was there already)
                    raise
            self._made.add(path)
        return path

    def _move(self, fs, path: str, to_fs, folder: str, name: str, replaced: bool) -> str:
        target = free_path(to_fs, to_fs.join(folder, name))
        if fs is to_fs and fs.same_volume(path, folder):
            if replaced and fs.is_local:
                try:
                    os.link(path, target)                         # (it keeps its name until the new version has it)
                    return target
                except (OSError, NotImplementedError):
                    pass                                          # this drive has no such links
            fs.rename(path, target)
            return target
        if self._copy is None:
            raise OSError(f"“{fs.basename(path)}” can't be kept on another drive")
        target = self._copy(path, target)
        if not replaced:
            fs.remove_file(path)
        return target


def _below(path: str, root: str) -> str:
    return path[len(root.rstrip(separators(root))):]
