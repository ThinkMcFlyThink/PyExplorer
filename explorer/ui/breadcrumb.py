"""
BreadcrumbBar - the address bar.

    Home › Documents › Projects › pyexplorer ›

* Click a part to go there (middle-click: open it in a new tab).
* Click a "›" for a menu of the sub-folders at that level.
* Click the empty space (or press Ctrl+L) to type a path. Local paths
  auto-complete; network URIs like sftp://me@server/var/www work too.
* When the path is too long, the first parts fold into a "«" menu (point at the bar to see all of it).
* You can drop files onto a part to copy/move them there.
* A note can stand at the right end: the branch of a Git repository, with a menu of its own (set_note).
"""
from __future__ import annotations

from typing import Callable, List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QCompleter, QFileSystemModel, QLineEdit, QMenu, QSizePolicy, QStackedWidget,
                               QToolTip, QWidget)

from ..core import gestures
from ..core.events import Topics
from . import symbols
from .drag import DropSession, has_files
from .elided_label import fit
from .safe_text import plain_tip

SEP = "›"


class Note(NamedTuple):
    """What stands at the right end of the address bar."""
    symbol: str                                       # a line icon (ui/symbols.py)
    name: str                                         # shortened if it is long
    extra: str = ""                                   # after it, always whole: "↑2 ↓1"
    tip: str = ""
    menu: Optional[Callable[[object], None]] = None   # a click: (where, on the screen)


class _Crumbs(QWidget):
    """The painted row of clickable parts."""

    def __init__(self, bar: "BreadcrumbBar") -> None:
        super().__init__(bar)
        self.bar = bar
        self.ctx = bar.ctx
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hits: List[Tuple[str, int, float, float]] = []      # (kind, crumb index, x1, x2)
        self._hover: Optional[Tuple[str, int]] = None
        self._drop: Optional[DropSession] = None                  # files being dragged over the address bar
        self._first = 0
        self._last_name = ""
        self._note_name = ""                                      # the note's name, as it fits

    def sizeHint(self) -> QSize:
        # As tall as a text field (theme.metrics: text + 2 + 2x3 padding + 2x1 border),
        # so the address bar and the filter field under it are the same height.
        return QSize(200, QFontMetrics(self.font()).height() + 10)

    # -- layout + painting ------------------------------------------------------
    def _layout(self) -> None:
        crumbs = self.bar.crumbs
        fm, bold_fm = QFontMetrics(self.font()), QFontMetrics(self._bold())
        pad, gap = 8, 4
        note, note_hit = self.bar.note, None
        if note is not None:
            icon, extra = fm.height(), fm.horizontalAdvance("  " + note.extra) if note.extra else 0
            room = self.width() * 2 // 5 - icon - extra - 2 * pad      # (the path comes first)
            if room >= fm.averageCharWidth() * 4:
                self._note_name = fit(fm, note.name, room)
                x2 = self.width() - 4.0
                note_hit = ("note", 0, x2 - (icon + 2 + fm.horizontalAdvance(self._note_name) + extra + 2 * pad), x2)
        # (keep a free area that starts editing)
        avail = int(note_hit[2] if note_hit else self.width()) - 40

        def width_of(i: int) -> int:
            m = bold_fm if i == len(crumbs) - 1 else fm
            return m.horizontalAdvance(crumbs[i][0]) + 2 * pad + fm.horizontalAdvance(SEP) + 2 * gap

        first = 0
        overflow_w = fm.horizontalAdvance("«") + 2 * pad
        while first < len(crumbs) - 1 and \
                sum(width_of(i) for i in range(first, len(crumbs))) + (overflow_w if first else 0) > avail:
            first += 1
        self._first = first
        # One name longer than the whole bar: it gives up its middle (the tooltip has all of the path).
        last = len(crumbs) - 1
        spare = avail - (overflow_w if first else 0) - fm.horizontalAdvance(SEP) - 2 * gap - 2 * pad
        self._last_name = fit(bold_fm, crumbs[last][0], max(40, spare)) if crumbs else ""
        hits = []
        x = 4.0
        if first:
            hits.append(("overflow", 0, x, x + overflow_w))
            x += overflow_w
        for i in range(first, len(crumbs)):
            m = bold_fm if i == len(crumbs) - 1 else fm
            w = m.horizontalAdvance(self._last_name if i == last else crumbs[i][0]) + 2 * pad
            hits.append(("crumb", i, x, x + w))
            x += w
            sw = fm.horizontalAdvance(SEP) + 2 * gap
            hits.append(("sep", i, x, x + sw))
            x += sw
        if note_hit:
            hits.append(note_hit)
        self._hits = hits

    def _bold(self) -> QFont:
        f = QFont(self.font())
        f.setBold(True)
        return f

    def paintEvent(self, event) -> None:
        self._layout()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.ctx.theme.palette
        p.setPen(QColor(pal["border"]))
        p.setBrush(QColor(pal["entry"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)    # (= text fields' radius)
        h = self.height()
        crumbs = self.bar.crumbs
        for kind, i, x1, x2 in self._hits:
            if self._hover == (kind, i):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(pal["hover"]))
                p.drawRoundedRect(QRectF(x1, 3, x2 - x1, h - 6), 4, 4)
            rect = QRectF(x1, 0, x2 - x1, h)
            if kind == "overflow":
                p.setPen(QColor(pal["fg_dim"]))
                p.setFont(self.font())
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "«")
            elif kind == "crumb":
                last = i == len(crumbs) - 1
                p.setFont(self._bold() if last else self.font())
                p.setPen(QColor(pal["fg"]))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._last_name if last else crumbs[i][0])
            elif kind == "note":
                note, dim = self.bar.note, QColor(pal["fg_dim"])
                side = QFontMetrics(self.font()).height()
                symbols.draw(p, QRectF(x1 + 8, (h - side) / 2, side, side).adjusted(1, 1, -1, -1), note.symbol, dim)
                p.setFont(self.font())
                p.setPen(dim)
                p.drawText(rect.adjusted(8 + side + 2, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           self._note_name + ("  " + note.extra if note.extra else ""))
            else:
                p.setFont(self.font())
                p.setPen(QColor(pal["fg_dim"]))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, SEP)
        p.end()

    # -- what the pointer is on -----------------------------------------------------
    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            hit = self._hit(event.pos().x())
            if hit and hit[0] == "note":
                text = self.bar.note.tip
            else:                                  # (the whole path, if some of it doesn't show)
                crumbs = self.bar.crumbs
                whole = not self._first and (not crumbs or self._last_name == crumbs[-1][0])
                text = "" if whole else self.bar.shown_path()
            if text:
                QToolTip.showText(event.globalPos(), plain_tip(text), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    # -- mouse ---------------------------------------------------------------------
    def _hit(self, x: float):
        for kind, i, x1, x2 in self._hits:
            if x1 <= x < x2:
                return kind, i
        return None

    def mouseMoveEvent(self, event) -> None:
        hit = self._hit(event.position().x())
        if hit != self._hover:
            self._hover = hit
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        hit = self._hit(event.position().x())
        middle = event.button() == Qt.MouseButton.MiddleButton
        if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            return
        if hit is None:
            if not middle:
                self.bar.start_edit()
            return
        kind, i = hit
        crumbs = self.bar.crumbs
        global_pos = self.mapToGlobal(event.position().toPoint())
        if kind == "crumb":
            self.bar.on_navigate(crumbs[i][1], middle)
        elif kind == "sep":
            self.bar.subfolder_menu(crumbs[i][1], global_pos)
        elif kind == "note":
            if self.bar.note.menu is not None and not middle:
                self.bar.note.menu(global_pos)
        elif kind == "overflow":
            menu = QMenu(self)
            for label, path in crumbs[:self._first]:
                menu.addAction(fit(menu.fontMetrics(), label, 420)).triggered.connect(
                    lambda _=False, p=path: self.bar.on_navigate(p, False))
            menu.exec(global_pos)

    def contextMenuEvent(self, event) -> None:
        hit = self._hit(event.pos().x())
        if hit and hit[0] == "note" and self.bar.note.menu is not None:
            self.bar.note.menu(event.globalPos())
            return
        path = self.bar.crumbs[hit[1]][1] if hit and hit[0] == "crumb" else self.bar.path
        menu = QMenu(self)
        menu.addAction("Open in new tab").triggered.connect(lambda: self.bar.on_navigate(path, True))
        menu.addAction("Copy path").triggered.connect(lambda: self.ctx.commands.copy_text(path))
        menu.addAction("Edit location…").triggered.connect(self.bar.start_edit)
        menu.exec(event.globalPos())

    # -- dropping files on a crumb -------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if has_files(event.mimeData()):
            self._drop = DropSession(self.ctx, event.mimeData())
            event.accept()

    def dragMoveEvent(self, event) -> None:
        hit = self._hit(event.position().x())
        self._hover = hit
        self.update()
        if hit and hit[0] == "crumb" and self._drop is not None:
            self._drop.aim(event, self.bar.crumbs[hit[1]][1])
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop = None
        self._hover = None
        self.update()

    def dropEvent(self, event) -> None:
        hit = self._hit(event.position().x())
        self._hover = None
        self.update()
        session, self._drop = self._drop or DropSession(self.ctx, event.mimeData()), None
        if hit and hit[0] == "crumb":
            session.drop(event, self.bar.crumbs[hit[1]][1])


_FOLDER_MODEL = None


def _shared_folder_model() -> QFileSystemModel:
    """One folder model for every tab's path completion."""
    global _FOLDER_MODEL
    if _FOLDER_MODEL is None:
        from PySide6.QtCore import QDir
        from PySide6.QtWidgets import QApplication
        _FOLDER_MODEL = QFileSystemModel(QApplication.instance())
        _FOLDER_MODEL.setRootPath("")
        _FOLDER_MODEL.setFilter(QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)
    return _FOLDER_MODEL


class _PathEdit(QLineEdit):
    def __init__(self, bar: "BreadcrumbBar") -> None:
        super().__init__(bar)
        self.bar = bar

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.bar.stop_edit()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if not (self.completer() and self.completer().popup().isVisible()):
            self.bar.stop_edit()


class BreadcrumbBar(QStackedWidget):
    def __init__(self, ctx, on_navigate: Callable[[str, bool], None], parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.on_navigate = on_navigate
        self.path = ""
        self.crumbs: List[Tuple[str, str]] = []
        self.note: Optional[Note] = None
        self.crumb_widget = _Crumbs(self)
        self.edit = _PathEdit(self)
        self.addWidget(self.crumb_widget)
        self.addWidget(self.edit)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Auto-complete local folder paths (Qt reads the disk in its own thread).
        completer = QCompleter(_shared_folder_model(), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.edit.setCompleter(completer)
        self.edit.returnPressed.connect(self._commit)
        self._unsub = ctx.bus.subscribe(Topics.THEME_CHANGED, lambda **_: self.crumb_widget.update())
        self.destroyed.connect(lambda *_: self._unsub())

    def sizeHint(self) -> QSize:
        return QSize(300, max(self.crumb_widget.sizeHint().height(), self.edit.sizeHint().height()))

    def set_path(self, path: str) -> None:
        self.path = path
        try:
            self.crumbs = self.ctx.vfs.resolve(path).breadcrumbs(path)
        except OSError:
            self.crumbs = [(path, path)]
        self.crumb_widget.update()

    def set_note(self, note: Optional[Note]) -> None:
        """What stands at the right end (None: nothing)."""
        if (note is None) != (self.note is None) or (note and note[:4] != self.note[:4]):
            self.crumb_widget.update()
        self.note = note

    def shown_path(self) -> str:
        """The path as people write it (and as it is edited)."""
        try:
            return self.ctx.vfs.resolve(self.path).display(self.path)
        except OSError:
            return self.path

    def subfolder_menu(self, folder: str, global_pos) -> None:
        """List the folder's sub-folders in the background, then pop up a menu."""
        def show(entries) -> None:
            dirs = sorted((e for e in entries if e.is_dir and not e.hidden), key=lambda e: e.name.lower())
            menu = QMenu(self)
            if not dirs:
                menu.addAction("(no sub-folders)").setEnabled(False)
            for e in dirs[:80]:
                act = menu.addAction(self.ctx.icons.folder_for(e.path), fit(menu.fontMetrics(), e.name, 420))
                act.triggered.connect(lambda _=False, p=e.path: self.on_navigate(p, False))
            if len(dirs) > 80:
                menu.addAction(f"… {len(dirs) - 80} more").setEnabled(False)
            menu.exec(global_pos)

        self.ctx.scanner.list_all(folder, show, lambda exc: None)

    # -- edit mode -------------------------------------------------------------------
    def start_edit(self) -> None:
        text = self.shown_path()
        if text.startswith("computer://"):
            text = ""
        self.edit.setText(text)
        self.setCurrentWidget(self.edit)
        self.edit.setFocus()
        self.edit.selectAll()

    def stop_edit(self) -> None:
        if self.currentWidget() is self.edit:
            self.setCurrentWidget(self.crumb_widget)

    def _commit(self) -> None:
        text = self.edit.text().strip()
        self.stop_edit()
        if text and gestures.run(self.ctx, gestures.ADDRESS_ENTER, text=text, folder=self.path):
            return                               # e.g. "cmd" opened a terminal here (Settings -> Keyboard and mouse -> Gestures)
        if text:
            self.on_navigate(text, False)
