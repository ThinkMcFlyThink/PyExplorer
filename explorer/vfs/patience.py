"""
How long to wait for a server that says nothing (Settings -> Network -> Give up on a silent server after).

    timeout=seconds(15)          15 is what suits this kind of server, unless the user chose a time
"""
from __future__ import annotations

_chosen = 0


def configure(chosen: int) -> None:
    """0: as suits each kind. (Connections that are open already keep theirs.)"""
    global _chosen
    _chosen = max(0, int(chosen or 0))


def seconds(usual: int) -> int:
    return _chosen or usual
