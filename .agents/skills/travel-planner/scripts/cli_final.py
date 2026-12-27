"""Tiered confirmation gate & Final offline handbook + XHS poster pipeline."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

from artifact_manifest import (
    _collect_carried_prior_owned,
    _read_prev_manifest_dir_entries,
    _read_prev_manifest_xhs_entries,
    _record_cache_build_history,
    _unlink_manifest_owned,
    prune_render_cache,
)
from boundary import (
    assert_exact_file_target,
    assert_no_link_ancestors,
    assert_safe_output_subdir,
    assert_trip_file,
    is_within,
    real_path,
    safe_copy_file,
)
from cli_layout import (
    LEGACY_ATLAS_GUIDE_FILE,
    _CARD_HEIGHT,
    _CARD_SCALE,
    _CARD_WIDTH,
    _cli_attr,
    _is_symlink_or_junction,
    _output_layout,
    _sanitize_public_trip_view,
    safe_name,
)
from cli_renderer import rasterize
from io_primitives import atomic_write_text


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
    from schema_model import load_trip_with_context, make_art_loader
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

    eff_assert_trip = _cli_attr("assert_trip_file", assert_trip_file)
    eff_assert_no_links = _cli_attr("assert_no_link_ancestors", assert_no_link_ancestors)
    eff_assert_out_sub = _cli_attr("assert_safe_output_subdir", assert_safe_output_subdir)
    eff_assert_exact = _cli_attr("assert_exact_file_target", assert_exact_file_target)
    eff_safe_copy = _cli_attr("safe_copy_file", safe_copy_file)
    eff_atomic_write_text = _cli_attr("atomic_write_text", atomic_write_text)
    eff_is_link = _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)
    eff_real_path = _cli_attr("real_path", real_path)
    eff_is_within = _cli_attr("is_within", is_within)

    resolved_src = eff_assert_trip(args.trip, allow_cache=args.allow_cache)
    frozen_source = freeze_source_digest(resolved_src)
    media_quality = str(getattr(args, "media_quality", "original") or "original").strip().lower()
    use_disk_cache = not bool(getattr(args, "no_cache", False))
    # Standalone PNG posters/cards always use original-quality art context (stable inputs & cache keys);
    # --media-quality only governs single-file HTML handbook embedded media.
    trip, ctx, resolved = load_trip_with_context(
        resolved_src,
        allow_cache=args.allow_cache,
        media_quality="original",
        use_cache=use_disk_cache,
    )
    ctx["allow_cache"] = bool(args.allow_cache)
    if media_quality == "original":
        hb_ctx = ctx
    else:
        hb_art = make_art_loader(
            resolved.parent,
            allow_cache=args.allow_cache,
            media_quality=media_quality,
            use_cache=use_disk_cache,
        )
        hb_ctx = dict(ctx, art=hb_art, stop_art=hb_art, media_quality=media_quality)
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
    eff_assert_no_links(raw_out_dir, stop_at=trip_dir)
    real_out_cand = eff_real_path(raw_out_dir)
    protected_draft_roots: list[Path] = [
        eff_real_path(trip_dir / "初稿"),
        eff_real_path(trip_dir / "draft"),
    ]
    draft_role_paths: set[str] = set()
    for role_meta in ((draft_receipt or {}).get("roles") or {}).values():
        if isinstance(role_meta, dict) and role_meta.get("path"):
            rp = eff_real_path(trip_dir / str(role_meta["path"]))
            draft_role_paths.add(os.path.normcase(str(rp)))
            protected_draft_roots.append(eff_real_path(rp.parent))
    for pd_root in protected_draft_roots:
        if eff_is_within(real_out_cand, pd_root) or eff_is_within(pd_root, real_out_cand):
            print("拦截：定稿输出目录不能指向、嵌套于或包含初稿目录（否则会破坏 V1 审阅收据文件），请更换 --out。", file=sys.stderr)
            return 2

    out_dir = eff_assert_out_sub(raw_out_dir, trip_dir, allow_cache=args.allow_cache, create=True)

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
        xhs_dir = eff_assert_out_sub(out_dir / layout["posters_dir"], trip_dir, allow_cache=args.allow_cache, create=True)
        exec_dir = out_dir / layout["exec_dir"]
        cache_dir = eff_assert_out_sub(trip_dir / ".render-cache", trip_dir, allow_cache=args.allow_cache, create=True)
        prev_manifest_xhs_entries = _read_prev_manifest_xhs_entries(
            trip_dir,
            xhs_dir,
            manifest_path=prev_manifest_path,
        )
        prev_manifest_exec_entries: dict[str, tuple[str, str]] = {}
        if args.with_exec_cards:
            exec_dir = eff_assert_out_sub(exec_dir, trip_dir, allow_cache=args.allow_cache, create=True)
            prev_manifest_exec_entries = _read_prev_manifest_dir_entries(
                trip_dir,
                exec_dir,
                manifest_path=prev_manifest_path,
                key_prefixes=("exec_cards",),
                suffix=".png",
            )
        elif exec_dir.exists() or exec_dir.is_symlink():
            # P0: delete ONLY manifest-registered exec PNGs whose exact relative path AND SHA-256 still match!
            safe_exec = eff_assert_out_sub(exec_dir, trip_dir, allow_cache=args.allow_cache, create=False)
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
                map_target = eff_assert_exact(xhs_dir / map_fname, xhs_dir, map_fname, allow_cache=args.allow_cache)
                map_cached = cache_dir / f"xhs-map-{map_hash}.png"
                active_cache_names.append(map_cached.name)
                map_png_map[(d_idx, p_idx)] = map_target
                xhs_map_rel_map.setdefault(d_idx, []).append(f"{layout['posters_dir']}/{map_fname}")
                expected_xhs_names.add(map_fname)
                if map_cached.is_file() and not eff_is_link(map_cached) and not args.no_cache:
                    eff_safe_copy(map_cached, map_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
                else:
                    jobs.append((map_mk, map_target, 1280, 1240, "poster"))
                    cache_copies.append((map_target, map_cached))

                full_hash = hashlib.sha256(f"1280x1600\n{full_mk}".encode("utf-8")).hexdigest()[:24]
                full_fname = f"{base_stem}{layout['full_suffix']}"
                full_target = eff_assert_exact(xhs_dir / full_fname, xhs_dir, full_fname, allow_cache=args.allow_cache)
                full_cached = cache_dir / f"xhs-full-{full_hash}.png"
                active_cache_names.append(full_cached.name)
                png_map[(d_idx, p_idx)] = full_target
                xhs_rel_map.setdefault(d_idx, []).append(f"{layout['posters_dir']}/{full_fname}")
                expected_xhs_names.add(full_fname)
                if full_cached.is_file() and not eff_is_link(full_cached) and not args.no_cache:
                    eff_safe_copy(full_cached, full_target, parent_dir=xhs_dir, allow_cache=args.allow_cache)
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
                    target = eff_assert_exact(exec_dir / fname, exec_dir, fname, allow_cache=args.allow_cache)
                    card_input = f"{_CARD_WIDTH}x{_CARD_HEIGHT}@{_CARD_SCALE}\n{render_locale}\n{markup}"
                    card_hash = hashlib.sha256(card_input.encode("utf-8")).hexdigest()[:24]
                    cached = cache_dir / f"exec-{card_hash}.png"
                    active_cache_names.append(cached.name)
                    exec_png_map[(d_idx, e_idx)] = target
                    expected_exec_names.add(fname)
                    exec_rel_map.setdefault(d_idx, []).append(f"{layout['exec_dir']}/{fname}")
                    if cached.is_file() and not eff_is_link(cached) and not args.no_cache:
                        eff_safe_copy(cached, target, parent_dir=exec_dir, allow_cache=args.allow_cache)
                    else:
                        jobs.append((markup, target, _CARD_WIDTH, _CARD_HEIGHT, "card"))
                        cache_copies.append((target, cached))

        shopping_mk = render_shopping_poster(pub_trip, ctx)
        if shopping_mk:
            shop_fname = layout["shopping_png"]
            shopping_png_path = eff_assert_exact(xhs_dir / shop_fname, xhs_dir, shop_fname, allow_cache=args.allow_cache)
            shopping_rel = f"{layout['posters_dir']}/{shop_fname}"
            expected_xhs_names.add(shop_fname)
            shop_hash = hashlib.sha256(f"1280x1600\n{shopping_mk}".encode("utf-8")).hexdigest()[:24]
            shop_cached = cache_dir / f"xhs-shop-{shop_hash}.png"
            active_cache_names.append(shop_cached.name)
            if shop_cached.is_file() and not eff_is_link(shop_cached) and not args.no_cache:
                eff_safe_copy(shop_cached, shopping_png_path, parent_dir=xhs_dir, allow_cache=args.allow_cache)
            else:
                jobs.append((shopping_mk, shopping_png_path, 1280, 1600, "poster"))
                cache_copies.append((shopping_png_path, shop_cached))

        if args.with_bookings_pdf and pub_trip.get("bookings"):
            bookings_pdf_path = eff_assert_exact(bookings_pdf_path, out_dir, layout["bookings_pdf"], allow_cache=args.allow_cache)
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
                _cli_attr("rasterize", rasterize)(jobs, Path(tmp), allowed_root=trip_dir, locale=render_locale)
            for src, dst in cache_copies:
                if src.is_file():
                    eff_safe_copy(src, dst, parent_dir=cache_dir, allow_cache=args.allow_cache)

        # P0-G2: Remove ONLY stale PNGs explicitly registered in the previous build manifest with matching SHA-256!
        xhs_dir = eff_assert_out_sub(out_dir / layout["posters_dir"], trip_dir, allow_cache=args.allow_cache, create=False)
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
            safe_exec_post = eff_assert_out_sub(out_dir / layout["exec_dir"], trip_dir, allow_cache=args.allow_cache, create=False)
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
    handbook_path = eff_assert_exact(out_dir / layout["handbook_html"], out_dir, layout["handbook_html"], allow_cache=args.allow_cache)
    embed_posters = str(getattr(args, "embed_posters", "both") or "both").strip().lower()
    eff_atomic_write_text(
        handbook_path,
        render_handbook(
            pub_trip,
            hb_ctx,
            png_map=png_map,
            map_png_map=map_png_map,
            xhs_rel_map=xhs_rel_map,
            xhs_map_rel_map=xhs_map_rel_map,
            shopping_png=shopping_png_path,
            shopping_rel=shopping_rel,
            embed_posters=embed_posters,
            media_quality=media_quality,
            use_cache=use_disk_cache,
        ),
    )

    # P0: Remove legacy standalone HTML shells ONLY when registered in the previous manifest with matching SHA-256
    # (never delete untracked or user-modified HTML files solely by name!)
    for legacy_name in (LEGACY_ATLAS_GUIDE_FILE, "每日图册.html", "路线互动图.html"):
        if legacy_name not in prev_manifest_legacy_htmls:
            continue
        legacy_file = out_dir / legacy_name
        if os.path.normcase(str(eff_real_path(legacy_file))) in draft_role_paths:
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
        md_path = eff_assert_exact(trip_dir / "itinerary.md", trip_dir, "itinerary.md", allow_cache=args.allow_cache)
        eff_atomic_write_text(md_path, render_itinerary_markdown(trip))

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

        extras_dir = eff_assert_out_sub(trip_dir / layout["extras_dir"], trip_dir, allow_cache=args.allow_cache, create=True)
        kml_name = f"{safe_name(trip_dir.name)}-route.kml"
        kml_target = eff_assert_exact(extras_dir / kml_name, extras_dir, kml_name, allow_cache=args.allow_cache)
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
    rparams["media_quality"] = media_quality
    carried_owned: dict[str, dict[str, Any]] | None = None
    if html_only:
        cur_html_rel = os.path.relpath(eff_real_path(handbook_path), eff_real_path(trip_dir)).replace("\\", "/")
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
