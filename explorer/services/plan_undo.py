"""
Undoing what a plan did (services/plan.py): a sync, merged copies, an archive that was extracted. No Qt.

    results = WayBack(vfs, engine.copy_to, job, when).go(items, report)      items: History's (plan.what_was_done)
    results[n]         None: undone | why it wasn't

    new         goes to the trash - or for good, where there is none     rename    gets its old name back
    overwrite   the old version comes back, the new one takes its place  delete    is put back where it was

The last thing done is undone first: a folder is there again before what was in it, and empty before it goes.

Nothing is lost on the way. A file that was changed since is left as it is, and so is a folder with something
else in it by now; where there is no trash, a copy only goes if what it was copied from is still there; nothing is
put over anything; and where two versions change places, one of them is there at every moment. A folder that holds
only what was put there goes to the trash in one piece.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Dict, List, Optional

from ..core.changes import DELETE, NEW, OVERWRITE, RENAME
from ..core.formatting import reason
from ..core.tasks import Cancelled, Job
from . import trash
from .old_versions import BIN
from .safe_replace import SAME_TIME, beside, take_name

Report = Callable[[float, str], None]


class WayBack:
    def __init__(self, vfs, copy_to: Callable, job: Job, when: float = 0.0) -> None:
        """``copy_to``: TransferEngine.copy_to. ``when``: it was done."""
        self._vfs, self._copy_to, self._job, self._when = vfs, copy_to, job, when
        self._bin: Optional[Dict[str, trash.TrashItem]] = None

    def go(self, items: List[dict], report: Report = lambda part, name: None) -> Dict[int, Optional[str]]:
        results: Dict[int, Optional[str]] = {}
        try:
            for n, inside in self._whole_folders(items).items():
                self._job.token.check()
                results.update(dict.fromkeys(inside, self._try(lambda: trash.put(items[n]["dst"]))))
            for n in reversed(range(len(items))):
                if n in results:
                    continue
                self._job.token.check()
                it = items[n]
                report(len(results) / len(items), os.path.basename(it.get("dst") or it.get("src") or ""))
                results[n] = self._try(lambda: self._one(it))
        except Cancelled:
            for n in range(len(items)):
                results.setdefault(n, "Cancelled")
        return results

    @staticmethod
    def _try(fn: Callable[[], object]) -> Optional[str]:
        try:
            fn()
            return None
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001  (trash helpers and servers raise various types)
            return reason(exc)

    # -- new folders that go in one piece -----------------------------------------------------------
    def _whole_folders(self, items: List[dict]) -> Dict[int, List[int]]:
        """{a new folder: all of these items that are in it, itself included}, for those with nothing else in them."""
        new = {it["dst"]: n for n, it in enumerate(items) if it["act"] == NEW and it.get("dst")}
        out: Dict[int, List[int]] = {}
        done: set = set()
        for path, n in new.items():                             # (each folder before what it holds)
            if n in done or not items[n].get("dir"):
                continue
            fs = self._vfs.resolve(path)
            if not (fs.is_local and fs.can_trash and trash.has_trash(path)):
                continue
            inside = self._all_in(fs, path, new, items)
            if inside is not None and len(inside) > 1:
                out[n] = inside
                done.update(inside)
        return out

    def _all_in(self, fs, folder: str, new: Dict[str, int], items: List[dict]) -> Optional[List[int]]:
        """Everything in ``folder``, or None if any of it isn't among ``new``, or was changed since."""
        found, stack = [new[folder]], [folder]
        while stack:
            self._job.token.check()
            try:
                there = list(fs.list_dir(stack.pop()))
            except OSError:
                return None
            for e in there:
                n = new.get(e.path)
                if n is None or bool(items[n].get("dir")) != (e.is_dir and not e.is_link) or \
                        not e.is_dir and not _like_then(items[n], e.size, e.mtime):
                    return None
                found.append(n)
                if e.is_dir:
                    stack.append(e.path)
        return found

    # -- one item -----------------------------------------------------------------------------------
    def _one(self, it: dict) -> None:
        act = it["act"]
        if act == NEW:
            self._take_away(it)
        elif act == OVERWRITE:
            self._old_version_back(it)
        elif act == RENAME:
            self._name_back(it)
        elif act == DELETE:
            self._put_back(it)

    def _take_away(self, it: dict) -> None:
        path = it["dst"]
        fs = self._vfs.resolve(path)
        if not fs.exists(path):
            return                                               # (gone already: nothing to undo)
        if it.get("dir"):
            if next(iter(fs.list_dir(path)), None) is not None:
                raise OSError(f"“{fs.basename(path)}” isn't empty")
            fs.remove_dir(path)
            return
        self._unchanged(fs, it)
        if fs.can_trash and trash.has_trash(path):
            trash.put(path)
            return
        src = it.get("src")
        if src and not self._vfs.resolve(src).exists(src):
            raise OSError(f"“{fs.basename(path)}” is the only one left: what it was copied from is gone, and there is no "
                          "trash here. It was left as it is")
        fs.remove_file(path)

    def _unchanged(self, fs, it: dict) -> None:
        now = fs.stat(it["dst"])
        if not _like_then(it, now.size, now.mtime):
            raise OSError(f"“{fs.basename(it['dst'])}” was changed since. It was left as it is")

    def _name_back(self, it: dict) -> None:
        here, there = it["dst"], it["src"]
        fs = self._vfs.resolve(here)
        if not fs.exists(here):
            raise OSError(f"“{fs.basename(here)}” is no longer there")
        self._folder_for(fs, there)
        take_name(fs, here, there, bool(it.get("dir")), exact=True)

    def _folder_for(self, fs, path: str) -> None:
        """The folder ``path`` goes back into - made again, if it is gone (a server's trash is a folder: it may be)."""
        missing = []
        folder = fs.parent(path)
        while folder and not fs.exists(folder):
            missing.append(folder)
            folder = fs.parent(folder)
        for folder in reversed(missing):
            fs.mkdir(folder)

    def _put_back(self, it: dict) -> None:
        path = it["src"]
        fs = self._vfs.resolve(path)
        if "bin" not in it and not it.get("kept"):               # (a folder that was empty)
            if not fs.exists(path):
                self._folder_for(fs, path)
                fs.mkdir(path)
            return
        self._bring(it, path, fs)

    def _bring(self, it: dict, path: str, fs) -> None:
        """The version that was kept is called ``path`` again, where nothing is now."""
        if "bin" in it:
            trash.restore(self._in_trash(it, path), path, lambda here, there: self._copy_to(here, there, self._job, move=True))
            return
        kept, is_dir = it["kept"], bool(it.get("dir"))
        kept_fs = self._vfs.resolve(kept)
        if not kept_fs.exists(kept):
            raise OSError(f"The old version isn't there any more: {kept}")
        self._folder_for(fs, path)
        if kept_fs is fs and fs.same_volume(kept, fs.parent(path) or path):
            take_name(fs, kept, path, is_dir, exact=True)
        else:
            self._copy_to(kept, path, self._job, move=True)
        self._tidy(kept_fs, kept)

    def _in_trash(self, it: dict, origin: str) -> trash.TrashItem:
        if self._bin is None:
            self._bin = {item.id: item for item in trash.items()}
        item = self._bin.get(it["bin"]) if it["bin"] else trash.find(origin, self._when, list(self._bin.values()))
        if item is None:
            raise OSError(f"“{os.path.basename(origin)}” is no longer in the trash")
        return item

    @staticmethod
    def _tidy(fs, kept: str) -> None:
        """The folders of a hidden trash of ours (old_versions.BIN) that are empty now go."""
        folder = fs.parent(kept)
        while folder and BIN in folder.replace("\\", "/").split("/"):
            try:
                if next(iter(fs.list_dir(folder)), None) is not None:
                    return
                fs.remove_dir(folder)
            except OSError:
                return
            folder = fs.parent(folder)

    def _old_version_back(self, it: dict) -> None:
        path = it["dst"]
        fs = self._vfs.resolve(path)
        if not fs.exists(path):
            self._bring(it, path, fs)
            return
        self._unchanged(fs, it)
        if "bin" in it:
            old = self._in_trash(it, path)                       # (is it there at all?)
            began = time.time()
            place = trash.put(path)
            try:
                self._bring(it, path, fs)
            except BaseException:
                new = next((i for i in trash.items() if i.id == place), None) if place else trash.find(path, began)
                if new is not None and new.id != old.id and not fs.exists(path):
                    trash.restore(new, path)
                raise
            return
        # The two change places: the new version is kept where the old one was.
        kept_fs = self._vfs.resolve(it["kept"])
        aside = beside(fs, path, "old")
        fs.rename(path, aside)
        try:
            self._bring({**it, "dir": False}, path, fs)
        except BaseException:
            if not fs.exists(path):
                fs.rename(aside, path)
            raise
        folder = kept_fs.parent(it["kept"])
        self._folder_for(kept_fs, it["kept"])
        if kept_fs is fs and fs.same_volume(aside, folder or aside):
            take_name(fs, aside, it["kept"])
        else:
            self._copy_to(aside, it["kept"], self._job, move=True)


def _like_then(it: dict, size: int, mtime: float) -> bool:
    """Is a file still what it was when it had arrived?"""
    return it.get("size") == size and abs((it.get("mtime") or 0.0) - mtime) <= SAME_TIME
