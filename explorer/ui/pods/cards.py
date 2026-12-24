"""
The cards of the Pods window: one for each Pod, and one that makes a new one.

    ┌───────────────────────────────────┐
    │ [photo] [photo] [photo] [ +21 ]   │   what is in it: pictures first, then documents, folders, and the rest
    │ ▣ Coast photo book      24 links  │
    │   /home/me/Pictures       148 MB  │   the folder it is in (or, while you look for a file, which one it has)
    │ ───────────────────────────────── │
    │ ✓ All originals found  Yesterday  │   ⚠ 2 originals are missing  [Fix…]    ⚡ Backup is not connected
    └───────────────────────────────────┘

PodCards paints them itself, all the same size and as wide as they fit beside each other. Files dropped on a card are
linked into that Pod; dropped on the last one, or beside them, they start a new one.

It knows nothing of where the cards come from (tab.py): it says what was asked for.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, List, NamedTuple, Optional

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFrame, QListView, QStyle, QStyledItemDelegate

from ...core import cloud
from ...core.fileinfo import FileEntry
from ...core.formatting import human_size, human_time, plural
from ...core.paths import folder_of, name_of
from ...services.drop_rules import Plan
from ...services.pod_info import AWAY, CLOSED, FEW, FOUND, MISSING, PodInfo, PodItem
from ..drag import DropSession
from ..elided_label import fit
from ..themes import ensure_contrast, mix, per_palette
from ..views.dragging import Dragging

NEW = "pod:new"                                  # the "path" of the last card
LEAST, GAP, MARGIN, PAD = 276, 14, 14, 14        # px: a card's least width; between two; around them all; inside one
STRIP, TILES, TILE_GAP = 62, FEW, 6              # the pictures: how high, how many
ICON = 36
OPEN_AFTER = 250                                 # ms: a click waits so long for the second one of a double-click, once


class Card:
    """What is known of one Pod."""
    __slots__ = ("path", "name", "info", "seen", "about")

    def __init__(self, path: str, seen: dict) -> None:
        self.path, self.name = path, name_of(path)
        self.info: Optional[PodInfo] = None      # None: not read yet
        self.seen = seen                         # what was in it when it was last read (pod_info.facts)
        self.about = ""                          # instead of its folder: what was found in it

    @property
    def is_here(self) -> bool:
        return self.info is None or self.info.state == FOUND

    @property
    def needs_a_look(self) -> bool:
        i = self.info
        return i is not None and (i.state in (MISSING, CLOSED) or bool(i.missing or i.closed))

    @property
    def not_connected(self) -> bool:
        return self.info is not None and (self.info.state == AWAY or bool(self.info.away))

    @property
    def links(self) -> int:
        return self.info.links if self.info is not None and self.is_here else int(self.seen.get("links", 0))

    @property
    def size(self) -> int:
        return int(self.seen.get("size", 0))

    @property
    def changed(self) -> float:
        return self.info.changed if self.info is not None and self.is_here else float(self.seen.get("changed", 0))


class Says(NamedTuple):
    mark: str                                    # a symbol (ui/symbols.py), or ""
    colour: str                                  # of card_colours
    text: str
    button: str = ""


def says(card: Card) -> Says:
    """How a Pod is, in a few words."""
    i = card.info
    if i is None:
        return Says("", "dim", "")
    if i.state == AWAY:
        return Says("plug", "away", f"{i.note} is not connected")
    if i.state == MISSING:
        return Says("warning", "error", "This folder is gone", "Forget it")
    if i.state == CLOSED:
        return Says("warning", "error", f"It can't be read: {i.note}")
    if i.missing:
        return Says("warning", "error", missing_text(len(i.missing)), "Fix…")
    if i.closed:
        return Says("warning", "error", f"{plural(len(i.closed), 'original')} can't be read")
    if i.away:
        return Says("plug", "away", f"{' and '.join(i.drives[:2])} {'is' if len(i.drives) == 1 else 'are'} not connected")
    if not i.items:
        return Says("", "dim", "Nothing in it yet")
    own = f"{len(i.own):,} of its own"
    if not i.links:
        return Says("", "dim", f"No links, {own}")
    return Says("check", "ok", f"All found, {own}" if i.own else "All originals found" if i.links > 1 else "The original is there")


def missing_text(count: int) -> str:
    return f"{plural(count, 'original')} {'is' if count == 1 else 'are'} missing"


def size_text(seen: dict) -> str:
    if "size" not in seen:
        return ""
    return human_size(seen["size"]) if seen.get("whole", True) else f"over {human_size(seen['size'])}"


@per_palette
def card_colours(pal: Dict[str, str]) -> Dict[str, str]:
    fg, card = pal.get("fg", "#dddddd"), pal.get("card", "#262626")
    accent, dim = pal.get("accent", "#3d8ee8"), pal.get("fg_dim", "#999999")
    on = mix(card, accent, 0.12)
    out = {"card": card, "on": on, "line": pal.get("border", "#444444"), "hover": dim, "accent": accent, "fg": fg,
           "soft": pal.get("line_soft", "#383838"), "tile": mix(card, fg, 0.06), "more": mix(card, fg, 0.12),
           "button": pal.get("surface2", "#333333"), "dim": ensure_contrast(dim, on, 4.5, fg)}
    for name, key in (("ok", "ok"), ("error", "error"), ("away", "ansi_yellow")):
        out[name] = ensure_contrast(pal.get(key) or fg, on, 4.5, fg)
    return out


class CardModel(QAbstractListModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.cards: List[Card] = []
        self.with_new = True                     # the last card, that makes a new Pod

    def show_cards(self, cards: List[Card], with_new: bool) -> bool:
        """False: they are the same ones in the same order (only drawn again)."""
        if with_new == self.with_new and [c.path for c in cards] == [c.path for c in self.cards]:
            self.cards = list(cards)
            self.dataChanged.emit(self.index(0), self.index(self.rowCount() - 1))
            return False
        self.beginResetModel()
        self.cards, self.with_new = list(cards), with_new
        self.endResetModel()
        return True

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else len(self.cards) + self.with_new

    def card(self, index: QModelIndex) -> Optional[Card]:
        return self.cards[index.row()] if index.isValid() and index.row() < len(self.cards) else None

    def index_for_path(self, path: str) -> QModelIndex:
        if path == NEW:
            return self.index(len(self.cards)) if self.with_new else QModelIndex()
        return next((self.index(n) for n, card in enumerate(self.cards) if card.path == path), QModelIndex())

    def flags(self, index):
        usual = Qt.ItemFlag.ItemIsEnabled
        return usual | Qt.ItemFlag.ItemIsSelectable if self.card(index) is not None else usual

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        card = self.card(index)
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            if card is None:
                return "New Pod…"
            return card.name if role == Qt.ItemDataRole.DisplayRole else \
                f"{card.name}, {plural(card.links, 'link')}. {says(card).text}"
        if role == Qt.ItemDataRole.ToolTipRole and card is not None:
            return "\n".join(filter(None, (card.path, says(card).text)))
        return None


class _Places(NamedTuple):
    """Where the parts of a card are."""
    strip: QRect
    icon: QRect
    texts: QRect                                 # its name, and under it the folder
    line: int                                    # y
    foot: QRect
    button: QRect


class _Paint(QStyledItemDelegate):
    def __init__(self, view: "PodCards") -> None:
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index) -> QSize:              # noqa: N802
        return self.view.gridSize()

    def paint(self, painter: QPainter, option, index) -> None:
        view, card = self.view, self.view.cards.card(index)
        rect = view.card_rect(option.rect)
        colours = card_colours(view.ctx.theme.palette)
        path = card.path if card is not None else NEW
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focus = index == view.currentIndex() and view.hasFocus() and view.by_keys
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if card is None:
            self._new(painter, rect, colours, path == view.drop_on, hover or focus)
        else:
            on = bool(option.state & QStyle.StateFlag.State_Selected) or path == view.drop_on
            lit = hover or focus or path == view.menu_on
            self._outline(painter, rect, colours["on" if on else "card"], colours["accent" if on else "hover" if lit else "line"],
                          2.0 if on else 1.0)
            self._card(painter, view.places(rect, card), card, colours)
        painter.restore()

    @staticmethod
    def _outline(painter: QPainter, rect: QRect, fill: str, line: str, width: float, style=Qt.PenStyle.SolidLine) -> None:
        painter.setPen(QPen(QColor(line), width, style))
        painter.setBrush(QColor(fill))
        half = width / 2
        painter.drawRoundedRect(QRectF(rect).adjusted(half, half, -half, -half), 8, 8)

    def _new(self, painter: QPainter, rect: QRect, colours: Dict[str, str], on: bool, hover: bool) -> None:
        self._outline(painter, rect, colours["on"] if on else "#00000000", colours["accent" if on or hover else "line"],
                      1.5, Qt.PenStyle.SolidLine if on else Qt.PenStyle.DashLine)
        fm, bold = painter.fontMetrics(), self.view.bold()
        top = rect.center().y() - (24 + 10 + 2 * fm.height() + 4) // 2
        self.view.ctx.icons.symbol("plus", force=True, tint="accent").paint(painter, QRect(rect.center().x() - 12, top, 24, 24))
        middle = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        wide = rect.width() - 2 * PAD
        painter.setFont(bold)
        painter.setPen(QColor(colours["fg"]))
        painter.drawText(QRect(rect.x() + PAD, top + 34, wide, fm.height()), middle, "New Pod…")
        painter.setFont(self.view.font())
        painter.setPen(QColor(colours["dim"]))
        painter.drawText(QRect(rect.x() + PAD, top + 38 + fm.height(), wide, fm.height()), middle,
                         fm.elidedText("or drop files here to start one", Qt.TextElideMode.ElideRight, wide))

    def _card(self, painter: QPainter, at: _Places, card: Card, colours: Dict[str, str]) -> None:
        view, icons = self.view, self.view.ctx.icons
        if view.previews:
            self._strip(painter, at.strip, card, colours)
        here = card.is_here
        painter.setOpacity(1.0 if here else 0.45)
        icons.folder_for(card.path).paint(painter, at.icon)
        painter.setOpacity(1.0)

        fm, high = QFontMetrics(view.font()), QFontMetrics(view.font()).height()
        right, left = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        gone = card.info is not None and card.info.state == MISSING
        above = plural(card.links, "link") if card.links or card.info is not None and here else ""
        under = "" if gone else size_text(card.seen) if here and card.size else "" if here else "when last seen" if above else ""
        above = "" if gone else above
        aside = max(fm.horizontalAdvance(above), fm.horizontalAdvance(under))
        first = QRect(at.texts.x(), at.texts.y(), at.texts.width(), high)
        second = first.translated(0, high + 3)
        room = at.texts.width() - (aside + 12 if aside else 0)
        painter.setFont(view.font())
        painter.setPen(QColor(colours["fg"]))
        painter.drawText(first, right, above)
        painter.setPen(QColor(colours["dim"]))
        painter.drawText(second, right, under)
        painter.drawText(second, left, fit(fm, card.about or folder_of(card.path), room))
        painter.setFont(view.bold())
        painter.setPen(QColor(colours["fg" if here else "dim"]))
        painter.drawText(first, left, QFontMetrics(view.bold()).elidedText(card.name, Qt.TextElideMode.ElideRight, room))

        painter.setPen(QPen(QColor(colours["soft"]), 1))
        painter.drawLine(at.strip.left(), at.line, at.strip.right(), at.line)
        painter.setFont(view.font())
        mark, colour, text, button = says(card)
        when = human_time(card.changed) if card.changed and not button else ""
        x = at.foot.x()
        if mark:
            icons.symbol(mark, force=True, tint={"away": "ansi_yellow"}.get(colour, colour)).paint(
                painter, QRect(x, at.foot.center().y() - 7, 16, 16))
            x += 22
        room = at.foot.right() - x - (at.button.width() + 8 if button else 0)
        beside = fm.horizontalAdvance(when) + 12
        if when and fm.horizontalAdvance(text) + beside <= room:          # how it is goes before when it was changed
            painter.setPen(QColor(colours["dim"]))
            painter.drawText(at.foot, right, when)
            room -= beside
        painter.setPen(QColor(colours["dim" if colour == "ok" else colour]))
        painter.drawText(QRect(x, at.foot.y(), room, at.foot.height()), left, fm.elidedText(text, Qt.TextElideMode.ElideRight, room))
        if button:
            over = view.button_under == card.path
            painter.setPen(QPen(QColor(colours["accent" if over else "line"]), 1))
            painter.setBrush(QColor(colours["button"]))
            painter.drawRoundedRect(QRectF(at.button).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
            painter.setPen(QColor(colours["fg"]))
            painter.drawText(at.button, Qt.AlignmentFlag.AlignCenter, button)

    # -- the pictures ------------------------------------------------------------------------
    def _strip(self, painter: QPainter, strip: QRect, card: Card, colours: Dict[str, str]) -> None:
        shown, more = self.view.tiles(card)
        if not shown:
            painter.setPen(QPen(QColor(colours["line"]), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(strip).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            if card.info is not None:
                painter.setPen(QColor(colours["dim"]))
                painter.drawText(strip, Qt.AlignmentFlag.AlignCenter, "Nothing to show" if card.is_here and card.info.items or not card.is_here
                                 else "Drop files here to link them")
            return
        wide = (strip.width() - (TILES - 1) * TILE_GAP) / TILES
        for n in range(len(shown) + bool(more)):
            left, end = round(strip.x() + n * (wide + TILE_GAP)), round(strip.x() + n * (wide + TILE_GAP) + wide)
            tile = QRect(left, strip.y(), end - left, strip.height())
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(tile), 4, 4)
            painter.fillPath(shape, QColor(colours["tile" if n < len(shown) else "more"]))
            if n == len(shown):
                painter.setFont(self.view.bold())
                painter.setPen(QColor(colours["fg" if card.is_here else "dim"]))
                painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, f"+{more:,}")
                continue
            item = shown[n]
            painter.save()
            painter.setClipPath(shape, Qt.ClipOperation.IntersectClip)
            painter.setOpacity(1.0 if card.is_here and item.state != AWAY else 0.45)
            picture = self.view.picture(item) if card.is_here else None
            if picture is not None:
                self._picture(painter, tile, picture, item.entry.category in ("image", "video"))
            else:
                side = 30
                self.view.ctx.icons.for_entry(item.entry).paint(
                    painter, QRect(tile.center().x() - side // 2 + 1, tile.center().y() - side // 2 + 1, side, side))
            painter.restore()

    def _picture(self, painter: QPainter, tile: QRect, picture: QIcon, fills: bool) -> None:
        """``fills``: a photo, cut to the tile. Else (a page, a cover) it stands in it whole."""
        ratio = self.view.devicePixelRatioF()
        pixmap = picture.pixmap(QSize(self.view.picture_side(), self.view.picture_side()), ratio)
        w, h = max(1, pixmap.width()), max(1, pixmap.height())
        room = tile if fills else tile.adjusted(4, 4, -4, -4)
        scale = (max if fills else min)(room.width() / w, room.height() / h)
        if not fills:
            scale = min(scale, 1 / ratio)
        width, height = w * scale, h * scale
        painter.drawPixmap(QRectF(room.x() + (room.width() - width) / 2, room.y() + (room.height() - height) / 2, width, height),
                           pixmap, QRectF(0, 0, w, h))


class _PodDrop(DropSession):
    """Files over the cards: into a Pod that is there, or a new one."""

    def __init__(self, ctx, mime, card_at: Callable[[str], Optional[Card]], start: Callable[[List[str]], None]) -> None:
        super().__init__(ctx, mime)
        self._card, self._start = card_at, start

    def plan(self, folder: Optional[str]) -> Plan:
        if folder == NEW:
            if any("://" in path for path in self.paths):
                return Plan(None, "Only files on this computer can go into a Pod")
            return Plan("link") if self.paths else Plan(None)
        card = self._card(folder) if folder else None
        if card is None:
            return Plan(None)
        return super().plan(folder) if card.is_here else Plan(None, says(card).text)

    def describe(self, folder: Optional[str], plan: Plan) -> str:
        if folder != NEW or plan.op is None:
            return super().describe(folder, plan)
        what = f"“{name_of(self.paths[0])}”" if len(self.paths) == 1 else f"{len(self.paths):,} items"
        return f"Start a Pod with {what}"

    def drop(self, event, folder: Optional[str]) -> bool:
        if folder != NEW:
            return super().drop(event, folder)
        if self._plan_for(event, folder).op is None:
            return False
        event.setDropAction(Qt.DropAction.CopyAction)        # (see DropSession.drop)
        event.accept()
        paths, start = self.paths, self._start
        QTimer.singleShot(0, lambda: start(paths))
        return True


class PodCards(Dragging, QListView):
    picked = Signal()                            # other cards are selected
    opened = Signal(list)                        # paths: double-click, Enter
    pressed_button = Signal(str)                 # path: "Fix…", "Forget it"
    new_wanted = Signal()                        # the last card
    dropped = Signal(list)                       # files to start a new Pod with
    menu_wanted = Signal(object)                 # where on the screen
    shows_columns = False

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.previews = True
        self.waits = lambda: False               # must a click wait, for a double-click? (tab.py: while the panel is closed)
        self.empty_text = ""                     # when there isn't one
        self.menu_on = ""                        # the card a menu is open for
        self.button_under = ""                   # the card whose button the mouse is on
        self.by_keys = False                     # the arrow keys were used: where they are is shown
        self._clicked = ""                       # the card the button went down on last
        self._button_down = ""
        self._on_network: Dict[str, bool] = {}
        self.cards = CardModel(self)
        self.setObjectName("PodCards")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setItemDelegate(_Paint(self))
        self.setModel(self.cards)
        self.setAccessibleName("Pods")
        self._wait = QTimer(self, singleShot=True, timeout=self.picked.emit)
        self.selectionModel().selectionChanged.connect(self._selection_changed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.menu_wanted.emit(self.viewport().mapToGlobal(pos)))
        self.fit()

    # -- what is on show -----------------------------------------------------------------------
    def show_cards(self, cards: List[Card], with_new: bool, empty_text: str = "") -> None:
        """The selected ones stay selected (if they are still there), and the one you are at in view, if it was."""
        selected, current, in_view = self.selected_paths(), self.current_path(), self._in_view(self.viewport().size())
        at = self.verticalScrollBar().value()
        self.empty_text = empty_text
        if self.cards.show_cards(cards, with_new):
            self.select(selected, current, quietly=True)
            self.verticalScrollBar().setValue(at)
            if in_view and self.current_path() == current:
                self.scrollTo(self.currentIndex())
            if self.selected_paths() != selected:
                self.picked.emit()

    def selected_cards(self) -> List[Card]:
        rows = sorted(index.row() for index in self.selectionModel().selectedIndexes())
        return [self.cards.cards[row] for row in rows if row < len(self.cards.cards)]

    def selected_paths(self) -> List[str]:
        return [card.path for card in self.selected_cards()]

    def current_path(self) -> str:
        index = self.currentIndex()
        card = self.cards.card(index)
        return card.path if card is not None else NEW if index.isValid() else ""

    def select(self, paths: List[str], current: str = "", quietly: bool = False) -> None:
        model, flag = self.selectionModel(), self.selectionModel().SelectionFlag
        model.blockSignals(quietly)
        model.clearSelection()
        for path in paths:
            index = self.cards.index_for_path(path)
            if index.isValid():
                model.select(index, flag.Select)
        index = self.cards.index_for_path(current or (paths[-1] if paths else ""))
        if index.isValid():
            model.setCurrentIndex(index, flag.NoUpdate)
            if not quietly:
                self.scrollTo(index)
        model.blockSignals(False)
        self.viewport().update()

    def _in_view(self, size: QSize) -> bool:
        """Is all of the card you are at in view, in a view of this size?"""
        cell = self.visualRect(self.currentIndex())
        return cell.isValid() and cell.top() >= -GAP and cell.bottom() <= size.height() + GAP

    def repaint_card(self, path: str) -> None:
        index = self.cards.index_for_path(path)
        if index.isValid():
            self.viewport().update(self.visualRect(index))

    # -- sizes ---------------------------------------------------------------------------------
    def bold(self) -> QFont:
        font = QFont(self.font())
        font.setBold(True)
        return font

    def _room(self) -> tuple:
        """(The width cards are laid out in, the margin at its right.) Room for the scroll bar is always left, as Qt does:
        nothing moves when it comes. It counts as part of that margin."""
        bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self)
        return self.maximumViewportSize().width() - bar, max(2, MARGIN - bar)

    def least(self) -> int:
        """The width a card needs for its last line, whatever the font."""
        wide = self.fontMetrics().horizontalAdvance
        return max(LEAST, 2 * PAD + 22 + wide("2 originals are missing") + 12 + wide("Today 12:34"))

    def _columns(self) -> int:
        (wide, right), least = self._room(), self.least()
        return max(1, (wide - MARGIN - right + GAP) // (least + GAP))

    def card_height(self) -> int:
        high = self.fontMetrics().height()
        return PAD + (STRIP + 10 if self.previews else 0) + max(ICON, 2 * high + 3) + 11 + self._foot_height() + 10

    def _foot_height(self) -> int:
        return self.fontMetrics().height() + 10

    def fit(self) -> None:
        """As wide as they fit beside each other. (A pixel to spare: Qt starts a new line for one that would end exactly
        at the edge.)"""
        size = QSize(max(1, (self._room()[0] - 1) // self._columns()), self.card_height() + GAP)
        if size != self.gridSize():
            self.setGridSize(size)

    def resizeEvent(self, event) -> None:                    # noqa: N802
        in_view = self._in_view(event.oldSize())
        self.fit()
        super().resizeEvent(event)
        if in_view:
            self.scrollTo(self.currentIndex())

    def changeEvent(self, event) -> None:                    # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self.fit()

    def card_rect(self, cell: QRect) -> QRect:
        """A card in the cell Qt gives it (all cards are as far from the edges as from one another)."""
        columns, (room, right) = self._columns(), self._room()
        column = min(columns - 1, round(cell.x() / max(1, self.gridSize().width())))
        wide = (room - 1 - MARGIN - right - (columns - 1) * GAP) // columns
        return QRect(MARGIN + column * (wide + GAP), cell.y() + GAP - 2, wide, self.card_height())

    def places(self, rect: QRect, card: Card) -> _Places:
        fm = self.fontMetrics()
        inner = rect.adjusted(PAD, PAD, -PAD, -10)
        strip = QRect(inner.x(), inner.y(), inner.width(), STRIP if self.previews else 0)
        y = strip.y() + (STRIP + 10 if self.previews else 0)
        texts_high = 2 * fm.height() + 3
        high = max(ICON, texts_high)
        icon = QRect(inner.x(), y + (high - ICON) // 2, ICON, ICON)
        texts = QRect(icon.right() + 11, y + (high - texts_high) // 2, inner.right() - icon.right() - 10, texts_high)
        line = y + high + 8
        foot = QRect(inner.x(), line + 3, inner.width(), self._foot_height())
        label = says(card).button
        wide = fm.horizontalAdvance(label) + 20 if label else 0
        return _Places(strip, icon, texts, line, foot, QRect(foot.right() - wide + 1, foot.y() + 3, wide, foot.height() - 4))

    # -- what is in them -----------------------------------------------------------------------
    def tiles(self, card: Card) -> tuple:
        """([the items there is a picture of], how many more there are)."""
        info = card.info
        if info is not None and card.is_here:
            items = info.first
            return (items, 0) if len(info.items) <= TILES else (items[:TILES - 1], len(info.items) - TILES + 1)
        if info is not None and info.state == MISSING:
            return [], 0
        items = [PodItem(FileEntry(name, os.path.join(card.path, name), card.path, bool(is_dir)), FOUND)
                 for name, is_dir in card.seen.get("first", ())][:TILES]
        count = card.seen.get("links", 0) + card.seen.get("own", 0)
        return (items, 0) if count <= TILES else (items[:TILES - 1], count - TILES + 1)

    def picture_side(self) -> int:
        """What thumbnails are asked for: enough for the widest a tile gets."""
        return 160

    def picture(self, item: PodItem) -> Optional[QIcon]:
        """Its thumbnail, if it has one and is ready. (It comes by itself later.)"""
        e, path = item.entry, item.original or item.entry.path
        if e.is_dir or item.state == AWAY or e.cloud == cloud.ONLINE or not self.ctx.thumbnails.handles(e.ext):
            return None                                      # (a cloud-only file would be downloaded for it)
        if not self.ctx.settings.get("thumbnails.network", True):
            there = self._on_network.get(item.folder)
            if there is None:
                there = self._on_network[item.folder] = self.ctx.commands.is_network_location(path)
            if there:
                return None
        pod = e.parent
        return self.ctx.thumbnails.get(path, e.mtime, self.picture_side(), e.size, lambda: self.repaint_card(pod),
                                       lambda: self._on_show(pod), (id(self), pod, path))

    def _on_show(self, path: str) -> bool:
        index = self.cards.index_for_path(path)
        return self.isVisible() and index.isValid() and self.visualRect(index).intersects(self.viewport().rect())

    # -- the mouse and the keys ------------------------------------------------------------------
    def _button_at(self, pos: QPoint) -> str:
        index = self.indexAt(pos)
        card = self.cards.card(index)
        if card is None or not says(card).button:
            return ""
        return card.path if self.places(self.card_rect(self.visualRect(index)), card).button.contains(pos) else ""

    def indexAt(self, pos: QPoint) -> QModelIndex:           # noqa: N802
        """(What is between the cards belongs to none.)"""
        index = super().indexAt(pos)
        return index if index.isValid() and self.card_rect(self.visualRect(index)).contains(pos) else QModelIndex()

    def mousePressEvent(self, event) -> None:                # noqa: N802
        pos = event.position().toPoint()
        self.by_keys = False
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()                                   # (the menu is about the card under the mouse, picked or not)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._button_down = self._button_at(pos)
            index = self.indexAt(pos)
            card = self.cards.card(index)
            self._clicked = card.path if card is not None else NEW if index.isValid() else ""
            if self._button_down or self._clicked == NEW:
                event.accept()                               # (these select nothing)
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:              # noqa: N802
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            down, self._button_down = self._button_down, ""
            if down:
                if self._button_at(pos) == down:
                    self.pressed_button.emit(down)
                return
            if self._clicked == NEW:
                if self.indexAt(pos) == self.cards.index_for_path(NEW):
                    self.new_wanted.emit()
                return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:          # noqa: N802
        """(The first click may have moved the cards: it is the one that was clicked that is meant.)"""
        self._wait.stop()
        if event.button() == Qt.MouseButton.LeftButton and self._clicked not in ("", NEW) and not self._button_down:
            self.opened.emit([self._clicked])
        event.accept()

    def mouseMoveEvent(self, event) -> None:                 # noqa: N802
        pos = event.position().toPoint()
        under = self._button_at(pos)
        if under != self.button_under:
            before, self.button_under = self.button_under, under
            for path in filter(None, (before, under)):
                self.repaint_card(path)
        new = self._on_new(pos)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if under or new else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def _on_new(self, pos: QPoint) -> bool:
        index = self.indexAt(pos)
        return index.isValid() and self.cards.card(index) is None

    def keyPressEvent(self, event) -> None:                  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.current_path() == NEW and not self.selected_paths():
                self.new_wanted.emit()
            elif self.selected_paths():
                self.opened.emit(self.selected_paths())
            return
        if key == Qt.Key.Key_Escape and self.selected_paths():
            self.clearSelection()
            return
        self.by_keys = True
        super().keyPressEvent(event)

    def _selection_changed(self, *_changed) -> None:
        self.viewport().update()
        if self.selected_paths() and self.waits() and QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._wait.start(min(OPEN_AFTER, QApplication.doubleClickInterval()))
        else:
            self._wait.stop()
            self.picked.emit()

    # -- files dragged over them (views/dragging.py) ----------------------------------------------
    @property
    def drop_on(self) -> Optional[str]:
        return self._drop_on

    def _drop_session(self, mime) -> DropSession:
        return _PodDrop(self.ctx, mime, lambda path: self.cards.card(self.cards.index_for_path(path)), self.dropped.emit)

    def drop_target(self, pos: QPoint) -> tuple:
        card = self.cards.card(self.indexAt(pos))
        path = card.path if card is not None else NEW
        index = self.cards.index_for_path(path)
        return path, index if index.isValid() else None

    def _drop_rect(self) -> Optional[QRect]:
        if self._drop_on is None:
            return None
        rect = self.visualRect(self.cards.index_for_path(self._drop_on)) if self._drop_on else QRect()
        return rect if rect.isValid() else self.viewport().rect()

    def dropEvent(self, event) -> None:                      # noqa: N802
        session = self._drop = self._drop or self._drop_session(event.mimeData())
        dest, _index = self.drop_target(event.position().toPoint())
        self._end_drop()
        if session.drop(event, dest) and event.source() is None:
            self.window().activateWindow()

    def startDrag(self, _supported_actions) -> None:         # noqa: N802
        """(The cards stay where they are.)"""

    # -- nothing there -----------------------------------------------------------------------------
    def paintEvent(self, event) -> None:                     # noqa: N802
        super().paintEvent(event)
        if self.empty_text and not self.cards.rowCount():
            painter = QPainter(self.viewport())
            painter.setPen(QColor(card_colours(self.ctx.theme.palette)["dim"]))
            painter.drawText(self.viewport().rect().adjusted(24, 24, -24, -24),
                             int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.empty_text)
            painter.end()
