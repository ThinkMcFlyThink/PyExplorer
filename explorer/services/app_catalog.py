"""
AppCatalog - every application installed here, for "Open with…" (ui/open_with.py). No Qt.

    catalog.known()               the list as last read: at once (from memory, else from the cache
                                  file of the last session); None if it was never read
    catalog.read()                read it again (worker thread), and keep it
    catalog.recommended(path, mimes)   the apps that say they open this kind of file, best first
    catalog.custom("mpv --fs")    an app made from a command someone typed
    search(apps, "text ed")       the fast filter

One backend per system does the reading:
    Linux    .desktop files (services/desktop_apps.py)
    Windows  the Start menu and the registry (services/windows_apps.py)
    macOS    the bundles in the Applications folders (below)

Every app has: id, name, detail, keywords, icon, accepts_urls, and command([path]) -> argv.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
from dataclasses import asdict, dataclass
from typing import Iterable, List, Optional, Sequence

from ..core.platform_info import IS_LINUX, IS_MAC, IS_WINDOWS
from ..core.storage import JsonStore

log = logging.getLogger(__name__)


# ======================================================================
# The backends
# ======================================================================
class LinuxBackend:
    """DesktopApps already keeps them in memory, and reading them takes milliseconds: no cache file."""

    app_class = None

    def __init__(self, desktop_apps) -> None:
        self._apps = desktop_apps

    @staticmethod
    def _shown(apps) -> list:
        return sorted((a for a in apps if not a.hidden), key=lambda a: a.name.lower())

    def ready(self) -> Optional[list]:
        loaded = self._apps._apps
        return self._shown(loaded.values()) if loaded is not None else None

    def read(self) -> list:
        return self._shown(self._apps.reload().values())

    def recommended(self, _path: str, mimes: Sequence[str] = ()) -> list:
        return self._apps.apps_for(mimes)

    @staticmethod
    def custom(command: str):
        from .desktop_apps import DesktopApp
        return DesktopApp("custom", command, command + " %U", detail=command)


@dataclass
class MacApp:
    id: str                      # the bundle's path: /Applications/Preview.app
    name: str
    icon: str = ""
    detail: str = ""
    keywords: str = ""
    hidden: bool = False
    target: str = ""             # what "open -a" is given, when that isn't the id

    accepts_urls = False

    def command(self, targets: List[str]) -> List[str]:
        return ["open", "-a", self.target or self.id] + targets[:1]


class MacBackend:
    app_class = MacApp

    def __init__(self, folders: Optional[Iterable[str]] = None) -> None:
        self._folders = list(folders) if folders is not None else [
            "/Applications", os.path.expanduser("~/Applications"), "/System/Applications"]

    def read(self) -> list:
        found = {}
        for base in self._folders:
            for folder in (base, os.path.join(base, "Utilities")):
                try:
                    names = os.listdir(folder)
                except OSError:
                    continue
                for name in names:
                    if name.endswith(".app"):
                        path = os.path.join(folder, name)
                        found.setdefault(name.lower(), MacApp(path, name[:-4], path, folder))
        return sorted(found.values(), key=lambda a: a.name.lower())

    def recommended(self, _path: str, _mimes=()) -> list:
        return []

    @staticmethod
    def custom(command: str):
        """A name like "Preview" (or a bundle) goes through "open -a"; a real command runs as it is."""
        from .desktop_apps import DesktopApp
        words = command.split()
        if command.endswith(".app") or (len(words) == 1 and not shutil.which(command) and not os.path.isfile(command)):
            return MacApp("custom", command, "", command, target=command)
        return DesktopApp("custom", command, command, detail=command)


def backend_for_this_system(desktop_apps=None):
    if IS_LINUX and desktop_apps is not None:
        return LinuxBackend(desktop_apps)
    if IS_WINDOWS:
        from .windows_apps import WindowsApps
        return WindowsApps()
    return MacBackend() if IS_MAC else None


# ======================================================================
class AppCatalog:
    def __init__(self, backend, cache_file: Optional[str] = None) -> None:
        self.backend = backend
        self._store = JsonStore(cache_file) if cache_file and getattr(backend, "app_class", None) else None
        self._apps: Optional[list] = None
        self._lock = threading.Lock()

    def known(self) -> Optional[list]:
        if self._apps is None and hasattr(self.backend, "ready"):
            return self.backend.ready()
        if self._apps is None and self._store is not None:
            try:
                rows = (self._store.load(default={}) or {}).get("apps")
                self._apps = [self.backend.app_class(**row) for row in rows] if rows else None
            except (TypeError, ValueError, AttributeError):     # (written by another version)
                self._apps = None
        return self._apps

    def read(self) -> list:
        with self._lock:                                       # (two dialogs: one reading at a time)
            apps = self.backend.read()
            if self._store is not None and apps != self._apps:
                try:
                    self._store.save({"apps": [asdict(a) for a in apps]})
                except OSError:
                    log.debug("the application list could not be saved", exc_info=True)
            self._apps = apps
            return apps

    def recommended(self, path: str, mimes: Sequence[str] = ()) -> list:
        return self.backend.recommended(path, mimes)

    def custom(self, command: str):
        return self.backend.custom(command)


# ======================================================================
# The filter
# ======================================================================
def search(apps: Sequence, text: str) -> list:
    """The apps that match every word of ``text``, best first: the name starts with it, a word of
    the name does, it is somewhere in the name, then in what it is for ("text editor")."""
    words = text.lower().split()
    if not words:
        return list(apps)
    whole = " ".join(words)
    ranked = []
    for order, app in enumerate(apps):
        name = app.name.lower()
        everything = f"{name} {app.keywords.lower()} {app.detail.lower()}"
        if not all(w in everything for w in words):
            continue
        if name.startswith(whole):
            rank = 0
        elif all(any(part.startswith(w) for part in name.replace("-", " ").split()) for w in words):
            rank = 1
        elif all(w in name for w in words):
            rank = 2
        else:
            rank = 3
        ranked.append((rank, order, app))
    return [app for _rank, _order, app in sorted(ranked, key=lambda r: r[:2])]
