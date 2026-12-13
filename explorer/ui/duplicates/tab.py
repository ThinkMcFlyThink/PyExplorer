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

TEST BUILD: services/duplicates.CHANGES_ENABLED is off, so every button that would change files
says what it would do instead (common.guarded); ``run_change`` is never reached.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QListWidget,
                               QProgressBar, QPushButton, QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.formatting import ago, human_size
from ...core.tasks import Cancelled, CancelToken
from ...services import duplicates as dup
from ...services.file_index import Cancelled as IndexCancelled
from ..elided_label import ElidedLabel
from ..utility.base import UtilityTab
from ..utility.usage_tab import load_tree
from .common import guarded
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


class DuplicatesTab(UtilityTab):
    KIND = "duplicates"
    TITLE = "Duplicates"
    SHAPE = "duplicates"

    def build(self, body: QVBoxLayout) -> None:
        ctx = self.ctx
        self.places: List[str] = []
        self.roots: List = []                      # disk_usage Nodes, one per place
        self.as_of = 0.0
        self.content: Optional[Dict[str, bytes]] = None     # path -> checksum (content mode)
        self.folder_result: Optional[dup.FolderResult] = None
        self.files_result: Optional[dup.FilesResult] = None
        self._token: Optional[CancelToken] = None
        self._files_token: Optional[CancelToken] = None
        self._pause: Optional[dup.Pause] = None
        self._scanning = False

        choose = QPushButton("Choose where to look…", self.header)
        choose.clicked.connect(self._choose)
        self.rescan_btn = QPushButton("Rescan", self.header)
        self.rescan_btn.setToolTip("Read the places from the disk again")
        self.rescan_btn.clicked.connect(lambda: self.start(fresh=True))
        self.header.buttons.addWidget(choose)
        self.header.buttons.addWidget(self.rescan_btn)

        self.progress_row = QWidget(self)
        prow = QHBoxLayout(self.progress_row)
        prow.setContentsMargins(12, 6, 12, 6)
        self.bar = QProgressBar(self, minimum=0, maximum=0, textVisible=False)
        self.bar.setFixedWidth(160)
        self.progress_label = ElidedLabel("", self, objectName="Dim")      # (a long path never moves the row)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.cancel)
        prow.addWidget(self.bar)
        prow.addWidget(self.progress_label, 1)
        prow.addWidget(cancel)
        self.progress_row.hide()
        body.addWidget(self.progress_row)

        self.idle = QWidget(self)
        iv = QVBoxLayout(self.idle)
        iv.addStretch(1)
        self.idle_label = ElidedLabel("", self.idle, objectName="Dim")
        self.idle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scan = QPushButton("Find duplicates", self.idle)
        scan.setDefault(True)
        scan.clicked.connect(lambda: self.start())
        iv.addWidget(self.idle_label)
        iv.addWidget(scan, 0, Qt.AlignmentFlag.AlignCenter)
        iv.addStretch(1)
        body.addWidget(self.idle, 1)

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
        self.stack.hide()
        body.addWidget(self.stack, 1)

        self.folders.open_match.connect(self.open_match)
        self.folders.verify.connect(self.verify)
        self.folders.remove_inner.connect(self.remove_inner)
        self.folders.options_changed.connect(self._options_changed)
        self.files.start.connect(self.start_files)
        self.files.pause.connect(self._pause_files)
        self.files.stop.connect(self._stop_files)
        self.merge.back.connect(self.show_lists)
        self._unsubs.append(ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: self._restyle()))

    # -- session ---------------------------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "places": list(self.places),
                "page": "files" if self.tabs.currentIndex() == 1 else "folders"}

    def restore(self, state: dict) -> None:
        places = [p for p in (state.get("places") or []) if p]
        self.places = places or [self._default_place()]
        if state.get("page") == "files":
            self.tabs.setCurrentIndex(1)
        self._show_idle()
        if state.get("scan"):
            QTimer.singleShot(0, lambda: self.start())

    def _default_place(self) -> str:
        tab = self.ctx.commands.active_tab() if self.ctx.commands else None
        folder = getattr(tab, "current_folder", None) if tab is not None and tab is not self else None
        return folder or os.path.expanduser("~")

    @property
    def path(self) -> str:
        return self.places[0] if self.places else os.path.expanduser("~")

    @property
    def title(self) -> str:
        names = [os.path.basename(p.rstrip("/\\")) or p for p in self.places]
        return f"{self.TITLE} – {', '.join(names[:3])}{'…' if len(names) > 3 else ''}" if names else self.TITLE

    def summary(self) -> str:
        return self.status_note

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
        where = "\n".join(self.places)
        self.idle_label.setText(f"Find folders that are copies of each other (and merge them into one), and "
                                f"duplicate files, in:\n{where}")
        self._subtitle()
        self.idle.setVisible(not self.roots)
        self.stack.setVisible(bool(self.roots))
        self.updated()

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
        self.cancel()
        token = self._token = CancelToken()
        self._scanning = True
        self.files_result = None
        self.content = None
        self.progress_row.show()
        self.idle.hide()
        self.rescan_btn.setEnabled(False)
        self.progress_label.setText("Starting…")
        self.updated()
        places = list(self.places)
        post = self.ctx.dispatcher.post
        content = self.ctx.settings.get("duplicates.match", "name") == "content"
        options = self.folders.options()

        def report(text: str) -> None:
            post(lambda: self._progress(token, text))

        def work():
            roots, as_of = [], 0.0
            for place in places:
                scan, _stale = load_tree(self.ctx, place, token, report, fresh)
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

    def _progress(self, token, text: str) -> None:
        if token is self._token and self._scanning:
            self.progress_label.setText(text)

    def _read(self, token, result) -> None:
        if token is not self._token:
            return
        self._scanning = False
        self.roots, self.as_of, self.content, self.folder_result = result
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)
        self.stack.show()
        self.idle.hide()
        self._show_folders()
        if self.tabs.currentIndex() == 1:
            self.start_files()

    def _failed(self, token, exc) -> None:
        if token is not self._token:
            return
        self._scanning = False
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)
        if isinstance(exc, (Cancelled, IndexCancelled)):
            self._subtitle("cancelled")
        else:
            self._subtitle(f"couldn't be read: {exc}")
        if not self.roots:
            self._show_idle()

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
        self.cancel()
        token = self._token = CancelToken()
        roots, options = list(self.roots), self.folders.options()
        if self.ctx.settings.get("duplicates.match", "name") == "content":
            options.content = self.content
        self.ctx.runner.submit(lambda: dup.find_folder_matches(roots, options, token), pool="misc", token=token,
                               on_done=lambda r: self._rematched(token, r),
                               on_error=lambda exc: self._failed(token, exc))

    def _rematched(self, token, result) -> None:
        if token is self._token:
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
        token = self._token = CancelToken()
        self._scanning = True
        self.progress_row.show()
        post = self.ctx.dispatcher.post
        ignore = dup.Ignore(self.folders.options().ignore, self.folders.options().ignore_under)

        def work():
            for n, m in enumerate(todo, 1):
                def progress(done, total, n=n, m=m):
                    post(lambda: self._progress(token, f"Checking {n} of {len(todo)}: {m.name} · "
                                                       f"{done / max(1, total) * 100:.0f} %"))
                dup.verify_match(m, token, progress, ignore)
            return None

        self.ctx.runner.submit(work, pool="misc", on_done=lambda _r: self._verified(token),
                               on_error=lambda exc: self._failed(token, exc))

    def _verified(self, token) -> None:
        if token is not self._token:
            return
        self._scanning = False
        self.progress_row.hide()
        self._show_folders()

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
        if self._scanning:
            self._scanning = False
            self.progress_row.hide()
            self.rescan_btn.setEnabled(True)
            if not self.roots:
                self._show_idle()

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
        pause = self._pause = dup.Pause()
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
        guarded(self, "Remove the nested copy",
                f"Move {inner.path} to the trash ({human_size(inner.size)}). It is a copy of the rest of "
                f"{outer.path} ({m.similarity * 100:.0f} % alike), which stays.",
                lambda: self.run_change("trash", [inner.path]))

    # -- changes (only with CHANGES_ENABLED; never in the test build) ---------------------------------------
    def run_change(self, kind: str, payload) -> None:
        """Carry out a change the pages worked out, in the background, then read the places again."""
        if not dup.CHANGES_ENABLED:
            return
        from ...services.platform_ops import move_to_trash
        token = CancelToken()

        def work():
            if kind == "merge":
                return dup.execute_merge(payload, move_to_trash, token)
            if kind == "trash":
                return dup.execute_trash(payload, move_to_trash)
            if kind == "move":
                return dup.execute_move(*payload)
            if kind == "link":
                return dup.execute_hard_links(payload)
            return []

        def done(problems: List[str]) -> None:
            if problems:
                from .. import dialogs
                dialogs.show_errors(self, "Some changes couldn't be made", problems)
            self.show_lists()
            self.start(fresh=True)

        self.ctx.runner.submit(work, pool="misc", on_done=done,
                               on_error=lambda exc: self.status(f"Couldn't finish: {exc}"))

    # -- theme ------------------------------------------------------------------------------------------
    def _restyle(self) -> None:
        self.merge.restyle()
        if self.folder_result is not None:
            self.folders.show_result(self.folder_result)

    def shutdown(self) -> None:
        self.cancel()
        self._stop_files()
        self.merge.shutdown()
        super().shutdown()
