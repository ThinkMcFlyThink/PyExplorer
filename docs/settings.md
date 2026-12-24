# Settings, shortcuts and gestures

<p align="center"><img src="images/settings.png" alt="The Settings utility"></p>

*Tools → Settings…* (Ctrl+,, or ⚙ on the toolbar) opens the **Settings tab**: every option
PyExplorer has. The pages are in the list on the left, in alphabetical order, under headings that unfold (a click, or
Enter, ← and → on the keyboard). Which ones you unfolded is remembered.

| Heading | Its pages |
|---|---|
| **Appearance** | Fonts, Icons, [Light and dark](appearance.md#themes), Scroll bars, [Themes](appearance.md#themes) |
| **Files** | [Deleting](trash.md), New names, [Opening and dragging](files.md), Refreshing (noticing what other programs change), Right-click menu, [Tags](tags.md) |
| **Keyboard and mouse** | Clicking and typing, [Gestures](#gestures), [Keyboard](#keyboard-shortcuts) |
| **Network** | One page: files on shares, slow servers, and [saved logins](network.md) |
| **Utilities** | One for each. *Opens in* says whether it starts in a window of its own or as a tab |
| **Views** | All views (which one, hidden files, rows), Columns view, Dates and sizes, Details and Tree, [Git](git.md), Icons view, List view, Sorting and groups, [Thumbnails](views.md#thumbnails) |
| **Window** | [Info panel](info-panel.md), Layout (the menu bar, the status bar, the title, the side panes), Sidebar, [Tabs](panels-and-tabs.md), [Terminal](terminal.md), Toolbar |
| **Advanced** | One page, below all the others: your settings file, the log, and starting over |

- **Changes apply straight away.** There is no OK button: switch a theme, a font, the view
  mode, the date format… and you see it.
- **Find a setting:** type in the search box (e.g. `trash`, `font`, `date`, `ctrl+shift`)
  to see the matching settings from every page, and matching commands on the Keyboard page. The name of a heading
  (`window`) shows everything under it; `utilities` shows where each of them opens.
- **↺** appears next to a setting you changed: click it to put back the default.
- **Keyboard** (F1): every command, grouped like the menus. Double-click a shortcut and press
  the new keys; Backspace leaves it without one. Keys another command used are *moved* (two
  commands sharing keys would both stop working), and the page says so.
- **Advanced:** open the settings folder or `settings.json`, **export** your settings to a file
  (e.g. for another computer), **import** them, or **reset** everything (your sidebar,
  connections, history and tabs are kept).

### Some of what you can set

Everything starts out as most people want it. These are the ones to know about if you don't:

| Page | For example |
|---|---|
| Appearance → Light and dark | One theme for when your system is light and one for when it is dark |
| Files → Deleting | The question before the trash, and the one before deleting for good, each on its own |
| Files → New names | What a new folder and file are called; second copies as `report (2).pdf`, `report_2.pdf` or `report - Copy.pdf`; what *Copy path* gives (plain, in quotes, as `file:///…`) |
| Files → Opening and dragging | Dropped files always copied, or always moved; how far a press has to go before it is a drag; how many files open together |
| Files → Right-click menu | Leave out what you never use, one switch for each of 16 entries. Its shortcut and its place in the menu bar stay |
| Keyboard and mouse → Clicking and typing | Lines for each step of the wheel; Ctrl + wheel without zooming |
| Network | How long to wait for a server that doesn't answer |
| Views → All views | Names to hide as well (`desktop.ini`, `*.bak`, `__pycache__/`); compact or roomy rows; no pop-up details |
| Views → Dates and sizes | Relative, ISO, day first, month first, with am and pm, or a `strftime` pattern of your own; sizes as `1.5 MB`, `1,536 KB` or to the byte |
| Views → Icons, List, Columns, Details and Tree | Icon sizes, lines of a name, space between icons, width of columns, the Tree's indent |
| Views → Thumbnails | From which icon size they show, in the Icons view and in the others; not on network drives; the biggest picture to read |
| Window → Layout | No menu bar (Ctrl+M), the whole path in the title, what the status bar has |
| Window → Tabs | What a tab says, how wide it gets, its close button; a start folder; what closing the last one does |
| Window → Terminal | A size of its own, the cursor, copying by selecting, pasting by right-clicking |
| Utilities → Transfers | What happens to files that are there already, without asking; which files go first |
| Utilities → History | How long, and how much |
| Advanced | A detailed log, when something goes wrong |

## Keyboard shortcuts

All of them can be changed under *Settings → Keyboard and mouse → Keyboard* (F1). The ones used most:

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
| F9 / Alt+P / Ctrl+M | Sidebar / [Info panel](info-panel.md) / menu bar |
| Shift+F5 / Shift+F6 | Copy / move to the other panel |
| Ctrl+D | Duplicate |
| Ctrl+J / Ctrl+H / Ctrl+Shift+J | [Transfers](transfers.md) / [History / Activity](history-and-activity.md) |

<p align="center"><img src="images/shortcuts.png" alt="The Keyboard page of Settings"></p>

## Gestures

*Settings → Keyboard and mouse → Gestures* has optional mouse and typing shortcuts, as found in other file managers.
**Each one is off** until you switch it on:

| Gesture | What it does |
|---|---|
| Double-click empty space | Goes up to the folder above, as in Directory Opus and XYplorer. Double-clicking a file or folder still opens it. |
| Type `cmd` in the address bar | Click the address bar (or Ctrl+L), type `cmd` or `terminal`, press Enter: a terminal window opens in the current folder, as in Windows Explorer. On Windows, `cmd` opens the Command Prompt, and `powershell`, `pwsh` or `wt` open those. Other terminals come from *Settings → Window → Terminal → External terminal command*. |
| Double-click a tab | Closes it, as in Total Commander. Middle-click closes a tab whether this is on or not. |

Each gesture is one small function in `core/gestures.py`. See
[Extending it](development.md#extending-it-recipes).

## Where settings live

`%APPDATA%\PyExplorer` (Windows) · `~/Library/Application Support/PyExplorer` (macOS) · `~/.config/pyexplorer` (Linux).
They are all plain JSON: `settings.json`, `categories.json`, `folder_colors.json`, `pins.json`, `pods.json`, `pods_seen.json`, `tags.json`, `connections.json`, `session.json`, `syncs.json`, `history.json`, `transfers.json`.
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
