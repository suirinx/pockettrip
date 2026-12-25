"""Modern Editorial SVG Route Map renderer (for V1 PDF, Overview PNG, and Offline Handbook).

Explicitly labels straight-line connections as schematic stop-sequence paths unless
real road polylines are supplied. Supports multi-day color coding, optional dashed branches,
offline Natural Earth land polygons, and clean non-overlapping pill labels.
"""
from __future__ import annotations

from functools import lru_cache
from html import escape
import json
from math import cos, hypot, pi, radians, sin
from pathlib import Path
from typing import Any
from unicodedata import east_asian_width

from stop_policy import is_optional_stop

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
WORLD_LAND = ASSETS_DIR / "world-land.json"


def _clean_text(value: Any) -> str:
    s = str(value if value is not None else "")
    s = __import__("re").sub(r"(?<=[A-Za-zÀ-ÿ])[’‘](?=[A-Za-zÀ-ÿ])", "'", s)
    s = __import__("re").sub(r"[。；;]\s*·", " ·", s)
    return s


def _e(value: Any) -> str:
    return escape(_clean_text(value), quote=True)


def _text_width(text: str, size: float) -> float:
    return sum(size * (0.95 if east_asian_width(c) in "WF" else (0.70 if c.isupper() else 0.56)) for c in text)


def _short(text: str, limit: int = 16) -> str:
    s = str(text or "").strip()
    used = 0
    for i, ch in enumerate(s):
        used += 2 if east_asian_width(ch) in "WF" else 1
        if used > limit:
            return s[: max(1, i - 1)].rstrip(" ·、,，-") + "…"
    return s


@lru_cache(maxsize=1)
def _world_polygons() -> list[list[tuple[float, float]]]:
    if not WORLD_LAND.is_file():
        return []
    data = json.loads(WORLD_LAND.read_text(encoding="utf-8"))
    rings: list[list[tuple[float, float]]] = []
    if isinstance(data, list):
        for ring in data:
            if isinstance(ring, list) and len(ring) >= 3:
                rings.append([(float(p[0]), float(p[1])) for p in ring])
        return rings
    for feat in data.get("features") or []:
        geom = feat.get("geometry") or {}
        typ = geom.get("type")
        coords = geom.get("coordinates") or []
        if typ == "Polygon" and coords:
            rings.append([(float(p[0]), float(p[1])) for p in coords[0]])
        elif typ == "MultiPolygon":
            for poly in coords:
                if poly:
                    rings.append([(float(p[0]), float(p[1])) for p in poly[0]])
    return rings


def _collect_day_stops(days: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for d_idx, day in enumerate(days, 1):
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            lat, lon = stop.get("lat"), stop.get("lon")
            has_coord = isinstance(lat, (int, float)) and isinstance(lon, (int, float))
            items.append({
                "day_index": day.get("_overview_day", d_idx),
                "stop_index": s_idx,
                "name": str(stop.get("name") or ""),
                "city": str(day.get("city") or ""),
                "optional": is_optional_stop(stop),
                "inset": bool(stop.get("inset")),
                "lat": float(lat) if has_coord else None,
                "lon": float(lon) if has_coord else None,
                "link_from": stop.get("link_from"),
                "rejoin": stop.get("rejoin"),
            })
    return items


def overview_batches(days: list[dict[str, Any]], max_days_per_map: int = 6) -> list[list[dict[str, Any]]]:
    tagged = [dict(d, _overview_day=i) for i, d in enumerate(days, 1)]
    if len(tagged) <= max_days_per_map:
        return [tagged]
    return [tagged[i : i + max_days_per_map] for i in range(0, len(tagged), max_days_per_map)]


def route_map(
    days: list[dict[str, Any]],
    palette: dict[str, Any] | None = None,
    *,
    width: int = 960,
    height: int = 580,
    compact: bool = False,
    basemap_art: dict[str, Any] | None = None,
    art_fn=None,
    media_register=None,
    lang: str = "zh",
) -> str:
    """Render a crisp, editorial SVG route overview map with optional real OpenFreeMap basemap."""
    from stop_policy import is_en_lang

    en = is_en_lang(lang)
    pal = palette or {}
    day_colors = pal.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C", "#B87A24", "#4A5E78"]
    ink = pal.get("ink", "#17191C")
    muted = pal.get("muted", "#70747B")
    hairline = pal.get("hairline", "#E2DDD4")

    stops = _collect_day_stops(days)
    mapped = [s for s in stops if s["lat"] is not None and s["lon"] is not None and not s["inset"]]
    if len(mapped) < 2:
        return _schematic_strip_svg(days, stops, day_colors, width=width, height=min(height, 300), ink=ink, muted=muted, en=en)

    # Resolve real raster street basemap if provided (single day or trip overview)
    bm_uri = ""
    bm_bounds = None
    if isinstance(basemap_art, dict) and basemap_art.get("art") and isinstance(basemap_art.get("bounds"), list) and len(basemap_art["bounds"]) == 4 and art_fn:
        try:
            bm_uri = art_fn({"art": basemap_art["art"]})
            bm_bounds = [float(x) for x in basemap_art["bounds"]]
        except Exception:
            bm_uri, bm_bounds = "", None

    map_h = height - 38
    if bm_uri and bm_bounds:
        w_lon, s_lat, e_lon, n_lat = bm_bounds
        def proj(lon: float, lat: float) -> tuple[float, float]:
            x = (lon - w_lon) / max(1e-6, e_lon - w_lon) * width
            y = (n_lat - lat) / max(1e-6, n_lat - s_lat) * map_h
            return x, y
    else:
        lons = [s["lon"] for s in mapped]
        lats = [s["lat"] for s in mapped]
        min_lon, max_lon = min(lons), max(lons)
        min_lat, max_lat = min(lats), max(lats)
        mid_lat = (min_lat + max_lat) / 2.0
        cos_lat = max(0.25, cos(radians(mid_lat)))

        span_lon = max(0.014, max_lon - min_lon)
        span_lat = max(0.010, max_lat - min_lat)
        pad_lon = span_lon * 0.16
        pad_lat = span_lat * 0.18
        w_lon, e_lon = min_lon - pad_lon, max_lon + pad_lon
        s_lat, n_lat = min_lat - pad_lat, max_lat + pad_lat

        pad_x, pad_y = 36.0, 32.0
        draw_w = width - 2 * pad_x
        draw_h = map_h - 2 * pad_y
        geo_w = (e_lon - w_lon) * cos_lat
        geo_h = n_lat - s_lat
        scale = min(draw_w / max(geo_w, 1e-6), draw_h / max(geo_h, 1e-6))
        used_w = geo_w * scale
        used_h = geo_h * scale
        ox = pad_x + (draw_w - used_w) / 2.0
        oy = pad_y + (draw_h - used_h) / 2.0

        def proj(lon: float, lat: float) -> tuple[float, float]:
            x = ox + (lon - w_lon) * cos_lat * scale
            y = oy + (n_lat - lat) * scale
            return x, y

    svg_parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{"Route Overview Map" if en else "路线总览图"}">',
        "<defs>",
        f'<clipPath id="map-clip"><rect x="0" y="0" width="{width}" height="{map_h}" rx="12"/></clipPath>',
        '<filter id="pin-shadow" x="-30%" y="-30%" width="160%" height="160%">'
        '<feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-color="#17191C" flood-opacity="0.22"/></filter>',
        "</defs>",
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="#EBF1F5"/>',
        '<g clip-path="url(#map-clip)">',
    ]

    if bm_uri and bm_bounds:
        mid = media_register(bm_uri) if callable(media_register) else ""
        if mid:
            svg_parts.append(
                f'<image data-media-id="{_e(mid)}" '
                f'href="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" '
                f'x="0" y="0" width="{width}" height="{map_h}" preserveAspectRatio="none"/>'
            )
        else:
            svg_parts.append(f'<image href="{_e(bm_uri)}" x="0" y="0" width="{width}" height="{map_h}" preserveAspectRatio="none"/>')
    else:
        world_span = max(e_lon - w_lon, n_lat - s_lat)
        if world_span >= 0.35:
            land_paths = []
            for ring in _world_polygons():
                rlons = [p[0] for p in ring]
                rlats = [p[1] for p in ring]
                if max(rlons) < w_lon - 2 or min(rlons) > e_lon + 2 or max(rlats) < s_lat - 2 or min(rlats) > n_lat + 2:
                    continue
                pts = [proj(p[0], p[1]) for p in ring]
                d = "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z"
                land_paths.append(d)
            if land_paths:
                svg_parts.append(f'<path d="{" ".join(land_paths)}" fill="#F6F3EC" stroke="#D8D2C6" stroke-width="1"/>')
        else:
            svg_parts.append(f'<rect x="0" y="0" width="{width}" height="{map_h}" fill="#F6F3EC"/>')
            for step in range(1, 6):
                gx = width * step / 6.0
                svg_parts.append(f'<line x1="{gx:.1f}" y1="0" x2="{gx:.1f}" y2="{map_h}" stroke="#E4DFD6" stroke-width="0.7" stroke-dasharray="3 5"/>')
            for step in range(1, 4):
                gy = map_h * step / 4.0
                svg_parts.append(f'<line x1="0" y1="{gy:.1f}" x2="{width}" y2="{gy:.1f}" stroke="#E4DFD6" stroke-width="0.7" stroke-dasharray="3 5"/>')

    # Group stops by day & draw strokes
    by_day: dict[int, list[dict[str, Any]]] = {}
    for s in stops:
        if s["lat"] is not None and s["lon"] is not None and not s["inset"]:
            by_day.setdefault(s["day_index"], []).append(s)

    # Collapse city-level pins into clean single city markers on cross-country/continental spans (>3 deg)
    continental = max(e_lon - w_lon, n_lat - s_lat) > 3.0
    placed_points: list[tuple[float, float, str, str, bool, str]] = []  # x, y, badge, name, optional, color
    for d_num, d_stops in sorted(by_day.items()):
        color = day_colors[(d_num - 1) % len(day_colors)]
        main_pts = [s for s in d_stops if not s["optional"]]
        if continental and main_pts:
            avg_lon = sum(s["lon"] for s in main_pts) / len(main_pts)
            avg_lat = sum(s["lat"] for s in main_pts) / len(main_pts)
            px, py = proj(avg_lon, avg_lat)
            city_lbl = f"{main_pts[0]['city']}（{len(main_pts)}站）"
            placed_points.append((px, py, f"D{d_num}", city_lbl, False, color))
            continue
        # Mainline smooth polyline + subtle directional chevron
        if len(main_pts) >= 2:
            coords = [proj(s["lon"], s["lat"]) for s in main_pts]
            path_d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in coords)
            svg_parts.append(
                f'<path d="{path_d}" fill="none" stroke="#FFFFFF" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" opacity="0.88"/>'
            )
            svg_parts.append(
                f'<path d="{path_d}" fill="none" stroke="{color}" stroke-width="3.0" stroke-linecap="round" stroke-linejoin="round" opacity="0.92"/>'
            )
            # Midpoint arrow chevrons on longer hops
            for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
                dist = hypot(x2 - x1, y2 - y1)
                if dist >= 46:
                    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                    ang = __import__("math").atan2(y2 - y1, x2 - x1)
                    sz = 6.5
                    ax1 = mx - sz * cos(ang - 0.55)
                    ay1 = my - sz * sin(ang - 0.55)
                    ax2 = mx - sz * cos(ang + 0.55)
                    ay2 = my - sz * sin(ang + 0.55)
                    svg_parts.append(
                        f'<path d="M{ax1:.1f},{ay1:.1f} L{mx:.1f},{my:.1f} L{ax2:.1f},{ay2:.1f}" '
                        f'fill="none" stroke="{color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
                    )

        # Optional dashed branches
        by_idx = {s["stop_index"]: s for s in d_stops}
        for s in d_stops:
            if not s["optional"]:
                continue
            sx, sy = proj(s["lon"], s["lat"])
            lf = by_idx.get(s.get("link_from"))
            if lf:
                lx, ly = proj(lf["lon"], lf["lat"])
                svg_parts.append(
                    f'<line x1="{lx:.1f}" y1="{ly:.1f}" x2="{sx:.1f}" y2="{sy:.1f}" '
                    f'stroke="{color}" stroke-width="2.1" stroke-dasharray="6 5" opacity="0.78"/>'
                )
            rj = by_idx.get(s.get("rejoin"))
            if rj:
                rx, ry = proj(rj["lon"], rj["lat"])
                svg_parts.append(
                    f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{rx:.1f}" y2="{ry:.1f}" '
                    f'stroke="{color}" stroke-width="2.1" stroke-dasharray="6 5" opacity="0.78"/>'
                )

        for s in d_stops:
            px, py = proj(s["lon"], s["lat"])
            badge = f"{s['stop_index']}" if len(by_day) == 1 else f"{d_num}.{s['stop_index']}"
            placed_points.append((px, py, badge, s["name"], s["optional"], color))

    # Connect cross-city continental overview points with an elegant dashed flight arc
    if continental and len(placed_points) >= 2:
        arc_coords = [(p[0], p[1]) for p in placed_points]
        path_d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in arc_coords)
        svg_parts.append(
            f'<path d="{path_d}" fill="none" stroke="#FFFFFF" stroke-width="5.5" stroke-linecap="round" opacity="0.8"/>'
            f'<path d="{path_d}" fill="none" stroke="{day_colors[0]}" stroke-width="2.4" stroke-dasharray="8 6" stroke-linecap="round" opacity="0.88"/>'
        )

    # Draw numbered pins
    pin_r = 11.5 if len(by_day) == 1 else 10.5
    occupied_boxes: list[tuple[float, float, float, float]] = []
    for px, py, badge, _, opt, color in placed_points:
        occupied_boxes.append((px - pin_r - 4, py - pin_r - 4, px + pin_r + 4, py + pin_r + 4))
        fill = "#FFFFFF" if opt else color
        stroke = color if opt else "#FFFFFF"
        text_fill = color if opt else "#FFFFFF"
        dash = ' stroke-dasharray="3 2"' if opt else ""
        svg_parts.append(
            f'<g filter="url(#pin-shadow)">'
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{pin_r}" fill="{fill}" stroke="{stroke}" stroke-width="2.2"{dash}/>'
            f'<text x="{px:.1f}" y="{py + 3.6:.1f}" text-anchor="middle" font-family="system-ui,Arial,sans-serif" '
            f'font-size="{9.5 if len(badge) <= 2 else 8.2}" font-weight="700" fill="{text_fill}">{_e(badge)}</text>'
            "</g>"
        )

    # Clean label shortening: strip noisy bracket prefixes/emoji so map labels read cleanly like an atlas
    font_sz = 10.5 if compact else 11.5
    max_labels = 18 if compact else 28
    step_stride = max(1, len(placed_points) // max_labels)
    for idx, (px, py, badge, name, opt, color) in enumerate(placed_points):
        if len(placed_points) > max_labels and idx not in (0, len(placed_points) - 1) and (idx % step_stride != 0):
            continue
        clean_n = __import__("re").sub(r"[⚠️🚨🔥🎮🛍️✈️🏨]|（[^）]*）|\([^)]*\)", "", name)
        clean_n = clean_n.replace("【虚线 A】", "[A] ").replace("【虚线 B】", "[B] ").replace("【午后三选一】", "[选] ").strip()
        short_name = _short(clean_n.split("&")[0].split("→")[0].strip() or clean_n, 14 if compact else 18)
        tw = _text_width(short_name, font_sz) + 12
        th = font_sz + 8
        candidates = [
            (px + pin_r + 6, py - th / 2),
            (px - pin_r - 6 - tw, py - th / 2),
            (px - tw / 2, py - pin_r - 6 - th),
            (px - tw / 2, py + pin_r + 6),
            (px + pin_r + 4, py - pin_r - th),
            (px - pin_r - 4 - tw, py + pin_r + 4),
        ]
        chosen = None
        for lx, ly in candidates:
            if lx < 8 or ly < 8 or lx + tw > width - 8 or ly + th > height - 44:
                continue
            box = (lx, ly, lx + tw, ly + th)
            if not any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3]) for b in occupied_boxes):
                chosen = box
                break
        if chosen:
            occupied_boxes.append(chosen)
            lx, ly = chosen[0], chosen[1]
            svg_parts.append(
                f'<rect x="{lx:.1f}" y="{ly:.1f}" width="{tw:.1f}" height="{th:.1f}" rx="5" '
                f'fill="#FFFFFF" fill-opacity="0.92" stroke="{color if opt else hairline}" stroke-width="0.9"/>'
            )
            svg_parts.append(
                f'<text x="{lx + 6:.1f}" y="{ly + font_sz + 2.2:.1f}" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
                f'font-size="{font_sz}" font-weight="600" fill="{ink}">{_e(short_name)}</text>'
            )

    # North badge
    svg_parts.append(
        f'<g transform="translate({width - 34}, 24)">'
        f'<circle cx="0" cy="0" r="14" fill="#FFFFFF" fill-opacity="0.9" stroke="{hairline}" stroke-width="1"/>'
        f'<path d="M0,-8 L3.5,4 L0,1.8 L-3.5,4 Z" fill="{ink}"/>'
        f'<text x="0" y="11" text-anchor="middle" font-size="7" font-weight="700" fill="{muted}">N</text>'
        "</g>"
    )
    svg_parts.append("</g>")

    # Clean scale bar (bottom-left of map area) when city-scale
    if not continental and (e_lon - w_lon) < 1.8:
        mid_lat_s = (s_lat + n_lat) / 2.0
        km_total = (e_lon - w_lon) * 111.32 * max(0.25, cos(radians(mid_lat_s)))
        km_target = 2.0 if km_total > 7 else (1.0 if km_total > 3 else 0.5)
        px_bar = max(44.0, min(140.0, width * (km_target / max(km_total, 0.1))))
        lbl = f"{int(km_target)} km" if km_target >= 1 else f"{int(km_target * 1000)} m"
        by = map_h - 16
        svg_parts.append(
            f'<g><rect x="14" y="{by - 16}" width="{px_bar + 20:.1f}" height="24" rx="6" fill="#FFFFFF" fill-opacity="0.88"/>'
            f'<line x1="24" y1="{by}" x2="{24 + px_bar:.1f}" y2="{by}" stroke="{ink}" stroke-width="2"/>'
            f'<line x1="24" y1="{by - 4}" x2="24" y2="{by}" stroke="{ink}" stroke-width="1.6"/>'
            f'<line x1="{24 + px_bar:.1f}" y1="{by - 4}" x2="{24 + px_bar:.1f}" y2="{by}" stroke="{ink}" stroke-width="1.6"/>'
            f'<text x="{24 + px_bar / 2:.1f}" y="{by - 4}" text-anchor="middle" font-size="10" font-weight="700" fill="{ink}">{lbl}</text></g>'
        )

    # Clean editorial footer legend bar
    fy = map_h
    svg_parts.append(f'<rect x="0" y="{fy}" width="{width}" height="38" fill="#FFFFFF"/>')
    svg_parts.append(f'<line x1="0" y1="{fy}" x2="{width}" y2="{fy}" stroke="{hairline}" stroke-width="1"/>')
    cx = 16.0
    for d_num in sorted(by_day.keys()):
        color = day_colors[(d_num - 1) % len(day_colors)]
        day_obj = next((d for d in days if d.get("_overview_day", 0) == d_num), {})
        raw_city = str(day_obj.get("city", ""))
        # Prefer the distinguishing district/theme part after "·" when all days share the same city
        short_lbl = raw_city.split("·")[-1].strip() if "·" in raw_city else raw_city
        label = f"D{d_num} {_short(short_lbl or f'Day {d_num}', 14 if compact else 28)}"
        svg_parts.append(f'<rect x="{cx:.1f}" y="{fy + 16:.1f}" width="14" height="4" rx="2" fill="{color}"/>')
        svg_parts.append(
            f'<text x="{cx + 20:.1f}" y="{fy + 22:.1f}" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
            f'font-size="11.5" font-weight="700" fill="{ink}">{_e(label)}</text>'
        )
        cx += 34 + _text_width(label, 11.5)
        if cx > width - 250:
            break
    if en:
        credit_txt = "© OpenStreetMap · OpenFreeMap · Solid Main / Dashed Optional" if bm_uri else "Route Schematic · Dashed = Optional Detour"
    else:
        credit_txt = "© OpenStreetMap · OpenFreeMap · 实线主线 / 虚线备选" if bm_uri else "站序路线示意 · 虚线为可选支线"
    svg_parts.append(
        f'<text x="{width - 14}" y="{fy + 22:.1f}" text-anchor="end" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
        f'font-size="10.5" fill="{muted}">{_e(credit_txt)}</text>'
    )
    svg_parts.append("</svg>")
    return "".join(svg_parts)


def _schematic_strip_svg(
    days: list[dict[str, Any]],
    stops: list[dict[str, Any]],
    day_colors: list[str],
    *,
    width: int,
    height: int,
    ink: str,
    muted: str,
    en: bool = False,
) -> str:
    """Clean horizontal schematic route strip when coordinates are not yet filled."""
    shown = stops[:10]
    n = max(1, len(shown))
    step = (width - 120) / max(1, n - 1) if n > 1 else 0
    cy = height * 0.48
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{"Route Schematic" if en else "站序示意图"}">',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="#F6F3EC" stroke="#E4DFD5"/>',
    ]
    if n > 1:
        parts.append(f'<line x1="60" y1="{cy:.1f}" x2="{width - 60}" y2="{cy:.1f}" stroke="{day_colors[0]}" stroke-width="3" stroke-dasharray="6 4"/>')
    for i, s in enumerate(shown):
        x = 60 + i * step if n > 1 else width / 2
        color = day_colors[(s["day_index"] - 1) % len(day_colors)]
        parts.append(f'<circle cx="{x:.1f}" cy="{cy:.1f}" r="13" fill="{color}" stroke="#FFFFFF" stroke-width="2.5"/>')
        parts.append(f'<text x="{x:.1f}" y="{cy + 4:.1f}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#FFFFFF">{i + 1}</text>')
        ly = cy + (32 if i % 2 == 0 else -24)
        parts.append(
            f'<text x="{x:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
            f'font-size="11" font-weight="600" fill="{ink}">{_e(_short(s["name"], 12))}</text>'
        )
    parts.append(
        f'<text x="{width - 16}" y="{height - 14}" text-anchor="end" font-size="10.5" fill="{muted}">{"Coordinates pending · stop order schematic" if en else "待补全经纬度 · 当前按站序示意"}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)
