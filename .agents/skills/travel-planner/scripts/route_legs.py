"""Resolve offline transfer instructions, China/Overseas directions, and latest-departure cutoffs."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any

from atlas_data import MODES, _mainline, _prepare, atlas_pages_for, normalize_mode, route_edges
from geo_nav import directions_url
from time_calc import compute_leg_deadline, format_clock, parse_timezone


def _place(value: Any, city: str, ambiguous: bool = False) -> str:
    if isinstance(value, dict):
        city = value.get("city") or city
        name = value.get("address") or value.get("local") or value.get("name") or ""
        if (
            (ambiguous or value.get("inset"))
            and not value.get("address")
            and value.get("lat") is not None
            and value.get("lon") is not None
        ):
            return f"{value['lat']},{value['lon']}"
    else:
        name = str(value or "")
    if not name:
        return ""
    if any(sep in name for sep in (",", "，")):
        return name
    base_city = str(city or "").split("·")[0].strip()
    return f"{name}, {base_city}" if base_city and base_city.casefold() not in name.casefold() else name


def _timezone(value: Any):
    return parse_timezone(value)


def _clock(local: datetime, day_date: date) -> str:
    return format_clock(local, day_date)


def _deadline(data: dict[str, Any], day: dict[str, Any], cities: tuple[str, str], points: tuple[dict, dict], mode: str):
    return compute_leg_deadline(data, day, cities, points, mode)


def _index(
    records: list[dict[str, Any]] | None,
    length: int,
    scope: str,
    stop_id_to_idx: dict[str, int] | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    indexed = {}
    sid_map = stop_id_to_idx or {}
    for row in records or []:
        if not isinstance(row, dict):
            raise ValueError(f"{scope} route_legs 需要逐段对象。")
        raw_fr = row.get("from")
        raw_to = row.get("to")
        fr = raw_fr if type(raw_fr) is int else (_resolve_day_stop_index(raw_fr, sid_map, length) if sid_map else None)
        if fr is None and row.get("from_stop_id") and sid_map:
            fr = _resolve_day_stop_index(row.get("from_stop_id"), sid_map, length)
        to = raw_to if type(raw_to) is int else (_resolve_day_stop_index(raw_to, sid_map, length) if sid_map else None)
        if to is None and row.get("to_stop_id") and sid_map:
            to = _resolve_day_stop_index(row.get("to_stop_id"), sid_map, length)
        pair = (fr, to)
        if any(type(n) is not int or not 1 <= n <= length for n in pair) or pair[0] == pair[1]:
            raise ValueError(f"{scope} route_legs 的 from/to 需为两个不同的有效站号：{(raw_fr, raw_to)}。")
        if pair in indexed:
            raise ValueError(f"{scope} route_legs 重复定义了 {pair[0]}→{pair[1]}。")
        indexed[pair] = row
    return indexed


def _steps(
    raw: list[Any],
    queries: list[str],
    cities: tuple[str, str],
    mode: str,
    *,
    src: dict[str, Any],
    dst: dict[str, Any],
    region: str = "",
    nav_provider: str = "",
) -> list[dict[str, Any]]:
    steps = []
    previous = queries[0]
    intermediate_city = cities[0] if cities[0] == cities[1] else ""
    for i, item in enumerate(raw):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            raise ValueError("换乘步骤需要可离线阅读的 text。")
        step: dict[str, Any] = {"text": str(item["text"]).strip()}
        if not item.get("origin") and not item.get("destination"):
            steps.append(step)
            continue
        origin = _place(item.get("origin"), cities[0] if i == 0 else intermediate_city) or previous
        destination = _place(item.get("destination"), cities[1] if i == len(raw) - 1 else intermediate_city)
        if not destination:
            if i == len(raw) - 1:
                destination = queries[1]
            elif isinstance(raw[i + 1], dict):
                destination = _place(raw[i + 1].get("origin"), intermediate_city)
        step_mode = item.get("mode")
        step_mode = "bike" if step_mode == "bicycling" else normalize_mode(step_mode) if step_mode else mode
        raw_orig = str(item.get("origin") or "").strip()
        raw_dest = str(item.get("destination") or "").strip()
        src_names = {str(src.get("name") or "").strip(), str(src.get("local") or "").strip()}
        dst_names = {str(dst.get("name") or "").strip(), str(dst.get("local") or "").strip()}
        use_src_coords = (i == 0) and (not raw_orig or raw_orig in src_names)
        use_dst_coords = (i == len(raw) - 1) and (not raw_dest or raw_dest in dst_names)
        o_lat = item.get("origin_lat") if item.get("origin_lat") is not None else (src.get("lat") if use_src_coords else None)
        o_lon = item.get("origin_lon") if item.get("origin_lon") is not None else (src.get("lon") if use_src_coords else None)
        d_lat = item.get("dest_lat") if item.get("dest_lat") is not None else (dst.get("lat") if use_dst_coords else None)
        d_lon = item.get("dest_lon") if item.get("dest_lon") is not None else (dst.get("lon") if use_dst_coords else None)
        nav = directions_url(
            origin_text=origin,
            dest_text=destination,
            mode=step_mode,
            origin_lat=o_lat,
            origin_lon=o_lon,
            dest_lat=d_lat,
            dest_lon=d_lon,
            city=str(cities[1] or cities[0]).split("·")[0].strip(),
            region=region,
            nav_provider=item.get("nav_provider") or dst.get("nav_provider") or src.get("nav_provider") or nav_provider or "",
        )
        if nav["url"]:
            step["url"] = nav["url"]
            step["nav_label"] = nav["label"]
        steps.append(step)
        previous = destination
    return steps


def _resolve_day_stop_index(ref: Any, stop_id_to_idx: dict[str, int], total_stops: int) -> int | None:
    if type(ref) is int and 1 <= ref <= total_stops:
        return ref
    if isinstance(ref, str):
        key = ref.strip()
        if key in stop_id_to_idx:
            return stop_id_to_idx[key]
        if key.isdigit():
            val = int(key)
            if 1 <= val <= total_stops:
                return val
    return None


def _page_point_to_global(
    point: dict[str, Any],
    stop_id_to_idx: dict[str, int],
    names: dict[str, list[int]],
    total_stops: int,
) -> int | None:
    for key in ("source_stop", "stop", "stop_id"):
        if point.get(key) is not None and point.get(key) != "":
            idx = _resolve_day_stop_index(point.get(key), stop_id_to_idx, total_stops)
            if idx is not None:
                return idx
    pname = str(point.get("name") or "")
    if pname and len(names.get(pname) or []) == 1:
        return names[pname][0]
    return None


def effective_day_legs(day: dict[str, Any]) -> list[dict[str, Any]]:
    """Return effective route_legs for a day by merging `atlas_pages[].route_legs` overrides onto `day.route_legs`.

    Single source of truth shared across validation (`validator.py`), V1 approval snapshots
    (`gate.py`), calendar sync, and recheck so rendered, validated, and approved hard
    deadlines always agree.
    """
    if not isinstance(day, dict):
        return []
    sources = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
    total_stops = len(sources)
    day_id = str(day.get("day_id") or "d1").strip()
    stop_id_to_idx: dict[str, int] = {}
    names: dict[str, list[int]] = defaultdict(list)
    for idx, stop in enumerate(sources, 1):
        sid = str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{idx:02d}").strip()
        if sid:
            stop_id_to_idx[sid] = idx
        sname = str(stop.get("name") or "")
        if sname:
            names[sname].append(idx)

    merged: list[dict[str, Any]] = []
    pair_to_pos: dict[tuple[int, int], int] = {}
    for l_idx, raw_leg in enumerate(day.get("route_legs") or [], 1):
        if not isinstance(raw_leg, dict):
            continue
        leg = dict(raw_leg)
        leg.setdefault("_source_loc", f"route_legs[{l_idx}]")
        fr_from_idx = _resolve_day_stop_index(leg.get("from"), stop_id_to_idx, total_stops)
        fr_from_sid = _resolve_day_stop_index(leg.get("from_stop_id"), stop_id_to_idx, total_stops) if leg.get("from_stop_id") else None
        to_from_idx = _resolve_day_stop_index(leg.get("to"), stop_id_to_idx, total_stops)
        to_from_sid = _resolve_day_stop_index(leg.get("to_stop_id"), stop_id_to_idx, total_stops) if leg.get("to_stop_id") else None
        disagreements: list[tuple[str, Any, str, Any]] = []
        if leg.get("from_stop_id") and leg.get("from") is not None and fr_from_idx is not None and fr_from_sid != fr_from_idx:
            disagreements.append(("from_stop_id", leg.get("from_stop_id"), "from", leg.get("from")))
        if leg.get("to_stop_id") and leg.get("to") is not None and to_from_idx is not None and to_from_sid != to_from_idx:
            disagreements.append(("to_stop_id", leg.get("to_stop_id"), "to", leg.get("to")))
        if disagreements:
            leg["_ref_disagreements"] = disagreements
        fr = fr_from_idx if fr_from_idx is not None else fr_from_sid
        to = to_from_idx if to_from_idx is not None else to_from_sid
        if fr is not None and to is not None and fr != to:
            leg["from"] = fr
            leg["to"] = to
            if not leg.get("from_stop_id"):
                leg["from_stop_id"] = str(sources[fr - 1].get("stop_id") or sources[fr - 1].get("id") or f"{day_id}-s{fr:02d}").strip()
            if not leg.get("to_stop_id"):
                leg["to_stop_id"] = str(sources[to - 1].get("stop_id") or sources[to - 1].get("id") or f"{day_id}-s{to:02d}").strip()
            pair_to_pos.setdefault((fr, to), len(merged))
        merged.append(leg)

    authored_pages = day.get("atlas_pages")
    if not isinstance(authored_pages, list) or not authored_pages:
        return merged

    for p_idx, page in enumerate(authored_pages, 1):
        if not isinstance(page, dict):
            continue
        page_legs = page.get("route_legs")
        if not isinstance(page_legs, list) or not page_legs:
            continue
        pts = [pt for pt in (page.get("points") or []) if isinstance(pt, dict)]
        local_to_global: dict[int, int] = {}
        local_sid_to_idx: dict[str, int] = {}
        for pt_idx, pt in enumerate(pts, 1):
            psid = str(pt.get("stop_id") or pt.get("id") or "").strip()
            if psid:
                local_sid_to_idx[psid] = pt_idx
            gid = _page_point_to_global(pt, stop_id_to_idx, names, total_stops)
            if gid is not None:
                local_to_global[pt_idx] = gid

        for pl_idx, raw_pleg in enumerate(page_legs, 1):
            if not isinstance(raw_pleg, dict):
                continue
            src_loc = f"atlas_pages[{p_idx}].route_legs[{pl_idx}]"
            l_fr = _resolve_day_stop_index(raw_pleg.get("from"), local_sid_to_idx, len(pts))
            l_to = _resolve_day_stop_index(raw_pleg.get("to"), local_sid_to_idx, len(pts))
            g_fr_local = local_to_global.get(l_fr) if l_fr is not None else None
            g_to_local = local_to_global.get(l_to) if l_to is not None else None
            raw_fr_sid = str(raw_pleg.get("from_stop_id") or "").strip()
            raw_to_sid = str(raw_pleg.get("to_stop_id") or "").strip()
            g_fr_sid = _resolve_day_stop_index(raw_fr_sid, stop_id_to_idx, total_stops) if raw_fr_sid else None
            g_to_sid = _resolve_day_stop_index(raw_to_sid, stop_id_to_idx, total_stops) if raw_to_sid else None

            # P1-11 & P0-B: detect conflict between page-local from/to and explicit from_stop_id/to_stop_id,
            # and NEVER silently fall back from an unresolvable page-local integer index to a full-day index!
            disagreements: list[tuple[str, Any, str, Any]] = []
            if raw_fr_sid and (g_fr_sid is None or (g_fr_local is not None and g_fr_sid != g_fr_local)):
                disagreements.append(("from_stop_id", raw_fr_sid, "from", raw_pleg.get("from")))
            if raw_to_sid and (g_to_sid is None or (g_to_local is not None and g_to_sid != g_to_local)):
                disagreements.append(("to_stop_id", raw_to_sid, "to", raw_pleg.get("to")))

            raw_fr_val = raw_pleg.get("from")
            raw_to_val = raw_pleg.get("to")
            raw_fr_is_str_sid = isinstance(raw_fr_val, str) and not raw_fr_val.strip().isdigit()
            raw_to_is_str_sid = isinstance(raw_to_val, str) and not raw_to_val.strip().isdigit()
            g_fr = g_fr_local if g_fr_local is not None else (
                g_fr_sid if g_fr_sid is not None else (
                    _resolve_day_stop_index(raw_fr_val, stop_id_to_idx, total_stops) if (not pts or raw_fr_is_str_sid) else None
                )
            )
            g_to = g_to_local if g_to_local is not None else (
                g_to_sid if g_to_sid is not None else (
                    _resolve_day_stop_index(raw_to_val, stop_id_to_idx, total_stops) if (not pts or raw_to_is_str_sid) else None
                )
            )

            unresolved_ep = False
            if len(authored_pages) > 1 and pts:
                if l_fr is not None and g_fr is None:
                    unresolved_ep = True
                    disagreements.append(("from", raw_fr_val, "unresolved_page_point", pts[l_fr - 1].get("name") or l_fr))
                if l_to is not None and g_to is None:
                    unresolved_ep = True
                    disagreements.append(("to", raw_to_val, "unresolved_page_point", pts[l_to - 1].get("name") or l_to))

            override = dict(raw_pleg)
            if disagreements:
                override["_ref_disagreements"] = disagreements
            if unresolved_ep:
                override["_unresolved_page_endpoint"] = True
            if g_fr is not None and g_to is not None and g_fr != g_to:
                override["from"] = g_fr
                override["to"] = g_to
                override["from_stop_id"] = str(sources[g_fr - 1].get("stop_id") or sources[g_fr - 1].get("id") or f"{day_id}-s{g_fr:02d}").strip()
                override["to_stop_id"] = str(sources[g_to - 1].get("stop_id") or sources[g_to - 1].get("id") or f"{day_id}-s{g_to:02d}").strip()
                override["_page_override"] = p_idx
                override["_source_loc"] = src_loc
                if l_fr is not None and l_to is not None:
                    override["_origin_point"] = pts[l_fr - 1]
                    override["_dest_point"] = pts[l_to - 1]
                pos = pair_to_pos.get((g_fr, g_to))
                if pos is not None:
                    combined = dict(merged[pos])
                    prev_dis = list(combined.get("_ref_disagreements") or [])
                    combined.update(override)
                    if prev_dis or disagreements:
                        combined["_ref_disagreements"] = prev_dis + disagreements
                    merged[pos] = combined
                else:
                    pair_to_pos[(g_fr, g_to)] = len(merged)
                    merged.append(override)
            else:
                override["_page_only"] = True
                override["_page_override"] = p_idx
                override["_source_loc"] = src_loc
                if l_fr is not None and 1 <= l_fr <= len(pts):
                    override["_origin_point"] = pts[l_fr - 1]
                if l_to is not None and 1 <= l_to <= len(pts):
                    override["_dest_point"] = pts[l_to - 1]
                merged.append(override)

    return merged


def build_legs(day: dict[str, Any], page: dict[str, Any], page_no: int | None = None, *, region: str = "", nav_provider: str = "") -> list[dict[str, Any]]:
    sources = day.get("stops") or []
    pages = atlas_pages_for(day) if sources or day.get("atlas_pages") else [page]
    authored = day.get("atlas_pages") or []
    matches = [i for i, candidate in enumerate(pages, 1) if candidate == page]
    raw_matches = [i for i, candidate in enumerate(authored, 1) if candidate == page]
    if page_no is None:
        matches = matches or raw_matches
        if len(matches) == 1:
            (page_no,) = matches
        elif len(pages) == 1:
            page_no = 1
        else:
            raise ValueError("多幅路线图需要传入已归一化的 page 或明确的幅号 page_no。")
    if type(page_no) is not int or not 1 <= page_no <= len(pages):
        raise ValueError("路线图幅号超出当天图册范围。")
    if page_no in matches or page_no in raw_matches:
        page = pages[page_no - 1]
    else:
        pages[page_no - 1] = page

    day_id = str(day.get("day_id") or "d1").strip()
    names = defaultdict(list)
    source_sid_to_idx: dict[str, int] = {}
    for i, stop in enumerate(sources, 1):
        names[stop["name"]].append(i)
        sid = str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{i:02d}").strip()
        if sid:
            source_sid_to_idx[sid] = i
    site = {}
    global_id = {}
    local_ids = defaultdict(list)
    place_names: Counter[str] = Counter()
    for sheet, p in enumerate(pages, 1):
        for number, point in enumerate(p["points"], 1):
            location = (sheet, number)
            city = point.get("city") or p.get("city") or day.get("city") or ""
            site[location] = (point, city)
            place_names[_place(point, city)] += 1
            source_id = point.get("source_stop") or point.get("stop")
            if source_id is None and point.get("stop_id"):
                source_id = source_sid_to_idx.get(str(point.get("stop_id")).strip())
            if source_id is None and len(names[point["name"]]) == 1:
                source_id = names[point["name"]][0]
            if source_id is not None:
                source_id = int(source_id)
                global_id[location] = source_id
                local_ids[source_id].append(location)

    page_sid_to_idx: dict[str, int] = {}
    for idx_pt, pt in enumerate(page["points"], 1):
        psid = str(pt.get("stop_id") or pt.get("id") or "").strip()
        if psid:
            page_sid_to_idx[psid] = idx_pt
    local_edges = route_edges(page["points"])
    page_specs = _index(page.get("route_legs"), len(page["points"]), "图内", page_sid_to_idx)
    invalid = set(page_specs) - set(local_edges)
    if invalid:
        raise ValueError(f"图内 route_legs 引用了路线图中不存在的路段：{sorted(invalid)}。")
    daily = _index(day.get("route_legs"), len(sources), "全日", source_sid_to_idx)
    edges = [((page_no, a), (page_no, b)) for a, b in local_edges]
    day_pairs = (
        {(global_id.get((i, a)), global_id.get((i, b))) for i, p in enumerate(pages, 1) for a, b in route_edges(p["points"])}
        if daily
        else set()
    )
    if len(pages) > 1 and sources:
        base = [_prepare(stop) for stop in sources]
        _mainline(base)
        for a, b in route_edges(base):
            if len(local_ids[a]) == len(local_ids[b]) == 1:
                start, end = local_ids[a][0], local_ids[b][0]
                if start[0] != end[0]:
                    day_pairs.add((a, b))
                    if start[0] == page_no:
                        edges.append((start, end))
    if set(daily) - day_pairs:
        raise ValueError(f"全日 route_legs 无法对应图上路段：{sorted(set(daily) - day_pairs)}。")

    output = []
    for start, end in edges:
        a, b = start[1], end[1]
        src, city_a = site[start]
        dst, city_b = site[end]
        cross_page = start[0] != end[0]
        incoming = daily.get((global_id.get(start), global_id.get(end)), {})
        data = dict(incoming)
        if not cross_page:
            data.update(page_specs.get((a, b), {}))
        optional = data.get("optional") or src.get("optional") or dst.get("optional") or False
        detour = not src.get("optional") and dst.get("optional") and sum(s == start for s, _ in edges) > 1
        defaults = {} if detour else src
        legacy_leg = defaults.get("leg") or {}
        if not isinstance(legacy_leg, dict):
            legacy_leg = {"detail": legacy_leg}
        mode = normalize_mode(data.get("mode") or defaults.get("mode") or legacy_leg.get("mode"))
        line = str(data.get("line") or defaults.get("line") or legacy_leg.get("line") or "")
        via = str(data.get("via") or defaults.get("via") or legacy_leg.get("detail") or "")
        duration_text = str(data.get("duration") or legacy_leg.get("duration") or "")
        places = [_place(p, c, place_names[_place(p, c)] > 1) for p, c in ((src, city_a), (dst, city_b))]
        for i, key in enumerate(("origin", "destination")):
            if data.get(key):
                places[i] = _place(data[key], (city_a, city_b)[i])
        raw_steps = data.get("steps") or []
        moving = [s for s in raw_steps if isinstance(s, dict) and (s.get("origin") or s.get("destination"))]
        if mode == "unknown" and moving:
            modes = {normalize_mode(s.get("mode")) for s in moving}
            if len(modes) == 1:
                mode = modes.pop()
        nav = directions_url(
            origin_text=places[0],
            dest_text=places[1],
            mode=mode,
            origin_lat=src.get("lat"),
            origin_lon=src.get("lon"),
            dest_lat=dst.get("lat"),
            dest_lon=dst.get("lon"),
            city=city_b or city_a,
            region=region,
            nav_provider=data.get("nav_provider") or dst.get("nav_provider") or src.get("nav_provider") or nav_provider or "",
        )
        steps = _steps(raw_steps, places, (city_a, city_b), mode, src=src, dst=dst, region=region, nav_provider=nav_provider)
        note = "" if nav["url"] else ("航班请按航司与航站楼信息乘机" if mode == "flight" else "导航起终点待核实")
        src_gid, dst_gid = global_id.get(start), global_id.get(end)
        # P0-B: on multi-page maps with day stops, every leg endpoint MUST map uniquely to a day stop
        # (never allow an unresolvable page-local point to fall back to a full-day index downstream).
        if len(pages) > 1 and sources:
            if src_gid is None:
                raise ValueError(
                    f"多幅路线图第 {start[0]} 页起点「{src.get('name', a)}」无法唯一映射到全日站点，请补充 source_stop 或 stop_id。"
                )
            if dst_gid is None:
                raise ValueError(
                    f"多幅路线图第 {end[0]} 页终点「{dst.get('name', b)}」无法唯一映射到全日站点，请补充 source_stop 或 stop_id。"
                )
        src_full = ({**sources[src_gid - 1], **src} if src_gid and 1 <= src_gid <= len(sources) else src)
        dst_full = ({**sources[dst_gid - 1], **dst} if dst_gid and 1 <= dst_gid <= len(sources) else dst)
        canonical_from_sid = str(
            src_full.get("stop_id")
            or src_full.get("id")
            or (f"{day_id}-s{src_gid:02d}" if src_gid else "")
        ).strip()
        canonical_to_sid = str(
            dst_full.get("stop_id")
            or dst_full.get("id")
            or (f"{day_id}-s{dst_gid:02d}" if dst_gid else "")
        ).strip()

        # P1-11: explicit from_stop_id / to_stop_id on day or page route_legs MUST NOT conflict
        # with the resolved edge endpoints (never silently navigate to a stale stop_id).
        specs_to_check = [incoming]
        if not cross_page and (a, b) in page_specs:
            specs_to_check.append(page_specs[(a, b)])
        for spec in specs_to_check:
            if not isinstance(spec, dict):
                continue
            exp_fr = str(spec.get("from_stop_id") or "").strip()
            if exp_fr and canonical_from_sid and exp_fr != canonical_from_sid:
                exp_fr_idx = source_sid_to_idx.get(exp_fr)
                if exp_fr_idx != src_gid:
                    raise ValueError(
                        f"route_legs 端点引用冲突：from_stop_id={exp_fr!r} 与图上起点 {canonical_from_sid!r} 不一致。"
                    )
            exp_to = str(spec.get("to_stop_id") or "").strip()
            if exp_to and canonical_to_sid and exp_to != canonical_to_sid:
                exp_to_idx = source_sid_to_idx.get(exp_to)
                if exp_to_idx != dst_gid:
                    raise ValueError(
                        f"route_legs 端点引用冲突：to_stop_id={exp_to!r} 与图上终点 {canonical_to_sid!r} 不一致。"
                    )

        from_stop_id = canonical_from_sid or str(data.get("from_stop_id") or "").strip()
        to_stop_id = canonical_to_sid or str(data.get("to_stop_id") or "").strip()

        def _coord_num(val: Any) -> float | None:
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
            return None

        origin_lat = _coord_num(src.get("lat"))
        origin_lon = _coord_num(src.get("lon"))
        if origin_lat is None:
            origin_lat = _coord_num(src_full.get("lat"))
        if origin_lon is None:
            origin_lon = _coord_num(src_full.get("lon"))
        target_lat = _coord_num(dst.get("lat"))
        target_lon = _coord_num(dst.get("lon"))
        if target_lat is None:
            target_lat = _coord_num(dst_full.get("lat"))
        if target_lon is None:
            target_lon = _coord_num(dst_full.get("lon"))

        leg_out: dict[str, Any] = {
            "from": a,
            "to": b,
            "from_day_index": src_gid,
            "to_day_index": dst_gid,
            "from_stop_id": from_stop_id,
            "to_stop_id": to_stop_id,
            "from_page": start[0],
            "to_page": end[0],
            "cross_page": cross_page,
            "origin": src["name"],
            "destination": dst["name"],
            "origin_lat": origin_lat,
            "origin_lon": origin_lon,
            "target_lat": target_lat,
            "target_lon": target_lon,
            "mode": MODES[mode],
            "mode_key": mode,
            "origin_city": city_a,
            "destination_city": city_b,
            "line": line,
            "via": via,
            "duration": duration_text,
            "optional": optional,
            "steps": steps,
            "url": nav["url"],
            "nav_label": nav["label"] or "在线导航",
            "navigation_note": note,
            "deadline": _deadline(data, day, (city_a, city_b), (src_full, dst_full), mode),
        }
        if data.get("leg_id"):
            leg_out["leg_id"] = str(data["leg_id"]).strip()
        if isinstance(data.get("exit_card"), dict):
            leg_out["exit_card"] = dict(data["exit_card"])
        if "fare_minor" in data and data.get("fare_minor") is not None:
            leg_out["fare_minor"] = data["fare_minor"]
        if data.get("currency"):
            leg_out["currency"] = str(data["currency"]).strip()
        output.append(leg_out)
    return output
