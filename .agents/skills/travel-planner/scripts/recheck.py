"""Pre-departure recheck engine for Travel Workflow v4.0 (solo extreme-backpacker edition).

`run_recheck()` produces one actionable diff list for a T-7 / T-3 / T-1 window:

1. Weather diff — zero-key Open-Meteo daily forecast for real dated days (TBD days are skipped).
   The last successful snapshot is cached in `trips/<slug>/.review/recheck-cache.json`; when
   offline (or a fetch fails) the cached snapshot is returned with `stale: true` + `cached_at`.
   Heavy-rain days surface that day's existing `alternatives[]` B-plans.
2. Assumption & source freshness — `assumptions[]` with `valid_until <= as_of` or a matching
   `recheck_policy`, linked to `entity_ids[]` and `fallback_option_id`.
3. Manual flight-delay cascade — `--flight-delay flt_01=+120` shifts the flight through
   `time_calc.py` (UTC/IANA aware) and re-evaluates the airport last train/bus, late hotel
   check-in, and the next first stop.

Read-only with respect to `trip.json`: the only file ever written is the weather cache.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable
from urllib.parse import urlencode
import urllib.request

from flight_utils import (
    AmbiguousFlightError,
    FlightNotFoundError,
    flight_key,
    resolve_flight_ref,
)
from io_primitives import atomic_write_json
from route_advice import stop_lock_verdict
from route_legs import effective_day_legs
from time_calc import (
    airport_coords,
    compute_leg_deadline,
    elapsed_minutes_utc,
    evaluate_flight,
    parse_iso_date,
    parse_local_datetime,
    resolve_tz_info,
    shift_datetime_utc,
)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_DAILY_FIELDS = (
    "weathercode",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "precipitation_probability_max",
)
FORECAST_HORIZON_DAYS = 15
HEAVY_RAIN_MM = 5.0
HEAVY_RAIN_PROB = 60
CACHE_RELPATH = Path(".review") / "recheck-cache.json"
WINDOWS: tuple[str, ...] = ("T-7", "T-3", "T-1")
DEFAULT_EXIT_BUFFER_MIN = 45
DEFAULT_HOTEL_TRANSFER_MIN = 60
MIN_REST_HOURS = 6
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}

_RAIN_ALT_RE = re.compile(r"(?i)(雨|rain|天气|weather|室内|indoor|台风|typhoon|雪|snow)")
_DELAY_ALT_RE = re.compile(r"(?i)(晚点|延误|delay|末班|夜间|深夜|taxi|出租|night|机场过夜)")


def _flight_code(flt: dict[str, Any]) -> str:
    car = str(flt.get("carrier") or "").strip()
    fno = str(flt.get("flight_no") or "").strip()
    if car and fno and fno.upper().startswith(car.upper()):
        return fno
    return " ".join(x for x in (car, fno) if x)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str:
    return dt.isoformat(timespec="minutes") if dt is not None else ""


# ---------------------------------------------------------------------------
# Open-Meteo
# ---------------------------------------------------------------------------

def fetch_open_meteo_daily(
    lat: float,
    lon: float,
    start_date: str,
    end_date: str,
    *,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """Fetch zero-key Open-Meteo daily forecast. Never raises; returns {ok, days, error, ...}."""
    params = {
        "latitude": f"{float(lat):.4f}",
        "longitude": f"{float(lon):.4f}",
        "daily": ",".join(OPEN_METEO_DAILY_FIELDS),
        "timezone": "auto",
        "start_date": str(start_date),
        "end_date": str(end_date),
    }
    url = OPEN_METEO_URL + "?" + urlencode(params)
    fetched_at = _utc_now().isoformat(timespec="seconds")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "travel-workflow-recheck/4.0"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:  # noqa: S310 (fixed https host)
            payload = json.loads(resp.read().decode("utf-8"))
        return parse_open_meteo_payload(payload, lat=lat, lon=lon, url=url, fetched_at=fetched_at)
    except Exception as exc:  # offline / DNS / timeout / bad JSON
        return {"ok": False, "source": "open-meteo", "url": url, "fetched_at": fetched_at, "days": {}, "error": f"{type(exc).__name__}: {exc}"}


def parse_open_meteo_payload(
    payload: dict[str, Any],
    *,
    lat: float,
    lon: float,
    url: str = "",
    fetched_at: str = "",
) -> dict[str, Any]:
    daily = payload.get("daily") if isinstance(payload, dict) else None
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        return {"ok": False, "source": "open-meteo", "url": url, "fetched_at": fetched_at, "days": {}, "error": "Open-Meteo 返回缺少 daily.time"}

    def col(name: str, i: int) -> Any:
        seq = daily.get(name)
        return seq[i] if isinstance(seq, list) and i < len(seq) else None

    days: dict[str, dict[str, Any]] = {}
    for i, d in enumerate(daily["time"]):
        days[str(d)] = {
            "weathercode": col("weathercode", i),
            "temp_min": col("temperature_2m_min", i),
            "temp_max": col("temperature_2m_max", i),
            "precipitation_sum": col("precipitation_sum", i),
            "precipitation_probability_max": col("precipitation_probability_max", i),
        }
    return {
        "ok": True,
        "source": "open-meteo",
        "url": url,
        "fetched_at": fetched_at or _utc_now().isoformat(timespec="seconds"),
        "lat": float(lat),
        "lon": float(lon),
        "timezone": str(payload.get("timezone") or ""),
        "days": days,
        "error": "",
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_flight_delays(delay_specs: list[str] | dict[str, int] | None) -> dict[str, int]:
    """Parse `["flt_01=+120", "NH967=+90", "MU5101=+1h30m"]` (or a dict) into {key: minutes}."""
    if not delay_specs:
        return {}
    if isinstance(delay_specs, dict):
        out: dict[str, int] = {}
        for k, v in delay_specs.items():
            out[str(k).strip()] = _parse_delay_minutes(v)
        return out
    if isinstance(delay_specs, str):
        delay_specs = [s for s in re.split(r"[,\s]+", delay_specs) if s]
    out = {}
    for spec in delay_specs:
        text = str(spec or "").strip()
        if not text:
            continue
        if "=" not in text:
            raise ValueError(f"航班晚点格式应为 <flight_id|flight_no>=<+分钟>，收到：{spec!r}")
        key, val = text.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"航班晚点缺少航班标识：{spec!r}")
        out[key] = _parse_delay_minutes(val)
    return out


def _parse_delay_minutes(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError(f"无效晚点分钟数：{value!r}")
    if isinstance(value, (int, float)):
        return int(round(float(value)))
    text = str(value or "").strip().lower().replace(" ", "")
    m = re.fullmatch(r"([+-]?)(?:(\d+)h)?(?:(\d+)(?:m|min)?)?", text)
    if not text or not m or (m.group(2) is None and m.group(3) is None):
        raise ValueError(f"无效晚点分钟数：{value!r}（示例 +120 / +2h / +1h30m）")
    minutes = int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return -minutes if m.group(1) == "-" else minutes


def _as_of(as_of: Any) -> tuple[date, datetime]:
    if as_of is None:
        now = _utc_now()
        return now.date(), now
    if isinstance(as_of, datetime):
        dt = as_of if as_of.tzinfo else as_of.replace(tzinfo=timezone.utc)
        return dt.date(), dt
    if isinstance(as_of, date):
        return as_of, datetime(as_of.year, as_of.month, as_of.day, tzinfo=timezone.utc)
    text = str(as_of).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return dt.date(), dt
    except ValueError as exc:
        raise ValueError(f"as_of 无法解析：{as_of!r}") from exc


def _prepare_trip(trip: dict[str, Any]) -> dict[str, Any]:
    if "_palette" in trip:
        return trip
    try:
        from schema_model import normalize_trip

        return normalize_trip(trip)
    except Exception:
        data = copy.deepcopy(trip)
        for idx, day in enumerate(data.get("days") or [], 1):
            if isinstance(day, dict):
                day.setdefault("day_id", f"d{idx}")
                for s_idx, stop in enumerate(day.get("stops") or [], 1):
                    if isinstance(stop, dict):
                        stop.setdefault("stop_id", f"d{idx}-s{s_idx:02d}")
        return data


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _day_coords(day: dict[str, Any]) -> tuple[float, float] | None:
    lat, lon = _num(day.get("lat")), _num(day.get("lon"))
    if lat is not None and lon is not None:
        return lat, lon
    for stop in day.get("stops") or []:
        if not isinstance(stop, dict):
            continue
        lat, lon = _num(stop.get("lat")), _num(stop.get("lon"))
        if lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180:
            return lat, lon
        if stop.get("iata"):
            ap = airport_coords(stop.get("iata"))
            if ap:
                return ap
    return None


def _day_alternatives(day: dict[str, Any], pattern: re.Pattern[str] | None = None) -> list[dict[str, Any]]:
    alts = [a for a in (day.get("alternatives") or []) if isinstance(a, dict)]
    rows = []
    for idx, alt in enumerate(alts, 1):
        rows.append({
            "option_id": str(alt.get("option_id") or alt.get("id") or f"{day.get('day_id', 'd')}-alt{idx:02d}"),
            "when": str(alt.get("when") or ""),
            "replace": str(alt.get("replace") or ""),
            "route": str(alt.get("route") or ""),
            "plan": str(alt.get("plan") or ""),
        })
    if pattern is not None:
        matched = [r for r in rows if pattern.search(" ".join((r["when"], r["replace"], r["route"], r["plan"])))]
        if matched:
            return matched
    return rows


def _cmp_pair(a: datetime, b: datetime) -> tuple[datetime, datetime]:
    if (a.tzinfo is None) != (b.tzinfo is None):
        return a.replace(tzinfo=None), b.replace(tzinfo=None)
    return a, b


def _later(a: datetime, b: datetime) -> bool:
    if a.tzinfo is not None and b.tzinfo is not None:
        return a.astimezone(timezone.utc) > b.astimezone(timezone.utc)
    return a.replace(tzinfo=None) > b.replace(tzinfo=None)


def _fmt_local(dt: datetime | None, tz: Any = None) -> str:
    if dt is None:
        return ""
    if tz is not None and dt.tzinfo is not None:
        dt = dt.astimezone(tz)
    return dt.strftime("%Y-%m-%d %H:%M")


def _diff(
    category: str,
    severity: str,
    what_changed: str,
    *,
    affected_days: list[str] | None = None,
    affected_entities: list[str] | None = None,
    suggested_b_plan: Any = None,
    **extra: Any,
) -> dict[str, Any]:
    row = {
        "category": category,
        "severity": severity,
        "what_changed": what_changed,
        "affected_days": list(dict.fromkeys(affected_days or [])),
        "affected_entities": list(dict.fromkeys(affected_entities or [])),
        "suggested_b_plan": suggested_b_plan if suggested_b_plan is not None else [],
    }
    row.update(extra)
    return row


# ---------------------------------------------------------------------------
# Weather cache
# ---------------------------------------------------------------------------

def _cache_path(trip_dir: str | Path | None) -> Path | None:
    if trip_dir is None:
        return None
    p = Path(trip_dir)
    if p.is_file():
        p = p.parent
    return p / CACHE_RELPATH


def _load_cache(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(path: Path, data: dict[str, Any]) -> None:
    atomic_write_json(path, data)


def _is_heavy_rain(rec: dict[str, Any]) -> bool:
    ps = _num(rec.get("precipitation_sum"))
    pp = _num(rec.get("precipitation_probability_max"))
    return bool((ps is not None and ps >= HEAVY_RAIN_MM) or (pp is not None and pp >= HEAVY_RAIN_PROB))


def _weather_cache_key(date_iso: str, lat: float, lon: float) -> str:
    """Coordinate-aware weather cache key: (date, round(lat, 2), round(lon, 2))."""
    return f"{date_iso}@{round(float(lat), 2):.2f},{round(float(lon), 2):.2f}"


def _lookup_cached_weather(
    cached_days: dict[str, Any],
    date_iso: str,
    lat: float,
    lon: float,
) -> dict[str, Any] | None:
    ck = _weather_cache_key(date_iso, lat, lon)
    hit = cached_days.get(ck)
    if isinstance(hit, dict):
        return hit
    # Legacy date-only cache entry: reuse ONLY if stored lat/lon match rounded coords
    legacy = cached_days.get(date_iso)
    if isinstance(legacy, dict):
        l_lat = _num(legacy.get("lat"))
        l_lon = _num(legacy.get("lon"))
        if l_lat is not None and l_lon is not None:
            if (round(l_lat, 2), round(l_lon, 2)) == (round(float(lat), 2), round(float(lon), 2)):
                return legacy
    return None


def _weather_section(
    trip: dict[str, Any],
    *,
    as_of_date: date,
    trip_dir: str | Path | None,
    fetcher: Callable[..., dict[str, Any]] | None,
    offline: bool,
    write_cache: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cache_file = _cache_path(trip_dir)
    cache = _load_cache(cache_file)
    cached_weather = cache.get("weather") if isinstance(cache.get("weather"), dict) else {}
    cached_days: dict[str, Any] = cached_weather.get("days") if isinstance(cached_weather.get("days"), dict) else {}
    cached_at = str(cached_weather.get("cached_at") or "")
    fetch = fetcher or fetch_open_meteo_daily

    skipped_tbd: list[str] = []
    beyond: list[str] = []
    past: list[str] = []
    no_coords: list[str] = []
    rows: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    errors: list[str] = []
    new_entries: dict[str, Any] = {}
    used_live = used_cache = False
    fetched_at = ""

    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        day_id = str(day.get("day_id") or f"d{d_idx}")
        d = parse_iso_date(day.get("date"))
        if d is None:
            skipped_tbd.append(day_id)
            continue
        offset = (d - as_of_date).days
        if offset < 0:
            past.append(day_id)
            continue
        if offset > FORECAST_HORIZON_DAYS:
            beyond.append(day_id)
            continue
        coords = _day_coords(day)
        if coords is None:
            no_coords.append(day_id)
            continue
        key = d.isoformat()
        cache_key = _weather_cache_key(key, coords[0], coords[1])
        rec: dict[str, Any] | None = None
        source = ""
        if not offline:
            try:
                res = fetch(coords[0], coords[1], key, key)
            except Exception as exc:
                res = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "days": {}}
            if isinstance(res, dict) and res.get("ok") and isinstance(res.get("days"), dict) and key in res["days"]:
                rec = dict(res["days"][key])
                source = "live"
                used_live = True
                fetched_at = str(res.get("fetched_at") or _utc_now().isoformat(timespec="seconds"))
                new_entries[cache_key] = dict(
                    rec,
                    date=key,
                    day_id=day_id,
                    lat=coords[0],
                    lon=coords[1],
                    coord_key=cache_key,
                    fetched_at=fetched_at,
                )
            else:
                errors.append(f"{day_id}: {(res or {}).get('error') if isinstance(res, dict) else '无效返回'}")
        previous = _lookup_cached_weather(cached_days, key, coords[0], coords[1])
        if rec is None and previous is not None:
            rec = {k: previous.get(k) for k in ("weathercode", "temp_min", "temp_max", "precipitation_sum", "precipitation_probability_max")}
            source = "cache"
            used_cache = True
        if rec is None:
            rows.append({"day_id": day_id, "date": key, "city": day.get("city", ""), "source": "unavailable"})
            continue
        heavy = _is_heavy_rain(rec)
        row = {
            "day_id": day_id,
            "date": key,
            "city": day.get("city", ""),
            "source": source,
            "stale": source == "cache",
            **rec,
            "heavy_rain": heavy,
        }
        if source == "live" and previous is not None:
            prev_heavy = _is_heavy_rain(previous)
            row["previous"] = {k: previous.get(k) for k in ("precipitation_sum", "precipitation_probability_max", "temp_min", "temp_max")}
            row["changed"] = prev_heavy != heavy or previous.get("weathercode") != rec.get("weathercode")
        rows.append(row)
        if heavy:
            alts = _day_alternatives(day, _RAIN_ALT_RE)
            ps = _num(rec.get("precipitation_sum"))
            pp = _num(rec.get("precipitation_probability_max"))
            stale_note = f"（离线缓存 {cached_at}，可能过期）" if source == "cache" else ""
            diffs.append(_diff(
                "weather",
                "high" if (ps is not None and ps >= 20) else "medium",
                f"{key} {day.get('city', '')} 预报强降水：降水 {ps if ps is not None else '?'}mm / 概率 {pp if pp is not None else '?'}%{stale_note}",
                affected_days=[day_id],
                affected_entities=[str(s.get("stop_id")) for s in day.get("stops") or [] if isinstance(s, dict) and s.get("stop_id")],
                suggested_b_plan=alts or ["当天暂无 alternatives[]：建议把户外机位换成室内备选，并带折叠伞/防水袋。"],
                stale=source == "cache",
            ))

    if new_entries and cache_file is not None and write_cache:
        merged_days = dict(cached_days)
        merged_days.update(new_entries)
        now_iso = _utc_now().isoformat(timespec="seconds")
        cache["schema_version"] = 1
        cache["weather"] = {"cached_at": now_iso, "source": "open-meteo", "days": merged_days}
        _write_cache(cache_file, cache)

    if used_live and not used_cache:
        status = "live"
    elif used_live and used_cache:
        status = "partial"
    elif used_cache:
        status = "stale_cache"
    else:
        status = "unavailable" if rows or offline else "no_dated_days"
    section = {
        "status": status,
        "stale": used_cache,
        "cached_at": cached_at if used_cache else "",
        "fetched_at": fetched_at,
        "offline": bool(offline),
        "days": rows,
        "skipped_tbd": skipped_tbd,
        "beyond_horizon": beyond,
        "past_days": past,
        "no_coords": no_coords,
        "errors": errors,
        "thresholds": {"precipitation_sum_mm": HEAVY_RAIN_MM, "precipitation_probability_pct": HEAVY_RAIN_PROB},
        "cache_path": str(cache_file) if cache_file else "",
    }
    return section, diffs


# ---------------------------------------------------------------------------
# Assumptions
# ---------------------------------------------------------------------------

def _entity_days(trip: dict[str, Any], entity_ids: list[str]) -> list[str]:
    wanted = set(entity_ids)
    days: list[str] = []
    for day in trip.get("days") or []:
        if not isinstance(day, dict):
            continue
        did = str(day.get("day_id") or "")
        ids = {did, str(day.get("stay_id") or "")}
        ids.update(str(s.get("stop_id") or "") for s in day.get("stops") or [] if isinstance(s, dict))
        ids.update(str(leg.get("leg_id") or "") for leg in day.get("route_legs") or [] if isinstance(leg, dict))
        if wanted & ids:
            days.append(did)
    for flt in trip.get("flights") or []:
        if isinstance(flt, dict) and str(flt.get("flight_id") or "") in wanted:
            days.extend(str(x) for x in flt.get("linked_day_ids") or [])
    return list(dict.fromkeys(days))


def _resolve_option(trip: dict[str, Any], option_id: str) -> dict[str, Any] | None:
    if not option_id:
        return None
    for opt in trip.get("options") or []:
        if isinstance(opt, dict) and option_id in (str(opt.get("option_id") or ""), str(opt.get("id") or "")):
            return {"option_id": option_id, "name": str(opt.get("name") or opt.get("title") or option_id), "summary": str(opt.get("summary") or opt.get("plan") or "")}
    for day in trip.get("days") or []:
        if not isinstance(day, dict):
            continue
        for row in _day_alternatives(day):
            if row["option_id"] == option_id:
                return dict(row, day_id=day.get("day_id"))
    return {"option_id": option_id, "name": option_id, "summary": "（未在 options[] / alternatives[] 中找到该 B 方案，请补全）"}


def _assumption_section(trip: dict[str, Any], *, as_of_date: date, window: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    flagged: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    for idx, raw in enumerate(trip.get("assumptions") or [], 1):
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("topic") or raw.get("item") or raw.get("title") or f"assumption #{idx}").strip()
        reasons: list[str] = []
        expired = False
        vu = str(raw.get("valid_until") or "").strip()
        vu_date = parse_iso_date(vu[:10]) if vu else None
        if vu_date is not None and vu_date <= as_of_date:
            expired = True
            reasons.append(f"有效期 valid_until={vu_date.isoformat()} 已到/已过（核查日 {as_of_date.isoformat()}）")
        policy = str(raw.get("recheck_policy") or "").strip()
        if policy and policy == window:
            reasons.append(f"recheck_policy={policy} 命中本次 {window} 复检窗口")
        if not reasons:
            continue
        entity_ids = [str(x) for x in raw.get("entity_ids") or [] if str(x).strip()]
        fb_opt = str(raw.get("fallback_option_id") or "").strip()
        b_plan: list[Any] = []
        if raw.get("fallback"):
            b_plan.append(str(raw.get("fallback")))
        resolved = _resolve_option(trip, fb_opt)
        if resolved:
            b_plan.append(resolved)
        row = {
            "index": idx,
            "title": title,
            "detail": str(raw.get("detail") or raw.get("item") or ""),
            "valid_until": vu,
            "verified_at": str(raw.get("verified_at") or ""),
            "recheck_policy": policy,
            "expired": expired,
            "reasons": reasons,
            "entity_ids": entity_ids,
            "fallback_option_id": fb_opt,
        }
        flagged.append(row)
        diffs.append(_diff(
            "assumption",
            "high" if expired else "medium",
            f"假设需复核：{title} —— " + "；".join(reasons),
            affected_days=_entity_days(trip, entity_ids),
            affected_entities=entity_ids,
            suggested_b_plan=b_plan,
            expired=expired,
        ))
    return flagged, diffs


# ---------------------------------------------------------------------------
# Flight delay cascade
# ---------------------------------------------------------------------------

def _flight_keys(flt: dict[str, Any]) -> set[str]:
    def norm(s: Any) -> str:
        return re.sub(r"\s+", "", str(s or "")).upper()

    keys = {norm(flt.get("flight_id")), norm(flt.get("flight_no"))}
    if flt.get("carrier") and flt.get("flight_no"):
        fno = norm(flt.get("flight_no"))
        car = norm(flt.get("carrier"))
        keys.add(fno if fno.startswith(car) else car + fno)
    keys.discard("")
    return keys


def _find_flight(trip: dict[str, Any], key: str) -> dict[str, Any] | None:
    try:
        return resolve_flight_ref(trip.get("flights") or [], key)
    except FlightNotFoundError:
        return None


def _booking_contacts_for_stop(trip: dict[str, Any], stop: dict[str, Any]) -> list[str]:
    bids = [str(x).strip() for x in (stop.get("booking_ids") or []) if str(x).strip()]
    if not bids:
        return []
    by_id = {
        str(b.get("id") or "").strip(): b
        for b in (trip.get("bookings") or [])
        if isinstance(b, dict) and str(b.get("id") or "").strip()
    }
    hints: list[str] = []
    for bid in bids:
        bk = by_id.get(bid)
        if not bk:
            hints.append(f"联系预约方核对改签/退改（booking_id={bid}）。")
            continue
        bname = str(bk.get("name") or bid).strip()
        action = str(bk.get("action") or "").strip()
        when = str(bk.get("when") or "").strip()
        parts = [f"联系/核对预约「{bname}」"]
        if when:
            parts.append(f"时段 {when}")
        if action:
            parts.append(action)
        hints.append("：".join(parts[:2]) + (f"（{parts[2]}）" if len(parts) > 2 else ""))
    return hints


def _leg_minutes(leg: dict[str, Any]) -> int | None:
    dur = leg.get("duration_min")
    if type(dur) is int and dur >= 0:
        return dur
    if isinstance(dur, (list, tuple)) and len(dur) == 2 and all(type(x) is int for x in dur):
        return max(dur)
    return None


def _stop_by_ref(day: dict[str, Any], ref: Any) -> dict[str, Any] | None:
    stops = [s for s in day.get("stops") or [] if isinstance(s, dict)]
    if isinstance(ref, int) and 1 <= ref <= len(stops):
        return stops[ref - 1]
    for s in stops:
        if str(s.get("stop_id") or "") == str(ref or ""):
            return s
    return None


_ISO_DT_CHECKIN_RE = re.compile(
    r"^\s*\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:Z|[+-]\d{2}:?\d{2}))?\s*$",
    re.IGNORECASE,
)
_ISO_OFFSET_SUFFIX_RE = re.compile(
    r"(?<=\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2})(?::\d{2})?(?:[+-]\d{2}:\d{2}|[+-]\d{4}|Z)(?!\d)",
    re.IGNORECASE,
)


def _parse_iso_checkin_dt(raw: Any, stay_tz: Any) -> tuple[datetime | None, str]:
    """Parse a full ISO-8601 check-in cutoff (e.g. '2027-04-18T01:00+09:00').

    Returns (aware_or_naive_dt, error_message). If input is not a full ISO datetime,
    returns (None, '').
    """
    text = str(raw or "").strip()
    if not text or not _ISO_DT_CHECKIN_RE.fullmatch(text):
        return None, ""
    has_offset = bool(re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", text, re.IGNORECASE))
    res = parse_local_datetime(text, None if has_offset else stay_tz)
    if not res.ok or res.local_dt is None:
        return None, res.message or f"无法解析入住截止时刻：{text}"
    dt = res.utc_dt.astimezone(stay_tz) if (res.utc_dt is not None and stay_tz is not None) else res.local_dt
    return dt, ""


def _parse_window_times(text: str) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Parse '15:00-23:00' / '15:00–24:00' / '~22:00' -> (start, end) as (hh, mm) tuples."""
    cleaned = _ISO_OFFSET_SUFFIX_RE.sub("", str(text or ""))
    hits = [(int(h), int(m)) for h, m in re.findall(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", cleaned)]
    hits = [(h, m) for h, m in hits if 0 <= h <= 24 and 0 <= m <= 59]
    if not hits:
        return None, None
    if len(hits) >= 2 and re.search(r"\d\s*(?:-|–|—|~|～|至|到|to)\s*\d", cleaned):
        return hits[0], hits[1]
    return hits[0], None


def _local_at(base: date, hm: tuple[int, int], tz: Any) -> datetime | None:
    dt = datetime(base.year, base.month, base.day) + timedelta(hours=hm[0], minutes=hm[1])
    if tz is None:
        return dt
    res = parse_local_datetime(dt.strftime("%Y-%m-%dT%H:%M"), tz)
    if res.ok and res.local_dt is not None:
        return res.local_dt
    return None


def _stay_for_night(trip: dict[str, Any], nights: list[date]) -> tuple[dict[str, Any] | None, date | None]:
    for n in nights:
        key = n.isoformat()
        for stay in trip.get("stays") or []:
            if isinstance(stay, dict) and key in [str(x) for x in stay.get("nights") or []]:
                return stay, n
    return None, None


def _day_by_date(trip: dict[str, Any], d: date) -> dict[str, Any] | None:
    for day in trip.get("days") or []:
        if isinstance(day, dict) and parse_iso_date(day.get("date")) == d:
            return day
    return None


def _cascade_for_flight(trip: dict[str, Any], flt: dict[str, Any], delay_min: int, key: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fid = flight_key(flt) if (flt.get("flight_id") or flt.get("flight_no")) else key
    label = _flight_code(flt) or fid
    ev = evaluate_flight(flt)
    dep_res, arr_res = ev["dep"], ev["arr"]
    report: dict[str, Any] = {"flight_id": fid, "label": label, "delay_min": delay_min, "impacts": []}
    diffs: list[dict[str, Any]] = []
    if arr_res is None or not arr_res.ok or arr_res.local_dt is None:
        msg = f"航班 {label} 到达时刻无法解析或日期待定（TBD），暂无法计算晚点连锁影响。"
        report["status"] = "uncomputable"
        diffs.append(_diff("flight_delay", "info", msg, affected_entities=[fid]))
        return report, diffs

    arr_tz, _ = resolve_tz_info(flt.get("arr_tz"), iata=flt.get("arr_iata"))
    orig_arr = arr_res.utc_dt.astimezone(arr_tz) if (arr_res.utc_dt is not None and arr_tz is not None) else arr_res.local_dt
    # Shift by real elapsed UTC duration so DST autumn-fold / spring-gap transitions never drop/add an hour
    new_arr = shift_datetime_utc(orig_arr, timedelta(minutes=delay_min), arr_tz)
    new_dep = None
    if dep_res is not None and dep_res.ok and dep_res.local_dt is not None:
        dep_tz, _ = resolve_tz_info(flt.get("dep_tz"), iata=flt.get("dep_iata"))
        base_dep = dep_res.utc_dt.astimezone(dep_tz) if (dep_res.utc_dt is not None and dep_tz is not None) else dep_res.local_dt
        new_dep = shift_datetime_utc(base_dep, timedelta(minutes=delay_min), dep_tz)
    exit_buf = flt.get("exit_buffer_min")
    exit_buf = exit_buf if type(exit_buf) is int and exit_buf >= 0 else DEFAULT_EXIT_BUFFER_MIN
    orig_leave = shift_datetime_utc(orig_arr, timedelta(minutes=exit_buf), arr_tz)
    new_leave = shift_datetime_utc(new_arr, timedelta(minutes=exit_buf), arr_tz)
    report.update(
        status="computed",
        original_dep=_fmt_local(dep_res.local_dt if dep_res and dep_res.ok else None),
        new_dep=_fmt_local(new_dep),
        original_arr=_fmt_local(orig_arr),
        new_arr=_fmt_local(new_arr),
        new_arr_iso=_iso(new_arr),
        exit_buffer_min=exit_buf,
        earliest_leave_airport=_fmt_local(new_leave),
    )

    arr_iata = str(flt.get("arr_iata") or "").upper()
    cand_dates = list(dict.fromkeys([orig_arr.date(), new_arr.date()]))
    linked = {str(x) for x in flt.get("linked_day_ids") or []}
    impacted_days: list[dict[str, Any]] = []
    for day in trip.get("days") or []:
        if not isinstance(day, dict):
            continue
        d = parse_iso_date(day.get("date"))
        if str(day.get("day_id") or "") in linked or (d is not None and d in cand_dates):
            impacted_days.append(day)
    impacted_ids = [str(d.get("day_id") or "") for d in impacted_days]
    diffs.append(_diff(
        "flight_delay",
        "info",
        f"航班 {label} 手动晚点 {delay_min:+d} 分钟：到达 {_fmt_local(orig_arr)} → {_fmt_local(new_arr)}（出关缓冲 {exit_buf} 分钟后最早 {_fmt_local(new_leave)} 离开机场）",
        affected_days=impacted_ids,
        affected_entities=[fid],
    ))

    # 1. Airport onward transit legs (last train / bus / booked anchor)
    hotel_eta: datetime | None = None
    hotel_eta_orig: datetime | None = None
    for day in impacted_days:
        day_id = str(day.get("day_id") or "")
        d = parse_iso_date(day.get("date"))
        for leg in effective_day_legs(day):
            if not isinstance(leg, dict):
                continue
            from_stop = _stop_by_ref(day, leg.get("from_stop_id") or leg.get("from")) or {}
            to_stop = _stop_by_ref(day, leg.get("to_stop_id") or leg.get("to")) or {}
            linked_leg = (
                str(leg.get("flight_id") or leg.get("after_flight_id") or "") == fid
                or str(from_stop.get("flight_id") or "") == fid
                or (arr_iata and str(from_stop.get("iata") or "").upper() == arr_iata)
            )
            if not linked_leg:
                continue
            leg_id = str(leg.get("leg_id") or f"{day_id}-leg")
            leg_name = f"{from_stop.get('name', '机场')} → {to_stop.get('name', '下一站')}"
            minutes = _leg_minutes(leg)
            leg_tz, _ = resolve_tz_info(leg.get("origin_zone") or from_stop.get("zone") or day.get("zone") or flt.get("arr_tz"), iata=from_stop.get("iata") or arr_iata)
            alts = _day_alternatives(day, _DELAY_ALT_RE)
            leg_fallback = [str(leg.get(k)) for k in ("fallback", "b_plan") if leg.get(k)]
            if minutes is not None:
                eta = shift_datetime_utc(new_leave, timedelta(minutes=minutes), leg_tz or arr_tz)
                eta_orig = shift_datetime_utc(orig_leave, timedelta(minutes=minutes), leg_tz or arr_tz)
                if to_stop.get("stay_id") or to_stop.get("is_stay") or leg.get("to_stay"):
                    hotel_eta, hotel_eta_orig = eta, eta_orig

            last_raw = leg.get("last_departure") or leg.get("last_service")
            if last_raw and d is not None:
                last_res = parse_local_datetime(last_raw, leg_tz, default_date=d)
                if last_res.ok and last_res.local_dt is not None:
                    last_dt = last_res.utc_dt if last_res.utc_dt is not None else last_res.local_dt
                    if _later(new_leave, last_dt):
                        was_ok = not _later(orig_leave, last_dt)
                        impact = {
                            "type": "missed_last_transit",
                            "leg_id": leg_id,
                            "last_departure": _fmt_local(last_res.local_dt),
                            "earliest_leave": _fmt_local(new_leave),
                            "newly_missed": was_ok,
                        }
                        report["impacts"].append(impact)
                        diffs.append(_diff(
                            "missed_last_transit",
                            "high",
                            f"晚点后赶不上「{leg_name}」末班 {leg.get('line') or leg.get('mode') or ''} {_fmt_local(last_res.local_dt)}"
                            f"（最早 {_fmt_local(new_leave)} 才能离开机场）" + ("" if was_ok else "；原计划已偏紧"),
                            affected_days=[day_id],
                            affected_entities=[fid, leg_id],
                            suggested_b_plan=leg_fallback + alts + ["深夜改乘出租车/网约车或机场过夜，次日首班车再出发（先核实机场夜间开放区）。"],
                        ))

            if any(k in leg for k in ("arrive_by", "anchor_label", "anchor_kind")) and d is not None:
                dl = compute_leg_deadline(leg, day, (str(day.get("city") or ""), str(day.get("city") or "")), (from_stop, to_stop), str(leg.get("mode") or ""))
                if dl and dl.get("status") == "calculated" and dl.get("latest_iso"):
                    latest = datetime.fromisoformat(dl["latest_iso"])
                    if _later(new_leave, latest):
                        booked = dl.get("anchor_kind") == "booked"
                        report["impacts"].append({"type": "missed_anchor", "leg_id": leg_id, "latest_leave": dl.get("latest"), "anchor_kind": dl.get("anchor_kind")})
                        diffs.append(_diff(
                            "missed_anchor",
                            "high" if booked else "medium",
                            f"晚点后来不及「{dl.get('anchor_label')}」{dl.get('arrive_by')}：最晚需 {dl.get('latest')} 离开，实际最早 {_fmt_local(new_leave)}",
                            affected_days=[day_id],
                            affected_entities=[fid, leg_id],
                            suggested_b_plan=leg_fallback + alts,
                        ))

    # 2. Hotel late check-in
    night_candidates = [orig_arr.date(), new_arr.date()]
    if new_arr.hour < 6:
        night_candidates.append(new_arr.date() - timedelta(days=1))
    stay, night = _stay_for_night(trip, list(dict.fromkeys(night_candidates)))
    if stay is not None and night is not None:
        night_day = _day_by_date(trip, night) or {}
        stay_tz, _ = resolve_tz_info(stay.get("zone") or night_day.get("zone") or flt.get("arr_tz"), iata=arr_iata)
        transfer = stay.get("transfer_min")
        transfer = transfer if type(transfer) is int and transfer >= 0 else DEFAULT_HOTEL_TRANSFER_MIN
        if hotel_eta is None:
            hotel_eta = shift_datetime_utc(new_leave, timedelta(minutes=transfer), stay_tz or arr_tz)
            hotel_eta_orig = shift_datetime_utc(orig_leave, timedelta(minutes=transfer), stay_tz or arr_tz)
        explicit_until = stay.get("check_in_until") or stay.get("late_checkin_until")
        deadline_dt: datetime | None = None
        planned_dt: datetime | None = None
        iso_err = ""
        if explicit_until:
            deadline_dt, iso_err = _parse_iso_checkin_dt(explicit_until, stay_tz)
        if deadline_dt is None and not iso_err:
            raw_win = str(explicit_until or stay.get("check_in") or "")
            if not explicit_until:
                iso_plan, iso_err = _parse_iso_checkin_dt(raw_win, stay_tz)
                if iso_plan is not None:
                    planned_dt = iso_plan
            if planned_dt is None and not iso_err:
                start_hm, end_hm = _parse_window_times(raw_win)
                if explicit_until and start_hm and not end_hm:
                    end_hm, start_hm = start_hm, None
                if end_hm is not None:
                    checkin_start_hm = _parse_window_times(str(stay.get("check_in") or ""))[0] if start_hm is None else None
                    # Bare midnight/early-morning check-in cutoff (e.g. "01:00" for a stay night)
                    # belongs to night + 1 day, NEVER to the morning before check-in opens!
                    cross_midnight_end = (
                        (start_hm is not None and end_hm <= start_hm)
                        or (start_hm is None and (end_hm[0] < 6 or (checkin_start_hm is not None and end_hm <= checkin_start_hm)))
                    )
                    end_base = night + timedelta(days=1) if cross_midnight_end else night
                    deadline_dt = _local_at(end_base, end_hm, stay_tz)
                elif start_hm is not None:
                    start_base = night + timedelta(days=1) if (start_hm[0] < 6 and night < new_arr.date()) else night
                    planned_dt = _local_at(start_base, start_hm, stay_tz)
        stay_id = str(stay.get("id") or "stay")
        eta_txt = _fmt_local(hotel_eta, stay_tz)
        if deadline_dt is not None and _later(hotel_eta, deadline_dt):
            report["impacts"].append({"type": "late_checkin", "stay_id": stay_id, "eta": eta_txt, "deadline": _fmt_local(deadline_dt)})
            diffs.append(_diff(
                "late_checkin",
                "high",
                f"预计 {eta_txt} 才到「{stay.get('name', stay_id)}」，晚于入住截止 {_fmt_local(deadline_dt)}",
                affected_days=[str(night_day.get("day_id") or "")] if night_day else [],
                affected_entities=[fid, stay_id],
                suggested_b_plan=[
                    "立即通过预订平台/邮件告知住宿预计晚到时间，确认是否保留床位或需自助入住码（不要自动付款改单）。",
                    *([str(stay.get("note"))] if stay.get("note") else []),
                    "若无法保留：备选机场 24h 区过夜或附近胶囊旅馆（先比价再订）。",
                ],
            ))
        elif planned_dt is not None and _later(hotel_eta, planned_dt):
            report["impacts"].append({"type": "late_checkin", "stay_id": stay_id, "eta": eta_txt, "planned": _fmt_local(planned_dt)})
            diffs.append(_diff(
                "late_checkin",
                "medium",
                f"预计 {eta_txt} 才到「{stay.get('name', stay_id)}」，晚于计划入住 {_fmt_local(planned_dt)}（请核对前台营业时间）",
                affected_days=[str(night_day.get("day_id") or "")] if night_day else [],
                affected_entities=[fid, stay_id],
                suggested_b_plan=["提前联系住宿备注晚到；确认 24h 前台或自助入住方式。"],
            ))
        report["hotel_eta"] = eta_txt

    # 3. Next first stop (day after the night, or the first stop after landing when no stay)
    ref_eta = hotel_eta or new_leave
    if night is not None:
        next_day = _day_by_date(trip, night + timedelta(days=1))
        candidates = [next_day] if next_day else []
    else:
        candidates = [d for d in (_day_by_date(trip, new_arr.date()), _day_by_date(trip, new_arr.date() + timedelta(days=1))) if d]
    first_stop: tuple[dict[str, Any], dict[str, Any], datetime] | None = None
    for day in candidates:
        d = parse_iso_date(day.get("date"))
        if d is None:
            continue
        day_tz, _ = resolve_tz_info(day.get("zone"))
        for stop in day.get("stops") or []:
            if not isinstance(stop, dict) or not stop.get("start"):
                continue
            if arr_iata and str(stop.get("iata") or "").upper() == arr_iata:
                continue
            st = parse_local_datetime(stop.get("start"), stop.get("zone") or day_tz, default_date=d)
            if not st.ok or st.local_dt is None:
                continue
            st_dt = st.utc_dt if st.utc_dt is not None else st.local_dt
            if night is None and not _later(st_dt, orig_arr):
                continue
            first_stop = (day, stop, st_dt)
            break
        if first_stop:
            break
    if first_stop is not None:
        day, stop, st_dt = first_stop
        day_id = str(day.get("day_id") or "")
        sid = str(stop.get("stop_id") or "")
        sname = str(stop.get("name") or sid)
        gap_h = elapsed_minutes_utc(ref_eta, st_dt) / 60.0
        verdict = stop_lock_verdict(day, sid or sname, day_id=day_id)
        report["next_first_stop"] = {
            "day_id": day_id,
            "stop_id": sid,
            "name": sname,
            "start": str(stop.get("start")),
            "gap_hours": round(gap_h, 1),
            "lock_verdict": verdict,
        }
        alts = _day_alternatives(day)
        contacts = _booking_contacts_for_stop(trip, stop)
        if gap_h < 0:
            report["impacts"].append({
                "type": "next_stop_conflict",
                "stop_id": sid,
                "locked": not verdict["can_skip"],
                "no_drop": verdict["no_drop"],
                "no_move": verdict["no_move"],
            })
            if not verdict["can_move" if "can_move" in verdict else "can_postpone"]:
                reasons = "、".join(verdict["no_move"] or verdict["no_drop"])
                b_plan: list[Any] = list(contacts) + list(alts)
                b_plan.append(
                    f"冲突提示：「{sname}」属于不可移动硬锚点（{reasons}），不得自动跳过；请立即联系预约/场馆方确认迟到入场或改期，或执行上方既有 B 方案。"
                )
            elif not verdict["can_skip"]:
                b_plan = list(contacts) + list(alts) + [
                    f"「{sname}」为必去站（不可跳过），建议顺延出发时间或缩短停留时长，不要直接跳过。"
                ]
            else:
                b_plan = list(alts) + [f"「{sname}」属非必去站，可跳过并顺延至下一站。"]
            diffs.append(_diff(
                "next_stop_conflict",
                "high",
                f"晚点后最早 {_fmt_local(ref_eta)} 才能到位，已晚于「{sname}」开始 {stop.get('start')}",
                affected_days=[day_id],
                affected_entities=[fid, sid],
                suggested_b_plan=b_plan,
                locked=not verdict["can_skip"],
                lock_verdict=verdict,
            ))
        elif night is not None and gap_h < MIN_REST_HOURS:
            report["impacts"].append({
                "type": "rest_compressed",
                "stop_id": sid,
                "gap_hours": round(gap_h, 1),
                "locked": not verdict["can_skip"],
                "no_drop": verdict["no_drop"],
                "no_move": verdict["no_move"],
            })
            if not verdict["can_postpone"]:
                reasons = "、".join(verdict["no_move"] or verdict["no_drop"])
                b_plan = list(contacts) + list(alts) + [
                    f"冲突提示：次日首站「{sname}」为锁定硬锚点（{reasons}），严禁擅自更改或放弃；请优先压缩后续非必去站或提前联系预约方评估改时段，并参考既有 B 方案。"
                ]
            elif not verdict["can_skip"]:
                b_plan = list(contacts) + list(alts) + [
                    f"「{sname}」为必去站（不可跳过），建议适当顺延出发时间以保证至少 {MIN_REST_HOURS} 小时休息。"
                ]
            else:
                b_plan = list(alts) + [f"「{sname}」为非必去站，可推迟或跳过以保证至少 {MIN_REST_HOURS} 小时休息。"]
            diffs.append(_diff(
                "rest_compressed",
                "medium",
                f"到住宿 {_fmt_local(ref_eta)} 距次日首站「{sname}」{stop.get('start')} 仅 {gap_h:.1f} 小时（< {MIN_REST_HOURS}h 睡眠）",
                affected_days=[day_id],
                affected_entities=[fid, sid],
                suggested_b_plan=b_plan,
                locked=not verdict["can_skip"],
                lock_verdict=verdict,
            ))
    return report, diffs


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_recheck(
    trip: dict[str, Any],
    *,
    trip_dir: str | Path | None = None,
    window: str = "T-7",
    flight_delays: list[str] | dict[str, int] | None = None,
    weather_fetcher: Callable[..., dict[str, Any]] | None = None,
    offline: bool = False,
    as_of: Any = None,
    write_cache: bool = False,
) -> dict[str, Any]:
    """Run one pre-departure recheck window and return {weather, assumptions, flight_delays, diffs, summary}."""
    win = str(window or "T-7").strip().upper()
    if win not in WINDOWS:
        raise ValueError(f"window 必须为 {WINDOWS} 之一，收到：{window!r}")
    as_of_date, as_of_dt = _as_of(as_of)
    data = _prepare_trip(trip)
    delays = parse_flight_delays(flight_delays)

    weather, weather_diffs = _weather_section(
        data,
        as_of_date=as_of_date,
        trip_dir=trip_dir,
        fetcher=weather_fetcher,
        offline=offline,
        write_cache=write_cache,
    )
    assumptions, assumption_diffs = _assumption_section(data, as_of_date=as_of_date, window=win)

    delay_reports: list[dict[str, Any]] = []
    delay_diffs: list[dict[str, Any]] = []
    unmatched: list[str] = []
    for key, minutes in delays.items():
        try:
            flt = resolve_flight_ref(data.get("flights") or [], key)
        except AmbiguousFlightError as exc:
            unmatched.append(key)
            delay_diffs.append(_diff("flight_delay", "high", str(exc), affected_entities=[key]))
            continue
        except FlightNotFoundError:
            unmatched.append(key)
            delay_diffs.append(_diff("flight_delay", "info", f"未在 trip.flights[] 中找到航班 {key!r}（按 flight_id 或 flight_no 匹配），已忽略。", affected_entities=[key]))
            continue
        rep, dd = _cascade_for_flight(data, flt, minutes, key)
        delay_reports.append(rep)
        delay_diffs.extend(dd)

    diffs = weather_diffs + assumption_diffs + delay_diffs
    diffs.sort(key=lambda r: SEVERITY_ORDER.get(r["severity"], 9))
    summary = {s: sum(1 for r in diffs if r["severity"] == s) for s in ("high", "medium", "low", "info")}
    return {
        "window": win,
        "as_of": as_of_dt.isoformat(timespec="seconds"),
        "trip_title": str(data.get("title") or ""),
        "offline": bool(offline),
        "weather": weather,
        "assumptions": assumptions,
        "flight_delays": delay_reports,
        "unmatched_delays": unmatched,
        "diffs": diffs,
        "summary": summary,
        "ok": summary["high"] == 0,
        "trip_json_touched": False,
    }
