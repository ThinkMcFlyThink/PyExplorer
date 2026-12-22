"""
Cells drawn here instead of by Qt's style: the same picture, several times faster.

    CellDelegate(view, ctx)          for any list: what its model says - text, icon, tick box, colour, font, alignment -
                                     as Qt's own delegate shows it. Every list with columns has it (ui/columns.py);
                                     the file views' FileDelegate (delegate.py) and delegates that add something to a cell
                                     (a bar, a frame) are made from it.
    PercentDelegate(view, ctx)       a column with a share of something: a bar and the number
    path_columns(view, (1, 3))       those columns of such a list hold paths: what doesn't fit goes from their start, and
                                     the tooltip has all of it (ui/elided_label.py does the same for labels)
    right_columns(item, (2, 3))      those of a QTreeWidget's item hold numbers

Qt's own item drawing goes through the style sheet's style for every cell, on every frame: 60 - 90 us a cell, so a
list that fills the window took 10 - 20 ms, too much for 60 pictures a second. Here the style is asked where a
cell's icon and text go once per size of cell, the background is drawn as the theme's "::item" rules would, and
icons and texts are kept as they were drawn (a text shortened, with its shaping done).

Colour themes only: the "system" theme's look comes from the native style, so Qt draws it - and so it does anything
unusual (a disabled cell, several lines in one, a picture that isn't an icon). tests/test_gui.py and
tests/test_cells.py compare the two pictures.
"""
from __future__ import annotations

from typing import Callable, Dict, Iterable, NamedTuple, Optional

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QIcon, QPainter, QPixmap, QStaticText, QTextLayout,
                           QTextOption)
from PySide6.QtWidgets import (QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QToolTip,
                               QTreeWidgetItem)

from ..elided_label import fit
from ..icon_cache import IconCache
from ..safe_text import plain_tip

_WRAP = QStyleOptionViewItem.ViewItemFeature.WrapText
_CLIP_INTERSECT = Qt.ClipOperation.IntersectClip
_ALIGN_CENTER = Qt.AlignmentFlag.AlignCenter
_ICON_NORMAL, _ICON_SELECTED = QIcon.Mode.Normal, QIcon.Mode.Selected
_ICON_ON, _ICON_OFF = QIcon.State.On, QIcon.State.Off
_DISPLAY, _DECORATION, _CHECKED = Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.DecorationRole, Qt.ItemDataRole.CheckStateRole
_ALIGNMENT, _FONT, _FOREGROUND = Qt.ItemDataRole.TextAlignmentRole, Qt.ItemDataRole.FontRole, Qt.ItemDataRole.ForegroundRole
# Flags as plain numbers: a test on Qt's enum flags costs ~1 us in Python, on an int 0.06.
SELECTED_I, MOUSE_OVER_I, ACTIVE_I, ENABLED_I, OPEN_I, CHILDREN_I = (
    f.value for f in (QStyle.StateFlag.State_Selected, QStyle.StateFlag.State_MouseOver, QStyle.StateFlag.State_Active,
                      QStyle.StateFlag.State_Enabled, QStyle.StateFlag.State_Open, QStyle.StateFlag.State_Children))
_HALIGN = Qt.AlignmentFlag.AlignHorizontal_Mask.value
_VCENTER_I, _BOTTOM_I, _TOP_I = (f.value for f in (Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignBottom, Qt.AlignmentFlag.AlignTop))
_RIGHT_I, _HCENTER_I = Qt.AlignmentFlag.AlignRight.value, Qt.AlignmentFlag.AlignHCenter.value
LEFT_MIDDLE, RIGHT_MIDDLE, CENTRE = Qt.AlignmentFlag.AlignLeft.value | _VCENTER_I, _RIGHT_I | _VCENTER_I, _HCENTER_I | _VCENTER_I
PERCENT_ROLE = Qt.ItemDataRole.UserRole + 11                 # a share, 0 to 1 (PercentDelegate)
_TICKS = {0: QStyle.StateFlag.State_Off, 1: QStyle.StateFlag.State_NoChange, 2: QStyle.StateFlag.State_On}     # (of Qt.CheckState)
_TEXTS = 4000                            # shortened / wrapped texts remembered per list
_SIZES = 64                              # sizes of cells whose layout is remembered
_MARGIN = 4                              # px a cell keeps free on each side of its text, about


class Colours(NamedTuple):
    """The theme's, for what a cell is made of."""
    select: QColor
    select_inactive: QColor
    select_fg: QColor
    fg: QColor
    dim: QColor
    hover: QColor


class Layout(NamedTuple):
    """Where things go in a cell of one size, seen from its top left corner."""
    icon: QRect
    text: QRect
    tick: QRect
    align: int
    elide: Qt.TextElideMode
    wrap: bool
    path: bool                           # shortened at its start (path_columns)
    line_height: float
    spills: bool                         # its icon or text can reach outside the cell


class Face(NamedTuple):
    """A font a cell is written in, with what is asked of it all the time."""
    font: QFont
    metrics: QFontMetrics
    line: int                            # px: the height of a line
    key: str


def _face(font: QFont, key: str) -> Face:
    return Face(font, QFontMetrics(font), round(QFontMetricsF(font).height()), key)


def _clip_to(painter: QPainter, rect: QRect) -> None:
    """Clip to a cell, within any clip already set (a Tree row's indent). Replacing is
    a third of the cost of intersecting, and the same when there was no clip (the paint
    event's own area is kept apart, as the system clip)."""
    if painter.hasClipping():
        painter.setClipRect(rect, _CLIP_INTERSECT)
    else:
        painter.setClipRect(rect)


class CellDelegate(QStyledItemDelegate):
    def __init__(self, view: QAbstractItemView, ctx) -> None:
        super().__init__(view)
        self._view, self.ctx = view, ctx
        # The theme's "::item" rules: round corners, and lit up under the mouse, in trees and lists. Not in tables.
        self._radius = 0.0 if isinstance(view, QTableView) else 3.0
        self.paths: Dict[int, Qt.TextElideMode] = {}         # columns that hold paths (path_columns)
        self._layouts: Dict[tuple, Layout] = {}
        self._texts: dict = {}               # (text, width...) -> what is drawn: shortened / wrapped
        self._faces: dict = {}
        self._colours: Optional[Colours] = None
        self._colours_for: Optional[dict] = None
        # Icons as drawn: QIcon.paint() calls back into Python for our painted icons on every
        # frame; the pixmap it would draw is kept here instead (thumbnails count by their bytes).
        self._pixmaps = IconCache(32 * 1024 * 1024, min_cost=1024)

    def reset_caches(self) -> None:
        """The theme, font or zoom changed: work the layouts and colours out again."""
        self._layouts.clear()
        self._texts.clear()
        self._faces.clear()
        self._pixmaps.clear()
        self._colours_for = None

    def colours(self) -> Colours:
        palette = self.ctx.theme.palette
        if self._colours_for is not palette:             # (another theme or font: it comes with a new one)
            self.reset_caches()
            self._colours_for = palette
            self._colours = Colours(*(QColor(palette.get(name, usual)) for name, usual in (
                ("select", "#2b4a7a"), ("select_inactive", "#3a3f4a"), ("select_fg", "#ffffff"), ("fg", "#d0d0d0"),
                ("fg_dim", "#888888"), ("hover", "#333333"))))
        return self._colours

    # -- any list's cells --------------------------------------------------------------------
    def paint(self, painter: QPainter, option, index) -> None:
        state = option.state.value
        if not (state & ENABLED_I and self.ctx.theme.name != "system" and self._paint(painter, option, index, state)):
            super().paint(painter, option, index)

    def _paint(self, painter: QPainter, option, index, state: int) -> bool:
        """False: something Qt has to draw."""
        data = index.model().data
        text, icon, tick = data(index, _DISPLAY), data(index, _DECORATION), data(index, _CHECKED)
        if type(text) is not str:
            text = "" if text is None else self.displayText(text, option.locale)        # (a number: as Qt writes it)
        if "\n" in text or not (icon is None or isinstance(icon, QIcon)):
            return False
        colours = self.colours()
        if state & SELECTED_I:
            active = state & ACTIVE_I
            fill, ink = (colours.select, colours.select_fg) if active else (colours.select_inactive, colours.fg)
        else:
            fill = colours.hover if state & MOUSE_OVER_I and self._radius else None
            ink = data(index, _FOREGROUND)
            if type(ink) is not QColor:
                ink = colours.fg if ink is None else QBrush(ink).color()
        rect, font, key_of_font = option.rect, data(index, _FONT), ""
        if font is None:
            font, metrics = option.font, option.fontMetrics
        else:
            font, metrics, _line, key_of_font = self._own_face(font, option.font)
        align = data(index, _ALIGNMENT)
        size = None
        if icon is not None:                                 # (one smaller than there is room for takes only its size)
            size = option.decorationSize
            size = self._icon_size(icon, size.width(), size.height())
        key = (rect.width(), rect.height(), size, tick is None, align if align is None else int(align), metrics.height(), not text,
               self.paths.get(index.column()) if self.paths else None)
        layout = self._layouts.get(key) or self._lay_out(key, rect, index, lambda: option)
        self._draw(painter, rect, rect, layout, state, fill, text, icon, ink, font, metrics, key_of_font, tick)
        return True

    def _own_face(self, font: QFont, usual: QFont) -> Face:
        """A cell's own font (bold...), with what it doesn't say as in the rest of the list."""
        key = font.key()
        found = self._faces.get(key)
        if found is None:
            found = self._faces[key] = _face(font.resolve(usual), key)
        return found

    def _icon_size(self, icon: QIcon, width: int, height: int) -> tuple:
        key = ("size", icon.cacheKey(), width, height)
        found = self._pixmaps.get(key)
        if found is None:
            size = icon.actualSize(QRect(0, 0, width, height).size())
            found = self._pixmaps.put(key, (min(width, size.width()), min(height, size.height())))
        return found

    # -- for delegates that draw (part of) a cell themselves ---------------------------------
    def background(self, painter: QPainter, option, index) -> None:
        """What is behind a cell: selected, or under the mouse."""
        state = option.state.value
        if self.ctx.theme.name != "system":
            colours = self.colours()
            if state & SELECTED_I:
                self._fill(painter, option.rect, colours.select if state & ACTIVE_I else colours.select_inactive)
            elif state & MOUSE_OVER_I and self._radius:
                self._fill(painter, option.rect, colours.hover)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text, opt.icon = "", QIcon()
        self._view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, self._view)

    def face(self, bold: bool = False, italic: bool = False, struck: bool = False, scale: float = 1.0) -> Face:
        """The list's font, as asked."""
        self.colours()                                       # (another font: what is remembered goes)
        key = (bool(bold), bool(italic), bool(struck), scale)
        found = self._faces.get(key)
        if found is None:
            font = QFont(self._view.font())
            font.setBold(key[0] or font.bold())
            font.setItalic(key[1])
            font.setStrikeOut(key[2])
            if scale != 1.0:
                font.setPointSizeF(max(7.0, (font.pointSizeF() if font.pointSizeF() > 0 else 9.0) * scale))
            found = self._faces[key] = _face(font, f"{key}")
        return found

    def write(self, painter: QPainter, box: QRect, text: str, ink: QColor, face: Face, align: int = LEFT_MIDDLE,
              elide=Qt.TextElideMode.ElideRight) -> int:
        """One line of text in ``box``, shortened to fit. Returns how wide it is."""
        painter.setPen(ink)
        painter.setFont(face.font)
        static, wide = self._static(face.font, face.metrics, text, box.width(), elide, align & _HALIGN, face.key, False)
        painter.drawStaticText(QPointF(box.left(), box.top() + (box.height() - face.line) // 2), static)
        return wide

    def icon(self, painter: QPainter, icon: QIcon, rect: QRect) -> None:
        self._draw_icon(painter, icon, QRect(0, 0, rect.width(), rect.height()), rect.x(), rect.y(), _ICON_NORMAL, _ICON_OFF)

    # -- columns with paths ------------------------------------------------------------------
    def initStyleOption(self, option, index) -> None:          # noqa: N802
        super().initStyleOption(option, index)
        mode = self.paths.get(index.column()) if self.paths else None
        if mode is None:
            return
        option.textElideMode = mode
        option.features &= ~_WRAP
        if self.ctx.theme.name == "system" and option.rect.width() > 0:      # (drawn by Qt, which knows nothing of paths)
            room = self._view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, self._view).width()
            option.text = fit(option.fontMetrics, option.text, room - 2 * _MARGIN, mode)

    def helpEvent(self, event, view, option, index) -> bool:   # noqa: N802
        if index.column() in self.paths and event.type() == QEvent.Type.ToolTip and not index.data(Qt.ItemDataRole.ToolTipRole):
            text = str(index.data(_DISPLAY) or "")
            if text and view.fontMetrics().horizontalAdvance(text) > option.rect.width() - 2 * _MARGIN:
                QToolTip.showText(event.globalPos(), plain_tip(text), view)
                return True
        return super().helpEvent(event, view, option, index)

    # -- the pieces --------------------------------------------------------------------------
    def _lay_out(self, key: tuple, rect: QRect, index, make_option: Callable[[], QStyleOptionViewItem]) -> Layout:
        """Where a cell's icon and text go, as Qt's style lays it out: asked once per ``key``, then remembered."""
        view, sub = self._view, QStyle.SubElement
        opt = QStyleOptionViewItem(make_option())
        opt.rect = rect                              # (an indented cell: the part right of the indent)
        self.initStyleOption(opt, index)
        style, origin = view.style(), rect.topLeft()
        icon, text, tick = (style.subElementRect(which, opt, view).translated(-origin) for which in (
            sub.SE_ItemViewItemDecoration, sub.SE_ItemViewItemText, sub.SE_ItemViewItemCheckIndicator))
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, view) + 1
        text = text.adjusted(margin, 0, -margin, 0)
        # Can the icon or the text's box reach outside the cell? (A column narrower than
        # the icon, or than a Tree row's indent.) Then the cell is always clipped.
        cell = QRect(0, 0, rect.width(), rect.height())
        spills = rect.width() <= 0 or not opt.icon.isNull() and not cell.contains(icon) or \
            text.width() > 0 and not cell.contains(text) or \
            bool(opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator) and not cell.contains(tick)
        layout = Layout(icon, text, tick, opt.displayAlignment.value, opt.textElideMode, bool(opt.features & _WRAP),
                        index.column() in self.paths, QFontMetricsF(opt.font).height(), spills)
        if len(self._layouts) > _SIZES:
            self._layouts.clear()
        self._layouts[key] = layout
        return layout

    def _draw(self, painter: QPainter, rect: QRect, content: QRect, layout: Layout, state: int, fill: Optional[QColor],
              text: str, icon: Optional[QIcon], ink: QColor, font: QFont, fm: QFontMetrics, font_key: str = "",
              tick=None) -> None:
        """One cell: its background (all of ``rect``), and what is in it (laid out in ``content``)."""
        icon_rect, text_rect, tick_rect, align, elide, wrap, path, line_height, spills = layout
        painter.save()
        # Nothing leaves the cell, as with Qt's own drawing (its style clips each cell): a name
        # in a column too narrow for it, a Tree row's icon when the column is narrower than its
        # indent, text a little wider than measured at 125% / 150%. Spilling into the next
        # column, it overlapped that column's text - or was cut off by its row background.
        # (Clipped only when something could spill: clipping every cell cost ~10% of a repaint.)
        if spills:
            _clip_to(painter, rect)
        if fill is not None:
            self._fill(painter, rect, fill)
        x, y = content.x(), content.y()
        if tick is not None:
            painter.drawPixmap(tick_rect.translated(x, y).adjusted(-1, -1, 1, 1), self._tick(painter, tick, tick_rect))
        if icon is not None:
            self._draw_icon(painter, icon, icon_rect, x, y, _ICON_SELECTED if state & SELECTED_I else _ICON_NORMAL,
                            _ICON_ON if state & OPEN_I else _ICON_OFF)
        if text:
            painter.setPen(ink)
            painter.setFont(font)
            box = text_rect.translated(x, y)
            if wrap:
                if not spills:
                    _clip_to(painter, rect)
                self._draw_wrapped(painter, font, fm, text, box, align, elide, font_key)
            else:
                # Placed as Qt's style places it: the line's box (whole pixels) aligned in the text
                # rect, the text at its top - not centred with fractional metrics (on a 2x screen
                # that put the text half a pixel lower than Qt does). Drawn as a QStaticText: its
                # shaping is kept, so drawing it again costs a third of drawText.
                whole = round(line_height)
                if align & _VCENTER_I:
                    top = box.top() + (box.height() - whole) // 2
                elif align & _BOTTOM_I:
                    top = box.top() + box.height() - whole
                else:
                    top = box.top()
                # (Right-aligned or centred: placed by the text's own layout across the box, as
                # Qt's style does - with fractional widths at 125% / 150% that differs from
                # "box width minus text width" by part of a pixel.)
                static, natural = self._static(font, fm, text, box.width(), elide, align & _HALIGN, font_key, path)
                if not spills and natural * 1.1 + 1 >= box.width():      # (near the edge: may reach past it)
                    _clip_to(painter, rect)
                painter.drawStaticText(QPointF(box.left(), top), static)
        painter.restore()

    def _fill(self, painter: QPainter, rect: QRect, colour: QColor) -> None:
        if self._radius:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawRoundedRect(QRectF(rect), self._radius, self._radius)
        else:
            painter.fillRect(rect, colour)

    def _draw_icon(self, painter, icon: QIcon, rect: QRect, x: int, y: int, mode, state) -> None:
        """What QIcon.paint(painter, rect, AlignCenter, mode, state) draws - the icon at its
        actual size, centred, at the screen's pixel density - from a pixmap kept for it."""
        device = painter.device()
        dpr = device.devicePixelRatioF() if device is not None else 1.0
        key = (icon.cacheKey(), rect.width(), rect.height(), mode, state, dpr)
        found = self._pixmaps.get(key)
        if found is None:
            size = icon.actualSize(rect.size(), mode, state)
            target = QStyle.alignedRect(Qt.LayoutDirection.LeftToRight, _ALIGN_CENTER, size, QRect(QPoint(0, 0), rect.size()))
            pixmap = icon.pixmap(target.size(), dpr, mode, state)
            found = (target, pixmap)                  # (seen from the corner of ``rect``, which can be anywhere in a cell)
            self._pixmaps.put(key, found, pixmap.width() * pixmap.height() * 4)
        target, pixmap = found
        if not pixmap.isNull():
            painter.drawPixmap(target.translated(x + rect.x(), y + rect.y()), pixmap)

    def _tick(self, painter, tick, rect: QRect) -> QPixmap:
        """The tick box as the theme draws it. (With a pixel around it: its smooth corners reach a little outside.)"""
        value = getattr(tick, "value", tick)
        dpr = painter.device().devicePixelRatioF()
        key = ("tick", value, rect.width(), rect.height(), dpr)
        found = self._pixmaps.get(key)
        if found is None:
            found = QPixmap((rect.size() + QSize(2, 2)) * dpr)
            found.setDevicePixelRatio(dpr)
            found.fill(Qt.GlobalColor.transparent)
            opt = QStyleOptionViewItem()
            opt.initFrom(self._view)
            opt.rect = QRect(QPoint(1, 1), rect.size())
            opt.state = QStyle.StateFlag.State_Enabled | _TICKS[value]
            p = QPainter(found)
            self._view.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck, opt, p, self._view)
            p.end()
            self._pixmaps.put(key, found)
        return found

    def _static(self, font, fm, text: str, width: int, mode, halign: int, font_key: str, path: bool) -> tuple:
        """(QStaticText, its measured width) of ``text`` shortened to ``width``, aligned in that
        width (``halign``: Qt alignment flags as a number; 0 = left). Remembered: the shortening and
        the text's shaping are done once, not on every frame."""
        key = (text, width, mode, halign, font_key, path)
        found = self._texts.get(key)
        if found is None:
            shown = text if fm.horizontalAdvance(text) <= width else fit(fm, text, width, mode) if path else \
                fm.elidedText(text, mode, width)
            static = QStaticText(shown)
            static.setTextFormat(Qt.TextFormat.PlainText)
            static.setPerformanceHint(QStaticText.PerformanceHint.ModerateCaching)
            if halign & (_RIGHT_I | _HCENTER_I) and width > 0:
                option = QTextOption(Qt.AlignmentFlag(halign))
                option.setWrapMode(QTextOption.WrapMode.ManualWrap)
                static.setTextWidth(width)
                static.setTextOption(option)
            found = (static, fm.horizontalAdvance(shown))
            self._remember(key, found)
        return found

    def _remember(self, key: tuple, text) -> None:
        if len(self._texts) > _TEXTS:
            self._texts.clear()
        self._texts[key] = text

    def _draw_wrapped(self, painter, font, fm, text: str, box: QRect, align: int, elide, font_key: str = "") -> None:
        """Icons view: the name in as many lines as fit, the last one shortened - as Qt does it.
        Each line is a QStaticText, kept with the layout (shaped once, not on every frame)."""
        key = ("wrap", text, box.width(), box.height(), align, elide, fm.height(), font_key)
        rows = self._texts.get(key)
        if rows is None:
            rows = []
            option = QTextOption(Qt.AlignmentFlag(align & _HALIGN))
            option.setWrapMode(QTextOption.WrapMode.NoWrap)
            for y, height, row in _wrap(font, fm, text, box.width(), box.height(), align, elide):
                static = QStaticText(row)
                static.setTextFormat(Qt.TextFormat.PlainText)
                static.setTextWidth(box.width())         # aligned within the width by its own layout,
                static.setTextOption(option)              # exactly as Qt's style lays the line out
                rows.append((y, static))
            self._remember(key, rows)
        left, top = box.left(), box.top()
        for y, static in rows:
            painter.drawStaticText(QPointF(left, top + y), static)


def _wrap(font, fm, text: str, width: int, height: int, align: int, elide) -> list:
    """[(y in the box, line height, text)]: the lines Qt's style shows for ``text`` in a
    ``width`` x ``height`` box (QCommonStyle's viewItemTextLayout + calculateElidedText):
    wrapped at words, as many as fit; the last one shown, if more text follows, keeps its
    wrapped text plus "..." (shortened further only if that doesn't fit); centred."""
    centred = bool(align & _VCENTER_I)
    layout = QTextLayout(text, font)
    opt = QTextOption()
    opt.setWrapMode(QTextOption.WrapMode.WordWrap)
    layout.setTextOption(opt)
    layout.beginLayout()
    lines = []
    used = 0.0
    last_visible = -1
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        line.setPosition(QPointF(0, used))
        used += line.height()
        lines.append((line.textStart(), line.textLength(), line.height(), line.naturalTextWidth()))
        if centred and used + line.height() > height:       # the next one wouldn't fit
            last_visible = len(lines) - 1 if layout.createLine().isValid() else -1
            break
    layout.endLayout()
    block = int(round(used))
    top = (height - block) // 2 if centred else 0 if align & _TOP_I else height - block
    rows = []
    y = 0.0
    for i, (start, length, line_height, natural) in enumerate(lines):
        shown = text[start:start + length]
        row_top = y
        y += line_height
        last = i == last_visible
        if natural <= width and i + 1 < len(lines) and y + lines[i + 1][2] / 2 + top > height:
            last = True                                 # less than half of the next line would show
        if natural > width or last:
            shown = fm.elidedText(shown + "\u2026" if last else shown, elide, width)
        rows.append((top + row_top, line_height, shown.rstrip(" ")))     # (centred without its trailing space)
        if y + top >= height - 1 or last:
            break
    return rows


def right_columns(item: QTreeWidgetItem, columns: Iterable[int]) -> None:
    """Numbers, one below the other. (Their titles as well: ``tree.headerItem()``.)"""
    for column in columns:
        item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)


def path_columns(view: QAbstractItemView, columns: Iterable[int], mode=Qt.TextElideMode.ElideLeft) -> None:
    """Those columns of ``view`` hold paths ("2024/IMG_0042.JPG" too; with ``mode`` RIGHT: text with paths in it).
    ``view`` has a CellDelegate already (manage_columns gives it one)."""
    view.itemDelegate().paths.update({column: mode for column in columns})


class PercentDelegate(CellDelegate):
    """A column with a share of something (PERCENT_ROLE): a bar and the number. (Square, like the treemap.)"""

    def reset_caches(self) -> None:
        super().reset_caches()
        self._inks: Optional[tuple] = None

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        share = max(0.0, min(1.0, index.data(PERCENT_ROLE) or 0.0))
        bar = option.rect.adjusted(4, 4, -4, -4)
        face = self._label(bar.height())
        if self._inks is None:
            palette = self.ctx.theme.palette
            full = QColor(palette.get("accent", "#3d8ee8"))
            full.setAlphaF(0.75)
            self._inks = QColor(palette.get("border", "#444444")), full, QColor(palette.get("fg", "#dddddd"))
        empty, full, ink = self._inks
        painter.save()
        painter.fillRect(bar, empty)
        painter.fillRect(QRect(bar.left(), bar.top(), round(bar.width() * share), bar.height()), full)
        room, text = bar.adjusted(6, 0, -6, 0), f"{share * 100:.1f} %"
        if face.metrics.horizontalAdvance(text) > room.width():
            text = f"{share * 100:.0f} %"
        self.write(painter, room, text, ink, face, RIGHT_MIDDLE)
        painter.restore()

    def _label(self, height: int) -> Face:
        """The number's font: smaller than the list's, so that it sits in the bar with a pixel above and below it."""
        scale = 0.85
        face = self.face(scale=scale)
        while face.line > height - 2 and scale > 0.5:
            scale -= 0.05
            face = self.face(scale=scale)
        return face
