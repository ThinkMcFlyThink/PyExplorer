"""
The Merge page: copies of one folder side by side, and what merging them into one would do.

    ‹ Matching folders  Website ×3        All 3 copies together: … files, of which … are identical in all 3
    Choose the copy to merge into. The other copies are merged into it, then moved to the trash.
    [A  D:\\Projects\\Website  (Merging into this copy)] [B …] [C …]      a card per copy
    If a file is different in the copies, keep [the newest version ▾]  When more than one version is kept, […]
    Quick comparison: … assumed identical. Verify to be sure…                  [Verify with checksums]
    Show: All · Changes · Copied in · Differ · Already there · Ignored
    ┌ Name ─────────────┬── A ──┬── B ──┬── C ──┬ Result ─────────────────┐   the merged folder as
    │ ▾ pages\\          │       │       │       │ 1 differ · 1 copied in  │   a tree: the version
    │     index.html    │[20 Nov]│ 2 Jun │14 Sep │ Keep A's, the newest    │   kept is outlined;
    └───────────────────┴───────┴───────┴───────┴─────────────────────────┘   click to choose
    ▾ Treemap  Website after merging into A     ■ Already there ■ Copied in ■ Differs ■ Ignored
    …                                                         Cancel   [Merge B and C into A]

    …                                    Cancel  [Merge into a new folder…]  [Merge B and C into A]

A click on a name (in the table or the treemap) opens a small panel for that file: a tick box per
copy (keep its version; more than one are kept side by side, renamed), Open, Show in folder,
and Use the rule again. It opens in the middle of the page; drag its title to move it.

The plan is services/duplicates.MergePlan. Merging itself is switched off in this test build:
the button says what it would do.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractItemModel, QEvent, QModelIndex, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QScrollArea, QStackedWidget, QStyle, QStyledItemDelegate, QTabBar,
                               QToolButton, QTreeView, QVBoxLayout, QWidget)

from ...core.events import Topics
from ...core.fileinfo import FileEntry
from ...core.formatting import human_size
from ...core.tasks import Cancelled, CancelToken
from ...services import duplicates as dup
from ..columns import manage_columns, sort_spec, sorted_by
from ..elided_label import ElidedLabel
from ..treemap_layout import pixel_box, squarify
from .common import Bar, Segments, Swatch, colours, guarded, long_date, short_date

FILTERS = (("all", "All"), ("changes", "Changes"), ("copy", "Copied in"), ("diff", "Different"),
           ("moved", "Renamed or moved"), ("same", "Already there"), ("ign", "Ignored"))
CELL_ROLE = Qt.ItemDataRole.UserRole + 1          # (text, kept, waiting, missing) of a copy's cell


def _in(show: str, kind: str) -> bool:
    if show == "all":
        return True
    if show == "changes":
        return kind in ("copy", "diff", "out")
    if show == "diff":
        return kind in ("diff",) or kind == "out"
    return kind == show


# ======================================================================
# The table
# ======================================================================
class MergeModel(QAbstractItemModel):
    def __init__(self, page: "MergePage") -> None:
        super().__init__(page)
        self.page = page
        self._kids: Dict[int, List[dup.Entry]] = {}
        self._row: Dict[int, int] = {}

    @property
    def plan(self) -> Optional[dup.MergePlan]:
        return self.page.plan

    def reset(self) -> None:
        self.beginResetModel()
        self._kids, self._row = {}, {}
        self.endResetModel()

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        """A click on a header (ui/columns.py): each folder's rows in that column's order."""
        self._sort = sort_spec(column, order)
        self.reset()

    def _cell_key(self, e: dup.Entry, column: int):
        n = self.plan.count
        if column == 0:
            return e.name
        if 1 <= column <= n:
            v = e.versions[column - 1]
            return None if v is None else (self.page.result_size(e) if e.is_dir else v.size)
        if column == n + 1:
            return self.page.compared_text(e)
        return self.page.result_text(e)

    def children(self, e: dup.Entry) -> List[dup.Entry]:
        kids = self._kids.get(id(e))
        if kids is None:
            kids = [c for c in e.children if self.page.visible(c)]
            if getattr(self, "_sort", None) is not None:
                kids = sorted_by(kids, self._cell_key, self._sort)
            self._kids[id(e)] = kids
            for n, c in enumerate(kids):
                self._row[id(c)] = n
        return kids

    def entry(self, index: QModelIndex) -> Optional[dup.Entry]:
        return index.internalPointer() if index.isValid() else None

    def index_of(self, e: dup.Entry) -> QModelIndex:
        if self.plan is None or e is self.plan.top or e.parent is None:
            return QModelIndex()
        parent = self.index_of(e.parent)
        kids = self.children(e.parent)
        if e not in kids:
            return QModelIndex()
        return self.index(kids.index(e), 0, parent)

    def columnCount(self, parent=QModelIndex()) -> int:
        return (self.plan.count + 3) if self.plan is not None else 2

    def rowCount(self, parent=QModelIndex()) -> int:
        if self.plan is None:
            return 0
        if parent.isValid():
            if parent.column() > 0:
                return 0
            e = parent.internalPointer()
            return len(self.children(e)) if e.is_dir else 0
        return len(self.children(self.plan.top))

    def index(self, row: int, column: int, parent=QModelIndex()) -> QModelIndex:
        if self.plan is None:
            return QModelIndex()
        up = parent.internalPointer() if parent.isValid() else self.plan.top
        kids = self.children(up)
        if 0 <= row < len(kids) and 0 <= column < self.columnCount():
            return self.createIndex(row, column, kids[row])
        return QModelIndex()

    def parent(self, index=QModelIndex()) -> QModelIndex:  # noqa: A003
        if not index.isValid() or self.plan is None:
            return QModelIndex()
        up = index.internalPointer().parent
        if up is None or up is self.plan.top:
            return QModelIndex()
        if id(up) not in self._row:
            self.children(up.parent)
        return self.createIndex(self._row.get(id(up), 0), 0, up)

    def hasChildren(self, parent=QModelIndex()) -> bool:
        if not parent.isValid():
            return self.plan is not None
        e = parent.internalPointer()
        return e.is_dir and parent.column() == 0 and bool(self.children(e))

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if self.plan is None:
            return ("Name", "Result")[section] if role == Qt.ItemDataRole.DisplayRole and section < 2 else None
        n = self.plan.count
        if role == Qt.ItemDataRole.DisplayRole:
            if section == 0:
                return "Name"
            if section == n + 1:
                return "Compared"
            if section == n + 2:
                return "Result"
            return dup.LETTERS[section - 1]
        if role == Qt.ItemDataRole.ToolTipRole and section == n + 1:
            return ("How the copies of each file were compared.\nSure: identical (checksum); different (size, "
                    "start or end, or checksum).\nNot verified yet: probably identical (same size and date, or the "
                    "start and end match) - Verify with checksums to be sure.\n⚑ = the result changed when verified")
        if role == Qt.ItemDataRole.ToolTipRole and 1 <= section <= n:
            return self.plan.roots[section - 1]
        if role == Qt.ItemDataRole.TextAlignmentRole and 1 <= section <= n:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.plan is None:
            return None
        e: dup.Entry = index.internalPointer()
        col, n, page = index.column(), self.plan.count, self.page
        pal = page.colours
        if role == Qt.ItemDataRole.BackgroundRole and e.is_dir:
            return QColor(pal["folder_row"])
        if col == 0:
            if role == Qt.ItemDataRole.DisplayRole:
                return e.name + (os.sep if e.is_dir else "")
            if role == Qt.ItemDataRole.DecorationRole:
                return page.icon_for(e)
            if role == Qt.ItemDataRole.FontRole and e.is_dir:
                f = QFont(page.table.font())
                f.setBold(True)
                return f
            if role == Qt.ItemDataRole.ForegroundRole and (e.ignored or page.decision(e).kind == "ign"):
                return QColor(pal["fg_dim"])
            if role == Qt.ItemDataRole.ToolTipRole:
                return e.rel or e.name
            return None
        if col == n + 1:
            if role == Qt.ItemDataRole.DisplayRole:
                return page.compared_text(e)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor(page.compared_colour(e))
            return None
        if col == n + 2:
            if role == Qt.ItemDataRole.DisplayRole:
                return page.result_text(e)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor(page.result_colour(e))
            return None
        i = col - 1
        if role == CELL_ROLE:
            return page.cell(e, i)
        if role == Qt.ItemDataRole.ToolTipRole:
            v = e.versions[i]
            return f"{dup.LETTERS[i]}: {v.path}\n{v.size:,} bytes ({human_size(v.size)}) · {long_date(v.mtime)}" \
                if v else f"{dup.LETTERS[i]} doesn't have it"
        return None


class _CellDelegate(QStyledItemDelegate):
    """A copy's cell: its version (date and size, or ● and size), outlined when the merged folder keeps it,
    dashed while it waits for a pick, a dash when the copy doesn't have it."""

    def __init__(self, page: "MergePage") -> None:
        super().__init__(page.table)
        self.page = page

    def paint(self, painter: QPainter, option, index) -> None:
        cell = index.data(CELL_ROLE)
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not cell:
            return
        text, kept, waiting, missing = cell
        pal = self.page.colours
        r = option.rect.adjusted(2, 2, -2, -2)
        painter.save()
        if kept:
            painter.fillRect(r, QColor(pal["keep_fill"]))
            painter.setPen(QPen(QColor(pal["keep_line"]), 2))
            painter.drawRect(QRectF(r).adjusted(1, 1, -1, -1))
        elif waiting:
            pen = QPen(QColor(pal["warn"]), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(r.adjusted(0, 0, -1, -1))
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        colour = pal["missing"] if missing else (pal["fg"] if not selected else self.page.ctx.theme.palette.get(
            "select_fg", pal["fg"]))
        font = QFont(painter.font())
        font.setBold(bool(kept))
        painter.setFont(font)
        painter.setPen(QColor(colour))
        painter.drawText(r, int(Qt.AlignmentFlag.AlignCenter),
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, r.width() - 4))
        painter.restore()


# ======================================================================
# The treemap
# ======================================================================
class _Block:
    __slots__ = ("rect", "entry", "folder")

    def __init__(self, rect: QRectF, entry: Optional[dup.Entry], folder: bool) -> None:
        self.rect, self.entry, self.folder = rect, entry, folder


class MergeTreemap(QWidget):
    """The merged folder: every file a block as big as it is, in the colour of what happens to it."""
    picked = Signal(object)                      # an Entry
    MIN_SIDE = 3.0
    MAX_BLOCKS = 30000

    def __init__(self, page: "MergePage") -> None:
        super().__init__(page)
        self.page = page
        self._blocks: List[_Block] = []
        self._pixmap: Optional[QPixmap] = None
        self._pixmap_for = None
        self._hover: Optional[_Block] = None
        self.selected: Optional[dup.Entry] = None
        self.setMouseTracking(True)
        self.setMinimumHeight(220)

    def refresh(self) -> None:
        self._pixmap = None
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._pixmap = None

    def _layout(self) -> None:
        """The merged folder - what the copy merged into will hold after merging, not everything in
        every copy: files left out, renamed or moved files not copied again and ignored files it
        doesn't have aren't in it, and each file is as big as the version(s) kept."""
        self._blocks = []
        plan = self.page.plan
        if plan is None or self.page.result_size(plan.top) <= 0:
            return
        self._lay(plan.top, QRectF(self.rect()).adjusted(1, 1, -1, -1), 0)

    def _lay(self, e: dup.Entry, rect: QRectF, depth: int) -> None:
        if rect.width() < self.MIN_SIDE or rect.height() < self.MIN_SIDE or len(self._blocks) > self.MAX_BLOCKS:
            return
        size_of = self.page.result_size
        items = [(size_of(c), c) for c in e.children if size_of(c) > 0]
        items.sort(key=lambda t: t[0], reverse=True)
        total = sum(t[0] for t in items)
        if total <= 0:
            return
        scale = rect.width() * rect.height() / total
        areas, kept, rest = [], [], 0.0
        for size, c in items:
            area = size * scale
            if area < self.MIN_SIDE * self.MIN_SIDE and kept:
                rest += area
                continue
            areas.append(area)
            kept.append(c)
        if rest:
            areas.append(rest)
            kept.append(None)
        for r, c in zip(squarify(areas, rect), kept):
            if c is None:
                self._blocks.append(_Block(r, None, False))
            elif c.is_dir:
                self._blocks.append(_Block(r, c, True))
                inner = r.adjusted(2, 2 + (12 if r.height() > 40 and r.width() > 50 else 0), -2, -2)
                if depth < 12:
                    self._lay(c, inner, depth + 1)
            else:
                self._blocks.append(_Block(r, c, False))

    def _render(self) -> QPixmap:
        from ..themes import best_text_on
        self._layout()
        ratio = self.devicePixelRatioF()
        pm = QPixmap(self.size() * ratio)
        pm.setDevicePixelRatio(ratio)
        pal = self.page.colours
        pm.fill(QColor(pal["bg"]))
        p = QPainter(pm)
        p.setPen(Qt.PenStyle.NoPen)
        small = QFont(p.font())
        small.setPointSizeF(max(6.0, small.pointSizeF() * 0.85))
        p.setFont(small)
        metrics = p.fontMetrics()
        left_top = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        inks: Dict[str, QColor] = {}
        for b in self._blocks:
            r = b.rect
            box = pixel_box(r)
            if b.folder:
                p.fillRect(box, QColor(pal["frame_fill"]))
                p.setPen(QPen(QColor(pal["frame"]), 1))
                p.drawRect(box.adjusted(0, 0, -1, -1))
                p.setPen(Qt.PenStyle.NoPen)
                if r.height() > 40 and r.width() > 50:
                    p.setPen(QColor(pal["fg_dim"]))
                    p.drawText(r.adjusted(5, 1, -5, 0).toRect(), left_top,
                               metrics.elidedText(self.page.folder_title(b.entry), Qt.TextElideMode.ElideRight,
                                                  int(r.width() - 10)))
                    p.setPen(Qt.PenStyle.NoPen)
                continue
            if b.entry is None:
                colour = pal["dim"]
            else:
                kind = self.page.decision(b.entry).kind
                kind = "same" if kind == "out" else kind
                colour = pal.get(kind, pal["same"]) if self.page.visible(b.entry) else pal["dim"]
            p.fillRect(box, QColor(colour))
            if b.entry is not None and r.width() > 60 and r.height() > 16 and self.page.visible(b.entry):
                ink = inks.get(colour)
                if ink is None:
                    ink = inks[colour] = QColor(best_text_on(colour))
                p.setPen(ink)
                p.drawText(r.adjusted(4, 2, -4, -1).toRect(), left_top,
                           metrics.elidedText(b.entry.name, Qt.TextElideMode.ElideRight, int(r.width() - 8)))
                p.setPen(Qt.PenStyle.NoPen)
        p.end()
        return pm

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        pal = self.page.colours
        if self.page.plan is None:
            p.fillRect(self.rect(), QColor(pal["bg"]))
            return
        drawn_for = (self.size(), self.devicePixelRatioF())
        if self._pixmap is None or self._pixmap_for != drawn_for:
            self._pixmap, self._pixmap_for = self._render(), drawn_for
        p.drawPixmap(0, 0, self._pixmap)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for b in self._blocks:
            if b.entry is not None and b.entry is self.selected:
                p.setPen(QPen(QColor(pal["accent"]), 2))
                p.drawRect(QRectF(pixel_box(b.rect)).adjusted(1, 1, -1, -1))
                break
        if self._hover is not None:
            p.setPen(QPen(QColor(pal["fg"]), 1))
            p.drawRect(pixel_box(self._hover.rect).adjusted(0, 0, -1, -1))

    def block_at(self, pos) -> Optional[_Block]:
        point = QPointF(pos)
        for b in reversed(self._blocks):
            if b.rect.contains(point):
                return b
        return None

    def mouseMoveEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not self._hover:
            self._hover = block
            if block is None or block.entry is None:
                self.setToolTip("" if block is None else "Many small items")
                self.page.set_info("")
            else:
                e = block.entry
                text = f"{e.rel or e.name} · {self.page.where_from(e)} · click for details"
                self.setToolTip(text)
                self.page.set_info(text)
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def mousePressEvent(self, event) -> None:
        block = self.block_at(event.position())
        if block is not None and block.entry is not None and event.button() == Qt.MouseButton.LeftButton:
            self.selected = block.entry
            self.update()
            self.picked.emit(block.entry)


# ======================================================================
# The panel for one file
# ======================================================================
class EntryPanel(QFrame):
    """A tick box per copy (keep its version), Open, Show in folder, Use the rule again. Drag its title to move it.
    The same layout for every file; only what can be ticked changes."""

    def __init__(self, page: "MergePage") -> None:
        super().__init__(page, objectName="MergePanel")
        self.page = page
        self.entry: Optional[dup.Entry] = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(560)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QFrame(self, objectName="MergePanelTitle")
        top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        top.setCursor(Qt.CursorShape.SizeAllCursor)
        top.setToolTip("Drag to move this panel")
        top.installEventFilter(self)
        self._grab = None                                  # where the title was pressed (dragging)
        self.moved = False                                 # dragged by hand: it stays where it was put
        trow = QHBoxLayout(top)
        trow.setContentsMargins(12, 8, 8, 8)
        self.title = ElidedLabel("", top)
        bold = QFont(self.title.font())
        bold.setBold(True)
        self.title.setFont(bold)
        close = QToolButton(top, autoRaise=True, toolTip="Close")
        close.setIcon(page.ctx.icons.symbol("close", "window-close"))
        close.clicked.connect(self.hide)
        trow.addWidget(self.title, 1)
        trow.addWidget(close)
        v.addWidget(top)
        inner = QWidget(self)
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(12, 10, 12, 12)
        iv.setSpacing(8)
        self.about = QLabel("", inner, objectName="Dim")
        self.about.setWordWrap(True)
        iv.addWidget(self.about)
        self.how = QLabel("", inner)
        self.how.setWordWrap(True)
        iv.addWidget(self.how)
        self.include = QCheckBox("Keep this file in the merged folder", inner)
        self.include.clicked.connect(self._include)
        iv.addWidget(self.include)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        iv.addLayout(self.grid)
        self.rows: List[tuple] = []
        self.outcome = QLabel("", inner, objectName="MergeOutcome")
        self.outcome.setWordWrap(True)
        self.outcome.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        iv.addWidget(self.outcome)
        brow = QHBoxLayout()
        self.reset = QPushButton("Use the rule again", inner)
        self.reset.setToolTip("Forget your choice for this file: the rule above the table decides again")
        self.reset.clicked.connect(self._reset)
        brow.addWidget(self.reset)
        brow.addStretch(1)
        iv.addLayout(brow)
        v.addWidget(inner)
        self.hide()

    def eventFilter(self, obj, event) -> bool:
        """Drag the panel by its title."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._grab = event.globalPosition().toPoint() - self.pos()
            return True
        if kind == QEvent.Type.MouseMove and self._grab is not None:
            self.moved = True
            self.move(self.page.clamp_panel(event.globalPosition().toPoint() - self._grab))
            return True
        if kind == QEvent.Type.MouseButtonRelease and self._grab is not None:
            self._grab = None
            return True
        return super().eventFilter(obj, event)

    def build(self, count: int) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.rows = []
        self.heads = []
        for col, text in enumerate(("Keep", "Version", "Modified · size", "")):
            head = QLabel(text, self, objectName="Dim")
            self.grid.addWidget(head, 0, col)
            self.heads.append(head)
        for i in range(count):
            box = QCheckBox(self)
            box.setToolTip(f"Keep {dup.LETTERS[i]}'s version")
            box.clicked.connect(lambda _c=False, n=i: self._toggle(n))
            letter = QLabel(dup.LETTERS[i], self, objectName="MergeLetter")
            letter.setAlignment(Qt.AlignmentFlag.AlignCenter)
            text = QLabel("", self)
            text.setWordWrap(True)
            opener = QPushButton("Open", self)
            opener.clicked.connect(lambda _c=False, n=i: self._open(n))
            shower = QPushButton("Show in folder", self)
            shower.clicked.connect(lambda _c=False, n=i: self._show(n))
            buttons = QHBoxLayout()
            buttons.addWidget(opener)
            buttons.addWidget(shower)
            holder = QWidget(self)
            holder.setLayout(buttons)
            buttons.setContentsMargins(0, 0, 0, 0)
            self.grid.addWidget(box, i + 1, 0)
            self.grid.addWidget(letter, i + 1, 1)
            self.grid.addWidget(text, i + 1, 2)
            self.grid.addWidget(holder, i + 1, 3)
            self.rows.append((box, letter, text, opener, shower))

    def show_entry(self, e: dup.Entry) -> None:
        self.entry = e
        page = self.page
        plan = page.plan
        d = page.decision(e)
        if len(self.rows) != plan.count:
            self.build(plan.count)
        files = sum(1 for f in e.walk() if not f.is_dir) if e.is_dir else 0
        self.title.setText((e.rel or e.name) + (f"{os.sep}  ({files:,} files)" if e.is_dir else ""))
        if e.is_dir:
            about = ("Untick to leave this folder, and everything in it, out of the merged folder (it then goes to "
                     "the trash with the copies).")
        elif d.kind == "ign":
            about = "On the Ignore list (Thumbs.db and the like), so merging leaves it as it is."
        elif d.kind == "moved":
            about = d.result + ". Tick the box to copy it in anyway (the merged folder then holds it twice)."
        elif d.differ:
            about = ("The copies have different versions of this file. Tick the version the merged folder should "
                     "hold. Tick more than one to keep them side by side (the extra ones are renamed).")
        else:
            about = "Identical in every copy that has it. Untick to leave it out of the merged folder."
        self.about.setText(about)
        differ = d.differ and not e.is_dir
        self.heads[0].setVisible(differ)                   # (the tick boxes are there only when versions differ)
        self.include.setVisible(not differ)
        self.include.setEnabled(d.kind != "ign")
        self.include.setChecked(d.kind not in ("out", "moved") and not (e.is_dir and page.picks.get(e.rel) == []))
        present = e.present
        newest = largest = None
        if present and not e.is_dir and len(present) > 1:        # only when one really is (not a tie)
            top = max(present, key=lambda i: e.versions[i].mtime)
            if all(e.versions[top].mtime - e.versions[i].mtime > dup.SAME_TIME for i in present if i != top):
                newest = top
            top = max(present, key=lambda i: e.versions[i].size)
            if all(e.versions[top].size > e.versions[i].size for i in present if i != top):
                largest = top
        ids = e.content_ids() if not e.is_dir else []
        how, sure = e.comparison() if not e.is_dir else ("", True)
        if e.is_dir or len(present) < 2:
            self.how.setText("")
        elif sure:
            self.how.setText(f"How it was compared: {how}.")
        else:
            self.how.setText(f"How it was compared: {how} - not verified yet. Verify with checksums to be sure.")
        for i, (box, letter, text, opener, shower) in enumerate(self.rows):
            v = e.versions[i]
            box.setVisible(differ)
            box.setEnabled(v is not None)
            box.setChecked(i in d.keep)
            if v is None:
                text.setText("doesn't have it")
                text.setObjectName("Dim")
            elif e.is_dir:
                n = sum(1 for f in e.walk() if not f.is_dir and f.has(i))
                text.setText(f"{n:,} files · {long_date(v.mtime)}")
            else:
                tags = []
                first = next(j for j in present if ids[j] == ids[i])
                if first != i:
                    tags.append(f"identical to {dup.LETTERS[first]}" + ("" if sure else "?"))
                if i == newest:
                    tags.append("newest")
                if i == largest:
                    tags.append("largest")
                text.setText(f"{long_date(v.mtime)} · {v.size:,} bytes" + (f"\n{', '.join(tags)}" if tags else ""))
                text.setToolTip(f"{v.path}\n{human_size(v.size)}")
            text.style().unpolish(text)
            text.style().polish(text)
            opener.setEnabled(v is not None)
            shower.setEnabled(v is not None)
        self.outcome.setText("Result: " + page.result_text(e))
        colour = page.colours["accent"] if d.keep or e.is_dir else page.colours["warn"]
        self.outcome.setStyleSheet(f"QLabel#MergeOutcome {{ border-left: 3px solid {colour}; padding: 6px 8px; }}")
        self.reset.setEnabled(e.rel in page.picks)
        self.adjustSize()
        page.place_panel()
        self.show()
        self.raise_()

    def _toggle(self, i: int) -> None:
        e = self.entry
        d = self.page.decision(e)
        keep = [n for n in d.keep if n != i] if i in d.keep else sorted(set(d.keep) | {i})
        self.page.pick(e, keep)

    def _include(self, on: bool) -> None:
        e = self.entry
        page = self.page
        if on and page.plan.decide(e, page.target, page.rule_key, {}, page.naming_key).kind == "moved":
            page.pick(e, [e.present[0]])               # renamed or moved: copy it in anyway
        elif on:
            page.unpick(e)
        else:
            page.pick(e, [])

    def _reset(self) -> None:
        self.page.unpick(self.entry)

    def _open(self, i: int) -> None:
        v = self.entry.versions[i] if self.entry is not None else None
        if v is not None:
            if self.entry.is_dir:
                self.page.tab.navigate(v.path)
            else:
                self.page.ctx.commands.open_file(v.path)

    def _show(self, i: int) -> None:
        v = self.entry.versions[i] if self.entry is not None else None
        if v is not None:
            self.page.tab.navigate(os.path.dirname(v.path), select=[v.path])



# ======================================================================
# The page
# ======================================================================
class _NoTabs:
    def indexOf(self, tab) -> int:                     # noqa: N802
        return -1

    def setTabIcon(self, *_a) -> None:                 # noqa: N802
        pass


class _PreviewHost:
    """What the preview's folder tab asks its panel: a folder of the result opens in the preview
    itself; anything else (a real folder) in the main window."""

    def __init__(self, page: "MergePage") -> None:
        self.page = page
        self.tab_widget = _NoTabs()

    @property
    def area(self):
        return self.page.ctx.main.panel_area

    def open_tab(self, path: Optional[str] = None, state: Optional[dict] = None, activate: bool = True,
                 index: Optional[int] = None):
        from ...vfs.merged import PREFIX
        if path and path.startswith(PREFIX) and self.page.preview_tab is not None:
            self.page.preview_tab.navigate(path)
            return self.page.preview_tab
        return self.page.ctx.main.panel_area.active_panel.open_tab(path, state=state, activate=activate)

    def tab_updated(self, tab) -> None:
        pass

    def refresh_tab_label(self, tab) -> None:
        pass

    def set_active_panel(self, force_event: bool = False) -> None:
        pass                                           # (the main window's active panel stays as it is)

    def is_active_panel(self) -> bool:
        return False


class MergePage(QWidget):
    back = Signal()

    def __init__(self, tab) -> None:
        super().__init__(tab)
        self.tab = tab
        self.ctx = ctx = tab.ctx
        s = ctx.settings
        self.plan: Optional[dup.MergePlan] = None
        self.match: Optional[dup.FolderMatch] = None
        self.target = 0
        self.picks: Dict[str, List[int]] = {}
        self.view_filter = "changes"
        self._decisions: Dict[int, dup.Decision] = {}
        self._folders: Dict[int, Dict[str, int]] = {}
        self._per_copy: Dict[int, List[int]] = {}
        self._result: Dict[int, int] = {}                 # bytes each file / folder takes in the merged folder
        self._changed: Dict[str, Tuple[str, str]] = {}     # rel -> (result before, after) of the last checksum
        self._before: Optional[Dict[str, Tuple[str, str]]] = None
        self._token: Optional[CancelToken] = None
        self._icons: Dict[str, object] = {}
        self.colours = colours(ctx.theme.palette)
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # -- where we are ---------------------------------------------------------------------------------
        crumb = QHBoxLayout()
        crumb.setContentsMargins(8, 6, 12, 6)
        back = QPushButton("‹ Matching folders", self)
        back.setToolTip("Back to the list of matching folders (nothing is changed)")
        back.clicked.connect(self.back.emit)
        self.where = QLabel("", self)
        bold = QFont(self.where.font())
        bold.setBold(True)
        self.where.setFont(bold)
        self.together = QLabel("", self, objectName="Dim")
        crumb.addWidget(back)
        crumb.addWidget(self.where)
        crumb.addStretch(1)
        crumb.addWidget(self.together)
        body.addLayout(crumb)

        # -- a card per copy ----------------------------------------------------------------------------------
        self.cards_title = QLabel("", self)
        self.cards_title.setContentsMargins(12, 2, 12, 0)
        self.cards_title.setWordWrap(True)
        body.addWidget(self.cards_title)
        self.cards_area = QScrollArea(self)
        self.cards_area.setWidgetResizable(True)
        self.cards_area.setFrameShape(QFrame.Shape.NoFrame)
        self.cards_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_host = QWidget(self.cards_area)
        self.cards_row = QHBoxLayout(self.cards_host)
        self.cards_row.setContentsMargins(12, 4, 12, 8)
        self.cards_row.setSpacing(10)
        self.cards_area.setWidget(self.cards_host)
        body.addWidget(self.cards_area)
        self.cards: List[dict] = []

        # -- the rules ----------------------------------------------------------------------------------------
        rules = QHBoxLayout()
        rules.setContentsMargins(12, 0, 12, 8)
        rules.setSpacing(8)
        rules.addWidget(QLabel("If a file is different in the copies, keep", self, objectName="Dim"))
        self.rule = QComboBox(self)
        for key, label in dup.RULES:
            self.rule.addItem(label, key)
        self.rule.setCurrentIndex(max(0, self.rule.findData(s.get("duplicates.rule", "newest"))))
        self.rule.setToolTip("Which version of a file the merged folder holds when the copies have different "
                             "versions of it.\nClick a version in the table to choose for one file.")
        self.rule.activated.connect(self._rule_changed)
        rules.addWidget(self.rule)
        rules.addSpacing(16)
        self.naming_label = QLabel("When more than one version is kept,", self, objectName="Dim")
        rules.addWidget(self.naming_label)
        self.naming = QComboBox(self)
        for key, label in dup.NAMINGS:
            self.naming.addItem(label, key)
        self.naming.setCurrentIndex(max(0, self.naming.findData(s.get("duplicates.naming", "letter"))))
        self.naming.setToolTip("How extra versions are named, so they sit beside the version kept. Used only when "
                               "more than one version of a file is kept: the rule 'every version', or Ctrl+click "
                               "in the table")
        self.naming.activated.connect(self._naming_changed)
        rules.addWidget(self.naming)
        rules.addStretch(1)
        body.addLayout(rules)

        # -- how the files were compared, and the Checksum button ----------------------------------------------
        crow = QHBoxLayout()
        crow.setContentsMargins(12, 0, 12, 6)
        self.compared = QLabel("", self, objectName="Dim")
        self.compared.setWordWrap(True)
        self.checksum_btn = QPushButton("Verify with checksums", self)
        self.checksum_btn.setToolTip(
            "Read the files to be sure they are identical: every file in more than one copy, and every file with a "
            "twin of the same size somewhere in the copies - so renamed and moved files are found too.\n"
            "A file whose size no other file has is never read; checksums already worked out this session aren't "
            f"read again. ({dup.HASH_NAME})")
        self.checksum_btn.clicked.connect(lambda: self._check_contents(full=True))
        crow.addWidget(self.compared, 1)
        crow.addWidget(self.checksum_btn)
        body.addLayout(crow)
        rrow = QHBoxLayout()
        rrow.setContentsMargins(12, 0, 12, 6)
        self.check_result = QLabel("", self, objectName="MergeCheckResult")
        self.check_result.setWordWrap(True)
        self.check_result.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.show_changed = QPushButton("Show them", self)
        self.show_changed.setToolTip("List only the files whose result the checksums changed (marked ⚑)")
        self.show_changed.clicked.connect(lambda: self._filter("changed"))
        rrow.addWidget(self.check_result, 1)
        rrow.addWidget(self.show_changed)
        body.addLayout(rrow)
        self.check_result.hide()
        self.show_changed.hide()

        # -- reading / checking ----------------------------------------------------------------------------------
        self.busy = QWidget(self)
        brow = QHBoxLayout(self.busy)
        brow.setContentsMargins(12, 2, 12, 6)
        self.busy_bar = QProgressBar(self.busy, textVisible=False, minimum=0, maximum=1000)
        self.busy_bar.setFixedWidth(160)
        self.busy_label = QLabel("", self.busy, objectName="Dim")
        self.busy_pause = QPushButton("Pause", self.busy)
        self.busy_pause.setCheckable(True)
        self.busy_pause.toggled.connect(self._pause_checking)
        self.busy_stop = QPushButton("Stop", self.busy)
        self.busy_stop.clicked.connect(self._stop_checking)
        brow.addWidget(self.busy_bar)
        brow.addWidget(self.busy_label, 1)
        brow.addWidget(self.busy_pause)
        brow.addWidget(self.busy_stop)
        self.busy.hide()
        body.addWidget(self.busy)
        self._check_token: Optional[CancelToken] = None
        self._pause: Optional[dup.Pause] = None
        self._after_check = None

        # -- two views of the merge: file by file, or the result itself -----------------------------------------------
        trow = QHBoxLayout()
        trow.setContentsMargins(8, 2, 8, 0)
        self.views = QTabBar(self)
        self.views.setDrawBase(True)
        self.views.addTab("Changes, file by file")
        self.views.addTab("Browse the result")
        self.views.setTabToolTip(0, "Every file of the copies: which version is kept, and what happens to it")
        self.views.setTabToolTip(1, "The merged folder as it will be, to browse like any folder - in any view - "
                                    "with what changes coloured. Nothing is changed by looking.")
        self.views.currentChanged.connect(self._view_changed)
        trow.addWidget(self.views)
        trow.addStretch(1)
        body.addLayout(trow)
        self.pages = QStackedWidget(self)
        plan_page = QWidget(self.pages)
        plan = QVBoxLayout(plan_page)
        plan.setContentsMargins(0, 0, 0, 0)
        plan.setSpacing(0)
        self.pages.addWidget(plan_page)
        self.preview_page = QWidget(self.pages)
        self._build_preview(self.preview_page)
        self.pages.addWidget(self.preview_page)
        body.addWidget(self.pages, 5)

        # -- Show ------------------------------------------------------------------------------------------------
        frow = QHBoxLayout()
        frow.setContentsMargins(12, 6, 12, 6)
        frow.addWidget(QLabel("Show", self, objectName="Dim"))
        self.filters = Segments(list(FILTERS), self)
        self.filters.set_current(self.view_filter)
        self.filters.chosen.connect(self._filter)
        frow.addWidget(self.filters)
        frow.addStretch(1)
        self.hint = QLabel("", self, objectName="Dim")
        frow.addWidget(self.hint)
        plan.addLayout(frow)

        # -- the table ----------------------------------------------------------------------------------------------
        self.table = QTreeView(self)
        self.table.setObjectName("MergeTable")
        self.table.setUniformRowHeights(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.model = MergeModel(self)
        self.table.setModel(self.model)
        self.table.clicked.connect(self._clicked)
        self.table.activated.connect(self._activated)
        self._columns = manage_columns(self.table, ctx, "duplicates.merge", fixed=1, widths={0: 300})
        self._closed: set = set()                  # folders you closed (they stay closed)
        self.table.collapsed.connect(lambda i: self._closed.add(self.model.entry(i).rel) if self.model.entry(i) else None)
        self.table.expanded.connect(lambda i: self._closed.discard(self.model.entry(i).rel) if self.model.entry(i) else None)
        plan.addWidget(self.table, 3)

        # -- the treemap ------------------------------------------------------------------------------------------------
        mbar = QHBoxLayout()
        mbar.setContentsMargins(12, 6, 12, 6)
        self.map_btn = QPushButton("", self)
        self.map_btn.clicked.connect(self._toggle_map)
        self.map_title = QLabel("", self)
        self.map_title.setFont(bold)
        mbar.addWidget(self.map_btn)
        mbar.addWidget(self.map_title)
        mbar.addStretch(1)
        self.swatches = {k: Swatch(t, self) for k, t in (("same", "Already there"), ("copy", "Copied in"),
                                                          ("diff", "Different"), ("moved", "Renamed or moved"),
                                                          ("ign", "Ignored"))}
        self.swatches["moved"].setToolTip("The same content is already in the merged folder under another name "
                                          "or in another folder, so it isn't copied again")
        for sw in self.swatches.values():
            mbar.addWidget(sw)
            mbar.addSpacing(6)
        plan.addLayout(mbar)
        self.treemap = MergeTreemap(self)
        self.treemap.picked.connect(self.open_panel)
        plan.addWidget(self.treemap, 2)
        self.map_info = QLabel("", self, objectName="Dim")
        self.map_info.setContentsMargins(12, 2, 12, 2)
        plan.addWidget(self.map_info)

        # -- what merging would do ------------------------------------------------------------------------------------------
        frame = QFrame(self, objectName="MergeSummary")
        srow = QHBoxLayout(frame)
        srow.setContentsMargins(12, 8, 12, 8)
        self.summary = QLabel("", frame)
        self.summary.setWordWrap(True)
        cancel = QPushButton("Cancel", frame)
        cancel.setToolTip("Back to the list of matching folders, without merging")
        cancel.clicked.connect(self.back.emit)
        self.into_btn = QPushButton("Merge into a new folder…", frame)
        self.into_btn.clicked.connect(self._into_new)
        self.merge_btn = QPushButton("Merge", frame)
        self.merge_btn.setDefault(True)
        self.merge_btn.clicked.connect(self._merge)
        srow.addWidget(self.summary, 1)
        srow.addWidget(cancel)
        srow.addWidget(self.into_btn)
        srow.addWidget(self.merge_btn)
        body.addWidget(frame)

        self.panel = EntryPanel(self)
        self._show_map(bool(s.get("duplicates.treemap", True)))
        self.restyle()

    # -- browsing the result --------------------------------------------------------------------------------
    def _build_preview(self, page: QWidget) -> None:
        """"Browse the result": a normal folder tab on merged://<key>/ (vfs/merged.py), made when first shown."""
        from ...vfs.merged import uri
        self._preview_key = f"m{id(self):x}"
        self._preview_uri = uri(self._preview_key)
        self._result_tree: dict = {}
        self.preview_tab = None
        self._preview_of = None                            # the plan the preview shows
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 12, 6)
        self.preview_title = QLabel("", page)
        bold = QFont(self.preview_title.font())
        bold.setBold(True)
        self.preview_title.setFont(bold)
        bar.addWidget(self.preview_title)
        bar.addSpacing(12)
        modes = QHBoxLayout()
        modes.setSpacing(2)
        self.mode_buttons = {}
        for mode, label in (("icons", "Icons"), ("list", "List"), ("details", "Details"), ("tree", "Tree"),
                            ("columns", "Columns")):
            b = QToolButton(page, text=label, checkable=True, autoRaise=True)
            b.setToolTip(f"Show it in the {label} view (as every folder tab)")
            b.clicked.connect(lambda _c=False, m=mode: self.ctx.commands.set_view_mode(m))
            modes.addWidget(b)
            self.mode_buttons[mode] = b
        bar.addLayout(modes)
        bar.addStretch(1)
        self.ink_swatches = {k: Swatch(t, page) for k, t in (
            ("copy", "Copied in, or a new folder"), ("diff", "Differs in the copies (the version kept, or one to choose)"),
            ("ign", "Ignored"), ("same", "Already there, unchanged"))}
        for sw in self.ink_swatches.values():
            bar.addWidget(sw)
            bar.addSpacing(6)
        v.addLayout(bar)
        self.preview_host = QVBoxLayout()
        v.addLayout(self.preview_host, 1)
        self.ctx.vfs.merged.register(self._preview_key, lambda: self._result_tree)
        self._unsub_mode = self.ctx.bus.subscribe(Topics.VIEW_MODE_CHANGED, lambda **_: self._show_mode())

    def _view_changed(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if index == 1:
            self._update_preview(fresh=True)

    def _show_mode(self) -> None:
        mode = self.ctx.settings.get("view.mode", "details")
        for m, b in self.mode_buttons.items():
            b.setChecked(m == mode)

    def _update_preview(self, fresh: bool = False) -> None:
        """Work out the merged folder again, and show it (when "Browse the result" is open)."""
        if self.plan is None or self.views.currentIndex() != 1:
            return
        self._result_tree = self.result_tree()
        self.preview_title.setText(f"{self._result_tree.get('__title__', '')}: as it will be after merging")
        self._show_mode()
        if self.preview_tab is None:
            from ..tab import BrowserTab
            self.preview_tab = BrowserTab(_PreviewHost(self), self.ctx, {"path": self._preview_uri})
            self.preview_host.addWidget(self.preview_tab)
            self._preview_of = self.plan
            return
        tab = self.preview_tab
        if self._preview_of is not self.plan:              # another match: start at its top, afresh
            self._preview_of = self.plan
            tab.history = type(tab.history)()
            tab.navigate(self._preview_uri)
            return
        try:                                               # (a folder that isn't in the result any more)
            self.ctx.vfs.merged.stat(tab.path)
        except OSError:
            tab.navigate(self._preview_uri)
            return
        tab.refresh(soft=True, quiet=True)
        # The address bar's first part is the merged folder's name - "CV (A)" - which changes with the
        # copy merged into: read it again, or it shows the old one until clicked.
        tab.breadcrumb.set_path(tab.path)

    def result_tree(self) -> dict:
        """The merged folder, folder by folder: what the copy merged into will hold, each name coloured
        by what happens to it (vfs/merged.py reads this)."""
        from ...vfs.merged import Item
        plan, t, pal, L = self.plan, self.target, self.colours, dup.LETTERS
        ink = {"copy": pal["accent"], "new": pal["accent"], "diff": pal["warn"], "waiting": pal["warn"],
               "extra": pal["warn"], "ign": pal["fg_dim"]}
        tree: Dict[str, list] = {"": []}
        target_name = os.path.basename(plan.roots[t].rstrip("/\\")) or plan.roots[t]
        tree["__title__"] = f"{target_name} ({L[t]})"

        def folder(rel: str) -> list:
            return tree.setdefault(rel, [])

        def add_dir(parent: str, name: str, mtime: float, status: str, tip: str, words: str) -> str:
            rel = f"{parent}/{name}" if parent else name
            if rel not in tree:
                folder(parent).append(Item(name, True, 0, mtime, "", ink.get(status, ""), tip, words))
                folder(rel)
            return rel

        def walk(e: dup.Entry, rel: str) -> None:
            for c in e.children:
                if c.is_dir:
                    if self.result_size(c) <= 0 and not c.has(t) or self.picks.get(c.rel) == []:
                        continue
                    counts = self._folders.get(id(c), {})
                    if not c.has(t):
                        status, words = "new", f"New, from {self._new_from(c)}"
                    elif counts.get("diff") or counts.get("waiting"):
                        status, words = "diff", "Changes inside"
                    elif counts.get("copy"):
                        status, words = "copy", "Files copied in"
                    else:
                        status, words = "same", ""
                    v = c.versions[t] or next(x for x in c.versions if x is not None)
                    sub = add_dir(rel, c.name, v.mtime, status, self.where_from(c), words)
                    walk(c, sub)
                    continue
                d = self.decision(c)
                if d.kind in ("out", "moved"):
                    continue
                if d.kind == "ign":
                    if c.has(t):
                        v = c.versions[t]
                        folder(rel).append(Item(c.name, False, v.size, v.mtime, v.path, ink["ign"],
                                                "On the Ignore list: left as it is", "Ignored"))
                    continue
                if d.waiting:
                    i = t if c.has(t) else c.present[0]
                    v = c.versions[i]
                    folder(rel).append(Item(c.name, False, v.size, v.mtime, v.path, ink["waiting"],
                                            "Different in the copies: choose a version (Changes, file by file)",
                                            "Version to choose"))
                    continue
                main = t if t in d.keep else d.keep[0]
                v = c.versions[main]
                # A file that differs in the copies is marked even when the version kept is the one
                # already there: its folder says "Changes inside", and this is the change.
                status = {"same": "same", "copy": "copy"}.get(d.kind, "diff")
                if d.kind in ("same", "copy"):
                    words = {"same": "", "copy": f"Copied in from {L[main]}"}[d.kind]
                elif main != t:
                    words = f"{L[main]}'s version, replacing {L[t]}'s"
                else:
                    others = ", ".join(L[i] for i in c.present if i != t and i not in d.keep)
                    words = f"{L[t]}'s version kept" + (f" ({others}'s differs)" if others else "")
                tip = d.result if d.kind == "diff" else self.where_from(c)
                folder(rel).append(Item(c.name, False, v.size, v.mtime, v.path, ink.get(status, ""), tip, words))
                for i in d.keep:
                    if i == main:
                        continue
                    parts = plan.extra_name(c, i, self.naming_key).replace("\\", "/").split("/")
                    where = rel
                    for part in parts[:-1]:                # (Other versions/B/…: folders of their own)
                        where = add_dir(where, part, v.mtime, "new", "Extra versions, kept beside the one kept",
                                        "New")
                    x = c.versions[i]
                    folder(where).append(Item(parts[-1], False, x.size, x.mtime, x.path, ink["extra"],
                                              f"{L[i]}'s version of {c.name}, kept as well", f"{L[i]}'s version, renamed"))

        walk(plan.top, "")
        return tree

    # -- opening a match -------------------------------------------------------------------------------------
    def open(self, match: Optional[dup.FolderMatch], paths: List[str], title: str) -> None:
        """Read the copies (fresh from the disk) and show them."""
        self.cancel()
        self.match = match
        self.plan = None
        self.picks = {}
        self._closed = set()
        self._changed, self._before = {}, None
        self._result_tree = {}
        self.panel.moved = False
        self.check_result.hide()
        self.show_changed.hide()
        self.panel.hide()
        self.where.setText(title)
        self.together.setText("Reading the copies…")
        self.summary.setText("")
        self.merge_btn.setEnabled(False)
        self.model.reset()
        self.treemap.refresh()
        self._clear_cards()
        token = self._token = CancelToken()
        ignore = dup.Ignore(list(self.ctx.settings.get("duplicates.ignore", list(dup.DEFAULT_IGNORE))), 0)
        self.busy.show()
        self.busy_bar.setMaximum(0)
        self.busy_label.setText("Reading the copies…")
        self.busy_stop.hide()
        self.busy_pause.hide()
        self.compared.setText("")
        self.checksum_btn.setEnabled(False)
        self.ctx.runner.submit(lambda: dup.MergePlan.read(paths, ignore, token), pool="misc", token=token,
                               on_done=lambda plan: self._read(token, plan),
                               on_error=lambda exc: self._failed(token, exc))

    def _read(self, token, plan: dup.MergePlan) -> None:
        if token is not self._token:
            return
        self.plan = plan
        self.target = plan.suggested()
        if self.match is not None and self.match.kind == "contained":
            self.target = max(range(plan.count), key=lambda i: plan.folder_bytes(i))
        self._build_columns()
        self._fill_cards()
        self.recompute()
        self._check_contents()

    def _failed(self, token, exc) -> None:
        if token is not self._token and token is not self._check_token:
            return
        self.busy.hide()
        if token is self._check_token:
            self._check_token = None
            self.recompute()
            if not isinstance(exc, Cancelled):
                self.tab.status(f"Couldn't finish comparing: {exc}")
            return
        self.together.setText(f"Couldn't read the copies: {exc}")

    def _check_contents(self, full: bool = False) -> None:
        """Quick (when the copies are read): size and date, a 64 KB sample where dates differ.
        ``full`` (the Checksum button): checksums, and renamed or moved files found."""
        plan = self.plan
        if plan is None:
            return
        if not full and not plan.to_check():
            plan.check_contents()                       # (nothing to read: just marks it compared)
            self.busy.hide()
            self.recompute()
            return
        self._stop_checking(quiet=True)
        if full:                                       # what each file was before: to say what the checksum changed
            self._before = {e.rel: (self.decision(e).kind, self.decision(e).result) for e in plan.files()}
        token = self._check_token = CancelToken()
        pause = self._pause = dup.Pause()
        self.busy.show()
        self.busy_bar.setMaximum(1000)
        self.busy_bar.setValue(0)
        self.busy_stop.show()
        self.busy_pause.show()
        self.busy_pause.setChecked(False)
        self.checksum_btn.setEnabled(False)
        post = self.ctx.dispatcher.post
        what = "Verifying with checksums" if full else "Comparing the start and end of files whose dates differ"

        def progress(done: int, total: int) -> None:
            post(lambda: self._checking(token, what, done, total))

        self.busy_label.setText(f"{what}…")
        self.ctx.runner.submit(lambda: plan.check_contents(token, progress, pause, full=full), pool="misc",
                               token=token, on_done=lambda _r: self._checked(token),
                               on_error=lambda exc: self._failed(token, exc))

    def _checking(self, token, what: str, done: int, total: int) -> None:
        if token is self._check_token:
            self.busy_bar.setValue(int(1000 * done / max(1, total)))
            self.busy_label.setText(f"{what}: {human_size(done)} of {human_size(total)}")

    def _checked(self, token) -> None:
        if token is not self._check_token:
            return
        self._check_token = None
        self.busy.hide()
        self.recompute()
        if self._before is not None:
            self._report_checksums()
        then, self._after_check = self._after_check, None
        if then is not None:
            then()

    def _report_checksums(self) -> None:
        """Say what the checksum found, and what it changed from the quick comparison."""
        plan, before, self._before = self.plan, self._before, None
        changed: Dict[str, Tuple[str, str]] = {}
        differ_after_all = same_after_all = moved = other = 0
        for e in plan.files():
            old = before.get(e.rel)
            d = self.decision(e)
            if old is None or (old[0], old[1]) == (d.kind, d.result):
                continue
            changed[e.rel] = (old[1], d.result)
            if old[0] == "same" and d.kind == "diff":
                differ_after_all += 1
            elif old[0] == "diff" and d.kind == "same":
                same_after_all += 1
            elif d.kind == "moved":
                moved += 1
            else:
                other += 1
        self._changed = changed
        checked = sum(1 for e in plan.files() if not e.ignored and len(e.present) > 1)
        same = sum(1 for e in plan.files() if not e.ignored and len(e.present) > 1 and
                   e.comparison()[0].startswith(("identical", "probably identical")))
        L = dup.LETTERS[self.target]
        head = (f"Verified with checksums ({human_size(plan.read_bytes)} read). Of the {checked:,} files that are in "
                f"more than one copy, {same:,} {'are' if same != 1 else 'is'} identical and {checked - same:,} "
                f"{'are' if checked - same != 1 else 'is'} different.")
        if not changed:
            text = head + " No result changed: every file assumed identical really is."
        else:
            parts = []
            if differ_after_all:
                parts.append(f"{differ_after_all:,} assumed identical {'are' if differ_after_all != 1 else 'is'} "
                             "different after all")
            if same_after_all:
                parts.append(f"{same_after_all:,} that looked different {'are' if same_after_all != 1 else 'is'} "
                             "identical")
            if moved:
                parts.append(f"{moved:,} {'are' if moved != 1 else 'is'} renamed or moved copies of files already in "
                             f"{L}, so not copied again")
            if other:
                parts.append(f"{other:,} other change{'s' if other != 1 else ''}")
            names = ", ".join(os.path.basename(r) for r in list(changed)[:4]) + ("…" if len(changed) > 4 else "")
            text = (f"{head} ⚑ {len(changed):,} result{'s' if len(changed) != 1 else ''} changed: "
                    + "; ".join(parts) + f" ({names}).")
        self.check_result.setText(text)
        self.check_result.show()
        self.show_changed.setVisible(bool(changed))
        self.recompute()                                  # (folders count what changed)

    def _pause_checking(self, on: bool) -> None:
        self.busy_pause.setText("Resume" if on else "Pause")
        if self._pause is not None:
            (self._pause.pause if on else self._pause.resume)()

    def _stop_checking(self, quiet: bool = False) -> None:
        if self._check_token is not None:
            self._check_token.cancel()
            self._check_token = None
        if self._pause is not None:
            self._pause.resume()
        self._after_check = None
        if not quiet:
            self.busy.hide()
            self.recompute()

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()
            self._token = None
        self._stop_checking(quiet=True)

    def _build_columns(self) -> None:
        self.model.reset()
        n = self.plan.count
        delegate = _CellDelegate(self)
        for i in range(n):
            self.table.setItemDelegateForColumn(i + 1, delegate)
        widths = {0: 300, n + 1: 150}
        widths.update({i + 1: 150 for i in range(n)})
        self._columns.columns_changed(widths, stretch=n + 2)

    # -- the copies -------------------------------------------------------------------------------------------
    def _clear_cards(self) -> None:
        while self.cards_row.count():
            item = self.cards_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.cards = []

    def _fill_cards(self) -> None:
        self._clear_cards()
        plan = self.plan
        cov = plan.coverage()
        for i, root in enumerate(plan.roots):
            card = QFrame(self.cards_host, objectName="MergeCard")
            card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            card.setMinimumWidth(340)
            v = QVBoxLayout(card)
            v.setContentsMargins(10, 8, 10, 8)
            v.setSpacing(4)
            top = QHBoxLayout()
            letter = QLabel(dup.LETTERS[i], card, objectName="MergeLetter")
            letter.setAlignment(Qt.AlignmentFlag.AlignCenter)
            letter.setFixedWidth(20)
            path = ElidedLabel(root, card)
            path.setToolTip(root)
            keep = QPushButton("Merge into this copy", card)
            keep.clicked.connect(lambda _c=False, n=i: self.set_target(n))
            top.addWidget(letter)
            top.addWidget(path, 1)
            v.addLayout(top)
            files, size = plan.folder_files(i), plan.folder_bytes(i)
            stats = QLabel(f"{files:,} files · {human_size(size)} · changed {short_date(plan.newest_change(i))}", card,
                           objectName="Dim")
            v.addWidget(stats)
            brow = QHBoxLayout()
            bar = Bar(self.ctx, card)
            bar.set_fraction(cov[i])
            brow.addWidget(bar, 1)
            brow.addWidget(QLabel(f"Has {cov[i] * 100:.1f} % of all the data", card))
            v.addLayout(brow)
            only, only_size, newest = plan.only_in(i)
            parts = []
            if only:
                parts.append(f"{only:,} file{'s' if only != 1 else ''} ({human_size(only_size)})")
            if newest:
                parts.append(f"the newest version of {newest:,} file{'s' if newest != 1 else ''}")
            v.addWidget(QLabel("Only in this copy: " + (", and ".join(parts) if parts else "nothing"), card))
            fate = QLabel("", card)
            fate.setWordWrap(True)
            bottom = QHBoxLayout()
            bottom.addWidget(fate, 1)
            bottom.addWidget(keep, 0, Qt.AlignmentFlag.AlignBottom)
            v.addLayout(bottom)
            self.cards_row.addWidget(card)
            self.cards.append({"frame": card, "keep": keep, "fate": fate, "size": size})
        self.cards_row.addStretch(1)
        self._style_cards()
        tallest = max((c["frame"].sizeHint().height() for c in self.cards), default=0)
        margins = self.cards_row.contentsMargins()
        spare = self.fontMetrics().lineSpacing()                 # (a wrapped line more, if it wraps)
        self.cards_area.setFixedHeight(tallest + spare + margins.top() + margins.bottom() + 2)

    def _style_cards(self) -> None:
        pal = self.ctx.theme.palette
        suggested = self.plan.suggested() if self.plan is not None else -1
        for i, c in enumerate(self.cards):
            on = i == self.target
            c["frame"].setStyleSheet(
                f"QFrame#MergeCard {{ background: {pal.get('utility_bg' if on else 'surface', '#222')}; "
                f"border: {2 if on else 1}px solid {pal.get('accent' if on else 'border', '#555')}; }}")
            c["keep"].setText("Merging into this copy" if on else "Merge into this copy")
            c["keep"].setEnabled(not on)
            if on:
                why = " (Suggested: it has the most data and the newest changes.)" if i == suggested else ""
                others = "The other copy is" if len(self.cards) == 2 else "The other copies are"
                c["fate"].setText(f"{others} merged into this one." + why)
                c["fate"].setStyleSheet(f"color: {pal.get('accent', '#3d8ee8')}")
            else:
                c["fate"].setText(f"Goes to the trash after merging ({human_size(c['size'])})")
                c["fate"].setStyleSheet(f"color: {self.colours['warn']}")

    def set_target(self, i: int) -> None:
        self.target = i
        self._style_cards()
        self.recompute()

    # -- deciding ----------------------------------------------------------------------------------------------
    @property
    def rule_key(self) -> str:
        return self.rule.currentData() or "newest"

    @property
    def naming_key(self) -> str:
        return self.naming.currentData() or "letter"

    def recompute(self) -> None:
        """Every file's decision and every folder's totals, after a change of copy, rule, pick or filter."""
        plan = self.plan
        self._decisions, self._folders, self._per_copy, self._result = {}, {}, {}, {}
        if plan is None:
            return
        rule, naming = self.rule_key, self.naming_key
        order = list(plan.top.walk())
        for e in reversed(order):                            # files first, then the folders above them
            if e.is_dir:
                counts: Dict[str, int] = {}
                for c in e.children:
                    if c.is_dir:
                        for k, n in self._folders[id(c)].items():
                            counts[k] = counts.get(k, 0) + n
                    else:
                        k = self._decisions[id(c)].kind
                        counts[k] = counts.get(k, 0) + 1
                        if self._decisions[id(c)].waiting:
                            counts["waiting"] = counts.get("waiting", 0) + 1
                        if not c.ignored and not c.comparison()[1]:
                            counts["unsure"] = counts.get("unsure", 0) + 1
                        if c.rel in self._changed:
                            counts["changed"] = counts.get("changed", 0) + 1
                self._folders[id(e)] = counts
                per = [0] * plan.count
                for c in e.children:
                    if c.is_dir:
                        for i, n in enumerate(self._per_copy[id(c)]):
                            per[i] += n
                    else:
                        for i in c.present:
                            per[i] += 1
                self._per_copy[id(e)] = per
                self._result[id(e)] = sum(self._result.get(id(c), 0) for c in e.children)
            else:
                d = self._decisions[id(e)] = plan.decide(e, self.target, rule, self.picks, naming)
                self._result[id(e)] = self._kept_size(e, d)
        expanded = self._expanded()
        self.model.reset()
        self._restore_expanded(expanded)
        self.treemap.refresh()
        self._update_texts()
        if self.panel.isVisible() and self.panel.entry is not None:
            self.panel.show_entry(self.panel.entry)
        self._update_preview()

    def _kept_size(self, e: dup.Entry, d: dup.Decision) -> int:
        """Bytes this file takes in the merged folder: its kept version(s); 0 when it won't be in it."""
        if d.kind in ("out", "moved"):
            return 0
        if d.kind == "ign":
            return e.versions[self.target].size if e.has(self.target) else 0
        if d.waiting:                                     # (not chosen yet: one version, the largest)
            return e.size
        return sum(e.versions[i].size for i in d.keep if e.has(i))

    def result_size(self, e: dup.Entry) -> int:
        return self._result.get(id(e), 0)

    def _new_from(self, e: dup.Entry) -> str:
        """The copies a folder comes from, when the copy merged into doesn't have it ("" when it does)."""
        if e.has(self.target):
            return ""
        return " and ".join(dup.LETTERS[i] for i in e.present)

    def folder_title(self, e: dup.Entry) -> str:
        """A folder's name in the treemap - marked when the copy merged into doesn't have it yet."""
        source = self._new_from(e)
        return f"{e.name} (new, from {source})" if source else e.name

    def where_from(self, e: dup.Entry) -> str:
        """Where a block's content comes from, for its tooltip."""
        L, t = dup.LETTERS, self.target
        if e.is_dir:
            source = self._new_from(e)
            where = f"new in {L[t]}, from {source}" if source else f"already in {L[t]}"
            return f"{where} · {human_size(self.result_size(e))} after merging"
        d = self.decision(e)
        if d.waiting:
            return "different in the copies - choose a version in the table"
        sources = [L[i] for i in d.keep if i != t]
        if not sources:
            return f"{L[t]}'s version, kept"
        return f"from {' and '.join(sources)}" + (f" ({d.result})" if d.kind == "diff" else "")

    def decision(self, e: dup.Entry) -> dup.Decision:
        d = self._decisions.get(id(e))
        if d is not None:
            return d
        if e.is_dir:
            counts = self._folders.get(id(e), {})
            if self.picks.get(e.rel) == []:
                return dup.Decision("out", [], "Left out", own=True)
            kind = "diff" if counts.get("diff") else "copy" if counts.get("copy") else "same"
            return dup.Decision(kind, [], "")
        return dup.Decision("same", [], "")

    def visible(self, e: dup.Entry) -> bool:
        if self.view_filter == "all":
            return True
        if self.view_filter == "changed":                    # (Show them: what the last checksum changed)
            return bool(self._folders.get(id(e), {}).get("changed")) if e.is_dir else e.rel in self._changed
        if e.is_dir:
            counts = self._folders.get(id(e), {})
            return any(_in(self.view_filter, k) and n for k, n in counts.items()
                       if k not in ("waiting", "unsure", "changed"))
        return _in(self.view_filter, self.decision(e).kind)

    def result_text(self, e: dup.Entry) -> str:
        if not e.is_dir:
            return self.decision(e).result
        if self.picks.get(e.rel) == []:
            return "Not kept (your choice): goes to the trash"
        c = self._folders.get(id(e), {})
        parts = []
        if c.get("diff"):
            parts.append(f"{c['diff']:,} different")
        if c.get("copy"):
            parts.append(f"{c['copy']:,} copied in")
        if c.get("out"):
            parts.append(f"{c['out']:,} not kept")
        if c.get("moved"):
            parts.append(f"{c['moved']:,} renamed or moved")
        if c.get("waiting"):
            parts.append(f"{c['waiting']:,} to choose")
        return ", ".join(parts) or "Nothing changes"

    def result_colour(self, e: dup.Entry) -> str:
        if e.is_dir:
            return self.colours["fg_dim"]
        kind = self.decision(e).kind
        return {"copy": self.colours["accent"], "diff": self.colours["warn"], "out": self.colours["warn"],
                "moved": self.colours["moved_text"]}.get(kind, self.colours["fg_dim"])

    def cell(self, e: dup.Entry, i: int) -> tuple:
        v = e.versions[i]
        if v is None:
            return ("–", False, False, True)
        if e.is_dir:
            per = self._per_copy.get(id(e))
            n = per[i] if per else 0
            return (f"● {n:,} file{'s' if n != 1 else ''}" if n else "●", False, False, False)
        d = self.decision(e)
        size = self.size_texts(e)[i]
        if d.differ or d.kind == "ign":
            text = f"{short_date(v.mtime)} · {size}"
        else:
            text = f"● {size}"
        return (text, i in d.keep and d.kind in ("diff", "copy", "same"), d.waiting, False)

    @staticmethod
    def size_texts(e: dup.Entry) -> Dict[int, str]:
        """Each copy's size, rounded ("2.6 MB") - or to the byte, when rounding would make two different
        sizes look the same."""
        sizes = {i: e.versions[i].size for i in e.present}
        rounded = {i: human_size(s) for i, s in sizes.items()}
        clash = any(rounded[a] == rounded[b] and sizes[a] != sizes[b] for a in sizes for b in sizes if a < b)
        return {i: (f"{s:,} B" if clash else rounded[i]) for i, s in sizes.items()}

    def compared_text(self, e: dup.Entry) -> str:
        if e.is_dir:
            c = self._folders.get(id(e), {})
            unsure, changed = c.get("unsure", 0), c.get("changed", 0)
            text = f"{unsure:,} not verified" if unsure else ""
            if changed:
                text = (text + ", " if text else "") + f"⚑ {changed:,} changed"
            return text
        text, _sure = e.comparison()
        if e.rel in self._changed:
            text = "⚑ " + text
        return text

    def compared_colour(self, e: dup.Entry) -> str:
        if e.is_dir:
            return self.colours["warn"] if self._folders.get(id(e), {}).get("changed") else self.colours["fg_dim"]
        if e.rel in self._changed:
            return self.colours["warn"]
        return self.colours["fg"] if e.comparison()[1] else self.colours["fg_dim"]

    def icon_for(self, e: dup.Entry):
        key = "/" if e.is_dir else os.path.splitext(e.name)[1].lower()
        icon = self._icons.get(key)
        if icon is None:
            v = next((x for x in e.versions if x is not None), None)
            path = v.path if v is not None else e.name
            icon = self.ctx.icons.folder_for(path) if e.is_dir else \
                self.ctx.icons.file(FileEntry(e.name, path, "", False))
            self._icons[key] = icon
        return icon

    # -- picking ----------------------------------------------------------------------------------------------
    def pick(self, e: dup.Entry, keep: List[int]) -> None:
        self.picks[e.rel] = list(keep)
        self.recompute()

    def unpick(self, e: dup.Entry) -> None:
        self.picks.pop(e.rel, None)
        self.recompute()

    def _clicked(self, index: QModelIndex) -> None:
        e = self.model.entry(index)
        if e is None or self.plan is None:
            return
        col = index.column()
        if 1 <= col <= self.plan.count:
            i = col - 1
            d = self.decision(e)
            if e.is_dir or not d.differ or not e.has(i):
                return
            if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
                keep = [n for n in d.keep if n != i] if i in d.keep else sorted(set(d.keep) | {i})
            else:
                keep = [i]
            self.pick(e, keep)
            return
        self.open_panel(e)

    def _activated(self, index: QModelIndex) -> None:
        e = self.model.entry(index)
        if e is not None and index.column() == 0:
            self.open_panel(e)

    def open_panel(self, e: dup.Entry) -> None:
        self.treemap.selected = e
        self.treemap.update()
        index = self.model.index_of(e)
        if index.isValid():
            self.table.setCurrentIndex(index)
            self.table.scrollTo(index)
        self.panel.show_entry(e)

    def place_panel(self) -> None:
        """In the middle of the page - or where you dragged it, kept inside the page."""
        p = self.panel
        p.adjustSize()
        if p.moved:
            p.move(self.clamp_panel(p.pos()))
            return
        p.move(self.clamp_panel(QPoint((self.width() - p.width()) // 2, (self.height() - p.height()) // 2)))

    def clamp_panel(self, pos: QPoint) -> QPoint:
        p = self.panel
        return QPoint(max(0, min(pos.x(), self.width() - p.width())), max(0, min(pos.y(), self.height() - p.height())))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.panel.isVisible():
            self.place_panel()

    # -- filter, rules, treemap -----------------------------------------------------------------------------------
    def _filter(self, key: str) -> None:
        self.view_filter = key
        if key == "changed":
            self.filters.clear()
        expanded = self._expanded()
        self.model.reset()
        self._restore_expanded(expanded)
        self.treemap.refresh()
        self._update_texts()

    def _rule_changed(self, *_a) -> None:
        self.ctx.settings.set("duplicates.rule", self.rule_key)
        self.recompute()

    def _naming_changed(self, *_a) -> None:
        self.ctx.settings.set("duplicates.naming", self.naming_key)
        self.recompute()

    def _toggle_map(self) -> None:
        on = not self.treemap.isVisible()
        self.ctx.settings.set("duplicates.treemap", on)
        self._show_map(on)

    def _show_map(self, on: bool) -> None:
        self.treemap.setVisible(on)
        self.map_info.setVisible(on)
        self.map_btn.setText("▾ Treemap" if on else "▸ Treemap")
        self.map_btn.setToolTip("Hide the treemap" if on else "Show the treemap: the merged folder, every file a "
                                "block as big as it is")

    def set_info(self, text: str) -> None:
        self.map_info.setText(text)

    def _expanded(self) -> set:
        out = set()
        if self.plan is None:
            return out

        def walk(parent: QModelIndex) -> None:
            for r in range(self.model.rowCount(parent)):
                idx = self.model.index(r, 0, parent)
                if self.table.isExpanded(idx):
                    out.add(self.model.entry(idx).rel)
                    walk(idx)
        walk(QModelIndex())
        return out

    def _restore_expanded(self, rels: set) -> None:
        if self.plan is None:
            return

        def walk(parent: QModelIndex, depth: int) -> None:
            for r in range(self.model.rowCount(parent)):
                idx = self.model.index(r, 0, parent)
                e = self.model.entry(idx)
                if not e.is_dir:
                    continue
                has_changes = any(self._folders.get(id(e), {}).get(k) for k in ("diff", "copy", "out", "waiting"))
                if e.rel in rels or (depth < 4 and e.rel not in self._closed and
                                     (has_changes or (self.view_filter != "all" and not rels))):
                    self.table.expand(idx)
                    walk(idx, depth + 1)
        walk(QModelIndex(), 0)

    def _update_texts(self) -> None:
        plan = self.plan
        if plan is None:
            return
        L = dup.LETTERS
        t = self.target
        counts: Dict[str, int] = {}
        for e in plan.files():
            k = self.decision(e).kind
            counts[k] = counts.get(k, 0) + 1
        total = sum(counts.values())
        for key, label in FILTERS:
            n = total if key == "all" else sum(v for k, v in counts.items() if _in(key, k))
            self.filters.set_label(key, f"{label} {n:,}")
        self.filters.set_label("same", f"Already in {L[t]} {counts.get('same', 0):,}")
        self.filters.buttons["same"].setToolTip(f"Files {L[t]} has already, identical in the other copies")
        self.filters.buttons["copy"].setToolTip(f"Files {L[t]} doesn't have: they are copied into it")
        self.filters.buttons["diff"].setToolTip("Files the copies have different versions of")
        self.filters.buttons["changes"].setToolTip(f"Everything that changes {L[t]}: copied in, different, not kept")
        self.hint.setText("Click a version in the table to choose it" if self.rule_key == "manual" else
                          "Click a version in the table to keep it instead · Ctrl+click to keep it as well")
        self.rule.setItemText(self.rule.findData("target"), f"{L[t]}'s version (the copy you merge into)")
        self.naming.setEnabled(self.rule_key == "all" or any(len(p) > 1 for p in self.picks.values()))
        self.naming_label.setEnabled(self.naming.isEnabled())
        fa, fy, ba, by = plan.totals()
        n = plan.count
        every = "both copies" if n == 2 else f"all {n} copies"
        self.together.setText(f"{every.capitalize()} together: {fy:,} files ({human_size(by)}), of which {fa:,} "
                              f"({(ba / by * 100) if by else 0:.0f} %) are identical in {every}")
        self.cards_title.setText(
            f"Choose the copy to merge into. The other {'copy' if n == 2 else 'copies'} "
            f"{'is' if n == 2 else 'are'} merged into it, then moved to the trash.")
        others = [L[i] for i in range(n) if i != t]
        names = " and ".join(others) if len(others) <= 2 else ", ".join(others[:-1]) + " and " + others[-1]
        copied, size, replaced, freed, waiting = plan.summary(t, self.rule_key, self.picks)
        if waiting:
            text = (f"{waiting:,} file{'s are' if waiting != 1 else ' is'} different in the copies: choose which "
                    f"version to keep (click it in the table).")
        else:
            parts = [f"{copied:,} file{'s' if copied != 1 else ''} ({human_size(size)}) copied into {L[t]}"]
            if replaced:
                parts.append(f"{replaced:,} of {L[t]}'s replaced (the old version{'s go' if replaced != 1 else ' goes'} "
                             "to the trash)")
            text = ("Merging: " + ", ".join(parts) + f". Then {names} go{'es' if len(others) == 1 else ''} to the "
                    f"trash ({human_size(freed)}). {L[t]} ends up with {fy:,} files.")
        nested = plan.nested()
        if nested:
            outer, inner = nested[0]
            text = (f"{L[inner]} is inside {L[outer]}: copies nested in each other can't be merged (merging would "
                    f"move one to the trash with the other in it). Nothing can be merged here.")
        if not plan.checked:
            text += "  (Still comparing the files.)"
        if plan.errors:
            text += f"  {len(plan.errors):,} items couldn't be read."
        self.summary.setText(text)
        self.merge_btn.setText(f"Choose {waiting:,} more version{'s' if waiting != 1 else ''} first" if waiting
                               else f"Merge {names} into {L[t]}")
        self.merge_btn.setEnabled(not waiting and plan.checked and not nested)
        self.into_btn.setToolTip(f"Instead of merging into {L[t]}: put the merged folder somewhere new, then move "
                                 f"all {n} copies ({', '.join(L[i] for i in range(n))}) to the trash")
        self.into_btn.setEnabled(not waiting and plan.checked and not nested)
        same = plan.assumed_same()
        if plan.level == "full":
            moved = plan.moved(t)
            self.compared.setText(
                f"✓ Verified with checksums ({dup.HASH_NAME}): every file in more than one copy"
                + (f"; {moved:,} renamed or moved file{'s' if moved != 1 else ''} found" if moved else
                   "; no renamed or moved files") + f". {human_size(plan.read_bytes)} read.")
            self.checksum_btn.setText("Verified")
            self.checksum_btn.setEnabled(False)
        elif plan.checked:
            self.compared.setText(
                f"Quick comparison: files with the same size and date are assumed identical (where the dates differ, "
                f"the start and end of the files are compared). {same:,} file{'s are' if same != 1 else ' is'} "
                "assumed identical. Verify to be sure, and to find renamed or moved files.")
            self.checksum_btn.setText("Verify with checksums")
            self.checksum_btn.setEnabled(self._check_token is None)
        target_name = os.path.basename(plan.roots[t].rstrip("/\\")) or plan.roots[t]
        self.map_title.setText(f"{L[t]} ({target_name}) after merging: {human_size(self.result_size(plan.top))}")
        self.map_title.setToolTip(f"What {plan.roots[t]} will hold after merging - only that: files not kept "
                                  "aren't shown. Blocks are as big as the version kept; 'new, from B' marks a "
                                  f"folder {L[t]} doesn't have yet")

    # -- merging (switched off in the test build) ----------------------------------------------------------------
    def _merge(self) -> None:
        plan = self.plan
        if plan is None:
            return
        if plan.nested():
            return                                         # (the button is off; never merge nested copies)
        if dup.CHANGES_ENABLED and plan.level != "full":
            self._after_check = self._merge                # merging is only ever done on checksums
            self._check_contents(full=True)
            return
        ops = plan.operations(self.target, self.rule_key, self.naming_key, self.picks)
        first = ""
        if plan.level != "full":
            first = (f"First, the {plan.assumed_same():,} files assumed identical are verified with checksums, and "
                     "renamed or moved files are looked for. Then:\n")
        what = f"{self.summary.text()}\n\n{first}The steps:\n{dup.describe_ops(ops)}"
        guarded(self, "Merge", what, lambda: self.tab.run_change("merge", ops))

    def _into_new(self) -> None:
        plan = self.plan
        if plan is None:
            return
        folder = QFileDialog.getExistingDirectory(self, "Where should the new, merged folder go?")
        if not folder:
            return
        dest = os.path.join(folder, plan.top.name)
        ops = plan.operations(self.target, self.rule_key, self.naming_key, self.picks, into=dest)
        what = (f"Make a new folder, {dest}, holding everything the merge keeps, then move all {plan.count} "
                f"copies to the trash.\n\nThe steps:\n{dup.describe_ops(ops)}")
        guarded(self, "Merge into a new folder", what, lambda: self.tab.run_change("merge", ops))

    # -- theme -------------------------------------------------------------------------------------------------------
    def restyle(self) -> None:
        self.colours = pal = colours(self.ctx.theme.palette)
        theme = self.ctx.theme.palette
        for key, sw in self.swatches.items():
            sw.set_colour(pal[key], pal["frame"] if key == "ign" else "")
        for key, sw in self.ink_swatches.items():
            sw.set_colour({"copy": pal["accent"], "diff": pal["warn"], "ign": pal["fg_dim"], "same": pal["fg"]}[key])
        self.panel.setStyleSheet(
            f"QFrame#MergePanel {{ background: {theme.get('bg', '#1e1e1e')}; border: 1px solid {pal['accent']}; }}"
            f"QFrame#MergePanelTitle {{ background: {theme.get('utility_bg', '#223')}; "
            f"border-bottom: 1px solid {theme.get('border', '#444')}; }}"
            f"QLabel#MergeLetter {{ background: {pal['fg']}; color: {pal['bg']}; font-weight: bold; padding: 0 4px; }}")
        self.check_result.setStyleSheet(
            f"QLabel#MergeCheckResult {{ border-left: 3px solid {pal['accent']}; padding: 4px 8px; "
            f"background: {theme.get('card', theme.get('surface', '#222'))}; }}")
        self.filters.setStyleSheet(
            f"QPushButton:checked {{ background: {theme.get('accent_soft', pal['keep_fill'])}; "
            f"border: 1px solid {pal['accent']}; }}")
        self.cards_host.setStyleSheet(
            f"QLabel#MergeLetter {{ background: {pal['fg']}; color: {pal['bg']}; font-weight: bold; }}")
        if self.plan is not None:
            self._style_cards()
        self.treemap.refresh()
        self.table.viewport().update()

    def shutdown(self) -> None:
        self.cancel()
        self.ctx.vfs.merged.unregister(self._preview_key)
        self._unsub_mode()
        if self.preview_tab is not None:
            self.preview_tab.shutdown()
            self.preview_tab = None

