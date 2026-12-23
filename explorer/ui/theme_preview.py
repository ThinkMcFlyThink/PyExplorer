"""
A small picture of PyExplorer in the colours of any theme, without switching to it.

    draw(painter, rect, ctx.theme.palette_of("nord"), font)

It is painted from the theme's palette (ui/themes.py): the toolbar, the sidebar, two tabs, a few files of which one
is selected, and the terminal with the theme's own colours. Sizes are fixed, so everything stays sharp: a wider
picture shows wider columns. Nothing in it is real.
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath

from . import symbols

HEIGHT = 154
RADIUS = 7
_TOP, _TAB, _ROW, _TERMINAL = 22, 17, 16, 20           # the heights of its parts
_PLACES = (("home", "Home"), ("folder", "Documents"), ("folder", "Pictures"), ("folder", "Music"))
_FILES = (("folder", "Letters", ""), ("folder", "Photos", ""), ("blue", "Report.pdf", "2.1 MB"),
          ("green", "Budget.xlsx", "84 KB"), ("magenta", "Song.flac", "31 MB"))
_SELECTED_PLACE, _SELECTED_FILE = 1, 2
_LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
_RIGHT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight


def outline(rect: QRect, by: float = 0.5) -> QPainterPath:
    """The picture's rounded shape (``by``: that much smaller on every side)."""
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect).adjusted(by, by, -by, -by), RADIUS, RADIUS)
    return path


def _folder(p: QPainter, x: int, y: int, color: str) -> None:
    p.fillRect(x, y + 1, 5, 2, QColor(color))
    p.fillRect(x, y + 2, 10, 7, QColor(color))


def _file(p: QPainter, x: int, y: int, page: str, color: str) -> None:
    p.fillRect(x + 1, y, 8, 10, QColor(page))
    p.fillRect(x + 1, y + 6, 8, 4, QColor(color))


def draw(p: QPainter, rect: QRect, pal: Dict[str, str], font: QFont) -> None:
    """The whole picture, in ``rect`` (HEIGHT high)."""
    small = QFont(font)
    small.setPixelSize(10)
    small.setBold(False)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setClipPath(outline(rect))
    p.setFont(small)
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()

    def fill(left: int, top: int, wide: int, high: int, key: str) -> None:
        p.fillRect(left, top, wide, high, QColor(pal[key]))

    def text(left: int, top: int, wide: int, high: int, words: str, key: str, align=_LEFT) -> None:
        p.setPen(QColor(pal[key]))
        p.drawText(QRect(left, top, wide, high), align | Qt.TextFlag.TextSingleLine, words)

    def symbol(left: int, top: int, name: str, key: str) -> None:
        symbols.draw(p, QRectF(left, top, 11, 11), name, QColor(pal[key]))
        p.setBrush(Qt.BrushStyle.NoBrush)

    # The toolbar: buttons (one that is on), and the search box.
    fill(x, y, w, h, "surface")
    for n, name in enumerate(("back", "forward", "up", "eye")):
        left = x + 9 + n * 18
        if name == "eye":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal["accent_soft"]))
            p.drawRoundedRect(QRectF(left - 3, y + 3, 17, 16), 3, 3)
        symbol(left, y + 6, name, "fg")
    p.setPen(QColor(pal["border"]))
    p.setBrush(QColor(pal["entry"]))
    p.drawRoundedRect(QRectF(x + w - 73.5, y + 4.5, 66, 13), 6.5, 6.5)
    text(x + w - 66, y + 4, 56, 14, "Search", "fg_dim")
    fill(x, y + _TOP, w, 1, "border")

    # The sidebar, with the folder you are in.
    top, side = y + _TOP + 1, max(82, w * 3 // 10)
    bottom = y + h - _TERMINAL
    for n, (kind, name) in enumerate(_PLACES):
        line = top + 6 + n * (_ROW + 1)
        chosen = n == _SELECTED_PLACE
        if chosen:
            fill(x, line, side, _ROW, "select")
        if kind == "home":
            symbol(x + 8, line + 2, kind, "fg")
        else:
            _folder(p, x + 8, line + 3, pal["folder"])
        text(x + 23, line, side - 25, _ROW, name, "select_fg" if chosen else "fg")
    left = x + side
    fill(left, top, 1, bottom - top, "border")
    left += 1

    # Two tabs, the first one open, and the files.
    room = x + w - left
    tab = min(72, room // 2)
    fill(left, top + _TAB, room, bottom - top - _TAB, "bg")
    fill(left, top + _TAB - 1, room, 1, "border")
    fill(left, top, tab, _TAB, "bg")
    fill(left, top, tab, 2, "accent")
    fill(left + tab, top, 1, _TAB, "border")
    text(left + 9, top + 1, tab - 10, _TAB - 1, "Documents", "fg")
    text(left + tab + 10, top + 1, room - tab - 10, _TAB - 1, "Music", "fg_dim")
    top += _TAB
    for n, (kind, name, size) in enumerate(_FILES):
        line = top + 3 + n * _ROW
        chosen = n == _SELECTED_FILE
        if chosen or n % 2:
            fill(left, line, room, _ROW, "select" if chosen else "alt_row")
        if kind == "folder":
            _folder(p, left + 9, line + 3, pal["folder"])
        else:
            _file(p, left + 9, line + 3, pal["page"], pal[f"ansi_{kind}"])
        text(left + 25, line, room - 75, _ROW, name, "select_fg" if chosen else "fg")
        text(left + room - 60, line, 52, _ROW, size, "select_fg" if chosen else "fg_dim", _RIGHT)

    # The terminal, with the colours the theme has for it.
    fill(x, bottom, w, _TERMINAL, "terminal_bg")
    fill(x, bottom, w, 1, "border")
    text(x + 9, bottom + 1, 40, _TERMINAL - 1, "~ $", "terminal_fg")
    p.setPen(Qt.PenStyle.NoPen)
    for n, name in enumerate(("red", "yellow", "green", "cyan", "blue", "magenta")):
        p.setBrush(QColor(pal[f"ansi_{name}"]))
        p.drawEllipse(QRectF(x + 34 + n * 14, bottom + 6.5, 8, 8))
    p.restore()
