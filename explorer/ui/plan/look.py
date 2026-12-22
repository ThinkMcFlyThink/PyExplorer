"""The colours of what happens to a file, out of the theme (core/changes.py says which)."""
from __future__ import annotations

from typing import Dict

from ...core.changes import KINDS, SKIP
from ..themes import contrast, ensure_contrast, mix, per_palette


@per_palette
def kind_colours(pal: Dict[str, str], beside: str = "") -> Dict[str, str]:
    """For each kind the fill of a row (``kind``), what is written on it (``kind_ink``), and the colour itself
    for a mark on ``beside`` - the background, unless another one is given (``kind_line``)."""
    bg, fg = pal.get("bg", "#1e1e1e"), pal.get("fg", "#dddddd")
    out = {}
    for name, kind in KINDS.items():
        colour = pal.get(kind.colour) or fg
        share = 0.08 if name == SKIP else 0.23
        while share > 0.06 and contrast(fg, mix(bg, colour, share)) < 4.5:       # (themes with soft text: a fainter fill)
            share -= 0.01
        out[name] = mix(bg, colour, share)
        out[name + "_ink"] = ensure_contrast(mix(colour, fg, 0.55), out[name], 4.5, fg)
        out[name + "_line"] = ensure_contrast(colour, beside or bg, 3.0, fg)
    return out
