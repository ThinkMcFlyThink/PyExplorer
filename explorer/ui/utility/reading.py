"""
ReadingTab - the base for utilities that read folders before they have something to show: Disk
usage, Duplicates and Sync. What they share:

    * a start page ("See what takes up the space in /home/me", and a button) until something was read
    * while it reads: a progress row with what it is doing now, and Cancel
    * Rescan in the header
    * reading a folder's tree, shared with Search (read_tree)

A subclass builds ``self.page`` (what is shown once there is something) and calls

    token = self.begin("Starting…")       before work goes to a worker thread; it is this token's work
    self.reporter(token)                  a function for the worker: say what it is doing
    if not self.ended(token): return      first thing when its result arrives: it was cancelled, or
                                          newer work has taken over
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ...core.tasks import CancelToken
from ...services.disk_usage import load_tree
from ..elided_label import ElidedLabel
from .base import UtilityTab


class ReadingTab(UtilityTab):
    START = "Scan"                                # the button of the start page
    CHOOSE = "Change folder…"
    AGAIN, AGAIN_TIP = "Rescan", ""

    def build(self, body: QVBoxLayout) -> None:
        self._token: Optional[CancelToken] = None
        self._scanning = False
        choose = QPushButton(self.CHOOSE, self.header)
        choose.clicked.connect(self._choose)
        self.rescan_btn = QPushButton(self.AGAIN, self.header)
        self.rescan_btn.setToolTip(self.AGAIN_TIP)
        self.rescan_btn.clicked.connect(self.rescan)
        self.header.buttons.addWidget(choose)
        self.header.buttons.addWidget(self.rescan_btn)

        self.progress_row = QWidget(self)
        row = QHBoxLayout(self.progress_row)
        row.setContentsMargins(12, 6, 12, 6)
        self.bar = QProgressBar(self, minimum=0, maximum=0, textVisible=False)
        self.bar.setFixedWidth(160)
        self.progress_label = ElidedLabel("", self, objectName="Dim")      # (a long path never moves the row)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.bar)
        row.addWidget(self.progress_label, 1)
        row.addWidget(self.cancel_btn)
        self.progress_row.hide()
        body.addWidget(self.progress_row)

        self.idle = QWidget(self)
        column = QVBoxLayout(self.idle)
        column.addStretch(1)
        self.idle_label = ElidedLabel("", self.idle, objectName="Dim")
        self.idle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.start_btn = QPushButton(self.START, self.idle)
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(lambda: self.start())
        column.addWidget(self.idle_label)
        column.addWidget(self.start_btn, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch(1)
        body.addWidget(self.idle, 1)

        self.page = self.build_page()
        self.page.hide()
        body.addWidget(self.page, 1)

    # -- for subclasses ----------------------------------------------------------------
    def build_page(self) -> QWidget:
        raise NotImplementedError

    def has_result(self) -> bool:
        """Is there something to show (from before)?"""
        raise NotImplementedError

    def start(self) -> None:
        raise NotImplementedError

    def rescan(self) -> None:
        raise NotImplementedError

    def _choose(self) -> None:
        raise NotImplementedError

    def cancelled(self) -> None:
        """Cancel was pressed. (What was on show stays; with nothing on show, the start page is back.)"""

    # -- the parts ---------------------------------------------------------------------
    def show_idle(self, text: str) -> None:
        """The start page with ``text`` - or the result, if there is one."""
        self.idle_label.setText(text)
        self.idle.setVisible(not self.has_result())
        self.page.setVisible(self.has_result())
        self.updated()

    def show_page(self) -> None:
        self.idle.hide()
        self.page.show()

    def start_soon(self, state: dict) -> None:
        """For restore(): opened to do its work at once, not just reopened with the session."""
        if state.get("scan"):
            QTimer.singleShot(0, lambda: self.start())

    def folder_here(self) -> str:
        """The folder of the tab it was opened from, else home."""
        tab = self.ctx.commands.active_tab() if self.ctx.commands else None
        folder = getattr(tab, "current_folder", None) if tab is not None and tab is not self else None
        return folder or os.path.expanduser("~")

    # -- one piece of background work at a time ------------------------------------------------
    def begin(self, text: str = "") -> CancelToken:
        """Without ``text`` nothing is shown: for work that takes a moment only."""
        if self._token is not None:
            self._token.cancel()
        self._token = CancelToken()
        self._scanning = bool(text)
        self.progress_label.setText(text)
        self.progress_row.setVisible(bool(text))
        self.rescan_btn.setEnabled(not text)
        if text:
            self.idle.hide()
        return self._token

    def reporter(self, token: CancelToken) -> Callable[[str], None]:
        post = self.ctx.dispatcher.post
        return lambda text: post(self._progress, token, text)

    def _progress(self, token: CancelToken, text: str) -> None:
        if token is self._token and self._scanning:
            self.progress_label.setText(text)

    def ended(self, token: CancelToken) -> bool:
        if token is not self._token or token.cancelled:
            return False
        self._stopped()
        return True

    def _stopped(self) -> None:
        self._scanning = False
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
        if self._scanning:
            self._stopped()
            self.cancelled()

    def read_tree(self, root: str, token: CancelToken, report: Callable[[str], None], fresh: bool = False,
                  updating: bool = False):
        """(Worker thread) services/disk_usage.load_tree, through the search indexes if Settings says so."""
        search = getattr(self.ctx, "search", None)
        shared = search is not None and self.ctx.settings.get("usage.share_index", True)
        return load_tree(self.ctx.vfs.resolve(root), root, token, search.indexes if shared else None, report, fresh,
                         updating)

    def shutdown(self) -> None:
        self.cancel()
        super().shutdown()
