"""On-trip route contingency advice & constrained local reorder engine (v4.5 solo edition).

Single-purpose, read-only planner for a solo backpacker on the road:
- Protects hard anchors strictly: `booked` route_legs, last-transit cutoffs, stops with
  `booking_ids`, `deadline`, `hard_end`, `min_dwell_min`, sunset/golden-hour windows,
  hotel check-in / airport departure stops, and mandatory (`not optional`) stops.
- On `late` / `rain` / `queue`: matches existing day `alternatives[]` when applicable and
  drops lowest-priority `optional` («非必去») stop(s) in the same zone first until schedule
  margin recovers, emitting ONE clear executable plan (`recommended_plan`).
- On `optimize`: checks ONLY adjacent un-anchored interchangeable stops inside the same zone
  with verified transit/duration basis; NEVER moves locked anchors and NEVER fabricates
  time savings (missing basis -> `"未知"`).
- Never mutates input `trip` or `trip.json`.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

from geo_nav import haversine_km
from route_legs import effective_day_legs
from schema_model import normalize_trip
from time_calc import (
    compute_leg_deadline,
    compute_leg_deadlines,
    elapsed_minutes_utc,
    format_clock,
    parse_iso_date,
    parse_local_datetime,
    parse_timezone,
    resolve_stop_window,
    resolve_tz_info,
)

SCENARIOS: tuple[str, ...] = ("late", "rain", "queue", "optimize")

_OPTIONAL_STATUS_RE = re.compile(
    r"^(非必去|备选|可选|选做|虚线|optional)(?:$|[ （(：:/／，、·-])",
    re.IGNORECASE,
)
_OPTIONAL_TAG_RE = re.compile(r"(?i)^(非必去|可选|备选|选做|optional|bonus|stretch)$")
_SUNSET_RE = re.compile(
    r"(?i)(日落|夕阳|黄昏|落日|蓝调|日出|朝霞|黄金时刻|sunset|golden[\s_-]?hour|sunrise|blue[\s_-]?hour)"
)
_HOTEL_AIRPORT_RE = re.compile(
    r"(?i)(入住|退房|办理入住|酒店|青旅|民宿|胶囊|旅馆|check[\s_-]?in|check[\s_-]?out|"
    r"机场|航站楼|登机|值机|飞往|飞回|起飞|落地|末班|赴机场|airport|terminal|flight|departure|last[\s_-]?train|last[\s_-]?bus)"
)
_OUTDOOR_RE = re.compile(
    r"(?i)(公园|庭园|花园|御苑|河岸|海滨|海边|海滩|山|徒步|步道|观景台|露台|屋顶|大桥|桥|街拍|外景|"
    r"神社|寺|塔|湖|岛|江|码头|烟花|日落|日出|park|garden|beach|bridge|outdoor|street|shrine|hill|mountain)"
)
_INDOOR_RE = re.compile(
    r"(?i)(室内|博物馆|美术馆|商场|百货|地下|书店|咖啡|餐厅|拉面|动漫|商城|水族馆|展望厅|购物|"
    r"indoor|museum|mall|gallery|underground|cafe|station|department|bookstore|arcade)"
)
_RAIN_ALT_RE = re.compile(r"(?i)(雨|rain|天气|weather|室内|indoor|台风|typhoon|雪|snow)")
_QUEUE_ALT_RE = re.compile(r"(?i)(排队|queue|人多|限流|拥挤|错峰|跳过|替代|快速|整理券|skip|crowd|wait)")
_LATE_ALT_RE = re.compile(
    r"(?i)(晚|起晚|迟|延迟|延误|体力|困|省|跳过|缩减|精简|减压|弹性|late|delay|skip|short|tired)"
)

_PRIORITY_STRING_MAP: dict[str, float] = {
    "p0": 0.0,
    "critical": 0.0,
    "must": 0.5,
    "core": 0.5,
    "核心": 0.5,
    "p1": 1.0,
    "high": 1.0,
    "高": 1.0,
    "p2": 2.0,
    "medium": 2.0,
    "mid": 2.0,
    "normal": 2.0,
    "中": 2.0,
    "推荐": 2.0,
    "p3": 3.0,
    "low": 3.0,
    "低": 3.0,
    "次选": 3.0,
    "顺路": 3.0,
    "可选": 3.0,
    "非必去": 3.0,
    "p4": 4.0,
    "p5": 5.0,
    "lowest": 5.0,
    "最低": 5.0,
}

SAME_ZONE_RADIUS_KM = 2.5


def _prepare_trip(trip: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(trip, dict):
        raise ValueError("trip 必须是字典对象。")
    try:
        return normalize_trip(trip)
    except Exception:
        data = copy.deepcopy(trip)
        for d_idx, day in enumerate(data.get("days") or [], 1):
            if isinstance(day, dict):
                day.setdefault("day_id", f"d{d_idx}")
                for s_idx, stop in enumerate(day.get("stops") or [], 1):
                    if isinstance(stop, dict):
                        stop.setdefault("stop_id", f"d{d_idx}-s{s_idx:02d}")
                        stop["_index"] = s_idx
        return data


def _select_day(trip: dict[str, Any], day_id: str | None) -> tuple[int, dict[str, Any]]:
    days = [d for d in (trip.get("days") or []) if isinstance(d, dict)]
    if not days:
        raise ValueError("行程中没有任何日程（days[] 为空）。")
    if not day_id or not str(day_id).strip():
        return 1, days[0]
    wanted = str(day_id).strip()
    wanted_cf = wanted.casefold()
    for idx, day in enumerate(days, 1):
        did = str(day.get("day_id") or f"d{idx}").strip()
        if did == wanted or did.casefold() == wanted_cf:
            return idx, day
        if wanted_cf in (str(idx), f"d{idx}", f"day{idx}", f"day {idx}"):
            return idx, day
    raise ValueError(f"找不到指定日程 day_id={day_id!r}。")


def _stop_id(stop: dict[str, Any], day_id: str, idx: int) -> str:
    return str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{idx:02d}").strip()


def _resolve_stop_pos(stops: list[dict[str, Any]], day_id: str, ref: Any) -> int | None:
    if ref is None or str(ref).strip() == "":
        return None
    if type(ref) is int and 1 <= ref <= len(stops):
        return ref - 1
    key = str(ref).strip()
    key_cf = key.casefold()
    for i, stop in enumerate(stops):
        sid = _stop_id(stop, day_id, i + 1)
        if sid == key or sid.casefold() == key_cf:
            return i
    if key.isdigit():
        num = int(key)
        if 1 <= num <= len(stops):
            return num - 1
    for i, stop in enumerate(stops):
        if str(stop.get("name") or "").strip().casefold() == key_cf:
            return i
    return None


def _is_optional_stop(stop: dict[str, Any]) -> bool:
    opt = stop.get("optional")
    if opt is True:
        return True
    if opt is False:
        return False
    if isinstance(opt, str) and opt.strip():
        return True
    if stop.get("must_go") is False or stop.get("required") is False:
        return True
    tier = str(stop.get("tier") or "").strip().lower()
    if tier in ("optional", "bonus", "stretch", "p3", "p4", "非必去", "可选", "备选"):
        return True
    for tag in stop.get("tags") or []:
        if _OPTIONAL_TAG_RE.match(str(tag or "").strip()):
            return True
    status = str(stop.get("status") or "").strip()
    if status and _OPTIONAL_STATUS_RE.match(status):
        return True
    return False


def _priority_rank(stop: dict[str, Any]) -> tuple[float, str]:
    """Return (numeric_rank, display_label) where LARGER numeric_rank = LOWER priority (drop first).

    Follows P0/P1/P2/P3 convention: P0/1/high is highest priority (kept longest);
    P3/P4/low/larger int is lowest priority (dropped first).
    """
    raw = stop.get("priority")
    if raw is None or raw == "":
        raw = stop.get("priority_rank")
    if raw is None or raw == "":
        raw = stop.get("tier")
    if isinstance(raw, bool) or raw is None or str(raw).strip() == "":
        return 2.5, "未标优先级"
    if isinstance(raw, (int, float)):
        return float(raw), f"P{int(raw)}" if float(raw).is_integer() else str(raw)
    text = str(raw).strip()
    low = text.lower()
    if low in _PRIORITY_STRING_MAP:
        return _PRIORITY_STRING_MAP[low], text
    m = re.fullmatch(r"p\s*(\d+)", low)
    if m:
        return float(int(m.group(1))), text.upper()
    try:
        val = float(low)
        return val, text
    except ValueError:
        return 2.5, text


def _build_group_zone_map(day: dict[str, Any], stops: list[dict[str, Any]], day_id: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for g_idx, grp in enumerate(day.get("bottom_groups") or [], 1):
        if not isinstance(grp, dict):
            continue
        label = str(grp.get("short_title") or grp.get("title") or f"片区{g_idx}").strip()
        for pt in grp.get("points") or []:
            pos = _resolve_stop_pos(stops, day_id, pt)
            if pos is not None:
                sid = _stop_id(stops[pos], day_id, pos + 1)
                mapping.setdefault(sid, label)
    return mapping


def _stop_zone(stop: dict[str, Any], day: dict[str, Any], group_zones: dict[str, str], sid: str) -> str:
    for key in ("area", "district", "cluster", "neighborhood", "sub_area", "zone_name", "zone_label", "片区"):
        val = str(stop.get(key) or "").strip()
        if val:
            return val
    raw_zone = str(stop.get("zone") or "").strip()
    if raw_zone and parse_timezone(raw_zone, allow_iata=False) is None:
        return raw_zone
    if sid in group_zones:
        return group_zones[sid]
    city = str(stop.get("city") or "").strip()
    if city:
        return city
    day_city = str(day.get("city") or "").strip()
    return day_city.split("·")[0].strip() if day_city else ""


def _stops_same_zone(
    a: dict[str, Any],
    zone_a: str,
    b: dict[str, Any],
    zone_b: str,
) -> bool:
    if zone_a and zone_b:
        return zone_a.casefold() == zone_b.casefold()
    if _has_coords(a) and _has_coords(b):
        return haversine_km(float(a["lat"]), float(a["lon"]), float(b["lat"]), float(b["lon"])) <= SAME_ZONE_RADIUS_KM
    return False


def _has_coords(stop: dict[str, Any]) -> bool:
    lat, lon = stop.get("lat"), stop.get("lon")
    return (
        isinstance(lat, (int, float))
        and not isinstance(lat, bool)
        and isinstance(lon, (int, float))
        and not isinstance(lon, bool)
        and abs(float(lat)) <= 90
        and abs(float(lon)) <= 180
    )


def _stop_text_blob(stop: dict[str, Any]) -> str:
    parts = [
        stop.get("name"),
        stop.get("subtitle"),
        stop.get("status"),
        stop.get("highlight"),
        stop.get("deadline"),
        stop.get("action"),
        " ".join(str(t) for t in (stop.get("tags") or [])),
    ]
    return " ".join(str(p or "") for p in parts)


def _is_outdoor_stop(stop: dict[str, Any]) -> bool:
    if stop.get("indoor") is True:
        return False
    if stop.get("outdoor") is True:
        return True
    blob = _stop_text_blob(stop)
    has_out = bool(_OUTDOOR_RE.search(blob))
    has_in = bool(_INDOOR_RE.search(blob))
    return has_out and not has_in


def _verified_stay_minutes(stop: dict[str, Any], day: dict[str, Any]) -> tuple[int | None, str]:
    """Return (verified_minutes_or_None, basis_note). NEVER fabricates duration."""
    for key in ("stay_min", "dwell_min", "duration_min"):
        val = stop.get(key)
        if type(val) is int and val >= 0:
            return val, f"stop.{key}={val} 分钟"
        if isinstance(val, (list, tuple)) and len(val) == 2 and all(type(x) is int and x >= 0 for x in val):
            lo = min(val)
            return lo, f"stop.{key}={val[0]}–{val[1]} 分钟（按保守下界 {lo} 分钟）"
    if stop.get("start") and stop.get("end"):
        win = resolve_stop_window(stop, day)
        st, en = win.get("start"), win.get("end")
        if st and st.ok and en and en.ok:
            s_dt = st.utc_dt if st.utc_dt is not None else st.local_dt
            e_dt = en.utc_dt if en.utc_dt is not None else en.local_dt
            if s_dt is not None and e_dt is not None:
                mins = int(round(elapsed_minutes_utc(s_dt, e_dt)))
                if mins > 0:
                    return mins, f"起止时段 {stop.get('start')}–{stop.get('end')}（{mins} 分钟）"
    return None, ""


def _verified_leg_minutes(leg: dict[str, Any]) -> int | None:
    if "basis" in leg and not str(leg.get("basis") or "").strip():
        return None
    dur = leg.get("duration_min")
    if type(dur) is int and dur >= 0:
        return dur
    if isinstance(dur, (list, tuple)) and len(dur) == 2 and all(type(x) is int and x >= 0 for x in dur):
        return max(dur)
    return None


def _verified_leg_transfers(leg: dict[str, Any]) -> int | None:
    tr = leg.get("transfers")
    if type(tr) is int and tr >= 0:
        return tr
    tr2 = leg.get("transfer_count")
    if type(tr2) is int and tr2 >= 0:
        return tr2
    mode = str(leg.get("mode") or "").strip().lower()
    if mode in ("walk", "walking", "步行", "taxi", "drive", "car", "bike"):
        return 0
    return None


def _classify_locks(
    day: dict[str, Any],
    stops: list[dict[str, Any]],
    legs: list[dict[str, Any]],
    day_id: str,
) -> tuple[dict[str, list[str]], dict[str, list[str]], list[dict[str, Any]]]:
    """Return (drop_locks_by_sid, move_locks_by_sid, locked_legs).

    - `drop_locks`: every reason a stop CANNOT be dropped in late/rain/queue scenarios
      (includes hard anchors AND mandatory `not optional` stops).
    - `move_locks`: hard anchor reasons a stop CANNOT be reordered in `optimize`
      (booked legs, last-transit, booking_ids, deadline, hard_end, min_dwell_min,
      sunset/golden-hour, hotel check-in / airport departure, explicit fixed_order/locked).
    """
    drop_locks: dict[str, list[str]] = {}
    move_locks: dict[str, list[str]] = {}
    locked_legs: list[dict[str, Any]] = []

    booked_sids: set[str] = set()
    last_transit_sids: set[str] = set()
    for leg in legs:
        if not isinstance(leg, dict):
            continue
        fr_pos = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
        to_pos = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
        fr_sid = _stop_id(stops[fr_pos], day_id, fr_pos + 1) if fr_pos is not None else ""
        to_sid = _stop_id(stops[to_pos], day_id, to_pos + 1) if to_pos is not None else ""
        is_booked = (
            str(leg.get("anchor_kind") or "").strip().lower() == "booked"
            or bool(leg.get("arrive_by_hard") or leg.get("deadline_iso"))
        )
        has_last = bool(leg.get("last_departure") or leg.get("last_service"))
        if is_booked:
            if to_sid:
                booked_sids.add(to_sid)
            locked_legs.append(leg)
        if has_last:
            if fr_sid:
                last_transit_sids.add(fr_sid)
            if to_sid:
                last_transit_sids.add(to_sid)
            if not is_booked:
                locked_legs.append(leg)

    for idx, stop in enumerate(stops, 1):
        sid = _stop_id(stop, day_id, idx)
        hard: list[str] = []
        if sid in booked_sids:
            hard.append("booked_leg")
        if sid in last_transit_sids:
            hard.append("last_transit")
        if isinstance(stop.get("booking_ids"), list) and len(stop["booking_ids"]) > 0:
            hard.append("booking_ids")
        if any(str(stop.get(k) or "").strip() for k in ("deadline", "deadline_iso", "arrive_by_hard", "latest_arrive")):
            hard.append("deadline")
        hard_end = stop.get("hard_end")
        if hard_end is True or (isinstance(hard_end, str) and hard_end.strip()):
            hard.append("hard_end")
        min_dwell = stop.get("min_dwell_min")
        if type(min_dwell) is int and min_dwell > 0:
            hard.append("min_dwell_min")
        blob = _stop_text_blob(stop)
        if _SUNSET_RE.search(blob):
            hard.append("sunset_window")
        if (
            stop.get("stay_id")
            or stop.get("is_stay")
            or stop.get("flight_id")
            or stop.get("iata")
            or _HOTEL_AIRPORT_RE.search(
                " ".join(str(stop.get(k) or "") for k in ("name", "subtitle", "status", "deadline"))
            )
        ):
            hard.append("hotel_or_airport")
        if stop.get("locked") is True or stop.get("fixed_order") is True:
            hard.append("explicit_locked")

        move_locks[sid] = list(dict.fromkeys(hard))
        d_reasons = list(move_locks[sid])
        if not _is_optional_stop(stop):
            d_reasons.append("mandatory")
        drop_locks[sid] = list(dict.fromkeys(d_reasons))

    return drop_locks, move_locks, locked_legs


# ---------------------------------------------------------------------------
# v5.0 shared hard-anchor model (used by route_advice, recheck and transit_calc)
# ---------------------------------------------------------------------------
#
# Four DISTINCT semantics are kept apart on purpose (never collapsed into one flag):
#   no_drop          -> the stop must not be skipped (hard anchors + mandatory "必去").
#   no_move          -> the stop must not be reordered / postponed (hard anchors only).
#   earliest_depart  -> the stop must not be LEFT before this instant (`hard_end`,
#                       `min_dwell_min`).  This is NOT a queue cutoff and never endangers.
#   latest_arrive    -> the stop must be REACHED by this instant (booked/target
#                       `arrive_by`, booking start, explicit deadline clock).
# A per-leg cutoff `latest_depart` = min(booking back-calc, last_departure) is derived for
# the origin of each constrained leg.

ANCHOR_SEMANTICS: tuple[str, ...] = ("no_drop", "no_move", "earliest_depart", "latest_arrive")
_CLOCK_IN_TEXT_RE = re.compile(r"(?<!\d)((?:[01]?\d|2[0-3]):[0-5]\d)(?!\d)")


def _day_ref(day: dict[str, Any]) -> tuple[date, bool]:
    parsed = parse_iso_date(day.get("date"))
    return (parsed or date(2026, 1, 1)), parsed is None


def _stop_tz(stop: dict[str, Any], day: dict[str, Any]):
    _, tbd = _day_ref(day)
    if tbd:
        return None
    tz, _ = resolve_tz_info(stop.get("zone") or day.get("zone"), iata=stop.get("iata"))
    return tz


def _cmp_dt(res: Any) -> datetime | None:
    if res is None or not getattr(res, "ok", False):
        return None
    return res.utc_dt if res.utc_dt is not None else res.local_dt


def _resolve_clock(text: Any, day: dict[str, Any], stop: dict[str, Any] | None = None, tz_value: Any = None) -> datetime | None:
    """Resolve a clock/ISO string on the day's calendar: aware UTC when dated, floating naive on TBD."""
    raw = str(text or "").strip()
    if not raw:
        return None
    ref_day, tbd = _day_ref(day)
    if tbd:
        tz = None
    elif tz_value not in (None, ""):
        tz, _ = resolve_tz_info(tz_value)
    else:
        tz = _stop_tz(stop or {}, day)
    return _cmp_dt(parse_local_datetime(raw, tz, default_date=ref_day))


def _align(a: datetime, b: datetime) -> tuple[datetime, datetime]:
    if (a.tzinfo is None) != (b.tzinfo is None):
        return a.replace(tzinfo=None), b.replace(tzinfo=None)
    return a, b


def _minutes_between(a: datetime | None, b: datetime | None) -> int | None:
    """Signed real minutes b - a (None when either side unknown)."""
    if a is None or b is None:
        return None
    x, y = _align(a, b)
    return int(round(elapsed_minutes_utc(x, y)))


def _clock_label(dt: datetime | None, day: dict[str, Any], stop: dict[str, Any] | None = None) -> str:
    if dt is None:
        return ""
    ref_day, tbd = _day_ref(day)
    tz = _stop_tz(stop or {}, day)
    local = dt.astimezone(tz) if (tz is not None and dt.tzinfo is not None) else dt
    return format_clock(local, ref_day)


def _instant_json(dt: datetime | None, day: dict[str, Any], stop: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if dt is None:
        return None
    _, tbd = _day_ref(day)
    utc = ""
    if not tbd and dt.tzinfo is not None:
        utc = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"local": _clock_label(dt, day, stop), "utc": utc, "is_tbd_date": tbd}


def _planned_start(stop: dict[str, Any], day: dict[str, Any]) -> datetime | None:
    if not stop.get("start"):
        return None
    return _cmp_dt(resolve_stop_window(stop, day).get("start"))


def _planned_depart(stop: dict[str, Any], day: dict[str, Any]) -> datetime | None:
    """Planned time of leaving the stop: `end`, else start + verified duration."""
    win = resolve_stop_window(stop, day)
    end_dt = win.get("planned_end_dt")
    start_dt = _cmp_dt(win.get("start"))
    if end_dt is not None and start_dt is not None:
        a, b = _align(start_dt, end_dt)
        if b < a:  # cross-midnight end written as bare clock
            end_dt = end_dt + timedelta(days=1)
    if end_dt is not None:
        return end_dt
    if start_dt is not None:
        for key in ("stay_min", "dwell_min", "duration_min"):
            val = stop.get(key)
            if type(val) is int and val >= 0:
                return start_dt + timedelta(minutes=val)
    return None


def _leg_upper_minutes(leg: dict[str, Any]) -> int | None:
    return _verified_leg_minutes(leg)


def _leg_constraints(
    leg: dict[str, Any],
    day: dict[str, Any],
    fr_stop: dict[str, Any],
    to_stop: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return separated HARD and SOFT constraints for ONE leg.

    P0-A1: Soft target (`arrive_by` with `anchor_kind="target"` or omitted) is NEVER merged
    into hard constraints (`booked`, `last_departure`, structured `deadline_iso`/`arrive_by_hard`)
    before picking the earliest hard cutoff.
    P0-A2: An unverified hard constraint (e.g., missing/empty `basis`, missing duration/buffer/tz)
    is preserved with `unverified=True` and `dt=None` so callers fail closed instead of falling
    back to a later cutoff.
    """
    day_city = str(day.get("city") or "")
    hard_options: list[dict[str, Any]] = []
    soft_options: list[dict[str, Any]] = []

    if any(k in leg for k in ("arrive_by", "arrive_by_hard", "deadline_iso", "anchor_label", "anchor_kind")):
        dls = compute_leg_deadlines(
            leg,
            day,
            (str(fr_stop.get("city") or day_city), str(to_stop.get("city") or day_city)),
            (fr_stop, to_stop),
            str(leg.get("mode") or ""),
        )
        for dl in dls:
            raw_kind = str(dl.get("anchor_kind") or "").strip().lower()
            is_hard_dl = raw_kind == "booked"
            if dl.get("status") == "calculated" and dl.get("latest"):
                latest_dt = (
                    _cmp_dt(parse_local_datetime(dl["latest_iso"]))
                    if dl.get("latest_iso")
                    else _resolve_clock(dl["latest"], day)
                )
                if latest_dt is not None:
                    upper = _leg_upper_minutes(leg) or 0
                    buf = leg.get("buffer_min") if type(leg.get("buffer_min")) is int else 0
                    arrive_dt = latest_dt + timedelta(minutes=upper + buf)
                    entry = {
                        "dt": latest_dt,
                        "kind": "booked" if is_hard_dl else "target",
                        "is_hard": is_hard_dl,
                        "unverified": False,
                        "missing": [],
                        "source": "route_leg_deadline",
                        "anchor_label": dl.get("anchor_label"),
                        "arrive_by": dl.get("arrive_by"),
                        "display": dl.get("display"),
                        "explanation": dl.get("explanation"),
                        "arrive_dt": arrive_dt,
                    }
                    if is_hard_dl:
                        hard_options.append(entry)
                    else:
                        soft_options.append(entry)
                elif is_hard_dl:
                    hard_options.append({
                        "dt": None,
                        "kind": "booked",
                        "is_hard": True,
                        "unverified": True,
                        "missing": list(dl.get("missing") or ["有效时刻或时区"]),
                        "source": "route_leg_deadline",
                        "anchor_label": dl.get("anchor_label") or "",
                        "arrive_by": dl.get("arrive_by") or "",
                        "display": "最晚离开未知",
                        "explanation": dl.get("explanation") or "硬预约路段缺少有效时刻依据，最晚离开未知",
                        "arrive_dt": None,
                    })
            elif is_hard_dl:
                hard_options.append({
                    "dt": None,
                    "kind": "booked",
                    "is_hard": True,
                    "unverified": True,
                    "missing": list(dl.get("missing") or ["耗时与缓冲的依据"]),
                    "source": "route_leg_deadline",
                    "anchor_label": dl.get("anchor_label") or "",
                    "arrive_by": dl.get("arrive_by") or "",
                    "display": "最晚离开未知",
                    "explanation": dl.get("explanation") or "硬预约路段缺少耗时/缓冲/依据，最晚离开未知",
                    "arrive_dt": None,
                })

    last_raw = leg.get("last_departure") or leg.get("last_service")
    if last_raw:
        tz_value = leg.get("origin_zone") or fr_stop.get("zone") or day.get("zone")
        last_dt = _resolve_clock(last_raw, day, fr_stop, tz_value=tz_value)
        label = f"末班车 {leg.get('line') or leg.get('mode') or ''}".strip()
        if last_dt is not None:
            hard_options.append({
                "dt": last_dt,
                "kind": "last_departure",
                "is_hard": True,
                "unverified": False,
                "missing": [],
                "source": "last_departure",
                "anchor_label": label,
                "arrive_by": "",
                "display": "",
                "explanation": "",
                "arrive_dt": None,
            })
        else:
            hard_options.append({
                "dt": None,
                "kind": "last_departure",
                "is_hard": True,
                "unverified": True,
                "missing": ["有效末班车时刻或时区"],
                "source": "last_departure",
                "anchor_label": label,
                "arrive_by": "",
                "display": "最晚离开未知",
                "explanation": f"{label} 缺少可解析时刻或时区，最晚离开未知",
                "arrive_dt": None,
            })

    out: list[dict[str, Any]] = []
    if hard_options:
        hard_kinds = [o["kind"] for o in hard_options]
        unverified_hard = [o for o in hard_options if o.get("unverified") or o.get("dt") is None]
        verified_hard = [o for o in hard_options if not o.get("unverified") and o.get("dt") is not None]
        for uh in unverified_hard:
            rec = dict(uh)
            rec["candidates"] = list(hard_kinds)
            out.append(rec)
        if verified_hard:
            best_hard = verified_hard[0]
            for opt in verified_hard[1:]:
                a, b = _align(opt["dt"], best_hard["dt"])
                if a < b:
                    best_hard = opt
            rec = dict(best_hard)
            if rec.get("arrive_dt") is None:
                rec["arrive_dt"] = next((o.get("arrive_dt") for o in verified_hard if o.get("arrive_dt") is not None), None)
            rec["candidates"] = list(hard_kinds)
            out.append(rec)
    if soft_options:
        best_soft = soft_options[0]
        for opt in soft_options[1:]:
            a, b = _align(opt["dt"], best_soft["dt"])
            if a < b:
                best_soft = opt
        rec = dict(best_soft)
        rec["candidates"] = [o["kind"] for o in soft_options]
        out.append(rec)
    return out


def _leg_cutoff(
    leg: dict[str, Any],
    day: dict[str, Any],
    fr_stop: dict[str, Any],
    to_stop: dict[str, Any],
) -> dict[str, Any] | None:
    """Latest departure for ONE leg: earliest HARD constraint if any hard exists, else earliest soft."""
    constraints = _leg_constraints(leg, day, fr_stop, to_stop)
    if not constraints:
        return None
    hard = [c for c in constraints if c.get("is_hard")]
    if hard:
        return hard[0]
    return constraints[0]


def _parse_structured_deadline(stop: dict[str, Any], day: dict[str, Any]) -> tuple[datetime | None, bool]:
    """Parse ONLY structured hard arrival deadline fields (`deadline_iso`, `arrive_by_hard`, `latest_arrive`).

    P0-A3: Free-text `stop.deadline` (e.g. "05:30 机场首班快线...") is DISPLAY-ONLY and NEVER
    regex-parsed as an arrival deadline.
    Returns ``(resolved_dt, is_unverified)``.
    """
    for key in ("deadline_iso", "arrive_by_hard", "latest_arrive"):
        raw = stop.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        dt = _resolve_clock(text, day, stop)
        if dt is not None:
            return dt, False
        return None, True
    return None, False


def _anchor_core(day: dict[str, Any], day_id: str | None = None) -> dict[str, Any]:
    """Internal anchor model with comparable datetimes (see `build_anchor_model`)."""
    stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
    did = str(day_id or day.get("day_id") or "d1")
    legs = effective_day_legs(day)
    drop_locks, move_locks, _ = _classify_locks(day, stops, legs, did)

    rows: list[dict[str, Any]] = []
    for pos, stop in enumerate(stops):
        sid = _stop_id(stop, did, pos + 1)
        win = resolve_stop_window(stop, day)
        earliest = None
        if win.get("required_leave_reason") in ("hard_end", "min_dwell_min") and win.get("required_leave_dt") is not None:
            earliest = {"dt": win["required_leave_dt"], "reason": win["required_leave_reason"]}
        rows.append({
            "pos": pos,
            "stop": stop,
            "stop_id": sid,
            "name": str(stop.get("name") or sid),
            "no_drop": list(drop_locks.get(sid, [])),
            "no_move": list(move_locks.get(sid, [])),
            "must": not _is_optional_stop(stop),
            "earliest_depart": earliest,
            "latest_arrive": None,
            "latest_depart": None,
        })

    events: list[dict[str, Any]] = []
    # Index direct effective legs by destination pos so stop-level booking/deadline cutoffs
    # can also project back to the incoming leg's departure stop.
    incoming_legs_by_to: dict[int, list[tuple[int, dict[str, Any]]]] = {}
    for leg in legs:
        if not isinstance(leg, dict) or leg.get("_page_only"):
            continue
        fp = _resolve_stop_pos(stops, did, leg.get("from_stop_id") or leg.get("from"))
        tp = _resolve_stop_pos(stops, did, leg.get("to_stop_id") or leg.get("to"))
        if fp is None or tp is None or fp == tp:
            continue
        incoming_legs_by_to.setdefault(tp, []).append((fp, leg))
        for cut in _leg_constraints(leg, day, stops[fp], stops[tp]):
            row_from = rows[fp]
            is_hard = bool(cut.get("is_hard"))
            is_unverified = bool(cut.get("unverified") or cut.get("dt") is None)
            if not is_unverified:
                prev = row_from["latest_depart"]
                prev_hard = bool(prev.get("is_hard")) if isinstance(prev, dict) else False
                if (
                    prev is None
                    or (is_hard and not prev_hard)
                    or (is_hard == prev_hard and _align(cut["dt"], prev["dt"])[0] < _align(cut["dt"], prev["dt"])[1])
                ):
                    row_from["latest_depart"] = {**cut, "to_stop_id": rows[tp]["stop_id"], "leg": leg}
                if cut.get("arrive_dt") is not None and cut["kind"] in ("booked", "target"):
                    prev_la = rows[tp]["latest_arrive"]
                    prev_la_hard = bool(prev_la.get("is_hard")) if isinstance(prev_la, dict) else False
                    if (
                        prev_la is None
                        or (is_hard and not prev_la_hard)
                        or (is_hard == prev_la_hard and _align(cut["arrive_dt"], prev_la["dt"])[0] < _align(cut["arrive_dt"], prev_la["dt"])[1])
                    ):
                        rows[tp]["latest_arrive"] = {
                            "dt": cut["arrive_dt"],
                            "kind": cut["kind"],
                            "is_hard": is_hard,
                            "source": "route_leg",
                        }
            planned = _planned_depart(stops[fp], day)
            events.append({
                "pos": tp,
                "origin_pos": fp,
                "stop_id": rows[tp]["stop_id"],
                "origin_stop_id": row_from["stop_id"],
                "kind": cut["kind"],
                "is_hard": is_hard,
                "unverified": is_unverified,
                "cutoff_dt": cut["dt"],
                "planned_dt": planned,
                "slack_min": None if is_unverified else _minutes_between(planned, cut["dt"]),
                "arrive_dt": cut.get("arrive_dt"),
                "resets": cut["kind"] == "booked",
                "leg": leg,
                "detail": cut,
            })

    # P0-05 / P0-A2 / P0-A3: NEVER let leg-level constraints (e.g. a later last_departure) mask
    # independent stop-level booking_start / structured deadline constraints. Free-text `deadline`
    # is display-only and never parsed into arrival cutoffs.
    for row in rows:
        stop = row["stop"]
        stop_constraints: list[tuple[datetime | None, str, bool]] = []
        if isinstance(stop.get("booking_ids"), list) and stop["booking_ids"] and stop.get("start"):
            bk_dt = _planned_start(stop, day)
            if bk_dt is not None:
                stop_constraints.append((bk_dt, "booking_start", False))
        dl_dt, dl_unverified = _parse_structured_deadline(stop, day)
        if dl_dt is not None:
            stop_constraints.append((dl_dt, "deadline", False))
        elif dl_unverified:
            stop_constraints.append((None, "deadline", True))
        if not stop_constraints:
            continue

        for la_dt, kind, st_unverified in stop_constraints:
            if st_unverified or la_dt is None:
                events.append({
                    "pos": row["pos"],
                    "origin_pos": None,
                    "stop_id": row["stop_id"],
                    "origin_stop_id": "",
                    "kind": kind,
                    "is_hard": True,
                    "unverified": True,
                    "cutoff_dt": None,
                    "planned_dt": _planned_start(stop, day),
                    "slack_min": None,
                    "arrive_dt": None,
                    "resets": False,
                    "leg": None,
                    "detail": {"anchor_label": row["name"], "display": "最晚离开未知", "unverified": True},
                })
                continue

            prev_la = row["latest_arrive"]
            prev_la_hard = bool(prev_la.get("is_hard")) if isinstance(prev_la, dict) else False
            if (
                prev_la is None
                or not prev_la_hard
                or _align(la_dt, prev_la["dt"])[0] < _align(la_dt, prev_la["dt"])[1]
            ):
                row["latest_arrive"] = {"dt": la_dt, "kind": kind, "is_hard": True, "source": "stop"}

            # Project back to incoming leg's departure stop if duration is verified
            projected_any = False
            for fp, leg in incoming_legs_by_to.get(row["pos"], ()):
                dur = _verified_leg_minutes(leg)
                if dur is None:
                    if "basis" in leg and not str(leg.get("basis") or "").strip():
                        row_from = rows[fp]
                        events.append({
                            "pos": row["pos"],
                            "origin_pos": fp,
                            "stop_id": row["stop_id"],
                            "origin_stop_id": row_from["stop_id"],
                            "kind": kind,
                            "is_hard": True,
                            "unverified": True,
                            "cutoff_dt": None,
                            "planned_dt": _planned_depart(stops[fp], day),
                            "slack_min": None,
                            "arrive_dt": la_dt,
                            "resets": kind == "booking_start",
                            "leg": leg,
                            "detail": {
                                "source": "stop_backcalc",
                                "anchor_label": row["name"],
                                "arrive_by": _clock_label(la_dt, day, stop),
                                "display": "最晚离开未知",
                                "explanation": f"赶往「{row['name']}」路段缺少核实依据（basis 为空），最晚离开未知",
                                "unverified": True,
                                "candidates": [kind],
                            },
                        })
                        projected_any = True
                    continue
                buf = leg.get("buffer_min") if type(leg.get("buffer_min")) is int and leg.get("buffer_min") >= 0 else 0
                proj_dt = la_dt - timedelta(minutes=dur + buf)
                row_from = rows[fp]
                prev_ld = row_from["latest_depart"]
                prev_ld_hard = bool(prev_ld.get("is_hard")) if isinstance(prev_ld, dict) else False
                if (
                    prev_ld is None
                    or not prev_ld_hard
                    or _align(proj_dt, prev_ld["dt"])[0] < _align(proj_dt, prev_ld["dt"])[1]
                ):
                    row_from["latest_depart"] = {
                        "dt": proj_dt,
                        "kind": kind,
                        "is_hard": True,
                        "unverified": False,
                        "source": "stop_backcalc",
                        "anchor_label": row["name"],
                        "arrive_by": _clock_label(la_dt, day, stop),
                        "display": f"最晚 {_clock_label(proj_dt, day, stops[fp])} 离开",
                        "explanation": f"按「{row['name']}」{_clock_label(la_dt, day, stop)} 倒推路程 {dur} 分钟 + 缓冲 {buf} 分钟",
                        "arrive_dt": la_dt,
                        "candidates": [kind],
                        "to_stop_id": row["stop_id"],
                        "leg": leg,
                    }
                planned_dep = _planned_depart(stops[fp], day)
                events.append({
                    "pos": row["pos"],
                    "origin_pos": fp,
                    "stop_id": row["stop_id"],
                    "origin_stop_id": row_from["stop_id"],
                    "kind": kind,
                    "is_hard": True,
                    "unverified": False,
                    "cutoff_dt": proj_dt,
                    "planned_dt": planned_dep,
                    "slack_min": _minutes_between(planned_dep, proj_dt),
                    "arrive_dt": la_dt,
                    "resets": kind == "booking_start",
                    "leg": leg,
                    "detail": {
                        "source": "stop_backcalc",
                        "anchor_label": row["name"],
                        "arrive_by": _clock_label(la_dt, day, stop),
                        "display": f"最晚 {_clock_label(proj_dt, day, stops[fp])} 离开",
                        "explanation": f"按「{row['name']}」{_clock_label(la_dt, day, stop)} 倒推路程 {dur} 分钟 + 缓冲 {buf} 分钟",
                        "candidates": [kind],
                    },
                })
                projected_any = True

            if not projected_any:
                planned = _planned_start(stop, day)
                events.append({
                    "pos": row["pos"],
                    "origin_pos": None,
                    "stop_id": row["stop_id"],
                    "origin_stop_id": "",
                    "kind": kind,
                    "is_hard": True,
                    "unverified": False,
                    "cutoff_dt": la_dt,
                    "planned_dt": planned,
                    "slack_min": _minutes_between(planned, la_dt),
                    "arrive_dt": la_dt,
                    "resets": kind == "booking_start",
                    "leg": None,
                    "detail": {"anchor_label": row["name"], "display": f"需于 {_clock_label(la_dt, day, stop)} 前抵达「{row['name']}」"},
                })

    def _ev_sort_key(e: dict[str, Any]) -> tuple[Any, ...]:
        hard_prio = 0 if e.get("is_hard") else 1
        unv_prio = 0 if e.get("unverified") else 1
        dt = e.get("cutoff_dt")
        ts = dt.astimezone(timezone.utc).timestamp() if (dt is not None and dt.tzinfo is not None) else (
            dt.replace(tzinfo=timezone.utc).timestamp() if dt is not None else float("-inf")
        )
        # Prefer explicit route_leg_deadline before stop_backcalc on exact ties
        src = (e.get("detail") or {}).get("source") or ""
        prio = 0 if src in ("route_leg_deadline", "last_departure") else 1
        return (e["pos"], hard_prio, unv_prio, ts, prio, e["origin_pos"] if e["origin_pos"] is not None else -1)

    events.sort(key=_ev_sort_key)
    return {"day_id": did, "stops": stops, "legs": legs, "rows": rows, "events": events}


def build_anchor_model(day: dict[str, Any], *, day_id: str | None = None) -> dict[str, Any]:
    """Public JSON-safe hard-anchor model for one (normalized) day.

    Returns ``{"day_id", "stops": [{stop_id, pos, name, must, no_drop, no_move,
    earliest_depart, latest_arrive, latest_depart}], "events": [...]}``. Instants are
    ``{"local", "utc", "is_tbd_date"}`` (``utc`` empty on TBD dates).
    """
    core = _anchor_core(day, day_id)
    out_rows = []
    for row in core["rows"]:
        stop = row["stop"]
        ed = row["earliest_depart"]
        la = row["latest_arrive"]
        ld = row["latest_depart"]
        out_rows.append({
            "stop_id": row["stop_id"],
            "pos": row["pos"],
            "name": row["name"],
            "must": row["must"],
            "no_drop": row["no_drop"],
            "no_move": row["no_move"],
            "earliest_depart": ({**_instant_json(ed["dt"], day, stop), "reason": ed["reason"]} if ed else None),
            "latest_arrive": ({**_instant_json(la["dt"], day, stop), "kind": la["kind"]} if la else None),
            "latest_depart": (
                {**_instant_json(ld["dt"], day, stop), "kind": ld["kind"], "to_stop_id": ld["to_stop_id"]} if ld else None
            ),
        })
    out_events = [
        {
            "stop_id": e["stop_id"],
            "origin_stop_id": e["origin_stop_id"],
            "kind": e["kind"],
            "cutoff": _instant_json(e["cutoff_dt"], day),
            "slack_min": e["slack_min"],
            "resets": e["resets"],
        }
        for e in core["events"]
    ]
    return {"day_id": core["day_id"], "semantics": list(ANCHOR_SEMANTICS), "stops": out_rows, "events": out_events}


def stop_lock_verdict(day: dict[str, Any], stop_ref: Any, *, day_id: str | None = None) -> dict[str, Any]:
    """What may be suggested for ONE stop: {can_skip, can_postpone, no_drop, no_move}."""
    core = _anchor_core(day, day_id)
    pos = _resolve_stop_pos(core["stops"], core["day_id"], stop_ref)
    if pos is None:
        return {"found": False, "can_skip": False, "can_postpone": False, "no_drop": [], "no_move": []}
    row = core["rows"][pos]
    return {
        "found": True,
        "stop_id": row["stop_id"],
        "can_skip": not row["no_drop"],
        "can_postpone": not row["no_move"],
        "no_drop": row["no_drop"],
        "no_move": row["no_move"],
    }


def _lookup_bridge(
    day: dict[str, Any],
    stops: list[dict[str, Any]],
    legs: list[dict[str, Any]],
    day_id: str,
    a_pos: int,
    b_pos: int,
) -> tuple[int | None, str, dict[str, Any] | None]:
    """Find verified transit minutes (+buffer) for a direct bridge a -> b after a drop."""
    a_sid = _stop_id(stops[a_pos], day_id, a_pos + 1)
    b_sid = _stop_id(stops[b_pos], day_id, b_pos + 1)
    pools: list[tuple[str, list[Any]]] = [
        ("bypass_legs", [l for l in (day.get("bypass_legs") or []) if isinstance(l, dict)]),
        ("route_legs", [l for l in legs if isinstance(l, dict) and not l.get("_page_only")]),
    ]
    for label, pool in pools:
        for leg in pool:
            fp = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
            tp = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
            if fp == a_pos and tp == b_pos:
                mins = _verified_leg_minutes(leg)
                if mins is None:
                    continue
                buf = leg.get("buffer_min") if type(leg.get("buffer_min")) is int and leg.get("buffer_min") >= 0 else 0
                return mins + buf, f"{label} {a_sid}→{b_sid} {mins} 分钟" + (f" + 缓冲 {buf} 分钟" if buf else ""), leg
    matrix = day.get("transit_matrix") if isinstance(day.get("transit_matrix"), dict) else {}
    for sep in ("->", "→", "__", ":"):
        row = matrix.get(f"{a_sid}{sep}{b_sid}")
        if isinstance(row, dict):
            mins = _verified_leg_minutes(row)
            if mins is not None:
                return mins, f"transit_matrix {a_sid}→{b_sid} {mins} 分钟", row
    return None, "", None


def _run_saving(
    day: dict[str, Any],
    stops: list[dict[str, Any]],
    legs: list[dict[str, Any]],
    day_id: str,
    run: list[int],
    dropped: set[int],
) -> dict[str, Any]:
    """Net minutes saved by skipping one consecutive run of stops (bridge-aware, never guessed)."""
    first, last = run[0], run[-1]
    prev_pos = next((p for p in range(first - 1, -1, -1) if p not in dropped), None)
    next_pos = next((p for p in range(last + 1, len(stops)) if p not in dropped), None)
    names = "、".join(str(stops[p].get("name") or "") for p in run)
    if prev_pos is None:
        return {"saved": None, "basis": f"跳过「{names}」前无已知出发站，桥接耗时未知", "bridge": None}
    prev_dep = _planned_depart(stops[prev_pos], day)
    if next_pos is None:
        end_dt = _planned_depart(stops[last], day)
        gap = _minutes_between(prev_dep, end_dt)
        if gap is None:
            return {"saved": None, "basis": f"「{names}」缺少计划起止时刻，节省时长未知", "bridge": None}
        return {"saved": max(0, gap), "basis": f"跳过当天末段「{names}」，原计划占用 {gap} 分钟", "bridge": None}
    bridge_min, bridge_basis, bridge_leg = _lookup_bridge(day, stops, legs, day_id, prev_pos, next_pos)
    a_sid = _stop_id(stops[prev_pos], day_id, prev_pos + 1)
    b_sid = _stop_id(stops[next_pos], day_id, next_pos + 1)
    if bridge_min is None:
        return {
            "saved": None,
            "basis": f"缺少 {a_sid}→{b_sid} 的桥接路段依据（可在 days[].bypass_legs[] 补充），净节省与能否追回均未知",
            "bridge": None,
        }
    next_start = _planned_start(stops[next_pos], day)
    gap = _minutes_between(prev_dep, next_start)
    if gap is not None:
        saved = max(0, gap - bridge_min)
        return {
            "saved": saved,
            "basis": f"原计划 {a_sid} 离开→{b_sid} 开始共 {gap} 分钟 − 桥接 {bridge_basis} = {saved} 分钟",
            "bridge": {"from_stop_id": a_sid, "to_stop_id": b_sid, "minutes": bridge_min},
        }
    # Fallback: verified legs + stays when schedule clocks are missing
    total = 0
    chain = [prev_pos, *run, next_pos]
    for a, b in zip(chain, chain[1:]):
        m, _, _ = _lookup_bridge(day, stops, legs, day_id, a, b)
        if m is None:
            return {"saved": None, "basis": f"{a_sid}→{b_sid} 原路线缺少已核实耗时，净节省未知", "bridge": None}
        total += m
    for p in run:
        stay, _ = _verified_stay_minutes(stops[p], day)
        if stay is None:
            return {"saved": None, "basis": f"「{stops[p].get('name')}」缺少停留时长依据，净节省未知", "bridge": None}
        total += stay
    saved = max(0, total - bridge_min)
    return {
        "saved": saved,
        "basis": f"原路线已核实耗时 {total} 分钟 − 桥接 {bridge_basis} = {saved} 分钟",
        "bridge": {"from_stop_id": a_sid, "to_stop_id": b_sid, "minutes": bridge_min},
    }


def _runs(positions: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for p in sorted(positions):
        if out and out[-1][-1] == p - 1:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def _day_alternatives(day: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    day_id = str(day.get("day_id") or "d1")
    for idx, alt in enumerate(day.get("alternatives") or [], 1):
        if not isinstance(alt, dict):
            continue
        rows.append({
            "option_id": str(alt.get("option_id") or alt.get("id") or f"{day_id}-alt{idx:02d}"),
            "when": str(alt.get("when") or ""),
            "replace": str(alt.get("replace") or ""),
            "route": str(alt.get("route") or ""),
            "plan": str(alt.get("plan") or ""),
        })
    return rows


def _match_alternatives(
    day: dict[str, Any],
    *,
    scenario: str,
    target_stop_names: list[str],
) -> list[dict[str, Any]]:
    alts = _day_alternatives(day)
    if not alts:
        return []
    pat = {"rain": _RAIN_ALT_RE, "queue": _QUEUE_ALT_RE, "late": _LATE_ALT_RE}.get(scenario)
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, alt in enumerate(alts):
        hay = " ".join((alt["when"], alt["replace"], alt["route"], alt["plan"]))
        score = 0
        if pat is not None and pat.search(hay):
            score += 2
        if any(name and name in hay for name in target_stop_names):
            score += 3
        if score > 0:
            scored.append((-score, idx, alt))
    scored.sort()
    return [row for _, _, row in scored]


def _event_applies(ev: dict[str, Any], from_pos: int) -> bool:
    if ev["origin_pos"] is not None:
        return ev["origin_pos"] >= from_pos
    return ev["pos"] >= from_pos


def _compute_next_latest_departure(
    day: dict[str, Any],
    stops: list[dict[str, Any]],
    legs: list[dict[str, Any]],
    remaining_positions: list[int],
    kept_set: set[str],
    day_id: str,
    *,
    core: dict[str, Any] | None = None,
    target_event: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Latest-departure red line for the next (or the endangered) hard anchor.

    Same-leg cutoff = min(booking back-calc, last_departure). When the origin of the
    constrained leg was dropped, the cutoff is recomputed from the bridge leg; without
    bridge evidence it is reported as "未知" (never the stale origin cutoff).
    """
    core = core or _anchor_core(day, day_id)
    from_pos = remaining_positions[0] if remaining_positions else 0
    dropped = {p for p in remaining_positions if _stop_id(stops[p], day_id, p + 1) not in kept_set}
    ev = target_event
    # P0-A2: if ANY applicable hard constraint is unverified (e.g. missing/empty basis),
    # fail closed and report "未知" rather than falling back to a later cutoff.
    unverified_hard = next(
        (
            cand for cand in core["events"]
            if cand.get("is_hard")
            and (cand.get("unverified") or cand.get("cutoff_dt") is None)
            and _event_applies(cand, from_pos)
            and cand["pos"] not in dropped
        ),
        None,
    )
    if unverified_hard is not None and (ev is None or ev.get("unverified") or ev.get("cutoff_dt") is None or unverified_hard["pos"] <= ev["pos"]):
        ev = unverified_hard
    if ev is None:
        # P0-A1: prefer HARD constraints before falling back to SOFT targets
        for cand in core["events"]:
            if cand.get("is_hard") and _event_applies(cand, from_pos) and cand["pos"] not in dropped:
                ev = cand
                break
    if ev is None:
        for cand in core["events"]:
            if _event_applies(cand, from_pos) and cand["pos"] not in dropped:
                ev = cand
                break
    if ev is not None:
        to_stop = stops[ev["pos"]]
        origin_pos = ev["origin_pos"]
        cut = ev["detail"]
        kind = ev["kind"]
        anchor_kind = "last_transit" if kind == "last_departure" else ("stop_window" if kind in ("booking_start", "deadline") else kind)
        source = cut.get("source") or ("stop_start" if origin_pos is None else "route_leg_deadline")
        detail: dict[str, Any] = {
            "source": source,
            "anchor_kind": anchor_kind,
            "anchor_label": cut.get("anchor_label") or str(to_stop.get("name") or ev["stop_id"]),
            "arrive_by": cut.get("arrive_by") or "",
            "display": cut.get("display") or "",
            "explanation": cut.get("explanation") or "",
            "to_stop_id": ev["stop_id"],
            "origin_stop_id": ev["origin_stop_id"],
            "binding": list(cut.get("candidates") or [kind]),
            "slack_min": ev["slack_min"],
        }
        cutoff = ev["cutoff_dt"]
        if ev.get("unverified") or cutoff is None:
            detail.update(
                latest="未知",
                latest_iso="",
                unverified=True,
                display="最晚离开未知",
                explanation=cut.get("explanation") or "硬约束路段缺少已核实依据（basis/耗时/缓冲），最晚离开未知。",
            )
            return "未知", detail
        origin_stop = stops[origin_pos] if origin_pos is not None else to_stop
        if origin_pos is not None and origin_pos in dropped:
            prev_pos = next((p for p in range(origin_pos - 1, -1, -1) if p not in dropped), None)
            bridge = None
            basis = ""
            bridge_leg = None
            if prev_pos is not None and ev.get("arrive_dt") is not None:
                bridge, basis, bridge_leg = _lookup_bridge(day, stops, core["legs"], day_id, prev_pos, ev["pos"])
            if bridge is None:
                detail.update(
                    latest="未知",
                    latest_iso="",
                    recomputed=False,
                    display="最晚离开未知",
                    explanation="原出发站已跳过，缺少直达桥接路段依据，最晚离开时刻未知（请以实时导航为准）。",
                )
                return "未知", detail
            leg = ev.get("leg") or {}
            bridge_has_buf = isinstance(bridge_leg, dict) and type(bridge_leg.get("buffer_min")) is int
            extra_buf = 0 if bridge_has_buf else (leg.get("buffer_min") if type(leg.get("buffer_min")) is int else 0)
            cutoff = ev["arrive_dt"] - timedelta(minutes=bridge + extra_buf)
            origin_stop = stops[prev_pos]
            detail["origin_stop_id"] = _stop_id(origin_stop, day_id, prev_pos + 1)
            detail["recomputed"] = True
            buf_txt = f" + 缓冲 {extra_buf} 分钟" if extra_buf else ""
            detail["explanation"] = f"原出发站已跳过，按桥接 {basis}{buf_txt}重新倒推。"
        latest = _clock_label(cutoff, day, origin_stop)
        _, tbd = _day_ref(day)
        tz = _stop_tz(origin_stop, day)
        local = cutoff.astimezone(tz) if (tz is not None and cutoff.tzinfo is not None) else cutoff
        detail["latest"] = latest
        detail["latest_iso"] = "" if tbd else local.isoformat(timespec="minutes")
        detail["cutoff_role"] = "arrive" if (origin_pos is None and source == "stop_start") else "depart"
        if not detail["display"] or detail.get("recomputed") or kind == "last_departure":
            if kind == "last_departure":
                detail["display"] = f"末班最晚 {latest} 发车"
            elif detail["cutoff_role"] == "arrive":
                detail["display"] = f"需于 {latest} 前抵达「{detail['anchor_label']}」"
            else:
                detail["display"] = f"最晚 {latest} 离开"
        return latest, detail

    # Fallback: next kept stop with a valid start time
    ref_day, tbd = _day_ref(day)
    for pos in remaining_positions:
        stop = stops[pos]
        sid = _stop_id(stop, day_id, pos + 1)
        if sid not in kept_set or not stop.get("start"):
            continue
        win = resolve_stop_window(stop, day)
        st = win.get("start")
        if st and st.ok and st.local_dt is not None:
            clock = format_clock(st.local_dt, ref_day)
            return clock, {
                "source": "stop_start",
                "anchor_kind": "stop_window",
                "anchor_label": str(stop.get("name") or sid),
                "cutoff_role": "arrive",
                "latest": clock,
                "latest_iso": "" if win["is_tbd_date"] else st.local_dt.isoformat(timespec="minutes"),
                "display": f"按计划需于 {clock} 抵达「{stop.get('name', sid)}」",
                "to_stop_id": sid,
            }
    return "", None


def _build_anchor_entry(
    stop: dict[str, Any],
    sid: str,
    zone: str,
    reasons: list[str],
    leg_deadlines_by_to: dict[str, str],
) -> dict[str, Any]:
    return {
        "stop_id": sid,
        "name": str(stop.get("name") or sid),
        "zone": zone,
        "start": str(stop.get("start") or ""),
        "end": str(stop.get("end") or ""),
        "lock_reasons": list(reasons),
        "deadline": str(stop.get("deadline") or ""),
        "latest_departure": leg_deadlines_by_to.get(sid, ""),
    }


def _advise_optimize(
    trip: dict[str, Any],
    day: dict[str, Any],
    stops: list[dict[str, Any]],
    legs: list[dict[str, Any]],
    remaining_positions: list[int],
    *,
    day_id: str,
    group_zones: dict[str, str],
    move_locks: dict[str, list[str]],
    leg_deadlines_by_to: dict[str, str],
) -> dict[str, Any]:
    # Build lookup of verified directed legs by (from_sid, to_sid)
    leg_map: dict[tuple[str, str], dict[str, Any]] = {}
    for leg in legs:
        if not isinstance(leg, dict):
            continue
        fp = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
        tp = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
        if fp is not None and tp is not None and fp != tp:
            f_sid = _stop_id(stops[fp], day_id, fp + 1)
            t_sid = _stop_id(stops[tp], day_id, tp + 1)
            leg_map[(f_sid, t_sid)] = leg

    # Also inspect optional day["transit_matrix"] if provided as { "s1->s2": {"duration_min": 10, "transfers": 0} }
    matrix = day.get("transit_matrix") if isinstance(day.get("transit_matrix"), dict) else {}

    def lookup_leg(a_sid: str, b_sid: str) -> dict[str, Any] | None:
        if (a_sid, b_sid) in leg_map:
            return leg_map[(a_sid, b_sid)]
        for sep in ("->", "→", "__", ":"):
            key = f"{a_sid}{sep}{b_sid}"
            if isinstance(matrix.get(key), dict):
                return matrix[key]
        return None

    kept_locked_anchors: list[dict[str, Any]] = []
    for pos in remaining_positions:
        stop = stops[pos]
        sid = _stop_id(stop, day_id, pos + 1)
        if move_locks.get(sid):
            kept_locked_anchors.append(
                _build_anchor_entry(stop, sid, _stop_zone(stop, day, group_zones, sid), move_locks[sid], leg_deadlines_by_to)
            )

    candidates: list[dict[str, Any]] = []
    for k in range(len(remaining_positions) - 1):
        p_b = remaining_positions[k]
        p_c = remaining_positions[k + 1]
        stop_b, stop_c = stops[p_b], stops[p_c]
        sid_b = _stop_id(stop_b, day_id, p_b + 1)
        sid_c = _stop_id(stop_c, day_id, p_c + 1)
        if move_locks.get(sid_b) or move_locks.get(sid_c):
            continue
        zone_b = _stop_zone(stop_b, day, group_zones, sid_b)
        zone_c = _stop_zone(stop_c, day, group_zones, sid_c)
        if not _stops_same_zone(stop_b, zone_b, stop_c, zone_c):
            continue

        prev_pos = remaining_positions[k - 1] if k > 0 else (p_b - 1 if p_b > 0 else None)
        next_pos = remaining_positions[k + 2] if k + 2 < len(remaining_positions) else (p_c + 1 if p_c + 1 < len(stops) else None)
        prev_sid = _stop_id(stops[prev_pos], day_id, prev_pos + 1) if prev_pos is not None else None
        next_sid = _stop_id(stops[next_pos], day_id, next_pos + 1) if next_pos is not None else None

        orig_pairs: list[tuple[str, str]] = []
        swap_pairs: list[tuple[str, str]] = []
        if prev_sid:
            orig_pairs.append((prev_sid, sid_b))
            swap_pairs.append((prev_sid, sid_c))
        orig_pairs.append((sid_b, sid_c))
        swap_pairs.append((sid_c, sid_b))
        if next_sid:
            orig_pairs.append((sid_c, next_sid))
            swap_pairs.append((sid_b, next_sid))

        orig_legs = [lookup_leg(u, v) for u, v in orig_pairs]
        swap_legs = [lookup_leg(u, v) for u, v in swap_pairs]
        orig_mins = [_verified_leg_minutes(lg) if lg else None for lg in orig_legs]
        swap_mins = [_verified_leg_minutes(lg) if lg else None for lg in swap_legs]
        basis_verified = all(m is not None for m in orig_mins) and all(m is not None for m in swap_mins)

        orig_trs = [_verified_leg_transfers(lg) if lg else None for lg in orig_legs]
        swap_trs = [_verified_leg_transfers(lg) if lg else None for lg in swap_legs]
        transfers_verified = all(t is not None for t in orig_trs) and all(t is not None for t in swap_trs)

        if basis_verified:
            orig_total = sum(int(m) for m in orig_mins if m is not None)
            swap_total = sum(int(m) for m in swap_mins if m is not None)
            time_delta: int | str = swap_total - orig_total
            transfer_delta: int | str = (
                sum(int(t) for t in swap_trs if t is not None) - sum(int(t) for t in orig_trs if t is not None)
                if transfers_verified
                else "未知"
            )
            if isinstance(time_delta, int) and time_delta < 0:
                tradeoff = (
                    f"同片区「{zone_b or zone_c}」互换「{stop_b.get('name')}」与「{stop_c.get('name')}」"
                    f"按已核实路段预计省 {-time_delta} 分钟（原 {orig_total} 分 → 新 {swap_total} 分）；互换前请确认两站营业时间窗。"
                )
                recommended = True
            else:
                tradeoff = (
                    f"同片区「{zone_b or zone_c}」互换「{stop_b.get('name')}」与「{stop_c.get('name')}」"
                    f"不会省时（差值 {time_delta:+d} 分钟），保持原顺序更稳。"
                )
                recommended = False
        else:
            time_delta = "未知"
            transfer_delta = "未知"
            dist_hint = ""
            if (
                prev_pos is not None
                and next_pos is not None
                and all(_has_coords(stops[p]) for p in (prev_pos, p_b, p_c, next_pos))
            ):
                sp, sb, sc, sn = stops[prev_pos], stop_b, stop_c, stops[next_pos]
                d_orig = (
                    haversine_km(float(sp["lat"]), float(sp["lon"]), float(sb["lat"]), float(sb["lon"]))
                    + haversine_km(float(sb["lat"]), float(sb["lon"]), float(sc["lat"]), float(sc["lon"]))
                    + haversine_km(float(sc["lat"]), float(sc["lon"]), float(sn["lat"]), float(sn["lon"]))
                )
                d_swap = (
                    haversine_km(float(sp["lat"]), float(sp["lon"]), float(sc["lat"]), float(sc["lon"]))
                    + haversine_km(float(sc["lat"]), float(sc["lon"]), float(sb["lat"]), float(sb["lon"]))
                    + haversine_km(float(sb["lat"]), float(sb["lon"]), float(sn["lat"]), float(sn["lon"]))
                )
                if d_swap + 0.15 < d_orig:
                    dist_hint = f"（仅坐标直线距离少绕 {d_orig - d_swap:.2f} km，不作为耗时承诺）"
            tradeoff = (
                f"同片区「{zone_b or zone_c}」相邻非锚定站「{stop_b.get('name')}」与「{stop_c.get('name')}」"
                f"缺少反向/重排路段已核实耗时依据，时间差记为「未知」{dist_hint}；不自动改序，保持原顺序。"
            )
            recommended = False

        candidates.append({
            "pair": [sid_b, sid_c],
            "pair_names": [str(stop_b.get("name") or sid_b), str(stop_c.get("name") or sid_c)],
            "swapped_order": [sid_c, sid_b],
            "zone": zone_b or zone_c,
            "basis_verified": basis_verified,
            "time_delta_min": time_delta,
            "transfer_delta": transfer_delta,
            "tradeoff_note": tradeoff,
            "recommended": recommended,
        })

    winning = [c for c in candidates if c["recommended"]]
    winning.sort(key=lambda c: int(c["time_delta_min"]))
    best = winning[0] if winning else (candidates[0] if candidates else None)

    reordered_ids = [_stop_id(stops[p], day_id, p + 1) for p in remaining_positions]
    if best and best["recommended"]:
        a_id, b_id = best["pair"]
        idx_a = reordered_ids.index(a_id)
        reordered_ids[idx_a], reordered_ids[idx_a + 1] = reordered_ids[idx_a + 1], reordered_ids[idx_a]
        saved_min: int | None = -int(best["time_delta_min"])
        saved_display = f"{saved_min} 分钟"
        time_delta_top: int | str = int(best["time_delta_min"])
        transfer_delta_top: int | str = best["transfer_delta"]
        tradeoff_top = best["tradeoff_note"]
        summary_steps = [
            f"保持全部 {len(kept_locked_anchors)} 个锁定锚点不动（硬预约/死线/日落/入住/机场不移位）。",
            f"建议在「{best['zone']}」内局部互换：{best['pair_names'][0]} ↔ {best['pair_names'][1]}，预计省 {saved_min} 分钟。",
            tradeoff_top,
        ]
    elif best is not None:
        saved_min = None if best["time_delta_min"] == "未知" else 0
        saved_display = "未知" if saved_min is None else "0 分钟"
        time_delta_top = best["time_delta_min"]
        transfer_delta_top = best["transfer_delta"]
        tradeoff_top = best["tradeoff_note"]
        summary_steps = [
            f"已锁定 {len(kept_locked_anchors)} 个锚点不移动；检查到 {len(candidates)} 组同片区相邻非锚定站。",
            tradeoff_top,
        ]
    else:
        saved_min = 0
        saved_display = "0 分钟"
        time_delta_top = 0
        transfer_delta_top = 0
        tradeoff_top = "当前剩余站点中没有同片区相邻的非锚定可交换站，建议严格按原顺序执行。"
        summary_steps = [
            f"已保护 {len(kept_locked_anchors)} 个锁定锚点。",
            tradeoff_top,
        ]

    kept_set = set(reordered_ids)
    latest_dep, latest_detail = _compute_next_latest_departure(day, stops, legs, remaining_positions, kept_set, day_id)
    rejoin = (
        {
            "stop_id": reordered_ids[0],
            "name": str(stops[remaining_positions[0]].get("name") or reordered_ids[0]),
            "start": str(stops[remaining_positions[0]].get("start") or ""),
        }
        if reordered_ids
        else None
    )

    return {
        "ok": True,
        "day_id": day_id,
        "date": str(day.get("date") or ""),
        "city": str(day.get("city") or ""),
        "scenario": "optimize",
        "delay_min": 0,
        "time_delta_min": time_delta_top,
        "transfer_delta": transfer_delta_top,
        "tradeoff_note": tradeoff_top,
        "candidates": candidates,
        "recommended_plan": {
            "mode": "local_reorder" if (best and best["recommended"]) else "keep_original",
            "dropped_stops": [],
            "kept_locked_anchors": kept_locked_anchors,
            "kept_stop_ids": reordered_ids,
            "saved_min": saved_min,
            "saved_min_display": saved_display,
            "time_delta_min": time_delta_top,
            "transfer_delta": transfer_delta_top,
            "tradeoff_note": tradeoff_top,
            "latest_departure": latest_dep,
            "latest_departure_detail": latest_detail,
            "rejoin_stop": rejoin,
            "matched_alternatives": [],
            "summary_steps": summary_steps,
        },
        "trip_json_touched": False,
    }


def compact_advice_brief(result: dict[str, Any]) -> dict[str, Any]:
    """Return a compact, AI-context-friendly projection of `advise_route()` output.

    Trims `kept_locked_anchors` and `matched_alternatives` to IDs while preserving risks,
    times, recommendations, bridge checks, and basis (typically cutting output tokens 50%-71%).
    """
    if not isinstance(result, dict):
        return {"ok": False, "brief": True}
    plan_in = result.get("recommended_plan") if isinstance(result.get("recommended_plan"), dict) else {}

    compact_dropped: list[dict[str, Any]] = []
    for d in plan_in.get("dropped_stops") or []:
        if isinstance(d, dict):
            compact_dropped.append({
                k: d.get(k)
                for k in ("stop_id", "name", "saved_min", "saved_min_display", "basis", "reason")
                if d.get(k) not in (None, "")
            })

    anchor_ids = [
        str(a.get("stop_id") or "") if isinstance(a, dict) else str(a)
        for a in (plan_in.get("kept_locked_anchors") or [])
    ]
    anchor_ids = [x for x in anchor_ids if x]

    alt_ids = [
        str(a.get("option_id") or "") if isinstance(a, dict) else str(a)
        for a in (plan_in.get("matched_alternatives") or [])
    ]
    alt_ids = [x for x in alt_ids if x]

    ld_in = plan_in.get("latest_departure_detail")
    ld_out = None
    if isinstance(ld_in, dict):
        ld_out = {
            k: ld_in.get(k)
            for k in ("latest", "anchor_kind", "anchor_label", "cutoff_role", "to_stop_id", "origin_stop_id", "slack_min", "display", "unverified")
            if ld_in.get(k) not in (None, "", False)
        }

    rejoin_in = plan_in.get("rejoin_stop")
    rejoin_out = None
    if isinstance(rejoin_in, dict):
        rejoin_out = {k: rejoin_in.get(k) for k in ("stop_id", "name", "start") if rejoin_in.get(k) not in (None, "")}

    plan_out: dict[str, Any] = {
        "dropped_stops": compact_dropped,
        "kept_locked_anchors": anchor_ids,
        "saved_min": plan_in.get("saved_min"),
        "saved_min_display": plan_in.get("saved_min_display"),
        "margin_recovered": plan_in.get("margin_recovered"),
        "margin_recovered_display": plan_in.get("margin_recovered_display"),
        "endangered_anchor": plan_in.get("endangered_anchor"),
        "latest_departure": plan_in.get("latest_departure"),
        "latest_departure_detail": ld_out,
        "rejoin_stop": rejoin_out,
        "matched_alternatives": alt_ids,
        "summary_steps": list(plan_in.get("summary_steps") or []),
    }
    if plan_in.get("mode"):
        plan_out["mode"] = plan_in["mode"]
    if plan_in.get("bridge_checks"):
        plan_out["bridge_checks"] = [
            {k: c.get(k) for k in ("stop_ids", "saved", "basis") if c.get(k) not in (None, "")}
            for c in plan_in["bridge_checks"]
            if isinstance(c, dict)
        ]
    if plan_in.get("partial_known_saved_min") is not None:
        plan_out["partial_known_saved_min"] = plan_in["partial_known_saved_min"]

    out: dict[str, Any] = {
        "ok": bool(result.get("ok", True)),
        "brief": True,
        "day_id": result.get("day_id", ""),
        "date": result.get("date", ""),
        "city": result.get("city", ""),
        "scenario": result.get("scenario", ""),
        "delay_min": result.get("delay_min", 0),
        "recommended_plan": plan_out,
        "trip_json_touched": bool(result.get("trip_json_touched", False)),
    }
    if result.get("target_zone"):
        out["target_zone"] = result["target_zone"]
    if result.get("scenario") == "optimize":
        out["time_delta_min"] = result.get("time_delta_min")
        out["transfer_delta"] = result.get("transfer_delta")
        out["tradeoff_note"] = result.get("tradeoff_note")
        out["candidates"] = [
            {
                k: c.get(k)
                for k in ("pair", "time_delta_min", "transfer_delta", "recommended", "basis_verified")
                if c.get(k) is not None
            }
            for c in (result.get("candidates") or [])
            if isinstance(c, dict)
        ]
    return out


def advise_route(
    trip: dict[str, Any],
    *,
    day_id: str | None = None,
    scenario: str = "late",
    delay_min: int = 45,
    from_stop_id: str | None = None,
    blocked_stop_id: str | None = None,
    brief: bool = False,
) -> dict[str, Any]:
    """Produce ONE executable on-trip contingency plan or constrained local reorder check.

    Read-only: never mutates `trip` or `trip.json`.
    """
    scen = str(scenario or "late").strip().lower()
    if scen not in SCENARIOS:
        raise ValueError(f"scenario 必须为 {SCENARIOS} 之一，收到：{scenario!r}")
    if isinstance(delay_min, bool) or not isinstance(delay_min, (int, float)):
        raise ValueError(f"delay_min 必须为数字分钟数，收到：{delay_min!r}")
    target_delay = max(0, int(round(float(delay_min))))

    data = _prepare_trip(trip)
    day_idx, day = _select_day(data, day_id)
    resolved_day_id = str(day.get("day_id") or f"d{day_idx}")
    stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
    legs = effective_day_legs(day)

    from_pos = 0
    if from_stop_id:
        found = _resolve_stop_pos(stops, resolved_day_id, from_stop_id)
        if found is None:
            raise ValueError(f"日程 {resolved_day_id} 中找不到起始站 from_stop_id={from_stop_id!r}。")
        from_pos = found

    blocked_pos: int | None = None
    blocked_sid = ""
    if blocked_stop_id:
        blocked_pos = _resolve_stop_pos(stops, resolved_day_id, blocked_stop_id)
        if blocked_pos is None:
            raise ValueError(f"日程 {resolved_day_id} 中找不到受阻站 blocked_stop_id={blocked_stop_id!r}。")
        blocked_sid = _stop_id(stops[blocked_pos], resolved_day_id, blocked_pos + 1)

    remaining_positions = list(range(from_pos, len(stops)))
    group_zones = _build_group_zone_map(day, stops, resolved_day_id)
    core = _anchor_core(day, resolved_day_id)
    drop_locks = {row["stop_id"]: row["no_drop"] for row in core["rows"]}
    move_locks = {row["stop_id"]: row["no_move"] for row in core["rows"]}

    # Pre-compute verified deadlines per destination stop for reporting (same-leg min cutoff)
    leg_deadlines_by_to: dict[str, str] = {}
    for ev in core["events"]:
        if ev["origin_pos"] is not None:
            origin_stop = stops[ev["origin_pos"]]
            lbl = "未知" if (ev.get("unverified") or ev["cutoff_dt"] is None) else _clock_label(ev["cutoff_dt"], day, origin_stop)
            leg_deadlines_by_to.setdefault(ev["stop_id"], lbl)

    if scen == "optimize":
        opt_res = _advise_optimize(
            data,
            day,
            stops,
            legs,
            remaining_positions,
            day_id=resolved_day_id,
            group_zones=group_zones,
            move_locks=move_locks,
            leg_deadlines_by_to=leg_deadlines_by_to,
        )
        return compact_advice_brief(opt_res) if brief else opt_res

    # Identify next endangered hard anchor (strictly separates no_drop / no_move / earliest_depart / latest_arrive)
    hard_event_kinds = {"booked", "last_departure", "booking_start", "deadline"}
    endangered_event: dict[str, Any] | None = None
    drop_window_start = from_pos
    if target_delay > 0:
        for ev in core["events"]:
            if not (ev.get("is_hard") or ev["kind"] in hard_event_kinds):
                continue
            if not _event_applies(ev, from_pos):
                continue
            if ev.get("unverified") or ev.get("cutoff_dt") is None:
                endangered_event = ev
                break
            slack = ev.get("slack_min")
            if slack is None or target_delay > slack:
                endangered_event = ev
                break
            # Anchor is NOT endangered; if it resets the clock or has earliest_depart,
            # dropping stops before it cannot help anchors after it.
            row = core["rows"][ev["pos"]]
            if ev.get("resets") or row.get("earliest_depart") is not None:
                drop_window_start = max(drop_window_start, ev["pos"] + 1)

    # Identify locked anchors & droppable optional stops within remaining_positions
    kept_locked_anchors: list[dict[str, Any]] = []
    droppable: list[dict[str, Any]] = []
    excluded_after_anchor: list[str] = []
    first_hard_anchor_pos: int | None = endangered_event["pos"] if endangered_event is not None else None

    for pos in remaining_positions:
        stop = stops[pos]
        sid = _stop_id(stop, resolved_day_id, pos + 1)
        zone = _stop_zone(stop, day, group_zones, sid)
        d_reasons = drop_locks.get(sid, [])
        if move_locks.get(sid) and first_hard_anchor_pos is None and pos > from_pos:
            first_hard_anchor_pos = pos
        if d_reasons:
            kept_locked_anchors.append(_build_anchor_entry(stop, sid, zone, d_reasons, leg_deadlines_by_to))
        else:
            # For late/queue with an endangered hard anchor, strictly truncate candidates
            # to stops BEFORE that anchor (and after any non-endangered resetting anchor).
            if endangered_event is not None and scen in ("late", "queue"):
                if pos >= endangered_event["pos"]:
                    excluded_after_anchor.append(sid)
                    continue
                if pos < drop_window_start:
                    continue
            prio_num, prio_label = _priority_rank(stop)
            stay_min, stay_basis = _verified_stay_minutes(stop, day)
            droppable.append({
                "pos": pos,
                "stop": stop,
                "stop_id": sid,
                "name": str(stop.get("name") or sid),
                "zone": zone,
                "priority_rank": prio_num,
                "priority": prio_label,
                "stay_min": stay_min,
                "stay_basis": stay_basis,
                "outdoor": _is_outdoor_stop(stop),
            })

    # Determine active/target zone:
    # 1. Explicit blocked_stop_id -> its zone
    # 2. Explicit from_stop_id -> its zone
    # 3. Otherwise prefer the zone of the first upcoming hard anchor if optional stops exist there,
    #    falling back to the first remaining stop's zone.
    target_zone = ""
    anchor_stop_obj: dict[str, Any] | None = None
    if blocked_pos is not None and blocked_pos < len(stops):
        anchor_stop_obj = stops[blocked_pos]
        a_sid = _stop_id(anchor_stop_obj, resolved_day_id, blocked_pos + 1)
        target_zone = _stop_zone(anchor_stop_obj, day, group_zones, a_sid)
    elif from_stop_id and remaining_positions:
        anchor_stop_obj = stops[from_pos]
        a_sid = _stop_id(anchor_stop_obj, resolved_day_id, from_pos + 1)
        target_zone = _stop_zone(anchor_stop_obj, day, group_zones, a_sid)
    else:
        if first_hard_anchor_pos is not None and first_hard_anchor_pos < len(stops):
            cand_obj = stops[first_hard_anchor_pos]
            cand_sid = _stop_id(cand_obj, resolved_day_id, first_hard_anchor_pos + 1)
            cand_zone = _stop_zone(cand_obj, day, group_zones, cand_sid)
            if any(_stops_same_zone(item["stop"], item["zone"], cand_obj, cand_zone) for item in droppable):
                anchor_stop_obj = cand_obj
                target_zone = cand_zone
        if anchor_stop_obj is None and remaining_positions:
            anchor_stop_obj = stops[from_pos]
            a_sid = _stop_id(anchor_stop_obj, resolved_day_id, from_pos + 1)
            target_zone = _stop_zone(anchor_stop_obj, day, group_zones, a_sid)

    # Sort droppable optional stops:
    # 1. Explicitly blocked optional stop first (if any)
    # 2. Same zone as target_zone first
    # 3. Before the first upcoming hard anchor (so dropping actually recovers margin for it)
    # 4. In rain scenario: outdoor optional stops before indoor optional stops
    # 5. Lowest priority first (larger priority_rank first!)
    # 6. Earlier position first for clean rejoin
    def _drop_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        is_blocked = item["stop_id"] == blocked_sid
        same_zone = (
            _stops_same_zone(item["stop"], item["zone"], anchor_stop_obj, target_zone)
            if anchor_stop_obj is not None
            else True
        )
        before_anchor = (first_hard_anchor_pos is None) or (item["pos"] < first_hard_anchor_pos)
        outdoor_first = (scen == "rain" and item["outdoor"])
        return (
            0 if is_blocked else 1,
            0 if same_zone else 1,
            0 if before_anchor else 1,
            0 if outdoor_first else 1,
            -item["priority_rank"],
            item["pos"],
        )

    droppable.sort(key=_drop_sort_key)

    def _eval_dropped(pos_set: set[int]) -> tuple[int | None, bool, list[dict[str, Any]]]:
        if not pos_set:
            return 0, False, []
        checks: list[dict[str, Any]] = []
        total = 0
        unknown = False
        for run in _runs(list(pos_set)):
            res = _run_saving(day, stops, legs, resolved_day_id, run, pos_set)
            checks.append({
                "stop_ids": [_stop_id(stops[p], resolved_day_id, p + 1) for p in run],
                **res,
            })
            if res["saved"] is None:
                unknown = True
            else:
                total += int(res["saved"])
        return (None if unknown else total), unknown, checks

    if endangered_event is not None and endangered_event.get("slack_min") is not None:
        # P1-04: preserve negative slack (already-late schedule needs delay + |slack| recovery)
        needed = max(0, target_delay - int(endangered_event["slack_min"]))
    else:
        needed = target_delay if scen in ("late", "queue") else max(target_delay, 1)

    selected_cands: list[dict[str, Any]] = []
    selected_pos: set[int] = set()
    cur_saved: int | None = 0
    has_unknown_basis = False
    bridge_checks: list[dict[str, Any]] = []

    for cand in droppable:
        if scen == "rain":
            need_more_delay = (
                target_delay > 0
                and not has_unknown_basis
                and (cur_saved or 0) < needed
                and (endangered_event is None or cand["pos"] < endangered_event["pos"])
            )
            should_drop = cand["stop_id"] == blocked_sid or cand["outdoor"] or need_more_delay
            if not should_drop and selected_cands:
                break
            if not should_drop and not selected_cands and target_delay == 0:
                break
        else:
            if target_delay == 0 and cand["stop_id"] != blocked_sid:
                break
            if selected_cands and not has_unknown_basis and cur_saved is not None and cur_saved >= needed:
                break
            # If dropping already yielded an unknown bridge/duration saving, stop dropping
            # further higher-priority optional stops (except an explicitly blocked stop).
            if selected_cands and has_unknown_basis and cand["stop_id"] != blocked_sid:
                break

        selected_cands.append(cand)
        selected_pos.add(cand["pos"])
        # For rain, only drops strictly before an endangered anchor count toward anchor recovery
        recovery_pos = (
            {p for p in selected_pos if p < endangered_event["pos"] and p >= drop_window_start}
            if endangered_event is not None
            else set(selected_pos)
        )
        cur_saved, has_unknown_basis, bridge_checks = _eval_dropped(recovery_pos)
        if cand["stay_min"] is None and cand["pos"] in recovery_pos:
            has_unknown_basis = True
            cur_saved = None

        if scen != "rain" and not has_unknown_basis and cur_saved is not None and cur_saved >= needed:
            break

    # Build dropped_stops entries with bridge-aware per-run basis
    run_by_sid: dict[str, dict[str, Any]] = {}
    all_checks = _eval_dropped(selected_pos)[2]
    for chk in all_checks:
        for sid in chk["stop_ids"]:
            run_by_sid[sid] = chk

    dropped: list[dict[str, Any]] = []
    for cand in selected_cands:
        reason_parts: list[str] = []
        if cand["stop_id"] == blocked_sid:
            reason_parts.append("当前受阻/排队站且属非必去")
        elif scen == "rain" and cand["outdoor"]:
            reason_parts.append("雨天优先缩减户外非必去站")
        else:
            reason_parts.append(
                "同片区低优先级非必去站"
                if target_zone and cand["zone"].casefold() == target_zone.casefold()
                else "低优先级非必去站"
            )
        if cand["priority"] != "未标优先级":
            reason_parts.append(f"优先级 {cand['priority']}")

        chk = run_by_sid.get(cand["stop_id"])
        single_run = chk is not None and len(chk["stop_ids"]) == 1
        if cand["stay_min"] is None or (chk is not None and chk["saved"] is None):
            item_saved: int | None = None
            item_saved_display = "未知"
            item_basis = (
                (chk["basis"] if chk and chk["saved"] is None else "")
                or cand["stay_basis"]
                or "缺少起止时刻、stay_min 或桥接路段依据"
            )
        elif single_run and chk is not None:
            item_saved = int(chk["saved"])
            item_saved_display = f"{item_saved} 分钟"
            item_basis = chk["basis"]
        else:
            item_saved = cand["stay_min"]
            item_saved_display = f"{item_saved} 分钟" if item_saved is not None else "未知"
            item_basis = (chk["basis"] if chk else cand["stay_basis"]) or "缺少耗时依据"

        dropped.append({
            "stop_id": cand["stop_id"],
            "name": cand["name"],
            "zone": cand["zone"],
            "priority": cand["priority"],
            "stay_min": cand["stay_min"],
            "saved_min": item_saved,
            "saved_min_display": item_saved_display,
            "basis": item_basis,
            "reason": " · ".join(reason_parts),
        })

    dropped_ids = {d["stop_id"] for d in dropped}
    kept_positions = [p for p in remaining_positions if _stop_id(stops[p], resolved_day_id, p + 1) not in dropped_ids]
    kept_stop_ids = [_stop_id(stops[p], resolved_day_id, p + 1) for p in kept_positions]
    kept_set = set(kept_stop_ids)

    recovery_pos = (
        {p for p in selected_pos if p < endangered_event["pos"] and p >= drop_window_start}
        if endangered_event is not None
        else set(selected_pos)
    )
    if not recovery_pos:
        saved_min_total: int | None = 0
        saved_min_display = "0 分钟"
        margin_recovered: bool | None = (target_delay == 0) if endangered_event is None else False
    elif has_unknown_basis or cur_saved is None:
        saved_min_total = None
        saved_min_display = "未知"
        margin_recovered = None
    else:
        saved_min_total = int(cur_saved)
        saved_min_display = f"{saved_min_total} 分钟"
        margin_recovered = saved_min_total >= needed
    margin_recovered_display = (
        "已追回" if margin_recovered is True else ("未追回" if margin_recovered is False else "未知")
    )

    # Rejoin stop: first kept stop AFTER the earliest dropped stop (or blocked stop)
    pivot_pos: int | None = None
    if dropped:
        dropped_positions = [
            p for p in remaining_positions if _stop_id(stops[p], resolved_day_id, p + 1) in dropped_ids
        ]
        pivot_pos = min(dropped_positions)
    elif blocked_pos is not None:
        pivot_pos = blocked_pos

    rejoin_stop: dict[str, Any] | None = None
    if pivot_pos is not None:
        for p in kept_positions:
            if p > pivot_pos:
                s = stops[p]
                sid = _stop_id(s, resolved_day_id, p + 1)
                rejoin_stop = {
                    "stop_id": sid,
                    "name": str(s.get("name") or sid),
                    "zone": _stop_zone(s, day, group_zones, sid),
                    "start": str(s.get("start") or ""),
                }
                break
    if rejoin_stop is None and kept_positions:
        p = kept_positions[0]
        s = stops[p]
        sid = _stop_id(s, resolved_day_id, p + 1)
        rejoin_stop = {
            "stop_id": sid,
            "name": str(s.get("name") or sid),
            "zone": _stop_zone(s, day, group_zones, sid),
            "start": str(s.get("start") or ""),
        }

    latest_dep, latest_detail = _compute_next_latest_departure(
        day,
        stops,
        legs,
        remaining_positions,
        kept_set,
        resolved_day_id,
        core=core,
        target_event=endangered_event,
    )

    # P0-A2 / P0-A4 / P1-04: re-verify actual arrival, earliest allowed departure
    # (`hard_end` / `min_dwell_min`), AND latest allowed departure (`last_departure` / booking).
    earliest_depart_blocked = False
    if endangered_event is not None and (
        endangered_event.get("unverified")
        or endangered_event.get("cutoff_dt") is None
        or latest_dep == "未知"
    ):
        margin_recovered = None
        margin_recovered_display = "未知"
    elif (
        endangered_event is not None
        and margin_recovered is not None
        and saved_min_total is not None
        and recovery_pos
    ):
        origin_pos = endangered_event.get("origin_pos")
        target_pos = int(endangered_event["pos"])
        dep_pos: int | None
        eff_cutoff: datetime | None
        eff_leg_min: int | None = None

        if origin_pos is not None and origin_pos in selected_pos:
            dep_pos = next((p for p in range(origin_pos - 1, -1, -1) if p not in selected_pos), None)
            cutoff_str = (latest_detail or {}).get("latest_iso") or latest_dep
            eff_cutoff = _resolve_clock(cutoff_str, day, stops[dep_pos] if dep_pos is not None else None)
            if dep_pos is not None:
                b_min, _, b_leg = _lookup_bridge(day, stops, legs, resolved_day_id, dep_pos, target_pos)
                if b_min is not None:
                    leg_ref = endangered_event.get("leg") or {}
                    b_has_buf = isinstance(b_leg, dict) and type(b_leg.get("buffer_min")) is int
                    x_buf = 0 if b_has_buf else (leg_ref.get("buffer_min") if type(leg_ref.get("buffer_min")) is int else 0)
                    eff_leg_min = b_min + x_buf
        elif origin_pos is not None:
            dep_pos = int(origin_pos)
            eff_cutoff = endangered_event.get("cutoff_dt")
            leg_ref = endangered_event.get("leg")
            if isinstance(leg_ref, dict):
                lm = _verified_leg_minutes(leg_ref)
                if lm is not None:
                    lb = leg_ref.get("buffer_min") if type(leg_ref.get("buffer_min")) is int and leg_ref.get("buffer_min") >= 0 else 0
                    eff_leg_min = lm + lb
        else:
            dep_pos = None
            eff_cutoff = endangered_event.get("cutoff_dt")

        # Simulate kept timeline from drop_window_start (or dep_pos) through target_pos
        kept_walk = [p for p in range(from_pos, target_pos + 1) if p not in selected_pos]
        sim_shift = float(target_delay)
        prev_k: int | None = None
        sim_unknown = False
        actual_dep_at_origin: datetime | None = None
        actual_arr_at_target: datetime | None = None

        for p in kept_walk:
            if prev_k is not None:
                dropped_between = [x for x in range(prev_k + 1, p) if x in selected_pos]
                if dropped_between:
                    run_res = _run_saving(day, stops, legs, resolved_day_id, dropped_between, selected_pos)
                    if run_res["saved"] is None:
                        sim_unknown = True
                        break
                    sim_shift -= int(run_res["saved"])
            # Safe resetting anchors strictly before drop_window_start already absorbed prior delay
            if p < drop_window_start:
                sim_shift = 0.0

            p_start = _planned_start(stops[p], day)
            p_dep = _planned_depart(stops[p], day)
            arr_p = (p_start + timedelta(minutes=sim_shift)) if p_start is not None else None
            dep_p = (p_dep + timedelta(minutes=sim_shift)) if p_dep is not None else None

            ed = core["rows"][p].get("earliest_depart")
            if ed is not None and dep_p is not None:
                if ed["reason"] == "hard_end":
                    a_d, e_d = _align(dep_p, ed["dt"])
                    if a_d < e_d:
                        dep_p = ed["dt"]
                        if p == dep_pos:
                            earliest_depart_blocked = True
                        if p_dep is not None:
                            diff_m = _minutes_between(p_dep, dep_p)
                            if diff_m is not None:
                                sim_shift = float(diff_m)
                elif ed["reason"] == "min_dwell_min" and arr_p is not None:
                    md = stops[p].get("min_dwell_min")
                    if type(md) is int and md > 0:
                        min_dep = arr_p + timedelta(minutes=md)
                        a_d, m_d = _align(dep_p, min_dep)
                        if a_d < m_d:
                            dep_p = min_dep
                            if p == dep_pos:
                                earliest_depart_blocked = True
                            if p_dep is not None:
                                diff_m = _minutes_between(p_dep, dep_p)
                                if diff_m is not None:
                                    sim_shift = float(diff_m)

            if dep_pos is not None and p == dep_pos:
                actual_dep_at_origin = dep_p
            if p == target_pos:
                actual_arr_at_target = arr_p
            prev_k = p

        if sim_unknown:
            margin_recovered = None
        elif dep_pos is not None and actual_dep_at_origin is not None and eff_cutoff is not None:
            a_dt, b_dt = _align(actual_dep_at_origin, eff_cutoff)
            dep_ok = a_dt <= b_dt
            arr_ok = True
            if endangered_event.get("arrive_dt") is not None and eff_leg_min is not None:
                proj_arr = actual_dep_at_origin + timedelta(minutes=eff_leg_min)
                aa, la = _align(proj_arr, endangered_event["arrive_dt"])
                arr_ok = aa <= la
            margin_recovered = bool(dep_ok and arr_ok)
        elif dep_pos is None and actual_arr_at_target is not None and eff_cutoff is not None:
            a_dt, b_dt = _align(actual_arr_at_target, eff_cutoff)
            margin_recovered = a_dt <= b_dt
        margin_recovered_display = (
            "已追回" if margin_recovered is True else ("未追回" if margin_recovered is False else "未知")
        )

    endangered_summary: dict[str, Any] | None = None
    if endangered_event is not None:
        origin_s = stops[endangered_event["origin_pos"]] if endangered_event["origin_pos"] is not None else stops[endangered_event["pos"]]
        cutoff_txt = (
            "未知"
            if (endangered_event.get("unverified") or endangered_event.get("cutoff_dt") is None)
            else _clock_label(endangered_event["cutoff_dt"], day, origin_s)
        )
        endangered_summary = {
            "stop_id": endangered_event["stop_id"],
            "name": str(stops[endangered_event["pos"]].get("name") or endangered_event["stop_id"]),
            "kind": endangered_event["kind"],
            "cutoff": cutoff_txt,
            "slack_min": endangered_event["slack_min"],
            "needed_recovery_min": needed,
        }

    target_names = [d["name"] for d in dropped]
    if blocked_pos is not None:
        target_names.append(str(stops[blocked_pos].get("name") or ""))
    matched_alts = _match_alternatives(day, scenario=scen, target_stop_names=target_names)

    # Compose ONE concise plain-Chinese executable step list
    scen_label = {"late": f"晚点/起晚 {target_delay} 分钟", "rain": "下雨/强降水", "queue": f"现场排队约 {target_delay} 分钟"}[scen]
    summary_steps: list[str] = []
    if blocked_pos is not None and blocked_sid not in dropped_ids:
        b_name = str(stops[blocked_pos].get("name") or blocked_sid)
        summary_steps.append(
            f"「{b_name}」属于锁定核心/预约站，严禁跳过；改为压缩周边非必去站消化本次{scen_label}。"
        )
    if dropped:
        names_str = "、".join(f"「{d['name']}」（{d['saved_min_display']}）" for d in dropped)
        summary_steps.append(
            f"针对{scen_label}，优先跳过非必去站：{names_str}；预计净省时：{saved_min_display}（余量恢复：{margin_recovered_display}）。"
        )
    elif endangered_summary is not None and excluded_after_anchor:
        summary_steps.append(
            f"针对{scen_label}，受威胁硬锚点「{endangered_summary['name']}」之前无非必去可裁站点"
            f"（锚点后的非必去站无法为其追回时间，实际追回 0 分钟）。"
        )
    else:
        summary_steps.append(
            f"针对{scen_label}，当前剩余行程无「非必去」可裁站点，全部 {len(kept_locked_anchors)} 个锁定锚点/必去站均已保留。"
        )
    if rejoin_stop:
        t_txt = f"（计划 {rejoin_stop['start']}）" if rejoin_stop.get("start") else ""
        summary_steps.append(f"直接衔接下一主线站：「{rejoin_stop['name']}」{t_txt}。")
    if latest_dep:
        lbl = (latest_detail or {}).get("anchor_label") or "关键锚点"
        is_arrival_cutoff = (
            (latest_detail or {}).get("cutoff_role") == "arrive"
            or (
                (latest_detail or {}).get("source") == "stop_start"
                and not (latest_detail or {}).get("origin_stop_id")
            )
        )
        if is_arrival_cutoff:
            summary_steps.append(f"守住关键时间红线：最晚抵达「{lbl}」时刻 {latest_dep}。")
        else:
            summary_steps.append(f"守住关键时间红线：赶往「{lbl}」最晚离开时刻 {latest_dep}。")
    if matched_alts:
        top_alt = matched_alts[0]
        alt_txt = top_alt.get("plan") or top_alt.get("route") or top_alt.get("when")
        summary_steps.append(f"命中当天既有 B 方案 [{top_alt['option_id']}]：{top_alt['when']} → {alt_txt}")
    if margin_recovered is False and target_delay > 0:
        if earliest_depart_blocked:
            summary_steps.append(
                "提示：出发站受 hard_end / min_dwell_min 最早离开时间限制，删减前置非必去站仍无法在最晚离开红线前出发，请调整日程或核实改乘方案。"
            )
        else:
            summary_steps.append(
                f"提示：裁减非必去站仅追回 {saved_min_display}（仍不足 {needed} 分钟），建议缩短普通必去站停留时间或优先打车直达核心预约站。"
            )
    elif has_unknown_basis or latest_dep == "未知":
        summary_steps.append("提示：缺少硬约束路段核实依据（basis）、被跳站点停留依据或直达桥接路段（bypass_legs），最晚离开与余量恢复均标为「未知」，请以手机实时导航为准。")

    partial_known = sum(int(c["saved"]) for c in bridge_checks if c["saved"] is not None)
    full_result = {
        "ok": True,
        "day_id": resolved_day_id,
        "date": str(day.get("date") or ""),
        "city": str(day.get("city") or ""),
        "scenario": scen,
        "delay_min": target_delay,
        "target_zone": target_zone,
        "recommended_plan": {
            "dropped_stops": dropped,
            "kept_locked_anchors": kept_locked_anchors,
            "kept_stop_ids": kept_stop_ids,
            "saved_min": saved_min_total,
            "saved_min_display": saved_min_display,
            "partial_known_saved_min": partial_known if has_unknown_basis and partial_known > 0 else None,
            "margin_recovered": margin_recovered,
            "margin_recovered_display": margin_recovered_display,
            "endangered_anchor": endangered_summary,
            "bridge_checks": bridge_checks,
            "latest_departure": latest_dep,
            "latest_departure_detail": latest_detail,
            "rejoin_stop": rejoin_stop,
            "matched_alternatives": matched_alts,
            "summary_steps": summary_steps,
        },
        "trip_json_touched": False,
    }
    return compact_advice_brief(full_result) if brief else full_result
