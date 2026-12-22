"""Tests for the transfer engine (services/transfer_engine.py) and its model
(core/transfer_model.py): verify, keep going after failures, stop only when
the drive is full, refuse to start when it would not fit, moves, pause/cancel,
the saved log. No GUI. Run:  python tests/test_transfers.py"""
import errno, os, sys, time, tempfile, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp()
from explorer.core.tasks import Cancelled, UIDispatcher, TaskRunner, JobManager
from explorer.core.events import EventBus
from explorer.core.storage import JsonStore
from explorer.core.connections import Connections
from explorer.core import transfer_model as tm
from explorer.core.transfer_model import Transfer, TransferLog, FileItem
from explorer.vfs.registry import VfsRegistry
from explorer.vfs.sftp import CredentialsProvider
from explorer.services.disk_io import is_disk_full
from explorer.services.transfer_engine import Leg, Plan, TransferEngine, space_needed

cfg = os.environ["PYEXPLORER_CONFIG_DIR"]
disp = UIDispatcher(lambda ms, fn: None)
runner = TaskRunner(disp)
bus = EventBus()
jobs = JobManager(disp, bus)
vfs = VfsRegistry(Connections(JsonStore(os.path.join(cfg, "c.json"))), CredentialsProvider())
LocalFS = type(vfs.local)
opts = {"verify": True, "algorithm": "blake2b", "verify_from_disk": True}
events, history, answers = [], [], {"choice": ("rename", True)}
log = TransferLog(None)
engine = TransferEngine(vfs, runner, jobs, log, lambda: dict(opts), lambda s, d: answers["choice"],
                        lambda folders: None, lambda kind, items, *more: history.append((kind, items)),
                        lambda ev, t: events.append((ev, t.id)))


def wait(t, timeout=20):
    end = time.time() + timeout
    while time.time() < end and t.active:
        disp.pump_once()
        time.sleep(0.005)
    for _ in range(10):
        disp.pump_once()
    assert not t.active, t.state
    return t


def states(t):
    return {f.rel: f.state for f in t.files}


root = tempfile.mkdtemp()
P = lambda *a: os.path.join(root, *a)
def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)

# -- helpers
assert is_disk_full(OSError(errno.ENOSPC, "No space left on device"))
assert not is_disk_full(OSError(errno.EACCES, "Permission denied"))
assert space_needed([FileItem("a", "b", "b", 1), FileItem("c", "d", "d", 5000), FileItem("e", "f", "f", 0, True)]) \
    == 4096 + 8192 + 4096
assert space_needed([FileItem("a", "b", "b", 10 ** 9, action="rename")]) == 0, "renames take no space"

# -- 1. copy a tree: everything verified, contents identical
write(P("src", "photos", "a.jpg"), os.urandom(300_000))
write(P("src", "photos", "sub", "b.jpg"), os.urandom(5_000_000))
write(P("src", "photos", "empty.txt"), b"")
os.makedirs(P("dst"))
t = wait(engine.start([P("src", "photos")], P("dst"), move=False))
assert t.state == tm.DONE and t.ok, (t.state, t.message, states(t))
assert set(states(t).values()) == {tm.VERIFIED}, states(t)
assert open(P("dst", "photos", "sub", "b.jpg"), "rb").read() == open(P("src", "photos", "sub", "b.jpg"), "rb").read()
assert t.file_count == 3 and t.total_bytes == 5_300_000 and t.done_bytes == 5_300_000 and t.progress == 1.0
assert t.average_speed > 0 and t.finished >= t.started
assert ("started", t.id) in events and ("finished", t.id) in events
# "started" comes before "finished" even when the work is done before start() returns (about 1 in 150
# quick transfers said "finished" first: the window then never heard that it failed)
real_submit = runner.submit
runner.submit = lambda fn, *a, pool="", on_error=None, **k: fn(*a, **k)
quick = engine.start([P("no such file")], P("dst"), move=False)
runner.submit = real_submit
assert [e for e, i in events if i == quick.id] == ["started", "planned", "finished"], events[-3:]

# -- 2. one unreadable file: marked failed, the rest still copied and verified
write(P("src2", "ok1.txt"), b"1"); write(P("src2", "locked.txt"), b"2"); write(P("src2", "ok2.txt"), b"3")
os.chmod(P("src2", "locked.txt"), 0)
can_read_locked = os.access(P("src2", "locked.txt"), os.R_OK)        # (root can read anything)
os.makedirs(P("dst2"))
t = wait(engine.start([P("src2")], P("dst2"), move=False))
s = states(t)
assert t.state == tm.DONE and s["src2/ok1.txt"] == tm.VERIFIED and s["src2/ok2.txt"] == tm.VERIFIED, s
if not can_read_locked:
    assert s["src2/locked.txt"] == tm.FAILED and t.failed == 1 and not t.ok
    assert s["src2"] == tm.INSIDE_FAILED and "1 item inside" in next(f.error for f in t.files if f.rel == "src2"), \
        "a folder with a failure inside is not a green tick"
    assert not os.path.exists(P("dst2", "src2", "locked.txt")), "no half-written file"
    assert not history or history[-1][1][0]["src"] != P("src2"), "incomplete: not offered for undo"
os.chmod(P("src2", "locked.txt"), 0o644)

# -- 3. verification catches a bad copy (simulated: a drive that writes something else than it is given)
real_open_new = LocalFS.open_new
class BadDrive:
    def __init__(self, fh): self.fh, self.first = fh, True
    def write(self, data):
        if self.first:
            data, self.first = b"\0" + bytes(data[1:]), False
        return self.fh.write(data)
    def __getattr__(self, name): return getattr(self.fh, name)
    def __enter__(self): return self
    def __exit__(self, *a): self.fh.close()
LocalFS.open_new = lambda self, p, private=False: \
    BadDrive(real_open_new(self, p, private)) if "bad.bin" in p else real_open_new(self, p, private)
real_same = type(vfs.local).same_volume
type(vfs.local).same_volume = lambda self, a, b: False          # a move across drives (same drive = rename)
write(P("src3", "good.bin"), b"good" * 1000); write(P("src3", "bad.bin"), b"\xff" * 4000)
os.makedirs(P("dst3"))
t = wait(engine.start([P("src3", "good.bin"), P("src3", "bad.bin")], P("dst3"), move=True))
LocalFS.open_new = real_open_new
type(vfs.local).same_volume = real_same
s = states(t)
assert s == {"good.bin": tm.VERIFIED, "bad.bin": tm.VERIFY_FAILED}, s
assert "checksums differ" in next(f.error for f in t.files if f.rel == "bad.bin")
assert not os.path.exists(P("src3", "good.bin")), "move: verified original removed"
assert os.path.exists(P("src3", "bad.bin")), "move: an original whose copy failed verification is KEPT"
assert os.listdir(P("dst3")) == ["good.bin"], "a bad copy isn't left there as if it were the file"

# -- 4. verification off
opts["verify"] = False
write(P("src4", "f.txt"), b"abc"); os.makedirs(P("dst4"))
t = wait(engine.start([P("src4", "f.txt")], P("dst4"), move=False))
assert states(t) == {"f.txt": tm.COPIED} and t.ok
opts["verify"] = True

# -- 5. would not fit: nothing starts, the user is told
real_usage = LocalFS.disk_usage
LocalFS.disk_usage = lambda self, p: (10 ** 9, 10 ** 9 - 40 * 1024 * 1024, 40 * 1024 * 1024)   # 40 MB free
write(P("src5", "big.bin"), b"\0" * (9 * 1024 * 1024))
os.makedirs(P("dst5"))
t = wait(engine.start([P("src5", "big.bin")], P("dst5"), move=False))
LocalFS.disk_usage = real_usage
assert t.state == tm.NO_SPACE and "Not enough space" in t.message and "Nothing was copied" in t.message, t.message
assert states(t) == {"big.bin": tm.NOT_COPIED} and not os.listdir(P("dst5"))
assert ("no_space", t.id) in events

# -- 6. drive fills up mid-way: stop there (earlier files fine, the rest "not copied")
def full_on_third(self, path, private=False):
    if "f3.bin" in path:
        raise OSError(errno.ENOSPC, "No space left on device")
    return real_open_new(self, path, private)
LocalFS.open_new = full_on_third
for i in range(1, 6):
    write(P("src6", f"f{i}.bin"), bytes([i]) * 1000)
os.makedirs(P("dst6"))
t = wait(engine.start([P("src6", f"f{i}.bin") for i in range(1, 6)], P("dst6"), move=False))
LocalFS.open_new = real_open_new
s = states(t)
assert t.state == tm.NO_SPACE and "full" in t.message, t.message
assert s["f1.bin"] == s["f2.bin"] == tm.VERIFIED and s["f3.bin"] == tm.FAILED
assert s["f4.bin"] == s["f5.bin"] == tm.NOT_COPIED, s

# -- 7. other errors never stop it (a write error on one file in the middle)
def eacces_on_2(self, path, private=False):
    if "f2.bin" in path:
        raise OSError(errno.EACCES, "Permission denied")
    return real_open_new(self, path, private)
LocalFS.open_new = eacces_on_2
os.makedirs(P("dst7"))
t = wait(engine.start([P("src6", f"f{i}.bin") for i in range(1, 6)], P("dst7"), move=False))
LocalFS.open_new = real_open_new
s = states(t)
assert t.state == tm.DONE and s["f2.bin"] == tm.FAILED and [s[f"f{i}.bin"] for i in (1, 3, 4, 5)] == [tm.VERIFIED] * 4

# -- 8. move within one drive = rename (instant, recorded for undo)
write(P("m", "folder", "x.txt"), b"x"); os.makedirs(P("m2"))
t = wait(engine.start([P("m", "folder")], P("m2"), move=True))
assert states(t) == {"folder": tm.MOVED} and os.path.exists(P("m2", "folder", "x.txt")) and not os.path.exists(P("m", "folder"))
assert history[-1] == ("move", [{"src": P("m", "folder"), "dst": P("m2", "folder"), "dir": True}])

# -- 9. move across drives (forced): copied, verified, originals and emptied folders removed
real_same = LocalFS.same_volume
LocalFS.same_volume = lambda self, a, b: False
write(P("x", "tree", "a.txt"), b"a"); write(P("x", "tree", "deep", "b.txt"), b"b"); os.makedirs(P("x2"))
t = wait(engine.start([P("x", "tree")], P("x2"), move=True))
LocalFS.same_volume = real_same
assert t.ok and set(states(t).values()) == {tm.VERIFIED}, states(t)
assert not os.path.exists(P("x", "tree")), "emptied source folders removed"
assert open(P("x2", "tree", "deep", "b.txt")).read() == "b"

# -- 10. name conflicts: keep both / skip
write(P("c", "doc.txt"), b"new"); write(P("c2", "doc.txt"), b"old")
t = wait(engine.start([P("c", "doc.txt")], P("c2"), move=False))
assert states(t) == {"doc (2).txt": tm.VERIFIED} and open(P("c2", "doc.txt"), "rb").read() == b"old"
answers["choice"] = ("skip", True)
t = wait(engine.start([P("c", "doc.txt")], P("c2"), move=False))
assert states(t) == {"doc.txt": tm.SKIPPED} and t.state == tm.DONE
answers["choice"] = ("rename", True)

# -- 11. pause / resume / cancel (a slow reader so there is time)
real_read = LocalFS.open_read
class Slow:
    def __init__(self, fh): self.fh = fh
    def read(self, n): time.sleep(0.05); return self.fh.read(64 * 1024)
    def __enter__(self): return self
    def __exit__(self, *a): self.fh.close()
LocalFS.open_read = lambda self, p: Slow(real_read(self, p)) if p.endswith(".slow") else real_read(self, p)
write(P("s", "big.slow"), os.urandom(3 * 1024 * 1024)); write(P("s", "after.txt"), b"z"); os.makedirs(P("s2"))
t = engine.start([P("s", "big.slow"), P("s", "after.txt")], P("s2"), move=False)
end = time.time() + 5
while time.time() < end and t.done_bytes == 0:
    time.sleep(0.01)
engine.pause(t)
time.sleep(0.2)
paused_at = t.done_bytes
time.sleep(0.3)
assert t.state == tm.PAUSED and t.done_bytes <= paused_at + 64 * 1024, "paused: no progress"
engine.resume(t)
time.sleep(0.8)                                  # (speed is sampled every 0.5 s of copying)
assert t.state == tm.RUNNING and t.done_bytes > paused_at
engine.cancel(t)
wait(t)
LocalFS.open_read = real_read
assert t.state == tm.CANCELLED and states(t) == {"big.slow": tm.NOT_COPIED, "after.txt": tm.NOT_COPIED}, states(t)
assert not os.path.exists(P("s2", "big.slow")), "cancelled file removed"
assert len(t.samples) >= 1, "speed samples for the plot"

# -- 12. copying into the same folder = duplicate; a folder into itself is refused
t = wait(engine.start([P("c", "doc.txt")], P("c"), move=False))
assert states(t) == {"doc (2).txt": tm.VERIFIED}
t = wait(engine.start([P("x2", "tree")], P("x2", "tree", "deep"), move=False))
assert list(states(t).values()) == [tm.FAILED] and "inside itself" in t.files[0].error
assert t.failed == 1 and not t.ok, "a folder that fails by itself counts (it ended as \"all verified\")"
if os.name == "posix" and os.getuid():
    os.makedirs(P("x3", "top", "locked")), open(P("x3", "top", "a.txt"), "w").close()
    os.makedirs(P("x3 copy")), os.chmod(P("x3", "top", "locked"), 0)
    t = wait(engine.start([P("x3", "top")], P("x3 copy"), move=False))
    os.chmod(P("x3", "top", "locked"), 0o755)
    got = {f.rel: f.state for f in t.files}
    assert got == {"top": tm.INSIDE_FAILED, "top/a.txt": tm.VERIFIED, "top/locked": tm.FAILED} and t.failed == 1 and not t.ok, got

# -- 13. the log: kept between sessions within a budget; failed rows always kept; clear on demand
store = JsonStore(os.path.join(cfg, "transfers.json"))
saved = TransferLog(store)
for tr in log.transfers:
    saved.add(tr)
tm_budget = tm.SAVE_BUDGET_FILES
tm.SAVE_BUDGET_FILES = 3
saved.save()
tm.SAVE_BUDGET_FILES = tm_budget
data = json.load(open(store.path))
assert len(data["transfers"]) == len(log.transfers)
again = TransferLog(store)
first = again.transfers[0]
assert first.state == tm.DONE and first.total_bytes == 5_300_000 and first.file_count == 3, "summary always kept"
bad = next(tr for tr in again.transfers if tr.message.startswith("Stopped"))
assert {f.rel for f in bad.files if f.state in tm.BAD | {tm.NOT_COPIED}} >= {"f3.bin"}, "failed files kept"
assert again.transfers[-1].files, "newest transfers keep their full file list"
running = Transfer("copy", ["/a"], "/b")
again.add(running)
again.clear()
assert again.transfers == [running], "Clear keeps running transfers"
assert TransferLog(store, keep=lambda: False).transfers == []
off = TransferLog(store, keep=lambda: False)
off.save()
assert not os.path.exists(store.path), "not kept: the file is removed"

# -- 14. copy_to: one item to exactly there, as a step of other work (Undo, opening a file of a server)
write(P("one", "a.txt"), b"a" * 5000); write(P("one", "deep", "b.txt"), b"b")
events.clear()
before = len(log.transfers)
assert engine.copy_to(P("one"), P("two")) == P("two") and open(P("two", "deep", "b.txt"), "rb").read() == b"b"
assert len(log.transfers) == before and not events, "nothing is listed, and no window opens"
write(P("one", "a.txt"), b"newer")
try:
    engine.copy_to(P("one", "a.txt"), P("two", "a.txt"))
    raise AssertionError("a file that is there isn't replaced unasked")
except OSError as exc:
    assert "a.txt" in str(exc), exc
assert os.listdir(P("two")) and not os.path.exists(P("two", "a (2).txt")), "...nor does it get another name"
engine.copy_to(P("one", "a.txt"), P("two", "a.txt"), replace=True)
assert open(P("two", "a.txt"), "rb").read() == b"newer"
type(vfs.local).same_volume = lambda self, a, b: False
engine.copy_to(P("one"), P("three"), move=True)
type(vfs.local).same_volume = real_same
assert os.path.exists(P("three", "deep", "b.txt")) and not os.path.exists(P("one")), "moved, and the emptied folders with it"
job = jobs.start("cancelled")
job.token.cancel()
try:
    engine.copy_to(P("two"), P("four"), job)
    raise AssertionError("it goes on")
except Cancelled:
    pass

# -- 15. plans: what goes where is worked out already (a sync, a merge). In order, and removing last
def plan_of(legs=(), removals=(), **more):
    return engine.start_plan("sync", "A test", [P("plan")], lambda t: Plan(list(legs), list(removals), **more))


def item(src, dst, action="file", **more):
    size = os.path.getsize(src) if action == "file" else 0
    return FileItem(src, dst, os.path.relpath(dst or src, P("plan")), size, action in ("mkdir",), action, exact=True, **more)


for name in ("new", "old", "rename me", "remove me", "folder/in it"):
    write(P("plan", *name.split("/")), name.encode())
seen = lambda *a: (os.path.getsize(P("plan", *a)), os.path.getmtime(P("plan", *a)))
done = []
t = wait(plan_of([Leg(P("plan"), [P("plan")], [item(P("plan"), P("plan", "made"), "mkdir"),
                                             item(P("plan", "rename me"), P("plan", "made", "renamed"), "rename", expect=seen("rename me")),
                                             item(P("plan", "new"), P("plan", "old"), replace=True, expect=seen("old"))])],
                 [(P("plan"), item(P("plan", "remove me"), "", "remove", expect=seen("remove me")))], finished=lambda t, there: done.append(t)))
assert t.ok and t.kind == "sync" and t.title == "A test" and done == [t], (t.message, [f.error for f in t.files])
assert [f.state for f in t.files] == [tm.VERIFIED, tm.MOVED, tm.VERIFIED, tm.REMOVED], states(t)
assert sorted(os.listdir(P("plan"))) == ["folder", "made", "new", "old"] and open(P("plan", "old"), "rb").read() == b"new"
assert t.did() == "2 copied (3 B), 1 renamed, 1 deleted" or t.did() == "1 copied (3 B), 1 renamed, 1 deleted", t.did()
# ...only what is still as it was seen is touched, and after a failure nothing is removed
t = wait(plan_of([Leg(P("plan"), [P("plan")], [item(P("plan", "new"), P("plan", "old"), replace=True, expect=(5, 0.0)),
                                             item(P("plan", "new"), P("plan", "folder"))])],
                 [(P("plan"), item(P("plan", "new"), "", "remove", expect=seen("new")))]))
assert [f.state for f in t.files] == [tm.FAILED, tm.FAILED, tm.SKIPPED] and os.path.exists(P("plan", "new")), states(t)
assert "changed in the meantime" in t.files[0].error and "in the way" in t.files[1].error and t.files[2].label == "Skipped", \
    [f.error for f in t.files]
# ...a folder goes when it is empty; one that isn't stays, and says so
os.makedirs(P("plan", "empty"))
folder = lambda n: (P("plan"), FileItem(P("plan", n), "", n, 0, True, "mkdir", exact=True))
t = wait(plan_of([], [folder("empty"), folder("folder")]))
assert [f.state for f in t.files] == [tm.REMOVED, tm.FAILED] and not os.path.exists(P("plan", "empty")), states(t)
# ...what can't be worked out is an error, not a transfer that never ends
def broken(t):
    raise OSError("no idea")
t = wait(engine.start_plan("merge", "B test", [P("plan")], broken))
assert t.state == tm.ERROR and t.message == "no idea" and t.verb == "Merged"

runner.shutdown()
print("ALL OK")
