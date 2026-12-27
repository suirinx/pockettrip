"""Prepare a Modern Editorial muted WebP geographic ground layer for each city sheet.

Uses OpenFreeMap vector tiles (key-free), Pillow, and mapbox-vector-tile.
Caches PBF tiles inside travel/.travel-cache/tiles and writes basemaps inside trip_dir/assets/basemaps/.
Gracefully skips with clear notice when offline (--allow-offline-fallback).
"""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import http.client
from io import BytesIO
import json
from math import asinh, atan, cos, degrees, floor, log2, pi, radians, sinh, tan
from pathlib import Path
from threading import Lock
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw
from mapbox_vector_tile import decode

from atlas_basemap_key import footprint_key
from atlas_data import atlas_pages_for
from boundary import CACHE_ROOT, assert_trip_file
from io_primitives import atomic_write_bytes, atomic_write_json, read_json_strict_or_missing
from schema_model import assert_no_pending_ops, normalize_trip, trip_write_lock

ENDPOINT = "https://tiles.openfreemap.org/planet"
USER_AGENT = "TravelEditorialAtlas/2.0 (personal offline trip magazine)"
CREDIT = "© OpenMapTiles · © OpenStreetMap contributors · OpenFreeMap"
W, H = 1216, 1020
SCALE = 1.5
RASTER = (round(W * SCALE), round(H * SCALE))
STYLE_VERSION = "v2-lush"
MERCATOR_LIMIT = 85.05112878
MAX_BYTES, MAX_TILES = 50_000_000, 3000

# Lush Monocle / Paris-Atlas cartography palette (crisp aqua water, botanical sage parks, warm ivory avenues)
_LANDUSE = {
    "residential": "#EFEDE6",
    "neighbourhood": "#F0EEE7",
    "commercial": "#EDE9E2",
    "retail": "#F2ECE1",
    "industrial": "#EAE8E4",
    "railway": "#E7E5E1",
    "school": "#F0EBE2",
    "university": "#EEE9E1",
    "hospital": "#EFEBE5",
    "cemetery": "#DBE7D1",
    "park": "#D1E6CD",
    "garden": "#D2E6C9",
    "pitch": "#D8E9D2",
    "playground": "#D4E6CA",
    "grass": "#DCEBD4",
    "wood": "#CDE3C9",
    "forest": "#CCE0C7",
    "allotments": "#DEE9D1",
}
_COVER = {
    "wood": "#CCE3C7",
    "grass": "#D9E9CE",
    "farmland": "#E9ECD8",
    "wetland": "#CFE4D2",
    "sand": "#F4E9CC",
    "ice": "#EEF4F2",
}


def _atomic_write(path: Path, data: bytes) -> None:
    atomic_write_bytes(path, data)


class Source:
    def __init__(self, cache: Path):
        self.cache = cache
        self.transfer = 0
        self.requests = 0
        self.lock = Lock()
        req = Request(ENDPOINT, headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=25) as stream:
            raw = stream.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("地图服务器的 TileJSON 响应超出预期。")
        self.transfer += len(raw)
        data = json.loads(raw)
        tiles = data.get("tiles") if isinstance(data, dict) else None
        template = next(
            (cand for cand in (tiles if isinstance(tiles, list) else []) if isinstance(cand, str) and cand.startswith("https://")),
            None,
        )
        if not template:
            raise RuntimeError("地图服务器 TileJSON 缺少有效的 HTTPS 瓦片模板。")
        self.template = template
        self.snapshot = hashlib.sha256(self.template.encode()).hexdigest()[:14]
        self.maxzoom = int(data.get("maxzoom", 14))

    def tile(self, key: tuple[int, int, int]) -> bytes:
        z, x_unwrapped, y = key
        x = x_unwrapped % (2**z)
        path = self.cache / self.snapshot / str(z) / str(x) / f"{y}.pbf"
        if path.is_file():
            return path.read_bytes()
        url = self.template.format(z=z, x=x, y=y)
        error = None
        for attempt in range(3):
            with self.lock:
                if self.requests >= MAX_TILES:
                    raise ValueError("本次下载已达到 OpenFreeMap 瓦片上限。")
                self.requests += 1
            try:
                with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=25) as resp:
                    pieces = []
                    while True:
                        with self.lock:
                            allowance = MAX_BYTES - self.transfer
                        if allowance <= 0:
                            raise ValueError("本次下载已达到 OpenFreeMap 50 MB 上限。")
                        chunk = resp.read(min(65_536, allowance))
                        if not chunk:
                            break
                        with self.lock:
                            if self.transfer + len(chunk) > MAX_BYTES:
                                raise ValueError("本次下载已达到 OpenFreeMap 50 MB 上限。")
                            self.transfer += len(chunk)
                        pieces.append(chunk)
                    raw = b"".join(pieces)
                _atomic_write(path, raw)
                return raw
            except HTTPError as exc:
                if exc.code in (204, 404):
                    return b""
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
                error = exc
            except (URLError, TimeoutError, http.client.HTTPException, OSError) as exc:
                error = exc
            if attempt < 2:
                time.sleep(1.2 * (attempt + 1))
        raise RuntimeError(f"无法下载地图瓦片 {z}/{x}/{y}：{error}")


def page_bounds(points: list[dict], ratio: float = W / H) -> list[float] | None:
    coords = [
        (float(p["lon"]), float(p["lat"]))
        for p in points
        if not p.get("inset") and p.get("lon") is not None and p.get("lat") is not None
    ]
    if not coords:
        return None
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    west, east = min(lons), max(lons)
    south, north = min(lats), max(lats)
    mid = radians((south + north) / 2)
    scale_x = max(0.25, cos(mid))
    span_x = max(0.012, (east - west) * scale_x)
    span_y = max(0.010, north - south)
    pad_x = max(0.004, span_x * 0.24)
    pad_y = max(0.004, span_y * 0.28)
    span_x += 2 * pad_x
    span_y += 2 * pad_y
    if span_x / span_y > ratio:
        span_y = span_x / ratio
    else:
        span_x = span_y * ratio
    cx = (west + east) / 2
    cy = (south + north) / 2
    half_lon = (span_x / scale_x) / 2
    half_lat = span_y / 2
    return [
        round(cx - half_lon, 6),
        round(max(-MERCATOR_LIMIT, cy - half_lat), 6),
        round(cx + half_lon, 6),
        round(min(MERCATOR_LIMIT, cy + half_lat), 6),
    ]


def tile_keys(bounds: list[float], maxzoom: int, width: int = W) -> list[tuple[int, int, int]]:
    west, south, east, north = bounds
    lon_span = max(1e-5, east - west)
    zoom = max(4, min(maxzoom, int(floor(log2(360 / lon_span * (width / 320))))))

    def tile_y(lat: float, z: int) -> int:
        rad = radians(max(-MERCATOR_LIMIT, min(MERCATOR_LIMIT, lat)))
        return int(floor((1 - asinh(tan(rad)) / pi) / 2 * (2**z)))

    n = 2**zoom
    x0 = int(floor((west + 180) / 360 * n))
    x1 = int(floor((east + 180) / 360 * n))
    y0 = max(0, min(n - 1, tile_y(north, zoom)))
    y1 = max(0, min(n - 1, tile_y(south, zoom)))
    return [(zoom, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def project_coordinates(key: tuple[int, int, int], extent: int, bounds: list[float], raster: tuple[int, int] = RASTER):
    z, tx, ty = key
    n = 2**z
    west, south, east, north = bounds
    sx = raster[0] / (east - west)
    sy = raster[1] / (north - south)

    def px(x: float) -> int:
        lon = (tx + x / extent) / n * 360 - 180
        return round((lon - west) * sx)

    def py(y: float) -> int:
        lat = degrees(atan(sinh(pi * (1 - 2 * (ty + y / extent) / n))))
        return round((north - lat) * sy)

    return lambda coords: [(px(p[0]), py(p[1])) for p in coords]


def feature_style(layer: str, cls: str | None, geom: str, zoom: int):
    if layer == "landuse" and cls in _LANDUSE:
        return (1, _LANDUSE[cls], 0)
    if layer == "landcover" and cls in _COVER:
        return (2, _COVER[cls], 0)
    if layer == "park":
        return (3, "#D3E6C9", 0)
    if layer == "aeroway":
        return (4, "#D9D9D4", 2 if "Line" in geom else 0)
    if layer == "water":
        return (5, "#B0D9E8", 0)
    if layer == "waterway" and "Line" in geom:
        return (6, "#B4D8E3", 2.5 if cls in ("river", "canal") else 1.2)
    if layer == "building" and zoom >= 13:
        return (7, "#DFDED6", 0)
    if layer != "transportation" or "Line" not in geom:
        return None
    if cls in ("rail", "transit"):
        return (8, "#C9C8BF", 1.35)
    if cls in ("motorway", "trunk", "primary"):
        return (12, "#FFF9E8", 4.4)
    if cls in ("secondary", "tertiary"):
        return (11, "#FFFDF4", 3.5)
    if cls in ("minor", "service", "unclassified", "residential", "living_street"):
        return (10, "#FFFDF8", 2.2 if cls != "service" else 1.35)
    if cls in ("path", "track") and zoom >= 13:
        return (9, "#F9F7EE", 1.05)
    return None


def collect(raw: bytes, key: tuple[int, int, int], bounds: list[float], batches, raster: tuple[int, int] = RASTER):
    if not raw:
        return
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    layers = decode(raw, default_options={"y_coord_down": True})
    for name in ("landuse", "landcover", "park", "aeroway", "water", "waterway", "building", "transportation"):
        layer = layers.get(name)
        if not layer:
            continue
        coords = project_coordinates(key, layer.get("extent", 4096), bounds, raster)
        for feature in layer["features"]:
            geometry = feature["geometry"]
            typ = geometry["type"]
            style = feature_style(name, feature.get("properties", {}).get("class"), typ, key[0])
            if not style:
                continue
            locations = geometry["coordinates"]
            if style[2] and "Line" in typ:
                for line in ([locations] if typ == "LineString" else locations):
                    if len(line) >= 2:
                        batches[style].append(coords(line))
            elif not style[2] and "Polygon" in typ:
                for rings in ([locations] if typ == "Polygon" else locations):
                    polygon = [coords(ring) for ring in rings if len(ring) >= 3]
                    if polygon:
                        batches[style].append(polygon)


def fill_polygon(image: Image.Image, draw: ImageDraw.ImageDraw, polygon, color: str) -> None:
    outer, *holes = polygon
    if not holes:
        draw.polygon(outer, fill=color)
        return
    xs, ys = zip(*outer)
    x0, y0 = max(0, min(xs)), max(0, min(ys))
    x1, y1 = min(image.width, max(xs) + 1), min(image.height, max(ys) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    mask = Image.new("1", (x1 - x0, y1 - y0))
    m = ImageDraw.Draw(mask)
    for i, ring in enumerate(polygon):
        m.polygon([(x - x0, y - y0) for x, y in ring], fill=int(i == 0))
    image.paste(color, (x0, y0, x1, y1), mask)


def draw_page(source: Source, bounds: list[float], width: int = W, height: int = H):
    raster = (round(width * SCALE), round(height * SCALE))
    keys = tile_keys(bounds, source.maxzoom, width=width)
    batches = defaultdict(list)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, raw in zip(keys, pool.map(source.tile, keys)):
            collect(raw, key, bounds, batches, raster=raster)
    if not batches:
        raise ValueError(f"地图范围里没有可绘制要素：{bounds}")
    image = Image.new("RGB", raster, "#F3EFE6")
    draw = ImageDraw.Draw(image)
    for (rank, color, stroke_w), features in sorted(batches.items()):
        if stroke_w:
            if rank >= 11:
                casing = "#D4CEC2" if rank == 12 else "#DED9CE"
                for pts in features:
                    draw.line(pts, fill=casing, width=round((stroke_w + 1.0) * SCALE), joint="curve")
            for pts in features:
                draw.line(pts, fill=color, width=max(1, round(stroke_w * SCALE)), joint="curve")
        else:
            for polygon in features:
                fill_polygon(image, draw, polygon, color)
    return image.resize((width, height), Image.Resampling.LANCZOS), len(keys), keys[0][0]


def _day_footprint_parts(raw_day: dict[str, Any], norm_day: dict[str, Any]) -> tuple[str, str, tuple[str, ...]]:
    day_id = str(norm_day.get("day_id") or "")
    day_date = str(raw_day.get("date") or norm_day.get("date") or "")
    day_stop_ids = tuple(
        str(s.get("stop_id") or "")
        for s in (norm_day.get("stops") or [])
        if isinstance(s, dict)
    )
    return day_id, day_date, day_stop_ids


def _page_stable_footprint(
    raw_day: dict[str, Any],
    norm_day: dict[str, Any],
    page: dict[str, Any],
    *,
    custom_page_raw: dict[str, Any] | None = None,
) -> tuple[Any, ...]:
    """Stable footprint for a single atlas page: day id + date + day/page stop ids + coord footprint + custom page key."""
    day_id, day_date, day_stop_ids = _day_footprint_parts(raw_day, norm_day)
    page_stop_ids = tuple(
        str(p.get("stop_id") or p.get("name") or "")
        for p in (page.get("points") or [])
        if isinstance(p, dict)
    )
    page_fp = footprint_key(page.get("points") or [])
    if custom_page_raw is not None:
        custom_key = str(custom_page_raw.get("page_id") or custom_page_raw.get("id") or custom_page_raw.get("title") or "")
        return ("custom", day_id, day_date, day_stop_ids, page_stop_ids, page_fp, custom_key)
    return ("default", day_id, day_date, day_stop_ids, page_stop_ids, page_fp, "")


def _overview_stable_footprint(raw_trip: dict[str, Any], norm_trip: dict[str, Any]) -> tuple[Any, ...]:
    raw_days = raw_trip.get("days") if isinstance(raw_trip.get("days"), list) else []
    norm_days = norm_trip.get("days") if isinstance(norm_trip.get("days"), list) else []
    day_sigs = tuple(
        _day_footprint_parts(rd, nd)
        for rd, nd in zip(raw_days, norm_days)
        if isinstance(rd, dict) and isinstance(nd, dict)
    )
    all_pts = [
        {"lon": s["lon"], "lat": s["lat"], "inset": s.get("inset")}
        for d in norm_days
        if isinstance(d, dict)
        for s in (d.get("stops") or [])
        if isinstance(s, dict) and s.get("lon") is not None and s.get("lat") is not None and not s.get("inset")
    ]
    return (day_sigs, footprint_key(all_pts))


def _index_current_pages(raw_trip: dict[str, Any], norm_trip: dict[str, Any]) -> dict[tuple[Any, ...], list[tuple[dict[str, Any], dict[str, Any] | None, str]]]:
    """Map stable page footprint -> list of (raw_day, custom_page_raw_or_None, page_fp) targets."""
    targets: dict[tuple[Any, ...], list[tuple[dict[str, Any], dict[str, Any] | None, str]]] = defaultdict(list)
    raw_days = raw_trip.get("days") if isinstance(raw_trip.get("days"), list) else []
    norm_days = norm_trip.get("days") if isinstance(norm_trip.get("days"), list) else []
    for raw_day, norm_day in zip(raw_days, norm_days):
        if not isinstance(raw_day, dict) or not isinstance(norm_day, dict):
            continue
        custom_pages = raw_day.get("atlas_pages") if isinstance(raw_day.get("atlas_pages"), list) else None
        for idx, page in enumerate(atlas_pages_for(norm_day)):
            custom_raw = custom_pages[idx] if (custom_pages and idx < len(custom_pages) and isinstance(custom_pages[idx], dict)) else None
            fp_tuple = _page_stable_footprint(raw_day, norm_day, page, custom_page_raw=custom_raw)
            page_fp = footprint_key(page.get("points") or [])
            targets[fp_tuple].append((raw_day, custom_raw, page_fp))
    return targets


def _commit_basemap_patches(
    resolved: Path,
    page_patches: list[dict[str, Any]],
    overview_patch: dict[str, Any] | None,
    *,
    pending_images: dict[str, bytes] | None = None,
) -> tuple[int, list[dict[str, Any]], int]:
    """Acquire ``trip_write_lock``, reject pending/corrupt ``.ops/``, re-read ``trip.json``,
    publish staged basemap files inside the lock (or verify reused files still exist),
    and apply ONLY basemap fields whose stable footprint still matches (patch-only write).
    """
    applied = 0
    published = 0
    skipped: list[dict[str, Any]] = []
    if not page_patches and overview_patch is None:
        return applied, skipped, published

    staged = dict(pending_images or {})
    written_rels: set[str] = set()

    def _ensure_asset_ready(rel_art: str) -> bool:
        nonlocal published
        dest = resolved.parent / rel_art
        if rel_art in staged and rel_art not in written_rels:
            _atomic_write(dest, staged[rel_art])
            written_rels.add(rel_art)
            published += 1
            return dest.is_file()
        return dest.is_file()

    with trip_write_lock(resolved.parent):
        assert_no_pending_ops(resolved.parent, action="提交底图元数据到 trip.json")
        latest = read_json_strict_or_missing(resolved, default_factory=None, expect_type=dict)
        if latest is None:
            raise FileNotFoundError(f"提交底图时找不到行程文件：{resolved.name}")
        latest_norm = normalize_trip(latest)
        changed = False

        if overview_patch is not None:
            cur_ov_fp = _overview_stable_footprint(latest, latest_norm)
            if cur_ov_fp == overview_patch["footprint"]:
                ov_art = str((overview_patch.get("data") or {}).get("art") or "")
                if not ov_art or not _ensure_asset_ready(ov_art):
                    skipped.append({
                        "kind": "overview_basemap",
                        "reason": "目标总览底图文件在提交时不存在，已跳过元数据回写以避免悬空引用",
                    })
                else:
                    if latest.get("overview_basemap") != overview_patch["data"]:
                        latest["overview_basemap"] = overview_patch["data"]
                        changed = True
                    applied += 1
            else:
                skipped.append({
                    "kind": "overview_basemap",
                    "reason": "行程站点或日期结构在底图下载期间已变更，已跳过总览底图回写以避免错配",
                })

        if page_patches:
            targets = _index_current_pages(latest, latest_norm)
            for patch in page_patches:
                matches = targets.get(patch["footprint"]) or []
                if len(matches) != 1:
                    skipped.append({
                        "kind": "page_basemap",
                        "day_id": patch["day_id"],
                        "day_date": patch["day_date"],
                        "page_index": patch["page_index"],
                        "page_fp": patch["page_fp"],
                        "reason": (
                            "多张地图命中相同足迹，无法唯一定位，已跳过回写"
                            if len(matches) > 1
                            else "该日/分页的稳定足迹（day_id/date/stop_ids/坐标）在下载期间已变化，已跳过回写"
                        ),
                    })
                    continue
                patch_art = str((patch.get("data") or {}).get("art") or "")
                if not patch_art or not _ensure_asset_ready(patch_art):
                    skipped.append({
                        "kind": "page_basemap",
                        "day_id": patch["day_id"],
                        "day_date": patch["day_date"],
                        "page_index": patch["page_index"],
                        "page_fp": patch["page_fp"],
                        "reason": "目标底图文件在提交时不存在（可能已被并发清理），已跳过元数据回写以避免悬空引用",
                    })
                    continue
                raw_day, custom_raw, page_fp = matches[0]
                if custom_raw is not None:
                    if custom_raw.get("basemap_art") != patch["data"]:
                        custom_raw["basemap_art"] = patch["data"]
                        changed = True
                else:
                    ab = raw_day.get("atlas_basemaps")
                    if not isinstance(ab, dict):
                        ab = {}
                        raw_day["atlas_basemaps"] = ab
                    if ab.get(page_fp) != patch["data"]:
                        ab[page_fp] = patch["data"]
                        changed = True
                applied += 1

        if changed:
            atomic_write_json(resolved, latest)

    return applied, skipped, published


def prepare_trip_basemaps(
    trip_path: Path,
    *,
    allow_cache: bool = False,
    allow_offline_fallback: bool = True,
) -> dict[str, object]:
    resolved = assert_trip_file(trip_path, allow_cache=allow_cache)
    raw_trip = read_json_strict_or_missing(resolved, default_factory=None, expect_type=dict)
    if raw_trip is None:
        raise FileNotFoundError(f"找不到行程文件：{resolved.name}")
    norm_trip = normalize_trip(raw_trip)
    cache_dir = CACHE_ROOT / "tiles"
    try:
        source = Source(cache_dir)
    except Exception as exc:
        if allow_offline_fallback:
            return {
                "ok": False,
                "fallback": True,
                "message": f"底图瓦片服务暂不可达（已降级离线底图）：{exc}",
                "generated": 0,
                "applied_patches": 0,
                "skipped_patches": [],
            }
        raise

    # Phase 1 (lock-free): download tiles and render WebP bytes in memory;
    # publication to assets/basemaps/ happens atomically inside trip_write_lock in Phase 2
    # so concurrent prune_orphan_basemaps can never delete uncommitted images.
    page_patches: list[dict[str, Any]] = []
    pending_images: dict[str, bytes] = {}
    raw_days = raw_trip.get("days") if isinstance(raw_trip.get("days"), list) else []
    norm_days = norm_trip.get("days") if isinstance(norm_trip.get("days"), list) else []
    for day_index, (raw_day, day) in enumerate(zip(raw_days, norm_days)):
        if not isinstance(raw_day, dict) or not isinstance(day, dict):
            continue
        custom_pages = raw_day.get("atlas_pages") if isinstance(raw_day.get("atlas_pages"), list) else None
        for i, page in enumerate(atlas_pages_for(day), 1):
            bounds = page_bounds(page["points"])
            if not bounds:
                continue
            digest = hashlib.sha256(json.dumps([STYLE_VERSION, source.snapshot, W, H, bounds], separators=(",", ":")).encode()).hexdigest()[:12]
            day_tag = str(day.get("date") or f"d{day_index + 1}").replace("/", "-")
            relative = f"assets/basemaps/{day_tag}-{i:02d}-{digest}.webp"
            dest = resolved.parent / relative
            if not dest.is_file() and relative not in pending_images:
                try:
                    image, count, zoom = draw_page(source, bounds)
                except Exception:
                    if allow_offline_fallback:
                        continue
                    raise
                buf = BytesIO()
                image.save(buf, "WEBP", quality=90, method=5)
                pending_images[relative] = buf.getvalue()
            custom_raw = custom_pages[i - 1] if (custom_pages and i - 1 < len(custom_pages) and isinstance(custom_pages[i - 1], dict)) else None
            page_patches.append({
                "footprint": _page_stable_footprint(raw_day, day, page, custom_page_raw=custom_raw),
                "day_id": str(day.get("day_id") or ""),
                "day_date": str(raw_day.get("date") or day.get("date") or ""),
                "page_index": i,
                "page_fp": footprint_key(page["points"]),
                "data": {"art": relative, "bounds": bounds, "credit": CREDIT},
            })

    # Trip-wide overview editorial basemap (exact 1360x822 viewport for V1 总路线图/方案PDF/互动地图离线底图)
    overview_patch: dict[str, Any] | None = None
    all_pts = [
        {"lon": s["lon"], "lat": s["lat"], "inset": s.get("inset")}
        for d in norm_days
        if isinstance(d, dict)
        for s in (d.get("stops") or [])
        if isinstance(s, dict) and s.get("lon") is not None and s.get("lat") is not None and not s.get("inset")
    ]
    if len(all_pts) >= 2:
        ov_w, ov_h = 1360, 822
        ov_bounds = page_bounds(all_pts, ratio=ov_w / ov_h)
        if ov_bounds and max(ov_bounds[2] - ov_bounds[0], ov_bounds[3] - ov_bounds[1]) <= 1.5:
            ov_digest = hashlib.sha256(json.dumps([STYLE_VERSION, source.snapshot, "overview", ov_w, ov_h, ov_bounds], separators=(",", ":")).encode()).hexdigest()[:12]
            ov_rel = f"assets/basemaps/overview-{ov_digest}.webp"
            ov_dest = resolved.parent / ov_rel
            if not ov_dest.is_file() and ov_rel not in pending_images:
                try:
                    ov_img, _, _ = draw_page(source, ov_bounds, width=ov_w, height=ov_h)
                    buf = BytesIO()
                    ov_img.save(buf, "WEBP", quality=90, method=5)
                    pending_images[ov_rel] = buf.getvalue()
                except Exception:
                    if not allow_offline_fallback:
                        raise
            if ov_dest.is_file() or ov_rel in pending_images:
                overview_patch = {
                    "footprint": _overview_stable_footprint(raw_trip, norm_trip),
                    "data": {"art": ov_rel, "bounds": ov_bounds, "credit": CREDIT},
                }

    # Phase 2 (locked): re-read trip.json under trip_write_lock, publish staged WebPs,
    # verify reused files still exist, and apply only matching patches.
    applied_patches, skipped_patches, generated = _commit_basemap_patches(
        resolved,
        page_patches,
        overview_patch,
        pending_images=pending_images,
    )

    return {
        "ok": True,
        "fallback": False,
        "generated": generated,
        "applied_patches": applied_patches,
        "skipped_patches": skipped_patches,
        "bytes": source.transfer,
        "tiles": source.requests,
    }
