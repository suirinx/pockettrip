"""Unified Project-Scoped Travel Workflow CLI for PocketTrip (local-first solo travel workflow).

Subcommands:
  doctor            Verify Python/uv deps, Playwright-core, Chrome/Edge, offline fonts/Leaflet, and workspace root
  init              Scaffold a ready-to-validate trips/<slug>/trip.json (minimal or standard; dry-run first)
  status            Read-only workflow state inspector (validate -> draft -> final -> verify -> next_action)
  inspect           Low-token read-only trip slicer for AI agents (--summary / --day / --stop / --pending)
  serve             Strictly read-only single-file HTTP server for transferring finalized HTML to phone Safari/Chrome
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
    RAW_PROJECT_ROOT,
    TRIPS_ROOT,
    assert_exact_file_target,
    assert_no_link_ancestors,
    assert_private_input,
    assert_private_output,
    assert_safe_cleanup_target,
    assert_safe_output_subdir,
    assert_trip_dir_output,
    assert_trip_file,
    is_within,
    real_path,
    resolve_library_root,
    safe_copy_file,
)
from io_primitives import atomic_write_bytes, atomic_write_text, file_write_lock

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
    "privacy",
    "hash_routing",
    "source_digest",
)
_RENDER_CACHE_PNG_RE = re.compile(r"^(?:xhs|exec)-[a-z0-9_-]+\.png$", re.IGNORECASE)
_REQUIRED_VIEWPORT_WIDTHS = (360, 390, 412, 1440)
_PUBLIC_PROSE_FIELDS = frozenset({
    "title", "subtitle", "summary", "action", "action_by", "note", "notes", "recommendation", "pace_note",
    "clerk_note", "detail", "text", "plan", "replace", "when", "description", "source",
    "name", "local", "store", "specialty", "hours", "address", "location", "access", "check_in",
    "check_out", "tips", "tax_free_tip", "carry_tip", "tax_free_note", "visa_rule", "embassy_contact",
    "payment_ratio", "sim_esim_note", "power_plug_voltage", "reason", "optional", "optional_note",
    "deadline", "landmark", "rejoin", "task", "item", "topic", "fallback", "highlight",
    "baggage_summary", "refundable_rule", "status", "scope", "requirement", "estimate", "amount",
    "range", "price", "nights", "due", "checked", "dep_terminal", "arr_terminal", "label", "category",
    "city", "destination", "area", "neighborhood", "theme", "region", "overnight", "tab_label",
    "buy_at", "tag", "carrier", "stay_area",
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
            # Mutate the deep-copied container in place so dict subclasses like _NormalizedStop
            # preserve custom attributes such as `_explicit_stop_id`.
            for k, v in list(obj.items()):
                if k not in ("basemap", "overview_basemap", "_palette"):
                    obj[k] = _walk(v, k)
            return obj
        if isinstance(obj, list):
            for i, x in enumerate(obj):
                obj[i] = _walk(x, key)
            return obj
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


def _output_layout(trip: dict[str, Any] | None = None, cli_layout: str | None = None) -> dict[str, str]:
    """Resolve output directory and filename conventions ('zh' default or 'portable' ASCII)."""
    raw = str(cli_layout or (trip.get("output_layout") if isinstance(trip, dict) else "") or "").strip().lower()
    if raw == "portable":
        return {
            "mode": "portable",
            "draft_dir": "draft",
            "proposal_pdf": "proposal.pdf",
            "proposal_html": "proposal.html",
            "overview_png": "overview-map.png",
            "interactive_map_html": "interactive-map.html",
            "final_dir": "final",
            "handbook_html": "handbook.html",
            "posters_dir": "posters",
            "exec_dir": "exec-cards",
            "bookings_pdf": "reservations-checklist.pdf",
            "shopping_png": "shopping-guide.png",
            "map_suffix": "_map.png",
            "full_suffix": "_full.png",
            "extras_dir": "exports",
        }
    return {
        "mode": "zh",
        "draft_dir": "初稿",
        "proposal_pdf": "方案.pdf",
        "proposal_html": "方案预览.html",
        "overview_png": "总路线图.png",
        "interactive_map_html": "路线互动图.html",
        "final_dir": "定稿",
        "handbook_html": "行程总规划.html",
        "posters_dir": "插画路线图",
        "exec_dir": "详细执行图",
        "bookings_pdf": "提前预约与购买清单.pdf",
        "shopping_png": "值得购物清单.png",
        "map_suffix": "_纯地图.png",
        "full_suffix": "_完整长图.png",
        "extras_dir": "扩展导出",
    }


def _resolve_handbook_html_path(
    trip_dir: Path,
    *,
    explicit_html: Path | None = None,
    trip_path: Path | None = None,
    allow_cache: bool = False,
) -> Path:
    """Resolve the finalized handbook HTML path (explicit --html > build manifest > trip layout > fallback)."""
    if explicit_html is not None:
        return assert_trip_dir_output(explicit_html, trip_dir, allow_cache=allow_cache)
    manifest_p = trip_dir / ".review" / "build-manifest-full.json"
    if manifest_p.is_file() and not _is_symlink_or_junction(manifest_p):
        try:
            mdata = json.loads(manifest_p.read_text(encoding="utf-8-sig"))
            h_entry = (mdata.get("files") or {}).get("handbook_html") if isinstance(mdata, dict) else None
            rel = str(h_entry.get("path") or "").strip() if isinstance(h_entry, dict) else ""
            if rel:
                cand = trip_dir / rel
                return assert_trip_dir_output(cand, trip_dir, allow_cache=allow_cache)
        except Exception:
            pass
    layout_pref = ""
    if trip_path is not None and trip_path.is_file():
        try:
            raw_t = json.loads(trip_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw_t, dict):
                layout_pref = str(raw_t.get("output_layout") or "").strip().lower()
        except Exception:
            layout_pref = ""
    preferred = trip_dir / ("final" if layout_pref == "portable" else "定稿") / ("handbook.html" if layout_pref == "portable" else "行程总规划.html")
    fallback = trip_dir / ("定稿" if layout_pref == "portable" else "final") / ("行程总规划.html" if layout_pref == "portable" else "handbook.html")
    chosen = preferred if preferred.is_file() or not fallback.is_file() else fallback
    return assert_trip_dir_output(chosen, trip_dir, allow_cache=allow_cache)


_CARD_WIDTH, _CARD_HEIGHT, _CARD_SCALE = 1080, 1920, 1


def rasterize(
    jobs: list[tuple[str, Path, int, int, str]],
    scratch: Path,
    *,
    allowed_root: Path | None = None,
    locale: str = "zh-CN",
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
            "locale": locale,
        }
        if kind == "card":
            task["scale"] = _CARD_SCALE
        if allowed_root is not None:
            task["allowedRoot"] = str(allowed_root)
        tasks.append(task)
    manifest = scratch / "jobs.json"
    manifest.write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    env.setdefault("POCKETTRIP_HOME", str(PROJECT_ROOT))
    subprocess.run([node, str(EXPORT_CJS), str(manifest)], check=True, env=env)


def cmd_doctor(args: argparse.Namespace) -> int:
    mods = {m: bool(importlib.util.find_spec(m)) for m in ("PIL", "mapbox_vector_tile", "tzdata", "openpyxl")}
    node = shutil.which("node")
    smoke = bool(getattr(args, "smoke", False))
    pw_info: dict[str, Any] = {"ok": False, "error": "node missing"}
    if node:
        flag = "--smoke" if smoke else "--check"
        doc_env = dict(os.environ)
        doc_env.setdefault("POCKETTRIP_HOME", str(PROJECT_ROOT))
        proc = subprocess.run([node, str(EXPORT_CJS), flag], capture_output=True, text=True, encoding="utf-8", errors="replace", env=doc_env)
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
    planner_ok = all(mods.values()) and all(offline_assets.values())
    renderer_ok = bool(pw_info.get("ok"))
    report = {
        "ok": planner_ok and renderer_ok,
        "planner_ok": planner_ok,
        "renderer_ok": renderer_ok,
        "smoke_tested": smoke,
        "project_root": str(PROJECT_ROOT),
        "trips_root": str(TRIPS_ROOT),
        "python": sys.version.split()[0],
        "python_modules": mods,
        "offline_assets": offline_assets,
        "node": node,
        "playwright_browser": pw_info,
    }
    if not renderer_ok:
        report["renderer_setup_hint"] = (
            "Run `uv run --frozen pockettrip setup-renderer --apply` (installs playwright-core into user-level cache), "
            "or run pure-Python `draft --html-only` + `final --confirmed --html-only` without Node/Chromium."
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def _trusted_user_renderer_dir() -> Path:
    if sys.platform == "win32":
        raw_base = (os.environ.get("LOCALAPPDATA") or "").strip()
        base = os.path.abspath(raw_base) if raw_base else str(Path.home() / "AppData" / "Local")
        return Path(base) / "pockettrip" / "renderer"
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    base_dir = Path(os.path.abspath(xdg)) if xdg else (Path.home() / ".cache")
    return base_dir / "pockettrip" / "renderer"


def _npm_install_cmd(node_exe: str | None, npm_exe: str | None, target_dir: Path) -> tuple[list[str], str]:
    """Build npm install argv safely; avoid cmd.exe .CMD caret-stripping on Windows when npm-cli.js is adjacent."""
    pkg = "playwright-core@^1.52.0"
    base_args = ["install", "--prefix", str(target_dir), "--no-audit", "--no-fund"]
    if sys.platform == "win32" and node_exe:
        node_dir = Path(node_exe).resolve().parent
        for cand in (
            node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js",
            Path(npm_exe).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js" if npm_exe else None,
        ):
            if cand is not None and cand.is_file():
                return [node_exe, str(cand), *base_args, pkg], pkg
    return [npm_exe or "npm", *base_args, pkg], pkg


def _npm_command_line(cmd: list[str]) -> list[str] | str:
    # Wrap Windows .cmd/.bat shims via cmd.exe /d /s /c "..." and explicitly quote every
    # argument (except short ASCII flags) so BOTH spaced paths AND cmd.exe metacharacters
    # like '^' in spaceless paths (e.g. C:\Users\Ab^Cd\Crib) survive intact.
    if sys.platform == "win32" and cmd[0].lower().endswith((".cmd", ".bat")):
        parts: list[str] = []
        for idx, arg in enumerate(cmd):
            s = str(arg)
            if idx == 0 or not re.fullmatch(r"[A-Za-z0-9._/-]+", s):
                escaped = s.replace('"', '\\"')
                parts.append(f'"{escaped}"')
            else:
                parts.append(s)
        inner = " ".join(parts)
        return f'cmd.exe /d /s /c "{inner}"'
    return cmd


def cmd_setup_renderer(args: argparse.Namespace) -> int:
    """Install playwright-core into a trusted user-level cache dir (dry-run by default; --apply executes npm)."""
    apply = _exclusive_mode(args)
    target_dir = _trusted_user_renderer_dir()
    npm_exe = shutil.which("npm")
    node_exe = shutil.which("node")
    cmd, pkg_spec = _npm_install_cmd(node_exe, npm_exe, target_dir)
    command = _npm_command_line(cmd)
    out: dict[str, Any] = {
        "stage": "setup-renderer",
        "mode": "apply" if apply else "dry-run",
        "target_dir": str(target_dir),
        "node": node_exe,
        "npm": npm_exe,
        "package": pkg_spec,
        "command": command if isinstance(command, str) else " ".join(cmd),
        "already_installed": (target_dir / "node_modules" / "playwright-core" / "package.json").is_file(),
    }
    if not apply:
        out["hint"] = "预览模式未执行安装；确认后追加 --apply 将 playwright-core 安装到用户级受信任缓存目录（不改动系统目录或工作区）。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if not npm_exe or not node_exe:
        out["ok"] = False
        out["error"] = "未检测到 Node.js / npm，请先安装 Node.js 20+（或直接使用纯 Python 模式 draft --html-only + final --confirmed --html-only）。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1
    target_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out["ok"] = proc.returncode == 0
    out["returncode"] = proc.returncode
    if proc.returncode != 0:
        out["stderr"] = (proc.stderr or proc.stdout).strip()[:800]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if proc.returncode == 0 else 1


def cmd_validate(args: argparse.Namespace) -> int:
    from schema_model import load_trip_with_context
    from validator import validate_trip

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    rep = validate_trip(
        trip,
        trip_dir=resolved.parent,
        strict_schema=bool(getattr(args, "strict_schema", False)),
    )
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
    from gate import other_draft_uses_map, plan_digest, record_draft_receipt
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
    layout = _output_layout(trip, getattr(args, "layout", None))
    html_only = bool(getattr(args, "html_only", False))
    out_dir = assert_safe_output_subdir(args.out or (trip_dir / layout["draft_dir"]), trip_dir, allow_cache=args.allow_cache, create=True)

    map_path = assert_exact_file_target(out_dir / layout["interactive_map_html"], out_dir, layout["interactive_map_html"], allow_cache=args.allow_cache)

    # Optional volatile quotes snapshot (separate flight + hostel/budget-stay comparisons; never part of plan_digest)
    quotes_data = quotes_mod.load_quotes(trip_dir)
    has_quotes = bool(quotes_data.get("flights") or quotes_data.get("hotels"))

    pub_trip = _sanitize_public_trip_view(trip)
    from stop_policy import is_en_lang

    render_locale = "en-US" if is_en_lang(pub_trip) else "zh-CN"
    proposal_markup = render_proposal(pub_trip, ctx, quotes=quotes_data if has_quotes else None)
    map_markup = render_interactive_map(pub_trip, ctx)

    def _select_and_publish_map_locked() -> Path:
        chosen_map = map_path
        if (
            chosen_map.is_file()
            and other_draft_uses_map(trip_dir, trip, chosen_map, html_only=html_only)
            and chosen_map.read_bytes() != map_markup.encode("utf-8")
        ):
            mode = "html-only" if html_only else "full"
            map_name = f"{chosen_map.stem}.{mode}.html"
            chosen_map = assert_exact_file_target(out_dir / map_name, out_dir, map_name, allow_cache=args.allow_cache)
        atomic_write_text(chosen_map, map_markup)
        return chosen_map

    if html_only:
        prop_html_path = assert_exact_file_target(out_dir / layout["proposal_html"], out_dir, layout["proposal_html"], allow_cache=args.allow_cache)
        with file_write_lock(trip_dir / ".trip.lock"):
            atomic_write_text(prop_html_path, proposal_markup)
            final_map_path = _select_and_publish_map_locked()
            if not args.no_markdown:
                md_path = assert_exact_file_target(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
                atomic_write_text(md_path, render_itinerary_markdown(trip))
            receipt = record_draft_receipt(
                trip_dir,
                trip,
                {"proposal_html": prop_html_path, "interactive_map_html": final_map_path},
                draft_mode="html-only",
            )
        print(json.dumps({
            "stage": "draft",
            "draft_mode": "html-only",
            "layout": layout["mode"],
            "plan_digest": plan_digest(trip),
            "out_dir": str(out_dir),
            "files": {
                "proposal_html": str(prop_html_path),
                "interactive_map_html": str(final_map_path),
                "receipt": str(receipt),
            },
            "warnings": len(rep.warnings),
            "quotes": {
                "flights": len(quotes_data.get("flights") or []),
                "hotels": len(quotes_data.get("hotels") or []),
            },
        }, ensure_ascii=False, indent=2))
        return 0

    pdf_path = assert_exact_file_target(out_dir / layout["proposal_pdf"], out_dir, layout["proposal_pdf"], allow_cache=args.allow_cache)
    png_path = assert_exact_file_target(out_dir / layout["overview_png"], out_dir, layout["overview_png"], allow_cache=args.allow_cache)
    with tempfile.TemporaryDirectory(prefix=".travel-draft-", dir=trip_dir) as tmp:
        scratch = Path(tmp)
        staged_pdf = scratch / layout["proposal_pdf"]
        staged_png = scratch / layout["overview_png"]
        jobs = [
            (proposal_markup, staged_pdf, 960, 1360, "pdf"),
            (render_overview_poster(pub_trip, ctx), staged_png, 1520, 1180, "map"),
        ]
        rasterize(jobs, scratch, allowed_root=trip_dir, locale=render_locale)

        # Publish ALL draft artifacts + receipt atomically inside the same trip lock so two
        # concurrent same-mode drafts can never interleave proposal PDF/PNG and interactive map.
        with file_write_lock(trip_dir / ".trip.lock"):
            atomic_write_bytes(pdf_path, staged_pdf.read_bytes())
            atomic_write_bytes(png_path, staged_png.read_bytes())
            map_path = _select_and_publish_map_locked()
            # Sync unidirectional human-readable itinerary.md (never touches notes.md or private/)
            if not args.no_markdown:
                md_path = assert_exact_file_target(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
                atomic_write_text(md_path, render_itinerary_markdown(trip))
            receipt = record_draft_receipt(
                trip_dir,
                trip,
                {"proposal_pdf": pdf_path, "overview_png": png_path, "interactive_map_html": map_path},
                draft_mode="full",
            )
    print(json.dumps({
        "stage": "draft",
        "layout": layout["mode"],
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



def _is_symlink_or_junction(path: Path) -> bool:
    try:
        from io_primitives import _is_link_or_junction as _io_is_link

        return bool(_io_is_link(path))
    except Exception:
        return path.is_symlink()


def _read_prev_manifest_dir_entries(
    trip_dir: Path,
    target_dir: Path,
    *,
    manifest_path: Path,
    key_prefixes: tuple[str, ...],
    suffix: str = ".png",
) -> dict[str, tuple[str, str]]:
    """Return `{basename: (rel_path, sha256)}` for files under target_dir explicitly owned by the previous Build Manifest
    (including unchanged `prior_owned_files` carried across `--html-only` rebuilds)."""
    owned: dict[str, tuple[str, str]] = {}
    if not manifest_path.is_file() or _is_symlink_or_junction(manifest_path):
        return owned
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return owned
    if not isinstance(data, dict):
        return owned
    try:
        real_target_dir = real_path(target_dir)
    except Exception:
        return owned
    sfx = str(suffix or "").lower()
    for section_name in ("prior_owned_files", "files"):
        section = data.get(section_name)
        if not isinstance(section, dict):
            continue
        for key, entry in section.items():
            if not any(str(key) == pref or str(key).startswith(f"{pref}[") for pref in key_prefixes):
                continue
            if not isinstance(entry, dict):
                continue
            rel = str(entry.get("path") or "").strip().replace("\\", "/")
            sha = str(entry.get("sha256") or "").strip().lower()
            if not rel or not sha or (sfx and not rel.lower().endswith(sfx)):
                continue
            cand = trip_dir / rel
            if Path(os.path.normcase(str(real_path(cand.parent)))) == Path(os.path.normcase(str(real_target_dir))):
                owned[cand.name] = (rel, sha)
    return owned


_CARRIED_ROLE_SUFFIX_EXACT: dict[str, str] = {
    "handbook_html": ".html",
    "handbook_pdf": ".pdf",
    "bookings_pdf": ".pdf",
    "shopping_poster": ".png",
}
_CARRIED_ROLE_LIST_RE = re.compile(r"^(?:xhs_map_posters|xhs_full_posters|exec_cards)\[\d+\]$")
_DISALLOWED_CARRIED_ROOTS = frozenset({"private", ".review", ".git", ".render-cache", "初稿", "draft"})
_DEFAULT_ALLOWED_CARRIED_ROOTS = frozenset({"定稿", "final"})


def _expected_carried_suffix(role_key: str) -> str | None:
    if role_key in _CARRIED_ROLE_SUFFIX_EXACT:
        return _CARRIED_ROLE_SUFFIX_EXACT[role_key]
    if _CARRIED_ROLE_LIST_RE.fullmatch(role_key):
        return ".png"
    return None


def _collect_carried_prior_owned(
    trip_dir: Path,
    prev_manifest_path: Path,
    current_rel_paths: set[str],
    *,
    allowed_parent_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Carry forward still-existing, hash-unchanged prior owned artifacts across `--html-only` rebuilds."""
    from pathlib import PurePosixPath
    from gate import file_sha256

    carried: dict[str, dict[str, Any]] = {}
    if not prev_manifest_path.is_file() or _is_symlink_or_junction(prev_manifest_path):
        return carried
    try:
        data = json.loads(prev_manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return carried
    if not isinstance(data, dict):
        return carried
    real_trip = real_path(trip_dir)
    real_allowed_parent: Path | None = None
    allowed_rel_prefix = ""
    if allowed_parent_dir is not None:
        real_allowed_parent = real_path(allowed_parent_dir)
        if not is_within(real_allowed_parent, real_trip):
            return carried
        allowed_rel_prefix = os.path.relpath(real_allowed_parent, real_trip).replace("\\", "/").strip("/")

    for section_name in ("prior_owned_files", "files"):
        section = data.get(section_name)
        if not isinstance(section, dict):
            continue
        for key, entry in section.items():
            if not isinstance(entry, dict):
                continue
            role_key = str(key or "").strip()
            expected_suffix = _expected_carried_suffix(role_key)
            if not expected_suffix:
                continue
            rel = str(entry.get("path") or "").strip().replace("\\", "/")
            sha = str(entry.get("sha256") or "").strip().lower()
            if not rel or not sha or rel in current_rel_paths:
                continue
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                continue
            # Lexical validation BEFORE any filesystem access: reject traversal, absolute paths, drives, private/
            if "\x00" in rel or rel.startswith("/") or rel.endswith("/"):
                continue
            posix = PurePosixPath(rel)
            parts = posix.parts
            if posix.is_absolute() or len(parts) < 2 or any(seg in ("", ".", "..") or ":" in seg for seg in parts):
                continue
            if parts[0].lower() in _DISALLOWED_CARRIED_ROOTS:
                continue
            if allowed_rel_prefix:
                if not rel.startswith(allowed_rel_prefix + "/"):
                    continue
            elif parts[0] not in _DEFAULT_ALLOWED_CARRIED_ROOTS:
                continue
            if posix.suffix.lower() != expected_suffix:
                continue

            cand = trip_dir.joinpath(*parts)
            try:
                assert_no_link_ancestors(cand, stop_at=trip_dir)
            except BoundaryError:
                continue
            if _is_symlink_or_junction(cand):
                continue
            try:
                rcand = real_path(cand)
            except Exception:
                continue
            if not is_within(rcand, real_trip):
                continue
            if real_allowed_parent is not None and not is_within(rcand, real_allowed_parent):
                continue
            try:
                actual_rel = os.path.relpath(rcand, real_trip).replace("\\", "/")
            except Exception:
                continue
            if actual_rel != rel:
                continue
            if not cand.is_file():
                continue
            if file_sha256(cand).lower() != sha:
                continue
            carried[role_key] = {
                "path": rel,
                "sha256": sha,
                "bytes": cand.stat().st_size,
            }
    return carried


def _read_prev_manifest_dir_names(
    trip_dir: Path,
    target_dir: Path,
    *,
    manifest_path: Path,
    key_prefixes: tuple[str, ...],
    suffix: str = ".png",
) -> set[str]:
    """Compatibility wrapper returning basenames from `_read_prev_manifest_dir_entries`."""
    return set(
        _read_prev_manifest_dir_entries(
            trip_dir,
            target_dir,
            manifest_path=manifest_path,
            key_prefixes=key_prefixes,
            suffix=suffix,
        ).keys()
    )


def _read_prev_manifest_xhs_entries(trip_dir: Path, xhs_dir: Path, *, manifest_path: Path) -> dict[str, tuple[str, str]]:
    """Return `{basename: (rel_path, sha256)}` for PNG posters under xhs_dir owned by the previous Build Manifest."""
    return _read_prev_manifest_dir_entries(
        trip_dir,
        xhs_dir,
        manifest_path=manifest_path,
        key_prefixes=("shopping_poster", "xhs_map_posters", "xhs_full_posters"),
        suffix=".png",
    )


def _unlink_manifest_owned(
    target_path: Path,
    parent_dir: Path,
    *,
    trip_dir: Path,
    expected_rel: str,
    expected_sha: str,
    suffix: str,
    allow_cache: bool,
) -> bool:
    """Delete a previous build artifact ONLY when path, exact relative location, and SHA-256 match unchanged ownership."""
    from gate import file_sha256

    if not expected_rel or not expected_sha:
        return False
    if _is_symlink_or_junction(target_path) or not target_path.is_file():
        return False
    try:
        actual_rel = os.path.relpath(real_path(target_path), real_path(trip_dir)).replace("\\", "/")
    except Exception:
        return False
    if actual_rel != expected_rel:
        return False
    if file_sha256(target_path).lower() != expected_sha.lower():
        return False
    safe_target = assert_safe_cleanup_target(target_path, parent_dir, allow_cache=allow_cache, suffix=suffix)
    safe_target.unlink(missing_ok=True)
    return True


def _record_cache_build_history(
    cache_dir: Path,
    active_names: list[str],
    *,
    plan_digest_val: str,
    allow_cache: bool,
) -> None:
    from cli_cache import record_cache_build_history

    record_cache_build_history(cache_dir, active_names, plan_digest_val=plan_digest_val, allow_cache=allow_cache)


def prune_render_cache(
    trip_dir: str | Path,
    *,
    keep_builds: int = 2,
    dry_run: bool = True,
    allow_cache: bool = False,
) -> dict[str, Any]:
    from cli_cache import prune_render_cache as _impl

    return _impl(trip_dir, keep_builds=keep_builds, dry_run=dry_run, allow_cache=allow_cache)


def prune_orphan_basemaps(
    trip_dir: Path,
    *,
    dry_run: bool = True,
    allow_cache: bool = False,
    trip_path: Path | None = None,
) -> dict[str, Any]:
    from cli_cache import prune_orphan_basemaps as _impl

    return _impl(trip_dir, dry_run=dry_run, allow_cache=allow_cache, trip_path=trip_path)


def cmd_cache_prune(args: argparse.Namespace) -> int:
    apply = _exclusive_mode(args)
    trip_path = Path(args.trip)
    if getattr(args, "prune_basemaps", False) and _is_symlink_or_junction(trip_path.parent):
        trip_path = real_path(trip_path.parent) / trip_path.name
    resolved = assert_trip_file(trip_path, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    res = prune_render_cache(
        trip_dir,
        keep_builds=args.keep_builds,
        dry_run=not apply,
        allow_cache=args.allow_cache,
    )
    out: dict[str, Any] = {"stage": "cache-prune", "trip": trip_dir.name}
    out.update(res)
    if getattr(args, "prune_basemaps", False):
        out["basemaps"] = prune_orphan_basemaps(trip_dir, dry_run=not apply, allow_cache=args.allow_cache, trip_path=resolved)
    if not apply:
        out["hint"] = "预览模式未删除任何缓存文件；确认后追加 --apply 清理过期 .render-cache PNG（加 --prune-basemaps 同步回收无主底图）。"
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


def cmd_final(args: argparse.Namespace) -> int:
    from gate import (
        DEFAULT_REQUIRED_ROLES,
        HTML_ONLY_DRAFT_ROLES,
        build_manifest_path,
        check_draft_receipt,
        freeze_source_digest,
        plan_digest,
        record_build_manifest,
        record_confirmation,
        render_params_from,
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
    html_only = bool(getattr(args, "html_only", False))
    if html_only and (args.with_bookings_pdf or args.with_exec_cards):
        print("错误：--html-only 纯 Python 模式不调用浏览器，不能与 --with-bookings-pdf 或 --with-exec-cards 同时使用。", file=sys.stderr)
        return 2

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
    ok, reason, draft_receipt = check_draft_receipt(
        trip_dir, trip, html_only=html_only, selected_option=args.option or "", allow_upgrade=True
    )
    from_html_draft = (draft_receipt or {}).get("draft_mode") == "html-only"
    matched_roles = HTML_ONLY_DRAFT_ROLES if from_html_draft else DEFAULT_REQUIRED_ROLES
    if not ok:
        print(f"门禁阻断：{reason}", file=sys.stderr)
        return 4

    layout = _output_layout(trip, getattr(args, "layout", None))
    raw_out_dir = Path(args.out) if args.out else (trip_dir / layout["final_dir"])

    # P0/P1 write-boundary guard BEFORE creating out_dir: reject any ancestor/descendant overlap with V1 draft dirs!
    assert_no_link_ancestors(raw_out_dir, stop_at=trip_dir)
    real_out_cand = real_path(raw_out_dir)
    protected_draft_roots: list[Path] = [
        real_path(trip_dir / "初稿"),
        real_path(trip_dir / "draft"),
    ]
    draft_role_paths: set[str] = set()
    for role_meta in ((draft_receipt or {}).get("roles") or {}).values():
        if isinstance(role_meta, dict) and role_meta.get("path"):
            rp = real_path(trip_dir / str(role_meta["path"]))
            draft_role_paths.add(os.path.normcase(str(rp)))
            protected_draft_roots.append(real_path(rp.parent))
    for pd_root in protected_draft_roots:
        if is_within(real_out_cand, pd_root) or is_within(pd_root, real_out_cand):
            print("拦截：定稿输出目录不能指向、嵌套于或包含初稿目录（否则会破坏 V1 审阅收据文件），请更换 --out。", file=sys.stderr)
            return 2

    out_dir = assert_safe_output_subdir(raw_out_dir, trip_dir, allow_cache=args.allow_cache, create=True)

    record_confirmation(
        trip_dir,
        trip,
        decision_note=args.decision or "",
        selected_option=args.option or "",
        required_roles=matched_roles,
    )
    # Never let a leftover draft revision badge leak into Final outputs
    rev_str = str(trip.get("revision") or "")
    if "初稿" in rev_str:
        trip["revision"] = rev_str.replace("审阅初稿", "Final 定稿").replace("初稿", "定稿")

    prev_manifest_path = build_manifest_path(trip_dir, "full")
    prev_manifest_bookings_pdfs = _read_prev_manifest_dir_entries(
        trip_dir,
        out_dir,
        manifest_path=prev_manifest_path,
        key_prefixes=("bookings_pdf",),
        suffix=".pdf",
    )
    prev_manifest_legacy_htmls = _read_prev_manifest_dir_entries(
        trip_dir,
        out_dir,
        manifest_path=prev_manifest_path,
        key_prefixes=("atlas_guide", "legacy_html", "interactive_map_html"),
        suffix=".html",
    )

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
    shopping_png_path: Path | None = None
    shopping_rel = ""
    bookings_pdf_path = out_dir / layout["bookings_pdf"]
    generated_bookings_pdf = False
    cache_dir: Path | None = None

    if not html_only:
        xhs_dir = assert_safe_output_subdir(out_dir / layout["posters_dir"], trip_dir, allow_cache=args.allow_cache, create=True)
        exec_dir = out_dir / layout["exec_dir"]
        cache_dir = assert_safe_output_subdir(trip_dir / ".render-cache", trip_dir, allow_cache=args.allow_cache, create=True)
        prev_manifest_xhs_entries = _read_prev_manifest_xhs_entries(
            trip_dir,
            xhs_dir,
            manifest_path=prev_manifest_path,
        )
        prev_manifest_exec_entries: dict[str, tuple[str, str]] = {}
        if args.with_exec_cards:
            exec_dir = assert_safe_output_subdir(exec_dir, trip_dir, allow_cache=args.allow_cache, create=True)
            prev_manifest_exec_entries = _read_prev_manifest_dir_entries(
                trip_dir,
                exec_dir,
                manifest_path=prev_manifest_path,
                key_prefixes=("exec_cards",),
                suffix=".png",
            )
        elif exec_dir.exists() or exec_dir.is_symlink():
            # P0: delete ONLY manifest-registered exec PNGs whose exact relative path AND SHA-256 still match!
            safe_exec = assert_safe_output_subdir(exec_dir, trip_dir, allow_cache=args.allow_cache, create=False)
            prev_manifest_exec_entries = _read_prev_manifest_dir_entries(
                trip_dir,
                safe_exec,
                manifest_path=prev_manifest_path,
                key_prefixes=("exec_cards",),
                suffix=".png",
            )
            for old_name, (old_rel, old_sha) in sorted(prev_manifest_exec_entries.items()):
                _unlink_manifest_owned(
                    safe_exec / old_name,
                    safe_exec,
                    trip_dir=trip_dir,
                    expected_rel=old_rel,
                    expected_sha=old_sha,
                    suffix=".png",
                    allow_cache=args.allow_cache,
                )
            try:
                if not any(safe_exec.iterdir()):
                    safe_exec.rmdir()
            except OSError:
                pass

        from stop_policy import is_en_lang

        render_locale = "en-US" if is_en_lang(pub_trip) else "zh-CN"
        for d_idx, day in enumerate(pub_trip.get("days") or [], 1):
            day_tag = safe_name(str(day.get("date") or f"D{d_idx}"))
            city_tag = safe_name(str(day.get("city") or f"Day{d_idx}"))

            map_markups = render_xhs_posters_for_day(pub_trip, day, d_idx, ctx, map_only=True)
            full_markups = render_xhs_posters_for_day(pub_trip, day, d_idx, ctx, map_only=False)
            for p_idx, (map_mk, full_mk) in enumerate(zip(map_markups, full_markups), 1):
                base_stem = (
                    f"d{d_idx:02d}_p{p_idx:02d}"
                    if layout["mode"] == "portable"
                    else f"{d_idx:02d}_{day_tag}_{city_tag}_{p_idx:02d}"
                )

                map_hash = hashlib.sha256(f"1280x1240\n{map_mk}".encode("utf-8")).hexdigest()[:24]
                map_fname = f"{base_stem}{layout['map_suffix']}"
                map_target = assert_exact_file_target(xhs_dir / map_fname, xhs_dir, map_fname, allow_cache=args.allow_cache)
                map_cached = cache_dir / f"xhs-map-{map_hash}.png"
                active_cache_names.append(map_cached.name)
                map_png_map[(d_idx, p_idx)] = map_target
                xhs_map_rel_map.setdefault(d_idx, []).append(f"{layout['posters_dir']}/{map_fname}")
                expected_xhs_names.add(map_fname)
                if map_cached.is_file() and not _is_symlink_or_junction(map_cached) and not args.no_cache:
                    safe_copy_file(map_cached, map_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
                else:
                    jobs.append((map_mk, map_target, 1280, 1240, "poster"))
                    cache_copies.append((map_target, map_cached))

                full_hash = hashlib.sha256(f"1280x1600\n{full_mk}".encode("utf-8")).hexdigest()[:24]
                full_fname = f"{base_stem}{layout['full_suffix']}"
                full_target = assert_exact_file_target(xhs_dir / full_fname, xhs_dir, full_fname, allow_cache=args.allow_cache)
                full_cached = cache_dir / f"xhs-full-{full_hash}.png"
                active_cache_names.append(full_cached.name)
                png_map[(d_idx, p_idx)] = full_target
                xhs_rel_map.setdefault(d_idx, []).append(f"{layout['posters_dir']}/{full_fname}")
                expected_xhs_names.add(full_fname)
                if full_cached.is_file() and not _is_symlink_or_junction(full_cached) and not args.no_cache:
                    safe_copy_file(full_cached, full_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
                else:
                    jobs.append((full_mk, full_target, 1280, 1600, "poster"))
                    cache_copies.append((full_target, full_cached))

            if args.with_exec_cards:
                from exec_cards import render_execution_cards_for_day  # lazy: optional 1080x1920 cards only

                exec_markups = render_execution_cards_for_day(pub_trip, day, d_idx, ctx)
                for e_idx, markup in enumerate(exec_markups, 1):
                    fname = (
                        f"d{d_idx:02d}_e{e_idx:02d}.png"
                        if layout["mode"] == "portable"
                        else f"{d_idx:02d}_{day_tag}_{city_tag}_{e_idx:02d}.png"
                    )
                    target = assert_exact_file_target(exec_dir / fname, exec_dir, fname, allow_cache=args.allow_cache)
                    card_input = f"{_CARD_WIDTH}x{_CARD_HEIGHT}@{_CARD_SCALE}\n{render_locale}\n{markup}"
                    card_hash = hashlib.sha256(card_input.encode("utf-8")).hexdigest()[:24]
                    cached = cache_dir / f"exec-{card_hash}.png"
                    active_cache_names.append(cached.name)
                    exec_png_map[(d_idx, e_idx)] = target
                    expected_exec_names.add(fname)
                    exec_rel_map.setdefault(d_idx, []).append(f"{layout['exec_dir']}/{fname}")
                    if cached.is_file() and not _is_symlink_or_junction(cached) and not args.no_cache:
                        safe_copy_file(cached, target, parent_dir=exec_dir, allow_cache=args.allow_cache)
                    else:
                        jobs.append((markup, target, _CARD_WIDTH, _CARD_HEIGHT, "card"))
                        cache_copies.append((target, cached))

        shopping_mk = render_shopping_poster(pub_trip, ctx)
        if shopping_mk:
            shop_fname = layout["shopping_png"]
            shopping_png_path = assert_exact_file_target(xhs_dir / shop_fname, xhs_dir, shop_fname, allow_cache=args.allow_cache)
            shopping_rel = f"{layout['posters_dir']}/{shop_fname}"
            expected_xhs_names.add(shop_fname)
            shop_hash = hashlib.sha256(f"1280x1600\n{shopping_mk}".encode("utf-8")).hexdigest()[:24]
            shop_cached = cache_dir / f"xhs-shop-{shop_hash}.png"
            active_cache_names.append(shop_cached.name)
            if shop_cached.is_file() and not _is_symlink_or_junction(shop_cached) and not args.no_cache:
                safe_copy_file(shop_cached, shopping_png_path, parent_dir=xhs_dir, allow_cache=args.allow_cache)
            else:
                jobs.append((shopping_mk, shopping_png_path, 1280, 1600, "poster"))
                cache_copies.append((shopping_png_path, shop_cached))

        if args.with_bookings_pdf and pub_trip.get("bookings"):
            bookings_pdf_path = assert_exact_file_target(bookings_pdf_path, out_dir, layout["bookings_pdf"], allow_cache=args.allow_cache)
            jobs.append((render_bookings_pdf(pub_trip), bookings_pdf_path, 960, 1360, "pdf"))
            generated_bookings_pdf = True
        else:
            for prev_pdf_name, (prev_rel, prev_sha) in sorted(prev_manifest_bookings_pdfs.items()):
                _unlink_manifest_owned(
                    out_dir / prev_pdf_name,
                    out_dir,
                    trip_dir=trip_dir,
                    expected_rel=prev_rel,
                    expected_sha=prev_sha,
                    suffix=".pdf",
                    allow_cache=args.allow_cache,
                )

        if jobs:
            with tempfile.TemporaryDirectory(prefix=".travel-final-", dir=trip_dir) as tmp:
                rasterize(jobs, Path(tmp), allowed_root=trip_dir, locale=render_locale)
            for src, dst in cache_copies:
                if src.is_file():
                    safe_copy_file(src, dst, parent_dir=cache_dir, allow_cache=args.allow_cache)

        # P0-G2: Remove ONLY stale PNGs explicitly registered in the previous build manifest with matching SHA-256!
        xhs_dir = assert_safe_output_subdir(out_dir / layout["posters_dir"], trip_dir, allow_cache=args.allow_cache, create=False)
        for old_name in sorted(set(prev_manifest_xhs_entries) - expected_xhs_names):
            old_rel, old_sha = prev_manifest_xhs_entries[old_name]
            _unlink_manifest_owned(
                xhs_dir / old_name,
                xhs_dir,
                trip_dir=trip_dir,
                expected_rel=old_rel,
                expected_sha=old_sha,
                suffix=".png",
                allow_cache=args.allow_cache,
            )
        if args.with_exec_cards and prev_manifest_exec_entries:
            safe_exec_post = assert_safe_output_subdir(out_dir / layout["exec_dir"], trip_dir, allow_cache=args.allow_cache, create=False)
            for old_name in sorted(set(prev_manifest_exec_entries) - expected_exec_names):
                old_rel, old_sha = prev_manifest_exec_entries[old_name]
                _unlink_manifest_owned(
                    safe_exec_post / old_name,
                    safe_exec_post,
                    trip_dir=trip_dir,
                    expected_rel=old_rel,
                    expected_sha=old_sha,
                    suffix=".png",
                    allow_cache=args.allow_cache,
                )

    # Plan A Lean Final: 1 single All-in-One offline interactive HTML (+ optional daily 1280px PNG posters in full mode)
    handbook_path = assert_exact_file_target(out_dir / layout["handbook_html"], out_dir, layout["handbook_html"], allow_cache=args.allow_cache)
    embed_posters = str(getattr(args, "embed_posters", "both") or "both").strip().lower()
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
            embed_posters=embed_posters,
        ),
    )

    # P0: Remove legacy standalone HTML shells ONLY when registered in the previous manifest with matching SHA-256
    # (never delete untracked or user-modified HTML files solely by name!)
    for legacy_name in (LEGACY_ATLAS_GUIDE_FILE, "每日图册.html", "路线互动图.html"):
        if legacy_name not in prev_manifest_legacy_htmls:
            continue
        legacy_file = out_dir / legacy_name
        if os.path.normcase(str(real_path(legacy_file))) in draft_role_paths:
            continue
        leg_rel, leg_sha = prev_manifest_legacy_htmls[legacy_name]
        _unlink_manifest_owned(
            legacy_file,
            out_dir,
            trip_dir=trip_dir,
            expected_rel=leg_rel,
            expected_sha=leg_sha,
            suffix=".html",
            allow_cache=args.allow_cache,
        )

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
    if generated_bookings_pdf and bookings_pdf_path.is_file():
        files_out["bookings_pdf"] = str(bookings_pdf_path)
    if args.with_exec_cards:
        files_out["exec_cards"] = sum(len(v) for v in exec_rel_map.values())
    if getattr(args, "with_kml", False):
        from extras_export import export_kml

        extras_dir = assert_safe_output_subdir(trip_dir / layout["extras_dir"], trip_dir, allow_cache=args.allow_cache, create=True)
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
    if generated_bookings_pdf and bookings_pdf_path.is_file():
        manifest_files["bookings_pdf"] = bookings_pdf_path
    if args.with_exec_cards and exec_png_map:
        manifest_files["exec_cards"] = [exec_png_map[k] for k in sorted(exec_png_map)]
    rparams = render_params_from(trip, source_trip={"art_tier": src_art, "revision": src_rev})
    rparams["render_mode"] = "html-only" if html_only else "full"
    rparams["draft_mode"] = "html-only" if from_html_draft else "full"
    rparams["layout"] = layout["mode"]
    rparams["embed_posters"] = embed_posters
    carried_owned: dict[str, dict[str, Any]] | None = None
    if html_only:
        cur_html_rel = os.path.relpath(real_path(handbook_path), real_path(trip_dir)).replace("\\", "/")
        carried_owned = _collect_carried_prior_owned(
            trip_dir,
            prev_manifest_path,
            {cur_html_rel},
            allowed_parent_dir=out_dir,
        )
    digest_val = plan_digest(trip)
    manifest_path = record_build_manifest(
        trip_dir,
        trip,
        variant="full",
        files=manifest_files,
        source=frozen_source,
        render_params=rparams,
        prior_owned_files=carried_owned,
    )
    files_out["build_manifest"] = str(manifest_path)

    if cache_dir is not None:
        _record_cache_build_history(cache_dir, active_cache_names, plan_digest_val=digest_val, allow_cache=args.allow_cache)
    prune_info: dict[str, Any] | None = None
    if getattr(args, "prune_cache", False):
        prune_info = prune_render_cache(trip_dir, keep_builds=2, dry_run=False, allow_cache=args.allow_cache)

    result_obj: dict[str, Any] = {
        "stage": "final",
        "render_mode": "html-only" if html_only else "full",
        "layout": layout["mode"],
        "plan_digest": digest_val,
        "out_dir": str(out_dir),
        "rendered_new_pngs": len(jobs),
        "files": files_out,
    }
    if from_html_draft and not html_only:
        result_obj["upgraded_from_html_only_draft"] = True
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
    handbook_path = _resolve_handbook_html_path(
        trip_dir,
        explicit_html=args.html,
        trip_path=resolved,
        allow_cache=args.allow_cache,
    )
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

    pre_ok, pre_reason, pre_det = verify_build_manifest_match(manifest_path, handbook_path, source_path=resolved)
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
        # Preserve intact historical v3 OR v2 verify receipts when an un-upgraded legacy trip hits v4 pre-check
        # (including when --html points to a wrong file: validate against the manifest's own bound handbook!).
        preserve_legacy_ver: int | None = None
        v_rec_path = None
        if not pre_ok and not src_pre_errs and manifest_path.is_file():
            try:
                from boundary import is_within
                from gate import (
                    LEGACY_DIGEST_VERSION,
                    V3_DIGEST_VERSION,
                    check_v2_upgrade,
                    verify_persisted_verify_receipt,
                    verify_receipt_path,
                )
                from schema_model import normalize_trip

                m_raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                m_ver_raw = m_raw.get("digest_version") if isinstance(m_raw, dict) else None
                cand_ver = (
                    V3_DIGEST_VERSION
                    if m_ver_raw == V3_DIGEST_VERSION
                    else LEGACY_DIGEST_VERSION
                    if m_ver_raw in (None, LEGACY_DIGEST_VERSION)
                    else None
                )
                if isinstance(m_raw, dict) and cand_ver is not None:
                    files_map = m_raw.get("files") if isinstance(m_raw.get("files"), dict) else {}
                    hb_entry = files_map.get("handbook_html") if isinstance(files_map.get("handbook_html"), dict) else {}
                    bound_rel = str(hb_entry.get("path") or "").strip()
                    bound_html = (trip_dir / bound_rel).resolve() if bound_rel else handbook_path
                    if is_within(bound_html, trip_dir) and bound_html.is_file():
                        leg_raw = json.loads(resolved.read_text(encoding="utf-8-sig"))
                        leg_trip = normalize_trip(leg_raw) if isinstance(leg_raw, dict) else {}
                        leg_ok, _, _ = verify_build_manifest_match(
                            manifest_path,
                            bound_html,
                            trip=leg_trip,
                            source_path=resolved,
                            expected_digest_version=cand_ver,
                        )
                        v_rec_path = verify_receipt_path(trip_dir, "full")
                        if leg_ok and v_rec_path.is_file():
                            vr_ok, _, _ = verify_persisted_verify_receipt(
                                trip_dir,
                                leg_trip,
                                manifest_path,
                                bound_html,
                                v_rec_path,
                                expected_variant="full",
                                expected_digest_version=cand_ver,
                            )
                            if vr_ok:
                                preserve_legacy_ver = cand_ver
                        if preserve_legacy_ver is None and cand_ver == LEGACY_DIGEST_VERSION and v_rec_path.is_file():
                            up_trip = leg_trip
                            if any(
                                isinstance(d, dict) and isinstance(d.get("basemap"), str) and d.get("basemap").strip()
                                for d in (leg_trip.get("days") or [])
                            ):
                                try:
                                    from schema_model import load_trip_with_context

                                    up_trip, _, _ = load_trip_with_context(resolved, allow_cache=args.allow_cache)
                                except Exception:
                                    up_trip = leg_trip
                            ok_v2, _, _ = check_v2_upgrade(trip_dir, up_trip)
                            if not ok_v2 and up_trip is not leg_trip:
                                ok_v2, _, _ = check_v2_upgrade(trip_dir, leg_trip)
                            if ok_v2:
                                preserve_legacy_ver = LEGACY_DIGEST_VERSION
            except (OSError, ValueError, KeyError):
                preserve_legacy_ver = None

        if preserve_legacy_ver is not None and v_rec_path is not None:
            ver_label = f"v{preserve_legacy_ver}"
            fail_code = "HISTORICAL_V3_UPGRADE_REQUIRED" if preserve_legacy_ver == V3_DIGEST_VERSION else "HISTORICAL_V2_UPGRADE_REQUIRED"
            print(
                f"提示：检测到完好的历史 {ver_label} 定稿与验收回执（已保护原回执未覆盖）；如需升级为 v4 重新验收，请先运行 final --confirmed。",
                file=sys.stderr,
            )
            print(json.dumps({
                "ok": False,
                "stage": "verify",
                "historical_v3_preserved": preserve_legacy_ver == V3_DIGEST_VERSION,
                "historical_legacy_preserved": True,
                "historical_digest_version": preserve_legacy_ver,
                "build_manifest": manifest_info,
                "verify_receipt": v_rec_path.relative_to(trip_dir).as_posix(),
                "failures": [fail_code],
                "hint": f"原 {ver_label} 验收回执已保留未覆盖；执行 final --confirmed 升级至 v4 后再运行 verify。",
            }, ensure_ascii=False, indent=2))
            return 5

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
    verify_env = dict(os.environ)
    verify_env.setdefault("POCKETTRIP_HOME", str(PROJECT_ROOT))
    proc = subprocess.run([node, str(VERIFY_CJS), str(handbook_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", env=verify_env)
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    summary = _parse_verify_stdout(proc.stdout)
    struct_errs = _validate_verify_report_structure(summary)
    ok = proc.returncode == 0 and bool(summary and summary.get("ok")) and not struct_errs

    # 3) Post-check: Build Manifest, audited HTML, AND on-disk trip.json source must all remain unchanged
    post_ok, post_reason, post_det = verify_build_manifest_match(manifest_path, handbook_path, source_path=resolved)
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
    optional_na_codes = set(getattr(gate_mod, "OPTIONAL_NA_VERIFY_CHECK_CODES", ("meal_single_select", "done_auto_group")))
    receipt_summary = receipt_data.get("summary") if isinstance(receipt_data.get("summary"), dict) else {}
    receipt_checks = receipt_summary.get("check_codes") if isinstance(receipt_summary.get("check_codes"), dict) else {}
    for code in required_codes:
        val = receipt_checks.get(code)
        if val == "PASS" or (code in optional_na_codes and val == "NA"):
            continue
        receipt_ok = False
        tag = f"MISSING_CHECK:{code}" if val is None else f"CHECK_FAILED:{code}"
        if tag not in fails:
            fails.append(tag)
    for code, val in receipt_checks.items():
        if val == "FAIL":
            receipt_ok = False
            tag = f"CHECK_FAILED:{code}"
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
    layout = _output_layout(trip, getattr(args, "layout", None))
    out_dir = assert_safe_output_subdir(args.out or (trip_dir / layout["extras_dir"]), trip_dir, allow_cache=args.allow_cache, create=True)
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
        include_spend_summary = bool(getattr(args, "include_spend_summary", False))
        public_ledger_summary = None
        if include_spend_summary or args.private_ledger_detail:
            import ledger as ledger_mod

            if include_spend_summary and ledger_mod.ledger_path(trip_dir).is_file():
                public_ledger_summary = ledger_mod.summarize_ledger(
                    ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache),
                    trip=trip,
                )
                ledger_info = {
                    "events_count": public_ledger_summary.get("events_count", 0),
                    "net_display": public_ledger_summary.get("net_display", ""),
                    "included_in_public_xlsx": True,
                }
        # Fail-closed default: public XLSX NEVER pulls private/ledger.json unless --include-spend-summary is explicitly passed
        xlsx_name = f"{slug}-budget-checklist.xlsx"
        xlsx_target = assert_exact_file_target(out_dir / xlsx_name, out_dir, xlsx_name, allow_cache=args.allow_cache)
        produced["xlsx"] = str(
            export_xlsx(pub_trip, xlsx_target, ledger_summary=public_ledger_summary, include_detail_sheet=False)
        )
        if args.private_ledger_detail:
            import ledger as ledger_mod

            priv_target = assert_private_output(trip_dir / "private" / f"{slug}-ledger-detail.xlsx", trip_dir, allow_cache=args.allow_cache)
            priv_target.parent.mkdir(parents=True, exist_ok=True)
            detail_summary = public_ledger_summary or ledger_mod.summarize_ledger(
                ledger_mod.load_ledger(trip_dir, allow_cache=args.allow_cache),
                trip=trip,
            )
            export_xlsx(trip, priv_target, ledger_summary=detail_summary, include_detail_sheet=True)
            produced["private_xlsx"] = _rel_to_trip(priv_target, trip_dir)
    out: dict[str, Any] = {"stage": "export-extras", "layout": layout["mode"], "files": produced}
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
        cal_layout = _output_layout(trip, getattr(args, "layout", None))
        fallback_dir = assert_safe_output_subdir(trip_dir / cal_layout["extras_dir"], trip_dir, allow_cache=args.allow_cache, create=True)
        fb_name = f"{safe_name(trip_dir.name)}-calendar-sync.ics"
        fallback_target = assert_exact_file_target(fallback_dir / fb_name, fallback_dir, fb_name, allow_cache=args.allow_cache)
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


# ---------------------------------------------------------------------------
# v5.1 ergonomics: init, status, inspect, serve (all lazy-imported, boundary-guarded)
# ---------------------------------------------------------------------------

_INVALID_SLUG_RE = re.compile(r'\.\.|[/\\\x00-\x1f\x7f-\x9f<>:"|?*]')
_DEVICE_SLUG_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *(?:\.|$)", re.IGNORECASE)
_SENSITIVE_TRIP_SLUGS = frozenset({"private", "tickets", "passports"})


_PS_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")
_PS_SMART_QUOTES = "\u2018\u2019\u201a\u201b\u201c\u201d\u201e"


def _quote_cli_arg(arg: str, *, shell: str | None = None) -> str:
    """Safely quote CLI path arguments using literal shell quoting (no `$VAR`, backtick, or smart-quote hazards)."""
    import shlex

    s = str(arg or "")
    target = (shell or ("powershell" if os.name == "nt" else "posix")).strip().lower()
    if not s:
        return "''"
    if any(ch.isspace() or ch in '&|<>^()$`"\';~#%{}[]' + _PS_SMART_QUOTES for ch in s):
        if target in ("powershell", "pwsh", "ps"):
            escaped = s
            for q in _PS_SINGLE_QUOTES:
                escaped = escaped.replace(q, q + q)
            return "'" + escaped + "'"
        return shlex.quote(s)
    return s


def _build_scaffold_trip(
    *,
    slug: str,
    template: str,
    lang: str,
    layout: str,
    title: str,
    destination: str,
    region: str,
    days_count: int,
) -> dict[str, Any]:
    import uuid

    is_en = lang == "en"
    today = datetime.now(timezone.utc).date().isoformat()
    default_dest = ("Shanghai" if is_en else "上海") if region == "mainland" else ("Kyoto" if is_en else "京都")
    dest = destination.strip() or default_dest
    trip_title = title.strip() or (f"{dest} {days_count}-Day Pocket Trip" if is_en else f"{dest} {days_count}日极简自由行")
    trip_id = f"trp_{uuid.uuid4().hex[:12]}"
    currency = "USD" if is_en else "CNY"
    zone = "Asia/Shanghai" if region == "mainland" else "Asia/Tokyo"

    days: list[dict[str, Any]] = []
    for i in range(1, days_count + 1):
        # Reuse the original month of placeholder locations so long trips stay in the same city.
        offset = (i - 1) % 30
        lat_base = (35.0116 if region != "mainland" else 31.2304) + offset * 0.008
        lon_base = (135.7681 if region != "mainland" else 121.4737) + offset * 0.006
        stops: list[dict[str, Any]] = [
            {
                "stop_id": f"d{i}-s01",
                "name": f"{dest} Morning Walk" if is_en else f"{dest} 早间核心步行点",
                "local": f"{dest} Central Station" if is_en else f"{dest} 中心站",
                "start": "09:00",
                "end": "11:00",
                "lat": round(lat_base, 5),
                "lon": round(lon_base, 5),
                "subtitle": "Starter anchor stop — replace with your actual place and coordinates" if is_en else "示例起始锚点 — 请替换为实际景点与坐标",
                "action": "Verify opening hours before departing." if is_en else "出发前核实当日开放时间与入口。",
            },
            {
                "stop_id": f"d{i}-s02",
                "name": f"{dest} Afternoon Highlight" if is_en else f"{dest} 午后推荐片区",
                "local": f"{dest} Historic District" if is_en else f"{dest} 老城区步行街",
                "start": "13:30",
                "end": "16:30",
                "lat": round(lat_base + 0.0045, 5),
                "lon": round(lon_base + 0.0052, 5),
                "subtitle": "Walkable afternoon neighborhood" if is_en else "步行串联的午后片区",
                "action": "Keep pace flexible; swap to indoor option if raining." if is_en else "节奏可弹性放缓，遇雨切换室内备选。",
                "leg": {
                    "mode": "Walk" if is_en else "步行",
                    "duration": "15 min" if is_en else "约 15 分钟",
                    "duration_min": [12, 18],
                },
            },
        ]
        if template == "standard":
            stops.append({
                "stop_id": f"d{i}-s03",
                "name": f"{dest} Sunset Viewpoint" if is_en else f"{dest} 傍晚观景点（可选）",
                "local": f"{dest} Observatory" if is_en else f"{dest} 展望台",
                "start": "17:30",
                "end": "19:00",
                "lat": round(lat_base + 0.0075, 5),
                "lon": round(lon_base + 0.0091, 5),
                "optional": True,
                "reason": "Skip directly to dinner if tired or overcast" if is_en else "体力不足或阴雨时可直接跳过回城吃晚饭",
                "subtitle": "Optional golden-hour add-on" if is_en else "可选日落加餐站",
                "leg": {
                    "mode": "Transit" if is_en else "公共交通",
                    "duration": "15 min" if is_en else "约 15 分钟",
                    "duration_min": [12, 18],
                },
            })
        day_obj: dict[str, Any] = {
            "day_id": f"d{i}",
            "date": f"Day {i}",
            "city": dest,
            "zone": zone,
            "title": (f"Day {i} · {dest} Essentials" if is_en else f"第 {i} 天 · {dest} 精华线"),
            "summary": ("Compact single-area loop — replace coordinates and venues with your plan." if is_en else "单片区不走回头路骨架 — 请替换为真实站点与坐标。"),
            "stops": stops,
            "notes": [
                "Starter scaffold generated by pockettrip init — replace placeholder times and coordinates."
                if is_en
                else "由 pockettrip init 生成的起步骨架，请按实际规划替换占位时间与坐标。"
            ],
        }
        if template == "standard":
            day_obj["meals"] = [
                {
                    "meal": "Lunch" if is_en else "午餐",
                    "after_stop": f"d{i}-s01",
                    "picks": [
                        {
                            "name": f"{dest} Local Noodle Shop" if is_en else f"{dest} 在地口碑面馆",
                            "local": f"{dest} Noodle House" if is_en else f"{dest} 面馆",
                            "specialty": "Counter seating, solo-friendly" if is_en else "吧台单人友好、出餐快",
                            "price": "$12" if is_en else "¥60",
                        },
                        {
                            "name": f"{dest} Market Set Meal" if is_en else f"{dest} 市场定食屋",
                            "local": f"{dest} Market Kitchen" if is_en else f"{dest} 市场食堂",
                            "specialty": "Backup choice within 5 min walk" if is_en else "步行 5 分钟内备选",
                            "price": "$15" if is_en else "¥80",
                        },
                    ],
                }
            ]
        days.append(day_obj)

    doc: dict[str, Any] = {
        "schema_version": 3,
        "trip_id": trip_id,
        "lang": lang,
        "title": trip_title,
        "subtitle": (f"Scaffold for {slug}" if is_en else f"{slug} 行程起步骨架"),
        "destination": dest,
        "region": region,
        "revision": f"{today} · Draft V1" if is_en else f"{today} · 审阅初稿",
        "art_tier": "fast" if template == "minimal" else "curated",
        "budget": {
            "currency": currency,
            "range": (f"{120 * days_count}–{220 * days_count}" if is_en else f"{600 * days_count}–{1200 * days_count}"),
            "scope": "Solo backpacker (carry-on only)" if is_en else "单人背包客（无托运）",
            "items": [
                {"label": "Local transit & meals" if is_en else "市内交通与餐饮", "amount": f"{80 * days_count} {currency}" if is_en else f"¥{400 * days_count}"},
                {"label": "Buffer & tickets" if is_en else "门票与机动备用", "amount": f"{40 * days_count} {currency}" if is_en else f"¥{200 * days_count}"},
            ],
        },
        "tax_fx_rules": {"base_currency": currency},
        "days": days,
        "bookings": [],
        "assumptions": [
            {
                "scope": "Scaffold" if is_en else "骨架占位",
                "item": "Replace starter stops, opening hours, and coordinates with verified facts before final." if is_en else "定稿前请将占位站点、营业时间与坐标替换为核实后的真实信息。",
                "fallback": "Run validate after editing trip.json." if is_en else "编辑 trip.json 后执行 validate 复核。",
            }
        ],
        "sources": [
            {
                "topic": "Starter scaffold" if is_en else "初始模板",
                "source": "pockettrip init (placeholder — replace with official venue sources)" if is_en else "pockettrip init（占位模板 — 请替换为官方核实来源）",
                "checked": today,
            }
        ],
        "emergency": {
            "police": "110",
            "ambulance": "120" if region == "mainland" else "119",
            "embassy": "Local consular hotline / +86-10-12308",
        },
    }
    if layout == "portable":
        doc["output_layout"] = "portable"
    return doc


def cmd_init(args: argparse.Namespace) -> int:
    """Scaffold a new trips/<slug>/trip.json (dry-run by default; --apply writes atomically, never overwrites)."""
    from validator import validate_trip

    apply = _exclusive_mode(args)
    raw_slug = str(args.slug or "")
    slug = raw_slug.strip()
    is_win_device = (os.name == "nt") and bool(_DEVICE_SLUG_RE.match(slug))
    bad_parts = (not slug) or slug in (".", "..") or (len(Path(slug).parts) != 1)
    if (
        bad_parts
        or _INVALID_SLUG_RE.search(slug)
        or is_win_device
        or slug.lower() in _SENSITIVE_TRIP_SLUGS
    ):
        print(
            f"错误：非法行程目录名 {slug!r}（不能为空、使用 . / ..、包含路径分隔符或特殊字符、使用敏感保留目录名"
            + ("或 Windows 设备名" if os.name == "nt" else "")
            + "）。",
            file=sys.stderr,
        )
        return 2
    if getattr(args, "interactive", False) and sys.stdin.isatty():
        def _ask(prompt_txt: str, default: str) -> str:
            try:
                sys.stderr.write(f"{prompt_txt} [{default}]: ")
                sys.stderr.flush()
                line = sys.stdin.readline()
                if not line:
                    return default
                return line.strip() or default
            except EOFError:
                return default

        try:
            if not args.destination:
                args.destination = _ask("Destination / 目的地", slug.split("-")[-1].title())
            args.lang = _ask("UI language (zh/en)", args.lang).lower()
            if args.lang not in ("zh", "en"):
                args.lang = "zh"
            args.template = _ask("Template (minimal/standard)", args.template).lower()
            if args.template not in ("minimal", "standard"):
                args.template = "minimal"
            default_days = str(args.days or (1 if args.template == "minimal" else 3))
            d_raw = _ask("Trip days (at least 1)", default_days)
            if d_raw.isdecimal() and int(d_raw) >= 1:
                args.days = int(d_raw)
            else:
                print(f"提示：无效天数 {d_raw!r}，将使用默认值 {default_days}。", file=sys.stderr)
            if not args.layout:
                args.layout = _ask("Output layout (zh/portable)", "portable" if args.lang == "en" else "zh").lower()
                if args.layout not in ("zh", "portable"):
                    args.layout = "portable" if args.lang == "en" else "zh"
        except KeyboardInterrupt:
            print("\n已取消交互式初始化。", file=sys.stderr)
            return 130

    days_count = int((1 if args.template == "minimal" else 3) if args.days is None else args.days)
    if days_count < 1:
        print("错误：--days 必须至少为 1。", file=sys.stderr)
        return 2
    sub_root_name = ".travel-cache" if args.allow_cache else "trips"
    allowed_root = CACHE_ROOT if args.allow_cache else TRIPS_ROOT
    raw_base_root = RAW_PROJECT_ROOT / sub_root_name
    raw_trip_dir = raw_base_root / slug

    # P0 lexical boundary validation BEFORE any mkdir (reject linked workspace root, trips/ root, or target slug!)
    if _is_symlink_or_junction(RAW_PROJECT_ROOT):
        raise BoundaryError("安全拦截：工作区根目录不得为符号链接或目录联接。")
    if _is_symlink_or_junction(raw_base_root):
        raise BoundaryError(f"安全拦截：工作区 {sub_root_name}/ 目录不得为符号链接或目录联接。")
    if _is_symlink_or_junction(raw_trip_dir):
        raise BoundaryError(f"安全拦截：行程目录 {slug} 不得为符号链接或目录联接。")
    assert_no_link_ancestors(raw_trip_dir, stop_at=RAW_PROJECT_ROOT)
    if raw_base_root.exists() and not is_within(real_path(raw_base_root), allowed_root):
        raise BoundaryError(f"安全拦截：{sub_root_name}/ 解析路径越出工作区边界。")
    target_trip = raw_trip_dir / "trip.json"
    if target_trip.exists() or _is_symlink_or_junction(target_trip):
        print(f"拦截：目标行程 {slug}/trip.json 已存在，init 绝不覆盖已有 trip.json。", file=sys.stderr)
        return 2

    doc = _build_scaffold_trip(
        slug=slug,
        template=args.template,
        lang=args.lang,
        layout=args.layout or ("portable" if args.lang == "en" else "zh"),
        title=args.title or "",
        destination=args.destination or "",
        region=args.region,
        days_count=days_count,
    )
    rep = validate_trip(doc)
    out: dict[str, Any] = {
        "stage": "init",
        "mode": "apply" if apply else "dry-run",
        "slug": slug,
        "template": args.template,
        "lang": args.lang,
        "layout": doc.get("output_layout", "zh"),
        "days": days_count,
        "target": f"{'/.travel-cache/' if args.allow_cache else 'trips/'}{slug}/trip.json".lstrip("/"),
        "validation_ok": rep.ok,
        "validation_errors": len(rep.errors),
        "validation_warnings": len(rep.warnings),
    }
    if not apply:
        out["hint"] = "预览模式未写盘；确认参数后追加 --apply 创建 trips/<slug>/trip.json。"
        _print_json(out, brief=bool(getattr(args, "brief", False)))
        return 0

    raw_base_root.mkdir(parents=True, exist_ok=True)
    if _is_symlink_or_junction(raw_base_root) or real_path(raw_base_root) != real_path(allowed_root):
        raise BoundaryError(f"安全拦截：{sub_root_name}/ 路径校验失败。")
    if raw_trip_dir.parent != raw_base_root:
        raise BoundaryError(f"安全拦截：行程目录 {slug} 必须严格位于 {sub_root_name}/{slug}。")
    raw_trip_dir.mkdir(parents=True, exist_ok=True)
    assert_no_link_ancestors(raw_trip_dir, stop_at=RAW_PROJECT_ROOT)
    if _is_symlink_or_junction(raw_trip_dir) or real_path(raw_trip_dir).parent != real_path(raw_base_root):
        raise BoundaryError(f"安全拦截：行程目录 {slug} 必须严格位于 {sub_root_name}/{slug}。")
    safe_target = assert_exact_file_target(target_trip, raw_trip_dir, "trip.json", allow_cache=args.allow_cache)
    lock_p = assert_exact_file_target(raw_trip_dir / ".trip.lock", raw_trip_dir, ".trip.lock", allow_cache=args.allow_cache)
    with file_write_lock(lock_p):
        assert_no_link_ancestors(safe_target, stop_at=RAW_PROJECT_ROOT)
        if safe_target.exists():
            print(f"拦截：目标行程 {slug}/trip.json 已存在，拒绝覆盖。", file=sys.stderr)
            return 2
        atomic_write_text(safe_target, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    out["created"] = True
    out["next_command"] = f"validate {_quote_cli_arg(out['target'])}"
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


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
        plan_digest,
        verify_build_manifest_match,
        verify_persisted_verify_receipt,
        verify_receipt_path,
    )
    from schema_model import normalize_trip
    from validator import validate_trip

    # Status inspects metadata/manifests/receipts without expanding external render assets so
    # an intact historical v3 handbook remains `ready` even if optional basemap JSON was removed.
    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    raw_trip = json.loads(resolved.read_text(encoding="utf-8-sig"))
    trip = normalize_trip(raw_trip)
    trip_dir = resolved.parent
    rep = validate_trip(trip, trip_dir=trip_dir)
    dig = plan_digest(trip)

    m_path = build_manifest_path(trip_dir, "full")
    manifest_present = m_path.is_file() and not _is_symlink_or_junction(m_path)
    manifest_data: dict[str, Any] = {}
    handbook_path = _resolve_handbook_html_path(trip_dir, trip_path=resolved, allow_cache=args.allow_cache)
    handbook_exists = handbook_path.is_file()
    html_matched = False
    source_errors: list[str] = []
    manifest_plan_match = False
    digest_version = DIGEST_VERSION
    render_mode = ""
    draft_mode = ""
    if manifest_present:
        try:
            parsed_m = json.loads(m_path.read_text(encoding="utf-8-sig"))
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
        if handbook_exists:
            html_matched, _, _ = verify_build_manifest_match(
                m_path, handbook_path, trip=trip, expected_digest_version=digest_version
            )
        source_errors = check_source_against_manifest(resolved, m_path)
    source_changed = bool(manifest_present and source_errors)
    final_current = bool(manifest_present and handbook_exists and html_matched and not source_errors and manifest_plan_match)

    v_path = verify_receipt_path(trip_dir, "full")
    verify_present = v_path.is_file() and not _is_symlink_or_junction(v_path)
    verify_current = False
    verify_meta: dict[str, Any] = {"present": verify_present}
    if verify_present:
        v_ok, v_reason, vdata = verify_persisted_verify_receipt(
            trip_dir,
            trip,
            m_path,
            handbook_path,
            v_path,
            expected_variant="full",
            expected_digest_version=digest_version,
        )
        verify_current = bool(final_current and v_ok)
        if isinstance(vdata, dict):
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
        up_ok, _, up_ver = check_legacy_upgrade_eligibility(trip_dir, upgrade_trip)
        if not up_ok and upgrade_trip is not trip:
            up_ok, _, up_ver = check_legacy_upgrade_eligibility(trip_dir, trip)
        v3_up_ok = bool(up_ok and up_ver == V3_DIGEST_VERSION)
        v2_up_ok = bool(up_ok and up_ver != V3_DIGEST_VERSION)
    confirmed = bool(isinstance(draft_rec, dict) and isinstance(draft_rec.get("confirmation"), dict) and draft_rec["confirmation"].get("confirmed_at"))

    rel_trip = _rel_to_base(resolved, PROJECT_ROOT)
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


def _strip_heavy_blobs(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_heavy_blobs(v) for k, v in obj.items() if k not in ("basemap", "overview_basemap", "atlas_basemaps", "_palette")}
    if isinstance(obj, list):
        return [_strip_heavy_blobs(x) for x in obj]
    return obj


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


def _detect_lan_ip() -> str:
    from cli_serve import detect_lan_ip

    return detect_lan_ip()


def _detect_lan_ipv6() -> str:
    from cli_serve import detect_lan_ipv6

    return detect_lan_ipv6()


def cmd_serve(args: argparse.Namespace) -> int:
    """Strictly read-only single-file HTTP server for opening/saving ONLY the manifest-verified finalized HTML."""
    from cli_serve import run_serve

    return run_serve(args, detect_lan_ip_fn=_detect_lan_ip, detect_lan_ipv6_fn=_detect_lan_ipv6)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="travel_cli", description="Travel workspace workflow CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="环境自检（uv依赖/Playwright/浏览器/边界根）")
    p_doc.add_argument("--smoke", action="store_true", help="真正启动无头 Chromium 做一次端到端渲染冒烟测试")

    p_sr = sub.add_parser("setup-renderer", help="将 playwright-core 安装到用户级受信任缓存目录（Wheel 独立安装后启用 PDF/PNG/verify，默认预览）")
    p_sr.add_argument("--dry-run", action="store_true", help="仅预览安装目标路径与命令（默认行为）")
    p_sr.add_argument("--apply", action="store_true", help="执行 npm install 将 playwright-core 安装至用户级缓存目录")

    p_init = sub.add_parser("init", help="创建可立即校验的 trips/<slug>/trip.json 起步骨架（默认预览，加 --apply 落盘）")
    p_init.add_argument("slug", help="新行程目录名（如 2026-10-京都，支持 Unicode）")
    p_init.add_argument("--template", choices=["minimal", "standard"], default="minimal", help="minimal=1天2站极简骨架 / standard=含备选站与选餐骨架")
    p_init.add_argument("--interactive", action="store_true", help="交互式问答引导填写目的地、语言、天数与输出布局")
    p_init.add_argument("--lang", choices=["en", "zh"], default="zh", help="行程语言（en / zh）")
    p_init.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（zh=中文目录 / portable=ASCII 英文目录）")
    p_init.add_argument("--region", choices=["overseas", "mainland"], default="overseas", help="导航分流区域（overseas=Google/Apple / mainland=高德/Apple）")
    p_init.add_argument("--title", default="", help="行程标题")
    p_init.add_argument("--destination", default="", help="目的地名称")
    p_init.add_argument("--days", type=int, default=None, help="行程天数（默认 minimal=1 / standard=3）")
    p_init.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_init.add_argument("--apply", action="store_true", help="确认创建 trips/<slug>/trip.json（绝不覆盖已有文件）")
    p_init.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_init.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_st = sub.add_parser("status", help="只读检查行程工作流状态（validate / draft / final / verify 及下一步建议）")
    p_st.add_argument("trip", type=Path)
    p_st.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_st.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ins = sub.add_parser("inspect", help="低 token 只读切片查看行程（--summary / --day / --stop / --pending）")
    p_ins.add_argument("trip", type=Path)
    ins_grp = p_ins.add_mutually_exclusive_group()
    ins_grp.add_argument("--summary", action="store_true", help="查看行程与每日概览（默认）")
    ins_grp.add_argument("--day", default=None, help="按 day_id（d1）、序号（1）或日期（YYYY-MM-DD）切片查看单日")
    ins_grp.add_argument("--stop", default=None, help="按 stop_id 或站名切片查看单站详情与策略")
    ins_grp.add_argument("--pending", action="store_true", help="查看待确认预约、待确认住宿、待核假设与缺失坐标")
    p_ins.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_ins.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_srv = sub.add_parser("serve", help="严格只读单文件 HTTP 服务，仅传输定稿 HTML 便于手机 Safari/Chrome 保存离线手册")
    p_srv.add_argument("trip", type=Path)
    p_srv.add_argument("--html", type=Path, default=None, help="可选：显式指定定稿 HTML 路径")
    p_srv.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1；手机同 Wi-Fi 传输可设 0.0.0.0）")
    p_srv.add_argument("--port", type=int, default=0, help="监听端口（默认 0 自动分配可用端口）")
    p_srv.add_argument("--timeout", type=float, default=0, help="可选：自动停止秒数（0 表示持续运行至 Ctrl+C）")
    p_srv.add_argument("--once", action="store_true", help="服务一次完整 GET 下载后自动退出")
    p_srv.add_argument("--download", action="store_true", help="以 Content-Disposition: attachment 触发手机/浏览器直接下载保存 HTML 文件")
    srv_qr_grp = p_srv.add_mutually_exclusive_group()
    srv_qr_grp.add_argument("--qr", action="store_true", help="向 stderr 打印终端二维码（LAN 模式下交互终端默认自动开启）")
    srv_qr_grp.add_argument("--no-qr", action="store_true", help="禁用终端二维码打印")
    p_srv.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_val = sub.add_parser("validate", help="机械校验 trip.json（ERROR阻断 / WARN提示）")
    p_val.add_argument("trip", type=Path)
    p_val.add_argument("--json", action="store_true")
    p_val.add_argument("--strict-schema", action="store_true", help="额外按 templates/trip.schema.json（Draft 2020-12）执行严格 Schema 校验")
    p_val.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_bm = sub.add_parser("prepare-basemaps", help="下载并渲染 OpenFreeMap 静音编辑风街区底图")
    p_bm.add_argument("trip", type=Path)
    p_bm.add_argument("--strict", action="store_true", help="离线时直接报错而非降级")
    p_bm.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_dr = sub.add_parser("draft", help="生成 V1 初稿三件套（方案PDF + 总路线图PNG + 互动地图HTML）并写审阅收据")
    p_dr.add_argument("trip", type=Path)
    p_dr.add_argument("--out", type=Path)
    p_dr.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_dr.add_argument("--html-only", action="store_true", help="纯 Python 零浏览器初稿：输出 proposal.html + interactive-map.html 并写 html-only 确认收据（可直接配合 final --confirmed --html-only）")
    p_dr.add_argument("--no-markdown", action="store_true")
    p_dr.add_argument("--no-basemaps", action="store_true", help="跳过自动拉取 OpenFreeMap 街区底图")
    p_dr.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fn = sub.add_parser("final", help="验证确认门禁后生成 Final 全套离线杂志与小红书每日图")
    p_fn.add_argument("trip", type=Path)
    p_fn.add_argument("--confirmed", action="store_true", help="旅行者已审阅 V1 并明确确认")
    p_fn.add_argument("--decision", default="", help="记录确认摘要")
    p_fn.add_argument("--option", default="", help="记录选中的 V1 备选方案")
    p_fn.add_argument("--art-tier", choices=["fast", "curated", "deluxe"], default=None)
    p_fn.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_fn.add_argument("--html-only", action="store_true", help="纯 Python 快速定稿：仅输出单文件离线 HTML（内置 SVG 路线图，零 Node/Playwright/Chrome 依赖）")
    p_fn.add_argument("--embed-posters", choices=["both", "map-only", "svg-only"], default="both", help="单文件 HTML 内嵌手绘海报策略：both=默认同时内嵌纯地图+完整长图 / map-only=仅嵌纯地图，瘦身约 30%–45%，视海报数量而定 / svg-only=仅用轻量化SVG（独立PNG海报仍保留在目录）")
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
    p_vf.add_argument("--html", type=Path, help="可选：覆盖待验收 HTML 路径（默认按构建清单或 output_layout 自动定位）")
    p_vf.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ex = sub.add_parser("export-extras", help="按需导出 .ics 日历 / .kml 离线地图 / .xlsx 预算表")
    p_ex.add_argument("trip", type=Path)
    p_ex.add_argument("--formats", default="ics,kml,xlsx")
    p_ex.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_ex.add_argument("--out", type=Path)
    p_ex.add_argument("--include-spend-summary", action="store_true", help="显式将 private/ledger.json 聚合净支出汇总写入公开 XLSX（默认严格不引入私密账本数据）")
    p_ex.add_argument("--private-ledger-detail", action="store_true", help="可选：额外向当前行程 private/ 输出含个人实付明细页的私密 XLSX")
    p_ex.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_cp = sub.add_parser("cache-prune", help="v5.0.1 受控清理 .render-cache 过期 PNG（默认预览，保留当前清单与最近 N 版）")
    p_cp.add_argument("trip", type=Path)
    p_cp.add_argument("--keep-builds", type=int, default=2, help="保留最近构建版本数（默认 2，含当前构建清单）")
    p_cp.add_argument("--prune-basemaps", action="store_true", help="同步扫描并清理 assets/basemaps/ 中未被 trip.json 引用的历史孤儿底图")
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
    p_of.add_argument("--filter-currency", default=None, help="可选：将排序与最低总价评选筛选到单一币种（如 JPY / USD / CNY）")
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


def _ensure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _resolve_workspace_path_args(args: argparse.Namespace) -> None:
    """Anchor workspace-relative CLI path arguments to RAW_PROJECT_ROOT when POCKETTRIP_HOME / --workspace is active."""
    explicit_home = bool(os.environ.get("POCKETTRIP_HOME", "").strip())

    def _resolve_one(val: Any, *, require_existing: bool = False, trip_base: Path | None = None) -> Any:
        if val is None or isinstance(val, bool) or not isinstance(val, (Path, str)) or val == "":
            return val
        if isinstance(val, str) and val.lstrip().startswith(("{", "[")):
            return val
        is_path = isinstance(val, Path)
        p = val if is_path else Path(val)
        if p.is_absolute():
            return val
        ws_cand = RAW_PROJECT_ROOT / p
        if explicit_home:
            if not require_existing or ws_cand.exists():
                return ws_cand if is_path else str(ws_cand)
            if trip_base is not None:
                trip_cand = trip_base / p
                try:
                    if is_within(real_path(trip_cand), real_path(RAW_PROJECT_ROOT)) and trip_cand.exists():
                        return trip_cand if is_path else str(trip_cand)
                except Exception:
                    pass
            # Always anchor inside the explicit workspace (NEVER fall back to an unrelated process CWD!)
            return ws_cand if is_path else str(ws_cand)
        if not p.exists() and ws_cand.exists():
            return ws_cand if is_path else str(ws_cand)
        return val

    for attr in ("trip", "out", "html", "library_dir", "trip_dir", "archive"):
        if hasattr(args, attr):
            setattr(args, attr, _resolve_one(getattr(args, attr), require_existing=False))

    trip_base: Path | None = None
    for t_attr in ("trip_dir", "trip"):
        t_val = getattr(args, t_attr, None)
        if isinstance(t_val, (Path, str)) and str(t_val).strip():
            tp = Path(t_val)
            trip_base = tp.parent if tp.suffix.lower() == ".json" else tp
            break

    for attr in ("raw_file", "pack", "draft", "file", "gmail_payload", "checkins", "add_json", "fixture"):
        if hasattr(args, attr):
            setattr(args, attr, _resolve_one(getattr(args, attr), require_existing=True, trip_base=trip_base))


def main() -> None:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args()
    _resolve_workspace_path_args(args)
    handlers = {
        "doctor": cmd_doctor,
        "setup-renderer": cmd_setup_renderer,
        "init": cmd_init,
        "status": cmd_status,
        "inspect": cmd_inspect,
        "serve": cmd_serve,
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
