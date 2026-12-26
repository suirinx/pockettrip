"""Lightweight local flight status snapshot & official lookup links (v5.0 solo edition).

Zero third-party paid flight scraping:
- Resolves flights via `flight_utils.resolve_flight_ref` (`flight_id` primary, origin-local
  date disambiguation; ambiguity raises `AmbiguousFlightError`) and keys snapshots by
  `flight_utils.flight_key`.
- Parses ETA via `flight_utils.parse_eta` & `eta_delta_minutes` (rejects ambiguous bare
  cross-midnight HH:MM with `AmbiguousTimeError`; DST-safe UTC delta).
- Performs strict read (`read_json_strict_or_missing`), field-level merge (`None` = keep
  previous, `0` = explicit on-time, older `observed_at` never overwrites newer snapshot),
  and atomic write inside ONE OS kernel lock (`file_write_lock`).
- Delegates delay cascade recalculation directly to `recheck.run_recheck`.
- Generates clean public lookup links via `flight_utils.public_status_links` (zero
  `official_manage_url` pass-through, zero private tokens/PNR).
- Supports `dry_run=True` for write-free preview.
- NEVER mutates `trip.json`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from typing import Any, Iterable

from boundary import assert_no_link_ancestors
from flight_utils import (
    AmbiguousFlightError as AmbiguousFlightError,
    AmbiguousTimeError as AmbiguousTimeError,
    FlightNotFoundError as FlightNotFoundError,
    eta_delta_minutes,
    flight_key,
    merge_status_fields,
    normalize_flight_code,
    parse_eta,
    public_status_links,
    resolve_flight_ref,
)
from io_primitives import (
    CorruptStateError,
    atomic_write_json,
    file_write_lock,
    read_json_strict_or_missing,
)
import recheck
from time_calc import (
    evaluate_flight,
    resolve_tz_info,
    shift_datetime_utc,
)

FLIGHT_STATUS_RELPATH = Path(".review") / "flight-status.json"
FLIGHT_STATUS_LOCK_NAME = ".flight-status.lock"
MAX_HISTORY_ENTRIES = 50


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_dir(trip_dir: str | Path) -> Path:
    p = Path(trip_dir)
    if p.is_file():
        p = p.parent
    return p


def flight_status_path(trip_dir: str | Path) -> Path:
    """Return canonical snapshot path `trips/<slug>/.review/flight-status.json`."""
    base = _normalize_dir(trip_dir)
    target = base / FLIGHT_STATUS_RELPATH
    assert_no_link_ancestors(target, stop_at=base)
    real_base = Path(os.path.realpath(str(base)))
    real_target = Path(os.path.realpath(str(target)))
    try:
        real_target.relative_to(real_base)
    except ValueError as exc:
        raise ValueError("航班快照路径越界：必须位于当前行程 .review/ 目录内。") from exc
    return target


def official_flight_links(flight: dict[str, Any]) -> dict[str, str]:
    """Return clean public lookup URLs built ONLY from carrier + public flight number."""
    return public_status_links(flight)


def _empty_store() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "updated_at": "",
        "snapshots": {},
        "history": [],
    }


def _read_store_strict(path: Path) -> dict[str, Any]:
    raw = read_json_strict_or_missing(path, _empty_store, expect_type=dict)
    snaps = raw.get("snapshots")
    hist = raw.get("history")
    if snaps is not None and not isinstance(snaps, dict):
        raise CorruptStateError(
            f"航班状态文件结构损坏：{path.name} 的 snapshots 必须为对象（原文件已保留）",
            path=path,
            reason="wrong_root_type",
        )
    if hist is not None and not isinstance(hist, list):
        raise CorruptStateError(
            f"航班状态文件结构损坏：{path.name} 的 history 必须为数组（原文件已保留）",
            path=path,
            reason="wrong_root_type",
        )
    sv = raw.get("schema_version", 1)
    if isinstance(sv, bool) or not isinstance(sv, int):
        raise CorruptStateError(
            f"航班状态文件版本字段损坏：{path.name}（原文件已保留）",
            path=path,
            reason="wrong_root_type",
        )
    return {
        "schema_version": sv,
        "updated_at": str(raw.get("updated_at") or ""),
        "snapshots": dict(snaps or {}),
        "history": list(hist or []),
    }


def load_flight_snapshots(trip_dir: str | Path) -> dict[str, Any]:
    """Strict read-only loader for `trips/<slug>/.review/flight-status.json`.

    Returns an empty store ONLY when the file does not exist; corrupt or unreadable files
    raise `CorruptStateError` and are left untouched on disk.
    """
    path = flight_status_path(trip_dir)
    return _read_store_strict(path)


def _observed_iso(observed_at: str | datetime | None) -> str:
    if observed_at is None or str(observed_at).strip() == "":
        return _utc_now().isoformat(timespec="seconds")
    if isinstance(observed_at, datetime):
        dt = observed_at if observed_at.tzinfo else observed_at.replace(tzinfo=timezone.utc)
        return dt.isoformat(timespec="seconds")
    return str(observed_at).strip()


def _parse_obs_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    return text if text else None


def _infer_status(delay_min: int) -> str:
    if delay_min > 0:
        return "delayed"
    if delay_min < 0:
        return "early"
    return "on_time"


def record_flight_snapshot(
    trip: dict[str, Any],
    *,
    trip_dir: str | Path,
    flight_id: str,
    local_date: str | None = None,
    origin: str | None = None,
    estimated_arr: str | None = None,
    estimated_dep: str | None = None,
    delay_min: int | None = None,
    terminal: str | None = None,
    gate: str | None = None,
    status: str | None = None,
    source: str | None = "manual",
    observed_at: str | datetime | None = None,
    offline: bool = True,
    as_of: Any = None,
    window: str = "T-1",
    clear: Iterable[str] = (),
    dry_run: bool = False,
) -> dict[str, Any]:
    """Record (or preview via `dry_run=True`) a flight snapshot in `.review/flight-status.json`.

    - Uses `flight_utils.resolve_flight_ref` & `flight_key` (never silently picks first on duplicate flight_no).
    - Uses `flight_utils.parse_eta` & `eta_delta_minutes` (cross-midnight & DST safe).
    - Reads, field-merges (`None` keeps prior; `0` resets on-time; older `observed_at` never
      overwrites newer snapshot), and atomically writes under ONE kernel lock.
    - Delegates delay cascade recalculation to `recheck.run_recheck`.
    - NEVER mutates `trip.json`.
    """
    if not isinstance(trip, dict):
        raise ValueError("trip 必须是字典对象。")

    flt = resolve_flight_ref(trip.get("flights") or [], flight_id, local_date=local_date, origin=origin)

    if delay_min is not None and (isinstance(delay_min, bool) or not isinstance(delay_min, (int, float))):
        raise ValueError(f"delay_min 必须为整数分钟数，收到：{delay_min!r}")

    fid = flight_key(flt)
    est_arr_in = _opt_str(estimated_arr)
    est_dep_in = _opt_str(estimated_dep)
    terminal_in = _opt_str(terminal)
    gate_in = _opt_str(gate)
    status_in = _opt_str(status)
    source_in = _opt_str(source) or "manual"

    ev = evaluate_flight(flt)
    dep_res, arr_res = ev["dep"], ev["arr"]
    arr_tz, arr_tz_name = resolve_tz_info(flt.get("arr_tz"), iata=flt.get("arr_iata"))
    dep_tz, dep_tz_name = resolve_tz_info(flt.get("dep_tz"), iata=flt.get("dep_iata"))

    timing_provided = (est_arr_in is not None) or (delay_min is not None) or (est_dep_in is not None)
    new_delay_min: int | None = None
    new_delay_basis: str | None = None
    new_est_arr_iso: str | None = None
    new_est_dep_iso: str | None = None

    # 1. Exact UTC delta from estimated_arr via flight_utils.parse_eta (cross-midnight & DST safe)
    if est_arr_in is not None:
        sched_arr = str(flt.get("arr_local") or "").strip()
        if sched_arr:
            eta_arr = parse_eta(est_arr_in, scheduled_local_iso=sched_arr, tz=arr_tz or flt.get("arr_tz") or flt.get("arr_iata"))
            new_est_arr_iso = eta_arr.isoformat(timespec="minutes")
            new_delay_min = eta_delta_minutes(eta_arr, scheduled_local_iso=sched_arr, tz=arr_tz or flt.get("arr_tz") or flt.get("arr_iata"))
            new_delay_basis = "estimated_arr_utc"
        else:
            # No scheduled arrival in trip.json; allow full ISO timestamp
            eta_arr = parse_eta(est_arr_in, scheduled_local_iso=est_arr_in, tz=arr_tz or flt.get("arr_tz") or flt.get("arr_iata"))
            new_est_arr_iso = eta_arr.isoformat(timespec="minutes")
            if delay_min is not None:
                new_delay_min = int(round(float(delay_min)))
                new_delay_basis = "manual_delay_min"
    elif delay_min is not None:
        new_delay_min = int(round(float(delay_min)))
        new_delay_basis = "manual_delay_min"
        if arr_res and arr_res.ok and arr_res.local_dt is not None:
            base_arr = arr_res.utc_dt.astimezone(arr_tz) if (arr_res.utc_dt and arr_tz) else arr_res.local_dt
            shifted_arr = shift_datetime_utc(base_arr, timedelta(minutes=new_delay_min), arr_tz)
            new_est_arr_iso = shifted_arr.isoformat(timespec="minutes")

    # 2. Resolve estimated_dep via parse_eta
    if est_dep_in is not None:
        sched_dep = str(flt.get("dep_local") or "").strip()
        if sched_dep:
            eta_dep = parse_eta(est_dep_in, scheduled_local_iso=sched_dep, tz=dep_tz or flt.get("dep_tz") or flt.get("dep_iata"))
            new_est_dep_iso = eta_dep.isoformat(timespec="minutes")
            if new_delay_basis is None:
                new_delay_min = eta_delta_minutes(eta_dep, scheduled_local_iso=sched_dep, tz=dep_tz or flt.get("dep_tz") or flt.get("dep_iata"))
                new_delay_basis = "estimated_dep_utc"
                if arr_res and arr_res.ok and arr_res.local_dt is not None:
                    base_arr = arr_res.utc_dt.astimezone(arr_tz) if (arr_res.utc_dt and arr_tz) else arr_res.local_dt
                    shifted_arr = shift_datetime_utc(base_arr, timedelta(minutes=new_delay_min), arr_tz)
                    new_est_arr_iso = shifted_arr.isoformat(timespec="minutes")
        else:
            eta_dep = parse_eta(est_dep_in, scheduled_local_iso=est_dep_in, tz=dep_tz or flt.get("dep_tz") or flt.get("dep_iata"))
            new_est_dep_iso = eta_dep.isoformat(timespec="minutes")
    elif delay_min is not None and dep_res and dep_res.ok and dep_res.local_dt is not None:
        base_dep = dep_res.utc_dt.astimezone(dep_tz) if (dep_res.utc_dt and dep_tz) else dep_res.local_dt
        shifted_dep = shift_datetime_utc(base_dep, timedelta(minutes=int(new_delay_min or 0)), dep_tz)
        new_est_dep_iso = shifted_dep.isoformat(timespec="minutes")

    links = official_flight_links(flt)
    obs_iso = _observed_iso(observed_at)
    obs_dt = _parse_obs_dt(obs_iso)
    store_path = flight_status_path(trip_dir)

    base_meta: dict[str, Any] = {
        "flight_id": fid,
        "carrier": str(flt.get("carrier") or ""),
        "flight_no": str(flt.get("flight_no") or ""),
        "flight_code": normalize_flight_code(flt) or fid,
        "dep_iata": str(flt.get("dep_iata") or ""),
        "arr_iata": str(flt.get("arr_iata") or ""),
        "dep_tz": dep_tz_name or str(flt.get("dep_tz") or ""),
        "arr_tz": arr_tz_name or str(flt.get("arr_tz") or ""),
        "scheduled_dep": str(flt.get("dep_local") or ""),
        "scheduled_arr": str(flt.get("arr_local") or ""),
        "links": links,
    }

    cascade_categories = {
        "flight_delay",
        "missed_last_transit",
        "missed_anchor",
        "late_checkin",
        "next_stop_conflict",
        "rest_compressed",
    }

    def _merge_fields_only(store: dict[str, Any]) -> tuple[dict[str, Any], bool, int | None]:
        prev_raw = store["snapshots"].get(fid)
        prev = dict(prev_raw) if isinstance(prev_raw, dict) else None

        # Prevent late-arriving older snapshot from overwriting newer state
        stale_ignored = False
        if prev is not None and obs_dt is not None:
            prev_dt = _parse_obs_dt(prev.get("observed_at"))
            if prev_dt is not None and obs_dt < prev_dt:
                stale_ignored = True

        if stale_ignored and prev is not None:
            effective_snap = dict(prev)
            raw_d = effective_snap.get("delay_min")
            eff_delay = int(raw_d) if isinstance(raw_d, (int, float)) and not isinstance(raw_d, bool) else None
            return effective_snap, True, eff_delay

        # P1-09: first gate/terminal-only update without timing info starts as status="unknown",
        # delay_min=None (never falsely inferring "on_time").
        default_terminal = str(flt.get("arr_terminal") or flt.get("dep_terminal") or "")
        seed: dict[str, Any] = {
            **base_meta,
            "estimated_dep": "",
            "estimated_arr": "",
            "delay_min": None,
            "delay_basis": "none",
            "terminal": default_terminal,
            "gate": "",
            "status": "unknown",
            "source": source_in,
            "observed_at": obs_iso,
        }
        if prev is not None:
            seed.update(prev)
            seed.update(base_meta)

        updates: dict[str, Any] = {
            "source": source_in,
            "observed_at": obs_iso,
        }
        if new_est_dep_iso is not None:
            updates["estimated_dep"] = new_est_dep_iso
        if new_est_arr_iso is not None:
            updates["estimated_arr"] = new_est_arr_iso
        if new_delay_min is not None:
            updates["delay_min"] = int(new_delay_min)
        if new_delay_basis is not None:
            updates["delay_basis"] = new_delay_basis
        if terminal_in is not None:
            updates["terminal"] = terminal_in
        if gate_in is not None:
            updates["gate"] = gate_in
        if status_in is not None:
            updates["status"] = status_in
        elif timing_provided and new_delay_min is not None:
            updates["status"] = _infer_status(int(new_delay_min))
        elif prev is None:
            updates["status"] = "unknown"

        merged = merge_status_fields(seed, updates, clear=clear)
        raw_d = merged.get("delay_min")
        eff_delay = int(raw_d) if isinstance(raw_d, (int, float)) and not isinstance(raw_d, bool) else None
        return merged, False, eff_delay

    def _run_cascade_unlocked(eff_delay: int | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        report = recheck.run_recheck(
            trip,
            trip_dir=trip_dir,
            window=window,
            flight_delays=({fid: eff_delay} if eff_delay is not None else None),
            offline=offline,
            as_of=as_of,
            write_cache=not dry_run,
        )
        diffs = [
            d for d in (report.get("diffs") or [])
            if isinstance(d, dict) and d.get("category") in cascade_categories
        ]
        return report, diffs

    def _attach_cascade(snap: dict[str, Any], report: dict[str, Any], diffs: list[dict[str, Any]]) -> None:
        flight_cascade = (report.get("flight_delays") or [{}])[0] if report.get("flight_delays") else {}
        snap["cascade_impacts"] = list(flight_cascade.get("impacts") or [])
        snap["cascade_high_count"] = sum(1 for d in diffs if d.get("severity") == "high")

    # Compute initial merge & run any network recheck strictly OUTSIDE file_write_lock (P1-09)
    pre_store = _read_store_strict(store_path)
    pre_snap, pre_stale, pre_delay = _merge_fields_only(pre_store)
    recheck_report, cascade_diffs = _run_cascade_unlocked(pre_delay)

    if dry_run:
        if not pre_stale:
            _attach_cascade(pre_snap, recheck_report, cascade_diffs)
        return {
            "ok": True,
            "dry_run": True,
            "written": False,
            "stale_ignored": pre_stale,
            "flight_id": fid,
            "delay_min": pre_snap.get("delay_min"),
            "delay_basis": str(pre_snap.get("delay_basis") or "none"),
            "snapshot": pre_snap,
            "links": links,
            "status_path": str(store_path),
            "cascade_diffs": cascade_diffs,
            "recheck": recheck_report,
            "trip_json_touched": False,
        }

    store_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = store_path.parent / FLIGHT_STATUS_LOCK_NAME
    last_computed_delay = pre_delay
    while True:
        need_recompute_delay: int | None = None
        should_retry = False
        with file_write_lock(lock_path):
            store = _read_store_strict(store_path)
            snapshot, stale_ignored, eff_delay = _merge_fields_only(store)
            if eff_delay != last_computed_delay:
                # Concurrent writer changed effective delay; release lock and recompute outside lock
                need_recompute_delay = eff_delay
                should_retry = True
            else:
                if not stale_ignored:
                    _attach_cascade(snapshot, recheck_report, cascade_diffs)
                store["schema_version"] = 1
                history = list(store.get("history") or [])
                if stale_ignored:
                    history.append({
                        "flight_id": fid,
                        "flight_code": snapshot.get("flight_code") or normalize_flight_code(flt) or fid,
                        "delay_min": new_delay_min,
                        "status": status_in or (_infer_status(new_delay_min) if new_delay_min is not None else "unknown"),
                        "estimated_arr": new_est_arr_iso or "",
                        "terminal": terminal_in or "",
                        "gate": gate_in or "",
                        "source": source_in,
                        "observed_at": obs_iso,
                        "stale_ignored": True,
                    })
                else:
                    store["updated_at"] = obs_iso
                    store["snapshots"][fid] = snapshot
                    history.append({
                        "flight_id": fid,
                        "flight_code": snapshot["flight_code"],
                        "delay_min": snapshot["delay_min"],
                        "status": snapshot["status"],
                        "estimated_arr": snapshot["estimated_arr"],
                        "terminal": snapshot["terminal"],
                        "gate": snapshot["gate"],
                        "source": snapshot["source"],
                        "observed_at": obs_iso,
                    })
                store["history"] = history[-MAX_HISTORY_ENTRIES:]
                atomic_write_json(store_path, store)
        if not should_retry:
            break
        recheck_report, cascade_diffs = _run_cascade_unlocked(need_recompute_delay)
        last_computed_delay = need_recompute_delay

    return {
        "ok": True,
        "dry_run": False,
        "written": not stale_ignored,
        "stale_ignored": stale_ignored,
        "flight_id": fid,
        "delay_min": snapshot.get("delay_min"),
        "delay_basis": str(snapshot.get("delay_basis") or "none"),
        "snapshot": snapshot,
        "links": links,
        "status_path": str(store_path),
        "cascade_diffs": cascade_diffs,
        "recheck": recheck_report,
        "trip_json_touched": False,
    }
