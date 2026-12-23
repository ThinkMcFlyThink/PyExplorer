"""
How long the rest of a transfer will take. Plain Python.

    forecast = Forecast()
    forecast.add(0.5, 60_000_000, 12)        in half a second so many bytes were gone through, and so many files
    forecast.seconds(8_000_000_000, 40_000)  -> what so many bytes in so many files will take; None: nothing is known yet

By the bytes alone it can be far off: a file takes a while however small it is (it is opened, named, waited for). With the
smallest files first, a hundred megabytes in 50,000 files take minutes, and the hundred gigabytes after them would seem to take
days. So a file counts as if it had some more bytes than it has. How many, shows on the way: with the right number, the
transfer goes through as much of both in every second. As long as that can't be told (all files are alike so far),
the usual number is taken.
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

EXTRA = [1024 << n for n in range(16)]       # what a file may count as besides its size: 1 KB ... 32 MB
USUAL = EXTRA.index(256 * 1024)
DOUBT = 3.0                                  # steps from the usual number that wouldn't be a surprise
SURE = 1e-3                                  # (nothing goes at quite the same speed all the time)
PIECE = 3.0                                  # seconds: shorter ones go up and down with every flush of the disk
FADES = 0.98                                 # what was seen counts less with every piece: half of it after two minutes
RECENT = 15.0                                # seconds: how fast it goes now


class Forecast:
    """(One thread adds, another one may ask: what is there is never changed, only replaced.)"""

    def __init__(self) -> None:
        self._recent: Tuple[Tuple[float, float, float], ...] = ()          # (seconds, bytes, files)
        self._piece = self._all = (0.0, 0.0, 0.0)
        self._sums = [0.0] * 7                                             # how many; tt, tb, tf, bb, bf, ff

    def add(self, seconds: float, size: float, files: float) -> None:
        if seconds <= 0:
            return
        now = (seconds, max(0.0, size), max(0.0, files))                   # (a file that failed is taken back)
        recent, spent = self._recent + (now,), sum(part[0] for part in self._recent) + seconds
        while len(recent) > 1 and spent - recent[0][0] >= RECENT:
            spent -= recent[0][0]
            recent = recent[1:]
        self._recent = recent
        self._all = tuple(map(sum, zip(self._all, now)))
        self._piece = tuple(map(sum, zip(self._piece, now)))
        if self._piece[0] >= PIECE:
            t, b, f = self._piece
            self._sums = [old * FADES + new for old, new in zip(self._sums, (1.0, t * t, t * b, t * f, b * b, b * f, f * f))]
            self._piece = (0.0, 0.0, 0.0)

    @property
    def extra(self) -> int:
        """What a file counts as besides its size: the number that is most likely, by what was seen."""
        pieces = self._sums[0]
        return EXTRA[min(range(len(EXTRA)), key=lambda n: pieces * math.log(SURE + self._misfit(EXTRA[n])) + ((n - USUAL) / DOUBT) ** 2)]

    def _misfit(self, extra: int) -> float:
        """0: with ``extra`` it always went equally fast ... 1: nothing of what was seen fits."""
        _n, tt, tb, tf, bb, bf, ff = self._sums
        square = bb + 2 * extra * bf + extra * extra * ff
        return max(0.0, 1 - (tb + extra * tf) ** 2 / (square * tt)) if square > 0 and tt > 0 else 1.0

    def seconds(self, size: float, files: float) -> Optional[float]:
        extra = self.extra
        for parts in (self._recent, (self._all,)):
            work = sum(b + extra * f for _t, b, f in parts)
            if work > 0:
                return sum(part[0] for part in parts) * (max(0.0, size) + extra * max(0.0, files)) / work
        return None
