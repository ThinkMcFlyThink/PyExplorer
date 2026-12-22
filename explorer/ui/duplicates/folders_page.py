"""
The Folders page: the biggest matching folders, one row each (services/duplicates.py).

    Kind | Folder | Copies (and why it stopped climbing) | Similarity | Files | Size | Can free | Checked

A row with three copies or more lists them (A, B, C) under it; a match inside a bigger one is listed
inside it; parents that hold several matches are a "shared folders" row above them. A click on a
row opens it in the Merge page.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton,
                               QSlider, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.formatting import human_size, plural
from ...services import duplicates as dup
from ...services.merging import LETTERS
from ..columns import KEEP_ORDER_ROLE, SORT_ROLE, manage_columns, rows_below
from ..elided_label import ElidedLabel, fit
from ..file_rows import file_row
from ..menus import add
from ..views.cells import PERCENT_ROLE, SELECTED_I, CellDelegate, PercentDelegate, right_columns
from .common import colours, kind_text

MATCH_ROLE = Qt.ItemDataRole.UserRole + 1
MEMBER_ROLE = Qt.ItemDataRole.UserRole + 2
NOTE_ROLE = Qt.ItemDataRole.UserRole + 3
COLUMNS = ["Match", "Folder", "Copies", "Alike", "Files in every copy", "Size", "Merging frees", "Compared by"]
COPIES = 2


class _CopiesDelegate(CellDelegate):
    """The Copies column: the folders, and under them (smaller, dimmed) why the row is where it is."""

    def sizeHint(self, option, index) -> QSize:
        size = super().sizeHint(option, index)
        if index.data(NOTE_ROLE):
            size.setHeight(int(size.height() * 1.9))
        return size

    def paint(self, painter: QPainter, option, index) -> None:
        note = index.data(NOTE_ROLE)
        if not note:
            super().paint(painter, option, index)
            return
        colours, selected = self.colours(), option.state.value & SELECTED_I
        r = option.rect.adjusted(4, 2, -4, -2)
        half = r.height() // 2
        painter.save()
        self.background(painter, option, index)
        self.write(painter, QRect(r.left(), r.top(), r.width(), half), index.data() or "",
                   colours.select_fg if selected else colours.fg, self.face(), elide=Qt.TextElideMode.ElideMiddle)
        self.write(painter, QRect(r.left(), r.top() + half, r.width(), r.height() - half), note,
                   colours.select_fg if selected else colours.dim, self.face(scale=0.9))
        painter.restore()


def note_for(m: dup.FolderMatch) -> str:
    """Why a row is where it is, in words."""
    parts = []
    if m.folded:
        parts.append(f"Includes {plural(m.folded, 'smaller matching folder')} inside it")
    note = m.note or ""
    if note.startswith("parents:"):
        pct = float(note.split(":")[1]) * 100
        parts.append(f"Not matched further up: the parent folders are only {pct:.0f} % alike")
    elif note == "place":
        if m.kind != "shared":
            parts.append("This is one of the places you chose to look in")
    elif note == "same":
        parts.append("Both copies are in the same folder")
    elif note == "inside":
        parts.append("One copy is inside the other: nothing to merge. Right-click → Remove the nested copy")
    elif note.startswith("also:"):
        _a, count, name = note.split(":", 2)
        parts.append(f"{count} of these copies are also part of the “{name}” match; the others aren't, so this is "
                     "listed separately")
    elif note.startswith("shared:"):
        _s, kids, folders, *partly = note.split(":")
        more = f", and {partly[0]} more partly match" if partly else ""
        parts.append(f"The parent folders are only {m.similarity * 100:.0f} % alike, but {kids} of their {folders} "
                     f"folders match{more} (listed below). Click to merge the parent folders")
    return " · ".join(parts)


def copies_text(m: dup.FolderMatch) -> str:
    if m.kind == "contained" and len(m.members) == 2:
        small, big = sorted(m.members, key=lambda n: n.size)
        return f"Everything in {small.path} is also in {big.path}"
    if m.kind == "inside":
        return f"{m.members[1].path} is a copy of the rest of {m.members[0].path}"
    return " · ".join(m.paths)


def checked_text(m: dup.FolderMatch) -> str:
    return {"content": "✓ Checksums", "differs": "Checksums differ"}.get(m.checked, "Name and size")


class FoldersPage(QWidget):
    open_match = Signal(object)              # a FolderMatch (click)
    verify = Signal(object)                  # a FolderMatch, or None for all
    remove_inner = Signal(object)            # a FolderMatch of kind "inside"
    options_changed = Signal()

    def __init__(self, tab) -> None:
        super().__init__(tab.pages)
        self.tab = tab
        self.ctx = ctx = tab.ctx
        s = ctx.settings
        self.result: Optional[dup.FolderResult] = None
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # -- options -------------------------------------------------------------------------
        opts = QWidget(self, objectName="DupOptions")
        ov = QVBoxLayout(opts)
        ov.setContentsMargins(12, 6, 12, 6)
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("Compare files by", opts, objectName="Dim"))
        self.by_name = QRadioButton("name and size (fast)", opts)
        self.by_content = QRadioButton("content (slower: reads the files; finds renamed ones)", opts)
        (self.by_content if s.get("duplicates.match", "name") == "content" else self.by_name).setChecked(True)
        row1.addWidget(self.by_name)
        row1.addWidget(self.by_content)
        row1.addSpacing(18)
        self.similar = self._slider(opts, row1, "Folders match when at least", "duplicates.similar", 80)
        self.similar.setToolTip("How much of two folders' data (by size) must be identical for them to count as "
                                "copies of each other")
        row1.addSpacing(18)
        self.climb = self._slider(opts, row1, "Match the parent folders instead when they are", "duplicates.climb", 90)
        self.climb.setToolTip("When two matching folders' parent folders are this alike too, the parents are listed "
                              "instead (the biggest match), with the smaller matches included")
        row1.addStretch(1)
        ov.addLayout(row1)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("Leave out these files when comparing", opts, objectName="Dim"))
        self.ignore = QLineEdit("; ".join(s.get("duplicates.ignore", list(dup.DEFAULT_IGNORE))), opts)
        self.ignore.setToolTip("File names that don't count when comparing folders (the Ignore list), separated by ; "
                               "- wildcards allowed: ._*")
        self.ignore.setMinimumWidth(260)
        row2.addWidget(self.ignore, 2)
        row2.addWidget(QLabel("and files smaller than", opts, objectName="Dim"))
        self.under = QSpinBox(opts, suffix=" KB", minimum=0, maximum=1024 * 1024)
        self.under.setValue(int(s.get("duplicates.ignore_under_kb", 4)))
        row2.addWidget(self.under)
        row2.addSpacing(12)
        row2.addWidget(QLabel("Only folders larger than", opts, objectName="Dim"))
        self.min_folder = QSpinBox(opts, suffix=" MB", minimum=0, maximum=1024 * 1024)
        self.min_folder.setValue(int(s.get("duplicates.min_folder_mb", 1)))
        row2.addWidget(self.min_folder)
        row2.addSpacing(12)
        self.group_parents = QCheckBox("Group matches whose parent folders partly match", opts)
        self.group_parents.setChecked(bool(s.get("duplicates.group_parents", True)))
        row2.addWidget(self.group_parents)
        row2.addStretch(1)
        ov.addLayout(row2)
        body.addWidget(opts)

        # -- summary -----------------------------------------------------------------------------
        summary = QWidget(self, objectName="DupSummary")
        srow = QHBoxLayout(summary)
        srow.setContentsMargins(12, 4, 12, 4)
        self.summary = ElidedLabel("", summary, mode=Qt.TextElideMode.ElideRight)
        self.hint = ElidedLabel("Each row is the largest matching folder found. Click a row to compare its copies and "
                                "merge them.", summary, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        self.verify_btn = QPushButton("Verify with checksums", summary)
        self.verify_btn.setToolTip("Read the files that name and size say are identical, and compare their "
                                   "checksums (every row)")
        self.verify_btn.clicked.connect(lambda: self.verify.emit(None))
        srow.addWidget(self.summary, 1)
        srow.addSpacing(12)
        srow.addWidget(self.hint, 1)
        srow.addWidget(self.verify_btn)
        body.addWidget(summary)

        # -- the list --------------------------------------------------------------------------------
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("DuplicateFolders")
        self.tree.setHeaderLabels(COLUMNS)
        right_columns(self.tree.headerItem(), (4, 5, 6))
        self.tree.setUniformRowHeights(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setItemDelegateForColumn(COPIES, _CopiesDelegate(self.tree, ctx))
        self.tree.setItemDelegateForColumn(3, PercentDelegate(self.tree, ctx))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemActivated.connect(lambda item, _c: self._open(item))
        self.columns = manage_columns(self.tree, ctx, "duplicates.folders", fixed=2,
                                      widths={0: 205, 1: 150, 2: 420, 3: 110, 4: 145, 5: 80, 6: 110, 7: 120}, stretch=COPIES)
        body.addWidget(self.tree, 1)

        self._changed = QTimer(self, singleShot=True, interval=350, timeout=self._save_options)
        for w in (self.by_name, self.by_content, self.group_parents):
            w.toggled.connect(lambda *_: self._changed.start())
        for w in (self.similar, self.climb):
            w.valueChanged.connect(lambda *_: self._changed.start())
        for w in (self.under, self.min_folder):
            w.valueChanged.connect(lambda *_: self._changed.start())
        self.ignore.editingFinished.connect(self._changed.start)

    def _slider(self, parent, row, text: str, key: str, default: int) -> QSlider:
        row.addWidget(QLabel(text, parent, objectName="Dim"))
        slider = QSlider(Qt.Orientation.Horizontal, parent, minimum=50, maximum=100)
        slider.setFixedWidth(110)
        slider.setValue(int(self.ctx.settings.get(key, default)))
        label = QLabel(f"{slider.value()} % alike", parent)
        label.setMinimumWidth(70)
        slider.valueChanged.connect(lambda v: label.setText(f"{v} % alike"))
        row.addWidget(slider)
        row.addWidget(label)
        return slider

    # -- options ---------------------------------------------------------------------------------
    def options(self) -> dup.FolderOptions:
        s = self.ctx.settings
        return dup.FolderOptions(similar=s.get("duplicates.similar", 80) / 100, climb=s.get("duplicates.climb", 90) / 100,
                                 ignore=list(s.get("duplicates.ignore", list(dup.DEFAULT_IGNORE))),
                                 ignore_under=int(s.get("duplicates.ignore_under_kb", 4)) * 1024,
                                 min_folder=int(s.get("duplicates.min_folder_mb", 1)) * 1024 * 1024,
                                 group_parents=bool(s.get("duplicates.group_parents", True)))

    def _save_options(self) -> None:
        s = self.ctx.settings
        s.set("duplicates.match", "content" if self.by_content.isChecked() else "name")
        s.set("duplicates.similar", self.similar.value())
        s.set("duplicates.climb", self.climb.value())
        s.set("duplicates.ignore", [p.strip() for p in self.ignore.text().split(";") if p.strip()])
        s.set("duplicates.ignore_under_kb", self.under.value())
        s.set("duplicates.min_folder_mb", self.min_folder.value())
        s.set("duplicates.group_parents", self.group_parents.isChecked())
        self.options_changed.emit()

    # -- the list ------------------------------------------------------------------------------------
    def show_result(self, result: Optional[dup.FolderResult]) -> None:
        self.result = result
        self.tree.clear()
        if result is None:
            self.summary.setText("")
            return
        pal = colours(self.ctx.theme.palette)
        for m in result.matches:
            self._add(None, m, pal)
        self.tree.expandToDepth(0)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            m = item.data(0, MATCH_ROLE)
            if m is not None and m.kind != "shared" and len(m.members) <= 2:
                item.setExpanded(bool(m.children))
        n = len(result.matches)
        more = f" (including {result.folded:,} smaller matches inside them)" if result.folded else ""
        self.summary.setText(f"{plural(n, 'matching folder')}{more} · merging could free "
                             f"{human_size(result.can_free)}" if n else "No folders are alike enough to match")
        names = [m for m in result.walk() if m.kind != "shared" and m.checked == "name"]
        self.verify_btn.setEnabled(bool(names))

    def _add(self, parent: Optional[QTreeWidgetItem], m: dup.FolderMatch, pal) -> QTreeWidgetItem:
        values = [kind_text(m.kind, len(m.members), m.ignored), m.name, copies_text(m), "",
                  f"{m.files_all:,} of {m.files_any:,}", human_size(m.size),
                  human_size(m.can_free) if m.can_free else "", checked_text(m) if m.kind != "shared" else ""]
        item = QTreeWidgetItem(parent or self.tree, values)
        item.setData(0, MATCH_ROLE, m)
        item.setData(COPIES, NOTE_ROLE, note_for(m))
        item.setData(3, PERCENT_ROLE, m.similarity)
        item.setData(3, SORT_ROLE, m.similarity)                        # (sorting: by value)
        item.setData(5, SORT_ROLE, m.size)
        item.setData(6, SORT_ROLE, m.can_free or None)
        item.setToolTip(COPIES, "\n".join(m.paths))
        warm = m.kind in ("similar", "inside")
        item.setForeground(0, QColor(pal["warn"] if warm else pal["accent"]))
        bold = QFont(self.tree.font())
        bold.setBold(True)
        item.setFont(1, bold)
        right_columns(item, (4, 5, 6))
        if m.checked == "content":
            item.setForeground(7, QColor(pal["accent"]))
        if len(m.members) > 2 and m.kind != "shared":
            item.setData(0, KEEP_ORDER_ROLE, True)                       # (the copies stay A, B, C, in order)
            for i, node in enumerate(m.members):
                kid = QTreeWidgetItem(item, ["", LETTERS[i], node.path, "", f"{node.files:,}", human_size(node.size),
                                             "", "suggested to keep" if i == m.suggested else ""])
                kid.setData(0, MATCH_ROLE, m)
                kid.setData(0, MEMBER_ROLE, i)
                kid.setData(3, PERCENT_ROLE, m.coverage[i] if i < len(m.coverage) else 0.0)
                kid.setData(3, SORT_ROLE, m.coverage[i] if i < len(m.coverage) else 0.0)
                kid.setData(1, SORT_ROLE, i)                            # (copies stay A, B, C by name)
                kid.setToolTip(3, "How much of all the copies' data this copy has")
                right_columns(kid, (4, 5))
        for child in m.children:
            self._add(item, child, pal)
        return item

    def _clicked(self, item: QTreeWidgetItem, column: int) -> None:
        index = self.tree.indexFromItem(item, 0)
        pos = self.tree.viewport().mapFromGlobal(QCursor.pos())
        if pos.x() < self.tree.visualRect(index).left():
            return                                           # (the expand arrow)
        self._open(item)

    def _open(self, item: Optional[QTreeWidgetItem]) -> None:
        m = item.data(0, MATCH_ROLE) if item is not None else None
        if m is not None:
            self.open_match.emit(m)

    def _menu(self, pos: QPoint) -> None:
        """Of one copy (A, B, C...), or of all the copies in the row: together they are all there is of what is in them, so
        then nothing in the menu takes them away."""
        item = self.tree.itemAt(pos)
        m = item.data(0, MATCH_ROLE) if item is not None else None
        if m is None:
            return
        number = item.data(0, MEMBER_ROLE)

        def own(menu) -> None:
            add(menu, "Merge the parent folders…" if m.kind == "shared" else "Compare and merge…",
                lambda: self.open_match.emit(m), self.ctx.icons.symbol("duplicates"))
            if m.kind == "inside":
                add(menu, "Remove the nested copy…", lambda: self.remove_inner.emit(m))
            if m.kind != "shared" and m.checked == "name":
                add(menu, "Verify with checksums", lambda: self.verify.emit(m), self.ctx.icons.symbol("checksum"))
            if number is None:
                opening = menu.addMenu("Open one of them")
                for letter, path in zip(LETTERS, m.paths):
                    add(opening, fit(opening.fontMetrics(), f"{letter}  {path}", 600).replace("&", "&&"),
                        lambda p=path: self.tab.navigate(p), self.ctx.icons.folder_for(path))
        self.tab.show_menu(self.tree.viewport().mapToGlobal(pos), [
            file_row(node.path, True, node.size) for i, node in enumerate(m.members) if number in (None, i)], own, number is None)

    def select_match(self, m: dup.FolderMatch) -> None:
        hit = next((row for row in rows_below(self.tree.invisibleRootItem())
                    if row.data(0, MATCH_ROLE) is m and row.data(0, MEMBER_ROLE) is None), None)
        if hit is not None:
            self.tree.setCurrentItem(hit)
            self.tree.scrollToItem(hit)

    def duplicate_folders(self) -> list:
        """Every copy in the list (Files skips what is inside them)."""
        if self.result is None:
            return []
        out = []
        for m in self.result.walk():
            if m.kind == "shared":
                continue
            out.extend(m.paths if m.kind != "inside" else [m.members[1].path])
        return sorted(set(out))

