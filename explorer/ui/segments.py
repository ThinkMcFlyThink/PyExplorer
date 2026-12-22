"""Segments - a row of buttons of which one is on: what a list shows, one of a few ways to do something. (Two
rows, where there is no room for one.)"""
from __future__ import annotations

from typing import Dict, List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QPushButton

from .flow import Flow


class Segments(Flow):
    """A row of buttons, one of them on (the Show filter)."""
    chosen = Signal(str)

    def __init__(self, items: List[tuple], parent=None) -> None:
        super().__init__(parent)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: Dict[str, QPushButton] = {}
        for key, label in items:
            b = QPushButton(label, self)
            b.setAutoDefault(False)                          # (in a dialog, Return stays with the button that does the work)
            b.setCheckable(True)
            b.setProperty("key", key)
            b.clicked.connect(lambda _c=False, k=key: self.chosen.emit(k))
            self.group.addButton(b)
            self.buttons[key] = b
        self.fill(list(self.buttons.values()))

    @property
    def current(self) -> str:
        """The key of the one that is on ("": none)."""
        return next((key for key, b in self.buttons.items() if b.isChecked()), "")

    def clear(self) -> None:
        """None of them on (a filter shown some other way)."""
        self.group.setExclusive(False)
        for b in self.buttons.values():
            b.setChecked(False)
        self.group.setExclusive(True)

    def set_current(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def set_label(self, key: str, text: str) -> None:
        if key in self.buttons:
            self.buttons[key].setText(text)
