"""CompressTab - the Compress panel as a utility tab. Shaded like a progress bar
while an archive is being made (TabBar.paintEvent reads ``progress``)."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QVBoxLayout

from ..utility.base import UtilityTab


class CompressTab(UtilityTab):
    KIND = "compress"
    TITLE = "Compress"
    SHAPE = "archive"

    def __init__(self, panel, ctx, state: Optional[dict] = None) -> None:
        super().__init__(panel, ctx, state)
        self.header.hide()                       # the panel has its own bar
        ctx.compress_ui.adopt_tab(self)

    def build(self, body: QVBoxLayout) -> None:
        self._body = body

    def set_panel(self, panel) -> None:
        self._body.addWidget(panel)
        panel.show()

    @property
    def progress(self) -> Optional[float]:
        return self.ctx.compress_ui.overall() if getattr(self.ctx, "compress_ui", None) else None

    @property
    def title(self) -> str:
        p = self.progress
        return self.TITLE if p is None else f"{self.TITLE} {p * 100:.0f} %"

    def shutdown(self) -> None:
        if getattr(self.ctx, "compress_ui", None):
            self.ctx.compress_ui.tab_closing(self)
        super().shutdown()
