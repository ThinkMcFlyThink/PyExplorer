"""
Treemaps: every file a block as big as it is, folders as frames around their files. Disk usage and
the Duplicates merge page draw theirs with this.

    class UsageTreemap(Treemap)   says what is in a folder (``inside``), what a block is called and
                                  what colour it has; laying out, drawing, hovering and clicking is here
    squarify(areas, x, y, w, h)   boxes for areas (biggest first), as square as possible

Flat like the rest of the interface: square blocks with a small gap between them instead of
outlines, folders as panels in the theme's colours.

A map has tens of thousands of blocks, so each costs little: plain numbers, files too small to be
drawn are left out before they cost anything, all files of one colour are drawn with one call, and
while the window is being resized the last picture is stretched (REDRAW_AFTER).
"""
from __future__ import annotations

from operator import itemgetter
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .themes import best_text_on

LEFT_TOP = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
REDRAW_AFTER = 80                        # ms after the last change of size

Box = Tuple[float, float, float, float]  # x, y, width, height


def squarify(areas: List[float], x: float, y: float, w: float, h: float) -> List[Box]:
    """Boxes for ``areas`` (biggest first, adding up to w * h), as square as possible
    (Bruls, Huizing & van Wijk's "squarified treemaps")."""
    out: List[Box] = []
    start, count = 0, len(areas)
    while start < count:
        # A row along the shorter side takes areas as long as that makes its blocks squarer. The worst of them is
        # its biggest (the longest one way) or its smallest (the longest the other way).
        square = min(w, h) ** 2
        most = least = areas[start]
        total, worst, end = 0.0, 0.0, start
        while end < count:
            area = areas[end]
            most, least = max(most, area), min(least, area)
            whole = total + area
            if square > 0:
                now = max(square * most / (whole * whole), whole * whole / (square * least))
                if now > worst and end > start:
                    break
                worst = now
            total, end = whole, end + 1
        if w >= h:                                     # a column along the left
            wide = total / h if h else 0.0
            at = y
            for area in areas[start:end]:
                tall = area / wide if wide else 0.0
                out.append((x, at, wide, tall))
                at += tall
            x, w = x + wide, w - wide
        else:                                          # a row along the top
            tall = total / w if w else 0.0
            at = x
            for area in areas[start:end]:
                wide = area / tall if tall else 0.0
                out.append((at, y, wide, tall))
                at += wide
            y, h = y + tall, h - tall
        start = end
    return out


class Block:
    """``item``: what it stands for, None for "many small items"."""
    __slots__ = ("x", "y", "w", "h", "item", "folder", "name", "end")

    def __init__(self, box: Box, item, folder: bool, name: str) -> None:
        self.x, self.y, self.w, self.h = box
        self.item, self.folder, self.name = item, folder, name
        self.end = 0                     # where the blocks inside it end, in the map's list

    @property
    def rect(self) -> QRectF:
        return QRectF(self.x, self.y, self.w, self.h)

    def pixels(self) -> QRect:
        """What it covers on screen: whole pixels (square edges stay crisp), less one at the right
        and bottom - the gap that sets it apart from the next."""
        left, top = round(self.x), round(self.y)
        width, height = round(self.x + self.w) - left, round(self.y + self.h) - top
        gap = 1 if width > 2 and height > 2 else 0
        return QRect(left, top, max(0, width - gap), max(0, height - gap))

    def holds(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h

    def has_room(self, size: Tuple[int, int]) -> bool:
        return self.w > size[0] and self.h > size[1]


class Look(NamedTuple):
    """The colours of everything but the files' blocks."""
    bg: str
    folder: str
    frame: str
    title: str
    accent: str                              # the outline of the selected block
    fg: str                                  # ...and of the one under the mouse


class Treemap(QWidget):
    MIN_SIDE = 3.0                           # px: smaller blocks are not drawn one by one
    MAX_BLOCKS = 40_000
    MAX_DEPTH = 12
    TITLE_FROM = (50, 40)                    # a folder's block has its name above it from this size (w, h)
    LABEL_FROM = (60, 16)                    # ...and a file's block its name in it from this one
    MARGIN = 4                               # px from a block's side to its name
    NOTHING = ""                             # shown while there is nothing to draw

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.selected = None                 # an item
        self._blocks: List[Block] = []       # a folder's come right after it
        self._outlined: Optional[Block] = None                       # the selected item's
        self._pixmap: Optional[QPixmap] = None
        self._pixmap_for = None              # (size, device pixel ratio) it was drawn for
        self._hover: Optional[Block] = None
        self._soon = QTimer(self, singleShot=True, interval=REDRAW_AFTER, timeout=self.update)
        self.setMouseTracking(True)

    # -- for subclasses ------------------------------------------------------------------
    def top(self):
        """The folder that is drawn, or None."""
        raise NotImplementedError

    def inside(self, folder, share: float) -> Tuple[float, List[Tuple[float, object, bool, str]]]:
        """What all in ``folder`` adds up to, and (size, item, is it a folder, name) of what is at least ``share`` of
        that, in any order. (The others are too small to be drawn one by one.)"""
        raise NotImplementedError

    def look(self) -> Look:
        raise NotImplementedError

    def colours(self) -> Callable[[Block], str]:
        """Says a file's colour (``block.item`` None: that of "many small items"). Asked for once per drawing."""
        raise NotImplementedError

    def labelled(self, block: Block) -> bool:
        """Is a file's name written in its block, where there is room?"""
        return True

    def hovered(self, block: Optional[Block]) -> None:
        """The mouse is over another block now, or over none."""

    def clicked(self, block: Block, event) -> None:
        """Any button went down on a block (never on "many small items")."""

    # -- showing -------------------------------------------------------------------------
    def refresh(self) -> None:
        """What is shown changed: draw it again."""
        self._pixmap = None
        self.update()

    def set_selected(self, item) -> None:
        self.selected = item
        self._find_selected()
        self.update()

    def _find_selected(self) -> None:
        wanted = self.selected
        self._outlined = next((b for b in self._blocks if b.item == wanted), None) if wanted is not None else None

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._pixmap is not None:
            self._soon.start()

    def _layout(self) -> None:
        self._blocks, self._hover = [], None
        top = self.top()
        if top is not None:
            self._lay(top, (1.0, 1.0, self.width() - 2.0, self.height() - 2.0), 0)
        self._find_selected()

    def _lay(self, folder, box: Box, depth: int) -> None:
        x, y, w, h = box
        if w < self.MIN_SIDE or h < self.MIN_SIDE or len(self._blocks) > self.MAX_BLOCKS:
            return
        total, items = self.inside(folder, self.MIN_SIDE * self.MIN_SIDE / (w * h))
        if total <= 0:
            return
        items.sort(key=itemgetter(0), reverse=True)
        rest = total - sum(i[0] for i in items)
        if rest > 0:                                         # the many tiny ones: one block for them all
            items.append((rest, None, False, "(many small items)"))
        scale = w * h / total
        for box, (_size, item, is_folder, name) in zip(squarify([i[0] * scale for i in items], x, y, w, h), items):
            block = Block(box, item, is_folder, name)
            self._blocks.append(block)
            if is_folder and depth < self.MAX_DEPTH:
                title = 12 if block.has_room(self.TITLE_FROM) else 0
                self._lay(item, (block.x + 2, block.y + 2 + title, block.w - 4, block.h - 4 - title), depth + 1)
            block.end = len(self._blocks)

    def _render(self) -> QPixmap:
        self._layout()
        # At the screen's own pixel density (2x, 150%...): a pixmap of the widget's size in
        # logical pixels was stretched to fit, and its text came out blurry.
        ratio = self.devicePixelRatioF()
        pm = QPixmap(self.size() * ratio)
        pm.setDevicePixelRatio(ratio)
        look = self.look()
        pm.fill(QColor(look.bg))
        p = QPainter(pm)
        small = p.font()
        small.setPointSizeF(max(6.0, small.pointSizeF() * 0.85))
        p.setFont(small)
        metrics = p.fontMetrics()

        def write(b: Block, left: int, top: int, bottom: int, ink: QColor) -> None:
            p.setPen(ink)
            p.drawText(b.rect.adjusted(left, top, -left, bottom).toRect(), LEFT_TOP,
                       metrics.elidedText(b.name, Qt.TextElideMode.ElideRight, int(b.w - 2 * left)))

        # First the folders, each on the one it is in; files cover none of them and not each other.
        fill, frame, title = QColor(look.folder), QPen(QColor(look.frame), 1), QColor(look.title)
        colour_of, files, named = self.colours(), {}, []
        for b in self._blocks:
            box = b.pixels()
            if b.folder:
                p.fillRect(box, fill)
                p.setPen(frame)
                p.drawRect(box.adjusted(0, 0, -1, -1))
                if b.has_room(self.TITLE_FROM):
                    write(b, 5, 1, 0, title)
                continue
            colour = colour_of(b)
            files.setdefault(colour, []).append(box)
            if b.has_room(self.LABEL_FROM) and self.labelled(b):
                named.append((b, colour))
        p.setPen(Qt.PenStyle.NoPen)
        for colour, boxes in files.items():
            p.setBrush(QColor(colour))
            p.drawRects(boxes)
        inks: Dict[str, QColor] = {}                         # a block's colour -> readable text on it
        for b, colour in named:
            ink = inks.get(colour)
            if ink is None:
                ink = inks[colour] = QColor(best_text_on(colour))
            write(b, self.MARGIN, 2, -1, ink)
        p.end()
        return pm

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        look = self.look()
        if self.top() is None:
            p.fillRect(self.rect(), QColor(look.bg))
            p.setPen(QColor(look.title))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self.NOTHING)
            return
        drawn_for = (self.size(), self.devicePixelRatioF())          # (the ratio changes on another screen)
        if self._pixmap is not None and self._pixmap_for != drawn_for and self._soon.isActive():
            p.drawPixmap(self.rect(), self._pixmap)                  # (being resized)
            return
        if self._pixmap is None or self._pixmap_for != drawn_for:
            self._pixmap, self._pixmap_for = self._render(), drawn_for
        p.drawPixmap(0, 0, self._pixmap)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self._outlined is not None:
            p.setPen(QPen(QColor(look.accent), 2))
            p.drawRect(QRectF(self._outlined.pixels()).adjusted(1, 1, -1, -1))       # (2 px, inside the block)
        if self._hover is not None:
            p.setPen(QPen(QColor(look.fg), 1))
            p.drawRect(self._hover.pixels().adjusted(0, 0, -1, -1))

    # -- mouse ---------------------------------------------------------------------------
    def block_at(self, pos) -> Optional[Block]:
        """The deepest one there."""
        x, y, found, n, end = pos.x(), pos.y(), None, 0, len(self._blocks)
        while n < end:
            block = self._blocks[n]
            if block.holds(x, y):
                found, n, end = block, n + 1, block.end
            else:
                n = block.end
        return found

    def mouseMoveEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not self._hover:
            self._hover = block
            self.hovered(block)
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def mousePressEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not None and block.item is not None:
            self.clicked(block, event)
