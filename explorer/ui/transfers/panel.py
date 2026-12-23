"""
TransferPanel - the contents of the transfer window / Transfers tab. One
widget, moved between the two by ui/transfers/controller.py.

    ┌─────────────────────────────────────────────── [Open as tab] [Clear finished] ┐
    │   Transfer                          Files    Size     Speed     Started  Result  │
    │ ↻ Copying photos → Backup           1,204    5.6 GB   112 MB/s  14:32    62 %    │
    │ ✓ Moved report.pdf → Documents          1    2.1 MB   -         14:30    Done    │
    │ ✗ Copied 3 items → USB                 40    1.2 GB   35 MB/s   13:58    2 failed│
    ├──────────────────────────────────────────────────────────────────────────────────┤
    │ Copying 1,204 files (5.6 GB) from Pictures to Backup         Order [Automatic ▾] │
    │ [▓▓▓▓▓▓▓▓▓▓██████████████░░░░░░░░░░░]          3.5 GB of 5.6 GB copied · 48 %   │
    │ Now      2024/Summer/IMG_0042.JPG                                                │
    │ Speed    112 MB/s (average 98 MB/s)   Elapsed  36 s       Remaining  about 20 s  │
    │ Files    ✓ 740   ✗ 2 failed           Verify   BLAKE2B checksums, read back      │
    │ ╱╲╱‾‾╲__╱‾‾‾‾  speed plot                                                        │
    │ [Pause] [Cancel] [Open destination]          Show [All ▾] [✓] Follow  [✓] Files   │
    │ ✓ │ 2024/IMG_0040.JPG │ 4.2 MB │ Verified                                          │
    │ ✗ │ 2024/IMG_0041.JPG │ 3.9 MB │ Failed: Permission denied                         │

It only READS the transfers (core/transfer_model.py) and calls the engine's
pause/resume/cancel/set_order; ``refresh()`` is called on a timer by the controller.

Every text that changes while files go by has a place of a fixed size (ui/elided_label.py): the window
is laid out once, and a long path loses its start instead of pushing the rest aside.
"""
from __future__ import annotations

import time
from typing import Dict, Optional, Set

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core import transfer_model as tm
from ...core.formatting import human_size, human_time, plural, time_left, time_taken
from ...core.paths import folder_of, name_of
from ...core.transfer_order import AUTO
from ..columns import SORT_ROLE, manage_columns
from ..elided_label import ElidedLabel, PathLabel, reserve
from ..file_rows import file_row
from ..menus import add
from ..order_combo import OrderCombo
from ..table_rows import FreshRows, RowTable, chosen_rows
from ..utility.hosted import HostedPanel
from ..views.cells import path_columns, right_columns
from .files_model import FILTERS, FilesDelegate, TransferFilesModel
from .gauges import SpeedPlot, WorkBar

ID_ROLE = Qt.ItemDataRole.UserRole
TIP_NAMES = 20                     # of what was selected, so many are in the tooltip


def title_of(t: tm.Transfer) -> str:
    if t.title:
        return f"{t.verb} {t.title}"
    what = name_of(t.sources[0]) if t.items == 1 else f"{t.items:,} items"
    return f"{t.verb} {what} → {name_of(t.dest)}"


def paths_of(t: tm.Transfer) -> str:
    names = t.sources[:TIP_NAMES]
    if t.items > len(names):
        names.append(f"… and {t.items - len(names):,} more")
    return "\n".join(names if t.title else [*names, f"→ {t.dest}"])


def result_of(t: tm.Transfer) -> tuple:
    """(mark, text, palette colour) for the list's Result column."""
    if t.state == tm.PREPARING:
        return "↻", "Preparing…", "accent"
    if t.state == tm.PAUSED:
        return "⏸", f"Paused {t.progress * 100:.0f} %", "ansi_yellow"
    if t.state == tm.RUNNING:
        return "↻", f"{t.progress * 100:.0f} %", "accent"
    failed = t.failed
    if t.state == tm.NO_SPACE:
        return "✗", "Drive full", "error"
    if t.state == tm.CANCELLED:
        return "–", "Cancelled", "ansi_yellow"
    if t.state == tm.ERROR:
        return "✗", "Error", "error"
    if failed:
        return "✗", f"{failed:,} failed", "error"
    return "✓", "Verified" if t.verify else "Done", "ok"


def speed_text(t: tm.Transfer) -> str:
    """How fast it goes just now."""
    copied, checked = t.current_speed
    return f"checking at {human_size(checked)}/s" if checked and copied < checked / 20 else f"{human_size(copied)}/s"


class TransferPanel(HostedPanel):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(ctx, clear_tip="Forget finished transfers (running ones stay). Your files are not touched.",
                         parent=parent)
        self._items: Dict[str, QTreeWidgetItem] = {}
        self._ended: Set[str] = set()                 # those whose row says how they ended, and nothing new any more
        self._stamp: tuple = (0, None)
        self.selected: Optional[tm.Transfer] = None

        # -- the list of transfers ------------------------------------------------
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setAlternatingRowColors(True)
        self.list.setHeaderLabels(["", "Transfer", "Files", "Size", "Average speed", "Started", "Result"])
        right_columns(self.list.headerItem(), (2, 3, 4))
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py); the mark and
        # the transfer stay first.
        manage_columns(self.list, ctx, "transfers", fixed=2, stretch=1,
                       widths={0: 28, 2: 70, 3: 80, 4: 110, 5: 120, 6: 110})
        self.list.currentItemChanged.connect(lambda cur, _: self._select_item(cur))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._transfer_menu)
        self.split.addWidget(self.list)

        # -- details of the selected transfer -------------------------------------------
        details = QWidget(self)
        d = QVBoxLayout(details)
        d.setContentsMargins(12, 8, 12, 8)
        d.setSpacing(6)
        self.title_label = ElidedLabel("", self)
        font = QFont(self.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.1)
        self.title_label.setFont(font)
        trow = QHBoxLayout()                          # (the title gives way: in the row of buttons the window would get wider)
        trow.addWidget(self.title_label, 1)
        trow.addWidget(QLabel("Order", self, objectName="UtilitySection"))
        self.order_combo = OrderCombo(self)
        self.order_combo.setToolTip("Which files go first. While it runs you can change it for those that are still to come")
        self.order_combo.activated.connect(self._set_order)
        trow.addWidget(self.order_combo)
        d.addLayout(trow)
        prow = QHBoxLayout()
        self.progress = WorkBar(ctx, self)
        self.progress_label = QLabel("", self)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        reserve(self.progress_label, "88.8 GB of 88.8 GB copied · 100 %")
        prow.addWidget(self.progress, 1)
        prow.addWidget(self.progress_label)
        d.addLayout(prow)
        # The file being copied has a line of its own: paths are long. Its place holds the result at the end.
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.stats: Dict[str, ElidedLabel] = {}
        self.now_caption = QLabel("Now", self, objectName="UtilitySection")
        reserve(self.now_caption, "Now", "Result")
        grid.addWidget(self.now_caption, 0, 0)
        self.stats["now"] = PathLabel("", self)
        grid.addWidget(self.stats["now"], 0, 1, 1, 5)
        for n, (key, label) in enumerate((("speed", "Speed"), ("elapsed", "Elapsed"), ("remaining", "Remaining"),
                                          ("files", "Files"), ("verify", "Verify"))):
            grid.addWidget(QLabel(label, self, objectName="UtilitySection"), n // 3 + 1, (n % 3) * 2)
            self.stats[key] = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
            grid.addWidget(self.stats[key], n // 3 + 1, (n % 3) * 2 + 1, 1, 3 if key == "verify" else 1)
        grid.setColumnStretch(1, 5)
        grid.setColumnStretch(3, 4)
        grid.setColumnStretch(5, 3)
        d.addLayout(grid)
        self.plot = SpeedPlot(ctx, self)
        d.addWidget(self.plot)

        controls = QHBoxLayout()
        self.pause_btn = QPushButton("Pause", self)
        self.pause_btn.clicked.connect(self._pause)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(lambda: self.selected and self.ctx.transfers.cancel(self.selected))
        self.open_btn = QPushButton("Open destination", self)
        self.open_btn.clicked.connect(lambda: self.selected and self.ctx.commands.open_location(self.selected.dest,
                                                                                                new_tab=True))
        reserve(self.pause_btn, "Pause", "Resume")
        reserve(self.open_btn, "Open destination", "Open folder")
        for b in (self.pause_btn, self.cancel_btn, self.open_btn):
            controls.addWidget(b)
        controls.addStretch(1)
        controls.addWidget(QLabel("Show", self, objectName="UtilitySection"))
        self.filter_combo = QComboBox(self)
        for value, label in FILTERS:
            self.filter_combo.addItem(label, value)
        self.filter_combo.currentIndexChanged.connect(lambda _: self.files.set_filter(self.filter_combo.currentData()))
        controls.addWidget(self.filter_combo)
        self.follow_cb = QCheckBox("Follow", self, checked=True)
        self.follow_cb.setToolTip("Keep the file being copied in view")
        controls.addWidget(self.follow_cb)
        self.files_cb = QCheckBox("Files", self, checked=bool(ctx.settings.get("transfers.show_files", True)))
        self.files_cb.setToolTip("Show every file with its result")
        self.files_cb.toggled.connect(self._toggle_files)
        controls.addWidget(self.files_cb)
        d.addLayout(controls)

        self.files = TransferFilesModel(ctx, self)
        self.table = RowTable(self)
        self.table.setModel(self.files)
        self.table.setAlternatingRowColors(True)
        self.table.setItemDelegate(FilesDelegate(self.table, self.files))
        manage_columns(self.table, ctx, "transfer_files", fixed=2, widths={0: 30, 1: 420, 2: 90})
        path_columns(self.table, (1,))
        self.table.doubleClicked.connect(self._open_file_folder)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._files_menu)
        self._fresh = FreshRows(self.table, self.files.look)
        self.table.setVisible(self.files_cb.isChecked())
        d.addWidget(self.table, 1)
        self.split.addWidget(details)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 3)
        self.refresh()

    # ==================================================================
    # Refresh (timer)
    # ==================================================================
    def refresh(self) -> None:
        transfers = self.ctx.transfer_log.transfers
        alive = {t.id for t in transfers}
        for tid in [i for i in self._items if i not in alive]:
            item = self._items.pop(tid)
            self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(item))
        pal, minute = self.ctx.theme.palette, time.time() // 60
        if self._stamp[0] != minute or self._stamp[1] is not pal:
            self._ended.clear()                       # ("Today" becomes "Yesterday", or there is another theme)
            self._stamp = (minute, pal)
        for t in transfers:
            item = self._items.get(t.id)
            if t.id in self._ended and item is not None:
                continue
            if not t.active:
                self._ended.add(t.id)
            if item is None:
                item = self._items[t.id] = QTreeWidgetItem()
                item.setData(0, ID_ROLE, t.id)
                item.setTextAlignment(0, Qt.AlignmentFlag.AlignCenter)
                right_columns(item, (2, 3, 4))
                self.list.insertTopLevelItem(0, item)
            mark, result, colour = result_of(t)
            values = [mark, title_of(t), f"{t.file_count:,}", human_size(t.total_bytes),
                      f"{human_size(t.average_speed)}/s" if t.done_bytes else "", human_time(t.started), result]
            for col, text in enumerate(values):
                if item.text(col) != text:
                    item.setText(col, text)
            item.setData(3, SORT_ROLE, t.total_bytes)                  # (sorting: by value, not by text)
            item.setData(4, SORT_ROLE, t.average_speed if t.done_bytes else None)
            item.setData(5, SORT_ROLE, t.started)
            for col in (0, 6):
                item.setForeground(col, QColor(pal.get(colour, "#888888")))
            item.setToolTip(1, paths_of(t))
            item.setToolTip(6, t.message or result)
        if self.selected is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        if self.selected is not None and self.selected.id not in alive:
            self.select(None)
        active = [t for t in transfers if t.active]
        n = len(transfers)
        text = plural(n, "transfer")
        if active:
            text += f" · {len(active)} running"
        self.summary_label.setText(text)
        self.clear_btn.setEnabled(any(not t.active for t in transfers))
        self._refresh_details()

    def _refresh_details(self) -> None:
        t = self.selected
        self.order_combo.setEnabled(t is not None and t.can_reorder)
        self.order_combo.show_order(t.order if t is not None else AUTO)
        for w in (self.pause_btn, self.cancel_btn, self.open_btn, self.progress):
            w.setEnabled(t is not None)
        if t is None:
            self.title_label.setText("No transfers yet - copy or move something")
            self.progress.show_work(0)
            self.progress_label.setText("")
            for label in self.stats.values():
                label.setText("")
            self.plot.set_samples([], 0)
            return
        files, folders = t.file_count, t.folder_count
        what = plural(files, "file")
        if folders:
            what += f" in {plural(folders, 'folder')}"
        src_folder = name_of(folder_of(t.sources[0])) if t.sources else ""
        self.title_label.setText(f"{title_of(t)}: {what} ({human_size(t.total_bytes)} to copy)" if t.title else
                                 f"{t.verb} {what} ({human_size(t.total_bytes)}) from {src_folder} to {name_of(t.dest)}")
        self.title_label.setToolTip(paths_of(t))
        self.open_btn.setText("Open folder" if t.title else "Open destination")
        self.progress.show_work(*t.shares)
        self.progress_label.setText(f"{human_size(t.done_bytes)} of {human_size(t.total_bytes)} copied · {t.progress * 100:.0f} %"
                                    if t.total_bytes else f"{t.progress * 100:.0f} %")
        s = self.stats
        ended = not t.active
        self.now_caption.setText("Result" if ended else "Now")
        s["now"].setText(t.current if not ended else t.message if t.message and t.state != tm.DONE else
                         t.outcome())
        s["now"].setStyleSheet(f"color: {self.ctx.theme.palette.get('error', '#e06c75')};"
                               if t.state in (tm.NO_SPACE, tm.ERROR) else "")
        average = f"average {human_size(t.average_speed)}/s" if t.done_bytes or not ended else ""
        s["speed"].setText(average if ended else f"{speed_text(t)} ({average})")
        s["elapsed"].setText(time_taken(t.elapsed) + (f" (started {human_time(t.started)})" if ended else ""))
        s["remaining"].setText("–" if ended else "paused" if t.state == tm.PAUSED else time_left(t.eta) or "working it out…")
        c = t.counts()
        good = sum(c.get(k, 0) for k in tm.GOOD)
        parts = [f"✓ {good:,}"]
        if t.failed:
            parts.append(f"✗ {t.failed:,} failed")
        for state, word in ((tm.SKIPPED, "skipped"), (tm.NOT_COPIED, "not done" if t.title else "not copied")):
            if c.get(state):
                parts.append(f"{c[state]:,} {word}")
        waiting = sum(v for k, v in c.items() if k not in tm.FINAL)
        if waiting:
            parts.append(f"{waiting:,} to go")
        s["files"].setText("   ".join(parts))
        s["verify"].setText(f"{t.algorithm.upper()} checksums, read back after copying" if t.verify else "Off")
        self.pause_btn.setEnabled(t.state in (tm.RUNNING, tm.PAUSED))
        self.pause_btn.setText("Resume" if t.state == tm.PAUSED else "Pause")
        self.cancel_btn.setEnabled(t.active)
        self.plot.set_samples(t.samples, t.average_speed if t.done_bytes else 0)
        if self.table.isVisible():
            self.files.refresh()
            self._fresh.update()
            if t.active and self.follow_cb.isChecked():
                row = self.files.row_of_current()
                if row >= 0:
                    self.table.scrollTo(self.files.index(row, 1), QAbstractItemView.ScrollHint.EnsureVisible)

    # ==================================================================
    # Actions
    # ==================================================================
    def select(self, t: Optional[tm.Transfer]) -> None:
        if t is not None:
            item = self._items.get(t.id)
            if item is None:
                self.refresh()
                item = self._items.get(t.id)
            if item is not None:
                self.list.setCurrentItem(item)
                return
        self.selected = None
        self.files.set_transfer(None)
        self._refresh_details()

    def _select_item(self, item: Optional[QTreeWidgetItem]) -> None:
        t = self.ctx.transfer_log.get(item.data(0, ID_ROLE)) if item is not None else None
        if t is not self.selected:
            self.selected = t
            self.files.set_transfer(t if t is None or t.loaded else None)
            if t is not None and not t.loaded:               # (of an earlier session: its files are on the disk still)
                self.ctx.runner.submit(lambda: t.files, pool="misc", on_done=lambda _files: self._files_here(t))
        self._refresh_details()

    def _files_here(self, t: tm.Transfer) -> None:
        if t is self.selected:
            self.files.set_transfer(t)

    def _pause(self) -> None:
        t = self.selected
        if t is None:
            return
        if t.state == tm.PAUSED:
            self.ctx.transfers.resume(t)
        else:
            self.ctx.transfers.pause(t)
        self._refresh_details()

    def _set_order(self) -> None:
        if self.selected is not None:
            self.ctx.transfers.set_order(self.selected, self.order_combo.currentData())
        self._refresh_details()

    def _clear(self) -> None:
        self.ctx.transfer_log.clear()
        self.refresh()

    def _toggle_files(self, on: bool) -> None:
        self.table.setVisible(on)
        self.ctx.settings.set("transfers.show_files", bool(on))
        if on:
            self.files.refresh()
            self._fresh.update()

    def _open_file_folder(self, index) -> None:
        f = self.files.file_at(index.row())
        if f is None:
            return
        target = f.dst if f.dst and (f.state in tm.GOOD or f.action == "mkdir") else f.src
        self.ctx.commands.open_location(folder_of(target) or target, new_tab=True)

    # ==================================================================
    # The right-click menus
    # ==================================================================
    def _files_menu(self, pos) -> None:
        self.show_menu(self.table.viewport().mapToGlobal(pos),
                       _as_rows(self.files.file_at(row.row()) for row in chosen_rows(self.table, pos)))

    def _transfer_menu(self, pos) -> None:
        """What was copied or moved, where it is now. (Nothing in it takes that away: on the row of a transfer, "Delete"
        could be taken to mean the row.)"""
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        t = self.selected

        def own(menu) -> None:
            if t.active:
                add(menu, self.pause_btn.text(), self._pause, enabled=self.pause_btn.isEnabled())
                add(menu, "Cancel", lambda: self.ctx.transfers.cancel(t))
            add(menu, self.open_btn.text(), self.open_btn.click, self.ctx.icons.folder())
        arrived = () if t.title else [f for f in t.files if "/" not in f.rel and f.state in tm.GOOD]
        self.show_menu(self.list.viewport().mapToGlobal(pos), _as_rows(arrived), own, keep=True)


def _as_rows(files) -> list:
    """The files of these rows where they are now, as far as the transfer knows (it deleted some, perhaps)."""
    return [file_row(path, f.is_dir, f.size, f.mtime) for f in files if f is not None and f.state != tm.REMOVED
            for path in [f.dst if f.state in tm.GOOD else f.src] if path]
