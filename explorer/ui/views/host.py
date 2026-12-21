"""
ViewHost - the part of the view "host" interface (see base.py) that every tab
showing files answers the same way: the folder tab (ui/tab.py) and the Search
tab (ui/utility/search_tab.py). The rest (activate, type, sort...) differs per
tab and stays there.

Mixed in before the tab's Qt class. Expects ``self.ctx``, ``self.panel``, ``self.view``,
``self.view_mode``, ``self.view_slot`` (the layout the view is in), ``self.qmodel`` (its FileModel)
and ``self.listing`` (a core.folder_model.FolderModel), and has ``_update_columns()``.
"""
from __future__ import annotations

from operator import attrgetter
from typing import List, Optional, Tuple

from ...core.fileinfo import FileEntry
from ...core.folder_model import filter_entries
from ...core.grouping import NONE, arrange
from ...core.sorting import key_func
from .registry import view_class


class ViewHost:
    _message = ""                              # shown in place of the items while there are none
    _view_state: dict = {}                     # what the last view remembered: opened folders...
    _folded: frozenset = frozenset()           # titles of the groups that are folded

    def ensure_view(self) -> None:
        """Create the view for the global view mode (or swap it if the mode changed), with the
        same items selected, the same one at the top, and the keyboard where it was."""
        mode = self.ctx.settings.get("view.mode", "details")
        old = self.view
        if old is not None and self.view_mode == mode:
            return
        selected, top, had_focus = [], None, False
        if old is not None:
            selected = [e.path for e in old.selected_entries()]
            top = old.top_path()
            had_focus = old.hasFocus()
            self._view_state = old.get_state() or self._view_state
            old.detach_model()
            self.view_slot.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.view = view_class(mode)(self.ctx, self, self.ctx.settings.get(f"view.zoom.{mode}", 1), self)
        self.view_mode = mode
        self.view_slot.addWidget(self.view)
        self._update_columns()
        self.view.attach_model(self.qmodel)
        if self._view_state:
            self.view.set_state(self._view_state)
        if selected:
            self.view.select_paths(selected, scroll=False)
        if top:
            self.view.scroll_to_path(top)
        self._show_message_if_empty()
        if had_focus:
            self.view.setFocus()

    def group_by(self) -> str:
        """How the items are grouped: a key of core/grouping.GROUPS, or "none"."""
        return self.ctx.settings.get("view.group_by", NONE)

    def show_entries(self, entries: List[FileEntry]) -> None:
        """Hand the finished list to the view, under headings if it is to be grouped."""
        by = self.group_by()
        if by == NONE or not entries:
            self.qmodel.set_entries(entries)
            return
        key, descending = self.sort_order()[:2]
        tags = self.ctx.tags
        self.qmodel.set_entries(*arrange(entries, by, key, bool(descending), self._folded, self.listing.pinned, tags.of,
                                         [t.name for t in tags.all()]))

    def on_view_heading(self, title: str) -> None:
        """A heading's arrow: fold its group, or unfold it."""
        self.fold_groups(self._folded ^ {title})

    def fold_groups(self, titles) -> None:
        self._folded = frozenset(titles)
        self.show_entries(self.listing.visible)

    def group_titles(self) -> List[str]:
        return [self.qmodel.entry(self.qmodel.index(row, 0)).name for row in self.qmodel.headings]

    def _on_group_changed(self, **_) -> None:
        self._folded = frozenset()
        self.show_entries(self.listing.visible)

    def _set_message(self, text: str) -> None:
        self._message = text
        self._show_message_if_empty()

    def _show_message_if_empty(self) -> None:
        if self.view is not None:
            self.view.set_message(self._message if self.qmodel.rowCount() == 0 else "")

    def _refresh_look(self) -> None:
        if self.view is not None:
            self.view.refresh_look()

    def _on_zoom_changed(self, mode: str, level: int) -> None:
        if self.view is not None and self.view_mode == mode:
            self.view.set_zoom(level)

    def on_view_context_menu(self, global_pos, entries: List[FileEntry]) -> None:
        self.ctx.commands.show_context_menu(self, global_pos, entries)

    def on_view_zoom(self, delta: int) -> None:
        self.ctx.commands.zoom(delta)

    def on_view_focus(self) -> None:
        self.panel.set_active_panel()

    def sort_order(self) -> tuple:
        """(column, descending, folders first)"""
        s = self.ctx.settings
        return s.get("view.sort_key", "name"), s.get("view.sort_reverse"), s.get("view.folders_first")

    def load_children(self, path: str, callback) -> None:
        self.ctx.scanner.list_all(path, callback, lambda exc: callback([]))

    def _child_filter(self) -> Tuple[Optional[object], bool]:
        """(query, show hidden) for a sub-folder opened in the tree view."""
        return self.listing.query, self.listing.show_hidden

    def prepare_children(self, entries: List[FileEntry]) -> List[FileEntry]:
        """Sort + filter a sub-folder's entries the same way as the main list (tree view)."""
        return self.arranged(entries, *self._child_filter(), self.listing.only)

    def arranged(self, entries: List[FileEntry], query, show_hidden: bool, only=None) -> List[FileEntry]:
        """Another folder's entries (all of one folder), sorted like the main list, the pinned ones first."""
        m = self.listing
        keyf = key_func(m.sort_key)
        for e in entries:
            e.sk = keyf(e)
        sk = attrgetter("sk")
        dirs = sorted((e for e in entries if e.is_dir), key=sk, reverse=m.reverse)
        files = sorted((e for e in entries if not e.is_dir), key=sk, reverse=m.reverse)
        pins = self.ctx.pins
        pinned = pins.names_in(entries[0].parent) if entries and pins is not None else frozenset()
        return filter_entries(dirs, files, query, show_hidden, m.folders_first, m.reverse, pinned, only)
