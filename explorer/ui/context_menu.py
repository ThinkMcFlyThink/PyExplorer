"""
The right-click menu for files/folders and for the empty background.

It only BUILDS the menu; every entry calls a method on ``ctx.commands`` or
re-uses a QAction from the action registry (so shortcuts show up too).
To add an entry: add one line here (+ one method in commands.py if new).
"""
from __future__ import annotations

from typing import List

from PySide6.QtWidgets import QMenu

from ..core.fileinfo import FileEntry
from ..core.folder_colors import PALETTE
from ..core.grouping import GROUPS, NONE
from ..core.paths import outermost
from ..services.checksums import is_list
from ..services.sync.model import MOST
from ..vfs.archive import is_archive_path
from ..vfs.trash import ROOT as TRASH, is_trash_path
from .elided_label import fit
from .views.registry import VIEW_TYPES

SORT_LABELS = [("name", "Name"), ("size", "Size"), ("type", "Type"), ("modified", "Date modified")]


def _add(menu: QMenu, label: str, callback, icon=None, shortcut_of: str = "", ctx=None, enabled: bool = True):
    act = menu.addAction(label) if icon is None else menu.addAction(icon, label)
    act.triggered.connect(lambda _=False: callback())
    act.setEnabled(enabled)
    if shortcut_of and ctx is not None:
        qa = ctx.actions.qaction(shortcut_of)
        if qa is not None and qa.shortcuts():
            act.setShortcut(qa.shortcuts()[0])          # display only; the real shortcut lives on the window
            act.setShortcutVisibleInContextMenu(True)
    return act


def _named(menu: QMenu, name: str) -> str:
    """A file's name inside a label: not as wide as the screen, and "Tom & Jerry" keeps its &."""
    return fit(menu.fontMetrics(), name, 280).replace("&", "&&")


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
    having = [ctx.tags.of(p) for p in paths]
    for tag in ctx.tags.all():
        count = sum(tag.name in names for names in having)
        act = _add(menu, _named(menu, tag.name) + ("   –" if 0 < count < len(paths) else ""),
                   lambda n=tag.name, on=count < len(paths): ctx.commands.set_tag(paths, n, on), ctx.icons.tag(tag.colour))
        act.setCheckable(True)
        act.setChecked(count == len(paths))
    menu.addSeparator()
    _add(menu, "New tag…", lambda: ctx.commands.new_tag(paths))
    if any(having):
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
    roots = [ctx.cloud.find(e.path) for e in entries]
    if not roots or not all(r is not None and r.can_pin for r in roots):
        return
    menu.addSeparator()
    badge = ctx.icons.cloud_app(roots[0])
    _add(menu, "Always keep on this device", lambda: ctx.commands.set_keep_on_device(entries, True), badge)
    _add(menu, "Free up space", lambda: ctx.commands.set_keep_on_device(entries, False))


def build_item_menu(ctx, tab, entries: List[FileEntry]) -> QMenu:
    cmds = ctx.commands
    a = ctx.actions.qaction
    menu = QMenu(tab)
    dirs = [e for e in entries if e.is_dir]
    single = entries[0] if len(entries) == 1 else None
    paths = [e.path for e in entries]
    local = all(ctx.vfs.resolve(p).is_local for p in paths)
    read_only = any(getattr(ctx.vfs.resolve(p), "read_only", False) for p in paths)   # inside an archive, in the trash
    in_archive = all(is_archive_path(p) for p in paths) and ops_can_change(ctx, paths[0])      # ...that can be changed
    fixed = read_only and not in_archive
    split = ctx.main.panel_area.is_split
    ops = ctx.archive_ops

    _add(menu, "Open", lambda: tab.on_view_activate(entries, False))
    if dirs:
        _add(menu, "Open in new tab", lambda: tab.on_view_activate(dirs, True), a("tab.new").icon())
        if split:
            _add(menu, "Open in other panel", lambda: cmds.open_in_other_panel(dirs[0].path))
    if single and single.parent == "computer://":         # Computer view: a drive -> Mount / Unmount / Eject
        for label, fn, icon in cmds.drive_actions(single.path):
            _add(menu, label, fn, icon)
        if single.is_dir and (single.extra or {}).get("mounted", True) and \
                not single.path.startswith(("device://", "computer://")) and \
                ctx.vfs.resolve(single.path).is_local:
            _add(menu, "Analyse disk usage", lambda: cmds.open_disk_usage(single.path), a("tools.usage").icon())
            _add(menu, "Find duplicates", lambda: cmds.open_duplicates([single.path]), a("tools.duplicates").icon())
    if single and not single.is_dir:
        _open_with_menu(menu, ctx, single)
    archives_here = [e for e in entries if ops is not None and ops.is_archive(e)]
    if single and archives_here and not ops.opens_as_folder(single):
        _add(menu, "Open as folder", lambda: ops.browse(single.path, tab), ctx.icons.folder())
    if archives_here:
        _archive_items(menu, ctx, archives_here)
    in_trash = is_trash_path(paths[0])
    if in_trash and tab.path == TRASH:
        menu.addSeparator()
        _add(menu, "Restore", lambda: cmds.restore_from_trash(paths), a("edit.restore").icon(), "edit.restore", ctx)
        _add(menu, "Restore to…", lambda: cmds.restore_to(paths))
    if read_only and not in_trash:
        menu.addSeparator()
        _add(menu, "Extract…", lambda: ops.extract_selection(entries), a("file.extract").icon())
    if single and single.is_link and local:
        _add(menu, "Show the original", lambda: cmds.show_original(single.path), ctx.icons.symbol("link-arrow"))
    if tab.search_mode and single:
        _add(menu, "Open containing folder", lambda: tab.navigate(single.parent, select=[single.path]),
             ctx.icons.folder())
    if single and single.is_dir and local:
        _add(menu, "Open terminal here", lambda: cmds.open_external_terminal(single.path),
             a("tools.terminal_external").icon())
    menu.addSeparator()
    if not fixed:
        _add(menu, "Cut", lambda: cmds.cut(paths), a("edit.cut").icon(), "edit.cut", ctx)
    _add(menu, "Copy", lambda: cmds.copy(paths), a("edit.copy").icon(), "edit.copy", ctx)
    if not fixed and not any(e.extra and e.extra.get("kind") for e in entries):      # (not drives and shares)
        _add(menu, "Duplicate", lambda: cmds.duplicate(paths), a("edit.duplicate").icon(), "edit.duplicate", ctx)
    if single and single.is_dir and not fixed:
        _add(menu, "Paste into folder", lambda: cmds.paste(single.path), a("edit.paste").icon(),
             enabled=cmds.can_paste())
    _add(menu, "Copy path", lambda: cmds.copy_path(paths), None, "edit.copy_path", ctx)
    if split:
        _add(menu, "Copy to other panel", lambda: cmds.transfer_to_other_panel(paths, move=False), None,
             "edit.copy_other", ctx)
        if not fixed:
            _add(menu, "Move to other panel", lambda: cmds.transfer_to_other_panel(paths, move=True), None,
                 "edit.move_other", ctx)
    if not in_trash and not any(e.parent == "computer://" for e in entries):          # (drives keep their own order)
        pinned = [e for e in entries if ctx.pins.contains(e)]
        menu.addSeparator()
        if len(pinned) < len(entries):
            _add(menu, "Pin to top", lambda: cmds.set_pinned(paths, True), ctx.icons.symbol("pin", force=True),
                 "edit.pin", ctx)
        if pinned:
            _add(menu, "Unpin", lambda: cmds.set_pinned([e.path for e in pinned], False),
                 ctx.icons.symbol("unpin", force=True))
        if not read_only:
            _tags_menu(menu, ctx, paths)
    if in_trash and tab.path == TRASH:
        menu.addSeparator()
        _add(menu, "Delete permanently", lambda: cmds.delete(paths), a("edit.delete").icon(), "edit.trash", ctx)
    if in_archive:
        menu.addSeparator()
        if single:
            _add(menu, "Rename", lambda: cmds.rename(tab, single), a("edit.rename").icon(), "edit.rename", ctx)
        _add(menu, "Delete from the archive", lambda: cmds.delete(paths), a("edit.delete").icon(), "edit.trash", ctx)
    if read_only:
        menu.addSeparator()
        _add(menu, "Properties", lambda: cmds.properties(entries), a("file.properties").icon(), "file.properties", ctx)
        return menu
    menu.addSeparator()
    if single:
        _add(menu, "Rename", lambda: cmds.rename(tab, single), a("edit.rename").icon(), "edit.rename", ctx)
    else:
        _add(menu, f"Bulk rename {len(entries)} items…", lambda: cmds.open_rename(paths), a("tools.rename").icon(),
             "tools.rename", ctx)
    if local:
        _add(menu, "Move to trash", lambda: cmds.delete(paths), a("edit.trash").icon(), "edit.trash", ctx)
    _add(menu, "Delete permanently", lambda: cmds.delete(paths, permanent=True), a("edit.delete").icon(),
         "edit.delete", ctx)
    _cloud_items(menu, ctx, entries)
    if local and ops is not None:
        menu.addSeparator()
        name = ops.default_archive_name(outermost(paths)) + _quick_ext(ctx)
        _add(menu, f"Compress to “{_named(menu, name)}”", lambda: ops.quick_compress(paths), a("tools.compress").icon())
        _add(menu, "Compress…", lambda: cmds.compress_selected(paths))
    if not any(e.extra and e.extra.get("kind") for e in entries):
        verify = single is not None and not single.is_dir and is_list(single.name)
        _add(menu, "Verify the checksums in it" if verify else "Checksums…", lambda: cmds.open_checksums(paths),
             a("tools.checksums").icon())
    if local and single:
        _add(menu, "Show in system file manager", lambda: cmds.reveal_in_system(single.path))
    if dirs:
        menu.addSeparator()
        dir_paths = [d.path for d in dirs]
        _color_menu(menu, ctx, dir_paths)
        _category_menu(menu, ctx, dir_paths)
        _add(menu, "Search in " + ("this folder…" if single else "these folders…"),
             lambda: cmds.open_search(dir_paths), a("edit.search").icon())
        if single and local:
            _add(menu, "Analyse disk usage", lambda: cmds.open_disk_usage(single.path), a("tools.usage").icon())
        if local:
            _add(menu, "Find duplicates" + (" in these folders" if not single else ""),
                 lambda: cmds.open_duplicates(dir_paths), a("tools.duplicates").icon())
        if 2 <= len(dir_paths) <= MOST and len(dirs) == len(entries):
            _add(menu, "Synchronise these folders", lambda: cmds.open_sync(dir_paths), a("tools.sync").icon())
        elif single:
            _add(menu, "Synchronise this folder…", lambda: cmds.open_sync(dir_paths), a("tools.sync").icon())
    menu.addSeparator()
    _add(menu, "Properties", lambda: cmds.properties(entries), a("file.properties").icon(), "file.properties", ctx)
    return menu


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
    if folder and getattr(ctx.vfs.resolve(folder), "read_only", False):      # inside an archive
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
        if ctx.vfs.resolve(folder).is_local:
            _add(menu, "Open terminal here", lambda: cmds.open_external_terminal(folder),
                 a("tools.terminal_external").icon())
        _category_menu(menu, ctx, [folder], "Add this folder to sidebar")
        _add(menu, "Search in this folder…", lambda: cmds.open_search([folder]), a("edit.search").icon(),
             "edit.search", ctx)
        _add(menu, "Bulk rename in this folder…", lambda: cmds.open_rename([]), a("tools.rename").icon())
        if ctx.vfs.resolve(folder).is_local:
            _add(menu, "Analyse disk usage of this folder", lambda: cmds.open_disk_usage(folder),
                 a("tools.usage").icon())
            _add(menu, "Find duplicates in this folder", lambda: cmds.open_duplicates([folder]),
                 a("tools.duplicates").icon())
        _add(menu, "Properties", lambda: cmds.properties_of_path(folder), a("file.properties").icon())
    ctx.actions.sync_checks()
    return menu
