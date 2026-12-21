"""
ViewBehaviour - everything the file views have in common.

Mixed into QTreeView / QListView subclasses (see details.py, grids.py).
A view talks to its owner (the tab) only through this small "host"
interface, so views can be reused or swapped freely:

    host.on_view_activate(entries, new_tab)     host.on_view_context_menu(global_pos, entries)
    host.on_view_selection_changed()            host.on_view_zoom(delta)
    host.on_view_type(text)                     host.on_view_focus()
    host.on_view_sort(column_id)                host.current_folder  (str | None)
    host.go_back() / host.go_forward()          host.on_view_heading(title)      (fold or unfold a group)

A folder can be shown in groups (core/grouping.py). Their headings are rows of the model, but stand for no file:
``entry_at`` says None for them, so everything that asks "which item is this" treats them as empty space.
A heading starts at the left edge, and the items under it move right just far enough that each starts under
the first letter of its title (``group_indent``: their icon and name; in Tree, their arrows too).
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QDrag, QFont, QFontMetrics, QFontMetricsF, QIcon, QPainter, QPalette, QPen,
                           QRegion, QStaticText, QTextLayout, QTextOption, QTransform)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QLineEdit, QListView, QStyle,
                               QStyledItemDelegate,
                               QStyleOptionViewItem, QToolTip)

from ...core import gestures
from ...core.fileinfo import FileEntry
from ...core.grouping import is_heading
from ...core.paths import outermost
from .. import eject_button, symbols
from ..drag import DropHint, DropSession, drag_picture, has_files
from ..models.file_model import paths_to_mime

SEL = QItemSelectionModel.SelectionFlag
# FileDelegate.paint runs for every visible cell on every repaint: its flags are worked out once, here.
_HAS_FOCUS = QStyle.StateFlag.State_HasFocus
_SELECTED = QStyle.StateFlag.State_Selected
_NO_FOCUS = ~_HAS_FOCUS
_NO_FOCUS_HOVER = ~(_HAS_FOCUS | QStyle.StateFlag.State_MouseOver)
_MOUSE_OVER = QStyle.StateFlag.State_MouseOver
_ACTIVE = QStyle.StateFlag.State_Active
_ENABLED = QStyle.StateFlag.State_Enabled
_OPEN = QStyle.StateFlag.State_Open
_WRAP = QStyleOptionViewItem.ViewItemFeature.WrapText
_HAS_TEXT = QStyleOptionViewItem.ViewItemFeature.HasDisplay
_HAS_ICON = QStyleOptionViewItem.ViewItemFeature.HasDecoration
_ALTERNATE = QStyleOptionViewItem.ViewItemFeature.Alternate
_TEXT, _HIGHLIGHTED_TEXT = QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText
_COLOUR_GROUPS = (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled)
_ALIGN_CENTER = Qt.AlignmentFlag.AlignCenter
_HALIGN = int(Qt.AlignmentFlag.AlignHorizontal_Mask)
_ICON_NORMAL, _ICON_SELECTED = QIcon.Mode.Normal, QIcon.Mode.Selected
_ICON_ON, _ICON_OFF = QIcon.State.On, QIcon.State.Off
_TEXT_CACHE = 4000                  # shortened / wrapped names remembered per view
_CLIP_INTERSECT = Qt.ClipOperation.IntersectClip


def _clip_to(painter: QPainter, rect: QRect) -> None:
    """Clip to a cell, within any clip already set (a Tree row's indent). Replacing is
    a third of the cost of intersecting, and the same when there was no clip (the paint
    event's own area is kept apart, as the system clip)."""
    if painter.hasClipping():
        painter.setClipRect(rect, _CLIP_INTERSECT)
    else:
        painter.setClipRect(rect)
# The same flags as plain numbers: a test on Qt's enum flags costs ~1 us in Python, on an int 0.06.
_SELECTED_I, _MOUSE_OVER_I, _ACTIVE_I, _ENABLED_I, _OPEN_I = (
    f.value for f in (_SELECTED, _MOUSE_OVER, _ACTIVE, _ENABLED, _OPEN))
_VCENTER_I, _BOTTOM_I = Qt.AlignmentFlag.AlignVCenter.value, Qt.AlignmentFlag.AlignBottom.value
_TOP_I = Qt.AlignmentFlag.AlignTop.value
_RIGHT_I, _HCENTER_I = Qt.AlignmentFlag.AlignRight.value, Qt.AlignmentFlag.AlignHCenter.value


class CellRect:
    """What a delegate's extras read of a style option - its rect - for views drawing their own cells."""
    __slots__ = ("rect",)

    def __init__(self, rect: QRect) -> None:
        self.rect = rect


class FileDelegate(QStyledItemDelegate):
    """Draws items, with three small touches:
    * full-row hover highlight in the Details table, and no dotted focus boxes;
    * inline rename pre-selects the name without its extension;
    * views with a fixed cell size (List, Icons) get EVERY item at that size.
      Those views use Qt's "uniform item sizes" speed-up, which measures ONE
      item and uses its size for all. Entries stream in unsorted, so that one
      could be any file: a long name made every item wider than its column
      (overlapping the next column), a short one made them narrower."""

    def sizeHint(self, option, index):
        view = self.parent()
        fixed = getattr(view, "fixed_item_size", None)
        size = fixed(index) if fixed is not None else None
        if size is not None:
            return size
        size = super().sizeHint(option, index)
        if index.column() == 0 and view.group_indent:
            size = QSize(size.width() + view.group_indent, size.height())
        if getattr(view, "mode", "") == "tree":                  # (rows as tall as in Details: ViewBehaviour.row_height)
            return QSize(size.width(), view.row_height())
        extra = view.extra_row_space() if hasattr(view, "extra_row_space") else 0
        return QSize(size.width(), size.height() + extra) if extra else size

    def __init__(self, view) -> None:
        super().__init__(view)
        # Read once: paint() runs for every visible cell, and looking up an attribute
        # a Qt object doesn't have (full_row_hover on most views) is slow in PySide.
        self._view = view
        self._full_row = bool(getattr(view, "full_row_hover", False))
        # Views with one item per row draw a line under the items pinned to the top (core/pins.py).
        self._group_line = getattr(view, "mode", "") in ("details", "tree", "columns") and \
            not getattr(getattr(view, "host", None), "search_mode", False)     # (search results aren't grouped)
        # Fast drawing (see _paint_fast): rounded selection like the theme's "::item" rules
        # (QTreeView / QListView), square in tables.
        from PySide6.QtWidgets import QTableView
        self._radius = 0.0 if isinstance(view, QTableView) else 3.0
        self._geometry: dict = {}            # cell layout (icon / text rects), worked out by Qt's style once
        self._texts: dict = {}               # (text, width...) -> what is drawn: shortened / wrapped
        self._colours: Optional[tuple] = None
        self._colours_for: Optional[dict] = None
        # Icons as drawn: QIcon.paint() calls back into Python for our painted icons on every
        # frame; the pixmap it would draw is kept here instead (thumbnails count by their bytes).
        from ..icon_cache import IconCache
        self._pixmaps = IconCache(32 * 1024 * 1024, min_cost=1024)

    def initStyleOption(self, option, index) -> None:           # noqa: N802
        super().initStyleOption(option, index)
        model = index.model()
        if index.column() and getattr(model, "columns", None) and model.columns[index.column()] in ("location", "origin"):
            option.textElideMode = Qt.TextElideMode.ElideLeft    # (a path: its end says which folder it is)

    def reset_caches(self) -> None:
        """The theme, font or zoom changed: work the layouts and colours out again."""
        self._geometry.clear()
        self._texts.clear()
        self._pixmaps.clear()
        self._colours_for = None

    def draw_heading(self, view, painter, rect: QRect, heading: FileEntry, hovered: bool = False) -> None:
        """A group's heading: an arrow (folded or not), its title, how many there are, and a line to the edge."""
        palette = view.ctx.theme.palette
        dim, line = QColor(palette.get("fg_dim", "#888888")), QColor(palette.get("line_soft", palette.get("border", "#444444")))
        accent = QColor(palette.get("accent", "#3d8ee8"))
        font = QFont(view.font())
        font.setBold(True)
        fm = QFontMetrics(font)
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle, side = rect.center().y() + 1, 10
        symbols.draw(painter, QRectF(rect.left() + 3, middle - side / 2 - 0.5, side, side),     # (drawn at 5 - 10 px)
                     "chevron-right" if heading.extra["folded"] else "chevron-down", accent if hovered else dim)
        painter.setFont(font)
        painter.setPen(accent)
        x = rect.left() + view.heading_arrow_room()
        count = f"{heading.extra['count']:,}"
        title = fm.elidedText(heading.name, Qt.TextElideMode.ElideRight, max(20, rect.right() - x - fm.horizontalAdvance(count) - 20))
        box = QRect(x, rect.top(), rect.right() - x, rect.height())
        painter.drawText(box, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), title)
        x += fm.horizontalAdvance(title) + 8
        painter.setFont(view.font())
        painter.setPen(dim)
        painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), count)
        x += view.fontMetrics().horizontalAdvance(count) + 10
        painter.setPen(QPen(line, 1))
        if x < rect.right() - 8:
            painter.drawLine(QPointF(x, middle - 0.5), QPointF(rect.right() - 8, middle - 0.5))
        painter.restore()

    def paint(self, painter, option, index) -> None:
        # Hot path (every visible cell, every frame): plain-number flag tests, one model call.
        view = self._view
        if index.internalId() == 0 and index.model().headings and index.row() in index.model().heading_rows:
            if index.column() == 0:
                self.draw_heading(view, painter, view.heading_rect(option.rect), index.model().entry(index),
                                  index.row() == view._hover_item)
            return
        state = option.state.value
        if self._full_row and index.row() == view._hover_row and not state & _SELECTED_I:
            painter.fillRect(option.rect, self._palette(view)[5])           # Details: the whole row lights up
        fast = view.ctx.theme.name != "system" and state & _ENABLED_I and view.host.path != "computer://"
        if not (fast and self._paint_fast(view, painter, option, index, state)):
            option.state &= _NO_FOCUS_HOVER if self._full_row else _NO_FOCUS
            if view.host.path == "computer://":
                self._paint_drive(view, painter, option, index)
                return
            indent = view.group_indent if index.column() == 0 else 0
            if indent and not view.indents_whole_item:
                self._paint_indented(view, painter, option, index, indent)
            else:
                if indent:                               # (List: the whole item moves right)
                    option.rect = option.rect.adjusted(indent, 0, 0, 0)
                super().paint(painter, option, index)
        self.paint_extras(view, painter, option, index)

    def _paint_indented(self, view, painter, option, index, indent: int) -> None:
        """Qt's own drawing of a cell (the "system" theme), with its icon and name ``indent`` further right
        (under a group's heading): the background as wide as the cell, then what is in it, without one -
        drawn twice, a see-through selection would show where the two overlap."""
        style = view.style()
        back = QStyleOptionViewItem(option)
        self.initStyleOption(back, index)
        back.text, back.icon = "", QIcon()
        back.features &= ~(_HAS_TEXT | _HAS_ICON)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, back, painter, view)
        front = QStyleOptionViewItem(option)
        self.initStyleOption(front, index)
        front.rect = option.rect.adjusted(indent, 0, 0, 0)
        if front.state & _SELECTED:                     # (its colours, without its background)
            for group in _COLOUR_GROUPS:
                front.palette.setColor(group, _TEXT, front.palette.color(group, _HIGHLIGHTED_TEXT))
        front.state &= ~(_SELECTED | _MOUSE_OVER | _HAS_FOCUS)
        front.features &= ~_ALTERNATE
        front.backgroundBrush = QBrush()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, front, painter, view)

    def updateEditorGeometry(self, editor, option, index) -> None:     # noqa: N802
        """Renaming: the box goes where the name is drawn, which is further right under a group's heading."""
        indent = self._view.group_indent if index.column() == 0 else 0
        if indent:
            option = QStyleOptionViewItem(option)
            option.rect = option.rect.adjusted(indent, 0, 0, 0)
        super().updateEditorGeometry(editor, option, index)

    def paint_extras(self, view, painter, option, index) -> None:
        """What goes on top of a cell: the Badges column's marks, the line under pinned items.
        (Only ``option.rect`` is read: views that draw their rows themselves pass a stand-in.)"""
        if index.column() and index.model().columns[index.column()] == "badges":
            self._paint_badges(view, painter, option, index)
        if self._group_line:
            pins = view.ctx.pins
            if pins is not None and pins.has_any():
                self._pinned_line(view, pins, painter, option, index)

    # -- fast drawing ---------------------------------------------------------------------
    # Qt's own item drawing goes through the style sheet's style for every cell, every frame:
    # ~60 us a cell, so a full Details view took 13 ms to paint. Drawn here instead: the
    # selection / hover background as the theme's "::item" rules draw it, the icon, and the
    # name shortened (cached) - where Qt's style says they go, worked out once per cell size.
    # Colour themes only: the "system" theme's native look comes from the native style.

    def _palette(self, view) -> tuple:
        palette = view.ctx.theme.palette
        if self._colours_for is not palette:
            self._colours_for = palette
            get = palette.get
            self._colours = tuple(QColor(get(k, d)) for k, d in (
                ("select", "#2b4a7a"), ("select_inactive", "#3a3f4a"), ("select_fg", "#ffffff"), ("fg", "#d0d0d0"),
                ("fg_dim", "#888888"), ("hover", "#333333")))
            self._texts.clear()
        return self._colours

    def _layout(self, view, rect: QRect, index, has_icon: bool, column: str, decoration: int, line: int,
                make_option):
        """Where a cell's icon and text go (relative to the cell), as Qt's style lays it out -
        asked of the style once per cell size, then remembered."""
        key = (rect.width(), rect.height(), has_icon, column in ("size", "location", "origin") and column, decoration, line)
        layout = self._geometry.get(key)
        if layout is None:
            opt = QStyleOptionViewItem(make_option())
            opt.rect = rect                           # (an indented cell: the part right of the indent)
            self.initStyleOption(opt, index)
            style = view.style()
            origin = rect.topLeft()
            icon = style.subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, opt, view).translated(-origin)
            text = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, view).translated(-origin)
            margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, view) + 1
            text = text.adjusted(margin, 0, -margin, 0)
            # Can the icon or the text's box reach outside the cell? (A column narrower than
            # the icon, or than a Tree row's indent.) Then the cell is always clipped.
            cell = QRect(0, 0, rect.width(), rect.height())
            spills = rect.width() <= 0 or (has_icon and not cell.contains(icon)) or \
                (text.width() > 0 and not cell.contains(text))
            layout = (icon, text, opt.displayAlignment.value, opt.textElideMode, bool(opt.features & _WRAP),
                      QFontMetricsF(opt.font).height(), spills)
            if len(self._geometry) > 64:
                self._geometry.clear()
            self._geometry[key] = layout
        return layout

    def _paint_fast(self, view, painter, option, index, state: int) -> bool:
        """The delegate's way in (Qt calls it per cell): see draw_cell."""
        return self.draw_cell(view, painter, option.rect, index, index.model(), state, option.font,
                              option.fontMetrics, option.decorationSize.width(), lambda: option)

    def draw_cell(self, view, painter, rect: QRect, index, model, state: int, font, fm, decoration: int,
                  make_option) -> bool:
        """Draw one cell: selection / hover background, icon, text. ``state``: QStyle state
        flags as a number. ``make_option()`` gives a QStyleOptionViewItem for the cell, only
        needed the first time a cell of its size is drawn. False if it can't (the caller
        lets Qt draw it). Used by paint() and by views that draw all their rows at once."""
        cell = model.cell(index)
        if cell is None:
            return False
        _entry, text, icon, dimmed = cell
        select, select_inactive, select_fg, fg, dim, hover = self._palette(view)
        selected = state & _SELECTED_I
        if selected:
            fill = select if state & _ACTIVE_I else select_inactive
        elif state & _MOUSE_OVER_I and not self._full_row:
            fill = hover
        else:
            fill = None
        # Under a group's heading the icon and name move right (ViewBehaviour.group_indent); the background
        # stays as wide as the cell, so a row is lit up all along - but a List item is a box of its own.
        content = rect
        if index.column() == 0 and view.group_indent:
            content = rect.adjusted(view.group_indent, 0, 0, 0)
            if view.indents_whole_item:
                rect = content
        icon_rect, text_rect, align, elide, wrap, line_height, spills = self._layout(
            view, content, index, icon is not None, model.columns[index.column()], decoration, fm.height(), make_option)
        painter.save()
        # Nothing leaves the cell, as with Qt's own drawing (its style clips each cell): a name
        # in a column too narrow for it, a Tree row's icon when the column is narrower than its
        # indent, text a little wider than measured at 125% / 150%. Spilling into the next
        # column, it overlapped that column's text - or was cut off by its row background.
        # (Clipped only when something could spill: clipping every cell cost ~10% of a repaint.)
        if spills:
            _clip_to(painter, rect)
        if fill is not None:
            if self._radius:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(QRectF(rect), self._radius, self._radius)
            else:
                painter.fillRect(rect, fill)
        x, y = content.x(), content.y()
        if icon is not None:
            self._draw_icon(painter, icon, icon_rect, x, y, _ICON_SELECTED if selected else _ICON_NORMAL,
                            _ICON_ON if state & _OPEN_I else _ICON_OFF)
        if text:
            painter.setPen((select_fg if state & _ACTIVE_I else fg) if selected else
                           dimmed if isinstance(dimmed, QColor) else dim if dimmed else fg)
            painter.setFont(font)
            box = text_rect.translated(x, y)
            if wrap:
                if not spills:
                    _clip_to(painter, rect)
                self._draw_wrapped(painter, font, fm, text, box, align, elide)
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
                static, natural = self._static(font, fm, text, box.width(), elide, align & _HALIGN)
                if not spills and natural * 1.1 + 1 >= box.width():      # (near the edge: may reach past it)
                    _clip_to(painter, rect)
                painter.drawStaticText(QPointF(box.left(), top), static)
        painter.restore()
        return True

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
            found = (target.translated(rect.topLeft()), pixmap)
            self._pixmaps.put(key, found, pixmap.width() * pixmap.height() * 4)
        target, pixmap = found
        if not pixmap.isNull():
            painter.drawPixmap(target.translated(x, y), pixmap)

    def _static(self, font, fm, text: str, width: int, mode, halign: int = 0) -> tuple:
        """(QStaticText, its measured width) of ``text`` shortened to ``width``, aligned in that
        width (``halign``: Qt alignment flags as a number; 0 = left). Cached: the shortening and
        the text's shaping are done once, not on every frame. (Cleared with the colours: a new
        theme or font comes with a new palette.)"""
        key = (text, width, mode, halign)
        found = self._texts.get(key)
        if found is None:
            shown = text if fm.horizontalAdvance(text) <= width else fm.elidedText(text, mode, width)
            static = QStaticText(shown)
            static.setTextFormat(Qt.TextFormat.PlainText)
            static.setPerformanceHint(QStaticText.PerformanceHint.ModerateCaching)
            if halign & (_RIGHT_I | _HCENTER_I) and width > 0:
                option = QTextOption(Qt.AlignmentFlag(halign))
                option.setWrapMode(QTextOption.WrapMode.ManualWrap)
                static.setTextWidth(width)
                static.setTextOption(option)
            static.prepare(QTransform(), font)
            found = (static, fm.horizontalAdvance(shown))
            if len(self._texts) > _TEXT_CACHE:
                self._texts.clear()
            self._texts[key] = found
        return found

    def _draw_wrapped(self, painter, font, fm, text: str, box: QRect, align: int, elide) -> None:
        """Icons view: the name in as many lines as fit, the last one shortened - as Qt does it.
        Each line is a QStaticText, kept with the layout (shaped once, not on every frame)."""
        key = ("wrap", text, box.width(), box.height(), align, elide, fm.height())
        rows = self._texts.get(key)
        if rows is None:
            rows = []
            option = QTextOption(Qt.AlignmentFlag(align & _HALIGN))
            option.setWrapMode(QTextOption.WrapMode.NoWrap)
            for y, height, row in self._wrap(font, fm, text, box.width(), box.height(), align, elide):
                static = QStaticText(row)
                static.setTextFormat(Qt.TextFormat.PlainText)
                static.setTextWidth(box.width())         # aligned within the width by its own layout,
                static.setTextOption(option)              # exactly as Qt's style lays the line out
                static.prepare(QTransform(), font)
                rows.append((y, static))
            if len(self._texts) > _TEXT_CACHE:
                self._texts.clear()
            self._texts[key] = rows
        left, top = box.left(), box.top()
        for y, static in rows:
            painter.drawStaticText(QPointF(left, top + y), static)

    @staticmethod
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

    @staticmethod
    def _paint_badges(view, painter, option, index) -> None:
        """The Badges column: pin, cloud state, link... side by side (ui/badges.py)."""
        from .. import badges
        entry = index.model().entry(index)
        if entry is not None:
            badges.paint(painter, option.rect, badges.badges_for(view.ctx, index.model(), entry),
                         view.ctx.theme.palette)

    @staticmethod
    def _pinned_line(view, pins, painter, option, index) -> None:
        """Under the last pinned item of a folder (when unpinned items follow): a thin accent line,
        so the pinned ones read as a group of their own."""
        model = index.model()
        entry = model.entry(index)
        if entry is None or not pins.contains(entry):
            return
        below = index.siblingAtRow(index.row() + 1)
        after = model.entry(below) if below.isValid() else None
        if after is None or pins.contains(after):
            return
        colour = QColor(view.ctx.theme.palette.get("accent", "#3d8ee8"))
        colour.setAlphaF(0.55)
        r = option.rect
        left = r.left()
        if view.mode == "tree" and index.column() == 0:        # (and under the row's arrow, left of its cell:
            left -= view.indentation()                         # from the left edge, or in an open folder from
            if view.group_indent and index.parent().isValid():   # its arrow - moved right in groups)
                left += view.group_indent
            left = max(0, left)
        painter.fillRect(left, r.bottom(), r.right() + 1 - left, 1, colour)

    # -- Computer view: drives ------------------------------------------------------
    def _paint_drive(self, view, painter, option, index) -> None:
        """A drive's cell: a "how full" bar under its name, and for a mounted drive
        we can unmount, an eject button at the end of its Name cell."""
        button = self.eject_rect(view, option.rect, index)
        if button is None:
            super().paint(painter, option, index)
        else:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            style = view.style()
            if view.mode != "icons":                          # (Icons: the button sits in the corner)
                text = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, view)
                opt.text = eject_button.elide_before(opt.text, text, button, opt.fontMetrics)
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, view)
        usage = self._drive_usage(view, index)
        if usage is not None:                                 # a thin bar under the drive's name
            self._usage_bar(view, painter, option, index, usage)
        if button is not None:
            entry = index.model().entry(index)
            eject_button.paint(painter, button, view.ctx.theme.palette,
                               hovered=entry is not None and view._eject_hover == entry.path,
                               selected=bool(option.state & _SELECTED))

    @staticmethod
    def eject_rect(view, cell: QRect, index) -> Optional[QRect]:
        """Where this cell's eject button goes, or None if it has none: only the Name
        cell of a mounted drive we can unmount (see services/devices.Device.can_unmount)."""
        model = index.model()
        entry = model.entry(index) if hasattr(model, "entry") else None
        if entry is None or not (entry.extra and entry.extra.get("unmountable")):
            return None
        columns = getattr(model, "columns", None)
        if columns and view.mode in ("details", "tree") and columns[index.column()] != "name":
            return None
        side = eject_button.side_for(view.fontMetrics())
        if view.mode == "icons":
            return eject_button.corner_rect(cell, side)
        return eject_button.button_rect(cell, side)

    def helpEvent(self, event, view, option, index) -> bool:
        path = view._eject_at(event.pos()) if hasattr(view, "_eject_at") else None
        if path:
            QToolTip.showText(event.globalPos(), view.ctx.commands.eject_button_action(path)[0], view)
            return True
        return super().helpEvent(event, view, option, index)

    @staticmethod
    def _drive_usage(view, index):
        """Computer view: how full the drive in this row is (Name column only)."""
        model = index.model()
        entry = model.entry(index) if hasattr(model, "entry") else None
        if entry is None or entry.parent != "computer://" or not getattr(view, "ctx", None):
            return None
        columns = getattr(model, "columns", None)
        if columns and view.mode in ("details", "tree") and columns[index.column()] != "name":
            return None
        return view.ctx.drive_usage.get(entry.path) if view.ctx.drive_usage else None

    def _usage_bar(self, view, painter, option, index, usage) -> None:
        from ..usage_bar import BAR_HEIGHT, bar_rect, paint_usage_bar, text_margin
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if view.mode == "icons":                              # under the (one or two line) name, centred
            r = QRectF(option.rect)
            rect = QRectF(r.left() + 12, r.bottom() - 4 - BAR_HEIGHT, r.width() - 24, BAR_HEIGHT)
        else:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            text = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, view)
            rect = bar_rect(text, option.rect, text_margin(view.style(), view))
        paint_usage_bar(painter, rect, usage.fraction, view.ctx.theme.palette, selected=selected)


    def setEditorData(self, editor, index) -> None:
        super().setEditorData(editor, index)
        if isinstance(editor, QLineEdit):
            name = editor.text()
            entry = index.model().entry(index)
            dot = name.rfind(".")
            end = dot if (entry is not None and not entry.is_dir and dot > 0) else len(name)
            QTimer.singleShot(0, lambda: editor.setSelection(0, end))


class MatchLineDelegate(FileDelegate):
    """For the Search tab's "Matching line" column only (set per column, so
    folder tabs never pay for it). The matched text is drawn in bold italic;
    a long line is cut at the END (it starts just before the match), never in
    the middle where the match is."""

    def paint(self, painter, option, index) -> None:
        entry = index.model().entry(index)
        extra = (entry.extra or {}) if entry is not None else {}
        text = extra.get("snippet", "")
        start, end = extra.get("match", (0, 0))
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""                                   # the cell without its text: background, selection, hover
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        view = self.parent()
        if getattr(view, "full_row_hover", False):
            opt.state &= ~QStyle.StateFlag.State_MouseOver
            if index.row() == getattr(view, "_hover_row", -1) and not opt.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(opt.rect, QColor(view.ctx.theme.palette.get("hover", "#888888")))
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        if not text:
            return
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget)
        rect = rect.adjusted(2, 0, -2, 0)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setPen(opt.palette.color(opt.palette.ColorRole.HighlightedText if selected
                                         else opt.palette.ColorRole.Text))
        normal = QFont(opt.font)
        strong = QFont(opt.font)
        strong.setBold(True)
        strong.setItalic(True)
        pieces = [(text[:start], normal), (text[start:end], strong), (text[end:], normal)]
        x, right = rect.left(), rect.right()
        for piece, font in pieces:
            if not piece or x >= right:
                continue
            painter.setFont(font)
            fm = QFontMetrics(font)
            room = right - x
            shown = piece if fm.horizontalAdvance(piece) <= room else fm.elidedText(piece, Qt.TextElideMode.ElideRight, room)
            painter.drawText(QRect(x, rect.top(), room, rect.height()),
                             int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), shown)
            x += fm.horizontalAdvance(shown)
            if shown != piece:
                break
        painter.restore()


def _menu_on_release() -> bool:
    """Does the right-click menu open when the button comes up (Windows), not when it goes down?"""
    hints = QApplication.styleHints()
    return hasattr(hints, "contextMenuTrigger") and hints.contextMenuTrigger() == Qt.ContextMenuTrigger.Release


class ViewBehaviour:
    """Mixin. The class using it must also inherit a QAbstractItemView."""

    ZOOM_SIZES: List[int] = [16, 20, 24, 32, 48]
    mode = "base"
    full_row_hover = False          # Details view: the whole row lights up under the mouse
    # Groups: a heading's arrow at the left edge, its title at HEADING_TITLE; the items under it move right just
    # far enough for their first mark - the icon; in Tree, a folder's arrow - to start under the title's first
    # letter. ITEM_LEFT is where that mark starts without groups (None: the items stay where they are).
    HEADING_TITLE = 16
    ITEM_LEFT: Optional[int] = 4
    indents_whole_item = False      # ...their background too (List: an item is a box), not just icon and name
    THUMBNAILS_FROM = 32            # icons this big or bigger show thumbnails (ui/thumbnails/), smaller ones types
    group_indent = 0                # how far they moved: HEADING_TITLE - ITEM_LEFT in groups (set_headings), else 0

    def setup_behaviour(self, ctx, host, zoom: int) -> None:
        self.ctx = ctx
        self.host = host
        self.zoom = max(0, min(len(self.ZOOM_SIZES) - 1, zoom))
        self._saved: Optional[dict] = None
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        # No frame - set here, not in the style sheet: any style-sheet border on a view makes
        # every scroll step repaint the whole view (see the views section of ui/theme.py).
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)   # rename via F2 / menu
        self.setDropIndicatorShown(False)             # (where files would land is drawn here: _paint_drop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setItemDelegate(FileDelegate(self))
        self._hover_row = -1
        self._eject_hover = None          # Computer view: the drive whose eject button is under the mouse
        self._eject_pressed = False       # ...and a click on one (its release is ours too)
        self.entered.connect(self._on_entered)
        self._hover_item = -1                         # the item under the mouse (-1: none)
        self.viewportEntered.connect(self._off_items)
        self.setMouseTracking(True)                   # hover highlight
        self.doubleClicked.connect(self._on_double_clicked)
        self.clicked.connect(self._on_clicked)
        self._band_press: Optional[tuple] = None      # drag box: (start in content coords, modifiers)
        self._band_end: Optional[QPoint] = None       # ...its other corner (content coords) once dragging
        self._band_base: Optional[QItemSelection] = None
        self._band_timer: Optional[QTimer] = None
        self._band_notify: Optional[QTimer] = None    # passes selection changes on while dragging
        self._dragged = False                         # files were dragged since the button went down
        self._menu_for: Optional[str] = None          # the item the right button went down on ("": empty space)
        self._drop: Optional[DropSession] = None      # files being dragged over this view
        self._drop_on: Optional[str] = None           # lit up: a folder in it, "" the view itself, None nothing
        self._drop_hint: Optional[DropHint] = None
        self._drop_text = ""
        self._drop_mouse = QPoint()
        self._drop_timer: Optional[QTimer] = None     # scrolls while files are held near an edge
        self._drop_still = 0
        self._drop_carry = [0.0, 0.0]

    # ======================================================================
    # Model
    # ======================================================================
    def attach_model(self, model) -> None:
        """Call instead of setModel: also hooks up state-keeping across refreshes."""
        self.setModel(model)
        # Here, not in setup_behaviour: QListView.setMovement(Static), which the Icons, List and Columns
        # views call after that, switches dragging and dropping off again without a word.
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.viewport().setAcceptDrops(True)
        self._model_conns = []
        self.connect_model(model.modelAboutToBeReset, self._save_state)
        self.connect_model(model.modelReset, self._restore_state)
        self.selectionModel().selectionChanged.connect(self._selection_changed)
        self.configure_model(model)
        self.apply_zoom()
        self.set_headings()                  # (it may have some already)

    def _selection_changed(self, *_) -> None:
        if self._band_end is not None:
            # A drag box changes the selection on every mouse move: the status bar and the
            # Info panel hear about it at most every 50 ms (and once more when it ends).
            if self._band_notify is None:
                self._band_notify = QTimer(self, singleShot=True, interval=50,
                                           timeout=lambda: self.host.on_view_selection_changed())
            if not self._band_notify.isActive():
                self._band_notify.start()
            return
        self.host.on_view_selection_changed()

    def connect_model(self, signal, slot) -> None:
        """Connect to a model signal and remember it, so detach_model can undo it."""
        signal.connect(slot)
        self._model_conns.append((signal, slot))

    def detach_model(self) -> None:
        """The view is about to be replaced: stop listening to the (shared) model."""
        for signal, slot in getattr(self, "_model_conns", []):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._model_conns = []

    def configure_model(self, model) -> None:
        """Views set the model options they need (tree on/off, thumbnails)."""
        model.set_tree_enabled(False)
        model.thumbnail_size = 0

    def entry_at(self, index: QModelIndex) -> Optional[FileEntry]:
        """The item at ``index``. None for a group's heading."""
        if not index.isValid() or self.heading_at(index) is not None:
            return None
        return self.model().entry(index.siblingAtColumn(0))

    # ======================================================================
    # Groups
    # ======================================================================
    def heading_at(self, index: QModelIndex) -> Optional[FileEntry]:
        model = self.model()
        if model is None or not model.headings or not index.isValid() or index.internalId() != 0 or index.row() not in model.heading_rows:
            return None
        return model.entry(index.siblingAtColumn(0))

    def set_headings(self) -> None:
        """The rows are others now: with headings or without, the items go further right or not."""
        grouped = bool(self.model().headings) and self.ITEM_LEFT is not None
        self.group_indent = max(0, self.HEADING_TITLE - self.ITEM_LEFT) if grouped else 0
        self.prepare_headings()

    def prepare_headings(self) -> None:
        """Hook: the rows are others now. Make room for the headings as this view draws them."""

    def heading_rect(self, rect: QRect) -> QRect:
        """Where a heading is drawn, from the rect Qt gives its row (Tree: wider, see there)."""
        return rect

    def group_rows(self, heading_row: int) -> Tuple[int, int]:
        """(first, last) row of the items under a heading; last < first when it is folded."""
        model = self.model()
        later = [r for r in model.headings if r > heading_row]
        return heading_row + 1, (later[0] if later else model.rowCount()) - 1

    def _press_heading(self, index: QModelIndex, event) -> None:
        """A click on a heading: its arrow folds the group, the rest of it selects what is in it."""
        heading = self.heading_at(index)
        if event.button() != Qt.MouseButton.LeftButton:
            self._menu_for = ""                      # (right button: the menu of the folder)
            self.clearSelection()
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if event.position().x() < self.heading_rect(self.visualRect(index)).left() + self.heading_arrow_room():
            self.host.on_view_heading(heading.name)
            return
        first, last = self.group_rows(index.row())
        if last >= first:
            model, flags = self.model(), SEL.Select if event.modifiers() & Qt.KeyboardModifier.ControlModifier else SEL.ClearAndSelect
            self.selectionModel().select(QItemSelection(model.index(first, 0), model.index(last, 0)), flags | SEL.Rows)
            self.selectionModel().setCurrentIndex(model.index(first, 0), SEL.NoUpdate)

    def heading_arrow_room(self) -> int:
        """Where a heading's title starts: left of it, its arrow (a click there folds the group)."""
        return self.HEADING_TITLE

    def moveCursor(self, action, modifiers):              # noqa: N802
        """The arrow keys step over headings."""
        index = super().moveCursor(action, modifiers)
        if self.heading_at(index) is None:
            return index
        CA = QAbstractItemView.CursorAction
        model, row = self.model(), index.row()
        step = -1 if action in (CA.MoveUp, CA.MoveLeft, CA.MovePrevious, CA.MovePageUp, CA.MoveEnd) else 1
        other = self._beyond_heading(row, step)
        if other is None:                                 # (the first heading of all, going up: stay)
            current = self.currentIndex()
            other = current.row() if current.isValid() and self.heading_at(current) is None else self._beyond_heading(row, -step)
        return model.index(other, 0) if other is not None else index

    def _beyond_heading(self, row: int, step: int) -> Optional[int]:
        """The next row that is an item, from the heading in ``row`` up or down."""
        model = self.model()
        row += step
        while 0 <= row < model.rowCount():
            if row not in model.heading_rows:
                return row
            row += step
        return None

    # ======================================================================
    # Selection helpers (used by the tab and commands)
    # ======================================================================
    def selected_entries(self) -> List[FileEntry]:
        """Selected items, in (group, row) order. Read from the selection's row RANGES:
        a select-all in a 100,000-item folder is one range, not 400,000 cell indexes.
        Runs on every selection change (status bar, info panel), so it must stay cheap."""
        model = self.model()
        if model is None:
            return []
        selection = self.selectionModel().selection()
        spans = []
        for rng in selection:
            if rng.left() != 0 or not rng.isValid():
                continue                                  # only ranges that include the Name column
            spans.append((rng.topLeft().internalId(), rng.top(), rng.bottom()))
        if not spans:
            return []
        if len(spans) == 1:                               # the usual case: one block of rows
            gid, top, bottom = spans[0]
            entries = model.group_entries(gid)
            found = list(entries[top:bottom + 1]) if entries else []
            return [e for e in found if not is_heading(e)] if model.headings and gid == 0 else found
        rows: dict = {}
        for gid, top, bottom in spans:                    # several blocks (Ctrl+click): may overlap
            rows.setdefault(gid, set()).update(range(top, bottom + 1))
        out: List[FileEntry] = []
        for gid in sorted(rows):
            entries = model.group_entries(gid) or []
            n = len(entries)
            out.extend(entries[r] for r in sorted(rows[gid]) if r < n and (gid or r not in model.heading_rows))
        return out

    def current_path(self) -> Optional[str]:
        e = self.entry_at(self.currentIndex())
        return e.path if e else None

    def cursor_place(self) -> Optional[int]:
        """The row (of the folder on show) the keyboard is at."""
        index = self.currentIndex()
        return index.row() if index.isValid() and not index.parent().isValid() else None

    def put_cursor(self, row: int) -> None:
        """Move the keyboard's place to ``row``, or the last one - without selecting it. After files
        were moved away or deleted, the arrow keys go on from there, not from the top."""
        model, count = self.model(), self.model().rowCount()
        if count:
            row = min(row, count - 1)
            if row in model.heading_rows:
                row = self._beyond_heading(row, 1) or self._beyond_heading(row, -1) or row
            self.selectionModel().setCurrentIndex(model.index(row, 0), SEL.NoUpdate)

    def select_paths(self, paths, cursor: Optional[str] = None, scroll: bool = True) -> None:
        model = self.model()
        indexes = [model.index_for_path(p) for p in paths]
        indexes = sorted((i for i in indexes if i.isValid()), key=lambda i: (i.internalId(), i.row()))
        selection = QItemSelection()
        last_col = max(0, model.columnCount() - 1)
        start = prev = None
        for idx in indexes + [None]:          # merge neighbouring rows into ranges (fast for big selections)
            if idx is not None and prev is not None and idx.internalId() == prev.internalId() \
                    and idx.row() == prev.row() + 1:
                prev = idx
                continue
            if start is not None:
                selection.select(start, prev.siblingAtColumn(last_col))
            start = prev = idx
        self.selectionModel().select(selection, SEL.ClearAndSelect | SEL.Rows)
        cur = model.index_for_path(cursor) if cursor else (indexes[0] if indexes else QModelIndex())
        if cur.isValid():
            self.selectionModel().setCurrentIndex(cur, SEL.NoUpdate)
            if scroll:
                self.scrollTo(cur)

    def select_all(self) -> None:
        self.selectAll()

    def invert_selection(self) -> None:
        model = self.model()
        selected = {e.path for e in self.selected_entries()}
        self.select_paths([e.path for e in model.top_entries() if e.path not in selected], scroll=False)

    def top_path(self) -> Optional[str]:
        index = self.indexAt(QPoint(8, 8))
        e = self.heading_at(index) or self.entry_at(index)
        return e.path if e else None

    def scroll_to_path(self, path: str) -> None:
        idx = self.model().index_for_path(path)
        if idx.isValid():
            self.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtTop)

    def begin_rename(self, path: str) -> None:
        idx = self.model().index_for_path(path)
        if idx.isValid():
            self.selectionModel().setCurrentIndex(idx, SEL.ClearAndSelect | SEL.Rows)
            self.scrollTo(idx)
            self.edit(idx)

    # -- keeping state across model resets ----------------------------------
    def _save_state(self) -> None:
        self._saved = {
            "selected": [e.path for e in self.selected_entries()],
            "current": self.current_path(),
            "v": self.verticalScrollBar().value(),
            "h": self.horizontalScrollBar().value(),
        }
        self.save_extra_state(self._saved)

    def _restore_state(self) -> None:
        saved, self._saved = self._saved, None
        self.set_headings()
        if not saved:
            return
        self.restore_extra_state(saved)
        if saved["selected"] or saved["current"]:
            self.select_paths(saved["selected"], cursor=saved["current"], scroll=False)
        self.doItemsLayout()                 # make scroll ranges correct before restoring them
        self.verticalScrollBar().setValue(saved["v"])
        self.horizontalScrollBar().setValue(saved["h"])

    def save_extra_state(self, state: dict) -> None:
        """Hook: the tree view remembers which folders are expanded."""

    def restore_extra_state(self, state: dict) -> None:
        pass

    def get_state(self) -> dict:
        """Saved in the session (per tab)."""
        return {}

    def set_state(self, state: dict) -> None:
        pass

    # ======================================================================
    # Zoom
    # ======================================================================
    @property
    def icon_px(self) -> int:
        return self.ZOOM_SIZES[self.zoom]

    def changeEvent(self, event) -> None:                       # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and self.model() is not None:     # (built, and showing something)
            self.apply_zoom()                                    # (row heights and cells follow the font)

    def set_zoom(self, level: int) -> None:
        self.zoom = max(0, min(len(self.ZOOM_SIZES) - 1, level))
        self.apply_zoom()

    def apply_zoom(self) -> None:
        self.setIconSize(QSize(self.icon_px, self.icon_px))
        self.configure_thumbnails()

    def configure_thumbnails(self) -> None:
        """Thumbnails instead of type icons, when the icons are big enough to show one (and they are on)."""
        model = self.model()
        if model is not None:
            on = self.ctx.settings.get("view.thumbnails", True) and self.icon_px >= self.THUMBNAILS_FROM
            model.thumbnail_size = self.icon_px if on else 0

    def row_height(self) -> int:
        """A row of the views with one item per row (Details, Tree, List, Columns): the icon or a line of text,
        whichever is taller, and air above and below that grows with the font - so an icon never touches the
        row's edge (or the line under pinned items), at any font and size."""
        line = QFontMetrics(self.font()).height()
        return max(self.icon_px, line) + max(6, round(line * 0.4)) + self.extra_row_space()

    def extra_row_space(self) -> int:
        """Rows in the Computer view are a little taller: room for each drive's usage bar."""
        from ..usage_bar import ROW_EXTRA
        usage = self.ctx.drive_usage
        return ROW_EXTRA if getattr(self.host, "path", "") == "computer://" and usage is not None and \
            usage.enabled else 0

    # ======================================================================
    # Mouse & keyboard
    # ======================================================================
    def _on_entered(self, index: QModelIndex) -> None:
        self._hover_item = index.row()                # (views drawing their own items light this one up)
        if getattr(self, "full_row_hover", False) and index.row() != self._hover_row:
            old, self._hover_row = self._hover_row, index.row()
            self._update_row(old)                 # only the two rows that changed, not the whole view
            self._update_row(self._hover_row)

    def _off_items(self) -> None:
        self._hover_item = -1                         # the mouse is over empty space

    # -- drawing every visible item at once (list-like views) ---------------------------------
    # As DetailsView does for its rows (see there): Qt's per-item delegate calls cost more than
    # the items' own drawing. Qt draws instead whenever something is unusual.

    def draws_items(self) -> bool:
        delegate = self.itemDelegate()
        return (self.model() is not None and hasattr(delegate, "draw_cell") and self.ctx.theme.name != "system"
                and self.host.path != "computer://" and self.modelColumn() == 0)

    def visible_items(self, clip: QRect) -> list:
        """[(row, rect)] of the items in ``clip`` (viewport coordinates).

        List views lay their items on a grid, in rows (Icons: left to right, then down) or in
        columns (List, Columns: top to bottom, then across). Where each one is follows from the
        first item's place and how many fit in a line - asked of Qt once, then worked out here.
        (Asking Qt for every item costs ~7 calls into the Python model each.)"""
        model = self.model()
        count = model.rowCount()
        if count == 0 or self.isRightToLeft():
            return []
        first = self.visualRect(model.index(0, 0))
        if not first.isValid():
            return []
        across = self.flow() == QListView.Flow.LeftToRight
        grid = self.gridSize()
        if grid.isValid() and grid.width() > 0 and grid.height() > 0:
            step_x, step_y = grid.width(), grid.height()
        else:                                           # (Columns view: one column, rows of one height)
            step_x, step_y = first.width(), first.height()
        if not self.isWrapping():
            per_line = count
        else:
            room = self.viewport().width() if across else self.viewport().height()
            per_line = max(1, room // (step_x if across else step_y))
            if per_line < count:                        # check against Qt's own layout
                last_in, next_line = self.visualRect(model.index(per_line - 1, 0)), self.visualRect(model.index(per_line, 0))
                same = (last_in.y() == first.y() and next_line.y() != first.y()) if across else \
                    (last_in.x() == first.x() and next_line.x() != first.x())
                if not same:
                    return [(row, self._painted_rect(model.index(row, 0), across))
                            for row in self._rows_by_sampling(clip, step_x, step_y)]
        # The grid cells the area touches (relative to the first item), and the items in them.
        col0 = max(0, (clip.left() - first.left()) // step_x)
        col1 = (clip.right() - first.left()) // step_x
        row0 = max(0, (clip.top() - first.top()) // step_y)
        row1 = (clip.bottom() - first.top()) // step_y
        out = []
        width, height = first.width(), first.height()
        # As QListView::paintEvent: an item is no wider (top-to-bottom flow) or taller (left to
        # right) than the larger of the viewport and the contents, less the spacing.
        vp, contents, spacing = self.viewport().size(), self.contentsSize(), 2 * self.spacing()
        if across:
            height = min(height, max(vp.height(), contents.height()) - spacing)
        else:
            width = min(width, max(vp.width(), contents.width()) - spacing)
        for line_y in range(row0, row1 + 1):
            for line_x in range(col0, col1 + 1):
                if across:
                    if line_x >= per_line:
                        break
                    row = line_y * per_line + line_x
                else:
                    if line_y >= per_line:
                        break
                    row = line_x * per_line + line_y
                if row >= count:
                    continue
                out.append((row, QRect(first.left() + line_x * step_x, first.top() + line_y * step_y, width, height)))
        return out

    def _painted_rect(self, index, across: bool) -> QRect:
        """Where Qt paints an item: its visualRect, clamped as in visible_items."""
        rect = self.visualRect(index)
        vp, contents, spacing = self.viewport().size(), self.contentsSize(), 2 * self.spacing()
        if across:
            rect.setHeight(min(rect.height(), max(vp.height(), contents.height()) - spacing))
        else:
            rect.setWidth(min(rect.width(), max(vp.width(), contents.width()) - spacing))
        return rect

    def _rows_by_sampling(self, clip: QRect, gw: int, gh: int) -> List[int]:
        """The rows in ``clip``, asking Qt for the item at the middle of each grid cell (when
        the layout isn't the simple grid visible_items expects)."""
        ox, oy = self.horizontalOffset(), self.verticalOffset()
        rows = set()
        for cy in range((clip.top() + oy) // gh, (clip.bottom() + oy) // gh + 1):
            for cx in range((clip.left() + ox) // gw, (clip.right() + ox) // gw + 1):
                index = self.indexAt(QPoint(cx * gw + gw // 2 - ox, cy * gh + gh // 2 - oy))
                if index.isValid():
                    rows.add(index.row())
        return sorted(rows)

    def paint_items(self, event) -> None:
        clip = event.rect()
        model = self.model()
        painter = QPainter(self.viewport())
        delegate = self.itemDelegate()
        selection = self.selectionModel()
        font, metrics, decoration = self.font(), self.fontMetrics(), self.iconSize().width()
        base_state = _ENABLED_I | (_ACTIVE_I if self.isActiveWindow() else 0)
        hover = self._hover_item
        headings = model.heading_rows
        for row, rect in self.visible_items(clip):
            if not rect.intersects(clip):
                continue
            index = model.index(row, 0)
            if row in headings:
                delegate.draw_heading(self, painter, rect, model.entry(index), row == hover)
                continue
            state = base_state | (_SELECTED_I if selection.isSelected(index) else 0) | (_MOUSE_OVER_I if row == hover else 0)
            if delegate.draw_cell(self, painter, rect, index, model, state, font, metrics, decoration,
                                  lambda rect=rect: self.cell_option(rect)):
                delegate.paint_extras(self, painter, CellRect(rect), index)
        painter.end()
        self.paint_overlays()

    def cell_option(self, rect: QRect) -> QStyleOptionViewItem:
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.rect = rect
        return option

    def _update_row(self, row: int) -> None:
        model = self.model()
        if row < 0 or model is None:
            return
        rect = self.visualRect(model.index(row, 0))
        if rect.isValid():
            vp = self.viewport()
            vp.update(0, rect.y(), vp.width(), rect.height())

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hover_item = -1
        if self._eject_hover is not None:
            self._eject_hover = None
            self.viewport().update()
        if self._hover_row != -1:
            old, self._hover_row = self._hover_row, -1
            self._update_row(old)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        if not self.ctx.settings.get("behaviour.single_click_open"):
            e = self.entry_at(index)
            if e:
                self.host.on_view_activate([e], False)

    def _on_clicked(self, index: QModelIndex) -> None:
        from PySide6.QtWidgets import QApplication
        if self.ctx.settings.get("behaviour.single_click_open") and \
                QApplication.keyboardModifiers() == Qt.KeyboardModifier.NoModifier:
            e = self.entry_at(index)
            if e:
                self.host.on_view_activate([e], False)

    # -- Computer view: eject buttons (ui/eject_button.py) ---------------------------
    def _eject_at(self, pos: QPoint) -> Optional[str]:
        """Path of the drive whose eject button is at ``pos`` (viewport coordinates)."""
        if self.host.path != "computer://":
            return None
        index = self.indexAt(pos)
        if not index.isValid():
            return None
        button = FileDelegate.eject_rect(self, self.visualRect(index), index)
        if button is None or not button.contains(pos):
            return None
        entry = self.model().entry(index)
        return entry.path if entry is not None else None

    def mouseMoveEvent(self, event) -> None:
        if self._band_press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._band_move(event.position().toPoint())
            event.accept()
            return
        if event.buttons() not in (Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton):
            event.accept()                       # only the left button drags files (Qt would with any)
            return
        if self.host.path == "computer://":
            path = self._eject_at(event.position().toPoint())
            if path != self._eject_hover:
                self._eject_hover = path
                self.viewport().update()
        elif self._eject_hover is not None:
            self._eject_hover = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._band_press is not None and event.button() == Qt.MouseButton.LeftButton:
            dragged = self._band_end is not None
            self._band_finish()
            if dragged:                          # a drag box, not a click on whatever is under the mouse
                event.accept()
                return
        if self._eject_pressed and event.button() == Qt.MouseButton.LeftButton:
            self._eject_pressed = False          # the click unmounted a drive: not a click on the row
            event.accept()
            return
        if self._dragged and event.button() == Qt.MouseButton.LeftButton:
            # The end of a drag, not of a click. (Windows sends none after a drag, so Qt makes one up -
            # and over empty space it cleared the selection that had just been dragged.)
            self._dragged = False
            self.setState(QAbstractItemView.State.NoState)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._eject_at(pos):
            event.accept()                       # a quick second click on the button: not "open"
            return
        heading = self.heading_at(self.indexAt(pos))
        if heading is not None:
            if event.button() == Qt.MouseButton.LeftButton and \
                    pos.x() >= self.heading_rect(self.visualRect(self.indexAt(pos))).left() + self.heading_arrow_room():
                self.host.on_view_heading(heading.name)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and not self.indexAt(pos).isValid() \
                and gestures.run(self.ctx, gestures.EMPTY_DOUBLE_CLICK, host=self.host):
            event.accept()                       # e.g. "double-click empty space to go up" (Settings -> Gestures)
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        button = event.button()
        at = self.indexAt(event.position().toPoint())
        if button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton) and self.heading_at(at) is not None:
            self._band_finish()
            self._dragged = False
            self._press_heading(at, event)
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton:
            path = self._eject_at(event.position().toPoint())
            if path:
                self._eject_pressed = True       # not passed to Qt: no selection change, no "open"
                self.ctx.commands.press_eject_button(path)
                event.accept()
                return
        if button == Qt.MouseButton.BackButton:
            self.host.go_back()
            return
        if button == Qt.MouseButton.ForwardButton:
            self.host.go_forward()
            return
        if button == Qt.MouseButton.MiddleButton:
            e = self.entry_at(self.indexAt(event.position().toPoint()))
            if e and e.is_dir:
                self.host.on_view_activate([e], True)
            return
        self._band_finish()
        self._dragged = False
        if button == Qt.MouseButton.RightButton:
            entry = self.entry_at(self.indexAt(event.position().toPoint()))
            self._menu_for = entry.path if entry is not None else ""
        if button == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self._band_can_start(pos, self.indexAt(pos)):
                self._band_press = (pos + self._content_offset(), event.modifiers())
        super().mousePressEvent(event)      # (a click still selects / clears as before)

    # ======================================================================
    # Drag box: press on empty space (in Details and Tree: anywhere but an item's icon and
    # name, or a selected row) and drag - everything the shaded box touches is selected. Ctrl / Shift add to
    # the selection. Near an edge the view scrolls. Drawn in the theme's accent colour.
    # ======================================================================
    BAND_FILL = 0.18                    # opacity of the shading (the border is the accent itself)

    def _content_offset(self) -> QPoint:
        """Viewport -> content coordinates (the box keeps its start while the view scrolls)."""
        return QPoint(self.horizontalOffset(), self.verticalOffset())

    def _band_can_start(self, pos: QPoint, index: QModelIndex) -> bool:
        if self.selectionMode() != QAbstractItemView.SelectionMode.ExtendedSelection or self.model() is None:
            return False
        if not index.isValid():
            return True
        if self.mode not in ("details", "tree"):
            return False                     # Icons / List: pressing an item drags the item
        if self.selectionModel().isSelected(index):
            return False                     # a selected row: drags the selection, wherever it is taken
        return index.column() != 0 or pos.x() > self._name_right(index)

    def _name_right(self, index: QModelIndex) -> int:
        """Where the icon and name in a Name cell end (past them, a press starts a drag box)."""
        opt = QStyleOptionViewItem()
        self.initViewItemOption(opt)
        opt.rect = self.visualRect(index)
        if index.column() == 0 and self.group_indent:
            opt.rect.setLeft(opt.rect.left() + self.group_indent)       # (under a heading: further right)
        self.itemDelegate().initStyleOption(opt, index)
        text = self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, self)
        return min(text.right(), text.left() + opt.fontMetrics.horizontalAdvance(opt.text) + 8)

    def _band_move(self, pos: QPoint) -> None:
        self._band_mouse = pos                           # (where auto-scroll looks: QCursor.pos() is
        start, modifiers = self._band_press              # unreliable on Wayland)
        offset = self._content_offset()
        if self._band_end is None:                       # not a box yet: only past the drag distance
            if (pos - (start - offset)).manhattanLength() < QApplication.startDragDistance():
                return
            adding = modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self._band_base = QItemSelection(self.selectionModel().selection()) if adding else None
            if self._band_timer is None:
                self._band_timer = QTimer(self, interval=30, timeout=self._band_autoscroll)
            self._band_timer.start()
            # (Icons / List select exactly what a rectangle touches only in this state; otherwise
            # "from the item at one corner to the item at the other")
            self.setState(QAbstractItemView.State.DragSelectingState)
        old = self._band_rect() if self._band_end is not None else None
        self._band_end = pos + offset
        self._band_select()
        self._band_repaint(old, self._band_rect())

    def _band_repaint(self, old: Optional[QRect], new: Optional[QRect]) -> None:
        """Repaint only what the box changed. (Painting the whole view on every mouse move redrew
        every visible cell - ~20 ms a frame in Details - and the Tree view redraws every row a
        repaint region touches, so a full-height strip costs as much as the whole view.)

        Edge by edge: an edge that moved is repainted along its old and its new line; one that
        stayed put only where it got longer or shorter. Plus the area the box gained or lost.
        Each line is repainted 2 px either side (the outline sits on the box's last pixels, and
        scaled screens draw a line a little wider). The rows whose selection changed Qt
        repaints by itself."""
        def line(x0: int, y0: int, x1: int, y1: int) -> QRegion:
            return QRegion(QRect(QPoint(min(x0, x1) - 2, min(y0, y1) - 2), QPoint(max(x0, x1) + 2, max(y0, y1) + 2)))

        changed = QRegion()
        if old is None or new is None:
            for r in (old, new):
                if r is not None:
                    changed += QRegion(r.adjusted(-2, -2, 2, 2))
        else:
            for xo, xn in ((old.left(), new.left()), (old.right(), new.right())):        # left, right
                if xo != xn:
                    changed += line(xo, old.top(), xo, old.bottom()) + line(xn, new.top(), xn, new.bottom())
                else:
                    if old.top() != new.top():
                        changed += line(xo, old.top(), xo, new.top())
                    if old.bottom() != new.bottom():
                        changed += line(xo, old.bottom(), xo, new.bottom())
            for yo, yn in ((old.top(), new.top()), (old.bottom(), new.bottom())):        # top, bottom
                if yo != yn:
                    changed += line(old.left(), yo, old.right(), yo) + line(new.left(), yn, new.right(), yn)
                else:
                    if old.left() != new.left():
                        changed += line(old.left(), yo, new.left(), yo)
                    if old.right() != new.right():
                        changed += line(old.right(), yo, new.right(), yo)
            changed += QRegion(old).xored(QRegion(new))
        if not changed.isEmpty():
            self.viewport().update(changed)

    def _band_rect(self) -> QRect:
        """The box in viewport coordinates."""
        offset = self._content_offset()
        a, b = self._band_press[0] - offset, self._band_end - offset
        # (from its corners: QRect.normalized() is a pixel off for a box drawn leftwards or up)
        return QRect(QPoint(min(a.x(), b.x()), min(a.y(), b.y())), QPoint(max(a.x(), b.x()), max(a.y(), b.y())))

    def _band_select(self) -> None:
        rect = self._band_rect()
        selection = self.selectionModel()
        if self._band_base is not None:
            selection.select(self._band_base, SEL.ClearAndSelect)
            flags = SEL.Select | SEL.Rows
        else:
            flags = SEL.ClearAndSelect | SEL.Rows
        if self.mode in ("details", "tree"):
            rect = self._rows_rect(rect)
            if rect is None:                             # the box only covers empty space
                if self._band_base is None:
                    selection.clearSelection()
                return
        self.setSelection(rect, flags)

    def _rows_rect(self, rect: QRect) -> Optional[QRect]:
        """Details / Tree select whole rows, and Qt only selects when both corners of the
        rectangle are on a row: the box is narrowed to the Name column and cut to the rows."""
        model = self.model()
        rows = model.rowCount()
        if rows == 0:
            return None
        last = model.index(rows - 1, 0)
        if self.mode == "tree":                          # the last row shown: deepest open last child
            while self.isExpanded(last) and model.rowCount(last):
                last = model.index(model.rowCount(last) - 1, 0, last)
        top = max(rect.top(), self.visualRect(model.index(0, 0)).top())
        bottom = min(rect.bottom(), self.visualRect(last).bottom())
        if top > bottom:
            return None
        x = self.visualRect(model.index(0, 0)).left() + 1
        return QRect(x, top, 1, bottom - top + 1)

    def _band_autoscroll(self) -> None:
        """The mouse is held beyond an edge: scroll that way, the box growing with it."""
        if self._band_end is None:
            return
        pos = self._band_mouse
        area = self.viewport().rect()
        old, offset = self._band_rect(), self._content_offset()
        moved = False
        for bar, value, low, high, per_item in (
                (self.verticalScrollBar(), pos.y(), area.top(), area.bottom(),
                 self.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerItem),
                (self.horizontalScrollBar(), pos.x(), area.left(), area.right(),
                 self.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerItem)):
            beyond = value - low if value < low else value - high if value > high else 0
            if not beyond:
                continue
            step = max(1, abs(beyond) // 20) if per_item else min(60, max(4, abs(beyond) // 2))
            before = bar.value()
            bar.setValue(before + (step if beyond > 0 else -step))
            moved = moved or bar.value() != before
        if moved:
            # Qt scrolls by moving the pixels already drawn (the box among them) and draws only
            # the strip that comes into view: repaint just what changed from where the old box
            # now sits, not the whole view.
            after = self._content_offset()
            shown = old.translated(offset.x() - after.x(), offset.y() - after.y())
            self._band_end = pos + self._content_offset()
            self._band_select()
            self._band_repaint(shown, self._band_rect())

    def _band_finish(self) -> None:
        if self._band_timer is not None:
            self._band_timer.stop()
        drawn = self._band_rect() if self._band_end is not None else None
        self._band_press = self._band_end = self._band_base = None
        if drawn is not None:
            self.setState(QAbstractItemView.State.NoState)
            self.viewport().update(drawn.adjusted(-1, -1, 1, 1))
        if self._band_notify is not None and self._band_notify.isActive():
            self._band_notify.stop()                     # the final selection, straight away
            self.host.on_view_selection_changed()

    def _paint_band(self) -> None:
        rect = self._band_rect()
        accent = QColor(self.ctx.theme.palette.get("accent", "#3d8ee8"))
        fill = QColor(accent)
        fill.setAlphaF(self.BAND_FILL)
        p = QPainter(self.viewport())
        p.fillRect(rect, fill)
        p.setPen(QPen(accent, 1))
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        p.end()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self.host.on_view_zoom(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.state() != QAbstractItemView.State.EditingState:
            entries = self.selected_entries()
            if entries:
                new_tab = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self.host.on_view_activate(entries, new_tab)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyboardSearch(self, text: str) -> None:
        """Typing letters in a view: open the instant filter (or jump to a name)."""
        if self.ctx.settings.get("behaviour.type_to_filter", True) and text.strip():
            self.host.on_view_type(text)
        else:
            super().keyboardSearch(text)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.host.on_view_focus()

    def contextMenuEvent(self, event) -> None:
        from PySide6.QtGui import QContextMenuEvent
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            idx = self.currentIndex()
            rect = self.visualRect(idx) if idx.isValid() else self.viewport().rect()
            global_pos = self.viewport().mapToGlobal(rect.center() if idx.isValid() else QPoint(30, 30))
            entries = self.selected_entries()
        else:
            global_pos = event.globalPos()
            idx = self.indexAt(self.viewport().mapFromGlobal(global_pos))
            # The menu is for what the button went DOWN on. (Windows opens it when the button comes up:
            # with the mouse moved meanwhile, it was the menu of some other item.)
            pressed, self._menu_for = self._menu_for, None
            if pressed is None and _menu_on_release():
                event.accept()               # the button went down somewhere else and was dragged here
                return
            if pressed is not None:
                idx = self.model().index_for_path(pressed) if pressed else QModelIndex()
            entry = self.entry_at(idx)
            if entry is None:
                self.clearSelection()
                entries = []
            else:
                if not self.selectionModel().isSelected(idx):
                    self.selectionModel().setCurrentIndex(idx, SEL.ClearAndSelect | SEL.Rows)
                entries = self.selected_entries()
        self.host.on_view_context_menu(global_pos, entries)
        event.accept()

    # ======================================================================
    # Drag & drop (works with other apps too: we offer/accept file URLs)
    # ======================================================================
    def startDrag(self, _supported_actions) -> None:
        # (the entries, not selectedIndexes(): that is every CELL, 400,000 of them for a big folder)
        entries = [e for e in self.selected_entries() if not (e.extra and e.extra.get("kind"))]
        if not entries:
            return
        mime = paths_to_mime(outermost(e.path for e in entries))        # (a folder brings what is in it)
        drag = QDrag(self)
        drag.setMimeData(mime)
        icon = self.model().index_for_path(entries[0].path).data(Qt.ItemDataRole.DecorationRole)
        picture, spot = drag_picture(self.ctx, self, icon, entries[0].name, len(entries))
        drag.setPixmap(picture)
        drag.setHotSpot(spot)
        self._dragged = True                          # (see mouseReleaseEvent)
        self._hover_item = -1
        old, self._hover_row = self._hover_row, -1
        self._update_row(old)                         # the row it started on doesn't stay lit
        # We never let Qt delete rows after a "move": our file operations do the
        # work and the folder refresh shows the result.
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction,
                  Qt.DropAction.CopyAction)

    def dragEnterEvent(self, event) -> None:
        if not has_files(event.mimeData()):
            event.ignore()                            # (a tab being dragged: the panel under the view takes it)
            return
        self._drop = DropSession(self.ctx, event.mimeData())
        event.accept()                                # (what happens here depends on where: dragMoveEvent)

    def dragMoveEvent(self, event) -> None:
        if not has_files(event.mimeData()):
            event.ignore()
            return
        if self._drop is None:
            self._drop = DropSession(self.ctx, event.mimeData())
        pos = event.position().toPoint()
        dest, index = self.drop_target(pos)
        self._show_drop(dest, index, self._drop.aim(event, dest))
        self._drop_mouse = pos
        if self._drop_timer is None:
            self._drop_timer = QTimer(self, interval=30, timeout=self._drop_scroll)
        if not self._drop_timer.isActive():
            self._drop_timer.start()

    def dragLeaveEvent(self, event) -> None:
        self._end_drop()
        event.accept()

    def dropEvent(self, event) -> None:
        session = self._drop or DropSession(self.ctx, event.mimeData())
        self._drop = session
        dest, _index = self.drop_target(event.position().toPoint())
        self._end_drop()
        if not session.drop(event, dest):
            return
        # You are working where you dropped: the keyboard, and the panel's outline, come here.
        if event.source() is None:
            self.window().activateWindow()            # (dragged in from another program)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.host.on_view_focus()

    # -- where it would land, and showing it ----------------------------------------------
    def drop_target(self, pos: QPoint) -> Tuple[Optional[str], Optional[QModelIndex]]:
        """(folder a drop at ``pos`` goes into, the row of that folder - None: the folder on show).

        In Details and Tree a folder is aimed at by its Name column. Its other columns count as empty
        space - a full view would otherwise have no place left to drop INTO THE FOLDER ON SHOW - unless
        the files are there already: then the whole row is the folder."""
        here = self.host.current_folder
        index = self.indexAt(pos)
        entry = self.entry_at(index)
        if entry is None or not entry.is_dir:
            return here, None
        if self.mode in ("details", "tree") and index.column() != 0 and here is not None \
                and not (self._drop is not None and self._drop.rules.all_in(here)):
            return here, None
        return entry.path, index.siblingAtColumn(0)

    def _drop_rect(self) -> Optional[QRect]:
        """The area lit up (viewport coordinates): a folder's row or icon, else the whole view."""
        if self._drop_on is None:
            return None
        area = self.viewport().rect()
        if self._drop_on == "":
            return area
        rect = self.visualRect(self.model().index_for_path(self._drop_on))
        if not rect.isValid():
            return None
        return QRect(area.left(), rect.top(), area.width(), rect.height()) if self.mode in ("details", "tree") else rect

    def _show_drop(self, dest: Optional[str], index: Optional[QModelIndex], plan) -> None:
        on = None if plan.op is None else (dest if index is not None else "")
        if on != self._drop_on:
            before = self._drop_rect()
            self._drop_on = on
            for rect in (before, self._drop_rect()):
                if rect is not None:
                    self.viewport().update(rect)
        text = self._drop.describe(dest, plan)
        if text != self._drop_text:
            self._drop_text = text
            if self._drop_hint is None:
                self._drop_hint = DropHint(self)
            self._drop_hint.say(text, plan.op is not None, self.ctx.theme.palette)

    def _end_drop(self) -> None:
        self._drop = None
        self._drop_still = 0
        if self._drop_timer is not None:
            self._drop_timer.stop()
        if self._drop_hint is not None:
            self._drop_hint.hide()
        self._drop_text = ""
        if self._drop_on is not None:
            self._drop_on = None
            self.viewport().update()

    def _paint_drop(self) -> None:
        rect = self._drop_rect()
        if rect is None:
            return
        accent = QColor(self.ctx.theme.palette.get("accent", "#3d8ee8"))
        p = QPainter(self.viewport())
        if self._drop_on:                             # onto a folder: filled
            fill = QColor(accent)
            fill.setAlphaF(0.22)
            p.fillRect(rect, fill)
        p.setPen(QPen(accent, 2))
        p.drawRect(rect.adjusted(1, 1, -1, -1))
        p.end()

    DROP_EDGE = 40                                    # px from an edge where holding the files scrolls
    DROP_WAIT = 8                                     # ...after this many ticks there (passing by doesn't)

    def _drop_scroll(self) -> None:
        """Files are held near the top or bottom: scroll that way, faster the nearer the edge."""
        if self._drop is None:
            return
        moved = False
        near = False
        for k, (bar, at, size, by_item) in enumerate((
                (self.verticalScrollBar(), self._drop_mouse.y(), self.viewport().height(),
                 self.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerItem),
                (self.horizontalScrollBar(), self._drop_mouse.x(), self.viewport().width(),
                 self.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerItem))):
            edge = min(self.DROP_EDGE, size // 5)
            depth = at - edge if at < edge else at - (size - edge) if at > size - edge else 0
            if not depth or bar.minimum() == bar.maximum():
                self._drop_carry[k] = 0.0
                continue
            near = True
            if self._drop_still < self.DROP_WAIT:
                continue
            share = min(1.0, abs(depth) / max(1, edge)) ** 2
            self._drop_carry[k] += (0.08 + 0.6 * share if by_item else 2 + 22 * share) * (1 if depth > 0 else -1)
            step = int(self._drop_carry[k])
            if step:
                self._drop_carry[k] -= step
                before = bar.value()
                bar.setValue(before + step)
                moved = moved or bar.value() != before
        self._drop_still = self._drop_still + 1 if near else 0
        if moved:                                     # other rows are under the mouse now
            dest, index = self.drop_target(self._drop_mouse)
            self._show_drop(dest, index, self._drop.plan(dest))
            self.viewport().update()                  # (scrolling moved the pixels, the highlight among them)

    # ======================================================================
    # "Loading…" / "This folder is empty" / error message
    # ======================================================================
    def set_message(self, text: str) -> None:
        if text != getattr(self, "_message", ""):
            self._message = text
            self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        self.paint_overlays()

    def paint_overlays(self) -> None:
        """What goes on top of the items: the drag box, where dragged files would land, and
        "Loading..." / "This folder is empty"."""
        if self._band_end is not None:
            self._paint_band()
        if self._drop_on is not None:
            self._paint_drop()
        message = getattr(self, "_message", "")
        if message and self.model() is not None and self.model().rowCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor(self.ctx.theme.palette.get("fg_dim", "#888888")))
            rect = self.viewport().rect().adjusted(20, 20, -20, -20)      # in the middle of the view
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), message)
            p.end()

    # ======================================================================
    def refresh_look(self) -> None:
        """Theme / folder colour / clipboard changed: repaint."""
        delegate = self.itemDelegate()
        if hasattr(delegate, "reset_caches"):
            delegate.reset_caches()
        self.viewport().update()
