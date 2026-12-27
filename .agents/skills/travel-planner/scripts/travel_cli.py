"""Unified Project-Scoped Travel Workflow CLI for PocketTrip (local-first solo travel workflow).

Thin PEP-562 lazy-loading coordinator & 100% backward-compatible public facade over modular
``cli_*`` / ``artifact_manifest`` modules. Keeps CLI startup lean (<= 2 project modules loaded
until a specific subcommand or attribute is accessed).
"""
from __future__ import annotations

import importlib
import re
import subprocess  # noqa: F401 - re-exported for test monkeypatching (`travel_cli.subprocess`)
import sys
from typing import Any

sys.dont_write_bytecode = True

from boundary import (  # noqa: F401
    BoundaryError,
    CACHE_ROOT,
    PROJECT_ROOT,
    RAW_PROJECT_ROOT,
    TRIPS_ROOT,
)

_LAZY_EXPORTS: dict[str, str] = {
    # boundary & io_primitives baseline exports (backward compatibility for named & star imports)
    "assert_exact_file_target": "boundary",
    "assert_no_link_ancestors": "boundary",
    "assert_private_input": "boundary",
    "assert_private_output": "boundary",
    "assert_safe_cleanup_target": "boundary",
    "assert_safe_output_subdir": "boundary",
    "assert_trip_dir_output": "boundary",
    "assert_trip_file": "boundary",
    "is_within": "boundary",
    "real_path": "boundary",
    "resolve_library_root": "boundary",
    "safe_copy_file": "boundary",
    "atomic_write_bytes": "io_primitives",
    "atomic_write_text": "io_primitives",
    "file_write_lock": "io_primitives",
    # artifact_manifest
    "_collect_carried_prior_owned": "artifact_manifest",
    "_expected_carried_suffix": "artifact_manifest",
    "_read_prev_manifest_dir_entries": "artifact_manifest",
    "_read_prev_manifest_dir_names": "artifact_manifest",
    "_read_prev_manifest_xhs_entries": "artifact_manifest",
    "_record_cache_build_history": "artifact_manifest",
    "_unlink_manifest_owned": "artifact_manifest",
    "cmd_cache_prune": "artifact_manifest",
    "prune_orphan_basemaps": "artifact_manifest",
    "prune_render_cache": "artifact_manifest",
    # cli_draft
    "cmd_draft": "cli_draft",
    "cmd_prepare_basemaps": "cli_draft",
    "cmd_validate": "cli_draft",
    # cli_final
    "cmd_final": "cli_final",
    # cli_init
    "_build_scaffold_trip": "cli_init",
    "cmd_export_extras": "cli_init",
    "cmd_init": "cli_init",
    "cmd_migrate_ids": "cli_init",
    "cmd_serve": "cli_init",
    # cli_inspect
    "cmd_inspect": "cli_inspect",
    "cmd_status": "cli_inspect",
    # cli_layout
    "ASSETS_DIR": "cli_layout",
    "EXPORT_CJS": "cli_layout",
    "LEGACY_ATLAS_GUIDE_FILE": "cli_layout",
    "VERIFY_CJS": "cli_layout",
    "_ADVISE_SCENARIOS": "cli_layout",
    "_CARD_HEIGHT": "cli_layout",
    "_CARD_SCALE": "cli_layout",
    "_CARD_WIDTH": "cli_layout",
    "_FALLBACK_REQUIRED_VERIFY_CODES": "cli_layout",
    "_PUBLIC_PROSE_FIELDS": "cli_layout",
    "_PUBLIC_URL_FIELDS": "cli_layout",
    "_RENDER_CACHE_PNG_RE": "cli_layout",
    "_REQUIRED_VIEWPORT_WIDTHS": "cli_layout",
    "_compact_summary": "cli_layout",
    "_detect_lan_ip": "cli_layout",
    "_detect_lan_ipv6": "cli_layout",
    "_exclusive_mode": "cli_layout",
    "_expected_trip_id": "cli_layout",
    "_is_symlink_or_junction": "cli_layout",
    "_output_layout": "cli_layout",
    "_print_json": "cli_layout",
    "_quote_cli_arg": "cli_layout",
    "_rel_to_base": "cli_layout",
    "_rel_to_trip": "cli_layout",
    "_resolve_handbook_html_path": "cli_layout",
    "_resolve_trip_input": "cli_layout",
    "_sanitize_public_trip_view": "cli_layout",
    "_strip_heavy_blobs": "cli_layout",
    "_trip_base_currency": "cli_layout",
    "_validate_verify_report_structure": "cli_layout",
    "safe_name": "cli_layout",
    # cli_ops
    "_auto_pick_today_day_id": "cli_ops",
    "_compact_advice_brief": "cli_ops",
    "_compact_flight_delay_brief": "cli_ops",
    "_compact_home_brief": "cli_ops",
    "_compact_offer": "cli_ops",
    "_compact_recheck_brief": "cli_ops",
    "_compact_watch": "cli_ops",
    "_fixture_fetcher": "cli_ops",
    "_load_checkins_arg": "cli_ops",
    "_load_offer_payload": "cli_ops",
    "_offline_fetcher": "cli_ops",
    "_production_prefs_path": "cli_ops",
    "_ranked_view": "cli_ops",
    "_run_flight_status_update": "cli_ops",
    "_sanitize_archive_result": "cli_ops",
    "cmd_advise_route": "cli_ops",
    "cmd_archive": "cli_ops",
    "cmd_city_cards": "cli_ops",
    "cmd_flight_delay": "cli_ops",
    "cmd_flight_status": "cli_ops",
    "cmd_home": "cli_ops",
    "cmd_import_booking": "cli_ops",
    "cmd_intake": "cli_ops",
    "cmd_late": "cli_ops",
    "cmd_ledger": "cli_ops",
    "cmd_merge_ledger": "cli_ops",
    "cmd_offers": "cli_ops",
    "cmd_recheck": "cli_ops",
    "cmd_sync_calendar": "cli_ops",
    "cmd_watch": "cli_ops",
    # cli_parser
    "_ensure_utf8_stdio": "cli_parser",
    "_resolve_workspace_path_args": "cli_parser",
    "build_parser": "cli_parser",
    # cli_renderer
    "_npm_command_line": "cli_renderer",
    "_npm_install_cmd": "cli_renderer",
    "_trusted_user_renderer_dir": "cli_renderer",
    "cmd_doctor": "cli_renderer",
    "cmd_setup_renderer": "cli_renderer",
    "rasterize": "cli_renderer",
    # cli_verify
    "_parse_verify_stdout": "cli_verify",
    "cmd_verify": "cli_verify",
}

_CMD_TO_ATTR: dict[str, str] = {
    "doctor": "cmd_doctor",
    "setup-renderer": "cmd_setup_renderer",
    "init": "cmd_init",
    "status": "cmd_status",
    "inspect": "cmd_inspect",
    "serve": "cmd_serve",
    "validate": "cmd_validate",
    "prepare-basemaps": "cmd_prepare_basemaps",
    "draft": "cmd_draft",
    "final": "cmd_final",
    "verify": "cmd_verify",
    "export-extras": "cmd_export_extras",
    "cache-prune": "cmd_cache_prune",
    "migrate-ids": "cmd_migrate_ids",
    "offers": "cmd_offers",
    "import-booking": "cmd_import_booking",
    "watch": "cmd_watch",
    "recheck": "cmd_recheck",
    "sync-calendar": "cmd_sync_calendar",
    "merge-ledger": "cmd_merge_ledger",
    "ledger": "cmd_ledger",
    "advise-route": "cmd_advise_route",
    "flight-status": "cmd_flight_status",
    "intake": "cmd_intake",
    "city-cards": "cmd_city_cards",
    "archive": "cmd_archive",
    "late": "cmd_late",
    "flight-delay": "cmd_flight_delay",
    "home": "cmd_home",
}


__all__ = sorted(
    set(_LAZY_EXPORTS)
    | {"BoundaryError", "CACHE_ROOT", "PROJECT_ROOT", "RAW_PROJECT_ROOT", "TRIPS_ROOT", "main", "subprocess"}
)


def __getattr__(name: str) -> Any:
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(mod_name)
    val = getattr(mod, name)
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


def main() -> None:
    mod = sys.modules[__name__]
    mod._ensure_utf8_stdio()
    parser = mod.build_parser()
    args = parser.parse_args()
    mod._resolve_workspace_path_args(args)
    handler = getattr(mod, _CMD_TO_ATTR[args.cmd])
    _PRIVATE_COMMANDS = {"import-booking", "merge-ledger", "ledger", "archive", "city-cards", "home"}
    try:
        code = handler(args)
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
