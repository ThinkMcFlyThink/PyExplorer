"""
Commands - every user-level operation, in one place.

Menus, keyboard shortcuts, toolbar buttons, context menus and drag & drop
all end up calling a method here. Most methods work on the ACTIVE tab
unless told otherwise. Commands never draw anything themselves - they call
services (file operations, search...) and publish events; widgets react.

If you want to add a feature, this is usually the file to start in.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QColorDialog

from . import APP_NAME, APP_VERSION
from .core.changes import RENAME
from .core.events import Topics
from .core.fileinfo import FileEntry
from .core.formatting import plural, reason
from .core.paths import folder_of, is_inside, outermost
from .core.platform_info import IS_WINDOWS, home
from .core.settings import DEFAULTS
from .services import platform_ops
from .services.devices import DEVICE_PREFIX, is_unmounted_device
from .services.drop_rules import DropRules
from .services.trash import has_trash
from .vfs.archive import is_archive_path
from .vfs.tagged import is_tag_path, name_in as tag_name, uri_of as tag_uri
from .vfs.trash import ROOT as TRASH, id_of, is_trash_path
from .services.sync.model import MOST
from .ui import dialogs, mouse, system_clipboard
from .ui.context_menu import build_background_menu, build_item_menu
from .ui.utility.hosted import PanelWindow
from .ui.utility.window import SINGLE, UtilityWindow
from .ui.views.registry import view_class


class Commands:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        # Transfers whose items are selected where they arrive, once they have: id -> the tabs
        # showing the destination, with what was selected in each when it started.
        self._select_on_arrival: Dict[str, list] = {}
        self._take_out: Dict[str, List[str]] = {}      # moved out of an archive: transfer -> what goes from it
        ctx.bus.subscribe(Topics.TRANSFERS_CHANGED, self._on_transfer_event)
        self._sent_to = ""                              # the folder files were last sent to (transfer_to_a_folder)

    # ======================================================================
    # Helpers
    # ======================================================================
    @property
    def area(self):
        return self.ctx.main.panel_area

    def active_tab(self):
        main = self.ctx.main
        if main is None or self.area.active_panel is None:
            return None
        return self.area.active_panel.active_tab

    def tab_in_use(self):
        """The tab the user works in: the tool in the active window, if it has one of its own, else the active tab."""
        window = QApplication.activeWindow()
        tool = window.tab if isinstance(window, UtilityWindow) else None
        return tool if tool is not None else self.active_tab()

    def all_tabs(self):
        """Every tab: in the panels, and utilities open in windows of their own."""
        for panel in self.area.panels:
            yield from panel.tabs
        if self.ctx.utilities is not None:
            yield from self.ctx.utilities.tabs()

    def folder_tabs(self):
        """Those that show a folder."""
        return [tab for tab in self.all_tabs() if not tab.is_utility]

    def _select_in(self, tab, paths: List[str]) -> None:
        """Once something has been made or renamed there. (The tab may be closed by then.)"""
        if tab in self.all_tabs():
            tab.select_when_listed(paths)

    def focus_in_files(self) -> bool:
        """Is the keyboard focus in the file panels, or in a tool's own window (not the sidebar/terminal)?"""
        focus = QApplication.focusWidget()
        if focus is None or focus is self.ctx.main or self.area.isAncestorOf(focus):
            return True
        tab = self.tab_in_use()
        return tab is not None and tab.isAncestorOf(focus)

    def _selection(self) -> List[FileEntry]:
        tab = self.tab_in_use()
        return tab.selected_entries() if tab else []

    def _selected_paths(self, paths: Optional[Iterable[str]] = None) -> List[str]:
        return list(paths) if paths is not None else [e.path for e in self._selection()]

    def _selected_items(self, paths: Optional[Iterable[str]] = None) -> List[str]:
        """The selection for copying, moving, deleting...: a folder stands for what is in it, so
        items inside a selected folder (a Tree view's open folder) aren't in the list again."""
        return outermost(self._selected_paths(paths))

    def _writable(self, path: Optional[str]) -> bool:
        """False (with a message in the status bar) inside an archive or another read-only place."""
        from .ui.archive_ops import writable_or_explain
        return writable_or_explain(self.ctx, path)

    def _changeable(self, path: Optional[str]) -> bool:
        """_writable, or in an archive that can be changed (ui/archive_ops.py): the callers know what to do there."""
        if path and is_archive_path(path):
            return self.ctx.archive_ops.can_change(path, explain=True)
        return self._writable(path)

    def _read_only(self, path: str) -> bool:
        try:
            return self.ctx.vfs.resolve(path).read_only
        except OSError:
            return False

    def status(self, text: str, level: str = "info") -> None:
        self.ctx.bus.publish(Topics.STATUS_MESSAGE, text=text, level=level)

    def _window(self):
        """What a question goes on top of: the window the user works in. (For the UI thread.)"""
        window = QApplication.activeWindow()
        return window if isinstance(window, (UtilityWindow, PanelWindow)) else self.ctx.main

    # ======================================================================
    # Tabs, panels, window
    # ======================================================================
    def new_tab(self, path: Optional[str] = None) -> None:
        if path and (is_unmounted_device(path) or self.offline_drive(path) is not None):   # mount, then open
            self.open_unmounted(path, new_tab=True)
            return
        if self.area.active_panel:
            tab = self.area.active_panel.open_tab(path, activate=True)
            tab.focus_view()

    def close_tab(self) -> None:
        tab = self.active_tab()
        if tab:
            tab.panel.close_tab(tab)

    def reopen_closed_tab(self) -> None:
        if self.ctx.closed_tabs and self.area.active_panel:
            self.area.active_panel.open_tab(state=self.ctx.closed_tabs.pop(), activate=True)

    def duplicate_tab(self) -> None:
        tab = self.active_tab()
        if tab and tab.KIND not in SINGLE:
            tab.panel.open_tab(state=tab.get_state(), activate=True)

    def next_tab(self, delta: int) -> None:
        if self.area.active_panel:
            self.area.active_panel.cycle_tab(delta)

    def move_tab_to_other_panel(self, tab=None) -> None:
        tab = tab or self.active_tab()
        if tab is None:
            return
        if not self.area.is_split:
            if tab is not self.active_tab():
                tab.panel.activate(tab.panel.tab_widget.indexOf(tab))
            self.area.split()           # splitting moves the current tab to the right
        else:
            tab.panel.move_tab_to_panel(tab, self.area.other_panel(tab.panel))
        self.ctx.actions.sync_checks()

    def toggle_split(self) -> None:
        self.area.toggle_split()
        self.ctx.actions.sync_checks()

    def split_panel(self, direction: str = "right") -> None:
        """Ctrl+Shift+E / Ctrl+Shift+O: cut the current panel in two, side by side or one above the other."""
        self.area.split_panel(self.area.active_panel, direction)
        self.ctx.actions.sync_checks()

    def close_panel(self) -> None:
        """Ctrl+Shift+W: close the current panel (its tabs move to the panel used before it)."""
        if not self.area.is_split:
            self.status("This is the only panel")
            return
        self.area.close_panel(self.area.active_panel)
        self.ctx.actions.sync_checks()

    def set_panel_layout(self, name: str) -> None:
        self.area.set_layout(name)
        self.ctx.actions.sync_checks()

    def focus_other_panel(self) -> None:
        other = self.area.next_panel()
        if other and other.active_tab:
            other.set_active_panel(force_event=True)
            other.active_tab.focus_view()

    def open_in_other_panel(self, path: str) -> None:
        if not self.area.is_split:
            self.area.split()
        other = self.area.other_panel()
        if other:
            other.open_tab(path, activate=True)

    def toggle_terminal(self) -> None:
        self.ctx.main.set_terminal_visible(not self.ctx.main.terminal_visible)

    def toggle_info(self) -> None:
        self.ctx.main.set_info_visible(not self.ctx.main.info_visible)

    def toggle_sidebar(self) -> None:
        self.ctx.main.set_sidebar_visible(not self.ctx.main.sidebar_visible)

    def toggle_toolbar(self) -> None:
        self.ctx.settings.set("appearance.show_toolbar", not self.ctx.settings.get("appearance.show_toolbar", True))
        self.apply_chrome()

    def toggle_menubar(self) -> None:
        on = not self.ctx.settings.get("appearance.show_menubar", True)
        self.ctx.settings.set("appearance.show_menubar", on)
        self.apply_chrome()
        if not on:
            keys = self.ctx.actions.qaction("window.menubar").shortcut().toString()
            self.status(f"The menu bar is hidden: {keys} brings it back" if keys else
                        "The menu bar is hidden: Settings → Window → Layout brings it back")

    def toggle_statusbar(self) -> None:
        self.ctx.settings.set("appearance.show_statusbar",
                              not self.ctx.settings.get("appearance.show_statusbar", True))
        self.apply_chrome()

    def toggle_fullscreen(self) -> None:
        main = self.ctx.main
        main.showNormal() if main.isFullScreen() else main.showFullScreen()

    def quit(self) -> None:
        self.ctx.main.close()

    # ======================================================================
    # Navigation
    # ======================================================================
    def _tab_call(self, method: str, *args) -> None:
        tab = self.active_tab()
        if tab:
            getattr(tab, method)(*args)

    def go_back(self) -> None:
        self._tab_call("go_back")

    def go_forward(self) -> None:
        self._tab_call("go_forward")

    def go_up(self) -> None:
        self._tab_call("go_up")

    def start_folder(self) -> str:
        """Where Home goes, and what is shown when there is nothing else to show (Settings -> Window -> Tabs)."""
        chosen = str(self.ctx.settings.get("behaviour.start_folder", "") or "").strip()
        if not chosen:
            return home()
        try:
            path = self.ctx.vfs.from_user_input(chosen)
            return self.ctx.vfs.resolve(path).normalize(path)
        except OSError:                                  # (an address that is none)
            return home()

    def go_home(self) -> None:
        self._tab_call("navigate", self.start_folder())

    def go_computer(self) -> None:
        self._tab_call("navigate", "computer://")

    def open_trash(self) -> None:
        self.open_location(TRASH)

    def refresh(self) -> None:
        tab = self.tab_in_use()
        if tab:
            if tab.current_folder:
                self.ctx.search.folder_changed(tab.current_folder)   # keep the search index current
            tab.refresh(soft=True)

    def edit_location(self) -> None:
        tab = self.active_tab()
        if tab and not tab.is_utility:
            tab.breadcrumb.start_edit()

    # ======================================================================
    # Utility tabs (ui/utility/)
    # ======================================================================
    def _utility_here(self, kind: str):
        """The current tab if it is already this utility."""
        tab = self.active_tab()
        return tab if tab and tab.KIND == kind else None

    def open_search(self, locations: Optional[List[str]] = None, name: str = "") -> None:
        """Ctrl+F: the Search tab, set to search the current folder (or focus the
        Search tab if that is the current tab already)."""
        tab = self._utility_here("search")
        if tab is not None and locations is None:
            tab.focus_query()
            return
        current = self.active_tab()
        whole = False
        if locations is None:
            folder = current.current_folder if current else None
            if current is not None and current.path.startswith("computer://"):
                whole = True                     # searching from "Computer": everything
            locations = [folder] if folder else []
        spec = {"locations": locations, "whole_computer": whole or not locations, "name": name}
        self.area.active_panel.open_utility("search", {"spec": spec})

    def open_rename(self, paths: Optional[List[str]] = None) -> None:
        """Ctrl+F2: the Rename tab for the current folder - or for exactly the
        selected items, when several are selected or they are in other folders."""
        tab = self._utility_here("rename")
        if tab is not None and paths is None:
            tab.focus_view()
            return
        current = self.tab_in_use()
        paths = self._selected_paths(paths)
        folder = current.current_folder if current else None
        target = paths[0] if paths else folder
        if target and not self._writable(target):
            return
        if len(paths) > 1 or paths and self.ctx.vfs.resolve(paths[0]).parent(paths[0]) != folder:
            state = {"files": paths}
        elif folder:
            state = {"folder": folder, "checked": paths}
        else:
            self.status("Select some files to rename, or open a folder first")
            return
        self.area.active_panel.open_utility("rename", state)

    # ======================================================================
    # Drives that aren't mounted (Linux): mount / unmount / eject
    # ======================================================================
    def device(self, path: str):
        """The drive / mount at ``path`` (services/devices.Device), or None."""
        return next((d for d in self.ctx.devices.devices if d.path == path), None) if self.ctx.devices else None

    def is_network_location(self, path: str) -> bool:
        """True for a place on another computer: an sftp:// / smb:// / ftp:// address, a
        Windows UNC path (\\\\server\\share), or a folder inside a mounted network share
        (SMB, NFS, SSHFS, a mapped network drive...). Cloud folders are not counted."""
        if not path or path.startswith(("computer://", "device://")):
            return False
        if self.ctx.vfs.is_remote(path) or path.startswith("\\\\") or (IS_WINDOWS and path.startswith("//")):
            return True
        devices = self.ctx.devices.devices if self.ctx.devices else []
        return any(d.section == "network" and d.mounted and d.path and is_inside(path, d.path) for d in devices)

    def drive_actions(self, path: str) -> list:
        """[(label, callback, icon)] for a disk / partition / USB stick: Mount, or Unmount / Eject;
        for a Windows network drive: Connect, Edit and Remove.
        ``icon`` is a QIcon or None."""
        dev = self.device(path)
        if dev is not None and dev.net_drive is not None:      # Windows: a drive letter for a shared folder
            connect = [] if dev.mounted else [("Connect", lambda: self.open_location(path, False), None)]
            return connect + [("Edit network drive…", lambda: self.edit_network_drive(path), None),
                              ("Remove network drive…", lambda: self.remove_network_drive(path),
                               self.ctx.icons.symbol("eject", "media-eject"))]
        if dev is None or not dev.source.startswith("/dev/"):
            return []
        if not dev.mounted:
            return [("Mount", lambda: self.open_location(path, False), None)]
        if not dev.can_unmount:
            return []
        eject = self.ctx.icons.symbol("eject", "media-eject")
        actions = [("Unmount", lambda: self.unmount_device(path), eject)]
        if dev.removable:
            actions.append(("Eject (safe to remove)", lambda: self.unmount_device(path, eject=True), eject))
        return actions

    def eject_button_action(self, path: str) -> Tuple[str, bool]:
        """What a drive row's eject button does: ("Eject (safe to remove)", True) for USB
        drives and discs, ("Unmount", False) for internal disks."""
        dev = self.device(path)
        removable = bool(dev and dev.removable)
        return ("Eject (safe to remove)" if removable else "Unmount"), removable

    def press_eject_button(self, path: str) -> None:
        _, eject = self.eject_button_action(path)
        self.unmount_device(path, eject=eject)

    def open_unmounted(self, path: str, tab=None, new_tab: bool = False) -> None:
        """Mount a drive (UDisks2 - the desktop may ask for a password), then open it.
        A Windows network drive that isn't connected: connect it, then open it."""
        offline = self.offline_drive(path)
        if offline is not None:
            self._connect_then_open(offline, path, None if new_tab else (tab or self.active_tab()))
            return
        from .services import block_devices
        device = path[len(DEVICE_PREFIX):]
        dev = self.device(path)
        label = dev.label if dev else device
        target = None if new_tab else (tab or self.active_tab())
        if target is not None and target.is_utility:
            target = None                                  # (utility tabs can't show a folder)
        self.status(f"Mounting {label}…")

        def done(point: str) -> None:
            self.ctx.devices.refresh_now()
            self.status(f"Mounted {label} at {point}")
            alive = target is not None and target in self.all_tabs()
            if alive:
                target.navigate(point)
                target.focus_view()
            else:
                self.new_tab(point)

        def failed(exc: BaseException) -> None:
            self.status(f"Could not mount {label}: {exc}", "error")
            dialogs.show_errors(self._window(), "Could not mount the drive", [f"{label} ({device}): {exc}"])
        self.ctx.runner.submit(block_devices.mount, device, pool="io", on_done=done, on_error=failed)

    def unmount_device(self, path: str, eject: bool = False) -> None:
        """Unmount a mounted drive (and with ``eject``, power it off so it can be unplugged)."""
        from .services import block_devices
        dev = self.device(path)
        if dev is None or not dev.source.startswith("/dev/"):
            self.status("This drive can't be unmounted from here", "error")
            return
        self._leave_drive(dev.path)
        self.status(f"{'Ejecting' if eject else 'Unmounting'} {dev.label}…")

        def work() -> None:
            block_devices.unmount(dev.source)
            if eject:
                disk = block_devices.disk_of(dev.source) or dev.source
                try:
                    block_devices.power_off(disk)
                except OSError:
                    pass                                   # unmounted is what matters; some disks can't power off

        def done(_=None) -> None:
            self.ctx.devices.refresh_now()
            self.status(f"{dev.label} can be removed safely" if eject else f"Unmounted {dev.label}")

        def failed(exc: BaseException) -> None:
            text = str(exc)
            if "busy" in text.lower():
                text += " - close any program (or terminal) that is using it, then try again"
            self.status(f"Could not unmount {dev.label}: {text}", "error")
            dialogs.show_errors(self._window(), "Could not unmount the drive", [f"{dev.label}: {text}"])
        self.ctx.runner.submit(work, pool="io", on_done=done, on_error=failed)

    # ======================================================================
    # Windows network drives (services/network_drives.py): add, edit, remove, connect
    # ======================================================================
    def offline_drive(self, path: str):
        """The network drive ``path`` is on, if Windows remembers it but isn't connected to it."""
        for dev in (self.ctx.devices.devices if self.ctx.devices else []):
            if dev.net_drive is not None and not dev.mounted and is_inside(path, dev.path):
                return dev
        return None

    def map_network_drive(self) -> None:
        """A drive letter for a shared folder, as Explorer's "Map network drive"."""
        from .services import network_drives
        from .ui.network_drive_dialog import NetworkDriveDialog

        def submit(drive, password, save, done, failed) -> None:
            self.ctx.runner.submit(network_drives.add, drive, password, save, pool="io", on_done=done, on_error=failed)
        drive = NetworkDriveDialog(self._window(), network_drives.letters_for(), submit).run()
        if drive is not None:
            self.ctx.devices.refresh_now()
            self.status(f"Connected {drive.label}")
            self.open_location(drive.root, new_tab=True)

    def edit_network_drive(self, path: str) -> None:
        """Another letter, folder or login for a network drive."""
        from .services import network_drives
        from .ui.network_drive_dialog import NetworkDriveDialog
        dev = self.device(path)
        if dev is None or dev.net_drive is None:
            return
        old = dev.net_drive

        def submit(drive, password, save, done, failed, force=False) -> None:
            def problem(exc: BaseException) -> None:
                if getattr(exc, "in_use", False) and not force and self._confirm_in_use(old):
                    submit(drive, password, save, done, failed, force=True)
                else:
                    failed(exc)
            self._leave_drive(old.root)
            self.ctx.runner.submit(network_drives.edit, old, drive, password, save, force, pool="io", on_done=done,
                                   on_error=problem)
        drive = NetworkDriveDialog(self._window(), network_drives.letters_for(old), submit, old).run()
        self.ctx.devices.refresh_now()                      # (also after a failure: it may be disconnected now)
        if drive is not None:
            self.status(f"Connected {drive.label}")

    def remove_network_drive(self, path: str) -> None:
        dev = self.device(path)
        if dev is None or dev.net_drive is None:
            return
        drive = dev.net_drive
        if dialogs.confirm(self._window(), "Remove network drive",
                           f"Remove {drive.letter} from this computer?\n\nIt is only disconnected: the files in "
                           f"{drive.remote} stay on the server.", "Remove"):
            self._remove_drive(drive)

    def _remove_drive(self, drive, force: bool = False) -> None:
        from .services import network_drives

        def done(_=None) -> None:
            self.ctx.devices.refresh_now()
            self.status(f"Removed {drive.label}")

        def failed(exc: BaseException) -> None:
            if getattr(exc, "in_use", False) and not force:
                if self._confirm_in_use(drive):
                    self._remove_drive(drive, force=True)
                return
            self.status(f"Could not remove {drive.letter} {exc}", "error")
            dialogs.show_errors(self._window(), "Could not remove the network drive", [f"{drive.label}: {exc}"])
        self._leave_drive(drive.root)
        self.ctx.runner.submit(network_drives.remove, drive, force, pool="io", on_done=done, on_error=failed)

    def _confirm_in_use(self, drive) -> bool:
        return dialogs.confirm(self._window(), "The drive is in use",
                               f"A program has files open on {drive.letter}. Disconnect it anyway?\n\n"
                               "Changes that aren't saved there yet can be lost.", "Disconnect anyway", danger=True)

    def _leave_drive(self, root: str) -> None:
        """Our own tabs mustn't keep a drive busy while it is unmounted or disconnected."""
        for tab in self.folder_tabs():
            if is_inside(tab.path, root):
                tab.navigate("computer://")

    def _connect_then_open(self, dev, path: str, tab, login=None) -> None:
        """``login``: (user, password, remember), once Windows' own attempt was refused."""
        from .services import network_drives
        drive = dev.net_drive
        if tab is not None and tab.is_utility:
            tab = None
        self.status(f"Connecting {drive.label}…")

        def done(_drive) -> None:
            dev.mounted = True                             # (the next look at the drives says so too)
            self.ctx.devices.refresh_now()
            self.status(f"Connected {drive.label}")
            if tab is not None and tab in self.all_tabs():
                tab.navigate(path)
                tab.focus_view()
            else:
                self.new_tab(path)

        def failed(exc: BaseException) -> None:
            self.status(f"Could not connect {drive.label}: {exc}", "error")
            if getattr(exc, "login", False):
                answer = dialogs.ask_login(self._window(), "Log in", f"{exc}.\n\nLog in to {drive.server}:",
                                           login[0] if login else drive.user, "Windows Credential Manager")
                if answer:
                    self._connect_then_open(dev, path, tab, answer)
                return
            dialogs.show_errors(self._window(), "Could not connect the network drive", [f"{drive.label}: {exc}"])
        self.ctx.runner.submit(network_drives.connect, drive, *(login or ()), pool="io", on_done=done, on_error=failed)

    def start_transfer(self, paths: List[str], dest: str, move: bool) -> None:
        """Every copy/move (paste, drop, to the other panel), with the transfer window.
        Into a Pod: links to the originals instead (they stay where they are). Moving something out of
        the trash is restoring it, to another folder than it was in."""
        paths = outermost(paths)                    # (also what other apps put on the clipboard, or drop)
        if move and any(is_trash_path(p) for p in paths):
            self.restore_from_trash([p for p in paths if is_trash_path(p)], dest)
            paths = [p for p in paths if not is_trash_path(p)]
            if not paths:
                return
        if is_archive_path(dest):                   # into an archive: all of it in one go
            self.ctx.archive_ops.add(paths, dest, move)
            return
        if move and any(is_archive_path(p) for p in paths):      # ...and out of one: gone from it once it has arrived
            inside = [p for p in paths if is_archive_path(p)]
            transfer = self.ctx.transfers.start(inside, dest, False)
            self._take_out[transfer.id] = inside
            paths = [p for p in paths if p not in inside]
            if not paths:
                return
        if self.ctx.pods is not None and self.ctx.pods.is_pod(dest):
            self.add_to_pod(dest, paths)
            return
        watching = self._tabs_showing(dest)         # pasted / dropped here: selected once they arrive
        transfer = self.ctx.transfers.start(paths, dest, move)
        if watching:
            self._select_on_arrival[transfer.id] = watching

    def _tabs_showing(self, folder: str) -> list:
        """[(tab, what is selected in it)] for every folder tab showing ``folder`` (a Tree view: also
        as an open folder in it)."""
        return [(tab, frozenset(e.path for e in tab.selected_entries())) for tab in self.folder_tabs() if tab.shows_folder(folder)]

    def _on_transfer_event(self, event: str = "", transfer=None, **_) -> None:
        if event != "finished" or transfer is None:
            return
        inside = self._take_out.pop(transfer.id, None)
        if inside and transfer.ok:
            self.ctx.archive_ops.remove(inside, ask=False)
        watching = self._select_on_arrival.pop(transfer.id, None)
        if watching:
            from .core.transfer_model import SKIPPED
            # The items themselves (not what is inside them), under the names they got
            # ("name (2)" when the name was taken); not those skipped.
            arrived = [f.dst for f in transfer.files if f.dst and "/" not in f.rel and f.state != SKIPPED]
            self._select_arrived(watching, transfer.dest, arrived)

    def _select_arrived(self, watching: list, dest: str, arrived) -> None:
        """Select the items that just arrived in ``dest``, in the tabs that still show it - unless
        something else was selected there meanwhile (that choice is the user's)."""
        from shiboken6 import isValid
        arrived = list(dict.fromkeys(p for p in arrived or [] if p))
        if not arrived:
            return
        for tab, before in watching:
            if not isValid(tab) or tab.view is None or not tab.shows_folder(dest):
                continue
            if frozenset(e.path for e in tab.selected_entries()) != before:
                continue
            tab.select_when_listed(arrived)

    # ======================================================================
    # Pods (core/pods.py): folders of links
    # ======================================================================
    def new_pod(self, tab=None) -> None:
        tab = tab or self.active_tab()
        folder = tab.current_folder if tab else None
        if not folder or not self._writable(folder):
            return
        if not self.ctx.vfs.resolve(folder).is_local:
            self.status("Pods can be made on this computer's drives only", "error")
            return
        name = dialogs.ask_string(self._window(), "New Pod", "A Pod holds links to files and folders that stay "
                                  "where they are.\n\nName:", "New pod")
        path = self._make_pod(folder, name or "", tab)
        if path:
            self.status(f"Pod “{name.strip()}” made: copy or drop files and folders into it to link them")

    def open_pods(self, show: str = "") -> None:
        """Tools → Pods…: every Pod there is, as cards. ``show``: with what is in this one at the side."""
        self._open_the_one("pods", {"show": show} if show else None)

    def pod_of(self, paths: List[str], show: bool = True) -> str:
        """Send to → New Pod…: one with links to these files (or an empty one), and opened. Its path, "" if there is none."""
        tab = self.active_tab()
        folder = tab.current_folder if tab else None
        if not folder or not self.ctx.vfs.resolve(folder).is_local or self._read_only(folder) or self.ctx.pods.is_pod(folder):
            folder = home()
        what = f"“{self.ctx.vfs.resolve(paths[0]).basename(paths[0])}”, which stays" if len(paths) == 1 else \
            f"these {len(paths):,} items, which stay" if paths else "files and folders that stay"
        answer = dialogs.ask_name_and_folder(self._window(), "New Pod", f"A Pod with links to {what} where "
                                             f"{'it is' if len(paths) == 1 else 'they are'}.", "New pod", folder)
        path = self._make_pod(answer[1], answer[0]) if answer else ""
        if path and paths:
            self.add_to_pod(path, paths, show=show)
        return path

    def _make_pod(self, folder: str, name: str, tab=None) -> str:
        """Its path, or "" if there is none (then why not is in the status bar). It is selected in ``tab``."""
        from .services.pod_links import create_pod
        if not name.strip():
            return ""
        try:
            path = create_pod(folder, name.strip())
        except OSError as exc:
            self.status(f"Cannot create the Pod: {reason(exc)}", "error")
            return ""
        self.ctx.pods.add(path)
        self.ctx.history.record("create", [{"src": None, "dst": path, "dir": True}], source="New Pod")
        self.ctx.bus.publish(Topics.FS_CHANGED, paths=[folder])
        if tab is not None:
            tab.select_when_listed([path])
        return path

    def add_to_pod(self, pod: str, paths: List[str], show: bool = False) -> None:
        """Links in the Pod to ``paths`` (pasted / dropped into it, sent to it): the originals don't move. ``show``:
        the Pod in a new tab, once they are there."""
        from .services.pod_links import add_to_pod

        def done(result) -> None:
            self.ctx.bus.publish(Topics.FS_CHANGED, paths=[pod])
            if result.made:
                self.ctx.history.record("create", [{"src": None, "dst": p, "dir": False} for p in result.made],
                                        source=f"Linked into the Pod {os.path.basename(pod)}")
                tab = self.active_tab()
                if tab is not None and tab.path == pod:
                    tab.select_when_listed(result.made)
            if show:
                self.new_tab(pod)
                self.ctx.main.raise_()
                self.ctx.main.activateWindow()
            text = f"Linked {plural(len(result.made), 'item')} into the Pod " \
                   f"(the originals stay where they are)"
            if result.errors:
                dialogs.show_errors(self._window(), "Some items couldn't be linked", result.errors)
                text += f" · {len(result.errors)} couldn't be"
            self.status(text, "error" if result.errors and not result.made else "info")

        self.ctx.runner.submit(lambda: add_to_pod(pod, list(paths)), pool="ops", on_done=done,
                               on_error=lambda exc: self.status(f"Cannot link into the Pod: {exc}", "error"))

    def delete_pods(self, pods: List[str]) -> None:
        """Delete Pods: their links go, the files and folders they link to stay."""
        from .services.pod_links import remove_pod
        what = f"the Pod “{os.path.basename(pods[0])}”" if len(pods) == 1 else f"{len(pods)} Pods"
        if not dialogs.confirm(self._window(), "Delete Pod", f"Delete {what}?\n\nOnly the links in it are removed: "
                               "the files and folders they lead to stay where they are.", "Delete Pod"):
            return
        kept, errors = [], []
        for pod in pods:
            try:
                result = remove_pod(pod)
            except OSError as exc:
                errors.append(f"{pod}: {reason(exc)}")
                continue
            kept += result.kept
            errors += result.errors
            if not result.kept and not result.errors:
                self.ctx.pods.forget(pod)
        self.ctx.bus.publish(Topics.FS_CHANGED, paths=sorted({os.path.dirname(p) for p in pods} | set(pods)))
        if errors:
            dialogs.show_errors(self._window(), "Some links couldn't be removed", errors)
        elif kept:
            self.status(f"The links are gone; {len(kept)} item(s) saved straight into the Pod were kept, with it")
        else:
            self.status(f"Deleted {what} (the originals are untouched)")

    def show_original(self, path: str) -> None:
        """A link (e.g. in a Pod): open the folder of what it points to, with it selected."""
        from .vfs.local import link_target
        target = link_target(path) or os.path.realpath(path)
        if not os.path.isabs(target):
            target = os.path.normpath(os.path.join(os.path.dirname(path), target))
        tab = self.tab_in_use()
        folder = os.path.dirname(target.rstrip("/\\")) or target
        if tab is not None:
            tab.navigate(folder, select=[target])

    def open_transfers(self) -> None:
        """Ctrl+J: show the transfer window / tab (with the list of transfers so far)."""
        if self.ctx.transfer_ui is not None:
            self.ctx.transfer_ui.show(activate=True)

    def open_disk_usage(self, path: Optional[str] = None) -> None:
        """Disk usage: what takes up the space under a folder (the selected folder or drive,
        or the current folder) - a window of its own or a tab."""
        if path is None:
            dirs = [e for e in self._selection() if e.is_dir]
            tab = self.active_tab()
            path = dirs[0].path if len(dirs) == 1 else (tab.current_folder if tab else None)
        self.area.active_panel.open_utility("usage", {"path": path or home(), "scan": True})

    def open_duplicates(self, paths: Optional[List[str]] = None) -> None:
        """Duplicates: copies of folders (to merge into one) and duplicate files, in the selected
        folders (or the current folder) - a window of its own or a tab."""
        if paths is None:
            dirs = [e.path for e in self._selection() if e.is_dir]
            tab = self.active_tab()
            paths = dirs or ([tab.current_folder] if tab is not None and tab.current_folder else [])
        paths = [p for p in paths if p and self.ctx.vfs.resolve(p).is_local] or [home()]
        self.area.active_panel.open_utility("duplicates", {"places": paths, "scan": True})

    def open_checksums(self, paths: Optional[List[str]] = None) -> None:
        """Checksums: a list of them for the selected items (or the current folder) - or, for a file that is such a
        list, whether everything is still as it says."""
        from .services.checksums import is_list
        paths = self._selected_paths(paths)
        if not paths:
            tab = self.active_tab()
            paths = [tab.current_folder] if tab is not None and tab.current_folder else [home()]
        paths = [p for p in paths if not p.startswith(("computer://", "device://", "archive://", "merged://", "tag://"))]
        if not paths:
            self.status("Checksums can't be made of this", "error")
            return
        paths = self.ctx.pods.originals(paths)
        fs = self.ctx.vfs.resolve(paths[0])
        check = len(paths) == 1 and is_list(fs.basename(paths[0])) and not fs.is_dir(paths[0])
        self.area.active_panel.open_utility("checksums", {"list": paths[0], "scan": True} if check else {"paths": outermost(paths), "scan": True})

    def open_sync(self, paths: Optional[List[str]] = None, saved: str = "") -> None:
        """Sync: two or more folders side by side, and making them the same - the selected folders, or
        (one selected, or none) with the folders open in the panels. Opened again without any, it is as it was."""
        picked = list(paths) if paths is not None else [e.path for e in self._selection() if e.is_dir]
        if paths is None and not saved and len(picked) < 2 and (self._open_now("sync") is not None or self.ctx.sync_runs):
            running = self.ctx.sync_runs[-1:]                 # (one that goes on since it was closed: that one is shown)
            self._open_the_one("sync", {"folders": running[0].found.setup.folders} if running and self._open_now("sync") is None else None)
            return
        here = [p.active_tab.current_folder for p in self.area.panels if p.active_tab is not None and p.active_tab.current_folder]
        if len(picked) < 2:                               # the other one: what another panel shows
            others = [f for f in here if not any(is_inside(f, p) or is_inside(p, f) for p in picked)]
            picked = picked + others if picked else list(dict.fromkeys(here))
        picked = [p for p in picked if not p.startswith(("computer://", "archive://", "merged://", "trash://"))][:MOST]
        self._open_the_one("sync", {"saved": saved} if saved else {"folders": picked, "scan": paths is not None and len(picked) > 1})

    def compress_selected(self, paths: Optional[List[str]] = None) -> None:
        """The Compress window / tab with the selected items (or empty, to add some)."""
        paths = [p for p in self._selected_items(paths) if self.ctx.vfs.resolve(p).is_local]
        self.ctx.archive_ops.compress_dialog(paths)

    def extract_selected(self) -> None:
        """Extract… : the selected archive (or the selected items inside an archive)."""
        entries = self._selection()
        ops = self.ctx.archive_ops
        if entries and self._read_only(entries[0].path):
            ops.extract_selection(entries)
            return
        archive = next((e for e in entries if ops.is_archive(e)), None)
        if archive is not None:
            ops.extract_dialog(archive.path)
            return
        tab = self.active_tab()
        if tab is not None and tab.path.startswith("archive://"):
            ops.extract_dialog(self.ctx.vfs.archive.archive_file(tab.path))
        else:
            self.status("Select an archive (zip, 7z, tar…) to extract", "error")

    def _open_now(self, kind: str):
        """The utility of this kind that is open somewhere, in a tab or in a window."""
        return next((t for t in self.all_tabs() if t.KIND == kind), None)

    def _open_the_one(self, kind: str, state: Optional[dict] = None) -> None:
        """A utility there is only one of: if it is open somewhere, go to it (``state``: what to show in it)."""
        tab = self._open_now(kind)
        if tab is None:
            self.area.active_panel.open_utility(kind, state)
            return
        tab.panel.activate(tab.panel.tab_widget.indexOf(tab))
        if state:
            tab.restore(state)

    def open_history(self) -> None:
        """Ctrl+H: what was done to files, and undoing it."""
        self._open_the_one("history")

    def open_activity(self) -> None:
        """Ctrl+Shift+J: every operation running, and the last ones that finished."""
        self._open_the_one("activity")

    def follow(self, kind: str, items: List[dict], renamed: Optional[List[dict]] = None) -> None:
        """What was done to files, as History records it: what PyExplorer knows of them goes along - their tags, and
        when they were ``renamed`` their pins, a folder's colour, and that it is a Pod."""
        if renamed is None:
            renamed = items if kind == "rename" else [it for it in items if it.get("act") == RENAME]
        pairs = [(it["src"], it["dst"]) for it in renamed]
        if pairs:
            for known in (self.ctx.folder_colors, self.ctx.pins, self.ctx.pods):
                known.renamed(pairs)
        self.ctx.tagging.follow(kind, items)

    def undo_history(self, record_ids: List[str], indexes: Optional[dict] = None,
                     on_done: Optional[Callable[[], None]] = None) -> None:
        """Undo History records, newest first, one after the other (a later change may
        depend on an earlier one: rename a->b then move b). ``indexes`` = {record id:
        [item indexes]} to undo only some items of a record."""
        history = self.ctx.history
        records = sorted((r for r in (history.get(i) for i in record_ids) if r is not None),
                         key=lambda r: r.time, reverse=True)
        queue = []
        for rec in records:
            wanted = set((indexes or {}).get(rec.id) or rec.pending())
            todo = [i for i in rec.pending() if i in wanted]
            if todo:
                queue.append((rec, todo))
        if not queue:
            self.status("Nothing here can be undone")
            if on_done:
                on_done()
            return
        totals = {"ok": 0, "failed": []}

        def next_one() -> None:
            if not queue:
                failed = totals["failed"]
                text = f"Undone {plural(totals['ok'], 'item')}"
                if failed:
                    text += f" - {len(failed)} could not be: " + "; ".join(failed[:3])
                self.status(text, "error" if failed else "info")
                if on_done:
                    on_done()
                return
            rec, todo = queue.pop(0)
            items = [rec.items[i] for i in todo]

            def finished(results: dict, rec=rec, todo=todo, items=items) -> None:
                ok = [todo[n] for n, err in results.items() if not err]
                history.mark_undone(rec.id, ok)
                back = [{"src": items[n]["dst"], "dst": items[n]["src"]} for n, err in results.items() if not err and
                        (rec.kind in ("rename", "move") or items[n].get("act") == RENAME)]
                self.follow("move" if rec.kind == "move" else "rename", back, renamed=back)
                totals["ok"] += len(ok)
                totals["failed"].extend(err for err in results.values() if err)
                next_one()
            self.ctx.fileops.undo(rec.kind, items, on_done=finished, when=rec.time, about=rec.about)
        next_one()

    def update_search_index(self) -> None:
        """Rebuild the search index of the current location (or the whole computer)."""
        tab = self.active_tab()
        self.ctx.search.refresh(tab.current_folder if tab else None)
        self.status("Updating the search index in the background…")

    def toggle_filter(self) -> None:
        self._tab_call("toggle_filter")

    def open_location(self, path: str, new_tab: bool = False) -> None:
        if is_unmounted_device(path) or self.offline_drive(path) is not None:
            self.open_unmounted(path, new_tab=new_tab)
            return
        tab = self.active_tab()
        if new_tab or tab is None:
            self.new_tab(path)
        else:
            tab.navigate(path)
            tab.focus_view()

    # ======================================================================
    # View settings (global for all tabs)
    # ======================================================================
    def set_view_mode(self, mode: str) -> None:
        self.ctx.settings.set("view.mode", mode)
        self.apply_view_mode()

    # -- "apply" hooks: make a setting that was just stored take effect now -----------
    # The Settings tab (ui/settings/) stores a value, then calls the hook its entry in
    # core/settings_schema.py names. Settings without a hook are read when needed, or
    # by whoever listens to SETTINGS_CHANGED.
    def apply_view_mode(self) -> None:
        self.ctx.bus.publish(Topics.VIEW_MODE_CHANGED, mode=self.ctx.settings.get("view.mode", "details"))
        self.ctx.actions.sync_checks()

    def apply_show_hidden(self) -> None:
        self.ctx.bus.publish(Topics.SHOW_HIDDEN_CHANGED, value=bool(self.ctx.settings.get("view.show_hidden")))
        self.ctx.actions.sync_checks()

    def apply_sort(self) -> None:
        self._publish_sort()

    def apply_theme(self) -> None:
        """Theme, fonts or icon style changed: redraw everything."""
        self._use_theme(self.ctx.settings.get("appearance.theme", "dark"))

    def pick_theme(self) -> None:
        self.set_theme(self.ctx.settings.get("appearance.theme", "dark"))

    def apply_system_theme(self) -> None:
        """Light by day, dark by night: the theme for what the system says now. (Switched off: the one in use stays.)"""
        theme = self.ctx.theme
        self._use_theme(theme.for_system() if theme.follows_system else self.ctx.settings.get("appearance.theme", "dark"))

    def apply_zoom(self) -> None:
        """An icon size was chosen in Settings: the views, and the zoom sliders."""
        for mode, level in (self.ctx.settings.get("view.zoom") or {}).items():
            self.ctx.bus.publish(Topics.ZOOM_CHANGED, mode=mode, level=int(level))

    def apply_mouse(self) -> None:
        mouse.apply(self.ctx.app, self.ctx.settings)

    def apply_titles(self) -> None:
        """What the tabs and the window say, and the outline round the active panel."""
        for panel in self.area.panels:
            panel.show_titles()
        self.ctx.main.show_title()

    def apply_sidebar(self) -> None:
        self.ctx.main.sidebar.apply_icon_size()

    def apply_docks(self) -> None:
        self.ctx.main.apply_docks()

    def apply_tabs(self) -> None:
        for panel in self.area.panels:
            panel.apply_tab_position()

    def apply_chrome(self) -> None:
        if self.ctx.main is not None:
            self.ctx.main.apply_chrome()

    def apply_all(self) -> None:
        """After importing or resetting settings: every hook once."""
        self.ctx.actions.apply_overrides()
        self.apply_system_theme()
        self.apply_view_mode()
        self.apply_zoom()
        self.apply_show_hidden()
        self.apply_sort()
        self.apply_group()
        self.apply_docks()
        self.apply_tabs()
        self.apply_titles()
        self.apply_sidebar()
        self.apply_mouse()
        self.apply_chrome()

    def set_zoom(self, level: int) -> None:
        mode = self.ctx.settings.get("view.mode", "details")
        level = max(0, min(len(view_class(mode).ZOOM_SIZES) - 1, int(level)))
        if level != self.ctx.settings.get(f"view.zoom.{mode}", 1):
            self.ctx.settings.set(f"view.zoom.{mode}", level)
            self.ctx.bus.publish(Topics.ZOOM_CHANGED, mode=mode, level=level)

    def zoom(self, delta: int) -> None:
        mode = self.ctx.settings.get("view.mode", "details")
        self.set_zoom(self.ctx.settings.get(f"view.zoom.{mode}", 1) + delta)

    def zoom_reset(self) -> None:
        mode = self.ctx.settings.get("view.mode", "details")
        self.set_zoom(DEFAULTS["view"]["zoom"].get(mode, 1))

    def toggle_drive_usage(self) -> None:
        s = self.ctx.settings
        s.set("appearance.drive_usage", not s.get("appearance.drive_usage", True))

    def toggle_hidden(self) -> None:
        self.ctx.settings.set("view.show_hidden", not self.ctx.settings.get("view.show_hidden", False))
        self.apply_show_hidden()

    def toggle_changes_only(self) -> None:
        """Git: only what changed since the last commit, or everything again."""
        tab = self.active_tab()
        if tab is None or tab.is_utility:
            return
        repo = self.ctx.git.repo_of(tab.path)
        if tab.changes_only or (repo is not None and not repo.problem):
            tab.set_changes_only(not tab.changes_only)
        else:
            self.status("Git had no answer for this folder" if repo is not None else "This folder isn't in a Git repository")
        self.ctx.actions.sync_checks()

    def _publish_sort(self) -> None:
        s = self.ctx.settings
        self.ctx.bus.publish(Topics.SORT_CHANGED, key=s.get("view.sort_key"), reverse=s.get("view.sort_reverse"),
                             folders_first=s.get("view.folders_first"))
        self.ctx.actions.sync_checks()

    def set_group(self, by: str) -> None:
        """View → Group by (core/grouping.py)."""
        self.ctx.settings.set("view.group_by", by)
        self.apply_group()

    def apply_group(self) -> None:
        self.ctx.bus.publish(Topics.GROUP_CHANGED)
        self.ctx.actions.sync_checks()

    def fold_groups(self, folded: bool) -> None:
        tab = self.active_tab()
        if tab is not None:
            tab.fold_groups(tab.group_titles() if folded else ())

    def set_sort(self, key: str, toggle: bool = True) -> None:
        s = self.ctx.settings
        if toggle and s.get("view.sort_key") == key:
            s.set("view.sort_reverse", not s.get("view.sort_reverse"))
        else:
            s.set("view.sort_key", key)
            if toggle:
                s.set("view.sort_reverse", key in ("size", "modified"))   # biggest/newest first feels natural
        self._publish_sort()

    def toggle_sort_reverse(self) -> None:
        self.ctx.settings.set("view.sort_reverse", not self.ctx.settings.get("view.sort_reverse"))
        self._publish_sort()

    def toggle_folders_first(self) -> None:
        self.ctx.settings.set("view.folders_first", not self.ctx.settings.get("view.folders_first"))
        self._publish_sort()

    def set_column_order(self, order: List[str]) -> None:
        """The columns were dragged into a new order (a header, or the column list): every
        Details and Tree view follows. Name can be anywhere; columns only some views have (a
        search's Location) are not part of it."""
        cols = list(self.ctx.settings.get("view.visible_columns", ["name", "badges", "size", "type", "modified"]))
        if "name" not in cols:
            cols.insert(0, "name")
        moved = [c for c in order if c in cols]
        rest = [c for c in cols if c not in moved]
        new = moved + rest
        if new != cols:
            self.ctx.settings.set("view.visible_columns", new)

    def set_theme(self, name: str) -> None:
        """Picked by hand: it stays, whatever mode the system goes to."""
        self.ctx.settings.set("appearance.follow_system", False)
        self._use_theme(name)

    def _use_theme(self, name: str) -> None:
        self.ctx.icons.clear()
        self.ctx.theme.apply(name)
        self.ctx.main.on_theme_changed()
        self.ctx.actions.sync_checks()

    # ======================================================================
    # Opening things
    # ======================================================================
    @staticmethod
    def mime_types(name: str) -> List[str]:
        """'movie.mkv' -> ['video/x-matroska', ...aliases and parent types]."""
        from PySide6.QtCore import QMimeDatabase
        mime = QMimeDatabase().mimeTypeForFile(name, QMimeDatabase.MatchMode.MatchExtension)
        return [mime.name()] + list(mime.aliases()) + list(mime.allAncestors())

    def apps_for(self, name: str):
        """Installed apps that can open this kind of file (Linux), default first."""
        if self.ctx.desktop_apps is None:
            return []
        return self.ctx.desktop_apps.apps_for(self.mime_types(name))

    def open_files(self, paths: List[str]) -> None:
        """Several at once - but 5,000 selected files aren't opened by accident."""
        most = max(1, int(self.ctx.settings.get("behaviour.open_at_once", 20)))
        for path in paths[:most]:
            self.open_file(path)
        if len(paths) > most:
            self.status(f"The first {most:,} of {len(paths):,} files are opened (Settings → Files → Opening and dragging)")

    def open_file(self, path: str, app=None) -> None:
        """Open a file with its default app (or ``app``, a DesktopApp).
        Network files are handed over as a real path or a stream when possible,
        so the app can start right away (see services/remote_open.py)."""
        fs = self.ctx.vfs.resolve(path)
        real = fs.real_path(path)
        if real and not fs.is_local:                          # (in the trash: a file of this computer all the same)
            path, fs = real, self.ctx.vfs.local
        if fs.is_local and app is None:
            if self.ctx.desktop_apps is not None and not self.ctx.desktop_apps.handles(self.mime_types(fs.basename(path))):
                self._open_or_ask(path)
            else:
                self._open_local(path)
            return
        name = fs.basename(path)
        mimes = self.mime_types(name)
        apps = self.ctx.desktop_apps

        def work():                                           # worker thread: may mount / talk to the NAS
            chosen = app or (apps.default_for(mimes) if apps is not None else None)
            accepts_urls = bool(chosen and chosen.accepts_urls)
            return chosen, self.ctx.remote_opener.resolve(path, accepts_urls)

        def launch(chosen, target: str) -> None:
            try:
                if chosen is not None:
                    platform_ops.launch(chosen.command([target]))
                else:
                    platform_ops.open_path(target)
            except OSError as exc:
                self.status(f"Cannot open {name}: {exc}", "error")

        def done(result) -> None:
            chosen, target = result
            who = chosen.name if chosen is not None else "its app"
            if target.kind == "download":
                self.status(f"Downloading {name} first…")
                self.ctx.fileops.download_to_temp(path, on_done=lambda local: launch(chosen, local))
                return
            self.status(f"{'Streaming' if target.kind == 'url' else 'Opening'} {name} with {who}")
            launch(chosen, target.value)

        self.status(f"Opening {name}…")
        self.ctx.runner.submit(work, pool="misc", on_done=done,
                               on_error=lambda exc: self.status(f"Cannot open {name}: {exc}", "error"))

    def open_with_selected(self) -> None:
        files = [e for e in self._selection() if not e.is_dir]
        if files:
            self.open_with(files[0].path)

    def open_with(self, path: str, unknown: bool = False) -> None:
        """Choose any installed application, or a command, to open the file with (ui/open_with.py).
        ``unknown``: asked because no application is known for this kind of file."""
        from .ui.open_with import OpenWithDialog
        if self.ctx.app_catalog is None:
            self.status("The applications on this system can't be listed", "error")
            return
        dialog = OpenWithDialog(self._window(), self.ctx, path, self.mime_types(self.ctx.vfs.resolve(path).basename(path)),
                                unknown)
        app = dialog.run()
        if dialog.system_picker:
            from .services.windows_apps import windows_picker
            try:
                platform_ops.launch(windows_picker(path))
            except OSError as exc:
                self.status(f"Cannot ask Windows: {exc}", "error")
            return
        if app is None:
            return
        if app.id == "custom":
            self.ctx.settings.set("behaviour.last_open_with", app.name)
        self.open_file(path, app)

    def _open_local(self, path: str) -> None:
        try:
            platform_ops.open_path(path)
        except OSError as exc:
            self.status(f"Cannot open: {exc}", "error")

    def _open_or_ask(self, path: str) -> None:
        """Linux, a file whose name says nothing to any installed application: look at its content
        ("README" is text), and if nothing opens that either, ask. (xdg-open would do nothing,
        without a word. Windows asks by itself.)"""
        from PySide6.QtCore import QMimeDatabase
        apps = self.ctx.desktop_apps

        def known() -> bool:                                  # worker thread: reads the file, asks xdg-mime
            mime = QMimeDatabase().mimeTypeForFile(path)
            mimes = [mime.name()] + list(mime.aliases()) + list(mime.allAncestors())
            return apps.handles(mimes) or apps.default_for(mimes) is not None

        self.ctx.runner.submit(known, pool="misc", on_error=lambda _exc: self._open_local(path),
                               on_done=lambda ok: self._open_local(path) if ok else self.open_with(path, unknown=True))

    def open_external_terminal(self, path: Optional[str] = None, program: str = "") -> None:
        """A terminal window in ``path`` (default: the current folder). ``program`` (Windows):
        "cmd", "powershell", "pwsh" or "wt" instead of the usual terminal."""
        tab = self.active_tab()
        path = path or (tab.current_folder if tab else None) or home()
        if not self.ctx.vfs.resolve(path).is_local:
            self.status("The terminal can only open local folders", "error")
            return
        try:
            platform_ops.open_external_terminal(path, self.ctx.settings.get("terminal.external", ""), program)
        except OSError as exc:
            self.status(str(exc), "error")

    # ======================================================================
    # Clipboard (shared with other file managers - see ui/system_clipboard.py)
    # ======================================================================
    def copy_text(self, text: str) -> None:
        system_clipboard.put_text(text)

    def cut(self, paths: Optional[List[str]] = None) -> None:
        paths = self._selected_items(paths)
        if paths and not is_trash_path(paths[0]) and not self._changeable(paths[0]):
            return
        if paths:
            self.ctx.clipboard.set(paths, cut=True)
            system_clipboard.put_files(paths, cut=True)
            self.status(f"Cut {len(paths)} item(s) — paste to move")

    def copy(self, paths: Optional[List[str]] = None) -> None:
        paths = self._selected_items(paths)
        if paths:
            self.ctx.clipboard.set(paths, cut=False)
            system_clipboard.put_files(paths, cut=False)
            self.status(f"Copied {len(paths)} item(s)")

    def copy_path(self, paths: Optional[List[str]] = None) -> None:
        paths = self._selected_paths(paths)
        if not paths:
            tab = self.tab_in_use()
            paths = [tab.path] if tab else []
        if paths:
            system_clipboard.put_text("\n".join(map(self._as_copied, paths)))
            self.status("Path copied to clipboard")

    def _as_copied(self, path: str) -> str:
        """A path as it is wanted on the clipboard (Settings -> Files -> New names)."""
        way = self.ctx.settings.get("behaviour.copy_path_as", "plain")
        if way == "quoted":
            return f'"{path}"'
        if "://" in path or way == "plain":
            return path                                      # (an address is one already)
        if way == "uri":
            from PySide6.QtCore import QUrl
            return bytes(QUrl.fromLocalFile(path).toEncoded()).decode("ascii")
        return path.replace("\\", "/") if IS_WINDOWS else path

    def _clipboard_files(self):
        paths, cut = system_clipboard.get_files()
        ours = self.ctx.clipboard.get()
        if not paths:
            return ours
        if not cut and is_archive_path(paths[0]) and list(ours[0]) == paths:
            cut = ours[1]                       # (other programs are told "copied": they only get copies of what is in it)
        return paths, cut

    def can_paste(self) -> bool:
        return bool(self._clipboard_files()[0])

    def paste(self, dest: Optional[str] = None) -> None:
        tab = self.active_tab()
        dest = dest or (tab.current_folder if tab else None)
        if not dest:
            self.status("Can't paste here", "error")
            return
        if not self._changeable(dest):
            return
        paths, cut = self._clipboard_files()
        if not paths:
            return
        if cut:                                 # a cut can only be pasted once
            self.ctx.clipboard.clear()
            system_clipboard.put_text("")
        self.start_transfer(paths, dest, move=cut)

    # ======================================================================
    # File operations
    # ======================================================================
    def rename(self, tab=None, entry: Optional[FileEntry] = None) -> None:
        """Start an inline rename (the view's editor calls rename_to when done). In a tool that shows files in a way of
        its own, the new name is asked for."""
        tab = tab or self.tab_in_use()
        if tab is None:
            return
        if entry is None:
            sel = tab.selected_entries()
            if len(sel) > 1:                    # several items: the Rename tab does them all at once
                self.open_rename([e.path for e in sel])
                return
            if len(sel) != 1:
                return
            entry = sel[0]
        if not self._changeable(entry.path):
            return
        if tab.view is not None:
            tab.view.begin_rename(entry.path)
            return
        name = dialogs.ask_string(self._window(), "Rename", "New name:", entry.name, select_stem=not entry.is_dir)
        if name and name.strip() and name != entry.name:
            self.rename_to(tab, entry.path, name)

    def rename_to(self, tab, old: str, new_name: str) -> None:
        if is_archive_path(old):
            self.ctx.archive_ops.rename(old, new_name)
            return

        def done(new_path: str) -> None:
            if tab.view is not None:
                self._select_in(tab, [new_path])
            else:
                tab.renamed(old, new_path)
        self.ctx.fileops.rename(old, new_name, on_done=done,
                                on_error=lambda exc: self.status(f"Rename failed: {exc}", "error"))

    def set_pinned(self, paths: Optional[List[str]] = None, pinned: Optional[bool] = None) -> None:
        """Right-click -> Pin to top / Unpin (core/pins.py). ``pinned`` None: pin them unless
        they all are pinned already, then unpin."""
        paths = [p for p in self._selected_paths(paths) if not p.startswith(("computer://", "device://"))]
        if not paths:
            return
        if pinned is None:
            pinned = not all(self.ctx.pins.is_pinned(p) for p in paths)
        self.ctx.pins.set_pinned(paths, pinned)
        what = self.ctx.vfs.resolve(paths[0]).basename(paths[0]) if len(paths) == 1 else f"{len(paths)} items"
        self.status(f"{what} pinned to the top" if pinned else f"{what} unpinned")

    # -- tags (core/tags.py, services/tagging.py) --------------------------------------------
    def _taggable(self, paths: Optional[List[str]] = None) -> List[str]:
        return [p for p in self._selected_paths(paths)
                if not p.startswith(("computer://", "device://", "tag://", "archive://", "merged://")) and not is_trash_path(p)]

    def set_tag(self, paths: Optional[List[str]], name: str, on: bool = True) -> None:
        paths = self._taggable(paths)
        if paths:
            (self.ctx.tagging.put if on else self.ctx.tagging.take)(paths, name)

    def clear_tags(self, paths: Optional[List[str]] = None) -> None:
        self.ctx.tagging.take(self._taggable(paths))

    def new_tag(self, paths: Optional[List[str]] = None) -> None:
        """Make one - and give it to ``paths``."""
        name = dialogs.ask_string(self._window(), "New tag", "Name:", "")
        if name is None or not name.strip():
            return
        try:
            name = self.ctx.tags.define(name)
        except ValueError as exc:
            self.status(str(exc), "error")
            return
        if paths:
            self.set_tag(paths, name)

    def rename_tag(self, name: str) -> None:
        new = dialogs.ask_string(self._window(), "Rename tag", "Every file that has it gets the new one.\n\nName:", name)
        if new and new.strip() and new.strip() != name:
            try:
                self.ctx.tagging.rename(name, new)
            except ValueError as exc:
                self.status(str(exc), "error")
                return
            for tab in self.all_tabs():
                if tab.path == tag_uri(name):
                    tab.navigate(tag_uri(" ".join(new.split())))

    def choose_tag_colour(self, name: str) -> None:
        colour = QColorDialog.getColor(QColor(self.ctx.tags.colour(name)), self._window(), f"Colour of “{name}”") if name else None
        if colour is not None and colour.isValid():
            self.ctx.tags.define(name, colour.name())

    def delete_tag(self, name: str) -> None:
        count = self.ctx.tags.count(name) if name else 0
        if name and (not count or dialogs.confirm(
                self._window(), "Delete tag", f"Delete the tag “{name}”?\n\nIt is taken off the {plural(count, 'item')} that "
                f"{'has' if count == 1 else 'have'} it. The files themselves stay as they are.", "Delete tag")):
            for tab in list(self.all_tabs()):
                if tab.path == tag_uri(name):
                    tab.navigate(home())
            self.ctx.tagging.delete(name)

    def open_tag(self, name: str, new_tab: bool = False) -> None:
        if name:
            self.open_location(tag_uri(name), new_tab)

    def find_tags_in(self, folder: str = "") -> None:
        """Files that other programs (Dolphin, Finder) have tagged are known once their folder was opened; this looks
        through a whole tree at once."""
        from PySide6.QtWidgets import QFileDialog
        folder = folder or QFileDialog.getExistingDirectory(self._window(), "Look for tagged files in", home())
        if folder:
            self.ctx.tagging.find_in(folder, lambda n: self.status(f"{plural(n, 'tagged item')} found in {folder}"))

    def delete(self, paths: Optional[List[str]] = None, permanent: bool = False) -> None:
        paths = self._selected_items(paths)
        if paths and is_trash_path(paths[0]):         # it is there already: this is for good
            self._erase_from_trash(paths)
            return
        if paths and is_archive_path(paths[0]):
            self.ctx.archive_ops.remove(paths)
            return
        if not paths or not self._writable(paths[0]):
            return
        pods = [p for p in paths if self.ctx.pods is not None and self.ctx.pods.is_pod(p)]
        if pods:                                      # a Pod: only its links go
            self.delete_pods(pods)
            paths = [p for p in paths if p not in pods]
            if not paths:
                return
        no_trash = any(not self.ctx.vfs.resolve(p).is_local or not has_trash(p) for p in paths)
        meant = permanent or not self.ctx.settings.get("behaviour.use_trash", True)
        permanent = meant or no_trash
        # (Where there is no trash, Delete is for good without anyone having asked for that: that is always asked.)
        if not meant and no_trash or self.ctx.settings.get("behaviour.confirm_erase" if permanent else "behaviour.confirm_delete", True):
            what = self.ctx.vfs.resolve(paths[0]).basename(paths[0]) if len(paths) == 1 else f"{len(paths)} items"
            if permanent:
                ok = dialogs.confirm(self._window(), "Delete permanently",
                                     f"Permanently delete {what}?\nThis cannot be undone.", "Delete", danger=True)
            else:
                ok = dialogs.confirm(self._window(), "Move to trash", f"Move {what} to the trash?", "Move to trash")
            if not ok:
                return
        self.ctx.fileops.delete(paths, permanent)

    # -- the trash (services/trash.py; shown by vfs/trash.py) -------------------------------
    def _with_trash_items(self, paths: Optional[List[str]], then: Callable[[list], None]) -> None:
        """``then(the TrashItems of these paths)``, or of everything in it (None). Only whole things can be
        restored or deleted, not something inside a folder that is in the trash."""
        from .services import trash
        wanted = None if paths is None else {id_of(p) for p in paths if self.ctx.vfs.resolve(p).parent(p) == TRASH}
        if wanted is not None and not wanted:
            self.status("It is in a folder that is in the trash: restore or delete the whole folder, or copy it out", "error")
            return
        self.ctx.runner.submit(lambda: [i for i in trash.items() if wanted is None or i.id in wanted], pool="misc",
                               on_done=then, on_error=lambda exc: self.status(f"The trash can't be read: {exc}", "error"))

    def restore_from_trash(self, paths: Optional[List[str]] = None, to: str = "") -> None:
        """Put things back where they were, or into the folder ``to``."""
        paths = paths if paths is not None else [p for p in self._selected_paths() if is_trash_path(p)]
        if not paths:
            self.status("Select what to restore in the trash first")
            return
        local = self.ctx.vfs.local
        if to and not self.ctx.vfs.resolve(to).is_local:
            self.status("Things in the trash can only be moved to a folder on this computer: copy them instead", "error")
            return

        def ask(item, dest: str):                          # (worker thread)
            theirs = FileEntry(item.name, item.id, "", item.is_dir, item.size, item.mtime)
            return self.ctx.dispatcher.call_and_wait(dialogs.ask_conflict, self.ctx.main, theirs, local.stat(dest))

        def done(back) -> None:
            if not back:
                return
            self.ctx.history.restored([item.id for item, _path in back], [item.origin for item, _path in back])
            item, path = back[0]
            self.status(f"Restored {item.name if len(back) == 1 else plural(len(back), 'item')} to {os.path.dirname(path)}"
                        if len({os.path.dirname(p) for _i, p in back}) == 1 else f"Restored {plural(len(back), 'item')}")
            for folder in {os.path.dirname(p) for _i, p in back}:
                self._select_arrived(self._tabs_showing(folder), folder, [p for _i, p in back if os.path.dirname(p) == folder])

        def found(items) -> None:
            lost = [i for i in items if not i.origin] if not to else []
            if lost:
                self._restore_to_a_folder(lost)
                items = [i for i in items if i.origin]
            if items:
                self.ctx.fileops.restore(items, to, ask, done)
        self._with_trash_items(paths, found)

    def _restore_to_a_folder(self, items) -> None:
        from PySide6.QtWidgets import QFileDialog
        what = f"“{items[0].name}” was" if len(items) == 1 else f"{plural(len(items), 'item')} were"
        folder = QFileDialog.getExistingDirectory(self._window(), f"It isn't known where {what}. Restore to", home())
        if folder:
            self.ctx.fileops.restore(items, folder, None, lambda back: self.ctx.history.restored([i.id for i, _p in back]))

    def restore_to(self, paths: Optional[List[str]] = None) -> None:
        """Restore…: to a folder you choose."""
        from PySide6.QtWidgets import QFileDialog
        paths = paths if paths is not None else [p for p in self._selected_paths() if is_trash_path(p)]
        folder = QFileDialog.getExistingDirectory(self._window(), "Restore to", home()) if paths else ""
        if folder:
            self.restore_from_trash(paths, folder)

    def _erase_from_trash(self, paths: Optional[List[str]]) -> None:
        def found(items) -> None:
            if not items:
                self.status("The trash is empty")
                return
            what = f"“{items[0].name}”" if len(items) == 1 else f"the {len(items):,} items in the trash" if paths is None \
                else f"these {len(items):,} items"
            if dialogs.confirm(self._window(), "Empty the trash" if paths is None else "Delete permanently",
                               f"Permanently delete {what}?\nThis cannot be undone.", "Delete", danger=True):
                ids, origins = [i.id for i in items], [i.origin for i in items]

                def done(count: int) -> None:
                    self.ctx.history.gone_from_trash(ids, origins)
                    self.status(f"Deleted {plural(count, 'item')} from the trash")
                self.ctx.fileops.erase(items, done)
        self._with_trash_items(paths, found)

    def empty_trash(self) -> None:
        self._erase_from_trash(None)

    def new_folder(self, tab=None) -> None:
        self._make_new("folder", self.ctx.settings.get("behaviour.new_folder_name") or "New folder", self.ctx.fileops.make_folder, tab)

    def new_file(self, tab=None) -> None:
        self._make_new("file", self.ctx.settings.get("behaviour.new_file_name") or "New file.txt", self.ctx.fileops.make_file, tab)

    def _make_new(self, what: str, name: str, make: Callable, tab) -> None:
        tab = tab or self.active_tab()
        folder = tab.current_folder if tab else None
        if not folder or not self._changeable(folder):
            return
        asked = dialogs.ask_string(self._window(), f"New {what}", f"{what.capitalize()} name:", name, select_stem=True)
        name = (asked or "").strip()
        if name and is_archive_path(folder):
            self.ctx.archive_ops.make(folder, name, what == "folder")
        elif name:
            make(folder, name, on_done=lambda p: self._select_in(tab, [p]),
                 on_error=lambda exc: self.status(f"Cannot create {what}: {exc}", "error"))

    def _list_call(self, method: str) -> None:
        """For the tab's file view - or the tab itself, if it has a list of its own (Sync)."""
        tab = self.tab_in_use()
        call = getattr((tab.view or tab) if tab else None, method, None)
        if call is not None:
            call()

    def select_all(self) -> None:
        self._list_call("select_all")

    def invert_selection(self) -> None:
        self._list_call("invert_selection")

    def drop_files(self, paths: List[str], dest: str, op: str = "auto") -> None:
        """Drag & drop. op: copy | move | auto (move on the same disk, copy otherwise). The rules are
        in services/drop_rules.py: what the cursor and the hint said while dragging is what is done."""
        if is_trash_path(dest):
            self.delete(paths)
            return
        if is_tag_path(dest):
            self.set_tag(paths, tag_name(dest))
            return
        if not self._changeable(dest):
            return
        rules = DropRules(self.ctx.vfs, paths, self.ctx.pods.is_pod if self.ctx.pods is not None else lambda _p: False,
                          usual=self.ctx.settings.get("behaviour.drop_action", "auto"))
        plan = rules.plan(dest, op)
        if plan.op is None:
            if plan.why:
                self.status(plan.why)
            return
        self.start_transfer(rules.to_transfer(dest, op), dest, move=plan.op == "move")

    def duplicate(self, paths: Optional[List[str]] = None) -> None:
        """Ctrl+D: a copy of each selected item in the folder it is in, as "photo (2).jpg", then
        selected. (From a Tree view or search results they can be in several folders.)"""
        by_folder: dict = {}
        for path in self._selected_items(paths):
            fs = self.ctx.vfs.resolve(path)
            folder = None if path.startswith(("computer://", "device://")) else fs.parent(path)
            if folder is None or folder.startswith("computer://"):
                self.status("A whole drive can't be duplicated", "error")
                return
            by_folder.setdefault(folder, []).append(path)
        for folder in by_folder:
            if not self._changeable(folder):
                return
            if self.ctx.pods is not None and self.ctx.pods.is_pod(folder):
                self.status("A Pod holds links, one to each item: there is nothing to duplicate in it", "error")
                return
        for folder, items in by_folder.items():
            self.start_transfer(items, folder, move=False)

    def transfer_to_other_panel(self, paths: Optional[List[str]] = None, move: bool = False) -> None:
        other = self.area.other_panel()
        target = other.active_tab.current_folder if (other and other.active_tab) else None
        paths = self._selected_items(paths)
        if not target:
            self.status("Open split view (F3) and a folder on the other side first", "error")
            return
        if not self._changeable(target):
            return
        if paths and move and self._read_only(paths[0]) and not (
                is_trash_path(paths[0]) or is_archive_path(paths[0]) and self.ctx.archive_ops.can_change(paths[0])):
            move = False                         # out of an archive that can only be read: copy
        if paths:
            self.start_transfer(paths, target, move=move)

    def transfer_to_a_folder(self, paths: List[str], move: bool = False) -> None:
        """Send to → Copy / Move to a folder…: one you choose. (Copies of what is in a Pod are copies of the files.)"""
        from PySide6.QtWidgets import QFileDialog
        paths = paths if move else self.ctx.pods.originals(paths)
        first = self.ctx.vfs.resolve(paths[0])
        start = self._sent_to or (folder_of(paths[0]) if first.is_local else home())
        what = f"“{first.basename(paths[0])}”" if len(paths) == 1 else f"{len(paths):,} items"
        folder = QFileDialog.getExistingDirectory(self._window(), f"{'Move' if move else 'Copy'} {what} to", start)
        if folder:
            self._sent_to = folder
            self.start_transfer(paths, folder, move)

    def properties(self, entries: Optional[List[FileEntry]] = None, page: str = "") -> None:
        """``page``: "permissions" to start there."""
        entries = entries if entries is not None else self._selection()
        if not entries:
            tab = self.tab_in_use()
            if tab:
                self.properties_of_path(tab.path, page)
        elif len(entries) == 1 and not entries[0].mtime and not entries[0].parent.startswith("computer://"):
            self.properties_of_path(entries[0].path, page)       # (from a tool that only knows its name: file_rows.py)
        else:
            self._show_properties(entries, page)

    def _show_properties(self, entries: List[FileEntry], page: str) -> None:
        from .ui.properties import PropertiesDialog
        PropertiesDialog(self.ctx.main, self.ctx, entries, page).show()

    def properties_of_path(self, path: str, page: str = "") -> None:
        if path.startswith("computer://") or path == TRASH:
            return
        self.ctx.runner.submit(lambda: self.ctx.vfs.resolve(path).stat(path), pool="misc",
                               on_done=lambda e: self._show_properties([e], page),
                               on_error=lambda exc: self.status(str(exc), "error"))

    def reveal_in_system(self, path: str) -> None:
        """Show the item in Explorer / Finder / the desktop's file manager
        (handy for things only they offer, like OneDrive's Share or Version history)."""
        try:
            platform_ops.reveal_in_system(path)
        except OSError as exc:
            self.status(str(exc), "error")

    # ======================================================================
    # Cloud files (OneDrive, Dropbox...): keep on device / free up space
    # ======================================================================
    def set_keep_on_device(self, entries: List[FileEntry], keep: bool) -> None:
        from PySide6.QtCore import QTimer
        from .services.cloud_providers import set_keep_on_device
        title = "Keeping on this device" if keep else "Freeing up space"
        job = self.ctx.jobs.start(f"{title}: {len(entries)} item(s)")
        folders = sorted({e.parent for e in entries if e.parent})

        def work() -> int:
            errors = []
            for i, e in enumerate(entries):
                if job.token.cancelled:
                    break
                self.ctx.jobs.update(job, i / max(1, len(entries)), e.name)
                try:
                    set_keep_on_device(e.path, keep, e.is_dir)
                except OSError as exc:
                    errors.append(f"{e.name}: {exc}")
            self.ctx.jobs.finish(job, errors[0] if errors else None)
            return len(entries) - len(errors)

        def refresh() -> None:
            self.ctx.bus.publish(Topics.FS_CHANGED, paths=folders + [e.path for e in entries if e.is_dir])

        def done(count: int) -> None:
            # The sync app downloads/frees files in the background and that does not
            # change the folder, so re-check the states a few times as it works.
            for delay in (500, 3000, 10000, 30000):
                QTimer.singleShot(delay, refresh)
        self.ctx.runner.submit(work, pool="ops", on_done=done,
                               on_error=lambda exc: self.status(f"{title} failed: {exc}", "error"))

    # ======================================================================
    # Folder colours & sidebar categories
    # ======================================================================
    def set_folder_color(self, paths: List[str], color: Optional[str]) -> None:
        for p in paths:
            self.ctx.folder_colors.set(p, color)
        for panel in self.area.panels:
            panel.refresh_tab_icons()

    def choose_folder_color(self, paths: List[str]) -> None:
        initial = QColor(self.ctx.folder_colors.get(paths[0]) or self.ctx.theme.palette["folder"])
        color = QColorDialog.getColor(initial, self._window(), "Folder colour")
        if color.isValid():
            self.set_folder_color(paths, color.name())

    def add_paths_to_category(self, paths: List[str], cat_id: str) -> None:
        for p in paths:
            fs = self.ctx.vfs.resolve(p)
            kind = "network" if self.ctx.vfs.is_remote(p) else ("computer" if p.startswith("computer://") else "folder")
            if kind == "folder" and self.ctx.cloud.root_at(p) is not None:
                kind = "cloud"                    # shows the sync app's icon
            self.ctx.categories.add_item(cat_id, p, fs.basename(p), kind)

    def add_paths_to_new_category(self, paths: List[str]) -> None:
        name = dialogs.ask_string(self._window(), "New category", "Category name:", "New category")
        if name:
            self.add_paths_to_category(paths, self.ctx.categories.add_category(name))

    # ======================================================================
    # Network
    # ======================================================================
    def new_connection(self, cat_id: Optional[str] = None, conn: Optional[dict] = None) -> None:
        data = dialogs.ConnectionDialog(self._window(), conn, self.ctx.credentials.where()).run()
        if not data:
            return
        from .services.credential_store import login_key
        password = data.get("password", "")
        saved = self.ctx.connections.save_connection(data)
        if password:
            self.ctx.connections.remember_session_password(saved["id"], password)
            if data.get("remember_password"):
                self.ctx.credentials.set(login_key(saved), saved.get("user") or "", password)
        elif not data.get("remember_password"):
            self.ctx.credentials.delete(login_key(saved))
        uri = self.ctx.connections.root_uri(saved)
        self.ctx.vfs.disconnect(self.ctx.connections.prefix_of(saved))    # pick up edited settings
        if conn is None:
            if cat_id is None:
                cats = self.ctx.categories.all()
                net = next((c for c in cats if c["name"].lower() == "network"), None)
                cat_id = net["id"] if net else self.ctx.categories.add_category("Network")
            self.ctx.categories.add_item(cat_id, uri, saved["name"], "network")
        self.open_location(uri, new_tab=True)

    def edit_connection_for(self, path: str) -> None:
        conn = self.ctx.connections.find_for_uri(path)
        if conn:
            self.new_connection(conn=conn)

    def saved_logins(self) -> None:
        """Saved network logins live on Settings -> Network."""
        self.open_settings("network")

    def forget_login_for(self, path: str) -> None:
        from .core.connections import split_uri
        from .services.credential_store import login_key
        protocol, user, host, port, _ = split_uri(path)
        self.ctx.credentials.delete(login_key({"protocol": protocol, "host": host, "port": port}))
        self.ctx.vfs.disconnect(path)
        self.status(f"Forgot the saved login for {host}")

    def disconnect(self, path: str) -> None:
        self.ctx.vfs.disconnect(path)
        self.status("Disconnected")

    # ======================================================================
    # Menus & dialogs
    # ======================================================================
    def show_context_menu(self, tab, global_pos, entries: List[FileEntry], own=None, keep: bool = False,
                          look: bool = False) -> None:
        """The right-click menu, of every list of files there is. ``tab``: a folder tab, or a tool (ui/file_rows.py);
        the rest: see ui/context_menu.py."""
        menu = build_item_menu(self.ctx, tab, entries, own, keep, look) if entries or own is not None else \
            build_background_menu(self.ctx, tab)
        menu.exec(global_pos)
        menu.deleteLater()

    # ======================================================================
    # Settings (the Settings tab: ui/settings/, described by core/settings_schema.py)
    # ======================================================================
    def open_settings(self, page: Optional[str] = None) -> None:
        """Ctrl+, : the Settings (there is only one of them: if it is open, go to it)."""
        self._open_the_one("settings", {"page": page} if page else None)

    def clear_history(self) -> None:
        if len(self.ctx.history) and dialogs.confirm(
                self._window(), "Clear history", "Forget the whole history of what you did to your files?\n"
                "(Your files are not touched - only the list is cleared.)", "Clear history"):
            self.ctx.history.clear()
            self.status("History cleared")

    def update_all_search_indexes(self) -> None:
        """Settings -> Utilities -> Search: re-read every place that has an index, in the background."""
        def started(count: int) -> None:
            self.status(f"Updating the search index of {plural(count, 'place')} in the background…"
                        if count else "Nothing is indexed yet - the first search of a place builds its index")
        self.ctx.search.refresh(everywhere=True, on_started=started)

    def open_config_folder(self) -> None:
        from .core.paths import config_dir
        try:
            platform_ops.open_path(str(config_dir()))
        except OSError as exc:
            self.status(f"Cannot open the settings folder: {exc}", "error")

    def open_log(self) -> None:
        from .core.paths import config_file
        try:
            platform_ops.open_path(str(config_file("pyexplorer.log")))
        except OSError as exc:
            self.status(f"Cannot open the log: {exc}", "error")

    def open_settings_file(self) -> None:
        """settings.json in the default text editor (saved first, so it is current)."""
        from .core.paths import config_file
        self.ctx.settings.save()
        try:
            platform_ops.open_path(str(config_file("settings.json")))
        except OSError as exc:
            self.status(f"Cannot open settings.json: {exc}", "error")

    def export_settings(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self._window(), "Export settings", "pyexplorer-settings.json",
                                              "Settings (*.json)")
        if path:
            try:
                self.ctx.settings.export_to(path)
                self.status(f"Settings exported to {path}")
            except OSError as exc:
                self.status(f"Export failed: {exc}", "error")

    def import_settings(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self._window(), "Import settings", "", "Settings (*.json)")
        if not path:
            return
        try:
            data = self.ctx.settings.read_file(path)
        except ValueError as exc:
            dialogs.show_errors(self._window(), "Could not import the settings", [str(exc)])
            return
        commands = self.ctx.settings.new_commands(data)
        take = not commands or dialogs.confirm(
            self._window(), "Import settings",
            "This file also sets programs PyExplorer runs:\n\n"
            + "\n".join(f"{key}:  {value}" for key, value in commands.items())
            + "\n\nOnly use them if you trust where the file came from. If you don't, everything else "
              "is imported and your own stay.", "Use them too", danger=True)
        self.ctx.settings.import_data(data, take_commands=take)
        self.apply_all()
        self.status("Settings imported" + ("" if take else " (your own terminal commands kept)"))

    def reset_settings(self) -> None:
        if dialogs.confirm(self._window(), "Reset all settings",
                           "Put every setting back to its default - theme, fonts, toolbar, views, shortcuts…?\n\n"
                           "Your sidebar, saved connections, history and open tabs are kept.", "Reset everything",
                           danger=True):
            self.ctx.settings.reset()
            self.apply_all()
            self.status("All settings are back to their defaults")

    def about(self) -> None:
        from PySide6 import __version__ as pyside_version
        from .core.paths import config_dir
        dialogs.info(self._window(), "About",
                     f"{APP_NAME} {APP_VERSION}\n\nA modular, cross-platform file explorer in Python + Qt "
                     f"(PySide6 {pyside_version}).\n\nSettings folder:\n{config_dir()}")
