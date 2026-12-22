"""
Extracting - what taking files out of an archive would do, and doing it. No Qt.

    what = plan_extract(read_index(path), dest, roots, base, policy)     item by item; nothing is touched
    extract(what, password, token, progress, ask)                        do it -> Result
    engine.start_plan("extract", name, [dest], lambda t: as_plan(engine, what, password, ask), verify=False)
                                          ...as a transfer: listed in Transfers, kept in History to be undone

What each item comes to is decided before anything happens, so what the Extract dialog shows is what is done.
It is said in the words of every plan (core/changes.py): NEW, OVERWRITE, SKIP, or DECIDE (you are asked when it
gets there); "" is a folder that is there already.

Nothing is written outside the destination: names like "../x" or "/etc/x" never get into an Index (archives.py),
and links are never extracted - one could point anywhere, and a later file "link/x" be written through it.
"""
from __future__ import annotations

import lzma
import os
import shutil
import tarfile
import tempfile
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from ..core.changes import DECIDE, NEW, OVERWRITE, SKIP
from ..core.fileinfo import ext_of
from ..core.formatting import reason
from ..core.paths import is_inside, name_of, numbered
from ..core.tasks import Cancelled
from ..core.transfer_model import COPIED, COPYING, FAILED, PENDING, SKIPPED, FileItem
from .archives import (STREAM_EXTS, Index, Member, Result, Slice, check_token, follow_7z, open_tar, seven_error, seven_zip, start_7z)
from .plan import OwnToken, Plan

ASK, REPLACE, LEAVE, RENAME = "ask", "replace", "skip", "rename"        # what to do with files that exist (Settings)
_STATUS = {ASK: DECIDE, REPLACE: OVERWRITE, LEAVE: SKIP}
CANT_READ = (OSError, zipfile.BadZipFile, tarfile.TarError, zlib.error, lzma.LZMAError, EOFError, NotImplementedError)


@dataclass
class ExtractItem:
    member: Member
    rel: str                     # where it goes, from the destination ("docs/a.txt")
    status: str
    exists: bool = False         # there is something of its name
    renamed: bool = False        # ...so it gets another one


@dataclass
class Extraction:
    index: Index
    dest: str                    # the folder the items go into (already includes "into a new folder")
    items: List[ExtractItem] = field(default_factory=list)
    policy: str = ASK

    def target(self, rel: str) -> str:
        return os.path.join(self.dest, *rel.split("/"))

    def counts(self) -> Counter:
        """{status: how many files}"""
        return Counter(i.status for i in self.items if not i.member.is_dir)

    @property
    def conflicts(self) -> int:
        return sum(1 for i in self.items if i.exists and not i.member.is_dir)

    @property
    def bytes_to_write(self) -> int:
        return sum(i.member.size for i in self.items if not i.member.is_dir and i.status != SKIP)


def _free_name(rel: str, taken: Callable[[str], bool]) -> str:
    folder, slash, name = rel.rpartition("/")
    return next(full for full in (folder + slash + n for n in numbered(name)) if not taken(full))


def plan_extract(index: Index, dest: str, roots: Optional[List[str]] = None, base: str = "", policy: str = ASK,
                 exists: Optional[Callable[[str], bool]] = None, token=None) -> Extraction:
    """What extracting ``roots`` (inner paths; None = everything) into ``dest`` would do. ``base``: the archive's
    folder the roots are in - it is left out of where they go (extracting "docs/a.txt" from inside "docs" makes
    "a.txt", not "docs/a.txt"). ``exists(path)``: is something there already (default: on this disk)."""
    exists = exists or os.path.lexists
    what = Extraction(index, dest, policy=policy)
    base = base.strip("/")
    prefix = base + "/" if base else ""
    if roots is None:
        chosen = list(index.walk(base))
    else:
        chosen = []
        for root in roots:
            m = index.members.get(root)
            if m is not None:
                chosen.append(m)
                if m.is_dir:
                    chosen.extend(index.walk(root))
    taken: Dict[str, bool] = {}

    def there(rel: str) -> bool:
        if rel not in taken:
            taken[rel] = exists(what.target(rel))
        return taken[rel]

    for n, m in enumerate(chosen):
        if n % 500 == 0:
            check_token(token)
        rel = m.name[len(prefix):] if prefix and m.name.startswith(prefix) else m.name
        if not rel:
            continue
        on_disk = there(rel)
        renamed = on_disk and not m.is_dir and policy == RENAME
        if renamed:
            rel = _free_name(rel, there)
        status = NEW if not on_disk or renamed else "" if m.is_dir else _STATUS[policy]
        taken[rel] = True
        what.items.append(ExtractItem(m, rel, status, on_disk, renamed))
    return what


# ----------------------------------------------------------------------------------------------------
# Doing it
# ----------------------------------------------------------------------------------------------------
def extract(what: Extraction, password: str = "", token=None, progress: Optional[Callable[[int, int, str], None]] = None,
            ask: Optional[Callable[[ExtractItem], Tuple[str, bool]]] = None,
            tell: Callable[[ExtractItem, str, str], None] = lambda item, state, why: None) -> Result:
    """``progress(bytes done, bytes in all, name)``. ``ask(item) -> (replace | skip | rename | cancel, for all of
    them?)`` says what becomes of an item to DECIDE. ``tell(item, state, why)``: it is being done (COPYING), or done
    with: COPIED, SKIPPED or FAILED."""
    return _Extracting(what, password, token, progress, ask, tell).run()


class _Extracting:
    def __init__(self, what: Extraction, password: str, token, progress, ask, tell) -> None:
        self.what, self.password, self.token = what, password, token
        self.result = Result()
        self._progress, self._ask, self._tell = progress, ask, tell
        self._total = max(1, what.bytes_to_write)
        self._done = 0
        self._for_all = ""                                   # an answer that goes for the rest too
        self._tops: set = set()

    def run(self) -> Result:
        what = self.what
        os.makedirs(what.dest, exist_ok=True)
        if what.index.kind == "7z" or what.index.kind == "zip" and self._needs_7zip():
            self._with_7zip()
        elif what.index.compressed_tar:
            self._in_one_pass()
        else:
            self._one_by_one()
        self._folders()
        self.result.created = sorted(what.target(top) for top in self._tops)
        return self.result

    def _needs_7zip(self) -> bool:
        """AES: Python can't decrypt it, 7-Zip can."""
        encrypted = [i.member for i in self.what.items if i.member.encrypted]
        if not encrypted or not seven_zip():
            return False
        try:
            with zipfile.ZipFile(self.what.index.path) as zf:
                return any(zf.getinfo(m.raw).compress_type == 99 for m in encrypted)
        except (OSError, KeyError, zipfile.BadZipFile):
            return False

    # -- how it goes ---------------------------------------------------------------------------------------
    def _report(self, name: str = "") -> None:
        if self._progress is not None:
            self._progress(min(self._done, self._total), self._total, name)

    def _arrived(self, item: ExtractItem) -> None:
        if item.member.is_dir:
            self.result.folders += 1
        else:
            self.result.files += 1
        self._tops.add(item.rel.split("/", 1)[0])
        self._tell(item, COPIED, "")

    def _failed(self, item: ExtractItem, why) -> None:
        self.result.errors.append(f"{item.member.name}: {reason(why)}")
        self._tell(item, FAILED, reason(why))

    def _decided(self, item: ExtractItem) -> bool:
        """What happens to a file is settled now, at the latest. False: nothing does."""
        if item.status == DECIDE:
            answer = self._for_all
            if not answer:
                answer, for_all = self._ask(item) if self._ask is not None else ("skip", True)
                self._for_all = answer if for_all else ""
            if answer == "cancel":
                raise Cancelled()
            if answer in ("rename", "keep both"):
                item.rel, item.renamed = _free_name(item.rel, lambda rel: os.path.lexists(self.what.target(rel))), True
            item.status = SKIP if answer == "skip" else NEW if item.renamed else OVERWRITE
        if item.status == SKIP:
            self.result.skipped += 1
            self._tell(item, SKIPPED, "There is one already")
            return False
        self.result.replaced += item.status == OVERWRITE
        self.result.renamed += item.renamed
        self._tell(item, COPYING, "")
        return True

    # -- Python reads it -------------------------------------------------------------------------------------
    def _in_one_pass(self) -> None:
        """A compressed tar: in the archive's own order, so that it is unpacked once."""
        by_raw = {i.member.raw: i for i in self.what.items if not i.member.is_dir}
        with open_tar(self.what.index.path, "r|*") as tf:
            for info in tf:
                item = by_raw.get(info.name)
                if item is not None:
                    self._file(item, lambda: tf.extractfile(info))

    def _one_by_one(self) -> None:
        index = self.what.index
        zf = zipfile.ZipFile(index.path) if index.kind == "zip" else None
        password = self.password.encode() if self.password else None

        def reading(m: Member):
            if zf is not None:
                return zf.open(zf.getinfo(m.raw), pwd=password)
            if index.kind == "stream":
                return STREAM_EXTS[ext_of(index.path)](index.path, "rb")
            return Slice(index.path, m.offset, m.size)
        try:
            for item in self.what.items:
                if not item.member.is_dir:
                    self._file(item, lambda: reading(item.member))
        finally:
            if zf is not None:
                zf.close()

    def _file(self, item: ExtractItem, reading: Callable) -> None:
        check_token(self.token)
        m, before = item.member, self._done
        if self._decided(item):
            try:
                stream = reading()
                if stream is None:
                    raise OSError("can't be read")
                target = self.what.target(item.rel)
                with stream:
                    self._write(stream, target, m.basename)
                if m.mtime:
                    os.utime(target, (m.mtime, m.mtime))
                self._arrived(item)
            except CANT_READ as exc:
                self._failed(item, exc)
            except RuntimeError as exc:                      # (how zipfile says it: "password required", "Bad password")
                self._failed(item, f"needs the right password ({exc})")
        if item.status != SKIP or self.what.policy == ASK:   # (it was counted as something to write)
            self._done = before + m.size
        self._report()

    def _write(self, stream, target: str, name: str) -> None:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        unfinished = target + ".pyx-part"
        try:
            with open(unfinished, "wb") as out:
                while True:
                    check_token(self.token)
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    self._done += len(chunk)
                    self._report(name)
            _not_a_folder(target)
            os.replace(unfinished, target)
        except BaseException:
            try:
                os.remove(unfinished)
            except OSError:
                pass
            raise

    def _folders(self) -> None:
        """Last: putting files in one changes its date."""
        for item in self.what.items:
            if not item.member.is_dir:
                continue
            target = self.what.target(item.rel)
            try:
                os.makedirs(target, exist_ok=True)
            except OSError as exc:
                self._failed(item, exc)
                continue
            if item.member.mtime:
                try:
                    os.utime(target, (item.member.mtime, item.member.mtime))
                except OSError:
                    pass
            if item.status == NEW:
                self._arrived(item)

    # -- 7-Zip reads it ----------------------------------------------------------------------------------------
    def _with_7zip(self) -> None:
        """It unpacks into a hidden folder inside the destination (the same drive); then each item is moved into
        place as planned, so files that exist are dealt with exactly as shown."""
        if not seven_zip():
            raise OSError("7-Zip is not installed")
        what = self.what
        files = [i for i in what.items if not i.member.is_dir]
        aside = tempfile.mkdtemp(prefix=".pyexplorer-extract-", dir=what.dest)
        try:
            args = ["x", "-y", "-spd", "-sccUTF-8", "-bsp1", "-bb0", f"-o{aside}"]
            # Everything: no list of names needed - unless the archive holds entries that were left out of the index
            # (links...), which 7-Zip must not be asked to make at all.
            if len(what.items) < len(what.index.members) or what.index.left_out:
                names = os.path.join(aside, ".list")
                with open(names, "w", encoding="utf-8") as fh:
                    fh.writelines((i.member.raw or i.member.name) + "\n" for i in files)
                args += ["-scsUTF-8", f"-i@{names}"]
            args += ["--", what.index.path]                  # (after "--", "@list" is a name)
            half = self._total // 2

            def unpacking(percent: int) -> None:             # the first half of the work
                self._done = half * percent // 100
                self._report()
            proc = start_7z(args, self.password)
            errors = follow_7z(proc, self.token, unpacking)
            if proc.returncode not in (0, 1):
                raise OSError(seven_error(errors.decode("utf-8", "replace").strip().splitlines()))
            real, moved = os.path.realpath(aside), 0
            for item in files:
                check_token(self.token)
                self._move_in(item, os.path.join(aside, *item.member.name.split("/")), real)
                moved += item.member.size
                self._done = half + moved * (self._total - half) // self._total
                self._report(item.member.basename)
        finally:
            shutil.rmtree(aside, ignore_errors=True)

    def _move_in(self, item: ExtractItem, source: str, aside: str) -> None:
        if not os.path.lexists(source):
            self._failed(item, "was not extracted (wrong password?)")
        # Never a link, and never through one: a link in the archive ("d" -> ~/.ssh) followed by "d/key" would
        # otherwise make this move one of YOUR files into the destination.
        elif os.path.islink(source) or not is_inside(os.path.realpath(os.path.dirname(source)), aside):
            self._failed(item, "a link - links are not extracted")
        elif self._decided(item):
            target = self.what.target(item.rel)
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                _not_a_folder(target)
                os.replace(source, target)
                self._arrived(item)
            except OSError as exc:
                self._failed(item, exc)


def _not_a_folder(target: str) -> None:
    if os.path.isdir(target) and not os.path.islink(target):
        raise IsADirectoryError(f"{target} is a folder")


# ----------------------------------------------------------------------------------------------------
# As a transfer
# ----------------------------------------------------------------------------------------------------
def as_plan(engine, what: Extraction, uri: Callable[[str], str], password: str = "", ask=None) -> Plan:
    """``what`` for the copy engine (transfer_engine.py). ``uri(name)``: the address of something in the archive."""
    files: List[FileItem] = []
    of: Dict[int, Tuple[int, FileItem]] = {}                 # id(item) -> (its place in the list, it)
    room = what.dest
    while not os.path.isdir(room) and os.path.dirname(room) != room:        # (the folders above it that aren't there yet)
        files.insert(0, FileItem("", room, name_of(room), 0, True, "mkdir"))
        room = os.path.dirname(room)
    above = len(files)
    for item in what.items:
        m = item.member
        if m.is_dir and not item.status:
            continue
        of[id(item)] = len(files), FileItem(uri(m.name), what.target(item.rel), item.rel, m.size, m.is_dir,
                                            "mkdir" if m.is_dir else "file", replace=item.status == OVERWRITE, mtime=m.mtime,
                                            state=SKIPPED if item.status == SKIP else PENDING)
        files.append(of[id(item)][1])

    def do(t) -> None:
        now: Optional[FileItem] = None
        counted = begun = less = 0
        t.current = name_of(what.index.path)

        def tell(item: ExtractItem, state: str, why: str) -> None:
            nonlocal now, begun, less
            if id(item) not in of:
                return
            at, f = of[id(item)]
            if state == COPYING:
                t.at, t.current, now, begun = at, item.rel, f, counted
            elif state == SKIPPED and f.state == PENDING or state == FAILED:
                less += f.size                               # (that much less is to be written, and won't have been)
            f.dst, f.rel, f.replace = what.target(item.rel), item.rel, item.status == OVERWRITE
            f.state, f.error, f.done = state, why, 0

        def progress(done: int, _in_all: int, _name: str) -> None:
            nonlocal counted, less
            step, counted = done - counted, done
            if now is not None and now.state == COPYING:
                now.done = counted - begun
            engine.count(t, step - less, -less)
            less = 0
        for f in files[:above]:
            os.makedirs(f.dst, exist_ok=True)
            f.state = COPIED
        extract(what, password, OwnToken(engine, t), progress, ask, tell)
    return Plan(own=do, own_files=files, own_needs=(room, what.bytes_to_write), changed=[room, what.dest])
