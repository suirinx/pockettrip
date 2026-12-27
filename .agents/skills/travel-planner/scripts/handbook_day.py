"""Daily itinerary timeline, meals (P1 cand_id dedupe), optional skip-stop bypass, and day pages."""
from __future__ import annotations

from html import escape as _html_escape
from pathlib import Path
import re
from typing import Any

from atlas_data import MODES, normalize_mode
from geo_nav import place_nav_links
from handbook_atlas import build_day_posters_and_stage
from handbook_media import (
    _TRANSPARENT_GIF,
    _MediaStore,
    _e,
    _e_safe,
    _format_stay_label,
    _hhmm_to_min,
    _ic,
    _render_structured_prose,
    _sanitize_text_urls,
    _strip_url_query,
    _time_range_mins,
)
from handbook_prep import render_pass_breakeven_fold
from schema_model import day_stay, format_day_date, stop_bookings
from stop_policy import evaluate_stop_policy, is_en_lang
from time_calc import browser_zone_label, compute_day_stop_instants, resolve_meal_window
from transit_calc import day_queue_margins


def merge_day_timeline(day: dict[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    """Interleave sightseeing stops and day meals into a single chronological sequence."""
    stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
    meals = [m for m in (day.get("meals") or []) if isinstance(m, dict) and m.get("picks")]

    before_map: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    after_map: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    unanchored: list[tuple[int, dict[str, Any]]] = []
    stop_ids = {str(s.get("stop_id") or "") for s in stops}

    for m_idx, m in enumerate(meals, 1):
        b_id = str(m.get("before_stop") or "").strip()
        a_id = str(m.get("after_stop") or "").strip()
        if b_id and b_id in stop_ids:
            before_map.setdefault(b_id, []).append((m_idx, m))
        elif a_id and a_id in stop_ids:
            after_map.setdefault(a_id, []).append((m_idx, m))
        else:
            unanchored.append((m_idx, m))

    leading_meals: list[tuple[int, dict[str, Any]]] = []
    if unanchored:
        stop_mins = [(_hhmm_to_min(s.get("start")), str(s.get("stop_id") or "")) for s in stops]
        for m_idx, m in unanchored:
            ms, _ = _time_range_mins(m.get("time"))
            if ms is None or not stops:
                after_map.setdefault(str(stops[-1].get("stop_id") or "") if stops else "__end__", []).append((m_idx, m))
                continue
            first_s = stop_mins[0][0]
            if first_s is not None and ms < first_s:
                leading_meals.append((m_idx, m))
                continue
            chosen_sid = str(stops[-1].get("stop_id") or "")
            for s_min, sid in stop_mins:
                if s_min is not None and s_min <= ms:
                    chosen_sid = sid
            after_map.setdefault(chosen_sid, []).append((m_idx, m))

    timeline: list[tuple[str, int, dict[str, Any]]] = []
    for m_idx, m in leading_meals:
        timeline.append(("meal", m_idx, m))
    for s_idx, stop in enumerate(stops, 1):
        sid = str(stop.get("stop_id") or "")
        for m_idx, m in before_map.get(sid, []):
            timeline.append(("meal", m_idx, m))
        timeline.append(("stop", s_idx, stop))
        for m_idx, m in after_map.get(sid, []):
            timeline.append(("meal", m_idx, m))
    for m_idx, m in after_map.get("__end__", []):
        timeline.append(("meal", m_idx, m))
    return timeline


def resolve_meal_cand_ids(valid_picks: list[dict[str, Any]], meal_key: str) -> list[str]:
    """Generate unique candidate IDs for a meal, skipping any explicit cand_id already claimed."""
    used: set[str] = set()
    for pk in valid_picks:
        explicit = str(pk.get("cand_id") or pk.get("id") or "").strip()
        if explicit:
            used.add(explicit)

    out: list[str] = []
    for p_i, pk in enumerate(valid_picks):
        explicit = str(pk.get("cand_id") or pk.get("id") or "").strip()
        if explicit:
            out.append(explicit)
            continue
        seq = p_i + 1
        cand = f"{meal_key}-c{seq:02d}"
        while cand in used:
            seq += 1
            cand = f"{meal_key}-c{seq:02d}"
        used.add(cand)
        out.append(cand)
    return out


def _is_optional_stop(stop: dict[str, Any]) -> tuple[bool, str, str]:
    pol = evaluate_stop_policy(stop)
    status_raw = str(stop.get("status") or "").strip()
    opt_reason = _sanitize_text_urls(pol["optional_reason"]).strip() if pol["optional_reason"] else ""
    return bool(pol["is_optional"]), opt_reason, status_raw


def _resolve_stop_pos(stops: list[dict[str, Any]], day_id: str, ref: Any) -> int | None:
    if type(ref) is int and 1 <= ref <= len(stops):
        return ref - 1
    if isinstance(ref, str):
        key = ref.strip()
        if key.isdigit():
            val = int(key)
            if 1 <= val <= len(stops):
                return val - 1
        for i, st in enumerate(stops):
            sid = str(st.get("stop_id") or st.get("id") or f"{day_id}-s{i + 1:02d}").strip()
            if sid == key or str(st.get("name") or "").strip() == key:
                return i
    return None


_EN_MODES: dict[str, str] = {
    "walk": "Walk",
    "metro": "Metro",
    "rail": "Rail",
    "bus": "Bus",
    "taxi": "Taxi",
    "ferry": "Ferry",
    "flight": "Flight",
    "drive": "Drive",
    "cable": "Cable car",
    "shuttle": "Shuttle",
}


def _leg_duration_upper_and_text(leg: dict[str, Any], *, lang: str = "zh") -> tuple[int | None, str]:
    """Extract numeric duration ONLY from structured `duration_min` (P1: never regex-parse free text like '1小时20分钟')."""
    is_en = str(lang or "zh").strip().lower().startswith("en")
    raw = leg.get("duration_min")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw, (f"{raw} min" if is_en else f"{raw} 分钟")
    if isinstance(raw, list) and len(raw) == 2 and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in raw):
        lo, hi = min(raw), max(raw)
        if is_en:
            return hi, (f"{lo}–{hi} min" if lo != hi else f"{lo} min")
        return hi, (f"{lo}–{hi} 分钟" if lo != hi else f"{lo} 分钟")
    txt = str(leg.get("duration") or "").strip()
    return None, txt


def compute_optional_stop_bypass(
    day: dict[str, Any],
    day_id: str,
    day_stops: list[dict[str, Any]],
    s_idx: int,
    *,
    lang: str = "zh",
) -> dict[str, Any]:
    """Resolve matching `bypass_legs` bridge & conservative saved min for an optional stop (Micro-feature ①)."""
    is_en = str(lang or "zh").strip().lower().startswith("en")
    unknown_lbl = "Unknown" if is_en else "未知"
    pos = s_idx - 1
    stop = day_stops[pos]

    prev_pos = _resolve_stop_pos(day_stops, day_id, stop.get("link_from"))
    if prev_pos is None or prev_pos >= pos:
        prev_pos = next((i for i in range(pos - 1, -1, -1) if not _is_optional_stop(day_stops[i])[0]), pos - 1 if pos > 0 else None)

    next_pos = _resolve_stop_pos(day_stops, day_id, stop.get("rejoin"))
    if next_pos is None or next_pos <= pos:
        next_pos = next((i for i in range(pos + 1, len(day_stops)) if not _is_optional_stop(day_stops[i])[0]), pos + 1 if pos + 1 < len(day_stops) else None)

    next_name = str(day_stops[next_pos].get("name") or "") if next_pos is not None else ""
    prev_name = str(day_stops[prev_pos].get("name") or "") if prev_pos is not None else ""

    if prev_pos is None or next_pos is None:
        return {
            "has_bridge": False,
            "route_text": "",
            "saved_min": None,
            "saved_text": unknown_lbl,
            "next_stop_name": next_name,
        }

    # Search bypass_legs (and direct route_legs) for prev_pos -> next_pos
    matched_leg: dict[str, Any] | None = None
    for pool in (day.get("bypass_legs") or [], day.get("route_legs") or []):
        for lg in pool:
            if not isinstance(lg, dict):
                continue
            fp = _resolve_stop_pos(day_stops, day_id, lg.get("from_stop_id") or lg.get("from"))
            tp = _resolve_stop_pos(day_stops, day_id, lg.get("to_stop_id") or lg.get("to"))
            if fp == prev_pos and tp == next_pos:
                matched_leg = lg
                break
        if matched_leg is not None:
            break

    if matched_leg is None:
        return {
            "has_bridge": False,
            "route_text": "",
            "saved_min": None,
            "saved_text": unknown_lbl,
            "next_stop_name": next_name,
        }

    mode_key = normalize_mode(matched_leg.get("mode"))
    if is_en:
        mode_lbl = _EN_MODES.get(mode_key, str(matched_leg.get("mode") or "Direct"))
    else:
        mode_lbl = MODES.get(mode_key, str(matched_leg.get("mode") or "直达"))
    line = _sanitize_text_urls(matched_leg.get("line") or "").strip()
    dur_upper, dur_txt = _leg_duration_upper_and_text(matched_leg, lang=lang)
    buf = matched_leg.get("buffer_min") if (type(matched_leg.get("buffer_min")) is int and matched_leg["buffer_min"] >= 0) else 0

    buf_txt = (f"incl. {buf}m buffer" if is_en else f"含缓冲 {buf} 分") if buf else ""
    route_bits = [b for b in (mode_lbl, line, dur_txt, buf_txt) if b]
    sep = ": " if is_en else "："
    route_text = f"{prev_name} → {next_name}{sep}{' · '.join(route_bits)}" if route_bits else f"{prev_name} → {next_name}"

    saved_min: int | None = None
    prev_end = _hhmm_to_min(day_stops[prev_pos].get("end") or day_stops[prev_pos].get("start"))
    next_start = _hhmm_to_min(day_stops[next_pos].get("start"))
    if dur_upper is not None and prev_end is not None and next_start is not None:
        gap = next_start - prev_end
        if gap < 0:
            gap += 24 * 60
        saved_min = max(0, gap - (dur_upper + buf))

    if saved_min is not None:
        saved_text = f"~{saved_min} min saved" if is_en else f"约省 {saved_min} 分钟"
    else:
        saved_text = unknown_lbl
    return {
        "has_bridge": True,
        "route_text": route_text,
        "saved_min": saved_min,
        "saved_text": saved_text,
        "next_stop_name": next_name,
    }


def render_day_pages(
    trip: dict[str, Any],
    days: list[dict[str, Any]],
    *,
    day_colors: list[str],
    region: str,
    pal: dict[str, Any],
    art_fn: Any,
    media: _MediaStore,
    all_passes: list[dict[str, Any]],
    take_home_featured: list[dict[str, Any]],
    s_idx_global: int,
    png_map: dict[tuple[int, int], Path],
    map_png_map: dict[tuple[int, int], Path],
    xhs_rel_map: dict[int, list[str]],
    xhs_map_rel_map: dict[int, list[str]],
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    embed_posters: str = "both",
    media_quality: str = "original",
    use_cache: bool = True,
) -> tuple[list[str], dict[str, list[dict[str, Any]]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Render all Day 1..N sections, poster payloads, interactive map payloads, and bypass metadata."""
    day_pages: list[str] = []
    posters_payload: dict[str, list[dict[str, Any]]] = {}
    imap_days_payload: list[dict[str, Any]] = []
    bypass_by_stop: dict[str, dict[str, Any]] = {}

    for idx, day in enumerate(days, 1):
        color = day_colors[(idx - 1) % len(day_colors)]
        day_id = str(day.get("day_id") or f"d{idx}").strip()
        day_stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
        stop_by_id: dict[str, tuple[int, dict[str, Any]]] = {}
        for si_m, st_m in enumerate(day_stops, 1):
            sid_m = str(st_m.get("stop_id") or st_m.get("id") or f"{day_id}-s{si_m:02d}").strip()
            stop_by_id[sid_m] = (si_m, st_m)
        stop_instants = compute_day_stop_instants(day, default_tail_min=45)
        instant_by_idx = {r["index"]: r for r in stop_instants}
        queue_margins_day = day_queue_margins(trip, day)
        has_day_queue = bool(queue_margins_day)

        sheets_for_day, poster_stage_html = build_day_posters_and_stage(
            day,
            idx,
            day_id,
            day_stops,
            stop_by_id,
            region=region,
            nav_provider=str(trip.get("nav_provider") or ""),
            pal=pal,
            art_fn=art_fn,
            media=media,
            png_map=png_map,
            map_png_map=map_png_map,
            xhs_rel_map=xhs_rel_map,
            xhs_map_rel_map=xhs_map_rel_map,
            trip_dir=trip_dir,
            allow_cache=allow_cache,
            lang=str(trip.get("lang") or "zh"),
            embed_posters=embed_posters,
            media_quality=media_quality,
            use_cache=use_cache,
        )
        posters_payload[f"day-{idx}"] = sheets_for_day

        merged_tl = merge_day_timeline(day)
        timeline_html_items: list[str] = []
        imap_stops: list[dict[str, Any]] = []
        total_trackable = 0

        for kind, item_idx, obj in merged_tl:
            if kind == "stop":
                s_idx = item_idx
                stop = obj
                total_trackable += 1
                t_start = stop.get("start") or ""
                t_end = stop.get("end") or ""
                nav = place_nav_links(
                    name=str(stop.get("name") or ""),
                    local=str(stop.get("local") or ""),
                    city=str(day.get("city") or ""),
                    region=region,
                    lat=stop.get("lat"),
                    lon=stop.get("lon"),
                    coord_system="wgs84",
                    place_url=str(stop.get("place_url") or ""),
                    nav_provider=str(stop.get("nav_provider") or trip.get("nav_provider") or ""),
                    lang=str(trip.get("lang") or "zh"),
                )
                leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
                leg_txt = _sanitize_text_urls(
                    " · ".join(str(leg[k]) for k in ("mode", "line", "detail", "duration") if leg.get(k))
                ).strip()
                is_opt, opt_reason, status_raw = _is_optional_stop(stop)
                opt_cls = " optional" if is_opt else ""
                opt_badge_html = '<span class="pill-opt">非必去 · 备选</span>' if is_opt else ""
                opt_note_html = (
                    f'<div class="opt-note-bar"><strong>择优调整：</strong>{_e(opt_reason)}</div>'
                    if opt_reason and opt_reason != status_raw
                    else ""
                )
                bks = [b for b in stop_bookings(trip, stop) if "全程" not in str(b.get("scope") or "")]
                bk_html = (
                    '<div class="transit-strip"><span class="strip-tag">预约</span>'
                    + '<div class="transit-txt">'
                    + "；".join(f"{_e_safe(b.get('name'))}（{_e(b.get('requirement') or '')}）" for b in bks)
                    + ' · <a href="#prep-bookings" data-view="prep" class="inline-link">看预约清单</a></div></div>'
                    if bks
                    else ""
                )
                nav_cta_label = (
                    "高德导航到此站" if nav["provider"] == "amap"
                    else ("Apple 导航到此站" if nav["provider"] == "apple" else "Google 导航到此站")
                )
                next_btn_html = (
                    f'<a class="nav-primary" href="{_e(nav["from_me_url"])}" target="_blank" rel="noopener">'
                    f'{_ic("nav", 13)}<span>{nav_cta_label}</span></a>'
                )
                copy_target = str(stop.get("local") or stop.get("name") or "").strip()
                copy_btn_html = (
                    f'<button type="button" class="copy-pill" data-copy="{_e(copy_target)}" title="复制当地地名">{_ic("copy", 13)}<span>复制地名</span></button>'
                    if copy_target
                    else ""
                )
                sub_txt = _sanitize_text_urls(stop.get("subtitle") or "").strip()
                sub_html = f'<div class="stop-sub">{_e(sub_txt)}</div>' if sub_txt else ""
                action_txt = _sanitize_text_urls(stop.get("action") or stop.get("highlight") or "").strip()
                pin_suffix = " Pin" if is_en_lang(trip) else "定位"
                secondary_nav_links = [
                    f'<a href="{_e(nav["primary_url"])}" target="_blank" rel="noopener">{_e(nav["primary_label"])}{pin_suffix}</a>',
                    f'<a href="{_e(nav["secondary_url"])}" target="_blank" rel="noopener">{_e(nav["secondary_label"])}</a>',
                    f'<a href="{_e(nav["place_url"])}" target="_blank" rel="noopener">地点详情</a>' if nav.get("place_url") else "",
                ]
                sec_nav_html = '<div class="nav-pills nav-sec">' + "".join(x for x in secondary_nav_links if x) + "</div>"
                stop_key = str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{s_idx:02d}").strip()
                explicit_stop_id = bool(
                    getattr(stop, "_explicit_stop_id", stop.get("_explicit_stop_id", bool(stop.get("stop_id") or stop.get("id"))))
                )
                explicit_id_flag = "1" if explicit_stop_id else "0"
                stop_composite_key = f"{day_id}:stop:{stop_key}"
                day_id_attr = _html_escape(day_id, quote=True)
                stop_key_attr = _html_escape(stop_key, quote=True)
                stop_comp_attr = _html_escape(stop_composite_key, quote=True)
                typo_stop_key_attr = (
                    f' data-typo-legacy-key="{_e(stop_composite_key)}"'
                    if _e(stop_composite_key) != stop_comp_attr
                    else ""
                )
                def _clean_scalar_text(val: Any) -> str:
                    if val is None or isinstance(val, bool):
                        return ""
                    return str(val).strip()

                raw_stop_name_val = _sanitize_text_urls(_clean_scalar_text(stop.get("name"))).strip()
                raw_stop_name_attr = _html_escape(raw_stop_name_val, quote=True)
                raw_stop_local_val = _sanitize_text_urls(_clean_scalar_text(stop.get("local"))).strip()
                raw_stop_local_attr = (
                    f' data-stop-local="{_html_escape(raw_stop_local_val, quote=True)}"'
                    if raw_stop_local_val
                    else ""
                )
                field_note_html = (
                    f'<details class="field-note-fold no-print">'
                    f'<summary>{_ic("list", 12)}<span>现场随手记</span></summary>'
                    f'<textarea class="field-note-input" rows="2" '
                    f'data-field-note="{stop_comp_attr}"{typo_stop_key_attr} data-day-id="{day_id_attr}" '
                    f'data-stop-id="{stop_key_attr}" data-explicit-id="{explicit_id_flag}" '
                    f'data-stop-name="{raw_stop_name_attr}"{raw_stop_local_attr} '
                    f'placeholder="记一条现场备忘（支持多行，自动随回家包带回）" aria-label="现场随手记"></textarea>'
                    f'</details>'
                )
                more_inner = (
                    (f'<p class="action-p">{_e(action_txt)}</p>' if action_txt else "")
                    + bk_html
                    + sec_nav_html
                    + field_note_html
                )
                more_label = "详细攻略 · 更多地图" if action_txt else "更多地图入口"
                more_html = f'<details class="stop-more" open><summary>{_ic("chevron-right", 13, "sum-chev")}<span>{more_label}</span></summary><div class="stop-more-body">{more_inner}</div></details>'
                s_min = _hhmm_to_min(t_start)
                e_min = _hhmm_to_min(t_end)
                stop_zone = browser_zone_label(stop.get("zone") or day.get("zone") or "")
                inst = instant_by_idx.get(s_idx) or {}
                s_utc = str(inst.get("start_utc") or "")
                e_utc = str(inst.get("end_utc") or "")
                qm = queue_margins_day.get(stop_key)
                q_utc = str(qm.get("max_queue_until_utc") or "") if isinstance(qm, dict) else ""
                time_attrs = (
                    (f' data-start-min="{s_min}"' if s_min is not None else "")
                    + (f' data-end-min="{e_min}"' if e_min is not None else "")
                    + (f' data-start-utc="{_e(s_utc)}"' if s_utc else "")
                    + (f' data-end-utc="{_e(e_utc)}"' if e_utc else "")
                    + (f' data-max-queue-utc="{_e(q_utc)}"' if q_utc else "")
                    + (f' data-stop-zone="{_e(stop_zone)}"' if stop_zone else "")
                    + (' data-optional="1"' if is_opt else "")
                )
                time_compact = f"{t_start}–{t_end}" if (t_start and t_end) else (t_start or "弹性")
                focus_nav_url = nav["from_me_url"]

                # Micro-feature ①: compact 「跳过」 button ONLY on optional (非必去) stops
                skip_btn_html = ""
                skip_bridge_html = ""
                if is_opt:
                    pol = evaluate_stop_policy(stop)
                    trip_lang = str(trip.get("lang") or "zh").strip()
                    is_en_trip = trip_lang.lower().startswith("en")
                    bypass_info = compute_optional_stop_bypass(day, day_id, day_stops, s_idx, lang=trip_lang)
                    bypass_by_stop[stop_composite_key] = bypass_info
                    lock_attr = (
                        f' data-lock-warn="{_e(",".join(pol["lock_reasons"]))}"'
                        if pol["requires_skip_warning"]
                        else ""
                    )
                    skip_btn_html = (
                        f'<button type="button" class="stop-skip-btn" data-skip-stop="{stop_comp_attr}"{lock_attr} '
                        f'aria-pressed="false" title="跳过此非必去站并切至下一站">{_ic("skip", 12)}<span>跳过</span></button>'
                    )
                    if bypass_info["has_bridge"]:
                        bridge_summary = (
                            f'Bypass: {bypass_info["route_text"]} · {bypass_info["saved_text"]}'
                            if is_en_trip
                            else f'桥接：{bypass_info["route_text"]} · 省时 {bypass_info["saved_text"]}'
                        )
                    else:
                        bridge_summary = (
                            "Bypass route & time saved: unknown (navigate directly to next stop)"
                            if is_en_trip
                            else "桥接路线与省时：未知（请直接导航至下一站）"
                        )
                    skip_bridge_html = (
                        f'<div class="skip-bridge-strip" data-skip-bridge="{stop_comp_attr}">'
                        f'<span class="skip-tag">已跳过</span><span>{_e(bridge_summary)}</span></div>'
                    )

                dl_clean = _sanitize_text_urls(stop.get("deadline") or "").strip()
                timeline_html_items.append(f"""
                <li class="tl-item stop-card{opt_cls}" id="stop-d{idx}-{s_idx}" data-item-kind="stop" data-day-id="{day_id_attr}" data-stop-id="{stop_key_attr}" data-explicit-id="{explicit_id_flag}" data-stop-key="{stop_comp_attr}"{typo_stop_key_attr} data-stop-name="{raw_stop_name_attr}"{raw_stop_local_attr} data-legacy-key="{stop_key_attr}" data-day-key="day-{idx}" data-label="#{s_idx:02d} {_e_safe(stop.get('name', ''))}" data-time="{_e(time_compact)}" data-nav-url="{_e(focus_nav_url)}"{time_attrs}>
                  <div class="done-compact-bar">
                    <span class="dc-check">{_ic("check", 12)}</span>
                    <span class="dc-time">{_e(t_start or "弹性")}</span>
                    <span class="dc-num">#{s_idx:02d}</span>
                    <strong class="dc-name">{_e_safe(stop.get("name", ""))}</strong>
                    <div class="dc-acts">
                      <button type="button" class="dc-btn" data-peek-stop="{stop_comp_attr}">展开</button>
                      <button type="button" class="dc-btn dc-undo" data-clear-stop="{stop_comp_attr}">撤销</button>
                    </div>
                  </div>
                  {skip_bridge_html}
                  <div class="tl-card-main">
                    <div class="stop-rail">
                      <span class="stop-dot">{s_idx:02d}</span>
                      <div class="stop-time"><b>{_e(t_start or "弹性")}</b>{f'<small>{_e(t_end)}</small>' if t_end else ''}</div>
                    </div>
                    <div class="stop-content">
                      <div class="stop-top">
                        <div class="stop-title-col">
                          <h3>{_e_safe(stop.get("name", ""))}</h3>
                          {sub_html}
                          {f'<div class="local-sub"><span class="loc-tag">当地对照</span><b translate="no">{_e(stop["local"])}</b></div>' if stop.get("local") and stop["local"] != stop.get("name") else ''}
                        </div>
                        <div class="stop-top-acts">
                          {opt_badge_html}
                          {f'<span class="status-pill">{_e_safe(status_raw)}</span>' if status_raw and not is_opt else ''}
                          {skip_btn_html}
                          <button type="button" class="stop-done-btn" data-done-stop="{stop_comp_attr}" aria-pressed="false">{_ic("check", 12)}<span>打卡</span></button>
                        </div>
                      </div>
                      {opt_note_html}
                      {f'<div class="deadline-bar">{_ic("clock", 13)}<span>{_e(dl_clean)}</span></div>' if dl_clean else ''}
                      <div class="nav-pills">
                        {next_btn_html}
                        {copy_btn_html}
                      </div>
                      {f'<div class="transit-strip"><span class="strip-tag">下一程</span><div class="transit-txt">{_e(leg_txt)}</div></div>' if leg_txt else ''}
                      {more_html}
                    </div>
                  </div>
                </li>
                """)

                imap_stops.append({
                    "index": s_idx,
                    "stop_id": stop.get("stop_id", stop_key),
                    "name": _sanitize_text_urls(stop.get("name") or ""),
                    "local": raw_stop_local_val,
                    "time": "–".join(str(stop[k]) for k in ("start", "end") if stop.get(k)),
                    "status": _sanitize_text_urls(status_raw),
                    "deadline": dl_clean,
                    "action": action_txt,
                    "optional": is_opt,
                    "optional_note": opt_reason,
                    "link_from": (
                        stop.get("link_from")
                        if isinstance(stop.get("link_from"), int) and not isinstance(stop.get("link_from"), bool)
                        else (_sanitize_text_urls(stop.get("link_from") or "") if stop.get("link_from") else stop.get("link_from"))
                    ),
                    "rejoin": (
                        stop.get("rejoin")
                        if isinstance(stop.get("rejoin"), int) and not isinstance(stop.get("rejoin"), bool)
                        else (_sanitize_text_urls(stop.get("rejoin") or "") if stop.get("rejoin") else stop.get("rejoin"))
                    ),
                    "lat": stop.get("lat"),
                    "lon": stop.get("lon"),
                    "leg": leg_txt,
                    "nav": {
                        "provider": nav["provider"],
                        "primary_label": nav["primary_label"],
                        "primary_url": nav["primary_url"],
                        "from_me_url": nav["from_me_url"],
                        "secondary_label": nav["secondary_label"],
                        "secondary_url": nav["secondary_url"],
                    },
                })
            else:
                m_idx = item_idx
                m = obj
                total_trackable += 1
                meal_key = str(m.get("meal_id") or m.get("id") or f"{day_id}-m{m_idx:02d}").strip()
                meal_composite_key = f"{day_id}:meal:{meal_key}"
                day_id_attr = _html_escape(day_id, quote=True)
                meal_key_attr = _html_escape(meal_key, quote=True)
                meal_comp_attr = _html_escape(meal_composite_key, quote=True)
                typo_meal_key_attr = (
                    f' data-typo-legacy-key="{_e(meal_composite_key)}"'
                    if _e(meal_composite_key) != meal_comp_attr
                    else ""
                )
                meal_fallback_lbl = "Meal" if is_en_lang(trip) else "用餐"
                m_lbl = str(m.get("meal") or meal_fallback_lbl).strip()
                m_time = str(m.get("time") or "").strip()
                m_area = _sanitize_text_urls(m.get("area") or "").strip()
                ms, me = _time_range_mins(m_time)
                m_win = resolve_meal_window(m, day)
                m_s_utc = str(m_win.get("start_utc") or "")
                m_e_utc = str(m_win.get("end_utc") or "")
                m_time_attrs = (
                    (f' data-start-min="{ms}"' if ms is not None else "")
                    + (f' data-end-min="{me}"' if me is not None else "")
                    + (f' data-start-utc="{_e(m_s_utc)}"' if m_s_utc else "")
                    + (f' data-end-utc="{_e(m_e_utc)}"' if m_e_utc else "")
                )
                t_parts = re.findall(r"(?:[01]?\d|2[0-3]):[0-5]\d", m_time)
                m_t_start = t_parts[0] if t_parts else (m_time[:5] or meal_fallback_lbl)
                m_t_end = t_parts[1] if len(t_parts) > 1 else ""

                valid_picks = [pk for pk in (m.get("picks") or []) if isinstance(pk, dict) and pk.get("name")]
                cand_ids = resolve_meal_cand_ids(valid_picks, meal_key)
                pick_rows_html: list[str] = []
                first_pick_nav_url = ""
                for p_i, (pk, cand_id) in enumerate(zip(valid_picks, cand_ids)):
                    r_nav = place_nav_links(
                        name=str(pk.get("name") or ""),
                        local=str(pk.get("local") or ""),
                        city=str(day.get("city") or ""),
                        region=region,
                        lat=pk.get("lat"),
                        lon=pk.get("lon"),
                        coord_system="wgs84",
                        place_url=str(pk.get("place_url") or ""),
                        nav_provider=str(pk.get("nav_provider") or trip.get("nav_provider") or ""),
                        lang=str(trip.get("lang") or "zh"),
                    )
                    if not first_pick_nav_url:
                        first_pick_nav_url = r_nav["from_me_url"]
                    pills = []
                    if pk.get("price"):
                        pills.append(f'<span class="mp-price">{_e(pk["price"])}</span>')
                    if pk.get("hours"):
                        pills.append(f'<span class="mp-tag">{_e(pk["hours"])}</span>')
                    if pk.get("pay"):
                        pills.append(f'<span class="mp-pay">{_e(pk["pay"])}</span>')
                    spec_h = f'<div class="mp-spec">招牌 · {_e_safe(pk["specialty"])}</div>' if pk.get("specialty") else ""
                    note_h = f'<p class="mp-note">{_e_safe(pk["note"])}</p>' if pk.get("note") else ""
                    r_copy = str(pk.get("local") or pk.get("name") or "").strip()
                    r_loc_h = (
                        f'<div class="mp-local"><span class="loc-tag">当地店招</span><span translate="no">{_e(pk["local"])}</span></div>'
                        if pk.get("local") and pk["local"] != pk["name"]
                        else ""
                    )
                    cand_id_attr = _html_escape(cand_id, quote=True)
                    typo_cand_id_attr = (
                        f' data-typo-cand-id="{_e(cand_id)}"'
                        if _e(cand_id) != cand_id_attr
                        else ""
                    )
                    pick_rows_html.append(f"""
                    <div class="meal-pick-row" data-meal-key="{meal_comp_attr}" data-pick-idx="{p_i}" data-cand-id="{cand_id_attr}"{typo_cand_id_attr} data-pick-name="{_e_safe(pk['name'])}" data-pick-nav="{_e(r_nav['from_me_url'])}">
                      <div class="mp-row-top">
                        <div class="mp-row-title">
                          <div class="mp-name-line">
                            <span class="mp-chosen-badge">{_ic("check", 11)}已选定</span>
                            <strong>{_e_safe(pk["name"])}</strong>
                          </div>
                          {r_loc_h}
                        </div>
                        <div class="mp-row-acts">
                          <button type="button" class="meal-pick-btn" data-select-meal="{meal_comp_attr}" data-pick-idx="{p_i}">就吃这家</button>
                        </div>
                      </div>
                      {f'<div class="mp-tags">{"".join(pills)}</div>' if pills else ''}
                      {spec_h}
                      {note_h}
                      <div class="mp-row-foot">
                        <a class="mp-nav-link" href="{_e(r_nav["from_me_url"])}" target="_blank" rel="noopener">{_ic("nav", 12)}<span>导航去吃</span></a>
                        {f'<button type="button" class="copy-pill" data-copy="{_e(r_copy)}">{_ic("copy", 12)}<span>复制店名</span></button>' if r_copy else ''}
                      </div>
                    </div>
                    """)

                alt_count = max(0, len(valid_picks) - 1)
                timeline_html_items.append(f"""
                <li class="tl-item stop-card meal-card" id="meal-d{idx}-{m_idx}" data-item-kind="meal" data-day-id="{day_id_attr}" data-meal-id="{meal_key_attr}" data-stop-key="{meal_comp_attr}" data-meal-key="{meal_comp_attr}"{typo_meal_key_attr} data-legacy-key="{meal_key_attr}" data-day-key="day-{idx}" data-label="{_e(m_lbl)}" data-base-label="{_e(m_lbl)} · {_e(m_area.split('（')[0])}" data-time="{_e(m_time or m_lbl)}" data-nav-url="{_e(first_pick_nav_url)}" data-base-nav-url="{_e(first_pick_nav_url)}" data-alt-count="{alt_count}"{m_time_attrs}>
                  <div class="done-compact-bar">
                    <span class="dc-check">{_ic("check", 12)}</span>
                    <span class="dc-time">{_e(m_t_start)}</span>
                    <span class="dc-num meal-tag">{_e(m_lbl)}</span>
                    <strong class="dc-name" data-meal-compact-name="{meal_comp_attr}">{_e(m_lbl)} · {_e(m_area.split("（")[0])}</strong>
                    <div class="dc-acts">
                      <button type="button" class="dc-btn" data-peek-stop="{meal_comp_attr}">展开</button>
                      <button type="button" class="dc-btn dc-undo" data-clear-stop="{meal_comp_attr}">撤销</button>
                    </div>
                  </div>
                  <div class="tl-card-main">
                    <div class="stop-rail">
                      <span class="stop-dot meal-dot">{_ic("utensils", 14)}</span>
                      <div class="stop-time"><b>{_e(m_t_start)}</b>{f'<small>{_e(m_t_end)}</small>' if m_t_end else ''}</div>
                    </div>
                    <div class="stop-content">
                      <div class="stop-top">
                        <div class="stop-title-col">
                          <h3>{_e(m_lbl)}推荐 <span class="meal-count-hint" data-meal-hint="{meal_comp_attr}">{len(valid_picks)} 选 1</span></h3>
                          {f'<div class="stop-sub">{_e(m_area)}</div>' if m_area else ''}
                        </div>
                        <div class="stop-top-acts">
                          {f'<button type="button" class="meal-swap-btn" data-toggle-meal-alts="{meal_comp_attr}" hidden>{_ic("swap", 12)}<span>换一家（其余 {alt_count} 家）</span></button>' if alt_count > 0 else ''}
                          <button type="button" class="stop-done-btn" data-done-stop="{meal_comp_attr}" aria-pressed="false">{_ic("check", 12)}<span>已吃</span></button>
                        </div>
                      </div>
                      <div class="meal-picks-list" data-meal-list="{meal_comp_attr}">
                        {"".join(pick_rows_html)}
                      </div>
                    </div>
                  </div>
                </li>
                """)

        imap_days_payload.append({
            "day_index": idx,
            "date_short": format_day_date(day, idx, short=True),
            "city": _sanitize_text_urls(day.get("city", "")),
            "color": color,
            "stops": imap_stops,
        })

        alts = [a for a in (day.get("alternatives") or []) if isinstance(a, dict)]
        alt_html = ""
        if alts:
            alt_cards = []
            for a in alts:
                route_s = _sanitize_text_urls(a.get("route") or "").strip()
                route_h = ""
                if route_s:
                    segs = [s.strip() for s in route_s.split("→") if s.strip()]
                    chain = '<span class="h-alt-arr">→</span>'.join(f'<span class="h-alt-node">{_e(s)}</span>' for s in segs)
                    route_h = f'<div class="h-alt-route"><span class="h-alt-rlbl">路线</span><div class="h-alt-chain">{chain}</div></div>'
                tl_items = [t for t in (a.get("timeline") or []) if isinstance(t, dict) and t.get("stop")]
                tl_h = ""
                if tl_items:
                    rows_tl = "".join(
                        f'<div class="h-alt-tl-row"><span class="h-alt-t">{_e(t.get("time", ""))}</span>'
                        f'<b>{_e_safe(t.get("stop", ""))}</b>'
                        + (f'<small>{_e_safe(t["note"])}</small>' if t.get("note") else "")
                        + "</div>"
                        for t in tl_items
                    )
                    tl_h = f'<div class="h-alt-tl">{rows_tl}</div>'
                plan_h = f'<p class="h-alt-plan">{_e_safe(a["plan"])}</p>' if a.get("plan") else ""
                alt_cards.append(
                    f'<div class="alt-item">'
                    f'<div class="alt-item-head"><strong>{_e_safe(a.get("when", "按需切换"))}</strong>'
                    + (f'<span class="rep-tag">{_e_safe(a["replace"])}</span>' if a.get("replace") else "")
                    + f'</div>{route_h}{tl_h}{plan_h}</div>'
                )
            alt_html = (
                f'<details class="fold-card" id="d{idx}-alts">'
                f'<summary>{_ic("route", 15)}<span>弹性开关与备选路线（{len(alts)} 套精准方案）</span>{_ic("chevron-down", 14, "fold-chev")}</summary>'
                f'<div class="fold-body">{"".join(alt_cards)}</div></details>'
            )

        notes = day.get("notes") or []
        notes_html = (
            '<div class="info-card"><h3>当日避坑与提醒</h3><ul class="clean-ul">'
            + "".join(f"<li>{_e_safe(n)}</li>" for n in notes)
            + "</ul></div>"
            if notes
            else ""
        )

        stay_obj = day_stay(trip, day)
        stay_card_html = ""
        if stay_obj:
            s_det = _sanitize_text_urls(
                " · ".join(filter(None, (stay_obj.get("location"), stay_obj.get("access"), stay_obj.get("check_in"), stay_obj.get("check_out"), stay_obj.get("note"))))
            ).strip()
            s_local_h = (
                f'<div class="local-sub"><span class="loc-tag">当地对照</span><b translate="no">{_e(stay_obj["local"])}</b></div>'
                if stay_obj.get("local") and stay_obj["local"] != stay_obj.get("name")
                else ""
            )
            s_copy_txt = str(stay_obj.get("local") or stay_obj.get("location") or stay_obj.get("name") or "").strip()
            s_copy_btn = f'<button type="button" class="copy-pill" data-copy="{_e(s_copy_txt)}">{_ic("copy", 12)}<span>复制地址</span></button>' if s_copy_txt else ""
            s_clean_url = _strip_url_query(stay_obj.get("url"))
            s_link = f'<a href="{_e(s_clean_url)}" target="_blank" rel="noopener" class="inline-link">酒店官方信息 ↗</a>' if s_clean_url else ""
            s_foot = f'<div class="card-foot-acts">{s_copy_btn}{s_link}</div>' if (s_copy_btn or s_link) else ""
            stay_card_html = (
                f'<div class="info-card">'
                f'<div class="info-meta">{_ic("bed", 14)}<span>当晚住宿</span><em>{_e_safe(stay_obj.get("status", ""))}</em></div>'
                f'<h3>{_e_safe(stay_obj.get("name", ""))}</h3>{s_local_h}<p>{_e(s_det)}</p>{s_foot}</div>'
            )

        take_home_end_html = ""
        if idx == len(days) and take_home_featured:
            th_cards = []
            for rec in take_home_featured:
                img_h = (
                    f'<button type="button" class="th-photo" data-open-product="{rec["pid"]}" aria-label="放大查看 {_e(rec["name"])} 包装图">'
                    f'<img src="{_TRANSPARENT_GIF}" width="320" height="240" data-media-id="{rec["media_id"]}" alt="{_e(rec["name"])}">'
                    f'<span class="th-zoom-hint">{_ic("zoom", 12)}</span></button>'
                    if rec["media_id"]
                    else f'<div class="th-photo th-noimg">{_ic("gift", 24)}</div>'
                )
                th_cards.append(f"""
                <article class="th-card">
                  {img_h}
                  <div class="th-body">
                    <strong>{_e(rec["name"])}</strong>
                    <span class="th-cat">{_e(rec["category"])}</span>
                    <div class="th-meta">
                      <span class="th-price">{_e(rec["price"])}</span>
                      <span class="th-where">{_e(rec["buy_at"])}</span>
                    </div>
                  </div>
                </article>
                """)
            take_home_end_html = f"""
            <section class="takehome-recap" id="d{idx}-takehome">
              <div class="th-head">
                <div>
                  <h2>旅途收官 · 推荐带回国好物</h2>
                  <p>离境前照图选购，点击任意商品图可全屏放大直接指给店员看</p>
                </div>
                <a href="#shopping" data-view="shopping" class="btn-solid sm">{_ic("bag", 14)}<span>查看全部 {s_idx_global} 款图鉴</span></a>
              </div>
              <div class="th-shelf">{"".join(th_cards)}</div>
            </section>
            """

        summary_block = (
            f'<details class="hero-summary-fold" open><summary>{_ic("list", 14)}<span>本日定位、天气与节奏要点</span>{_ic("chevron-down", 14, "fold-chev")}</summary>'
            f'<div class="hero-sum-body">{_render_structured_prose(day["summary"], day_colors, compact=True)}</div></details>'
            if day.get("summary")
            else ""
        )
        day_zone = browser_zone_label(day.get("zone") or "")
        day_date_iso = str(day.get("date") or "")
        stay_chip_raw = stay_obj.get("name") if stay_obj else (day.get("overnight") or "")
        stay_chip_short = _format_stay_label(stay_chip_raw, prefix_stay=False, lang=str(trip.get("lang") or "zh"))

        day_passes = [p for p in all_passes if day_id in (p.get("covered_days") or [])]
        day_pass_html = render_pass_breakeven_fold(day_passes, scope_id=f"d{idx}-pass-fold", title="本日适用通票", extra_cls="pass-day-fold")
        queue_pill_html = f'<span class="nu-queue-pill" data-nu-queue="day-{idx}" hidden></span>' if has_day_queue else ""

        day_pager_html = ""
        if len(days) > 1:
            prev_link = (
                f'<a class="day-pager-btn" href="#day-{idx - 1}" data-view="day-{idx - 1}">← <span>上一天</span> <b>D{idx - 1}</b></a>'
                if idx > 1
                else '<span class="day-pager-spacer"></span>'
            )
            next_link = (
                f'<a class="day-pager-btn next" href="#day-{idx + 1}" data-view="day-{idx + 1}"><b>D{idx + 1}</b> <span>下一天</span> →</a>'
                if idx < len(days)
                else '<span class="day-pager-spacer"></span>'
            )
            day_pager_html = f'<nav class="day-pager no-print" aria-label="逐日翻页">{prev_link}{next_link}</nav>'

        day_pages.append(f"""
        <section id="day-{idx}" class="page" data-tab="itinerary" data-day="{idx}" data-day-id="{_html_escape(day_id, quote=True)}" data-date="{_e(day_date_iso)}" data-zone="{_e(day_zone)}">
          <header class="day-head">
            <div class="day-head-row">
              <h1>{_e_safe(day.get("city", ""))}</h1>
              <a class="day-map-link" href="#map-view" data-view="map-view" data-map-day="{idx}">{_ic("map", 13)}<span>互动地图</span></a>
            </div>
            <div class="day-head-meta">
              <span class="day-date-txt">Day {idx:02d} · {_e(format_day_date(day, idx))}</span>
              {f'<span class="day-stay-txt">{_ic("bed", 13)}{_e(stay_chip_short)}</span>' if stay_chip_short else ''}
            </div>
          </header>

          <div class="day-cockpit">
            <aside class="day-side-rail">
              <div class="next-up-bar" id="next-up-day-{idx}" data-next-bar="day-{idx}">
                <div class="nu-left">
                  <span class="nu-glyph" aria-hidden="true">{_ic("nav", 18)}</span>
                  <div class="nu-text">
                    <small data-nu-status="day-{idx}">当前下一站</small>
                    <strong data-nu-title="day-{idx}">加载中…</strong>
                    {queue_pill_html}
                  </div>
                </div>
                <div class="nu-acts">
                  <a class="nu-nav-btn" data-nu-nav="day-{idx}" href="#" target="_blank" rel="noopener">{_ic("nav", 13)}<span>导航</span></a>
                  <button type="button" class="nu-jump-btn" data-jump-next="day-{idx}">定位</button>
                </div>
              </div>

              {poster_stage_html}
              {summary_block}
            </aside>

            <div class="day-main-col">
              <div class="day-jump-bar" data-day-prog="day-{idx}">
                <div class="day-prog-meta">
                  <span class="day-prog-txt" data-day-prog-txt="day-{idx}">已完成 0 / {total_trackable}</span>
                  <div class="day-prog-track"><div class="day-prog-fill" data-day-prog-fill="day-{idx}"></div></div>
                </div>
                <div class="day-bar-acts">
                  <button type="button" class="chip-btn accent-soft" data-jump-now="day-{idx}" title="按当地当前时刻定位">{_ic("clock", 13)}<span>现在</span></button>
                  <button type="button" class="chip-btn" data-filter-pending="day-{idx}" aria-pressed="false">仅看未完成</button>
                  <button type="button" class="chip-btn" data-toggle-cards="day-{idx}">紧凑速览</button>
                  <button type="button" class="chip-btn" data-expand-all-done="day-{idx}" hidden>展开已打卡</button>
                </div>
              </div>
              {day_pass_html}

              <h2 class="sr-only">本日执行时间轴</h2>
              <ol class="timeline" id="d{idx}-timeline" data-day-timeline="day-{idx}">{"".join(timeline_html_items)}</ol>
              <div class="empty-state day-pending-empty" data-pending-empty="day-{idx}" hidden>本日事项已全部完成</div>
              {take_home_end_html}
              {alt_html}
              {f'<h2 class="sr-only">住宿与当日提醒</h2><div class="day-foot-cards" id="d{idx}-foot">{stay_card_html}{notes_html}</div>' if (stay_card_html or notes_html) else ''}
              {day_pager_html}
            </div>
          </div>
        </section>
        """)

    return day_pages, posters_payload, imap_days_payload, bypass_by_stop
