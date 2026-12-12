"""Pure transit decision calculators for v5.0: queue margin & transit-pass break-even.

Both entry points are strictly read-only, pure functions over a trip dict (never mutate
`trip` or touch disk) and return JSON-serializable structures for handbook.py / CLI:

1. `queue_margin(trip, day, stop)` -> `{max_queue_until_utc, queue_margin_basis: {anchor_stop_id, kind}}` | `None`
   - Activated ONLY when `stop` has an explicit non-negative integer `queue_service_min`.
     Old trips without `queue_service_min` (e.g. Tokyo) always receive `None` (0 UI diff).
   - Back-calculates from every upcoming hard anchor (`booked`, `last_departure`,
     `booking_start`, `deadline`) using the shared anchor model in `route_advice.py`.
   - Never treats `hard_end` (earliest-depart) as a queue deadline and never double-counts
     `queue_service_min` against `min_dwell_min` (`post_queue = max(queue_service_min, min_dwell_min)`).
   - Returns `None` on TBD dates, missing timezone, no upcoming hard anchor, or missing
     required intermediate transit/dwell duration.

2. `pass_breakeven(trip)` -> `list[dict]`
   - Evaluates each entry in top-level `transit_passes[]` on TWO routes:
     * `full`: full planned route (all mainline legs).
     * `core`: core route with all optional («非必去») stops dropped (bridged via
       `days[].bypass_legs[]` or existing direct legs).
   - Counts ONLY legs that are inside `[valid_from, valid_until]`, actually traversed, and
     explicitly listed in `pass.covered_legs[]`, without double counting.
   - `fare_minor: 0` is confirmed free; missing `fare_minor` is unknown.
   - Refuses to claim break-even (`breaks_even: None`) whenever any covered leg is missing
     a fare, has a different currency, lacks a bridge leg in core route, or has an
     unverifiable validity window.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from route_advice import (
    _align,
    _anchor_core,
    _day_ref,
    _planned_depart,
    _planned_start,
    _prepare_trip,
    _resolve_stop_pos,
    _stop_id,
    _verified_leg_minutes,
    _verified_stay_minutes,
)
from route_legs import effective_day_legs
from time_calc import parse_iso_date, parse_local_datetime, resolve_tz_info

_HARD_ANCHOR_KINDS = frozenset({"booked", "last_departure", "booking_start", "deadline"})


def _fmt_utc_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nonneg_int(val: Any) -> int | None:
    if type(val) is int and val >= 0:
        return val
    return None


def _find_day(data: dict[str, Any], day: dict[str, Any] | str) -> dict[str, Any] | None:
    if isinstance(day, dict):
        return day
    wanted = str(day or "").strip()
    if not wanted:
        return None
    for idx, d in enumerate(data.get("days") or [], 1):
        if not isinstance(d, dict):
            continue
        did = str(d.get("day_id") or f"d{idx}").strip()
        if did == wanted or did.casefold() == wanted.casefold():
            return d
    return None


def _leg_travel_and_buffer(leg: dict[str, Any]) -> int | None:
    dur = _verified_leg_minutes(leg)
    if dur is None:
        return None
    buf = leg.get("buffer_min")
    buf_min = buf if type(buf) is int and buf >= 0 else 0
    return dur + buf_min


def _intermediate_stay_minutes(stop: dict[str, Any], day: dict[str, Any]) -> int | None:
    md = _nonneg_int(stop.get("min_dwell_min"))
    if md is not None:
        return md
    stay, _ = _verified_stay_minutes(stop, day)
    return stay


def queue_margin(
    trip: dict[str, Any],
    day: dict[str, Any] | str,
    stop: dict[str, Any] | str | int,
) -> dict[str, Any] | None:
    """Compute latest queue-finish UTC instant for a stop with explicit `queue_service_min`.

    Returns ``{"max_queue_until_utc": "...Z", "queue_margin_basis": {"anchor_stop_id": ..., "kind": ...}}``
    or ``None`` when not opted-in, TBD, no upcoming hard anchor, or missing key durations.
    """
    if not isinstance(trip, dict):
        return None
    data = _prepare_trip(trip)
    day_obj = _find_day(data, day)
    if day_obj is None:
        return None

    _, is_tbd = _day_ref(day_obj)
    if is_tbd:
        return None

    day_id = str(day_obj.get("day_id") or "d1").strip()
    stops = [s for s in (day_obj.get("stops") or []) if isinstance(s, dict)]
    if not stops:
        return None

    stop_obj: dict[str, Any] | None = None
    pos_i: int | None = None
    if isinstance(stop, dict):
        stop_obj = stop
        ref = stop.get("stop_id") or stop.get("id") or stop.get("name")
        pos_i = _resolve_stop_pos(stops, day_id, ref)
        if pos_i is None:
            for idx, s in enumerate(stops):
                if s is stop:
                    pos_i = idx
                    break
        if pos_i is not None:
            # Prefer merged dict (with explicit queue_service_min preserved from caller's stop if any)
            stop_obj = {**stops[pos_i], **stop}
    else:
        pos_i = _resolve_stop_pos(stops, day_id, stop)
        if pos_i is not None:
            stop_obj = stops[pos_i]

    if stop_obj is None or pos_i is None:
        return None

    # Explicit opt-in required (Contract §1): no queue_service_min -> always None.
    service_min = _nonneg_int(stop_obj.get("queue_service_min"))
    if service_min is None:
        return None

    # Avoid double-counting queue_service_min and min_dwell_min
    min_dwell = _nonneg_int(stop_obj.get("min_dwell_min")) or 0
    post_queue_stay = max(service_min, min_dwell)

    core = _anchor_core(day_obj, day_id)
    legs = core["legs"]

    # Index direct effective legs by (from_pos, to_pos)
    leg_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
    for leg in legs:
        if not isinstance(leg, dict) or leg.get("_page_only"):
            continue
        fp = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
        tp = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
        if fp is not None and tp is not None and fp != tp:
            leg_by_pair[(fp, tp)] = leg

    def _backwalk_from(target_pos: int, cutoff_dt: datetime, *, include_target_stay: bool) -> datetime | None:
        if cutoff_dt.tzinfo is None:
            return None
        cur = cutoff_dt.astimezone(timezone.utc)
        if target_pos == pos_i:
            return cur - timedelta(minutes=post_queue_stay)
        if include_target_stay:
            stay_t = _intermediate_stay_minutes(stops[target_pos], day_obj)
            if stay_t is None:
                return None
            cur -= timedelta(minutes=stay_t)
        for k in range(target_pos, pos_i, -1):
            leg = leg_by_pair.get((k - 1, k))
            if leg is None:
                return None
            leg_min = _leg_travel_and_buffer(leg)
            if leg_min is None:
                return None
            cur -= timedelta(minutes=leg_min)
            if k - 1 > pos_i:
                stay_mid = _intermediate_stay_minutes(stops[k - 1], day_obj)
                if stay_mid is None:
                    return None
                cur -= timedelta(minutes=stay_mid)
        return cur - timedelta(minutes=post_queue_stay)

    # Evaluate every upcoming hard anchor after pos_i
    best_dt: datetime | None = None
    best_basis: dict[str, str] | None = None
    upcoming_hard = [
        ev for ev in core["events"]
        if (ev.get("is_hard") or ev["kind"] in _HARD_ANCHOR_KINDS)
        and ev["pos"] > pos_i
        and (ev["origin_pos"] is None or ev["origin_pos"] >= pos_i)
    ]
    if not upcoming_hard:
        return None

    for ev in upcoming_hard:
        if ev.get("unverified"):
            # P0-A2: unverified hard constraint (e.g. missing/empty basis) -> fail closed!
            return None
        cutoff = ev.get("cutoff_dt")
        if cutoff is None or cutoff.tzinfo is None:
            return None
        origin_pos = ev.get("origin_pos")
        if origin_pos is not None:
            # cutoff_dt is the latest departure from origin_pos
            if origin_pos == pos_i:
                cand_dt = cutoff.astimezone(timezone.utc) - timedelta(minutes=post_queue_stay)
            else:
                cand_dt = _backwalk_from(origin_pos, cutoff, include_target_stay=True)
        else:
            # cutoff_dt is latest_arrive at ev["pos"]
            cand_dt = _backwalk_from(ev["pos"], cutoff, include_target_stay=False)

        if cand_dt is None:
            # Missing intermediate duration for an upcoming hard anchor -> cannot assert a safe margin
            return None
        if best_dt is None or cand_dt < best_dt:
            best_dt = cand_dt
            best_basis = {
                "anchor_stop_id": str(ev["stop_id"]),
                "kind": str(ev["kind"]),
            }

    if best_dt is None or best_basis is None:
        return None

    return {
        "max_queue_until_utc": _fmt_utc_z(best_dt),
        "queue_margin_basis": best_basis,
    }


def day_queue_margins(trip: dict[str, Any], day: dict[str, Any] | str) -> dict[str, dict[str, Any]]:
    """Return ``{stop_id: queue_margin_result}`` for stops in `day` that explicitly opt in."""
    if not isinstance(trip, dict):
        return {}
    data = _prepare_trip(trip)
    day_obj = _find_day(data, day)
    if day_obj is None:
        return {}
    day_id = str(day_obj.get("day_id") or "d1").strip()
    out: dict[str, dict[str, Any]] = {}
    for idx, stop in enumerate(day_obj.get("stops") or [], 1):
        if not isinstance(stop, dict):
            continue
        res = queue_margin(data, day_obj, stop)
        if res is not None:
            sid = _stop_id(stop, day_id, idx)
            out[sid] = res
    return out


# ---------------------------------------------------------------------------
# Transit pass break-even calculator (Contract §3)
# ---------------------------------------------------------------------------

_EXPLICIT_ISO_OFFSET_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)
_ZERO_DECIMAL_CURRENCIES = frozenset({"JPY", "KRW", "VND", "TWD", "HUF", "CLP", "ISK", "IDR", "PYG", "RWF", "UGX", "XAF", "XOF"})
_THREE_DECIMAL_CURRENCIES = frozenset({"KWD", "BHD", "OMR", "JOD", "TND"})


def format_minor_currency(amount_minor: int, currency: str) -> str:
    """Format integer minor units cleanly according to ISO-4217 decimal scale."""
    ccy = str(currency or "").strip().upper()
    sign = "-" if amount_minor < 0 else ""
    abs_val = abs(int(amount_minor))
    if ccy in _ZERO_DECIMAL_CURRENCIES:
        return f"{sign}{abs_val} {ccy}".strip()
    scale = 3 if ccy in _THREE_DECIMAL_CURRENCIES else 2
    denom = 10 ** scale
    major = abs_val // denom
    frac = abs_val % denom
    return f"{sign}{major}.{frac:0{scale}d} {ccy}".strip()


def _parse_pass_bound(raw: Any, fallback_tz: Any = None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    # P1-10: an explicit ISO offset (+09:00 / Z) takes precedence over fallback day timezone.
    tz_arg = None if _EXPLICIT_ISO_OFFSET_RE.search(text) else fallback_tz
    res = parse_local_datetime(text, tz_arg)
    if not res.ok or res.utc_dt is None:
        return None
    return res.utc_dt.astimezone(timezone.utc)


def _leg_window_status(
    leg: dict[str, Any],
    day: dict[str, Any],
    fr_stop: dict[str, Any],
    to_stop: dict[str, Any],
    vf_utc: datetime,
    vu_utc: datetime,
) -> str:
    """Return 'inside' | 'outside' | 'unknown' for a leg against [vf_utc, vu_utc]."""
    d = parse_iso_date(day.get("date"))
    if d is None:
        return "unknown"
    day_tz, _ = resolve_tz_info(day.get("zone"))
    # Prefer explicit leg depart_at, else origin planned depart (end or start), else destination start
    leg_dt: datetime | None = None
    if leg.get("depart_at"):
        r = parse_local_datetime(leg["depart_at"], leg.get("origin_zone") or fr_stop.get("zone") or day_tz, default_date=d)
        if r.ok and r.utc_dt is not None:
            leg_dt = r.utc_dt.astimezone(timezone.utc)
    if leg_dt is None:
        dep = _planned_depart(fr_stop, day) or _planned_start(fr_stop, day)
        if dep is not None and dep.tzinfo is not None:
            leg_dt = dep.astimezone(timezone.utc)
    if leg_dt is None:
        arr = _planned_start(to_stop, day)
        if arr is not None and arr.tzinfo is not None:
            leg_dt = arr.astimezone(timezone.utc)

    if leg_dt is not None:
        return "inside" if (vf_utc <= leg_dt <= vu_utc) else "outside"

    # Fallback: check whole day span in day_tz
    if day_tz is None:
        return "unknown"
    day_start = parse_local_datetime(f"{d.isoformat()}T00:00", day_tz)
    day_end = parse_local_datetime(f"{d.isoformat()}T23:59", day_tz)
    if not (day_start.ok and day_end.ok and day_start.utc_dt and day_end.utc_dt):
        return "unknown"
    if day_end.utc_dt < vf_utc or day_start.utc_dt > vu_utc:
        return "outside"
    if day_start.utc_dt >= vf_utc and day_end.utc_dt <= vu_utc:
        return "inside"
    return "unknown"


def _day_overlaps_window(day: dict[str, Any], vf_utc: datetime, vu_utc: datetime) -> bool:
    d = parse_iso_date(day.get("date"))
    if d is None:
        return True
    day_tz, _ = resolve_tz_info(day.get("zone"))
    if day_tz is None:
        return True
    ds = parse_local_datetime(f"{d.isoformat()}T00:00", day_tz)
    de = parse_local_datetime(f"{d.isoformat()}T23:59", day_tz)
    if not (ds.ok and de.ok and ds.utc_dt and de.utc_dt):
        return True
    return not (de.utc_dt < vf_utc or ds.utc_dt > vu_utc)


def _evaluate_route_for_pass(
    *,
    route_legs_items: list[dict[str, Any]],
    missing_bridges: list[dict[str, str]],
    covered_keys: set[tuple[str, str]],
    price_minor: int,
    pass_currency: str,
    vf_utc: datetime | None,
    vu_utc: datetime | None,
) -> dict[str, Any]:
    if vf_utc is None or vu_utc is None or vu_utc < vf_utc or not pass_currency:
        return {
            "status": "unknown",
            "breaks_even": None,
            "covered_total_minor": None,
            "min_covered_minor": 0,
            "max_covered_minor": None,
            "net_minor": None,
            "covered_leg_ids": [],
            "free_leg_ids": [],
            "excluded_out_of_window_legs": [],
            "missing_fare_legs": [],
            "cross_currency_legs": [],
            "unknown_validity_legs": [],
            "missing_bridge_pairs": list(missing_bridges),
            "reasons": ["通票缺少有效起止时间（valid_from/valid_until）或币种，无法计算回本线"],
        }

    known_total = 0
    seen_leg_keys: set[tuple[str, str]] = set()
    seen_pairs: set[tuple[str, str, str]] = set()
    covered_ids: list[str] = []
    free_ids: list[str] = []
    out_of_window: list[str] = []
    missing_fare: list[str] = []
    cross_currency: list[dict[str, Any]] = []
    unknown_validity: list[str] = []

    for item in route_legs_items:
        day_id = item["day_id"]
        leg = item["leg"]
        lid = str(leg.get("leg_id") or "").strip()
        if not lid or (day_id, lid) not in covered_keys:
            continue
        pair_key = (day_id, item["from_stop_id"], item["to_stop_id"])
        if (day_id, lid) in seen_leg_keys or pair_key in seen_pairs:
            continue
        seen_leg_keys.add((day_id, lid))
        seen_pairs.add(pair_key)

        ref_label = f"{day_id}:{lid}"
        w_status = _leg_window_status(leg, item["day"], item["fr_stop"], item["to_stop"], vf_utc, vu_utc)
        if w_status == "outside":
            out_of_window.append(ref_label)
            continue
        if w_status == "unknown":
            unknown_validity.append(ref_label)
            continue

        fare = leg.get("fare_minor")
        leg_ccy = str(leg.get("currency") or "").strip().upper()
        if fare is None or isinstance(fare, bool) or not isinstance(fare, int) or fare < 0:
            missing_fare.append(ref_label)
            continue
        if fare == 0:
            if leg_ccy and leg_ccy != pass_currency:
                cross_currency.append({"leg": ref_label, "currency": leg_ccy, "fare_minor": 0})
                continue
            covered_ids.append(ref_label)
            free_ids.append(ref_label)
            continue
        if not leg_ccy:
            missing_fare.append(ref_label)
            continue
        if leg_ccy != pass_currency:
            cross_currency.append({"leg": ref_label, "currency": leg_ccy, "fare_minor": fare})
            continue
        known_total += fare
        covered_ids.append(ref_label)

    reasons: list[str] = []
    if missing_fare:
        reasons.append(f"缺少票价或币种：{', '.join(missing_fare)}")
    if cross_currency:
        reasons.append(f"存在跨币种路段：{', '.join(c['leg'] + '(' + c['currency'] + ')' for c in cross_currency)}")
    if unknown_validity:
        reasons.append(f"路段时刻未知无法核对有效期：{', '.join(unknown_validity)}")
    if missing_bridges:
        reasons.append(
            "删去非必去站后缺少直达桥接路段（bypass_legs）："
            + ", ".join(f"{b['day_id']}:{b['from_stop_id']}→{b['to_stop_id']}" for b in missing_bridges)
        )

    incomplete = bool(missing_fare or cross_currency or unknown_validity or missing_bridges)
    if incomplete:
        status = "range" if (known_total > 0 and not cross_currency) else "unknown"
        return {
            "status": status,
            "breaks_even": None,
            "covered_total_minor": None,
            "min_covered_minor": known_total,
            "max_covered_minor": None,
            "net_minor": None,
            "min_net_minor": known_total - price_minor,
            "covered_leg_ids": covered_ids,
            "free_leg_ids": free_ids,
            "excluded_out_of_window_legs": out_of_window,
            "missing_fare_legs": missing_fare,
            "cross_currency_legs": cross_currency,
            "unknown_validity_legs": unknown_validity,
            "missing_bridge_pairs": list(missing_bridges),
            "reasons": reasons,
        }

    net = known_total - price_minor
    if net > 0:
        status = "breakeven"
        breaks_even = True
    elif net == 0:
        status = "exact_breakeven"
        breaks_even = True
    else:
        status = "loss"
        breaks_even = False

    return {
        "status": status,
        "breaks_even": breaks_even,
        "covered_total_minor": known_total,
        "min_covered_minor": known_total,
        "max_covered_minor": known_total,
        "net_minor": net,
        "min_net_minor": net,
        "covered_leg_ids": covered_ids,
        "free_leg_ids": free_ids,
        "excluded_out_of_window_legs": out_of_window,
        "missing_fare_legs": [],
        "cross_currency_legs": [],
        "unknown_validity_legs": [],
        "missing_bridge_pairs": [],
        "reasons": [],
    }


def _collect_full_and_core_legs(
    data: dict[str, Any],
    vf_utc: datetime | None,
    vu_utc: datetime | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
    """Collect traversed mainline legs for the full route and the core route (optional stops dropped)."""
    full_items: list[dict[str, Any]] = []
    core_items: list[dict[str, Any]] = []
    missing_bridges: list[dict[str, str]] = []

    for d_idx, day in enumerate(data.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        day_id = str(day.get("day_id") or f"d{d_idx}").strip()
        stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
        if len(stops) < 2:
            continue
        legs = effective_day_legs(day)
        core_model = _anchor_core(day, day_id)

        # Map direct effective legs by (from_pos, to_pos)
        eff_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
        for leg in legs:
            if not isinstance(leg, dict) or leg.get("_page_only"):
                continue
            fp = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
            tp = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
            if fp is not None and tp is not None and fp != tp:
                eff_by_pair[(fp, tp)] = leg

        # Map bypass legs by (from_pos, to_pos)
        bypass_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
        for leg in day.get("bypass_legs") or []:
            if not isinstance(leg, dict):
                continue
            fp = _resolve_stop_pos(stops, day_id, leg.get("from_stop_id") or leg.get("from"))
            tp = _resolve_stop_pos(stops, day_id, leg.get("to_stop_id") or leg.get("to"))
            if fp is not None and tp is not None and fp != tp:
                bypass_by_pair[(fp, tp)] = leg

        # Full route: consecutive stops 0->1->...->n-1
        for i in range(len(stops) - 1):
            leg = eff_by_pair.get((i, i + 1))
            if leg is not None:
                full_items.append({
                    "day_id": day_id,
                    "day": day,
                    "leg": leg,
                    "fr_stop": stops[i],
                    "to_stop": stops[i + 1],
                    "from_stop_id": _stop_id(stops[i], day_id, i + 1),
                    "to_stop_id": _stop_id(stops[i + 1], day_id, i + 2),
                })

        # Core route: keep only non-droppable stops (mandatory + hard-anchored)
        core_positions = [row["pos"] for row in core_model["rows"] if row["no_drop"]]
        day_in_window = True if (vf_utc is None or vu_utc is None) else _day_overlaps_window(day, vf_utc, vu_utc)
        for a, b in zip(core_positions, core_positions[1:]):
            a_sid = _stop_id(stops[a], day_id, a + 1)
            b_sid = _stop_id(stops[b], day_id, b + 1)
            if b == a + 1:
                leg = eff_by_pair.get((a, b))
                if leg is not None:
                    core_items.append({
                        "day_id": day_id,
                        "day": day,
                        "leg": leg,
                        "fr_stop": stops[a],
                        "to_stop": stops[b],
                        "from_stop_id": a_sid,
                        "to_stop_id": b_sid,
                    })
            else:
                bridge = bypass_by_pair.get((a, b)) or eff_by_pair.get((a, b))
                if bridge is not None:
                    core_items.append({
                        "day_id": day_id,
                        "day": day,
                        "leg": bridge,
                        "fr_stop": stops[a],
                        "to_stop": stops[b],
                        "from_stop_id": a_sid,
                        "to_stop_id": b_sid,
                    })
                elif day_in_window:
                    missing_bridges.append({"day_id": day_id, "from_stop_id": a_sid, "to_stop_id": b_sid})

    return full_items, core_items, missing_bridges


def _verdict_label(res: dict[str, Any], currency: str) -> str:
    st = res["status"]
    if st == "breakeven":
        return f"回本（净省 {format_minor_currency(int(res['net_minor']), currency)}）"
    if st == "exact_breakeven":
        return f"恰好回本（覆盖 {format_minor_currency(int(res['covered_total_minor']), currency)}）"
    if st == "loss":
        return f"未回本（少 {format_minor_currency(-int(res['net_minor']), currency)}）"
    if st == "range":
        return f"未知区间（已知覆盖 ≥ {format_minor_currency(int(res['min_covered_minor']), currency)}，暂不断言回本）"
    return "未知（暂不断言回本）"


def pass_breakeven(trip: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate all top-level `transit_passes[]` against full route vs core route.

    Returns `[]` when `transit_passes` is absent or empty (e.g. Tokyo baseline -> 0 UI diff).
    """
    if not isinstance(trip, dict):
        return []
    raw_passes = trip.get("transit_passes")
    if not isinstance(raw_passes, list) or not raw_passes:
        return []

    data = _prepare_trip(trip)
    # Index per-day timezones so naive pass bounds prefer their covered day's tz over Day 1
    day_tz_by_id: dict[str, Any] = {}
    default_fallback_tz = None
    for d_idx, d in enumerate(data.get("days") or [], 1):
        if isinstance(d, dict) and d.get("zone"):
            tz_i, _ = resolve_tz_info(d.get("zone"))
            if tz_i is not None:
                did = str(d.get("day_id") or f"d{d_idx}").strip()
                day_tz_by_id[did] = tz_i
                if default_fallback_tz is None:
                    default_fallback_tz = tz_i

    results: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_passes, 1):
        if not isinstance(p, dict):
            continue
        pass_id = str(p.get("pass_id") or f"pass-{idx}").strip()
        name = str(p.get("name") or pass_id).strip()
        price_minor = _nonneg_int(p.get("price_minor"))
        currency = str(p.get("currency") or "").strip().upper()
        vf_raw = str(p.get("valid_from") or "").strip()
        vu_raw = str(p.get("valid_until") or "").strip()

        covered_keys: set[tuple[str, str]] = set()
        pass_tz = None
        for entry in p.get("covered_legs") or []:
            if isinstance(entry, dict):
                did = str(entry.get("day_id") or "").strip()
                lid = str(entry.get("leg_id") or "").strip()
                if did and lid:
                    covered_keys.add((did, lid))
                    if pass_tz is None and did in day_tz_by_id:
                        pass_tz = day_tz_by_id[did]
        if pass_tz is None:
            pass_tz = default_fallback_tz
        vf_utc = _parse_pass_bound(vf_raw, pass_tz)
        vu_utc = _parse_pass_bound(vu_raw, pass_tz)

        full_items, core_items, missing_bridges = _collect_full_and_core_legs(data, vf_utc, vu_utc)

        if price_minor is None:
            unk = {
                "status": "unknown",
                "breaks_even": None,
                "covered_total_minor": None,
                "min_covered_minor": 0,
                "max_covered_minor": None,
                "net_minor": None,
                "covered_leg_ids": [],
                "free_leg_ids": [],
                "excluded_out_of_window_legs": [],
                "missing_fare_legs": [],
                "cross_currency_legs": [],
                "unknown_validity_legs": [],
                "missing_bridge_pairs": [],
                "reasons": ["通票缺少有效价格 price_minor"],
            }
            full_res, core_res = dict(unk), dict(unk)
        else:
            full_res = _evaluate_route_for_pass(
                route_legs_items=full_items,
                missing_bridges=[],
                covered_keys=covered_keys,
                price_minor=price_minor,
                pass_currency=currency,
                vf_utc=vf_utc,
                vu_utc=vu_utc,
            )
            core_res = _evaluate_route_for_pass(
                route_legs_items=core_items,
                missing_bridges=missing_bridges,
                covered_keys=covered_keys,
                price_minor=price_minor,
                pass_currency=currency,
                vf_utc=vf_utc,
                vu_utc=vu_utc,
            )

        covered_days = sorted({did for did, _ in covered_keys})
        summary = f"满配线：{_verdict_label(full_res, currency)}；核心线（删非必去）：{_verdict_label(core_res, currency)}"
        results.append({
            "pass_id": pass_id,
            "name": name,
            "price_minor": price_minor,
            "currency": currency,
            "valid_from": vf_raw,
            "valid_until": vu_raw,
            "covered_days": covered_days,
            "full": full_res,
            "core": core_res,
            "summary": summary,
        })
    return results
