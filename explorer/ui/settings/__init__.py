"""
The Settings tab (Ctrl+,): every setting, applied as you change it.

    core/settings_pages/      WHAT is on each page (plain data), and core/settings_schema.py to ask for it
    tab.py                    the tab: search box, pages of rows
    page_list.py              the pages down its left side, under headings that fold
    editors.py                one small editor per kind of setting (+ the on/off Switch)
    themes_page.py            Themes page: a picture of every theme
    keyboard.py               Keyboard page: every command's shortcut
    tags_page.py              Tags page: their names, colours and order
    terminal_colours.py       Terminal page: its colours
    toolbar_page.py           Toolbar page: which buttons, in which order
    logins.py                 Network page: the logins PyExplorer remembers

The tab is registered as the "settings" utility in ui/utility/__init__.py.
"""
