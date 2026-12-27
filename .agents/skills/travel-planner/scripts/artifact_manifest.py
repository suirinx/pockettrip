"""Build-manifest ownership tracking, safe cleanup, render-cache pruning, and orphan basemap pruning."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
from typing import Any

from boundary import (
    BoundaryError,
    assert_no_link_ancestors,
    assert_safe_cleanup_target,
    assert_trip_file,
    is_within,
    real_path,
)
from cli_layout import (
    _cli_attr,
    _exclusive_mode,
    _is_symlink_or_junction,
    _print_json,
)

_CARRIED_ROLE_SUFFIX_EXACT: dict[str, str] = {
    "handbook_html": ".html",
    "handbook_pdf": ".pdf",
    "bookings_pdf": ".pdf",
    "shopping_poster": ".png",
}
_CARRIED_ROLE_LIST_RE = re.compile(r"^(?:xhs_map_posters|xhs_full_posters|exec_cards)\[\d+\]$")
_DISALLOWED_CARRIED_ROOTS = frozenset({"private", ".review", ".git", ".render-cache", "初稿", "draft"})
_DEFAULT_ALLOWED_CARRIED_ROOTS = frozenset({"定稿", "final"})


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
    if not manifest_path.is_file() or _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)(manifest_path):
        return owned
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return owned
    if not isinstance(data, dict):
        return owned
    eff_real_path = _cli_attr("real_path", real_path)
    try:
        real_target_dir = eff_real_path(target_dir)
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
            if Path(os.path.normcase(str(eff_real_path(cand.parent)))) == Path(os.path.normcase(str(real_target_dir))):
                owned[cand.name] = (rel, sha)
    return owned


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
    if not prev_manifest_path.is_file() or _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)(prev_manifest_path):
        return carried
    try:
        data = json.loads(prev_manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return carried
    if not isinstance(data, dict):
        return carried
    eff_real_path = _cli_attr("real_path", real_path)
    eff_is_within = _cli_attr("is_within", is_within)
    real_trip = eff_real_path(trip_dir)
    real_allowed_parent: Path | None = None
    allowed_rel_prefix = ""
    if allowed_parent_dir is not None:
        real_allowed_parent = eff_real_path(allowed_parent_dir)
        if not eff_is_within(real_allowed_parent, real_trip):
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
                _cli_attr("assert_no_link_ancestors", assert_no_link_ancestors)(cand, stop_at=trip_dir)
            except BoundaryError:
                continue
            if _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)(cand):
                continue
            try:
                rcand = eff_real_path(cand)
            except Exception:
                continue
            if not eff_is_within(rcand, real_trip):
                continue
            if real_allowed_parent is not None and not eff_is_within(rcand, real_allowed_parent):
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
    if _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)(target_path) or not target_path.is_file():
        return False
    eff_real_path = _cli_attr("real_path", real_path)
    try:
        actual_rel = os.path.relpath(eff_real_path(target_path), eff_real_path(trip_dir)).replace("\\", "/")
    except Exception:
        return False
    if actual_rel != expected_rel:
        return False
    if file_sha256(target_path).lower() != expected_sha.lower():
        return False
    safe_target = _cli_attr("assert_safe_cleanup_target", assert_safe_cleanup_target)(
        target_path, parent_dir, allow_cache=allow_cache, suffix=suffix
    )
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
    if getattr(args, "prune_basemaps", False) and _cli_attr("_is_symlink_or_junction", _is_symlink_or_junction)(trip_path.parent):
        trip_path = _cli_attr("real_path", real_path)(trip_path.parent) / trip_path.name
    resolved = _cli_attr("assert_trip_file", assert_trip_file)(trip_path, allow_cache=args.allow_cache)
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
