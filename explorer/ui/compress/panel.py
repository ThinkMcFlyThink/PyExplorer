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
    │ Now: photos/2024/IMG_0042.JPG                                                │
    │ [██████████████████░░░░░] 3.5 GB of 5.6 GB · 82 MB/s · 1 min 04 s so far, about 40 s left │
    │ [Cancel] [Show in folder]                                                    │
    └──────────────────────────────────────────────────────────────────────────────┘

Formats that need 7-Zip (7z, passwords, split archives) say so when it isn't installed.
"""
from __future__ import annotations

import os
from typing import Dict, List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QSpinBox,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.fileinfo import FileEntry
from ...core.formatting import human_size, plural
from ...core.paths import name_of
from ...core.tasks import CancelToken
from ...services import archives
from ..columns import manage_columns
from ..elided_label import ElidedLabel, PathLabel, WrapLabel
from ..file_rows import file_row
from ..table_rows import chosen_rows
from ..menus import add
from ..system_clipboard import paths_from_mime
from ..utility.hosted import HostedPanel

ID_ROLE = Qt.ItemDataRole.UserRole
FOLDER_ROLE = Qt.ItemDataRole.UserRole + 1
NAMED = 500                                # so many items have their name in the box, the others are counted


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


class CompressPanel(HostedPanel):
    compress_requested = Signal(list, str, object)  # (sources, target, archives.CreateOptions)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, "Make a zip, 7z or tar archive", parent=parent)
        self.sources: List[str] = []
        self._rows: Dict[int, QTreeWidgetItem] = {}
        self._counting = CancelToken()     # a thread is counting what would be packed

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
        self.items.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.items.customContextMenuRequested.connect(self._items_menu)
        form.addWidget(self.items, r, 1, 1, 3)
        side = QVBoxLayout()
        add = QPushButton("Add…", self)
        add.clicked.connect(self._add_dialog)
        remove = QPushButton("Remove", self)
        remove.clicked.connect(lambda: self._remove(self.items.selectedItems()))
        side.addWidget(add)
        side.addWidget(remove)
        side.addStretch(1)
        form.addLayout(side, r, 4)
        r += 1
        self.estimate = ElidedLabel("Drop files and folders here, or use Add…", self, objectName="Dim")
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
        self.warning = WrapLabel("", self)
        form.addWidget(self.warning, r, 1, 1, 3)
        self.go_btn = QPushButton("Compress", self)
        self.go_btn.setDefault(True)
        self.go_btn.clicked.connect(self._go)
        form.addWidget(self.go_btn, r, 4)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        self.split.addWidget(form_box)

        # -- the archives made ---------------------------------------------------------------
        jobs_box = QWidget(self)
        jl = QVBoxLayout(jobs_box)
        jl.setContentsMargins(0, 0, 0, 8)
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setHeaderLabels(["Archive", "From", "Size", "Result"])
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py).
        manage_columns(self.list, self.ctx, "compress", widths={0: 240, 1: 200, 2: 170})
        self.list.currentItemChanged.connect(lambda *_: self.refresh())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._archive_menu)
        jl.addWidget(self.list, 1)
        detail = QHBoxLayout()
        detail.setContentsMargins(12, 0, 12, 0)
        self.bar = QProgressBar(self, minimum=0, maximum=1000, textVisible=False)
        self.bar.setFixedWidth(220)
        self.detail = ElidedLabel("", self, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        self.now = PathLabel("", self, objectName="Dim")
        self.now.setContentsMargins(12, 0, 12, 0)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self._cancel)
        self.show_btn = QPushButton("Show in folder", self)
        self.show_btn.clicked.connect(self._show_in_folder)
        detail.addWidget(self.bar)
        detail.addWidget(self.detail, 1)
        detail.addWidget(self.cancel_btn)
        detail.addWidget(self.show_btn)
        jl.addWidget(self.now)
        jl.addLayout(detail)
        self.split.addWidget(jobs_box)
        self.split.setSizes([360, 220])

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
        self.add_sources(paths)
        if paths:
            self.folder_edit.setText(os.path.dirname(paths[0].rstrip("/\\")))
            self.name_edit.setText(self.ctx.archive_ops.default_archive_name(paths))

    def add_sources(self, paths: List[str]) -> None:
        self.sources = list(dict.fromkeys(self.sources + [path for path in paths if "://" not in path]))
        if self.sources and not self.folder_edit.text():
            self.folder_edit.setText(os.path.dirname(self.sources[0].rstrip("/\\")))
        if self.sources and not self.name_edit.text():
            self.name_edit.setText(self.ctx.archive_ops.default_archive_name(self.sources))
        self._name_items()

    def _name_items(self) -> None:
        self.items.clear()
        for path in self.sources[:NAMED]:
            name = name_of(path)
            is_dir = os.path.isdir(path)
            icon = self.ctx.icons.folder_for(path) if is_dir else self.ctx.icons.file(FileEntry(name, path, "", False))
            item = QListWidgetItem(icon, name, self.items)
            item.setToolTip(path)
            item.setData(ID_ROLE, path)
            item.setData(FOLDER_ROLE, is_dir)
        if len(self.sources) > NAMED:
            QListWidgetItem(f"… and {len(self.sources) - NAMED:,} more", self.items).setFlags(Qt.ItemFlag.NoItemFlags)
        self._options_changed()

    def _remove(self, items: List[QListWidgetItem]) -> None:
        gone = {item.data(ID_ROLE) for item in items}
        self.sources = [path for path in self.sources if path not in gone]
        self._name_items()

    def _items_menu(self, pos) -> None:
        items = [self.items.itemFromIndex(row) for row in chosen_rows(self.items, pos)]
        if items and items[0].data(ID_ROLE):                 # (not "and 1,000 more")
            self.show_menu(self.items.viewport().mapToGlobal(pos),
                           [file_row(item.data(ID_ROLE), item.data(FOLDER_ROLE)) for item in items],
                           lambda menu: add(menu, "Take off the list", lambda: self._remove(items)), keep=True)

    def renamed(self, old: str, new: str) -> None:
        self.sources = [new if path == old else path for path in self.sources]
        self._name_items()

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
        self._counting.cancel()
        if not self.sources:
            self.estimate.setText("Drop files and folders here, or use Add…")
            return
        self._counting = token = CancelToken()
        sources, options = list(self.sources), self.options()

        def work():
            items = archives.gather(sources, options, token)
            return (sum(1 for i in items if not i[2]), sum(1 for i in items if i[2]),
                    sum(i[3] for i in items if not i[2]))

        def done(result) -> None:
            files, folders, size = result
            left_out = " (without what is left out)" if options.exclude or not options.include_hidden else ""
            self.estimate.setText(f"{plural(files, 'file')}, {plural(folders, 'folder')}, {human_size(size)}{left_out}")

        self.estimate.setText("Counting…")
        self.ctx.runner.submit(work, pool="misc", token=token, on_done=done, on_error=lambda exc: self.estimate.setText(str(exc)))

    def _go(self) -> None:
        if not self.sources:
            return
        options = self.options()
        target = self.target()
        if os.path.exists(target):
            from ...services.safe_replace import unique_name
            folder = os.path.dirname(target)
            target = os.path.join(folder, unique_name(self.ctx.vfs.local, folder, os.path.basename(target)))
        self.ctx.settings.set("archives.format", options.fmt)
        self.ctx.settings.set("archives.level", options.level)
        self.compress_requested.emit(list(self.sources), target, options)

    # ==================================================================
    # The archives made (refresh() is called on a timer while one runs)
    # ==================================================================
    def refresh(self) -> None:
        records = self.ctx.compress_ui.records if self.ctx.compress_ui is not None else []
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
        self.summary_label.setText(f"{plural(len(running), 'archive')} being made"
                                   if running else "Make a zip, 7z or tar archive")
        if rec is None:
            self.bar.setValue(0)
            self.detail.setText("")
            self.now.setText("")
            self.cancel_btn.setEnabled(False)
            self.show_btn.setEnabled(False)
            return
        self.bar.setValue(int(rec.progress * 1000))
        self.detail.setText(rec.detail_text())
        self.now.set_path("Now: " if rec.running and rec.current else "", rec.current if rec.running else "")
        self.cancel_btn.setEnabled(rec.running)
        self.show_btn.setEnabled(not rec.running and bool(rec.created))

    def _archive_menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        rec = self.current_record()
        self.show_menu(self.list.viewport().mapToGlobal(pos), [file_row(path) for path in rec.created],
                       (lambda menu: add(menu, "Cancel", self._cancel)) if rec.running else None)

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
                tab.select_when_listed(rec.created)

    def _clear(self) -> None:
        self.ctx.compress_ui.clear_finished()
        self.refresh()
