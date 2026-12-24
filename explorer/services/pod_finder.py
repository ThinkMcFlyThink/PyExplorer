"""
Looking for Pods that aren't known, and for originals that are where they were no more (for the Pods window). No Qt.

    find_pods(places, indexes, token)               the folders with a Pod's marker in them
    find_named(names, places, indexes, token)       {name: [the files and folders called that]}
    moved_to(paths, records)                        where the History says they went: {old path: new path}
    likely(lost, found, moved)                      [where one original may be now], the best guess first

``places``: folders. One that has an index for Search that is fresh is looked up there; else it is read. Never in a trash.
"""
from __future__ import annotations

import os
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from ..core.fileinfo import FileEntry
from ..core.paths import is_inside
from ..core.pods import MARKER, is_marked
from ..core.tasks import CancelToken
from .file_index import ScanPattern
from .walker import DEFAULT_SKIP, auto_workers, walk_folders

AT_MOST = 200                                  # of one name ("index.html" may be in 10,000 places)
TRASHES = {"$recycle.bin", ".trashes", ".trash"}
Progress = Callable[[str, int], None]          # (the folder being read, how many have been)


def in_trash(path: str) -> bool:
    parts = path.replace("\\", "/").lower().split("/")
    return any(p in TRASHES or p.startswith(".trash-") for p in parts) or "/share/trash/" in "/".join(parts) + "/"


def find_named(names: Iterable[str], places: Sequence[str], indexes=None, token: Optional[CancelToken] = None,
               progress: Progress = lambda folder, count: None) -> Dict[str, List[FileEntry]]:
    """(Worker thread.) Links aren't counted: what is looked for is a file or folder itself."""
    names, token = set(names), token or CancelToken()
    out: Dict[str, List[FileEntry]] = {name: [] for name in names}

    def add(entry: FileEntry) -> None:
        found = out[entry.name]
        if len(found) < AT_MOST and not entry.is_link and not in_trash(entry.path):
            found.append(entry)

    to_read = []
    if indexes is not None:
        with indexes.searching():
            indexes.ensure_loaded(lambda: token.cancelled)
            for place in places:
                index = indexes.index_for(place)
                if index is None or indexes.is_stale(index):
                    to_read.append(place)
                    continue
                inside = index.within(place)
                for name in names:
                    for block, spots in index.found([ScanPattern(literal=name.lower(), check=name.__eq__)], inside):
                        token.check()
                        for entry in index.entries(block, spots[:AT_MOST]):
                            if os.path.lexists(entry.path):    # (an index may be behind)
                                add(entry)
    else:
        to_read = list(places)
    if to_read:
        _read(to_read, names, add, set(DEFAULT_SKIP) | {s for p in to_read for s in (indexes.skip_for(p) if indexes else ())},
              token, progress)
    return out


def _read(places: Sequence[str], names: set, add: Callable[[FileEntry], None], skip: set, token: CancelToken,
          progress: Progress) -> None:
    from ..vfs.local import is_link_entry
    count = [0]

    def read(folder: str, _own) -> List[str]:
        inner = []
        try:
            with os.scandir(folder) as it:
                for de in it:
                    is_dir = de.is_dir(follow_symlinks=False)
                    wanted = de.name in names
                    if not (is_dir or wanted) or is_link_entry(de):
                        continue
                    if wanted:
                        st = de.stat(follow_symlinks=False)
                        add(FileEntry(de.name, de.path, folder, is_dir, 0 if is_dir else st.st_size, st.st_mtime))
                    if is_dir and de.path not in skip and not in_trash(de.path):
                        inner.append(de.path)
        except OSError:                                        # (one that may not be read, or that is gone by now)
            pass
        count[0] += 1
        progress(folder, count[0])
        return inner
    walk_folders(places, read, auto_workers(), token)
    token.check()


def find_pods(places: Sequence[str], indexes=None, token: Optional[CancelToken] = None,
              progress: Progress = lambda folder, count: None) -> List[str]:
    found = find_named([MARKER], places, indexes, token, progress)[MARKER]
    return sorted({e.parent for e in found if is_marked(e.parent)}, key=str.lower)


# -- originals that are gone ----------------------------------------------------------------------
def moved_to(paths: Iterable[str], records: Iterable) -> Dict[str, str]:
    """``records``: core/file_history.py's, the newest first. Those renamed or moved in PyExplorer - them, or a folder
    they were in - as often as it happened, and that are there now."""
    now = {path: path for path in paths}
    for record in reversed(list(records)):
        if record.kind not in ("rename", "move"):
            continue
        went = {it["src"]: it["dst"] for it in record.items if it.get("src") and it.get("dst") and not it.get("undone")}
        for path, at in now.items():
            above = at
            while above not in went and above != os.path.dirname(above):
                above = os.path.dirname(above)
            if above in went:
                now[path] = went[above] + at[len(above):]
    return {path: at for path, at in now.items() if at != path and os.path.lexists(at)}


def likely(original: str, named: Iterable[FileEntry], moved: str = "", avoid: Callable[[str], bool] = lambda folder: False
           ) -> List[str]:
    """``named``: those with the same name. ``avoid``: folders whose files don't count (Pods). The nearest go first: a
    file is moved to a neighbouring folder more often than across the disk."""
    def far(path: str) -> tuple:
        shared = len(os.path.commonprefix([_parts(path), _parts(original)]))
        return -shared, len(_parts(path)), path.lower()
    out = [moved] if moved else []
    out += sorted((e.path for e in named if e.path not in (original, moved) and not avoid(e.parent)), key=far)
    return out


def _parts(path: str) -> List[str]:
    return path.replace("\\", "/").split("/")


def outer_places(places: Iterable[str]) -> List[str]:
    """Without those inside another one."""
    wanted = sorted(set(places), key=len)
    return [p for i, p in enumerate(wanted) if not any(is_inside(p, q) for q in wanted[:i])]


def places_to_look(originals: Iterable[str], home: str) -> List[str]:
    """Where originals that are gone may be: in your own folders, and on the drive they were on. (Of the system's drive
    only the folder at its top, "/srv": not all of it.)"""
    places = [home]
    for original in originals:
        if is_inside(original, home):
            continue
        folder, below = os.path.dirname(original), ""
        while folder != os.path.dirname(folder) and not os.path.ismount(folder):
            folder, below = os.path.dirname(folder), folder
        system = folder == "/" or folder.lower().startswith(os.environ.get("SystemDrive", "?").lower())
        place = below if system else folder
        if place and os.path.isdir(place):
            places.append(place)
    return outer_places(places)
