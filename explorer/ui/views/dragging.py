"""
Dragging - files dragged out of a file view and onto one. (Other programs too: we offer and accept file URLs.)

Mixed into the file views (base.py). What a drop would do, and doing it, is ui/drag.py's DropSession; here is where it
would go, showing that, and scrolling while files are held near an edge.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QModelIndex, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView

from ...core.paths import outermost
from ..drag import DropHint, DropSession, drag_picture, has_files
from ..system_clipboard import paths_to_mime


class Dragging:
    DROP_EDGE = 40                                   # px from an edge where holding the files scrolls
    DROP_WAIT = 8                                    # ...after this many ticks there (passing by doesn't)
    _dragged = False                                 # files were dragged since the button went down
    _drop: Optional[DropSession] = None              # files being dragged over this view
    _drop_on: Optional[str] = None                   # lit up: a folder in it, "" the view itself, None nothing
    _drop_hint: Optional[DropHint] = None
    _drop_text = ""
    _drop_mouse = QPoint()
    _drop_timer: Optional[QTimer] = None             # scrolls while files are held near an edge
    _drop_still = 0
    _drop_carry: List[float]                         # (parts of a step, across and down)

    def startDrag(self, _supported_actions) -> None:         # noqa: N802
        # (the entries, not selectedIndexes(): that is every CELL, 400,000 of them for a big folder)
        entries = [e for e in self.selected_entries() if not (e.extra and e.extra.get("kind"))]
        if not entries:
            return
        drag = QDrag(self)
        drag.setMimeData(paths_to_mime(outermost(e.path for e in entries)))        # (a folder brings what is in it)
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

    def dragEnterEvent(self, event) -> None:                 # noqa: N802
        if not has_files(event.mimeData()):
            event.ignore()                            # (a tab being dragged: the panel under the view takes it)
            return
        self._drop = self._drop_session(event.mimeData())
        event.accept()                                # (what happens here depends on where: dragMoveEvent)

    def dragMoveEvent(self, event) -> None:                  # noqa: N802
        if not has_files(event.mimeData()):
            event.ignore()
            return
        if self._drop is None:
            self._drop = self._drop_session(event.mimeData())
        pos = event.position().toPoint()
        dest, index = self.drop_target(pos)
        self._show_drop(dest, index, self._drop.aim(event, dest))
        self._drop_mouse = pos
        if self._drop_timer is None:
            self._drop_carry = [0.0, 0.0]
            self._drop_timer = QTimer(self, interval=30, timeout=self._drop_scroll)
        if not self._drop_timer.isActive():
            self._drop_timer.start()

    def dragLeaveEvent(self, event) -> None:                 # noqa: N802
        self._end_drop()
        event.accept()

    def dropEvent(self, event) -> None:                      # noqa: N802
        session = self._drop = self._drop or self._drop_session(event.mimeData())
        dest, _index = self.drop_target(event.position().toPoint())
        self._end_drop()
        if not session.drop(event, dest):
            return
        # You are working where you dropped: the keyboard, and the panel's outline, come here.
        if event.source() is None:
            self.window().activateWindow()            # (dragged in from another program)
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.host.on_view_focus()

    def _drop_session(self, mime) -> DropSession:
        return DropSession(self.ctx, mime)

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
        if self.shows_columns and index.column() != 0 and here is not None \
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
        return QRect(area.left(), rect.top(), area.width(), rect.height()) if self.shows_columns else rect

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

    def _drop_scroll(self) -> None:
        """Files are held near the top or bottom: scroll that way, faster the nearer the edge."""
        if self._drop is None:
            return
        moved = near = False
        at, view = self._drop_mouse, self.viewport()
        for k, (bar, place, size, mode) in enumerate((
                (self.verticalScrollBar(), at.y(), view.height(), self.verticalScrollMode()),
                (self.horizontalScrollBar(), at.x(), view.width(), self.horizontalScrollMode()))):
            edge = min(self.DROP_EDGE, size // 5)
            depth = place - edge if place < edge else place - (size - edge) if place > size - edge else 0
            if not depth or bar.minimum() == bar.maximum():
                self._drop_carry[k] = 0.0
                continue
            near = True
            if self._drop_still < self.DROP_WAIT:
                continue
            share = min(1.0, abs(depth) / max(1, edge)) ** 2
            by_item = mode == QAbstractItemView.ScrollMode.ScrollPerItem
            self._drop_carry[k] += (0.08 + 0.6 * share if by_item else 2 + 22 * share) * (1 if depth > 0 else -1)
            step = int(self._drop_carry[k])
            if step:
                self._drop_carry[k] -= step
                before = bar.value()
                bar.setValue(before + step)
                moved = moved or bar.value() != before
        self._drop_still = self._drop_still + 1 if near else 0
        if moved:                                     # other rows are under the mouse now
            dest, index = self.drop_target(at)
            self._show_drop(dest, index, self._drop.plan(dest))
            view.update()                             # (scrolling moved the pixels, the highlight among them)
