"""
What the Duplicates pages share: the theme's colours for what happens to a file, the
"test build" notice shown instead of changing anything, and a few small widgets.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from PySide6.QtCore import QRect, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from ...core.formatting import human_size
from ...services import duplicates as dup
from .. import dialogs
from ..themes import best_text_on, ensure_contrast, mix

KIND_LABELS = {
    "identical": ("=", "Identical"),
    "ignoring": ("≈", "Identical (ignored files differ)"),
    "contained": ("⊂", "One contains the other"),
    "similar": ("~", "Similar"),
    "inside": ("↳", "Copy nested inside"),
    "shared": ("◫", "Parent folders partly match"),
}


def colours(pal: Dict[str, str]) -> Dict[str, str]:
    """What happens to a file, in the current theme's colours."""
    bg, fg = pal.get("bg", "#1e1e1e"), pal.get("fg", "#dddddd")
    surface = pal.get("surface", "#252526")
    accent = pal.get("accent", "#3d8ee8")
    warn = ensure_contrast(pal.get("ansi_yellow", "#d7a13a"), bg, 2.2, fg)
    out = {
        "same": mix(surface, accent, 0.22),                  # already there
        "copy": accent,                                      # copied in
        "diff": warn,                                        # the copies differ
        "ign": pal.get("surface2", "#333333"),               # ignored
        "dim": mix(bg, surface, 0.55),                       # not what the Show filter shows
        "keep_fill": mix(bg, accent, 0.26),                  # a version that is kept (table cell)
        "keep_line": accent,
        "missing": pal.get("fg_dim", "#888888"),
        "folder_row": mix(bg, fg, 0.06),
        "frame": pal.get("line_soft") or pal.get("border", "#555555"),
        "frame_fill": surface,
        "warn": warn,
        "accent": accent,
        "fg": fg,
        "fg_dim": pal.get("fg_dim", "#999999"),
        "bg": bg,
        "track": pal.get("border", "#444444"),
    }
    out["moved"] = mix(out["same"], accent, 0.5)                # the same content, elsewhere (renamed / moved)
    out["moved_text"] = ensure_contrast(mix(accent, out["fg_dim"], 0.5), bg, 3.0, fg)
    for key in ("same", "copy", "diff", "ign", "dim", "moved"):
        out[key + "_ink"] = best_text_on(out[key])
    return out


def test_build_notice(parent, title: str, what: str) -> None:
    """Shown instead of making a change while changes are switched off (services/duplicates.CHANGES_ENABLED)."""
    dialogs.info(parent, f"{title} - test build",
                 f"{what}\n\nThis is a test build: changes are switched off, so nothing was copied, moved, linked "
                 "or deleted.")


def guarded(parent, title: str, what: str, run) -> None:
    """``run()`` the change if changes are enabled (after a confirmation); otherwise say what it would do."""
    if not dup.CHANGES_ENABLED:
        test_build_notice(parent, title, what)
        return
    if dialogs.confirm(parent, title, what, ok_text=title, danger=True):
        run()


def short_date(stamp: float) -> str:
    return time.strftime("%d %b %y", time.localtime(stamp)).lstrip("0") if stamp else ""


def long_date(stamp: float) -> str:
    return time.strftime("%d %b %Y %H:%M", time.localtime(stamp)).lstrip("0") if stamp else ""


def size_text(n: int) -> str:
    return human_size(n)


class Bar(QWidget):
    """A small square bar: how much of something (the theme's accent on its border colour)."""

    def __init__(self, ctx, parent=None, height: int = 10) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.fraction = 0.0
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_fraction(self, value: float) -> None:
        self.fraction = max(0.0, min(1.0, value))
        self.update()

    def paintEvent(self, event) -> None:
        pal = self.ctx.theme.palette
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(pal.get("border", "#444")))
        fill = QColor(pal.get("accent", "#3d8ee8"))
        fill.setAlphaF(0.75)
        p.fillRect(QRect(0, 0, round(self.width() * self.fraction), self.height()), fill)


class Segments(QWidget):
    """A row of buttons, one of them on (the Show filter)."""
    chosen = Signal(str)

    def __init__(self, items: List[tuple], parent=None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: Dict[str, QPushButton] = {}
        for key, label in items:
            b = QPushButton(label, self)
            b.setCheckable(True)
            b.setProperty("key", key)
            b.clicked.connect(lambda _c=False, k=key: self.chosen.emit(k))
            self.group.addButton(b)
            row.addWidget(b)
            self.buttons[key] = b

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


class Swatch(QLabel):
    """A legend entry: a small square of a colour and its words."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self._text = text
        self._colour = "#888888"
        self._outline = ""
        self.setText(text)
        self.setIndent(18)

    def set_colour(self, colour: str, outline: str = "") -> None:
        self._colour, self._outline = colour, outline
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        r = QRect(2, (self.height() - 10) // 2, 10, 10)
        p.fillRect(r, QColor(self._colour))
        if self._outline:
            p.setPen(QColor(self._outline))
            p.drawRect(r.adjusted(0, 0, -1, -1))


def kind_text(kind: str, copies: int = 2, ignored: int = 0) -> str:
    symbol, label = KIND_LABELS.get(kind, ("", kind))
    label = label.format(n=ignored)
    if copies > 2 and kind not in ("shared", "inside"):
        label += f" ×{copies}"
    return f"{symbol}  {label}"


def element(text: str, parent=None, dim: bool = False) -> QLabel:
    label = QLabel(text, parent, objectName="Dim" if dim else "")
    return label


def optional(value: Optional[str], default: str = "") -> str:
    return value if value else default
