"""
Where PyExplorer stores its configuration files on each operating system.

    Windows : %APPDATA%\\PyExplorer
    macOS   : ~/Library/Application Support/PyExplorer
    Linux   : $XDG_CONFIG_HOME/pyexplorer  (usually ~/.config/pyexplorer)

Set the environment variable PYEXPLORER_CONFIG_DIR to override (handy for
testing or for a "portable" install on a USB stick). The search indexes and
temporary copies then go there too (see cache_dir), so a test never touches
your real ones.

Also here:
    is_inside(path, folder)      the one test of "is this path in that folder"
    outermost(paths)             a selection without what is inside its own folders
    private_dir(name)            a folder for temporary copies that only this user can open
    name_problem(name)           why a name can't be ONE item in a folder ("../x", "a/b", "CON"...)
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

_WINDOWS = sys.platform.startswith("win")


def config_dir() -> Path:
    override = os.environ.get("PYEXPLORER_CONFIG_DIR")
    if override:
        path = Path(override)
    elif _WINDOWS:
        path = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "PyExplorer"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "PyExplorer"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
        path = Path(base) / "pyexplorer"
    # 700: the connections, history and session list your servers and folders. (A folder made
    # by an older version is tightened too; one you chose yourself is left as you made it.)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not override and not _WINDOWS:
        try:
            make_private(str(path))
        except OSError:
            pass
    return path


def config_file(name: str) -> Path:
    """Full path of one of our JSON files, e.g. ``config_file('settings.json')``."""
    return config_dir() / name


def cache_dir() -> str:
    """Where things that can always be made again are kept (indexes, temporary copies)."""
    if os.environ.get("PYEXPLORER_CONFIG_DIR"):
        return str(config_dir())
    if _WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "PyExplorer")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/PyExplorer")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "pyexplorer")


def index_dir() -> str:
    """Where the search indexes are saved (they can always be rebuilt: a cache)."""
    return os.path.join(cache_dir(), "index")


def make_private(path: str) -> str:
    """Create the folder ``path`` (and its parents) with permissions 700, or tighten an
    existing one of ours to 700. Returns ``path``."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    if not _WINDOWS:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise PermissionError(f"{path} is not a folder of this user's")
        if st.st_mode & 0o077:
            os.chmod(path, 0o700)
    return path


def private_dir(name: str) -> str:
    """A folder only this user can open, for temporary copies: files opened from a server
    or an archive, a compressed archive's unpacked copy, theme images. Created on first use.

    Never in Linux's shared /tmp: anyone may create folders there, so another user of the
    computer could take a predictable name first and then swap the files in it, or plant
    links that make us write somewhere else. (/tmp is often kept in memory, too, and these
    copies can be big.) The user's own cache folder is theirs alone."""
    return make_private(os.path.join(cache_dir(), "tmp", name))


def prune(folder: str, older_than: float, keep=()) -> None:
    """Delete the items in ``folder`` not changed for ``older_than`` seconds (leftover
    temporary copies), except the names in ``keep``. Best effort, never raises."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for name in names:
        if name in keep:
            continue
        path = os.path.join(folder, name)
        try:
            st = os.lstat(path)
            if now - st.st_mtime < older_than:
                continue
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
        except OSError:
            pass


# -- names ------------------------------------------------------------------------------------
WINDOWS_BAD = '<>:"/\\|?*'
WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def name_problem(name: str, windows: bool = _WINDOWS) -> Optional[str]:
    """Why ``name`` can't be ONE item's name in a folder, or None.

    Used for new names (Rename) and for names that come from elsewhere: a server's listing
    or an archive can hold anything, and "../../.bashrc", "/etc/x" or (on Windows) "a\\..\\b"
    joined to a folder would lead out of it."""
    if not name:
        return "The name is empty"
    if name in (".", "..") or "/" in name or "\0" in name:
        return "Names can't contain /" if "/" in name else "Not a valid name"
    if windows:
        bad = [c for c in WINDOWS_BAD if c in name]
        if bad:
            return f"Names can't contain {' '.join(bad)}"
        if any(ord(c) < 32 for c in name):
            return "Names can't contain control characters"
        if name.endswith((" ", ".")):
            return "Names can't end with a space or a dot"
        if name.split(".")[0].rstrip(" ").lower() in WINDOWS_RESERVED:
            return f"{name.split('.')[0]} is a reserved name"
        if len(name.encode("utf-16-le")) // 2 > 255:          # Windows counts UTF-16 units
            return "The name is too long"
    elif len(name.encode("utf-8", "surrogateescape")) > 255:  # Linux / macOS count bytes
        return "The name is too long"
    return None


def safe_name(name: str, windows: bool = _WINDOWS, fallback: str = "file") -> str:
    """``name`` made usable as one item's name here (for a temporary copy of a file from a
    server): characters the system refuses become "_"; if it still can't be used, ``fallback``."""
    bad = set(WINDOWS_BAD) | {chr(c) for c in range(32)} if windows else {"/", "\0"}
    cleaned = "".join("_" if c in bad else c for c in name)
    if windows:
        cleaned = cleaned.rstrip(" .")
    return fallback if name_problem(cleaned, windows) else cleaned


def outermost(paths: Iterable[str]) -> List[str]:
    """``paths`` without those inside another one of them, in the same order, each once. A folder
    stands for everything in it: with a folder AND files in it selected (a Tree view, search
    results), copying every path would put those files next to the folder's copy as well.
    ("\\" separates folders in Windows paths only: in a Linux file name it is just a character.)"""
    def split(path: str) -> Tuple[str, str]:
        seps = "/\\" if path[1:2] == ":" or path.startswith("\\\\") else "/"
        return path.rstrip(seps) or path[:1], seps

    wanted = list(dict.fromkeys(paths))
    chosen = {split(p)[0] for p in wanted}

    def covered(path: str) -> bool:
        trimmed, seps = split(path)
        return any(c in seps and i and (trimmed[:i] in chosen) for i, c in enumerate(trimmed)) or \
            ("/" in chosen and trimmed != "/" and trimmed.startswith("/"))
    return [p for p in wanted if not covered(p)]


def is_inside(path: str, folder: str) -> bool:
    """True if path == folder or path is below folder (works for / and \\ paths)."""
    if path == folder:
        return True
    base = folder.rstrip("/\\")
    if not base:                                   # folder is "/" (or "\\")
        return path.startswith(folder)
    return path.startswith(base + "/") or path.startswith(base + "\\") or path == base
