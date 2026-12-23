"""
ViewHost - the part of the view "host" interface (see base.py) that every tab
showing files answers the same way: the folder tab (ui/tab.py) and the Search
tab (ui/utility/search_tab.py). The rest (activate, type, sort...) differs per
tab and stays there.

Mixed in before the tab's Qt class. Expects ``self.ctx``, ``self.panel``, ``self.view``,
``self.view_mode``, ``self.view_slot`` (the layout the view is in), ``self.qmodel`` (its FileModel)
and ``self.listing`` (a core.folder_model.FolderModel), and has ``_update_columns()``.
(What the rest of the app asks of a tab that shows no files is in ui/utility/base.py.)

What is listed goes one way: a thread reads files and puts them in order (``arrivals``), the tab
takes the listing (``take_list``) and shows it (``update_list``), and then what waited for the
rows can be selected (``_list_shown``). Another order or filter begins at ``arrange_list``.
"""
from __future__ import annotations

from typing import Callable, List, Optional

from ...core import pace
from ...core.fileinfo import FileEntry
from ...core.folder_model import AT_ONCE, Arrivals, How, Listing, listed, relisted
from ...core.grouping import NONE, Groups
from ...core.tasks import CancelToken
from ..qt_bridge import qt_schedule
from .registry import view_class


# Settings that say how big something is in a view, or what fits in it.
SIZES = ("view.thumbnails", "thumbnails.from_icons", "thumbnails.from_rows", "view.list_cell_width", "view.list_flow",
         "view.row_space", "view.icon_name_lines", "view.icon_space", "view.tree_indent", "view.columns_width",
         "view.columns_preview")


class ViewHost:
    _message = ""                              # shown in place of the items while there are none
    _view_state: dict = {}                     # what the last view remembered: opened folders...
    _folded: frozenset = frozenset()           # titles of the groups that are folded
    _arrivals: Optional[Arrivals] = None       # a thread is reading what will be listed
    _at_work: Optional[CancelToken] = None     # a thread is putting in order what is listed

    def ensure_view(self) -> None:
        """Create the view for the global view mode (or swap it if the mode changed), with the
        same items selected, the same one at the top, and the keyboard where it was - in view, if it was."""
        mode = self.ctx.settings.get("view.mode", "details")
        old = self.view
        if old is not None and self.view_mode == mode:
            return
        selected, top, current, in_view, had_focus = [], None, None, False, False
        if old is not None:
            selected = [e.path for e in old.selected_entries()]
            top, current, had_focus = old.top_path(), old.current_path(), old.hasFocus()
            in_view = old.viewport().rect().intersects(old.visualRect(old.currentIndex()))
            self._view_state = old.get_state() or self._view_state
            old.detach_model()
            self.view_slot.removeWidget(old)
            old.hide()
            old.deleteLater()
            pace.tidy(qt_schedule)
        self.view = view_class(mode)(self.ctx, self, self.ctx.settings.get(f"view.zoom.{mode}", 1), self)
        self.view_mode = mode
        self.view_slot.addWidget(self.view)
        self.view_slot.activate()                    # (it has its size now: what fits in it is known)
        self._update_columns()
        self.view.attach_model(self.qmodel)
        if self._view_state:
            self.view.set_state(self._view_state)
        if selected:
            self.view.select_paths(selected, cursor=current, scroll=False)
        if top:
            self.view.scroll_to_path(top)
        if selected and in_view:
            self.view.scrollTo(self.view.currentIndex())
        self._show_message_if_empty()
        if had_focus:
            self.view.setFocus()

    def group_by(self) -> str:
        """How the items are grouped: a key of core/grouping.GROUPS, or "none"."""
        return self.ctx.settings.get("view.group_by", NONE)

    def groups(self) -> Optional[Groups]:
        by, tags = self.group_by(), self.ctx.tags
        return None if by == NONE else Groups(by, self._folded, tags.of, [t.name for t in tags.all()])

    def on_view_heading(self, title: str) -> None:
        """A heading's arrow: fold its group, or unfold it."""
        self.fold_groups(self._folded ^ {title})

    def fold_groups(self, titles) -> None:
        self._folded = frozenset(titles)
        self.arrange_list(groups=self.groups())

    def group_titles(self) -> List[str]:
        return [self.qmodel.entry(self.qmodel.index(row, 0)).name for row in self.qmodel.headings]

    def _on_group_changed(self, **_) -> None:
        self.fold_groups(())

    # -- what is listed ---------------------------------------------------------------------
    def arrivals(self, how: Callable[[], How], show: Optional[Callable[[Listing], None]], first: float,
                 before: Optional[List[FileEntry]]) -> Arrivals:
        """For a thread that is about to read what will be listed here. (Whatever was being read isn't wanted any more.)"""
        self.stop_reading()
        self._arrivals = Arrivals(how, self.ctx.dispatcher.post, show, first, self._least_wait, before)
        return self._arrivals

    def stop_reading(self) -> None:
        if self._arrivals is not None:
            self._arrivals.token.cancel()
            self._arrivals = None

    def _least_wait(self, count: int) -> float:
        """The Tree view lays out every row each time: what comes after the first screenfuls waits."""
        return 1.0 if self.view_mode == "tree" and count > 2000 else 0.0

    def arrange_list(self, **how) -> None:
        """Another order, another filter... (core/folder_model.How)"""
        self.listing.change(**how)
        self.update_list()

    def take_list(self, listing: Listing, others: bool = False) -> None:
        """A thread has read or put in order what the tab lists now. ``others``: files that have nothing to do with
        those on show."""
        old = self.listing.all_entries
        self.listing.take(listing)
        if others:
            self.view.start_at_top()
            if not self.listing.ready:
                self.qmodel.set_entries([])      # (they are wanted in another order by now: these don't wait for that)
        self.update_list()
        if len(old) > AT_ONCE:
            box = [old]
            del old
            self.ctx.runner.submit(pace.let_go, box, pool="rubbish")

    def update_list(self) -> None:
        """Show the files as they are wanted now. A large folder is put in order by a worker: the rows follow when that
        is done. (The window would stand still meanwhile.)"""
        listing = self.listing
        if self._at_work is not None:
            self._at_work.cancel()
            self._at_work = None
        if not listing.ready:
            if listing.total > AT_ONCE:
                token = self._at_work = CancelToken()
                self.ctx.runner.submit(relisted, listing.now, listing.how, token.check, token=token, on_done=self.take_list)
                return
            listing.work_out()
        rows = listing.now.rows
        if rows.entries != self.qmodel.rows.entries or self.qmodel.loaded_folders():     # (else: the same files, the same order)
            self.qmodel.set_rows(rows)
        self._show_message_if_empty()
        self._list_shown()

    def _list_shown(self) -> None:
        """Hook: the rows are there."""

    def _set_message(self, text: str) -> None:
        self._message = text
        self._show_message_if_empty()

    def _show_message_if_empty(self) -> None:
        if self.view is not None:
            self.view.set_message(self._message if self.qmodel.rowCount() == 0 else "")

    def _refresh_look(self) -> None:
        if self.view is not None:
            self.view.refresh_look()

    def sort_anew(self) -> None:
        """Names are compared in another way now (view.natural_sort): all that is listed is put in order again."""
        if self._arrivals is not None:                       # (being read, half of it sorted the old way)
            self.refresh()
            return
        self.listing.change()
        if self._at_work is not None:
            self._at_work.cancel()
        token = self._at_work = CancelToken()
        self.ctx.runner.submit(listed, self.listing.all_entries, self.listing.how, token.check, token=token, on_done=self.take_list)
        self.qmodel.reload_children()
        self.view.forget_listings()

    def _on_zoom_changed(self, mode: str, level: int) -> None:
        if self.view is not None and self.view_mode == mode:
            self.view.set_zoom(level)

    def show_setting(self, key: str, value=None) -> None:
        """A setting changed that says how files are shown."""
        view = self.view
        if key == "view.visible_columns":
            self._update_columns()
            view.place_name()                        # (Name moved, the others not: no new model columns)
        elif key in SIZES:
            view.apply_zoom()
        elif key == "view.natural_sort":
            self.sort_anew()
        elif key.startswith("thumbnails."):
            view.viewport().update()                 # (a kind of thumbnail switched on or off)
        elif key == "view.alternate_rows" and view.shows_columns:
            view.setAlternatingRowColors(bool(value))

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

    def how_inside(self, folder: str, filtered: bool = True) -> How:
        """How another folder's files are listed - one opened in the tree, or beside this one: like the main list,
        with the pinned ones of its own first."""
        how = self.listing.how._replace(groups=None, pinned=self.ctx.pins.names_in(folder))
        return how if filtered else how._replace(query=None, only=None)

    def load_children(self, path: str, callback: Callable[[Listing], None]) -> None:
        how = self.how_inside(path)
        self.ctx.scanner.list_all(path, callback, lambda exc: callback(listed([], how)), lambda entries: listed(entries, how))

    def prepare_children(self, folder: str, listing: Listing, filtered: bool = True) -> Listing:
        """Another folder's files, as they are wanted now."""
        how = self.how_inside(folder, filtered)
        return listing if listing.how == how else relisted(listing, how)
