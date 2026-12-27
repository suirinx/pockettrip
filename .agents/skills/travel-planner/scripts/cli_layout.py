"""Shared CLI constants, layout/path helpers, public sanitization, and monkeypatch-safe hook resolution."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from boundary import (
    assert_private_input,
    assert_trip_dir_output,
)

EXPORT_CJS = Path(__file__).with_name("export.cjs")
VERIFY_CJS = Path(__file__).with_name("verify_handbook.cjs")
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
# Legacy standalone shells merged into 行程总规划.html long ago; final only deletes leftovers by name.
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
_CARD_WIDTH, _CARD_HEIGHT, _CARD_SCALE = 1080, 1920, 1
_PS_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")
_PS_SMART_QUOTES = "\u2018\u2019\u201a\u201b\u201c\u201d\u201e"


def _cli_attr(name: str, default: Any) -> Any:
    """Resolve an attribute through ``travel_cli.__dict__`` when present so test monkeypatches stay transparent."""
    cli_mod = sys.modules.get("travel_cli")
    if cli_mod is not None and name in cli_mod.__dict__:
        return cli_mod.__dict__[name]
    return default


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


def _is_symlink_or_junction(path: Path) -> bool:
    try:
        from io_primitives import _is_link_or_junction as _io_is_link

        return bool(_io_is_link(path))
    except Exception:
        return path.is_symlink()


def _resolve_handbook_html_path(
    trip_dir: Path,
    *,
    explicit_html: Path | None = None,
    trip_path: Path | None = None,
    allow_cache: bool = False,
) -> Path:
    """Resolve the finalized handbook HTML path (explicit --html > build manifest > trip layout > fallback)."""
    eff_assert_out = _cli_attr("assert_trip_dir_output", assert_trip_dir_output)
    eff_is_link = _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)
    if explicit_html is not None:
        return eff_assert_out(explicit_html, trip_dir, allow_cache=allow_cache)
    manifest_p = trip_dir / ".review" / "build-manifest-full.json"
    if manifest_p.is_file() and not eff_is_link(manifest_p):
        try:
            mdata = json.loads(manifest_p.read_text(encoding="utf-8-sig"))
            h_entry = (mdata.get("files") or {}).get("handbook_html") if isinstance(mdata, dict) else None
            rel = str(h_entry.get("path") or "").strip() if isinstance(h_entry, dict) else ""
            if rel:
                cand = trip_dir / rel
                return eff_assert_out(cand, trip_dir, allow_cache=allow_cache)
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
    return eff_assert_out(chosen, trip_dir, allow_cache=allow_cache)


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
        return _cli_attr("assert_private_input", assert_private_input)(real, trip_dir, allow_cache=allow_cache)
    src = _cli_attr("assert_trip_dir_output", assert_trip_dir_output)(real, trip_dir, allow_cache=allow_cache)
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


def _rel_to_trip(path_like: Any, trip_dir: Path) -> str:
    """Render a path trip-relative (never leak absolute local paths into CLI JSON)."""
    if not path_like:
        return ""
    p = Path(str(path_like))
    try:
        return Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(trip_dir))).as_posix()
    except ValueError:
        return p.name


def _rel_to_base(path_like: Any, base_dir: Path) -> str:
    """Render a path relative to ``base_dir`` (never leak absolute local paths into CLI JSON)."""
    if not path_like:
        return ""
    p = Path(str(path_like))
    try:
        return Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(base_dir))).as_posix()
    except ValueError:
        return p.name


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


def _detect_lan_ip() -> str:
    from cli_serve import detect_lan_ip

    return detect_lan_ip()


def _detect_lan_ipv6() -> str:
    from cli_serve import detect_lan_ipv6

    return detect_lan_ipv6()


def _strip_heavy_blobs(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_heavy_blobs(v) for k, v in obj.items() if k not in ("basemap", "overview_basemap", "atlas_basemaps", "_palette")}
    if isinstance(obj, list):
        return [_strip_heavy_blobs(x) for x in obj]
    return obj
