"""
Grid - where the items of a file list are when all are of one size: side by side in lines, as many as fit.

    across          down                 in groups (core/grouping.py)
    1 2 3 4         1 4 7                -- Today ----------
    5 6 7 8         2 5 8                1 2 3 4
    9               3 6 9                5
                                         -- Last week ------
                                         6 7 8

Each place follows from the item's number, so 100,000 files are laid out at once. Qt's own list views ask for the size
of every item, a thousand at a time: until they were through, the scroll bar was wrong and most files weren't anywhere
yet - and they began again whenever the window got wider.

Plain numbers, no Qt: pixels from the top left corner of the whole. Who shows it: ui/views/list_items.py.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Iterator, List, NamedTuple, Sequence, Tuple

Pair = Tuple[int, int]                 # (across, down)
Rect = Tuple[int, int, int, int]       # x, y, width, height


class Block(NamedTuple):
    """Lines of items, and the heading they are under."""
    heading: int                       # its row (-1: there is none)
    first: int                         # the first item's
    count: int
    lines: int
    start: int                         # where it begins, from the first line of all on
    items: int                         # where its lines begin: after the heading


class Grid:
    def __init__(self, count: int, room: int, cell: Pair, item: Pair, inset: int = 0, down: bool = False,
                 headings: Sequence[int] = (), heading_height: int = 0) -> None:
        """``count`` rows, ``headings`` among them. ``room``: how long a line can be. Each item has a ``cell`` and is
        drawn as ``item`` in it, ``inset`` from its left edge. ``down``: a line goes down, the next one is right of it."""
        self.count, self.room, self.cell, self.item, self.inset, self.down = count, room, cell, item, inset, down
        # In here everything is along a line, and from one line to the next.
        self._along, self._between = reversed(cell) if down else cell
        self.per_line = max(1, room // self._along)
        self.blocks: List[Block] = []
        at = 0
        for heading, following in zip(headings, (*headings[1:], count)) if headings else ((-1, count),):
            items, block = at + (heading_height if heading >= 0 else 0), following - heading - 1
            lines = -(-block // self.per_line)
            self.blocks.append(Block(heading, heading + 1, block, lines, at, items))
            at = items + lines * self._between
        self._rows = [max(0, block.heading) for block in self.blocks]             # (to find one by row, by place)
        self._starts = [block.start for block in self.blocks]
        across = self.per_line * self._along
        self.size: Pair = (at, across) if down else (across, at)
        self.shape = (self.per_line, cell, down)          # another one: the same rows are somewhere else

    def _block(self, row: int) -> int:
        return bisect_right(self._rows, row) - 1

    # -- where a row is, and what is somewhere -----------------------------------------------------
    def rect(self, row: int) -> Rect:
        block = self.blocks[self._block(row)]
        if row == block.heading:
            return 0, block.start, self.room, block.items - block.start
        line, n = divmod(row - block.first, self.per_line)
        along, between = n * self._along, block.items + line * self._between
        x, y = (between, along) if self.down else (along, between)
        return (x + self.inset, y, *self.item)

    def _lines(self, left: int, top: int, right: int, bottom: int) -> Iterator[Tuple[Block, int, int, int]]:
        """(block, line, first row, last row) of the items touching this area (its edges are part of it), line by line.
        A heading is line -1."""
        beside = left >= self.room or right < 0              # (of the headings, which are as wide as a line)
        left, right = left - self.inset, right - self.inset
        wide, high = self.item
        if self.down:
            left, top, right, bottom, wide, high = top, left, bottom, right, high, wide
        along, between, per_line = self._along, self._between, self.per_line
        # (The gap after an item isn't part of it: hence the first one that ends in there, the last one that starts.)
        n0, n1 = max(0, -((wide - 1 - left) // along)), min(per_line - 1, right // along)
        for block in self.blocks[max(0, bisect_right(self._starts, top) - 1):]:
            if block.start > bottom:
                break
            if block.heading >= 0 and block.items > top and not beside:
                yield block, -1, block.heading, block.heading
            if n0 > n1:
                continue
            for line in range(max(0, -((block.items + high - 1 - top) // between)), min(block.lines - 1, (bottom - block.items) // between) + 1):
                first = line * per_line + n0
                if first < block.count:
                    yield block, line, block.first + first, block.first + min(block.count - 1, line * per_line + n1)

    def within(self, left: int, top: int, right: int, bottom: int) -> List[Tuple[int, Rect]]:
        """[(row, where it is)] of everything that touches this area."""
        out: List[Tuple[int, Rect]] = []
        along, between, (wide, high) = self._along, self._between, self.item
        for block, line, first, last in self._lines(left, top, right, bottom):
            if line < 0:
                out.append((first, self.rect(first)))
                continue
            x, y = (first - block.first) % self.per_line * along, block.items + line * between
            if self.down:
                out += [(row, (y + self.inset, x + n * along, wide, high)) for n, row in enumerate(range(first, last + 1))]
            else:
                out += [(row, (x + self.inset + n * along, y, wide, high)) for n, row in enumerate(range(first, last + 1))]
        return out

    def runs(self, left: int, top: int, right: int, bottom: int) -> List[Pair]:
        """(first row, last row) of the rows that touch this area, as few of these as it takes. (No headings.)"""
        out: List[Pair] = []
        for _block, line, first, last in self._lines(left, top, right, bottom):
            if line < 0:
                continue
            if out and first == out[-1][1] + 1:
                out[-1] = out[-1][0], last
            else:
                out.append((first, last))
        return out

    def at(self, x: int, y: int) -> int:
        """The row there, -1: nothing is."""
        return next((first for _block, _line, first, _last in self._lines(x, y, x, y)), -1)

    # -- the arrow keys ----------------------------------------------------------------------------
    def _further(self, row: int, way: int) -> Iterator[int]:
        """In every line after ``row``'s (``way`` 1) or before it (-1), nearest first: the item at the same place in the
        line. A line that is too short for that: its last one."""
        n = self._block(row)
        block = self.blocks[n]
        line, place = (-1, 0) if row == block.heading else divmod(row - block.first, self.per_line)
        while True:
            line += way
            while 0 <= line < block.lines:
                yield block.first + min(block.count - 1, line * self.per_line + place)
                line += way
            n += way
            if not 0 <= n < len(self.blocks):
                return
            block = self.blocks[n]
            line = -1 if way > 0 else block.lines

    def next_line(self, row: int, way: int) -> int:
        """The item beside ``row`` in the next line, or the one before (``way`` -1). ``row`` itself: there is no such line."""
        return next(self._further(row, way), row)

    def next_page(self, row: int, way: int, page: int) -> int:
        """...as many lines further as are to be seen at once, ``page`` pixels. In lines that go down: first to its end."""
        block = self.blocks[self._block(row)]
        if self.down:
            line = (row - block.first) // self.per_line * self.per_line + block.first
            end = min(line + self.per_line, block.first + block.count) - 1 if way > 0 else line
            if row != end:
                return end
        axis, found = 0 if self.down else 1, row
        here = self.rect(row)
        for other in self._further(row, way):
            there = self.rect(other)
            low, high = (here, there) if way > 0 else (there, here)
            if found != row and high[axis] + high[axis + 2] - low[axis] > page:
                break                                        # (always one line at least)
            found = other
        return found
