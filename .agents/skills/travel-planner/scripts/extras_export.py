"""On-demand extra exporters: .ics calendar gates, .kml offline map pins, and .xlsx budget/checklist."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from html import escape
import io
from pathlib import Path
import re
from typing import Any

from boundary import sanitize_public_text as _boundary_sanitize_public_text
from geo_nav import normalize_to_wgs84
from io_primitives import atomic_write_bytes, atomic_write_text
from schema_model import format_day_date
from stop_policy import (
    is_cancelled_status,
    is_en_lang,
    is_optional_stop,
    normalize_budget_items,
    safe_public_entity_token,
    safe_public_trip_token,
    stop_booking_refs,
)
from time_calc import (
    airport_coords,
    evaluate_flight,
    is_tbd_date,
    parse_booking_deadline,
    parse_iso_date,
    parse_local_datetime,
    resolve_stop_window,
    resolve_tz_info,
    shift_datetime_utc,
)


def _ics_escape(text: str) -> str:
    norm = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return norm.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold_ics_line(line: str, limit: int = 75) -> str:
    """Fold an RFC 5545 content line at `limit` UTF-8 octets without splitting multi-byte chars."""
    raw = str(line).replace("\r\n", "").replace("\r", "").replace("\n", "")
    if len(raw.encode("utf-8")) <= limit:
        return raw
    chunks: list[str] = []
    cur: list[str] = []
    cur_bytes = 0
    # Continuation lines begin with a single leading space (1 octet)
    max_octets = limit
    for ch in raw:
        ch_bytes = len(ch.encode("utf-8"))
        if cur and cur_bytes + ch_bytes > max_octets:
            chunks.append("".join(cur))
            cur = [ch]
            cur_bytes = ch_bytes
            max_octets = max(1, limit - 1)
        else:
            cur.append(ch)
            cur_bytes += ch_bytes
    if cur:
        chunks.append("".join(cur))
    return "\r\n ".join(chunks)


def unfold_ics_text(text: str) -> str:
    """Unfold RFC 5545 continuation lines (CRLF/LF followed by single space or horizontal tab)."""
    norm = str(text).replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n[ \t]", "", norm)


def _uid_token(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-")
    return cleaned[:48] if cleaned else fallback


def _trip_uid_prefix(trip: dict[str, Any]) -> str:
    seed = f"{trip.get('title', 'trip')}|{trip.get('destination', '')}"
    return safe_public_trip_token(trip.get("trip_id"), fallback_seed=seed)


def _safe_ics_label(raw_name: Any, fallback: str) -> str:
    cleaned = _boundary_sanitize_public_text(str(raw_name or "")).strip()
    if not cleaned or cleaned in ("[已隐藏]", "[REDACTED]"):
        return fallback
    return cleaned


def _format_ics_dt(prop: str, dt: datetime, tz_name: str) -> str:
    if tz_name:
        return f"{prop};TZID={tz_name}:{dt.strftime('%Y%m%dT%H%M%S')}"
    if dt.tzinfo is not None:
        utc_dt = dt.astimezone(timezone.utc)
        return f"{prop}:{utc_dt.strftime('%Y%m%dT%H%M%SZ')}"
    return f"{prop}:{dt.strftime('%Y%m%dT%H%M%S')}"


def export_ics(trip: dict[str, Any], target: Path) -> Path:
    """Export RFC 5545 .ics calendar with deterministic UIDs, IANA TZID, cross-day support, and TBD skipping."""
    now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    trip_prefix = _trip_uid_prefix(trip)
    is_en = is_en_lang(trip)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//PocketTrip//EditorialPlanner 5.0//{'EN' if is_en else 'ZH'}",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_ics_escape(_boundary_sanitize_public_text(str(trip.get('title', 'Trip Schedule' if is_en else '旅行日程'))))}",
    ]
    used_uids: set[str] = set()

    def make_uid(entity_id: str, milestone_kind: str) -> str:
        safe_eid = safe_public_entity_token(trip_prefix, entity_id, fallback="item", prefix="ent")
        base = f"{trip_prefix}:{safe_eid}:{_uid_token(milestone_kind, 'event')}"
        cand = base
        n = 2
        while cand in used_uids:
            cand = f"{base}-{n}"
            n += 1
        used_uids.add(cand)
        return f"{cand}@travel.local"

    def add_all_day_event(entity_id: str, milestone_kind: str, summary: str, desc: str, start_date_str: str, end_date_str: str):
        uid = make_uid(entity_id, milestone_kind)
        summary = _boundary_sanitize_public_text(summary)
        desc = _boundary_sanitize_public_text(desc)
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{now_stamp}",
            f"DTSTART;VALUE=DATE:{start_date_str}",
            f"DTEND;VALUE=DATE:{end_date_str}",
            f"SUMMARY:{_ics_escape(summary)}",
        ])
        if desc:
            lines.append(f"DESCRIPTION:{_ics_escape(desc)}")
        alarm_pairs = (("-P1D", "1d reminder"), ("-PT1H", "1h reminder")) if is_en else (("-P1D", "提前1天提醒"), ("-PT1H", "提前1小时提醒"))
        alarm_sep = ": " if is_en else "："
        for trigger, label in alarm_pairs:
            lines.extend([
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"TRIGGER:{trigger}",
                f"DESCRIPTION:{_ics_escape(label + alarm_sep + summary)}",
                "END:VALARM",
            ])
        lines.append("END:VEVENT")

    def add_timed_event(
        entity_id: str,
        milestone_kind: str,
        summary: str,
        desc: str,
        start_dt: datetime,
        start_tz_name: str,
        end_dt: datetime,
        end_tz_name: str,
    ):
        uid = make_uid(entity_id, milestone_kind)
        summary = _boundary_sanitize_public_text(summary)
        desc = _boundary_sanitize_public_text(desc)
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{now_stamp}",
            _format_ics_dt("DTSTART", start_dt, start_tz_name),
            _format_ics_dt("DTEND", end_dt, end_tz_name),
            f"SUMMARY:{_ics_escape(summary)}",
        ])
        if desc:
            lines.append(f"DESCRIPTION:{_ics_escape(desc)}")
        alarm_pairs = (("-P1D", "1d reminder"), ("-PT1H", "1h reminder")) if is_en else (("-P1D", "提前1天提醒"), ("-PT1H", "提前1小时提醒"))
        alarm_sep = ": " if is_en else "："
        for trigger, label in alarm_pairs:
            lines.extend([
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"TRIGGER:{trigger}",
                f"DESCRIPTION:{_ics_escape(label + alarm_sep + summary)}",
                "END:VALARM",
            ])
        lines.append("END:VEVENT")

    # 1. Pre-trip checklist items with concrete ISO date in due_date/due (VALUE=DATE all-day; skip TBD)
    for c_idx, item in enumerate(trip.get("checklist") or [], 1):
        if not isinstance(item, dict):
            continue
        due_raw = str(item.get("due_date") or item.get("due") or "").strip()
        if not due_raw or is_tbd_date(due_raw):
            continue
        m = re.search(r"(\d{4}-\d{2}-\d{2})", due_raw)
        if m:
            d = parse_iso_date(m.group(1))
            if d:
                eid = str(item.get("id") or f"chk-{c_idx:02d}")
                add_all_day_event(
                    eid,
                    "due",
                    f"[{item.get('priority', 'P1')}] {item.get('task', '行前待办')}",
                    str(item.get("note") or ""),
                    d.strftime("%Y%m%d"),
                    (d + timedelta(days=1)).strftime("%Y%m%d"),
                )

    # 1b. Booking action_by deadlines (unifies offline ICS with calendar_sync milestones via shared offset-aware parser)
    home_zone = str(trip.get("home_zone") or "Asia/Shanghai").strip() or "Asia/Shanghai"
    booking_active_by_id: dict[str, bool] = {}
    for b_idx, bk in enumerate(trip.get("bookings") or [], 1):
        if not isinstance(bk, dict):
            continue
        is_active = not is_cancelled_status(bk.get("status"))
        for bk_key in (bk.get("id"), bk.get("booking_id")):
            k = str(bk_key or "").strip()
            if k:
                booking_active_by_id[k] = is_active
        if not is_active:
            continue
        raw_ab = str(bk.get("action_by") or bk.get("deadline") or "").strip()
        if not raw_ab or is_tbd_date(raw_ab):
            continue
        bid = str(bk.get("id") or bk.get("booking_id") or f"bk-{b_idx:02d}")
        bname = _safe_ics_label(bk.get("name"), "Booking" if is_en else "预订")
        summary = f"Booking Cutoff: {bname}" if is_en else f"抢票/办理截止：{bname}"
        desc = " | ".join(filter(None, (raw_ab, str(bk.get("requirement") or ""), str(bk.get("action") or ""))))
        parsed_ab = parse_booking_deadline(
            raw_ab,
            zone=bk.get("zone") or bk.get("tz"),
            fallback_zone=home_zone,
        )
        if parsed_ab["kind"] == "timed":
            ab_dt = parsed_ab["local_dt"]
            ab_tz = parsed_ab["tz_name"]
            ab_end = shift_datetime_utc(ab_dt, timedelta(minutes=30)) if ab_dt.tzinfo is not None else ab_dt + timedelta(minutes=30)
            add_timed_event(bid, "booking-action", summary, desc, ab_dt, ab_tz, ab_end, ab_tz)
        elif parsed_ab["kind"] == "all_day":
            ab_date = parsed_ab["date"]
            add_all_day_event(
                bid,
                "booking-action",
                summary,
                desc,
                ab_date.strftime("%Y%m%d"),
                (ab_date + timedelta(days=1)).strftime("%Y%m%d"),
            )

    # 2. Structured flights[] with concrete dep_local / arr_local (skip cancelled/canceled or TBD)
    seen_flight_dep_keys: set[tuple[str, ...]] = set()
    seen_flight_cancel_keys: set[tuple[str, str]] = set()
    emitted_flights: list[dict[str, Any]] = []
    for f_idx, flt in enumerate(trip.get("flights") or [], 1):
        if not isinstance(flt, dict):
            continue
        if is_cancelled_status(flt.get("status")):
            continue
        fid = str(flt.get("flight_id") or f"flt-{f_idx:02d}")
        flight_no_norm = re.sub(r"[^A-Z0-9]", "", str(flt.get("flight_no") or "").upper())
        dep_iata = str(flt.get("dep_iata") or "").strip().upper()
        arr_iata = str(flt.get("arr_iata") or "").strip().upper()
        ev = evaluate_flight(flt)
        dep_res, arr_res = ev["dep"], ev["arr"]
        if dep_res and dep_res.ok and arr_res and arr_res.ok and dep_res.local_dt and arr_res.local_dt:
            if dep_res.utc_dt is None or arr_res.utc_dt is None or arr_res.utc_dt > dep_res.utc_dt:
                dep_key = (
                    dep_res.utc_dt.strftime("%Y%m%dT%H%MZ")
                    if dep_res.utc_dt is not None
                    else dep_res.local_dt.strftime("%Y%m%dT%H%M")
                )
                dedup_keys: list[tuple[str, ...]] = [("id", fid, dep_key)]
                if flight_no_norm:
                    dedup_keys.append(("fno", flight_no_norm, dep_key))
                if dep_iata and arr_iata:
                    dedup_keys.append(("route", flight_no_norm, dep_iata, arr_iata, dep_key))
                if not any(k in seen_flight_dep_keys for k in dedup_keys):
                    seen_flight_dep_keys.update(dedup_keys)
                    emitted_flights.append({
                        "fid": fid,
                        "flight_no_norm": flight_no_norm,
                        "dep_utc": dep_res.utc_dt,
                        "dep_local": dep_res.local_dt,
                    })
                    safe_fid_lbl = safe_public_entity_token(trip_prefix, fid, fallback="flight", prefix="flt")
                    flight_code = _safe_ics_label(" ".join(filter(None, (flt.get("carrier"), flt.get("flight_no")))).strip(), safe_fid_lbl)
                    route_lbl = "→".join(filter(None, (flt.get("dep_iata"), flt.get("arr_iata"))))
                    summary = (f"Flight {flight_code}" if is_en else f"航班 {flight_code}") + (f" ({route_lbl})" if route_lbl else "")
                    desc = " | ".join(
                        filter(
                            None,
                            (
                                (f"Dep terminal: {flt['dep_terminal']}" if is_en else f"出发航站楼：{flt['dep_terminal']}") if flt.get("dep_terminal") else "",
                                (f"Arr terminal: {flt['arr_terminal']}" if is_en else f"到达航站楼：{flt['arr_terminal']}") if flt.get("arr_terminal") else "",
                                str(flt.get("baggage_summary") or ""),
                                str(flt.get("status") or ""),
                            ),
                        )
                    )
                    add_timed_event(
                        fid,
                        "flight",
                        summary,
                        desc,
                        dep_res.local_dt,
                        dep_res.tz_name,
                        arr_res.local_dt,
                        arr_res.tz_name,
                    )
        fcu_raw = str(flt.get("free_cancel_until") or "").strip()
        if fcu_raw:
            safe_fid_lbl = safe_public_entity_token(trip_prefix, fid, fallback="flight", prefix="flt")
            fcu_code = _safe_ics_label(flt.get("flight_no"), safe_fid_lbl)
            cancel_owner = flight_no_norm or fid
            fcu_d = parse_iso_date(fcu_raw)
            if fcu_d:
                ckey = (cancel_owner, fcu_d.strftime("%Y%m%d"))
                if ckey not in seen_flight_cancel_keys:
                    seen_flight_cancel_keys.add(ckey)
                    add_all_day_event(
                        fid,
                        "cancel-deadline",
                        f"Free cancel cutoff: {fcu_code}" if is_en else f"免费取消截止：{fcu_code}",
                        str(flt.get("refundable_rule") or ""),
                        fcu_d.strftime("%Y%m%d"),
                        (fcu_d + timedelta(days=1)).strftime("%Y%m%d"),
                    )
            elif (not is_tbd_date(fcu_raw)) or re.match(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}", fcu_raw):
                fcu_dt: datetime | None = None
                fcu_tz = ""
                fcu_end: datetime | None = None
                fcu_res = parse_local_datetime(fcu_raw, flt.get("dep_tz"), iata=flt.get("dep_iata"))
                if fcu_res.ok and fcu_res.local_dt:
                    fcu_dt = fcu_res.local_dt
                    fcu_tz = fcu_res.tz_name
                    if fcu_res.utc_dt is not None and fcu_dt.tzinfo is not None:
                        fcu_end = (fcu_res.utc_dt + timedelta(minutes=30)).astimezone(fcu_dt.tzinfo)
                    else:
                        fcu_end = fcu_dt + timedelta(minutes=30)
                else:
                    try:
                        parsed_iso = datetime.fromisoformat(fcu_raw.replace("Z", "+00:00"))
                    except ValueError:
                        parsed_iso = None
                    if parsed_iso is not None and parsed_iso.tzinfo is not None:
                        fcu_dt = parsed_iso.astimezone(timezone.utc)
                        fcu_tz = ""
                        fcu_end = fcu_dt + timedelta(minutes=30)
                if fcu_dt is not None and fcu_end is not None:
                    ckey = (cancel_owner, fcu_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ") if fcu_dt.tzinfo else fcu_dt.strftime("%Y%m%dT%H%M"))
                    if ckey not in seen_flight_cancel_keys:
                        seen_flight_cancel_keys.add(ckey)
                        add_timed_event(
                            fid,
                            "cancel-deadline",
                            f"Free cancel cutoff: {fcu_code}" if is_en else f"免费取消截止：{fcu_code}",
                            str(flt.get("refundable_rule") or ""),
                            fcu_dt,
                            fcu_tz,
                            fcu_end,
                            fcu_tz,
                        )

    def _is_dup_flight_departure_stop(stop: dict[str, Any], st_res: Any) -> bool:
        if not emitted_flights:
            return False
        stop_fid = str(stop.get("flight_id") or "").strip()
        hay = re.sub(
            r"[^A-Z0-9]",
            "",
            " ".join(str(stop.get(k) or "") for k in ("name", "local", "deadline", "action", "status")).upper(),
        )
        for ef in emitted_flights:
            same_flight = (stop_fid and stop_fid == ef["fid"]) or (ef["flight_no_norm"] and ef["flight_no_norm"] in hay)
            if not same_flight:
                continue
            if st_res.utc_dt is not None and ef["dep_utc"] is not None:
                if abs((st_res.utc_dt - ef["dep_utc"]).total_seconds()) <= 600:
                    return True
            elif st_res.local_dt is not None and ef["dep_local"] is not None:
                if st_res.local_dt.strftime("%Y%m%dT%H%M") == ef["dep_local"].strftime("%Y%m%dT%H%M"):
                    return True
        return False

    # 3. On-trip hard deadlines & booked stops (skip TBD days completely; support cross-midnight & TZID)
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        d = parse_iso_date(day.get("date"))
        if not d:
            continue
        day_id = str(day.get("day_id") or f"d{d_idx}")
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict):
                continue
            status_s = str(stop.get("status") or "")
            if is_cancelled_status(status_s):
                continue
            bk_refs = stop_booking_refs(stop)
            # Require positive resolution against an active (non-canceled) booking in trip.bookings[]
            has_booking_ref = any(booking_active_by_id.get(ref) is True for ref in bk_refs)
            if not (
                stop.get("deadline")
                or has_booking_ref
                or "已订" in status_s
                or "预约" in status_s
                or re.search(r"\b(booked|reserved|confirmed)\b", status_s, re.I)
            ):
                continue
            start_raw = str(stop.get("start") or "").strip()
            if not start_raw:
                continue
            tz_val = stop.get("zone") or day.get("zone")
            tz_obj, _ = resolve_tz_info(tz_val, iata=stop.get("iata"))
            win = resolve_stop_window(stop, day)
            st_res = win["start"]
            if not st_res or not st_res.ok or st_res.local_dt is None:
                continue
            if _is_dup_flight_departure_stop(stop, st_res):
                continue

            en_res = win["end"]
            if en_res and en_res.ok and en_res.local_dt is not None:
                valid_order = (
                    (en_res.utc_dt > st_res.utc_dt)
                    if (en_res.utc_dt is not None and st_res.utc_dt is not None)
                    else (en_res.local_dt > st_res.local_dt)
                )
                end_dt = en_res.local_dt if valid_order else None
                end_tz_name = en_res.tz_name if valid_order else st_res.tz_name
            else:
                end_dt = None
                end_tz_name = st_res.tz_name

            if end_dt is None:
                if st_res.utc_dt is not None and tz_obj is not None:
                    end_dt = (st_res.utc_dt + timedelta(minutes=45)).astimezone(tz_obj)
                else:
                    end_dt = st_res.local_dt + timedelta(minutes=45)

            sid = str(stop.get("stop_id") or f"{day_id}-s{s_idx:02d}")
            add_timed_event(
                sid,
                "stop",
                f"{day.get('city', '')} · {stop.get('name', '')}",
                " | ".join(filter(None, (stop.get("deadline"), stop.get("status"), stop.get("action")))),
                st_res.local_dt,
                st_res.tz_name,
                end_dt,
                end_tz_name,
            )

    lines.append("END:VCALENDAR")
    target.parent.mkdir(parents=True, exist_ok=True)
    ics_text = "\r\n".join(fold_ics_line(ln) for ln in lines) + "\r\n"
    atomic_write_bytes(target, ics_text.encode("utf-8"))
    return target


_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _kml_text(value: Any, *, max_len: int = 180) -> str:
    cleaned = _boundary_sanitize_public_text(str(value or ""), allow_nav_query=False).strip()
    cleaned = _XML_CTRL_RE.sub("", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _valid_coords(obj: Any, *, trip_crs: str = "wgs84") -> tuple[float, float] | None:
    """Return unified WGS-84 ``(lat, lon)`` for stops, meals, stays, and hotels (KML 2.2 requires WGS-84)."""
    if not isinstance(obj, dict):
        return None
    lat, lon = obj.get("lat"), obj.get("lon")
    if isinstance(lat, bool) or isinstance(lon, bool):
        return None
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    lat_f, lon_f = float(lat), float(lon)
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None
    # normalize_trip() already converts stops to WGS-84 and stores original values in raw_lat/raw_lon.
    # For meals/stays/hotels (or un-normalized stops), convert from declared coord_system -> WGS-84 here!
    already_wgs84 = (
        isinstance(obj.get("raw_lat"), (int, float))
        and not isinstance(obj.get("raw_lat"), bool)
        and isinstance(obj.get("raw_lon"), (int, float))
        and not isinstance(obj.get("raw_lon"), bool)
    )
    if already_wgs84:
        return lat_f, lon_f
    crs = str(obj.get("coord_system") or trip_crs or "wgs84").strip().lower()
    w_lat, w_lon = normalize_to_wgs84(lat_f, lon_f, crs)
    return round(w_lat, 7), round(w_lon, 7)


def export_kml(trip: dict[str, Any], out_path: Path | str) -> Path:
    """Export compact UTF-8 KML 2.2 offline pin pack (~10 KB, zero external deps) for Organic Maps / Google My Maps.

    Organized into Folders: ``Day 1 ...``, ``Day 2 ...``, ``餐饮备选``, and ``住宿与交通``.
    Contains ONLY public coordinates, names, and brief sanitized notes (zero private URLs/PNRs/e-tickets).
    """
    target = Path(out_path)
    trip_crs = str(trip.get("coord_system") or "wgs84").strip().lower()
    palette = trip.get("_palette") or {}
    day_colors = palette.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C"]

    def hex_to_kml_abgr(hex_color: str, alpha: str = "ff") -> str:
        c = str(hex_color or "").lstrip("#")
        if len(c) != 6:
            return f"{alpha}3048c0"
        return f"{alpha}{c[4:6]}{c[2:4]}{c[0:2]}".lower()

    doc_title = _kml_text(trip.get("title") or "Travel Route", max_len=120) or "Travel Route"
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "  <Document>",
        f"    <name>{escape(doc_title)}</name>",
    ]
    for i, color in enumerate(day_colors, 1):
        abgr = hex_to_kml_abgr(color)
        parts.append(
            f'    <Style id="day-{i}"><LineStyle><color>{abgr}</color><width>3.5</width></LineStyle>'
            f'<IconStyle><color>{abgr}</color><scale>1.0</scale></IconStyle></Style>'
        )
    parts.append(
        f'    <Style id="meal"><IconStyle><color>{hex_to_kml_abgr("#E06D43")}</color><scale>0.95</scale></IconStyle></Style>'
    )
    parts.append(
        f'    <Style id="stay-transit"><IconStyle><color>{hex_to_kml_abgr("#2A5A78")}</color><scale>1.05</scale></IconStyle></Style>'
    )

    meal_pins: list[tuple[str, str, float, float]] = []
    seen_meal_keys: set[tuple[float, float, str]] = set()

    # 1. Per-day folders (stops + mainline route LineString)
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        style_id = f"day-{((d_idx - 1) % len(day_colors)) + 1}"
        day_city = _kml_text(day.get("city") or "", max_len=40)
        folder_name = f"Day {d_idx} · {format_day_date(day, d_idx, short=True)}" + (f" {day_city}" if day_city else "")
        parts.append("    <Folder>")
        parts.append(f"      <name>{escape(folder_name)}</name>")
        main_coords: list[str] = []
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict):
                continue
            coords = _valid_coords(stop, trip_crs=trip_crs)
            if coords is None:
                continue
            lat_f, lon_f = coords
            opt_stop = is_optional_stop(stop)
            tag = ("[Optional] " if is_en_lang(trip) else "[备选] ") if opt_stop else ""
            stop_name = _kml_text(stop.get("name") or "", max_len=80)
            stop_local = _kml_text(stop.get("local") or "", max_len=80)
            time_span = "–".join(str(stop[k]).strip() for k in ("start", "end") if str(stop.get(k) or "").strip())
            desc = " | ".join(
                p for p in (
                    stop_local if (stop_local and stop_local != stop_name) else "",
                    time_span,
                    _kml_text(stop.get("status") or "", max_len=48),
                    _kml_text(stop.get("action") or stop.get("highlight") or "", max_len=140),
                ) if p
            )
            parts.append("      <Placemark>")
            parts.append(f"        <name>{escape(f'{s_idx:02d}. {tag}{stop_name}')}</name>")
            if desc:
                parts.append(f"        <description>{escape(desc)}</description>")
            parts.append(f"        <styleUrl>#{style_id}</styleUrl>")
            parts.append(f"        <Point><coordinates>{lon_f:.6f},{lat_f:.6f},0</coordinates></Point>")
            parts.append("      </Placemark>")
            if not opt_stop:
                main_coords.append(f"{lon_f:.6f},{lat_f:.6f},0")
        if len(main_coords) >= 2:
            parts.append("      <Placemark>")
            parts.append(f"        <name>{escape(folder_name + ' 路线示意')}</name>")
            parts.append(f"        <styleUrl>#{style_id}</styleUrl>")
            parts.append(f"        <LineString><tessellate>1</tessellate><coordinates>{' '.join(main_coords)}</coordinates></LineString>")
            parts.append("      </Placemark>")
        parts.append("    </Folder>")

        # Collect meal picks with public coordinates for the 餐饮备选 folder
        for meal in day.get("meals") or []:
            if not isinstance(meal, dict):
                continue
            meal_lbl = _kml_text(meal.get("meal") or meal.get("area") or "餐饮", max_len=24)
            for pk in meal.get("picks") or []:
                if not isinstance(pk, dict):
                    continue
                coords = _valid_coords(pk, trip_crs=trip_crs)
                if coords is None:
                    continue
                lat_f, lon_f = coords
                pname = _kml_text(pk.get("name") or "", max_len=80)
                if not pname:
                    continue
                dedup_k = (round(lat_f, 5), round(lon_f, 5), pname.lower())
                if dedup_k in seen_meal_keys:
                    continue
                seen_meal_keys.add(dedup_k)
                plocal = _kml_text(pk.get("local") or "", max_len=80)
                pdesc = " | ".join(
                    p for p in (
                        plocal if (plocal and plocal != pname) else "",
                        _kml_text(pk.get("specialty") or "", max_len=60),
                        _kml_text(pk.get("price") or pk.get("price_note") or "", max_len=40),
                        _kml_text(pk.get("hours") or "", max_len=40),
                        _kml_text(pk.get("note") or pk.get("tip") or "", max_len=100),
                    ) if p
                )
                meal_pins.append((f"D{d_idx} {meal_lbl} · {pname}", pdesc, lat_f, lon_f))

    # 2. 餐饮备选 folder
    if meal_pins:
        parts.append("    <Folder>")
        parts.append("      <name>餐饮备选</name>")
        for m_name, m_desc, lat_f, lon_f in meal_pins:
            parts.append("      <Placemark>")
            parts.append(f"        <name>{escape(m_name)}</name>")
            if m_desc:
                parts.append(f"        <description>{escape(m_desc)}</description>")
            parts.append("        <styleUrl>#meal</styleUrl>")
            parts.append(f"        <Point><coordinates>{lon_f:.6f},{lat_f:.6f},0</coordinates></Point>")
            parts.append("      </Placemark>")
        parts.append("    </Folder>")

    # 3. 住宿与交通 folder (stays/hotels + flight airports)
    stay_transit_pins: list[tuple[str, str, float, float]] = []
    seen_st_keys: set[tuple[str, float, float]] = set()
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict)]
    lodgings = stays if stays else [h for h in (trip.get("hotels") or []) if isinstance(h, dict)]
    for st in lodgings:
        coords = _valid_coords(st, trip_crs=trip_crs)
        if coords is None:
            continue
        lat_f, lon_f = coords
        sname = _kml_text(st.get("name") or "", max_len=80)
        if not sname:
            continue
        sk = (f"stay:{sname.lower()}", round(lat_f, 5), round(lon_f, 5))
        if sk in seen_st_keys:
            continue
        seen_st_keys.add(sk)
        slocal = _kml_text(st.get("local") or "", max_len=80)
        nights_raw = st.get("nights")
        nights_txt = "/".join(str(x) for x in nights_raw if x) if isinstance(nights_raw, list) else str(nights_raw or "")
        sdesc = " | ".join(
            p for p in (
                slocal if (slocal and slocal != sname) else "",
                _kml_text(nights_txt, max_len=40),
                _kml_text(st.get("location") or st.get("area") or "", max_len=80),
                _kml_text(st.get("access") or "", max_len=80),
                _kml_text(st.get("note") or st.get("reason") or "", max_len=120),
            ) if p
        )
        stay_transit_pins.append((f"[住宿] {sname}", sdesc, lat_f, lon_f))

    airport_notes: dict[str, list[str]] = {}
    airport_terminals: dict[str, str] = {}
    for flt in trip.get("flights") or []:
        if not isinstance(flt, dict):
            continue
        dep = str(flt.get("dep_iata") or "").strip().upper()
        arr = str(flt.get("arr_iata") or "").strip().upper()
        fno = _kml_text(" ".join(filter(None, (flt.get("carrier"), flt.get("flight_no")))), max_len=36)
        route_s = f"{dep}→{arr}" if dep and arr else ""
        for code, term_k, role in ((dep, "dep_terminal", "出发"), (arr, "arr_terminal", "到达")):
            if not code:
                continue
            term = _kml_text(flt.get(term_k) or "", max_len=16)
            if term and code not in airport_terminals:
                airport_terminals[code] = term
            bit = " ".join(x for x in (role, fno, route_s, term) if x)
            if bit:
                airport_notes.setdefault(code, [])
                if bit not in airport_notes[code]:
                    airport_notes[code].append(bit)
    for code, notes in airport_notes.items():
        ac = airport_coords(code)
        if ac is None:
            continue
        lat_f, lon_f = float(ac[0]), float(ac[1])
        term = airport_terminals.get(code, "")
        label = f"[机场] {code}" + (f" {term}" if term else "")
        stay_transit_pins.append((label, " | ".join(notes)[:180], lat_f, lon_f))

    if stay_transit_pins:
        parts.append("    <Folder>")
        parts.append("      <name>住宿与交通</name>")
        for st_name, st_desc, lat_f, lon_f in stay_transit_pins:
            parts.append("      <Placemark>")
            parts.append(f"        <name>{escape(st_name)}</name>")
            if st_desc:
                parts.append(f"        <description>{escape(st_desc)}</description>")
            parts.append("        <styleUrl>#stay-transit</styleUrl>")
            parts.append(f"        <Point><coordinates>{lon_f:.6f},{lat_f:.6f},0</coordinates></Point>")
            parts.append("      </Placemark>")
        parts.append("    </Folder>")

    parts.extend(["  </Document>", "</kml>"])
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, "\n".join(parts) + "\n", newline="\n")
    return target


def export_extras_bundle(
    trip: dict[str, Any],
    out_dir: Path | str,
    *,
    slug: str = "trip",
    formats: tuple[str, ...] | list[str] | set[str] = ("ics", "kml", "xlsx"),
    ledger_summary: dict[str, Any] | None = None,
    include_detail_sheet: bool = False,
) -> dict[str, Path]:
    """Export requested on-demand bundle (.ics / .kml / .xlsx) into ``out_dir``."""
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    fmts = {str(f or "").strip().lower() for f in formats if str(f or "").strip()}
    safe_slug = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", str(slug or "trip")).strip("-") or "trip"
    produced: dict[str, Path] = {}
    if "ics" in fmts:
        produced["ics"] = export_ics(trip, dest / f"{safe_slug}-reminders.ics")
    if "kml" in fmts:
        produced["kml"] = export_kml(trip, dest / f"{safe_slug}-route.kml")
    if "xlsx" in fmts:
        produced["xlsx"] = export_xlsx(
            trip,
            dest / f"{safe_slug}-budget-checklist.xlsx",
            ledger_summary=ledger_summary,
            include_detail_sheet=include_detail_sheet,
        )
    return produced


_FORMULA_LEAD_CHARS = ("=", "+", "-", "@", "\t", "\r")


def _safe_xlsx_value(value: Any, *, sanitize: bool = True) -> Any:
    """Prevent spreadsheet formula injection and scrub public PNR/token leaks while preserving numbers."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    if sanitize:
        text = _boundary_sanitize_public_text(text)
    if text and (text[0] in _FORMULA_LEAD_CHARS or text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@"))):
        return "'" + text
    return text


_LEDGER_MINOR = {"JPY": 1, "KRW": 1, "TWD": 1, "VND": 1}


def _minor_to_major(amount_minor: Any, currency: str) -> Any:
    """Exact Decimal major units from integer minor units (no float drift in the workbook)."""
    from decimal import Decimal

    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        return None
    factor = _LEDGER_MINOR.get(str(currency or "").upper(), 100)
    if factor == 1:
        return amount_minor
    return Decimal(amount_minor) / Decimal(factor)


def export_xlsx(
    trip: dict[str, Any],
    target: Path,
    *,
    ledger_summary: dict[str, Any] | None = None,
    include_detail_sheet: bool = False,
) -> Path:
    """Export styled budget, pre-trip checklist, and stops workbook using openpyxl (formula-injection safe).

    When ``ledger_summary`` (from ``ledger.summarize_ledger``) is given, the ``预算明细`` sheet carries
    aggregated solo totals (实付 / 退款 / 净支出 + 已确认到店待付). The per-event ``个人实付明细`` sheet
    is omitted by default (``include_detail_sheet=False``) so public ``扩展导出/`` workbooks never leak
    private notes, timestamps, or event IDs; pass ``include_detail_sheet=True`` only for private exports.
    """
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="1E3246")
    header_font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=11)
    body_font = Font(name="Microsoft YaHei", size=10)

    # Sheet 1: Budget
    ws_b = wb.active
    ws_b.title = "预算明细"
    budget = trip.get("budget") if isinstance(trip.get("budget"), dict) else {}
    cur = str(budget.get("currency") or "CNY").strip()
    ws_b.append(["类别", _safe_xlsx_value(f"预估金额 ({cur})"), _safe_xlsx_value(f"实际金额 ({cur})"), "备注"])
    for cell in ws_b[1]:
        cell.fill, cell.font, cell.alignment = header_fill, header_font, Alignment(horizontal="center")
    authored_items = normalize_budget_items(budget)
    items = authored_items or [
        {"category": "往返大交通", "estimate": "", "note": ""},
        {"category": "当地交通", "estimate": "", "note": ""},
        {"category": "住宿", "estimate": "", "note": ""},
        {"category": "餐饮", "estimate": "", "note": ""},
        {"category": "门票与体验", "estimate": "", "note": ""},
        {"category": "机动预留", "estimate": "", "note": ""},
    ]
    numeric_est_count = 0
    non_numeric_est_count = 0
    for row in items:
        if not isinstance(row, dict):
            continue
        amt = row.get("amount")
        raw_est = row.get("estimate", "")
        if authored_items and isinstance(amt, (int, float)) and not isinstance(amt, bool):
            est: Any = amt
            numeric_est_count += 1
        elif authored_items and isinstance(raw_est, (int, float)) and not isinstance(raw_est, bool):
            est = raw_est
            numeric_est_count += 1
        else:
            est = _safe_xlsx_value(raw_est)
            if str(raw_est or "").strip():
                non_numeric_est_count += 1
        ws_b.append([_safe_xlsx_value(row.get("category", "")), est, "", _safe_xlsx_value(row.get("note", ""))])
    last_data = ws_b.max_row
    if authored_items and numeric_est_count > 0 and non_numeric_est_count == 0:
        total_est_cell: Any = f"=SUM(B2:B{last_data})"
    else:
        budget_range = str(budget.get("range") or "").strip()
        fallback_total = "See breakdown ranges" if is_en_lang(trip) else "见分项区间（非纯数字）"
        total_est_cell = _safe_xlsx_value(budget_range or fallback_total)
    ws_b.append(["合计", total_est_cell, f"=SUM(C2:C{last_data})", _safe_xlsx_value(budget.get("scope", ""))])
    for r in ws_b.iter_rows(min_row=2):
        for c in r:
            c.font = body_font
    ws_b[f"A{last_data + 1}"].font = Font(name="Microsoft YaHei", bold=True, size=10)
    ws_b.column_dimensions["A"].width = 18
    ws_b.column_dimensions["B"].width = 18
    ws_b.column_dimensions["C"].width = 18
    ws_b.column_dimensions["D"].width = 46

    if isinstance(ledger_summary, dict):
        _append_ledger_block(ws_b, trip, ledger_summary, header_fill, header_font, body_font)
    else:
        unpaid = _compute_confirmed_unpaid(trip, cur, None)
        if unpaid["known_count"] > 0 or unpaid["unknown_count"] > 0:
            _append_unpaid_only_block(ws_b, unpaid, header_fill, header_font, body_font)

    # Sheet 2: Checklist
    ws_c = wb.create_sheet("行前清单")
    ws_c.append(["截止节点", "优先级", "待办事项", "状态", "备注"])
    for cell in ws_c[1]:
        cell.fill, cell.font = header_fill, header_font
    for item in trip.get("checklist") or []:
        if isinstance(item, dict):
            ws_c.append([
                _safe_xlsx_value(item.get("due", "")),
                _safe_xlsx_value(item.get("priority", "P1")),
                _safe_xlsx_value(item.get("task", "")),
                "未完成",
                _safe_xlsx_value(item.get("note", "")),
            ])
    for col, w in (("A", 16), ("B", 10), ("C", 36), ("D", 10), ("E", 44)):
        ws_c.column_dimensions[col].width = w

    # Sheet 3: Schedule
    ws_s = wb.create_sheet("每日站点")
    ws_s.append(["日期", "城市", "序号", "时段", "站点", "状态/截止", "执行与交通"])
    for cell in ws_s[1]:
        cell.fill, cell.font = header_fill, header_font
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict):
                continue
            t_str = "–".join(str(stop[k]) for k in ("start", "end") if stop.get(k))
            ws_s.append([
                _safe_xlsx_value(format_day_date(day, d_idx, short=True)),
                _safe_xlsx_value(day.get("city", "")),
                s_idx,
                _safe_xlsx_value(t_str),
                _safe_xlsx_value(stop.get("name", "")),
                _safe_xlsx_value(" / ".join(filter(None, (stop.get("status"), stop.get("deadline"))))),
                _safe_xlsx_value(stop.get("action") or stop.get("highlight") or ""),
            ])
    for col, w in (("A", 12), ("B", 12), ("C", 6), ("D", 14), ("E", 24), ("F", 22), ("G", 54)):
        ws_s.column_dimensions[col].width = w

    if isinstance(ledger_summary, dict) and include_detail_sheet:
        _append_ledger_detail_sheet(wb, ledger_summary, header_fill, header_font, body_font)

    target.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    wb.save(buf)
    atomic_write_bytes(target, buf.getvalue())
    return target


_CONFIRMED_RE = re.compile(r"(?i)已订|已确认|已锁|已变更|\bbooked\b|\bconfirmed\b")
_PENDING_RE = re.compile(r"(?i)待订|未订|planned|quote|意向|候选")
_PAID_STATUS_RE = re.compile(r"(?i)已预付|已支付|已付款|已付全款|\bpaid\s+in\s+full\b|\bprepaid\b")
_PAY_AT_PROP_RE = re.compile(r"(?i)到店付|到店支付|前台(?:付|支付)|现付|待付|pay_at_property|pay\s+at\s+property|pay\s+(?:on|upon)\s+arrival")


def _compute_confirmed_unpaid(
    trip: dict[str, Any],
    base_currency: str,
    ledger_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    """Sum remaining unpaid amounts of confirmed pay-at-property stays/bookings; count unknown-amount ones separately."""
    from ledger import MINOR_UNITS, convert_minor, normalize_tax_fx_rules, parse_amount_minor

    base = str(base_currency or "CNY").strip().upper()
    if base not in MINOR_UNITS:
        base = "CNY"
    rules = normalize_tax_fx_rules(trip)
    fx_local = str(rules.get("local_currency") or "").upper()
    fx_base = str(rules.get("base_currency") or "").upper()
    fx_rate = str(rules.get("fx_rate") or "").strip()

    # Per-expense original-currency refund netting (by reverses_event_id) so refunded expenses
    # contribute ZERO base-currency credit regardless of refund FX rate differences.
    expenses_by_entity: dict[str, list[dict[str, Any]]] = {}
    refunded_orig_by_exp: dict[str, int] = {}
    orphan_refund_orig: dict[tuple[str, str], int] = {}
    orphan_refund_base: dict[tuple[str, str], int] = {}

    def _ev_orig_minor(ev: dict[str, Any], ev_cur: str) -> int:
        if ev.get("amount_minor") is not None:
            return abs(int(ev.get("amount_minor") or 0))
        if ev.get("signed_amount_minor") is not None:
            return abs(int(ev.get("signed_amount_minor") or 0))
        if ev_cur == base:
            if ev.get("base_amount_minor") is not None:
                return abs(int(ev.get("base_amount_minor") or 0))
            return abs(int(ev.get("signed_base_minor") or 0))
        return 0

    def _ev_base_minor(ev: dict[str, Any]) -> int:
        if ev.get("base_amount_minor") is not None:
            return abs(int(ev.get("base_amount_minor") or 0))
        return abs(int(ev.get("signed_base_minor") or 0))

    if isinstance(ledger_summary, dict):
        evs = [e for e in (ledger_summary.get("events") or []) if isinstance(e, dict)]
        ev_by_id = {str(e.get("event_id") or "").strip(): e for e in evs if e.get("event_id")}
        for ev in evs:
            kind = str(ev.get("kind") or "expense").strip().lower()
            ev_cur = str(ev.get("currency") or base).strip().upper()
            orig_amt = _ev_orig_minor(ev, ev_cur)
            base_amt = _ev_base_minor(ev)
            if kind == "refund":
                rev_id = str(ev.get("reverses_event_id") or "").strip()
                origin = ev_by_id.get(rev_id) if rev_id else None
                if origin is not None and str(origin.get("kind") or "expense").strip().lower() != "refund":
                    refunded_orig_by_exp[rev_id] = refunded_orig_by_exp.get(rev_id, 0) + orig_amt
                else:
                    eid = str(ev.get("linked_entity_id") or "").strip()
                    if eid:
                        orphan_refund_orig[(eid, ev_cur)] = orphan_refund_orig.get((eid, ev_cur), 0) + orig_amt
                        orphan_refund_base[(eid, ev_cur)] = orphan_refund_base.get((eid, ev_cur), 0) + base_amt
            else:
                eid = str(ev.get("linked_entity_id") or "").strip()
                if eid:
                    expenses_by_entity.setdefault(eid, []).append(ev)

    known_base_minor = 0
    known_count = 0
    unknown_count = 0

    for coll in ("stays", "bookings"):
        for item in trip.get(coll) or []:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status") or "").strip()
            pstate = str(item.get("payment_state") or "").strip().lower()
            note_hay = " ".join(str(item.get(k) or "") for k in ("status", "note", "action", "payment_note"))
            if is_cancelled_status(status) or pstate == "paid" or _PAID_STATUS_RE.search(status):
                continue
            is_confirmed = bool(_CONFIRMED_RE.search(status)) or (pstate == "pay_at_property" and not _PENDING_RE.search(status))
            if not is_confirmed:
                continue
            is_unpaid = pstate == "pay_at_property" or bool(_PAY_AT_PROP_RE.search(note_hay))
            if not is_unpaid:
                continue
            item_id = str(item.get("id") or "").strip()
            linked_expenses = expenses_by_entity.get(item_id, []) if item_id else []

            item_cur = str(item.get("currency") or item.get("payable_currency") or item.get("price_currency") or "").strip().upper()
            amt_minor: int | None = None
            for mk in ("payable_minor", "due_amount_minor", "amount_minor", "price_minor", "total_minor"):
                v = item.get(mk)
                if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                    amt_minor = v
                    break
            if amt_minor is None:
                for ak in ("payable_amount", "due_amount", "amount", "total_price", "price"):
                    v = item.get(ak)
                    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                        use_cur = item_cur or base
                        if use_cur in MINOR_UNITS:
                            try:
                                amt_minor = parse_amount_minor(str(v), use_cur)
                                item_cur = use_cur
                            except Exception:
                                amt_minor = None
                        break
            if amt_minor is None:
                # Unknown-total pay-at-property booking: a positive deposit cannot prove 0 balance.
                unknown_count += 1
                continue
            use_cur = item_cur or base

            # 1) Net each expense against its own refunds (reverses_event_id) in ORIGINAL currency FIRST.
            same_cur_paid = 0
            other_base_paid = 0
            for exp in linked_expenses:
                exp_cur = str(exp.get("currency") or base).strip().upper()
                exp_orig = _ev_orig_minor(exp, exp_cur)
                exp_id = str(exp.get("event_id") or "").strip()
                refunded_orig = refunded_orig_by_exp.get(exp_id, 0) if exp_id else 0
                rem_orig = max(0, exp_orig - refunded_orig)
                if rem_orig <= 0:
                    continue
                if exp_cur == use_cur:
                    same_cur_paid += rem_orig
                elif exp_cur == base:
                    other_base_paid += rem_orig
                else:
                    ev_fx = str(exp.get("fx_to_base") or "").strip()
                    converted: int | None = None
                    if ev_fx and exp_cur in MINOR_UNITS:
                        try:
                            converted = convert_minor(rem_orig, exp_cur, ev_fx, base)
                        except Exception:
                            converted = None
                    if converted is None:
                        exp_base = _ev_base_minor(exp)
                        if exp_orig > 0 and exp_base > 0:
                            converted = (exp_base * rem_orig + exp_orig // 2) // exp_orig
                        elif exp_cur == fx_local and base == fx_base and fx_rate:
                            converted = convert_minor(rem_orig, exp_cur, fx_rate, base)
                        else:
                            converted = 0
                    other_base_paid += max(0, converted)

            if item_id:
                same_cur_paid = max(0, same_cur_paid - orphan_refund_orig.get((item_id, use_cur), 0))
                orphan_other_base = sum(
                    v for (e_k, c_k), v in orphan_refund_base.items() if e_k == item_id and c_k != use_cur
                )
                other_base_paid = max(0, other_base_paid - orphan_other_base)

            remaining_orig = amt_minor - same_cur_paid
            if remaining_orig <= 0:
                continue

            # 2) Convert remaining original-currency balance to base currency.
            rem_base_minor: int | None = None
            if use_cur == base:
                rem_base_minor = remaining_orig
            elif use_cur == fx_local and base == fx_base and fx_rate:
                rem_base_minor = convert_minor(remaining_orig, use_cur, fx_rate, base)
            if rem_base_minor is None:
                unknown_count += 1
                continue

            # 3) Deduct unrefunded payments made in other currencies (converted strictly from unrefunded original balance).
            final_rem_base = rem_base_minor - other_base_paid
            if final_rem_base <= 0:
                continue
            known_base_minor += final_rem_base
            known_count += 1

    return {
        "base_currency": base,
        "known_base_minor": known_base_minor,
        "known_count": known_count,
        "unknown_count": unknown_count,
    }


def _append_unpaid_rows(ws, unpaid: dict[str, Any], body_font) -> None:
    base = unpaid["base_currency"]
    kc, uc = unpaid["known_count"], unpaid["unknown_count"]
    if kc > 0 and uc == 0:
        ws.append(["已确认到店待付", _minor_to_major(unpaid["known_base_minor"], base), "", f"已确认到店付/待付（{kc} 项），未计入实付"])
        ws[f"A{ws.max_row}"].font = body_font
    elif kc > 0 and uc > 0:
        ws.append(["已确认到店待付", _minor_to_major(unpaid["known_base_minor"], base), "", f"已知金额合计（{kc} 项）；另有 {uc} 项未标明金额见下行"])
        ws[f"A{ws.max_row}"].font = body_font
        ws.append(["未知金额的已确认待付项", uc, "", "项数（金额待核实，未按 0 计入上行）"])
        ws[f"A{ws.max_row}"].font = body_font
    elif uc > 0:
        ws.append(["已确认到店待付", "待核实", "", f"共 {uc} 项已确认到店付未标明金额（未按 0 计入）"])
        ws[f"A{ws.max_row}"].font = body_font
        ws.append(["未知金额的已确认待付项", uc, "", "项数（金额待核实）"])
        ws[f"A{ws.max_row}"].font = body_font
    else:
        ws.append(["已确认到店待付", 0, "", "当前无已确认到店待付项"])
        ws[f"A{ws.max_row}"].font = body_font


def _append_unpaid_only_block(ws, unpaid: dict[str, Any], header_fill, header_font, body_font) -> None:
    base = unpaid["base_currency"]
    ws.append([])
    ws.append([_safe_xlsx_value(f"已确认待付概览（{base}）"), "金额 / 项数", "", "说明"])
    for cell in ws[ws.max_row]:
        cell.fill, cell.font = header_fill, header_font
    _append_unpaid_rows(ws, unpaid, body_font)


def _append_ledger_block(ws, trip: dict[str, Any], summary: dict[str, Any], header_fill, header_font, body_font) -> None:
    """Real solo spend block under the budget table: aggregated numeric totals only, formulas only on totals."""
    from openpyxl.styles import Font

    base = str(summary.get("base_currency") or "CNY").upper()
    unpaid = _compute_confirmed_unpaid(trip, base, summary)
    ws.append([])
    ws.append([_safe_xlsx_value(f"个人实付（{base}）"), "金额", "", "说明"])
    for cell in ws[ws.max_row]:
        cell.fill, cell.font = header_fill, header_font
    for label, key, note in (
        ("实付", "spent_base_minor", "全部支出折算本币"),
        ("退款", "refunded_base_minor", "已到账退款折算本币"),
        ("净支出", "net_base_minor", "实付 − 退款"),
    ):
        ws.append([label, _minor_to_major(summary.get(key), base), "", note])
        ws[f"A{ws.max_row}"].font = Font(name="Microsoft YaHei", bold=(key == "net_base_minor"), size=10)
    _append_unpaid_rows(ws, unpaid, body_font)
    budget = summary.get("budget_range") if isinstance(summary.get("budget_range"), dict) else {}
    if budget.get("raw"):
        ws.append(["预算区间", _safe_xlsx_value(budget.get("raw")), "", _safe_xlsx_value(budget.get("currency") or "")])
    cats = summary.get("by_category") if isinstance(summary.get("by_category"), dict) else {}
    if cats:
        ws.append([])
        ws.append(["分类", _safe_xlsx_value(f"实付 ({base})"), _safe_xlsx_value(f"退款 ({base})"), _safe_xlsx_value(f"净支出 ({base})")])
        for cell in ws[ws.max_row]:
            cell.fill, cell.font = header_fill, header_font
        first = ws.max_row + 1
        for cat, bucket in cats.items():
            if not isinstance(bucket, dict):
                continue
            ws.append([
                _safe_xlsx_value(cat),
                _minor_to_major(bucket.get("spent_base_minor"), base),
                _minor_to_major(bucket.get("refunded_base_minor"), base),
                _minor_to_major(bucket.get("net_base_minor"), base),
            ])
        last = ws.max_row
        if last >= first:
            ws.append(["分类合计", f"=SUM(B{first}:B{last})", f"=SUM(C{first}:C{last})", f"=SUM(D{first}:D{last})"])
            ws[f"A{ws.max_row}"].font = Font(name="Microsoft YaHei", bold=True, size=10)


def _append_ledger_detail_sheet(wb, summary: dict[str, Any], header_fill, header_font, body_font) -> None:
    events = [e for e in (summary.get("events") or []) if isinstance(e, dict)]
    base = str(summary.get("base_currency") or "CNY").upper()
    ws = wb.create_sheet("个人实付明细")
    ws.append(["时间", "类型", "分类", "原币金额", "币种", "汇率（1 当地 = X 本币）", _safe_xlsx_value(f"本币金额 ({base})"), "备注", "来源", "event_id"])
    for cell in ws[1]:
        cell.fill, cell.font = header_fill, header_font
    for ev in events:
        cur = str(ev.get("currency") or base)
        is_refund = ev.get("kind") == "refund"
        amt = _minor_to_major(ev.get("amount_minor"), cur)
        signed = _minor_to_major(ev.get("signed_base_minor"), base)
        ws.append([
            _safe_xlsx_value(ev.get("ts", "")),
            "退款" if is_refund else "支出",
            _safe_xlsx_value(ev.get("category", "")),
            (-amt if (is_refund and amt is not None) else amt),
            _safe_xlsx_value(cur),
            _safe_xlsx_value(str(ev.get("fx_to_base") or "1")),
            signed,
            _safe_xlsx_value(ev.get("note", "")),
            _safe_xlsx_value(ev.get("source", "")),
            _safe_xlsx_value(ev.get("event_id", "")),
        ])
    last = ws.max_row
    if last >= 2:
        ws.append(["净支出合计", "", "", "", "", "", f"=SUM(G2:G{last})", "", "", ""])
    for r in ws.iter_rows(min_row=2):
        for c in r:
            c.font = body_font
    for col, w in (("A", 20), ("B", 8), ("C", 10), ("D", 14), ("E", 8), ("F", 20), ("G", 16), ("H", 36), ("I", 14), ("J", 38)):
        ws.column_dimensions[col].width = w
