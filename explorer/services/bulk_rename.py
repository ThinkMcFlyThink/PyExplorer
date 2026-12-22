"""
bulk_rename - carry out a batch of renames safely (the Rename utility, and undoing one).

    result = rename_all(vfs, [("/x/a.txt", "/x/b.txt"), ("/x/b.txt", "/x/a.txt")])
    result.done      -> [(old, new), ...]   what was renamed
    result.errors    -> [(old, message), ...]

    plan = rename_plan(engine, vfs, pairs, folders)         the same as a plan of the copy engine (plan.py): it is
    engine.start_plan("rename", "in Photos", [folder], lambda _t: plan)      in Transfers, and History can undo it

The tricky cases a naive loop gets wrong:
  * swaps and chains: a -> b while b -> a (or b -> c). Renaming a to b first
    would overwrite b. So any rename whose target is still occupied by another
    item of the batch goes in two steps: first to a temporary name, then -
    once everything else has moved - to its final name;
  * case-only changes (photo.jpg -> Photo.jpg) on Windows/macOS, where those are
    "the same name": also done via a temporary name;
  * a failure half-way, or Cancel: an item that reached its temporary name but
    can't get its final one is put back under its old name - which nobody has
    taken, because each chain is finished from its far end.

Works on any file system the app supports (local, SMB, SFTP...), through ``vfs``.
Blocking - run it in a worker thread.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from typing import Callable, Container, Dict, List, Sequence, Tuple

from ..core.tasks import Cancelled
from ..core.transfer_model import FAILED, MOVED, FileItem
from .plan import OwnToken, Plan
from .safe_replace import unique_name


@dataclass
class RenameResult:
    done: List[Tuple[str, str]] = field(default_factory=list)
    errors: List[Tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False


def _fold(path: str, case_insensitive: bool) -> str:
    return path.lower() if case_insensitive else path


def rename_all(vfs, pairs: Sequence[Tuple[str, str]], token=None,
               case_insensitive: bool = os.name == "nt" or os.name == "darwin",
               tell: Callable[[int, str], None] = lambda n, error: None) -> RenameResult:
    """``tell(n, error)``: the n-th one is renamed ("") or couldn't be."""
    result = RenameResult()
    sources = {_fold(old, case_insensitive) for old, new in pairs if old != new}
    tag = uuid.uuid4().hex[:8]
    temps: Dict[int, str] = {}                    # those that go in two steps, and their temporary names
    direct: List[int] = []

    def stopped() -> bool:
        if token is not None and not result.cancelled:
            try:
                result.cancelled = token.cancelled
            except Cancelled:
                result.cancelled = True
        return result.cancelled

    def ended(n: int, error: str = "") -> None:
        if error:
            result.errors.append((pairs[n][0], error))
        else:
            result.done.append(pairs[n])
        tell(n, error)

    # Step 1: anything whose target is taken by ANOTHER item of the batch (or that only
    # changes case) moves to a temporary name first.
    for n, (old, new) in enumerate(pairs):
        if old == new:
            continue
        here, there = _fold(old, case_insensitive), _fold(new, case_insensitive)
        if here == there or there in sources:
            if stopped():
                result.errors.append((old, "Cancelled"))
                continue
            fs = vfs.resolve(old)
            temp = fs.join(fs.parent(old) or "", f".pyx-rename-{tag}-{n}")
            try:
                fs.rename(old, temp)
                temps[n] = temp
            except OSError as exc:
                ended(n, str(exc))
        else:
            direct.append(n)

    # Step 2: the simple ones (their targets are free).
    for n in direct:
        old, new = pairs[n]
        if stopped():
            result.errors.append((old, "Cancelled"))
            continue
        fs = vfs.resolve(old)
        try:
            if fs.exists(new):
                raise FileExistsError(f"{fs.basename(new)} already exists")
            fs.rename(old, new)
        except OSError as exc:
            ended(n, str(exc))
        else:
            ended(n)

    # Step 3: the staged ones, now that their targets have moved away. Each comes after the one whose name it takes:
    # if that one has to go back, its name is still free. (Cancelled or not: none keeps its temporary name.)
    for n in _last_first(pairs, list(temps), case_insensitive):
        (old, new), temp = pairs[n], temps[n]
        fs = vfs.resolve(old)
        try:
            if fs.exists(new) and _fold(new, True) != _fold(old, True):
                raise FileExistsError(f"{fs.basename(new)} already exists")
            fs.rename(temp, new)
        except OSError as exc:
            ended(n, _put_back(fs, temp, old) or str(exc))
        else:
            ended(n)
    return result


def _last_first(pairs: Sequence[Tuple[str, str]], which: List[int], case_insensitive: bool) -> List[int]:
    """a -> b, b -> c, c -> d: the last of a chain comes first. (Names that go round in a circle: any will do.)"""
    has = {_fold(pairs[n][0], case_insensitive): n for n in which}
    order: List[int] = []
    seen: set = set()
    for n in which:
        chain = []
        while n is not None and n not in seen:
            seen.add(n)
            chain.append(n)
            n = has.get(_fold(pairs[n][1], case_insensitive))
        order.extend(reversed(chain))
    return order


def _put_back(fs, temp: str, old: str) -> str:
    """Its old name again. What is said of it, if that is taken by now or can't be had."""
    try:
        name = fs.basename(old)
        if fs.exists(old):                            # (in a circle of names somebody may have it already)
            name = unique_name(fs, fs.parent(old) or "", name, fs.is_dir(temp))
        fs.rename(temp, fs.join(fs.parent(old) or "", name))
        return "" if name == fs.basename(old) else f"It couldn't get its new name, and its old one was taken: it is called {name} now"
    except OSError as exc:
        return f"{exc} (left as {fs.basename(temp)})"


def rename_plan(engine, vfs, pairs: Sequence[Tuple[str, str]], folders: Container[str] = ()) -> Plan:
    """``folders``: which of the old paths are folders."""
    files = [FileItem(old, new, vfs.resolve(new).basename(new), 0, old in folders, "rename", exact=True) for old, new in pairs]

    def run(t) -> None:
        def tell(n: int, error: str) -> None:
            f = files[n]
            f.state, f.error = (FAILED, error) if error else (MOVED, "")
            t.at, t.current = n, f.rel
            engine.count(t, 0)
        if rename_all(vfs, pairs, OwnToken(engine, t), tell=tell).cancelled:
            raise Cancelled()                         # (those left are marked "Not renamed")
    return Plan(own=run, own_files=files, changed=sorted({vfs.resolve(old).parent(old) or "" for old, _new in pairs} - {""}))
