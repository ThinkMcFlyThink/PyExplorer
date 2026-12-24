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
    tasks.py               thread pools, cancel tokens, UI-thread dispatcher, jobs
    pace.py                Python set up for a window: how long a thread may keep it, when garbage is looked for
    settings.py            all settings + defaults          storage.py   what is kept: written safely, by one thread
    settings_schema.py     the Settings tab as data: pages -> groups -> settings (kind, help, apply)
    settings_pages/        ...those pages: a module for each heading they are under (they sort themselves)
    gestures.py            optional gestures (Settings -> Keyboard and mouse -> Gestures): one decorated function each
    fileinfo.py            FileEntry (one file/folder)      query.py     search/filter language
    search_spec.py         what a search asks for (locations, name, contents, filters)
    rename_rules.py        the Rename tab's rules + conflict checks (pure functions)
    folder_model.py        the list a tab shows, made by the thread that reads    sorting.py   natural order, long sorts
    grouping.py            items under headings (View → Group by): one function for each way to group
    grid.py                where each item is in a view whose items are all of one size, with or without headings
    tags.py                the tags, and which item has which (tags.json)
    changes.py             what can happen to a file (new, overwrite, rename, delete, decide, skip): the words, marks
                           and colours of everything that shows a plan first
    transfer_model.py      transfers + per-file states + the saved transfer log
    transfer_order.py      which files go first, and when their folders are made: an order is a line in ORDERS
    forecast.py            the time a transfer still takes, by its bytes and its files
    file_history.py        the History tab's record of renames/moves/copies/deletes, saved within a budget
    history.py  categories.py  folder_colors.py  connections.py  session.py  clipboard.py
    formatting.py          sizes, dates, counts and errors in words          platform_info.py  which system, which folders
    pins.py                items pinned to the top of their folder (by folder; follows renames)
    pods.py                Pods: folders of links (the list of Pods + the marker file + what was in each when last read)
    patterns.py            names to leave out, as people write them: *.tmp, logs/, Website/cache
    terminal_colors.py     the terminal's colours: the theme's, with yours on top
    menu_parts.py          what can be left out of the right-click menu, each with its switch in Settings
    cloud.py               cloud file states (cloud only / on device / pinned) from OS attributes
  vfs/                     "virtual file systems"
    base.py                the FileSystem interface every location implements
    archive.py             archive:///path/x.zip!/inside - a zip, 7z, tar... as a folder
    trash.py  tagged.py    trash:/// and tag:///Work - the trash, and everything that has a tag, as folders
    merged.py              merged://… - a merge of folder copies (Duplicates), browsable before it is done
    local.py  computer.py  sftp.py  ftp.py   registry.py (path -> FileSystem)
    smb.py                 SMB/Samba shares (smb://)     smb_shares.py  lists a server's shares
    patience.py            how long to wait for a server that says nothing
    automount.py           mounts /etc/fstab network shares when you open them (Linux)
  services/                background work (no Qt)
    metadata/              the Info panel's details: one provider per kind of file (registry.py, base.py,
                           media.py, books.py, documents.py, archives.py, fonts.py, torrent.py, binary.py, text.py);
                           and what thumbnails show: covers, frames, saved previews, audio_covers.py, raw_previews.py
    scanner.py             streaming folder listing     walker.py   reads whole trees
    crew.py                as many threads as help, for jobs of which there are thousands
    lineup.py              several folders side by side, item by item, and which versions are the same
    hashing.py             checksums of files, all in one place; remembered while a file is unchanged
    search.py              runs searches: index -> fast name scan -> filters -> contents
    file_index.py          the compact "Everything-style" index: blocks of names and numbers that never change
    index_build.py         ...made from the disk, and brought up to date
    index_manager.py       which indexes exist, saving, background refresh
    content_search.py      text inside files, a piece at a time
    plan.py                a Plan: what is to happen to which files, before anything is touched
    plan_undo.py           undoing one, from what History noted
    bulk_rename.py         the plan of a batch of new names (swaps, chains, case-only)
    extracting.py          what taking files out of an archive would do, and doing it safely
    merging.py             the plan of merging copies of a folder
    archives.py            zip / tar / 7-Zip: list, read, create
    archive_edit.py        changing one: the new archive is written beside the old, checked, then takes its place
    trash.py               the trash of each system: put in, list, restore, erase
    permissions.py         bits, owner and Windows' rules: reading, changing, as the administrator, putting back
    file_tags.py           tags in the files themselves, as Dolphin and Finder keep them; tagging.py keeps both the same
    checksums.py           lists of checksums (.sha256, .md5, .sfv): made, read and verified
    git.py                 the branch and the changed files, from `git status` - with a repository's own programs off
    disk_usage.py          Disk usage: totals per folder, types, largest files - from a search index
                           (from_index, shared with Search) or a scan of its own; one folder read again
    duplicates.py          Duplicates: matching folders (votes that climb to parents), duplicate files in
                           three passes (changing anything is switched off: CHANGES_ENABLED)
    sync/                  Sync: model.py (what and how, the saved ones), memory.py (what the folders held after
                           the last sync), compare.py (what differs, and what to do about it), work.py (the plan for
                           the copy engine, and noting down what was done)
    pod_links.py           the links in a Pod (symlinks; junctions / hard links on Windows)
    pod_info.py            what is in a Pod: where each original is, and whether it is still there; how big they are
    pod_finder.py          finds Pods that aren't listed, and originals that were moved
    away.py                something isn't there: is it gone, or is its drive not connected?
    transfer_engine.py     EVERY copy and move is made here: plan, space check, copy+checksum, verify, continue
                           on errors. start (these into that folder), start_plan (a sync, a merge, an extraction,
                           new names), copy_to (one item)
    drop_rules.py          what dropping files somewhere does: one answer, for the cursor and for the drop
    group_copy.py          ...many small files: copied, flushed, checked and named in groups
    disk_kind.py           SSD, spinning disk, stick or network? how many files at once each of them likes
    disk_io.py             flushing files together, reading past the system's memory, renaming without replacing
    unfinished.py          notes where temporary files are, and removes them after a crash or power cut
    block_devices.py       disks plugged in but not mounted (lsblk); mount / unmount / eject (udisksctl)
    drive_usage.py         how full each drive is: statvfs, rclone mounts, `rclone about` for cloud folders
    safe_replace.py        a new version takes an old file's place: beside it first, then in one step
    old_versions.py        where a replaced or removed file goes: the trash, a folder of your choice, nowhere
    fileops.py             new folders, deleting, restoring, and undoing what the History tab lists
    watcher.py             auto-refresh                   platform_ops.py
    terminal.py            the shells behind the terminal     terminal_screen.py   what they write, as rows of letters
    cloud_providers.py     finds OneDrive/Dropbox/... folders; keep-on-device / free-up-space
    devices.py             drives, mounts, phones, cloud storage -> Drives / Network / Cloud
    device_monitor.py      notices them coming and going (kernel mount events + light polling)
    rclone_config.py       what kind of storage an rclone remote is (from rclone.conf)
    remote_open.py         how to hand a network file to an app: path, stream or download
    network_paths.py       real paths for network files (GVFS, fstab, UNC); mounting like Nemo
    stream_server.py       private local streaming address with seeking, for media players (stream_requests.py answers)
    desktop_apps.py        installed Linux apps (.desktop files), defaults      app_catalog.py, windows_apps.py  "Open With"
    credential_store.py    remembered logins: system keyring, or a private file as fallback
  ui/                      Qt
    qt_bridge.py           hands background results to the UI thread
    mouse.py               the wheel's lines and how far a drag starts, as set
    goes_first.py          a window that draws itself before the threads that compute get on
    models/file_model.py   ONE Qt model used by every view
    views/                 details.py (Details and Tree), grids.py (Icons and List), columns.py (Finder-style); registry.py.
                           What they share: base.py (selection, keys, zoom), delegate.py (how an item is drawn),
                           list_items.py (Icons, List, Columns: where the items are, what stays in view, all of them
                           drawn in one go), dragging.py, drag_box.py;
                           cells.py (the cells of EVERY list with columns, several times faster than Qt's style);
                           host.py (what the folder tab and the Search tab do alike);
                           header.py (bold column titles + scroll bar below them, for every list with columns)
    tab.py                 one tab (controller)          panel.py  a tab bar and its tabs
    panel_area.py          the panels: any mix of splits (a tree of splitters), ready-made layouts
    tab_container.py       tab bar (top; down a side, turned or as a list) + "+" and split buttons + pages
    columns.py             every list's columns: drag a header to move, right-click to tick and drag into order,
                           remembered per list (manage_columns); the file views' through views/details.py
    table_rows.py          lists with very many rows: tables, orders worked out by a thread, what is selected
    badges.py              pin / cloud / link / Git / tag marks: on the icons, or in the Badges column
    elided_label.py        text that never moves the layout: paths lose their start, and the tooltip has all of it
    place_bar.py           the bar above the files in places with commands of their own (trash, archive, tag, Git)
    git_marks.py           the branch in the address bar, what the marks mean, when git is asked again
    properties.py          Properties: General, and Permissions (Linux / macOS / SFTP, and Windows)
    archive_ops.py         what menus do with archives: browse, extract (here / to / dialog), compress
    plan/                  a plan before it is run, the same for every tool: view.py (the list, filters, Run),
                           dialog.py (a window with it), look.py (the colours)
    extract_dialog.py      the Extract dialog, with a plan in it     archive_mime.py  files from archives, dragged or
                           copied to other programs: unpacked when they ask for them
    compress/              the Compress panel: panel.py, controller.py (the archives made, and the tab)
    breadcrumb.py  sidebar.py  terminal_widget.py  terminal_pane.py  statusbar.py
    main_window.py  menubar.py  dialogs.py  icons.py
    context_menu.py        THE right-click menu: every list of files opens this one (Commands.show_context_menu)
    menus.py               what every menu is made with       send_to.py    handing files on to another tool
    file_rows.py           for a tool whose rows are files, shown in a way of its own: that menu, opening, Send to
    drag.py                what every place that takes files shares: the cursor, the hint, the drop
    safe_text.py           file names and tags shown as text, never HTML (labels, tooltips, dialogs)
    icon_cache.py          thumbnails and badged icons kept in memory up to a size in bytes
    toolbar.py             the main toolbar: its layout as data, New/Sort/view-switch/search widgets
    symbols.py             PyExplorer's line icons: one small drawing function per icon
    eject_button.py        the ⏏ button on mounted drives' rows (sidebar, Computer view)
    settings/              the Settings tab: tab.py (pages + search), page_list.py (the pages, and the
                           headings that fold), editors.py (one per kind), themes_page.py, keyboard.py,
                           toolbar_page.py, logins.py, terminal_colours.py, tags_page.py (the parts that are
                           more than rows)
    qt_messages.py         Qt's own warnings -> our log; known-harmless ones (desktop portal) hushed
    utility/               utility tabs: base.py (UtilityTab + header), search_tab.py, rename_tab.py, history_tab.py,
                           activity_tab.py, usage_tab.py (Disk usage), checksums_tab.py, window.py (any of them in a window of its own),
                           reading.py (those that read folders first: start page, progress, cancel), hosted.py (one
                           panel for the whole app, in a window or a tab: Transfers, Compress) + the registry of them all
    duplicates/            the Duplicates utility: tab.py, folders_page.py, files_page.py (file_groups.py: its list),
                           merge_page.py (cards, table, treemap, the panel for one file), changes.py (the plan of a merge),
                           common.py (the theme's colours for it)
    pods/                  the Pods utility: tab.py, cards.py (the cards, and files dropped on them), contents.py (the panel
                           at the side), lost.py (looking for originals and Pods that are gone)
    sync/                  the Sync utility: tab.py, sides.py (the panes, lined up), review.py (the plan, before it starts),
                           live.py (while it runs: each file, each folder, no Qt), foot.py (how far it is),
                           saved.py, leave_out.py, look.py (colours and words)
    segments.py            a row of buttons of which one is on        flow.py  ...in two rows, if need be
    order_combo.py         the drop-down for the order files are copied in: Sync has it, and the transfer window
    treemap.py             the treemap: layout, drawing, hover and clicks, for Disk usage and Duplicates
    transfers/             the transfer window: panel.py, files_model.py, gauges.py, controller.py (when it shows
                           itself; progress in the taskbar; the tab)
    taskbar.py             taskbar / dock progress (Windows, Unity launcher API, XApp)
    theme.py               applies a theme + the chosen fonts: Qt palette + style sheet for the window chrome
    font_picker.py         drop-down of installed fonts (all, or monospace only), each shown in its own face
    themes.py              the 50 colour themes as data, + contrast rules (no Qt)
    theme_preview.py       a small picture of PyExplorer in any theme, for Settings → Appearance → Themes
    thumbnails/            a picture of what is in each file: provider.py (made once, in the background), makers.py
                           (one per kind), pictures.py (Qt, then Pillow), pdf_pages.py, disk_cache.py (shared with
                           other apps)
    system_clipboard.py    files on the clipboard and in a drag, for us and for other programs, whatever they are called
    info_panel.py          the Info panel (Alt+P): draws what services/metadata finds; info_providers.py adds images + PDF
tests/                     one program for each part: python tests/test_core.py
```

**The rules that keep it modular**
1. `core/`, `vfs/` and `services/` never import Qt. They could drive a different UI.
2. Widgets don't call each other. They get an `AppContext` and either call
   `ctx.commands.something()` or react to events on `ctx.bus`.
3. Only the UI thread touches widgets. Background code hands results back
   through `ctx.dispatcher.post(...)` (see `ui/qt_bridge.py`).
4. Every file access goes through `ctx.vfs.resolve(path)`, so local
   disks and servers are interchangeable. What a file system can do is declared in `vfs/base.py` (`is_local`,
   `read_only`, `can_trash`, `can_seek`...) and asked there, not guessed from the address.
5. Views never load files. The tab gives them a finished list through the shared
   `FileModel`, which is why view modes can be swapped instantly.

**The layout never moves by itself.** Text that changes while you look at it (the file being copied, a path, a count)
is shown with `ElidedLabel` or `PathLabel` from `ui/elided_label.py`, never with a plain `QLabel`, which would widen its
row. Buttons whose text changes get room for the longest one with `reserve(...)`. `tests/test_fixed_layout.py` opens
every window with short and with very long paths and checks that nothing moves.

**How a double-click becomes a folder listing:** view → `tab.on_view_activate` → `tab.navigate` → `ctx.scanner.scan`. A
worker thread reads the folder and hands what it reads to an `Arrivals` (`core/folder_model.py`), which filters, sorts
and groups it in that same thread. What comes out is a `Listing`, which never changes once it is made. The tab takes it
(`ViewHost.take_list`), the `FileModel` gets its rows (`set_rows`), and the Qt view draws those on the screen. Another
order or filter is a new `Listing` made of the same files (`arrange_list`): up to 5,000 files in the window's own thread,
more in a worker.

**How files are changed.** One engine does it all: `services/transfer_engine.py`. Copying and moving is
`start(sources, folder)`. Everything else is a **plan** (`services/plan.py`), worked out first and shown before anything
is touched: a sync, an extraction, new names, merging copies of a folder. A `PlanMaker` collects what is to happen, in the
order it can happen in, and each item says what it expects to find where it goes. `ui/plan/` shows any plan in the same
words and colours, with the same Run button. `start_plan(...)` then carries it out: checked like a copy, listed in
Transfers, paused and cancelled there, deletions last and only if all the rest went well. What was done is noted in
History, and `services/plan_undo.py` takes it back.

**How the window keeps moving** (`core/pace.py` has the figures). Python runs one thread at a time, so a thread that
computes makes the window wait.

- Threads change turns every half millisecond, and in the threads that read, sort and compare, long loops call
  `give_way()` (`CancelToken.check()` does it too, `by_turns(items)` does it for a loop).
- Every call from Qt into Python is a turn of its own. So there is no event filter on the whole application or on what a
  list is drawn on, and no layout written in Python. Long steps between Qt and Python are wrapped in `window_first()`,
  whole windows are a `GoesFirst`.
- One long call into C holds up every other thread, the window too. Files are read, searched and packed a piece at a time.
- Some of Qt does too. Pictures are read with `QImageReader`, which lets the others go on. `QImage.fromData` doesn't, nor
  does `QPdfDocument.render`: a scanned page was a quarter of a second in which nothing moved (`ui/thumbnails/pdf_pages.py`).
- Nothing waits for the disk: whatever is kept between sessions is written by one thread (`core/storage.py`, `Writer`).
- Python looks for garbage among the newest objects only, and through all of it when a tab, a tool or a plan is closed
  (`tidy`). A function inside another one that calls itself would be such garbage each time; so is a widget that is held
  by a timer's closure. `tests/test_memory.py` finds them.

**How drawing stays fast:** the file views draw all their visible items in one pass (`ListItems.paint_items`,
`DetailsView._paint_rows`) with `FileDelegate.draw_cell`, instead of Qt calling the delegate once per cell. Icons are kept
as pixmaps, shortened and wrapped names as `QStaticText`, and the layout of a cell is asked of Qt's style once per size.
The cells of every other list are drawn by `ui/views/cells.py` in the same way. The picture is what Qt's own drawing
gives, pixel for pixel (`tests/test_gui.py` and `tests/test_cells.py` compare the two). Qt draws instead for the "system"
theme, the drives view and beside Search's "Matching line" column. No style-sheet background, border or margin may go on
the lists themselves: that stops Qt from scrolling by moving pixels (`tests/test_themes.py` checks). The drag box and the
terminal repaint only what changed. Text that changes often is an `ElidedLabel`, which draws itself: `QLabel.setText` lays
out the whole window again.

**Where the items are.** Qt's list view asks for the size of every item, a thousand at a time, and starts again when the
window gets wider: in a folder of 5,000 files the scroll bar was wrong for a while, and what was in view was lost. In
Icons, List and Columns all items are of one size, so `core/grid.py` works each place out from the item's number, and
`ui/views/list_items.py` replaces every method of `QListView` that goes by Qt's own layout. `tests/test_places.py`
compares the two, place by place and key by key.

**A method that Qt calls must not raise an error.** PySide then no longer calls the other methods that object replaces,
says nothing, and may crash later. Qt calls some of them early, while the object is being made: a view without a model
has to answer too.

**Lists with very many rows** are tables (`ui/table_rows.py`: `RowTable`, `LongList`), not trees: a tree asks its model for
every row whenever it is laid out. Selected rows are kept as blocks of neighbours (`select_rows`), and rows that changed
are found with `FreshRows` instead of a `dataChanged` for all of them. A tree with thousands of open parents is made of
`QTreeWidgetItem`s that say what they show when asked (`ui/duplicates/file_groups.py`). While something like a screen
reader is listening (on Windows that is common), Qt's tables and trees list every selected cell to tell it of the first
one, a second for 50,000 files: `QuickSelection` hands them just that one.

**What a tab answers.** A folder tab, the Search tab and every tool answer the same questions, so commands need not ask
what kind of tab it is: `is_utility`, `KIND`, `path`, `title`, `current_folder`, `view` (None without a file view),
`selected_entries()`, `select_when_listed(paths)`, `refresh()`, `on_folder_changed(folder)`. The answers for "does nothing"
are in `ui/utility/base.py`.

## Extending it: recipes

| You want… | Do this |
|---|---|
| A new view mode | Subclass one in `ui/views/` (or combine `ViewBehaviour` with any Qt item view) and add it to `VIEW_TYPES` in `ui/views/registry.py`. It appears in the toolbar's view switch, the menus and Settings, and gets a Ctrl+<number> shortcut automatically. |
| A new location type (WebDAV, S3, zip…) | Implement `vfs/base.FileSystem` and call `ctx.vfs.register_scheme("webdav", YourClass)`. Copy/paste, search and the views work with it automatically. |
| A place with buttons of its own (like the trash) | Return a `Place` with its `PlaceButton`s from `place_for` in `ui/place_bar.py`. The bar above the files shows it. |
| A new way to group | One function in `core/grouping.py` that gives an item a (place, title), and a line in `GROUPS`. It appears in the menus, the toolbar and Settings. |
| A right-click entry some don't need | A `Part` in `core/menu_parts.py`, and `if shown(ctx, "its id"):` before it in `ui/context_menu.py`. Its switch is on *Settings → Files → Right-click menu*. |
| A new badge | A `Badge` in `badges_for` in `ui/badges.py` for the column, and a `with_..._badge` in `ui/icons.py` for the icons. |
| A new command + shortcut | Add a method to `commands.py`, then one `reg.add(...)` line in `actions.register_all` (with a line icon). Add the id to `ui/menubar.py` to show it in a menu. It can be put on the toolbar and given other keys in Settings automatically. |
| A new setting | Add it to `DEFAULTS` in `core/settings.py`, plus one `S(...)` line on its page in `core/settings_pages/` to show it in the Settings tab (pick its `kind`; name an `apply` command if it must take effect at once). `tests/test_settings.py` checks that every setting is listed, `tests/test_options.py` that it is used: add there what it changes. |
| A new gesture | One function decorated with `@gesture(id, trigger, group, label, help)` in `core/gestures.py`. It gets the trigger's details and returns True when it handled the event. Its switch on the Settings page and its default (off) come from that list. The triggers are a double-click on empty space in a view, Enter in the address bar, and a double-click on a tab. A new trigger is one `gestures.run(ctx, TRIGGER, ...)` call where the interface sees the event. `tests/test_gestures.py` tests each gesture switched off and on. |
| A new archive format | Add a reader to `services/archives.py` (`_index_*` and a branch in `open_member` / extraction) and its extensions to `kind_of`. Browsing, copying out, Extract and the preview work from that. `tests/test_archives.py` round-trips every format. |
| A new panel layout | One line in `LAYOUTS` in `ui/panel_area.py` (a tree of "h"/"v" splits and "P" panels) and a `layout-<name>` icon in `ui/symbols.py`. It appears in *View → Panels* and the split button's menu. |
| Files in a list, a map, a result... | Mix in `FileRows` (`ui/file_rows.py`; `UtilityTab` has it) and call `self.show_menu(pos, [file_row(path, ...)], own=...)` on a right-click. That is the right-click menu of the whole app, with your own actions at the top and "Send to". |
| A tool that files can be sent to | A function in `commands.py` that takes a list of paths, and one line in `TOOLS` in `ui/send_to.py`. It is then in every right-click menu and in *File → Send to*. |
| A list with columns (in a utility, a dialog...) | Once it has its columns (`setHeaderLabels` / `setModel`), and its delegate if it has one of its own, call `manage_columns(view, ctx, "<name>", fixed=1, widths={...}, stretch=...)` from `ui/columns.py`. Its headers can then be dragged and right-clicked like the file views', with bold titles, and it remembers its columns. `tests/test_chrome.py` checks that every list with a header has this. |
| A new icon | One small function decorated with `@shape("name")` in `ui/symbols.py`, drawn on a 16 × 16 grid; then `ctx.icons.symbol("name")` anywhere. |
| A new toolbar widget | A factory in `WIDGETS` in `ui/toolbar.py` (like the search box); it appears in *Settings → Window → Toolbar*. |
| A new Settings page | A `Page(...)` in the module of its heading in `core/settings_pages/`: the list puts it in its alphabetical place. For more than rows of settings, a widget in `ui/settings/` named by the page's `custom` (see `tab.py`). A utility's page goes in `utilities.py`, with `_opens_in("<kind>")` as its first setting. |
| A new heading in Settings | A module with `TITLE`, `ICON` and `PAGES` in `core/settings_pages/`, and its name in `MODULES` there. |
| Info for a new kind of file | Subclass `InfoProvider` in `services/metadata/base.py`: set `exts`, write `extract(src)` returning an `Info` of `Section`s (and optionally a preview: image bytes, a path, or a function run later). Add it to the list in `services/metadata/registry.py`. It runs in a worker thread and the panel draws whatever it returns. |
| A new kind of thumbnail | A `Kind` in `core/thumbnail_kinds.py` (its switch in Settings) and a `Maker` in `ui/thumbnails/makers.py`: its extensions and `make(path, pixels, token)`, which returns the picture (bytes, a path or a QImage) or None. It is then made in the background, kept on disk and shown in every view. A new format of an existing kind is one more extension in its maker. |
| A new theme | Add a spec (about a dozen colours) to `SPECS` in `ui/themes.py`. It is then in the menus and on the Themes page, with its picture. `tests/test_themes.py` checks its contrast. |
| A new utility tab | Subclass `ui/utility/base.UtilityTab` (build the widgets, `get_state`/`restore`) and add it to `_REGISTRY` in `ui/utility/__init__.py`. The tab bar, styling, session and Ctrl+Shift+T then work for it. Give it a page under *Utilities* in Settings (see above). One that reads folders before it has something to show: `ui/utility/reading.ReadingTab`. |
| Something that copies, renames and deletes many files | Work out a `Plan` with a `PlanMaker` (`services/plan.py`), show it in a `PlanDialog` (`ui/plan/dialog.py`) and give it to `ctx.transfers.start_plan(...)`. It is then checked, listed, paused and cancelled like any other transfer, deletes last and only if all went well, replaces nothing that changed since you looked, and can be undone from History. |
| A new rename rule | Add fields to `RenameRules` and a step to `new_name` in `core/rename_rules.py`, then a card in `ui/utility/rename_tab.py`. |
| Multi-layer tabs | Only `ui/panel.py` changes. Tabs are self-contained widgets that serialise themselves with `get_state()`, so the session format keeps working. |
| React to something (e.g. "folder opened") | `ctx.bus.subscribe(Topics.ACTIVE_LOCATION_CHANGED, your_function)`. |

## Testing

Each suite is a program of its own and needs no screen:

```bash
# Files and folders
python tests/test_core.py          # non-GUI parts
python tests/test_listing.py       # sorting, filters, groups and pinned items against a slow reference; what is shown meanwhile
python tests/test_walker.py        # reading whole trees of folders, and how many threads do it
python tests/test_search.py        # index search == slow reference search (297 combinations), contents, speed
python tests/test_index.py         # the index: what is in it, hundreds of random changes, saved and loaded, damaged files
python tests/test_large_folders.py # tabs with very many files, read again and sorted while in use
python tests/test_pins.py          # pinning: the store, pinned-first sorting, icons, Tree / Columns, renames
python tests/test_tags.py          # tags: in the list, in the files, following renames and moves, searching, UI
python tests/test_groups.py        # groups: which item goes where, headings in every view, keyboard, dragging
python tests/test_permissions.py   # permissions: bits, owner, whole trees, links, Windows' rules (simulated), undo, UI
python tests/test_git.py           # Git: changes of every kind, repositories that try to run programs, how often it asks, UI

# Changing files
python tests/test_transfers.py     # transfer engine: verify, failures, full drive, space check, moves, pause, log
python tests/test_transfer_order.py  # which files go first: every order, changed on the way, cancelled; the time left; UI
python tests/test_many_files.py    # many small files, every way they can go
python tests/test_many_files_faults.py     # ...a bad drive, a full one, an original that changes meanwhile
python tests/test_many_files_cancelled.py  # ...cancelled or killed at any moment
python tests/test_safe_replace.py  # replacing, merging, links: what was there is never lost; with a local SFTP server
python tests/test_plans.py         # the plan every tool shares: its order, its words, its list, its Run button, undone
python tests/test_history.py       # History: recording, undo of every kind, never overwriting, size budget
python tests/test_trash.py         # the trash: Linux' specification, a simulated Recycle Bin, restoring, hostile notes, UI
python tests/test_archives.py      # every archive format made, listed, read back, extracted; preview = result; UI
python tests/test_archive_edit.py  # changing zip, tar and 7z: nothing lost, damaged archives, cancel, passwords, UI
python tests/bench_transfers.py A B  # (not a test) how fast it copies small files from folder A to folder B here

# Tools
python tests/test_tools.py         # what the tools show: the map, History's and Transfers' lists, Compress
python tests/test_menus.py         # one right-click menu everywhere, "Send to", files changed while a tool shows them
python tests/test_rename.py        # every rename rule, conflict checks, swaps/chains/undo on disk
python tests/test_usage.py         # Disk usage: totals, links not followed, rescans, treemap, sharing with Search, the UI
python tests/test_duplicates.py    # Duplicates: climbing, grouping, three passes, merge rules and steps, nothing changed, UI
python tests/test_sync.py          # Sync: what is done about every kind of change, and above all what must never happen; UI
python tests/test_sync_live.py     # Sync while it runs: every row, bar and number, and how it ends
python tests/test_checksums.py     # checksum lists: against sha256sum and md5sum, every result, hostile lists, UI
python tests/test_pods.py          # Pods: links not copies, deleting never touches the originals, the UI
python tests/test_pods_window.py   # the Pods window: cards, the panel, missing or not connected, finding them, drops
python tests/test_terminal.py      # terminal: programs' output == the right screen, however it is cut; endless output

# The window
python tests/test_gui.py           # the real interface, no screen needed; views draw as Qt would, terminal repaints
python tests/test_gui.py --shots   # ...and save screenshots to tests/screenshots/
python tests/test_browsing.py      # from folder to folder, what was just made, awkward names, Search
python tests/test_cells.py         # lists with columns: drawn as Qt would, long tables, sorting
python tests/test_labels.py        # labels that shorten their text, rows of buttons, who goes first while threads work
python tests/test_chrome.py        # utility windows, vertical tabs, tab dragging, split button, outline, panes,
                                   # badges, graph, column order, terminal colours, pasted items selected
python tests/test_fixed_layout.py  # every window with short and with very long paths: nothing may move
python tests/test_rows.py          # row heights at any font, the line under pinned items, List across or down
python tests/test_places.py        # Icons, List and Columns: every item where Qt would have it, and what stays in view
python tests/test_layouts.py       # Columns view, and panel layouts (split right/down, close, presets, restart)
python tests/test_dragging.py      # real drags with the mouse in every view, the drop rules, focus and selection, Duplicate
python tests/test_gestures.py      # each gesture off (nothing happens) and on, in every view mode
python tests/test_themes.py        # contrast rules for every theme, no Qt warnings, readable desktop icons, tab dragging; fonts
python tests/test_settings.py      # Settings tab (every setting listed, search, apply, ↺), toolbar, icons, formats
python tests/test_options.py       # the options: each one set as Settings does it, and what it is about changes
python tests/test_info_panel.py    # Info panel: every provider, previews, and that it idles while closed
python tests/test_thumbnails.py    # thumbnails: every kind made here, the disk cache shared with other apps, newest first

# Drives, servers, other programs
python tests/test_devices.py       # live drives/mounts/cloud; does real rclone + disk-image mounts
python tests/test_mounts.py        # Linux mount detection, with fake /proc/mounts, fstab, GVFS
python tests/test_block_devices.py # unmounted drives: which partitions, names, mount/unmount (udisksctl faked)
python tests/test_drive_usage.py   # drive bars: disk / rclone mount / rclone about, cache (rclone faked; --real asks yours)
python tests/test_cloud.py         # cloud-file states, with simulated OneDrive attributes
python tests/test_network_drives.py # Windows network drives: add, edit, remove, connect (Windows simulated)
python tests/test_smb.py           # SMB against a real server (see the top of the file)
python tests/test_saved_logins.py  # remembered logins (keyring + fallback file, migration, SMB)
python tests/test_open_remote.py   # streaming, mounting, Open With; plays a video in mpv if installed
python tests/test_streaming.py     # streaming alone, with files of this computer in place of a server's
python tests/test_open_with.py     # "Open with…": the list, the filter, the cache; Windows registry and .lnk files (simulated)

# The app as a whole
python tests/test_start_and_exit.py # really started and closed; what it keeps, also after a crash
python tests/test_storage.py       # what is kept between sessions: written in order, by one thread, never half
python tests/test_memory.py        # what is closed goes from memory; nothing left for Python's garbage collection
python tests/test_security.py      # what a file, archive, server or other user could try: each one stopped
```

## Screenshots

`python docs/shots/make.py` takes every picture in these pages again (Linux). Each one is of the real program, in a
sandbox with a made-up home folder, user and drives, so nobody's own files can end up in them. Add one by writing a
function marked `@shot` in `docs/shots/make.py`.

---

← [Known limitations](limitations.md) · [All pages](README.md)
