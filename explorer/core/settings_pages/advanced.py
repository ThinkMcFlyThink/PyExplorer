"""Settings -> Advanced: below all the others (Page.last)."""
from __future__ import annotations

from .model import Group as G, Page, Setting as S

PAGES = (
    Page("advanced", "Advanced", "sliders", "Your settings file, and starting over.", groups=(
        G("Settings file", (
            S("", "Settings folder", "Every setting is plain JSON in this folder.", kind="action",
              button="Open folder", apply="open_config_folder", keywords="config json"),
            S("", "settings.json", "Edit it by hand. Changes are read when PyExplorer starts.", kind="action",
              button="Open in editor", apply="open_settings_file", keywords="config json"),
            S("", "Export settings", "Save them to a file, e.g. for another computer.", kind="action",
              button="Export…", apply="export_settings", keywords="backup"),
            S("", "Import settings", "Take them from an exported file.", kind="action", button="Import…",
              apply="import_settings", keywords="restore"),
        )),
        G("When something goes wrong", (
            S("advanced.detailed_log", "Detailed log", "Writes down much more of what PyExplorer does. It names files, folders and "
              "servers: read it before you send it to anyone.", keywords="debug verbose logging"),
            S("", "The log", "pyexplorer.log: since PyExplorer started.", kind="action", button="Open the log", apply="open_log",
              keywords="error debug"),
        )),
        G("Start over", (
            S("", "Reset all settings", "Theme, fonts, toolbar, views, shortcuts… back to the defaults. Your "
              "sidebar, connections, history and tabs are kept.", kind="action", button="Reset…",
              apply="reset_settings", danger=True, keywords="defaults factory"),
        )),
    ), last=True),
)
