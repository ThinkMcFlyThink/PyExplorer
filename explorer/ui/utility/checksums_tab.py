"""
Checksums - make a list of the checksums of all files in a folder, or check one ("photos.sha256").

    ┌ Checksums  /home/me/Photos · 1,204 files, 5.6 GB ─────────────── [Choose a folder…] [Read again] ┐
    │ Checksum [SHA-256 ▾]   Compare with [paste one here        ]        [Save as “Photos.sha256”] […] │
    │ Show [All] [Problems 3] [Same 1,201] [Not in the list 2]                                         │
    │   File                          Size     Result      Checksum                                    │
    │ ✓ 2024/IMG_0040.JPG             4.2 MB   Same        9f86d081884c7d65…                           │
    │ ✗ 2024/IMG_0041.JPG             3.9 MB   Changed     60303ae22b998861…                           │

Opened for a folder or files it works out their checksums; opened for a list, it says which files are the same as
then, which changed, which are missing, and which were added. Everything is done by services/checksums.py; the lists
are those of sha256sum and md5sum, so that anybody can check them.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QTableView, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.formatting import human_size, plural, time_left
from ...core.paths import folder_of, is_inside, name_of
from ...core.tasks import Cancelled
from ...services import checksums as cs
from .. import dialogs
from ..columns import manage_columns, sort_spec, sorted_by
from ..elided_label import ElidedLabel, path_columns
from ..segments import Segments
from .reading import ReadingTab

# state -> (mark, words, palette colour)
LOOK = {cs.WAITING: ("•", "Waiting", "fg_dim"), cs.READING: ("↻", "Reading", "accent"), cs.DONE: ("✓", "", "ok"),
        cs.SAME: ("✓", "The same", "ok"), cs.CHANGED: ("✗", "Changed", "error"), cs.MISSING: ("✗", "Missing", "error"),
        cs.UNREAD: ("✗", "Couldn't be read", "error"), cs.OUTSIDE: ("–", "Not checked", "ansi_yellow"),
        cs.EXTRA: ("+", "Not in the list", "ansi_yellow")}
SHOW = {"all": None, "problems": cs.BAD, "same": {cs.SAME, cs.DONE}, "extra": {cs.EXTRA}}
TICK_MS = 200


class ChecksumModel(QAbstractTableModel):
    COLUMNS = ["", "File", "Size", "Result", "Checksum"]

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.rows: List[cs.Row] = []
        self.which = "all"
        self._shown: Optional[List[int]] = None
        self._sort = None

    def set_rows(self, rows: List[cs.Row]) -> None:
        self.beginResetModel()
        self.rows = rows
        self._arrange()
        self.endResetModel()

    def set_filter(self, which: str) -> None:
        self.beginResetModel()
        self.which = which
        self._arrange()
        self.endResetModel()

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        self.beginResetModel()
        self._sort = sort_spec(column, order)
        self._arrange()
        self.endResetModel()

    def _arrange(self) -> None:
        wanted = SHOW[self.which]
        self._shown = None if wanted is None else [i for i, r in enumerate(self.rows) if r.state in wanted]
        if self._sort is not None:
            self._shown = sorted_by(range(len(self.rows)) if self._shown is None else self._shown, self._key, self._sort)

    def _key(self, i: int, column: int):
        r = self.rows[i]
        return (LOOK[r.state][0], r.name, r.size, LOOK[r.state][1], r.digest or r.wanted)[column]

    def moved_on(self) -> None:
        """States changed (a timer, while it reads)."""
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, len(self.COLUMNS) - 1))

    def row_at(self, row: int) -> Optional[cs.Row]:
        if 0 <= row < self.rowCount():
            return self.rows[row if self._shown is None else self._shown[row]]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else len(self.rows) if self._shown is None else len(self._shown)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:         # noqa: N802
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):    # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            return int((Qt.AlignmentFlag.AlignRight if section == 2 else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.row_at(index.row())
        if r is None:
            return None
        col = index.column()
        mark, words, colour = LOOK[r.state]
        if role == Qt.ItemDataRole.DisplayRole:
            return (mark, r.name.replace("\n", "⏎"), human_size(r.size) if r.state != cs.MISSING else "",
                    f"{words}: {r.error}" if r.error else words, r.digest or r.wanted)[col]
        if role == Qt.ItemDataRole.ForegroundRole and (col in (0, 3) or col == 4):
            return QColor(self.ctx.theme.palette.get(colour if col != 4 else "fg_dim", "#888888"))
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == 0:
                return int(Qt.AlignmentFlag.AlignCenter)
            if col == 2:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 4 and r.state == cs.CHANGED:
                return f"In the list: {r.wanted}\nNow: {r.digest}"
            return r.path if col == 1 else (r.digest or r.wanted) if col == 4 else r.error or None
        if role == Qt.ItemDataRole.FontRole and col == 4:
            return self.ctx.theme.mono_font()
        return None


class ChecksumsTab(ReadingTab):
    KIND, TITLE, SHAPE = "checksums", "Checksums", "checksum"
    START, CHOOSE, AGAIN, AGAIN_TIP = "Start", "Choose a folder…", "Read again", "Read the files again"

    def build(self, body: QVBoxLayout) -> None:
        self.paths: List[str] = []                 # what to make a list of...
        self.list_path = ""                        # ...or the list to check
        self.files: Optional[cs.Files] = None
        self.algorithm = "sha256"
        self.outside = False
        self._meter = cs.Meter()
        self._total = 0
        self._began = 0.0
        self._timer = QTimer(self, interval=TICK_MS, timeout=self._tick)
        super().build(body)
        self.bar.setRange(0, 1000)

    def build_page(self) -> QWidget:
        page = QWidget(self)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        panel = QFrame(page, objectName="UtilityPanel")
        rows = QVBoxLayout(panel)
        rows.setContentsMargins(12, 8, 12, 8)
        line = QHBoxLayout()
        self.kind_label = QLabel("Checksum", panel, objectName="UtilitySection")
        self.kind = QComboBox(panel)
        for key in cs.OFFERED:
            self.kind.addItem(cs.ALGORITHMS[key].name, key)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.compare = QLineEdit(panel, clearButtonEnabled=True)
        self.compare.setPlaceholderText("Compare with: paste a checksum here")
        self.compare.textChanged.connect(self._compare)
        self.verdict = ElidedLabel("", panel)
        self.save_btn = QPushButton("Save", panel)
        self.save_btn.clicked.connect(lambda: self.save())
        self.save_as_btn = QPushButton("Save as…", panel)
        self.save_as_btn.clicked.connect(self._save_as)
        self.new_btn = QPushButton("Make a new list", panel)
        self.new_btn.setToolTip("Work out the checksums of everything in this folder as it is now")
        self.new_btn.clicked.connect(lambda: self.open([self.files.base] if self.files else []))
        self.outside_btn = QPushButton("Check the files elsewhere, too", panel)
        self.outside_btn.setToolTip("The list names files outside its own folder. Only read them if you know where the list is from")
        self.outside_btn.clicked.connect(self._check_outside)
        for w, stretch in ((self.kind_label, 0), (self.kind, 0), (self.compare, 2), (self.verdict, 3), (self.outside_btn, 0),
                           (self.new_btn, 0), (self.save_btn, 0), (self.save_as_btn, 0)):
            line.addWidget(w, stretch)
        rows.addLayout(line)
        line = QHBoxLayout()
        line.addWidget(QLabel("Show", panel, objectName="UtilitySection"))
        self.filters = Segments([("all", "All"), ("problems", "Problems"), ("same", "The same"), ("extra", "Not in the list")], panel)
        self.filters.set_current("all")
        self.filters.chosen.connect(lambda which: self.model.set_filter(which))
        line.addWidget(self.filters, 1)
        rows.addLayout(line)
        v.addWidget(panel)
        self.model = ChecksumModel(self.ctx, self)
        self.table = QTableView(page)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 6)
        manage_columns(self.table, self.ctx, "checksums", fixed=2, widths={0: 30, 1: 420, 2: 90, 3: 150})
        path_columns(self.table, (1,))
        self.table.doubleClicked.connect(lambda i: self._show_file(i.row()))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        v.addWidget(self.table, 1)
        return page

    # -- what it is about --------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "paths": self.paths, "list": self.list_path, "algorithm": self.algorithm}

    def restore(self, state: dict) -> None:
        self.algorithm = state.get("algorithm") if state.get("algorithm") in cs.OFFERED else \
            self.ctx.settings.get("checksums.algorithm", "sha256")
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(max(0, self.kind.findData(self.algorithm)))
        self.kind.blockSignals(False)
        self.list_path = state.get("list") or ""
        self.paths = [p for p in state.get("paths") or []] or ([] if self.list_path else [self.folder_here()])
        self._show_idle()
        self.start_soon(state)

    def open(self, paths: List[str], list_path: str = "") -> None:
        """Make a list for ``paths``, or check ``list_path``."""
        self.cancel()
        self.paths, self.list_path, self.files, self.outside = list(paths), list_path, None, False
        self.start()

    def has_result(self) -> bool:
        return self.files is not None

    def _what(self) -> str:
        return self.list_path or (self.paths[0] if len(self.paths) == 1 else
                                  f"{plural(len(self.paths), 'item')} in {folder_of(self.paths[0])}" if self.paths else "")

    def _show_idle(self) -> None:
        self.header.set_subtitle(self._what())
        self.show_idle(f"See whether the files are still the same as in\n{self.list_path}" if self.list_path else
                       f"Work out the checksums of the files in\n{self._what()}")

    @property
    def title(self) -> str:
        name = name_of(self.list_path or (self.paths[0] if len(self.paths) == 1 else folder_of(self.paths[0]) if self.paths else ""))
        return f"{self.TITLE} – {name}" if name else self.TITLE

    @property
    def path(self) -> str:
        return folder_of(self.list_path) if self.list_path else self.paths[0] if self.paths else super().path

    def focus_view(self) -> None:
        self.table.setFocus()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Checksums of everything in", self.path)
        if folder:
            self.open([folder])

    def rescan(self) -> None:
        self.start()

    # -- the work ------------------------------------------------------------------------------
    def start(self) -> None:
        if not self.paths and not self.list_path:
            return
        self.cancel()
        self.files = None
        self.model.set_rows([])
        self.verdict.setText("")
        token = self.begin("Looking at the files…")
        self.bar.setRange(0, 0)
        self.header.set_subtitle(self._what())
        self._buttons()
        self.updated()
        fs = self.ctx.vfs.resolve(self.list_path or self.paths[0])
        real = fs.real_path(self.list_path or self.paths[0])
        if real and not fs.is_local:                          # (in the trash)
            self.paths = [self.ctx.vfs.resolve(p).real_path(p) or p for p in self.paths]
            fs = self.ctx.vfs.local
        paths, list_path, outside, algorithm = list(self.paths), self.list_path, self.outside, self.algorithm
        meter = self._meter = cs.Meter()
        post, report = self.ctx.dispatcher.post, self.reporter(token)

        def work():
            if list_path:
                listed = cs.read_list(fs, list_path)
                files = cs.rows_of(fs, list_path, listed, outside)
                post(self._found, token, files, listed)
                cs.verify(fs, list_path, files, listed.algorithm, token, None, meter.add)
                return files, cs.not_listed(fs, list_path, files, token)
            files = cs.gather(fs, paths, token, progress=lambda n: report(f"Looking at the files… {n:,}"))
            post(self._found, token, files, None)
            cs.work_out(fs, files.rows, algorithm, token, None, meter.add)
            return files, []
        self.ctx.runner.submit(work, pool="misc", on_done=lambda result: self._done(token, *result),
                               on_error=lambda exc: self._failed(token, exc))

    def _found(self, token, files: cs.Files, listed: Optional[cs.Listed]) -> None:
        if token is not self._token or token.cancelled:
            return
        self.files = files
        if listed is not None:
            self.algorithm = listed.algorithm
        self._total = sum(r.size for r in files.rows if r.state == cs.WAITING)
        self._began = time.monotonic()
        self.bar.setRange(0, 1000)
        self.model.set_rows(files.rows)
        self.show_page()
        self._buttons()
        self._timer.start()
        self._tick()

    def _tick(self) -> None:
        if self.files is None:
            return
        done, took = self._meter.done, time.monotonic() - self._began
        self.bar.setValue(int(1000 * done / self._total) if self._total else 1000)
        now = next((r.name for r in self.files.rows if r.state == cs.READING), "") if self._scanning else ""
        speed = done / took if took > 0.5 else 0
        text = f"{human_size(done)} of {human_size(self._total)}"
        if speed:
            text += f" · {human_size(speed)}/s · {time_left((self._total - done) / speed)} left"
        self.progress_label.set_path(text + (" · " if now else ""), now)
        self.model.moved_on()
        if not self._scanning:
            self._timer.stop()

    def _done(self, token, files: cs.Files, extra: List[cs.Row]) -> None:
        if not self.ended(token):
            return
        self._timer.stop()
        self.files = files
        files.rows += extra
        self.model.set_rows(files.rows)
        self._buttons()
        self._say()
        self._compare(self.compare.text())

    def _failed(self, token, exc) -> None:
        if isinstance(exc, Cancelled) or not self.ended(token):
            return
        self._timer.stop()
        self.files = None
        self._show_idle()
        self.header.set_subtitle(f"{self._what()} · couldn't be read: {getattr(exc, 'strerror', None) or exc}")

    def cancelled(self) -> None:
        self._timer.stop()
        if self.files is None:
            self._show_idle()
        else:
            for r in self.files.rows:
                if r.state == cs.READING:
                    r.state = cs.WAITING
            self.model.moved_on()
        self.header.set_subtitle(f"{self._what()} · cancelled")
        self._buttons()
        self.updated()

    # -- the result ------------------------------------------------------------------------------
    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for r in self.files.rows if self.files else []:
            out[r.state] = out.get(r.state, 0) + 1
        return out

    def _say(self) -> None:
        """What came out of it: in the header, on the filters."""
        c = self.counts()
        bad = sum(n for state, n in c.items() if state in cs.BAD)
        if self.list_path:
            parts = [f"{c.get(cs.SAME, 0):,} the same"] + [f"{c[s]:,} {words}" for s, words in (
                (cs.CHANGED, "changed"), (cs.MISSING, "missing"), (cs.UNREAD, "couldn't be read"), (cs.OUTSIDE, "elsewhere, not checked"),
                (cs.EXTRA, "not in the list")) if c.get(s)]
            verdict = ("✓ Everything is as it was" if not bad else "✗ Not everything is as it was") + \
                (f" ({cs.ALGORITHMS[self.algorithm].name})")
            self.verdict.setText(verdict)
            self.verdict.setStyleSheet(f"color: {self.ctx.theme.palette.get('error' if bad else 'ok', '#888')}; font-weight: bold;")
        else:
            rows = self.files.rows
            parts = [f"{plural(len(rows), 'file')}, {human_size(sum(r.size for r in rows))}"]
            if bad:
                parts.append(f"{bad:,} couldn't be read")
            if self.files.links:
                parts.append(f"{plural(self.files.links, 'link')} left out")
        self.status_note = " · ".join(parts)
        self.header.set_subtitle(f"{self._what()} · {self.status_note}")
        for key, label, count in (("problems", "Problems", bad), ("same", "The same", c.get(cs.SAME, 0)),
                                  ("extra", "Not in the list", c.get(cs.EXTRA, 0))):
            self.filters.set_label(key, f"{label}  {count:,}" if count else label)
        self.updated()

    def _buttons(self) -> None:
        making = not self.list_path
        ready = making and self.files is not None and not self._scanning and any(r.digest for r in self.files.rows)
        for w in (self.kind_label, self.kind, self.compare, self.save_btn, self.save_as_btn):
            w.setVisible(making)
        self.new_btn.setVisible(not making and not self._scanning)
        self.outside_btn.setVisible(not making and not self._scanning and bool(self.counts().get(cs.OUTSIDE)))
        self.save_btn.setEnabled(ready)
        self.save_as_btn.setEnabled(ready)
        for key in ("same", "extra"):
            self.filters.buttons[key].setVisible(not making)
        if making and self.files is not None:
            self.save_btn.setText("Save the list")
            self.save_btn.setToolTip(f"As {self.default_path()}")

    def _kind_changed(self, _index: int) -> None:
        self.algorithm = self.kind.currentData()
        self.ctx.settings.set("checksums.algorithm", self.algorithm)
        if not self.list_path and (self.files is not None or self._scanning):
            self.start()

    def _check_outside(self) -> None:
        self.outside = True
        self.start()

    def _compare(self, text: str) -> None:
        """A checksum from a web page, say: is it one of these?"""
        if self.list_path:
            return
        self.verdict.setStyleSheet("")
        wanted = cs.same_checksum(text) if text.strip() else None
        if wanted is None:
            self.verdict.setText("That isn't a checksum" if text.strip() else "")
            return
        if len(wanted) != cs.ALGORITHMS[self.algorithm].digits:
            other = cs.algorithm_for(len(wanted))
            if other in cs.OFFERED:
                self.kind.setCurrentIndex(self.kind.findData(other))      # (of another kind: worked out anew)
            return
        if self._scanning or self.files is None:
            return
        same = next((r for r in self.files.rows if r.digest == wanted), None)
        self.verdict.setText(f"✓ The same as {same.name}" if same else "✗ None of these files has it")
        self.verdict.setStyleSheet(f"color: {self.ctx.theme.palette.get('ok' if same else 'error', '#888')}; font-weight: bold;")

    # -- saving ------------------------------------------------------------------------------------
    def default_path(self) -> str:
        return cs.default_name(self.ctx.vfs.resolve(self.paths[0]), self.paths, self.files, self.algorithm)

    def save(self, path: str = "") -> None:
        path = path or self.default_path()
        fs = self.ctx.vfs.resolve(path)
        if fs.exists(path) and path == self.default_path() and not dialogs.confirm(
                self, "Save the list", f"“{fs.basename(path)}” is there already. Replace it?", "Replace"):
            return
        base = fs.parent(path) or path
        rows = [r for r in self.files.rows if r.digest and r.path != path]
        if base != self.files.base:                           # (kept somewhere else: the names have to say where the files are)
            rows = [self._from(r, base, fs) for r in rows]
        try:
            if fs.is_local:
                cs.write_list(path, rows)
            else:
                with fs.open_write(path) as fh:
                    fh.write(cs.list_text(rows).encode("utf-8", "surrogateescape"))
        except OSError as exc:
            dialogs.show_errors(self, "The list could not be saved", [f"{path}: {exc.strerror or exc}"])
            return
        self.ctx.history.record("create", [{"src": None, "dst": path, "dir": False}], source="Checksums")
        self.ctx.bus.publish(Topics.FS_CHANGED, paths=[base])
        self.ctx.commands.status(f"Saved {plural(len(rows), 'checksum')} in {path}")

    @staticmethod
    def _from(r: cs.Row, base: str, fs) -> cs.Row:
        name = r.path[len(base):].lstrip("/\\") if is_inside(r.path, base) else r.path
        row = cs.Row(name.replace("\\", "/") if fs.is_local and os.sep == "\\" else name, r.path, r.size)
        row.digest = r.digest
        return row

    def _save_as(self) -> None:
        ext = cs.ALGORITHMS[self.algorithm].ext
        path, _ = QFileDialog.getSaveFileName(self, "Save the list", self.default_path(), f"Checksums (*{ext});;All files (*)")
        if path:
            self.save(path if os.path.splitext(path)[1] else path + ext)

    # -- the rows ------------------------------------------------------------------------------------
    def _show_file(self, row: int) -> None:
        r = self.model.row_at(row)
        if r is not None and r.state not in (cs.MISSING, cs.OUTSIDE):
            self.navigate(folder_of(r.path) or r.path, select=[r.path])

    def _menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        r = self.model.row_at(index.row()) if index.isValid() else None
        if r is None:
            return
        menu = QMenu(self)
        menu.addAction("Show in folder").triggered.connect(lambda: self._show_file(index.row()))
        copy = menu.addAction("Copy checksum")
        copy.setEnabled(bool(r.digest or r.wanted))
        copy.triggered.connect(lambda: self.ctx.commands.copy_text(r.digest or r.wanted))
        chosen = [self.model.row_at(i.row()) for i in self.table.selectionModel().selectedRows()]
        if len(chosen) > 1:
            menu.addAction(f"Copy {len(chosen):,} lines of the list").triggered.connect(
                lambda: self.ctx.commands.copy_text(cs.list_text([c for c in chosen if c is not None])))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def shutdown(self) -> None:
        self._timer.stop()
        super().shutdown()
