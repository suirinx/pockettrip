"""Shared flight helpers (v5.0): ONE flight resolver, ONE public-link builder, ONE ETA parser.

Consumers: ``flight_status.py``, ``recheck.py``, ``handbook.py`` (#prep links), ``travel_cli``
(``flight-status`` / ``flight-delay``).  All snapshot keys, ``--list`` output and recheck
cascades must use :func:`resolve_flight` + :func:`flight_key` so they never disagree.

Privacy: :func:`public_status_links` builds URLs ONLY from the validated carrier code, the
public flight number and the origin-local departure date.  It never reads
``official_manage_url`` (or any other user-supplied URL / query string), so PNR, ticket
numbers, e-mail or tokens embedded in a manage-booking link can never leak.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo
import re
from typing import Any, Iterable, Mapping
from urllib.parse import quote, quote_plus, urlencode

from boundary import sanitize_public_text, sanitize_public_text_urls, sanitize_public_url

__all__ = [
    "FlightResolutionError",
    "FlightNotFoundError",
    "AmbiguousFlightError",
    "AmbiguousTimeError",
    "normalize_carrier",
    "normalize_flight_code",
    "flight_local_date",
    "flight_key",
    "resolve_flight",
    "resolve_flight_ref",
    "public_status_links",
    "sanitize_public_url",
    "sanitize_public_text_urls",
    "sanitize_public_text",
    "AIRLINE_STATUS_HOME",
    "parse_eta",
    "eta_delta_minutes",
    "merge_status_fields",
    "ETA_MAX_BARE_DELTA_MIN",
]

ETA_MAX_BARE_DELTA_MIN = 12 * 60


class FlightResolutionError(ValueError):
    """Base class: the requested flight cannot be resolved to exactly one entry."""


class FlightNotFoundError(FlightResolutionError):
    """No flight matches the given id / number / date / origin."""


class AmbiguousFlightError(FlightResolutionError):
    """More than one flight matches; caller must pass ``flight_id`` or ``local_date``/``origin``.

    ``candidates`` holds ``flight_key()`` of each match (no private data)."""

    def __init__(self, message: str, candidates: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.candidates = tuple(candidates)


class AmbiguousTimeError(ValueError):
    """A wall-clock time cannot be placed on one unique instant (cross-midnight / DST)."""


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_CARRIER_RE = re.compile(r"^[A-Z0-9]{2,3}$")
_CODE_RE = re.compile(r"^([A-Z0-9]{2}[A-Z]?)(\d{1,4}[A-Z]?)$")
_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _squash(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()


def normalize_carrier(value: Any) -> str:
    """'mu ' -> 'MU'; returns '' unless it looks like a 2-3 char IATA/ICAO designator."""
    car = _squash(value)
    return car if _CARRIER_RE.fullmatch(car) else ""


def normalize_flight_code(flight_or_no: Any, carrier: Any = None) -> str:
    """Canonical public flight code, e.g. ``{'carrier':'MU','flight_no':'523'}`` -> ``'MU523'``,
    ``'mu 523'`` -> ``'MU523'``.  Returns '' when nothing usable is present."""
    if isinstance(flight_or_no, Mapping):
        carrier = flight_or_no.get("carrier") if carrier is None else carrier
        flight_or_no = flight_or_no.get("flight_no")
    fno = _squash(flight_or_no)
    car = normalize_carrier(carrier)
    if not fno:
        return ""
    if car and not fno.startswith(car):
        fno = car + fno
    return fno[:10]


def _code_carrier(code: str) -> str:
    m = _CODE_RE.fullmatch(code or "")
    if not m:
        return ""
    return m.group(1)


def flight_local_date(flight: Mapping[str, Any]) -> str:
    """Origin-local departure date ``YYYY-MM-DD`` from ``dep_local`` (fallback ``date``); '' if TBD."""
    for key in ("dep_local", "date"):
        m = _DATE_PREFIX_RE.match(str(flight.get(key) or "").strip())
        if m:
            return m.group(1)
    return ""


def flight_key(flight: Mapping[str, Any]) -> str:
    """Stable snapshot / list key: ``flight_id`` when present, else ``<CODE>@<origin-local date>``
    (``<CODE>@TBD`` when the date is unknown)."""
    fid = str(flight.get("flight_id") or "").strip()
    if fid:
        return fid
    code = normalize_flight_code(flight) or "UNKNOWN"
    return f"{code}@{flight_local_date(flight) or 'TBD'}"


def _origin_of(flight: Mapping[str, Any]) -> str:
    return _squash(flight.get("dep_iata") or flight.get("origin"))


# ---------------------------------------------------------------------------
# Resolver
# ---------------------------------------------------------------------------

def resolve_flight(
    flights: Iterable[Any] | None,
    *,
    flight_id: str | None = None,
    flight_no: str | None = None,
    local_date: str | None = None,
    origin: str | None = None,
) -> dict[str, Any]:
    """Return the single matching flight dict (the original object, not a copy).

    Order:
      1. ``flight_id`` given -> exact (whitespace-trimmed, case-sensitive) ``flight_id`` match.
         If no flight has that id, it is NOT reinterpreted as a flight number (use
         :func:`resolve_flight_ref` for CLI free-text).  ``FlightNotFoundError`` otherwise.
      2. ``flight_no`` -> canonical code match (carrier-prefixed), then narrowed by
         ``local_date`` (origin-local ``dep_local`` date) and ``origin`` (IATA).
      3. Still >1 candidate -> ``AmbiguousFlightError`` (never "first wins").
    """
    pool = [f for f in (flights or []) if isinstance(f, dict)]
    if flight_id is not None and str(flight_id).strip():
        wanted = str(flight_id).strip()
        hits = [f for f in pool if str(f.get("flight_id") or "").strip() == wanted]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise AmbiguousFlightError(f"trip.flights[] 中存在重复的 flight_id：{wanted}", [wanted] * len(hits))
        raise FlightNotFoundError(f"未找到 flight_id 为 {wanted!r} 的航班。")

    code = normalize_flight_code(flight_no)
    if not code:
        raise FlightNotFoundError("请提供 flight_id 或航班号。")
    hits = [f for f in pool if normalize_flight_code(f) == code]
    if not hits:
        # tolerate input without carrier prefix (e.g. '523' vs 'MU523')
        def _num_part(flt: Mapping[str, Any]) -> str:
            c = normalize_flight_code(flt)
            m = _CODE_RE.fullmatch(c)
            return m.group(2) if m else ""

        hits = [f for f in pool if _squash(f.get("flight_no")) == code or _num_part(f) == code]
    if local_date:
        d = str(local_date).strip()[:10]
        hits = [f for f in hits if flight_local_date(f) == d]
    if origin:
        o = _squash(origin)
        hits = [f for f in hits if _origin_of(f) == o]
    if not hits:
        extra = "".join(
            [f"，日期 {local_date}" if local_date else "", f"，出发地 {origin}" if origin else ""]
        )
        raise FlightNotFoundError(f"未找到航班 {code}{extra}。")
    if len(hits) > 1:
        keys = [flight_key(f) for f in hits]
        raise AmbiguousFlightError(
            f"航班号 {code} 对应多个航段（{', '.join(keys)}），请用 --flight <flight_id> 或补充出发当地日期区分。",
            keys,
        )
    return hits[0]


def resolve_flight_ref(
    flights: Iterable[Any] | None,
    ref: str,
    *,
    local_date: str | None = None,
    origin: str | None = None,
) -> dict[str, Any]:
    """CLI free-text helper: ``ref`` is tried as an exact ``flight_id`` first, then as a flight
    number (with optional ``local_date`` / ``origin`` disambiguation).  Also accepts the
    ``CODE@YYYY-MM-DD`` form produced by :func:`flight_key`."""
    pool = [f for f in (flights or []) if isinstance(f, dict)]
    text = str(ref or "").strip()
    if not text:
        raise FlightNotFoundError("请提供航班标识。")
    if any(str(f.get("flight_id") or "").strip() == text for f in pool):
        return resolve_flight(pool, flight_id=text)
    if "@" in text and local_date is None:
        text, _, maybe_date = text.partition("@")
        if maybe_date and maybe_date.upper() != "TBD":
            local_date = maybe_date
    return resolve_flight(pool, flight_no=text, local_date=local_date, origin=origin)


# ---------------------------------------------------------------------------
# Public status links
# ---------------------------------------------------------------------------

# Curated official homepages / flight-status pages (no query strings).  Unknown carriers
# simply get no ``airline_official`` link.
AIRLINE_STATUS_HOME: dict[str, str] = {
    "MU": "https://www.ceair.com/",
    "FM": "https://www.ceair.com/",
    "CA": "https://www.airchina.com.cn/",
    "CZ": "https://www.csair.com/",
    "HU": "https://www.hainanairlines.com/",
    "HO": "https://www.juneyaoair.com/",
    "9C": "https://www.ch.com/",
    "ZH": "https://www.shenzhenair.com/",
    "MF": "https://www.xiamenair.com/",
    "3U": "https://www.sichuanair.com/",
    "SC": "https://www.sda.cn/",
    "KN": "https://www.flycua.com/",
    "JL": "https://www.jal.co.jp/",
    "NH": "https://www.ana.co.jp/",
    "MM": "https://www.flypeach.com/",
    "GK": "https://www.jetstar.com/",
    "IJ": "https://www.springjapan.com/",
    "BC": "https://www.skymark.co.jp/",
    "KE": "https://www.koreanair.com/",
    "OZ": "https://flyasiana.com/",
    "7C": "https://www.jejuair.net/",
    "TW": "https://www.twayair.com/",
    "LJ": "https://www.jinair.com/",
    "CX": "https://www.cathaypacific.com/",
    "UO": "https://www.hkexpress.com/",
    "HX": "https://www.hongkongairlines.com/",
    "NX": "https://www.airmacau.com.mo/",
    "BR": "https://www.evaair.com/",
    "CI": "https://www.china-airlines.com/",
    "IT": "https://www.tigerairtw.com/",
    "JX": "https://www.starlux-airlines.com/",
    "SQ": "https://www.singaporeair.com/",
    "TR": "https://www.flyscoot.com/",
    "TG": "https://www.thaiairways.com/",
    "FD": "https://www.airasia.com/",
    "AK": "https://www.airasia.com/",
    "D7": "https://www.airasia.com/",
    "VJ": "https://www.vietjetair.com/",
    "VN": "https://www.vietnamairlines.com/",
    "PR": "https://www.philippineairlines.com/",
    "5J": "https://www.cebupacificair.com/",
}


def public_status_links(flight: Mapping[str, Any]) -> dict[str, str]:
    """Clean public lookup links built ONLY from carrier + public flight number (+ dep date).

    Keys (only present when buildable): ``airline_official`` (curated homepage, no query),
    ``umetrip`` (航旅纵横), ``variflight`` (飞常准), ``flightaware``, ``google_search``.
    ``official_manage_url`` and every other user-supplied URL are ignored on purpose.
    """
    if not isinstance(flight, Mapping):
        return {}
    code = normalize_flight_code(flight)
    if code and not _CODE_RE.fullmatch(code):
        code = ""
    carrier = normalize_carrier(flight.get("carrier")) or _code_carrier(code)
    dep_date = flight_local_date(flight)
    links: dict[str, str] = {}
    home = AIRLINE_STATUS_HOME.get(carrier)
    if home:
        links["airline_official"] = home
    if code:
        params = {"flightNo": code}
        if dep_date:
            params["date"] = dep_date
        links["umetrip"] = "https://www.umetrip.com/mskyweb/fs/fc.do?" + urlencode(params)
        links["variflight"] = f"https://www.variflight.com/flight/fnum/{quote(code)}.html"
        links["flightaware"] = f"https://www.flightaware.com/live/flight/{quote(code)}"
        links["google_search"] = f"https://www.google.com/search?q={quote_plus(code + ' flight status')}"
    else:
        links["umetrip"] = "https://www.umetrip.com/"
        links["variflight"] = "https://www.variflight.com/"
    return links


# ---------------------------------------------------------------------------
# ETA parsing
# ---------------------------------------------------------------------------

_FULL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})(?::\d{2})?\s*(Z|[+-]\d{2}:?\d{2})?$", re.I)
_REL_RE = re.compile(
    r"^(?:(次日|翌日|前一日)\s*)?(\d{1,2}):(\d{2})\s*(?:\(?\s*([+-])\s*(\d)\s*(?:d|日|天)?\s*\)?)?$",
    re.I,
)


def _resolve_tz(tz: Any) -> tzinfo | None:
    if tz is None or tz == "":
        return None
    if isinstance(tz, tzinfo):
        return tz
    try:
        from time_calc import parse_timezone  # local import keeps module import-light
    except Exception:  # pragma: no cover - time_calc always ships alongside
        parse_timezone = None  # type: ignore[assignment]
    if parse_timezone is not None:
        res = parse_timezone(tz)
        if res is not None:
            return res
    raise ValueError(f"无法识别的时区：{tz!r}")


def _place_wall_clock(naive: datetime, tz: tzinfo | None, label: str) -> datetime:
    """Attach ``tz`` to a wall-clock time, rejecting DST gaps and folds."""
    if tz is None:
        return naive
    a = naive.replace(tzinfo=tz, fold=0)
    b = naive.replace(tzinfo=tz, fold=1)
    off_a, off_b = a.utcoffset(), b.utcoffset()
    if off_a != off_b:
        # Either a gap (wall time does not exist) or a fold (occurs twice).
        roundtrip = a.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
        if roundtrip != naive:
            raise AmbiguousTimeError(f"{label} 落在夏令时跳变的空档里（当地不存在该时刻），请核对后写带偏移的完整时间，例如 2026-03-29 03:30+02:00。")
        raise AmbiguousTimeError(f"{label} 在夏令时回拨时段出现两次，请写带偏移的完整时间，例如 2026-10-25 02:30+01:00。")
    return a


def _parse_scheduled(scheduled_local_iso: Any, tz: tzinfo | None) -> datetime:
    if isinstance(scheduled_local_iso, datetime):
        dt = scheduled_local_iso
    else:
        text = str(scheduled_local_iso or "").strip()
        m = _FULL_RE.fullmatch(text)
        if not m:
            raise ValueError(f"计划时刻无法解析（需要 YYYY-MM-DD HH:MM）：{text!r}")
        dt = _full_from_match(m, tz, label="计划时刻")
    if dt.tzinfo is None and tz is not None:
        dt = _place_wall_clock(dt, tz, "计划时刻")
    elif dt.tzinfo is not None and tz is not None:
        dt = dt.astimezone(tz)
    return dt


def _full_from_match(m: re.Match[str], tz: tzinfo | None, *, label: str) -> datetime:
    d = date.fromisoformat(m.group(1))
    hh, mm = int(m.group(2)), int(m.group(3))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"{label} 时刻超出范围：{m.group(0)!r}")
    naive = datetime(d.year, d.month, d.day, hh, mm)
    off = m.group(4)
    if off:
        if off.upper() == "Z":
            fixed = timezone.utc
        else:
            sign = 1 if off[0] == "+" else -1
            digits = off[1:].replace(":", "")
            fixed = timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
        aware = naive.replace(tzinfo=fixed)
        return aware.astimezone(tz) if tz is not None else aware
    return naive


def parse_eta(value: Any, *, scheduled_local_iso: Any, tz: Any) -> datetime:
    """Parse a user-entered estimated time against the scheduled local time.

    Accepted forms (wall clock in ``tz``, the airport's local zone):
      * ``YYYY-MM-DD HH:MM`` (``T`` separator and an explicit ``+09:00``/``Z`` offset allowed);
      * ``HH:MM+1d`` / ``HH:MM-1d`` (also ``+1`` / ``+1日`` / ``次日 HH:MM`` / ``前一日 HH:MM``),
        offset relative to the scheduled LOCAL date, max ±2 days;
      * bare ``HH:MM`` ONLY when it lands within 12 h of the scheduled time on the SAME local
        date.  Otherwise (e.g. scheduled 23:40, user typed ``00:20``) raise
        :class:`AmbiguousTimeError` -- never silently roll the date.

    Returns a datetime in ``tz`` (aware when ``tz`` or an explicit offset is known, naive
    only if neither the scheduled time nor ``tz`` carry zone info).  DST gaps / folds raise
    :class:`AmbiguousTimeError`.  Malformed input raises ``ValueError``.
    """
    tzi = _resolve_tz(tz)
    sched = _parse_scheduled(scheduled_local_iso, tzi)
    if tzi is None and sched.tzinfo is not None:
        tzi = sched.tzinfo
    text = str(value or "").strip()
    if not text:
        raise ValueError("预计时刻为空。")
    text = text.replace("：", ":").replace("＋", "+").replace("－", "-")

    m = _FULL_RE.fullmatch(text)
    if m:
        dt = _full_from_match(m, tzi, label="预计时刻")
        if dt.tzinfo is None and tzi is not None:
            dt = _place_wall_clock(dt, tzi, "预计时刻")
        return dt

    m = _REL_RE.fullmatch(text)
    if not m:
        raise ValueError(
            f"预计时刻格式无法识别：{text!r}。请写 2027-04-11 00:20、00:20+1d，或同一天内的 HH:MM。"
        )
    prefix, hh_s, mm_s, sign, ndays = m.groups()
    hh, mm = int(hh_s), int(mm_s)
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"预计时刻超出范围：{text!r}")
    explicit = prefix is not None or sign is not None
    offset = 0
    if prefix in ("次日", "翌日"):
        offset += 1
    elif prefix == "前一日":
        offset -= 1
    if sign is not None:
        offset += int(ndays) * (1 if sign == "+" else -1)
    if abs(offset) > 2:
        raise ValueError(f"预计时刻日偏移过大（最多 ±2 天）：{text!r}")
    sched_local = sched.replace(tzinfo=None) if sched.tzinfo is None else sched.astimezone(tzi).replace(tzinfo=None)
    base = sched_local.date() + timedelta(days=offset)
    naive = datetime(base.year, base.month, base.day, hh, mm)
    if not explicit:
        delta = (naive - sched_local).total_seconds() / 60.0
        if abs(delta) >= ETA_MAX_BARE_DELTA_MIN:
            nxt = (sched_local.date() + timedelta(days=1 if delta < 0 else -1))
            suffix = "+1d" if delta < 0 else "-1d"
            raise AmbiguousTimeError(
                f"「{hh:02d}:{mm:02d}」可能是 {sched_local.date().isoformat()} 也可能是 {nxt.isoformat()}，"
                f"与计划 {sched_local:%H:%M} 相差超过 12 小时，无法判断是哪一天。"
                f"请写成 {hh:02d}:{mm:02d}{suffix} 或 {nxt.isoformat()} {hh:02d}:{mm:02d}。"
            )
    return _place_wall_clock(naive, tzi, "预计时刻")


def eta_delta_minutes(eta: datetime, *, scheduled_local_iso: Any, tz: Any) -> int:
    """Signed real elapsed minutes ``eta - scheduled`` (UTC-based, DST-safe)."""
    tzi = _resolve_tz(tz)
    sched = _parse_scheduled(scheduled_local_iso, tzi)
    if (eta.tzinfo is None) != (sched.tzinfo is None):
        raise ValueError("预计时刻与计划时刻的时区信息不一致。")
    if eta.tzinfo is not None:
        secs = (eta.astimezone(timezone.utc) - sched.astimezone(timezone.utc)).total_seconds()
    else:
        secs = (eta - sched).total_seconds()
    return int(round(secs / 60.0))


# ---------------------------------------------------------------------------
# Snapshot field merge
# ---------------------------------------------------------------------------

def merge_status_fields(
    previous: Mapping[str, Any] | None,
    updates: Mapping[str, Any],
    *,
    clear: Iterable[str] = (),
) -> dict[str, Any]:
    """Merge a partial flight-status update onto the previous snapshot.

    * ``None`` = not provided -> keep previous value (so ``--gate B12`` alone keeps the
      earlier delay / ETA / terminal).
    * ``0`` / ``False`` / ``""`` are REAL values: ``delay_min=0`` means "explicitly back on
      time" and overwrites an earlier delay.  (CLI layers should map omitted flags to
      ``None``, not ``""``.)
    * keys listed in ``clear`` are removed explicitly.
    Returns a new dict; inputs are not mutated.
    """
    merged: dict[str, Any] = dict(previous or {})
    for k, v in (updates or {}).items():
        if v is None:
            continue
        merged[k] = v
    for k in clear:
        merged.pop(k, None)
    return merged
