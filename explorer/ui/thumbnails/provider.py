"""
ThumbnailProvider - a picture of each file, made once and remembered: in memory (what is shown), and
on disk for the slow ones (disk_cache.py). The model asks; the picture comes later.

    icon = provider.get(path, mtime, size, file_size, on_ready, wanted, tag)
        a QIcon - or None while it is made (``on_ready()`` is called when it is there), and None for
        a file that has no picture (asked again, it stays None).
    provider.handles(ext)       does this kind of file have a maker, switched on in Settings?

What was asked for last is made first: it is what is on screen now. What nobody wants any more
(``wanted()`` says no: the folder was left) is never made. Quick pictures and slow ones (a video
frame takes FFmpeg a second) go in lanes of their own, so a folder of films never holds up its photos.
Only the last step - turning the finished picture into an icon - runs on the UI thread.
"""
from __future__ import annotations

import logging
import math
import os
from collections import OrderedDict
from typing import Any, Callable, Dict, Hashable, Optional, Tuple

from PySide6.QtGui import QGuiApplication, QIcon, QImage, QPixmap

from ...core.fileinfo import ext_of
from ...core.pace import give_way
from ...core.paths import thumbnails_dir
from ...core.tasks import Cancelled, CancelToken
from ..icon_cache import IconCache
from . import makers as makers_module
from .disk_cache import DiskCache, bucket
from .looks import dress
from .pictures import fit, read

log = logging.getLogger(__name__)

MB = 1024 * 1024
CACHE_BYTES = 96 * MB                    # thumbnails kept in memory (as Settings says): ~2,600 at 96 px, ~370 at 256 px
MAX_FAILED = 20000                       # files that gave no picture, remembered (not asked again)
QUEUE_MAX = 2000                         # waiting to be made, per lane (beyond that the oldest are dropped)
LANES = {False: ("thumb", 3), True: ("thumb_slow", 2)}      # maker.slow -> (runner pool, how many at once)

Key = Tuple[str, float, int]


class _Job:
    __slots__ = ("key", "maker", "file_size", "waiters")

    def __init__(self, key: Key, maker, file_size: int) -> None:
        self.key = key
        self.maker = maker
        self.file_size = file_size
        self.waiters: Dict[Hashable, Tuple[Callable[[], None], Optional[Callable[[], bool]]]] = {}

    def wanted(self) -> bool:
        return any(wanted is None or wanted() for _ready, wanted in self.waiters.values())


def make_thumbnail(path: str, mtime: float, file_size: int, pixels: int, maker, disk: Optional[DiskCache],
                   scale: float, token: CancelToken) -> Optional[QImage]:
    """Worker thread: the thumbnail, at most ``pixels`` x ``pixels`` device pixels and dressed for its
    kind - or None. Made at a standard size (and kept on disk, if that is on); a kept one is used instead."""
    give_way()
    if not maker.reads(ext_of(os.path.basename(path))):
        return None
    keeps = disk is not None and disk.keeps(path)
    _folder, size = bucket(pixels)
    try:
        image = disk.load(path, mtime, pixels) if keeps else None
        if image is None:
            if keeps and disk.failed(path, mtime):
                return None
            give_way()
            made = maker.make(path, size, token)
            give_way()
            image = fit(made, size) if isinstance(made, QImage) else read(made, size) if made else None
            if image is None or image.isNull():
                if keeps:
                    disk.save_failure(path, mtime)      # (no picture in it: not asked again until it changes)
                return None
            if keeps and maker.keep(file_size):
                disk.save(path, mtime, file_size, image, pixels)
    except (Cancelled, TimeoutError):
        return None                                      # (not now: maybe next time)
    except Exception:  # noqa: BLE001 - a damaged file shows its type's icon, nothing worse
        log.debug("No thumbnail for %s", path, exc_info=True)
        if keeps:
            disk.save_failure(path, mtime)
        return None
    image = fit(image, pixels)
    image.setDevicePixelRatio(scale)
    return dress(image, maker.look)


class ThumbnailProvider:
    def __init__(self, runner, settings=None, bus=None) -> None:
        self._runner = runner
        self._settings = settings
        self._cache = IconCache(CACHE_BYTES)
        self._jobs: Dict[Key, _Job] = {}
        self._queues: Dict[bool, "OrderedDict[Key, _Job]"] = {False: OrderedDict(), True: OrderedDict()}
        self._running = {False: 0, True: 0}
        self._failed: set = set()
        self._token = CancelToken()
        app = QGuiApplication.instance()
        self.scale = float(app.devicePixelRatio()) if app is not None else 1.0    # (the sharpest screen's)
        self._by_ext: Dict[str, Any] = {}
        self._disk: Optional[DiskCache] = None
        self.refresh_settings()
        if bus is not None:
            from ...core.events import Topics
            bus.subscribe(Topics.SETTINGS_CHANGED, self._on_setting)

    # -- what is made ---------------------------------------------------------------------------
    def _on_setting(self, key: str = "", **_) -> None:
        if key.startswith("thumbnails."):
            self.refresh_settings()

    def refresh_settings(self) -> None:
        """Which kinds are switched on, and whether they are kept on disk (Settings → Views → Thumbnails)."""
        get = self._settings.get if self._settings is not None else (lambda _key, default=None: default)
        self._by_ext = makers_module.by_extension(lambda kind: bool(get(f"thumbnails.{kind}", True)))
        self._disk = DiskCache(thumbnails_dir(), makers_module.abilities()) \
            if get("thumbnails.keep_on_disk", True) else None
        self._cache.budget = int(get("thumbnails.memory_mb", CACHE_BYTES // MB)) * MB
        biggest = int(get("thumbnails.max_mb", 80)) * MB
        if biggest != makers_module.MAX_PICTURE_BYTES:
            makers_module.MAX_PICTURE_BYTES = biggest
            self._failed.clear()                             # (those that were too big may be made now)

    def handles(self, ext: str) -> bool:
        return ext in self._by_ext

    # -- asking -----------------------------------------------------------------------------------
    def get(self, path: str, mtime: float, size: int, file_size: int, on_ready: Callable[[], None],
            wanted: Optional[Callable[[], bool]] = None, tag: Hashable = None) -> Optional[QIcon]:
        """The thumbnail at ``size`` (logical) pixels, or None while it is made / if there is none.
        ``tag`` names who asks (asked again by the same, one call of ``on_ready`` is enough)."""
        key = (path, mtime, size)
        icon = self._cache.get(key)
        if icon is not None:
            return icon
        if (path, mtime) in self._failed:
            return None
        maker = self._by_ext.get(ext_of(os.path.basename(path)))
        if maker is None:
            return None
        who = tag if tag is not None else id(on_ready)
        job = self._jobs.get(key)
        if job is not None:
            job.waiters[who] = (on_ready, wanted)
            queue = self._queues[job.maker.slow]
            if key in queue:
                queue.move_to_end(key)                   # asked again: it is on screen now
            return None
        job = self._jobs[key] = _Job(key, maker, file_size)
        job.waiters[who] = (on_ready, wanted)
        queue = self._queues[maker.slow]
        queue[key] = job
        while len(queue) > QUEUE_MAX:
            old, _ = queue.popitem(last=False)
            self._jobs.pop(old, None)
        self._pump(maker.slow)
        return None

    def _pump(self, slow: bool) -> None:
        pool, at_once = LANES[slow]
        queue = self._queues[slow]
        while self._running[slow] < at_once and queue:
            key, job = queue.popitem(last=True)          # the newest first
            if not job.wanted():
                self._jobs.pop(key, None)
                continue
            self._running[slow] += 1
            path, mtime, size = key
            self._runner.submit(make_thumbnail, path, mtime, job.file_size, max(1, math.ceil(size * self.scale)),
                                job.maker, self._disk, self.scale, self._token, pool=pool,
                                on_done=lambda image, job=job: self._done(job, image),
                                on_error=lambda _exc, job=job: self._done(job, None))

    def _done(self, job: _Job, image: Optional[QImage]) -> None:     # UI thread
        self._running[job.maker.slow] -= 1
        self._jobs.pop(job.key, None)
        if image is None:
            if len(self._failed) >= MAX_FAILED:
                self._failed.clear()
            self._failed.add(job.key[:2])
        else:
            self._cache.put(job.key, QIcon(QPixmap.fromImage(image)), image.width() * image.height() * 4)
            for on_ready, _wanted in job.waiters.values():
                on_ready()
        self._pump(job.maker.slow)

    def close(self) -> None:
        """Stop what is being made (the app is closing)."""
        self._token.cancel()
