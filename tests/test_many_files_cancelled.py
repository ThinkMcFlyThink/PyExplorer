"""
Tests for copying many small files, cancelled or killed at any moment: a file with its real name is
always a whole one, nothing is lost, and nothing half-copied stays behind (services/unfinished.py).

    python tests/test_many_files_cancelled.py
"""
import os
import shutil
import signal
import subprocess
import sys
import time

from many_files import (NOTES, POSIX, WAYS, answer, apart, check, copy, engine, finish, fresh, left_behind,
                        make_files, normal, rnd, tree, wait, write)

from explorer.core import transfer_model as tm
from explorer.services import group_copy, unfinished
from explorer.vfs.local import LocalFileSystem as LocalFS

# ======================================================================
print("cancelled at any moment")
os.makedirs(NOTES, exist_ok=True)                                      # (a transfer makes it when it needs it)


def whole(folder, sent, came_from=None):
    """Nothing half-copied, nothing lost. Returns how many arrived."""
    got = tree(folder)
    assert not left_behind(folder), left_behind(folder)[:3]
    wrong = [r for r, d in got.items() if sent.get(r) != d]
    assert not wrong, ("not whole:", wrong[:3])
    if came_from is not None:
        still = tree(came_from)
        assert all(r in still or r in got for r in sent), "lost"
        assert all(still[r] == sent[r] for r in still)
    return len(got)


moments = set()
for way, set_up in WAYS.items():
    counts = []
    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "data"), 900, rnd, biggest=3000)
        for attempt in range(5):
            if not os.path.exists(P("src", "data")):                  # (moved to the end before the cancel came)
                break
            os.makedirs(P("dst", "data"), exist_ok=True)
            set_up()
            group_copy.GROUP_FILES = 150
            LocalFS.same_volume = apart
            answer["choice"] = "skip"
            t = engine.start([P("src", "data")], P("dst"), move)
            end = time.time() + 20
            stop_at = rnd.randrange(5, 800)
            while t.active and t.at < stop_at and time.time() < end:
                time.sleep(0.0005)
            time.sleep(rnd.random() ** 2 * 0.15)
            if attempt == 2:                                           # (paused first)
                engine.pause(t)
                time.sleep(0.05)
                before = t.done_bytes
                time.sleep(0.05)
                assert t.state != tm.PAUSED or t.done_bytes - before <= 4 * 3000, "paused: it stands still"
            engine.cancel(t)
            wait(t)
            normal()
            group_copy.GROUP_FILES = 1000
            counts.append(whole(P("dst", "data"), sent, P("src", "data") if move else None))
            states = [f.state for f in t.files if not f.is_dir]
            assert set(states) <= {tm.VERIFIED, tm.NOT_COPIED, tm.SKIPPED}, (way, [f.error for f in t.files if f.error][:3])
            assert t.state in (tm.CANCELLED, tm.DONE)
            assert not os.listdir(NOTES)
        LocalFS.same_volume = apart
        answer["choice"] = "skip"
        if os.path.exists(P("src", "data")):
            t = copy(P("src", "data"), P("dst"), move)                 # ...and once more, to the end
        normal()
        assert whole(P("dst", "data"), sent) == 900 and t.state == tm.DONE, way
        shutil.rmtree(P())
    moments.update(counts)
    check(True, f"{way}: files there after each cancel {counts} - whole ones, and nothing else")
check(len(moments) > 12, f"...at {len(moments)} different moments")

if POSIX:
    print("killed at any moment")
    child = """
import sys, os
sys.path.insert(0, sys.argv[1])
os.environ["PYEXPLORER_CONFIG_DIR"] = sys.argv[2]
from explorer.core import transfer_model as tm
from explorer.core.events import EventBus
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher
from explorer.services import transfer_engine, group_copy
from explorer.vfs.local import LocalFileSystem
group_copy.GROUP_FILES = 200
class Vfs:
    local = LocalFileSystem()
    def resolve(self, path): return self.local
LocalFileSystem.same_volume = lambda self, a, b: False
disp = UIDispatcher(lambda ms, fn: None)
e = transfer_engine.TransferEngine(Vfs(), TaskRunner(disp), JobManager(disp, EventBus()), tm.TransferLog(None),
    lambda: {"verify": True, "algorithm": "blake2b"}, lambda s, d: ("skip", True), lambda f: None, lambda *what: None,
    lambda ev, t: None, notes=os.path.join(sys.argv[2], "unfinished"))
t = e.start([sys.argv[3]], sys.argv[4], sys.argv[5] == "move")
import time
print("started", flush=True)
while t.active: time.sleep(0.005)
os._exit(0)
"""
    repo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    tidied, arrived, untouched = [], [], 0
    for move in (False, True):
        P = fresh()
        sent = make_files(P("src", "data"), 3000, rnd, per_folder=300, biggest=1500)
        os.makedirs(P("dst", "data"))
        for attempt in range(5):
            proc = subprocess.Popen([sys.executable, "-c", child, repo, os.environ["PYEXPLORER_CONFIG_DIR"], P("src", "data"),
                                     P("dst"), "move" if move else "copy"], stdout=subprocess.PIPE)
            proc.stdout.readline()
            time.sleep(0.05 + rnd.random() * 0.35)
            if proc.poll() is None and os.listdir(NOTES):
                os.kill(proc.pid, signal.SIGSTOP)
                os.waitpid(proc.pid, os.WUNTRACED)          # (until every thread of it has stopped)
                parts = left_behind(P("dst"))
                assert unfinished.tidy_up(NOTES) == 0 and left_behind(P("dst")) == parts
                untouched += bool(parts)
            proc.kill()
            proc.wait()
            got = tree(P("dst", "data"))
            real_names = {r: d for r, d in got.items() if not r.endswith(".part")}
            assert all(sent[r] == d for r, d in real_names.items()), "a file with its real name is a whole one"
            if move:
                still = tree(P("src", "data"))
                assert all(r in still or r in real_names for r in sent), "lost"
            tidied.append(unfinished.tidy_up(NOTES))
            arrived.append(whole(P("dst", "data"), sent))
            assert not os.listdir(NOTES)
        shutil.rmtree(P())
    check(True, f"files there after each kill {arrived} - whole ones; none lost")
    check(sum(tidied) > 0, f"the next start removes what was half-done {tidied}")
    check(untouched > 0, "...but never that of a transfer still running in another window")
    P = fresh()
    os.makedirs(NOTES, exist_ok=True)
    for name in (".a.txt.1234567890ab-1.part", ".a.txt.1234567890ab-1.partly", "a.txt.1234567890ab-1.part", ".a.txt.ffff67890abc-1.part"):
        write(P("dst", name), b"x")
    with open(os.path.join(NOTES, "1234567890ab.txt"), "w") as fh:
        fh.write(f'[1, "{P("dst")}"]\n[2, "{P("gone")}"]\n[3, "/hal')
    check(unfinished.tidy_up(NOTES) == 1 and len(os.listdir(P("dst"))) == 3 and os.listdir(NOTES),
          "only files with that transfer's own mark; a drive that isn't there now keeps the note")
    os.remove(os.path.join(NOTES, "1234567890ab.txt"))
    note = unfinished.Note(NOTES, "abcdefabcdef")
    unfinished.REWRITE_AFTER = 50
    for n in range(100):
        note.add(f"/somewhere/{n}", n), note.finished(n - 1)
    with open(note.path) as fh:
        lines = fh.readlines()
    with open(note.path) as fh:
        check(len(lines) < 60 and unfinished._folders_in(fh) == {"/somewhere/99"}, "a note stays short, and right")
    note.close()

finish()
