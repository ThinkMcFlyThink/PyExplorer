"""
Tests for Windows network drives (services/network_drives.py, ui/network_drive_dialog.py).

    python tests/test_network_drives.py

Windows is simulated: FakeWindows answers the calls the way Windows documents them (one folder per
letter, one login per server, "in use" while files are open...). What real Windows does with the
real calls can only be seen there.

1. Reading what someone types; letters; Windows' structures have the size Windows expects.
2. Add, edit (the old drive comes back if the new one fails), remove, connect one that was offline.
3. The drive list: names, and drives that aren't connected.
4. In the interface: the menus, the dialog (errors are said in it, a login is asked for), removing
   a drive that is in use, opening a drive that isn't connected.
"""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-net-")

from explorer.services import devices, network_drives as nd  # noqa: E402
from explorer.services.network_drives import DriveError, NetDrive  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


class FakeWindows:
    """Servers: {server: {"shares": {...}, "logins": {user: password}}}; "" = anyone may come in."""

    def __init__(self) -> None:
        self.servers = {"nas": {"shares": {"media", "backup"}, "logins": {"": "", "ann": "secret"}},
                        "vault": {"shares": {"docs"}, "logins": {"bob": "pw"}}}
        self.drives, self.profile, self.saved = {}, {}, {}       # letter -> (remote, user); remembered; logins
        self.busy, self.off, self.log = set(), set(), []

    def add(self, letter, remote, user, password, remember):
        self.log.append(("add", letter, remote, user, password, remember))
        server, share = remote.strip("\\").split("\\")[:2]
        if letter in self.drives or letter == "C:":
            return 85
        if server not in self.servers or server in self.off:
            return 53
        if share not in self.servers[server]["shares"]:
            return 67
        if remember and letter in self.profile and self.profile[letter][0] != remote:
            return 1202
        if user is None and password is None and server in self.saved:
            user, password = self.saved[server]
        logins = self.servers[server]["logins"]
        if (user or "") not in logins or logins[user or ""] != (password or ""):
            return 1326
        if any(r.strip("\\").split("\\")[0] == server and u != (user or "") for r, u in self.drives.values()):
            return 1219
        self.drives[letter] = (remote, user or "")
        if remember:
            self.profile[letter] = (remote, user or "")
        return 0

    def cancel(self, letter, force):
        self.log.append(("cancel", letter, force))
        if letter in self.busy and not force:
            return 2401
        if letter not in self.drives:
            return 2250
        del self.drives[letter]
        self.profile.pop(letter, None)
        return 0

    def remote(self, letter):
        return self.drives.get(letter, ("",))[0]

    def connected(self):
        return list(self.drives)

    def used(self):
        return ["C:"] + list(self.drives)

    def remembered(self):
        return dict(self.profile)

    def forget(self, letter):
        self.profile.pop(letter, None)

    def save_login(self, server, user, password):
        self.saved[server] = (user, password)
        return True


def fails(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except DriveError as exc:
        return exc
    return None


# ======================================================================
print("what someone types")
for typed in (r"\\nas\media", "//nas/media", r"nas\media", "smb://nas/media/", r' "\\nas\media\" '):
    assert nd.clean_remote(typed) == r"\\nas\media", (typed, nd.clean_remote(typed))
check(nd.clean_remote(r"\\nas\media\films\new") == r"\\nas\media\films\new", "a shared folder in every usual spelling")
problems = []
for typed in ("", r"\\nas", r"Z:\films", r"\\nas\a?b", r"\\nas\..\c$"):
    try:
        nd.clean_remote(typed)
        problems.append(typed)
    except ValueError:
        pass
check(not problems, "...and what can't be one is refused, with words")
check(nd.free_letters(["C:", "Z:\\", "y:"])[:2] == ["X:", "W:"] and "A:" not in nd.free_letters([]),
      "free letters, from the end of the alphabet")
check(ctypes.sizeof(nd.NETRESOURCEW) == (48 if ctypes.sizeof(ctypes.c_void_p) == 8 else 32) and
      ctypes.sizeof(nd.CREDENTIALW) == (80 if ctypes.sizeof(ctypes.c_void_p) == 8 else 52) and
      nd.CREDENTIALW.CredentialBlob.offset == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28),
      "Windows' structures have the size and layout Windows expects")

# ======================================================================
print("add, edit, remove, connect")
win = nd.api = FakeWindows()
Z = nd.add(NetDrive("Z:", r"\\nas\media"))
check(nd.drives() == [Z] and Z.label == "media on nas (Z:)", "a drive with your own login")
bad = fails(nd.add, NetDrive("Y:", r"\\vault\docs", "bob"), "wrong", True)
check(bad.login and "wrong" in str(bad) and not win.saved, "a wrong password: said so, and not saved")
nd.add(NetDrive("Y:", r"\\vault\docs", "bob"), "pw", True)
check(win.saved == {"vault": ("bob", "pw")} and [d.letter for d in nd.drives()] == ["Y:", "Z:"],
      "the right one: connected, and the login kept by Windows")
check("not found" in str(fails(nd.add, NetDrive("X:", r"\\nosuch\x"))) and
      "no folder shared" in str(fails(nd.add, NetDrive("X:", r"\\nas\nothing"))) and
      "already in use" in str(fails(nd.add, NetDrive("Z:", r"\\nas\backup"))), "each failure in plain words")
check("another user name" in str(fails(nd.add, NetDrive("X:", r"\\nas\backup", "ann"), "secret")),
      "Windows allows one login per server: said too")
moved = nd.edit(Z, NetDrive("M:", r"\\nas\backup"))
check([(d.letter, d.remote) for d in nd.drives()] == [("M:", r"\\nas\backup"), ("Y:", r"\\vault\docs")] and
      "Z:" not in win.profile, "edited: another letter and folder; the old one is gone")
moved = nd.edit(moved, NetDrive("M:", r"\\nas\backup", "ann"), "secret", True)
check(win.drives["M:"][1] == "ann", "edited: another login for the same server")
exc = fails(nd.edit, moved, NetDrive("N:", r"\\nas\nothing"))
check(exc and "no folder shared" in str(exc) and win.drives["M:"] == (r"\\nas\backup", "ann") and "N:" not in win.drives,
      "an edit that fails puts the old drive back")
win.off.add("nas")
exc = fails(nd.edit, moved, NetDrive("M:", r"\\nas\media"))
check("as it was could not be connected again" in str(exc), "...or says so, if that fails too")
win.off.clear()
win.drives["M:"] = win.profile["M:"] = (r"\\nas\backup", "ann")
win.busy.add("M:")
check(fails(nd.remove, moved).in_use and "M:" in win.drives, "a drive with open files isn't just torn away")
nd.remove(moved, force=True)
check("M:" not in win.drives and "M:" not in win.profile, "...only when forced")
win.busy.clear()
win.profile["Q:"] = (r"\\nas\media", "")                        # remembered, but its server was off at sign-in
offline = next(d for d in nd.drives() if d.letter == "Q:")
check(not offline.connected and "Q:" not in nd.letters_for() and nd.letters_for(offline)[0] == "Q:",
      "a remembered drive that isn't connected is listed, and its letter isn't offered to others")
plain_add = win.add
win.add = lambda l, r, u, p, remember: 1202 if remember else plain_add(l, r, u, p, remember)
check(nd.connect(offline).reconnect and "Q:" in win.drives and "Q:" in win.profile,
      "connecting it ('already remembered' is no obstacle); Windows still remembers it")
win.add = plain_add
del win.drives["Q:"]
nd.remove(offline)
check("Q:" not in win.profile, "one that isn't connected can be removed as well")

# ======================================================================
print("the drive list")
win.profile["Q:"] = (r"\\nas\media", "")
found = devices.with_network_drives([devices.Device("C:", "C:\\", "drive", "drives"),
                                     devices.Device("Y:", "Y:\\", "network", "network", "SMB")], nd.drives())
check([(d.label, d.path, d.mounted) for d in found] ==
      [("C:", "C:\\", True), ("docs on vault (Y:)", "Y:\\", True), ("media on nas (Q:)", "Q:\\", False)],
      "network drives are named by their folder; those not connected are in the list")
check(found[1].detail == r"\\vault\docs" and found[2].type_label == "Network drive (not connected)", "...and say what they are")

# ======================================================================
print("in the interface")
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

qt = QApplication.instance() or QApplication(sys.argv)
from explorer.app import build_context  # noqa: E402
from explorer.ui import dialogs  # noqa: E402
from explorer.ui.network_drive_dialog import NetworkDriveDialog  # noqa: E402

ctx = build_context(qt)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.main.show()
cmds = ctx.commands
ctx.devices._scan = lambda: devices.with_network_drives(
    [devices.Device("C:", "/", "drive", "drives")] +
    [devices.Device(x, x + "\\", "network", "network", "SMB") for x in win.drives], nd.drives())


def spin(cond=lambda: False, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        qt.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def rescan():
    ctx.devices._check()
    spin(timeout=0.05)


rescan()
check(ctx.actions.qaction("net.map_drive") is not None, "Map network drive… is a command (on Windows)")
labels = [a[0] for a in cmds.drive_actions("Y:\\")]
check(labels == ["Edit network drive…", "Remove network drive…"] and
      [a[0] for a in cmds.drive_actions("Q:\\")][0] == "Connect", f"a network drive's menu: {labels}; Connect if it isn't")
side = [(i.text(0), i.toolTip(0)) for c in range(ctx.main.sidebar.topLevelItemCount())
        for i in [ctx.main.sidebar.topLevelItem(c).child(n) for n in range(ctx.main.sidebar.topLevelItem(c).childCount())]]
check(("media on nas (Q:)", "Q:\\\n\\\\nas\\media\nNot connected - click to connect it") in side, "the sidebar lists it")

visited = []
cmds.new_tab = lambda path=None: visited.append(path)
made = []


def in_dialog(steps):
    """Stand in for exec(): drive the dialog, then report what it came to."""
    def run(self):
        self.show()
        steps(self)
        made.append(self.result_drive)
        return QDialog.DialogCode.Accepted if self.result_drive else QDialog.DialogCode.Rejected
    NetworkDriveDialog.exec = run


def adding(d):
    d.remote.setText(r"\\vault")
    d._go()
    check("Add the name of the folder" in d.message.text(), "the dialog: what is missing is said in it")
    win.saved.clear()
    win.drives.pop("Y:"), win.profile.pop("Y:")
    d.remote.setText("//vault/docs")
    d._go()
    check(spin(lambda: not d._busy) and "wrong" in d.message.text() and d.other_login.isChecked() and d.login.isVisible(),
          f"the server wants a login: the dialog stays open and asks for it ({d.message.text()})")
    d.user.setText("bob")
    d._go()
    check("password for bob" in d.message.text() and not d._busy, "a user name needs its password")
    d.password.setText("pw")
    d._go()
    check(spin(lambda: d.result_drive is not None), "with the login it connects")


in_dialog(adding)
cmds.map_network_drive()
check(made[-1].letter == "Z:" and win.drives["Z:"] == (r"\\vault\docs", "bob") and win.saved["vault"] == ("bob", "pw") and
      visited == ["Z:\\"], "the new drive opens in a tab")
rescan()


def editing(d):
    check(d.letter.currentText() == "Z:" and d.remote.text() == r"\\vault\docs" and d.user.text() == "bob",
          "editing: the dialog holds the drive as it is")
    d.letter.setCurrentText("V:")
    d._go()
    spin(lambda: d.result_drive is not None)


in_dialog(editing)
cmds.edit_network_drive("Z:\\")
check(set(win.drives) == {"V:"}, "another letter (Windows' saved login is used when the password is left empty)")
rescan()

questions = []
dialogs.confirm = lambda parent, title, *a, **k: (questions.append(title), True)[1]
win.busy.add("V:")
cmds.remove_network_drive("V:\\")
check(spin(lambda: not win.drives) and questions == ["Remove network drive", "The drive is in use"],
      f"remove: asks, and asks again when files are open on it {questions}")
win.busy.clear()

visited.clear()
rescan()
cmds.open_location("Q:\\films", new_tab=True)
check(spin(lambda: visited) and visited == ["Q:\\films"] and "Q:" in win.drives,
      "opening a folder on a drive that isn't connected connects it first")
rescan()
check(cmds.offline_drive("Q:\\films") is None, "...and then it counts as connected")
del win.drives["Q:"]
win.off.add("nas")
rescan()
errors = []
dialogs.show_errors = lambda parent, title, lines: errors.append((title, lines[0]))
cmds.open_location("Q:\\", new_tab=True)
check(spin(lambda: errors) and "switched on" in errors[0][1] and len(visited) == 1, f"a server that is off: said why ({errors})")
ctx.runner.shutdown()
print("\nNETWORK DRIVE TESTS PASSED")
