"""Prepare page-local route graphs from normalized stops or authored atlas pages."""
from __future__ import annotations

from collections import Counter
from math import ceil, cos, hypot, isfinite, radians
import re
from typing import Any

from stop_policy import is_en_lang, is_optional_stop

MODES = {
    "walk": "步行",
    "metro": "地铁",
    "bus": "巴士",
    "train": "火车",
    "flight": "航班",
    "taxi": "打车",
    "transit": "公交轨交",
    "car": "驾车",
    "ferry": "渡轮",
    "bike": "骑行",
    "other": "交通",
    "unknown": "交通待定",
}
_ALIASES = {
    "flight": ("飞机", "飞行", "航班", "flight"),
    "metro": ("地铁", "捷运", "电车", "海鸥号", "单轨", "metro", "subway", "mrt"),
    "train": ("火车", "列车", "高铁", "铁路", "城铁", "新干线", "jr", "rail", "train", "rer"),
    "bus": ("公交", "公共汽车", "巴士", "大巴", "brt", "利木津", "bus", "coach"),
    "taxi": ("出租", "打车", "网约车", "taxi", "grab", "uber"),
    "car": ("自驾", "驾车", "开车", "driving", "car"),
    "ferry": ("轮渡", "渡轮", "渡船", "ferry", "boat"),
    "bike": ("骑行", "骑车", "自行车", "bike", "cycling"),
    "transit": ("公共交通", "transit"),
    "walk": ("步行", "徒步", "步走", "walking", "walk"),
}


def coordinates(point: dict[str, Any]) -> tuple[float, float] | None:
    values = [point.get(key) for key in ("lon", "lat")]
    if all(v is None or v == "" for v in values):
        return None
    try:
        lon, lat = map(float, values)
        if any(type(v) is bool for v in values) or not isfinite(lon) or not isfinite(lat) or abs(lon) > 180 or abs(lat) > 90:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{point.get('name', '地图站点')} 的 lon/lat 需成对填写有效经纬度，或同时留空。") from None
    return lon, lat


def normalize_mode(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in ("未知", "待定", "待核实", "未定"):
        return "unknown"
    if raw in MODES:
        return raw
    matches = [
        k
        for k, words in _ALIASES.items()
        if any((re.search(r"\b" + re.escape(w) + r"\b", raw) if w.isascii() else w in raw) for w in words)
    ]
    if len(matches) == 1:
        return matches[0]
    if "metro" in matches:
        return "metro"
    if "train" in matches:
        return "train"
    if "bus" in matches:
        return "bus"
    if "walk" in matches:
        return "walk"
    return "other" if raw else "unknown"


def _index(value: Any, length: int, owner: Any, key: str) -> int | None:
    if value in (None, ""):
        return None
    if type(value) not in (int, str) or not str(value).isascii() or not str(value).isdigit():
        raise ValueError(f"{owner} 的 {key} 需要 1 至 {length} 之间的整数站号。")
    number = int(value)
    if not 1 <= number <= length:
        raise ValueError(f"{owner} 的 {key}={number} 超出本路线 1–{length} 站。")
    return number


def route_edges(points: list[dict[str, Any]]) -> list[tuple[int, int]]:
    edges = []
    for i, point in enumerate(points, 1):
        start = _index(point.get("link_from"), len(points), point.get("name", i), "link_from")
        end = _index(point.get("rejoin"), len(points), point.get("name", i), "rejoin")
        if start == i or end == i:
            raise ValueError(f"第 {i} 站的支线不应引用站点本身。")
        if start is None and i > 1 and not point.get("_detached"):
            start = i - 1
        if start is not None:
            edges.append((start, i))
        if end is not None:
            edges.append((i, end))
    return list(dict.fromkeys(edges))


def _prepare(point: dict[str, Any], source: dict[str, Any] | None = None) -> dict[str, Any]:
    p = dict(point)
    # Inherit policy fields by key presence so explicit `optional: false` / `must_go: false` / `required: false` are never lost
    for key in ("optional", "must_go", "required", "tier", "tags", "status"):
        if source and key not in p and key in source:
            p[key] = source[key]
    for key in (
        "stop_id", "name", "short_name", "subtitle", "local", "art", "start", "end", "action",
        "highlight", "deadline", "leg", "coord_system", "nav_provider", "place_url",
    ):
        if source and not p.get(key) and source.get(key):
            p[key] = source[key]
    if source and "lon" not in p and "lat" not in p:
        location = coordinates(source)
        if location:
            p["lon"], p["lat"] = location
    p["name"] = str(p.get("name") or p.get("local") or "").strip()
    if not p["name"]:
        raise ValueError("地图站点需要 name 或 local。")
    location = coordinates(p)
    if location:
        p["lon"], p["lat"] = location
    elif "lon" in p or "lat" in p:
        p["lon"] = p["lat"] = None
    leg = p.get("leg") or {}
    if not isinstance(leg, dict):
        leg = {"detail": str(leg)}
        p["leg"] = leg
    raw = p.get("mode") or leg.get("mode") or (source or {}).get("mode")
    p["mode"] = normalize_mode(raw)
    if not p.get("line"):
        line = leg.get("line") or (raw if p["mode"] == "other" and raw not in ("other", "其他") else "")
        if line:
            p["line"] = str(line)
    if not p.get("via"):
        via = leg.get("detail") or p.get("next") or ""
        if via:
            p["via"] = str(via)
    if not p.get("time"):
        p["time"] = "–".join(str(p[key]) for key in ("start", "end") if p.get(key))
    if p.get("optional") is False:
        p["optional"] = False
    elif is_optional_stop(p) and not p.get("optional"):
        p["optional"] = str(p.get("status") or "optional").strip() or True
    return p


def _mainline(points: list[dict[str, Any]]) -> None:
    last_main = None
    for i, point in enumerate(points, 1):
        if point.get("optional"):
            continue
        if i > 1 and points[i - 2].get("optional"):
            if not point.get("link_from"):
                if last_main:
                    point["link_from"] = last_main
                else:
                    point["_detached"] = True
            last_optional = points[i - 2]
            if not last_optional.get("rejoin") and not last_optional.get("link_from"):
                last_optional["rejoin"] = i
        last_main = i


def _chunks(points: list[dict[str, Any]], city: str | None) -> list[tuple[int, int, str]]:
    names = [p.get("city") for p in points]
    current = next((name for name in names if name), city or "")
    assigned = []
    for name in names:
        if name:
            current = name
        assigned.append(current)
    xy = [coordinates(p) for p in points]

    def distance(i: int, j: int) -> float | None:
        if not (0 <= i < len(xy) and 0 <= j < len(xy) and xy[i] and xy[j]):
            return None
        lon, lat = xy[i]
        u, v = xy[j]
        return 111.32 * hypot(v - lat, ((u - lon + 180) % 360 - 180) * cos(radians((lat + v) / 2)))

    boundaries = [0]
    for i in range(1, len(points)):
        jump = distance(i - 1, i)
        before, after = distance(i - 2, i - 1), distance(i, i + 1)
        two_clusters = (
            not any(names)
            and jump is not None
            and jump > 100
            and before is not None
            and after is not None
            and max(before, after) < jump / 4
        )
        if assigned[i] != assigned[i - 1] or two_clusters:
            boundaries.append(i)
    boundaries.append(len(points))
    parts = []
    for start, end in zip(boundaries, boundaries[1:]):
        count = end - start
        if count:
            base, extra = divmod(count, ceil(count / 15))
            while start < end:
                step = base + int(extra > 0)
                extra -= 1
                parts.append((start, start + step, assigned[start]))
                start += step
    return parts


def _resolve_ref(value: Any, size: int, owner: Any, key: str, id_map: dict[str, int] | None = None) -> int | None:
    if isinstance(value, str) and id_map and value.strip() in id_map:
        return id_map[value.strip()]
    return _index(value, size, owner, key)


def _groups(
    groups: list[dict[str, Any]],
    start: int,
    end: int,
    size: int,
    id_map: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    result = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("points"), list):
            raise ValueError("bottom_groups 每组需要 title 和从 1 开始的 points 站号。")
        ids = [_resolve_ref(i, size, group.get("title", "底栏分区"), "points", id_map) for i in group["points"]]
        selected = [i - start for i in ids if i and start < i <= end]
        if selected:
            cloned = dict(group, points=selected)
            if isinstance(group.get("anchors"), list):
                remapped_anchors: list[Any] = []
                for anc in group["anchors"]:
                    if isinstance(anc, dict):
                        raw_ref = anc.get("num") if anc.get("num") not in (None, "") else anc.get("stop")
                        idx = _resolve_ref(raw_ref, size, group.get("title", "底栏分区"), "anchors", id_map) if raw_ref not in (None, "") else None
                        if idx and start < idx <= end:
                            item = dict(anc)
                            item["stop"] = idx - start
                            if "num" in item:
                                item["num"] = idx - start
                            remapped_anchors.append(item)
                    else:
                        idx = _resolve_ref(anc, size, group.get("title", "底栏分区"), "anchors", id_map)
                        if idx and start < idx <= end:
                            remapped_anchors.append(idx - start)
                cloned["anchors"] = remapped_anchors
            result.append(cloned)
    return result


def layout_groups(page: dict[str, Any]) -> list[tuple[str, list[int]]]:
    points = page.get("points") or []
    n = len(points)
    if not n:
        return []
    declared = page.get("bottom_groups")
    if declared:
        if not isinstance(declared, list) or len(declared) > 3:
            raise ValueError("bottom_groups 需要 1–3 个分区。")
        result = []
        for group in declared:
            nums = group.get("points") if isinstance(group, dict) else None
            if not isinstance(nums, list) or not nums or any(type(i) is not int or not 1 <= i <= n for i in nums):
                raise ValueError("bottom_groups[].points 需要本分幅中有效的站号。")
            clean = sorted(set(nums))
            title = str(group.get("title") or _group_title(points, clean))
            result.append((title, clean))
        return result
    count = 1 if n <= 3 else (2 if n <= 7 else 3)
    cuts = [0]
    for j in range(1, count):
        target = n * j / count
        best = max(cuts[-1] + 1, min(n - (count - j), round(target)))
        cuts.append(best)
    cuts.append(n)
    return [(_group_title(points, list(range(a + 1, b + 1))), list(range(a + 1, b + 1))) for a, b in zip(cuts, cuts[1:])]


def _group_title(points: list[dict[str, Any]], numbers: list[int]) -> str:
    a, b = points[numbers[0] - 1], points[numbers[-1] - 1]
    first = str(a.get("name") or a.get("local") or "")[:12]
    last = str(b.get("name") or b.get("local") or "")[:12]
    if not first or first == last or len(numbers) == 1:
        return first or last
    return f"{first} → {last}"


def focus_regions_for(page: dict[str, Any], strip_top: int = 1136, strip_height: int = 390) -> list[dict[str, Any]]:
    groups = layout_groups(page)
    if not groups:
        return []
    width = 1216 / len(groups)
    return [
        {"label": title, "box": [round(32 + i * width), strip_top, round(width), strip_height]}
        for i, (title, _) in enumerate(groups)
    ]


def _hydrate_stops_from_route_legs(day: dict[str, Any], *, is_en: bool = False) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Fill missing stop mode/line/leg fields from v5 day.route_legs so atlas maps never show gray '交通待定'."""
    raw_stops = [dict(s) for s in (day.get("stops") or []) if isinstance(s, dict)]
    id_map: dict[str, int] = {}
    for idx, stop in enumerate(raw_stops, 1):
        sid = str(stop.get("stop_id") or "").strip()
        if sid:
            id_map[sid] = idx
    n = len(raw_stops)
    outgoing: dict[int, list[tuple[int | None, dict[str, Any]]]] = {}
    for leg in day.get("route_legs") or []:
        if not isinstance(leg, dict):
            continue
        raw_from = leg.get("from_stop_id") if leg.get("from_stop_id") not in (None, "") else leg.get("from")
        raw_to = leg.get("to_stop_id") if leg.get("to_stop_id") not in (None, "") else leg.get("to")
        try:
            src = _resolve_ref(raw_from, n, "route_legs", "from", id_map)
        except ValueError:
            src = None
        try:
            dst = _resolve_ref(raw_to, n, "route_legs", "to", id_map) if raw_to not in (None, "") else None
        except ValueError:
            dst = None
        if src:
            outgoing.setdefault(src, []).append((dst, leg))

    for idx, stop in enumerate(raw_stops, 1):
        cands = outgoing.get(idx)
        if not cands:
            continue
        # Prefer direct sequential edge (idx -> idx + 1), otherwise first outgoing leg from idx
        chosen = next((lg for dst, lg in cands if dst == idx + 1), cands[0][1])
        leg_obj = dict(stop.get("leg")) if isinstance(stop.get("leg"), dict) else {}
        if not stop.get("mode") and not leg_obj.get("mode") and chosen.get("mode"):
            stop["mode"] = chosen["mode"]
            leg_obj["mode"] = chosen["mode"]
        if not stop.get("line") and not leg_obj.get("line") and chosen.get("line"):
            stop["line"] = chosen["line"]
            leg_obj["line"] = chosen["line"]
        if not leg_obj.get("detail"):
            dur = chosen.get("duration_min")
            dur_txt = ""
            if isinstance(dur, list) and len(dur) == 2:
                dur_txt = f"{dur[0]}–{dur[1]} min" if is_en else f"{dur[0]}–{dur[1]} 分"
            elif isinstance(dur, (int, float)) and not isinstance(dur, bool):
                dur_txt = f"{int(dur)} min" if is_en else f"{int(dur)} 分"
            basis = str(chosen.get("basis") or chosen.get("detail") or "").strip()
            if basis and not any(k in basis for k in ("合成", "测试")):
                leg_obj["detail"] = basis
            elif dur_txt:
                leg_obj["duration"] = dur_txt
        if leg_obj and not stop.get("leg"):
            stop["leg"] = leg_obj
    return raw_stops, id_map


def _default_pages(day: dict[str, Any], *, is_en: bool = False) -> list[dict[str, Any]]:
    hydrated_stops, id_map = _hydrate_stops_from_route_legs(day, is_en=is_en)
    points = [_prepare(s) for s in hydrated_stops]
    if not points:
        raise ValueError(f"{day.get('date', '')} 需要至少一个行程节点才能制作每日地图。")
    _mainline(points)
    graph = route_edges(points)
    parts = _chunks(points, day.get("city"))
    pages = []
    refs = {k: (i, k - a) for i, (a, b, _) in enumerate(parts, 1) for k in range(a + 1, b + 1)}
    for start, end, city in parts:
        rows = [dict(point) for point in points[start:end]]
        for i, row in enumerate(rows, start + 1):
            row["source_stop"] = i
            for key in ("link_from", "rejoin"):
                ref = _resolve_ref(row.get(key), len(points), row["name"], key, id_map)
                if ref and start < ref <= end:
                    row[key] = ref - start
                elif ref:
                    row.pop(key, None)
                    if key == "link_from":
                        row["_detached"] = True
        for a, b in graph:
            if start < a <= end and not start < b <= end:
                letter, index = refs[b]
                transfer = points[a - 1].get("line") or MODES[points[a - 1]["mode"]]
                note = f"接第 {letter} 幅 {index} 号「{points[b - 1]['name']}」· {transfer}"
                dest = rows[a - start - 1]
                dest["via"] = " ".join(filter(None, (dest.get("via"), note)))
            if start < b <= end and not start < a <= end:
                letter, index = refs[a]
                note = f"由第 {letter} 幅 {index} 号「{points[a - 1]['name']}」接入"
                dest = rows[b - start - 1]
                dest["visit_note"] = " ".join(filter(None, (dest.get("visit_note"), note)))
        page: dict[str, Any] = {
            "city": city,
            "subtitle": day.get("title"),
            "points": rows,
            "tip": day.get("tip") or day.get("summary"),
        }
        if len(parts) == 1 or city == day.get("city"):
            page["local"] = day.get("local")
            if "skyline_art" in day:
                page["skyline_art"] = day["skyline_art"]
        if len(parts) == 1:
            for key in ("focus_regions", "bottom_notes", "geo_labels", "basemap_art", "map_height", "route_caption", "skyline_art"):
                if key in day:
                    page[key] = day[key]
        else:
            page["subtitle"] = (
                f"{day.get('title') or city} · Stops {start + 1}–{end}"
                if is_en
                else f"{day.get('title') or city} · 全日第 {start + 1}–{end} 站"
            )
        if day.get("bottom_groups"):
            page["bottom_groups"] = _groups(day["bottom_groups"], start, end, len(points), id_map=id_map)
        if day.get("atlas_basemaps"):
            from atlas_basemap_key import footprint_key

            prepared = day["atlas_basemaps"].get(footprint_key(rows))
            if prepared:
                page["basemap_art"] = prepared
        pages.append(page)
    return pages


def atlas_pages_for(day: dict[str, Any], *, lang: str = "zh") -> list[dict[str, Any]]:
    is_en = is_en_lang(lang)
    authored = day.get("atlas_pages")
    if not authored:
        pages = _default_pages(day, is_en=is_en)
    else:
        pages = []
        stops = day.get("stops", [])
        counts = Counter(s.get("name") for s in stops)
        unique = {s.get("name"): s for s in stops if counts[s.get("name")] == 1}
        by_id = {s.get("stop_id"): s for s in stops if s.get("stop_id")}
        for original in authored:
            if not isinstance(original, dict) or not isinstance(original.get("points"), list) or not original["points"]:
                raise ValueError("每张 atlas_pages 地图需要至少一个 points 站点。")
            page = dict(original)
            enriched = []
            for point in page["points"]:
                if not isinstance(point, dict):
                    raise ValueError("地图 points 每站需要对象。")
                source = None
                if point.get("stop_id") and point["stop_id"] in by_id:
                    source = by_id[point["stop_id"]]
                else:
                    idx = _index(point.get("stop"), len(stops), point.get("name", "地图站点"), "stop")
                    source = stops[idx - 1] if idx else unique.get(point.get("name"))
                enriched.append(_prepare(point, source))
            _mainline(enriched)
            route_edges(enriched)
            page["points"] = enriched
            pages.append(page)
    for page in pages:
        if "focus_regions" not in page:
            page["focus_regions"] = focus_regions_for(page)
    return pages
