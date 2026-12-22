"""What takes no part in a sync: the list of names, to be changed."""
from __future__ import annotations

from typing import List

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from ...services.sync.model import LEAVE_OUT


class LeaveOutDialog(QDialog):
    """One name a line."""

    def __init__(self, parent, names: List[str]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Leave out of the sync")
        self.resize(460, 420)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("One name a line. * stands for any text; a / at the end means folders only:\n"
                           "Thumbs.db     *.tmp     node_modules/     Website/cache/", self, objectName="Dim"))
        self.edit = QPlainTextEdit("\n".join(names), self)
        v.addWidget(self.edit, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.RestoreDefaults, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            lambda: self.edit.setPlainText("\n".join(LEAVE_OUT)))
        v.addWidget(buttons)

    def names(self) -> List[str]:
        return [line.strip() for line in self.edit.toPlainText().splitlines() if line.strip()]
