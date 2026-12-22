"""
The Files page: duplicate files, found in three passes (services/duplicates.find_duplicate_files).

    options · progress of the three passes · what to tick · the groups · the selected file · actions

Every group keeps at least one copy unticked. The actions (to the trash, move, hard links) are
worked out but not carried out while changes are switched off (a test build); Export list works.
"""
from __future__ import annotations

import csv
from typing import Collection, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton, QSpinBox, QSplitter,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.fileinfo import FileEntry, ext_of
from ...core.formatting import human_size, plural
from ...core.tasks import CancelToken
from ...services import duplicates as dup
from ...services.hashing import FASTEST_NAME
from .. import send_to
from ..columns import manage_columns
from ..elided_label import ElidedLabel, reserve
from ..file_rows import file_row
from ..menus import add
from ..table_rows import chosen_rows
from ..thumbnails import makers
from ..thumbnails.provider import make_thumbnail
from ..views.cells import path_columns
from .changes import ChangesDialog
from .common import colours, guarded, long_date
from .file_groups import Copy, FileGroups, Head, Which

SHOWN_GROUPS = 5000                      # groups listed (biggest saving first)
PICTURE = QSize(260, 200)                # the preview of the selected file, at most
LATE = 150                               # ms: then its type's icon, until the picture is there
ONE_STAYS = "Every group keeps at least one copy"


def _rows(copies: List[dup.FileCopy]) -> List[FileEntry]:
    return [file_row(c.path, False, c.size, c.mtime) for c in copies]


class FilesPage(QWidget):
    start = Signal()                     # "Find duplicate files" (again)
    pause = Signal(bool)
    stop = Signal()

    def __init__(self, tab) -> None:
        super().__init__(tab.pages)
        self.tab = tab
        self.ctx = ctx = tab.ctx
        s = ctx.settings
        self.result: Optional[dup.FilesResult] = None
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
        trow.setSpacing(8)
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
        trow.addSpacing(8)
        trow.addWidget(QLabel("Always keep copies in", self, objectName="Dim"))
        self.keep_in = ElidedLabel("", self)
        trow.addWidget(self.keep_in, 2)
        more = QPushButton("Add folder…", self)
        more.clicked.connect(self._add_keep_folder)
        clear = QPushButton("Clear", self)
        clear.clicked.connect(lambda: self._set_keep_in([]))
        none = QPushButton("Untick all", self)
        none.clicked.connect(lambda: self._tick(lambda head: ()))
        for w in (more, clear, none):
            trow.addWidget(w)
        body.addLayout(trow)
        self._show_keep_in()

        # -- the groups and the selected file -----------------------------------------------------------
        split = QSplitter(Qt.Orientation.Horizontal, self)
        split.setChildrenCollapsible(False)
        self.tree = FileGroups(ctx, split)
        self.tree.setObjectName("DuplicateFiles")
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.toggled.connect(self._toggled)
        self.tree.currentItemChanged.connect(lambda item, _before: self._preview(item))
        self.tree.itemDoubleClicked.connect(self._open)
        manage_columns(self.tree, ctx, "duplicates.files", widths={0: 280, 1: 360, 2: 80, 3: 140}, stretch=1)
        path_columns(self.tree, (1,))
        side = QWidget(split)
        side.setMinimumWidth(PICTURE.width() + 28)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 10, 12, 10)
        self.picture = QLabel(side)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setFixedHeight(PICTURE.height())         # (whatever its shape: what is below stays put)
        self._pictured: Optional[dup.FileGroup] = None        # whose picture that is
        self._selected: Optional[dup.FileCopy] = None
        self._picture_token = CancelToken()
        self._late = QTimer(self, singleShot=True, interval=LATE, timeout=self._show_type)
        self._makers = makers.by_extension(lambda _kind: True)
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
        self.open_btn.clicked.connect(lambda: self._open(self.tree.currentItem()))
        self.show_btn = QPushButton("Show in folder", side)
        self.show_btn.clicked.connect(self._show_in_folder)
        self.keep_btn = QPushButton("Keep this one", side)
        self.keep_btn.clicked.connect(lambda: self._keep_this(self.tree.currentItem()))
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
        arow.setSpacing(8)
        self.trash_btn = QPushButton("Move ticked to trash", self)
        self.trash_btn.setDefault(False)
        self.trash_btn.clicked.connect(self._trash)
        self.move_btn = QPushButton("Move ticked files to…", self)
        self.move_btn.clicked.connect(self._move)
        self.link_btn = QPushButton("Replace ticked files with hard links", self)
        self.link_btn.clicked.connect(self._link)
        self.send_btn = QPushButton("Send ticked to", self)
        sending = QMenu(self.send_btn)
        sending.aboutToShow.connect(lambda: self._fill_sending(sending))
        self.send_btn.setMenu(sending)
        self.export_btn = QPushButton("Export list…", self)
        self.export_btn.clicked.connect(self._export)
        for w in (self.trash_btn, self.move_btn, self.link_btn, self.send_btn, self.export_btn):
            arow.addWidget(w)
        arow.addSpacing(4)
        note = "Every group keeps at least one copy unticked." + ("" if dup.CHANGES_ENABLED else
                                                                  "  Test build: the first three change nothing.")
        arow.addWidget(ElidedLabel(note, self, objectName="Dim", mode=Qt.TextElideMode.ElideRight), 1)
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
        self.tree.show_groups(result.groups[:SHOWN_GROUPS] if result is not None else ())
        if result is None:
            self.summary.setText("")
            return
        self._apply_rule()
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0).child(0))

    def forget(self) -> None:
        """Some copies are gone (FilesResult.forget): their rows too. The ticks stay as they were."""
        self.tree.forget()
        self._update_actions()

    # -- the ticks -----------------------------------------------------------------------------------------
    def ticked(self) -> List[dup.FileCopy]:
        return self.tree.ticked()

    def _tick(self, which: Which, heads: Optional[List[Head]] = None) -> None:
        """Tick these copies of each group (or of ``heads``) and no others."""
        as_asked = self.tree.tick(which, heads)
        self._update_actions()
        if not as_asked:
            self.tab.status(ONE_STAYS)

    def _apply_rule(self) -> None:
        """Tick every copy but the one the rule keeps (a copy in an "always keep" folder first)."""
        rule = self.keep.currentData()
        self.ctx.settings.set("duplicates.keep", rule)
        prefer = list(self.ctx.settings.get("duplicates.keep_in", []))

        def rest(head: Head) -> Collection[str]:
            keep = dup.keep_one(head.found, rule, prefer)
            return {c.path for c in head.found.copies if c is not keep}
        self._tick(rest)

    def _toggled(self, head: Head, copy: dup.FileCopy) -> None:
        """A click on a tick box."""
        paths = head.ticked ^ {copy.path}
        if len(paths) == len(head.real):                         # (the last one that was left)
            self.tab.status(ONE_STAYS)
        else:
            self._tick(lambda _head: paths, [head])

    def _keep_this(self, item: Optional[QTreeWidgetItem]) -> None:
        if isinstance(item, Copy) and not item.copy.link_of:
            self._tick(lambda head: {c.path for c in head.found.copies if c is not item.copy}, [item.parent()])
            self._preview(item)

    # -- right-click ------------------------------------------------------------------------------------------
    def _menu(self, pos) -> None:
        """The files' menu. A heading stands for all copies of a file: with one of those, or every copy of a file selected,
        nothing in the menu takes them away."""
        items = [self.tree.itemFromIndex(i) for i in chosen_rows(self.tree, pos)]
        if not items:
            return
        chosen = {c.path: c for item in items for c in ([item.copy] if isinstance(item, Copy) else item.copies)}
        heads = list({id(head): head for head in (item.parent() or item for item in items)}.values())
        everything = any(all(c.path in chosen for c in head.found.copies) for head in heads)

        def own(menu) -> None:
            if len(items) == 1 and isinstance(items[0], Copy) and not items[0].copy.link_of:
                add(menu, "Keep this one, tick the others", lambda: self._keep_this(items[0]), self.ctx.icons.symbol("select-all"))
            add(menu, "Tick", lambda: self._tick(lambda head: head.ticked | chosen.keys(), heads), enabled=not everything)
            add(menu, "Untick", lambda: self._tick(lambda head: head.ticked - chosen.keys(), heads))
        self.tab.show_menu(self.tree.viewport().mapToGlobal(pos), _rows(list(chosen.values())), own, everything)

    def _fill_sending(self, menu: QMenu) -> None:
        menu.clear()
        send_to.fill(menu, self.ctx, send_to.Picked(self.ctx, _rows(self.ticked()), keep=True))

    def _update_actions(self) -> None:
        ticked = self.ticked()
        size = sum(c.size for c in ticked)
        self.trash_btn.setText(f"Move {len(ticked):,} ticked to trash ({human_size(size)})" if ticked
                               else "Move ticked to trash")
        for b in (self.trash_btn, self.move_btn, self.link_btn, self.send_btn):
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
        for w in (self.open_btn, self.show_btn, self.keep_btn):
            w.setEnabled(item is not None)
        if item is None:
            self.shutdown()
            self.picture.clear()
            for label in (self.preview_name, *self.preview_rows.values()):
                label.setText("")
            return
        head, c = (item.parent(), item.copy) if isinstance(item, Copy) else (item, item.found.copies[0])
        self.preview_name.setText(c.name)
        self._show_picture(head.found, c)
        real, links = head.real, head.childCount() - len(head.real)
        kept = [k for k in real if k.path not in head.ticked]
        self.preview_rows["Size"].setText(human_size(c.size))
        self.preview_rows["Modified"].setText(long_date(c.mtime))
        self.preview_rows["Identical"].setText(f"✓ all {len(real)} copies ({FASTEST_NAME} checksum)")
        self.preview_rows["Copies"].setText(f"{len(real)} (+{links} hard links)" if links else str(len(real)))
        self.preview_rows["Kept"].set_path("", kept[0].folder if kept else "-", f" (+{len(kept) - 1} more)" if kept[1:] else "")
        self.preview_rows["Kept"].setToolTip("\n".join(k.folder for k in kept))

    def _show_picture(self, group: dup.FileGroup, c: dup.FileCopy) -> None:
        """What is in the file, as its thumbnail shows it. A thread makes it: a large photo takes a tenth of a second, and
        so would every step down the list. The last one stays until then, but not for long."""
        if group is self._pictured:                           # (the same file, after all)
            return
        self._picture_token.cancel()
        token = self._picture_token = CancelToken()
        self._pictured, self._selected = None, c
        maker = self._makers.get(ext_of(c.name))
        if maker is None:
            return self._show_type()
        if not self._late.isActive():
            self._late.start()
        scale = self.devicePixelRatioF()
        self.ctx.runner.submit(make_thumbnail, c.path, c.mtime, c.size, round(PICTURE.width() * scale), maker, None, scale,
                               token, pool="info", token=token, on_done=lambda image: self._made(group, image))

    def _made(self, group: dup.FileGroup, image: Optional[QImage]) -> None:
        if image is None:
            return self._show_type()
        self._late.stop()
        self._pictured = group
        room = PICTURE * image.devicePixelRatio()
        if image.height() > room.height():
            image = image.scaled(room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.picture.setPixmap(QPixmap.fromImage(image))

    def _show_type(self) -> None:
        self._late.stop()
        c = self._selected
        self.picture.setPixmap(self.ctx.icons.file(FileEntry(c.name, c.path, "", False, c.size)).pixmap(64, 64))

    def shutdown(self) -> None:
        """No picture is waited for any more."""
        self._picture_token.cancel()
        self._pictured = None
        self._late.stop()

    def _open(self, item: Optional[QTreeWidgetItem], _column: int = 0) -> None:
        if isinstance(item, Copy):
            self.ctx.commands.open_file(item.copy.path)

    def _show_in_folder(self) -> None:
        item = self.tree.currentItem()
        if isinstance(item, Copy):
            self.tab.navigate(item.copy.folder, select=[item.copy.path])

    # -- actions -------------------------------------------------------------------------------------------------
    def _trash(self) -> None:
        ticked = self.ticked()
        what = plural(len(ticked), "duplicate file")
        ChangesDialog(self.tab, "Move to trash", "trash", what, [ticked[0].folder], lambda old: dup.trash_plan(old, ticked),
                      note=f"{what} ({human_size(sum(c.size for c in ticked))}). One copy of each stays.", tree=False).open()

    def _move(self) -> None:
        ticked = self.ticked()
        folder = QFileDialog.getExistingDirectory(self, "Move the ticked files to")
        if not folder:
            return
        guarded(self, "Move", f"Move {len(ticked):,} duplicate files into {folder}.",
                lambda: self.tab.move_files([c.path for c in ticked], folder))

    def _link(self) -> None:
        pairs = []
        for head in self.tree.heads():
            kept = next(c for c in head.real if c.path not in head.ticked)
            pairs += [(kept.path, c.path) for c in head.real if c.path in head.ticked]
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
