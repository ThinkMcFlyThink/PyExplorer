"""
Foot - the panel at the foot of a sync that runs, or has ended: how far it is and how fast, what is being done
now, and what can be done about it.

    Synchronising   8 of 12 files · 2.0 GB of 2.9 GB     about 10 s left   ┌ ■ copying ■ checking   268 MB/s ┐
    ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓██████████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░   │ ╱╲╱‾‾╲__╱‾‾‾‾                   │  [Details] [Pause] [Cancel]
    Checking “Harbour at dawn.mp4”: reading it back from B                 └─────────────────────────────────┘

What it says comes from the Run (live.py). Everything has its room from the start: nothing in it moves. When the
sync has ended, the middle button is what one would do next (a Step, from tab.py), and the last one compares again.
"""
from __future__ import annotations

from typing import Callable, NamedTuple, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout

from ...core.formatting import human_size
from ...core.transfer_model import PAUSED, RUNNING
from ..elided_label import ElidedLabel, reserve
from ..transfers.gauges import SpeedPlot, WorkBar
from . import live, look
from .live import Run

PLOT = (110, 300, 62)                                        # its width, at least and at most, and its height
WITH_PLOT, WITH_DETAILS, LEAST = 760, 620, 480               # px: narrower than that, the plot goes first, then Details
STEPS = ("Pause", "Resume", "Try again…", "Continue…", "Undo…", "888 to decide")


class Step(NamedTuple):
    """What to do next."""
    text: str
    tip: str
    do: Optional[Callable[[], None]]                         # (None: not just now)


class Foot(QFrame):
    again = Signal()                                         # compare again

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent, objectName="UtilityPanel")
        self.ctx = ctx
        self._run: Optional[Run] = None
        self._step: Optional[Step] = None
        self._was_over = False
        self._style = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(16)

        texts = QVBoxLayout()
        texts.setSpacing(5)
        line = self._line = QHBoxLayout()
        line.setSpacing(16)
        self.headline = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
        self.figures = ElidedLabel("", self, mode=Qt.TextElideMode.ElideRight)
        self.time = QLabel("", self)
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.headline)
        line.addWidget(self.figures, 1)
        line.addWidget(self.time)
        texts.addLayout(line)
        self.bar = WorkBar(ctx, self)
        texts.addWidget(self.bar)
        self.now = ElidedLabel("", self, objectName="Dim", mode=Qt.TextElideMode.ElideRight)
        texts.addWidget(self.now)
        row.addLayout(texts, 2)

        self.plot = SpeedPlot(ctx, self, shows_now=True)
        least, most, height = PLOT
        self.plot.setMinimumWidth(least)
        self.plot.setMaximumWidth(most)
        self.plot.setFixedHeight(height)
        row.addWidget(self.plot, 1)
        row.addStrut(height)                                 # (as high without it: in a narrow window it goes)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.details_btn = QPushButton("Details", self)
        self.details_btn.setToolTip("Every file, one by one: the Transfers window")
        self.details_btn.clicked.connect(lambda: self._run and self.ctx.transfer_ui.show(self._run.transfer))
        self.step_btn = QPushButton("Pause", self)
        self.step_btn.clicked.connect(self._do_step)
        policy = self.step_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.step_btn.setSizePolicy(policy)
        self.last_btn = QPushButton("Cancel", self)
        self.last_btn.clicked.connect(self._last)
        reserve(self.step_btn, *STEPS)
        reserve(self.last_btn, "Cancel", "Compare again")
        for b in (self.details_btn, self.step_btn, self.last_btn):
            buttons.addWidget(b)
        row.addLayout(buttons)
        self.restyle()

    def minimumSizeHint(self) -> QSize:
        return QSize(LEAST, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.plot.setVisible(self.width() >= WITH_PLOT)
        self.details_btn.setVisible(self.width() >= WITH_DETAILS)

    def restyle(self) -> None:
        """Another theme, or font."""
        self._style = ""
        self.headline.setStyleSheet("font-weight: bold;")
        self.headline.ensurePolished()                       # (else it is measured before it is bold)
        reserve(self.headline, live.SYNCHRONISING, live.PAUSED, live.CANCELLING)
        self._make_room(running=True)
        if self._run is not None:
            self.show_run(self._run, self._step)

    def _make_room(self, running: bool) -> None:
        """In the first line: while it runs for how far it is, and how long it will take; afterwards for how it went."""
        self.headline.setSizePolicy(QSizePolicy.Policy.Fixed if running else QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._line.setStretch(0, 0 if running else 1)
        self._line.setStretch(1, 1 if running else 0)
        if running:
            reserve(self.time, "about 23 h 55 min left")
        else:
            self.time.setMinimumWidth(0)

    def show_run(self, run: Run, step: Optional[Step] = None) -> None:
        """How far it is by now. ``step``: once it has ended, what to do next."""
        if self._run is None or run.over != self._was_over:
            self._was_over = run.over
            self._make_room(running=run.going)
        self._run, self._step = run, step
        t, paused = run.transfer, run.transfer.state == PAUSED
        text, ink = run.headline()
        self.headline.setText(text)
        style = f"font-weight: bold; color: {look.colours(self.ctx.theme.palette)[ink]};"
        if style != self._style:
            self._style = style
            self.headline.setStyleSheet(style)
        self.figures.setText(run.figures() if run.going else "")
        self.time.setText(run.time_text())
        self.bar.show_work(*t.shares)
        self.now.setText(run.now())
        if run.over:
            speed = f"average {human_size(t.average_speed)}/s" if t.done_bytes else ""
            self.plot.empty = "Too quick to draw" if t.done_bytes else ""
        else:
            speed = "" if paused or not t.done_bytes else f"{human_size(max(t.current_speed))}/s"
            self.plot.empty = SpeedPlot.EMPTY
        self.plot.set_samples(t.samples, 0.0, speed)
        if run.going:
            step = Step("Resume", "Go on with it", self._pause) if paused else \
                Step("Pause", "Leave it for now, and go on later", self._pause if t.state == RUNNING and not run.cancelling else None)
        self._step = step
        self.step_btn.setVisible(step is not None)
        if step is not None:
            self.step_btn.setText(step.text)
            self.step_btn.setToolTip(step.tip)
            self.step_btn.setEnabled(step.do is not None)
        self.last_btn.setText("Cancel" if run.going else "Compare again")
        self.last_btn.setToolTip("What is done stays done, the rest stays as it was" if run.going else "Read the folders again")
        self.last_btn.setEnabled(not run.cancelling)
        self.last_btn.setDefault(run.over)

    def _do_step(self) -> None:
        if self._step is not None and self._step.do is not None:
            self._step.do()

    def _pause(self) -> None:
        engine, t = self.ctx.transfers, self._run.transfer
        (engine.resume if t.state == PAUSED else engine.pause)(t)
        self.show_run(self._run)

    def _last(self) -> None:
        if self._run.going:
            self.ctx.transfers.cancel(self._run.transfer)
            self.show_run(self._run)
        else:
            self.again.emit()
