"""
disk_usage - what takes up the space under a folder (the Disk usage utility,
in the spirit of WizTree / WinDirStat). No Qt.

    scan = Scan("/home/me")
    scan.run(token, progress)       # blocking: run it in a worker thread
    scan = from_index(index, "/home/me")   # the same, from a search index (no reading)
    scan.root                       # Node: the folder, with every sub-folder below it
    scan.types()                    # [(extension, size, count)] biggest first
    scan.largest                    # the biggest files: Large, biggest first

    change = scan.read_again(node)  # something changed in that folder (worker thread)
    scan.put_in(change)             # ...and it counts (in the window's thread: nobody sees half of it)

How it reads: folder after folder with os.scandir, by several threads if the
disk is what takes the time (walker.py). Links are not
followed (so nothing is counted twice and link loops can't happen), and by
default the scan stays on the drive it started on (other drives mounted inside
it - and /proc, /sys... - are left out). Each file is counted once, with its
size and, where the system says, the space it really takes on the disk.

Memory: folders are objects; the names of the files in one are a single string,
their sizes a single string of bytes. So a million files take 100 MB with their
folders. (With an object for each name it was 170.)

Shared with Search: the app reads folders for Disk usage through the search
indexes (services/index_manager.py) - a folder Search has indexed opens here
at once, and one read here can be searched at once. ``from_index`` turns an
index into the same tree a scan makes; ``Scan.run`` is the reading used when
sharing is off.
"""
from __future__ import annotations

import heapq
import itertools
import os
import stat as stat_mod
import time
from array import array
from operator import itemgetter
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from ..core.fileinfo import ext_of
from ..core.formatting import human_size, reason
from ..core.pace import give_way
from ..core.paths import name_of
from ..core.platform_info import IS_LINUX, IS_WINDOWS
from ..core.tasks import Cancelled
from .file_index import DIR, LINK, MOUNT, SPECIAL, UNIT
from .walker import auto_workers, walk_folders

SKIP_ON_LINUX = {"/proc", "/sys", "/dev", "/run", "/snap"}
LARGEST = 1000                       # files kept in the "largest files" list

Progress = Callable[[int, int, int, str], None]          # files, folders, bytes, the folder being read


class Node:
    """One folder: its totals (it and everything below it), its sub-folders, and its own files."""
    __slots__ = ("name", "path", "parent", "size", "alloc", "files", "folders", "dirs", "error", "_names", "_sizes")

    def __init__(self, name: str, path: str, parent: Optional["Node"]) -> None:
        self.name = name
        self.path = path
        self.parent = parent
        self.size = 0                # bytes, everything below
        self.alloc = 0               # bytes taken on the disk (0 = the system doesn't say)
        self.files = 0               # files, everything below
        self.folders = 0             # folders, everything below
        self.dirs: Sequence["Node"] = ()
        self.error = ""              # why it couldn't be read, if it couldn't
        self._names = ""             # of its own files, one behind the other
        self._sizes = b""            # what is in them, then what they take on the disk: 8 bytes each

    def set_files(self, names: Sequence[str], sizes: Sequence[int], allocs: Sequence[int]) -> None:
        self._names = "\0".join(names)
        self._sizes = array("q", [*sizes, *allocs]).tobytes()

    # Its own files. (Each of these is made when asked for: take it once, not for every file.)
    @property
    def fnames(self) -> List[str]:
        return self._names.split("\0") if self._sizes else []

    @property
    def fsizes(self) -> Sequence[int]:
        return memoryview(self._sizes).cast("q")[:len(self._sizes) // 16]

    @property
    def fallocs(self) -> Sequence[int]:
        return memoryview(self._sizes).cast("q")[len(self._sizes) // 16:]

    def size_of(self, name: str) -> int:
        return self.fsizes[self.fnames.index(name)]

    def file_path(self, name: str) -> str:
        return os.path.join(self.path, name) if "://" not in self.path else self.path.rstrip("/") + "/" + name

    def add_up(self) -> None:
        """Its totals, from its own files and its sub-folders' totals; the biggest sub-folder first."""
        dirs = self.dirs
        self.size = sum(self.fsizes) + sum([d.size for d in dirs])
        self.alloc = sum(self.fallocs) + sum([d.alloc for d in dirs])
        self.files = len(self._sizes) // 16 + sum([d.files for d in dirs])
        self.folders = len(dirs) + sum([d.folders for d in dirs])
        if len(dirs) > 1:
            self.dirs = sorted(dirs, key=lambda d: d.size, reverse=True)

    def chain(self) -> List["Node"]:
        """This folder and every folder above it, top first."""
        out, node = [], self
        while node is not None:
            out.append(node)
            node = node.parent
        return out[::-1]

    def find(self, path: str) -> Optional["Node"]:
        """The folder ``path`` below (or at) this one."""
        if os.path.normcase(path.rstrip("/\\")) == os.path.normcase(self.path.rstrip("/\\")):
            return self
        for d in self.dirs:
            p = d.path.rstrip("/\\")
            if os.path.normcase(path).startswith(os.path.normcase(p + os.sep)) or \
                    os.path.normcase(path.rstrip("/\\")) == os.path.normcase(p):
                return d.find(path)
        return None


def _all_in(tops: Iterable[Node]) -> List[Node]:
    """``tops`` and every folder below them: a folder comes before those in it."""
    nodes = list(tops)
    for node in nodes:                                     # (it grows meanwhile. Folders can be very deep: no recursion)
        nodes += node.dirs
    return nodes


class Large(NamedTuple):
    """One of the largest files."""
    size: int
    number: int                      # (two of the same size: Python looks no further than this to order them)
    node: Node                       # the folder it is in
    name: str


_SIZE = itemgetter(0)
_number = itertools.count()


class _Found:
    """What a thread has read: how much, of which types, and the largest files."""
    __slots__ = ("files", "folders", "bytes", "errors", "types", "largest")

    def __init__(self) -> None:
        self.files = self.folders = self.bytes = self.errors = 0
        self.types: Dict[str, List[int]] = {}              # extension -> [bytes, files]
        self.largest: List[Large] = []                     # (a heap: the smallest of them first)

    def add(self, node: Node, names: Iterable[str], sizes: Sequence[int]) -> None:
        self.files += len(sizes)
        self.folders += len(node.dirs)
        self.bytes += sum(sizes)
        self.errors += bool(node.error)
        types, largest = self.types, self.largest
        least = largest[0].size if len(largest) >= LARGEST else -1
        for name, size in zip(names, sizes):
            ext = ext_of(name)
            if ext in types:
                kind = types[ext]
                kind[0] += size
                kind[1] += 1
            else:
                types[ext] = [size, 1]
            if size > least:
                heapq.heappush(largest, Large(size, next(_number), node, name))
                if len(largest) > LARGEST:
                    heapq.heappop(largest)
                    least = largest[0].size

    def take(self, other: "_Found", sign: int = 1) -> None:
        """...and what another one has read (-1: no longer)."""
        self.files += sign * other.files
        self.folders += sign * other.folders
        self.bytes += sign * other.bytes
        self.errors += sign * other.errors
        for ext, (size, count) in other.types.items():
            kind = self.types.setdefault(ext, [0, 0])
            kind[0] += sign * size
            kind[1] += sign * count
            if not kind[1]:
                del self.types[ext]


class Change(NamedTuple):
    """What ``Scan.read_again`` has found out."""
    node: Node
    now: Node                        # the same folder, as it is now
    came: _Found
    went: _Found
    gone: List[Node]                 # folders that aren't there any more, and those that were in them


class Scan:
    def __init__(self, root: str, fs=None, same_drive: bool = True, workers: int = 0) -> None:
        self.root_path = root
        self.fs = fs                                 # None / a local file system: os.scandir
        self.local = fs is None or fs.is_local
        self.same_drive = same_drive
        self.workers = workers or auto_workers(self.fs)
        self.root = Node(name_of(root), root, None)
        self.largest: List[Large] = []
        self.started = time.time()
        self.ended = 0.0
        self.source = "disk"                         # "disk": read now | "index": made from a search index
        self.as_of = self.started                    # when the disk was read
        self._found = _Found()
        self._root_dev = None
        if self.local and not IS_WINDOWS:
            try:
                self._root_dev = os.stat(root).st_dev
            except OSError:
                pass                                 # (reading it says why)

    # ==================================================================
    # Reading
    # ==================================================================
    def run(self, token=None, progress: Optional[Progress] = None, every: float = 0.2) -> "Scan":
        if self.local:
            try:
                os.stat(self.root_path)
            except OSError as exc:
                raise OSError(f"Can't read {self.root_path}: {reason(exc)}") from exc
        return self._done(self._walk([self.root], token, progress, every), progress)

    def _done(self, found: _Found, progress: Optional[Progress] = None) -> "Scan":
        self._add_up([self.root])
        self._found = found
        self.largest = heapq.nlargest(LARGEST, found.largest, key=_SIZE)
        self.ended = time.time()
        if progress is not None:
            progress(self.root.files, self.root.folders, self.root.size, self.root_path)
        return self

    def _walk(self, start: List[Node], token=None, progress: Optional[Progress] = None, every: float = 0.2,
              before: Sequence[_Found] = ()) -> _Found:
        """Read ``start`` and everything below. ``before``: this was found already, and counts in."""
        parts, last = list(before), [time.monotonic()]     # (each thread has a part of its own: none waits for another)

        def part() -> _Found:
            parts.append(_Found())
            return parts[-1]

        def read(node: Node, found: _Found) -> Sequence[Node]:
            self._read(node, found)
            if progress is not None and time.monotonic() - last[0] >= every:
                last[0] = time.monotonic()
                progress(sum(p.files for p in parts), sum(p.folders for p in parts), sum(p.bytes for p in parts), node.path)
            return node.dirs

        walk_folders(start, read, self.workers, token, part, "px-usage")
        if token is not None and token.cancelled:
            raise Cancelled()
        found = _Found()
        for p in parts:
            found.take(p)
        found.largest = sorted([f for p in parts for f in p.largest], key=_SIZE)[-LARGEST:]
        return found

    def _read(self, node: Node, found: _Found) -> None:
        """List one folder. (Its sub-folders are read next.)"""
        names: List[str] = []
        sizes: List[int] = []
        allocs: List[int] = []
        dirs: List[Node] = []
        try:
            for name, path, size, alloc in self._list_local(node.path) if self.local else self._list_remote(node.path):
                if path:
                    dirs.append(Node(name, path, node))
                else:
                    names.append(name)
                    sizes.append(size)
                    allocs.append(alloc)
        except OSError as exc:
            node.error = reason(exc)
        node.dirs = dirs or ()
        node.set_files(names, sizes, allocs)
        found.add(node, names, sizes)

    def _list_remote(self, folder: str) -> Iterator[Tuple[str, str, int, int]]:
        """(name, its path if it is a folder, size, bytes on the disk) of each item; links left out."""
        for e in self.fs.list_dir(folder):
            if not e.is_link:
                yield (e.name, e.path, 0, 0) if e.is_dir else (e.name, "", e.size, 0)

    def _list_local(self, folder: str) -> Iterator[Tuple[str, str, int, int]]:
        with os.scandir(folder) as it:
            for de in it:
                try:
                    if de.is_symlink():
                        continue                           # links: never followed, never counted
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if IS_WINDOWS and getattr(st, "st_reparse_tag", 0) in (0xA000000C, 0xA0000003):
                    continue                               # junctions too
                if stat_mod.S_ISDIR(st.st_mode):
                    # Another drive, mounted here? (On Windows os.scandir gives st_dev 0: no use. Drives mounted in a
                    # folder are junction-like reparse points there, left out just above.)
                    if self.same_drive and not IS_WINDOWS and st.st_dev != self._root_dev or \
                            IS_LINUX and de.path in SKIP_ON_LINUX:
                        continue
                    yield de.name, de.path, 0, 0
                elif stat_mod.S_ISREG(st.st_mode):
                    yield de.name, "", st.st_size, (getattr(st, "st_blocks", 0) or 0) * 512

    # ==================================================================
    # Totals
    # ==================================================================
    @staticmethod
    def _add_up(tops: Iterable[Node]) -> None:
        for node in reversed(_all_in(tops)):               # children before their parents
            node.add_up()

    def types(self) -> List[Tuple[str, int, int]]:
        """[(extension, bytes, files)], biggest first ("" = files without an extension)."""
        return sorted(((ext, size, count) for ext, (size, count) in self._found.types.items()),
                      key=lambda t: t[1], reverse=True)

    @property
    def errors(self) -> int:
        """How many folders couldn't be read."""
        return self._found.errors

    @property
    def has_alloc(self) -> bool:
        return self.root.alloc > 0

    @property
    def seconds(self) -> float:
        return (self.ended or time.time()) - self.started

    # ==================================================================
    # After a change
    # ==================================================================
    def read_again(self, node: Node, token=None, below: bool = False) -> Change:
        """(Worker thread) What is in ``node``'s folder now, after files were deleted or added there. A folder in it
        that was there before is taken as it was - with ``below`` everything in it is read. The scan stays as it is
        until ``put_in``."""
        came, went = _Found(), _Found()
        now = Node(node.name, node.path, node.parent)
        self._read(now, came)
        known = {} if below else {d.name: d for d in node.dirs}
        new = [d for d in now.dirs if d.name not in known]
        now.dirs = [known.pop(d.name, d) for d in now.dirs] or ()
        if new:
            came = self._walk(new, token, before=[came])
            self._add_up(new)
        gone = _all_in(node.dirs if below else known.values())
        for old in (node, *gone):
            went.add(old, old.fnames, old.fsizes)
            give_way()
        return Change(node, now, came, went, gone)

    def put_in(self, change: Change) -> None:
        """(The window's thread) From now on it counts: in every folder above it too."""
        node, now, came, went, gone = change
        if node.chain()[0] is not self.root:
            return                                         # (its folder has gone since)
        for old in gone:
            old.parent = None
        node.dirs, node.error, node._names, node._sizes = now.dirs, now.error, now._names, now._sizes
        for d in node.dirs:
            d.parent = node
        for above in reversed(node.chain()):
            above.add_up()
        old_places = {id(node), *map(id, gone)}
        self._found.take(went, -1)
        self._found.take(came)
        self.largest = heapq.nlargest(LARGEST, [f for f in self.largest if id(f.node) not in old_places] + [
            f._replace(node=node) if f.node is now else f for f in came.largest], key=_SIZE)


# ======================================================================
# From a search index (shared with Search)
# ======================================================================
def from_index(idx, root: str, token=None, same_drive: bool = True, fs=None,
               progress: Optional[Progress] = None) -> Optional[Scan]:
    """The tree a scan of ``root`` makes, built from a search index that holds it
    (services/file_index.py) instead of reading the disk again. The same rules as a
    scan: links, other drives and /proc-like folders left out, files only. Folders the
    index left out (Settings -> Utilities -> Search -> Never index; /var/lib/docker...) are read now,
    so the totals are complete. None if the index doesn't hold ``root``. Raises Cancelled."""
    d0 = idx.folder_id(root)
    if d0 is None:
        return None
    scan, found, sep = Scan(root, fs, same_drive), _Found(), idx.sep
    scan.source, scan.as_of = "index", idx.built_at
    gaps: List[Node] = []                                  # left out by the index: read now
    not_a_file = DIR | LINK | SPECIAL
    todo = [(d0, scan.root)]
    while todo:
        if token is not None and token.cancelled:
            raise Cancelled()
        give_way()
        d, node = todo.pop()
        base = node.path if node.path.endswith(sep) else node.path + sep
        names: List[str] = []
        sizes: List[int] = []
        units: List[int] = []
        dirs: List[Node] = []
        for name, f, size, _mtime, on_disk in idx.rows(d):
            if not f & not_a_file:
                names.append(name)
                sizes.append(size)
                units.append(on_disk)
            elif f & DIR and not f & LINK and not (same_drive and f & MOUNT) and \
                    not (IS_LINUX and base + name in SKIP_ON_LINUX):
                child = Node(name, base + name, node)
                dirs.append(child)
                if size:                                   # (its number: the index has read it)
                    todo.append((size, child))
                else:
                    gaps.append(child)
        node.error = idx.unreadable.get(d, "")
        node.dirs = dirs or ()
        node.set_files(names, sizes, [n * UNIT for n in units])
        found.add(node, names, sizes)
    return scan._done(scan._walk(gaps, token, progress, before=[found]) if gaps else found)


def load_tree(fs, root: str, token, indexes=None, report: Callable[[str], None] = lambda text: None,
              fresh: bool = False, updating: bool = False) -> Tuple[Scan, bool]:
    """(the folder tree of ``root``, whether it is older than Settings allows): for every utility that
    looks at whole folders. ``indexes``: the search indexes (services/index_manager.IndexManager), to
    share what is read with Search - then it comes from an index that holds the folder, without
    reading the disk, and what has to be read becomes an index Search uses. Without it the disk is
    read for this alone. ``fresh``: read the disk now. ``updating``: it is on show already.
    ``report(text)``: progress. Blocking: run it in a worker. Raises Cancelled / OSError."""
    remote = None if fs.is_local else fs
    lead = ["Reading the disk again · " if updating else "Read "]

    def tell(files: int, folders: int, size: int, current: str) -> None:
        report(f"{lead[0]}{files:,} files in {folders:,} folders ({human_size(size)}) · {current}")

    began = time.time()
    if indexes is None:
        return Scan(root, remote).run(token, tell), False
    if remote is None:
        try:
            os.stat(root)
        except OSError as exc:
            raise OSError(f"Can't read {root}: {reason(exc)}") from exc
    with indexes.searching():
        if not indexes.ensure_loaded(lambda: token.cancelled):
            raise Cancelled()
        if not fresh:
            idx = indexes.index_for(root)
            if idx is not None:
                scan = from_index(idx, root, token, fs=remote, progress=tell)
                if scan is not None:
                    return scan, indexes.is_stale(idx)
        if indexes.building(root):
            lead[0] = "Search is reading this folder - sharing it · "
        idx = indexes.build(root, token,
                            lambda st: tell(max(0, st.entries - st.folders), st.folders, st.bytes, st.current))
        indexes.announce(root)                          # open Search tabs: a new index is there
        scan = from_index(idx, root, token, fs=remote, progress=tell)
    if scan is None:                                    # (not something an index can hold)
        return Scan(root, remote).run(token, tell), False
    scan.source, scan.started = "disk", began
    return scan, False
