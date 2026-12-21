"""
BrowserTab - one tab: navigation row (back/forward/up, breadcrumbs, a Search button),
the instant-filter bar, and the file view.

It is the "controller" for its folder: it asks the scanner for entries,
keeps them in a FolderModel (core, plain Python: sorting + filtering), and
hands the finished list to a Qt FileModel that the current view displays.
Views never load files themselves, so view modes can be swapped any time.

Loading is streamed and never blocks:
  * entries arrive in batches from a worker thread;
  * batches are merged at most every ~50 ms (adaptive), so a 100k-file folder
    shows its first files instantly and stays scrollable while loading;
  * filtering huge lists happens in a worker thread too.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QStyle, QToolButton,
                               QVBoxLayout, QWidget)

from ..core.events import Topics
from ..core.fileinfo import FileEntry
from ..core.folder_model import FolderModel, filter_entries
from ..core.formatting import human_size, plural
from ..core.grouping import NONE
from ..core.history import History
from ..core.platform_info import home
from ..core.query import safe_compile
from ..services.git import CHANGED
from ..vfs.tagged import is_tag_path
from ..vfs.trash import ROOT as TRASH
from .breadcrumb import BreadcrumbBar
from .git_marks import branch_note
from .models.file_model import FileModel
from .place_bar import PlaceBar, place_for
from .views.host import ViewHost

ASYNC_FILTER_THRESHOLD = 25_000
def _tool_button(icon: QIcon, tip: str, callback, parent) -> QToolButton:
    b = QToolButton(parent)
    b.setIcon(icon)
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.clicked.connect(callback)
    return b


class _KeyFilter(QObject):
    """Small helper: route Escape / Down in the search and filter boxes."""

    def __init__(self, on_escape, on_down, parent) -> None:
        super().__init__(parent)
        self.on_escape, self.on_down = on_escape, on_down

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.on_escape()
                return True
            if event.key() == Qt.Key.Key_Down:
                self.on_down()
                return True
        return False


class BrowserTab(ViewHost, QWidget):
    def __init__(self, panel, ctx, state: Optional[dict] = None) -> None:
        super().__init__()
        state = dict(state or {})
        self.ctx = ctx
        self.panel = panel
        self.path: str = state.get("path") or home()
        self.history = History.from_dict(state.get("history"))
        if self.history.current is None:
            self.history.current = self.path
        s = ctx.settings
        self.listing = FolderModel(*self.sort_order(), show_hidden=s.get("view.show_hidden"))
        self.qmodel = FileModel(ctx, self)
        self.qmodel.loader = self.load_children
        self.qmodel.prepare = self.prepare_children
        self.qmodel.rename_handler = lambda entry, name: ctx.commands.rename_to(self, entry.path, name)
        self.qmodel.shows_git = "://" not in self.path
        self.changes_only = False          # (Git) only what changed is shown: set_changes_only
        self.filter_text = ""
        self._leaving_filter = False       # the filter of the folder we left still applies to what is on show
        self.status_note = ""
        self.view = None
        self.view_mode: Optional[str] = None
        self._view_state: dict = state.get("view_state") or {}
        self._restore: Optional[dict] = {"selection": state.get("selection") or [], "top": state.get("top")}
        self._select_after_load: Optional[List[str]] = None
        self._scan_token = None
        self._incoming: List[FileEntry] = []
        self._first_batch = True
        self._soft = False
        self._quiet = False                    # this re-read is because files changed: don't say "loading"
        self._loading = False
        self._flush_pending = False
        self._flush_cost = 0.0
        self._scan_id = 0
        self._refresh_again = False

        self._build()
        bus = ctx.bus
        self._unsubs = [
            bus.subscribe(Topics.VIEW_MODE_CHANGED, lambda mode: self.ensure_view()),
            bus.subscribe(Topics.ZOOM_CHANGED, self._on_zoom_changed),
            bus.subscribe(Topics.SHOW_HIDDEN_CHANGED, self._on_hidden_changed),
            bus.subscribe(Topics.SORT_CHANGED, self._on_sort_changed),
            bus.subscribe(Topics.GROUP_CHANGED, self._on_group_changed),
            bus.subscribe(Topics.SETTINGS_CHANGED, self._on_setting_changed),
            bus.subscribe(Topics.THEME_CHANGED, lambda **_: self._refresh_look()),
            bus.subscribe(Topics.FOLDER_COLORS_CHANGED, lambda **_: self._refresh_look()),
            bus.subscribe(Topics.PODS_CHANGED, lambda **_: (self._refresh_look(), self.panel.refresh_tab_label(self))),
            bus.subscribe(Topics.PINS_CHANGED, self._on_pins_changed),
            bus.subscribe(Topics.TAGS_CHANGED, self._on_tags_changed),
            bus.subscribe(Topics.GIT_CHANGED, self._on_git_changed),
            bus.subscribe(Topics.CLIPBOARD_CHANGED, lambda **_: self._refresh_look()),
            bus.subscribe(Topics.DEVICES_CHANGED, self._on_devices_changed),
            bus.subscribe(Topics.DRIVE_USAGE_CHANGED, self._on_drive_usage),
            bus.subscribe(Topics.FORMAT_CHANGED, lambda **_: (self._refresh_look(), self._publish_selection())),
        ]
        self.breadcrumb.set_path(self.path)
        self.place_bar.show_place(place_for(self))
        self.ensure_view()
        self._start_scan()

    # ======================================================================
    # Widgets
    # ======================================================================
    def _build(self) -> None:
        icons = self.ctx.icons
        SP = QStyle.StandardPixmap
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Two rows on one grid: the filter field sits exactly under the address bar,
        # and its close button under the search button.
        #   [← → ↑ ↻] [ / › home › me ›          ] [⌕]
        #      Filter [ type to show only…       ] [×]
        nav = QFrame(self, objectName="NavBar")
        row = QHBoxLayout(nav)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(2)
        self.nav_buttons = QWidget(nav)
        brow = QHBoxLayout(self.nav_buttons)
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(2)
        self.btn_back = _tool_button(icons.symbol("back", "go-previous", SP.SP_ArrowBack), "Back (Alt+Left)", self.go_back, nav)
        self.btn_fwd = _tool_button(icons.symbol("forward", "go-next", SP.SP_ArrowForward), "Forward (Alt+Right)", self.go_forward, nav)
        self.btn_up = _tool_button(icons.symbol("up", "go-up", SP.SP_ArrowUp), "Up (Alt+Up)", self.go_up, nav)
        btn_refresh = _tool_button(icons.symbol("refresh", "view-refresh", SP.SP_BrowserReload), "Refresh (F5)",
                                   lambda: self.refresh(), nav)
        for b in (self.btn_back, self.btn_fwd, self.btn_up, btn_refresh):
            brow.addWidget(b)
        row.addWidget(self.nav_buttons)
        self.breadcrumb = BreadcrumbBar(self.ctx, self._on_crumb, nav)
        row.addWidget(self.breadcrumb, 1)
        # Searching happens in the Search tab (ui/utility/search_tab.py).
        row.addWidget(_tool_button(icons.symbol("search", "edit-find", SP.SP_FileDialogContentsView),
                                   "Search in this folder (Ctrl+F)",
                                   lambda: self.ctx.commands.open_search([self.path]) if self.current_folder
                                   else self.ctx.commands.open_search(), nav))
        outer.addWidget(nav)

        self.filter_bar = QFrame(self, objectName="FilterBar")
        frow = QHBoxLayout(self.filter_bar)
        frow.setContentsMargins(4, 0, 4, 4)
        frow.setSpacing(2)
        self.filter_label = QLabel("Filter", self.filter_bar, objectName="Dim")
        self.filter_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.filter_label.setContentsMargins(0, 0, 8, 0)
        frow.addWidget(self.filter_label)
        self.filter_edit = QLineEdit(self.filter_bar)
        self.filter_edit.setPlaceholderText("Type to show only matching items (same syntax as search)")
        self.filter_edit.textChanged.connect(self._on_filter_typed)
        self.filter_edit.returnPressed.connect(self.focus_view)
        self.filter_edit.installEventFilter(_KeyFilter(self.hide_filter, self.focus_view, self))
        frow.addWidget(self.filter_edit, 1)
        frow.addWidget(_tool_button(icons.symbol("close", "window-close", SP.SP_TitleBarCloseButton),
                                    "Close filter (Esc)", self.hide_filter, self.filter_bar))
        self.filter_bar.hide()
        outer.addWidget(self.filter_bar)

        self.place_bar = PlaceBar(self)                # (the trash: Restore, Empty the trash)
        outer.addWidget(self.place_bar)

        self.view_slot = QVBoxLayout()
        self.view_slot.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self.view_slot, 1)

    # ======================================================================
    # View switching
    # ======================================================================
    def _update_columns(self) -> None:
        """The columns, in the order chosen (Settings, a header dragged, the header's right-click)."""
        from .views.details import OPTIONAL_COLUMNS
        if self.path == TRASH:
            self.qmodel.set_columns(["name", "origin", "deleted", "size", "type"])
            return
        if is_tag_path(self.path):              # (they are from all over the place)
            self.qmodel.set_columns(["name", "badges", "location", "size", "type", "modified"])
            return
        visible = self.ctx.settings.get("view.visible_columns", ["name", "badges", "size", "type", "modified"])
        cols = ["name"] + [c for c in dict.fromkeys(visible) if c in OPTIONAL_COLUMNS]
        self.qmodel.set_columns(cols)

    def sort_order(self) -> tuple:
        """(column, descending, folders first): one for every folder - and the trash's own."""
        s = self.ctx.settings
        if self.path == TRASH:
            return (*s.get("view.trash_sort", ["deleted", True]), False)
        return s.get("view.sort_key"), s.get("view.sort_reverse"), s.get("view.folders_first")

    def group_by(self) -> str:
        return NONE if self.path in ("computer://", "tag:///") else super().group_by()      # (the drives; the list of tags)

    def _place_kind(self) -> str:
        return "trash" if self.path == TRASH else "tag" if is_tag_path(self.path) else ""

    def focus_view(self) -> None:
        if self.view is not None:
            self.view.setFocus()

    # ======================================================================
    # Properties used by the panel / tab bar / commands
    # ======================================================================
    @property
    def title(self) -> str:
        try:
            return self.ctx.vfs.resolve(self.path).basename(self.path)
        except OSError:
            return self.path

    @property
    def icon(self) -> QIcon:
        icons = self.ctx.icons
        if self.path.startswith("computer://"):
            return icons.special("computer")
        if self.path == TRASH:
            return icons.special("trash")
        if is_tag_path(self.path):
            return icons.tag(self.ctx.tags.colour(self.title))
        if self.ctx.pods is not None and self.ctx.pods.is_pod(self.path):
            return icons.folder_for(self.path)                 # a Pod: its own icon
        if self.path.startswith("archive://"):                # inside a zip / 7z...: the archive's icon
            archive = self.ctx.vfs.archive.archive_file(self.path)
            return icons.file(FileEntry(os.path.basename(archive), archive, os.path.dirname(archive), False))
        if self.ctx.vfs.is_remote(self.path) and self.ctx.vfs.resolve(self.path).parent(self.path) is None:
            return icons.special("network")                 # a server's top level: already says "network"
        root = self.ctx.cloud.root_at(self.path)
        if root is not None:
            return icons.cloud_app(root)
        icon = icons.folder_for(self.path)
        if self.ctx.commands.is_network_location(self.path):
            icon = icons.with_network_badge(icon)            # on a server or network share: a small globe
        return icon

    @property
    def current_folder(self) -> Optional[str]:
        """Where pasting / dropping / "new folder" go. None for Computer, and for a tag."""
        if self.path.startswith("computer://") or is_tag_path(self.path):
            return None
        return self.path

    search_mode = False       # True only in the Search tab (it shows a Location column)

    def selected_entries(self) -> List[FileEntry]:
        return self.view.selected_entries() if self.view else []

    def summary(self) -> str:
        # Files changed here (a copy into this folder...): the folder is re-read behind the
        # list already shown. That is not "loading", and saying so made the text flicker.
        loading = self._loading and not self._quiet
        if loading and self.listing.total == 0:
            return "Loading…"
        count = self.listing.total if self.listing.needs_filter else len(self.listing.visible)
        text = plural(count, 'item')
        if self.filter_text:
            text += f" (filtered from {self.listing.total:,})"
        elif self.changes_only:
            text += f" changed (of {self.listing.total:,})"
        sel = self.selected_entries()
        if sel:
            size = sum(e.size for e in sel if not e.is_dir)
            text += f"  ·  {len(sel):,} selected" + (f" ({human_size(size)})" if size else "")
        if loading:
            text += "  ·  loading…"
        if self.status_note:
            text += "  ·  " + self.status_note
        return text

    # ======================================================================
    # Navigation
    # ======================================================================
    def navigate(self, path: str, record: bool = True, select: Optional[List[str]] = None) -> None:
        if path.startswith("device://") or self.ctx.commands.offline_drive(path) is not None:
            # A drive that isn't mounted (or a network drive that isn't connected): do that, then come here.
            self.ctx.commands.open_unmounted(path, tab=self)
            return
        try:
            path = self.ctx.vfs.from_user_input(path)
            path = self.ctx.vfs.resolve(path).normalize(path)
        except OSError as exc:
            self.ctx.bus.publish(Topics.STATUS_MESSAGE, text=str(exc), level="error")
            return
        if record:
            self.history.visit(path)
        else:
            self.history.current = path
        changed = path != self.path
        was_computer, was_place = self.path.startswith("computer://"), self._place_kind()
        self.path = path
        if changed:
            self._folded = frozenset()
            self.qmodel.shows_git = "://" not in path
            if self.filter_text:
                self._leave_filter()
            if self.changes_only and self.ctx.git.repo_of(path) is None:
                self.changes_only = False          # (what is on show keeps it until the new folder is read)
            self.qmodel.clear_children()
            if hasattr(self.view, "reset_tree"):
                self.view.reset_tree()
            self._view_state = {}
            if self.view is not None and was_computer != path.startswith("computer://"):
                self.view.apply_zoom()          # the Computer view's rows have room for usage bars
            if was_place != self._place_kind():    # (the trash and tags have columns of their own)
                self.qmodel.set_entries([])
                self.listing.reset()
                self._update_columns()
                self.listing.set_sort(*self.sort_order())
                if hasattr(self.view, "update_sort_indicator"):
                    self.view.update_sort_indicator()
            self.place_bar.show_place(place_for(self))
            self.breadcrumb.set_note(branch_note(self))
        self.breadcrumb.set_path(path)
        self._select_after_load = select
        self._start_scan(new_folder=changed)
        self.panel.tab_updated(self)

    def _on_crumb(self, path: str, new_tab: bool) -> None:
        if new_tab:
            self.panel.open_tab(path, activate=False)
        else:
            self.navigate(path)
            self.focus_view()

    def go_back(self) -> None:
        path = self.history.back()
        if path:
            self.navigate(path, record=False)

    def go_forward(self) -> None:
        path = self.history.forward()
        if path:
            self.navigate(path, record=False)

    def go_up(self) -> None:
        fs = self.ctx.vfs.resolve(self.path)
        parent = fs.parent(self.path)
        if parent:
            came_from = self.path
            if hasattr(fs, "archive_file") and fs.archive_file(self.path) and "://" not in parent:
                came_from = fs.archive_file(self.path)     # out of an archive: select the archive file
            self.navigate(parent, select=[came_from])     # re-select the folder we came from

    def _on_drive_usage(self, path: str = "", **_) -> None:
        """The Computer view shows how full each drive is: repaint when a number arrives."""
        if self.path.startswith("computer://") and self.view is not None:
            if not path:                        # bars switched on or off: the rows change height
                self.view.apply_zoom()
            self.view.viewport().update()

    def _on_devices_changed(self, **_) -> None:
        """A drive/mount/cloud folder came or went: the Computer view lists them."""
        if self.path.startswith("computer://"):
            self.refresh()
        index = self.panel.tab_widget.indexOf(self)    # the tab's icon may now be a cloud app's
        if index >= 0:
            self.panel.tab_widget.setTabIcon(index, self.icon)

    def refresh(self, soft: bool = True, quiet: bool = False) -> None:
        """Read the folder again. ``quiet``: because files changed in it (not F5)."""
        self._start_scan(soft=soft, quiet=quiet)
        self.qmodel.reload_children()

    def shows_folder(self, folder: str) -> bool:
        """Are ``folder``'s items listed here: as the folder on show, or open in the Tree view?"""
        return folder == self.path or (self.view_mode == "tree" and folder in self.qmodel.loaded_folders())

    def load_children(self, path: str, callback) -> None:
        def arrived(entries) -> None:
            self.ctx.git.look(path)                       # (a repository of its own, perhaps)
            callback(entries)
            wanted = self._select_after_load
            if wanted and not self._loading and self.view is not None and \
                    all(self.qmodel.index_for_path(p).isValid() for p in wanted):
                self._select_after_load = None           # (what was waited for is in this sub-folder)
                self.view.select_paths(wanted)
        super().load_children(path, arrived)

    def select_when_listed(self, paths: List[str]) -> None:
        """Select ``paths`` (just pasted, moved here...): now if they are listed already,
        else as soon as the folder has been read again."""
        paths = list(paths)
        if not paths:
            return
        if self.view is not None and not self._loading and \
                all(self.qmodel.index_for_path(p).isValid() for p in paths):
            self.view.select_paths(paths)
            return
        self._select_after_load = paths
        if not self._loading:
            self.refresh(soft=True, quiet=True)

    def on_folder_changed(self, folder: str) -> None:
        """Something changed inside ``folder`` (file operation or watcher)."""
        if folder == self.path:
            if self._loading:
                self._refresh_again = True       # re-check once the current load finishes
            else:
                self.refresh(soft=True, quiet=True)
        elif folder in self.qmodel.loaded_folders():
            self.qmodel.reload_children(folder)
        if hasattr(self.view, "on_folder_changed"):
            self.view.on_folder_changed(folder)          # (the Columns view's other columns)

    def _update_nav_buttons(self) -> None:
        self.btn_back.setEnabled(self.history.can_back())
        self.btn_fwd.setEnabled(self.history.can_forward())
        try:
            self.btn_up.setEnabled(self.ctx.vfs.resolve(self.path).parent(self.path) is not None)
        except OSError:
            self.btn_up.setEnabled(False)

    # ======================================================================
    # Loading (streaming)
    # ======================================================================
    def _start_scan(self, soft: bool = False, new_folder: bool = False, quiet: bool = False) -> None:
        if self._scan_token:
            self._scan_token.cancel()
        self.listing.set_pinned(self.ctx.pins.names_in(self.path))        # pinned items come first
        self._update_nav_buttons()
        self._scan_id += 1
        scan_id = self._scan_id
        self._soft = soft
        self._quiet = soft and quiet
        self._first_batch = True
        self._incoming = []
        self._loading = True
        self._new_folder = new_folder
        if not soft:
            # Keep showing the old folder for a moment; if the new one is slow,
            # clear it and say "Loading…" (avoids flicker on fast folders).
            def clear_if_slow() -> None:
                if scan_id == self._scan_id and self._first_batch and self._loading:
                    self._reset_listing()
                    self._set_message("Loading…")
                    self.qmodel.set_entries([])
                    self._publish_selection()
            QTimer.singleShot(150, clear_if_slow)
        self._scan_token = self.ctx.scanner.scan(self.path, self._on_batch, self._on_scan_done, self._on_scan_error)
        self._publish_selection()

    def _on_batch(self, batch: List[FileEntry]) -> None:
        self._incoming.extend(batch)
        if self._soft:
            return                              # soft refresh: swap everything in at the end
        if self._first_batch:
            self._first_batch = False
            self._reset_listing()
            self._set_message("")
            if self._new_folder and self.view is not None:
                self.qmodel.set_entries([])     # new folder: start at the top, no old selection
        self._schedule_flush()

    def _schedule_flush(self) -> None:
        if not self._flush_pending:
            self._flush_pending = True
            # Back off when merging is slow, so the window stays responsive (only really
            # happens in Tree view with 100,000+ items) - and as the folder grows: each update
            # sorts and filters everything so far, and a 50,000-item folder showing every 40 ms
            # did that about 90 times. 10 ms more per 1,000 items: ~15 updates for it, while a
            # normal folder still shows up at once.
            delay = min(3000, max(40, int(self._flush_cost * 3000), self.listing.total // 100))
            QTimer.singleShot(delay, self._flush)

    def _flush(self) -> None:
        self._flush_pending = False
        if not self._incoming:
            return
        started = time.perf_counter()
        batch, self._incoming = self._incoming, []
        self.listing.add(batch)
        self._push_to_view()
        if self.view_mode == "tree" and self.view is not None:
            self.view.doItemsLayout()          # tree layout cost is per row: include it in the measurement
        self._flush_cost = time.perf_counter() - started

    def _on_scan_done(self, count: int) -> None:
        self._loading = False
        batch, self._incoming = self._incoming, []
        # What has the keyboard's place may be gone now (moved away, deleted): its neighbour gets it.
        place = self.view.cursor_place() if self._soft and self.view is not None else None
        if self.ctx.pods is not None and self.ctx.vfs.resolve(self.path).is_local:
            # A Pod made elsewhere, or moved: its marker says so (core/pods.py).
            self.ctx.pods.notice(self.path, [e.name for e in batch] if (self._soft or self._first_batch)
                                 else [e.name for e in self.listing.all_entries] + [e.name for e in batch])
        if self._soft or self._first_batch:
            self._reset_listing(batch)
        elif batch:
            self.listing.add(batch)
        self._first_batch = False
        if self.listing.generation != getattr(self, "_pushed_gen", None):     # skip a pointless refresh
            self._push_to_view(sync=self.listing.total <= ASYNC_FILTER_THRESHOLD)
        self._set_message(self._empty_message())
        restore, self._restore = self._restore, None
        if restore and self.view is not None:
            if restore.get("selection"):
                self.view.select_paths(restore["selection"], scroll=False)
            if restore.get("top"):
                self.view.scroll_to_path(restore["top"])
        if self._select_after_load and self.view is not None:
            wanted = self._select_after_load
            missing = [p for p in wanted if not self.qmodel.index_for_path(p).isValid()]
            if missing and self._in_open_folder(missing):
                pass                                     # an open folder in the tree, read next: load_children
            else:
                self.view.select_paths(wanted)
                # (read again straight after - files were still arriving: wait for them)
                if not (self._refresh_again and missing):
                    self._select_after_load = None
        elif place is not None and self.view is not None and not self.view.currentIndex().isValid():
            self.view.put_cursor(place)
        self.ctx.watcher.forget(self.path)
        self.ctx.tagging.look(self.path, self.listing.all_entries)        # (tags other programs gave)
        self.ctx.git.look(self.path, again=self._soft)
        self._publish_selection()
        if self._refresh_again:
            self._refresh_again = False
            self.refresh(soft=True, quiet=True)

    def _in_open_folder(self, paths: List[str]) -> bool:
        fs = self.ctx.vfs.resolve(self.path)
        open_folders = set(self.qmodel.loaded_folders()) if self.view_mode == "tree" else set()
        return any(fs.parent(p) in open_folders for p in paths)

    def _on_scan_error(self, exc: BaseException) -> None:
        self._loading = False
        self._reset_listing()
        self.qmodel.set_entries([])
        self._set_message(f"Cannot open this location\n\n{exc}")
        self._publish_selection()

    def _push_to_view(self, sync: bool = False) -> None:
        if not sync and self.listing.needs_filter and self.listing.total > ASYNC_FILTER_THRESHOLD:
            gen = self.listing.generation
            self.ctx.runner.submit(filter_entries, *self.listing.snapshot(), pool="misc",
                                   on_done=lambda visible: self._filtered(visible, gen))
            return
        self.show_entries(self.listing.visible)
        self._pushed_gen = self.listing.generation
        self._show_message_if_empty()
        self._publish_selection()

    def _filtered(self, visible: List[FileEntry], gen: int) -> None:
        if self.listing.set_visible(visible, gen):
            self.show_entries(visible)
            self._pushed_gen = gen
            self._show_message_if_empty()
            self._publish_selection()

    def _empty_message(self) -> str:
        """What to say when nothing is shown."""
        if self.path == TRASH and self.listing.total == 0:
            return "The trash is empty"
        if is_tag_path(self.path) and self.listing.total == 0:
            return "Nothing has this tag\n(right-click a file → Tags to give it one)"
        if self.listing.total == 0:
            return "This folder is empty"
        if self.filter_text.strip():
            return "No items match the filter"
        if self.changes_only:
            return "Nothing changed here since the last commit"
        return "Only hidden items here\n(press Ctrl+Shift+H to show them)"

    def _publish_selection(self) -> None:
        if self.place_bar.kind:
            self.place_bar.selection_changed(bool(self.selected_entries()))
        self.ctx.bus.publish(Topics.SELECTION_CHANGED, tab=self)

    # ======================================================================
    # Global setting changes
    # ======================================================================
    def _on_hidden_changed(self, value: bool) -> None:
        self.listing.set_show_hidden(value)
        self._push_to_view()
        if not self._loading:
            self._set_message(self._empty_message())

    def _on_pins_changed(self, folders=(), **_) -> None:
        """Something was pinned or unpinned: re-sort if it is here (or in an open tree folder)."""
        from ..core.paths import folder_key
        keys = {folder_key(f) for f in folders}
        here = folder_key(self.path) in keys
        inside = [p for p in self.qmodel.loaded_folders() if folder_key(p) in keys]
        if not here and not inside:
            if hasattr(self.view, "on_folder_changed"):
                for f in folders:
                    self.view.on_folder_changed(f)          # (the Columns view's other columns)
            return
        self.listing.set_pinned(self.ctx.pins.names_in(self.path))
        self._push_to_view(sync=True)
        if hasattr(self.view, "on_folder_changed"):
            for f in folders:
                self.view.on_folder_changed(f)

    def _on_tags_changed(self, paths=None, **_) -> None:
        if is_tag_path(self.path):
            self.refresh(soft=True, quiet=True)
            self.panel.refresh_tab_label(self)
            return
        if "tag:" in self.filter_text.lower():                  # (what it shows may be another now)
            self._on_filter_typed(self.filter_text)
        if self.group_by() == "tags":
            self.show_entries(self.listing.visible)
        self._refresh_look()

    def _on_git_changed(self, **_) -> None:
        """What is known about a repository changed: the branch, the marks, and what "Changes only" shows."""
        self.breadcrumb.set_note(branch_note(self))
        if self.changes_only:
            if self.ctx.git.repo_of(self.path) is None:
                self.set_changes_only(False)
                return
            self.place_bar.show_place(place_for(self))
            shown = None if self.listing.needs_filter or self.qmodel.loaded_folders() else self.listing.visible
            self.listing.set_only(self._is_changed)
            if shown is not None and self.listing.total <= ASYNC_FILTER_THRESHOLD and self.listing.visible == shown:
                self._pushed_gen = self.listing.generation      # (the same files: nothing to disturb)
            else:
                self._push_to_view()
                if not self._loading:
                    self._set_message(self._empty_message())
        self._refresh_look()

    def _is_changed(self, entry: FileEntry) -> bool:
        return self.ctx.git.mark(entry.name, entry.parent or "") in CHANGED

    def set_changes_only(self, on: bool) -> None:
        """Git: show only what changed since the last commit."""
        self.changes_only = on
        self.listing.set_only(self._is_changed if on else None)
        self.place_bar.show_place(place_for(self))
        self._push_to_view()
        if not self._loading:
            self._set_message(self._empty_message())
        self.ctx.actions.sync_checks()

    def _on_sort_changed(self, key: str = "", reverse: bool = False, folders_first: bool = True) -> None:
        self.listing.set_sort(*self.sort_order())
        self._push_to_view()

    def _on_setting_changed(self, key: str, value=None) -> None:
        if key == "view.visible_columns":
            self._update_columns()
            if self.view is not None and hasattr(self.view, "place_name"):
                self.view.place_name()               # (Name moved, the others not: no new model columns)
        elif key in ("view.thumbnails", "view.list_cell_width", "view.list_flow") and self.view is not None:
            self.view.apply_zoom()
        elif key.startswith("thumbnails.") and self.view is not None:
            self.view.viewport().update()             # (a kind of thumbnail switched on or off)
        elif key == "view.alternate_rows" and self.view is not None and self.view_mode in ("details", "tree"):
            self.view.setAlternatingRowColors(bool(value))
        elif key == "appearance.system_icons":
            self._refresh_look()

    # ======================================================================
    # Instant filter
    # ======================================================================
    def show_filter(self, initial: str = "") -> None:
        # The label is as wide as the nav buttons above it, so the field starts where the address bar does.
        self.filter_label.setFixedWidth(self.nav_buttons.sizeHint().width())
        self.filter_bar.show()
        self.filter_edit.setFocus()
        if initial:
            self.filter_edit.setText(self.filter_edit.text() + initial)
        self.filter_edit.end(False)

    def hide_filter(self, focus: bool = True) -> None:
        self.filter_edit.clear()
        self.filter_bar.hide()
        if focus:
            self.focus_view()

    def _leave_filter(self) -> None:
        """Going to another folder: close the filter, but leave what is on show as it is. (Clearing
        the text like hide_filter does redrew the old folder, whole, until the new one was read.)"""
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.filter_text = ""
        self.filter_bar.hide()
        self._leaving_filter = True

    def _reset_listing(self, entries=()) -> None:
        """What was listed goes - and with it the filter of the folder we left, if any."""
        if self._leaving_filter:
            self._leaving_filter = False
            self.listing.set_query(None)
        if not self.changes_only and self.listing.only is not None:
            self.listing.set_only(None)
        self.listing.reset(entries)

    def toggle_filter(self) -> None:
        if self.filter_bar.isVisible():
            self.hide_filter()
        else:
            self.show_filter()

    def _on_filter_typed(self, text: str) -> None:
        self.filter_text = text
        self._leaving_filter = False
        text = text.strip()
        self.listing.set_query(safe_compile(text) if text else None)
        self._push_to_view()
        if not self._loading:
            self._set_message(self._empty_message())

    # ======================================================================
    # View host callbacks (see ui/views/base.py)
    # ======================================================================
    def on_view_activate(self, entries: List[FileEntry], new_tab: bool) -> None:
        ops = self.ctx.archive_ops
        browse = [e for e in entries if ops is not None and ops.opens_as_folder(e)]     # zip, 7z, tar...
        if browse:
            if len(browse) == 1 and len(entries) == 1 and not new_tab:
                ops.browse(browse[0].path, self)
                return
            for e in browse:
                ops.browse(e.path, self, new_tab=True)
            entries = [e for e in entries if e not in browse]
        dirs = [e for e in entries if e.is_dir]
        files = [e for e in entries if not e.is_dir]
        if dirs:
            if new_tab or len(dirs) > 1:
                for d in dirs:
                    self.panel.open_tab(d.path, activate=False)
            else:
                self.navigate(dirs[0].path)
        for f in files[:20]:                   # guard against opening 5000 files by accident
            self.ctx.commands.open_file(f.path)

    def on_view_selection_changed(self) -> None:
        self._publish_selection()

    def on_view_type(self, text: str) -> None:
        self.show_filter(text)

    def on_view_sort(self, column: str) -> None:
        if self.path == TRASH:                  # (an order of its own)
            now, reverse = self.sort_order()[:2]
            self.ctx.settings.set("view.trash_sort", [column, not reverse if column == now else column == "deleted"])
            self._on_sort_changed()
            if hasattr(self.view, "update_sort_indicator"):
                self.view.update_sort_indicator()
        else:
            self.ctx.commands.set_sort(column)

    # ======================================================================
    # Session state
    # ======================================================================
    def get_state(self) -> dict:
        view_state = (self.view.get_state() if self.view is not None else None) or self._view_state
        return {
            "path": self.path,
            "history": self.history.to_dict(),
            "selection": [e.path for e in self.selected_entries()][:500],
            "top": self.view.top_path() if self.view is not None else None,
            "view_state": view_state,
        }

    def shutdown(self) -> None:
        """Called before the tab is closed: stop background work and listeners."""
        if self._scan_token:
            self._scan_token.cancel()
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        if self.view is not None:
            self.view.detach_model()
