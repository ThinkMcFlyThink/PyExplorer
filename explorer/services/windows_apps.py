"""
Installed programs on Windows, for "Open with…" (services/app_catalog.py). No Qt, and no COM.

Windows has no single list of programs. These are read, best name first, and put together
(a program found twice is listed once, by its .exe):

    Start menu       *.lnk in the Start menu folders: the names people know ("Paint.NET")
    Applications     HKEY_CLASSES_ROOT\\Applications\\vlc.exe: programs that registered for
                     "Open with", with the command line that opens a file
    App Paths        HKLM / HKCU ...\\CurrentVersion\\App Paths\\vlc.exe: what Win+R can start

Programs suggested for a file type (``recommended(".mkv")``) come from where Explorer keeps
them: the type's OpenWithList and OpenWithProgids, and its default program.

Apps from the Microsoft Store have no .exe to start: only Windows itself can open a file with
them. The dialog's "Windows' own list…" button is for those (``windows_picker``).

The registry is read through a ``Registry`` object and .lnk files by ``read_shortcut``, so the
tests can run all of this on Linux with a made-up registry and Start menu.
"""
from __future__ import annotations

import ntpath
import os
import re
import struct
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

HKCR, HKCU, HKLM = "HKEY_CLASSES_ROOT", "HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"
APP_PATHS = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
FILE_EXTS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts"
# Start menu entries that aren't for opening files.
NOT_APPS = re.compile(r"\b(uninstall|unins\d*|remove|setup|installer|update|updater|readme|release notes|"
                      r"help|manual|documentation|website|web site)\b", re.IGNORECASE)
NOT_PROGRAMS = {"rundll32.exe", "msiexec.exe", "explorer.exe", "dllhost.exe", "control.exe", "mmc.exe",
                "openwith.exe", "cmd.exe", "regsvr32.exe"}


# ======================================================================
# Command lines
# ======================================================================
def split_command(command: str) -> List[str]:
    """A Windows command line as a list: "C:\\Program Files\\VLC\\vlc.exe" --one "%1" -> 3 items.
    (shlex is for Linux shells: it eats the backslashes.) A program's path with spaces and no
    quotes, which Windows accepts, is kept in one piece up to its ".exe"."""
    command = command.strip()
    out: List[str] = []
    if command and command[0] != '"':
        bare = re.match(r"(.*?\.(?:exe|com|bat|cmd))(?=\s|$)", command, re.IGNORECASE)
        if bare and " " in bare.group(1) and ntpath.isabs(bare.group(1)):
            out.append(bare.group(1))
            command = command[bare.end():]
    word, quoted, started = "", False, False
    for ch in command:
        if ch == '"':
            quoted, started = not quoted, True
        elif ch.isspace() and not quoted:
            if started:
                out.append(word)
            word, started = "", False
        else:
            word, started = word + ch, True
    if started:
        out.append(word)
    return out


_TARGET = re.compile(r"%[1lLvVdD]")


@dataclass
class WindowsApp:
    id: str                      # the .exe's path, lower case ("custom" for a typed command)
    name: str
    exec_line: str               # how to open a file with it: "C:\...\vlc.exe" "%1"
    icon: str = ""               # the file whose icon it has (the .exe)
    detail: str = ""             # the folder it is in / the command
    keywords: str = ""
    hidden: bool = False

    accepts_urls = False         # (a registry entry doesn't say: network files are given as paths)

    def command(self, targets: List[str]) -> List[str]:
        argv, used = [], False
        target = targets[0] if targets else ""
        for part in split_command(self.exec_line):
            if part == "%*":
                continue
            if _TARGET.search(part):
                part = _TARGET.sub(lambda _m: target, part)     # (a function: "\\" in a path stays as it is)
                used = True
            argv.append(part)
        return argv if used or not targets else argv + targets[:1]


# ======================================================================
# Shortcuts (.lnk): just enough of Microsoft's [MS-SHLLINK] to find the program
# ======================================================================
def parse_shortcut(data: bytes) -> Tuple[str, str]:
    """(target path, arguments) of a .lnk file's bytes; ("", "") when it has no file behind it
    (a Store app, a web address, a damaged file)."""
    try:
        return _parse_shortcut(data)
    except (struct.error, IndexError, UnicodeDecodeError, ValueError):
        return "", ""


def _parse_shortcut(data: bytes) -> Tuple[str, str]:
    if len(data) < 76 or struct.unpack_from("<I", data)[0] != 0x4C:
        return "", ""
    flags = struct.unpack_from("<I", data, 20)[0]
    has_idlist, has_info, wide = flags & 0x01, flags & 0x02 and not flags & 0x100, flags & 0x80
    pos = 76
    if has_idlist:
        pos += 2 + struct.unpack_from("<H", data, pos)[0]
    target = ""
    if has_info:
        size, header, info_flags, _vol, base, _net, suffix = struct.unpack_from("<7I", data, pos)
        if info_flags & 0x01:                              # on a local disk: base path + the rest
            if header >= 0x24:
                base_w, suffix_w = struct.unpack_from("<2I", data, pos + 28)
                target = _wide(data, pos + base_w) + _wide(data, pos + suffix_w)
            if not target:
                target = _narrow(data, pos + base) + _narrow(data, pos + suffix)
        pos += size
    strings = []
    for bit in (0x04, 0x08, 0x10, 0x20, 0x40):             # name, relative path, folder, arguments, icon
        text = ""
        if flags & bit:
            count = struct.unpack_from("<H", data, pos)[0]
            pos += 2
            length = count * 2 if wide else count
            raw = data[pos:pos + length]
            text = raw.decode("utf-16-le", "replace") if wide else raw.decode("mbcs" if os.name == "nt" else "cp1252",
                                                                              "replace")
            pos += length
        strings.append(text)
    while pos + 8 <= len(data):                            # extra blocks: the path with %variables% in it
        size, signature = struct.unpack_from("<2I", data, pos)
        if size < 8:
            break
        if signature == 0xA0000001 and not target:
            target = _wide(data, pos + 8 + 260)
        pos += size
    return target, strings[3]


def _narrow(data: bytes, at: int) -> str:
    return data[at:data.index(b"\0", at)].decode("mbcs" if os.name == "nt" else "cp1252", "replace")


def _wide(data: bytes, at: int) -> str:
    end = at
    while data[end:end + 2] not in (b"\0\0", b""):
        end += 2
    return data[at:end].decode("utf-16-le")


def read_shortcut(path: str) -> Tuple[str, str]:
    try:
        with open(path, "rb") as fh:
            return parse_shortcut(fh.read(1 << 20))
    except OSError:
        return "", ""


def start_menus() -> List[str]:
    out = []
    for variable in ("APPDATA", "PROGRAMDATA"):              # (the user's own first)
        base = os.environ.get(variable)
        if base:
            out.append(os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs"))
    return out


# ======================================================================
# The registry
# ======================================================================
class Registry:
    """Reading only; a key that isn't there is simply empty."""

    def __init__(self) -> None:
        import winreg
        self._reg = winreg

    def _open(self, root: str, path: str):
        return self._reg.OpenKey(getattr(self._reg, root), path)

    def keys(self, root: str, path: str) -> List[str]:
        out: List[str] = []
        try:
            with self._open(root, path) as key:
                while True:
                    out.append(self._reg.EnumKey(key, len(out)))
        except OSError:
            return out

    def values(self, root: str, path: str) -> Dict[str, str]:
        """{name: text} of a key's values; "" is its default value."""
        out: Dict[str, str] = {}
        try:
            with self._open(root, path) as key:
                i = 0
                while True:
                    name, value, kind = self._reg.EnumValue(key, i)
                    i += 1
                    if kind == self._reg.REG_EXPAND_SZ:
                        value = self._reg.ExpandEnvironmentStrings(value)
                    out[name] = value if isinstance(value, str) else ""
        except OSError:
            return out


def friendly_name(exe: str) -> str:
    """What Windows calls a program ("VLC media player"), from the .exe's own description."""
    try:
        import ctypes
        from ctypes import wintypes
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(size.value)
        by_exe, friendly_app_name = 0x2, 4                    # ASSOCF_OPEN_BYEXENAME, ASSOCSTR_FRIENDLYAPPNAME
        result = ctypes.windll.shlwapi.AssocQueryStringW(by_exe, friendly_app_name, exe, None, buf, ctypes.byref(size))
        return buf.value if result == 0 else ""
    except (AttributeError, OSError, ValueError):
        return ""


class WindowsApps:
    """All programs found, and those suggested for a file type."""

    app_class = WindowsApp

    def __init__(self, registry=None, menus: Optional[Iterable[str]] = None, shortcut=read_shortcut,
                 exists=os.path.isfile, name_of=friendly_name) -> None:
        self._registry = registry
        self._menus = menus
        self._shortcut, self._exists, self._name_of = shortcut, exists, name_of

    @property
    def registry(self):
        if self._registry is None:
            self._registry = Registry()
        return self._registry

    # -- one program ------------------------------------------------------------------------
    def _app(self, command: str, name: str = "") -> Optional[WindowsApp]:
        argv = split_command(ntpath.expandvars(command) if os.name == "nt" else command)
        if not argv:
            return None
        exe = argv[0]
        if not exe.lower().endswith(".exe") or ntpath.basename(exe).lower() in NOT_PROGRAMS or not self._exists(exe):
            return None
        if not name or name.startswith("@"):                  # ("@shell32.dll,-123": a text inside a DLL)
            name = self._name_of(exe) or ntpath.splitext(ntpath.basename(exe))[0]
        line = command if len(argv) > 1 else f'"{exe}" "%1"'
        return WindowsApp(exe.lower(), name, line, exe, ntpath.dirname(exe), ntpath.basename(exe))

    def _registered(self, exe_name: str) -> Optional[WindowsApp]:
        """A program by its file name ("vlc.exe"): from Applications, else App Paths."""
        base = "Applications\\" + exe_name
        info = self.registry.values(HKCR, base)
        if "NoOpenWith" in info:
            return None
        for verb in ("open", "edit", "play", "view"):
            command = self.registry.values(HKCR, rf"{base}\shell\{verb}\command").get("")
            app = self._app(command, info.get("FriendlyAppName", "")) if command else None
            if app is not None:
                return app
        for root in (HKCU, HKLM):
            exe = self.registry.values(root, APP_PATHS + "\\" + exe_name).get("", "").strip().strip('"')
            app = self._app(f'"{exe}"', info.get("FriendlyAppName", "")) if exe else None
            if app is not None:
                return app
        return None

    def _of_type(self, progid: str) -> Optional[WindowsApp]:
        """The program behind a registered file type ("VLC.mkv"). None for Store apps."""
        command = self.registry.values(HKCR, rf"{progid}\shell\open\command").get("")
        if not command:
            return None
        app_info = self.registry.values(HKCR, progid + "\\Application")
        return self._app(command, app_info.get("ApplicationName", ""))

    # -- all of them ------------------------------------------------------------------------
    def read(self) -> List[WindowsApp]:
        """Every program, by name. Slow (a second or so): for a worker thread."""
        found: Dict[str, WindowsApp] = {}
        for menu in (self._menus if self._menus is not None else start_menus()):
            for folder, _dirs, files in os.walk(menu):
                for file in files:
                    stem, ext = os.path.splitext(file)
                    if ext.lower() != ".lnk" or NOT_APPS.search(stem):
                        continue
                    target, arguments = self._shortcut(os.path.join(folder, file))
                    if arguments or not target:
                        continue                          # (a browser's web app, a Store app...: can't take a file)
                    app = self._app(f'"{target}"', stem)
                    if app is not None:
                        found.setdefault(app.id, app)
        reg = self.registry
        names = dict.fromkeys(k for k in reg.keys(HKCR, "Applications"))
        for root in (HKCU, HKLM):
            names.update(dict.fromkeys(reg.keys(root, APP_PATHS)))
        for exe_name in names:
            if NOT_APPS.search(ntpath.splitext(exe_name)[0]):
                continue
            app = self._registered(exe_name)
            if app is None:
                continue
            known = found.get(app.id)
            if known is None:
                found[app.id] = app
            elif len(split_command(app.exec_line)) > 2:       # it says how it wants files: keep that, and the name
                known.exec_line = app.exec_line
        return sorted(found.values(), key=lambda a: a.name.lower())

    def recommended(self, path: str, _mimes=()) -> List[WindowsApp]:
        """The programs Windows suggests for this kind of file, the default one first."""
        ext = ntpath.splitext(path)[1].lower()
        if not ext:
            return []
        reg = self.registry
        progids = [reg.values(HKCU, rf"{FILE_EXTS}\{ext}\UserChoice").get("ProgId", ""), reg.values(HKCR, ext).get("", "")]
        progids += reg.values(HKCU, rf"{FILE_EXTS}\{ext}\OpenWithProgids")
        progids += reg.values(HKCR, rf"{ext}\OpenWithProgids")
        listed = reg.values(HKCU, rf"{FILE_EXTS}\{ext}\OpenWithList")
        exes = [listed[c] for c in listed.get("MRUList", "") if c in listed] + reg.keys(HKCR, rf"{ext}\OpenWithList")
        out: Dict[str, WindowsApp] = {}
        for progid in dict.fromkeys(p for p in progids if p):
            app = self._registered(progid[len("Applications\\"):]) if progid.lower().startswith("applications\\") \
                else self._of_type(progid)
            if app is not None:
                out.setdefault(app.id, app)
        for exe_name in dict.fromkeys(e for e in exes if e.lower().endswith(".exe")):
            app = self._registered(exe_name)
            if app is not None:
                out.setdefault(app.id, app)
        return list(out.values())

    @staticmethod
    def custom(command: str) -> WindowsApp:
        return WindowsApp("custom", command, command, "", command)


def windows_picker(path: str) -> List[str]:
    """The command that shows Windows' own "How do you want to open this file?" (with Store apps)."""
    return ["rundll32.exe", "shell32.dll,OpenAs_RunDLL", path]
