# Known limitations

- **Tree view on gigantic folders:** Qt's tree has to visit every row, so with
  100,000+ items *in one folder* it pauses for more than half a second when the folder opens
  or something in it changes. Details, Icons and List stay smooth at that size.
- **The Windows terminal** needs `pip install pywinpty` to be a full console.
  Without it, each line you type runs as a separate command.
- Tested on Linux. Windows- and macOS-specific code paths (drive list, the Recycle Bin and
  the macOS trash, permissions on Windows, the administrator's question there, tags in files on macOS,
  Windows terminal (also how its programs are stopped), cloud-folder detection and keep/free-up, opening pictures in
  Photos with next/previous, the taskbar icon, Pods' junctions and hard links (and what the Pods window says of them), files
  opened through Explorer, Git, going with the system's light or dark mode, the flashing taskbar button) are written but not tested on those systems. Much of it
  is tested with simulated ones.
- **The trash:** macOS doesn't say where a thing was, so only what PyExplorer put there can go back
  by itself. Deleting on servers and most network drives is for good.
- **Tags** that other programs gave to files are known once their folder was opened, or with *Settings → Files → Tags → Find
  tagged files…*. On Windows, tags are only in PyExplorer's own list.
- **Permissions:** further rules on Linux and macOS (ACLs) are shown but can't be changed. FTP servers don't say.
- **Git** isn't asked about folders on network drives and servers.
- Servers aren't discovered automatically yet: type the address once or save it with Connect….
- **Text inside files:** a regular expression may miss a match that is longer than 64 KB.
- **Archives:** files can be added to and removed from zip, tar and 7z; RAR, ISO and the others can only be read.
  Deleting inside one can't be undone, and what is done inside isn't in the History. The Rename utility doesn't
  work in them (F2 does), nor *Duplicate* in a 7z. Archives on network shares open in their app;
  copy them to this computer to browse them. Archives with encrypted contents can be
  browsed and extracted with their password; 7z archives whose file NAMES are encrypted
  can't be opened yet.
- Disk usage reads folders one by one (about a million files in 10 s on an SSD, or none at
  all when Search has indexed the folder); it can't read the NTFS master file table the way
  WizTree does.
- Duplicates is a test build: nothing is merged, moved, linked or deleted. It looks in folders on
  this computer and mounted drives (not SFTP / SMB addresses). Renamed and moved files are found by
  *Verify with checksums*, not by the quick comparison.
- Sync has no schedule: you start every one. It compares size and date (or content), not permissions, owners or tags.
  It is tested with folders on this computer and with an SFTP server; with SMB and FTP servers, and on Windows and
  macOS, it is written but not tested.
- Utility windows (Search, Rename… in a window of their own) are not reopened at start-up;
  as tabs they are.
- Cloud "syncing" and "sync error" states aren't shown yet: Windows only exposes them
  through a more complex API.

---

← [Security](security.md) · [All pages](README.md) · [How the code is organised](development.md) →
