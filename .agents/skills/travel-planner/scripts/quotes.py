"""Solo extreme-backpacker quotes & comparison engine for Travel Workflow v3.5.

Core invariants:
- Flights and accommodations are evaluated SEPARATELY (mode="flight" vs mode="hotel");
  never force bundled flight+hotel totals.
- Flights default to carry-on only (checked_bag_needed=False) and always display an
  explicit baggage policy badge (仅随身小包 / 含手提登机箱 / 含托运 / 行李政策未知).
  Extra checked-bag fee is added ONLY when explicitly requested.
- Accommodations explicitly support hostel_dorm (青旅床位), capsule (胶囊),
  budget_hotel (平价宾馆), and airport_sleep (机场过夜), sorted primarily by lowest
  real cash total.
- Every cost component carries status in (included, confirmed_zero, extra, unknown).
  Included taxes/fees are NEVER double-counted, and any candidate with an unknown
  core fee component is NEVER awarded "最低总价" (cheapest).
- Returns up to Top-3 differentiated picks; never pads/fakes 3 when fewer exist.
- Zero self-hosted server: adapters declare explicit capability
  (live_quote | link_only | manual). link_only URLs NEVER pollute price_history.
- Volatile quotes, price_history, and frozen selections live in trips/<slug>/quotes.json
  (atomic write under .quotes.lock) and NEVER modify trip.json or invalidate plan_digest.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import importlib.util
from itertools import groupby
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from typing import Any, Iterator
from urllib.parse import quote, urlencode
import uuid
from zoneinfo import ZoneInfo

from io_primitives import (
    CorruptStateError,
    atomic_write_json as _io_atomic_write_json,
    file_write_lock,
    read_json_strict_or_missing,
)

QUOTES_FILENAME = "quotes.json"
QUOTES_LOCK_NAME = ".quotes.lock"
QUOTES_SCHEMA_VERSION = 1

FEE_STATUSES: tuple[str, ...] = ("included", "confirmed_zero", "extra", "unknown")
CAPABILITIES: tuple[str, ...] = ("live_quote", "link_only", "manual")
MODES: tuple[str, ...] = ("flight", "hotel")

BAGGAGE_BADGES: dict[str, str] = {
    "personal_item_only": "仅随身小包",
    "carry_on_included": "含手提登机箱",
    "checked_included": "含托运",
    "unknown": "行李政策未知",
}

_BAGGAGE_ALIASES: dict[str, str] = {
    "personal_item_only": "personal_item_only",
    "personal_item": "personal_item_only",
    "personal": "personal_item_only",
    "underseat": "personal_item_only",
    "仅随身小包": "personal_item_only",
    "随身小包": "personal_item_only",
    "carry_on_included": "carry_on_included",
    "carry_on": "carry_on_included",
    "cabin": "carry_on_included",
    "hand_baggage": "carry_on_included",
    "含手提登机箱": "carry_on_included",
    "手提登机箱": "carry_on_included",
    "checked_included": "checked_included",
    "checked": "checked_included",
    "checked_bag": "checked_included",
    "含托运": "checked_included",
    "含托运行李": "checked_included",
    "unknown": "unknown",
    "行李政策未知": "unknown",
    "未知": "unknown",
    "": "unknown",
}

PROPERTY_TYPE_BADGES: dict[str, str] = {
    "hostel_dorm": "青旅床位",
    "capsule": "胶囊",
    "budget_hotel": "平价宾馆",
    "airport_sleep": "机场过夜",
}

_PROPERTY_TYPE_ALIASES: dict[str, str] = {
    "hostel_dorm": "hostel_dorm",
    "hostel": "hostel_dorm",
    "dorm": "hostel_dorm",
    "青旅": "hostel_dorm",
    "青旅床位": "hostel_dorm",
    "capsule": "capsule",
    "capsule_hotel": "capsule",
    "pod": "capsule",
    "胶囊": "capsule",
    "胶囊旅馆": "capsule",
    "budget_hotel": "budget_hotel",
    "budget": "budget_hotel",
    "business_hotel": "budget_hotel",
    "hotel": "budget_hotel",
    "平价宾馆": "budget_hotel",
    "经济酒店": "budget_hotel",
    "商务酒店": "budget_hotel",
    "airport_sleep": "airport_sleep",
    "airport": "airport_sleep",
    "terminal_sleep": "airport_sleep",
    "机场过夜": "airport_sleep",
    "机场免费过夜": "airport_sleep",
}

_PROPERTY_TYPE_ORDER: dict[str, int] = {
    "airport_sleep": 0,
    "hostel_dorm": 1,
    "capsule": 2,
    "budget_hotel": 3,
}

FLIGHT_PICK_LABELS: dict[str, str] = {
    "cheapest": "最低总价",
    "fastest": "最省时",
    "best_timing": "时段最顺",
}

HOTEL_PICK_LABELS: dict[str, str] = {
    "cheapest": "最低总价",
    "best_transit": "交通最顺",
    "best_flex": "免费取消最灵活",
}

ADAPTER_REGISTRY: dict[str, dict[str, Any]] = {
    "manual": {
        "name": "Manual / Agent Structured Quote",
        "capability": "manual",
        "modes": ("flight", "hotel"),
        "region": "global",
        "requires_key": False,
    },
    "fli": {
        "name": "fli (Keyless Google Flights)",
        "capability": "live_quote",
        "modes": ("flight",),
        "region": "global",
        "requires_key": False,
    },
    "google_flights": {
        "name": "Google Flights",
        "capability": "link_only",
        "modes": ("flight",),
        "region": "global",
        "requires_key": False,
    },
    "skyscanner": {
        "name": "Skyscanner",
        "capability": "link_only",
        "modes": ("flight",),
        "region": "global",
        "requires_key": False,
    },
    "trip_com": {
        "name": "Trip.com / 携程",
        "capability": "link_only",
        "modes": ("flight", "hotel"),
        "region": "CN",
        "requires_key": False,
    },
    "fliggy": {
        "name": "飞猪 Fliggy",
        "capability": "link_only",
        "modes": ("flight", "hotel"),
        "region": "CN",
        "requires_key": False,
    },
    "hostelworld": {
        "name": "Hostelworld",
        "capability": "link_only",
        "modes": ("hotel",),
        "region": "global",
        "requires_key": False,
    },
    "booking": {
        "name": "Booking.com",
        "capability": "link_only",
        "modes": ("hotel",),
        "region": "global",
        "requires_key": False,
    },
    "agoda": {
        "name": "Agoda",
        "capability": "link_only",
        "modes": ("hotel",),
        "region": "global",
        "requires_key": False,
    },
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resolve_trip_dir(trip_dir: str | Path) -> Path:
    p = Path(trip_dir)
    if p.is_file() and p.name.lower() in ("trip.json", "行程.json", QUOTES_FILENAME):
        p = p.parent
    return p


def quotes_path(trip_dir: str | Path) -> Path:
    return _resolve_trip_dir(trip_dir) / QUOTES_FILENAME


def empty_quotes() -> dict[str, Any]:
    return {
        "schema_version": QUOTES_SCHEMA_VERSION,
        "updated_at": "",
        "flights": [],
        "hotels": [],
        "price_history": [],
        "selections": {"flight": None, "hotel": None},
        "adapters": {},
    }


@contextmanager
def _quotes_lock(trip_dir: str | Path, *, timeout: float = 10.0, stale_seconds: float = 60.0) -> Iterator[Path]:
    """Exclusive OS kernel lock on trips/<slug>/.quotes.lock (fixed file, never unlinked).

    Delegates to ``io_primitives.file_write_lock``; ``stale_seconds`` is accepted for
    back-compat and ignored because kernel-owned locks auto-release on process crash.
    """
    del stale_seconds
    base = _resolve_trip_dir(trip_dir)
    base.mkdir(parents=True, exist_ok=True)
    lock_file = base / QUOTES_LOCK_NAME
    with file_write_lock(lock_file, timeout_s=timeout) as locked:
        yield locked


quotes_write_lock = _quotes_lock


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _io_atomic_write_json(path, payload)


def _validate_quotes_store(raw: Any, *, path: Path | None = None) -> None:
    """Strict structural & unique-key validation before trusting or overwriting ``quotes.json``."""
    fname = path.name if path is not None else QUOTES_FILENAME
    if not isinstance(raw, dict):
        raise CorruptStateError(f"报价文件根结构错误：{fname}（期望 dict）", path=path, reason="wrong_root_type")
    sv = raw.get("schema_version")
    if sv is not None and (isinstance(sv, bool) or not isinstance(sv, int)):
        raise CorruptStateError(f"报价文件 schema_version 非法：{fname}", path=path, reason="bad_schema_version")
    for list_field, id_field in (("flights", "observation_id"), ("hotels", "observation_id"), ("price_history", None)):
        if list_field not in raw:
            continue
        val = raw[list_field]
        if not isinstance(val, list):
            raise CorruptStateError(
                f"报价文件子表 {list_field} 类型错误（期望数组，实际 {type(val).__name__}）：{fname}",
                path=path,
                reason="bad_structure",
            )
        seen_ids: set[str] = set()
        for idx, row in enumerate(val):
            if not isinstance(row, dict):
                raise CorruptStateError(
                    f"报价文件 {list_field}[{idx}] 必须是对象：{fname}",
                    path=path,
                    reason="bad_record",
                )
            if id_field is not None:
                oid = row.get(id_field)
                if not isinstance(oid, str) or not oid.strip():
                    raise CorruptStateError(
                        f"报价文件 {list_field}[{idx}] 缺少有效 {id_field}：{fname}",
                        path=path,
                        reason="bad_key",
                    )
                key = oid.strip()
                if key in seen_ids:
                    raise CorruptStateError(
                        f"报价文件 {list_field} 存在重复 {id_field}（{key}）：{fname}",
                        path=path,
                        reason="duplicate_key",
                    )
                seen_ids.add(key)
    if "selections" in raw:
        sel = raw["selections"]
        if not isinstance(sel, dict):
            raise CorruptStateError(f"报价文件 selections 必须是对象：{fname}", path=path, reason="bad_structure")
        for sk in ("flight", "hotel"):
            sv_item = sel.get(sk)
            if sv_item is not None and not isinstance(sv_item, dict):
                raise CorruptStateError(f"报价文件 selections.{sk} 必须是对象或 null：{fname}", path=path, reason="bad_structure")
    if "adapters" in raw and not isinstance(raw["adapters"], dict):
        raise CorruptStateError(f"报价文件 adapters 必须是对象：{fname}", path=path, reason="bad_structure")
    if "watches" in raw:
        watches = raw["watches"]
        if not isinstance(watches, list):
            raise CorruptStateError(f"报价文件 watches 必须是数组：{fname}", path=path, reason="bad_structure")
        seen_wids: set[str] = set()
        for idx, w in enumerate(watches):
            if not isinstance(w, dict):
                raise CorruptStateError(f"报价文件 watches[{idx}] 必须是对象：{fname}", path=path, reason="bad_record")
            wid = w.get("watch_id")
            if not isinstance(wid, str) or not wid.strip():
                raise CorruptStateError(f"报价文件 watches[{idx}] 缺少 watch_id：{fname}", path=path, reason="bad_key")
            wkey = wid.strip()
            if wkey in seen_wids:
                raise CorruptStateError(f"报价文件 watches 存在重复 watch_id（{wkey}）：{fname}", path=path, reason="duplicate_key")
            seen_wids.add(wkey)


def _normalize_quotes_store(raw: Any, *, path: Path | None = None, strict: bool = False) -> dict[str, Any]:
    if strict:
        _validate_quotes_store(raw, path=path)
    data = empty_quotes()
    if not isinstance(raw, dict):
        return data
    data["schema_version"] = int(raw.get("schema_version") or QUOTES_SCHEMA_VERSION)
    data["updated_at"] = str(raw.get("updated_at") or "")
    data["flights"] = [copy.deepcopy(x) for x in (raw.get("flights") or []) if isinstance(x, dict)]
    data["hotels"] = [copy.deepcopy(x) for x in (raw.get("hotels") or []) if isinstance(x, dict)]
    data["price_history"] = [copy.deepcopy(x) for x in (raw.get("price_history") or []) if isinstance(x, dict)]
    sel = raw.get("selections")
    if isinstance(sel, dict):
        data["selections"] = {
            "flight": copy.deepcopy(sel.get("flight")) if isinstance(sel.get("flight"), dict) else None,
            "hotel": copy.deepcopy(sel.get("hotel")) if isinstance(sel.get("hotel"), dict) else None,
        }
    adapters = raw.get("adapters")
    if isinstance(adapters, dict):
        data["adapters"] = copy.deepcopy(adapters)
    # v4.0 solo price watches: preserved only when present (keeps v3.5 stores byte-compatible)
    watches = raw.get("watches")
    if isinstance(watches, list):
        data["watches"] = [copy.deepcopy(x) for x in watches if isinstance(x, dict)]
    return data


def _read_quotes_unlocked(trip_dir: str | Path) -> dict[str, Any]:
    path = quotes_path(trip_dir)
    raw = read_json_strict_or_missing(path, default_factory=None, expect_type=dict)
    if raw is None:
        return empty_quotes()
    return _normalize_quotes_store(raw, path=path, strict=True)


def load_quotes(trip_dir: str | Path) -> dict[str, Any]:
    """Load trips/<slug>/quotes.json without modifying disk if absent."""
    return _read_quotes_unlocked(trip_dir)


def save_quotes(trip_dir: str | Path, data: dict[str, Any]) -> Path:
    """Atomically save quotes.json under .quotes.lock (never touches trip.json)."""
    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)
    normalized = _normalize_quotes_store(data, path=path, strict=True)
    normalized["updated_at"] = _utc_now_iso()
    with _quotes_lock(base):
        _atomic_write_json(path, normalized)
    return path


def _validate_capability(value: Any, default: str = "manual") -> str:
    cap = str(value if value is not None and str(value).strip() else default).strip().lower()
    if cap not in CAPABILITIES:
        raise ValueError(f"不支持的适配器能力声明 {cap!r}，必须为 {CAPABILITIES} 之一。")
    return cap


def _validate_fee_status(status: Any) -> str:
    s = str(status or "").strip().lower()
    if s not in FEE_STATUSES:
        raise ValueError(f"非法费用状态 {status!r}，必须为 {FEE_STATUSES} 之一。")
    return s


def _parse_non_negative_amount(val: Any, field_name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"费用字段 {field_name!r} 的金额必须为非负数值，收到：{val!r}")
    num = float(val)
    if math.isnan(num) or math.isinf(num) or num < 0:
        raise ValueError(f"费用字段 {field_name!r} 的金额不能为负数或非有限数：{val!r}")
    return round(num, 2)


def _normalize_fee_component(
    raw: Any,
    field_name: str,
    *,
    explicit_status: str | None = None,
    default_when_missing: str = "unknown",
    nights_multiplier: int = 1,
) -> dict[str, Any]:
    """Normalize a single fee component into {amount: float|None, status: str}."""
    if raw is None and explicit_status is None:
        status = _validate_fee_status(default_when_missing)
        return {"amount": 0.0 if status in ("included", "confirmed_zero") else None, "status": status}

    if isinstance(raw, dict):
        raw_status = raw.get("status", explicit_status)
        if raw_status is None:
            if raw.get("amount") is None:
                raw_status = "unknown"
            elif raw.get("amount") == 0:
                raw_status = "confirmed_zero"
            else:
                raw_status = "extra"
        status = _validate_fee_status(raw_status)
        per_night = bool(raw.get("per_night", False))
        mult = nights_multiplier if per_night else 1
        raw_amount = raw.get("amount")
        if status == "unknown":
            amt = None if raw_amount is None else _parse_non_negative_amount(raw_amount, field_name)
            return {"amount": amt, "status": "unknown"}
        if status == "extra":
            if raw_amount is None:
                raise ValueError(f"费用字段 {field_name!r} 标记为 'extra' 时必须提供非负金额。")
            return {"amount": round(_parse_non_negative_amount(raw_amount, field_name) * mult, 2), "status": "extra"}
        # included or confirmed_zero
        if raw_amount is None:
            return {"amount": 0.0, "status": status}
        return {"amount": round(_parse_non_negative_amount(raw_amount, field_name) * mult, 2), "status": status}

    if isinstance(raw, str):
        token = raw.strip().lower()
        if token in FEE_STATUSES:
            if token == "extra":
                raise ValueError(f"费用字段 {field_name!r} 标记为 'extra' 时必须提供金额。")
            return {"amount": None if token == "unknown" else 0.0, "status": token}
        raise ValueError(f"费用字段 {field_name!r} 无法解析：{raw!r}")

    # Numeric shorthand (e.g., base_fare=850 or taxes_fees=0)
    if raw is None and explicit_status is not None:
        status = _validate_fee_status(explicit_status)
        if status == "extra":
            raise ValueError(f"费用字段 {field_name!r} 标记为 'extra' 时必须提供金额。")
        return {"amount": None if status == "unknown" else 0.0, "status": status}

    amt = round(_parse_non_negative_amount(raw, field_name) * nights_multiplier, 2)
    if explicit_status is not None:
        status = _validate_fee_status(explicit_status)
    else:
        status = "confirmed_zero" if amt == 0.0 else "extra"
    return {"amount": amt, "status": status}


def normalize_baggage_policy(value: Any) -> tuple[str, str]:
    raw = str(value or "").strip()
    key = _BAGGAGE_ALIASES.get(raw.lower()) or _BAGGAGE_ALIASES.get(raw)
    if key is None:
        raise ValueError(
            f"非法行李政策 {value!r}，支持：{tuple(BAGGAGE_BADGES.keys())} 或 {tuple(BAGGAGE_BADGES.values())}"
        )
    return key, BAGGAGE_BADGES[key]


def normalize_property_type(value: Any) -> tuple[str, str]:
    raw = str(value or "budget_hotel").strip()
    key = _PROPERTY_TYPE_ALIASES.get(raw.lower()) or _PROPERTY_TYPE_ALIASES.get(raw)
    if key is None:
        raise ValueError(
            f"非法住宿类型 {value!r}，支持：{tuple(PROPERTY_TYPE_BADGES.keys())} 或 {tuple(PROPERTY_TYPE_BADGES.values())}"
        )
    return key, PROPERTY_TYPE_BADGES[key]


def _fee_cash_contribution(comp: dict[str, Any], *, is_base: bool = False) -> float:
    """Return cash contribution of a fee component. NEVER double-count 'included' add-ons."""
    status = comp.get("status")
    if status == "extra":
        return float(comp.get("amount") or 0.0)
    if is_base and status == "included":
        return float(comp.get("amount") or 0.0)
    return 0.0


def _compute_flight_totals(
    fees: dict[str, dict[str, Any]],
    *,
    include_checked_bag: bool = False,
) -> tuple[float | None, float, bool, list[str]]:
    """Compute flight cash totals & unknown-core-fee status without double-counting."""
    unknown_fields: list[str] = []
    known_subtotal = 0.0

    bag_comp = fees.get("extra_bag_fee")
    if bag_comp is None:
        bag_comp = fees.get("checked_bag_fee")

    # Core fields always required for accurate airfare comparison
    core_keys = ["base_fare", "taxes_fees"]
    if include_checked_bag:
        core_keys.append("extra_bag_fee")

    for k in core_keys:
        comp = bag_comp if k == "extra_bag_fee" else fees.get(k)
        comp = comp or {"amount": None, "status": "unknown"}
        st = comp.get("status", "unknown")
        if st == "unknown":
            unknown_fields.append(k)
        else:
            known_subtotal += _fee_cash_contribution(comp, is_base=(k == "base_fare"))

    # Any other explicitly recorded non-checked-bag fees (e.g., carry_on_fee, payment_fee, seat_fee)
    for k, comp in fees.items():
        if k in core_keys or k in ("extra_bag_fee", "checked_bag_fee"):
            continue
        if not isinstance(comp, dict):
            continue
        st = comp.get("status", "unknown")
        if st == "unknown":
            unknown_fields.append(k)
        else:
            known_subtotal += _fee_cash_contribution(comp, is_base=False)

    known_subtotal = round(known_subtotal, 2)
    has_unknown = bool(unknown_fields)
    total_cash = None if has_unknown else known_subtotal
    return total_cash, known_subtotal, has_unknown, unknown_fields


def _compute_hotel_totals(
    fees: dict[str, dict[str, Any]],
) -> tuple[float | None, float, bool, list[str]]:
    """Compute stay real cash totals & unknown-core-fee status without double-counting."""
    unknown_fields: list[str] = []
    known_subtotal = 0.0

    for k, comp in fees.items():
        if not isinstance(comp, dict):
            continue
        st = comp.get("status", "unknown")
        if st == "unknown":
            unknown_fields.append(k)
        else:
            known_subtotal += _fee_cash_contribution(comp, is_base=(k == "room_rate"))

    for required_k in ("room_rate", "taxes_fees"):
        if required_k not in fees and required_k not in unknown_fields:
            unknown_fields.append(required_k)

    known_subtotal = round(known_subtotal, 2)
    has_unknown = bool(unknown_fields)
    total_cash = None if has_unknown else known_subtotal
    return total_cash, known_subtotal, has_unknown, unknown_fields


def _parse_iso_datetime(value: str, tz_name: str = "") -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        try:
            d = date.fromisoformat(text[:10])
            dt = datetime(d.year, d.month, d.day, 23, 59, 0)
        except ValueError:
            return None
    if dt.tzinfo is None and tz_name:
        try:
            dt = dt.replace(tzinfo=ZoneInfo(tz_name))
        except Exception:
            pass
    return dt


def _extract_local_minutes(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    dt = _parse_iso_datetime(text)
    if dt is not None:
        return dt.hour * 60 + dt.minute
    # Fallback HH:MM
    parts = text.split(":")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1][:2].isdigit():
        hh, mm = int(parts[0]), int(parts[1][:2])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    return None


def _derive_duration_min(offer: dict[str, Any]) -> int | None:
    raw = offer.get("duration_min")
    if raw is not None and not isinstance(raw, bool):
        val = int(round(float(raw)))
        if val <= 0:
            raise ValueError(f"duration_min 必须大于 0，收到：{raw!r}")
        return val
    dep = _parse_iso_datetime(str(offer.get("depart_local") or ""))
    arr = _parse_iso_datetime(str(offer.get("arrive_local") or ""))
    if dep is not None and arr is not None and dep.tzinfo is not None and arr.tzinfo is not None:
        diff_min = int(round((arr.astimezone(timezone.utc) - dep.astimezone(timezone.utc)).total_seconds() / 60.0))
        if diff_min > 0:
            return diff_min
    return None


def _derive_nights(offer: dict[str, Any]) -> int:
    checkin_s = str(offer.get("checkin") or "").strip()
    checkout_s = str(offer.get("checkout") or "").strip()
    derived: int | None = None
    if checkin_s and checkout_s:
        try:
            d1 = date.fromisoformat(checkin_s[:10])
            d2 = date.fromisoformat(checkout_s[:10])
        except ValueError as exc:
            raise ValueError(f"入住/退房日期格式无效：{checkin_s!r} / {checkout_s!r}") from exc
        derived = (d2 - d1).days
        if derived <= 0:
            raise ValueError(f"checkout ({checkout_s}) 必须晚于 checkin ({checkin_s})。")
    raw_nights = offer.get("nights")
    if raw_nights is not None:
        if isinstance(raw_nights, bool) or not isinstance(raw_nights, int) or raw_nights < 1:
            raise ValueError(f"nights 必须为正整数，收到：{raw_nights!r}")
        if derived is not None and derived != raw_nights:
            raise ValueError(f"nights={raw_nights} 与入住/退房日期差 ({derived} 晚) 不一致。")
        return raw_nights
    return derived if derived is not None else 1


def _new_observation_id(prefix: str, existing_ids: set[str], preferred: Any = None) -> str:
    cand = str(preferred or "").strip()
    if cand and cand not in existing_ids:
        return cand
    while True:
        oid = f"{prefix}_{uuid.uuid4().hex[:10]}"
        if oid not in existing_ids:
            return oid


def _normalize_flight_offer(raw: dict[str, Any], existing_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("flight offer 必须为字典。")
    now = _utc_now_iso()
    adapter = str(raw.get("adapter") or "manual").strip().lower() or "manual"
    default_cap = ADAPTER_REGISTRY.get(adapter, {}).get("capability", "manual")
    capability = _validate_capability(raw.get("capability"), default=default_cap)
    raw_curr = str(raw.get("currency") or "").strip().upper()
    currency_unverified = bool(raw.get("currency_unverified", False)) or raw_curr == "UNKNOWN"
    currency = "UNKNOWN" if currency_unverified else (raw_curr or "CNY")
    region = str(raw.get("region") or ADAPTER_REGISTRY.get(adapter, {}).get("region") or "global").strip()

    bag_policy, bag_badge = normalize_baggage_policy(
        raw.get("baggage_policy") if raw.get("baggage_policy") is not None else raw.get("baggage_badge", "unknown")
    )
    checked_bag_needed = bool(raw.get("checked_bag_needed", False))

    raw_fees = raw.get("fees") if isinstance(raw.get("fees"), dict) else {}
    fees: dict[str, dict[str, Any]] = {}

    # 1. base_fare
    bf_raw = raw_fees.get("base_fare", raw.get("base_fare"))
    fees["base_fare"] = _normalize_fee_component(
        bf_raw,
        "base_fare",
        explicit_status=raw.get("base_fare_status"),
        default_when_missing="unknown",
    )

    # 2. taxes_fees
    tx_raw = raw_fees.get("taxes_fees", raw.get("taxes_fees"))
    tx_status = raw.get("taxes_fees_status", raw.get("taxes_status"))
    fees["taxes_fees"] = _normalize_fee_component(
        tx_raw,
        "taxes_fees",
        explicit_status=tx_status,
        default_when_missing="unknown",
    )

    # 3. extra_bag_fee (alias: checked_bag_fee) — optional in solo carry-on default mode
    bag_raw = raw_fees.get(
        "extra_bag_fee",
        raw_fees.get("checked_bag_fee", raw.get("extra_bag_fee", raw.get("checked_bag_fee"))),
    )
    bag_status = raw.get("extra_bag_fee_status", raw.get("checked_bag_fee_status"))
    default_bag_status = "included" if bag_policy == "checked_included" else "unknown"
    fees["extra_bag_fee"] = _normalize_fee_component(
        bag_raw,
        "extra_bag_fee",
        explicit_status=bag_status,
        default_when_missing=default_bag_status,
    )

    # 4. Optional carry_on_fee or any additional explicit fee components
    if "carry_on_fee" in raw_fees or "carry_on_fee" in raw:
        fees["carry_on_fee"] = _normalize_fee_component(
            raw_fees.get("carry_on_fee", raw.get("carry_on_fee")),
            "carry_on_fee",
            explicit_status=raw.get("carry_on_fee_status"),
            default_when_missing="included" if bag_policy in ("carry_on_included", "checked_included") else "confirmed_zero",
        )
    for k, v in raw_fees.items():
        if k in ("base_fare", "taxes_fees", "extra_bag_fee", "checked_bag_fee", "carry_on_fee"):
            continue
        fees[k] = _normalize_fee_component(v, k, default_when_missing="unknown")

    total_cash, known_subtotal, has_unknown, unknown_fields = _compute_flight_totals(
        fees,
        include_checked_bag=checked_bag_needed,
    )
    total_with_bag, known_with_bag, has_unknown_with_bag, _ = _compute_flight_totals(
        fees,
        include_checked_bag=True,
    )

    stops_raw = raw.get("stops", 0)
    stops = int(stops_raw) if stops_raw is not None else 0
    if stops < 0:
        raise ValueError(f"经停/中转次数 stops 不能为负：{stops}")

    transit_cost_raw = raw.get("airport_transit_cost")
    transit_cost = (
        None
        if transit_cost_raw is None or transit_cost_raw == ""
        else _parse_non_negative_amount(transit_cost_raw, "airport_transit_cost")
    )

    obs_id = _new_observation_id("flt", existing_ids, raw.get("observation_id"))
    fetched_at = str(raw.get("fetched_at") or now)

    return {
        "observation_id": obs_id,
        "mode": "flight",
        "adapter": adapter,
        "capability": capability,
        "region": region,
        "currency": currency,
        "currency_unverified": currency_unverified,
        "fetched_at": fetched_at,
        "updated_at": now,
        "airline": str(raw.get("airline") or "").strip(),
        "flight_no": str(raw.get("flight_no") or "").strip(),
        "origin": str(raw.get("origin") or "").strip().upper(),
        "destination": str(raw.get("destination") or "").strip().upper(),
        "depart_local": str(raw.get("depart_local") or "").strip(),
        "arrive_local": str(raw.get("arrive_local") or "").strip(),
        "duration_min": _derive_duration_min(raw),
        "stops": stops,
        "cabin": str(raw.get("cabin") or "economy").strip(),
        "baggage_policy": bag_policy,
        "baggage_badge": bag_badge,
        "baggage_detail": str(raw.get("baggage_detail") or "").strip(),
        "checked_bag_needed": checked_bag_needed,
        "fees": fees,
        "total_cash": total_cash,
        "known_cash_total": known_subtotal,
        "total_cash_with_checked_bag": total_with_bag,
        "known_cash_with_checked_bag": known_with_bag,
        "has_unknown_core_fee": has_unknown,
        "has_unknown_with_checked_bag": has_unknown_with_bag,
        "unknown_fee_fields": unknown_fields,
        "airport_transit_note": str(raw.get("airport_transit_note") or "").strip(),
        "airport_transit_cost": transit_cost,
        "refundable_rule": str(raw.get("refundable_rule") or "").strip(),
        "free_cancel_until": str(raw.get("free_cancel_until") or "").strip(),
        "timing_score": float(raw["timing_score"]) if isinstance(raw.get("timing_score"), (int, float)) and not isinstance(raw.get("timing_score"), bool) else None,
        "booking_url": str(raw.get("booking_url") or "").strip(),
        "notes": str(raw.get("notes") or "").strip(),
    }


def _normalize_hotel_offer(raw: dict[str, Any], existing_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("hotel offer 必须为字典。")
    now = _utc_now_iso()
    adapter = str(raw.get("adapter") or "manual").strip().lower() or "manual"
    default_cap = ADAPTER_REGISTRY.get(adapter, {}).get("capability", "manual")
    capability = _validate_capability(raw.get("capability"), default=default_cap)
    raw_curr = str(raw.get("currency") or "").strip().upper()
    currency_unverified = bool(raw.get("currency_unverified", False)) or raw_curr == "UNKNOWN"
    currency = "UNKNOWN" if currency_unverified else (raw_curr or "CNY")
    region = str(raw.get("region") or ADAPTER_REGISTRY.get(adapter, {}).get("region") or "global").strip()

    prop_type, prop_badge = normalize_property_type(raw.get("property_type", "budget_hotel"))
    nights = _derive_nights(raw)

    raw_fees = raw.get("fees") if isinstance(raw.get("fees"), dict) else {}
    fees: dict[str, dict[str, Any]] = {}

    is_airport = prop_type == "airport_sleep"

    # 1. room_rate (supports stay total room_rate or per-night nightly_rate)
    if "room_rate" in raw_fees:
        fees["room_rate"] = _normalize_fee_component(
            raw_fees["room_rate"],
            "room_rate",
            explicit_status=raw.get("room_rate_status"),
            default_when_missing="confirmed_zero" if is_airport else "unknown",
            nights_multiplier=nights,
        )
    elif "room_rate" in raw and raw.get("room_rate") is not None:
        fees["room_rate"] = _normalize_fee_component(
            raw.get("room_rate"),
            "room_rate",
            explicit_status=raw.get("room_rate_status"),
            default_when_missing="confirmed_zero" if is_airport else "unknown",
        )
    elif "nightly_rate" in raw and raw.get("nightly_rate") is not None:
        fees["room_rate"] = _normalize_fee_component(
            raw.get("nightly_rate"),
            "room_rate",
            explicit_status=raw.get("room_rate_status"),
            default_when_missing="confirmed_zero" if is_airport else "unknown",
            nights_multiplier=nights,
        )
    elif is_airport:
        fees["room_rate"] = {"amount": 0.0, "status": "confirmed_zero"}
    else:
        fees["room_rate"] = _normalize_fee_component(
            None,
            "room_rate",
            explicit_status=raw.get("room_rate_status"),
            default_when_missing="unknown",
        )

    # 2. taxes_fees
    tx_present = "taxes_fees" in raw_fees or "taxes_fees" in raw or "taxes_fees_status" in raw or "taxes_status" in raw
    tx_raw = raw_fees.get("taxes_fees", raw.get("taxes_fees"))
    tx_status = raw.get("taxes_fees_status", raw.get("taxes_status"))
    fees["taxes_fees"] = _normalize_fee_component(
        tx_raw,
        "taxes_fees",
        explicit_status=tx_status,
        default_when_missing="confirmed_zero" if is_airport else "unknown",
        nights_multiplier=nights,
    )

    # 3. city_tax
    ct_present = "city_tax" in raw_fees or "city_tax" in raw or "city_tax_status" in raw
    ct_raw = raw_fees.get("city_tax", raw.get("city_tax"))
    ct_status = raw.get("city_tax_status")
    if is_airport and not ct_present:
        fees["city_tax"] = {"amount": 0.0, "status": "confirmed_zero"}
    elif ct_present:
        fees["city_tax"] = _normalize_fee_component(
            ct_raw,
            "city_tax",
            explicit_status=ct_status,
            default_when_missing="unknown",
            nights_multiplier=nights,
        )
    elif tx_present and fees["taxes_fees"]["status"] != "unknown":
        # Taxes explicitly specified and no separate city tax declared
        default_ct = "included" if fees["taxes_fees"]["status"] == "included" else "confirmed_zero"
        fees["city_tax"] = {"amount": 0.0, "status": default_ct}
    else:
        fees["city_tax"] = {"amount": None, "status": "unknown"}

    # 4. Any additional explicit fee components (e.g., service_fee, linen_fee, cleaning_fee)
    for k, v in raw_fees.items():
        if k in ("room_rate", "taxes_fees", "city_tax"):
            continue
        fees[k] = _normalize_fee_component(v, k, default_when_missing="unknown", nights_multiplier=nights)
    if "service_fee" in raw and "service_fee" not in fees:
        fees["service_fee"] = _normalize_fee_component(
            raw.get("service_fee"),
            "service_fee",
            explicit_status=raw.get("service_fee_status"),
            default_when_missing="confirmed_zero",
            nights_multiplier=nights,
        )

    total_cash, known_subtotal, has_unknown, unknown_fields = _compute_hotel_totals(fees)
    nightly_cash = round(total_cash / nights, 2) if total_cash is not None else None
    known_nightly_cash = round(known_subtotal / nights, 2)

    transit_min_raw = raw.get("transit_min_to_hub", raw.get("transit_min"))
    transit_min: int | None = None
    if transit_min_raw is not None and transit_min_raw != "":
        if isinstance(transit_min_raw, bool) or not isinstance(transit_min_raw, (int, float)):
            raise ValueError(f"transit_min_to_hub 必须为非负数值，收到：{transit_min_raw!r}")
        transit_min = int(round(float(transit_min_raw)))
        if transit_min < 0:
            raise ValueError(f"transit_min_to_hub 不能为负：{transit_min}")

    free_cancel_until = str(raw.get("free_cancel_until") or "").strip()
    free_cancel_tz = str(raw.get("free_cancel_tz") or "").strip()
    if "is_free_cancel" in raw and raw.get("is_free_cancel") is not None:
        is_free_cancel = bool(raw.get("is_free_cancel"))
    else:
        is_free_cancel = bool(free_cancel_until)

    obs_id = _new_observation_id("htl", existing_ids, raw.get("observation_id"))
    fetched_at = str(raw.get("fetched_at") or now)
    overnight = _normalize_overnight(raw.get("overnight"))

    out = {
        "observation_id": obs_id,
        "mode": "hotel",
        "adapter": adapter,
        "capability": capability,
        "region": region,
        "currency": currency,
        "currency_unverified": currency_unverified,
        "fetched_at": fetched_at,
        "updated_at": now,
        "name": str(raw.get("name") or "").strip(),
        "property_type": prop_type,
        "property_type_badge": prop_badge,
        # v5: response-side destination evidence (never back-filled from a watch request)
        "destination": str(raw.get("destination") or raw.get("city") or "").strip(),
        "area": str(raw.get("area") or "").strip(),
        "checkin": str(raw.get("checkin") or "").strip(),
        "checkout": str(raw.get("checkout") or "").strip(),
        "nights": nights,
        "room_type": str(raw.get("room_type") or "").strip(),
        "fees": fees,
        "total_cash": total_cash,
        "known_cash_total": known_subtotal,
        "nightly_cash": nightly_cash,
        "known_nightly_cash": known_nightly_cash,
        "has_unknown_core_fee": has_unknown,
        "unknown_fee_fields": unknown_fields,
        "transit_min_to_hub": transit_min,
        "transit_note": str(raw.get("transit_note") or "").strip(),
        "free_cancel_until": free_cancel_until,
        "free_cancel_tz": free_cancel_tz,
        "is_free_cancel": is_free_cancel,
        "booking_url": str(raw.get("booking_url") or "").strip(),
        "notes": str(raw.get("notes") or "").strip(),
    }
    if overnight is not None:
        out["overnight"] = overnight
        out.update(compute_overnight(out))
    return out


# ---------------------------------------------------------------------------
# v5 contract §5: real overnight cost of a stay (quotes.json hotels[].overnight)
# ---------------------------------------------------------------------------

OVERNIGHT_TRANSIT_KEYS: tuple[str, ...] = ("to_stay", "from_stay")
OVERNIGHT_TIME_KEYS: tuple[str, ...] = ("arrive_at", "latest_checkin_at", "sleep_from", "wake_by")
CHECKIN_RISKS: tuple[str, ...] = ("ok", "tight", "impossible", "unknown")
CHECKIN_TIGHT_MIN = 30
OVERNIGHT_DERIVED_KEYS: tuple[str, ...] = (
    "overnight_total_cash",
    "overnight_known_cash_total",
    "overnight_has_unknown",
    "overnight_unknown_fields",
    "sleep_min",
    "checkin_risk",
)


def _normalize_overnight(raw: Any) -> dict[str, Any] | None:
    """Normalize the optional `overnight` block of a hotel quote.

    Both transit fees (to_stay / from_stay) reuse the four-state fee model and are
    charged ONCE for the whole stay: any `per_night` flag is ignored on purpose and
    they are never merged into the per-night-multiplied `fees` dict.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("overnight 必须为对象。")
    out: dict[str, Any] = {}
    for key in OVERNIGHT_TRANSIT_KEYS:
        comp = raw.get(key)
        if isinstance(comp, dict):
            comp = {k: v for k, v in comp.items() if k != "per_night"}
        out[key] = _normalize_fee_component(comp, f"overnight.{key}", default_when_missing="unknown", nights_multiplier=1)
    for key in OVERNIGHT_TIME_KEYS:
        out[key] = str(raw.get(key) or "").strip()
    return out


def _aware_dt(value: Any) -> datetime | None:
    """Parse an ISO timestamp ONLY when it carries an explicit UTC offset (never guess a zone)."""
    text = str(value or "").strip()
    if not text or "T" not in text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def compute_overnight(offer: dict[str, Any]) -> dict[str, Any]:
    """Derive real overnight cost / sleep window / check-in risk for one hotel quote.

    Returns {} when the quote has no `overnight` block (legacy stores render unchanged).
    `total_cash` stays the taxed lodging total; derived values are never written to trip.json.
    """
    ov = offer.get("overnight")
    if not isinstance(ov, dict):
        return {}
    unknown_fields: list[str] = []
    transit_known = 0.0
    for key in OVERNIGHT_TRANSIT_KEYS:
        comp = ov.get(key) if isinstance(ov.get(key), dict) else {"amount": None, "status": "unknown"}
        if comp.get("status", "unknown") == "unknown":
            unknown_fields.append(key)
        else:
            transit_known += _fee_cash_contribution(comp)  # once per stay, never x nights
    lodging_total = offer.get("total_cash")
    known_total = round(float(offer.get("known_cash_total") or 0.0) + transit_known, 2)
    has_unknown = bool(unknown_fields) or lodging_total is None
    overnight_total = None if has_unknown else round(float(lodging_total) + transit_known, 2)

    arrive = _aware_dt(ov.get("arrive_at"))
    cutoff = _aware_dt(ov.get("latest_checkin_at"))
    sleep_from = _aware_dt(ov.get("sleep_from"))
    wake_by = _aware_dt(ov.get("wake_by"))

    sleep_min: int | None = None
    starts = [d for d in (sleep_from, arrive) if d is not None]
    if wake_by is not None and starts:
        start = max(starts)
        sleep_min = max(0, int((wake_by - start).total_seconds() // 60))

    if arrive is None or cutoff is None:
        risk = "unknown"
    elif arrive > cutoff:
        risk = "impossible"
    elif (cutoff - arrive).total_seconds() < CHECKIN_TIGHT_MIN * 60:
        risk = "tight"
    else:
        risk = "ok"

    return {
        "overnight_total_cash": overnight_total,
        "overnight_known_cash_total": known_total,
        "overnight_has_unknown": has_unknown,
        "overnight_unknown_fields": unknown_fields,
        "sleep_min": sleep_min,
        "checkin_risk": risk,
    }


def add_flight_offer(trip_dir: str | Path, offer_dict: dict[str, Any]) -> dict[str, Any]:
    """Record a standalone flight quote into trips/<slug>/quotes.json under .quotes.lock.

    Appends to price_history ONLY when capability is 'live_quote' or 'manual'.
    Never mutates frozen selections or trip.json.
    """
    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)
    with _quotes_lock(base):
        data = _read_quotes_unlocked(base)
        existing_ids = {str(x.get("observation_id") or "") for x in data["flights"]}
        offer = _normalize_flight_offer(offer_dict, existing_ids)
        data["flights"].append(offer)
        if offer["capability"] in ("live_quote", "manual"):
            label = " ".join(
                p for p in (
                    offer["airline"],
                    offer["flight_no"],
                    f"{offer['origin']}→{offer['destination']}" if offer["origin"] and offer["destination"] else "",
                )
                if p
            )
            data["price_history"].append({
                "observation_id": offer["observation_id"],
                "mode": "flight",
                "adapter": offer["adapter"],
                "capability": offer["capability"],
                "fetched_at": offer["fetched_at"],
                "currency": offer["currency"],
                "total_cash": offer["total_cash"],
                "known_cash_total": offer["known_cash_total"],
                "has_unknown_core_fee": offer["has_unknown_core_fee"],
                "baggage_policy": offer["baggage_policy"],
                "label": label,
            })
        data["adapters"][offer["adapter"]] = {
            "capability": offer["capability"],
            "region": offer["region"],
            "currency": offer["currency"],
            "updated_at": offer["updated_at"],
        }
        data["updated_at"] = _utc_now_iso()
        _atomic_write_json(path, data)
    return copy.deepcopy(offer)


def add_hotel_offer(trip_dir: str | Path, offer_dict: dict[str, Any]) -> dict[str, Any]:
    """Record a standalone accommodation quote (hostel/capsule/budget hotel/airport sleep).

    Appends to price_history ONLY when capability is 'live_quote' or 'manual'.
    Never mutates frozen selections or trip.json.
    """
    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)
    with _quotes_lock(base):
        data = _read_quotes_unlocked(base)
        existing_ids = {str(x.get("observation_id") or "") for x in data["hotels"]}
        offer = _normalize_hotel_offer(offer_dict, existing_ids)
        data["hotels"].append(offer)
        if offer["capability"] in ("live_quote", "manual"):
            entry = {
                "observation_id": offer["observation_id"],
                "mode": "hotel",
                "adapter": offer["adapter"],
                "capability": offer["capability"],
                "fetched_at": offer["fetched_at"],
                "currency": offer["currency"],
                "nights": offer["nights"],
                "property_type": offer["property_type"],
                "total_cash": offer["total_cash"],
                "known_cash_total": offer["known_cash_total"],
                "has_unknown_core_fee": offer["has_unknown_core_fee"],
                "label": f"{offer['name']} ({offer['property_type_badge']})",
            }
            if "overnight" in offer:
                entry["overnight_total_cash"] = offer.get("overnight_total_cash")
                entry["checkin_risk"] = offer.get("checkin_risk")
            data["price_history"].append(entry)
        data["adapters"][offer["adapter"]] = {
            "capability": offer["capability"],
            "region": offer["region"],
            "currency": offer["currency"],
            "updated_at": offer["updated_at"],
        }
        data["updated_at"] = _utc_now_iso()
        _atomic_write_json(path, data)
    return copy.deepcopy(offer)


def _flight_timing_score(offer: dict[str, Any]) -> float:
    explicit = offer.get("timing_score")
    if isinstance(explicit, (int, float)) and not isinstance(explicit, bool):
        return float(explicit)
    score = 0.0
    stops = int(offer.get("stops") or 0)
    if stops == 0:
        score += 25.0
    elif stops == 1:
        score += 5.0
    else:
        score -= 15.0

    dep_min = _extract_local_minutes(str(offer.get("depart_local") or ""))
    if dep_min is not None:
        if 7 * 60 <= dep_min <= 21 * 60 + 30:
            score += 35.0
        elif 6 * 60 <= dep_min < 7 * 60 or dep_min > 21 * 60 + 30:
            score += 20.0
        else:
            score += 5.0

    arr_min = _extract_local_minutes(str(offer.get("arrive_local") or ""))
    if arr_min is not None:
        if 8 * 60 <= arr_min <= 21 * 60 + 30:
            score += 35.0
        elif 6 * 60 <= arr_min < 8 * 60 or 21 * 60 + 30 < arr_min <= 23 * 60:
            score += 22.0
        else:
            score += 5.0

    dur = offer.get("duration_min")
    if isinstance(dur, (int, float)) and dur > 0:
        score -= float(dur) / 600.0
    return round(score, 4)


def _rank_pick_pool(
    offers: list[dict[str, Any]],
    *,
    key: Callable[[dict[str, Any]], tuple[Any, ...]],
    price_fields: tuple[str, str] = ("total_cash", "known_cash_total"),
) -> list[dict[str, Any]]:
    """Keep input order for ties unless every tied offer has the same verified currency."""
    total, subtotal = price_fields
    ranked = []
    for _, group in groupby(sorted(offers, key=key), key=key):
        tied = list(group)
        if len(tied) > 1 and all(
            not o["currency_unverified"]
            and str(o.get("currency") or "").strip().upper() == str(tied[0].get("currency") or "").strip().upper()
            for o in tied
        ):
            tied.sort(key=lambda o: (
                o[total] if o[total] is not None else o[subtotal],
                str(o.get("observation_id") or ""),
            ))
        ranked.extend(tied)
    return ranked


def _assign_differentiated_picks(
    items: list[dict[str, Any]],
    category_pools: list[tuple[str, str, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    """Select up to Top-3 differentiated picks (never padding beyond available items)."""
    max_picks = min(3, len(items))
    if max_picks == 0:
        return []

    chosen_by_cat: dict[str, dict[str, Any]] = {}
    used_ids: set[str] = set()

    # Pass 1: award natural category champions whenever distinct
    for cat_key, _label, ordered_pool in category_pools:
        if len(chosen_by_cat) >= max_picks:
            break
        if ordered_pool:
            top = ordered_pool[0]
            oid = str(top["observation_id"])
            if oid not in used_ids:
                chosen_by_cat[cat_key] = top
                used_ids.add(oid)

    # Pass 2: fill remaining categories (never padding if category pool has no unused eligible offer)
    for cat_key, _label, ordered_pool in category_pools:
        if len(chosen_by_cat) >= max_picks:
            break
        if cat_key in chosen_by_cat:
            continue
        for cand in ordered_pool:
            oid = str(cand["observation_id"])
            if oid not in used_ids:
                chosen_by_cat[cat_key] = cand
                used_ids.add(oid)
                break

    # Emit picks in canonical category order
    picks: list[dict[str, Any]] = []
    pick_lookup: dict[str, tuple[str, str]] = {}
    for cat_key, cat_label, _pool in category_pools:
        chosen = chosen_by_cat.get(cat_key)
        if chosen is None:
            continue
        oid = str(chosen["observation_id"])
        pick_lookup[oid] = (cat_key, cat_label)
        picks.append({
            "pick_key": cat_key,
            "pick_label": cat_label,
            "observation_id": oid,
            "offer": copy.deepcopy(chosen),
        })

    for item in items:
        oid = str(item["observation_id"])
        if oid in pick_lookup:
            item["pick_key"], item["pick_label"] = pick_lookup[oid]
        else:
            item["pick_key"] = ""
            item["pick_label"] = ""

    return picks


def rank_flight_offers(
    quotes_data: dict[str, Any] | list[dict[str, Any]],
    *,
    include_checked_bag: bool = False,
    currency: str | None = None,
) -> dict[str, Any]:
    """Rank standalone flight offers & return up to Top-3 differentiated picks.

    Default include_checked_bag=False honors solo carry-on-only backpacking:
    baggage policy badge is shown prominently without blindly adding checked-bag fees.
    Any offer with an unknown core fee component is strictly excluded from 'cheapest'.
    """
    raw_list = (
        quotes_data.get("flights") or []
        if isinstance(quotes_data, dict)
        else list(quotes_data or [])
    )
    selected_id = ""
    if isinstance(quotes_data, dict):
        sel = (quotes_data.get("selections") or {}).get("flight")
        if isinstance(sel, dict):
            selected_id = str(sel.get("observation_id") or "")

    filter_curr = str(currency or "").strip().upper()
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        # Ensure offers passed directly (not via add_flight_offer) are also normalized cleanly
        item = copy.deepcopy(raw) if "fees" in raw and "baggage_badge" in raw and "observation_id" in raw else _normalize_flight_offer(raw, seen_ids)
        seen_ids.add(str(item["observation_id"]))
        if filter_curr and str(item.get("currency") or "").strip().upper() != filter_curr:
            continue

        want_bag = bool(include_checked_bag) or bool(item.get("checked_bag_needed", False))
        total_cash, known_subtotal, has_unknown, unknown_fields = _compute_flight_totals(
            item.get("fees") or {},
            include_checked_bag=want_bag,
        )
        bag_policy, bag_badge = normalize_baggage_policy(
            item.get("baggage_policy") or item.get("baggage_badge") or "unknown"
        )
        item["baggage_policy"] = bag_policy
        item["baggage_badge"] = bag_badge
        item["effective_include_checked_bag"] = want_bag
        item["total_cash"] = total_cash
        item["known_cash_total"] = known_subtotal
        item["has_unknown_core_fee"] = has_unknown
        item["unknown_fee_fields"] = unknown_fields
        item_curr = str(item.get("currency") or "").strip().upper()
        if item_curr:
            item["currency"] = item_curr
        item["currency_unverified"] = bool(item.get("currency_unverified")) or item_curr in ("", "UNKNOWN")
        item["computed_timing_score"] = _flight_timing_score(item)
        item["is_selected"] = bool(selected_id and item["observation_id"] == selected_id)
        items.append(item)

    verified_currencies = sorted({
        str(o.get("currency") or "").upper()
        for o in items
        if not o["currency_unverified"] and str(o.get("currency") or "").upper() not in ("", "UNKNOWN")
    })
    has_unverified_currency = any(o["currency_unverified"] for o in items)
    currency_mixed = len(verified_currencies) > 1

    def _price_sort_key(o: dict[str, Any]) -> tuple[Any, ...]:
        dur = o.get("duration_min")
        return (
            1 if o["has_unknown_core_fee"] else 0,
            1 if o["currency_unverified"] else 0,
            str(o.get("currency") or "").strip().upper(),
            o["total_cash"] if o["total_cash"] is not None else float("inf"),
            o["known_cash_total"],
            dur if dur is not None else float("inf"),
            int(o.get("stops") or 0),
            str(o.get("observation_id") or ""),
        )

    ranked = sorted(items, key=_price_sort_key)

    known_pool = [
        o for o in ranked
        if not o["has_unknown_core_fee"] and o["total_cash"] is not None and not o["currency_unverified"]
    ]
    cheapest_pool = [] if currency_mixed else known_pool
    fastest_pool = _rank_pick_pool(
        [o for o in items if o.get("duration_min") is not None],
        key=lambda o: (
            int(o["duration_min"]),
            int(o.get("stops") or 0),
            1 if o["has_unknown_core_fee"] else 0,
            1 if o["currency_unverified"] else 0,
        ),
    )
    timing_pool = _rank_pick_pool(
        items,
        key=lambda o: (
            -float(o["computed_timing_score"]),
            int(o.get("stops") or 0),
            o["duration_min"] if o.get("duration_min") is not None else float("inf"),
            1 if o["has_unknown_core_fee"] else 0,
            1 if o["currency_unverified"] else 0,
        ),
    )

    picks = _assign_differentiated_picks(
        items,
        [
            ("cheapest", FLIGHT_PICK_LABELS["cheapest"], cheapest_pool),
            ("fastest", FLIGHT_PICK_LABELS["fastest"], fastest_pool),
            ("best_timing", FLIGHT_PICK_LABELS["best_timing"], timing_pool),
        ],
    )

    currencies = sorted({str(o.get("currency") or "UNKNOWN").upper() for o in items})
    warnings: list[str] = []
    if currency_mixed:
        warnings.append(
            f"机票候选存在多币种 ({', '.join(verified_currencies)})，严禁跨币种直接比较裸数字，已暂停授予「最低总价」（请传入单一币种筛选或统一换算后再比价）。"
        )
    if has_unverified_currency:
        warnings.append("部分机票报价币种未核实（currency_unverified），已排除出「最低总价」评选。")
    if items and not known_pool and not has_unverified_currency:
        warnings.append("全部机票候选均存在未知核心费用项，暂不授予「最低总价」。")

    return {
        "mode": "flight",
        "include_checked_bag": bool(include_checked_bag),
        "currencies": currencies,
        "verified_currencies": verified_currencies,
        "currency_mixed": currency_mixed,
        "currency_unverified_count": sum(1 for o in items if o["currency_unverified"]),
        "total_candidates": len(items),
        "eligible_for_cheapest": len(cheapest_pool),
        "ranked": ranked,
        "picks": picks,
        "warnings": warnings,
    }


def _hotel_flex_sort_key(offer: dict[str, Any]) -> tuple[Any, ...]:
    """Higher tuple value = more flexible cancellation (sorted descending)."""
    if offer.get("is_free_cancel"):
        dt = _parse_iso_datetime(str(offer.get("free_cancel_until") or ""), str(offer.get("free_cancel_tz") or ""))
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            epoch = dt.astimezone(timezone.utc).timestamp()
            return (3, epoch)
        return (2, 0.0)
    if offer.get("property_type") == "airport_sleep":
        return (1, 0.0)
    return (0, 0.0)


def rank_hotel_offers(
    quotes_data: dict[str, Any] | list[dict[str, Any]],
    *,
    currency: str | None = None,
) -> dict[str, Any]:
    """Rank standalone accommodation offers (hostels/capsules/budget hotels/airport sleep).

    Sorted primarily by lowest real cash total. Candidates with any unknown core fee
    component are strictly excluded from 'cheapest'. Returns up to Top-3 differentiated picks.
    """
    raw_list = (
        quotes_data.get("hotels") or []
        if isinstance(quotes_data, dict)
        else list(quotes_data or [])
    )
    selected_id = ""
    if isinstance(quotes_data, dict):
        sel = (quotes_data.get("selections") or {}).get("hotel")
        if isinstance(sel, dict):
            selected_id = str(sel.get("observation_id") or "")

    filter_curr = str(currency or "").strip().upper()
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        item = copy.deepcopy(raw) if "fees" in raw and "property_type_badge" in raw and "observation_id" in raw else _normalize_hotel_offer(raw, seen_ids)
        seen_ids.add(str(item["observation_id"]))
        if filter_curr and str(item.get("currency") or "").strip().upper() != filter_curr:
            continue

        prop_type, prop_badge = normalize_property_type(item.get("property_type", "budget_hotel"))
        item["property_type"] = prop_type
        item["property_type_badge"] = prop_badge
        nights = int(item.get("nights") or 1)
        total_cash, known_subtotal, has_unknown, unknown_fields = _compute_hotel_totals(item.get("fees") or {})
        item["total_cash"] = total_cash
        item["known_cash_total"] = known_subtotal
        item["nightly_cash"] = round(total_cash / nights, 2) if total_cash is not None else None
        item["known_nightly_cash"] = round(known_subtotal / nights, 2)
        item["has_unknown_core_fee"] = has_unknown
        item["unknown_fee_fields"] = unknown_fields
        item_curr = str(item.get("currency") or "").strip().upper()
        if item_curr:
            item["currency"] = item_curr
        item["currency_unverified"] = bool(item.get("currency_unverified")) or item_curr in ("", "UNKNOWN")
        item["is_selected"] = bool(selected_id and item["observation_id"] == selected_id)
        for k in OVERNIGHT_DERIVED_KEYS:
            item.pop(k, None)
        if isinstance(item.get("overnight"), dict):
            item.update(compute_overnight(item))
        items.append(item)

    # v5 §5: once ANY candidate declares its real overnight cost, the comparison basis is
    # lodging + transit; candidates without an overnight block are then "transit unknown".
    overnight_mode = any(isinstance(o.get("overnight"), dict) for o in items)
    for o in items:
        eff = hotel_effective_price(o, overnight_mode=overnight_mode)
        o["_cmp_total"] = eff["effective_price"]
        o["_cmp_known"] = eff["known_total"]
        o["_cmp_unknown"] = eff["has_unknown"]
        o["_cmp_impossible"] = eff["impossible"]

    verified_currencies = sorted({
        str(o.get("currency") or "").upper()
        for o in items
        if not o["currency_unverified"] and str(o.get("currency") or "").upper() not in ("", "UNKNOWN")
    })
    has_unverified_currency = any(o["currency_unverified"] for o in items)
    currency_mixed = len(verified_currencies) > 1

    def _price_sort_key(o: dict[str, Any]) -> tuple[Any, ...]:
        tr = o.get("transit_min_to_hub")
        return (
            1 if o["_cmp_impossible"] else 0,
            1 if o["_cmp_unknown"] else 0,
            1 if o["currency_unverified"] else 0,
            str(o.get("currency") or "").strip().upper(),
            o["_cmp_total"] if o["_cmp_total"] is not None else float("inf"),
            o["_cmp_known"],
            tr if tr is not None else float("inf"),
            _PROPERTY_TYPE_ORDER.get(o["property_type"], 9),
            str(o.get("observation_id") or ""),
        )

    ranked = sorted(items, key=_price_sort_key)

    known_pool = [
        o for o in ranked
        if not o["_cmp_unknown"] and o["_cmp_total"] is not None and not o["currency_unverified"]
        and not o["_cmp_impossible"]
    ]
    cheapest_pool = [] if currency_mixed else known_pool
    # A stay you can no longer check into is never awarded ANY pick.
    possible = [o for o in items if not o["_cmp_impossible"]]
    transit_pool = _rank_pick_pool(
        [o for o in possible if o.get("transit_min_to_hub") is not None],
        key=lambda o: (
            int(o["transit_min_to_hub"]),
            1 if o["_cmp_unknown"] else 0,
            1 if o["currency_unverified"] else 0,
        ),
        price_fields=("_cmp_total", "_cmp_known"),
    )
    flex_eligible = [o for o in possible if o.get("is_free_cancel") or o.get("property_type") == "airport_sleep"]
    flex_pool = _rank_pick_pool(
        flex_eligible,
        key=lambda o: tuple(-x for x in _hotel_flex_sort_key(o)),
    )

    picks = _assign_differentiated_picks(
        items,
        [
            ("cheapest", HOTEL_PICK_LABELS["cheapest"], cheapest_pool),
            ("best_transit", HOTEL_PICK_LABELS["best_transit"], transit_pool),
            ("best_flex", HOTEL_PICK_LABELS["best_flex"], flex_pool),
        ],
    )

    currencies = sorted({str(o.get("currency") or "UNKNOWN").upper() for o in items})
    warnings: list[str] = []
    if currency_mixed:
        warnings.append(
            f"住宿候选存在多币种 ({', '.join(verified_currencies)})，严禁跨币种直接比较裸数字，已暂停授予「最低总价」（请传入单一币种筛选或统一换算后再比价）。"
        )
    if has_unverified_currency:
        warnings.append("部分住宿报价币种未核实（currency_unverified），已排除出「最低总价」评选。")
    if items and all(o["_cmp_unknown"] for o in items) and not has_unverified_currency:
        warnings.append("全部住宿候选均存在未知核心费用项，暂不授予「最低总价」。")
    if overnight_mode:
        missing_ov = sum(1 for o in items if not isinstance(o.get("overnight"), dict))
        if missing_ov:
            warnings.append(f"{missing_ov} 项住宿未填往返交通/入住时间（overnight），按「交通费未知」处理，不授「最低总价」。")
        if any(o.get("overnight_has_unknown") for o in items if isinstance(o.get("overnight"), dict)):
            warnings.append("部分住宿往返交通费未知，过夜总成本待核，不授「最低总价」。")
    impossible_n = sum(1 for o in items if o["_cmp_impossible"])
    if impossible_n:
        warnings.append(f"{impossible_n} 项住宿预计抵达晚于最晚入住时间（无法入住），已排除出全部优选标签。")
    for o in items + [p["offer"] for p in picks]:
        for k in ("_cmp_total", "_cmp_known", "_cmp_unknown", "_cmp_impossible"):
            o.pop(k, None)

    return {
        "mode": "hotel",
        "overnight_mode": overnight_mode,
        "currencies": currencies,
        "verified_currencies": verified_currencies,
        "currency_mixed": currency_mixed,
        "currency_unverified_count": sum(1 for o in items if o["currency_unverified"]),
        "total_candidates": len(items),
        "eligible_for_cheapest": len(cheapest_pool),
        "ranked": ranked,
        "picks": picks,
        "warnings": warnings,
    }


def select_offer(trip_dir: str | Path, mode: str, observation_id: str) -> dict[str, Any]:
    """Freeze a chosen flight or hotel observation into quotes.json selections[mode].

    Subsequent market quote refreshes NEVER overwrite a frozen selection, and selecting
    or clicking a booking URL NEVER auto-marks an offer as booked or paid.
    """
    m = str(mode or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"mode 必须为 {MODES} 之一，收到：{mode!r}")
    obs_id = str(observation_id or "").strip()
    if not obs_id:
        raise ValueError("observation_id 不能为空。")

    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)
    with _quotes_lock(base):
        data = _read_quotes_unlocked(base)
        bucket = data["flights"] if m == "flight" else data["hotels"]
        target = next((x for x in bucket if str(x.get("observation_id") or "") == obs_id), None)
        if target is None:
            raise KeyError(f"未在 {m} 报价中找到 observation_id={obs_id!r}")
        selection = {
            "mode": m,
            "observation_id": obs_id,
            "selected_at": _utc_now_iso(),
            "status": "selected",
            "frozen_offer": copy.deepcopy(target),
        }
        data["selections"][m] = selection
        data["updated_at"] = _utc_now_iso()
        _atomic_write_json(path, data)
    return copy.deepcopy(selection)


def _compact_yymmdd(iso_date: str) -> str:
    s = str(iso_date or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[2:4] + s[5:7] + s[8:10]
    return ""


def build_search_links(
    mode: str,
    *,
    origin: str = "",
    destination: str = "",
    depart_date: str = "",
    return_date: str = "",
    checkin: str = "",
    checkout: str = "",
    guests: int = 1,
) -> dict[str, Any]:
    """Generate clean official public search URLs (capability='link_only').

    Strictly read-only: NEVER writes quotes.json and NEVER appends fake price_history.
    """
    m = str(mode or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"mode 必须为 {MODES} 之一，收到：{mode!r}")
    pax = max(1, int(guests or 1))
    now = _utc_now_iso()
    orig = str(origin or "").strip()
    dest = str(destination or "").strip()
    dep = str(depart_date or "").strip()
    ret = str(return_date or "").strip()
    ci = str(checkin or "").strip()
    co = str(checkout or "").strip()

    links: list[dict[str, Any]] = []
    if m == "flight":
        # 1. Google Flights
        gf_parts = ["Flights"]
        if dest:
            gf_parts.append(f"to {dest}")
        if orig:
            gf_parts.append(f"from {orig}")
        if dep:
            gf_parts.append(f"on {dep}")
        if ret:
            gf_parts.append(f"through {ret}")
        gf_url = "https://www.google.com/travel/flights?" + urlencode({"q": " ".join(gf_parts), "hl": "zh-CN"})
        links.append({
            "adapter": "google_flights",
            "name": "Google Flights",
            "region": "global",
            "capability": "link_only",
            "currency": "",
            "updated_at": now,
            "url": gf_url,
            "note": "国际免登录比价，请核对随身/手提行李与含税总价",
        })

        # 2. Skyscanner
        dep_yymmdd = _compact_yymmdd(dep)
        ret_yymmdd = _compact_yymmdd(ret)
        if orig and dest and dep_yymmdd:
            sky_path = f"{quote(orig.lower(), safe='')}/{quote(dest.lower(), safe='')}/{dep_yymmdd}/"
            if ret_yymmdd:
                sky_path += f"{ret_yymmdd}/"
            sky_url = f"https://www.skyscanner.com/transport/flights/{sky_path}?" + urlencode({"adults": pax})
        else:
            sky_url = "https://www.skyscanner.com/flights"
        links.append({
            "adapter": "skyscanner",
            "name": "Skyscanner",
            "region": "global",
            "capability": "link_only",
            "currency": "",
            "updated_at": now,
            "url": sky_url,
            "note": "比对廉航与传统航司裸票/含税差价",
        })

        # 3. Trip.com / 携程
        trip_params: dict[str, Any] = {
            "triptype": "rt" if ret else "ow",
            "class": "y",
            "quantity": pax,
        }
        if orig:
            trip_params["dcity"] = orig.lower()
        if dest:
            trip_params["acity"] = dest.lower()
        if dep:
            trip_params["ddate"] = dep
        if ret:
            trip_params["rdate"] = ret
        trip_url = "https://www.trip.com/flights/showfarefirst?" + urlencode(trip_params)
        links.append({
            "adapter": "trip_com",
            "name": "Trip.com / 携程",
            "region": "CN",
            "capability": "link_only",
            "currency": "CNY",
            "updated_at": now,
            "url": trip_url,
            "note": "中文含税与廉航行李额核验",
        })

        # 4. 飞猪 Fliggy
        fliggy_params: dict[str, Any] = {}
        if orig:
            fliggy_params["depCity"] = orig
        if dest:
            fliggy_params["arrCity"] = dest
        if dep:
            fliggy_params["depDate"] = dep
        if ret:
            fliggy_params["arrDate"] = ret
        fliggy_url = "https://sjipiao.fliggy.com/flight_search_result.htm"
        if fliggy_params:
            fliggy_url += "?" + urlencode(fliggy_params)
        links.append({
            "adapter": "fliggy",
            "name": "飞猪 Fliggy",
            "region": "CN",
            "capability": "link_only",
            "currency": "CNY",
            "updated_at": now,
            "url": fliggy_url,
            "note": "航司旗舰店官方直出价与活动券核验",
        })
    else:
        # Solo extreme backpacker hotel/hostel search links (default lowest price first)
        # 1. Hostelworld
        hw_params: dict[str, Any] = {"guests": pax}
        if dest:
            hw_params["q"] = dest
        if ci:
            hw_params["dateFrom"] = ci
        if co:
            hw_params["dateTo"] = co
        links.append({
            "adapter": "hostelworld",
            "name": "Hostelworld",
            "region": "global",
            "capability": "link_only",
            "currency": "",
            "updated_at": now,
            "url": "https://www.hostelworld.com/s?" + urlencode(hw_params),
            "note": "单人青旅床位与胶囊旅馆首选（核对到店城市税）",
        })

        # 2. Booking.com
        bk_params: dict[str, Any] = {"group_adults": pax, "no_rooms": 1, "order": "price"}
        if dest:
            bk_params["ss"] = dest
        if ci:
            bk_params["checkin"] = ci
        if co:
            bk_params["checkout"] = co
        links.append({
            "adapter": "booking",
            "name": "Booking.com",
            "region": "global",
            "capability": "link_only",
            "currency": "",
            "updated_at": now,
            "url": "https://www.booking.com/searchresults.zh-cn.html?" + urlencode(bk_params),
            "note": "按低价排序，清晰标明税费与免费取消死线",
        })

        # 3. Agoda
        ag_params: dict[str, Any] = {"adults": pax, "rooms": 1, "sort": "priceLowToHigh"}
        if dest:
            ag_params["textToSearch"] = dest
        if ci:
            ag_params["checkIn"] = ci
        if co:
            ag_params["checkOut"] = co
        links.append({
            "adapter": "agoda",
            "name": "Agoda",
            "region": "global",
            "capability": "link_only",
            "currency": "",
            "updated_at": now,
            "url": "https://www.agoda.com/search?" + urlencode(ag_params),
            "note": "亚洲青旅/胶囊/平价商务酒店常有底价（务必切含税总价）",
        })

        # 4. Trip.com / 携程
        tr_params: dict[str, Any] = {"adult": pax, "crn": 1, "sort": "price"}
        if dest:
            tr_params["keyword"] = dest
        if ci:
            tr_params["checkin"] = ci
        if co:
            tr_params["checkout"] = co
        links.append({
            "adapter": "trip_com",
            "name": "Trip.com / 携程",
            "region": "CN",
            "capability": "link_only",
            "currency": "CNY",
            "updated_at": now,
            "url": "https://www.trip.com/hotels/list?" + urlencode(tr_params),
            "note": "人民币含税结算，对比青旅与平价酒店总价",
        })

        # 5. 飞猪 Fliggy
        fh_params: dict[str, Any] = {}
        if dest:
            fh_params["keywords"] = dest
        if ci:
            fh_params["checkIn"] = ci
        if co:
            fh_params["checkOut"] = co
        fh_url = "https://hotel.fliggy.com/hotel_list3.htm"
        if fh_params:
            fh_url += "?" + urlencode(fh_params)
        links.append({
            "adapter": "fliggy",
            "name": "飞猪 Fliggy",
            "region": "CN",
            "capability": "link_only",
            "currency": "CNY",
            "updated_at": now,
            "url": fh_url,
            "note": "中文平台平价宾馆与胶囊券后实付核验",
        })

    return {
        "mode": m,
        "capability": "link_only",
        "updated_at": now,
        "query": {
            "origin": orig,
            "destination": dest,
            "depart_date": dep,
            "return_date": ret,
            "checkin": ci,
            "checkout": co,
            "guests": pax,
        },
        "links": links,
    }


_ISO_CURR_RE = re.compile(r"^[A-Z]{3}$")


def _extract_reported_currency(entry: Any, fallback: str = "") -> str:
    cand = ""
    if isinstance(entry, dict):
        for k in ("currency", "currency_code", "price_currency"):
            v = entry.get(k)
            if isinstance(v, str) and v.strip():
                cand = v.strip().upper()
                break
    else:
        for attr in ("currency", "currency_code", "price_currency"):
            v = getattr(entry, attr, None)
            if hasattr(v, "value"):
                v = v.value
            if isinstance(v, str) and v.strip():
                cand = v.strip().upper()
                break
    if not cand and fallback:
        cand = str(fallback).strip().upper()
    return cand if _ISO_CURR_RE.fullmatch(cand) else ""


def _airport_code(value: Any) -> str:
    """Extract an IATA-like code from a response field (str / enum / dict); '' when absent."""
    if value is None:
        return ""
    if isinstance(value, dict):
        value = value.get("code") or value.get("iata") or value.get("id") or ""
    elif not isinstance(value, str):
        value = getattr(value, "name", None) or getattr(value, "value", None) or ""
    text = str(value or "").strip().upper()
    if "." in text:  # e.g. "Airport.PVG"
        text = text.rsplit(".", 1)[-1]
    return text


def _parse_fli_results(
    raw_items: Any,
    *,
    origin: str,
    destination: str,
    currency: str,
    fetched_at: str,
    max_results: int,
    response_currency: str = "",
) -> list[dict[str, Any]]:
    offers: list[dict[str, Any]] = []
    if not isinstance(raw_items, list):
        return offers
    for idx, entry in enumerate(raw_items[: max(1, max_results)]):
        if isinstance(entry, dict):
            price = entry.get("price")
            duration = entry.get("duration") or entry.get("duration_min")
            legs = entry.get("legs") or []
            stops = entry.get("stops", max(0, len(legs) - 1) if legs else 0)
            first_leg = legs[0] if legs and isinstance(legs[0], dict) else {}
            last_leg = legs[-1] if legs and isinstance(legs[-1], dict) else first_leg
            airline = str(entry.get("airline") or first_leg.get("airline") or "").strip()
            flight_no = str(entry.get("flight_no") or first_leg.get("flight_number") or "").strip()
            dep_local = str(entry.get("depart_local") or first_leg.get("departure_datetime") or "").strip()
            arr_local = str(entry.get("arrive_local") or last_leg.get("arrival_datetime") or "").strip()
            resp_origin = _airport_code(
                entry.get("origin") or first_leg.get("departure_airport") or first_leg.get("origin")
            )
            resp_dest = _airport_code(
                entry.get("destination") or last_leg.get("arrival_airport") or last_leg.get("destination")
            )
            resp_return = str(entry.get("return_date") or entry.get("return_depart_local") or "").strip()
            resp_bag = entry.get("baggage_policy") or "unknown"
        else:
            # Handle fli Python FlightResult dataclass/object attributes safely
            price = getattr(entry, "price", None)
            duration = getattr(entry, "duration", None)
            legs = getattr(entry, "legs", None) or []
            stops = getattr(entry, "stops", max(0, len(legs) - 1) if legs else 0)
            first_leg = legs[0] if legs else None
            last_leg = legs[-1] if legs else first_leg
            airline = str(getattr(first_leg, "airline", "") or "").strip()
            flight_no = str(getattr(first_leg, "flight_number", "") or "").strip()
            dep_dt = getattr(first_leg, "departure_datetime", "")
            arr_dt = getattr(last_leg, "arrival_datetime", "")
            dep_local = dep_dt.isoformat() if hasattr(dep_dt, "isoformat") else str(dep_dt or "")
            arr_local = arr_dt.isoformat() if hasattr(arr_dt, "isoformat") else str(arr_dt or "")
            resp_origin = _airport_code(getattr(first_leg, "departure_airport", None))
            resp_dest = _airport_code(getattr(last_leg, "arrival_airport", None))
            resp_return = ""
            resp_bag = "unknown"

        if price is None:
            continue
        try:
            price_num = _parse_non_negative_amount(float(price), f"fli[{idx}].price")
        except Exception:
            continue

        dur_min = None
        if isinstance(duration, (int, float)) and duration > 0:
            dur_min = int(round(duration))

        reported_curr = _extract_reported_currency(entry, response_currency)
        curr_unverified = not bool(reported_curr)
        eff_curr = reported_curr if reported_curr else "UNKNOWN"
        notes = (
            "fli 响应未声明结算币种（currency_unverified），已排除出最低总价与自动降价告警"
            if curr_unverified
            else ""
        )

        offers.append({
            "adapter": "fli",
            "capability": "live_quote",
            "region": "global",
            "currency": eff_curr,
            "currency_unverified": curr_unverified,
            "requested_currency": currency.upper(),
            "fetched_at": fetched_at,
            "airline": airline or "Google Flights 航司",
            "flight_no": flight_no,
            # v5: route evidence comes from the RESPONSE only; the request is kept separately
            "origin": resp_origin,
            "destination": resp_dest,
            "requested_origin": origin.upper(),
            "requested_destination": destination.upper(),
            "depart_local": dep_local,
            "arrive_local": arr_local,
            "return_date": resp_return,
            "duration_min": dur_min,
            "stops": int(stops or 0),
            "baggage_policy": resp_bag,
            "baggage_detail": "Google Flights 实时价，购票前请核对随身/手提行李政策",
            "checked_bag_needed": False,
            "fees": {
                "base_fare": {"amount": price_num, "status": "extra"},
                "taxes_fees": {"amount": 0.0, "status": "included"},
                "extra_bag_fee": {"amount": None, "status": "unknown"},
            },
            "notes": notes,
        })
    return offers


def fetch_live_fli_offers(
    *,
    origin: str,
    destination: str,
    depart_date: str,
    return_date: str = "",
    currency: str = "CNY",
    max_results: int = 5,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Optional keyless Google Flights adapter via `fli` package or CLI.

    Always returns a structured dict {ok, adapter, capability, region, currency,
    fetched_at, offers, fallback_links, error}. Gracefully degrades to link_only
    fallback when `fli` is unavailable, offline, or returns an error — never crashes.
    """
    fetched_at = _utc_now_iso()
    orig = str(origin or "").strip().upper()
    dest = str(destination or "").strip().upper()
    dep = str(depart_date or "").strip()
    ret = str(return_date or "").strip()
    curr = str(currency or "CNY").strip().upper()

    fallback = build_search_links(
        "flight",
        origin=orig,
        destination=dest,
        depart_date=dep,
        return_date=ret,
    )["links"]

    if not orig or not dest or not dep:
        return {
            "ok": False,
            "adapter": "fli",
            "capability": "link_only",
            "region": "global",
            "currency": curr,
            "fetched_at": fetched_at,
            "offers": [],
            "fallback_links": fallback,
            "error": "缺少 origin / destination / depart_date，无法发起 fli 实时查价，已提供公开直链。",
        }

    has_pkg = importlib.util.find_spec("fli") is not None
    fli_bin = shutil.which("fli")
    if not has_pkg and not fli_bin:
        return {
            "ok": False,
            "adapter": "fli",
            "capability": "link_only",
            "region": "global",
            "currency": curr,
            "fetched_at": fetched_at,
            "offers": [],
            "fallback_links": fallback,
            "error": "未检测到可选依赖 fli（免 Key Google Flights），已优雅降级为官方公开搜索直链。",
        }

    # Try CLI first if available (supports clean subprocess timeout on Windows)
    errors: list[str] = []
    if fli_bin:
        try:
            cmd = [fli_bin, "flights", orig, dest, dep, "--json"]
            if ret:
                cmd.extend(["--return-date", ret])
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout)
                raw_list = parsed if isinstance(parsed, list) else parsed.get("flights") or parsed.get("results") or []
                resp_curr = _extract_reported_currency(parsed) if isinstance(parsed, dict) else ""
                offers = _parse_fli_results(
                    raw_list,
                    origin=orig,
                    destination=dest,
                    currency=curr,
                    fetched_at=fetched_at,
                    max_results=max_results,
                    response_currency=resp_curr,
                )
                if offers:
                    any_unverified = any(o.get("currency_unverified") for o in offers)
                    return {
                        "ok": True,
                        "adapter": "fli",
                        "capability": "live_quote",
                        "region": "global",
                        "currency": "UNKNOWN" if any_unverified else offers[0]["currency"],
                        "currency_unverified": any_unverified,
                        "fetched_at": fetched_at,
                        "offers": offers,
                        "fallback_links": fallback,
                        "error": "",
                    }
                errors.append("fli CLI 返回为空结果")
            else:
                errors.append((proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()[:200])
        except Exception as exc:
            errors.append(f"fli CLI 异常：{exc}")

    # Fallback to Python fli package if importable
    if has_pkg:
        try:
            from fli.models import Airport, FlightSearchFilters, FlightSegment, PassengerInfo  # type: ignore
            from fli.search import SearchFlights  # type: ignore

            dep_airport = getattr(Airport, orig)
            arr_airport = getattr(Airport, dest)
            segments = [FlightSegment(departure_airport=[[dep_airport, 0]], arrival_airport=[[arr_airport, 0]], travel_date=dep)]
            if ret:
                segments.append(FlightSegment(departure_airport=[[arr_airport, 0]], arrival_airport=[[dep_airport, 0]], travel_date=ret))
            filters = FlightSearchFilters(passenger_info=PassengerInfo(adults=1), flight_segments=segments)
            results = SearchFlights().search(filters)
            offers = _parse_fli_results(
                list(results or []),
                origin=orig,
                destination=dest,
                currency=curr,
                fetched_at=fetched_at,
                max_results=max_results,
            )
            if offers:
                any_unverified = any(o.get("currency_unverified") for o in offers)
                return {
                    "ok": True,
                    "adapter": "fli",
                    "capability": "live_quote",
                    "region": "global",
                    "currency": "UNKNOWN" if any_unverified else offers[0]["currency"],
                    "currency_unverified": any_unverified,
                    "fetched_at": fetched_at,
                    "offers": offers,
                    "fallback_links": fallback,
                    "error": "",
                }
            errors.append("fli Python API 返回为空结果")
        except Exception as exc:
            errors.append(f"fli Python API 异常：{exc}")

    return {
        "ok": False,
        "adapter": "fli",
        "capability": "link_only",
        "region": "global",
        "currency": curr,
        "fetched_at": fetched_at,
        "offers": [],
        "fallback_links": fallback,
        "error": "；".join(errors) or "fli 实时查询不可用，已降级为官方公开直链。",
    }


# ---------------------------------------------------------------------------
# v4.0 Solo price watches (quotes.json watches[], protected by .quotes.lock)
# ---------------------------------------------------------------------------

WATCH_STATUSES: tuple[str, ...] = ("active", "expired", "paused")
WATCH_MAX_OBSERVATIONS = 200
WATCH_BACKOFF_BASE_MIN = 30
WATCH_BACKOFF_MAX_MIN = 720
WATCH_DEFAULT_CRON = "17 */6 * * *"
_WATCH_QUERY_KEYS: dict[str, tuple[str, ...]] = {
    "flight": ("origin", "destination", "depart_date", "return_date", "cabin", "include_checked_bag"),
    "hotel": ("destination", "area", "checkin", "checkout", "property_type", "guests"),
}


def _watch_now(now: datetime | str | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        parsed = _parse_iso_datetime(now)
        if parsed is None:
            raise ValueError(f"无法解析 now 时间：{now!r}")
        now = parsed
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now


def _watch_tz(name: str) -> ZoneInfo | timezone:
    try:
        return ZoneInfo(str(name or "Asia/Shanghai"))
    except Exception:
        return timezone.utc


def _canonical_watch_query(mode: str, query: dict[str, Any] | None) -> dict[str, Any]:
    q = dict(query or {})
    out: dict[str, Any] = {}
    for k in sorted(q):
        v = q[k]
        if isinstance(v, str):
            v = v.strip()
            if k in ("origin", "destination") and mode == "flight":
                v = v.upper()
            if k == "adapter":
                v = v.lower()
        if v in (None, ""):
            continue
        out[k] = v
    return out


def _watch_fingerprint(mode: str, currency: str, query: dict[str, Any]) -> str:
    payload = json.dumps({"mode": mode, "currency": currency, "query": query}, ensure_ascii=False, sort_keys=True)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _parse_positive_price(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} 必须为正数，收到：{value!r}")
    num = float(value)
    if math.isnan(num) or math.isinf(num) or num <= 0:
        raise ValueError(f"{field_name} 必须为正的有限数：{value!r}")
    return round(num, 2)


def add_watch(
    trip_dir: str | Path,
    *,
    mode: str,
    target_price: float | int | None,
    currency: str = "CNY",
    expires_on: str = "",
    drop_pct: float | int | None = None,
    query: dict[str, Any] | None = None,
    timezone_name: str = "Asia/Shanghai",
    label: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Register a solo price watch inside quotes.json (never touches trip.json).

    Only `live_quote` adapters are watchable: link_only / manual adapters can never
    produce a trustworthy price series, so they are rejected up-front.
    Identical terms (same terms_fingerprint) are idempotent and return the existing watch.
    """
    m = str(mode or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"mode 必须为 {MODES} 之一，收到：{mode!r}")
    target = None if target_price in (None, "") else _parse_positive_price(target_price, "target_price")
    drop = None
    if drop_pct not in (None, ""):
        if isinstance(drop_pct, bool) or not isinstance(drop_pct, (int, float)) or not (0 < float(drop_pct) < 100):
            raise ValueError(f"drop_pct 必须在 (0, 100) 区间内，收到：{drop_pct!r}")
        drop = round(float(drop_pct), 2)
    if target is None and drop is None:
        raise ValueError("必须至少提供 target_price 或 drop_pct 之一。")
    curr = str(currency or "CNY").strip().upper()
    exp = str(expires_on or "").strip()
    if exp:
        try:
            date.fromisoformat(exp[:10])
        except ValueError as exc:
            raise ValueError(f"expires_on 必须为 YYYY-MM-DD：{expires_on!r}") from exc
        exp = exp[:10]
    tz_name = str(timezone_name or "Asia/Shanghai").strip()
    try:
        ZoneInfo(tz_name)
    except Exception as exc:
        raise ValueError(f"timezone_name 无效：{timezone_name!r}") from exc

    q = _canonical_watch_query(m, query)
    adapter = str(q.get("adapter") or ("fli" if m == "flight" else "")).strip().lower()
    if not adapter:
        raise ValueError("住宿降价监控需在 query.adapter 指定一个 live_quote 适配器（内置注册表暂无免 Key 住宿实时源）。")
    q["adapter"] = adapter
    reg = ADAPTER_REGISTRY.get(adapter, {})
    capability = _validate_capability(q.get("capability"), default=reg.get("capability", "live_quote"))
    if capability != "live_quote":
        raise ValueError(
            f"适配器 {adapter!r} 能力为 {capability!r}：降价监控仅接受 live_quote 实时源，"
            "link_only/manual 永不生成价格历史。"
        )
    if reg and m not in reg.get("modes", ()):
        raise ValueError(f"适配器 {adapter!r} 不支持 {m} 模式。")
    q.pop("capability", None)
    fingerprint = _watch_fingerprint(m, curr, q)
    watch_id = "wch_" + fingerprint.split(":", 1)[1][:12]

    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)

    def _build_or_update(data: dict[str, Any]) -> tuple[dict[str, Any], str]:
        watches = data.setdefault("watches", [])
        existing = next((w for w in watches if w.get("watch_id") == watch_id), None)
        now_iso = _utc_now_iso()
        if existing is not None:
            # Same terms: refresh thresholds/expiry only, keep observations & alert history intact.
            existing.update({
                "target_price": target,
                "drop_pct": drop,
                "expires_on": exp,
                "timezone": tz_name,
                "label": str(label or existing.get("label") or "").strip(),
                "updated_at": now_iso,
            })
            if existing.get("status") != "active" and not _watch_is_expired(existing, datetime.now(timezone.utc)):
                existing["status"] = "active"
            return copy.deepcopy(existing), now_iso
        watch = {
            "watch_id": watch_id,
            "mode": m,
            "label": str(label or "").strip(),
            "adapter": adapter,
            "capability": capability,
            "query": q,
            "currency": curr,
            "target_price": target,
            "drop_pct": drop,
            "baseline_price": None,
            "expires_on": exp,
            "timezone": tz_name,
            "terms_fingerprint": fingerprint,
            "status": "active",
            "created_at": now_iso,
            "updated_at": now_iso,
            "last_checked_at": "",
            "last_success_at": "",
            "last_error": "",
            "consecutive_failures": 0,
            "backoff_minutes": 0,
            "next_run_after": "",
            "last_price": None,
            "best_price": None,
            "observations": [],
            "alert_history": [],
        }
        watches.append(watch)
        return copy.deepcopy(watch), now_iso

    if dry_run:
        data = _read_quotes_unlocked(base)
        result, _ = _build_or_update(data)
        return result

    with _quotes_lock(base):
        data = _read_quotes_unlocked(base)
        result, now_iso = _build_or_update(data)
        data["updated_at"] = now_iso
        _atomic_write_json(path, data)
    return result


def list_watches(trip_dir: str | Path) -> list[dict[str, Any]]:
    """Return all watches stored in quotes.json (read-only; never creates files)."""
    return [copy.deepcopy(w) for w in (_read_quotes_unlocked(trip_dir).get("watches") or [])]


def _watch_travel_date(watch: dict[str, Any]) -> date | None:
    q = watch.get("query") or {}
    raw = q.get("depart_date") if watch.get("mode") == "flight" else q.get("checkin")
    try:
        return date.fromisoformat(str(raw or "")[:10]) if raw else None
    except ValueError:
        return None


def _watch_is_expired(watch: dict[str, Any], now_utc: datetime) -> str:
    """Return a non-empty reason when the watch is past expires_on or past its travel date."""
    local_today = now_utc.astimezone(_watch_tz(str(watch.get("timezone") or ""))).date()
    exp = str(watch.get("expires_on") or "").strip()
    if exp:
        try:
            if local_today > date.fromisoformat(exp[:10]):
                return f"已过监控截止日 {exp}"
        except ValueError:
            pass
    travel = _watch_travel_date(watch)
    if travel is not None and local_today > travel:
        return f"出行日期 {travel.isoformat()} 已过"
    return ""


def _default_watch_fetcher(watch: dict[str, Any]) -> dict[str, Any]:
    q = watch.get("query") or {}
    if watch.get("mode") == "flight" and watch.get("adapter") == "fli":
        return fetch_live_fli_offers(
            origin=str(q.get("origin") or ""),
            destination=str(q.get("destination") or ""),
            depart_date=str(q.get("depart_date") or ""),
            return_date=str(q.get("return_date") or ""),
            currency=str(watch.get("currency") or "CNY"),
        )
    return {
        "ok": False,
        "capability": "live_quote",
        "offers": [],
        "error": f"适配器 {watch.get('adapter')!r} 暂无内置免 Key 实时抓取实现，请通过 fetcher 注入。",
    }


def _norm_place(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _place_matches(want: Any, got: Any) -> bool:
    w, g = _norm_place(want), _norm_place(got)
    if not w or not g:
        return False
    if w == g:
        return True
    # "Tokyo" vs "Tokyo, Japan": compare comma-separated components exactly (never substrings)
    return w in [p.strip() for p in g.split(",")] or g in [p.strip() for p in w.split(",")]


def _iso_day(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) >= 10:
        try:
            return date.fromisoformat(text[:10]).isoformat()
        except ValueError:
            return ""
    return ""


def watch_offer_mismatch(watch: dict[str, Any], raw: dict[str, Any], norm: dict[str, Any]) -> str:
    """Return '' when the RESPONSE evidence itself matches the watched conditions, else a reason.

    Request fields are never used to fill response gaps: a missing response field is a reject.
    """
    q = watch.get("query") or {}
    mode = watch.get("mode")
    if mode == "flight":
        want_o = str(q.get("origin") or "").strip().upper()
        want_d = str(q.get("destination") or "").strip().upper()
        got_o = str(norm.get("origin") or "").strip().upper()
        got_d = str(norm.get("destination") or "").strip().upper()
        if not got_o or not got_d:
            return "missing_route_evidence"
        if (want_o and got_o != want_o) or (want_d and got_d != want_d):
            return "route_mismatch"
        want_dep = _iso_day(q.get("depart_date"))
        got_dep = _iso_day(norm.get("depart_local"))
        if want_dep:
            if not got_dep:
                return "missing_date_evidence"
            if got_dep != want_dep:
                return "date_mismatch"
        want_ret = _iso_day(q.get("return_date"))
        got_ret = _iso_day(raw.get("return_date") or raw.get("return_depart_local"))
        if want_ret and not got_ret:
            return "missing_return_date_evidence"
        if got_ret != want_ret:
            return "return_date_mismatch"
        want_bag = bool(q.get("include_checked_bag", False))
        # A carry-on watch must not ingest a price that bundles a checked bag. (A checked-bag
        # watch is already guarded by the fee model: unknown bag fee => ignored_unknown.)
        if bool(raw.get("checked_bag_needed", False)) and not want_bag:
            return "baggage_mismatch"
        if q.get("baggage_policy"):
            try:
                want_pol = normalize_baggage_policy(q.get("baggage_policy"))[0]
            except ValueError:
                want_pol = "unknown"
            if norm.get("baggage_policy") in ("", None, "unknown"):
                return "missing_baggage_evidence"
            if norm.get("baggage_policy") != want_pol:
                return "baggage_mismatch"
        if q.get("cabin"):
            got_cabin = str(raw.get("cabin") or "").strip().lower()
            if not got_cabin:
                return "missing_cabin_evidence"
            if got_cabin != str(q.get("cabin")).strip().lower():
                return "cabin_mismatch"
        return ""
    # hotel
    want_dest = q.get("destination")
    got_dest = norm.get("destination")
    if want_dest:
        if not str(got_dest or "").strip():
            return "missing_destination_evidence"
        if not _place_matches(want_dest, got_dest):
            return "destination_mismatch"
    want_ci, want_co = _iso_day(q.get("checkin")), _iso_day(q.get("checkout"))
    got_ci, got_co = _iso_day(raw.get("checkin")), _iso_day(raw.get("checkout"))
    if (want_ci or want_co) and (not got_ci or not got_co):
        return "missing_date_evidence"
    if (want_ci and got_ci != want_ci) or (want_co and got_co != want_co):
        return "date_mismatch"
    if want_ci and want_co:
        want_nights = (date.fromisoformat(want_co) - date.fromisoformat(want_ci)).days
        if int(norm.get("nights") or 0) != want_nights:
            return "nights_mismatch"
    if q.get("area"):
        if not str(raw.get("area") or "").strip():
            return "missing_area_evidence"
        if not _place_matches(q.get("area"), raw.get("area")):
            return "area_mismatch"
    if q.get("property_type"):
        if not raw.get("property_type"):
            return "missing_property_type_evidence"
        try:
            want_pt = normalize_property_type(q.get("property_type"))[0]
        except ValueError:
            want_pt = str(q.get("property_type"))
        if norm.get("property_type") != want_pt:
            return "property_type_mismatch"
    if q.get("guests") not in (None, ""):
        if raw.get("guests") in (None, ""):
            return "missing_guests_evidence"
        try:
            if int(raw.get("guests")) != int(q.get("guests")):
                return "guests_mismatch"
        except (TypeError, ValueError):
            return "guests_mismatch"
    return ""


def hotel_effective_price(item: dict[str, Any], *, overnight_mode: bool | None = None) -> dict[str, Any]:
    """Unified hotel eligibility & effective comparison price used by BOTH ranking and watch.

    - When ``item`` declares ``overnight`` (or ``overnight_mode=True``), comparison uses
      ``overnight_total_cash`` (lodging + whole-stay transit, never multiplied per night).
    - ``checkin_risk == "impossible"`` is ALWAYS ineligible (never cheapest, never watch alert).
    - Any unknown core fee or unknown overnight transit fee makes the offer ineligible.
    """
    has_overnight = isinstance(item.get("overnight"), dict)
    use_overnight = has_overnight if overnight_mode is None else bool(overnight_mode)
    work = item
    if has_overnight and "overnight_total_cash" not in work:
        work = dict(item)
        work.update(compute_overnight(work))
    impossible = work.get("checkin_risk") == "impossible"
    if use_overnight:
        if has_overnight:
            cmp_total = work.get("overnight_total_cash")
            cmp_known = float(work.get("overnight_known_cash_total") or 0.0)
            cmp_unknown = bool(work.get("overnight_has_unknown"))
        else:
            cmp_total = None
            cmp_known = float(work.get("known_cash_total") or 0.0)
            cmp_unknown = True
    else:
        cmp_total = work.get("total_cash")
        cmp_known = float(work.get("known_cash_total") or 0.0)
        cmp_unknown = bool(work.get("has_unknown_core_fee"))
    eligible = (not impossible) and (not cmp_unknown) and (cmp_total is not None)
    return {
        "eligible": eligible,
        "effective_price": float(cmp_total) if cmp_total is not None else None,
        "known_total": cmp_known,
        "has_unknown": cmp_unknown,
        "impossible": impossible,
        "overnight_used": use_overnight,
        "checkin_risk": work.get("checkin_risk"),
    }


def evaluate_watch_offers(watch: dict[str, Any], offers: list[Any]) -> dict[str, Any]:
    """Pick the cheapest same-condition live quote using the SAME eligibility & effective price as ranking.

    Returns {price, offer, raw, eligible, ignored_unknown, rejected, reject_reasons}.
    """
    mode = watch.get("mode")
    curr = str(watch.get("currency") or "CNY").upper()
    want_bag = bool((watch.get("query") or {}).get("include_checked_bag", False))
    best: tuple[float, dict[str, Any], dict[str, Any]] | None = None
    eligible = 0
    ignored_unknown = 0
    reasons: dict[str, int] = {}

    def _reject(reason: str) -> None:
        reasons[reason] = reasons.get(reason, 0) + 1

    # Normalize hotel candidates up front so overnight_mode matches rank_hotel_offers when any offer declares overnight.
    parsed_candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    seen: set[str] = set()
    for raw in offers or []:
        if not isinstance(raw, dict):
            continue
        cap = str(raw.get("capability") or watch.get("capability") or "live_quote").strip().lower()
        if cap != "live_quote":
            continue  # link_only / manual results never enter watch price history
        try:
            norm = _normalize_flight_offer(raw, seen) if mode == "flight" else _normalize_hotel_offer(raw, seen)
        except ValueError:
            _reject("invalid_offer")
            continue
        seen.add(norm["observation_id"])
        if norm.get("currency_unverified") or str(norm.get("currency") or "").upper() != curr:
            continue
        mismatch = watch_offer_mismatch(watch, raw, norm)
        if mismatch:
            _reject(mismatch)
            continue
        parsed_candidates.append((raw, norm))

    bound_basis = str(watch.get("pricing_basis") or "").strip().lower()
    if mode == "hotel" and bound_basis not in ("overnight_total", "room_total"):
        q_obj = watch.get("query") if isinstance(watch.get("query"), dict) else {}
        if watch.get("overnight_mode") or q_obj.get("overnight_mode"):
            bound_basis = "overnight_total"
        else:
            for prev_obs in watch.get("observations") or []:
                if isinstance(prev_obs, dict):
                    pb = str(prev_obs.get("pricing_basis") or "").strip().lower()
                    if pb in ("overnight_total", "room_total"):
                        bound_basis = pb
                        break

    if mode == "hotel":
        if bound_basis == "overnight_total":
            hotel_overnight_mode = True
        elif bound_basis == "room_total":
            hotel_overnight_mode = False
        else:
            hotel_overnight_mode = any(isinstance(norm.get("overnight"), dict) for _, norm in parsed_candidates)
        effective_basis = "overnight_total" if hotel_overnight_mode else "room_total"
    else:
        hotel_overnight_mode = False
        effective_basis = "flight_total_with_bag" if want_bag else "flight_total"

    for raw, norm in parsed_candidates:
        if mode == "flight":
            total, _known, has_unknown, _f = _compute_flight_totals(
                norm["fees"], include_checked_bag=want_bag or bool(norm.get("checked_bag_needed"))
            )
            if has_unknown or total is None:
                ignored_unknown += 1
                continue
        else:
            if hotel_overnight_mode and not isinstance(norm.get("overnight"), dict):
                _reject("missing_overnight")
                continue
            if isinstance(norm.get("overnight"), dict):
                norm.update(compute_overnight(norm))
            eff = hotel_effective_price(norm, overnight_mode=hotel_overnight_mode)
            if eff["impossible"]:
                _reject("checkin_impossible")
                continue
            if eff["has_unknown"] or eff["effective_price"] is None:
                ignored_unknown += 1
                continue
            total = eff["effective_price"]
        eligible += 1
        if best is None or total < best[0]:
            best = (float(total), norm, raw)
    return {
        "price": round(best[0], 2) if best else None,
        "offer": best[1] if best else None,
        "raw": best[2] if best else None,
        "eligible": eligible,
        "ignored_unknown": ignored_unknown,
        "rejected": sum(reasons.values()),
        "reject_reasons": reasons,
        "pricing_basis": effective_basis,
    }


def _cheapest_watch_price(watch: dict[str, Any], offers: list[Any]) -> tuple[float | None, dict[str, Any] | None, int, int]:
    """Back-compat wrapper: (price, offer, eligible_count, ignored_unknown)."""
    r = evaluate_watch_offers(watch, offers)
    return r["price"], r["offer"], r["eligible"], r["ignored_unknown"]


def _watch_alert_key(watch_id: str, price: float, local_day: date) -> str:
    raw = f"{watch_id}|{int(round(price))}|{local_day.isoformat()}"
    return "alt_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _evaluate_watch_fetch(watch: dict[str, Any], fetched: Any, now_utc: datetime) -> dict[str, Any]:
    """Pure evaluation of one fetch result -> patch for the stored watch."""
    now_iso = now_utc.isoformat(timespec="seconds")
    outcome: dict[str, Any] = {"watch_id": watch["watch_id"], "checked_at": now_iso, "alert": None, "deduped": False}
    ok = isinstance(fetched, dict) and bool(fetched.get("ok"))
    fetched_cap = str((fetched or {}).get("capability") or "live_quote").lower() if isinstance(fetched, dict) else ""
    if ok and fetched_cap != "live_quote":
        ok = False
        err = "适配器降级为 link_only，未产生可信实时价，本次不记录任何价格点。"
    else:
        err = "" if ok else str((fetched or {}).get("error") if isinstance(fetched, dict) else "fetcher 返回无效结果") or "抓取失败"

    if not ok:
        failures = int(watch.get("consecutive_failures") or 0) + 1
        backoff = min(WATCH_BACKOFF_BASE_MIN * (2 ** (failures - 1)), WATCH_BACKOFF_MAX_MIN)
        outcome.update(
            status="error",
            patch={
                "last_checked_at": now_iso,
                "last_error": err,
                "consecutive_failures": failures,
                "backoff_minutes": backoff,
                "next_run_after": (now_utc + timedelta(minutes=backoff)).isoformat(timespec="seconds"),
            },
            error=err,
        )
        return outcome

    r = evaluate_watch_offers(watch, list(fetched.get("offers") or []))
    price, offer, raw_best = r["price"], r["offer"], r["raw"]
    is_replay = bool(fetched.get("replay")) or str(fetched.get("source_kind") or "").lower() == "replay"

    # Observation time = RESPONSE evidence (offer-level first, then payload-level). A replay never
    # gets "now" stamped on it; a live fetch without a timestamp is stamped with the check time.
    obs_dt: datetime | None = None
    for cand in (
        (raw_best or {}).get("observed_at"), (raw_best or {}).get("fetched_at"),
        fetched.get("observed_at"), fetched.get("fetched_at"),
    ):
        obs_dt = _aware_dt(cand)
        if obs_dt is not None:
            break
    if obs_dt is None and not is_replay:
        obs_dt = now_utc
    source = str(
        (raw_best or {}).get("source") or fetched.get("source")
        or (raw_best or {}).get("adapter") or fetched.get("adapter") or watch.get("adapter") or ""
    ).strip()

    base_patch: dict[str, Any] = {
        "last_checked_at": now_iso,
        "last_success_at": now_iso,
        "last_error": "",
        "consecutive_failures": 0,
        "backoff_minutes": 0,
        "next_run_after": "",
    }
    if r["eligible"] == 0 and r["rejected"] > 0:
        detail = ", ".join(f"{k}:{v}" for k, v in sorted(r["reject_reasons"].items()))
        reason = f"响应报价与监控条件不符或缺少响应证据，已拒收不入价格史（{detail}）"
        reject_patch = {
            "last_checked_at": now_iso,
            "last_rejected_at": now_iso,
            "last_reject_reasons": dict(r["reject_reasons"]),
            "last_error": reason,
        }
        outcome.update(
            status="rejected",
            patch=reject_patch,
            price=None,
            error=reason,
            rejected=r["rejected"],
            reject_reasons=dict(r["reject_reasons"]),
        )
        return outcome

    if obs_dt is None:
        reason = "回放载荷缺少带时区的 observed_at/fetched_at 证据，拒绝写入价格史（不以当前时间冒充观测时间）。"
        base_patch["last_error"] = reason
        outcome.update(status="rejected", patch=base_patch, price=None, error=reason,
                       rejected=r["rejected"], reject_reasons=dict(r["reject_reasons"]))
        return outcome
    obs_iso = obs_dt.isoformat(timespec="seconds")

    prev_success = str(watch.get("last_success_at") or "")
    gap_min = None
    if prev_success:
        prev_dt = _parse_iso_datetime(prev_success)
        if prev_dt is not None:
            if prev_dt.tzinfo is None:
                prev_dt = prev_dt.replace(tzinfo=timezone.utc)
            gap_min = int((now_utc - prev_dt).total_seconds() // 60)
    observation: dict[str, Any] = {
        "observed_at": obs_iso,
        "checked_at": now_iso,
        "fetched_at": obs_iso,
        "source": source,
        "replay": is_replay,
        "price": price,
        "currency": watch.get("currency"),
        "pricing_basis": str(r.get("pricing_basis") or ""),
        "eligible_candidates": r["eligible"],
        "ignored_unknown_fee": r["ignored_unknown"],
        "rejected_mismatch": r["rejected"],
        "reject_reasons": r["reject_reasons"],
        "offer_label": "",
        "gap_minutes_since_last_success": gap_min,
    }
    if offer is not None:
        if watch.get("mode") == "flight":
            observation["offer_label"] = " ".join(p for p in (offer.get("airline"), offer.get("flight_no"), offer.get("depart_local")) if p)
            observation["baggage_badge"] = offer.get("baggage_badge")
        else:
            observation["offer_label"] = f"{offer.get('name')} ({offer.get('property_type_badge')})"

    existing = list(watch.get("observations") or [])

    def _obs_key(o: dict[str, Any]) -> tuple[str, str, Any]:
        dt = _aware_dt(o.get("observed_at"))
        return (dt.astimezone(timezone.utc).isoformat() if dt else str(o.get("observed_at") or ""),
                str(o.get("source") or ""), o.get("price"))

    new_key = _obs_key(observation)
    if any(_obs_key(o) == new_key for o in existing):
        # Same evidence replayed again: idempotent, no new history point, no new alert.
        outcome["deduped"] = True
        outcome.update(status="ok", patch=base_patch, price=price, observation=None, duplicate=True)
        return outcome

    latest_dt: datetime | None = _aware_dt(watch.get("last_observed_at"))
    for o in existing:
        dt = _aware_dt(o.get("observed_at"))
        if dt is not None and (latest_dt is None or dt > latest_dt):
            latest_dt = dt
    late = latest_dt is not None and obs_dt < latest_dt
    if late:
        observation["late_arrival"] = True

    def _sort_dt(o: dict[str, Any]) -> float:
        dt = _aware_dt(o.get("observed_at"))
        return dt.timestamp() if dt is not None else float("-inf")

    observations = sorted(existing + [observation], key=_sort_dt) if late else existing + [observation]
    patch: dict[str, Any] = dict(base_patch)
    patch["observations"] = observations[-WATCH_MAX_OBSERVATIONS:]
    if not late:
        patch["last_observed_at"] = obs_iso
    if price is not None:
        if not watch.get("pricing_basis") and r.get("pricing_basis"):
            patch["pricing_basis"] = str(r["pricing_basis"])
        best = watch.get("best_price")
        patch["best_price"] = price if best is None else min(float(best), price)
        baseline = watch.get("baseline_price")
        if baseline is None:
            patch["baseline_price"] = baseline = price
    if price is not None and not late:
        # A late-arriving older observation never overwrites the newer last_price nor alerts.
        patch["last_price"] = price
        reasons: list[str] = []
        target = watch.get("target_price")
        if target is not None and price <= float(target):
            reasons.append(f"低于目标价 {float(target):.0f} {watch.get('currency')}")
        drop = watch.get("drop_pct")
        if drop is not None and baseline and price <= float(baseline) * (1 - float(drop) / 100.0) + 1e-9:
            reasons.append(f"较基准价 {float(baseline):.0f} 下降 ≥ {float(drop):g}%")
        if reasons:
            local_day = now_utc.astimezone(_watch_tz(str(watch.get("timezone") or ""))).date()
            key = _watch_alert_key(watch["watch_id"], price, local_day)
            history = list(watch.get("alert_history") or [])
            if any(a.get("alert_key") == key for a in history):
                outcome["deduped"] = True
            else:
                alert = {
                    "alert_key": key,
                    "watch_id": watch["watch_id"],
                    "triggered_at": now_iso,
                    "observed_at": obs_iso,
                    "local_date": local_day.isoformat(),
                    "price": price,
                    "currency": watch.get("currency"),
                    "reasons": reasons,
                    "offer_label": observation["offer_label"],
                    "message": f"[降价提醒] {watch.get('label') or watch['watch_id']}：{price:.0f} {watch.get('currency')}（" + "；".join(reasons) + "）",
                }
                history.append(alert)
                patch["alert_history"] = history
                outcome["alert"] = alert
    outcome.update(
        status="ok",
        patch=patch,
        price=price,
        observation=observation,
        late_arrival=late,
        rejected=r["rejected"],
        reject_reasons=dict(r["reject_reasons"]),
    )
    return outcome


def run_watches(
    trip_dir: str | Path,
    *,
    fetcher: Any = None,
    now: datetime | str | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Evaluate active live_quote watches once (designed for Antigravity /schedule).

    - link_only / manual watches are skipped and NEVER receive price points.
    - Watches past expires_on (or past travel date) are marked expired and not fetched.
    - Backoff after failures (skipped until next_run_after unless force=True).
    - Alerts deduplicate on alert_key = watch_id + rounded price + local date bucket.
    - Missed runs are NOT backfilled: only the current observation is recorded.
    - Network fetches run outside the lock; results merge back under .quotes.lock.
    - Never touches trip.json or data_revision.
    """
    base = _resolve_trip_dir(trip_dir)
    path = quotes_path(base)
    now_utc = _watch_now(now)
    fetch = fetcher or _default_watch_fetcher
    snapshot = list_watches(base)

    results_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    to_expire: dict[str, str] = {}
    raw_fetches: dict[str, Any] = {}
    for w in snapshot:
        wid = str(w.get("watch_id") or "")
        ordered_ids.append(wid)
        status = str(w.get("status") or "active")
        if status != "active":
            results_by_id[wid] = {"watch_id": wid, "status": "skipped", "reason": f"status={status}"}
            continue
        reason = _watch_is_expired(w, now_utc)
        if reason:
            to_expire[wid] = reason
            results_by_id[wid] = {"watch_id": wid, "status": "expired", "reason": reason}
            continue
        if str(w.get("capability") or "").lower() != "live_quote":
            results_by_id[wid] = {
                "watch_id": wid,
                "status": "skipped",
                "reason": "非 live_quote 适配器（link_only/manual）不参与扫价，永不生成价格历史。",
            }
            continue
        nra = _parse_iso_datetime(str(w.get("next_run_after") or ""))
        if nra is not None and not force:
            if nra.tzinfo is None:
                nra = nra.replace(tzinfo=timezone.utc)
            if now_utc < nra:
                results_by_id[wid] = {"watch_id": wid, "status": "backoff", "reason": f"退避中，{nra.isoformat()} 后再试"}
                continue
        if dry_run:
            results_by_id[wid] = {"watch_id": wid, "status": "due"}
            continue
        try:
            fetched = fetch(copy.deepcopy(w))
        except Exception as exc:  # network/adapter failures must never crash the scheduler
            fetched = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        raw_fetches[wid] = fetched

    if dry_run:
        results = [results_by_id[wid] for wid in ordered_ids if wid in results_by_id]
        return {
            "ran_at": now_utc.isoformat(timespec="seconds"),
            "quotes_path": str(path),
            "dry_run": True,
            "evaluated": 0,
            "expired": sorted(to_expire.keys()),
            "alerts": [],
            "results": results,
            "trip_json_touched": False,
        }

    # Re-read, check alert_key uniqueness, append new alerts, and save ALL under .quotes.lock
    # before returning alerts[] so two concurrent sweeps can NEVER both emit the same alert.
    emitted_alerts: list[dict[str, Any]] = []
    evaluated_count = 0
    expired_ids: list[str] = []
    if to_expire or raw_fetches:
        with _quotes_lock(base):
            data = _read_quotes_unlocked(base)
            mutated = False
            for stored in data.get("watches") or []:
                wid = str(stored.get("watch_id") or "")
                if wid in to_expire and stored.get("status") == "active":
                    stored["status"] = "expired"
                    stored["expired_at"] = now_utc.isoformat(timespec="seconds")
                    stored["expired_reason"] = to_expire[wid]
                    expired_ids.append(wid)
                    mutated = True
                elif wid in raw_fetches:
                    if stored.get("status") != "active":
                        results_by_id[wid] = {"watch_id": wid, "status": "skipped", "reason": f"status={stored.get('status')}"}
                        continue
                    exp_now = _watch_is_expired(stored, now_utc)
                    if exp_now:
                        stored["status"] = "expired"
                        stored["expired_at"] = now_utc.isoformat(timespec="seconds")
                        stored["expired_reason"] = exp_now
                        expired_ids.append(wid)
                        results_by_id[wid] = {"watch_id": wid, "status": "expired", "reason": exp_now}
                        mutated = True
                        continue
                    out = _evaluate_watch_fetch(stored, raw_fetches[wid], now_utc)
                    patch = out["patch"]
                    stored.update(patch)
                    evaluated_count += 1
                    mutated = True
                    if out.get("alert"):
                        emitted_alerts.append(out["alert"])
                    results_by_id[wid] = {k: v for k, v in out.items() if k != "patch"}
            if mutated:
                data["updated_at"] = _utc_now_iso()
                _atomic_write_json(path, data)

    results = [results_by_id[wid] for wid in ordered_ids if wid in results_by_id]
    return {
        "ran_at": now_utc.isoformat(timespec="seconds"),
        "quotes_path": str(path),
        "evaluated": evaluated_count,
        "expired": sorted(expired_ids),
        "alerts": emitted_alerts,
        "results": results,
        "trip_json_touched": False,
    }


def _quote_powershell_arg(value: str) -> str:
    """Single-quote a PowerShell literal so `$VAR`, `$(...)`, and backticks never expand."""
    return "'" + str(value).replace("'", "''") + "'"


def _quote_posix_arg(value: str) -> str:
    """Single-quote a POSIX shell literal via shlex.quote so `$VAR` and backticks never expand."""
    return shlex.quote(str(value))


def _quote_cli_arg(value: str, *, shell: str | None = None) -> str:
    """Safely single-quote a CLI argument with zero shell variable/command expansion."""
    target = (shell or ("powershell" if os.name == "nt" else "posix")).strip().lower()
    if target in ("powershell", "pwsh", "ps"):
        return _quote_powershell_arg(value)
    return _quote_posix_arg(value)


def watch_schedule_hint(trip_path: str | Path, *, cron: str = WATCH_DEFAULT_CRON) -> dict[str, Any]:
    """Return a ready-to-paste Antigravity `/schedule` snippet for periodic `watch --run`."""
    p = Path(trip_path)
    trip_file = p if p.suffix.lower() == ".json" and p.name != QUOTES_FILENAME else _resolve_trip_dir(p) / "trip.json"
    from boundary import PROJECT_ROOT as _PROJECT_ROOT, RAW_PROJECT_ROOT as _RAW_PROJECT_ROOT

    ws_root = _RAW_PROJECT_ROOT if _RAW_PROJECT_ROOT else _PROJECT_ROOT
    try:
        rel = trip_file.resolve().relative_to(_PROJECT_ROOT.resolve())
        trip_arg = rel.as_posix()
    except ValueError:
        trip_arg = trip_file.resolve().as_posix()
    base = _resolve_trip_dir(trip_file.parent)
    watches = list_watches(base) if quotes_path(base).is_file() else []
    active = [w for w in watches if w.get("status") == "active" and w.get("capability") == "live_quote"]
    ws_arg = ws_root.as_posix()
    argv = ["pockettrip", "--workspace", ws_arg, "watch", trip_arg, "--run", "--apply"]
    command_posix = " ".join(_quote_posix_arg(tok) for tok in argv)
    command_powershell = " ".join(_quote_powershell_arg(tok) if idx in (2, 4) else tok for idx, tok in enumerate(argv))
    command = command_powershell if os.name == "nt" else command_posix
    prompt = (
        f"运行 `{command}`；若输出 alerts 非空，用一句话告诉我降价航班/住宿与价格，"
        "否则静默结束。不要下单、不要修改 trip.json。"
    )
    return {
        "cron": cron,
        "workspace": ws_arg,
        "argv": argv,
        "command": command,
        "command_posix": command_posix,
        "command_powershell": command_powershell,
        "schedule_prompt": prompt,
        "slash_command": f'/schedule "{cron}" {prompt}',
        "active_watch_count": len(active),
        "notes": [
            "默认每 6 小时（第 17 分钟错峰）扫一次；可按需改 cron。",
            "电脑休眠/断网漏跑不补造历史点，下次只记录当次真实观测。",
            "到期（expires_on 或出行日已过）自动停机；失败自动指数退避。",
        ],
    }


def summarize_quotes(
    quotes_data: dict[str, Any],
    *,
    include_checked_bag: bool = False,
) -> dict[str, Any]:
    """Return a unified read-only summary with SEPARATE flight and hotel rankings."""
    data = _normalize_quotes_store(quotes_data)
    return {
        "schema_version": data["schema_version"],
        "updated_at": data["updated_at"],
        "flight": rank_flight_offers(data, include_checked_bag=include_checked_bag),
        "hotel": rank_hotel_offers(data),
        "selections": copy.deepcopy(data["selections"]),
        "price_history_count": len(data["price_history"]),
        "adapters": copy.deepcopy(data["adapters"]),
    }
