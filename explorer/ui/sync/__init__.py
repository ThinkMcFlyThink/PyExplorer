"""
The Sync utility: folders side by side, what differs between them, and making them the same.

    tab.py       SyncTab: the folders, two-way / mirror / update, what is shown, the figures, starting it
    sides.py     the panes, lined up: the same line is the same file in every folder
    look.py      what a line says: the theme's colours for what happens to a file, and the words for it
    review.py    "before it starts": what will happen in each folder, and where replaced and deleted files go
    live.py      Run: a sync while it runs, and what became of each file (no Qt)
    foot.py      ...how far all of it is: the bar, the speed, Pause and Cancel
    saved.py     the saved syncs
    leave_out.py what takes no part

What differs and what to do about it is worked out in services/sync/.
"""
