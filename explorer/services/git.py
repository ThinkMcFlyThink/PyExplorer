"""
Git, in a small way: which branch a folder is on, how far ahead and behind, and what has changed. No Qt.

    git = Git(runner, on_changed, enabled, is_far)
    git.look(folder)                     a folder is on show: find out about it (in a worker thread)
    git.repo_of(folder) -> Repo          what is known about the repository it is in; None: in none, or not known yet
    git.mark(name, folder) -> str        of an item in it: MODIFIED | NEW | IGNORED | CONFLICT | ""
    git.keep_up(folders)                 called now and then with the folders on show: asks again when it is time

It all comes from one command, ``git status``, which changes nothing (--no-optional-locks). A file can change without
its folder changing, so the repositories on show are asked again every few seconds - less often the longer they take.

Opening a folder must never run a program that the folder names. A repository can bring settings of its own, and some
of them do just that: ``git status`` would run them, for anybody who opens a folder from a stranger's zip file. So the
settings are read first (which runs nothing), and those that name a program are switched off - but for Git LFS's two,
word for word as it writes them itself. Nothing is fetched from a server either.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from ..core.platform_info import IS_MAC, IS_WINDOWS, NO_WINDOW

MODIFIED, NEW, IGNORED, CONFLICT = "modified", "new", "ignored", "conflict"
CHANGED = frozenset((MODIFIED, NEW, CONFLICT))

AGAIN = 3.0                      # seconds after which a repository on show is asked again, at the soonest
SHARE = 20                       # ...and no more than a 20th of the time is spent asking
NONE_AGAIN = 30.0                # a folder in no repository: looked at again after this long
PROBLEM_AGAIN = 600.0            # git couldn't answer: asked again after this long (F5 asks at once)
TIMEOUT = 60                     # seconds
_LFS = {"git-lfs clean -- %f", "git-lfs smudge -- %f", "git-lfs smudge --skip -- %f",
        "git-lfs filter-process", "git-lfs filter-process --skip"}
_NO = ("false", "no", "off", "0")


@dataclass
class Repo:
    root: str
    branch: str = ""                                           # "" = on none: at a commit by itself
    commit: str = ""                                           # "" = nothing committed yet
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    marks: Dict[str, str] = field(default_factory=dict)        # path below the root (see _key) -> its mark; folders too
    staged: Set[str] = field(default_factory=set)
    changes: int = 0                                           # files changed, new or in conflict
    deleted: List[str] = field(default_factory=list)           # in the last commit, no longer on the disk
    problem: str = ""                                          # why git couldn't say anything
    asked: float = 0.0                                         # when, and how long it took
    took: float = 0.0
    stale: bool = False                                        # something changed since

    @property
    def name(self) -> str:
        if self.problem:
            return "Git: no answer"
        return self.branch or f"({self.commit[:7]})"

    @property
    def counts(self) -> str:
        """How far from its upstream: "↑2 ↓1"."""
        return " ".join(([f"↑{self.ahead:,}"] if self.ahead else []) + ([f"↓{self.behind:,}"] if self.behind else []))

    @property
    def summary(self) -> str:
        if self.problem:
            return self.problem
        lines = [f"On the branch {self.branch}" if self.branch else f"On no branch, at the commit {self.commit[:10]}"]
        if not self.commit:
            lines.append("Nothing committed yet")
        if self.upstream:
            parts = ([f"{self.ahead:,} to push"] if self.ahead else []) + ([f"{self.behind:,} to pull"] if self.behind else [])
            lines.append(f"{self.upstream}: {', '.join(parts) or 'the same'} (as of the last fetch)")
        lines.append(self.what_changed)
        return "\n".join(lines)

    @property
    def what_changed(self) -> str:
        parts = ([f"{self.changes:,} changed or new"] if self.changes else []) + ([f"{len(self.deleted):,} deleted"] if self.deleted else [])
        return (", ".join(parts) or "Nothing changed") + " since the last commit" + (f" ({len(self.staged):,} staged)" if self.staged else "")


class Place(NamedTuple):
    """Where a folder is in its repository."""
    root: str                                                  # "" = in none
    inside: str                                                # the path from the root to it, with "/"
    found: float                                               # when


def _key(path: str) -> str:
    """How a path is written in ``Repo.marks``: as the file system compares names."""
    if IS_MAC:
        path = unicodedata.normalize("NFC", path)              # (git says é as one letter, the disk may have two)
    return path.lower() if IS_MAC or IS_WINDOWS else path


def find_root(folder: str) -> str:
    """The top of the working tree ``folder`` is in: where the ".git" is (a folder, or a file in a worktree or a
    submodule). "" if there is none, or in the repository's own ".git" folder."""
    at = folder
    while True:
        if os.path.basename(at) == ".git":
            return ""
        if os.path.exists(os.path.join(at, ".git")):
            return at
        above = os.path.dirname(at)
        if above == at or not above:
            return ""
        at = above


def locate(folder: str) -> Tuple[str, str]:
    """(root, path from there to ``folder``). Through a link to a folder in the middle of a repository, too."""
    for path in (folder, os.path.realpath(folder)):
        root = find_root(path)
        if root:
            return root, path[len(root):].replace(os.sep, "/").strip("/")
    return "", ""


# ======================================================================
# Asking git
# ======================================================================
def program() -> str:
    """The git on PATH - not one lying in the current folder, where Windows would look first. "" if there is none."""
    for folder in os.get_exec_path():
        found = os.path.isabs(folder) and shutil.which(os.path.join(folder, "git.exe" if IS_WINDOWS else "git"))
        if found:
            return "" if found == "/usr/bin/git" and IS_MAC and not _mac_has_tools() else found
    return ""


@lru_cache(maxsize=None)
def _mac_has_tools() -> bool:
    """macOS without the developer tools has a "git" that only asks to install them: that one is left alone."""
    try:
        return subprocess.run(["/usr/bin/xcode-select", "-p"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _environment() -> Dict[str, str]:
    yours = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")            # (where your own settings are)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in yours}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="none", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    return env


def _run(args: List[str], root: str, running: Optional[set] = None) -> bytes:
    """What it prints. OSError with what git says if it fails or takes too long. ``running``: the programs at work,
    for whoever wants to stop them."""
    proc = subprocess.Popen(args, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=_environment(), creationflags=NO_WINDOW)
    if running is not None:
        running.add(proc)
    try:
        out, err = proc.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=1)                        # (a program that git started may hold on to the pipe)
        except subprocess.TimeoutExpired:
            pass
        raise OSError(f"Git took longer than {TIMEOUT} seconds here.") from None
    finally:
        if running is not None:
            running.discard(proc)
    if proc.returncode:
        raise OSError(err.decode("utf-8", "replace").strip() or f"git failed (code {proc.returncode})")
    return out


class Setting(NamedTuple):
    own: bool                                                  # the repository's own (not yours, for all of them)
    key: str
    value: str


def read_settings(git: str, root: str, running: Optional[set] = None) -> List[Setting]:
    try:
        fields = _run([git, "config", "--list", "--show-scope", "-z"], root, running).split(b"\0")
        pairs = list(zip(fields[::2], fields[1::2]))
    except OSError:                                            # (before git 2.26 it can't say whose they are: none is trusted)
        pairs = [(b"local", entry) for entry in _run([git, "config", "--list", "-z"], root, running).split(b"\0") if entry]
    out = []
    for scope, entry in pairs:
        key, _, value = entry.partition(b"\n")
        out.append(Setting(scope in (b"local", b"worktree"), os.fsdecode(key), value.decode("utf-8", "replace").strip()))
    return out


def safe_switches(settings: Iterable[Setting]) -> List[str]:
    """The ``-c`` switches under which ``git status`` runs no program that the repository names. OSError if there
    can't be any."""
    out = ["core.fsmonitor=false", "core.hooksPath=" + os.devnull]
    settings = list(settings)
    # (Git LFS runs the programs named as its "extensions": with any of those, it is switched off as well.)
    lfs = not any(s.own and s.key.lower().startswith("lfs.extension.") for s in settings)
    drivers: Dict[str, None] = {}
    for s in settings:
        section, _, rest = s.key.partition(".")
        name, _, part = rest.rpartition(".")
        if section.lower() == "filter" and part.lower() in ("clean", "smudge", "process"):
            if (s.own and not (lfs and s.value in _LFS)) or (not lfs and "lfs" in s.value):
                drivers[name] = None
        elif s.own and section.lower() == "hook" and part.lower() == "command":
            out.append(f"hook.{name}.enabled=false")
    for name in drivers:
        out += [f"filter.{name}.clean=", f"filter.{name}.smudge=", f"filter.{name}.process=", f"filter.{name}.required=false"]
    if any("=" in switch.rpartition("=")[0] for switch in out):      # (it would be read as another setting)
        raise OSError("This repository's settings name a program in a way that can't be switched off, so it wasn't asked.")
    return [word for switch in out for word in ("-c", switch)]


def ask(root: str, running: Optional[set] = None) -> Optional[Repo]:
    """(Worker thread) Everything about the repository at ``root``; None if there is nothing to say: git isn't
    installed, or what is there isn't a repository with files."""
    git = program()
    if not git:
        return None
    began = time.monotonic()
    try:
        settings = read_settings(git, root, running)
        last = {s.key.lower(): s.value.lower() for s in settings}
        if last.get("core.bare", "false") not in _NO:
            return None
        # (Someone who keeps a whole home folder in Git tells it not to list what isn't in it: so be it.)
        listed = [] if last.get("status.showuntrackedfiles", "") in _NO else ["--untracked-files=normal", "--ignored=matching"]
        out = _run([git, "--no-pager", "--no-optional-locks", "--work-tree=" + root, *safe_switches(settings), "status",
                    "--porcelain=v2", "--branch", "--ahead-behind", "-z", "--ignore-submodules=dirty", "--find-renames", *listed],
                   root, running)
        repo = parse_status(root, out)
    except (OSError, ValueError) as exc:
        if "not a git repository" in str(exc):
            return None
        repo = Repo(root, problem=str(exc) or "Git couldn't say.")
    repo.asked = time.monotonic()
    repo.took = repo.asked - began
    return repo


def parse_status(root: str, out: bytes) -> Repo:
    """``git status --porcelain=v2 --branch -z``"""
    repo = Repo(root)
    marks = repo.marks

    def changed_in(path: str, mark: str = MODIFIED) -> None:
        """A folder shows that something in it changed, up to the top."""
        while path:
            path = path.rpartition("/")[0]
            if marks.get(path) in (CONFLICT, mark):
                return
            marks[path] = mark

    fields = iter(out.split(b"\0"))
    for line in fields:
        kind = line[:1]
        if kind == b"#":
            key, _, value = line[2:].decode("utf-8", "replace").partition(" ")
            if key == "branch.oid":
                repo.commit = "" if value == "(initial)" else value
            elif key == "branch.head":
                repo.branch = "" if value == "(detached)" else value
            elif key == "branch.upstream":
                repo.upstream = value
            elif key == "branch.ab":
                ahead, _, behind = value.partition(" ")
                repo.ahead, repo.behind = int(ahead.lstrip("+")), int(behind.lstrip("-"))
        elif kind in (b"1", b"2"):
            parts = line.split(b" ", 8 if kind == b"1" else 9)
            states, name = parts[1], os.fsdecode(parts[-1])
            path = _key(name)
            if kind == b"2":                                   # (renamed: what it was called is gone from its folder)
                changed_in(_key(os.fsdecode(next(fields, b""))))
            if states[:1] != b".":
                repo.staged.add(path)
            if states[1:] == b"D" or states == b"D.":
                repo.deleted.append(name)
            else:
                repo.changes += 1
                marks[path] = NEW if states[:1] == b"A" else MODIFIED
            changed_in(path)
        elif kind == b"u":
            repo.changes += 1
            path = _key(os.fsdecode(line.split(b" ", 10)[-1]))
            marks[path] = CONFLICT
            changed_in(path, CONFLICT)
        elif kind == b"?":
            repo.changes += 1
            path = _key(os.fsdecode(line[2:])).rstrip("/")
            marks[path] = NEW
            changed_in(path)
        elif kind == b"!":
            marks[_key(os.fsdecode(line[2:])).rstrip("/")] = IGNORED
    if repo.deleted:                                           # (taken out of Git but kept on the disk: it is listed as new)
        repo.deleted = [name for name in repo.deleted if _key(name) not in marks]
    return repo


def mark_of(repo: Repo, path: str) -> str:
    """``path``: from the root, as ``_key`` writes it. Git names a new or ignored folder, not what is in it."""
    found = repo.marks.get(path)
    if found is not None:
        return found
    while path:
        path = path.rpartition("/")[0]
        found = repo.marks.get(path)
        if found is not None:
            return found if path and found in (IGNORED, NEW) else ""
    return ""


# ======================================================================
# Keeping up with it
# ======================================================================
class Git:
    def __init__(self, runner, on_changed: Callable[[str], None], enabled: Callable[[], bool] = lambda: True,
                 is_far: Callable[[str], bool] = lambda path: False) -> None:
        """``on_changed(root)``: there is news about that repository (UI thread). ``is_far``: on a network, where
        asking takes too long."""
        self._runner, self._on_changed, self._enabled, self._is_far = runner, on_changed, enabled, is_far
        self._places: Dict[str, Place] = {}                    # folder -> where it is
        self._repos: Dict[str, Repo] = {}
        self._asking: Dict[str, bool] = {}                     # a root (or a folder not known yet) -> again after this?
        self._running: set = set()                             # the programs at work
        self._stopped = False

    # -- what is known ------------------------------------------------------------------
    def _place(self, folder: str) -> Optional[Place]:
        place = self._places.get(folder)
        below, at = "", folder
        while place is None:                                   # (opened in a tree, say: as the nearest one above it)
            above, name = os.path.split(at)
            if above == at or not name:
                return None
            below, at = f"{name}/{below}" if below else name, above
            place = self._places.get(at)
        if below and place.root:
            return Place(place.root, f"{place.inside}/{below}" if place.inside else below, place.found)
        return place

    def repo_of(self, folder: str) -> Optional[Repo]:
        if not self._repos or not self._enabled():
            return None
        place = self._place(folder)
        return self._repos.get(place.root) if place is not None else None

    def _known(self, name: str, folder: str) -> Tuple[Optional[Repo], str]:
        if not self._repos:
            return None, ""
        place = self._place(folder)
        repo = self._repos.get(place.root) if place is not None else None
        return repo, _key(f"{place.inside}/{name}" if place.inside else name) if repo is not None else ""

    def mark(self, name: str, folder: str) -> str:
        """Asked for every row that is drawn: it only looks things up."""
        repo, path = self._known(name, folder)
        return mark_of(repo, path) if repo is not None and self._enabled() else ""

    def is_staged(self, name: str, folder: str) -> bool:
        repo, path = self._known(name, folder)
        return repo is not None and path in repo.staged

    # -- asking ---------------------------------------------------------------------------
    def look(self, folder: str, again: bool = False) -> None:
        """``folder`` was opened. ``again``: something changed in it, so what was said a moment ago won't do."""
        if self._stopped or not self._enabled() or "://" in folder or self._is_far(folder):
            return
        place, now = self._places.get(folder), time.monotonic()
        repo = self._repos.get(place.root) if place is not None else None
        if repo is not None:
            if now - repo.asked < (self._soonest(repo) if again else AGAIN):
                repo.stale = repo.stale or again               # (keep_up asks when it may)
                return
        elif place is not None and not again and now - place.found < NONE_AGAIN:
            return
        self._ask(folder, place.root if place is not None else "", again)

    @staticmethod
    def _soonest(repo: Repo) -> float:
        return max(0.25, repo.took * 4)

    def _ask(self, folder: str, root: str, again: bool = False) -> None:
        asking = root or folder
        if asking in self._asking:
            self._asking[asking] = self._asking[asking] or again
            return
        # (A folder opened in the tree: if its repository answered just now, or is about to, that will do.)
        now = time.monotonic()
        enough = set() if root or again else {r for r, repo in self._repos.items() if now - repo.asked < AGAIN} | set(self._asking)
        self._asking[asking] = False

        def work() -> Tuple[str, str, Optional[Repo]]:
            top, inside = locate(folder)
            if not top or top in enough:
                return top, inside, None
            repo = ask(top, self._running)
            return (top, inside, repo) if repo is not None else ("", "", None)

        def done(result: Tuple[str, str, Optional[Repo]]) -> None:
            top, inside, repo = result
            once_more = self._asking.pop(asking, False)
            old, was = self._repos.get(top or root), self._place(folder)
            self._remember(folder, top, inside)
            if top and repo is None:                           # (only its place was looked for)
                repo = old
            elif repo is not None:
                repo.stale = once_more
                self._repos[top] = repo
            elif root:
                self._repos.pop(root, None)                    # (there is none any more)
                for path in [p for p, place in self._places.items() if place.root == root]:
                    del self._places[path]
                self._remember(folder, "", "")
            if top != (was.root if was is not None else "") or _differs(old, repo):
                self._on_changed(top or root)

        def failed(_exc: BaseException) -> None:
            self._asking.pop(asking, None)
            self._remember(folder, "", "")
        try:
            self._runner.submit(work, pool="misc", on_done=done, on_error=failed)
        except RuntimeError:                                   # (closing down)
            self._asking.pop(asking, None)

    def _remember(self, folder: str, root: str, inside: str) -> None:
        if len(self._places) > 5000:
            self._places.clear()
        now = time.monotonic()
        self._places[folder] = Place(root, inside, now)
        while inside and os.path.basename(folder) == inside.rpartition("/")[2]:      # the folders between, too
            folder, inside = os.path.dirname(folder), inside.rpartition("/")[0]
            if folder not in self._places:
                self._places[folder] = Place(root, inside, now)

    def keep_up(self, folders: Iterable[str], lazily: bool = False) -> None:
        """``lazily``: another program has the keyboard, so there is less hurry."""
        if not self._enabled():
            return
        now, seen = time.monotonic(), set()
        for folder in folders:
            place = self._places.get(folder)
            repo = self._repos.get(place.root) if place is not None else None
            if repo is None:
                self.look(folder)
            elif place.root not in seen:
                seen.add(place.root)
                wait = PROBLEM_AGAIN if repo.problem else max(AGAIN, repo.took * SHARE) * (5 if lazily else 1)
                if now - repo.asked >= (self._soonest(repo) if repo.stale else wait):
                    self._ask(folder, place.root)

    def forget(self) -> None:
        self._places.clear()
        self._repos.clear()

    def stop(self) -> None:
        """PyExplorer is closing: don't wait for an answer."""
        self._stopped = True
        for proc in list(self._running):
            try:
                proc.kill()
            except OSError:
                pass


def _differs(old: Optional[Repo], new: Optional[Repo]) -> bool:
    if old is None or new is None:
        return old is not new
    return any(getattr(old, name) != getattr(new, name)
               for name in ("branch", "commit", "upstream", "ahead", "behind", "marks", "staged", "deleted", "problem"))
