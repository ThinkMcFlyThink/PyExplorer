"""
Sidebar - the user's own categories of places (see core/categories.py).

* Click an item to open it, middle-click to open it in a new tab.
* Right-click for: new/rename/delete category, rename/remove/move items,
  add the current folder, a drive, or a network location.
* Drag items to reorder them or move them into another category.
* Drag folders from a file view (or another app) onto a category to add
  them, or onto an item to copy/move files into that place.

It only DISPLAYS the categories; every change goes through ctx.categories,
which saves and announces CATEGORIES_CHANGED, and then we rebuild.

Live sections (categories with "auto": drives | network | cloud) also show
what is plugged in, mounted or synced right now, from ctx.devices. Those rows
are rebuilt on DEVICES_CHANGED; right-click one to hide it, or drag it into
another category to keep a permanent shortcut. The trash is the last row of the
drives' section: drop files on it to delete them. The tags something has are a
section too (core/tags.py): click one to see everything that has it, drop files on
it to give it to them.

Drive rows (live ones, and the user's own drive/network/cloud shortcuts) get a
thin bar under their name showing how full they are (ui/usage_bar.py, numbers
from ctx.drive_usage); the tooltip adds "X free of Y". Section headers have a
little air above them and a fold arrow at their end (SidebarDelegate): click a
header to fold or unfold its section (remembered in categories.json).
"""
from __future__ import annotations

from typing import Optional, Tuple

from PySide6.QtCore import QMimeData, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QDrag, QFont
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QMenu, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QToolTip, QTreeWidget, QTreeWidgetItem)

from ..core.events import Topics
from ..core.categories import AUTO_SECTIONS
from ..core.platform_info import user_dirs
from ..services.devices import Device
from ..vfs.tagged import is_tag_path, name_in, uri_of
from ..vfs.trash import ROOT as TRASH
from . import dialogs, eject_button, symbols
from .drag import DropSession, has_files
from .safe_text import plain_tip
from .usage_bar import ROW_EXTRA, bar_rect, paint_usage_bar, text_margin

ITEM_MIME = "application/x-pyexplorer-sidebar-item"
KIND_ROLE = Qt.ItemDataRole.UserRole          # ("cat", cat id) | ("item", item id) | ("live", "cat id\npath")
LIVE_PREFIX = "live\n"                        # ITEM_MIME payload for a dragged live entry
USAGE_ROLE = Qt.ItemDataRole.UserRole + 1     # path to show a "how full" bar for (drive rows only)
EJECT_ROLE = Qt.ItemDataRole.UserRole + 2     # path of a mounted drive we can unmount: the row gets a ⏏ button
DRIVE_KINDS = {"drive", "removable", "network", "cloud", "optical"}
HEADER_GAP = 8                                # air above each section header (after the first)
TRASH_ROW = Device("Trash", TRASH, "trash", "drives", detail="What you deleted, until you empty it")


class SidebarDelegate(QStyledItemDelegate):
    """Draws the sidebar's rows, with four touches:
    * a section header (PLACES, DRIVES…) has some air above it, so the sections read as groups;
    * a section header ends in a small fold arrow (▾ open, ▸ folded); a click on the header folds it;
    * a drive row has a thin "how full" bar under its name (ui/usage_bar.py), and the
      numbers in its tooltip;
    * a mounted drive we can unmount has an eject button at the end of its row
      (ui/eject_button.py); its name is shortened to stop before it."""

    def __init__(self, sidebar: "Sidebar") -> None:
        super().__init__(sidebar)
        self.sidebar = sidebar

    def _usage(self, index):
        path = index.data(USAGE_ROLE)
        return self.sidebar.ctx.drive_usage.get(path) if path and self.sidebar.ctx.drive_usage else None

    @staticmethod
    def _header_gap(index) -> int:
        """Space above a section header (not the first: the sidebar's own padding is there)."""
        return HEADER_GAP if not index.parent().isValid() and index.row() > 0 else 0

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        extra = self._header_gap(index) + (ROW_EXTRA if self._usage(index) is not None else 0)
        return QSize(size.width(), size.height() + extra) if extra else size

    def fold_rect(self, row_rect: QRect, index) -> Optional[QRect]:
        """Where a section header's fold arrow goes (the eject buttons' column), or None:
        only headers with something to fold get one. ``row_rect`` is the whole row."""
        if index.parent().isValid() or not index.model().rowCount(index):
            return None
        row = row_rect.adjusted(0, self._header_gap(index), 0, 0)
        return eject_button.button_rect(row, eject_button.side_for(self.sidebar.fontMetrics()))

    def _draw_up_to(self, button: QRect, painter, option, index) -> None:
        """The row as usual, with its text shortened to leave room for ``button``."""
        view = self.sidebar
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, view)
        opt.text = eject_button.elide_before(opt.text, text, button, opt.fontMetrics)
        view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, view)

    def _paint_header(self, painter, option, index, arrow: QRect) -> None:
        """A section header (PLACES, DRIVES…) with a small arrow at its end: ▾ open, ▸ folded.
        Clicking anywhere on the header folds or unfolds it."""
        view = self.sidebar
        self._draw_up_to(arrow, painter, option, index)
        pal = view.ctx.theme.palette
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        color = QColor(pal.get("fg" if hovered else "fg_dim", "#888888"))
        side = arrow.width() * 0.8                    # a little smaller than the eject button
        box = QRectF(arrow.center().x() - side / 2 + 0.5, arrow.center().y() - side / 2 + 0.5, side, side)
        symbols.draw(painter, box, "chevron-down" if view.isExpanded(index) else "chevron-right", color)

    def paint(self, painter, option, index) -> None:
        arrow = self.fold_rect(option.rect, index)
        gap = self._header_gap(index)
        if gap:
            option = QStyleOptionViewItem(option)
            option.rect = option.rect.adjusted(0, gap, 0, 0)
        if arrow is not None:
            self._paint_header(painter, option, index, arrow)
            return
        eject_path = index.data(EJECT_ROLE)
        button = None
        if eject_path:
            button = eject_button.button_rect(option.rect, eject_button.side_for(self.sidebar.fontMetrics()))
            self._draw_up_to(button, painter, option, index)
        else:
            super().paint(painter, option, index)
        usage = self._usage(index)
        if usage is not None:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            view = self.sidebar
            text = view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, view)
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            paint_usage_bar(painter, bar_rect(text, option.rect, text_margin(view.style(), view)), usage.fraction,
                            self.sidebar.ctx.theme.palette, selected=selected)
        if button is not None:
            eject_button.paint(painter, button, self.sidebar.ctx.theme.palette,
                               hovered=self.sidebar._eject_hover == eject_path,
                               selected=bool(option.state & QStyle.StateFlag.State_Selected))

    def helpEvent(self, event, view, option, index) -> bool:
        arrow = self.fold_rect(view.visualRect(index), index) if index.isValid() else None
        if arrow is not None and arrow.contains(event.pos()):
            QToolTip.showText(event.globalPos(), "Fold" if view.isExpanded(index) else "Unfold", view)
            return True
        eject_path = self.sidebar._eject_at(event.pos())
        if eject_path:
            QToolTip.showText(event.globalPos(), self.sidebar.ctx.commands.eject_button_action(eject_path)[0], view)
            return True
        usage = self._usage(index)
        if usage is None:
            return super().helpEvent(event, view, option, index)
        tip = index.data(Qt.ItemDataRole.ToolTipRole) or ""
        QToolTip.showText(event.globalPos(), plain_tip((tip + "\n" if tip else "") + usage.tooltip), view)
        return True


class Sidebar(QTreeWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("Sidebar")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(10)
        # (no setUniformRowHeights: it would measure rows before the theme's spacing applies)
        self.setExpandsOnDoubleClick(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setItemDelegate(SidebarDelegate(self))
        self.itemClicked.connect(self._on_clicked)
        self.itemExpanded.connect(lambda item: self._on_collapse(item, False))
        self.itemCollapsed.connect(lambda item: self._on_collapse(item, True))
        bus = ctx.bus
        self._unsubs = [bus.subscribe(Topics.CATEGORIES_CHANGED, self.rebuild),
                        bus.subscribe(Topics.THEME_CHANGED, lambda **_: self.rebuild()),
                        bus.subscribe(Topics.FOLDER_COLORS_CHANGED, lambda **_: self.rebuild()),
                        bus.subscribe(Topics.PODS_CHANGED, lambda **_: self.rebuild()),
                        bus.subscribe(Topics.DEVICES_CHANGED, lambda **_: self.rebuild()),
                        bus.subscribe(Topics.TAGS_CHANGED, self._on_tags_changed),
                        bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, self._highlight),
                        # a bar appeared or went: drive rows change height
                        bus.subscribe(Topics.DRIVE_USAGE_CHANGED, lambda **_: self.scheduleDelayedItemsLayout())]
        self.destroyed.connect(lambda *_: [u() for u in self._unsubs])
        self._rebuilding = False
        self._tags_shown: list = []                  # (a new sidebar only when these change)
        self._middle_pressed = None                  # the row a middle-click started on
        self._eject_hover = None                     # path of the drive whose eject button is under the mouse
        self._eject_pressed = False                  # a click on an eject button: its release is ours too
        self._dragged = False                        # a row was dragged since the button went down
        self._drop: Optional[DropSession] = None     # files being dragged over the sidebar
        self.setMouseTracking(True)                  # the eject button lights up under the mouse
        self.rebuild()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_shown_once", False):
            # Row sizes are measured before the theme's spacing reaches us; measure again.
            self._shown_once = True
            self.rebuild()

    # -- building --------------------------------------------------------------
    def rebuild(self, **_) -> None:
        self._rebuilding = True
        self._tags_shown = self._tags_in_use()
        scroll = self.verticalScrollBar().value()
        self.clear()
        bold = QFont(self.font())
        bold.setBold(True)
        bold.setPointSizeF(max(6.0, bold.pointSizeF() * 0.9))
        for cat in self.ctx.categories.all():
            live = self.live_entries(cat)
            if cat.get("auto") in ("cloud", "tags") and not cat["items"] and not live:
                continue                       # no cloud storage on this computer, nothing tagged: no empty header
            top = QTreeWidgetItem([cat["name"].upper()])
            top.setData(0, KIND_ROLE, ("cat", cat["id"]))
            top.setFont(0, bold)
            top.setForeground(0, self.palette().placeholderText())
            top.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsDropEnabled)
            top.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
            self.addTopLevelItem(top)
            for item in cat["items"]:
                child = QTreeWidgetItem([item["label"]])
                child.setData(0, KIND_ROLE, ("item", item["id"]))
                child.setIcon(0, self.ctx.icons.for_kind(item.get("kind", "folder"), item["path"]))
                child.setToolTip(0, item["path"])
                if item.get("kind") in DRIVE_KINDS:
                    child.setData(0, USAGE_ROLE, item["path"])
                    dev = self.ctx.commands.device(item["path"])
                    if dev is not None and dev.can_unmount:
                        child.setData(0, EJECT_ROLE, item["path"])
                child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable |
                               Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled)
                top.addChild(child)
            for dev in live:
                top.addChild(self._live_row(cat["id"], dev))
            top.setExpanded(not cat.get("collapsed"))
        self._rebuilding = False
        self.verticalScrollBar().setValue(scroll)
        tab = self.ctx.commands.active_tab() if self.ctx.main else None
        if tab:
            self._highlight(tab.path)

    def live_entries(self, cat: dict) -> list:
        """The plugged-in / mounted / synced things this live section shows now."""
        section = cat.get("auto")
        if not section or self.ctx.devices is None:
            return []
        hidden = set(cat.get("hidden") or ())
        if section == "tags":
            return [Device(tag.name, uri_of(tag.name), "tag", "tags") for tag in self._tags_in_use() if uri_of(tag.name) not in hidden]
        own = {i["path"] for i in cat["items"]}         # the user's own shortcut wins over the live row
        there = [d for d in self.ctx.devices.devices if d.section == section] + ([TRASH_ROW] if section == "drives" else [])
        return [d for d in there if d.path not in hidden and d.path not in own]

    def _tags_in_use(self) -> list:
        tags = self.ctx.tags
        return [t for t in tags.all() if tags.count(t.name)] if tags is not None else []

    def _on_tags_changed(self, **_) -> None:
        if self._tags_in_use() != self._tags_shown:
            self.rebuild()

    def _live_row(self, cat_id: str, dev) -> QTreeWidgetItem:
        row = QTreeWidgetItem([dev.label])
        row.setData(0, KIND_ROLE, ("live", f"{cat_id}\n{dev.path}"))
        icons = self.ctx.icons
        row.setIcon(0, icons.cloud_app(dev.cloud_root) if dev.section == "cloud" else
                    icons.tag(self.ctx.tags.colour(dev.label)) if dev.kind == "tag" else icons.special(dev.kind))
        tip = dev.detail if dev is TRASH_ROW else dev.path if not dev.detail else f"{dev.path}\n{dev.detail}"
        row.setToolTip(0, tip)
        if dev.kind == "tag":
            row.setToolTip(0, f"Everything tagged “{dev.label}”. Drop files here to tag them")
        elif dev is TRASH_ROW:
            pass
        elif dev.mounted:
            row.setData(0, USAGE_ROLE, dev.path)
            if dev.can_unmount:
                row.setData(0, EJECT_ROLE, dev.path)     # mounted: an eject button at the row's end
        else:                                            # not mounted: no button, a dimmed name, and say so
            row.setToolTip(0, tip + ("\nNot connected - click to connect it" if dev.net_drive is not None
                                     else "\nNot mounted - click to mount it"))
        if not dev.mounted or dev.running is False:     # fstab share not mounted / sync app not running
            row.setForeground(0, QBrush(self.palette().placeholderText()))
        row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable |
                     Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled)
        return row

    def _highlight(self, path: str = "", **_) -> None:
        """Select the sidebar item matching the current folder (if any)."""
        if not path:                                  # e.g. the Settings tab: about no folder
            self.clearSelection()
            return
        target = path.rstrip("/\\")
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            for j in range(top.childCount()):
                child = top.child(j)
                found = self._item_path(child)
                if found is not None and found.rstrip("/\\") == target:
                    # setCurrentItem scrolls to the row; keep the sidebar still, or the
                    # rows move under the mouse (a middle-click then opened the wrong place).
                    bar = self.verticalScrollBar()
                    scroll = bar.value()
                    self.setCurrentItem(child)
                    bar.setValue(scroll)
                    return
        self.clearSelection()

    # -- helpers -----------------------------------------------------------------
    @staticmethod
    def _key(item: Optional[QTreeWidgetItem]) -> Tuple[str, str]:
        data = item.data(0, KIND_ROLE) if item is not None else None
        return tuple(data) if data else ("", "")

    def _item_path(self, item) -> Optional[str]:
        kind, ident = self._key(item)
        if kind == "live":
            return ident.split("\n", 1)[1]
        if kind != "item":
            return None
        _, data = self.ctx.categories.find_item(ident)
        return data["path"] if data else None

    def _category_of(self, item) -> Optional[str]:
        kind, ident = self._key(item)
        if kind == "cat":
            return ident
        if kind == "item":
            cat, _ = self.ctx.categories.find_item(ident)
            return cat["id"] if cat else None
        if kind == "live":
            return ident.split("\n", 1)[0]
        return None

    # -- events ------------------------------------------------------------------
    def _on_clicked(self, item, column) -> None:
        kind, ident = self._key(item)
        if kind == "cat":
            item.setExpanded(not item.isExpanded())
            return
        path = self._item_path(item)
        if path:
            self.ctx.commands.open_location(path, new_tab=False)

    # -- the eject button (ui/eject_button.py) ----------------------------------------
    def _eject_at(self, pos) -> Optional[str]:
        """Path of the drive whose eject button is at ``pos`` (viewport coordinates)."""
        item = self.itemAt(pos)
        path = item.data(0, EJECT_ROLE) if item is not None else None
        if not path:
            return None
        rect = eject_button.button_rect(self.visualItemRect(item), eject_button.side_for(self.fontMetrics()))
        return path if rect.contains(pos) else None

    def _set_eject_hover(self, path: Optional[str]) -> None:
        if path != self._eject_hover:
            self._eject_hover = path
            self.viewport().update()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() not in (Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton):
            event.accept()                           # only the left button drags (Qt would with any)
            return
        self._set_eject_hover(self._eject_at(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_eject_hover(None)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._eject_at(event.position().toPoint()):
            event.accept()                           # a quick second click on the button: not "open"
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event) -> None:
        self._dragged = False
        if event.button() == Qt.MouseButton.LeftButton:
            path = self._eject_at(event.position().toPoint())
            if path:
                self._eject_pressed = True           # not passed to Qt: no selection, no "open" on release
                self.ctx.commands.press_eject_button(path)
                event.accept()
                return
        if event.button() == Qt.MouseButton.MiddleButton:
            # Not passed to Qt: a middle press must not select the row, because selecting
            # can scroll the sidebar and put a different row under the mouse before release.
            self._middle_pressed = self._key(self.itemAt(event.position().toPoint()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (self._eject_pressed or self._dragged) and event.button() == Qt.MouseButton.LeftButton:
            if self._dragged:                        # (the end of a drag: not a click that opens the row)
                self.setState(QAbstractItemView.State.NoState)
            self._eject_pressed = self._dragged = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            item = self.itemAt(event.position().toPoint())
            pressed, self._middle_pressed = self._middle_pressed, None
            path = self._item_path(item) if self._key(item) == pressed else None   # like a click: same row
            if path:
                self.ctx.commands.open_location(path, new_tab=True)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _on_collapse(self, item, collapsed: bool) -> None:
        kind, ident = self._key(item)
        if kind == "cat" and not self._rebuilding:
            self.ctx.categories.set_collapsed(ident, collapsed)

    # -- drag & drop ---------------------------------------------------------------
    def startDrag(self, actions) -> None:
        item = self.currentItem()
        kind, ident = self._key(item)
        if kind not in ("item", "live"):
            return
        mime = QMimeData()
        payload = ident if kind == "item" else LIVE_PREFIX + self._item_path(item)
        mime.setData(ITEM_MIME, payload.encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(item.icon(0).pixmap(24, 24))
        self._dragged = True
        drag.exec(Qt.DropAction.MoveAction)

    @staticmethod
    def _wanted(mime) -> bool:
        return mime.hasFormat(ITEM_MIME) or has_files(mime)

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        self._drop = None
        if not self._wanted(mime):
            event.ignore()
            return
        if not mime.hasFormat(ITEM_MIME):
            self._drop = DropSession(self.ctx, mime)
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._drop = None
        super().dragLeaveEvent(event)

    def dragMoveEvent(self, event) -> None:
        if not self._wanted(event.mimeData()):
            event.ignore()
            return
        super().dragMoveEvent(event)              # draws the drop indicator
        target = self.itemAt(event.position().toPoint())
        if self._drop is not None and self._key(target)[0] in ("item", "live"):
            self._drop.aim(event, self._drop_folder(target))       # files onto a place: the cursor says what happens
        elif self._drop is not None and event.possibleActions() & Qt.DropAction.LinkAction:
            event.setDropAction(Qt.DropAction.LinkAction)          # onto a category: a shortcut, nothing moves
            event.accept()
        else:
            event.acceptProposedAction()          # anywhere is fine: empty space adds to the last category

    def _drop_folder(self, item) -> Optional[str]:
        """Where files dropped on a row go. None: nowhere (a drive or share that isn't connected)."""
        path = self._item_path(item)
        dev = self.ctx.commands.device(path) if path else None
        return None if dev is not None and not dev.mounted else path

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        kind, ident = self._key(target)
        cats = self.ctx.categories
        self.setState(QAbstractItemView.State.NoState)
        if mime.hasFormat(ITEM_MIME):                       # reorder sidebar items
            item_id = bytes(mime.data(ITEM_MIME)).decode()
            if item_id.startswith(LIVE_PREFIX):             # a live entry: keep a permanent shortcut to it
                self._pin_live(item_id[len(LIVE_PREFIX):], self._category_of(target))
            elif kind == "cat":
                cats.move_item(item_id, ident, 0)
            elif kind == "item":
                cat, data = cats.find_item(ident)
                if cat:
                    index = cat["items"].index(data)
                    rect = self.visualItemRect(target)
                    if pos.y() > rect.center().y():
                        index += 1
                    cats.move_item(item_id, cat["id"], index)
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            return
        session, self._drop = self._drop or DropSession(self.ctx, mime), None
        paths = session.paths
        if not paths or event.buttons() & Qt.MouseButton.RightButton:
            event.ignore()
            return
        if kind in ("item", "live"):                        # onto a place: copy/move files there
            session.drop(event, self._drop_folder(target))
            return
        else:                                               # onto a category / empty space: add shortcuts
            cat_id = ident if kind == "cat" else None
            if cat_id is None:
                all_cats = cats.all()
                cat_id = all_cats[-1]["id"] if all_cats else cats.add_category("Favourites")
            self.ctx.commands.add_paths_to_category(paths, cat_id)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    # -- context menu ------------------------------------------------------------
    def _add_drive_actions(self, menu: QMenu, path: str) -> None:
        """A disk: Mount, or Unmount / Eject (with the eject icon)."""
        drive = self.ctx.commands.drive_actions(path)
        if drive:
            menu.addSeparator()
            for label, fn, icon in drive:
                act = menu.addAction(icon, label) if icon is not None else menu.addAction(label)
                act.triggered.connect(lambda _=False, f=fn: f())

    def _add_map_drive(self, menu: QMenu) -> bool:
        """Windows: "Map network drive…"."""
        act = self.ctx.actions.qaction("net.map_drive")
        if act is not None:
            menu.addAction(act)
        return act is not None

    def contextMenuEvent(self, event) -> None:
        item = self.itemAt(event.pos())
        kind, ident = self._key(item)
        cats = self.ctx.categories
        cmds = self.ctx.commands
        menu = QMenu(self)
        cat_id = self._category_of(item)

        if kind == "item":
            path = self._item_path(item)
            menu.addAction("Open").triggered.connect(lambda: cmds.open_location(path, False))
            menu.addAction("Open in new tab").triggered.connect(lambda: cmds.open_location(path, True))
            if path:
                self._add_drive_actions(menu, path)          # a shortcut to a drive: Unmount too
            if path == TRASH:
                menu.addAction(self.ctx.actions.qaction("edit.empty_trash"))
            if path and self.ctx.vfs.is_remote(path):
                menu.addSeparator()
                menu.addAction("Edit connection…").triggered.connect(lambda: cmds.edit_connection_for(path))
                menu.addAction("Disconnect").triggered.connect(lambda: cmds.disconnect(path))
                menu.addAction("Forget saved login").triggered.connect(lambda: cmds.forget_login_for(path))
            menu.addSeparator()
            menu.addAction("Rename…").triggered.connect(lambda: self._rename_item(ident))
            move = menu.addMenu("Move to category")
            for cat in cats.all():
                move.addAction(cat["name"]).triggered.connect(lambda _=False, c=cat["id"]: cats.move_item(ident, c))
            menu.addAction("Move up").triggered.connect(lambda: cats.shift_item(ident, -1))
            menu.addAction("Move down").triggered.connect(lambda: cats.shift_item(ident, 1))
            menu.addSeparator()
            menu.addAction("Remove from sidebar").triggered.connect(lambda: cats.remove_item(ident))
            menu.addSeparator()

        if kind == "live":                          # something plugged in / mounted / synced right now
            path = self._item_path(item)
            menu.addAction("Open").triggered.connect(lambda: cmds.open_location(path, False))
            menu.addAction("Open in new tab").triggered.connect(lambda: cmds.open_location(path, True))
            self._add_drive_actions(menu, path)
            if path == TRASH:
                menu.addSeparator()
                menu.addAction(self.ctx.actions.qaction("edit.empty_trash"))
            if is_tag_path(path):
                name = name_in(path)
                menu.addSeparator()
                menu.addAction("Rename tag…").triggered.connect(lambda: cmds.rename_tag(name))
                menu.addAction("Colour…").triggered.connect(lambda: cmds.choose_tag_colour(name))
                menu.addAction("Delete tag…").triggered.connect(lambda: cmds.delete_tag(name))
                menu.addAction("Edit the tags…").triggered.connect(lambda: cmds.open_settings("tags"))
            menu.addSeparator()
            keep = menu.addMenu("Keep a shortcut in")
            for cat in cats.all():
                keep.addAction(cat["name"]).triggered.connect(
                    lambda _=False, c=cat["id"]: self._pin_live(path, c))
            menu.addAction("Hide from sidebar").triggered.connect(lambda: cats.hide_live(cat_id, path))
            menu.addSeparator()

        if cat_id:
            add = menu.addMenu("Add to this category")
            tab = cmds.active_tab()
            if tab and tab.current_folder:
                add.addAction("Current folder").triggered.connect(
                    lambda: cmds.add_paths_to_category([tab.current_folder], cat_id))
            add.addAction("Folder…").triggered.connect(lambda: self._add_folder_dialog(cat_id))
            drives = add.addMenu("Drive")
            drives.addAction(self.ctx.icons.special("computer"), "Computer").triggered.connect(
                lambda: cats.add_item(cat_id, "computer://", "Computer", "computer"))
            for dev in (self.ctx.devices.devices if self.ctx.devices else []):
                if dev.section == "cloud":
                    continue
                drives.addAction(self.ctx.icons.special(dev.kind), dev.label).triggered.connect(
                    lambda _=False, d=dev: cats.add_item(cat_id, d.path, d.label, d.kind))
            if self.ctx.cloud.roots:
                clouds = add.addMenu("Cloud storage")
                for root in self.ctx.cloud.roots:
                    clouds.addAction(self.ctx.icons.cloud_app(root), root.label).triggered.connect(
                        lambda _=False, r=root: cats.add_item(cat_id, r.path, r.label, "cloud"))
            places = add.addMenu("Standard folder")
            for label, path in user_dirs():
                places.addAction(label).triggered.connect(
                    lambda _=False, l=label, p=path: cats.add_item(cat_id, p, l, "folder"))
            net = add.addMenu("Network location")
            for conn in self.ctx.connections.all():
                net.addAction(conn.get("name") or conn["host"]).triggered.connect(
                    lambda _=False, c=conn: cats.add_item(cat_id, self.ctx.connections.root_uri(c),
                                                          c.get("name") or c["host"], "network"))
            net.addSeparator()
            net.addAction("New connection…").triggered.connect(lambda: cmds.new_connection(cat_id))
            self._add_map_drive(net)
            menu.addSeparator()
        cat_data = cats.find_category(cat_id) if cat_id else None
        if cat_data is not None and cat_data.get("auto") in ("network", "drives") and self._add_map_drive(menu):
            menu.addSeparator()
        if cat_data is not None and cat_data.get("hidden"):
            count = len(cat_data["hidden"])
            menu.addAction(f"Show hidden entries again ({count})").triggered.connect(
                lambda: cats.unhide_all(cat_id))
            menu.addSeparator()
        if kind == "cat":
            menu.addAction("Rename category…").triggered.connect(lambda: self._rename_category(ident))
            menu.addAction("Move category up").triggered.connect(lambda: cats.move_category(ident, -1))
            menu.addAction("Move category down").triggered.connect(lambda: cats.move_category(ident, 1))
            menu.addAction("Delete category").triggered.connect(lambda: self._delete_category(ident))
            menu.addSeparator()
        menu.addAction("New category…").triggered.connect(self.new_category)
        missing = [s for s in AUTO_SECTIONS if s not in cats.auto_sections()]
        if missing:                                  # a live section was deleted: offer it back
            back = menu.addMenu("Add live section")
            for section in missing:
                back.addAction(AUTO_SECTIONS[section]).triggered.connect(
                    lambda _=False, s=section: cats.add_category(AUTO_SECTIONS[s], auto=s))
        menu.exec(event.globalPos())

    # -- actions -----------------------------------------------------------------
    def _pin_live(self, path: str, cat_id: Optional[str]) -> None:
        """Copy a live entry into a category as a normal (permanent) shortcut."""
        dev = TRASH_ROW if path == TRASH else Device(name_in(path), path, "tag", "tags") if is_tag_path(path) else \
            self.ctx.commands.device(path)
        if dev is None or cat_id is None:
            return
        cat = self.ctx.categories.find_category(cat_id)
        if cat is not None and not any(i["path"] == path for i in cat["items"]):
            self.ctx.categories.add_item(cat_id, dev.path, dev.label, dev.kind)

    def new_category(self) -> None:
        name = dialogs.ask_string(self, "New category", "Category name:", "New category")
        if name:
            self.ctx.categories.add_category(name)

    def _rename_category(self, cat_id: str) -> None:
        cat = self.ctx.categories.find_category(cat_id)
        if cat:
            name = dialogs.ask_string(self, "Rename category", "Category name:", cat["name"])
            if name:
                self.ctx.categories.rename_category(cat_id, name)

    def _delete_category(self, cat_id: str) -> None:
        cat = self.ctx.categories.find_category(cat_id)
        if cat and dialogs.confirm(self, "Delete category",
                                   f"Delete the category '{cat['name']}' and its {len(cat['items'])} shortcut(s)?\n"
                                   "(Only the sidebar shortcuts are removed - no files are touched.)", "Delete"):
            self.ctx.categories.delete_category(cat_id)

    def _rename_item(self, item_id: str) -> None:
        _, item = self.ctx.categories.find_item(item_id)
        if item:
            label = dialogs.ask_string(self, "Rename shortcut", "Label:", item["label"])
            if label:
                self.ctx.categories.rename_item(item_id, label)

    def _add_folder_dialog(self, cat_id: str) -> None:
        path = QFileDialog.getExistingDirectory(self, "Add folder to sidebar")
        if path:
            self.ctx.commands.add_paths_to_category([path], cat_id)
