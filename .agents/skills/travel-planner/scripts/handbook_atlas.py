"""Atlas poster sheets, strict multi-page hotspot resolution (P0-B), and collapsible stage HTML."""
from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any

from atlas_data import atlas_pages_for
from atlas_hitareas import hotspots_for
from boundary import sanitize_public_url
from geo_nav import place_nav_links
from handbook_media import (
    _TRANSPARENT_GIF,
    _MediaStore,
    _e,
    _ic,
    _sanitize_text_urls,
    poster_data_uri,
    poster_thumb_uri,
)
from maps import route_map
from route_legs import build_legs
from stop_policy import is_en_lang

_MODE_ZH_TO_EN: dict[str, str] = {
    "步行": "Walk",
    "地铁": "Subway",
    "巴士": "Bus",
    "火车": "Train",
    "航班": "Flight",
    "打车": "Taxi",
    "公交轨交": "Transit",
    "驾车": "Drive",
    "渡轮": "Ferry",
    "骑行": "Bike",
    "交通": "Transit",
    "交通待定": "Transit TBD",
}


def _finite_coord(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def _extract_raw_target_coords(
    leg: dict[str, Any],
    pages: list[dict[str, Any]],
    p_idx: int,
) -> tuple[float | None, float | None]:
    """Return original target point coordinates preserved on the leg or raw page point."""
    lat = _finite_coord(leg.get("target_lat"))
    lon = _finite_coord(leg.get("target_lon"))
    if lat is not None and lon is not None:
        return lat, lon
    to_page = leg.get("to_page") if isinstance(leg.get("to_page"), int) else p_idx
    to_local = leg.get("to") if isinstance(leg.get("to"), int) else None
    if to_local is not None and 1 <= to_page <= len(pages):
        pts = pages[to_page - 1].get("points") or []
        if 1 <= to_local <= len(pts) and isinstance(pts[to_local - 1], dict):
            pt = pts[to_local - 1]
            p_lat = _finite_coord(pt.get("lat"))
            p_lon = _finite_coord(pt.get("lon"))
            if p_lat is not None and p_lon is not None:
                return p_lat, p_lon
    return None, None


def build_day_posters_and_stage(
    day: dict[str, Any],
    idx: int,
    day_id: str,
    day_stops: list[dict[str, Any]],
    stop_by_id: dict[str, tuple[int, dict[str, Any]]],
    *,
    region: str,
    pal: dict[str, Any],
    art_fn: Any,
    media: _MediaStore,
    png_map: dict[tuple[int, int], Path],
    map_png_map: dict[tuple[int, int], Path],
    xhs_rel_map: dict[int, list[str]],
    xhs_map_rel_map: dict[int, list[str]],
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    nav_provider: str = "",
    lang: str = "zh",
    embed_posters: str = "both",
    media_quality: str = "original",
    use_cache: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Build interactive poster leg payloads (P0-B safe) and the collapsible poster stage HTML."""
    embed_mode = str(embed_posters or "both").strip().lower()
    sheets_for_day: list[dict[str, Any]] = []
    pages = atlas_pages_for(day)
    is_multipage = len(pages) > 1

    for p_idx, page in enumerate(pages, 1):
        if embed_mode == "svg-only":
            break
        p_path = png_map.get((idx, p_idx))
        m_path = map_png_map.get((idx, p_idx))
        if embed_mode == "map-only":
            if not (m_path and m_path.is_file()) and not (p_path and p_path.is_file()):
                continue
        elif not p_path or not p_path.is_file():
            continue
        legs = build_legs(day, page, p_idx, region=region, nav_provider=nav_provider)
        spots = hotspots_for(day, page, legs, region=region)
        leg_records: list[dict[str, Any]] = []

        for l_i, (leg, hs) in enumerate(zip(legs, spots)):
            to_sid = str(leg.get("to_stop_id") or "").strip()
            from_sid = str(leg.get("from_stop_id") or "").strip()
            to_day_idx = leg.get("to_day_index")
            from_day_idx = leg.get("from_day_index")
            ts: dict[str, Any] | None = None

            if to_sid:
                if to_sid not in stop_by_id:
                    raise ValueError(f"{day_id} 路段目标 to_stop_id={to_sid!r} 不在当天站点列表中。")
                resolved_idx, ts = stop_by_id[to_sid]
                if isinstance(to_day_idx, int) and to_day_idx != resolved_idx:
                    raise ValueError(
                        f"{day_id} 路段目标冲突：to_stop_id={to_sid!r} 对应第 {resolved_idx} 站，与 to_day_index={to_day_idx} 不一致。"
                    )
                to_day_idx = resolved_idx
            elif isinstance(to_day_idx, int) and 1 <= to_day_idx <= len(day_stops):
                ts = day_stops[to_day_idx - 1]
                to_sid = str(ts.get("stop_id") or ts.get("id") or f"{day_id}-s{to_day_idx:02d}").strip()
            else:
                # P0-B: NEVER silently fall back from page-local `leg["to"]` to full-day index!
                if is_multipage:
                    raise ValueError(
                        f"{day_id} 第 {p_idx} 幅分幅地图路段 {leg.get('from')}→{leg.get('to')}"
                        f"（{leg.get('destination') or ''}）无法唯一映射到全日站点，禁止回退到图幅局部序号，请补充 source_stop 或 stop_id。"
                    )
                if day_stops:
                    raise ValueError(
                        f"{day_id} 路段 {leg.get('from')}→{leg.get('to')}"
                        f"（{leg.get('destination') or ''}）无法映射到全日站点，请补充 source_stop 或 stop_id。"
                    )

            if is_multipage and not from_sid and not (isinstance(from_day_idx, int) and 1 <= from_day_idx <= len(day_stops)):
                raise ValueError(
                    f"{day_id} 第 {p_idx} 幅分幅地图路段 {leg.get('from')}→{leg.get('to')}"
                    f"（起点 {leg.get('origin') or ''}）无法唯一映射到全日站点，请补充 source_stop 或 stop_id。"
                )

            raw_t_lat, raw_t_lon = _extract_raw_target_coords(leg, pages, p_idx)
            stop_lat = _finite_coord(ts.get("lat")) if isinstance(ts, dict) else None
            stop_lon = _finite_coord(ts.get("lon")) if isinstance(ts, dict) else None

            # Cross-check raw target coords against resolved stop coords to block silent mis-binding
            if (
                raw_t_lat is not None
                and raw_t_lon is not None
                and stop_lat is not None
                and stop_lon is not None
                and (abs(raw_t_lat - stop_lat) > 0.015 or abs(raw_t_lon - stop_lon) > 0.015)
            ):
                raise ValueError(
                    f"{day_id} 第 {p_idx} 幅路段目标坐标与站点 {to_sid}（{ts.get('name', '')}）不一致："
                    f"leg=({raw_t_lat:.4f},{raw_t_lon:.4f}) vs stop=({stop_lat:.4f},{stop_lon:.4f})。"
                )

            target_lat = raw_t_lat if raw_t_lat is not None else stop_lat
            target_lon = raw_t_lon if raw_t_lon is not None else stop_lon

            to_from_me = ""
            if isinstance(ts, dict):
                to_from_me = place_nav_links(
                    name=str(ts.get("name") or ""),
                    local=str(ts.get("local") or ""),
                    city=str(day.get("city") or ""),
                    region=region,
                    lat=ts.get("lat"),
                    lon=ts.get("lon"),
                    coord_system="wgs84",
                    place_url=str(ts.get("place_url") or ""),
                    nav_provider=str(ts.get("nav_provider") or nav_provider or ""),
                )["from_me_url"]

            en_mode = is_en_lang(lang)
            _nav_zh_to_en = {
                "": "Navigate",
                "在线导航": "Navigate",
                "Google 导航": "Google Maps",
                "Apple 导航": "Apple Maps",
                "高德路线导航": "Amap Directions",
                "高德导航": "Amap Directions",
            }
            clean_steps = []
            for st_raw in (leg.get("steps") or []):
                if not isinstance(st_raw, dict):
                    continue
                st_copy = dict(st_raw)
                if st_copy.get("text"):
                    st_copy["text"] = _sanitize_text_urls(st_copy["text"])
                if st_copy.get("url"):
                    st_copy["url"] = sanitize_public_url(st_copy["url"], allow_nav_query=True)
                if en_mode and st_copy.get("nav_label"):
                    raw_sn = str(st_copy["nav_label"])
                    st_copy["nav_label"] = _nav_zh_to_en.get(raw_sn, raw_sn)
                clean_steps.append(st_copy)

            exit_card_out = None
            raw_ec = leg.get("exit_card")
            if isinstance(raw_ec, dict):
                ec_local = _sanitize_text_urls(raw_ec.get("exit_local") or "").strip()
                ec_land = _sanitize_text_urls(raw_ec.get("landmark") or "").strip()
                ec_rejoin = _sanitize_text_urls(raw_ec.get("rejoin") or "").strip()
                ec_mid = ""
                if raw_ec.get("image"):
                    try:
                        ec_uri = art_fn({"art": raw_ec["image"]})
                        if ec_uri:
                            ec_mid = media.register(ec_uri)
                    except Exception:
                        ec_mid = ""
                if any((ec_local, ec_land, ec_rejoin, ec_mid)):
                    exit_card_out = {
                        "exit_local": ec_local,
                        "landmark": ec_land,
                        "rejoin": ec_rejoin,
                        "media_id": ec_mid,
                    }

            dl_raw = leg.get("deadline")
            dl_clean = None
            if isinstance(dl_raw, dict):
                dl_clean = dict(dl_raw)
                if dl_clean.get("display"):
                    dl_clean["display"] = _sanitize_text_urls(dl_clean["display"])
                if dl_clean.get("explanation"):
                    dl_clean["explanation"] = _sanitize_text_urls(dl_clean["explanation"])
                if en_mode:
                    _miss_map = {
                        "已核对的交通耗时": "verified transit duration",
                        "预留缓冲分钟数": "buffer minutes",
                        "到达目标类型": "anchor type (target/booked)",
                        "耗时与缓冲的依据": "duration & buffer basis",
                        "起终点的明确时区": "origin/destination timezones",
                        "有效的当地到达日期": "valid local arrival date",
                        "到达目标时刻（HH:MM）": "arrival target time (HH:MM)",
                        "有效的非夏令时春跳到达时刻": "valid non-DST-gap arrival time",
                        "夏令时切换处的具体 UTC 偏移或有效时刻": "explicit UTC offset at DST transition",
                        "与到达时区一致的 UTC 偏移": "UTC offset matching arrival timezone",
                        "有效的路程和缓冲范围": "valid transit duration and buffer range",
                    }
                    _anchor_map = {
                        "预约到达": "Booked arrival",
                        "计划到达": "Target arrival",
                        "目标到达": "Target arrival",
                    }
                    if isinstance(dl_clean.get("anchor_label"), str) and dl_clean["anchor_label"] in _anchor_map:
                        dl_clean["anchor_label"] = _anchor_map[dl_clean["anchor_label"]]
                    if dl_clean.get("verification_badge") == "已核实班次时刻":
                        dl_clean["verification_badge"] = "Timetable Verified"
                    elif dl_clean.get("verification_badge") == "按耗时上界倒推":
                        dl_clean["verification_badge"] = "Upper-Bound Back-Calc"
                    if dl_clean.get("display") == "最晚离开待核实":
                        dl_clean["display"] = "Leave-by time TBD"
                    elif isinstance(dl_clean.get("display"), str):
                        disp_d = dl_clean["display"]
                        disp_d = re.sub(r"最晚\s*(\S+)\s*离开", r"Leave by \1", disp_d)
                        dl_clean["display"] = disp_d
                    if isinstance(dl_clean.get("missing"), list):
                        dl_clean["missing"] = [_miss_map.get(str(x), str(x)) for x in dl_clean["missing"]]
                    if isinstance(dl_clean.get("explanation"), str) and dl_clean["explanation"]:
                        ex = dl_clean["explanation"]
                        if ex.startswith("请补充"):
                            ex = "Missing: " + ", ".join(_miss_map.get(part.strip(), part.strip()) for part in ex[3:].split("、") if part.strip())
                        elif ex == "路程和缓冲超出有效日期范围":
                            ex = "Transit duration and buffer exceed valid date range"
                        else:
                            ex = (
                                ex.replace("[按耗时上界倒推]", "[Upper-Bound Back-Calc]")
                                .replace("[已核实班次时刻]", "[Timetable Verified]")
                                .replace("预约到达 ", "Booked arrival ")
                                .replace("计划到达 ", "Target arrival ")
                                .replace("目标到达 ", "Arrive by ")
                                .replace("，按耗时上界 ", ", upper-bound transit ")
                                .replace("，路程 ", ", transit ")
                                .replace(" · 路程 ", " · Transit ")
                                .replace(" · 缓冲 ", " · Buffer ")
                                .replace(" + 缓冲 ", " + buffer ")
                                .replace(" 分钟", " min")
                                .replace("（", " (")
                                .replace("）", ")")
                            )
                            ex = re.sub(r"(\d+(?:[–—-]\d+)?)\s*分(?!钟)", r"\1 min", ex)
                        dl_clean["explanation"] = ex
            elif dl_raw is not None:
                dl_clean = dl_raw

            raw_mode = str(leg["mode"] or "")
            disp_mode = _MODE_ZH_TO_EN.get(raw_mode, raw_mode) if en_mode else raw_mode
            disp_line = _sanitize_text_urls(leg.get("line", ""))
            if en_mode and disp_line.strip().lower() == disp_mode.strip().lower():
                disp_line = ""
            raw_nav_lbl = str(leg.get("nav_label") or "")
            disp_nav_lbl = _nav_zh_to_en.get(raw_nav_lbl, raw_nav_lbl) if en_mode else (raw_nav_lbl or "在线导航")
            raw_nav_note = _sanitize_text_urls(leg.get("navigation_note", ""))
            if en_mode and raw_nav_note:
                _note_map = {
                    "航班请按航司与航站楼信息乘机": "Check airline & terminal info for flight boarding",
                    "导航起终点待核实": "Origin / destination coordinates pending verification",
                }
                raw_nav_note = _note_map.get(raw_nav_note, raw_nav_note)
            raw_dur = _sanitize_text_urls(leg.get("duration", ""))
            if en_mode and raw_dur:
                raw_dur = re.sub(r"(\d+(?:\.\d+)?)\s*小时", r"\1 hr", raw_dur)
                raw_dur = re.sub(r"(\d+(?:[–—-]\d+)?)\s*分钟?", r"\1 min", raw_dur)
            leg_rec: dict[str, Any] = {
                "id": f"d{idx}-p{p_idx}-l{l_i}",
                "from": leg["from"],
                "to": leg["to"],
                "from_day_index": from_day_idx if isinstance(from_day_idx, int) else leg["from"],
                "to_day_index": to_day_idx if isinstance(to_day_idx, int) else leg["to"],
                "from_stop_id": from_sid,
                "to_stop_id": to_sid,
                "origin": _sanitize_text_urls(leg["origin"]),
                "destination": _sanitize_text_urls(leg["destination"]),
                "mode": disp_mode,
                "line": disp_line,
                "via": _sanitize_text_urls(leg.get("via", "")),
                "duration": raw_dur,
                "optional": bool(leg.get("optional")),
                "url": sanitize_public_url(leg.get("url", ""), allow_nav_query=True),
                "to_from_me_url": to_from_me,
                "nav_label": disp_nav_lbl,
                "navigation_note": raw_nav_note,
                "steps": clean_steps,
                "deadline": dl_clean,
                "shapes": hs.get("shapes") or [],
            }
            if target_lat is not None and target_lon is not None:
                leg_rec["target_lat"] = target_lat
                leg_rec["target_lon"] = target_lon
            if leg.get("leg_id"):
                leg_rec["leg_id"] = leg["leg_id"]
            if exit_card_out:
                leg_rec["exit_card"] = exit_card_out
            leg_records.append(leg_rec)

        rel_list = xhs_rel_map.get(idx) or []
        rel_href = rel_list[p_idx - 1] if p_idx - 1 < len(rel_list) else ""
        m_rel_list = xhs_map_rel_map.get(idx) or []
        m_rel_href = m_rel_list[p_idx - 1] if p_idx - 1 < len(m_rel_list) else ""

        def _png_native_dims(png_file: Path) -> tuple[int, int] | None:
            import struct as _st

            try:
                head = png_file.read_bytes()[:24]
                if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                    ow, oh = _st.unpack(">II", head[16:24])
                    if ow > 0 and oh > 0:
                        return int(ow), int(oh)
            except OSError:
                pass
            return None

        def _scale_leg_shapes(recs: list[dict[str, Any]], sx: float, sy: float) -> None:
            if abs(sx - 1.0) < 1e-6 and abs(sy - 1.0) < 1e-6:
                return
            sr = (sx + sy) * 0.5
            for rec in recs:
                scaled = []
                for s in rec.get("shapes") or []:
                    if not isinstance(s, dict):
                        continue
                    ns = dict(s)
                    st = ns.get("type")
                    if st == "circle":
                        ns["x"] = round(float(ns.get("x", 0)) * sx, 2)
                        ns["y"] = round(float(ns.get("y", 0)) * sy, 2)
                        ns["r"] = round(float(ns.get("r", 0)) * sr, 2)
                    elif st == "line":
                        ns["x1"] = round(float(ns.get("x1", 0)) * sx, 2)
                        ns["y1"] = round(float(ns.get("y1", 0)) * sy, 2)
                        ns["x2"] = round(float(ns.get("x2", 0)) * sx, 2)
                        ns["y2"] = round(float(ns.get("y2", 0)) * sy, 2)
                    elif st == "rect":
                        ns["x"] = round(float(ns.get("x", 0)) * sx, 2)
                        ns["y"] = round(float(ns.get("y", 0)) * sy, 2)
                        ns["w"] = round(float(ns.get("w", 0)) * sx, 2)
                        ns["h"] = round(float(ns.get("h", 0)) * sy, 2)
                    scaled.append(ns)
                rec["shapes"] = scaled

        active_map_path: Path | None = None
        if embed_mode == "map-only" and m_path and m_path.is_file():
            m_uri, mw, mh = poster_data_uri(
                m_path, trip_dir=trip_dir, allow_cache=allow_cache, use_cache=use_cache, write_cache=use_cache, media_quality=media_quality
            )
            if not m_uri:
                continue
            map_mid = media.register(m_uri)
            full_mid, pw, ph = map_mid, mw, mh
            has_map_only = True
            has_full_poster = False
            m_file = m_path.name
            full_file = m_path.name
            active_map_path = m_path
        else:
            assert p_path is not None
            uri, pw, ph = poster_data_uri(
                p_path, trip_dir=trip_dir, allow_cache=allow_cache, use_cache=use_cache, write_cache=use_cache, media_quality=media_quality
            )
            m_uri, mw, mh = "", pw, ph
            if m_path and m_path.is_file():
                m_uri, mw, mh = poster_data_uri(
                    m_path, trip_dir=trip_dir, allow_cache=allow_cache, use_cache=use_cache, write_cache=use_cache, media_quality=media_quality
                )
            if not uri and not m_uri:
                continue
            if uri:
                full_mid = media.register(uri)
                has_full_poster = True
                full_file = p_path.name
                if m_uri:
                    map_mid = media.register(m_uri)
                    has_map_only = True
                    m_file = m_path.name
                    active_map_path = m_path
                else:
                    map_mid, mw, mh = full_mid, pw, ph
                    has_map_only = False
                    m_file = p_path.name
                    active_map_path = p_path
            else:
                map_mid = media.register(m_uri)
                full_mid, pw, ph = map_mid, mw, mh
                has_map_only = True
                has_full_poster = False
                m_file = m_path.name
                full_file = m_path.name
                active_map_path = m_path
        ref_native = _png_native_dims(active_map_path) if (active_map_path and active_map_path.is_file()) else None
        if ref_native and ref_native[0] > 0 and ref_native[1] > 0:
            _scale_leg_shapes(leg_records, mw / ref_native[0], mh / ref_native[1])
        thumb_uri = poster_thumb_uri(
            active_map_path,
            trip_dir=trip_dir,
            allow_cache=allow_cache,
            use_cache=use_cache,
            write_cache=use_cache,
            media_quality=media_quality,
        ) if active_map_path else ""
        thumb_mid = media.register(thumb_uri) if thumb_uri else ""
        sheets_for_day.append({
            "id": f"d{idx}-p{p_idx}",
            "label": _sanitize_text_urls(page.get("city") or day.get("city") or f"第 {p_idx} 幅"),
            "file": full_file,
            "rel": rel_href,
            "media_id": full_mid,
            "width": pw,
            "height": ph,
            "map_file": m_file,
            "map_rel": m_rel_href,
            "map_media_id": map_mid,
            "thumb_media_id": thumb_mid,
            "map_width": mw,
            "map_height": mh,
            "has_map_only": has_map_only,
            "has_full_poster": has_full_poster,
            "legs": leg_records,
        })

    # Collapsible Hand-Drawn Map Preview Card (collapsed by default -> timeline sits on Screen 1!)
    if sheets_for_day:
        first_sh = sheets_for_day[0]
        sheet_tabs = (
            '<div class="sheet-switch">'
            + "".join(
                f'<button type="button" class="sh-btn{" active" if si == 0 else ""}" data-day-key="day-{idx}" data-sheet-idx="{si}">第 {si + 1} 幅</button>'
                for si in range(len(sheets_for_day))
            )
            + "</div>"
            if len(sheets_for_day) > 1
            else ""
        )
        map_dl_name = Path(first_sh["map_file"]).stem + ".webp"
        full_dl_name = Path(first_sh["file"]).stem + ".webp"
        first_has_full = bool(first_sh.get("has_full_poster", True))
        any_has_full = any(bool(s.get("has_full_poster", True)) for s in sheets_for_day)
        init_full_hidden = "" if first_has_full else " hidden"
        init_w = first_sh.get("map_width") if first_sh.get("has_map_only") else first_sh.get("width", 1280)
        init_h = first_sh.get("map_height") if first_sh.get("has_map_only") else first_sh.get("height", 1600)
        init_thumb_mid = first_sh.get("thumb_media_id") or ""
        thumb_attr = f' data-media-id="{_e(init_thumb_mid)}"' if init_thumb_mid else ""
        init_canvas_cls = "poster-canvas" if (first_sh.get("has_map_only") or not first_has_full) else "poster-canvas map-focus"
        ver_switch_html = (
            f"""<div class="poster-ver-switch" role="group" aria-label="手绘路线图版本切换"{init_full_hidden}>
                    <button type="button" class="pv-btn active" data-poster-ver="map" data-day-key="day-{idx}">纯地图</button>
                    <button type="button" class="pv-btn" data-poster-ver="full" data-day-key="day-{idx}">完整长图</button>
                  </div>"""
            if any_has_full
            else ""
        )
        save_full_html = (
            f'<a class="p-btn p-save" href="#" download="{_e(full_dl_name)}"{init_full_hidden}>{_ic("download", 13)}<span>保存完整长图</span></a>'
            if any_has_full
            else ""
        )
        hint_expand_html = (
            f'<button type="button" class="hint-expand-btn" data-expand-poster="day-{idx}"{init_full_hidden}>切换完整长图版</button>'
            if any_has_full
            else ""
        )
        preview_sub = (
            "点图上站号查换乘与最晚离开 · 纯地图 / 长图可切"
            if any_has_full
            else "点图上站号查换乘与最晚离开 · 纯地图版"
        )
        poster_stage_html = f"""
            <div class="poster-stage is-collapsed" id="d{idx}-map" data-day-key="day-{idx}">
              <div class="map-preview-bar">
                <button type="button" class="mp-preview-trigger" data-toggle-poster="day-{idx}" aria-expanded="false">
                  <span class="mp-thumb-wrap"><img class="mp-thumb" src="{_TRANSPARENT_GIF}"{thumb_attr} width="560" height="420" data-poster-thumb="day-{idx}" alt="Day {idx} 手绘地图预览"></span>
                  <span class="mp-info">
                    <strong>本日手绘互动路线图</strong>
                    <small>{preview_sub}</small>
                  </span>
                </button>
                <div class="mp-btns">
                  <button type="button" class="chip-btn p-zoom-btn" data-open-lightbox="day-{idx}">{_ic("expand", 13)}<span>全屏</span></button>
                  <button type="button" class="chip-btn primary-soft poster-expand-toggle" data-toggle-poster="day-{idx}" aria-expanded="false"><span>展开地图</span>{_ic("chevron-down", 14)}</button>
                </div>
              </div>
              <div class="poster-collapsible" id="poster-body-day-{idx}">
                <div class="poster-bar">
                  {ver_switch_html}
                  <div class="poster-acts">
                    <button type="button" class="p-btn p-zoom-btn" data-open-lightbox="day-{idx}">{_ic("expand", 13)}<span>全屏放大</span></button>
                    <a class="p-btn p-save-map" href="#" download="{_e(map_dl_name)}">{_ic("download", 13)}<span>保存纯地图</span></a>
                    {save_full_html}
                  </div>
                </div>
                {sheet_tabs}
                <div class="poster-body">
                  <div class="{init_canvas_cls}" id="poster-canvas-day-{idx}" data-day-key="day-{idx}">
                    <div class="poster-inner">
                      <img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" width="{init_w}" height="{init_h}" alt="Day {idx} 手绘路线图">
                      <svg class="hit-svg" viewBox="0 0 {init_w} {init_h}" data-hit-day="day-{idx}"></svg>
                    </div>
                  </div>
                  <div class="poster-focus-hint" id="poster-hint-day-{idx}">
                    <span>当前为「纯地图版」· 点图上圆点或路段可查离线换乘与最晚离开</span>
                    {hint_expand_html}
                  </div>
                  <div class="poster-legs" data-legs-day="day-{idx}"></div>
                </div>
              </div>
            </div>
            """
    else:
        poster_stage_html = f"""
            <details class="map-fallback-fold" id="d{idx}-map">
              <summary>{_ic("map", 15)}<span>展开当日路线示意图</span>{_ic("chevron-down", 14)}</summary>
              <div class="map-box">
                <div class="box-head"><strong>当日路线示意</strong><button type="button" class="chip-btn zoom-map-btn">{_ic("expand", 13)}<span>全屏放大</span></button></div>
                <div class="map-inner">{route_map([dict(day, _overview_day=idx)], pal, width=1020, height=580, compact=False, basemap_art=next(iter((day.get("atlas_basemaps") or {}).values()), day.get("basemap_art")), art_fn=art_fn, media_register=media.register, lang=lang)}</div>
              </div>
            </details>
            """

    return sheets_for_day, poster_stage_html
