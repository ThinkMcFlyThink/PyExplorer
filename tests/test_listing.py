"""
Tests for what lies between the files a thread reads and the rows on show (core/sorting.py, core/folder_model.py):
the natural order, sorting in pieces, filters, pinned items and groups against a slow reference, the row of a path,
and what a tab gets to see while more is still arriving.

    python tests/test_listing.py [seed]
"""
from __future__ import annotations

import gc
import os
import random
import re
import sys
import time
import weakref

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from explorer.core import folder_model, pace, sorting  # noqa: E402
from explorer.core.fileinfo import FileEntry, same_files  # noqa: E402
from explorer.core.folder_model import Arrivals, FolderModel, How, Rows, listed, relisted  # noqa: E402
from explorer.core.grouping import Groups, arrange  # noqa: E402
from explorer.core.query import compile_query  # noqa: E402
from explorer.core.sorting import ORDERS, InOrder, key_func, natural_key  # noqa: E402
from explorer.core.tasks import Cancelled  # noqa: E402

seed = int(sys.argv[1]) if len(sys.argv) > 1 else 4
rnd = random.Random(seed)


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def E(name, size=5, mtime=1000.0, folder=False, hidden=False, parent="/x", extra=None):
    return FileEntry(name, f"{parent}/{name}", parent, folder, size, mtime, hidden=hidden, extra=extra)


def names_of(entries):
    return [e.name for e in entries]


print("the natural order")


def by_value(name):
    """The natural order written out: pieces of text and numbers, one after the other."""
    return [(0, int(p), "") if i % 2 else (1, 0, p) for i, p in enumerate(re.split(r"(\d+)", name.casefold()))]


names = ["".join(rnd.choice(["a", "b", "B", " ", "-", ".", "7", "10", "007", "2", "30"]) for _ in range(rnd.randint(1, 7)))
         for _ in range(3000)]
wrong = [(a, b) for a, b in zip(names, names[1:])
         if (natural_key(a) < natural_key(b)) != (by_value(a) < by_value(b))]
check(not wrong, f"3,000 names of text and numbers in every mix come in the order of their numbers ({wrong[:2]})")
check(sorted(["file 10", "file 2", "file a", "File 1", "file"], key=natural_key) ==
      ["file", "File 1", "file 2", "file 10", "file a"], "a number comes by its value, and before a letter")
check(natural_key("x" + "9" * 500) and natural_key("007") == natural_key("7"), "very long numbers and zeros in front are fine")


print("sorted in pieces")


def some_files(count, unlike=True):
    out = []
    for i in range(count):
        n = i if unlike else rnd.randrange(count)
        out.append(E(f"{rnd.choice(['a', 'B', 'c', 'Img'])}{rnd.randrange(50)}{rnd.choice(['', ' x', '-y'])} {n}{rnd.choice(['', '.txt', '.JPG', '.png'])}",
                     rnd.randrange(20), float(rnd.randrange(20)), rnd.random() < 0.2, rnd.random() < 0.1,
                     f"/x/{rnd.choice(['A', 'b10', 'b9'])}", rnd.choice([None, None, {"origin": f"/o{rnd.randrange(3)}", "deleted": rnd.randrange(5)}])))
    return out


def reference(entries, sort_key, reverse, folders_first):
    key = key_func(sort_key)
    parts = ([e for e in entries if e.is_dir], [e for e in entries if not e.is_dir]) if folders_first else (entries,)
    return [e for part in parts for e in (sorted(part, key=key)[::-1] if reverse else sorted(part, key=key))]


real_piece, real_sample = sorting.PIECE, sorting._SAMPLE
sorting.PIECE = folder_model.PIECE = 40
sorting._SAMPLE = 8
for sort_key in ORDERS:
    for reverse in (False, True):
        for folders_first in (False, True):
            files = some_files(700, unlike=False)
            order = InOrder(sort_key, reverse, folders_first)
            start = 0
            while start < len(files):
                many = rnd.choice([0, 1, 7, 90, 400])
                order.add(files[start:start + many])
                before = order.all()
                kept = list(before)
                start += many
            assert order.all() == reference(files, sort_key, reverse, folders_first), (sort_key, reverse, folders_first)
            assert before == kept
check(True, f"700 files, some of them alike, arriving a few or many at a time: by {', '.join(ORDERS)}, either way, folders first or among them")
by_name = sorted(some_files(700, unlike=False), key=lambda e: natural_key(e.name))
for sort_key in ORDERS[1:]:
    order = InOrder(sort_key, named=True)
    order.add(by_name)
    assert order.all() == reference(by_name, sort_key, False, True), sort_key
check(True, "files that come in the order of their names: the same, without looking at the names")
steps = []
InOrder("name", False, False, lambda: steps.append(1)).add(some_files(400))
check(len(steps) == 10, "nobody waits for more than a piece of it")


print("which of them, and under which headings")
TAGS = {f"/x/A/{n}": ["Work"] for n in ("x",)}


def slowly(entries, how):
    """What ``listed`` is to say, written out one after the other."""
    out = reference(entries, *how.order)
    if how.only is not None:
        out = [e for e in out if how.only(e)]
    elif not how.show_hidden:
        out = [e for e in out if not e.hidden]
    if how.query is not None:
        out = [e for e in out if how.query.match(e)]
    return [e for e in out if e.name in how.pinned] + [e for e in out if e.name not in how.pinned]


def any_how(entries):
    return How(rnd.choice(ORDERS), rnd.random() < 0.5, rnd.random() < 0.7, rnd.random() < 0.5,
               rnd.choice([None, None, compile_query("a"), compile_query("ext:txt !x"), compile_query("size:>9"), compile_query("nothing at all")]),
               frozenset(e.name for e in rnd.sample(entries, rnd.choice([0, 0, 3]))),
               rnd.choice([None, None, None, lambda e: e.size % 2]))


compared = 0
end = time.monotonic() + 4
while compared < 300 and time.monotonic() < end:
    files = some_files(rnd.choice([3, 50, 300]))
    how = any_how(files)
    first = listed(files, how)
    assert first.visible == first.rows.entries == slowly(files, how), how
    assert first.entries == reference(files, *how.order)
    listing = first
    for _ in range(4):                                             # (from one to the other: it begins with what is known)
        then = any_how(files)
        listing = relisted(listing, then)
        assert listing.visible == listing.rows.entries == slowly(files, then), (how, then)
        assert listing.how == then and set(listing.entries) == set(files)
    turned = relisted(first, how._replace(reverse=not how.reverse))
    assert turned.entries == reference(files, how.sort_key, not how.reverse, how.folders_first)
    grouped = relisted(first, how._replace(groups=Groups("name", frozenset({"A"}))))
    assert (grouped.rows.entries == [] or [r.name for r in grouped.rows.entries]
            == names_of(arrange(first.visible, "name", how.sort_key, how.reverse, {"A"}, how.pinned)[0]))
    assert grouped.visible == first.visible
    compared += 1
check(compared > 50, f"{compared} ways to list files, and from each to another: just what a slow sort and filter say")
files = some_files(300)
everything = listed(files, How(show_hidden=True))
check(everything.visible is everything.entries, "nothing left out: no second list")
stop = []


def nobody_waits():
    stop.append(1)
    if len(stop) > 3:
        raise Cancelled


try:
    listed(files, How("size", query=compile_query("a")), nobody_waits)
    raise AssertionError("it went on")
except Cancelled:
    check(len(stop) == 4, "when nobody wants it any more, it ends in the middle")


print("the row of a path")
files = some_files(500)
rows = Rows(files)
check(all(files[rows.find(e.path)].path == e.path for e in files) and rows.find("/x/nothing") is None and Rows([]).find("/x") is None,
      "every file is found in its row, what isn't there isn't")
some = {e.path for e in rnd.sample(files, 60)} | {"/x/nothing"}
check(rows.find_all(some) == [i for i, e in enumerate(files) if e.path in some], "many at once, from the top down")


class Odd(str):
    """A path whose hash is that of another."""
    def __hash__(self):
        return 77


odd = [E("a"), E("b"), E("c")]
odd[0].path, odd[2].path = Odd("/x/a"), Odd("/x/c")
rows = Rows(odd)
check([rows.find(p) for p in (Odd("/x/a"), Odd("/x/c"), Odd("/x/d"), "/x/b")] == [0, 2, None, 1] and rows.find_all([Odd("/x/c")]) == [2],
      "also when two of them have the same mark")


print("while more is arriving")


class Window:
    """What the window's thread does with what is posted: nothing until ``turn()``."""

    def __init__(self):
        self.posted, self.shown = [], []

    def post(self, fn, *args):
        self.posted.append((fn, args))

    def turn(self):
        posted, self.posted = self.posted, []
        for fn, args in posted:
            fn(*args)

    def show(self, listing):
        self.shown.append(listing)


window = Window()
model = FolderModel(show_hidden=True)
arrivals = Arrivals(lambda: model.how, window.post, window.show, first=0.02)
arrivals.add([E("c"), E("a")])
check(not window.posted and arrivals.count == 2, "at first it waits a moment: most folders are read by then")
time.sleep(0.025)
arrivals.add([E("b")])
arrivals.add([E("d", folder=True)])
time.sleep(0.05)
arrivals.add([E("e")])
check(len(window.posted) == 1, "then what is there is on its way - once: nothing more before the window has it")
window.turn()
check(names_of(window.shown[-1].visible) == ["a", "b", "c"], "...in order")
model.take(window.shown[-1])
kept = window.shown[-1].visible
model.change(sort_key="name", reverse=True)
check(not model.ready and names_of(model.visible) == ["c", "b", "a"] and model.ready, "the user wants it the other way round")
time.sleep(0.05)
arrivals.add([])
window.turn()
check(names_of(window.shown[-1].visible) == ["d", "e", "c", "b", "a"] and names_of(kept) == ["a", "b", "c"],
      "what comes next comes that way, what waited too - and what was shown before is as it was")
everything = arrivals.whole([E("aa")])
check(names_of(everything.visible) == ["d", "e", "c", "b", "aa", "a"] and arrivals.count == 6, "in the end all of it")
arrivals.close()

soft = Arrivals(lambda: model.how, window.post, None, first=0.0)
soft.add([E("a")])
check(not window.posted and names_of(soft.whole([E("b")]).visible) == ["b", "a"], "read again: nothing is shown before all is there")
model.reset([E("a"), E("b", 7), E("folder", folder=True)])
for others, same in (([E("folder", folder=True), E("b", 7), E("a")], True), ([E("folder", folder=True), E("b", 8), E("a")], False), ([E("b", 7), E("a")], False)):
    got = Arrivals(lambda: model.how, window.post, before=model.all_entries).whole(others)
    check((got is None) == same, "...and if it is as it was, in whatever order the disk tells it, there is nothing to show" if same else "...a change shows")
late = Arrivals(lambda: model.how, window.post, window.show, first=0.0)
late.add([E("z")])
late.token.cancel()
count = len(window.shown)
window.turn()
check(len(window.shown) == count, "cancelled while it was on its way: it isn't shown")
try:
    late.whole([E("y")])
    raise AssertionError("it went on")
except Cancelled:
    check(True, "...and the rest isn't put in order")

window = Window()
slow = Arrivals(lambda: How(), window.post, lambda listing: time.sleep(0.04), first=0.0)
slow.add([E("a")])
window.turn()
slow.add([E("b")])
check(not window.posted, "what takes long to show is shown less often: after three times as long")
time.sleep(0.15)
slow.add([])
check(len(window.posted) == 1, "...but it is")
rare = Arrivals(lambda: How(), window.post, window.show, first=0.0, least=lambda count: 5.0)
rare._last -= 2.9
rare.add([E("a")])
early = len(window.posted)
rare._last -= 0.2
rare.add([])
check((early, len(window.posted)) == (1, 2), "at least every three seconds something shows")


print("read again")
a, b = [E("one"), E("two", folder=True)], [E("one"), E("two", folder=True)]
check(same_files(a, b) and not same_files(a, b[:1]) and same_files([], []), "two readings of the same files are the same")
for change in ({"size": 6}, {"mtime": 1001.0}, {"is_link": True}, {"hidden": True}, {"cloud": 1}, {"extra": {"origin": "/"}}):
    other = E("one")
    for name, value in change.items():
        setattr(other, name, value)
    check(not same_files(a, [other, b[1]]), f"...but not with another {next(iter(change))}")
many, last = [E(str(i)) for i in range(9001)], [E(str(i)) for i in range(9001)]
check(same_files(many, last), "9,001 of them")
last[-1].size += 1
check(not same_files(many, last), "...but for the last one")


print("a long list goes from memory")


class Thing:
    pass


things = [Thing() for _ in range(5000)]
gone = [weakref.ref(t) for t in things]
box = [things]
del things
gc.disable()
pace.let_go(box)
check(box == [] and not any(ref() for ref in gone), "all of it, without the garbage collector")
gc.enable()

sorting.PIECE, sorting._SAMPLE, folder_model.PIECE = real_piece, real_sample, real_piece
print("\nLISTING TESTS PASSED")
