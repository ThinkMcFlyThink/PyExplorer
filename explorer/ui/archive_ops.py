"""
ArchiveOps - what the menus and double-clicks do with archives.

    browse(path, tab)              open a zip / 7z / tar... like a folder (vfs/archive.py)
    extract_here(paths)            smart: one top-level item -> next to the archive; several -> "<name>/"
    extract_to_folder(paths)       always into "<name>/" next to the archive
    extract_dialog(path, ...)      the Extract dialog: destination, options and a preview of the result
    run_extract(plan, ...)         carry out a plan in the background (status bar / Activity show it)
    quick_compress(paths)          "Compress to <name>.zip" with the default format, no questions
    compress_dialog(paths)         the Compress panel (ui/compress/), prefilled

The work runs as jobs (core/tasks.JobManager), so it has a progress bar and
Cancel in the status bar and the Activity tab, and new items go into the
History tab (Undo removes them; nothing that existed before is touched).
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from ..core.events import Topics
from ..core.fileinfo import FileEntry
from ..core.formatting import human_size
from ..core.paths import outermost
from ..services import archives
from ..services.fileops import unique_name
from ..vfs.archive import archive_uri, is_archive_path, split_uri


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


class ArchiveOps:
    def __init__(self, ctx) -> None:
        self.ctx = ctx

    # -- what is an archive ------------------------------------------------------
    def is_archive(self, entry: FileEntry) -> bool:
        """A file PyExplorer can open as a folder (on this computer; not inside another archive)."""
        return (not entry.is_dir and self.ctx.vfs.resolve(entry.path).is_local
                and bool(archives.kind_of(entry.name)))

    def opens_as_folder(self, entry: FileEntry) -> bool:
        """Should a double-click browse it? (Settings -> Archives -> Double-click.)"""
        return (self.ctx.settings.get("archives.double_click", "browse") == "browse"
                and self.is_archive(entry) and archives.opens_as_folder(entry.name))

    # -- browsing --------------------------------------------------------------------
    def browse(self, path: str, tab=None, new_tab: bool = False) -> None:
        tab = tab or self.ctx.commands.active_tab()
        uri = archive_uri(path)
        if tab is None or new_tab or getattr(tab, "is_utility", False):
            panel = tab.panel if tab is not None else self.ctx.main.panel_area.active_panel
            panel.open_tab(uri, activate=not new_tab)
        else:
            tab.navigate(uri)

    # -- extracting ------------------------------------------------------------------
    def _status(self, text: str, level: str = "info") -> None:
        self.ctx.bus.publish(Topics.STATUS_MESSAGE, text=text, level=level)

    def extract_here(self, paths: List[str]) -> None:
        self._extract_each(paths, smart=True)

    def extract_to_folder(self, paths: List[str]) -> None:
        self._extract_each(paths, smart=False)

    def _extract_each(self, paths: List[str], smart: bool) -> None:
        """Read each archive's list in the background, choose where it goes, then extract."""
        for path in paths:
            def work(path=path):
                index = archives.read_index(path)
                folder = os.path.dirname(path)
                tops = index.list("")
                if smart and len(tops) == 1:
                    dest = folder                                     # it has its own folder already
                else:
                    name = archives.stem(os.path.basename(path))
                    dest = os.path.join(folder, unique_name(self.ctx.vfs.local, folder, name, True))
                return archives.plan_extract(index, dest, policy=archives.ASK)

            self.ctx.runner.submit(work, pool="misc", on_done=lambda plan: self.run_extract(plan),
                                   on_error=lambda exc, p=path: self._status(
                                       f"Can't extract {os.path.basename(p)}: {exc}", "error"))

    def extract_dialog(self, path: str, roots: Optional[List[str]] = None, base: str = "",
                       dest: Optional[str] = None) -> None:
        """The Extract dialog for the archive ``path`` (all of it, or ``roots`` inside ``base``)."""
        from .extract_dialog import ExtractDialog
        dialog = ExtractDialog(self.ctx, path, roots, base, dest or self._default_dest(path))
        dialog.accepted_plan.connect(lambda plan, password: self.run_extract(plan, password))
        dialog.show()
        dialog.raise_()

    def _default_dest(self, path: str) -> str:
        tab = self.ctx.commands.active_tab()
        here = tab.current_folder if tab is not None else None
        if here and self.ctx.vfs.resolve(here).is_local:
            return here
        return os.path.dirname(path)

    def extract_selection(self, entries: List[FileEntry]) -> None:
        """Right-click "Extract…" on items INSIDE an archive."""
        if not entries:
            return
        archive, _ = split_uri(entries[0].path)
        base = split_uri(entries[0].parent)[1]
        roots = outermost(split_uri(e.path)[1] for e in entries)
        self.extract_dialog(archive, roots, base, os.path.dirname(archive))

    def run_extract(self, plan: archives.Plan, password: str = "",
                    on_done: Optional[Callable[[archives.Result], None]] = None) -> None:
        ctx = self.ctx
        name = os.path.basename(plan.index.path)
        dest_existed = os.path.isdir(plan.dest)
        job = ctx.jobs.start(f"Extracting {name}")
        job.kind = "extract"

        def ask(item: archives.PlanItem):
            existing_path = os.path.join(plan.dest, *item.rel.split("/"))
            m = item.member
            src = FileEntry(m.basename, archive_uri(plan.index.path, m.name), "", m.is_dir, m.size, m.mtime)
            try:
                dst = ctx.vfs.local.stat(existing_path)
            except OSError:
                return "overwrite", False
            from . import dialogs
            return ctx.dispatcher.call_and_wait(dialogs.ask_conflict, ctx.main, src, dst)

        def work() -> archives.Result:
            try:
                return archives.extract(plan, password, job.token,
                                        lambda done, total, n: ctx.jobs.update(job, done / total, n), ask)
            finally:
                ctx.jobs.finish(job)

        def done(result: archives.Result) -> None:
            ctx.bus.publish(Topics.FS_CHANGED, paths=[plan.dest, os.path.dirname(plan.dest)])
            new_tops = self._new_top_level(plan, result) if dest_existed else [plan.dest]
            if new_tops:
                ctx.history.record("create", [{"src": None, "dst": p, "dir": os.path.isdir(p)} for p in new_tops],
                                   source=f"Extracted {name}")
            text = f"Extracted {_plural(result.files, 'file')} from {name} to {os.path.basename(plan.dest) or plan.dest}"
            if result.skipped:
                text += f" · {result.skipped:,} skipped"
            if result.errors:
                text += f" · {len(result.errors):,} failed"
                from . import dialogs
                dialogs.show_errors(ctx.main, f"Some files from {name} were not extracted", result.errors[:200])
            self._status(text, "error" if result.errors else "info")
            if on_done is not None:
                on_done(result)

        def failed(exc) -> None:
            from ..core.tasks import Cancelled
            if isinstance(exc, Cancelled):
                self._status(f"Extracting {name} cancelled")
            else:
                self._status(f"Can't extract {name}: {exc}", "error")
            ctx.bus.publish(Topics.FS_CHANGED, paths=[plan.dest])

        ctx.runner.submit(work, pool="ops", on_done=done, on_error=failed)

    @staticmethod
    def _new_top_level(plan: archives.Plan, result: archives.Result) -> List[str]:
        """Top-level items the extraction CREATED (not folders it merged into or files it replaced):
        what Undo may remove."""
        new = {i.rel for i in plan.items if "/" not in i.rel and i.status in (archives.NEW, archives.RENAME)}
        out = [os.path.join(plan.dest, t) for t in sorted(new)]
        return [p for p in out if os.path.lexists(p)]

    # -- compressing --------------------------------------------------------------------
    def default_archive_name(self, paths: List[str]) -> str:
        if len(paths) == 1:
            base = os.path.basename(paths[0].rstrip("/\\"))
            return base if os.path.isdir(paths[0]) else (os.path.splitext(base)[0] or base)
        parent = os.path.basename(os.path.dirname(paths[0].rstrip("/\\")))
        return parent or "Archive"

    def quick_compress(self, paths: List[str]) -> None:
        """'Compress to “name.zip”': the default format and level, next to the items."""
        paths = outermost(paths)
        if not paths:
            return
        ctx = self.ctx
        options = archives.CreateOptions(fmt=ctx.settings.get("archives.format", "zip"),
                                         level=int(ctx.settings.get("archives.level", 5)))
        if archives.needs_7zip(options) and not archives.seven_zip():
            options.fmt = "zip"
        folder = os.path.dirname(paths[0].rstrip("/\\"))
        ext = archives.FORMATS[options.fmt][1]
        name = unique_name(ctx.vfs.local, folder, self.default_archive_name(paths) + ext)
        ctx.compress_ui.start(paths, os.path.join(folder, name), options, show=False)

    def compress_dialog(self, paths: List[str]) -> None:
        self.ctx.compress_ui.show(paths)

    # -- describing ------------------------------------------------------------------------
    @staticmethod
    def describe(index: archives.Index) -> str:
        folders = sum(1 for m in index.members.values() if m.is_dir)
        text = f"{_plural(index.files, 'file')}, {_plural(folders, 'folder')}, {human_size(index.total_size)}"
        return text + (f" · {index.format}" if index.format else "")


def writable_or_explain(ctx, path: Optional[str]) -> bool:
    """False (and a status message) when ``path`` is inside an archive or another read-only place."""
    if not path:
        return False
    try:
        fs = ctx.vfs.resolve(path)
    except OSError:
        return True
    if getattr(fs, "read_only", False):
        msg = ("This is inside an archive, which is read-only: extract it first."
               if is_archive_path(path) else "This place is read-only.")
        ctx.bus.publish(Topics.STATUS_MESSAGE, text=msg, level="error")
        return False
    return True
