"""
How a sync looks: the theme's colour for each thing that happens to a file, the marks and the words.

    Cell         what a row says about one of the folders: made here, painted by sides.py
    Compared     the lists of a comparison: which rows there are, and their cells. (While a sync runs, the
                 list is live.Run, which has the same functions)
"""
from __future__ import annotations

from typing import Callable, Container, Dict, List, NamedTuple, Optional, Set, Tuple

from ...core.changes import DECIDE, DELETE, KINDS, NEW, OVERWRITE, RENAME, SKIP, in_words
from ...core.formatting import human_size, human_time, plural
from ...services.lineup import Version
from ...services.sync.compare import CHANGES as CHANGE_KINDS
from ...services.sync.compare import LEAVE, OUT, SAME, Comparison, Item, Total
from ...services.sync.model import LETTERS, MIRROR, TWO_WAY, SyncSetup
from ..columns import sorted_by
from ..plan.look import kind_colours
from ..themes import ensure_contrast, mix, per_palette

ALL, CHANGES = "all", "changes"
SHOW = ((CHANGES, "Changes"), *((kind, KINDS[kind].word) for kind in (DECIDE, NEW, OVERWRITE, RENAME, DELETE, SKIP)),
        (SAME, "The same"), (OUT, "Left out"), (ALL, "All"))
USED = "●"                                                   # the version that is used
OPEN, CLOSED = "▾", "▸"
NAME, SIZE, WHEN = range(3)                                  # the columns

Sort = Optional[Tuple[int, tuple]]                           # (folder, (column, descending)): a click on a header


class Cell(NamedTuple):
    """What a row says about one of the folders. Colours are keys of ``colours``."""
    name: str
    size: str = ""
    when: str = ""                                           # its date - or, if ``says``, what is done with it
    mark: str = ""
    ink: str = "fg"                                          # what size and date are written in, ...
    name_ink: str = "fg"
    mark_ink: str = "fg"
    fill: str = ""
    bold: bool = False                                       # (its name)
    italic: bool = False
    struck: bool = False
    says: bool = False
    there: bool = True                                       # with its icon, ...
    faint: bool = False                                      # ...a pale one
    about: str = ""                                          # (a folder) after its name
    about_ink: str = "dim"
    done: Tuple[float, float] = (0.0, 0.0)                   # how far it is copied, and checked: the row fills up
    busy: Tuple[float, float] = (0.0, 0.0)                   # (a folder) the same of all in it: a thin line


class Between(NamedTuple):
    """The strip between two folders, on a row."""
    sign: str
    ink: str = "dim"
    tip: str = ""
    moving: bool = False                                     # (it is on its way just now)


NOTHING = Between("")


@per_palette
def colours(pal: Dict[str, str]) -> Dict[str, str]:
    """What a line is painted with; for what happens to a file, the colours of every plan (ui/plan/look.py)."""
    bg, fg = pal.get("bg", "#1e1e1e"), pal.get("fg", "#dddddd")
    accent, strip = pal.get("accent", "#3d8ee8"), pal.get("surface", mix(bg, fg, 0.04))
    out = {"bg": bg, "fg": fg, "dim": pal.get("fg_dim", "#999999"), "accent": accent, "folder": mix(bg, fg, 0.06), "strip": strip,
           "line": pal.get("line_soft") or pal.get("border", "#444444"), "chosen": pal.get("accent_soft", mix(bg, accent, 0.3)),
           **kind_colours(pal, strip)}
    # What became of it (live.py). A row that is done isn't tinted any more; one that failed stays so.
    ok, bad, held = pal.get("ok", "#8bc34a"), pal.get("error", "#e05252"), pal.get("ansi_yellow", "#d7ba7d")
    return {**out, "ok": ensure_contrast(ok, bg, 3.0, fg), "bad": out[DELETE], "bad_ink": out[DELETE + "_ink"],
            "bad_line": ensure_contrast(bad, out["folder"], 3.0, fg), "held": ensure_contrast(held, out["folder"], 3.0, fg)}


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
    return in_words(total.counts())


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
    return item.was.versions[i] if v is None and item.act(i) == RENAME and item.was is not None else v


def name_text(item: Item, i: int) -> str:
    if item.act(i) == RENAME and item.was is not None:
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
        elif act == DELETE:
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
    elif act == OVERWRITE:
        lines.append(f"Replaced by the version of {used}: {details(item.versions[item.src])}")
    elif act == RENAME and item.was is not None:
        lines.append(f"Renamed here, as in {used}: nothing has to be copied. Now: {item.was.rel}")
    elif act == DELETE:
        lines.append(f"Deleted here: it is gone from {used}")
    elif item.kind == SAME:
        lines.append("The same in every folder")
    elif item.kind == OUT:
        lines.append("On the list of what is left out")
    elif item.kind == SKIP:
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


def on_its_way(item, i: int) -> int:
    """Does anything of it go from folder ``i`` to the right (1), or from the next one to the left (-1)? (0: neither)"""
    if item.acts is None or item.src < 0:
        return 0
    return (1 if any(item.acts[i + 1:]) else 0) if item.src <= i else -1 if any(item.acts[:i + 1]) else 0


def between(item: Item, i: int) -> Between:
    """The strip between folders ``i`` and ``i`` + 1."""
    if item.is_dir and not item.counted and item.kind != SKIP:
        return NOTHING
    if item.kind == OUT:
        return Between("", "dim", "Left out")
    if item.kind == SKIP:
        mine = item.choice is not None
        return Between("⊘", "accent" if mine else "dim", f"{item.name}: left alone. " + ("Click to undo" if mine else item.why))
    if item.kind == DECIDE:
        return Between("?", DECIDE + "_line", f"{item.name}: {item.why[:1].lower()}{item.why[1:]}. Click the version to use")
    way = on_its_way(item, i)
    if not way:
        return Between("=", "dim", "The same on both sides")
    act = item.acts[i + 1] if way > 0 else item.acts[i]
    kind = item.kind if item.kind in CHANGE_KINDS else NEW
    what = "deleted, as in" if item.kind == DELETE else "renamed, as in" if item.kind == RENAME else "from"
    return Between(("→" if act else "⇢") if way > 0 else ("←" if act else "⇠"), kind + "_line",
                   f"{item.name}: {what} {LETTERS[item.src]}{'' if act else ', on its way to a folder beyond'}. Click to leave it alone")


def cell(item: Item, i: int) -> Cell:
    """What the item's row says about folder ``i``."""
    act, v = item.act(i), shown_version(item, i)
    there = v is not None
    if item.is_dir:
        return Cell(item.name if there else "–", mark=OPEN if item.children else KINDS[act].mark if act else "", mark_ink="dim",
                    name_ink="fg" if there else "dim", fill=act if act and item.counted else "folder", bold=True, italic=act == NEW,
                    struck=act == DELETE, there=there, about=folder_text(item, i))
    kind = act or (DECIDE if item.kind == DECIDE and item.versions[i] is not None else "")
    changes = item.kind in CHANGE_KINDS
    used = changes and item.src == i
    ink = kind + "_ink" if kind else "fg" if changes else "dim"
    return Cell(name_text(item, i), human_size(v.size) if there else "", human_time(v.mtime) if there else "",
                KINDS[kind].mark if kind else USED if used else "", ink, "fg" if used else ink if there else "dim", ink, kind,
                used, act == NEW, act == DELETE, there=there, faint=item.kind == SAME)


def in_order(rows, sort: Sort, version: Callable) -> list:
    """What is in a folder, as a click on a header wants it: folders first. ``version(row, folder)``: what is shown there."""
    if sort is None:
        return rows
    side, spec = sort

    def key(row, column: int):
        if column == NAME:
            return row.name
        v = version(row, side)
        return None if v is None else v.size if column == SIZE else v.mtime
    return sorted_by([c for c in rows if c.is_dir], key, spec) + sorted_by([c for c in rows if not c.is_dir], key, spec)


class Compared:
    """The list of a comparison: its rows are the comparison's Items."""

    def __init__(self, found: Comparison) -> None:
        self.found = found

    @staticmethod
    def cell(item: Item, i: int) -> Cell:
        return cell(item, i)

    @staticmethod
    def between(item: Item, i: int) -> Between:
        return between(item, i)

    def tip(self, item: Item, i: int) -> str:
        return tip(self.found, item, i)

    def folders(self) -> Set[str]:
        """The ways of all of them."""
        return {item.rel for item in self.found.top.walk() if item.is_dir and item.rel}

    @staticmethod
    def passes(item: Item, show: str) -> bool:
        """Does the Show filter let it through - by itself, not for what is in it?"""
        if item.into is not None and item.kind == SAME:      # (the old name of a renamed file: on the new one's line)
            return False
        if show == ALL:
            return True
        if show == CHANGES:
            return item.counted if item.is_dir else item.kind in CHANGE_KINDS or item.kind == SKIP and item.choice == LEAVE
        if item.is_dir and item.kind in (SAME, *CHANGE_KINDS):
            return item.counted and item.kind == show
        return item.kind == show

    def rows(self, show: str, closed: Container[str], sort: Sort = None) -> List[Item]:
        """The items the filter lets through, with the folders they are in. (``closed``: those whose rows aren't shown.)"""
        top, passes = self.found.top, self.passes
        holds = {id(top)}                                    # folders with something to show in them
        for item in (top.walk() if show in (ALL, SAME) else self.found.differing):
            if item is not top and passes(item, show):
                up = item if item.is_dir else item.parent
                while id(up) not in holds:
                    holds.add(id(up))
                    up = up.parent
        out: List[Item] = []
        stack = [iter(in_order(top.children, sort, shown_version))]
        while stack:
            item = next(stack[-1], None)
            if item is None:
                stack.pop()
            elif item.is_dir:
                if id(item) in holds:
                    out.append(item)
                    if item.rel not in closed:
                        stack.append(iter(in_order(item.children, sort, shown_version)))
            elif passes(item, show):
                out.append(item)
        return out


def counts_text(found: Comparison) -> str:
    text = plural(found.files, "file")
    if found.unread:
        text += f", {plural(len(found.unread), 'folder')} couldn't be read"
    return text
