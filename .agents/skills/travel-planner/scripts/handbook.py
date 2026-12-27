"""All-in-One Offline Interactive Travel App Handbook (行程总规划.html).

Orchestrator module (split in v5.0.1 into handbook_media, handbook_atlas, handbook_day,
handbook_shopping, handbook_prep, and handbook_styles) keeping the public `render_handbook()`
API 100% backward-compatible.
"""
from __future__ import annotations

import base64
from datetime import date
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from boundary import _scan_url_end
from handbook_day import merge_day_timeline as _merge_day_timeline, render_day_pages
from handbook_i18n import localize_handbook_html, t as _i18n_t
from handbook_media import (
    _TRANSPARENT_GIF,
    _MediaStore,
    _clerk_phrase_for,
    _e,
    _e_safe,
    _font_inline_css,
    _format_stay_label,
    _hhmm_to_min,
    _ic,
    _leaflet_inline_assets,
    _load_handbook_js,
    _minify_inline_css,
    _render_structured_prose,
    _sanitize_text_urls,
    _split_structured_lines,
    _strip_url_query,
    _time_range_mins,
    poster_data_uri as _poster_data_uri,
    poster_thumb_uri as _poster_thumb_uri,
)
from handbook_prep import (
    _split_tel_candidates,
    _tel_href,
    build_rescue_data,
    render_destination_brief as _render_destination_brief,
    render_pass_breakeven_fold as _render_pass_breakeven_fold,
    render_prep_flights as _render_prep_flights,
    render_prep_page,
    render_rescue_dialog,
    solo_tools_dialog as _solo_tools_dialog,
)
from handbook_shopping import collect_shopping_catalog, render_shopping_page
from handbook_styles import render_handbook_css
from ledger import ledger_client_meta, normalize_tax_fx_rules
from maps import route_map
from schema_model import collect_pending_assumptions, format_day_date
from stop_policy import is_en_lang
from transit_calc import pass_breakeven
from trip_identity import resolve_trip_identity

__all__ = [
    "render_handbook",
    "_MediaStore",
    "_poster_data_uri",
    "_poster_thumb_uri",
    "_split_tel_candidates",
    "_tel_href",
    "_merge_day_timeline",
    "_render_destination_brief",
    "_render_prep_flights",
    "_render_pass_breakeven_fold",
    "_solo_tools_dialog",
    "_ic",
    "_e",
    "_e_safe",
    "_hhmm_to_min",
    "_time_range_mins",
    "_split_structured_lines",
    "_render_structured_prose",
    "_format_stay_label",
    "_clerk_phrase_for",
    "_strip_url_query",
    "_sanitize_text_urls",
]


def _render_overview_page(
    trip: dict[str, Any],
    days: list[dict[str, Any]],
    *,
    day_colors: list[str],
    pal: dict[str, Any],
    art_fn: Any,
    media: _MediaStore,
    cover_mid: str,
    assumptions: list[dict[str, Any]],
    has_shopping: bool,
    s_idx_global: int,
) -> str:
    date_span = f"{format_day_date(days[0], 1, short=True)} — {format_day_date(days[-1], len(days), short=True)}" if days else "待定"
    # Collapse only consecutive duplicate cities so round-trip return city is preserved (e.g. Tokyo -> Yokohama -> Tokyo)
    city_seq: list[str] = []
    for d in days:
        c = _sanitize_text_urls(str(d.get("city") or "")).strip()
        if c and (not city_seq or city_seq[-1] != c):
            city_seq.append(c)
    cities = " → ".join(city_seq)
    budget = trip.get("budget")
    if isinstance(budget, dict):
        b_cur = str(budget.get("currency") or "").strip()
        b_rng = str(budget.get("range") or "").strip()
        b_short = b_rng.split("（")[0].strip() if "（" in b_rng else b_rng
        budget_text = " ".join(filter(None, (b_cur, b_short))) or "见预算表"
    else:
        budget_text = str(budget or "见预算表")

    assump_html = ""
    if assumptions:
        scopes = " · ".join(dict.fromkeys(_sanitize_text_urls(str(a.get("scope") or "")).strip() for a in assumptions if a.get("scope")))
        items = "".join(
            f'<li><strong>{_e_safe(a.get("scope"))} · {_e_safe(a.get("item"))}</strong>'
            + (f'<span>兜底：{_e_safe(a["fallback"])}</span>' if a.get("fallback") else "")
            + "</li>"
            for a in assumptions
        )
        assump_html = (
            f'<details class="notice-fold">'
            f'<summary class="notice-summary">'
            f'<span class="notice-badge">{_ic("alert", 14)}<span>出行前必核 {len(assumptions)} 项</span></span>'
            f'<span class="notice-scopes">{_e(scopes or "航班、住宿、交通与天气动态")}</span>'
            f'<span class="notice-chev">展开核对 {_ic("chevron-down", 14, "fold-chev")}</span>'
            f'</summary>'
            f'<div class="notice-body"><ul>{items}</ul></div>'
            f'</details>'
        )

    hotels_html = ""
    hotels = [h for h in (trip.get("hotels") or []) if isinstance(h, dict)]
    if hotels:
        cards = "".join(
            f'<article class="info-card">'
            f'<div class="info-meta">{_ic("bed", 14)}<span>{_e_safe(h.get("area", "住宿"))}</span>'
            + (f'<em>{_e_safe(h.get("nights", ""))}</em>' if h.get("nights") else "")
            + f'</div><h3>{_e_safe(h.get("name", ""))}</h3>'
            + (f'<div class="meta-chip">{_e_safe(h["price"])}</div>' if h.get("price") else "")
            + f'<p>{_e_safe(h.get("reason", ""))}</p></article>'
            for h in hotels
        )
        hotels_html = f'<section class="sec-block"><h2 class="sec-h">住宿方案与核验</h2><div class="grid-2">{cards}</div></section>'

    options_html = ""
    opts = trip.get("options") or []
    if opts:
        cards = "".join(
            f'<article class="info-card">'
            f'<h3>{_e_safe(o.get("name") if isinstance(o, dict) else o)}</h3>'
            f'<p>{_e_safe(o.get("tradeoff") if isinstance(o, dict) else "")}</p></article>'
            for o in opts
        )
        options_html = f'<section class="sec-block"><h2 class="sec-h">路线取舍与弹性方案</h2><div class="grid-2">{cards}</div></section>'

    total_stops_all = sum(len([s for s in (d.get("stops") or []) if isinstance(s, dict)]) for d in days)
    overview_rows = []
    for idx, d in enumerate(days, 1):
        meal_cnt = sum(1 for m in (d.get("meals") or []) if isinstance(m, dict) and m.get("picks"))
        meta_bits = [format_day_date(d, idx), f"{len(d.get('stops') or [])} 站"]
        if meal_cnt:
            meta_bits.append(f"{meal_cnt} 餐")
        if d.get("overnight"):
            ov_lbl = _format_stay_label(d["overnight"], prefix_stay=True, lang=str(trip.get("lang") or "zh"))
            if ov_lbl:
                meta_bits.append(ov_lbl)
        overview_rows.append(f"""
        <li>
          <a href="#day-{idx}" class="folio-card" data-view="day-{idx}">
            <div class="folio-num">{idx:02d}</div>
            <div class="folio-main">
              <strong>{_e_safe(d.get("city", ""))}</strong>
              {f'<span class="folio-sub">{_e_safe(d.get("title", ""))}</span>' if d.get("title") else ''}
              <div class="folio-meta">
                <span>{_e(" · ".join(meta_bits))}</span>
              </div>
            </div>
            <span class="folio-arrow">{_ic("chevron-right", 18)}</span>
          </a>
        </li>
        """)

    return f"""
    <section id="overview" class="page active" data-tab="overview">
      <header class="ov-hero {'has-cover' if cover_mid else ''}">
        <div class="ov-hero-body">
          <h1>{_e_safe(trip.get("title", "旅行总规划"))}</h1>
          {f'<p class="lede">{_e_safe(trip["subtitle"])}</p>' if trip.get("subtitle") else ''}
          <div class="ov-telemetry">
            <span>{_e(date_span)}</span>
            <span class="tel-sep" aria-hidden="true">/</span>
            <span>{len(days)} 天 · {total_stops_all} 站</span>
            <span class="tel-sep" aria-hidden="true">/</span>
            <span class="tel-budget">{_e_safe(budget_text)}</span>
          </div>
          <div class="ov-route-line">{_ic("route", 14)}<span>{_e_safe(cities or f"{len(days)} 天行程")}</span></div>
          <div class="ov-actions">
            <a href="#day-1" data-view="day-1" class="btn-solid">{_ic("compass", 15)}<span>进入 Day 1</span></a>
            <a href="#map-view" data-view="map-view" class="btn-ghost">{_ic("map", 15)}<span>互动地图</span></a>
            {f'<a href="#shopping" data-view="shopping" class="btn-ghost">{_ic("gift", 15)}<span>带回国 ({s_idx_global})</span></a>' if has_shopping else ''}
            <a href="#prep" data-view="prep" class="btn-ghost">{_ic("luggage", 15)}<span>行前清单</span></a>
          </div>
        </div>
        {f'<div class="ov-cover"><img src="{_TRANSPARENT_GIF}" data-media-id="{_e(cover_mid)}" width="640" height="400" alt="{_e_safe(trip.get("title", "旅行封面"))}"></div>' if cover_mid else ''}
      </header>
      <section class="sec-block sec-chapters">
        <h2 class="sec-h">逐日行程目录</h2>
        <ol class="folio-grid{' cols-2' if len(days) in (2, 4) else ''}">{"".join(overview_rows)}</ol>
      </section>
      {assump_html}
      <section class="sec-block">
        <div class="surface-box">
          <div class="box-head">
            <strong>全程路线总览</strong>
            <button type="button" class="chip-btn zoom-map-btn">{_ic("expand", 13)}<span>全屏放大</span></button>
          </div>
          <div class="map-inner">{route_map([dict(d, _overview_day=i) for i, d in enumerate(days, 1)], pal, width=1020, height=560, compact=False, basemap_art=trip.get("overview_basemap"), art_fn=art_fn, media_register=media.register, lang=str(trip.get("lang") or "zh"))}</div>
        </div>
      </section>
      {'<section class="sec-block"><h2 class="sec-h">主线策略与节奏</h2><div class="surface-pad">' + (_render_structured_prose(trip["recommendation"], day_colors) if trip.get("recommendation") else '') + ('<div class="hair-div"></div>' + _render_structured_prose(trip["pace_note"], day_colors, compact=True) if trip.get("pace_note") else '') + '</div></section>' if (trip.get("recommendation") or trip.get("pace_note")) else ''}
      {hotels_html}
      {options_html}
    </section>
    """


_SEARCH_HOST_LABEL = r"[^\s/\\<>\"'`‘’.,;:!?()\[\]{}）】，；。！？]+"
_SEARCH_URL_START_RE = re.compile(
    rf"(?:"
    rf"https?://"
    rf"|(?<![A-Za-z0-9:/])//(?=(?:\[[0-9a-fA-F:.%]+\]|{_SEARCH_HOST_LABEL}(?:\.{_SEARCH_HOST_LABEL})+))"
    rf"|(?<![A-Za-z0-9_.])www\.(?={_SEARCH_HOST_LABEL}(?:\.{_SEARCH_HOST_LABEL})+)"
    rf")",
    re.IGNORECASE,
)


def _strip_search_urls(raw: str) -> str:
    if not raw:
        return ""
    out: list[str] = []
    pos = 0
    for m in _SEARCH_URL_START_RE.finditer(raw):
        if m.start() < pos:
            continue
        is_scheme = m.group(0).lower().endswith("://")
        end = _scan_url_end(raw, m.start(), scan_from=m.end())
        if is_scheme and end <= m.end():
            continue
        out.append(raw[pos:m.start()])
        pos = end
    if pos == 0:
        return raw
    out.append(raw[pos:])
    return "".join(out)


def _clean_search_text(value: Any) -> str:
    txt = _strip_search_urls(str(value or ""))
    txt = _sanitize_text_urls(txt)
    return re.sub(r"\s{2,}", " ", txt).strip()


def _extract_search_url_host(raw: Any) -> str:
    """Extract only a bare hostname from a URL-only title (zero scheme/path/query/token)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = _SEARCH_URL_START_RE.search(s)
    if not m:
        return ""
    end = _scan_url_end(s, m.start(), scan_from=m.end())
    tok = s[m.start():end]
    if tok.startswith("//"):
        tok = "https:" + tok
    elif tok.lower().startswith("www."):
        tok = "https://" + tok
    try:
        from urllib.parse import urlsplit as _us

        host = (_us(tok).hostname or "").strip().lower()
    except Exception:
        return ""
    if not host or host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith(".local"):
        return ""
    return host


def _search_title(raw: Any, fallback: str = "") -> str:
    cleaned = _clean_search_text(raw)
    if cleaned:
        return cleaned
    return _extract_search_url_host(raw) or fallback


def _build_search_index(
    trip: dict[str, Any],
    days: list[dict[str, Any]],
    shopping_catalog: list[dict[str, Any]],
    bookings_list: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Build minimal whitelisted offline search index (ZERO raw trip dump, ZERO URL/query leakage)."""
    en = is_en_lang(trip)
    search_index: list[dict[str, str]] = []
    for d_i, d in enumerate(days, 1):
        pid_d = f"day-{d_i}"
        for s_i, s in enumerate([x for x in (d.get("stops") or []) if isinstance(x, dict)], 1):
            title = _search_title(s.get("name") or "")
            t_str = f"{s.get('start')}–{s.get('end')}" if (s.get("start") and s.get("end")) else str(s.get("start") or "")
            sub = _clean_search_text(" · ".join(filter(None, (t_str, str(s.get("subtitle") or ""), str(s.get("local") or "")))))
            hay = _clean_search_text(" ".join(str(s.get(k) or "") for k in ("name", "subtitle", "local", "highlight", "action", "deadline", "status"))).lower()
            if title and title.lower() not in hay:
                hay = f"{title.lower()} {hay}".strip()
            search_index.append({"kind": "stop", "tag": f"D{d_i} #{s_i}", "title": title, "sub": sub, "hay": hay, "page": pid_d, "target": f"stop-d{d_i}-{s_i}"})
        for m_i, m in enumerate([x for x in (d.get("meals") or []) if isinstance(x, dict) and x.get("picks")], 1):
            valid_picks = [pk for pk in (m.get("picks") or []) if isinstance(pk, dict) and pk.get("name")]
            for p_i, pk in enumerate(valid_picks):
                title = _search_title(pk.get("name") or "")
                sub = _clean_search_text(" · ".join(filter(None, (str(m.get("time") or ""), str(pk.get("specialty") or ""), str(pk.get("price") or "")))))
                hay = _clean_search_text(" ".join(str(v or "") for v in (pk.get("name"), pk.get("local"), pk.get("specialty"), pk.get("note"), m.get("area"), m.get("meal")))).lower()
                if title and title.lower() not in hay:
                    hay = f"{title.lower()} {hay}".strip()
                meal_tag = _clean_search_text(m.get("meal") or ("Food" if en else "美食"))
                search_index.append({"kind": "meal", "tag": f"D{d_i} {meal_tag}", "title": title, "sub": sub, "hay": hay, "page": pid_d, "target": f"meal-d{d_i}-{m_i}", "pick_idx": str(p_i)})
        for a in [x for x in (d.get("alternatives") or []) if isinstance(x, dict)]:
            title = _search_title(a.get("when") or "", "Plan B" if en else "备选方案")
            hay = _clean_search_text(" ".join(str(a.get(k) or "") for k in ("when", "replace", "route", "plan"))).lower()
            if title and title.lower() not in hay:
                hay = f"{title.lower()} {hay}".strip()
            search_index.append({
                "kind": "alt",
                "tag": f"D{d_i} {'Plan B' if en else '备选'}",
                "title": title,
                "sub": _clean_search_text(a.get("route") or a.get("plan") or ""),
                "hay": hay,
                "page": pid_d,
                "target": f"d{d_i}-alts",
            })
    for grp in shopping_catalog:
        for rec in grp["items"]:
            title = _search_title(rec["name"])
            sub = _clean_search_text(" · ".join(filter(None, (rec["price"], rec["buy_at"], rec["local"]))))
            hay = _clean_search_text(" ".join(filter(None, (rec["name"], rec["local"], rec["category"], rec["tag"], rec["store"], rec["buy_at"], rec["clerk_note"], rec["note"], grp["area"])))).lower()
            if title and title.lower() not in hay:
                hay = f"{title.lower()} {hay}".strip()
            search_index.append({"kind": "shop", "tag": _clean_search_text(rec["category"] or ("Shopping" if en else "带回国")), "title": title, "sub": sub, "hay": hay, "page": "shopping", "target": f"shop-item-{rec['idx']}"})
    for st in [x for x in (trip.get("stays") or []) if isinstance(x, dict)]:
        title = _search_title(st.get("name") or "")
        sub = _clean_search_text(" · ".join(filter(None, (str(st.get("location") or ""), str(st.get("status") or "")))))
        hay = _clean_search_text(" ".join(str(st.get(k) or "") for k in ("name", "location", "access", "note"))).lower()
        if title and title.lower() not in hay:
            hay = f"{title.lower()} {hay}".strip()
        search_index.append({"kind": "prep", "tag": "Stay" if en else "住宿", "title": title, "sub": sub, "hay": hay, "page": "overview", "target": "overview"})
    for b in bookings_list:
        title = _search_title(b.get("name") or "")
        sub = _clean_search_text(" · ".join(filter(None, (str(b.get("when") or ""), str(b.get("status") or "")))))
        hay = _clean_search_text(" ".join(str(b.get(k) or "") for k in ("name", "when", "status", "action"))).lower()
        if title and title.lower() not in hay:
            hay = f"{title.lower()} {hay}".strip()
        search_index.append({"kind": "prep", "tag": "Booking" if en else "预约", "title": title, "sub": sub, "hay": hay, "page": "prep", "target": "prep-bookings"})
    if isinstance(trip.get("destination_brief"), dict):
        db = trip["destination_brief"]
        db_parts = [
            _clean_search_text(db.get("visa_rule") or ""),
            _clean_search_text(db.get("power_plug_voltage") or ""),
            _clean_search_text(db.get("payment_ratio") or ""),
            _clean_search_text(db.get("sim_esim_note") or ""),
        ]
        if any(p.strip() for p in db_parts) or db.get("emergency_numbers") or db.get("embassy_contact"):
            sub = " · ".join(filter(None, (db_parts[0], db_parts[1])))
            hay_prefix = "visa emergency police embassy power plug voltage cash card sim esim " if en else "签证 急救 报警 使领馆 插座 电压 现金 刷卡 sim esim "
            hay = (hay_prefix + " ".join(db_parts)).lower()
            search_index.append({
                "kind": "prep",
                "tag": "Brief" if en else "速查",
                "title": "Destination Quick Brief (Visa / Emergency / Power / SIM)" if en else "目的地行前速查（签证/急救/插座/SIM）",
                "sub": sub,
                "hay": hay,
                "page": "prep",
                "target": "prep-brief",
            })
    for f in [x for x in (trip.get("flights") or []) if isinstance(x, dict)]:
        ftitle = _clean_search_text(" · ".join(filter(None, (str(f.get("flight_no") or ""), str(f.get("carrier") or ""))))) or ("Flight Status" if en else "航班动态")
        froute = f"{f.get('dep_iata')} → {f.get('arr_iata')}" if (f.get("dep_iata") and f.get("arr_iata")) else ""
        sub = _clean_search_text(" · ".join(filter(None, (froute, str(f.get("dep_local") or "")))))
        hay = _clean_search_text(" ".join(str(f.get(k) or "") for k in ("flight_no", "carrier", "dep_iata", "arr_iata", "dep_terminal", "arr_terminal", "baggage_summary"))).lower()
        search_index.append({"kind": "prep", "tag": "Flight" if en else "航班", "title": ftitle, "sub": sub, "hay": hay, "page": "prep", "target": "prep-flights"})
    return search_index


def render_handbook(
    trip: dict[str, Any],
    ctx: dict[str, Any],
    *,
    png_map: dict[tuple[int, int], Path] | None = None,
    map_png_map: dict[tuple[int, int], Path] | None = None,
    xhs_rel_map: dict[int, list[str]] | None = None,
    xhs_map_rel_map: dict[int, list[str]] | None = None,
    shopping_png: Path | None = None,
    shopping_rel: str = "",
    atlas_guide: str = "",  # retained for backwards compatibility
    as_of: date | None = None,
    trip_dir: Path | None = None,
    allow_cache: bool | None = None,
    embed_posters: str = "both",
    media_quality: str | None = None,
    use_cache: bool | None = None,
) -> str:
    pal = ctx.get("palette") or trip.get("_palette") or {}
    day_colors = pal.get("day_colors") or ["#C23B2B", "#235784", "#1F6E50", "#6B4E8A", "#B45309", "#3B6478"]
    days = trip.get("days") or []
    region = str(trip.get("region") or trip.get("destination") or "")
    assumptions = collect_pending_assumptions(trip)
    art_fn = ctx.get("art") or (lambda _: "")
    media = _MediaStore()
    png_map = png_map or {}
    map_png_map = map_png_map or {}
    xhs_rel_map = xhs_rel_map or {}
    xhs_map_rel_map = xhs_map_rel_map or {}
    eff_trip_dir = trip_dir if trip_dir is not None else ctx.get("trip_dir")
    eff_allow_cache = bool(ctx.get("allow_cache")) if allow_cache is None else bool(allow_cache)
    eff_media_quality = str(media_quality if media_quality is not None else (ctx.get("media_quality") or "original"))
    eff_use_cache = bool(ctx.get("use_cache", True)) if use_cache is None else bool(use_cache)
    all_passes = pass_breakeven(trip)

    # Cover art from trip.art or day 1 art (deduplicated via media store)
    cover_mid = ""
    for candidate in (trip, *(days[:1])):
        if isinstance(candidate, dict) and candidate.get("art"):
            try:
                cover_uri = art_fn(candidate)
                if cover_uri:
                    cover_mid = media.register(cover_uri)
                    break
            except Exception:
                pass

    # Offline OpenFreeMap overview basemap + per-day higher-zoom street overlays (P3-1, deduplicated via media store)
    offline_overlay = None
    def _valid_basemap_obj(cand: Any) -> tuple[str, list[float]] | None:
        import math

        if not isinstance(cand, dict) or not cand.get("art"):
            return None
        b = cand.get("bounds")
        if not isinstance(b, list) or len(b) != 4:
            return None
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in b):
            return None
        w, s, e, n = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
        if not (w < e and s < n):
            return None
        return str(cand["art"]), [w, s, e, n]

    ov_parsed = _valid_basemap_obj(trip.get("overview_basemap"))
    if ov_parsed is not None:
        try:
            ov_uri = art_fn({"art": ov_parsed[0]})
            ov_mid = media.register(ov_uri)
            if ov_mid:
                offline_overlay = {"media_id": ov_mid, "bounds": ov_parsed[1]}
        except Exception:
            offline_overlay = None

    from atlas_basemap_key import footprint_key

    day_overlays: dict[str, dict[str, Any]] = {}
    for d_i, d_obj in enumerate(days, 1):
        if not isinstance(d_obj, dict):
            continue
        bm_parsed = _valid_basemap_obj(d_obj.get("basemap")) or _valid_basemap_obj(d_obj.get("basemap_art"))
        if bm_parsed is None and isinstance(d_obj.get("atlas_basemaps"), dict) and d_obj["atlas_basemaps"]:
            # Prefer exact footprint_key match for the day's stops before falling back
            day_pts = [
                {"lon": s.get("lon"), "lat": s.get("lat")}
                for s in (d_obj.get("stops") or [])
                if isinstance(s, dict) and s.get("lon") is not None and s.get("lat") is not None
            ]
            fp_k = footprint_key(day_pts) if day_pts else ""
            if fp_k and fp_k in d_obj["atlas_basemaps"]:
                bm_parsed = _valid_basemap_obj(d_obj["atlas_basemaps"][fp_k])
            if bm_parsed is None and len(d_obj["atlas_basemaps"]) == 1:
                bm_parsed = _valid_basemap_obj(next(iter(d_obj["atlas_basemaps"].values())))
        if bm_parsed is None and isinstance(d_obj.get("atlas_pages"), list):
            for pg in d_obj["atlas_pages"]:
                if not isinstance(pg, dict):
                    continue
                bm_parsed = _valid_basemap_obj(pg.get("basemap_art")) or _valid_basemap_obj(pg.get("basemap"))
                if bm_parsed is not None:
                    break
        if bm_parsed is not None:
            try:
                d_uri = art_fn({"art": bm_parsed[0]})
                d_mid = media.register(d_uri)
                if d_mid:
                    day_overlays[str(d_i)] = {"media_id": d_mid, "bounds": bm_parsed[1]}
            except Exception:
                pass

    # 1. Shopping catalog & featured take-home items
    shop_bundle = collect_shopping_catalog(trip, day_colors, art_fn, media)
    has_shopping = shop_bundle["has_shopping"]
    s_idx_global = shop_bundle["s_idx_global"]

    # 2. Overview Page
    overview_page = _render_overview_page(
        trip,
        days,
        day_colors=day_colors,
        pal=pal,
        art_fn=art_fn,
        media=media,
        cover_mid=cover_mid,
        assumptions=assumptions,
        has_shopping=has_shopping,
        s_idx_global=s_idx_global,
    )

    # 3. Daily Pages (Timeline + Posters + Meals + Optional Skip-Stop)
    day_pages, posters_payload, imap_days_payload, bypass_by_stop = render_day_pages(
        trip,
        days,
        day_colors=day_colors,
        region=region,
        pal=pal,
        art_fn=art_fn,
        media=media,
        all_passes=all_passes,
        take_home_featured=shop_bundle["take_home_featured"],
        s_idx_global=s_idx_global,
        png_map=png_map,
        map_png_map=map_png_map,
        xhs_rel_map=xhs_rel_map,
        xhs_map_rel_map=xhs_map_rel_map,
        trip_dir=eff_trip_dir,
        allow_cache=eff_allow_cache,
        embed_posters=embed_posters,
        media_quality=eff_media_quality,
        use_cache=eff_use_cache,
    )

    # 4. Embedded Interactive Leaflet Map Section (#map-view)
    map_page = """
    <section id="map-view" class="page" data-tab="map-view">
      <div class="imap-shell">
        <aside class="imap-side">
          <div class="imap-head">
            <h1>互动路线地图</h1>
            <div class="imap-pills" id="imap-day-pills"></div>
            <div class="imap-sub">
              <span id="imap-summary">加载中…</span>
              <button type="button" class="pf-btn active" id="imap-opt-toggle" aria-pressed="true">虚线备选</button>
            </div>
          </div>
          <div class="imap-list" id="imap-stop-list"></div>
        </aside>
        <div class="imap-stage">
          <div id="imap-canvas"></div>
          <div class="imap-tiles" id="imap-tile-switch">
            <button type="button" class="it-btn active" data-layer="esri">编辑浅灰</button>
            <button type="button" class="it-btn" data-layer="osm">街道详图</button>
            <button type="button" class="it-btn" data-layer="offline">离线底图</button>
          </div>
          <div class="imap-offline" id="imap-offline-banner" role="status" aria-live="polite">离线模式：已切换本地内嵌底图，全部站点与导航链接可直接查看。</div>
          <div class="imap-legend">实线为主线 · 虚线为可选支线 · 点击标点直跳导航</div>
        </div>
      </div>
    </section>
    """

    # 5. Shopping Page & Luggage Weight Bar
    shopping_page, luggage_payload = render_shopping_page(
        trip,
        days,
        shop_bundle,
        media=media,
        shopping_png=shopping_png,
        trip_dir=eff_trip_dir,
        allow_cache=eff_allow_cache,
        media_quality=eff_media_quality,
        use_cache=eff_use_cache,
    )

    # 6. Prep Page & Offline Rescue Card (Micro-feature ②)
    prep_page, bookings_list = render_prep_page(trip, all_passes, as_of=as_of)
    rescue_data = build_rescue_data(trip, region)
    rescue_dialog_html = render_rescue_dialog(rescue_data)
    rescue_btn_html = (
        f'<button type="button" class="theme-btn rescue-btn" id="btn-open-rescue" '
        f'aria-label="回酒店或去机场应急卡" title="一键应急：回酒店 / 去机场" '
        f'aria-haspopup="dialog" aria-controls="rescue-modal">{_ic("home", 16)}</button>'
        if rescue_data["has_any"]
        else ""
    )

    # 7. Payloads (#trip-data + #app-data)
    search_index = _build_search_index(trip, days, shop_bundle["shopping_catalog"], bookings_list)
    trip_json = json.dumps({"search_index": search_index}, ensure_ascii=False).replace("</", "<\\/")
    clerk_local, clerk_zh = _clerk_phrase_for(region, lang=str(trip.get("lang") or "zh"))
    ident = resolve_trip_identity(trip)
    pub_trip_id = ident.public_trip_id
    pub_legacy_ids = list(ident.public_legacy_ids)
    raw_trip_id = str(trip.get("trip_id") or "").strip()
    safe_title_prefix = _sanitize_text_urls(str(trip.get("title", "trip")))[:24]
    legacy_storage_key = "travel-chk-" + safe_title_prefix
    storage_key = f"travel-chk-{pub_trip_id}" if raw_trip_id else legacy_storage_key
    raw_lkm = trip.get("legacy_key_map") if isinstance(trip.get("legacy_key_map"), dict) else {}
    legacy_key_map = {
        _sanitize_text_urls(str(k)): (_sanitize_text_urls(str(v)) if isinstance(v, str) else v)
        for k, v in raw_lkm.items()
    }
    tax_fx = dict(normalize_tax_fx_rules(trip))
    if tax_fx.get("source"):
        tax_fx["source"] = _sanitize_text_urls(tax_fx["source"])
    if tax_fx.get("note"):
        tax_fx["note"] = _sanitize_text_urls(tax_fx["note"])
    solo_meta = ledger_client_meta(trip)
    solo_meta["trip_id"] = pub_trip_id
    solo_meta["legacy_trip_ids"] = pub_legacy_ids
    solo_meta["storage_key"] = f"travel:{pub_trip_id}:solo-ledger:v1"
    solo_tools_html = _solo_tools_dialog(tax_fx)
    data_rev = trip.get("data_revision") if type(trip.get("data_revision")) is int else 1

    # Public-safe opaque flight token mapping across explicit legacy_trip_ids so renamed trips
    # preserve flown-flight confirmations without exposing raw flight IDs.
    from stop_policy import safe_public_entity_token

    legacy_flight_id_map: dict[str, str] = {}
    legacy_tids_for_flt = list(
        dict.fromkeys(
            [
                *pub_legacy_ids,
                *ident.legacy_ids,
                *([ident.trip_id] if ident.trip_id and ident.trip_id != pub_trip_id else []),
            ]
        )
    )
    if legacy_tids_for_flt:
        ambiguous_old_fids: set[str] = set()
        for f_idx, flt in enumerate(trip.get("flights") or [], 1):
            if not isinstance(flt, dict):
                continue
            raw_fid = str(flt.get("flight_id") or flt.get("id") or f"flt-{f_idx:02d}").strip()
            cur_pub_fid = safe_public_entity_token(pub_trip_id, raw_fid, fallback=f"flt-{f_idx:02d}", prefix="flt")
            for ltid in legacy_tids_for_flt:
                old_pub_fid = safe_public_entity_token(ltid, raw_fid, fallback=f"flt-{f_idx:02d}", prefix="flt")
                if not old_pub_fid or old_pub_fid == cur_pub_fid:
                    continue
                if old_pub_fid in legacy_flight_id_map and legacy_flight_id_map[old_pub_fid] != cur_pub_fid:
                    ambiguous_old_fids.add(old_pub_fid)
                else:
                    legacy_flight_id_map[old_pub_fid] = cur_pub_fid
        for amb in ambiguous_old_fids:
            legacy_flight_id_map.pop(amb, None)

    app_lang = str(trip.get("lang") or "zh").strip() or "zh"
    app_payload: dict[str, Any] = {
        "lang": app_lang,
        "media": media.table,
        "posters": posters_payload,
        "imap": {"days": imap_days_payload, "offline_overlay": offline_overlay, "day_overlays": day_overlays},
        "products": shop_bundle["prod_meta_map"],
        "clerk_phrase": {"local": clerk_local, "zh": clerk_zh},
        "trip_id": pub_trip_id,
        "legacy_trip_ids": pub_legacy_ids,
        "data_revision": data_rev,
        "storage_key": storage_key,
        "legacy_storage_key": legacy_storage_key,
        "legacy_key_map": legacy_key_map,
        "tax_fx": tax_fx,
        "solo_ledger": solo_meta,
    }
    if legacy_flight_id_map:
        app_payload["legacy_flight_id_map"] = legacy_flight_id_map
    if luggage_payload is not None:
        app_payload["luggage"] = luggage_payload
    if bypass_by_stop:
        app_payload["bypass"] = bypass_by_stop
    if rescue_data["has_any"]:
        app_payload["rescue"] = {
            "default_stay_id": (rescue_data["default_stay"] or {}).get("id", ""),
            "stays_by_id": rescue_data["stays_by_id"],
            "day_stay_map": rescue_data["day_stay_map"],
        }
    app_data_json = json.dumps(app_payload, ensure_ascii=False).replace("</", "<\\/")

    # Clean 1-row sticky subnav with zero truncation
    day_nav_links = ['<a href="#overview" class="nav-pill active" data-view="overview" aria-current="page">总览</a>']
    for idx, d in enumerate(days, 1):
        tab_lbl = _sanitize_text_urls(str(d.get("tab_label") or "")).strip()
        if not tab_lbl:
            raw_c = _sanitize_text_urls(str(d.get("city") or "")).strip()
            tab_lbl = raw_c.split("·")[-1].strip() if "·" in raw_c else raw_c
            tab_lbl = re.split(r"[、，,与及/]", tab_lbl, maxsplit=1)[0].strip()[:8]
        day_nav_links.append(f'<a href="#day-{idx}" class="nav-pill" data-view="day-{idx}"><b>D{idx}</b> {_e_safe(tab_lbl)}</a>')
    day_nav_links.append('<a href="#map-view" class="nav-pill" data-view="map-view">互动地图</a>')
    if has_shopping:
        day_nav_links.append('<a href="#shopping" class="nav-pill" data-view="shopping">带回国</a>')
    day_nav_links.append('<a href="#prep" class="nav-pill" data-view="prep">行前</a>')

    leaflet_css_tag, leaflet_js_tag = _leaflet_inline_assets()
    p_primary = pal.get("primary", "#1E3246")
    p_accent = pal.get("accent", "#B83B2A")
    css_override = pal if pal.get("_custom") else (pal.get("_override") if isinstance(pal.get("_override"), dict) else None)
    handbook_css = _minify_inline_css(render_handbook_css(p_primary, p_accent, _font_inline_css(), theme_override=css_override))
    hb_js_body = f"\n{_load_handbook_js()}\n"

    def _csp_sha256(script_inner: str) -> str:
        return "sha256-" + base64.b64encode(hashlib.sha256(script_inner.encode("utf-8")).digest()).decode("ascii")

    script_hashes: list[str] = []
    m_leaf = re.match(r"^<script>(.*)</script>$", leaflet_js_tag, flags=re.S)
    if m_leaf:
        script_hashes.append(f"'{_csp_sha256(m_leaf.group(1))}'")
    script_hashes.append(f"'{_csp_sha256(hb_js_body)}'")
    csp_content = (
        "default-src 'none'; "
        f"script-src {' '.join(script_hashes)}; "
        "style-src 'unsafe-inline'; "
        "img-src 'self' data: blob: https://server.arcgisonline.com; "
        "font-src data:; "
        "connect-src 'none'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )
    noscript_msg = _i18n_t("noscript_banner", app_lang)

    license_notice_parts: list[str] = [
        "PocketTrip offline travel handbook | Bundled third-party assets: Leaflet 1.9.4 (BSD-2-Clause), Figtree & JetBrains Mono (SIL OFL 1.1)",
    ]
    _bundled_lic = Path(__file__).resolve().parent.parent / "licenses"
    _lic_dir = _bundled_lic if _bundled_lic.is_dir() else (Path(__file__).resolve().parents[4] / "licenses")
    for _lic_name in ("Leaflet-BSD-2-Clause.txt", "Figtree-OFL-1.1.txt", "JetBrains-Mono-OFL-1.1.txt"):
        _lic_file = _lic_dir / _lic_name
        if _lic_file.is_file():
            _lic_txt = _lic_file.read_text(encoding="utf-8", errors="replace").replace("--", "- -").strip()
            license_notice_parts.append(f"=== {_lic_name} ===\n{_lic_txt}")
    license_comment = "\n\n".join(license_notice_parts)

    html = f"""<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<!--
{license_comment}
-->
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="{csp_content.replace('&', '&amp;').replace('"', '&quot;')}">
<meta name="theme-color" content="#F6FAF8" id="meta-theme-color">
<title>{_e_safe(trip.get("title", "旅行手册"))} · 离线旅行指南</title>
{leaflet_css_tag}
<style>{handbook_css}</style>
<noscript><style>.page{{display:block!important}}.mobile-bar,.fab-top,.search-trigger,.theme-btn,.poster-stage,.imap-shell,.done-compact-bar{{display:none!important}}.noscript-banner{{max-width:1160px;margin:12px auto 0;padding:12px 16px;border-radius:12px;background:#FFF4E5;border:1px solid #F2C98A;color:#6E3806;font-size:13px;line-height:1.55}}</style></noscript>
</head>
<body>
"""
    html_body = f"""
<a href="#main-content" class="skip-link">跳到正文内容</a>
<noscript><div class="noscript-banner" role="alert">{_e(noscript_msg)}</div></noscript>
<header class="topbar">
  <div class="topbar-in">
    <div class="brand"><span class="brand-glyph" aria-hidden="true">{_ic("plane", 16)}</span><span class="brand-txt">{_e_safe(trip.get("title", "旅行总规划"))}</span></div>
    <div class="top-acts">
      <button type="button" class="search-trigger" id="btn-open-search" aria-label="站内速搜">{_ic("search", 15)}<span>搜站点 / 美食 / 商品</span><kbd translate="no">Ctrl&nbsp;K</kbd></button>
      {rescue_btn_html}
      <button type="button" class="theme-btn tool-btn" id="btn-open-solo-tools" aria-label="记账与汇率退税" title="随身工具：记一笔 / 汇率退税" aria-haspopup="dialog" aria-controls="solo-tools-modal">{_ic("wallet", 16)}</button>
      <button type="button" class="theme-btn" id="btn-theme-toggle" aria-label="切换浅色或深色主题" title="切换浅色/深色模式">{_ic("moon", 15, "icon-moon")}{_ic("sun", 15, "icon-sun")}</button>
    </div>
  </div>
  <nav class="subnav" id="subnav" aria-label="主导航"><button type="button" class="today-pill" id="btn-jump-today" hidden></button>{"".join(day_nav_links)}</nav>
</header>

<div class="viewer-warn no-print" id="viewer-warn-banner" role="alert">
  <div><strong>当前处于微信或内置查看器预览，地图跳转可能被拦截</strong>：点右上角「在浏览器中打开 → 选 <b>Chrome</b> / Safari」即可直接唤起地图导航；也可点「复制」粘贴进地图搜索。</div>
  <button type="button" id="viewer-warn-close" aria-label="关闭提示">知道了</button>
</div>
<div class="viewer-warn no-print" id="storage-warn-banner" role="status" aria-live="polite">
  <div id="storage-warn-msg"></div>
  <button type="button" id="storage-warn-close" aria-label="关闭提示">知道了</button>
</div>

<main id="main-content" class="wrap">
  {overview_page}
  {"".join(day_pages)}
  {map_page}
  {shopping_page}
  {prep_page}
</main>

<nav class="mobile-bar{" has-5" if has_shopping else ""}" id="mobile-bar" aria-label="底部主导航">
  <button type="button" class="active" data-jump="overview" aria-current="page">{_ic("compass", 18)}<span>总览</span></button>
  <button type="button" data-jump="day-1">{_ic("calendar", 18)}<span>每日</span></button>
  <button type="button" data-jump="map-view">{_ic("map", 18)}<span>地图</span></button>
  {f'<button type="button" data-jump="shopping">{_ic("gift", 18)}<span>带回国</span></button>' if has_shopping else ''}
  <button type="button" data-jump="prep">{_ic("luggage", 18)}<span>行前</span></button>
</nav>

<dialog class="app-modal" id="leg-modal" aria-labelledby="leg-modal-kicker">
  <div class="modal-head"><span id="leg-modal-kicker">逐段换乘与导航</span><button type="button" class="modal-close" data-close-modal="leg-modal" aria-label="关闭">{_ic("close", 15)}</button></div>
  <div class="modal-body" id="leg-modal-body"></div>
</dialog>

<dialog class="app-modal" id="product-lightbox" aria-labelledby="plb-title">
  <div class="modal-head"><strong id="plb-title">商品包装图</strong><button type="button" class="modal-close" data-close-modal="product-lightbox" aria-label="关闭">{_ic("close", 15)}</button></div>
  <div class="plb-stage"><img id="plb-img" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" width="600" height="450" alt="商品实拍图"></div>
  <div class="plb-info">
    <div class="plb-clerk-card">
      <strong id="plb-clerk-local" translate="no"></strong>
      <small id="plb-clerk-zh"></small>
    </div>
    <div class="plb-local" id="plb-local" translate="no"></div>
    <div class="plb-zh" id="plb-zh"></div>
    <div class="plb-clue" id="plb-clue"></div>
    <div class="plb-acts">
      <button type="button" class="btn-solid sm" id="plb-copy">{_ic("copy", 13)}<span>复制当地商品名</span></button>
      <button type="button" class="btn-ghost" id="plb-toggle-buy">{_ic("check", 13)}<span>记为已买</span></button>
    </div>
  </div>
</dialog>

<dialog class="app-modal" id="poster-lightbox" aria-labelledby="lb-title">
  <div class="modal-head"><strong id="lb-title">手绘交互路线图</strong><button type="button" class="modal-close" data-close-modal="poster-lightbox" aria-label="关闭">{_ic("close", 15)}</button></div>
  <div class="lb-viewport" id="lb-viewport">
    <div class="lb-wrap" id="lb-wrap">
      <img id="lb-img" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" width="1280" height="1240" alt="手绘路线图放大">
      <svg class="hit-svg" id="lb-hit" viewBox="0 0 1280 1600"></svg>
    </div>
  </div>
  <div class="lb-dock">
    <button type="button" class="p-btn" id="lb-ver-toggle">切换完整长图</button>
    <button type="button" class="p-btn" id="lb-fit">适应</button>
    <button type="button" class="p-btn" id="lb-minus" aria-label="缩小路线图">－</button>
    <span id="lb-scale" style="font-size:12px;font-weight:700;min-width:44px;text-align:center;font-variant-numeric:tabular-nums">100%</span>
    <button type="button" class="p-btn" id="lb-plus" aria-label="放大路线图">＋</button>
    <a class="p-btn p-save" id="lb-save" href="#" download>保存当前图</a>
  </div>
</dialog>

<dialog class="app-modal" id="map-modal" aria-labelledby="map-modal-title">
  <div class="modal-head"><strong id="map-modal-title">路线总览图放大</strong><button type="button" class="modal-close" data-close-modal="map-modal" aria-label="关闭">{_ic("close", 15)}</button></div>
  <div class="modal-body" id="map-modal-body"></div>
</dialog>

<dialog class="app-modal" id="search-modal" aria-label="站内离线速搜">
  <div class="modal-head"><strong>站内离线速搜</strong><button type="button" class="modal-close" data-close-modal="search-modal" aria-label="关闭">{_ic("close", 15)}</button></div>
  <div class="search-input-wrap"><input type="search" id="search-input" name="q" aria-label="站内搜索景点、餐厅、伴手礼或酒店" placeholder="搜景点、餐厅、伴手礼、药妆、免税或酒店…" autocomplete="off"></div>
  <div class="search-filter-bar" id="search-filter-bar" role="group" aria-label="搜索筛选">
    <button type="button" class="pf-btn active" data-sr-filter="all" aria-pressed="true">全部</button>
    <button type="button" class="pf-btn" data-sr-filter="pending" aria-pressed="false">未完成事项</button>
  </div>
  <div class="search-results" id="search-results"></div>
</dialog>

{rescue_dialog_html}
{solo_tools_html}

<button type="button" class="fab-top" id="fab-top" aria-label="回到顶部">{_ic("arrow-up", 17)}</button>
<div class="copy-toast" id="copy-toast" role="status" aria-live="polite"></div>

<script id="trip-data" type="application/json">{trip_json}</script>
<script id="app-data" type="application/json">{app_data_json}</script>
{leaflet_js_tag}
<script>{hb_js_body}</script>
</body>
</html>
"""
    from handbook_media import render_icon_sprite

    used_icons = set(re.findall(r'href="#hb-ic-([a-z0-9-]+)"', html_body)) | {
        "alert", "check", "chevron-down", "nav", "clock", "map", "pin",
    }
    html = html + render_icon_sprite(used_icons) + html_body
    return localize_handbook_html(html, app_lang)
