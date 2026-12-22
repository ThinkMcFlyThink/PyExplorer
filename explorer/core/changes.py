"""
What can happen to a file: one set of words, marks and colours, for everything that shows a plan before
it changes something - Rename, Extract, merging copies of a folder, Sync. (No Qt.)

    new         a file or folder that wasn't there
    overwrite   a file takes the place of another one of the same name
    rename      it gets another name, or another folder; nothing is copied
    delete      it goes - to the trash, wherever there is one
    decide      nobody has said yet what is to happen to it: it is left alone until then
    skip        nothing happens to it, and there is a reason

    kind_of(item)       which of them a FileItem of a transfer is (core/transfer_model.py)
    in_words(counts)    "3 new, 1 overwrite, 2 delete"
"""
from __future__ import annotations

from typing import Dict, Iterable, Mapping, NamedTuple

from .transfer_model import FAILED, SKIPPED, FileItem

NEW, OVERWRITE, RENAME, DELETE, DECIDE, SKIP = "new", "overwrite", "rename", "delete", "decide", "skip"


class Kind(NamedTuple):
    word: str                      # on its button, and on the row
    colour: str                    # of the theme's palette
    mark: str                      # in front of the name


KINDS: Dict[str, Kind] = {
    NEW: Kind("New", "accent", "+"),
    OVERWRITE: Kind("Overwrite", "ansi_yellow", "↻"),
    RENAME: Kind("Rename", "ansi_cyan", "✎"),
    DELETE: Kind("Delete", "error", "✕"),
    DECIDE: Kind("To decide", "ansi_magenta", "!"),
    SKIP: Kind("Skip", "fg_dim", "↷"),
}
DOES_SOMETHING = (NEW, OVERWRITE, RENAME, DELETE)
_OF_ACTION = {"rename": RENAME, "remove": DELETE}


def kind_of(item: FileItem) -> str:
    """Before it is carried out: what is planned. Afterwards: what was. (A folder that is there already is
    a mkdir too, and so is one that is removed once it is empty: it has nowhere to go.)"""
    if item.state in (SKIPPED, FAILED) and not item.done:
        return SKIP
    if item.action == "mkdir" and not item.dst:
        return DELETE
    return _OF_ACTION.get(item.action) or (OVERWRITE if item.replace else NEW)


def in_words(counts: Mapping[str, int], kinds: Iterable[str] = DOES_SOMETHING, nothing: str = "nothing to change") -> str:
    return ", ".join(f"{counts[kind]:,} {KINDS[kind].word.lower()}" for kind in kinds if counts.get(kind)) or nothing
