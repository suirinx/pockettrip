"""Redesigned 1080 x 1920 Street-Corner Execution Cards & Unified Daily Gallery (每日图册.html).

Modern Boarding-Pass / Pocket-Schedule aesthetic:
- Huge tabular timestamps, crisp card elevation, prominent coral deadline/latest-leave pills
- Automatic pagination (~6 stops per 1080 x 1920 vertical card) so street readability is effortless
- Modern gallery HTML pairing XHS 1280 x 1600 posters with 1080 x 1920 execution cards per day
"""
from __future__ import annotations

from html import escape
from typing import Any
from urllib.parse import quote

from schema_model import format_day_date
from stop_policy import is_en_lang


def _e(v: Any) -> str:
    s = str(v if v is not None else "")
    s = __import__("re").sub(r"(?<=[A-Za-zÀ-ÿ])[’‘](?=[A-Za-zÀ-ÿ])", "'", s)
    s = __import__("re").sub(r"[。；;]\s*·", " ·", s)
    return escape(s, quote=True)


def render_execution_cards_for_day(trip: dict[str, Any], day: dict[str, Any], day_no: int, ctx: dict[str, Any]) -> list[str]:
    en = is_en_lang(trip)
    optional_label = "[Optional] " if en else "[备选] "
    leg_label = "Next leg" if en else "下一程"
    stay_label = "Overnight: " if en else "宿："
    pal = ctx.get("palette") or trip.get("_palette") or {}
    day_colors = pal.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C"]
    day_col = day_colors[(day_no - 1) % len(day_colors)]
    paper = pal.get("paper", "#FAF8F4")
    surface = pal.get("surface", "#FFFFFF")
    ink = pal.get("ink", "#17191C")
    ink_soft = pal.get("ink_soft", "#474B52")
    muted = pal.get("muted", "#767A82")
    hairline = pal.get("hairline", "#E5DFD6")
    accent = pal.get("accent", "#B93B2C")
    accent_soft = pal.get("accent_soft", "#FDF0EE")
    primary = pal.get("primary", "#1E3246")

    stops = day.get("stops") or []
    max_per_page = 5
    num_pages = max(1, (len(stops) + max_per_page - 1) // max_per_page)
    chunks: list[list[dict[str, Any]]] = []
    start_i = 0
    for page_i in range(num_pages):
        rem_stops = len(stops) - start_i
        rem_pages = num_pages - page_i
        take = (rem_stops + rem_pages - 1) // rem_pages
        chunks.append(stops[start_i : start_i + take])
        start_i += take
    total_pages = len(chunks)
    html_pages: list[str] = []

    running_num = 1
    for p_idx, chunk in enumerate(chunks, 1):
        start_num = running_num
        running_num += len(chunk)
        dense_cls = " dense" if len(chunk) >= 5 else ""
        blocks = []
        for offset, stop in enumerate(chunk):
            num = start_num + offset
            t_start = stop.get("start") or ("Flexible" if en else "弹性")
            t_end = stop.get("end") or ""
            leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
            leg_txt = " · ".join(str(leg[k]) for k in ("mode", "line", "detail", "duration") if leg.get(k))
            opt_cls = " opt" if stop.get("optional") else ""
            blocks.append(f"""
            <article class="exec-stop{opt_cls}">
              <div class="exec-time">
                <span class="exec-num" style="background:{day_col}">{num:02d}</span>
                <b>{_e(t_start)}</b>
                {f'<small>{_e(t_end)}</small>' if t_end else ''}
              </div>
              <div class="exec-body">
                <div class="exec-head">
                  <h2>{optional_label if stop.get("optional") else ""}{_e(stop.get("name", ""))}</h2>
                  {f'<span class="st-pill">{_e(stop["status"])}</span>' if stop.get("status") else ''}
                </div>
                {f'<div class="local">{_e(stop["local"])}</div>' if stop.get("local") and stop["local"] != stop.get("name") else ''}
                {f'<p class="act">{_e(stop.get("action") or stop.get("highlight"))}</p>' if (stop.get("action") or stop.get("highlight")) else ''}
                {f'<div class="dl-pill">⏰ {_e(stop["deadline"])}</div>' if stop.get("deadline") else ''}
                {f'<div class="next-leg"><span>{leg_label}</span>{_e(leg_txt)}</div>' if leg_txt else ''}
              </div>
            </article>
            """)

        # Footer Plan B / notes on every card (compact summary on non-final pages so bottom rhythm stays balanced)
        footer_box = ""
        alts = day.get("alternatives") or []
        notes = day.get("notes") or []
        lines = []
        if p_idx == total_pages:
            for a in alts[:2]:
                if isinstance(a, dict):
                    when = _e(a.get("when", ""))
                    label = ("Plan B" + (f" ({when})" if when else "")) if en else f"备选（{when}）"
                    lines.append(f'<div><strong>{label}</strong>{": " if en else "："}{_e(a.get("plan", ""))}</div>')
            for n in notes[:2]:
                lines.append(f'<div>• {_e(n)}</div>')
        else:
            deadline_fmt = "{} ({})" if en else "{}（{}）"
            dls = [deadline_fmt.format(s.get("name"), s["deadline"]) for s in chunk if s.get("deadline")]
            if dls:
                label = "<strong>Deadlines on this page</strong>: " if en else "<strong>本页硬截止提醒</strong>："
                lines.append("<div>" + label + _e((" | " if en else " ｜ ").join(dls[:3])) + "</div>")
            if notes:
                lines.append(f'<div>• {_e(notes[0])}</div>')
        if lines:
            if p_idx == total_pages:
                heading = "Backup plans and reminders" if en else "雨天 / 备选与现场提醒"
            else:
                heading = "Key stops and tips" if en else "本页关键节点与提示"
            footer_box = f'<section class="foot-planb"><div class="fb-title">{heading}</div>{"".join(lines)}</section>'

        html_pages.append(f"""<!doctype html>
<html lang="{'en' if en else 'zh-CN'}">
<head>
<meta charset="utf-8">
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: 1080px; height: 1920px; overflow: hidden; background: {paper}; color: {ink}; font-family: "PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif; -webkit-print-color-adjust: exact; }}
.card {{ width: 1080px; height: 1920px; padding: 38px 42px 34px; display: flex; flex-direction: column; gap: 18px; }}
.head {{ background: {primary}; color: #fff; border-radius: 22px; padding: 26px 30px; display: flex; justify-content: space-between; align-items: center; gap: 18px; flex: none; }}
.head-left .kicker {{ font-size: 18px; font-weight: 800; letter-spacing: 0.14em; opacity: 0.8; }}
.head-left h1 {{ font-family: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif; font-size: 35px; margin-top: 6px; line-height: 1.18; }}
.head-left p {{ font-size: 19px; opacity: 0.88; margin-top: 6px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
.head-right {{ text-align: right; flex: none; }}
.page-badge {{ display: inline-block; background: rgba(255,255,255,0.16); padding: 8px 16px; border-radius: 999px; font-size: 18px; font-weight: 800; font-variant-numeric: tabular-nums; }}
.overnight {{ font-size: 16px; opacity: 0.85; margin-top: 8px; max-width: 280px; line-height: 1.35; }}
.list {{ flex: 1; min-height: 0; overflow: hidden; display: flex; flex-direction: column; justify-content: flex-start; gap: 16px; }}
.list.dense {{ gap: 12px; }}
.exec-stop {{ background: {surface}; border: 1.5px solid {hairline}; border-radius: 18px; padding: 18px 22px; display: grid; grid-template-columns: 142px 1fr; gap: 18px; box-shadow: 0 6px 18px rgba(23,25,28,0.04); }}
.list.dense .exec-stop {{ padding: 14px 20px; border-radius: 16px; gap: 16px; }}
.exec-stop.opt {{ border-style: dashed; background: #FCFBF9; }}
.exec-time {{ display: flex; flex-direction: column; align-items: flex-start; gap: 3px; border-right: 1.5px solid {hairline}; padding-right: 12px; }}
.exec-num {{ width: 40px; height: 40px; border-radius: 11px; color: #fff; font-size: 19px; font-weight: 800; display: grid; place-items: center; font-variant-numeric: tabular-nums; margin-bottom: 3px; }}
.list.dense .exec-num {{ width: 36px; height: 36px; font-size: 17px; }}
.exec-time b {{ font-size: 28px; font-weight: 800; color: {primary}; font-variant-numeric: tabular-nums; line-height: 1.1; }}
.list.dense .exec-time b {{ font-size: 26px; }}
.exec-time small {{ font-size: 17px; color: {muted}; font-variant-numeric: tabular-nums; }}
.exec-head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }}
.exec-head h2 {{ font-size: 25px; font-weight: 800; color: {ink}; line-height: 1.22; }}
.list.dense .exec-head h2 {{ font-size: 22px; }}
.st-pill {{ font-size: 15px; font-weight: 700; color: {primary}; background: {pal.get("badge_bg", "#EDF2F7")}; padding: 3px 11px; border-radius: 999px; }}
.local {{ font-size: 16px; color: {muted}; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.list.dense .local {{ font-size: 14.5px; }}
.act {{ font-size: 19px; color: {ink_soft}; line-height: 1.42; margin-top: 6px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
.list.dense .act {{ font-size: 17.5px; line-height: 1.38; margin-top: 5px; }}
.dl-pill {{ display: inline-block; margin-top: 6px; font-size: 16.5px; font-weight: 800; color: {accent}; background: {accent_soft}; padding: 4px 11px; border-radius: 9px; line-height: 1.35; }}
.list.dense .dl-pill {{ font-size: 15.5px; padding: 3px 10px; margin-top: 5px; }}
.next-leg {{ margin-top: 8px; padding-top: 7px; border-top: 1px dashed {hairline}; font-size: 17px; color: {primary}; font-weight: 600; display: flex; gap: 9px; align-items: baseline; }}
.list.dense .next-leg {{ font-size: 16px; margin-top: 6px; padding-top: 6px; }}
.next-leg span {{ flex: none; font-size: 13.5px; font-weight: 800; background: {pal.get("surface_soft", "#F3EFEA")}; padding: 2px 8px; border-radius: 6px; }}
.foot-planb {{ flex: none; background: {pal.get("surface_soft", "#F3EFEA")}; border: 1.5px solid {hairline}; border-radius: 16px; padding: 14px 20px; font-size: 16.5px; color: {ink_soft}; line-height: 1.46; }}
.fb-title {{ font-size: 15px; font-weight: 800; color: {primary}; letter-spacing: 0.06em; margin-bottom: 5px; }}
.meta-foot {{ flex: none; display: flex; justify-content: space-between; font-size: 15px; color: {muted}; padding-top: 4px; }}
</style>
</head>
<body>
  <div class="card">
    <header class="head">
      <div class="head-left">
        <div class="kicker">EXECUTION CARD · DAY {day_no:02d}</div>
        <h1>{_e(day.get("city", ""))} · {_e(format_day_date(day, day_no, short=True))}</h1>
        <p>{_e(day.get("title", ""))}</p>
      </div>
      <div class="head-right">
        <div class="page-badge">{p_idx} / {total_pages}</div>
        {f'<div class="overnight">{stay_label}{_e(day["overnight"])}</div>' if day.get("overnight") else ''}
      </div>
    </header>
    <main class="list{dense_cls}">{"".join(blocks)}</main>
    {footer_box}
    <footer class="meta-foot"><span>{_e(trip.get("title", ""))}</span><span>{"Version" if en else "版本"} {_e(trip.get("revision", "v1"))} · {"Quick reference" if en else "路口速查卡"}</span></footer>
  </div>
</body>
</html>
""")
    return html_pages


def render_daily_gallery(
    trip: dict[str, Any],
    xhs_files: dict[int, list[str]],
    exec_files: dict[int, list[str]],
) -> str:
    """Modern Daily Gallery HTML (每日图册.html) pairing XHS Posters & Street Execution Cards."""
    en = is_en_lang(trip)
    gallery_title = "Daily gallery" if en else "每日图册"
    handbook = "handbook.html" if trip.get("output_layout") == "portable" else quote("行程总规划.html")
    pal = trip.get("_palette") or {}
    days = trip.get("days") or []

    has_exec = any(exec_files.values())
    grid_min = "290px" if has_exec else "420px"
    sections = []
    for idx, day in enumerate(days, 1):
        posters = xhs_files.get(idx, [])
        cards = exec_files.get(idx, [])
        p_html = "".join(
            f'<figure class="img-card"><img src="{_e(rel)}" alt="{"Illustrated route map" if en else "手绘插画路线图"}">'
            f'<figcaption><span>{"Route map" if en else "小红书手绘路线图"} #{i}</span>'
            f'<a href="{_e(rel)}" download>{"Download full size" if en else "保存高清原图"} ↓</a></figcaption></figure>'
            for i, rel in enumerate(posters, 1)
        )
        c_html = "".join(
            f'<figure class="img-card exec"><img src="{_e(rel)}" alt="{"Detailed schedule" if en else "详细执行图"}">'
            f'<figcaption><span>{"Quick reference" if en else "路口执行图"} #{i}</span>'
            f'<a href="{_e(rel)}" download>{"Download" if en else "保存原图"} ↓</a></figcaption></figure>'
            for i, rel in enumerate(cards, 1)
        )
        sections.append(f"""
        <section class="day-sec" id="g-day-{idx}">
          <div class="day-head">
            <h2>Day {idx:02d} · {_e(day.get("city", ""))}</h2>
            <span>{_e((day.get("date") or "TBD") if en else format_day_date(day, idx))}</span>
          </div>
          <div class="gallery-grid" style="grid-template-columns:repeat(auto-fill,minmax({grid_min},1fr))">{p_html}{c_html}</div>
        </section>
        """)

    return f"""<!doctype html>
<html lang="{'en' if en else 'zh-CN'}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{gallery_title} · {_e(trip.get("title", "Travel guide" if en else "旅行手册"))}</title>
<style>
:root {{
  --paper: {pal.get("paper", "#FAF8F4")};
  --surface: {pal.get("surface", "#FFFFFF")};
  --ink: {pal.get("ink", "#17191C")};
  --muted: {pal.get("muted", "#767A82")};
  --hairline: {pal.get("hairline", "#E5DFD6")};
  --primary: {pal.get("primary", "#1E3246")};
  --serif: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif;
  --sans: "PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",system-ui,sans-serif;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ background: var(--paper); color: var(--ink); font-family: var(--sans); padding-bottom: 48px; }}
.topbar {{ position: sticky; top: 0; z-index: 20; backdrop-filter: blur(14px); background: rgba(250,248,244,0.9); border-bottom: 1px solid var(--hairline); }}
.topbar-in {{ max-width: 1180px; margin: 0 auto; padding: 13px 20px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }}
.brand {{ font-family: var(--serif); font-size: 20px; font-weight: 700; }}
.links {{ margin-left: auto; display: flex; gap: 8px; }}
.links a {{ font-size: 12.5px; font-weight: 700; color: var(--primary); text-decoration: none; background: var(--surface); border: 1px solid var(--hairline); padding: 6px 13px; border-radius: 999px; }}
.links a:hover {{ background: var(--primary); color: #fff; }}
.wrap {{ max-width: 1180px; margin: 0 auto; padding: 20px; display: flex; flex-direction: column; gap: 28px; }}
.day-head {{ display: flex; align-items: baseline; justify-content: space-between; padding-bottom: 8px; border-bottom: 1.5px solid var(--hairline); margin-bottom: 14px; }}
.day-head h2 {{ font-family: var(--serif); font-size: 22px; }}
.day-head span {{ font-size: 13px; color: var(--muted); }}
.gallery-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 16px; }}
.img-card {{ background: var(--surface); border: 1px solid var(--hairline); border-radius: 16px; overflow: hidden; box-shadow: 0 8px 24px rgba(23,25,28,0.05); }}
.img-card img {{ display: block; width: 100%; height: auto; }}
.img-card figcaption {{ display: flex; justify-content: space-between; align-items: center; padding: 10px 14px; font-size: 12.5px; border-top: 1px solid var(--hairline); }}
.img-card a {{ color: var(--primary); font-weight: 700; text-decoration: none; }}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-in">
    <div class="brand">{gallery_title} · {_e(trip.get("title", ""))}</div>
    <nav class="links">
      <a href="{handbook if en else '行程总规划.html'}">{"Offline handbook" if en else "离线总手册"}</a>
      <a href="{handbook + '#day-1' if en else '每日小红书行程.html'}">{"Daily maps" if en else "交互小红书地图"}</a>
    </nav>
  </div>
</header>
<main class="wrap">{"".join(sections)}</main>
</body>
</html>
"""
