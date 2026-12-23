"""
TerminalWidget - draws a terminal screen and turns key presses into the
bytes a shell expects.

What programs send - text with codes for colours, cursor movement, erasing,
scrolling - becomes rows of letters in services/terminal_screen.py. Here:
  * the output is read a few milliseconds at a time (``feed``), however much of it
    comes, so that keys, the mouse and the rest of the window never wait for it;
  * the rows (and the scroll-back) are painted with QPainter, those that changed;
  * keys (arrows, Ctrl+C, Tab...) become what a terminal sends for them;
  * the mouse selects, Ctrl+Shift+C copies and Ctrl+Shift+V pastes.

It knows nothing about shells: ``on_input(text)``, ``on_resize(cols, rows)`` and
``on_read(letters)`` are set by the owner (terminal_pane.py).

A line has the same number for ever: they are counted from the first one the terminal ever
had, also while the oldest leave a full scroll-back.
"""
from __future__ import annotations

from collections import deque
from itertools import groupby
from operator import itemgetter
from time import perf_counter
from typing import Callable, Optional, Tuple
from unicodedata import bidirectional

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QGuiApplication, QKeySequence, QPainter, QRegion
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QMenu

from ..core import terminal_colors
from ..services.terminal_screen import BLANK, Look, Screen

AT_A_TIME = 0.004        # seconds of reading output before other events have their turn
PIECE = 2048             # letters read between two looks at the clock
MAX_COLOURS = 4096       # looks whose colours are remembered (24-bit colour output has millions)

KEYS = {
    Qt.Key.Key_Return: "\r", Qt.Key.Key_Enter: "\r", Qt.Key.Key_Backspace: "\x7f", Qt.Key.Key_Tab: "\t",
    Qt.Key.Key_Backtab: "\x1b[Z", Qt.Key.Key_Escape: "\x1b", Qt.Key.Key_Delete: "\x1b[3~",
    Qt.Key.Key_Insert: "\x1b[2~", Qt.Key.Key_Home: "\x1b[H", Qt.Key.Key_End: "\x1b[F",
    Qt.Key.Key_PageUp: "\x1b[5~", Qt.Key.Key_PageDown: "\x1b[6~",
}
ARROWS = {Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B", Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D"}
F_KEYS = {getattr(Qt.Key, f"Key_F{i}") for i in range(1, 25)}

Place = Tuple[int, int]         # (number of the line, column)
_letter, _look = itemgetter(0), itemgetter(1)


class _InOneGo(dict):
    """Which letters outside ASCII (box drawing, accents, Greek, Cyrillic...) can be drawn together
    with their neighbours: those that take exactly one cell in these fonts, and run from left to
    right. The others - from another font, mostly - are put into their cells one by one."""

    def __init__(self, fonts, cell: int) -> None:
        self._metrics = [QFontMetricsF(font) for font in fonts]
        self._cell = cell

    def __missing__(self, letter: str) -> bool:
        fits = bidirectional(letter) not in ("R", "AL", "AN") and all(
            abs(metrics.horizontalAdvance(letter) - self._cell) < 0.001 for metrics in self._metrics)
        self[letter] = fits
        return fits


class TerminalWidget(QAbstractScrollArea):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.on_input: Callable[[str], None] = lambda text: None
        self.on_resize: Callable[[int, int], None] = lambda cols, rows: None
        self.on_read: Callable[[int], None] = lambda letters: None      # so much of the output has been taken in
        self.line_mode = False                 # simple-shell back-end: we edit and echo the line
        self._line = ""
        self.cols, self.rows = 100, 24
        self.screen = Screen(self.cols, self.rows, keep=int(ctx.settings.get("terminal.scrollback", 5000)))
        # Programs ask the terminal where the cursor is ("ESC [6n") or what it is ("ESC [c"), and
        # the answer must reach the shell. Windows' console host (ConPTY) asks, and waits for the
        # answer before it places the cursor.
        self.screen.reply = self._reply
        self._waiting: deque = deque()         # output that isn't on the screen yet
        self._taken = 0                        # letters of its first text that are
        self._sel_start: Optional[Place] = None
        self._sel_end: Optional[Place] = None
        self._wheel = 0                        # what the wheel turned that didn't make a line yet
        self._follow = True                    # stick to the bottom while output arrives
        self._oldest = 0                       # the oldest line there is, as of the last look
        # What each row on screen shows, as last painted (see _refresh_rows): a row is
        # repainted only when what it should show differs. None: unknown, paint it.
        self._painted: list = []
        self._painted_first = 0
        self._repaint = QTimer(self, singleShot=True, interval=16, timeout=self._apply_output)
        self._more = QTimer(self, singleShot=True, interval=0, timeout=self._read_on)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        # Every pixel is painted here: lets Qt move the picture when lines scroll (_refresh_rows).
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.update_style()

    # ==================================================================
    # Look
    # ==================================================================
    def update_style(self) -> None:
        font = self.ctx.theme.mono_font()
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setKerning(False)
        # Every character must take exactly one whole-pixel cell, because the cursor, the
        # selection and each run of text are placed at column x cell width. A font's own
        # advance is often fractional (Consolas 9 pt on Windows: 6.6 px), so a line drawn
        # in one go drifted away from those positions: the cursor ended up a few characters
        # off the end of the prompt. Letter spacing rounds every advance to the cell.
        self.cell_w = max(1, round(QFontMetricsF(font).horizontalAdvance("M")))
        self._fonts = []                       # normal, bold, italic, both
        for bold, italic in ((False, False), (True, False), (False, True), (True, True)):
            face = QFont(font)
            face.setBold(bold)
            face.setItalic(italic)
            self._fit_to_cell(face)            # (bold faces can be a little wider)
            self._fonts.append(face)
        self._in_one_go = _InOneGo(self._fonts, self.cell_w)
        font = self._fonts[0]
        self.setFont(font)
        fm = QFontMetrics(font)
        self.cell_h = max(1, fm.height())
        self.ascent = fm.ascent()
        # The theme's colours, with any of your own on top (Settings -> Window -> Terminal -> Colours).
        scheme = terminal_colors.colours(self.ctx.theme.palette, self.ctx.settings.get("terminal.colors", {}))
        self.bg = QColor(scheme["background"])
        self.fg = QColor(scheme["text"])
        self.cursor_colour = QColor(scheme["cursor"])
        self.sel_bg = QColor(scheme["selection"])
        self.ansi = {name: scheme[name] for name in terminal_colors.ANSI}
        self._color_cache = {}
        self._resize_screen()
        self.viewport().update()

    def _fit_to_cell(self, font: QFont) -> None:
        """Letter spacing that makes each character of ``font`` advance exactly cell_w pixels."""
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0)
        natural = QFontMetricsF(font).horizontalAdvance("M")
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self.cell_w - natural)

    def _colour(self, name: str, own: QColor) -> QColor:
        """The colour ``name`` of a look; ``own`` where it has none."""
        return QColor(self.ansi.get(name) or "#" + name) if name else own

    def _colours(self, look: Look) -> tuple:
        """What letters of this look are drawn with: (colour, background or None)."""
        found = self._color_cache.get(look)
        if found is None:
            if len(self._color_cache) >= MAX_COLOURS:
                self._color_cache.clear()
            name = look.fg
            if look.bold and name in terminal_colors.BASIC:
                name = "bright" + name                      # (as terminals do)
            fg, bg = self._colour(name, self.fg), self._colour(look.bg, self.bg)
            if look.reverse:
                fg, bg = bg, fg
            if look.faint:
                fg = QColor(*((3 * a + 2 * b) // 5 for a, b in zip(fg.getRgb()[:3], bg.getRgb()[:3])))
            found = self._color_cache[look] = fg, bg if look.bg or look.reverse else None
        return found

    # ==================================================================
    # Output
    # ==================================================================
    def feed(self, text: str) -> None:
        """Output of the shell (UI thread): what a few milliseconds are enough for is on the
        screen at once, the rest as soon as the window has seen to what else there is."""
        if text:
            self._waiting.append(text)
            if not self._more.isActive():
                self._read_on()

    def _read_on(self) -> None:
        waiting, letters, until = self._waiting, 0, perf_counter() + AT_A_TIME
        while waiting:
            piece = waiting[0][self._taken:self._taken + PIECE]
            self._taken += len(piece)
            letters += len(piece)
            if self._taken >= len(waiting[0]):
                waiting.popleft()
                self._taken = 0
            self.screen.feed(piece)
            if perf_counter() > until:
                break
        if waiting:
            self._more.start()
        self.on_read(letters)
        if not self._repaint.isActive():
            self._repaint.start()                           # (at most some 60 times a second)

    def clear(self) -> None:
        self.on_read(sum(map(len, self._waiting)) - self._taken)
        self._waiting.clear()
        self._taken = 0
        self._more.stop()
        self.screen.reset()
        self._sel_start = self._sel_end = None
        self._update_scrollbar()
        self.viewport().update()

    def _apply_output(self) -> None:
        self._update_scrollbar()
        self._refresh_rows()

    def _update_scrollbar(self) -> None:
        kept = len(self.screen.scrollback)
        oldest = self.screen.pushed - kept
        gone, self._oldest = oldest - self._oldest, oldest
        bar = self.verticalScrollBar()
        value = kept if self._follow else bar.value() - gone      # (scrolled back: the same lines stay in view)
        bar.blockSignals(True)
        bar.setRange(0, kept)
        bar.setPageStep(self.rows)
        bar.setValue(value)
        bar.blockSignals(False)

    def _on_scrolled(self, value: int) -> None:
        self._follow = value >= self.verticalScrollBar().maximum()
        self._refresh_rows()

    def _first(self) -> int:
        """The line in the topmost row."""
        return self.screen.pushed - len(self.screen.scrollback) + self.verticalScrollBar().value()

    def _line_at(self, number: int):
        """The cells of line ``number``, up to the last one in use; None if there is no such line (any more)."""
        screen = self.screen
        y = number - screen.pushed
        if y >= 0:
            return screen.rows[y] if y < screen.lines else None
        return screen.scrollback[y] if -y <= len(screen.scrollback) else None

    # ==================================================================
    # Painting
    # ==================================================================
    # Output and typing change a few rows, or move them all up a few lines. So each row's content is
    # remembered as painted, the picture is scrolled as the lines move (Qt moves the pixels), and
    # only the rows that then differ are drawn again. Within a row, letters that look the same are
    # drawn in one go.

    def _row_content(self, number: int, sel, cursor):
        """Everything that decides how the row of this line looks (compared with what was painted)."""
        line = self._line_at(number)
        if line is None:
            return None
        return (tuple(line), self._selection_cols(number, sel), cursor[1] if number == cursor[0] else None,
                self.screen.inverted)

    def _cursor(self):
        """(its line, (column, focus)) of the cursor as drawn, or (-1, None) if it is hidden."""
        screen = self.screen
        if not screen.cursor_shown:
            return -1, None
        return screen.pushed + screen.y, (min(screen.x, screen.columns - 1), self.hasFocus())

    def _refresh_rows(self) -> None:
        """Repaint what changed since the rows were painted (a full repaint if unsure)."""
        vp = self.viewport()
        count = self.rows + 1
        first = self._first()
        shift, self._painted_first = first - self._painted_first, first
        painted = self._painted
        if len(painted) != count or abs(shift) >= count:
            self._painted = [None] * count
            vp.update()
            return
        if shift:                                       # the lines moved: so do the pixels
            vp.scroll(0, -shift * self.cell_h)
            if shift > 0:
                painted[:] = painted[shift:] + [None] * shift
                painted[count - 1 - shift] = None       # (the last row is cut off at the bottom)
            else:
                painted[:] = [None] * -shift + painted[:shift]
        sel, cursor = self._selection_range(), self._cursor()
        width, h = vp.width(), self.cell_h
        for row in range(count):
            if self._row_content(first + row, sel, cursor) != painted[row]:
                vp.update(0, row * h, width, h)

    def paintEvent(self, event) -> None:
        p = QPainter(self.viewport())
        try:
            self._paint(p, event.region())
        finally:
            p.end()

    def _paint(self, p: QPainter, region: Optional[QRegion] = None) -> None:
        vp = self.viewport()
        clip = region.boundingRect() if region is not None else vp.rect()
        inverted = self.screen.inverted                 # (a program can turn the whole screen round, to flash it)
        p.fillRect(clip, self.fg if inverted else self.bg)
        first, count = self._first(), self.rows + 1
        sel, cursor = self._selection_range(), self._cursor()
        if len(self._painted) != count or first != self._painted_first:
            self._painted = [None] * count              # (rows outside this paint: unknown)
            self._painted_first = first
        width, height, h = vp.width(), vp.height(), self.cell_h
        for row in range(max(0, clip.top() // h), min(count - 1, clip.bottom() // h) + 1):
            y = row * h
            row_rect = QRect(0, y, width, min(h, height - y))
            whole = region is None or QRegion(row_rect).subtracted(region).isEmpty()
            content = self._row_content(first + row, sel, cursor)
            self._painted[row] = content if whole else None
            if content is not None:
                self._paint_row(p, y, content[0], content[1])
                if content[2] is not None:
                    self._paint_cursor(p, y, content[0], *content[2])

    def _paint_row(self, p: QPainter, y: int, line, selected: Tuple[int, int]) -> None:
        start, end = selected
        spans = ((0, start, False), (start, end, True), (end, self.cols, False)) if start < end else (
            (0, self.cols, False),)
        for column, last, chosen in spans:
            if chosen:
                p.fillRect(column * self.cell_w, y, (last - column) * self.cell_w, self.cell_h, self.sel_bg)
            for look, cells in groupby(line[column:last], _look):
                letters = list(map(_letter, cells))
                self._paint_letters(p, column * self.cell_w, y, look, letters, chosen)
                column += len(letters)

    def _paint_letters(self, p: QPainter, x: int, y: int, look: Look, letters: list, selected: bool) -> None:
        """Letters of one look, from ``x`` on."""
        if self.screen.inverted:
            look = look._replace(reverse=not look.reverse)
        fg, bg = self._colours(look)
        cell, width, text = self.cell_w, len(letters) * self.cell_w, "".join(letters)
        if bg is not None and not selected:
            p.fillRect(x, y, width, self.cell_h, bg)
        if look.underline or look.strike:
            p.setPen(fg)
            for shown, down in ((look.underline, self.cell_h - 2), (look.strike, self.cell_h // 2)):
                if shown:
                    p.drawLine(x, y + down, x + width, y + down)
        if not text.strip():
            return
        p.setFont(self._fonts[look.bold + 2 * look.italic])
        p.setPen(fg)
        y += self.ascent
        if len(text) == len(letters) and (
                text.isascii() or all(map(self._in_one_go.__getitem__, set(text)))):
            p.drawText(x, y, text)
            return
        for n, letter in enumerate(letters):            # each in its own cell, so nothing after it drifts
            if letter and letter != " ":
                p.drawText(x + n * cell, y, letter)

    def _paint_cursor(self, p: QPainter, y: int, line, column: int, focus: bool) -> None:
        rect = QRect(column * self.cell_w, y, self.cell_w, self.cell_h)
        if not focus:
            p.setPen(self.cursor_colour)
            p.drawRect(rect.adjusted(0, 0, -1, -1))
            return
        shape = self.ctx.settings.get("terminal.cursor", "block")
        if shape != "block":                             # (the letter under it is there already: its row was painted)
            thick = max(2, self.cell_w // 5)
            p.fillRect(QRect(rect.x(), y, thick, self.cell_h) if shape == "line" else
                       QRect(rect.x(), y + self.cell_h - thick, self.cell_w, thick), self.cursor_colour)
            return
        p.fillRect(rect, self.cursor_colour)
        letter, look = line[column] if column < len(line) else BLANK
        if letter.strip():
            p.setFont(self._fonts[look.bold + 2 * look.italic])     # (as its row has it)
            p.setPen(self.bg)
            p.drawText(rect.x(), y + self.ascent, letter)

    # ==================================================================
    # Size
    # ==================================================================
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._resize_screen()

    def sync_size(self) -> None:
        """Work out the rows and columns from the widget's size now (before a shell starts)."""
        self._resize_screen()

    def _resize_screen(self) -> None:
        cols = max(20, self.viewport().width() // self.cell_w)
        rows = max(3, self.viewport().height() // self.cell_h)
        if (cols, rows) != (self.cols, self.rows):
            self.cols, self.rows = cols, rows
            self.screen.resize(cols, rows)
            self.on_resize(cols, rows)
            self._update_scrollbar()

    def _reply(self, text: str) -> None:
        """The answer to a program's question: it goes to the shell as if typed."""
        if not self.line_mode:                 # (the simple shell runs whole lines; it never asks)
            self.on_input(text)

    # ==================================================================
    # Keyboard
    # ==================================================================
    def event(self, event) -> bool:
        # Claim keys before the window's shortcuts see them, EXCEPT F-keys
        # (F3 split, F4 close terminal...) and Ctrl+Shift app shortcuts.
        if event.type() == QEvent.Type.ShortcutOverride:
            mods = event.modifiers()
            ctrl_shift = (mods & Qt.KeyboardModifier.ControlModifier) and (mods & Qt.KeyboardModifier.ShiftModifier)
            if event.key() in F_KEYS or (ctrl_shift and event.key() not in (Qt.Key.Key_C, Qt.Key.Key_V)):
                return super().event(event)
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)        # don't let Tab move the focus away
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        key, mods, text = event.key(), event.modifiers(), event.text()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        if ctrl and shift and key == Qt.Key.Key_C:
            self.copy_selection()
            return
        if (ctrl and shift and key == Qt.Key.Key_V) or event.matches(QKeySequence.StandardKey.Paste) and not ctrl:
            self.paste()
            return
        if shift and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):     # scroll back through history
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + (-1 if key == Qt.Key.Key_PageUp else 1) * self.rows // 2)
            return
        self._scroll_to_bottom()
        if self.line_mode:
            self._line_key(key, ctrl, text)
            return
        seq = None
        if key in ARROWS:
            seq = self._arrow(ARROWS[key])
            if ctrl:
                seq = "\x1b[1;5" + ARROWS[key]
        elif key in KEYS:
            seq = KEYS[key]
        elif ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            seq = chr(key - Qt.Key.Key_A + 1)
        elif ctrl and key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_Backslash, Qt.Key.Key_BracketRight, Qt.Key.Key_Space):
            seq = {Qt.Key.Key_BracketLeft: "\x1b", Qt.Key.Key_Backslash: "\x1c",
                   Qt.Key.Key_BracketRight: "\x1d", Qt.Key.Key_Space: "\x00"}[key]
        elif text:
            seq = text
        if seq:
            if alt and not seq.startswith("\x1b"):
                seq = "\x1b" + seq
            self.on_input(seq)

    def _line_key(self, key, ctrl: bool, text: str) -> None:
        """Simple-shell mode: edit the line locally, send it on Enter."""
        if ctrl and key == Qt.Key.Key_C:
            self.on_input("\x03")
            self._line = ""
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            line, self._line = self._line, ""
            self.feed("\r\n")
            self.on_input(line + "\n")
        elif key == Qt.Key.Key_Backspace:
            if self._line:
                self._line = self._line[:-1]
                self.feed("\b \b")
        elif text and text.isprintable():
            self._line += text
            self.feed(text)

    def inputMethodEvent(self, event) -> None:
        if event.commitString():
            self.on_input(event.commitString())

    def _scroll_to_bottom(self) -> None:
        self._follow = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def wheelEvent(self, event) -> None:
        self._wheel += event.angleDelta().y()                    # (a touchpad sends a little at a time)
        a_line = 120 / max(1, QApplication.wheelScrollLines())
        steps = int(self._wheel / a_line)
        self._wheel -= a_line * steps
        if self.screen.full_screen and not self.line_mode:       # (in less or man the wheel moves the text)
            self.on_input(self._arrow("A" if steps > 0 else "B") * abs(steps))
            return
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() - steps)

    def _arrow(self, letter: str) -> str:
        return ("\x1bO" if self.screen.application_keys else "\x1b[") + letter

    # ==================================================================
    # Selection, copy, paste
    # ==================================================================
    def _place_at(self, pos: QPoint) -> Place:
        row = max(0, pos.y() // self.cell_h)
        col = max(0, min(self.cols, round(pos.x() / self.cell_w)))
        return self._first() + row, col

    def _selection_range(self):
        if self._sel_start is None or self._sel_end is None or self._sel_start == self._sel_end:
            return None
        return tuple(sorted((self._sel_start, self._sel_end)))

    def _selection_cols(self, number: int, sel) -> Tuple[int, int]:
        """From which column up to which line ``number`` is selected; (0, 0): not at all."""
        if not sel:
            return 0, 0
        (l1, c1), (l2, c2) = sel
        if number < l1 or number > l2:
            return 0, 0
        return c1 if number == l1 else 0, c2 if number == l2 else self.cols

    def selected_text(self) -> str:
        sel = self._selection_range()
        if not sel:
            return ""
        out = []
        for number in range(max(sel[0][0], self._oldest), sel[1][0] + 1):
            line = self._line_at(number)
            if line is not None:
                start, end = self._selection_cols(number, sel)
                out.append("".join(map(_letter, line[start:end])).rstrip())
        return "\n".join(out)

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            self._sel_start = self._sel_end = self._place_at(event.position().toPoint())
            self.viewport().update()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.paste(QGuiApplication.clipboard().text(QGuiApplication.clipboard().Mode.Selection))

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self._sel_start is not None:
            cell = self._place_at(event.position().toPoint())
            if cell != self._sel_end:                # (a repaint only when the selection grows/shrinks)
                self._sel_end = cell
                self._refresh_rows()

    def mouseReleaseEvent(self, event) -> None:
        text = self.selected_text()
        if text:   # Linux "primary selection": select = copy for middle-click paste
            clipboard = QGuiApplication.clipboard()
            if clipboard.supportsSelection():
                clipboard.setText(text, clipboard.Mode.Selection)
            if event.button() == Qt.MouseButton.LeftButton and self.ctx.settings.get("terminal.copy_on_select", False):
                clipboard.setText(text)

    def mouseDoubleClickEvent(self, event) -> None:
        """Select the word under the mouse."""
        number, col = self._place_at(event.position().toPoint())
        line = self._line_at(number)
        if line is None or not line:
            return
        blank = [not letter.strip() and letter != "" for letter in map(_letter, line)]
        start = end = min(col, len(line) - 1)
        while start > 0 and not blank[start - 1]:
            start -= 1
        while end < len(line) and not blank[end]:
            end += 1
        self._sel_start, self._sel_end = (number, start), (number, end)
        self.viewport().update()

    def contextMenuEvent(self, event) -> None:            # noqa: N802
        """Right-click: a menu - or copy what is selected, else paste, as consoles on Windows do (terminal.right_click)."""
        event.accept()
        chosen = self.selected_text()
        if self.ctx.settings.get("terminal.right_click", "menu") == "paste" and event.reason() == event.Reason.Mouse:
            if chosen:
                self.copy_selection()
                self._sel_start = self._sel_end = None
                self.viewport().update()
            else:
                self.paste()
            return
        self.menu().exec(event.globalPos())

    def menu(self) -> QMenu:
        menu, icons = QMenu(self), self.ctx.icons
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        copy = menu.addAction(icons.symbol("copy"), "Copy")
        copy.triggered.connect(self.copy_selection)
        copy.setEnabled(bool(self.selected_text()))
        paste = menu.addAction(icons.symbol("paste"), "Paste")
        paste.triggered.connect(lambda: self.paste())
        paste.setEnabled(bool(QGuiApplication.clipboard().text()))
        menu.addSeparator()
        menu.addAction(icons.symbol("settings"), "Settings…").triggered.connect(lambda: self.ctx.commands.open_settings("terminal"))
        return menu

    def copy_selection(self) -> None:
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)

    def paste(self, text: Optional[str] = None) -> None:
        text = QGuiApplication.clipboard().text() if text is None else text
        if not text:
            return
        if self.line_mode:
            first = text.splitlines()[0] if text.splitlines() else ""
            self._line += first
            self.feed(first)
            return
        text = text.replace("\r\n", "\r").replace("\n", "\r")
        if self.screen.marks_pastes:
            # Marked as a paste, the shell inserts it as text - a line break in it doesn't run
            # anything (copied from a web page, it may hide one). No escape character may pass:
            # "ESC[201~" inside would end the paste early and the rest would run as typed.
            text = "\x1b[200~" + text.replace("\x1b", "") + "\x1b[201~"
        self.on_input(text)
