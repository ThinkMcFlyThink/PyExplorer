"""
ElidedLabel - a one-line label that shortens its text with "…" to the room it
has, and never asks for more. A plain QLabel wants its whole text's width: a long
message or subtitle (a file name, a path) made its bar - and so the panel or the
whole window - wider. The full text is in the tooltip when it doesn't fit.
Several lines ("\n"): each is shortened on its own.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent=None, objectName: str = "",           # noqa: N803
                 mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle) -> None:
        super().__init__("", parent)
        if objectName:
            self.setObjectName(objectName)
        self._full = ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:              # noqa: N802
        text = text or ""
        if text != self._full:
            self._full = text
            # The size it asks for follows the text (sizeHint): the layout must ask again.
            # (Shortened to the room it had, an empty label stayed 4 px wide - the status
            # bar's item count showed nothing.)
            self.updateGeometry()
        self._fit()

    def text(self) -> str:
        return self._full

    def full_text(self) -> str:
        return self._full

    def _fit(self) -> None:
        width = max(0, self.width())
        fm = self.fontMetrics()
        shown = "\n".join(fm.elidedText(line, self._mode, width) for line in self._full.split("\n"))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def minimumSizeHint(self) -> QSize:               # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:                      # noqa: N802
        widest = max((self.fontMetrics().horizontalAdvance(line) for line in self._full.split("\n")), default=0)
        return QSize(min(widest + 4, 600), super().sizeHint().height())
