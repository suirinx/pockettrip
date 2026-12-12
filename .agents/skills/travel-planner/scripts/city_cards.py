"""Personal solo city intelligence cards archive (library/city_cards/<city_slug>.json).

Extracts sanitized reusable solo backpacker cards (stays, selected/top meals, key POIs)
with zero PNRs, ticket numbers, or raw voucher details, archives them idempotently under
``library/.archive.lock``, and flags cards needing re-verification when stale (>90 days)
or past ``valid_until``.

v5.0 evidence model (per card, never inferred from the trip plan):

* ``planned_date`` -- the day the place was PLANNED (never used for freshness);
* ``verified_at``  -- explicit research/verification date from trip data;
* ``last_visited`` -- ONLY from a per-entity phone check-in carrying ``visited_at``
  (``visit_basis == "checkin"``).  A trip-level ``visited_date`` or a plan date never
  creates a visit date; legacy boolean check-ins mark ``visit_state`` without a date.
* ``status``       -- ``visited`` > ``verified`` > ``planned``.

Existing archive files are read with ``read_json_strict_or_missing``: a corrupt or
unknown-version file aborts the whole run BEFORE anything is written and stays untouched.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from boundary import (
    assert_library_path,
    library_write_lock,
    resolve_library_root,
    sanitize_public_text as _boundary_sanitize_public_text,
    sanitize_public_url,
)
from geo_nav import _clean_city_name
from io_primitives import CorruptStateError, atomic_write_json, read_json_strict_or_missing
from ledger import format_minor
from time_calc import parse_iso_date, parse_timezone
from trip_identity import resolve_trip_identity

CITY_CARDS_SCHEMA = "solo-city-cards/v1"
DEFAULT_STALE_DAYS = 90
CARD_STATUSES = ("planned", "verified", "visited")

_CITY_SLUG_MAP: dict[str, str] = {
    "东京": "tokyo", "tokyo": "tokyo",
    "大阪": "osaka", "osaka": "osaka",
    "京都": "kyoto", "kyoto": "kyoto",
    "奈良": "nara", "nara": "nara",
    "神户": "kobe", "kobe": "kobe",
    "横滨": "yokohama", "yokohama": "yokohama",
    "名古屋": "nagoya", "nagoya": "nagoya",
    "福冈": "fukuoka", "fukuoka": "fukuoka",
    "札幌": "sapporo", "sapporo": "sapporo",
    "北海道": "hokkaido", "hokkaido": "hokkaido",
    "冲绳": "okinawa", "okinawa": "okinawa", "那霸": "naha",
    "首尔": "seoul", "seoul": "seoul",
    "釜山": "busan", "busan": "busan",
    "济州": "jeju", "jeju": "jeju",
    "台北": "taipei", "taipei": "taipei",
    "高雄": "kaohsiung", "kaohsiung": "kaohsiung",
    "香港": "hong-kong", "hong kong": "hong-kong", "hongkong": "hong-kong",
    "澳门": "macau", "macau": "macau", "macao": "macau",
    "新加坡": "singapore", "singapore": "singapore",
    "曼谷": "bangkok", "bangkok": "bangkok",
    "清迈": "chiang-mai", "chiang mai": "chiang-mai",
    "普吉": "phuket", "phuket": "phuket",
    "吉隆坡": "kuala-lumpur", "kuala lumpur": "kuala-lumpur",
    "河内": "hanoi", "hanoi": "hanoi",
    "胡志明": "ho-chi-minh", "ho chi minh": "ho-chi-minh",
    "上海": "shanghai", "shanghai": "shanghai",
    "北京": "beijing", "beijing": "beijing",
    "深圳": "shenzhen", "shenzhen": "shenzhen",
    "广州": "guangzhou", "guangzhou": "guangzhou",
    "成都": "chengdu", "chengdu": "chengdu",
    "重庆": "chongqing", "chongqing": "chongqing",
    "杭州": "hangzhou", "hangzhou": "hangzhou",
    "西安": "xian", "xi'an": "xian", "xian": "xian",
    "巴黎": "paris", "paris": "paris",
    "伦敦": "london", "london": "london",
    "罗马": "rome", "rome": "rome",
    "米兰": "milan", "milan": "milan",
    "巴塞罗那": "barcelona", "barcelona": "barcelona",
    "阿姆斯特丹": "amsterdam", "amsterdam": "amsterdam",
    "纽约": "new-york", "new york": "new-york",
    "悉尼": "sydney", "sydney": "sydney",
    "墨尔本": "melbourne", "melbourne": "melbourne",
}

_CATEGORY_ALIASES: dict[str, str] = {
    "stay": "stay", "stays": "stay", "hotel": "stay", "hostel": "stay", "lodging": "stay", "住宿": "stay", "青旅": "stay",
    "meal": "meal", "meals": "meal", "food": "meal", "dining": "meal", "restaurant": "meal", "餐饮": "meal", "美食": "meal",
    "poi": "poi", "stop": "poi", "stops": "poi", "sight": "poi", "attraction": "poi", "景点": "poi", "地标": "poi",
}

# Strip labeled PNR, booking/confirmation/reservation references, e-ticket numbers, passport numbers
_LABELED_SECRET_RE = re.compile(
    r"(?i)(?:PNR|Record\s*Locator|Confirmation(?:\s*(?:No\.?|Number|Code|Ref(?:erence)?))?|"
    r"Booking\s*(?:Ref(?:erence)?|Code|No\.?|ID)|Reservation\s*(?:Ref(?:erence)?|Code|No\.?)|"
    r"E-?ticket(?:\s*(?:No\.?|Number))?|Ticket\s*(?:No\.?|Number)|Passport(?:\s*(?:No\.?|Number))?|"
    r"预订号|确认号|订单号|票号|机票号|电子客票号|护照号|证件号)"
    r"\s*[:：#]?\s*[A-Za-z0-9][A-Za-z0-9\-/]{3,24}"
)
_ETICKET_13_RE = re.compile(r"\b\d{3}[-\s]?\d{10}\b")
_SENSITIVE_SLUG_WORDS = ("passport", "ticket", "confirmation", "booking", "pnr")


def sanitize_public_text(value: Any, *, max_len: int = 320) -> str:
    """Remove PNRs, booking/order/confirmation codes, 13-digit e-tickets, passport/ID numbers, and private URLs."""
    text = str(value or "").strip()
    if not text:
        return ""
    text = _boundary_sanitize_public_text(text, allow_nav_query=False)
    text = _LABELED_SECRET_RE.sub("", text)
    text = _ETICKET_13_RE.sub("", text)
    # Remove empty parentheses left after redaction
    text = re.sub(r"\(\s*[:：,，;\-]*\s*\)", "", text)
    text = re.sub(r"（\s*[:：,，;\-]*\s*）", "", text)
    text = re.sub(r"\[\s*[:：,，;\-]*\s*\]", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ·,;，；-:")
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def city_slug(city: str) -> str:
    """Convert a city display name into a safe, deterministic filename slug."""
    cleaned = _clean_city_name(city)
    if not cleaned:
        return "unknown"
    low = cleaned.lower()
    if low in _CITY_SLUG_MAP:
        return _CITY_SLUG_MAP[low]
    for k, v in _CITY_SLUG_MAP.items():
        if k and (low.startswith(k) or k in low):
            return v
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", low).strip("-")
    for bad in _SENSITIVE_SLUG_WORDS:
        slug = slug.replace(bad, "")
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    if not slug:
        slug = "city-" + hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:8]
    return slug[:60]


def _resolve_city_name(item_city: Any, day_city: Any, trip_dest: Any) -> str:
    for raw in (item_city, day_city, trip_dest):
        c = _clean_city_name(str(raw or ""))
        if c:
            return c
    return "未知城市"


def _resolve_trip_id(trip: dict[str, Any]) -> str:
    return resolve_trip_identity(trip).trip_id


def public_source_url(value: Any) -> str:
    """Public http(s) source link sanitized via ``boundary.sanitize_public_url``.

    Strips query string, fragment, userinfo, AND drops/reduces booking/manage/order-code
    URLs (e.g. ``/orders/987654321``, ``/booking/ORD-998877``) so private booking tokens
    or order numbers never enter ``library/``.
    """
    return sanitize_public_url(value, allow_nav_query=False)


def _clean_source_field(url_candidate: Any, text_candidate: Any, default_label: str) -> str:
    """Sanitize a URL or descriptive source field without echoing dropped private URLs."""
    return _clean_source_candidates((url_candidate, text_candidate), default_label)


def _clean_source_candidates(candidates: tuple[Any, ...], default_label: str) -> str:
    """Sanitize URL/text source candidates in priority order; never echo rejected private URLs."""
    for cand in candidates:
        raw = str(cand or "").strip()
        if not raw:
            continue
        low = raw.lower()
        if low.startswith("http://") or low.startswith("https://"):
            cleaned = public_source_url(raw)
            if cleaned:
                return cleaned
            # URL was rejected (private/booking/order-code path): NEVER echo raw URL via text fallback!
            continue
        txt = sanitize_public_text(raw, max_len=120)
        if txt:
            return txt
    return default_label


def _make_place_key(category: str, city: str, explicit_key: Any, local: str, name: str) -> str:
    raw = str(explicit_key or "").strip()
    if raw:
        return sanitize_public_text(raw, max_len=120)
    cslug = city_slug(city)
    anchor = sanitize_public_text(local or name, max_len=80).lower()
    norm = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", anchor).strip("-")
    if not norm:
        norm = hashlib.sha256(f"{category}|{city}|{name}".encode("utf-8")).hexdigest()[:10]
    return f"{category}:{cslug}:{norm[:48]}"


def _extract_coords(item: dict[str, Any], trip_crs: str) -> tuple[float | None, float | None, str]:
    crs = str(item.get("coord_system") or trip_crs or "wgs84").strip().lower()
    # Prefer raw_lat/raw_lon when normalize_trip converted gcj02 -> wgs84 so coord_system stays truthful
    raw_lat, raw_lon = item.get("raw_lat"), item.get("raw_lon")
    if (
        isinstance(raw_lat, (int, float)) and not isinstance(raw_lat, bool)
        and isinstance(raw_lon, (int, float)) and not isinstance(raw_lon, bool)
    ):
        return round(float(raw_lat), 7), round(float(raw_lon), 7), crs
    lat, lon = item.get("lat"), item.get("lon")
    if (
        isinstance(lat, (int, float)) and not isinstance(lat, bool)
        and isinstance(lon, (int, float)) and not isinstance(lon, bool)
    ):
        return round(float(lat), 7), round(float(lon), 7), crs
    return None, None, crs


def _trip_default_verified_at(trip: dict[str, Any]) -> str:
    candidates: list[date] = []
    for raw in (trip.get("verified_at"), trip.get("checked")):
        d = parse_iso_date(raw)
        if d:
            candidates.append(d)
    for src in trip.get("sources") or []:
        if isinstance(src, dict):
            d = parse_iso_date(src.get("checked") or src.get("verified_at"))
            if d:
                candidates.append(d)
    for bk in trip.get("bookings") or []:
        if isinstance(bk, dict):
            d = parse_iso_date(bk.get("checked") or bk.get("verified_at"))
            if d:
                candidates.append(d)
    return max(candidates).isoformat() if candidates else ""


def _trip_latest_day_date(trip: dict[str, Any]) -> str:
    dates: list[date] = []
    for day in trip.get("days") or []:
        if isinstance(day, dict):
            d = parse_iso_date(day.get("date"))
            if d:
                dates.append(d)
    return max(dates).isoformat() if dates else ""


def _ledger_paid_by_entity(ledger_summary: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(ledger_summary, dict):
        return {}
    base = str(ledger_summary.get("base_currency") or "CNY").upper()
    totals: dict[str, int] = {}
    for ev in ledger_summary.get("events") or []:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("linked_entity_id") or "").strip()
        if not eid:
            continue
        signed = ev.get("signed_base_minor")
        if not isinstance(signed, int):
            amt = int(ev.get("base_amount_minor") or 0)
            signed = -amt if ev.get("kind") == "refund" else amt
        totals[eid] = totals.get(eid, 0) + signed
    return {k: f"实付 {format_minor(v, base)}" for k, v in totals.items() if v > 0}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload)


def _strip_empty_iso(value: Any) -> str:
    d = parse_iso_date(value)
    return d.isoformat() if d else ""


_REGION_TZ_FALLBACKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("japan", "日本", "东京", "大阪", "京都", "北海道", "札幌", "冲绳", "福冈", "名古屋", "横滨", "tokyo", "osaka", "kyoto"), "Asia/Tokyo"),
    (("korea", "韩国", "首尔", "釜山", "济州", "seoul", "busan"), "Asia/Seoul"),
    (("taiwan", "台湾", "台北", "高雄", "taipei"), "Asia/Taipei"),
    (("hong kong", "香港", "澳门", "hongkong"), "Asia/Hong_Kong"),
    (("singapore", "新加坡"), "Asia/Singapore"),
    (("thailand", "泰国", "曼谷", "清迈", "bangkok"), "Asia/Bangkok"),
    (("china", "中国", "上海", "北京", "深圳", "广州", "成都", "重庆", "杭州", "西安"), "Asia/Shanghai"),
)


def _resolve_local_tz(trip: dict[str, Any], day: dict[str, Any] | None = None, stop: dict[str, Any] | None = None):
    for raw in (
        (stop or {}).get("tz"),
        (stop or {}).get("zone"),
        (day or {}).get("tz"),
        (day or {}).get("timezone"),
        (day or {}).get("zone"),
        trip.get("tz"),
        trip.get("timezone"),
    ):
        if raw:
            tz = parse_timezone(raw, allow_iata=True)
            if tz is not None:
                return tz
    hay = " ".join(
        str(x or "")
        for x in (
            (stop or {}).get("city"),
            (day or {}).get("city"),
            trip.get("region"),
            trip.get("destination"),
            trip.get("title"),
        )
    ).lower()
    for keys, iana in _REGION_TZ_FALLBACKS:
        if any(k in hay for k in keys):
            tz = parse_timezone(iana, allow_iata=False)
            if tz is not None:
                return tz
    return None


def _iso_date_of_instant(value: Any, *, local_tz=None) -> str:
    """Local calendar date of an ISO-8601 instant, converted to ``local_tz`` when provided.

    Example: ``2027-04-09T23:00:00Z`` with ``Asia/Tokyo`` -> ``2027-04-10`` (not UTC date).
    """
    text = str(value or "").strip()
    if len(text) < 10:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            if local_tz is not None:
                return dt.astimezone(local_tz).date().isoformat()
            return dt.date().isoformat()
    except ValueError:
        pass
    d = parse_iso_date(text[:10])
    return d.isoformat() if d else ""


def _norm_visit_evidence(visit_evidence: Any) -> dict[tuple[str, str], dict[str, str]]:
    """``{(day_id, stop_id): {"state": "visited"|"skipped", "visited_at": iso}}`` (strict shape)."""
    out: dict[tuple[str, str], dict[str, str]] = {}
    if not visit_evidence:
        return out
    if not isinstance(visit_evidence, dict):
        raise ValueError("visit_evidence 必须是 {(day_id, stop_id): {...}} 字典。")
    for key, rec in visit_evidence.items():
        if not (isinstance(key, tuple) and len(key) == 2):
            raise ValueError("visit_evidence 键必须是 (day_id, stop_id) 二元组。")
        if not isinstance(rec, dict):
            raise ValueError("visit_evidence 值必须是对象。")
        state = str(rec.get("state") or "").strip()
        if state not in ("visited", "skipped"):
            raise ValueError(f"打卡状态只允许 visited/skipped（当前：{state!r}）。")
        out[(str(key[0]), str(key[1]))] = {
            "state": state,
            "visited_at": str(rec.get("visited_at") or "").strip() if state == "visited" else "",
        }
    return out


def _card_status(verified_at: str, visit: dict[str, str] | None, *, local_tz=None) -> tuple[str, str, str, str]:
    """Return (status, last_visited, visit_basis, visit_state) from per-entity evidence only."""
    if visit and visit.get("state") == "visited":
        last = _iso_date_of_instant(visit.get("visited_at"), local_tz=local_tz)
        return "visited", last, "checkin", "visited"
    state = (visit or {}).get("state", "")
    return ("verified" if verified_at else "planned"), "", "", state


def extract_city_cards(
    trip: dict[str, Any],
    *,
    visited_date: str = "",
    ledger_summary: dict[str, Any] | None = None,
    visit_evidence: dict[tuple[str, str], dict[str, Any]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
) -> list[dict[str, Any]]:
    """Extract reusable sanitized solo cards (stays, selected/top meals, key POIs) from a trip.

    ``visited_date`` is accepted for backward compatibility but is a TRIP-level confirmation
    only: it never stamps ``last_visited`` on individual cards (v5 per-entity evidence rule).
    ``visit_evidence`` (from a strict, trip-owned phone pack) is the only source of visits.
    ``meal_choices`` maps ``(day_id, meal_id) -> cand_id`` picked on the phone.
    """
    if not isinstance(trip, dict):
        raise ValueError("trip 必须是 JSON 对象。")
    del visited_date  # trip-level only; see docstring
    evidence = _norm_visit_evidence(visit_evidence)
    choices = {(str(k[0]), str(k[1])): str(v) for k, v in (meal_choices or {}).items()}
    trip_id = _resolve_trip_id(trip)
    trip_dest = str(trip.get("destination") or "").strip()
    trip_crs = str(trip.get("coord_system") or "wgs84").strip().lower()
    default_verified = _trip_default_verified_at(trip)
    paid_by_entity = _ledger_paid_by_entity(ledger_summary)

    # Index hotels[] by normalized name for enriching stays[] price/reason
    hotel_hints: list[dict[str, Any]] = [h for h in (trip.get("hotels") or []) if isinstance(h, dict)]

    cards: list[dict[str, Any]] = []
    seen_by_key: dict[str, dict[str, Any]] = {}

    def _add_card(card: dict[str, Any], visit: dict[str, str] | None = None, *, local_tz=None) -> None:
        pk = card["place_key"]
        if not card["name"]:
            return
        status, last_vis, basis, vstate = _card_status(card.get("verified_at") or "", visit, local_tz=local_tz)
        existing = seen_by_key.get(pk)
        if existing is not None:
            # R3 P1: deduplicating the same place across multiple days MUST merge/prefer visited evidence!
            if basis == "checkin":
                if existing.get("visit_basis") != "checkin":
                    existing["status"] = "visited"
                    existing["visit_basis"] = "checkin"
                    existing["visit_state"] = "visited"
                    existing["last_visited"] = last_vis
                elif last_vis and (not existing.get("last_visited") or last_vis > str(existing.get("last_visited"))):
                    existing["last_visited"] = last_vis
            elif existing.get("status") == "planned" and status == "verified":
                existing["status"] = "verified"
                if card.get("verified_at"):
                    existing["verified_at"] = card["verified_at"]
            elif not existing.get("visit_state") and vstate:
                existing["visit_state"] = vstate
            if existing.get("lat") is None and card.get("lat") is not None:
                existing["lat"] = card["lat"]
                existing["lon"] = card["lon"]
                existing["coord_system"] = card["coord_system"]
            if not existing.get("local") and card.get("local"):
                existing["local"] = card["local"]
            if not existing.get("price_note") and card.get("price_note"):
                existing["price_note"] = card["price_note"]
            return
        card["status"] = status
        card["last_visited"] = last_vis
        card["visit_basis"] = basis
        card["visit_state"] = vstate
        seen_by_key[pk] = card
        cards.append(card)

    # 1. Stays (hostel / capsule / budget hotel / airport sleep)
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict) and str(s.get("name") or "").strip()]
    if stays:
        for st in stays:
            name = sanitize_public_text(st.get("name"), max_len=140)
            local = sanitize_public_text(st.get("local"), max_len=140)
            city = _resolve_city_name(st.get("city"), None, trip_dest)
            sid = str(st.get("id") or "").strip()
            price_bits: list[str] = []
            for p_raw in (st.get("price_note"), st.get("price")):
                ps = sanitize_public_text(p_raw, max_len=100)
                if ps:
                    price_bits.append(ps)
            if not price_bits:
                for h in hotel_hints:
                    hname = str(h.get("name") or "")
                    if hname and (hname[:6] in name or name[:6] in hname) and h.get("price"):
                        price_bits.append(sanitize_public_text(h.get("price"), max_len=100))
                        break
            if not price_bits and st.get("status"):
                st_txt = sanitize_public_text(st.get("status"), max_len=100)
                if any(tok in st_txt for tok in ("¥", "￥", "CNY", "JPY", "USD", "EUR", "0 房费", "免费")):
                    price_bits.append(st_txt)
            if sid and sid in paid_by_entity:
                price_bits.append(paid_by_entity[sid])

            note_parts = [
                sanitize_public_text(st.get("property_type"), max_len=40),
                sanitize_public_text(st.get("location"), max_len=120),
                sanitize_public_text(st.get("access"), max_len=160),
                sanitize_public_text(st.get("note"), max_len=140),
            ]
            best_time = sanitize_public_text(
                " / ".join(filter(None, (st.get("check_in"), st.get("check_out")))),
                max_len=100,
            )
            nights = sorted(d.isoformat() for d in (parse_iso_date(x) for x in (st.get("nights") or [])) if d)
            lat, lon, crs = _extract_coords(st, trip_crs)
            _add_card({
                "place_key": _make_place_key("stay", city, st.get("place_key"), local, name),
                "city": city,
                "name": name,
                "local": local,
                "category": "stay",
                "lat": lat,
                "lon": lon,
                "coord_system": crs,
                "best_time": best_time,
                "price_note": " · ".join(dict.fromkeys(p for p in price_bits if p)),
                "note": " · ".join(dict.fromkeys(p for p in note_parts if p)),
                "source": _clean_source_field(st.get("url"), st.get("source"), "trip_stay"),
                "verified_at": _strip_empty_iso(st.get("verified_at") or st.get("checked")) or default_verified,
                "valid_until": _strip_empty_iso(st.get("valid_until")),
                "planned_date": nights[0] if nights else "",
                "trip_id": trip_id,
            })
    else:
        for h in hotel_hints:
            name = sanitize_public_text(h.get("name"), max_len=140)
            if not name:
                continue
            city = _resolve_city_name(h.get("city"), None, trip_dest)
            lat, lon, crs = _extract_coords(h, trip_crs)
            _add_card({
                "place_key": _make_place_key("stay", city, h.get("place_key"), "", name),
                "city": city,
                "name": name,
                "local": "",
                "category": "stay",
                "lat": lat,
                "lon": lon,
                "coord_system": crs,
                "best_time": sanitize_public_text(h.get("nights"), max_len=80),
                "price_note": sanitize_public_text(h.get("price"), max_len=100),
                "note": " · ".join(filter(None, (
                    sanitize_public_text(h.get("area"), max_len=80),
                    sanitize_public_text(h.get("reason"), max_len=200),
                ))),
                "source": _clean_source_candidates((h.get("url"), h.get("source")), "trip_hotel"),
                "verified_at": _strip_empty_iso(h.get("verified_at") or h.get("checked")) or default_verified,
                "valid_until": _strip_empty_iso(h.get("valid_until")),
                "planned_date": "",
                "trip_id": trip_id,
            })

    # 2. Days -> Selected/top meals & key POIs
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        day_id = str(day.get("day_id") or f"d{d_idx}")
        day_city = _resolve_city_name(day.get("city"), None, trip_dest)
        day_iso = _strip_empty_iso(day.get("date"))

        # Meals (deterministic #111 fallback IDs: meal_id = {day_id}-m{m_idx:02d}, cand_id = {meal_id}-c{p_idx:02d})
        m_idx = 0
        for meal in day.get("meals") or []:
            if not isinstance(meal, dict):
                continue
            picks = [p for p in (meal.get("picks") or []) if isinstance(p, dict) and str(p.get("name") or "").strip()]
            if not picks:
                continue
            m_idx += 1
            meal_id = str(meal.get("meal_id") or meal.get("id") or f"{day_id}-m{m_idx:02d}").strip()
            pick_cids = [
                str(p.get("cand_id") or p.get("id") or f"{meal_id}-c{p_i:02d}").strip()
                for p_i, p in enumerate(picks, 1)
            ]
            phone_cand = choices.get((day_id, meal_id), "")
            sel_cand = phone_cand or str(meal.get("selected_cand_id") or "").strip()
            if phone_cand:
                selected_picks = [(p, cid) for p, cid in zip(picks, pick_cids) if cid == phone_cand]
            else:
                selected_picks = [
                    (p, cid) for p, cid in zip(picks, pick_cids)
                    if p.get("selected") is True or (sel_cand and cid == sel_cand)
                ]
            chosen = selected_picks if selected_picks else list(zip(picks, pick_cids))[:2]
            meal_time = sanitize_public_text(meal.get("time"), max_len=40)
            meal_label = sanitize_public_text(meal.get("meal") or meal.get("area"), max_len=40)
            for pk, cid in chosen:
                name = sanitize_public_text(pk.get("name"), max_len=140)
                local = sanitize_public_text(pk.get("local"), max_len=140)
                city = _resolve_city_name(pk.get("city"), day_city, trip_dest)
                price_note = sanitize_public_text(pk.get("price") or pk.get("price_note"), max_len=80)
                if cid and cid in paid_by_entity:
                    price_note = " · ".join(filter(None, (price_note, paid_by_entity[cid])))
                note_parts = [
                    meal_label,
                    sanitize_public_text(pk.get("specialty"), max_len=120),
                    sanitize_public_text(pk.get("note") or pk.get("tip"), max_len=140),
                ]
                lat, lon, crs = _extract_coords(pk, trip_crs)
                _add_card({
                    "place_key": _make_place_key("meal", city, pk.get("place_key"), local, name),
                    "city": city,
                    "name": name,
                    "local": local,
                    "category": "meal",
                    "lat": lat,
                    "lon": lon,
                    "coord_system": crs,
                    "best_time": sanitize_public_text(pk.get("best_time") or meal_time, max_len=60),
                    "price_note": price_note,
                    "note": " · ".join(dict.fromkeys(p for p in note_parts if p)),
                    "source": _clean_source_candidates((pk.get("url"), pk.get("place_url"), pk.get("source")), "trip_meal"),
                    "verified_at": _strip_empty_iso(pk.get("verified_at") or pk.get("checked")) or default_verified,
                    "valid_until": _strip_empty_iso(pk.get("valid_until")),
                    "planned_date": day_iso,
                    "trip_id": trip_id,
                })

        # Key POIs (mandatory stops, plus optional stops explicitly visited/selected)
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict) or not str(stop.get("name") or "").strip():
                continue
            sid = str(stop.get("stop_id") or stop.get("id") or f"{day_id}-s{s_idx:02d}").strip()
            visit = evidence.get((day_id, sid)) if sid else None
            if stop.get("optional") and not (stop.get("selected") or (visit and visit["state"] == "visited")):
                continue
            name = sanitize_public_text(stop.get("name"), max_len=140)
            local = sanitize_public_text(stop.get("local"), max_len=140)
            city = _resolve_city_name(stop.get("city"), day_city, trip_dest)
            start_s = str(stop.get("start") or "").strip()
            end_s = str(stop.get("end") or "").strip()
            best_time = sanitize_public_text(
                stop.get("best_time") or (f"{start_s}–{end_s}" if start_s and end_s else start_s),
                max_len=60,
            )
            price_note = sanitize_public_text(stop.get("price_note") or stop.get("price") or stop.get("ticket"), max_len=80)
            if sid and sid in paid_by_entity:
                price_note = " · ".join(filter(None, (price_note, paid_by_entity[sid])))
            note_parts = [
                sanitize_public_text(stop.get("subtitle"), max_len=100),
                sanitize_public_text(stop.get("highlight") or stop.get("action"), max_len=180),
            ]
            lat, lon, crs = _extract_coords(stop, trip_crs)
            stop_tz = _resolve_local_tz(trip, day, stop)
            _add_card({
                "place_key": _make_place_key("poi", city, stop.get("place_key"), local, name),
                "city": city,
                "name": name,
                "local": local,
                "category": "poi",
                "lat": lat,
                "lon": lon,
                "coord_system": crs,
                "best_time": best_time,
                "price_note": price_note,
                "note": " · ".join(dict.fromkeys(p for p in note_parts if p)),
                "source": _clean_source_candidates((stop.get("place_url"), stop.get("url"), stop.get("source")), "trip_stop"),
                "verified_at": _strip_empty_iso(stop.get("verified_at") or stop.get("checked")) or default_verified,
                "valid_until": _strip_empty_iso(stop.get("valid_until")),
                "planned_date": day_iso,
                "trip_id": trip_id,
            }, visit, local_tz=stop_tz)

    return cards


def _merge_card(prior: dict[str, Any] | None, card: dict[str, Any]) -> dict[str, Any]:
    """Keep earlier per-entity check-in evidence when a later run has none (never downgrade
    a real visit), while letting legacy plan-date ``last_visited`` values be corrected."""
    if not prior or prior.get("visit_basis") != "checkin" or card.get("visit_basis") == "checkin":
        return card
    merged = dict(card)
    merged["status"] = "visited"
    merged["visit_basis"] = "checkin"
    merged["visit_state"] = "visited"
    merged["last_visited"] = str(prior.get("last_visited") or "")
    return merged


def _load_cards_doc(target: Path) -> dict[str, Any]:
    """Strict loader for ``city_cards/<slug>.json`` (P1-07: validates sub-table, every record, and unique keys)."""
    doc = read_json_strict_or_missing(target, default_factory=None, expect_type=dict)
    if doc is None:
        return {}
    schema = doc.get("schema")
    if schema not in (None, CITY_CARDS_SCHEMA):
        raise CorruptStateError(
            f"城市卡档案版本未知：{target.name}（schema={schema!r}，原文件已保留，已中止归档）",
            path=target,
            reason="unknown_schema",
        )
    raw_cards = doc.get("cards")
    if not isinstance(raw_cards, list):
        raise CorruptStateError(
            f"城市卡档案缺少 cards 数组或类型错误：{target.name}（原文件已保留，已中止归档）",
            path=target,
            reason="bad_structure",
        )
    seen_keys: set[tuple[str, str]] = set()
    for idx, c in enumerate(raw_cards):
        if not isinstance(c, dict):
            raise CorruptStateError(
                f"城市卡档案 cards[{idx}] 必须是对象：{target.name}（原文件已保留）",
                path=target,
                reason="bad_record",
            )
        tid = c.get("trip_id")
        pk = c.get("place_key")
        if not isinstance(tid, str) or not tid.strip() or not isinstance(pk, str) or not pk.strip():
            raise CorruptStateError(
                f"城市卡档案 cards[{idx}] 缺少 trip_id 或 place_key：{target.name}（原文件已保留）",
                path=target,
                reason="bad_key",
            )
        pair = (tid.strip(), pk.strip())
        if pair in seen_keys:
            raise CorruptStateError(
                f"城市卡档案存在重复主键 {pair}：{target.name}（原文件已保留）",
                path=target,
                reason="duplicate_key",
            )
        seen_keys.add(pair)
    return doc


def plan_city_cards(
    trip: dict[str, Any],
    *,
    root: Path,
    ledger_summary: dict[str, Any] | None = None,
    visit_evidence: dict[tuple[str, str], dict[str, Any]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
    allow_cache: bool = False,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Pure planning step: extract + read/validate EVERY existing city file, compute payloads.

    Never writes.  Raises ``CorruptStateError`` (file untouched) before any write can happen.
    Returns ``{"writes": [(Path, payload)], "files": [...], counts...}``.
    """
    cards = extract_city_cards(
        trip, ledger_summary=ledger_summary, visit_evidence=visit_evidence, meal_choices=meal_choices,
    )
    trip_id = _resolve_trip_id(trip)
    stamp = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    grouped: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        grouped.setdefault(city_slug(card["city"]), []).append(card)

    added = updated = unchanged = 0
    files: list[str] = []
    writes: list[tuple[Path, dict[str, Any]]] = []
    for slug, new_cards in sorted(grouped.items()):
        target = assert_library_path(root / "city_cards" / f"{slug}.json", library_root=root, allow_cache=allow_cache)
        existing_doc = _load_cards_doc(target)
        existing_cards = list(existing_doc.get("cards") or [])
        by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(c["trip_id"]).strip(), str(c["place_key"]).strip()): c for c in existing_cards
        }
        file_changed = not existing_doc
        for card in new_cards:
            key = (str(card["trip_id"]), str(card["place_key"]))
            prior = by_key.get(key)
            card = _merge_card(prior, card)
            if prior is None:
                by_key[key] = card
                added += 1
                file_changed = True
            elif json.dumps(prior, ensure_ascii=False, sort_keys=True) == json.dumps(card, ensure_ascii=False, sort_keys=True):
                unchanged += 1
            else:
                by_key[key] = card
                updated += 1
                file_changed = True
        sorted_cards = sorted(
            by_key.values(),
            key=lambda c: (
                str(c.get("category") or ""),
                str(c.get("city") or ""),
                str(c.get("name") or ""),
                str(c.get("trip_id") or ""),
                str(c.get("place_key") or ""),
            ),
        )
        if file_changed:
            writes.append((target, {
                "schema": CITY_CARDS_SCHEMA,
                "city": str(existing_doc.get("city") or new_cards[0]["city"]),
                "city_slug": slug,
                "updated_at": stamp,
                "cards": sorted_cards,
            }))
        files.append(str(target))
    return {
        "trip_id": trip_id,
        "cities": sorted(grouped.keys()),
        "files": files,
        "writes": writes,
        "total_extracted": len(cards),
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
    }


def archive_city_cards(
    trip: dict[str, Any],
    *,
    library_root: Path | str | None = None,
    visited_date: str = "",
    ledger_summary: dict[str, Any] | None = None,
    visit_evidence: dict[tuple[str, str], dict[str, Any]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
    allow_cache: bool = False,
    dry_run: bool = False,
    _already_locked: bool = False,
) -> dict[str, Any]:
    """Idempotently upsert extracted city cards into ``library/city_cards/<city_slug>.json``.

    Keyed by ``(trip_id, place_key)``. Safe under ``library/.archive.lock`` with atomic replace.
    All existing files are read and validated before the first write.  ``dry_run=True``
    returns the same counts/files and writes nothing (no lock, no directory creation).
    ``visited_date`` is trip-level only and never becomes a per-card visit date.
    """
    del visited_date
    root = resolve_library_root(library_root, allow_cache=allow_cache)
    if dry_run:
        plan = plan_city_cards(
            trip, root=root, ledger_summary=ledger_summary, visit_evidence=visit_evidence,
            meal_choices=meal_choices, allow_cache=allow_cache,
        )
    else:
        lock_ctx = nullcontext() if _already_locked else library_write_lock(root, allow_cache=allow_cache)
        with lock_ctx:
            plan = plan_city_cards(
                trip, root=root, ledger_summary=ledger_summary, visit_evidence=visit_evidence,
                meal_choices=meal_choices, allow_cache=allow_cache,
            )
            for target, payload in plan["writes"]:
                _atomic_write_json(target, payload)
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "trip_id": plan["trip_id"],
        "cities": plan["cities"],
        "files": plan["files"],
        "would_write": [str(t) for t, _ in plan["writes"]] if dry_run else [],
        "total_extracted": plan["total_extracted"],
        "added": plan["added"],
        "updated": plan["updated"],
        "unchanged": plan["unchanged"],
    }


def _evaluate_card_staleness(card: dict[str, Any], as_of_date: date, stale_days: int) -> tuple[bool, str, int | None]:
    reasons: list[str] = []
    valid_until_str = str(card.get("valid_until") or "").strip()
    valid_until_d = parse_iso_date(valid_until_str)
    if valid_until_d is not None and valid_until_d < as_of_date:
        reasons.append(f"已超过有效期 valid_until（{valid_until_d.isoformat()} < {as_of_date.isoformat()}）")

    ver_d = parse_iso_date(card.get("verified_at"))
    # Only a real check-in visit is freshness evidence; legacy cards without visit_basis stored
    # plan dates in last_visited, so they are ignored here.
    vis_d = parse_iso_date(card.get("last_visited")) if card.get("visit_basis") == "checkin" else None
    # Future dates (planned trips, typos) are never freshness evidence -> no negative age.
    ref_candidates = [d for d in (ver_d, vis_d) if d is not None and d <= as_of_date]
    age_days: int | None = None
    if not ref_candidates:
        reasons.append("缺少已发生的核实日期或实访日期，出行前需复核")
    else:
        latest_ref = max(ref_candidates)
        age_days = (as_of_date - latest_ref).days
        if age_days > stale_days:
            reasons.append(f"距上次核实/到访（{latest_ref.isoformat()}）已超过 {stale_days} 天（{age_days} 天）")

    return bool(reasons), "；".join(reasons), age_days


def query_city_cards(
    city: str,
    *,
    category: str | None = None,
    library_root: Path | str | None = None,
    as_of: date | str | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Query archived city cards and tag ``needs_reverify`` when stale (>stale_days) or past ``valid_until``."""
    root = resolve_library_root(library_root, allow_cache=allow_cache)
    if isinstance(as_of, date) and not isinstance(as_of, datetime):
        as_of_date = as_of
    elif isinstance(as_of, datetime):
        as_of_date = as_of.date()
    elif as_of not in (None, ""):
        parsed = parse_iso_date(as_of)
        if parsed is None:
            raise ValueError(f"无效的 as_of 日期（应为 YYYY-MM-DD）：{as_of!r}")
        as_of_date = parsed
    else:
        as_of_date = date.today()

    want_city_raw = str(city or "").strip()
    want_slug = city_slug(want_city_raw) if want_city_raw else ""
    want_low = want_city_raw.lower()
    want_cat = ""
    if category is not None and str(category).strip():
        raw_cat = str(category).strip().lower()
        want_cat = _CATEGORY_ALIASES.get(raw_cat, raw_cat)

    cards_dir = root / "city_cards"
    results: list[dict[str, Any]] = []
    if cards_dir.is_dir():
        for fpath in sorted(cards_dir.glob("*.json")):
            checked = assert_library_path(fpath, library_root=root, allow_cache=allow_cache)
            doc = _load_cards_doc(checked)
            if not doc:
                continue
            file_slug = str(doc.get("city_slug") or checked.stem).lower()
            file_city = str(doc.get("city") or "").lower()
            for raw_card in doc["cards"]:
                if not isinstance(raw_card, dict):
                    continue
                c_city = str(raw_card.get("city") or "")
                c_slug = city_slug(c_city)
                if want_city_raw:
                    matched = (
                        file_slug == want_slug
                        or c_slug == want_slug
                        or want_low in c_city.lower()
                        or want_low in file_city
                    )
                    if not matched:
                        continue
                if want_cat and str(raw_card.get("category") or "").lower() != want_cat:
                    continue
                needs_reverify, reason, age_days = _evaluate_card_staleness(raw_card, as_of_date, stale_days)
                enriched = dict(raw_card)
                enriched["needs_reverify"] = needs_reverify
                enriched["reverify_reason"] = reason
                enriched["age_days"] = age_days
                results.append(enriched)

    return {
        "ok": True,
        "city": want_city_raw,
        "city_slug": want_slug,
        "category": want_cat,
        "as_of": as_of_date.isoformat(),
        "stale_days": stale_days,
        "count": len(results),
        "stale_count": sum(1 for c in results if c["needs_reverify"]),
        "cards": results,
    }
