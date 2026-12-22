"""
Tests of the terminal (F4): what programs send becomes the right screen (services/terminal_screen.py), however it is
cut; a shell that writes without end is held back and stopped at once, and goes when it is closed (services/terminal.py);
and the pane shows it all without keeping the window waiting (ui/terminal_widget.py, ui/terminal_pane.py).

    python tests/test_terminal.py
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYEXPLORER_CONFIG_DIR"] = tempfile.mkdtemp(prefix="pyx-term-cfg-")
BASE = os.path.realpath(tempfile.mkdtemp(prefix="pyx-term-"))
os.environ["XDG_DATA_HOME"] = os.path.join(BASE, "share")

from explorer.services import terminal as shells  # noqa: E402
from explorer.services.terminal_screen import BLANK, MOST_LOOKS, PLAIN, Look, Screen, look_after  # noqa: E402


def check(cond, message):
    if not cond:
        raise AssertionError(message)
    print("  ok -", message)


def shown(text: str, columns: int = 20, lines: int = 5) -> list:
    """The rows of a screen after ``text``, without the blanks at their ends."""
    screen = Screen(columns, lines)
    screen.feed(text)
    return [row.rstrip() for row in screen.display]


def looks(text: str) -> list:
    screen = Screen(40, 3)
    screen.feed(text)
    return [cell.look for cell in screen.rows[0]]


print("What programs send")
check(shown("one\r\ntwo\r\nthree\rTH\nx") == ["one", "two", "THree", "  x", ""], "lines, and writing over what is there")
check(shown("0123456789" * 3)[:2] == ["0123456789" * 2, "0123456789"], "a long line goes on in the next row")
check(shown("\x1b[?7l" + "0123456789" * 3)[:2] == ["0123456789012345678" + "9", ""], "...unless the program doesn't want that")
check(shown("1\r\n2\r\n3\r\n4\r\n5\r\n6") == ["2", "3", "4", "5", "6"], "at the bottom, everything moves up")
check(shown("\x1b(0lqqk\r\nx\x1b(Bqx\x1b(0x\r\nmqqj")[:3] == ["┌──┐", "│qx│", "└──┘"], "boxes are drawn with lines, not with letters")
check(shown("\x1b)0a\x0eq\x0fq")[0] == "a─q", "...also from the second set of letters")
check(shown("[⚠\ufe0f careful] [a\u200bb]")[0] == "[⚠ careful] [ab]", "marks that aren't seen (after ⚠️) don't cut the line off")
check(shown("x\x01y\x7fz")[0] == "xyz", "nor do control characters nobody knows")
check(shown("Cafe\u0301 a\u0302b")[0] == "Café âb", "an accent goes onto the letter before it")
screen = Screen(10, 3)
screen.feed("日本ab")
check([c.letter for c in screen.rows[0]] == ["日", "", "本", "", "a", "b"] and screen.x == 6, "Chinese and Japanese letters take two cells")
screen.feed("\x1b[2Gx\x1b[3Gy")
check([c.letter for c in screen.rows[0]] == [" ", "x", "y", " ", "a", "b"], "one that is written over in part is gone")
check(shown("123456789日", 10)[:2] == ["123456789", "日"], "one that doesn't fit goes to the next row")
check(shown("abc\x1bEd\x1bMe\x1bDf")[:2] == ["aec", "d f"], "a row down, a row up")
check(shown("a\r\nb\r\nc\r\nd\r\ne\x1b[2;4r\x1b[2S") == ["a", "d", "", "", "e"], "a part of the screen scrolls up")
check(shown("a\r\nb\r\nc\r\nd\r\ne\x1b[2;4r\x1b[T") == ["a", "", "b", "c", "e"], "...and down")
check(shown("a\r\nb\r\nc\r\nd\r\ne\x1b[2;4r\x1b[3;1H\x1b[L") == ["a", "b", "", "c", "e"], "rows are put in")
check(shown("a\r\nb\r\nc\r\nd\r\ne\x1b[2;4r\x1b[2;1H\x1b[M") == ["a", "c", "d", "", "e"], "...and taken out, the others stay")
check(shown("ab=\x1b[9bc")[0] == "ab" + "=" * 10 + "c", "a letter is repeated")
check(shown("abcdef\x1b[3G\x1b[2@XY")[0] == "abXYcdef", "letters are put in")
check(shown("abcdef\x1b[3G\x1b[2P")[0] == "abef", "...taken out")
check(shown("abcdef\x1b[3G\x1b[2X")[0] == "ab  ef", "...or erased")
check(shown("\x1b[4habc\rX\x1b[4lY")[0] == "XYbc", "...or pushed aside")
check([shown(f"abcdef\x1b[3G\x1b[{how}K")[0] for how in "012"] == ["ab", "   def", ""], "a row is erased: its end, its beginning, all of it")
check([shown(f"a\r\nb\r\nc\x1b[2;1H\x1b[{how}J")[:3] for how in "012"] == [["a", "", ""], ["", "", "c"], ["", "", ""]], "...and the screen")
check(shown("a\tb\tc\x1b[Zd")[0] == "a       b       d", "tabs, and back again")
screen = Screen(20, 4)
screen.resize(60, 4)
screen.feed("\t".join("abcdef"))
check(screen.display[0].index("f") == 40, "...also in the columns that came when the terminal grew")
check(shown("\x1b[3g\x1b[5G\x1bH\x1b[10G\x1bH\ra\tb\tc\td")[0] == "a   b    c         d", "...and at places of the program's own")
check(shown("ab\x1b7\x1b[31m\x1b[3;3Hx\x1b8c\x1b[4;4Hy\x1b8d")[:4] == ["abd", "", "  x", "   y"], "the cursor's place is kept, for as often as it is wanted")
check(shown("\x1b[2;4r\x1b[?6h\x1b[1;1Ha\x1b[9;1Hb")[1:4] == ["a", "", "b"], "places counted within the part that scrolls")
answers: list = []
screen = Screen(20, 5)
screen.reply = answers.append
screen.feed("abc\r\nde\x1b[6n\x1b[5n\x1b[c" + "x" * 18 + "\x1b[6n")
check(answers == ["\x1b[2;3R", "\x1b[0n", "\x1b[?6c", "\x1b[2;20R"], "questions are answered: where is the cursor, what are you")
print("Codes that aren't known leave nothing behind")
for name, code in (("vim's keyboard", "\x1b[>4;2m"), ("vim's question", "\x1b[?4m"), ("a soft reset", "\x1b[!p"), ("a question about colours", "\x1b]11;?\x1b\\"),
                   ("a link", "\x1b]8;;http://example.com\x1b\\"), ("a window's title", "\x1b]0;title\x07"), ("one that breaks off at the line's end", "\x1b]0;title"),
                   ("a picture", "\x1bPq#0;2;0;0;0~~@@vv\x1b\\"), ("a message", "\x1b_Ga=T;AAAA\x1b\\"), ("the cursor's shape", "\x1b[5 q"), ("too many numbers", "\x1b[1;2;3;4C\x1b[4D"),
                   ("unknown numbers", "\x1b[7K\x1b[9J"), ("a number without end", "\x1b[" + "9" * 6000 + "C\r"), ("one cut short by another", "\x1b[12\x1b[m"), ("one given up", "\x1b[12\x18"), ("the end of nothing", "\x1b\\")):
    got = shown(code + "\r\nok")
    check(got[:2] == ["", "ok"] and not any(looks(code + "\ra")[0]), f"{name}")
check(shown("a\x1b[2\r\nCb")[:2] == ["a", "  b"], "a line's end within a code counts all the same")
check(shown("\x1b[5bx\x1b[99999999999b\x1b[9999@\x1b[9999S\x1b[9999L\x1b[9999M\x1b[9999Zy")[-1] == "y", "numbers beyond all bounds do no harm")

print("Colours")
check(looks("\x1b[1;31ma\x1b[22;39mb\x1b[94;103mc\x1b[md") == [Look("red", bold=True), PLAIN, Look("brightblue", "brightyellow"), PLAIN], "the sixteen, bold, and back")
check(looks("\x1b[38;5;1ma\x1b[38;5;208mb\x1b[38;5;250mc\x1b[48;2;1;2;255md") == [Look("red"), Look("ff8700"), Look("bcbcbc"), Look("bcbcbc", "0102ff")], "256 of them - the first are the theme's own - and all")
check(look_after(PLAIN, "38:2::255:0:0") == look_after(PLAIN, "38:2:255:0:0") == Look("ff0000") and look_after(PLAIN, "4:3").underline and not
      look_after(Look(underline=True), "4:0").underline, "written with colons")
check(look_after(PLAIN, "58;5;3;3;9;2;7") == Look(faint=True, italic=True, strike=True, reverse=True) and look_after(Look("red", bold=True), "0;4") == Look(underline=True), "slanted, struck, faint, turned round")
check(looks("\x1b[44m\x1b[7mab\x1b[K")[:3] == [Look(bg="blue", reverse=True)] * 2 + [Look(bg="blue")] and len(looks("\x1b[44m\x1b[K")) == 40, "erasing leaves the background, and nothing else")
screen = Screen(20, 4)
screen.feed("\x1b[31mabab\x1b[m \x1b[31mab" + "\r\n" * 5)
row = screen.scrollback[0]
check(row[0] is row[2] is row[5] and row[4] is BLANK, "the same letter in the same look is one object, wherever it stands")
screen.feed("\x1b[mab" + " " * 15 + "\r\n" * 4)
check(len(screen.scrollback[-1]) == 2, "a row that is kept ends with its last letter")
screen.feed("".join(f"\x1b[38;2;{n % 256};{n // 256};9mx" for n in range(10_000)))
check(len(screen._pens) <= MOST_LOOKS, "colours without end aren't all remembered")

print("The second screen, for programs that fill it")
screen = Screen(20, 4)
screen.feed("1\r\n2\r\n3\r\n4\r\n5\x1b[31m$ ")
before = (screen.display, screen.x, screen.y, len(screen.scrollback))
screen.feed("\x1b[?1049h\x1b[H\x1b[mtext" + "\r\nmore" * 9)
check(screen.full_screen and screen.display[-1].startswith("more") and len(screen.scrollback) == before[3], "what they write and scroll isn't kept")
screen.feed("\x1b[?1049l")
check((screen.display, screen.x, screen.y, len(screen.scrollback)) == before and not screen.full_screen, "when they end, all is as it was")
screen.feed("x")
check(screen.rows[3][-1].look == Look("red"), "...the colour too")
screen.feed("\x1b[?1049h")
screen.resize(20, 2)
screen.feed("\x1b[?1049l")
check([r.rstrip() for r in screen.display] == ["4", "5$ x"] and screen.y == 1, "...also in a terminal that is smaller now")

print("Another size")
screen = Screen(20, 6)
screen.feed("1\r\n2\r\n3\r\n4")
screen.resize(20, 4)
check([r.rstrip() for r in screen.display] == ["1", "2", "3", "4"] and not screen.scrollback, "empty rows go first")
screen.resize(20, 2)
check([r.rstrip() for r in screen.display] == ["3", "4"] and ["".join(c.letter for c in r) for r in screen.scrollback] == ["1", "2"] and screen.y == 1, "then those at the top, to the scroll-back")
screen.resize(20, 5)
screen.feed("!")
check([r.rstrip() for r in screen.display] == ["3", "4!", "", "", ""], "the shell goes on where it was")


def session(r: random.Random) -> str:
    """Something a program might send, and much it wouldn't."""
    pieces = []
    for _ in range(r.randint(5, 80)):
        number = lambda: r.choice(["", "0", str(r.randint(1, 9)), str(r.randint(1, 60))])
        pieces.append(r.choice([
            lambda: "".join(r.choices("abc XYZ.─│äж日本😀\u0301\ufe0f\u200d", weights=[9] * 8 + [1] * 10, k=r.randint(1, 40))),
            lambda: "".join(r.choices("words and more words ", k=r.randint(1, 60))),
            lambda: r.choice(["\r\n", "\r\n", "\n", "\r", "\b", "\t", "\x0b", "\x0e", "\x0f", "\x07", "\x00", "\x7f", "\x85"]),
            lambda: f"\x1b[{number()}{r.choice('ABCDEFGIJKLMPSTXZabdefg@`')}",
            lambda: f"\x1b[{number()};{number()}{r.choice('Hfr')}",
            lambda: "\x1b[" + ";".join(r.choice(["", "0", "1", "4", "7", "31", "42", "95", "38;5;7", "48;5;99", "38;2;1;2;3", "4:3", "38"]) for _ in range(r.randint(1, 3))) + "m",
            lambda: "\x1b" + r.choice(["7", "8", "D", "E", "M", "H", "(0", "(B", ")0", "#8", "=", "c" if r.random() < 0.1 else "7"]),
            lambda: r.choice(["\x1b[?7l", "\x1b[?7h", "\x1b[4h", "\x1b[4l", "\x1b[?6h", "\x1b[?6l", "\x1b[?25l", "\x1b[?1049h", "\x1b[?1049l", "\x1b[20h", "\x1b[20l", "\x1b[s", "\x1b[u", "\x1b[!p"]),
            lambda: r.choice(["\x1b]0;title\x07", "\x1b]0;title\x1b\\", "\x1bPq~~\x1b\\", "\x1b]8;;x\x1b\\", "\x1b[3\nC", "\x1b[>1u", "\x1b[1\x18", "\x1b[\x1b[1m", "\x1b]broken\n", "\x1b[=5;ab"]),
        ])())
    return "".join(pieces)


def state(screen: Screen) -> tuple:
    return (screen.rows, list(screen.scrollback), screen.x, screen.y, screen._pen.look, screen.top, screen.bottom, screen.full_screen, screen._saved, screen.pushed)


print("However it is cut")
for number in range(400):
    r = random.Random(number)
    columns, lines, text = r.choice([20, 41, 80]), r.choice([3, 6, 24]), session(r)
    whole, cut, single = (Screen(columns, lines, keep=30) for _ in range(3))
    whole.feed(text)
    at = 0
    while at < len(text):
        many = r.randint(1, 12)
        cut.feed(text[at:at + many])
        at += many
    for letter in text:
        single.feed(letter)
    if not state(whole) == state(cut) == state(single):
        raise AssertionError(f"session {number} depends on how it is cut: {text!r}")
    if not all(len(row) <= columns for row in [*whole.rows, *whole.scrollback]) or len(whole.rows) != lines or not (0 <= whole.x <= columns and 0 <= whole.y < lines):
        raise AssertionError(f"session {number} leaves the screen: {text!r}")
    if any(not cell.letter and (not at or row[at - 1].letter in ("", " ")) for row in whole.rows for at, cell in enumerate(row)):
        raise AssertionError(f"session {number} leaves half a letter: {text!r}")
print("  ok - 400 made-up sessions: at once, in pieces and letter by letter give the same screen, and stay within it")
for number in range(300):
    r = random.Random(number)
    fast, slow = Screen(30, 4), Screen(30, 4)
    for _ in range(12):
        text = "".join(r.choices("abc äж─日本", weights=[8, 8, 8, 4, 2, 2, 2, number % 2, number % 2], k=r.randint(1, 70)))
        move = f"\x1b[{r.randint(1, 4)};{r.randint(1, 30)}H\x1b[3{r.randint(0, 7)}m"
        fast.feed(move)
        slow.feed(move)
        fast._write(text)
        slow._write_each(text)
    if state(fast) != state(slow):
        raise AssertionError(f"in one go and letter by letter differ: {number}")
print("  ok - 300 screens written in one go are those written letter by letter")

if os.name == "posix":
    print("The shell")

    def wait(until, seconds: float = 5.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if until():
                return True
            time.sleep(0.01)
        return bool(until())

    def gone(pid: int) -> bool:
        try:
            with open(f"/proc/{pid}/stat") as fh:
                return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
            return False

    class Shell(shells.PtyBackend):
        """A shell whose output is on the screen as soon as it comes, unless ``slow``."""

        def __init__(self, shell="/bin/sh"):
            self.text, self.codes, self.slow = "", [], False
            super().__init__(self.take, self.codes.append, shell)

        def take(self, text):
            self.text = (self.text + text)[-100_000:]
            if not self.slow:
                self.shown(len(text))

    handles = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else 0
    threads = threading.active_count()
    shell = Shell()
    shell.start(BASE, 100, 24)
    shell.write("echo $((40+2))-answer\r")
    check(wait(lambda: "42-answer" in shell.text), "it does what is typed")
    check(wait(shell.at_prompt), "and is known to be at its prompt")
    shell.slow = True
    shell.write("yes 'a line that comes again and again and again'\r")
    check(wait(lambda: shell._ahead > shells.AHEAD), "a program that writes without end...")
    time.sleep(0.3)
    held = shell._ahead
    time.sleep(0.3)
    check(shell._ahead == held <= shells.AHEAD + 65536 and not shell.at_prompt(), "...is held back while the screen is behind")
    shell.write("\x03echo $((50+3))-stopped\r")
    shell.slow = False
    shell.shown(held)
    check(wait(lambda: "53-stopped" in shell.text), "...and Ctrl+C stops it")
    wait(shell.at_prompt)
    shell.write("sleep 30\r")
    check(wait(lambda: not shell.at_prompt()), "a program that reads nothing...")
    start = time.monotonic()
    shell.write("some words of a long text\n" * 40_000)
    check(time.monotonic() - start < 0.5, "...a paste of a megabyte: nobody waits for it")
    time.sleep(0.2)
    left = len(shell._typed)
    check(left > 900_000, "...what isn't taken is kept")
    shell.write("\x03")
    shell.write("echo $((60+4))-through\r")
    check(wait(lambda: "64-through" in shell.text), "...and Ctrl+C gets through to it all the same")
    pid = shell._proc.pid
    shell.write("exit 7\r")
    check(wait(lambda: shell.codes == [7]) and gone(pid) and not shell.alive, "when it ends, that is told with its code")
    shell.write("nobody hears this")
    shell.resize(80, 24)
    shell.close()
    for _ in range(3):
        shell = Shell()
        shell.start(BASE, 100, 24)
        wait(lambda: shell.text)
        shell.write("sleep 60\r")
        wait(lambda: not shell.at_prompt())
        pid = shell._proc.pid
        shell.close()
        check(wait(lambda: gone(pid)) and shell.codes == [], "closed: it goes, whatever runs in it, and nothing more is told")
    try:
        Shell("/no/such/shell").start(BASE, 80, 24)
        check(False, "a shell that isn't there")
    except OSError:
        check(True, "a shell that isn't there: said at once")
    check(wait(lambda: threading.active_count() == threads) and (not handles or wait(lambda: len(os.listdir("/proc/self/fd")) <= handles)), "no thread and no open file is left of them")
    lines: list = []
    simple = shells.SimpleShellBackend(lambda text: (lines.append(text), slow or simple.shown(len(text))), lambda code: None)
    slow = True
    simple.start(BASE, 80, 24)
    simple.write("yes | cat")
    check(wait(lambda: simple._ahead > shells.AHEAD), "the simple shell (without a terminal) holds back too")
    slow = False
    simple.interrupt()
    simple.shown(simple._ahead)
    check(wait(lambda: not simple.busy and lines[-1].endswith(f"{BASE}>\x1b[0m ")), "...Ctrl+C ends the command with all it started")
    slow = True
    simple.write("yes | cat")
    wait(lambda: simple._ahead > shells.AHEAD)
    simple.close()
    check(wait(lambda: not simple.busy and threading.active_count() == threads), "...and so does closing it")

print("The pane")
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from explorer.app import build_context  # noqa: E402
from explorer.ui import terminal_widget  # noqa: E402

ctx = build_context(app)
ctx.main.restore(None)
ctx.dispatcher.start()
ctx.settings.set("terminal.shell", "/bin/sh")
ctx.main.resize(1200, 800)
ctx.main.show()


def spin(until=None, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is not None and bool(until())


term = terminal_widget.TerminalWidget(ctx)
term.resize(80 * term.cell_w + 20, 12 * term.cell_h + 3)
term.show()
spin(timeout=0.05)
read: list = []
term.on_read = read.append


def text_of(rows) -> list:
    return ["".join(cell.letter for cell in row).rstrip() for row in rows]


def picture() -> QImage:
    image = QImage(term.viewport().size(), QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    term._painted = []
    term._paint(painter)
    painter.end()
    return image


text = "".join(f"line {n} {'word ' * 12}\r\n" for n in range(60_000))
start = time.perf_counter()
term.feed(text)
took = time.perf_counter() - start
check(took < 0.1 and term._waiting, f"four megabytes at once: the window has its turn again after {1000 * took:.0f} ms")
keep = ctx.settings.get("terminal.scrollback")
check(spin(lambda: not term._waiting) and sum(read) == len(text) and text_of(term.screen.rows)[-2].startswith("line 59999"), "...and the rest comes by and by")
check(len(term.screen.scrollback) == keep == term.verticalScrollBar().maximum() == term.verticalScrollBar().value() or spin(lambda: term.verticalScrollBar().value() == keep), "the scroll-back has as many lines as it may")
read.clear()
term.feed(text)
term.clear()
check(sum(read) == len(text) and not term._waiting and not any(term.screen.rows) and not term.screen.scrollback, "cleared: what is still to come of it isn't shown, and counts as read")

for n in range(keep + 50):
    term.screen.feed(f"line {n}\r\n")
term._apply_output()
bar = term.verticalScrollBar()
bar.setValue(bar.maximum() - 100)
seen = text_of([term._line_at(term._first())])
term._sel_start, term._sel_end = (term._first(), 0), (term._first() + 1, 6)
chosen = term.selected_text()
term.feed("more\r\n" * 60)
term._apply_output()
check(text_of([term._line_at(term._first())]) == seen and bar.value() == bar.maximum() - 160, "scrolled back, the same lines stay in view while others come")
check(chosen == term.selected_text() == f"{seen[0]}\nline {seen[0].split()[1][0]}", "...and the same words stay selected")
term.feed("more\r\n" * keep * 2)
spin(lambda: not term._waiting and not term._repaint.isActive())
check(term.selected_text() == "" and bar.value() == 0, "until they are gone")
term._sel_start = term._sel_end = None
term._scroll_to_bottom()

term.clear()
term.feed("plain \x1b[1mbold\x1b[m \x1b[3;32mslanted\x1b[m \x1b[7mround\x1b[m \x1b[2mfaint\x1b[m \x1b[4;9mlines\x1b[m\r\n"
          "│─┐ äöü ñ жук λόγος €\r\n日本語 text \x1b[44m日本\x1b[m ⚠\ufe0f ok\r\nשלום x a\u0302\u0323b")
term.viewport().update()
together = picture()


class OneByOne(dict):
    def __missing__(self, letter):
        return False


letters, term._in_one_go = term._in_one_go, OneByOne()
check(together == picture() and any(letters.values()) and not letters.get("日", False), "letters drawn in one go stand where they stand one by one")
term._in_one_go = letters
term._sel_start, term._sel_end = (term.screen.pushed, 3), (term.screen.pushed + 2, 5)
check(term.selected_text() == "in bold slanted round faint lines\n│─┐ äöü ñ жук λόγος €\n日本語" and picture() != together, "selected across rows")
term._sel_start = term._sel_end = None
term.screen.feed("\x1b[?5h")
check(picture() != together, "a program can turn the screen's colours round")
term.screen.feed("\x1b[?5l")
check(picture() == together, "...and back")
QTest.mouseDClick(term.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(8 * term.cell_w + 1, 3))
check(term.selected_text() == "bold", "a double click takes the word")

sent: list = []
term.on_input = sent.append


def wheel(turn: int) -> None:
    where = QPointF(20, 20)
    term.wheelEvent(QWheelEvent(where, where, QPoint(), QPoint(0, turn), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


term.feed("\r\n" * 60)
term._apply_output()
wheel(120)
check(bar.value() == bar.maximum() - 3 and not sent, "the wheel goes back through the lines")
for _ in range(8):
    wheel(15)
check(bar.value() == bar.maximum() - 6, "...a touchpad's small steps add up")
term._scroll_to_bottom()
term.feed("\x1b[?1049h")
wheel(120)
wheel(-120)
check(sent == ["\x1b[A" * 3, "\x1b[B" * 3], "in a program that fills the screen it moves the text there")
term.feed("\x1b[?1049l")
term.deleteLater()

if os.name == "posix":
    pane = ctx.main.terminal
    ctx.main.set_terminal_visible(True)
    check(spin(lambda: pane.backend is not None and any(pane.term.screen.rows)), "F4: a shell")
    first = pane.backend._proc.pid
    pane.restart()
    check(spin(lambda: gone(first)) and pane.backend is not None, "Restart: the old one goes")
    pane.backend.write("yes\r")
    check(spin(lambda: pane.term.screen.pushed > 20_000, 10), "a program writes without end")
    before = time.monotonic()
    longest = 0.0
    while time.monotonic() < before + 0.6:
        start = time.perf_counter()
        app.processEvents()
        longest = max(longest, time.perf_counter() - start)
    pane.backend.write("\x03")
    pane.backend.write("echo $((70+5))-over\r")
    check(spin(lambda: any("75-over" in row for row in text_of(pane.term.screen.rows)), 3), f"...is stopped at once; the window never waited for more than {1000 * longest:.0f} ms")
    code = "import signal,sys,time\nsignal.signal(signal.SIGTERM, lambda *a: (print('late'), sys.exit(3)))\nprint('one')\nwhile True: time.sleep(0.01)"
    with open(os.path.join(BASE, "ends.py"), "w") as fh:
        fh.write(code)
    ctx.settings.set("terminal.shell", f"{sys.executable} {BASE}/ends.py")
    pane.restart()
    check(spin(lambda: "one" in text_of(pane.term.screen.rows)), "a shell that ends when it is asked to")
    old = pane.backend._proc.pid
    pane.restart()
    spin(lambda: gone(old))
    spin(timeout=0.2)
    check(pane.backend is not None and "one" in text_of(pane.term.screen.rows) and not any("exited" in row or "late" in row for row in text_of(pane.term.screen.rows)), "...its last words aren't taken for the new one's")
    ctx.settings.set("terminal.shell", "/no/such/shell")
    pane.restart()
    check(pane.backend is None and any("Could not start the shell" in row for row in text_of(pane.term.screen.rows)), "one that isn't there: said in the pane")
    pane.shutdown()

print("\nTERMINAL TESTS PASSED")
ctx.main.close()
sys.stdout.flush()
os._exit(0)
