"""Small helpers for turning numbers, times and errors into human-friendly text.

How sizes and dates look is chosen once with ``configure()`` (Settings ->
Views -> Dates and sizes; app.py calls it at start-up and whenever those settings
change), so the functions themselves stay as fast as before - they run for
every visible cell of every file list.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Optional

# size units: (divisor, unit names)
SIZE_UNITS = {
    "binary": (1024, ["B", "KB", "MB", "GB", "TB", "PB"]),        # Windows Explorer's way
    "decimal": (1000, ["B", "kB", "MB", "GB", "TB", "PB"]),       # macOS / GNOME / KDE (SI)
    "iec": (1024, ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]),      # exact IEC names
}
RELATIVE = "relative"                     # "Today 14:03" / "Yesterday 09:12" / "2024-05-01 09:12"
DATE_PRESETS = [RELATIVE, "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M", "%d.%m.%Y %H:%M",
                "%d %b %Y %H:%M", "%m/%d/%Y %I:%M %p", "%Y-%m-%d %H:%M:%S"]
OLDER = "%Y-%m-%d %H:%M"                  # with relative dates: those before yesterday...
OLDER_PRESETS = [p for p in DATE_PRESETS if p != RELATIVE] + ["%Y-%m-%d", "%d %b %Y"]      # ...or like one of these

_divisor, _units = SIZE_UNITS["binary"]
_date_pattern, _older = RELATIVE, OLDER
_size_column = "short"


def configure(size_units: str = "binary", date_format: str = RELATIVE, older_dates: str = OLDER,
              size_column: str = "short") -> None:
    """Choose how human_size, human_time and size_cell write things (unknown values -> the defaults)."""
    global _divisor, _units, _date_pattern, _older, _size_column
    _divisor, _units = SIZE_UNITS.get(size_units, SIZE_UNITS["binary"])
    _date_pattern = date_format if (date_format == RELATIVE or "%" in str(date_format or "")) else RELATIVE
    _older = older_dates if "%" in str(older_dates or "") else OLDER
    _size_column = size_column
    _times.clear()


def configure_from(get) -> None:
    """...as the settings say (``get``: Settings.get)."""
    configure(get("view.size_units", "binary"), get("view.date_format", RELATIVE), get("view.older_dates", OLDER),
              get("view.size_column", "short"))


def human_size(num_bytes: float) -> str:
    """1536 -> '1.5 KB'"""
    size = float(num_bytes)
    for unit in _units:
        if size < _divisor or unit == _units[-1]:
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
        size /= _divisor
    return f"{size:.1f} {_units[-1]}"


def size_cell(num_bytes: int) -> str:
    """A size in the Size column: as everywhere, or in kilobytes ("1,536 KB"), or every byte of it ("1,572,864")."""
    if _size_column == "bytes":
        return f"{num_bytes:,}"
    if _size_column == "thousands":
        return f"{-(-num_bytes // _divisor):,} {_units[1]}"          # (rounded up: 1 byte is 1 KB, as Explorer has it)
    return human_size(num_bytes)


_times: dict = {}                    # timestamp -> text, for the current minute (views ask every frame)
_times_minute = -1


def human_time(timestamp: float) -> str:
    """Seconds-since-epoch -> 'Today 14:03' / '2024-05-01 09:12' (or the chosen pattern).
    Remembered for the current minute: a view asks again for every row on every repaint,
    and "Today" / "Yesterday" only change with the clock."""
    global _times_minute
    minute = int(time.time() // 60)
    if minute != _times_minute or len(_times) > 50000:
        _times.clear()
        _times_minute = minute
    text = _times.get(timestamp)
    if text is None:
        text = _times[timestamp] = _human_time(timestamp)
    return text


def _human_time(timestamp: float) -> str:
    if not timestamp:
        return ""
    try:
        dt = datetime.fromtimestamp(timestamp)
    except (OverflowError, OSError, ValueError):
        return ""
    if _date_pattern != RELATIVE:
        try:
            return dt.strftime(_date_pattern)
        except ValueError:
            return dt.strftime("%Y-%m-%d %H:%M")
    today = datetime.now().date()
    if dt.date() == today:
        return "Today " + dt.strftime(_clock())
    if (today - dt.date()).days == 1:
        return "Yesterday " + dt.strftime(_clock())
    try:
        return dt.strftime(_older)
    except ValueError:
        return dt.strftime(OLDER)


def _clock() -> str:
    """The time of day, as the older dates have it: 24 hours, or am and pm."""
    return "%I:%M %p" if "%I" in _older or "%p" in _older else "%H:%M"


def example_time(pattern: str) -> str:
    """What ``pattern`` makes of right now - for the Settings tab's choices."""
    if pattern == RELATIVE:
        return "Today " + datetime.now().strftime(_clock())
    try:
        return datetime.now().strftime(pattern)
    except ValueError:
        return pattern


def reason(exc: BaseException) -> str:
    """Why something failed, in the system's words: "Permission denied" - without its number and the path."""
    return getattr(exc, "strerror", None) or str(exc) or exc.__class__.__name__


def plural(n: int, word: str, more: str = "") -> str:
    """(1, "file") -> "1 file"; (1200, "file") -> "1,200 files"; with ``more`` "+": "1,200+ files"."""
    return f"{n:,}{more} {word}" + ("" if n == 1 and not more else "s")


def time_taken(seconds: Optional[float]) -> str:
    """42 -> "42 s"; 3727 -> "1 h 02 min". (How long a film is: services/metadata/tools.duration.)"""
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


def time_left(seconds: Optional[float]) -> str:
    """An estimate, in steps that don't change with every tick: "about 40 s", "about 3 min", "about 1 h 20 min"."""
    if seconds is None:
        return ""
    if seconds < 5:
        return "a few seconds"
    if seconds < 55:
        return f"about {-(-int(seconds) // 5) * 5} s"
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"about {minutes} min"
    if minutes < 600:
        minutes = round(minutes / 5) * 5
        return f"about {minutes // 60} h {minutes % 60:02d} min"
    return f"about {minutes // 60} h" if minutes < 60 * 72 else "days"


def elapsed(start: float) -> str:
    secs = time.monotonic() - start
    return f"{secs * 1000:.0f} ms" if secs < 1 else f"{secs:.1f} s"


def ago(stamp: float) -> str:
    """How long ago ``stamp`` (time.time()) was: "just now", "12 min ago", "3 h ago", else the date."""
    seconds = max(0.0, time.time() - stamp)
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    return human_time(stamp)
