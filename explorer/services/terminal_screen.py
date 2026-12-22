"""
The terminal's screen: what a program writes, as rows of letters with colours.

A program moves the cursor, erases, scrolls and changes colours with codes mixed into its
text. The terminal tells it that it runs in an xterm (``TERM=xterm-256color``), so these are the
codes the terminal database promises for one. Codes that aren't known are left out, never
shown. No shell here (services/terminal.py), and no painting (ui/terminal_widget.py).

    screen = Screen(100, 30)
    screen.feed(text)              # as it comes, cut anywhere
    screen.rows, screen.scrollback, screen.x, screen.y

A program can write far more than anybody can read, and all of it passes here, on the window's
thread. So nothing is done letter by letter: ``_TOKEN`` takes a run of letters, the end of a line
or a whole code out of the text at a time, and a run of letters is put down in one go.

* A **cell** is a letter and its look (colours, bold...). Each is made once and stands wherever
  it is needed (``_Pen``): thousands of rows of scroll-back take a few MB, and two rows are
  compared without looking at their letters.
* A **row** is a list of cells, only as long as it is written; after its end it is blank.
  A letter that is two cells wide is followed by an empty cell.
* ``scrollback`` has the rows that left at the top, the oldest first.
* ``x`` is ``columns`` once the last column is written: the next letter begins a new row.
"""
from __future__ import annotations

import re
from collections import deque
from typing import Callable, Dict, List, NamedTuple, Optional
from unicodedata import category, east_asian_width, normalize

from ..core.terminal_colors import ANSI

MOST = 9999                    # no number in a code is taken for more than this
MOST_LOOKS = 4096              # looks remembered (24-bit colours: a program can use millions)
LONGEST_CODE = 4096            # an unfinished code longer than this isn't one


class Look(NamedTuple):
    """How a letter looks. A colour is "" (the terminal's own), one of the names in
    core/terminal_colors.py ("red", "brightred") or "rrggbb"."""
    fg: str = ""
    bg: str = ""
    bold: bool = False
    faint: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    reverse: bool = False


class Cell(NamedTuple):
    letter: str
    look: Look


PLAIN = Look()
BLANK = Cell(" ", PLAIN)


class _Pen(dict):
    """A look and the cells written in it: ``pen["a"]`` is an a in this look, the same cell every
    time. ``blank`` is what erasing leaves behind: the background, nothing else. ``then`` has the pens
    that colour codes led to from this one."""
    __slots__ = ("look", "blank", "then")

    def __init__(self, look: Look) -> None:
        self.look, self.then = look, {}
        if look == PLAIN:
            self[" "] = BLANK
        self.blank = Cell(" ", Look(bg=look.bg)) if look.bg else BLANK

    def __missing__(self, letter: str) -> Cell:
        cell = self[letter] = Cell(letter, self.look)
        return cell


class _Widths(dict):
    """How many cells a letter takes: 1, 2 (Chinese, Japanese, Korean, emoji) or 0 (accents that
    go onto the letter before them, joiners and other marks that aren't seen)."""

    def __missing__(self, letter: str) -> int:
        if category(letter) in ("Mn", "Me", "Cf", "Zl", "Zp") and letter != "\xad" or "\u1160" <= letter <= "\u11ff":
            width = 0
        else:
            width = 2 if east_asian_width(letter) in "WF" else 1
        self[letter] = width
        return width


_WIDTHS = _Widths()
_NARROW = {1}

# What the "line drawing" letters stand for: programs draw boxes with them (dialog, nmtui...).
_LINES = str.maketrans("`afgijklmnopqrstuvwxyz{|}~", "◆▒°±␋┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·")
_CHARSETS = {"0": _LINES, "A": str.maketrans("#", "£")}

_ENDS_TITLE = "\x07|\x1b\\\\|\x9c|(?=[\r\n\x18\x1a]|\x1b[^\\\\])"      # (a title, a link: never over a line's end)
_ENDS_STRING = "\x1b\\\\|\x9c|(?=[\x18\x1a]|\x1b[^\\\\])"
_CONTROLS = "\x00-\x17\x19\x1c-\x1f"                        # (all but those that break a code off)
_TOKEN = re.compile(
    "([^\x00-\x1f\x7f-\x9f]+)"                                            # 1: letters
    "|(\r\n)"                                                             # 2: the end of a line
    "|(?:\x1b\\[|\x9b)([<=>?]?)([0-9;:]*)([ -/]*)([@-~])"                 # 3-6: a code, its numbers, its letter
    "|([\x00-\x1a\x1c-\x1f\x7f-\x9a\x9c\x9e\x9f])"                        # 7: a control character
    f"|(?:\x1b\\]|\x9d)[^\x07\x18\x1a\x1b\x9c\r\n]*(?:{_ENDS_TITLE})"     # a title and the like: left out
    f"|\x1b[PX^_k][^\x18\x1a\x1b\x9c]*(?:{_ENDS_STRING})"                 # pictures and questions: left out
    "|\x1b(?![\\[\\]PX^_k])([ -/]*)([0-~])"                              # 8-9: a short code
    "|(\x1b|\x9b|\x9d)")                                                  # 10: one that isn't all there
# What may still be finished by the next text, and a code with control characters inside or that
# breaks off (they are done at once, as if they stood before it).
_BEGUN = re.compile(f"(?:\x1b\\[|\x9b)[<=>?]?[0-9;:{_CONTROLS}]*[ -/]*|\x1b[ -/]*")
_BEGUN_STRING = re.compile(
    "(?:(\x1b\\]|\x9d)[^\x07\x18\x1a\x1b\x9c\r\n]*|\x1b[PX^_k][^\x18\x1a\x1b\x9c]*)\x1b?")
_AFTER_TITLE, _AFTER_STRING = re.compile(_ENDS_TITLE), re.compile(_ENDS_STRING)
_ODD_CODE = re.compile(f"(?:\x1b\\[|\x9b)([<=>?]?)([0-9;:{_CONTROLS}]*)([ -/]*)([@-~]?)")
_NO_NUMBER = re.compile("[^0-9;:]+")


def _hex(red: int, green: int, blue: int) -> str:
    return "%02x%02x%02x" % (red & 255, green & 255, blue & 255)


def _palette(number: int) -> str:
    """One of the 256 colours: the terminal's own sixteen, a cube of 6 x 6 x 6, and greys."""
    if number < 16:
        return ANSI[number]
    if number < 232:
        number -= 16
        return _hex(*(55 + 40 * n if n else 0 for n in (number // 36, number // 6 % 6, number % 6)))
    return _hex(*(8 + 10 * (min(number, 255) - 232),) * 3)


_LOOKS: Dict[int, dict] = {
    1: {"bold": True}, 2: {"faint": True}, 3: {"italic": True}, 4: {"underline": True}, 7: {"reverse": True},
    9: {"strike": True}, 21: {"underline": True}, 22: {"bold": False, "faint": False}, 23: {"italic": False},
    24: {"underline": False}, 27: {"reverse": False}, 29: {"strike": False}, 39: {"fg": ""}, 49: {"bg": ""}}
for _n, _name in enumerate(ANSI):
    _first = 30 + _n if _n < 8 else 82 + _n                  # 30-37 and 90-97; the background 10 more
    _LOOKS[_first], _LOOKS[_first + 10] = {"fg": _name}, {"bg": _name}


def look_after(look: Look, numbers: str) -> Look:
    """``look`` after a colour code with these numbers: "1;31", "38;5;208", "38;2;255;0;0" (or
    with colons: "38:2::255:0:0", "4:3")."""
    change: dict = {}
    parts = iter(numbers.split(";"))
    for part in parts:
        first, *more = part.split(":")
        number = int(first or 0)
        if number == 0:
            change = PLAIN._asdict()
        elif number == 4 and more:                            # (which kind of line; 0: none)
            change["underline"] = more[0] != "0"
        elif number in _LOOKS:
            change.update(_LOOKS[number])
        elif number in (38, 48, 58):                          # (58: the line's own colour - not shown)
            kind = more.pop(0) if more else next(parts, "")
            if kind == "5":
                colour = _palette(int((more[-1] if more else next(parts, "")) or 0))
            elif kind == "2":
                colour = _hex(*(int(n or 0) for n in (more[-3:] if more else [next(parts, "") for _ in range(3)])))
            else:
                continue
            if number != 58:
                change["fg" if number == 38 else "bg"] = colour
    return look._replace(**change)


class Screen:
    def __init__(self, columns: int, lines: int, keep: int = 5000) -> None:
        self.columns, self.lines = columns, lines
        self.scrollback: deque = deque(maxlen=keep)
        self.pushed = 0                                       # rows ever put there (it only holds the last ones)
        self.reply: Callable[[str], None] = lambda text: None     # what a program is told that asks something
        self.reset()

    def reset(self) -> None:
        """As at the beginning, without anything from before."""
        self.scrollback.clear()
        self.rows: List[List[Cell]] = [[] for _ in range(self.lines)]
        self.x = self.y = 0
        self._pens: Dict[Look, _Pen] = {}
        self._pen = self._pen_for(PLAIN)
        self._aside: Optional[list] = None                    # the first screen, while a program uses the second
        self._saved_aside: Optional[tuple] = None             # ...and the cursor saved on it
        self._last = ""                                       # the letter written last (it can be repeated)
        self._stops: Optional[set] = None                     # where tabs go; None: every eighth column
        self._rest = ""                                       # a code whose end hasn't come yet
        self._inside: Optional[re.Pattern] = None             # inside something to be left out: what ends it
        self.inverted = self.application_keys = self.marks_pastes = False
        self._soft_reset()

    def _soft_reset(self) -> None:
        self.top, self.bottom = 0, self.lines - 1             # the rows that scroll
        self.cursor_shown = self._wraps = True
        self._inserts = self._origin = self._new_line = False
        self._pen = self._pen_for(PLAIN)
        self._sets: list = [None, None]                       # two sets of letters, and the one in use
        self._set, self._table = 0, None
        self._saved: Optional[tuple] = None                   # the cursor with its look, kept for later

    @property
    def full_screen(self) -> bool:
        """Is a program using the second screen (less, vim, htop...)?"""
        return self._aside is not None

    @property
    def display(self) -> List[str]:
        """The rows as text, each as wide as the screen."""
        return ["".join(cell.letter for cell in row) + " " * (self.columns - len(row)) for row in self.rows]

    # ==================================================================
    # Reading
    # ==================================================================
    def feed(self, text: str) -> None:
        if self._rest:
            text, self._rest = self._rest + text, ""
        at, end = 0, len(text)
        if self._inside is not None:
            found = self._inside.search(text)
            if found is None:
                self._rest = "\x1b" if text.endswith("\x1b") else ""
                return
            at, self._inside = found.end(), None
        while at < end:
            at = self._read(text, at)

    def _read(self, text: str, at: int) -> int:
        """Read from ``at``. Where it stopped: the end, or behind a code that isn't as it should be."""
        for found in _TOKEN.finditer(text, at):
            kind = found.lastindex
            if kind == 1:
                self._write(found[1])
            elif kind == 2:
                self.x = 0
                self._down()
            elif kind == 6:
                self._code(*found.group(3, 4, 5, 6))
            elif kind == 7:
                self._control(found[7])
            elif kind == 9:
                self._short_code(found[8], found[9])
            elif kind == 10:
                return self._unfinished(text, found.start())
        return len(text)

    def _unfinished(self, text: str, at: int) -> int:
        """A code that isn't all there at ``at``: its end may come with the next text."""
        found = _BEGUN_STRING.fullmatch(text, at)
        if found is not None:                                 # (it may be long: only its end is waited for)
            self._inside = _AFTER_TITLE if found[1] else _AFTER_STRING
            self._rest = "\x1b" if text.endswith("\x1b") else ""
            return len(text)
        if _BEGUN.fullmatch(text, at):
            self._rest = text[at:] if len(text) - at < LONGEST_CODE else ""
            return len(text)
        found = _ODD_CODE.match(text, at)
        if found is None:
            return at + 1                                     # (ESC before something no code begins with)
        numbers = _NO_NUMBER.sub(self._controls, found[2])
        if found[4]:
            self._code(found[1], numbers, found[3], found[4])
        return found.end()

    def _controls(self, found) -> str:
        for letter in found[0]:
            self._control(letter)
        return ""

    def _code(self, mark: str, numbers: str, between: str, letter: str) -> None:
        if letter == "m":
            if not mark and not between:
                pen = self._pen.then.get(numbers)
                self._pen = pen if pen is not None else self._pen_after(numbers)
            return
        act = _CODES.get(mark + between + letter)
        if act is None:
            return
        try:
            act(self, [min(int(n or 0), MOST) for n in numbers.split(";")])
        except ValueError:                                    # (colons, or a number of thousands of digits)
            pass

    def _short_code(self, between: str, letter: str) -> None:
        if between in ("(", ")"):
            self._sets[between == ")"] = _CHARSETS.get(letter)
            self._table = self._sets[self._set]
            return
        act = _SHORT_CODES.get(between + letter)
        if act is not None:
            act(self)

    def _control(self, letter: str) -> None:
        if letter in "\n\x0b\x0c":
            self._line_feed()
        elif letter == "\r":
            self.x = 0
        elif letter == "\b":
            self._left([1])
        elif letter == "\t":
            self._tab([1])
        elif letter in "\x0e\x0f":                            # the other set of letters, and back
            self._set = int(letter == "\x0e")
            self._table = self._sets[self._set]

    # ==================================================================
    # Writing
    # ==================================================================
    def _write(self, text: str) -> None:
        """Put letters at the cursor; where a row is full, they go on in the next one."""
        if self._table is not None:
            text = text.translate(self._table)
        if self._inserts or not self._wraps or not (
                text.isascii() or set(map(_WIDTHS.__getitem__, set(text))) == _NARROW):
            self._write_each(text)
            return
        cells = list(map(self._pen.__getitem__, text))
        self._last = text[-1]
        x, columns = self.x, self.columns
        while cells:
            if x >= columns:
                self._down()
                x = 0
            row = self.rows[self.y]
            if x != len(row):
                self._make_room(row, x)
            room = columns - x
            row[x:x + len(cells)] = cells if len(cells) <= room else cells[:room]
            x = min(x + len(cells), columns)
            if x < len(row) and not row[x].letter:
                row[x] = BLANK                                # (half of a wide letter was written over)
            cells = cells[room:]
        self.x = x

    def _write_each(self, text: str) -> None:
        """The same letter by letter: some take two cells or none, or others have to make room."""
        for letter in text:
            width = _WIDTHS[letter]
            if not width:
                self._join(letter)
                continue
            if self.x + width > self.columns:
                if self._wraps:
                    self.x = 0
                    self._down()
                else:
                    self.x = self.columns - width
            row, x = self.rows[self.y], self.x
            self._make_room(row, x)
            row[x:x if self._inserts else x + width] = [self._pen[letter], self._pen[""]][:width]
            del row[self.columns:]
            self.x = x + width
            self._mend(row, self.x)
            self._last = letter

    @staticmethod
    def _make_room(row: List[Cell], x: int) -> None:
        """Before something is written at ``x``: the row reaches that far, and a wide letter that
        loses its second half there is gone."""
        if x > len(row):
            row.extend([BLANK] * (x - len(row)))
        elif 0 < x < len(row) and not row[x].letter:
            row[x - 1] = BLANK

    @staticmethod
    def _mend(row: List[Cell], x: int) -> None:
        """After something was written up to ``x``: the second half of a wide letter that lost its
        first there is gone."""
        if x < len(row) and not row[x].letter:
            row[x] = BLANK

    def _join(self, letter: str) -> None:
        """A letter without a width: an accent goes onto the letter before it, others aren't seen
        (they join emoji, or say which way text runs)."""
        if category(letter) not in ("Mn", "Me") or "\ufe00" <= letter <= "\ufe0f" or letter >= "\U000e0100":
            return
        row, at = self.rows[self.y], self.x - 1
        if 0 < at < len(row) and not row[at].letter:
            at -= 1
        if 0 <= at < len(row) and len(row[at].letter) < 8:
            row[at] = Cell(normalize("NFC", row[at].letter + letter), row[at].look)

    def _repeat(self, numbers: List[int]) -> None:
        if self._last:
            self._write(self._last * (numbers[0] or 1))

    # ==================================================================
    # Looks
    # ==================================================================
    def _pen_for(self, look: Look) -> _Pen:
        pen = self._pens.get(look)
        if pen is None:
            if len(self._pens) >= MOST_LOOKS:
                for old in self._pens.values():               # (they know each other: a ring of objects)
                    old.then.clear()
                self._pens.clear()
            pen = self._pens[look] = _Pen(look)
        return pen

    def _pen_after(self, numbers: str) -> _Pen:
        before = self._pen
        try:
            after = self._pen_for(look_after(before.look, numbers))
        except (ValueError, IndexError):
            return before
        if len(before.then) < MOST_LOOKS:
            before.then[numbers] = after
        return after

    # ==================================================================
    # Moving
    # ==================================================================
    def _line_feed(self) -> None:
        self._down()
        if self._new_line:
            self.x = 0

    def _down(self) -> None:
        """A row down. At the bottom of the rows that scroll, they go up by one instead."""
        if self.y == self.bottom:
            self._scroll_up([1])
        elif self.y < self.lines - 1:
            self.y += 1

    def _up(self) -> None:
        if self.y == self.top:
            self._scroll_down([1])
        elif self.y:
            self.y -= 1

    def _next_line(self) -> None:
        self.x = 0
        self._down()

    def _scroll_up(self, numbers: List[int]) -> None:
        count = numbers[0] or 1
        if self.top == 0 and self._aside is None:
            self._keep(self.rows[:min(count, self.bottom + 1)])
        self._move_rows(self.top, count)

    def _scroll_down(self, numbers: List[int]) -> None:
        if len(numbers) == 1:                                 # (with five it is about the mouse)
            self._move_rows(self.top, -(numbers[0] or 1))

    def _keep(self, rows: List[List[Cell]]) -> None:
        """Rows that leave at the top go to the scroll-back."""
        for row in rows:
            while row and row[-1] is BLANK:
                row.pop()
            self.scrollback.append(tuple(row))
        self.pushed += len(rows)

    def _move_rows(self, first: int, count: int) -> None:
        """The rows from ``first`` to the last that scrolls go up by ``count``, or down if it is
        negative; blank ones come in."""
        rows, end = self.rows, self.bottom + 1
        new = [self._blank_row() for _ in range(min(abs(count), end - first))]
        if count > 0:
            rows[first:end] = rows[first + len(new):end] + new
        else:
            rows[first:end] = new + rows[first:end - len(new)]

    def _blank_row(self) -> List[Cell]:
        blank = self._pen.blank
        return [] if blank is BLANK else [blank] * self.columns

    def _cursor_up(self, numbers: List[int]) -> None:
        self.y = max(self.y - (numbers[0] or 1), self.top if self.y >= self.top else 0)

    def _cursor_down(self, numbers: List[int]) -> None:
        self.y = min(self.y + (numbers[0] or 1), self.bottom if self.y <= self.bottom else self.lines - 1)

    def _left(self, numbers: List[int]) -> None:
        self.x = max(0, min(self.x, self.columns - 1) - (numbers[0] or 1))

    def _right(self, numbers: List[int]) -> None:
        self.x = min(self.x + (numbers[0] or 1), self.columns - 1)

    def _lines_up(self, numbers: List[int]) -> None:
        self._cursor_up(numbers)
        self.x = 0

    def _lines_down(self, numbers: List[int]) -> None:
        self._cursor_down(numbers)
        self.x = 0

    def _to_column(self, numbers: List[int]) -> None:
        self.x = min(numbers[0] or 1, self.columns) - 1

    def _to_row(self, numbers: List[int]) -> None:
        row = (numbers[0] or 1) - 1
        self.y = min(row + self.top, self.bottom) if self._origin else min(row, self.lines - 1)

    def _to(self, numbers: List[int]) -> None:
        self._to_row(numbers)
        self._to_column(numbers[1:] or [1])

    def _set_region(self, numbers: List[int]) -> None:
        """The rows that scroll; the others stay (a title, a status line)."""
        top = (numbers[0] or 1) - 1
        bottom = min(len(numbers) > 1 and numbers[1] or self.lines, self.lines) - 1
        if top < bottom:
            self.top, self.bottom = top, bottom
            self._to([1, 1])

    # -- tabs
    def _tab(self, numbers: List[int]) -> None:
        for _ in range(min(numbers[0] or 1, self.columns)):
            if self._stops is None:
                self.x = min((self.x // 8 + 1) * 8, self.columns - 1)
            else:
                self.x = min((stop for stop in self._stops if self.x < stop < self.columns), default=self.columns - 1)

    def _tab_back(self, numbers: List[int]) -> None:
        for _ in range(min(numbers[0] or 1, self.columns)):
            if self._stops is None:
                self.x = max(0, (self.x - 1) // 8 * 8)
            else:
                self.x = max((stop for stop in self._stops if stop < self.x), default=0)

    def _add_stop(self) -> None:
        self._own_stops().add(self.x)

    def _drop_stop(self, numbers: List[int]) -> None:
        if numbers[0] == 3:
            self._stops = set()
        elif numbers[0] == 0:
            self._own_stops().discard(self.x)

    def _own_stops(self) -> set:
        if self._stops is None:
            self._stops = set(range(8, MOST, 8))
        return self._stops

    # ==================================================================
    # Erasing, inserting, deleting
    # ==================================================================
    def _erase_in_row(self, numbers: List[int]) -> None:
        how, blank = numbers[0], self._pen.blank
        row, x = self.rows[self.y], self.x
        if how == 0 and x < self.columns:
            self._fill(row, x, self.columns)
        elif how == 1:
            self._fill(row, 0, min(x + 1, self.columns))
        elif how == 2:
            row[:] = [] if blank is BLANK else [blank] * self.columns

    def _fill(self, row: List[Cell], first: int, end: int) -> None:
        """Erase ``row`` from ``first`` up to ``end``."""
        blank = self._pen.blank
        if blank is BLANK and end >= len(row):
            del row[first:]
            return
        self._make_room(row, first)
        row[first:end] = [blank] * (end - first)
        self._mend(row, end)

    def _erase(self, numbers: List[int]) -> None:
        how = numbers[0]
        if how == 3:                                          # what `clear` also asks for
            self.scrollback.clear()
            return
        if how in (0, 1):
            self._erase_in_row(numbers)
        first, end = {0: (self.y + 1, self.lines), 1: (0, self.y), 2: (0, self.lines)}.get(how, (0, 0))
        for y in range(first, end):
            self.rows[y] = self._blank_row()

    def _erase_letters(self, numbers: List[int]) -> None:
        if self.x < self.columns:
            self._fill(self.rows[self.y], self.x, min(self.x + (numbers[0] or 1), self.columns))

    def _insert_letters(self, numbers: List[int]) -> None:
        row, x = self.rows[self.y], self.x
        if x < self.columns:
            self._make_room(row, x)
            count = min(numbers[0] or 1, self.columns - x)
            row[x:x] = [self._pen.blank] * count
            self._mend(row, x + count)
            del row[self.columns:]

    def _delete_letters(self, numbers: List[int]) -> None:
        row, x, blank = self.rows[self.y], self.x, self._pen.blank
        count = min(numbers[0] or 1, self.columns - x)
        if count <= 0:
            return
        if blank is not BLANK:                                # (what comes in at the end has the background)
            row.extend([BLANK] * (self.columns - len(row)) + [blank] * count)
        if x < len(row):
            self._make_room(row, x)
            del row[x:x + count]
            self._mend(row, x)

    def _insert_rows(self, numbers: List[int]) -> None:
        if self.top <= self.y <= self.bottom:
            self._move_rows(self.y, -(numbers[0] or 1))
            self.x = 0

    def _delete_rows(self, numbers: List[int]) -> None:
        if self.top <= self.y <= self.bottom:
            self._move_rows(self.y, numbers[0] or 1)
            self.x = 0

    def _fill_with_e(self) -> None:                           # (a test picture)
        self.rows = [[self._pen["E"]] * self.columns for _ in range(self.lines)]

    # ==================================================================
    # Modes, the cursor kept for later, the second screen
    # ==================================================================
    def _switch(self, on: bool, private: bool, numbers: List[int]) -> None:
        for number in numbers:
            name = (_PRIVATE_MODES if private else _MODES).get(number)
            if name is not None:
                setattr(self, name, on)
                if name == "_origin":
                    self._to([1, 1])
            elif private and number in (47, 1047, 1049):
                self._second_screen(on, number == 1049)
            elif private and number == 1048:
                self._save() if on else self._restore()

    def _second_screen(self, on: bool, with_cursor: bool) -> None:
        """Full-screen programs (less, vim, htop) get a screen of their own; the first is as it was
        when they are gone."""
        if on == (self._aside is not None):
            return
        if on:
            if with_cursor:
                self._save()
            self._aside, self.rows = self.rows, [[] for _ in range(self.lines)]
            self._saved, self._saved_aside = None, self._saved
            return
        self.rows, self._aside = self._aside, None
        self._saved, self._saved_aside = self._saved_aside, None
        if with_cursor and self._saved:
            self.y = self._saved[1]
        self._fit_rows()                                      # (the size may be another now)
        if with_cursor:
            y = self.y
            self._restore()
            self.y = y

    def _save(self) -> None:
        self._saved = (self.x, self.y, self._pen.look, list(self._sets), self._set, self._origin, self._wraps)

    def _restore(self) -> None:
        x, y, look, sets, self._set, self._origin, self._wraps = self._saved or (
            0, 0, PLAIN, [None, None], 0, False, True)
        self.x, self.y = min(x, self.columns - 1), min(y, self.lines - 1)
        self._pen, self._sets = self._pen_for(look), list(sets)
        self._table = self._sets[self._set]

    # ==================================================================
    # Questions a program asks its terminal
    # ==================================================================
    def _what_are_you(self, numbers: List[int]) -> None:
        if numbers[0] == 0:
            self.reply("\x1b[?6c")

    def _how_are_you(self, numbers: List[int]) -> None:
        if numbers[0] == 5:
            self.reply("\x1b[0n")
        elif numbers[0] == 6:                                 # where the cursor is
            row = self.y - (self.top if self._origin else 0)
            self.reply(f"\x1b[{row + 1};{min(self.x, self.columns - 1) + 1}R")

    # ==================================================================
    # Another size
    # ==================================================================
    def resize(self, columns: int, lines: int) -> None:
        """With fewer rows, those at the top leave - to the scroll-back - as far as needed to keep
        the cursor's row on the screen."""
        self.columns, self.lines = columns, lines
        self._fit_rows()
        self.top, self.bottom = 0, lines - 1
        self.x = min(self.x, columns)

    def _fit_rows(self) -> None:
        rows, above = self.rows, max(0, self.y + 1 - self.lines)
        if above:
            if self._aside is None:
                self._keep(rows[:above])
            del rows[:above]
            self.y -= above
        del rows[self.lines:]
        rows.extend([] for _ in range(self.lines - len(rows)))
        for row in rows:
            del row[self.columns:]


_MODES = {4: "_inserts", 20: "_new_line"}
_PRIVATE_MODES = {1: "application_keys", 5: "inverted", 6: "_origin", 7: "_wraps", 25: "cursor_shown",
                  2004: "marks_pastes"}
_CODES: Dict[str, Callable] = {
    "@": Screen._insert_letters, "A": Screen._cursor_up, "B": Screen._cursor_down, "C": Screen._right, "D": Screen._left,
    "E": Screen._lines_down, "F": Screen._lines_up, "G": Screen._to_column, "H": Screen._to, "I": Screen._tab,
    "J": Screen._erase, "?J": Screen._erase, "K": Screen._erase_in_row, "?K": Screen._erase_in_row,
    "L": Screen._insert_rows, "M": Screen._delete_rows, "P": Screen._delete_letters, "S": Screen._scroll_up,
    "T": Screen._scroll_down, "X": Screen._erase_letters, "Z": Screen._tab_back, "`": Screen._to_column,
    "a": Screen._right, "b": Screen._repeat, "c": Screen._what_are_you, "d": Screen._to_row, "e": Screen._cursor_down,
    "f": Screen._to, "g": Screen._drop_stop, "n": Screen._how_are_you, "r": Screen._set_region,
    "h": lambda screen, numbers: screen._switch(True, False, numbers),
    "l": lambda screen, numbers: screen._switch(False, False, numbers),
    "?h": lambda screen, numbers: screen._switch(True, True, numbers),
    "?l": lambda screen, numbers: screen._switch(False, True, numbers),
    "s": lambda screen, numbers: screen._save(), "u": lambda screen, numbers: screen._restore(),
    "!p": lambda screen, numbers: screen._soft_reset()}
_SHORT_CODES: Dict[str, Callable] = {
    "7": Screen._save, "8": Screen._restore, "D": Screen._down, "E": Screen._next_line, "H": Screen._add_stop,
    "M": Screen._up, "c": Screen.reset, "#8": Screen._fill_with_e}
