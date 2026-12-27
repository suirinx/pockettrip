"""Homecoming pack (``trip-pack/v1``) strict parser, preview, and recoverable cross-file commit (v5.0).

Consumes the single JSON file exported from the offline mobile handbook ("导出旅途回家包")
and reconciles all post-trip state in ONE idempotent, crash-recoverable transaction:

1. Four-way identity check: ``trip.json`` identity, existing ``private/ledger.json``,
   outer ``trip-pack/v1`` ``trip_id``, and inner ``ledger.trip_id`` must all belong to
   the same trip (accepting explicitly recorded ``legacy_trip_ids`` only; outer vs inner
   ID mismatch is always rejected).
2. ``preview_home(trip_dir, pack_path)`` is strictly read-only (default for CLI ``home``):
   validates every section, preflights ledger + library archive + preference proposals,
   and reports what WOULD be added/updated plus any unmatched entities after a revision drift.
3. ``apply_home(trip_dir, pack_path)`` acquires locks in the single global order
   ``.trip.lock -> library/.archive.lock``, validates every target file BEFORE the first
   write, journals intent under ``private/.ops/home-<id>.json``, and executes three
   idempotent steps:
     - save raw pack copy strictly under ``private/home_packs/<sha16>.json`` (never ``library/``);
     - merge ``ledger`` events into ``private/ledger.json`` via ``ledger.apply_merge_ledger(_already_locked=True)``;
     - update sanitized ``library/`` archives + ``recap.md`` via ``recap.archive_trip_to_library(_already_locked=True)``.
   ``preferences.md`` is NEVER written here (only read-only proposals are returned).
   Re-importing the same pack produces zero new records.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from boundary import (
    BoundaryError,
    assert_ops_dir,
    assert_private_dir_safe,
    assert_private_input,
    assert_private_output,
    assert_trip_file,
    library_write_lock,
    real_path,
    resolve_library_root,
    sanitize_public_text,
)
from io_primitives import (
    CorruptStateError,
    atomic_write_bytes,
    atomic_write_json,
    read_json_strict_or_missing,
)
import ledger as ledger_mod
import recap as recap_mod
from schema_model import load_trip_with_context, trip_write_lock
from trip_identity import TripIdentity, TripIdentityError, assert_same_trip, resolve_trip_identity

__all__ = [
    "HOME_PACK_SCHEMA",
    "HOME_PACK_OP_SCHEMA",
    "HomePackError",
    "HomePackValidationError",
    "HomePackIdentityError",
    "HomePackConflictError",
    "parse_home_pack",
    "recover_pending_home_ops",
    "preview_home",
    "apply_home",
]

HOME_PACK_SCHEMA = "trip-pack/v1"
HOME_PACK_OP_SCHEMA = "travel.home_pack_op/v1"
HOME_PACKS_SUBDIR = "home_packs"


class HomePackError(ValueError):
    """Base error for homecoming pack operations."""


class HomePackValidationError(HomePackError):
    """Malformed ``trip-pack/v1`` schema, field type, or state value."""


class HomePackIdentityError(HomePackError, TripIdentityError):
    """Cross-trip or inconsistent outer/inner ``trip_id``."""


class HomePackConflictError(HomePackError):
    """Ledger conflict or baseline pack SHA mismatch (CLI exit code 6)."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_trip_path(trip_dir: str | Path, *, allow_cache: bool = False) -> Path:
    tdir = Path(trip_dir)
    if tdir.is_file():
        return assert_trip_file(tdir, allow_cache=allow_cache)
    for fname in ("trip.json", "行程.json"):
        cand = tdir / fname
        if cand.is_file():
            return assert_trip_file(cand, allow_cache=allow_cache)
    raise FileNotFoundError(f"找不到行程文件（trip.json）：{tdir.name}")


def _read_pack_file(pack_path: str | Path) -> tuple[bytes, dict[str, Any], str]:
    """Single-read pack loader (P0-04): one read supplies raw_bytes, SHA-256, and parsed JSON."""
    p = Path(pack_path)
    try:
        raw_bytes = p.read_bytes()
    except FileNotFoundError:
        raise FileNotFoundError(f"找不到旅途回家包文件：{p.name}") from None
    except IsADirectoryError:
        raise CorruptStateError(f"回家包路径是目录而非文件：{p.name}", path=p, reason="is_directory") from None
    except OSError as exc:
        raise CorruptStateError(f"回家包文件无法读取：{p.name}（{type(exc).__name__}）", path=p, reason="unreadable") from None
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CorruptStateError(f"回家包文件编码损坏（非 UTF-8）：{p.name}", path=p, reason="bad_encoding") from None
    if not text.strip():
        raise CorruptStateError(f"回家包文件为空：{p.name}", path=p, reason="empty")
    try:
        doc = json.loads(text)
    except ValueError:
        raise CorruptStateError(f"回家包 JSON 损坏：{p.name}", path=p, reason="bad_json") from None
    if not isinstance(doc, dict):
        raise CorruptStateError(
            f"回家包根结构错误：{p.name} 期望 dict，实际 {type(doc).__name__}",
            path=p,
            reason="wrong_root_type",
        )
    return raw_bytes, doc, _sha256_bytes(raw_bytes)


def _valid_iso_instant(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return text if dt.tzinfo is not None else ""


def _norm_entity_name(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return " ".join(str(value).strip().lower().split())


def _row_revision_mismatch(row: dict[str, Any], pack_rev: int | None, trip_rev: Any) -> bool:
    """Prefer record-level ``data_revision`` when present so restored-and-reexported rows
    preserve their original revision semantics across cross-revision archives.

    Falls back to the pack-level ``data_revision`` and compares against the effective trip
    revision (handbook default ``1`` when ``trip.json`` omits ``data_revision``), while
    staying backward-compatible for completely revisionless legacy packs.
    """
    raw_rev = row.get("data_revision")
    has_row_rev = isinstance(raw_rev, int) and not isinstance(raw_rev, bool)
    has_trip_rev = isinstance(trip_rev, int) and not isinstance(trip_rev, bool)
    eff_row_rev = raw_rev if has_row_rev else pack_rev
    if eff_row_rev is None:
        return False
    eff_trip_rev = trip_rev if has_trip_rev else 1
    return eff_row_rev != eff_trip_rev


def _entity_name_set(obj: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for k in ("name", "local"):
        n = _norm_entity_name(obj.get(k))
        if n:
            names.add(n)
    return names


def _row_matches_entity_name(row: dict[str, Any], expected_names: set[str], keys: tuple[str, ...]) -> bool:
    if not expected_names:
        return False
    for k in keys:
        cand = _norm_entity_name(row.get(k))
        if cand and cand in expected_names:
            return True
    return False


def _trip_entity_indexes(trip: dict[str, Any]) -> dict[str, Any]:
    """Build deterministic read-only entity indexes matching handbook.py (#111 / P1-02).

    Tracks whether each ID is explicit (stable across revisions) vs positionally derived
    along with normalized entity names so revision-mismatched positional IDs cannot mis-bind.
    """
    stops: dict[tuple[str, str], dict[str, Any]] = {}
    meals: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        did = str(day.get("day_id") or f"d{d_idx}").strip()
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            if isinstance(stop, dict) and stop.get("name") not in (None, "") and not isinstance(stop.get("name"), bool) and str(stop.get("name")).strip():
                sid = str(stop.get("stop_id") or stop.get("id") or "").strip()
                explicit = getattr(stop, "_explicit_stop_id", stop.get("_explicit_stop_id", bool(sid)))
                sid = sid or f"{did}-s{s_idx:02d}"
                stops[(did, sid)] = {"explicit": explicit, "names": _entity_name_set(stop)}
        m_idx = 0
        for meal in day.get("meals") or []:
            if not isinstance(meal, dict):
                continue
            valid_picks = [
                pk for pk in (meal.get("picks") or [])
                if isinstance(pk, dict) and str(pk.get("name") or "").strip()
            ]
            if not valid_picks:
                continue
            m_idx += 1
            explicit_mid = str(meal.get("meal_id") or meal.get("id") or "").strip()
            mid = explicit_mid or f"{did}-m{m_idx:02d}"
            cands: dict[str, dict[str, Any]] = {}
            for p_idx, pk in enumerate(valid_picks, 1):
                explicit_cid = str(pk.get("cand_id") or pk.get("id") or "").strip()
                cid = explicit_cid or f"{mid}-c{p_idx:02d}"
                cands[cid] = {
                    "explicit": bool(explicit_mid and explicit_cid),
                    "names": _entity_name_set(pk),
                }
            meals[(did, mid)] = cands
    items: dict[str, dict[str, Any]] = {}
    global_idx = 0
    for group in trip.get("shopping") or []:
        if not isinstance(group, dict):
            continue
        for item in group.get("items") or []:
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                global_idx += 1
                explicit_iid = str(item.get("item_id") or item.get("id") or "").strip()
                iid = explicit_iid or f"sh-{global_idx}"
                items[iid] = {"explicit": bool(explicit_iid), "names": _entity_name_set(item)}
    flights: dict[str, dict[str, Any]] = {}
    flight_aliases: dict[str, str] = {}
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
    for f_idx, flt in enumerate(trip.get("flights") or [], 1):
        if isinstance(flt, dict):
            explicit_fid = str(flt.get("flight_id") or flt.get("id") or "").strip()
            fid = explicit_fid or f"flt-{f_idx:02d}"
            pub_fid = safe_public_entity_token(pub_tid, fid, fallback=f"flt-{f_idx:02d}", prefix="flt")
            flights[fid] = {
                "explicit": bool(explicit_fid),
                "snapshot": recap_mod._flight_route_snapshot(
                    str(flt.get("dep_iata") or ""),
                    str(flt.get("arr_iata") or ""),
                    recap_mod._flight_dep_date(flt),
                    recap_mod.sanitize_public_text(flt.get("flight_no"), max_len=24).upper(),
                ),
            }
            flight_aliases[fid] = fid
            if pub_fid and pub_fid not in flight_aliases:
                flight_aliases[pub_fid] = fid
            for ltid in legacy_tids_for_flights:
                old_pub_fid = safe_public_entity_token(ltid, fid, fallback=f"flt-{f_idx:02d}", prefix="flt")
                if old_pub_fid and old_pub_fid not in flight_aliases:
                    flight_aliases[old_pub_fid] = fid
    return {"stops": stops, "meals": meals, "items": items, "flights": flights, "flight_aliases": flight_aliases}


def parse_home_pack(
    pack_or_path: dict[str, Any] | str | Path,
    trip: dict[str, Any],
    *,
    trip_dir: str | Path | None = None,
    existing_ledger: dict[str, Any] | None = None,
    _preloaded: tuple[bytes, dict[str, Any], str] | None = None,
) -> dict[str, Any]:
    """Strictly parse and validate a ``trip-pack/v1`` payload against ``trip`` (four-way identity)."""
    if _preloaded is not None:
        raw_bytes, doc, pack_sha = _preloaded
    elif isinstance(pack_or_path, dict):
        doc = pack_or_path
        raw_bytes = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        pack_sha = _sha256_bytes(raw_bytes)
    else:
        raw_bytes, doc, pack_sha = _read_pack_file(pack_or_path)

    if not isinstance(doc, dict):
        raise HomePackValidationError("旅途回家包必须是 JSON 对象。")
    schema = doc.get("schema")
    if schema != HOME_PACK_SCHEMA:
        raise HomePackValidationError(
            f"不支持的回家包格式：期望 schema={HOME_PACK_SCHEMA!r}，实际 {schema!r}。"
        )

    identity: TripIdentity = resolve_trip_identity(trip, trip_dir)

    # 1 & 2. Existing ledger ownership check (when present)
    if existing_ledger is not None:
        stored_tid = str(existing_ledger.get("trip_id") or "").strip()
        if stored_tid:
            try:
                assert_same_trip(identity, stored_tid, context="已有私密账本", allow_missing=False)
            except TripIdentityError as exc:
                raise HomePackIdentityError(str(exc)) from None

    # 3. Outer pack trip_id check
    outer_raw = doc.get("trip_id")
    if not isinstance(outer_raw, str) or not outer_raw.strip():
        raise HomePackIdentityError("回家包外层缺少 trip_id，拒绝导入。")
    outer_tid = outer_raw.strip()
    try:
        assert_same_trip(identity, outer_tid, context="回家包外层", allow_missing=False)
    except TripIdentityError as exc:
        raise HomePackIdentityError(str(exc)) from None

    # 4. Inner ledger draft validation & outer/inner consistency
    ledger_raw = doc.get("ledger")
    ledger_draft: dict[str, Any] | None = None
    if ledger_raw is not None:
        if not isinstance(ledger_raw, dict):
            raise HomePackValidationError("回家包 ledger 字段必须是对象或 null。")
        l_schema = ledger_raw.get("schema")
        if l_schema not in (None, ledger_mod.DRAFT_SCHEMA):
            raise HomePackValidationError(
                f"回家包内层账本 schema 不支持：期望 {ledger_mod.DRAFT_SCHEMA!r}，实际 {l_schema!r}。"
            )
        inner_raw = ledger_raw.get("trip_id")
        if not isinstance(inner_raw, str) or not inner_raw.strip():
            raise HomePackIdentityError("回家包内层账本缺少 trip_id，拒绝导入。")
        inner_tid = inner_raw.strip()
        if inner_tid != outer_tid:
            raise HomePackIdentityError(
                f"回家包外层 trip_id（{outer_tid}）与内层账本 trip_id（{inner_tid}）不一致，拒绝导入。"
            )
        try:
            assert_same_trip(identity, inner_tid, context="回家包内层账本", allow_missing=False)
        except TripIdentityError as exc:
            raise HomePackIdentityError(str(exc)) from None
        if not isinstance(ledger_raw.get("events", []), list):
            raise HomePackValidationError("回家包内层账本 events 必须是数组。")
        ledger_draft = {
            "schema": ledger_mod.DRAFT_SCHEMA,
            "trip_id": identity.trip_id,
            "base_currency": str(ledger_raw.get("base_currency") or "").strip().upper(),
            "events": list(ledger_raw.get("events") or []),
        }

    # Revision comparison
    trip_rev = trip.get("data_revision")
    pack_rev = doc.get("data_revision")
    if pack_rev is not None and (isinstance(pack_rev, bool) or not isinstance(pack_rev, int)):
        raise HomePackValidationError("回家包 data_revision 必须是整数。")
    has_trip_rev = isinstance(trip_rev, int) and not isinstance(trip_rev, bool)
    eff_trip_rev = trip_rev if has_trip_rev else 1
    revision_mismatch = bool(pack_rev is not None and pack_rev != eff_trip_rev)

    exported_at = str(doc.get("exported_at") or "").strip()
    if exported_at and not _valid_iso_instant(exported_at):
        raise HomePackValidationError("回家包 exported_at 必须是带时区偏移的 ISO-8601 时刻。")

    idx = _trip_entity_indexes(trip)
    unmatched: dict[str, list[dict[str, Any]]] = {
        "checkins": [],
        "meal_choices": [],
        "purchases": [],
        "flown_flight_ids": [],
    }
    warnings: list[str] = []
    if revision_mismatch:
        warnings.append(
            f"回家包 data_revision（{pack_rev}）与当前 trip.json（{eff_trip_rev}）不同，已按稳定 ID 重新匹配，未匹配项不自动归档。"
        )

    # Checkins (strict day_id + stop_id + state in visited/skipped)
    raw_checkins = doc.get("checkins")
    if raw_checkins is None:
        raw_checkins = []
    if not isinstance(raw_checkins, list):
        raise HomePackValidationError("回家包 checkins 必须是数组。")
    matched_checkins: list[dict[str, Any]] = []
    seen_chk: dict[tuple[str, str], dict[str, Any]] = {}
    for i, row in enumerate(raw_checkins, 1):
        if not isinstance(row, dict):
            raise HomePackValidationError(f"checkins[#{i}] 必须是对象。")
        did = str(row.get("day_id") or "").strip()
        sid = str(row.get("stop_id") or "").strip()
        state = str(row.get("state") or "").strip()
        if not did or not sid:
            raise HomePackValidationError(f"checkins[#{i}] 必须同时提供 day_id 与 stop_id。")
        if state not in ("visited", "skipped"):
            raise HomePackValidationError(f"checkins[#{i}] state 仅允许 visited 或 skipped（当前：{state!r}）。")
        raw_at = row.get("visited_at")
        vis_at = ""
        if raw_at not in (None, ""):
            if state != "visited":
                raise HomePackValidationError(f"checkins[#{i}] state=skipped 不应携带 visited_at。")
            vis_at = _valid_iso_instant(raw_at)
            if not vis_at:
                raise HomePackValidationError(f"checkins[#{i}] visited_at 必须是带时区偏移的 ISO-8601 时刻。")
        pair = (did, sid)
        stop_meta = idx["stops"].get(pair)
        if stop_meta is None:
            unmatched["checkins"].append({"day_id": did, "stop_id": sid, "state": state, "reason": "当前行程中无此站点"})
            continue
        if _row_revision_mismatch(row, pack_rev, trip_rev) and not stop_meta["explicit"]:
            if not _row_matches_entity_name(row, stop_meta["names"], ("name", "stop_name", "local")):
                unmatched["checkins"].append({
                    "day_id": did,
                    "stop_id": sid,
                    "state": state,
                    "reason": "data_revision 已变化且该站点仅存在派生位置 ID，名称未核对一致，拒绝按位置误匹配",
                })
                continue
        clean_row: dict[str, Any] = {"day_id": did, "stop_id": sid, "state": state}
        if vis_at:
            clean_row["visited_at"] = vis_at
        prior = seen_chk.get(pair)
        if prior is not None and prior != clean_row:
            raise HomePackValidationError(f"回家包内同一站点 {did}/{sid} 存在冲突的打卡记录。")
        seen_chk[pair] = clean_row
    matched_checkins = list(seen_chk.values())

    # Meal choices
    raw_meals = doc.get("meal_choices")
    if raw_meals is None:
        raw_meals = []
    if not isinstance(raw_meals, list):
        raise HomePackValidationError("回家包 meal_choices 必须是数组。")
    matched_meals: dict[tuple[str, str], str] = {}
    for i, row in enumerate(raw_meals, 1):
        if not isinstance(row, dict):
            raise HomePackValidationError(f"meal_choices[#{i}] 必须是对象。")
        did = str(row.get("day_id") or "").strip()
        mid = str(row.get("meal_id") or "").strip()
        cid = str(row.get("cand_id") or "").strip()
        if not did or not mid or not cid:
            raise HomePackValidationError(f"meal_choices[#{i}] 必须提供 day_id、meal_id 与 cand_id。")
        cands = idx["meals"].get((did, mid))
        cand_meta = cands.get(cid) if isinstance(cands, dict) else None
        if cand_meta is None:
            unmatched["meal_choices"].append({"day_id": did, "meal_id": mid, "cand_id": cid, "reason": "当前行程中无此餐厅候选"})
            continue
        if revision_mismatch and not cand_meta["explicit"]:
            if not _row_matches_entity_name(row, cand_meta["names"], ("name", "cand_name", "restaurant_name", "local")):
                unmatched["meal_choices"].append({
                    "day_id": did,
                    "meal_id": mid,
                    "cand_id": cid,
                    "reason": "data_revision 已变化且该餐厅仅存在派生位置 ID，名称未核对一致，拒绝按位置误匹配",
                })
                continue
        matched_meals[(did, mid)] = cid

    # Purchases
    raw_purchases = doc.get("purchases")
    if raw_purchases is None:
        raw_purchases = []
    if not isinstance(raw_purchases, list):
        raise HomePackValidationError("回家包 purchases 必须是数组。")
    matched_purchases: list[dict[str, Any]] = []
    for i, row in enumerate(raw_purchases, 1):
        if not isinstance(row, dict):
            raise HomePackValidationError(f"purchases[#{i}] 必须是对象。")
        iid = str(row.get("item_id") or "").strip()
        qty = row.get("qty")
        if not iid or isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
            raise HomePackValidationError(f"purchases[#{i}] 需要非空 item_id 与非负整数 qty。")
        item_meta = idx["items"].get(iid)
        if item_meta is None:
            unmatched["purchases"].append({"item_id": iid, "qty": qty, "reason": "当前行程购物清单中无此商品"})
            continue
        if revision_mismatch and not item_meta["explicit"]:
            if not _row_matches_entity_name(row, item_meta["names"], ("name", "item_name", "local")):
                unmatched["purchases"].append({
                    "item_id": iid,
                    "qty": qty,
                    "reason": "data_revision 已变化且该商品仅存在派生位置 ID，名称未核对一致，拒绝按位置误匹配",
                })
                continue
        if qty > 0:
            matched_purchases.append({"item_id": iid, "qty": qty})

    # Flown flights (explicit flown confirmation bound to route snapshot: origin/destination/dep_date/flight_no)
    raw_flown = doc.get("flown_flight_ids")
    if raw_flown is None:
        raw_flown = []
    if not isinstance(raw_flown, list):
        raise HomePackValidationError("回家包 flown_flight_ids 必须是字符串数组。")
    raw_flown_snaps = doc.get("flown_flights")
    if raw_flown_snaps is None:
        raw_flown_snaps = []
    if not isinstance(raw_flown_snaps, list):
        raise HomePackValidationError("回家包 flown_flights 必须是对象数组。")

    snapshots_by_fid: dict[str, dict[str, str]] = {}
    candidate_fids: list[str] = []
    fid_source_rows: dict[str, list[str]] = {}
    for i, fid_raw in enumerate(raw_flown, 1):
        if not isinstance(fid_raw, str) or not fid_raw.strip():
            raise HomePackValidationError(f"flown_flight_ids[#{i}] 必须是非空字符串。")
        fid = fid_raw.strip()
        fid_source_rows.setdefault(fid, []).append(f"flown_flight_ids[#{i}]")
        if fid not in candidate_fids:
            candidate_fids.append(fid)

    ident_for_diag = resolve_trip_identity(trip)
    pub_tid_diag = ident_for_diag.public_trip_id
    from stop_policy import safe_public_entity_token as _safe_pub_flt_tok

    flight_aliases = idx.get("flight_aliases") or {}

    def _public_diag_fid(fid_raw: str) -> str:
        # Preserve known public alias tokens verbatim (avoid double-hashing aliases containing long digit runs).
        mapped = flight_aliases.get(fid_raw)
        if mapped is not None and mapped != fid_raw:
            return fid_raw
        return _safe_pub_flt_tok(pub_tid_diag, fid_raw, fallback="flt", prefix="flt")
    snapshots_by_canon_fid: dict[str, dict[str, str]] = {}
    conflicting_canon_fids: set[str] = set()
    for i, row in enumerate(raw_flown_snaps, 1):
        if not isinstance(row, dict):
            raise HomePackValidationError(f"flown_flights[#{i}] 必须是对象。")
        fid = str(row.get("flight_id") or row.get("id") or "").strip()
        if not fid:
            raise HomePackValidationError(f"flown_flights[#{i}] 必须提供非空 flight_id。")
        dep_date_raw = str(row.get("dep_date") or row.get("dep_local") or "").strip()
        dep_date_val = dep_date_raw[:10] if len(dep_date_raw) >= 10 else dep_date_raw
        snap = recap_mod._flight_route_snapshot(
            str(row.get("origin") or row.get("dep_iata") or ""),
            str(row.get("destination") or row.get("arr_iata") or ""),
            dep_date_val,
            str(row.get("flight_no") or ""),
        )
        prior_snap = snapshots_by_fid.get(fid)
        if prior_snap is not None and prior_snap != snap:
            raise HomePackValidationError(f"回家包内同一航段 {_public_diag_fid(fid)}（flown_flights[#{i}]）存在冲突的实飞快照。")
        snapshots_by_fid[fid] = snap
        fid_source_rows.setdefault(fid, []).append(f"flown_flights[#{i}]")
        canon_fid = flight_aliases.get(fid, fid)
        prior_canon_snap = snapshots_by_canon_fid.get(canon_fid)
        if prior_canon_snap is not None and prior_canon_snap != snap:
            # Different aliases resolved to the same canonical flight with conflicting snapshots:
            # do NOT abort unrelated sections and NEVER expose the raw canonical flight ID.
            conflicting_canon_fids.add(canon_fid)
        else:
            snapshots_by_canon_fid[canon_fid] = snap
        if fid not in candidate_fids:
            candidate_fids.append(fid)

    matched_flown: list[str] = []
    matched_flown_snapshots: dict[str, dict[str, str]] = {}
    for raw_fid in candidate_fids:
        canonical_fid = flight_aliases.get(raw_fid, raw_fid)
        diag_fid = _public_diag_fid(raw_fid)
        src_row = ", ".join(fid_source_rows.get(raw_fid) or [])
        f_meta = idx["flights"].get(canonical_fid)
        if f_meta is None:
            unmatched["flown_flight_ids"].append({"flight_id": diag_fid, "source_row": src_row, "reason": "当前行程中无此航段 ID"})
            continue
        if canonical_fid in conflicting_canon_fids:
            unmatched["flown_flight_ids"].append({
                "flight_id": diag_fid,
                "source_row": src_row,
                "reason": "同一航段在不同别名下存在冲突实飞快照，已跳过归档，需重新确认实飞",
            })
            continue
        snap = snapshots_by_fid.get(raw_fid)
        if snap is None:
            snap = snapshots_by_canon_fid.get(canonical_fid)
        if snap is not None:
            if snap != f_meta["snapshot"]:
                unmatched["flown_flight_ids"].append({
                    "flight_id": diag_fid,
                    "source_row": src_row,
                    "reason": "航段信息与当前行程不一致（起降机场/日期/航班号已变更），需重新确认实飞",
                })
                continue
            if canonical_fid not in matched_flown:
                matched_flown.append(canonical_fid)
            matched_flown_snapshots[canonical_fid] = snap
        else:
            # Bare ID-only confirmation without route snapshot: refuse when revision drifted!
            if revision_mismatch or (pack_rev is None and eff_trip_rev > 1):
                unmatched["flown_flight_ids"].append({
                    "flight_id": diag_fid,
                    "source_row": src_row,
                    "reason": "data_revision 已变化且旧回家包缺少航段快照，拒绝仅凭 flight_id 确认实飞",
                })
                continue
            if canonical_fid not in matched_flown:
                matched_flown.append(canonical_fid)

    if any(unmatched.values()):
        warnings.append("部分实体无法在当前行程中按稳定 ID 匹配，已自动跳过归档。")

    # Optional notes are independent of the pack's ledger and check-ins.
    raw_notes = doc.get("field_notes", [])
    matched_field_notes: list[dict[str, str]] = []
    unmatched_field_notes: list[dict[str, str]] = []
    if not isinstance(raw_notes, list):
        unmatched_field_notes.append({"reason": "field_notes 不是数组"})
        raw_notes = []
    for i, row in enumerate(raw_notes, 1):
        if not isinstance(row, dict):
            unmatched_field_notes.append({"reason": f"field_notes[#{i}] 不是对象"})
            continue
        did = str(row.get("day_id") or "").strip()
        sid = str(row.get("stop_id") or "").strip()
        raw_txt = row.get("note")
        note_txt = sanitize_public_text(raw_txt) if isinstance(raw_txt, str) else ""
        if not did or not sid or not note_txt.strip():
            unmatched_field_notes.append({"reason": f"field_notes[#{i}] 缺少有效的 day_id、stop_id 或 note"})
            continue
        stop_meta = idx["stops"].get((did, sid))
        if stop_meta is None:
            unmatched_field_notes.append({"day_id": did, "stop_id": sid, "reason": "当前行程中无此站点"})
            continue
        if _row_revision_mismatch(row, pack_rev, trip_rev) and not stop_meta["explicit"]:
            if not _row_matches_entity_name(row, stop_meta["names"], ("stop_name", "name", "local")):
                unmatched_field_notes.append({
                    "day_id": did,
                    "stop_id": sid,
                    "reason": "data_revision 已变化且该站点仅存在派生位置 ID，名称未核对一致，拒绝按位置误匹配",
                })
                continue
        matched_field_notes.append({"day_id": did, "stop_id": sid, "note": note_txt})
    if unmatched_field_notes:
        warnings.append(f"已跳过 {len(unmatched_field_notes)} 条格式异常或未匹配的现场备忘，详见 unmatched_field_notes。")

    return {
        "schema": HOME_PACK_SCHEMA,
        "pack_sha256": pack_sha,
        "raw_bytes": raw_bytes,
        "trip_id": identity.trip_id,
        "claimed_trip_id": outer_tid,
        "used_legacy_alias": outer_tid != identity.trip_id,
        "data_revision": pack_rev,
        "trip_data_revision": trip_rev,
        "revision_mismatch": revision_mismatch,
        "exported_at": exported_at,
        "ledger_draft": ledger_draft,
        "matched_checkins": matched_checkins,
        "matched_checkins_payload": {
            "schema": HOME_PACK_SCHEMA,
            "trip_id": identity.trip_id,
            "checkins": matched_checkins,
        } if matched_checkins else None,
        "matched_meal_choices": matched_meals,
        "matched_purchases": matched_purchases,
        "matched_flown_flight_ids": matched_flown,
        "matched_flown_snapshots": matched_flown_snapshots,
        "matched_field_notes": matched_field_notes,
        "unmatched_field_notes": unmatched_field_notes,
        "unmatched_entities": unmatched,
        "warnings": warnings,
    }


def _lib_root_key(lib_root: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(real_path(lib_root))).encode("utf-8")).hexdigest()[:16]


def _operation_id(trip_id: str, pack_sha: str, lib_root: Path) -> str:
    seed = f"{trip_id}\0{pack_sha}\0{_lib_root_key(lib_root)}"
    return "home-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]


def _raw_pack_target(trip_dir: Path, pack_sha: str, *, allow_cache: bool) -> Path:
    return assert_private_output(
        trip_dir / "private" / HOME_PACKS_SUBDIR / f"{pack_sha[:16]}.json",
        trip_dir,
        allow_cache=allow_cache,
    )


_KNOWN_PEER_OP_SCHEMAS: frozenset[str] = frozenset({
    "solo-ledger-op/v1",
    "travel.booking_import_op/v1",
})


def recover_pending_home_ops(
    trip_dir: str | Path,
    *,
    library_root: str | Path | None = None,
    allow_cache: bool = False,
    _already_locked: bool = False,
) -> list[dict[str, Any]]:
    """Inspect/recover pending ``private/.ops/*.json`` journals left by an interrupted ``apply_home``.

    Scans all ``*.json`` under ``private/.ops/``. Corrupt, unreadable, or unknown-schema journals
    are NEVER deleted: they remain intact and raise ``CorruptStateError``. Known peer subsystem
    journals are left untouched. Callers holding ``.trip.lock`` + ``library/.archive.lock``
    pass ``_already_locked=True``.
    """
    tdir = Path(trip_dir)
    lib_root = resolve_library_root(library_root, allow_cache=allow_cache)
    ops_dir = assert_ops_dir(tdir, allow_cache=allow_cache)
    if not ops_dir.is_dir():
        return []

    def _run() -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for jpath in sorted(ops_dir.glob("*.json")):
            journal = read_json_strict_or_missing(jpath, default_factory=None, expect_type=dict)
            if journal is None:
                continue
            schema = journal.get("schema")
            if not isinstance(schema, str) or not schema:
                raise CorruptStateError(
                    f"事务日志缺少有效 schema：{jpath.name}（原文件已保留，已阻断写入）",
                    path=jpath,
                    reason="missing_schema",
                )
            if schema in _KNOWN_PEER_OP_SCHEMAS:
                continue
            if schema != HOME_PACK_OP_SCHEMA:
                raise CorruptStateError(
                    f"回家包事务日志格式或版本未知：{jpath.name}（schema={schema!r}，原文件已保留，已阻断写入）",
                    path=jpath,
                    reason="unknown_schema",
                )
            status = str(journal.get("status") or "").strip().lower()
            if status not in ("pending", "committed"):
                raise CorruptStateError(
                    f"回家包事务日志状态非法：{jpath.name}（status={status!r}，原文件已保留）",
                    path=jpath,
                    reason="bad_status",
                )
            if status == "committed":
                jpath.unlink(missing_ok=True)
                continue
            pack_rel = str(journal.get("raw_pack_rel") or "").strip()
            pack_sha = str(journal.get("pack_sha256") or "").strip().lower()
            if not pack_rel or not pack_sha:
                raise CorruptStateError(
                    f"回家包事务日志缺少恢复字段：{jpath.name}（原文件已保留）",
                    path=jpath,
                    reason="corrupt_journal",
                )
            rel_path = Path(pack_rel)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                raise BoundaryError("回家包事务日志 raw_pack_rel 路径非法（禁止绝对路径或 .. 越界）。")
            # P0-04 / R3 P1: require non-empty library_root_key AND complete boolean steps dict!
            raw_lib_key = journal.get("library_root_key")
            bound_lib_key = raw_lib_key.strip().lower() if isinstance(raw_lib_key, str) else ""
            if not bound_lib_key:
                raise CorruptStateError(
                    f"回家包事务日志缺少有效 library_root_key：{jpath.name}（原文件已保留，已阻断恢复）",
                    path=jpath,
                    reason="missing_library_root_key",
                )
            cur_lib_key = _lib_root_key(lib_root)
            if bound_lib_key != cur_lib_key:
                raise CorruptStateError(
                    f"回家包事务日志绑定了其他档案库位置：{jpath.name}（原文件已保留，请切回原档案库后恢复）",
                    path=jpath,
                    reason="library_root_mismatch",
                )
            steps = journal.get("steps")
            required_steps = ("raw_pack", "ledger", "library")
            if (
                not isinstance(steps, dict)
                or any(k not in steps or not isinstance(steps[k], bool) for k in required_steps)
            ):
                raise CorruptStateError(
                    f"回家包事务日志 steps 缺失或不完整：{jpath.name}（原文件已保留，已阻断恢复）",
                    path=jpath,
                    reason="bad_steps",
                )
            raw_candidate = tdir / "private" / rel_path
            validated_candidate = assert_private_output(raw_candidate, tdir, allow_cache=allow_cache)
            if not validated_candidate.exists():
                # P0-04: ONLY safe to clean up if ALL three step booleans are explicitly False!
                if any(steps[k] for k in required_steps):
                    raise CorruptStateError(
                        f"回家包已发生部分提交但恢复原包缺失：{jpath.name}（原日志已保留，请人工核对）",
                        path=jpath,
                        reason="missing_recovery_pack",
                    )
                jpath.unlink(missing_ok=True)
                results.append({"operation_id": str(journal.get("operation_id") or jpath.stem), "action": "aborted"})
                continue
            saved_pack = assert_private_input(raw_candidate, tdir, allow_cache=allow_cache)
            saved_preloaded = _read_pack_file(saved_pack)
            if saved_preloaded[2] != pack_sha:
                raise CorruptStateError(
                    f"回家包事务恢复文件校验和不匹配：{saved_pack.name}（原文件已保留）",
                    path=saved_pack,
                    reason="sha_mismatch",
                )
            # Replay idempotently using the single-read saved pack buffer (both locks already held)
            _execute_home_commit(
                tdir,
                saved_pack,
                lib_root=lib_root,
                prefs_path=None,
                allow_cache=allow_cache,
                journal_path=jpath,
                expected_pack_sha256=pack_sha,
                _preloaded=saved_preloaded,
            )
            results.append({"operation_id": str(journal.get("operation_id") or jpath.stem), "action": "rolled_forward"})
        return results

    if _already_locked:
        return _run()
    with trip_write_lock(tdir), library_write_lock(lib_root, allow_cache=allow_cache):
        return _run()


def _archive_home(
    trip: dict[str, Any],
    parsed: dict[str, Any],
    ledger_summary: dict[str, Any],
    *,
    tdir: Path,
    lib_root: Path,
    allow_cache: bool,
    dry_run: bool,
) -> dict[str, Any]:
    """Use the same sanitized, unabridged field notes in preview and commit."""
    # Only check-ins confirm city visits, never notes, spending or flown segments.
    confirmed = bool(parsed["matched_checkins"])
    checkins = parsed["matched_checkins_payload"]
    recap = None
    if parsed["matched_field_notes"]:
        # Generic recap takeaways are limited to 200 characters. Supply a prepared
        # recap so the complete sanitized note (including newlines) reaches Markdown.
        recap = recap_mod.build_trip_recap(
            trip, trip_dir=tdir, ledger_summary=ledger_summary, checkins_data=checkins, recap_confirmed=confirmed,
        )
        recap["top_takeaways"]["notes"] = [
            sanitize_public_text(f"[{n['day_id']}/{n['stop_id']}] {n['note']}")
            for n in parsed["matched_field_notes"]
        ]
    return recap_mod.archive_trip_to_library(
        trip,
        trip_dir=tdir,
        ledger_summary=ledger_summary,
        checkins_data=checkins,
        recap=recap,
        flown_flight_ids=parsed["matched_flown_flight_ids"],
        flown_flight_snapshots=parsed["matched_flown_snapshots"],
        meal_choices=parsed["matched_meal_choices"],
        recap_confirmed=confirmed,
        library_root=lib_root,
        write_recap_md=True,
        allow_cache=allow_cache,
        dry_run=dry_run,
        _already_locked=not dry_run,
    )


def _build_home_preview(
    trip_dir: Path,
    pack_path: str | Path,
    *,
    lib_root: Path,
    prefs_path: str | Path | None = None,
    allow_cache: bool = False,
    _preloaded: tuple[bytes, dict[str, Any], str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Read-only full validation & preview; returns ``(trip, parsed, preview_dict)``."""
    trip_file = _resolve_trip_path(trip_dir, allow_cache=allow_cache)
    trip, _, resolved = load_trip_with_context(trip_file, allow_cache=allow_cache)
    tdir = resolved.parent
    assert_private_dir_safe(tdir, allow_cache=allow_cache)

    existing_ledger = ledger_mod.load_ledger(tdir, allow_cache=allow_cache) if ledger_mod.ledger_path(tdir).is_file() else None
    parsed = parse_home_pack(
        pack_path, trip, trip_dir=tdir, existing_ledger=existing_ledger, _preloaded=_preloaded
    )

    base_cur = ledger_mod.resolve_base_currency(trip)
    if parsed["ledger_draft"] is not None:
        try:
            ledger_prev = ledger_mod.preview_merge_ledger(
                tdir,
                parsed["ledger_draft"],
                base_currency=parsed["ledger_draft"].get("base_currency") or base_cur,
                expected_trip_id=parsed["trip_id"],
                allow_cache=allow_cache,
            )
        except ledger_mod.LedgerValidationError as exc:
            raise HomePackValidationError(str(exc)) from exc
        if ledger_prev.get("conflicts"):
            ids = ", ".join(c["event_id"] for c in ledger_prev["conflicts"])
            raise HomePackConflictError(f"个人账本存在同 event_id 冲突：{ids}")
        if ledger_prev.get("errors"):
            raise HomePackValidationError("；".join(ledger_prev["errors"]))
        projected_ledger_summary = ledger_prev["projected_summary"]
    else:
        cur_led = existing_ledger if existing_ledger is not None else ledger_mod.empty_ledger(parsed["trip_id"], base_cur)
        projected_ledger_summary = ledger_mod.summarize_ledger(cur_led, trip=trip)
        ledger_prev = {
            "ok": True,
            "operation_id": "",
            "base_currency": projected_ledger_summary["base_currency"],
            "trip_id": parsed["trip_id"],
            "to_add": [],
            "skipped_duplicates": [],
            "conflicts": [],
            "errors": [],
            "projected_summary": projected_ledger_summary,
        }

    # Preflight library archive (strictly read-only dry_run; catches any corrupt archive JSON upfront).
    archive_prev = _archive_home(
        trip, parsed, projected_ledger_summary, tdir=tdir, lib_root=lib_root, allow_cache=allow_cache, dry_run=True,
    )

    # Read-only preference proposals (never written by home)
    prefs_prop: dict[str, Any] | None = None
    try:
        prefs_prop = recap_mod.propose_preference_updates(
            trip,
            archive_prev["recap"],
            prefs_path=prefs_path,
        )
    except FileNotFoundError:
        prefs_prop = None

    raw_pack_dest = _raw_pack_target(tdir, parsed["pack_sha256"], allow_cache=allow_cache)
    raw_pack_already_saved = raw_pack_dest.is_file() and _sha256_bytes(raw_pack_dest.read_bytes()) == parsed["pack_sha256"]

    preview = {
        "ok": True,
        "dry_run": True,
        "schema": HOME_PACK_SCHEMA,
        "trip_id": parsed["trip_id"],
        "claimed_trip_id": parsed["claimed_trip_id"],
        "used_legacy_alias": parsed["used_legacy_alias"],
        "pack_sha256": parsed["pack_sha256"],
        "operation_id": _operation_id(parsed["trip_id"], parsed["pack_sha256"], lib_root),
        "revision_mismatch": parsed["revision_mismatch"],
        "exported_at": parsed["exported_at"],
        "raw_pack_private_rel": f"{HOME_PACKS_SUBDIR}/{parsed['pack_sha256'][:16]}.json",
        "raw_pack_would_write": not raw_pack_already_saved,
        "ledger": {
            "to_add_count": len(ledger_prev["to_add"]),
            "to_add_ids": [e["event_id"] for e in ledger_prev["to_add"]],
            "skipped_duplicates": list(ledger_prev["skipped_duplicates"]),
            "projected_net_display": projected_ledger_summary["net_display"],
        },
        "checkins": {
            "matched_count": len(parsed["matched_checkins"]),
            "visited_count": sum(1 for c in parsed["matched_checkins"] if c["state"] == "visited"),
            "skipped_count": sum(1 for c in parsed["matched_checkins"] if c["state"] == "skipped"),
        },
        "meal_choices_count": len(parsed["matched_meal_choices"]),
        "purchases_count": len(parsed["matched_purchases"]),
        "flown_flight_ids": list(parsed["matched_flown_flight_ids"]),
        "field_notes_count": len(parsed["matched_field_notes"]),
        "unmatched_field_notes": list(parsed["unmatched_field_notes"]),
        "unmatched_entities": parsed["unmatched_entities"],
        "archive": {
            "flights_archive": archive_prev["flights_archive"],
            "spend_archive": archive_prev["spend_archive"],
            "visits_archive": archive_prev["visits_archive"],
            "city_cards": archive_prev["city_cards"],
            "would_write_count": len(archive_prev.get("would_write") or []),
        },
        "preferences_proposals": {
            "read_only": True,
            "prefs_sha256": prefs_prop["prefs_sha256"],
            "proposals": prefs_prop["proposals"],
        } if prefs_prop else None,
        "warnings": list(parsed["warnings"]),
    }
    return trip, parsed, preview


def preview_home(
    trip_dir: str | Path,
    pack_path: str | Path,
    *,
    library_root: str | Path | None = None,
    prefs_path: str | Path | None = None,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Read-only preview of importing a mobile ``trip-pack/v1`` file. Never modifies disk."""
    lib_root = resolve_library_root(library_root, allow_cache=allow_cache)
    _, _, preview = _build_home_preview(
        Path(trip_dir),
        pack_path,
        lib_root=lib_root,
        prefs_path=prefs_path,
        allow_cache=allow_cache,
    )
    return preview


def _execute_home_commit(
    tdir: Path,
    pack_path: str | Path,
    *,
    lib_root: Path,
    prefs_path: str | Path | None,
    allow_cache: bool,
    journal_path: Path | None = None,
    expected_pack_sha256: str | None = None,
    _preloaded: tuple[bytes, dict[str, Any], str] | None = None,
) -> dict[str, Any]:
    """Internal commit body; caller MUST hold ``.trip.lock`` -> ``library/.archive.lock``."""
    # P0-04: read pack file ONCE into memory so parse, SHA-256, ledger, and raw backup are 100% consistent
    preloaded = _preloaded if _preloaded is not None else _read_pack_file(pack_path)
    trip, parsed, prev = _build_home_preview(
        tdir,
        pack_path,
        lib_root=lib_root,
        prefs_path=prefs_path,
        allow_cache=allow_cache,
        _preloaded=preloaded,
    )
    if expected_pack_sha256 is not None:
        exp = str(expected_pack_sha256).strip().lower()
        if exp and exp != parsed["pack_sha256"]:
            raise HomePackConflictError(
                f"回家包内容自预览后已变化（期望 {exp[:12]}…，当前 {parsed['pack_sha256'][:12]}…），请重新预览。"
            )

    op_id = prev["operation_id"]
    raw_rel = prev["raw_pack_private_rel"]
    ops_dir = assert_ops_dir(tdir, allow_cache=allow_cache, create=True)
    jpath = journal_path or assert_private_output(ops_dir / f"{op_id}.json", tdir, allow_cache=allow_cache)

    journal: dict[str, Any] = {
        "schema": HOME_PACK_OP_SCHEMA,
        "operation_id": op_id,
        "status": "pending",
        "trip_id": parsed["trip_id"],
        "pack_sha256": parsed["pack_sha256"],
        "raw_pack_rel": raw_rel,
        "library_root_key": _lib_root_key(lib_root),
        "steps": {"raw_pack": False, "ledger": False, "library": False},
        "created_at": _utc_now_iso(),
    }
    atomic_write_json(jpath, journal)

    # Step 1: Raw pack copy strictly inside trips/<slug>/private/home_packs/ (never library/)
    raw_dest = _raw_pack_target(tdir, parsed["pack_sha256"], allow_cache=allow_cache)
    raw_written = False
    if not raw_dest.is_file() or _sha256_bytes(raw_dest.read_bytes()) != parsed["pack_sha256"]:
        raw_dest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(raw_dest, parsed["raw_bytes"])
        raw_written = True
    journal["steps"]["raw_pack"] = True
    atomic_write_json(jpath, journal)

    # Step 2: Merge ledger events into private/ledger.json (reusing .trip.lock)
    base_cur = ledger_mod.resolve_base_currency(trip)
    if parsed["ledger_draft"] is not None:
        try:
            led_res = ledger_mod.apply_merge_ledger(
                tdir,
                parsed["ledger_draft"],
                base_currency=parsed["ledger_draft"].get("base_currency") or base_cur,
                operation_id=f"{op_id}-ledger",
                expected_trip_id=parsed["trip_id"],
                allow_cache=allow_cache,
                _already_locked=True,
            )
        except ledger_mod.LedgerConflictError as exc:
            raise HomePackConflictError(str(exc)) from exc
        except ledger_mod.LedgerValidationError as exc:
            raise HomePackValidationError(str(exc)) from exc
        post_ledger_summary = led_res["summary"]
    else:
        cur_led = (
            ledger_mod.load_ledger(tdir, allow_cache=allow_cache)
            if ledger_mod.ledger_path(tdir).is_file()
            else ledger_mod.empty_ledger(parsed["trip_id"], base_cur)
        )
        post_ledger_summary = ledger_mod.summarize_ledger(cur_led, trip=trip)
        led_res = {
            "status": "noop",
            "operation_id": f"{op_id}-ledger",
            "added": [],
            "skipped_duplicates": [],
            "summary": post_ledger_summary,
        }
    journal["steps"]["ledger"] = True
    atomic_write_json(jpath, journal)

    # Step 3: Archive sanitized library files + recap.md (reusing library/.archive.lock)
    arch_res = _archive_home(
        trip, parsed, post_ledger_summary, tdir=tdir, lib_root=lib_root, allow_cache=allow_cache, dry_run=False,
    )
    journal["steps"]["library"] = True
    journal["status"] = "committed"
    journal["committed_at"] = _utc_now_iso()
    atomic_write_json(jpath, journal)
    jpath.unlink(missing_ok=True)

    # Read-only preference proposals (preferences.md is NEVER modified by home)
    prefs_prop: dict[str, Any] | None = None
    try:
        prefs_prop = recap_mod.propose_preference_updates(
            trip,
            arch_res["recap"],
            prefs_path=prefs_path,
        )
    except FileNotFoundError:
        prefs_prop = None

    return {
        "ok": True,
        "dry_run": False,
        "schema": HOME_PACK_SCHEMA,
        "trip_id": parsed["trip_id"],
        "claimed_trip_id": parsed["claimed_trip_id"],
        "used_legacy_alias": parsed["used_legacy_alias"],
        "pack_sha256": parsed["pack_sha256"],
        "operation_id": op_id,
        "revision_mismatch": parsed["revision_mismatch"],
        "exported_at": parsed["exported_at"],
        "raw_pack_private_rel": raw_rel,
        "raw_pack_written": raw_written,
        "ledger": {
            "status": led_res["status"],
            "added": list(led_res["added"]),
            "skipped_duplicates": list(led_res["skipped_duplicates"]),
            "net_display": post_ledger_summary["net_display"],
        },
        "checkins": prev["checkins"],
        "meal_choices_count": prev["meal_choices_count"],
        "purchases_count": prev["purchases_count"],
        "flown_flight_ids": list(parsed["matched_flown_flight_ids"]),
        "field_notes_count": prev["field_notes_count"],
        "unmatched_field_notes": list(parsed["unmatched_field_notes"]),
        "unmatched_entities": parsed["unmatched_entities"],
        "archive": {
            "flights_archive": arch_res["flights_archive"],
            "spend_archive": arch_res["spend_archive"],
            "visits_archive": arch_res["visits_archive"],
            "city_cards": arch_res["city_cards"],
            "recap_library_path": arch_res["recap_library_path"],
            "recap_trip_path": arch_res["recap_trip_path"],
        },
        "preferences_proposals": {
            "read_only": True,
            "prefs_sha256": prefs_prop["prefs_sha256"],
            "proposals": prefs_prop["proposals"],
        } if prefs_prop else None,
        "warnings": list(parsed["warnings"]),
    }


def apply_home(
    trip_dir: str | Path,
    pack_path: str | Path,
    *,
    library_root: str | Path | None = None,
    prefs_path: str | Path | None = None,
    expected_pack_sha256: str | None = None,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Commit a mobile ``trip-pack/v1`` atomically under lock order ``.trip.lock -> library/.archive.lock``.

    Recovers any pending ledger/home journals first (preserving & blocking on corrupt ``.ops``).
    Raw pack and ledger details land ONLY under ``private/``; ``library/`` receives sanitized
    archives only; ``preferences.md`` is never written. Re-importing is 100% idempotent.
    """
    trip_file = _resolve_trip_path(trip_dir, allow_cache=allow_cache)
    tdir = trip_file.parent
    lib_root = resolve_library_root(library_root, allow_cache=allow_cache)
    assert_private_dir_safe(tdir, allow_cache=allow_cache, create=True)

    # Global lock order: .trip.lock -> library/.archive.lock
    with trip_write_lock(tdir), library_write_lock(lib_root, allow_cache=allow_cache):
        recovered_ledger = ledger_mod.recover_pending_operations(tdir, allow_cache=allow_cache)
        recovered_home = recover_pending_home_ops(
            tdir, library_root=lib_root, allow_cache=allow_cache, _already_locked=True
        )
        res = _execute_home_commit(
            tdir,
            pack_path,
            lib_root=lib_root,
            prefs_path=prefs_path,
            allow_cache=allow_cache,
            expected_pack_sha256=expected_pack_sha256,
        )
        res["recovered_ops"] = {
            "ledger": recovered_ledger,
            "home": recovered_home,
        }
        return res
