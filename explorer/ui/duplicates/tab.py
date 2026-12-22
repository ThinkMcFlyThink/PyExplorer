"""
DuplicatesTab - the Duplicates utility: copies of folders (to merge into one) and duplicate
files, in the places you choose. Tools -> Duplicates…, or right-click folders -> Find duplicates.

    ┌ Duplicates ─ Look in: D:\\, E:\\Backup · read 3 min ago ─── [Change places…] [Rescan] ┐
    │ [Folders 9] [Files 1,872]                                                            │
    │  Folders: the biggest matching folders; a click opens one in the Merge page          │
    │  Files:   duplicate files, three passes, ticks                                       │
    └──────────────────────────────────────────────────────────────────────────────────────┘

The places are read like Disk usage reads a folder (shared with Search: an indexed place opens at
once). Finding is services/duplicates.py; the pages are folders_page / files_page / merge_page.

TEST BUILD: services/duplicates.CHANGES_ENABLED is off. The plans are shown and can't be run (changes.py), the
other buttons say what they would do (common.guarded), and the services refuse in any case.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QListWidget, QPushButton,
                               QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.formatting import ago, human_size
from ...core.paths import is_inside, name_of
from ...core.tasks import Cancelled, CancelToken, Pause
from ...services import duplicates as dup
from ...services.plan import Plan
from .. import dialogs
from ..utility.reading import ReadingTab
from .changes import ChangesDialog
from .files_page import FilesPage
from .folders_page import FoldersPage
from .merge_page import MergePage


class PlacesDialog(QDialog):
    """Where to look: any number of folders and drives."""

    def __init__(self, parent, places: List[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Look for duplicates in")
        self.resize(560, 320)
        v = QVBoxLayout(self)
        self.list = QListWidget(self)
        self.list.addItems(places)
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        add = QPushButton("Add folder…", self)
        add.clicked.connect(self._add)
        remove = QPushButton("Remove", self)
        remove.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        v.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

    def _add(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add a folder or drive")
        if folder:
            self.list.addItem(folder)

    def places(self) -> List[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]


class DuplicatesTab(ReadingTab):
    KIND = "duplicates"
    TITLE = "Duplicates"
    SHAPE = "duplicates"
    START = "Find duplicates"
    CHOOSE = "Choose where to look…"
    AGAIN_TIP = "Read the places from the disk again"

    def build(self, body: QVBoxLayout) -> None:
        self.places: List[str] = []
        self.roots: List = []                      # disk_usage Nodes, one per place
        self.as_of = 0.0
        self.content: Optional[Dict[str, bytes]] = None     # path -> checksum (content mode)
        self.folder_result: Optional[dup.FolderResult] = None
        self.files_result: Optional[dup.FilesResult] = None
        self._files_token: Optional[CancelToken] = None
        self._pause: Optional[Pause] = None
        self._changing = ""                        # the transfer that is making changes for this tab
        super().build(body)
        self._unsubs.append(self.ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: self._restyle()))
        self._unsubs.append(self.ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._transfers_changed))

    def build_page(self) -> QWidget:
        self.stack = QStackedWidget(self)
        lists = QWidget(self.stack)
        lv = QVBoxLayout(lists)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(0)
        self.tabs = QTabBar(lists)
        self.tabs.setDrawBase(True)
        self.tabs.addTab("Folders")
        self.tabs.addTab("Files")
        self.tabs.currentChanged.connect(self._page_changed)
        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(8, 4, 8, 0)
        tabs_row.addWidget(self.tabs)
        tabs_row.addStretch(1)
        lv.addLayout(tabs_row)
        self.pages = QStackedWidget(lists)
        self.folders = FoldersPage(self)
        self.files = FilesPage(self)
        self.pages.addWidget(self.folders)
        self.pages.addWidget(self.files)
        lv.addWidget(self.pages, 1)
        self.merge = MergePage(self)
        self.stack.addWidget(lists)
        self.stack.addWidget(self.merge)

        self.folders.open_match.connect(self.open_match)
        self.folders.verify.connect(self.verify)
        self.folders.remove_inner.connect(self.remove_inner)
        self.folders.options_changed.connect(self._options_changed)
        self.files.start.connect(self.start_files)
        self.files.pause.connect(self._pause_files)
        self.files.stop.connect(self._stop_files)
        self.merge.back.connect(self.show_lists)
        return self.stack

    # -- session ---------------------------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "places": list(self.places),
                "page": "files" if self.tabs.currentIndex() == 1 else "folders"}

    def restore(self, state: dict) -> None:
        places = [p for p in (state.get("places") or []) if p]
        self.places = places or [self.folder_here()]
        if state.get("page") == "files":
            self.tabs.setCurrentIndex(1)
        self._show_idle()
        self.start_soon(state)

    @property
    def path(self) -> str:
        return self.places[0] if self.places else os.path.expanduser("~")

    @property
    def title(self) -> str:
        names = [name_of(p) for p in self.places]
        return f"{self.TITLE} – {', '.join(names[:3])}{'…' if len(names) > 3 else ''}" if names else self.TITLE

    def focus_view(self) -> None:
        widget = self.merge.table if self.stack.currentIndex() == 1 else \
            (self.files.tree if self.tabs.currentIndex() == 1 else self.folders.tree)
        widget.setFocus()

    def status(self, text: str) -> None:
        self.status_note = text
        self.updated()
        if self.ctx.commands is not None:
            self.ctx.commands.status(text)

    # -- places ------------------------------------------------------------------------------------------
    def _show_idle(self) -> None:
        self._subtitle()
        self.show_idle("Find folders that are copies of each other (and merge them into one), and duplicate files, in:\n"
                       + "\n".join(self.places))

    def has_result(self) -> bool:
        return bool(self.roots)

    def rescan(self) -> None:
        self.start(fresh=True)

    def cancelled(self) -> None:
        if not self.roots:
            self._show_idle()

    def _subtitle(self, extra: str = "") -> None:
        text = "Looking in: " + ", ".join(self.places)
        if self.roots and self.as_of:
            text += f" · list of files read {ago(self.as_of)}"
        if extra:
            text += f" · {extra}"
        self.header.set_subtitle(text)

    def _choose(self) -> None:
        dialog = PlacesDialog(self, self.places)
        if dialog.exec() and dialog.places():
            local = [p for p in dialog.places() if self.ctx.vfs.resolve(p).is_local]
            if len(local) != len(dialog.places()):
                self.status("Duplicates looks in folders on this computer (and mounted drives) only")
            if local:
                self.places = local
                self.roots = []
                self.start()

    # -- reading and matching ---------------------------------------------------------------------------
    def start(self, fresh: bool = False) -> None:
        """Read the places (from the index when it has them), then find the matching folders."""
        token = self.begin("Starting…")
        self.files_result = None
        self.content = None
        self.updated()
        places = list(self.places)
        report = self.reporter(token)
        content = self.ctx.settings.get("duplicates.match", "name") == "content"
        options = self.folders.options()

        def work():
            roots, as_of = [], 0.0
            for place in places:
                scan, _stale = self.read_tree(place, token, report, fresh)
                roots.append(scan.root)
                as_of = max(as_of, scan.as_of)
            digests = self._content_map(roots, token, report) if content else None
            options.content = digests
            result = dup.find_folder_matches(roots, options, token, report)
            return roots, as_of, digests, result

        self.ctx.runner.submit(work, pool="misc", on_done=lambda r: self._read(token, r),
                               on_error=lambda exc: self._failed(token, exc))

    def _content_map(self, roots, token, report) -> Dict[str, bytes]:
        """Checksums of every file that has another the same size (content mode)."""
        under = int(self.ctx.settings.get("duplicates.ignore_under_kb", 4)) * 1024
        opts = dup.FileOptions(min_size=max(1, under), kind="all", ignore=(), skip_cloud=True, links_count=True,
                               hidden=True)

        def progress(p: dup.FilesProgress) -> None:
            report(f"Comparing contents: pass {min(p.stage, 3)} of 3 · {human_size(p.full_read)} read")

        result = dup.find_duplicate_files(roots, opts, token, progress)
        return {c.path: g.digest for g in result.groups for c in g.copies}

    def _read(self, token, result) -> None:
        if not self.ended(token):
            return
        self.roots, self.as_of, self.content, self.folder_result = result
        self.show_page()
        self._show_folders()
        if self.tabs.currentIndex() == 1:
            self.start_files()

    def _failed(self, token, exc) -> None:
        if not self.ended(token):
            return
        if not self.roots:
            self._show_idle()
        self._subtitle("cancelled" if isinstance(exc, Cancelled) else f"couldn't be read: {exc}")

    def _show_folders(self) -> None:
        r = self.folder_result
        self.folders.show_result(r)
        n = len(r.matches) if r else 0
        self.tabs.setTabText(0, f"Folders {n:,}")
        self.files.set_skip_count(len(self.folders.duplicate_folders()))
        self.status_note = f"{n:,} matching folders · {human_size(r.can_free)} could be freed" if r else ""
        self._subtitle()
        self.updated()

    def _options_changed(self) -> None:
        """New options: match again (from what was read; content mode reads the files once)."""
        if not self.roots:
            return
        if (self.ctx.settings.get("duplicates.match", "name") == "content") and self.content is None:
            self.start()
            return
        token = self.begin()
        roots, options = list(self.roots), self.folders.options()
        if self.ctx.settings.get("duplicates.match", "name") == "content":
            options.content = self.content
        self.ctx.runner.submit(lambda: dup.find_folder_matches(roots, options, token), pool="misc", token=token,
                               on_done=lambda r: self._rematched(token, r),
                               on_error=lambda exc: self._failed(token, exc))

    def _rematched(self, token, result) -> None:
        if self.ended(token):
            self.folder_result = result
            self._show_folders()

    def verify(self, match: Optional[dup.FolderMatch]) -> None:
        """Read and compare what name and size say is the same (one match, or every one)."""
        if self.folder_result is None:
            return
        todo = [match] if match is not None else [m for m in self.folder_result.walk()
                                                  if m.kind != "shared" and m.checked == "name"]
        if not todo:
            return
        token = self.begin("Comparing with checksums…")
        report = self.reporter(token)
        ignore = dup.Ignore(self.folders.options().ignore, self.folders.options().ignore_under)

        def work():
            for n, m in enumerate(todo, 1):
                def progress(done, total, n=n, m=m):
                    report(f"Checking {n} of {len(todo)}: {m.name} · {done / max(1, total) * 100:.0f} %")
                dup.verify_match(m, token, progress, ignore)
            return None

        self.ctx.runner.submit(work, pool="misc", on_done=lambda _r: self._verified(token),
                               on_error=lambda exc: self._failed(token, exc))

    def _verified(self, token) -> None:
        if self.ended(token):
            self._show_folders()

    # -- files -----------------------------------------------------------------------------------------
    def _page_changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if index == 1 and self.roots and self.files_result is None and self._files_token is None:
            self.start_files()

    def start_files(self) -> None:
        if not self.roots:
            return
        self._stop_files()
        token = self._files_token = CancelToken()
        pause = self._pause = Pause()
        roots = list(self.roots)
        options = self.files.options(self.folders.duplicate_folders())
        post = self.ctx.dispatcher.post
        self.files.set_running(True)
        self.files.show_result(None)

        def progress(p: dup.FilesProgress) -> None:
            snapshot = dup.FilesProgress(**{k: getattr(p, k) for k in p.__dataclass_fields__})
            post(lambda: self._files_progress(token, snapshot))

        self.ctx.runner.submit(lambda: dup.find_duplicate_files(roots, options, token, progress, pause),
                               pool="misc", token=token, on_done=lambda r: self._files_done(token, r),
                               on_error=lambda exc: self._files_failed(token, exc))

    def _files_progress(self, token, p) -> None:
        if token is self._files_token:
            self.files.show_progress(p)

    def _files_done(self, token, result: dup.FilesResult) -> None:
        if token is not self._files_token:
            return
        self._files_token = None
        self.files_result = result
        self.files.set_running(False)
        self.files.show_progress(result.progress)
        self.files.show_result(result)
        self.tabs.setTabText(1, f"Files {len(result.groups):,}")

    def _files_failed(self, token, exc) -> None:
        if token is not self._files_token:
            return
        self._files_token = None
        self.files.set_running(False)
        if not isinstance(exc, Cancelled):
            self.status(f"Couldn't finish looking for duplicate files: {exc}")

    def _pause_files(self, on: bool) -> None:
        if self._pause is not None:
            (self._pause.pause if on else self._pause.resume)()

    def _stop_files(self) -> None:
        if self._files_token is not None:
            self._files_token.cancel()
            self._files_token = None
        if self._pause is not None:
            self._pause.resume()
        self.files.set_running(False)

    def changed_in(self, folders) -> None:
        if self.folder_result is not None and any(is_inside(folder, p) for m in self.folder_result.matches for p in m.paths
                                                  for folder in folders):
            self.say_changed()
        if self.files_result is not None:
            self.find_gone([c.path for g in self.files_result.groups for c in g.copies if c.folder in folders], self._gone)

    def _gone(self, paths) -> None:
        """Deleted or moved since, from here or elsewhere: the other copies stay on show, with their ticks."""
        if self.files_result is not None:
            self.files_result.forget(paths)
            self.files.forget()
            self.tabs.setTabText(1, f"Files {len(self.files_result.groups):,}")

    # -- a match -------------------------------------------------------------------------------------
    def open_match(self, m: dup.FolderMatch) -> None:
        if m.kind == "inside":
            self.remove_inner(m)
            return
        paths = m.paths
        copies = f" ×{len(paths)}" if len(paths) > 2 else ""
        title = (f"Merge the parent folders: {m.name}" if m.kind == "shared" else f"{m.name}{copies}")
        self.merge.open(m, paths, title)
        self.stack.setCurrentIndex(1)
        self.merge.table.setFocus()

    def show_lists(self) -> None:
        self.merge.cancel()
        self.merge.panel.hide()
        self.stack.setCurrentIndex(0)
        if self.merge.match is not None:
            self.folders.select_match(self.merge.match)
        self.focus_view()

    def remove_inner(self, m: dup.FolderMatch) -> None:
        outer, inner = m.members[0], m.members[1]
        ChangesDialog(self, "Remove the nested copy", "trash", inner.name, [outer.path],
                      lambda old: dup.trash_plan(old, folders=[inner.path]),
                      note=f"{inner.path} ({human_size(inner.size)}) is a copy of the rest of {outer.path} "
                           f"({m.similarity * 100:.0f} % alike), which stays.").open()

    # -- changes (only with CHANGES_ENABLED; never in the test build) ---------------------------------------
    # The copy engine makes them: they are listed in Transfers, with what went wrong if anything did, and History
    # can undo them. When it has finished, the places are read again (_transfers_changed).
    def run_plan(self, kind: str, title: str, folders: List[str], plan: Plan) -> None:
        """A merge, or files to the trash (changes.py)."""
        self._changing = dup.carry_out(self.ctx.transfers, kind, title, folders, plan).id

    def move_files(self, paths: List[str], folder: str) -> None:
        if dup.CHANGES_ENABLED:
            self._changing = self.ctx.transfers.start(paths, folder, move=True).id

    def link_files(self, pairs: List[Tuple[str, str]]) -> None:
        if not dup.CHANGES_ENABLED:
            return

        def done(problems: List[str]) -> None:
            if problems:
                dialogs.show_errors(self, "Some changes couldn't be made", problems)
            self._changed()

        self.ctx.runner.submit(lambda: dup.execute_hard_links(pairs), pool="misc", on_done=done,
                               on_error=lambda exc: self.status(f"Couldn't finish: {exc}"))

    def _transfers_changed(self, event: str, transfer) -> None:
        if event == "finished" and transfer.id == self._changing:
            self._changing = ""
            self._changed()

    def _changed(self) -> None:
        self.show_lists()
        self.start(fresh=True)

    # -- theme ------------------------------------------------------------------------------------------
    def _restyle(self) -> None:
        self.merge.restyle()
        if self.folder_result is not None:
            self.folders.show_result(self.folder_result)

    def shutdown(self) -> None:
        self._stop_files()
        self.merge.shutdown()
        self.files.shutdown()
        super().shutdown()
