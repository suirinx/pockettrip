"""Unified Project-Scoped Travel Workflow CLI for PocketTrip (local-first solo travel workflow).

Subcommands:
  doctor            Verify Python/uv deps, Playwright-core, Chrome/Edge, offline fonts/Leaflet, and workspace root
  validate          Run mechanical QA validator (ERROR blocks final; WARN advises review)
  prepare-basemaps  Fetch OpenFreeMap muted editorial street basemaps (graceful offline fallback)
  draft             Generate V1 3-piece review pack (PDF + static overview PNG + Leaflet HTML) & receipt
  final             Verify tiered confirmation gate & generate full Final Matcha & Coral handbook + XHS PNGs
  verify            Run offline multi-viewport Playwright QA audit (360/390/412/1440px, all tabs & interactions)
                    bound to the Final Build Manifest SHA-256 (checked before & after) + sanitized Verify Receipt
  export-extras     On-demand exports: .ics calendar gates, .kml offline pins, .xlsx budget/checklist
  cache-prune       Controlled .render-cache retention (keeps active manifest + last N builds; dry-run first)
  migrate-ids       One-shot idempotent stable-ID migration (trip_id / data_revision / legacy_key_map), raw-JSON patch only
  offers            Solo backpacker SEPARATE flight (carry-on first) & hostel/budget-stay (cheapest first) quotes
  import-booking    v4.0 parse private/ EML/PDF/PKPass or a chosen Gmail payload, 3-layer dedup, dry-run first
  watch             v4.0 same-terms live_quote price watch (quotes.json only, alert dedup, expiry stop)
  recheck           v4.0 T-7/T-3/T-1 recheck: Open-Meteo weather + stale assumptions + manual flight-delay cascade
  sync-calendar     v4.0 idempotent Google Calendar deadline sync by logical key (dry-run first, .ics fallback)
  merge-ledger      v4.0 merge a phone solo-ledger draft into private/ledger.json by event_id (dry-run first)
  ledger            v4.0 show the personal solo ledger (budget vs paid / refunded / net)
  advise-route      v4.5 on-trip contingency advice (late/rain/queue) & constrained local reorder (read-only)
  flight-status     v4.5/v5.0 lightweight flight snapshot (.review/flight-status.json) + official links + recheck cascade (dry-run first)
  intake            v4.5/v5.0 parse rough .txt/.md/.docx guide into trips/<slug>/intake_draft.json (dry-run first; never overwrites trip.json)
  city-cards        v4.5/v5.0 archive (dry-run first) or query reusable city intel cards under library/city_cards/ (90d staleness check)
  archive           v4.5/v5.0 solo travel archive (dry-run first; recap, flights/spend/visits, city cards, SHA-guarded root preferences.md updates)
  late              v5.0 everyday shortcut ("I'm late"): thin wrapper over advise-route --scenario late (read-only)
  flight-delay      v5.0 everyday shortcut ("flight delayed"): thin wrapper over flight-status + recheck (dry-run first)
  home              v5.0 everyday shortcut ("I'm home"): consume mobile trip-pack/v1 via home_pack (dry-run first)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True

from boundary import (
    BoundaryError,
    CACHE_ROOT,
    PROJECT_ROOT,
    TRIPS_ROOT,
    assert_exact_file_target,
    assert_private_input,
    assert_private_output,
    assert_safe_cleanup_target,
    assert_safe_output_subdir,
    assert_trip_dir_output,
    assert_trip_file,
    real_path,
    resolve_library_root,
    safe_copy_file,
)
from io_primitives import atomic_write_text, file_write_lock

EXPORT_CJS = Path(__file__).with_name("export.cjs")
VERIFY_CJS = Path(__file__).with_name("verify_handbook.cjs")
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
# Legacy standalone shells merged into 行程总规划.html long ago; final only deletes leftovers by name.
# (v5.0 removed the dead xhs_guide.py module; its old output file name lives on here for cleanup only.)
LEGACY_ATLAS_GUIDE_FILE = "每日小红书行程.html"
_ADVISE_SCENARIOS = ("late", "rain", "queue", "optimize")
_FALLBACK_REQUIRED_VERIFY_CODES = (
    "viewport_sweep",
    "nav_from_current_location",
    "mobile_day1_screen1",
    "meal_single_select",
    "done_auto_group",
    "dark_mode_toggle",
    "offline_map",
    "source_digest",
)
_RENDER_CACHE_PNG_RE = re.compile(r"^(?:xhs|exec)-[a-z0-9_-]+\.png$", re.IGNORECASE)
_REQUIRED_VIEWPORT_WIDTHS = (360, 390, 412, 1440)
_PUBLIC_PROSE_FIELDS = frozenset({
    "title", "subtitle", "summary", "action", "action_by", "note", "notes", "recommendation", "pace_note",
    "clerk_note", "detail", "text", "plan", "replace", "when", "description", "source",
    "name", "local", "store", "specialty", "hours", "address", "location", "access", "check_in",
    "tips", "tax_free_tip", "carry_tip", "tax_free_note", "visa_rule", "embassy_contact", "payment_ratio",
    "sim_esim_note", "power_plug_voltage", "reason", "optional", "deadline", "landmark", "rejoin",
    "task", "item", "topic", "fallback", "highlight", "baggage_summary", "refundable_rule",
})
_PUBLIC_URL_FIELDS = frozenset({"url", "place_url", "official_manage_url", "link"})


def _sanitize_public_trip_view(trip: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of `trip` with public prose/URL fields scrubbed via boundary.sanitize_public_text."""
    import copy
    import boundary as boundary_mod

    scrub_text = getattr(boundary_mod, "sanitize_public_text", None) or getattr(boundary_mod, "sanitize_public_text_urls", None)
    scrub_url = getattr(boundary_mod, "sanitize_public_url", None)
    if not callable(scrub_text) and not callable(scrub_url):
        return trip

    def _walk(obj: Any, key: str = "") -> Any:
        if isinstance(obj, dict):
            return {k: (v if k in ("basemap", "overview_basemap", "_palette") else _walk(v, k)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_walk(x, key) for x in obj]
        if isinstance(obj, str) and obj:
            if key in _PUBLIC_URL_FIELDS and callable(scrub_url):
                return scrub_url(obj, allow_nav_query=False)
            if key in _PUBLIC_PROSE_FIELDS and callable(scrub_text):
                return scrub_text(obj)
        return obj

    return _walk(copy.deepcopy(trip))


def _validate_verify_report_structure(summary: dict[str, Any] | None) -> list[str]:
    """P0-G: fail closed if browser verify report lacks structured checks, tabIds, coveredPairs, or all 4 widths."""
    if not isinstance(summary, dict):
        return ["VERIFY_OUTPUT_UNPARSEABLE"]
    checks = summary.get("checks")
    if not isinstance(checks, dict) or not checks:
        return ["VERIFY_MISSING_CHECKS_OBJECT"]
    vs = checks.get("viewportSweep")
    if not isinstance(vs, dict):
        return ["MISSING_CHECK:viewport_sweep"]
    errs: list[str] = []
    tab_ids = vs.get("tabIds")
    if not isinstance(tab_ids, list) or len([t for t in tab_ids if isinstance(t, str) and t.strip()]) < 2:
        errs.append("MISSING_VIEWPORT_TAB_IDS")
    covered = vs.get("coveredPairs")
    if not isinstance(covered, list) or len(covered) == 0:
        errs.append("MISSING_VIEWPORT_COVERED_PAIRS")
    widths = vs.get("widthsTested")
    if not isinstance(widths, list):
        errs.append("INCOMPLETE_VIEWPORT_WIDTHS")
    else:
        seen_w = {int(w) for w in widths if isinstance(w, int) and not isinstance(w, bool)}
        if not set(_REQUIRED_VIEWPORT_WIDTHS).issubset(seen_w):
            errs.append("INCOMPLETE_VIEWPORT_WIDTHS")
    return errs


def _print_json(payload: Any, *, brief: bool = False) -> None:
    if brief:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def safe_name(value: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "·", str(value or "city")).strip(" .")[:36] or "city"


def rasterize(
    jobs: list[tuple[str, Path, int, int, str]],
    scratch: Path,
    *,
    allowed_root: Path | None = None,
) -> None:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node.js，无法执行 PDF/PNG 导出。")
    tasks = []
    for i, (markup, target, width, height, kind) in enumerate(jobs):
        target.parent.mkdir(parents=True, exist_ok=True)
        html_file = scratch / f"job-{i:04d}.html"
        html_file.write_text(markup, encoding="utf-8")
        task: dict[str, Any] = {
            "url": html_file.as_uri(),
            "target": str(target),
            "width": width,
            "height": height,
            "kind": kind,
        }
        if allowed_root is not None:
            task["allowedRoot"] = str(allowed_root)
        tasks.append(task)
    manifest = scratch / "jobs.json"
    manifest.write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    subprocess.run([node, str(EXPORT_CJS), str(manifest)], check=True)


def cmd_doctor(args: argparse.Namespace) -> int:
    mods = {m: bool(importlib.util.find_spec(m)) for m in ("PIL", "mapbox_vector_tile", "tzdata", "openpyxl")}
    node = shutil.which("node")
    pw_info: dict[str, Any] = {"ok": False, "error": "node missing"}
    if node:
        proc = subprocess.run([node, str(EXPORT_CJS), "--check"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            try:
                pw_info = json.loads(proc.stdout.strip())
            except Exception:
                pw_info = {"ok": True, "raw": proc.stdout.strip()}
        else:
            pw_info = {"ok": False, "error": (proc.stderr or proc.stdout).strip()}
    offline_assets = {
        "figtree_woff2": (ASSETS_DIR / "fonts" / "figtree-latin.woff2").is_file(),
        "jetbrains_mono_woff2": (ASSETS_DIR / "fonts" / "jetbrains-mono-latin.woff2").is_file(),
        "leaflet_js": (ASSETS_DIR / "vendor" / "leaflet" / "leaflet.js").is_file(),
        "leaflet_css": (ASSETS_DIR / "vendor" / "leaflet" / "leaflet.css").is_file(),
        "airports_min_json": (ASSETS_DIR / "airports.min.json").is_file(),
    }
    report = {
        "ok": all(mods.values()) and bool(pw_info.get("ok")) and all(offline_assets.values()),
        "project_root": str(PROJECT_ROOT),
        "trips_root": str(TRIPS_ROOT),
        "python": sys.version.split()[0],
        "python_modules": mods,
        "offline_assets": offline_assets,
        "node": node,
        "playwright_browser": pw_info,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_validate(args: argparse.Namespace) -> int:
    from schema_model import load_trip_with_context
    from validator import validate_trip

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    rep = validate_trip(trip, trip_dir=resolved.parent)
    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"校验目标：{resolved}")
        print(f"统计：{rep.stats['days']} 天 · {rep.stats['total_stops']} 站（已定位 {rep.stats['mapped_stops']}） · 来源 {rep.stats['sources']} 条")
        for err in rep.errors:
            print(f"  [ERROR] {err.code} @ {err.location}: {err.message}")
        for warn in rep.warnings:
            print(f"  [WARN ] {warn.code} @ {warn.location}: {warn.message}")
        print("结论：" + ("PASS（无阻塞项）" if rep.ok else f"BLOCKED（{len(rep.errors)} 项 ERROR 须先修复）"))
    return 0 if rep.ok else 2


def cmd_prepare_basemaps(args: argparse.Namespace) -> int:
    from prepare_basemaps import prepare_trip_basemaps

    res = prepare_trip_basemaps(
        args.trip,
        allow_cache=args.allow_cache,
        allow_offline_fallback=not args.strict,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") or res.get("fallback") else 1


def cmd_draft(args: argparse.Namespace) -> int:
    from gate import plan_digest, record_draft_receipt
    from interactive_map import render_interactive_map
    from markdown_export import render_itinerary_markdown
    from prepare_basemaps import prepare_trip_basemaps
    from proposal import render_overview_poster, render_proposal
    import quotes as quotes_mod
    from schema_model import load_trip_with_context
    from validator import validate_trip

    trip, ctx, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    rep = validate_trip(trip, trip_dir=resolved.parent)
    if not rep.ok:
        for e in rep.errors:
            print(f"[ERROR] {e.code} @ {e.location}: {e.message}", file=sys.stderr)
        return 2
    for w in rep.warnings:
        print(f"[WARN ] {w.code} @ {w.location}: {w.message}", file=sys.stderr)

    # Auto-prepare muted editorial OpenFreeMap basemap for V1 overview & daily maps (graceful offline fallback)
    if not args.no_basemaps and not trip.get("overview_basemap"):
        prepare_trip_basemaps(resolved, allow_cache=args.allow_cache, allow_offline_fallback=True)
        trip, ctx, resolved = load_trip_with_context(resolved, allow_cache=args.allow_cache)

    trip_dir = resolved.parent
    out_dir = assert_safe_output_subdir(args.out or (trip_dir / "初稿"), trip_dir, allow_cache=args.allow_cache, create=True)

    pdf_path = assert_exact_file_target(out_dir / "方案.pdf", out_dir, "方案.pdf", allow_cache=args.allow_cache)
    png_path = assert_exact_file_target(out_dir / "总路线图.png", out_dir, "总路线图.png", allow_cache=args.allow_cache)
    map_path = assert_exact_file_target(out_dir / "路线互动图.html", out_dir, "路线互动图.html", allow_cache=args.allow_cache)

    # Optional volatile quotes snapshot (separate flight + hostel/budget-stay comparisons; never part of plan_digest)
    quotes_data = quotes_mod.load_quotes(trip_dir)
    has_quotes = bool(quotes_data.get("flights") or quotes_data.get("hotels"))

    pub_trip = _sanitize_public_trip_view(trip)
    with tempfile.TemporaryDirectory(prefix=".travel-draft-", dir=trip_dir) as tmp:
        scratch = Path(tmp)
        jobs = [
            (render_proposal(pub_trip, ctx, quotes=quotes_data if has_quotes else None), pdf_path, 960, 1360, "pdf"),
            (render_overview_poster(pub_trip, ctx), png_path, 1520, 1180, "map"),
        ]
        rasterize(jobs, scratch, allowed_root=trip_dir)

    atomic_write_text(map_path, render_interactive_map(pub_trip, ctx))

    # Sync unidirectional human-readable itinerary.md (never touches notes.md or private/)
    if not args.no_markdown:
        md_path = assert_exact_file_target(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
        atomic_write_text(md_path, render_itinerary_markdown(trip))

    receipt = record_draft_receipt(
        trip_dir,
        trip,
        {"proposal_pdf": pdf_path, "overview_png": png_path, "interactive_map_html": map_path},
    )
    print(json.dumps({
        "stage": "draft",
        "plan_digest": plan_digest(trip),
        "out_dir": str(out_dir),
        "files": {
            "proposal_pdf": str(pdf_path),
            "overview_png": str(png_path),
            "interactive_map_html": str(map_path),
            "receipt": str(receipt),
        },
        "warnings": len(rep.warnings),
        "quotes": {
            "flights": len(quotes_data.get("flights") or []),
            "hotels": len(quotes_data.get("hotels") or []),
        },
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_migrate_ids(args: argparse.Namespace) -> int:
    from schema_model import migrate_trip_ids

    if args.apply and args.dry_run:
        print("错误：--dry-run 与 --apply 不能同时使用。", file=sys.stderr)
        return 2
    res = migrate_trip_ids(args.trip, dry_run=not args.apply, allow_cache=args.allow_cache)
    res = dict(res)
    res["stage"] = "migrate-ids"
    res["trip_path"] = Path(str(res.get("trip_path") or args.trip)).name
    if not args.apply:
        res["hint"] = "预览模式未写盘；确认无误后追加 --apply 落盘（仅补丁式写原始 JSON，坐标与 revision 字符串原样保留）。"
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok", True) else 1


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
        src = assert_trip_dir_output(cand, trip_dir, allow_cache=allow_cache)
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


def _ranked_view(data: dict[str, Any], mode: str, *, include_checked_bag: bool) -> dict[str, Any]:
    import quotes as quotes_mod

    if mode == "flight":
        r = quotes_mod.rank_flight_offers(data, include_checked_bag=include_checked_bag)
    else:
        r = quotes_mod.rank_hotel_offers(data)
    return {
        "mode": mode,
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

    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    # quotes.json must stay inside this trip's own folder (never touches trip.json / plan_digest)
    assert_trip_dir_output(quotes_mod.quotes_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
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
        out["summary"] = {m: _ranked_view(data, m, include_checked_bag=args.include_checked_bag) for m in modes}
        out["selections"] = {
            m: (
                {"observation_id": s.get("observation_id"), "status": s.get("status"), "selected_at": s.get("selected_at")}
                if isinstance(s := (data.get("selections") or {}).get(m), dict) else None
            )
            for m in modes
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0



def _is_symlink_or_junction(path: Path) -> bool:
    try:
        from io_primitives import _is_link_or_junction as _io_is_link

        return bool(_io_is_link(path))
    except Exception:
        return path.is_symlink()


def _read_prev_manifest_dir_names(
    trip_dir: Path,
    target_dir: Path,
    *,
    manifest_path: Path,
    key_prefixes: tuple[str, ...],
) -> set[str]:
    """Return PNG basenames under target_dir explicitly registered in the previous Final Build Manifest."""
    names: set[str] = set()
    if not manifest_path.is_file():
        return names
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return names
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return names
    try:
        real_target_dir = real_path(target_dir)
    except Exception:
        return names
    for key, entry in files.items():
        if not any(str(key) == pref or str(key).startswith(f"{pref}[") for pref in key_prefixes):
            continue
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get("path") or "").strip().replace("\\", "/")
        if not rel or not rel.lower().endswith(".png"):
            continue
        cand = trip_dir / rel
        if Path(os.path.normcase(str(real_path(cand.parent)))) == Path(os.path.normcase(str(real_target_dir))):
            names.add(cand.name)
    return names


def _read_prev_manifest_xhs_names(trip_dir: Path, xhs_dir: Path, *, manifest_path: Path) -> set[str]:
    """Return PNG basenames under xhs_dir explicitly registered in the previous Final Build Manifest."""
    return _read_prev_manifest_dir_names(
        trip_dir,
        xhs_dir,
        manifest_path=manifest_path,
        key_prefixes=("shopping_poster", "xhs_map_posters", "xhs_full_posters"),
    )


def _record_cache_build_history(
    cache_dir: Path,
    active_names: list[str],
    *,
    plan_digest_val: str,
    allow_cache: bool,
) -> None:
    hist_path = assert_exact_file_target(cache_dir / "build-history.json", cache_dir, "build-history.json", allow_cache=allow_cache)
    builds: list[dict[str, Any]] = []
    if hist_path.is_file():
        try:
            old = json.loads(hist_path.read_text(encoding="utf-8-sig"))
            if isinstance(old, dict) and isinstance(old.get("builds"), list):
                builds = [b for b in old["builds"] if isinstance(b, dict)]
        except Exception:
            builds = []
    uniq_files = sorted({str(n) for n in active_names if n})
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "plan_digest": plan_digest_val,
        "files": uniq_files,
    }
    if builds and builds[-1].get("files") == uniq_files:
        builds[-1] = entry
    else:
        builds.append(entry)
    builds = builds[-10:]
    atomic_write_text(hist_path, json.dumps({"schema": "render-cache-history/v1", "builds": builds}, ensure_ascii=False, indent=2))


def prune_render_cache(
    trip_dir: str | Path,
    *,
    keep_builds: int = 2,
    dry_run: bool = True,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Controlled .render-cache retention: keeps active manifest + last `keep_builds` builds; never deletes active files or symlinks."""
    from gate import build_manifest_path, file_sha256

    if not isinstance(keep_builds, int) or keep_builds < 1:
        raise ValueError("keep_builds 必须是 >= 1 的整数。")
    tdir = Path(trip_dir)
    cache_dir = tdir / ".render-cache"
    if not cache_dir.exists() and not _is_symlink_or_junction(cache_dir):
        return {
            "ok": True,
            "mode": "dry-run" if dry_run else "apply",
            "cache_exists": False,
            "keep_builds": keep_builds,
            "kept_count": 0,
            "candidate_count": 0,
            "deleted_count": 0,
            "reclaimed_bytes": 0,
            "candidates": [],
            "deleted": [],
            "skipped_symlinks": [],
        }

    safe_cache = assert_safe_output_subdir(cache_dir, tdir, allow_cache=allow_cache, create=False)

    # 1) Protect any file matching active Final Build Manifest SHA-256
    active_shas: set[str] = set()
    manifest_p = build_manifest_path(tdir, "full")
    if manifest_p.is_file():
        try:
            mdata = json.loads(manifest_p.read_text(encoding="utf-8-sig"))
            for entry in (mdata.get("files") or {}).values():
                if isinstance(entry, dict) and entry.get("sha256"):
                    active_shas.add(str(entry["sha256"]).lower())
        except Exception:
            pass

    # 2) Protect filenames from the last `keep_builds` recorded builds in build-history.json
    history_kept_names: set[str] = set()
    history_build_count = 0
    hist_path = safe_cache / "build-history.json"
    if hist_path.is_file() and not _is_symlink_or_junction(hist_path):
        try:
            hdata = json.loads(hist_path.read_text(encoding="utf-8-sig"))
            builds = [b for b in (hdata.get("builds") or []) if isinstance(b, dict)]
            recent = builds[-keep_builds:]
            history_build_count = len(recent)
            for b in recent:
                for fn in b.get("files") or []:
                    if isinstance(fn, str) and fn:
                        history_kept_names.add(fn)
        except Exception:
            pass

    # 3) Inspect top-level .render-cache entries (never touch symlinks, webp/ cache dir, or non-cache files)
    skipped_symlinks: list[str] = []
    protected_names: set[str] = set()
    active_matched_names: set[str] = set()
    legacy_pngs: list[tuple[float, Path, int]] = []

    for child in sorted(safe_cache.iterdir(), key=lambda p: p.name):
        if _is_symlink_or_junction(child):
            skipped_symlinks.append(child.name)
            continue
        if child.is_dir():
            continue
        if not child.is_file():
            continue
        if not _RENDER_CACHE_PNG_RE.match(child.name):
            protected_names.add(child.name)
            continue
        st = child.stat()
        if child.name in history_kept_names:
            protected_names.add(child.name)
            continue
        if active_shas and file_sha256(child).lower() in active_shas:
            protected_names.add(child.name)
            active_matched_names.add(child.name)
            continue
        legacy_pngs.append((st.st_mtime, child, st.st_size))

    # 4) For pre-history legacy PNGs, group by mtime build clusters (120s window) and keep newest remaining slots
    covered_builds = max(history_build_count, 1 if active_matched_names else 0)
    extra_clusters_to_keep = max(0, keep_builds - covered_builds)
    legacy_pngs.sort(key=lambda item: item[0], reverse=True)
    clusters: list[list[tuple[float, Path, int]]] = []
    for item in legacy_pngs:
        if not clusters or (clusters[-1][-1][0] - item[0]) > 120.0:
            clusters.append([item])
        else:
            clusters[-1].append(item)
    for cl in clusters[:extra_clusters_to_keep]:
        for _, p, _ in cl:
            protected_names.add(p.name)

    candidates: list[tuple[Path, int]] = []
    for cl in clusters[extra_clusters_to_keep:]:
        for _, p, sz in cl:
            if p.name not in protected_names:
                candidates.append((p, sz))

    candidate_names = [p.name for p, _ in candidates]
    reclaimable_bytes = sum(sz for _, sz in candidates)
    deleted_names: list[str] = []
    reclaimed_bytes = 0

    if not dry_run and candidates:
        with file_write_lock(tdir / ".trip.lock"):
            for p, sz in candidates:
                if _is_symlink_or_junction(p):
                    skipped_symlinks.append(p.name)
                    continue
                if not p.exists():
                    continue
                safe_old = assert_safe_cleanup_target(p, safe_cache, allow_cache=allow_cache, suffix=".png")
                safe_old.unlink(missing_ok=True)
                deleted_names.append(p.name)
                reclaimed_bytes += sz

    return {
        "ok": True,
        "mode": "dry-run" if dry_run else "apply",
        "cache_exists": True,
        "keep_builds": keep_builds,
        "kept_count": len(protected_names),
        "active_manifest_kept": sorted(active_matched_names),
        "candidate_count": len(candidate_names),
        "reclaimable_bytes": reclaimable_bytes,
        "deleted_count": len(deleted_names),
        "reclaimed_bytes": reclaimed_bytes,
        "candidates": candidate_names,
        "deleted": deleted_names,
        "skipped_symlinks": sorted(set(skipped_symlinks)),
    }


def cmd_cache_prune(args: argparse.Namespace) -> int:
    apply = _exclusive_mode(args)
    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    res = prune_render_cache(
        trip_dir,
        keep_builds=args.keep_builds,
        dry_run=not apply,
        allow_cache=args.allow_cache,
    )
    out: dict[str, Any] = {"stage": "cache-prune", "trip": trip_dir.name}
    out.update(res)
    if not apply:
        out["hint"] = "预览模式未删除任何缓存文件；确认后追加 --apply 清理过期 .render-cache PNG（永久保留当前构建清单与符号链接）。"
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


def cmd_final(args: argparse.Namespace) -> int:
    from gate import (
        build_manifest_path,
        day_render_digest,
        freeze_source_digest,
        plan_digest,
        record_build_manifest,
        record_confirmation,
        render_params_from,
        verify_draft_receipt,
    )
    from handbook import render_handbook
    from markdown_export import render_itinerary_markdown
    from proposal import render_bookings_pdf
    from schema_model import load_trip_with_context
    from shopping_poster import render_shopping_poster
    from validator import validate_trip
    from xhs_poster import render_xhs_posters_for_day

    if not args.confirmed:
        print("拦截：必须先经旅行者审阅 V1 并明确确认后，传入 --confirmed 方可生成 Final 定稿。", file=sys.stderr)
        return 3

    resolved_src = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    frozen_source = freeze_source_digest(resolved_src)
    trip, ctx, resolved = load_trip_with_context(resolved_src, allow_cache=args.allow_cache)
    ctx["allow_cache"] = bool(args.allow_cache)
    src_art, src_rev = trip.get("art_tier"), trip.get("revision")
    if args.art_tier:
        trip["art_tier"] = args.art_tier

    rep = validate_trip(trip, trip_dir=resolved.parent)
    if not rep.ok:
        for e in rep.errors:
            print(f"[ERROR] {e.code} @ {e.location}: {e.message}", file=sys.stderr)
        return 2

    trip_dir = resolved.parent
    ok, reason, _ = verify_draft_receipt(trip_dir, trip, selected_option=args.option or "")
    if not ok:
        print(f"门禁阻断：{reason}", file=sys.stderr)
        return 4

    record_confirmation(
        trip_dir,
        trip,
        decision_note=args.decision or "",
        selected_option=args.option or "",
    )
    # Never let a leftover draft revision badge leak into Final outputs
    rev_str = str(trip.get("revision") or "")
    if "初稿" in rev_str:
        trip["revision"] = rev_str.replace("审阅初稿", "Final 定稿").replace("初稿", "定稿")

    out_dir = assert_safe_output_subdir(args.out or (trip_dir / "定稿"), trip_dir, allow_cache=args.allow_cache, create=True)
    xhs_dir = assert_safe_output_subdir(out_dir / "插画路线图", trip_dir, allow_cache=args.allow_cache, create=True)
    exec_dir = out_dir / "详细执行图"
    cache_dir = assert_safe_output_subdir(trip_dir / ".render-cache", trip_dir, allow_cache=args.allow_cache, create=True)
    prev_manifest_path = build_manifest_path(trip_dir, "full")
    prev_manifest_xhs_names = _read_prev_manifest_xhs_names(
        trip_dir,
        xhs_dir,
        manifest_path=prev_manifest_path,
    )
    prev_manifest_exec_names: set[str] = set()
    if args.with_exec_cards:
        exec_dir = assert_safe_output_subdir(exec_dir, trip_dir, allow_cache=args.allow_cache, create=True)
        prev_manifest_exec_names = _read_prev_manifest_dir_names(
            trip_dir,
            exec_dir,
            manifest_path=prev_manifest_path,
            key_prefixes=("exec_cards",),
        )
    elif exec_dir.exists() or exec_dir.is_symlink():
        # P1: never blindly rmtree(详细执行图); only delete generator-owned exec PNGs registered in previous manifest
        safe_exec = assert_safe_output_subdir(exec_dir, trip_dir, allow_cache=args.allow_cache, create=False)
        prev_manifest_exec_names = _read_prev_manifest_dir_names(
            trip_dir,
            safe_exec,
            manifest_path=prev_manifest_path,
            key_prefixes=("exec_cards",),
        )
        for old_name in sorted(prev_manifest_exec_names):
            old_exec_png = safe_exec / old_name
            if old_exec_png.exists() or old_exec_png.is_symlink():
                safe_old = assert_safe_cleanup_target(old_exec_png, safe_exec, allow_cache=args.allow_cache, suffix=".png")
                safe_old.unlink(missing_ok=True)
        try:
            if not any(safe_exec.iterdir()):
                safe_exec.rmdir()
        except OSError:
            pass

    pub_trip = _sanitize_public_trip_view(trip)
    jobs: list[tuple[str, Path, int, int, str]] = []
    cache_copies: list[tuple[Path, Path]] = []
    active_cache_names: list[str] = []
    png_map: dict[tuple[int, int], Path] = {}
    map_png_map: dict[tuple[int, int], Path] = {}
    exec_png_map: dict[tuple[int, int], Path] = {}
    xhs_rel_map: dict[int, list[str]] = {}
    xhs_map_rel_map: dict[int, list[str]] = {}
    exec_rel_map: dict[int, list[str]] = {}
    expected_xhs_names: set[str] = set()
    expected_exec_names: set[str] = set()

    for d_idx, day in enumerate(pub_trip.get("days") or [], 1):
        d_hash = day_render_digest(pub_trip, day, d_idx)
        day_tag = safe_name(str(day.get("date") or f"D{d_idx}"))
        city_tag = safe_name(str(day.get("city") or f"Day{d_idx}"))

        # Dual-version 1280px Hand-Drawn Route Posters (cached independently per day!):
        # 1) 纯地图版 (*_纯地图.png): pixel-locked masthead + full-bleed hand-drawn map + legend footer
        # 2) 完整长图版 (*_完整长图.png): map + full vertical expanded stop cards, dining, alternatives & notes
        map_markups = render_xhs_posters_for_day(pub_trip, day, d_idx, ctx, map_only=True)
        full_markups = render_xhs_posters_for_day(pub_trip, day, d_idx, ctx, map_only=False)
        for p_idx, (map_mk, full_mk) in enumerate(zip(map_markups, full_markups), 1):
            base_stem = f"{d_idx:02d}_{day_tag}_{city_tag}_{p_idx:02d}"

            map_hash = hashlib.sha256(f"1280x1240\n{map_mk}".encode("utf-8")).hexdigest()[:24]
            map_fname = f"{base_stem}_纯地图.png"
            map_target = assert_exact_file_target(xhs_dir / map_fname, xhs_dir, map_fname, allow_cache=args.allow_cache)
            map_cached = cache_dir / f"xhs-map-{map_hash}.png"
            active_cache_names.append(map_cached.name)
            map_png_map[(d_idx, p_idx)] = map_target
            xhs_map_rel_map.setdefault(d_idx, []).append(f"插画路线图/{map_fname}")
            expected_xhs_names.add(map_fname)
            if map_cached.is_file() and not _is_symlink_or_junction(map_cached) and not args.no_cache:
                safe_copy_file(map_cached, map_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
            else:
                jobs.append((map_mk, map_target, 1280, 1240, "poster"))
                cache_copies.append((map_target, map_cached))

            full_hash = hashlib.sha256(f"1280x1600\n{full_mk}".encode("utf-8")).hexdigest()[:24]
            full_fname = f"{base_stem}_完整长图.png"
            full_target = assert_exact_file_target(xhs_dir / full_fname, xhs_dir, full_fname, allow_cache=args.allow_cache)
            full_cached = cache_dir / f"xhs-full-{full_hash}.png"
            active_cache_names.append(full_cached.name)
            png_map[(d_idx, p_idx)] = full_target
            xhs_rel_map.setdefault(d_idx, []).append(f"插画路线图/{full_fname}")
            expected_xhs_names.add(full_fname)
            if full_cached.is_file() and not _is_symlink_or_junction(full_cached) and not args.no_cache:
                safe_copy_file(full_cached, full_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
            else:
                jobs.append((full_mk, full_target, 1280, 1600, "poster"))
                cache_copies.append((full_target, full_cached))

        # Optional 1080 x 1920 Execution Cards (disabled by default; reuse XHS posters & HTML)
        if args.with_exec_cards:
            from exec_cards import render_execution_cards_for_day  # lazy: optional 1080x1920 cards only

            exec_markups = render_execution_cards_for_day(pub_trip, day, d_idx, ctx)
            for e_idx, markup in enumerate(exec_markups, 1):
                fname = f"{d_idx:02d}_{day_tag}_{city_tag}_{e_idx:02d}.png"
                target = assert_exact_file_target(exec_dir / fname, exec_dir, fname, allow_cache=args.allow_cache)
                cached = cache_dir / f"exec-{d_hash}-{e_idx:02d}.png"
                active_cache_names.append(cached.name)
                exec_png_map[(d_idx, e_idx)] = target
                expected_exec_names.add(fname)
                exec_rel_map.setdefault(d_idx, []).append(f"详细执行图/{fname}")
                if cached.is_file() and not _is_symlink_or_junction(cached) and not args.no_cache:
                    safe_copy_file(cached, target, parent_dir=exec_dir, allow_cache=args.allow_cache)
                else:
                    jobs.append((markup, target, 1080, 1920, "card"))
                    cache_copies.append((target, cached))

    # Standalone 1280px Editorial Shopping Guide Poster (when trip.shopping[] is populated)
    shopping_png_path: Path | None = None
    shopping_rel = ""
    shopping_mk = render_shopping_poster(pub_trip, ctx)
    if shopping_mk:
        shop_fname = "值得购物清单.png"
        shopping_png_path = assert_exact_file_target(xhs_dir / shop_fname, xhs_dir, shop_fname, allow_cache=args.allow_cache)
        shopping_rel = f"插画路线图/{shop_fname}"
        expected_xhs_names.add(shop_fname)
        shop_hash = hashlib.sha256(f"1280x1600\n{shopping_mk}".encode("utf-8")).hexdigest()[:24]
        shop_cached = cache_dir / f"xhs-shop-{shop_hash}.png"
        active_cache_names.append(shop_cached.name)
        if shop_cached.is_file() and not _is_symlink_or_junction(shop_cached) and not args.no_cache:
            safe_copy_file(shop_cached, shopping_png_path, parent_dir=xhs_dir, allow_cache=args.allow_cache)
        else:
            jobs.append((shopping_mk, shopping_png_path, 1280, 1600, "poster"))
            cache_copies.append((shopping_png_path, shop_cached))

    bookings_pdf_path = out_dir / "提前预约与购买清单.pdf"
    if args.with_bookings_pdf and pub_trip.get("bookings"):
        bookings_pdf_path = assert_exact_file_target(bookings_pdf_path, out_dir, "提前预约与购买清单.pdf", allow_cache=args.allow_cache)
        jobs.append((render_bookings_pdf(pub_trip), bookings_pdf_path, 960, 1360, "pdf"))
    elif bookings_pdf_path.exists() or bookings_pdf_path.is_symlink():
        safe_bpdf = assert_safe_cleanup_target(bookings_pdf_path, out_dir, allow_cache=args.allow_cache, suffix=".pdf")
        safe_bpdf.unlink(missing_ok=True)

    if jobs:
        with tempfile.TemporaryDirectory(prefix=".travel-final-", dir=trip_dir) as tmp:
            rasterize(jobs, Path(tmp), allowed_root=trip_dir)
        for src, dst in cache_copies:
            if src.is_file():
                safe_copy_file(src, dst, parent_dir=cache_dir, allow_cache=args.allow_cache)

    # P0-G2: Remove ONLY stale PNGs explicitly registered in the previous build manifest (never delete user-placed PNGs)
    xhs_dir = assert_safe_output_subdir(out_dir / "插画路线图", trip_dir, allow_cache=args.allow_cache, create=False)
    for old_name in sorted(prev_manifest_xhs_names - expected_xhs_names):
        old_png = xhs_dir / old_name
        if old_png.exists() or old_png.is_symlink():
            safe_old = assert_safe_cleanup_target(old_png, xhs_dir, allow_cache=args.allow_cache, suffix=".png")
            safe_old.unlink(missing_ok=True)
    if args.with_exec_cards and prev_manifest_exec_names:
        safe_exec_post = assert_safe_output_subdir(out_dir / "详细执行图", trip_dir, allow_cache=args.allow_cache, create=False)
        for old_name in sorted(prev_manifest_exec_names - expected_exec_names):
            old_png = safe_exec_post / old_name
            if old_png.exists() or old_png.is_symlink():
                safe_old = assert_safe_cleanup_target(old_png, safe_exec_post, allow_cache=args.allow_cache, suffix=".png")
                safe_old.unlink(missing_ok=True)

    # Plan A Lean Final: 1 single All-in-One offline interactive HTML + daily dual-version 1280px PNG posters (+ shopping poster)
    handbook_path = assert_exact_file_target(out_dir / "行程总规划.html", out_dir, "行程总规划.html", allow_cache=args.allow_cache)
    atomic_write_text(
        handbook_path,
        render_handbook(
            pub_trip,
            ctx,
            png_map=png_map,
            map_png_map=map_png_map,
            xhs_rel_map=xhs_rel_map,
            xhs_map_rel_map=xhs_map_rel_map,
            shopping_png=shopping_png_path,
            shopping_rel=shopping_rel,
        ),
    )

    # Clean up redundant standalone HTML shells now merged into 行程总规划.html
    for legacy_name in (LEGACY_ATLAS_GUIDE_FILE, "每日图册.html", "路线互动图.html"):
        legacy_file = out_dir / legacy_name
        if legacy_file.exists() or legacy_file.is_symlink():
            safe_legacy = assert_safe_cleanup_target(legacy_file, out_dir, allow_cache=args.allow_cache, suffix=".html")
            safe_legacy.unlink(missing_ok=True)

    # Sync unidirectional human-readable itinerary.md
    if not args.no_markdown:
        md_path = assert_exact_file_target(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
        atomic_write_text(md_path, render_itinerary_markdown(trip))

    files_out: dict[str, Any] = {
        "handbook_html": str(handbook_path),
        "xhs_map_posters": sum(len(v) for v in xhs_map_rel_map.values()),
        "xhs_full_posters": sum(len(v) for v in xhs_rel_map.values()),
        "xhs_posters": sum(len(v) for v in xhs_map_rel_map.values()) + sum(len(v) for v in xhs_rel_map.values()),
    }
    if shopping_png_path and shopping_png_path.is_file():
        files_out["shopping_poster"] = str(shopping_png_path)
    if args.with_bookings_pdf and bookings_pdf_path.is_file():
        files_out["bookings_pdf"] = str(bookings_pdf_path)
    if args.with_exec_cards:
        files_out["exec_cards"] = sum(len(v) for v in exec_rel_map.values())
    if getattr(args, "with_kml", False):
        from extras_export import export_kml

        extras_dir = assert_safe_output_subdir(trip_dir / "扩展导出", trip_dir, allow_cache=args.allow_cache, create=True)
        kml_name = f"{safe_name(trip_dir.name)}-route.kml"
        kml_target = assert_exact_file_target(extras_dir / kml_name, extras_dir, kml_name, allow_cache=args.allow_cache)
        files_out["kml"] = str(export_kml(trip, kml_target))

    # Build Manifest: bind the exact Final outputs (SHA-256 + bytes, trip-relative paths) to the plan digest,
    # so `verify` can prove it audits the very same handbook that `final` produced.
    manifest_files: dict[str, Any] = {
        "handbook_html": handbook_path,
        "xhs_map_posters": [map_png_map[k] for k in sorted(map_png_map)],
        "xhs_full_posters": [png_map[k] for k in sorted(png_map)],
    }
    if shopping_png_path and shopping_png_path.is_file():
        manifest_files["shopping_poster"] = shopping_png_path
    if args.with_bookings_pdf and bookings_pdf_path.is_file():
        manifest_files["bookings_pdf"] = bookings_pdf_path
    if args.with_exec_cards and exec_png_map:
        manifest_files["exec_cards"] = [exec_png_map[k] for k in sorted(exec_png_map)]
    rparams = render_params_from(trip, source_trip={"art_tier": src_art, "revision": src_rev})
    digest_val = plan_digest(trip)
    manifest_path = record_build_manifest(
        trip_dir,
        trip,
        variant="full",
        files=manifest_files,
        source=frozen_source,
        render_params=rparams,
    )
    files_out["build_manifest"] = str(manifest_path)

    _record_cache_build_history(cache_dir, active_cache_names, plan_digest_val=digest_val, allow_cache=args.allow_cache)
    prune_info: dict[str, Any] | None = None
    if getattr(args, "prune_cache", False):
        prune_info = prune_render_cache(trip_dir, keep_builds=2, dry_run=False, allow_cache=args.allow_cache)

    result_obj: dict[str, Any] = {
        "stage": "final",
        "plan_digest": digest_val,
        "out_dir": str(out_dir),
        "rendered_new_pngs": len(jobs),
        "files": files_out,
    }
    if prune_info is not None:
        result_obj["cache_prune"] = {
            "deleted_count": prune_info["deleted_count"],
            "reclaimed_bytes": prune_info["reclaimed_bytes"],
            "kept_count": prune_info["kept_count"],
        }
    print(json.dumps(result_obj, ensure_ascii=False, indent=2))
    return 0


def _parse_verify_stdout(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        start = raw.find("{")
        if start >= 0:
            try:
                data = json.loads(raw[start:])
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def cmd_verify(args: argparse.Namespace) -> int:
    import gate as gate_mod
    from gate import (
        SourceDigestError,
        build_manifest_path,
        check_source_against_manifest,
        describe_source_errors,
        file_sha256,
        freeze_source_digest,
        record_verify_receipt,
        record_verify_receipt_checked,
        verify_build_manifest_match,
    )

    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    handbook_path = assert_trip_dir_output(args.html or (trip_dir / "定稿" / "行程总规划.html"), trip_dir, allow_cache=args.allow_cache)
    if not handbook_path.is_file():
        print(f"错误：找不到定稿手册 {handbook_path}，请先执行 final 定稿。", file=sys.stderr)
        return 1
    node = shutil.which("node")
    if not node:
        print("错误：找不到 Node.js，无法执行离线浏览器验收。", file=sys.stderr)
        return 1

    # 1) Pre-check (fail-closed): freeze on-disk source digest + verify Build Manifest & source match
    try:
        frozen_source = freeze_source_digest(resolved)
    except SourceDigestError as exc:
        print(f"验收阻断：{exc}", file=sys.stderr)
        return 5

    manifest_path = build_manifest_path(trip_dir, "full")
    has_manifest = manifest_path.is_file()
    manifest_info: dict[str, Any] = {"present": has_manifest}
    if not has_manifest:
        frozen_html_sha = file_sha256(handbook_path)
        manifest_info["pre_check"] = "FAIL"
        manifest_info["html_sha256"] = frozen_html_sha
        receipt = record_verify_receipt(
            trip_dir,
            None,
            handbook_path,
            False,
            {"build_manifest_pre_check": False},
            html_sha256=frozen_html_sha,
            manifest_matched=False,
            expected_source=frozen_source,
            source_path=resolved,
        )
        print("验收阻断：找不到定稿构建清单（.review/build-manifest-full.json），请先执行 final 定稿。", file=sys.stderr)
        print(json.dumps({
            "ok": False,
            "stage": "verify",
            "build_manifest": manifest_info,
            "verify_receipt": receipt.relative_to(trip_dir).as_posix(),
            "failures": ["BUILD_MANIFEST_MISSING"],
        }, ensure_ascii=False, indent=2))
        return 5

    pre_ok, pre_reason, pre_det = verify_build_manifest_match(manifest_path, handbook_path)
    src_pre_errs = check_source_against_manifest(resolved, manifest_path, frozen=frozen_source)
    frozen_manifest_sha = str((pre_det or {}).get("manifest_sha256") or file_sha256(manifest_path))
    frozen_html_sha = str((pre_det or {}).get("actual_sha256") or file_sha256(handbook_path))
    manifest_info["pre_check"] = "PASS" if (pre_ok and not src_pre_errs) else "FAIL"
    manifest_info["source_pre_check"] = "PASS" if not src_pre_errs else "FAIL"
    manifest_info["manifest_sha256"] = frozen_manifest_sha
    manifest_info["html_sha256"] = frozen_html_sha
    if src_pre_errs:
        manifest_info["source_errors"] = src_pre_errs
    if not pre_ok or src_pre_errs:
        receipt = record_verify_receipt(
            trip_dir,
            manifest_path,
            handbook_path,
            False,
            {"build_manifest_pre_check": bool(pre_ok), "source_pre_check": not src_pre_errs},
            manifest_sha256=frozen_manifest_sha,
            html_sha256=frozen_html_sha,
            manifest_matched=bool(pre_ok),
            expected_source=frozen_source,
            source_path=resolved,
        )
        pre_failures: list[str] = []
        if not pre_ok:
            print(f"验收阻断：{pre_reason}", file=sys.stderr)
            pre_failures.append("BUILD_MANIFEST_MISMATCH")
        if src_pre_errs:
            print(f"验收阻断：{describe_source_errors(src_pre_errs)}", file=sys.stderr)
            pre_failures.extend(src_pre_errs)
        print(json.dumps({
            "ok": False,
            "stage": "verify",
            "build_manifest": manifest_info,
            "verify_receipt": receipt.relative_to(trip_dir).as_posix(),
            "failures": pre_failures,
        }, ensure_ascii=False, indent=2))
        return 5

    # 2) Offline multi-viewport browser audit
    proc = subprocess.run([node, str(VERIFY_CJS), str(handbook_path)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    summary = _parse_verify_stdout(proc.stdout)
    struct_errs = _validate_verify_report_structure(summary)
    ok = proc.returncode == 0 and bool(summary and summary.get("ok")) and not struct_errs

    # 3) Post-check: Build Manifest, audited HTML, AND on-disk trip.json source must all remain unchanged
    post_ok, post_reason, post_det = verify_build_manifest_match(manifest_path, handbook_path)
    if post_ok and (
        not isinstance(post_det, dict)
        or post_det.get("manifest_sha256") != frozen_manifest_sha
        or post_det.get("actual_sha256") != frozen_html_sha
    ):
        post_ok = False
        post_reason = "构建清单或定稿 HTML 在验收期间发生哈希漂移，请重新执行 final 定稿。"
    src_post_errs = check_source_against_manifest(resolved, manifest_path, frozen=frozen_source)
    manifest_info["source_post_check"] = "PASS" if not src_post_errs else "FAIL"
    if src_post_errs:
        manifest_info["source_errors"] = src_post_errs
        print(f"验收阻断：{describe_source_errors(src_post_errs)}", file=sys.stderr)
        ok = False
    manifest_info["post_check"] = "PASS" if (post_ok and not src_post_errs) else "FAIL"
    if not post_ok:
        print(f"验收阻断：{post_reason}", file=sys.stderr)
        ok = False

    manifest_bound_ok = bool(pre_ok and post_ok)
    receipt_path, receipt_data = record_verify_receipt_checked(
        trip_dir,
        manifest_path,
        handbook_path,
        ok,
        summary,
        expected_manifest_sha256=frozen_manifest_sha,
        expected_html_sha256=frozen_html_sha,
        manifest_matched=manifest_bound_ok,
        expected_source=frozen_source,
        source_path=resolved,
    )
    receipt_ok = bool(receipt_data.get("ok"))
    receipt_matched = bool(receipt_data.get("manifest_matched"))
    source_matched = bool(receipt_data.get("source_matched", not src_post_errs))
    if not receipt_matched:
        if post_ok:
            print("验收阻断：签署验收回执时检测到构建清单或定稿 HTML 哈希漂移，请重新执行 final 定稿。", file=sys.stderr)
        manifest_info["post_check"] = "FAIL"
    if not source_matched:
        if not src_post_errs:
            print("验收阻断：签署验收回执时检测到源行程 trip.json 发生变更，请重新执行 final 定稿。", file=sys.stderr)
        manifest_info["source_post_check"] = "FAIL"
        manifest_info["post_check"] = "FAIL"

    if summary is None:
        if proc.stdout.strip():
            print(proc.stdout.strip(), file=sys.stderr)
        summary = {"ok": False, "failures": ["VERIFY_OUTPUT_UNPARSEABLE"]}
    out = dict(summary)
    fails = list(out.get("failures") or [])

    # P0-G1/P0-G defense-in-depth: require structured viewport matrix + every mandatory check code explicitly PASS
    for code in struct_errs:
        receipt_ok = False
        if code not in fails:
            fails.append(code)
    required_codes = tuple(getattr(gate_mod, "REQUIRED_VERIFY_CHECK_CODES", _FALLBACK_REQUIRED_VERIFY_CODES))
    receipt_summary = receipt_data.get("summary") if isinstance(receipt_data.get("summary"), dict) else {}
    receipt_checks = receipt_summary.get("check_codes") if isinstance(receipt_summary.get("check_codes"), dict) else {}
    for code in required_codes:
        val = receipt_checks.get(code)
        if val != "PASS":
            receipt_ok = False
            tag = f"MISSING_CHECK:{code}" if val is None else f"CHECK_FAILED:{code}"
            if tag not in fails:
                fails.append(tag)
    if not receipt_matched and "BUILD_MANIFEST_MISMATCH" not in fails:
        fails.append("BUILD_MANIFEST_MISMATCH")
    if not source_matched:
        for code in (src_post_errs or ["SOURCE_DIGEST_MISMATCH"]):
            if code not in fails:
                fails.append(code)
    out["failures"] = fails
    out["ok"] = receipt_ok
    out["build_manifest"] = manifest_info
    out["verify_receipt"] = receipt_path.relative_to(trip_dir).as_posix()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if not receipt_matched or not source_matched:
        return 5
    if not receipt_ok:
        return proc.returncode or 1
    return 0


def cmd_export_extras(args: argparse.Namespace) -> int:
    from extras_export import export_ics, export_kml, export_xlsx
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    pub_trip = _sanitize_public_trip_view(trip)
    trip_dir = resolved.parent
    out_dir = assert_safe_output_subdir(args.out or (trip_dir / "扩展导出"), trip_dir, allow_cache=args.allow_cache, create=True)
    slug = safe_name(trip_dir.name)
    fmts = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    produced = {}
    if "ics" in fmts:
        ics_name = f"{slug}-reminders.ics"
        ics_target = assert_exact_file_target(out_dir / ics_name, out_dir, ics_name, allow_cache=args.allow_cache)
        produced["ics"] = str(export_ics(pub_trip, ics_target))
    if "kml" in fmts:
        kml_name = f"{slug}-route.kml"
        kml_target = assert_exact_file_target(out_dir / kml_name, out_dir, kml_name, allow_cache=args.allow_cache)
        produced["kml"] = str(export_kml(pub_trip, kml_target))
    ledger_info: dict[str, Any] | None = None
    if "xlsx" in fmts:
        import ledger as ledger_mod

        ledger_summary = None
        # v4.0: public 扩展导出/ XLSX gets aggregated numeric summary only (include_detail_sheet=False)
        if ledger_mod.ledger_path(trip_dir).is_file():
            ledger_summary = ledger_mod.summarize_ledger(ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache), trip=trip)
            ledger_info = {
                "events_count": ledger_summary.get("events_count", 0),
                "net_display": ledger_summary.get("net_display", ""),
            }
        xlsx_name = f"{slug}-budget-checklist.xlsx"
        xlsx_target = assert_exact_file_target(out_dir / xlsx_name, out_dir, xlsx_name, allow_cache=args.allow_cache)
        produced["xlsx"] = str(
            export_xlsx(pub_trip, xlsx_target, ledger_summary=ledger_summary, include_detail_sheet=False)
        )
        if args.private_ledger_detail:
            priv_target = assert_private_output(trip_dir / "private" / f"{slug}-ledger-detail.xlsx", trip_dir, allow_cache=args.allow_cache)
            priv_target.parent.mkdir(parents=True, exist_ok=True)
            detail_summary = ledger_summary or ledger_mod.summarize_ledger(ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache), trip=trip)
            export_xlsx(trip, priv_target, ledger_summary=detail_summary, include_detail_sheet=True)
            produced["private_xlsx"] = _rel_to_trip(priv_target, trip_dir)
    out: dict[str, Any] = {"stage": "export-extras", "files": produced}
    if ledger_info is not None:
        out["ledger"] = ledger_info
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0



# ---------------------------------------------------------------------------
# v4.0 solo backpacker: personal ledger (private/ledger.json, zero multi-person AA)
# ---------------------------------------------------------------------------

def _exclusive_mode(args: argparse.Namespace) -> bool:
    """Return True for --apply; default (or explicit --dry-run) is a safe preview that writes nothing."""
    if getattr(args, "apply", False) and getattr(args, "dry_run", False):
        raise ValueError("--dry-run 与 --apply 不能同时使用。")
    return bool(getattr(args, "apply", False))


def _resolve_trip_input(raw: str | Path, trip_dir: Path, *, allow_cache: bool) -> Path:
    """Resolve a user-supplied input file: relative paths are tried against the trip folder first.

    Files under private/ go through ``assert_private_input``; anything else must stay inside the trip folder.
    Error messages never echo absolute local paths.
    """
    cand = Path(str(raw))
    if not cand.is_absolute():
        cand = (trip_dir / cand) if (trip_dir / cand).exists() else cand.resolve()
    real = Path(os.path.realpath(cand))
    priv = Path(os.path.realpath(trip_dir / "private"))
    if real == priv or priv in real.parents:
        return assert_private_input(real, trip_dir, allow_cache=allow_cache)
    src = assert_trip_dir_output(real, trip_dir, allow_cache=allow_cache)
    if not src.is_file():
        raise FileNotFoundError(f"找不到输入文件：{src.name}")
    return src


def _compact_summary(s: dict[str, Any]) -> dict[str, Any]:
    keys = ("base_currency", "spent_display", "refunded_display", "net_display", "spent_base_minor",
            "refunded_base_minor", "net_base_minor", "budget_range", "by_category", "by_currency", "events_count")
    return {k: s[k] for k in keys if k in s}


def _trip_base_currency(trip: dict[str, Any]) -> str:
    try:
        import ledger as ledger_mod

        return str(ledger_mod.resolve_base_currency(trip) or "CNY")
    except Exception:
        return "CNY"


def _expected_trip_id(trip: dict[str, Any], trip_dir: Path | None = None) -> str:
    from trip_identity import resolve_trip_identity

    return resolve_trip_identity(trip, trip_dir).trip_id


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
    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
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
    assert_private_output(ledger_mod.ledger_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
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



# ---------------------------------------------------------------------------
# v4.0: price watch (quotes.json only), pre-departure recheck, Google Calendar sync
# ---------------------------------------------------------------------------

def _rel_to_trip(path_like: Any, trip_dir: Path) -> str:
    """Render a path trip-relative (never leak absolute local paths into CLI JSON)."""
    if not path_like:
        return ""
    p = Path(str(path_like))
    try:
        return Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(trip_dir))).as_posix()
    except ValueError:
        return p.name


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
    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    assert_trip_dir_output(quotes_mod.quotes_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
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
    assert_trip_dir_output(calendar_mod.state_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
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
        fallback_target = assert_trip_dir_output(trip_dir / "扩展导出" / f"{safe_name(trip_dir.name)}-calendar-sync.ics", trip_dir, allow_cache=args.allow_cache)
        fallback_target.parent.mkdir(parents=True, exist_ok=True)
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


# ---------------------------------------------------------------------------
# v4.5 solo backpacker: on-trip advice, flight snapshot, intake, city cards, archive
# ---------------------------------------------------------------------------

def _rel_to_base(path_like: Any, base_dir: Path) -> str:
    """Render a path relative to ``base_dir`` (never leak absolute local paths into CLI JSON)."""
    if not path_like:
        return ""
    p = Path(str(path_like))
    try:
        return Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(base_dir))).as_posix()
    except ValueError:
        return p.name


def _production_prefs_path() -> Path:
    """Production CLI may ONLY ever read/write workspace-root preferences.md (no arbitrary --prefs-path)."""
    return assert_exact_file_target(PROJECT_ROOT / "preferences.md", PROJECT_ROOT, "preferences.md", allow_cache=False)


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
        real_src = real_path(cand)
        try:
            real_src.relative_to(real_path(CACHE_ROOT))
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
    status_file = assert_trip_dir_output(flight_status_mod.flight_status_path(trip_dir), trip_dir, allow_cache=args.allow_cache)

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

    lib_root = resolve_library_root(args.library_dir, allow_cache=args.allow_cache)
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
    lib_root = resolve_library_root(args.library_dir, allow_cache=args.allow_cache)
    # Production archive may ONLY ever touch workspace-root preferences.md (no --prefs-path override)
    prefs_target = _production_prefs_path()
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


# ---------------------------------------------------------------------------
# v5.0 everyday shortcuts (thin wrappers reusing existing services; zero duplicated logic)
# ---------------------------------------------------------------------------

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
    status_file = assert_trip_dir_output(flight_status_mod.flight_status_path(trip_dir), trip_dir, allow_cache=args.allow_cache)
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
    lib_root = resolve_library_root(args.library_dir, allow_cache=args.allow_cache)
    pack_src = _resolve_trip_input(args.pack, trip_dir, allow_cache=args.allow_cache)

    conflict_types = tuple(
        t for t in (
            getattr(home_pack_mod, "HomePackConflictError", None),
            getattr(ledger_mod, "LedgerConflictError", None),
            getattr(recap_mod, "BaselineConflictError", None),
        )
        if isinstance(t, type) and issubclass(t, Exception)
    )

    prefs_target = _production_prefs_path()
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="travel_cli", description="Travel workspace workflow CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="环境自检（uv依赖/Playwright/浏览器/边界根）")

    p_val = sub.add_parser("validate", help="机械校验 trip.json（ERROR阻断 / WARN提示）")
    p_val.add_argument("trip", type=Path)
    p_val.add_argument("--json", action="store_true")
    p_val.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_bm = sub.add_parser("prepare-basemaps", help="下载并渲染 OpenFreeMap 静音编辑风街区底图")
    p_bm.add_argument("trip", type=Path)
    p_bm.add_argument("--strict", action="store_true", help="离线时直接报错而非降级")
    p_bm.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_dr = sub.add_parser("draft", help="生成 V1 初稿三件套（方案PDF + 总路线图PNG + 互动地图HTML）并写审阅收据")
    p_dr.add_argument("trip", type=Path)
    p_dr.add_argument("--out", type=Path)
    p_dr.add_argument("--no-markdown", action="store_true")
    p_dr.add_argument("--no-basemaps", action="store_true", help="跳过自动拉取 OpenFreeMap 街区底图")
    p_dr.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fn = sub.add_parser("final", help="验证确认门禁后生成 Final 全套离线杂志与小红书每日图")
    p_fn.add_argument("trip", type=Path)
    p_fn.add_argument("--confirmed", action="store_true", help="旅行者已审阅 V1 并明确确认")
    p_fn.add_argument("--decision", default="", help="记录确认摘要")
    p_fn.add_argument("--option", default="", help="记录选中的 V1 备选方案")
    p_fn.add_argument("--art-tier", choices=["fast", "curated", "deluxe"], default=None)
    p_fn.add_argument("--out", type=Path)
    p_fn.add_argument("--no-cache", action="store_true")
    p_fn.add_argument("--with-bookings-pdf", action="store_true", help="按需额外导出独立《提前预约与购买清单.pdf》（默认关闭，HTML 内已自带预约清单与打印样式）")
    p_fn.add_argument("--with-exec-cards", action="store_true", help="按需额外生成 1080×1920 手机版执行图（默认关闭）")
    p_fn.add_argument("--with-kml", action="store_true", help="按需顺手导出 Organic Maps .kml 离线标点包至 扩展导出/")
    p_fn.add_argument("--prune-cache", action="store_true", help="定稿后自动按 keep_builds=2 清理 .render-cache 过期 PNG（保留当前清单与近 2 版）")
    p_fn.add_argument("--no-markdown", action="store_true")
    p_fn.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_vf = sub.add_parser(
        "verify",
        help="断网多视口（360/390/412/1440px）自动验收定稿 行程总规划.html",
        description="断网多视口（360/390/412/1440px）自动验收定稿 行程总规划.html",
    )
    p_vf.add_argument("trip", type=Path)
    p_vf.add_argument("--html", type=Path, help="可选：覆盖待验收 HTML 路径（默认 trips/<slug>/定稿/行程总规划.html）")
    p_vf.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ex = sub.add_parser("export-extras", help="按需导出 .ics 日历 / .kml 离线地图 / .xlsx 预算表")
    p_ex.add_argument("trip", type=Path)
    p_ex.add_argument("--formats", default="ics,kml,xlsx")
    p_ex.add_argument("--out", type=Path)
    p_ex.add_argument("--private-ledger-detail", action="store_true", help="可选：额外向当前行程 private/ 输出含个人实付明细页的私密 XLSX（扩展导出/ 默认仅含汇总数值）")
    p_ex.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_cp = sub.add_parser("cache-prune", help="v5.0.1 受控清理 .render-cache 过期 PNG（默认预览，保留当前清单与最近 N 版）")
    p_cp.add_argument("trip", type=Path)
    p_cp.add_argument("--keep-builds", type=int, default=2, help="保留最近构建版本数（默认 2，含当前构建清单）")
    p_cp.add_argument("--dry-run", action="store_true", help="仅预览可清理文件，不删除（默认行为）")
    p_cp.add_argument("--apply", action="store_true", help="确认清理过期缓存 PNG（绝不删当前清单或符号链接）")
    p_cp.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_cp.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_mg = sub.add_parser("migrate-ids", help="一次性幂等固化 trip_id / 稳定实体 ID / data_revision / legacy_key_map（默认仅预览）")
    p_mg.add_argument("trip", type=Path)
    p_mg.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_mg.add_argument("--apply", action="store_true", help="在 .trip.lock 下补丁式原子写回原始 JSON")
    p_mg.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_of = sub.add_parser("offers", help="极限背包客独立比价：机票（默认免托运）与青旅/胶囊/平价住宿（低价优先）分开评估")
    p_of.add_argument("trip", type=Path)
    p_of.add_argument("--mode", choices=["flight", "hotel"], default=None, help="flight=机票 / hotel=住宿（二者永不捆绑）")
    p_of.add_argument("--add-json", default=None, help="新增报价：行程目录内 JSON 文件或内联 JSON（对象/数组/含 flights、hotels 数组）")
    p_of.add_argument("--select", default=None, metavar="OBS_ID", help="冻结所选 observation_id（需配合 --mode）")
    p_of.add_argument("--links", action="store_true", help="生成官方公开比价直链（link_only，不写价格历史）")
    p_of.add_argument("--live-fli", action="store_true", help="可选免 Key fli 实时查价（缺包/离线自动降级为直链）")
    p_of.add_argument("--summary", action="store_true", help="输出排序结果与 Top-3 差异化推荐")
    p_of.add_argument("--include-checked-bag", action="store_true", help="机票总价计入托运行李费（默认不计，极限背包客免托运）")
    p_of.add_argument("--origin", default="")
    p_of.add_argument("--destination", default="")
    p_of.add_argument("--depart", default="", help="出发日期 YYYY-MM-DD")
    p_of.add_argument("--return", dest="return_date", default="", help="返程日期 YYYY-MM-DD")
    p_of.add_argument("--checkin", default="")
    p_of.add_argument("--checkout", default="")
    p_of.add_argument("--guests", type=int, default=1)
    p_of.add_argument("--currency", default="CNY")
    p_of.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v4.0 solo backpacker: vouchers, price watch, recheck, calendar, personal ledger ----
    p_ib = sub.add_parser("import-booking", help="v4.0 确认单回填：private/ 内 EML/PDF/PKPass 或选定 Gmail 载荷解析去重（默认仅预览）")
    p_ib.add_argument("trip", type=Path)
    src_grp = p_ib.add_mutually_exclusive_group(required=True)
    src_grp.add_argument("--file", default=None, help="当前行程 private/ 内的确认单文件（.eml/.pdf/.pkpass/.txt）")
    src_grp.add_argument("--gmail-payload", default=None, help="当前行程 private/ 内已选定的 Gmail 导出 JSON 载荷")
    p_ib.add_argument("--dry-run", action="store_true", help="仅脱敏预览不写盘（默认行为）")
    p_ib.add_argument("--apply", action="store_true", help="在单一 .trip.lock 事务内回填 trip.json 非敏感决策字段 + private/vouchers_index.json + 实付账本")
    p_ib.add_argument("--expected-base-revision", type=int, default=None, help="可选：绑定预览返回的 base_data_revision，trip.json 已变则阻断（退出码 6）")
    p_ib.add_argument("--expected-trip-sha", default=None, help="可选：绑定预览返回的 trip_sha256，trip.json 已变则阻断（退出码 6）")
    p_ib.add_argument("--expected-source-sha", default=None, help="可选：绑定预览返回的 source_sha256，确认单原文件已变则阻断（退出码 6）")
    p_ib.add_argument("--record-payment", action="store_true", help="显式声明已实付结算（仅限已确认预订；到店付默认记 0，仅在本人结清后显式启用；纯询价单无效）")
    p_ib.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_wt = sub.add_parser("watch", help="v4.0 同条件 live_quote 定时扫价（仅写 quotes.json，告警去重、到期停机）")
    p_wt.add_argument("trip", type=Path)
    p_wt.add_argument("--add-flight", action="store_true", help="新增机票降价监控（需 --origin/--destination/--depart）")
    p_wt.add_argument("--add-hotel", action="store_true", help="新增住宿降价监控（需 --destination/--checkin/--checkout + --adapter）")
    p_wt.add_argument("--list", action="store_true", help="列出全部监控")
    p_wt.add_argument("--run", action="store_true", help="执行一次扫价（配合 /schedule 定时）")
    p_wt.add_argument("--schedule-hint", action="store_true", help="输出可直接粘贴的 /schedule 定时口令")
    p_wt.add_argument("--target-price", type=float, default=None)
    p_wt.add_argument("--drop-pct", type=float, default=None, help="较首次观测基准价下降百分比告警")
    p_wt.add_argument("--currency", default="CNY")
    p_wt.add_argument("--expires-on", default="", help="监控截止日 YYYY-MM-DD（或出行日已过自动停机）")
    p_wt.add_argument("--label", default="")
    p_wt.add_argument("--timezone", default="Asia/Shanghai")
    p_wt.add_argument("--adapter", default="", help="live_quote 适配器（机票默认 fli）")
    p_wt.add_argument("--origin", default="")
    p_wt.add_argument("--destination", default="")
    p_wt.add_argument("--depart", default="")
    p_wt.add_argument("--return", dest="return_date", default="")
    p_wt.add_argument("--checkin", default="")
    p_wt.add_argument("--checkout", default="")
    p_wt.add_argument("--cron", default="", help="自定义 /schedule cron（默认每 6 小时错峰）")
    p_wt.add_argument("--force", action="store_true", help="忽略失败退避窗口立即扫价")
    p_wt.add_argument("--offline", action="store_true", help="离线运行：不联网、不记录任何价格点")
    p_wt.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_wt.add_argument("--apply", action="store_true", help="确认写入 quotes.json（--add-* / --run 需带此项才落盘）")
    p_wt.add_argument("--fixture", default="", help=argparse.SUPPRESS)
    p_wt.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_rc = sub.add_parser("recheck", help="v4.0/v5.0.1 行前复检：Open-Meteo 天气 + 过期假设 + 航班晚点连锁（只读 trip.json，默认不写天气缓存）")
    p_rc.add_argument("trip", type=Path)
    p_rc.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-7")
    p_rc.add_argument("--flight-delay", action="append", default=[], metavar="SPEC", help="航班晚点，如 NH967=+90 / flt_01=+1h30m（可重复）")
    p_rc.add_argument("--offline", action="store_true", help="不联网：天气改用 .review/recheck-cache.json 缓存并标注 stale")
    p_rc.add_argument("--write-cache", action="store_true", help="显式将联网天气快照写入 .review/recheck-cache.json（默认不写盘）")
    p_rc.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 AI 上下文 token）")
    p_rc.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_rc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_sc = sub.add_parser("sync-calendar", help="v4.0 抢票/取消死线按逻辑键幂等同步 Google 日历（默认仅预览，离线退 .ics）")
    p_sc.add_argument("trip", type=Path)
    p_sc.add_argument("--dry-run", action="store_true", help="仅预览（默认行为）")
    p_sc.add_argument("--apply", action="store_true", help="写入 Google 日历（gcalendar 不可用时自动输出 .ics）")
    p_sc.add_argument("--calendar-id", default="primary")
    p_sc.add_argument("--account", default="", help="可选 gcalendar 账号（AGY_ACCOUNT）")
    p_sc.add_argument("--fallback-ics", action="store_true", help="不连 Google，直接导出 扩展导出/<slug>-calendar-sync.ics")
    p_sc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ml = sub.add_parser("merge-ledger", help="v4.0 手机端个人实付草稿按 event_id 幂等合并至 private/ledger.json（默认仅预览）")
    p_ml.add_argument("trip", type=Path)
    p_ml.add_argument("draft", help="手机导出的 solo-ledger-draft.json（行程目录或 private/ 内）")
    p_ml.add_argument("--dry-run", action="store_true", help="仅预览（默认行为）")
    p_ml.add_argument("--apply", action="store_true", help="在 .trip.lock + private/.ops 日志下原子追加")
    p_ml.add_argument("--operation-id", default="", help="可选：绑定预览输出的 operation_id，账本已变则拒绝")
    p_ml.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_lg = sub.add_parser("ledger", help="v4.0 查看个人单人账本（预算 vs 实付/退款/净支出）")
    p_lg.add_argument("trip", type=Path)
    p_lg.add_argument("--summary", action="store_true", help="仅输出汇总（不列事件明细）")
    p_lg.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v4.5 solo backpacker: on-trip advice, flight snapshot, intake, city cards, archive ----
    p_ar = sub.add_parser("advise-route", help="v4.5 现场应变（起晚/下雨/排队）与受约束同片区路线微调（只读 trip.json）")
    p_ar.add_argument("trip", type=Path)
    p_ar.add_argument("--day", default=None, help="目标日程（day_id 如 d1、序号 1 或日期 YYYY-MM-DD；默认第 1 天）")
    p_ar.add_argument("--scenario", choices=list(_ADVISE_SCENARIOS), default="late", help="场景：late / rain / queue / optimize")
    p_ar.add_argument("--delay-min", type=int, default=45, help="延误/压缩分钟数（默认 45）")
    p_ar.add_argument("--from-stop", default=None, help="当前所在或起始评估站点 stop_id")
    p_ar.add_argument("--blocked-stop", default=None, help="遇阻/排长队站点 stop_id")
    p_ar.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 50%–71% token）")
    p_ar.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fs = sub.add_parser("flight-status", help="v4.5/v5.0 航班动态快照（默认预览；--apply 写 .review/flight-status.json + 官方直链 + 晚点连锁重算）")
    p_fs.add_argument("trip", type=Path)
    fs_mode = p_fs.add_mutually_exclusive_group()
    fs_mode.add_argument("--flight", default=None, help="要记录快照的航班 flight_id 或航班号（如 NH968）")
    fs_mode.add_argument("--list", action="store_true", help="只读查看已保存的航班快照与官方直链")
    p_fs.add_argument("--estimated-arr", default=None, help="预计到达时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fs.add_argument("--estimated-dep", default=None, help="预计起飞时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fs.add_argument("--delay-min", type=int, default=None, help="手动延误分钟数（正数晚点、0=准点、负数提前）")
    p_fs.add_argument("--terminal", default=None, help="变更后的航站楼")
    p_fs.add_argument("--gate", default=None, help="登机口")
    p_fs.add_argument("--status", default=None, help="航班状态（如 delayed / on_time / boarding）")
    p_fs.add_argument("--source", default="manual", help="快照来源（默认 manual）")
    p_fs.add_argument("--offline", action="store_true", help="连锁重算时不联网拉取天气")
    p_fs.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_fs.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-1")
    p_fs.add_argument("--dry-run", action="store_true", help="仅预览合并后快照与晚点连锁，不写盘（默认行为）")
    p_fs.add_argument("--apply", action="store_true", help="确认写入 .review/flight-status.json")
    p_fs.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_in = sub.add_parser("intake", help="v4.5/v5.0 攻略/备忘录导入草案（默认预览；--apply 写 intake_draft.json，绝不覆盖 trip.json）")
    p_in.add_argument("raw_file", type=Path, help="原始攻略文件（.txt / .md / .docx；严禁读取 private/）")
    p_in.add_argument("--trip-dir", type=Path, required=True, help="目标行程目录（如 trips/2026-10-kansai）")
    p_in.add_argument("--title", default="", help="可选：覆盖草案标题")
    p_in.add_argument("--destination", default="", help="可选：覆盖目的地名称")
    p_in.add_argument("--dry-run", action="store_true", help="仅预览解析统计不写盘（默认行为）")
    p_in.add_argument("--apply", action="store_true", help="确认写入 intake_draft.json")
    p_in.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_cc = sub.add_parser("city-cards", help="v4.5/v5.0 个人城市情报卡归档（默认预览）与查询（library/city_cards/，超 90 天自动标需复核）")
    cc_mode = p_cc.add_mutually_exclusive_group(required=True)
    cc_mode.add_argument("--query", default=None, metavar="CITY", help="按城市名/slug 查询已归档情报卡")
    cc_mode.add_argument("--archive", type=Path, default=None, metavar="TRIP", help="从指定 trip.json 幂等归档城市情报卡（默认预览，加 --apply 落盘）")
    p_cc.add_argument("--category", default=None, help="可选分类过滤：stay / meal / poi")
    p_cc.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）评估 90 天新鲜度与 valid_until")
    p_cc.add_argument("--stale-days", type=int, default=90, help="过期复核阈值天数（默认 90）")
    p_cc.add_argument("--visited-date", default="", help="归档时记录实际到访日期（YYYY-MM-DD）")
    p_cc.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_cc.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_cc.add_argument("--apply", action="store_true", help="确认写入 library/city_cards/")
    p_cc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ac = sub.add_parser("archive", help="v4.5/v5.0 个人旅行档案馆（默认预览；仅允许写工作区根 preferences.md）")
    p_ac.add_argument("trip", type=Path)
    p_ac.add_argument("--cards", action="store_true", help="归档城市情报卡至 library/city_cards/")
    p_ac.add_argument("--recap", action="store_true", help="生成旅后复盘并幂等归档航段/实付/足迹/recap.md 与城市卡")
    p_ac.add_argument("--checkins", default=None, help="可选：手机端导出的打卡记录 JSON（行程目录内）")
    p_ac.add_argument("--visited-date", default="", help="可选：标记实际到访日期（YYYY-MM-DD）")
    p_ac.add_argument("--propose-prefs", action="store_true", help="只读生成 preferences.md 候选更新与基线 SHA-256（绝不写盘）")
    p_ac.add_argument("--apply-prefs", default=None, metavar="IDS", help="应用选中的提案 ID（如 P-<sha12>；必须配合 --expected-prefs-sha 与 --apply）")
    p_ac.add_argument("--expected-prefs-sha", default="", metavar="SHA", help="与 --apply-prefs 配套的 preferences.md 基线 SHA-256（不匹配返回退出码 6）")
    p_ac.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_ac.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_ac.add_argument("--apply", action="store_true", help="确认写入 library/、recap.md 或工作区根 preferences.md")
    p_ac.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v5.0 everyday shortcuts (thin wrappers over existing services) ----
    p_late = sub.add_parser("late", help="v5.0 快捷动作「我晚了」：薄封装 advise-route --scenario late（只读）")
    p_late.add_argument("trip", type=Path)
    p_late.add_argument("--delay-min", type=int, default=45, help="延误分钟数（默认 45）")
    p_late.add_argument("--day", default=None, help="目标日程（默认自动匹配今日，未命中则第 1 天）")
    p_late.add_argument("--from-stop", default=None, help="当前所在或起始评估站点 stop_id")
    p_late.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 50%–71% token）")
    p_late.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fd = sub.add_parser("flight-delay", help="v5.0 快捷动作「这班机晚了」：薄封装 flight-status + recheck（默认预览，加 --apply 写快照）")
    p_fd.add_argument("trip", type=Path)
    p_fd.add_argument("flight", help="航班 flight_id 或航班号（同号跨日可写 MU523@YYYY-MM-DD）")
    p_fd.add_argument("--eta", default=None, help="新的预计到达时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fd.add_argument("--estimated-dep", default=None, help="可选：新的预计起飞时刻")
    p_fd.add_argument("--delay-min", type=int, default=None, help="可选：直接指定延误分钟数（0=恢复准点）")
    p_fd.add_argument("--terminal", default=None, help="变更后的航站楼")
    p_fd.add_argument("--gate", default=None, help="变更后的登机口")
    p_fd.add_argument("--status", default=None, help="航班状态（如 delayed / on_time）")
    p_fd.add_argument("--source", default="manual", help="快照来源（默认 manual）")
    p_fd.add_argument("--offline", action="store_true", help="连锁重算时不联网拉取天气")
    p_fd.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_fd.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-1")
    p_fd.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON")
    p_fd.add_argument("--dry-run", action="store_true", help="仅预览晚点连锁，不写快照（默认行为）")
    p_fd.add_argument("--apply", action="store_true", help="确认写入 .review/flight-status.json")
    p_fd.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_hm = sub.add_parser("home", help="v5.0 快捷动作「我回来了」：消费手机导出的旅途回家包 JSON（默认预览，加 --apply 幂等入库）")
    p_hm.add_argument("trip", type=Path)
    p_hm.add_argument("pack", help="手机离线手册导出的 trip-pack/v1 JSON（行程目录或 private/ 内）")
    p_hm.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_hm.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON")
    p_hm.add_argument("--dry-run", action="store_true", help="仅预览账本/打卡/归档变更，不写盘（默认行为）")
    p_hm.add_argument("--apply", action="store_true", help="确认按 .trip.lock -> .archive.lock 事务幂等入库")
    p_hm.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    handlers = {
        "doctor": cmd_doctor,
        "validate": cmd_validate,
        "prepare-basemaps": cmd_prepare_basemaps,
        "draft": cmd_draft,
        "final": cmd_final,
        "verify": cmd_verify,
        "export-extras": cmd_export_extras,
        "cache-prune": cmd_cache_prune,
        "migrate-ids": cmd_migrate_ids,
        "offers": cmd_offers,
        "import-booking": cmd_import_booking,
        "watch": cmd_watch,
        "recheck": cmd_recheck,
        "sync-calendar": cmd_sync_calendar,
        "merge-ledger": cmd_merge_ledger,
        "ledger": cmd_ledger,
        "advise-route": cmd_advise_route,
        "flight-status": cmd_flight_status,
        "intake": cmd_intake,
        "city-cards": cmd_city_cards,
        "archive": cmd_archive,
        "late": cmd_late,
        "flight-delay": cmd_flight_delay,
        "home": cmd_home,
    }
    _PRIVATE_COMMANDS = {"import-booking", "merge-ledger", "ledger", "archive", "city-cards", "home"}
    try:
        code = handlers[args.cmd](args)
        sys.exit(code)
    except BoundaryError as exc:
        if args.cmd in _PRIVATE_COMMANDS:
            msg = str(exc)
            if re.search(r"[A-Za-z]:[/\\]|/|\\", msg):
                msg = "私密区路径越界：行程文件与私密输入/输出必须严格位于当前行程目录内（拒绝越界、跨行程或符号链接逃逸）。"
            print(f"错误：{msg}", file=sys.stderr)
        else:
            print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        msg = str(exc)
        if args.cmd in _PRIVATE_COMMANDS and re.search(r"[A-Za-z]:[/\\]", msg):
            msg = "私密命令执行失败：请检查当前行程目录与 private/ 内输入文件是否有效。"
        print(f"错误：{msg}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
