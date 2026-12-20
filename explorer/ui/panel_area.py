"""
PanelArea - the panels (each a tab bar with its tabs), laid out as you like:
one, two side by side, a 2 × 2 grid, or any mix of splits (as in Terminator).

    split_panel(panel, "right" | "down")   cut a panel in two; the new half shows the same folder
    close_panel(panel)                     its tabs move to the panel used before it
    set_layout("single" | "columns2" | "rows2" | "columns3" | "grid4" | "main_side2")
    toggle_split()                         F3: one panel <-> two (the current tab moves right),
                                           and from several panels back to one

How it is built: a tree of QSplitters. Each split either adds a panel to the
splitter it is in (same direction) or puts a new splitter, turned the other
way, in its place. Closing a panel collapses splitters left with one child.

"The other panel" (Copy to other panel, F5-style commands, "Move tab to other
panel") is the panel you used last before this one; F6 goes round them all.
The active panel is whichever contains the keyboard focus; with more than one
panel it has an outline in the theme's accent.

When panels are put together (closing one, fewer panels, back to one), their
tabs move along - and a folder tab whose folder is already open there is not
added twice.

cover(widget) shows something in their place (Sync): they stay as they are
underneath, and are back with uncover(), or as soon as one of them is used.

Saved with the session as a tree: {"o": "h"|"v", "sizes": [...], "children": [... | {"panel": n}]}.
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QSplitter, QVBoxLayout, QWidget

from ..core.events import Topics
from .panel import FilePanel

H, V = Qt.Orientation.Horizontal, Qt.Orientation.Vertical

# id -> (label, tree of "P" leaves). ("h"|"v", [children...]); "P" = a panel.
LAYOUTS = {
    "single": ("One panel", "P"),
    "columns2": ("Two side by side", ("h", ["P", "P"])),
    "rows2": ("Two, one above the other", ("v", ["P", "P"])),
    "columns3": ("Three side by side", ("h", ["P", "P", "P"])),
    "grid4": ("Four (2 × 2)", ("h", [("v", ["P", "P"]), ("v", ["P", "P"])])),
    "main_side2": ("One big, two on the right", ("h", ["P", ("v", ["P", "P"])])),
}


def _leaves(spec) -> int:
    return 1 if spec == "P" else sum(_leaves(c) for c in spec[1])


class PanelArea(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.splitter = self._new_splitter(H)        # the root of the tree
        layout.addWidget(self.splitter)
        self.panels: List[FilePanel] = []            # in reading order: left to right, top to bottom
        self.active_panel: Optional[FilePanel] = None
        self._recent: List[FilePanel] = []           # most recently active first
        self.covered_by: Optional[QWidget] = None    # what is shown in place of the panels
        first = self._make_panel()
        self.splitter.addWidget(first)
        self._reindex()
        self.active_panel = first
        QApplication.instance().focusChanged.connect(self._on_focus_changed)

    # ==================================================================
    # Pieces
    # ==================================================================
    def _new_splitter(self, orientation) -> QSplitter:
        splitter = QSplitter(orientation)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)                   # a 1px line; Qt still gives it a wider grab area
        return splitter

    def _make_panel(self) -> FilePanel:
        return FilePanel(self.ctx, self)

    def _reindex(self) -> None:
        """self.panels = the panels in the tree, in reading order."""
        found: List[FilePanel] = []

        def walk(widget) -> None:
            if isinstance(widget, FilePanel):
                found.append(widget)
            elif isinstance(widget, QSplitter):
                for i in range(widget.count()):
                    walk(widget.widget(i))
        walk(self.splitter)
        self.panels = found
        self._recent = [p for p in self._recent if p in found]
        for p in found:
            p.set_highlight(p is self.active_panel, self.is_split)
        if getattr(self.ctx, "actions", None) is not None:
            self.ctx.actions.sync_checks()            # (Split view's tick follows the number of panels)

    @staticmethod
    def _folder_of(tab) -> str:
        return "" if getattr(tab, "is_utility", False) else getattr(tab, "path", "")

    def _merge_tabs(self, source: FilePanel, heir: FilePanel, current=None) -> None:
        """Move every tab of ``source`` to ``heir``. A folder tab whose folder ``heir`` already
        shows is closed instead (the one already there is kept, and selected if ``current``)."""
        open_folders = {self._folder_of(t): t for t in heir.tabs if self._folder_of(t)}
        for tab in list(source.tabs):
            source.take_tab(tab)
            folder = self._folder_of(tab)
            twin = open_folders.get(folder) if folder else None
            if twin is not None:
                tab.shutdown()
                tab.deleteLater()
                if tab is current:
                    heir.activate(heir.tab_widget.indexOf(twin), focus=False)
                continue
            heir.add_existing(tab, activate=tab is current)
            if folder:
                open_folders[folder] = tab

    def merge_duplicates(self, panel: FilePanel) -> None:
        """Close the folder tabs of ``panel`` that show a folder an earlier tab already shows."""
        seen = {}
        current = panel.active_tab
        for tab in list(panel.tabs):
            folder = self._folder_of(tab)
            if not folder:
                continue
            if folder in seen:
                keep = seen[folder]
                panel.take_tab(tab)
                tab.shutdown()
                tab.deleteLater()
                if tab is current:
                    panel.activate(panel.tab_widget.indexOf(keep), focus=False)
            else:
                seen[folder] = tab

    @property
    def is_split(self) -> bool:
        return len(self.panels) > 1

    def other_panel(self, panel: Optional[FilePanel] = None) -> Optional[FilePanel]:
        """The panel used last before ``panel`` (with two panels: simply the other one)."""
        panel = panel or self.active_panel
        for p in self._recent:
            if p is not panel and p in self.panels:
                return p
        return next((p for p in self.panels if p is not panel), None)

    def next_panel(self, panel: Optional[FilePanel] = None) -> Optional[FilePanel]:
        """F6: the next panel in reading order (round)."""
        panel = panel or self.active_panel
        if len(self.panels) < 2 or panel not in self.panels:
            return None
        return self.panels[(self.panels.index(panel) + 1) % len(self.panels)]

    def _on_focus_changed(self, old, new) -> None:
        widget = new
        while widget is not None:
            if isinstance(widget, FilePanel) and widget in self.panels:
                self.set_active(widget)
                return
            widget = widget.parentWidget()

    def set_active(self, panel: FilePanel, force_event: bool = False) -> None:
        self.uncover(focus=False)                    # (a folder opened from the sidebar, a new tab...)
        changed = panel is not self.active_panel
        self.active_panel = panel
        if panel in self._recent:
            self._recent.remove(panel)
        self._recent.insert(0, panel)
        for p in self.panels:
            p.set_highlight(p is panel, self.is_split)
        if (changed or force_event) and panel.active_tab is not None:
            tab = panel.active_tab
            self.ctx.bus.publish(Topics.ACTIVE_LOCATION_CHANGED, path=tab.path, tab=tab)
            self.ctx.bus.publish(Topics.SELECTION_CHANGED, tab=tab)

    def cover(self, widget: QWidget) -> None:
        if self.covered_by is not None and self.covered_by is not widget:
            self.covered_by.hide()
        self.covered_by = widget
        if widget.parentWidget() is not self:
            self.layout().addWidget(widget)
        self.splitter.hide()
        widget.show()

    def uncover(self, focus: bool = True) -> None:
        cover, self.covered_by = self.covered_by, None
        if cover is None:
            return
        cover.hide()
        self.splitter.show()
        if focus and self.active_panel is not None:
            self._focus(self.active_panel)

    def _focus(self, panel: FilePanel) -> None:
        panel.set_active_panel(force_event=True)
        if panel.active_tab:
            panel.active_tab.focus_view()

    # ==================================================================
    # Splitting and closing
    # ==================================================================
    def split_panel(self, panel: Optional[FilePanel] = None, direction: str = "right",
                    state: Optional[dict] = None, focus: bool = True) -> FilePanel:
        """Cut ``panel`` in two: the new panel goes to its right or below it, and opens a tab in
        the same folder (or ``state``)."""
        panel = panel or self.active_panel or self.panels[0]
        orientation = H if direction == "right" else V
        parent = panel.parentWidget()
        new = self._make_panel()
        if isinstance(parent, QSplitter):
            index = parent.indexOf(panel)
            sizes = parent.sizes()
            if parent.orientation() == orientation or parent.count() == 1:
                parent.setOrientation(orientation)
                parent.insertWidget(index + 1, new)
                half = max(1, sizes[index] // 2) if sizes else 1
                sizes[index:index + 1] = [half, half] if sizes else [1, 1]
                parent.setSizes(sizes)
            else:
                sub = self._new_splitter(orientation)
                parent.replaceWidget(index, sub)          # (takes the panel out)
                sub.addWidget(panel)
                sub.addWidget(new)
                panel.show()
                parent.setSizes(sizes)
                sub.setSizes([1, 1])
        self._reindex()
        tab = panel.active_tab
        if state is None:
            state = {"path": tab.path} if tab is not None and not getattr(tab, "is_utility", False) else None
        new.open_tab(state=state, activate=True)
        if focus:
            self._focus(new)
        return new

    def close_panel(self, panel: Optional[FilePanel] = None) -> None:
        """Close a panel; its tabs move to the panel used before it."""
        panel = panel or self.active_panel
        if panel not in self.panels or len(self.panels) == 1:
            return
        heir = self.other_panel(panel)
        was_active = panel is self.active_panel
        self._merge_tabs(panel, heir, panel.active_tab if was_active else None)
        self._detach(panel)
        panel.deleteLater()
        self._reindex()
        if was_active:
            self.active_panel = None
            self._focus(heir)

    def _detach(self, panel: FilePanel) -> None:
        """Take ``panel`` out of the tree, collapsing splitters left with one child."""
        parent = panel.parentWidget()
        panel.hide()
        panel.setParent(None)
        self._collapse(parent)

    def _collapse(self, splitter) -> None:
        while isinstance(splitter, QSplitter) and splitter is not self.splitter and splitter.count() == 1:
            child = splitter.widget(0)
            grand = splitter.parentWidget()
            if not isinstance(grand, QSplitter):
                break
            index = grand.indexOf(splitter)
            sizes = grand.sizes()
            grand.replaceWidget(index, child)
            child.show()
            grand.setSizes(sizes)
            splitter.deleteLater()
            splitter = grand
        root = self.splitter
        if root.count() == 1 and isinstance(root.widget(0), QSplitter):   # root holds one splitter: lift it
            inner = root.widget(0)
            sizes = inner.sizes()
            root.setOrientation(inner.orientation())
            children = [inner.widget(i) for i in range(inner.count())]
            for child in children:
                root.addWidget(child)
                child.show()
            inner.setParent(None)
            inner.deleteLater()
            root.setSizes(sizes)

    # ==================================================================
    # Ready-made layouts
    # ==================================================================
    def set_layout(self, name: str) -> None:
        """Arrange the panels as one of LAYOUTS. Panels are kept in reading order; extra ones are
        closed (their tabs go to the last kept panel); new ones open the current folder."""
        spec = LAYOUTS.get(name, LAYOUTS["single"])[1]
        wanted = _leaves(spec)
        active = self.active_panel
        tab = active.active_tab if active is not None else None
        folder = {"path": tab.path} if tab is not None and not getattr(tab, "is_utility", False) else None
        keep = list(self.panels[:wanted])
        heir = keep[-1]
        for extra in self.panels[wanted:]:
            self._merge_tabs(extra, heir, tab)
        for extra in self.panels[wanted:]:
            extra.hide()
            extra.setParent(None)
            extra.deleteLater()
        while len(keep) < wanted:
            new = self._make_panel()
            new.open_tab(state=folder, activate=True)
            keep.append(new)
        for p in keep:                                 # out of the old tree...
            p.setParent(None)
        old_root = self.splitter
        pool = list(keep)

        def build(node, splitter: QSplitter) -> None:
            for child in node[1]:
                if child == "P":
                    panel = pool.pop(0)
                    splitter.addWidget(panel)
                    panel.show()
                else:
                    sub = self._new_splitter(H if child[0] == "h" else V)
                    splitter.addWidget(sub)
                    build(child, sub)
            splitter.setSizes([1] * splitter.count())

        root = self._new_splitter(H if spec == "P" or spec[0] == "h" else V)
        if spec == "P":
            panel = pool.pop(0)
            root.addWidget(panel)
            panel.show()
        else:
            build(spec, root)
        self.layout().replaceWidget(old_root, root)
        old_root.setParent(None)
        old_root.deleteLater()
        self.splitter = root
        self._reindex()
        if wanted == 1:
            self.merge_duplicates(self.panels[0])     # back to one: one tab per folder
        target = active if active in self.panels else heir if heir in self.panels else self.panels[0]
        self.active_panel = None
        self._focus(target)

    def layout_name(self) -> str:
        """Which of LAYOUTS the panels are in now ("" for a layout of your own)."""
        mine = self._tree(self.splitter)

        def shape(node):
            return "P" if "panel" in node else (node["o"], [shape(c) for c in node["children"]])
        current = shape(mine)
        if isinstance(current, tuple) and len(current[1]) == 1:
            current = current[1][0]
        for name, (_label, spec) in LAYOUTS.items():
            if spec == current:
                return name
        return ""

    # -- F3 (and the old two-panel commands) -------------------------------------------------
    def toggle_split(self) -> None:
        if self.is_split:
            self.unsplit()
        else:
            self.split()

    def split(self) -> None:
        """F3 from one panel: a panel on the right, and the CURRENT tab moves into it (if it was
        the only tab, the left side keeps a tab in the same folder)."""
        if self.is_split:
            return
        left = self.panels[0]
        tab = left.active_tab
        right = self._make_panel()
        self.splitter.setOrientation(H)
        self.splitter.addWidget(right)
        self._reindex()
        if tab is not None:
            if len(left.tabs) == 1:
                left.open_tab(state={"path": tab.path}, activate=False)
            left.move_tab_to_panel(tab, right)
        else:
            right.open_tab(None)
        self.splitter.setSizes([1, 1])
        self._focus(right)

    def unsplit(self) -> None:
        """Back to one panel: every tab moves into the first panel."""
        if not self.is_split:
            return
        current = self.active_panel.active_tab if self.active_panel else None
        self.set_layout("single")
        first = self.panels[0]
        self.merge_duplicates(first)                  # (splitting made copies of the same folder)
        if current is not None and first.tab_widget.indexOf(current) >= 0:
            first.activate(first.tab_widget.indexOf(current))

    def remove_panel(self, panel: FilePanel) -> None:
        """(Older name.) Close a panel AND its tabs."""
        if panel not in self.panels or len(self.panels) == 1:
            return
        for tab in panel.tabs:
            panel.take_tab(tab)
            tab.shutdown()
            tab.deleteLater()
        self._detach(panel)
        panel.deleteLater()
        self._reindex()
        self.active_panel = None
        self.set_active(self.panels[0], force_event=True)

    # ==================================================================
    # Session
    # ==================================================================
    def _tree(self, widget) -> dict:
        if isinstance(widget, FilePanel):
            return {"panel": self.panels.index(widget)}
        return {"o": "h" if widget.orientation() == H else "v", "sizes": widget.sizes(),
                "children": [self._tree(widget.widget(i)) for i in range(widget.count())]}

    def get_state(self) -> dict:
        return {
            "split": self.is_split,
            "active_panel": self.panels.index(self.active_panel) if self.active_panel in self.panels else 0,
            "layout": self._tree(self.splitter),
            "panels": [p.get_state() for p in self.panels],
        }

    def restore(self, state: Optional[dict]) -> None:
        state = state or {}
        panels_state = state.get("panels") or [{}]
        tree = state.get("layout")
        if not tree:                                   # older sessions: one panel, or two side by side
            tree = {"o": "h", "sizes": state.get("split_sizes") or [1, 1],
                    "children": [{"panel": 0}] + ([{"panel": 1}] if state.get("split") and len(panels_state) > 1
                                                  else [])}
        first = self.panels[0]
        made: dict = {}

        def panel_for(n: int) -> FilePanel:
            if n == 0:
                panel = first
            else:
                panel = self._make_panel()
            made[n] = panel
            return panel

        def build(node, splitter: QSplitter) -> None:
            splitter.setOrientation(H if node.get("o", "h") == "h" else V)
            for child in node.get("children", []):
                if "panel" in child:
                    n = int(child["panel"])
                    if n in made or n >= len(panels_state):
                        continue
                    panel = panel_for(n)
                    splitter.addWidget(panel)
                    panel.show()
                else:
                    sub = self._new_splitter(H)
                    splitter.addWidget(sub)
                    build(child, sub)
            sizes = node.get("sizes") or []
            if len(sizes) == splitter.count():
                splitter.setSizes([int(s) for s in sizes])

        if "panel" in tree:
            tree = {"o": "h", "children": [tree]}
        first.setParent(None)
        build(tree, self.splitter)
        if first.parentWidget() is None:               # (a broken tree without panel 0)
            self.splitter.insertWidget(0, first)
            made[0] = first
        for n, panel in sorted(made.items()):
            panel.restore(panels_state[n] if n < len(panels_state) else {})
        for splitter in self.splitter.findChildren(QSplitter):     # drop empty branches
            if splitter.count() == 0:
                splitter.setParent(None)
                splitter.deleteLater()
        self._reindex()
        idx = int(state.get("active_panel", 0) or 0)
        target = self.panels[min(idx, len(self.panels) - 1)]
        self.active_panel = None
        self._focus(target)
