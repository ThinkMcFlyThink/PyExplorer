"""
archives - read, extract and create archives. No Qt.

    kind_of(name)                    which reader handles a file name: "zip" | "tar" | "7z" | "stream" | ""
    opens_as_folder(name)            True for archives a double-click opens like a folder (zip, 7z, rar, tar...)
    read_index(path) -> Index        every file and folder inside (cached while the file is unchanged)
    open_member(path, inner)         a file inside, as a binary stream
    plan_extract(...) -> Plan        what extracting would do, item by item (new, merge, conflict...)
    extract(plan, ...)               do it
    create(sources, target, ...)     make a new archive

Formats
    zip family     Python's zipfile: zip, jar, apk, cbz, epub, docx... anything zip-based
    tar family     Python's tarfile: .tar, .tar.gz / .tgz, .tar.bz2, .tar.xz
    7-Zip family   the 7-Zip program (7z, rar, iso, cab, dmg, wim...), when it is installed
    single files   .gz, .bz2, .xz: one compressed file (shown as a folder that holds it)

Reading a file inside a zip or plain tar is direct. Compressed tars and solid
7z archives can only be read from the start, so the first file read from one
unpacks the whole archive once into a private temporary folder, and every
later read comes from there (unless it is very big: then each read streams).

Extracting never writes outside the destination (names like "../x" or "/etc/x"
are skipped), and plan_extract() decides every item's fate up front, so what the
Extract dialog previews is exactly what happens.

Safety, since an archive can come from anyone:
  * links inside archives are never extracted (a link could point anywhere, and a
    later file "link/x" would then be written THROUGH it);
  * a header claiming a gigabyte-long file name (tar) is refused, not read into memory;
  * passwords reach 7-Zip through its input, never its command line (see _start_7z).
"""
from __future__ import annotations

import atexit
import bz2
import fnmatch
import gzip
import hashlib
import lzma
import os
import re
import shutil
import stat as stat_mod
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, Dict, Iterable, List, Optional, Tuple

from ..core.paths import private_dir, prune
from ..core.platform_info import NO_WINDOW
from ..core.tasks import Cancelled

_WINDOWS = sys.platform.startswith("win")

# -- formats ------------------------------------------------------------------------------
ZIP_EXTS = {"zip", "jar", "war", "ear", "apk", "aab", "xpi", "whl", "nupkg", "vsix", "ipa", "crx", "kmz", "cbz",
            "epub", "docx", "xlsx", "pptx", "odt", "ods", "odp", "sketch"}
TAR_EXTS = {"tar", "tgz", "tbz", "tbz2", "txz", "tlz"}
TAR_DOUBLE = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.lzma")
SEVEN_EXTS = {"7z", "rar", "iso", "cab", "dmg", "wim", "xar", "arj", "lzh", "lha", "cpio", "udf", "vhd", "vhdx",
              "squashfs", "chm", "msi", "deb", "rpm", "cbr", "cb7", "z", "lzma", "zst"}
STREAM_EXTS = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}
# What a double-click opens like a folder. Others (iso, docx, apk...) open in their app as before;
# they can still be browsed with "Open as folder" in the right-click menu.
FOLDER_LIKE = {"zip", "7z", "rar", "cab", "tar", "tgz", "tbz", "tbz2", "txz", "gz", "bz2", "xz", "cbz", "cbr", "cb7"}

SEP = "!/"                       # archive:///home/me/x.zip!/docs/a.txt
CACHE_LIMIT = 2 * 1024 ** 3      # unpack at most this much to read files from compressed tars / solid 7z


_seven: Tuple[float, Optional[str]] = (-1e9, None)


def seven_zip() -> Optional[str]:
    """The 7-Zip program, or None. Looked up at most every 30 s: a lookup costs ~0.1 ms, and
    every 7z / rar / iso name asks (a menu for 10,000 of them would wait a second)."""
    global _seven
    now = time.monotonic()
    if now - _seven[0] > 30:
        _seven = (now, _find_seven_zip())
    return _seven[1]


def _find_seven_zip() -> Optional[str]:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            exe = os.path.join(base, "7-Zip", "7z.exe") if base else ""
            if exe and os.path.isfile(exe):
                return exe
    return None


def _ext(name: str) -> str:
    dot = name.rfind(".")
    return name[dot + 1:].lower() if dot > 0 else ""


def is_tar_name(name: str) -> bool:
    low = name.lower()
    return low.endswith(TAR_DOUBLE) or _ext(low) in TAR_EXTS


def kind_of(name: str) -> str:
    """Which reader handles ``name`` (by its extension): zip | tar | 7z | stream | ""."""
    if is_tar_name(name):
        return "tar"
    ext = _ext(name)
    if ext in ZIP_EXTS:
        return "zip"
    if ext in STREAM_EXTS:
        return "stream"
    if ext in SEVEN_EXTS:
        return "7z" if seven_zip() else ""
    return ""


def opens_as_folder(name: str) -> bool:
    """Does a double-click open this file like a folder?"""
    if not kind_of(name):
        return False
    return is_tar_name(name) or _ext(name) in FOLDER_LIKE


def stem(name: str) -> str:
    """'photos.tar.gz' -> 'photos', 'notes.zip' -> 'notes' (a folder name for "extract to")."""
    low = name.lower()
    for double in TAR_DOUBLE:
        if low.endswith(double):
            return name[:-len(double)] or name
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def clean_name(name: str) -> Optional[str]:
    """An inner path made safe: "/"-separated, no leading "/" or "./", no "..", no drive
    letters. None for a name that would point outside the archive's folder.

    Also refused: parts made only of dots and spaces ("...", ". .": Windows trims trailing
    dots and spaces, which can turn them into ".."), NUL characters, and on Windows a ":"
    anywhere (a drive, or a hidden "alternate data stream" of another file)."""
    if "\0" in name:
        return None
    name = name.replace("\\", "/")
    parts = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if not part.strip(". ") or (len(part) >= 2 and part[1] == ":" and not parts) \
                or (_WINDOWS and ":" in part):
            return None
        parts.append(part)
    return "/".join(parts) if parts else None


# -- what is inside ------------------------------------------------------------------------
@dataclass
class Member:
    name: str                    # inner path, "docs/a.txt" ("" never: that is the archive itself)
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    packed: int = 0
    encrypted: bool = False
    raw: str = ""                # the name as stored (zip/tar), for reading it back
    offset: int = 0              # plain tar: where the file's bytes start

    @property
    def basename(self) -> str:
        return self.name.rsplit("/", 1)[-1]


@dataclass
class Index:
    path: str
    kind: str
    members: Dict[str, Member] = field(default_factory=dict)
    children: Dict[str, List[str]] = field(default_factory=dict)      # folder ("" = top) -> inner paths
    solid: bool = False
    compressed_tar: bool = False
    format: str = ""
    left_out: int = 0            # entries not offered: links, names that would lead outside

    def add(self, member: Member) -> None:
        name = member.name
        if name in self.members:
            if member.is_dir:
                return                               # a folder listed after its files: keep the first
        self.members[name] = member
        parent = name.rsplit("/", 1)[0] if "/" in name else ""
        siblings = self.children.setdefault(parent, [])
        if name not in siblings:
            siblings.append(name)
        if member.is_dir:
            self.children.setdefault(name, [])
        while parent and parent not in self.members:  # folders only implied by file paths
            self.members[parent] = Member(parent, True, mtime=member.mtime)
            self.children.setdefault(parent, [])
            grand = parent.rsplit("/", 1)[0] if "/" in parent else ""
            self.children.setdefault(grand, []).append(parent)
            parent = grand

    def list(self, folder: str = "") -> List[Member]:
        return [self.members[n] for n in self.children.get(folder, [])]

    def walk(self, folder: str = "") -> Iterable[Member]:
        """Every member below ``folder`` (folders before their contents). A loop, not
        recursion: an archive can nest folders thousands deep."""
        stack = [iter(self.children.get(folder, []))]
        while stack:
            name = next(stack[-1], None)
            if name is None:
                stack.pop()
                continue
            m = self.members[name]
            yield m
            if m.is_dir:
                stack.append(iter(self.children.get(name, [])))

    @property
    def files(self) -> int:
        return sum(1 for m in self.members.values() if not m.is_dir)

    @property
    def total_size(self) -> int:
        return sum(m.size for m in self.members.values() if not m.is_dir)

    @property
    def encrypted(self) -> bool:
        return any(m.encrypted for m in self.members.values())


_INDEXES: Dict[tuple, Index] = {}
_INDEX_LOCK = threading.Lock()


def _key(path: str) -> tuple:
    st = os.stat(path)
    return (os.path.abspath(path), st.st_size, st.st_mtime_ns)


def read_index(path: str, token=None) -> Index:
    """What ``path`` holds. Cached until the file changes. Raises OSError if it can't be read."""
    key = _key(path)
    with _INDEX_LOCK:
        cached = _INDEXES.get(key)
    if cached is not None:
        return cached
    kind = kind_of(os.path.basename(path))
    if not kind and zipfile.is_zipfile(path):
        kind = "zip"
    try:
        index = {"zip": _index_zip, "tar": _index_tar, "7z": _index_7z, "stream": _index_stream}[kind](path, token)
    except KeyError:
        raise OSError(f"{os.path.basename(path)}: not an archive PyExplorer can open"
                      + ("" if seven_zip() else " (installing 7-Zip adds 7z, RAR, ISO and more)")) from None
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, lzma.LZMAError, ValueError) as exc:
        raise OSError(f"{os.path.basename(path)} is damaged or not a {kind} archive ({exc})") from exc
    with _INDEX_LOCK:
        if len(_INDEXES) >= 8:
            _INDEXES.pop(next(iter(_INDEXES)))
        _INDEXES[key] = index
    return index


def _check(token) -> None:
    if token is not None and getattr(token, "cancelled", False):
        raise Cancelled()


def _index_zip(path: str, token) -> Index:
    index = Index(path, "zip", format="ZIP")
    with zipfile.ZipFile(path) as zf:
        for n, info in enumerate(zf.infolist()):
            if n % 2000 == 0:
                _check(token)
            name = clean_name(info.filename)
            if name is None:
                continue
            try:
                mtime = time.mktime(info.date_time + (0, 0, -1))
            except (OverflowError, ValueError):
                mtime = 0.0
            index.add(Member(name, info.is_dir(), 0 if info.is_dir() else info.file_size, mtime,
                             info.compress_size, bool(info.flag_bits & 0x1) or info.compress_type == 99,
                             info.filename))
    return index


class SafeTarInfo(tarfile.TarInfo):
    """Python's tarfile reads a long-name or "pax" header whole, whatever size it claims: a
    small .tar.gz claiming a header of a few gigabytes (zeros compress to nothing) would fill
    the memory. Real ones are a few hundred bytes. Use with ``tarfile.open(tarinfo=SafeTarInfo)``."""
    MAX_HEADER = 16 * 1024 * 1024
    _HEADERS = (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK, tarfile.XHDTYPE, tarfile.XGLTYPE,
                tarfile.SOLARIS_XHDTYPE)

    def _proc_member(self, tarfile_):
        if self.type in self._HEADERS and self.size > self.MAX_HEADER:
            raise tarfile.HeaderError(f"a header of {self.size:,} bytes: damaged or not a real archive")
        return super()._proc_member(tarfile_)


def open_tar(path: Optional[str] = None, mode: str = "r:*", fileobj=None) -> tarfile.TarFile:
    """tarfile.open for READING, with the header size check above."""
    return tarfile.open(path, mode, fileobj=fileobj, tarinfo=SafeTarInfo)


def _tar_compression(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(6)
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:3] == b"BZh":
        return "bzip2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "XZ"
    return ""


def _index_tar(path: str, token) -> Index:
    compression = _tar_compression(path)
    index = Index(path, "tar", compressed_tar=bool(compression),
                  format="TAR" + (f" + {compression}" if compression else ""))
    with open_tar(path) as tf:
        for n, info in enumerate(tf):
            if n % 500 == 0:
                _check(token)
            name = clean_name(info.name)
            if name is None or not (info.isfile() or info.isdir()):
                continue                              # links and devices are not offered
            member = Member(name, info.isdir(), info.size if info.isfile() else 0, float(info.mtime), raw=info.name)
            if not compression and info.isfile():
                member.offset = info.offset_data      # plain tar: where the bytes are (read directly)
            index.add(member)
    return index


def _pairs(block: str):
    for line in block.splitlines():
        key, sep, value = line.partition(" = ")
        if sep:
            yield key.strip(), value.strip()


# Linux and macOS show every process's command line to every user (ps, /proc/<pid>/cmdline).
# Windows doesn't show other users' command lines, and its 7-Zip reads a typed password in the
# console's code page: there the password stays a switch.
_PASSWORD_ON_STDIN = not _WINDOWS


def _start_7z(args: List[str], password: str = "", create: bool = False, **popen) -> subprocess.Popen:
    """Start 7-Zip with ``args`` (switches first, then "--" and the names).

    ``password``: given to 7-Zip through its input, as if typed at its prompt - never on its
    command line, where other users of the computer could read it while 7-Zip runs. 7-Zip
    starts in a session of its own, so it can't ask the terminal PyExplorer was started from
    instead. No password: "-p" (an empty one), so 7-Zip never waits for one."""
    exe = seven_zip()
    if not exe:
        raise OSError("7-Zip is not installed")
    at = args.index("--") if "--" in args else len(args)
    piped = bool(password) and _PASSWORD_ON_STDIN
    if not password:
        switch = [] if create else ["-p"]
    elif piped:
        switch = ["-p"] if create else []      # creating: "-p" asks for one; reading asks when it needs it
    else:
        switch = [f"-p{password}"]
    popen.setdefault("stdout", subprocess.PIPE)
    popen.setdefault("stderr", subprocess.PIPE)
    proc = subprocess.Popen([exe] + args[:at] + switch + args[at:],
                            stdin=subprocess.PIPE if piped else subprocess.DEVNULL, creationflags=NO_WINDOW,
                            start_new_session=not _WINDOWS, **popen)
    if piped:
        try:                                    # (some versions ask twice when creating: "Verify")
            proc.stdin.write(((password + "\n") * (2 if create else 1)).encode("utf-8"))
            proc.stdin.close()
        except OSError:                         # it ended already (a broken archive): its error says why
            pass
    return proc


def _follow_7z(proc: subprocess.Popen, token, on_percent: Callable[[int], None]) -> bytes:
    """Wait for 7-Zip (started with "-bsp1"), passing on its "42%" progress; returns what it
    wrote to stderr. Cancelling ``token`` kills it."""
    err_chunks: List[bytes] = []
    reader = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True)
    reader.start()
    try:
        buf = b""
        while True:
            chunk = proc.stdout.read1(256) if hasattr(proc.stdout, "read1") else proc.stdout.read(256)
            if not chunk:
                break
            buf = (buf + chunk)[-64:]
            found = _PERCENT.findall(buf)
            if found:
                on_percent(min(100, int(found[-1])))
            if token is not None and getattr(token, "cancelled", False):
                raise Cancelled()
        proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    reader.join(timeout=5)
    return b"".join(err_chunks)


def _run_7z(args: List[str], token=None, timeout: float = 300.0) -> str:
    proc = _start_7z(args)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if token is not None and getattr(token, "cancelled", False):
                    raise Cancelled()
                if time.monotonic() > deadline:
                    raise OSError("7-Zip took too long")
    except BaseException:
        proc.kill()
        proc.communicate()
        raise
    text = out.decode("utf-8", "replace")
    if proc.returncode not in (0, 1):                   # 1 = warnings
        message = (err.decode("utf-8", "replace").strip() or text.strip()).splitlines()
        raise OSError(_seven_error(message))
    return text


def _seven_error(lines: List[str]) -> str:
    for line in lines:
        low = line.lower()
        if "wrong password" in low or "can not open encrypted archive" in low:
            return "the archive is password-protected"
        if line.startswith("ERROR:") or "can not open" in low or "is not archive" in low:
            return line.replace("ERROR: ", "").strip()
    return lines[-1] if lines else "7-Zip failed"


def _is_link_7z(item: Dict[str, str]) -> bool:
    """A link, by 7-Zip's listing: "Symbolic Link = target" (tar, rar...) or a Unix mode
    starting with "l" in Attributes ("A lrwxrwxrwx")."""
    if item.get("Symbolic Link") or item.get("Hard Link") or item.get("Link"):
        return True
    return any(len(t) == 10 and t[0] == "l" for t in item.get("Attributes", "").split())


def _index_7z(path: str, token) -> Index:
    text = _run_7z(["l", "-slt", "-sccUTF-8", "--", path], token)     # (no password: "-p", no prompt)
    head, _, body = text.partition("\n----------\n")
    props = dict(_pairs(head.split("\n--\n", 1)[-1]))
    index = Index(path, "7z", solid=props.get("Solid") == "+", format=props.get("Type", "").upper())
    for n, block in enumerate(body.split("\n\n")):
        if n % 2000 == 0:
            _check(token)
        item = dict(_pairs(block))
        name = clean_name(item.get("Path", ""))
        if name is None or _is_link_7z(item):
            index.left_out += bool(item.get("Path"))  # links are not offered (as with tar)
            continue
        is_dir = item.get("Folder") == "+" or item.get("Attributes", "")[:1] == "D"
        mtime = 0.0
        modified = item.get("Modified", "")
        if modified:
            try:
                mtime = time.mktime(time.strptime(modified[:19], "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                pass
        index.add(Member(name, is_dir, 0 if is_dir else _int(item.get("Size")), mtime,
                         _int(item.get("Packed Size")), item.get("Encrypted") == "+", item.get("Path", "")))
    return index


def _int(text) -> int:
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0


def _index_stream(path: str, token) -> Index:
    """.gz / .bz2 / .xz: one file. Its name: the archive's, without the extension."""
    name = os.path.basename(path)
    inner = name[:name.rfind(".")] or name
    size = 0
    if _ext(name) == "gz":
        with open(path, "rb") as fh:                 # the original size is in the last 4 bytes (mod 4 GB)
            fh.seek(0, os.SEEK_END)
            if fh.tell() >= 18:
                fh.seek(-4, os.SEEK_END)
                size = int.from_bytes(fh.read(4), "little")
    index = Index(path, "stream", format=_ext(name))
    index.add(Member(inner, False, size, os.stat(path).st_mtime, raw=inner))
    return index


# -- reading a file inside -------------------------------------------------------------------
class _Slice:
    """Bytes ``offset .. offset + size`` of a file, as a read-only stream (a member of a plain tar)."""

    def __init__(self, path: str, offset: int, size: int) -> None:
        self._fh = open(path, "rb")
        self._fh.seek(offset)
        self._left = size

    def read(self, n: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        n = self._left if n is None or n < 0 else min(n, self._left)
        data = self._fh.read(n)
        self._left -= len(data)
        return data

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class _Closing:
    """A stream that also closes what it came from (the ZipFile, the 7-Zip process)."""

    def __init__(self, stream, *owners) -> None:
        self._stream = stream
        self._owners = owners

    def read(self, n: int = -1) -> bytes:
        return self._stream.read(n)

    def close(self) -> None:
        try:
            self._stream.close()
        finally:
            for owner in self._owners:
                try:
                    if isinstance(owner, subprocess.Popen):
                        owner.kill()
                        owner.wait()
                    else:
                        owner.close()
                except Exception:  # noqa: BLE001
                    pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def open_member(path: str, inner: str, password: str = "") -> BinaryIO:
    """A file inside the archive, as a stream. Raises OSError (IsADirectoryError for a folder)."""
    index = read_index(path)
    member = index.members.get(inner)
    if member is None:
        raise FileNotFoundError(f"{inner} is not in {os.path.basename(path)}")
    if member.is_dir:
        raise IsADirectoryError(inner)
    if index.kind == "zip":
        zf = zipfile.ZipFile(path)
        info = zf.getinfo(member.raw)
        if member.encrypted and not password:
            zf.close()
            raise PermissionError(f"{member.basename} is password-protected: extract it with its password")
        if info.compress_type == 99:                  # AES: only 7-Zip reads it
            zf.close()
            return _stream_7z(path, member, password)
        try:
            return _Closing(zf.open(info, pwd=password.encode() if password else None), zf)
        except (RuntimeError, NotImplementedError) as exc:
            zf.close()
            raise OSError(f"{member.basename}: {exc}") from exc
    if index.kind == "stream":
        return STREAM_EXTS[_ext(path)](path, "rb")
    if index.kind == "tar" and not index.compressed_tar:
        return _Slice(path, member.offset, member.size)
    if member.encrypted and not password:
        raise PermissionError(f"{member.basename} is password-protected: extract it with its password")
    # Compressed tar / solid 7z: unpack once, then read from there (unless it is huge).
    if (index.kind == "tar" or index.solid) and index.total_size <= CACHE_LIMIT:
        return open(os.path.join(unpacked_copy(path, password), *inner.split("/")), "rb")
    if index.kind == "tar":
        tf = open_tar(path)
        stream = tf.extractfile(member.raw)
        if stream is None:
            tf.close()
            raise OSError(f"{inner} can't be read")
        return _Closing(stream, tf)
    return _stream_7z(path, member, password)


def _stream_7z(path: str, member: Member, password: str = "") -> BinaryIO:
    proc = _start_7z(["e", "-so", "-spd", "-sccUTF-8", "--", path, member.raw or member.name], password,
                     stderr=subprocess.DEVNULL)
    return _Closing(proc.stdout, proc)


# -- the private unpacked copies (compressed tar / solid 7z) ----------------------------------
_cache_root: Optional[str] = None
_CACHE_LOCKS: Dict[str, threading.Lock] = {}
_CACHE_LOCKS_LOCK = threading.Lock()


def _cache_folder() -> str:
    """This run's folder of unpacked copies: made on first use in the user's private
    temporary folder (core/paths.py), removed when PyExplorer quits. Copies a crashed run
    left behind go after a day."""
    global _cache_root
    with _CACHE_LOCKS_LOCK:
        if _cache_root is None or not os.path.isdir(_cache_root):
            parent = private_dir("archives")
            prune(parent, older_than=24 * 3600)
            _cache_root = tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=parent)
        return _cache_root


def unpacked_copy(path: str, password: str = "") -> str:
    """A folder holding everything in the archive (made once, removed when PyExplorer quits)."""
    key = hashlib.sha1(repr(_key(path)).encode()).hexdigest()[:16]
    folder = os.path.join(_cache_folder(), key)
    with _CACHE_LOCKS_LOCK:
        lock = _CACHE_LOCKS.setdefault(key, threading.Lock())
    with lock:
        if os.path.isdir(folder):
            return folder
        partial = folder + ".partial"
        shutil.rmtree(partial, ignore_errors=True)
        plan = plan_extract(read_index(path), partial, exists=lambda p: False)
        extract(plan, password=password)
        os.replace(partial, folder)
        return folder


def forget_unpacked() -> None:
    if _cache_root:
        shutil.rmtree(_cache_root, ignore_errors=True)


atexit.register(forget_unpacked)


# -- extracting ---------------------------------------------------------------------------------
NEW, MERGE, REPLACE, SKIP, RENAME, ASK = "new", "merge", "replace", "skip", "rename", "ask"
POLICIES = (ASK, REPLACE, SKIP, RENAME)


@dataclass
class PlanItem:
    member: Member
    rel: str                     # where it goes, relative to the destination ("docs/a.txt")
    status: str                  # NEW | MERGE (a folder that exists) | REPLACE | SKIP | RENAME | ASK
    exists: bool = False


@dataclass
class Plan:
    index: Index
    dest: str                    # the folder the items go into (already includes "into a new folder")
    items: List[PlanItem] = field(default_factory=list)
    policy: str = ASK

    def count(self, status: str, dirs: Optional[bool] = None) -> int:
        return sum(1 for i in self.items if i.status == status and (dirs is None or i.member.is_dir == dirs))

    @property
    def conflicts(self) -> int:
        return sum(1 for i in self.items if i.exists and not i.member.is_dir)

    @property
    def bytes_to_write(self) -> int:
        return sum(i.member.size for i in self.items if not i.member.is_dir and i.status != SKIP)


def _free_name(rel: str, taken: Callable[[str], bool]) -> str:
    folder, _, name = rel.rpartition("/")
    stem_, ext = os.path.splitext(name)
    if stem_.startswith(".") and not ext:
        stem_, ext = name, ""
    n = 2
    while True:
        candidate = f"{stem_} ({n}){ext}"
        full = f"{folder}/{candidate}" if folder else candidate
        if not taken(full):
            return full
        n += 1


def plan_extract(index: Index, dest: str, roots: Optional[List[str]] = None, base: str = "",
                 policy: str = ASK, exists: Optional[Callable[[str], bool]] = None, token=None) -> Plan:
    """What extracting ``roots`` (inner paths; None = everything) into ``dest`` would do.
    ``base``: the archive folder the roots are in - it is left out of the target paths
    (extracting "docs/a.txt" from inside "docs" makes "a.txt", not "docs/a.txt").
    ``exists(path)`` says whether something is already there (default: on this disk)."""
    exists = exists or os.path.lexists
    plan = Plan(index, dest, policy=policy)
    prefix = base.strip("/") + "/" if base.strip("/") else ""
    if roots is None:
        chosen = list(index.walk(base.strip("/")))
    else:
        chosen = []
        for root in roots:
            m = index.members.get(root)
            if m is None:
                continue
            chosen.append(m)
            if m.is_dir:
                chosen.extend(index.walk(root))
    taken: Dict[str, bool] = {}

    def there(rel: str) -> bool:
        if rel not in taken:
            taken[rel] = exists(os.path.join(dest, *rel.split("/")))
        return taken[rel]

    renamed_dirs: Dict[str, str] = {}
    for n, m in enumerate(chosen):
        if n % 2000 == 0:
            _check(token)
        rel = m.name[len(prefix):] if prefix and m.name.startswith(prefix) else m.name
        for old, new in renamed_dirs.items():            # inside a folder that was itself moved aside
            if rel.startswith(old + "/"):
                rel = new + rel[len(old):]
                break
        if not rel:
            continue
        on_disk = there(rel)
        if m.is_dir:
            status = MERGE if on_disk else NEW
        elif not on_disk:
            status = NEW
        elif policy == RENAME:
            new = _free_name(rel, there)
            taken[new] = True
            status, rel = RENAME, new
        else:
            status = policy                               # REPLACE / SKIP / ASK
        taken[rel] = True
        plan.items.append(PlanItem(m, rel, status, on_disk))
    return plan


@dataclass
class Result:
    files: int = 0
    folders: int = 0
    skipped: int = 0
    replaced: int = 0
    renamed: int = 0
    errors: List[str] = field(default_factory=list)
    created: List[str] = field(default_factory=list)    # top-level items made in the destination


def extract(plan: Plan, password: str = "", token=None,
            progress: Optional[Callable[[int, int, str], None]] = None,
            ask: Optional[Callable[[PlanItem], Tuple[str, bool]]] = None) -> Result:
    """Carry out ``plan``. ``progress(done_bytes, total_bytes, name)``. ``ask(item) -> (choice,
    apply_to_all)`` decides ASK items (choice: replace | skip | rename | cancel)."""
    result = Result()
    total = max(1, plan.bytes_to_write)
    done = [0]
    answer = {"all": None}

    def report(name: str) -> None:
        if progress is not None:
            progress(min(done[0], total), total, name)

    def decide(item: PlanItem) -> Optional[str]:
        """The final relative path for a file, or None to skip it."""
        status = item.status
        if status == ASK:
            choice = answer["all"]
            if choice is None:
                choice, apply_all = ask(item) if ask is not None else (SKIP, True)
                if apply_all:
                    answer["all"] = choice
            if choice == "cancel":
                raise Cancelled()
            status = {"overwrite": REPLACE, "keep both": RENAME}.get(choice, choice)
            if status == RENAME:
                item.rel = _free_name(item.rel, lambda r: os.path.lexists(os.path.join(plan.dest, *r.split("/"))))
        if status == SKIP:
            result.skipped += 1
            return None
        if status == REPLACE:
            result.replaced += 1
        elif status == RENAME:
            result.renamed += 1
        return item.rel

    os.makedirs(plan.dest, exist_ok=True)
    tops = set()
    index = plan.index
    if index.kind == "7z" or (index.kind == "zip" and _zip_needs_7z(plan)):
        _extract_with_7z(plan, password, token, report, decide, result, done, tops)
    else:
        _extract_with_python(plan, password, token, report, decide, result, done, tops)
    result.created = sorted(os.path.join(plan.dest, t) for t in tops)
    return result


def _zip_needs_7z(plan: Plan) -> bool:
    """AES-encrypted zip entries: Python can't decrypt them, 7-Zip can."""
    encrypted = [i.member for i in plan.items if i.member.encrypted]
    if not encrypted or not seven_zip():
        return False
    try:
        with zipfile.ZipFile(plan.index.path) as zf:
            return any(zf.getinfo(m.raw).compress_type == 99 for m in encrypted)
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def _target(plan: Plan, rel: str) -> str:
    return os.path.join(plan.dest, *rel.split("/"))


def _write(stream, target: str, token, done: list, report, name: str) -> None:
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    partial = target + ".pyx-part"
    try:
        with open(partial, "wb") as out:
            while True:
                _check(token)
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done[0] += len(chunk)
                report(name)
        if os.path.isdir(target) and not os.path.islink(target):
            raise IsADirectoryError(f"{target} is a folder")
        os.replace(partial, target)
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise


def _extract_with_python(plan: Plan, password: str, token, report, decide, result: Result, done: list,
                         tops: set) -> None:
    index = plan.index
    items = plan.items
    if index.kind == "tar" and index.compressed_tar:
        by_raw = {i.member.raw: i for i in items}
        with open_tar(index.path, "r|*") as tf:              # one pass, in the archive's order
            for info in tf:
                item = by_raw.get(info.name)
                if item is None:
                    continue
                _extract_item(plan, item, lambda i=info: tf.extractfile(i), token, report, decide, result,
                              done, tops)
        _make_dirs(plan, items, result, tops)
        return
    zf = zipfile.ZipFile(index.path) if index.kind == "zip" else None
    pwd = password.encode() if password else None
    try:
        for item in items:
            m = item.member
            if m.is_dir:
                continue
            if zf is not None:
                opener = (lambda m=m: zf.open(zf.getinfo(m.raw), pwd=pwd))
            elif index.kind == "stream":
                opener = (lambda: STREAM_EXTS[_ext(index.path)](index.path, "rb"))
            else:
                opener = (lambda m=m: _Slice(index.path, m.offset, m.size))
            _extract_item(plan, item, opener, token, report, decide, result, done, tops)
    finally:
        if zf is not None:
            zf.close()
    _make_dirs(plan, items, result, tops)


def _extract_item(plan: Plan, item: PlanItem, opener, token, report, decide, result: Result, done: list,
                  tops: set) -> None:
    if item.member.is_dir:
        return
    _check(token)
    rel = decide(item)
    if rel is None:
        done[0] += item.member.size
        return
    target = _target(plan, rel)
    try:
        stream = opener()
        if stream is None:
            raise OSError("can't be read")
        with stream:
            _write(stream, target, token, done, report, item.member.basename)
        if item.member.mtime:
            os.utime(target, (item.member.mtime, item.member.mtime))
        result.files += 1
        tops.add(rel.split("/", 1)[0])
    except Cancelled:
        raise
    except RuntimeError as exc:                     # zipfile: "password required" / "Bad password"
        result.errors.append(f"{item.member.name}: needs the right password ({exc})")
    except OSError as exc:
        result.errors.append(f"{item.member.name}: {exc.strerror or exc}")


def _make_dirs(plan: Plan, items: List[PlanItem], result: Result, tops: set) -> None:
    for item in items:
        if item.member.is_dir:
            target = _target(plan, item.rel)
            if not os.path.isdir(target):
                try:
                    os.makedirs(target, exist_ok=True)
                    result.folders += 1
                except OSError as exc:
                    result.errors.append(f"{item.member.name}: {exc.strerror or exc}")
                    continue
            if item.member.mtime:
                try:
                    os.utime(target, (item.member.mtime, item.member.mtime))
                except OSError:
                    pass
            tops.add(item.rel.split("/", 1)[0])


_PERCENT = re.compile(rb"(\d{1,3})%")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _extract_with_7z(plan: Plan, password: str, token, report, decide, result: Result, done: list,
                     tops: set) -> None:
    """7-Zip unpacks into a hidden folder inside the destination (same drive), then each item
    is moved into place by the plan - so conflicts are handled exactly as previewed."""
    if not seven_zip():
        raise OSError("7-Zip is not installed")
    staging = tempfile.mkdtemp(prefix=".pyexplorer-extract-", dir=plan.dest)
    staging_real = os.path.realpath(staging)
    try:
        # Everything: no list of names needed - unless the archive holds entries left out of
        # the index (links...), which 7-Zip must not be asked to make at all.
        everything = len(plan.items) >= len(plan.index.members) and not plan.index.left_out
        args = ["x", "-y", "-spd", "-sccUTF-8", "-bsp1", "-bb0", f"-o{staging}"]
        if not everything:
            list_file = os.path.join(staging, ".list")
            with open(list_file, "w", encoding="utf-8") as fh:
                for item in plan.items:
                    if not item.member.is_dir:
                        fh.write((item.member.raw or item.member.name) + "\n")
            args += ["-scsUTF-8", f"-i@{list_file}", "--", plan.index.path]     # (after "--", "@list" is a name)
        else:
            args += ["--", plan.index.path]
        total = max(1, plan.bytes_to_write)

        def unpacking(percent: int) -> None:                    # unpacking is the first half
            done[0] = total * percent // 100 // 2
            report("")

        proc = _start_7z(args, password)
        err = _follow_7z(proc, token, unpacking)
        if proc.returncode not in (0, 1):
            raise OSError(_seven_error(err.decode("utf-8", "replace").strip().splitlines()))
        # Move each file into place (renames: instant).
        half = total // 2
        moved = 0
        for item in plan.items:
            if item.member.is_dir:
                continue
            _check(token)
            source = os.path.join(staging, *item.member.name.split("/"))
            if not os.path.lexists(source):
                result.errors.append(f"{item.member.name}: was not extracted (wrong password?)")
                continue
            # Never a link, and never through one: a link in the archive ("d" -> ~/.ssh) followed
            # by "d/key" would otherwise make this move one of YOUR files into the destination.
            if os.path.islink(source) or not _inside(os.path.realpath(os.path.dirname(source)), staging_real):
                result.errors.append(f"{item.member.name}: a link - links are not extracted")
                continue
            rel = decide(item)
            moved += item.member.size
            done[0] = half + moved * (total - half) // total
            if rel is None:
                continue
            target = _target(plan, rel)
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.isdir(target) and not os.path.islink(target):
                    raise IsADirectoryError(f"{target} is a folder")
                os.replace(source, target)
                result.files += 1
                tops.add(rel.split("/", 1)[0])
                report(item.member.basename)
            except OSError as exc:
                result.errors.append(f"{item.member.name}: {exc.strerror or exc}")
        _make_dirs(plan, plan.items, result, tops)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# -- creating ------------------------------------------------------------------------------
FORMATS = {                # id -> (label, extension, needs 7-Zip)
    "zip": ("ZIP", ".zip", False),
    "7z": ("7z", ".7z", True),
    "tar.gz": ("TAR + gzip", ".tar.gz", False),
    "tar.xz": ("TAR + XZ", ".tar.xz", False),
    "tar.bz2": ("TAR + bzip2", ".tar.bz2", False),
    "tar": ("TAR (not compressed)", ".tar", False),
}
LEVELS = [(0, "Store (no compression)"), (1, "Fastest"), (3, "Fast"), (5, "Normal"), (7, "Maximum"), (9, "Ultra")]


@dataclass
class CreateOptions:
    fmt: str = "zip"
    level: int = 5
    password: str = ""
    encrypt_names: bool = False          # 7z: hide the file names too
    split_mb: int = 0                    # 7-Zip: volumes of this many MB (0 = one file)
    exclude: List[str] = field(default_factory=list)    # name patterns: "*.tmp", ".git", "node_modules"
    include_hidden: bool = True
    solid: bool = True                   # 7z


def needs_7zip(options: CreateOptions) -> bool:
    return FORMATS.get(options.fmt, ("", "", False))[2] or bool(options.password) or options.split_mb > 0


def _hidden(name: str, full: str) -> bool:
    if name.startswith("."):
        return True
    if sys.platform.startswith("win"):
        try:
            return bool(os.stat(full).st_file_attributes & stat_mod.FILE_ATTRIBUTE_HIDDEN)
        except (OSError, AttributeError):
            return False
    return False


def gather(sources: List[str], options: CreateOptions, token=None) -> List[Tuple[str, str, bool, int]]:
    """Every (full path, name in the archive, is folder, size) to pack. Each source keeps its own
    name at the top of the archive; excluded and (optionally) hidden items are left out."""
    out: List[Tuple[str, str, bool, int]] = []

    def skip(name: str, full: str) -> bool:
        if not options.include_hidden and _hidden(name, full):
            return True
        return any(fnmatch.fnmatch(name, pat) for pat in options.exclude if pat)

    for src in sources:
        src = os.path.abspath(src)
        top = os.path.basename(src.rstrip("/\\")) or src
        if skip(top, src):
            continue
        if not os.path.isdir(src):
            out.append((src, top, False, os.path.getsize(src)))
            continue
        out.append((src, top, True, 0))
        for folder, dirs, files in os.walk(src):
            _check(token)
            rel_folder = os.path.relpath(folder, src)
            prefix = top if rel_folder == "." else top + "/" + rel_folder.replace(os.sep, "/")
            dirs[:] = sorted(d for d in dirs if not skip(d, os.path.join(folder, d)))
            for d in dirs:
                out.append((os.path.join(folder, d), f"{prefix}/{d}", True, 0))
            for name in sorted(files):
                full = os.path.join(folder, name)
                if skip(name, full) or os.path.islink(full) and not os.path.exists(full):
                    continue
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                out.append((full, f"{prefix}/{name}", False, size))
    return out


class _Counting:
    """A file that reports how much has been read (for progress)."""

    def __init__(self, fh, on_read) -> None:
        self._fh = fh
        self._on_read = on_read

    def read(self, n: int = -1) -> bytes:
        data = self._fh.read(n)
        if data:
            self._on_read(len(data))
        return data


def create(sources: List[str], target: str, options: CreateOptions, token=None,
           progress: Optional[Callable[[int, int, str], None]] = None) -> Result:
    """Pack ``sources`` into the new archive ``target``. Written under a temporary name and
    renamed at the end, so a cancelled or failed archive never looks finished."""
    result = Result()
    items = gather(sources, options, token)
    total = max(1, sum(size for _f, _a, is_dir, size in items if not is_dir))
    done = [0]

    def advance(n: int, name: str = "") -> None:
        done[0] += n
        _check(token)
        if progress is not None:
            progress(min(done[0], total), total, name)

    if needs_7zip(options):
        _create_with_7z(sources, target, options, token, total, done, progress, result, items)
        return result
    partial = target + ".pyx-part"
    try:
        if options.fmt == "zip":
            method = zipfile.ZIP_STORED if options.level == 0 else zipfile.ZIP_DEFLATED
            kwargs = {} if options.level == 0 else {"compresslevel": max(1, min(9, options.level))}
            with zipfile.ZipFile(partial, "w", compression=method, allowZip64=True, **kwargs) as zf:
                for full, arc, is_dir, size in items:
                    try:
                        if is_dir:
                            zf.write(full, arc + "/")
                            result.folders += 1
                            continue
                        info = zipfile.ZipInfo.from_file(full, arc)
                        info.compress_type = method
                        if kwargs:                                   # (zf.open() ignores the ZipFile's level)
                            attr = "compress_level" if hasattr(info, "compress_level") else "_compresslevel"
                            setattr(info, attr, kwargs["compresslevel"])     # (renamed in Python 3.13)
                        with open(full, "rb") as src, zf.open(info, "w", force_zip64=size > 2 ** 31) as dst:
                            while True:
                                chunk = src.read(1024 * 1024)
                                if not chunk:
                                    break
                                dst.write(chunk)
                                advance(len(chunk), os.path.basename(arc))
                        result.files += 1
                    except (OSError, ValueError) as exc:
                        result.errors.append(f"{full}: {getattr(exc, 'strerror', None) or exc}")
        else:
            compression = options.fmt.split(".", 1)[1] if "." in options.fmt else ""
            mode = "w:" + compression if compression else "w"
            kwargs = {}
            if compression in ("gz", "bz2"):
                kwargs["compresslevel"] = max(1, min(9, options.level or 1))
            elif compression == "xz":
                kwargs["preset"] = max(0, min(9, options.level))
            with tarfile.open(partial, mode, **kwargs) as tf:
                for full, arc, is_dir, size in items:
                    try:
                        info = tf.gettarinfo(full, arc)
                        if is_dir:
                            tf.addfile(info)
                            result.folders += 1
                        elif info.isfile():
                            with open(full, "rb") as src:
                                tf.addfile(info, _Counting(src, lambda n, a=arc: advance(n, os.path.basename(a))))
                            result.files += 1
                        elif info.issym():
                            tf.addfile(info)
                    except OSError as exc:
                        result.errors.append(f"{full}: {exc.strerror or exc}")
        os.replace(partial, target)
        result.created = [target]
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
    return result


def _create_with_7z(sources: List[str], target: str, options: CreateOptions, token, total: int, done: list,
                    progress, result: Result, items) -> None:
    exe = seven_zip()
    if not exe:
        raise OSError("This needs 7-Zip (for the 7z format, passwords or splitting). Install 7-Zip, "
                      "or choose ZIP without a password.")
    kind = "7z" if options.fmt == "7z" else "zip" if options.fmt == "zip" else None
    if kind is None:
        raise OSError("Passwords and splitting work with ZIP and 7z archives only")
    folder = os.path.dirname(os.path.abspath(sources[0]))
    names = [os.path.relpath(os.path.abspath(s), folder) for s in sources]
    excluding = any(options.exclude) or not options.include_hidden
    # 7-Zip reads "*" and "?" in the names it is given as wildcards: a file called "*" would
    # pack its whole folder. "-spd" takes names literally - but it also stops the "leave out"
    # patterns from working, so the two can't be combined.
    literal = any(c in name for name in names for c in "*?")
    if literal and excluding:
        raise OSError("7-Zip can't leave items out while packing a name with * or ? in it: "
                      "turn off the exclusions (and include hidden items), or rename that item")
    partial_dir = tempfile.mkdtemp(prefix=".pyexplorer-pack-", dir=os.path.dirname(os.path.abspath(target)))
    partial = os.path.join(partial_dir, os.path.basename(target))
    args = ["a", f"-t{kind}", f"-mx={options.level}", "-y", "-bsp1", "-bb0", "-sccUTF-8", "-ssw"]
    if literal:
        args.append("-spd")
    if options.password:
        if kind == "7z" and options.encrypt_names:
            args.append("-mhe=on")
        if kind == "zip":
            args.append("-mem=AES256")
    if options.split_mb > 0:
        args.append(f"-v{int(options.split_mb)}m")
    if kind == "7z":
        args.append("-ms=on" if options.solid else "-ms=off")
    for pattern in options.exclude:
        if pattern:
            args.append(f"-xr!{pattern}")
    if not options.include_hidden:
        args.append("-xr!.*")
    args += ["--", partial] + names

    def packing(percent: int) -> None:
        if progress is not None:
            progress(total * percent // 100, total, "")

    try:
        proc = _start_7z(args, options.password, create=True, cwd=folder)
        err = _follow_7z(proc, token, packing)
        if proc.returncode not in (0, 1):
            raise OSError(_seven_error(err.decode("utf-8", "replace").strip().splitlines()))
        made = sorted(os.listdir(partial_dir))
        if not made:
            raise OSError("7-Zip made no archive")
        result.created = []
        for name in made:
            final = os.path.join(os.path.dirname(os.path.abspath(target)), name)
            os.replace(os.path.join(partial_dir, name), final)
            result.created.append(final)
        result.files = sum(1 for _f, _a, is_dir, _s in items if not is_dir)
        result.folders = sum(1 for _f, _a, is_dir, _s in items if is_dir)
    finally:
        shutil.rmtree(partial_dir, ignore_errors=True)
