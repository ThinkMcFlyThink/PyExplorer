# How the code is organised

Built around one idea: **every part is a separate, replaceable piece**. Views, file systems, search, file operations,
the terminal and the sidebar each live in their own module and talk to the rest through a small, documented interface.
New features are added by writing a new piece, not by rewriting the rest.

```
main.py                    start here
explorer/
  app.py                   composition root: creates & wires everything (read this second)
  context.py               AppContext: the bag of shared services handed to every widget
  commands.py              every user operation (open, copy, split, zoom...)
  actions.py               action table: id -> label, shortcut, icon, command (become QActions)
  core/                    plain Python, no Qt, unit-testable
    events.py              EventBus (publish/subscribe) + list of event topics
    tasks.py               thread/process pools, cancel tokens, UI-thread dispatcher, jobs
    settings.py            all settings + defaults          storage.py   atomic JSON files
    settings_schema.py     the Settings tab as data: pages -> groups -> settings (kind, help, apply)
    gestures.py            optional gestures (Settings -> Gestures): one decorated function each
    fileinfo.py            FileEntry (one file/folder)      query.py     search/filter language
    search_spec.py         what a search asks for (locations, name, contents, filters)
    rename_rules.py        the Rename tab's rules + conflict checks (pure functions)
    folder_model.py        sorted + filtered list for a tab sorting.py   natural sort keys
    grouping.py            items under headings (View → Group by): one function for each way to group
    tags.py                the tags, and which item has which (tags.json)
    transfer_model.py      transfers + per-file states + the saved transfer log (no I/O)
    file_history.py        the History tab's record of renames/moves/copies/deletes, saved within a budget
    history.py  categories.py  folder_colors.py  connections.py  session.py  clipboard.py
    pins.py                items pinned to the top of their folder (by folder; follows renames)
    pods.py                Pods: folders of links (the list of Pods + the marker file)
    patterns.py            names to leave out, as people write them: *.tmp, logs/, Website/cache
    terminal_colors.py     the terminal's colours: the theme's, with yours on top
    cloud.py               cloud file states (cloud only / on device / pinned) from OS attributes
  vfs/                     "virtual file systems"
    base.py                the FileSystem interface every location implements
    archive.py             archive:///path/x.zip!/inside - a zip, 7z, tar... as a folder
    trash.py  tagged.py    trash:/// and tag:///Work - the trash, and everything that has a tag, as folders
    merged.py              merged://… - a merge of folder copies (Duplicates), browsable before it is done
    local.py  computer.py  sftp.py  ftp.py   registry.py (path -> FileSystem)
    smb.py                 SMB/Samba shares (smb://)     smb_shares.py  lists a server's shares
    automount.py           mounts /etc/fstab network shares when you open them (Linux)
  services/                background work (no Qt)
    metadata/              the Info panel's details: one provider per kind of file (registry.py, base.py,
                           media.py, books.py, documents.py, archives.py, fonts.py, torrent.py, binary.py, text.py);
                           and what thumbnails show: covers, frames, saved previews, audio_covers.py, raw_previews.py
    scanner.py             streaming folder listing     walker.py   reads whole trees, several folders at a time
    lineup.py              several folders side by side, item by item, and which versions are the same
    hashing.py             checksums of files, all in one place; remembered while a file is unchanged
    search.py              runs searches: index -> fast name scan -> filters -> contents
    file_index.py          the compact "Everything-style" index (one big name string + arrays)
    index_manager.py       which indexes exist, building, saving, background refresh, patching
    content_search.py      text inside files (memory-mapped regex; chunked for network files)
    bulk_rename.py         safe batch renaming (swaps, chains, case-only) + undo
    archives.py            zip / tar / 7-Zip: list, read, plan + extract (safely), create
    archive_edit.py        changing one: the new archive is written beside the old, checked, then takes its place
    trash.py               the trash of each system: put in, list, restore, erase
    permissions.py         bits, owner and Windows' rules: reading, changing, as the administrator, putting back
    file_tags.py           tags in the files themselves, as Dolphin and Finder keep them; tagging.py keeps both the same
    checksums.py           lists of checksums (.sha256, .md5, .sfv): made, read and verified
    git.py                 the branch and the changed files, from `git status` - with a repository's own programs off
    disk_usage.py          Disk usage: totals per folder, types, largest files - from a search index
                           (from_index, shared with Search) or its own parallel scan
    duplicates.py          Duplicates: matching folders (votes that climb to parents), duplicate files in
                           three passes, merge plans (carrying them out is switched off: CHANGES_ENABLED)
    sync/                  Sync: model.py (what and how, the saved ones), memory.py (what the folders held after
                           the last sync), compare.py (what differs, and what to do about it), work.py (the plan for
                           the copy engine, and noting down what was done)
    pod_links.py           the links in a Pod (symlinks; junctions / hard links on Windows)
    transfer_engine.py     EVERY copy and move is made here: plan, space check, copy+checksum, verify, continue
                           on errors. start (these into that folder), start_plan (a sync, a merge), copy_to (one item)
    group_copy.py          ...many small files: copied, flushed, checked and named in groups
    disk_kind.py           SSD, spinning disk, stick or network? how many files at once each of them likes
    disk_io.py             flushing files together, reading past the system's memory, renaming without replacing
    unfinished.py          notes where temporary files are, and removes them after a crash or power cut
    block_devices.py       disks plugged in but not mounted (lsblk); mount / unmount / eject (udisksctl)
    drive_usage.py         how full each drive is: statvfs, rclone mounts, `rclone about` for cloud folders
    safe_replace.py        a new version takes an old file's place: beside it first, then in one step
    old_versions.py        where a replaced or removed file goes: the trash, a folder of your choice, nowhere
    fileops.py             new folders, deleting, restoring, and undoing what the History tab lists
    watcher.py             auto-refresh                   terminal.py (shell back-ends), platform_ops.py
    cloud_providers.py     finds OneDrive/Dropbox/... folders; keep-on-device / free-up-space
    devices.py             drives, mounts, phones, cloud storage -> Drives / Network / Cloud
    device_monitor.py      notices them coming and going (kernel mount events + light polling)
    rclone_config.py       what kind of storage an rclone remote is (from rclone.conf)
    remote_open.py         how to hand a network file to an app: path, stream or download
    network_paths.py       real paths for network files (GVFS, fstab, UNC); mounting like Nemo
    stream_server.py       private local streaming address with seeking, for media players
    desktop_apps.py        installed Linux apps (.desktop files), defaults, "Open With"
    credential_store.py    remembered logins: system keyring, or a private file as fallback
  ui/                      Qt
    qt_bridge.py           hands background results to the UI thread
    models/file_model.py   ONE Qt model used by all four views
    views/                 base.py (shared behaviour) + details.py, grids.py, columns.py (Finder-style); registry.py;
                           host.py (what the folder tab and the Search tab do alike);
                           header.py (bold column titles + scroll bar below them, for every list with columns)
    tab.py                 one tab (controller)          panel.py  a tab bar and its tabs
    panel_area.py          the panels: any mix of splits (a tree of splitters), ready-made layouts
    tab_container.py       tab bar (top; down a side, turned or as a list) + "+" and split buttons + pages
    columns.py             every list's columns: drag a header to move, right-click to tick and drag into order,
                           remembered per list (manage_columns); the file views' through views/details.py
    badges.py              pin / cloud / link / Git / tag marks: on the icons, or in the Badges column
    elided_label.py        text that never moves the layout: paths lose their start, and the tooltip has all of it
    place_bar.py           the bar above the files in places with commands of their own (trash, archive, tag, Git)
    git_marks.py           the branch in the address bar, what the marks mean, when git is asked again
    properties.py          Properties: General, and Permissions (Linux / macOS / SFTP, and Windows)
    archive_ops.py         what menus do with archives: browse, extract (here / to / dialog), compress
    extract_dialog.py      the Extract dialog and its preview     archive_mime.py  files from archives for other apps
    compress/              the Compress panel: panel.py, controller.py (the archives made, and the tab)
    breadcrumb.py  sidebar.py  terminal_widget.py  terminal_pane.py  statusbar.py
    main_window.py  menubar.py  context_menu.py  dialogs.py  icons.py
    safe_text.py           file names and tags shown as text, never HTML (labels, tooltips, dialogs)
    icon_cache.py          thumbnails and badged icons kept in memory up to a size in bytes
    toolbar.py             the main toolbar: its layout as data, New/Sort/view-switch/search widgets
    symbols.py             PyExplorer's line icons: one small drawing function per icon
    eject_button.py        the ⏏ button on mounted drives' rows (sidebar, Computer view)
    settings/              the Settings tab: tab.py (pages + search), editors.py (one per kind),
                           keyboard.py, toolbar_page.py, logins.py, terminal_colours.py, tags_page.py (the parts
                           that are more than rows)
    qt_messages.py         Qt's own warnings -> our log; known-harmless ones (desktop portal) hushed
    utility/               utility tabs: base.py (UtilityTab + header), search_tab.py, rename_tab.py, history_tab.py,
                           activity_tab.py, usage_tab.py (Disk usage), checksums_tab.py, window.py (any of them in a window of its own),
                           reading.py (those that read folders first: start page, progress, cancel), hosted.py (one
                           panel for the whole app, in a window or a tab: Transfers, Compress) + the registry of them all
    duplicates/            the Duplicates utility: tab.py, folders_page.py, files_page.py, merge_page.py (cards,
                           table, treemap, the panel for one file), common.py (the theme's colours for it)
    sync/                  the Sync utility: tab.py, sides.py (the panes, lined up), review.py (before it starts),
                           saved.py, look.py (colours and words). It covers the panels: utility/window.py, UtilityCover
    segments.py            a row of buttons of which one is on        flow_layout.py  ...in two rows, if need be
    treemap.py             the treemap: layout, drawing, hover and clicks, for Disk usage and Duplicates
    transfers/             the transfer window: panel.py, files_model.py, speed_plot.py, controller.py (when it shows
                           itself; progress in the taskbar; the tab)
    taskbar.py             taskbar / dock progress (Windows, Unity launcher API, XApp)
    theme.py               applies a theme + the chosen fonts: Qt palette + style sheet for the window chrome
    font_picker.py         drop-down of installed fonts (all, or monospace only), each shown in its own face
    themes.py              the 50 colour themes as data, + contrast rules (no Qt)
    thumbnails/            a picture of what is in each file: provider.py (made once, in the background), makers.py
                           (one per kind), pictures.py (Qt, then Pillow), disk_cache.py (shared with other apps)
    system_clipboard.py
    info_panel.py          the Info panel (Alt+P): draws what services/metadata finds; info_providers.py adds images + PDF
tests/                     python tests/test_core.py · python tests/test_gui.py
```

**The rules that keep it modular**
1. `core/`, `vfs/` and `services/` never import Qt. They could drive a different UI.
2. Widgets don't call each other. They get an `AppContext` and either call
   `ctx.commands.something()` or react to events on `ctx.bus`.
3. Only the UI thread touches widgets. Background code hands results back
   through `ctx.dispatcher.post(...)` (see `ui/qt_bridge.py`).
4. Every file access goes through `ctx.vfs.resolve(path)`, so local
   disks and servers are interchangeable.
5. Views never load files. The tab gives them a finished list through the shared
   `FileModel`, which is why view modes can be swapped instantly.

**The layout never moves by itself.** Text that changes while you look at it (the file being copied, a path, a count)
is shown with `ElidedLabel` or `PathLabel` from `ui/elided_label.py`, never with a plain `QLabel`, which would widen its
row. Buttons whose text changes get room for the longest one with `reserve(...)`. `tests/test_fixed_layout.py` opens
every window with short and with very long paths and checks that nothing moves.

**How a double-click becomes a folder listing:** view → `tab.on_view_activate`
→ `tab.navigate` → `ctx.scanner.scan` (a worker thread streams batches) →
`tab._on_batch` → `FolderModel.add` (sort + filter) → `FileModel.set_entries` → the
Qt view draws only the visible rows.

**How drawing stays fast:** the file views paint all their visible items in one pass
(`ViewBehaviour.paint_items`, `DetailsView._paint_rows`) with `FileDelegate.draw_cell`,
instead of Qt calling the delegate once per cell: icons are kept as pixmaps, shortened and
wrapped names as `QStaticText`, and the cell layout is asked of Qt's style once per cell size.
The picture is pixel-for-pixel what Qt's own drawing gives (`tests/test_gui.py` compares the
two in every view mode). Qt draws instead for the "system" theme, the drives view and during a
drag. No style-sheet background, border or margin may go on the item views themselves: that
stops Qt from scrolling by moving pixels (`tests/test_themes.py` checks). The drag box and
the terminal repaint only what changed.

## Extending it: recipes

| You want… | Do this |
|---|---|
| A new view mode | Subclass one in `ui/views/` (or combine `ViewBehaviour` with any Qt item view) and add it to `VIEW_TYPES` in `ui/views/registry.py`. It appears in the toolbar's view switch, the menus and Settings, and gets a Ctrl+<number> shortcut automatically. |
| A new location type (WebDAV, S3, zip…) | Implement `vfs/base.FileSystem` and call `ctx.vfs.register_scheme("webdav", YourClass)`. Copy/paste, search and the views work with it automatically. |
| A place with buttons of its own (like the trash) | Return a `Place` with its `PlaceButton`s from `place_for` in `ui/place_bar.py`. The bar above the files shows it. |
| A new way to group | One function in `core/grouping.py` that gives an item a (place, title), and a line in `GROUPS`. It appears in the menus, the toolbar and Settings. |
| A new badge | A `Badge` in `badges_for` in `ui/badges.py` for the column, and a `with_..._badge` in `ui/icons.py` for the icons. |
| A new command + shortcut | Add a method to `commands.py`, then one `reg.add(...)` line in `actions.register_all` (with a line icon). Add the id to `ui/menubar.py` to show it in a menu. It can be put on the toolbar and given other keys in Settings automatically. |
| A new setting | Add it to `DEFAULTS` in `core/settings.py`, plus one `Setting(...)` line in `core/settings_schema.py` to show it in the Settings tab (pick its `kind`; name an `apply` command if it must take effect at once). `tests/test_settings.py` checks that every setting is listed. |
| A new gesture | One function decorated with `@gesture(id, trigger, group, label, help)` in `core/gestures.py`. It gets the trigger's details and returns True when it handled the event. Its switch on the Settings page and its default (off) come from that list. The triggers are a double-click on empty space in a view, Enter in the address bar, and a double-click on a tab. A new trigger is one `gestures.run(ctx, TRIGGER, ...)` call where the interface sees the event. `tests/test_gestures.py` tests each gesture switched off and on. |
| A new archive format | Add a reader to `services/archives.py` (`_index_*` and a branch in `open_member` / extraction) and its extensions to `kind_of`. Browsing, copying out, Extract and the preview work from that. `tests/test_archives.py` round-trips every format. |
| A new panel layout | One line in `LAYOUTS` in `ui/panel_area.py` (a tree of "h"/"v" splits and "P" panels) and a `layout-<name>` icon in `ui/symbols.py`. It appears in *View → Panels* and the split button's menu. |
| A list with columns (in a utility, a dialog...) | Once it has its columns (`setHeaderLabels` / `setModel`), call `manage_columns(view, ctx, "<name>", fixed=1, widths={...}, stretch=...)` from `ui/columns.py`. Its headers can then be dragged and right-clicked like the file views', with bold titles, and it remembers its columns. `tests/test_chrome.py` checks that every list with a header has this. |
| A new icon | One small function decorated with `@shape("name")` in `ui/symbols.py`, drawn on a 16 × 16 grid; then `ctx.icons.symbol("name")` anywhere. |
| A new toolbar widget | A factory in `WIDGETS` in `ui/toolbar.py` (like the search box); it appears in *Settings → Toolbar*. |
| A new Settings page | A `Page(...)` in `core/settings_schema.py`; for more than rows of settings, a widget in `ui/settings/` named by the page's `custom` (see `tab.py`). |
| Info for a new kind of file | Subclass `InfoProvider` in `services/metadata/base.py`: set `exts`, write `extract(src)` returning an `Info` of `Section`s (and optionally a preview: image bytes, a path, or a function run later). Add it to the list in `services/metadata/registry.py`. It runs in a worker thread and the panel draws whatever it returns. |
| A new kind of thumbnail | A `Kind` in `core/thumbnail_kinds.py` (its switch in Settings) and a `Maker` in `ui/thumbnails/makers.py`: its extensions and `make(path, pixels, token)`, which returns the picture (bytes, a path or a QImage) or None. It is then made in the background, kept on disk and shown in every view. A new format of an existing kind is one more extension in its maker. |
| A new theme | Add a spec (about a dozen colours) to `SPECS` in `ui/themes.py`. `tests/test_themes.py` checks its contrast. |
| A new utility tab | Subclass `ui/utility/base.UtilityTab` (build the widgets, `get_state`/`restore`) and add it to `_REGISTRY` in `ui/utility/__init__.py`. The tab bar, styling, session and Ctrl+Shift+T then work for it. One that reads folders before it has something to show: `ui/utility/reading.ReadingTab`. |
| Something that copies, renames and deletes many files | Work out a `Plan` and give it to `ctx.transfers.start_plan(...)` (`services/transfer_engine.py`). It is then checked, listed, paused and cancelled like any other transfer, deletes last and only if all went well, and replaces nothing that changed since you looked. |
| A new rename rule | Add fields to `RenameRules` and a step to `new_name` in `core/rename_rules.py`, then a card in `ui/utility/rename_tab.py`. |
| Multi-layer tabs | Only `ui/panel.py` changes. Tabs are self-contained widgets that serialise themselves with `get_state()`, so the session format keeps working. |
| React to something (e.g. "folder opened") | `ctx.bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, your_function)`. |

## Testing

Each suite is a program of its own and needs no screen:

```bash
python tests/test_core.py          # non-GUI parts
python tests/test_cloud.py         # cloud-file states, with simulated OneDrive attributes
python tests/test_mounts.py        # Linux mount detection, with fake /proc/mounts, fstab, GVFS
python tests/test_smb.py           # SMB against a real server (see the top of the file)
python tests/test_open_remote.py   # streaming, mounting, Open With; plays a video in mpv if installed
python tests/test_saved_logins.py  # remembered logins (keyring + fallback file, migration, SMB)
python tests/test_open_with.py     # "Open with…": the list, the filter, the cache; Windows registry and .lnk files (simulated)
python tests/test_network_drives.py # Windows network drives: add, edit, remove, connect (Windows simulated)
python tests/test_devices.py       # live drives/mounts/cloud; does real rclone + disk-image mounts
python tests/test_themes.py        # contrast rules for every theme, no Qt warnings, readable desktop icons, tab dragging; fonts
python tests/test_settings.py      # Settings tab (every setting listed, search, apply, ↺), toolbar, icons, formats
python tests/test_gestures.py      # each gesture off (nothing happens) and on, in every view mode
python tests/test_archives.py      # every archive format made, listed, read back, extracted; preview = result; UI
python tests/test_layouts.py       # Columns view, and panel layouts (split right/down, close, presets, restart)
python tests/test_pins.py          # pinning: the store, pinned-first sorting, icons, Tree / Columns, renames
python tests/test_pods.py          # Pods: links not copies, deleting never touches the originals, the UI
python tests/test_usage.py         # Disk usage: totals, links not followed, rescans, treemap, sharing with Search, the UI
python tests/test_duplicates.py    # Duplicates: climbing, grouping, three passes, merge rules and steps, nothing changed, UI
python tests/test_sync.py          # Sync: what is done about every kind of change, and above all what must never happen; UI
python tests/test_chrome.py        # utility windows, vertical tabs, tab dragging, split button, outline, panes,
                                   # badges, graph, column order, terminal colours, pasted items selected
python tests/test_search.py        # index search == slow reference search (297 combinations), contents, speed
python tests/test_rename.py        # every rename rule, conflict checks, swaps/chains/undo on disk
python tests/test_block_devices.py # unmounted drives: which partitions, names, mount/unmount (udisksctl faked)
python tests/test_drive_usage.py   # drive bars: disk / rclone mount / rclone about, cache (rclone faked; --real asks yours)
python tests/test_transfers.py     # transfer engine: verify, failures, full drive, space check, moves, pause, log
python tests/test_many_files.py    # many small files, every way they can go: faults, cancelled or killed at any moment
python tests/bench_transfers.py A B  # (not a test) how fast it copies small files from folder A to folder B here
python tests/test_dragging.py      # real drags with the mouse in every view, the drop rules, focus and selection, Duplicate
python tests/test_safe_replace.py  # replacing, merging, links: what was there is never lost; with a local SFTP server
python tests/test_history.py       # History: recording, undo of every kind, never overwriting, size budget
python tests/test_trash.py         # the trash: Linux' specification, a simulated Recycle Bin, restoring, hostile notes, UI
python tests/test_permissions.py   # permissions: bits, owner, whole trees, links, Windows' rules (simulated), undo, UI
python tests/test_tags.py          # tags: in the list, in the files, following renames and moves, searching, UI
python tests/test_checksums.py     # checksum lists: against sha256sum and md5sum, every result, hostile lists, UI
python tests/test_archive_edit.py  # changing zip, tar and 7z: nothing lost, damaged archives, cancel, passwords, UI
python tests/test_groups.py        # groups: which item goes where, headings in every view, keyboard, dragging
python tests/test_git.py           # Git: changes of every kind, repositories that try to run programs, how often it asks, UI
python tests/test_fixed_layout.py  # every window with short and with very long paths: nothing may move
python tests/test_rows.py          # row heights at any font, the line under pinned items, List across or down
python tests/test_info_panel.py    # Info panel: every provider, previews, and that it idles while closed
python tests/test_thumbnails.py    # thumbnails: every kind made here, the disk cache shared with other apps, newest first
python tests/test_security.py      # what a file, archive, server or other user could try: each one stopped
python tests/test_gui.py           # the real interface, no screen needed; views draw as Qt would, terminal repaints
python tests/test_gui.py --shots   # ...and save screenshots to tests/screenshots/
```

## Screenshots

`python docs/shots/make.py` takes every picture in these pages again (Linux). Each one is of the real program, in a
sandbox with a made-up home folder, user and drives, so nobody's own files can end up in them. Add one by writing a
function marked `@shot` in `docs/shots/make.py`.

---

← [Known limitations](limitations.md) · [All pages](README.md)
