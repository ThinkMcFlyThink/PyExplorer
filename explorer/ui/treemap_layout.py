"""
Treemap layout - shared by the treemaps of Disk usage and Duplicates.

    squarify(areas, rect)   rectangles for areas (biggest first), as square as possible
    pixel_box(rect)         what a block covers on screen: whole pixels, a 1 px gap right and below
"""
from __future__ import annotations

from typing import List

from PySide6.QtCore import QRect, QRectF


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
