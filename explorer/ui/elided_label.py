"""
Text that never moves the layout: labels that shorten what they show to the room they have, and never ask
for more. A plain QLabel wants its whole text's width, so a long path made its row - and with it the panel
or the window - wider, and everything beside it jumped while files went by.

    ElidedLabel(text)            A path in the text loses its START ("12 files · …/2024/IMG_0042.JPG"): its end
                                 says which file it is, and the words around it stay. Other text is shortened in
                                 the middle (or ``mode``). Lines ("\n") are shortened one by one.
    label.set_path("Now: ", p)   ...for a path that doesn't look like one ("2024/IMG_0042.JPG")
    PathLabel(path)              all of it is a path (or a name); right-click copies it whole
    fit(metrics, text, width)    ...and for code that paints (columns of a list: path_columns in views/cells.py)
    WrapLabel(text)              several lines, for text that should be read (and copied) whole
    reserve(button, "Pause", "Resume")     room for either text from the start

The whole text is in the tooltip whenever some of it doesn't show. tests/test_fixed_layout.py opens every
window with short and with very long paths, and checks that nothing in it moves.

Another text in a QLabel has the whole window laid out again: a millisecond, and 50 while a thread computes (the
layout asks Python 70 times, and waits for its turn each time). For a line that says which file is being read that
is nearly all the time there is. So these labels draw their text themselves, and ask for a layout only when they
need another height, or wish for another width.
"""
from __future__ import annotations

import re
from typing import List, Tuple
from unicodedata import bidirectional

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QFontMetrics, QGuiApplication, QKeySequence, QPainter
from PySide6.QtWidgets import QLabel, QMenu, QSizePolicy, QStyle

# A path inside a sentence: "/home/me", "~/x", "C:\\x", "\\\\server\\x", "sftp://host/x". It may hold spaces, so it
# ends where our texts go on: " · ", " → ", a closing quote or bracket at the end, two spaces, the line.
_PATH = re.compile(r"(?:(?<=^)|(?<=[\s“\"(]))(?:[A-Za-z]:[\\/]|\\\\|~?/|[a-z][a-z0-9+.-]*://)(?=\S)"
                   r".*?(?=\s[·→—]\s|\s\s|[”\")]*$)")

Parts = List[Tuple[str, bool]]                       # (text, is it a path)
LEFT, MIDDLE, RIGHT = Qt.TextElideMode.ElideLeft, Qt.TextElideMode.ElideMiddle, Qt.TextElideMode.ElideRight
_LEFT, _RIGHT, _TOP, _BOTTOM = Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight, Qt.AlignmentFlag.AlignTop, Qt.AlignmentFlag.AlignBottom


def split_paths(line: str) -> Parts:
    """"in /home/me · 4 items" -> [("in ", False), ("/home/me", True), (" · 4 items", False)]"""
    parts, at = [], 0
    for m in _PATH.finditer(line):
        if m.start() > at:
            parts.append((line[at:m.start()], False))
        if m.group():
            parts.append((m.group(), True))
        at = m.end()
    if at < len(line) or not parts:
        parts.append((line[at:], False))
    return parts


def _fit_parts(fm: QFontMetrics, parts: Parts, width: int, mode) -> str:
    whole = "".join(text for text, _ in parts)
    if fm.horizontalAdvance(whole) <= width:
        return whole
    wide = {i: fm.horizontalAdvance(text) for i, (text, is_path) in enumerate(parts) if is_path}
    if wide:
        room = width - sum(fm.horizontalAdvance(text) for text, is_path in parts if not is_path)
        shown = [text for text, _ in parts]
        for n, (i, w) in enumerate(sorted(wide.items(), key=lambda item: item[1])):     # (the longest gives most)
            share = room // (len(wide) - n)
            shown[i] = fm.elidedText(parts[i][0], LEFT, max(0, share))
            room -= min(w, share)
        text = "".join(shown)
        if room >= 0 and fm.horizontalAdvance(text) <= width + 1 and all(shown[i] for i in wide):
            return text
        # No room for the words, even: the paths keep their ends (two fifths of it at most), and the line loses its end.
        for i, w in wide.items():
            shown[i] = fm.elidedText(parts[i][0], LEFT, min(w, int(width * 0.4) // len(wide)))
        return fm.elidedText("".join(shown), RIGHT, width)
    return fm.elidedText(whole, mode, width)


def fit(fm: QFontMetrics, text: str, width: int, mode=MIDDLE) -> str:
    """One line of ``text`` in ``width`` pixels; paths in it are trimmed at their start."""
    return _fit_parts(fm, split_paths(text), max(0, int(width)), mode)


def _right_to_left(text: str) -> bool:
    """As Qt sees it: by the first letter that has a direction."""
    if text.isascii():
        return False
    return next((way != "L" for way in map(bidirectional, text) if way in ("L", "R", "AL")), False)


class ElidedLabel(QLabel):
    """(What QLabel itself has is a space for each line: that is how high it is. Without any text it may be a pixel
    less, and what is below it moved when the first text came.)"""

    def __init__(self, text: str = "", parent=None, objectName: str = "", mode=MIDDLE) -> None:    # noqa: N803
        super().__init__(" ", parent)
        if objectName:
            self.setObjectName(objectName)
        self._lines: List[Parts] = []
        self._full = self._shown = ""
        self._tip = ""
        self._asked = -1                               # the width it asked for last
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:              # noqa: N802
        text = text or ""
        if text != self._full:
            self._set(text, [split_paths(line) for line in text.split("\n")])
        self._fit()

    def set_path(self, before: str, path: str, after: str = "") -> None:
        """``path`` loses its start when there is no room for all; ``before`` and ``after`` stay."""
        text = f"{before}{path}{after}"
        if text != self._full:
            self._set(text, [[p for p in ((before, False), (path, True), (after, False)) if p[0]]])
        self._fit()

    def setToolTip(self, tip: str) -> None:            # noqa: N802
        """A tooltip of its own, shown always (else: the whole text, when some of it doesn't show)."""
        self._tip = tip or ""
        self._fit()

    def _set(self, text: str, lines: List[Parts]) -> None:
        if text.count("\n") != self._full.count("\n"):
            super().setText("\n".join(" " * (text.count("\n") + 1)))
        self._full, self._lines = text, lines
        self.setAccessibleName(text)                   # (for a screen reader)
        if self.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Ignored:
            # The width it asks for follows the text: the layout must ask again. (Shortened to the room it had,
            # an empty label stayed 4 px wide - the status bar's item count showed nothing.)
            asked, self._asked = self._asked, self.sizeHint().width()
            if asked != self._asked:
                self.updateGeometry()

    def text(self) -> str:
        return self._full

    def shown_text(self) -> str:
        return self._shown

    def _room(self, where) -> QRect:
        """Where the text goes (``where``: its alignment). As in QLabel: with a frame it keeps away from that a little."""
        room = self.contentsRect()
        gap = self.indent()
        if gap < 0 and self.frameWidth():
            gap = self.fontMetrics().horizontalAdvance("x") // 2
        if gap > 0:
            room.adjust(gap if where & _LEFT else 0, gap if where & _TOP else 0, -gap if where & _RIGHT else 0, -gap if where & _BOTTOM else 0)
        return room

    def _fit(self) -> None:
        width = max(0, self._room(self.alignment()).width())
        fm = self.fontMetrics()
        shown = "\n".join(_fit_parts(fm, parts, width, self._mode) for parts in self._lines)
        if shown != self._shown:
            self._shown = shown
            self.update()
        tip = self._tip or (self._full if shown != self._full else "")
        if tip != self.toolTip():
            super().setToolTip(tip)

    def paintEvent(self, event) -> None:               # noqa: N802
        super().paintEvent(event)                      # (what is behind the text)
        text = self._shown
        if text:
            back = _right_to_left(text)
            where = QStyle.visualAlignment(Qt.LayoutDirection.RightToLeft if back else Qt.LayoutDirection.LeftToRight, self.alignment())
            how = Qt.TextFlag.TextExpandTabs | (Qt.TextFlag.TextForceRightToLeft if back else Qt.TextFlag.TextForceLeftToRight)
            self.style().drawItemText(QPainter(self), self._room(where), where.value | how.value, self.palette(), self.isEnabled(),
                                      text, self.foregroundRole())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._asked = -1
            self._fit()

    def minimumSizeHint(self) -> QSize:               # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:                      # noqa: N802
        widest = max((self.fontMetrics().horizontalAdvance(line) for line in self._full.split("\n")), default=0)
        return QSize(min(widest + 4, 600), super().sizeHint().height())


class PathLabel(ElidedLabel):
    """A path, or a name: what doesn't fit goes from its start, and a right-click copies it whole."""

    def __init__(self, text: str = "", parent=None, objectName: str = "") -> None:   # noqa: N803
        super().__init__(text, parent, objectName, LEFT)

    def setText(self, text: str) -> None:              # noqa: N802
        text = text or ""
        if text != self._full:
            self._set(text, [[(line, True)] for line in text.split("\n")])
        self._fit()

    def contextMenuEvent(self, event) -> None:
        if self._full:
            menu = QMenu(self)
            menu.addAction("Copy").triggered.connect(lambda: QGuiApplication.clipboard().setText(self._full))
            menu.exec(event.globalPos())


_LONG = re.compile(r"\S{40,}")


def breakable(text: str) -> str:
    """For text that wraps over lines (a message box): a long path or name may break anywhere, so it doesn't make
    the window as wide as itself. (Invisible characters, so not for text that gets copied.)"""
    return _LONG.sub(lambda m: "\u200b".join(re.findall(r".{1,12}", re.sub(r"([/\\_.-])", "\\1\u200b", m.group()))), text)


class WrapLabel(QLabel):
    """Text over several lines that can be selected. A long name or path in it may break anywhere instead of making
    the panel as wide as itself; copied, it is the plain text again."""
    _ZERO = "\u200b"

    def __init__(self, text: str = "", parent=None, objectName: str = "") -> None:   # noqa: N803
        super().__init__("", parent)
        if objectName:
            self.setObjectName(objectName)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:              # noqa: N802
        super().setText(breakable(text or ""))

    def text(self) -> str:
        return super().text().replace(self._ZERO, "")

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.hasSelectedText():
            self._copy()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        copy = menu.addAction("Copy")
        copy.setEnabled(bool(self.hasSelectedText() or self.text()))
        copy.triggered.connect(self._copy)
        menu.exec(event.globalPos())

    def _copy(self) -> None:
        text = self.selectedText().replace(self._ZERO, "").replace("\u2029", "\n").replace("\u2028", "\n")
        QGuiApplication.clipboard().setText(text or self.text())


def reserve(widget, *texts: str) -> None:
    """Room for the longest of ``texts``, so that going from one to another moves nothing beside it."""
    now = widget.text()
    widest = 0
    for text in texts:
        widget.setText(text)
        widest = max(widest, widget.sizeHint().width())
    widget.setText(now)
    widget.setMinimumWidth(widest)
