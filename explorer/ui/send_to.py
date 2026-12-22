"""
Send to - handing files on to another tool. It is in the right-click menu of every list of files (a folder, a
search, the largest files of Disk usage, a group of duplicates, the differences of a sync...), and in the File menu
for what is selected.

    fill(menu, ctx, Picked(ctx, entries))      a line for each tool that can do something with all of them
    TOOLS                                      where they can go

To add a tool: a function in commands.py that takes a list of paths, and one line in TOOLS.
"""
from __future__ import annotations

from typing import Callable, List, NamedTuple

from ..core.fileinfo import FileEntry
from ..core.paths import name_of
from ..vfs.archive import is_archive_path
from ..vfs.trash import is_trash_path
from .menus import add, named

PODS_AT_MOST = 12


class Picked:
    """The files a menu is for, and what has to be known of them: asked once, not again for each of its lines.
    ``keep``: together they are all there is of something (every copy of a file, say), so nothing takes them away."""

    def __init__(self, ctx, entries: List[FileEntry], keep: bool = False) -> None:
        self.entries, self.keep = entries, keep
        self.paths = [e.path for e in entries]
        self.single = entries[0] if len(entries) == 1 else None
        self.dirs = [e for e in entries if e.is_dir]
        systems = {id(fs): fs for fs in map(ctx.vfs.resolve, (path for path in self.paths if "://" in path))}.values()
        self.local = all(fs.is_local for fs in systems)                                      # (none: all are on this computer)
        self.read_only = any(fs.read_only for fs in systems)                                 # in an archive, in the trash
        self.in_trash = any(map(is_trash_path, self.paths[:1]))
        self.in_archive = self.read_only and all(map(is_archive_path, self.paths)) and \
            ctx.archive_ops is not None and ctx.archive_ops.can_change(self.paths[0])        # ...one that can be changed
        self.drives = any(not e.parent or e.extra and e.extra.get("kind") for e in entries)  # a whole drive, share, tag...
        self.fixed = self.read_only and not self.in_archive or self.drives                   # they stay as they are
        self.may_go = not self.fixed and not keep                                            # to be cut, moved or deleted


class Tool(NamedTuple):
    label: str
    icon: str                                              # the icon of this action (actions.py)
    takes: Callable[[Picked], bool]
    send: Callable[[object, List[str]], None]              # (commands, paths)


TOOLS = (
    Tool("Rename…", "tools.rename", lambda p: not p.read_only and not p.fixed, lambda c, paths: c.open_rename(paths)),
    Tool("Compress…", "tools.compress", lambda p: p.local and not p.drives, lambda c, paths: c.compress_selected(paths)),
    Tool("Checksums…", "tools.checksums", lambda p: not p.read_only and not p.drives, lambda c, paths: c.open_checksums(paths)),
    Tool("Copy to a folder…", "edit.copy", lambda p: not p.drives, lambda c, paths: c.transfer_to_a_folder(paths)),
    Tool("Move to a folder…", "edit.move_other", lambda p: p.may_go, lambda c, paths: c.transfer_to_a_folder(paths, move=True)),
    Tool("New Pod…", "file.new_pod", lambda p: p.local and not p.drives, lambda c, paths: c.pod_of(paths)),
)


def fill(menu, ctx, picked: Picked) -> None:
    commands, icon = ctx.commands, lambda action: ctx.actions.qaction(action).icon()
    for tool in TOOLS:
        if picked.entries and tool.takes(picked):
            add(menu, tool.label, lambda t=tool: t.send(commands, picked.paths), icon(tool.icon))
    if picked.entries and picked.local and not picked.drives:
        pods = [pod for pod in ctx.pods.all() if pod not in picked.paths] if ctx.pods is not None else []
        for pod in sorted(pods, key=lambda pod: name_of(pod).lower())[:PODS_AT_MOST]:
            line = add(menu, f"Pod “{named(menu, name_of(pod))}”", lambda pod=pod: commands.add_to_pod(pod, picked.paths),
                       ctx.icons.folder_for(pod))
            line.setToolTip(pod)
    if menu.isEmpty():
        menu.addAction("Nothing is selected" if not picked.entries else "There is no tool for these").setEnabled(False)
