"""Canonical stop policy, cancellation status, and language helpers.

Single source of truth consumed by validator, route_advice, gate, handbook_day,
maps, atlas, atlas_data, xhs_poster, shopping_poster, extras_export, and calendar_sync
so stop optionality, hard-lock flags, cancellation semantics, and language detection
never drift across modules.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

OPTIONAL_STATUS_RE = re.compile(
    r"^(?:非必去|备选|可选|选做|虚线|optional|bonus|stretch)(?:$|[ （(：:/／，、·\-])",
    re.IGNORECASE,
)
OPTIONAL_TAG_RE = re.compile(
    r"^(?:optional|non[-_ ]?essential|bonus|stretch|skip[-_ ]?ok|非必去|可选|备选|选做)$",
    re.IGNORECASE,
)
OPTIONAL_TIERS = frozenset({"optional", "bonus", "stretch", "p3", "p4", "非必去", "可选", "备选"})

CANCELLED_STATUS_RE = re.compile(
    r"(?i)(?:^\s*(?:cancelled|canceled|取消|已取消|已退订|退订)\s*$|"
    r"\b(?:cancelled|canceled)\b|"
    r"(?<!免费)(?<!不可)(?<!非免费)(?<!可)(?:已取消|已退订|取消预订|取消入住))"
)


def is_en_lang(trip_or_lang: Any) -> bool:
    """Return True when a trip dict or language code requests English UI (`en`, `en-US`, etc.)."""
    raw = trip_or_lang.get("lang") if isinstance(trip_or_lang, dict) else trip_or_lang
    return str(raw or "").strip().lower().startswith("en")


def is_cancelled_status(status: Any) -> bool:
    """Return True for cancelled/canceled booking/flight/stay statuses without matching '免费取消'."""
    text = str(status or "").strip()
    return bool(text and CANCELLED_STATUS_RE.search(text))


def is_optional_stop(stop: Any) -> bool:
    """Canonical optional-stop check respecting explicit `optional: false` over softer fields."""
    if not isinstance(stop, dict):
        return False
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
    if tier in OPTIONAL_TIERS:
        return True
    for tag in stop.get("tags") or []:
        if OPTIONAL_TAG_RE.match(str(tag or "").strip()):
            return True
    status = str(stop.get("status") or "").strip()
    if status and OPTIONAL_STATUS_RE.match(status):
        return True
    return False


def optional_reason(stop: Any) -> str:
    """Return human-readable optional reason if authored on the stop, else empty string."""
    if not isinstance(stop, dict):
        return ""
    if stop.get("optional") is False:
        return ""
    raw_opt = stop.get("optional")
    if isinstance(raw_opt, str) and raw_opt.strip():
        return raw_opt.strip()
    note = stop.get("optional_note")
    if isinstance(note, str) and note.strip():
        return note.strip()
    return ""


_GENERATED_TRP_HEX_RE = re.compile(r"^(?:trp_[0-9a-f]{8,12}|t-[0-9a-f]{10})$")
_SAFE_INTERNAL_ID_RE = re.compile(
    r"^(?:"
    r"trp_[a-z0-9][a-z0-9_-]{3,27}|"
    r"t-[0-9a-f]{10}|"
    r"d\d{1,3}(?:-(?:s|m|l|b)\d{1,3}(?:__s\d{1,3})?)?|"
    r"(?:bk|flt|stay|chk|leg|stop|meal|shop|opt|day|trip|ent)[-_](?:[a-z][a-z0-9_-]{0,20}|\d{1,4})"
    r")$"
)
_LONG_DIGITS_RE = re.compile(r"\d{5,}")
_AIRLINE_TICKET_RE = re.compile(r"\b\d{3}-\d{8,12}\b")
_SAFE_TRIP_ASCII_ID_RE = re.compile(_SAFE_INTERNAL_ID_RE.pattern, re.ASCII)
_GENERATED_TRP_HEX_ASCII_RE = re.compile(_GENERATED_TRP_HEX_RE.pattern, re.ASCII)
_LONG_DIGITS_ASCII_RE = re.compile(_LONG_DIGITS_RE.pattern, re.ASCII)
_AIRLINE_TICKET_ASCII_RE = re.compile(_AIRLINE_TICKET_RE.pattern, re.ASCII)
_SENSITIVE_ID_RE = re.compile(
    r"(?i)(?:pnr|passport|etkt|eticket|locator|voucher|secret|token|auth|passwd|"
    r"ticket|tkt|conf(?:irm)?|order|resv|booking[-_]?(?:ref|code|no|id)|"
    r"(?:^|[-_])(?:ord|ref|code|num|no)(?:$|[-_\d]))"
)


def safe_public_entity_token(
    trip_id: str,
    raw_id: Any,
    *,
    fallback: str = "item",
    prefix: str = "ent",
) -> str:
    """Return a clean, public-safe entity UID token without leaking PNRs, ticket/order numbers, or external IDs.

    Only narrowly allowlisted lowercase generated/internal ID shapes pass through verbatim; all externally supplied,
    uppercase/mixed-case, overly long, numeric ticket-like (`123-4567890123`, `1234567890123`), or sensitive-keyword
    IDs are mapped deterministically to opaque `f"{prefix}-<sha256[:12]>"` tokens.
    """
    s = str(raw_id or "").strip()
    if not s:
        return fallback
    allow_long_hex = bool(_GENERATED_TRP_HEX_RE.fullmatch(s))
    if (
        len(s) <= 32
        and _SAFE_INTERNAL_ID_RE.fullmatch(s)
        and (allow_long_hex or not _LONG_DIGITS_RE.search(s))
        and not _AIRLINE_TICKET_RE.search(s)
        and not _SENSITIVE_ID_RE.search(s)
    ):
        return s
    digest = hashlib.sha256(f"{str(trip_id or '').strip()}:{s}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


_OPAQUE_TRIP_TOKEN_RE = re.compile(r"^trip-(?=[0-9a-f]*[a-f])[0-9a-f]{8}(?:[0-9a-f]{4})?$")


def safe_public_trip_token(raw_trip_id: Any, *, fallback_seed: str = "") -> str:
    """Return a single-pass canonical public-safe trip token (never double-tokenized).

    Uses strict ASCII character classes so JS `safePublicTripToken()` stays bit-exact across
    non-ASCII digits/letters while keeping `safe_public_entity_token()` backward-compatible.
    """
    tid = str(raw_trip_id or "").strip()
    if tid:
        if _OPAQUE_TRIP_TOKEN_RE.fullmatch(tid):
            return tid
        allow_long_hex = bool(_GENERATED_TRP_HEX_ASCII_RE.fullmatch(tid))
        if (
            len(tid) <= 32
            and _SAFE_TRIP_ASCII_ID_RE.fullmatch(tid)
            and (allow_long_hex or not _LONG_DIGITS_ASCII_RE.search(tid))
            and not _AIRLINE_TICKET_ASCII_RE.search(tid)
            and not _SENSITIVE_ID_RE.search(tid)
        ):
            return tid
        digest = hashlib.sha256(f"{tid}:{tid}".encode("utf-8")).hexdigest()[:12]
        return f"trip-{digest}"
    return "trip-" + hashlib.sha256(str(fallback_seed or "trip|").encode("utf-8")).hexdigest()[:8]


def stop_booking_refs(stop: Any) -> list[str]:
    """Return deduplicated non-empty booking references from both `booking_ids[]` and singular `booking_id`."""
    if not isinstance(stop, dict):
        return []
    out: list[str] = []
    b_ids = stop.get("booking_ids")
    if isinstance(b_ids, list):
        for item in b_ids:
            val = str(item or "").strip()
            if val and val not in out:
                out.append(val)
    single = str(stop.get("booking_id") or "").strip()
    if single and single not in out:
        out.append(single)
    return out


def stop_hard_lock_reasons(stop: Any) -> list[str]:
    """Return intrinsic hard-lock reasons declared directly on a stop."""
    if not isinstance(stop, dict):
        return []
    reasons: list[str] = []
    if stop_booking_refs(stop):
        reasons.append("booking_ids")
    if any(str(stop.get(k) or "").strip() for k in ("deadline", "deadline_iso", "arrive_by_hard", "latest_arrive")):
        reasons.append("deadline")
    hard_end = stop.get("hard_end")
    if hard_end is True or (isinstance(hard_end, str) and hard_end.strip()):
        reasons.append("hard_end")
    min_dwell = stop.get("min_dwell_min")
    if type(min_dwell) is int and min_dwell > 0:
        reasons.append("min_dwell_min")
    if stop.get("locked") is True or stop.get("fixed_order") is True:
        reasons.append("explicit_locked")
    return reasons


def evaluate_stop_policy(stop: Any) -> dict[str, Any]:
    """Return unified StopPolicy view for UI, validator, gate, and route_advice."""
    opt = is_optional_stop(stop)
    locks = stop_hard_lock_reasons(stop)
    return {
        "is_optional": opt,
        "can_auto_drop": opt and not locks,
        "can_manual_skip": opt,
        "requires_skip_warning": bool(opt and locks),
        "lock_reasons": locks,
        "optional_reason": optional_reason(stop),
    }


def normalize_budget_items(budget: Any) -> list[dict[str, Any]]:
    """Normalize both `budget.items[]` (`category`/`estimate`/`note`) and `budget.breakdown[]` (`item`/`estimate`/`note`)."""
    if not isinstance(budget, dict):
        return []
    raw = budget.get("items")
    if not (isinstance(raw, list) and raw):
        raw = budget.get("breakdown")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        cat = str(row.get("category") or row.get("item") or row.get("label") or row.get("name") or "").strip()
        est = row.get("estimate")
        if est in (None, "") and row.get("amount") is not None:
            est = row.get("amount")
        out.append({
            "category": cat,
            "amount": row.get("amount"),
            "estimate": "" if est is None else est,
            "note": str(row.get("note") or "").strip(),
        })
    return out
