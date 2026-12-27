"""Design-system stylesheet loader for the offline travel handbook (行程总规划.html).

Raw CSS lives in ordered modular sheets under ``assets/handbook_css/`` (Matcha & Coral Holiday
Gallery system: ``00-tokens.css`` .. ``99-print.css``) assembled in deterministic filename order
to preserve exact cascade semantics while keeping ``render_handbook_css()`` and
``_CSS_TEMPLATE`` 100% backward-compatible.
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_CSS_DIR = _ASSETS_DIR / "handbook_css"
_CSS_PATH = _ASSETS_DIR / "handbook.css"
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _safe_hex(val: Any) -> str:
    if isinstance(val, str):
        s = val.strip()
        if _HEX_COLOR_RE.fullmatch(s):
            return s
    return ""


def _load_css_template() -> str:
    if _CSS_DIR.is_dir():
        parts = sorted(_CSS_DIR.glob("*.css"))
        if parts:
            return "".join(p.read_text(encoding="utf-8") for p in parts)
    return _CSS_PATH.read_text(encoding="utf-8")


_CSS_TEMPLATE = _load_css_template()


def _build_theme_override_css(theme_override: dict[str, Any] | None) -> str:
    if not isinstance(theme_override, dict) or not theme_override:
        return ""
    rules: list[str] = []
    p = _safe_hex(theme_override.get("primary"))
    if p:
        rules.extend([
            f"--primary:{p}",
            f"--matcha:{p}",
            f"--matcha-deep:{p}",
            f"--btn-primary:{p}",
            f"--done:{p}",
            f"--next-grad:linear-gradient(135deg,{p} 0%,{p} 100%)",
        ])
    a = _safe_hex(theme_override.get("accent"))
    if a:
        rules.extend([
            f"--accent:{a}",
            f"--coral:{a}",
            f"--coral-hover:{a}",
            f"--meal:{a}",
            f"--next-done-grad:linear-gradient(135deg,{a} 0%,{a} 100%)",
        ])
    for key, var in (
        ("paper", "--bg"),
        ("surface", "--surface"),
        ("surface_soft", "--surface-2"),
        ("ink", "--ink"),
        ("ink_soft", "--ink-2"),
        ("muted", "--muted"),
        ("hairline", "--hairline"),
        ("accent_soft", "--accent-soft"),
    ):
        hx = _safe_hex(theme_override.get(key))
        if hx:
            rules.append(f"{var}:{hx}")
    if not rules:
        return ""
    return f"\n@media screen{{html[data-theme='light']{{{';'.join(rules)};}}}}\n"


def render_handbook_css(
    p_primary: str,
    p_accent: str,
    font_css: str,
    *,
    theme_override: dict[str, Any] | None = None,
) -> str:
    css = (
        _CSS_TEMPLATE
        .replace("__FONT_CSS__", font_css)
        .replace("__PRIMARY__", p_primary)
        .replace("__ACCENT__", p_accent)
    )
    override_block = _build_theme_override_css(theme_override)
    return css + override_block if override_block else css
