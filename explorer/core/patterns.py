"""
Names to leave out, the way people write them:

    Thumbs.db       a file or folder with that name, wherever it is
    ~$*             wildcards: * is any text, ? one character
    logs/           folders only (logs\\ is the same)
    Website/cache   that one place, counted from the top folder

Capitals don't matter. Used by Duplicates (its Ignore list) and Sync ("Leaves out"). Plain Python.
"""
from __future__ import annotations

import fnmatch
import re
from typing import Iterable, List, Optional


def _any_of(patterns: List[str]) -> "Optional[re.Pattern]":
    return re.compile("|".join(fnmatch.translate(p) for p in patterns)) if patterns else None


class Patterns:
    def __init__(self, patterns: Iterable[str]) -> None:
        names: List[str] = []
        places: List[str] = []
        folder_names: List[str] = []
        folder_places: List[str] = []
        for written in patterns:
            text = written.replace("\\", "/").lower()
            text = text.strip() or text
            wanted = text.strip("/")
            if not wanted:
                continue
            if "/" in wanted:
                (folder_places if text.endswith("/") else places).append(wanted)
            else:
                (folder_names if text.endswith("/") else names).append(wanted)
        self._name, self._place = _any_of(names), _any_of(places)
        self._folder_name, self._folder_place = _any_of(folder_names), _any_of(folder_places)

    def __call__(self, rel: str, name: str, is_dir: bool = False) -> bool:
        """``rel``: the way to the item from the top folder, with "/" between its parts."""
        low = name.lower()
        if self._name is not None and self._name.match(low):
            return True
        if is_dir and self._folder_name is not None and self._folder_name.match(low):
            return True
        if self._place is not None or self._folder_place is not None:
            low = rel.lower()
            return bool(self._place is not None and self._place.match(low) or
                        is_dir and self._folder_place is not None and self._folder_place.match(low))
        return False
