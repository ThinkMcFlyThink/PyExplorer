"""
UsageTab - "Disk usage": what takes up the space under a folder, in the spirit of
WizTree. Right-click a folder or drive -> "Analyse disk usage", or Tools -> Disk usage.

    ┌ Disk usage ─ /home/me · 212 GB in 1,204,551 files ──── [Change folder…] [Rescan] ┐
    │ Name                 ▕ % of folder ▏   Size    Files  Folders │ Types │ Largest  │
    │ ▾ me                 ▕████████████▏ 212 GB  1.2 M     98 k    │ .mkv   92 GB 43 %  │
    │   ▸ Videos           ▕██████▏        92 GB    310    44      │ .iso   31 GB 15 %  │
    │   ▸ .cache           ▕██▏            25 GB  402 k    12 k    │ .jpg   12 GB  6 %  │
    ├──────────────────────────────────────────────────────────────────────────────────┤
    │ ▲ /home/me/Videos                                                                 │
    │ ┌──────────────┬────────┬─────┐  the treemap: every file a block as big as the   │
    │ │ film.mkv     │ ...    │     │  space it takes, folders as frames around their  │
    │ └──────────────┴────────┴─────┘  files, coloured by kind of file                  │
    └──────────────────────────────────────────────────────────────────────────────────┘

The three parts follow each other: select a folder (in the tree, a block or the
Largest list) and the treemap shows it; select a type and its files light up.
Right-click anything: open it, show it in a folder, rescan, or delete it (the
totals update). It opens in a window of its own or as a tab (its button).
The reading itself is services/disk_usage.py.

Shared with Search (Settings -> Search -> "Share what is read with Disk usage"):
folders are read through the search indexes, so a folder Search has indexed
opens here at once, and one read here can be searched at once. An index older
than "Re-read the disk after" is shown at once and read again behind it;
Rescan always reads the disk.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QMenu,
                               QProgressBar, QPushButton, QSplitter, QStyledItemDelegate, QTabWidget, QToolButton,
                               QTreeView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.fileinfo import EXT_CATEGORY, FileEntry
from ...core.formatting import ago, human_size
from ...core.tasks import Cancelled, CancelToken
from ...services.disk_usage import Node, Scan, from_index
from ...services.file_index import Cancelled as IndexCancelled
from ..columns import manage_columns
from .base import UtilityTab

COLUMNS = ["Name", "% of folder", "Size", "On disk", "Files", "Folders"]
PERCENT_ROLE = Qt.ItemDataRole.UserRole + 11


def category_colour(name: str) -> str:
    from ..icons import CATEGORY_COLORS
    dot = name.rfind(".")
    ext = name[dot + 1:].lower() if dot > 0 else ""
    return CATEGORY_COLORS.get(EXT_CATEGORY.get(ext, "other"), CATEGORY_COLORS["other"])


def _count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} M"
    if n >= 10_000:
        return f"{n / 1000:.0f} k"
    return f"{n:,}"


# ======================================================================
# The tree: folders and files, biggest first
# ======================================================================
class _Row:
    """One row of the tree: a folder (``node``) or a file (``index`` in ``owner``)."""
    __slots__ = ("owner", "node", "index", "parent_row", "number", "_children")

    def __init__(self, owner: Optional[Node], node: Optional[Node], index: int, parent_row, number: int) -> None:
        self.owner, self.node, self.index, self.parent_row, self.number = owner, node, index, parent_row, number
        self._children = None

    @property
    def is_dir(self) -> bool:
        return self.node is not None

    @property
    def size(self) -> int:
        return self.node.size if self.node is not None else self.owner.fsizes[self.index]

    @property
    def name(self) -> str:
        return self.node.name if self.node is not None else self.owner.fnames[self.index]

    @property
    def path(self) -> str:
        return self.node.path if self.node is not None else self.owner.file_path(self.index)

    def children(self) -> List["_Row"]:
        if self._children is None:
            node = self.node
            items: List[Tuple[int, int, object]] = [(d.size, 0, d) for d in node.dirs]
            items += [(size, 1, i) for i, size in enumerate(node.fsizes)]
            items.sort(key=lambda t: t[0], reverse=True)
            self._children = [_Row(node, ref if kind == 0 else None, ref if kind == 1 else -1, self, n)
                              for n, (_s, kind, ref) in enumerate(items)]
        return self._children


class UsageModel(QAbstractItemModel):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.scan: Optional[Scan] = None
        self._top: List[_Row] = []
        self._entries = {}

    def set_scan(self, scan: Optional[Scan]) -> None:
        self.beginResetModel()
        self.scan = scan
        self._top = [_Row(None, scan.root, -1, None, 0)] if scan is not None else []
        self._entries = {}
        self.endResetModel()

    def row_of(self, index: QModelIndex) -> Optional[_Row]:
        return index.internalPointer() if index.isValid() else None

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        rows = self._top if not parent.isValid() else parent.internalPointer().children()
        if 0 <= row < len(rows) and 0 <= column < len(COLUMNS):
            return self.createIndex(row, column, rows[row])
        return QModelIndex()

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: A003
        if not index.isValid():
            return QModelIndex()
        up = index.internalPointer().parent_row
        return QModelIndex() if up is None else self.createIndex(up.number, 0, up)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if not parent.isValid():
            return len(self._top)
        if parent.column() > 0:
            return 0
        row = parent.internalPointer()
        return len(row.children()) if row.is_dir else 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(COLUMNS)

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        if not parent.isValid():
            return bool(self._top)
        row = parent.internalPointer()
        return row.is_dir and parent.column() == 0 and bool(row.node.dirs or row.node.fnames)

    def headerData(self, section: int, orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole and section >= 2:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def _entry(self, row: _Row) -> FileEntry:
        key = id(row)
        e = self._entries.get(key)
        if e is None:
            e = self._entries[key] = FileEntry(row.name, row.path, "", row.is_dir, row.size)
        return e

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row: _Row = index.internalPointer()
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return row.name
            if col == 2:
                return human_size(row.size)
            if col == 3:
                if row.is_dir:
                    return human_size(row.node.alloc) if row.node.alloc else ""
                alloc = row.owner.fallocs[row.index]
                return human_size(alloc) if alloc else ""
            if col == 4:
                return _count(row.node.files) if row.is_dir else ""
            if col == 5:
                return _count(row.node.folders) if row.is_dir else ""
            return None
        if role == PERCENT_ROLE and col == 1:
            up = row.parent_row
            total = up.size if up is not None else row.size
            return (row.size / total) if total else 0.0
        if role == Qt.ItemDataRole.DecorationRole and col == 0:
            icons = self.ctx.icons
            return icons.folder_for(row.path) if row.is_dir else icons.file(self._entry(row))
        if role == Qt.ItemDataRole.TextAlignmentRole and col >= 2:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and col == 0:
            text = f"{row.path}\n{human_size(row.size)}"
            if row.is_dir and row.node.error:
                text += f"\nCouldn't be read: {row.node.error}"
            return text
        if role == Qt.ItemDataRole.ForegroundRole and row.is_dir and row.node.error:
            return QColor(self.ctx.theme.palette.get("error", "#d33"))
        return None

    def index_for(self, node: Node, file_index: Optional[int] = None) -> QModelIndex:
        """The row of a folder (or of file ``file_index`` in it), opening the way to it."""
        if not self._top:
            return QModelIndex()
        chain = node.chain()
        if chain[0] is not self._top[0].node:
            return QModelIndex()
        row = self._top[0]
        index = self.createIndex(0, 0, row)
        for step in chain[1:]:
            row = next((r for r in row.children() if r.node is step), None)
            if row is None:
                return QModelIndex()
            index = self.createIndex(row.number, 0, row)
        if file_index is not None:
            row = next((r for r in row.children() if r.node is None and r.index == file_index), None)
            if row is None:
                return index
            index = self.createIndex(row.number, 0, row)
        return index


class _PercentDelegate(QStyledItemDelegate):
    """The "% of folder" column: a bar and the number."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        fraction = index.data(PERCENT_ROLE) or 0.0
        pal = self.ctx.theme.palette
        r = option.rect.adjusted(4, 4, -4, -4)
        painter.save()
        painter.fillRect(r, QColor(pal.get("border", "#444")))              # (square, like the treemap)
        fill = QColor(pal.get("accent", "#3d8ee8"))
        fill.setAlphaF(0.75)
        painter.fillRect(QRect(r.left(), r.top(), round(r.width() * max(0.0, min(1.0, fraction))), r.height()), fill)
        painter.setPen(QColor(pal.get("fg", "#ddd")))
        painter.setFont(self._label_font(painter.font(), r.height()))
        painter.drawText(r.adjusted(6, 0, -6, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                         f"{fraction * 100:.1f} %")
        painter.restore()

    def _label_font(self, base: QFont, bar_height: int) -> QFont:
        """The "12.3 %" font: smaller than the list's, so the text sits inside the bar with a
        little room above and below it (worked out once per font and bar height)."""
        cache = self.__dict__.setdefault("_fonts", {})
        key = (base.key(), bar_height)
        font = cache.get(key)
        if font is None:
            font = QFont(base)
            size = base.pointSizeF() if base.pointSizeF() > 0 else 9.0
            size *= 0.85
            font.setPointSizeF(size)
            while size > 7.0 and QFontMetrics(font).height() > bar_height - 2:     # (a pixel above and below)
                size -= 0.5
                font.setPointSizeF(size)
            if len(cache) > 16:
                cache.clear()
            cache[key] = font
        return font


# ======================================================================
# The treemap
# ======================================================================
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


def _box(rect: QRectF) -> QRect:
    """What a block covers on screen: its rect on whole pixels (square edges stay crisp),
    less one pixel at the right and bottom - the gap that sets it apart from the next."""
    left, top = round(rect.left()), round(rect.top())
    width, height = round(rect.right()) - left, round(rect.bottom()) - top
    gap = 1 if width > 2 and height > 2 else 0
    return QRect(left, top, max(0, width - gap), max(0, height - gap))


class _Block:
    __slots__ = ("rect", "node", "index", "folder", "colour", "name")

    def __init__(self, rect: QRectF, node: Node, index: int, folder: bool, colour: str, name: str) -> None:
        self.rect, self.node, self.index, self.folder, self.colour, self.name = rect, node, index, folder, colour, name


class Treemap(QWidget):
    """Every file a block as big as the space it takes, folders as frames around their files."""
    picked = Signal(object, object)          # (folder node, file index or None): a click
    opened = Signal(object)                  # a double-click on a folder
    menu_requested = Signal(object, object, object)   # (node, file index or None, global position)

    MIN_SIDE = 3.0                           # px: smaller blocks are not drawn one by one
    MAX_BLOCKS = 40000

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.root: Optional[Node] = None
        self.selected: Tuple[Optional[Node], Optional[int]] = (None, None)
        self.highlight_ext: Optional[str] = None
        self._blocks: List[_Block] = []
        self._pixmap: Optional[QPixmap] = None
        self._pixmap_for = None                  # (size, device pixel ratio) it was drawn for
        self._hover: Optional[_Block] = None
        self.setMouseTracking(True)
        self.setMinimumHeight(120)

    def set_root(self, node: Optional[Node]) -> None:
        if node is not self.root:
            self.root = node
            self._pixmap = None
            self.update()

    def set_selected(self, node: Optional[Node], index: Optional[int]) -> None:
        self.selected = (node, index)
        self.update()

    def set_highlight(self, ext: Optional[str]) -> None:
        if ext != self.highlight_ext:
            self.highlight_ext = ext
            self._pixmap = None
            self.update()

    def refresh(self) -> None:
        self._pixmap = None
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._pixmap = None

    # -- layout ----------------------------------------------------------------------
    def _layout(self) -> None:
        self._blocks = []
        node = self.root
        if node is None or node.size <= 0:
            return
        self._lay(node, QRectF(self.rect()).adjusted(1, 1, -1, -1), 0)

    def _lay(self, node: Node, rect: QRectF, depth: int) -> None:
        if rect.width() < self.MIN_SIDE or rect.height() < self.MIN_SIDE or len(self._blocks) > self.MAX_BLOCKS:
            return
        items: List[Tuple[int, Optional[Node], int]] = [(d.size, d, -1) for d in node.dirs if d.size > 0]
        items += [(s, None, i) for i, s in enumerate(node.fsizes) if s > 0]
        items.sort(key=lambda t: t[0], reverse=True)
        total = sum(t[0] for t in items)
        if total <= 0:
            return
        scale = rect.width() * rect.height() / total
        areas, kept, rest = [], [], 0
        for size, sub, index in items:
            area = size * scale
            if area < self.MIN_SIDE * self.MIN_SIDE and kept:
                rest += area                                 # the many tiny ones: one block for them all
                continue
            areas.append(area)
            kept.append((sub, index))
        if rest:
            areas.append(rest)
            kept.append((None, -2))
        for r, (sub, index) in zip(squarify(areas, rect), kept):
            if sub is not None:
                self._blocks.append(_Block(r, sub, -1, True, "", sub.name))
                inner = r.adjusted(2, 2 + (12 if r.height() > 48 and r.width() > 60 else 0), -2, -2)
                if depth < 12:
                    self._lay(sub, inner, depth + 1)
            elif index == -2:
                self._blocks.append(_Block(r, node, -2, False, "#777777", "(many small items)"))
            else:
                name = node.fnames[index]
                self._blocks.append(_Block(r, node, index, False, category_colour(name), name))

    def _render(self) -> QPixmap:
        """The blocks, flat like the rest of the interface: files in their type's colour (the
        colours of the file icons), folders as panels in the theme's colours, square like the
        rest of the window, and a small gap between blocks instead of outlines."""
        from ..themes import best_text_on, mix
        self._layout()
        # At the screen's own pixel density (2x, 150%...): a pixmap of the widget's size in
        # logical pixels was stretched to fit, and its text came out blurry.
        ratio = self.devicePixelRatioF()
        pm = QPixmap(self.size() * ratio)
        pm.setDevicePixelRatio(ratio)
        pal = self.ctx.theme.palette
        bg, surface = pal.get("bg", "#202020"), pal.get("surface", "#2a2a2a")
        pm.fill(QColor(bg))
        p = QPainter(pm)
        p.setPen(Qt.PenStyle.NoPen)
        frame = QColor(pal.get("line_soft") or pal.get("border", "#555"))
        folder_fill = QColor(surface)
        title = QColor(pal.get("fg_dim", "#999"))
        faded = QColor(mix(pal.get("surface2", "#333333"), bg, 0.3))       # files not of the chosen type
        many = QColor(mix(pal.get("fg_dim", "#888888"), surface, 0.55))     # "(many small items)"
        small = p.font()
        small.setPointSizeF(max(6.0, small.pointSizeF() * 0.85))
        p.setFont(small)
        metrics = p.fontMetrics()
        ext = self.highlight_ext
        inks = {}                                                             # fill -> readable text colour
        left_top = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for b in self._blocks:
            r = b.rect
            box = _box(r)
            if b.folder:
                p.fillRect(box, folder_fill)
                p.setPen(QPen(frame, 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(box.adjusted(0, 0, -1, -1))
                p.setPen(Qt.PenStyle.NoPen)
                if r.height() > 48 and r.width() > 60:
                    p.setPen(title)
                    p.drawText(r.adjusted(5, 1, -5, 0).toRect(), left_top,
                               metrics.elidedText(b.name, Qt.TextElideMode.ElideRight, int(r.width() - 10)))
                    p.setPen(Qt.PenStyle.NoPen)
                continue
            if b.index == -2:
                colour = many
            else:
                colour = QColor(b.colour)
                if ext is not None and b.index >= 0:
                    dot = b.name.rfind(".")
                    mine = b.name[dot + 1:].lower() if dot > 0 else ""
                    if mine != ext:
                        colour = faded                                        # not the chosen type: in the background
            p.fillRect(box, colour)
            if r.width() > 70 and r.height() > 18:
                key = colour.rgb()
                ink = inks.get(key)
                if ink is None:
                    ink = inks[key] = QColor(best_text_on(colour.name()))
                p.setPen(ink)
                p.drawText(r.adjusted(5, 2, -5, -1).toRect(), left_top,
                           metrics.elidedText(b.name, Qt.TextElideMode.ElideRight, int(r.width() - 10)))
                p.setPen(Qt.PenStyle.NoPen)
        p.end()
        return pm

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        pal = self.ctx.theme.palette
        if self.root is None:
            p.fillRect(self.rect(), QColor(pal.get("bg", "#202020")))
            p.setPen(QColor(pal.get("fg_dim", "#999")))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "The treemap appears here after the scan")
            return
        drawn_for = (self.size(), self.devicePixelRatioF())          # (the ratio changes on another screen)
        if self._pixmap is None or self._pixmap_for != drawn_for:
            self._pixmap, self._pixmap_for = self._render(), drawn_for
        p.drawPixmap(0, 0, self._pixmap)
        p.setBrush(Qt.BrushStyle.NoBrush)
        accent = QColor(pal.get("accent", "#3d8ee8"))
        node, index = self.selected
        for b in self._blocks:
            if b.node is node and ((index is None and b.folder) or (index is not None and b.index == index
                                                                    and not b.folder)):
                p.setPen(QPen(accent, 2))
                p.drawRect(QRectF(_box(b.rect)).adjusted(1, 1, -1, -1))     # (2 px, inside the block)
                break
        if self._hover is not None:
            p.setPen(QPen(QColor(pal.get("fg", "#ddd")), 1))
            p.drawRect(_box(self._hover.rect).adjusted(0, 0, -1, -1))

    # -- mouse ---------------------------------------------------------------------------
    def block_at(self, pos) -> Optional[_Block]:
        point = QPointF(pos)
        for b in reversed(self._blocks):              # deepest (drawn last) first
            if b.rect.contains(point):
                return b
        return None

    def mouseMoveEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not self._hover:
            self._hover = block
            if block is None:
                self.setToolTip("")
            else:
                size = block.node.size if block.folder else (block.node.fsizes[block.index] if block.index >= 0 else 0)
                where = block.node.path if block.folder else os.path.join(block.node.path, block.name)
                self.setToolTip(f"{where}\n{human_size(size)}" if block.index != -2 else "Many small items")
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def mousePressEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is None or block.index == -2:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(block.node, None if block.folder else block.index)
        elif event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(block.node, None if block.folder else block.index,
                                     event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not None and block.folder:
            self.opened.emit(block.node)


# ======================================================================
# The utility
# ======================================================================
class UsageTab(UtilityTab):
    KIND = "usage"
    TITLE = "Disk usage"
    SHAPE = "treemap"

    def build(self, body: QVBoxLayout) -> None:
        ctx = self.ctx
        self.root_path = ""
        self.scan: Optional[Scan] = None
        self._token: Optional[CancelToken] = None
        self._scanning = False
        self._pending_rescans: set = set()
        self._rescan_timer = QTimer(self, singleShot=True, interval=600, timeout=self._rescan_changed)

        choose = QPushButton("Change folder…", self.header)
        choose.clicked.connect(self._choose)
        self.rescan_btn = QPushButton("Rescan", self.header)
        self.rescan_btn.setToolTip("Read the disk again (a scan shared with Search may be older)")
        self.rescan_btn.clicked.connect(lambda: self.start(self.root_path, fresh=True))
        self.header.buttons.addWidget(choose)
        self.header.buttons.addWidget(self.rescan_btn)

        # while scanning: progress, what it is reading, Cancel
        self.progress_row = QWidget(self)
        prow = QHBoxLayout(self.progress_row)
        prow.setContentsMargins(12, 6, 12, 6)
        self.bar = QProgressBar(self, minimum=0, maximum=0, textVisible=False)
        self.bar.setFixedWidth(160)
        self.progress_label = QLabel("", self, objectName="Dim")
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.cancel)
        prow.addWidget(self.bar)
        prow.addWidget(self.progress_label, 1)
        prow.addWidget(self.cancel_btn)
        self.progress_row.hide()
        body.addWidget(self.progress_row)

        # before the first scan (e.g. reopened with the session): what it will look at, and Scan
        self.idle = QWidget(self)
        irow = QVBoxLayout(self.idle)
        irow.addStretch(1)
        self.idle_label = QLabel("", self.idle, objectName="Dim")
        self.idle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scan_btn = QPushButton("Scan", self.idle)
        scan_btn.setDefault(True)
        scan_btn.clicked.connect(lambda: self.start(self.root_path))
        irow.addWidget(self.idle_label)
        irow.addWidget(scan_btn, 0, Qt.AlignmentFlag.AlignCenter)
        irow.addStretch(1)
        body.addWidget(self.idle, 1)

        self.main = QSplitter(Qt.Orientation.Vertical, self)
        self.main.setChildrenCollapsible(False)
        self.main.setHandleWidth(1)
        top = QSplitter(Qt.Orientation.Horizontal, self.main)
        top.setChildrenCollapsible(False)
        top.setHandleWidth(1)
        self.model = UsageModel(ctx, self)
        self.tree = QTreeView(top)
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setItemDelegateForColumn(1, _PercentDelegate(ctx, self.tree))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.selectionModel().currentChanged.connect(self._on_current)
        self.tree.doubleClicked.connect(self._on_double_click)
        self.tree.header().setMinimumSectionSize(48)
        # Columns: drag to move, right-click to choose, remembered (ui/columns.py); the bar
        # takes the room left.
        self.tree_columns = manage_columns(self.tree, ctx, "usage.folders",
                                           widths={0: 240, 2: 84, 3: 84, 4: 64, 5: 64}, stretch=1)
        side = QTabWidget(top)
        self.types = QTreeWidget(side)
        self.types.setRootIsDecorated(False)
        self.types.setHeaderLabels(["Type", "Size", "%", "Files"])
        manage_columns(self.types, ctx, "usage.types", widths={0: 150, 1: 80, 2: 52})
        self.types.currentItemChanged.connect(self._on_type)
        side.addTab(self.types, "Types")
        self.largest = QTreeWidget(side)
        self.largest.setRootIsDecorated(False)
        self.largest.setHeaderLabels(["File", "Size", "Folder"])
        manage_columns(self.largest, ctx, "usage.largest", widths={0: 200})
        self.largest.itemClicked.connect(self._on_largest)
        self.largest.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.largest.customContextMenuRequested.connect(self._largest_menu)
        side.addTab(self.largest, "Largest files")
        top.addWidget(self.tree)
        top.addWidget(side)
        top.setSizes([700, 360])
        mapbox = QWidget(self.main)
        mrow = QVBoxLayout(mapbox)
        mrow.setContentsMargins(0, 0, 0, 0)
        mrow.setSpacing(0)
        crumbs = QHBoxLayout()
        crumbs.setContentsMargins(6, 2, 6, 2)
        self.up_btn = QToolButton(mapbox, autoRaise=True, toolTip="The folder above")
        self.up_btn.setIcon(ctx.icons.symbol("up", "go-up"))
        self.up_btn.clicked.connect(self._map_up)
        self.map_label = QLabel("", mapbox, objectName="Dim")
        crumbs.addWidget(self.up_btn)
        crumbs.addWidget(self.map_label, 1)
        mrow.addLayout(crumbs)
        self.treemap = Treemap(ctx, mapbox)
        self.treemap.picked.connect(self._on_block)
        self.treemap.opened.connect(lambda node: self._select(node, None))
        self.treemap.menu_requested.connect(self._block_menu)
        mrow.addWidget(self.treemap, 1)
        self.main.addWidget(top)
        self.main.addWidget(mapbox)
        self.main.setSizes([380, 300])
        self.main.hide()
        body.addWidget(self.main, 1)
        self._unsubs.append(ctx.bus.subscribe(Topics.FS_CHANGED, self._on_fs_changed))
        self._unsubs.append(ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: self.treemap.refresh()))

    # -- session ---------------------------------------------------------------------------
    def get_state(self) -> dict:
        return {"utility": self.KIND, "path": self.root_path}

    def restore(self, state: dict) -> None:
        self.root_path = state.get("path") or self._default_path()
        self._show_idle()
        if state.get("scan"):
            QTimer.singleShot(0, lambda: self.start(self.root_path))

    def _default_path(self) -> str:
        tab = self.ctx.commands.active_tab() if self.ctx.commands else None
        folder = getattr(tab, "current_folder", None) if tab is not None and tab is not self else None
        return folder or os.path.expanduser("~")

    @property
    def path(self) -> str:
        return self.root_path or os.path.expanduser("~")

    @property
    def title(self) -> str:
        name = os.path.basename(self.root_path.rstrip("/\\")) or self.root_path
        return f"{self.TITLE} – {name}" if name else self.TITLE

    def summary(self) -> str:
        return self.status_note

    def focus_view(self) -> None:
        self.tree.setFocus()

    # -- scanning ------------------------------------------------------------------------
    def _show_idle(self) -> None:
        self.idle_label.setText(f"See what takes up the space in\n{self.root_path}")
        self.header.set_subtitle(self.root_path)
        self.idle.setVisible(self.scan is None)
        self.main.setVisible(self.scan is not None)
        self.updated()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Analyse disk usage of", self.root_path)
        if folder:
            self.start(folder)

    def start(self, path: str, fresh: bool = False) -> None:
        """Show what takes the space in ``path``. Shared with Search (the default), an
        index that holds the folder is used at once - one older than "Re-read the disk
        after" is shown and then read again behind it. ``fresh``: read the disk now."""
        if self._scanning:
            self.cancel()
        self.root_path = path or self.root_path
        root = self.root_path
        fs = self.ctx.vfs.resolve(root)
        remote = None if fs.is_local else fs
        search = getattr(self.ctx, "search", None)
        manager = search.indexes if search is not None and self.ctx.settings.get("usage.share_index", True) \
            else None
        token = self._token = CancelToken()
        self._scanning = True
        updating = self.scan is not None and self.scan.root_path == root     # it stays on show meanwhile
        self.progress_row.show()
        self.idle.hide()
        self.rescan_btn.setEnabled(False)
        self.progress_label.setText("Reading the disk again…" if updating else "Starting…")
        if not updating:
            self.header.set_subtitle(root)
        self.updated()
        post = self.ctx.dispatcher.post
        lead = ["Reading the disk again · " if updating else "Read "]

        def scan_progress(s: Scan) -> None:
            text = f"{lead[0]}{s.files:,} files in {s.folders:,} folders ({human_size(s.bytes)}) · {s.current}"
            post(lambda: self._progress(token, text))

        def index_progress(st) -> None:
            files = max(0, st.entries - st.folders)
            text = f"{lead[0]}{files:,} files in {st.folders:,} folders ({human_size(st.bytes)}) · {st.current}"
            post(lambda: self._progress(token, text))

        def work():
            began = time.time()
            if manager is None:                            # sharing is off: a scan of its own
                return Scan(root, remote).run(token, scan_progress), False
            if not remote:
                try:
                    os.stat(root)
                except OSError as exc:
                    raise OSError(f"Can't read {root}: {exc.strerror or exc}") from exc
            if not manager.ensure_loaded(lambda: token.cancelled):
                raise Cancelled()
            if not fresh:
                idx = manager.index_for(root)
                if idx is not None:
                    scan = from_index(idx, root, token, fs=remote, progress=scan_progress)
                    if scan is not None:
                        return scan, manager.is_stale(idx)
            if manager.building(root):
                lead[0] = "Search is reading this folder - sharing it · "
            try:
                idx = manager.build(root, token, index_progress)
            except IndexCancelled:
                raise Cancelled() from None
            manager.announce(root)                          # open Search tabs: a new index is there
            scan = from_index(idx, root, token, fs=remote, progress=scan_progress)
            if scan is None:                                # (not something an index can hold)
                return Scan(root, remote).run(token, scan_progress), False
            scan.source, scan.started = "disk", began
            return scan, False

        self.ctx.runner.submit(work, pool="misc",
                               on_done=lambda result: self._done(token, result),
                               on_error=lambda exc: self._failed(token, exc))

    def _progress(self, token, text: str) -> None:
        if token is self._token and self._scanning:
            self.progress_label.setText(text)

    def cancel(self) -> None:
        """Stop reading. What was on show stays; with nothing on show, back to the Scan button."""
        if self._token is not None:
            self._token.cancel()
        if not self._scanning:
            return
        self._scanning = False
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)
        if self.scan is None:
            self._show_idle()
            self.header.set_subtitle(f"{self.root_path} · scan cancelled")
        else:
            self.root_path = self.scan.root_path
            self.header.set_subtitle(f"{self.root_path} · {self.status_note} · not read again (cancelled)")
        self.updated()

    def _done(self, token, result) -> None:
        if token is not self._token or token.cancelled:
            return
        scan, stale = result
        self._scanning = False
        keep = self._current_path() if self.scan is not None and self.scan.root_path == scan.root_path else None
        self.scan = scan
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)
        self._fill()
        root_index = self.model.index(0, 0)
        self.tree.expand(root_index)
        self.tree.setCurrentIndex(root_index)
        self._restore_current(keep)
        self.status_note = self._totals()
        self.header.set_subtitle(f"{self.root_path} · {self.status_note}")
        self.updated()
        if stale:                                          # shown at once; now read the disk behind it
            self.start(self.root_path, fresh=True)

    def _failed(self, token, exc) -> None:
        if token is not self._token or token.cancelled:
            return
        self._scanning = False
        self.progress_row.hide()
        self.rescan_btn.setEnabled(True)
        if isinstance(exc, (Cancelled, IndexCancelled)):
            self.header.set_subtitle(f"{self.root_path} · scan cancelled")
        else:
            self.header.set_subtitle(f"{self.root_path} · couldn't be read: {exc}")
        self._show_idle() if self.scan is None else None

    def _totals(self) -> str:
        s = self.scan
        files, folders = s.root.files, s.root.folders
        text = (f"{human_size(s.root.size)} in {files:,} file{'' if files == 1 else 's'} "
                f"and {folders:,} folder{'' if folders == 1 else 's'}")
        if s.root.alloc and abs(s.root.alloc - s.root.size) > s.root.size * 0.02:
            text += f" ({human_size(s.root.alloc)} on disk)"
        if s.source == "index":
            text += f" · read {ago(s.as_of)}, shared with Search"
        else:
            text += f" · read in {s.seconds:.1f} s"
        if s.errors:
            text += f" · {s.errors:,} folder{'s' if s.errors != 1 else ''} couldn't be read"
        return text

    def _fill(self) -> None:
        """Put the scan into the tree, the Types and Largest lists, and the treemap."""
        s = self.scan
        self.idle.hide()
        self.main.show()
        self.model.set_scan(s)
        self.tree_columns.set_available(3, s.has_alloc)          # (On disk: only where it is known)
        self.types.clear()
        total = s.root.size or 1
        from ..icons import CATEGORY_COLORS
        for ext, size, count in s.types()[:500]:
            label = f".{ext}" if ext else "(no extension)"
            item = QTreeWidgetItem(self.types, [label, human_size(size), f"{size / total * 100:.1f}", f"{count:,}"])
            item.setData(0, Qt.ItemDataRole.UserRole, ext)
            colour = QColor(CATEGORY_COLORS.get(EXT_CATEGORY.get(ext, "other"), CATEGORY_COLORS["other"]))
            swatch = QPixmap(12, 12)
            swatch.fill(colour)
            item.setIcon(0, swatch)
            for col in (1, 2, 3):
                item.setTextAlignment(col, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        self.largest.clear()
        for size, _id, index, node in s.largest[:500]:
            if index >= len(node.fnames):
                continue
            item = QTreeWidgetItem(self.largest, [node.fnames[index], human_size(size), node.path])
            item.setData(0, Qt.ItemDataRole.UserRole, (node, index))
            item.setTextAlignment(1, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            item.setIcon(0, self.ctx.icons.file(FileEntry(node.fnames[index], node.file_path(index), "", False)))
        self.treemap.set_root(s.root)
        self.treemap.refresh()
        self._label_map(s.root)

    # -- following the selection -----------------------------------------------------------
    def _label_map(self, node: Node) -> None:
        self.map_label.setText(f"{node.path} · {human_size(node.size)}")
        self.up_btn.setEnabled(node.parent is not None)

    def _on_current(self, current: QModelIndex, _previous=None) -> None:
        row = self.model.row_of(current)
        if row is None:
            return
        if row.is_dir:
            self.treemap.set_root(row.node)
            self.treemap.set_selected(row.node, None)
            self._label_map(row.node)
        else:
            self.treemap.set_root(row.owner)
            self.treemap.set_selected(row.owner, row.index)
            self._label_map(row.owner)

    def _select(self, node: Node, index: Optional[int]) -> None:
        target = self.model.index_for(node, index)
        if target.isValid():
            parent = target.parent()
            while parent.isValid():
                self.tree.expand(parent)
                parent = parent.parent()
            self.tree.setCurrentIndex(target)
            self.tree.scrollTo(target)

    def _on_block(self, node: Node, index: Optional[int]) -> None:
        if index is None:                                  # a click on a folder's frame: select it
            self._select(node, None)
        else:
            target = self.model.index_for(node, index)
            if target.isValid():
                parent = target.parent()
                while parent.isValid():
                    self.tree.expand(parent)
                    parent = parent.parent()
                self.tree.selectionModel().blockSignals(True)
                self.tree.setCurrentIndex(target)           # (the treemap stays where it is)
                self.tree.selectionModel().blockSignals(False)
                self.tree.scrollTo(target)
            self.treemap.set_selected(node, index)

    def _on_double_click(self, index: QModelIndex) -> None:
        row = self.model.row_of(index)
        if row is not None and not row.is_dir:
            self.ctx.commands.open_file(row.path)

    def _map_up(self) -> None:
        root = self.treemap.root
        if root is not None and root.parent is not None:
            self._select(root.parent, None)

    def _on_type(self, item: Optional[QTreeWidgetItem], _previous=None) -> None:
        self.treemap.set_highlight(item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None)

    def _on_largest(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        node, index = item.data(0, Qt.ItemDataRole.UserRole)
        self._select(node, index)

    # -- right-click: open, show, rescan, delete -------------------------------------------
    def _tree_menu(self, pos) -> None:
        row = self.model.row_of(self.tree.indexAt(pos))
        if row is not None:
            self._menu(row.node if row.is_dir else row.owner, None if row.is_dir else row.index,
                       self.tree.viewport().mapToGlobal(pos))

    def _largest_menu(self, pos) -> None:
        item = self.largest.itemAt(pos)
        if item is not None:
            node, index = item.data(0, Qt.ItemDataRole.UserRole)
            self._menu(node, index, self.largest.viewport().mapToGlobal(pos))

    def _block_menu(self, node: Node, index: Optional[int], global_pos) -> None:
        self._menu(node, index, global_pos)

    def _menu(self, node: Node, index: Optional[int], global_pos) -> None:
        cmds = self.ctx.commands
        path = node.path if index is None else node.file_path(index)
        folder = node.path if index is None else node.path
        menu = QMenu(self)
        if index is None:
            menu.addAction("Open the folder").triggered.connect(lambda: self.navigate(path))
            menu.addAction("Show it in its folder").triggered.connect(
                lambda: self.navigate(os.path.dirname(path.rstrip("/\\")), select=[path]))
            menu.addAction("Rescan this folder").triggered.connect(lambda: self._rescan_now(node))
        else:
            menu.addAction("Open").triggered.connect(lambda: cmds.open_file(path))
            menu.addAction("Show it in its folder").triggered.connect(lambda: self.navigate(folder, select=[path]))
        menu.addAction("Copy path").triggered.connect(lambda: cmds.copy_path([path]))
        menu.addSeparator()
        menu.addAction(self.ctx.icons.symbol("trash", "user-trash"), "Move to trash").triggered.connect(
            lambda: cmds.delete([path]))
        menu.addAction(self.ctx.icons.symbol("delete", "edit-delete"), "Delete permanently").triggered.connect(
            lambda: cmds.delete([path], permanent=True))
        menu.exec(global_pos)

    # -- keeping it right after changes ------------------------------------------------------
    def _on_fs_changed(self, paths=(), **_) -> None:
        """Files changed (a delete from here, a copy elsewhere...): read those folders again."""
        if self.scan is None or self._scanning:
            return
        for path in paths:
            node = self.scan.root.find(path)
            if node is not None:
                self._pending_rescans.add(node)
        if self._pending_rescans:
            self._rescan_timer.start()

    def _rescan_changed(self) -> None:
        nodes, self._pending_rescans = list(self._pending_rescans), set()
        for node in nodes:
            self._rescan_now(node)

    def _rescan_now(self, node: Node) -> None:
        scan = self.scan
        if scan is None:
            return
        keep = self._current_path()

        def done(_result) -> None:
            if scan is not self.scan:
                return
            self._fill()
            self.status_note = self._totals()
            self.header.set_subtitle(f"{self.root_path} · {self.status_note}")
            self._restore_current(keep)
            self.updated()

        self.ctx.runner.submit(lambda: scan.rescan(node), pool="misc", on_done=done,
                               on_error=lambda exc: self.header.set_subtitle(f"{self.root_path} · {exc}"))

    def _current_path(self) -> Optional[str]:
        row = self.model.row_of(self.tree.currentIndex())
        return row.path if row is not None else None

    def _restore_current(self, path: Optional[str]) -> None:
        if not path or self.scan is None:
            return
        node = self.scan.root.find(path)
        if node is not None:
            self._select(node, None)
            return
        folder = self.scan.root.find(os.path.dirname(path))
        if folder is not None:
            name = os.path.basename(path)
            index = folder.fnames.index(name) if name in folder.fnames else None
            self._select(folder, index)

    def shutdown(self) -> None:
        self.cancel()
        super().shutdown()
