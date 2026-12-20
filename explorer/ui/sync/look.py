"""How a sync looks: the theme's colour for each thing that happens to a file, the marks and the words."""
from __future__ import annotations

from typing import Dict, List, Tuple

from ...core.formatting import human_size, human_time, plural
from ...services.lineup import Version
from ...services.sync.compare import DECIDE, DELETED, LEFT, NEW, OUT, RENAMED, REPLACED, SAME, Comparison, Item, Total
from ...services.sync.model import LETTERS, MIRROR, TWO_WAY, SyncSetup
from ..themes import ensure_contrast, mix

ALL, CHANGES = "all", "changes"
SHOW = ((CHANGES, "Changes"), (DECIDE, "To decide"), (NEW, "New"), (REPLACED, "Replaced"), (RENAMED, "Renamed"),
        (DELETED, "Deleted"), (SAME, "The same"), (LEFT, "Left alone"), (OUT, "Left out"), (ALL, "All"))
MARKS = {NEW: "+", REPLACED: "↻", RENAMED: "✎", DELETED: "✕", DECIDE: "!"}
USED = "●"                                                   # the version that is used


def colours(pal: Dict[str, str]) -> Dict[str, str]:
    """For each kind the fill of a cell, and (kind + "_ink") what is written on it."""
    bg, fg = pal.get("bg", "#1e1e1e"), pal.get("fg", "#dddddd")
    accent = pal.get("accent", "#3d8ee8")
    out = {"bg": bg, "fg": fg, "dim": pal.get("fg_dim", "#999999"), "accent": accent,
           "folder": mix(bg, fg, 0.06), "strip": pal.get("surface", mix(bg, fg, 0.04)),
           "line": pal.get("line_soft") or pal.get("border", "#444444"),
           "chosen": pal.get("accent_soft", mix(bg, accent, 0.3))}
    for kind, colour, share in ((NEW, accent, 0.24), (RENAMED, accent, 0.14), (REPLACED, pal.get("ansi_yellow", "#e6a23c"), 0.22),
                                (DELETED, pal.get("error", "#e0606c"), 0.24), (DECIDE, pal.get("ansi_magenta", "#c678dd"), 0.24)):
        out[kind] = mix(bg, colour, share)
        out[kind + "_ink"] = ensure_contrast(mix(colour, fg, 0.55), out[kind], 4.5, fg)
        out[kind + "_line"] = ensure_contrast(colour, out["strip"], 3.0, fg)
    return out


def what_it_does(setup: SyncSetup) -> str:
    """The chosen way to synchronise, in a sentence."""
    if setup.mode == TWO_WAY:
        return "Changes made in any folder go to the others, deletions too."
    one = LETTERS[setup.source]
    others = [LETTERS[i] for i in range(len(setup.folders)) if i != setup.source]
    rest = ", ".join(others[:-1]) + " and " + others[-1] if len(others) > 1 else "".join(others)
    if setup.mode == MIRROR:
        return f"{rest} become{'' if len(others) > 1 else 's'} {'exact copies' if len(others) > 1 else 'an exact copy'} of {one}. " \
               "What is only there is deleted."
    return f"New and newer files in {one} are copied to {rest}. Nothing is deleted."


def total_text(total: Total) -> str:
    parts = [f"{n:,} {word}" for n, word in ((total.new, "new"), (total.replaced, "replaced"), (total.renamed, "renamed"),
                                             (total.deleted, "deleted")) if n]
    return ", ".join(parts) or "nothing to change"


def folder_text(item: Item, i: int) -> str:
    """What happens in a folder, on its row: "3 to change, 1 to delete, 1 to decide"."""
    if item.sums is None:
        return ""
    change, gone, decide = item.sums[i][0], item.sums[i][1], item.sums[-1][0]
    return ", ".join(f"{n:,} {word}" for n, word in ((change, "to change"), (gone, "to delete"), (decide, "to decide")) if n)


def shown_version(item: Item, i: int) -> "Version | None":
    """What folder ``i`` has - or will get, if it has none. (A renamed file: under its old name.)"""
    v = item.versions[i]
    if v is None and item.act(i) == NEW:
        return item.versions[item.src]
    return item.was.versions[i] if v is None and item.act(i) == RENAMED and item.was is not None else v


def name_text(item: Item, i: int) -> str:
    if item.act(i) == RENAMED and item.was is not None:
        old = item.was
        return f"{old.name if old.parent is item.parent else old.rel} → {item.name}"
    v = shown_version(item, i)
    return (v.name or item.name) if v is not None else "–"


def details(v: Version) -> str:
    return f"{human_size(v.size)} ({v.size:,} bytes), {human_time(v.mtime)}"


def tip(found: Comparison, item: Item, i: int) -> str:
    """What is said about a cell when the mouse is on it."""
    act, letter = item.act(i), LETTERS[i]
    used = LETTERS[item.src] if item.src >= 0 else ""
    lines: List[str] = [f"{letter}: {item.rel}"]
    v = item.versions[i]
    if item.is_dir:
        lines = [item.rel]
        if v is None:
            lines.append(f"{letter} doesn't have this folder" + (": it is made there" if act == NEW else ""))
        elif act == DELETED:
            lines.append(f"Deleted in {letter}: it is gone from {used}")
        if item.why:
            lines.append(item.why)
        if found.sides[i].fs.is_local and v is not None and v.odd:
            lines.append(v.odd)
        return "\n".join(lines)
    if v is not None:
        lines.append(details(v))
    if act == NEW:
        lines.append(f"Copied here from {used}: {details(item.versions[item.src])}")
    elif act == REPLACED:
        lines.append(f"Replaced by the version of {used}: {details(item.versions[item.src])}")
    elif act == RENAMED and item.was is not None:
        lines.append(f"Renamed here, as in {used}: nothing has to be copied. Now: {item.was.rel}")
    elif act == DELETED:
        lines.append(f"Deleted here: it is gone from {used}")
    elif item.kind == SAME:
        lines.append("The same in every folder")
    elif item.kind == OUT:
        lines.append("On the list of what is left out")
    elif item.kind == LEFT:
        lines.append(f"Left alone. {item.why}")
    elif item.kind == DECIDE:
        lines.append(item.why)
    elif v is None:
        lines.append(f"{letter} doesn't have it")
    elif i == item.src:
        lines.append("This version is used")
    if v is not None and item.kind not in (SAME, OUT) and i != item.src and not v.odd and found.may_choose(item):
        lines.append("Click to use this version in every folder")
    return "\n".join(lines)


def between(item: Item, i: int) -> Tuple[str, str, str]:
    """The strip between folders ``i`` and ``i`` + 1: (its sign, the key of its colour, what it says)."""
    if item.is_dir and not item.counted and item.kind != LEFT:
        return "", "dim", ""
    if item.kind == OUT:
        return "", "dim", "Left out"
    if item.kind == LEFT:
        mine = item.choice is not None
        return "⊘", "accent" if mine else "dim", f"{item.name}: left alone. " + ("Click to undo" if mine else item.why)
    if item.kind == DECIDE:
        return "?", DECIDE + "_line", f"{item.name}: {item.why[:1].lower()}{item.why[1:]}. Click the version to use"
    if item.acts is not None and item.src >= 0:
        right = item.src <= i and any(item.acts[i + 1:])
        left = item.src > i and any(item.acts[:i + 1])
        if right or left:
            act = item.acts[i + 1] if right else item.acts[i]
            sign = ("→" if act else "⇢") if right else ("←" if act else "⇠")
            kind = item.kind if item.kind in (NEW, REPLACED, RENAMED, DELETED) else NEW
            what = "deleted, as in" if item.kind == DELETED else "renamed, as in" if item.kind == RENAMED else "from"
            return sign, kind + "_line", f"{item.name}: {what} {LETTERS[item.src]}" + \
                ("" if act else ", on its way to a folder beyond") + ". Click to leave it alone"
    return "=", "dim", "The same on both sides"


def counts_text(found: Comparison) -> str:
    text = plural(found.files, "file")
    if found.unread:
        text += f", {plural(len(found.unread), 'folder')} couldn't be read"
    return text
