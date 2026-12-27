"""Trip scaffolding (init), stable-ID migration, extra exports (.ics/.kml/.xlsx), and LAN serve."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from boundary import (
    BoundaryError,
    CACHE_ROOT,
    RAW_PROJECT_ROOT,
    TRIPS_ROOT,
    assert_exact_file_target,
    assert_no_link_ancestors,
    assert_private_output,
    assert_safe_output_subdir,
    is_within,
    real_path,
)
from cli_layout import (
    _cli_attr,
    _detect_lan_ip,
    _detect_lan_ipv6,
    _exclusive_mode,
    _is_symlink_or_junction,
    _output_layout,
    _print_json,
    _quote_cli_arg,
    _rel_to_trip,
    _sanitize_public_trip_view,
    safe_name,
)
from io_primitives import atomic_write_text, file_write_lock

_INVALID_SLUG_RE = re.compile(r'\.\.|[/\\\x00-\x1f\x7f-\x9f<>:"|?*]')
_DEVICE_SLUG_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *(?:\.|$)", re.IGNORECASE)
_SENSITIVE_TRIP_SLUGS = frozenset({"private", "tickets", "passports"})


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


def cmd_export_extras(args: argparse.Namespace) -> int:
    from extras_export import export_ics, export_kml, export_xlsx
    from schema_model import load_trip_with_context

    trip, _, resolved = load_trip_with_context(args.trip, allow_cache=args.allow_cache)
    pub_trip = _sanitize_public_trip_view(trip)
    trip_dir = resolved.parent
    layout = _output_layout(trip, getattr(args, "layout", None))
    eff_out_sub = _cli_attr("assert_safe_output_subdir", assert_safe_output_subdir)
    eff_exact = _cli_attr("assert_exact_file_target", assert_exact_file_target)
    eff_priv_out = _cli_attr("assert_private_output", assert_private_output)
    out_dir = eff_out_sub(args.out or (trip_dir / layout["extras_dir"]), trip_dir, allow_cache=args.allow_cache, create=True)
    slug = safe_name(trip_dir.name)
    fmts = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    produced = {}
    if "ics" in fmts:
        ics_name = f"{slug}-reminders.ics"
        ics_target = eff_exact(out_dir / ics_name, out_dir, ics_name, allow_cache=args.allow_cache)
        produced["ics"] = str(export_ics(pub_trip, ics_target))
    if "kml" in fmts:
        kml_name = f"{slug}-route.kml"
        kml_target = eff_exact(out_dir / kml_name, out_dir, kml_name, allow_cache=args.allow_cache)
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
        xlsx_target = eff_exact(out_dir / xlsx_name, out_dir, xlsx_name, allow_cache=args.allow_cache)
        produced["xlsx"] = str(
            export_xlsx(pub_trip, xlsx_target, ledger_summary=public_ledger_summary, include_detail_sheet=False)
        )
        if args.private_ledger_detail:
            import ledger as ledger_mod

            priv_target = eff_priv_out(trip_dir / "private" / f"{slug}-ledger-detail.xlsx", trip_dir, allow_cache=args.allow_cache)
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
    eff_cache_root = _cli_attr("CACHE_ROOT", CACHE_ROOT)
    eff_trips_root = _cli_attr("TRIPS_ROOT", TRIPS_ROOT)
    eff_raw_root = _cli_attr("RAW_PROJECT_ROOT", RAW_PROJECT_ROOT)
    eff_is_link = _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)
    allowed_root = eff_cache_root if args.allow_cache else eff_trips_root
    raw_base_root = eff_raw_root / sub_root_name
    raw_trip_dir = raw_base_root / slug

    eff_no_links = _cli_attr("assert_no_link_ancestors", assert_no_link_ancestors)
    eff_exact = _cli_attr("assert_exact_file_target", assert_exact_file_target)
    eff_lock = _cli_attr("file_write_lock", file_write_lock)
    eff_atomic_write_text = _cli_attr("atomic_write_text", atomic_write_text)
    eff_real_path = _cli_attr("real_path", real_path)
    eff_is_within = _cli_attr("is_within", is_within)

    # P0 lexical boundary validation BEFORE any mkdir (reject linked workspace root, trips/ root, or target slug!)
    if eff_is_link(eff_raw_root):
        raise BoundaryError("安全拦截：工作区根目录不得为符号链接或目录联接。")
    if eff_is_link(raw_base_root):
        raise BoundaryError(f"安全拦截：工作区 {sub_root_name}/ 目录不得为符号链接或目录联接。")
    if eff_is_link(raw_trip_dir):
        raise BoundaryError(f"安全拦截：行程目录 {slug} 不得为符号链接或目录联接。")
    eff_no_links(raw_trip_dir, stop_at=eff_raw_root)
    if raw_base_root.exists() and not eff_is_within(eff_real_path(raw_base_root), allowed_root):
        raise BoundaryError(f"安全拦截：{sub_root_name}/ 解析路径越出工作区边界。")
    target_trip = raw_trip_dir / "trip.json"
    if target_trip.exists() or eff_is_link(target_trip):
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
    if eff_is_link(raw_base_root) or eff_real_path(raw_base_root) != eff_real_path(allowed_root):
        raise BoundaryError(f"安全拦截：{sub_root_name}/ 路径校验失败。")
    if raw_trip_dir.parent != raw_base_root:
        raise BoundaryError(f"安全拦截：行程目录 {slug} 必须严格位于 {sub_root_name}/{slug}。")
    raw_trip_dir.mkdir(parents=True, exist_ok=True)
    eff_no_links(raw_trip_dir, stop_at=eff_raw_root)
    if eff_is_link(raw_trip_dir) or eff_real_path(raw_trip_dir).parent != eff_real_path(raw_base_root):
        raise BoundaryError(f"安全拦截：行程目录 {slug} 必须严格位于 {sub_root_name}/{slug}。")
    safe_target = eff_exact(target_trip, raw_trip_dir, "trip.json", allow_cache=args.allow_cache)
    lock_p = eff_exact(raw_trip_dir / ".trip.lock", raw_trip_dir, ".trip.lock", allow_cache=args.allow_cache)
    with eff_lock(lock_p):
        eff_no_links(safe_target, stop_at=eff_raw_root)
        if safe_target.exists():
            print(f"拦截：目标行程 {slug}/trip.json 已存在，拒绝覆盖。", file=sys.stderr)
            return 2
        eff_atomic_write_text(safe_target, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    out["created"] = True
    out["next_command"] = f"validate {_quote_cli_arg(out['target'])}"
    _print_json(out, brief=bool(getattr(args, "brief", False)))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Strictly read-only single-file HTTP server for opening/saving ONLY the manifest-verified finalized HTML."""
    from cli_serve import run_serve

    return run_serve(
        args,
        detect_lan_ip_fn=_cli_attr("_detect_lan_ip", _detect_lan_ip),
        detect_lan_ipv6_fn=_cli_attr("_detect_lan_ipv6", _detect_lan_ipv6),
    )
