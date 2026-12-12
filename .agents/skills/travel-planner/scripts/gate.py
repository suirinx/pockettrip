"""Tiered SHA-256 review receipt gate, per-day render cache, Build Manifest, and Verify Receipt.

Design goals (Travel Workflow v3.5):
- Strict 3-role V1 receipt validation (proposal_pdf + overview_png + interactive_map_html).
- Digest v2 approval snapshot covering route order, dates, hotel/stay area, hard deadlines/bookings,
  budget range, and decision-critical fields of flights[], while excluding volatile quote/ETA/actual-spend
  and visual/typo fields.
- Reviewed V1 options tracking (option_id + content_hash + optional plan_digest) so switching to an
  unchanged reviewed V1 option preserves approval.
- Final Build Manifest & Verify Receipt binding exact output SHA-256 with sanitized check codes/counts
  (no absolute paths or navigation URLs in receipts).

v5.0 additions:
- DIGEST_VERSION=3: the approval snapshot also covers the hard moments that actually drive reminders
  (bookings[].action_by / deadline / zone / cancelled, flights check-in opens, stay cancel tz, leg mode).
- One-time, fully-verified v2 -> v3 receipt upgrade (``check_v2_upgrade`` / ``upgrade_v2_receipt``):
  old v2 digest + 3 role SHAs + original confirmation + legacy full build_input_digest == original
  manifest + manifest linked to a successful verify receipt. Anything else -> back to V1.
- Strict ``--option`` membership (unknown option ids never pass).
- Source digest frozen from the raw on-disk trip.json BEFORE render-time mutation
  (``freeze_source_digest`` / ``check_source_against_manifest``); render params recorded separately.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from route_legs import effective_day_legs

try:  # v5 shared primitives (fsync + Windows replace retry; strict reads never mask corrupt files)
    from io_primitives import CorruptStateError, atomic_write_json as _io_atomic_write_json, read_json_strict_or_missing
except ImportError:  # pragma: no cover - defensive fallback for partial checkouts
    _io_atomic_write_json = None

    class CorruptStateError(RuntimeError):  # type: ignore[no-redef]
        pass

    def read_json_strict_or_missing(path, default_factory=dict, *, expect_type=dict, encoding="utf-8-sig"):  # type: ignore[no-redef]
        p = Path(path)
        try:
            text = p.read_text(encoding=encoding)
        except FileNotFoundError:
            return default_factory() if default_factory is not None else None
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CorruptStateError(f"JSON 损坏：{p.name}") from exc
        if expect_type is not None and not isinstance(data, expect_type):
            raise CorruptStateError(f"根结构错误：{p.name}")
        return data

try:
    from boundary import assert_no_link_ancestors as _assert_no_link_ancestors
except ImportError:  # pragma: no cover - defensive fallback
    _assert_no_link_ancestors = None

REVIEW_DIR_NAME = ".review"
DIGEST_VERSION = 3
LEGACY_DIGEST_VERSION = 2
SOURCE_DIGEST_VERSION = 1
TRIP_SOURCE_NAMES: tuple[str, ...] = ("trip.json", "行程.json")
DEFAULT_REQUIRED_ROLES: tuple[str, ...] = ("proposal_pdf", "overview_png", "interactive_map_html")

_FLIGHT_DECISION_FIELDS: tuple[str, ...] = (
    "carrier",
    "flight_no",
    "dep_iata",
    "arr_iata",
    "dep_local",
    "dep_tz",
    "arr_local",
    "arr_tz",
    "free_cancel_until",
    "status",
)

# v3 additions: hard moments / zones that drive calendar reminders and recheck cut-offs.
# Optional keys are included only when present so absent fields never perturb the digest.
_FLIGHT_V3_FIELDS: tuple[str, ...] = ("checkin_opens", "checkin_open_hours")
_BOOKING_V3_FIELDS: tuple[str, ...] = (
    "action_by",
    "deadline",
    "booked_at",
    "start",
    "end",
    "time",
    "date",
    "opens_at",
    "release_at",
    "zone",
    "tz",
)
_STAY_V3_FIELDS: tuple[str, ...] = ("free_cancel_tz", "zone", "late_checkin_until")
_LEG_V3_FIELDS: tuple[str, ...] = (
    "mode",
    "basis",
    "deadline_iso",
    "arrive_by_hard",
    "origin_zone",
    "destination_zone",
    "origin_iata",
    "destination_iata",
    "arrive_offset",
    "same_timezone",
    "flight_id",
    "after_flight_id",
)
_STOP_V3_FIELDS: tuple[str, ...] = (
    "must",
    "locked",
    "anchor",
    "anchor_kind",
    "latest_arrive",
    "earliest_depart",
    "deadline_iso",
    "arrive_by_hard",
    "queue_service_min",
    "booking_id",
    "booking_ids",
    "zone",
    "start_offset",
    "end_offset",
    "iata",
    "stay_id",
    "flight_id",
    "fixed_order",
)
REQUIRED_VERIFY_WIDTHS: tuple[int, ...] = (360, 390, 412, 1440)
REQUIRED_VERIFY_CHECK_CODES: tuple[str, ...] = (
    "viewport_sweep",
    "nav_from_current_location",
    "mobile_day1_screen1",
    "meal_single_select",
    "done_auto_group",
    "dark_mode_toggle",
    "offline_map",
    "source_digest",
)

_CANCELLED_STATUS_RE = re.compile(
    r"(?i)(?:^\s*(?:cancelled|canceled|取消|已取消|已退订|退订)\s*$|"
    r"\b(?:cancelled|canceled)\b|"
    r"(?<!免费)(?<!不可)(?<!非免费)(?<!可)(?:已取消|已退订|取消预订|取消入住))"
)

_SENSITIVE_SUMMARY_KEYS = {
    "target",
    "url",
    "href",
    "path",
    "file",
    "html_path",
    "manifest_path",
    "badOrigin",
    "badMissingOrEmpty",
    "badMapCardNav",
    "firstPopupNav",
    "hotspotModalLive",
    "failures",
    "errors",
}


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


_DEFAULT_FILE_SHA256 = file_sha256


def _extract_html_tab_ids(html_bytes: bytes) -> list[str]:
    """Extract actual `#subnav` `.nav-pill[data-view]` tab IDs from rendered handbook HTML bytes."""
    if not html_bytes:
        return []
    text = html_bytes.decode("utf-8", errors="ignore")
    m = re.search(r'<nav\b[^>]*\bid=["\']subnav["\'][^>]*>(.*?)</nav>', text, re.I | re.S)
    if not m:
        return []
    seen: list[str] = []
    for tag in re.findall(r"<a\b[^>]*>", m.group(1), re.I):
        if not re.search(r'\bclass=["\'][^"\']*\bnav-pill\b', tag, re.I):
            continue
        dv = re.search(r'\bdata-view=["\']([^"\']+)["\']', tag, re.I)
        if dv:
            tid = dv.group(1).strip()
            if tid and tid not in seen:
                seen.append(tid)
    return seen


def _safe_variant(variant: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", str(variant or "full").strip().lower()).strip("-")
    return cleaned[:32] or "full"


def _is_cancelled_status(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text and _CANCELLED_STATUS_RE.search(text))


def _present(src: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src.get(k) for k in keys if src.get(k) is not None}


def _approval_snapshot(trip: dict[str, Any], *, version: int = DIGEST_VERSION) -> dict[str, Any]:
    """Extract only decision-critical facts whose mutation requires fresh V1 confirmation.

    Explicitly includes decision fields of flights[] and excludes volatile quote/ETA/actual-spend,
    theme/art/typo, revision string, and data_revision fields.

    ``version=2`` reproduces the frozen v4.x snapshot byte-for-byte (used ONLY by the one-time
    v2 upgrade validator); ``version=3`` (default) additionally covers reminder-driving hard moments.
    """
    if version not in (LEGACY_DIGEST_VERSION, DIGEST_VERSION):
        raise ValueError(f"unsupported digest version: {version}")
    v3 = version >= 3
    days_snap = []
    for day in trip.get("days") or []:
        if not isinstance(day, dict):
            continue
        stops_snap = []
        for s in day.get("stops") or []:
            if not isinstance(s, dict):
                continue
            leg = s.get("leg") if isinstance(s.get("leg"), dict) else {}
            stop_rec: dict[str, Any] = {
                "stop_id": s.get("stop_id"),
                "name": s.get("name"),
                "start": s.get("start"),
                "end": s.get("end"),
                "lat": round(float(s["lat"]), 5) if isinstance(s.get("lat"), (int, float)) and not isinstance(s.get("lat"), bool) else None,
                "lon": round(float(s["lon"]), 5) if isinstance(s.get("lon"), (int, float)) and not isinstance(s.get("lon"), bool) else None,
                "deadline": s.get("deadline"),
                "optional": bool(s.get("optional")),
                "link_from": s.get("link_from"),
                "rejoin": s.get("rejoin"),
                "leg_mode": leg.get("mode"),
            }
            if s.get("min_dwell_min") is not None:
                stop_rec["min_dwell_min"] = s.get("min_dwell_min")
            if s.get("hard_end") is not None:
                stop_rec["hard_end"] = s.get("hard_end")
            if v3:
                stop_rec.update(_present(s, _STOP_V3_FIELDS))
            stops_snap.append(stop_rec)
        legs_snap = []
        for rl in effective_day_legs(day):
            if isinstance(rl, dict):
                leg_rec: dict[str, Any] = {
                    "from": rl.get("from"),
                    "to": rl.get("to"),
                    "from_stop_id": rl.get("from_stop_id"),
                    "to_stop_id": rl.get("to_stop_id"),
                    "arrive_by": rl.get("arrive_by"),
                    "arrive_date": rl.get("arrive_date"),
                    "anchor_kind": rl.get("anchor_kind"),
                    "duration_min": rl.get("duration_min"),
                    "buffer_min": rl.get("buffer_min"),
                }
                if rl.get("last_departure") is not None:
                    leg_rec["last_departure"] = rl.get("last_departure")
                if rl.get("last_service") is not None:
                    leg_rec["last_service"] = rl.get("last_service")
                if v3:
                    leg_rec.update(_present(rl, _LEG_V3_FIELDS))
                legs_snap.append(leg_rec)
        days_snap.append({
            "date": day.get("date"),
            "city": day.get("city"),
            "stay_id": day.get("stay_id"),
            "overnight": day.get("overnight"),
            "zone": day.get("zone"),
            "stops": stops_snap,
            "route_legs": legs_snap,
        })

    # Budget range & hotel tier structure are decision-critical; typos/theme/art/sources.checked/actuals are not.
    budget = trip.get("budget")
    budget_snap = (
        {k: budget.get(k) for k in ("currency", "range", "scope", "total", "per_person")}
        if isinstance(budget, dict)
        else budget
    )
    hotels_snap = [
        {"area": h.get("area"), "name": h.get("name"), "nights": h.get("nights"), "tier": h.get("tier")}
        for h in (trip.get("hotels") or [])
        if isinstance(h, dict)
    ]
    stays_snap = []
    for s in trip.get("stays") or []:
        if not isinstance(s, dict):
            continue
        stay_rec: dict[str, Any] = {
            "id": s.get("id"),
            "name": s.get("name"),
            "nights": s.get("nights"),
            "status": s.get("status"),
            "free_cancel_until": s.get("free_cancel_until"),
            "check_in": s.get("check_in"),
            "check_in_until": s.get("check_in_until"),
            "check_out": s.get("check_out"),
        }
        if v3:
            stay_rec.update(_present(s, _STAY_V3_FIELDS))
        stays_snap.append(stay_rec)
    bookings_snap = []
    for b in trip.get("bookings") or []:
        if not isinstance(b, dict):
            continue
        bk_rec: dict[str, Any] = {
            "id": b.get("id"),
            "name": b.get("name"),
            "when": b.get("when"),
            "requirement": b.get("requirement"),
        }
        if v3:
            # Free-text status is volatile (import-booking rewrites it); only the reminder-relevant
            # cancelled/not-cancelled bit enters the digest.
            bk_rec["cancelled"] = _is_cancelled_status(b.get("status"))
            bk_rec.update(_present(b, _BOOKING_V3_FIELDS))
        bookings_snap.append(bk_rec)
    flights_snap = []
    for f in trip.get("flights") or []:
        if not isinstance(f, dict):
            continue
        f_rec = {k: f.get(k) for k in _FLIGHT_DECISION_FIELDS}
        if v3:
            f_rec.update(_present(f, _FLIGHT_V3_FIELDS))
        flights_snap.append(f_rec)
    return {
        "digest_version": version,
        "days": days_snap,
        "budget": budget_snap,
        "hotels": hotels_snap,
        "stays": stays_snap,
        "bookings": bookings_snap,
        "flights": flights_snap,
    }


def plan_digest(trip: dict[str, Any]) -> str:
    """Current (v3) V1 approval digest."""
    return _canonical_hash(_approval_snapshot(trip, version=DIGEST_VERSION))[:24]


def legacy_plan_digest_v2(trip: dict[str, Any]) -> str:
    """Frozen v4.x (digest_version=2) approval digest -- ONLY for the one-time upgrade validator."""
    return _canonical_hash(_approval_snapshot(trip, version=LEGACY_DIGEST_VERSION))[:24]


def _final_revision(revision: Any) -> str:
    """Mirror of the Final revision badge rewrite (travel_cli final) used by legacy build digests."""
    rev = str(revision or "")
    if "初稿" in rev:
        rev = rev.replace("审阅初稿", "Final 定稿").replace("初稿", "定稿")
    return rev


def build_input_digest(trip: dict[str, Any]) -> str:
    """Full render-input digest of the in-memory (normalized, render-mutated) trip."""
    clean_trip = {k: v for k, v in trip.items() if not k.startswith("_")}
    return _canonical_hash(clean_trip)[:24]


def legacy_build_input_digest_v2(trip: dict[str, Any]) -> str:
    """v4.x ``build_input_digest`` of ``trip`` as ``final`` would have rendered it.

    ``trip`` must be what ``load_trip_with_context`` returns (normalized, basemaps expanded) with the
    same ``--art-tier`` override applied; the Final revision rewrite is re-applied here (idempotent).
    """
    clean_trip = {k: v for k, v in trip.items() if not k.startswith("_")}
    if "revision" in clean_trip:
        rev = clean_trip.get("revision")
        if isinstance(rev, str) and "初稿" in rev:
            clean_trip["revision"] = _final_revision(rev)
    return _canonical_hash(clean_trip)[:24]


def _options_snapshot(trip: dict[str, Any]) -> list[dict[str, str]]:
    """Record reviewed V1 options with stable option_id, content_hash, and optional plan_digest."""
    out: list[dict[str, str]] = []
    for idx, opt in enumerate(trip.get("options") or [], 1):
        if isinstance(opt, dict):
            oid = str(opt.get("option_id") or opt.get("id") or opt.get("name") or f"opt-{idx}").strip()
            name = str(opt.get("name") or oid).strip()
            rec: dict[str, str] = {
                "option_id": oid,
                "name": name,
                "content_hash": _canonical_hash(opt)[:24],
            }
            if isinstance(opt.get("plan_digest"), str) and opt["plan_digest"].strip():
                rec["plan_digest"] = opt["plan_digest"].strip()
            elif isinstance(opt.get("plan_override"), dict):
                from schema_model import normalize_trip

                merged = {k: v for k, v in trip.items() if not k.startswith("_")}
                merged.update(opt["plan_override"])
                rec["plan_digest"] = plan_digest(normalize_trip(merged))
            elif any(k in opt for k in ("days", "hotels", "stays", "bookings", "flights", "budget")):
                from schema_model import normalize_trip

                merged = {k: v for k, v in trip.items() if not k.startswith("_")}
                for k in ("days", "hotels", "stays", "bookings", "flights", "budget"):
                    if k in opt:
                        merged[k] = opt[k]
                rec["plan_digest"] = plan_digest(normalize_trip(merged))
            out.append(rec)
        elif isinstance(opt, str) and opt.strip():
            oid = opt.strip()
            out.append({"option_id": oid, "name": oid, "content_hash": _canonical_hash(oid)[:24]})
    return out


def day_render_digest(trip: dict[str, Any], day: dict[str, Any], index: int) -> str:
    """Visual+factual digest for one day to support incremental per-day PNG reuse."""
    return _canonical_hash({
        "index": index,
        "poster_layout": "v5-bilingual-structured",
        "palette": trip.get("_palette", {}).get("id"),
        "art_tier": trip.get("art_tier", "curated"),
        "revision": trip.get("revision"),
        "day": day,
    })[:24]


def receipt_path(trip_dir: Path, digest: str) -> Path:
    return trip_dir / REVIEW_DIR_NAME / f"{digest}.json"


def build_manifest_path(trip_dir: Path, variant: str = "full") -> Path:
    return trip_dir / REVIEW_DIR_NAME / f"build-manifest-{_safe_variant(variant)}.json"


def verify_receipt_path(trip_dir: Path, variant: str = "full") -> Path:
    return trip_dir / REVIEW_DIR_NAME / f"verify-receipt-{_safe_variant(variant)}.json"


def _assert_safe_review_write_target(trip_dir: Path, target: Path) -> None:
    """P1-12: Reject writing into `.review/` if trip_dir, `.review`, or target is a link/junction."""
    trip_dir = Path(trip_dir)
    review_dir = trip_dir / REVIEW_DIR_NAME
    for candidate in (trip_dir, review_dir, target):
        if _is_link_or_junction(candidate):
            raise ValueError(f"拒绝写入受符号链接或目录联接影响的路径：{candidate.name}")
    if _assert_no_link_ancestors is not None:
        try:
            _assert_no_link_ancestors(target, stop_at=trip_dir)
        except Exception as exc:
            raise ValueError(f"拒绝写入不安全路径：{exc}") from exc


def _atomic_write_json(path: Path, payload: dict[str, Any], *, trip_dir: Path | None = None) -> None:
    if trip_dir is not None:
        _assert_safe_review_write_target(trip_dir, path)
    elif _is_link_or_junction(path) or _is_link_or_junction(path.parent):
        raise ValueError(f"拒绝写入符号链接或目录联接路径：{path.name}")
    if _io_atomic_write_json is not None:
        _io_atomic_write_json(path, payload, ensure_ascii=False, indent=2)
        return
    path.parent.mkdir(parents=True, exist_ok=True)  # pragma: no cover - fallback only
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        tmp_name = f.name
    os.replace(tmp_name, path)


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except (OSError, ValueError):
        return False


def _resolve_receipt_member(trip_dir: Path, rel: Any) -> Path | None:
    """Resolve a trip-relative path recorded inside a receipt WITHOUT trusting ``resolve()``.

    Rejects absolute / drive / UNC paths, ``..`` segments, and any symlink / junction on the raw
    path from the workspace/trip folder down to (and including) the target, then delegates to
    ``boundary.assert_exact_file_target`` when inside the workspace. Returns ``None`` when unsafe.
    """
    text = str(rel or "").replace("\\", "/").strip()
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text) or "\x00" in text:
        return None
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    base = Path(trip_dir)
    if _is_link_or_junction(base):
        return None
    cur = base
    for part in parts:
        cur = cur / part
        if _is_link_or_junction(cur):
            return None
    try:
        real_base = Path(os.path.realpath(base))
        real_target = Path(os.path.realpath(cur))
        real_target.relative_to(real_base)
    except (OSError, ValueError):
        return None
    try:  # v5-base exact-target guard (raw path ancestors up to workspace root + final realpath)
        from boundary import CACHE_ROOT, PROJECT_ROOT, assert_exact_file_target, is_within
    except ImportError:
        return cur
    if is_within(real_base, PROJECT_ROOT):
        in_cache = is_within(real_base, CACHE_ROOT)
        try:
            assert_exact_file_target(cur, cur.parent, cur.name, allow_cache=in_cache, must_exist=False)
        except Exception:
            return None
    return cur


def _assert_safe_review_file(path: Path) -> bool:
    """Reject symlink/junction targets or ancestors for files under ``.review/``."""
    p = Path(path)
    if _is_link_or_junction(p) or _is_link_or_junction(p.parent):
        return False
    try:
        from boundary import CACHE_ROOT, PROJECT_ROOT, assert_exact_file_target, is_within
    except ImportError:
        return True
    real_parent = Path(os.path.realpath(p.parent))
    if is_within(real_parent, PROJECT_ROOT):
        try:
            assert_exact_file_target(
                p,
                p.parent,
                p.name,
                allow_cache=is_within(real_parent, CACHE_ROOT),
                must_exist=False,
            )
        except Exception:
            return False
    return True


def _check_roles_intact(
    trip_dir: Path,
    data: dict[str, Any],
    required_roles: tuple[str, ...],
) -> tuple[bool, str]:
    roles = data.get("roles") or {}
    if not isinstance(roles, dict):
        return False, "初稿审阅记录格式损坏（roles），请重新运行 draft。"
    for req in required_roles:
        if req not in roles:
            return False, f"初稿审阅记录缺少必需角色文件：{req}，请重新运行 draft。"
    for role, meta in roles.items():
        if not isinstance(meta, dict):
            return False, f"初稿审阅记录格式损坏（{role}），请重新运行 draft。"
        rel = meta.get("path", "")
        expected = meta.get("sha256", "")
        target = _resolve_receipt_member(trip_dir, rel)
        if target is None:
            return False, f"初稿审阅记录中的文件路径不安全（{role}），请重新运行 draft。"
        if not target.is_file():
            return False, f"初稿审阅文件缺失（{role}: {rel}），请重新运行 draft。"
        if not expected or file_sha256(target) != expected:
            return False, f"初稿审阅文件已被改动（{role}: {rel}），请重新运行 draft。"
    return True, "OK"


def _read_review_json(path: Path) -> tuple[dict[str, Any] | None, str]:
    """Strict read of a review JSON. Returns (data, "") / (None, "missing") / (None, reason)."""
    p = Path(path)
    if not _assert_safe_review_file(p):
        return None, f"审阅记录文件路径不安全（{p.name}，疑似链接或越界）"
    try:
        data = read_json_strict_or_missing(p, None, expect_type=dict)
    except CorruptStateError as exc:
        return None, f"审阅记录文件损坏（{p.name}，原文件已保留）：{exc}"
    except OSError as exc:
        return None, f"审阅记录文件无法读取（{p.name}）：{type(exc).__name__}"
    if data is None:
        return None, "missing"
    return data, ""


def record_draft_receipt(
    trip_dir: Path,
    trip: dict[str, Any],
    role_files: dict[str, Path],
) -> Path:
    """Write role-based SHA-256 review receipt (digest_version=3 + reviewed options) for V1 artifacts."""
    digest = plan_digest(trip)
    files_meta: dict[str, dict[str, str]] = {}
    for role, path in role_files.items():
        if path and path.is_file():
            rel = os.path.relpath(path, trip_dir).replace("\\", "/")
            files_meta[role] = {"path": rel, "sha256": file_sha256(path)}
    payload = {
        "schema": 3,
        "kind": "draft_receipt",
        "digest_version": DIGEST_VERSION,
        "trip_id": str(trip.get("trip_id") or ""),
        "plan_digest": digest,
        "revision": trip.get("revision", ""),
        "title": trip.get("title", ""),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "roles": files_meta,
        "options": _options_snapshot(trip),
        "confirmation": None,
    }
    target = receipt_path(trip_dir, digest)
    _atomic_write_json(target, payload, trip_dir=trip_dir)
    return target


def _effective_option(trip: dict[str, Any], selected_option: str) -> str:
    return (selected_option or str(trip.get("selected_option") or trip.get("active_option_id") or "")).strip()


def _match_option(options: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    for o in options:
        if isinstance(o, dict) and key and key in (str(o.get("option_id") or ""), str(o.get("name") or "")):
            return o
    return None


def check_option_membership(
    trip: dict[str, Any],
    selected_option: str,
    reviewed_options: list[dict[str, Any]] | None,
) -> tuple[bool, str]:
    """Strict ``--option`` check: the id/name must exist in the current trip.options AND in the
    reviewed V1 receipt options, with an unchanged content hash. Empty selection passes."""
    key = str(selected_option or "").strip()
    if not key:
        return True, "OK"
    cur = _match_option(_options_snapshot(trip), key)
    if cur is None:
        return False, f"所选备选方案「{key}」不存在于当前行程 options 中，请核对 --option 取值（可用 option_id 或名称）。"
    rev = _match_option(list(reviewed_options or []), key)
    if rev is None:
        return False, f"所选备选方案「{key}」未出现在 V1 初稿审阅记录中（未经审阅），请重新运行 draft 生成 V1 初稿确认。"
    if str(rev.get("content_hash") or "") != cur["content_hash"]:
        return False, f"备选方案「{cur['name']}」内容已改动，请重新运行 draft 审阅确认。"
    return True, "OK"


def _find_matching_option_receipt(
    trip_dir: Path,
    trip: dict[str, Any],
    current_digest: str,
    required_roles: tuple[str, ...],
    selected_option: str,
) -> tuple[bool, str, dict[str, Any] | None]:
    review_dir = trip_dir / REVIEW_DIR_NAME
    if not review_dir.is_dir():
        return False, "", None
    cur_opts = _options_snapshot(trip)
    cur_by_id = {o["option_id"]: o["content_hash"] for o in cur_opts}
    cur_by_name = {o["name"]: o["content_hash"] for o in cur_opts}

    for cand_path in sorted(review_dir.glob("*.json")):
        if cand_path.name.startswith(("build-manifest-", "verify-receipt-")):
            continue
        try:
            data = json.loads(cand_path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("digest_version") != DIGEST_VERSION:
            continue
        if data.get("kind") in ("build_manifest", "verify_receipt"):
            continue
        # P1-01: receipt's internal plan_digest must match its filename stem
        if str(data.get("plan_digest") or "") != cand_path.stem:
            continue
        reviewed_opts = data.get("options") or []
        for opt in reviewed_opts:
            if not isinstance(opt, dict):
                continue
            oid = str(opt.get("option_id") or "")
            oname = str(opt.get("name") or "")
            ohash = str(opt.get("content_hash") or "")
            odigest = str(opt.get("plan_digest") or "")
            if odigest != current_digest:
                continue
            if selected_option and selected_option not in (oid, oname):
                continue
            # Ensure option content hash has not changed if still listed in trip.options
            if oid in cur_by_id and cur_by_id[oid] != ohash:
                return False, f"所选 V1 备选方案「{oname or oid}」内容已发生变更，需重新生成 V1 初稿确认。", None
            if oname in cur_by_name and cur_by_name[oname] != ohash:
                return False, f"所选 V1 备选方案「{oname}」内容已发生变更，需重新生成 V1 初稿确认。", None
            ok_roles, reason = _check_roles_intact(trip_dir, data, required_roles)
            if ok_roles:
                return True, "OK", data
            return False, reason, None
    return False, "", None


# ------------------------------------------------------------------------------------------
# One-time v2 -> v3 receipt upgrade (contracts “东京收据升级建议”; no per-trip special cases)
# ------------------------------------------------------------------------------------------

def check_v2_upgrade(
    trip_dir: Path,
    trip: dict[str, Any],
    *,
    required_roles: tuple[str, ...] = DEFAULT_REQUIRED_ROLES,
    selected_option: str = "",
) -> tuple[bool, str, dict[str, Any] | None]:
    """Pure (read-only) validator for inheriting a v2 confirmation into a new v3 receipt.

    ``trip`` must be the trip as ``final`` renders it (``load_trip_with_context`` output with the
    same ``--art-tier`` override). Returns ``(ok, reason, v3_payload)``; nothing is written.
    All of the following must hold, otherwise the caller falls back to V1:
      1. a ``digest_version=2`` receipt exists for the legacy v2 digest of the current trip, its three
         role files (方案PDF / 总路线图PNG / 互动地图HTML) match their SHA-256, and it carries a valid
         original confirmation (selected option, if any, is a reviewed member);
      2. the legacy v2 full ``build_input_digest`` of the current trip equals the original manifest's;
      3. the original manifest is linked to a successful verify receipt (ok + manifest_matched +
         manifest SHA-256 + plan digest + audited HTML SHA all agree).
    """
    trip_dir = Path(trip_dir)
    v2_digest = legacy_plan_digest_v2(trip)
    old_path = receipt_path(trip_dir, v2_digest)
    old, err = _read_review_json(old_path)
    if old is None:
        return False, ("没有与当前行程匹配的 v2 审阅记录" if err == "missing" else err), None
    if old.get("digest_version") != LEGACY_DIGEST_VERSION or old.get("kind") not in (None, "draft_receipt"):
        return False, "旧审阅记录不是 digest_version=2 的 V1 初稿收据", None
    if str(old.get("plan_digest") or "") != v2_digest:
        return False, "旧审阅记录的 v2 计划摘要与当前行程不一致", None

    # (1) roles + confirmation
    ok_roles, reason = _check_roles_intact(trip_dir, old, required_roles)
    if not ok_roles:
        return False, reason, None
    conf = old.get("confirmation")
    if not isinstance(conf, dict) or not str(conf.get("confirmed_at") or "").strip():
        return False, "旧审阅记录没有有效的原始确认记录（confirmation）", None
    reviewed_opts = [o for o in (old.get("options") or []) if isinstance(o, dict)]
    conf_opt = str(conf.get("selected_option") or "").strip()
    if conf_opt and _match_option(reviewed_opts, conf_opt) is None:
        return False, f"原确认记录中的备选方案「{conf_opt}」不在旧审阅记录 options 中", None
    eff_opt = _effective_option(trip, selected_option)
    if eff_opt:
        ok_opt, msg_opt = check_option_membership(trip, eff_opt, reviewed_opts)
        if not ok_opt:
            return False, msg_opt, None
        if conf_opt and eff_opt != conf_opt and _match_option(reviewed_opts, eff_opt) is not _match_option(reviewed_opts, conf_opt):
            return False, f"所选备选方案「{eff_opt}」与原确认的「{conf_opt}」不一致", None

    # (2) legacy full build input digest == original manifest
    m_path = build_manifest_path(trip_dir, "full")
    manifest, err = _read_review_json(m_path)
    if manifest is None:
        return False, ("找不到原定稿构建清单（build-manifest-full.json）" if err == "missing" else err), None
    if manifest.get("kind") != "build_manifest":
        return False, "原构建清单格式无效", None
    manifest_plan_dig = str(manifest.get("plan_digest") or "")
    old_v2_sha = file_sha256(old_path)
    expected_chain_digest = v2_digest
    if manifest_plan_dig != v2_digest:
        # Also support a prior v3 receipt cleanly upgraded from this exact v2 receipt with untouched source
        prev_v3_path = receipt_path(trip_dir, manifest_plan_dig) if manifest_plan_dig else None
        prev_v3, _ = _read_review_json(prev_v3_path) if (prev_v3_path and prev_v3_path.exists()) else (None, "missing")
        prev_up = prev_v3.get("upgraded_from") if isinstance(prev_v3, dict) else None
        if not (
            isinstance(prev_v3, dict)
            and prev_v3.get("digest_version") == DIGEST_VERSION
            and str(prev_v3.get("plan_digest") or "") == manifest_plan_dig
            and isinstance(prev_up, dict)
            and prev_up.get("digest_version") == LEGACY_DIGEST_VERSION
            and str(prev_up.get("digest") or "") == v2_digest
            and str(prev_up.get("receipt_sha256") or "") == old_v2_sha
        ):
            return False, "原构建清单与旧 v2 计划摘要不一致", None
        if isinstance(manifest.get("source"), dict) and check_source_against_manifest(trip_dir, manifest):
            return False, "原构建清单记录的源数据摘要与当前行程不一致（定稿后行程已被修改）", None
        expected_chain_digest = manifest_plan_dig
    legacy_build = legacy_build_input_digest_v2(trip)
    if not manifest.get("build_input_digest") or str(manifest.get("build_input_digest")) != legacy_build:
        return False, "当前行程按旧版规则计算的完整构建输入摘要与原构建清单不一致（定稿后行程已被修改）", None
    manifest_sha = file_sha256(m_path)

    # (3) manifest <-> successful verify receipt
    v_path = verify_receipt_path(trip_dir, "full")
    vrec, err = _read_review_json(v_path)
    if vrec is None:
        return False, ("找不到原验收收据（verify-receipt-full.json）" if err == "missing" else err), None
    summary = vrec.get("summary") if isinstance(vrec.get("summary"), dict) else {}
    files_map = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    html_rel = str(vrec.get("html_rel") or "").replace("\\", "/")
    html_entry = next(
        (e for e in files_map.values() if isinstance(e, dict) and str(e.get("path") or "").replace("\\", "/") == html_rel),
        None,
    )
    check_codes = summary.get("check_codes") if isinstance(summary.get("check_codes"), dict) else {}
    if not (
        vrec.get("kind") == "verify_receipt"
        and vrec.get("ok") is True
        and vrec.get("manifest_matched") is True
        and int(summary.get("failure_count") or 0) == 0
        and not any(str(v).upper() == "FAIL" for v in check_codes.values())
        and str(vrec.get("manifest_sha256") or "") == manifest_sha
        and str(vrec.get("manifest_rel") or "").replace("\\", "/") == f"{REVIEW_DIR_NAME}/{m_path.name}"
        and str(vrec.get("plan_digest") or "") == expected_chain_digest
        and html_entry is not None
        and str(vrec.get("html_sha256") or "") == str(html_entry.get("sha256") or "")
        and str(vrec.get("html_sha256") or "")
    ):
        return False, "原构建清单没有关联到一次成功的验收收据（verify 未通过或清单已变更）", None

    v3_digest = plan_digest(trip)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "schema": 3,
        "kind": "draft_receipt",
        "digest_version": DIGEST_VERSION,
        "trip_id": str(trip.get("trip_id") or old.get("trip_id") or ""),
        "plan_digest": v3_digest,
        "revision": trip.get("revision", ""),
        "title": trip.get("title", ""),
        "created_at": now,
        "roles": old.get("roles"),
        "options": _options_snapshot(trip),
        "confirmation": dict(conf),
        "upgraded_from": {
            "digest_version": LEGACY_DIGEST_VERSION,
            "digest": v2_digest,
            "receipt_rel": f"{REVIEW_DIR_NAME}/{old_path.name}",
            "receipt_sha256": file_sha256(old_path),
            "original_confirmed_at": str(conf.get("confirmed_at") or ""),
            "build_manifest_sha256": manifest_sha,
            "build_input_digest": legacy_build,
            "verify_receipt_sha256": file_sha256(v_path),
            "verified_at": str(vrec.get("verified_at") or ""),
            "upgraded_at": now,
        },
    }
    return True, "OK", payload


def upgrade_v2_receipt(
    trip_dir: Path,
    trip: dict[str, Any],
    *,
    required_roles: tuple[str, ...] = DEFAULT_REQUIRED_ROLES,
    selected_option: str = "",
    dry_run: bool = False,
) -> tuple[bool, str, Path | None]:
    """Run ``check_v2_upgrade`` and, unless ``dry_run``, write the NEW v3 receipt (old file untouched).

    Never overwrites an existing v3 receipt at the target path.
    """
    ok, reason, payload = check_v2_upgrade(trip_dir, trip, required_roles=required_roles, selected_option=selected_option)
    if not ok or payload is None:
        return False, reason, None
    target = receipt_path(Path(trip_dir), str(payload["plan_digest"]))
    if dry_run:
        return True, "OK", target
    if target.exists():
        return False, "目标 v3 审阅记录已存在，拒绝覆盖", None
    _atomic_write_json(target, payload, trip_dir=Path(trip_dir))
    return True, "OK", target


def verify_draft_receipt(
    trip_dir: Path,
    trip: dict[str, Any],
    *,
    required_roles: tuple[str, ...] = DEFAULT_REQUIRED_ROLES,
    selected_option: str = "",
    allow_v2_upgrade: bool = True,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify an intact V1 draft receipt (all 3 required roles + digest_version=3) for the current plan.

    Switching to an unchanged reviewed V1 option preserves approval. A selected option that is not a
    member of BOTH the current trip.options and the reviewed receipt fails. When no v3 receipt exists,
    a v2 receipt is inherited only through the fully-verified one-time upgrade (``allow_v2_upgrade``).
    """
    trip_dir = Path(trip_dir)
    digest = plan_digest(trip)
    eff_opt = _effective_option(trip, selected_option)
    path = receipt_path(trip_dir, digest)

    if path.exists():
        data, err = _read_review_json(path)
        if data is None:
            return False, f"{err}；请重新运行 draft 生成 V1 初稿。", None
        if data.get("digest_version") != DIGEST_VERSION:
            return False, f"初稿审阅记录为旧版摘要格式（缺少 digest_version={DIGEST_VERSION}），请重新运行 draft 生成 V1 初稿。", None
        if str(data.get("plan_digest") or "") != digest:
            return False, "初稿审阅记录内部 plan_digest 与当前行程计划摘要不一致，请重新运行 draft 生成 V1 初稿。", None
        ok_roles, reason = _check_roles_intact(trip_dir, data, required_roles)
        if not ok_roles:
            return False, reason, None
        ok_opt, msg_opt = check_option_membership(trip, eff_opt, data.get("options") or [])
        if not ok_opt:
            return False, msg_opt, None
        return True, "OK", data

    if eff_opt and _match_option(_options_snapshot(trip), eff_opt) is None:
        return False, f"所选备选方案「{eff_opt}」不存在于当前行程 options 中，请核对 --option 取值（可用 option_id 或名称）。", None

    # Fallback: check whether current plan matches an unchanged reviewed V1 option recorded in another receipt
    ok_opt, msg_opt, data_opt = _find_matching_option_receipt(trip_dir, trip, digest, required_roles, eff_opt)
    if ok_opt:
        return True, "OK", data_opt
    if msg_opt:
        return False, msg_opt, None

    upgrade_reason = ""
    if allow_v2_upgrade:
        ok_up, up_reason, up_path = upgrade_v2_receipt(
            trip_dir, trip, required_roles=required_roles, selected_option=eff_opt
        )
        if ok_up and up_path is not None:
            return verify_draft_receipt(
                trip_dir, trip, required_roles=required_roles, selected_option=selected_option, allow_v2_upgrade=False
            )
        if receipt_path(trip_dir, legacy_plan_digest_v2(trip)).exists():
            upgrade_reason = f"旧版 v2 审阅记录无法继承确认（{up_reason}），已回到 V1；"

    return (
        False,
        upgrade_reason
        + "当前行程关键决策内容（日期/站序/住宿/航班/硬时刻/预约提醒/预算）没有对应的 V1 初稿审阅记录，请先运行 draft 生成 V1 初稿供确认。",
        None,
    )


def record_confirmation(
    trip_dir: Path,
    trip: dict[str, Any],
    *,
    decision_note: str = "",
    selected_option: str = "",
) -> Path:
    """Persist the user's explicit confirmation decision into the verified receipt.

    Raises ``ValueError`` when ``selected_option`` is not a reviewed member of the receipt.
    """
    digest = plan_digest(trip)
    path = receipt_path(trip_dir, digest)
    if not path.is_file():
        ok_opt, _, data_opt = _find_matching_option_receipt(
            trip_dir, trip, digest, DEFAULT_REQUIRED_ROLES, selected_option.strip()
        )
        if ok_opt and isinstance(data_opt, dict) and data_opt.get("plan_digest"):
            path = receipt_path(trip_dir, str(data_opt["plan_digest"]))
    if path.is_file():
        data, err = _read_review_json(path)
        if data is None:
            raise ValueError(err)
    else:
        data = {"plan_digest": digest, "digest_version": DIGEST_VERSION}
    if selected_option.strip():
        ok_m, msg_m = check_option_membership(trip, selected_option.strip(), data.get("options") or [])
        if not ok_m:
            raise ValueError(msg_m)
    data["confirmation"] = {
        "confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "decision_note": decision_note.strip() or "旅行者已确认当前 V1 方案并授权生成定稿",
        "selected_option": selected_option.strip(),
        "revision": trip.get("revision", ""),
    }
    _atomic_write_json(path, data, trip_dir=Path(trip_dir))
    return path


# ------------------------------------------------------------------------------------------
# Source digest frozen BEFORE any render-time mutation (art_tier / revision / basemap expansion)
# ------------------------------------------------------------------------------------------

class SourceDigestError(ValueError):
    """Raised when the trip source cannot be frozen or drifted while a manifest was being written."""


SOURCE_CHECK_MESSAGES: dict[str, str] = {
    "SOURCE_DIGEST_MISSING": "构建清单缺少源数据摘要（旧版清单），无法证明定稿对应当前 trip.json，请重新执行 final 定稿。",
    "SOURCE_UNREADABLE": "无法读取当前 trip.json 计算源数据摘要，请检查文件后重新执行 final 定稿。",
    "SOURCE_FILE_MISMATCH": "构建清单登记的源数据文件与当前行程文件不一致，请重新执行 final 定稿。",
    "SOURCE_DIGEST_MISMATCH": "trip.json 在 final 定稿之后已被修改，定稿手册不再对应当前行程，请重新执行 final 定稿。",
    "SOURCE_DRIFT_DURING_CHECK": "验收期间 trip.json 发生变化，请重新执行 final 定稿后再验收。",
}


def describe_source_errors(codes: list[str]) -> str:
    return "；".join(SOURCE_CHECK_MESSAGES.get(c, c) for c in codes)


def _trip_source_file(trip_path: str | Path) -> Path:
    p = Path(trip_path)
    if p.is_dir():
        for name in TRIP_SOURCE_NAMES:
            cand = p / name
            if cand.is_file():
                return cand
        raise SourceDigestError("行程目录内找不到 trip.json（或旧版 行程.json）")
    return p


def freeze_source_digest(trip_path: str | Path) -> dict[str, Any]:
    """Pure: digest the RAW on-disk trip source (``trip.json`` path or its trip folder).

    Must be called before any render-time mutation (``--art-tier`` override, Final revision
    rewrite, basemap JSON expansion). Returns
    ``{"version", "file", "raw_sha256", "data_digest"}`` where ``data_digest`` is the canonical
    JSON hash of the parsed raw document (formatting-only edits keep it stable).
    """
    src = _trip_source_file(trip_path)
    if _is_link_or_junction(src) or not _assert_safe_review_file(src):
        raise SourceDigestError("trip.json 路径不安全（符号链接、目录联接或越界），拒绝计算源数据摘要")
    try:
        raw = src.read_bytes()
    except FileNotFoundError as exc:
        raise SourceDigestError(f"找不到行程源文件：{src.name}") from exc
    except OSError as exc:
        raise SourceDigestError(f"无法读取行程源文件：{src.name}（{type(exc).__name__}）") from exc
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceDigestError(f"行程源文件 JSON 损坏：{src.name}") from exc
    return {
        "version": SOURCE_DIGEST_VERSION,
        "file": src.name,
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "data_digest": _canonical_hash(data),
    }


def render_params_from(trip: dict[str, Any], frozen_source: dict[str, Any] | None = None, *, source_trip: dict[str, Any] | None = None) -> dict[str, Any]:
    """Render-only parameters recorded separately from the source digest (never compared to disk)."""
    params: dict[str, Any] = {
        "art_tier": trip.get("art_tier"),
        "revision": str(trip.get("revision") or ""),
        "palette": (trip.get("_palette") or {}).get("id") if isinstance(trip.get("_palette"), dict) else None,
    }
    if isinstance(source_trip, dict):
        params["art_tier_overridden"] = source_trip.get("art_tier") != trip.get("art_tier")
        params["revision_rewritten"] = str(source_trip.get("revision") or "") != params["revision"]
    return params


def _compare_source_snapshot(
    live: dict[str, Any],
    manifest: dict[str, Any],
    frozen: dict[str, Any] | None = None,
) -> list[str]:
    src = manifest.get("source") if isinstance(manifest, dict) else None
    if not isinstance(src, dict) or not src.get("data_digest"):
        return ["SOURCE_DIGEST_MISSING"]
    errors: list[str] = []
    if src.get("file") and str(src.get("file")) != live["file"]:
        errors.append("SOURCE_FILE_MISMATCH")
    if str(src.get("data_digest")) != live["data_digest"]:
        errors.append("SOURCE_DIGEST_MISMATCH")
    if isinstance(frozen, dict) and frozen.get("data_digest") and (
        str(frozen.get("data_digest")) != live["data_digest"] or str(frozen.get("file") or live["file"]) != live["file"]
    ):
        errors.append("SOURCE_DRIFT_DURING_CHECK")
    return errors


def check_source_against_manifest(
    trip_dir: str | Path,
    manifest: dict[str, Any] | str | Path,
    frozen: dict[str, Any] | None = None,
) -> list[str]:
    """Return error codes (empty list == OK) proving the manifest was built from the CURRENT source.

    * ``manifest``: parsed Build Manifest dict or its path.
    * ``frozen``: digest from ``freeze_source_digest`` taken earlier (verify pre-check); when given,
      the live source must also still equal it (drift during the audit).
    Only ``source.data_digest`` + ``source.file`` are compared; render params never are.
    """
    if not isinstance(manifest, dict):
        data, _ = _read_review_json(Path(manifest))
        manifest = data or {}
    src = manifest.get("source") if isinstance(manifest, dict) else None
    if not isinstance(src, dict) or not src.get("data_digest"):
        return ["SOURCE_DIGEST_MISSING"]
    try:
        live = freeze_source_digest(trip_dir)
    except SourceDigestError:
        return ["SOURCE_UNREADABLE"]
    return _compare_source_snapshot(live, manifest, frozen=frozen)


def _normalize_manifest_files(trip_dir: Path, files: dict[str, Any] | list[Path | str]) -> dict[str, dict[str, Any]]:
    resolved_trip = trip_dir.resolve()
    entries: dict[str, dict[str, Any]] = {}

    def _add_one(key: str, raw_p: Path | str) -> None:
        p = Path(raw_p)
        if not p.is_file():
            return
        rel = os.path.relpath(p.resolve(), resolved_trip).replace("\\", "/")
        entries[key] = {
            "path": rel,
            "sha256": file_sha256(p),
            "bytes": p.stat().st_size,
        }

    if isinstance(files, dict):
        for role, val in files.items():
            if isinstance(val, (Path, str)):
                _add_one(str(role), val)
            elif isinstance(val, (list, tuple)):
                for idx, item in enumerate(val, 1):
                    if isinstance(item, (Path, str)):
                        _add_one(f"{role}[{idx}]", item)
    elif isinstance(files, (list, tuple)):
        for idx, item in enumerate(files, 1):
            if isinstance(item, (Path, str)):
                _add_one(f"file_{idx}", item)
    return entries


def record_build_manifest(
    trip_dir: Path,
    trip: dict[str, Any],
    *,
    variant: str = "full",
    files: dict[str, Any] | list[Path | str],
    source: dict[str, Any] | None = None,
    render_params: dict[str, Any] | None = None,
) -> Path:
    """Write a Final Build Manifest binding generated outputs to exact file SHA-256 and plan digest.

    ``source`` should be the ``freeze_source_digest`` result taken BEFORE render-time mutation; it is
    re-checked against the live trip.json here (raises ``SourceDigestError`` on drift during render).
    When omitted, the live source is frozen now (best effort; omitted if no trip.json exists).
    """
    safe_var = _safe_variant(variant)
    trip_dir = Path(trip_dir)
    if source is not None:
        try:
            live = freeze_source_digest(trip_dir)
        except SourceDigestError as exc:
            raise SourceDigestError(f"签发构建清单前无法复核 trip.json：{exc}") from exc
        if live["data_digest"] != source.get("data_digest") or live["file"] != source.get("file"):
            raise SourceDigestError("渲染期间 trip.json 已被修改，拒绝签发构建清单，请重新执行 final 定稿。")
        src_rec: dict[str, Any] | None = dict(source)
    else:
        try:
            src_rec = freeze_source_digest(trip_dir)
        except SourceDigestError:
            src_rec = None
    payload = {
        "schema": 2,
        "kind": "build_manifest",
        "digest_version": DIGEST_VERSION,
        "trip_id": str(trip.get("trip_id") or ""),
        "plan_digest": plan_digest(trip),
        "build_input_digest": build_input_digest(trip),
        "data_revision": trip.get("data_revision"),
        "revision": str(trip.get("revision") or ""),
        "variant": safe_var,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": src_rec,
        "render_params": dict(render_params) if isinstance(render_params, dict) else render_params_from(trip),
        "files": _normalize_manifest_files(trip_dir, files),
    }
    target = build_manifest_path(trip_dir, safe_var)
    _atomic_write_json(target, payload, trip_dir=Path(trip_dir))
    return target


def verify_build_manifest_match(
    manifest_path: Path,
    html_path: Path,
    *,
    precomputed_html_sha256: str | None = None,
    precomputed_html_size: int | None = None,
    precomputed_manifest_bytes: bytes | None = None,
    precomputed_manifest_sha256: str | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify that `html_path` matches the exact SHA-256 recorded in `manifest_path`."""
    mpath = Path(manifest_path)
    hpath = Path(html_path)
    if not _assert_safe_review_file(mpath):
        return False, "构建清单路径不安全（疑似链接或越界），请重新执行 final 定稿。", None
    if _is_link_or_junction(hpath):
        return False, "待验收定稿 HTML 是符号链接或目录联接，已拒绝。", None
    if precomputed_manifest_bytes is None and not mpath.is_file():
        return False, "找不到构建清单（Build Manifest），请先执行 final 定稿。", None
    if precomputed_html_sha256 is None and not hpath.is_file():
        return False, "找不到待验收定稿 HTML 文件。", None
    try:
        manifest_bytes = precomputed_manifest_bytes if precomputed_manifest_bytes is not None else mpath.read_bytes()
        manifest_sha = precomputed_manifest_sha256 or hashlib.sha256(manifest_bytes).hexdigest()
        manifest = json.loads(manifest_bytes.decode("utf-8-sig"))
    except Exception:
        return False, "构建清单 JSON 格式损坏，请重新执行 final 定稿。", None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        return False, "构建清单缺少 files 记录，请重新执行 final 定稿。", None

    trip_dir = mpath.resolve().parent.parent
    rel_html = os.path.relpath(hpath.resolve(), trip_dir).replace("\\", "/")
    files_map = manifest["files"]

    matched_entry: dict[str, Any] | None = None
    for entry in files_map.values():
        if isinstance(entry, dict) and str(entry.get("path") or "").replace("\\", "/") == rel_html:
            matched_entry = entry
            break
    if matched_entry is None:
        return False, f"构建清单未登记目标文件：{rel_html}，请重新执行 final 定稿。", None

    expected_sha = str(matched_entry.get("sha256") or "")
    actual_sha = precomputed_html_sha256 if precomputed_html_sha256 is not None else file_sha256(hpath)
    details = {
        "path": rel_html,
        "manifest_sha256": manifest_sha,
        "expected_sha256": expected_sha,
        "actual_sha256": actual_sha,
        "plan_digest": str(manifest.get("plan_digest") or ""),
        "variant": str(manifest.get("variant") or "full"),
        "digest_version": manifest.get("digest_version"),
        "source": manifest.get("source"),
    }
    if not expected_sha or actual_sha != expected_sha:
        return (
            False,
            f"构建清单哈希校验失败：{rel_html} 内容与定稿构建清单 SHA-256 不一致（疑似已被修改），请重新执行 final 定稿。",
            details,
        )
    expected_bytes = matched_entry.get("bytes")
    actual_size = precomputed_html_size if precomputed_html_size is not None else hpath.stat().st_size
    if isinstance(expected_bytes, int) and actual_size != expected_bytes:
        return (
            False,
            f"构建清单体积校验失败：{rel_html} 字节数与构建清单不一致，请重新执行 final 定稿。",
            details,
        )
    return True, "OK", details


def _is_safe_code_str(text: str) -> bool:
    if not text or len(text) > 64:
        return False
    if "://" in text or "\\" in text or re.match(r"^[A-Za-z]:", text) or text.startswith("/"):
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_.:+-]+", text))


def _parse_viewport_pairs(raw_pairs: Any) -> tuple[set[tuple[int, str]] | None, bool]:
    """Parse mandatory `(width, tab_id)` coverage pairs emitted by `verify_handbook.cjs`.

    Returns ``(passed_pairs_or_None, has_invalid_or_failed_entry)``.
    Missing, non-list, or empty input returns ``(None, True)`` so official signing fails closed.
    """
    if not isinstance(raw_pairs, list) or len(raw_pairs) == 0:
        return None, True
    pairs: set[tuple[int, str]] = set()
    has_bad = False
    for item in raw_pairs:
        w: int | None = None
        t: str = ""
        ok_flag = True
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            raw_w, raw_t = item[0], item[1]
            if isinstance(raw_w, int) and not isinstance(raw_w, bool):
                w = raw_w
            t = str(raw_t or "").strip()
            if len(item) >= 3 and isinstance(item[2], bool):
                ok_flag = item[2]
        elif isinstance(item, dict):
            raw_w = item.get("width")
            if isinstance(raw_w, int) and not isinstance(raw_w, bool):
                w = raw_w
            elif isinstance(item.get("viewport"), str):
                m_w = re.search(r"(\d{3,4})$", item["viewport"].strip())
                if m_w:
                    w = int(m_w.group(1))
            t = str(item.get("tab") or item.get("tabId") or "").strip()
            if isinstance(item.get("ok"), bool):
                ok_flag = item["ok"]
            elif item.get("overflow") is True or item.get("brokenImgs") or item.get("unhydratedSvgImgs"):
                ok_flag = False
        if w is None or not t or not _is_safe_code_str(t):
            has_bad = True
            continue
        if not ok_flag:
            has_bad = True
            continue
        pairs.add((w, t))
    return pairs, has_bad


def _sanitize_verify_summary(
    summary: dict[str, Any] | None,
    *,
    expected_tab_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Extract only sanitized check codes & counts; strip absolute paths, URLs, and raw failure text.

    P0-G1: Strictly validates every check object (no vacuous PASS on empty dicts) and enforces
    full 4-width x actual-tab Cartesian coverage on `viewportSweep`.
    """
    if not isinstance(summary, dict):
        return {"check_codes": {}, "counts": {}, "failure_count": 0}

    counts: dict[str, int] = {}
    check_codes: dict[str, str] = {}

    failures = summary.get("failures")
    failure_count = len(failures) if isinstance(failures, list) else (int(summary["failure_count"]) if isinstance(summary.get("failure_count"), int) else 0)

    exp_tabs = [t.strip() for t in (expected_tab_ids or []) if isinstance(t, str) and t.strip()]
    widths_tested: list[int] = []
    tabs_tested: list[str] = []
    checks = summary.get("checks") if isinstance(summary.get("checks"), dict) else None
    if checks is not None:
        vs = checks.get("viewportSweep")
        if isinstance(vs, dict):
            tot = int(vs.get("total") or 0)
            pas = int(vs.get("passed") or 0)
            counts["viewport_total"] = tot
            counts["viewport_passed"] = pas
            raw_widths = vs.get("widthsTested")
            if isinstance(raw_widths, list):
                widths_tested = sorted({int(w) for w in raw_widths if isinstance(w, int) and not isinstance(w, bool)})
            raw_tab_ids = vs.get("tabIds")
            if isinstance(raw_tab_ids, list):
                seen_t: list[str] = []
                for raw_t in raw_tab_ids:
                    ts = str(raw_t or "").strip()
                    if ts and _is_safe_code_str(ts) and ts not in seen_t:
                        seen_t.append(ts)
                tabs_tested = seen_t
            tab_count = vs.get("tabCount")
            valid_tab_count = isinstance(tab_count, int) and not isinstance(tab_count, bool) and tab_count > 0
            if valid_tab_count:
                counts["viewport_tabs"] = int(tab_count)
            elif tabs_tested:
                counts["viewport_tabs"] = len(tabs_tested)

            # P0-08 & P0-G: enforce all 4 required widths [360, 390, 412, 1440], explicit tabIds,
            # AND full (width, tab_id) Cartesian coverage via coveredPairs (fail closed when missing!).
            min_tabs = max(2, len(exp_tabs))
            has_required_widths = set(REQUIRED_VERIFY_WIDTHS).issubset(set(widths_tested))
            if tabs_tested:
                tabs_cover_html = (not exp_tabs) or set(exp_tabs).issubset(set(tabs_tested))
                count_consistent = (not valid_tab_count) or (int(tab_count) == len(tabs_tested))
                effective_tabs = list(dict.fromkeys([*exp_tabs, *tabs_tested]))
                has_full_tabs = (
                    len(tabs_tested) >= min_tabs
                    and tabs_cover_html
                    and count_consistent
                    and tot >= len(effective_tabs) * len(REQUIRED_VERIFY_WIDTHS)
                )
            else:
                effective_tabs = list(exp_tabs)
                has_full_tabs = False

            pairs_raw = vs.get("coveredPairs") if "coveredPairs" in vs else (vs.get("pairs") if "pairs" in vs else vs.get("results"))
            parsed_pairs, pairs_has_bad = _parse_viewport_pairs(pairs_raw)
            req_tabs = effective_tabs if effective_tabs else tabs_tested
            if parsed_pairs is None or pairs_has_bad or not req_tabs:
                cartesian_ok = False
            else:
                expected_pairs = {(w, t) for w in REQUIRED_VERIFY_WIDTHS for t in req_tabs}
                cartesian_ok = expected_pairs.issubset(parsed_pairs)

            ok_vs = tot > 0 and pas == tot and has_required_widths and has_full_tabs and cartesian_ok
            check_codes["viewport_sweep"] = "PASS" if ok_vs else "FAIL"
        d1 = checks.get("mobileDay1Screen1")
        if isinstance(d1, dict):
            has_d1_fields = ("mapCollapsed" in d1) and ("itemCount" in d1)
            counts["day1_items"] = int(d1.get("itemCount") or 0)
            ok_d1 = has_d1_fields and bool(d1.get("mapCollapsed")) and (counts["day1_items"] == 0 or int(d1.get("firstItemTop") or 9999) < 560)
            check_codes["mobile_day1_screen1"] = "PASS" if ok_d1 else "FAIL"
        nav = checks.get("navFromCurrentLocation")
        if isinstance(nav, dict):
            has_nav_fields = isinstance(nav.get("badOrigin"), list) and isinstance(nav.get("badMissingOrEmpty"), list)
            for src_k, dst_k in (
                ("stopCardCount", "stop_cards"),
                ("stopPrimaryLinkCount", "stop_nav_links"),
                ("mealRowCount", "meal_rows"),
                ("hotspotLegCount", "hotspot_legs"),
                ("imapStopCount", "imap_stops"),
            ):
                if isinstance(nav.get(src_k), int):
                    counts[dst_k] = int(nav[src_k])
            bad_o = len(nav.get("badOrigin") or []) if isinstance(nav.get("badOrigin"), list) else 0
            bad_m = len(nav.get("badMissingOrEmpty") or []) if isinstance(nav.get("badMissingOrEmpty"), list) else 0
            bad_d = 0
            for dk in (
                "badHotspotTarget",
                "badHotspotDest",
                "badHotspotCoord",
                "badHotspotCoords",
                "badCoordParity",
                "badDestination",
                "badDest",
            ):
                if isinstance(nav.get(dk), list):
                    bad_d += len(nav[dk])
            counts["bad_origin_count"] = bad_o
            counts["bad_missing_nav_count"] = bad_m
            if bad_d:
                counts["bad_dest_count"] = bad_d
            modal_live = nav.get("hotspotModalLive")
            modal_ok = True
            if isinstance(modal_live, dict):
                modal_ok = bool(modal_live.get("open")) and bool(modal_live.get("href")) and (modal_live.get("matchesTarget") is not False)
            stop_cnt_ok = True
            if isinstance(nav.get("stopCardCount"), int) and isinstance(nav.get("stopPrimaryLinkCount"), int):
                if nav["stopCardCount"] > 0 and nav["stopPrimaryLinkCount"] != nav["stopCardCount"]:
                    stop_cnt_ok = False
            check_codes["nav_from_current_location"] = (
                "PASS" if (has_nav_fields and bad_o == 0 and bad_m == 0 and bad_d == 0 and modal_ok and stop_cnt_ok) else "FAIL"
            )
        ms = checks.get("mealSingleSelect")
        if isinstance(ms, dict):
            ok_ms = bool(ms.get("hasChoice")) and ms.get("visibleRows") == 1 and bool(ms.get("swapVisible"))
            after_cancel = ms.get("afterCancel")
            if isinstance(after_cancel, dict) and after_cancel.get("hasChoice") is True:
                ok_ms = False
            check_codes["meal_single_select"] = "PASS" if ok_ms else "FAIL"
        dg = checks.get("doneAutoGroup")
        if isinstance(dg, dict):
            counts["done_group_bars"] = int(dg.get("groupBarCount") or 0)
            counts["done_grouped_hidden"] = int(dg.get("groupedHiddenCount") or 0)
            check_codes["done_auto_group"] = "PASS" if (counts["done_group_bars"] >= 1 and counts["done_grouped_hidden"] >= 2) else "FAIL"
        dm = checks.get("darkModeToggle")
        if dm is not None:
            check_codes["dark_mode_toggle"] = "PASS" if dm == "dark" else "FAIL"
        om = checks.get("offlineMap")
        if isinstance(om, dict):
            counts["offline_map_markers"] = int(om.get("markers") or 0)
            counts["offline_map_polylines"] = int(om.get("polylines") or 0)
            bad_mc = len(om.get("badMapCardNav") or []) if isinstance(om.get("badMapCardNav"), list) else 0
            counts["bad_map_card_nav_count"] = bad_mc
            check_codes["offline_map"] = "PASS" if (bool(om.get("hasLeaflet")) and bad_mc == 0) else "FAIL"
        sh = checks.get("shopping")
        if isinstance(sh, dict):
            counts["shopping_cards"] = int(sh.get("cardCount") or 0)
            ok_sh = bool(sh.get("hasFinalTakehome")) and bool(sh.get("hasPosterImg")) and (not sh.get("hasPhotoBtn") or bool(sh.get("lightboxOpen")))
            check_codes["shopping"] = "PASS" if ok_sh else "FAIL"
        sf = checks.get("desktopShoppingFold")
        if isinstance(sf, dict):
            ok_sf = (not sf.get("hasCards")) or (int(sf.get("firstCardBottom") or 0) <= int(sf.get("viewportHeight") or 900) + 20)
            check_codes["desktop_shopping_fold"] = "PASS" if ok_sf else "FAIL"
        priv = checks.get("privacy")
        if isinstance(priv, dict):
            leak_cnt = 0
            for pk in ("leaks", "violations", "offenders", "badUrls", "textLeaks"):
                if isinstance(priv.get(pk), list):
                    leak_cnt += len(priv[pk])
            if isinstance(priv.get("leakCount"), int):
                leak_cnt = max(leak_cnt, int(priv["leakCount"]))
            counts["privacy_leaks"] = leak_cnt
            check_codes["privacy"] = "PASS" if (leak_cnt == 0 and priv.get("ok") is not False) else "FAIL"
    # P0-G: NEVER accept flat PASS dicts without structured `checks` evidence!
    # Missing/non-dict `checks` leaves `check_codes` empty so all mandatory checks fail closed.

    out_summary: dict[str, Any] = {
        "failure_count": failure_count,
        "check_codes": check_codes,
        "counts": counts,
    }
    if widths_tested:
        out_summary["widths_tested"] = widths_tested
    if tabs_tested:
        out_summary["tabs_tested"] = tabs_tested
    return out_summary


def record_verify_receipt_checked(
    trip_dir: Path,
    manifest_path: Path | None,
    html_path: Path,
    ok: bool,
    summary: dict[str, Any] | None = None,
    *,
    expected_manifest_sha256: str = "",
    expected_html_sha256: str = "",
    manifest_sha256: str | None = None,
    html_sha256: str | None = None,
    manifest_matched: bool | None = None,
    expected_source: dict[str, Any] | None = None,
    source_path: str | Path | None = None,
    check_source: bool | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Write a sanitized Verify Receipt bound to exact HTML, Build Manifest SHA-256, and trip source.

    Hashes HTML and Build Manifest ONCE and reuses the single verified snapshot for both
    manifest validation and receipt signing (eliminating double-read races). Enforces that
    every mandatory check code in ``REQUIRED_VERIFY_CHECK_CODES`` is explicitly present and
    ``PASS`` before signing ``ok=True``.
    """
    resolved_trip = Path(trip_dir).resolve()
    hpath = Path(html_path).resolve()
    rel_html = os.path.relpath(hpath, resolved_trip).replace("\\", "/")

    exp_m_sha = str(expected_manifest_sha256 or manifest_sha256 or "")
    exp_h_sha = str(expected_html_sha256 or html_sha256 or "")

    variant = "full"
    plan_dig = ""
    trip_id = ""
    manifest_rel = ""

    # P1 double-read race fix: hash HTML ONCE and reuse for both manifest match & receipt
    live_html_sha = ""
    live_html_size: int | None = None
    html_tab_ids: list[str] = []
    if hpath.is_file() and not _is_link_or_junction(hpath):
        if file_sha256 is _DEFAULT_FILE_SHA256:
            html_bytes = hpath.read_bytes()
            live_html_sha = hashlib.sha256(html_bytes).hexdigest()
            live_html_size = len(html_bytes)
            html_tab_ids = _extract_html_tab_ids(html_bytes)
        else:
            live_html_sha = file_sha256(hpath)
            html_bytes = hpath.read_bytes()
            live_html_size = len(html_bytes)
            html_tab_ids = _extract_html_tab_ids(html_bytes)

    manifest_sha = exp_m_sha
    recorded_html_sha = live_html_sha or exp_h_sha
    effective_manifest_matched = False
    effective_source_matched = False
    source_checked = False
    source_errors: list[str] = []
    recorded_source_digest = ""
    recorded_source_raw_sha = ""

    if manifest_path is not None and Path(manifest_path).is_file():
        mpath = Path(manifest_path).resolve()
        manifest_rel = os.path.relpath(mpath, resolved_trip).replace("\\", "/")
        manifest_bytes: bytes | None = None
        live_manifest_sha = ""
        mdata: dict[str, Any] | None = None
        try:
            manifest_bytes = mpath.read_bytes()
            live_manifest_sha = (
                hashlib.sha256(manifest_bytes).hexdigest()
                if file_sha256 is _DEFAULT_FILE_SHA256
                else file_sha256(mpath)
            )
            manifest_sha = live_manifest_sha
            parsed = json.loads(manifest_bytes.decode("utf-8-sig"))
            if isinstance(parsed, dict):
                mdata = parsed
                variant = _safe_variant(str(mdata.get("variant") or "full"))
                plan_dig = str(mdata.get("plan_digest") or "")
                trip_id = str(mdata.get("trip_id") or "")
        except Exception:
            pass
        m_ok, _, m_det = verify_build_manifest_match(
            mpath,
            hpath,
            precomputed_html_sha256=live_html_sha if live_html_sha else None,
            precomputed_html_size=live_html_size,
            precomputed_manifest_bytes=manifest_bytes,
            precomputed_manifest_sha256=live_manifest_sha or None,
        )
        sha_consistent = True
        if exp_m_sha and live_manifest_sha != exp_m_sha:
            sha_consistent = False
        if exp_h_sha and (
            not isinstance(m_det, dict)
            or m_det.get("actual_sha256") != exp_h_sha
            or m_det.get("expected_sha256") != exp_h_sha
        ):
            sha_consistent = False
        effective_manifest_matched = bool(m_ok and sha_consistent)
        if manifest_matched is not None:
            effective_manifest_matched = bool(effective_manifest_matched and manifest_matched)

        src_target: Path = Path(source_path) if source_path is not None else resolved_trip
        has_source_on_disk = (
            src_target.exists()
            if source_path is not None
            else any((resolved_trip / name).is_file() for name in TRIP_SOURCE_NAMES)
        )
        manifest_has_source = isinstance(mdata, dict) and isinstance(mdata.get("source"), dict)
        should_check_source = (
            bool(check_source)
            if check_source is not None
            else (expected_source is not None or manifest_has_source or has_source_on_disk)
        )
        if should_check_source:
            source_checked = True
            # P2: freeze source ONCE and reuse the same verified snapshot for both check & receipt
            try:
                live_src = freeze_source_digest(src_target)
            except SourceDigestError:
                live_src = None
            if live_src is None:
                source_errors = ["SOURCE_UNREADABLE"]
                if manifest_has_source and isinstance(mdata, dict):
                    recorded_source_digest = str(mdata["source"].get("data_digest") or "")
                    recorded_source_raw_sha = str(mdata["source"].get("raw_sha256") or "")
            else:
                source_errors = _compare_source_snapshot(live_src, mdata or {}, frozen=expected_source)
                recorded_source_digest = str(live_src.get("data_digest") or "")
                recorded_source_raw_sha = str(live_src.get("raw_sha256") or "")
            effective_source_matched = len(source_errors) == 0
        else:
            effective_source_matched = True

    sanitized = _sanitize_verify_summary(summary, expected_tab_ids=html_tab_ids)
    if source_checked:
        sanitized["check_codes"]["source_digest"] = "PASS" if effective_source_matched else "FAIL"
    else:
        sanitized["check_codes"]["source_digest"] = "FAIL"

    # P0-G1: require ALL mandatory check codes explicitly present and PASS (never vacuous PASS!)
    missing_or_failed = [
        code for code in REQUIRED_VERIFY_CHECK_CODES
        if sanitized["check_codes"].get(code) != "PASS"
    ]
    any_check_failed = any(v == "FAIL" for v in sanitized["check_codes"].values())
    has_raw_failures = int(sanitized.get("failure_count") or 0) > 0
    effective_ok = bool(
        ok
        and effective_manifest_matched
        and effective_source_matched
        and not missing_or_failed
        and not any_check_failed
        and not has_raw_failures
    )
    if missing_or_failed:
        sanitized["missing_or_failed_checks"] = missing_or_failed
        if sanitized["failure_count"] == 0:
            sanitized["failure_count"] = len(missing_or_failed)
    elif source_errors and sanitized["failure_count"] == 0:
        sanitized["failure_count"] = len(source_errors)
    elif any_check_failed and sanitized["failure_count"] == 0:
        sanitized["failure_count"] = sum(1 for v in sanitized["check_codes"].values() if v == "FAIL")

    payload = {
        "schema": 1,
        "kind": "verify_receipt",
        "ok": effective_ok,
        "trip_id": trip_id,
        "plan_digest": plan_dig,
        "variant": variant,
        "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "html_rel": rel_html,
        "html_sha256": recorded_html_sha,
        "manifest_rel": manifest_rel,
        "manifest_sha256": manifest_sha,
        "manifest_matched": effective_manifest_matched,
        "source_matched": effective_source_matched,
        "source_data_digest": recorded_source_digest,
        "source_raw_sha256": recorded_source_raw_sha,
        "summary": sanitized,
    }
    target = verify_receipt_path(resolved_trip, variant)
    _atomic_write_json(target, payload, trip_dir=resolved_trip)
    return target, payload


def record_verify_receipt(
    trip_dir: Path,
    manifest_path: Path | None,
    html_path: Path,
    ok: bool,
    summary: dict[str, Any] | None = None,
    *,
    expected_manifest_sha256: str = "",
    expected_html_sha256: str = "",
    manifest_sha256: str | None = None,
    html_sha256: str | None = None,
    manifest_matched: bool | None = None,
    expected_source: dict[str, Any] | None = None,
    source_path: str | Path | None = None,
    check_source: bool | None = None,
) -> Path:
    """Backward-compatible wrapper returning only the written Verify Receipt path."""
    target, _ = record_verify_receipt_checked(
        trip_dir,
        manifest_path,
        html_path,
        ok,
        summary,
        expected_manifest_sha256=expected_manifest_sha256,
        expected_html_sha256=expected_html_sha256,
        manifest_sha256=manifest_sha256,
        html_sha256=html_sha256,
        manifest_matched=manifest_matched,
        expected_source=expected_source,
        source_path=source_path,
        check_source=check_source,
    )
    return target
