"""
File views: Details, Tree, Icons, List and Columns.

They are thin wrappers around Qt's own QTreeView / QListView, which already
draw only the visible rows (fast for 100,000+ items) and handle selection,
keyboard navigation and inline editing.

``base.ViewBehaviour`` adds what is common to all of ours: zoom, opening
items, context menus, headings of groups, type-to-filter, and keeping selection +
scroll position when the list refreshes. It is made of drag_box.py (the shaded box
that selects), dragging.py (dragging files, and where they would land) and
ui/eject_button.py. How an item looks is in delegate.py; list_items.py draws all
those of a list in one go (Details and Tree do that for their rows themselves).

To add a view mode: subclass one of the views (or write a new one using
ViewBehaviour) and add it to ``VIEW_TYPES`` in registry.py.
"""
