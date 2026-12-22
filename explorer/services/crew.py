"""
How many threads help? For jobs of which there are thousands: folders to be read (walker.py), files to be looked into. No Qt.

A disk that has to look for them, or a server far away, answers several questions at once nearly as fast as one. But
what the system still has in memory comes at once, and then Python is what takes the time, which lets one thread
compute at a time: three only take turns, thousands of times a second. (300,000 files listed: 2.2 s with one thread, 5.7
with three, at five times the work for the processor.) So it begins with one, and measures: as long as those at work
mostly wait, more join in; when they get in each other's way, some leave.

    more_threads(part, at_work, most, jobs)       the rule
    Crew(4).map(fn, items)                        fn of each of them, by as many threads as help; the answers in order
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional, Sequence

from ..core.pace import give_way
from ..core.platform_info import IS_WINDOWS

LOOK_EVERY = 0.1 if IS_WINDOWS else 0.02        # seconds. (Windows counts what a thread computes in steps of 16 ms)
WAITING, CROWDED = 0.5, 1.2


def more_threads(part: float, at_work: int, most: int, jobs: int) -> int:
    """How many more would help with ``jobs`` that nobody does yet? (-1: one less would.) ``part``: how much of the
    time those at work computed, all of them together."""
    if part > CROWDED and at_work > 1:
        return -1
    return max(0, min(at_work, most - at_work, jobs - at_work + 1)) if part < WAITING else 0


class Crew:
    def __init__(self, most: int, name: str = "px-crew") -> None:
        self.most, self.name = most, name
        self.at_work = 1                        # (one: whoever asks for it)
        self._pool: Optional[ThreadPoolExecutor] = None
        self._took = self._computed = 0.0

    def map(self, fn: Callable[[Any], Any], items: Sequence) -> list:
        out: list = [None] * len(items)
        left = iter(enumerate(items))           # (each thread takes the next one from it)

        def some() -> float:
            before = time.thread_time()
            for n, item in left:
                give_way()
                out[n] = fn(item)
            return time.thread_time() - before

        began = time.monotonic()
        if self.at_work == 1:
            self._computed += some()
        else:
            self._pool = self._pool or ThreadPoolExecutor(self.most, thread_name_prefix=self.name)
            self._computed += sum(f.result() for f in [self._pool.submit(some) for _ in range(self.at_work)])
        self._took += time.monotonic() - began
        if self._took >= LOOK_EVERY:
            self.at_work += more_threads(self._computed / self._took, self.at_work, self.most, len(items))
            self._took = self._computed = 0.0
        return out

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
