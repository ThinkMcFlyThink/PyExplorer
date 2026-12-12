"""
CompressPanel - the contents of the Compress window / Compress tab. One widget,
moved between the two by ui/compress/controller.py (like the transfer panel).

    ┌──────────────────────────────────────────── [Open as tab] [Clear finished] ┐
    │ Items      📁 photos  📄 notes.txt                    [Add…] [Remove]        │
    │            1,204 files, 5.6 GB (after leaving out what you excluded)        │
    │ Save in    [/home/me/Documents                     ] [Browse…]               │
    │ Name       [photos                    ] .zip                                 │
    │ Format     [ZIP ▾]       Level [Normal ▾]                                    │
    │ Password   [          ]  [ ] Hide file names (7z)                            │
    │ Split into [   0 ] MB parts (0 = one file)     [✓] Solid (7z)                │
    │ Leave out  [*.tmp; .git; node_modules         ]  [✓] Include hidden files    │
    │                                                            [Compress]        │
    ├──────────────────────────────────────────────────────────────────────────────┤
    │   Archive              From               Size              Result            │
    │ ↻ photos.zip           photos             5.6 GB            62 %              │
    │ ✓ notes.7z             notes.txt          12 MB → 3 MB      Done (25 %)       │
    │ [██████████████████░░░░░] Now: IMG_0042.JPG · 82 MB/s · 12 s left             │
    │ [Cancel] [Show in folder]                                                    │
    └──────────────────────────────────────────────────────────────────────────────┘

Formats that need 7-Zip (7z, passwords, split archives) say so when it isn't installed.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton,
                               QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..columns import manage_columns
from ...core.fileinfo import FileEntry
from ...core.formatting import human_size
from ...services import archives
from ..models.file_model import paths_from_mime

ID_ROLE = Qt.ItemDataRole.UserRole


def split_patterns(text: str) -> List[str]:
    return [p.strip() for p in text.replace(",", ";").split(";") if p.strip()]


class _ItemList(QListWidget):
    """The items to pack; files and folders can be dropped on it."""
    dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setMaximumHeight(96)

    def dragEnterEvent(self, event) -> None:
        if paths_from_mime(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [p for p in paths_from_mime(event.mimeData()) if "://" not in p]
        if paths:
            self.dropped.emit(paths)
            event.acceptProposedAction()


class CompressPanel(QWidget):
    mode_requested = Signal()                      # "Open as tab / in a window"
    compress_requested = Signal(list, str, object)  # (sources, target, archives.CreateOptions)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.sources: List[str] = []
        self._rows: Dict[int, QTreeWidgetItem] = {}
        self._estimate_gen = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        bar = QFrame(self, objectName="UtilityPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        self.summary_label = QLabel("Make a zip, 7z or tar archive", self, objectName="Dim")
        row.addWidget(self.summary_label, 1)
        self.mode_btn = QPushButton("Open as tab", self)
        self.mode_btn.clicked.connect(self.mode_requested.emit)
        self.clear_btn = QPushButton("Clear finished", self)
        self.clear_btn.clicked.connect(self._clear_finished)
        row.addWidget(self.mode_btn)
        row.addWidget(self.clear_btn)
        outer.addWidget(bar)

        split = QSplitter(Qt.Orientation.Vertical, self)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)
        outer.addWidget(split, 1)

        # -- the form ---------------------------------------------------------------------
        form_box = QWidget(self)
        form = QGridLayout(form_box)
        form.setContentsMargins(12, 10, 12, 10)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        r = 0
        form.addWidget(QLabel("Items", self), r, 0, Qt.AlignmentFlag.AlignTop)
        self.items = _ItemList(self)
        self.items.dropped.connect(self.add_sources)
        form.addWidget(self.items, r, 1, 1, 3)
        side = QVBoxLayout()
        add = QPushButton("Add…", self)
        add.clicked.connect(self._add_dialog)
        remove = QPushButton("Remove", self)
        remove.clicked.connect(self._remove_selected)
        side.addWidget(add)
        side.addWidget(remove)
        side.addStretch(1)
        form.addLayout(side, r, 4)
        r += 1
        self.estimate = QLabel("Drop files and folders here, or use Add…", self, objectName="Dim")
        form.addWidget(self.estimate, r, 1, 1, 4)
        r += 1
        form.addWidget(QLabel("Save in", self), r, 0)
        self.folder_edit = QLineEdit(self)
        form.addWidget(self.folder_edit, r, 1, 1, 3)
        browse = QPushButton("Browse…", self)
        browse.clicked.connect(self._browse)
        form.addWidget(browse, r, 4)
        r += 1
        form.addWidget(QLabel("Name", self), r, 0)
        name_row = QHBoxLayout()
        self.name_edit = QLineEdit(self)
        self.ext_label = QLabel(".zip", self)
        name_row.addWidget(self.name_edit, 1)
        name_row.addWidget(self.ext_label)
        form.addLayout(name_row, r, 1, 1, 3)
        r += 1
        form.addWidget(QLabel("Format", self), r, 0)
        self.format = QComboBox(self)
        seven = bool(archives.seven_zip())
        for key, (label, ext, needs7) in archives.FORMATS.items():
            self.format.addItem(f"{label}  ({ext})", key)
            if needs7 and not seven:
                index = self.format.count() - 1
                self.format.model().item(index).setEnabled(False)
                self.format.setItemData(index, "Needs 7-Zip, which isn't installed", Qt.ItemDataRole.ToolTipRole)
        form.addWidget(self.format, r, 1)
        form.addWidget(QLabel("Level", self), r, 2, Qt.AlignmentFlag.AlignRight)
        self.level = QComboBox(self)
        for value, label in archives.LEVELS:
            self.level.addItem(label, value)
        form.addWidget(self.level, r, 3)
        r += 1
        form.addWidget(QLabel("Password", self), r, 0)
        self.password = QLineEdit(self)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("none")
        form.addWidget(self.password, r, 1)
        self.hide_names = QCheckBox("Hide the file names too", self)
        self.hide_names.setToolTip("7z only: without the password, nobody can even see what is inside")
        form.addWidget(self.hide_names, r, 2, 1, 2)
        r += 1
        form.addWidget(QLabel("Split into", self), r, 0)
        split_row = QHBoxLayout()
        self.split_mb = QSpinBox(self, minimum=0, maximum=1_000_000, singleStep=100, suffix=" MB parts")
        self.split_mb.setSpecialValueText("one file")
        split_row.addWidget(self.split_mb)
        split_row.addStretch(1)
        form.addLayout(split_row, r, 1)
        self.solid = QCheckBox("Solid (smaller; slower to take one file out)", self)
        self.solid.setChecked(True)
        form.addWidget(self.solid, r, 2, 1, 2)
        r += 1
        form.addWidget(QLabel("Leave out", self), r, 0)
        self.exclude = QLineEdit(self)
        self.exclude.setPlaceholderText("name patterns, e.g.  *.tmp; .git; node_modules; Thumbs.db")
        form.addWidget(self.exclude, r, 1, 1, 2)
        self.hidden = QCheckBox("Include hidden files", self)
        self.hidden.setChecked(True)
        form.addWidget(self.hidden, r, 3)
        r += 1
        self.warning = QLabel("", self)
        self.warning.setWordWrap(True)
        form.addWidget(self.warning, r, 1, 1, 3)
        self.go_btn = QPushButton("Compress", self)
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self._go)
        form.addWidget(self.go_btn, r, 4)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        split.addWidget(form_box)

        # -- the archives made ---------------------------------------------------------------
        jobs_box = QWidget(self)
        jl = QVBoxLayout(jobs_box)
        jl.setContentsMargins(0, 0, 0, 8)
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setHeaderLabels(["Archive", "From", "Size", "Result"])
        self.list.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.list.header().setStretchLastSection(True)
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py).
        manage_columns(self.list, self.ctx, "compress", widths={0: 240, 1: 200, 2: 170})
        self.list.currentItemChanged.connect(lambda *_: self.refresh())
        jl.addWidget(self.list, 1)
        detail = QHBoxLayout()
        detail.setContentsMargins(12, 0, 12, 0)
        self.bar = QProgressBar(self, minimum=0, maximum=1000, textVisible=False)
        self.bar.setFixedWidth(220)
        self.detail = QLabel("", self, objectName="Dim")
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self._cancel)
        self.show_btn = QPushButton("Show in folder", self)
        self.show_btn.clicked.connect(self._show_in_folder)
        detail.addWidget(self.bar)
        detail.addWidget(self.detail, 1)
        detail.addWidget(self.cancel_btn)
        detail.addWidget(self.show_btn)
        jl.addLayout(detail)
        split.addWidget(jobs_box)
        split.setSizes([360, 220])

        for signal in (self.format.currentIndexChanged, self.level.currentIndexChanged,
                       self.split_mb.valueChanged, self.solid.toggled, self.hide_names.toggled,
                       self.hidden.toggled, self.exclude.textChanged, self.password.textChanged,
                       self.name_edit.textChanged, self.folder_edit.textChanged):
            signal.connect(self._options_changed)
        self._estimate_timer = QTimer(self, singleShot=True, interval=250, timeout=self._estimate)
        fmt = ctx.settings.get("archives.format", "zip")
        self.format.setCurrentIndex(max(0, self.format.findData(fmt if seven or fmt != "7z" else "zip")))
        self.level.setCurrentIndex(max(0, self.level.findData(int(ctx.settings.get("archives.level", 5)))))
        self._options_changed()
        self.refresh()

    # ==================================================================
    # The form
    # ==================================================================
    def set_sources(self, paths: List[str]) -> None:
        self.sources = []
        self.items.clear()
        self.add_sources(paths)
        if paths:
            self.folder_edit.setText(os.path.dirname(paths[0].rstrip("/\\")))
            self.name_edit.setText(self.ctx.archive_ops.default_archive_name(paths))

    def add_sources(self, paths: List[str]) -> None:
        for path in paths:
            if path in self.sources or "://" in path:
                continue
            self.sources.append(path)
            name = os.path.basename(path.rstrip("/\\")) or path
            is_dir = os.path.isdir(path)
            icon = self.ctx.icons.folder_for(path) if is_dir else self.ctx.icons.file(FileEntry(name, path, "", False))
            item = QListWidgetItem(icon, name)
            item.setToolTip(path)
            item.setData(ID_ROLE, path)
            self.items.addItem(item)
        if self.sources and not self.folder_edit.text():
            self.folder_edit.setText(os.path.dirname(self.sources[0].rstrip("/\\")))
        if self.sources and not self.name_edit.text():
            self.name_edit.setText(self.ctx.archive_ops.default_archive_name(self.sources))
        self._options_changed()

    def _remove_selected(self) -> None:
        for item in self.items.selectedItems():
            path = item.data(ID_ROLE)
            if path in self.sources:
                self.sources.remove(path)
            self.items.takeItem(self.items.row(item))
        self._options_changed()

    def _add_dialog(self) -> None:
        start = self.folder_edit.text() or os.path.expanduser("~")
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", start)
        if files:
            self.add_sources(files)
        else:
            folder = QFileDialog.getExistingDirectory(self, "Add a folder", start)
            if folder:
                self.add_sources([folder])

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Save the archive in", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def options(self) -> archives.CreateOptions:
        fmt = self.format.currentData()
        seven_ok = fmt in ("zip", "7z")
        return archives.CreateOptions(
            fmt=fmt, level=int(self.level.currentData()),
            password=self.password.text() if seven_ok else "",
            encrypt_names=self.hide_names.isChecked() and fmt == "7z",
            split_mb=self.split_mb.value() if seven_ok else 0,
            exclude=split_patterns(self.exclude.text()), include_hidden=self.hidden.isChecked(),
            solid=self.solid.isChecked())

    def target(self) -> str:
        fmt = self.format.currentData()
        name = self.name_edit.text().strip() or "Archive"
        ext = archives.FORMATS[fmt][1]
        if name.lower().endswith(ext):
            name = name[:-len(ext)]
        return os.path.join(os.path.expanduser(self.folder_edit.text().strip()), name + ext)

    def _options_changed(self, *_) -> None:
        fmt = self.format.currentData() or "zip"
        seven = bool(archives.seven_zip())
        self.ext_label.setText(archives.FORMATS[fmt][1])
        can_lock = fmt in ("zip", "7z") and seven
        self.password.setEnabled(can_lock)
        self.split_mb.setEnabled(can_lock)
        self.hide_names.setEnabled(fmt == "7z" and bool(self.password.text()))
        self.solid.setEnabled(fmt == "7z")
        self.level.setEnabled(fmt != "tar")
        problems = []
        pal = self.ctx.theme.palette
        if not seven and fmt in ("zip",):
            problems.append("Passwords and splitting need 7-Zip (not installed).")
        if not self.sources:
            problems.append("Add the files and folders to pack.")
        folder = os.path.expanduser(self.folder_edit.text().strip())
        if folder and not os.path.isdir(folder):
            problems.append("That folder doesn't exist.")
        elif self.sources and os.path.exists(self.target()):
            problems.append(f"{os.path.basename(self.target())} already exists: it will be saved under a free name.")
        self.warning.setText(" ".join(problems))
        self.warning.setStyleSheet(f"color: {pal.get('fg_dim', '#888')};")
        self.go_btn.setEnabled(bool(self.sources) and bool(folder) and os.path.isdir(folder))
        self._estimate_timer.start()

    def _estimate(self) -> None:
        if not self.sources:
            self.estimate.setText("Drop files and folders here, or use Add…")
            return
        self._estimate_gen += 1
        gen = self._estimate_gen
        sources, options = list(self.sources), self.options()

        def work():
            items = archives.gather(sources, options)
            return (sum(1 for i in items if not i[2]), sum(1 for i in items if i[2]),
                    sum(i[3] for i in items if not i[2]))

        def done(result) -> None:
            if gen != self._estimate_gen:
                return
            files, folders, size = result
            left_out = " (without what is left out)" if options.exclude or not options.include_hidden else ""
            self.estimate.setText(f"{files:,} file{'s' if files != 1 else ''}, {folders:,} folder"
                                  f"{'s' if folders != 1 else ''}, {human_size(size)}{left_out}")

        self.estimate.setText("Counting…")
        self.ctx.runner.submit(work, pool="misc", on_done=done, on_error=lambda exc: self.estimate.setText(str(exc)))

    def _go(self) -> None:
        if not self.sources:
            return
        options = self.options()
        target = self.target()
        if os.path.exists(target):
            from ...services.fileops import unique_name
            folder = os.path.dirname(target)
            target = os.path.join(folder, unique_name(self.ctx.vfs.local, folder, os.path.basename(target)))
        self.ctx.settings.set("archives.format", options.fmt)
        self.ctx.settings.set("archives.level", options.level)
        self.compress_requested.emit(list(self.sources), target, options)

    # ==================================================================
    # The archives made (refresh() is called on a timer while one runs)
    # ==================================================================
    def set_mode_label(self, in_tab: bool) -> None:
        self.mode_btn.setText("Open in a window" if in_tab else "Open as tab")

    def refresh(self) -> None:
        records = self.ctx.compress_ui.records if getattr(self.ctx, "compress_ui", None) else []
        pal = self.ctx.theme.palette
        alive = set()
        for rec in records:
            alive.add(rec.id)
            item = self._rows.get(rec.id)
            if item is None:
                item = self._rows[rec.id] = QTreeWidgetItem(self.list)
                item.setData(0, ID_ROLE, rec.id)
                item.setIcon(0, self.ctx.icons.file(FileEntry(os.path.basename(rec.target), rec.target, "", False)))
                self.list.setCurrentItem(item)
            mark, text, colour = rec.result()
            item.setText(0, os.path.basename(rec.target))
            item.setToolTip(0, rec.target)
            item.setText(1, rec.from_text())
            item.setText(2, rec.size_text())
            item.setText(3, f"{mark} {text}")
            item.setForeground(3, QBrush(QColor(pal.get(colour, "#888"))))
        for rid in [r for r in self._rows if r not in alive]:
            row = self._rows.pop(rid)
            self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(row))
        rec = self.current_record()
        running = [r for r in records if r.running]
        self.summary_label.setText(f"{len(running)} archive{'s' if len(running) != 1 else ''} being made"
                                   if running else "Make a zip, 7z or tar archive")
        if rec is None:
            self.bar.setValue(0)
            self.detail.setText("")
            self.cancel_btn.setEnabled(False)
            self.show_btn.setEnabled(False)
            return
        self.bar.setValue(int(rec.progress * 1000))
        self.detail.setText(rec.detail_text())
        self.cancel_btn.setEnabled(rec.running)
        self.show_btn.setEnabled(not rec.running and bool(rec.created))

    def current_record(self):
        item = self.list.currentItem()
        if item is None:
            return None
        rid = item.data(0, ID_ROLE)
        return next((r for r in self.ctx.compress_ui.records if r.id == rid), None)

    def _cancel(self) -> None:
        rec = self.current_record()
        if rec is not None and rec.job is not None:
            rec.job.token.cancel()

    def _show_in_folder(self) -> None:
        rec = self.current_record()
        if rec is not None and rec.created:
            self.ctx.commands.open_location(os.path.dirname(rec.created[0]))
            tab = self.ctx.commands.active_tab()
            if tab is not None:
                tab._select_after_load = list(rec.created)

    def _clear_finished(self) -> None:
        self.ctx.compress_ui.clear_finished()
        self.refresh()


def _speed(rec) -> str:
    elapsed = (rec.ended or time.time()) - rec.started
    if elapsed <= 0.5 or not rec.done_bytes:
        return ""
    speed = rec.done_bytes / elapsed
    text = f"{human_size(speed)}/s"
    if rec.running and rec.total_bytes and speed > 0:
        left = (rec.total_bytes - rec.done_bytes) / speed
        text += f" · {int(left) // 60} min {int(left) % 60:02d} s left" if left >= 60 else f" · {int(left)} s left"
    return text
