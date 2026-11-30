"""
Column headers that look like the file views' everywhere.

    match_file_view_header(view)

for any QTreeView / QTreeWidget / QTableView with a column header:
  * the titles are bold (only "bold" is set, so typeface and size still follow
    the interface font when it changes);
  * the vertical scroll bar starts BELOW the header instead of running up beside it
    (HeaderCap), so the header row reaches the right edge of the view.

Used by the Details/Tree views, the transfer window, and the History, Rename and
Activity tabs, so every list with columns in PyExplorer reads the same.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyleOptionHeader, QTableView, QWidget


def column_header(view: QAbstractItemView) -> QHeaderView:
    return view.horizontalHeader() if isinstance(view, QTableView) else view.header()


class HeaderCap(QWidget):
    """An empty header section sitting on top of the vertical scroll bar.

    Qt runs the vertical scroll bar the full height of the view, up beside the
    column header. This piece fills that spot, so the header row reaches the
    right edge and the scroll bar starts exactly where the header ends. It is
    drawn by the header's own style (theme or system), so it always matches,
    and it follows the header's height (font, zoom) and visibility.
    """

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__()
        self._header = column_header(view)
        view.addScrollBarWidget(self, Qt.AlignmentFlag.AlignTop)
        self._watcher = _HeaderWatcher(self)
        self._header.installEventFilter(self._watcher)
        self.sync()

    def sync(self) -> None:
        header = self._header
        try:
            height = 0 if header.isHidden() else header.height()
        except RuntimeError:                       # the view is being destroyed: its header is gone
            return
        if self.maximumHeight() != height:
            self.setFixedHeight(height)
            self.setVisible(height > 0)

    def paintEvent(self, event) -> None:           # noqa: N802
        opt = QStyleOptionHeader()
        opt.initFrom(self._header)
        opt.rect = self.rect()
        opt.position = QStyleOptionHeader.SectionPosition.End
        opt.orientation = Qt.Orientation.Horizontal
        painter = QPainter(self)
        self._header.style().drawControl(QStyle.ControlElement.CE_HeaderSection, opt, painter, self._header)
        painter.end()


class _HeaderWatcher(QObject):
    """The header resized, showed or hid: the cap follows. Its font changed: it stays bold.
    (Moving a list into another widget - the transfer window into a tab, a table into its
    layout - makes Qt re-apply the style sheet's fonts, which dropped the header's bold.)"""

    TYPES = (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide)

    def __init__(self, cap: HeaderCap) -> None:
        super().__init__(cap)
        self._cap = cap

    def eventFilter(self, obj, event) -> bool:      # noqa: N802
        kind = event.type()
        if kind in self.TYPES:
            self._cap.sync()
        elif kind == QEvent.Type.FontChange and not obj.font().bold():
            obj.setFont(_bold())
        return False


def _bold() -> QFont:
    bold = QFont()                  # ONLY "bold" is set: typeface + size still follow the app font
    bold.setBold(True)
    return bold


def match_file_view_header(view: QAbstractItemView) -> HeaderCap:
    """Bold titles + the scroll bar cap, like the Details view. Returns the cap."""
    header = column_header(view)
    header.setFont(_bold())
    header.setHighlightSections(False)
    return HeaderCap(view)
