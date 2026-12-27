"""Trip v1/v2/v3 data loader, normalizer (stable IDs, flights, TBD dates), palette resolver, and ID migration."""
from __future__ import annotations

from contextlib import contextmanager
import copy
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterator

from boundary import PROJECT_ROOT, assert_trip_asset, assert_trip_file
from geo_nav import normalize_to_wgs84
from io_primitives import CorruptStateError, atomic_write_text, file_write_lock
from trip_identity import resolve_trip_identity

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
PALETTES_FILE = ASSETS_DIR / "theme-palettes.json"
LOCAL_PALETTES_FILENAME = "theme-palettes.local.json"
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_PALETTE_COLOR_KEYS: tuple[str, ...] = (
    "paper",
    "surface",
    "surface_soft",
    "ink",
    "ink_soft",
    "muted",
    "hairline",
    "primary",
    "accent",
    "accent_soft",
    "badge_bg",
)

_WEEKDAYS_ZH = "一二三四五六日"


def _is_valid_hex_color(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_COLOR_RE.fullmatch(value.strip()))


def sanitize_theme_override(
    raw_override: Any,
    *,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Validate and extract safe per-trip ``theme_override`` palette fields without blocking."""
    if raw_override is None:
        return {}
    if not isinstance(raw_override, dict):
        if warnings is not None:
            warnings.append("theme_override 必须为对象（dict），已忽略。")
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in raw_override.items():
        ks = str(k)
        if ks in _PALETTE_COLOR_KEYS:
            if _is_valid_hex_color(v):
                cleaned[ks] = str(v).strip()
            elif warnings is not None:
                warnings.append(f"theme_override.{ks}={v!r} 不是合法 Hex 颜色（如 #1A4D3E），已忽略。")
        elif ks == "day_colors":
            if isinstance(v, list) and v:
                valid_cols = [str(c).strip() for c in v if _is_valid_hex_color(c)]
                if valid_cols:
                    cleaned["day_colors"] = valid_cols
                if len(valid_cols) != len(v) and warnings is not None:
                    warnings.append("theme_override.day_colors 含无效颜色值，已跳过无效项。")
            elif warnings is not None:
                warnings.append("theme_override.day_colors 必须为非空 Hex 颜色数组，已忽略。")
        elif ks == "label":
            if isinstance(v, str) and v.strip():
                cleaned["label"] = v.strip()
        elif warnings is not None:
            warnings.append(f"theme_override 含未识别字段 {ks!r}，已忽略。")
    return cleaned


def load_palettes(
    workspace_root: Path | None = None,
    *,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """Load built-in palettes from ``assets/theme-palettes.json`` merged with optional local overrides."""
    base = json.loads(PALETTES_FILE.read_text(encoding="utf-8"))
    palettes = {pid: dict(spec) for pid, spec in (base.get("palettes") or {}).items() if isinstance(spec, dict)}
    default_id = str(base.get("default") or "editorial")
    fallback_spec = dict(palettes.get(default_id) or next(iter(palettes.values()), {}))

    root = Path(workspace_root) if workspace_root is not None else PROJECT_ROOT
    local_file = root / LOCAL_PALETTES_FILENAME
    if local_file.is_file():
        try:
            raw_local = json.loads(local_file.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            if warnings is not None:
                warnings.append(f"本地主题扩展 {LOCAL_PALETTES_FILENAME} 解析失败（已回退内置主题）：{exc}")
            raw_local = None
        if isinstance(raw_local, dict):
            raw_map = raw_local.get("palettes") if isinstance(raw_local.get("palettes"), dict) else raw_local
            for raw_pid, raw_spec in raw_map.items():
                pid = str(raw_pid or "").strip()
                if not pid or pid == "default" or not isinstance(raw_spec, dict):
                    continue
                # Case-insensitive identity: a local ``Editorial`` overrides the built-in ``editorial``.
                same_key = next((k for k in palettes if k.casefold() == pid.casefold()), None)
                base_spec = palettes.pop(same_key) if same_key is not None else None
                if same_key is not None and same_key == default_id:
                    default_id = pid
                merged = dict(base_spec or fallback_spec)
                ov_warns: list[str] = []
                safe_fields = sanitize_theme_override(
                    {k: v for k, v in raw_spec.items() if k != "keywords"},
                    warnings=ov_warns,
                )
                if ov_warns and warnings is not None:
                    for w in ov_warns:
                        warnings.append(f"{LOCAL_PALETTES_FILENAME}[{pid}]: {w}")
                merged.update(safe_fields)
                if isinstance(raw_spec.get("keywords"), list):
                    kws = [str(kw).strip() for kw in raw_spec["keywords"] if isinstance(kw, str) and kw.strip()]
                    if kws:
                        merged["keywords"] = kws
                merged["_custom"] = True
                palettes[pid] = merged
            loc_def = raw_local.get("default")
            if isinstance(loc_def, str) and loc_def.strip():
                def_key = next((k for k in palettes if k.casefold() == loc_def.strip().casefold()), None)
                if def_key is not None:
                    default_id = def_key
        elif raw_local is not None and warnings is not None:
            warnings.append(f"本地主题扩展 {LOCAL_PALETTES_FILENAME} 根节点须为对象（已回退内置主题）。")

    return {"default": default_id, "palettes": palettes}


def resolve_palette(trip: dict[str, Any], *, workspace_root: Path | None = None) -> dict[str, Any]:
    data = load_palettes(workspace_root=workspace_root)
    palettes = data["palettes"]
    requested = str(trip.get("theme") or "").strip().casefold()
    chosen: dict[str, Any] | None = None
    if requested:
        for pid, spec in palettes.items():
            if pid.casefold() == requested:
                chosen = {**spec, "id": pid}
                break

    if chosen is None:
        haystack = " ".join(
            str(x or "")
            for x in (
                trip.get("title"),
                trip.get("subtitle"),
                trip.get("destination"),
                trip.get("region"),
                *(d.get("city") for d in trip.get("days") or [] if isinstance(d, dict)),
                *(d.get("local") for d in trip.get("days") or [] if isinstance(d, dict)),
            )
        ).lower()
        for pid, spec in palettes.items():
            if any(kw.lower() in haystack for kw in spec.get("keywords", [])):
                chosen = dict(spec)
                chosen["id"] = pid
                break
    if chosen is None:
        default_id = data.get("default", "editorial")
        chosen = dict(palettes[default_id])
        chosen["id"] = default_id

    override = sanitize_theme_override(trip.get("theme_override"))
    if override:
        chosen = dict(chosen)
        chosen.update(override)
        chosen["_override"] = override
    return chosen


def parse_day_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text or re.fullmatch(r"(?i)tbd|d\d+|day\s*\d+|第\s*\d+\s*天", text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def format_day_date(day: dict[str, Any], index: int, *, short: bool = False) -> str:
    parsed = parse_day_date(day.get("date"))
    if parsed:
        if short:
            return f"{parsed.month:02d}.{parsed.day:02d}"
        return f"{parsed.year}年{parsed.month}月{parsed.day}日 · 周{_WEEKDAYS_ZH[parsed.weekday()]}"
    raw = str(day.get("date") or "").strip()
    if raw and raw.upper() != "TBD":
        return raw if not short else raw[:8]
    return f"D{index}" if short else f"Day {index}（日期待定）"


def day_weekday_index(day: dict[str, Any]) -> int | None:
    parsed = parse_day_date(day.get("date"))
    return parsed.weekday() if parsed else None


class _NormalizedDay(dict[str, Any]):
    """Keep scalar city provenance out of JSON while allowing historical v3 digest compatibility."""

    def __init__(self, day: dict[str, Any]) -> None:
        super().__init__(day)
        raw_city = day.get("city")
        if hasattr(day, "_raw_city"):
            self._raw_city = day._raw_city
        elif isinstance(raw_city, (int, float)) and not isinstance(raw_city, bool):
            self._raw_city = raw_city
        else:
            self._raw_city = None


class _NormalizedStop(dict[str, Any]):
    """Keep ID and scalar name provenance out of JSON, public exports and historical render digests."""

    def __init__(self, stop: dict[str, Any]) -> None:
        super().__init__(stop)
        supplied = str(stop.get("stop_id") or stop.get("id") or "").strip()
        self._explicit_stop_id = bool(self.pop("_explicit_stop_id", supplied))
        raw_name = stop.get("name")
        if hasattr(stop, "_raw_name"):
            self._raw_name = stop._raw_name
        elif isinstance(raw_name, (int, float)) and not isinstance(raw_name, bool):
            self._raw_name = raw_name
        else:
            self._raw_name = None


def normalize_trip(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a pure read-only normalized v2/v3 trip dict backward-compatible with legacy 行程.json.

    Never writes to disk and never invents random UUIDs per read.
    """
    if not isinstance(raw, dict):
        raise ValueError("行程 JSON 顶层必须是对象。")
    trip = copy.deepcopy(raw)  # Preserve stop ID provenance when normalizing twice.
    trip.setdefault("schema_version", 2)
    trip.setdefault("revision", "v1")
    trip.setdefault("art_tier", "curated")
    trip.setdefault("options", [])
    trip.setdefault("hotels", [])
    trip.setdefault("stays", [])
    trip.setdefault("bookings", [])
    trip.setdefault("flights", [])
    trip.setdefault("checklist", [])
    trip.setdefault("assumptions", [])
    trip.setdefault("sources", [])

    days = trip.get("days")
    if not isinstance(days, list):
        trip["days"] = []
        days = trip["days"]

    for day_idx, day in enumerate(days, 1):
        if not isinstance(day, dict):
            continue
        if not isinstance(day, _NormalizedDay):
            day = _NormalizedDay(day)
            days[day_idx - 1] = day
        raw_city = day.get("city")
        if isinstance(raw_city, (int, float)) and not isinstance(raw_city, bool):
            day["city"] = str(raw_city)
        day.setdefault("day_id", f"d{day_idx}")
        if not day.get("date"):
            day["date"] = f"D{day_idx}"
        day["is_tbd_date"] = parse_day_date(day.get("date")) is None
        day.setdefault("alternatives", [])
        day.setdefault("notes", [])
        day.setdefault("stops", [])

        stops = day.get("stops") or []
        stop_id_to_idx: dict[str, int] = {}
        for s_idx, stop in enumerate(stops, 1):
            if not isinstance(stop, dict):
                continue
            normalized = isinstance(stop, _NormalizedStop)
            if not normalized:
                stop = _NormalizedStop(stop)
                stops[s_idx - 1] = stop
            raw_sname = stop.get("name")
            if isinstance(raw_sname, (int, float)) and not isinstance(raw_sname, bool):
                stop["name"] = str(raw_sname)
            sid = str(stop.get("stop_id") or stop.get("id") or f"d{day_idx}-s{s_idx:02d}").strip()
            stop["stop_id"] = sid
            stop["_index"] = s_idx
            stop_id_to_idx[sid] = s_idx
            crs = str(stop.get("coord_system") or trip.get("coord_system") or "wgs84").strip().lower()
            stop["coord_system"] = crs
            if normalized and "raw_lat" in stop and "raw_lon" in stop:
                continue  # Already converted to WGS84 on the first pass.
            lat, lon = stop.get("lat"), stop.get("lon")
            if isinstance(lat, (int, float)) and not isinstance(lat, bool) and isinstance(lon, (int, float)) and not isinstance(lon, bool):
                if abs(lat) <= 90 and abs(lon) <= 180:
                    w_lat, w_lon = normalize_to_wgs84(float(lat), float(lon), crs)
                    stop["raw_lat"], stop["raw_lon"] = float(lat), float(lon)
                    stop["lat"], stop["lon"] = round(w_lat, 7), round(w_lon, 7)

        # Allow route_legs to reference either stable stop_id or 1-based integers
        # Preserve any disagreement between from_stop_id/to_stop_id and from/to so validator.py catches it.
        for leg in day.get("route_legs") or []:
            if not isinstance(leg, dict):
                continue
            for id_key, idx_key in (("from_stop_id", "from"), ("to_stop_id", "to")):
                sid_val = leg.get(id_key)
                raw_idx = leg.get(idx_key)
                if sid_val is not None and str(sid_val).strip():
                    sid_str = str(sid_val).strip()
                    leg[id_key] = sid_str
                    if isinstance(raw_idx, str) and raw_idx.strip() and raw_idx.strip() != sid_str:
                        leg.setdefault("_ref_disagreements", []).append((id_key, sid_str, idx_key, raw_idx.strip()))
                    elif sid_str in stop_id_to_idx:
                        if raw_idx is None or raw_idx == "":
                            leg[idx_key] = stop_id_to_idx[sid_str]
                        elif isinstance(raw_idx, str) and raw_idx.strip() == sid_str:
                            leg[idx_key] = stop_id_to_idx[sid_str]
                elif isinstance(raw_idx, str) and raw_idx in stop_id_to_idx:
                    leg[id_key] = raw_idx
                    leg[idx_key] = stop_id_to_idx[raw_idx]
            if isinstance(leg.get("from"), int) and isinstance(leg.get("to"), int):
                leg.setdefault("leg_id", f"{day['day_id']}-s{leg['from']:02d}__s{leg['to']:02d}")

        # Allow bottom_groups points & anchors to reference stop_id or 1-based integers
        for grp in day.get("bottom_groups") or []:
            if not isinstance(grp, dict):
                continue
            if isinstance(grp.get("points"), list):
                resolved_pts = []
                for p in grp["points"]:
                    if isinstance(p, str) and p in stop_id_to_idx:
                        resolved_pts.append(stop_id_to_idx[p])
                    else:
                        resolved_pts.append(p)
                grp["points"] = resolved_pts
            if isinstance(grp.get("anchors"), list):
                resolved_anc = []
                for a in grp["anchors"]:
                    if isinstance(a, str) and a in stop_id_to_idx:
                        resolved_anc.append(stop_id_to_idx[a])
                    elif isinstance(a, dict) and isinstance(a.get("stop"), str) and a["stop"] in stop_id_to_idx:
                        resolved_anc.append(dict(a, stop=stop_id_to_idx[a["stop"]]))
                    else:
                        resolved_anc.append(a)
                grp["anchors"] = resolved_anc

        # Allow stop link_from / rejoin to reference stop_id
        for stop in stops:
            if not isinstance(stop, dict):
                continue
            for ref_key in ("link_from", "rejoin"):
                val = stop.get(ref_key)
                if isinstance(val, str) and val in stop_id_to_idx:
                    stop[f"{ref_key}_stop_id"] = val
                    stop[ref_key] = stop_id_to_idx[val]

    trip["_palette"] = resolve_palette(trip)
    return trip


def day_stay(trip: dict[str, Any], day: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve the structured stay record for a day via stay_id or matching local night."""
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict)]
    if not stays:
        return None
    sid = day.get("stay_id")
    if sid:
        return next((s for s in stays if s.get("id") == sid), None)
    d_str = str(day.get("date") or "")
    if d_str:
        return next((s for s in stays if d_str in (s.get("nights") or [])), None)
    return None


def stop_bookings(trip: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    from stop_policy import stop_booking_refs

    ids = stop_booking_refs(item)
    if not ids:
        return []
    by_id: dict[str, dict[str, Any]] = {}
    for b in trip.get("bookings") or []:
        if not isinstance(b, dict):
            continue
        for k in (b.get("id"), b.get("booking_id")):
            ks = str(k or "").strip()
            if ks:
                by_id[ks] = b
    return [by_id[k] for k in ids if k in by_id]


def collect_pending_assumptions(trip: dict[str, Any]) -> list[dict[str, str]]:
    """Aggregate all explicit assumptions & unverified items so they propagate to every deliverable."""
    from stop_policy import is_en_lang

    en = is_en_lang(trip)
    default_status = "Verify with official source before departure" if en else "待出行前官方复核"
    default_scope = "Whole Trip" if en else "全程"
    items: list[dict[str, str]] = []
    for raw in trip.get("assumptions") or []:
        if isinstance(raw, str) and raw.strip():
            items.append({"item": raw.strip(), "status": default_status, "fallback": "", "scope": default_scope})
        elif isinstance(raw, dict):
            items.append({
                "item": str(raw.get("item") or raw.get("title") or "").strip(),
                "status": str(raw.get("status") or default_status).strip(),
                "fallback": str(raw.get("fallback") or raw.get("plan_b") or "").strip(),
                "deadline": str(raw.get("deadline") or raw.get("recheck_by") or "").strip(),
                "scope": str(raw.get("scope") or default_scope).strip(),
            })

    for day_idx, day in enumerate(trip.get("days") or [], 1):
        day_label = f"Day {day_idx} · {day.get('city', '')}"
        if day.get("is_tbd_date"):
            items.append({
                "item": (
                    f"{day_label} has no fixed calendar date yet; closed-day and ticket-release checks are deferred"
                    if en
                    else f"{day_label} 尚未确定具体出发日期，闭馆日与放票节点暂跳过自动校验"
                ),
                "status": "Date TBD" if en else "日期待定",
                "fallback": (
                    "Re-run validate and verify weekday closures once travel dates are locked"
                    if en
                    else "定档日期后请重跑 validate 并复核星期闭馆规则"
                ),
                "scope": day_label,
            })
        for stop in day.get("stops") or []:
            st = str(stop.get("status") or "")
            if any(k in st for k in ("待核实", "待确认", "未定", "待官方", "待定", "假设")):
                items.append({
                    "item": f"{stop.get('name')}：{st}",
                    "status": default_status,
                    "fallback": str(stop.get("fallback") or ""),
                    "scope": day_label,
                })
    # Deduplicate by (scope, item)
    seen = set()
    unique = []
    for row in items:
        key = (row.get("scope", ""), row.get("item", ""))
        if row.get("item") and key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def load_basemap_json(trip_dir: Path, ref: str) -> Any:
    """Expand a trip-relative basemap reference for rendering or cache inventory."""
    path = assert_trip_asset(trip_dir, ref)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def make_art_loader(
    trip_dir: Path,
    *,
    allow_cache: bool = False,
    media_quality: str = "original",
    use_cache: bool = True,
):
    """Build a memoized art/image data-URI loader scoped to a specific media_quality tier."""
    images: dict[str, str] = {}

    def art(item: dict[str, Any]) -> str:
        if not isinstance(item, dict):
            return ""
        name = item.get("art") or item.get("image")
        if not name:
            return ""
        if name not in images:
            from handbook_media import encode_art_data_uri

            asset_path = assert_trip_asset(trip_dir, str(name))
            images[name] = encode_art_data_uri(
                asset_path,
                trip_dir=trip_dir,
                allow_cache=allow_cache,
                media_quality=media_quality,
                use_cache=use_cache,
                write_cache=use_cache,
            )
        return images[name]

    return art


def load_trip_with_context(
    trip_path: str | Path,
    *,
    allow_cache: bool = False,
    media_quality: str = "original",
    use_cache: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Load, boundary-check, normalize trip JSON, and build media/asset context."""
    resolved = assert_trip_file(trip_path, allow_cache=allow_cache)
    raw_bytes = resolved.read_bytes()
    raw = json.loads(raw_bytes.decode("utf-8-sig"))
    trip = normalize_trip(raw)  # deep copy: `raw` (the on-disk source) is never mutated below
    trip_dir = resolved.parent
    art = make_art_loader(
        trip_dir,
        allow_cache=allow_cache,
        media_quality=media_quality,
        use_cache=use_cache,
    )

    # Render-time expansion of `days[].basemap` asset JSON happens on the normalized COPY only;
    # the original relative reference is preserved in `basemap_ref` and the on-disk source
    # (raw bytes / parsed raw dict) is untouched so source digests can be frozen beforehand.
    for day in trip.get("days") or []:
        if isinstance(day, dict) and isinstance(day.get("basemap"), str) and day["basemap"]:
            ref = day["basemap"]
            day["basemap_ref"] = ref
            day["basemap"] = load_basemap_json(trip_dir, ref)

    ctx = {
        "art": art,
        "stop_art": art,
        "trip_dir": trip_dir,
        "palette": trip["_palette"],
        "media_quality": media_quality,
        "use_cache": use_cache,
        # Frozen BEFORE any render-time mutation (basemap expansion, art_tier/revision overrides).
        "source_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "source_raw": copy.deepcopy(raw),
    }
    return trip, ctx, resolved


class PendingOperationError(RuntimeError):
    """Raised when a trip.json write is blocked by an unrecovered / unreadable private/.ops/ journal."""


class CorruptOperationError(PendingOperationError, CorruptStateError):
    """A ``private/.ops/*.json`` journal is unreadable, not a JSON object, or has an unknown
    schema/version.  The journal is kept byte-for-byte in place and every further trip.json
    write is blocked until a human inspects it (never skipped, never deleted).

    Catchable both as ``PendingOperationError`` and as ``io_primitives.CorruptStateError``.
    """


# Journal schemas this code base knows how to recover.  Any other ``schema`` value (other name
# or other version) blocks writes.  New journal producers must be registered here.
KNOWN_OP_SCHEMAS: frozenset[str] = frozenset({
    "travel.booking_import_op/v1",  # booking_import.OP_SCHEMA
    "solo-ledger-op/v1",            # ledger.LEDGER_OP_SCHEMA
    "travel.home_pack_op/v1",       # home_pack.HOME_PACK_OP_SCHEMA
})


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
    except OSError:
        return False
    return False


def scan_ops_journals(trip_dir: str | Path) -> dict[str, list[dict[str, str]]]:
    """Read-only scan of ``<trip>/private/.ops/*.json``; never modifies or deletes anything.

    Returns ``{"pending": [...], "corrupt": [...], "unknown": [...], "unsafe": [...]}`` where each
    entry is ``{"operation_id", "file", "reason"}``:

    * ``pending``  -- known schema with ``status == "pending"`` (needs crash recovery first);
    * ``corrupt``  -- unreadable / undecodable / invalid JSON / root not an object;
    * ``unknown``  -- missing schema, or schema name/version not in ``KNOWN_OP_SCHEMAS``;
    * ``unsafe``   -- ``private`` or ``private/.ops`` is a link/junction or escapes the trip.

    Known schemas in a terminal status (``committed`` ...) are fine and not reported.
    """
    out: dict[str, list[dict[str, str]]] = {"pending": [], "corrupt": [], "unknown": [], "unsafe": []}
    trip_dir = Path(trip_dir)
    private_dir = trip_dir / "private"
    ops_dir = private_dir / ".ops"
    for cand in (private_dir, ops_dir):
        if _is_link_or_junction(cand):
            out["unsafe"].append({"operation_id": cand.name, "file": cand.name, "reason": "link_or_junction"})
            return out
    if not ops_dir.exists():
        return out
    if not ops_dir.is_dir():
        out["unsafe"].append({"operation_id": ".ops", "file": ".ops", "reason": "not_a_directory"})
        return out
    resolved_trip = Path(os.path.realpath(str(trip_dir)))
    resolved_ops = Path(os.path.realpath(str(ops_dir)))
    try:
        resolved_ops.relative_to(resolved_trip / "private")
    except ValueError:
        out["unsafe"].append({"operation_id": ".ops", "file": ".ops", "reason": "escapes_trip_private"})
        return out
    for path in sorted(ops_dir.glob("*.json")):
        if path.is_dir():
            out["corrupt"].append({"operation_id": path.stem, "file": path.name, "reason": "is_directory"})
            continue
        try:
            text = path.read_bytes().decode("utf-8-sig")
            doc = json.loads(text)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            out["corrupt"].append({"operation_id": path.stem, "file": path.name, "reason": type(exc).__name__})
            continue
        if not isinstance(doc, dict):
            out["corrupt"].append({"operation_id": path.stem, "file": path.name, "reason": "root_not_object"})
            continue
        op_id = str(doc.get("operation_id") or path.stem)
        schema = doc.get("schema")
        if not isinstance(schema, str) or schema not in KNOWN_OP_SCHEMAS:
            out["unknown"].append({"operation_id": op_id, "file": path.name, "reason": f"schema={schema!r}"})
            continue
        ver = doc.get("version")
        if ver is not None and (isinstance(ver, bool) or ver != 1):
            out["unknown"].append({"operation_id": op_id, "file": path.name, "reason": f"version={ver!r}"})
            continue
        sver = doc.get("schema_version")
        if sver is not None and (isinstance(sver, bool) or sver != 1):
            out["unknown"].append({"operation_id": op_id, "file": path.name, "reason": f"schema_version={sver!r}"})
            continue
        status = str(doc.get("status") or "").strip().lower()
        if status == "pending":
            out["pending"].append({"operation_id": op_id, "file": path.name, "reason": "pending"})
        elif status not in ("committed", "aborted"):
            out["unknown"].append({"operation_id": op_id, "file": path.name, "reason": f"status={status!r}"})
    return out


def _find_pending_ops(trip_dir: Path) -> list[str]:
    """Operation IDs that block trip.json writes (pending + corrupt + unknown + unsafe)."""
    scan = scan_ops_journals(trip_dir)
    return [row["operation_id"] for key in ("pending", "corrupt", "unknown", "unsafe") for row in scan[key]]


def assert_no_pending_ops(trip_dir: str | Path, *, action: str = "修改 trip.json") -> None:
    """Raise if any journal under ``private/.ops`` blocks writes (call while holding ``trip_write_lock``).

    * corrupt / unknown-schema / unsafe ops dir -> ``CorruptOperationError`` (file kept in place);
    * known pending journal -> ``PendingOperationError`` (run crash recovery first).
    """
    scan = scan_ops_journals(trip_dir)
    bad = scan["corrupt"] + scan["unknown"] + scan["unsafe"]
    if bad:
        names = ", ".join(f"{r['file']}（{r['reason']}）" for r in bad)
        raise CorruptOperationError(
            f"private/.ops 中存在损坏或未知版本的事务日志：{names}；已原样保留并拒绝{action}（pending 恢复前请人工检查该文件）。",
            reason="corrupt_or_unknown_op",
        )
    if scan["pending"]:
        ids = ", ".join(r["operation_id"] for r in scan["pending"])
        raise PendingOperationError(
            f"检测到未恢复的待提交事务（pending: {ids}），已拒绝{action}；"
            "请先执行崩溃恢复（recover_pending_booking_ops / 重跑未完成导入）后再试。"
        )


@contextmanager
def trip_write_lock(
    trip_dir: Path,
    *,
    timeout: float = 10.0,
    _already_locked: bool = False,
) -> Iterator[Path]:
    """Acquire the OS-level exclusive per-trip file lock (``<trip>/.trip.lock``).

    Thin wrapper over ``io_primitives.file_write_lock``: kernel lock (``msvcrt.locking`` /
    ``fcntl.flock``) on a FIXED gitignored lock file that is never unlinked, auto-released by
    the kernel when a holder is hard-killed.  Re-entrant in the same thread (nested
    ``trip_write_lock`` on the same trip yields immediately); ``_already_locked=True`` mirrors
    the explicit guard used by ``ledger`` / ``booking_import``.  Times out with ``TimeoutError``
    (``io_primitives.LockTimeoutError``).
    """
    trip_dir = Path(trip_dir)
    if not trip_dir.is_dir():
        raise FileNotFoundError(f"找不到行程目录：{trip_dir.name}")
    with file_write_lock(trip_dir / ".trip.lock", timeout_s=timeout, _already_locked=_already_locked) as lock_path:
        yield lock_path


def _atomic_write_text(path: Path, text: str) -> None:
    atomic_write_text(path, text, newline="\n")


def _unique_id(base: str, used: set[str]) -> str:
    cand = base
    n = 2
    while cand in used:
        cand = f"{base}-{n}"
        n += 1
    used.add(cand)
    return cand


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def migrate_trip_ids(
    trip_path: str | Path,
    *,
    dry_run: bool = True,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Idempotently patch raw trip JSON with persistent v3 stable IDs and legacy_key_map.

    IMPORTANT: Patches ONLY raw JSON and NEVER writes back normalized WGS-84-converted
    `gcj02` coordinates or alters human `revision` strings. Running twice consecutively
    produces byte-identical output with zero coordinate, ID, or leg-reference drift.
    """
    resolved = assert_trip_file(trip_path, allow_cache=allow_cache)
    trip_dir = resolved.parent

    def _run_patch() -> dict[str, Any]:
        raw_text = resolved.read_text(encoding="utf-8-sig")
        raw = json.loads(raw_text)
        if not isinstance(raw, dict):
            raise ValueError("行程 JSON 顶层必须是对象。")

        before_sha = _sha256_text(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        patched = copy.deepcopy(raw)
        assigned: dict[str, Any] = {
            "trip_id": None,
            "days": [],
            "stops": [],
            "meals": [],
            "meal_picks": [],
            "stays": [],
            "bookings": [],
            "flights": [],
            "shopping_items": [],
            "route_legs": [],
        }

        # 1. schema_version (upgrade < 3 -> 3; keep >= 3)
        cur_sv = patched.get("schema_version")
        if not isinstance(cur_sv, int) or isinstance(cur_sv, bool) or cur_sv < 3:
            patched["schema_version"] = 3

        # 2. Persistent deterministic trip_id (preserve existing non-empty value)
        prior_identity = resolve_trip_identity(raw, trip_dir)
        existing_tid = str(patched.get("trip_id") or "").strip()
        days_list = patched.get("days") if isinstance(patched.get("days"), list) else []
        first_date = str(days_list[0].get("date") or "") if days_list and isinstance(days_list[0], dict) else ""
        if not existing_tid:
            seed = f"{trip_dir.name}|{patched.get('title', '')}|{first_date}|{len(days_list)}"
            new_tid = "trp_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
            patched["trip_id"] = new_tid
            assigned["trip_id"] = new_tid
            # Record the prior identity (``t-<sha10>`` derived by trip_identity for legacy
            # trips) in ``legacy_trip_ids`` so old phone ledger drafts stay importable while
            # cross-trip merges remain strictly refused.
            legacy_list = list(prior_identity.legacy_ids)
            if prior_identity.source == "derived_legacy" and prior_identity.trip_id != new_tid:
                if prior_identity.trip_id not in legacy_list:
                    legacy_list.append(prior_identity.trip_id)
                    assigned["legacy_trip_ids"] = [prior_identity.trip_id]
            if legacy_list:
                patched["legacy_trip_ids"] = legacy_list
        else:
            patched["trip_id"] = existing_tid

        # 3. Preserve/create legacy_key_map (never overwrite existing old_title_prefix)
        lmap = patched.get("legacy_key_map")
        if not isinstance(lmap, dict):
            lmap = {}
            patched["legacy_key_map"] = lmap
        if not lmap.get("old_title_prefix"):
            old_prefix = str(raw.get("title") or "trip")[:24]
            lmap["old_title_prefix"] = old_prefix
        if not lmap.get("old_storage_key"):
            lmap["old_storage_key"] = "travel-chk-" + str(lmap["old_title_prefix"])[:24]
        stops_lmap = lmap.setdefault("stops", {}) if isinstance(lmap.get("stops"), dict) else {}
        meals_lmap = lmap.setdefault("meals", {}) if isinstance(lmap.get("meals"), dict) else {}
        picks_lmap = lmap.setdefault("meal_picks", {}) if isinstance(lmap.get("meal_picks"), dict) else {}
        shop_lmap = lmap.setdefault("shopping", {}) if isinstance(lmap.get("shopping"), dict) else {}
        lmap["stops"] = stops_lmap
        lmap["meals"] = meals_lmap
        lmap["meal_picks"] = picks_lmap
        lmap["shopping"] = shop_lmap

        # 4. Days, stops, meals, picks, route_legs
        used_day_ids: set[str] = {
            str(d.get("day_id")).strip()
            for d in days_list
            if isinstance(d, dict) and str(d.get("day_id") or "").strip()
        }
        for d_idx, day in enumerate(days_list, 1):
            if not isinstance(day, dict):
                continue
            did = str(day.get("day_id") or "").strip()
            if not did:
                did = _unique_id(f"d{d_idx}", used_day_ids)
                day["day_id"] = did
                assigned["days"].append(did)

            stops = day.get("stops") if isinstance(day.get("stops"), list) else []
            used_stop_ids: set[str] = {
                str(s.get("stop_id") or s.get("id")).strip()
                for s in stops
                if isinstance(s, dict) and str(s.get("stop_id") or s.get("id") or "").strip()
            }
            idx_to_sid: dict[int, str] = {}
            sid_to_idx: dict[str, int] = {}
            for s_idx, stop in enumerate(stops, 1):
                if not isinstance(stop, dict):
                    continue
                sid = str(stop.get("stop_id") or "").strip()
                if not sid:
                    legacy_id = str(stop.get("id") or "").strip()
                    if legacy_id:
                        sid = legacy_id
                    else:
                        sid = _unique_id(f"{did}-s{s_idx:02d}", used_stop_ids)
                    stop["stop_id"] = sid
                    assigned["stops"].append(sid)
                idx_to_sid[s_idx] = sid
                sid_to_idx[sid] = s_idx
                pos_key = f"d{d_idx}-s{s_idx:02d}"
                if pos_key not in stops_lmap:
                    stops_lmap[pos_key] = sid

            meals = day.get("meals") if isinstance(day.get("meals"), list) else []
            used_meal_ids: set[str] = {
                str(m.get("meal_id")).strip()
                for m in meals
                if isinstance(m, dict) and str(m.get("meal_id") or "").strip()
            }
            for m_idx, meal in enumerate(meals, 1):
                if not isinstance(meal, dict):
                    continue
                mid = str(meal.get("meal_id") or "").strip()
                if not mid:
                    mid = _unique_id(f"{did}-m{m_idx:02d}", used_meal_ids)
                    meal["meal_id"] = mid
                    assigned["meals"].append(mid)
                m_pos_key = f"d{d_idx}-m{m_idx:02d}"
                if m_pos_key not in meals_lmap:
                    meals_lmap[m_pos_key] = mid

                picks = meal.get("picks") if isinstance(meal.get("picks"), list) else []
                used_cand_ids: set[str] = {
                    str(pk.get("cand_id")).strip()
                    for pk in picks
                    if isinstance(pk, dict) and str(pk.get("cand_id") or "").strip()
                }
                for p_idx, pk in enumerate(picks):
                    if not isinstance(pk, dict):
                        continue
                    cid = str(pk.get("cand_id") or "").strip()
                    if not cid:
                        cid = _unique_id(f"{mid}-p{p_idx + 1:02d}", used_cand_ids)
                        pk["cand_id"] = cid
                        assigned["meal_picks"].append(cid)
                    pk_pos = f"{mid}:{p_idx}"
                    if pk_pos not in picks_lmap:
                        picks_lmap[pk_pos] = cid

            legs = day.get("route_legs") if isinstance(day.get("route_legs"), list) else []
            used_leg_ids: set[str] = {
                str(rl.get("leg_id")).strip()
                for rl in legs
                if isinstance(rl, dict) and str(rl.get("leg_id") or "").strip()
            }
            for l_idx, leg in enumerate(legs, 1):
                if not isinstance(leg, dict):
                    continue
                for id_key, idx_key in (("from_stop_id", "from"), ("to_stop_id", "to")):
                    existing_sid = str(leg.get(id_key) or "").strip()
                    raw_ref = leg.get(idx_key)
                    resolved_from_ref = ""
                    if isinstance(raw_ref, int) and not isinstance(raw_ref, bool):
                        resolved_from_ref = idx_to_sid.get(raw_ref, "")
                    elif isinstance(raw_ref, str) and raw_ref.strip() in sid_to_idx:
                        resolved_from_ref = raw_ref.strip()
                    if existing_sid and resolved_from_ref and existing_sid != resolved_from_ref:
                        raise ValueError(
                            f"迁移中止：{did}.route_legs[{l_idx}] 的 {id_key}={existing_sid} 与 {idx_key}={raw_ref} 指向冲突。"
                        )
                    if not existing_sid and resolved_from_ref:
                        leg[id_key] = resolved_from_ref
                        assigned["route_legs"].append(f"{did}:{l_idx}:{id_key}={resolved_from_ref}")
                if not str(leg.get("leg_id") or "").strip():
                    fsid = str(leg.get("from_stop_id") or "")
                    tsid = str(leg.get("to_stop_id") or "")
                    base_lid = f"{did}-{fsid}__{tsid}" if (fsid and tsid) else f"{did}-l{l_idx:02d}"
                    lid = _unique_id(base_lid, used_leg_ids)
                    leg["leg_id"] = lid
                    assigned["route_legs"].append(lid)

        # 5. Top-level stays[], bookings[], flights[], shopping[].items[]
        stays = patched.get("stays") if isinstance(patched.get("stays"), list) else []
        used_stay_ids = {str(s.get("id")).strip() for s in stays if isinstance(s, dict) and str(s.get("id") or "").strip()}
        for idx, st in enumerate(stays, 1):
            if isinstance(st, dict) and not str(st.get("id") or "").strip():
                sid = _unique_id(f"stay-{idx:02d}", used_stay_ids)
                st["id"] = sid
                assigned["stays"].append(sid)

        bookings = patched.get("bookings") if isinstance(patched.get("bookings"), list) else []
        used_bk_ids = {str(b.get("id")).strip() for b in bookings if isinstance(b, dict) and str(b.get("id") or "").strip()}
        for idx, bk in enumerate(bookings, 1):
            if isinstance(bk, dict) and not str(bk.get("id") or "").strip():
                bid = _unique_id(f"bk-{idx:02d}", used_bk_ids)
                bk["id"] = bid
                assigned["bookings"].append(bid)

        flights = patched.get("flights") if isinstance(patched.get("flights"), list) else []
        used_flt_ids = {str(f.get("flight_id")).strip() for f in flights if isinstance(f, dict) and str(f.get("flight_id") or "").strip()}
        for idx, flt in enumerate(flights, 1):
            if isinstance(flt, dict) and not str(flt.get("flight_id") or "").strip():
                fid = _unique_id(f"flt-{idx:02d}", used_flt_ids)
                flt["flight_id"] = fid
                assigned["flights"].append(fid)

        shopping = patched.get("shopping") if isinstance(patched.get("shopping"), list) else []
        used_item_ids: set[str] = set()
        for grp in shopping:
            if isinstance(grp, dict) and isinstance(grp.get("items"), list):
                for it in grp["items"]:
                    if isinstance(it, dict) and str(it.get("item_id") or "").strip():
                        used_item_ids.add(str(it["item_id"]).strip())
        global_sh_idx = 0
        for g_idx, grp in enumerate(shopping, 1):
            if not isinstance(grp, dict) or not isinstance(grp.get("items"), list):
                continue
            for i_idx, it in enumerate(grp["items"], 1):
                if not isinstance(it, dict) or not str(it.get("name") or "").strip():
                    continue
                global_sh_idx += 1
                iid = str(it.get("item_id") or "").strip()
                if not iid:
                    iid = _unique_id(f"sh-{g_idx:02d}-{i_idx:02d}", used_item_ids)
                    it["item_id"] = iid
                    assigned["shopping_items"].append(iid)
                sh_pos_key = f"sh-{global_sh_idx}"
                if sh_pos_key not in shop_lmap:
                    shop_lmap[sh_pos_key] = iid

        # 6. Integer data_revision: initialize to 1 if missing; bump only when content actually changed
        had_rev = isinstance(raw.get("data_revision"), int) and not isinstance(raw.get("data_revision"), bool)
        if not had_rev:
            patched["data_revision"] = 1

        content_sha_after = _sha256_text(json.dumps(patched, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        changed = content_sha_after != before_sha
        if changed and had_rev:
            patched["data_revision"] = int(raw["data_revision"]) + 1
            content_sha_after = _sha256_text(json.dumps(patched, ensure_ascii=False, sort_keys=True, separators=(",", ":")))

        if not dry_run and changed:
            _atomic_write_text(resolved, json.dumps(patched, ensure_ascii=False, indent=2) + "\n")

        return {
            "ok": True,
            "dry_run": dry_run,
            "changed": changed,
            "trip_path": str(resolved),
            "trip_id": patched["trip_id"],
            "legacy_trip_ids": list(patched.get("legacy_trip_ids") or []) if isinstance(patched.get("legacy_trip_ids"), list) else [],
            "schema_version": patched["schema_version"],
            "data_revision": patched["data_revision"],
            "base_sha256": before_sha,
            "result_sha256": content_sha_after,
            "assigned": assigned,
        }

    if dry_run:
        res = _run_patch()
        blocking = _find_pending_ops(trip_dir)
        if blocking:
            res["blocked_by_ops"] = blocking  # informational; --apply will refuse
        return res
    with trip_write_lock(trip_dir):
        assert_no_pending_ops(trip_dir, action="运行 migrate-ids")
        return _run_patch()
