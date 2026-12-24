"""
Utility tabs: tools that open in a tab next to the folder tabs.

    create(kind, panel, ctx, state)    -> a new utility tab
    kinds()                            -> {"search": SearchTab, "rename": RenameTab, "history": HistoryTab, ...}

Adding a utility = write a UtilityTab subclass (see base.py) and add it to
``_REGISTRY`` below. The panel, the session and "reopen closed tab" handle
it from there: a saved tab state with {"utility": "<kind>"} is a utility tab.
"""
from __future__ import annotations

from typing import Dict, Optional

from .base import UtilityTab

_REGISTRY = {
    "search": ("explorer.ui.utility.search_tab", "SearchTab"),
    "rename": ("explorer.ui.utility.rename_tab", "RenameTab"),
    "history": ("explorer.ui.utility.history_tab", "HistoryTab"),
    "activity": ("explorer.ui.utility.activity_tab", "ActivityTab"),
    "transfers": ("explorer.ui.transfers.controller", "TransfersTab"),
    "compress": ("explorer.ui.compress.controller", "CompressTab"),
    "usage": ("explorer.ui.utility.usage_tab", "UsageTab"),
    "duplicates": ("explorer.ui.duplicates.tab", "DuplicatesTab"),
    "sync": ("explorer.ui.sync.tab", "SyncTab"),
    "checksums": ("explorer.ui.utility.checksums_tab", "ChecksumsTab"),
    "pods": ("explorer.ui.pods.tab", "PodsTab"),
    "settings": ("explorer.ui.settings.tab", "SettingsTab"),
}


def load(kind: str) -> type:
    """The class for one kind, imported on first use (startup stays fast)."""
    import importlib
    module, name = _REGISTRY[kind]
    return getattr(importlib.import_module(module), name)


def kinds() -> Dict[str, type]:
    """{kind: class} for every registered utility."""
    return {kind: load(kind) for kind in _REGISTRY}


def create(kind: str, panel, ctx, state: Optional[dict] = None) -> UtilityTab:
    if kind not in _REGISTRY:
        raise KeyError(f"Unknown utility: {kind}")
    return load(kind)(panel, ctx, state)


def is_utility_state(state: Optional[dict]) -> bool:
    return bool(state) and state.get("utility") in _REGISTRY


__all__ = ["UtilityTab", "create", "kinds", "is_utility_state"]
