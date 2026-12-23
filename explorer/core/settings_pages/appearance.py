"""Settings -> Appearance: how PyExplorer itself looks."""
from __future__ import annotations

from .model import Group as G, Page, Setting as S

TITLE, ICON = "Appearance", "appearance"

PAGES = (
    Page("fonts", "Fonts", "fonts", "The terminal has a font of its own (Window → Terminal).", groups=(
        G("Fonts", (
            S("appearance.font_family", "Interface font", "Menus, sidebar, tabs, file lists and dialogs.",
              kind="font", apply="apply_theme", keywords="typeface"),
            S("appearance.font_size", "Font size", "For the interface and the terminal.", kind="int", minimum=0,
              maximum=28, suffix=" pt", special="System default", apply="apply_theme", keywords="text bigger smaller"),
        )),
    )),
    Page("icons", "Icons", "file", "In the toolbar and the menus, and of your files.", groups=(
        G("Icons", (
            S("appearance.icon_style", "Toolbar and menu icons", "PyExplorer's line icons look the same on every "
              "system and follow the theme. Your desktop's icon theme is used where it has the icon.", kind="choice",
              options=(("line", "PyExplorer line icons"), ("system", "Your desktop's icon theme")),
              apply="apply_theme"),
            S("appearance.system_icons", "File icons from your system", "Off: PyExplorer draws every file icon "
              "itself, coloured by the kind of file."),
        )),
    )),
    Page("light_dark", "Light and dark", "moon", "One theme for the day and one for the night.", groups=(
        G("With your system", (
            S("appearance.follow_system", "Go with your system's light or dark mode", "PyExplorer changes its theme when "
              "your system changes from light to dark, or back. Picking a theme yourself switches this off.",
              apply="apply_system_theme", keywords="automatic auto night day switch os theme"),
            S("appearance.light_theme", "While it is light", "", kind="choice", source="themes:light", apply="apply_system_theme",
              keywords="theme day"),
            S("appearance.dark_theme", "While it is dark", "", kind="choice", source="themes:dark", apply="apply_system_theme",
              keywords="theme night"),
        )),
    )),
    Page("scroll_bars", "Scroll bars", "scroll-bar", "Not for the System theme, which keeps your desktop's own.", groups=(
        G("Scroll bars", (
            S("appearance.scrollbar_width", "Width", "", kind="int", minimum=6, maximum=24, suffix=" px", apply="apply_theme",
              keywords="scrollbar thin wide thick"),
            S("appearance.tinted_scrollbars", "In the theme's colour", "The soft accent colour of buttons that are on, like "
              "Show hidden files. Off: grey.", apply="apply_theme", keywords="scrollbar accent colour color tint"),
        )),
    )),
    Page("themes", "Themes", "themes", "Each one as PyExplorer looks in it. Click one to use it.", groups=(
        G("Theme", (
            S("appearance.theme", "Colour theme", "System follows your desktop's own look. The others are modelled "
              "on popular VS Code themes, in light and dark.", kind="theme", apply="pick_theme",
              keywords="dark light mode colours colors"),
        )),
    ), custom="themes"),
)
