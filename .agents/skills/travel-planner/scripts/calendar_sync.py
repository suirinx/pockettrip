"""Idempotent Google Calendar sync for Travel Workflow v4.0 (solo extreme-backpacker edition).

Design invariants:
- Every milestone has a stable logical key / travel_uid
  `{trip_id}:{entity_id}:{milestone_kind}:{occurrence_id}@travel.local`, decoupled from the
  provider's `remote_event_id`.
- Only events carrying `extendedProperties.private.travelUid` (or the `[Travel]` summary marker
  plus a `travel-uid:` description line, which is how the gcalendar CLI round-trips it) are ever
  updated or deleted. Unmanaged personal events are never touched.
- `apply` re-lists managed events first and looks up travel_uid before every create, and after
  a create timeout / lost response, so 2x apply or retry-after-lost-response yields 0 duplicates.
- Offline / CLI unavailable -> falls back to a local `.ics` (via extras_export.export_ics +
  milestone VEVENTs) and reports `mode="fallback_ics"`.
- TBD dates never become calendar events. trip.json is never written.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Protocol, runtime_checkable

from boundary import sanitize_public_text, sanitize_public_url
from io_primitives import CorruptStateError, atomic_write_json, read_json_strict_or_missing
from route_legs import effective_day_legs
from time_calc import (
    compute_leg_deadline,
    evaluate_flight,
    parse_iso_date,
    parse_local_datetime,
    resolve_tz_info,
    shift_datetime_utc,
)

STATE_RELPATH = Path(".review") / "calendar-sync-state.json"
STATE_SCHEMA_VERSION = 1
MANAGED_MARKER = "[Travel]"
UID_SUFFIX = "@travel.local"
DEFAULT_HOME_ZONE = "Asia/Shanghai"
GCAL_MAX_RESULTS = 250
ACTIONS: tuple[str, ...] = ("create", "update", "delete", "skip", "conflict")

_DATE_TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T]+(\d{1,2}:\d{2}))?")
_MD_RE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)")
_HM_RE = re.compile(r"(?<!\d)(\d{1,2}:\d{2})(?!\d)")
_DESC_UID_RE = re.compile(r"(?m)^travel-uid:\s*(\S+)\s*$")
_DESC_HASH_RE = re.compile(r"(?m)^travel-hash:\s*(\S+)\s*$")
_DESC_CONTENT_RE = re.compile(r"(?m)^travel-content:\s*(\S+)\s*$")
_MANAGED_FOOTER_HEADER = "— 由 Travel Workflow 自动同步，请勿手改以下标记 —"
_MANAGED_DESC_LINE_RE = re.compile(
    r"^\s*(?:—\s*由 Travel Workflow 自动同步，请勿手改以下标记\s*—|"
    r"travel-(?:uid|hash|content):\s*\S+|"
    r"\[Travel\])\s*$"
)
_CANCELLED_STATUS_RE = re.compile(
    r"(?i)(?:^\s*(?:cancelled|canceled|取消|已取消|已退订|退订)\s*$|"
    r"\b(?:cancelled|canceled)\b|"
    r"(?<!免费)(?<!不可)(?<!非免费)(?<!可)(?:已取消|已退订|取消预订|取消入住))"
)


class CalendarProviderError(RuntimeError):
    """Raised by providers for non-retryable failures."""


class CalendarListIncompleteError(CalendarProviderError):
    """Raised when remote event listing is truncated, unparseable, or hits page limits."""


class CalendarUnsupportedUpdateError(CalendarProviderError):
    """Raised when a provider cannot safely update an event in place (e.g. all-day events)."""


class CalendarResponseLost(TimeoutError):
    """Raised when a mutation may have succeeded remotely but the response was lost."""


class CalendarBindingConflictError(RuntimeError):
    """Raised when requested account / calendar_id / trip_id conflicts with persisted sync state."""


@runtime_checkable
class CalendarProvider(Protocol):
    def list_managed_events(self, calendar_id: str) -> list[dict[str, Any]]: ...

    def create_event(self, calendar_id: str, event: dict[str, Any]) -> dict[str, Any]: ...

    def update_event(self, calendar_id: str, event_id: str, event: dict[str, Any]) -> dict[str, Any]: ...

    def delete_event(self, calendar_id: str, event_id: str) -> None: ...


# ---------------------------------------------------------------------------
# Keys & hashing
# ---------------------------------------------------------------------------

def _flight_code(flt: dict[str, Any]) -> str:
    car = str(flt.get("carrier") or "").strip()
    fno = str(flt.get("flight_no") or "").strip()
    if car and fno and fno.upper().startswith(car.upper()):
        return fno
    return " ".join(x for x in (car, fno) if x)


def _token(value: Any, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-")
    return cleaned[:48] if cleaned else fallback


def _is_cancelled_status(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text and _CANCELLED_STATUS_RE.search(text))


def has_persisted_trip_id(trip: dict[str, Any] | None) -> bool:
    """Return True iff trip carries a persisted non-empty trip_id (required for remote calendar writes)."""
    return isinstance(trip, dict) and bool(str(trip.get("trip_id") or "").strip())


def trip_identity(trip: dict[str, Any]) -> str:
    """Stable trip id: trip_id when frozen by migrate-ids, else a title/destination hash (local .ics only)."""
    tid = str(trip.get("trip_id") or "").strip()
    if tid:
        return _token(tid, "trip")
    seed = f"{trip.get('title', 'trip')}|{trip.get('destination', '')}"
    return "trip-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]


def logical_key(trip_id: str, entity_id: str, milestone_kind: str, occurrence_id: str = "1") -> str:
    """Deterministic travel_uid `{trip_id}:{entity_id}:{milestone_kind}:{occurrence_id}@travel.local`."""
    return (
        f"{_token(trip_id, 'trip')}:{_token(entity_id, 'item')}:"
        f"{_token(milestone_kind, 'event')}:{_token(occurrence_id, '1')}{UID_SUFFIX}"
    )


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _instant_key(value: str, all_day: bool) -> str:
    text = str(value or "").strip()
    if all_day or len(text) == 10:
        return text[:10]
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if dt.tzinfo is None:
        return dt.isoformat(timespec="minutes")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _user_visible_description(raw_description: Any) -> str:
    """Extract user-visible description lines after stripping machine-managed markers."""
    text = str(raw_description or "").replace("\r\n", "\n").replace("\r", "\n")
    kept = [ln.rstrip() for ln in text.split("\n") if not _MANAGED_DESC_LINE_RE.match(ln)]
    while kept and not kept[0].strip():
        kept.pop(0)
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept)


def content_hash(summary: str, start: str, end: str, all_day: bool, description: str = "") -> str:
    """Fingerprint of user-visible fields (summary, time, all_day, stripped description) for manual-edit detection."""
    return _sha({
        "s": str(summary or "").strip(),
        "a": _instant_key(start, all_day),
        "b": _instant_key(end, all_day),
        "d": bool(all_day),
        "desc": _user_visible_description(description),
    })


# ---------------------------------------------------------------------------
# Milestones
# ---------------------------------------------------------------------------

def _prepare_trip(trip: dict[str, Any]) -> dict[str, Any]:
    if "_palette" in trip:
        return trip
    try:
        from schema_model import normalize_trip

        return normalize_trip(trip)
    except Exception:
        return copy.deepcopy(trip)


def _home_zone(trip: dict[str, Any]) -> str:
    return str(trip.get("home_zone") or DEFAULT_HOME_ZONE)


def _day_zone_for(trip: dict[str, Any], d: date | None) -> str:
    if d is not None:
        for day in trip.get("days") or []:
            if isinstance(day, dict) and parse_iso_date(day.get("date")) == d and day.get("zone"):
                return str(day.get("zone"))
    for day in trip.get("days") or []:
        if isinstance(day, dict) and day.get("zone"):
            return str(day.get("zone"))
    return ""


def _aware(d: date, hm: str, zone: str) -> tuple[datetime | None, str]:
    res = parse_local_datetime(hm, zone or None, default_date=d)
    if not res.ok or res.local_dt is None or res.local_dt.tzinfo is None:
        return None, ""
    return res.local_dt, res.tz_name


def build_calendar_milestones(trip: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract dated, timezone-correct milestones (TBD dates are strictly skipped)."""
    data = _prepare_trip(trip)
    tid = trip_identity(data)
    out: list[dict[str, Any]] = []
    used: set[str] = set()

    def add(entity_id: str, kind: str, summary: str, description: str, *, all_day_date: date | None = None,
            start: datetime | None = None, end: datetime | None = None, tz_name: str = "") -> None:
        occ = 1
        uid = logical_key(tid, entity_id, kind, str(occ))
        while uid in used:
            occ += 1
            uid = logical_key(tid, entity_id, kind, str(occ))
        used.add(uid)
        if all_day_date is not None:
            s_val, e_val, all_day = all_day_date.isoformat(), (all_day_date + timedelta(days=1)).isoformat(), True
        else:
            assert start is not None
            valid_end = (
                end is not None
                and (
                    end.astimezone(timezone.utc) > start.astimezone(timezone.utc)
                    if (end.tzinfo is not None and start.tzinfo is not None)
                    else end > start
                )
            )
            end = end if valid_end else shift_datetime_utc(start, timedelta(minutes=30))
            s_val, e_val, all_day = start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes"), False
        full_summary = sanitize_public_text(f"{MANAGED_MARKER} {summary}".strip())
        body = sanitize_public_text(description.strip())
        payload_hash = _sha({"summary": full_summary, "description": body, "start": _instant_key(s_val, all_day), "end": _instant_key(e_val, all_day), "all_day": all_day, "tz": tz_name})
        out.append({
            "logical_key": uid,
            "travel_uid": uid,
            "trip_id": tid,
            "entity_id": entity_id,
            "milestone_kind": kind,
            "occurrence_id": str(occ),
            "summary": full_summary,
            "description": body,
            "all_day": all_day,
            "start": s_val,
            "end": e_val,
            "timezone": tz_name,
            "payload_hash": payload_hash,
            "content_hash": content_hash(full_summary, s_val, e_val, all_day, body),
        })

    # 1. Booking grab / action deadlines (action_by; skip cancelled bookings)
    for idx, bk in enumerate(data.get("bookings") or [], 1):
        if not isinstance(bk, dict) or _is_cancelled_status(bk.get("status")):
            continue
        raw = str(bk.get("action_by") or "").strip()
        m = _DATE_TIME_RE.search(raw)
        if not m:
            continue
        d = parse_iso_date(m.group(1))
        if d is None:
            continue
        eid = str(bk.get("id") or f"bk-{idx:02d}")
        title = f"抢票/办理截止：{sanitize_public_text(str(bk.get('name', eid)))}"
        desc = " | ".join(
            x for x in (
                sanitize_public_text(raw),
                sanitize_public_text(str(bk.get("action") or "")),
                sanitize_public_url(str(bk.get("url") or "")),
            ) if x
        )
        if m.group(2):
            zone = str(bk.get("zone") or _home_zone(data))
            st, tzn = _aware(d, m.group(2), zone)
            if st is not None:
                add(eid, "action-by", title, desc, start=st, end=shift_datetime_utc(st, timedelta(minutes=30)), tz_name=tzn)
                continue
        add(eid, "action-by", title, desc, all_day_date=d)

    # 2. Flights: departure, check-in reminder, free cancel deadline
    for idx, flt in enumerate(data.get("flights") or [], 1):
        if not isinstance(flt, dict):
            continue
        status = str(flt.get("status") or "planned").strip().lower()
        if _is_cancelled_status(status):
            continue
        fid = str(flt.get("flight_id") or f"flt-{idx:02d}")
        code = _flight_code(flt) or fid
        route = "→".join(x for x in (str(flt.get("dep_iata") or ""), str(flt.get("arr_iata") or "")) if x)
        ev = evaluate_flight(flt)
        dep, arr = ev["dep"], ev["arr"]
        if dep is not None and dep.ok and dep.local_dt is not None and dep.local_dt.tzinfo is not None:
            arr_dt = arr.local_dt if (arr is not None and arr.ok and arr.local_dt is not None and arr.local_dt.tzinfo is not None) else None
            desc = " | ".join(x for x in (
                f"出发航站楼 {flt['dep_terminal']}" if flt.get("dep_terminal") else "",
                f"到达航站楼 {flt['arr_terminal']}" if flt.get("arr_terminal") else "",
                sanitize_public_text(str(flt.get("baggage_summary") or "")),
                sanitize_public_url(str(flt.get("official_manage_url") or "")),
            ) if x)
            add(fid, "departure", f"航班 {code}" + (f" ({route})" if route else ""), desc, start=dep.local_dt, end=arr_dt, tz_name=dep.tz_name)
            if status in ("booked", "changed"):
                ci_raw = str(flt.get("checkin_opens") or "").strip()
                ci_dt: datetime | None = None
                ci_note = ""
                if ci_raw:
                    ci_res = parse_local_datetime(ci_raw, flt.get("dep_tz"), iata=flt.get("dep_iata"))
                    if ci_res.ok and ci_res.local_dt is not None and ci_res.local_dt.tzinfo is not None:
                        ci_dt = ci_res.local_dt
                if ci_dt is None:
                    hours = flt.get("checkin_open_hours")
                    hours = hours if type(hours) is int and hours > 0 else 24
                    ci_dt = shift_datetime_utc(dep.local_dt, timedelta(hours=-hours))
                    ci_note = f"按起飞前 {hours}h 估算，以航司实际开放时间为准"
                add(fid, "checkin", f"在线值机：{code}", ci_note, start=ci_dt, end=shift_datetime_utc(ci_dt, timedelta(minutes=30)), tz_name=dep.tz_name)
        fcu = str(flt.get("free_cancel_until") or "").strip()
        if fcu:
            d_only = parse_iso_date(fcu)
            if d_only is not None:
                add(fid, "free-cancel", f"免费取消截止：{code}", str(flt.get("refundable_rule") or ""), all_day_date=d_only)
            else:
                res = parse_local_datetime(fcu, flt.get("dep_tz"), iata=flt.get("dep_iata"))
                if res.ok and res.local_dt is not None and res.local_dt.tzinfo is not None:
                    add(fid, "free-cancel", f"免费取消截止：{code}", str(flt.get("refundable_rule") or ""), start=res.local_dt, end=shift_datetime_utc(res.local_dt, timedelta(minutes=30)), tz_name=res.tz_name)

    # 3. Stays: free cancel + check-in (strictly skip cancelled stays)
    for idx, stay in enumerate(data.get("stays") or [], 1):
        if not isinstance(stay, dict) or _is_cancelled_status(stay.get("status")):
            continue
        sid = str(stay.get("id") or f"stay-{idx:02d}")
        nights = sorted(d for d in (parse_iso_date(n) for n in stay.get("nights") or []) if d is not None)
        first_night = nights[0] if nights else None
        zone = str(stay.get("zone") or _day_zone_for(data, first_night))
        fcu = str(stay.get("free_cancel_until") or "").strip()
        if fcu:
            stay_note = sanitize_public_text(str(stay.get("note") or ""))
            stay_name = sanitize_public_text(str(stay.get("name") or sid))
            d_only = parse_iso_date(fcu)
            if d_only is not None:
                add(sid, "free-cancel", f"住宿免费取消截止：{stay_name}", stay_note, all_day_date=d_only)
            else:
                res_fcu = parse_local_datetime(fcu, stay.get("free_cancel_tz") or zone)
                if res_fcu.ok and res_fcu.local_dt is not None and res_fcu.local_dt.tzinfo is not None:
                    add(sid, "free-cancel", f"住宿免费取消截止：{stay_name}", stay_note, start=res_fcu.local_dt, end=shift_datetime_utc(res_fcu.local_dt, timedelta(minutes=30)), tz_name=res_fcu.tz_name)
                else:
                    m = _DATE_TIME_RE.search(fcu)
                    if m and m.group(2) and parse_iso_date(m.group(1)):
                        st, tzn = _aware(parse_iso_date(m.group(1)), m.group(2), str(stay.get("free_cancel_tz") or zone))  # type: ignore[arg-type]
                        if st is not None:
                            add(sid, "free-cancel", f"住宿免费取消截止：{stay_name}", stay_note, start=st, end=shift_datetime_utc(st, timedelta(minutes=30)), tz_name=tzn)
        if first_night is None:
            continue
        ci_text = str(stay.get("check_in") or "")
        ci_date = first_night
        md = _MD_RE.search(ci_text)
        if md:
            try:
                ci_date = date(first_night.year, int(md.group(1)), int(md.group(2)))
                if (ci_date - first_night).days < -180:
                    ci_date = date(first_night.year + 1, ci_date.month, ci_date.day)
            except ValueError:
                ci_date = first_night
        hm = _HM_RE.search(ci_text)
        title = f"入住：{stay.get('name', sid)}"
        desc = " | ".join(x for x in (ci_text, str(stay.get("location") or ""), str(stay.get("access") or "")) if x)
        if hm:
            st, tzn = _aware(ci_date, hm.group(1), zone)
            if st is not None:
                add(sid, "check-in", title, desc, start=st, end=shift_datetime_utc(st, timedelta(minutes=30)), tz_name=tzn)
                continue
        add(sid, "check-in", title, desc, all_day_date=ci_date)

    # 4. Hard booked route_leg departure cutoffs (including atlas_pages overrides via effective_day_legs)
    for day in data.get("days") or []:
        if not isinstance(day, dict) or parse_iso_date(day.get("date")) is None:
            continue
        stops = [s for s in day.get("stops") or [] if isinstance(s, dict)]
        for leg in effective_day_legs(day):
            if not isinstance(leg, dict) or str(leg.get("anchor_kind") or "") != "booked":
                continue
            fi, ti = leg.get("from"), leg.get("to")
            if leg.get("_page_only"):
                a, b = leg.get("_origin_point"), leg.get("_dest_point")
                if not isinstance(a, dict) or not isinstance(b, dict):
                    continue
            else:
                if not (isinstance(fi, int) and isinstance(ti, int) and 1 <= fi <= len(stops) and 1 <= ti <= len(stops)):
                    continue
                a, b = stops[fi - 1], stops[ti - 1]
                if isinstance(leg.get("_origin_point"), dict):
                    a = {**a, **leg["_origin_point"]}
                if isinstance(leg.get("_dest_point"), dict):
                    b = {**b, **leg["_dest_point"]}
            city = str(day.get("city") or "")
            dl = compute_leg_deadline(leg, day, (city, city), (a, b), str(leg.get("mode") or ""))
            if not dl or dl.get("status") != "calculated" or not dl.get("latest_iso") or dl.get("is_tbd_date"):
                continue
            latest = datetime.fromisoformat(dl["latest_iso"])
            if latest.tzinfo is None:
                continue
            tz_obj, tz_name = resolve_tz_info(dl.get("origin_tz") or day.get("zone"))
            leg_id = str(leg.get("leg_id") or f"{day.get('day_id')}-s{fi:02d}__s{ti:02d}")
            add(
                leg_id,
                "leave-by",
                f"最晚出发：{a.get('name', '')} → {b.get('name', '')}（{dl.get('anchor_label')} {dl.get('arrive_by')}）",
                str(dl.get("explanation") or ""),
                start=latest,
                end=shift_datetime_utc(latest, timedelta(minutes=15)),
                tz_name=tz_name or str(dl.get("origin_tz") or ""),
            )
    return out


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def _trip_dir(trip_dir: str | Path | None) -> Path | None:
    if trip_dir is None:
        return None
    p = Path(trip_dir)
    return p.parent if p.is_file() else p


def state_path(trip_dir: str | Path) -> Path:
    base = _trip_dir(trip_dir)
    assert base is not None
    return base / STATE_RELPATH


def load_state(trip_dir: str | Path | None) -> dict[str, Any]:
    """Load calendar sync state strictly.

    Returns an empty default ONLY when the state file does not exist.
    An existing file that is unreadable, invalid JSON, wrong structure, or unknown
    ``schema_version`` raises ``CorruptStateError`` and is left byte-for-byte intact
    (never reset to empty).
    """
    empty: dict[str, Any] = {
        "schema_version": STATE_SCHEMA_VERSION,
        "trip_id": "",
        "account": "",
        "calendar_id": "",
        "updated_at": "",
        "events": {},
    }
    if trip_dir is None:
        return empty
    p = state_path(trip_dir)
    raw = read_json_strict_or_missing(p, default_factory=lambda: None, expect_type=dict)
    if raw is None:
        return empty
    sv = raw.get("schema_version", STATE_SCHEMA_VERSION)
    if isinstance(sv, bool) or not isinstance(sv, int) or sv < 1 or sv > STATE_SCHEMA_VERSION:
        raise CorruptStateError(
            f"日历同步状态文件版本不受支持（schema_version={sv!r}）：{p.name}（原文件已保留）",
            path=p,
            reason="unknown_version",
        )
    events = raw.get("events", {})
    if not isinstance(events, dict):
        raise CorruptStateError(
            f"日历同步状态文件结构损坏（events 必须为对象）：{p.name}（原文件已保留）",
            path=p,
            reason="wrong_structure",
        )
    for k in ("trip_id", "account", "calendar_id", "updated_at"):
        val = raw.get(k, "")
        if val is not None and not isinstance(val, str):
            raise CorruptStateError(
                f"日历同步状态文件字段 {k} 类型错误：{p.name}（原文件已保留）",
                path=p,
                reason="wrong_structure",
            )
    empty.update({k: (raw.get(k) if raw.get(k) is not None else empty[k]) for k in empty})
    return empty


def save_state(trip_dir: str | Path, state: dict[str, Any]) -> Path:
    p = state_path(trip_dir)
    state = dict(state, updated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    atomic_write_json(p, state, ensure_ascii=False, indent=2)
    return p


def resolve_sync_binding(
    trip_dir: str | Path | None,
    *,
    account: str = "",
    calendar_id: str = "primary",
    trip_id: str = "",
) -> dict[str, Any]:
    """Load sync state strictly and resolve the bound account/calendar BEFORE constructing a provider.

    * Corrupt state file raises ``CorruptStateError`` immediately (file kept intact).
    * When state already binds an account (e.g. ``"work"``):
      - Omitting ``account`` (``""``) inherits the bound account ``"work"`` so the provider
        is constructed against ``"work"`` instead of whatever system default is active.
      - Passing a different explicit ``account`` (e.g. ``"personal"``) reports a conflict
        (``conflict=True``) instead of silently switching accounts.
    * Same conflict rule applies to ``calendar_id`` and ``trip_id``.
    """
    state = load_state(trip_dir)
    bound_account = str(state.get("account") or "").strip()
    bound_calendar = str(state.get("calendar_id") or "").strip()
    bound_trip_id = str(state.get("trip_id") or "").strip()
    req_account = str(account or "").strip()
    req_calendar = str(calendar_id or "primary").strip() or "primary"
    req_trip_id = str(trip_id or "").strip()

    reasons: list[str] = []
    if bound_calendar and bound_calendar != req_calendar:
        reasons.append(f"状态文件已绑定日历 {bound_calendar!r}，本次请求 {req_calendar!r}：为防重复，apply 将拒绝执行。")
    if req_account and bound_account and bound_account != req_account:
        reasons.append(f"状态文件已绑定账号 {bound_account!r}，本次请求 {req_account!r}：拒绝切换账号，apply 将拒绝执行。")
    if bound_trip_id and req_trip_id and bound_trip_id != req_trip_id:
        reasons.append(f"状态文件已绑定 trip_id={bound_trip_id!r}，与当前 {req_trip_id!r} 不一致：apply 将拒绝执行。")

    effective_account = bound_account if bound_account else req_account
    return {
        "account": effective_account,
        "bound_account": bound_account,
        "requested_account": req_account,
        "calendar_id": req_calendar,
        "bound_calendar_id": bound_calendar,
        "bound_trip_id": bound_trip_id,
        "conflict": bool(reasons),
        "conflict_reasons": reasons,
        "state": state,
    }


# ---------------------------------------------------------------------------
# Remote event helpers
# ---------------------------------------------------------------------------

def _private(ev: dict[str, Any]) -> dict[str, Any]:
    ext = ev.get("extendedProperties") if isinstance(ev, dict) else None
    priv = ext.get("private") if isinstance(ext, dict) else None
    return priv if isinstance(priv, dict) else {}


def event_travel_uid(ev: dict[str, Any]) -> str:
    """Return travel_uid only for managed events (private prop, or [Travel] marker + description line)."""
    uid = str(_private(ev).get("travelUid") or "").strip()
    if uid:
        return uid
    if str(ev.get("summary") or "").startswith(MANAGED_MARKER):
        m = _DESC_UID_RE.search(str(ev.get("description") or ""))
        if m:
            return m.group(1)
    return ""


def _event_payload_hash(ev: dict[str, Any]) -> str:
    h = str(_private(ev).get("travelPayloadHash") or "")
    if not h:
        m = _DESC_HASH_RE.search(str(ev.get("description") or ""))
        h = m.group(1) if m else ""
    return h


def _event_content_hash_stored(ev: dict[str, Any]) -> str:
    h = str(_private(ev).get("travelContentHash") or "")
    if not h:
        m = _DESC_CONTENT_RE.search(str(ev.get("description") or ""))
        h = m.group(1) if m else ""
    return h


def _event_time(val: Any) -> str:
    if isinstance(val, dict):
        return str(val.get("dateTime") or val.get("date") or "")
    return str(val or "")


def _event_is_all_day(ev: dict[str, Any]) -> bool:
    if "all_day" in ev:
        return bool(ev.get("all_day"))
    st = ev.get("start")
    return isinstance(st, dict) and bool(st.get("date")) and not st.get("dateTime")


def _event_current_content_hash(ev: dict[str, Any]) -> str:
    all_day = _event_is_all_day(ev)
    return content_hash(
        str(ev.get("summary") or ""),
        _event_time(ev.get("start")),
        _event_time(ev.get("end")),
        all_day,
        str(ev.get("description") or ""),
    )


def build_event_body(milestone: dict[str, Any]) -> dict[str, Any]:
    """Provider-neutral event body (extendedProperties + description markers for CLI round-trip)."""
    marker = (
        f"travel-uid: {milestone['travel_uid']}\n"
        f"travel-hash: {milestone['payload_hash']}\n"
        f"travel-content: {milestone['content_hash']}"
    )
    desc = sanitize_public_text((milestone.get("description") or "").strip())
    return {
        "summary": sanitize_public_text(str(milestone["summary"])),
        "description": (desc + "\n\n" if desc else "") + _MANAGED_FOOTER_HEADER + "\n" + marker,
        "start": milestone["start"],
        "end": milestone["end"],
        "all_day": bool(milestone["all_day"]),
        "timezone": milestone.get("timezone") or "",
        "extendedProperties": {
            "private": {
                "travelUid": milestone["travel_uid"],
                "travelPayloadHash": milestone["payload_hash"],
                "travelContentHash": milestone["content_hash"],
                "travelTripId": milestone.get("trip_id", ""),
            }
        },
    }


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def _action(kind: str, *, milestone: dict[str, Any] | None = None, key: str = "", uid: str = "",
            remote_event_id: str = "", reason: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {
        "action": kind,
        "logical_key": key or (milestone or {}).get("logical_key", ""),
        "travel_uid": uid or (milestone or {}).get("travel_uid", ""),
        "remote_event_id": remote_event_id,
        "reason": reason,
    }
    if milestone is not None:
        row.update(
            summary=milestone["summary"],
            start=milestone["start"],
            end=milestone["end"],
            all_day=milestone["all_day"],
            payload_hash=milestone["payload_hash"],
        )
        if kind in ("create", "update"):
            row["event"] = build_event_body(milestone)
    return row


def _verify_delete_safety(
    ev: dict[str, Any],
    *,
    trip_id: str,
    key: str,
    st_events: dict[str, Any],
    state_trip_id: str = "",
) -> tuple[bool, str]:
    """Verify ALL 4 invariants before allowing any remote DELETE:
    1) current trip_id matches event UID prefix, optional travelTripId, and bound state trip_id;
    2) exact logical_key matches event travel_uid and exists as synced in local state;
    3) event's remote id matches locally bound state[key].remote_event_id;
    4) event's current user-visible content_hash matches last known content_hash (not manually edited).
    """
    uid = event_travel_uid(ev)
    if not uid or not trip_id or not uid.startswith(f"{trip_id}:"):
        return False, "remote event trip_id/travel_uid does not match current trip; keeping untouched"
    ev_trip_id = str(_private(ev).get("travelTripId") or "").strip()
    if ev_trip_id and ev_trip_id != trip_id:
        return False, f"remote event travelTripId={ev_trip_id!r} mismatches current trip_id={trip_id!r}; keeping untouched"
    if state_trip_id and state_trip_id != trip_id:
        return False, f"local sync state trip_id={state_trip_id!r} mismatches current trip_id={trip_id!r}; keeping untouched"
    if uid != key:
        return False, f"remote event travel_uid={uid!r} mismatches logical_key={key!r}; keeping untouched"

    st = st_events.get(key)
    if not isinstance(st, dict) or st.get("status") != "synced":
        return False, "remote event is not bound as synced in local sync state; refusing unverified delete"
    if str(st.get("travel_uid") or key) != uid:
        return False, "local sync state travel_uid mismatches remote event; refusing delete"

    bound_rid = str(st.get("remote_event_id") or "").strip()
    rid = str(ev.get("id") or "").strip()
    if not bound_rid or not rid or rid != bound_rid:
        return False, f"remote_event_id={rid!r} does not match locally bound remote_event_id={bound_rid!r}; keeping untouched"

    expected_ch = str(st.get("content_hash") or "").strip()
    stored_ch = _event_content_hash_stored(ev)
    cur_ch = _event_current_content_hash(ev)
    if not expected_ch:
        return False, "local sync state lacks content_hash fingerprint; refusing unverified delete"
    if cur_ch != expected_ch or (stored_ch and cur_ch != stored_ch):
        return False, "remote event content_hash changed (manually edited on calendar); refusing delete and flagging conflict"
    return True, ""


def _compute_actions(
    milestones: list[dict[str, Any]],
    state: dict[str, Any],
    remote_events: list[dict[str, Any]] | None,
    trip_id: str,
    *,
    confirmed_missing: set[str] | None = None,
    unconfirmed_known: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    desired = {m["logical_key"]: m for m in milestones}
    st_events: dict[str, Any] = state.get("events") or {}
    state_trip_id = str(state.get("trip_id") or "")
    prefix = f"{trip_id}:"
    confirmed_missing = confirmed_missing or set()
    unconfirmed_known = unconfirmed_known or {}
    actions: list[dict[str, Any]] = []
    unmanaged = 0

    if remote_events is None:
        for key, m in desired.items():
            st = st_events.get(key) or {}
            if st.get("status") == "synced" and st.get("remote_event_id"):
                if st.get("payload_hash") == m["payload_hash"]:
                    actions.append(_action("skip", milestone=m, remote_event_id=st["remote_event_id"], reason="unchanged (state)"))
                else:
                    actions.append(_action("update", milestone=m, remote_event_id=st["remote_event_id"], reason="payload changed (state)"))
            else:
                actions.append(_action("create", milestone=m, reason="new milestone"))
        for key, st in st_events.items():
            if key not in desired and st.get("status") == "synced" and st.get("remote_event_id"):
                if not st.get("content_hash"):
                    actions.append(_action("conflict", key=key, uid=st.get("travel_uid", key), remote_event_id=st["remote_event_id"], reason="missing content_hash in state; verify manually before delete"))
                else:
                    actions.append(_action("delete", key=key, uid=st.get("travel_uid", key), remote_event_id=st["remote_event_id"], reason="milestone removed/cancelled (state)"))
        return actions, unmanaged

    by_uid: dict[str, list[dict[str, Any]]] = {}
    for ev in remote_events:
        if not isinstance(ev, dict):
            continue
        uid = event_travel_uid(ev)
        if not uid:
            unmanaged += 1
            continue
        if not uid.startswith(prefix):
            continue  # managed by another trip: never touched here
        by_uid.setdefault(uid, []).append(ev)

    handled: set[str] = set()
    for key, m in desired.items():
        uid = m["travel_uid"]
        handled.add(uid)
        evs = by_uid.get(uid) or []
        st = st_events.get(key) or {}
        bound_rid = str(st.get("remote_event_id") or "").strip()
        if st.get("status") == "synced" and bound_rid:
            # P0-07: If bound ID exact lookup failed/timed out/unsupported, NEVER auto-rebind
            # or update another same-UID event in the search window!
            if key in unconfirmed_known:
                actions.append(_action("conflict", milestone=m, remote_event_id=bound_rid, reason=unconfirmed_known[key]))
                continue
        if not evs:
            if st.get("status") in ("pending_create", "unconfirmed"):
                reason = (
                    "此前创建请求响应丢失且处于待核对状态（pending_create），"
                    "当前搜索窗口仍未查得该事件；为防重复创建已拒绝自动重建并标记 conflict"
                )
                actions.append(_action("conflict", milestone=m, remote_event_id=bound_rid, reason=reason))
            elif st.get("status") == "synced" and bound_rid:
                if key in confirmed_missing:
                    actions.append(_action("create", milestone=m, reason="recreate: remote event confirmed missing by exact id lookup"))
                else:
                    reason = (
                        f"已知远端事件 {bound_rid} 未出现在搜索窗口内且无法按 ID 精确核实；"
                        "为防重复创建已拒绝重建并标记 conflict"
                    )
                    actions.append(_action("conflict", milestone=m, remote_event_id=bound_rid, reason=reason))
            else:
                actions.append(_action("create", milestone=m, reason="new milestone"))
            continue
        if len(evs) > 1:
            bound_match = [e for e in evs if bound_rid and str(e.get("id") or "") == bound_rid]
            if len(bound_match) != 1:
                for amb in evs:
                    actions.append(_action(
                        "conflict",
                        milestone=m,
                        remote_event_id=str(amb.get("id") or ""),
                        reason="ambiguous duplicate remote events for same travel_uid; keeping all untouched for manual resolution",
                    ))
                continue
            ev = bound_match[0]
            for extra in evs:
                if extra is not ev:
                    actions.append(_action(
                        "conflict",
                        milestone=m,
                        remote_event_id=str(extra.get("id") or ""),
                        reason="unbound duplicate remote event for same travel_uid; refusing auto-delete",
                    ))
        else:
            ev = evs[0]
            # P0-07: refuse silent rebind/update to a different event ID while bound_rid wasn't confirmed missing
            if (
                st.get("status") == "synced"
                and bound_rid
                and str(ev.get("id") or "") != bound_rid
                and key not in confirmed_missing
            ):
                actions.append(_action(
                    "conflict",
                    milestone=m,
                    remote_event_id=str(ev.get("id") or ""),
                    reason=(
                        f"本地绑定远端事件 ID 为 {bound_rid}（未确认删除），窗口内查得另一同 UID 事件 "
                        f"{ev.get('id') or ''}；禁止自动改绑或覆盖，已标记 conflict"
                    ),
                ))
                continue
        rid = str(ev.get("id") or "")
        remote_hash = _event_payload_hash(ev)
        stored_content = _event_content_hash_stored(ev)
        user_edited = bool(stored_content) and stored_content != _event_current_content_hash(ev)
        if remote_hash == m["payload_hash"] and not user_edited:
            actions.append(_action("skip", milestone=m, remote_event_id=rid, reason="unchanged"))
        elif user_edited and remote_hash != m["payload_hash"]:
            actions.append(_action("conflict", milestone=m, remote_event_id=rid, reason="remote event was edited manually and the trip milestone also changed; resolve by hand"))
        elif user_edited:
            actions.append(_action("skip", milestone=m, remote_event_id=rid, reason="remote manually edited; trip unchanged — respecting your edit"))
        else:
            actions.append(_action("update", milestone=m, remote_event_id=rid, reason="payload changed"))

    for uid, evs in by_uid.items():
        if uid in handled:
            continue
        if len(evs) != 1:
            for ev in evs:
                actions.append(_action(
                    "conflict",
                    key=uid,
                    uid=uid,
                    remote_event_id=str(ev.get("id") or ""),
                    reason="ambiguous duplicate remote events for removed milestone; refusing auto-delete",
                ))
            continue
        ev = evs[0]
        rid = str(ev.get("id") or "")
        safe, fail_reason = _verify_delete_safety(ev, trip_id=trip_id, key=uid, st_events=st_events, state_trip_id=state_trip_id)
        if safe:
            actions.append(_action("delete", key=uid, uid=uid, remote_event_id=rid, reason="milestone removed/cancelled"))
        else:
            actions.append(_action("conflict", key=uid, uid=uid, remote_event_id=rid, reason=fail_reason))

    # Removed milestones whose known remote event was not in window AND exact lookup couldn't confirm
    for key, st in st_events.items():
        if key in desired or not isinstance(st, dict):
            continue
        if st.get("status") != "synced":
            continue
        uid = str(st.get("travel_uid") or key)
        if uid in by_uid or key in confirmed_missing:
            continue
        if key in unconfirmed_known:
            actions.append(_action(
                "conflict",
                key=key,
                uid=uid,
                remote_event_id=str(st.get("remote_event_id") or ""),
                reason=unconfirmed_known[key],
            ))
    return actions, unmanaged


def fetch_remote_events_with_known_ids(
    provider: CalendarProvider,
    calendar_id: str,
    state: dict[str, Any],
) -> tuple[list[dict[str, Any]], set[str], dict[str, str]]:
    """List managed events AND perform exact ID lookup for any locally bound ``remote_event_id``
    missing from the search window (e.g. rescheduled outside the -60/+450d window).

    Returns ``(remote_events, confirmed_missing_keys, unconfirmed_reasons_by_key)``:
    * Found by exact lookup with matching ``travel_uid`` -> merged into ``remote_events`` so
      callers update/skip/delete it in place instead of recreating.
    * Explicitly confirmed deleted/404/cancelled by ``provider.get_event`` -> in ``confirmed_missing``.
    * Lookup unsupported, errored, or returned mismatched UID -> in ``unconfirmed`` so
      ``_compute_actions`` returns ``conflict`` instead of recreating.
    """
    remote = list(provider.list_managed_events(calendar_id))
    if getattr(provider, "list_incomplete", False):
        err_msg = str(getattr(provider, "last_list_error", "") or "远端日历列表不完整（list_incomplete=True），已中止所有创建与删除操作。")
        raise CalendarListIncompleteError(err_msg)

    present_ids: set[str] = {
        str(e.get("id") or "")
        for e in remote
        if isinstance(e, dict) and str(e.get("id") or "")
    }
    confirmed_missing: set[str] = set()
    unconfirmed: dict[str, str] = {}
    getter = getattr(provider, "get_event", None)
    st_events = state.get("events") if isinstance(state, dict) else None
    if not isinstance(st_events, dict):
        return remote, confirmed_missing, unconfirmed

    for key, st in st_events.items():
        if not isinstance(st, dict) or st.get("status") != "synced":
            continue
        bound_rid = str(st.get("remote_event_id") or "").strip()
        if not bound_rid or bound_rid in present_ids:
            continue
        expected_uid = str(st.get("travel_uid") or key)
        if not callable(getter):
            unconfirmed[key] = (
                f"已知远端事件 {bound_rid} 未出现在搜索窗口内，且当前 provider 不支持按 ID 精确核实；"
                "为防重复创建已标记 conflict"
            )
            continue
        try:
            found = getter(calendar_id, bound_rid)
        except Exception as exc:
            unconfirmed[key] = (
                f"按 ID 精确核实远端事件 {bound_rid} 失败（{type(exc).__name__}: {exc}）；"
                "无法确认事件是否仍在窗口外，拒绝重建并标记 conflict"
            )
            continue
        if found is None:
            confirmed_missing.add(key)
            continue
        if not isinstance(found, dict):
            unconfirmed[key] = f"按 ID 精确核实远端事件 {bound_rid} 返回异常结果，已标记 conflict"
            continue
        if str(found.get("status") or "").strip().lower() == "cancelled":
            confirmed_missing.add(key)
            continue
        ev = dict(found)
        ev.setdefault("id", bound_rid)
        found_uid = event_travel_uid(ev)
        if found_uid != expected_uid:
            unconfirmed[key] = (
                f"按 ID 精确查得远端事件 {bound_rid}，但其 travel_uid（{found_uid!r}）与本地绑定（{expected_uid!r}）不一致；"
                "拒绝覆盖或重建并标记 conflict"
            )
            continue
        remote.append(ev)
        present_ids.add(str(ev["id"]))
    return remote, confirmed_missing, unconfirmed


def _count(actions: list[dict[str, Any]]) -> dict[str, int]:
    return {k: sum(1 for a in actions if a["action"] == k) for k in ACTIONS}


def plan_calendar_sync(
    trip: dict[str, Any],
    *,
    trip_dir: str | Path | None = None,
    remote_events: list[dict[str, Any]] | None = None,
    calendar_id: str = "primary",
    account: str = "",
    provider: CalendarProvider | None = None,
    confirmed_missing: set[str] | None = None,
    unconfirmed_known: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Dry-run: compute create/update/delete/skip/conflict actions. Writes nothing.

    Resolves the bound account/calendar from state BEFORE querying any provider; if
    ``account`` differs from the bound account, flags ``binding_mismatch=True`` /
    ``conflict=True`` and skips remote queries.
    """
    prepared = _prepare_trip(trip)
    has_tid = has_persisted_trip_id(prepared)
    milestones = build_calendar_milestones(prepared)
    tid = trip_identity(prepared)
    binding = resolve_sync_binding(trip_dir, account=account, calendar_id=calendar_id, trip_id=tid)
    state = binding["state"]
    binding_mismatch = binding["conflict"]
    warnings: list[str] = []
    if not has_tid:
        warnings.append(
            "行程缺少持久化 trip_id，远端日历同步（apply）将被拒绝以防同名行程互相覆盖或误删；"
            "请先运行 travel_cli.py migrate-ids <trip> --apply（离线 .ics 导出仍可用）。"
        )
    warnings.extend(binding["conflict_reasons"])

    if (
        remote_events is None
        and provider is not None
        and not binding_mismatch
    ):
        prov_has_acct = hasattr(provider, "account")
        prov_acct = str(getattr(provider, "account", "") or "").strip() if prov_has_acct else ""
        if binding["bound_account"] and prov_has_acct and prov_acct != binding["bound_account"]:
            binding_mismatch = True
            msg = f"状态文件已绑定账号 {binding['bound_account']!r}，但 provider 绑定为 {prov_acct!r}：拒绝查询与写入。"
            warnings.append(msg)
            binding["conflict_reasons"].append(msg)
        else:
            is_avail = getattr(provider, "is_available", None)
            if not callable(is_avail) or is_avail():
                try:
                    remote_events, confirmed_missing, unconfirmed_known = fetch_remote_events_with_known_ids(
                        provider, calendar_id, state
                    )
                except Exception:
                    remote_events = None  # offline / incomplete: fall back to state-only dry-run plan

    actions, unmanaged = _compute_actions(
        milestones,
        state,
        remote_events,
        tid,
        confirmed_missing=confirmed_missing,
        unconfirmed_known=unconfirmed_known,
    )
    return {
        "dry_run": True,
        "trip_id": tid,
        "has_persisted_trip_id": has_tid,
        "requires_migrate_ids": not has_tid,
        "calendar_id": calendar_id,
        "account": binding["account"],
        "bound_account": binding["bound_account"],
        "requested_account": binding["requested_account"],
        "remote_listing": remote_events is not None,
        "milestones": milestones,
        "actions": actions,
        "counts": _count(actions),
        "unmanaged_untouched": unmanaged,
        "binding_mismatch": binding_mismatch,
        "conflict": binding_mismatch,
        "conflict_reasons": list(binding["conflict_reasons"]),
        "warnings": warnings,
        "state_path": str(state_path(trip_dir)) if trip_dir is not None else "",
        "_trip": trip,
    }


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class GCalendarCLIProvider:
    """Thin adapter over the Antigravity `gcalendar` CLI (readonly search / mutate create|update|delete).

    The CLI has no extendedProperties flag, so the managed marker round-trips via the
    `[Travel]` summary prefix plus `travel-uid:` / `travel-hash:` description lines.
    """

    supports_all_day_update: bool = False

    def __init__(
        self,
        binary: str = "gcalendar",
        *,
        account: str = "",
        timeout_sec: float = 45.0,
        search_days_back: int = 60,
        search_days_ahead: int = 450,
        max_results: int = GCAL_MAX_RESULTS,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
    ) -> None:
        self.binary = binary
        self.account = account
        self.timeout_sec = timeout_sec
        self.search_days_back = search_days_back
        self.search_days_ahead = search_days_ahead
        self.max_results = max(1, int(max_results))
        self._runner = runner or subprocess.run
        self._available: bool | None = None
        self.list_incomplete: bool = False
        self.last_list_error: str = ""

    def _run(self, args: list[str]) -> str:
        exe = shutil.which(self.binary) or self.binary
        env = dict(os.environ)
        if self.account:
            env["AGY_ACCOUNT"] = self.account
        try:
            proc = self._runner(
                [exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=self.timeout_sec, env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise CalendarResponseLost(f"gcalendar 超时：{' '.join(args[:2])}") from exc
        except OSError as exc:
            raise CalendarProviderError(f"gcalendar 无法执行：{exc}") from exc
        if proc.returncode != 0:
            raise CalendarProviderError((proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[:400])
        return proc.stdout or ""

    def is_available(self) -> bool:
        if self._available is None:
            if not shutil.which(self.binary) and self._runner is subprocess.run:
                self._available = False
            else:
                try:
                    self._run(["--version"])
                    self._available = True
                except Exception:
                    self._available = False
        return self._available

    @staticmethod
    def _parse_json(text: str) -> Any:
        text = text.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError:
            start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [-1])
            if start >= 0:
                try:
                    return json.loads(text[start:])
                except ValueError:
                    return None
        return None

    def list_managed_events(self, calendar_id: str) -> list[dict[str, Any]]:
        self.list_incomplete = False
        self.last_list_error = ""
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=self.search_days_back)).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = (now + timedelta(days=self.search_days_ahead)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out = self._run([
            "readonly", "search", "travel-uid",
            "--cal", calendar_id, "--start", start, "--end", end,
            "--max", str(self.max_results), "--json",
        ])
        parsed = self._parse_json(out)
        if parsed is None:
            self.list_incomplete = True
            self.last_list_error = "gcalendar 搜索输出为空或 JSON 被截断/无法解析，已中止同步以防重复创建或误删。"
            raise CalendarListIncompleteError(self.last_list_error)
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict):
            if parsed.get("nextPageToken") or parsed.get("next_page_token") or parsed.get("truncated") or parsed.get("hasMore"):
                self.list_incomplete = True
                self.last_list_error = "远端日历搜索存在未拉取分页或截断标记，已中止同步以防重复创建或误删。"
                raise CalendarListIncompleteError(self.last_list_error)
            raw_items = parsed.get("events") if "events" in parsed else parsed.get("items")
            if not isinstance(raw_items, list):
                self.list_incomplete = True
                self.last_list_error = "gcalendar 搜索 JSON 缺少有效 events/items 列表，已中止同步。"
                raise CalendarListIncompleteError(self.last_list_error)
            items = raw_items
        else:
            self.list_incomplete = True
            self.last_list_error = "gcalendar 搜索 JSON 结构异常，已中止同步。"
            raise CalendarListIncompleteError(self.last_list_error)

        if len(items) >= self.max_results:
            self.list_incomplete = True
            self.last_list_error = (
                f"远端日历搜索命中上限（{len(items)} >= {self.max_results}），列表可能不完整，已中止所有创建与删除操作。"
            )
            raise CalendarListIncompleteError(self.last_list_error)

        managed = []
        for ev in items:
            if not isinstance(ev, dict):
                continue
            norm = self._normalize_remote_event(ev)
            if event_travel_uid(norm):
                managed.append(norm)
        return managed

    @staticmethod
    def _normalize_remote_event(ev: dict[str, Any], *, fallback_id: str = "") -> dict[str, Any]:
        norm: dict[str, Any] = {
            "id": str(ev.get("id") or ev.get("eventId") or fallback_id),
            "summary": str(ev.get("summary") or ev.get("title") or ""),
            "description": str(ev.get("description") or ""),
            "start": ev.get("start"),
            "end": ev.get("end"),
        }
        if ev.get("status"):
            norm["status"] = str(ev["status"])
        if isinstance(ev.get("extendedProperties"), dict):
            norm["extendedProperties"] = ev["extendedProperties"]
        return norm

    _CLI_OR_INFRA_ERR_TOKENS: tuple[str, ...] = (
        "command not found",
        "unknown command",
        "unknown subcommand",
        "unknown flag",
        "unrecognized",
        "invalid command",
        "not recognized",
        "not installed",
        "no such file",
        "executable",
        "usage:",
        "calendar not found",
        "calendar_not_found",
        "permission denied",
        "unauthorized",
        "timed out",
        "timeout",
        "proxy",
        "upstream",
        "no route",
        "bad gateway",
        "gateway",
        "nginx",
        "cloudflare",
        "envoy",
        "haproxy",
        "connection refused",
        "connection reset",
        "broken pipe",
        "endpoint not found",
        "route not found",
        "path not found",
        "404 page not found",
        "<!doctype",
        "<html",
    )
    _EVENT_MISSING_PATTERNS: tuple[re.Pattern[str], ...] = (
        re.compile(r"\b(?:event\s+not\s+found|eventnotfound|event\s+(?:has\s+been|was)\s+deleted|resource\s+has\s+been\s+deleted)\b", re.I),
        re.compile(r'(?:"status"\s*:\s*"cancelled"|status\s*[:=]+\s*["\']?cancelled["\']?)', re.I),
        re.compile(r"\bgoogleapi:\s*error\s+(?:404|410)\b.*\b(?:not\s*found|deleted|gone)\b", re.I | re.S),
    )
    _JSON_CODE_404_410_RE = re.compile(r'"code"\s*:\s*(?:404|410)\b', re.I)
    _JSON_REASON_MISSING_RE = re.compile(r'"reason"\s*:\s*"(?:notfound|deleted)"', re.I)

    @classmethod
    def _is_confirmed_event_missing_error(cls, msg: str) -> bool:
        """Accept ONLY explicit Google Calendar event-level 404/410 or cancelled evidence.

        Generic HTTP/proxy/upstream 404 errors (e.g. 'proxy HTTP 404 no route to upstream')
        MUST return False so callers treat them as conflict/error and never duplicate events.
        """
        low = str(msg or "").lower()
        if any(tok in low for tok in cls._CLI_OR_INFRA_ERR_TOKENS):
            return False
        if any(p.search(low) for p in cls._EVENT_MISSING_PATTERNS):
            return True
        if cls._JSON_CODE_404_410_RE.search(low) and cls._JSON_REASON_MISSING_RE.search(low):
            return True
        return False

    def get_event(self, calendar_id: str, event_id: str) -> dict[str, Any] | None:
        """Exact lookup by remote event id (independent of search time window).

        Returns normalized event dict if found and active, ``None`` ONLY when the
        server explicitly confirms the EVENT is deleted/not-found (HTTP 404/410 or
        cancelled — NEVER CLI `command not found` / unknown subcommand), and raises
        ``CalendarProviderError`` for any other failure so callers mark conflict.
        """
        try:
            out = self._run(["readonly", "get", event_id, "--cal", calendar_id, "--json"])
        except CalendarProviderError as exc:
            if self._is_confirmed_event_missing_error(str(exc)):
                return None
            raise
        parsed = self._parse_json(out)
        if not isinstance(parsed, dict):
            raise CalendarProviderError(f"gcalendar get {event_id} 返回非对象 JSON，无法确认事件状态。")
        ev = parsed.get("event") if isinstance(parsed.get("event"), dict) else parsed
        if str(ev.get("status") or "").strip().lower() == "cancelled":
            return None
        return self._normalize_remote_event(ev, fallback_id=event_id)

    def _mutation_args(self, event: dict[str, Any]) -> list[str]:
        args = ["--summary", event["summary"], "--description", event["description"], "--start", event["start"], "--end", event["end"], "--send-updates", "none"]
        return args

    def create_event(self, calendar_id: str, event: dict[str, Any]) -> dict[str, Any]:
        args = ["mutate", "create", "--cal", calendar_id, *self._mutation_args(event), "--json"]
        if event.get("all_day"):
            args.append("--all-day")
        out = self._run(args)
        parsed = self._parse_json(out)
        eid = ""
        if isinstance(parsed, dict):
            eid = str(parsed.get("id") or parsed.get("eventId") or "")
        if not eid:
            m = re.search(r"(?im)^\s*(?:event\s*)?id:\s*(\S+)", out)
            eid = m.group(1) if m else ""
        if not eid:
            raise CalendarResponseLost("gcalendar create 未返回事件 ID（可能已创建，需回查 travel_uid）")
        return dict(event, id=eid)

    def update_event(self, calendar_id: str, event_id: str, event: dict[str, Any]) -> dict[str, Any]:
        if event.get("all_day"):
            # `mutate update` has no --all-day: NEVER perform blind delete-then-create (risks losing reminder).
            raise CalendarUnsupportedUpdateError(
                "gcalendar CLI 的 mutate update 不支持全天事件原地更新，为防删除后重建失败丢失提醒，已保留原事件并标记 conflict，请手动更新。"
            )
        self._run(["mutate", "update", event_id, "--cal", calendar_id, *self._mutation_args(event)])
        return dict(event, id=event_id)

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._run(["mutate", "delete", event_id, "--cal", calendar_id, "--send-updates", "none"])


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def _ics_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_dt(prop: str, value: str, all_day: bool) -> str:
    if all_day:
        return f"{prop};VALUE=DATE:{value[:10].replace('-', '')}"
    dt = datetime.fromisoformat(value)
    return f"{prop}:{dt.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"


def _split_ics_vevents(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    header: list[str] = []
    vevents: list[list[str]] = []
    cur: list[str] | None = None
    for ln in lines:
        if ln == "BEGIN:VEVENT":
            cur = [ln]
        elif cur is not None:
            cur.append(ln)
            if ln == "END:VEVENT":
                vevents.append(cur)
                cur = None
        elif ln != "END:VCALENDAR":
            header.append(ln)
    return header, vevents


def _vevent_uid(block: list[str]) -> str:
    for ln in block:
        if ln.startswith("UID:"):
            return ln[4:].strip()
    return ""


def _parse_ics_uid_parts(uid: str) -> tuple[str, str, str]:
    """Parse '{trip_prefix}:{entity}:{kind}[... ]@travel.local' -> (trip_prefix, entity, base_kind)."""
    if not uid.endswith(UID_SUFFIX):
        return "", "", ""
    core = uid[: -len(UID_SUFFIX)]
    parts = core.split(":")
    if len(parts) < 3:
        return "", "", ""
    kind = re.sub(r"-\d+$", "", parts[2])
    return parts[0], parts[1], kind


def write_fallback_ics(milestones: list[dict[str, Any]], target: Path, *, trip: dict[str, Any] | None = None) -> Path:
    """Write offline .ics: extras_export.export_ics(trip) base + every milestone VEVENT (deduplicated, binary UTF-8 CRLF)."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if trip is not None:
        from extras_export import export_ics

        export_ics(trip, target)
        raw_text = target.read_bytes().decode("utf-8").replace("\r\r\n", "\n").replace("\r\n", "\n")
        header_lines, base_vevents = _split_ics_vevents(raw_text.rstrip("\n").split("\n"))
    else:
        header_lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//TravelWorkflow//CalendarSync 4.0//ZH", "CALSCALE:GREGORIAN"]
        base_vevents = []

    # Map calendar_sync milestone kinds that supersede extras_export base VEVENT kinds for the same entity
    covered_departures = {
        (m.get("trip_id", ""), _token(m.get("entity_id", ""), "item"))
        for m in milestones
        if m.get("milestone_kind") == "departure"
    }
    covered_cancels = {
        (m.get("trip_id", ""), _token(m.get("entity_id", ""), "item"))
        for m in milestones
        if m.get("milestone_kind") == "free-cancel"
    }
    milestone_uids = {m["travel_uid"] for m in milestones}

    base_lines = list(header_lines)
    existing_uids: set[str] = set()
    for block in base_vevents:
        uid = _vevent_uid(block)
        if uid in milestone_uids:
            continue
        t_pref, ent, kind = _parse_ics_uid_parts(uid)
        if kind == "flight" and (t_pref, ent) in covered_departures:
            continue  # superseded by calendar_sync departure:1 VEVENT (avoid duplicate flight departure)
        if kind == "cancel-deadline" and (t_pref, ent) in covered_cancels:
            continue  # superseded by calendar_sync free-cancel:1 VEVENT
        base_lines.extend(block)
        if uid:
            existing_uids.add(uid)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for m in milestones:
        if m["travel_uid"] in existing_uids:
            continue
        body = build_event_body(m)
        base_lines.extend([
            "BEGIN:VEVENT",
            f"UID:{m['travel_uid']}",
            f"DTSTAMP:{stamp}",
            _ics_dt("DTSTART", m["start"], m["all_day"]),
            _ics_dt("DTEND", m["end"], m["all_day"]),
            f"SUMMARY:{_ics_escape(m['summary'])}",
            f"DESCRIPTION:{_ics_escape(body['description'])}",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-PT1H",
            f"DESCRIPTION:{_ics_escape('提前1小时提醒：' + m['summary'])}",
            "END:VALARM",
            "END:VEVENT",
        ])
    base_lines.append("END:VCALENDAR")
    ics_text = "\r\n".join(base_lines) + "\r\n"
    target.write_bytes(ics_text.encode("utf-8"))
    return target


def _fallback(plan: dict[str, Any], trip: dict[str, Any] | None, trip_dir: str | Path | None, fallback_ics_path: str | Path | None, reason: str) -> dict[str, Any]:
    base = _trip_dir(trip_dir)
    if fallback_ics_path is not None:
        target = Path(fallback_ics_path)
    elif base is not None:
        target = base / "扩展导出" / f"{base.name}-calendar-sync.ics"
    else:
        return {"ok": False, "mode": "fallback_ics", "error": f"{reason}；且未提供 trip_dir / fallback_ics_path，无法写出 .ics。", "ics_path": ""}
    path = write_fallback_ics(plan.get("milestones") or [], target, trip=trip)
    return {
        "ok": True,
        "mode": "fallback_ics",
        "reason": reason,
        "ics_path": str(path),
        "event_count": len(plan.get("milestones") or []),
        "counts": {k: 0 for k in ACTIONS},
        "applied": [],
        "unmanaged_untouched": 0,
    }


def _find_by_uid(events: list[dict[str, Any]], uid: str) -> dict[str, Any] | None:
    return next((e for e in events if event_travel_uid(e) == uid), None)


def apply_calendar_sync(
    plan: dict[str, Any],
    provider: CalendarProvider | None,
    *,
    trip_dir: str | Path | None = None,
    fallback_ics_path: str | Path | None = None,
    trip: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a plan idempotently against a provider (re-lists remote; dedups by travel_uid).

    Falls back to a local .ics (mode="fallback_ics") when the provider is missing/unavailable/offline.
    """
    trip = trip if trip is not None else plan.get("_trip")
    calendar_id = str(plan.get("calendar_id") or "primary")
    plan_trip_id = str(plan.get("trip_id") or "")

    # 1) Load sync state strictly & resolve bound account/calendar BEFORE constructing or
    #    calling any provider (corrupt state raises CorruptStateError; account mismatch conflicts).
    requested_account = str(
        plan.get("requested_account")
        if "requested_account" in plan
        else (plan.get("account") or "")
    ).strip()
    if not requested_account and provider is not None and hasattr(provider, "account"):
        requested_account = str(getattr(provider, "account") or "").strip()
    binding = resolve_sync_binding(
        trip_dir,
        account=requested_account,
        calendar_id=calendar_id,
        trip_id=plan_trip_id,
    )
    if binding["conflict"]:
        err_msg = "；".join(binding["conflict_reasons"])
        return {
            "ok": False,
            "mode": "provider",
            "binding_mismatch": True,
            "conflict": True,
            "error": err_msg,
            "errors": list(binding["conflict_reasons"]),
            "applied": [],
            "counts": {k: 0 for k in ACTIONS},
            "unmanaged_untouched": 0,
        }
    if provider is None:
        provider = GCalendarCLIProvider(account=binding["account"])
    elif binding["bound_account"] and hasattr(provider, "account"):
        prov_acct = str(getattr(provider, "account") or "").strip()
        if prov_acct != binding["bound_account"]:
            err_msg = f"状态已绑定账号 {binding['bound_account']!r}，但 provider 账号为 {prov_acct!r}，拒绝写入。"
            return {
                "ok": False,
                "mode": "provider",
                "binding_mismatch": True,
                "conflict": True,
                "error": err_msg,
                "errors": [err_msg],
                "applied": [],
                "counts": {k: 0 for k in ACTIONS},
                "unmanaged_untouched": 0,
            }

    is_avail = getattr(provider, "is_available", None)
    if callable(is_avail) and not is_avail():
        return _fallback(plan, trip, trip_dir, fallback_ics_path, "gcalendar CLI 不可用或未登录")

    if "has_persisted_trip_id" in plan:
        has_tid = bool(plan["has_persisted_trip_id"])
    elif isinstance(trip, dict):
        has_tid = has_persisted_trip_id(trip)
    else:
        tid_cand = str(plan.get("trip_id") or "")
        has_tid = bool(tid_cand) and not tid_cand.startswith("trip-")
    if not has_tid:
        err_msg = (
            "行程缺少持久化 trip_id，拒绝写入或删除远端日历事件（避免同名行程互相覆盖或误删）；"
            "请先运行 travel_cli.py migrate-ids <trip> --apply（或使用 --fallback-ics 导出本地日历）。"
        )
        return {
            "ok": False,
            "mode": "provider",
            "requires_migrate_ids": True,
            "error": err_msg,
            "errors": [err_msg],
            "applied": [],
            "counts": {k: 0 for k in ACTIONS},
            "unmanaged_untouched": 0,
        }

    state = binding["state"]
    try:
        remote, confirmed_missing, unconfirmed_known = fetch_remote_events_with_known_ids(
            provider, calendar_id, state
        )
    except CalendarListIncompleteError as exc:
        return {
            "ok": False,
            "mode": "provider",
            "list_incomplete": True,
            "error": str(exc),
            "errors": [str(exc)],
            "applied": [],
            "counts": {k: 0 for k in ACTIONS},
            "unmanaged_untouched": 0,
        }
    except Exception as exc:
        return _fallback(plan, trip, trip_dir, fallback_ics_path, f"读取远端日历失败（离线？）：{type(exc).__name__}: {exc}")

    state["calendar_id"] = calendar_id
    state["account"] = binding["account"]
    state["trip_id"] = plan_trip_id or state.get("trip_id") or ""

    milestones = plan.get("milestones") or []
    by_key = {m["logical_key"]: m for m in milestones}
    actions, unmanaged = _compute_actions(
        milestones,
        state,
        remote,
        plan_trip_id,
        confirmed_missing=confirmed_missing,
        unconfirmed_known=unconfirmed_known,
    )
    events_state: dict[str, Any] = state.setdefault("events", {})
    applied: list[dict[str, Any]] = []
    errors: list[str] = []
    now_iso = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: E731

    def persist() -> None:
        if trip_dir is not None:
            save_state(trip_dir, state)

    def record(key: str, m: dict[str, Any], rid: str, status: str = "synced") -> None:
        events_state[key] = {
            "travel_uid": m["travel_uid"],
            "remote_event_id": rid,
            "payload_hash": m["payload_hash"],
            "content_hash": m["content_hash"],
            "status": status,
            "summary": m["summary"],
            "synced_at": now_iso(),
        }

    for act in actions:
        kind = act["action"]
        key = act["logical_key"]
        m = by_key.get(key)
        result = dict(act)
        result.pop("event", None)
        try:
            if kind == "skip":
                if m is not None and act.get("remote_event_id"):
                    prev = events_state.get(key) or {}
                    if (
                        prev.get("remote_event_id") != act["remote_event_id"]
                        or prev.get("status") != "synced"
                        or not prev.get("content_hash")
                    ):
                        record(key, m, act["remote_event_id"])
                result["outcome"] = "skipped"
            elif kind == "conflict":
                result["outcome"] = "left_untouched"
            elif kind == "create" and m is not None:
                body = act["event"]
                existing = _find_by_uid(remote, m["travel_uid"])
                if existing is not None:
                    rid, outcome = str(existing.get("id") or ""), "adopted_existing"
                    record(key, m, rid)
                    result.update(outcome=outcome, remote_event_id=rid)
                    persist()
                else:
                    # P0-F: persist pending_create intent BEFORE sending create_event() so even a
                    # lost response followed by a failed/timeout/list_incomplete lookup leaves a
                    # durable pending marker and subsequent runs NEVER call create_event() twice!
                    record(key, m, "", status="pending_create")
                    events_state[key]["pending_reason"] = "create_in_flight"
                    persist()
                    try:
                        created = provider.create_event(calendar_id, body)
                        rid, outcome = str(created.get("id") or ""), "created"
                        remote.append(dict(body, id=rid))
                        record(key, m, rid, status="synced")
                        result.update(outcome=outcome, remote_event_id=rid)
                        persist()
                    except (TimeoutError, ConnectionError, OSError, CalendarResponseLost) as exc:
                        # Update durable pending_reason BEFORE any follow-up lookup that may fail/timeout.
                        events_state[key]["pending_reason"] = f"{type(exc).__name__}: {exc}"
                        persist()
                        try:
                            remote = list(provider.list_managed_events(calendar_id))
                        except CalendarListIncompleteError:
                            raise
                        except Exception as lookup_exc:
                            reason = (
                                f"创建请求响应丢失且后续回查失败（{type(lookup_exc).__name__}: {lookup_exc}），"
                                f"已保留待核对状态（pending_create）并停止重试以防重复创建：{type(exc).__name__}: {exc}"
                            )
                            events_state[key]["pending_reason"] = f"{type(exc).__name__}: {exc}; lookup_error={type(lookup_exc).__name__}: {lookup_exc}"
                            persist()
                            result["action"] = "conflict"
                            result["outcome"] = "pending_unconfirmed"
                            result["reason"] = reason
                            errors.append(f"create {key}: {reason}")
                        else:
                            if getattr(provider, "list_incomplete", False):
                                raise CalendarListIncompleteError("回查远端事件列表不完整，已中止重试创建以防重复。") from exc
                            found = _find_by_uid(remote, m["travel_uid"])
                            if found is not None:
                                rid = str(found.get("id") or "")
                                record(key, m, rid, status="synced")
                                result.update(outcome="adopted_after_lost_response", remote_event_id=rid)
                                persist()
                            else:
                                reason = (
                                    f"创建请求响应丢失且回查暂未找到事件，为防重复创建已停止重试并记为待核对（pending_create）："
                                    f"{type(exc).__name__}: {exc}"
                                )
                                persist()
                                result["action"] = "conflict"
                                result["outcome"] = "pending_unconfirmed"
                                result["reason"] = reason
                                errors.append(f"create {key}: {reason}")
            elif kind == "update" and m is not None:
                prev_st = events_state.get(key) if isinstance(events_state.get(key), dict) else {}
                bound_rid = str(prev_st.get("remote_event_id") or "").strip()
                if (
                    prev_st.get("status") == "synced"
                    and bound_rid
                    and str(act.get("remote_event_id") or "") != bound_rid
                    and key not in confirmed_missing
                ):
                    result["action"] = "conflict"
                    result["outcome"] = "left_untouched"
                    result["reason"] = f"执行前二次核验拦截：目标事件 ID {act.get('remote_event_id')!r} 与本地绑定 {bound_rid!r} 不一致，拒绝覆盖"
                elif m.get("all_day") and getattr(provider, "supports_all_day_update", True) is False:
                    result["action"] = "conflict"
                    result["outcome"] = "left_untouched"
                    result["reason"] = "provider 不支持全天事件原地更新，为防删除后重建失败丢失提醒，已保留原事件并标记 conflict"
                else:
                    try:
                        updated = provider.update_event(calendar_id, act["remote_event_id"], act["event"])
                    except CalendarUnsupportedUpdateError as exc:
                        result["action"] = "conflict"
                        result["outcome"] = "left_untouched"
                        result["reason"] = str(exc)
                    else:
                        rid = str((updated or {}).get("id") or act["remote_event_id"])
                        record(key, m, rid)
                        result.update(outcome="updated", remote_event_id=rid)
                        persist()
            elif kind == "delete":
                target = next((e for e in remote if str(e.get("id") or "") == act["remote_event_id"]), None)
                if target is None:
                    result["outcome"] = "not_found_skipped"
                else:
                    safe, fail_reason = _verify_delete_safety(
                        target,
                        trip_id=plan_trip_id,
                        key=key,
                        st_events=events_state,
                        state_trip_id=str(state.get("trip_id") or ""),
                    )
                    if not safe:
                        result["action"] = "conflict"
                        result["outcome"] = "left_untouched"
                        result["reason"] = fail_reason
                    else:
                        provider.delete_event(calendar_id, act["remote_event_id"])
                        remote = [e for e in remote if e is not target]
                        result["outcome"] = "deleted"
                        if key not in by_key:
                            prev = events_state.get(key)
                            if prev is not None:
                                prev.update(status="deleted", remote_event_id="", synced_at=now_iso())
                persist()
        except CalendarListIncompleteError as exc:
            result["outcome"] = "error"
            result["error"] = str(exc)
            errors.append(f"{kind} {key}: {exc}")
            applied.append(result)
            persist()
            return {
                "ok": False,
                "mode": "provider",
                "list_incomplete": True,
                "calendar_id": calendar_id,
                "account": state["account"],
                "applied": applied,
                "counts": _count(applied),
                "outcomes": {o: sum(1 for a in applied if a.get("outcome") == o) for o in sorted({a.get("outcome", "") for a in applied})},
                "errors": errors,
                "unmanaged_untouched": unmanaged,
                "state_path": str(state_path(trip_dir)) if trip_dir is not None else "",
            }
        except Exception as exc:
            result["outcome"] = "error"
            result["error"] = f"{type(exc).__name__}: {exc}"
            errors.append(f"{kind} {key}: {result['error']}")
        applied.append(result)

    persist()
    return {
        "ok": not errors,
        "mode": "provider",
        "calendar_id": calendar_id,
        "account": state["account"],
        "applied": applied,
        "counts": _count(applied),
        "outcomes": {o: sum(1 for a in applied if a.get("outcome") == o) for o in sorted({a.get("outcome", "") for a in applied})},
        "errors": errors,
        "unmanaged_untouched": unmanaged,
        "state_path": str(state_path(trip_dir)) if trip_dir is not None else "",
    }
