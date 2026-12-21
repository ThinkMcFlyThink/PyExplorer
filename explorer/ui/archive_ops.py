"""
ArchiveOps - what the menus and double-clicks do with archives.

    browse(path, tab)              open a zip / 7z / tar... like a folder (vfs/archive.py)
    extract_here(paths)            smart: one top-level item -> next to the archive; several -> "<name>/"
    extract_to_folder(paths)       always into "<name>/" next to the archive
    extract_dialog(path, ...)      the Extract dialog: destination, options and a preview of the result
    run_extract(plan, ...)         carry out a plan in the background (status bar / Activity show it)
    quick_compress(paths)          "Compress to <name>.zip" with the default format, no questions
    compress_dialog(paths)         the Compress panel (ui/compress/), prefilled
    add, remove, rename, make, move_inside      changing an archive that is open like a folder

The work runs as jobs (core/tasks.JobManager), so it has a progress bar and
Cancel in the status bar and the Activity tab, and new items go into the
History tab (Undo removes them; nothing that existed before is touched).
"""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Callable, List, Optional

from ..core.events import Topics
from ..core.fileinfo import FileEntry
from ..core.formatting import human_size, plural
from ..core.paths import name_of, numbered, outermost, safe_name
from ..core.tasks import Cancelled
from ..services import archive_edit, archives
from ..services.platform_ops import temp_download_dir
from ..services.safe_replace import unique_name
from ..vfs.archive import READ_ONLY, archive_uri, is_archive_path, split_uri
from ..vfs.trash import is_trash_path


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
            text = f"Extracted {plural(result.files, 'file')} from {name} to {os.path.basename(plan.dest) or plan.dest}"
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
            base = name_of(paths[0])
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

    # -- changing what is in one (services/archive_edit.py) ----------------------------------------
    # Dropped, pasted, deleted, renamed in an open archive: each is ONE change of the archive, which is written
    # anew beside the old one, checked, and then takes its place.
    def can_change(self, path: str, explain: bool = False) -> bool:
        """``path``: something in an archive. ``explain``: say why not, in the status bar."""
        reason = self.ctx.vfs.archive.why_closed(path)
        if reason and explain:
            self._status(reason, "error")
        return not reason

    def _change(self, archive: str, what: str, prepare: Callable[[object], "tuple"], done: Callable[[object, object], None]) -> None:
        """``prepare(job)`` (worker thread) -> (Edit, something for ``done``), or None: nothing to do."""
        from . import dialogs
        ctx, name = self.ctx, os.path.basename(archive)
        job = ctx.jobs.start(what)
        job.kind = "archive"
        level = int(ctx.settings.get("archives.level", 5))

        def progress(n: int, total: int, at: str) -> None:
            ctx.jobs.update(job, n / total, at or None)

        def work():
            password = ""
            try:
                prepared = prepare(job)
                if prepared is None:
                    return None
                edit, extra = prepared
                while True:
                    try:
                        return archive_edit.change(archive, edit, level, password, job.token, progress), extra
                    except archive_edit.NeedsPassword as exc:
                        password = ctx.dispatcher.call_and_wait(dialogs.ask_string, ctx.main, name, f"{exc}.\n\nPassword:", "", False, True)
                        if not password:
                            raise Cancelled() from None
            finally:
                ctx.jobs.finish(job)

        def finished(result) -> None:
            self.refresh_tabs(archive)
            if result is not None:
                done(*result)

        def failed(exc) -> None:
            if isinstance(exc, Cancelled):
                self._status(f"{name} was left as it was")
            else:
                self._status(f"{name} was not changed: {getattr(exc, 'strerror', None) or exc}", "error")
                dialogs.show_errors(ctx.main, f"{name} was not changed", [str(getattr(exc, "strerror", None) or exc)])
        ctx.runner.submit(work, pool="ops", on_done=finished, on_error=failed)

    def refresh_tabs(self, archive: str) -> None:
        """Every open tab in this archive, and the folder it is in."""
        top = archive_uri(archive)
        inside = {tab.path for tab in self.ctx.commands.all_tabs() if tab.path.startswith(top)}
        self.ctx.bus.publish(Topics.FS_CHANGED, paths=[os.path.dirname(archive), *sorted(inside)])

    def _select(self, folder: str, names: List[str]) -> None:
        paths = [self.ctx.vfs.archive.join(folder, n) for n in names]
        for tab in self.ctx.commands.all_tabs():
            if tab.path == folder and hasattr(tab, "select_when_listed"):
                tab.select_when_listed(paths)

    def add(self, paths: List[str], dest: str, move: bool = False) -> None:
        """Put files and folders - from anywhere - into the folder ``dest`` of an archive. ``move``: the originals go
        to the trash once they are in it and were read back."""
        from . import dialogs
        if not self.can_change(dest, explain=True):
            return
        archive, folder = split_uri(dest)
        ctx, name = self.ctx, os.path.basename(archive)
        if all(p.startswith(archive_uri(archive)) for p in paths):
            self.move_inside(paths, dest, copy=not move)
            return
        temporary: List[str] = []

        def ask(put: archive_edit.Put, member) -> tuple:
            src = FileEntry(put.name.rsplit("/", 1)[-1], put.path, "", False, put.size,
                            os.stat(put.path).st_mtime if put.path else 0)
            dst = FileEntry(member.basename, archive_uri(archive, member.name), "", member.is_dir, member.size, member.mtime)
            return ctx.dispatcher.call_and_wait(dialogs.ask_conflict, ctx.main, src, dst)

        def prepare(job):
            local, called, originals = [], {}, {}
            for path in paths:
                fs = ctx.vfs.resolve(path)
                real = fs.real_path(path)
                if not real:                                      # on a server, or in another archive: fetched first
                    temporary.append(tempfile.mkdtemp(prefix="into-archive-", dir=temp_download_dir()))
                    ctx.jobs.update(job, None, f"Fetching {fs.basename(path)}")
                    real = ctx.transfers.copy_to(path, os.path.join(temporary[-1], safe_name(fs.basename(path))), job)
                if os.path.realpath(real) == os.path.realpath(archive):
                    raise OSError("An archive can't go into itself")
                local.append(real)
                called[real] = fs.basename(path)
                originals[real] = path
            puts, left_out = archive_edit.gather(local, folder, job.token, called)
            own = os.path.realpath(archive)
            puts = [p for p in puts if p.is_dir or os.path.realpath(p.path) != own]
            index = archives.read_index(archive)
            taken, errors, always = set(index.members) | {p.name for p in puts}, [], ""
            blocked = {p.name for p in archive_edit.clashes(index, puts) if p.is_dir or index.members[p.name].is_dir}
            changed, skipped = [], set()
            for p in puts:
                if any(p.name == b or p.name.startswith(b + "/") for b in blocked):
                    if p.name in blocked:
                        errors.append(f"{p.name}: there is {'a file' if p.is_dir else 'a folder'} of that name in the archive")
                    skipped.add(p.path)
                    continue
                member = index.members.get(p.name)
                if member is not None and not p.is_dir:
                    answer, for_all = (always, True) if always else ask(p, member)
                    always = answer if for_all else ""
                    if answer == "cancel":
                        raise Cancelled()
                    if answer == "skip":
                        skipped.add(p.path)
                        continue
                    if answer == "rename":
                        base, _, last = p.name.rpartition("/")
                        new = next(n for n in (f"{base}/{x}" if base else x for x in numbered(last)) if n not in taken)
                        taken.add(new)
                        p = p._replace(name=new)
                changed.append(p)
            if not changed:
                return None
            return archive_edit.Edit(adds=changed), (errors + [f"{p}: a link, left out" for p in left_out], skipped, originals, changed)

        def done(result, extra) -> None:
            errors, skipped, originals, changed = extra
            errors = errors + result.errors
            text = f"Put {plural(result.added, 'file')} into {name}"
            if move:
                self._originals_to_trash(originals, changed, set(result.done), skipped, bool(errors))
            prefix = folder + "/" if folder else ""
            self._select(dest, list(dict.fromkeys(p.name[len(prefix):].split("/")[0] for p in changed)))
            if errors:
                text += f" · {len(errors):,} left out"
                dialogs.show_errors(ctx.main, f"Not everything went into {name}", errors[:200])
            self._status(text, "error" if errors else "info")
            for folder_ in temporary:
                shutil.rmtree(folder_, ignore_errors=True)
        self._change(archive, f"Adding {plural(len(paths), 'item')} to {name}", prepare, done)

    def _originals_to_trash(self, originals: dict, changed, arrived: set, skipped: set, errors: bool) -> None:
        """Of what was moved into an archive: each item all of whose files are in it, and were read back."""
        whole = []
        for real, path in originals.items():
            files = [p.path for p in changed if not p.is_dir and (p.path == real or p.path.startswith(real.rstrip(os.sep) + os.sep))]
            left = any(s == real or s.startswith(real.rstrip(os.sep) + os.sep) for s in skipped)
            if not left and all(f in arrived for f in files) and not (errors and os.path.isdir(real)):
                whole.append(path)
        if whole:
            no_trash = any(not self.ctx.vfs.resolve(p).is_local for p in whole)
            self.ctx.fileops.delete([p for p in whole if not is_trash_path(p)], permanent=no_trash)

    def remove(self, paths: List[str], ask: bool = True) -> None:
        """Delete things from an archive. There is no trash for them: it asks, always."""
        from . import dialogs
        if not paths or not self.can_change(paths[0], explain=True):
            return
        archive = split_uri(paths[0])[0]
        name, names = os.path.basename(archive), {split_uri(p)[1] for p in paths}
        names.discard("")
        what = f"“{next(iter(names)).rsplit('/', 1)[-1]}”" if len(names) == 1 else plural(len(names), "item")
        if names and (not ask or dialogs.confirm(self.ctx.main, "Delete from the archive",
                                                 f"Delete {what} from {name}?\nThis cannot be undone.", "Delete", danger=True)):
            self._change(archive, f"Deleting {plural(len(names), 'item')} from {name}",
                         lambda job: (archive_edit.Edit(removes=names), None),
                         lambda result, _x: self._status(f"Deleted {what} from {name}"))

    def rename(self, path: str, new_name: str) -> None:
        archive, old = split_uri(path)
        new_name = new_name.strip()
        if not old or not new_name or not self.can_change(path, explain=True):
            return
        if "/" in new_name or "\\" in new_name or archives.clean_name(new_name) != new_name:
            self._status("It can't be called that", "error")
            return
        base = old.rpartition("/")[0]
        new = f"{base}/{new_name}" if base else new_name

        def prepare(_job):
            if new in archives.read_index(archive).members:
                raise OSError(f"There is something called “{new_name}” already")
            return archive_edit.Edit(renames={old: new}), None
        self._change(archive, f"Renaming in {os.path.basename(archive)}", prepare,
                     lambda result, _x: self._select(archive_uri(archive, base), [new_name]))

    def make(self, folder: str, name: str, is_dir: bool) -> None:
        """A new folder, or an empty file, in an archive."""
        archive, inner = split_uri(folder)
        name = archives.clean_name(name.strip()) or ""
        if not name or not self.can_change(folder, explain=True):
            return
        made: List[str] = []

        def prepare(_job):
            there = archives.read_index(archive).members
            prefix = inner + "/" if inner else ""
            free = name if prefix + name not in there else next(n for n in numbered(name, is_dir) if prefix + n not in there)
            made.append(free)
            return archive_edit.Edit(adds=[archive_edit.Put("", prefix + free, is_dir)]), None
        self._change(archive, f"Making {name} in {os.path.basename(archive)}", prepare, lambda result, _x: self._select(folder, made))

    def move_inside(self, paths: List[str], dest: str, copy: bool = False) -> None:
        """To another folder of the same archive; ``copy``: a second one (also in the folder it is in: "a (2).txt")."""
        archive, folder = split_uri(dest)
        if not self.can_change(dest, explain=True):
            return
        names = [split_uri(p)[1] for p in paths]
        new_names: List[str] = []

        def prepare(_job):
            there, moves = set(archives.read_index(archive).members), {}
            for old in names:
                last = old.rsplit("/", 1)[-1]
                new = f"{folder}/{last}" if folder else last
                if not copy and new == old:
                    continue
                if folder == old or folder.startswith(old + "/"):
                    raise OSError("A folder can't go inside itself")
                if new in there:
                    if not copy:
                        raise OSError(f"There is something called “{last}” in that folder already")
                    last = next(n for n in numbered(last) if (f"{folder}/{n}" if folder else n) not in there)
                    new = f"{folder}/{last}" if folder else last
                there.add(new)
                moves[old] = new
                new_names.append(last)
            if not moves:
                return None
            return (archive_edit.Edit(copies=moves) if copy else archive_edit.Edit(renames=moves)), None
        self._change(archive, f"{'Copying' if copy else 'Moving'} in {os.path.basename(archive)}", prepare,
                     lambda result, _x: self._select(dest, new_names))

    def choose_and_add(self, dest: str) -> None:
        """The "Add files…" button."""
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(self.ctx.main, f"Add to {os.path.basename(split_uri(dest)[0])}",
                                                os.path.dirname(split_uri(dest)[0]))
        if files:
            self.add(files, dest)

    # -- describing ------------------------------------------------------------------------
    @staticmethod
    def describe(index: archives.Index) -> str:
        folders = sum(1 for m in index.members.values() if m.is_dir)
        text = f"{plural(index.files, 'file')}, {plural(folders, 'folder')}, {human_size(index.total_size)}"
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
        msg = (READ_ONLY if is_archive_path(path) else
               "This is in the trash: restore it first." if is_trash_path(path) else "This place is read-only.")
        ctx.bus.publish(Topics.STATUS_MESSAGE, text=msg, level="error")
        return False
    return True
