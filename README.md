<p align="center">
  <img src="docs/images/logo.png" alt="" width="96">
</p>

<h1 align="center">PyExplorer</h1>

<p align="center">
  A fast file manager for Linux, Windows and macOS, with the utilities built in:<br>
  search as you type, verified copying, folder sync, bulk rename, disk usage, duplicates, archives and network places.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776ab" alt="Python 3.9 or newer">
  <img src="https://img.shields.io/badge/Qt-6-41cd52" alt="Qt 6">
  <img src="https://img.shields.io/badge/Linux%20%C2%B7%20Windows%20%C2%B7%20macOS-555" alt="Linux, Windows and macOS">
  <a href="LICENSE.md"><img src="https://img.shields.io/badge/Licence-PolyForm%20Noncommercial-8a63d2" alt="Licence: PolyForm Noncommercial"></a>
</p>

<p align="center">
  <a href="#getting-started">Getting started</a> ·
  <a href="#features">Features</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="docs/development.md">How it is built</a>
</p>

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/overview-light.png">
  <img src="docs/images/overview-dark.png" alt="PyExplorer with two panels, a treemap of disk usage, the Info panel showing a photo, and a terminal">
</picture>

## Why PyExplorer

- **It stays fast.** Folders of 100,000 files open without freezing the window, and a search over millions of files
  answers while you type.
- **It is careful with your files.** Every copy is checked against the original by default. An original is deleted only
  after its copy has been verified, and replacing a file never risks the old one.
- **It brings the tools along.** What usually takes half a dozen separate programs opens here, as a window or a tab.
- **It adapts.** Any layout of panels, 50 themes, and your own shortcuts, toolbar and sidebar.

## Getting started

You need Python 3.9 or newer.

```bash
git clone https://github.com/ThinkMcFlyThink/PyExplorer.git
cd PyExplorer
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

`python main.py ~/Projects` opens an extra tab there. Otherwise your last session comes back.

<details>
<summary><b>What is required, and what is optional</b></summary>

<br>

Only `PySide6` (the interface) is required. The rest is optional: without it, everything else still works.

| Python package | For |
|---|---|
| `smbprotocol` | SMB / Samba / Windows shares |
| `paramiko` | SFTP |
| `keyring` | Remembering logins in the system's keyring |
| `send2trash` (Windows, macOS) | The most reliable trash |
| `pillow` | Camera details of photos in the Info panel |
| `pywinpty` (Windows) | A full terminal |
| `xxhash` (not in `requirements.txt`) | Faster checksums in Duplicates |

| Program | For |
|---|---|
| FFmpeg, or MediaInfo | Details of video and audio |
| 7-Zip | 7z, RAR and ISO archives, passwords, split archives |
| Git | The branch and the changed files |
| poppler-utils | PDFs in the Info panel |

</details>

## Features

### Browsing

| | |
|---|---|
| [**Views**](docs/views.md) | Icons, List, Details, Tree and Columns, with thumbnails of photos, videos, books and music. Type to filter, group by date or type, pin items to the top |
| [**Tabs and panels**](docs/panels-and-tabs.md) | Split the window any way you like. Tabs along the top, down a side or as a list |
| [**Working with files**](docs/files.md) | Drag and drop that says what it will do, a clipboard shared with other file managers, [permissions and owner](docs/permissions.md) |
| [**Trash**](docs/trash.md) | Open it like a folder, and put things back where they were |
| [**Tags**](docs/tags.md) | Coloured names on any file, to find it by. Shared with Dolphin and Finder |
| [**Git**](docs/git.md) | The branch in the address bar, marks on changed files, and a view of only the changes |
| [**Sidebar and drives**](docs/drives.md) | Your own categories, and live lists of drives, network mounts and cloud folders with how full they are |
| [**Info panel**](docs/info-panel.md) | What is inside videos, photos, books, archives, fonts, programs and more |
| [**Terminal**](docs/terminal.md) | Your real shell, following the folder you are in |

### Utilities

| | |
|---|---|
| [**Search**](docs/search.md) | Names as you type from an index, text inside files, filters by size, date and type |
| [**Rename**](docs/rename.md) | Many files at once by rules, with every new name shown first, and undo |
| [**Transfers**](docs/transfers.md) | Verified copying and moving with pause, a speed plot and a log. Quick with many small files |
| [**History and Activity**](docs/history-and-activity.md) | Undo renames, moves, copies and deletes, also from last week. See and cancel what is running |
| [**Disk usage**](docs/disk-usage.md) | What takes up the space: a tree, file types, the largest files and a treemap |
| [**Duplicates**](docs/duplicates.md) | Copies of whole folders, even inexact ones, and duplicate files. *Preview: it finds and plans, but changes nothing yet* |
| [**Sync**](docs/sync.md) | Keep two or more folders the same, with every difference side by side before anything happens |
| [**Archives**](docs/archives.md) | Open zip, 7z, RAR and tar like folders, and drop files into them. Extract with a preview, compress with all the options |
| [**Checksums**](docs/checksums.md) | A list for a whole folder, to verify later that every file is still the same |
| [**Pods**](docs/pods.md) | Folders of links: collect files from anywhere without moving them. One window shows them all, and finds originals that went missing |

### Network and cloud

| | |
|---|---|
| [**Network places**](docs/network.md) | SMB, SFTP, FTP and FTPS. Play a video straight from a server, with nothing to mount first |
| [**Cloud files**](docs/cloud-files.md) | See what is on this device and what is only online, in OneDrive, Dropbox, Google Drive and iCloud |

### Making it yours

| | |
|---|---|
| [**Appearance**](docs/appearance.md) | 50 themes, fonts, icons and a toolbar you can rearrange |
| [**Settings**](docs/settings.md) | Every option with a search box, all shortcuts editable, optional mouse gestures |

## A closer look

<table>
  <tr>
    <td width="50%"><a href="docs/search.md"><img src="docs/images/search.png" alt="Search"></a><br><b>Search</b>: names as you type, with filters</td>
    <td width="50%"><a href="docs/transfers.md"><img src="docs/images/transfers.png" alt="Transfers"></a><br><b>Transfers</b>: every file checked</td>
  </tr>
  <tr>
    <td><a href="docs/disk-usage.md"><img src="docs/images/disk-usage.png" alt="Disk usage"></a><br><b>Disk usage</b>: biggest first, with a treemap</td>
    <td><a href="docs/rename.md"><img src="docs/images/rename.png" alt="Rename"></a><br><b>Rename</b>: every new name shown first</td>
  </tr>
  <tr>
    <td><a href="docs/panels-and-tabs.md"><img src="docs/images/panels.png" alt="Panels"></a><br><b>Panels</b>: any layout</td>
    <td><a href="docs/appearance.md"><img src="docs/images/themes.png" alt="Themes"></a><br><b>Themes</b>: 50, light and dark</td>
  </tr>
</table>

## Status

PyExplorer is developed and tested on Linux. The parts that only exist on Windows and macOS are written and tested with
simulated systems, but not by automatic tests on real ones. [Known limitations](docs/limitations.md) lists what is
missing or untested, and [Security](docs/security.md) describes how hostile files, archives and servers are handled.

## For developers

Every part is a separate, replaceable piece, and the core never touches the interface library.
[How the code is organised](docs/development.md) has the map of the modules, recipes for adding a view, a theme, a
utility or a file system, and the tests.

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE.md). You may use, change and share PyExplorer, also as part of your own
noncommercial projects, as long as you pass on the licence and the line in [NOTICE](NOTICE). Selling it, or any other
commercial use, is not allowed. The licence text is what counts; this is only a summary.
