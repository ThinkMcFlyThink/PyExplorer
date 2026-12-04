"""SpeedPlot - a small area chart of a transfer's speed over time, in the theme's accent.

Straight lines between the samples, or a smooth curve (Settings -> Transfers -> Speed
graph). The shading under it always reaches the bottom (it used to stop at a straight line
from the first sample to the last: the line was drawn with the frame's brush still set). The curve is a monotone cubic (Fritsch-Carlson): it bends between the samples
but never overshoots them, so it never dips below zero or above the peak, and the
shading under it always reaches down to the bottom.
"""
from __future__ import annotations

import math
from typing import List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core.formatting import human_size


def clean_samples(samples: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Only finite samples, speeds never below zero, times always increasing. A sample with
    a negative speed (bytes taken back after a failed file) or one at the same time as the
    one before folded the outline back on itself, and the shading had holes."""
    out: List[Tuple[float, float]] = []
    for t, v in samples:
        if not (math.isfinite(t) and math.isfinite(v)):
            continue
        if out and t <= out[-1][0]:
            continue
        out.append((t, max(0.0, v)))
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
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.samples: List[Tuple[float, float]] = []      # (seconds, bytes per second)
        self.average = 0.0
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(64)

    def set_samples(self, samples: List[Tuple[float, float]], average: float) -> None:
        if samples != self.samples or average != self.average:
            self.samples = list(samples)
            self.average = average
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
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Speed appears here while copying")
            return
        top = max(v for _, v in samples) or 1.0
        t0, t1 = samples[0][0], samples[-1][0]
        span = (t1 - t0) or 1.0
        plot = r.adjusted(2, 14, -2, -2)

        def pt(t: float, v: float) -> QPointF:
            return QPointF(plot.left() + (t - t0) / span * plot.width(), plot.bottom() - v / top * plot.height())
        points = [pt(t, v) for t, v in samples]
        smooth = self.ctx.settings.get("transfers.plot", "smooth") == "smooth"
        if smooth:
            line = monotone_path(points)
        else:
            line = QPainterPath(points[0])
            for point in points[1:]:
                line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(QPointF(points[-1].x(), plot.bottom()))      # down to the bottom...
        area.lineTo(QPointF(points[0].x(), plot.bottom()))       # ...along it, and back up
        area.closeSubpath()
        area.setFillRule(Qt.FillRule.WindingFill)
        accent = QColor(pal.get("accent", "#3d8ee6"))
        fill = QColor(accent)
        fill.setAlphaF(0.25)
        p.save()
        p.setClipRect(plot.adjusted(-1, -1, 1, 1))
        p.fillPath(area, fill)
        p.setPen(QPen(accent, 1.5))
        # No brush for the line: the background brush (left from the frame) made drawPath() fill the
        # open curve - closed by a straight line from its first point to its last - over the shading.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        p.restore()
        if self.average > 0:                               # dashed line at the average
            y = plot.bottom() - min(1.0, self.average / top) * plot.height()
            pen = QPen(dim, 1, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(dim)
        font = p.font()
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.85))
        p.setFont(font)
        p.drawText(r.adjusted(6, 1, -6, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   f"peak {human_size(top)}/s")
        if self.average > 0:
            p.drawText(r.adjusted(6, 1, -6, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                       f"- - average {human_size(self.average)}/s")
