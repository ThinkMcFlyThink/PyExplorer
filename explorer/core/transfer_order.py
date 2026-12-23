"""
The order the files of a transfer go in, and when their folders are made. Plain Python, no file is touched.

    how = how_from(options)             what is chosen in Settings -> Utilities -> Transfers -> Order
    files = in_order(files, how)        FileItems (transfer_model.py) as they were found -> as they are to be done

An order is a line in ORDERS: its name, and what the files are sorted by. Whatever is there, the settings and the
drop-downs (Sync, the transfer window) offer.

Three things hold in every order:

* Each folder comes before what is in it. By default right before the first of its files, so that a copy that was
  stopped doesn't look complete: what is missing has no folder either. (Or all folders first: ``folders_first``.)
* What is renamed comes before what is copied, as it was found: a copy may get a name that a rename makes free.
* Files that are the same to an order stay as they were found: folder by folder, as the disk likes it. That is also what
  makes ``together`` work: to the orders by size, all files below it have the same size. Strictly by size, the next file
  is in another folder nearly every time; for small ones that costs far more than knowing which is the smallest gains.
"""
from __future__ import annotations

from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Set

from .paths import folder_of, name_of
from .sorting import in_steps, natural_key
from .transfer_model import FileItem

AUTO, NAME, SMALLEST, LARGEST, NEWEST, OLDEST = "auto", "name", "smallest", "largest", "newest", "oldest"
MB = 1024 * 1024

Key = Callable[[FileItem], object]
Place = Callable[[str], str]                 # a folder -> where it comes, folder by folder in the order of their names


class How(NamedTuple):
    by: str = AUTO
    each_folder: bool = False                # one folder after the other, and the order holds in each
    together: int = 0                        # (by size) files below so many bytes count as equal
    folders_first: bool = False              # all folders are made before the first file


class Order(NamedTuple):
    label: str
    tip: str
    key: Optional[Callable[[How], Key]] = None       # None: as they were found
    by_folder: bool = False                  # it goes from folder to folder anyway


def _size(how: How) -> Key:
    least = how.together
    return lambda f: f.size if f.size >= least else 0


def _size_down(how: How) -> Key:
    size = _size(how)
    return lambda f: -size(f)


ORDERS: Dict[str, Order] = {
    AUTO: Order("Automatic", "Folder by folder, as the disk lists them: what it is quickest with", by_folder=True),
    NAME: Order("By name", "Folder by folder, everything in the order of its name", lambda how: _name, by_folder=True),
    SMALLEST: Order("Smallest first", "Most files are there soon, the big ones come last", _size),
    LARGEST: Order("Largest first", "Most of the data is there soon, the small files come last", _size_down),
    NEWEST: Order("Newest first", "What changed last is safe first", lambda how: lambda f: -f.mtime),
    OLDEST: Order("Oldest first", "By the date they were changed", lambda how: lambda f: f.mtime),
}


def how_from(options: dict) -> How:
    """``options``: as the engine gets them ("order", "order_scope", "order_group_mb", "folders_first")."""
    by = options.get("order") or AUTO
    return How(by if by in ORDERS else AUTO, options.get("order_scope") == "folder",
               max(0, int(options.get("order_group_mb") or 0)) * MB, bool(options.get("folders_first")))


def in_order(files: List[FileItem], how: How, parent: Callable[[str], Optional[str]] = folder_of,
             check: Callable[[], None] = lambda: None) -> List[FileItem]:
    """A new list with the same files. ``parent(path)``: the folder it goes into. ``check()`` is called now and then, and
    raises when nobody wants them any more. (They may be some of a transfer's: a folder that isn't among them is there.)"""
    folders = [f for f in files if f.action == "mkdir"]
    if how.folders_first or not folders:
        return folders + _sorted([f for f in files if f.action != "mkdir"], how, parent, check)
    waiting: Dict[tuple, FileItem] = {}                      # not made yet. (Two sources may have the same one)
    for f in folders:
        waiting.setdefault((f.top, f.dst), f)
    needed: Set[int] = set()                                 # (ids) with something in them: they come right before it
    for f in files:
        if f.action != "mkdir":
            for folder in _above(f, waiting, parent):
                if id(folder) in needed:
                    break
                needed.add(id(folder))
    out: List[FileItem] = []
    made: Set[int] = set()
    for f in _sorted([f for f in files if id(f) not in needed], how, parent, check):
        if id(f) in made:
            continue
        chain = []
        for folder in _above(f, waiting, parent):
            if id(folder) in made:
                break
            made.add(id(folder))
            chain.append(folder)
        out += reversed(chain)
        out.append(f)
        if f.action == "mkdir":
            made.add(id(f))
    return out


def _above(f: FileItem, folders: Dict[tuple, FileItem], parent: Callable) -> Iterator[FileItem]:
    """The folders it is in, the innermost first, as far as they are to be made."""
    path = parent(f.dst)
    while path:
        folder = folders.get((f.top, path))
        if folder is None or folder is f:
            return
        yield folder
        path = parent(path)


def _sorted(files: List[FileItem], how: How, parent: Callable, check: Callable[[], None]) -> List[FileItem]:
    order = ORDERS[how.by]
    if order.key is None:
        return files
    renames = [f for f in files if f.action == "rename"]
    rest = [f for f in files if f.action != "rename"] if renames else files
    key = order.key(how)
    if how.each_folder or order.by_folder:
        place, inside = _places(parent), key
        key = lambda f: (place(parent(f.dst) or ""), inside(f))      # noqa: E731
    return renames + in_steps(rest, key, check)[1]


def _name(f: FileItem) -> str:
    return natural_key(name_of(f.dst))


def _places(parent: Callable) -> Place:
    """What is in a folder itself comes before what is in its sub-folders, and those in the order of their names."""
    known: Dict[str, str] = {"": ""}

    def place(folder: str) -> str:
        found = known.get(folder)
        if found is None:
            missing = []                                     # (a loop: folders nest deeper than Python calls)
            while folder not in known:
                missing.append(folder)
                up = parent(folder) or ""
                folder = up if len(up) < len(folder) else ""
            found = known[folder]
            for folder in reversed(missing):
                found = known[folder] = f"{found}{natural_key(name_of(folder))}\0"       # (it comes before any character)
        return found
    return place
