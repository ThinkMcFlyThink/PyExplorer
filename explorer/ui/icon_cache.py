"""
IconCache - icons kept in memory up to a number of BYTES, the least recently
used going first.

Thumbnails - and badged copies of them (a pin, a link arrow, a cloud) - are a
picture per file: a big photo folder makes thousands. Counting icons doesn't
bound the memory (800 thumbnails are 30 MB at 96 px, 200 MB at 256 px), so
they are counted by their pixels. Painted icons (file types) cost next to
nothing and are counted as ``min_cost``.
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Hashable, Optional, Tuple

from PySide6.QtGui import QIcon


def pixels_cost(icon: QIcon) -> int:
    """Bytes the pictures of ``icon`` take (an icon made from pictures; 0 for a painted one)."""
    return sum(s.width() * s.height() * 4 for s in icon.availableSizes())


class IconCache:
    def __init__(self, budget: int, min_cost: int = 4096) -> None:
        self.budget = budget
        self.min_cost = min_cost
        self.bytes = 0
        self._items: "OrderedDict[Hashable, Tuple[QIcon, int]]" = OrderedDict()

    def get(self, key: Hashable) -> Optional[QIcon]:
        item = self._items.get(key)
        if item is None:
            return None
        self._items.move_to_end(key)
        return item[0]

    def put(self, key: Hashable, icon: QIcon, cost: int = 0) -> QIcon:
        cost = max(self.min_cost, cost)
        old = self._items.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        self._items[key] = (icon, cost)
        self.bytes += cost
        while self.bytes > self.budget and len(self._items) > 1:
            _key, (_icon, gone) = self._items.popitem(last=False)
            self.bytes -= gone
        return icon

    def clear(self) -> None:
        self._items.clear()
        self.bytes = 0

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._items
