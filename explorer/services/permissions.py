"""
Who may do what with a file: reading it and changing it. No Qt.

Linux, macOS and SFTP servers: the owner, the group, and nine (twelve) bits.

    read(fs, path) -> Access                     the bits, who owns it, rules beyond them (ACLs)
    Change(on, off, uid, gid, inside)            what to switch on and off; everything else stays as it is, so it fits
                                                 several files that differ
    carry_out(fs, paths, change, ...) -> Result  does it; with ``inside``, to all that is in the folders too
    as_admin(paths, change) -> [command]         the same for what isn't yours: asks for the administrator's password

``inside`` is careful with "may be run": a folder needs that bit to be opened, a text file doesn't want it. So
below the chosen folder it is only switched on for folders, and for files that can be run already (chmod's "X").
Links are never followed into.

Windows: the attributes (read-only, hidden...) and a list of rules.

    windows_read(path) -> WindowsAccess          owner, rules, attributes
    windows_commands(paths, change) -> [command] the changes, for Windows' own icacls

Reading asks Windows for the rules as text ("security descriptor definition language"), which ``parse_rules`` takes
apart: that part is plain Python. Changing is left to icacls, which hands rules on to what is in a folder as
Explorer does.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import stat as stat_mod
import struct
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from ..core.formatting import reason
from ..core.platform_info import IS_MAC, IS_WINDOWS, NO_WINDOW
from ..core.tasks import Cancelled

RUN = 0o111
SPECIAL = 0o7000


# ======================================================================
# Linux, macOS, SFTP
# ======================================================================
@dataclass
class Access:
    mode: int                                   # the twelve bits
    uid: int = -1
    gid: int = -1
    owner: str = ""                             # names where they are known, else the numbers
    group: str = ""
    is_dir: bool = False
    is_link: bool = False                       # the bits are those of what it leads to
    rules: List[str] = field(default_factory=list)   # an ACL's further entries: "user bob: read, write"
    yours: bool = True                          # may this user change the bits?

    @property
    def text(self) -> str:
        """"rwxr-xr-x\""""
        return stat_mod.filemode(self.mode | (stat_mod.S_IFDIR if self.is_dir else stat_mod.S_IFREG))[1:]


class Change(NamedTuple):
    on: int = 0
    off: int = 0
    uid: int = -1                               # -1: stays
    gid: int = -1
    inside: bool = False

    @property
    def empty(self) -> bool:
        return not (self.on or self.off) and self.uid < 0 and self.gid < 0


@dataclass
class Result:
    before: List[Tuple[str, bool, int, int, int]] = field(default_factory=list)     # (path, folder?, mode, uid, gid)
    errors: List[str] = field(default_factory=list)
    refused: bool = False                       # some of it isn't yours: an administrator could


def user_name(uid: int) -> str:
    try:
        import pwd
        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError, OverflowError):
        return str(uid)


def group_name(gid: int) -> str:
    try:
        import grp
        return grp.getgrgid(gid).gr_name
    except (ImportError, KeyError, OverflowError):
        return str(gid)


def users() -> List[Tuple[str, int]]:
    """[(name, number)] - people first, then the system's own accounts."""
    try:
        import pwd
        known = {(p.pw_name, p.pw_uid) for p in pwd.getpwall()}
    except ImportError:
        return []
    return sorted(known, key=lambda u: (u[1] != 0 and not 500 <= u[1] < 60000, u[0]))


def groups() -> List[Tuple[str, int]]:
    """[(name, number)] - the ones you are in first."""
    try:
        import grp
        mine = set(os.getgroups()) | {os.getgid()}
        known = {(g.gr_name, g.gr_gid) for g in grp.getgrall()}
    except (ImportError, AttributeError, OSError):
        return []
    return sorted(known, key=lambda g: (g[1] not in mine, g[0]))


def user_id(text: str) -> int:
    """A name or a number somebody typed -> the number. ValueError if there is nobody called that."""
    return _number(text, users(), "user")


def group_id(text: str) -> int:
    return _number(text, groups(), "group")


def _number(text: str, known: List[Tuple[str, int]], what: str) -> int:
    text = text.strip()
    for name, number in known:
        if name == text:
            return number
    if text.isdigit():
        return int(text)
    raise ValueError(f"There is no {what} called “{text}”")


_ACL_WORDS = {1: "owner", 2: "user", 4: "group", 8: "group", 16: "mask", 32: "others"}
_ACL_USER, _ACL_GROUP, _ACL_MASK = 2, 8, 16


def parse_posix_acl(data: bytes) -> List[str]:
    """The rules a Linux ACL has beyond the nine bits, in words."""
    if len(data) < 4 or struct.unpack_from("<I", data)[0] != 2:
        return []
    out, mask = [], 7
    entries = [struct.unpack_from("<HHI", data, at) for at in range(4, len(data) - 7, 8)]
    for tag, perm, _number in entries:
        if tag == _ACL_MASK:
            mask = perm
    for tag, perm, number in entries:
        if tag not in (_ACL_USER, _ACL_GROUP):
            continue
        allowed = perm & mask
        words = ", ".join(w for bit, w in ((4, "read"), (2, "write"), (1, "run")) if allowed & bit) or "nothing"
        name = user_name(number) if tag == _ACL_USER else group_name(number)
        out.append(f"{_ACL_WORDS[tag]} {name}: {words}")
    return out


def read(fs, path: str) -> Access:
    """What ``path`` allows. OSError if it can't be told."""
    if not fs.is_local:
        mode, uid, gid = fs.read_access(path)
        return Access(stat_mod.S_IMODE(mode), uid, gid, str(uid), str(gid), stat_mod.S_ISDIR(mode), stat_mod.S_ISLNK(mode))
    link = os.path.islink(path)
    st = os.stat(path)
    rules: List[str] = []
    if hasattr(os, "getxattr"):
        try:
            rules = parse_posix_acl(os.getxattr(path, "system.posix_acl_access"))
        except OSError:
            pass
    me = os.geteuid() if hasattr(os, "geteuid") else 0
    return Access(stat_mod.S_IMODE(st.st_mode), st.st_uid, st.st_gid, user_name(st.st_uid), group_name(st.st_gid),
                  stat_mod.S_ISDIR(st.st_mode), link, rules, me in (0, st.st_uid))


def new_mode(mode: int, is_dir: bool, change: Change, below: bool = False) -> int:
    """The bits after ``change``. ``below``: in a chosen folder, not chosen itself."""
    on, off = change.on, change.off
    if below and not is_dir:
        on &= ~SPECIAL                          # (they mean something else for files)
        off &= ~SPECIAL
        if not mode & RUN:
            on &= ~RUN
    return (mode & ~off | on) & 0o7777


def carry_out(fs, paths: Iterable[str], change: Change, token=None,
              progress: Callable[[int, str], None] = lambda done, name: None) -> Result:
    """A folder's own bits are set last when something is taken away from them, and first when they are
    given: so that what is in it can be reached all the while."""
    result = Result()
    done = [0]

    def one(path: str, is_dir: bool, below: bool) -> None:
        try:
            mode, uid, gid = fs.read_access(path)
        except OSError as exc:
            result.errors.append(f"{fs.basename(path)}: {reason(exc)}")
            return
        mode = stat_mod.S_IMODE(mode)
        wanted = new_mode(mode, is_dir, change, below)
        own = (change.uid >= 0 and change.uid != uid) or (change.gid >= 0 and change.gid != gid)
        if wanted == mode and not own:
            return
        try:
            if own:                             # (first: the system takes "run as the owner" away when it changes)
                fs.set_owner(path, change.uid, change.gid)
            if wanted != mode or (own and mode & SPECIAL):
                fs.set_mode(path, wanted)
        except OSError as exc:
            result.refused |= isinstance(exc, PermissionError)
            result.errors.append(f"{fs.basename(path)}: {reason(exc)}")
            return
        result.before.append((path, is_dir, mode, uid, gid))

    def tree(path: str) -> None:
        """The folder ``path`` and all in it (a list, not a recursion: any depth works)."""
        opens = bool(change.on & 0o500)
        waiting: List[Tuple[str, bool]] = [(path, False)]
        while waiting:
            if token is not None:
                token.check()
            folder, listed = waiting.pop()
            if not listed:
                if opens:
                    one(folder, True, folder != path)
                else:
                    waiting.append((folder, True))
                try:
                    inside = list(fs.list_dir(folder))
                except OSError as exc:
                    result.refused |= isinstance(exc, PermissionError)
                    result.errors.append(f"{fs.basename(folder)}: {reason(exc)}")
                    inside = []
                for e in inside:
                    if e.is_link:
                        continue
                    if e.is_dir:
                        waiting.append((e.path, False))
                    else:
                        one(e.path, False, True)
                    done[0] += 1
                progress(done[0], fs.basename(folder))
            else:
                one(folder, True, folder != path)

    for path in paths:
        try:
            if token is not None:
                token.check()
            is_dir = fs.is_dir(path)
            if change.inside and is_dir and not _is_link(fs, path):
                tree(path)
            else:
                one(path, is_dir, False)
            done[0] += 1
            progress(done[0], fs.basename(path))
        except Cancelled:
            result.errors.append("Cancelled: what is listed here was changed already")
            break
    return result


def _is_link(fs, path: str) -> bool:
    try:
        return os.path.islink(path) if fs.is_local else fs.stat(path).is_link
    except OSError:
        return False


def put_back(fs, path: str, mode: int, uid: int, gid: int) -> None:
    """Undo: the bits and the owner as they were."""
    now, uid_now, gid_now = fs.read_access(path)
    if uid >= 0 and (uid, gid) != (uid_now, gid_now):
        fs.set_owner(path, uid if uid != uid_now else -1, gid if gid != gid_now else -1)
    if stat_mod.S_IMODE(now) != mode or mode & SPECIAL:
        fs.set_mode(path, mode)


# -- as the administrator --------------------------------------------------------------
def symbolic(change: Change) -> str:
    """For chmod: "u+rw,g-w,o-rwx", with X for "run" below a folder (see the module's description)."""
    parts = []
    for sign, bits in (("+", change.on), ("-", change.off)):
        for who, shift, special in (("u", 6, 0o4000), ("g", 3, 0o2000), ("o", 0, 0o1000)):
            three = bits >> shift & 7
            run = "X" if change.inside and sign == "+" else "x"
            letters = "".join(c for bit, c in ((4, "r"), (2, "w"), (1, run)) if three & bit)
            letters += ("t" if who == "o" else "s") if bits & special else ""
            if letters:
                parts.append(who + sign + letters)
    return ",".join(parts)


# (The names are handed over as arguments, never written into the script.)
_SCRIPT = ('owner=$1; bits=$2; deep=$3; shift 3; '
           'if [ -n "$owner" ]; then chown $deep -h -- "$owner" "$@" || exit 1; fi; '
           'if [ -n "$bits" ]; then chmod $deep -- "$bits" "$@" || exit 1; fi')


def can_ask_admin() -> bool:
    return IS_WINDOWS or IS_MAC or bool(shutil.which("pkexec"))


def as_admin(paths: List[str], change: Change) -> List[str]:
    """The command that does it with the administrator's rights; the system asks for the password."""
    owner = "" if change.uid < 0 and change.gid < 0 else \
        (str(change.uid) if change.uid >= 0 else "") + (f":{change.gid}" if change.gid >= 0 else "")
    words = [owner, symbolic(change), "-R" if change.inside else "", *paths]
    if IS_MAC:
        # AppleScript quotes each argument itself ("quoted form of").
        return ["osascript", "-e", "on run argv", "-e", 'set line to "/bin/sh -c " & quoted form of (item 1 of argv) & " sh"',
                "-e", "repeat with n from 2 to count of argv", "-e", 'set line to line & " " & quoted form of (item n of argv)',
                "-e", "end repeat", "-e", "do shell script line with administrator privileges", "-e", "end run",
                _SCRIPT.replace(" -h --", " -h").replace("$deep --", "$deep"), *words]
    return ["pkexec", "/bin/sh", "-c", _SCRIPT, "sh", *words]


def run_as_admin(command: List[str]) -> None:
    """OSError with what went wrong (also when the password wasn't given)."""
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=600)
    if done.returncode:
        if done.returncode in (126, 127) and command[0] == "pkexec":
            raise OSError("The administrator's password wasn't given")
        raise OSError((done.stderr or "").strip().splitlines()[-1] if (done.stderr or "").strip() else
                      f"It failed (code {done.returncode})")


# ======================================================================
# Windows
# ======================================================================
READ_ONLY, HIDDEN, SYSTEM, ARCHIVE, COMPRESSED, NOT_INDEXED, ENCRYPTED = 0x1, 0x2, 0x4, 0x20, 0x800, 0x2000, 0x4000
CHANGEABLE = READ_ONLY | HIDDEN | SYSTEM | ARCHIVE | NOT_INDEXED

FULL, MODIFY, RUN_READ, READ, WRITE, READ_WRITE, OTHER = "full", "modify", "run", "read", "write", "read_write", "other"
LEVELS = ((FULL, "Full control", "F"), (MODIFY, "Change", "M"), (RUN_READ, "Read and run", "RX"), (READ, "Read", "R"),
          (READ_WRITE, "Read and write", "(R,W)"), (WRITE, "Write", "W"))
LEVEL_WORDS = {key: words for key, words, _l in LEVELS}
_LETTERS = {key: letters for key, _w, letters in LEVELS}

_F_ALL, _F_MODIFY, _F_RX, _F_READ, _F_WRITE = 0x1F01FF, 0x1301BF, 0x1200A9, 0x120089, 0x000116
_RIGHTS = {"FA": _F_ALL, "FR": _F_READ, "FW": 0x120116, "FX": 0x1200A0, "GA": _F_ALL, "GR": _F_READ, "GW": 0x120116, "GX": 0x1200A0,
           "RC": 0x20000, "SD": 0x10000, "WD": 0x40000, "WO": 0x80000, "CC": 0x1, "DC": 0x2, "LC": 0x4, "SW": 0x8, "RP": 0x10,
           "WP": 0x20, "DT": 0x40, "LO": 0x80, "CR": 0x100}
_GENERIC = ((0x10000000, _F_ALL), (0x80000000, _F_READ), (0x40000000, 0x120116), (0x20000000, 0x1200A0))


@dataclass
class Rule:
    sid: str                                    # "S-1-5-32-545", or one of Windows' abbreviations ("BU")
    allow: bool
    level: str                                  # one of LEVELS, or OTHER
    inherited: bool = False                     # it comes from the folder it is in
    only_inside: bool = False                   # it is only for what is in the folder
    name: str = ""

    @property
    def words(self) -> str:
        return LEVEL_WORDS.get(self.level, "Special")


@dataclass
class WindowsAccess:
    owner: str = ""                             # the account's number
    owner_name: str = ""
    rules: List[Rule] = field(default_factory=list)
    inherits: bool = True                       # takes over the rules of the folder it is in
    attributes: int = 0
    is_dir: bool = False


class WindowsChange(NamedTuple):
    on: int = 0                                 # attributes
    off: int = 0
    rules: Tuple[Tuple[str, str, str], ...] = ()     # ("allow" | "deny" | "remove", account's number, level)
    inherit: Optional[bool] = None
    owner: str = ""
    inside: bool = False                        # attributes and owner, for all that is in the folders

    @property
    def empty(self) -> bool:
        return not (self.on or self.off or self.rules or self.owner) and self.inherit is None


def level_of(mask: int) -> str:
    for bit, meaning in _GENERIC:
        if mask & bit:
            mask = mask & ~bit | meaning
    for level, bits in ((FULL, _F_ALL), (MODIFY, _F_MODIFY)):
        if mask & bits == bits:
            return level
    reads, runs, writes = mask & _F_READ == _F_READ, mask & _F_RX == _F_RX, mask & _F_WRITE == _F_WRITE
    if reads and writes:
        return READ_WRITE if not runs else OTHER
    if mask & ~(_F_RX | 0x100000) == 0 and runs:
        return RUN_READ
    if mask & ~(_F_READ | 0x100000) == 0 and reads:
        return READ
    if mask & ~(0x120116) == 0 and writes:
        return WRITE
    return OTHER


def parse_rules(text: str) -> WindowsAccess:
    """"O:BAG:SYD:AI(A;OICIID;FA;;;SY)(D;;0x1200a9;;;BU)" taken apart."""
    out = WindowsAccess()
    owner = re.search(r"O:(S-[\d-]+|[A-Z]{2})", text)
    out.owner = owner.group(1) if owner else ""
    m = re.search(r"D:([A-Z]*)((?:\([^()]*\))*)", text)
    if not m:
        return out
    flags, entries = m.group(1), m.group(2)
    out.inherits = "P" not in flags.replace("NO_ACCESS_CONTROL", "")
    for entry in re.findall(r"\(([^()]*)\)", entries):
        parts = entry.split(";")
        if len(parts) < 6 or parts[0] not in ("A", "D"):
            continue
        kind, inherit, rights, _obj, _from, sid = parts[:6]
        pairs = {inherit[i:i + 2] for i in range(0, len(inherit), 2)}
        if rights.lower().startswith("0x"):
            mask = int(rights, 16)
        else:
            mask = 0
            for i in range(0, len(rights), 2):
                mask |= _RIGHTS.get(rights[i:i + 2], 0)
        out.rules.append(Rule(sid, kind == "A", level_of(mask), "ID" in pairs, "IO" in pairs))
    return out


def merged(rules: List[Rule]) -> List[Rule]:
    """One line for rules that say the same: Windows often keeps two, for a folder and for what is in it."""
    out: Dict[tuple, Rule] = {}
    for r in rules:
        key = (r.sid, r.allow, r.level, r.inherited)
        if key in out:
            out[key].only_inside &= r.only_inside
        else:
            out[key] = Rule(r.sid, r.allow, r.level, r.inherited, r.only_inside, r.name)
    return list(out.values())


def windows_commands(paths: List[str], change: WindowsChange, folders: Iterable[str] = ()) -> List[List[str]]:
    """``folders``: which of ``paths`` are folders; their rules are handed on to what is put into them."""
    folders = set(folders)
    out: List[List[str]] = []
    for path in paths:
        base = ["icacls", path]
        if change.owner:
            out.append(base + ["/setowner", _account(change.owner)] + (["/T", "/C"] if change.inside else []) + ["/L", "/Q"])
        if change.inherit is not None:
            out.append(base + [f"/inheritance:{'e' if change.inherit else 'd'}", "/Q"])      # (d: keeps a copy of the rules)
        for action, sid, level in change.rules:
            who = _account(sid)
            if action == "remove":
                out.append(base + ["/remove", who, "/Q"])
                continue
            hand_on = "(OI)(CI)" if path in folders else ""
            out.append(base + ["/grant:r" if action == "allow" else "/deny", f"{who}:{hand_on}{_LETTERS[level]}", "/Q"])
    return out


def _account(sid: str) -> str:
    return "*" + sid if sid.startswith("S-") else sid


def run_windows(commands: List[List[str]], admin: bool = False) -> None:
    """OSError with what icacls said. ``admin``: all in one go, after Windows has asked whether it may."""
    if not admin:
        for command in commands:
            done = subprocess.run([_tool("icacls.exe"), *command[1:]], capture_output=True, creationflags=NO_WINDOW, timeout=600)
            if done.returncode:
                said = (done.stderr or done.stdout or b"").decode("oem" if IS_WINDOWS else "utf-8", "replace").strip()
                error = OSError(said.splitlines()[-1] if said else f"icacls failed (code {done.returncode})")
                error.refused = done.returncode == 5 or "0x5" in said or "denied" in said.lower()      # type: ignore[attr-defined]
                raise error
        return
    while commands:                                  # (as many at a time as fit one command line: one question each)
        n = len(commands)
        while n > 1 and len(admin_script(commands[:n])) > 8000:
            n //= 2
        _elevated(admin_script(commands[:n]))
        commands = commands[n:]


def _tool(*parts: str) -> str:
    """One of Windows' own programs by its full path: not one of that name that lies about somewhere."""
    return os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", *parts)


def admin_script(commands: List[List[str]]) -> str:
    """For PowerShell. Every word is a 'literal', in which only the quote itself means anything: a file may be
    called "x&calc" or "$(...)", and this runs with the administrator's rights."""
    def literal(word: str) -> str:
        return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", word) + "'"         # (PowerShell takes curly ones for quotes, too)
    return "\n".join(f"& {literal(_tool('icacls.exe'))} {' '.join(literal(w) for w in command[1:])}; if ($LASTEXITCODE) "
                     "{ exit $LASTEXITCODE }" for command in commands)


def _elevated(script: str) -> None:
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    info = SHELLEXECUTEINFOW()
    info.cbSize, info.fMask = ctypes.sizeof(info), 0x40                          # SEE_MASK_NOCLOSEPROCESS
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    info.lpVerb, info.lpFile, info.nShow = "runas", _tool("WindowsPowerShell", "v1.0", "powershell.exe"), 0
    info.lpParameters = f"-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {encoded}"
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        raise OSError("It wasn't allowed")
    kernel32 = ctypes.windll.kernel32
    kernel32.WaitForSingleObject(info.hProcess, 600_000)
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.CloseHandle(info.hProcess)
    if code.value:
        raise OSError(f"icacls failed (code {code.value})")


def set_attributes(path: str, on: int, off: int) -> None:
    import ctypes
    now = os.stat(path, follow_symlinks=False).st_file_attributes
    wanted = (now & CHANGEABLE & ~off | on & CHANGEABLE) or 0x80                  # (0x80: nothing special)
    if not ctypes.windll.kernel32.SetFileAttributesW(path, wanted):
        raise ctypes.WinError()


class _WindowsSecurity:
    """The few questions put to Windows itself."""

    def describe(self, path: str) -> str:
        """The owner and the rules of ``path`` as text."""
        import ctypes
        from ctypes import wintypes
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        found = ctypes.c_void_p()
        error = advapi32.GetNamedSecurityInfoW(ctypes.c_wchar_p(path), 1, 0x1 | 0x4, None, None, None, None,      # file; owner, rules
                                               ctypes.byref(found))
        if error:
            raise ctypes.WinError(error)
        try:
            text = wintypes.LPWSTR()
            if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(found, 1, 0x1 | 0x4, ctypes.byref(text), None):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return text.value or ""
            finally:
                ctypes.windll.kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        finally:
            ctypes.windll.kernel32.LocalFree(found)

    def name_of(self, sid: str) -> str:
        """"BUILTIN\\Users" for "S-1-5-32-545" or "BU" (the number itself when nobody has it any more)."""
        import ctypes
        from ctypes import wintypes
        advapi32 = ctypes.WinDLL("advapi32")
        raw = ctypes.c_void_p()
        if not advapi32.ConvertStringSidToSidW(ctypes.c_wchar_p(sid), ctypes.byref(raw)):
            return sid
        try:
            name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            n, d, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
            if not advapi32.LookupAccountSidW(None, raw, name, ctypes.byref(n), domain, ctypes.byref(d), ctypes.byref(use)):
                return sid
            return f"{domain.value}\\{name.value}" if domain.value and domain.value not in ("BUILTIN", "NT AUTHORITY") else name.value
        finally:
            ctypes.windll.kernel32.LocalFree(raw)

    def sid_of(self, name: str) -> str:
        """The number of the account called ``name``. ValueError if there is none."""
        import ctypes
        from ctypes import wintypes
        advapi32 = ctypes.WinDLL("advapi32")
        raw, domain = ctypes.create_string_buffer(256), ctypes.create_unicode_buffer(256)
        size, d, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
        if not advapi32.LookupAccountNameW(None, ctypes.c_wchar_p(name), raw, ctypes.byref(size), domain, ctypes.byref(d),
                                           ctypes.byref(use)):
            raise ValueError(f"There is no user or group called “{name}”")
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(raw, ctypes.byref(text)):
            raise ValueError(f"“{name}” can't be used")
        try:
            return text.value or ""
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))

    def attributes(self, path: str) -> int:
        return os.stat(path, follow_symlinks=False).st_file_attributes


security = _WindowsSecurity()                   # (the tests put another in its place)


def windows_read(path: str) -> WindowsAccess:
    access = parse_rules(security.describe(path))
    access.attributes = security.attributes(path)
    access.is_dir = os.path.isdir(path)
    names: Dict[str, str] = {}
    for sid in [access.owner] + [r.sid for r in access.rules]:
        if sid and sid not in names:
            names[sid] = security.name_of(sid)
    access.owner_name = names.get(access.owner, "")
    for r in access.rules:
        r.name = names[r.sid]
    access.rules = merged(access.rules)
    return access


def attributes_inside(path: str, token=None) -> Iterable[str]:
    """Everything in a folder (not through links), for attributes."""
    for folder, subs, files in os.walk(path):
        if token is not None:
            token.check()
        subs[:] = [s for s in subs if not os.path.islink(os.path.join(folder, s))]
        for name in subs + files:
            yield os.path.join(folder, name)
