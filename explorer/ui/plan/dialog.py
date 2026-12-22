"""
PlanDialog - what will happen, before it does: a tool's choices, the list (view.py), what is worth a second look,
and Run. The sync review, the Extract dialog and the merge of folders are this, each with its own choices.

    dialog = PlanDialog(parent, ctx, "Merge", "merge", (NEW, OVERWRITE, DELETE), line_of)
    dialog.work_out(lambda: [(title, rows), ...])          in a worker thread; the list fills when it is there
    if dialog.exec() == dialog.DialogCode.Accepted: ...
"""
from __future__ import annotations

from typing import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QPushButton, QVBoxLayout

from ...core import pace
from ..elided_label import WrapLabel
from ..file_rows import file_row
from ..goes_first import GoesFirst
from ..qt_bridge import qt_schedule
from .view import Line, PlanView, RunBar


class PlanDialog(GoesFirst, QDialog):
    def __init__(self, parent, ctx, title: str, key: str, kinds: Sequence[str], line_of: Callable[[object], Line],
                 tree: bool = True, renames: bool = False) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle(title)
        self.resize(820, 600)
        self._turn = 0                                       # (which working out is the last one asked for)
        self._ready = False
        column = QVBoxLayout(self)
        column.setSpacing(10)
        self.options = QVBoxLayout()                         # what can be chosen: filled by the tool
        self.options.setSpacing(8)
        column.addLayout(self.options)
        self.view = PlanView(ctx, key, kinds, line_of, tree, renames=renames, parent=self)
        self.view.menu_wanted.connect(self._menu)
        column.addWidget(self.view, 1)
        self.note = WrapLabel("", self)                      # what is worth knowing
        self.note.hide()
        column.addWidget(self.note)
        self.sure = QCheckBox("", self)                      # for what can't be meant lightly: it has to be ticked
        self.sure.toggled.connect(lambda _on: self.update_run())
        self.sure.hide()
        column.addWidget(self.sure)
        self.bar = RunBar(self)
        self.bar.row.setContentsMargins(0, 4, 0, 0)
        self.bar.setObjectName("")
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        self.bar.add(cancel)
        self.bar.run.connect(self.accept)
        column.addWidget(self.bar)
        self.view.list.setFocus()                            # (else Cancel has it, and Return, once Run is off for a moment)

    # -- the plan -------------------------------------------------------------------------------------------
    def work_out(self, make: Callable[[], Sequence], then: Callable[[], None] = lambda: None) -> None:
        """``make()`` -> the groups of rows; ``then``, here, just before they are shown. What was asked for before
        is forgotten."""
        self._turn += 1
        turn, arranged = self._turn, self.view.arranged
        self._ready = False
        self.bar.say("Working it out…")
        self.ctx.runner.submit(lambda: arranged(make()), pool="misc",
                               on_done=lambda top: self._worked_out(turn, top, then), on_error=lambda exc: self._failed(turn, exc))

    def _worked_out(self, turn: int, top, then: Callable[[], None]) -> None:
        if turn == self._turn:
            self._ready = True
            then()
            self.view.show_plan(top)
            self.update_run()

    def _failed(self, turn: int, exc) -> None:
        if turn == self._turn:
            self.bar.say(str(exc))

    def _menu(self, rows: list, pos) -> None:
        """To look at them before anything happens to them."""
        files = [file_row(line.path, line.is_dir, line.size or 0) for line in map(self.view.model.line_of, rows) if line.path]
        if files:
            self.ctx.commands.show_context_menu(self, pos, files, look=True)

    # -- may it run? -----------------------------------------------------------------------------------------
    def why_not(self) -> str:
        """A reason why it can't be started, or ""."""
        return ""

    def more(self) -> str:
        """What else is to be said beside what it comes to."""
        return ""

    def always(self) -> bool:
        """Is there a point in running it when nothing changes?"""
        return False

    def update_run(self) -> None:
        if not self._ready:
            return
        self.bar.show_counts(self.view.counts, self.view.to_copy, self.more(), self.why_not(),
                             self.sure.isHidden() or self.sure.isChecked(), self.always())

    def ask_to_be_sure(self, text: str) -> None:
        """Run stays off until this is ticked ("" = nothing to ask)."""
        self.sure.setText(text)
        self.sure.setVisible(bool(text))
        self.update_run()

    def say(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self.bar.button.isEnabled():
            return                                           # (nothing to run: Return does nothing)
        super().keyPressEvent(event)

    def done(self, result: int) -> None:                     # noqa: A003
        self._turn += 1                                      # (what is still being worked out is for nobody)
        super().done(result)
        pace.tidy(qt_schedule)
