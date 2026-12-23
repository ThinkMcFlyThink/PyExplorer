"""Settings -> Network: a page of its own (no TITLE: it is under no heading)."""
from __future__ import annotations

from .model import Group as G, Page, Setting as S

PAGES = (
    Page("network", "Network", "server", "Opening files on shares and servers, and the logins PyExplorer "
         "remembers.", groups=(
            G("Files on network shares", (
                S("network.open_files", "Opening a file", "Most apps can play or edit a file straight from the share.",
                  kind="choice", options=(("stream", "Open it directly - the app streams it (recommended)"),
                                          ("download", "Download a copy first"))),
                S("network.mount_shares", "Mount SMB shares like the system does", "So every app can open their "
                  "files with a normal path, as with Nemo or Nautilus.", platforms=("linux",)),
            )),
            G("Connecting", (
                S("network.timeout", "Give up on a silent server after", "For SFTP, FTP and SMB connections made by PyExplorer.",
                  kind="int", minimum=0, maximum=300, step=5, suffix=" s", special="Automatic", keywords="timeout wait slow"),
            )),
         ), custom="logins", keywords="password keyring smb sftp ftp"),
)
