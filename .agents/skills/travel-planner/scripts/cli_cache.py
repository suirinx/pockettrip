"""Controlled .render-cache PNG retention & orphan basemap pruner (extracted from travel_cli.py)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from boundary import (
    BoundaryError,
    assert_exact_file_target,
    assert_safe_cleanup_target,
    assert_safe_output_subdir,
    real_path,
)
from io_primitives import atomic_write_text, file_write_lock

_RENDER_CACHE_PNG_RE = re.compile(r"^(?:xhs|exec)-[a-z0-9_-]+\.png$", re.IGNORECASE)


def _is_symlink_or_junction(path: Path) -> bool:
    import os
    import stat

    try:
        if path.is_symlink() or os.path.islink(str(path)):
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        st = os.lstat(str(path))
        if stat.S_ISLNK(st.st_mode):
            return True
        tag = getattr(st, "st_reparse_tag", 0)
        return tag in (
            getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
            getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
        )
    except OSError:
        return False


def record_cache_build_history(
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

    skipped_symlinks: list[str] = []
    protected_names: set[str] = set()
    active_matched_names: set[str] = set()
    legacy_pngs: list[tuple[float, Path, int]] = []

    for child in sorted(safe_cache.iterdir(), key=lambda p: p.name):
        if _is_symlink_or_junction(child):
            skipped_symlinks.append(child.name)
            continue
        if child.is_dir() or not child.is_file():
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


def collect_referenced_basemaps(trip_dir: Path, *, trip_path: Path | None = None) -> set[str]:
    """Return basemap filenames under assets/basemaps/ actively referenced by trip.json / 行程.json.

    Fails closed (raises ValueError/FileNotFoundError) if the trip file is missing or corrupt JSON,
    so orphan cleanup can never misclassify active basemaps as orphans.
    """
    candidates = [trip_path] if trip_path is not None else [trip_dir / "trip.json", trip_dir / "行程.json"]
    resolved_trip: Path | None = None
    for cand in candidates:
        if cand is not None and cand.is_file():
            resolved_trip = cand
            break
    if resolved_trip is None:
        raise FileNotFoundError(f"无法读取行程文件（未找到 trip.json / 行程.json）：{trip_dir.name}，已中止底图清理。")
    try:
        raw = json.loads(resolved_trip.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"行程 JSON 损坏无法解析（{resolved_trip.name}）：{exc}，已中止底图清理。") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"行程 JSON 根节点必须为对象（{resolved_trip.name}），已中止底图清理。")
    refs: set[str] = set()

    def _add_ref(val: Any) -> None:
        if isinstance(val, dict):
            val = val.get("art")
        if isinstance(val, str) and val.strip():
            norm = val.strip().replace("\\", "/")
            if "basemaps/" in norm:
                refs.add(Path(norm).name)

    _add_ref(raw.get("overview_basemap"))
    for d in raw.get("days") or []:
        if not isinstance(d, dict):
            continue
        _add_ref(d.get("basemap"))
        _add_ref(d.get("basemap_art"))
        ab = d.get("atlas_basemaps")
        if isinstance(ab, dict):
            for v in ab.values():
                _add_ref(v)
        for pkey in ("atlas_pages", "pages"):
            for pg in d.get(pkey) or []:
                if isinstance(pg, dict):
                    _add_ref(pg.get("basemap"))
                    _add_ref(pg.get("basemap_art"))
    return refs


def prune_orphan_basemaps(
    trip_dir: Path,
    *,
    dry_run: bool = True,
    allow_cache: bool = False,
    trip_path: Path | None = None,
) -> dict[str, Any]:
    """Safely prune unreferenced raster basemaps in assets/basemaps/ (dry-run by default)."""
    raw_tdir = Path(trip_dir)
    if _is_symlink_or_junction(raw_tdir):
        raise BoundaryError("安全拦截：行程根目录存在符号链接或目录联接，已拒绝清理。")
    raw_bm_dir = raw_tdir / "assets" / "basemaps"
    if _is_symlink_or_junction(raw_bm_dir):
        raise BoundaryError("安全拦截：assets/basemaps 存在符号链接或目录联接，已拒绝清理。")
    if not raw_bm_dir.exists():
        return {
            "basemaps_exists": False,
            "referenced_count": 0,
            "orphan_count": 0,
            "reclaimable_bytes": 0,
            "deleted_count": 0,
            "reclaimed_bytes": 0,
            "orphans": [],
            "deleted": [],
            "skipped_symlinks": [],
        }
    safe_bm = assert_safe_output_subdir(raw_bm_dir, raw_tdir, allow_cache=allow_cache, create=False)
    tdir = real_path(raw_tdir)
    refs = collect_referenced_basemaps(tdir, trip_path=trip_path)
    orphans: list[tuple[Path, int]] = []
    skipped_symlinks: list[str] = []
    for child in sorted(safe_bm.iterdir(), key=lambda p: p.name):
        if _is_symlink_or_junction(child):
            skipped_symlinks.append(child.name)
            continue
        if not child.is_file() or child.suffix.lower() not in (".webp", ".png"):
            continue
        if child.name in refs:
            continue
        try:
            sz = child.stat().st_size
        except OSError:
            continue
        orphans.append((child, sz))

    deleted: list[str] = []
    reclaimed = 0
    if not dry_run and orphans:
        with file_write_lock(tdir / ".trip.lock"):
            for p, sz in orphans:
                if _is_symlink_or_junction(p):
                    skipped_symlinks.append(p.name)
                    continue
                if not p.exists():
                    continue
                safe_old = assert_safe_cleanup_target(p, safe_bm, allow_cache=allow_cache, suffix=p.suffix.lower())
                safe_old.unlink(missing_ok=True)
                deleted.append(p.name)
                reclaimed += sz
    return {
        "basemaps_exists": True,
        "referenced_count": len(refs),
        "orphan_count": len(orphans),
        "reclaimable_bytes": sum(sz for _, sz in orphans),
        "deleted_count": len(deleted),
        "reclaimed_bytes": reclaimed,
        "orphans": [p.name for p, _ in orphans],
        "deleted": deleted,
        "skipped_symlinks": sorted(set(skipped_symlinks)),
    }
