"""
Tests for what is kept between sessions (core/storage.py, core/transfer_model.TransferLog).

    python tests/test_storage.py [seed]

1. Long lists are turned into JSON in pieces: the same data, and no piece is long.
2. The writer: at once until it is started, then in a thread of its own, in order; what fails stops nothing.
3. A JSON file: written only when it says something else, in one step, for this user alone; a broken one is put aside.
4. Lists of rows beside it, and which of them go.
5. The list of transfers: one of an older version is taken over, and "keep" switched off leaves nothing behind.
"""
from __future__ import annotations

import json
import logging
import os
import random
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from explorer.core import storage, transfer_model as tm  # noqa: E402
from explorer.core.storage import AT_ONCE, STRAY, JsonStore, RowStore, Writer, json_pieces  # noqa: E402
from explorer.core.transfer_model import FileItem, Transfer, TransferLog  # noqa: E402

rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 4)
top = tempfile.mkdtemp(prefix="pyx-storage-")
logging.disable(logging.CRITICAL)                              # (what fails here fails on purpose)


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def P(*parts):
    return os.path.join(top, *parts)


print("in pieces")


def something(depth=0):
    kind = rnd.randrange(9 if depth < 4 else 5)
    if kind == 0:
        return rnd.choice([None, True, False])
    if kind == 1:
        return rnd.choice([0, -5, 12345678901234, 0.25, 1e20])
    if kind < 5:
        return rnd.choice(["", "a", "naïve \"quoted\" \\ \n\t", "\u2028 漢字 \U0001f600", "x" * 300])
    if kind < 7:
        return [something(depth + 1) for _ in range(rnd.choice([0, 1, 3, 20, AT_ONCE + 7 if depth < 2 else 5]))]
    return {rnd.choice(["key", "k\"2", "漢", "items"]) + str(n): something(depth + 1) for n in range(rnd.randrange(6))}


data = [something() for _ in range(400)]
wrong = [value for value in data if json.loads("".join(json_pieces(value))) != value]
check(not wrong, f"400 things of every kind come back as they were ({str(wrong[:1])[:80]})")
rows = [{"src": f"/a/{n}", "dst": None, "n": n} for n in range(AT_ONCE * 7 + 3)]
pieces = list(json_pieces({"version": 1, "records": [{"id": 1, "items": rows}, {"id": 2, "items": rows[:3]}, *({"id": n} for n in range(2000))]}))
check(max(len(p) for p in pieces) < len(json.dumps(rows[:AT_ONCE])) + 100 and len(pieces) > 10, "no piece has more than 500 entries, however they are nested")

print("the writer")
writer, done = Writer(), []
writer.put(lambda: done.append(threading.current_thread()))
check(done == [threading.current_thread()], "before the app runs: at once")
writer.start()
writer.start()
gate = threading.Event()
writer.put(gate.wait)
writer.put(lambda: 1 / 0)
for n in range(50):
    writer.put(lambda n=n: done.append(n))
check(len(done) == 1, "while it runs nobody waits for it")
gate.set()
writer.finish()
check(done[1:] == list(range(50)), "one after the other, and what fails stops nothing; at the end all of it is written")
writer.put(lambda: done.append("after"))
check(done[-1] == "after", "after that: at once again")

print("a file")
store = JsonStore(P("config", "settings.json"))
check(store.load("default") == "default", "there is none yet")
store.save({"a": 1, "name": "naïve"})
once = os.stat(store.path)
check(json.load(open(store.path, encoding="utf-8")) == {"a": 1, "name": "naïve"} and store.load() == {"a": 1, "name": "naïve"}, "written, and read again")
check(os.name != "posix" or stat.S_IMODE(once.st_mode) == 0o600, "only this user can read it")
store.save({"a": 1, "name": "naïve"})
check(os.stat(store.path).st_ino == once.st_ino and os.stat(store.path).st_mtime_ns == once.st_mtime_ns, "the same again: nothing is written")
os.unlink(store.path)
store.save({"a": 1, "name": "naïve"})
check(os.path.exists(store.path), "...but if somebody deleted the file")
real, tries = storage.write_file, []


def full_disk(path, pieces):
    tries.append(path)
    raise OSError("No space left on device")


storage.write_file = full_disk
for _ in range(2):
    try:
        store.save({"a": 2})
    except OSError:
        pass
storage.write_file = real
check(len(tries) == 2 and store.load() == {"a": 1, "name": "naïve"}, "what couldn't be written is tried again the next time, and the old file is still there")
store.save({"a": 2})
check(store.load() == {"a": 2}, "...until it is")


def breaks():
    yield "[1, 2"
    raise OSError("the disk went away")


try:
    storage.write_file(store.path, breaks())
    check(False, "a failure is told")
except OSError:
    check(store.load() == {"a": 2} and os.listdir(P("config")) == ["settings.json"], "half way through: the old file stays, and nothing is left lying about")
with open(store.path, "w") as fh:
    fh.write('{"a": ')
check(store.load("default") == "default" and os.path.exists(P("config", "settings.json.broken")) and not os.path.exists(store.path), "a broken file is put aside")
long = JsonStore(P("config", "long.json"))
long.save_long(lambda: {"items": rows})
check(long.load() == {"items": rows}, "a long list")
long.remove()
long.remove()
check(not os.path.exists(long.path), "removed (twice: no matter)")

print("lists of rows")
lists = RowStore(P("rows"))
check(lists.read("none") == [], "one that isn't there is empty")
for count in (0, 1, AT_ONCE, AT_ONCE + 1, AT_ONCE * 3 + 20):
    lists.write(f"n{count}", ([n, f"naïve\n{n}"] for n in range(count)))
    if lists.read(f"n{count}") != [[n, f"naïve\n{n}"] for n in range(count)]:
        check(False, f"{count} rows")
check(len(open(P("rows", f"n{AT_ONCE * 3 + 20}.jsonl")).readlines()) == 4, "as many rows as there are, 500 in a line")
with open(P("rows", "bad.jsonl"), "w") as fh:
    fh.write("[[1]]\n[[2]")
check(lists.read("bad") == [], "a damaged one counts as empty")
for name, age in (("yesterday", STRAY + 60), ("today", 60)):
    with open(P("rows", f"{name}.jsonl"), "w") as fh:
        fh.write("")
    os.utime(P("rows", f"{name}.jsonl"), (time.time() - age,) * 2)
lists.keep_only({"n1", "n500"})
check(sorted(os.listdir(P("rows"))) == ["bad.jsonl", "n1.jsonl", "n500.jsonl", "today.jsonl"],
      "those this session doesn't want go at once; what belongs to nobody after a day (the app may be open twice)")

print("the list of transfers")


def transfer(count, state=tm.VERIFIED, bad=0):
    t = Transfer("copy", ["/from"], "/to")
    t.files = [FileItem(f"/from/{n}", f"/to/{n}", str(n), 10) for n in range(count)]
    for n, f in enumerate(t.files):
        f.state = tm.FAILED if n < bad else state
    t.finish(tm.DONE)
    return t


def as_they_are(log):
    return [(t.id, t.state, t.counts(), [(f.src, f.dst, f.state) for f in t.files]) for t in log.transfers]


store = JsonStore(P("transfers.json"))
log = TransferLog(store)
for t in (transfer(3), transfer(700, bad=2), transfer(1)):
    log.add(t)
log.save()
whole = as_they_are(log)
check(sorted(os.listdir(P("transfers"))) == sorted(f"{t.id}.jsonl" for t in log.transfers) and as_they_are(TransferLog(store)) == whole,
      "each transfer's files have a file of their own, and all are as they were")
again = TransferLog(store)
check(not any(t.loaded for t in again.transfers) and [t.counts() for t in again.transfers] == [t.counts() for t in log.transfers],
      "they are read when somebody looks at them; how it went is known without")
stamps = {name: os.stat(P("transfers", name)).st_mtime_ns for name in os.listdir(P("transfers"))}
again.add(transfer(5))
again.save()
check(all(os.stat(P("transfers", name)).st_mtime_ns == at for name, at in stamps.items()) and len(os.listdir(P("transfers"))) == 4,
      "another transfer: those that are over aren't written again")
again.clear([again.transfers[0].id])
again.save()
check(len(os.listdir(P("transfers"))) == 3 and as_they_are(TransferLog(store))[:2] == whole[1:], "one is cleared: its files go too")
old = JsonStore(P("old", "transfers.json"))
old.save({"version": 1, "transfers": [{**{k: v for k, v in t.to_dict().items() if k != "counts"}, "files": [f.to_list() for f in t.files]} for t in log.transfers]})
taken = TransferLog(old)
check(as_they_are(taken) == whole and taken.dirty, "a list as older versions wrote it is read")
taken.save()
check(json.load(open(old.path))["version"] == 2 and as_they_are(TransferLog(old)) == whole and len(os.listdir(P("old", "transfers"))) == 3,
      "...and written in the new form, with nothing lost")
keep = [True]
kept = TransferLog(old, keep=lambda: keep[0])
keep[0] = False
kept.save()
check(not os.path.exists(old.path) and os.listdir(P("old", "transfers")) == [] and as_they_are(kept) == whole,
      "not kept any more: nothing stays on the disk, and this session still has them")
budget, tm.SAVE_BUDGET_FILES = tm.SAVE_BUDGET_FILES, 400
small = JsonStore(P("small", "transfers.json"))
log = TransferLog(small)
for t in (transfer(300), transfer(700, bad=2), transfer(50)):
    log.add(t)
log.save()
tm.SAVE_BUDGET_FILES = budget
there = TransferLog(small).transfers
check([len(t.files) for t in there] == [300, 2, 50] and all(f.state == tm.FAILED for f in there[1].files)
      and there[1].counts() == log.transfers[1].counts(), "too many files: of the largest only what went wrong is kept, and how many there were")
log.save()
check([len(t.files) for t in log.transfers] == [300, 700, 50], "...in this session all are there")

print("\nALL STORAGE TESTS PASSED")
