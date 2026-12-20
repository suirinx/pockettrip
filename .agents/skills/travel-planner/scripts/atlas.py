"""Editorial Geographic City Map SVG engine (1216 x 960) for Xiaohongshu Daily Posters.

Supports:
- Muted OpenFreeMap WebP raster basemaps (basemap_art)
- GeoJSON vector basemaps (water/park/road/rail)
- Offline editorial architectural fallback grid when unmapped/offline
- Mode-coded smooth route strokes with directional chevrons & optional dashed branches
- Framed landmark illustration vignettes & non-overlapping labels via atlas_layout
- Exact 1:1 hit-area recording for interactive hotspot overlays
"""
from __future__ import annotations

from html import escape
from math import atan2, cos, hypot, radians, sin
import re
from typing import Any
from unicodedata import east_asian_width

from atlas_data import MODES, coordinates, route_edges
from atlas_layout import place_labels

MAP_W = 1216
MAP_H = 1020

NAVY_INK = "#103854"
PIN_RED = "#CB394D"
PIN_OPT = "#B44777"

MODE_COLORS = {
    "walk": "#207AB5",
    "metro": "#265590",
    "train": "#535B93",
    "bus": "#187B84",
    "transit": "#265590",
    "taxi": "#AD692C",
    "car": "#8B7355",
    "ferry": "#297F86",
    "bike": "#4A7B5D",
    "flight": "#515D72",
    "other": "#66757B",
    "unknown": "#66757B",
    "optional": "#B44777",
}

MODES_EN = {
    "walk": "Walk",
    "metro": "Metro",
    "train": "Train",
    "bus": "Bus",
    "flight": "Flight",
    "taxi": "Taxi",
    "transit": "Transit",
    "car": "Drive",
    "ferry": "Ferry",
    "bike": "Bike",
    "other": "Transit",
    "unknown": "",
}


def _e(v: Any) -> str:
    s = str(v if v is not None else "")
    s = __import__("re").sub(r"(?<=[A-Za-zÀ-ÿ])[’‘](?=[A-Za-zÀ-ÿ])", "'", s)
    s = __import__("re").sub(r"[。；;]\s*·", " ·", s)
    return escape(s, quote=True)


def _width_of(text: str, size: float) -> float:
    return sum(size * (0.98 if east_asian_width(c) in "WF" else (0.72 if c.isupper() or c in "→/-" else 0.60)) for c in text)


def _short(text: str, limit: int = 16) -> str:
    s = str(text or "").strip()
    used = 0
    for i, c in enumerate(s):
        used += 2 if east_asian_width(c) in "WF" else 1
        if used > limit:
            return s[: max(1, i - 1)].rstrip(" ·、,，-") + "…"
    return s


class LinearProjection:
    def __init__(self, bounds: list[float], w: int = MAP_W, h: int = MAP_H):
        self.west, self.south, self.east, self.north = map(float, bounds)
        self.w, self.h = float(w), float(h)
        self.sx = self.w / max(1e-6, self.east - self.west)
        self.sy = self.h / max(1e-6, self.north - self.south)

    def __call__(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.west) * self.sx, (self.north - lat) * self.sy


def _clean_map_label(text: str, limit: int = 16) -> str:
    s = __import__("re").sub(r"[⚠️🚨🔥🎮🛍️✈️🏨]|（[^）]*）|\([^)]*\)", "", str(text or "")).strip()
    s = s.replace("【虚线备选】", "[选] ").replace("【虚线 A】", "[A] ").replace("【虚线 B】", "[B] ").strip()
    for sep in (" → ", "→", " & ", " / ", " · "):
        if sep in s:
            head = s.split(sep)[0].strip()
            if len(head) >= 4:
                s = head
                break
    return _short(s or str(text or ""), limit)


def _clean_transit_pill(text: str) -> str:
    s = str(text or "").strip()
    for prefix in ("都营", "Metro ", "东京"):
        if s.startswith(prefix) and len(s) > len(prefix) + 2:
            s = s[len(prefix):].strip()
    s = __import__("re").sub(r"（[^）]*）|\([^)]*\)", "", s).strip()
    if " 换 " in s:
        a, b = s.split(" 换 ", 1)
        s = f"{a.split()[0]}→{b.split()[0]}"
    elif " / " in s:
        s = s.split(" / ", 1)[0].strip()
    return _short(s, 16)


def _compute_bounds(points: list[dict[str, Any]], basemap_art: dict[str, Any] | None) -> list[float] | None:
    if isinstance(basemap_art, dict) and isinstance(basemap_art.get("bounds"), list) and len(basemap_art["bounds"]) == 4:
        return [float(x) for x in basemap_art["bounds"]]
    coords = [coordinates(p) for p in points if not p.get("inset")]
    valid = [c for c in coords if c]
    if not valid:
        return None
    lons = [c[0] for c in valid]
    lats = [c[1] for c in valid]
    west, east = min(lons), max(lons)
    south, north = min(lats), max(lats)
    mid = radians((south + north) / 2.0)
    cos_m = max(0.25, cos(mid))
    span_x = max(0.012, (east - west) * cos_m)
    span_y = max(0.010, north - south)
    pad_x = max(0.004, span_x * 0.25)
    pad_y = max(0.004, span_y * 0.28)
    span_x += 2 * pad_x
    span_y += 2 * pad_y
    ratio = MAP_W / MAP_H
    if span_x / span_y > ratio:
        span_y = span_x / ratio
    else:
        span_x = span_y * ratio
    cx, cy = (west + east) / 2.0, (south + north) / 2.0
    hlon, hlat = (span_x / cos_m) / 2.0, span_y / 2.0
    return [cx - hlon, cy - hlat, cx + hlon, cy + hlat]


def _render_geojson_basemap(basemap: dict[str, Any], proj: LinearProjection) -> str:
    features = basemap.get("features") if isinstance(basemap, dict) else None
    if not isinstance(features, list):
        return ""
    styles = {
        "land": ("#F5F2EB", "none", 0),
        "water": ("#D3E2EC", "#BED3E1", 1),
        "park": ("#E0EBDD", "none", 0),
        "boundary": ("none", "#D5CEC3", 1.2),
        "rail": ("none", "#CFC8BC", 1.5),
        "road": ("none", "#FFFFFF", 2.6),
    }
    order = {"land": 0, "park": 1, "water": 2, "boundary": 3, "rail": 4, "road": 5}
    ranked = sorted(features, key=lambda f: order.get(str(f.get("kind", "")), 9))
    out = []
    for feat in ranked:
        kind = str(feat.get("kind", ""))
        if kind not in styles:
            continue
        fill, stroke, sw = styles[kind]
        geom = feat.get("geometry") or {}
        typ = geom.get("type")
        coords = geom.get("coordinates") or []
        paths = []
        if typ == "LineString" and len(coords) >= 2:
            pts = [proj(p[0], p[1]) for p in coords]
            paths.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts))
        elif typ == "MultiLineString":
            for line in coords:
                if len(line) >= 2:
                    pts = [proj(p[0], p[1]) for p in line]
                    paths.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts))
        elif typ == "Polygon" and coords:
            pts = [proj(p[0], p[1]) for p in coords[0]]
            if len(pts) >= 3:
                paths.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z")
        elif typ == "MultiPolygon":
            for poly in coords:
                if poly and len(poly[0]) >= 3:
                    pts = [proj(p[0], p[1]) for p in poly[0]]
                    paths.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z")
        if paths:
            out.append(
                f'<path d="{" ".join(paths)}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" '
                'stroke-linecap="round" stroke-linejoin="round"/>'
            )
    return "".join(out)


def _unmapped_svg(points: list[dict[str, Any]], edges: list[tuple[int, int]], ctx: dict[str, Any], pal: dict[str, Any]) -> str:
    hit = ctx.get("hit")
    art_fn = ctx.get("art") or (lambda _: "")
    primary = pal.get("primary", "#1E3246")
    ink = pal.get("ink", "#17191C")
    muted = pal.get("muted", "#767A82")
    n = max(1, len(points))
    cols = min(4, n)
    rows = (n + cols - 1) // cols
    cell_w = (MAP_W - 120) / cols
    cell_h = (MAP_H - 140) / max(1, rows)
    centers: dict[int, tuple[float, float]] = {}
    for i in range(1, n + 1):
        r, c = divmod(i - 1, cols)
        if r % 2 == 1:
            c = cols - 1 - c
        cx = 60 + cell_w * (c + 0.5)
        cy = 84 + cell_h * (r + 0.5)
        centers[i] = (cx, cy)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {MAP_W} {MAP_H}">',
        f'<rect width="{MAP_W}" height="{MAP_H}" fill="#F4F1EA"/>',
    ]
    for a, b in edges:
        x1, y1 = centers[a]
        x2, y2 = centers[b]
        mode = points[a - 1].get("mode", "walk")
        opt = bool(points[a - 1].get("optional") or points[b - 1].get("optional"))
        col = MODE_COLORS["optional"] if opt else MODE_COLORS.get(mode, primary)
        dash = ' stroke-dasharray="9 7"' if opt else ""
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{col}" stroke-width="4"{dash} opacity="0.88"/>')
        if hit:
            hit((a, b), "line", x1, y1, x2, y2)
    for i, p in enumerate(points, 1):
        cx, cy = centers[i]
        opt = bool(p.get("optional"))
        col = MODE_COLORS["optional"] if opt else MODE_COLORS.get(p.get("mode", "walk"), primary)
        pic = art_fn(p)
        if pic:
            parts.append(f'<rect x="{cx - 44:.1f}" y="{cy - 98:.1f}" width="88" height="72" rx="12" fill="#FFFFFF" stroke="#E5DFD6" stroke-width="2"/>')
            parts.append(f'<image href="{_e(pic)}" x="{cx - 40:.1f}" y="{cy - 94:.1f}" width="80" height="64" preserveAspectRatio="xMidYMid slice"/>')
        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="18" fill="{("#FFFFFF" if opt else col)}" stroke="{(col if opt else "#FFFFFF")}" stroke-width="3"/>')
        parts.append(f'<text x="{cx:.1f}" y="{cy + 6:.1f}" text-anchor="middle" font-size="15" font-weight="800" fill="{(col if opt else "#FFFFFF")}">{i}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{cy + 36:.1f}" text-anchor="middle" font-size="16" font-weight="700" fill="{ink}">{_e(_short(p["name"], 16))}</text>')
        if p.get("time"):
            parts.append(f'<text x="{cx:.1f}" y="{cy + 56:.1f}" text-anchor="middle" font-size="13" fill="{muted}">{_e(p["time"])}</text>')
        if hit:
            hit(i, "circle", cx, cy, 24)
    parts.append(f'<text x="{MAP_W - 22}" y="{MAP_H - 18}" text-anchor="end" font-size="13" fill="{muted}">站序示意图（待补充经纬度升级为街区底图）</text>')
    parts.append("</svg>")
    return "".join(parts)


def atlas_svg(trip: dict[str, Any], day: dict[str, Any], page: dict[str, Any], ctx: dict[str, Any]) -> str:
    pal = ctx.get("palette") or trip.get("_palette") or {}
    points = page.get("points") or []
    edges = route_edges(points)
    basemap_art = page.get("basemap_art")
    bounds = _compute_bounds(points, basemap_art)
    if not bounds:
        return _unmapped_svg(points, edges, ctx, pal)

    proj = LinearProjection(bounds, MAP_W, MAP_H)
    hit = ctx.get("hit")
    art_fn = ctx.get("art") or (lambda _: "")
    primary = pal.get("primary", "#1E3246")
    ink = pal.get("ink", "#17191C")
    muted = pal.get("muted", "#70747B")

    # Project points (normal stops on geographic map; inset stops cleanly arrayed in corner tray)
    centers: dict[int, tuple[float, float]] = {}
    inset_indices: list[int] = []
    for i, p in enumerate(points, 1):
        c = coordinates(p)
        if p.get("inset") or not c:
            inset_indices.append(i)
        else:
            x, y = proj(c[0], c[1])
            centers[i] = (max(48.0, min(MAP_W - 48.0, x)), max(48.0, min(MAP_H - 58.0, y)))

    # Place inset stops (e.g. distant airport) in a sleek top-right inset tray with generous padding
    if inset_indices:
        tray_w = min(380, max(240, 175 * len(inset_indices) + 40))
        tx0 = MAP_W - tray_w - 28
        ty0 = 20
        for k, idx in enumerate(inset_indices):
            centers[idx] = (tx0 + 82 + k * 168, ty0 + 58)

    # Iterative repulsion pass guaranteeing >= 46px center-to-center pin separation so clustered pins never touch
    normal_keys = [i for i in sorted(centers) if i not in inset_indices]
    for _ in range(22):
        moved = False
        for idx_a in range(len(normal_keys)):
            ia = normal_keys[idx_a]
            ax, ay = centers[ia]
            for idx_b in range(idx_a + 1, len(normal_keys)):
                ib = normal_keys[idx_b]
                bx, by = centers[ib]
                dx, dy = bx - ax, by - ay
                dist = hypot(dx, dy)
                min_sep = 46.0
                if dist < min_sep:
                    if dist < 0.01:
                        dx, dy, dist = 1.0, 0.5, 1.118
                    push = (min_sep - dist) / 2.0 + 1.0
                    ux, uy = dx / dist, dy / dist
                    ax = max(44.0, min(MAP_W - 44.0, ax - ux * push))
                    ay = max(44.0, min(MAP_H - 56.0, ay - uy * push))
                    bx = max(44.0, min(MAP_W - 44.0, bx + ux * push))
                    by = max(44.0, min(MAP_H - 56.0, by + uy * push))
                    centers[ia] = (ax, ay)
                    centers[ib] = (bx, by)
                    moved = True
        if not moved:
            break

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {MAP_W} {MAP_H}">',
        "<defs>",
        '<filter id="soft-shadow" x="-25%" y="-25%" width="150%" height="150%">'
        '<feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#17191C" flood-opacity="0.16"/></filter>',
        '<filter id="card-shadow" x="-20%" y="-20%" width="140%" height="140%">'
        '<feDropShadow dx="0" dy="4" stdDeviation="6" flood-color="#17191C" flood-opacity="0.14"/></filter>',
        "</defs>",
        f'<rect width="{MAP_W}" height="{MAP_H}" fill="#F3F0E9"/>',
    ]

    # Basemap layer
    is_en = str(trip.get("lang") or "zh").strip().lower() == "en"
    mode_labels = MODES_EN if is_en else MODES
    credit = "Route Order Schematic · Dashed = Optional" if is_en else "站序路线示意 · 虚线为可选支线"
    basemap_uri = ""
    if isinstance(basemap_art, dict) and basemap_art.get("art"):
        try:
            basemap_uri = art_fn({"art": basemap_art["art"]})
        except Exception:
            basemap_uri = ""
    if basemap_uri:
        parts.append(f'<image href="{_e(basemap_uri)}" x="0" y="0" width="{MAP_W}" height="{MAP_H}" preserveAspectRatio="none"/>')
        if basemap_art.get("credit"):
            credit = f"{basemap_art['credit']} · {'Route Schematic' if is_en else '站序路线示意'}"
    elif isinstance(day.get("basemap"), dict):
        parts.append(_render_geojson_basemap(day["basemap"], proj))
        if day["basemap"].get("credit"):
            credit = f"{day['basemap']['credit']} · {'Route Schematic' if is_en else '站序路线示意'}"
    else:
        # Clean editorial grid fallback when offline without basemap
        for s in range(1, 8):
            gx = MAP_W * s / 8.0
            parts.append(f'<line x1="{gx:.1f}" y1="0" x2="{gx:.1f}" y2="{MAP_H}" stroke="#E5E0D6" stroke-width="1" stroke-dasharray="4 6"/>')
        for s in range(1, 6):
            gy = MAP_H * s / 6.0
            parts.append(f'<line x1="0" y1="{gy:.1f}" x2="{MAP_W}" y2="{gy:.1f}" stroke="#E5E0D6" stroke-width="1" stroke-dasharray="4 6"/>')

    # Soft vignette border around map edge for magazine polish
    parts.append(f'<rect x="0.5" y="0.5" width="{MAP_W - 1}" height="{MAP_H - 1}" fill="none" stroke="#DCD6CB" stroke-width="1"/>')

    # Inset tray background if distant airport/station exists
    if inset_indices:
        tray_w = min(380, max(240, 175 * len(inset_indices) + 40))
        tx0 = MAP_W - tray_w - 28
        parts.append(
            f'<g filter="url(#card-shadow)">'
            f'<rect x="{tx0}" y="18" width="{tray_w}" height="114" rx="14" fill="#FFFFFF" fill-opacity="0.95" stroke="#E2DCD2" stroke-width="1.2"/>'
            f'<text x="{tx0 + 16}" y="39" font-size="11" font-weight="700" letter-spacing="1.2" fill="{muted}">{"REMOTE HUB" if is_en else "REMOTE HUB · 远郊接驳"}</text>'
            "</g>"
        )

    # Route strokes with crisp cream halo + solid filled directional arrowheads (Paris-Atlas polish)
    segments_for_layout: list[tuple[tuple[float, float], tuple[float, float]]] = []
    transit_pill_rects: list[tuple[float, float, float, float]] = []
    pill_parts: list[str] = []
    for a, b in edges:
        if a not in centers or b not in centers:
            continue
        x1, y1 = centers[a]
        x2, y2 = centers[b]
        segments_for_layout.append(((x1, y1), (x2, y2)))
        src_p, dst_p = points[a - 1], points[b - 1]
        opt = bool(src_p.get("optional") or dst_p.get("optional"))
        mode = src_p.get("mode", "walk")
        col = MODE_COLORS["optional"] if opt else MODE_COLORS.get(mode, primary)
        dash = ' stroke-dasharray="9 8"' if opt else (' stroke-dasharray="6 5"' if mode == "walk" else "")
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#FFFDF8" stroke-width="{10.2 if not opt else 7.6}" stroke-linecap="round" opacity="0.94"/>'
        )
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{col}" stroke-width="{5.4 if not opt else 3.8}" stroke-linecap="round"{dash} opacity="0.96"/>'
        )
        dist = hypot(x2 - x1, y2 - y1)
        if dist >= 58:
            vx, vy = (x2 - x1) / dist, (y2 - y1) / dist
            ratios = (0.34, 0.74) if dist > 250 else (0.58,)
            tip, wing = 11.5, 6.8
            for ratio in ratios:
                ax = x1 + (x2 - x1) * ratio
                ay = y1 + (y2 - y1) * ratio
                p1x, p1y = ax - tip * vx + wing * vy, ay - tip * vy - wing * vx
                p2x, p2y = ax - tip * vx - wing * vy, ay - tip * vy + wing * vx
                parts.append(
                    f'<path d="M{p1x:.1f},{p1y:.1f} L{ax + 4 * vx:.1f},{ay + 4 * vy:.1f} L{p2x:.1f},{p2y:.1f} Z" fill="{col}"/>'
                )
            # Crisp transit pill at midpoint on long non-walk segments (skip gray "交通待定" when mode is unknown)
            if dist >= 145 and (src_p.get("line") or mode not in ("walk", "unknown")):
                badge_txt = _clean_transit_pill(src_p.get("line") or mode_labels.get(mode, ""))
                if badge_txt:
                    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    bw = _width_of(badge_txt, 11.5) + 22
                    rx0, ry0, rx1, ry1 = mx - bw / 2, my - 11.5, mx + bw / 2, my + 11.5
                    transit_pill_rects.append((rx0 - 8, ry0 - 8, rx1 + 8, ry1 + 8))
                    pill_parts.append(
                        f'<rect x="{rx0:.1f}" y="{ry0:.1f}" width="{bw:.1f}" height="23" rx="6" '
                        f'fill="{col}" stroke="#FFFDF8" stroke-width="2" opacity="0.96"/>'
                        f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" font-size="11.5" font-weight="700" fill="#FFFFFF">{_e(badge_txt)}</text>'
                    )
        if hit:
            hit((a, b), "line", x1, y1, x2, y2)
    parts.extend(pill_parts)

    # Use atlas_layout.place_labels(items, anchors, segments, bounds, reserved)
    layout_items: list[tuple[int, float, float]] = []
    anchors_map: dict[int, tuple[float, float]] = {}
    size_map: dict[int, tuple[float, float]] = {}
    art_uris: dict[int, str] = {}
    for i, p in enumerate(points, 1):
        if i not in centers:
            continue
        cx, cy = centers[i]
        pic = ""
        if p.get("art"):
            try:
                pic = art_fn(p)
            except Exception:
                pic = ""
        art_uris[i] = pic
        short_name = _clean_map_label(str(p.get("short_name") or p["name"]), 20)
        en_sub = _short(re.split(r"[·・/&(（→]", str(p.get("local") or ""))[0].strip(), 22)
        if en_sub == short_name:
            en_sub = ""
        text_w = max(_width_of(short_name, 15.5) + 24, _width_of(en_sub, 11.5) + 8)
        if pic:
            w = max(142.0, min(198.0, text_w + 14))
            h = 136.0 if en_sub else 120.0
        else:
            w = max(100.0, min(186.0, text_w + 12))
            h = 40.0 if en_sub or p.get("time") else 26.0
        layout_items.append((i, w, h))
        anchors_map[i] = (cx, cy)
        size_map[i] = (w, h)

    reserved_rects: list[tuple[float, float, float, float]] = [
        (0, MAP_H - 38, 370, MAP_H),
        (MAP_W - 430, MAP_H - 38, MAP_W, MAP_H),
        *transit_pill_rects,
    ]
    if inset_indices:
        tray_w = min(380, max(240, 175 * len(inset_indices) + 40))
        reserved_rects.append((MAP_W - tray_w - 30, 16, MAP_W - 22, 138))
    placed_origins = place_labels(layout_items, anchors_map, segments_for_layout, (16, 16, MAP_W - 20, MAP_H - 42), reserved_rects)

    # Draw delicate leader lines & borderless floating watercolor illustrations + cream-halo typography
    halo = 'paint-order="stroke" stroke="#FAF8F4" stroke-width="5.5" stroke-linejoin="round"'
    sub_halo = 'paint-order="stroke" stroke="#FAF8F4" stroke-width="4.2" stroke-linejoin="round"'
    for i, w, h in layout_items:
        p = points[i - 1]
        cx, cy = centers[i]
        origin = placed_origins.get(i)
        if not origin:
            continue
        x0, y0 = origin
        x1, y1 = x0 + w, y0 + h
        bx, by = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        opt = bool(p.get("optional"))
        badge_col = PIN_OPT if opt else PIN_RED
        if hypot(bx - cx, by - cy) > 42:
            parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke="#7E8D99" stroke-width="1.25" opacity="0.62"/>')

        pic = art_uris.get(i, "")
        short_name = _clean_map_label(str(p.get("short_name") or p["name"]), 20)
        en_sub = _short(re.split(r"[·・/&(（→]", str(p.get("local") or ""))[0].strip(), 22)
        if en_sub == short_name:
            en_sub = ""
        name_w = _width_of(short_name, 15.5)
        row_total = 20 + 5 + name_w
        row_x = x0 + max(2.0, (w - row_total) / 2.0)

        if pic:
            ty = y0 + 114.0
            parts.append(
                f'<g>'
                f'<image href="{_e(pic)}" x="{x0 + 2:.1f}" y="{y0:.1f}" width="{w - 4:.1f}" height="96" preserveAspectRatio="xMidYMid meet" style="mix-blend-mode:multiply"/>'
                f'<circle cx="{row_x + 9:.1f}" cy="{ty - 5.5:.1f}" r="9" fill="{badge_col}" stroke="#FFFDF8" stroke-width="1.8"/>'
                f'<text x="{row_x + 9:.1f}" y="{ty - 2.0:.1f}" text-anchor="middle" font-family="Arial,sans-serif" font-size="10.5" font-weight="800" fill="#FFFFFF">{i}</text>'
                f'<text x="{row_x + 22:.1f}" y="{ty:.1f}" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
                f'font-size="16" font-weight="800" fill="{NAVY_INK}" {halo}>{_e(short_name)}</text>'
                + (
                    f'<text x="{x0 + w / 2:.1f}" y="{ty + 15.5:.1f}" text-anchor="middle" font-family="Georgia,system-ui,sans-serif" '
                    f'font-size="11.5" font-weight="600" fill="#415D71" {sub_halo}>{_e(en_sub)}</text>'
                    if en_sub
                    else ""
                )
                + "</g>"
            )
        else:
            ty = y0 + 17.0
            sub_txt = en_sub or _short(p.get("time", ""), 18)
            parts.append(
                f'<g>'
                f'<circle cx="{row_x + 9:.1f}" cy="{ty - 5.5:.1f}" r="9" fill="{badge_col}" stroke="#FFFDF8" stroke-width="1.8"/>'
                f'<text x="{row_x + 9:.1f}" y="{ty - 2.0:.1f}" text-anchor="middle" font-family="Arial,sans-serif" font-size="10.5" font-weight="800" fill="#FFFFFF">{i}</text>'
                f'<text x="{row_x + 22:.1f}" y="{ty:.1f}" font-family="PingFang SC,Microsoft YaHei,sans-serif" '
                f'font-size="15.5" font-weight="800" fill="{NAVY_INK}" {halo}>{_e(short_name)}</text>'
                + (
                    f'<text x="{x0 + w / 2:.1f}" y="{ty + 15.0:.1f}" text-anchor="middle" font-family="Georgia,system-ui,sans-serif" '
                    f'font-size="11" font-weight="600" fill="#415D71" {sub_halo}>{_e(sub_txt)}</text>'
                    if sub_txt
                    else ""
                )
                + "</g>"
            )
        if hit:
            hit(i, "rect", x0, y0, w, h)

    # Draw jewel-bright crimson / plum numbered pins on top
    for i, p in enumerate(points, 1):
        if i not in centers:
            continue
        cx, cy = centers[i]
        opt = bool(p.get("optional"))
        col = PIN_OPT if opt else PIN_RED
        dash = ' stroke-dasharray="4 3"' if opt else ""
        parts.append(
            f'<g filter="url(#soft-shadow)">'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="16" fill="{col}" stroke="#FFFEF9" stroke-width="3.4"{dash}/>'
            f'<text x="{cx:.1f}" y="{cy + 5.6:.1f}" text-anchor="middle" font-family="Arial,system-ui,sans-serif" '
            f'font-size="15" font-weight="800" fill="#FFFFFF">{i}</text>'
            "</g>"
        )
        if hit:
            hit(i, "circle", cx, cy, 20)

    # Clean bottom strip inside map: North arrow + scale bar + arrow legend (left) & OSM credit (right)
    parts.append(f'<rect x="0" y="{MAP_H - 34}" width="{MAP_W}" height="34" fill="#FAF8F4" fill-opacity="0.88"/>')
    parts.append(f'<line x1="0" y1="{MAP_H - 34}" x2="{MAP_W}" y2="{MAP_H - 34}" stroke="#DDD7CC" stroke-width="1"/>')
    mid_lat_s = (bounds[1] + bounds[3]) / 2.0
    km_total = max(0.1, (bounds[2] - bounds[0]) * 111.32 * max(0.25, cos(radians(mid_lat_s))))
    px_per_km = MAP_W / km_total
    km_target = 0.5
    for cand in (50.0, 20.0, 10.0, 5.0, 2.0, 1.0, 0.5, 0.2):
        if 45.0 <= cand * px_per_km <= 145.0:
            km_target = cand
            break
    else:
        km_target = min((50.0, 20.0, 10.0, 5.0, 2.0, 1.0, 0.5, 0.2), key=lambda c: abs(c * px_per_km - 100.0))
    px_bar = km_target * px_per_km
    scale_lbl = f"{int(km_target)} km" if km_target >= 1 else f"{int(round(km_target * 1000))} m"
    by = MAP_H - 12
    north_lbl = "N↑" if is_en else "北↑"
    arrow_lbl = "Arrows show route order" if is_en else "箭头表示游览顺序"
    parts.append(
        f'<text x="16" y="{by}" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="12" font-weight="700" fill="#415D71">{north_lbl}</text>'
        f'<line x1="56" y1="{by - 1}" x2="{56 + px_bar:.1f}" y2="{by - 1}" stroke="#415D71" stroke-width="1.8"/>'
        f'<line x1="56" y1="{by - 7}" x2="56" y2="{by - 1}" stroke="#415D71" stroke-width="1.5"/>'
        f'<line x1="{56 + px_bar:.1f}" y1="{by - 7}" x2="{56 + px_bar:.1f}" y2="{by - 1}" stroke="#415D71" stroke-width="1.5"/>'
        f'<text x="{56 + px_bar + 10:.1f}" y="{by}" font-family="Arial,sans-serif" font-size="12" font-weight="600" fill="#415D71">{scale_lbl}</text>'
        f'<text x="{56 + px_bar + 64:.1f}" y="{by}" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="11.5" fill="#647785">{arrow_lbl}</text>'
        f'<text x="{MAP_W - 16}" y="{by}" text-anchor="end" font-family="PingFang SC,Microsoft YaHei,sans-serif" font-size="11" fill="#647785">{_e(credit)}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)
