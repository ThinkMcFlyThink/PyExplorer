"""
The Duplicates utility: copies of folders (and merging them into one) and duplicate files.

    tab.py          the utility: places to look in, reading them, the Folders / Files / Merge pages
    folders_page.py the biggest matching folders (services/duplicates.find_folder_matches)
    files_page.py   duplicate files: three passes, ticks, preview
    merge_page.py   copies of one folder side by side: what to keep, a table and a treemap
    common.py       the theme's colours for it, the test-build notice, small shared widgets

The finding and planning is services/duplicates.py (no Qt).
"""
