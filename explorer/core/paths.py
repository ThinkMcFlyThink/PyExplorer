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
    name_of(path), folder_of     its last part, and the folder it is in (addresses too; asks no disk)
    folder_key(path)             one way to write a folder's path, to look it up by
    numbered(name)               "photo (2).jpg", "photo (3).jpg"... for when a name is taken
    private_dir(name)            a folder for temporary copies that only this user can open
    name_problem(name)           why a name can't be ONE item in a folder ("../x", "a/b", "CON"...)
"""
from __future__ import annotations

import itertools
import os
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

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


def thumbnails_dir() -> str:
    """Where thumbnails are kept. On Linux, the folder every file manager shares (the freedesktop.org
    standard): what one made, the others show at once. Elsewhere, and in a test or portable setup
    (PYEXPLORER_CONFIG_DIR), our own."""
    if os.environ.get("PYEXPLORER_CONFIG_DIR") or _WINDOWS or sys.platform == "darwin":
        return os.path.join(cache_dir(), "thumbnails")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "thumbnails")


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


def hide(path: str) -> None:
    """Windows: mark a file or folder of ours as hidden, as the dot in its name does elsewhere."""
    if _WINDOWS:
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(path, 0x2)
        except (AttributeError, OSError):
            pass


def separators(path: str) -> str:
    """What separates folders in ``path``. "\\" does in Windows paths only: in a Linux file name it is
    just a character."""
    return "/\\" if path[1:2] == ":" or path.startswith("\\\\") else "/"


def name_of(path: str) -> str:
    """The last part of a local path or an address (no file system is asked). "/" is called "/"."""
    trimmed, cut = _last_cut(path)
    return trimmed[cut + 1:] or path


def folder_of(path: str) -> str:
    """...and the folder it is in ("" if there is none)."""
    trimmed, cut = _last_cut(path)
    return trimmed[:cut] or trimmed[:cut + 1] if cut >= 0 else ""


def _last_cut(path: str) -> Tuple[str, int]:
    """(``path`` without separators at its end, where its last one is or -1). For every file of a list or a transfer,
    several times: that takes a while."""
    if separators(path) == "/":
        trimmed = path.rstrip("/")
        return trimmed, trimmed.rfind("/")
    trimmed = path.rstrip("/\\")
    return trimmed, max(trimmed.rfind("/"), trimmed.rfind("\\"))


def folder_key(path: str) -> str:
    """One way to write a folder's path, to look it up by (pins, colours, Pods, syncs)."""
    if "://" in path:
        return path.rstrip("/") or path
    return os.path.normcase(os.path.normpath(path))


def numbered(name: str, is_dir: bool = False, first: int = 2) -> Iterator[str]:
    """'report.pdf' -> 'report (2).pdf', 'report (3).pdf'... for when a name is taken. (Or as ``configure_copies`` said.)"""
    stem, ext = (name, "") if is_dir else os.path.splitext(name)           # (".bashrc" has no extension)
    for n in itertools.count(first):
        yield stem + _COPIES[_copies](n) + ext


# Settings -> Files -> New names: what the second, the third... of a name has after it.
_COPIES = {"brackets": lambda n: f" ({n})", "underscore": lambda n: f"_{n}",
           "word": lambda n: " - Copy" if n <= 2 else f" - Copy ({n - 1})"}           # (as Windows has it)
_copies = "brackets"


def configure_copies(style: str) -> None:
    global _copies
    _copies = style if style in _COPIES else "brackets"


def outermost(paths: Iterable[str]) -> List[str]:
    """``paths`` without those inside another one of them, in the same order, each once. A folder
    stands for everything in it: with a folder AND files in it selected (a Tree view, search
    results), copying every path would put those files next to the folder's copy as well."""
    def bare(p: str) -> str:
        return p.rstrip(separators(p)) or p[:1]
    wanted = list(dict.fromkeys(paths))
    if not wanted or _in_one_folder(wanted):       # (as nearly always)
        return wanted
    chosen = {bare(p) for p in wanted}
    covered: Dict[str, bool] = {}                  # folder -> it is one of them, or inside one
    out = []
    for path in wanted:
        folder, way = folder_of(path), []
        while folder not in covered:               # (up, to a folder that is known: most files share theirs with others)
            way.append(folder)
            above = folder_of(folder)
            if bare(folder) in chosen or above in ("", folder):
                covered[folder] = bare(folder) in chosen
            folder = folder if folder in covered else above
        if way:
            covered.update(dict.fromkeys(way, covered[folder]))
        if not covered[folder]:
            out.append(path)
    return out


def _in_one_folder(paths: List[str]) -> bool:
    """Are they neighbours, all of them? (Then none is inside another one.)"""
    seps, cut = separators(paths[0]), _last_cut(paths[0])[1]
    folder = paths[0][:cut + 1]
    return cut >= 0 and all(p.startswith(folder) and len(p) > cut + 1 for p in paths) and all(p.rfind(sep) <= cut for sep in seps for p in paths)


def is_inside(path: str, folder: str) -> bool:
    """True if path == folder or path is below folder (works for / and \\ paths)."""
    if path == folder:
        return True
    seps = separators(folder)
    base = folder.rstrip(seps)
    if not base:                                   # folder is "/" (or "\\")
        return path.startswith(folder)
    return path == base or (path.startswith(base) and path[len(base)] in seps)
