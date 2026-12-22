# Settings, shortcuts and gestures

<p align="center"><img src="images/settings.png" alt="The Settings utility"></p>

*Tools → Settings…* (Ctrl+,, or ⚙ on the toolbar) opens the **Settings tab**: every option
PyExplorer has, on sixteen pages: Appearance, Toolbar, Views, Behaviour, Archives, Gestures,
Sidebar, Tags, Terminal, Info panel, Network, Search, Transfers, History, Keyboard and Advanced.

- **Changes apply straight away.** There is no OK button: switch a theme, a font, the view
  mode, the date format… and you see it.
- **Find a setting:** type in the search box (e.g. `trash`, `font`, `date`, `ctrl+shift`)
  to see the matching settings from every page, and matching commands on the Keyboard page.
- **↺** appears next to a setting you changed: click it to put back the default.
- **Keyboard** (F1): every command, grouped like the menus. Double-click a shortcut and press
  the new keys; Backspace leaves it without one. Keys another command used are *moved* (two
  commands sharing keys would both stop working), and the page says so.
- **Advanced:** open the settings folder or `settings.json`, **export** your settings to a file
  (e.g. for another computer), **import** them, or **reset** everything (your sidebar,
  connections, history and tabs are kept).

Among the options: date format (relative, ISO, day-first, month-first,
or your own `strftime` pattern), file size units (1024 like Windows, 1000 like macOS/GNOME/KDE,
or KiB), striped rows on/off, where new tabs open (next to the current one or at the end) and
what they show (the current folder or home), reopening your tabs at start-up (off: start at
home, last time's tabs stay in Ctrl+Shift+T), the folder-watch interval, the maximum number
of search results, and the toolbar and icon styles.

## Keyboard shortcuts

All of them can be changed under *Settings → Keyboard* (F1). The ones used most:

| | |
|---|---|
| Ctrl+T / Ctrl+W / Ctrl+Shift+T | New tab / close it / reopen it |
| Ctrl+L | Type a path |
| Ctrl+I, or just type | Filter the folder |
| Ctrl+F | [Search](search.md) |
| Ctrl+1 … Ctrl+5 | [Views](views.md) |
| F2 / Ctrl+F2 | Rename / [rename many](rename.md) |
| F3 / F6 | Split view / next panel |
| F4 | [Terminal](terminal.md) |
| F9 / Alt+P | Sidebar / [Info panel](info-panel.md) |
| Shift+F5 / Shift+F6 | Copy / move to the other panel |
| Ctrl+D | Duplicate |
| Ctrl+J / Ctrl+H / Ctrl+Shift+J | [Transfers](transfers.md) / [History / Activity](history-and-activity.md) |

<p align="center"><img src="images/shortcuts.png" alt="The Keyboard page of Settings"></p>

## Gestures

*Settings → Gestures* has optional mouse and typing shortcuts, as found in other file managers.
**Each one is off** until you switch it on:

| Gesture | What it does |
|---|---|
| Double-click empty space | Goes up to the folder above, as in Directory Opus and XYplorer. Double-clicking a file or folder still opens it. |
| Type `cmd` in the address bar | Click the address bar (or Ctrl+L), type `cmd` or `terminal`, press Enter: a terminal window opens in the current folder, as in Windows Explorer. On Windows, `cmd` opens the Command Prompt, and `powershell`, `pwsh` or `wt` open those. Other terminals come from *Settings → Terminal → External terminal command*. |
| Double-click a tab | Closes it, as in Total Commander. Middle-click closes a tab whether this is on or not. |

Each gesture is one small function in `core/gestures.py`. See
[Extending it](development.md#extending-it-recipes).

## Where settings live

`%APPDATA%\PyExplorer` (Windows) · `~/Library/Application Support/PyExplorer` (macOS) · `~/.config/pyexplorer` (Linux).
They are all plain JSON: `settings.json`, `categories.json`, `folder_colors.json`, `pins.json`, `pods.json`, `tags.json`, `connections.json`, `session.json`, `syncs.json`, `history.json`, `transfers.json`.
The `transfers` folder there holds the files of each [transfer](transfers.md) in the list, and `sync` what folders had in them after their last [sync](sync.md).
`saved_logins.json` lists which servers have a remembered login (no passwords; those are in
the system keyring, or in `credentials.json` if there is no keyring).
`known_hosts` and `ftps_certificates.json` hold the SFTP servers and FTPS certificates you
chose to trust (delete a line to be asked again).
Search indexes and temporary copies are in your cache folder: `%LOCALAPPDATA%\PyExplorer`,
`~/Library/Caches/PyExplorer` or `~/.cache/pyexplorer`. Copies of opened files are kept for
two days, because some apps read them later.
Set `PYEXPLORER_CONFIG_DIR` to use another folder (e.g. a portable install).
*Settings → Advanced* opens the folder or `settings.json`, and exports / imports your settings.

---

← [Appearance](appearance.md) · [All pages](README.md) · [Security](security.md) →
