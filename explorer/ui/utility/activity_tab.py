"""
ActivityTab - everything PyExplorer is doing in the background, in one list
(Ctrl+Shift+J, Tools -> Activity, or a click on the job area of the status bar).

    ┌ Activity ──────── 2 running · 3 finished              [Cancel] [Clear finished] ┐
    │    Operation              Progress           Now                   Started  Status│
    │ ↻  Deleting 1 item        [██████░░░░] 61 %  IMG_0420.JPG (61 of…)  14:32   12 s  │
    │ ↻  Copying 3 items        [███░░░░░░░] 30 %  holiday.mkv            14:31   1 min │
    │ ✓  Moving to trash 4 items                                          14:20   Done  │
    │ ✗  Copying 1 item                            Permission denied      14:02   Failed│

Running operations come first (newest first), then the last few that finished
(core/tasks.JobManager keeps 50). Cancel stops the selected ones; a copy or move
made by the transfer engine opens its transfer window on double-click. While
something runs, the tab itself is shaded with the overall progress, like the
Transfers tab.

It only reads ctx.jobs and listens for JOBS_CHANGED: the work itself (file
operations, transfers, undo...) reports through JobManager as before.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QMenu, QPushButton, QStyle, QStyledItemDelegate,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from ...core.events import Topics
from ...core.formatting import human_time
from ...core.tasks import Job
from ..columns import SORT_ROLE, manage_columns
from .base import UtilityTab

JOB_ROLE = Qt.ItemDataRole.UserRole           # the job's id
PROGRESS_ROLE = Qt.ItemDataRole.UserRole + 1  # 0..1, -1 = busy (no percentage known), None = no bar
COLUMNS = ["", "Operation", "Progress", "Now", "Started", "Status"]
COL_MARK, COL_TITLE, COL_PROGRESS, COL_NOW, COL_STARTED, COL_STATUS = range(len(COLUMNS))


def duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def describe(job: Job, now: float) -> tuple:
    """(mark, status text, palette colour) for a job's row."""
    if not job.finished:
        return "↻", duration(now - job.started), "accent"
    took = duration((job.ended or now) - job.started)
    if job.cancelled:
        return "–", "Cancelled", "ansi_yellow"
    if job.error:
        return "✗", "Failed", "error"
    return "✓", f"Done · {took}", "ok"


class ProgressDelegate(QStyledItemDelegate):
    """The Progress column: a slim bar with the percentage after it. A job that can't
    say how far it is (e.g. "Counting…") gets a short segment sliding along."""

    def __init__(self, tab: "ActivityTab") -> None:
        super().__init__(tab.tree)
        self.tab = tab

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)          # background: stripes, hover, selection
        value = index.data(PROGRESS_ROLE)
        if value is None:
            return
        pal = self.tab.ctx.theme.palette
        fm = option.fontMetrics
        text = "" if value < 0 else f"{value * 100:.0f} %"
        text_w = fm.horizontalAdvance("100 %") + 8
        r = QRectF(option.rect).adjusted(6, 0, -6 - text_w, 0)
        h = 6.0
        bar = QRectF(r.left(), r.center().y() - h / 2, max(0.0, r.width()), h)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(pal.get("surface2", "#444444")))
        painter.drawRoundedRect(bar, h / 2, h / 2)
        painter.setBrush(QColor(pal.get("accent", "#3d8ee8")))
        if value < 0:                                  # busy: a segment going back and forth
            seg = bar.width() * 0.25
            phase = (time.monotonic() * 0.6) % 2.0
            x = (phase if phase <= 1 else 2 - phase) * (bar.width() - seg)
            painter.drawRoundedRect(QRectF(bar.left() + x, bar.top(), seg, h), h / 2, h / 2)
        elif value > 0:
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), max(h, bar.width() * value), h), h / 2, h / 2)
        if text:
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            painter.setPen(QColor(pal.get("select_fg" if selected else "fg_dim", "#888888")))
            painter.drawText(QRectF(bar.right() + 6, option.rect.top(), text_w, option.rect.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        painter.restore()


class ActivityTab(UtilityTab):
    KIND = "activity"
    TITLE = "Activity"
    SHAPE = "activity"

    def __init__(self, panel, ctx, state: Optional[dict] = None) -> None:
        self._items: Dict[int, QTreeWidgetItem] = {}
        super().__init__(panel, ctx, state)
        self._unsubs.append(ctx.bus.subscribe(Topics.JOBS_CHANGED, lambda **_: self.reload()))
        self._unsubs.append(ctx.bus.subscribe(Topics.FORMAT_CHANGED, lambda **_: self.reload()))
        # Running jobs: the time column ticks and busy bars move, even between progress reports.
        self._ticker = QTimer(self, interval=250, timeout=self._tick)
        self.reload()

    # ==================================================================
    # Widgets
    # ==================================================================
    def build(self, body: QVBoxLayout) -> None:
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.setToolTip("Stop the selected operations (Delete)")
        self.cancel_btn.clicked.connect(self.cancel_selected)
        self.clear_btn = QPushButton("Clear finished", self)
        self.clear_btn.setToolTip("Forget the operations that have finished (running ones stay)")
        self.clear_btn.clicked.connect(lambda: self.ctx.jobs.clear_finished())
        for w in (self.cancel_btn, self.clear_btn):
            self.header.buttons.addWidget(w)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda item, _col: self._open(item))
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        self.tree.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(self))
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py); the mark and
        # the operation stay first.
        manage_columns(self.tree, self.ctx, "activity", fixed=2, stretch=COL_NOW,
                       widths={COL_MARK: 28, COL_TITLE: 260, COL_PROGRESS: 200, COL_NOW: 320,
                               COL_STARTED: 120, COL_STATUS: 150})
        body.addWidget(self.tree, 1)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tree, activated=self.cancel_selected)

    # ==================================================================
    # Filling the list
    # ==================================================================
    def jobs(self) -> List[Job]:
        """Running jobs (newest first), then finished ones (newest first)."""
        jm = self.ctx.jobs
        return list(reversed(jm.running())) + list(reversed(jm.recent))

    def reload(self) -> None:
        jobs = self.jobs()
        wanted = [j.id for j in jobs]
        if [self._id_of(self.tree.topLevelItem(i)) for i in range(self.tree.topLevelItemCount())] != wanted:
            selected = {self._id_of(i) for i in self.tree.selectedItems()}
            self.tree.clear()
            self._items = {}
            for job in jobs:
                item = self._items[job.id] = QTreeWidgetItem()
                item.setData(COL_MARK, JOB_ROLE, job.id)
                item.setTextAlignment(COL_MARK, Qt.AlignmentFlag.AlignCenter)
                self.tree.addTopLevelItem(item)
                item.setSelected(job.id in selected)
        now = time.time()
        for job in jobs:
            self._fill(self._items[job.id], job, now)
        running = [j for j in jobs if not j.finished]
        n_done = len(jobs) - len(running)
        parts = [f"{len(running)} running" if running else "Nothing running"]
        if n_done:
            parts.append(f"{n_done} finished")
        self.header.set_subtitle(" · ".join(parts))
        self.status_note = parts[0]
        if running and not self._ticker.isActive():
            self._ticker.start()
        elif not running:
            self._ticker.stop()
        self._update_buttons()
        if self.panel is not None:
            self.panel.tab_bar.update()                # the tab's progress shading

    def _fill(self, item: QTreeWidgetItem, job: Job, now: float) -> None:
        pal = self.ctx.theme.palette
        mark, status, colour = describe(job, now)
        if job.finished:
            progress, now_text = None, job.error if job.error and not job.cancelled else ""
        else:
            progress, now_text = (-1.0 if job.progress is None else job.progress), job.detail
        values = {COL_MARK: mark, COL_TITLE: job.title, COL_NOW: now_text, COL_STARTED: human_time(job.started),
                  COL_STATUS: status}
        for col, text in values.items():
            if item.text(col) != text:
                item.setText(col, text)
        item.setData(COL_PROGRESS, PROGRESS_ROLE, progress)
        item.setData(COL_PROGRESS, SORT_ROLE, progress)                 # (sorting: by value, not by text)
        item.setData(COL_STARTED, SORT_ROLE, job.started)
        for col in (COL_MARK, COL_STATUS):
            item.setForeground(col, QColor(pal.get(colour, "#888888")))
        if job.finished and job.error and not job.cancelled:
            item.setForeground(COL_NOW, QColor(pal.get("error", "#e06c75")))
        item.setToolTip(COL_NOW, now_text)
        tip = job.title + ("\nDouble-click to open its transfer window" if job.kind == "transfer" else "")
        item.setToolTip(COL_TITLE, tip)

    def _tick(self) -> None:
        now = time.time()
        for job in self.ctx.jobs.running():
            item = self._items.get(job.id)
            if item is not None:
                self._fill(item, job, now)
        self.tree.viewport().update()                  # busy bars move

    # ==================================================================
    # Actions
    # ==================================================================
    @staticmethod
    def _id_of(item: Optional[QTreeWidgetItem]) -> Optional[int]:
        return item.data(COL_MARK, JOB_ROLE) if item is not None else None

    def _job(self, item: Optional[QTreeWidgetItem]) -> Optional[Job]:
        job_id = self._id_of(item)
        return next((j for j in self.jobs() if j.id == job_id), None)

    def selected_jobs(self) -> List[Job]:
        return [j for j in (self._job(i) for i in self.tree.selectedItems()) if j is not None]

    def cancel_selected(self) -> None:
        for job in self.selected_jobs():
            if not job.finished:
                job.token.cancel()

    def _open(self, item: QTreeWidgetItem) -> None:
        job = self._job(item)
        if job is not None and job.kind == "transfer":
            self.ctx.commands.open_transfers()
        elif job is not None and job.kind == "compress":
            self.ctx.compress_ui.show()

    def _update_buttons(self) -> None:
        self.cancel_btn.setEnabled(any(not j.finished for j in self.selected_jobs()))
        self.clear_btn.setEnabled(bool(self.ctx.jobs.recent))

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        job = self._job(item)
        if job is None:
            return
        menu = QMenu(self)
        if not job.finished:
            menu.addAction("Cancel").triggered.connect(lambda: job.token.cancel())
        if job.kind == "transfer":
            menu.addAction("Show in the transfer window").triggered.connect(self.ctx.commands.open_transfers)
        menu.addSeparator()
        menu.addAction("Clear finished").triggered.connect(lambda: self.ctx.jobs.clear_finished())
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # ==================================================================
    # What the tab bar asks
    # ==================================================================
    @property
    def progress(self) -> Optional[float]:
        """0..1 while operations with a known progress run (their average), else None."""
        known = [j.progress for j in self.ctx.jobs.running() if j.progress is not None]
        return sum(known) / len(known) if known else None

    def focus_view(self) -> None:
        self.tree.setFocus()

    def shutdown(self) -> None:
        self._ticker.stop()
        super().shutdown()
