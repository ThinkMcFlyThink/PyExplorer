"""
FileDelegate - how the file views draw an item (cells.py draws any list's cells; this adds what files have).

* The Details table lights up the whole row under the mouse, and there are no dotted focus boxes.
* Headings of groups, the line under pinned items, the Badges column, drives with their "how full" bar and eject button.
* Renaming in place pre-selects the name without its extension.

MatchLineDelegate - Search's "Matching line" column.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionViewItem, QToolTip

from ...core.fileinfo import FileEntry
from .. import badges, eject_button, symbols
from .cells import ACTIVE_I, ENABLED_I, LEFT_MIDDLE, MOUSE_OVER_I, SELECTED_I, CellDelegate

# paint() runs for every visible cell on every repaint: its flags are worked out once, here.
_HAS_FOCUS, _SELECTED, _MOUSE_OVER = QStyle.StateFlag.State_HasFocus, QStyle.StateFlag.State_Selected, QStyle.StateFlag.State_MouseOver
_NO_FOCUS, _NO_FOCUS_HOVER = ~_HAS_FOCUS, ~(_HAS_FOCUS | _MOUSE_OVER)
_HAS_TEXT = QStyleOptionViewItem.ViewItemFeature.HasDisplay
_HAS_ICON = QStyleOptionViewItem.ViewItemFeature.HasDecoration
_ALTERNATE = QStyleOptionViewItem.ViewItemFeature.Alternate
_TEXT, _HIGHLIGHTED_TEXT = QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText
_COLOUR_GROUPS = (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled)
_CELL, _CELL_TEXT = QStyle.ControlElement.CE_ItemViewItem, QStyle.SubElement.SE_ItemViewItemText


class FileDelegate(CellDelegate):
    def __init__(self, view) -> None:
        super().__init__(view, view.ctx)
        self._full_row = view.full_row_hover
        # Views with one item per row draw a line under the items pinned to the top (core/pins.py).
        self._group_line = view.mode in ("details", "tree", "columns") and not view.host.is_utility    # (search results aren't grouped)

    def sizeHint(self, option, index) -> QSize:
        view, size = self._view, super().sizeHint(option, index)
        width = size.width() + (view.group_indent if index.column() == 0 else 0)
        # (Tree: rows as tall as in Details)
        return QSize(width, view.row_height() if view.mode == "tree" else size.height() + view.extra_row_space())

    def initStyleOption(self, option, index) -> None:           # noqa: N802
        super().initStyleOption(option, index)
        if index.column() and index.model().columns[index.column()] in ("location", "origin"):
            option.textElideMode = Qt.TextElideMode.ElideLeft    # (a path: its end says which folder it is)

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
        painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()), LEFT_MIDDLE, title)
        x += fm.horizontalAdvance(title) + 8
        painter.setFont(view.font())
        painter.setPen(dim)
        painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()), LEFT_MIDDLE, count)
        x += view.fontMetrics().horizontalAdvance(count) + 10
        painter.setPen(QPen(line, 1))
        if x < rect.right() - 8:
            painter.drawLine(QPointF(x, middle - 0.5), QPointF(rect.right() - 8, middle - 0.5))
        painter.restore()

    def paint(self, painter, option, index) -> None:
        # Hot path (every visible cell, every frame): plain-number flag tests, one model call.
        view, model = self._view, index.model()
        if index.internalId() == 0 and index.row() in model.heading_rows:
            if index.column() == 0:
                self.draw_heading(view, painter, view.heading_rect(option.rect), model.entry(index), index.row() == view._hover_item)
            return
        state, drives = option.state.value, view.host.path == "computer://"
        if self._full_row and index.row() == view._hover_row and not state & SELECTED_I:
            painter.fillRect(option.rect, self.colours().hover)           # Details: the whole row lights up
        fast = view.ctx.theme.name != "system" and state & ENABLED_I and not drives
        if not (fast and self._paint_fast(view, painter, option, index, state)):
            option.state &= _NO_FOCUS_HOVER if self._full_row else _NO_FOCUS
            if drives:
                self._paint_drive(view, painter, option, index)
                return
            indent = view.group_indent if index.column() == 0 else 0
            if indent and not view.indents_whole_item:
                self._paint_indented(view, painter, option, index, indent)
            else:
                if indent:                               # (List: the whole item moves right)
                    option.rect = option.rect.adjusted(indent, 0, 0, 0)
                super().paint(painter, option, index)
        self.paint_extras(view, painter, option.rect, index)

    def _paint_indented(self, view, painter, option, index, indent: int) -> None:
        """Qt's own drawing of a cell (the "system" theme), with its icon and name ``indent`` further right
        (under a group's heading): the background as wide as the cell, then what is in it, without one -
        drawn twice, a see-through selection would show where the two overlap."""
        style = view.style()
        back = self._option(option, index)
        back.text, back.icon = "", QIcon()
        back.features &= ~(_HAS_TEXT | _HAS_ICON)
        style.drawControl(_CELL, back, painter, view)
        front = self._option(option, index)
        front.rect = option.rect.adjusted(indent, 0, 0, 0)
        if front.state & _SELECTED:                     # (its colours, without its background)
            for group in _COLOUR_GROUPS:
                front.palette.setColor(group, _TEXT, front.palette.color(group, _HIGHLIGHTED_TEXT))
        front.state &= ~(_SELECTED | _MOUSE_OVER | _HAS_FOCUS)
        front.features &= ~_ALTERNATE
        front.backgroundBrush = QBrush()
        style.drawControl(_CELL, front, painter, view)

    def _option(self, option, index) -> QStyleOptionViewItem:
        """All that Qt's style needs to know to draw the cell."""
        own = QStyleOptionViewItem(option)
        self.initStyleOption(own, index)
        return own

    def paint_extras(self, view, painter, rect: QRect, index) -> None:
        """What goes on top of a cell: the Badges column's marks, the line under pinned items."""
        if index.column() and index.model().columns[index.column()] == "badges":
            entry = index.model().entry(index)
            if entry is not None:
                badges.paint(painter, rect, badges.badges_for(view.ctx, index.model(), entry), view.ctx.theme.palette)
        if self._group_line and view.ctx.pins is not None and view.ctx.pins.has_any():
            self._pinned_line(view, view.ctx.pins, painter, rect, index)

    # -- drawing a cell ourselves (cells.py) -----------------------------------------------
    def _paint_fast(self, view, painter, option, index, state: int) -> bool:
        """The delegate's way in (Qt calls it per cell): see draw_cell."""
        return self.draw_cell(view, painter, option.rect, index, index.model(), state, option.font,
                              option.fontMetrics, option.decorationSize.width(), lambda: option)

    def draw_indent(self, painter, rect: QRect, state: int) -> None:
        """Tree: a row's background left of its name, where the arrows are."""
        if state & SELECTED_I:
            colours = self.colours()
            painter.fillRect(rect, colours.select if state & ACTIVE_I else colours.select_inactive)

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
        select, select_inactive, select_fg, fg, dim, hover = self.colours()
        if state & SELECTED_I:
            fill, ink = (select, select_fg) if state & ACTIVE_I else (select_inactive, fg)
        else:
            fill = hover if state & MOUSE_OVER_I and not self._full_row else None
            ink = (dimmed if isinstance(dimmed, QColor) else dim) if dimmed else fg
        # Under a group's heading the icon and name move right (ViewBehaviour.group_indent); the background
        # stays as wide as the cell, so a row is lit up all along - but a List item is a box of its own.
        content, number = rect, index.column()
        if number == 0 and view.group_indent:
            content = rect.adjusted(view.group_indent, 0, 0, 0)
            if view.indents_whole_item:
                rect = content
        column = model.columns[number]
        key = (content.width(), content.height(), icon is not None, column in ("size", "location", "origin") and column,
               decoration, fm.height())
        layout = self._layouts.get(key) or self._lay_out(key, content, index, make_option)
        self._draw(painter, rect, content, layout, state, fill, text, icon, ink, font, fm)
        return True

    @staticmethod
    def _pinned_line(view, pins, painter, rect: QRect, index) -> None:
        """Under the last pinned item of a folder (when unpinned items follow): a thin accent line,
        so the pinned ones read as a group of their own."""
        model = index.model()
        entry = model.entry(index)
        if entry is None or not pins.contains(entry):
            return
        after = model.entry(index.siblingAtRow(index.row() + 1))
        if after is None or pins.contains(after):
            return
        colour = QColor(view.ctx.theme.palette.get("accent", "#3d8ee8"))
        colour.setAlphaF(0.55)
        left = rect.left()
        if view.mode == "tree" and index.column() == 0:        # (and under the row's arrow, left of its cell:
            left -= view.indentation()                         # from the left edge, or in an open folder from
            if view.group_indent and index.parent().isValid():   # its arrow - moved right in groups)
                left += view.group_indent
            left = max(0, left)
        painter.fillRect(left, rect.bottom(), rect.right() + 1 - left, 1, colour)

    # -- Computer view: drives ------------------------------------------------------
    @staticmethod
    def _drive(view, index) -> Optional[FileEntry]:
        """What is in this row, if this is its Name cell."""
        model = index.model()
        return model.entry(index) if not view.shows_columns or model.columns[index.column()] == "name" else None

    def _paint_drive(self, view, painter, option, index) -> None:
        """A drive's cell: a "how full" bar under its name, and for a mounted drive
        we can unmount, an eject button at the end of its Name cell."""
        button, entry = self.eject_rect(view, option.rect, index), self._drive(view, index)
        if button is None:
            super().paint(painter, option, index)
        else:
            own, style = self._option(option, index), view.style()
            if view.mode != "icons":                          # (Icons: the button sits in the corner)
                own.text = eject_button.elide_before(own.text, style.subElementRect(_CELL_TEXT, own, view), button, own.fontMetrics)
            style.drawControl(_CELL, own, painter, view)
        if entry is not None and entry.parent == "computer://" and view.ctx.drive_usage:
            usage = view.ctx.drive_usage.get(entry.path)
            if usage is not None:                             # a thin bar under the drive's name
                self._usage_bar(view, painter, option, index, usage)
        if button is not None:
            eject_button.paint(painter, button, view.ctx.theme.palette, hovered=view._eject_hover == entry.path,
                               selected=bool(option.state & _SELECTED))

    @classmethod
    def eject_rect(cls, view, cell: QRect, index) -> Optional[QRect]:
        """Where this cell's eject button goes, or None if it has none: only the Name
        cell of a mounted drive we can unmount (see services/devices.Device.can_unmount)."""
        entry = cls._drive(view, index)
        if entry is None or not (entry.extra and entry.extra.get("unmountable")):
            return None
        place = eject_button.corner_rect if view.mode == "icons" else eject_button.button_rect
        return place(cell, eject_button.side_for(view.fontMetrics()))

    def _usage_bar(self, view, painter, option, index, usage) -> None:
        from ..usage_bar import BAR_HEIGHT, bar_rect, paint_usage_bar, text_margin
        if view.mode == "icons":                              # under the (one or two line) name, centred
            r = QRectF(option.rect)
            rect = QRectF(r.left() + 12, r.bottom() - 4 - BAR_HEIGHT, r.width() - 24, BAR_HEIGHT)
        else:
            text = view.style().subElementRect(_CELL_TEXT, self._option(option, index), view)
            rect = bar_rect(text, option.rect, text_margin(view.style(), view))
        paint_usage_bar(painter, rect, usage.fraction, view.ctx.theme.palette, selected=bool(option.state & _SELECTED))

    def helpEvent(self, event, view, option, index) -> bool:   # noqa: N802
        path = view._eject_at(event.pos())
        if path:
            QToolTip.showText(event.globalPos(), view.ctx.commands.eject_button_action(path)[0], view)
            return True
        if not view.ctx.settings.get("view.tooltips", True):
            return True
        return super().helpEvent(event, view, option, index)

    # -- renaming in place ----------------------------------------------------------
    def setEditorData(self, editor, index) -> None:            # noqa: N802
        super().setEditorData(editor, index)
        if isinstance(editor, QLineEdit):
            name, entry = editor.text(), index.model().entry(index)
            dot = name.rfind(".")
            end = dot if entry is not None and not entry.is_dir and dot > 0 else len(name)
            QTimer.singleShot(0, lambda: editor.setSelection(0, end))        # (after Qt has selected all of it)

    def updateEditorGeometry(self, editor, option, index) -> None:     # noqa: N802
        """The box goes where the name is drawn, which is further right under a group's heading."""
        indent = self._view.group_indent if index.column() == 0 else 0
        if indent:
            option = QStyleOptionViewItem(option)
            option.rect = option.rect.adjusted(indent, 0, 0, 0)
        super().updateEditorGeometry(editor, option, index)


class MatchLineDelegate(FileDelegate):
    """For the Search tab's "Matching line" column only (set per column, so
    folder tabs never pay for it). The matched text is drawn in bold italic;
    a long line is cut at the END (it starts just before the match), never in
    the middle where the match is."""

    def paint(self, painter, option, index) -> None:
        view, entry = self._view, index.model().entry(index)
        extra = (entry.extra or {}) if entry is not None else {}
        text = extra.get("snippet", "")
        start, end = extra.get("match", (0, 0))
        own, style = self._option(option, index), view.style()
        own.text = ""                                   # the cell without its text: background, selection, hover
        own.state &= _NO_FOCUS_HOVER if self._full_row else _NO_FOCUS
        selected = bool(own.state & _SELECTED)
        if self._full_row and index.row() == view._hover_row and not selected:
            painter.fillRect(own.rect, self.colours().hover)
        style.drawControl(_CELL, own, painter, view)
        if not text:
            return
        rect = style.subElementRect(_CELL_TEXT, own, view).adjusted(2, 0, -2, 0)
        painter.save()
        painter.setPen(own.palette.color(_HIGHLIGHTED_TEXT if selected else _TEXT))
        strong = QFont(own.font)
        strong.setBold(True)
        strong.setItalic(True)
        x = rect.left()
        for piece, font in ((text[:start], own.font), (text[start:end], strong), (text[end:], own.font)):
            room, fm = rect.right() - x, QFontMetrics(font)
            if not piece or room <= 0:
                continue
            painter.setFont(font)
            shown = piece if fm.horizontalAdvance(piece) <= room else fm.elidedText(piece, Qt.TextElideMode.ElideRight, room)
            painter.drawText(QRect(x, rect.top(), room, rect.height()), LEFT_MIDDLE, shown)
            x += fm.horizontalAdvance(shown)
            if shown != piece:
                break
        painter.restore()
