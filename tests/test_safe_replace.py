"""
Tests that copying, moving and renaming never lose what was there before
(services/safe_replace.py, used by services/transfer_engine.py and services/fileops.py).

    python tests/test_safe_replace.py

Everything runs with both ways of copying (the transfer window's engine and the simple one):
1. Replacing a file: cancelled, failing, a full drive, a bad copy - the old version stays, whole,
   and nothing is left beside it. When it works: the new content, date and permissions.
2. Moving a folder onto one of the same name merges them; files in both are asked about.
   (Regression: on the same drive the folder that was there was deleted, without a question.)
3. A file never takes a folder's place, nor the other way round. Links, hard links, a folder
   reached through a link.
4. Servers: one that won't rename over a file, one that fails in between, and a real SFTP server
   (paramiko, on this computer). SMB and FTP servers aren't tested here.
"""
import errno
import os
import socket
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-safe-")

from explorer.core.events import EventBus  # noqa: E402
from explorer.core.tasks import JobManager, TaskRunner, UIDispatcher  # noqa: E402
from explorer.core.transfer_model import TransferLog  # noqa: E402
from explorer.services import fileops as fileops_module  # noqa: E402
from explorer.services.fileops import FileOperations  # noqa: E402
from explorer.services.transfer_engine import TransferEngine  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402
from explorer.vfs.sftp import CredentialsProvider, SFTPFileSystem  # noqa: E402

POSIX = os.name == "posix"
fileops_module.FAST_LOCAL_COPY_LIMIT = 1                    # (so the simple engine copies in pieces, as a server's)


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class Vfs:
    """Local files, or the file system whose prefix a path has."""

    def __init__(self):
        self.local, self.others = LocalFileSystem(), {}

    def resolve(self, path):
        return next((fs for prefix, fs in self.others.items() if path.startswith(prefix)), self.local)


disp = UIDispatcher(lambda ms, fn: None)
runner = TaskRunner(disp)
bus = EventBus()
jobs = JobManager(disp, bus)
vfs = Vfs()
asked, problems, answer = [], [], {"choice": "overwrite"}


def ask(src, dst):
    asked.append(dst.name)
    return answer["choice"], False


engine = TransferEngine(vfs, runner, jobs, TransferLog(None), lambda: {"verify": True, "algorithm": "blake2b"}, ask,
                        lambda folders: None, lambda kind, items: None, lambda ev, t: None)
ops = FileOperations(vfs, runner, jobs, ask, lambda title, errors: problems.extend(errors), lambda folders: None)


class Run:
    """One copy or move with either engine."""

    def __init__(self, which, sources, dest, move):
        asked.clear(), problems.clear()
        self.which, self.result = which, []
        if which == "window":
            self.t = engine.start(sources, dest, move)
        else:
            self.job = ops.transfer(sources, dest, move, on_done=self.result.append)

    def cancel(self):
        engine.cancel(self.t) if self.which == "window" else self.job.token.cancel()

    def wait(self):
        end = time.time() + 20
        while time.time() < end and (self.t.active if self.which == "window" else not self.result):
            disp.pump_once()
            time.sleep(0.002)
        for _ in range(20):
            disp.pump_once()
        if self.which == "window":
            assert not self.t.active
            problems.extend(f.error for f in self.t.files if f.error and f.state in ("failed", "verify_failed"))
            if self.t.state in ("no_space", "error"):
                problems.append(self.t.message)
        return self


def write(path, data=b"x", when=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    if when:
        os.utime(path, (when, when))
    return path


def tree(folder):
    """{relative path: content} - hidden leftovers would show."""
    out = {}
    for r, _ds, fs in os.walk(folder):
        for n in fs:
            p = os.path.join(r, n)
            out[os.path.relpath(p, folder).replace(os.sep, "/")] = open(p, "rb").read()
    return out


def fresh():
    root = tempfile.mkdtemp(prefix="pyx-safe-data-")
    return lambda *a: os.path.join(root, *a)


real_read, real_new = LocalFileSystem.open_read, LocalFileSystem.open_new


class Reader:
    """Reads in small pieces, calling ``each(n)`` before piece n."""

    def __init__(self, fh, each):
        self.fh, self.each, self.n = fh, each, 0

    def read(self, _size=-1):
        self.n += 1
        self.each(self.n)
        return self.fh.read(64 * 1024)

    def close(self):
        self.fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()


def reading(match, each):
    LocalFileSystem.open_read = lambda self, p: Reader(real_read(self, p), each) if match in p else real_read(self, p)


def normal():
    LocalFileSystem.open_read, LocalFileSystem.open_new = real_read, real_new


OLD, NEW = b"the old version", b"N" * 700_000
ENGINES = ("window", "simple")

for which in ENGINES:
    print(f"replacing a file ({'the transfer window' if which == 'window' else 'the simple engine'})")
    for move in (False, True):
        word = "move" if move else "copy"
        real_same = LocalFileSystem.same_volume
        LocalFileSystem.same_volume = lambda self, a, b: False              # (a move between drives: copy, then delete)

        P = fresh()
        write(P("new", "report.txt"), NEW), write(P("there", "report.txt"), OLD)
        run = None

        def halfway(n):
            if n == 5:
                check(tree(P("there"))["report.txt"] == OLD, f"{word}: half-way, the old version is still there, whole")
                run.cancel()
        reading(os.sep + "new" + os.sep, lambda n: (time.sleep(0.01), halfway(n)))
        run = Run(which, [P("new", "report.txt")], P("there"), move)
        run.wait()
        normal()
        check(asked == ["report.txt"] and tree(P("there")) == {"report.txt": OLD} and tree(P("new")) == {"report.txt": NEW},
              f"{word}, cancelled half-way: the old version stays, nothing is left beside it, the original too")

        def lost(n):
            if n == 5:
                raise OSError(errno.EIO, "The server went away")
        reading(os.sep + "new" + os.sep, lost)
        Run(which, [P("new", "report.txt")], P("there"), move).wait()
        normal()
        check(tree(P("there")) == {"report.txt": OLD} and tree(P("new")) == {"report.txt": NEW} and
              any("went away" in p for p in problems), f"{word}, failing half-way: the same, and it says why")

        class Full:
            def __init__(self, fh):
                self.fh, self.n = fh, 0

            def write(self, data):
                self.n += 1
                if self.n == 2 or len(data) > 600_000:
                    raise OSError(errno.ENOSPC, "No space left on device")
                return self.fh.write(data)

            def __getattr__(self, name):
                return getattr(self.fh, name)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                self.fh.close()
        LocalFileSystem.open_new = lambda self, p, private=False: Full(real_new(self, p, private))
        Run(which, [P("new", "report.txt")], P("there"), move).wait()
        normal()
        check(tree(P("there")) == {"report.txt": OLD} and tree(P("new")) == {"report.txt": NEW} and problems,
              f"{word}, the drive fills up: the same")

        write(P("new", "report.txt"), NEW, 1_600_000_000)
        os.chmod(P("new", "report.txt"), 0o640)
        Run(which, [P("new", "report.txt")], P("there"), move).wait()
        st = os.stat(P("there", "report.txt"))
        check(tree(P("there")) == {"report.txt": NEW} and not problems and int(st.st_mtime) == 1_600_000_000 and
              (not POSIX or stat.S_IMODE(st.st_mode) == 0o640) and (tree(P("new")) == {}) == move,
              f"{word}, when it works: the new version, with its date and permissions")
        LocalFileSystem.same_volume = real_same

    if POSIX and os.getuid():
        P = fresh()
        write(P("new", "a.txt"), b"new"), write(P("there", "a.txt"), OLD)
        os.chmod(P("there", "a.txt"), 0o444)
        Run(which, [P("new", "a.txt")], P("there"), False).wait()
        check(tree(P("there")) == {"a.txt": OLD} and any("read-only" in p for p in problems), "a read-only file isn't replaced")

print("the copy is checked before it takes the old one's place")
P = fresh()
write(P("new", "a.bin"), NEW), write(P("there", "a.bin"), OLD)


class BadDrive(Full):
    """It writes something else than it is given."""

    def write(self, data):
        self.n += 1
        return self.fh.write(b"\0" + bytes(data[1:]) if self.n == 1 else data)


LocalFileSystem.open_new = lambda self, p, private=False: BadDrive(real_new(self, p, private))
run = Run("window", [P("new", "a.bin")], P("there"), False).wait()
normal()
check(tree(P("there")) == {"a.bin": OLD} and run.t.files[0].state == "verify_failed" and "was kept" in run.t.files[0].error,
      "a copy that came out different: thrown away, the old version kept")
reading(".part", lambda n: (time.sleep(0.01), run2[0].cancel() if n == 3 else None))
run2 = []
run2.append(Run("window", [P("new", "a.bin")], P("there"), False))
run2[0].wait()
normal()
check(run2[0].t.state == "cancelled" and tree(P("there")) == {"a.bin": OLD}, "cancelled while it is being checked: the same")

# ======================================================================
for which in ENGINES:
    print(f"a folder moved onto one of the same name ({which})")

    def two_folders():
        P = fresh()
        for rel, data in (("a/photos/new.jpg", b"new"), ("a/photos/both.jpg", b"from a"), ("a/photos/trip/one.jpg", b"1"),
                          ("a/photos/only-a/x.jpg", b"x"), ("b/photos/precious.jpg", b"precious"),
                          ("b/photos/both.jpg", b"from b"), ("b/photos/trip/two.jpg", b"2")):
            write(P(*rel.split("/")), data)
        return P
    kept = {"photos/precious.jpg": b"precious", "photos/trip/two.jpg": b"2"}
    moved = {"photos/new.jpg": b"new", "photos/trip/one.jpg": b"1", "photos/only-a/x.jpg": b"x"}

    P, answer["choice"] = two_folders(), "overwrite"
    Run(which, [P("a", "photos")], P("b"), True).wait()
    check(tree(P("b")) == {**kept, **moved, "photos/both.jpg": b"from a"} and asked == ["both.jpg"] and not problems,
          f"merged: everything that was there stays; a file in both is asked about {asked}")
    check(os.listdir(P("a")) == [], "...and the emptied folder is gone from where it was")
    P, answer["choice"] = two_folders(), "skip"
    Run(which, [P("a", "photos")], P("b"), True).wait()
    check(tree(P("b")) == {**kept, **moved, "photos/both.jpg": b"from b"} and tree(P("a")) == {"photos/both.jpg": b"from a"},
          "skip: that file stays in both places")
    P, answer["choice"] = two_folders(), "rename"
    Run(which, [P("a", "photos")], P("b"), True).wait()
    check(tree(P("b")) == {**kept, **moved, "photos/both.jpg": b"from b", "photos/both (2).jpg": b"from a"} and
          os.listdir(P("a")) == [], "keep both: both")
    P, answer["choice"] = two_folders(), "cancel"
    Run(which, [P("a", "photos")], P("b"), True).wait()
    check(len(tree(P("a"))) == 4 and len(tree(P("b"))) == 3, "cancelled at the question: nothing moved")
    answer["choice"] = "overwrite"
    P = two_folders()
    Run(which, [P("a", "photos")], P("b"), False).wait()
    check(tree(P("b")) == {**kept, **moved, "photos/both.jpg": b"from a"} and len(tree(P("a"))) == 4, "copied onto it: merged too")
    P = two_folders()
    os.makedirs(P("c"))
    Run(which, [P("a", "photos")], P("c"), True).wait()
    check(len(tree(P("c"))) == 4 and os.listdir(P("a")) == [] and not asked, "no folder of that name: simply moved")

    print(f"a file and a folder of one name ({which})")
    for move in (False, True):
        P = fresh()
        write(P("a", "notes"), b"a file"), write(P("b", "notes", "inside.txt"), b"precious")
        Run(which, [P("a", "notes")], P("b"), move).wait()
        check(tree(P("b")) == {"notes/inside.txt": b"precious"} and tree(P("a")) == {"notes": b"a file"} and
              any("in the way" in p for p in problems), f"a file never replaces a folder ({'move' if move else 'copy'}): refused")
        P = fresh()
        write(P("a", "notes", "inside.txt"), b"inside"), write(P("b", "notes"), b"a precious file")
        Run(which, [P("a", "notes")], P("b"), move).wait()
        check(tree(P("b")) == {"notes": b"a precious file"} and tree(P("a")) == {"notes/inside.txt": b"inside"} and
              any("in the way" in p for p in problems), "...nor a folder a file")

    if not POSIX:
        continue
    print(f"links ({which})")
    P = fresh()
    write(P("new", "conf"), b"new"), write(P("real", "conf"), OLD), os.makedirs(P("there"))
    os.symlink(P("real", "conf"), P("there", "conf"))
    Run(which, [P("new", "conf")], P("there"), False).wait()
    check(os.path.islink(P("there", "conf")) and tree(P("real")) == {"conf": b"new"},
          "a link there: the file it leads to gets the new version, the link stays")
    for move in (False, True):
        real_same = LocalFileSystem.same_volume
        LocalFileSystem.same_volume = lambda self, a, b: False
        P = fresh()
        write(P("a", "x.txt"), b"the only copy"), os.makedirs(P("b"))
        os.symlink(P("a", "x.txt"), P("b", "x.txt"))
        Run(which, [P("a", "x.txt")], P("b"), move).wait()
        LocalFileSystem.same_volume = real_same
        check(not os.path.islink(P("b", "x.txt")) and tree(P("b")) == {"x.txt": b"the only copy"} and
              os.path.exists(P("a", "x.txt")) != move, "a link to the very file being " + ("moved" if move else "copied") +
              ": the file is never lost")
    P = fresh()
    write(P("a", "x.txt"), b"x"), os.makedirs(P("b"))
    os.link(P("a", "x.txt"), P("b", "x.txt"))
    Run(which, [P("a", "x.txt")], P("b"), True).wait()
    check(tree(P("b")) == {"x.txt": b"x"} and tree(P("a")) == {}, "moved onto a hard link to itself: one name is left")
    P = fresh()
    write(P("a", "photos", "x.jpg"), b"x"), write(P("a", "y.txt"), b"y")
    os.symlink(P("a"), P("same"))
    Run(which, [P("same", "photos"), P("same", "y.txt")], P("a"), True).wait()
    check(tree(P("a")) == {"photos/x.jpg": b"x", "y.txt": b"y"}, "moved to where it already is, through a link: nothing happens")
    P = fresh()
    write(P("target", "t.txt"), b"t"), write(P("b", "album", "precious.txt"), b"p"), os.makedirs(P("a"))
    os.symlink(P("target"), P("a", "album"))
    for move in (False, True):
        Run(which, [P("a", "album")], P("b"), move).wait()
        check(tree(P("b")) == {"album/precious.txt": b"p"} and tree(P("target")) == {"t.txt": b"t"} and
              os.path.islink(P("a", "album")), "a link to a folder never takes a real folder's place")
    P = fresh()
    write(P("one"), b"1"), write(P("b", "link"), b"old"), os.makedirs(P("a"))
    os.symlink(P("one"), P("a", "link"))
    Run(which, [P("a", "link")], P("b"), False).wait()
    check(os.path.islink(P("b", "link")) and sorted(os.listdir(P("b"))) == ["link"], "a link copied over a file: the link, as asked")

# ======================================================================
print("servers that won't rename over a file")


class Strict(LocalFileSystem):
    """A local folder that behaves like such a server."""
    is_local = False
    fail_rename = None

    def replace(self, src, dst):
        raise OSError("Failure")

    def rename(self, src, dst):
        if os.path.lexists(dst):
            raise OSError("Failure: it exists")
        if self.fail_rename and self.fail_rename(src, dst):
            raise OSError("The connection was lost")
        super().rename(src, dst)


strict = Strict()
for which in ENGINES:
    P = fresh()
    vfs.others = {P("server"): strict}
    write(P("new", "a.txt"), b"new"), write(P("server", "in", "a.txt"), OLD), write(P("server", "b", "a.txt"), b"moved")
    Run(which, [P("new", "a.txt")], P("server", "in"), False).wait()
    check(tree(P("server", "in")) == {"a.txt": b"new"} and not problems, f"{which}: the old file steps aside, then goes")
    Run(which, [P("server", "b", "a.txt")], P("server", "in"), True).wait()
    check(tree(P("server", "in")) == {"a.txt": b"moved"} and tree(P("server", "b")) == {} and not problems,
          f"{which}: a move within the server too")
    write(P("server", "in", "a.txt"), OLD)
    strict.fail_rename = lambda src, dst: src.endswith(".part")
    Run(which, [P("new", "a.txt")], P("server", "in"), False).wait()
    strict.fail_rename = None
    check(tree(P("server", "in")) == {"a.txt": OLD} and any("connection was lost" in p for p in problems),
          f"{which}: when the new one can't take its place, the old one comes back")
    strict.fail_rename = lambda src, dst: src.endswith((".part", ".old"))
    Run(which, [P("new", "a.txt")], P("server", "in"), False).wait()
    strict.fail_rename = None
    left = tree(P("server", "in"))
    check(list(left.values()) == [OLD] and next(iter(left)) in "".join(problems),
          f"{which}: ...and if even that fails, it is still there, and the message says under what name")
vfs.others = {}

# ======================================================================
print("a real SFTP server")
try:
    import paramiko
except ImportError:
    paramiko = None
    print("  (skipped: paramiko isn't installed)")
if paramiko is not None:
    class Login(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            return paramiko.AUTH_SUCCESSFUL if (username, password) == ("ann", "secret") else paramiko.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED

        def get_allowed_auths(self, username):
            return "password"

    class Handle(paramiko.SFTPHandle):
        def stat(self):
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))

    class Files(paramiko.SFTPServerInterface):
        posix = True                                      # OpenSSH's "rename over a file"

        @staticmethod
        def _try(fn):
            try:
                return fn()
            except OSError as exc:
                return paramiko.SFTPServer.convert_errno(exc.errno)

        def list_folder(self, path):
            def work():
                out = []
                for n in os.listdir(path):
                    a = paramiko.SFTPAttributes.from_stat(os.lstat(os.path.join(path, n)))
                    a.filename = n
                    out.append(a)
                return out
            return self._try(work)

        def stat(self, path):
            return self._try(lambda: paramiko.SFTPAttributes.from_stat(os.stat(path)))

        def lstat(self, path):
            return self._try(lambda: paramiko.SFTPAttributes.from_stat(os.lstat(path)))

        def open(self, path, flags, attr):
            def work():
                fh = os.fdopen(os.open(path, flags, 0o644), "wb" if flags & os.O_WRONLY else "rb")
                handle = Handle(flags)
                handle.filename, handle.readfile, handle.writefile = path, fh, fh
                return handle
            return self._try(work)

        def _ok(self, fn):
            return self._try(lambda: (fn(), paramiko.SFTP_OK)[1])

        def remove(self, path):
            return self._ok(lambda: os.remove(path))

        def mkdir(self, path, attr):
            return self._ok(lambda: os.mkdir(path))

        def rmdir(self, path):
            return self._ok(lambda: os.rmdir(path))

        def chattr(self, path, attr):
            return self._ok(lambda: paramiko.SFTPServer.set_file_attr(path, attr))

        def rename(self, old, new):
            return paramiko.SFTP_FAILURE if os.path.lexists(new) else self._ok(lambda: os.rename(old, new))

        def posix_rename(self, old, new):
            return self._ok(lambda: os.replace(old, new)) if Files.posix else paramiko.SFTP_OP_UNSUPPORTED

    key = paramiko.RSAKey.generate(2048)
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    transports = []

    def serve():
        while True:
            try:
                sock, _ = listener.accept()
            except OSError:
                return
            transport = paramiko.Transport(sock)
            transport.add_server_key(key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, Files)
            transport.start_server(server=Login())
            transports.append(transport)
    threading.Thread(target=serve, daemon=True).start()

    class Trust(CredentialsProvider):
        def confirm_host_key(self, host, key_type, fingerprint):
            return True
    prefix = f"sftp://ann@127.0.0.1:{port}"
    sftp = SFTPFileSystem(prefix, {"host": "127.0.0.1", "port": port, "user": "ann", "password": "secret"}, Trust())
    vfs.others = {prefix: sftp}
    for Files.posix in (True, False):
        how = "OpenSSH" if Files.posix else "a server without rename-over"
        for which in ENGINES:
            P = fresh()
            write(P("new", "a.bin"), NEW), write(P("srv", "a.bin"), OLD), os.chmod(P("srv", "a.bin"), 0o600)
            run = None
            reading(os.sep + "new" + os.sep, lambda n: (time.sleep(0.01), run.cancel() if n == 5 else None))
            run = Run(which, [P("new", "a.bin")], prefix + P("srv"), False)
            run.wait()
            normal()
            check(tree(P("srv")) == {"a.bin": OLD}, f"{how}, {which}: cancelled half-way, the old version stays")
            Run(which, [P("new", "a.bin")], prefix + P("srv"), False).wait()
            check(tree(P("srv")) == {"a.bin": NEW} and not problems and stat.S_IMODE(os.stat(P("srv", "a.bin")).st_mode) == 0o600,
                  f"{how}, {which}: replaced, with the permissions it had")
            write(P("srv", "a", "photos", "new.jpg"), b"new"), write(P("srv", "b", "photos", "precious.jpg"), b"precious")
            Run(which, [prefix + P("srv", "a", "photos")], prefix + P("srv", "b"), True).wait()
            check(tree(P("srv", "b")) == {"photos/new.jpg": b"new", "photos/precious.jpg": b"precious"} and
                  os.listdir(P("srv", "a")) == [], f"{how}, {which}: folders of one name are merged")
    sftp.close()
    listener.close()
    for transport in transports:
        transport.close()
    vfs.others = {}

# ======================================================================
print("renaming")
P = fresh()
write(P("photo.jpg"), b"small p"), write(P("other.jpg"), b"other")
capitals_matter = not os.path.exists(P("PHOTO.JPG"))
done, failed = [], []


def rename(old, new):
    done.clear(), failed.clear()
    ops.rename(old, new, on_done=done.append, on_error=failed.append)
    end = time.time() + 5
    while time.time() < end and not done and not failed:
        disp.pump_once()
        time.sleep(0.002)


rename(P("photo.jpg"), "Photo.jpg")
check(done and sorted(os.listdir(P())) == ["Photo.jpg", "other.jpg"], "only the capitals: renamed")
if capitals_matter:
    write(P("photo.jpg"), b"another file")
    rename(P("photo.jpg"), "Photo.jpg")
    check(failed and "already exists" in str(failed[0]) and tree(P())["Photo.jpg"] == b"small p" and len(tree(P())) == 3,
          "...but never over another file that differs only in capitals")
rename(P("other.jpg"), "other.jpg")
check(done and not failed, "to the name it has: nothing happens")

runner.shutdown()
print("\nSAFE REPLACE TESTS PASSED")
