"""
Tagging - giving and taking tags, in PyExplorer's list (core/tags.py) and in the files (file_tags.py). No Qt.

    tagging.put(paths, "Work")  take(paths, "Work")     what you ask for
    tagging.rename("Work", "Job")  delete("Job")        every file that has it is told
    tagging.follow(kind, items)                         files were renamed, moved, copied or deleted: their tags too
    tagging.look(folder, entries, token)                a folder was listed: what do its files say?
    tagging.find_in(folder)                             a whole tree is read for tags given by other programs

The list changes at once; the files are written behind it, in a worker thread. Called from the UI thread.
"""
from __future__ import annotations

from typing import Callable, Dict, Iterable, List, Optional

from ..core import pace
from ..core.changes import NEW, OVERWRITE, RENAME
from ..core.file_history import PLANS
from ..core.tags import Tags
from ..core.tasks import Cancelled
from . import file_tags
from .walker import walk_folders

LOOK_AT_MOST = 50_000                 # files of one folder that are asked for their tags when it is opened


class Tagging:
    def __init__(self, tags: Tags, vfs, runner, jobs, in_files: Callable[[], bool],
                 is_far: Callable[[str], bool] = lambda path: False) -> None:
        """``in_files``: may tags be written into files? ``is_far``: on a network, where each question takes a while."""
        self.tags, self._vfs, self._runner, self._jobs = tags, vfs, runner, jobs
        self._in_files, self._is_far = in_files, is_far

    # -- what you ask for ------------------------------------------------------------------
    def put(self, paths: Iterable[str], name: str) -> None:
        self._write(self.tags.put(paths, name))

    def take(self, paths: Iterable[str], name: Optional[str] = None) -> None:
        self._write(self.tags.take(paths, name))

    def rename(self, old: str, new: str) -> None:
        self._write(self.tags.rename_tag(old, new))

    def delete(self, name: str) -> None:
        self._write(self.tags.delete_tag(name))

    def _write(self, paths: Iterable[str]) -> None:
        """The files get what the list says."""
        if not self._in_files() or not file_tags.possible():
            return
        wanted: Dict[str, tuple] = {p: self.tags.of(p) for p in paths if self._vfs.resolve(p).is_local}
        if wanted:
            colours = {t.name: t.colour for t in self.tags.all()}
            self._runner.submit(file_tags.write_many, wanted, lambda n: colours.get(n, ""), pool="ops",
                                on_done=self.tags.written, on_error=lambda exc: None)

    # -- keeping up ------------------------------------------------------------------------
    def follow(self, kind: str, items: List[dict]) -> None:
        """``kind``, ``items``: as the History records them."""
        if not self.tags.has_any():
            return
        if kind == "delete":
            gone = [it["src"] for it in items if it.get("src")]
            self.tags.forget([p for g in gone for p in self.tags.below(g)])
        elif kind in ("rename", "move", "copy"):
            pairs = [(it["src"], it["dst"]) for it in items if it.get("src") and it.get("dst")]
            arrived = self.tags.moved_many(pairs, keep=kind == "copy")
            if kind != "rename":                               # (copied to another drive: the file is a new one)
                self._write(arrived)
        elif kind in PLANS:
            for act, like in ((RENAME, "rename"), (NEW, "copy"), (OVERWRITE, "copy")):
                self.follow(like, [it for it in items if it.get("act") == act])

    def look(self, folder: str, entries, token=None) -> None:
        if not file_tags.possible() or not self._in_files() or not self._vfs.resolve(folder).is_local or self._is_far(folder):
            return
        self._runner.submit(lambda: self._asked(entries[:LOOK_AT_MOST], token, pace.breathe), pool="misc", token=token,
                            on_done=self.tags.notice, on_error=lambda exc: None)

    def _asked(self, entries, token=None, rest: Callable[[], None] = lambda: None) -> list:
        """(Worker thread) What these files say about their tags: of those that have some, there or in the list."""
        return [item for item in file_tags.read_many([e.path for e in entries if not e.is_link], token, rest)
                if item[1] or self.tags.of(item[0])]

    def find_in(self, folder: str, on_done: Callable[[int], None] = lambda count: None) -> None:
        """Everything below ``folder`` is asked. ``on_done(how many have tags)``."""
        job = self._jobs.start("Looking for tags")
        fs = self._vfs.resolve(folder)

        def work() -> list:
            found: list = []
            asked = [0]

            def read(path: str, _own) -> list:
                try:
                    entries = [e for e in fs.list_dir(path) if not e.is_link]
                except OSError:
                    return []
                found.extend(self._asked(entries, job.token))
                asked[0] += len(entries)
                self._jobs.update(job, None, f"{path} · {asked[0]:,} items")
                return [e.path for e in entries if e.is_dir]
            try:
                walk_folders([folder], read, 4, job.token)
            except Cancelled:
                pass
            finally:
                self._jobs.finish(job)
            return found

        def done(found: list) -> None:
            self.tags.notice(found)
            on_done(sum(1 for _path, names in found if names))
        self._runner.submit(work, pool="ops", on_done=done, on_error=lambda exc: on_done(0))
