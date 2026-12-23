"""
The drop-down for the order files are copied in (core/transfer_order.py): in Sync, for that sync, and in the transfer
window, for what is left of a transfer.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox

from ..core.transfer_order import AUTO, ORDERS


class OrderCombo(QComboBox):
    def __init__(self, parent=None, as_in_settings: bool = False) -> None:
        """``as_in_settings``: the first line is "" - whatever Settings says."""
        super().__init__(parent)
        self._usual = as_in_settings
        if as_in_settings:
            self.addItem("As in Settings", "")
        for key, order in ORDERS.items():
            self.addItem(order.label, key)
            self.setItemData(self.count() - 1, order.tip, Qt.ItemDataRole.ToolTipRole)

    def show_order(self, order: str, usual: str = AUTO) -> None:
        """``usual``: what Settings says."""
        if self._usual:
            text = f"As in Settings ({ORDERS.get(usual, ORDERS[AUTO]).label.lower()})"
            if self.itemText(0) != text:
                self.setItemText(0, text)
        at = max(0, self.findData(order))
        if at != self.currentIndex() and not self.view().isVisible():      # (somebody is choosing)
            self.setCurrentIndex(at)
