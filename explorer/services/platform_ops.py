"""
Things that work differently on Windows, macOS and Linux:
opening a file with its default app and opening an external terminal.
(The trash: services/trash.py.)
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from typing import List, Optional
from urllib.parse import quote

from ..core.paths import make_private, private_dir, prune
from ..core.platform_info import IS_MAC, IS_WINDOWS, NO_WINDOW


def _spawn(args, cwd: Optional[str] = None) -> None:
    """Start a program without waiting for it and without inheriting our console."""
    kwargs = {"cwd": cwd, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
    if IS_WINDOWS:
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)


# -- Windows: the Photos app -------------------------------------------------------------
# Photos only lets you step to the next / previous picture (arrow keys) when Explorer
# opened the file: started by any other program it sees that one file alone. Opened
# through its own "ms-photos:viewer" address instead, it browses the whole folder (the
# way Total Commander does it). Only used when Photos IS the default app for the type.
_ASSOCSTR_APPID = 21                     # shlwapi ASSOCSTR_APPID: the default app's "app user model ID"
_PHOTOS_APP_ID = "microsoft.windows.photos_"
_photos_default: dict = {}               # ".jpg" -> True / False, asked once per extension


def default_app_id(ext: str) -> str:
    """Windows: the app ID of the default app for ``ext`` (".jpg"), or "" (none / a classic program)."""
    import ctypes
    from ctypes import wintypes
    size = wintypes.DWORD(512)
    buf = ctypes.create_unicode_buffer(size.value)
    result = ctypes.windll.shlwapi.AssocQueryStringW(0, _ASSOCSTR_APPID, ext, None, buf, ctypes.byref(size))
    return buf.value if result == 0 else ""


def opens_in_windows_photos(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    if not ext:
        return False
    known = _photos_default.get(ext)
    if known is None:
        try:
            known = default_app_id(ext).lower().startswith(_PHOTOS_APP_ID)
        except (AttributeError, OSError, ValueError):
            known = False
        _photos_default[ext] = known
    return known


def photos_viewer_uri(path: str) -> str:
    """The address that opens ``path`` in Photos with the rest of its folder to browse."""
    return "ms-photos:viewer?fileName=" + quote(path, safe="")


def _open_via_explorer(path: str) -> None:
    """Windows: open ``path`` with its default app the way a double-click in Explorer does -
    and started BY Explorer, not by PyExplorer. An app PyExplorer starts itself is its child
    process, and Windows 11 then puts that app's sound (a video playing) on PyExplorer's
    taskbar button. (The path is quoted by hand: Explorer reads commas in it as switches.)"""
    try:
        subprocess.Popen(f'explorer.exe "{path}"', creationflags=NO_WINDOW,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        os.startfile(path)                 # noqa: S606 - no explorer.exe (unusual shells): open it ourselves


def open_path(path: str) -> None:
    """Open a file or folder with the operating system's default application."""
    if IS_WINDOWS:
        if opens_in_windows_photos(path):
            try:
                os.startfile(photos_viewer_uri(path))     # noqa: S606 - Photos, with next / previous
                return
            except OSError:
                pass                                       # an old Photos without the address: plain open
        if "://" in path or os.path.isdir(path):
            os.startfile(path)             # noqa: S606 - addresses and folders: as before
        else:
            _open_via_explorer(path)
    elif IS_MAC:
        _spawn(["open", path])
    else:
        _spawn(["xdg-open", path])


def launch(argv: List[str]) -> None:
    """Start a program with arguments (detached), e.g. ['mpv', '--', 'http://...']."""
    if not argv:
        raise OSError("Nothing to run")
    if not shutil.which(argv[0]) and not os.path.exists(argv[0]):
        raise OSError(f"Program not found: {argv[0]}")
    _spawn(argv)


def reveal_in_system(path: str) -> None:
    """Show the file in the OS's own file manager."""
    if IS_WINDOWS:
        _spawn(["explorer", "/select,", path])
    elif IS_MAC:
        _spawn(["open", "-R", path])
    else:
        _spawn(["xdg-open", os.path.dirname(path) or path])


def _linux_terminals(directory: str) -> List[List[str]]:
    return [
        ["x-terminal-emulator"],                                  # Debian/Ubuntu default
        ["konsole", "--workdir", directory],
        ["gnome-terminal", f"--working-directory={directory}"],
        ["xfce4-terminal", f"--working-directory={directory}"],
        ["kgx", f"--working-directory={directory}"],
        ["tilix", "-w", directory],
        ["alacritty", "--working-directory", directory],
        ["kitty", "--directory", directory],
        ["wezterm", "start", "--cwd", directory],
        ["foot", f"--working-directory={directory}"],
        ["xterm"],
    ]


# Windows programs that "open_external_terminal(program=...)" can start, as Explorer does when
# you type their name in its address bar: (command, opens its own console window).
# Windows Terminal (wt) is given the folder as its working folder, with "-d .": in its own
# arguments a ";" starts another command, and Windows folder names may hold one.
_WINDOWS_SHELLS = {"cmd": (["cmd.exe", "/K"], True), "powershell": (["powershell.exe", "-NoExit"], True),
                   "pwsh": (["pwsh.exe", "-NoExit"], True), "wt": (["wt", "-d", "."], False)}


def open_external_terminal(directory: str, preferred: str = "", program: str = "") -> None:
    """Open the system's terminal window in ``directory``.
    ``program`` (Windows): start that shell instead - "cmd", "powershell", "pwsh" or "wt"."""
    if program and IS_WINDOWS:
        argv, console = _WINDOWS_SHELLS[program]
        if not shutil.which(argv[0]):
            raise OSError(f"Program not found: {argv[0]}")
        if console:
            subprocess.Popen(argv, cwd=directory, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
        else:
            _spawn(argv, cwd=directory)
        return
    if preferred:
        _spawn(shlex.split(preferred, posix=not IS_WINDOWS), cwd=directory)
        return
    if IS_WINDOWS:
        if shutil.which("wt"):
            _spawn(_WINDOWS_SHELLS["wt"][0], cwd=directory)
        else:
            subprocess.Popen(["cmd.exe", "/K"], cwd=directory,
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
        return
    if IS_MAC:
        _spawn(["open", "-a", "Terminal", directory])
        return
    for args in _linux_terminals(directory):
        if shutil.which(args[0]):
            _spawn(args, cwd=directory)
            return
    raise OSError("No terminal emulator found")


_pruned_downloads = False


def temp_download_dir() -> str:
    """Where remote files (and files dragged out of archives) are copied before an app opens
    them: one folder a day in the user's private temporary folder (core/paths.py). Apps may
    read a file a while after it was opened, so a day's folder stays for two days."""
    global _pruned_downloads
    base = private_dir("downloads")
    today = str(int(time.time()) // 86400)
    if not _pruned_downloads:
        _pruned_downloads = True
        prune(base, older_than=2 * 86400, keep=(today,))
    return make_private(os.path.join(base, today))
