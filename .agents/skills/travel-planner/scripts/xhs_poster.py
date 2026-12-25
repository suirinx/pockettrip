"""Modern Magazine Editorial Xiaohongshu Daily Route Poster Renderer (Dual-Version: Pure Map + Paris Quick-Guide).

Dual-Version Architecture (1280px width, pixel-locked top map for 1:1 interactive SVG hotspots):
1. Pure Map (`map_only=True`, ~1280 x 1240):
   - Pixel-locked Masthead (y=16..106) + Full-Bleed 1216 x 1020 Paris-Atlas Watercolor Map (x=32, y=116)
   - Crisp Legend & City Skyline Footer — zero bottom text clutter, cleanest map sheet for saving/zooming.
2. Xiaohongshu Quick-Guide (`map_only=False`, ~1280 x 1760–1880, inspired by Europe/Paris editorial sheets):
   - Exact same pixel-locked Masthead + 1216 x 1020 Hand-Drawn Map
   - Compact Full-Sequence Route Ribbon (all stops numbered in order at one glance, optional stops tagged in rose)
   - Paris-Style 3-Column Visual Action & Notice Strip:
     * Slanted range tag + short serif phase title
     * 2–3 iconic watercolor landmark mini-cards linked by arrows with bold tabular times & verb tags
     * 1-line dashed meal / hard-deadline callout
     * Colored left-bar action & notice box (short transit badges, must-do steps, closure/skip alerts — 1 glance!)
   - Legend + "完整图文与导航见 行程总规划.html" hint + City Skyline Footer
"""
from __future__ import annotations

from html import escape
import re
from typing import Any
from unicodedata import east_asian_width

from atlas import MODE_COLORS, MODES_EN, atlas_svg
from atlas_data import MODES, atlas_pages_for, layout_groups, route_edges
from boundary import sanitize_public_text
from schema_model import parse_day_date
from stop_policy import is_en_lang, is_optional_stop


def _e(v: Any) -> str:
    return escape(sanitize_public_text(str(v if v is not None else "")), quote=True)


def _mode_dot(mode_key: str) -> str:
    col = MODE_COLORS.get(mode_key, "#586573")
    if mode_key == "optional":
        return f'<span class="m-line opt" style="border-color:{col}"></span>'
    if mode_key == "walk":
        return f'<span class="m-line walk" style="border-color:{col}"></span>'
    return f'<span class="m-solid" style="background:{col}"></span>'


def _eaw_trim(text: str, limit: int) -> str:
    """Trim cleanly by East-Asian display width without ugly mid-token chops."""
    s = sanitize_public_text(str(text or "")).strip()
    used = 0
    for i, ch in enumerate(s):
        used += 2 if east_asian_width(ch) in "WF" else 1
        if used > limit:
            cut = s[:i].rstrip("，、；;, ·→/-—(（【[")
            return cut + "…" if cut else s[:i]
    return s


def _short_stop_name(name: str, limit: int = 12) -> str:
    """Extract a crisp, natural short stop label with minimal/zero ugly ellipsis chops."""
    raw = str(name or "").strip()
    raw = re.sub(r"^[🔥🍁🎆🎮🍜🍽️🚶🚇🚌⚡✨\s]+", "", raw)
    # Strip parenthetical qualifiers & arrows/separators first
    clean = re.split(r"[（(→｜|]", raw, maxsplit=1)[0].strip()
    clean = re.split(r"\s*[&＆/／·]\s*", clean, maxsplit=1)[0].strip()
    clean = re.sub(r"\s*\d+\s*分钟.*$", "", clean).strip()
    clean = re.sub(r"周[一二三四五六日]步行者天国.*$", "步行街", clean).strip()
    # Trim verbose suffixes gracefully when long
    if sum(2 if east_asian_width(c) in "WF" else 1 for c in clean) > limit:
        for pat, rep in (
            (r"海湾日出晨光$", ""),
            (r"恩赐庭园$", ""),
            (r"银杏大道$", "银杏"),
            (r"千本鸟居$", ""),
            (r"金色唐门$", ""),
            (r"免费屋顶夜景$", ""),
            (r"免费全景展望$", ""),
            (r"双馆$", ""),
            (r"动漫手办塔$", "手办塔"),
            (r"观光展望台.*$", "展望台"),
            (r"商业综合体.*$", "商圈"),
            (r"\s*5F.*$", ""),
            (r"\s*镜廊.*$", ""),
        ):
            cand = re.sub(pat, rep, clean).strip()
            if cand:
                clean = cand
            if sum(2 if east_asian_width(c) in "WF" else 1 for c in clean) <= limit:
                break
    clean = clean.rstrip(" ·・、，：:/&")
    if not clean:
        clean = raw
    return _eaw_trim(clean, limit)


def _short_phase_title(title: str, limit: int = 24) -> str:
    s = str(title or "").strip()
    s = re.sub(r"^(?:清晨|上午|午间|午后|下午|傍晚|午后与夜|压轴与返程|晚间)\s*[·：:]\s*", "", s)
    return _eaw_trim(s, limit)


def _time_to_min(t: str) -> int | None:
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", str(t or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _pick_anchors(points: list[dict[str, Any]], nums: list[int], limit: int, declared_anchors: Any = None) -> list[tuple[int, str, str]]:
    """Select 2–3 iconic anchor stops as (stop_num, custom_name, custom_tag)."""
    if isinstance(declared_anchors, list) and declared_anchors:
        picked: list[tuple[int, str, str]] = []
        for item in declared_anchors[:limit]:
            if isinstance(item, int) and item in nums:
                picked.append((item, "", ""))
            elif isinstance(item, dict):
                idx = item.get("num") or item.get("stop")
                if isinstance(idx, int) and idx in nums:
                    picked.append((idx, str(item.get("name") or "").strip(), str(item.get("tag") or "").strip()))
        if picked:
            return picked

    if len(nums) <= limit:
        chosen = list(nums)
    else:
        def score(i: int) -> tuple[int, int]:
            p = points[i - 1]
            s = (
                4 * bool(p.get("art"))
                + 3 * bool(p.get("deadline"))
                + 2 * (i == nums[0] or i == nums[-1])
                + (1 if p.get("start") else 0)
            )
            return (s, -i)
        chosen = sorted(sorted(nums, key=score, reverse=True)[:limit])
    return [(n, "", "") for n in chosen]


def _auto_verb_tag(p: dict[str, Any], *, is_en: bool = False) -> str:
    if p.get("optional"):
        return "Optional" if is_en else "非必去"
    dl = str(p.get("deadline") or "")
    name = str(p.get("name") or "")
    low_all = f"{name} {dl} {p.get('status') or ''}".lower()
    if "烟花" in name or "烟花" in dl or "firework" in low_all:
        return "Fireworks" if is_en else "夜景活动"
    if "日出" in name or "sunrise" in low_all:
        return "Sunrise" if is_en else "看日出"
    if "头排" in name or "头排" in dl:
        return "Front Row" if is_en else "抢头排"
    if "机场" in name or "羽田" in name or "成田" in name or "起飞" in dl or "airport" in low_all or "haneda" in low_all:
        return "Airport" if is_en else "赴机场"
    if ("回" in name and ("店" in name or "酒店" in name or "青旅" in name)) or "return" in low_all:
        return "Return" if is_en else "夜景回店"
    if "闭" in dl or "关" in dl or "close" in low_all or "cutoff" in low_all:
        return "Closing" if is_en else "注意闭店"
    if "预约" in dl or "预约" in str(p.get("status") or "") or "booked" in low_all or "timed" in low_all or "entry" in low_all:
        return "Booked" if is_en else "预约"
    return ""


def _auto_callout(day: dict[str, Any], points: list[dict[str, Any]], nums: list[int]) -> str:
    """Pick the single highest-signal milestone / meal / deadline line for one column."""
    t_starts = [m for n in nums if (m := _time_to_min(points[n - 1].get("start") or "")) is not None]
    t_ends = [m for n in nums if (m := _time_to_min(points[n - 1].get("end") or points[n - 1].get("start") or "")) is not None]
    lo = min(t_starts) - 25 if t_starts else -1
    hi = max(t_ends) + 25 if t_ends else 9999

    # 1. Check hard deadline first if super urgent (fireworks / airport / gate queue / early close)
    for n in nums:
        dl = str(points[n - 1].get("deadline") or "").strip()
        if dl and any(k in dl for k in ("头排", "烟花", "起飞", "发车", "班次", "预约", "闭店", "羽田", "机场")):
            return "⏰ " + _eaw_trim(dl, 42)

    # 2. Match meal in this time range
    for m in day.get("meals") or []:
        if not isinstance(m, dict) or not m.get("picks"):
            continue
        mm = _time_to_min(m.get("time") or "")
        if mm is not None and lo <= mm <= hi:
            t_disp = str(m.get("time") or "").split("–")[0].strip()
            pick_names = " / ".join(_short_stop_name(pk.get("name", ""), 12) for pk in (m.get("picks") or [])[:2] if pk.get("name"))
            meal_lbl = str(m.get("meal") or "用餐").strip()
            return f"🍜 {t_disp} {meal_lbl}：{pick_names}" if t_disp else f"🍜 {meal_lbl}：{pick_names}"

    # 3. Fallback to first deadline or key highlight
    for n in nums:
        dl = str(points[n - 1].get("deadline") or "").strip()
        if dl:
            return "⏰ " + _eaw_trim(dl, 42)
    first_p = points[nums[0] - 1]
    t0 = str(first_p.get("start") or "").strip()
    hl = _eaw_trim(sanitize_public_text(str(first_p.get("highlight") or first_p.get("action") or first_p.get("name") or "")), 38)
    return f"📍 {t0} {hl}" if t0 else f"📍 {hl}"


def _auto_tips(day: dict[str, Any], points: list[dict[str, Any]], nums: list[int], is_last: bool) -> list[dict[str, str]]:
    """Auto-extract 2–3 ultra-concise step/transit/notice items when bottom_groups[].tips is omitted."""
    tips: list[dict[str, str]] = []
    # 1. Key transit hop in this group
    best_leg: tuple[int, str, str] | None = None
    for n in nums:
        p = points[n - 1]
        leg = p.get("leg") if isinstance(p.get("leg"), dict) else {}
        line = str(p.get("line") or leg.get("line") or "").strip()
        detail = str(leg.get("detail") or p.get("via") or "").strip()
        dur = str(leg.get("duration") or "").strip()
        if line or detail:
            score = (3 if line else 1) + (1 if dur else 0)
            badge = _eaw_trim(line or MODES.get(str(p.get("mode") or ""), "交通"), 14)
            txt = " · ".join(x for x in (detail, dur) if x) or f"#{n:02d} 衔接下站"
            if best_leg is None or score > best_leg[0]:
                best_leg = (score, badge, _eaw_trim(txt, 44))
    if best_leg:
        tips.append({"badge": best_leg[1], "text": best_leg[2], "kind": "transit"})

    # 2. Optional/non-mandatory skip notice or deadline notice
    for n in nums:
        p = points[n - 1]
        opt = p.get("optional")
        if opt:
            txt = opt if isinstance(opt, str) else f"#{n:02d} {_short_stop_name(p.get('name',''), 12)} 可按实况跳过"
            tips.append({"badge": "非必去", "text": _eaw_trim(txt, 44), "kind": "opt"})
            break

    # 3. Action / gate / redline reminder
    for n in nums:
        p = points[n - 1]
        dl = str(p.get("deadline") or "").strip()
        if dl and len(tips) < 3:
            tips.append({"badge": "红线", "text": _eaw_trim(dl, 44), "kind": "warn"})
            break
    if len(tips) < 2:
        for n in nums:
            act = str(points[n - 1].get("action") or points[n - 1].get("highlight") or "").strip()
            if act:
                first_sent = re.split(r"[。！？\n]", act, maxsplit=1)[0].strip()
                tips.append({"badge": "步骤", "text": _eaw_trim(first_sent, 44), "kind": "step"})
                break
    if is_last and len(tips) < 3:
        alts = day.get("alternatives") or []
        if alts and isinstance(alts[0], dict):
            w = str(alts[0].get("when") or "").strip()
            if w:
                tips.append({"badge": "弹性", "text": _eaw_trim(w, 44), "kind": "opt"})
    return tips[:3]


def _format_callout_html(text: str) -> str:
    """Emphasize leading clock (HH:MM) inside the dashed callout row."""
    esc = _e(text)
    return re.sub(r"(\b[01]?\d:[0-5]\d(?:–[01]?\d:[0-5]\d)?\b)", r'<span class="ps-clock">\1</span>', esc, count=1)


def _badge_kind_class(badge: str, kind: str = "") -> str:
    if kind in ("warn", "opt", "transit", "step"):
        return kind
    low = badge.lower()
    if any(k in badge for k in ("早闭", "红线", "避坑", "注意", "抢", "烟花", "赴机场", "航班", "回店", "免税")) or any(
        k in low for k in ("book", "cutoff", "close", "last train", "alert", "flight", "ticket", "redline")
    ):
        return "warn"
    if any(k in badge for k in ("非必去", "可选", "弹性", "雨天", "备选", "提速")) or any(
        k in low for k in ("opt", "flex", "skip", "rain", "backup")
    ):
        return "opt"
    return "tone"


def _render_paris_quick_guide(
    day: dict[str, Any],
    page: dict[str, Any],
    ctx: dict[str, Any],
    pal: dict[str, Any],
    *,
    is_en: bool = False,
) -> str:
    """Render compact Paris-style Xiaohongshu bottom guide: Full-Order Ribbon + 3-Column Visual Strip."""
    points = page.get("points") or []
    groups = layout_groups(page)
    if not points or not groups:
        return ""
    art_fn = ctx.get("art") or (lambda _: "")
    declared = page.get("bottom_groups") if isinstance(page.get("bottom_groups"), list) else []

    # Layer A: Full-Sequence Order Ribbon (every single stop visible in chronological order at 1 glance!)
    order_items: list[str] = []
    for idx, p in enumerate(points, 1):
        is_opt = bool(p.get("optional"))
        t0 = str(p.get("start") or (p.get("time") or "").split("–")[0] or "").strip()
        short_nm = str(p.get("short_name") or "").strip() or _short_stop_name(p.get("name") or p.get("local") or "", 18 if is_en else 14)
        pin_cls = "ord-pin is-opt" if is_opt else "ord-pin"
        item_cls = "ord-item is-opt" if is_opt else "ord-item"
        opt_tag = f'<em class="ord-opt">{"Opt" if is_en else "选"}</em>' if is_opt else ""
        time_tag = f'<small>{_e(t0)}</small>' if t0 else ""
        order_items.append(
            f'<span class="{item_cls}"><b class="{pin_cls}">{idx}</b>'
            f'<span class="ord-txt">{_e(short_nm)}{opt_tag}{time_tag}</span></span>'
        )
    ribbon_aria = "Daily stop order" if is_en else "全天行程顺序"
    ribbon_title = "ROUTE ORDER" if is_en else "行程顺序"
    ribbon_sub = f"{len(points)} Stops" if is_en else f"全天 {len(points)} 站"
    order_ribbon_html = (
        f'<section class="order-ribbon" aria-label="{ribbon_aria}">'
        f'<div class="ord-lead"><strong>{ribbon_title}</strong><small>{ribbon_sub}</small></div>'
        f'<div class="ord-flow">{"<span class=\"ord-arr\">›</span>".join(order_items)}</div>'
        '</section>'
    )

    # Layer B: Paris-Editorial 3-Column Visual Action & Notice Strip
    tones = ("tone-teal", "tone-rust", "tone-pine")
    cols_html: list[str] = []
    anchor_limit = 3 if len(groups) <= 2 else 3
    for g_idx, (title, nums) in enumerate(groups):
        spec = declared[g_idx] if g_idx < len(declared) and isinstance(declared[g_idx], dict) else {}
        range_lbl = f"{nums[0]:02d}–{nums[-1]:02d}" if len(nums) > 1 else f"{nums[0]:02d}"
        heading = str(spec.get("short_title") or _short_phase_title(title, 22)).strip()

        # 2–3 visual landmark anchors with arrows
        # Keep 3 thumbs for 4+ stop sections or 2 thumbs for tighter 2–3 stop sections (just like Paris!)
        col_limit = 3 if (len(nums) >= 4 or g_idx == 0) else min(2, len(nums))
        if isinstance(spec.get("anchors"), list) and spec["anchors"]:
            col_limit = min(3, len(spec["anchors"]))
        anchors = _pick_anchors(points, nums, min(anchor_limit, col_limit), spec.get("anchors"))
        nodes_html: list[str] = []
        for s_num, custom_nm, custom_tag in anchors:
            p = points[s_num - 1]
            is_opt = bool(p.get("optional"))
            pic = ""
            if p.get("art"):
                try:
                    pic = art_fn(p)
                except Exception:
                    pic = ""
            thumb = (
                f'<img src="{_e(pic)}" alt="">'
                if pic
                else f'<span class="ps-thumb-fb{" is-opt" if is_opt else ""}">{s_num:02d}</span>'
            )
            nm = custom_nm or _short_stop_name(p.get("name") or p.get("local") or "", (14 if is_en else 10) if len(anchors) == 3 else (18 if is_en else 14))
            t0 = str(p.get("start") or (p.get("time") or "").split("–")[0] or "").strip()
            tag = custom_tag or _auto_verb_tag(p, is_en=is_en)
            pin_cls = "ps-pin is-opt" if is_opt else "ps-pin"
            flex_lbl = "Flex" if is_en else "弹性"
            nodes_html.append(f"""
            <figure class="ps-node">
              <div class="ps-thumb">{thumb}</div>
              <figcaption class="ps-name"><span class="{pin_cls}">{s_num}</span><span>{_e(nm)}</span></figcaption>
              <div class="ps-time"><b>{_e(t0 or flex_lbl)}</b>{f'<small>{_e(tag)}</small>' if tag else ''}</div>
            </figure>
            """)

        callout = str(spec.get("callout") or "").strip() or _auto_callout(day, points, nums)
        raw_tips = spec.get("tips") if isinstance(spec.get("tips"), list) and spec.get("tips") else _auto_tips(day, points, nums, g_idx == len(groups) - 1)
        tips_html: list[str] = []
        default_badge = "Tip" if is_en else "提示"
        for tp in raw_tips[:3]:
            if isinstance(tp, str):
                tips_html.append(f'<p class="ps-tip"><span class="ps-badge tone">{default_badge}</span><span>{_e(tp)}</span></p>')
            elif isinstance(tp, dict) and (tp.get("text") or tp.get("badge")):
                b_txt = str(tp.get("badge") or default_badge).strip()
                t_txt = str(tp.get("text") or "").strip()
                b_cls = _badge_kind_class(b_txt, str(tp.get("kind") or ""))
                tips_html.append(f'<p class="ps-tip"><span class="ps-badge {b_cls}">{_e(b_txt)}</span><span>{_e(t_txt)}</span></p>')

        tone_cls = tones[g_idx % len(tones)]
        cols_html.append(f"""
        <section class="ps-col {tone_cls}">
          <div class="ps-head">
            <span class="ps-range">{_e(range_lbl)}</span>
            <h2>{_e(heading)}</h2>
          </div>
          <div class="ps-scenes">{"".join(nodes_html)}</div>
          <div class="ps-callout">{_format_callout_html(callout)}</div>
          <div class="ps-ribbon">{"".join(tips_html)}</div>
        </section>
        """)

    grid_cols = f"repeat({len(cols_html)}, minmax(0, 1fr))"
    return f"""
    {order_ribbon_html}
    <section class="paris-strip" aria-label="当日三段步骤与注意事项">
      <div class="ps-grid" style="grid-template-columns:{grid_cols}">{"".join(cols_html)}</div>
    </section>
    """


def render_xhs_poster(
    trip: dict[str, Any],
    day: dict[str, Any],
    page: dict[str, Any],
    ctx: dict[str, Any],
    *,
    day_no: int = 1,
    page_no: int = 1,
    page_count: int = 1,
    map_only: bool = False,
) -> str:
    pal = ctx.get("palette") or trip.get("_palette") or {}
    primary = pal.get("primary", "#1E3246")
    accent = pal.get("accent", "#B93B2C")
    paper = pal.get("paper", "#FAF8F4")
    surface = pal.get("surface", "#FFFFFF")
    ink = pal.get("ink", "#17191C")
    ink_soft = pal.get("ink_soft", "#474B52")
    muted = pal.get("muted", "#767A82")
    hairline = pal.get("hairline", "#E5DFD6")

    is_en = is_en_lang(trip)
    mode_labels = MODES_EN if is_en else MODES
    parsed = parse_day_date(day.get("date"))
    if parsed:
        cal_big = f"{parsed.month:02d}.{parsed.day:02d}"
        if is_en:
            cal_sub = f"DAY {day_no:02d} · {('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[parsed.weekday()]}"
        else:
            cal_sub = f"DAY {day_no:02d} · 周{'一二三四五六日'[parsed.weekday()]}"
    else:
        cal_big = f"D{day_no:02d}"
        cal_sub = "DATE TBD" if is_en else "待定日期"

    city = str(page.get("city") or day.get("city") or f"Day {day_no}").strip()
    local_city = str(page.get("local") or day.get("local") or "").strip()
    route_cap = str(page.get("route_caption") or page.get("subtitle") or day.get("title") or day.get("summary") or "").strip()
    page_tag = f"P{page_no}/{page_count}" if page_count > 1 else f"DAY {day_no:02d}"

    # Collect modes present on this page for clean legend
    points = page.get("points") or []
    modes_present = []
    for a, _ in route_edges(points):
        m = points[a - 1].get("mode") or "walk"
        if m not in modes_present and m in MODES and m != "unknown":
            modes_present.append(m)
    if any(p.get("optional") for p in points):
        modes_present.append("optional")

    legend_items = []
    for m in modes_present[:6]:
        label = ("Optional" if is_en else "非必去 · 备选") if m == "optional" else mode_labels.get(m, m)
        legend_items.append(f'<span class="leg-item">{_mode_dot(m)}{_e(label)}</span>')

    skyline_uri = ""
    if page.get("skyline_art"):
        try:
            skyline_uri = ctx["art"]({"art": page["skyline_art"]})
        except Exception:
            skyline_uri = ""
    sky_html = f'<img class="skyline" src="{_e(skyline_uri)}" alt="">' if skyline_uri else (
        f'<span class="edition-tag">{_e(trip.get("title", ""))} · {_e(trip.get("revision", "v1"))}</span>'
    )
    html_hint = (
        '<span class="html-hint">📱 Full guide, dining &amp; 1-tap nav in Offline Handbook HTML</span>'
        if (not map_only and is_en)
        else ('<span class="html-hint">📱 详细图文 / 餐饮 / 一键导航见 行程总规划.html</span>' if not map_only else "")
    )

    map_svg = atlas_svg(trip, day, page, ctx)
    detail_html = "" if map_only else _render_paris_quick_guide(day, page, ctx, pal, is_en=is_en)
    title_fs = 32 if len(city) <= 14 else (27 if len(city) <= 22 else 23)
    local_fs = 32 if len(local_city) <= 16 else (25 if len(local_city) <= 28 else 21)
    min_h_css = "0" if map_only else "1600px"
    poster_pad_css = "16px 32px 20px" if map_only else "16px 32px 22px"
    footer_mt_css = "14px" if map_only else "14px"
    html_lang = "en" if is_en else "zh-CN"
    legend_title = "LEGEND" if is_en else "LEGEND · 图例"

    return f"""<!doctype html>
<html lang="{html_lang}">
<head>
<meta charset="utf-8">
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: 1280px; min-height: {min_h_css}; height: auto; background: {paper}; color: {ink}; font-family: "PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif; -webkit-print-color-adjust: exact; }}
.poster {{ position: relative; width: 1280px; padding: {poster_pad_css}; background: {paper}; }}

/* Pixel-locked masthead (height 90px -> map always starts cleanly at y=116px for 1:1 interactive SVG hotspots!) */
.masthead {{ height: 90px; display: flex; align-items: center; gap: 18px; margin-bottom: 10px; }}
.cal-box {{ flex: none; width: 132px; height: 82px; border-radius: 12px; background: {primary}; color: #fff; display: flex; flex-direction: column; align-items: center; justify-content: center; box-shadow: 0 5px 16px rgba(16,56,84,0.14); }}
.cal-box b {{ font: 700 34px/1 Georgia, serif; letter-spacing: 0.01em; font-variant-numeric: tabular-nums; }}
.cal-box span {{ font-size: 13px; letter-spacing: 0.08em; opacity: 0.9; margin-top: 5px; font-weight: 600; }}
.title-col {{ flex: 1; min-width: 0; }}
.title-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: nowrap; }}
.title-col h1 {{ font-family: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif; font-size: {title_fs}px; line-height: 1.15; font-weight: 700; color: {ink}; letter-spacing: -0.02em; }}
.page-pill {{ flex: none; font-size: 12px; font-weight: 800; letter-spacing: 0.1em; padding: 3px 10px; border-radius: 999px; background: {pal.get("accent_soft", "#FDF0EE")}; color: {accent}; }}
.title-col p {{ font-size: 14.5px; line-height: 1.32; color: {ink_soft}; margin-top: 4px; font-weight: 500; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
.local-script {{ flex: none; font: italic {local_fs}px/1.14 Georgia, serif; color: {primary}; opacity: 0.25; letter-spacing: -0.02em; max-width: 268px; text-align: right; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}

/* Full-bleed Paris-Atlas Geographic Map (exact x=32, y=116, w=1216, h=1020) */
.map-frame {{ width: 1216px; height: 1020px; border-radius: 16px; overflow: hidden; background: {surface}; border: 1.5px solid #D9D2C6; box-shadow: 0 10px 28px rgba(16,56,84,0.06); }}
.map-frame > svg {{ display: block; width: 1216px; height: 1020px; }}

/* Layer A: Compact Full-Sequence Order Ribbon (all stops at one glance, inspired by Paris layout ref) */
.order-ribbon {{ width: 1216px; margin-top: 14px; background: {surface}; border: 1.3px solid #D9D2C6; border-radius: 14px; padding: 11px 16px; display: flex; align-items: center; gap: 14px; box-shadow: 0 5px 16px rgba(16,56,84,0.045); }}
.ord-lead {{ flex: none; background: {primary}; color: #fff; border-radius: 10px; padding: 7px 12px; text-align: center; min-width: 82px; }}
.ord-lead strong {{ display: block; font-size: 14px; font-weight: 800; letter-spacing: 0.04em; line-height: 1.2; }}
.ord-lead small {{ display: block; font-size: 11.5px; opacity: 0.86; margin-top: 2px; font-variant-numeric: tabular-nums; }}
.ord-flow {{ flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 6px 4px; }}
.ord-item {{ display: inline-flex; align-items: center; gap: 4px; background: #F7F4EE; border: 1px solid #E5DFD3; border-radius: 999px; padding: 3px 8px 3px 4px; }}
.ord-item.is-opt {{ background: #FDF3F7; border: 1px dashed #CFA0B6; }}
.ord-pin {{ flex: none; width: 19px; height: 19px; border-radius: 50%; background: #CB394D; color: #fff; font: 800 11px/19px Arial, sans-serif; text-align: center; }}
.ord-pin.is-opt {{ background: #B44777; }}
.ord-txt {{ display: inline-flex; align-items: baseline; gap: 4px; font-size: 12.6px; font-weight: 700; color: #172F40; white-space: nowrap; }}
.ord-txt small {{ font-size: 11px; font-weight: 700; color: #546A7A; font-variant-numeric: tabular-nums; }}
.ord-opt {{ font-style: normal; font-size: 10px; font-weight: 800; color: #9E3466; background: #F8DFEA; padding: 0 4px; border-radius: 4px; }}
.ord-arr {{ font-size: 13px; font-weight: 900; color: #7E97A8; margin: 0; }}

/* Layer B: Paris-Editorial 3-Column Visual Action & Notice Strip */
.paris-strip {{ width: 1216px; margin-top: 12px; background: #FFFDF7; border: 1.3px solid #C6D0CE; border-top: 3px solid {primary}; border-radius: 14px; overflow: hidden; box-shadow: 0 8px 22px rgba(16,56,84,0.055); }}
.ps-grid {{ display: grid; align-items: stretch; }}
.ps-col {{ --tone: #246D92; --light: #E8F2F6; min-width: 0; padding: 0 14px 13px; display: flex; flex-direction: column; }}
.ps-col + .ps-col {{ border-left: 1px solid #C8D2D1; }}
.ps-col.tone-rust {{ --tone: #9A443F; --light: #F7ECE6; }}
.ps-col.tone-pine {{ --tone: #276C6E; --light: #E4F0ED; }}

.ps-head {{ display: flex; align-items: center; gap: 9px; min-height: 54px; padding: 10px 0 8px; border-bottom: 1.2px solid #DCE1D8; }}
.ps-range {{ flex: none; display: inline-block; padding: 6px 10px 6px 8px; clip-path: polygon(0 0, 100% 0, 94% 100%, 0 100%); background: var(--tone); color: #fff; font: 700 17px/1 Arial, sans-serif; letter-spacing: 0.03em; white-space: nowrap; font-variant-numeric: tabular-nums; }}
.ps-head h2 {{ font-family: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif; font-size: 20px; font-weight: 700; color: #163C4E; line-height: 1.2; letter-spacing: -0.02em; min-width: 0; }}

.ps-scenes {{ display: flex; align-items: stretch; gap: 6px; padding: 10px 0 9px; min-height: 158px; }}
.ps-node {{ margin: 0; flex: 1; min-width: 0; text-align: center; position: relative; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; }}
.ps-node + .ps-node::before {{ content: ""; position: absolute; top: 44px; left: -11px; width: 17px; height: 7px; background: var(--tone); clip-path: polygon(0 38%, 68% 38%, 64% 4%, 100% 50%, 64% 96%, 68% 62%, 0 62%); opacity: 0.72; }}
.ps-thumb {{ height: 84px; width: 100%; display: flex; align-items: flex-end; justify-content: center; margin-bottom: 5px; }}
.ps-thumb img {{ max-width: 112px; max-height: 84px; width: auto; height: auto; object-fit: contain; mix-blend-mode: multiply; display: block; }}
.ps-thumb-fb {{ width: 46px; height: 46px; border-radius: 50%; background: var(--tone); color: #fff; font: 800 17px/46px Arial, sans-serif; text-align: center; margin-bottom: 12px; }}
.ps-thumb-fb.is-opt {{ background: #B44777; }}
.ps-name {{ display: flex; align-items: center; justify-content: center; gap: 4px; font-size: 14.5px; font-weight: 800; color: #172F40; line-height: 1.2; white-space: nowrap; max-width: 100%; }}
.ps-name > span:last-child {{ overflow: hidden; text-overflow: ellipsis; }}
.ps-pin {{ flex: none; width: 20px; height: 20px; border-radius: 50%; background: #CB394D; color: #fff; font: 800 11.5px/20px Arial, sans-serif; text-align: center; }}
.ps-pin.is-opt {{ background: #B44777; }}
.ps-time {{ margin-top: 3px; display: flex; align-items: baseline; justify-content: center; gap: 4px; white-space: nowrap; }}
.ps-time b {{ color: var(--tone); font: 800 18.5px/1.1 Arial, "Microsoft YaHei", sans-serif; font-variant-numeric: tabular-nums; }}
.ps-time small {{ font-size: 12.2px; font-weight: 700; color: #4A6373; }}

.ps-callout {{ border-top: 1px dashed #BDC8C8; padding: 9px 2px; font-size: 14px; line-height: 1.42; font-weight: 700; color: #1D3744; min-height: 44px; display: block; }}
.ps-clock {{ color: var(--tone); font: 800 16px/1 Arial, sans-serif; font-variant-numeric: tabular-nums; margin-right: 3px; }}

.ps-ribbon {{ flex: 1; background: var(--light); border-left: 4px solid var(--tone); border-radius: 0 8px 8px 0; padding: 10px 11px; display: flex; flex-direction: column; gap: 7px; min-height: 116px; justify-content: center; }}
.ps-tip {{ display: flex; align-items: flex-start; gap: 7px; font-size: 13.2px; line-height: 1.4; color: #1F3946; font-weight: 600; }}
.ps-badge {{ flex: none; background: var(--tone); color: #fff; font-size: 11.2px; font-weight: 800; padding: 2px 7px; border-radius: 4px; line-height: 1.28; white-space: nowrap; margin-top: 1px; }}
.ps-badge.warn {{ background: #B8342A; }}
.ps-badge.opt {{ background: #9E3466; }}

/* Flowing Legend & Skyline Footer */
.footer-bar {{ width: 1216px; margin-top: {footer_mt_css}; padding-top: 13px; min-height: 54px; display: flex; align-items: center; gap: 15px; border-top: 1.2px solid {hairline}; }}
.legend-label {{ font-size: 13px; font-weight: 800; letter-spacing: 0.1em; color: {primary}; }}
.leg-item {{ display: inline-flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 600; color: {ink_soft}; }}
.m-solid {{ width: 20px; height: 4px; border-radius: 2px; display: inline-block; }}
.m-line {{ width: 20px; height: 0; border-top: 3.5px dashed; display: inline-block; }}
.html-hint {{ font-size: 12.5px; font-weight: 700; color: {primary}; background: #EDF3F7; border: 1px solid #D5E2EC; padding: 4px 11px; border-radius: 999px; margin-left: 8px; }}
.skyline {{ height: 46px; max-width: 340px; object-fit: contain; margin-left: auto; mix-blend-mode: multiply; opacity: 0.90; }}
.edition-tag {{ margin-left: auto; font-size: 13px; color: {muted}; font-weight: 600; }}
</style>
</head>
<body>
  <div class="poster">
    <header class="masthead">
      <div class="cal-box"><b>{_e(cal_big)}</b><span>{_e(cal_sub)}</span></div>
      <div class="title-col">
        <div class="title-row"><h1>{_e(city)}</h1><span class="page-pill">{_e(page_tag)}</span></div>
        <p>{_e(route_cap)}</p>
      </div>
      {f'<div class="local-script">{_e(local_city)}</div>' if local_city and local_city != city else ''}
    </header>
    <div class="map-frame">{map_svg}</div>
    {detail_html}
    <footer class="footer-bar">
      <span class="legend-label">{legend_title}</span>
      {"".join(legend_items)}
      {html_hint}
      {sky_html}
    </footer>
  </div>
</body>
</html>
"""


def render_xhs_posters_for_day(
    trip: dict[str, Any],
    day: dict[str, Any],
    day_no: int,
    ctx: dict[str, Any],
    *,
    map_only: bool = False,
) -> list[str]:
    pages = atlas_pages_for(day, lang=str(trip.get("lang") or "zh"))
    total = len(pages)
    return [
        render_xhs_poster(trip, day, page, ctx, day_no=day_no, page_no=p_no, page_count=total, map_only=map_only)
        for p_no, page in enumerate(pages, 1)
    ]
