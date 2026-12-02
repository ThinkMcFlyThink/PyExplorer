"""
ViewHost - the part of the view "host" interface (see base.py) that every tab
showing files answers the same way: the folder tab (ui/tab.py) and the Search
tab (ui/utility/search_tab.py). The rest (activate, type, sort...) differs per
tab and stays there.

Mixed in before the tab's Qt class. Expects ``self.ctx``, ``self.panel``,
``self.view``, ``self.view_mode`` and ``self.listing`` (a core.folder_model.FolderModel).
"""
from __future__ import annotations

from operator import attrgetter
from typing import List, Optional, Tuple

from ...core.fileinfo import FileEntry
from ...core.folder_model import filter_entries
from ...core.sorting import key_func


class ViewHost:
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

    def on_view_drop(self, paths: List[str], dest: str, op: str) -> None:
        self.ctx.commands.drop_files(paths, dest, op)

    def load_children(self, path: str, callback) -> None:
        self.ctx.scanner.list_all(path, callback, lambda exc: callback([]))

    def _child_filter(self) -> Tuple[Optional[object], bool]:
        """(query, show hidden) for a sub-folder opened in the tree view."""
        return self.listing.query, self.listing.show_hidden

    def prepare_children(self, entries: List[FileEntry]) -> List[FileEntry]:
        """Sort + filter a sub-folder's entries the same way as the main list (tree view)."""
        m = self.listing
        keyf = key_func(m.sort_key)
        for e in entries:
            e.sk = keyf(e)
        sk = attrgetter("sk")
        dirs = sorted((e for e in entries if e.is_dir), key=sk, reverse=m.reverse)
        files = sorted((e for e in entries if not e.is_dir), key=sk, reverse=m.reverse)
        query, show_hidden = self._child_filter()
        pins = self.ctx.pins
        pinned = pins.names_in(entries[0].parent) if entries and pins is not None else frozenset()
        return filter_entries(dirs, files, query, show_hidden, m.folders_first, m.reverse, pinned)
