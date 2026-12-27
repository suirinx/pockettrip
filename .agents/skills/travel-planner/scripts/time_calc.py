"""Unified UTC/IANA time-calculation engine for route_legs, validator, and extras_export.

Single source of truth for:
- Static IATA airport timezone/coordinate lookup (assets/airports.min.json)
- IANA ZoneInfo & UTC offset resolution
- Cross-midnight (+1 / arrive_date) and cross-timezone arrival/departure arithmetic
- DST spring-gap detection (ERROR) and autumn-fold ambiguity detection (explicit offset required)
- Origin stop planned end (`end`) vs required earliest leave (`start`, `min_dwell_min`, `hard_end`)
- Soft `target` vs hard `booked` deadline semantics (never turning TBD dates into real events or hard errors)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AIRPORTS_FILE = Path(__file__).resolve().parent.parent / "assets" / "airports.min.json"

_TBD_RE = re.compile(r"(?i)^(tbd|d\d+|day\s*\d+|第\s*\d+\s*天|待定|未定|日期待定)$")
_HHMM_RE = re.compile(r"^(?:(前一日|次日)\s*)?([01]?\d|2[0-3]):([0-5]\d)(?:\+(\d)日|\+(\d))?$")
_ISO_DT_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:?\d{2})?$",
    re.IGNORECASE,
)
_IATA_RE = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class ResolvedInstant:
    """Result of resolving a local wall-clock date/time in a timezone."""

    status: str  # "ok" | "dst_gap" | "dst_fold_ambiguous" | "invalid_offset" | "invalid" | "tbd"
    utc_dt: datetime | None = None
    local_dt: datetime | None = None
    tz_name: str = ""
    error_code: str = ""
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@lru_cache(maxsize=1)
def _load_airports_raw() -> dict[str, Any]:
    if not AIRPORTS_FILE.is_file():
        return {}
    return json.loads(AIRPORTS_FILE.read_text(encoding="utf-8"))


def airports_meta() -> dict[str, Any]:
    raw = _load_airports_raw()
    meta = raw.get("_meta")
    return dict(meta) if isinstance(meta, dict) else {}


@lru_cache(maxsize=1)
def load_airports() -> dict[str, dict[str, Any]]:
    raw = _load_airports_raw()
    return {
        k: dict(v)
        for k, v in raw.items()
        if k != "_meta" and _IATA_RE.fullmatch(str(k)) and isinstance(v, dict)
    }


def lookup_airport(iata: Any) -> dict[str, Any] | None:
    code = str(iata or "").strip().upper()
    if not _IATA_RE.fullmatch(code):
        return None
    rec = load_airports().get(code)
    return dict(rec) if rec else None


def airport_timezone(iata: Any) -> str | None:
    rec = lookup_airport(iata)
    return str(rec["tz"]) if rec and rec.get("tz") else None


def airport_coords(iata: Any) -> tuple[float, float] | None:
    rec = lookup_airport(iata)
    if rec and isinstance(rec.get("lat"), (int, float)) and isinstance(rec.get("lon"), (int, float)):
        return float(rec["lat"]), float(rec["lon"])
    return None


def parse_iso_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text or _TBD_RE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def is_tbd_date(value: Any) -> bool:
    """Return True ONLY for empty values or explicit TBD placeholders.

    ISO datetimes with time/offset (e.g. '2027-04-01T23:59+09:00') and malformed
    date strings return False so callers distinguish concrete/invalid timestamps from TBD.
    """
    if value is None:
        return True
    text = str(value).strip()
    return not text or bool(_TBD_RE.fullmatch(text))


def parse_utc_offset(value: Any) -> timezone | None:
    """Parse a strict standalone UTC/GMT/numeric offset (never extracting substrings from hybrid garbage)."""
    label = str(value or "").strip()
    if not label:
        return None
    if label.upper() in ("UTC", "GMT", "Z"):
        return timezone.utc
    m = re.fullmatch(r"(?:(?:UTC|GMT)\s*)?([+-])(\d{1,2})(?::?(\d{2}))?", label, re.I)
    if not m:
        return None
    hours, minutes = int(m.group(2)), int(m.group(3) or 0)
    if hours < 24 and minutes < 60:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(timedelta(minutes=(hours * 60 + minutes) * sign))
    return None


def parse_timezone(value: Any, *, allow_iata: bool = True, allow_offset: bool = True) -> tzinfo | None:
    """Resolve an IANA ZoneInfo name FIRST, then optional strict UTC offset or 3-letter IATA airport code."""
    if isinstance(value, (timezone, ZoneInfo)):
        return value
    label = str(value or "").strip()
    if not label:
        return None
    # 1. Resolve full IANA ZoneInfo FIRST so POSIX zones like Etc/GMT+5 resolve to true UTC-5 (not UTC+5).
    if label.upper() not in ("UTC", "GMT", "Z"):
        try:
            return ZoneInfo(label)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    # 2. Optional strict standalone UTC/GMT/numeric offset (never matches hybrid garbage like "Fake/Zone UTC+8").
    if allow_offset:
        offset_tz = parse_utc_offset(label)
        if offset_tz is not None:
            return offset_tz
    elif label.upper() in ("UTC", "GMT"):
        try:
            return ZoneInfo(label.upper())
        except (ZoneInfoNotFoundError, ValueError):
            pass
    # 3. Optional 3-letter IATA airport code lookup.
    if allow_iata and _IATA_RE.fullmatch(label.upper()):
        ap_tz = airport_timezone(label)
        if ap_tz:
            try:
                return ZoneInfo(ap_tz)
            except (ZoneInfoNotFoundError, ValueError):
                return None
    return None


def browser_zone_label(value: Any) -> str:
    """Return a ``data-zone`` value the browser ``Intl`` API understands, without changing accepted inputs.

    IANA names pass through as-is; IATA codes resolve to their airport IANA zone; whole-hour fixed
    offsets (``UTC+9``, ``+09:00``) map to ``Etc/GMT-9`` (POSIX sign), other offsets to ``+HH:MM``.
    Anything unresolvable is returned unchanged (identical to previous behaviour).
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    tz = parse_timezone(raw, allow_iata=True, allow_offset=True)
    if isinstance(tz, ZoneInfo):
        return tz.key
    if isinstance(tz, timezone):
        off = tz.utcoffset(None) or timedelta(0)
        total = int(off.total_seconds() // 60)
        if total == 0:
            return "UTC"
        if total % 60 == 0:
            hours = total // 60
            if -12 <= hours <= 14:
                return f"Etc/GMT{'-' if hours > 0 else '+'}{abs(hours)}"
        sign = "+" if total > 0 else "-"
        return f"{sign}{abs(total) // 60:02d}:{abs(total) % 60:02d}"
    return raw


def resolve_tz_info(value: Any = None, *, iata: Any = None) -> tuple[tzinfo | None, str]:
    """Return (tzinfo_or_None, canonical_iana_name_or_empty)."""
    tz = parse_timezone(value, allow_iata=True) if value not in (None, "") else None
    if tz is None and iata not in (None, ""):
        ap_tz = airport_timezone(iata)
        if ap_tz:
            tz = parse_timezone(ap_tz, allow_iata=False)
    if isinstance(tz, ZoneInfo):
        return tz, tz.key
    return tz, ""


def parse_hhmm(value: Any) -> tuple[int, int] | None:
    """Parse HH:MM (optionally with +N / +N日 or 前一日 / 次日 prefix) -> (minutes_from_day0, day_offset)."""
    text = str(value or "").strip()
    if not text:
        return None
    m = _HHMM_RE.fullmatch(text)
    if not m:
        return None
    prefix, hh_s, mm_s, plus_zh, plus_raw = m.groups()
    hh, mm = int(hh_s), int(mm_s)
    day_offset = int(plus_zh or plus_raw or 0)
    if prefix == "前一日":
        day_offset -= 1
    elif prefix == "次日":
        day_offset += 1
    return day_offset * 1440 + hh * 60 + mm, day_offset


def format_clock(local: datetime, day_date: date) -> str:
    """Format local datetime relative to the trip day's calendar date."""
    diff = (local.date() - day_date).days
    prefix = {0: "", -1: "前一日 ", 1: "次日 "}.get(diff, f"{local:%Y-%m-%d} ")
    return prefix + local.strftime("%H:%M")


def shift_datetime_utc(dt: datetime, delta: timedelta, tz: tzinfo | None = None) -> datetime:
    """Shift a datetime by real elapsed UTC duration (DST spring-gap / autumn-fold safe)."""
    if dt.tzinfo is not None:
        target = tz if tz is not None else dt.tzinfo
        return (dt.astimezone(timezone.utc) + delta).astimezone(target)
    return dt + delta


def elapsed_minutes_utc(start: datetime, end: datetime) -> float:
    """Return real elapsed minutes from start to end using UTC instants when tz-aware."""
    if start.tzinfo is not None and end.tzinfo is not None:
        return (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() / 60.0
    return (end.replace(tzinfo=None) - start.replace(tzinfo=None)).total_seconds() / 60.0


def resolve_local_datetime(
    naive_dt: datetime,
    tz: tzinfo | None,
    *,
    explicit_offset: timezone | None = None,
    tz_name: str = "",
) -> ResolvedInstant:
    """Resolve a naive wall-clock datetime in `tz`, detecting DST spring gaps and autumn folds."""
    if naive_dt.tzinfo is not None:
        naive_dt = naive_dt.replace(tzinfo=None)

    if tz is None:
        if explicit_offset is not None:
            aware = naive_dt.replace(tzinfo=explicit_offset)
            return ResolvedInstant(
                status="ok",
                utc_dt=aware.astimezone(timezone.utc),
                local_dt=aware,
                tz_name="",
            )
        return ResolvedInstant(status="ok", utc_dt=None, local_dt=naive_dt, tz_name="")

    if isinstance(tz, ZoneInfo):
        tz_key = tz_name or tz.key
        candidates: list[tuple[datetime, datetime]] = []
        seen_utc: set[datetime] = set()
        for fold in (0, 1):
            cand_local = naive_dt.replace(tzinfo=tz, fold=fold)
            cand_utc = cand_local.astimezone(timezone.utc)
            roundtrip = cand_utc.astimezone(tz)
            if roundtrip.replace(tzinfo=None) == naive_dt and cand_utc not in seen_utc:
                seen_utc.add(cand_utc)
                candidates.append((cand_utc, roundtrip))

        if len(candidates) == 0:
            return ResolvedInstant(
                status="dst_gap",
                tz_name=tz_key,
                error_code="DST_SPRING_GAP",
                message=f"时刻 {naive_dt:%Y-%m-%d %H:%M} 位于 {tz_key} 夏令时春跳不存在区间（DST spring gap）。",
            )

        if explicit_offset is not None:
            wanted = explicit_offset.utcoffset(None)
            matched = [(u, loc) for (u, loc) in candidates if loc.utcoffset() == wanted]
            if len(matched) == 1:
                u, loc = matched[0]
                return ResolvedInstant(status="ok", utc_dt=u, local_dt=loc, tz_name=tz_key)
            return ResolvedInstant(
                status="invalid_offset",
                tz_name=tz_key,
                error_code="INVALID_UTC_OFFSET",
                message=f"显式 UTC 偏移与 {tz_key} 在 {naive_dt:%Y-%m-%d %H:%M} 的实际时区偏移不匹配。",
            )

        if len(candidates) == 1:
            u, loc = candidates[0]
            return ResolvedInstant(status="ok", utc_dt=u, local_dt=loc, tz_name=tz_key)

        return ResolvedInstant(
            status="dst_fold_ambiguous",
            tz_name=tz_key,
            error_code="DST_FOLD_AMBIGUOUS",
            message=f"时刻 {naive_dt:%Y-%m-%d %H:%M} 位于 {tz_key} 夏令时秋叠重复区间，请补充显式 UTC 偏移消歧。",
        )

    # Fixed UTC offset tzinfo
    if explicit_offset is not None and explicit_offset.utcoffset(None) != tz.utcoffset(None):
        return ResolvedInstant(
            status="invalid_offset",
            tz_name=tz_name,
            error_code="INVALID_UTC_OFFSET",
            message="显式 UTC 偏移与指定固定时区偏移不一致。",
        )
    aware = naive_dt.replace(tzinfo=tz)
    return ResolvedInstant(
        status="ok",
        utc_dt=aware.astimezone(timezone.utc),
        local_dt=aware,
        tz_name=tz_name,
    )


def parse_local_datetime(
    value: Any,
    tz_value: Any = None,
    *,
    iata: Any = None,
    default_date: date | None = None,
    explicit_offset: Any = None,
) -> ResolvedInstant:
    """Parse an ISO-8601 datetime or HH:MM[+N] time string and resolve in IANA/UTC tz."""
    text = str(value or "").strip()
    if not text or _TBD_RE.fullmatch(text):
        return ResolvedInstant(status="tbd", error_code="TBD_DATE", message="日期待定（TBD）。")

    tz, tz_name = resolve_tz_info(tz_value, iata=iata)
    ext_offset = parse_utc_offset(explicit_offset) if explicit_offset not in (None, "") else None

    m_iso = _ISO_DT_RE.fullmatch(text)
    if m_iso:
        date_part, hh_s, mm_s, ss_s, off_s = m_iso.groups()
        d = parse_iso_date(date_part)
        if d is None:
            return ResolvedInstant(status="invalid", error_code="INVALID_DATETIME", message=f"无效日期：{date_part}")
        hh, mm, ss = int(hh_s), int(mm_s), int(ss_s or 0)
        if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
            return ResolvedInstant(status="invalid", error_code="INVALID_DATETIME", message=f"无效时刻：{text}")
        inline_offset = parse_utc_offset(off_s) if off_s else None
        if off_s and inline_offset is None:
            return ResolvedInstant(status="invalid_offset", error_code="INVALID_UTC_OFFSET", message=f"无效 UTC 偏移：{off_s}")
        if inline_offset is not None and ext_offset is not None and inline_offset.utcoffset(None) != ext_offset.utcoffset(None):
            return ResolvedInstant(status="invalid_offset", error_code="INVALID_UTC_OFFSET", message="内嵌偏移与显式偏移冲突。")
        eff_offset = inline_offset or ext_offset
        return resolve_local_datetime(datetime(d.year, d.month, d.day, hh, mm, ss), tz, explicit_offset=eff_offset, tz_name=tz_name)

    parsed_hm = parse_hhmm(text)
    if parsed_hm is not None:
        if default_date is None:
            return ResolvedInstant(status="tbd", error_code="TBD_DATE", message="缺少有效日历日期（TBD）。")
        total_min, _ = parsed_hm
        base = datetime(default_date.year, default_date.month, default_date.day) + timedelta(minutes=total_min)
        return resolve_local_datetime(base, tz, explicit_offset=ext_offset, tz_name=tz_name)

    return ResolvedInstant(status="invalid", error_code="INVALID_DATETIME", message=f"无法解析时刻：{text}")


def resolve_stop_window(stop: dict[str, Any], day: dict[str, Any]) -> dict[str, Any]:
    """Resolve a stop's start, planned end, and hard earliest-leave time in the unified clock."""
    parsed_day = parse_iso_date(day.get("date"))
    tbd = parsed_day is None
    ref_day = parsed_day or date(2026, 1, 1)
    tz_raw = stop.get("zone") or day.get("zone")
    iata = stop.get("iata")
    tz, tz_name = resolve_tz_info(tz_raw, iata=iata)
    # On TBD dates, skip IANA DST evaluation (use floating local wall-clock on nominal ref_day)
    eff_tz = None if tbd else tz

    start_raw = str(stop.get("start") or "").strip()
    start_res = (
        parse_local_datetime(start_raw, eff_tz, default_date=ref_day, explicit_offset=stop.get("start_offset"))
        if start_raw
        else None
    )
    end_raw = str(stop.get("end") or "").strip()
    hm_start = parse_hhmm(start_raw) if (start_raw and not _ISO_DT_RE.fullmatch(start_raw)) else None
    hm_end = parse_hhmm(end_raw) if (end_raw and not _ISO_DT_RE.fullmatch(end_raw)) else None
    # P1-05: cross-midnight bare HH:MM end (e.g. start="23:30", end="02:30"): resolve directly on
    # ref_day + 1 so DST spring-gap / autumn-fold on the next day is propagated instead of falling
    # back to an invalid same-day timestamp 21h earlier.
    end_default_date = ref_day
    if (
        not stop.get("start_offset")
        and not stop.get("end_offset")
        and hm_start is not None
        and hm_end is not None
        and hm_end[1] == 0
        and hm_end[0] < hm_start[0]
    ):
        end_default_date = ref_day + timedelta(days=1)
    end_res = (
        parse_local_datetime(end_raw, eff_tz, default_date=end_default_date, explicit_offset=stop.get("end_offset"))
        if end_raw
        else None
    )

    def _cmp_dt(res: ResolvedInstant | None) -> datetime | None:
        if not res or not res.ok:
            return None
        return res.utc_dt if res.utc_dt is not None else res.local_dt

    start_cmp = _cmp_dt(start_res)
    end_cmp = _cmp_dt(end_res)

    # Also handle ISO start + bare HH:MM end earlier than start
    if (
        end_default_date == ref_day
        and start_res is not None
        and start_res.ok
        and end_res is not None
        and end_res.ok
        and start_cmp is not None
        and end_cmp is not None
        and end_cmp < start_cmp
        and hm_end is not None
        and hm_end[1] == 0
        and end_res.local_dt is not None
    ):
        rolled_naive = end_res.local_dt.replace(tzinfo=None) + timedelta(days=1)
        ext_off = parse_utc_offset(stop.get("end_offset")) if stop.get("end_offset") not in (None, "") else None
        end_res = resolve_local_datetime(rolled_naive, eff_tz, explicit_offset=ext_off, tz_name="" if tbd else tz_name)
        end_cmp = _cmp_dt(end_res)

    required_leave_dt: datetime | None = start_cmp
    required_leave_reason = "start" if start_cmp is not None else ""

    min_dwell = stop.get("min_dwell_min")
    if type(min_dwell) is int and min_dwell >= 0 and start_cmp is not None:
        dwell_dt = start_cmp + timedelta(minutes=min_dwell)
        if required_leave_dt is None or dwell_dt > required_leave_dt:
            required_leave_dt = dwell_dt
            required_leave_reason = "min_dwell_min"

    hard_end_val = stop.get("hard_end")
    hard_end_res: ResolvedInstant | None = None
    if hard_end_val is True and end_cmp is not None:
        hard_end_res = end_res
        if required_leave_dt is None or end_cmp > required_leave_dt:
            required_leave_dt = end_cmp
            required_leave_reason = "hard_end"
    elif isinstance(hard_end_val, str) and hard_end_val.strip():
        hard_end_res = parse_local_datetime(hard_end_val, eff_tz, default_date=ref_day)
        he_cmp = _cmp_dt(hard_end_res)
        if he_cmp is not None and (required_leave_dt is None or he_cmp > required_leave_dt):
            required_leave_dt = he_cmp
            required_leave_reason = "hard_end"

    start_utc = (
        start_res.utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        if (not tbd and start_res is not None and start_res.ok and start_res.utc_dt is not None)
        else ""
    )
    end_utc = (
        end_res.utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        if (not tbd and end_res is not None and end_res.ok and end_res.utc_dt is not None)
        else ""
    )
    cross_midnight = bool(
        start_res is not None
        and start_res.ok
        and end_res is not None
        and end_res.ok
        and start_res.local_dt is not None
        and end_res.local_dt is not None
        and end_res.local_dt.date() > start_res.local_dt.date()
    )

    return {
        "is_tbd_date": tbd,
        "ref_day": ref_day,
        "tz": eff_tz,
        "tz_name": "" if tbd else tz_name,
        "start": start_res,
        "end": end_res,
        "hard_end": hard_end_res,
        "required_leave_dt": required_leave_dt,
        "required_leave_reason": required_leave_reason,
        "planned_end_dt": end_cmp,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "cross_midnight": cross_midnight,
    }


def _fmt_utc_z(dt: datetime | None) -> str:
    if dt is None or dt.tzinfo is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_day_stop_instants(
    day: dict[str, Any],
    *,
    default_tail_min: int | None = None,
) -> list[dict[str, Any]]:
    """Return per-stop UTC [start_utc, end_utc) intervals for the browser Now button.

    Cross-midnight safe; returns empty strings on TBD dates (no fake countdowns).
    When a stop has no explicit `end`, derives `end_utc` from explicit `stay_min`/`dwell_min`/
    `duration_min`, else the next stop's `start_utc` (if strictly after and within 24h),
    else `start_utc + default_tail_min` if requested.
    """
    stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
    day_id = str(day.get("day_id") or "d1").strip()
    windows = [resolve_stop_window(s, day) for s in stops]
    rows: list[dict[str, Any]] = []
    for idx, (stop, win) in enumerate(zip(stops, windows)):
        sid = str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{idx + 1:02d}").strip()
        if win["is_tbd_date"]:
            rows.append({
                "stop_id": sid,
                "index": idx + 1,
                "start_utc": "",
                "end_utc": "",
                "cross_midnight": False,
                "is_tbd_date": True,
                "tz_name": "",
            })
            continue
        start_res = win["start"]
        end_res = win["end"]
        start_dt = start_res.utc_dt if (start_res and start_res.ok and start_res.utc_dt is not None) else None
        end_dt = end_res.utc_dt if (end_res and end_res.ok and end_res.utc_dt is not None) else None
        if start_dt is not None and end_dt is None:
            for key in ("stay_min", "dwell_min", "duration_min"):
                val = stop.get(key)
                if type(val) is int and val > 0:
                    end_dt = start_dt + timedelta(minutes=val)
                    break
        if start_dt is not None and end_dt is None:
            for nxt_win in windows[idx + 1 :]:
                ns = nxt_win.get("start")
                if ns and ns.ok and ns.utc_dt is not None:
                    delta = (ns.utc_dt - start_dt).total_seconds()
                    if 0 < delta <= 24 * 3600:
                        end_dt = ns.utc_dt
                    break
        if start_dt is not None and end_dt is None and type(default_tail_min) is int and default_tail_min > 0:
            end_dt = start_dt + timedelta(minutes=default_tail_min)
        cross = win["cross_midnight"]
        if not cross and start_dt is not None and end_dt is not None and win["tz"] is not None:
            cross = end_dt.astimezone(win["tz"]).date() > start_dt.astimezone(win["tz"]).date()
        rows.append({
            "stop_id": sid,
            "index": idx + 1,
            "start_utc": _fmt_utc_z(start_dt),
            "end_utc": _fmt_utc_z(end_dt),
            "cross_midnight": cross,
            "is_tbd_date": False,
            "tz_name": win["tz_name"],
        })
    return rows


_MEAL_RANGE_RE = re.compile(
    r"^\s*((?:(?:前一日|次日)\s*)?(?:[01]?\d|2[0-3]):[0-5]\d(?:\+\d日|\+\d)?)\s*(?:-|–|—|~|～|至|到)\s*((?:(?:前一日|次日)\s*)?(?:[01]?\d|2[0-3]):[0-5]\d(?:\+\d日|\+\d)?)\s*$"
)


def resolve_meal_window(meal: dict[str, Any], day: dict[str, Any]) -> dict[str, Any]:
    """Resolve a meal entry's `time` (e.g. '12:00-13:00' or '23:30-00:30') or `start`/`end` into UTC [start_utc, end_utc)."""
    start_val = meal.get("start")
    end_val = meal.get("end")
    if not start_val and meal.get("time"):
        raw = str(meal.get("time") or "").strip()
        m = _MEAL_RANGE_RE.fullmatch(raw)
        if m:
            start_val, end_val = m.group(1), m.group(2)
        elif parse_hhmm(raw) is not None or _ISO_DT_RE.fullmatch(raw):
            start_val = raw
    pseudo = {"start": start_val, "end": end_val, "zone": meal.get("zone")}
    win = resolve_stop_window(pseudo, day)
    return {
        "meal_id": str(meal.get("meal_id") or meal.get("id") or "").strip(),
        "start_utc": win["start_utc"],
        "end_utc": win["end_utc"],
        "cross_midnight": win["cross_midnight"],
        "is_tbd_date": win["is_tbd_date"],
        "tz_name": win["tz_name"],
    }


def _compute_single_leg_deadline(
    data: dict[str, Any],
    day: dict[str, Any],
    cities: tuple[str, str],
    points: tuple[dict[str, Any], dict[str, Any]],
    mode: str,
    *,
    arrival_raw: str,
    kind: str,
) -> dict[str, Any]:
    """Compute one latest-departure cutoff and origin-stop conflict classification via the unified clock."""
    label = str(data.get("anchor_label") or ("预约到达" if kind == "booked" else "计划到达"))
    duration, buffer = data.get("duration_min"), data.get("buffer_min")
    basis = str(data.get("basis") or "").strip()
    timetable_verified = bool(data.get("timetable_verified"))
    minutes = [duration, duration] if type(duration) is int else duration

    missing: list[str] = []
    if not (
        isinstance(minutes, (tuple, list))
        and len(minutes) == 2
        and all(type(n) is int and n >= 0 for n in minutes)
        and minutes[0] <= minutes[1]
    ):
        missing.append("已核对的交通耗时")
    if type(buffer) is not int or buffer < 0:
        missing.append("预留缓冲分钟数")
    if kind not in ("target", "booked"):
        missing.append("到达目标类型")
    if not basis:
        missing.append("耗时与缓冲的依据")

    arrival_raw = str(arrival_raw or "").strip()
    parsed_day = parse_iso_date(day.get("date"))
    parsed_arr_date = parse_iso_date(data.get("arrive_date")) if data.get("arrive_date") else None
    iso_match = _ISO_DT_RE.fullmatch(arrival_raw)
    tbd = (parsed_day is None) and (parsed_arr_date is None) and (iso_match is None)
    ref_day = parsed_day or parsed_arr_date or date(2026, 1, 1)

    origin_iata = data.get("origin_iata") or points[0].get("iata")
    dest_iata = data.get("destination_iata") or points[1].get("iata")
    origin_zone = data.get("origin_zone") or points[0].get("zone") or (airport_timezone(origin_iata) if origin_iata else None)
    dest_zone = data.get("destination_zone") or points[1].get("zone") or (airport_timezone(dest_iata) if dest_iata else None)

    cross = bool(
        day.get("zone_note")
        or mode == "flight"
        or cities[0] != cities[1]
        or origin_iata
        or dest_iata
    )
    if not cross or data.get("same_timezone") is True:
        origin_zone = origin_zone or day.get("zone")
        dest_zone = dest_zone or day.get("zone")

    origin_tz, origin_tz_name = resolve_tz_info(origin_zone, iata=origin_iata)
    dest_tz, dest_tz_name = resolve_tz_info(dest_zone, iata=dest_iata)

    if cross or origin_zone or dest_zone or origin_iata or dest_iata:
        if not origin_tz or not dest_tz:
            missing.append("起终点的明确时区")

    error_code = ""
    arr_res: ResolvedInstant | None = None
    if data.get("arrive_date") and parsed_arr_date is None and not is_tbd_date(data.get("arrive_date")):
        missing.append("有效的当地到达日期")
    elif not arrival_raw:
        missing.append("到达目标时刻（HH:MM）")
    else:
        arr_default_date = parsed_arr_date or ref_day
        # On TBD dates, avoid applying DST transitions on placeholder 2026-01-01
        eff_dest_tz = None if tbd else dest_tz
        arr_res = parse_local_datetime(
            arrival_raw,
            eff_dest_tz,
            default_date=arr_default_date,
            explicit_offset=data.get("arrive_offset"),
        )
        if not arr_res.ok:
            error_code = arr_res.error_code
            if arr_res.status == "dst_gap":
                missing.append("有效的非夏令时春跳到达时刻")
            elif arr_res.status == "dst_fold_ambiguous":
                missing.append("夏令时切换处的具体 UTC 偏移或有效时刻")
            elif arr_res.status == "invalid_offset":
                missing.append("与到达时区一致的 UTC 偏移")
            else:
                missing.append("到达目标时刻（HH:MM）")

    verification_type = "timetable_verified" if timetable_verified else "estimated_backcalc"
    verification_badge = "已核实班次时刻" if timetable_verified else "按耗时上界倒推"
    result: dict[str, Any] = {
        "status": "insufficient",
        "latest": "",
        "arrive_by": arrival_raw,
        "anchor_label": label,
        "anchor_kind": kind,
        "duration_min": duration,
        "buffer_min": buffer,
        "basis": basis,
        "verification_type": verification_type,
        "verification_badge": verification_badge,
        "missing": missing,
        "latest_iso": "",
        "display": "最晚离开待核实",
        "explanation": "",
        "is_tbd_date": tbd,
        "error_code": error_code,
        "conflict": "none",
        "conflict_message": "",
        "required_leave": "",
        "origin_tz": origin_tz_name,
        "dest_tz": dest_tz_name,
    }

    if missing or arr_res is None or not arr_res.ok:
        result["explanation"] = "请补充" + "、".join(missing)
        return result

    at_base = arr_res.utc_dt if arr_res.utc_dt is not None else arr_res.local_dt
    assert at_base is not None
    try:
        bound_base = at_base - timedelta(minutes=minutes[1] + buffer)
    except OverflowError:
        result["missing"].append("有效的路程和缓冲范围")
        result["explanation"] = "路程和缓冲超出有效日期范围"
        return result

    eff_origin_tz = None if tbd else origin_tz
    if eff_origin_tz is not None and bound_base.tzinfo is not None:
        bound_local = bound_base.astimezone(eff_origin_tz)
    else:
        bound_local = bound_base

    local_arrival = arr_res.local_dt or at_base
    result["latest"] = format_clock(bound_local, ref_day)
    result["arrive_by"] = format_clock(local_arrival, ref_day)
    duration_label = str(minutes[1]) if minutes[0] == minutes[1] else f"{minutes[0]}–{minutes[1]}"
    result.update(
        status="calculated",
        latest_iso="" if tbd else bound_local.isoformat(timespec="minutes"),
        display=f"最晚 {result['latest']} 离开",
        explanation=f"[{verification_badge}] {label} {result['arrive_by']} · 路程 {duration_label} 分钟 · 缓冲 {buffer} 分钟 · {basis}",
    )

    # Evaluate conflict against origin stop window (never emit hard conflicts on TBD dates)
    if not tbd:
        win = resolve_stop_window(points[0], day)
        bound_cmp = bound_base
        req_dt = win["required_leave_dt"]
        planned_end_dt = win["planned_end_dt"]

        # Align naive vs aware if one side lacked tz
        if req_dt is not None and (req_dt.tzinfo is None) != (bound_cmp.tzinfo is None):
            req_dt = req_dt.replace(tzinfo=None)
            bound_cmp_req = bound_local.replace(tzinfo=None)
        else:
            bound_cmp_req = bound_cmp

        if req_dt is not None:
            req_local = req_dt.astimezone(eff_origin_tz) if (eff_origin_tz and req_dt.tzinfo is not None) else req_dt
            result["required_leave"] = format_clock(req_local, ref_day)
            if bound_cmp_req < req_dt:
                reason_lbl = {
                    "start": f"该站开始时刻 {points[0].get('start')}",
                    "min_dwell_min": f"最小必须停留 {points[0].get('min_dwell_min')} 分钟后（{result['required_leave']}）",
                    "hard_end": f"硬结束时刻 {result['required_leave']}",
                }.get(win["required_leave_reason"], result["required_leave"])
                if kind == "booked":
                    result["conflict"] = "hard"
                    result["conflict_message"] = (
                        f"硬预约时间冲突：赶往「{points[1].get('name', '')}」最晚需 {result['latest']} 离开「{points[0].get('name', '')}」，"
                        f"早于{reason_lbl}。"
                    )
                else:
                    result["conflict"] = "soft"
                    result["conflict_message"] = (
                        f"软目标时间偏紧：赶往「{points[1].get('name', '')}」按耗时上界+缓冲最晚需 {result['latest']} 离开「{points[0].get('name', '')}」，"
                        f"早于{reason_lbl}。"
                    )
                return result

        if planned_end_dt is not None:
            if (planned_end_dt.tzinfo is None) != (bound_cmp.tzinfo is None):
                pe_cmp = planned_end_dt.replace(tzinfo=None)
                b_cmp = bound_local.replace(tzinfo=None)
                at_cmp = local_arrival.replace(tzinfo=None)
            else:
                pe_cmp = planned_end_dt
                b_cmp = bound_cmp
                at_cmp = at_base

            if b_cmp < pe_cmp:
                if kind == "booked":
                    result["conflict"] = "compress_planned"
                    result["conflict_message"] = (
                        f"硬预约压缩前站计划时长：最晚需 {result['latest']} 离开「{points[0].get('name', '')}」（早于计划结束 {points[0].get('end')}），"
                        f"需提前离站以确保赶上预约。"
                    )
                elif pe_cmp + timedelta(minutes=minutes[0]) > at_cmp:
                    result["conflict"] = "soft"
                    result["conflict_message"] = (
                        f"软目标时间偏紧：「{points[0].get('name', '')}」计划结束 {points[0].get('end')} 加上最短路程 {minutes[0]} 分钟已晚于目标到达 {result['arrive_by']}（最晚离开 {result['latest']}）。"
                    )
                else:
                    result["conflict"] = "tight_buffer"
                    result["conflict_message"] = (
                        f"缓冲偏紧提示：按耗时上界+缓冲最晚需 {result['latest']} 离开（早于计划结束 {points[0].get('end')}），"
                        f"若按最短路程 {minutes[0]} 分钟仍可赶上 {result['arrive_by']}。"
                    )

    return result


def compute_leg_deadlines(
    data: dict[str, Any],
    day: dict[str, Any],
    cities: tuple[str, str],
    points: tuple[dict[str, Any], dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    """Evaluate every arrival deadline field on a leg independently, keeping HARD and SOFT separate.

    P0-A: Soft `arrive_by` (anchor_kind="target"/omitted) NEVER shadows hard `deadline_iso`
    or `arrive_by_hard`. Each present hard field is evaluated as `booked`; soft `arrive_by`
    is evaluated separately as `target`.
    """
    if not any(key in data for key in ("arrive_by", "arrive_by_hard", "deadline_iso", "anchor_label", "anchor_kind")):
        return []

    specs: list[tuple[str, str]] = []
    if str(data.get("deadline_iso") or "").strip():
        specs.append((str(data.get("deadline_iso")).strip(), "booked"))
    if str(data.get("arrive_by_hard") or "").strip():
        specs.append((str(data.get("arrive_by_hard")).strip(), "booked"))

    ab_raw = str(data.get("arrive_by") or "").strip()
    if ab_raw:
        ab_kind = str(data.get("anchor_kind") or "target").strip() or "target"
        specs.append((ab_raw, ab_kind))
    elif not specs:
        # Leg has anchor_label/anchor_kind (or empty arrive_by/deadline_iso/arrive_by_hard) without value -> insufficient
        fallback_kind = (
            "booked"
            if ("arrive_by_hard" in data or "deadline_iso" in data)
            else (str(data.get("anchor_kind") or "target").strip() or "target")
        )
        specs.append(("", fallback_kind))

    return [
        _compute_single_leg_deadline(data, day, cities, points, mode, arrival_raw=arr, kind=knd)
        for arr, knd in specs
    ]


def _deadline_sort_key(dl: dict[str, Any], day: dict[str, Any]) -> tuple[int, float]:
    iso = str(dl.get("latest_iso") or "").strip()
    if iso:
        parsed = parse_local_datetime(iso)
        if parsed.ok and parsed.utc_dt is not None:
            return (0, parsed.utc_dt.timestamp())
        if parsed.ok and parsed.local_dt is not None:
            return (0, parsed.local_dt.replace(tzinfo=timezone.utc).timestamp())
    latest = str(dl.get("latest") or "").strip()
    if latest:
        ref = parse_iso_date(day.get("date")) or date(2026, 1, 1)
        parsed = parse_local_datetime(latest, default_date=ref)
        if parsed.ok and parsed.local_dt is not None:
            return (0, parsed.local_dt.replace(tzinfo=timezone.utc).timestamp())
    return (1, float("inf"))


def compute_leg_deadline(
    data: dict[str, Any],
    day: dict[str, Any],
    cities: tuple[str, str],
    points: tuple[dict[str, Any], dict[str, Any]],
    mode: str,
) -> dict[str, Any] | None:
    """Compute primary latest-departure cutoff (earliest HARD deadline wins; soft NEVER masks hard)."""
    dls = compute_leg_deadlines(data, day, cities, points, mode)
    if not dls:
        return None
    hard_dls = [d for d in dls if d.get("anchor_kind") == "booked"]
    pool = hard_dls if hard_dls else dls
    # Fail closed if any constraint in the active pool is insufficient
    for d in pool:
        if d.get("status") != "calculated":
            return d
    return min(pool, key=lambda d: _deadline_sort_key(d, day))


def evaluate_flight(flight: dict[str, Any]) -> dict[str, Any]:
    """Validate and compute UTC/IANA timestamps and duration for a structured flights[] entry."""
    errors: list[tuple[str, str]] = []
    warnings: list[tuple[str, str]] = []

    dep_iata_raw = str(flight.get("dep_iata") or "").strip().upper()
    arr_iata_raw = str(flight.get("arr_iata") or "").strip().upper()
    dep_ap = lookup_airport(dep_iata_raw) if dep_iata_raw else None
    arr_ap = lookup_airport(arr_iata_raw) if arr_iata_raw else None

    if dep_iata_raw and not _IATA_RE.fullmatch(dep_iata_raw):
        errors.append(("INVALID_FLIGHT_IATA", f"起飞机场代码格式无效：{dep_iata_raw}（需 3 位字母 IATA）。"))
    elif dep_iata_raw and dep_ap is None:
        if flight.get("dep_tz"):
            warnings.append(("UNKNOWN_AIRPORT_IATA", f"起飞机场 {dep_iata_raw} 不在内置机场库中，已按显式 dep_tz 解析。"))
        else:
            errors.append(("UNKNOWN_FLIGHT_TZ", f"起飞机场 {dep_iata_raw} 不在内置机场库且未提供 dep_tz。"))

    if arr_iata_raw and not _IATA_RE.fullmatch(arr_iata_raw):
        errors.append(("INVALID_FLIGHT_IATA", f"到达机场代码格式无效：{arr_iata_raw}（需 3 位字母 IATA）。"))
    elif arr_iata_raw and arr_ap is None:
        if flight.get("arr_tz"):
            warnings.append(("UNKNOWN_AIRPORT_IATA", f"到达机场 {arr_iata_raw} 不在内置机场库中，已按显式 arr_tz 解析。"))
        else:
            errors.append(("UNKNOWN_FLIGHT_TZ", f"到达机场 {arr_iata_raw} 不在内置机场库且未提供 arr_tz。"))

    dep_tz_raw = flight.get("dep_tz")
    arr_tz_raw = flight.get("arr_tz")
    if dep_tz_raw and parse_timezone(dep_tz_raw, allow_iata=False) is None:
        errors.append(("INVALID_FLIGHT_TZ", f"起飞时区无效：{dep_tz_raw}。"))
    if arr_tz_raw and parse_timezone(arr_tz_raw, allow_iata=False) is None:
        errors.append(("INVALID_FLIGHT_TZ", f"到达时区无效：{arr_tz_raw}。"))

    dep_res = parse_local_datetime(flight.get("dep_local"), dep_tz_raw, iata=dep_iata_raw) if flight.get("dep_local") else None
    arr_res = parse_local_datetime(flight.get("arr_local"), arr_tz_raw, iata=arr_iata_raw) if flight.get("arr_local") else None

    for label, res in (("起飞", dep_res), ("到达", arr_res)):
        if res is None or res.status == "tbd":
            continue
        if res.status == "dst_gap":
            errors.append(("DST_SPRING_GAP", f"航班{label}时刻触发夏令时春跳空档：{res.message}"))
        elif res.status == "dst_fold_ambiguous":
            warnings.append(("DST_FOLD_AMBIGUOUS", f"航班{label}时刻位于夏令时秋叠区间，请补充显式 UTC 偏移：{res.message}"))
        elif not res.ok:
            errors.append((res.error_code or "INVALID_FLIGHT_TIME", f"航班{label}时刻无效：{res.message}"))

    duration_min: int | None = None
    cross_midnight = False
    if dep_res and dep_res.ok and arr_res and arr_res.ok:
        if dep_res.utc_dt is not None and arr_res.utc_dt is not None:
            delta_s = (arr_res.utc_dt - dep_res.utc_dt).total_seconds()
            if delta_s <= 0:
                errors.append(("FLIGHT_TIME_INVERTED", f"航班到达 UTC 时刻早于或等于起飞时刻（{flight.get('dep_local')} -> {flight.get('arr_local')}）。"))
            else:
                duration_min = int(round(delta_s / 60))
        elif (
            dep_res.local_dt is not None
            and arr_res.local_dt is not None
            and dep_res.local_dt.tzinfo is None
            and arr_res.local_dt.tzinfo is None
        ):
            delta_s = (arr_res.local_dt - dep_res.local_dt).total_seconds()
            if delta_s <= 0:
                errors.append(("FLIGHT_TIME_INVERTED", f"航班到达时刻早于或等于起飞时刻（{flight.get('dep_local')} -> {flight.get('arr_local')}）。"))
            else:
                duration_min = int(round(delta_s / 60))
        if dep_res.local_dt and arr_res.local_dt:
            cross_midnight = arr_res.local_dt.date() > dep_res.local_dt.date()

    fcu = str(flight.get("free_cancel_until") or "").strip()
    if fcu and not is_tbd_date(fcu):
        if parse_iso_date(fcu) is None:
            fcu_res = parse_local_datetime(fcu, dep_tz_raw, iata=dep_iata_raw)
            if not fcu_res.ok and fcu_res.status != "tbd":
                warnings.append(("INVALID_FLIGHT_DEADLINE", f"免费取消截止时刻格式无效：{fcu}。"))

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "dep": dep_res,
        "arr": arr_res,
        "duration_min": duration_min,
        "cross_midnight": cross_midnight,
        "dep_airport": dep_ap,
        "arr_airport": arr_ap,
    }


_BOOKING_DL_TIMED_RE = re.compile(
    r"(?<!\d)(\d{4}-\d{2}-\d{2})[T\s]+(\d{1,2}:\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?"
    r"(?:\s*(Z|[+-]\d{2}:?\d{2}))?"
    r"(?=$|\s|[,，；;。!！?？/／、|（(）)\[\]~〜—–\-]|\.(?!\d)|前|之前|以前|截止|整|起|左右)",
    re.IGNORECASE,
)
_BOOKING_DL_MALFORMED_T_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[Tt](?=$|\s|\S)|\s+\d{1,2}:|\s*[+-]\d{2}:?\d{2})",
    re.IGNORECASE,
)
_BOOKING_DL_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def resolve_booking_deadline_raw(booking: dict[str, Any]) -> tuple[str, Any, str]:
    """Return ``(field_name, raw_value, trimmed_text)`` preferring non-blank ``action_by`` over ``deadline``.

    Single source of truth shared by ``validator``, ``calendar_sync``, and ``extras_export`` so
    whitespace-only ``action_by`` always falls back consistently to ``deadline``.
    """
    raw_ab = booking.get("action_by")
    txt_ab = str(raw_ab or "").strip()
    if txt_ab:
        return "action_by", raw_ab, txt_ab
    raw_dl = booking.get("deadline")
    return "deadline", raw_dl, str(raw_dl or "").strip()


def parse_booking_deadline(
    raw_value: Any,
    *,
    zone: Any = None,
    fallback_zone: Any = None,
) -> dict[str, Any]:
    """Offset-aware parser for booking action_by / deadline shared by calendar_sync and extras_export.

    Returns dict with `kind` in `{"timed", "all_day", "invalid", "none"}`:
    - `timed`: preserves full ISO timestamps (including fractional seconds, seconds, and explicit UTC offsets)
      and localized suffixes (e.g. `2027-04-01 18:00前`, `2027-04-01 18:00.`), resolves named IANA zones,
      and rejects invalid UTC offsets (e.g. `+05:75`, `+25:00`).
    - `all_day`: returned ONLY for genuinely date-only inputs (malformed timed inputs like `2027-04-01T` or
      `2027-04-01Tinvalid` return `invalid`, never silently degrading to all-day).
    """
    text = str(raw_value or "").strip()
    if not text or is_tbd_date(text):
        return {"kind": "none"}

    m_timed = _BOOKING_DL_TIMED_RE.search(text)
    if m_timed:
        d_str, hm_str, sec_str, frac_str, off_raw = (
            m_timed.group(1),
            m_timed.group(2),
            m_timed.group(3),
            m_timed.group(4),
            m_timed.group(5),
        )
        d = parse_iso_date(d_str)
        if d is None:
            return {"kind": "invalid"}
        hh_s, mm_s = hm_str.split(":")
        hh, mm = int(hh_s), int(mm_s)
        ss = int(sec_str) if sec_str else 0
        if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
            return {"kind": "invalid"}
        us = int(frac_str[:6].ljust(6, "0")) if frac_str else 0
        if off_raw:
            off_clean = off_raw.strip()
            if off_clean.upper() == "Z":
                off_tz: timezone | None = timezone.utc
            else:
                m_off = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", off_clean)
                if not m_off:
                    return {"kind": "invalid"}
                oh, om = int(m_off.group(2)), int(m_off.group(3))
                if not (0 <= oh <= 14 and 0 <= om <= 59 and (oh < 14 or om == 0)):
                    return {"kind": "invalid"}
                sign = 1 if m_off.group(1) == "+" else -1
                off_tz = timezone(timedelta(minutes=(oh * 60 + om) * sign))
            try:
                aware_dt = datetime(d.year, d.month, d.day, hh, mm, ss, us, tzinfo=off_tz)
            except ValueError:
                return {"kind": "invalid"}
            utc_dt = aware_dt.astimezone(timezone.utc)
            tz_name = ""
            tz_val = zone or fallback_zone
            if tz_val:
                tz_obj, resolved_name = resolve_tz_info(tz_val)
                if tz_obj is not None and resolved_name:
                    cand = utc_dt.astimezone(tz_obj)
                    if cand.utcoffset() == aware_dt.utcoffset():
                        aware_dt = cand
                        tz_name = resolved_name
            return {"kind": "timed", "local_dt": aware_dt, "utc_dt": utc_dt, "tz_name": tz_name}

        tz_val = zone or fallback_zone
        tz_obj, _ = resolve_tz_info(tz_val) if tz_val else (None, "")
        res = parse_local_datetime(f"{d_str} {hh:02d}:{mm:02d}", tz_obj)
        if not res.ok or res.local_dt is None:
            return {"kind": "invalid"}
        local_dt = res.local_dt.replace(second=ss, microsecond=us)
        utc_dt = res.utc_dt.replace(second=ss, microsecond=us) if res.utc_dt is not None else None
        return {"kind": "timed", "local_dt": local_dt, "utc_dt": utc_dt, "tz_name": res.tz_name}

    if _BOOKING_DL_MALFORMED_T_RE.search(text):
        return {"kind": "invalid"}

    m_date = _BOOKING_DL_DATE_RE.search(text)
    if not m_date:
        return {"kind": "none"}
    d = parse_iso_date(m_date.group(1))
    if d is None:
        return {"kind": "invalid"}
    return {"kind": "all_day", "date": d}
