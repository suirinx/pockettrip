"""Media deduplication, WebP encode caching, icons, fonts, and text helpers for handbook rendering."""
from __future__ import annotations

import base64
import hashlib
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re
import struct
from typing import Any

import PIL
from PIL import Image

from boundary import (
    CACHE_ROOT,
    TRIPS_ROOT,
    BoundaryError,
    assert_exact_file_target,
    assert_safe_output_subdir,
    is_within,
    real_path,
    sanitize_public_text,
    sanitize_public_url,
)
from io_primitives import atomic_write_bytes

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_VENDOR_LEAFLET = _ASSETS_DIR / "vendor" / "leaflet"
_FONTS_DIR = _ASSETS_DIR / "fonts"
_HB_JS_DIR = _ASSETS_DIR / "handbook_js"
_HB_JS_FILES = (
    "media.js",
    "i18n.js",
    "storage.js",
    "router.js",
    "clock.js",
    "checkin.js",
    "meal.js",
    "luggage.js",
    "ledger.js",
    "trip_pack.js",
    "rescue.js",
    "search.js",
    "imap.js",
    "progress.js",
    "poster.js",
    "timeline.js",
    "field_notes.js",
    "shopping.js",
    "pack_ui.js",
    "ledger_ui.js",
    "app.js",
)
_TRANSPARENT_GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
_PIL_VERSION = str(getattr(PIL, "__version__", "unknown"))


class _MediaStore:
    """Content-addressed SHA-256 table for lossless data-URI deduplication."""

    def __init__(self) -> None:
        self._by_sha: dict[str, str] = {}
        self._table: dict[str, str] = {}
        self._seq = 0

    def register(self, uri: str) -> str:
        s = str(uri or "").strip()
        if not s or not s.startswith("data:"):
            return ""
        digest = hashlib.sha256(s.encode("utf-8")).hexdigest()
        mid = self._by_sha.get(digest)
        if mid is None:
            self._seq += 1
            mid = f"m{self._seq}"
            self._by_sha[digest] = mid
            self._table[mid] = s
        return mid

    @property
    def table(self) -> dict[str, str]:
        return self._table


def _minify_inline_css(css: str) -> str:
    """Safely trim CSS block comments and redundant line whitespace without touching strings or url(...)."""
    out: list[str] = []
    i, n = 0, len(css)
    in_str: str | None = None
    while i < n:
        ch = css[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(css[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        # Preserve unquoted url(...) verbatim so embedded data URIs containing /* are never mangled
        if ch in ("u", "U") and css[i : i + 4].lower() == "url(":
            out.append(css[i : i + 4])
            i += 4
            while i < n and css[i].isspace():
                out.append(css[i])
                i += 1
            if i < n and css[i] in ('"', "'"):
                continue  # quoted url(...) handled by normal string state
            while i < n:
                u_ch = css[i]
                out.append(u_ch)
                if u_ch == "\\" and i + 1 < n:
                    out.append(css[i + 1])
                    i += 2
                    continue
                i += 1
                if u_ch == ")":
                    break
            continue
        if ch == "/" and i + 1 < n and css[i + 1] == "*":
            end = css.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        out.append(ch)
        i += 1
    raw_lines = "".join(out).splitlines()
    kept: list[str] = []
    prev_escaped = False
    for ln in raw_lines:
        if prev_escaped:
            kept.append(ln)
            prev_escaped = ln.endswith("\\")
            continue
        s = ln.strip()
        if s:
            kept.append(s)
            prev_escaped = s.endswith("\\")
        else:
            prev_escaped = False
    return "\n".join(kept)


_JS_REGEX_PREFIX_TOKENS = frozenset("=({[,;!?:&|+-*%^~<>")
_JS_REGEX_PREFIX_WORDS = frozenset(("return", "case", "throw", "typeof", "void", "delete", "in", "of", "else", "do"))


def _can_start_js_regex(line: str, pos: int) -> bool:
    k = pos - 1
    while k >= 0 and line[k].isspace():
        k -= 1
    if k < 0:
        return True
    ch = line[k]
    if ch in _JS_REGEX_PREFIX_TOKENS:
        return True
    if ch.isalnum() or ch in ("_", "$"):
        end = k + 1
        while k >= 0 and (line[k].isalnum() or line[k] in ("_", "$")):
            k -= 1
        return line[k + 1 : end] in _JS_REGEX_PREFIX_WORDS
    return False


def _trim_inline_js(js: str) -> str:
    """Safely strip pure full-line // comments and leading indentation outside template literals & block comments."""
    out: list[str] = []
    # State stack: "tpl" for template literal text; int >= 0 for brace depth inside ${...}
    state_stack: list[str | int] = []
    in_block = False

    for raw_line in js.splitlines():
        in_tpl_text = bool(state_stack) and state_stack[-1] == "tpl"
        if not in_tpl_text and not in_block:
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            line = stripped
        else:
            line = raw_line
        out.append(line)

        j, m = 0, len(raw_line)
        q: str | None = None
        while j < m:
            c = raw_line[j]
            if in_block:
                if c == "*" and j + 1 < m and raw_line[j + 1] == "/":
                    in_block = False
                    j += 2
                    continue
                j += 1
                continue
            if state_stack and state_stack[-1] == "tpl":
                if c == "\\" and j + 1 < m:
                    j += 2
                    continue
                if c == "`":
                    state_stack.pop()
                    j += 1
                    continue
                if c == "$" and j + 1 < m and raw_line[j + 1] == "{":
                    state_stack.append(0)
                    j += 2
                    continue
                j += 1
                continue
            if q:
                if c == "\\" and j + 1 < m:
                    j += 2
                    continue
                if c == q:
                    q = None
                j += 1
                continue
            if c in ('"', "'"):
                q = c
                j += 1
                continue
            if c == "`":
                state_stack.append("tpl")
                j += 1
                continue
            if c == "/" and j + 1 < m:
                nxt = raw_line[j + 1]
                if nxt == "/":
                    break
                if nxt == "*":
                    in_block = True
                    j += 2
                    continue
                if _can_start_js_regex(raw_line, j):
                    # Advance past regex literal (handling character classes [...] and escapes)
                    j += 1
                    in_cc = False
                    while j < m:
                        rc = raw_line[j]
                        if rc == "\\" and j + 1 < m:
                            j += 2
                            continue
                        if rc == "[":
                            in_cc = True
                        elif rc == "]" and in_cc:
                            in_cc = False
                        elif rc == "/" and not in_cc:
                            j += 1
                            break
                        j += 1
                    continue
            if state_stack and isinstance(state_stack[-1], int):
                if c == "{":
                    state_stack[-1] += 1
                elif c == "}":
                    if state_stack[-1] == 0:
                        state_stack.pop()
                    else:
                        state_stack[-1] -= 1
            j += 1
    # Fail-safe: if an exotic construct (e.g., regex after ')') left lexer state unbalanced at EOF, return raw js unmodified
    if state_stack or in_block:
        return js
    return "\n".join(out)


def _load_handbook_js() -> str:
    """Bundle modular assets/handbook_js/*.js into a single inline browser IIFE."""
    parts = ["(() => {", "  const __HB = {};"]
    for fname in _HB_JS_FILES:
        src = (_HB_JS_DIR / fname).read_text(encoding="utf-8").replace("</script", "<\\/script")
        parts.append(src)
    parts.append("  if (__HB.app && typeof __HB.app.initHandbook === 'function') __HB.app.initHandbook(__HB);")
    parts.append("})();")
    return _trim_inline_js("\n".join(parts))


def _strip_url_query(raw: Any, *, allow_nav_query: bool = False) -> str:
    """Delegate public URL sanitization to boundary.sanitize_public_url."""
    return sanitize_public_url(raw, allow_nav_query=allow_nav_query)


def _sanitize_text_urls(raw: Any, *, allow_nav_query: bool = False) -> str:
    """Delegate inline URL & labeled-secret scrubbing inside free-text fields to boundary.sanitize_public_text."""
    txt = str(raw if raw is not None else "")
    if not txt:
        return ""
    return sanitize_public_text(txt, allow_nav_query=allow_nav_query)


def _font_inline_css() -> str:
    """Embed self-hosted variable Figtree (friendly humanist sans) and JetBrains Mono offline."""
    rules: list[str] = []
    specs = [
        ("Figtree", "figtree-latin.woff2", "normal", "400 800"),
        ("JetBrains Mono", "jetbrains-mono-latin.woff2", "normal", "400 700"),
    ]
    for family, fname, style, weight in specs:
        fpath = _FONTS_DIR / fname
        if not fpath.is_file():
            continue
        b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
        rules.append(
            f'@font-face{{font-family:"{family}";font-style:{style};font-weight:{weight};'
            f'font-display:swap;src:url("data:font/woff2;base64,{b64}") format("woff2");}}'
        )
    return "\n".join(rules)


# Unified 1.85px stroke SVG icon set (zero emoji chrome in UI controls)
_SVG_PATHS: dict[str, str] = {
    "search": '<circle cx="11" cy="11" r="7.5"/><path d="m20 20-3.8-3.8"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>',
    "map": '<path d="M3 6.5 9 4l6 2.5L21 4v13.5L15 20l-6-2.5L3 20Z"/><path d="M9 4v13.5M15 6.5V20"/>',
    "nav": '<polygon points="3 11 22 2 13 21 11 13 3 11"/>',
    "pin": '<path d="M12 21s-6-5.3-6-10a6 6 0 1 1 12 0c0 4.7-6 10-6 10Z"/><circle cx="12" cy="11" r="2.2"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "skip": '<polyline points="15 10 20 15 15 20"/><path d="M4 4v7a4 4 0 0 0 4 4h12"/>',
    "home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"/><path d="M9.5 21v-6h5v6"/>',
    "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron-right": '<polyline points="9 6 15 12 9 18"/>',
    "expand": '<polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/>',
    "download": '<path d="M12 3v12"/><polyline points="7 10 12 15 17 10"/><path d="M5 20h14"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/>',
    "utensils": '<path d="M3 2v7c0 1.7 1.3 3 3 3h0c1.7 0 3-1.3 3-3V2"/><path d="M6 2v20"/><path d="M19 2v20"/><path d="M19 2c-2.8 0-4 2.5-4 6v4h4"/>',
    "bag": '<path d="M6 7h12l1.2 13H4.8L6 7Z"/><path d="M9 7V6a3 3 0 0 1 6 0v1"/>',
    "gift": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13"/><path d="M19 12v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7"/><path d="M7.5 8a2.5 2.5 0 0 1 0-5C10 3 12 8 12 8s2-5 4.5-5a2.5 2.5 0 0 1 0 5"/>',
    "luggage": '<rect x="6" y="7" width="12" height="13" rx="2"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2"/><path d="M9 20v1.5M15 20v1.5"/>',
    "compass": '<circle cx="12" cy="12" r="9"/><polygon points="16.2 7.8 13.8 13.8 7.8 16.2 10.2 10.2 16.2 7.8"/>',
    "route": '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
    "arrow-up": '<path d="M12 19V5"/><polyline points="6 11 12 5 18 11"/>',
    "close": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
    "bed": '<path d="M3 7v11M21 18v-6a2 2 0 0 0-2-2H8v8"/><path d="M3 14h18"/><circle cx="6.5" cy="10.5" r="1.5"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><line x1="16" y1="3" x2="16" y2="7"/><line x1="8" y1="3" x2="8" y2="7"/><line x1="3" y1="10" x2="21" y2="10"/>',
    "print": '<polyline points="6 9 6 3 18 3 18 9"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="7" rx="1"/>',
    "swap": '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
    "zoom": '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/>',
    "plane": '<path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5Z"/>',
    "sparkles": '<path d="M12 3l1.8 4.6L18.5 9l-4.7 1.4L12 15l-1.8-4.6L5.5 9l4.7-1.4L12 3Z"/><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z"/>',
    "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/>',
    "wallet": '<path d="M20 12V8H6a2 2 0 0 1 0-4h12v4"/><path d="M4 6v12a2 2 0 0 0 2 2h14v-4"/><path d="M18 12a2 2 0 0 0 0 4h4v-4Z"/>',
    "list": '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
    "phone": '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>',
    "plug": '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
    "wifi": '<path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><line x1="12" y1="20" x2="12.01" y2="20"/>',
    "credit-card": '<rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/>',
}


def _ic(name: str, size: int = 15, cls: str = "") -> str:
    key = name if name in _SVG_PATHS else "compass"
    c_attr = f' class="ic {cls}"' if cls else ' class="ic"'
    return f'<svg{c_attr} width="{size}" height="{size}" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-{key}"/></svg>'


def render_icon_sprite(used_names: set[str] | list[str] | tuple[str, ...] | None = None) -> str:
    """Emit a single hidden inline SVG <symbol> sprite for all icons used in the handbook."""
    keys = sorted(set(used_names) & set(_SVG_PATHS)) if used_names is not None else sorted(_SVG_PATHS)
    if not keys:
        return ""
    syms = "".join(
        f'<symbol id="hb-ic-{k}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">{_SVG_PATHS[k]}</symbol>'
        for k in keys
    )
    return (
        '<svg class="hb-icon-sprite" aria-hidden="true" width="0" height="0" '
        'style="position:absolute;width:0;height:0;overflow:hidden;pointer-events:none">'
        f"<defs>{syms}</defs></svg>"
    )


def _leaflet_inline_assets() -> tuple[str, str]:
    css_p = _VENDOR_LEAFLET / "leaflet.css"
    js_p = _VENDOR_LEAFLET / "leaflet.js"
    if not css_p.is_file() or not js_p.is_file():
        raise FileNotFoundError(
            "缺少本地离线 Leaflet 静态资源（assets/vendor/leaflet/leaflet.css 或 leaflet.js），"
            "已阻断构建以防静默回退到外部 CDN。"
        )
    css_tag = f"<style>{css_p.read_text(encoding='utf-8')}</style>"
    js_tag = f"<script>{js_p.read_text(encoding='utf-8').replace('</script>', '<\\/script>')}</script>"
    return css_tag, js_tag


def _hhmm_to_min(val: Any) -> int | None:
    m = re.match(r"^\s*([01]?\d|2[0-3]):([0-5]\d)", str(val or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _time_range_mins(val: Any) -> tuple[int | None, int | None]:
    parts = re.findall(r"([01]?\d|2[0-3]):([0-5]\d)", str(val or ""))
    if not parts:
        return None, None
    s = int(parts[0][0]) * 60 + int(parts[0][1])
    e = int(parts[1][0]) * 60 + int(parts[1][1]) if len(parts) > 1 else s + 45
    return s, e


def _e(v: Any) -> str:
    s = str(v if v is not None else "")
    s = re.sub(r"(?<=[A-Za-zÀ-ÿ])[’‘](?=[A-Za-zÀ-ÿ])", "'", s)
    s = re.sub(r"[。；;]\s*·", " ·", s)
    return escape(s, quote=True)


def _e_safe(v: Any, *, allow_nav_query: bool = False) -> str:
    """Scrub inline private URLs then HTML-escape text for public handbook output."""
    return _e(_sanitize_text_urls(v, allow_nav_query=allow_nav_query))


def _split_structured_lines(text: str) -> list[str]:
    raw = str(text or "").strip()
    if not raw:
        return []
    chunks: list[str] = []
    for part in raw.splitlines():
        p = part.strip()
        if not p:
            continue
        p = re.sub(r"[；;]\s*(?=(?:Day\s*\d+|D\d+|🎒|🌤️|🌧️|🚇|🍁|🔀|⚠️|🏨))", "\n", p)
        p = re.sub(r"(?<=[！。!])\s*(?=(?:Day\s*\d+|🎒|🌤️|🌧️|🚇|🍁|🔀))", "\n", p)
        for sub in p.splitlines():
            s = sub.strip(" ；;•-")
            if s:
                chunks.append(s)
    return chunks


def _render_structured_prose(text: str, day_colors: list[str], *, compact: bool = False) -> str:
    lines = _split_structured_lines(_sanitize_text_urls(text))
    if not lines:
        return ""
    out: list[str] = []
    for line in lines:
        m_day = re.match(r"^(?:Day\s*(\d+)|D(\d+))\s*(?:[（(]([^）)]+)[）)])?\s*[：:·]?\s*(.*)$", line, re.I)
        if m_day:
            d_num = int(m_day.group(1) or m_day.group(2))
            d_meta = (m_day.group(3) or "").strip()
            body = (m_day.group(4) or "").strip()
            c = day_colors[(d_num - 1) % len(day_colors)]
            meta_h = f'<span class="sp-meta">{_e(d_meta)}</span>' if d_meta else ""
            out.append(
                f'<div class="sp-row">'
                f'<div class="sp-head"><span class="sp-badge" style="background:{c}">DAY {d_num:02d}</span>{meta_h}</div>'
                f'<div class="sp-body">{_e(body)}</div></div>'
            )
            continue
        m_lbl = re.match(
            r"^(?:[🎒🌤️🌧️🚇🍁🔀⚠️🏨🎯✨📌🔥🍜🍽️🎮]\s*)?(核心定位|节奏提示|轻装免寄存红利|轻装优势|天气动态|两档精准弹性开关|弹性开关|错峰用餐|晚间回店|体力减压阀|12/1 气象厅实报)[^：:]{0,12}[：:]\s*(.+)$",
            line,
        )
        if m_lbl:
            lbl = m_lbl.group(1).strip()
            body = m_lbl.group(2).strip()
            out.append(
                f'<div class="sp-row sp-tip">'
                f'<span class="sp-pill">{_e(lbl)}</span>'
                f'<div class="sp-body">{_e(body)}</div></div>'
            )
            continue
        cls = "sp-lead compact" if compact else "sp-lead"
        out.append(f'<p class="{cls}">{_e(line)}</p>')
    return f'<div class="sp-stack">{"".join(out)}</div>'


def _clerk_phrase_for(region: str, lang: str = "zh") -> tuple[str, str]:
    from stop_policy import is_en_lang

    en = is_en_lang(lang)
    low = region.lower()
    if any(k in low for k in ("japan", "日本", "tokyo", "东京", "kyoto", "京都", "osaka", "大阪")):
        return (
            "すみません、これはどこにありますか？",
            "Excuse me, where can I find this item? (Show screen directly to staff)"
            if en
            else "不好意思，请问这个商品在哪里？（直接亮屏给店员看）",
        )
    if any(k in low for k in ("korea", "韩国", "seoul", "首尔")):
        return (
            "저기요, 이거 어디에 있어요?",
            "Excuse me, where can I find this item? (Show screen directly to staff)"
            if en
            else "不好意思，请问这个商品在哪里？（直接亮屏给店员看）",
        )
    if any(k in low for k in ("china", "中国", "成都", "北京", "上海", "杭州", "西安", "云南")):
        return (
            "请问这款商品在哪个货架？",
            "Show packaging photo directly to store staff"
            if en
            else "方便现场直接展示包装图给导购核对",
        )
    return (
        "Excuse me, where can I find this item?",
        "Show this screen directly to store staff"
        if en
        else "不好意思，请问这个商品在哪里？（直接亮屏给店员看）",
    )


def _format_stay_label(raw: Any, *, prefix_stay: bool = True, lang: str = "zh") -> str:
    from stop_policy import is_en_lang

    en = is_en_lang(lang)
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if any(k in txt for k in ("轻装", "免回酒店", "返程", "直赴", "直飞", "航班", "归国", "当日往返", "无住宿")):
        is_flight = any(k in txt for k in ("飞", "机场", "羽田", "成田", "航班"))
        if en:
            return "Direct flight return" if is_flight else "Same-day return"
        return "轻装直飞返程" if is_flight else "当日返程"
    short = re.split(r"[（(，,！!。]", txt, maxsplit=1)[0].strip()
    if len(short) > (24 if en else 18):
        short = short[: (24 if en else 18)].rstrip("· ") + "…"
    if prefix_stay and short:
        return f"Stay: {short}" if en else f"宿 {short}"
    return short


# ---------------------------------------------------------------------------
# Content-Addressed WebP Encode Cache (trip_dir/.render-cache/webp/)
# ---------------------------------------------------------------------------

def _is_workspace_trip_dir(trip_dir: Path, *, allow_cache: bool) -> bool:
    try:
        resolved = real_path(trip_dir)
    except OSError:
        return False
    roots = [TRIPS_ROOT] + ([CACHE_ROOT] if allow_cache else [])
    return any(is_within(resolved, r) and resolved != real_path(r) for r in roots)


def resolve_webp_cache_dir(
    trip_dir: Path | None,
    *,
    allow_cache: bool = False,
    create: bool = False,
) -> Path | None:
    """Validate and optionally create ``trip_dir/.render-cache/webp`` via boundary guards.

    Returns ``None`` cleanly when ``trip_dir`` is ``None``, outside workspace trip roots,
    or on a read-only filesystem. Raises ``BoundaryError`` if a workspace trip dir's
    ``.render-cache`` or ``webp`` path has been replaced by a symlink or junction.
    """
    if trip_dir is None:
        return None
    td = Path(trip_dir)
    if not td.is_dir():
        return None
    # Auto-allow CACHE_ROOT when trip_dir explicitly resides in workspace .travel-cache/
    eff_allow = allow_cache or _is_workspace_trip_dir(td, allow_cache=True) and not _is_workspace_trip_dir(td, allow_cache=False)
    if not _is_workspace_trip_dir(td, allow_cache=eff_allow):
        return None
    cache_root = td / ".render-cache"
    webp_dir = cache_root / "webp"
    try:
        # Validate parent .render-cache first so any link/junction on .render-cache is caught
        assert_safe_output_subdir(cache_root, td, allow_cache=eff_allow, create=create)
        return assert_safe_output_subdir(webp_dir, td, allow_cache=eff_allow, create=create)
    except BoundaryError as exc:
        msg = str(exc)
        if any(k in msg for k in ("符号链接", "目录联接", "重定向", "敏感目录")):
            raise
        return None
    except (PermissionError, OSError):
        return None


def webp_cache_key(
    src_sha256: str,
    kind: str,
    width: int,
    height: int,
    quality: int,
    method: int = 4,
    pil_version: str = _PIL_VERSION,
) -> str:
    payload = f"v1|{src_sha256}|{kind}|{width}x{height}|q={quality}|m={method}|pil={pil_version}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


_SAFE_IMAGE_INFO_KEYS = frozenset({
    "dpi", "gamma", "transparency", "background", "loop", "duration",
    "compression", "progressive", "jfif", "jfif_version", "jfif_unit",
    "jfif_density", "interlace", "aspect", "chromaticity", "srgb", "bits",
})


def _has_unstripped_metadata(im: Image.Image) -> bool:
    """Return True if a cached raster image still carries EXIF, XMP, comments, or PNG text chunks."""
    try:
        if len(im.getexif()) > 0:
            return True
    except Exception:
        return True
    png_text = getattr(im, "text", None)
    if isinstance(png_text, dict) and len(png_text) > 0:
        return True
    for k, v in (im.info or {}).items():
        kl = str(k).lower()
        if kl in ("exif", "xmp", "comment", "photoshop", "iptc", "icc_profile") or "xmp" in kl:
            if v:
                return True
        elif kl not in _SAFE_IMAGE_INFO_KEYS and isinstance(v, (str, bytes)):
            return True
    return False


def _read_cached_webp(
    trip_dir: Path | None,
    key: str,
    *,
    allow_cache: bool = False,
    expected_size: tuple[int, int] | None = None,
    max_size: tuple[int, int] | None = None,
) -> bytes | None:
    try:
        webp_dir = resolve_webp_cache_dir(trip_dir, allow_cache=allow_cache, create=False)
        if webp_dir is None or not webp_dir.is_dir():
            return None
        eff_allow = allow_cache or (
            trip_dir is not None
            and _is_workspace_trip_dir(Path(trip_dir), allow_cache=True)
            and not _is_workspace_trip_dir(Path(trip_dir), allow_cache=False)
        )
        fname = f"{key}.webp"
        target = assert_exact_file_target(webp_dir / fname, webp_dir, fname, allow_cache=eff_allow)
        if not target.is_file():
            return None
        data = target.read_bytes()
        if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return None
        with Image.open(BytesIO(data)) as im:
            if (im.format or "").upper() != "WEBP":
                return None
            im.load()
            if im.size[0] <= 0 or im.size[1] <= 0 or _has_unstripped_metadata(im):
                return None
            if expected_size is not None and tuple(im.size) != expected_size:
                return None
            if max_size is not None and (im.size[0] > max_size[0] or im.size[1] > max_size[1]):
                return None
        return data
    except (BoundaryError, OSError, Exception):
        return None


def _write_cached_webp(
    trip_dir: Path | None,
    key: str,
    webp_bytes: bytes,
    *,
    allow_cache: bool = False,
) -> None:
    if not webp_bytes or trip_dir is None:
        return
    if not os.access(str(trip_dir), os.W_OK):
        return
    try:
        webp_dir = resolve_webp_cache_dir(trip_dir, allow_cache=allow_cache, create=True)
        if webp_dir is None:
            return
        eff_allow = allow_cache or (
            _is_workspace_trip_dir(Path(trip_dir), allow_cache=True)
            and not _is_workspace_trip_dir(Path(trip_dir), allow_cache=False)
        )
        fname = f"{key}.webp"
        target = assert_exact_file_target(webp_dir / fname, webp_dir, fname, allow_cache=eff_allow)
        atomic_write_bytes(target, webp_bytes, stop_at=webp_dir)
    except (BoundaryError, PermissionError, OSError):
        return


MEDIA_QUALITY_PRESETS: dict[str, dict[str, int | None]] = {
    "original": {
        "poster_max_w": None,
        "poster_q": 86,
        "art_max_w": None,
        "art_q": 90,
        "thumb_w": 560,
        "thumb_h": 420,
        "thumb_q": 80,
    },
    "balanced": {
        "poster_max_w": 1280,
        "poster_q": 82,
        "art_max_w": 1216,
        "art_q": 82,
        "thumb_w": 560,
        "thumb_h": 420,
        "thumb_q": 78,
    },
    "compact": {
        "poster_max_w": 1120,
        "poster_q": 80,
        "art_max_w": 1024,
        "art_q": 82,
        "thumb_w": 480,
        "thumb_h": 360,
        "thumb_q": 74,
    },
}


def normalize_media_quality(value: Any) -> str:
    q = str(value or "original").strip().lower()
    return q if q in MEDIA_QUALITY_PRESETS else "original"


def _read_cached_encoded_image(
    trip_dir: Path | None,
    fname: str,
    expected_fmt: str,
    *,
    allow_cache: bool = False,
    expected_size: tuple[int, int] | None = None,
) -> bytes | None:
    try:
        webp_dir = resolve_webp_cache_dir(trip_dir, allow_cache=allow_cache, create=False)
        if webp_dir is None or not webp_dir.is_dir():
            return None
        eff_allow = allow_cache or (
            trip_dir is not None
            and _is_workspace_trip_dir(Path(trip_dir), allow_cache=True)
            and not _is_workspace_trip_dir(Path(trip_dir), allow_cache=False)
        )
        target = assert_exact_file_target(webp_dir / fname, webp_dir, fname, allow_cache=eff_allow)
        if not target.is_file():
            return None
        data = target.read_bytes()
        if expected_fmt == "WEBP" and (data[:4] != b"RIFF" or data[8:12] != b"WEBP"):
            return None
        if expected_fmt == "PNG" and data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        if expected_fmt == "JPEG" and not data.startswith(b"\xff\xd8\xff"):
            return None
        with Image.open(BytesIO(data)) as im:
            if (im.format or "").upper() != expected_fmt:
                return None
            im.load()
            if im.size[0] <= 0 or im.size[1] <= 0 or _has_unstripped_metadata(im):
                return None
            if expected_size is not None and im.size != expected_size:
                return None
        return data
    except (BoundaryError, OSError, Exception):
        return None


def _write_cached_encoded_image(
    trip_dir: Path | None,
    fname: str,
    img_bytes: bytes,
    *,
    allow_cache: bool = False,
) -> None:
    if not img_bytes or trip_dir is None:
        return
    if not os.access(str(trip_dir), os.W_OK):
        return
    try:
        webp_dir = resolve_webp_cache_dir(trip_dir, allow_cache=allow_cache, create=True)
        if webp_dir is None:
            return
        eff_allow = allow_cache or (
            _is_workspace_trip_dir(Path(trip_dir), allow_cache=True)
            and not _is_workspace_trip_dir(Path(trip_dir), allow_cache=False)
        )
        target = assert_exact_file_target(webp_dir / fname, webp_dir, fname, allow_cache=eff_allow)
        atomic_write_bytes(target, img_bytes, stop_at=webp_dir)
    except (BoundaryError, PermissionError, OSError):
        return


def encode_art_data_uri(
    asset_path: Path,
    *,
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    media_quality: str = "original",
    use_cache: bool = True,
    write_cache: bool = True,
) -> str:
    """Safely strip EXIF/metadata, apply optional media_quality preset, and cache raster art on disk."""
    data = asset_path.read_bytes()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    elif data.lstrip().startswith(b"<svg"):
        return "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")
    else:
        raise ValueError(f"插画仅支持 PNG、JPEG、WebP 或 SVG：{asset_path.name}")

    mq = normalize_media_quality(media_quality)
    preset = MEDIA_QUALITY_PRESETS[mq]
    art_max_w = preset["art_max_w"]
    art_q = int(preset["art_q"] or 90)
    src_sha = hashlib.sha256(data).hexdigest()

    if mq == "original":
        out_fmt = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[mime]
        out_mime = mime
        ext = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[out_fmt]
    else:
        out_fmt = "WEBP"
        out_mime = "image/webp"
        ext = "webp"

    _WEBP_MAX_DIM = 16383

    def _compute_art_target_size(src_w: int, src_h: int) -> tuple[int, int]:
        tw, th = int(src_w), int(src_h)
        if art_max_w is not None and tw > art_max_w:
            th = max(1, round(th * (art_max_w / tw)))
            tw = int(art_max_w)
        if out_fmt == "WEBP" and (tw > _WEBP_MAX_DIM or th > _WEBP_MAX_DIM):
            scale = min(_WEBP_MAX_DIM / max(1, tw), _WEBP_MAX_DIM / max(1, th))
            tw = max(1, min(_WEBP_MAX_DIM, round(tw * scale)))
            th = max(1, min(_WEBP_MAX_DIM, round(th * scale)))
        return tw, th

    expected_art_size: tuple[int, int] | None = None
    try:
        with Image.open(BytesIO(data)) as _hdr:
            if _hdr.size[0] > 0 and _hdr.size[1] > 0:
                expected_art_size = _compute_art_target_size(_hdr.size[0], _hdr.size[1])
    except Exception:
        expected_art_size = None

    cache_k = webp_cache_key(
        src_sha,
        f"art_{mq}_{out_fmt.lower()}",
        int(expected_art_size[0] if expected_art_size else (art_max_w or 0)),
        int(expected_art_size[1] if expected_art_size else 0),
        quality=art_q,
        method=4,
    )
    cache_fname = f"art-{cache_k}.{ext}"
    if use_cache:
        cached = _read_cached_encoded_image(
            trip_dir,
            cache_fname,
            out_fmt,
            allow_cache=allow_cache,
            expected_size=expected_art_size,
        )
        if cached is not None:
            return f"data:{out_mime};base64," + base64.b64encode(cached).decode("ascii")

    # P1-05 / R2 P1-02: Fail-closed metadata stripping (EXIF/GPS/XMP/PNG text chunks/comments)
    try:
        with Image.open(BytesIO(data)) as _im:
            _im.load()
            mode = _im.mode
            if out_fmt == "JPEG" and mode not in ("RGB", "L"):
                _src = _im.convert("RGB")
                mode = "RGB"
            elif mode == "P":
                _src = _im.convert("RGBA" if "transparency" in _im.info else "RGB")
                mode = _src.mode
            else:
                _src = _im
            clean = Image.frombytes(mode, _src.size, _src.tobytes())
            tgt_size = _compute_art_target_size(clean.size[0], clean.size[1])
            if tgt_size != clean.size:
                clean = clean.resize(tgt_size, Image.Resampling.LANCZOS)
            buf = BytesIO()
            if out_fmt == "WEBP":
                clean.save(buf, format="WEBP", quality=art_q, method=4)
            elif out_fmt == "JPEG":
                clean.save(buf, format="JPEG", quality=art_q)
            else:
                clean.save(buf, format="PNG")
            encoded = buf.getvalue()
    except Exception as exc:
        raise ValueError(f"无法安全剥离图片元数据并重编码：{asset_path.name} ({exc})") from exc

    if write_cache:
        _write_cached_encoded_image(trip_dir, cache_fname, encoded, allow_cache=allow_cache)
    return f"data:{out_mime};base64," + base64.b64encode(encoded).decode("ascii")


def poster_data_uri(
    path: Path,
    *,
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    write_cache: bool = True,
    use_cache: bool = True,
    media_quality: str = "original",
) -> tuple[str, int, int]:
    """Encode a poster PNG to WebP data URI with optional media_quality preset and content-addressed disk cache."""
    w, h = 1280, 1600
    orig_w, orig_h = 1280, 1600
    got_orig_dims = False
    src_bytes: bytes | None = None
    clean_rgb: Image.Image | None = None
    mq = normalize_media_quality(media_quality)
    preset = MEDIA_QUALITY_PRESETS[mq]
    max_w = preset["poster_max_w"]
    quality = int(preset["poster_q"] or 86)
    try:
        src_bytes = path.read_bytes()
        src_sha = hashlib.sha256(src_bytes).hexdigest()
        with Image.open(BytesIO(src_bytes)) as im:
            orig_w, orig_h = int(im.size[0]), int(im.size[1])
            got_orig_dims = True
            if max_w is not None and orig_w > max_w:
                w = int(max_w)
                h = max(1, round(orig_h * (max_w / orig_w)))
            else:
                w, h = orig_w, orig_h
            kind = "full" if mq == "original" else f"full_{mq}"
            key = webp_cache_key(src_sha, kind, w, h, quality=quality, method=4)
            if use_cache:
                cached = _read_cached_webp(trip_dir, key, allow_cache=allow_cache, expected_size=(w, h))
                if cached is not None:
                    return "data:image/webp;base64," + base64.b64encode(cached).decode("ascii"), w, h
            has_alpha = "A" in im.getbands() or (im.mode == "P" and "transparency" in im.info)
            clean_mode = "RGBA" if has_alpha else "RGB"
            conv = im.convert(clean_mode)
            clean_rgb = Image.frombytes(clean_mode, conv.size, conv.tobytes())
            if (w, h) != (orig_w, orig_h):
                clean_rgb = clean_rgb.resize((w, h), Image.Resampling.LANCZOS)
            buf = BytesIO()
            clean_rgb.save(buf, "WEBP", quality=quality, method=4)
            webp_bytes = buf.getvalue()
        if write_cache:
            _write_cached_webp(trip_dir, key, webp_bytes, allow_cache=allow_cache)
        return "data:image/webp;base64," + base64.b64encode(webp_bytes).decode("ascii"), w, h
    except Exception:
        # WebP encoding fallback: emit metadata-stripped PNG (preserving RGBA alpha when present) and exact dims.
        if clean_rgb is not None:
            try:
                pbuf = BytesIO()
                clean_rgb.save(pbuf, format="PNG")
                return "data:image/png;base64," + base64.b64encode(pbuf.getvalue()).decode("ascii"), int(clean_rgb.size[0]), int(clean_rgb.size[1])
            except Exception:
                pass
        raw = src_bytes if src_bytes is not None else path.read_bytes()
        try:
            with Image.open(BytesIO(raw)) as _im:
                _im.load()
                _has_alpha = "A" in _im.getbands() or (_im.mode == "P" and "transparency" in _im.info)
                _mode = "RGBA" if _has_alpha else "RGB"
                _conv = _im.convert(_mode)
                _clean = Image.frombytes(_mode, _conv.size, _conv.tobytes())
                pbuf = BytesIO()
                _clean.save(pbuf, format="PNG")
                return "data:image/png;base64," + base64.b64encode(pbuf.getvalue()).decode("ascii"), int(_clean.size[0]), int(_clean.size[1])
        except Exception as _exc:
            # Fail-closed metadata boundary: never pass raw unstripped bytes into HTML when clean re-encoding fails.
            import sys as _sys

            print(f"[WARN] 海报图片无法安全剥离元数据并重编码，已跳过嵌入：{path.name} ({_exc})", file=_sys.stderr)
            fb_w, fb_h = (orig_w, orig_h) if got_orig_dims else (1280, 1600)
            if not got_orig_dims and raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
                ihdr_w, ihdr_h = struct.unpack(">II", raw[16:24])
                if ihdr_w > 0 and ihdr_h > 0:
                    fb_w, fb_h = int(ihdr_w), int(ihdr_h)
            return "", fb_w, fb_h


def poster_thumb_uri(
    path: Path,
    *,
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    write_cache: bool = True,
    use_cache: bool = True,
    media_quality: str = "original",
) -> str:
    """Encode a WebP preview thumbnail with optional media_quality preset and content-addressed disk cache."""
    mq = normalize_media_quality(media_quality)
    preset = MEDIA_QUALITY_PRESETS[mq]
    tw = int(preset["thumb_w"] or 560)
    th = int(preset["thumb_h"] or 420)
    tq = int(preset["thumb_q"] or 80)
    try:
        src_bytes = path.read_bytes()
        src_sha = hashlib.sha256(src_bytes).hexdigest()
        with Image.open(BytesIO(src_bytes)) as im:
            w, h = int(im.size[0]), int(im.size[1])
            kind = "thumb_560x420" if mq == "original" else f"thumb_{tw}x{th}_{mq}"
            key = webp_cache_key(src_sha, kind, w, h, quality=tq, method=4)
            if use_cache:
                cached = _read_cached_webp(trip_dir, key, allow_cache=allow_cache, max_size=(tw, th))
                if cached is not None:
                    return "data:image/webp;base64," + base64.b64encode(cached).decode("ascii")
            rgb = im.convert("RGB")
            clean_rgb = Image.frombytes("RGB", rgb.size, rgb.tobytes())
            clean_rgb.thumbnail((tw, th), Image.Resampling.LANCZOS)
            buf = BytesIO()
            clean_rgb.save(buf, "WEBP", quality=tq, method=4)
            webp_bytes = buf.getvalue()
        if write_cache:
            _write_cached_webp(trip_dir, key, webp_bytes, allow_cache=allow_cache)
        return "data:image/webp;base64," + base64.b64encode(webp_bytes).decode("ascii")
    except BoundaryError:
        raise
    except Exception:
        return ""
