"""Settings -> Window: the parts of the window around the files."""
from __future__ import annotations

from .model import Group as G, Page, Setting as S

TITLE, ICON = "Window", "window"

PAGES = (
    Page("info", "Info panel", "info", "Details about the selected item, on the right of the window (Alt+P).",
         keywords="properties metadata details preview cover exif mediainfo ffprobe", groups=(
        G("Info panel", (
            S("info_panel.previews", "Pictures", "Book and album covers, image thumbnails, video frames and the first "
              "page of PDFs.", keywords="thumbnail cover"),
            S("info_panel.video_frames", "Frames from videos", "A picture from 10% into each video. Needs FFmpeg.",
              keywords="poster thumbnail ffmpeg"),
            S("info_panel.text_lines", "Text preview", "The first lines of text and code files.", kind="int",
              minimum=0, maximum=200, step=10, suffix=" lines", special="Off"),
            S("info_panel.picture_height", "Pictures are at most", "", kind="int", minimum=100, maximum=1500, step=20,
              suffix=" px high", keywords="size bigger preview"),
         ), note="Free helper programs add more detail when installed: FFmpeg or MediaInfo (video and audio), "
                 "7-Zip (7z, RAR, ISO…), poppler-utils (PDF) and the Python package Pillow (camera details). "
                 "Nothing is read while the panel is closed."),
    )),
    Page("layout", "Layout", "layout-main_side2", "What is around the files, and where.", groups=(
        G("Around the files", (
            S("appearance.show_menubar", "Menu bar", "Ctrl+M brings it back. Every shortcut works without it.",
              apply="apply_chrome", keywords="menubar hide file edit view"),
            S("appearance.title", "Window title", "Also what the taskbar shows.", kind="choice", apply="apply_titles",
              options=(("name", "The folder's name"), ("path", "The whole path")), keywords="titlebar taskbar"),
            S("appearance.panel_outline", "Outline round the active panel", "While there are several. Without it, the line on its "
              "tab still says which one it is.", apply="apply_titles", keywords="split border frame"),
            S("appearance.lock_panes", "Lock the side panes", "Off: drag the sidebar (by “Places”), the terminal "
              "and the Info panel by their title bar to another side of the window, or out of it.",
              apply="apply_docks", keywords="dock move drag sidebar terminal info"),
        )),
        G("Status bar", (
            S("appearance.show_statusbar", "Status bar", "Item counts, and what is being done, at the bottom.",
              apply="apply_chrome"),
            S("appearance.status_space", "Free space in the status bar", "", apply="apply_chrome", keywords="drive disk"),
            S("appearance.status_zoom", "Zoom slider in the status bar", "", apply="apply_chrome"),
        )),
    )),
    Page("sidebar", "Sidebar", "sidebar", "Your places, drives, network and cloud storage. Right-click the "
         "sidebar to add, rename and arrange them.", groups=(
            G("Sidebar", (
                S("appearance.show_sidebar", "Show the sidebar", "F9.", apply="apply_chrome"),
                S("appearance.drive_usage", "How full each drive is", "A thin bar under each drive, in the sidebar "
                  "and the Computer view. Point at a drive to see the numbers.", keywords="usage capacity free space"),
                S("appearance.drive_full", "A drive is nearly full from", "Its bar is red then.", kind="int", minimum=50,
                  maximum=100, suffix=" %", keywords="usage red warning"),
                S("appearance.sidebar_icon_size", "Icon size", "", kind="int", minimum=0, maximum=48, step=2, suffix=" px",
                  special="System default", apply="apply_sidebar"),
            )),
         )),
    Page("tabs", "Tabs", "tab-new", "Where they are, and what a new one shows.", groups=(
        G("Tab bar", (
            S("tabs.position", "Tab bar", "Along the top; down one side of each panel, the same tabs turned on "
              "their side; or a list down one side, with a row for each tab (drag its edge to make it wider).",
              kind="choice", apply="apply_tabs",
              options=(("top", "Along the top"), ("left", "Down the left side (vertical tabs)"),
                       ("right", "Down the right side (vertical tabs)"),
                       ("list_left", "A list on the left (a row for each tab)"),
                       ("list_right", "A list on the right (a row for each tab)")),
              keywords="vertical tabs side rotated list"),
            S("tabs.title", "A tab says", "", kind="choice", apply="apply_titles",
              options=(("name", "The folder's name"), ("parent", "The folder it is in, and its name"), ("path", "The whole path")),
              keywords="title label path parent"),
            S("tabs.max_width", "Widest tab", "Longer names are shortened. Not for a list down the side.", kind="int", minimum=100,
              maximum=800, step=20, suffix=" px", apply="apply_theme"),
            S("tabs.close_buttons", "Close buttons", "Off: middle-click a tab, or Ctrl+W.", apply="apply_tabs"),
            S("tabs.wheel", "The mouse wheel goes through the tabs", "With the mouse over them."),
            S("tabs.hold_ms", "Files held over a tab open it after", "To drop them in its folder.", kind="int", minimum=0,
              maximum=3000, step=100, suffix=" ms", special="Never", keywords="drag hover spring"),
        )),
        G("New tabs", (
            S("behaviour.new_tab_position", "New tabs open", "", kind="choice",
              options=(("next", "Next to the current tab"), ("end", "At the end"))),
            S("behaviour.new_tab_folder", "A new tab shows", "", kind="choice",
              options=(("current", "The current folder"), ("home", "Your start folder"), ("computer", "Computer (your drives)"))),
            S("tabs.to_front", "Go to a tab you open from a folder", "With a middle-click or “Open in new tab”. Off: it opens "
              "behind the one you are in.", keywords="foreground background switch activate"),
        )),
        G("Start and end", (
            S("behaviour.start_folder", "Start folder", "Where Home (Alt+Home) goes, and what PyExplorer shows when there are no tabs to "
              "reopen.", kind="folder", placeholder="Your home folder", keywords="home startup default"),
            S("behaviour.restore_session", "Reopen your tabs at start-up", "Off: PyExplorer starts in your start "
              "folder (last time's tabs can still be reopened with Ctrl+Shift+T).", keywords="session startup"),
            S("tabs.last_closed", "Closing the last tab", "", kind="choice",
              options=(("home", "Opens your start folder"), ("quit", "Closes PyExplorer"))),
            S("tabs.confirm_quit", "Ask before closing several tabs", "When you close the window.", keywords="quit exit confirm"),
        )),
    )),
    Page("terminal", "Terminal", "terminal", "The terminal at the bottom of the window (F4).", groups=(
        G("Terminal", (
            S("terminal.sync_cd", "Follow the current folder", "The terminal changes to each folder you open."),
            S("terminal.span", "Width", "With the terminal at the bottom.", kind="choice", apply="apply_docks",
              options=(("between", "Between the sidebar and the Info panel"),
                       ("full", "The whole width of the window"))),
            S("appearance.terminal_font", "Font", "Only fixed-width fonts are listed.", kind="monofont",
              apply="apply_theme"),
            S("terminal.font_size", "Font size", "", kind="int", minimum=0, maximum=36, suffix=" pt",
              special="As the interface", apply="apply_theme", keywords="text bigger smaller"),
            S("terminal.cursor", "Cursor", "", kind="choice",
              options=(("block", "Block"), ("line", "Line"), ("underline", "Underline")), keywords="caret shape bar"),
            S("terminal.copy_on_select", "Selecting text copies it", "To the clipboard, without Ctrl+Shift+C."),
            S("terminal.right_click", "Right-click", "", kind="choice",
              options=(("menu", "Opens a menu"), ("paste", "Pastes (or copies what is selected)")), keywords="mouse paste"),
            S("terminal.scrollback", "Scroll-back", "Lines you can scroll back to.", kind="int", minimum=100,
              maximum=100000, step=500, suffix=" lines", restart=True),
            S("terminal.shell", "Shell", "Empty: your login shell (cmd.exe on Windows). Used when the terminal "
              "starts or restarts.", kind="text", keywords="bash zsh fish powershell"),
        )),
        G("Other terminals", (
            S("terminal.external", "External terminal command", "For “Open terminal here” (Ctrl+Alt+T). Empty: found "
              "automatically. The folder is passed as the working directory.", kind="text"),
        )),
    ), custom="terminal_colours", keywords="colours colors palette ansi background"),
    Page("toolbar", "Toolbar", "toolbar", "Choose what the toolbar shows, and how.", groups=(
        G("Toolbar", (
            S("appearance.show_toolbar", "Show the toolbar", "The row of buttons at the top. Right-click it to change it.",
              apply="apply_chrome"),
        )),
        G("Style", (
            S("toolbar.style", "Labels", "Menu buttons like New and Sort keep their labels unless you choose "
              "icons only.", kind="choice", options=(("auto", "Icons, with labels on menu buttons"),
                                                      ("icons", "Icons only"), ("text_beside", "Icons and labels"),
                                                      ("text_under", "Labels under icons"))),
            S("toolbar.icon_size", "Icon size", "", kind="choice",
              options=((16, "Small"), (18, "Medium"), (22, "Large"), (28, "Larger"), (36, "Largest"))),
        )),
    ), custom="toolbar", keywords="buttons customize customise layout"),
)
