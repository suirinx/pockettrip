"""Validation, street basemap preparation, and V1 Draft review-pack builder."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

from boundary import assert_exact_file_target, assert_safe_output_subdir
from cli_layout import (
    _cli_attr,
    _output_layout,
    _sanitize_public_trip_view,
)
from cli_renderer import rasterize
from io_primitives import atomic_write_bytes, atomic_write_text, file_write_lock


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

    eff_out_sub = _cli_attr("assert_safe_output_subdir", assert_safe_output_subdir)
    eff_exact = _cli_attr("assert_exact_file_target", assert_exact_file_target)
    eff_lock = _cli_attr("file_write_lock", file_write_lock)
    eff_write_text = _cli_attr("atomic_write_text", atomic_write_text)
    eff_write_bytes = _cli_attr("atomic_write_bytes", atomic_write_bytes)

    trip_dir = resolved.parent
    layout = _output_layout(trip, getattr(args, "layout", None))
    html_only = bool(getattr(args, "html_only", False))
    out_dir = eff_out_sub(args.out or (trip_dir / layout["draft_dir"]), trip_dir, allow_cache=args.allow_cache, create=True)

    map_path = eff_exact(out_dir / layout["interactive_map_html"], out_dir, layout["interactive_map_html"], allow_cache=args.allow_cache)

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
            chosen_map = eff_exact(out_dir / map_name, out_dir, map_name, allow_cache=args.allow_cache)
        eff_write_text(chosen_map, map_markup)
        return chosen_map

    if html_only:
        prop_html_path = eff_exact(out_dir / layout["proposal_html"], out_dir, layout["proposal_html"], allow_cache=args.allow_cache)
        with eff_lock(trip_dir / ".trip.lock"):
            eff_write_text(prop_html_path, proposal_markup)
            final_map_path = _select_and_publish_map_locked()
            if not args.no_markdown:
                md_path = eff_exact(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
                eff_write_text(md_path, render_itinerary_markdown(trip))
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

    pdf_path = eff_exact(out_dir / layout["proposal_pdf"], out_dir, layout["proposal_pdf"], allow_cache=args.allow_cache)
    png_path = eff_exact(out_dir / layout["overview_png"], out_dir, layout["overview_png"], allow_cache=args.allow_cache)
    with tempfile.TemporaryDirectory(prefix=".travel-draft-", dir=trip_dir) as tmp:
        scratch = Path(tmp)
        staged_pdf = scratch / layout["proposal_pdf"]
        staged_png = scratch / layout["overview_png"]
        jobs = [
            (proposal_markup, staged_pdf, 960, 1360, "pdf"),
            (render_overview_poster(pub_trip, ctx), staged_png, 1520, 1180, "map"),
        ]
        _cli_attr("rasterize", rasterize)(jobs, scratch, allowed_root=trip_dir, locale=render_locale)

        # Publish ALL draft artifacts + receipt atomically inside the same trip lock so two
        # concurrent same-mode drafts can never interleave proposal PDF/PNG and interactive map.
        with eff_lock(trip_dir / ".trip.lock"):
            eff_write_bytes(pdf_path, staged_pdf.read_bytes())
            eff_write_bytes(png_path, staged_png.read_bytes())
            map_path = _select_and_publish_map_locked()
            # Sync unidirectional human-readable itinerary.md (never touches notes.md or private/)
            if not args.no_markdown:
                md_path = eff_exact(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
                eff_write_text(md_path, render_itinerary_markdown(trip))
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
