"""
Tests for permissions: services/permissions.py (Linux here and now, an SFTP server of our own, Windows with
stand-ins), the Permissions page of the Properties window, and putting them back from the History.

    python tests/test_permissions.py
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
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-perm-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-perm-"))

from explorer.core.tasks import CancelToken  # noqa: E402
from explorer.services import permissions as perm  # noqa: E402
from explorer.services.permissions import Change, WindowsChange  # noqa: E402
from explorer.vfs.local import LocalFileSystem  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def write(path: str, mode: int = 0o644, text: str = "x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, mode)
    return path


def bits(path: str) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def modes(root: str) -> dict:
    out = {"": bits(root)}
    for folder, subs, files in os.walk(root):
        for name in subs + files:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                out[os.path.relpath(path, root)] = bits(path)
    return out


def tree(name: str) -> str:
    root = os.path.join(BASE, name)
    write(os.path.join(root, "letter.txt"), 0o600)
    write(os.path.join(root, "tool.sh"), 0o755)
    write(os.path.join(root, "sub", "deep", "notes.txt"), 0o640)
    write(os.path.join(root, "sub", "run me"), 0o700)
    os.chmod(os.path.join(root, "sub", "deep"), 0o700)
    os.chmod(root, 0o755)
    os.symlink(outside, os.path.join(root, "to elsewhere"))
    return root


fs = LocalFileSystem()
outside = write(os.path.join(BASE, "outside", "keep.txt"), 0o600)

print("reading")
f = write(os.path.join(BASE, "a.txt"), 0o640)
a = perm.read(fs, f)
check((a.mode, a.text, a.owner, a.is_dir, a.yours) == (0o640, "rw-r-----", perm.user_name(os.getuid()), False, True),
      f"a file's bits and owner: {a.text} {a.owner}:{a.group}")
check(perm.read(fs, "/etc").owner == "root" and not perm.read(fs, "/etc").yours, "somebody else's: it can be seen, not changed")
check(perm.user_id(a.owner) == os.getuid() and perm.user_id("0") == 0 and perm.group_id(a.group) == os.getgid(), "names and numbers")
try:
    perm.user_id("nobody-is-called-this")
    check(False, "a name nobody has")
except ValueError as exc:
    check("nobody-is-called-this" in str(exc), "a name nobody has is refused")
if shutil.which("setfacl") and not subprocess.run(["setfacl", "-m", "u:root:rw,g:root:rwx,m::r", f], capture_output=True).returncode:
    check(perm.read(fs, f).rules == ["user root: read", "group root: read"], f"further rules (ACL), as far as they count: {perm.read(fs, f).rules}")
    subprocess.run(["setfacl", "-b", f])
else:
    print("  --  no ACLs on this drive: not tested")

print("changing")
check(perm.new_mode(0o640, False, Change(on=0o004, off=0o200)) == 0o444, "some bits on, some off, the rest stays")
ro, rw = write(os.path.join(BASE, "ro.txt"), 0o444), write(os.path.join(BASE, "rw.sh"), 0o775)
r = perm.carry_out(fs, [ro, rw], Change(on=0o200))
check((bits(ro), bits(rw)) == (0o644, 0o775) and [b[0] for b in r.before] == [ro], "two that differ: only what was asked for changes, where it does")
given = Change(on=0o755, off=0o022, inside=True)
for name, change in (("give", given), ("take", Change(on=0o700, off=0o077, inside=True)),
                     ("open", Change(on=0o555, inside=True)), ("shared", Change(on=0o2770, off=0o007, inside=True))):
    ours, theirs = tree(name), tree(name + "-chmod")
    r = perm.carry_out(fs, [ours], change)
    if r.errors:
        check(False, f"{name}: {r.errors}")
    subprocess.run(["chmod", "-R", perm.symbolic(change), theirs], check=True)
    for root in (ours, theirs):
        subprocess.run(["chmod", "u+rx", root, os.path.join(root, "sub"), os.path.join(root, "sub", "deep")], check=False)
    a, b = modes(ours), modes(theirs)
    if name == "shared":                       # (ours leaves "set group" off the files: it means something else there)
        b = {k: (m & ~0o7000 if os.path.isfile(os.path.join(theirs, k)) else m) for k, m in b.items()}
    if a != b:
        check(False, f"{name}: {[(k, oct(a[k]), oct(b[k])) for k in a if a[k] != b[k]]}")
check(bits(os.path.join(BASE, "give", "letter.txt")) == 0o644 and bits(os.path.join(BASE, "give", "tool.sh")) == 0o755,
      "folders and all in them: as chmod -R does it, with “run” only for what can be run")
check(bits(outside) == 0o600, "a link in a folder is left alone, and what it leads to")
root = tree("close")
before = modes(root)
r = perm.carry_out(fs, [root], Change(off=0o111, inside=True))
for folder in ("", "sub", "sub/deep"):
    os.chmod(os.path.join(root, folder), bits(os.path.join(root, folder)) | 0o100)
check(not r.errors and modes(root) == {k: m & ~0o111 | (0o100 if os.path.isdir(os.path.join(root, k)) else 0) for k, m in before.items()},
      "“open” taken away from folders: it doesn't lock itself out halfway (chmod -R does)")
root = tree("undo")
before = modes(root)
r = perm.carry_out(fs, [root], Change(off=0o777, inside=True))
check(not r.errors and len(r.before) == 7 and bits(root) == 0, "everything taken away: the inside first, else it couldn't be reached")
for path, _is_dir, mode, uid, gid in reversed(r.before):
    perm.put_back(fs, path, mode, uid, gid)
check(modes(root) == before, "put back in the opposite order: as it was")
token = CancelToken()
token.cancel()
r = perm.carry_out(fs, [tree("cancelled")], Change(on=0o777, inside=True), token)
check(not r.before and r.errors, "cancelled: it stops, and says so")
r = perm.carry_out(fs, ["/etc/hostname"], Change(on=0o002))
check(r.refused and not r.before, f"not yours: refused ({r.errors})")

print("as the administrator")
odd = [write(os.path.join(BASE, "odd", n), 0o600) for n in ("-rf", "a b", "it's $HOME `id`; echo", 'quote".txt')]
command = perm.as_admin(odd, Change(on=0o044, gid=os.getgid()))
check(command[0] == "pkexec" and command[1:3] == ["/bin/sh", "-c"], "the system's own question for the password (pkexec)")
check(not any(n in command[3] for n in odd), "the names are arguments, never part of the script")
real_run = subprocess.run
ran = []
perm.subprocess.run = lambda cmd, **kw: ran.append(cmd) or real_run(cmd[1:], **kw)        # (as ourselves, without asking)
perm.run_as_admin(command)
check([bits(p) for p in odd] == [0o644] * 4, "it works, also with odd names")
root = tree("admin")
perm.run_as_admin(perm.as_admin([root], given))
check(modes(root) == modes(os.path.join(BASE, "give")), "...and for all in a folder")
try:
    perm.run_as_admin(perm.as_admin([os.path.join(BASE, "gone")], given))
    check(False, "a failure is reported")
except OSError as exc:
    check("gone" in str(exc), f"a failure is reported: {exc}")
perm.subprocess.run = real_run

print("an SFTP server")
from local_sftp import LocalSftp, paramiko  # noqa: E402

if paramiko is None:
    print("  --  paramiko isn't installed: not tested")
else:
    share = os.path.join(BASE, "share")
    remote_file = write(os.path.join(share, "x.txt"), 0o600)
    write(os.path.join(share, "dir", "y.sh"), 0o700)
    sftp = LocalSftp().fs
    uri = sftp.to_uri(remote_file)
    a = perm.read(sftp, uri)
    check(a.mode == 0o600 and a.uid == os.getuid(), "read over the network")
    r = perm.carry_out(sftp, [uri, sftp.to_uri(os.path.join(share, "dir"))], Change(on=0o055, inside=True))
    check(not r.errors and bits(remote_file) == 0o655 and bits(os.path.join(share, "dir", "y.sh")) == 0o755, f"...and changed, also inside folders {r.errors}")

print("Windows (what it says is made up)")
SDDL = ("O:S-1-5-21-1-2-3-1001G:S-1-5-21-1-2-3-513D:AI(D;;0x116;;;BU)(A;;FA;;;S-1-5-21-1-2-3-1001)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)"
        "(A;OICIID;0x1200a9;;;BU)(A;ID;0x1301bf;;;AU)(A;OICIIOID;SDGXGWGR;;;AU)(OA;;CC;;;WD)S:AI(AU;OICISA;FA;;;WD)")
w = perm.parse_rules(SDDL)
check(w.owner == "S-1-5-21-1-2-3-1001" and w.inherits, "the owner")
check([(r.sid, r.allow, r.level, r.inherited) for r in w.rules] == [
    ("BU", False, "write", False), ("S-1-5-21-1-2-3-1001", True, "full", False), ("SY", True, "full", True), ("BA", True, "full", True),
    ("BU", True, "run", True), ("AU", True, "modify", True), ("AU", True, "modify", True)] and w.rules[-1].only_inside,
    "the rules: who, what, and whether it comes from the folder above")
check(not perm.parse_rules("O:BAD:PAI(A;;FR;;;WD)").inherits and perm.parse_rules("O:BA").rules == [], "a folder that doesn't take over rules; none at all")
check([perm.level_of(m) for m in (0x1F01FF, 0x1301BF, 0x1200A9, 0x120089, 0x120116, 0x12019F, 0x80000000, 0x10000000, 0x1)] ==
      ["full", "modify", "run", "read", "write", "read_write", "read", "full", "other"], "what the numbers stand for")
cmds = perm.windows_commands(["C:\\a b", "C:\\x.txt"], WindowsChange(rules=(("allow", "S-1-5-32-545", "modify"), ("deny", "BG", "write"),
                             ("remove", "S-1-1-0", "")), inherit=False, owner="S-1-5-32-544"), ["C:\\a b"])
check(cmds[:5] == [["icacls", "C:\\a b", "/setowner", "*S-1-5-32-544", "/L", "/Q"], ["icacls", "C:\\a b", "/inheritance:d", "/Q"],
                   ["icacls", "C:\\a b", "/grant:r", "*S-1-5-32-545:(OI)(CI)M", "/Q"], ["icacls", "C:\\a b", "/deny", "BG:(OI)(CI)W", "/Q"],
                   ["icacls", "C:\\a b", "/remove", "*S-1-1-0", "/Q"]] and cmds[7] == ["icacls", "C:\\x.txt", "/grant:r", "*S-1-5-32-545:M", "/Q"],
      "the changes, as icacls wants them: a folder hands its rules on, a file doesn't")


script = perm.admin_script([["icacls", "C:\\x&calc $(whoami) `n %PATH% it's ‘odd’.txt", "/remove", "BU"]])
check("'C:\\x&calc $(whoami) `n %PATH% it''s ‘‘odd’’.txt' '/remove' 'BU';" in script and "icacls.exe'" in script and script.count("\n") == 0,
      "for the administrator: a file's name stays a name, whatever is in it")


class Security:
    """Windows' answers."""
    names = {"S-1-5-21-1-2-3-1001": "PC\\alex", "SY": "SYSTEM", "BA": "Administrators", "BU": "Users", "AU": "Authenticated Users",
             "S-1-5-32-546": "Guests"}

    def describe(self, path): return SDDL                                       # noqa: E704
    def name_of(self, sid): return self.names.get(sid, sid)                     # noqa: E704
    def attributes(self, path): return 0x21 if path.endswith("a.txt") else 0x20   # noqa: E704

    def sid_of(self, name):
        for sid, known in self.names.items():
            if known == name:
                return sid
        raise ValueError(f"There is no user or group called “{name}”")


perm.security = Security()
w = perm.windows_read(f)
check([r.name for r in w.rules] == ["Users", "PC\\alex", "SYSTEM", "Administrators", "Users", "Authenticated Users"] and
      w.owner_name == "PC\\alex" and w.attributes == 0x21, "named as people know them; one line for a rule Windows keeps twice")

# ======================================================================
print("the Properties window")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs, properties  # noqa: E402


def spin(cond=lambda: False, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    app.processEvents()
    return cond()


ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.show()
spin(timeout=0.2)
said = []
dialogs.show_errors = lambda parent, title, errors: said.append(errors)
dialogs.confirm = lambda *a, **k: (said.append(a[1]), True)[1]


def window(*paths):
    entries = [fs.stat(p) for p in paths]
    d = properties.PropertiesDialog(ctx.main, ctx, entries, "permissions")
    d.show()
    check(spin(lambda: d.access.isEnabled()), f"it opens for {len(paths)} item(s), on the Permissions page") if len(paths) > 1 else \
        spin(lambda: d.access.isEnabled())
    return d, d.access


def shut(d):
    d.close()
    spin(timeout=0.02)


doc = write(os.path.join(BASE, "ui", "doc.txt"), 0o644)
d, p = window(doc)
check(p.number.text() == "644" and p.letters.text() == "rw-r--r--" and p.owner.currentText() == perm.user_name(os.getuid()),
      "a file: 644, rw-r--r--, and whose it is")
check(not d.apply_btn.isEnabled() and not p.inside.isVisible(), "nothing to apply yet; no talk of “in the folder”")
QTest.mouseClick(p.boxes[0o004], Qt.MouseButton.LeftButton, pos=QPoint(8, p.boxes[0o004].height() // 2))
check(p.number.text() == "640" and d.apply_btn.isEnabled() and bits(doc) == 0o644, "a box clicked: the number follows; nothing is done before Apply")
QTest.mouseClick(d.apply_btn, Qt.MouseButton.LeftButton)
check(spin(lambda: bits(doc) == 0o640 and p.isEnabled() and not d.apply_btn.isEnabled()), "Apply does it")
check(spin(lambda: ctx.history.records() and ctx.history.records()[0].kind == "access"), "it is in the History")
p.number.setFocus()
p.number.selectAll()
QTest.keyClicks(p.number, "755")
check(p.boxes[0o100].isChecked() and not p.boxes[0o020].isChecked() and p.letters.text() == "rwxr-xr-x", "a number typed: the boxes follow")
QTest.mouseClick(d.apply_btn, Qt.MouseButton.LeftButton)
check(spin(lambda: bits(doc) == 0o755 and p.isEnabled()), "...and it is applied")
p.owner.setEditText("nobody-is-called-this")
QTest.mouseClick(d.apply_btn, Qt.MouseButton.LeftButton)
check(said and "nobody-is-called-this" in said[-1][0] and bits(doc) == 0o755, "an owner that doesn't exist: said, nothing done")
shut(d)
ctx.commands.undo_history([r.id for r in ctx.history.records() if r.kind == "access"])
check(spin(lambda: bits(doc) == 0o644), "undone from the History: as it was before both")

one, two = write(os.path.join(BASE, "ui", "1.sh"), 0o755), write(os.path.join(BASE, "ui", "2.txt"), 0o600)
d, p = window(one, two)
check(p.boxes[0o040].checkState() == Qt.CheckState.PartiallyChecked and p.number.text() == "" and not d.apply_btn.isEnabled(),
      "two that differ: the boxes say “some”, and nothing is changed by looking")
p.boxes[0o020].setCheckState(Qt.CheckState.Checked)
d.apply_btn.click()
check(spin(lambda: (bits(one), bits(two)) == (0o775, 0o620)), "one box ticked: only that bit changes, in both")
shut(d)

folder = tree("ui-folder")
d, p = window(folder)
check(p.inside.isVisible(), "a folder: its content can be done as well")
p.number.setText("")
QTest.keyClicks(p.number, "750")
p.inside.setChecked(True)
d.apply_btn.click()
check(spin(lambda: bits(folder) == 0o750 and not ctx.jobs.running() and p.isEnabled()), "applied to it")
check(modes(folder) == {"": 0o750, "letter.txt": 0o640, "tool.sh": 0o750, "sub": 0o750, "sub/deep": 0o750, "sub/deep/notes.txt": 0o640,
                        "sub/run me": 0o750}, f"...and to all in it, texts staying texts {modes(folder)}")
shut(d)
d, p = window("/etc/hostname")
check("belongs to root" in p.note.text() and p.isEnabled(), "somebody else's file: it says what that means")
asked = []
real = perm.run_as_admin
perm.run_as_admin = lambda command: asked.append(command)
said.clear()
p.boxes[0o002].setChecked(True)
d.apply_btn.click()
check(spin(lambda: asked) and said[0] == "Administrator" and asked[0][-1] == "/etc/hostname" and "o+w" in asked[0],
      "...and after asking, it goes to the administrator")
perm.run_as_admin = real
shut(d)
d = properties.PropertiesDialog(ctx.main, ctx, [fs.stat(doc)])
check(d.tabs.currentIndex() == 0 and d.tabs.count() == 2 and d.general.hash_label is not None, "opened as Properties: the General page first")
d.close()

print("the same window on Windows (simulated)")
properties.IS_WINDOWS = True
real_run = perm.subprocess.run
icacls, attributes = [], []
perm.subprocess.run = lambda cmd, **kw: icacls.append(cmd) or subprocess.CompletedProcess(cmd, 0, b"", b"")
perm.set_attributes = lambda path, on, off: attributes.append((os.path.basename(path), on, off))
d, p = window(f)
check(isinstance(p, properties.WindowsPage) and p.boxes[perm.READ_ONLY].isChecked() and not p.boxes[perm.HIDDEN].isChecked(),
      "attributes instead of bits")
rows = [[p.table.topLevelItem(i).text(c) for c in range(3)] for i in range(p.table.topLevelItemCount())]
check(rows[0] == ["Users", "Not: Write", "here"] and rows[2] == ["SYSTEM", "Full control", "the folder it is in"], f"the rules in words {rows[0]} {rows[2]}")
p.table.setCurrentItem(p.table.topLevelItem(2))
check(not p.remove_btn.isEnabled(), "a rule from the folder above can't be removed here")
p.table.setCurrentItem(p.table.topLevelItem(0))
p.remove_btn.click()
p.who.setEditText("Guests")
p.level.setCurrentIndex(p.level.findData("read"))
p.kind.setCurrentIndex(0)
p.set_btn.click()
p.who.setEditText("No Such Person")
p.set_btn.click()
check("No Such Person" in said[-1][0], "a name Windows doesn't know: said")
p.boxes[perm.HIDDEN].setChecked(True)
p.boxes[perm.READ_ONLY].setChecked(False)
check(d.apply_btn.isEnabled() and not icacls, "collected, not done yet")
d.apply_btn.click()
check(spin(lambda: len(icacls) == 2 and attributes), "Apply: attributes and rules")
check(attributes == [("a.txt", perm.HIDDEN, perm.READ_ONLY)] and [c[1:] for c in icacls] == [
    [f, "/remove", "BU", "/Q"], [f, "/grant:r", "*S-1-5-32-546:R", "/Q"]] and icacls[0][0].endswith("icacls.exe"), f"exactly those {icacls}")
spin(lambda: p.isEnabled())
perm.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 5, b"", f"{f}: Access is denied.".encode())
elevated = []
perm._elevated = lambda script: elevated.append(script)
said.clear()
p.owner.setText("Administrators")
p.touched()
d.apply_btn.click()
check(spin(lambda: elevated) and said[0] == "Administrator" and "'/setowner' 'BA'" in elevated[0], f"refused: Windows is asked for the administrator {elevated}")
perm.subprocess.run = real_run
shut(d)

print("\nPERMISSIONS TESTS PASSED")
ctx.main.close()
sys.stdout.flush()
os._exit(0)
