"""
merged:// - what a merge of folder copies would make, browsable like any folder (the Duplicates
utility's "Browse the result"). Read-only: nothing here exists yet.

    merged://<key>/                 the merged folder
    merged://<key>/pages/index.html one file in it - opened, it is the version that would be kept

Whoever plans the merge (ui/duplicates/merge_page.py) registers a source for its key: a callable
returning the merged folder as {folder (relative, "/" between parts): [Item, ...]} plus
"__title__". It is asked again on every listing, so the views follow each change of the plan.
"""
from __future__ import annotations

from typing import BinaryIO, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

from ..core.fileinfo import FileEntry
from .base import FileSystem

PREFIX = "merged://"
READ_ONLY = "This is a preview of a merge: nothing in it can be changed"


class Item(NamedTuple):
    name: str
    is_dir: bool
    size: int
    mtime: float
    real: str = ""               # the file kept (opening the preview's file opens this)
    ink: str = ""                # the name's colour ("#rrggbb"; "" = the normal colour)
    tip: str = ""                # where it comes from, in words
    status: str = ""             # the same, short (the Status column)


def uri(key: str, rel: str = "") -> str:
    return f"{PREFIX}{key}/{rel}"


def split_uri(path: str) -> Tuple[str, str]:
    """'merged://k/a/b' -> ('k', 'a/b')."""
    rest = path[len(PREFIX):] if path.startswith(PREFIX) else path
    key, _, rel = rest.partition("/")
    return key, rel.strip("/")


class MergedFileSystem(FileSystem):
    scheme = "merged"
    is_local = False
    can_watch = False
    can_trash = False
    read_only = True
    open_via_temp = True          # apps get a temporary copy of the file kept (services/remote_open.py)
    sep = "/"

    def __init__(self) -> None:
        self._sources: Dict[str, Callable[[], dict]] = {}

    def register(self, key: str, source: Callable[[], dict]) -> None:
        self._sources[key] = source

    def unregister(self, key: str) -> None:
        self._sources.pop(key, None)

    def _tree(self, key: str) -> dict:
        source = self._sources.get(key)
        if source is None:
            raise FileNotFoundError("This merge preview is closed")
        return source() or {}

    def _entry(self, key: str, folder: str, item: Item) -> FileEntry:
        rel = f"{folder}/{item.name}" if folder else item.name
        return FileEntry(item.name, uri(key, rel), uri(key, folder), item.is_dir, item.size, item.mtime,
                         hidden=item.name.startswith("."),
                         extra={"ink": item.ink, "tip": item.tip, "status_text": item.status, "real": item.real})

    # -- reading ------------------------------------------------------------------
    def list_dir(self, path: str) -> Iterator[FileEntry]:
        key, rel = split_uri(path)
        tree = self._tree(key)
        items = tree.get(rel)
        if items is None:
            raise FileNotFoundError(f"{rel or 'The merged folder'} isn't in the merged folder")
        for item in list(items):
            yield self._entry(key, rel, item)

    def stat(self, path: str) -> FileEntry:
        key, rel = split_uri(path)
        tree = self._tree(key)
        if not rel:
            return FileEntry(tree.get("__title__", "Merged folder"), uri(key), "", True)
        folder, _, name = rel.rpartition("/")
        for item in tree.get(folder, []):
            if item.name == name:
                return self._entry(key, folder, item)
        raise FileNotFoundError(f"{rel} isn't in the merged folder")

    def open_read(self, path: str) -> BinaryIO:
        real = (self.stat(path).extra or {}).get("real")
        if not real:
            raise IsADirectoryError(path)
        return open(real, "rb")

    # -- paths (pure string work) ------------------------------------------------------
    def join(self, folder: str, name: str) -> str:
        key, rel = split_uri(folder)
        return uri(key, f"{rel}/{name}" if rel else name)

    def parent(self, path: str) -> Optional[str]:
        key, rel = split_uri(path)
        if not rel:
            return None
        return uri(key, rel.rpartition("/")[0])

    def basename(self, path: str) -> str:
        key, rel = split_uri(path)
        if rel:
            return rel.rpartition("/")[2]
        try:
            return self._tree(key).get("__title__", "Merged folder")
        except FileNotFoundError:
            return "Merged folder"

    def normalize(self, path: str) -> str:
        key, rel = split_uri(path)
        return uri(key, rel)

    def is_inside(self, path: str, folder: str) -> bool:
        a, b = self.normalize(path).rstrip("/"), self.normalize(folder).rstrip("/")
        return a == b or a.startswith(b + "/")

    def breadcrumbs(self, path: str) -> List[Tuple[str, str]]:
        key, rel = split_uri(path)
        crumbs = [(self.basename(uri(key)), uri(key))]
        acc = ""
        for part in [p for p in rel.split("/") if p]:
            acc = f"{acc}/{part}" if acc else part
            crumbs.append((part, uri(key, acc)))
        return crumbs

    def display(self, path: str) -> str:
        key, rel = split_uri(path)
        return f"{self.basename(uri(key))}/{rel}" if rel else self.basename(uri(key))

    # -- changing things: refused ---------------------------------------------------------
    def _refuse(self, *_args, **_kw):
        raise PermissionError(READ_ONLY)

    mkdir = rename = remove_file = remove_dir = open_write = set_mtime = _refuse

    def remove_tree(self, path: str, token=None) -> None:
        self._refuse()

    def disk_usage(self, path: str):
        return None
