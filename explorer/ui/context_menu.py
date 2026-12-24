"""
The right-click menu for files/folders and for the empty background.

It only BUILDS the menu; every entry calls a method on ``ctx.commands`` or
re-uses a QAction from the action registry (so shortcuts show up too).
To add an entry: add one line here (+ one method in commands.py if new). One that some people can
do without gets a switch in Settings too: a part (core/menu_parts.py), asked for with ``shown``.
"""
from __future__ import annotations

from collections import Counter
from typing import Callable, List, Optional

from PySide6.QtWidgets import QMenu

from ..core.fileinfo import FileEntry
from ..core.folder_colors import PALETTE
from ..core.grouping import GROUPS, NONE
from ..core.menu_parts import shown
from ..core.paths import outermost
from ..services.checksums import is_list
from ..services.sync.model import MOST
from ..vfs.archive import is_archive_path
from ..vfs.trash import ROOT as TRASH, is_trash_path
from . import send_to
from .menus import add as _add, named as _named
from .send_to import Picked
from .views.registry import VIEW_TYPES

SORT_LABELS = [("name", "Name"), ("size", "Size"), ("type", "Type"), ("modified", "Date modified")]


def _color_menu(parent: QMenu, ctx, paths: List[str]) -> QMenu:
    menu = parent.addMenu(ctx.icons.folder("#e5534b"), "Folder colour")
    for label, color in PALETTE:
        _add(menu, label, lambda c=color: ctx.commands.set_folder_color(paths, c), ctx.icons.folder(color))
    menu.addSeparator()
    _add(menu, "Custom colour…", lambda: ctx.commands.choose_folder_color(paths))
    _add(menu, "Default colour", lambda: ctx.commands.set_folder_color(paths, None), ctx.icons.folder())
    return menu


def _tags_menu(parent: QMenu, ctx, paths: List[str]) -> QMenu:
    """Every tag, ticked if all of the items have it; some have it: a dash."""
    menu = parent.addMenu(ctx.icons.symbol("tag", force=True), "Tags")
    having = Counter(name for p in paths for name in ctx.tags.of(p))
    for tag in ctx.tags.all():
        count = having[tag.name]
        act = _add(menu, _named(menu, tag.name) + ("   –" if 0 < count < len(paths) else ""),
                   lambda n=tag.name, on=count < len(paths): ctx.commands.set_tag(paths, n, on), ctx.icons.tag(tag.colour))
        act.setCheckable(True)
        act.setChecked(count == len(paths))
    menu.addSeparator()
    _add(menu, "New tag…", lambda: ctx.commands.new_tag(paths))
    if having:
        _add(menu, "Take all tags off", lambda: ctx.commands.clear_tags(paths))
    _add(menu, "Edit the tags…", lambda: ctx.commands.open_settings("tags"))
    return menu


def _category_menu(parent: QMenu, ctx, paths: List[str], label: str = "Add to sidebar") -> QMenu:
    menu = parent.addMenu(label)
    for cat in ctx.categories.all():
        _add(menu, _named(menu, cat["name"]), lambda c=cat["id"]: ctx.commands.add_paths_to_category(paths, c))
    menu.addSeparator()
    _add(menu, "New category…", lambda: ctx.commands.add_paths_to_new_category(paths))
    return menu


def _app_icon(name: str):
    from PySide6.QtGui import QIcon
    if not name:
        return QIcon()
    return QIcon(name) if name.startswith("/") else QIcon.fromTheme(name)


def _open_with_menu(menu: QMenu, ctx, entry: FileEntry) -> None:
    """Linux: "Open With ▸" listing the installed apps for this file type (like Nemo).
    Elsewhere, and for types no app is known for: a single "Open with…". Both lead to the list of
    all applications (ui/open_with.py)."""
    apps = ctx.commands.apps_for(entry.name)
    if not apps:
        _add(menu, "Open with…", lambda: ctx.commands.open_with(entry.path))
        return
    sub = menu.addMenu("Open With")
    for i, app in enumerate(apps):
        label = app.name + ("  (default)" if i == 0 and ctx.desktop_apps.default_for(
            ctx.commands.mime_types(entry.name)) is app else "")
        _add(sub, label, lambda a=app: ctx.commands.open_file(entry.path, a), _app_icon(app.icon))
    sub.addSeparator()
    _add(sub, "Other application…", lambda: ctx.commands.open_with(entry.path))


def _cloud_items(menu: QMenu, ctx, entries: List[FileEntry]) -> None:
    """ "Always keep on this device" / "Free up space" for files in a cloud folder."""
    root = None
    for path in dict.fromkeys(e.path if e.is_dir or not e.parent else e.parent for e in entries):
        root = ctx.cloud.find(path)
        if root is None or not root.can_pin:
            return
    menu.addSeparator()
    badge = ctx.icons.cloud_app(root)
    _add(menu, "Always keep on this device", lambda: ctx.commands.set_keep_on_device(entries, True), badge)
    _add(menu, "Free up space", lambda: ctx.commands.set_keep_on_device(entries, False))


def build_item_menu(ctx, tab, entries: List[FileEntry], own: Optional[Callable] = None, keep: bool = False,
                    look: bool = False) -> QMenu:
    """The menu of ``entries``, the same in every list of files. ``tab``: where they are shown (a folder tab, or a tool:
    file_rows.py). ``own(menu)`` puts a tool's own actions at the top. ``keep``: nothing in it takes the files away
    (send_to.Picked). ``look``: only looking at them (a list of what is going to happen)."""
    menu = QMenu(tab)
    if own is not None:
        own(menu)
    if entries:
        menu.addSeparator()
        p = Picked(ctx, entries, keep)
        for part in (_looking,) if look else (_opening, _passing_on, _marks, _changing, _tools):
            part(menu, ctx, tab, p)
            menu.addSeparator()
        if not look:
            _add(menu, "Properties", lambda: ctx.commands.properties(entries), ctx.actions.qaction("file.properties").icon(),
                 "file.properties", _keys(ctx, tab))
    return menu


def _keys(ctx, tab):
    """The keys are shown where they work: in a list that is a file view."""
    return ctx if tab.view is not None else None


def _looking(menu: QMenu, ctx, _tab, p: Picked) -> None:
    files = [e.path for e in p.entries if not e.is_dir]
    if files:
        _add(menu, "Open", lambda: ctx.commands.open_files(files))
    if p.single and not p.single.is_dir:
        _open_with_menu(menu, ctx, p.single)
    _add(menu, "Copy path", lambda: ctx.commands.copy_path(p.paths))


def _opening(menu: QMenu, ctx, tab, p: Picked) -> None:
    cmds, a, ops = ctx.commands, ctx.actions.qaction, ctx.archive_ops
    single, dirs, paths, entries = p.single, p.dirs, p.paths, p.entries
    _add(menu, "Open", lambda: tab.on_view_activate(entries, False))
    if dirs:
        _add(menu, "Open in new tab", lambda: tab.on_view_activate(dirs, True), a("tab.new").icon())
        if ctx.main.panel_area.is_split:
            _add(menu, "Open in other panel", lambda: cmds.open_in_other_panel(dirs[0].path))
    if single and single.parent == "computer://":         # Computer view: a drive -> Mount / Unmount / Eject
        for label, fn, icon in cmds.drive_actions(single.path):
            _add(menu, label, fn, icon)
        if single.is_dir and (single.extra or {}).get("mounted", True) and \
                not single.path.startswith(("device://", "computer://")) and p.local:
            if shown(ctx, "usage"):
                _add(menu, "Analyse disk usage", lambda: cmds.open_disk_usage(single.path), a("tools.usage").icon())
            if shown(ctx, "duplicates"):
                _add(menu, "Find duplicates", lambda: cmds.open_duplicates([single.path]), a("tools.duplicates").icon())
    if single and not single.is_dir:
        _open_with_menu(menu, ctx, single)
    archives_here = [e for e in entries if ops is not None and ops.is_archive(e)]
    if single and archives_here and not ops.opens_as_folder(single):
        _add(menu, "Open as folder", lambda: ops.browse(single.path, tab), ctx.icons.folder())
    if archives_here:
        _archive_items(menu, ctx, archives_here)
    if p.in_trash and tab.path == TRASH:
        menu.addSeparator()
        _add(menu, "Restore", lambda: cmds.restore_from_trash(paths), a("edit.restore").icon(), "edit.restore", _keys(ctx, tab))
        _add(menu, "Restore to…", lambda: cmds.restore_to(paths))
    if p.read_only and not p.in_trash:
        menu.addSeparator()
        _add(menu, "Extract…", lambda: ops.extract_selection(entries), a("file.extract").icon())
    if single and single.is_link and p.local:
        _add(menu, "Show the original", lambda: cmds.show_original(single.path), ctx.icons.symbol("link-arrow"))
    if single and single.is_dir and ctx.pods is not None and ctx.pods.is_pod(single.path) and getattr(tab, "KIND", "") != "pods":
        _add(menu, "Show in Pods", lambda: cmds.open_pods(single.path), a("tools.pods").icon())
    if single and single.parent and tab.is_utility:
        _add(menu, "Open containing folder", lambda: tab.navigate(single.parent, select=[single.path]), ctx.icons.folder())
    if single and single.is_dir and p.local and shown(ctx, "terminal"):
        _add(menu, "Open terminal here", lambda: cmds.open_external_terminal(single.path), a("tools.terminal_external").icon())


def _passing_on(menu: QMenu, ctx, tab, p: Picked) -> None:
    """The clipboard, the other panel, and the other tools."""
    cmds, a, keys = ctx.commands, ctx.actions.qaction, _keys(ctx, tab)
    single, paths = p.single, p.paths
    if p.may_go:
        _add(menu, "Cut", lambda: cmds.cut(paths), a("edit.cut").icon(), "edit.cut", keys)
    _add(menu, "Copy", lambda: cmds.copy(paths), a("edit.copy").icon(), "edit.copy", keys)
    if not p.fixed and shown(ctx, "duplicate"):
        _add(menu, "Duplicate", lambda: cmds.duplicate(paths), a("edit.duplicate").icon(), "edit.duplicate", keys)
    if single and single.is_dir and (p.in_archive or not p.read_only):
        _add(menu, "Paste into folder", lambda: cmds.paste(single.path), a("edit.paste").icon(), enabled=cmds.can_paste())
    if shown(ctx, "copy_path"):
        _add(menu, "Copy path", lambda: cmds.copy_path(paths), None, "edit.copy_path", keys)
    if ctx.main.panel_area.is_split:
        _add(menu, "Copy to other panel", lambda: cmds.transfer_to_other_panel(paths, move=False), None, "edit.copy_other", keys)
        if p.may_go:
            _add(menu, "Move to other panel", lambda: cmds.transfer_to_other_panel(paths, move=True), None, "edit.move_other", keys)
    if not p.drives and shown(ctx, "send_to"):
        send_to.fill(menu.addMenu(ctx.icons.symbol("send"), "Send to"), ctx, p)


def _marks(menu: QMenu, ctx, tab, p: Picked) -> None:
    cmds = ctx.commands
    if p.in_trash or any(e.parent == "computer://" for e in p.entries):              # (drives keep their own order)
        return
    pinned = [e for e in p.entries if ctx.pins.contains(e)]
    if len(pinned) < len(p.entries) and shown(ctx, "pin"):
        _add(menu, "Pin to top", lambda: cmds.set_pinned(p.paths, True), ctx.icons.symbol("pin", force=True), "edit.pin", _keys(ctx, tab))
    if pinned:
        _add(menu, "Unpin", lambda: cmds.set_pinned([e.path for e in pinned], False), ctx.icons.symbol("unpin", force=True))
    if not p.read_only and shown(ctx, "tags"):
        _tags_menu(menu, ctx, p.paths)


def _changing(menu: QMenu, ctx, tab, p: Picked) -> None:
    cmds, a, keys = ctx.commands, ctx.actions.qaction, _keys(ctx, tab)
    single, paths = p.single, p.paths
    if p.in_trash and tab.path == TRASH:
        _add(menu, "Delete permanently", lambda: cmds.delete(paths), a("edit.delete").icon(), "edit.trash", keys)
    if single and not p.fixed:
        _add(menu, "Rename", lambda: cmds.rename(tab, single), a("edit.rename").icon(), "edit.rename", keys)
    if p.in_archive and p.may_go:
        _add(menu, "Delete from the archive", lambda: cmds.delete(paths), a("edit.delete").icon(), "edit.trash", keys)
    if p.read_only:
        return
    if not single and not p.fixed:
        _add(menu, f"Bulk rename {len(paths):,} items…", lambda: cmds.open_rename(paths), a("tools.rename").icon(), "tools.rename", keys)
    if p.may_go:
        if p.local:
            _add(menu, "Move to trash", lambda: cmds.delete(paths), a("edit.trash").icon(), "edit.trash", keys)
        if shown(ctx, "delete_for_good") or not p.local:             # (no trash for them: all there is)
            _add(menu, "Delete permanently", lambda: cmds.delete(paths, permanent=True), a("edit.delete").icon(), "edit.delete", keys)
    _cloud_items(menu, ctx, p.entries)


def _tools(menu: QMenu, ctx, _tab, p: Picked) -> None:
    if p.read_only:
        return
    cmds, a, ops = ctx.commands, ctx.actions.qaction, ctx.archive_ops
    single, dirs, paths, local = p.single, p.dirs, p.paths, p.local
    if local and ops is not None and shown(ctx, "compress"):
        name = ops.default_archive_name(outermost(paths) if dirs else paths) + _quick_ext(ctx)
        _add(menu, f"Compress to “{_named(menu, name)}”", lambda: ops.quick_compress(paths), a("tools.compress").icon())
        _add(menu, "Compress…", lambda: cmds.compress_selected(paths))
    if not p.drives and shown(ctx, "checksums"):
        verify = single is not None and not single.is_dir and is_list(single.name)
        _add(menu, "Verify the checksums in it" if verify else "Checksums…", lambda: cmds.open_checksums(paths),
             a("tools.checksums").icon())
    if local and single and shown(ctx, "file_manager"):
        _add(menu, "Show in system file manager", lambda: cmds.reveal_in_system(single.path))
    if not dirs:
        return
    menu.addSeparator()
    dir_paths = [d.path for d in dirs]
    if shown(ctx, "folder_colour"):
        _color_menu(menu, ctx, dir_paths)
    if shown(ctx, "sidebar"):
        _category_menu(menu, ctx, dir_paths)
    if shown(ctx, "search"):
        _add(menu, "Search in " + ("this folder…" if single else "these folders…"), lambda: cmds.open_search(dir_paths),
             a("edit.search").icon())
    if single and local and shown(ctx, "usage"):
        _add(menu, "Analyse disk usage", lambda: cmds.open_disk_usage(single.path), a("tools.usage").icon())
    if local and shown(ctx, "duplicates"):
        _add(menu, "Find duplicates" + (" in these folders" if not single else ""), lambda: cmds.open_duplicates(dir_paths),
             a("tools.duplicates").icon())
    if not shown(ctx, "sync"):
        return
    if 2 <= len(dir_paths) <= MOST and len(dirs) == len(p.entries):
        _add(menu, "Synchronise these folders", lambda: cmds.open_sync(dir_paths), a("tools.sync").icon())
    elif single:
        _add(menu, "Synchronise this folder…", lambda: cmds.open_sync(dir_paths), a("tools.sync").icon())


def ops_can_change(ctx, path: str) -> bool:
    return is_archive_path(path) and ctx.archive_ops is not None and ctx.archive_ops.can_change(path)


def _quick_ext(ctx) -> str:
    from ..services import archives
    fmt = ctx.settings.get("archives.format", "zip")
    if archives.FORMATS.get(fmt, ("", "", False))[2] and not archives.seven_zip():
        fmt = "zip"
    return archives.FORMATS.get(fmt, archives.FORMATS["zip"])[1]


def _archive_items(menu: QMenu, ctx, archive_entries: List[FileEntry]) -> None:
    """Extract here / to a folder / with the dialog, for archives on this computer."""
    from ..services import archives
    ops = ctx.archive_ops
    paths = [e.path for e in archive_entries]
    icon = ctx.actions.qaction("file.extract").icon()
    menu.addSeparator()
    _add(menu, "Extract here", lambda: ops.extract_here(paths), icon)
    if len(paths) == 1:
        _add(menu, f"Extract to “{_named(menu, archives.stem(archive_entries[0].name))}/”", lambda: ops.extract_to_folder(paths))
        _add(menu, "Extract…", lambda: ops.extract_dialog(paths[0]))
    else:
        _add(menu, "Extract each to its own folder", lambda: ops.extract_to_folder(paths))


def build_background_menu(ctx, tab) -> QMenu:
    cmds = ctx.commands
    a = ctx.actions.qaction
    menu = QMenu(tab)
    folder = tab.current_folder
    if folder and is_trash_path(folder):
        if folder == TRASH:
            _add(menu, "Empty the trash…", cmds.empty_trash, a("edit.empty_trash").icon())
            menu.addSeparator()
        folder = None
    if folder and ctx.vfs.resolve(folder).read_only:      # inside an archive
        archive = ctx.vfs.archive.archive_file(folder)
        _add(menu, "Extract everything…", lambda: ctx.archive_ops.extract_dialog(archive), a("file.extract").icon())
        _add(menu, "Extract here (next to the archive)", lambda: ctx.archive_ops.extract_here([archive]))
        menu.addSeparator()
        if ops_can_change(ctx, folder):
            here = folder
            _add(menu, "Add files…", lambda: ctx.archive_ops.choose_and_add(here), a("file.new_file").icon())
            _add(menu, "New folder…", lambda: cmds.new_folder(tab), a("file.new_folder").icon(), "file.new_folder", ctx)
            _add(menu, "New empty file…", lambda: cmds.new_file(tab))
            _add(menu, "Paste", lambda: cmds.paste(here), a("edit.paste").icon(), "edit.paste", ctx, enabled=cmds.can_paste())
            menu.addSeparator()
        folder = None
    if tab.path.startswith("computer://"):
        for action in ("net.map_drive", "net.new"):            # (the first: Windows only)
            if a(action) is not None:
                menu.addAction(a(action))
        menu.addSeparator()
    if folder:
        new = menu.addMenu(a("file.new_folder").icon(), "Create new")
        _add(new, "Folder…", lambda: cmds.new_folder(tab), a("file.new_folder").icon(), "file.new_folder", ctx)
        _add(new, "Empty file…", lambda: cmds.new_file(tab), a("file.new_file").icon())
        if ctx.vfs.resolve(folder).is_local:
            _add(new, "Pod… (a folder of links)", lambda: cmds.new_pod(tab), a("file.new_pod").icon())
        _add(menu, "Paste", lambda: cmds.paste(folder), a("edit.paste").icon(), "edit.paste", ctx,
             enabled=cmds.can_paste())
        menu.addSeparator()
    _add(menu, "Select all", lambda: tab.view.select_all(), None, "edit.select_all", ctx)
    _add(menu, "Invert selection", lambda: tab.view.invert_selection(), None, "edit.invert", ctx)
    menu.addSeparator()
    view = menu.addMenu("View")
    for mode in VIEW_TYPES:
        view.addAction(a(f"view.{mode}"))
    sort = menu.addMenu("Sort by")
    for key, _label in SORT_LABELS:
        sort.addAction(a(f"sort.{key}"))
    sort.addSeparator()
    sort.addAction(a("view.sort_desc"))
    sort.addAction(a("view.folders_first"))
    group = menu.addMenu("Group by")
    for key in [NONE, *GROUPS]:
        group.addAction(a(f"group.{key}"))
    if ctx.settings.get("view.group_by", NONE) != NONE:
        group.addSeparator()
        group.addAction(a("groups.fold"))
        group.addAction(a("groups.unfold"))
    menu.addAction(a("view.hidden"))
    if ctx.git.repo_of(tab.path) is not None:
        menu.addAction(a("view.changes_only"))
    menu.addAction(a("view.refresh"))
    if folder:
        menu.addSeparator()
        local = ctx.vfs.resolve(folder).is_local
        if local and shown(ctx, "terminal"):
            _add(menu, "Open terminal here", lambda: cmds.open_external_terminal(folder),
                 a("tools.terminal_external").icon())
        if shown(ctx, "sidebar"):
            _category_menu(menu, ctx, [folder], "Add this folder to sidebar")
        if shown(ctx, "search"):
            _add(menu, "Search in this folder…", lambda: cmds.open_search([folder]), a("edit.search").icon(),
                 "edit.search", ctx)
        _add(menu, "Bulk rename in this folder…", lambda: cmds.open_rename([]), a("tools.rename").icon())
        if local and shown(ctx, "usage"):
            _add(menu, "Analyse disk usage of this folder", lambda: cmds.open_disk_usage(folder),
                 a("tools.usage").icon())
        if local and shown(ctx, "duplicates"):
            _add(menu, "Find duplicates in this folder", lambda: cmds.open_duplicates([folder]),
                 a("tools.duplicates").icon())
        _add(menu, "Properties", lambda: cmds.properties_of_path(folder), a("file.properties").icon())
    ctx.actions.sync_checks()
    return menu
