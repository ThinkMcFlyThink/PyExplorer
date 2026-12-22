"""
IndexManager - keeps the search indexes: which folders are indexed, building
new ones, saving them to disk, and keeping them up to date.

    manager.index_for("/home/me/Photos")   # an index that covers this folder, or None
    manager.build("/home/me", token)       # read it from disk (blocking, worker thread)
    manager.announce("/home/me")           # tell open Search tabs a new index is there
    manager.computer_roots()               # what "whole computer" means here
    manager.folder_changed("/home/me/x")   # something changed there: patch the index soon

Freshness, without a background service:
  * indexes are saved to ~/.cache/pyexplorer/index (the whole-computer index
    loads in a moment instead of being rebuilt) - when PyExplorer starts,
    or at the first search if "search.load_at_start" is off (saves memory);
  * folders the app itself changes, and folders open in a tab (the folder
    watcher), are patched into the index within a couple of seconds. On the disk
    only their names are added to the saved index, and they are read again when it
    is loaded: a big one is 100 MB and more, too much to write for every change;
  * an index older than "search.refresh_minutes" still answers instantly, and
    a fresh one is built in the background and swapped in. ``on_updated(root)``
    is then called so open Search tabs can quietly re-run.

Memory: a while after the last search, what only makes searching quicker goes (a third of an
index); with "search.keep_minutes" the indexes themselves, until the next search loads them again.

Shared: Disk usage reads folders through here too (its scans are index builds,
and it builds its tree from an index that is fresh enough), so a folder read for
one is not read again for the other. Two builds of the same folder at once
become one: the second waits for the first, showing its progress.

Plain Python - the app passes in a ``post`` function to hand ``on_updated``
calls to the UI thread.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from ..core.pace import give_back
from ..core.paths import is_inside, make_private
from ..core.platform_info import IS_LINUX, IS_MAC, IS_WINDOWS
from ..core.tasks import Cancelled, CancelToken
from .file_index import FileIndex
from .index_build import BuildStatus, build_from_entries, build_local, list_local, patched, row_of
from .walker import auto_workers, parallel_walk

log = logging.getLogger(__name__)

# Never index these (virtual / huge / pointless): the same as the folder walker skips.
SYSTEM_SKIP = (["/proc", "/sys", "/dev", "/run", "/snap", "/var/lib/docker", "/var/snap"] if IS_LINUX else
               ["/System/Volumes", "/dev", "/private/var/vm", "/Volumes"] if IS_MAC else [])
PATCH_DELAY = 1.5                    # seconds of quiet before changed folders are patched in
REST_AFTER = 60.0                    # seconds after the last search: its lower-case copies leave memory
NOTED = 1000                         # changed folders noted in a saved index before it is written anew


class IndexManager:
    def __init__(self, vfs, settings, cache_dir: str, devices: Callable[[], list] = lambda: [],
                 post: Callable = lambda fn, *a: fn(*a), on_updated: Callable[[str], None] = lambda root: None
                 ) -> None:
        self._vfs = vfs
        self._settings = settings
        self._cache_dir = cache_dir
        self._devices = devices
        self._post = post
        self._on_updated = on_updated
        self._indexes: Dict[str, FileIndex] = {}
        self._used: Dict[str, float] = {}             # root -> last used (to drop old ones when memory is tight)
        self._building: Dict[str, Tuple[threading.Event, BuildStatus]] = {}
        self._refreshing: set = set()
        self._lock = threading.RLock()
        self._dirty: Dict[str, set] = {}              # root -> folders to patch
        self._missed: Set[str] = set()                # ...while no index was loaded that could tell the root
        self._patch_timer: Optional[threading.Timer] = None
        self._noted: Dict[str, Set[str]] = {}         # root of a saved index -> folders changed since it was written
        self._disk_lock = threading.Lock()
        self._closed = False
        self._searches = 0                            # running now
        self._last_search = 0.0
        self._rest_timer: Optional[threading.Timer] = None
        # The indexes saved last time are read once, before the first search needs them
        # (so a restored Search tab never rebuilds what is on disk).
        self._load_lock = threading.Lock()
        self.loaded = False

    # -- what exists -------------------------------------------------------------
    def index_for(self, location: str) -> Optional[FileIndex]:
        """The smallest index whose root contains ``location`` (or None)."""
        with self._lock:
            best = None
            for root, idx in self._indexes.items():
                if is_inside(location, root) and (best is None or len(root) > len(best.root)):
                    best = idx
            if best is not None:
                self._used[best.root] = time.time()
            return best

    def roots(self) -> List[str]:
        with self._lock:
            return list(self._indexes)

    def is_stale(self, idx: FileIndex) -> bool:
        minutes = float(self._settings.get("search.refresh_minutes", 30) or 0)
        return minutes > 0 and time.time() - idx.built_at > minutes * 60 or idx.worn

    # -- "whole computer" ----------------------------------------------------------------
    def computer_roots(self) -> List[str]:
        """Linux/macOS: "/" (USB drives etc. are mounted inside it). Windows: every
        local drive letter. Network drives only if the setting allows."""
        if IS_WINDOWS:
            with_network = bool(self._settings.get("search.index_network", False))
            roots = [d.path for d in self._devices() if d.mounted and
                     (d.section == "drives" or (with_network and d.section == "network"))
                     and len(d.path) <= 3]
            return roots or ["C:\\"]
        return ["/"]

    def skip_for(self, root: str) -> List[str]:
        """Folders not to enter while indexing ``root``: system folders, and
        network / cloud mounts (slow, and may be huge) unless allowed."""
        skip = list(SYSTEM_SKIP)
        if not self._settings.get("search.index_network", False):
            for d in self._devices():
                if d.section in ("network", "cloud") and d.path != root and is_inside(d.path, root):
                    skip.append(d.path)
        skip += [p for p in (self._settings.get("search.skip_folders", []) or []) if p]
        return [s for s in skip if s != root]

    # -- building ---------------------------------------------------------------------------
    def build(self, root: str, token: CancelToken,
              progress: Callable[[BuildStatus], None] = lambda status: None) -> FileIndex:
        """Read ``root`` completely (blocking; worker thread). ``progress(status)`` is
        called a few times a second. If another thread is already building it (Search
        and Disk usage at once), wait for that one instead of doing it twice."""
        started = time.time()
        with self._lock:
            waiting = self._building.get(root)
            if waiting is None:
                status = BuildStatus()
                self._building[root] = (threading.Event(), status)
        if waiting is not None:
            done, status = waiting
            while not done.wait(0.25):
                if token.cancelled:
                    raise Cancelled()
                progress(status)
            idx = self.index_for(root)
            if idx is not None and idx.built_at >= started and idx.folder_id(root) is not None:
                return idx
            return self.build(root, token, progress)   # that one was cancelled (or went wrong)
        try:
            idx = self._read(root, token, progress, status)
            self._store(idx)
            self._save_soon(root)
            return idx
        finally:
            with self._lock:
                self._building.pop(root)[0].set()

    def building(self, root: str) -> bool:
        """Is ``root`` being read right now (by Search or Disk usage)?"""
        with self._lock:
            return root in self._building

    def announce(self, root: str) -> None:
        """A new index of ``root`` was built outside a search (e.g. by Disk usage):
        open Search tabs bring themselves up to date."""
        self._notify(root)

    def _read(self, root: str, token: CancelToken, progress: Callable[[BuildStatus], None],
              status: BuildStatus) -> FileIndex:
        fs = self._vfs.resolve(root)
        if fs.is_local:
            return build_local(root, skip=self.skip_for(root), token=token, progress=progress, status=status)
        sep = "\\" if "\\" in root and "/" not in root else "/"

        def walk(emit):
            def counted(batch):
                emit(batch)
                status.entries += len(batch)
                status.folders += sum(1 for e in batch if e.is_dir)
                status.bytes += sum(int(e.size or 0) for e in batch if not e.is_dir)
                status.current = batch[-1].parent if batch else status.current
                progress(status)
            parallel_walk(fs, root, token, counted, workers=auto_workers(fs, int(self._settings.get("search.workers", 0) or 0)))
        idx = build_from_entries(root, sep, walk)
        if token.cancelled:
            raise Cancelled()
        return idx

    def _store(self, idx: FileIndex) -> None:
        with self._lock:
            # A bigger index makes the ones inside it redundant.
            for root in [r for r in self._indexes if r != idx.root and is_inside(r, idx.root)]:
                self.forget(root)
            self._indexes[idx.root] = idx
            self._used[idx.root] = time.time()
            limit = int(self._settings.get("search.max_index_entries", 8_000_000) or 0)
            whole = set(self.computer_roots())
            while limit and sum(i.count for i in self._indexes.values()) > limit:
                spare = [r for r in self._indexes if r not in whole and r != idx.root]
                if not spare:
                    break
                oldest = min(spare, key=lambda r: self._used.get(r, 0))
                del self._indexes[oldest]

    def refresh_in_background(self, root: str, runner) -> None:
        """Rebuild ``root`` without blocking anyone; searches keep using the old
        index until the new one is ready."""
        with self._lock:
            if root in self._refreshing or root in self._building:
                return
            self._refreshing.add(root)

        def work():
            try:
                with self.searching():
                    self.build(root, CancelToken())
            finally:
                with self._lock:
                    self._refreshing.discard(root)
            return root
        runner.submit(work, pool="search", on_done=lambda r: self._notify(r))

    def _notify(self, root: str) -> None:
        if not self._closed:
            self._post(self._on_updated, root)

    def forget(self, root: str) -> None:
        """Drop the index of ``root``, and its saved copy."""
        with self._lock:
            self._indexes.pop(root, None)
            self._used.pop(root, None)
            self._noted.pop(root, None)
        _remove(self._file_for(root))

    # -- keeping it current ------------------------------------------------------------------
    def folder_changed(self, folder: str) -> None:
        """Called (any thread) when something inside ``folder`` changed."""
        with self._lock:
            if not self.loaded and len(self._missed) < NOTED:
                self._missed.add(folder)
            roots = [root for root in self._indexes if is_inside(folder, root)]
            for root in roots:
                self._dirty.setdefault(root, set()).add(folder)
            if roots:
                self._patch_soon()

    def _patch_soon(self) -> None:
        if self._closed:
            return
        if self._patch_timer is not None:
            self._patch_timer.cancel()
        self._patch_timer = _timer(PATCH_DELAY, self._apply_patches)

    def _apply_patches(self) -> None:
        with self._lock:
            work, self._dirty = self._dirty, {}
        for root, folders in work.items():
            idx = self._indexes.get(root)
            if idx is None:
                continue
            try:
                new = patched(idx, folders, self.skip_for(root), idx.built_at, self._lister(root))
            except Exception:  # noqa: BLE001 - a failed patch just means a slightly stale index
                log.exception("Patching the search index failed")
                continue
            with self._lock:
                if self._indexes.get(root) is not idx:  # replaced meanwhile (a full rebuild, a bigger index)
                    continue
                self._indexes[root] = new
            self._note(root, folders)
            self._notify(root)

    def _lister(self, root: str) -> Callable[..., list]:
        fs = self._vfs.resolve(root)
        return list_local if fs.is_local else lambda folder, _device=None: [row_of(e) for e in fs.list_dir(folder)]

    # -- memory --------------------------------------------------------------------------------
    @contextmanager
    def searching(self):
        """Around whatever needs the indexes, ``ensure_loaded`` too: a while after the last one they are put to rest."""
        with self._lock:
            self._searches += 1
        try:
            yield
        finally:
            with self._lock:
                self._searches -= 1
                self._last_search = time.monotonic()
                if self._rest_timer is None and not self._closed:
                    self._rest_timer = _timer(REST_AFTER, self._rest)

    def _rest(self) -> None:
        with self._lock:
            quiet = 0.0 if self._searches else time.monotonic() - self._last_search
            keep = 60 * float(self._settings.get("search.keep_minutes", 0) or 0)
            wait = REST_AFTER - quiet
            if quiet >= REST_AFTER - 0.1:
                for idx in self._indexes.values():
                    idx.rest()
                wait = keep - quiet
                if keep and wait <= 0.1:
                    # Those that aren't saved (of a network folder) stay.
                    self._indexes = {root: idx for root, idx in self._indexes.items() if root not in self._noted}
                    self.loaded = False
                give_back()
            self._rest_timer = _timer(wait, self._rest) if wait > 0.1 and not self._closed else None

    # -- on disk ---------------------------------------------------------------------------------
    def _file_for(self, root: str) -> str:
        return os.path.join(self._cache_dir, hashlib.sha1(root.encode("utf-8")).hexdigest()[:16] + ".idx")

    def _save_soon(self, root: str) -> None:
        if self._vfs.resolve(root).is_local:            # (remote indexes are kept for this session only)
            threading.Thread(target=self._save, args=(root,), daemon=True, name="px-index-save").start()

    def _save(self, root: str) -> None:
        """Write the index of ``root``, as it is now, to the disk."""
        path = self._file_for(root)
        tmp = path + ".tmp"
        with self._disk_lock:
            idx = self._indexes.get(root)
            if idx is None:
                return
            try:
                make_private(self._cache_dir)           # file names can be private: 700, files 600
                # (O_BINARY: Windows would otherwise write "\n" bytes of the pickle as "\r\n")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
                with os.fdopen(fd, "wb") as fh:
                    idx.write(fh)
                os.replace(tmp, path)
                self._noted[root] = set()
            except OSError:
                log.warning("Could not save the search index for %s", root, exc_info=True)

    def _note(self, root: str, folders: Iterable[str]) -> None:
        """At the end of the saved index of ``root``: these folders have changed. (What is saved in the meantime has the
        change in it; then they are read once more than needed.)"""
        with self._disk_lock:
            noted = self._noted.get(root)
            if noted is None:
                return                                  # not saved
            new = set(folders) - noted
            noted |= new
            if new and len(noted) <= NOTED:
                try:
                    with open(self._file_for(root), "ab") as fh:
                        FileIndex.write_changed(fh, new)
                except OSError:
                    log.warning("Could not add to the saved search index of %s", root, exc_info=True)
        if len(noted) > NOTED:
            self._save_soon(root)

    def ensure_loaded(self, cancelled: Callable[[], bool] = lambda: False) -> bool:
        """Read the indexes saved last time, once (blocking: call from a worker thread).
        If another thread is reading them, wait for it. False if ``cancelled()`` first."""
        while not self._load_lock.acquire(timeout=0.1):
            if cancelled():
                return False
        try:
            if not self.loaded:
                self.load_saved()
                self.loaded = True
        finally:
            self._load_lock.release()
        return True

    def load_saved(self) -> int:
        """Read the saved indexes; how many were read. Files that are no use any more are
        deleted: an old format, a damaged file, a folder that is gone, or one inside a bigger
        index (that one answers for it)."""
        try:
            files = [os.path.join(self._cache_dir, n) for n in os.listdir(self._cache_dir) if n.endswith(".idx")]
        except OSError:
            return 0
        found: Dict[str, tuple] = {}                 # root -> (index, file, folders changed since)
        for path in files:
            try:
                with open(path, "rb") as fh:
                    idx, changed = FileIndex.read(fh)
            except Exception:  # noqa: BLE001 - old format / damaged file / not ours: just rebuild later
                _remove(path)
                continue
            if not os.path.isdir(idx.root):
                _remove(path)
                continue
            if idx.root in found and found[idx.root][0].built_at >= idx.built_at:
                _remove(path)
                continue
            found[idx.root] = (idx, path, changed)
        loaded = 0
        with self._lock:
            missed, self._missed = self._missed, set()
        for root, (idx, path, changed) in found.items():
            if any(other != root and is_inside(root, other) for other in found):
                _remove(path)
                continue
            with self._lock:
                current = self._indexes.get(root)
                if current is None or current.built_at < idx.built_at:
                    self._indexes[root] = idx
                    self._noted[root] = set(changed)
                    loaded += 1
                    late = {f for f in missed if is_inside(f, root)}.union(changed)
                    if late:                         # (read again in a moment: the search needn't wait for it)
                        self._dirty.setdefault(root, set()).update(late)
                        self._patch_soon()
        return loaded

    def close(self) -> None:
        self._closed = True
        with self._lock:
            for timer in (self._patch_timer, self._rest_timer):
                if timer is not None:
                    timer.cancel()


def _timer(seconds: float, fn: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(seconds, fn)
    timer.daemon = True
    timer.start()
    return timer


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


