"""
TerminalColoursPage - the terminal's colours (Settings -> Window -> Terminal -> Colours).

    COLOURS
    ┌──────────────────────────────────────────────────────────┐
    │  you@computer:~/Projects$ ls          <- a preview, drawn │
    │  docs/  photo.jpg  run.sh  notes.txt     in the colours   │
    │  Background ■  Text ■  Cursor ■  Selection ■              │
    │  Colours    ■ ■ ■ ■ ■ ■ ■ ■                               │
    │  Bright     ■ ■ ■ ■ ■ ■ ■ ■                               │
    │  ...                          [Use the theme's colours]   │
    └──────────────────────────────────────────────────────────┘

Every colour is the colour theme's until you choose one of your own: click a
swatch. A colour of your own has a ring; right-click it to go back to the
theme's. The theme's colours are the starting point of the colour picker, and
the ones you didn't change keep following the theme. Stored in
``terminal.colors`` (core/terminal_colors.py).
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QColorDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from ...core import terminal_colors as tc
from ...core.settings_schema import matches

KEY = "terminal.colors"
SAMPLE = [                     # the preview: (text, colour name, bold) runs, one list per line
    [("you@computer", "brightgreen", True), (":", "text", False), ("~/Projects", "brightblue", True),
     ("$ ", "text", False), ("ls", "text", False)],
    [("docs", "blue", True), ("/  ", "text", False), ("photo.jpg", "magenta", False), ("  ", "text", False),
     ("run.sh", "green", True), ("  notes.txt  ", "text", False), ("backup.zip", "red", True)],
    [("you@computer", "brightgreen", True), (":", "text", False), ("~/Projects", "brightblue", True),
     ("$ ", "text", False), ("git status", "text", False)],
    [("  modified:   ", "text", False), ("app.py", "red", False), ("    new file:   ", "text", False),
     ("tests.py", "green", False)],
    [("warning: ", "yellow", True), ("2 files are ", "text", False), ("selected", "text", False),
     (" here", "text", False), ("  # a comment", "brightblack", False)],
    [("you@computer", "brightgreen", True), (":", "text", False), ("~/Projects", "brightblue", True),
     ("$ ", "text", False)],
]


class _Preview(QWidget):
    """A few lines of a pretend terminal, drawn in the colours."""

    def __init__(self, page: "TerminalColoursPage") -> None:
        super().__init__(page)
        self.page = page
        self.setMinimumHeight(10)

    def sizeHint(self) -> QSize:
        line = self.fontMetrics().height() if self.font() else 16
        return QSize(420, line * len(SAMPLE) + 20)

    def paintEvent(self, event) -> None:
        scheme = self.page.scheme()
        font = self.page.ctx.theme.mono_font()
        self.setFont(font)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(scheme["background"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        fm = self.fontMetrics()
        line_h = fm.height()
        y = 10
        bold = self.font()
        bold.setBold(True)
        for row, runs in enumerate(SAMPLE):
            x = 12
            for text, colour, is_bold in runs:
                p.setFont(bold if is_bold else self.font())
                width = p.fontMetrics().horizontalAdvance(text)
                if text == "selected":                      # the selection colour, behind some text
                    p.fillRect(QRectF(x, y, width, line_h), QColor(scheme["selection"]))
                p.setPen(QColor(scheme[colour]))
                p.drawText(x, y + fm.ascent(), text)
                x += width
            if row == len(SAMPLE) - 1:                       # the cursor after the last prompt
                p.fillRect(QRectF(x, y, fm.horizontalAdvance("M"), line_h), QColor(scheme["cursor"]))
            y += line_h
        p.end()


class TerminalColoursPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.swatches: Dict[str, QToolButton] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("COLOURS", self, objectName="SettingGroup"))
        card = QFrame(self, objectName="SettingCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        inside = QVBoxLayout(card)
        inside.setContentsMargins(16, 14, 16, 14)
        inside.setSpacing(12)
        self.preview = _Preview(self)
        inside.addWidget(self.preview)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(8)
        row_main = QHBoxLayout()
        row_main.setSpacing(18)
        for name in ("background", "text", "cursor", "selection"):
            pair = QHBoxLayout()
            pair.setSpacing(6)
            pair.addWidget(QLabel(tc.LABELS[name], card))
            pair.addWidget(self._swatch(name, card))
            row_main.addLayout(pair)
        row_main.addStretch(1)
        inside.addLayout(row_main)
        for r, (title, names) in enumerate((("Colours", tc.BASIC), ("Bright", tuple("bright" + n for n in tc.BASIC)))):
            grid.addWidget(QLabel(title, card), r, 0)
            for c, name in enumerate(names):
                grid.addWidget(self._swatch(name, card), r, c + 1)
        grid.setColumnStretch(len(tc.BASIC) + 1, 1)
        inside.addLayout(grid)
        bottom = QHBoxLayout()
        self.help = QLabel("Every colour follows the colour theme until you choose one of your own: click it. "
                           "Yours have a ring - right-click one to give it back to the theme.", card,
                           objectName="SettingHelp")
        self.help.setWordWrap(True)
        bottom.addWidget(self.help, 1)
        self.reset_btn = QPushButton("Use the theme's colours", card)
        self.reset_btn.clicked.connect(self.use_theme_colours)
        bottom.addWidget(self.reset_btn, 0, Qt.AlignmentFlag.AlignBottom)
        inside.addLayout(bottom)
        layout.addWidget(card)
        self.refresh()

    # -- the colours -------------------------------------------------------------------
    def overrides(self) -> Dict[str, str]:
        value = self.ctx.settings.get(KEY, {}) or {}
        return {k: v for k, v in value.items() if k in tc.NAMES and tc.is_colour(v)}

    def scheme(self) -> Dict[str, str]:
        return tc.colours(self.ctx.theme.palette, self.overrides())

    def set_colour(self, name: str, colour) -> None:
        """``colour``: "#rrggbb" - or None for the theme's."""
        mine = self.overrides()
        if colour is None:
            mine.pop(name, None)
        else:
            mine[name] = colour.lower()
        self.ctx.settings.set(KEY, mine)
        self.refresh()

    def use_theme_colours(self) -> None:
        self.ctx.settings.set(KEY, {})
        self.refresh()

    # -- swatches ----------------------------------------------------------------------
    def _swatch(self, name: str, parent) -> QToolButton:
        button = QToolButton(parent, autoRaise=True)
        button.setIconSize(QSize(26, 20))
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.clicked.connect(lambda: self._choose(name))
        button.customContextMenuRequested.connect(lambda pos, b=button: self._menu(name, b, pos))
        self.swatches[name] = button
        return button

    def _choose(self, name: str) -> None:
        current = QColor(self.scheme()[name])
        colour = QColorDialog.getColor(current, self, f"Terminal colour: {tc.LABELS[name]}")
        if colour.isValid():
            self.set_colour(name, colour.name())

    def _menu(self, name: str, button: QToolButton, pos) -> None:
        menu = QMenu(self)
        menu.addAction("Choose a colour…").triggered.connect(lambda: self._choose(name))
        back = menu.addAction("Use the theme's colour")
        back.setEnabled(name in self.overrides())
        back.triggered.connect(lambda: self.set_colour(name, None))
        menu.exec(button.mapToGlobal(pos))

    @staticmethod
    def _icon(colour: str, mine: bool, ring: QColor) -> QIcon:
        pixmap = QPixmap(26, 20)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(ring, 2.0) if mine else QPen(QColor(128, 128, 128, 110), 1.0))
        p.setBrush(QColor(colour))
        p.drawRoundedRect(QRectF(1.5, 1.5, 23, 17), 4, 4)
        p.end()
        return QIcon(pixmap)

    def refresh(self) -> None:
        scheme, mine = self.scheme(), self.overrides()
        theirs = tc.theme_colours(self.ctx.theme.palette)
        ring = QColor(self.ctx.theme.palette.get("accent", "#3d8ee8"))
        for name, button in self.swatches.items():
            button.setIcon(self._icon(scheme[name], name in mine, ring))
            whose = "yours - right-click to use the theme's" if name in mine else "the theme's"
            button.setToolTip(f"{tc.LABELS[name]}: {scheme[name]} ({whose})" +
                              (f"\nThe theme's: {theirs[name]}" if name in mine else ""))
        self.reset_btn.setEnabled(bool(mine))
        self.preview.update()

    def filter(self, query: str) -> bool:
        return not query or matches(query, "terminal colours colors colour color background text cursor selection "
                                           "ansi palette scheme theme", *tc.LABELS.values())

    def on_theme(self) -> None:
        self.refresh()
