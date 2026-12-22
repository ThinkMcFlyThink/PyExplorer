"""
FolderColors - remembers a custom colour for any folder (local or remote).

Stored as {"/path/to/folder": "#e57373", ...} in folder_colors.json.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional, Tuple

from .events import EventBus, Topics
from .paths import folder_key
from .storage import JsonStore

# The quick-pick palette shown in the context menu: (label, colour)
PALETTE = [
    ("Red", "#e5534b"), ("Orange", "#f0883e"), ("Yellow", "#e3b341"), ("Green", "#57ab5a"),
    ("Teal", "#39c5bb"), ("Blue", "#539bf5"), ("Purple", "#986ee2"), ("Pink", "#e275ad"),
    ("Brown", "#a1785c"), ("Grey", "#8b949e"),
]


class FolderColors:
    def __init__(self, store: JsonStore, bus: EventBus) -> None:
        self._store = store
        self._bus = bus
        self._colors: Dict[str, str] = dict(store.load(default={}) or {})

    def get(self, path: str) -> Optional[str]:
        if not self._colors:        # fast path: most people colour few folders
            return None
        return self._colors.get(folder_key(path))

    def set(self, path: str, color: Optional[str]) -> None:
        key = folder_key(path)
        if color:
            self._colors[key] = color
        else:
            self._colors.pop(key, None)
        self._store.save(self._colors)
        self._bus.publish(Topics.FOLDER_COLORS_CHANGED, path=path)

    def renamed(self, pairs: Iterable[Tuple[str, str]]) -> None:
        """Folders have other names now, (old, new): each keeps its colour. (Two may have changed places.)"""
        if self._colors:
            there = {folder_key(new): self._colors.pop(folder_key(old), None) for old, new in pairs}
            there = {key: colour for key, colour in there.items() if colour}
            if there:
                self._colors.update(there)
                self._store.save(self._colors)
