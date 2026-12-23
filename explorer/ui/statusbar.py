"""
StatusBar - item/selection counts on the left, background jobs (progress +
cancel) in the middle, free space and a zoom slider on the right.
It only listens to events; nothing calls it directly.

The job area keeps one width while a job runs (its text is shortened to fit), so
the bar doesn't jump about as file names and sizes change during a copy. A click
on it opens the Activity tab, which lists every operation running.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QSlider, QStatusBar, QToolButton,
                               QWidget)

from ..core.events import Topics
from ..core.formatting import human_size
from .elided_label import ElidedLabel as _ElidedLabel
from .views.registry import view_class


class _JobBox(QWidget):
    """The job area: clicking it (not its Cancel button) opens the Activity tab."""

    def __init__(self, on_click, parent=None) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to see every operation that is running (Activity)")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()
        super().mousePressEvent(event)


class StatusBar(QStatusBar):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setSizeGripEnabled(True)
        self.setContentsMargins(6, 0, 2, 0)          # text lines up with the sidebar's, not the window edge
        self.info = _ElidedLabel("", self)
        self.info.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.addWidget(self.info)
        self.message = _ElidedLabel("", self, objectName="Dim")         # (long messages never widen the window)
        self.addWidget(self.message, 1)

        self.job_box = _JobBox(lambda: ctx.commands.open_activity(), self)
        jrow = QHBoxLayout(self.job_box)
        jrow.setContentsMargins(0, 0, 0, 0)
        self.job_label = _ElidedLabel("", self.job_box)
        self.job_bar = QProgressBar(self.job_box, minimum=0, maximum=1000, textVisible=False)
        self.job_bar.setFixedWidth(160)
        self.job_cancel = QToolButton(self.job_box, text="Cancel", autoRaise=True)
        self.job_cancel.clicked.connect(self._cancel_job)
        for w in (self.job_label, self.job_bar, self.job_cancel):
            jrow.addWidget(w)
        self.addPermanentWidget(self.job_box)
        self.job_box.hide()

        self.space = QLabel("", self, objectName="Dim")
        self.space.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.addPermanentWidget(self.space)
        self.zoom = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom.setFixedWidth(110)
        self.zoom.setToolTip("Zoom (Ctrl + mouse wheel)")
        self.zoom.valueChanged.connect(self._on_zoom_slider)
        self.addPermanentWidget(self.zoom)

        self._job = None
        self._space_for = None
        self._message_timer = QTimer(self, singleShot=True, interval=6000, timeout=lambda: self.message.setText(""))
        bus = ctx.bus
        self._unsubs = [
            bus.subscribe(Topics.SELECTION_CHANGED, self._on_selection),
            bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, self._on_location),
            bus.subscribe(Topics.JOBS_CHANGED, self._on_job),
            bus.subscribe(Topics.STATUS_MESSAGE, self.show_message),
            bus.subscribe(Topics.ZOOM_CHANGED, lambda mode, level: self.sync_zoom()),
            bus.subscribe(Topics.VIEW_MODE_CHANGED, lambda mode: self.sync_zoom()),
            bus.subscribe(Topics.FORMAT_CHANGED, lambda **_: self._on_location(self._space_for or "")),
            bus.subscribe(Topics.THEME_CHANGED, lambda **_: self.apply_font()),
        ]
        self.destroyed.connect(lambda *_: [u() for u in self._unsubs])
        self.apply_font()
        self.sync_zoom()

    def apply_font(self) -> None:
        """The interface font (changed): the job text has room for about 46 characters, the free space for its
        longest text. So neither moves the rest when a name or a number gets longer."""
        self.job_label.setFixedWidth(self.job_label.fontMetrics().averageCharWidth() * 46)
        self.space.setMinimumWidth(self.space.fontMetrics().horizontalAdvance("88.8 GB free of 88.8 GB") + 4)

    def show_parts(self) -> None:
        """What is at its right end (Settings -> Window -> Layout)."""
        get = self.ctx.settings.get
        self.space.setVisible(bool(get("appearance.status_space", True)))
        self.zoom.setVisible(bool(get("appearance.status_zoom", True)))

    # -- selection / location ------------------------------------------------
    def _on_selection(self, tab=None) -> None:
        if tab is not None and tab is self.ctx.commands.active_tab():
            self.info.setText(tab.summary())

    def _on_location(self, path: str = "", **_) -> None:
        if path != self._space_for:
            self.space.setText("")                  # (same place: keep the old numbers until new ones come)
        self._space_for = path

        def done(usage) -> None:
            if usage and self._space_for == path:
                total, used, free = usage
                self.space.setText(f"{human_size(free)} free of {human_size(total)}")
        self.ctx.runner.submit(lambda: self.ctx.vfs.resolve(path).disk_usage(path), pool="misc",
                               on_done=done, on_error=lambda e: None)

    # -- messages --------------------------------------------------------------
    def show_message(self, text: str, level: str = "info", **_) -> None:
        style = f"color: {self.ctx.theme.palette.get('error' if level == 'error' else 'fg_dim')};"
        if style != self.message.styleSheet():            # (a new one is worked into the whole label)
            self.message.setStyleSheet(style)
        self.message.setText(text)
        self._message_timer.start()

    # -- jobs ------------------------------------------------------------------
    def _on_job(self, job=None) -> None:
        running = self.ctx.jobs.running()
        if not running:
            self._job = None
            self.job_box.hide()
            if job is not None and job.finished:
                if job.cancelled:
                    self.show_message(f"{job.title} — cancelled")
                elif job.error:
                    self.show_message(f"{job.title}: {job.error}", "error")
                else:
                    self.show_message(f"{job.title} — done")
            return
        self._job = j = running[-1]
        extra = f" (+{len(running) - 1} more)" if len(running) > 1 else ""
        self.job_label.set_path(f"{j.title}{extra}: ", j.detail or "")
        if j.progress is None:
            self.job_bar.setRange(0, 0)             # "busy" animation
        else:
            self.job_bar.setRange(0, 1000)
            self.job_bar.setValue(int(j.progress * 1000))
        self.job_box.show()

    def _cancel_job(self) -> None:
        if self._job is not None:
            self._job.token.cancel()

    # -- zoom slider -----------------------------------------------------------
    def sync_zoom(self) -> None:
        mode = self.ctx.settings.get("view.mode", "details")
        self.zoom.blockSignals(True)
        self.zoom.setRange(0, len(view_class(mode).ZOOM_SIZES) - 1)
        self.zoom.setValue(self.ctx.settings.get(f"view.zoom.{mode}", 1))
        self.zoom.blockSignals(False)

    def _on_zoom_slider(self, value: int) -> None:
        self.ctx.commands.set_zoom(value)
