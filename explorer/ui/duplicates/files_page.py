"""
The Files page: duplicate files, found in three passes (services/duplicates.find_duplicate_files).

    options · progress of the three passes · what to tick · the groups · the selected file · actions

Every group keeps at least one copy unticked. The actions (to the trash, move, hard links) are
worked out but not carried out while changes are switched off (a test build); Export list works.
"""
from __future__ import annotations

import csv
from typing import Dict, List, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImageReader, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QProgressBar, QPushButton, QSpinBox, QSplitter,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.fileinfo import EXT_CATEGORY, FileEntry, ext_of
from ...core.formatting import human_size, plural
from ...services import duplicates as dup
from ...services.hashing import FASTEST_NAME
from ..columns import SORT_ROLE, manage_columns
from ..elided_label import ElidedLabel, path_columns, reserve
from .common import colours, guarded, long_date

GROUP_ROLE = Qt.ItemDataRole.UserRole + 1
COPY_ROLE = Qt.ItemDataRole.UserRole + 2
SHOWN_GROUPS = 5000                      # groups listed (biggest saving first)
PICTURE = QSize(260, 200)                # the preview of the selected file, at most
COLUMNS = ["Name", "Folder", "Size", "Modified", "Note"]


class FilesPage(QWidget):
    start = Signal()                     # "Find duplicate files" (again)
    pause = Signal(bool)
    stop = Signal()

    def __init__(self, tab) -> None:
        super().__init__(tab)
        self.tab = tab
        self.ctx = ctx = tab.ctx
        s = ctx.settings
        self.result: Optional[dup.FilesResult] = None
        self._filling = False
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # -- options -----------------------------------------------------------------------------
        opts = QWidget(self)
        orow = QHBoxLayout(opts)
        orow.setContentsMargins(12, 6, 12, 6)
        orow.setSpacing(8)
        orow.addWidget(QLabel("Only files larger than", opts, objectName="Dim"))
        self.min_size = QSpinBox(opts, suffix=" MB", minimum=0, maximum=1024 * 1024)
        self.min_size.setValue(int(s.get("duplicates.files_min_mb", 1)))
        orow.addWidget(self.min_size)
        orow.addWidget(QLabel("File types", opts, objectName="Dim"))
        self.kind = QComboBox(opts)
        for key, label in dup.TYPE_CHOICES:
            self.kind.addItem(label, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(s.get("duplicates.files_kind", "all"))))
        orow.addWidget(self.kind)
        self.skip_folders = QCheckBox("Skip files in the matching folders", opts)
        self.skip_folders.setToolTip("Leave out files inside the folders listed on the Folders tab: merging those "
                                     "deals with them, so nothing is counted twice")
        self.skip_folders.setChecked(bool(s.get("duplicates.files_skip_folders", True)))
        self.skip_cloud = QCheckBox("Skip cloud-only files (checking would download them)", opts)
        self.skip_cloud.setChecked(bool(s.get("duplicates.files_skip_cloud", True)))
        self.links = QCheckBox("Don't count hard links as duplicates", opts)
        self.links.setToolTip("Hard links are one file with two names: removing one frees no space")
        self.links.setChecked(not s.get("duplicates.files_links", False))
        self.hidden = QCheckBox("Include hidden and system files", opts)
        self.hidden.setChecked(bool(s.get("duplicates.files_hidden", False)))
        for w in (self.skip_folders, self.skip_cloud, self.links, self.hidden):
            orow.addWidget(w)
        orow.addStretch(1)
        self.find_btn = QPushButton("Search again", opts)
        self.find_btn.setToolTip("Look for duplicate files again, with these options")
        self.find_btn.clicked.connect(self._find)
        orow.addWidget(self.find_btn)
        body.addWidget(opts)

        # -- the three passes ----------------------------------------------------------------------
        strip = QFrame(self, objectName="DupProgress")
        prow = QHBoxLayout(strip)
        prow.setContentsMargins(12, 6, 12, 6)
        prow.setSpacing(14)
        self.stage_labels = [ElidedLabel("", strip, mode=Qt.TextElideMode.ElideRight) for _ in range(3)]
        for label, share in zip(self.stage_labels, (5, 4, 5)):
            prow.addWidget(label, share)
        self.bar = QProgressBar(strip, textVisible=False, minimum=0, maximum=1000)
        self.bar.setFixedWidth(160)
        prow.addWidget(self.bar)
        self.eta = ElidedLabel("", strip, objectName="Dim")
        prow.addWidget(self.eta, 4)
        self.pause_btn = QPushButton("Pause", strip)
        reserve(self.pause_btn, "Pause", "Resume")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._paused)
        self.stop_btn = QPushButton("Stop", strip)
        self.stop_btn.clicked.connect(self.stop.emit)
        prow.addWidget(self.pause_btn)
        prow.addWidget(self.stop_btn)
        body.addWidget(strip)
        self.strip = strip

        # -- summary and ticks ------------------------------------------------------------------------
        trow = QHBoxLayout()
        trow.setContentsMargins(12, 4, 12, 4)
        self.summary = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
        trow.addWidget(self.summary, 3)
        trow.addWidget(QLabel("In each group, keep the", self, objectName="Dim"))
        self.keep = QComboBox(self)
        for key, label in dup.KEEP_RULES:
            self.keep.addItem(label, key)
        self.keep.setCurrentIndex(max(0, self.keep.findData(s.get("duplicates.keep", "oldest"))))
        self.keep.activated.connect(lambda *_: self._apply_rule())
        trow.addWidget(self.keep)
        trow.addWidget(QLabel("and tick the rest", self, objectName="Dim"))
        trow.addSpacing(16)
        trow.addWidget(QLabel("Always keep copies in", self, objectName="Dim"))
        self.keep_in = ElidedLabel("", self)
        trow.addWidget(self.keep_in, 2)
        add = QPushButton("Add folder…", self)
        add.clicked.connect(self._add_keep_folder)
        clear = QPushButton("Clear", self)
        clear.clicked.connect(lambda: self._set_keep_in([]))
        none = QPushButton("Untick all", self)
        none.clicked.connect(self._tick_none)
        for w in (add, clear, none):
            trow.addWidget(w)
        body.addLayout(trow)
        self._show_keep_in()

        # -- the groups and the selected file -----------------------------------------------------------
        split = QSplitter(Qt.Orientation.Horizontal, self)
        split.setChildrenCollapsible(False)
        self.tree = QTreeWidget(split)
        self.tree.setObjectName("DuplicateFiles")
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.currentItemChanged.connect(lambda item, _p: self._preview(item))
        self.tree.itemDoubleClicked.connect(self._open_item)
        manage_columns(self.tree, ctx, "duplicates.files", widths={0: 280, 1: 360, 2: 80, 3: 140}, stretch=1)
        path_columns(self.tree, (1,))
        side = QWidget(split)
        side.setMinimumWidth(PICTURE.width() + 28)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 10, 12, 10)
        self.picture = QLabel(side)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setFixedHeight(PICTURE.height())         # (whatever its shape: what is below stays put)
        sv.addWidget(self.picture)
        self.preview_name = ElidedLabel("", side)
        bold = QFont(self.preview_name.font())
        bold.setBold(True)
        self.preview_name.setFont(bold)
        sv.addWidget(self.preview_name)
        form = QFormLayout()
        self.preview_rows: Dict[str, ElidedLabel] = {}
        for key in ("Size", "Modified", "Identical", "Copies", "Kept"):
            label = ElidedLabel("", side)
            form.addRow(QLabel(key, side, objectName="Dim"), label)
            self.preview_rows[key] = label
        sv.addLayout(form)
        brow = QHBoxLayout()
        self.open_btn = QPushButton("Open", side)
        self.open_btn.clicked.connect(lambda: self._open_item(self.tree.currentItem()))
        self.show_btn = QPushButton("Show in folder", side)
        self.show_btn.clicked.connect(self._show_in_folder)
        self.keep_btn = QPushButton("Keep this one", side)
        self.keep_btn.clicked.connect(self._keep_this)
        for w in (self.open_btn, self.show_btn, self.keep_btn):
            brow.addWidget(w)
        sv.addLayout(brow)
        sv.addStretch(1)
        split.addWidget(self.tree)
        split.addWidget(side)
        split.setSizes([900, 300])
        body.addWidget(split, 1)

        # -- actions ------------------------------------------------------------------------------------
        arow = QHBoxLayout()
        arow.setContentsMargins(12, 8, 12, 8)
        self.trash_btn = QPushButton("Move ticked to trash", self)
        self.trash_btn.setDefault(False)
        self.trash_btn.clicked.connect(self._trash)
        self.move_btn = QPushButton("Move ticked files to…", self)
        self.move_btn.clicked.connect(self._move)
        self.link_btn = QPushButton("Replace ticked files with hard links", self)
        self.link_btn.clicked.connect(self._link)
        self.export_btn = QPushButton("Export list…", self)
        self.export_btn.clicked.connect(self._export)
        for w in (self.trash_btn, self.move_btn, self.link_btn, self.export_btn):
            arow.addWidget(w)
        arow.addStretch(1)
        note = "Every group keeps at least one copy unticked." + ("" if dup.CHANGES_ENABLED else
                                                                  "  Test build: these buttons change nothing.")
        arow.addWidget(QLabel(note, self, objectName="Dim"))
        body.addLayout(arow)
        self.set_running(False)
        self._update_actions()

    # -- options -------------------------------------------------------------------------------------
    def options(self, skip_below: List[str]) -> dup.FileOptions:
        s = self.ctx.settings
        return dup.FileOptions(min_size=max(1, int(s.get("duplicates.files_min_mb", 1)) * 1024 * 1024)
                               if s.get("duplicates.files_min_mb", 1) else 1,
                               kind=s.get("duplicates.files_kind", "all"),
                               ignore=list(s.get("duplicates.ignore", list(dup.DEFAULT_IGNORE))),
                               skip_below=skip_below if s.get("duplicates.files_skip_folders", True) else (),
                               skip_cloud=bool(s.get("duplicates.files_skip_cloud", True)),
                               links_count=bool(s.get("duplicates.files_links", False)),
                               hidden=bool(s.get("duplicates.files_hidden", False)))

    def _find(self) -> None:
        s = self.ctx.settings
        s.set("duplicates.files_min_mb", self.min_size.value())
        s.set("duplicates.files_kind", self.kind.currentData())
        s.set("duplicates.files_skip_folders", self.skip_folders.isChecked())
        s.set("duplicates.files_skip_cloud", self.skip_cloud.isChecked())
        s.set("duplicates.files_links", not self.links.isChecked())
        s.set("duplicates.files_hidden", self.hidden.isChecked())
        self.start.emit()

    def set_skip_count(self, n: int) -> None:
        self.skip_folders.setText(f"Skip files in the {plural(n, 'matching folder')}")

    # -- progress ----------------------------------------------------------------------------------------
    def set_running(self, running: bool) -> None:
        self.pause_btn.setVisible(running)
        self.stop_btn.setVisible(running)
        self.bar.setVisible(running)
        self.find_btn.setEnabled(not running)
        if not running:
            self.pause_btn.setChecked(False)

    def _paused(self, on: bool) -> None:
        self.pause_btn.setText("Resume" if on else "Pause")
        self.pause.emit(on)

    def show_progress(self, p: dup.FilesProgress) -> None:
        pal = colours(self.ctx.theme.palette)
        done, now = pal["accent"], pal["fg"]

        def mark(i: int, text: str, state: str) -> None:
            label = self.stage_labels[i]
            label.setText(("✓ " if state == "done" else "") + text)
            colour = done if state == "done" else now if state == "now" else pal["fg_dim"]
            label.setStyleSheet(f"color: {colour}; font-weight: {'600' if state != 'later' else '400'}")

        st = p.stage
        mark(0, f"Step 1, same size: {p.files:,} files → {p.candidates:,}" if st > 1 else "Step 1, same size",
             "done" if st > 1 else "now")
        mark(1, f"Step 2, same start and end: → {p.after_part:,}" if st > 2 else "Step 2, same start and end",
             "done" if st > 2 else "now" if st == 2 else "later")
        mark(2, "Step 3, same checksum" + (f": {human_size(p.full_read)} of {human_size(p.full_total)} read"
                                           if st >= 3 else ""),
             "done" if st > 3 else "now" if st == 3 else "later")
        if st == 3 and p.full_total:
            self.bar.setValue(int(1000 * p.full_read / p.full_total))
        elif st == 2 and p.candidates:
            self.bar.setValue(0)
        extra = []
        if p.skipped_cloud:
            extra.append(f"{p.skipped_cloud:,} cloud-only files skipped")
        if p.links:
            extra.append(f"{p.links:,} hard links")
        self.eta.set_path(" · ".join(extra) + (" · " if extra and p.current else ""), p.current)

    # -- the groups --------------------------------------------------------------------------------------
    def show_result(self, result: Optional[dup.FilesResult]) -> None:
        self.result = result
        self._filling = True
        self.tree.clear()
        if result is None:
            self.summary.setText("")
            self._filling = False
            return
        pal = colours(self.ctx.theme.palette)
        bold = QFont(self.tree.font())
        bold.setBold(True)
        for g in result.groups[:SHOWN_GROUPS]:
            real = len([c for c in g.copies if not c.link_of])
            head = QTreeWidgetItem(self.tree, [f"{g.copies[0].name} · {real} copies", f"{human_size(g.wasted)} can be freed",
                                               human_size(g.size), "", "✓ Content"])
            head.setData(0, GROUP_ROLE, g)
            head.setData(1, SORT_ROLE, g.wasted)                        # (a group: by what it frees)
            head.setData(2, SORT_ROLE, g.size)
            head.setData(3, SORT_ROLE, max(c.mtime for c in g.copies))
            head.setFirstColumnSpanned(False)
            for col in range(len(COLUMNS)):
                head.setFont(col, bold)
            head.setForeground(4, QColor(pal["accent"]))
            head.setTextAlignment(2, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            for c in g.copies:
                kid = QTreeWidgetItem(head, [c.name, c.folder, human_size(c.size), long_date(c.mtime),
                                             "hard link (the same file)" if c.link_of else
                                             ("different name" if c.name != g.copies[0].name else "")])
                kid.setData(0, COPY_ROLE, c)
                kid.setData(0, GROUP_ROLE, g)
                kid.setData(2, SORT_ROLE, c.size)                       # (sorting: by value, not by text)
                kid.setData(3, SORT_ROLE, c.mtime)
                kid.setTextAlignment(2, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                kid.setIcon(0, self.ctx.icons.file(FileEntry(c.name, c.path, "", False, c.size)))
                if c.link_of:
                    kid.setFlags(kid.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                    for col in range(len(COLUMNS)):
                        kid.setForeground(col, QColor(pal["fg_dim"]))
                else:
                    kid.setFlags(kid.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    kid.setCheckState(0, Qt.CheckState.Unchecked)
            head.setExpanded(True)
        self._filling = False
        self._apply_rule()
        if self.tree.topLevelItemCount():
            first = self.tree.topLevelItem(0)
            self.tree.setCurrentItem(first.child(0) if first.childCount() else first)

    def _copies(self, head: QTreeWidgetItem) -> List[QTreeWidgetItem]:
        return [head.child(i) for i in range(head.childCount()) if not head.child(i).data(0, COPY_ROLE).link_of]

    def _apply_rule(self) -> None:
        """Tick every copy but the one the rule keeps (a copy in an "always keep" folder first)."""
        rule = self.keep.currentData()
        self.ctx.settings.set("duplicates.keep", rule)
        prefer = list(self.ctx.settings.get("duplicates.keep_in", []))
        self._filling = True
        for i in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(i)
            g = head.data(0, GROUP_ROLE)
            keep = dup.keep_one(g, rule, prefer)
            for kid in self._copies(head):
                kid.setCheckState(0, Qt.CheckState.Unchecked if kid.data(0, COPY_ROLE) is keep else Qt.CheckState.Checked)
        self._filling = False
        self._mark_kept()
        self._update_actions()

    def _tick_none(self) -> None:
        self._filling = True
        for i in range(self.tree.topLevelItemCount()):
            for kid in self._copies(self.tree.topLevelItem(i)):
                kid.setCheckState(0, Qt.CheckState.Unchecked)
        self._filling = False
        self._mark_kept()
        self._update_actions()

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._filling or column != 0 or item.data(0, COPY_ROLE) is None:
            return
        head = item.parent()
        copies = self._copies(head)
        if all(k.checkState(0) == Qt.CheckState.Checked for k in copies):
            self._filling = True
            item.setCheckState(0, Qt.CheckState.Unchecked)       # every group keeps at least one copy
            self._filling = False
            self.tab.status("Every group keeps at least one copy")
        self._mark_kept()
        self._update_actions()

    def _mark_kept(self) -> None:
        pal = colours(self.ctx.theme.palette)
        self._filling = True
        for i in range(self.tree.topLevelItemCount()):
            for kid in self._copies(self.tree.topLevelItem(i)):
                kept = kid.checkState(0) != Qt.CheckState.Checked
                c = kid.data(0, COPY_ROLE)
                g = kid.data(0, GROUP_ROLE)
                other = "different name" if c.name != g.copies[0].name else ""
                kid.setText(4, "Keep" if kept else other)
                kid.setForeground(4, QColor(pal["accent"] if kept else pal["fg_dim"]))
        self._filling = False

    def ticked(self) -> List[dup.FileCopy]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            for kid in self._copies(self.tree.topLevelItem(i)):
                if kid.checkState(0) == Qt.CheckState.Checked:
                    out.append(kid.data(0, COPY_ROLE))
        return out

    def _update_actions(self) -> None:
        ticked = self.ticked()
        size = sum(c.size for c in ticked)
        self.trash_btn.setText(f"Move {len(ticked):,} ticked to trash ({human_size(size)})" if ticked
                               else "Move ticked to trash")
        for b in (self.trash_btn, self.move_btn, self.link_btn):
            b.setEnabled(bool(ticked))
        self.export_btn.setEnabled(self.result is not None and bool(self.result.groups))
        r = self.result
        if r is not None:
            shown = "" if len(r.groups) <= SHOWN_GROUPS else f" (the {SHOWN_GROUPS:,} biggest shown)"
            groups = plural(len(r.groups), "group")
            self.summary.setText(f"{groups}{shown} · {r.extra_copies:,} extra cop{'ies' if r.extra_copies != 1 else 'y'} · "
                                 f"{human_size(r.wasted)} could be freed · ticked {len(ticked):,} ({human_size(size)})")

    # -- always keep copies in ------------------------------------------------------------------------------
    def _show_keep_in(self) -> None:
        folders = list(self.ctx.settings.get("duplicates.keep_in", []))
        self.keep_in.setText(" · ".join(folders) if folders else "(no folder)")

    def _set_keep_in(self, folders: List[str]) -> None:
        self.ctx.settings.set("duplicates.keep_in", folders)
        self._show_keep_in()
        self._apply_rule()

    def _add_keep_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Always keep the copies in")
        if folder:
            folders = list(self.ctx.settings.get("duplicates.keep_in", []))
            if folder not in folders:
                folders.append(folder)
            self._set_keep_in(folders)

    # -- the selected file --------------------------------------------------------------------------------------
    def _preview(self, item: Optional[QTreeWidgetItem]) -> None:
        c = item.data(0, COPY_ROLE) if item is not None else None
        g = item.data(0, GROUP_ROLE) if item is not None else None
        if c is None and g is not None:
            c = g.copies[0]
        for w in (self.open_btn, self.show_btn, self.keep_btn):
            w.setEnabled(c is not None)
        if c is None:
            self.picture.clear()
            self.preview_name.setText("")
            for label in self.preview_rows.values():
                label.setText("")
            return
        self.preview_name.setText(c.name)
        if EXT_CATEGORY.get(ext_of(c.name)) == "image":
            reader = QImageReader(c.path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(PICTURE, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            self.picture.setPixmap(QPixmap.fromImage(image) if not image.isNull() else QPixmap())
        else:
            self.picture.setPixmap(self.ctx.icons.file(FileEntry(c.name, c.path, "", False, c.size)).pixmap(64, 64))
        real = [k for k in g.copies if not k.link_of]
        kept = [k for k in real if k not in self.ticked()]
        self.preview_rows["Size"].setText(human_size(c.size))
        self.preview_rows["Modified"].setText(long_date(c.mtime))
        self.preview_rows["Identical"].setText(f"✓ all {len(real)} copies ({FASTEST_NAME} checksum)")
        self.preview_rows["Copies"].setText(f"{len(real)} (+{len(g.copies) - len(real)} hard links)"
                                            if len(g.copies) > len(real) else str(len(real)))
        self.preview_rows["Kept"].set_path("", kept[0].folder if kept else "-", f" (+{len(kept) - 1} more)" if kept[1:] else "")
        self.preview_rows["Kept"].setToolTip("\n".join(k.folder for k in kept))

    def _open_item(self, item, _col=0) -> None:
        c = item.data(0, COPY_ROLE) if item is not None else None
        if c is not None:
            self.ctx.commands.open_file(c.path)

    def _show_in_folder(self) -> None:
        item = self.tree.currentItem()
        c = item.data(0, COPY_ROLE) if item is not None else None
        if c is not None:
            self.tab.navigate(c.folder, select=[c.path])

    def _keep_this(self) -> None:
        item = self.tree.currentItem()
        c = item.data(0, COPY_ROLE) if item is not None else None
        if c is None or c.link_of:
            return
        head = item.parent()
        self._filling = True
        for kid in self._copies(head):
            kid.setCheckState(0, Qt.CheckState.Unchecked if kid is item else Qt.CheckState.Checked)
        self._filling = False
        self._mark_kept()
        self._update_actions()
        self._preview(item)

    # -- actions (switched off in the test build) -----------------------------------------------------------------
    def _trash(self) -> None:
        ticked = self.ticked()
        what = (f"Move {plural(len(ticked), 'duplicate file')} "
                f"({human_size(sum(c.size for c in ticked))}) to the trash, keeping one copy of each:\n\n" +
                "\n".join(c.path for c in ticked[:12]) + ("\n…" if len(ticked) > 12 else ""))
        guarded(self, "Move to trash", what,
                lambda: self.tab.run_plan("trash", plural(len(ticked), "duplicate file"), [ticked[0].folder],
                                          lambda old: dup.trash_work(old, ticked)))

    def _move(self) -> None:
        ticked = self.ticked()
        folder = QFileDialog.getExistingDirectory(self, "Move the ticked files to")
        if not folder:
            return
        guarded(self, "Move", f"Move {len(ticked):,} duplicate files into {folder}.",
                lambda: self.tab.move_files([c.path for c in ticked], folder))

    def _link(self) -> None:
        pairs = []
        for i in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(i)
            copies = self._copies(head)
            kept = next((k.data(0, COPY_ROLE) for k in copies if k.checkState(0) != Qt.CheckState.Checked), None)
            for k in copies:
                if k.checkState(0) == Qt.CheckState.Checked and kept is not None:
                    pairs.append((kept.path, k.data(0, COPY_ROLE).path))
        guarded(self, "Replace with hard links",
                f"Replace {len(pairs):,} duplicate files with hard links to the copy kept (same drive only), "
                "freeing their space.", lambda: self.tab.link_files(pairs))

    def _export(self) -> None:
        if self.result is None:
            return
        path, _f = QFileDialog.getSaveFileName(self, "Export the list", "duplicates.csv", "CSV (*.csv)")
        if not path:
            return
        ticked = {c.path for c in self.ticked()}
        try:
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["group", "path", "size", "modified", "ticked", "hard link of"])
                for n, g in enumerate(self.result.groups, 1):
                    for c in g.copies:
                        w.writerow([n, c.path, c.size, long_date(c.mtime), "yes" if c.path in ticked else "",
                                    c.link_of])
        except OSError as exc:
            self.tab.status(f"Couldn't export: {exc}")
            return
        self.tab.status(f"Exported {len(self.result.groups):,} groups to {path}")
