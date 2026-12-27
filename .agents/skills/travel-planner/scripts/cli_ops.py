"""On-trip, pre-trip & post-trip operational CLI subcommands (offers, bookings, ledger, watch, recheck, archive, home)."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any
from zoneinfo import ZoneInfo

from boundary import (
    BoundaryError,
    CACHE_ROOT,
    PROJECT_ROOT,
    assert_exact_file_target,
    assert_private_output,
    assert_safe_output_subdir,
    assert_trip_dir_output,
    assert_trip_file,
    real_path,
    resolve_library_root,
)
from cli_layout import (
    _cli_attr,
    _compact_summary,
    _exclusive_mode,
    _expected_trip_id,
    _output_layout,
    _print_json,
    _rel_to_base,
    _rel_to_trip,
    _resolve_trip_input,
    _trip_base_currency,
    safe_name,
)


def _load_offer_payload(raw: str, trip_dir: Path, *, allow_cache: bool) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        raise ValueError("--add-json 不能为空。")
    if text[0] in "{[":
        payload = json.loads(text)
    else:
        cand = Path(text)
        if not cand.is_absolute():
            cand = (trip_dir / cand) if (trip_dir / cand).is_file() else cand.resolve()
        src = _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(cand, trip_dir, allow_cache=allow_cache)
        if not src.is_file():
            raise FileNotFoundError(f"找不到报价 JSON 文件：{src.name}")
        payload = json.loads(src.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict) and ("flights" in payload or "hotels" in payload) and "fees" not in payload:
        items: list[dict[str, Any]] = []
        for f in payload.get("flights") or []:
            if isinstance(f, dict):
                items.append({**f, "mode": "flight"})
        for h in payload.get("hotels") or []:
            if isinstance(h, dict):
                items.append({**h, "mode": "hotel"})
        return items
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list) and all(isinstance(x, dict) for x in payload):
        return list(payload)
    raise ValueError("--add-json 必须是报价对象、对象数组，或含 flights/hotels 数组的对象。")


def _compact_offer(o: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "observation_id", "pick_label", "is_selected", "currency", "total_cash", "known_cash_total",
        "has_unknown_core_fee", "unknown_fee_fields",
        # flight
        "airline", "flight_no", "origin", "destination", "depart_local", "arrive_local", "duration_min", "stops",
        "baggage_badge", "checked_bag_needed",
        # hotel
        "name", "property_type_badge", "area", "checkin", "checkout", "nights", "nightly_cash",
        "transit_min_to_hub", "free_cancel_until",
        # v5.0 overnight real cost (hotel mode only; absent on legacy offers)
        "overnight_total_cash", "overnight_known_cash_total", "overnight_has_unknown", "sleep_min", "checkin_risk",
    )
    out = {k: o[k] for k in keys if k in o and o[k] not in (None, "", [])}
    for k in ("total_cash", "has_unknown_core_fee"):
        if k in o:
            out[k] = o[k]
    if "overnight" in o:
        for k in ("overnight_total_cash", "overnight_has_unknown"):
            if k in o:
                out[k] = o[k]
    return out


def _ranked_view(
    data: dict[str, Any],
    mode: str,
    *,
    include_checked_bag: bool,
    filter_currency: str | None = None,
) -> dict[str, Any]:
    import quotes as quotes_mod

    curr = (filter_currency or "").strip().upper() or None
    if mode == "flight":
        r = quotes_mod.rank_flight_offers(data, include_checked_bag=include_checked_bag, currency=curr)
    else:
        r = quotes_mod.rank_hotel_offers(data, currency=curr)
    return {
        "mode": mode,
        "filter_currency": curr,
        "currencies": r.get("currencies") or [],
        "currency_mixed": bool(r.get("currency_mixed")),
        "total_candidates": r.get("total_candidates", 0),
        "eligible_for_cheapest": r.get("eligible_for_cheapest", 0),
        "picks": [
            {"pick_key": p["pick_key"], "pick_label": p["pick_label"], "observation_id": p["observation_id"]}
            for p in r.get("picks") or []
        ],
        "ranked": [_compact_offer(o) for o in r.get("ranked") or []],
        "warnings": r.get("warnings") or [],
    }


def cmd_offers(args: argparse.Namespace) -> int:
    import quotes as quotes_mod

    resolved = _cli_attr("assert_trip_file", assert_trip_file)(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    # quotes.json must stay inside this trip's own folder (never touches trip.json / plan_digest)
    _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(quotes_mod.quotes_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
    modes = [args.mode] if args.mode else list(quotes_mod.MODES)
    out: dict[str, Any] = {"stage": "offers", "trip": trip_dir.name}
    did_action = False

    if args.add_json:
        did_action = True
        added = []
        for item in _load_offer_payload(args.add_json, trip_dir, allow_cache=args.allow_cache):
            m = str(item.get("mode") or args.mode or "").strip().lower()
            if m not in quotes_mod.MODES:
                raise ValueError("新增报价需通过 --mode flight|hotel 或每项 \"mode\" 字段显式区分机票与住宿（二者永不捆绑）。")
            payload = {k: v for k, v in item.items() if k != "mode"}
            rec = quotes_mod.add_flight_offer(trip_dir, payload) if m == "flight" else quotes_mod.add_hotel_offer(trip_dir, payload)
            added.append({"mode": m, **_compact_offer(rec)})
        out["added"] = added

    if args.live_fli:
        did_action = True
        if not (args.origin and args.destination and args.depart):
            raise ValueError("--live-fli 需要同时提供 --origin、--destination 与 --depart。")
        live = quotes_mod.fetch_live_fli_offers(
            origin=args.origin,
            destination=args.destination,
            depart_date=args.depart,
            return_date=args.return_date or "",
            currency=args.currency,
        )
        stored = []
        if live.get("ok") and live.get("offers"):
            for off in live["offers"]:
                stored.append(_compact_offer(quotes_mod.add_flight_offer(trip_dir, off)))
        out["live_fli"] = {
            "ok": bool(live.get("ok")),
            "capability": live.get("capability"),
            "fetched_at": live.get("fetched_at"),
            "stored": stored,
            "fallback_links": live.get("fallback_links") or [],
            "error": live.get("error") or "",
        }

    if args.select:
        did_action = True
        if not args.mode:
            raise ValueError("--select 需配合 --mode flight|hotel 指明冻结机票还是住宿选择。")
        sel = quotes_mod.select_offer(trip_dir, args.mode, args.select)
        out["selected"] = {
            "mode": sel["mode"],
            "observation_id": sel["observation_id"],
            "status": sel["status"],
            "selected_at": sel["selected_at"],
            "note": "仅冻结选择快照，不代表已订/已付；严禁代为下单付款。",
        }

    if args.links:
        did_action = True
        out["links"] = {
            m: quotes_mod.build_search_links(
                m,
                origin=args.origin or "",
                destination=args.destination or "",
                depart_date=args.depart or "",
                return_date=args.return_date or "",
                checkin=args.checkin or "",
                checkout=args.checkout or "",
                guests=args.guests,
            )
            for m in modes
        }

    data = quotes_mod.load_quotes(trip_dir)
    if args.summary or not did_action:
        f_curr = getattr(args, "filter_currency", None)
        out["summary"] = {
            m: _ranked_view(data, m, include_checked_bag=args.include_checked_bag, filter_currency=f_curr)
            for m in modes
        }
        out["selections"] = {
            m: (
                {"observation_id": s.get("observation_id"), "status": s.get("status"), "selected_at": s.get("selected_at")}
                if isinstance(s := (data.get("selections") or {}).get(m), dict) else None
            )
            for m in modes
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _compact_advice_brief(res: dict[str, Any], route_advice_mod: Any) -> dict[str, Any]:
    helper = getattr(route_advice_mod, "compact_advice_brief", None)
    if callable(helper):
        return helper(res)
    out = {k: v for k, v in res.items() if not str(k).startswith("_")}
    out["brief"] = True
    if isinstance(out.get("kept_locked_anchors"), list):
        out["kept_locked_anchors"] = [
            a.get("stop_id") or a.get("entity_id") or a.get("name")
            for a in out["kept_locked_anchors"]
            if isinstance(a, dict)
        ]
    if isinstance(out.get("matched_alternatives"), list):
        out["matched_alternatives"] = [
            a.get("option_id") or a.get("when") or a.get("replace")
            for a in out["matched_alternatives"]
            if isinstance(a, dict)
        ]
    return out


def _compact_recheck_brief(res: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"brief": True}
    for key in ("ok", "window", "as_of", "offline", "write_cache", "trip_json_touched"):
        if key in res:
            out[key] = res[key]
    w = res.get("weather")
    if isinstance(w, dict):
        days_brief = []
        for d in w.get("days") or []:
            if isinstance(d, dict):
                days_brief.append({
                    k: d.get(k)
                    for k in ("day_id", "date", "city", "precip_mm", "precip_prob_max", "rain_risk", "stale", "source")
                    if d.get(k) not in (None, "")
                })
        out["weather"] = {
            k: w.get(k)
            for k in ("status", "stale", "cached_at", "skipped_tbd", "errors")
            if w.get(k) not in (None, "", [])
        }
        if days_brief:
            out["weather"]["days"] = days_brief
    diffs = res.get("diffs")
    if isinstance(diffs, list):
        out["diffs"] = [
            {
                k: d.get(k)
                for k in ("category", "severity", "affected_days", "summary", "message", "stale")
                if d.get(k) not in (None, "", [])
            }
            for d in diffs
            if isinstance(d, dict)
        ]
    for key in ("stale_assumptions", "flight_impacts", "warnings", "summary"):
        if res.get(key):
            out[key] = res[key]
    return out


def _compact_flight_delay_brief(out: dict[str, Any]) -> dict[str, Any]:
    brief: dict[str, Any] = {"brief": True}
    for key in ("stage", "mode", "trip", "ok", "flight_id", "status_path", "trip_json_touched", "hint"):
        if key in out and out[key] not in (None, ""):
            brief[key] = out[key]
    snap = out.get("snapshot")
    if isinstance(snap, dict):
        brief["snapshot"] = {
            k: snap.get(k)
            for k in ("flight_id", "flight_no", "status", "delay_min", "estimated_dep", "estimated_arr", "terminal", "gate", "updated_at")
            if snap.get(k) not in (None, "")
        }
    rc = out.get("recheck")
    if isinstance(rc, dict):
        brief["recheck"] = _compact_recheck_brief(rc)
    for key in ("warnings", "errors"):
        if out.get(key):
            brief[key] = out[key]
    return brief


def _compact_home_brief(out: dict[str, Any]) -> dict[str, Any]:
    brief: dict[str, Any] = {"brief": True}
    for key in ("stage", "mode", "trip", "pack", "ok", "status", "operation_id", "trip_id", "hint"):
        if key in out and out[key] not in (None, ""):
            brief[key] = out[key]
    brief["field_notes_count"] = out.get("field_notes_count", 0)
    brief["unmatched_field_notes"] = out.get("unmatched_field_notes", [])
    for key in ("counts", "unmatched_entities", "warnings", "errors", "recovered"):
        if out.get(key) not in (None, "", []):
            brief[key] = out[key]
    led = out.get("ledger")
    if isinstance(led, dict):
        brief["ledger"] = {
            k: led.get(k)
            for k in ("ok", "status", "added", "skipped_duplicates", "conflicts")
            if led.get(k) not in (None, "", [])
        }
        if isinstance(led.get("summary"), dict):
            brief["ledger"]["net_display"] = led["summary"].get("net_display", "")
    arch = out.get("archive")
    if isinstance(arch, dict):
        brief["archive"] = {
            k: arch.get(k)
            for k in ("ok", "cities_count", "flown_km", "recap_trip_path")
            if arch.get(k) not in (None, "")
        }
    pp = out.get("preferences_proposals")
    if isinstance(pp, dict):
        brief["preferences_proposals"] = {
            "prefs_sha256": pp.get("prefs_sha256", ""),
            "proposal_ids": [p.get("proposal_id") or p.get("id") for p in (pp.get("proposals") or []) if isinstance(p, dict)],
        }
    return brief


def cmd_import_booking(args: argparse.Namespace) -> int:
    """v4.0 voucher back-fill: default dry-run preview; --apply commits trip.json (non-sensitive fields),
    private/vouchers_index.json, and real payment ledger events inside one OS-locked transaction."""
    import booking_import as booking_mod

    apply = _exclusive_mode(args)
    resolved = _cli_attr("assert_trip_file", assert_trip_file)(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent

    def _src(raw: str | None) -> str | None:
        if not raw:
            return None
        cand = Path(raw)
        if not cand.is_absolute() and (trip_dir / cand).exists():
            cand = trip_dir / cand
        return str(cand)

    file_path = _src(args.file)
    gmail_path = _src(args.gmail_payload)
    prev = booking_mod.preview_booking_import(
        resolved,
        file_path=file_path,
        gmail_payload_path=gmail_path,
        record_payment=args.record_payment,
        allow_cache=args.allow_cache,
    )
    out: dict[str, Any] = {"stage": "import-booking", "trip": trip_dir.name, "mode": "apply" if apply else "dry-run"}
    if not apply:
        out.update({k: v for k, v in prev.items() if not str(k).startswith("_")})
        out["apply_guard"] = {
            "expected_base_revision": prev.get("base_data_revision"),
            "expected_trip_sha256": prev.get("trip_sha256"),
            "expected_source_sha256": prev.get("source_sha256"),
            "record_payment": bool(prev.get("record_payment", args.record_payment)),
        }
        out["hint"] = (
            "预览模式未写盘（trip.json / private/ 均未改动）；核对脱敏预览无误后追加 --apply"
            "（可加 --expected-base-revision / --expected-trip-sha / --expected-source-sha 绑定本次预览）。到店付默认记 0。"
        )
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0 if prev.get("ok", True) else 2

    exp_rev = args.expected_base_revision if args.expected_base_revision is not None else prev.get("base_data_revision")
    exp_trip_sha = args.expected_trip_sha or prev.get("trip_sha256")
    exp_src_sha = args.expected_source_sha or prev.get("source_sha256")
    try:
        res = booking_mod.apply_booking_import(
            resolved,
            file_path=file_path,
            gmail_payload_path=gmail_path,
            expected_base_revision=exp_rev,
            expected_trip_sha256=exp_trip_sha,
            expected_source_sha256=exp_src_sha,
            record_payment=args.record_payment,
            allow_cache=args.allow_cache,
        )
    except booking_mod.BaselineConflictError:
        print("拦截：行程或确认单原文件自预览后已发生变化，请重新 --dry-run 预览后再 --apply。", file=sys.stderr)
        return 6

    out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    led = out.get("ledger")
    if isinstance(led, dict) and isinstance(led.get("summary"), dict):
        led = dict(led)
        led["summary"] = _compact_summary(led["summary"])
        out["ledger"] = led
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if res.get("ok", True) else 1


def cmd_merge_ledger(args: argparse.Namespace) -> int:
    import ledger as ledger_mod
    from schema_model import load_trip_with_context

    apply = _exclusive_mode(args)
    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    _cli_attr("assert_private_output", assert_private_output)(ledger_mod.ledger_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
    src = _resolve_trip_input(args.draft, trip_dir, allow_cache=args.allow_cache)
    draft = json.loads(src.read_text(encoding="utf-8-sig"))
    base = _trip_base_currency(trip)
    exp_tid = _expected_trip_id(trip, trip_dir)
    out: dict[str, Any] = {"stage": "merge-ledger", "trip": trip_dir.name, "draft": src.name, "mode": "apply" if apply else "dry-run"}
    if not apply:
        prev = ledger_mod.preview_merge_ledger(
            trip_dir,
            draft,
            base_currency=base,
            expected_trip_id=exp_tid,
            allow_cache=args.allow_cache,
        )
        out.update({
            "ok": prev["ok"],
            "operation_id": prev["operation_id"],
            "to_add": [e["event_id"] for e in prev["to_add"]],
            "skipped_duplicates": prev["skipped_duplicates"],
            "conflicts": prev["conflicts"],
            "errors": prev["errors"],
            "projected_summary": _compact_summary(prev["projected_summary"]),
            "hint": "预览模式未写盘；确认无误后追加 --apply 幂等合并至 private/ledger.json（同 event_id 自动跳过）。",
        })
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if prev["ok"] else 2
    try:
        res = ledger_mod.apply_merge_ledger(
            trip_dir,
            draft,
            base_currency=base,
            operation_id=args.operation_id or None,
            expected_trip_id=exp_tid,
            allow_cache=args.allow_cache,
        )
    except ledger_mod.LedgerConflictError as exc:
        print(f"拦截：{exc}", file=sys.stderr)
        return 6
    out.update({
        "ok": True,
        "status": res["status"],
        "operation_id": res["operation_id"],
        "added": res["added"],
        "skipped_duplicates": res["skipped_duplicates"],
        "recovered": res.get("recovered") or [],
        "summary": _compact_summary(res["summary"]),
    })
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _compact_watch(w: dict[str, Any]) -> dict[str, Any]:
    keys = ("watch_id", "mode", "label", "status", "capability", "currency", "target_price", "drop_pct",
            "expires_on", "query", "baseline_price", "best_price", "last_price", "last_checked_at",
            "last_error", "consecutive_failures", "next_run_after")
    out = {k: w[k] for k in keys if k in w and w[k] not in (None, "", [])}
    out["alerts"] = len(w.get("alert_history") or [])
    out["observations"] = len(w.get("observations") or [])
    return out


def _fixture_fetcher(src: Path):
    """Offline/replay fetcher: serve a saved {ok, capability, offers[]} payload (or {flight:{...}, hotel:{...}})."""
    payload = json.loads(src.read_text(encoding="utf-8-sig"))

    def fetch(watch: dict[str, Any]) -> dict[str, Any]:
        data = payload.get(watch.get("mode")) if isinstance(payload, dict) and watch.get("mode") in payload else payload
        if not isinstance(data, dict):
            return {"ok": False, "capability": "live_quote", "error": "fixture 结构无效"}
        out = dict(data)
        out.setdefault("replay", True)
        return out

    return fetch


def _offline_fetcher(watch: dict[str, Any]) -> dict[str, Any]:
    return {"ok": False, "capability": "live_quote", "offers": [], "error": "离线模式：本次未联网扫价，不记录任何价格点。"}


def cmd_watch(args: argparse.Namespace) -> int:
    import quotes as quotes_mod

    apply = _exclusive_mode(args)
    resolved = _cli_attr("assert_trip_file", assert_trip_file)(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(quotes_mod.quotes_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
    wants_write = bool(args.add_flight or args.add_hotel or args.run)
    out: dict[str, Any] = {"stage": "watch", "trip": trip_dir.name}
    if wants_write:
        out["mode"] = "apply" if apply else "dry-run"
    did_action = False

    if args.add_flight or args.add_hotel:
        did_action = True
        if args.add_flight and args.add_hotel:
            raise ValueError("--add-flight 与 --add-hotel 需分开添加（机票与住宿永不捆绑）。")
        if args.add_flight:
            if not (args.origin and args.destination and args.depart):
                raise ValueError("--add-flight 需要同时提供 --origin、--destination 与 --depart。")
            mode = "flight"
            query: dict[str, Any] = {"origin": args.origin, "destination": args.destination, "depart_date": args.depart}
            if args.return_date:
                query["return_date"] = args.return_date
        else:
            if not (args.destination and args.checkin and args.checkout):
                raise ValueError("--add-hotel 需要同时提供 --destination、--checkin 与 --checkout。")
            mode = "hotel"
            query = {"destination": args.destination, "checkin": args.checkin, "checkout": args.checkout}
        if args.adapter:
            query["adapter"] = args.adapter
        w = quotes_mod.add_watch(
            trip_dir,
            mode=mode,
            target_price=args.target_price,
            currency=args.currency,
            expires_on=args.expires_on or "",
            drop_pct=args.drop_pct,
            query=query,
            timezone_name=args.timezone,
            label=args.label or "",
            dry_run=not apply,
        )
        out["added"] = _compact_watch(w)
        if not apply:
            out["hint"] = "预览模式未写盘（quotes.json 未改动）；确认后追加 --apply 落盘。"

    if args.run:
        did_action = True
        if not apply:
            res = quotes_mod.run_watches(trip_dir, fetcher=None, force=args.force, dry_run=True)
            out["run"] = {
                "ran_at": res.get("ran_at"),
                "evaluated": res.get("evaluated", 0),
                "expired": res.get("expired") or [],
                "alerts": [],
                "results": [
                    {k: r.get(k) for k in ("watch_id", "status", "reason") if r.get(k) not in (None, "")}
                    for r in (res.get("results") or []) if isinstance(r, dict)
                ],
                "trip_json_touched": False,
                "dry_run": True,
            }
            out["hint"] = "预览模式未联网也未写盘；确认后追加 --apply 执行扫价并写入 quotes.json。"
        else:
            if args.fixture:
                fetcher = _fixture_fetcher(_resolve_trip_input(args.fixture, trip_dir, allow_cache=args.allow_cache))
            elif args.offline:
                fetcher = _offline_fetcher
            else:
                fetcher = None
            res = quotes_mod.run_watches(trip_dir, fetcher=fetcher, force=args.force)
            out["run"] = {
                "ran_at": res.get("ran_at"),
                "evaluated": res.get("evaluated"),
                "expired": res.get("expired") or [],
                "alerts": res.get("alerts") or [],
                "results": [
                    {
                        k: r.get(k)
                        for k in ("watch_id", "status", "price", "error", "deduped", "reason", "rejected", "reject_reasons", "late_arrival", "duplicate")
                        if r.get(k) not in (None, "", [])
                    }
                    for r in (res.get("results") or []) if isinstance(r, dict)
                ],
                "trip_json_touched": bool(res.get("trip_json_touched")),
            }

    if args.schedule_hint:
        did_action = True
        hint = quotes_mod.watch_schedule_hint(resolved, cron=args.cron) if args.cron else quotes_mod.watch_schedule_hint(resolved)
        if isinstance(hint, dict) and isinstance(hint.get("command"), str) and "--apply" not in hint["command"]:
            hint = dict(hint)
            hint["command"] = hint["command"].replace(" --run", " --run --apply", 1)
            if isinstance(hint.get("slash_command"), str) and "--apply" not in hint["slash_command"]:
                hint["slash_command"] = hint["slash_command"].replace(" --run", " --run --apply", 1)
        out["schedule_hint"] = hint

    if args.list or not did_action:
        watches = quotes_mod.list_watches(trip_dir) if quotes_mod.quotes_path(trip_dir).is_file() else []
        out["watches"] = [_compact_watch(w) for w in watches]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_recheck(args: argparse.Namespace) -> int:
    import recheck as recheck_mod
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    delays = recheck_mod.parse_flight_delays(args.flight_delay or [])
    res = recheck_mod.run_recheck(
        trip,
        trip_dir=trip_dir,
        window=args.window,
        flight_delays=delays,
        offline=args.offline,
        as_of=args.as_of or None,
        write_cache=bool(getattr(args, "write_cache", False)),
    )
    out = {"stage": "recheck", "trip": trip_dir.name}
    if getattr(args, "brief", False):
        out.update(_compact_recheck_brief(res))
    else:
        out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
        weather = out.get("weather")
        if isinstance(weather, dict) and weather.get("cache_path"):
            weather = dict(weather)
            weather["cache_path"] = _rel_to_trip(weather["cache_path"], trip_dir)
            out["weather"] = weather
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


def cmd_sync_calendar(args: argparse.Namespace) -> int:
    import calendar_sync as calendar_mod
    from schema_model import load_trip_with_context

    apply = _exclusive_mode(args)
    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    # calendar-sync state lives in .review/ and fallback .ics in 扩展导出/ (both inside this trip folder)
    _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(calendar_mod.state_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
    binding = calendar_mod.resolve_sync_binding(
        trip_dir,
        account=args.account or "",
        calendar_id=args.calendar_id,
        trip_id=calendar_mod.trip_identity(trip),
    )
    provider = calendar_mod.GCalendarCLIProvider(
        binary="__travel_no_provider__" if args.fallback_ics else "gcalendar",
        account=binding["account"],
    )
    plan = calendar_mod.plan_calendar_sync(
        trip,
        trip_dir=trip_dir,
        provider=None if args.fallback_ics else provider,
        calendar_id=args.calendar_id,
        account=args.account or "",
    )
    out: dict[str, Any] = {
        "stage": "sync-calendar",
        "trip": trip_dir.name,
        "mode": "apply" if apply else "dry-run",
        "calendar_id": plan.get("calendar_id"),
        "trip_id": plan.get("trip_id"),
        "has_persisted_trip_id": bool(plan.get("has_persisted_trip_id")),
        "requires_migrate_ids": bool(plan.get("requires_migrate_ids")),
        "remote_listing": plan.get("remote_listing"),
        "counts": plan.get("counts"),
        "actions": [
            {k: a.get(k) for k in ("action", "logical_key", "summary", "start", "reason") if a.get(k) not in (None, "")}
            for a in (plan.get("actions") or []) if isinstance(a, dict)
        ],
        "milestones": len(plan.get("milestones") or []),
        "binding_mismatch": plan.get("binding_mismatch"),
        "warnings": plan.get("warnings") or [],
    }
    if not apply:
        out["hint"] = "预览模式未写日历也未写状态文件；确认后追加 --apply（gcalendar 不可用或 --fallback-ics 时自动输出 .ics 供手动导入）。"
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    if plan.get("binding_mismatch"):
        print("拦截：日历同步状态已绑定其他日历/账号，为防重复拒绝写入。", file=sys.stderr)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 2
    fallback_target = None
    if args.fallback_ics:
        cal_layout = _output_layout(trip, getattr(args, "layout", None))
        fallback_dir = _cli_attr("assert_safe_output_subdir", assert_safe_output_subdir)(
            trip_dir / cal_layout["extras_dir"], trip_dir, allow_cache=args.allow_cache, create=True
        )
        fb_name = f"{safe_name(trip_dir.name)}-calendar-sync.ics"
        fallback_target = _cli_attr("assert_exact_file_target", assert_exact_file_target)(
            fallback_dir / fb_name, fallback_dir, fb_name, allow_cache=args.allow_cache
        )
    res = calendar_mod.apply_calendar_sync(plan, provider, trip_dir=trip_dir, fallback_ics_path=fallback_target, trip=trip)
    applied = {k: v for k, v in res.items() if not str(k).startswith("_")}
    for key in ("ics_path", "state_path"):
        if applied.get(key):
            applied[key] = _rel_to_trip(applied[key], trip_dir)
    out["result"] = applied
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if res.get("ok", True) else 1


def cmd_ledger(args: argparse.Namespace) -> int:
    import ledger as ledger_mod
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    exists = ledger_mod.ledger_path(trip_dir).is_file()
    data = ledger_mod.load_ledger(trip_dir) if exists else ledger_mod.empty_ledger(base_currency=_trip_base_currency(trip))
    summ = ledger_mod.summarize_ledger(data, trip=trip)
    out: dict[str, Any] = {
        "stage": "ledger",
        "trip": trip_dir.name,
        "ledger_exists": exists,
        "summary": _compact_summary(summ),
        "tax_fx_rules": ledger_mod.normalize_tax_fx_rules(trip),
    }
    if not args.summary:
        out["events"] = [
            {k: e.get(k) for k in ("event_id", "ts", "kind", "amount_minor", "currency", "base_amount_minor", "category", "note", "reverses_event_id", "source")}
            for e in (data.get("events") or []) if isinstance(e, dict)
        ]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _production_prefs_path() -> Path:
    """Production CLI may ONLY ever read/write workspace-root preferences.md (no arbitrary --prefs-path)."""
    eff_root = _cli_attr("PROJECT_ROOT", PROJECT_ROOT)
    eff_assert_exact = _cli_attr("assert_exact_file_target", assert_exact_file_target)
    return eff_assert_exact(eff_root / "preferences.md", eff_root, "preferences.md", allow_cache=False)


def _auto_pick_today_day_id(trip: dict[str, Any]) -> str | None:
    """If today matches one of the trip's dated days in that day's timezone, return its day_id; else None."""
    now_utc = datetime.now(timezone.utc)
    for idx, day in enumerate(trip.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        raw_date = str(day.get("date") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", raw_date):
            continue
        tz_name = str(day.get("zone") or "").strip()
        try:
            today_str = now_utc.astimezone(ZoneInfo(tz_name)).date().isoformat() if tz_name else now_utc.date().isoformat()
        except Exception:
            today_str = now_utc.date().isoformat()
        if raw_date == today_str:
            return str(day.get("day_id") or f"d{idx}")
    return None


def _load_checkins_arg(raw: str | None, trip_dir: Path, *, allow_cache: bool) -> Any:
    if not raw:
        return None
    try:
        src = _resolve_trip_input(raw, trip_dir, allow_cache=allow_cache)
    except BoundaryError:
        if not allow_cache:
            raise
        cand = Path(raw)
        if not cand.is_absolute():
            cand = cand.resolve()
        eff_real_path = _cli_attr("real_path", real_path)
        eff_cache_root = _cli_attr("CACHE_ROOT", CACHE_ROOT)
        real_src = eff_real_path(cand)
        try:
            real_src.relative_to(eff_real_path(eff_cache_root))
        except ValueError:
            raise
        if not real_src.is_file():
            raise FileNotFoundError(f"找不到打卡记录文件：{real_src.name}")
        src = real_src
    return json.loads(src.read_text(encoding="utf-8-sig"))


def cmd_advise_route(args: argparse.Namespace) -> int:
    import route_advice as route_advice_mod
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    res = route_advice_mod.advise_route(
        trip,
        day_id=args.day,
        scenario=args.scenario,
        delay_min=args.delay_min,
        from_stop_id=args.from_stop,
        blocked_stop_id=args.blocked_stop,
    )
    brief = bool(getattr(args, "brief", False))
    out: dict[str, Any] = {"stage": "advise-route", "trip": trip_dir.name}
    if brief:
        out.update(_compact_advice_brief(res, route_advice_mod))
    else:
        out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    _print_json(out, brief=brief)
    return 0 if res.get("ok", True) else 2


def _run_flight_status_update(
    *,
    trip: dict[str, Any],
    trip_dir: Path,
    status_file: Path,
    stage: str,
    flight_ref: str,
    estimated_arr: str | None,
    estimated_dep: str | None,
    delay_min: int | None,
    terminal: str | None,
    gate: str | None,
    status: str | None,
    source: str | None,
    offline: bool,
    as_of: str | None,
    window: str,
    apply: bool,
    brief: bool = False,
) -> int:
    import flight_status as flight_status_mod

    res = flight_status_mod.record_flight_snapshot(
        trip,
        trip_dir=trip_dir,
        flight_id=flight_ref,
        estimated_arr=estimated_arr,
        estimated_dep=estimated_dep,
        delay_min=delay_min,
        terminal=terminal,
        gate=gate,
        status=status,
        source=source or "manual",
        offline=offline,
        as_of=as_of or None,
        window=window,
        dry_run=not apply,
    )

    out: dict[str, Any] = {"stage": stage, "mode": "apply" if apply else "dry-run", "trip": trip_dir.name}
    out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    if out.get("status_path"):
        out["status_path"] = _rel_to_trip(out["status_path"], trip_dir)
    rc = out.get("recheck")
    if isinstance(rc, dict) and isinstance(rc.get("weather"), dict) and rc["weather"].get("cache_path"):
        rc = dict(rc)
        w = dict(rc["weather"])
        w["cache_path"] = _rel_to_trip(w["cache_path"], trip_dir)
        rc["weather"] = w
        out["recheck"] = rc
    if not apply:
        out["hint"] = "预览模式未写入 .review/flight-status.json；确认无误后追加 --apply 落盘。"
    if brief:
        out = _compact_flight_delay_brief(out)
    _print_json(out, brief=brief)
    return 0 if res.get("ok", True) else 1


def cmd_flight_status(args: argparse.Namespace) -> int:
    import flight_status as flight_status_mod
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    status_file = _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(
        flight_status_mod.flight_status_path(trip_dir), trip_dir, allow_cache=args.allow_cache
    )

    if args.list or not args.flight:
        store = flight_status_mod.load_flight_snapshots(trip_dir)
        links_by_flight: dict[str, dict[str, str]] = {}
        try:
            from flight_utils import flight_key, public_status_links
        except ImportError:
            flight_key = None  # type: ignore[assignment]
            public_status_links = None  # type: ignore[assignment]
        for idx, flt in enumerate(trip.get("flights") or [], 1):
            if isinstance(flt, dict):
                fid = flight_key(flt) if flight_key is not None else str(flt.get("flight_id") or flt.get("flight_no") or f"flt_{idx:02d}")
                links_by_flight[fid] = (
                    public_status_links(flt) if public_status_links is not None else flight_status_mod.official_flight_links(flt)
                )
        out: dict[str, Any] = {
            "stage": "flight-status",
            "mode": "list",
            "trip": trip_dir.name,
            "status_path": _rel_to_trip(status_file, trip_dir),
            "updated_at": store.get("updated_at") or "",
            "snapshots": store.get("snapshots") or {},
            "history": store.get("history") or [],
            "official_links": links_by_flight,
            "trip_json_touched": False,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    apply = _exclusive_mode(args)
    return _run_flight_status_update(
        trip=trip,
        trip_dir=trip_dir,
        status_file=status_file,
        stage="flight-status",
        flight_ref=args.flight,
        estimated_arr=args.estimated_arr,
        estimated_dep=args.estimated_dep,
        delay_min=args.delay_min,
        terminal=args.terminal,
        gate=args.gate,
        status=args.status,
        source=args.source,
        offline=args.offline,
        as_of=args.as_of or None,
        window=args.window,
        apply=apply,
    )


def cmd_intake(args: argparse.Namespace) -> int:
    import intake as intake_mod

    apply = _exclusive_mode(args)
    trip_dir = Path(args.trip_dir)
    raw_file = Path(args.raw_file)
    if not raw_file.is_file() and not raw_file.is_absolute() and (trip_dir / raw_file).is_file():
        raw_file = trip_dir / raw_file
    res = intake_mod.write_intake_draft(
        raw_file,
        trip_dir,
        title=args.title or "",
        destination=args.destination or "",
        allow_cache=args.allow_cache,
        dry_run=not apply,
    )
    draft = res.get("draft") or {}
    out: dict[str, Any] = {
        "stage": "intake",
        "mode": "apply" if apply else "dry-run",
        "ok": bool(res.get("ok", True)),
        "trip": trip_dir.name,
        "draft_path": _rel_to_trip(res.get("draft_path") or (trip_dir / "intake_draft.json"), trip_dir),
        "existing_trip_json_preserved": bool(res.get("existing_trip_json_preserved")),
        "trip_json_touched": False,
        "status": draft.get("status") or "待核实",
        "needs_verification": bool(draft.get("needs_verification", True)),
        "coord_status": draft.get("coord_status") or "missing",
        "source_file": draft.get("source_file") or raw_file.name,
        "stats": res.get("stats") or draft.get("stats") or {},
        "warning": draft.get("warning") or "",
    }
    if not apply:
        out["hint"] = "预览模式未写入 intake_draft.json；确认无误后追加 --apply 落盘（绝不覆盖已有 trip.json）。"
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_city_cards(args: argparse.Namespace) -> int:
    import city_cards as city_cards_mod

    lib_root = _cli_attr("resolve_library_root", resolve_library_root)(args.library_dir, allow_cache=args.allow_cache)
    if args.archive is not None:
        import ledger as ledger_mod
        from schema_model import load_trip_with_context

        apply = _exclusive_mode(args)
        trip, _, resolved = load_trip_with_context(args.archive, allow_cache=args.allow_cache)
        trip_dir = resolved.parent
        ledger_summary = None
        if ledger_mod.ledger_path(trip_dir).is_file():
            ledger_summary = ledger_mod.summarize_ledger(ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache), trip=trip)
        res = city_cards_mod.archive_city_cards(
            trip,
            library_root=lib_root,
            visited_date=args.visited_date or "",
            ledger_summary=ledger_summary,
            allow_cache=args.allow_cache,
            dry_run=not apply,
        )
        out: dict[str, Any] = {
            "stage": "city-cards",
            "mode": "archive" if apply else "dry-run",
            "action": "archive",
            "trip": trip_dir.name,
        }
        out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
        out["files"] = [_rel_to_base(f, lib_root) for f in (res.get("files") or [])]
        if "would_write" in out and isinstance(out["would_write"], list):
            out["would_write"] = [_rel_to_base(f, lib_root) for f in out["would_write"]]
        if not apply:
            out["hint"] = "预览模式未写入 library/city_cards/；确认无误后追加 --apply 落盘。"
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    res = city_cards_mod.query_city_cards(
        args.query or "",
        category=args.category,
        library_root=lib_root,
        as_of=args.as_of or None,
        stale_days=args.stale_days,
        allow_cache=args.allow_cache,
    )
    out = {"stage": "city-cards", "mode": "query"}
    out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


def _sanitize_archive_result(res: dict[str, Any], lib_root: Path, trip_dir: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in res.items():
        if str(k).startswith("_"):
            continue
        if k == "library_root":
            out[k] = lib_root.name
        elif k in ("flights_archive", "spend_archive", "visits_archive") and isinstance(v, dict):
            sub = dict(v)
            if sub.get("path"):
                sub["path"] = _rel_to_base(sub["path"], lib_root)
            out[k] = sub
        elif k == "city_cards" and isinstance(v, dict):
            sub = dict(v)
            sub["files"] = [_rel_to_base(f, lib_root) for f in (sub.get("files") or [])]
            if isinstance(sub.get("would_write"), list):
                sub["would_write"] = [_rel_to_base(f, lib_root) for f in sub["would_write"]]
            out[k] = sub
        elif k == "would_write" and isinstance(v, list):
            out[k] = [_rel_to_base(f, lib_root) if str(f).startswith(str(lib_root)) else _rel_to_trip(f, trip_dir) for f in v]
        elif k == "recap_library_path":
            out[k] = _rel_to_base(v, lib_root) if v else ""
        elif k == "recap_trip_path":
            out[k] = _rel_to_trip(v, trip_dir) if v else ""
        else:
            out[k] = v
    return out


def cmd_archive(args: argparse.Namespace) -> int:
    import city_cards as city_cards_mod
    import ledger as ledger_mod
    import recap as recap_mod
    from schema_model import load_trip_with_context

    apply = _exclusive_mode(args)
    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    lib_root = _cli_attr("resolve_library_root", resolve_library_root)(args.library_dir, allow_cache=args.allow_cache)
    # Production archive may ONLY ever touch workspace-root preferences.md (no --prefs-path override)
    prefs_target = _cli_attr("_production_prefs_path", _production_prefs_path)()
    checkins = _load_checkins_arg(args.checkins, trip_dir, allow_cache=args.allow_cache)

    ledger_summary = None
    if ledger_mod.ledger_path(trip_dir).is_file():
        ledger_summary = ledger_mod.summarize_ledger(
            ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache),
            trip=trip,
        )

    do_full_archive = bool(args.recap) or not (args.cards or args.propose_prefs or args.apply_prefs)
    do_cards_only = bool(args.cards) and not do_full_archive
    wants_write = bool(do_full_archive or do_cards_only or args.apply_prefs)

    out: dict[str, Any] = {
        "stage": "archive",
        "ok": True,
        "trip": trip_dir.name,
        "mode": ("apply" if apply else "dry-run") if wants_write else "read-only",
    }
    recap_obj: dict[str, Any] | None = None

    if args.apply_prefs:
        if not (args.expected_prefs_sha or "").strip():
            print(
                "拦截：--apply-prefs 必须显式提供 --expected-prefs-sha（请先执行 --propose-prefs 获取基线 SHA-256 并逐条确认）。",
                file=sys.stderr,
            )
            return 6
        try:
            combined = recap_mod.archive_and_apply_preferences(
                trip,
                selected_ids=args.apply_prefs,
                expected_prefs_sha256=args.expected_prefs_sha,
                trip_dir=trip_dir,
                ledger_summary=ledger_summary,
                checkins_data=checkins,
                visited_date=args.visited_date or "",
                library_root=lib_root,
                prefs_path=prefs_target,
                write_recap_md=True,
                do_archive=do_full_archive,
                do_cards_only=do_cards_only,
                allow_cache=args.allow_cache,
                dry_run=not apply,
            )
        except (recap_mod.BaselineConflictError, recap_mod.UnknownProposalError) as exc:
            print(
                f"拦截：{exc}（档案馆与偏好文件均未改动；请重新执行 --propose-prefs 确认后再应用）。",
                file=sys.stderr,
            )
            return 6
        recap_obj = combined.get("recap")
        if do_full_archive and isinstance(combined.get("archive"), dict):
            out["archive"] = _sanitize_archive_result(combined["archive"], lib_root, trip_dir)
        elif do_cards_only and isinstance(combined.get("city_cards"), dict):
            cards_clean = dict(combined["city_cards"])
            cards_clean["files"] = [_rel_to_base(f, lib_root) for f in (cards_clean.get("files") or [])]
            if isinstance(cards_clean.get("would_write"), list):
                cards_clean["would_write"] = [_rel_to_base(f, lib_root) for f in cards_clean["would_write"]]
            out["city_cards"] = cards_clean
        elif recap_obj is not None:
            out["recap"] = recap_obj

        pref_res = combined.get("preferences_applied")
        if isinstance(pref_res, dict):
            pref_clean = dict(pref_res)
            pref_clean["prefs_path"] = Path(str(pref_clean.get("prefs_path") or prefs_target.name)).name
            if not apply:
                out["preferences_preview"] = pref_clean
            else:
                out["preferences_applied"] = pref_clean
    else:
        if do_full_archive:
            arch = recap_mod.archive_trip_to_library(
                trip,
                trip_dir=trip_dir,
                ledger_summary=ledger_summary,
                checkins_data=checkins,
                visited_date=args.visited_date or "",
                library_root=lib_root,
                write_recap_md=True,
                allow_cache=args.allow_cache,
                dry_run=not apply,
            )
            recap_obj = arch.get("recap")
            out["archive"] = _sanitize_archive_result(arch, lib_root, trip_dir)
        elif do_cards_only:
            cards_res = city_cards_mod.archive_city_cards(
                trip,
                library_root=lib_root,
                visited_date=args.visited_date or "",
                ledger_summary=ledger_summary,
                allow_cache=args.allow_cache,
                dry_run=not apply,
            )
            cards_clean = dict(cards_res)
            cards_clean["files"] = [_rel_to_base(f, lib_root) for f in (cards_res.get("files") or [])]
            if isinstance(cards_clean.get("would_write"), list):
                cards_clean["would_write"] = [_rel_to_base(f, lib_root) for f in cards_clean["would_write"]]
            out["city_cards"] = cards_clean
        elif args.propose_prefs:
            recap_obj = recap_mod.build_trip_recap(
                trip,
                trip_dir=trip_dir,
                checkins_data=checkins,
                ledger_summary=ledger_summary,
            )
            out["recap"] = recap_obj

    if args.propose_prefs:
        if recap_obj is None:
            recap_obj = recap_mod.build_trip_recap(
                trip,
                trip_dir=trip_dir,
                checkins_data=checkins,
                ledger_summary=ledger_summary,
            )
        prop = recap_mod.propose_preference_updates(trip, recap_obj or {}, prefs_path=prefs_target)
        prop_clean = dict(prop)
        prop_clean["prefs_path"] = Path(str(prop.get("prefs_path") or "preferences.md")).name
        prop_clean["read_only"] = True
        prop_clean["hint"] = (
            "只读预览未改动 preferences.md；如确认采纳部分条目，请显式传入 "
            "--apply-prefs <提案ID> --expected-prefs-sha <prefs_sha256> --apply。"
        )
        out["preferences_proposals"] = prop_clean

    if wants_write and not apply:
        out["hint"] = "预览模式未写盘（library/、recap.md 与 preferences.md 均未改动）；确认无误后追加 --apply 落盘。"
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_late(args: argparse.Namespace) -> int:
    """Shortcut: 'I am late' -> delegates directly to route_advice.advise_route(scenario='late')."""
    import route_advice as route_advice_mod
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    day_id = args.day or _auto_pick_today_day_id(trip)
    res = route_advice_mod.advise_route(
        trip,
        day_id=day_id,
        scenario="late",
        delay_min=args.delay_min,
        from_stop_id=args.from_stop,
    )
    brief = bool(getattr(args, "brief", False))
    out: dict[str, Any] = {"stage": "late", "delegated_to": "advise-route", "trip": trip_dir.name}
    if brief:
        out.update(_compact_advice_brief(res, route_advice_mod))
    else:
        out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    _print_json(out, brief=brief)
    return 0 if res.get("ok", True) else 2


def cmd_flight_delay(args: argparse.Namespace) -> int:
    """Shortcut: 'This flight is delayed' -> delegates to flight_status + recheck (dry-run by default)."""
    import flight_status as flight_status_mod
    from schema_model import load_trip_with_context

    apply = _exclusive_mode(args)
    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    status_file = _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(
        flight_status_mod.flight_status_path(trip_dir), trip_dir, allow_cache=args.allow_cache
    )
    return _run_flight_status_update(
        trip=trip,
        trip_dir=trip_dir,
        status_file=status_file,
        stage="flight-delay",
        flight_ref=args.flight,
        estimated_arr=args.eta,
        estimated_dep=args.estimated_dep,
        delay_min=args.delay_min,
        terminal=args.terminal,
        gate=args.gate,
        status=args.status,
        source=args.source,
        offline=args.offline,
        as_of=args.as_of or None,
        window=args.window,
        apply=apply,
        brief=bool(getattr(args, "brief", False)),
    )


def cmd_home(args: argparse.Namespace) -> int:
    """Shortcut: 'I am home' -> consume mobile trip-pack/v1 via home_pack (dry-run by default)."""
    import home_pack as home_pack_mod
    import ledger as ledger_mod
    import recap as recap_mod
    from schema_model import load_trip_with_context

    apply = _exclusive_mode(args)
    brief = bool(getattr(args, "brief", False))
    _, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    lib_root = _cli_attr("resolve_library_root", resolve_library_root)(args.library_dir, allow_cache=args.allow_cache)
    pack_src = _resolve_trip_input(args.pack, trip_dir, allow_cache=args.allow_cache)

    conflict_types = tuple(
        t for t in (
            getattr(home_pack_mod, "HomePackConflictError", None),
            getattr(ledger_mod, "LedgerConflictError", None),
            getattr(recap_mod, "BaselineConflictError", None),
        )
        if isinstance(t, type) and issubclass(t, Exception)
    )

    prefs_target = _cli_attr("_production_prefs_path", _production_prefs_path)()
    if not apply:
        try:
            res = home_pack_mod.preview_home(
                trip_dir,
                pack_src,
                library_root=lib_root,
                prefs_path=prefs_target,
                allow_cache=args.allow_cache,
            )
        except conflict_types as exc:
            print(f"拦截：{exc}", file=sys.stderr)
            return 6
        out: dict[str, Any] = {"stage": "home", "mode": "dry-run", "trip": trip_dir.name, "pack": pack_src.name}
        out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
        if isinstance(out.get("archive"), dict):
            out["archive"] = _sanitize_archive_result(out["archive"], lib_root, trip_dir)
        if isinstance(out.get("preferences_proposals"), dict):
            pp = dict(out["preferences_proposals"])
            if pp.get("prefs_path"):
                pp["prefs_path"] = Path(str(pp["prefs_path"])).name
            out["preferences_proposals"] = pp
        out["hint"] = "预览模式未写盘（private/ 与 library/ 均未改动）；确认无误后追加 --apply 幂等入库。"
        if brief:
            out = _compact_home_brief(out)
        _print_json(out, brief=brief)
        return 0 if res.get("ok", True) else 2

    try:
        res = home_pack_mod.apply_home(
            trip_dir,
            pack_src,
            library_root=lib_root,
            prefs_path=prefs_target,
            allow_cache=args.allow_cache,
        )
    except conflict_types as exc:
        print(f"拦截：{exc}", file=sys.stderr)
        return 6
    out = {"stage": "home", "mode": "apply", "trip": trip_dir.name, "pack": pack_src.name}
    out.update({k: v for k, v in res.items() if not str(k).startswith("_")})
    if isinstance(out.get("archive"), dict):
        out["archive"] = _sanitize_archive_result(out["archive"], lib_root, trip_dir)
    if isinstance(out.get("preferences_proposals"), dict):
        pp = dict(out["preferences_proposals"])
        if pp.get("prefs_path"):
            pp["prefs_path"] = Path(str(pp["prefs_path"])).name
        out["preferences_proposals"] = pp
    if brief:
        out = _compact_home_brief(out)
    _print_json(out, brief=brief)
    return 0 if res.get("ok", True) else 1
