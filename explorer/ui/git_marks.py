"""
Git in the window. (services/git.py finds out; here is what it looks like.)

    branch_note(tab)        the branch, at the end of the address bar (ui/breadcrumb.py) - and its menu
    tip(ctx, entry, mark)   what a file's mark means, in words (ui/badges.py draws the marks)
    changes_place(tab)      the bar above the files while only the changes are shown (ui/place_bar.py)
    keep_up(ctx)            once a second: the repositories on show are asked again when it is time
"""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu

from ..services.git import CONFLICT, IGNORED, MODIFIED, NEW
from .breadcrumb import Note

_FILE = {MODIFIED: "Changed since the last commit", NEW: "New: not in Git yet", IGNORED: "Ignored by Git",
         CONFLICT: "In conflict: changed on both sides"}
_FOLDER = {**_FILE, MODIFIED: "Something in it changed since the last commit", CONFLICT: "Something in it is in conflict"}


def tip(ctx, entry, mark: str) -> str:
    staged = ctx.git.is_staged(entry.name, entry.parent or "")
    if staged and mark == NEW:
        return "New: will be in the next commit"
    return (_FOLDER if entry.is_dir else _FILE)[mark] + (" (staged)" if staged else "")


def branch_note(tab) -> Optional[Note]:
    repo = tab.ctx.git.repo_of(tab.path)
    if repo is None or not tab.ctx.settings.get("git.branch", True):
        return None
    return Note("branch", repo.name, repo.counts, repo.summary, lambda pos: _menu(tab).exec(pos))


def _menu(tab) -> QMenu:
    ctx, menu = tab.ctx, QMenu(tab)
    repo = ctx.git.repo_of(tab.path)
    ctx.actions.sync_checks()
    menu.addAction(ctx.actions.qaction("view.changes_only"))
    menu.addSeparator()
    if repo is not None:
        top = menu.addAction(ctx.icons.symbol("up"), "Go to the top of the repository")
        top.triggered.connect(lambda: tab.navigate(repo.root))
        top.setEnabled(repo.root != tab.path)
        if repo.branch:
            menu.addAction(ctx.icons.symbol("copy"), "Copy the branch's name").triggered.connect(
                lambda: ctx.commands.copy_text(repo.branch))
    menu.addSeparator()
    menu.addAction(ctx.icons.symbol("settings"), "Settings…").triggered.connect(lambda: ctx.commands.open_settings("git"))
    return menu


def changes_place(tab):
    from .place_bar import Place, PlaceButton
    repo = tab.ctx.git.repo_of(tab.path)
    return Place("changes", "Only what changed is shown. In the whole repository: " + (repo.what_changed if repo else "…") + ".", [
        PlaceButton("Show everything", lambda: tab.set_changes_only(False), False, "Show all the files again")])


def folders_on_show(ctx) -> List[str]:
    out = []
    for panel in ctx.main.panel_area.panels:
        tab = panel.active_tab
        if tab is not None and not tab.is_utility and tab.isVisible():
            out.append(tab.path)
            out += tab.qmodel.loaded_folders()                 # (opened in the tree)
    return out


def keep_up(ctx) -> None:
    if ctx.settings.get("git.enabled", True) and ctx.main.isVisible() and not ctx.main.isMinimized():
        ctx.git.keep_up(folders_on_show(ctx), lazily=ctx.app.applicationState() != Qt.ApplicationState.ApplicationActive)
