"""
FileRows - for a tool whose rows are files, shown in a way of its own: blocks of a treemap, checksums, what was
copied... With it, a right-click on them opens the right-click menu of the whole app (ui/context_menu.py), with the
tool's own actions at the top, and they can be sent on to any other tool (ui/send_to.py).

    class UsageTab(FileRows, QWidget)
        self.show_menu(pos, [file_row(path, is_dir, size)], own=lambda menu: add(menu, "Rescan", self.rescan))

UtilityTab and HostedPanel have it. The tabs with a file view of their own (a folder, Search) answer the same calls.
"""
from __future__ import annotations

from typing import Callable, Iterable, List, Optional

from ..core.fileinfo import FileEntry
from ..core.paths import folder_of, name_of
from ..vfs.archive import archive_uri

TABS_AT_ONCE = 10             # (so many folders aren't opened by accident; files: commands.open_files)

# What works on the selected files of a tab with a file view, by its keys as well (actions.py).
FILE_KEYS = ("edit.cut", "edit.copy", "edit.duplicate", "edit.copy_path", "edit.rename", "edit.trash", "edit.delete", "edit.pin",
             "edit.copy_other", "edit.move_other", "edit.select_all", "edit.invert", "tools.rename", "file.extract", "file.properties")


def file_row(path: str, is_dir: bool = False, size: int = 0, mtime: float = 0.0) -> FileEntry:
    """What a tool knows of a file, as the rest of the app wants it. The disk isn't asked."""
    return FileEntry(name_of(path), path, folder_of(path), is_dir, size, mtime)


class FileRows:
    is_utility = True
    view = None                                  # a file view, if it has one: then the keys in the menu work as well
    path = ""

    def show_menu(self, pos, entries: List[FileEntry], own: Optional[Callable] = None, keep: bool = False) -> None:
        """``pos``: on the screen. ``own(menu)`` adds the tool's own actions. ``keep``: see send_to.Picked."""
        if entries or own is not None:
            self.ctx.commands.show_context_menu(self, pos, entries, own, keep)

    def renamed(self, old: str, new: str) -> None:
        """One of the files was given another name, with the menu here. (A list of files to do something with follows.)"""

    def on_view_activate(self, entries: Iterable[FileEntry], new_tab: bool) -> None:
        """Open them: folders (and archives, if Settings says they open like folders) in tabs next to this one, files
        with their application."""
        ops, places, files = self.ctx.archive_ops, [], []
        for e in entries:
            if e.is_dir or ops.opens_as_folder(e):
                places.append(e.path if e.is_dir else archive_uri(e.path))
            else:
                files.append(e.path)
        for n, place in enumerate(places[:TABS_AT_ONCE]):
            behind = new_tab and not self.ctx.settings.get("tabs.to_front", False)
            self._open_tab(place, n, activate=n == 0 and not behind and not files)
        self.ctx.commands.open_files(files)

    def navigate(self, path: str, record: bool = True, select: Optional[List[str]] = None) -> None:
        """"Open containing folder" etc.: a folder tab right next to this one."""
        self._open_tab(path).select_when_listed(select or [])

    def _open_tab(self, path: str, n: int = 0, activate: bool = True):
        at = self.panel.tab_widget.indexOf(self)
        return self.panel.open_tab(path, activate=activate, index=at + 1 + n if at >= 0 else None)
