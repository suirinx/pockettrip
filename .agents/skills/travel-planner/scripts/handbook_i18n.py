"""HTML-safe localization layer for PocketTrip offline HTML handbooks (`lang: "en"` / `"zh"`).

Architectural guarantees (v5.0.2):
- Backed by structured locale files under `assets/locales/{en,zh}.json`.
- Uses an HTMLParser DOM serializer (`_SafeHtmlLocalizer`) instead of blind global `.replace()`:
  * NEVER touches `<script>` or `<style>` payloads.
  * NEVER mutates elements inside `translate="no"` or user-authored content classes
    (`.stop-local`, `.local-sign`, `.it-local`, `.pick-local`, `.plb-local`, `.dc-name`, `.action-p`, `.stop-sub`).
  * NEVER mutates `data-copy`, `data-label`, `href`, `src`, `id`, `class`, or `data-*` attributes.
  * Matches full text nodes and explicit UI pattern templates so user prose like `"地图博物馆"`
    is NEVER corrupted into `"Map博物馆"`.
"""
from __future__ import annotations

from functools import lru_cache
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from typing import Any

from stop_policy import is_en_lang

_LOCALES_DIR = Path(__file__).resolve().parent.parent / "assets" / "locales"

_EN_MONTHS = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}
_EN_WEEKDAYS = {
    "周一": "Mon", "周二": "Tue", "周三": "Wed", "周四": "Thu",
    "周五": "Fri", "周六": "Sat", "周日": "Sun",
}

_PROTECTED_CLASSES = frozenset({
    "stop-local",
    "local-sign",
    "it-local",
    "pick-local",
    "plb-local",
    "dc-name",
    "action-p",
    "stop-sub",
    "pick-spec",
    "rescue-local",
})
_LOCALIZABLE_ATTRS = frozenset({"title", "aria-label", "placeholder", "alt"})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_SVG_LEAF_TAGS = frozenset({
    "circle", "ellipse", "line", "path", "polygon", "polyline", "rect", "stop", "use",
})


@lru_cache(maxsize=4)
def load_locale(lang: str) -> dict[str, Any]:
    code = "en" if is_en_lang(lang) else "zh"
    p = _LOCALES_DIR / f"{code}.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def t(key: str, lang: str | None = "zh", default: str = "") -> str:
    loc = load_locale(str(lang or "zh"))
    if key in loc and isinstance(loc[key], str):
        return loc[key]
    exact = loc.get("exact_text")
    if isinstance(exact, dict) and key in exact:
        return str(exact[key])
    return default or key


def _translate_ui_patterns(text: str, exact_map: dict[str, str]) -> str:
    """Translate a single UI text node safely using exact matches + structured templates only."""
    if not text:
        return text
    stripped = text.strip()
    if not stripped:
        return text

    # Preserve leading/trailing whitespace around the node
    lead_len = len(text) - len(text.lstrip())
    trail_len = len(text) - len(text.rstrip())
    lead = text[:lead_len]
    trail = text[len(text) - trail_len :] if trail_len else ""

    # 1. Exact full-node match first (zero risk of substring collision!)
    if stripped in exact_map:
        return f"{lead}{exact_map[stripped]}{trail}"

    # 2. Structured dynamic UI patterns (safe, anchored / bounded)
    out = stripped

    # Title suffix
    if out.endswith(" · 离线旅行指南"):
        out = out[: -len(" · 离线旅行指南")] + " · Offline Pocket Guide"

    # Dates like "2027年4月10日 · 周六" -> "Apr 10, 2027 · Sat"
    def _rep_date(m: re.Match[str]) -> str:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        wd = m.group(4)
        base = f"{_EN_MONTHS.get(mo, str(mo))} {d}, {y}"
        return f"{base} · {_EN_WEEKDAYS.get(wd, wd)}" if wd else base

    out = re.sub(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:\s*·\s*(周[一二三四五六日]))?", _rep_date, out)

    # Counters, tabs, passes, shopping & meal patterns
    out = re.sub(r"^(\d+)\s*天\s*·\s*(\d+)\s*站$", r"\1 Days · \2 Stops", out)
    out = re.sub(
        r"(\d+)\s*站\s*·\s*(\d+)\s*餐",
        lambda m: f"{m.group(1)} Stops · {m.group(2)} {'Meal' if m.group(2) == '1' else 'Meals'}",
        out,
    )
    out = re.sub(r"·\s*(\d+)\s*站\b", r"· \1 Stops", out)
    out = re.sub(r"^(\d+)\s*选\s*(\d+)$", r"\1 Picks", out)
    out = re.sub(r"^Day\s*(\d+)\s*手绘地图预览$", r"Day \1 Illustrated Map Preview", out)
    out = re.sub(r"^Day\s*(\d+)\s*手绘路线图$", r"Day \1 Illustrated Route Map", out)
    out = re.sub(r"^放大查看\s*(.+?)\s*包装图$", r"Enlarge packaging photo: \1", out)
    out = re.sub(r"^货架价\s*([A-Z]{3})$", r"Shelf price \1", out)
    out = re.sub(r"^货架价（([A-Z]{3})）$", r"Shelf price (\1)", out)
    out = re.sub(r"^账单\s*([A-Z]{3})$", r"Bill \1", out)
    out = re.sub(r"^账单金额（([A-Z]{3})）$", r"Bill amount (\1)", out)
    out = re.sub(r"^第\s*(\d+)\s*幅$", r"Sheet \1", out)
    out = re.sub(r"^换一家（其余\s*(\d+)\s*家）$", r"Swap (\1 more)", out)
    out = re.sub(r"^带回国\s*\((\d+)\)$", r"Shopping (\1)", out)
    out = re.sub(r"^出行前必核\s*(\d+)\s*项$", r"Pre-Trip Checks (\1)", out)
    out = re.sub(r"^购物进度：0\s*/\s*(\d+)\s*件已买（0%）$", r"Bought: 0 / \1 items (0%)", out)
    out = re.sub(r"^(.*?)（(\d+)\s*张通票回本线）$", lambda m: f"{exact_map.get(m.group(1), m.group(1))} ({m.group(2)} pass check)", out)
    out = re.sub(r"^(.*?)（(\d+)\s*套精准方案）$", lambda m: f"{exact_map.get(m.group(1), m.group(1))} ({m.group(2)} backup plans)", out)
    out = re.sub(r"^分项预算（(.*?)）$", r"Budget Breakdown (\1)", out)
    out = re.sub(r"^含缓冲\s*(\d+)\s*分$", r"incl. \1m buffer", out)
    out = re.sub(r"^(\d+)\s*–\s*(\d+)\s*分钟$", r"\1–\2 min", out)
    out = re.sub(r"^(\d+)\s*分钟$", r"\1 min", out)
    out = re.sub(r"^看\s*D(\d+)\s*行程\s*→$", r"View Day \1 →", out)
    out = re.sub(r"^返程\s*([A-Z0-9]+)\s*限\s*([0-9.]+)\s*kg$", r"Return \1 limit \2 kg", out)
    out = re.sub(r"^返程\s*([A-Z0-9]+)\s*·\s*", r"Return \1 · ", out)
    out = re.sub(r"^默认\s*([0-9.]+)\s*kg$", r"Default \1 kg", out)
    out = re.sub(r"^\(默认\s*([0-9.]+)\s*kg\)$", r"(Default \1 kg)", out)
    out = re.sub(r"随身行李限重\s*([0-9.]+)\s*kg", r"Carry-on limit \1 kg", out)
    out = re.sub(r"^最晚发车\s*(.+)$", r"Last departure \1", out)
    out = re.sub(r"^拨打急救电话\s*(.+)$", r"Call emergency \1", out)
    out = re.sub(r"^拨打使领馆电话\s*(.+)$", r"Call embassy \1", out)
    out = re.sub(r"^拨打\s*(.+)$", r"Call \1", out)
    out = re.sub(r"^信息已过有效期（至\s*(.+?)）\s*·\s*出行前请复核$", r"Brief expired (valid until \1) · Verify before departure", out)
    out = re.sub(r"^·\s*核实日：(.+?)\s*·\s*有效期至：(.+)$", r"· Verified: \1 · Valid until: \2", out)
    out = re.sub(r"^·\s*核实日：(.+)$", r"· Verified: \1", out)
    out = re.sub(r"^·\s*有效期至：(.+)$", r"· Valid until: \1", out)
    out = re.sub(r"^有效期至：(.+)$", r"Valid until: \1", out)
    out = re.sub(r"^兜底：(.+)$", r"Fallback: \1", out)
    out = re.sub(r"^桥接：(.+?)\s*·\s*省时\s*(.+)$", r"Bypass: \1 · saves \2", out)
    out = re.sub(r"^已完成\s*(\d+)\s*/\s*(\d+)$", r"Done \1 / \2", out)
    out = re.sub(r"^票价\s*(.+)$", r"Pass price: \1", out)
    # Transit pass break-even reason notes (may be single or joined with '；')
    if any(
        tok in out
        for tok in (
            "通票缺少有效起止时间",
            "通票缺少有效价格",
            "缺少票价或币种：",
            "存在跨币种路段：",
            "路段时刻未知无法核对有效期：",
            "删去非必去站后缺少直达桥接路段（bypass_legs）：",
        )
    ):
        parts_out: list[str] = []
        for seg in out.split("；"):
            seg_s = seg.strip()
            if seg_s == "通票缺少有效起止时间（valid_from/valid_until）或币种，无法计算回本线":
                seg_s = "Pass is missing valid_from/valid_until or currency; break-even cannot be computed"
            elif seg_s == "通票缺少有效价格 price_minor":
                seg_s = "Pass is missing a valid price_minor"
            else:
                seg_s = re.sub(r"^缺少票价或币种：(.+)$", r"Missing fare or currency: \1", seg_s)
                seg_s = re.sub(r"^存在跨币种路段：(.+)$", r"Cross-currency legs: \1", seg_s)
                seg_s = re.sub(r"^路段时刻未知无法核对有效期：(.+)$", r"Leg time unknown (cannot verify validity window): \1", seg_s)
                seg_s = re.sub(r"^删去非必去站后缺少直达桥接路段（bypass_legs）：(.+)$", r"Missing direct bypass legs after skipping optional stops: \1", seg_s)
            parts_out.append(seg_s)
        out = "; ".join(parts_out)
    out = re.sub(r"^招牌\s*·\s*(.+)$", r"Specialty · \1", out)
    out = re.sub(r"^查看全部\s*(\d+)\s*款图鉴$", r"View all \1 picks", out)
    out = re.sub(r"^\(返程\s*([A-Z0-9]+)\s*限\s*([0-9.]+)\s*kg\)$", r"(Return \1 limit \2 kg)", out)
    out = re.sub(r"^展开查看全程通票回本对比（(\d+)\s*张通票回本线）$", r"Compare all transit passes (\1 pass checks)", out)
    out = re.sub(r"^办理时机：(.+)$", r"Action by: \1", out)
    out = re.sub(r"^核实日：(.+)$", r"Verified: \1", out)
    out = re.sub(r"^来源：(.+?)\s*·\s*核实日：(.+?)\s*·\s*有效期至：(.+)$", r"Source: \1 · Verified: \2 · Valid until: \3", out)
    out = re.sub(r"^来源：(.+?)\s*·\s*核实日：(.+)$", r"Source: \1 · Verified: \2", out)
    out = re.sub(r"^来源：(.+)$", r"Source: \1", out)
    out = re.sub(r"^([A-Z]{3})\s*当地币$", r"\1 Local", out)
    out = re.sub(r"^([A-Z]{3})\s*本币$", r"\1 Base", out)
    out = re.sub(r"^满配线：回本（省\s*(.+?)）$", r"Full route: pays off (saves \1)", out)
    out = re.sub(r"^满配线：回本（恰好持平）$", "Full route: breaks even", out)
    out = re.sub(r"^满配线：不回本（差\s*(.+?)）$", r"Full route: below break-even (short \1)", out)
    out = re.sub(r"^满配线：不划算（亏\s*(.+?)）$", r"Full route: below break-even (short \1)", out)
    out = re.sub(r"^满配线：至少覆盖\s*(.+?)（部分路段缺票价，待核实）$", r"Full route: covers at least \1 (some fares unverified)", out)
    out = re.sub(r"^满配线：暂无法判断是否回本$", "Full route: break-even unknown", out)
    out = re.sub(r"^核心线：回本（省\s*(.+?)）$", r"Core route: pays off (saves \1)", out)
    out = re.sub(r"^核心线：回本（恰好持平）$", "Core route: breaks even", out)
    out = re.sub(r"^核心线：不回本（差\s*(.+?)）$", r"Core route: below break-even (short \1)", out)
    out = re.sub(r"^核心线：不划算（亏\s*(.+?)）$", r"Core route: below break-even (short \1)", out)
    out = re.sub(r"^核心线：至少覆盖\s*(.+?)（部分路段缺票价，待核实）$", r"Core route: covers at least \1 (some fares unverified)", out)
    out = re.sub(r"^核心线：暂无法判断是否回本$", "Core route: break-even unknown", out)
    out = re.sub(r"^满配线覆盖单程合计：(.+)$", r"Full route single-ride sum: \1", out)
    out = re.sub(r"^核心线覆盖单程合计：(.+)$", r"Core route single-ride sum: \1", out)
    out = re.sub(r"^通票价：(.+)$", r"Pass price: \1", out)
    out = re.sub(r"^有效期：(.+)$", r"Valid: \1", out)
    if out.startswith("Bypass: "):
        out = out.replace("：地铁 · ", ": Metro · ").replace("：步行 · ", ": Walk · ").replace("：火车 · ", ": Train · ").replace("：巴士 · ", ": Bus · ")
        out = re.sub(r"(\d+)\s*–\s*(\d+)\s*分钟", r"\1–\2 min", out)
        out = re.sub(r"含缓冲\s*(\d+)\s*分", r"incl. \1m buffer", out)
        out = re.sub(r"saves 约省\s*(\d+)\s*分钟", r"saves ~\1 min", out)
        out = re.sub(r"saves 省时未知", "time saved unknown", out)
    out = re.sub(r"^(Breakfast|Lunch|Dinner|Late-Night|Meal)推荐$", lambda m: f"{'Food' if m.group(1) == 'Meal' else m.group(1)} Picks", out)
    out = re.sub(r"^(早餐|午餐|晚餐|宵夜|下午茶|美食)推荐$", lambda m: {
        "早餐": "Breakfast Picks",
        "午餐": "Lunch Picks",
        "晚餐": "Dinner Picks",
        "宵夜": "Late-Night Picks",
        "下午茶": "Coffee & Snack Picks",
        "美食": "Food Picks",
    }[m.group(1)], out)
    if out.startswith("：点右上角「在浏览器中打开"):
        out = ": tap the menu and choose Open in Safari / Chrome to enable direct map links, or tap Copy to paste into your maps app."
    if out.startswith("宿 ") and "·" not in out:
        out = "Stay: " + out[2:]
    out = re.sub(r"·\s*宿\s+", "· Stay: ", out)

    # Re-check exact map if pattern reduced it to a known chrome key
    if out in exact_map:
        out = exact_map[out]
    return f"{lead}{out}{trail}"


class _SafeHtmlLocalizer(HTMLParser):
    """DOM-aware HTML localizer preserving raw scripts/styles, `translate="no"`, and user data."""

    def __init__(self, exact_map: dict[str, str], html_lang: str) -> None:
        super().__init__(convert_charrefs=False)
        self._exact = exact_map
        self._html_lang = html_lang
        self._out: list[str] = []
        self._raw_depth = 0
        self._svg_depth = 0
        self._protected_stack: list[tuple[str, bool]] = []

    def _is_protected(self) -> bool:
        return self._raw_depth > 0 or self._svg_depth > 0 or any(prot for _, prot in self._protected_stack)

    def _is_protected_tag(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in ("script", "style", "svg", "code", "pre", "kbd"):
            return True
        for k, v in attrs:
            kl = k.lower()
            if kl == "translate" and str(v or "").strip().lower() == "no":
                return True
            if kl == "class" and v:
                classes = set(v.split())
                if classes & _PROTECTED_CLASSES:
                    return True
        return False

    def _format_attrs(self, tag: str, attrs: list[tuple[str, str | None]], protected: bool) -> str:
        parts: list[str] = []
        for k, v in attrs:
            if v is None:
                parts.append(f" {k}")
                continue
            kl = k.lower()
            val = v
            if tag == "html" and kl == "lang":
                val = self._html_lang
            elif not protected and kl in _LOCALIZABLE_ATTRS:
                translated = _translate_ui_patterns(v, self._exact)
                if translated != v:
                    val = translated
            safe_val = escape(val, quote=False).replace('"', "&quot;")
            parts.append(f' {k}="{safe_val}"')
        return "".join(parts)

    def handle_decl(self, decl: str) -> None:
        self._out.append(f"<!{decl}>")

    def handle_comment(self, data: str) -> None:
        self._out.append(f"<!--{data}-->")

    def handle_pi(self, data: str) -> None:
        self._out.append(f"<?{data}>")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t_low = tag.lower()
        is_raw = t_low in ("script", "style")
        prot = self._is_protected() or self._is_protected_tag(t_low, attrs)
        self._out.append(f"<{tag}{self._format_attrs(t_low, attrs, prot)}>")
        if t_low in _VOID_TAGS or (self._svg_depth > 0 and t_low in _SVG_LEAF_TAGS):
            return
        if is_raw:
            self._raw_depth += 1
        if t_low == "svg":
            self._svg_depth += 1
        self._protected_stack.append((t_low, prot))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t_low = tag.lower()
        prot = self._is_protected() or self._is_protected_tag(t_low, attrs)
        self._out.append(f"<{tag}{self._format_attrs(t_low, attrs, prot)}/>")

    def handle_endtag(self, tag: str) -> None:
        t_low = tag.lower()
        if t_low in ("script", "style") and self._raw_depth > 0:
            self._raw_depth -= 1
        if t_low == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1
        if t_low not in _VOID_TAGS and self._protected_stack:
            for idx in range(len(self._protected_stack) - 1, -1, -1):
                if self._protected_stack[idx][0] == t_low:
                    del self._protected_stack[idx:]
                    break
        self._out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._is_protected():
            self._out.append(data)
            return
        translated = _translate_ui_patterns(data, self._exact)
        self._out.append(translated)

    def handle_entityref(self, name: str) -> None:
        self._out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._out.append(f"&#{name};")

    def result(self) -> str:
        return "".join(self._out)


def localize_handbook_html(html: str, lang: str | None) -> str:
    """Return DOM-safely localized HTML when `lang` is English; untouched for default `'zh'`."""
    if not is_en_lang(lang):
        return html
    loc = load_locale("en")
    exact_map = loc.get("exact_text") if isinstance(loc.get("exact_text"), dict) else {}
    parser = _SafeHtmlLocalizer(exact_map, str(loc.get("html_lang") or "en"))
    parser.feed(html)
    parser.close()
    return parser.result()
