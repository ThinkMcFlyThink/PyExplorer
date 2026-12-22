# Terminal

Your real shell in a pane at the bottom of the window. F4 opens and closes it.

<p align="center"><img src="images/terminal.png" alt="The terminal below the file list, in the same folder"></p>

- **Your shell:** bash, zsh or fish, and cmd or PowerShell on Windows, with colours and scroll-back. On Windows,
  `pip install pywinpty` makes it a full console. Without it, each line you type runs as a separate command.
- **It follows you:** it changes to the folder you open. Not while a program is running in it, and never into a name
  it can't type safely (see [Security](security.md)).
- **Copy and paste:** Ctrl+Shift+C and Ctrl+Shift+V. Selecting with the mouse stays on the text, also while more comes.
- **Whatever a program sends:** `htop`, `vim`, `less`, `nano` and boxes of `dialog` look as they should, and leave the
  terminal as it was when they end. The wheel scrolls back, and moves the text in `less`, `man` and `vim`.
- **However much a program sends:** it is held back until it is on the screen. So the window never waits for it, and
  Ctrl+C stops it at once.
- **Place:** between the sidebar and the Info panel, or across the whole width (*Settings → Terminal*). Drag its title
  bar to move it to another edge, or out of the window.
- **Colours:** the theme's, or your own for any of them (*Settings → Terminal → Colours*).
- **A terminal of your own:** *Settings → Terminal → External terminal command* chooses the program that *Open
  terminal here* starts (Ctrl+Alt+T).

---

← [Sidebar and drives](drives.md) · [All pages](README.md) · [Info panel](info-panel.md) →
