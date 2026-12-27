"""Post-trip solo recap, personal travel archive (flights/spend/visits/cards), and guarded preferences feedback.

100% personal solo extreme backpacker archive:
- Strictly zero multi-person AA, zero 3-tier audience projection, zero PNRs/ticket numbers in ``library/``.
- ``propose_preference_updates`` is strictly read-only and returns ``prefs_sha256`` + content-addressed
  candidates ``P-<sha12>`` (hash over trip id + proposal kind + exact text).
- ``apply_preference_updates`` re-reads, verifies the baseline SHA-256, regenerates proposals and
  replaces ``preferences.md`` inside ONE file lock, appending ONLY explicitly selected ids.

v5.0 evidence rules (archive):
- Check-ins must be a trip-owned export (``trip-pack/v1``, ``trip-checkins/v1`` or a legacy dict that
  carries a matching ``trip_id``); unattributed / cross-trip check-ins are rejected.
- ``planned`` / ``checked_in`` / ``recap_confirmed`` visits and ``flown`` flights are kept apart:
  a stop check-in never marks other cities visited, ``booked`` never implies ``flown`` and unflown
  segments never add kilometres.
- Every archive file is read strictly (corrupt => ``CorruptStateError``, file kept) and the whole
  multi-file plan is computed and validated BEFORE the first write.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from boundary import (
    PROJECT_ROOT,
    assert_exact_file_target,
    assert_library_path,
    library_write_lock,
    resolve_library_root,
)
from city_cards import city_slug, plan_city_cards, sanitize_public_text
from geo_nav import _clean_city_name, haversine_km
from io_primitives import (
    CorruptStateError,
    atomic_write_json,
    atomic_write_text,
    file_write_lock,
    read_json_strict_or_missing,
    read_text_strict_or_missing,
)
from ledger import (
    CATEGORIES,
    LedgerValidationError,
    format_minor,
    ledger_path,
    load_ledger,
    parse_budget_range,
    resolve_base_currency,
    summarize_ledger,
)
from time_calc import airport_coords, parse_iso_date
from trip_identity import TripIdentityError, assert_same_trip, resolve_trip_identity

FLIGHTS_ARCHIVE_SCHEMA = "solo-flights-archive/v1"
SPEND_ARCHIVE_SCHEMA = "solo-spend-archive/v1"
VISITS_ARCHIVE_SCHEMA = "solo-visits-archive/v1"
RECAP_SCHEMA = "solo-trip-recap/v1"
CHECKINS_SCHEMA = "trip-checkins/v1"
TRIP_PACK_SCHEMA = "trip-pack/v1"
FLOWN_STATUSES = ("flown", "landed", "completed")
PREFS_LOCK_NAME = ".preferences.lock"
_PROPOSAL_ID_RE = re.compile(r"^P-[0-9a-f]{12}$")


class BaselineConflictError(ValueError):
    """Raised when preferences.md baseline SHA-256 is missing or has drifted since proposal."""


class UnknownProposalError(BaselineConflictError):
    """Raised when a selected preference proposal ID is unknown or stale (maps to CLI exit 6)."""


class CheckinOwnershipError(TripIdentityError):
    """Check-in export is unattributed or belongs to another trip."""


def _resolve_trip_id(trip: dict[str, Any]) -> str:
    return resolve_trip_identity(trip).trip_id


def _atomic_write_text(path: Path, text: str, *, newline: str = "\n") -> None:
    atomic_write_text(path, text, newline=newline)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload)


# ---------------------------------------------------------------------------
# Check-in evidence (strict, trip-owned)
# ---------------------------------------------------------------------------

def _norm_stop_name(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return " ".join(str(value).strip().lower().split())


def _stop_index(trip: dict[str, Any]) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, list[tuple[str, str]]]]:
    """``(day_id, stop_id) -> stop`` plus ``legacy key -> [(day_id, stop_id)]`` for old boolean exports."""
    by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    legacy: dict[str, list[tuple[str, str]]] = {}
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        did = str(day.get("day_id") or f"d{d_idx}")
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict) or stop.get("name") in (None, "") or isinstance(stop.get("name"), bool) or not str(stop.get("name")).strip():
                continue
            sid = str(stop.get("stop_id") or stop.get("id") or f"{did}-s{s_idx:02d}")
            pair = (did, sid)
            by_pair[pair] = stop
            for key in {sid, f"d{d_idx}-s{s_idx:02d}"}:
                legacy.setdefault(key, [])
                if pair not in legacy[key]:
                    legacy[key].append(pair)
    return by_pair, legacy


def _valid_instant(value: Any) -> str:
    """Return the ISO instant if it is offset-aware ISO-8601, else ``""``."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return text if dt.tzinfo is not None else ""


def parse_checkins(checkins_data: Any, trip: dict[str, Any], *, trip_dir: str | Path | None = None) -> dict[str, Any]:
    """Normalize a phone check-in export into per-entity evidence for THIS trip.

    Accepted (all must carry a ``trip_id`` that belongs to ``trip``):

    * ``trip-pack/v1`` (``checkins: [{day_id, stop_id, state, visited_at?}]``);
    * ``{"schema": "trip-checkins/v1", "trip_id", "checkins": [...]}``;
    * legacy dicts with ``trip_id`` plus ``checked_stop_ids`` / ``stops`` / flat ``{"d1-s01": true}``
      (no time is ever fabricated for boolean check-ins).

    Unattributed data (bare lists, dicts without ``trip_id``) and other trips raise
    ``CheckinOwnershipError``.  Entities that do not match the trip are returned in ``rejected``
    and never archived.  Returns ``{"has_checkins", "evidence": {(day_id, stop_id): {...}},
    "rejected": [...], "trip_id"}``.
    """
    identity = resolve_trip_identity(trip, trip_dir)
    if checkins_data is None:
        return {"has_checkins": False, "evidence": {}, "rejected": [], "trip_id": identity.trip_id}
    if not isinstance(checkins_data, dict):
        raise CheckinOwnershipError("打卡数据缺少 trip_id 归属（裸列表不再接受），请从本行程手册重新导出回家包。")
    claimed = checkins_data.get("trip_id")
    try:
        assert_same_trip(identity, claimed, context="打卡数据")
    except TripIdentityError as exc:
        raise CheckinOwnershipError(str(exc)) from None

    by_pair, legacy = _stop_index(trip)
    evidence: dict[tuple[str, str], dict[str, str]] = {}
    rejected: list[dict[str, str]] = []
    conflicted: set[tuple[str, str]] = set()

    def _put(pair: tuple[str, str], state: str, visited_at: str) -> None:
        rec = {"state": state, "visited_at": visited_at if state == "visited" else ""}
        prior = evidence.get(pair)
        if prior is not None and prior != rec:
            if prior["state"] == rec["state"]:
                # Same state, keep the explicit timestamp if one side lacks it
                if not prior["visited_at"]:
                    evidence[pair] = rec
                elif rec["visited_at"] and rec["visited_at"] != prior["visited_at"]:
                    conflicted.add(pair)
                return
            conflicted.add(pair)
            return
        evidence[pair] = rec

    schema = str(checkins_data.get("schema") or "").strip()
    if schema in (TRIP_PACK_SCHEMA, CHECKINS_SCHEMA) or isinstance(checkins_data.get("checkins"), list):
        rows = checkins_data.get("checkins")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise ValueError("checkins 必须是数组。")
        raw_pack_rev = checkins_data.get("data_revision")
        pack_rev = raw_pack_rev if isinstance(raw_pack_rev, int) and not isinstance(raw_pack_rev, bool) else None
        raw_trip_rev = trip.get("data_revision")
        eff_trip_rev = raw_trip_rev if isinstance(raw_trip_rev, int) and not isinstance(raw_trip_rev, bool) else 1
        for idx, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                rejected.append({"index": str(idx), "reason": "打卡记录必须是对象"})
                continue
            did = str(row.get("day_id") or "").strip()
            sid = str(row.get("stop_id") or "").strip()
            state = str(row.get("state") or "").strip()
            if state not in ("visited", "skipped"):
                rejected.append({"day_id": did, "stop_id": sid, "reason": f"state 只允许 visited/skipped（当前 {state!r}）"})
                continue
            stop_obj = by_pair.get((did, sid))
            if stop_obj is None:
                rejected.append({"day_id": did, "stop_id": sid, "reason": "在当前行程中找不到该 day_id + stop_id，拒绝自动归档"})
                continue
            raw_row_rev = row.get("data_revision")
            eff_row_rev = raw_row_rev if isinstance(raw_row_rev, int) and not isinstance(raw_row_rev, bool) else pack_rev
            if schema == TRIP_PACK_SCHEMA and eff_row_rev is not None and eff_row_rev != eff_trip_rev:
                supplied_sid = str(stop_obj.get("stop_id") or stop_obj.get("id") or "").strip()
                is_explicit = bool(getattr(stop_obj, "_explicit_stop_id", stop_obj.get("_explicit_stop_id", bool(supplied_sid))))
                if not is_explicit:
                    expected_names = {
                        n for n in (_norm_stop_name(stop_obj.get("name")), _norm_stop_name(stop_obj.get("local"))) if n
                    }
                    cand_names = [
                        n for n in (
                            _norm_stop_name(row.get("name")),
                            _norm_stop_name(row.get("stop_name")),
                            _norm_stop_name(row.get("local")),
                        ) if n
                    ]
                    if not (expected_names and any(n in expected_names for n in cand_names)):
                        rejected.append({
                            "day_id": did,
                            "stop_id": sid,
                            "reason": "data_revision 已变化且该站点仅存在派生位置 ID，名称未核对一致，拒绝按位置误匹配",
                        })
                        continue
            raw_at = row.get("visited_at")
            visited_at = _valid_instant(raw_at) if state == "visited" else ""
            if state == "visited" and raw_at not in (None, "") and not visited_at:
                rejected.append({"day_id": did, "stop_id": sid, "reason": "visited_at 必须是带时区偏移的 ISO-8601 时刻"})
                continue
            _put((did, sid), state, visited_at)
    else:
        keys: dict[str, bool] = {}
        if isinstance(checkins_data.get("checked_stop_ids"), list):
            keys = {str(x).strip(): True for x in checkins_data["checked_stop_ids"] if str(x).strip()}
        elif isinstance(checkins_data.get("stops"), dict):
            keys = {str(k).strip(): bool(v) for k, v in checkins_data["stops"].items() if str(k).strip()}
        elif isinstance(checkins_data.get("stops"), list):
            keys = {str(x).strip(): True for x in checkins_data["stops"] if str(x).strip()}
        else:
            skip = {"meals", "shop", "theme", "schema", "trip_id", "exported_at", "data_revision"}
            keys = {str(k).strip(): bool(v) for k, v in checkins_data.items() if k not in skip and str(k).strip()}
        for key, done in keys.items():
            pairs = legacy.get(key) or []
            if len(pairs) != 1:
                reason = "在当前行程中找不到该站点" if not pairs else "旧格式站点 ID 跨日重复，无法确定属于哪一天"
                rejected.append({"stop_id": key, "reason": reason})
                continue
            if done:
                _put(pairs[0], "visited", "")
            # Legacy ``false`` means "not ticked" (unknown), never an explicit skip.

    for pair in conflicted:
        evidence.pop(pair, None)
        rejected.append({"day_id": pair[0], "stop_id": pair[1], "reason": "同一站点存在互相矛盾的打卡记录"})

    return {"has_checkins": True, "evidence": evidence, "rejected": rejected, "trip_id": identity.trip_id}


def _infer_best_bed(trip: dict[str, Any]) -> str:
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict) and str(s.get("name") or "").strip()]
    if stays:
        # Prefer actual overnight lodging over departure/transit note
        real_stays = [
            s for s in stays
            if not any(k in str(s.get("name") or "") for k in ("直赴", "候机", "无住宿"))
        ]
        chosen = real_stays[0] if real_stays else stays[0]
        bits = [
            sanitize_public_text(chosen.get("name"), max_len=100),
            sanitize_public_text(chosen.get("status") or chosen.get("price_note") or chosen.get("price"), max_len=60),
            sanitize_public_text(chosen.get("location"), max_len=80),
        ]
        return " · ".join(b for b in bits if b)
    hotels = [h for h in (trip.get("hotels") or []) if isinstance(h, dict) and str(h.get("name") or "").strip()]
    if hotels:
        h = hotels[0]
        return " · ".join(
            b for b in (
                sanitize_public_text(h.get("name"), max_len=100),
                sanitize_public_text(h.get("price"), max_len=60),
            ) if b
        )
    return "暂无住宿记录"


def _infer_transit_pitfall(trip: dict[str, Any], skipped_stops: list[dict[str, Any]]) -> str:
    keywords = ("停运", "末班", "晚点", "折返", "换乘", "堵车", "排队", "关闭", "夜间")
    for raw in trip.get("assumptions") or []:
        if isinstance(raw, dict):
            item = sanitize_public_text(raw.get("item") or raw.get("title"), max_len=140)
            if any(k in item for k in keywords):
                return item
        elif isinstance(raw, str):
            item = sanitize_public_text(raw, max_len=140)
            if any(k in item for k in keywords):
                return item
    for day in trip.get("days") or []:
        if not isinstance(day, dict):
            continue
        for note in day.get("notes") or []:
            txt = sanitize_public_text(note, max_len=140)
            if any(k in txt for k in keywords):
                return txt
    if skipped_stops:
        names = "、".join(s["name"] for s in skipped_stops[:3])
        return f"当日节奏偏紧，跳过 {len(skipped_stops)} 站（{names}），下次同片区预留换乘缓冲"
    return "全程按计划顺畅衔接，暂无显著交通踩坑"


def _infer_over_budget_category(
    ledger_summary: dict[str, Any] | None,
    budget_info: dict[str, Any],
    base_currency: str,
) -> tuple[str, str]:
    if not isinstance(ledger_summary, dict):
        return "", "未导入个人实付账本，暂无法核算实际超支分类"
    by_cat = ledger_summary.get("by_category") or {}
    if not isinstance(by_cat, dict) or not by_cat:
        return "", "个人账本暂无实付明细"
    ranked = sorted(
        (
            (cat, int((bucket or {}).get("net_base_minor") or 0))
            for cat, bucket in by_cat.items()
            if isinstance(bucket, dict)
        ),
        key=lambda kv: kv[1],
        reverse=True,
    )
    if not ranked or ranked[0][1] <= 0:
        return "", "个人账本净支出为 0"
    top_cat, top_minor = ranked[0]
    net_minor = int(ledger_summary.get("net_base_minor") or 0)
    bmax = budget_info.get("max_minor")
    bcur = str(budget_info.get("currency") or "").strip().upper()
    if not (isinstance(bmax, int) and bmax > 0):
        return top_cat, f"最高支出分类为「{top_cat}」（{format_minor(top_minor, base_currency)}；行程未设明确预算上限，预算状态未知）"
    if bcur and bcur != base_currency:
        return (
            top_cat,
            f"最高支出分类为「{top_cat}」（{format_minor(top_minor, base_currency)}；"
            f"预算币种 {bcur} 与账本本币 {base_currency} 不一致且无换算汇率，暂无法判定是否超支）",
        )
    if net_minor > bmax:
        over = net_minor - bmax
        return top_cat, f"总净支出超预算上限 {format_minor(over, base_currency)}；主力支出为「{top_cat}」（{format_minor(top_minor, base_currency)}）"
    return top_cat, f"最高支出分类为「{top_cat}」（{format_minor(top_minor, base_currency)}，整体在预算内）"


def _public_by_category(raw_by_cat: dict[str, Any] | None) -> dict[str, dict[str, int]]:
    """Restrict archived/public spend breakdown to standard categories (fold custom names into 其他)."""
    allowed = set(CATEGORIES)
    out: dict[str, dict[str, int]] = {}
    for cat, bucket in (raw_by_cat or {}).items():
        if not isinstance(bucket, dict):
            continue
        key = cat if cat in allowed else "其他"
        dst = out.setdefault(key, {"spent_base_minor": 0, "refunded_base_minor": 0, "net_base_minor": 0})
        dst["spent_base_minor"] += int(bucket.get("spent_base_minor") or 0)
        dst["refunded_base_minor"] += int(bucket.get("refunded_base_minor") or 0)
        dst["net_base_minor"] += int(bucket.get("net_base_minor") or 0)
    return out


def _assert_ledger_summary_ownership(
    trip: dict[str, Any],
    ledger_summary: dict[str, Any] | None,
    *,
    trip_dir: str | Path | None = None,
) -> None:
    """Reject a pre-summarized ledger that belongs to another trip (P0-C1)."""
    if not isinstance(ledger_summary, dict):
        return
    led_tid = str(ledger_summary.get("trip_id") or "").strip()
    if not led_tid:
        return
    ident = resolve_trip_identity(trip, trip_dir)
    if not ident.accepts(led_tid):
        raise LedgerValidationError(
            f"账本汇总行程 ID（{led_tid}）与当前行程（{ident.trip_id}）不匹配，拒绝跨行程归档。"
        )


def build_trip_recap(
    trip: dict[str, Any],
    *,
    trip_dir: str | Path | None = None,
    checkins_data: Any = None,
    ledger_summary: dict[str, Any] | None = None,
    takeaways: dict[str, Any] | list[str] | None = None,
    recap_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Build structured post-trip solo recap comparing plan vs check-ins and budget vs real spend."""
    if not isinstance(trip, dict):
        raise ValueError("trip 必须是 JSON 对象。")
    trip_id = _resolve_trip_id(trip)
    title = sanitize_public_text(trip.get("title") or "未命名行程", max_len=140)
    destination = _clean_city_name(str(trip.get("destination") or ""))
    region = sanitize_public_text(trip.get("region") or "", max_len=80)

    # Auto-load read-only ledger summary from trip_dir if caller did not supply one
    eff_ledger = ledger_summary
    if eff_ledger is not None:
        _assert_ledger_summary_ownership(trip, eff_ledger, trip_dir=trip_dir)
    elif trip_dir is not None:
        lpath = ledger_path(trip_dir)
        if lpath.is_file():
            eff_ledger = summarize_ledger(
                load_ledger(trip_dir, expected_trip_id=trip_id, trip=trip),
                trip=trip,
                expected_trip_id=trip_id,
                trip_dir=trip_dir,
            )

    chk = parse_checkins(checkins_data, trip, trip_dir=trip_dir)
    has_checkins: bool = chk["has_checkins"]
    evidence: dict[tuple[str, str], dict[str, str]] = chk["evidence"]
    rejected_checkins: list[dict[str, str]] = chk["rejected"]

    days = [d for d in (trip.get("days") or []) if isinstance(d, dict)]
    iso_dates: list[str] = []
    cities_ordered: list[str] = []
    day_summaries: list[dict[str, Any]] = []
    visited_stops: list[dict[str, Any]] = []
    skipped_stops: list[dict[str, Any]] = []
    unknown_stops: list[dict[str, Any]] = []
    total_planned_stops = 0
    mandatory_stops = 0
    optional_stops = 0
    city_stop_counts: dict[str, dict[str, Any]] = {}

    for d_idx, day in enumerate(days, 1):
        did = str(day.get("day_id") or f"d{d_idx}")
        d_raw = str(day.get("date") or "")
        parsed_d = parse_iso_date(d_raw)
        if parsed_d:
            iso_dates.append(parsed_d.isoformat())
        c_name = _clean_city_name(str(day.get("city") or destination or "未知城市"))
        if c_name and c_name not in cities_ordered:
            cities_ordered.append(c_name)
        c_slug = city_slug(c_name)
        c_rec = city_stop_counts.setdefault(
            c_slug,
            {"city": c_name, "city_slug": c_slug, "stops_planned": 0, "stops_visited": 0, "visited_stop_keys": []},
        )

        d_planned = 0
        d_visited = 0
        d_skipped: list[str] = []
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if not isinstance(stop, dict) or not str(stop.get("name") or "").strip():
                continue
            sid = str(stop.get("stop_id") or stop.get("id") or f"{did}-s{s_idx:02d}")
            sname = sanitize_public_text(stop.get("name"), max_len=120)
            is_opt = bool(stop.get("optional"))
            total_planned_stops += 1
            d_planned += 1
            c_rec["stops_planned"] += 1
            if is_opt:
                optional_stops += 1
            else:
                mandatory_stops += 1

            stop_entry: dict[str, Any] = {
                "day_id": did,
                "stop_id": sid,
                "name": sname,
                "city": c_name,
                "optional": is_opt,
            }
            if has_checkins:
                rec = evidence.get((did, sid))
                if rec and rec["state"] == "visited":
                    d_visited += 1
                    c_rec["stops_visited"] += 1
                    skey = f"{did}/{sid}"
                    if skey not in c_rec["visited_stop_keys"]:
                        c_rec["visited_stop_keys"].append(skey)
                    if rec.get("visited_at"):
                        stop_entry["visited_at"] = rec["visited_at"]
                    visited_stops.append(stop_entry)
                elif rec and rec["state"] == "skipped":
                    d_skipped.append(sname)
                    skipped_stops.append(stop_entry)
                else:
                    unknown_stops.append(stop_entry)

        day_summaries.append({
            "day_id": did,
            "date": parsed_d.isoformat() if parsed_d else d_raw,
            "city": c_name,
            "planned_stops": d_planned,
            "visited_stops": d_visited if has_checkins else None,
            "skipped_stop_names": d_skipped,
        })

    if not cities_ordered and destination:
        cities_ordered.append(destination)
        c_slug = city_slug(destination)
        city_stop_counts.setdefault(
            c_slug,
            {"city": destination, "city_slug": c_slug, "stops_planned": 0, "stops_visited": 0, "visited_stop_keys": []},
        )

    # Budget vs real ledger (custom category names folded into 其他 to avoid PII leakage)
    base_currency = (
        str((eff_ledger or {}).get("base_currency") or "").upper()
        or resolve_base_currency(trip)
    )
    budget_info = parse_budget_range(trip)
    has_ledger = isinstance(eff_ledger, dict) and int(eff_ledger.get("events_count") or 0) > 0
    spent_minor = int((eff_ledger or {}).get("spent_base_minor") or 0)
    refunded_minor = int((eff_ledger or {}).get("refunded_base_minor") or 0)
    net_minor = int((eff_ledger or {}).get("net_base_minor") or (spent_minor - refunded_minor))
    by_category = _public_by_category((eff_ledger or {}).get("by_category"))
    days_count = max(1, len(days))
    daily_avg_minor = round(net_minor / days_count) if net_minor > 0 else 0

    bmax = budget_info.get("max_minor")
    bmin = budget_info.get("min_minor")
    bcur = str(budget_info.get("currency") or "").strip().upper()
    variance_vs_max: int | None = None
    used_pct: float | None = None
    budget_status = "unknown"
    if has_ledger and isinstance(bmax, int) and bmax > 0 and (not bcur or bcur == base_currency):
        variance_vs_max = net_minor - bmax
        used_pct = round(net_minor * 100.0 / bmax, 1)
        budget_status = "exceeded" if net_minor > bmax else "within"

    spend_section = {
        "has_ledger": has_ledger,
        "base_currency": base_currency,
        "budget_raw": budget_info.get("raw") or "",
        "budget_currency": budget_info.get("currency") or "",
        "budget_status": budget_status,
        "budget_min_minor": bmin,
        "budget_max_minor": bmax,
        "spent_base_minor": spent_minor,
        "refunded_base_minor": refunded_minor,
        "net_base_minor": net_minor,
        "spent_display": format_minor(spent_minor, base_currency),
        "refunded_display": format_minor(refunded_minor, base_currency),
        "net_display": format_minor(net_minor, base_currency),
        "daily_avg_net_minor": daily_avg_minor,
        "daily_avg_display": format_minor(daily_avg_minor, base_currency),
        "variance_vs_max_minor": variance_vs_max,
        "used_pct": used_pct,
        "by_category": by_category,
        "events_count": int((eff_ledger or {}).get("events_count") or 0),
    }

    # Top-3 Solo Takeaways
    user_tk: dict[str, Any] = {}
    extra_notes: list[str] = []
    if isinstance(takeaways, dict):
        user_tk = takeaways
        raw_notes = takeaways.get("notes")
        if isinstance(raw_notes, list):
            extra_notes = [sanitize_public_text(n, max_len=200) for n in raw_notes if str(n or "").strip()]
        elif isinstance(raw_notes, str) and raw_notes.strip():
            extra_notes = [sanitize_public_text(raw_notes, max_len=200)]
    elif isinstance(takeaways, list):
        extra_notes = [sanitize_public_text(n, max_len=200) for n in takeaways if str(n or "").strip()]

    sanitized_ledger_for_infer = (
        {"by_category": by_category, "net_base_minor": net_minor} if has_ledger else None
    )
    top_cat_name, inferred_over_msg = _infer_over_budget_category(sanitized_ledger_for_infer, budget_info, base_currency)
    best_bed = sanitize_public_text(user_tk.get("best_bed"), max_len=200) or _infer_best_bed(trip)
    transit_pitfall = sanitize_public_text(user_tk.get("transit_pitfall"), max_len=200) or _infer_transit_pitfall(trip, skipped_stops)
    over_budget_cat = sanitize_public_text(user_tk.get("over_budget_category"), max_len=200) or inferred_over_msg

    # Confirm flag: explicit kwarg wins; otherwise True when takeaways were explicitly supplied
    is_confirmed = bool(recap_confirmed) if recap_confirmed is not None else bool(user_tk or extra_notes)

    completion_pct = (
        round(len(visited_stops) * 100.0 / total_planned_stops, 1)
        if (has_checkins and total_planned_stops > 0)
        else None
    )

    return {
        "schema": RECAP_SCHEMA,
        "trip_id": trip_id,
        "title": title,
        "destination": destination or (cities_ordered[0] if cities_ordered else ""),
        "region": region,
        "cities": cities_ordered,
        "city_stats": list(city_stop_counts.values()),
        "start_date": min(iso_dates) if iso_dates else "",
        "end_date": max(iso_dates) if iso_dates else "",
        "days_count": len(days),
        "plan_vs_actual": {
            "has_checkins": has_checkins,
            "planned_days": len(days),
            "planned_stops": total_planned_stops,
            "mandatory_stops": mandatory_stops,
            "optional_stops": optional_stops,
            "visited_count": len(visited_stops) if has_checkins else None,
            "skipped_count": len(skipped_stops) if has_checkins else None,
            "unknown_count": len(unknown_stops) if has_checkins else None,
            "completion_pct": completion_pct,
            "visited_stops": visited_stops,
            "skipped_stops": skipped_stops,
            "rejected_checkins": rejected_checkins,
            "days": day_summaries,
        },
        "spend": spend_section,
        "top_spend_category": top_cat_name,
        "top_takeaways": {
            "best_bed": best_bed,
            "transit_pitfall": transit_pitfall,
            "over_budget_category": over_budget_cat,
            "notes": extra_notes,
        },
        "recap_confirmed": is_confirmed,
    }


def render_recap_markdown(recap: dict[str, Any]) -> str:
    """Render a crisp Chinese solo post-trip Markdown recap."""
    title = recap.get("title") or "旅后复盘"
    tid = recap.get("trip_id") or ""
    start_d = recap.get("start_date") or "TBD"
    end_d = recap.get("end_date") or start_d
    date_span = f"{start_d} ～ {end_d}" if end_d != start_d else start_d
    cities = " → ".join(recap.get("cities") or []) or recap.get("destination") or "未标明"
    pva = recap.get("plan_vs_actual") or {}
    spend = recap.get("spend") or {}
    tk = recap.get("top_takeaways") or {}

    lines = [
        f"# 旅后复盘：{title}",
        "",
        f"- **行程 ID**：`{tid}`",
        f"- **出行日期**：{date_span}（共 {recap.get('days_count', 0)} 天）",
        f"- **途径城市**：{cities}",
        "",
        "## 计划 vs 实际执行",
    ]
    if pva.get("has_checkins"):
        unk = pva.get("unknown_count") or 0
        unk_part = f"，未记录 **{unk}** 站" if unk else ""
        lines.append(
            f"- **完成度**：已打卡 **{pva.get('visited_count', 0)} / {pva.get('planned_stops', 0)}** 站"
            f"（{pva.get('completion_pct', 0)}%），跳过 **{pva.get('skipped_count', 0)}** 站{unk_part}"
        )
        skipped = pva.get("skipped_stops") or []
        if skipped:
            lines.append("- **未去 / 跳过站点**：" + "、".join(f"{s['name']}（{s['day_id']}）" for s in skipped))
    else:
        lines.append(
            f"- **计划规模**：共 {pva.get('planned_stops', 0)} 站"
            f"（核心 {pva.get('mandatory_stops', 0)} 站 / 非必去备选 {pva.get('optional_stops', 0)} 站）；暂未导入手机端打卡记录。"
        )

    lines.extend(["", "## 预算 vs 个人实付"])
    if spend.get("has_ledger"):
        base = spend.get("base_currency") or "CNY"
        budget_part = ""
        if spend.get("used_pct") is not None:
            budget_part = f"（占预算上限 {spend['used_pct']}%）"
        lines.append(
            f"- **净支出**：**{spend.get('net_display')}**{budget_part}"
            f" · 实付 {spend.get('spent_display')} · 退款 {spend.get('refunded_display')}"
            f" · 日均 {spend.get('daily_avg_display')}"
        )
        by_cat = _public_by_category(spend.get("by_category"))
        if by_cat:
            lines.extend(["", "| 分类 | 净支出 | 实付 | 退款 |", "|---|---:|---:|---:|"])
            for cat, bucket in sorted(by_cat.items(), key=lambda kv: int((kv[1] or {}).get("net_base_minor") or 0), reverse=True):
                lines.append(
                    f"| {cat} | {format_minor(int(bucket.get('net_base_minor') or 0), base)} "
                    f"| {format_minor(int(bucket.get('spent_base_minor') or 0), base)} "
                    f"| {format_minor(int(bucket.get('refunded_base_minor') or 0), base)} |"
                )
    else:
        lines.append(f"- 预算参考：{spend.get('budget_raw') or '未填写'}（暂无个人账本实付事件）")

    lines.extend([
        "",
        "## Top-3 单人复盘心得",
        f"1. **落脚与床位（Best Bed）**：{tk.get('best_bed') or '—'}",
        f"2. **交通与动线踩坑（Transit Pitfall）**：{tk.get('transit_pitfall') or '—'}",
        f"3. **支出与超支分类（Budget Focus）**：{tk.get('over_budget_category') or '—'}",
    ])
    for extra in tk.get("notes") or []:
        lines.append(f"- 补充笔记：{extra}")

    day_rows = pva.get("days") or []
    if day_rows:
        lines.extend(["", "## 逐日回顾"])
        for d in day_rows:
            vis_str = f"，打卡 {d['visited_stops']}/{d['planned_stops']}" if d.get("visited_stops") is not None else f"，计划 {d['planned_stops']} 站"
            skip_str = f"（跳站：{'、'.join(d['skipped_stop_names'])}）" if d.get("skipped_stop_names") else ""
            lines.append(f"- **{d['day_id']} · {d['date']} · {d['city']}**：{vis_str.lstrip('，')}{skip_str}")

    return "\n".join(lines).rstrip() + "\n"


def _flight_dep_date(flt: dict[str, Any]) -> str:
    for raw in (flt.get("dep_date"), flt.get("dep_local")):
        txt = str(raw or "").strip()
        if len(txt) >= 10:
            d = parse_iso_date(txt[:10])
            if d:
                return d.isoformat()
    return ""


def _is_flown_row(row: dict[str, Any]) -> bool:
    if isinstance(row.get("flown"), bool):
        return row["flown"]
    return str(row.get("status") or "").strip().lower() in FLOWN_STATUSES


def _flight_route_snapshot(
    dep_iata: str,
    arr_iata: str,
    dep_date: str,
    flight_no: str,
) -> dict[str, str]:
    return {
        "origin": str(dep_iata or "").strip().upper(),
        "destination": str(arr_iata or "").strip().upper(),
        "dep_date": str(dep_date or "").strip(),
        "flight_no": str(flight_no or "").strip().upper(),
    }


def _prior_flight_snapshot(row: dict[str, Any]) -> dict[str, str]:
    snap = row.get("flown_route_snapshot")
    if isinstance(snap, dict):
        return _flight_route_snapshot(
            snap.get("origin") or snap.get("dep_iata") or row.get("dep_iata") or "",
            snap.get("destination") or snap.get("arr_iata") or row.get("arr_iata") or "",
            snap.get("dep_date") or row.get("dep_date") or "",
            snap.get("flight_no") or row.get("flight_no") or "",
        )
    return _flight_route_snapshot(
        row.get("dep_iata") or "",
        row.get("arr_iata") or "",
        row.get("dep_date") or "",
        row.get("flight_no") or "",
    )


def _sanitize_flight_record(
    trip_id: str,
    flt: dict[str, Any],
    idx: int,
    *,
    flown_ids: set[str] | None = None,
    flown_snapshot: dict[str, str] | None = None,
    prior_row: dict[str, Any] | None = None,
    revoke_flown_ids: set[str] | None = None,
) -> dict[str, Any]:
    dep_iata = str(flt.get("dep_iata") or "").strip().upper()
    arr_iata = str(flt.get("arr_iata") or "").strip().upper()
    planned_km: float | None = None
    c1 = airport_coords(dep_iata) if dep_iata else None
    c2 = airport_coords(arr_iata) if arr_iata else None
    if c1 and c2:
        planned_km = round(haversine_km(c1[0], c1[1], c2[0], c2[1]), 1)
    flight_id = str(flt.get("flight_id") or flt.get("id") or "").strip() or f"flt-{idx:02d}"
    flight_no = sanitize_public_text(flt.get("flight_no"), max_len=24).upper()
    dep_date = _flight_dep_date(flt)
    route_snap = _flight_route_snapshot(dep_iata, arr_iata, dep_date, flight_no)
    raw_status = sanitize_public_text(flt.get("status") or "planned", max_len=24).lower()
    explicit_revoke = bool(
        raw_status in ("cancelled", "canceled")
        or (revoke_flown_ids and flight_id in revoke_flown_ids)
    )
    # P0-D: bind BOTH prior flown inheritance AND incoming snapshot confirmations to the exact route snapshot!
    incoming_confirmed = bool(flown_ids and flight_id in flown_ids)
    if incoming_confirmed and flown_snapshot is not None:
        in_snap = _flight_route_snapshot(
            flown_snapshot.get("origin") or flown_snapshot.get("dep_iata") or "",
            flown_snapshot.get("destination") or flown_snapshot.get("arr_iata") or "",
            flown_snapshot.get("dep_date") or "",
            flown_snapshot.get("flight_no") or "",
        )
        if in_snap != route_snap:
            incoming_confirmed = False
    prior_snap_matches = bool(
        prior_row is not None
        and _is_flown_row(prior_row)
        and _prior_flight_snapshot(prior_row) == route_snap
    )
    is_flown = (not explicit_revoke) and bool(
        incoming_confirmed
        or raw_status in FLOWN_STATUSES
        or prior_snap_matches
    )
    eff_km = planned_km if is_flown else None
    if is_flown and eff_km is None and prior_snap_matches and prior_row and isinstance(prior_row.get("distance_km"), (int, float)):
        eff_km = float(prior_row["distance_km"])
    return {
        "trip_id": trip_id,
        "flight_id": flight_id,
        "carrier": sanitize_public_text(flt.get("carrier"), max_len=40),
        "flight_no": flight_no,
        "dep_iata": dep_iata,
        "arr_iata": arr_iata,
        "dep_date": dep_date,
        "status": "flown" if is_flown else raw_status,
        "flown": is_flown,
        "flown_route_snapshot": route_snap if is_flown else None,
        "distance_km": eff_km,
        "planned_distance_km": planned_km,
    }


def _load_archive_doc(
    path: Path,
    expected_schema: str,
    list_fields: tuple[str, ...],
    *,
    key_fields_map: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """Strict archive loader (P1-07): missing -> ``{}``; corrupt / wrong schema / missing list /
    malformed record / duplicate key -> ``CorruptStateError`` (file untouched)."""
    doc = read_json_strict_or_missing(path, default_factory=None, expect_type=dict)
    if doc is None:
        return {}
    schema = doc.get("schema")
    if schema not in (None, expected_schema):
        raise CorruptStateError(
            f"档案文件版本未知：{path.name}（期望 {expected_schema}，实际 {schema!r}；原文件已保留）",
            path=path,
            reason="unknown_schema",
        )
    kmap = key_fields_map or {}
    for field in list_fields:
        val = doc.get(field)
        if not isinstance(val, list):
            raise CorruptStateError(
                f"档案文件字段损坏：{path.name} 缺少 {field} 数组或类型错误（原文件已保留）",
                path=path,
                reason="bad_structure",
            )
        req_keys = kmap.get(field, ())
        seen: set[tuple[str, ...]] = set()
        for idx, row in enumerate(val):
            if not isinstance(row, dict):
                raise CorruptStateError(
                    f"档案文件记录损坏：{path.name} 的 {field}[{idx}] 必须是对象（原文件已保留）",
                    path=path,
                    reason="bad_record",
                )
            if req_keys:
                key_parts: list[str] = []
                for kf in req_keys:
                    kv = row.get(kf)
                    if not isinstance(kv, str) or not kv.strip():
                        raise CorruptStateError(
                            f"档案文件记录缺少主键 {kf}：{path.name} 的 {field}[{idx}]（原文件已保留）",
                            path=path,
                            reason="bad_key",
                        )
                    key_parts.append(kv.strip())
                ktup = tuple(key_parts)
                if ktup in seen:
                    raise CorruptStateError(
                        f"档案文件存在重复主键 {ktup}：{path.name} 的 {field}（原文件已保留）",
                        path=path,
                        reason="duplicate_key",
                    )
                seen.add(ktup)
    return doc


def _upsert_by_key(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    key_fn,
    sort_fn,
) -> tuple[list[dict[str, Any]], int, int, int]:
    by_key: dict[Any, dict[str, Any]] = {}
    for row in existing:
        by_key[key_fn(row)] = row
    added = updated = unchanged = 0
    for row in incoming:
        k = key_fn(row)
        prior = by_key.get(k)
        if prior is None:
            by_key[k] = row
            added += 1
        elif json.dumps(prior, ensure_ascii=False, sort_keys=True) == json.dumps(row, ensure_ascii=False, sort_keys=True):
            unchanged += 1
        else:
            by_key[k] = row
            updated += 1
    return sorted(by_key.values(), key=sort_fn), added, updated, unchanged


def _replace_trip_rows(
    existing: list[dict[str, Any]],
    trip_id: str,
    incoming: list[dict[str, Any]],
    key_fn,
    sort_fn,
) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """Replace this ``trip_id``'s rows while preserving all other trips (allows correcting stale rows)."""
    other_rows: list[dict[str, Any]] = []
    prior_map: dict[Any, dict[str, Any]] = {}
    for row in existing:
        if str(row.get("trip_id") or "") == trip_id:
            prior_map[key_fn(row)] = row
        else:
            other_rows.append(row)
    next_map: dict[Any, dict[str, Any]] = {}
    added = updated = unchanged = 0
    for row in incoming:
        k = key_fn(row)
        prior = prior_map.get(k)
        next_map[k] = row
        if prior is None:
            added += 1
        elif json.dumps(prior, ensure_ascii=False, sort_keys=True) == json.dumps(row, ensure_ascii=False, sort_keys=True):
            unchanged += 1
        else:
            updated += 1
    removed = sum(1 for k in prior_map if k not in next_map)
    merged = sorted(other_rows + list(next_map.values()), key=sort_fn)
    return merged, added, updated, unchanged, removed


def _merge_trip_visit_rows(
    existing: list[dict[str, Any]],
    trip_id: str,
    incoming: list[dict[str, Any]],
    key_fn,
    sort_fn,
) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """Per-entity merge for confirmed/checked-in visits (P0-D): missing = unknown, never wipes prior cities."""
    other_rows: list[dict[str, Any]] = []
    prior_map: dict[Any, dict[str, Any]] = {}
    for row in existing:
        if str(row.get("trip_id") or "") == trip_id:
            prior_map[key_fn(row)] = row
        else:
            other_rows.append(row)
    next_map: dict[Any, dict[str, Any]] = dict(prior_map)
    added = updated = unchanged = 0
    incoming_keys: set[Any] = set()
    for row in incoming:
        k = key_fn(row)
        incoming_keys.add(k)
        prior = prior_map.get(k)
        if prior is None:
            next_map[k] = row
            added += 1
        else:
            prior_keys = [str(x) for x in (prior.get("visited_stop_keys") or []) if str(x).strip()]
            new_keys = [str(x) for x in (row.get("visited_stop_keys") or []) if str(x).strip()]
            union_keys = sorted(set(prior_keys) | set(new_keys))
            merged = dict(row)
            merged["stops_visited"] = max(
                int(prior.get("stops_visited") or 0),
                int(row.get("stops_visited") or 0),
                len(union_keys),
            )
            if union_keys:
                merged["visited_stop_keys"] = union_keys
            next_map[k] = merged
            if json.dumps(prior, ensure_ascii=False, sort_keys=True) == json.dumps(merged, ensure_ascii=False, sort_keys=True):
                unchanged += 1
            else:
                updated += 1
    # Cities present in prior_map but omitted from a partial/older incoming pack remain intact
    unchanged += sum(1 for k in prior_map if k not in incoming_keys)
    merged_list = sorted(other_rows + list(next_map.values()), key=sort_fn)
    return merged_list, added, updated, unchanged, 0


def _plan_library_archive(
    trip: dict[str, Any],
    *,
    root: Path,
    trip_dir: str | Path | None = None,
    recap: dict[str, Any] | None = None,
    ledger_summary: dict[str, Any] | None = None,
    checkins_data: Any = None,
    takeaways: dict[str, Any] | list[str] | None = None,
    visited_date: str = "",
    recap_confirmed: bool | None = None,
    flown_flight_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    flown_flight_snapshots: dict[str, dict[str, str]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
    write_recap_md: bool = True,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Validate everything and plan EVERY file write BEFORE touching disk."""
    if not isinstance(trip, dict):
        raise ValueError("trip 必须是 JSON 对象。")
    trip_id = _resolve_trip_id(trip)
    _assert_ledger_summary_ownership(trip, ledger_summary, trip_dir=trip_dir)
    chk = parse_checkins(checkins_data, trip, trip_dir=trip_dir)
    visit_evidence = chk["evidence"]

    # Validate explicit flown_flight_ids against trip flights if given (accepting both canonical and tokenized public IDs)
    from stop_policy import safe_public_entity_token

    ident_for_flights = resolve_trip_identity(trip)
    pub_tid = ident_for_flights.public_trip_id
    legacy_tids_for_flights = list(
        dict.fromkeys(
            [
                *ident_for_flights.public_legacy_ids,
                *ident_for_flights.legacy_ids,
                *([ident_for_flights.trip_id] if ident_for_flights.trip_id and ident_for_flights.trip_id != pub_tid else []),
            ]
        )
    )
    flight_alias_to_canonical: dict[str, str] = {}
    for idx, flt in enumerate(trip.get("flights") or [], 1):
        if isinstance(flt, dict):
            cfid = str(flt.get("flight_id") or flt.get("id") or "").strip() or f"flt-{idx:02d}"
            flight_alias_to_canonical[cfid] = cfid
            pfid = safe_public_entity_token(pub_tid, cfid, fallback=f"flt-{idx:02d}", prefix="flt")
            if pfid and pfid not in flight_alias_to_canonical:
                flight_alias_to_canonical[pfid] = cfid
            for ltid in legacy_tids_for_flights:
                old_pfid = safe_public_entity_token(ltid, cfid, fallback=f"flt-{idx:02d}", prefix="flt")
                if old_pfid and old_pfid not in flight_alias_to_canonical:
                    flight_alias_to_canonical[old_pfid] = cfid
    flown_set: set[str] = set()
    if flown_flight_ids:
        for fid in flown_flight_ids:
            s = str(fid or "").strip()
            if not s:
                continue
            resolved_fid = flight_alias_to_canonical.get(s)
            if resolved_fid is None:
                raise ValueError(f"flown_flight_ids 包含当前行程中不存在的航段 ID：{s}")
            flown_set.add(resolved_fid)

    eff_recap = recap if isinstance(recap, dict) else build_trip_recap(
        trip,
        trip_dir=trip_dir,
        checkins_data=checkins_data,
        ledger_summary=ledger_summary,
        takeaways=takeaways,
        recap_confirmed=recap_confirmed,
    )
    if recap_confirmed is not None:
        eff_recap = dict(eff_recap, recap_confirmed=bool(recap_confirmed))

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    json_writes: list[tuple[Path, dict[str, Any]]] = []
    text_writes: list[tuple[Path, str]] = []

    # 1. City Cards (validate/extract + read all existing city files FIRST)
    cards_plan = plan_city_cards(
        trip,
        root=root,
        ledger_summary=ledger_summary,
        visit_evidence=visit_evidence,
        meal_choices=meal_choices,
        allow_cache=allow_cache,
        now_iso=now_iso,
    )

    # 2. flights_archive.json (only flown segments contribute distance_km; preserve prior confirmed flown!)
    flights_path = assert_library_path(root / "flights_archive.json", library_root=root, allow_cache=allow_cache)
    f_doc = _load_archive_doc(
        flights_path, FLIGHTS_ARCHIVE_SCHEMA, ("flights",), key_fields_map={"flights": ("trip_id", "flight_id")}
    )
    prior_flights_by_key = {
        (str(r["trip_id"]).strip(), str(r["flight_id"]).strip()): r
        for r in (f_doc.get("flights") or [])
    }
    raw_snap_map = flown_flight_snapshots if isinstance(flown_flight_snapshots, dict) else {}
    snap_map: dict[str, dict[str, str]] = {}
    conflicting_snap_flights: set[str] = set()
    for raw_sk, raw_sv in raw_snap_map.items():
        s_key = str(raw_sk or "").strip()
        if not s_key or not isinstance(raw_sv, dict):
            continue
        canon_sk = flight_alias_to_canonical.get(s_key, s_key)
        # Reconcile snapshots ONLY for confirmed flights in flown_set; never abort unrelated archive work.
        if canon_sk not in flown_set:
            continue
        dep_date_raw = str(raw_sv.get("dep_date") or raw_sv.get("dep_local") or "").strip()
        dep_date_val = dep_date_raw[:10] if len(dep_date_raw) >= 10 else dep_date_raw
        norm_sv = _flight_route_snapshot(
            str(raw_sv.get("origin") or raw_sv.get("dep_iata") or ""),
            str(raw_sv.get("destination") or raw_sv.get("arr_iata") or ""),
            dep_date_val,
            sanitize_public_text(raw_sv.get("flight_no"), max_len=24).upper(),
        )
        prior_sv = snap_map.get(canon_sk)
        if prior_sv is not None and prior_sv != norm_sv:
            conflicting_snap_flights.add(canon_sk)
        else:
            snap_map[canon_sk] = norm_sv
    for conf_fid in conflicting_snap_flights:
        flown_set.discard(conf_fid)
        snap_map.pop(conf_fid, None)
    incoming_flights = [
        _sanitize_flight_record(
            trip_id,
            flt,
            idx,
            flown_ids=flown_set,
            flown_snapshot=snap_map.get(
                str(flt.get("flight_id") or flt.get("id") or "").strip() or f"flt-{idx:02d}"
            ),
            prior_row=prior_flights_by_key.get(
                (trip_id, str(flt.get("flight_id") or flt.get("id") or "").strip() or f"flt-{idx:02d}")
            ),
        )
        for idx, flt in enumerate(trip.get("flights") or [], 1)
        if isinstance(flt, dict) and (flt.get("flight_no") or flt.get("dep_iata") or flt.get("arr_iata"))
    ]
    f_rows, f_add, f_upd, f_unch, f_rem = _replace_trip_rows(
        f_doc.get("flights") or [],
        trip_id,
        incoming_flights,
        key_fn=lambda r: (str(r.get("trip_id") or ""), str(r.get("flight_id") or "")),
        sort_fn=lambda r: (str(r.get("dep_date") or ""), str(r.get("trip_id") or ""), str(r.get("flight_id") or "")),
    )
    flown_count = sum(1 for r in f_rows if _is_flown_row(r))
    total_km = round(
        sum(
            float(r["distance_km"])
            for r in f_rows
            if _is_flown_row(r) and isinstance(r.get("distance_km"), (int, float))
        ),
        1,
    )
    if not f_doc or f_add or f_upd or f_rem or f_doc.get("total_distance_km") != total_km:
        json_writes.append((flights_path, {
            "schema": FLIGHTS_ARCHIVE_SCHEMA,
            "updated_at": now_iso,
            "total_flights": len(f_rows),
            "flown_flights": flown_count,
            "total_distance_km": total_km,
            "flights": f_rows,
        }))

    # 3. spend_archive.json (standard categories only; zero custom-category leakage)
    spend_path = assert_library_path(root / "spend_archive.json", library_root=root, allow_cache=allow_cache)
    s_doc = _load_archive_doc(
        spend_path, SPEND_ARCHIVE_SCHEMA, ("trips",), key_fields_map={"trips": ("trip_id",)}
    )
    sp = eff_recap.get("spend") or {}
    spend_entry = {
        "trip_id": trip_id,
        "title": eff_recap.get("title") or "",
        "destination": eff_recap.get("destination") or "",
        "start_date": eff_recap.get("start_date") or "",
        "end_date": eff_recap.get("end_date") or "",
        "days_count": int(eff_recap.get("days_count") or 0),
        "base_currency": sp.get("base_currency") or "CNY",
        "has_ledger": bool(sp.get("has_ledger")),
        "spent_base_minor": int(sp.get("spent_base_minor") or 0),
        "refunded_base_minor": int(sp.get("refunded_base_minor") or 0),
        "net_base_minor": int(sp.get("net_base_minor") or 0),
        "daily_avg_net_minor": int(sp.get("daily_avg_net_minor") or 0),
        "budget_max_minor": sp.get("budget_max_minor"),
        "by_category": _public_by_category(sp.get("by_category")),
        "events_count": int(sp.get("events_count") or 0),
    }
    s_rows, s_add, s_upd, s_unch = _upsert_by_key(
        s_doc.get("trips") or [],
        [spend_entry],
        key_fn=lambda r: str(r.get("trip_id") or ""),
        sort_fn=lambda r: (str(r.get("start_date") or ""), str(r.get("trip_id") or "")),
    )
    if not s_doc or s_add or s_upd:
        json_writes.append((spend_path, {
            "schema": SPEND_ARCHIVE_SCHEMA,
            "updated_at": now_iso,
            "trips_count": len(s_rows),
            "trips": s_rows,
        }))

    # 4. visits_archive.json (separated: planned / checked_in / recap_confirmed; P0-03 preserves
    #    existing confirmed/checked-in facts when a later plain archive supplies no new evidence!)
    visits_path = assert_library_path(root / "visits_archive.json", library_root=root, allow_cache=allow_cache)
    v_doc = _load_archive_doc(
        visits_path,
        VISITS_ARCHIVE_SCHEMA,
        ("planned", "checked_in", "recap_confirmed"),
        key_fields_map={
            "planned": ("trip_id", "city_slug"),
            "checked_in": ("trip_id", "city_slug"),
            "recap_confirmed": ("trip_id", "city_slug"),
        },
    )
    dates_pair = [d for d in (eff_recap.get("start_date"), eff_recap.get("end_date")) if d]
    is_recap_confirmed = bool(eff_recap.get("recap_confirmed") or visited_date)
    in_planned: list[dict[str, Any]] = []
    in_checked: list[dict[str, Any]] = []
    in_confirmed: list[dict[str, Any]] = []
    has_chk = bool((eff_recap.get("plan_vs_actual") or {}).get("has_checkins"))

    prior_checked_for_trip = [
        r for r in (v_doc.get("checked_in") or []) if str(r.get("trip_id") or "") == trip_id
    ]
    prior_confirmed_for_trip = [
        r for r in (v_doc.get("recap_confirmed") or []) if str(r.get("trip_id") or "") == trip_id
    ]
    prior_checked_slugs = {str(r.get("city_slug") or "") for r in prior_checked_for_trip}

    for cs in eff_recap.get("city_stats") or []:
        rec: dict[str, Any] = {
            "trip_id": trip_id,
            "city": cs["city"],
            "city_slug": cs["city_slug"],
            "destination": eff_recap.get("destination") or cs["city"],
            "region": eff_recap.get("region") or "",
            "dates": dates_pair,
            "stops_planned": int(cs.get("stops_planned") or 0),
            "stops_visited": int(cs.get("stops_visited") or 0),
        }
        vkeys = sorted({str(x) for x in (cs.get("visited_stop_keys") or []) if str(x).strip()})
        in_planned.append(rec)
        rec_with_keys = dict(rec, visited_stop_keys=vkeys) if vkeys else rec
        if has_chk and rec["stops_visited"] > 0:
            in_checked.append(rec_with_keys)
        if is_recap_confirmed:
            if has_chk:
                if rec["stops_visited"] > 0:
                    in_confirmed.append(rec_with_keys)
            elif prior_checked_slugs:
                # Never widen confirmed visits to un-visited cities when per-city check-in facts exist
                if rec["city_slug"] in prior_checked_slugs:
                    in_confirmed.append(rec_with_keys)
            else:
                in_confirmed.append(rec_with_keys)

    v_key = lambda r: (str(r.get("trip_id") or ""), str(r.get("city_slug") or ""))
    v_sort = lambda r: (str(r.get("city_slug") or ""), str(r.get("trip_id") or ""))
    p_rows, p_add, p_upd, p_unch, p_rem = _replace_trip_rows(v_doc.get("planned") or [], trip_id, in_planned, v_key, v_sort)
    if has_chk:
        c_rows, c_add, c_upd, c_unch, c_rem = _merge_trip_visit_rows(
            v_doc.get("checked_in") or [], trip_id, in_checked, v_key, v_sort
        )
    else:
        c_rows = list(v_doc.get("checked_in") or [])
        c_add = c_upd = c_rem = 0
        c_unch = len(prior_checked_for_trip)
    if is_recap_confirmed:
        r_rows, r_add, r_upd, r_unch, r_rem = _merge_trip_visit_rows(
            v_doc.get("recap_confirmed") or [], trip_id, in_confirmed, v_key, v_sort
        )
    else:
        r_rows = list(v_doc.get("recap_confirmed") or [])
        r_add = r_upd = r_rem = 0
        r_unch = len(prior_confirmed_for_trip)

    if not v_doc or p_add or p_upd or p_rem or c_add or c_upd or c_rem or r_add or r_upd or r_rem:
        json_writes.append((visits_path, {
            "schema": VISITS_ARCHIVE_SCHEMA,
            "updated_at": now_iso,
            "planned": p_rows,
            "checked_in": c_rows,
            "recap_confirmed": r_rows,
            "summary": {
                "planned_cities": sorted({str(x["city"]) for x in p_rows}),
                "checked_in_cities": sorted({str(x["city"]) for x in c_rows}),
                "recap_confirmed_cities": sorted({str(x["city"]) for x in r_rows}),
            },
        }))

    # 5. Recap Markdown (library/recaps/<trip_id>.md + optional trips/<slug>/recap.md)
    recap_lib_path_str = ""
    recap_trip_path_str = ""
    if write_recap_md:
        md_text = render_recap_markdown(eff_recap)
        safe_tid = re.sub(r"[^A-Za-z0-9._\-]+", "_", trip_id).strip("._") or "trip"
        recap_lib_path = assert_library_path(
            root / "recaps" / f"{safe_tid}.md",
            library_root=root,
            allow_cache=allow_cache,
        )
        existing_lib_md = read_text_strict_or_missing(recap_lib_path, encoding="utf-8")
        if existing_lib_md != md_text:
            text_writes.append((recap_lib_path, md_text))
        recap_lib_path_str = str(recap_lib_path)

        if trip_dir is not None:
            tdir = Path(trip_dir)
            recap_trip_path = assert_exact_file_target(
                tdir / "recap.md", tdir, "recap.md", allow_cache=allow_cache
            )
            existing_trip_md = read_text_strict_or_missing(recap_trip_path, encoding="utf-8")
            if existing_trip_md != md_text:
                text_writes.append((recap_trip_path, md_text))
            recap_trip_path_str = str(recap_trip_path)

    # Append city cards JSON writes last so every validation ran before first write
    json_writes.extend(cards_plan["writes"])

    cards_res = {
        "ok": True,
        "trip_id": cards_plan["trip_id"],
        "cities": cards_plan["cities"],
        "files": cards_plan["files"],
        "total_extracted": cards_plan["total_extracted"],
        "added": cards_plan["added"],
        "updated": cards_plan["updated"],
        "unchanged": cards_plan["unchanged"],
    }
    return {
        "trip_id": trip_id,
        "root": root,
        "json_writes": json_writes,
        "text_writes": text_writes,
        "flights_archive": {
            "path": str(flights_path),
            "added": f_add,
            "updated": f_upd,
            "unchanged": f_unch,
            "total_flights": len(f_rows),
            "flown_flights": flown_count,
            "total_distance_km": total_km,
        },
        "spend_archive": {
            "path": str(spend_path),
            "added": s_add,
            "updated": s_upd,
            "unchanged": s_unch,
            "trips_count": len(s_rows),
        },
        "visits_archive": {
            "path": str(visits_path),
            "planned_count": len(p_rows),
            "checked_in_count": len(c_rows),
            "recap_confirmed_count": len(r_rows),
            "added": p_add + c_add + r_add,
            "updated": p_upd + c_upd + r_upd,
            "unchanged": p_unch + c_unch + r_unch,
        },
        "city_cards": cards_res,
        "recap_library_path": recap_lib_path_str,
        "recap_trip_path": recap_trip_path_str,
        "recap": eff_recap,
    }


def archive_trip_to_library(
    trip: dict[str, Any],
    *,
    trip_dir: str | Path | None = None,
    recap: dict[str, Any] | None = None,
    ledger_summary: dict[str, Any] | None = None,
    checkins_data: Any = None,
    takeaways: dict[str, Any] | list[str] | None = None,
    visited_date: str = "",
    recap_confirmed: bool | None = None,
    flown_flight_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    flown_flight_snapshots: dict[str, dict[str, str]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
    library_root: Path | str | None = None,
    write_recap_md: bool = True,
    allow_cache: bool = False,
    dry_run: bool = False,
    _already_locked: bool = False,
) -> dict[str, Any]:
    """Idempotently archive flights, spend, visits, recap Markdown, and city cards into ``library/``.

    Acquires ``library/.archive.lock`` (unless ``_already_locked=True``), reads & validates
    EVERY target file BEFORE the first write, and writes via atomic replace.
    ``dry_run=True`` validates and returns the exact counts/files that would change without writing.
    Zero PNRs, ticket numbers, passports, or raw vouchers are ever written into ``library/``.
    """
    root = resolve_library_root(library_root, allow_cache=allow_cache)
    plan_kwargs = dict(
        root=root,
        trip_dir=trip_dir,
        recap=recap,
        ledger_summary=ledger_summary,
        checkins_data=checkins_data,
        takeaways=takeaways,
        visited_date=visited_date,
        recap_confirmed=recap_confirmed,
        flown_flight_ids=flown_flight_ids,
        flown_flight_snapshots=flown_flight_snapshots,
        meal_choices=meal_choices,
        write_recap_md=write_recap_md,
        allow_cache=allow_cache,
    )
    if dry_run:
        plan = _plan_library_archive(trip, **plan_kwargs)
    else:
        lock_ctx = nullcontext() if _already_locked else library_write_lock(root, allow_cache=allow_cache)
        with lock_ctx:
            plan = _plan_library_archive(trip, **plan_kwargs)
            for path, payload in plan["json_writes"]:
                _atomic_write_json(path, payload)
            for path, text in plan["text_writes"]:
                _atomic_write_text(path, text)

    would_write = [str(p) for p, _ in plan["json_writes"]] + [str(p) for p, _ in plan["text_writes"]]
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "trip_id": plan["trip_id"],
        "library_root": str(root),
        "would_write": would_write if dry_run else [],
        "flights_archive": plan["flights_archive"],
        "spend_archive": plan["spend_archive"],
        "visits_archive": plan["visits_archive"],
        "city_cards": plan["city_cards"],
        "recap_library_path": plan["recap_library_path"],
        "recap_trip_path": plan["recap_trip_path"],
        "recap": plan["recap"],
    }


def _resolve_prefs_path(prefs_path: str | Path | None) -> Path:
    return Path(prefs_path) if prefs_path is not None else (PROJECT_ROOT / "preferences.md")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _proposal_id(trip_id: str, kind: str, section: str, text: str) -> str:
    seed = f"{trip_id}\0{kind}\0{section}\0{text}"
    return "P-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


def _norm_proposal_id(raw: Any) -> str:
    text = str(raw or "").strip()
    if text[:2].upper() == "P-" and len(text) == 14:
        return "P-" + text[2:].lower()
    return text


def _build_proposals(trip: dict[str, Any], recap: dict[str, Any], current_text: str) -> tuple[str, list[dict[str, Any]]]:
    trip_id = str((recap or {}).get("trip_id") or _resolve_trip_id(trip))
    dest = str((recap or {}).get("destination") or trip.get("destination") or "目的地").strip()
    spend = (recap or {}).get("spend") or {}
    pva = (recap or {}).get("plan_vs_actual") or {}
    tk = (recap or {}).get("top_takeaways") or {}

    raw_candidates: list[dict[str, str]] = []

    # Candidate 1: Observed real daily spend band
    if spend.get("has_ledger") and int(spend.get("net_base_minor") or 0) > 0:
        base = str(spend.get("base_currency") or "CNY")
        daily_disp = spend.get("daily_avg_display") or format_minor(int(spend.get("daily_avg_net_minor") or 0), base)
        raw_top = str((recap or {}).get("top_spend_category") or "")
        top_cat = raw_top if raw_top in set(CATEGORIES) else ("其他" if raw_top else "")
        cat_hint = f"，主力分类为「{top_cat}」" if top_cat else ""
        raw_candidates.append({
            "kind": "spend",
            "section": "## 预算与预订习惯",
            "text": f"**历史实付参考（{dest}）**：单人日均净支出约 {daily_disp}（{recap.get('days_count', 1)} 天总计 {spend.get('net_display')}{cat_hint}）",
            "reason": f"基于 {dest} 实付账本（{spend.get('events_count', 0)} 笔记录）自动汇总的真实日均消费档位",
        })

    # Candidate 2: Stay / hostel habit
    best_bed = str(tk.get("best_bed") or "").strip()
    if best_bed and best_bed != "暂无住宿记录":
        raw_candidates.append({
            "kind": "stay",
            "section": "## 住宿与餐饮",
            "text": f"**落脚复盘经验（{dest}）**：{best_bed}",
            "reason": "沉淀单人高性价比落脚点与换乘衔接经验，供后续同城/同类型选址复用",
        })

    # Candidate 3: Pace / skipped stops / transit pitfall
    skipped = pva.get("skipped_stops") or []
    pitfall = str(tk.get("transit_pitfall") or "").strip()
    if pva.get("has_checkins") and skipped:
        pct = pva.get("completion_pct")
        raw_candidates.append({
            "kind": "pace",
            "section": "## 旅行风格与节奏",
            "text": f"**节奏与弹性复盘（{dest}）**：实测打卡完成率 {pct}%（跳站 {len(skipped)} 处），高密度日宜优先锁定同片区非必去跳站开关",
            "reason": f"实测跳过 {len(skipped)} 站，反映高密度行程的现场弹性边界",
        })
    elif pitfall and pitfall != "全程按计划顺畅衔接，暂无显著交通踩坑":
        raw_candidates.append({
            "kind": "transit",
            "section": "## 交通偏好",
            "text": f"**交通避坑记录（{dest}）**：{pitfall}",
            "reason": "沉淀实际行程中的末班车/换乘/限流注意事项，避免同类路线重复踩坑",
        })

    proposals: list[dict[str, Any]] = []
    for cand in raw_candidates:
        pid = _proposal_id(trip_id, cand["kind"], cand["section"], cand["text"])
        marker = f"<!-- pref:{pid} -->"
        legacy_marker = f"<!-- pref:{trip_id}:{cand['kind']} -->"
        proposals.append({
            "id": pid,
            "proposal_id": pid,
            "kind": cand["kind"],
            "section": cand["section"],
            "text": cand["text"],
            "reason": cand["reason"],
            "marker": marker,
            "legacy_marker": legacy_marker,
            "already_applied": marker in current_text or legacy_marker in current_text,
        })
    return trip_id, proposals


def propose_preference_updates(
    trip: dict[str, Any],
    recap: dict[str, Any],
    *,
    prefs_path: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only proposal generator for long-term habit updates to ``preferences.md``.

    Computes ``prefs_sha256`` of the current file and returns content-addressed ``P-<sha12>``
    candidate proposals without modifying ``preferences.md``.
    """
    target = _resolve_prefs_path(prefs_path)
    if not target.is_file():
        raise FileNotFoundError(f"找不到偏好配置文件：{target.name}")
    current_bytes = target.read_bytes()
    prefs_sha = hashlib.sha256(current_bytes).hexdigest()
    current_text = current_bytes.decode("utf-8-sig")
    trip_id, proposals = _build_proposals(trip, recap, current_text)
    return {
        "ok": True,
        "trip_id": trip_id,
        "prefs_path": str(target),
        "prefs_sha256": prefs_sha,
        "proposals": proposals,
    }


def _insert_line_under_section(doc_text: str, section_heading: str, bullet_line: str) -> str:
    lines = doc_text.splitlines()
    sec_idx: int | None = None
    for i, ln in enumerate(lines):
        if ln.strip() == section_heading.strip():
            sec_idx = i
            break
    if sec_idx is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(section_heading)
        lines.append(bullet_line)
        return "\n".join(lines) + "\n"

    insert_at = len(lines)
    for j in range(sec_idx + 1, len(lines)):
        if lines[j].startswith("## "):
            insert_at = j
            break
    while insert_at > sec_idx + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, bullet_line)
    return "\n".join(lines) + "\n"


def _parse_wanted_ids(selected_ids: list[str] | tuple[str, ...] | set[str] | str) -> list[str]:
    if isinstance(selected_ids, str):
        raw = [x.strip() for x in selected_ids.split(",") if x.strip()]
    else:
        raw = [str(x).strip() for x in selected_ids if str(x).strip()]
    return list(dict.fromkeys(_norm_proposal_id(x) for x in raw))


def _resolve_proposals_for_apply(
    proposals_or_trip_recap: dict[str, Any] | list[dict[str, Any]] | tuple[dict[str, Any], dict[str, Any]],
    current_text: str,
) -> list[dict[str, Any]]:
    if isinstance(proposals_or_trip_recap, dict) and isinstance(proposals_or_trip_recap.get("proposals"), list):
        return proposals_or_trip_recap["proposals"]
    if isinstance(proposals_or_trip_recap, list):
        return proposals_or_trip_recap
    if isinstance(proposals_or_trip_recap, tuple) and len(proposals_or_trip_recap) == 2:
        _, proposals = _build_proposals(proposals_or_trip_recap[0], proposals_or_trip_recap[1], current_text)
        return proposals
    raise ValueError("proposals_or_trip_recap 必须是提案结果字典、提案列表或 (trip, recap) 元组。")


def check_preference_apply(
    selected_ids: list[str] | tuple[str, ...] | set[str] | str,
    proposals_or_trip_recap: dict[str, Any] | list[dict[str, Any]] | tuple[dict[str, Any], dict[str, Any]],
    *,
    prefs_path: str | Path | None = None,
    expected_prefs_sha256: str = "",
) -> dict[str, Any]:
    """Read-only preflight check for ``apply_preference_updates`` (raises on SHA conflict or unknown ID)."""
    exp_sha = str(expected_prefs_sha256 or "").strip().lower()
    if not exp_sha:
        raise BaselineConflictError("缺少 expected_prefs_sha256：必须先运行 propose_preference_updates 获取基线 SHA-256。")
    target = _resolve_prefs_path(prefs_path)
    if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
        raise ValueError(f"拒绝写入符号链接目标：{target.name}")
    if not target.is_file():
        raise FileNotFoundError(f"找不到偏好配置文件：{target.name}")
    current_bytes = target.read_bytes()
    current_sha = hashlib.sha256(current_bytes).hexdigest().lower()
    if current_sha != exp_sha:
        raise BaselineConflictError(
            f"preferences.md 基线 SHA-256 冲突（期望 {exp_sha[:12]}…，当前 {current_sha[:12]}…），"
            "文件自生成建议后已被修改，请重新生成提案并确认后再应用。"
        )
    current_text = current_bytes.decode("utf-8-sig")
    proposals = _resolve_proposals_for_apply(proposals_or_trip_recap, current_text)
    wanted = _parse_wanted_ids(selected_ids)
    by_id = {_norm_proposal_id(p.get("proposal_id")): p for p in proposals if isinstance(p, dict)}
    unknown = [pid for pid in wanted if pid not in by_id]
    if unknown:
        raise UnknownProposalError(f"未知或已过期的偏好提案 ID：{', '.join(unknown)}（可选：{', '.join(sorted(by_id))}）")
    return {"ok": True, "prefs_sha256": current_sha, "selected_ids": wanted, "proposals": proposals}


def _apply_prefs_locked(
    selected_ids: list[str] | tuple[str, ...] | set[str] | str,
    proposals_or_trip_recap: dict[str, Any] | list[dict[str, Any]] | tuple[dict[str, Any], dict[str, Any]],
    *,
    target: Path,
    exp_sha: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Read, verify SHA + proposal IDs, and optionally write ``target``. Caller MUST hold prefs lock."""
    current_bytes = target.read_bytes()
    current_sha = hashlib.sha256(current_bytes).hexdigest().lower()
    if current_sha != exp_sha:
        raise BaselineConflictError(
            f"preferences.md 基线 SHA-256 冲突（期望 {exp_sha[:12]}…，当前 {current_sha[:12]}…），"
            "文件自生成建议后已被修改，请重新生成提案并确认后再应用。"
        )

    raw_text = current_bytes.decode("utf-8")
    proposals = _resolve_proposals_for_apply(proposals_or_trip_recap, raw_text.lstrip("\ufeff"))
    wanted = _parse_wanted_ids(selected_ids)
    by_id = {_norm_proposal_id(p.get("proposal_id")): p for p in proposals if isinstance(p, dict)}
    unknown = [pid for pid in wanted if pid not in by_id]
    if unknown:
        raise UnknownProposalError(f"未知或已过期的偏好提案 ID：{', '.join(unknown)}（可选：{', '.join(sorted(by_id))}）")

    eol = "\r\n" if "\r\n" in raw_text else "\n"
    working = raw_text.replace("\r\n", "\n")

    applied_ids: list[str] = []
    skipped_ids: list[str] = []
    for pid in wanted:
        prop = by_id[pid]
        marker = str(prop.get("marker") or f"<!-- pref:{pid} -->")
        legacy_marker = str(prop.get("legacy_marker") or "")
        text = str(prop.get("text") or "").strip()
        section = str(prop.get("section") or "## 旅后复盘反哺").strip()
        if not text:
            skipped_ids.append(pid)
            continue
        if marker in working or (legacy_marker and legacy_marker in working) or text in working:
            skipped_ids.append(pid)
            continue
        bullet = f"- {text} {marker}"
        working = _insert_line_under_section(working, section, bullet)
        applied_ids.append(pid)

    changed = bool(applied_ids)
    after_sha = current_sha
    if changed and not dry_run:
        _atomic_write_text(target, working, newline=eol)
        after_sha = _file_sha256(target)

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "prefs_path": str(target),
        "before_sha256": current_sha,
        "after_sha256": after_sha,
        "applied_ids": applied_ids,
        "skipped_ids": skipped_ids,
        "changed": changed,
    }


def apply_preference_updates(
    selected_ids: list[str] | tuple[str, ...] | set[str] | str,
    proposals_or_trip_recap: dict[str, Any] | list[dict[str, Any]] | tuple[dict[str, Any], dict[str, Any]],
    *,
    prefs_path: str | Path | None = None,
    expected_prefs_sha256: str = "",
    _already_locked: bool = False,
) -> dict[str, Any]:
    """Apply ONLY user-selected preference proposals inside ONE file lock.

    Reads ``preferences.md``, verifies ``expected_prefs_sha256``, resolves content-addressed
    ``P-<sha12>`` proposals, and atomically replaces the file under a single lock so concurrent
    writers cannot race past the same SHA check.
    """
    exp_sha = str(expected_prefs_sha256 or "").strip().lower()
    if not exp_sha:
        raise BaselineConflictError("缺少 expected_prefs_sha256：必须先运行 propose_preference_updates 获取基线 SHA-256。")

    target = _resolve_prefs_path(prefs_path)
    if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
        raise ValueError(f"拒绝写入符号链接目标：{target.name}")
    if not target.is_file():
        raise FileNotFoundError(f"找不到偏好配置文件：{target.name}")

    lock_ctx = nullcontext() if _already_locked else file_write_lock(target.parent / PREFS_LOCK_NAME)
    with lock_ctx:
        return _apply_prefs_locked(
            selected_ids,
            proposals_or_trip_recap,
            target=target,
            exp_sha=exp_sha,
            dry_run=False,
        )


def archive_and_apply_preferences(
    trip: dict[str, Any],
    *,
    selected_ids: list[str] | tuple[str, ...] | set[str] | str,
    expected_prefs_sha256: str = "",
    trip_dir: str | Path | None = None,
    ledger_summary: dict[str, Any] | None = None,
    checkins_data: Any = None,
    takeaways: dict[str, Any] | list[str] | None = None,
    visited_date: str = "",
    recap_confirmed: bool | None = None,
    flown_flight_ids: list[str] | tuple[str, ...] | set[str] | None = None,
    flown_flight_snapshots: dict[str, dict[str, str]] | None = None,
    meal_choices: dict[tuple[str, str], str] | None = None,
    library_root: Path | str | None = None,
    prefs_path: str | Path | None = None,
    write_recap_md: bool = True,
    do_archive: bool = True,
    do_cards_only: bool = False,
    allow_cache: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Single-lock combined commit of archive + preference updates (P1-08).

    Acquires ``library/.archive.lock`` (when archiving) -> ``.preferences.lock`` in a fixed
    order, re-reads ``preferences.md`` inside the lock, validates ``expected_prefs_sha256``
    and every ``P-<sha12>`` proposal ID, AND validates every target archive file BEFORE a
    single byte is written to disk. Any SHA mismatch or unknown proposal ID raises
    ``BaselineConflictError`` / ``UnknownProposalError`` with ZERO archive writes.
    """
    exp_sha = str(expected_prefs_sha256 or "").strip().lower()
    if not exp_sha:
        raise BaselineConflictError("缺少 expected_prefs_sha256：必须先运行 --propose-prefs 获取基线 SHA-256。")

    target_prefs = _resolve_prefs_path(prefs_path)
    if target_prefs.is_symlink() or (hasattr(target_prefs, "is_junction") and target_prefs.is_junction()):
        raise ValueError(f"拒绝写入符号链接目标：{target_prefs.name}")
    if not target_prefs.is_file():
        raise FileNotFoundError(f"找不到偏好配置文件：{target_prefs.name}")

    root = resolve_library_root(library_root, allow_cache=allow_cache)
    need_lib_lock = (do_archive or do_cards_only) and (not dry_run)
    lib_ctx = library_write_lock(root, allow_cache=allow_cache) if need_lib_lock else nullcontext()
    prefs_ctx = nullcontext() if dry_run else file_write_lock(target_prefs.parent / PREFS_LOCK_NAME)

    with lib_ctx, prefs_ctx:
        eff_recap = build_trip_recap(
            trip,
            trip_dir=trip_dir,
            checkins_data=checkins_data,
            ledger_summary=ledger_summary,
            takeaways=takeaways,
            recap_confirmed=recap_confirmed,
        )
        if recap_confirmed is not None:
            eff_recap = dict(eff_recap, recap_confirmed=bool(recap_confirmed))

        # Step 1 (under both locks, BEFORE any write): verify preferences SHA + proposal IDs!
        prefs_plan = _apply_prefs_locked(
            selected_ids,
            (trip, eff_recap),
            target=target_prefs,
            exp_sha=exp_sha,
            dry_run=True,
        )

        # Step 2 (under both locks, BEFORE any write): plan & validate ALL archive files!
        arch_plan: dict[str, Any] | None = None
        cards_plan: dict[str, Any] | None = None
        if do_archive:
            arch_plan = _plan_library_archive(
                trip,
                root=root,
                trip_dir=trip_dir,
                recap=eff_recap,
                ledger_summary=ledger_summary,
                checkins_data=checkins_data,
                takeaways=takeaways,
                visited_date=visited_date,
                recap_confirmed=recap_confirmed,
                flown_flight_ids=flown_flight_ids,
                flown_flight_snapshots=flown_flight_snapshots,
                meal_choices=meal_choices,
                write_recap_md=write_recap_md,
                allow_cache=allow_cache,
            )
        elif do_cards_only:
            chk = parse_checkins(checkins_data, trip, trip_dir=trip_dir)
            cards_plan = plan_city_cards(
                trip,
                root=root,
                ledger_summary=ledger_summary,
                visit_evidence=chk["evidence"],
                meal_choices=meal_choices,
                allow_cache=allow_cache,
            )

        # Step 3: verify & commit preferences.md FIRST (re-checking baseline SHA + proposal IDs under
        # .preferences.lock BEFORE executing ANY archive write, so external editor changes cause ZERO
        # archive writes!), then commit the pre-validated archive writes (P1-08).
        if not dry_run:
            prefs_applied = _apply_prefs_locked(
                selected_ids,
                (trip, eff_recap),
                target=target_prefs,
                exp_sha=exp_sha,
                dry_run=False,
            )
            if arch_plan is not None:
                for path, payload in arch_plan["json_writes"]:
                    _atomic_write_json(path, payload)
                for path, text in arch_plan["text_writes"]:
                    _atomic_write_text(path, text)
            elif cards_plan is not None:
                for target_cc, payload in cards_plan["writes"]:
                    _atomic_write_json(target_cc, payload)
        else:
            prefs_applied = prefs_plan

    out: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "recap": eff_recap,
        "preferences_applied": prefs_applied,
    }
    if arch_plan is not None:
        would_write = [str(p) for p, _ in arch_plan["json_writes"]] + [str(p) for p, _ in arch_plan["text_writes"]]
        out["archive"] = {
            "ok": True,
            "dry_run": bool(dry_run),
            "trip_id": arch_plan["trip_id"],
            "library_root": str(root),
            "would_write": would_write if dry_run else [],
            "flights_archive": arch_plan["flights_archive"],
            "spend_archive": arch_plan["spend_archive"],
            "visits_archive": arch_plan["visits_archive"],
            "city_cards": arch_plan["city_cards"],
            "recap_library_path": arch_plan["recap_library_path"],
            "recap_trip_path": arch_plan["recap_trip_path"],
            "recap": arch_plan["recap"],
        }
    elif cards_plan is not None:
        out["city_cards"] = {
            "ok": True,
            "dry_run": bool(dry_run),
            "trip_id": cards_plan["trip_id"],
            "cities": cards_plan["cities"],
            "files": cards_plan["files"],
            "would_write": [str(t) for t, _ in cards_plan["writes"]] if dry_run else [],
            "total_extracted": cards_plan["total_extracted"],
            "added": cards_plan["added"],
            "updated": cards_plan["updated"],
            "unchanged": cards_plan["unchanged"],
        }
    return out
