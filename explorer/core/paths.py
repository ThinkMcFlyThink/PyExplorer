"""
Where PyExplorer stores its configuration files on each operating system.

    Windows : %APPDATA%\\PyExplorer
    macOS   : ~/Library/Application Support/PyExplorer
    Linux   : $XDG_CONFIG_HOME/pyexplorer  (usually ~/.config/pyexplorer)

Set the environment variable PYEXPLORER_CONFIG_DIR to override (handy for
testing or for a "portable" install on a USB stick). The search indexes then
go there too (see index_dir), so a test never touches your real ones.

Also here: ``is_inside``, the one test of "is this path in that folder".
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("PYEXPLORER_CONFIG_DIR")
    if override:
        path = Path(override)
    elif sys.platform.startswith("win"):
        path = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "PyExplorer"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "PyExplorer"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
        path = Path(base) / "pyexplorer"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_file(name: str) -> Path:
    """Full path of one of our JSON files, e.g. ``config_file('settings.json')``."""
    return config_dir() / name


def index_dir() -> str:
    """Where the search indexes are saved (they can always be rebuilt: a cache)."""
    if os.environ.get("PYEXPLORER_CONFIG_DIR"):
        return str(config_dir() / "index")
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "PyExplorer", "index")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/PyExplorer/index")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "pyexplorer", "index")


def is_inside(path: str, folder: str) -> bool:
    """True if path == folder or path is below folder (works for / and \\ paths)."""
    if path == folder:
        return True
    base = folder.rstrip("/\\")
    if not base:                                   # folder is "/" (or "\\")
        return path.startswith(folder)
    return path.startswith(base + "/") or path.startswith(base + "\\") or path == base
