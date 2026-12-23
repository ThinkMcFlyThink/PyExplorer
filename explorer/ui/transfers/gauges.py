"""
What shows how a transfer is going, in the Transfers window and at the foot of a sync:

    WorkBar      a bar with two layers: what is copied, and over it what was read back and checked
    SpeedPlot    the speed over time, a curve for each of the two
    fill_row     a row of a list, filled as far as the file in it is copied (or checked)

Copying is the theme's accent, checking its green, everywhere (phase_colours). Without verification there is
nothing to check, and only the first is seen.

The plot has straight lines between the samples, or a smooth curve (Settings -> Utilities -> Transfers -> Speed graph): a
monotone cubic (Fritsch-Carlson). It bends between the samples but never overshoots them, so it never dips
below zero or above the peak, and the shading under it always reaches down to the bottom.
"""
from __future__ import annotations

import math
from typing import Dict, List, NamedTuple, Sequence, Tuple

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core.formatting import human_size
from ..themes import mix, per_palette


class Phase(NamedTuple):
    edge: str                      # the line that moves, and the bar
    fill: str                      # the row behind it


@per_palette
def phase_colours(pal: Dict[str, str]) -> Tuple[Phase, Phase]:
    """(copying, checking)"""
    bg, accent, ok = pal.get("bg", "#1e1e1e"), pal.get("accent", "#3d8ee6"), pal.get("ok", "#8bc34a")
    return Phase(accent, mix(bg, accent, 0.42)), Phase(ok, mix(bg, ok, 0.38))


def fill_row(p: QPainter, rect: QRect, pal: Dict[str, str], copied: float, checked: float = 0.0) -> None:
    """``rect``: the whole row. Checking sweeps over what is copied."""
    for (edge, fill), part in zip(phase_colours(pal), (copied, checked)):
        if part <= 0:
            continue
        width = int(rect.width() * min(1.0, part))
        p.fillRect(QRect(rect.left(), rect.top(), width, rect.height()), QColor(fill))
        if part < 1 or edge == pal.get("ok"):
            p.fillRect(QRect(rect.left() + max(0, width - 2), rect.top(), 2, rect.height()), QColor(edge))


class WorkBar(QWidget):
    HEIGHT = 10

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.copied = self.checked = 0.0
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Progress")

    def show_work(self, copied: float, checked: float = 0.0) -> None:
        if (copied, checked) != (self.copied, self.checked):
            self.copied, self.checked = copied, checked
            self.update()

    def paintEvent(self, event) -> None:
        pal = self.ctx.theme.palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 3, 3)
        p.setClipPath(shape)
        p.fillRect(self.rect(), QColor(pal.get("surface2", "#353940")))
        for phase, part in zip(phase_colours(pal), (self.copied, self.checked)):
            p.fillRect(QRectF(0, 0, self.width() * max(0.0, min(1.0, part)), self.height()), QColor(phase.edge))


def clean_samples(samples: Sequence[Sequence[float]]) -> List[Tuple[float, float, float]]:
    """(seconds, bytes per second copied, checked): only finite ones, speeds never below zero, times always
    increasing. A sample with a negative speed (bytes taken back after a failed file) or one at the same time as
    the one before folded the outline back on itself, and the shading had holes."""
    out: List[Tuple[float, float, float]] = []
    for at, copied, *checked in samples:
        found = (at, max(0.0, copied), max(0.0, checked[0] if checked else 0.0))
        if all(map(math.isfinite, found)) and not (out and at <= out[-1][0]):
            out.append(found)
    return out


def monotone_path(points: List[QPointF]) -> QPainterPath:
    """A smooth curve through ``points`` (x increasing) that never overshoots them."""
    path = QPainterPath(points[0])
    n = len(points)
    if n < 3:
        for pt in points[1:]:
            path.lineTo(pt)
        return path
    xs = [pt.x() for pt in points]
    ys = [pt.y() for pt in points]
    d = [(ys[i + 1] - ys[i]) / ((xs[i + 1] - xs[i]) or 1e-9) for i in range(n - 1)]
    m = [d[0]] + [0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2 for i in range(1, n - 1)] + [d[-1]]
    for i in range(n - 1):                       # Fritsch-Carlson: keep each piece monotone
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        if a < 0:
            m[i] = 0.0
        if b < 0:
            m[i + 1] = 0.0
        size = a * a + b * b
        if size > 9:
            tau = 3 / math.sqrt(size)
            m[i], m[i + 1] = tau * a * d[i], tau * b * d[i]
    for i in range(n - 1):
        h = xs[i + 1] - xs[i]
        path.cubicTo(QPointF(xs[i] + h / 3, ys[i] + m[i] * h / 3),
                     QPointF(xs[i + 1] - h / 3, ys[i + 1] - m[i + 1] * h / 3), points[i + 1])
    return path


class SpeedPlot(QWidget):
    EMPTY = "Speed appears here while copying"

    def __init__(self, ctx, parent=None, shows_now: bool = False) -> None:
        """``shows_now``: the speed just now is written in the corner, instead of the average."""
        super().__init__(parent)
        self.ctx = ctx
        self.samples: List[Sequence[float]] = []              # (seconds, bytes per second copied, checked)
        self.average = 0.0
        self.now = ""
        self.empty = self.EMPTY                               # (said until there is something to draw)
        self._shows_now = shows_now
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(64)

    def set_samples(self, samples: Sequence[Sequence[float]], average: float = 0.0, now: str = "") -> None:
        # (Told apart by the last one: comparing hundreds of them took as long as drawing them.)
        if len(samples) != len(self.samples) or samples and samples[-1] != self.samples[-1] or \
                average != self.average or now != self.now:
            self.samples, self.average, self.now = list(samples), average, now
            self.update()

    def paintEvent(self, event) -> None:
        pal = self.ctx.theme.palette
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(pal.get("border", "#555555")), 1))
        p.setBrush(QColor(pal.get("bg", "#202020")))
        p.drawRoundedRect(r, 4, 4)
        dim = QColor(pal.get("fg_dim", "#888888"))
        samples = clean_samples(self.samples)
        if len(samples) < 2:
            p.setPen(dim)
            p.drawText(r.adjusted(4, 0, -4, 0), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.empty)
            return
        peak = max(max(copied, checked) for _at, copied, checked in samples)
        plot = r.adjusted(2, 16, -2, -2)
        copying, checking = phase_colours(pal)
        checks = any(checked for _at, _copied, checked in samples)
        self._curve(p, plot, [(at, copied) for at, copied, _checked in samples], peak or 1.0, copying.edge)
        if checks:
            self._curve(p, plot, [(at, checked) for at, _copied, checked in samples], peak or 1.0, checking.edge)
        if self.average > 0:                                  # dashed line at the average
            y = plot.bottom() - min(1.0, self.average / (peak or 1.0)) * plot.height()
            p.setPen(QPen(dim, 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        self._words(p, r.adjusted(6, 1, -6, 0), pal, peak, checks)

    def _curve(self, p: QPainter, plot: QRectF, points: List[Tuple[float, float]], top: float, colour: str) -> None:
        start, end = points[0][0], points[-1][0]
        span = (end - start) or 1.0
        at = [QPointF(plot.left() + (t - start) / span * plot.width(), plot.bottom() - v / top * plot.height()) for t, v in points]
        if self.ctx.settings.get("transfers.plot", "smooth") == "smooth":
            line = monotone_path(at)
        else:
            line = QPainterPath(at[0])
            for point in at[1:]:
                line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(QPointF(at[-1].x(), plot.bottom()))          # down to the bottom...
        area.lineTo(QPointF(at[0].x(), plot.bottom()))           # ...along it, and back up
        area.closeSubpath()
        area.setFillRule(Qt.FillRule.WindingFill)
        fill = QColor(colour)
        fill.setAlphaF(0.25)
        p.save()
        p.setClipRect(plot.adjusted(-1, -1, 1, 1))
        p.fillPath(area, fill)
        p.setPen(QPen(QColor(colour), 1.5))
        # No brush for the line: the background brush (left from the frame) made drawPath() fill the
        # open curve - closed by a straight line from its first point to its last - over the shading.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        p.restore()

    def _words(self, p: QPainter, r: QRectF, pal: Dict[str, str], peak: float, checks: bool) -> None:
        dim = QColor(pal.get("fg_dim", "#888888"))
        font = p.font()
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.85))
        p.setFont(font)
        x, metrics = r.left(), p.fontMetrics()
        words = [(phase.edge, "■ ", word) for phase, word in zip(phase_colours(pal), ("copying", "checking"))] if checks else []
        for colour, square, word in words + [("", "", f"peak {human_size(peak)}/s")] * (not self._shows_now):
            for text, ink in ((square, QColor(colour)), (word + "   ", dim)):
                p.setPen(ink)
                p.drawText(QPointF(x, r.top() + metrics.ascent() + 1), text)
                x += metrics.horizontalAdvance(text)
        right = self.now if self._shows_now else f"- - average {human_size(self.average)}/s" if self.average > 0 else ""
        p.setPen(QColor(pal.get("fg", "#dddddd")) if self._shows_now else dim)
        p.drawText(r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, right)
