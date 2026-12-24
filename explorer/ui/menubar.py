"""
The window's menu bar, described as data. Items are action ids (see
actions.py), "-" for a separator, (label, [items]) for a sub-menu, or a
"prefix.*" pattern meaning "every action whose id starts with prefix.", or
"@themes": System, the themes grouped into Dark / Light sub-menus, and Browse, or
"@send_to": the tools that can do something with what is selected (send_to.py).

Check marks are refreshed every time a menu opens.
"""
from __future__ import annotations

from PySide6.QtWidgets import QMenu, QMenuBar

from . import send_to

MENUS = [
    ("&File", ["tab.new", "tab.duplicate", "tab.reopen", "tab.close", "-", "file.new_folder", "file.new_file", "file.new_pod",
               "-", "file.extract", "tools.compress", ("Send to", "@send_to"), "-", "net.new", "net.map_drive", "-", "file.properties", "file.permissions", "-", "app.quit"]),
    ("&Edit", ["edit.cut", "edit.copy", "edit.paste", "edit.duplicate", "edit.copy_path", "edit.pin", "-", "edit.rename", "edit.trash",
               "edit.delete", "edit.empty_trash", "-", "edit.select_all", "edit.invert", "-", "edit.filter", "edit.search", "-",
               "edit.copy_other", "edit.move_other"]),
    ("&View", ["view.icons", "view.list", "view.details", "view.tree", "view.columns", "-", "view.zoom_in", "view.zoom_out",
               "view.zoom_reset", "-", "view.hidden", "view.changes_only",
               ("Sort by", ["sort.name", "sort.size", "sort.type", "sort.modified", "-", "view.sort_desc",
                            "view.folders_first"]),
               ("Group by", ["group.*", "-", "groups.fold", "groups.unfold"]),
               ("Theme", "@themes"),
               "-", "window.sidebar", "view.drive_usage", "window.terminal", "window.info", "window.split",
               ("Panels", ["window.split_right", "window.split_down", "window.close_panel", "-", "layout.*"]),
               "window.menubar", "window.toolbar",
               "toolbar.customize", "window.statusbar",
               "window.fullscreen", "-", "view.refresh"]),
    ("&Go", ["go.back", "go.forward", "go.up", "go.home", "go.computer", "go.trash", "go.location", "-",
             "tab.next", "tab.prev", "tab.to_other", "panel.switch"]),
    ("&Tools", ["edit.search", "tools.rename", "tools.transfers", "tools.history", "tools.activity", "tools.usage",
                "tools.duplicates", "tools.sync", "tools.checksums", "tools.pods",
                "tools.update_index", "-", "tools.terminal_external", "-",
                "net.new", "net.map_drive", "net.logins", "-", "tools.preferences"]),
    ("&Help", ["help.shortcuts", "help.about"]),
]


def _theme_items():
    from .themes import grouped
    items = ["theme.system", "-"]
    for group, keys in grouped():
        items.append((f"{group} themes", [f"theme.{k}" for k in keys]))
    return items + ["-", "view.themes"]


def _fill(menu: QMenu, items, ctx) -> None:
    registry = ctx.actions
    if items == "@send_to":
        menu.setIcon(ctx.icons.symbol("send"))
        menu.aboutToShow.connect(lambda: _send_to(menu, ctx))
        return
    if items == "@themes":
        items = _theme_items()
    if isinstance(items, str) and items.endswith(".*"):
        prefix = items[:-1]
        items = [a.id for a in registry.all() if a.id.startswith(prefix)]
    for item in items:
        if isinstance(item, str) and item.endswith(".*"):       # every action with that prefix, here
            _fill(menu, item, ctx)
        elif item == "-":
            menu.addSeparator()
        elif isinstance(item, tuple):
            label, sub_items = item
            _fill(menu.addMenu(label), sub_items, ctx)
        else:
            qa = registry.qaction(item)
            if qa is not None:
                menu.addAction(qa)


def _send_to(menu: QMenu, ctx) -> None:
    menu.clear()
    tab = ctx.commands.tab_in_use()
    send_to.fill(menu, ctx, send_to.Picked(ctx, tab.selected_entries() if tab is not None else []))


def build_menubar(window, ctx) -> QMenuBar:
    bar = window.menuBar()
    bar.clear()
    for title, items in MENUS:
        menu = bar.addMenu(title)
        _fill(menu, items, ctx)
        menu.aboutToShow.connect(ctx.actions.sync_checks)
    return bar
