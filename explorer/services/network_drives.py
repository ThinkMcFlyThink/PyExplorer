"""
Windows network drives: a drive letter for a folder on a server ("Z:" = \\\\nas\\media).

    drives()                     every one: connected, or remembered but not connected now
    add(NetDrive, password)      connect it (and remember it for the next sign-in)
    edit(old, new, password)     another letter, folder or login; if the new one fails, the
                                 old one is put back
    remove(drive)                disconnect and forget it - nothing on the server is touched
    connect(drive, ...)          a remembered one that isn't connected

They are Windows' own drives - the ones "net use" and Explorer's "Map network drive" make - so
every program sees them. Nothing is kept by PyExplorer: Windows remembers the drives
(HKEY_CURRENT_USER\\Network) and the logins (Credential Manager).

All calls can be slow (a server that is off): use a worker thread. They raise DriveError, with
words for the code Windows gave. ``api`` makes the Windows calls; the tests put their own there.
"""
from __future__ import annotations

import ctypes
import re
import string
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Tuple

from ..core.platform_info import IS_WINDOWS

DWORD, LPWSTR = ctypes.c_uint32, ctypes.c_wchar_p       # (wintypes.DWORD is 8 bytes off Windows: untestable there)

# What WNetAddConnection2 & co. answer
OK = 0
LOGIN_FAILED = {5, 86, 1244, 1311, 1312, 1326, 1327, 1330, 1331, 1907, 1909, 2202}
IN_USE = {2401, 2404}                                   # files on the drive are open
OTHER_LOGIN = 1219                                      # this server is in use with another user name
NOT_CONNECTED, ALREADY_REMEMBERED = 2250, 1202
MESSAGES = {
    5: "The server refused access: check the user name and password",
    53: "The server was not found: check its name, and that it is switched on",
    55: "The server has no folder shared under that name",
    65: "The server refused access to that folder",
    67: "The server has no folder shared under that name",
    71: "The server accepts no more connections right now",
    85: "That drive letter is already in use",
    86: "The password is wrong",
    1202: "Windows already remembers another folder for that drive letter",
    1203: "The server was not found: check its name, and that it is switched on",
    1208: "Windows could not reach the network",
    1219: "Windows is already connected to this server with another user name, and allows one per server. "
          "Remove the other drives on it first, or use the same login",
    1222: "This computer isn't connected to a network",
    1231: "The server can't be reached from this network",
    1326: "The user name or password is wrong",
    1327: "The server doesn't allow this account (an account without a password, or at this hour)",
    1331: "This account is disabled on the server",
    1909: "This account is locked on the server",
    2202: "That user name isn't valid",
    2401: "Files on this drive are open in a program",
    2404: "This drive is in use by a program",
}


class DriveError(OSError):
    def __init__(self, code: int, text: str = "") -> None:
        super().__init__(text or MESSAGES.get(code) or _windows_words(code))
        self.code = code

    @property
    def login(self) -> bool:
        """Another user name or password may help."""
        return self.code in LOGIN_FAILED

    @property
    def in_use(self) -> bool:
        return self.code in IN_USE

    def __str__(self) -> str:
        return str(self.args[0])


def _windows_words(code: int) -> str:
    words = ctypes.FormatError(code).strip() if IS_WINDOWS else ""
    return f"{words} (error {code})" if words else f"Windows reported error {code}"


@dataclass(frozen=True)
class NetDrive:
    letter: str                  # "Z:"
    remote: str                  # "\\\\nas\\media"
    user: str = ""               # "" = your Windows login (or one Windows has saved for the server)
    reconnect: bool = True       # at every sign-in
    connected: bool = True

    @property
    def root(self) -> str:
        return self.letter + "\\"

    @property
    def server(self) -> str:
        return self.remote.strip("\\").split("\\")[0]

    @property
    def label(self) -> str:
        """As Explorer names them: "media on nas (Z:)"."""
        parts = self.remote.strip("\\").split("\\")
        return f"{parts[-1]} on {parts[0]} ({self.letter})" if len(parts) > 1 else f"{self.remote} ({self.letter})"


# ======================================================================
# Reading what someone typed
# ======================================================================
def clean_remote(text: str) -> str:
    """"//nas/media", "nas\\media", "smb://nas/media" -> \\\\nas\\media. ValueError (in words) if it
    can't be a shared folder."""
    text = text.strip().strip('"')
    text = re.sub(r"^(smb:|file:)(?=//)", "", text, flags=re.IGNORECASE)
    parts = [p for p in re.split(r"[\\/]+", text) if p]
    if not parts or re.match(r"^[A-Za-z]:$", parts[0]):
        raise ValueError("Enter the shared folder as \\\\server\\folder")
    if len(parts) < 2:
        raise ValueError(f"Add the name of the folder shared by {parts[0]}: \\\\{parts[0]}\\folder")
    if any(c in '<>:"|?*' for p in parts[1:] for c in p) or ".." in parts:
        raise ValueError("A folder's name can't contain any of  < > : \" | ? *")
    return "\\\\" + "\\".join(parts)


def free_letters(used) -> List[str]:
    """Letters for a new drive, from Z: backwards as Windows does (A: and B: were floppy disks)."""
    taken = {u[:1].upper() for u in used}
    return [f"{c}:" for c in reversed(string.ascii_uppercase[2:]) if c not in taken]


# ======================================================================
# Windows
# ======================================================================
class NETRESOURCEW(ctypes.Structure):
    _fields_ = [("dwScope", DWORD), ("dwType", DWORD), ("dwDisplayType", DWORD), ("dwUsage", DWORD),
                ("lpLocalName", LPWSTR), ("lpRemoteName", LPWSTR), ("lpComment", LPWSTR), ("lpProvider", LPWSTR)]


class CREDENTIALW(ctypes.Structure):
    _fields_ = [("Flags", DWORD), ("Type", DWORD), ("TargetName", LPWSTR), ("Comment", LPWSTR),
                ("LastWritten", DWORD * 2), ("CredentialBlobSize", DWORD), ("CredentialBlob", ctypes.c_void_p),
                ("Persist", DWORD), ("AttributeCount", DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", LPWSTR), ("UserName", LPWSTR)]


RESOURCETYPE_DISK, CONNECT_UPDATE_PROFILE = 1, 1
CRED_TYPE_DOMAIN_PASSWORD, CRED_PERSIST_ENTERPRISE = 2, 3


class WindowsApi:                                       # pragma: no cover - only runs on Windows
    def add(self, letter: str, remote: str, user: Optional[str], password: Optional[str], remember: bool) -> int:
        resource = NETRESOURCEW(dwType=RESOURCETYPE_DISK, lpLocalName=letter, lpRemoteName=remote)
        call = ctypes.windll.mpr.WNetAddConnection2W
        call.argtypes = [ctypes.POINTER(NETRESOURCEW), LPWSTR, LPWSTR, DWORD]
        return call(ctypes.byref(resource), password, user, CONNECT_UPDATE_PROFILE if remember else 0)

    def cancel(self, letter: str, force: bool) -> int:
        call = ctypes.windll.mpr.WNetCancelConnection2W
        call.argtypes = [LPWSTR, DWORD, ctypes.c_int]
        return call(letter, CONNECT_UPDATE_PROFILE, int(force))

    def remote(self, letter: str) -> str:
        """The folder behind a connected letter. (Windows knows: the server isn't asked.)"""
        size = DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        call = ctypes.windll.mpr.WNetGetConnectionW
        call.argtypes = [LPWSTR, LPWSTR, ctypes.POINTER(DWORD)]
        return buf.value if call(letter, buf, ctypes.byref(size)) == OK else ""

    def connected(self) -> List[str]:
        """The letters Windows has as network drives now."""
        kernel32 = ctypes.windll.kernel32
        mask = kernel32.GetLogicalDrives()
        return [f"{c}:" for i, c in enumerate(string.ascii_uppercase)
                if mask & (1 << i) and kernel32.GetDriveTypeW(f"{c}:\\") == 4]

    def used(self) -> List[str]:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{c}:" for i, c in enumerate(string.ascii_uppercase) if mask & (1 << i)]

    def remembered(self) -> Dict[str, Tuple[str, str]]:
        """{"Z:": (folder, user name)} - those connected again at every sign-in."""
        import winreg
        out: Dict[str, Tuple[str, str]] = {}
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network") as base:
                names = [winreg.EnumKey(base, i) for i in range(winreg.QueryInfoKey(base)[0])]
                for name in names:
                    with winreg.OpenKey(base, name) as key:
                        def value(what: str) -> str:
                            try:
                                found = winreg.QueryValueEx(key, what)[0]     # noqa: B023 - used at once
                            except OSError:
                                return ""
                            return found if isinstance(found, str) else ""    # (no user name: the number 0)
                        if len(name) == 1 and value("RemotePath"):
                            out[name.upper() + ":"] = (value("RemotePath"), value("UserName"))
        except OSError:
            pass
        return out

    def forget(self, letter: str) -> None:
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, "Network\\" + letter[0])
        except OSError:
            pass

    def save_login(self, server: str, user: str, password: str) -> bool:
        """Credential Manager -> Windows credentials, as Explorer's "Remember my credentials" does."""
        secret = password.encode("utf-16-le")
        blob = ctypes.create_string_buffer(secret, len(secret) or 1)
        cred = CREDENTIALW(Type=CRED_TYPE_DOMAIN_PASSWORD, TargetName=server, CredentialBlobSize=len(secret),
                           CredentialBlob=ctypes.cast(blob, ctypes.c_void_p), Persist=CRED_PERSIST_ENTERPRISE,
                           UserName=user)
        call = ctypes.WinDLL("advapi32", use_last_error=True).CredWriteW
        call.argtypes = [ctypes.POINTER(CREDENTIALW), DWORD]
        return bool(call(ctypes.byref(cred), 0))


api = WindowsApi() if IS_WINDOWS else None


def available() -> bool:
    return api is not None


# ======================================================================
def drives() -> List[NetDrive]:
    """Every network drive, by letter: what Windows has now, and what it remembers."""
    if api is None:
        return []
    remembered = api.remembered()
    connected = api.connected()
    out = []
    for letter in sorted(set(remembered) | set(connected)):
        remote, user = remembered.get(letter, ("", ""))
        if letter in connected:
            remote = api.remote(letter) or remote
        if remote:
            out.append(NetDrive(letter, remote, user, letter in remembered, letter in connected))
    return out


def letters_for(drive: Optional[NetDrive] = None) -> List[str]:
    """The letters that can be chosen: the free ones - and the drive's own, first."""
    used = list(api.used()) + list(api.remembered()) if api is not None else []
    free = free_letters(used)
    return [drive.letter] + [f for f in free if f != drive.letter] if drive is not None else free


def add(drive: NetDrive, password: str = "", save_login: bool = False) -> NetDrive:
    """Connect ``drive``. With no password Windows tries the login it has saved for the server, else
    your own (it only looks for a saved one when no user name is given either)."""
    code = api.add(drive.letter, drive.remote, (drive.user or None) if password else None, password or None,
                   drive.reconnect)
    if code != OK:
        raise DriveError(code)
    if save_login and drive.user and password:
        api.save_login(drive.server, drive.user, password)      # (only once the server has accepted it)
    return replace(drive, connected=True)


def connect(drive: NetDrive, user: str = "", password: str = "", save_login: bool = False) -> NetDrive:
    """Connect one Windows remembers (its server was off, or the password changed...)."""
    wanted = replace(drive, user=user or drive.user)
    try:
        return add(wanted, password, save_login)
    except DriveError as exc:
        if exc.code != ALREADY_REMEMBERED or not drive.reconnect:
            raise
    # It is in Windows' list already and stays there: only connect it.
    return replace(add(replace(wanted, reconnect=False), password, save_login), reconnect=True)


def remove(drive: NetDrive, force: bool = False) -> None:
    """Disconnect and forget the letter. Without ``force`` it fails (``in_use``) while files are open."""
    code = api.cancel(drive.letter, force)
    if code not in (OK, NOT_CONNECTED):
        raise DriveError(code)
    if drive.letter in api.remembered():                # (one that wasn't connected can stay in Windows' list)
        api.forget(drive.letter)


def edit(old: NetDrive, new: NetDrive, password: str = "", save_login: bool = False, force: bool = False) -> NetDrive:
    """``old`` becomes ``new``. The old one has to go first: a letter holds one folder, and Windows
    allows one login per server. If the new one can't be connected, the old one comes back."""
    remove(old, force)
    try:
        return add(new, password, save_login)
    except DriveError as exc:
        back = api.add(old.letter, old.remote, None, None, old.reconnect)
        if back != OK:
            raise DriveError(exc.code, f"{exc}.\n\nThe drive as it was could not be connected again either "
                                       f"({DriveError(back)}): {old.letter} {old.remote}") from exc
        raise
