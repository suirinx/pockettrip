"""Read-only workflow status inspector and low-token AI trip slicer (inspect)."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any

from boundary import PROJECT_ROOT, assert_trip_file
from cli_layout import (
    _cli_attr,
    _is_symlink_or_junction,
    _output_layout,
    _print_json,
    _quote_cli_arg,
    _rel_to_base,
    _rel_to_trip,
    _resolve_handbook_html_path,
    _strip_heavy_blobs,
)


def _stat_sig(path: Any) -> tuple[int, int, int, int] | None:
    try:
        st = path.stat()
        return (int(st.st_dev), int(st.st_ino), int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return None


def cmd_status(args: argparse.Namespace) -> int:
    """Read-only workflow state machine inspector: validate -> draft -> final -> verify -> next_action."""
    from gate import (
        DIGEST_VERSION,
        V3_DIGEST_VERSION,
        _valid_plan_digests,
        build_manifest_path,
        check_draft_receipt,
        check_legacy_upgrade_eligibility,
        check_source_against_manifest,
        file_sha256,
        plan_digest,
        verify_build_manifest_match,
        verify_persisted_verify_receipt,
        verify_receipt_path,
    )
    from schema_model import normalize_trip
    from validator import validate_trip

    # Status inspects metadata/manifests/receipts without expanding external render assets so
    # an intact historical v3 handbook remains `ready` even if optional basemap JSON was removed.
    eff_assert_trip = _cli_attr("assert_trip_file", assert_trip_file)
    eff_resolve_hb = _cli_attr("_resolve_handbook_html_path", _resolve_handbook_html_path)
    eff_project_root = _cli_attr("PROJECT_ROOT", PROJECT_ROOT)
    eff_is_link = _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)
    resolved = eff_assert_trip(args.trip, allow_cache=args.allow_cache)
    raw_trip = json.loads(resolved.read_text(encoding="utf-8-sig"))
    trip = normalize_trip(raw_trip)
    trip_dir = resolved.parent
    rep = validate_trip(trip, trip_dir=trip_dir)
    dig = plan_digest(trip)

    m_path = build_manifest_path(trip_dir, "full")
    v_path = verify_receipt_path(trip_dir, "full")

    def _resolve_hb_for_manifest(mdata: dict[str, Any]) -> Any:
        if eff_resolve_hb is _resolve_handbook_html_path:
            from boundary import assert_trip_dir_output as _b_assert_trip_dir_out

            eff_assert_out = _cli_attr("assert_trip_dir_output", _b_assert_trip_dir_out)
            if isinstance(mdata.get("files"), dict):
                h_entry = mdata["files"].get("handbook_html")
                rel_hb = str(h_entry.get("path") or "").strip() if isinstance(h_entry, dict) else ""
                if rel_hb:
                    try:
                        return eff_assert_out(trip_dir / rel_hb, trip_dir, allow_cache=args.allow_cache)
                    except Exception:
                        pass
            layout_pref = str(raw_trip.get("output_layout") or "").strip().lower() if isinstance(raw_trip, dict) else ""
            preferred = trip_dir / ("final" if layout_pref == "portable" else "定稿") / ("handbook.html" if layout_pref == "portable" else "行程总规划.html")
            fallback = trip_dir / ("定稿" if layout_pref == "portable" else "final") / ("行程总规划.html" if layout_pref == "portable" else "handbook.html")
            chosen = preferred if preferred.is_file() or not fallback.is_file() else fallback
            return eff_assert_out(chosen, trip_dir, allow_cache=args.allow_cache)
        return eff_resolve_hb(trip_dir, trip_path=resolved, allow_cache=args.allow_cache)

    # Consistent-snapshot build + verify + historical eligibility evaluation:
    # - Never pre-resolve unused default dirs before reading manifest (preserves custom --out workflows & single patch calls).
    # - Up to 2 fast single-pass attempts + 1 uncached fallback; if drift persists after retries, invalidate ready state.
    manifest_present = False
    manifest_data: dict[str, Any] = {}
    m_bytes: bytes | None = None
    m_sha: str | None = None
    m_sig: tuple[int, int, int, int] | None = None
    handbook_path: Any = None
    handbook_exists = False
    hb_sha: str | None = None
    hb_size: int | None = None
    hb_sig: tuple[int, int, int, int] | None = None
    html_matched = False
    source_errors: list[str] = []
    source_changed = False
    manifest_plan_match = False
    final_current = False
    digest_version = DIGEST_VERSION
    render_mode = ""
    draft_mode = ""
    verify_present = False
    verify_current = False
    verify_meta: dict[str, Any] = {"present": False}
    historical_verified = False
    draft_ok = False
    draft_reason = ""
    draft_rec: dict[str, Any] | None = None
    v3_up_ok = False
    v2_up_ok = False
    snapshot_stable = False

    for attempt in range(3):
        use_precomputed = attempt < 2
        manifest_present = m_path.is_file() and not eff_is_link(m_path)
        manifest_data = {}
        m_bytes = None
        m_sha = None
        m_sig = None
        hb_sha = None
        hb_size = None
        hb_sig = None
        html_matched = False
        source_errors = []
        manifest_plan_match = False
        digest_version = DIGEST_VERSION
        render_mode = ""
        draft_mode = ""

        if manifest_present:
            try:
                m_sig = _stat_sig(m_path)
                m_bytes = m_path.read_bytes()
                m_sha = hashlib.sha256(m_bytes).hexdigest()
                parsed_m = json.loads(m_bytes.decode("utf-8-sig"))
                if isinstance(parsed_m, dict):
                    manifest_data = parsed_m
                    if manifest_data.get("digest_version") == V3_DIGEST_VERSION:
                        digest_version = V3_DIGEST_VERSION
                    manifest_plan_match = str(manifest_data.get("plan_digest") or "") in _valid_plan_digests(trip, digest_version)
                    rparams = manifest_data.get("render_params") if isinstance(manifest_data.get("render_params"), dict) else {}
                    render_mode = str(rparams.get("render_mode") or "full")
                    draft_mode = str(rparams.get("draft_mode") or render_mode)
            except Exception:
                manifest_data = {}

        handbook_path = _resolve_hb_for_manifest(manifest_data)
        handbook_exists = handbook_path.is_file() and not eff_is_link(handbook_path)
        hb_sig = _stat_sig(handbook_path) if handbook_exists else None

        if manifest_present:
            if handbook_exists:
                try:
                    hb_size = hb_sig[2] if hb_sig is not None else handbook_path.stat().st_size
                    hb_sha = file_sha256(handbook_path)
                except OSError:
                    hb_sha = None
                    hb_size = None
                    hb_sig = None
                html_matched, _, _ = verify_build_manifest_match(
                    m_path,
                    handbook_path,
                    trip=trip,
                    expected_digest_version=digest_version,
                    precomputed_manifest_bytes=m_bytes if use_precomputed else None,
                    precomputed_manifest_sha256=m_sha if use_precomputed else None,
                    precomputed_html_sha256=hb_sha if use_precomputed else None,
                    precomputed_html_size=hb_size if use_precomputed else None,
                )
            source_errors = check_source_against_manifest(resolved, (manifest_data if (use_precomputed and manifest_data) else m_path))
        source_changed = bool(manifest_present and source_errors)
        final_current = bool(manifest_present and handbook_exists and html_matched and not source_errors and manifest_plan_match)

        verify_present = v_path.is_file() and not eff_is_link(v_path)
        verify_current = False
        verify_meta = {"present": verify_present}
        vdata_for_upgrade: dict[str, Any] | None = None
        if verify_present:
            v_ok, v_reason, vdata = verify_persisted_verify_receipt(
                trip_dir,
                trip,
                m_path,
                handbook_path,
                v_path,
                expected_variant="full",
                expected_digest_version=digest_version,
                precomputed_manifest_sha256=m_sha if use_precomputed else None,
                precomputed_html_sha256=hb_sha if use_precomputed else None,
            )
            verify_current = bool(final_current and v_ok)
            if isinstance(vdata, dict):
                vdata_for_upgrade = vdata
                verify_meta.update({
                    "ok": bool(vdata.get("ok")),
                    "current": verify_current,
                    "verified_at": str(vdata.get("verified_at") or ""),
                    "check_codes": ((vdata.get("summary") or {}).get("check_codes") or {}) if isinstance(vdata.get("summary"), dict) else {},
                })
                if not verify_current:
                    verify_meta["reason"] = v_reason if not v_ok else "final_not_current"
            else:
                verify_meta["corrupt"] = True
                verify_meta["current"] = False
                verify_meta["reason"] = v_reason

        # A verified historical handbook stays usable independently of draft retention.
        historical_verified = digest_version == V3_DIGEST_VERSION and verify_current
        draft_ok, draft_reason, draft_rec = check_draft_receipt(
            trip_dir, trip, html_only=final_current and draft_mode == "html-only"
        )
        v3_up_ok = False
        v2_up_ok = False
        if not draft_ok:
            upgrade_trip = trip
            if any(
                isinstance(d, dict) and isinstance(d.get("basemap"), str) and d.get("basemap").strip()
                for d in (trip.get("days") or [])
            ):
                try:
                    from schema_model import load_trip_with_context

                    upgrade_trip, _, _ = load_trip_with_context(resolved, allow_cache=args.allow_cache)
                except Exception:
                    upgrade_trip = trip
            precomp_upgrade = (
                {
                    "manifest_data": manifest_data,
                    "manifest_sha256": m_sha,
                    "html_path": handbook_path,
                    "html_sha256": hb_sha,
                    "verify_data": vdata_for_upgrade,
                }
                if use_precomputed and manifest_present and manifest_data and m_sha
                else None
            )
            up_ok, _, up_ver = check_legacy_upgrade_eligibility(
                trip_dir, upgrade_trip, precomputed_status=precomp_upgrade
            )
            if not up_ok and upgrade_trip is not trip:
                up_ok, _, up_ver = check_legacy_upgrade_eligibility(
                    trip_dir, trip, precomputed_status=precomp_upgrade
                )
            v3_up_ok = bool(up_ok and up_ver == V3_DIGEST_VERSION)
            v2_up_ok = bool(up_ok and up_ver != V3_DIGEST_VERSION)

        # Post-snapshot drift guard covering manifest, HTML, verify receipt AND legacy eligibility checks.
        post_m_sig = _stat_sig(m_path) if (m_path.is_file() and not eff_is_link(m_path)) else None
        post_hb_sig = _stat_sig(handbook_path) if (handbook_path.is_file() and not eff_is_link(handbook_path)) else None
        if post_m_sig == m_sig and post_hb_sig == hb_sig:
            snapshot_stable = True
            break

    if not snapshot_stable:
        html_matched = False
        final_current = False
        verify_current = False
        historical_verified = False
        v2_up_ok = False
        v3_up_ok = False
        if verify_present:
            verify_meta["current"] = False
            verify_meta["reason"] = "snapshot_drift"
    confirmed = bool(isinstance(draft_rec, dict) and isinstance(draft_rec.get("confirmation"), dict) and draft_rec["confirmation"].get("confirmed_at"))

    rel_trip = _rel_to_base(resolved, eff_project_root)
    quoted_rel_trip = _quote_cli_arg(rel_trip)
    draft_is_html_only = bool(isinstance(draft_rec, dict) and draft_rec.get("draft_mode") == "html-only")
    final_flag_suffix = " --html-only" if draft_is_html_only else ""
    if not rep.ok:
        next_action = "fix_validation_errors"
        next_command = f"validate {quoted_rel_trip}"
    elif historical_verified:
        next_action = "ready"
        next_command = ""
    elif not draft_ok and not (v3_up_ok or v2_up_ok):
        next_action = "run_draft"
        next_command = f"draft {quoted_rel_trip}"
    elif not (draft_ok and confirmed):
        next_action = "run_final" if (v3_up_ok or v2_up_ok) else "confirm_and_run_final"
        next_command = f"final {quoted_rel_trip} --confirmed{final_flag_suffix}"
    elif not final_current or digest_version == V3_DIGEST_VERSION:
        next_action = "run_final"
        next_command = f"final {quoted_rel_trip} --confirmed{final_flag_suffix}"
    elif not verify_current:
        next_action = "run_verify"
        next_command = f"verify {quoted_rel_trip}"
    else:
        next_action = "ready"
        next_command = ""

    out: dict[str, Any] = {
        "stage": "status",
        "trip": trip_dir.name,
        "trip_id": str(trip.get("trip_id") or ""),
        "lang": str(trip.get("lang") or "zh"),
        "layout": _output_layout(trip)["mode"],
        "plan_digest": dig,
        "validate": {
            "ok": rep.ok,
            "errors": len(rep.errors),
            "warnings": len(rep.warnings),
        },
        "draft": {
            "valid": draft_ok,
            "confirmed": confirmed,
            "upgradable_from_legacy": bool(v3_up_ok or v2_up_ok),
            "reason": "" if draft_ok or historical_verified else draft_reason,
        },
        "final": {
            "manifest_present": manifest_present,
            "handbook_rel": _rel_to_trip(handbook_path, trip_dir),
            "handbook_exists": handbook_exists,
            "html_matched": html_matched,
            "source_changed": source_changed,
            "source_errors": source_errors,
            "render_mode": render_mode,
            "current": final_current,
        },
        "verify": verify_meta,
        "next_action": next_action,
        "next_command": next_command,
        "historical_verified": historical_verified,
    }
    if historical_verified:
        out.update({
            "historical_digest_version": digest_version,
            "upgrade_available": True,
            "hint": (
                "历史 v3 定稿与验收完好可用，按需可执行 final 升级至 v4。"
                if draft_ok or v3_up_ok else "历史 v3 定稿与验收完好可用。如需升级至 v4，请先重新审阅初稿，再执行 final。"
            ),
        })
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    """Low-token read-only trip slicer for AI agents (--summary | --day | --stop | --pending)."""
    from schema_model import load_trip_with_context
    from stop_policy import evaluate_stop_policy, is_cancelled_status, is_optional_stop

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    days = [d for d in (trip.get("days") or []) if isinstance(d, dict)]
    brief = bool(getattr(args, "brief", False))

    if args.day:
        ref = str(args.day).strip()
        id_matches: list[tuple[int, dict[str, Any], str]] = []
        date_matches: list[tuple[int, dict[str, Any], str]] = []
        for idx, d in enumerate(days, 1):
            did = str(d.get("day_id") or f"d{idx}")
            if ref == did or ref == str(idx) or ref == f"day-{idx}":
                id_matches.append((idx, d, did))
            elif ref and ref == str(d.get("date") or "").strip():
                date_matches.append((idx, d, did))
        matches = id_matches if id_matches else date_matches
        if not matches:
            print(f"错误：找不到匹配的日程 {ref!r}（可传 day_id 如 d1、序号 1 或日期 YYYY-MM-DD）。", file=sys.stderr)
            return 2
        if len(matches) > 1:
            cands = ", ".join(m[2] for m in matches)
            print(f"错误：日程选择器 {ref!r} 存在歧义（匹配到多个日程：{cands}），请改传唯一 day_id。", file=sys.stderr)
            return 2
        matched_idx, matched_day, _ = matches[0]
        out = {
            "stage": "inspect",
            "mode": "day",
            "trip": trip_dir.name,
            "day_index": matched_idx,
            "day": _strip_heavy_blobs(matched_day),
        }
        _print_json(out, brief=brief)
        return 0

    if args.stop:
        target_raw = str(args.stop).strip()
        qual_day = ""
        target_id = target_raw
        if ":" in target_raw:
            left, right = target_raw.split(":", 1)
            if left.strip() and right.strip():
                qual_day = left.strip()
                target_id = right.strip()
        stop_matches: list[tuple[int, dict[str, Any], str, int, dict[str, Any], str]] = []
        for d_idx, d in enumerate(days, 1):
            did = str(d.get("day_id") or f"d{d_idx}")
            if qual_day and qual_day not in (did, str(d_idx), f"day-{d_idx}", str(d.get("date") or "").strip()):
                continue
            for s_idx, s in enumerate(d.get("stops") or [], 1):
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("stop_id") or s.get("id") or f"{did}-s{s_idx:02d}")
                if sid == target_id or str(s.get("name") or "").strip() == target_id:
                    stop_matches.append((d_idx, d, did, s_idx, s, sid))
        if not stop_matches:
            print(f"错误：找不到匹配的站点 {target_raw!r}（跨日同名/同 ID 可传 day_id:stop_id 如 d2:s01）。", file=sys.stderr)
            return 2
        if len(stop_matches) > 1:
            cands = ", ".join(f"{m[2]}:{m[5]}" for m in stop_matches)
            print(f"错误：站点选择器 {target_raw!r} 存在歧义（匹配到多个站点：{cands}），请使用 day_id:stop_id 精确指定。", file=sys.stderr)
            return 2
        d_idx, d, did, s_idx, s, _ = stop_matches[0]
        from stop_policy import stop_booking_refs

        bk_ids = set(stop_booking_refs(s))
        linked_bks = [
            b for b in (trip.get("bookings") or [])
            if isinstance(b, dict) and (str(b.get("id") or "") in bk_ids or str(b.get("booking_id") or "") in bk_ids)
        ]
        out = {
            "stage": "inspect",
            "mode": "stop",
            "trip": trip_dir.name,
            "day_index": d_idx,
            "day_id": did,
            "date": d.get("date"),
            "city": d.get("city"),
            "stop_index": s_idx,
            "stop": _strip_heavy_blobs(s),
            "policy": evaluate_stop_policy(s),
            "linked_bookings": linked_bks,
        }
        _print_json(out, brief=brief)
        return 0

    if args.pending:
        pending_bookings = [
            {k: b.get(k) for k in ("id", "name", "when", "requirement", "action_by", "status") if b.get(k)}
            for b in (trip.get("bookings") or [])
            if isinstance(b, dict)
            and not is_cancelled_status(b.get("status"))
            and str(b.get("status") or "").strip().lower() not in ("booked", "confirmed", "已订", "已确认", "已购", "已出票")
        ]
        pending_stays = [
            {k: st.get(k) for k in ("id", "name", "nights", "status", "free_cancel_until") if st.get(k)}
            for st in (trip.get("stays") or [])
            if isinstance(st, dict)
            and not is_cancelled_status(st.get("status"))
            and str(st.get("status") or "").strip().lower() not in ("booked", "confirmed", "已订", "已确认")
        ]
        missing_coords = []
        for d_idx, d in enumerate(days, 1):
            did = str(d.get("day_id") or f"d{d_idx}")
            for s_idx, s in enumerate(d.get("stops") or [], 1):
                if isinstance(s, dict) and (s.get("lat") is None or s.get("lon") is None):
                    missing_coords.append({"day_id": did, "stop_id": s.get("stop_id") or f"{did}-s{s_idx:02d}", "name": s.get("name", "")})
        out = {
            "stage": "inspect",
            "mode": "pending",
            "trip": trip_dir.name,
            "pending_bookings": pending_bookings,
            "pending_stays": pending_stays,
            "assumptions": trip.get("assumptions") or [],
            "missing_coords": missing_coords,
        }
        _print_json(out, brief=brief)
        return 0

    day_rows = []
    for idx, d in enumerate(days, 1):
        stops = [s for s in (d.get("stops") or []) if isinstance(s, dict)]
        day_rows.append({
            "day_index": idx,
            "day_id": str(d.get("day_id") or f"d{idx}"),
            "date": d.get("date", ""),
            "city": d.get("city", ""),
            "title": d.get("title", ""),
            "stops": len(stops),
            "optional_stops": sum(1 for s in stops if is_optional_stop(s)),
            "meals": len([m for m in (d.get("meals") or []) if isinstance(m, dict) and m.get("picks")]),
        })
    out = {
        "stage": "inspect",
        "mode": "summary",
        "trip": trip_dir.name,
        "trip_id": str(trip.get("trip_id") or ""),
        "title": str(trip.get("title") or ""),
        "destination": str(trip.get("destination") or ""),
        "lang": str(trip.get("lang") or "zh"),
        "layout": _output_layout(trip)["mode"],
        "counts": {
            "days": len(days),
            "stops": sum(r["stops"] for r in day_rows),
            "stays": len(trip.get("stays") or []),
            "bookings": len(trip.get("bookings") or []),
            "flights": len(trip.get("flights") or []),
            "shopping": len(trip.get("shopping") or []),
            "assumptions": len(trip.get("assumptions") or []),
            "sources": len(trip.get("sources") or []),
        },
        "days": day_rows,
    }
    _print_json(out, brief=brief)
    return 0
