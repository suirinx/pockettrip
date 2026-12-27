"""WGS-84 <-> GCJ-02 coordinate transforms and China/Overseas key-free navigation links."""
from __future__ import annotations

import math
import re
from urllib.parse import quote, urlencode, urlsplit

from boundary import sanitize_public_url
from stop_policy import is_en_lang

_PI = math.pi
_A = 6378245.0
_EE = 0.00669342162296594323

_CHINA_KEYWORDS = (
    "中国", "china",
    "北京", "beijing", "上海", "shanghai", "广州", "guangzhou", "深圳", "shenzhen",
    "成都", "chengdu", "重庆", "chongqing", "杭州", "hangzhou", "苏州", "suzhou",
    "南京", "nanjing", "西安", "xi'an", "xian", "武汉", "wuhan", "长沙", "changsha",
    "厦门", "xiamen", "青岛", "qingdao", "昆明", "kunming", "丽江", "lijiang",
    "大理", "dali", "拉萨", "lhasa", "乌鲁木齐", "urumqi", "哈尔滨", "harbin",
    "沈阳", "shenyang", "大连", "dalian", "天津", "tianjin", "桂林", "guilin",
    "三亚", "sanya", "海口", "haikou", "珠海", "zhuhai", "张家界", "zhangjiajie",
    "九寨沟", "川西", "新疆", "西藏", "云南", "贵州", "四川", "浙江", "江苏", "福建",
    "广东", "广西", "湖南", "湖北", "陕西", "甘肃", "青海", "内蒙古", "辽宁", "吉林",
    "黑龙江", "山东", "山西", "河南", "河北", "安徽", "江西", "宁夏", "海南",
)
_NON_MAINLAND_KEYWORDS = (
    "香港", "hong kong", "澳门", "macau", "macao", "台湾", "taiwan", "台北", "taipei", "高雄", "kaohsiung",
    "东京", "tokyo", "京都", "kyoto", "大阪", "osaka", "日本", "japan", "韩国", "korea",
    "新加坡", "singapore", "巴黎", "paris", "伦敦", "london", "罗马", "rome",
)


def _out_of_china_bbox(lat: float, lon: float) -> bool:
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def is_hk_mo_tw(lat: float, lon: float) -> bool:
    """Refined geographic boundaries for Hong Kong, Macau, and Taiwan where Google Maps works natively.

    Splits the northern Hong Kong border along Shenzhen Bay / Sham Chun River so central Shenzhen
    (Nanshan, Futian 22.5431/114.0579, Luohu 22.548/114.131) and Zhuhai are NOT misclassified.
    """
    if 22.13 <= lat <= 22.555 and 113.82 <= lon <= 114.45:  # Hong Kong
        if lon < 113.97:
            if lat <= 22.47:
                return True
        elif lon < 114.10:
            if lat <= 22.515:
                return True
        elif lon < 114.18:
            if lat <= 22.532:
                return True
        else:
            if lat <= 22.555:
                return True
    if 22.10 <= lat <= 22.215 and 113.52 <= lon <= 113.60:  # Macau (south of Gongbei border)
        return True
    if 21.85 <= lat <= 25.35 and 119.30 <= lon <= 122.10:  # Taiwan
        return True
    return False


# Approximate Mongolia territory polygon (lat, lon) traced along the China-Mongolia border
# so northern Xinjiang (Altay/Turpan/Hami) and Inner Mongolia (Erenhot/Xilinhot/Manzhouli)
# remain inside Mainland China while Mongolia (Ulaanbaatar/Khovd/Dalanzadgad/Choibalsan) is excluded.
_MONGOLIA_POLY: tuple[tuple[float, float], ...] = (
    (49.15, 87.80),  # Altai Tavan Bogd tripoint (CN/MN/RU)
    (48.10, 89.20),
    (46.80, 91.00),
    (45.10, 93.20),
    (44.30, 95.80),
    (42.75, 97.50),
    (42.65, 100.50),
    (41.60, 105.00),  # Southernmost Gobi border
    (42.50, 109.00),
    (43.80, 111.75),  # Just north of Erenhot (43.65, 111.98)
    (44.95, 113.50),
    (45.65, 116.50),  # North of Xilinhot (43.93, 116.05) & Dong Ujimqin
    (46.65, 119.65),  # Easternmost Khalkhyn Gol tip
    (47.90, 118.20),
    (48.80, 116.50),  # South of Manzhouli (49.60, 117.45)
    (49.85, 116.65),  # CN/MN/RU eastern tripoint
    (52.20, 112.00),  # Northern Russian border envelope
    (52.20, 98.00),
    (50.60, 90.00),
)


def _point_in_polygon(lat: float, lon: float, poly: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def is_mainland_china_coord(lat: float | None, lon: float | None) -> bool:
    if lat is None or lon is None:
        return False
    if _out_of_china_bbox(lat, lon) or is_hk_mo_tw(lat, lon):
        return False
    # Exclude Japan / Korea / Mongolia / SE Asia corners inside the coarse bbox
    if lon > 124.2 and lat < 40.0:  # Korea / Japan
        return False
    if lat < 18.0:  # South China Sea / SE Asia
        return False
    if lon < 97.5 and lat < 27.5:  # India / Myanmar / Nepal
        return False
    if lon < 105.0 and lat < 21.0:  # Vietnam / Laos
        return False
    if lat > 41.5 and 87.5 <= lon <= 120.0 and _point_in_polygon(lat, lon, _MONGOLIA_POLY):
        return False
    return True


_EXPLICIT_MAINLAND_TOKENS = frozenset({
    "mainland", "mainland_china", "mainland-china", "china_mainland",
    "中国内地", "中国大陆", "内地", "大陆",
})
_BROAD_CHINA_TOKENS = frozenset({"cn", "chn", "china", "prc", "中国"})
_EXPLICIT_OVERSEAS_TOKENS = frozenset({
    "overseas", "international", "intl", "abroad",
    "海外", "境外", "港澳台",
})


def is_mainland_china(
    *,
    lat: float | None = None,
    lon: float | None = None,
    city: str = "",
    region: str = "",
    provider: str = "",
) -> bool:
    p = (provider or "").strip().lower()
    if p == "amap":
        return True
    if p in ("google", "apple"):
        return False
    city_low = str(city or "").strip().lower()
    reg = (region or "").strip().lower()
    # 1) Explicit city-level non-mainland indicator (e.g. Hong Kong / Macau / Taiwan / Tokyo)
    if city_low and any(k in city_low for k in _NON_MAINLAND_KEYWORDS):
        return False
    # 2) Explicit regional overrides (mainland / overseas) take priority over coarse geographic heuristics
    if reg in _EXPLICIT_MAINLAND_TOKENS:
        return True
    if reg in _EXPLICIT_OVERSEAS_TOKENS:
        return False
    # 3) Geographic HK/MO/TW exclusions apply before broad country labels ("China", "cn", "中国")
    if lat is not None and lon is not None and is_hk_mo_tw(lat, lon):
        return False
    text = f"{city} {region}".lower()
    if any(k in text for k in _NON_MAINLAND_KEYWORDS):
        return False
    if reg in _BROAD_CHINA_TOKENS:
        return True
    if any(k in text for k in _CHINA_KEYWORDS):
        return True
    return is_mainland_china_coord(lat, lon)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * _PI) + 40.0 * math.sin(y / 3.0 * _PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * _PI) + 320.0 * math.sin(y * _PI / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * _PI) + 40.0 * math.sin(x / 3.0 * _PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * _PI) + 300.0 * math.sin(x / 30.0 * _PI)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    if not is_mainland_china_coord(lat, lon):
        return lat, lon
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * _PI
    magic = math.sin(radlat)
    magic = 1.0 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1.0 - _EE)) / (magic * sqrtmagic) * _PI)
    dlon = (dlon * 180.0) / (_A / sqrtmagic * math.cos(radlat) * _PI)
    return lat + dlat, lon + dlon


def gcj02_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    """Iterative inverse (sub-meter accuracy) from GCJ-02 to WGS-84."""
    if not is_mainland_china_coord(lat, lon):
        return lat, lon
    w_lat, w_lon = lat, lon
    for _ in range(6):
        g_lat, g_lon = wgs84_to_gcj02(w_lat, w_lon)
        d_lat, d_lon = g_lat - lat, g_lon - lon
        w_lat -= d_lat
        w_lon -= d_lon
        if abs(d_lat) < 1e-7 and abs(d_lon) < 1e-7:
            break
    return w_lat, w_lon


def normalize_to_wgs84(lat: float, lon: float, coord_system: str = "wgs84") -> tuple[float, float]:
    crs = (coord_system or "wgs84").strip().lower()
    if crs in ("gcj02", "gcj-02", "amap", "mars"):
        return gcj02_to_wgs84(lat, lon)
    return lat, lon


def normalize_to_gcj02(lat: float, lon: float, coord_system: str = "wgs84") -> tuple[float, float]:
    crs = (coord_system or "wgs84").strip().lower()
    if crs in ("gcj02", "gcj-02", "amap", "mars"):
        return lat, lon
    return wgs84_to_gcj02(lat, lon)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def safe_http_url(value: str | None) -> str:
    url = str(value or "").strip()
    if not url or any(ord(c) < 32 for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() in {"https", "http"} and parsed.hostname:
            return url
    except ValueError:
        return ""
    return ""


def _clean_city_name(city: str) -> str:
    raw = str(city or "").strip()
    if not raw:
        return ""
    return re.split(r"[·|—–/（(]", raw, maxsplit=1)[0].strip()


def _primary_place_label(local: str, name: str, fallback: str) -> str:
    raw = str(local or "").strip()
    if raw:
        first = raw.split("·", 1)[0].strip()
        if first:
            return first
    return (str(name or "").strip() or fallback or "目的地").strip()


def place_nav_links(
    *,
    name: str,
    local: str = "",
    city: str = "",
    region: str = "",
    lat: float | None = None,
    lon: float | None = None,
    coord_system: str = "wgs84",
    place_url: str = "",
    nav_provider: str = "",
    lang: str = "zh",
) -> dict[str, str]:
    """Return primary & secondary key-free navigation URLs adapted for China vs Overseas."""
    valid_place = sanitize_public_url(place_url, allow_nav_query=True)
    req_provider = (nav_provider or "").strip().lower()
    china = is_mainland_china(
        lat=lat,
        lon=lon,
        city=city,
        region=region,
        provider="" if req_provider == "apple" else nav_provider,
    )
    city_clean = _clean_city_name(city)
    label = _primary_place_label(local, name, city_clean)
    query_text = f"{label} {city_clean}".strip() if city_clean and city_clean.lower() not in label.lower() else label

    has_coords = (
        lat is not None
        and lon is not None
        and math.isfinite(lat)
        and math.isfinite(lon)
        and abs(lat) <= 90
        and abs(lon) <= 180
    )

    if has_coords:
        w_lat, w_lon = normalize_to_wgs84(float(lat), float(lon), coord_system)
        g_lat, g_lon = normalize_to_gcj02(float(lat), float(lon), coord_system)
        coord_str = f"{w_lat:.6f},{w_lon:.6f}"
        google_url = "https://www.google.com/maps/search/?" + urlencode({"api": "1", "query": coord_str})
        google_from_me = "https://www.google.com/maps/dir/?" + urlencode({"api": "1", "destination": coord_str, "travelmode": "transit"})
        apple_url = f"https://maps.apple.com/?ll={w_lat:.6f},{w_lon:.6f}&q={quote(label)}"
        apple_from_me = f"https://maps.apple.com/?daddr={w_lat:.6f},{w_lon:.6f}&dirflg=r"
        amap_url = (
            f"https://uri.amap.com/marker?position={g_lon:.6f},{g_lat:.6f}"
            f"&name={quote(name or label)}&src=travel-workflow&coordinate=gaode&callnative=1"
        )
        amap_from_me = (
            f"https://uri.amap.com/navigation?to={g_lon:.6f},{g_lat:.6f},{quote(name or label)}"
            "&mode=bus&src=travel-workflow&coordinate=gaode&callnative=1"
        )
    else:
        google_url = "https://www.google.com/maps/search/?" + urlencode({"api": "1", "query": query_text})
        google_from_me = "https://www.google.com/maps/dir/?" + urlencode({"api": "1", "destination": query_text, "travelmode": "transit"})
        apple_url = "https://maps.apple.com/?q=" + quote(query_text)
        apple_from_me = "https://maps.apple.com/?daddr=" + quote(query_text) + "&dirflg=r"
        amap_url = f"https://uri.amap.com/search?keyword={quote(query_text)}&src=travel-workflow&callnative=1"
        amap_from_me = f"https://uri.amap.com/navigation?to=,,{quote(query_text)}&mode=bus&src=travel-workflow&coordinate=gaode&callnative=1"

    # Routing rule:
    # - Overseas (incl. HK/MO/TW): Google Maps (primary) / Apple Maps (secondary, or primary if nav_provider="apple")
    # - Mainland China: Amap (primary) / Apple Maps (secondary, or primary if nav_provider="apple")
    en = is_en_lang(lang)
    lbl_google = "Google Maps" if en else "Google 地图"
    lbl_apple = "Apple Maps" if en else "Apple 地图"
    lbl_amap = "Amap" if en else "高德地图"
    if req_provider == "apple":
        resolved_provider = "apple"
        primary_url = apple_url
        primary_label = lbl_apple
        secondary_url = amap_from_me if china else google_from_me
        secondary_label = lbl_amap if china else lbl_google
        from_me_url = apple_from_me
    elif china:
        resolved_provider = "amap"
        primary_url = amap_url
        primary_label = lbl_amap
        secondary_url = apple_from_me
        secondary_label = lbl_apple
        from_me_url = amap_from_me
    else:
        resolved_provider = "google"
        primary_url = google_url
        primary_label = lbl_google
        secondary_url = apple_from_me
        secondary_label = lbl_apple
        from_me_url = google_from_me

    # If user explicitly supplied a map link, honor it as primary.
    if valid_place:
        host = (urlsplit(valid_place).hostname or "").lower()
        if host in {"maps.apple.com", "maps.app.goo.gl", "maps.google.com", "ditu.amap.com", "uri.amap.com", "surl.amap.com"} or (
            host in {"google.com", "www.google.com"} and urlsplit(valid_place).path.startswith("/maps")
        ):
            primary_url = valid_place

    result = {
        "provider": resolved_provider,
        "primary_label": primary_label,
        "primary_url": primary_url,
        "from_me_url": from_me_url,
        "secondary_label": secondary_label,
        "secondary_url": secondary_url,
        "google_url": google_url,
        "amap_url": amap_url,
        "apple_url": apple_url,
        "apple_from_me_url": apple_from_me,
    }
    if valid_place and valid_place != primary_url:
        result["place_url"] = valid_place
    return result


_GOOGLE_TRAVELMODE = {
    "walk": "walking",
    "bike": "bicycling",
    "car": "driving",
    "taxi": "driving",
    "metro": "transit",
    "bus": "transit",
    "train": "transit",
    "ferry": "transit",
    "transit": "transit",
}
_AMAP_MODE = {
    "walk": "walk",
    "bike": "ride",
    "car": "car",
    "taxi": "car",
    "metro": "bus",
    "bus": "bus",
    "train": "bus",
    "ferry": "bus",
    "transit": "bus",
}


def directions_url(
    *,
    origin_text: str,
    dest_text: str,
    mode: str = "transit",
    origin_lat: float | None = None,
    origin_lon: float | None = None,
    dest_lat: float | None = None,
    dest_lon: float | None = None,
    coord_system: str = "wgs84",
    city: str = "",
    region: str = "",
    nav_provider: str = "",
    lang: str = "zh",
) -> dict[str, str]:
    """Generate a key-free turn-by-turn directions URL (Amap for mainland China, Google elsewhere)."""
    has_o = (
        origin_lat is not None and origin_lon is not None
        and math.isfinite(origin_lat) and math.isfinite(origin_lon)
    )
    has_d = (
        dest_lat is not None and dest_lon is not None
        and math.isfinite(dest_lat) and math.isfinite(dest_lon)
    )
    if mode == "flight" or (not dest_text and not has_d):
        return {"url": "", "label": "", "provider": ""}
    if not has_o and not has_d and origin_text == dest_text:
        return {"url": "", "label": "", "provider": ""}

    req_provider = (nav_provider or "").strip().lower()
    if req_provider == "apple":
        apple_dirflg = {"walk": "w", "car": "d", "taxi": "d", "bike": "w"}.get(mode, "r")
        params_apple: dict[str, str] = {"dirflg": apple_dirflg}
        if has_o:
            olat, olon = normalize_to_wgs84(float(origin_lat), float(origin_lon), coord_system)
            params_apple["saddr"] = f"{olat:.6f},{olon:.6f}"
        elif origin_text:
            params_apple["saddr"] = origin_text
        if has_d:
            dlat, dlon = normalize_to_wgs84(float(dest_lat), float(dest_lon), coord_system)
            params_apple["daddr"] = f"{dlat:.6f},{dlon:.6f}"
        else:
            params_apple["daddr"] = dest_text
        url = "https://maps.apple.com/?" + urlencode(params_apple)
        return {"url": url if len(url) <= 2048 else "", "label": "Apple Maps" if is_en_lang(lang) else "Apple 导航", "provider": "apple"}

    china = is_mainland_china(
        lat=dest_lat if dest_lat is not None else origin_lat,
        lon=dest_lon if dest_lon is not None else origin_lon,
        city=city,
        region=region,
        provider=nav_provider,
    )
    if china:
        amap_mode = _AMAP_MODE.get(mode, "bus")
        params: dict[str, str] = {"mode": amap_mode, "src": "travel-workflow", "coordinate": "gaode", "callnative": "1"}
        origin_xy = dest_xy = ""
        if has_o:
            glat, glon = normalize_to_gcj02(float(origin_lat), float(origin_lon), coord_system)
            origin_xy = f"{glon:.6f},{glat:.6f}"
        if has_d:
            glat, glon = normalize_to_gcj02(float(dest_lat), float(dest_lon), coord_system)
            dest_xy = f"{glon:.6f},{glat:.6f}"

        # Shorten labels before URL encoding so multibyte characters and coordinates stay intact.
        def endpoint(xy: str, name: str, limit: int | None) -> str:
            if limit == 0 and xy:
                return xy
            label = str(name if name is not None else "")
            return f"{xy or ','},{label[:16 if limit == 0 else limit]}"

        for limit in (None, 40, 16, 0):
            if has_o or origin_text:
                params["from"] = endpoint(origin_xy, origin_text, limit)
            params["to"] = endpoint(dest_xy, dest_text, limit)
            url = "https://uri.amap.com/navigation?" + urlencode(params)
            if len(url) <= 2048:
                break
        return {"url": url, "label": "Amap Directions" if is_en_lang(lang) else "高德路线导航", "provider": "amap"}

    params = {"api": "1"}
    if has_o:
        olat, olon = normalize_to_wgs84(float(origin_lat), float(origin_lon), coord_system)
        params["origin"] = f"{olat:.6f},{olon:.6f}"
    elif origin_text:
        params["origin"] = origin_text
    if has_d:
        dlat, dlon = normalize_to_wgs84(float(dest_lat), float(dest_lon), coord_system)
        params["destination"] = f"{dlat:.6f},{dlon:.6f}"
    else:
        params["destination"] = dest_text
    if mode in _GOOGLE_TRAVELMODE:
        params["travelmode"] = _GOOGLE_TRAVELMODE[mode]
    url = "https://www.google.com/maps/dir/?" + urlencode(params)
    return {"url": url if len(url) <= 2048 else "", "label": "Google Maps" if is_en_lang(lang) else "Google 导航", "provider": "google"}


def _infer_nav_mode(stop: dict, *, lang: str = "zh") -> tuple[str, str]:
    en = is_en_lang(lang)
    leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
    raw = str(leg.get("mode") or stop.get("mode") or "").strip().lower()
    if any(k in raw for k in ("步", "walk")):
        return "walk", ("Walk" if en else "步行")
    if any(k in raw for k in ("车", "taxi", "car", "驾", "打车")):
        return "car", ("Drive" if en else "驾车")
    if any(k in raw for k in ("骑", "bike")):
        return "bike", ("Bike" if en else "骑行")
    if any(k in raw for k in ("飞", "航", "flight")):
        return "flight", ("Flight" if en else "航班")
    return "transit", ("Transit" if en else "公共交通")


def _short_stop_title(name: str, limit: int = 12, *, lang: str = "zh") -> str:
    import re
    s = re.sub(r"[⚠️🚨🔥🎮🛍️✈️🏨]|（[^）]*）|\([^)]*\)|【[^】]*】", "", str(name or "")).strip()
    for sep in (" → ", "→", " & ", " / ", " · "):
        if sep in s and len(s.split(sep)[0].strip()) >= 3:
            s = s.split(sep)[0].strip()
            break
    fallback = "Next Stop" if is_en_lang(lang) else "下一站"
    return (s[: limit - 1] + "…") if len(s) > limit else (s or fallback)


def stop_to_next_nav(
    stops: list[dict],
    idx: int,
    *,
    city: str = "",
    region: str = "",
    nav_provider: str = "",
    lang: str = "zh",
) -> dict[str, str] | None:
    """Resolve one-tap point-to-point directions from stops[idx] to its next stop."""
    if idx < 0 or idx >= len(stops):
        return None
    cur = stops[idx]
    target_idx: int | None = None
    if cur.get("optional") and cur.get("rejoin") is not None:
        rj = cur.get("rejoin")
        if isinstance(rj, int) and 1 <= rj <= len(stops):
            target_idx = rj - 1
        elif isinstance(rj, str):
            for j, st in enumerate(stops):
                if st.get("stop_id") == rj or st.get("name") == rj:
                    target_idx = j
                    break
    if target_idx is None:
        for j in range(idx + 1, len(stops)):
            if not stops[j].get("optional"):
                target_idx = j
                break
    if target_idx is None or target_idx == idx:
        return None

    nxt = stops[target_idx]
    mode_key, mode_label = _infer_nav_mode(cur, lang=lang)
    if mode_key == "flight":
        return None
    nav = directions_url(
        origin_text=str(cur.get("local") or cur.get("name") or ""),
        dest_text=str(nxt.get("local") or nxt.get("name") or ""),
        mode=mode_key,
        origin_lat=cur.get("lat"),
        origin_lon=cur.get("lon"),
        dest_lat=nxt.get("lat"),
        dest_lon=nxt.get("lon"),
        city=city,
        region=region,
        nav_provider=nav_provider or str(nxt.get("nav_provider") or cur.get("nav_provider") or ""),
        lang=lang,
    )
    if not nav.get("url"):
        return None
    apple_dirflg = {"walk": "w", "car": "d", "bike": "w"}.get(mode_key, "r")
    apple_url = ""
    if cur.get("lat") is not None and cur.get("lon") is not None and nxt.get("lat") is not None and nxt.get("lon") is not None:
        olat, olon = normalize_to_wgs84(float(cur["lat"]), float(cur["lon"]))
        dlat, dlon = normalize_to_wgs84(float(nxt["lat"]), float(nxt["lon"]))
        apple_url = f"https://maps.apple.com/?saddr={olat:.6f},{olon:.6f}&daddr={dlat:.6f},{dlon:.6f}&dirflg={apple_dirflg}"
    en = is_en_lang(lang)
    if en:
        lbl = (
            "Amap to Next Stop" if nav["provider"] == "amap"
            else ("Apple Maps to Next Stop" if nav["provider"] == "apple" else "Google Maps to Next Stop")
        )
    else:
        lbl = (
            "高德导航到下一站" if nav["provider"] == "amap"
            else ("Apple 导航到下一站" if nav["provider"] == "apple" else "Google 导航到下一站")
        )
    return {
        "url": nav["url"],
        "apple_url": apple_url,
        "provider": nav["provider"],
        "label": lbl,
        "mode_label": mode_label,
        "next_num": str(target_idx + 1).zfill(2),
        "next_name": _short_stop_title(str(nxt.get("name") or ""), lang=lang),
    }
