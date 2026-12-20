"""
Treemaps: every file a block as big as it is, folders as frames around their files. Disk usage and
the Duplicates merge page draw theirs with this.

    class UsageTreemap(Treemap)   says what is in a folder (``inside``), what a block is called and
                                  what colour it has; laying out, drawing, hovering and clicking is here
    squarify(areas, rect)         rectangles for areas (biggest first), as square as possible
    pixel_box(rect)               what a block covers on screen: whole pixels, a 1 px gap right and below

Flat like the rest of the interface: square blocks with a small gap between them instead of
outlines, folders as panels in the theme's colours.
"""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .themes import best_text_on

LEFT_TOP = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)


def squarify(areas: List[float], rect: QRectF) -> List[QRectF]:
    """Rectangles for ``areas`` (biggest first, adding up to rect's area), as square as possible
    (Bruls, Huizing & van Wijk's "squarified treemaps")."""
    out: List[QRectF] = []
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    i, row = 0, []

    def worst(items: List[float], side: float) -> float:
        s = sum(items)
        if s <= 0 or side <= 0:
            return float("inf")
        return max(max(side * side * a / (s * s), (s * s) / (side * side * a)) for a in items if a > 0)

    def place(items: List[float]) -> None:
        nonlocal x, y, w, h
        s = sum(items)
        if w >= h:                                     # a column along the left
            width = s / h if h else 0
            yy = y
            for a in items:
                hh = a / width if width else 0
                out.append(QRectF(x, yy, width, hh))
                yy += hh
            x, w = x + width, w - width
        else:                                          # a row along the top
            height = s / w if w else 0
            xx = x
            for a in items:
                ww = a / height if height else 0
                out.append(QRectF(xx, y, ww, height))
                xx += ww
            y, h = y + height, h - height

    while i < len(areas):
        side = min(w, h)
        candidate = row + [areas[i]]
        if not row or worst(candidate, side) <= worst(row, side):
            row = candidate
            i += 1
        else:
            place(row)
            row = []
    if row:
        place(row)
    return out


def pixel_box(rect: QRectF) -> QRect:
    """What a block covers on screen: its rect on whole pixels (square edges stay crisp),
    less one pixel at the right and bottom - the gap that sets it apart from the next."""
    left, top = round(rect.left()), round(rect.top())
    width, height = round(rect.right()) - left, round(rect.bottom()) - top
    gap = 1 if width > 2 and height > 2 else 0
    return QRect(left, top, max(0, width - gap), max(0, height - gap))


class Block:
    """``item``: what it stands for, None for "many small items"."""
    __slots__ = ("rect", "item", "folder", "name")

    def __init__(self, rect: QRectF, item, folder: bool, name: str) -> None:
        self.rect, self.item, self.folder, self.name = rect, item, folder, name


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
        self._blocks: List[Block] = []
        self._pixmap: Optional[QPixmap] = None
        self._pixmap_for = None              # (size, device pixel ratio) it was drawn for
        self._hover: Optional[Block] = None
        self.setMouseTracking(True)

    # -- for subclasses ------------------------------------------------------------------
    def top(self):
        """The folder that is drawn, or None."""
        raise NotImplementedError

    def inside(self, folder) -> List[Tuple[float, object, bool, str]]:
        """(size, item, is it a folder, name) of what is in ``folder``, in any order."""
        raise NotImplementedError

    def look(self) -> Look:
        raise NotImplementedError

    def colour(self, block: Block) -> str:
        """A file's colour (``block.item`` None: that of "many small items")."""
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
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._pixmap = None

    def _layout(self) -> None:
        self._blocks = []
        top = self.top()
        if top is not None:
            self._lay(top, QRectF(self.rect()).adjusted(1, 1, -1, -1), 0)

    def _lay(self, folder, rect: QRectF, depth: int) -> None:
        if rect.width() < self.MIN_SIDE or rect.height() < self.MIN_SIDE or len(self._blocks) > self.MAX_BLOCKS:
            return
        items = sorted((i for i in self.inside(folder) if i[0] > 0), key=lambda i: i[0], reverse=True)
        total = sum(i[0] for i in items)
        if total <= 0:
            return
        scale = rect.width() * rect.height() / total
        areas, kept, rest = [], [], 0.0
        for size, item, is_folder, name in items:
            area = size * scale
            if area < self.MIN_SIDE * self.MIN_SIDE and kept:
                rest += area                                 # the many tiny ones: one block for them all
                continue
            areas.append(area)
            kept.append((item, is_folder, name))
        if rest:
            areas.append(rest)
            kept.append((None, False, "(many small items)"))
        for r, (item, is_folder, name) in zip(squarify(areas, rect), kept):
            self._blocks.append(Block(r, item, is_folder, name))
            if is_folder and depth < self.MAX_DEPTH:
                self._lay(item, r.adjusted(2, 2 + (12 if self._has_room(r, self.TITLE_FROM) else 0), -2, -2), depth + 1)

    @staticmethod
    def _has_room(rect: QRectF, size: Tuple[int, int]) -> bool:
        return rect.width() > size[0] and rect.height() > size[1]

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

        def write(rect: QRectF, left: int, top: int, bottom: int, text: str, ink: QColor) -> None:
            p.setPen(ink)
            p.drawText(rect.adjusted(left, top, -left, bottom).toRect(), LEFT_TOP,
                       metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width() - 2 * left)))

        inks: Dict[str, QColor] = {}                         # a block's colour -> readable text on it
        for b in self._blocks:
            box = pixel_box(b.rect)
            if b.folder:
                p.fillRect(box, QColor(look.folder))
                p.setPen(QPen(QColor(look.frame), 1))
                p.drawRect(box.adjusted(0, 0, -1, -1))
                if self._has_room(b.rect, self.TITLE_FROM):
                    write(b.rect, 5, 1, 0, b.name, QColor(look.title))
                continue
            colour = self.colour(b)
            p.fillRect(box, QColor(colour))
            if self._has_room(b.rect, self.LABEL_FROM) and self.labelled(b):
                ink = inks.get(colour)
                if ink is None:
                    ink = inks[colour] = QColor(best_text_on(colour))
                write(b.rect, self.MARGIN, 2, -1, b.name, ink)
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
        if self._pixmap is None or self._pixmap_for != drawn_for:
            self._pixmap, self._pixmap_for = self._render(), drawn_for
        p.drawPixmap(0, 0, self._pixmap)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for b in self._blocks:
            if b.item is not None and b.item == self.selected:
                p.setPen(QPen(QColor(look.accent), 2))
                p.drawRect(QRectF(pixel_box(b.rect)).adjusted(1, 1, -1, -1))     # (2 px, inside the block)
                break
        if self._hover is not None:
            p.setPen(QPen(QColor(look.fg), 1))
            p.drawRect(pixel_box(self._hover.rect).adjusted(0, 0, -1, -1))

    # -- mouse ---------------------------------------------------------------------------
    def block_at(self, pos) -> Optional[Block]:
        point = QPointF(pos)
        return next((b for b in reversed(self._blocks) if b.rect.contains(point)), None)    # (the deepest is drawn last)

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
