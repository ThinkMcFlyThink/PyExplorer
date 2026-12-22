"""
The small eject button (⏏) at the end of a mounted drive's row, in the sidebar
and the Computer view - like Nemo, Nautilus and Finder. It shows that the
drive is mounted and can be unmounted; clicking it unmounts the drive (and
for USB sticks / discs, also powers it off: "Eject"). Drives that aren't
mounted have no button and a dimmed name.

    rect = button_rect(row_rect, side_for(font_metrics))      # rows (sidebar, Details, List)
    rect = corner_rect(item_rect, side)                       # Icons view: top-right corner
    paint(painter, rect, palette, hovered, selected)
    text = elide_before(text, text_rect, rect, font_metrics)   # the name stops before the button
    class List(EjectButtons, QListView)                       # the mouse on them

Which rows get a button (the drive's Device.can_unmount) is for the views to say.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter

from . import symbols

MARGIN = 6          # from the row's right edge
GAP = 4             # between the name and the button


class EjectButtons:
    """For a list with such buttons: which one is under the mouse, and a click on one. Its mouse handlers call this."""
    _eject_hover: Optional[str] = None           # the drive whose button is under the mouse
    _eject_pressed = False                       # a click on one: its release is ours too

    def _eject_at(self, pos) -> Optional[str]:
        """Path of the drive whose button is at ``pos`` (viewport coordinates)."""
        raise NotImplementedError

    def _eject_over(self, path: Optional[str]) -> None:
        """The mouse is over the button of ``path`` now (None: over no button)."""
        if path != self._eject_hover:
            self._eject_hover = path
            self.viewport().update()

    def _eject_press(self, event) -> bool:
        """Was that press on a button? Then it isn't passed to Qt: no selection, no "open" on release."""
        path = self._eject_at(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None
        if not path:
            return False
        self._eject_pressed = True
        self.ctx.commands.press_eject_button(path)
        event.accept()
        return True


def side_for(fm: QFontMetrics) -> int:
    """The button is a square about one text line tall."""
    return max(16, fm.height() + 2)


def button_rect(row: QRect, side: int) -> QRect:
    """At the right end of a row, centred on its height (where the name is drawn)."""
    return QRect(row.right() - MARGIN - side + 1, row.top() + (row.height() - side) // 2, side, side)


def corner_rect(item: QRect, side: int) -> QRect:
    """Icons view: the item's top-right corner."""
    return QRect(item.right() - MARGIN - side + 1, item.top() + MARGIN // 2, side, side)


def elide_before(text: str, text_rect: QRect, button: QRect, fm: QFontMetrics) -> str:
    """``text`` shortened with "…" so it ends before the button."""
    room = button.left() - GAP - text_rect.left()
    if room <= 0:
        return ""
    return text if fm.horizontalAdvance(text) <= room else fm.elidedText(text, Qt.TextElideMode.ElideRight, room)


def paint(painter: QPainter, rect: QRect, palette: dict, hovered: bool = False, selected: bool = False) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if hovered:
        back = QColor(palette.get("select_fg" if selected else "fg", "#888888"))
        back.setAlphaF(0.16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(back)
        painter.drawRoundedRect(QRectF(rect), 4, 4)
    if selected:
        color = QColor(palette.get("select_fg", "#ffffff"))
    else:
        color = QColor(palette.get("fg" if hovered else "fg_dim", "#888888"))
    inset = max(2.0, rect.width() * 0.18)
    symbols.draw(painter, QRectF(rect).adjusted(inset, inset, -inset, -inset), "eject", color)
    painter.restore()
