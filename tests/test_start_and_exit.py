"""
Tests of the app as it is really started and closed - ``python main.py`` in a process of its own, with its own settings -
and of what it keeps from one time to the next (core/storage.py): the session, the settings, History, and the list of
transfers with the files of each, also of one the computer crashed in.

    python tests/test_start_and_exit.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..")
sys.path.insert(0, REPO)

CFG = tempfile.mkdtemp(prefix="pyx-start-cfg-")
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="pyx-start-"))
ENV = {**os.environ, "PYEXPLORER_CONFIG_DIR": CFG, "XDG_DATA_HOME": tempfile.mkdtemp(prefix="pyx-start-share-"),
       "QT_QPA_PLATFORM": "offscreen", "PYTHONUNBUFFERED": "1"}


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def P(*parts):
    return os.path.join(ROOT, *parts)


# ----------------------------------------------------------------------
# In the app's own process: ``steps(ctx)`` says what to do, and yields what to wait for
# ----------------------------------------------------------------------
DRIVER = '''
import atexit, faulthandler, json, os, sys
faulthandler.dump_traceback_later(60, exit=True)
last = []
atexit.register(lambda: [word() for word in last])           # (runs when Qt has put all of its own away)
sys.path.insert(0, {repo!r})
import explorer.app as app_module
from PySide6.QtCore import QTimer
ROOT = {root!r}
P = lambda *parts: os.path.join(ROOT, *parts)
told = {{}}
tell = told.update
{code}
real = app_module.build_context
app_module.AUTOSAVE_MS = {autosave}
def build(app):
    ctx = real(app)
    running, waiting = steps(ctx), [None]
    def on():
        try:
            if waiting[0] is None or waiting[0]():
                waiting[0] = next(running)
        except StopIteration:
            timer.stop()
            print("TOLD", json.dumps(told), flush=True)
            ctx.main.close()
    timer = QTimer(app, interval=10, timeout=on)
    QTimer.singleShot(0, timer.start)
    return ctx
app_module.build_context = build
import runpy
sys.argv = ["main.py", *sys.argv[1:]]
runpy.run_path(os.path.join({repo!r}, "main.py"), run_name="__main__")
'''


def start(code, *args, autosave=20_000, kill_on=""):
    """Starts the app, does the steps, closes it; what it told, and how it went. ``kill_on``: it is killed as soon as it
    says this."""
    text = DRIVER.format(repo=os.path.abspath(REPO), root=ROOT, code=code, autosave=autosave)
    p = subprocess.Popen([sys.executable, "-c", text, *args], env=ENV, cwd=ROOT, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    errors = []
    reader = threading.Thread(target=lambda: errors.append(p.stderr.read()))
    reader.start()
    told = None
    for line in p.stdout:
        if line.startswith("TOLD "):
            told = json.loads(line[5:])
        elif kill_on and line.startswith(kill_on):
            p.kill()
    code = p.wait(60)
    reader.join()
    bad = [text for text in errors[0].splitlines() if "ERROR" in text or "Traceback" in text or "CRITICAL" in text or
           "Error" in text or "QThread" in text or "QObject" in text]
    return told, code, bad, errors[0]


def saved(name):
    return json.loads(Path(CFG, name).read_text(encoding="utf-8"))


os.makedirs(P("docs", "2024"))
os.makedirs(P("backup"))
for i in range(12):
    Path(P("docs", f"report {i:02d}.txt")).write_text(f"report {i}")
Path(P("docs", "2024", "plan.txt")).write_text("the plan")

print("the first start")
told, code, bad, err = start('''
def steps(ctx):
    main = ctx.main
    yield lambda: main.isVisible()
    tell(terminal="terminal" in main.__dict__, info="info" in main.__dict__, threads=ctx.writer._pool is not None)
    ctx.commands.new_tab(P("docs"))
    tab = ctx.commands.active_tab()
    yield lambda: len(tab.view.visible_entries()) == 13 if hasattr(tab.view, "visible_entries") else tab.listing is not None
    ctx.settings.set("view.show_hidden", True)
    t = ctx.transfers.start([P("docs")], P("backup"), move=False)
    yield lambda: not t.active
    yield lambda: len(ctx.history) == 1
    tell(ok=t.ok, id=t.id, files=len(t.files))
    main.set_info_visible(True)
    main.set_terminal_visible(True)
    yield lambda: main.terminal.backend is not None
''')
check(code == 0 and not bad and told is not None, f"it starts, does its work and closes, without a word of complaint {code} {err[-1500:] if bad or code else ''}")
check(not told["terminal"] and not told["info"], "the terminal and the Info panel aren't made before they are shown")
check(told["threads"] and told["ok"] and told["files"] == 15, "a copy: two folders and 13 files")
state = saved("session.json")
check([os.path.basename(t["path"]) for p in state["panels"] for t in p["tabs"]][-1] == "docs", "the session is saved on closing")
check(saved("settings.json")["view"]["show_hidden"] is True, "...the settings")
check([(r["kind"], len(r["items"])) for r in saved("history.json")["records"]] == [("copy", 1)], "...History")
entry = saved("transfers.json")
check(entry["version"] == 2 and "files" not in entry["transfers"][0] and entry["transfers"][0]["listed"] == 15 and
      entry["transfers"][0]["state"] == "done", "...and the list of transfers")
rows_file = Path(CFG, "transfers", told["id"] + ".jsonl")
rows = [row for line in rows_file.read_text(encoding="utf-8").splitlines() for row in json.loads(line)]
check(len(rows) == 15 and {r[5] for r in rows} == {"verified"}, "the files of each are in a file of their own")
check(not [n for n in os.listdir(CFG) if n.endswith(".tmp")], "nothing half-written is left")
if os.name == "posix":
    check(all(oct(os.stat(os.path.join(CFG, n)).st_mode)[-3:] == "600" for n in ("transfers.json", "session.json")) and
          oct(rows_file.stat().st_mode)[-3:] == "600", "nobody else can read them")
written = rows_file.stat().st_mtime_ns

print("the next one")
told, code, bad, err = start('''
def steps(ctx):
    main = ctx.main
    yield lambda: main.isVisible()
    t = ctx.transfer_log.transfers[0]
    tell(paths=[os.path.basename(tab.path) for tab in main.panel_area.panels[0].tabs], hidden=ctx.settings.get("view.show_hidden"),
         panes=[main.terminal_visible, main.info_visible], loaded=t.loaded, count=t.file_count, folders=t.folder_count,
         ok=t.ok, history=len(ctx.history), outcome=t.outcome())
    ctx.transfer_ui.show()
    panel = ctx.transfer_ui.panel
    yield lambda: panel.files.rowCount() == 15
    tell(shown=panel.files.rowCount(), title=panel.title_label.text(), first=t.files[1].state)
    more = ctx.transfers.start([P("docs", "2024")], P("backup", "docs", "2024"), move=False)
    yield lambda: not more.active and ctx.transfer_log.dirty
''')
check(code == 0 and not bad, f"it starts where it was, and closes {err[-1500:] if bad or code else ''}")
check(told["paths"][-1] == "docs" and told["hidden"] and told["panes"] == [True, True] and told["history"] == 1,
      "the same tabs, settings, panes and History")
check(not told["loaded"] and told["count"] == 13 and told["folders"] == 2 and told["ok"] and "13 files" in told["outcome"],
      "earlier transfers are listed, but their files stay on the disk")
check(told["shown"] == 15 and told["first"] == "verified" and "13 files" in told["title"], "...until somebody looks at one")
check(len(saved("transfers.json")["transfers"]) == 2 and rows_file.stat().st_mtime_ns == written,
      "the files of one that has ended are never written again")

print("closing while threads still work")
told, code, bad, err = start('''
def steps(ctx):
    import threading, time
    yield lambda: ctx.main.isVisible()
    closing, stop = threading.Event(), ctx.dispatcher.stop
    ctx.dispatcher.stop = lambda: (stop(), closing.set())
    def ask():
        closing.wait(20)
        ctx.dispatcher.call_and_wait(lambda: 1)               # ("a file is there already: replace it?")
    ctx.runner.submit(ask, pool="ops")
    last.append(lambda: ctx.dispatcher.post(print, "nobody hears this"))      # (the terminal's thread is there to the end)
''')
check(code == 0 and not bad, f"one that has a question then doesn't keep the app alive, unseen; what others say is lost {err[-1500:] if bad or code else ''}")

print("a list an older version wrote")
old = saved("transfers.json")
row = ["/a/x{}.txt", "/b/x{}.txt", "x{}.txt", 7, False, "copied", ""]
old_entry = {"id": "abc123def456", "kind": "copy", "title": "", "sources": ["/a"], "dest": "/b", "verify": False, "algorithm": "",
             "state": "done", "message": "", "started": time.time() - 90_000, "finished": time.time() - 89_000,
             "total_bytes": 700, "done_bytes": 700, "active_seconds": 3.0, "samples": [[0.5, 200], [1.0, 300]],
             "files_trimmed": 0, "files": [[str(v).format(i) if isinstance(v, str) else v for v in row] for i in range(100)]}
Path(CFG, "transfers.json").write_text(json.dumps({"version": 1, "transfers": [old_entry]}, indent=2))
told, code, bad, err = start('''
def steps(ctx):
    t = ctx.transfer_log.transfers[0]
    tell(loaded=t.loaded, count=t.file_count, samples=t.samples)
    yield lambda: os.path.exists(os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "transfers", "abc123def456.jsonl"))
    yield lambda: "counts" in open(os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "transfers.json")).read()
''', autosave=200)
check(code == 0 and not bad and told["loaded"] and told["count"] == 100 and told["samples"] == [[0.5, 200, 0.0], [1.0, 300, 0.0]],
      f"it is read, and written the new way while the app runs {err[-1500:] if bad or code else ''}")
entry = saved("transfers.json")["transfers"]
check(len(entry) == 1 and entry[0]["counts"] == [{"copied": 100}, {}] and entry[0]["samples"] == [[0.5, 200, 0], [1.0, 300, 0]],
      "nothing of it is lost")
check(rows_file.exists(), "...the files of another list stay for a day (PyExplorer may be open twice)")
for path in rows_file.parent.iterdir():
    if path.stem != "abc123def456":
        os.utime(path, (time.time() - 100_000,) * 2)

print("a crash in the middle of a copy")
os.makedirs(P("many"))
for i in range(3000):
    Path(P("many", f"{i:04d}.txt")).write_text(str(i))
told, code, bad, err = start('''
def steps(ctx):
    import explorer.services.transfer_engine as engine
    yield lambda: ctx.main.isVisible()
    t = ctx.transfers.start([P("many")], P("backup"), move=False)
    yield lambda: t.counts().get("verified", 0) > 200 or not t.active
    ctx.transfers.pause(t)
    path = os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "transfers", t.id + ".jsonl")
    yield lambda: os.path.exists(path) and t.id in open(os.path.join(os.environ["PYEXPLORER_CONFIG_DIR"], "transfers.json")).read()
    print("NOW", t.active, flush=True)
    yield lambda: False
''', autosave=150, kill_on="NOW")
check(code == (-signal.SIGKILL if os.name == "posix" else code) and told is None, "it is killed while it copies")
check(not rows_file.exists(), "...a stray list of files has gone after its day")
told, code, bad, err = start('''
def steps(ctx):
    yield lambda: ctx.main.isVisible()
    t = ctx.transfer_log.transfers[-1]
    counts = t.counts()
    states = {f.state for f in t.files}
    tell(state=t.state, counts=counts, states=sorted(states), rows=len(t.files), n=t.file_count, failed=t.failed)
    ctx.transfer_log.clear()
''')
check(code == 0 and not bad and told["state"] == "cancelled" and told["n"] == 3000 and told["rows"] == 3001,
      f"the next time it is listed as cancelled, with all its files {told} {err[-1500:] if bad or code else ''}")
check(set(told["states"]) <= {"verified", "copied", "not_copied"} and told["counts"].get("not_copied", 0) > 0,
      "...what it didn't get to is \"not copied\"")
left = os.listdir(Path(CFG, "transfers"))              # (half of a file, perhaps, if it was killed while it wrote)
check(saved("transfers.json")["transfers"] == [] and all(name.endswith(".tmp") for name in left),
      f"Clear finished: they are gone from the disk, too {left}")

print("ALL START AND EXIT TESTS PASSED")
