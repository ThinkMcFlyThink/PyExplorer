"""
Terminal back-ends: something that runs a shell and streams its output.

What the shell and its programs send is made into a screen by terminal_screen.py
(colours, moving the cursor...: top, htop, nano, vim, git log) and painted by
ui/terminal_widget.py. This module only starts the shell and moves bytes in and
out. Three back-ends share one interface:

* PtyBackend (Linux, macOS, BSD): your real shell (bash, zsh, fish...) in a
  pseudo-terminal - exactly like a normal terminal window.
* WinPtyBackend (Windows, needs ``pip install pywinpty``): cmd.exe or
  PowerShell in a real Windows console (ConPTY), so it behaves like
  Windows Terminal.
* SimpleShellBackend (fallback): each line you type runs as a separate
  command; ``cd`` is handled by us. ``line_mode = True`` tells the pane to
  do its own line editing and echo.

Callbacks ``on_output(text)`` and ``on_exit(code)`` are called from a
background READER THREAD - the pane hands them to the UI thread, and tells the
back-end how much of the output is on the screen (``shown``). A program that writes
faster than that is held back: no more than ``AHEAD`` letters are ever on their way.
So Ctrl+C stops it at once, instead of after all it had written by then.

Following the folder you browse (``change_directory``) TYPES a cd command into
the shell. A folder's name is chosen by whoever made it (an archive, a USB
stick, a server), so it must never be able to type anything else:
  * names holding control characters are not followed: the shell's line editor
    acts on those as keys (Ctrl+U wipes the line typed so far, Enter runs it),
    so "x\\x15rm -rf ~ #" would run "rm -rf ~";
  * the name is quoted the way THAT shell reads quotes (bash and zsh, fish,
    PowerShell - which also takes curly quotes as quotes - and cmd.exe, which
    expands %VARIABLES% even inside quotes);
  * nothing is typed while a program runs in the shell (vim, a Python prompt,
    ssh...): it would land in that program. (Linux/macOS: we can tell.)
"""
from __future__ import annotations

import codecs
import os
import queue
import re
import shlex
import signal
import subprocess
import threading
import time
from typing import Callable, Optional

from ..core.platform_info import IS_WINDOWS, NO_WINDOW

# C0 and C1 control characters and DEL (keys to a line editor), and lone surrogates (bytes
# that aren't UTF-8 in a file name: they can't be typed as text at all).
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
POSIX_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ksh93", "mksh", "pdksh", "oksh", "loksh", "ash", "yash",
                "busybox", "rbash"}
POWERSHELL_QUOTES = "'‘’‚‛"          # PowerShell takes all of these as '


def cd_command(shell: str, path: str) -> Optional[str]:
    """The command that makes ``shell`` (its program name: "bash", "fish", "cmd.exe"...)
    change to ``path``, or None if ``path`` can't be typed into it safely."""
    if _CONTROL.search(path):
        return None
    name = os.path.basename(shell).lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if name in ("powershell", "pwsh"):
        quoted = "".join(c * 2 if c in POWERSHELL_QUOTES else c for c in path)
        return f"Set-Location -LiteralPath '{quoted}'"
    if name == "cmd":
        if any(c in path for c in '%!"'):                   # expanded even inside quotes
            return None
        return f'cd /d "{path}"'
    if name == "fish":                                       # fish: \\ and \' are escapes inside '...'
        return "cd '" + path.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if name in ("csh", "tcsh"):
        if "!" in path:                                      # history expansion, even inside quotes
            return None
        return "cd " + shlex.quote(path)
    if name in POSIX_SHELLS:
        return "cd " + shlex.quote(path)
    # A shell we don't know how to quote for (nu, xonsh, elvish...): only names that need no quoting.
    return "cd " + path if shlex.quote(path) == path else None


AHEAD = 64 * 1024          # letters read before the screen has shown them: a blink's worth


class TerminalBackend:
    line_mode = False      # True: the pane collects a whole line before sending
    name = "terminal"

    def __init__(self, on_output: Callable[[str], None], on_exit: Callable[[int], None],
                 shell: str = "") -> None:
        self._on_output = on_output
        self._on_exit = on_exit
        self.shell = shell
        self._ahead = 0                         # letters handed on that aren't on the screen yet
        self._room = threading.Condition()      # (guards it, and what is typed)
        self._closed = False

    def _hand_on(self, text: str) -> None:
        """(The reader's thread.) Hand output on, then wait while there is more on its way than
        the screen takes in at once. The system holds the program back meanwhile."""
        with self._room:
            self._ahead += len(text)
        self._on_output(text)
        with self._room:
            while self._ahead > AHEAD and not self._closed:
                self._room.wait()

    def shown(self, letters: int) -> None:
        """So many letters of the output are on the screen now."""
        with self._room:
            self._ahead = max(0, self._ahead - letters)
            self._room.notify_all()

    def _close(self) -> None:
        with self._room:
            self._closed = True
            self._room.notify_all()

    def start(self, cwd: str, cols: int, rows: int) -> None: ...
    def write(self, data: str) -> None: ...

    def change_directory(self, path: str) -> bool:
        """Make the shell go to ``path``. False if it didn't (a name that can't be typed
        safely, or a program running in the shell)."""
        return False

    def resize(self, cols: int, rows: int) -> None: ...
    def close(self) -> None: ...

    @property
    def alive(self) -> bool:
        return False


# ---------------------------------------------------------------------------
class PtyBackend(TerminalBackend):
    """One thread does all the reading and writing (``_talk``), and neither ever waits for the
    program: what is typed or pasted is kept until the program takes it (a long paste into one
    that reads nothing would stop the window otherwise). It alone closes the terminal: that hangs up on
    the shell, and no other file can have got the same number before the last read."""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self._proc: Optional[subprocess.Popen] = None
        self._master: Optional[int] = None
        self._program_side = ""                 # the terminal's name, as the programs in it have it open
        self._typed = bytearray()               # for the program, as soon as it takes it
        self._wake: Optional[int] = None        # writing to it makes the thread look again

    def start(self, cwd: str, cols: int = 100, rows: int = 24) -> None:
        import fcntl
        import pty
        import termios

        master, slave = pty.openpty()
        shell = self.shell or os.environ.get("SHELL") or "/bin/bash"
        self.name = os.path.basename(shlex.split(shell)[0])
        env = dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor")
        env.pop("VTE_VERSION", None)          # we are not a VTE terminal; avoids odd prompt hooks

        def make_controlling_tty() -> None:     # runs in the child just before the shell starts
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self._master, self._program_side = master, os.ttyname(slave)
        self.resize(cols, rows)
        try:
            self._proc = subprocess.Popen(shlex.split(shell), stdin=slave, stdout=slave, stderr=slave,
                                          cwd=cwd, env=env, preexec_fn=make_controlling_tty, close_fds=True)
        except OSError:
            self._master = None
            os.close(master)
            raise
        finally:
            os.close(slave)
        woken, self._wake = os.pipe()
        for end in (master, woken, self._wake):
            os.set_blocking(end, False)
        threading.Thread(target=self._talk, args=(master, woken), name="px-pty", daemon=True).start()

    def _talk(self, master: int, woken: int) -> None:
        from select import select
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while not self._closed:
            ready, free, _ = select([woken, master] if self._ahead <= AHEAD else [woken],
                                    [master] if self._typed else [], [])
            if woken in ready:
                os.read(woken, 4096)
            if free:
                self._write_on(master)
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    break                               # (everybody who had the terminal open is gone)
                if not data:
                    break
                text = decoder.decode(data)
                with self._room:
                    self._ahead += len(text)
                self._on_output(text)
        with self._room:
            wake, self._master, self._wake = self._wake, None, None
        for end in (master, woken, wake):
            os.close(end)
        code = self._proc.wait()
        if not self._closed:
            self._on_exit(code)

    def _write_on(self, master: int) -> None:
        with self._room:
            data = bytes(self._typed[:4096])
        try:
            done = os.write(master, data)
        except BlockingIOError:
            done = 0
        except OSError:
            done = len(data)
        if not done:
            time.sleep(0.01)                            # (it said there was room, and there wasn't)
        with self._room:
            del self._typed[:done]

    def _look_again(self) -> None:
        """(With ``_room``.) Wake the thread that reads and writes."""
        if self._wake is not None:
            try:
                os.write(self._wake, b".")
            except BlockingIOError:                     # (full of wake-up calls)
                pass

    def shown(self, letters: int) -> None:
        with self._room:
            before, self._ahead = self._ahead, max(0, self._ahead - letters)
            if before > AHEAD >= self._ahead:
                self._look_again()

    def write(self, data: str) -> None:
        with self._room:
            if self._master is None:
                return
            if data == "\x03" and self._typed:
                self._forget_typed()
            self._typed += data.encode("utf-8", "replace")
            self._look_again()

    def _forget_typed(self) -> None:
        """Ctrl+C while the program hasn't taken all of a paste: the rest isn't wanted any more. What
        waits in the system would keep Ctrl+C itself from getting through, and only goes when it
        is told so from the program's side."""
        import termios
        self._typed.clear()
        try:
            end = os.open(self._program_side, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                termios.tcflush(end, termios.TCIFLUSH)
            finally:
                os.close(end)
        except (OSError, termios.error):
            pass

    def at_prompt(self) -> bool:
        """Is the shell itself in the foreground (not vim, a Python prompt, ssh...)? The
        terminal's foreground process group is the shell's own then. True if we can't tell."""
        with self._room:
            if self._master is None or self._proc is None:
                return False
            try:
                return os.tcgetpgrp(self._master) == self._proc.pid    # (setsid: the shell leads its group)
            except OSError:
                return True

    def change_directory(self, path: str) -> bool:
        command = cd_command(self.name, path)
        if command is None or not self.at_prompt():
            return False
        # Ctrl+E Ctrl+U clears anything half-typed. The leading space keeps the
        # command out of bash/zsh history (with the common default settings).
        self.write("\x05\x15 " + command + "\r")
        return True

    def resize(self, cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios
        with self._room:
            if self._master is not None:
                try:
                    fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                except OSError:
                    pass

    def close(self) -> None:
        """Hang up: shells go then (they take no notice of being asked to end), and the programs in them."""
        with self._room:
            self._closed = True
            self._look_again()
        if self.alive:
            self._proc.terminate()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None


# ---------------------------------------------------------------------------
class WinPtyBackend(TerminalBackend):
    """Windows console via pywinpty (ConPTY). Untested outside Windows."""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self._proc = None
        self._typed: queue.SimpleQueue = queue.SimpleQueue()     # for the console; None: that was all

    def _is_powershell(self) -> bool:
        return "powershell" in self.name.lower() or "pwsh" in self.name.lower()

    def start(self, cwd: str, cols: int = 100, rows: int = 24) -> None:
        from winpty import PtyProcess   # only exists on Windows (pip install pywinpty)
        shell = self.shell or os.environ.get("COMSPEC", "cmd.exe")
        self.name = os.path.basename(shell.split()[0])
        self._proc = PtyProcess.spawn(shell, cwd=cwd, dimensions=(rows, cols))
        for work in (self._reader, self._writer):
            threading.Thread(target=work, name="px-winpty", daemon=True).start()

    def _reader(self) -> None:
        while not self._closed:
            try:
                data = self._proc.read(65536)
            except (EOFError, OSError):
                break
            if data:
                self._hand_on(data)
            elif not self._proc.isalive():
                break
        self._typed.put(None)
        if not self._closed:
            self._on_exit(self._proc.exitstatus or 0)

    def _writer(self) -> None:
        """(A thread of its own: the console may take its time with a long paste.)"""
        while (data := self._typed.get()) is not None:
            try:
                self._proc.write(data)
            except (EOFError, OSError):
                pass

    def write(self, data: str) -> None:
        if self._proc is not None:
            self._typed.put(data)

    def change_directory(self, path: str) -> bool:
        command = cd_command("powershell" if self._is_powershell() else self.name, path)
        if command is None:
            return False
        self.write("\x1b " + command + "\r")                 # Esc clears the line in both
        return True

    def resize(self, cols: int, rows: int) -> None:
        if self._proc is not None:
            try:
                self._proc.setwinsize(rows, cols)
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        self._close()
        if self._proc is not None and self._proc.isalive():
            try:
                self._proc.terminate(force=True)
            except Exception:  # noqa: BLE001
                pass

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.isalive()


# ---------------------------------------------------------------------------
class SimpleShellBackend(TerminalBackend):
    line_mode = True

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.cwd = os.path.expanduser("~")
        self._proc: Optional[subprocess.Popen] = None
        self._started = False
        self._encoding = "oem" if IS_WINDOWS else "utf-8"
        try:
            codecs.lookup(self._encoding)
        except LookupError:
            self._encoding = "utf-8"

    @property
    def busy(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _prompt(self) -> None:
        self._on_output(f"\x1b[1m{self.cwd}>\x1b[0m ")

    def start(self, cwd: str, cols: int = 100, rows: int = 24) -> None:
        self.cwd = cwd
        self._started = True
        self.name = self.shell or ("cmd.exe" if IS_WINDOWS else "sh")
        tip = "  (pip install pywinpty for a full terminal)" if IS_WINDOWS else ""
        self._on_output(f"Simple shell: each line runs as its own command.{tip}\r\n")
        self._prompt()

    def write(self, data: str) -> None:
        """Receives a whole line (the pane does the editing)."""
        line = data.strip()
        if self.busy:
            return
        if not line:
            self._prompt()
            return
        lower = line.lower()
        if lower in ("cls", "clear"):
            self._on_output("\x1b[2J\x1b[H")
            self._prompt()
            return
        if lower == "cd" or lower.startswith(("cd ", "cd\\", "cd/", "chdir ")):
            target = line.split(None, 1)[1] if " " in line else os.path.expanduser("~")
            if target.lower().startswith("/d "):
                target = target[3:]
            target = os.path.normpath(os.path.join(self.cwd, os.path.expanduser(target.strip('"'))))
            if os.path.isdir(target):
                self.cwd = target
            else:
                self._on_output(f"No such folder: {target}\r\n")
            self._prompt()
            return
        threading.Thread(target=self._run, args=(line,), name="px-shell", daemon=True).start()

    def _run(self, line: str) -> None:
        kwargs = {"cwd": self.cwd, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                  "stdin": subprocess.DEVNULL}
        if IS_WINDOWS:
            kwargs["creationflags"] = NO_WINDOW
        else:
            kwargs["start_new_session"] = True              # (a group of its own: see interrupt)
        shell_lower = (self.shell or "").lower()
        if "powershell" in shell_lower or "pwsh" in shell_lower:
            args, use_shell = [self.shell, "-NoProfile", "-Command", line], False
        else:
            args, use_shell = line, True
        try:
            self._proc = subprocess.Popen(args, shell=use_shell, **kwargs)
            decoder = codecs.getincrementaldecoder(self._encoding)(errors="replace")
            with self._proc.stdout as output:
                while not self._closed and (chunk := output.read1(4096)):
                    self._hand_on(decoder.decode(chunk).replace("\r\n", "\n").replace("\n", "\r\n"))
            self._proc.wait()
        except OSError as exc:
            self._on_output(f"{exc}\r\n")
        finally:
            self._proc = None
            self._prompt()

    def interrupt(self) -> None:
        """End the command, and the programs it started."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if IS_WINDOWS:
                subprocess.Popen(["taskkill", "/F", "/T", "/PID", str(proc.pid)], creationflags=NO_WINDOW,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
        self._on_output("^C\r\n")

    def change_directory(self, path: str) -> bool:
        self.cwd = path                                     # (nothing is typed: no quoting needed)
        if self._started and not self.busy:
            self._on_output("\r\x1b[K")
            self._prompt()
        return True

    def close(self) -> None:
        self._close()
        self.interrupt()

    @property
    def alive(self) -> bool:
        return self._started


def create_backend(on_output, on_exit, shell: str = "") -> TerminalBackend:
    """The best back-end available on this computer."""
    if IS_WINDOWS:
        try:
            import winpty  # noqa: F401
            return WinPtyBackend(on_output, on_exit, shell)
        except ImportError:
            return SimpleShellBackend(on_output, on_exit, shell)
    try:
        import fcntl  # noqa: F401
        import pty  # noqa: F401
        return PtyBackend(on_output, on_exit, shell)
    except ImportError:
        return SimpleShellBackend(on_output, on_exit, shell)
