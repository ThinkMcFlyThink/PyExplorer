"""
TerminalWidget - draws a terminal screen and turns key presses into the
bytes a shell expects.

The hard part - understanding the escape codes programs send (colours,
cursor movement, clearing, scrolling regions) - is done by the ``pyte``
terminal emulator library. We just:
  * feed the shell's output into pyte (``feed``),
  * paint pyte's character grid (plus scroll-back history) with QPainter,
  * translate keys (arrows, Ctrl+C, Tab...) into terminal byte sequences,
  * support mouse selection, copy (Ctrl+Shift+C) and paste (Ctrl+Shift+V).

It knows nothing about shells: ``on_input(text)`` and ``on_resize(cols, rows)``
are set by the owner (terminal_pane.py).
"""
from __future__ import annotations

from typing import Callable, Optional, Tuple

import pyte
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QGuiApplication, QKeySequence, QPainter, QRegion
from PySide6.QtWidgets import QAbstractScrollArea

from ..core import terminal_colors

DECCKM = 1 << 5          # "application cursor keys" mode (pyte stores private modes shifted by 5)
BRACKETED_PASTE = 2004 << 5   # the shell asked for pastes to be marked (bash 5.1+, zsh, fish do)
MAX_COLOURS = 4096       # colours remembered for painting (24-bit colour output has millions)

KEYS = {
    Qt.Key.Key_Return: "\r", Qt.Key.Key_Enter: "\r", Qt.Key.Key_Backspace: "\x7f", Qt.Key.Key_Tab: "\t",
    Qt.Key.Key_Backtab: "\x1b[Z", Qt.Key.Key_Escape: "\x1b", Qt.Key.Key_Delete: "\x1b[3~",
    Qt.Key.Key_Insert: "\x1b[2~", Qt.Key.Key_Home: "\x1b[H", Qt.Key.Key_End: "\x1b[F",
    Qt.Key.Key_PageUp: "\x1b[5~", Qt.Key.Key_PageDown: "\x1b[6~",
}
ARROWS = {Qt.Key.Key_Up: "A", Qt.Key.Key_Down: "B", Qt.Key.Key_Right: "C", Qt.Key.Key_Left: "D"}
F_KEYS = {getattr(Qt.Key, f"Key_F{i}") for i in range(1, 25)}

Cell = Tuple[int, int]          # (absolute line, column)


class _Row:
    """A line of the scroll-back, kept compact: its cells up to the last one in use, the
    same cell (letter + colours) shared by every line holding it. Read like pyte's lines:
    ``row[x]`` is the cell in column x (a blank one past the end)."""
    __slots__ = ("cells", "blank")

    def __init__(self, cells: tuple, blank) -> None:
        self.cells = cells
        self.blank = blank

    def __getitem__(self, x: int):
        return self.cells[x] if 0 <= x < len(self.cells) else self.blank


class _Screen(pyte.HistoryScreen):
    """pyte's screen with a compact scroll-back. pyte keeps each line that scrolls off as a
    dict with an object for every cell: 5,000 lines of output took 54 MB. As _Rows they
    take a few MB. (Lines are only read back by index here; pyte's own paging, which
    would move them back on screen, is not used.)"""
    _shared: dict = {}
    pushed = 0                                     # lines ever put in the scroll-back (see TerminalWidget._origin)

    def push(self, line) -> None:
        """Put a screen line into the scroll-back."""
        self.history.top.append(self.compact(line))
        self.pushed += 1

    def compact(self, line) -> _Row:
        blank = self.default_char
        width = max((x + 1 for x, ch in line.items() if x < self.columns and ch != blank), default=0)
        shared = self._shared
        if len(shared) > 65536:                    # (24-bit colour output: endless variety)
            shared.clear()
        return _Row(tuple(shared.setdefault(ch, ch) for ch in map(line.__getitem__, range(width))), blank)

    def index(self) -> None:
        top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
        if self.cursor.y == bottom:                # the top line scrolls off into the history
            self.push(self.buffer[top])
        pyte.Screen.index(self)                    # (HistoryScreen.index would add it again)


class TerminalWidget(QAbstractScrollArea):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.on_input: Callable[[str], None] = lambda text: None
        self.on_resize: Callable[[int, int], None] = lambda cols, rows: None
        self.line_mode = False                 # simple-shell back-end: we edit and echo the line
        self._line = ""
        self.cols, self.rows = 100, 24
        history = int(ctx.settings.get("terminal.scrollback", 5000))
        self.screen = _Screen(self.cols, self.rows, history=history, ratio=0.5)
        # Programs ask the terminal where the cursor is ("ESC [6n") or what it is ("ESC [c");
        # pyte works out the answer, and it must reach the shell. Windows' console host
        # (ConPTY) asks, and waits for the answer before it places the cursor.
        self.screen.write_process_input = self._reply
        self.stream = pyte.Stream(self.screen)
        self._sel_start: Optional[Cell] = None
        self._sel_end: Optional[Cell] = None
        self._follow = True                    # stick to the bottom while output arrives
        # What each row on screen shows, as last painted (see _refresh_rows): a row is
        # repainted only when what it should show differs. None: unknown, paint it.
        self._painted: list = []
        self._painted_origin = 0
        self._repaint = QTimer(self, singleShot=True, interval=16, timeout=self._apply_output)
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
        self._fit_to_cell(font)
        bold = QFont(font)
        bold.setBold(True)
        self._fit_to_cell(bold)                # bold faces can be a little wider
        self.bold_font = bold
        self.setFont(font)
        fm = QFontMetrics(font)
        self.cell_h = max(1, fm.height())
        self.ascent = fm.ascent()
        # The theme's colours, with any of your own on top (Settings -> Terminal -> Colours).
        scheme = terminal_colors.colours(self.ctx.theme.palette, self.ctx.settings.get("terminal.colors", {}))
        self.bg = QColor(scheme["background"])
        self.fg = QColor(scheme["text"])
        self.cursor_colour = QColor(scheme["cursor"])
        self.sel_bg = QColor(scheme["selection"])
        self.ansi = {name: scheme[name] for name in terminal_colors.ANSI}
        self.ansi["brown"], self.ansi["brightbrown"] = scheme["yellow"], scheme["brightyellow"]   # (pyte's names)
        self._color_cache = {}
        self._resize_screen()
        self.viewport().update()

    def _fit_to_cell(self, font: QFont) -> None:
        """Letter spacing that makes each character of ``font`` advance exactly cell_w pixels."""
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0)
        natural = QFontMetricsF(font).horizontalAdvance("M")
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self.cell_w - natural)

    def _color(self, name: str, default: QColor) -> QColor:
        if name == "default":
            return default
        color = self._color_cache.get(name)
        if color is None:
            if len(self._color_cache) >= MAX_COLOURS:
                self._color_cache.clear()
            if name in self.ansi:
                color = QColor(self.ansi[name])
            elif len(name) == 6:
                color = QColor("#" + name)
            else:
                color = default
            self._color_cache[name] = color
        return color

    # ==================================================================
    # Output
    # ==================================================================
    def feed(self, text: str) -> None:
        """Shell output (UI thread). Painting is batched to ~60 fps."""
        self.stream.feed(text)
        if not self._repaint.isActive():
            self._repaint.start()

    def clear(self) -> None:
        self.screen.reset()
        self.screen.history.top.clear()
        self.screen.history.bottom.clear()
        self._sel_start = self._sel_end = None
        self._update_scrollbar()
        self.viewport().update()

    def _apply_output(self) -> None:
        self._update_scrollbar()
        self._refresh_rows()

    def _history_len(self) -> int:
        return len(self.screen.history.top)

    def _update_scrollbar(self) -> None:
        bar = self.verticalScrollBar()
        bar.blockSignals(True)
        bar.setRange(0, self._history_len())
        bar.setPageStep(self.rows)
        if self._follow:
            bar.setValue(bar.maximum())
        bar.blockSignals(False)

    def _on_scrolled(self, value: int) -> None:
        self._follow = value >= self.verticalScrollBar().maximum()
        self._refresh_rows()

    def _line_at(self, absolute: int):
        """Line ``absolute`` of history + screen (0 = oldest history line)."""
        hist = self.screen.history.top
        if absolute < len(hist):
            return hist[absolute]
        y = absolute - len(hist)
        return self.screen.buffer[y] if 0 <= y < self.rows else None

    # ==================================================================
    # Painting
    # ==================================================================
    # Output and typing change a few rows, or move them all up a few lines; drawing every
    # cell of every row each time (in Python) took ~5 ms a frame. So each row's content is
    # remembered as painted, the picture is scrolled as the lines move (Qt moves the pixels),
    # and only the rows that then differ are drawn again.

    def _origin(self) -> int:
        """Which line row 0 shows, counted from the first line the terminal ever had (stays
        put while lines leave the top of a full scroll-back)."""
        return self.screen.pushed - self._history_len() + self.verticalScrollBar().value()

    def _row_content(self, line, absolute: int, sel, cursor_row: int, cursor_x: int):
        """Everything that decides how a row looks (compared with what was painted)."""
        if line is None:
            cells = None
        elif isinstance(line, _Row):
            cells = line.cells[:self.cols]
            if len(cells) < self.cols:
                cells += (line.blank,) * (self.cols - len(cells))
        else:
            cells = tuple(map(line.__getitem__, range(self.cols)))
        return (cells, self._selection_cols(absolute, sel) if sel else None,
                cursor_x if absolute == cursor_row else None)

    def _cursor(self):
        """(absolute line, column + focus) of the cursor as drawn, or (-1, None) if hidden."""
        if pyte.modes.DECTCEM not in self.screen.mode:
            return -1, None
        cur = self.screen.cursor
        return self._history_len() + cur.y, (cur.x, self.hasFocus())

    def _refresh_rows(self) -> None:
        """Repaint what changed since the rows were painted (a full repaint if unsure)."""
        vp = self.viewport()
        count = self.rows + 1
        origin = self._origin()
        shift, self._painted_origin = origin - self._painted_origin, origin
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
        first = self.verticalScrollBar().value()
        sel = self._selection_range()
        cursor_row, cursor_x = self._cursor()
        width, h = vp.width(), self.cell_h
        line_at, content = self._line_at, self._row_content
        for row in range(count):
            absolute = first + row
            if content(line_at(absolute), absolute, sel, cursor_row, cursor_x) != painted[row]:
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
        p.fillRect(clip, self.bg)
        p.setFont(self.font())
        first = self.verticalScrollBar().value()
        hist = self._history_len()
        sel = self._selection_range()
        bold_font = self.bold_font
        cursor_row, cursor_x = self._cursor()
        count = self.rows + 1
        origin = self._origin()
        if len(self._painted) != count or origin != self._painted_origin:
            self._painted = [None] * count             # (rows outside this paint: unknown)
            self._painted_origin = origin
        painted, width, height, h = self._painted, vp.width(), vp.height(), self.cell_h
        for row in range(max(0, clip.top() // h), min(count - 1, clip.bottom() // h) + 1):
            absolute = first + row
            line = self._line_at(absolute)
            y = row * h
            row_rect = QRect(0, y, width, min(h, height - y))
            whole = region is None or QRegion(row_rect).subtracted(region).isEmpty()
            painted[row] = self._row_content(line, absolute, sel, cursor_row, cursor_x) if whole else None
            if line is None:
                continue
            self._paint_line(p, line, absolute, y, sel, bold_font)
        # cursor
        cur = self.screen.cursor
        cursor_abs = hist + cur.y
        if pyte.modes.DECTCEM in self.screen.mode and first <= cursor_abs <= first + self.rows:
            rect = QRect(cur.x * self.cell_w, (cursor_abs - first) * self.cell_h, self.cell_w, self.cell_h)
            if self.hasFocus():
                p.fillRect(rect, self.cursor_colour)
                cell = self.screen.buffer[cur.y][cur.x]
                ch = cell.data
                if ch.strip():
                    p.setFont(bold_font if cell.bold else self.font())    # (as its row has it)
                    p.setPen(self.bg)
                    p.drawText(rect.x(), rect.y() + self.ascent, ch)
            else:
                p.setPen(self.cursor_colour)
                p.drawRect(rect.adjusted(0, 0, -1, -1))

    def _paint_line(self, p: QPainter, line, absolute: int, y: int, sel, bold_font: QFont) -> None:
        cols = self.cols
        run_text, run_start, run_key = [], 0, None
        sel_from, sel_to = self._selection_cols(absolute, sel)

        def flush(end_col: int) -> None:
            if not run_text:
                return
            fg_name, bg_name, bold, reverse, underline, selected = run_key
            fg = self._color(fg_name, self.fg)
            bg = self._color(bg_name, self.bg)
            if bold and fg_name in self.ansi and not fg_name.startswith("bright"):
                fg = self._color("bright" + fg_name, fg)
            if reverse:
                fg, bg = bg, fg
            if selected:
                bg = self.sel_bg
            x = run_start * self.cell_w
            width = (end_col - run_start) * self.cell_w
            if bg != self.bg:
                p.fillRect(x, y, width, self.cell_h, bg)
            text = "".join(run_text)
            if text.strip():
                p.setFont(bold_font if bold else self.font())
                p.setPen(fg)
                if text.isascii():
                    p.drawText(x, y + self.ascent, text)
                else:
                    # Characters from a fallback font (box drawing, accents, CJK, emoji) have
                    # their own widths: each goes in its own cell, so nothing after them drifts.
                    for n, ch in enumerate(text):
                        if ch != " ":
                            p.drawText(x + n * self.cell_w, y + self.ascent, ch)
                if underline:
                    p.drawLine(x, y + self.cell_h - 2, x + width, y + self.cell_h - 2)

        for col in range(cols):
            ch = line[col]
            selected = sel_from <= col < sel_to
            key = (ch.fg, ch.bg, ch.bold, ch.reverse, ch.underscore, selected)
            if key != run_key:
                flush(col)
                run_text, run_start, run_key = [], col, key
            run_text.append(ch.data or " ")
        flush(cols)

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
            self._resize_pyte(rows, cols)
            self.on_resize(cols, rows)
            self._update_scrollbar()

    def _resize_pyte(self, rows: int, cols: int) -> None:
        """Resize the emulated screen the way real terminals do.

        Fewer rows: lines leave at the TOP only as far as needed to keep the cursor's line
        on screen, and they go into the scroll-back. pyte's own resize always cut the top
        but left the cursor on the same row number, so the prompt and the cursor parted
        company and output from the shell landed in the wrong place."""
        s = self.screen
        buf = s.buffer
        if rows < s.lines:
            excess = max(0, s.cursor.y + 1 - rows)
            if excess:
                for y in range(excess):
                    s.push(buf[y])
                kept = {y - excess: buf[y] for y in range(excess, s.lines) if y in buf}
                buf.clear()
                buf.update(kept)
                s.cursor.y -= excess
            for y in [y for y in buf if y >= rows]:
                del buf[y]
        if cols < s.columns:
            for line in buf.values():
                for x in range(cols, s.columns):
                    line.pop(x, None)
        s.lines, s.columns = rows, cols
        s.set_margins()                        # (no scrolling region after a resize, as in pyte)
        s.dirty.update(range(rows))
        s.cursor.x = min(s.cursor.x, cols - 1)
        s.cursor.y = min(s.cursor.y, rows - 1)

    def _reply(self, data: str) -> None:
        """pyte's answer to a terminal query: send it to the shell as if typed."""
        if not self.line_mode:                 # (the simple shell runs whole lines; it never asks)
            self.on_input(data)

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
            seq = ("\x1bO" if DECCKM in self.screen.mode else "\x1b[") + ARROWS[key]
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
        steps = event.angleDelta().y() // 40
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() - steps)

    # ==================================================================
    # Selection, copy, paste
    # ==================================================================
    def _cell_at(self, pos: QPoint) -> Cell:
        row = max(0, pos.y() // self.cell_h)
        col = max(0, min(self.cols, round(pos.x() / self.cell_w)))
        return self.verticalScrollBar().value() + row, col

    def _selection_range(self):
        if self._sel_start is None or self._sel_end is None or self._sel_start == self._sel_end:
            return None
        return tuple(sorted((self._sel_start, self._sel_end)))

    def _selection_cols(self, absolute: int, sel) -> Tuple[int, int]:
        if not sel:
            return 0, 0
        (l1, c1), (l2, c2) = sel
        if absolute < l1 or absolute > l2:
            return 0, 0
        start = c1 if absolute == l1 else 0
        end = c2 if absolute == l2 else self.cols
        return start, end

    def selected_text(self) -> str:
        sel = self._selection_range()
        if not sel:
            return ""
        (l1, _), (l2, _) = sel
        out = []
        for absolute in range(l1, l2 + 1):
            line = self._line_at(absolute)
            if line is None:
                continue
            start, end = self._selection_cols(absolute, sel)
            out.append("".join(line[c].data for c in range(start, end)).rstrip())
        return "\n".join(out)

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            self._sel_start = self._sel_end = self._cell_at(event.position().toPoint())
            self.viewport().update()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.paste(QGuiApplication.clipboard().text(QGuiApplication.clipboard().Mode.Selection))

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton and self._sel_start is not None:
            cell = self._cell_at(event.position().toPoint())
            if cell != self._sel_end:                # (a repaint only when the selection grows/shrinks)
                self._sel_end = cell
                self._refresh_rows()

    def mouseReleaseEvent(self, event) -> None:
        text = self.selected_text()
        if text:   # Linux "primary selection": select = copy for middle-click paste
            clipboard = QGuiApplication.clipboard()
            if clipboard.supportsSelection():
                clipboard.setText(text, clipboard.Mode.Selection)

    def mouseDoubleClickEvent(self, event) -> None:
        """Select the word under the mouse."""
        line_no, col = self._cell_at(event.position().toPoint())
        line = self._line_at(line_no)
        if line is None:
            return
        chars = "".join(line[c].data or " " for c in range(self.cols))
        col = min(col, self.cols - 1)
        start = end = col
        while start > 0 and not chars[start - 1].isspace():
            start -= 1
        while end < self.cols and not chars[end].isspace():
            end += 1
        self._sel_start, self._sel_end = (line_no, start), (line_no, end)
        self.viewport().update()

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
        if BRACKETED_PASTE in self.screen.mode:
            # Marked as a paste, the shell inserts it as text - a line break in it doesn't run
            # anything (copied from a web page, it may hide one). No escape character may pass:
            # "ESC[201~" inside would end the paste early and the rest would run as typed.
            text = "\x1b[200~" + text.replace("\x1b", "") + "\x1b[201~"
        self.on_input(text)
