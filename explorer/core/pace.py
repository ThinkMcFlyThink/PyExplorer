"""
Python itself, set up for a window that has to answer within a frame. (No Qt.)

    begin()      first thing, when all modules are loaded: threads take turns every half millisecond
    settle()     once the window is there: from now on Python looks for garbage
    tidy()       a tab or a tool was closed
    give_back()  what was freed goes back to the system
    let_go()     a thread frees a great many objects, a few at a time
    breathe()    now and then in a thread whose work can wait
    hurry()      the window is gone: nothing waits for it any more
    window_first()   around a step of the window in which Qt and Python call each other all the time: drawing a list, laying out
                     thousands of rows. (Also as a decorator; and ui/goes_first.py for a whole window.) Meanwhile turns are
                     ten times shorter, and
    give_way()       waits, in the threads that read, search and sort
    by_turns(items)  does it for a loop

Turns: while a folder is read, compared or added up in a worker thread, the window has to wait for Python. By default a
thread may keep it for 5 ms, and drawing one frame takes several turns: a third of the time the window was
below 60 frames a second. With 0.5 ms it is a tenth, and the work itself takes no longer. (With 0.2 it does, when many
threads compute at once: so not all the time. And every call from Qt into Python is a turn: hence no event filter on
the whole application, or on what a list is drawn on, where something else does.)

Garbage: Python looks for objects that only point at each other, every 700 new objects, and now and then through all
there are. In a folder of 50,000 files that stopped the window for 60 ms at a time - and found nothing: nearly all
objects go when the last one that used them does. So it looks among the newest only, every 10,000. What does point at
itself are widgets and what they hold: when a tab or a tool is closed, or another view chosen, Python looks through
everything but the modules: 5 ms, and 20 more for a folder of 50,000 files. tests/test_memory.py sees to it that nothing
else is left lying about. (A function inside another one that calls itself would be.)
"""
from __future__ import annotations

import gc
import sys
import threading
import time
from contextlib import contextmanager
from functools import lru_cache, partial
from typing import Callable, Iterable, Iterator

from .platform_info import IS_LINUX

TURN = 0.0005                            # seconds
QUICK = TURN / 10                        # (while the window goes first)
LOOK_AFTER = (10_000, 1000, 1000)        # new objects; so many times among them, then among the older ones; ...


def begin() -> None:
    sys.setswitchinterval(TURN)
    gc.disable()
    gc.freeze()                          # (what is there now is left out for good: no window, no tab)


first = 0                                # long steps the window is in


@contextmanager
def window_first():
    """(UI thread) Laying out the 50,000 rows of a tree is 150,000 calls from Qt into Python: each is a turn. With a
    thread reading a folder meanwhile it took three times as long, with one that computes a minute. And a list was
    drawn in 45 ms while a search went on, instead of 5."""
    global first
    first += 1
    if first == 1:
        sys.setswitchinterval(QUICK)
    try:
        yield
    finally:
        first -= 1
        if not first:
            sys.setswitchinterval(TURN)


def give_way() -> None:
    """Between two folders, or every few thousand files. (CancelToken.check does it too. Never for long: whatever the
    window does, the work gets done. In the window's own thread it does nothing.)"""
    if first and threading.current_thread() is not threading.main_thread():
        end = time.monotonic() + 1.0
        while first and time.monotonic() < end:
            time.sleep(0.002)


def by_turns(items: Iterable, every: int = 500) -> Iterator:
    """The same items, for a long loop in a worker: now and then the window may go first."""
    for n, item in enumerate(items):
        if n % every == 0:
            give_way()
        yield item


_window_gone = False


def hurry() -> None:
    global _window_gone
    _window_gone = True


def breathe() -> None:
    """Every few hundred steps of a job nobody waits for. (Each time the window calls Python it waits for the step that
    is going on: ten times, while it lays out the status bar.)"""
    if not _window_gone:
        time.sleep(0.003)
        give_way()


def let_go(box: list) -> None:
    """(In the pool "rubbish") ``box`` holds a long list, and nobody else has it any more: 250,000 files that are freed
    at once are 100 ms in which no other thread gets its turn."""
    things = list(box.pop())
    while len(things) > 1000:
        del things[-1000:]
        breathe()


def settle() -> None:
    gc.set_threshold(*LOOK_AFTER)
    gc.enable()


_closed = _gone = 0                      # what was closed so far, and how much of it has gone from memory


def tidy(schedule: Callable[[int, Callable[[], None]], object]) -> None:
    """A moment after the last thing was closed - ``schedule(ms, fn)``: ui/qt_bridge.py - all of it goes from memory."""
    global _closed
    _closed += 1
    schedule(300, partial(_tidy, _closed))


def _tidy(closed: int) -> None:
    global _gone
    if closed == _closed:                # (nothing else was closed meanwhile)
        gc.collect()
        give_back()
        _gone = closed


def give_back() -> None:
    """On Linux the C library keeps what was freed for as long as something made later is in use: of a large search
    index that was dropped, 80 MB stayed. This takes less than a millisecond. (Elsewhere the system sees to it.)"""
    if IS_LINUX and _c_library() is not None:
        _c_library().malloc_trim(0)


@lru_cache(maxsize=None)
def _c_library():
    import ctypes
    library = ctypes.CDLL(None)
    return library if hasattr(library, "malloc_trim") else None      # (not every Linux has it)
