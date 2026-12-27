"""Mechanical QA validator: ERROR blocks finalization; WARN flags human checks cleanly."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import difflib
import json
import math
from pathlib import Path
import re
from statistics import median
from typing import Any

from atlas_data import normalize_mode
from geo_nav import haversine_km
from route_legs import effective_day_legs
import schema_model
from schema_model import day_weekday_index, parse_day_date
from stop_policy import is_cancelled_status, is_optional_stop, stop_booking_refs
from time_calc import (
    compute_leg_deadline,
    evaluate_flight,
    is_tbd_date,
    parse_booking_deadline,
    parse_hhmm,
    parse_iso_date,
    parse_local_datetime,
    parse_timezone,
    resolve_booking_deadline_raw,
    resolve_stop_window,
)

_WEEKDAY_ALIASES = {
    "mon": 0, "monday": 0, "周一": 0, "星期一": 0, "1": 0,
    "tue": 1, "tuesday": 1, "周二": 1, "星期二": 1, "2": 1,
    "wed": 2, "wednesday": 2, "周三": 2, "星期三": 2, "3": 2,
    "thu": 3, "thursday": 3, "周四": 3, "星期四": 3, "4": 3,
    "fri": 4, "friday": 4, "周五": 4, "星期五": 4, "5": 4,
    "sat": 5, "saturday": 5, "周六": 5, "星期六": 5, "6": 5,
    "sun": 6, "sunday": 6, "周日": 6, "周天": 6, "星期日": 6, "星期天": 6, "7": 6, "0": 6,
}


@dataclass
class Issue:
    severity: str  # "ERROR" | "WARN"
    code: str
    location: str
    message: str


@dataclass
class ValidationReport:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def add_error(self, code: str, location: str, message: str) -> None:
        self.errors.append(Issue("ERROR", code, location, message))

    def add_warn(self, code: str, location: str, message: str) -> None:
        self.warnings.append(Issue("WARN", code, location, message))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "stats": self.stats,
            "errors": [vars(i) for i in self.errors],
            "warnings": [vars(i) for i in self.warnings],
        }


def _parse_hhmm(value: Any) -> tuple[int, int] | None:
    return parse_hhmm(value)


def _is_optional_stop(stop: dict[str, Any]) -> bool:
    return is_optional_stop(stop)


def _turn_angle_deg(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float | None:
    # Convert lat/lon offsets to local planar km
    mid_lat = math.radians((a[0] + b[0] + c[0]) / 3.0)
    kx = 111.32 * math.cos(mid_lat)
    ky = 111.32
    v1x, v1y = (b[1] - a[1]) * kx, (b[0] - a[0]) * ky
    v2x, v2y = (c[1] - b[1]) * kx, (c[0] - b[0]) * ky
    n1, n2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
    if n1 < 0.4 or n2 < 0.4:
        return None
    cos_t = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_t))


_VALID_LANGS = frozenset({"zh", "en", "zh-cn", "zh-hans", "en-us", "en-gb"})
_VALID_OUTPUT_LAYOUTS = frozenset({"zh", "portable"})
_VALID_NAV_PROVIDERS = frozenset({"amap", "google", "apple"})
_VALID_ART_TIERS = frozenset({"fast", "curated", "deluxe"})
_KNOWN_TOP_KEYS = frozenset({
    "schema_version", "trip_id", "legacy_trip_ids", "legacy_key_map", "data_revision",
    "title", "subtitle", "lang", "output_layout", "revision", "destination", "region",
    "home_zone", "emergency", "selected_option", "active_option_id",
    "nav_provider", "theme", "theme_override", "art_tier", "travelers", "recommendation", "pace_note",
    "budget", "options", "hotels", "stays", "bookings", "flights", "days", "shopping",
    "shopping_meta", "checklist", "packing", "assumptions", "sources", "tax_fx_rules",
    "destination_brief", "transit_passes", "art", "overview_basemap", "notes", "meta",
})


def _validate_top_level_enums_and_typos(trip: dict[str, Any], report: ValidationReport) -> None:
    lang_raw = trip.get("lang")
    if lang_raw is not None and str(lang_raw).strip() != "":
        if not isinstance(lang_raw, str) or lang_raw.strip().lower() not in _VALID_LANGS:
            report.add_warn(
                "INVALID_LANG",
                "trip.lang",
                f"不支持的界面语言 lang={lang_raw!r}，仅支持 'zh' 或 'en'。",
            )
    layout_raw = trip.get("output_layout")
    if layout_raw is not None and str(layout_raw).strip() != "":
        if not isinstance(layout_raw, str) or layout_raw.strip().lower() not in _VALID_OUTPUT_LAYOUTS:
            report.add_warn(
                "INVALID_OUTPUT_LAYOUT",
                "trip.output_layout",
                f"不支持的输出布局 output_layout={layout_raw!r}，仅支持 'zh' 或 'portable'。",
            )
    nav_raw = trip.get("nav_provider")
    if nav_raw is not None and str(nav_raw).strip() != "":
        if not isinstance(nav_raw, str) or nav_raw.strip().lower() not in _VALID_NAV_PROVIDERS:
            report.add_warn(
                "INVALID_NAV_PROVIDER",
                "trip.nav_provider",
                f"不支持的导航服务 nav_provider={nav_raw!r}，仅支持 'amap'、'google' 或 'apple'。",
            )
    theme_raw = trip.get("theme")
    has_theme = theme_raw is not None and str(theme_raw).strip() != ""
    has_local_palettes = (schema_model.PROJECT_ROOT / schema_model.LOCAL_PALETTES_FILENAME).is_file()
    if has_theme or has_local_palettes:
        local_pal_warns: list[str] = []
        themes = schema_model.load_palettes(warnings=local_pal_warns)["palettes"]
        for pw in local_pal_warns:
            report.add_warn("INVALID_LOCAL_PALETTES", "workspace.theme-palettes.local.json", pw)
        if has_theme:
            if not isinstance(theme_raw, str) or theme_raw.strip().casefold() not in {key.casefold() for key in themes}:
                report.add_warn(
                    "INVALID_THEME",
                    "trip.theme",
                    f"未识别的主题 theme={theme_raw!r}，将自动选择配色。可用主题：{', '.join(sorted(themes))}。",
                )
    if "theme_override" in trip and trip.get("theme_override") is not None:
        ov_warns: list[str] = []
        schema_model.sanitize_theme_override(trip.get("theme_override"), warnings=ov_warns)
        for ow in ov_warns:
            report.add_warn("INVALID_THEME_OVERRIDE", "trip.theme_override", ow)
    tier_raw = trip.get("art_tier")
    if tier_raw is not None and str(tier_raw).strip() != "":
        if not isinstance(tier_raw, str) or tier_raw.strip() not in _VALID_ART_TIERS:
            report.add_warn(
                "INVALID_ART_TIER",
                "trip.art_tier",
                f"不支持的配图档位 art_tier={tier_raw!r}，允许值：fast / curated / deluxe。",
            )
    for k in trip.keys():
        ks = str(k)
        if ks.startswith("_") or ks in _KNOWN_TOP_KEYS:
            continue
        # Normalize camelCase -> snake_case when checking close typo matches
        norm_k = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", ks).lower()
        matches = difflib.get_close_matches(norm_k, sorted(_KNOWN_TOP_KEYS), n=1, cutoff=0.72)
        if matches:
            report.add_warn(
                "UNKNOWN_TOP_LEVEL_KEY",
                f"trip.{ks}",
                f"未知顶层字段 '{ks}'，是否想填写 '{matches[0]}'？",
            )


def _validate_strict_json_schema(trip: dict[str, Any], report: ValidationReport) -> None:
    try:
        import jsonschema  # type: ignore[import-not-found]
    except ImportError:
        report.add_error(
            "STRICT_SCHEMA_UNAVAILABLE",
            "root",
            "启用了 --strict-schema，但当前环境未安装 jsonschema（请执行 `uv sync` 安装 dev 依赖）。",
        )
        return
    here = Path(__file__).resolve()
    candidates = (
        here.parent.parent / "templates" / "trip.schema.json",
        here.parents[4] / "templates" / "trip.schema.json" if len(here.parents) > 4 else here.parent / "trip.schema.json",
    )
    schema_path = next((p for p in candidates if p.is_file()), None)
    if schema_path is None:
        report.add_error("SCHEMA_FILE_MISSING", "root", "找不到 templates/trip.schema.json。")
        return
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    clean = {k: v for k, v in trip.items() if not str(k).startswith("_")}
    validator = jsonschema.Draft202012Validator(schema)
    for err in sorted(validator.iter_errors(clean), key=lambda e: list(e.path)):
        loc = ".".join(str(p) for p in err.path) or "root"
        report.add_error("SCHEMA_VIOLATION", loc, f"JSON Schema 校验失败：{err.message}")


def validate_trip(
    trip: dict[str, Any],
    *,
    trip_dir: Path | None = None,
    as_of: date | None = None,
    strict_schema: bool = False,
) -> ValidationReport:
    report = ValidationReport(stats={"days": 0, "total_stops": 0, "mapped_stops": 0, "sources": 0})
    if not isinstance(trip, dict):
        report.add_error("INVALID_ROOT", "root", "行程数据顶层必须是 JSON 对象。")
        return report

    _validate_top_level_enums_and_typos(trip, report)
    if strict_schema:
        _validate_strict_json_schema(trip, report)

    if not str(trip.get("title") or "").strip():
        report.add_error("MISSING_TITLE", "trip.title", "缺少行程标题 title。")
    if not str(trip.get("revision") or "").strip():
        report.add_error("MISSING_REVISION", "trip.revision", "缺少版本号 revision。")

    home_zone = trip.get("home_zone")
    if home_zone not in (None, ""):
        if not isinstance(home_zone, str) or parse_timezone(home_zone, allow_iata=True, allow_offset=True) is None:
            report.add_error("INVALID_TIMEZONE", "trip.home_zone", f"无效的出发地时区：{home_zone!r}。")

    days = trip.get("days")
    if not isinstance(days, list) or not days:
        report.add_error("EMPTY_DAYS", "trip.days", "days 至少需要包含一天行程。")
        return report

    total_stops = 0
    mapped_stops = 0
    prev_date = None
    seen_day_ids: set[str] = set()

    for d_idx, day in enumerate(trip.get("days") or [], 1):
        d_loc = f"days[{d_idx}]"
        if not isinstance(day, dict):
            report.add_error("INVALID_DAY", d_loc, "每日节点必须是对象。")
            continue
        did = str(day.get("day_id") or "").strip()
        if did:
            if did in seen_day_ids:
                report.add_error("DUPLICATE_DAY_ID", f"{d_loc}.day_id", f"重复的 day_id：{did}。")
            seen_day_ids.add(did)
        raw_city = day.get("city")
        if isinstance(raw_city, (int, float)) and not isinstance(raw_city, bool):
            report.add_warn("INVALID_CITY", f"{d_loc}.city", f"城市名 city={raw_city!r} 将按文本处理，建议使用字符串。")
        elif not isinstance(raw_city, str) or not raw_city.strip():
            if raw_city is not None and not isinstance(raw_city, str):
                report.add_error("INVALID_CITY", f"{d_loc}.city", f"城市名 city 必须是字符串（当前：{type(raw_city).__name__}）。")
            else:
                report.add_error("MISSING_CITY", f"{d_loc}.city", "缺少城市名 city。")

        day_zone = day.get("zone")
        if day_zone not in (None, ""):
            if not isinstance(day_zone, str) or parse_timezone(day_zone, allow_iata=True, allow_offset=True) is None:
                report.add_error("INVALID_TIMEZONE", f"{d_loc}.zone", f"无效的每日时区：{day_zone!r}。")

        parsed = parse_day_date(day.get("date"))
        if parsed and prev_date and parsed < prev_date and not day.get("zone_note"):
            report.add_error("DATE_ORDER", f"{d_loc}.date", f"日期倒序（{parsed} < {prev_date}），如跨日期变更线请填写 zone_note。")
        if parsed:
            prev_date = parsed
        elif day.get("is_tbd_date"):
            report.add_warn("TBD_DATE", f"{d_loc}.date", "日期待定（TBD），已跳过星期闭馆日与放票倒计时自动校验。")

        stops = day.get("stops")
        if not isinstance(stops, list) or not stops:
            report.add_error("EMPTY_STOPS", f"{d_loc}.stops", "每天至少需要 1 个停靠点（休息日可填自由活动节点）。")
            continue

        seen_ids: set[str] = set()
        stop_id_to_idx: dict[str, int] = {}
        weekday = day_weekday_index(day)
        main_coords: list[tuple[int, str, float, float, dict[str, Any]]] = []
        prev_end_min: int | None = None
        prev_end_utc: datetime | None = None

        for s_idx, stop in enumerate(stops, 1):
            total_stops += 1
            s_loc = f"{d_loc}.stops[{s_idx}]"
            if not isinstance(stop, dict):
                report.add_error("MISSING_STOP_NAME", s_loc, "站点缺少 name。")
                continue
            raw_stop_name = stop.get("name")
            if isinstance(raw_stop_name, (int, float)) and not isinstance(raw_stop_name, bool):
                report.add_warn("INVALID_STOP_NAME", f"{s_loc}.name", f"站点名称 name={raw_stop_name!r} 将按文本处理，建议使用字符串。")
            elif not isinstance(raw_stop_name, str) or not raw_stop_name.strip():
                if raw_stop_name is not None and not isinstance(raw_stop_name, str):
                    report.add_error("INVALID_STOP_NAME", f"{s_loc}.name", f"站点名称 name 必须是字符串（当前：{type(raw_stop_name).__name__}）。")
                else:
                    report.add_error("MISSING_STOP_NAME", s_loc, "站点缺少 name。")
                continue
            stop_zone = stop.get("zone")
            if stop_zone not in (None, ""):
                if not isinstance(stop_zone, str) or parse_timezone(stop_zone, allow_iata=True, allow_offset=True) is None:
                    report.add_error("INVALID_TIMEZONE", f"{s_loc}.zone", f"站点「{stop['name']}」的时区无效：{stop_zone!r}。")
            stop_nav = stop.get("nav_provider")
            if stop_nav is not None and str(stop_nav).strip() != "":
                if not isinstance(stop_nav, str) or stop_nav.strip().lower() not in _VALID_NAV_PROVIDERS:
                    report.add_warn(
                        "INVALID_NAV_PROVIDER",
                        f"{s_loc}.nav_provider",
                        f"不支持的站点导航服务 nav_provider={stop_nav!r}，仅支持 'amap'、'google' 或 'apple'。",
                    )
            sid = str(stop.get("stop_id") or "")
            if sid:
                if sid in seen_ids:
                    report.add_error("DUPLICATE_STOP_ID", s_loc, f"重复的 stop_id：{sid}。")
                seen_ids.add(sid)
                stop_id_to_idx[sid] = s_idx

            lat, lon = stop.get("lat"), stop.get("lon")
            has_lat = lat is not None and lat != ""
            has_lon = lon is not None and lon != ""
            if has_lat != has_lon:
                report.add_error("UNPAIRED_COORDS", s_loc, f"站点「{stop['name']}」必须同时填写 lat 与 lon，或同时留空。")
            elif has_lat and has_lon:
                if isinstance(lat, bool) or isinstance(lon, bool) or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
                    report.add_error("INVALID_COORDS", s_loc, f"站点「{stop['name']}」经纬度必须是数值。")
                elif abs(lat) > 90 or abs(lon) > 180 or not (math.isfinite(lat) and math.isfinite(lon)):
                    if abs(lat) > 90 and abs(lat) <= 180 and abs(lon) <= 90:
                        report.add_error("SWAPPED_COORDS", s_loc, f"站点「{stop['name']}」疑似经纬度写反（lat={lat}, lon={lon}）。")
                    else:
                        report.add_error("COORDS_OUT_OF_RANGE", s_loc, f"站点「{stop['name']}」经纬度越界（lat={lat}, lon={lon}）。")
                else:
                    mapped_stops += 1
                    if not _is_optional_stop(stop) and not stop.get("inset"):
                        main_coords.append((s_idx, str(raw_stop_name), float(lat), float(lon), stop))

            # Time sanity check on main stops (unified clock + DST + min_dwell_min)
            min_dwell = stop.get("min_dwell_min")
            if min_dwell is not None and (type(min_dwell) is not int or min_dwell < 0):
                report.add_error("INVALID_MIN_DWELL", f"{s_loc}.min_dwell_min", f"站点「{stop['name']}」的 min_dwell_min 必须为非负整数。")

            st_parsed = _parse_hhmm(stop.get("start"))
            en_parsed = _parse_hhmm(stop.get("end"))
            st_res = en_res = None
            st_utc = en_utc = None
            has_dst_or_offset_issue = False
            if parsed is not None:
                win = resolve_stop_window(stop, day)
                st_res, en_res = win["start"], win["end"]
                for field_lbl, res in (("start", win["start"]), ("end", win["end"]), ("hard_end", win["hard_end"])):
                    if res is None:
                        continue
                    if res.status == "dst_gap":
                        report.add_error("DST_SPRING_GAP", f"{s_loc}.{field_lbl}", f"站点「{stop['name']}」{res.message}")
                        has_dst_or_offset_issue = True
                    elif res.status == "invalid_offset":
                        report.add_error("INVALID_UTC_OFFSET", f"{s_loc}.{field_lbl}", f"站点「{stop['name']}」{res.message}")
                        has_dst_or_offset_issue = True
                    elif res.status == "dst_fold_ambiguous":
                        report.add_warn("DST_FOLD_AMBIGUOUS", f"{s_loc}.{field_lbl}", f"站点「{stop['name']}」{res.message}")
                        has_dst_or_offset_issue = True
                if st_res and st_res.ok and st_res.utc_dt is not None:
                    st_utc = st_res.utc_dt
                if en_res and en_res.ok and en_res.utc_dt is not None:
                    en_utc = en_res.utc_dt

            # Compare UTC instants when resolved (safe across DST autumn fold); fall back to HH:MM only when floating/TBD
            if st_utc is not None and en_utc is not None:
                if en_utc < st_utc:
                    report.add_error(
                        "TIME_INVERTED",
                        s_loc,
                        f"站点「{stop['name']}」结束时间（{stop.get('end')}）早于开始时间（{stop.get('start')}）；请核对跨午夜(+1)或夏令时偏移。",
                    )
            elif not has_dst_or_offset_issue and st_parsed and en_parsed and en_parsed[0] < st_parsed[0]:
                report.add_error(
                    "TIME_INVERTED",
                    s_loc,
                    f"站点「{stop['name']}」结束时间（{stop.get('end')}）早于开始时间（{stop.get('start')}）；跨午夜请写 +1。",
                )

            if not _is_optional_stop(stop) and (st_utc is not None or st_parsed):
                if prev_end_utc is not None and st_utc is not None:
                    if st_utc < prev_end_utc - timedelta(minutes=5):
                        report.add_warn(
                            "TIME_OVERLAP",
                            s_loc,
                            f"主线站点「{stop['name']}」开始时刻（{stop.get('start')}）早于上一主线站结束时刻，请核对衔接。",
                        )
                elif not has_dst_or_offset_issue and prev_end_min is not None and st_parsed and st_parsed[0] < prev_end_min - 5:
                    report.add_warn(
                        "TIME_OVERLAP",
                        s_loc,
                        f"主线站点「{stop['name']}」开始时刻（{stop.get('start')}）早于上一主线站结束时刻，请核对衔接。",
                    )
                if en_utc is not None:
                    prev_end_utc = en_utc
                elif st_utc is not None:
                    prev_end_utc = st_utc
                elif not has_dst_or_offset_issue:
                    prev_end_utc = None
                if en_parsed:
                    prev_end_min = en_parsed[0]
                elif st_parsed:
                    prev_end_min = st_parsed[0]

            # Verified closure collision check
            closed_days = stop.get("closed_days") or []
            if weekday is not None and closed_days and not _is_optional_stop(stop):
                closed_nums = {_WEEKDAY_ALIASES.get(str(x).strip().lower()) for x in closed_days}
                if weekday in closed_nums:
                    report.add_error(
                        "CLOSURE_COLLISION",
                        s_loc,
                        f"主线站点「{stop['name']}」在 {day.get('date')}（周{'一二三四五六日'[weekday]}）命中已核实闭馆/休业日！",
                    )

            # Reference integrity for link_from / rejoin
            for ref_key in ("link_from", "rejoin"):
                ref = stop.get(ref_key)
                if ref is not None and ref != "":
                    if not isinstance(ref, int) or not (1 <= ref <= len(stops)) or ref == s_idx:
                        report.add_error("BROKEN_STOP_REF", f"{s_loc}.{ref_key}", f"支线引用 {ref_key}={ref} 无效或自引用。")

            # Unverified / booked evidence check
            status = str(stop.get("status") or "")
            if any(k in status for k in ("待核实", "待确认", "待定", "待官方")):
                report.add_warn("PENDING_VERIFICATION", s_loc, f"站点「{stop['name']}」含待核实项：{status}。")

            # Bilingual signage & concise stop name checks
            s_name = str(raw_stop_name).strip()
            s_short = str(stop.get("short_name") or "").strip()
            s_local = str(stop.get("local") or "").strip()
            has_cjk_name = bool(re.search(r"[\u3400-\u9fff]", s_name))
            max_name_len = 14 if has_cjk_name else 28
            if len(s_name) > max_name_len and not s_short:
                report.add_warn(
                    "OVERLONG_STOP_NAME",
                    f"{s_loc}.name",
                    f"站点名「{s_name[:22]}…」超过 {max_name_len} 字符（当前 {len(s_name)}），建议把 name 精简为地标短名、详情放入 subtitle，或补充 short_name，避免地图与标签截断。",
                )
            if not s_local or s_local == s_name:
                report.add_warn(
                    "MISSING_BILINGUAL_LOCAL",
                    f"{s_loc}.local",
                    f"站点「{s_name}」缺少当地语言/英文对照名 local，请补充中文+当地语（或英文）用于当地对照。",
                )

        # Bilingual signage, ID uniqueness (explicit + derived), & anchor checks on per-day dining recommendations
        day_id_for_meals = did or f"d{d_idx}"
        seen_eff_meal_ids: dict[str, tuple[int, bool]] = {}
        for m_idx, meal in enumerate(day.get("meals") or [], 1):
            if not isinstance(meal, dict):
                continue
            mid = str(meal.get("meal_id") or "").strip()
            if mid and mid in seen_ids:
                report.add_warn(
                    "ENTITY_ID_COLLISION",
                    f"{d_loc}.meals[{m_idx}].meal_id",
                    f"餐次 meal_id={mid} 与当日站点 stop_id 同名，建议区分命名（手册已按 day_id + 类型 + ID 隔离）。",
                )
            eff_mid = str(meal.get("meal_id") or meal.get("id") or f"{day_id_for_meals}-m{m_idx:02d}").strip()
            is_explicit_mid = bool(str(meal.get("meal_id") or meal.get("id") or "").strip())
            if eff_mid in seen_eff_meal_ids:
                prev_m_idx, prev_explicit = seen_eff_meal_ids[eff_mid]
                collide_note = "（显式 ID 与缺省自动派生 ID 冲突）" if is_explicit_mid != prev_explicit else ""
                report.add_error(
                    "DUPLICATE_MEAL_ID",
                    f"{d_loc}.meals[{m_idx}].meal_id",
                    f"同一天内重复的 meal_id：{eff_mid}（与 meals[{prev_m_idx}] 冲突）{collide_note}。",
                )
            else:
                seen_eff_meal_ids[eff_mid] = (m_idx, is_explicit_mid)
            for anchor_key in ("before_stop", "after_stop"):
                anchor_id = str(meal.get(anchor_key) or "").strip()
                if anchor_id and seen_ids and anchor_id not in seen_ids:
                    report.add_warn(
                        "BROKEN_MEAL_ANCHOR",
                        f"{d_loc}.meals[{m_idx}].{anchor_key}",
                        f"餐次锚点 {anchor_key}={anchor_id} 未命中当日任何 stop_id，将退回按时间段插入。",
                    )
            valid_picks: list[tuple[int, dict[str, Any]]] = []
            for p_idx, pk in enumerate(meal.get("picks") or [], 1):
                if isinstance(pk, dict) and str(pk.get("name") or "").strip():
                    valid_picks.append((p_idx, pk))
            if len(valid_picks) < 2:
                m_title = str(meal.get("meal") or eff_mid).strip()
                report.add_warn(
                    "INSUFFICIENT_MEAL_PICKS",
                    f"{d_loc}.meals[{m_idx}].picks",
                    f"餐次「{m_title}」仅有 {len(valid_picks)} 家候选餐厅，正式行程建议每餐配 2–4 家顺路高口碑候选。",
                )
            seen_cand_ids: dict[str, tuple[int, bool]] = {}
            for v_idx, (p_idx, pk) in enumerate(valid_picks, 1):
                explicit_cid = str(pk.get("cand_id") or pk.get("id") or "").strip()
                eff_cid = explicit_cid or f"{eff_mid}-c{v_idx:02d}"
                if eff_cid in seen_cand_ids:
                    prev_p_idx, prev_explicit = seen_cand_ids[eff_cid]
                    collide_note = "（显式 ID 与缺省自动派生 ID 冲突）" if bool(explicit_cid) != prev_explicit else ""
                    report.add_error(
                        "DUPLICATE_CAND_ID",
                        f"{d_loc}.meals[{m_idx}].picks[{p_idx}].cand_id",
                        f"同一餐次内重复的 cand_id：{eff_cid}（与 picks[{prev_p_idx}] 冲突）{collide_note}。",
                    )
                else:
                    seen_cand_ids[eff_cid] = (p_idx, bool(explicit_cid))
                p_name = str(pk.get("name") or "").strip()
                p_local = str(pk.get("local") or "").strip()
                if not p_local or p_local == p_name:
                    report.add_warn(
                        "MISSING_BILINGUAL_LOCAL",
                        f"{d_loc}.meals[{m_idx}].picks[{p_idx}].local",
                        f"餐厅「{p_name}」缺少当地语言/英文对照名 local，请补充用于当地店招核对。",
                    )

        # Route legs reference validation (day-level + atlas_pages) & unified-clock deadline check on effective_day_legs
        seen_pairs: set[tuple[int, int]] = set()
        for l_idx, leg in enumerate(day.get("route_legs") or [], 1):
            l_loc = f"{d_loc}.route_legs[{l_idx}]"
            if not isinstance(leg, dict):
                report.add_error("INVALID_LEG", l_loc, "route_legs 项必须是对象。")
                continue

            # Explicit disagreement between from_stop_id/to_stop_id and 1-based from/to -> ERROR
            ref_conflict = False
            for dis in leg.get("_ref_disagreements") or []:
                report.add_error(
                    "LEG_REF_CONFLICT",
                    l_loc,
                    f"route_legs 的 {dis[0]}={dis[1]} 与 {dis[2]}={dis[3]} 指向冲突。",
                )
                ref_conflict = True
            for id_key, idx_key in (("from_stop_id", "from"), ("to_stop_id", "to")):
                sid_val = str(leg.get(id_key) or "").strip()
                if not sid_val:
                    continue
                if sid_val not in stop_id_to_idx:
                    report.add_error("BROKEN_LEG_REF", l_loc, f"route_legs 的 {id_key}={sid_val} 未命中当日任何站点。")
                    ref_conflict = True
                else:
                    idx_val = leg.get(idx_key)
                    if type(idx_val) is int and idx_val != stop_id_to_idx[sid_val]:
                        report.add_error(
                            "LEG_REF_CONFLICT",
                            l_loc,
                            f"route_legs 的 {id_key}={sid_val}（第 {stop_id_to_idx[sid_val]} 站）与 {idx_key}={idx_val} 不一致。",
                        )
                        ref_conflict = True
            if ref_conflict:
                continue

            fr, to = leg.get("from"), leg.get("to")
            if type(fr) is not int or type(to) is not int or not (1 <= fr <= len(stops)) or not (1 <= to <= len(stops)) or fr == to:
                report.add_error("BROKEN_LEG_REF", l_loc, f"route_legs 的起终点引用无效：from={fr}, to={to}。")
                continue
            if (fr, to) in seen_pairs:
                report.add_error("DUPLICATE_LEG", l_loc, f"重复定义了路段 {fr}→{to}。")
            seen_pairs.add((fr, to))

        # Validate page-level atlas_pages[].route_legs reference integrity (incl. page-local index vs stop_id conflict)
        stop_name_to_sids: dict[str, list[str]] = {}
        for s_item in stops:
            if isinstance(s_item, dict):
                sn = str(s_item.get("name") or "").strip()
                ss = str(s_item.get("stop_id") or "").strip()
                if sn and ss:
                    stop_name_to_sids.setdefault(sn, []).append(ss)

        for p_idx, page in enumerate(day.get("atlas_pages") or [], 1):
            if not isinstance(page, dict) or not isinstance(page.get("route_legs"), list):
                continue
            p_pts = [pt for pt in (page.get("points") or []) if isinstance(pt, dict)]
            p_pt_sids: list[str] = []
            for pt in p_pts:
                psid = str(pt.get("stop_id") or pt.get("id") or "").strip()
                if not psid:
                    g_idx = pt.get("stop_index")
                    if type(g_idx) is int and 1 <= g_idx <= len(stops) and isinstance(stops[g_idx - 1], dict):
                        psid = str(stops[g_idx - 1].get("stop_id") or "").strip()
                    else:
                        pname = str(pt.get("name") or "").strip()
                        cands = stop_name_to_sids.get(pname) or []
                        if len(cands) == 1:
                            psid = cands[0]
                p_pt_sids.append(psid)
            p_pt_sid_set = {s for s in p_pt_sids if s}
            seen_p_pairs: set[tuple[int, int]] = set()
            for pl_idx, pleg in enumerate(page.get("route_legs") or [], 1):
                pl_loc = f"{d_loc}.atlas_pages[{p_idx}].route_legs[{pl_idx}]"
                if not isinstance(pleg, dict):
                    report.add_error("INVALID_LEG", pl_loc, "atlas_pages.route_legs 项必须是对象。")
                    continue
                p_conflict = False
                for dis in pleg.get("_ref_disagreements") or []:
                    report.add_error(
                        "LEG_REF_CONFLICT",
                        pl_loc,
                        f"atlas_pages.route_legs 的 {dis[0]}={dis[1]} 与 {dis[2]}={dis[3]} 指向冲突。",
                    )
                    p_conflict = True
                pfr, pto = pleg.get("from"), pleg.get("to")
                if type(pfr) is not int or type(pto) is not int or not (1 <= pfr <= len(p_pts)) or not (1 <= pto <= len(p_pts)) or pfr == pto:
                    report.add_error("BROKEN_LEG_REF", pl_loc, f"atlas_pages.route_legs 的起终点引用无效：from={pfr}, to={pto}。")
                    continue
                for id_key, idx_key, idx_val in (("from_stop_id", "from", pfr), ("to_stop_id", "to", pto)):
                    sid_val = str(pleg.get(id_key) or "").strip()
                    if not sid_val:
                        continue
                    if sid_val not in stop_id_to_idx and sid_val not in p_pt_sid_set:
                        report.add_error("BROKEN_LEG_REF", pl_loc, f"atlas_pages.route_legs 的 {id_key}={sid_val} 未命中当日任何站点。")
                        p_conflict = True
                        continue
                    pt_sid = p_pt_sids[idx_val - 1]
                    if pt_sid and pt_sid != sid_val:
                        report.add_error(
                            "LEG_REF_CONFLICT",
                            pl_loc,
                            f"atlas_pages.route_legs 的 {id_key}={sid_val} 与页内序号 {idx_key}={idx_val}（对应 {pt_sid}）指向冲突。",
                        )
                        p_conflict = True
                if p_conflict:
                    continue
                if (pfr, pto) in seen_p_pairs:
                    report.add_error("DUPLICATE_LEG", pl_loc, f"atlas_pages 重复定义了路段 {pfr}→{pto}。")
                seen_p_pairs.add((pfr, pto))

        # Unified UTC/IANA clock check on effective_day_legs (day-level merged with atlas_pages overrides)
        for eff_idx, leg in enumerate(effective_day_legs(day), 1):
            if not any(key in leg for key in ("arrive_by", "anchor_label", "anchor_kind")):
                continue
            if leg.get("_ref_disagreements"):
                continue
            l_loc = f"{d_loc}.{leg.get('_source_loc') or f'route_legs[{eff_idx}]'}"
            fr, to = leg.get("from"), leg.get("to")
            if leg.get("_page_only"):
                origin_stop = leg.get("_origin_point")
                dest_stop = leg.get("_dest_point")
                if not isinstance(origin_stop, dict) or not isinstance(dest_stop, dict):
                    continue
            else:
                if type(fr) is not int or type(to) is not int or not (1 <= fr <= len(stops)) or not (1 <= to <= len(stops)) or fr == to:
                    continue
                origin_stop = stops[fr - 1]
                dest_stop = stops[to - 1]
                if isinstance(leg.get("_origin_point"), dict):
                    origin_stop = {**origin_stop, **leg["_origin_point"]}
                if isinstance(leg.get("_dest_point"), dict):
                    dest_stop = {**dest_stop, **leg["_dest_point"]}
            legacy_leg = origin_stop.get("leg") if isinstance(origin_stop.get("leg"), dict) else {}
            mode = normalize_mode(leg.get("mode") or origin_stop.get("mode") or legacy_leg.get("mode"))
            city_a = str(origin_stop.get("city") or day.get("city") or "")
            city_b = str(dest_stop.get("city") or day.get("city") or "")
            dl = compute_leg_deadline(leg, day, (city_a, city_b), (origin_stop, dest_stop), mode)
            if dl and not dl.get("is_tbd_date"):
                err_code = dl.get("error_code") or ""
                if err_code == "DST_SPRING_GAP":
                    report.add_error("DST_SPRING_GAP", l_loc, f"路段 {fr}→{to} 到达时刻处于夏令时春跳空档（不存在时刻）：{leg.get('arrive_by')}。")
                elif err_code == "INVALID_UTC_OFFSET":
                    report.add_error("INVALID_UTC_OFFSET", l_loc, f"路段 {fr}→{to} 显式 UTC 偏移与目标时区不匹配。")
                elif err_code == "DST_FOLD_AMBIGUOUS":
                    report.add_warn("DST_FOLD_AMBIGUOUS", l_loc, f"路段 {fr}→{to} 到达时刻位于夏令时秋叠重复区间，请补充显式 UTC 偏移消歧。")
                elif dl.get("status") == "calculated":
                    conflict = dl.get("conflict")
                    msg = dl.get("conflict_message") or ""
                    if conflict == "hard":
                        report.add_error("HARD_DEADLINE_CONFLICT", l_loc, msg)
                    elif conflict == "soft":
                        report.add_warn("SOFT_DEADLINE_CONFLICT", l_loc, msg)
                    elif conflict == "compress_planned":
                        report.add_warn("DEADLINE_COMPRESSES_STOP", l_loc, msg)

        # Geographic outlier & sharp backtrack warnings (human check only; never auto-reorder)
        if len(main_coords) >= 3:
            med_lat = median(c[2] for c in main_coords)
            med_lon = median(c[3] for c in main_coords)
            for s_idx, name, lat, lon, stop in main_coords:
                dist = haversine_km(lat, lon, med_lat, med_lon)
                leg_mode = str((stop.get("leg") or {}).get("mode") or "")
                is_transfer = any(k in (name + leg_mode).lower() for k in ("机场", "airport", "flight", "航班", "高铁", "新干线", "shinkansen"))
                if dist > 80.0 and not is_transfer:
                    report.add_warn(
                        "GEO_OUTLIER",
                        f"{d_loc}.stops[{s_idx}]",
                        f"站点「{name}」距当日主集群中位数约 {dist:.1f} km，请复核坐标是否查错城市或跨城未标注。",
                    )
            for i in range(1, len(main_coords) - 1):
                a = (main_coords[i - 1][2], main_coords[i - 1][3])
                b = (main_coords[i][2], main_coords[i][3])
                c = (main_coords[i + 1][2], main_coords[i + 1][3])
                d1 = haversine_km(a[0], a[1], b[0], b[1])
                d2 = haversine_km(b[0], b[1], c[0], c[1])
                angle = _turn_angle_deg(a, b, c)
                if angle is not None and angle > 148.0 and min(d1, d2) >= 1.2:
                    report.add_warn(
                        "SHARP_BACKTRACK",
                        f"{d_loc}.stops[{main_coords[i][0]}]",
                        f"路线在「{main_coords[i][1]}」处出现约 {angle:.0f}° 锐角折返（前后段 {d1:.1f}km / {d2:.1f}km），请确认是否必要（如单门进出/换乘枢纽）或可优化顺路度。",
                    )

    # Validate stays[] & bookings[] referential integrity
    stays_by_id: dict[str, dict[str, Any]] = {}
    for idx, stay in enumerate(trip.get("stays") or [], 1):
        if not isinstance(stay, dict) or not stay.get("id") or not stay.get("name"):
            report.add_error("INVALID_STAY", f"trip.stays[{idx}]", "stays 每项需要 id 和 name。")
            continue
        if stay["id"] in stays_by_id:
            report.add_error("DUPLICATE_STAY_ID", f"trip.stays[{idx}]", f"重复的 stay id：{stay['id']}。")
        stays_by_id[stay["id"]] = stay

    bookings_by_id: dict[str, dict[str, Any]] = {}
    for idx, bk in enumerate(trip.get("bookings") or [], 1):
        if not isinstance(bk, dict) or not bk.get("id") or not bk.get("name"):
            report.add_error("INVALID_BOOKING", f"trip.bookings[{idx}]", "bookings 每项需要 id 和 name。")
            continue
        if bk["id"] in bookings_by_id:
            report.add_error("DUPLICATE_BOOKING_ID", f"trip.bookings[{idx}]", f"重复的 booking id：{bk['id']}。")
        bookings_by_id[bk["id"]] = bk

    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if isinstance(day, dict):
            if day.get("stay_id") and day["stay_id"] not in stays_by_id:
                report.add_error("BROKEN_STAY_REF", f"days[{d_idx}].stay_id", f"stay_id={day['stay_id']} 未在 stays[] 中定义。")
            for s_idx, stop in enumerate(day.get("stops") or [], 1):
                if isinstance(stop, dict):
                    required_ids = stop_booking_refs({"booking_ids": stop.get("booking_ids")})
                    for bid in stop_booking_refs(stop):
                        if bid not in bookings_by_id:
                            key, issue = ("booking_ids", report.add_error) if bid in required_ids else ("booking_id", report.add_warn)
                            issue("BROKEN_BOOKING_REF", f"days[{d_idx}].stops[{s_idx}].{key}", f"booking_id={bid} 未在 bookings[] 中定义。")

    # Validate optional flights[] (valid IATA / tz / times / DST)
    seen_flight_ids: set[str] = set()
    for f_idx, flt in enumerate(trip.get("flights") or [], 1):
        f_loc = f"trip.flights[{f_idx}]"
        if not isinstance(flt, dict):
            report.add_error("INVALID_FLIGHT", f_loc, "flights 每项必须是对象。")
            continue
        fid = str(flt.get("flight_id") or "").strip()
        if fid:
            if fid in seen_flight_ids:
                report.add_error("DUPLICATE_FLIGHT_ID", f_loc, f"重复的 flight_id：{fid}。")
            seen_flight_ids.add(fid)
        ev = evaluate_flight(flt)
        for code, msg in ev["errors"]:
            report.add_error(code, f_loc, msg)
        for code, msg in ev["warnings"]:
            report.add_warn(code, f_loc, msg)

    # Validate optional assumptions[].valid_until expiry
    ref_today = as_of or date.today()
    for a_idx, assump in enumerate(trip.get("assumptions") or [], 1):
        if not isinstance(assump, dict):
            continue
        vu_raw = str(assump.get("valid_until") or "").strip()
        if not vu_raw or is_tbd_date(vu_raw):
            continue
        m_vu = re.match(r"^(\d{4}-\d{2}-\d{2})", vu_raw)
        vu_date = parse_iso_date(m_vu.group(1)) if m_vu else None
        if vu_date is None:
            report.add_warn(
                "INVALID_ASSUMPTION_VALID_UNTIL",
                f"trip.assumptions[{a_idx}].valid_until",
                f"假设项有效期格式无效：{vu_raw}（需 YYYY-MM-DD）。",
            )
        elif vu_date < ref_today:
            label = str(assump.get("item") or assump.get("title") or f"#{a_idx}").strip()
            report.add_warn(
                "ASSUMPTION_EXPIRED",
                f"trip.assumptions[{a_idx}].valid_until",
                f"假设项「{label}」有效期至 {vu_date.isoformat()} 已过期（当前基准 {ref_today.isoformat()}），出行前请复核。",
            )

    if not trip.get("sources"):
        report.add_warn("NO_SOURCES", "trip.sources", "未记录任何官方核实来源 sources，建议补充营业/交通核实链接与日期。")

    report.stats = {
        "days": len(days),
        "total_stops": total_stops,
        "mapped_stops": mapped_stops,
        "assumptions": len(trip.get("assumptions") or []),
        "sources": len(trip.get("sources") or []),
    }
    # Bilingual signage & local packaging image checks on worth-buying shopping items
    shopping_groups = [g for g in (trip.get("shopping") or []) if isinstance(g, dict)]
    any_shop_image = any(
        str(it.get("image") or it.get("art") or "").strip()
        for grp in shopping_groups
        for it in (grp.get("items") or [])
        if isinstance(it, dict)
    )
    is_formal_shopping_check = len(days) >= 2 or total_stops >= 5 or any_shop_image
    for g_idx, grp in enumerate(trip.get("shopping") or [], 1):
        if not isinstance(grp, dict):
            continue
        for i_idx, it in enumerate(grp.get("items") or [], 1):
            if not isinstance(it, dict) or not str(it.get("name") or "").strip():
                continue
            i_name = str(it.get("name") or "").strip()
            i_local = str(it.get("local") or "").strip()
            if not i_local or i_local == i_name:
                report.add_warn(
                    "MISSING_BILINGUAL_LOCAL",
                    f"shopping[{g_idx}].items[{i_idx}].local",
                    f"购物项「{i_name}」缺少当地语言/英文对照名 local，请补充用于当地门店与柜台核对。",
                )
            img_rel = str(it.get("image") or it.get("art") or "").strip()
            if not img_rel and is_formal_shopping_check:
                report.add_warn(
                    "MISSING_SHOPPING_IMAGE",
                    f"shopping[{g_idx}].items[{i_idx}].image",
                    f"购物项「{i_name}」缺少实拍包装图 image（正式行程建议补充官方包装 WebP 用于现场「指图问店员」）。",
                )
            elif trip_dir is not None and img_rel and not img_rel.startswith("data:"):
                if not (trip_dir / img_rel).is_file():
                    report.add_error(
                        "MISSING_ASSET_FILE",
                        f"shopping[{g_idx}].items[{i_idx}].image",
                        f"购物项「{i_name}」引用的本地图片不存在：{img_rel}。",
                    )

    if trip_dir is not None:
        for d_idx, day in enumerate(trip.get("days") or [], 1):
            if not isinstance(day, dict):
                continue
            for k_art in ("art", "skyline_art"):
                rel = str(day.get(k_art) or "").strip()
                if rel and not rel.startswith("data:") and not (trip_dir / rel).is_file():
                    report.add_error("MISSING_ASSET_FILE", f"days[{d_idx}].{k_art}", f"引用的本地插画不存在：{rel}。")
            for s_idx, stop in enumerate(day.get("stops") or [], 1):
                if isinstance(stop, dict):
                    rel = str(stop.get("art") or "").strip()
                    if rel and not rel.startswith("data:") and not (trip_dir / rel).is_file():
                        report.add_error("MISSING_ASSET_FILE", f"days[{d_idx}].stops[{s_idx}].art", f"站点插画不存在：{rel}。")

    _validate_v5_fields(trip, report, trip_dir=trip_dir)
    return report


# ---------------------------------------------------------------------------
# v5.0 optional fields (all optional; absent => nothing rendered, nothing checked)
# ---------------------------------------------------------------------------

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _is_int(value: Any) -> bool:
    return type(value) is int


def _parse_offset_iso(value: Any) -> datetime | None:
    """Parse an ISO-8601 instant that MUST carry an explicit UTC offset; return None otherwise."""
    text = str(value or "").strip()
    if not text or is_tbd_date(text):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _resolve_leg_endpoint(leg: dict[str, Any], id_key: str, idx_key: str, stops: list[Any], id_to_idx: dict[str, int]) -> int | None:
    sid = str(leg.get(id_key) or "").strip()
    if sid:
        return id_to_idx.get(sid)
    raw = leg.get(idx_key)
    if type(raw) is int:
        return raw if 1 <= raw <= len(stops) else None
    if isinstance(raw, str) and raw.strip():
        return id_to_idx.get(raw.strip())
    return None


def _check_leg_money_and_exit(leg: dict[str, Any], loc: str, report: ValidationReport, trip_dir: Path | None) -> None:
    if "fare_minor" in leg:
        fare = leg.get("fare_minor")
        if not _is_int(fare) or fare < 0:
            report.add_error("INVALID_FARE", f"{loc}.fare_minor", f"fare_minor 必须是非负整数（币种最小单位；0 = 确认免费，缺省 = 未知），当前为 {fare!r}。")
        cur = leg.get("currency")
        if not isinstance(cur, str) or not _CURRENCY_RE.match(cur):
            report.add_error("INVALID_CURRENCY", f"{loc}.currency", "填写 fare_minor 时必须同时给出 3 位大写 ISO-4217 币种 currency（如 JPY），否则无法计算回本线。")
    elif "currency" in leg and not (isinstance(leg.get("currency"), str) and _CURRENCY_RE.match(leg["currency"])):
        report.add_error("INVALID_CURRENCY", f"{loc}.currency", "currency 必须是 3 位大写 ISO-4217 币种（如 JPY）。")
    if "exit_card" in leg:
        card = leg.get("exit_card")
        if not isinstance(card, dict) or not str(card.get("exit_local") or "").strip():
            report.add_error("INVALID_EXIT_CARD", f"{loc}.exit_card", "exit_card 必须是对象且含非空 exit_local（当地文字出口名）。")
            return
        img = str(card.get("image") or "").strip()
        if img and trip_dir is not None and not img.startswith("data:"):
            try:
                from boundary import BoundaryError, assert_trip_asset

                assert_trip_asset(trip_dir, img)
            except BoundaryError as exc:
                report.add_error("MISSING_ASSET_FILE", f"{loc}.exit_card.image", f"出口卡图片无效：{exc}")


def _validate_v5_fields(trip: dict[str, Any], report: ValidationReport, *, trip_dir: Path | None) -> None:
    legs_by_day: dict[str, dict[str, dict[str, Any]]] = {}

    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        d_loc = f"days[{d_idx}]"
        day_id = str(day.get("day_id") or f"d{d_idx}")
        stops = day.get("stops") if isinstance(day.get("stops"), list) else []
        id_to_idx: dict[str, int] = {}
        for s_idx, stop in enumerate(stops, 1):
            if not isinstance(stop, dict):
                continue
            sid = str(stop.get("stop_id") or "").strip()
            if sid:
                id_to_idx.setdefault(sid, s_idx)
            if "queue_service_min" in stop:
                q = stop.get("queue_service_min")
                if not _is_int(q) or q < 0:
                    report.add_error("INVALID_QUEUE_SERVICE_MIN", f"{d_loc}.stops[{s_idx}].queue_service_min", f"queue_service_min 必须是非负整数分钟，当前为 {q!r}。")

        day_legs: dict[str, dict[str, Any]] = {}
        legs_by_day[day_id] = day_legs

        def _register(leg: dict[str, Any], loc: str) -> None:
            lid = str(leg.get("leg_id") or "").strip()
            if not lid:
                return
            if lid in day_legs:
                report.add_error("DUPLICATE_LEG_ID", loc, f"同一天内重复的 leg_id：{lid}。")
            day_legs[lid] = leg

        for l_idx, leg in enumerate(day.get("route_legs") or [], 1):
            if isinstance(leg, dict):
                loc = f"{d_loc}.route_legs[{l_idx}]"
                _register(leg, loc)
                _check_leg_money_and_exit(leg, loc, report, trip_dir)
        for p_idx, page in enumerate(day.get("atlas_pages") or [], 1):
            if isinstance(page, dict):
                for pl_idx, pleg in enumerate(page.get("route_legs") or [], 1):
                    if isinstance(pleg, dict):
                        _check_leg_money_and_exit(pleg, f"{d_loc}.atlas_pages[{p_idx}].route_legs[{pl_idx}]", report, trip_dir)

        bypass = day.get("bypass_legs")
        if bypass is not None and not isinstance(bypass, list):
            report.add_error("INVALID_LEG", f"{d_loc}.bypass_legs", "bypass_legs 必须是数组（结构同 route_legs）。")
            bypass = []
        seen_bypass: set[tuple[int, int]] = set()
        for b_idx, leg in enumerate(bypass or [], 1):
            loc = f"{d_loc}.bypass_legs[{b_idx}]"
            if not isinstance(leg, dict):
                report.add_error("INVALID_LEG", loc, "bypass_legs 项必须是对象。")
                continue
            fr = _resolve_leg_endpoint(leg, "from_stop_id", "from", stops, id_to_idx)
            to = _resolve_leg_endpoint(leg, "to_stop_id", "to", stops, id_to_idx)
            if fr is None or to is None or fr == to:
                report.add_error("BROKEN_BYPASS_REF", loc, f"bypass_legs 的起终点未命中当日站点或首尾相同：from={leg.get('from_stop_id') or leg.get('from')!r}, to={leg.get('to_stop_id') or leg.get('to')!r}。")
                continue
            if (fr, to) in seen_bypass:
                report.add_error("DUPLICATE_LEG", loc, f"bypass_legs 重复定义了桥接 {fr}→{to}。")
            seen_bypass.add((fr, to))
            _register(leg, loc)
            _check_leg_money_and_exit(leg, loc, report, trip_dir)
            if to < fr or to - fr < 2:
                report.add_warn("BYPASS_NOT_SKIPPING", loc, f"桥接路段 {fr}→{to} 没有跨过任何站点（删站桥接应从被删站的前一站直达后一站）。")
            else:
                skipped = [stops[i - 1] for i in range(fr + 1, to) if isinstance(stops[i - 1], dict)]
                must = [str(s.get("name") or s.get("stop_id") or "") for s in skipped if not _is_optional_stop(s)]
                if must:
                    report.add_warn("BYPASS_SKIPS_MUST_STOP", loc, f"桥接路段跨过了非「非必去」站点：{'、'.join(must)}；现场删站只会舍弃非必去站，此桥接可能永远用不上。")

    # Transit passes (top-level, optional)
    passes = trip.get("transit_passes")
    if passes is not None and not isinstance(passes, list):
        report.add_error("INVALID_TRANSIT_PASS", "trip.transit_passes", "transit_passes 必须是数组。")
        passes = []
    seen_pass_ids: set[str] = set()
    for t_idx, tp in enumerate(passes or [], 1):
        loc = f"trip.transit_passes[{t_idx}]"
        if not isinstance(tp, dict):
            report.add_error("INVALID_TRANSIT_PASS", loc, "transit_passes 每项必须是对象。")
            continue
        pid = str(tp.get("pass_id") or "").strip()
        if not pid:
            report.add_error("INVALID_TRANSIT_PASS", f"{loc}.pass_id", "通票缺少 pass_id。")
        elif pid in seen_pass_ids:
            report.add_error("DUPLICATE_PASS_ID", f"{loc}.pass_id", f"重复的通票 pass_id：{pid}。")
        seen_pass_ids.add(pid)
        price = tp.get("price_minor")
        if not _is_int(price) or price < 0:
            report.add_error("INVALID_TRANSIT_PASS", f"{loc}.price_minor", f"通票 price_minor 必须是非负整数（币种最小单位），当前为 {price!r}。")
        cur = tp.get("currency")
        if not isinstance(cur, str) or not _CURRENCY_RE.match(cur):
            report.add_error("INVALID_CURRENCY", f"{loc}.currency", "通票 currency 必须是 3 位大写 ISO-4217 币种（如 JPY）。")
            cur = None
        vf_raw, vu_raw = tp.get("valid_from"), tp.get("valid_until")
        vf, vu = _parse_offset_iso(vf_raw), _parse_offset_iso(vu_raw)
        if (vf_raw and vf is None) or (vu_raw and vu is None):
            report.add_error("INVALID_PASS_WINDOW", loc, "通票 valid_from / valid_until 必须是带时区偏移的 ISO-8601 时刻（如 2027-04-10T08:00:00+09:00）。")
        elif vf is not None and vu is not None and vu <= vf:
            report.add_error("INVALID_PASS_WINDOW", loc, "通票 valid_until 必须晚于 valid_from。")
        elif not vf_raw or not vu_raw:
            report.add_warn("PASS_WINDOW_UNKNOWN", loc, "通票缺少完整有效期（valid_from / valid_until），回本线将按「未知」处理。")
        covered = tp.get("covered_legs")
        if not isinstance(covered, list) or not covered:
            report.add_error("INVALID_TRANSIT_PASS", f"{loc}.covered_legs", "通票必须显式列出 covered_legs（day_id + leg_id），不做任何推断。")
            continue
        unknown_fare = 0
        mismatched = 0
        for c_idx, ref in enumerate(covered, 1):
            c_loc = f"{loc}.covered_legs[{c_idx}]"
            if not isinstance(ref, dict):
                report.add_error("BROKEN_PASS_LEG_REF", c_loc, "covered_legs 项必须是 {day_id, leg_id} 对象。")
                continue
            did, lid = str(ref.get("day_id") or "").strip(), str(ref.get("leg_id") or "").strip()
            leg = (legs_by_day.get(did) or {}).get(lid)
            if leg is None:
                report.add_error("BROKEN_PASS_LEG_REF", c_loc, f"covered_legs 引用 {did}/{lid} 未命中该日 route_legs 或 bypass_legs 的 leg_id。")
                continue
            if not _is_int(leg.get("fare_minor")):
                unknown_fare += 1
            elif cur and leg.get("currency") != cur:
                mismatched += 1
        if unknown_fare:
            report.add_warn("PASS_LEG_FARE_UNKNOWN", loc, f"通票覆盖的 {unknown_fare} 段路段缺少 fare_minor，回本线只会给出区间或「未知」。")
        if mismatched:
            report.add_warn("PASS_CURRENCY_MISMATCH", loc, f"通票覆盖的 {mismatched} 段路段币种与通票不一致，跨币种不断言回本。")

    # Free-form deadline notes are allowed, but cannot trigger an automatic reminder.
    home_zone = str(trip.get("home_zone") or "Asia/Shanghai").strip() or "Asia/Shanghai"
    for b_idx, bk in enumerate(trip.get("bookings") or [], 1):
        if not isinstance(bk, dict) or is_cancelled_status(bk.get("status")):
            continue
        deadline_key, deadline_value, raw_ab = resolve_booking_deadline_raw(bk)
        if not raw_ab or is_tbd_date(raw_ab):
            continue
        parsed_ab = parse_booking_deadline(
            raw_ab,
            zone=bk.get("zone") or bk.get("tz"),
            fallback_zone=home_zone,
        )
        if parsed_ab["kind"] in ("invalid", "none"):
            issue = report.add_error if parsed_ab["kind"] == "invalid" and not isinstance(deadline_value, str) else report.add_warn
            issue(
                "INVALID_BOOKING_DEADLINE",
                f"trip.bookings[{b_idx}].{deadline_key}",
                f"有效预订「{bk.get('name') or bk.get('id') or f'bk-{b_idx}'}」的截止时间无法解析，无法自动提醒：{raw_ab!r}。",
            )

    # Flights: structured cabin baggage + manage-URL query hygiene + airport stop deadline consistency
    dep_flights_by_date: dict[str, list[dict[str, Any]]] = {}
    active_flights_by_id: dict[str, dict[str, Any]] = {}
    for f_idx, flt in enumerate(trip.get("flights") or [], 1):
        if not isinstance(flt, dict) or is_cancelled_status(flt.get("status")):
            continue
        fid = str(flt.get("flight_id") or "").strip()
        fno = str(flt.get("flight_no") or fid or f"flt-{f_idx}")
        dep_raw = str(flt.get("dep_local") or "").strip()
        dep_iata = str(flt.get("dep_iata") or "").strip().upper()
        ev = evaluate_flight(flt)
        dep_res = ev.get("dep")
        dep_utc = dep_res.utc_dt if (dep_res and dep_res.ok) else None
        dep_local_dt = dep_res.local_dt if (dep_res and dep_res.ok) else None
        m_dep = re.match(r"^(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2})", dep_raw)
        dep_d = m_dep.group(1) if m_dep else (dep_local_dt.date().isoformat() if dep_local_dt else "")
        dep_hm = m_dep.group(2) if m_dep else (dep_local_dt.strftime("%H:%M") if dep_local_dt else "")
        hm_pair = _parse_hhmm(dep_hm) if dep_hm else None
        dep_min = (hm_pair[0] + hm_pair[1] * 1440) if hm_pair else None
        rec = {
            "fid": fid,
            "fno": fno,
            "dep_iata": dep_iata,
            "dep_date": dep_d,
            "dep_hm": dep_hm,
            "dep_min": dep_min,
            "dep_utc": dep_utc,
            "dep_local": dep_local_dt,
            "dep_tz": flt.get("dep_tz"),
        }
        if fid:
            active_flights_by_id[fid] = rec
        if dep_d and dep_iata and dep_min is not None:
            dep_flights_by_date.setdefault(dep_d, []).append(rec)
    all_flight_ids = {
        str(f.get("flight_id") or "").strip()
        for f in (trip.get("flights") or [])
        if isinstance(f, dict) and str(f.get("flight_id") or "").strip()
    }
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        d_date_str = str(day.get("date") or "").strip()
        d_date_obj = parse_iso_date(d_date_str)
        day_flts = dep_flights_by_date.get(d_date_str) or []
        day_zone = day.get("zone")
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict):
                continue
            stop_fid = str(stop.get("flight_id") or "").strip()
            if stop_fid and stop_fid not in all_flight_ids:
                report.add_warn(
                    "BROKEN_STOP_FLIGHT_REF",
                    f"days[{d_idx}].stops[{s_idx}].flight_id",
                    f"flight_id={stop_fid} 未在 flights[] 中定义。",
                )
            dl = str(stop.get("deadline") or "").strip()
            if not dl:
                continue
            m_dl = re.match(r"^(\d{1,2}:\d{2})(?:\+(\d+)(?:d|日)?)?(?=\s|$|[^:\d])", dl, re.IGNORECASE)
            dl_pair = _parse_hhmm(m_dl.group(1)) if m_dl else None
            if not m_dl or not dl_pair:
                continue
            day_off = int(m_dl.group(2)) if m_dl.group(2) else 0
            dl_min = dl_pair[0] + (dl_pair[1] + day_off) * 1440
            hay = " ".join(str(stop.get(k) or "") for k in ("name", "local", "iata", "flight_id", "deadline")).upper()
            stop_iata = str(stop.get("iata") or "").strip().upper()
            if stop_fid:
                # Resolve explicit flight_id against the COMPLETE active flight index (supports cross-midnight +1 & timezone shifts!)
                linked = active_flights_by_id.get(stop_fid)
                matched_flts = [linked] if linked is not None else []
            else:
                if not day_flts:
                    continue
                is_airport_stop = (
                    bool(stop_iata)
                    or any(f["dep_iata"] and re.search(rf"\b{re.escape(f['dep_iata'])}\b", hay) for f in day_flts)
                    or bool(re.search(r"AIRPORT|HANEDA|NARITA|KANSAI|TERMINAL|机场|空港|\bT[1-5]\b", hay))
                )
                if not is_airport_stop:
                    continue
                iata_matches = [
                    f for f in day_flts
                    if (stop_iata and stop_iata == f["dep_iata"]) or (f["dep_iata"] and re.search(rf"\b{re.escape(f['dep_iata'])}\b", hay))
                ]
                if len(iata_matches) == 1:
                    matched_flts = iata_matches
                elif len(iata_matches) > 1:
                    report.add_warn(
                        "AMBIGUOUS_FLIGHT_DEADLINE",
                        f"days[{d_idx}].stops[{s_idx}].deadline",
                        f"机场站点「{stop.get('name', '')}」当日同机场存在 {len(iata_matches)} 班起飞航班，建议显式填写 flight_id 以精确校验截止时间。",
                    )
                    matched_flts = []
                elif len(day_flts) == 1 and any(k in hay for k in ("CHECK-IN", "BAG DROP", "SECURITY", "值机", "托运", "安检", "登机")):
                    matched_flts = day_flts
                elif len(day_flts) > 1 and any(k in hay for k in ("CHECK-IN", "BAG DROP", "SECURITY", "值机", "托运", "安检", "登机")):
                    report.add_warn(
                        "AMBIGUOUS_FLIGHT_DEADLINE",
                        f"days[{d_idx}].stops[{s_idx}].deadline",
                        f"机场站点「{stop.get('name', '')}」当日存在 {len(day_flts)} 班起飞航班且未匹配唯一机场代码，建议显式填写 flight_id。",
                    )
                    matched_flts = []
                else:
                    matched_flts = []
            for f_rec in matched_flts:
                after_dep = False
                if d_date_obj is not None and f_rec["dep_local"] is not None:
                    dl_date = d_date_obj + timedelta(days=dl_pair[1] + day_off)
                    hh, mm = divmod(dl_pair[0] % 1440, 60)
                    stop_tz = stop.get("zone") or day_zone or f_rec.get("dep_tz")
                    dl_res = parse_local_datetime(f"{dl_date.isoformat()} {hh:02d}:{mm:02d}", stop_tz, iata=stop_iata or f_rec["dep_iata"])
                    if dl_res.ok and dl_res.utc_dt is not None and f_rec["dep_utc"] is not None:
                        after_dep = dl_res.utc_dt > f_rec["dep_utc"]
                    elif dl_res.ok and dl_res.local_dt is not None:
                        dl_naive = dl_res.local_dt.replace(tzinfo=None)
                        dep_naive = f_rec["dep_local"].replace(tzinfo=None)
                        after_dep = dl_naive > dep_naive
                elif f_rec["dep_min"] is not None and f_rec["dep_date"] == d_date_str:
                    after_dep = dl_min > f_rec["dep_min"]
                if after_dep:
                    dl_disp = f"{m_dl.group(1)}+{day_off}" if day_off else m_dl.group(1)
                    dep_disp = f"{f_rec['dep_date']} {f_rec['dep_hm']}".strip() if (f_rec["dep_date"] and f_rec["dep_date"] != d_date_str) else f_rec["dep_hm"]
                    report.add_warn(
                        "DEADLINE_AFTER_FLIGHT_DEP",
                        f"days[{d_idx}].stops[{s_idx}].deadline",
                        f"机场站点「{stop.get('name', '')}」截止时刻（{dl_disp}）晚于航班 {f_rec['fno']}（{f_rec['dep_iata']}）起飞时刻（{dep_disp}）。",
                    )
                    break
    flight_ids: set[str] = set()
    for f_idx, flt in enumerate(trip.get("flights") or [], 1):
        if not isinstance(flt, dict):
            continue
        fid = str(flt.get("flight_id") or "").strip()
        if fid:
            flight_ids.add(fid)
        if "baggage" in flt:
            bag = flt.get("baggage")
            kg = bag.get("cabin_kg") if isinstance(bag, dict) else None
            if not isinstance(bag, dict) or ("cabin_kg" in bag and (isinstance(kg, bool) or not isinstance(kg, (int, float)) or not math.isfinite(kg) or kg <= 0)):
                report.add_error("INVALID_CABIN_KG", f"trip.flights[{f_idx}].baggage", f"baggage 必须是对象，cabin_kg 必须是正数公斤，当前为 {kg!r}。")
        url = str(flt.get("official_manage_url") or "")
        if "?" in url or "#" in url:
            report.add_warn("MANAGE_URL_HAS_QUERY", f"trip.flights[{f_idx}].official_manage_url", "航司管理链接含查询参数/锚点；手册只按航司 + 公开航班号重建查询链接，不会输出它。若含订座信息请移入 private/。")

    # Shopping: return flight link + item weights
    meta = trip.get("shopping_meta") if isinstance(trip.get("shopping_meta"), dict) else {}
    ret_fid = str(meta.get("return_flight_id") or "").strip()
    if ret_fid and ret_fid not in flight_ids:
        report.add_error("BROKEN_RETURN_FLIGHT_REF", "trip.shopping_meta.return_flight_id", f"return_flight_id={ret_fid} 未在 flights[] 中定义。")
    has_weight = False
    seen_item_ids: set[str] = set()
    for g_idx, grp in enumerate(trip.get("shopping") or [], 1):
        if not isinstance(grp, dict):
            continue
        for i_idx, it in enumerate(grp.get("items") or [], 1):
            if not isinstance(it, dict):
                continue
            iid = str(it.get("item_id") or "").strip()
            if iid:
                if iid in seen_item_ids:
                    report.add_error("DUPLICATE_ITEM_ID", f"shopping[{g_idx}].items[{i_idx}].item_id", f"重复的商品 item_id：{iid}。")
                seen_item_ids.add(iid)
            if "weight_g" in it:
                w = it.get("weight_g")
                if not _is_int(w) or w < 0:
                    report.add_error("INVALID_WEIGHT", f"shopping[{g_idx}].items[{i_idx}].weight_g", f"weight_g 必须是非负整数克（单件含包装），当前为 {w!r}。")
                else:
                    has_weight = True
    if has_weight and not ret_fid and len(flight_ids) > 1:
        report.add_warn("RETURN_FLIGHT_AMBIGUOUS", "trip.shopping_meta.return_flight_id", "有多段航班但未指定 return_flight_id，随身行李余量条不会自动取最后一班的限重（可在手机上手动切换 7/10 kg）。")

    # Legacy identity aliases (only explicitly recorded aliases are ever accepted)
    if "legacy_trip_ids" in trip:
        aliases = trip.get("legacy_trip_ids")
        tid = str(trip.get("trip_id") or "").strip()
        if not isinstance(aliases, list) or any(not isinstance(a, str) or not a.strip() for a in aliases):
            report.add_error("INVALID_LEGACY_TRIP_IDS", "trip.legacy_trip_ids", "legacy_trip_ids 必须是非空字符串数组。")
        elif len(set(aliases)) != len(aliases) or (tid and tid in aliases):
            report.add_error("INVALID_LEGACY_TRIP_IDS", "trip.legacy_trip_ids", "legacy_trip_ids 不得重复，也不得包含当前 trip_id。")
