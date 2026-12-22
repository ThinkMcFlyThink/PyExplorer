"""
Tests for the pieces every window is made of: labels that shorten their text (ui/elided_label.py), rows of buttons that go
on in a second line (ui/flow.py), and who goes first while threads compute (core/pace.py, ui/goes_first.py).

    python tests/test_labels.py [seed]

(That no window's layout moves is tested in test_fixed_layout.py.)
"""
from __future__ import annotations

import os
import random
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget  # noqa: E402

from explorer.core import pace  # noqa: E402
from explorer.core.tasks import Cancelled, CancelToken  # noqa: E402
from explorer.ui.elided_label import LEFT, MIDDLE, RIGHT, ElidedLabel, PathLabel, WrapLabel, breakable, fit, reserve, split_paths  # noqa: E402
from explorer.ui.flow import Flow  # noqa: E402
from explorer.ui.goes_first import GoesFirst  # noqa: E402

rnd = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 4)
app = QApplication([])
app.setStyle("Fusion")
CSS = ("QWidget { background: #202830; color: #d8dee9; } QLabel#Dim { color: #7a8899; } QLabel:disabled { color: #556677; }"
       "QLabel#Pad { padding: 4px 9px; font-weight: bold; border: 1px solid #445566; }"
       "QPushButton, QToolButton { padding: 4px 11px; border: 1px solid #888; border-radius: 4px; }")


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def settle():
    for _ in range(4):
        app.processEvents()


print("labels look as Qt's own do")
A = Qt.AlignmentFlag
TEXTS = ["", "x", "16 items", "in /home/me/a folder/with files · 4 items", "Now: /srv/data/" + "sub folder/" * 9 + "IMG_0042.JPG",
         "one\ntwo lines, the second one is longer than there is room for in it, as you see", "a\n\nb", "with & ampersand && two", "tab\there",
         "<b>no</b> tags", "naïve café — ½ · €", "漢字のファイル名.txt", "שלום עולם.txt", "a שלום.txt", "“דוח 2024” in /home/me/מסמכים", "1234 שלום"]
compared = 0
for text in TEXTS:
    for name in ("", "Dim", "Pad"):
        for wide, tall in ((30, 19), (170, 52), (640, 60)):
            align = rnd.choice([None, A.AlignCenter, A.AlignRight | A.AlignVCenter, A.AlignLeft | A.AlignTop, A.AlignHCenter | A.AlignBottom])
            css, on, pictures, ours = rnd.choice(["", CSS]), rnd.random() < 0.8, [], None
            for made in (lambda host: ElidedLabel(text, host, name), lambda host: QLabel(ours.shown_text() or " ", host, objectName=name)):
                host = QWidget()
                host.setStyleSheet(css)
                label = made(host)
                if ours is None:
                    ours = label
                label.setTextFormat(Qt.TextFormat.PlainText)
                if align is not None:
                    label.setAlignment(align)
                label.setEnabled(on)
                label.setGeometry(0, 0, wide, tall)
                host.resize(wide, tall)
                host.show()
                app.processEvents()
                pictures.append(host.grab().toImage())
                pictures.append(host)
            compared += 1
            if pictures[0] != pictures[2]:
                check(False, f"{text!r} ({name or 'plain'}, {wide} x {tall}, {align}, {'on' if on else 'off'}, {'styled' if css else 'usual style'})")
check(True, f"{compared} labels: short and long, over several lines, from right to left, with tags in them")

print("what doesn't fit")
long = "in /home/me/pictures/2024/holiday in the mountains/raw/IMG_0042.JPG · 4 items"
label = ElidedLabel(long)
label.resize(260, 20)
label.show()
settle()
check(label.text() == long and label.shown_text().startswith("in …") and label.shown_text().endswith("IMG_0042.JPG · 4 items"),
      f"a path loses its start, the words around it stay: {label.shown_text()}")
check(label.toolTip() == long and label.accessibleName() == long, "all of it is in the tooltip, and for a screen reader")
label.resize(900, 20)
check(label.shown_text() == long and label.toolTip() == "", "room for all: no tooltip")
label.setToolTip("Where it is")
check(label.toolTip() == "Where it is", "a tooltip of its own stays")
label.resize(120, 20)
label.setText("nothing like a path in this, but long all the same")
check("…" in label.shown_text() and label.shown_text().startswith("nothing") and label.shown_text().endswith("same"), "other text is shortened in the middle")
label.set_path("Now: ", "2024/holiday in the mountains/IMG_0042.JPG", " (3 of 5)")
check(label.shown_text().startswith("Now: …") and label.shown_text().endswith("(3 of 5)"), f"a path that doesn't look like one: {label.shown_text()}")
name = PathLabel("holiday in the mountains, all of them, really.txt")
name.resize(120, 20)
name.show()
settle()
check(name.shown_text().startswith("…") and name.shown_text().endswith("really.txt"), "a name on its own loses its start as well")
metrics = label.fontMetrics()
for _ in range(400):
    text = "".join(rnd.choice(["a", "wide ", "/home/me/x y/z.txt", " · ", "12 items", "sftp://host/dir/f", "“", "”"]) for _ in range(rnd.randrange(1, 7)))
    width = rnd.randrange(0, 400)
    for mode in (LEFT, MIDDLE, RIGHT):
        shown = fit(metrics, text, width, mode)
        if metrics.horizontalAdvance(shown) > width + 1 and len(shown) > 1:
            check(False, f"{text!r} in {width} px: {shown!r} is {metrics.horizontalAdvance(shown)} px wide")
check(True, "any mix of words and paths fits in the room it is given")
check(split_paths("from “/a/b c” to C:\\x y → done") == [("from “", False), ("/a/b c", True), ("” to ", False), ("C:\\x y", True), (" → done", False)]
      or [part for part, is_path in split_paths("from /a/b c → to C:\\x y") if is_path] == ["/a/b c", "C:\\x y"], "paths in a sentence are found")
wrapped = WrapLabel("a_very_long_name-without_any_spaces-that_has_to_break_somewhere.txt")
check("\u200b" in QLabel.text(wrapped) and wrapped.text() == "a_very_long_name-without_any_spaces-that_has_to_break_somewhere.txt"
      and breakable("short words stay") == "short words stay", "a long name may break anywhere, but is copied as it is")


class Asked(QObject):
    """How often a window was laid out again."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self.times = 0
        window.installEventFilter(self)

    def eventFilter(self, _obj, event) -> bool:
        self.times += event.type() == QEvent.Type.LayoutRequest
        return False


window = QWidget()
rows = QVBoxLayout(window)
line, below = ElidedLabel("first"), QLabel("below")
rows.addWidget(line)
rows.addWidget(below)
window.resize(300, 100)
window.show()
settle()
asked, place = Asked(window), below.y()
for text in ("", "second", "in /home/me/" + "deep/" * 40 + "x.txt", "<b>x</b>", "last"):
    line.setText(text)
    settle()
check(asked.times == 0 and below.y() == place, "another text: the window isn't laid out again, and what is below stays")
line.setText("one\ntwo\nthree\nfour\nfive")
settle()
check(asked.times > 0 and below.y() > place, "...unless it has another number of lines")
button, twin = QPushButton("Pause"), QPushButton("Resume the whole thing")
reserve(button, "Pause", "Resume the whole thing")
check(button.text() == "Pause" and button.minimumWidth() == twin.sizeHint().width(), "reserve: room for the longest text from the start")

print("rows of buttons")


def by_hand(widgets, room: int, gap: int) -> list:
    """Where they should be: from left to right, in the next line when there is no room left."""
    lines, x = [[]], 0
    for widget in widgets:
        if widget.isHidden():
            continue
        size = widget.sizeHint()
        if x and x + size.width() > room:
            lines.append([])
            x = 0
        lines[-1].append((widget, x, size))
        x += size.width() + gap
    places, y = {}, 0
    for line in lines:
        for widget, x, size in line:
            places[widget] = QRect(x, y, size.width(), size.height())
        y += max((size.height() for _w, _x, size in line), default=0) + gap
    return places


host = QWidget()
host.setStyleSheet(CSS)
column = QVBoxLayout(host)
flow = Flow(host)
buttons = [(QToolButton if n % 3 == 1 else QPushButton)(flow, text=text) for n, text in
           enumerate(["All 12,345", "Changes 320", "New 20", "Overwrite 100", "Delete 8", "Problems", "The same 11,900"])]
flow.fill(buttons)
column.addWidget(flow)
column.addStretch(1)
host.resize(900, 300)
host.show()
settle()
wrong = 0
for step in range(150):
    what = rnd.random()
    if what < 0.6:
        host.resize(rnd.randint(160, 900), 300)
    elif what < 0.8:
        rnd.choice(buttons).setText(rnd.choice(["x", "To go 1", "To go 1,234,567 files", "New"]))
    else:
        rnd.choice(buttons).setVisible(rnd.random() < 0.6)
    settle()
    expected = by_hand(buttons, flow.width(), flow._column.spacing())
    wrong += {b: b.geometry() for b in expected} != expected
check(not wrong, f"150 times another width, text or button: each is where it should be ({wrong} wrong)")
taken = buttons.pop(2)
flow.fill(buttons)
taken.setParent(None)
taken.deleteLater()
app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
for wide in (900, 200, 500):
    host.resize(wide, 300)
    settle()
check(flow.widgets == buttons, "one is taken out and deleted: the rest go on")
hidden = Flow()
hidden.fill([QPushButton("a button", hidden) for _ in range(8)])
hidden.resize(60, 20)
settle()
check(len(hidden._lines) == 1 and hidden.sizeHint().width() > 300, "one that isn't on show asks for the height of one line (its width is of long ago)")

print("who goes first")
check(sys.getswitchinterval() != pace.QUICK and pace.first == 0, "(nothing is going on)")
before = sys.getswitchinterval()
with pace.window_first():
    inside = sys.getswitchinterval()
    with pace.window_first():
        pass
    still = sys.getswitchinterval()
check(abs(inside - pace.QUICK) < 1e-9 and abs(still - pace.QUICK) < 1e-9 and pace.first == 0 and abs(sys.getswitchinterval() - pace.TURN) < 1e-9,
      "a long step of the window: turns are shorter until the outermost is over")
try:
    with pace.window_first():
        raise ValueError
except ValueError:
    pass
check(pace.first == 0, "...also if it fails")
sys.setswitchinterval(before)
token, steps = CancelToken(), []


def works(kind: str) -> None:
    items = pace.by_turns(range(5000)) if kind == "by_turns" else range(5000)
    for n in items:
        if kind == "check" and n % 100 == 0:
            token.check()
        steps.append(n)
        if n % 50 == 0:
            time.sleep(0.0002)


for kind in ("by_turns", "check"):
    steps.clear()
    thread = threading.Thread(target=works, args=(kind,))
    with pace.window_first():
        thread.start()
        time.sleep(0.15)
        waited = len(steps)
    thread.join()
    check(waited < 600 and steps == list(range(5000)), f"{kind}: a thread waits while the window is at it ({waited} steps), and then does it all")
with pace.window_first():
    began = time.monotonic()
    pace.give_way()
    check(time.monotonic() - began < 0.05, "the window's own thread never waits for itself")
token.cancel()
try:
    token.check()
    check(False, "cancelled")
except Cancelled:
    check(True, "a cancelled one stops")


class Window(GoesFirst, QWidget):
    seen = []

    def paintEvent(self, _event) -> None:
        self.seen.append(pace.first)

    def resizeEvent(self, _event) -> None:
        self.seen.append(pace.first)

    def mouseMoveEvent(self, _event) -> None:
        self.seen.append(-pace.first)


window = Window()
window.show()
settle()
Window.seen.clear()                                            # (the first time the system asks for a picture)
window.resize(QSize(333, 222))
settle()
window.update()
settle()
check(Window.seen and all(n > 0 for n in Window.seen) and pace.first == 0, "a window is laid out and drawn before the threads get on")

print("\nALL LABEL TESTS PASSED")
sys.stdout.flush()
os._exit(0)
