"""
Tests for Git in the folder view: services/git.py against real repositories (changes of every kind, ahead and behind,
worktrees, submodules, odd names), that a repository can't make PyExplorer run a program, how often git is asked, and
the branch, the marks and "Changes only" in the interface. Skipped without git.

    python tests/test_git.py
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-git-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-git-"))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "share")
os.environ["GIT_CONFIG_GLOBAL"] = os.path.join(BASE, "yours.gitconfig")        # (never your own settings)
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

from explorer.services import git as G  # noqa: E402
from explorer.services.git import CONFLICT, IGNORED, MODIFIED, NEW, Git, Repo  # noqa: E402

POSIX = not sys.platform.startswith("win")
if not G.program():
    print("SKIPPED: git isn't installed")
    sys.exit(0)


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def P(*parts):
    return os.path.join(BASE, *parts)


def write(path, text="x\n", when=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    if when:
        os.utime(path, (when, when))
    return path


def git(where, *args, ok=True):
    r = subprocess.run([G.program(), "-c", "protocol.file.allow=always", *args], cwd=where, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    if ok and r.returncode:
        raise RuntimeError(f"git {args}: {r.stderr}")
    return r.stdout


with open(os.environ["GIT_CONFIG_GLOBAL"], "w") as _fh:
    _fh.write("[user]\n\tname = Alex\n\temail = alex@example.com\n[init]\n\tdefaultBranch = main\n[commit]\n\tgpgSign = false\n"
              "[advice]\n\tdetachedHead = false\n")


class Now:
    """A runner that does it there and then."""
    asked = 0

    def submit(self, fn, *args, pool="", on_done=None, on_error=None, **kw):
        Now.asked += 1
        try:
            result = fn(*args, **kw)
        except Exception as exc:  # noqa: BLE001
            on_error(exc)
            return
        on_done(result)


class Later(Now):
    """...or when told to."""
    def __init__(self):
        self.waiting = []

    def submit(self, fn, *args, **kw):
        self.waiting.append(lambda: Now.submit(self, fn, *args, **kw))


def looked(folder, **kw):
    g = Git(Now(), lambda root: None, **kw)
    g.look(folder)
    return g


print("what changed")
R = P("project")
os.makedirs(R)
git(R, "init", "-q")
empty = G.ask(R)
check(empty.branch == "main" and not empty.commit and "Nothing committed yet" in empty.summary and empty.name == "main", "a repository without a commit")
for name in ("read me.txt", "src/app.py", "src/deep/er/x.py", "src/gone.py", "docs/old name.md", "docs/guide.md", "Grüße/ö.txt", "both.txt", "kept.txt"):
    write(os.path.join(R, *name.split("/")), name * 30 + "\n")
write(os.path.join(R, ".gitignore"), "build/\n*.log\n")
git(R, "add", "-A")
git(R, "commit", "-qm", "one")
clean = G.ask(R)
check(not clean.marks and clean.changes == 0 and clean.what_changed == "Nothing changed since the last commit" and len(clean.commit) == 40, "nothing changed")
write(os.path.join(R, "src", "deep", "er", "x.py"), "changed\n")
write(os.path.join(R, "Grüße", "ö.txt"), "changed\n")
write(os.path.join(R, "both.txt"), "changed\n")
git(R, "add", "both.txt")
os.remove(os.path.join(R, "src", "gone.py"))
git(R, "mv", "docs/old name.md", "new name.md")
write(os.path.join(R, "fresh", "inner", "a.txt"))
write(os.path.join(R, "fresh", "b.log"))
write(os.path.join(R, "staged.txt"))
git(R, "add", "staged.txt")
write(os.path.join(R, "build", "out", "x.o"))
write(os.path.join(R, "trace.log"))
git(R, "rm", "-q", "--cached", "kept.txt")
g = looked(R)
repo = g.repo_of(R)


def m(*path):
    return g.mark(path[-1], os.path.join(R, *path[:-1]))


check(m("src", "deep", "er", "x.py") == MODIFIED and m("Grüße", "ö.txt") == MODIFIED, "modified, also with umlauts")
check(m("both.txt") == MODIFIED and g.is_staged("both.txt", R) and not g.is_staged("x.py", os.path.join(R, "src", "deep", "er")), "staged or not")
check(m("staged.txt") == NEW and g.is_staged("staged.txt", R) and m("fresh") == NEW, "new files and folders")
check(m("fresh", "inner") == NEW and m("fresh", "inner", "a.txt") == NEW and m("fresh", "b.log") == IGNORED, "in a new folder: new, unless ignored")
check(m("build") == IGNORED and m("build", "out", "x.o") == IGNORED and m("trace.log") == IGNORED, "ignored, and all that is in it")
check(m("src") == MODIFIED and m("src", "deep") == MODIFIED and m("src", "deep", "er") == MODIFIED, "a folder shows that something in it changed")
check(m("src", "app.py") == "" and m("read me.txt") == "" and m(".gitignore") == "" and m("docs", "guide.md") == "", "what didn't change has no mark")
check(m("new name.md") == MODIFIED and m("docs") == MODIFIED, "renamed into another folder: both folders changed")
check(repo.deleted == ["src/gone.py"], "deleted: counted - and taken out of Git, but still there, isn't deleted")
check(m("kept.txt") == NEW, "...it is new to Git now")
check(repo.changes == 7 and repo.what_changed == "7 changed or new, 1 deleted since the last commit (4 staged)", f"in words: {repo.what_changed}")
sub = looked(os.path.join(R, "src", "deep"))
check(sub.repo_of(os.path.join(R, "src", "deep")).root == R and sub.mark("er", os.path.join(R, "src", "deep")) == MODIFIED and
      sub.repo_of(R) is not None and sub.mark("src", R) == MODIFIED and sub.mark("x.py", os.path.join(R, "src", "deep", "er")) == MODIFIED,
      "opened somewhere inside: the folders above and below are known too")
if POSIX:
    os.symlink(os.path.join(R, "src"), P("link to src"))
    through = looked(P("link to src"))
    check(through.mark("deep", P("link to src")) == MODIFIED and through.mark("x.py", P("link to src", "deep", "er")) == MODIFIED, "through a link into the middle of it")
    odd = os.path.join(R, "odd\nname\t\"q\".txt")
    write(odd)
    check(looked(R).mark(os.path.basename(odd), R) == NEW, "a name with a line break and quotes")
    os.remove(odd)

print("branches")
git(R, "stash", "-q", "-u")
H = P("hub.git")
git(BASE, "clone", "-q", "--bare", R, H)
git(R, "remote", "add", "origin", H)
git(R, "fetch", "-q", "origin")
git(R, "branch", "-q", "--set-upstream-to", "origin/main")
check(G.ask(R).counts == "" and "origin/main: the same" in G.ask(R).summary, "the same as its upstream")
other = P("other")
git(BASE, "clone", "-q", H, other)
write(os.path.join(other, "both.txt"), "theirs\n")
git(other, "commit", "-qam", "theirs")
git(other, "push", "-q")
git(R, "fetch", "-q")
for n in (1, 2):
    write(os.path.join(R, "both.txt"), f"ours {n}\n")
    git(R, "commit", "-qam", f"ours {n}")
repo = G.ask(R)
check((repo.ahead, repo.behind, repo.counts) == (2, 1, "↑2 ↓1") and "origin/main: 2 to push, 1 to pull" in repo.summary, "ahead and behind")
git(R, "config", "status.aheadBehind", "false")
check(G.ask(R).counts == "↑2 ↓1", "...also where git is told not to count")
git(R, "merge", "origin/main", ok=False)
g = looked(R)
check(g.mark("both.txt", R) == CONFLICT and g.repo_of(R).marks[""] == CONFLICT, "in conflict")
git(R, "merge", "--abort")
git(R, "checkout", "-q", "--detach")
alone = G.ask(R)
check(alone.branch == "" and alone.name == f"({alone.commit[:7]})" and alone.summary.startswith("On no branch"), "at a commit, on no branch")
git(R, "checkout", "-q", "main")
git(R, "worktree", "add", "-q", "-b", "side", P("side by side"))
write(P("side by side", "only here.txt"))
side = looked(P("side by side", "src"))
check(side.repo_of(P("side by side")).branch == "side" and side.mark("only here.txt", P("side by side")) == NEW, "a second working tree (.git is a file)")
git(other, "submodule", "add", "-q", H, "lib")
inner = looked(os.path.join(other, "lib", "src"))
check(inner.repo_of(os.path.join(other, "lib")).root == os.path.join(other, "lib") and looked(other).mark("lib", other) == NEW, "a submodule is a repository of its own")

print("where there is nothing to say")
check(G.locate(os.path.join(R, ".git", "refs")) == ("", "") and G.locate(os.path.join(R, ".git")) == ("", ""), "in the .git folder itself")
check(G.locate(H) == ("", ""), "in a repository without files")
os.makedirs(P("fake", ".git"))
check(looked(P("fake")).repo_of(P("fake")) is None, "a .git folder with nothing in it")
git(P("fake"), "init", "-q")
git(P("fake"), "config", "core.bare", "true")
check(G.ask(P("fake")) is None, "...or one that says it has no files")
check(looked(P("share")).repo_of(P("share")) is None and looked("sftp://host/x").repo_of("sftp://host/x") is None, "other places")
whole = P("whole home")
git(BASE, "clone", "-q", H, whole)
git(whole, "config", "status.showUntrackedFiles", "no")
write(os.path.join(whole, "private.txt"))
write(os.path.join(whole, "both.txt"), "mine\n")
g = looked(whole)
check(g.mark("private.txt", whole) == "" and g.mark("both.txt", whole) == MODIFIED, "told not to list what isn't in Git: so be it")
git(whole, "config", "core.worktree", os.path.abspath(os.sep))
check(looked(whole).mark("both.txt", whole) == MODIFIED, "a repository that points at the whole disk: only its folder is looked at")

if POSIX:
    print("a repository can't make PyExplorer run anything")
    RAN = P("ran.txt")

    def program(name, body):
        path = P("bin", name)
        write(path, "#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    evil = program("evil", f'echo "$0 $*" >> "{RAN}"; cat')

    def hostile(name, *settings, attributes="* filter=x\n", plain=True):
        """A repository with ``settings``, whose file has to be compared: what runs?"""
        where = P("hostile", name)
        os.makedirs(where)
        git(where, "init", "-q")
        write(os.path.join(where, "a.bin"), "one\n")
        write(os.path.join(where, ".gitattributes"), attributes)
        git(where, "add", "-A")
        git(where, "commit", "-qm", "one")
        for setting in settings:
            with open(os.path.join(where, ".git", "config"), "a") as fh:
                fh.write(setting + "\n")
        os.utime(os.path.join(where, "a.bin"), (1e9, 1e9))        # (touched: git has to read it)

        def runs(what):
            if os.path.exists(RAN):
                os.remove(RAN)
            os.utime(os.path.join(where, "a.bin"), (1e9, 1e9))
            what()
            return os.path.exists(RAN)
        if plain:
            check(runs(lambda: subprocess.run([G.program(), "--no-optional-locks", "status", "--porcelain"], cwd=where, capture_output=True,
                                              stdin=subprocess.DEVNULL)),
                  f"{name}: a plain git status runs it")
        answer = []
        quiet = not runs(lambda: answer.append(G.ask(where)))
        return quiet, answer[0]

    quiet, repo = hostile("fsmonitor", f'[core]\n\tfsmonitor = "{evil}"')
    check(quiet and repo.branch == "main" and not repo.problem, "...PyExplorer doesn't, and still knows the branch")
    quiet, repo = hostile("a filter", f'[filter "x"]\n\tclean = "{evil}"')
    check(quiet and not repo.problem, "...not here")
    quiet, repo = hostile("a required filter", f'[filter "x"]\n\tprocess = "{evil}"\n\trequired = true')
    check(quiet and not repo.problem, "...nor here")
    quiet, repo = hostile("a filter with an odd name", f'[filter "A.b c\\"d"]\n\tCLEAN = "{evil}"', attributes="* filter=A.b\n", plain=False)
    check(quiet and not repo.problem, "quotes, dots and capitals in its name")
    quiet, repo = hostile("a filter named x=y", f'[filter "x=y"]\n\tclean = "{evil}"', attributes="* filter=x=y\n")
    check(quiet and "wasn't asked" in repo.problem and repo.name == "Git: no answer", "...one that can't be switched off: git isn't asked at all")
    write(P("hostile-include"), f'[filter "x"]\n\tclean = "{evil}"\n')
    quiet, repo = hostile("an included file", f'[include]\n\tpath = {P("hostile-include")}')
    check(quiet and not repo.problem, "...named in a file that its settings include")
    lfs_path = os.environ["PATH"]
    program("git-lfs", f'echo "lfs $*" >> "{P("lfs.txt")}"; if git config --get-regexp "^lfs.extension" >/dev/null; then {evil} extension; else cat; fi')
    os.environ["PATH"] = P("bin") + os.pathsep + lfs_path
    shared = '[filter "lfs"]\n\tclean = git-lfs clean -- %f\n\tsmudge = git-lfs smudge -- %f\n\trequired = true'
    quiet, repo = hostile("git-lfs", shared, attributes="*.bin filter=lfs\n", plain=False)
    check(quiet and os.path.exists(P("lfs.txt")) and not repo.problem and not repo.marks, "Git LFS, just as it sets itself up, may run")
    with open(os.environ["GIT_CONFIG_GLOBAL"], "a") as fh:
        fh.write(shared + "\n")
    quiet, repo = hostile("an LFS extension", f'[lfs "extension.bad"]\n\tclean = {evil}', attributes="*.bin filter=lfs\n")
    check(quiet and not repo.problem, "...but not with an extension that the repository brings")
    os.environ["PATH"] = lfs_path
    quiet, repo = hostile("a hook", plain=False)
    hook = write(P("hostile", "a hook", ".git", "hooks", "post-index-change"), f"#!/bin/sh\n{evil} hook\n")
    os.chmod(hook, 0o755)
    if os.path.exists(RAN):
        os.remove(RAN)
    G.ask(P("hostile", "a hook"))
    check(not os.path.exists(RAN), "its hooks don't run")
    switches = G.safe_switches([G.Setting(True, "hook.bad.command", "x"), G.Setting(False, "filter.mine.clean", "mine"), G.Setting(True, "core.editor", "x")])
    check("hook.bad.enabled=false" in switches and not any("mine" in s for s in switches), "your own settings, for all repositories, are left alone")
    old_run, calls = G._run, []

    def old_git(args, root, running=None):                   # (before 2.26: no --show-scope)
        calls.append(args)
        if "--show-scope" in args:
            raise OSError("error: unknown option `show-scope'")
        return old_run(args, root, running)
    G._run = old_git
    check(all(s.own for s in G.read_settings(G.program(), R)) and len(calls) == 2, "a git that can't say whose a setting is: none is trusted")
    G._run = old_run

    print("git that fails, is slow, or isn't there")
    slow = program("slow-git", "sleep 30")
    G.TIMEOUT, real_program = 0.3, G.program
    G.program = lambda: slow
    started = time.monotonic()
    repo = G.ask(R)
    check("longer than" in repo.problem and time.monotonic() - started < 5, "too slow: stopped, and said so")
    G.TIMEOUT = 60
    failing = program("bad-git", 'echo "fatal: detected dubious ownership in repository" >&2; exit 128')
    G.program = lambda: failing
    g = looked(R)
    check("dubious ownership" in g.repo_of(R).summary and g.repo_of(R).name == "Git: no answer" and g.mark("both.txt", R) == "", "refused: what git says is in the tip")
    G.program = lambda: ""
    check(looked(R).repo_of(R) is None, "not installed: nothing is shown")
    G.program = real_program
    here, path = os.getcwd(), os.environ["PATH"]
    program("git", "echo wrong")
    os.chdir(P("bin"))
    os.environ["PATH"] = "." + os.pathsep + path
    check(G.program() == real_program() and G.program() != P("bin", "git") and os.path.isabs(G.program()), "a \"git\" in the current folder is not taken")
    os.environ["PATH"] = path
    os.chdir(here)

print("how often git is asked")
news, clock = [], [1000.0]
real_time, G.time = G.time, type("T", (), {"monotonic": staticmethod(lambda: clock[0])})
runner = Later()
on = [True]
g = Git(runner, news.append, enabled=lambda: on[0], is_far=lambda p: "far" in p)


def go():
    waiting, runner.waiting = runner.waiting, []
    for run in waiting:
        run()
    return len(waiting)


g.look(R)
g.look(R)
check(go() == 1 and news == [R], "once, however often the folder is opened meanwhile")
g.look(R)
check(go() == 0, "a moment later: the answer is still good")
g.repo_of(R).took = 0.1
g.look(R, again=True)
check(go() == 0 and g.repo_of(R).stale, "something changed, but it was asked this very moment: noted")
clock[0] += 0.5
g.keep_up([R])
check(go() == 1 and news == [R] and not g.repo_of(R).stale, "...and asked as soon as it may; no news, so nobody is told")
statuses, real_ask = [], G.ask
G.ask = lambda root, running=None: (statuses.append(root), real_ask(root, running))[1]
g.look(os.path.join(R, "src"))
g.look(os.path.join(R, "docs"))
check(go() == 2 and not statuses and g.mark("x.py", os.path.join(R, "src")) == "" and g.repo_of(os.path.join(R, "docs")).root == R,
      "folders opened in the tree: only where they are is looked up, git isn't asked for each")
G.ask = real_ask
g.keep_up([R, os.path.join(R, "src")])
clock[0] += 2
g.keep_up([R])
check(go() == 0, "asked every three seconds at the soonest")
clock[0] += 1.1
g.keep_up([R, os.path.join(R, "src")])
check(go() == 1, "...once for all of its folders")
g.repo_of(R).took = 1.0
clock[0] += 19
g.keep_up([R])
check(go() == 0, "a big one that takes a second: every twenty")
clock[0] += 1.5
g.keep_up([R], lazily=True)
check(go() == 0, "...and less often while you work in another program")
g.keep_up([R])
check(go() == 1, "(it is asked now)")
write(os.path.join(R, "another.txt"))
clock[0] += 60
g.keep_up([R])
go()
check(news == [R, R] and g.mark("another.txt", R) == NEW, "a change: told")
g.look(R, again=True)
clock[0] += 5
g.look(R, again=True)
g.look(R, again=True)
check(go() == 1 and g.repo_of(R).stale, "asked for again while it is being asked: once more after that")
g.look(P("far", "away"))
g.look(P("share"))
check(go() == 1 and g.repo_of(P("share")) is None, "not on network drives")
g.look(P("share"))
check(go() == 0, "a folder in no repository isn't looked into all the time")
os.makedirs(P("share"), exist_ok=True)
git(P("share"), "init", "-q")
g.look(P("share"), again=True)
go()
check(g.repo_of(P("share")) is not None and news[-1] == P("share"), "...but as soon as it changes")
shutil.rmtree(P("share", ".git"))
clock[0] += 5
g.look(P("share"), again=True)
go()
check(g.repo_of(P("share")) is None and news[-1] == P("share") and news.count(P("share")) == 2, "a repository that goes away")
on[0] = False
g.keep_up([R])
g.look(R, again=True)
check(go() == 0 and g.repo_of(R) is None and g.mark("another.txt", R) == "", "switched off: nothing is asked, nothing shown")
G.time = real_time
big = Repo("/r", marks={f"folder {i % 300}/file {i}": MODIFIED for i in range(60_000)})
started = time.perf_counter()
for i in range(50_000):
    G.mark_of(big, f"folder {i % 300}/sub/other {i}")
check(time.perf_counter() - started < 0.5, f"50,000 marks looked up in {1000 * (time.perf_counter() - started):.0f} ms")
G.IS_WINDOWS = True
check(G.mark_of(G.parse_status("C:\\r", b"1 .M N... 100644 100644 100644 a a Src/App.py\0"), G._key("SRC/app.PY")) == MODIFIED, "Windows: names are the same in capitals and small letters")
G.IS_WINDOWS = not POSIX
os.remove(os.path.join(R, "another.txt"))

# ----------------------------------------------------------------------------------------------------------
print("in the window")
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QHelpEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolTip  # noqa: E402

from explorer.app import build_context  # noqa: E402
from explorer.core.events import Topics  # noqa: E402
from explorer.ui import git_marks  # noqa: E402
from explorer.ui.badges import badges_for  # noqa: E402

git(R, "checkout", "-q", "--", ".")
git(R, "reset", "-q", "--hard")
os.remove(os.path.join(R, "trace.log"))
write(os.path.join(R, "src", "app.py"), "changed\n")
write(os.path.join(R, "brand new.txt"))
write(os.path.join(R, ".hidden"), "x")
write(os.path.join(R, "build", "x.o"))
write(os.path.join(R, "docs", "guide.md"), "changed\n")
PLAIN = P("plain")
write(os.path.join(PLAIN, "note.txt"))

app = QApplication([])
ctx = build_context(app)
ctx.app = app
main, c, s = ctx.main, ctx.commands, ctx.settings
main.restore(None)
main.resize(1100, 700)
main.show()
ctx.dispatcher.start()


def spin(cond=None, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond is not None and cond():
            return True
        time.sleep(0.005)
    return cond is None


def names(tab):
    return [tab.qmodel.entry(tab.qmodel.index(r, 0)).name for r in range(tab.qmodel.rowCount())]


def entry(tab, name):
    return next(e for e in tab.listing.all_entries if e.name == name)


tab = c.active_tab()
bar = tab.breadcrumb
tab.navigate(PLAIN)
spin(lambda: not tab._loading)
check(bar.note is None, "a folder in no repository: no branch")
tab.navigate(R)
check(spin(lambda: bar.note is not None), "a folder in one: the branch shows up")
check(bar.note.name == "main" and bar.note.extra == "↑2 ↓1" and "2 to push, 1 to pull" in bar.note.tip, "with how far ahead and behind")
spin(lambda: not tab._loading)


def marks(tab):
    return {e.name: tab.qmodel.git_mark(e) for e in tab.listing.all_entries if tab.qmodel.git_mark(e)}


check(marks(tab) == {"src": MODIFIED, "docs": MODIFIED, "brand new.txt": NEW, ".hidden": NEW, "build": IGNORED}, f"the marks: {marks(tab)}")
kinds = [(b.kind, b.tip) for b in badges_for(ctx, tab.qmodel, entry(tab, "src"))]
check(kinds == [("git", "Git: Something in it changed since the last commit")], "a badge among the others, with its meaning in the tip")
tip = tab.qmodel.data(tab.qmodel.index_for_path(os.path.join(R, "brand new.txt")), Qt.ItemDataRole.ToolTipRole)
check("Git: New: not in Git yet" in tip, "...and in the file's own tip")

crumbs = bar.crumb_widget


def picture(widget):
    return widget.grab().toImage()


def colours(image):
    return {image.pixelColor(x, y).name() for x in range(0, image.width(), 1) for y in range(0, image.height(), 1)}


app.processEvents()
crumbs._layout()
hits = {kind: (x1, x2) for kind, _i, x1, x2 in crumbs._hits}
check(hits["note"][1] <= crumbs.width() and hits["note"][0] > hits["sep"][1] + 30, "at the right end, with room left to click and type")
before = [h for h in crumbs._hits if h[0] != "note"]
bar.set_note(None)
crumbs._layout()
check(crumbs._hits == before, "the path stands where it stood without it")
long_one = git_marks.Note("branch", "feature/" + "a-very-long-branch-name-" * 8, "↑12 ↓3", "x")
bar.set_note(long_one)
crumbs._layout()
note = next(h for h in crumbs._hits if h[0] == "note")
check(note[3] - note[2] < crumbs.width() / 2 and "…" in crumbs._note_name and [h for h in crumbs._hits if h[0] != "note"] == before,
      "a long branch name is shortened, never wider than two fifths")
picture(crumbs)
size, apart = crumbs.size(), []
for width in range(100, 1000, 20):
    crumbs.resize(width, size.height())
    crumbs._layout()
    start = next((h[2] for h in crumbs._hits if h[0] == "note"), width)
    apart.append(max(h[3] for h in crumbs._hits if h[0] != "note") <= start)
    picture(crumbs)
check(all(apart), "at any width, the path and the branch never overlap")
crumbs.resize(size)
tab._on_git_changed()
app.processEvents()


def tip_at(x):
    said, real = [""], QToolTip.showText
    QToolTip.showText = lambda _pos, text, *_: said.append(text)
    pos = QPoint(int(x), crumbs.height() // 2)
    QApplication.sendEvent(crumbs, QHelpEvent(QEvent.Type.ToolTip, pos, crumbs.mapToGlobal(pos)))
    QToolTip.showText = real
    return said[-1]


crumbs._layout()
x1, x2 = next((h[2], h[3]) for h in crumbs._hits if h[0] == "note")
check("On the branch main" in tip_at((x1 + x2) / 2), "point at it: the whole story")
check(tip_at(10) == "", "a path that shows whole has no tip")
deep = os.path.join(BASE, *(["a folder with quite a long name"] * 6))
os.makedirs(deep)
tab.navigate(deep)
spin(lambda: not tab._loading)
crumbs._layout()
check(tip_at(10) == deep, "...one that doesn't, has")
check(bar.note is None, "out of the repository: no branch")
tab.navigate(R)
check(bar.note is not None and bar.note.name == "main", "back in it: there at once")
spin(lambda: not tab._loading)

clicked = []
bar.set_note(bar.note._replace(menu=clicked.append))
crumbs._layout()
x1, x2 = next((h[2], h[3]) for h in crumbs._hits if h[0] == "note")
at = QPointF((x1 + x2) / 2, crumbs.height() / 2)
for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
    QApplication.sendEvent(crumbs, QMouseEvent(kind, at, crumbs.mapToGlobal(at), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
check(len(clicked) == 1 and bar.currentWidget() is crumbs, "a click opens its menu, and not the address for editing")
items = {a.text(): a for a in git_marks._menu(tab).actions() if a.text()}
check(list(items)[0] == "Changes only (Git)" and not items["Go to the top of the repository"].isEnabled(), "what the menu offers")
items["Copy the branch's name"].trigger()
check(QApplication.clipboard().text() == "main", "...the branch's name to copy")
tab._on_git_changed()

print("changes only")
everything = names(tab)
check(".hidden" not in everything and "read me.txt" in everything and "build" in everything, "everything, to start with")
c.toggle_changes_only()
check(names(tab) == ["docs", "src", ".hidden", "brand new.txt"], f"only what changed, hidden files too: {names(tab)}")
check(tab.place_bar.isVisibleTo(tab) and "4 changed or new" in tab.place_bar.label.text(), tab.place_bar.label.text())
check("4 items changed (of " in tab.summary(), tab.summary())
check(ctx.actions.qaction("view.changes_only").isChecked(), "the command is ticked")
tab.navigate(os.path.join(R, "src"))
spin(lambda: not tab._loading)
check(tab.changes_only and names(tab) == ["app.py"], "it stays on in the folders of the repository")
tab.navigate(os.path.join(R, "src", "deep"))
spin(lambda: not tab._loading)
check(names(tab) == [] and "Nothing changed here" in tab._message, "a folder where nothing changed says so")
tab.navigate(PLAIN)
spin(lambda: not tab._loading)
check(not tab.changes_only and names(tab) == ["note.txt"] and not tab.place_bar.isVisibleTo(tab), "left: off again")
said = []
ctx.bus.subscribe(Topics.STATUS_MESSAGE, lambda text="", **_: said.append(text))
c.toggle_changes_only()
check(not tab.changes_only and said[-1] == "This folder isn't in a Git repository", "in no repository: said so")
tab.navigate(R)
spin(lambda: not tab._loading)
c.toggle_changes_only()
tab.filter_edit.setText("new")
check(names(tab) == ["brand new.txt"], "together with the filter field")
tab.hide_filter()
resets = []
tab.qmodel.modelReset.connect(lambda: resets.append(1))
write(os.path.join(R, "src", "deep", "er", "x.py"), "more\n")          # (src has its mark already)
ctx.git.look(R, again=True)
time.sleep(0.3)
check(spin(lambda: (git_marks.keep_up(ctx), ctx.git.mark("deep", os.path.join(R, "src")) == MODIFIED)[1]) and not resets, "a change elsewhere: noticed, and the list isn't disturbed")
write(os.path.join(R, "read me.txt"), "changed\n")                      # (the folder itself doesn't change by this)
check(spin(lambda: (git_marks.keep_up(ctx), "read me.txt" in names(tab))[1]), "a file edited in another program turns up by itself")
tab.place_bar.button("Show everything").click()
check(names(tab) == everything + ["brand new.txt"] * 0 and not tab.changes_only, "Show everything")

print("in every view")
for mode in ("details", "list", "icons", "columns", "tree"):
    c.set_view_mode(mode)
    spin(lambda: not tab._loading, 5)
    app.processEvents()
    icon = tab.qmodel._decoration(entry(tab, "brand new.txt"))
    plain = ctx.icons.for_entry(entry(tab, "brand new.txt"))
    overlaid = icon.cacheKey() != plain.cacheKey()
    check(overlaid == (mode in ("list", "icons", "columns")), f"{mode}: " + ("on the icon" if overlaid else "in the Badges column"))
    picture(tab.view)
index = tab.qmodel.index_for_path(os.path.join(R, "src"))
tab.view.expand(index)
check(spin(lambda: os.path.join(R, "src") in tab.qmodel.loaded_folders()), "the tree: a folder opened")
inside = tab.qmodel.group_entries(tab.qmodel.index_for_path(os.path.join(R, "src", "app.py")).internalId())
check({e.name: tab.qmodel.git_mark(e) for e in inside} == {"deep": MODIFIED, "app.py": MODIFIED, "gone.py": ""}, "...its files have their marks")
write(os.path.join(R, "src", "deep", "same.py"))
git(R, "add", "-A")
git(R, "commit", "-qm", "all of it")
check(spin(lambda: (git_marks.keep_up(ctx), not marks(tab) or set(marks(tab)) == {"build"})[1]), "committed elsewhere: the marks go")
check(spin(lambda: bar.note.extra == "↑3 ↓1", 5), "...and one more to push")
write(os.path.join(R, "src", "app.py"), "again\n")
ctx.git.look(R, again=True)
check(spin(lambda: (git_marks.keep_up(ctx), marks(tab).get("src") == MODIFIED)[1]), "and come back")
c.toggle_changes_only()
tab.view.expand(tab.qmodel.index_for_path(os.path.join(R, "src")))
spin(lambda: tab.qmodel.index_for_path(os.path.join(R, "src", "app.py")).isValid())
inside = tab.qmodel.group_entries(tab.qmodel.index_for_path(os.path.join(R, "src", "app.py")).internalId())
check([e.name for e in inside] == ["app.py"], "changes only, in the tree: inside the folders as well")
c.toggle_changes_only()
other_repo = P("plain", "inner repo")
os.makedirs(other_repo)
git(other_repo, "init", "-q")
write(os.path.join(other_repo, "new.txt"))
tab.navigate(PLAIN)
spin(lambda: not tab._loading)
tab.view.expand(tab.qmodel.index_for_path(other_repo))
check(spin(lambda: ctx.git.mark("new.txt", other_repo) == NEW) and bar.note is None, "a repository opened in the tree of a folder that is in none")
c.set_view_mode("details")

print("the setting")
tab.navigate(R)
spin(lambda: not tab._loading)
s.set("git.enabled", False)
check(bar.note is None and not marks(tab), "off: no branch, no marks")
git_marks.keep_up(ctx)
spin(timeout=0.2)
check(not ctx.git._repos and not ctx.git._asking, "...and git isn't asked")
s.set("git.enabled", True)
git_marks.keep_up(ctx)
check(spin(lambda: bar.note is not None and marks(tab)), "on again")
branch = bar.note.name
check(branch == "main", "there it is")
main.showMinimized()
app.processEvents()
asked = []
ctx.git.keep_up, real_keep_up = lambda *a, **k: asked.append(a), ctx.git.keep_up
git_marks.keep_up(ctx)
main.showNormal()
app.processEvents()
git_marks.keep_up(ctx)
check(len(asked) == 1 and R in asked[0][0], "nothing is asked while the window is minimised")
ctx.git.keep_up = real_keep_up
ctx.git.stop()
ctx.git.look(R, again=True)
check(not ctx.git._asking, "closing: nothing new is started")

print("\nGIT TESTS PASSED")
main.close()
for where, folders, files in os.walk(BASE):                  # (git's own files are read-only: Windows can't delete those)
    for name in files:
        try:
            os.chmod(os.path.join(where, name), stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
shutil.rmtree(BASE, ignore_errors=True)
sys.stdout.flush()
os._exit(0)
