"""
"Open with…" - choose any installed application to open a file (right-click → Open With → Other
application…, and files no application is known for).

    ┌ Open with ─────────────────────────────────────┐
    │ Open “notes.xyz” with:                         │
    │ [ Search, or type a command                  ] │   filters as you type
    │   RECOMMENDED FOR .XYZ FILES                   │
    │     ▣ Text Editor        Edit text files       │
    │   ALL APPLICATIONS                             │
    │     ▣ Audacity           Record and edit audio │
    │     …                                          │
    │ [Browse…]                     [Open] [Cancel]  │
    └────────────────────────────────────────────────┘

The list shows at once, as it was last read (services/app_catalog.py), and is read again in the
background: something installed since appears by itself. Icons are fetched a few at a time, for
the rows on screen only. What you type can also be a command ("mpv --fs"): its row comes last.

``OpenWithDialog(...).run()`` returns the app (it has ``command([path])``), or None.
"""
from __future__ import annotations

import os
import shutil
from typing import Dict, List, NamedTuple, Optional

from PySide6.QtCore import QAbstractListModel, QFileInfo, QModelIndex, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QFileIconProvider, QHBoxLayout, QLineEdit,
                               QListView, QPushButton, QStyledItemDelegate, QStyle, QVBoxLayout)

from ..core.platform_info import IS_MAC, IS_WINDOWS
from ..services.app_catalog import search
from .elided_label import ElidedLabel

ICON = 24
ICONS_AT_ONCE = 6                        # fetched per turn of the event loop (Windows: some take 20 ms)


class Row(NamedTuple):
    app: object = None                   # None: a heading
    text: str = ""
    detail: str = ""


class AppListModel(QAbstractListModel):
    def __init__(self, fallback: QIcon, parent=None) -> None:
        super().__init__(parent)
        self.rows: List[Row] = []
        self._icons: Dict[str, QIcon] = {}
        self._wanted: List[str] = []     # icon names asked for by rows on screen, not fetched yet
        self._provider = QFileIconProvider()
        self._fallback = fallback
        self._timer = QTimer(self, interval=0, timeout=self._fetch_icons)

    def set_rows(self, rows: List[Row]) -> None:
        self.beginResetModel()
        self.rows = rows
        self._wanted.clear()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:     # noqa: N802, B008
        return 0 if parent.isValid() else len(self.rows)

    def flags(self, index):
        row = self.rows[index.row()]
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable if row.app is not None else Qt.ItemFlag.NoItemFlags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return row.text
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole and row.app is not None:
            return "\n".join(t for t in (row.text, row.detail) if t)
        if role == Qt.ItemDataRole.DecorationRole and row.app is not None:
            name = row.app.icon
            if name and name not in self._icons and name not in self._wanted:
                self._wanted.append(name)
                self._timer.start()
            return self._icons.get(name) or self._fallback
        return None

    def _fetch_icons(self) -> None:
        for name in self._wanted[:ICONS_AT_ONCE]:
            if IS_WINDOWS or IS_MAC:
                icon = self._provider.icon(QFileInfo(name))
            else:
                icon = QIcon(name) if name.startswith("/") else QIcon.fromTheme(name)
            self._icons[name] = icon if not icon.isNull() else self._fallback
        del self._wanted[:ICONS_AT_ONCE]
        if not self._wanted:
            self._timer.stop()
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.ItemDataRole.DecorationRole])


class _AppDelegate(QStyledItemDelegate):
    """Headings, and rows of an icon, the name, and what it is (dim)."""

    def __init__(self, ctx, parent) -> None:
        super().__init__(parent)
        self.ctx = ctx

    def sizeHint(self, option, index) -> QSize:          # noqa: N802
        row = index.data(Qt.ItemDataRole.UserRole)
        line = option.fontMetrics.height()
        return QSize(200, max(ICON, line) + 8 if row.app is not None else line + 14)

    def paint(self, painter, option, index) -> None:
        row = index.data(Qt.ItemDataRole.UserRole)
        pal = self.ctx.theme.palette
        r: QRect = option.rect
        painter.save()
        left = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if row.app is None:
            font = QFont(option.font)
            font.setBold(True)
            font.setPointSizeF(max(6.5, font.pointSizeF() * 0.85))
            painter.setFont(font)
            painter.setPen(QColor(pal.get("fg_dim", "#888")))
            painter.drawText(r.adjusted(8, 6, -8, 0), left, painter.fontMetrics().elidedText(
                row.text.upper(), Qt.TextElideMode.ElideRight, r.width() - 16))
            painter.restore()
            return
        option.widget.style().drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, option, painter, option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon is not None and not icon.isNull():
            icon.paint(painter, QRect(r.left() + 14, r.center().y() - ICON // 2, ICON, ICON))
        x = r.left() + 14 + ICON + 10
        fm = option.fontMetrics
        room = r.right() - 10 - x
        name = fm.elidedText(row.text, Qt.TextElideMode.ElideRight, max(60, int(room * 0.6)) if row.detail else room)
        painter.setPen(QColor(pal.get("select_fg" if selected else "fg", "#ddd")))
        painter.drawText(QRect(x, r.top(), room, r.height()), left, name)
        used = max(fm.horizontalAdvance(name) + 14, int(room * 0.42))
        if row.detail and room - used > 40:
            painter.setPen(QColor(pal.get("select_fg" if selected else "fg_dim", "#999")))
            painter.drawText(QRect(x + used, r.top(), room - used, r.height()), left,
                             fm.elidedText(row.detail, Qt.TextElideMode.ElideRight, room - used))
        painter.restore()


class _SearchEdit(QLineEdit):
    """The arrow keys move in the list while you type here."""

    def __init__(self, view: QListView, parent=None) -> None:
        super().__init__(parent)
        self._view = view
        self.moved = lambda: None        # (called when an arrow key chooses a row)

    def keyPressEvent(self, event) -> None:              # noqa: N802
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            self.moved()
            self._view.keyPressEvent(event)
            return
        super().keyPressEvent(event)


class OpenWithDialog(QDialog):
    def __init__(self, parent, ctx, path: str, mimes: List[str], unknown: bool = False) -> None:
        super().__init__(parent.window() if parent is not None else None)
        self.ctx, self.catalog, self.path = ctx, ctx.app_catalog, path
        self.name = ctx.vfs.resolve(path).basename(path)
        self.chosen = None
        self.system_picker = False       # "Windows' own list…" was pressed
        self._apps: Optional[list] = self.catalog.known()
        self._recommended: list = []
        self._reading = True
        self.setWindowTitle("Open with")
        layout = QVBoxLayout(self)
        ask = f"No application is known for “{self.name}”. Open it with:" if unknown else f"Open “{self.name}” with:"
        layout.addWidget(ElidedLabel(ask, self))
        self.view = QListView(self)
        self.view.setObjectName("OpenWithList")
        self.model = AppListModel(QIcon.fromTheme("application-x-executable", ctx.icons.symbol("external", force=True)), self)
        self.view.setModel(self.model)
        self.view.setItemDelegate(_AppDelegate(ctx, self.view))
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)                 # (typing always goes to the search field)
        self.view.doubleClicked.connect(lambda _i: self._open())
        self._touched = False            # a row was chosen by hand: it stays chosen while lists arrive
        self.view.pressed.connect(lambda _i: self._touch())
        self.search = _SearchEdit(self.view, self)
        self.search.setPlaceholderText("Search applications, or type a command (e.g. mpv --fs)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._typed)
        self.search.moved = self._touch
        layout.addWidget(self.search)
        layout.addWidget(self.view, 1)
        self.note = ElidedLabel("", self, objectName="Dim")
        layout.addWidget(self.note)
        row = QHBoxLayout()
        browse = QPushButton("Browse…", self, autoDefault=False)
        browse.setToolTip("Choose a program that isn't in the list")
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        if IS_WINDOWS and ctx.vfs.resolve(path).is_local:
            own = QPushButton("Windows’ own list…", self, autoDefault=False)
            own.setToolTip("Windows' window, which also has apps from the Microsoft Store and “Always use this app”")
            own.clicked.connect(self._use_system_picker)
            row.addWidget(own)
        row.addStretch(1)
        self.open_btn = QPushButton("Open", self, default=True)
        self.open_btn.clicked.connect(self._open)
        cancel = QPushButton("Cancel", self, autoDefault=False)
        cancel.clicked.connect(self.reject)
        row.addWidget(self.open_btn)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.view.selectionModel().currentChanged.connect(lambda *_: self._update_button())
        self.search.setFocus()
        self.resize(560, 560)
        self._fill()
        run = ctx.runner.submit
        run(self.catalog.recommended, path, mimes, pool="misc", on_done=self._got_recommended, on_error=lambda _e: None)
        run(self.catalog.read, pool="misc", on_done=self._got_apps, on_error=self._read_failed)

    # -- the list -----------------------------------------------------------------------
    def _alive(self) -> bool:
        from shiboken6 import isValid
        return isValid(self)

    def _got_recommended(self, apps: list) -> None:
        if self._alive():
            self._recommended = [a for a in apps if not a.hidden]
            self._fill()

    def _got_apps(self, apps: list) -> None:
        if not self._alive():
            return
        self._reading = False
        changed = apps != self._apps
        self._apps = apps
        self._fill() if changed else self._update_note()

    def _read_failed(self, exc: BaseException) -> None:
        if self._alive():
            self._reading = False
            self.note.setText(f"The applications could not be read: {exc}")

    def _command_row(self, text: str, matches: list) -> Optional[Row]:
        """What was typed, as a command - when it could be one."""
        words = text.split()
        if not words or (matches and not shutil.which(words[0].strip('"')) and not os.path.isfile(text.strip('"'))):
            return None
        return Row(self.catalog.custom(text), f"Run the command “{text}”", "")

    def _touch(self) -> None:
        self._touched = True

    def _typed(self, _text: str) -> None:
        self._touched = False                                  # (the best match is chosen again)
        self._fill()

    def _fill(self) -> None:
        """The rows for what is typed, the first one chosen - or still the one chosen by hand."""
        text = self.search.text().strip()
        keep = self._current() if self._touched else None
        apps = self._apps or []
        suggested = {a.id for a in self._recommended}
        rows: List[Row] = []

        def as_row(a) -> Row:
            return Row(a, a.name, a.detail)

        if text:
            best, rest = search(self._recommended, text), [a for a in search(apps, text) if a.id not in suggested]
            rows = [as_row(a) for a in best + rest]
            command = self._command_row(text, rows)
            if command is not None:
                rows.append(command)
        else:
            if self._recommended:
                ext = os.path.splitext(self.name)[1]
                rows.append(Row(None, f"Recommended for {ext} files" if ext else "Recommended"))
                rows += [as_row(a) for a in self._recommended]
            last = self.ctx.settings.get("behaviour.last_open_with", "")
            if last:
                rows.append(Row(None, "Last command"))
                rows.append(Row(self.catalog.custom(last), last, ""))
            others = [a for a in apps if a.id not in suggested]
            if others:
                rows.append(Row(None, "All applications" if not self._recommended else "Other applications"))
                rows += [as_row(a) for a in others]
        self.model.set_rows(rows)
        first = next((i for i, r in enumerate(rows) if r.app is not None and keep is not None and r.app.id == keep.id),
                     next((i for i, r in enumerate(rows) if r.app is not None), -1))
        if first >= 0:
            self.view.setCurrentIndex(self.model.index(first))
            if first <= 1:
                self.view.scrollToTop()
        self._update_note()
        self._update_button()

    def _update_note(self) -> None:
        if self._apps is None:
            self.note.setText("Looking for applications…" if self._reading else "No applications were found")
        else:
            found = sum(1 for r in self.model.rows if r.app is not None and r.app.id != "custom")
            total = len({a.id for a in self._apps} | {a.id for a in self._recommended})
            self.note.setText(f"{found:,} of {total:,} applications" if self.search.text().strip()
                              else f"{total:,} applications")

    def _current(self):
        index = self.view.currentIndex()
        row = self.model.rows[index.row()] if index.isValid() and index.row() < len(self.model.rows) else None
        return row.app if row is not None else None

    def _update_button(self) -> None:
        self.open_btn.setEnabled(self._current() is not None)

    # -- answers ------------------------------------------------------------------------
    def _open(self) -> None:
        app = self._current()
        if app is not None:
            self.chosen = app
            self.accept()

    def _browse(self) -> None:
        start = os.environ.get("ProgramFiles", "C:\\") if IS_WINDOWS else "/Applications" if IS_MAC else "/usr/bin"
        path, _ = QFileDialog.getOpenFileName(self, "Choose a program", start,
                                              "Programs (*.exe *.com *.bat *.cmd)" if IS_WINDOWS else "")
        if path:
            import shlex
            path = os.path.normpath(path)
            self.chosen = self.catalog.custom(path if IS_MAC else f'"{path}"' if IS_WINDOWS else shlex.quote(path))
            self.accept()

    def _use_system_picker(self) -> None:
        self.system_picker = True
        self.accept()

    def run(self):
        """The app chosen, or None (cancelled - or ``system_picker``: Windows asks itself)."""
        self.exec()
        return self.chosen
