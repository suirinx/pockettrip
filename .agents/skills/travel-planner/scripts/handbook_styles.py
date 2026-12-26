"""Design-system stylesheet loader for the offline travel handbook (行程总规划.html).

Raw CSS lives in ``assets/handbook.css`` (Matcha & Coral Holiday Gallery system) so editors
and linters can inspect pure CSS directly while keeping ``render_handbook_css()`` and
``_CSS_TEMPLATE`` 100% backward-compatible.
"""
from __future__ import annotations

from pathlib import Path

_CSS_PATH = Path(__file__).resolve().parent.parent / "assets" / "handbook.css"
_CSS_TEMPLATE = _CSS_PATH.read_text(encoding="utf-8")


def render_handbook_css(p_primary: str, p_accent: str, font_css: str) -> str:
    return (
        _CSS_TEMPLATE
        .replace("__FONT_CSS__", font_css)
        .replace("__PRIMARY__", p_primary)
        .replace("__ACCENT__", p_accent)
    )
