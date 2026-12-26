"""Solo personal travel ledger (single traveler, zero split settlement).

Storage: ``trips/<slug>/private/ledger.json`` (git-ignored ``private/``), guarded by the per-trip
``.trip.lock`` and committed through a crash-safe journal in ``private/.ops/<operation_id>.json``.

Money rules:
- Every amount is an integer in minor units (``MINOR_UNITS`` factor per ISO-4217 code).
- FX direction is explicit: ``fx_to_base`` is a decimal STRING meaning ``1 local = X base``.
- Base amounts are recomputed with ``decimal.Decimal`` + ``ROUND_HALF_UP`` (zero float drift).

Events are immutable and append-only. A refund must reverse an existing expense in the same
currency, and cumulative refunds can never exceed the original expense amount.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable

from boundary import (
    BoundaryError,
    CACHE_ROOT,
    PROJECT_ROOT,
    _is_link_or_junction,
    assert_private_dir_safe,
    is_within,
    real_path,
    sanitize_public_text_urls,
    sanitize_public_url,
)
from io_primitives import CorruptStateError, atomic_write_text, read_json_strict_or_missing
from schema_model import trip_write_lock
from trip_identity import TripIdentity, TripIdentityError, assert_same_trip, resolve_trip_identity

LEDGER_SCHEMA = "solo-ledger/v1"
LEDGER_OP_SCHEMA = "solo-ledger-op/v1"
DRAFT_SCHEMA = "solo-ledger-draft/v1"
_PREVIEW_OP_RE = re.compile(r"^op-[0-9a-f]{20}$")

MINOR_UNITS: dict[str, int] = {
    "JPY": 1, "KRW": 1, "TWD": 1, "VND": 1,
    "CNY": 100, "USD": 100, "EUR": 100, "GBP": 100, "HKD": 100, "SGD": 100, "AUD": 100, "THB": 100,
}
EVENT_KINDS = ("expense", "refund")
EVENT_SOURCES = ("manual", "booking_import", "mobile_draft")
CATEGORIES = ("餐饮", "交通", "住宿", "门票", "购物", "其他")
_CATEGORY_ALIASES = {
    "food": "餐饮", "meal": "餐饮", "dining": "餐饮", "restaurant": "餐饮",
    "transport": "交通", "transit": "交通", "flight": "交通", "train": "交通",
    "lodging": "住宿", "hotel": "住宿", "stay": "住宿", "hostel": "住宿",
    "ticket": "门票", "tickets": "门票", "admission": "门票", "activity": "门票",
    "shopping": "购物", "shop": "购物",
    "other": "其他", "misc": "其他",
}
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$")
_CUR_RE = re.compile(r"^[A-Z]{3}$")
_EVENT_FIELDS = (
    "event_id", "ts", "kind", "amount_minor", "currency", "fx_to_base", "base_currency",
    "base_amount_minor", "category", "note", "linked_entity_id", "reverses_event_id", "source",
)


class LedgerError(ValueError):
    """Base class for ledger failures."""


class LedgerValidationError(LedgerError):
    """Malformed event, bad FX/currency, or broken refund invariant."""


class LedgerConflictError(LedgerError):
    """Same event_id with a different payload, or stale preview operation_id."""


# ---------------------------------------------------------------------------
# Money helpers
# ---------------------------------------------------------------------------

def minor_factor(currency: str) -> int:
    cur = _norm_currency(currency, "currency")
    if cur not in MINOR_UNITS:
        raise LedgerValidationError(f"不支持的币种：{cur}（支持 {', '.join(sorted(MINOR_UNITS))}）")
    return MINOR_UNITS[cur]


def _norm_currency(value: Any, field: str) -> str:
    cur = str(value or "").strip().upper()
    if not _CUR_RE.match(cur):
        raise LedgerValidationError(f"{field} 必须是 3 位 ISO-4217 币种代码（当前：{value!r}）")
    return cur


def parse_fx(value: Any) -> Decimal:
    """Parse ``1 local = X base`` FX as an exact Decimal (floats go through repr, never binary)."""
    if isinstance(value, bool) or value is None:
        raise LedgerValidationError("fx_to_base 缺失或类型错误（应为十进制字符串，如 \"0.0475\"）")
    try:
        fx = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise LedgerValidationError(f"fx_to_base 不是合法十进制数：{value!r}") from None
    if not fx.is_finite() or fx <= 0:
        raise LedgerValidationError(f"fx_to_base 必须为正数：{value!r}")
    return fx


def fx_to_str(fx: Decimal) -> str:
    text = format(fx.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_amount_minor(value: Any, currency: str) -> int:
    """Convert a major-unit decimal (``"1,234.5"``) to exact integer minor units."""
    factor = minor_factor(currency)
    try:
        dec = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise LedgerValidationError(f"金额不是合法十进制数：{value!r}") from None
    scaled = dec * factor
    if scaled != scaled.to_integral_value():
        raise LedgerValidationError(f"{currency} 金额精度超出最小单位：{value!r}")
    return int(scaled)


def convert_minor(amount_minor: int, currency: str, fx_to_base: Any, base_currency: str) -> int:
    """``amount_minor`` (local) -> base minor units with Decimal ROUND_HALF_UP."""
    src_f = minor_factor(currency)
    dst_f = minor_factor(base_currency)
    fx = parse_fx(fx_to_base)
    with localcontext() as ctx:
        ctx.prec = 60
        value = Decimal(int(amount_minor)) * fx * Decimal(dst_f) / Decimal(src_f)
        return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def format_minor(amount_minor: int, currency: str) -> str:
    cur = str(currency or "").upper()
    factor = MINOR_UNITS.get(cur, 100)
    digits = len(str(factor)) - 1
    sign = "-" if amount_minor < 0 else ""
    major = Decimal(abs(int(amount_minor))) / Decimal(factor)
    body = f"{major:,.{digits}f}"
    return f"{sign}{cur} {body}"


# ---------------------------------------------------------------------------
# Event normalization
# ---------------------------------------------------------------------------

def _norm_category(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "其他"
    if raw in CATEGORIES:
        return raw
    alias = _CATEGORY_ALIASES.get(raw.lower())
    if alias:
        return alias
    return raw[:24]


def normalize_event(raw: Any, *, base_currency: str) -> dict[str, Any]:
    """Validate one incoming event and return its canonical immutable form."""
    if not isinstance(raw, dict):
        raise LedgerValidationError("账目事件必须是 JSON 对象")
    base = _norm_currency(raw.get("base_currency") or base_currency, "base_currency")
    ledger_base = _norm_currency(base_currency, "base_currency")
    if base != ledger_base:
        raise LedgerValidationError(f"事件本币 {base} 与账本本币 {ledger_base} 不一致")
    minor_factor(base)

    event_id = str(raw.get("event_id") or "").strip()
    if not _EVENT_ID_RE.match(event_id):
        raise LedgerValidationError(f"event_id 缺失或含非法字符：{raw.get('event_id')!r}")

    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in EVENT_KINDS:
        raise LedgerValidationError(f"[{event_id}] kind 必须是 expense 或 refund（当前：{raw.get('kind')!r}）")

    currency = _norm_currency(raw.get("currency"), f"[{event_id}] currency")
    minor_factor(currency)

    amt = raw.get("amount_minor")
    if amt is None and raw.get("amount") is not None:
        amt = parse_amount_minor(raw.get("amount"), currency)
    if isinstance(amt, bool) or not isinstance(amt, int):
        raise LedgerValidationError(f"[{event_id}] amount_minor 必须是整数最小单位（当前：{amt!r}）")
    if amt <= 0:
        raise LedgerValidationError(f"[{event_id}] amount_minor 必须为正整数（退款请用 kind=refund）")

    if currency == base:
        fx_raw = raw.get("fx_to_base")
        if fx_raw not in (None, "") and parse_fx(fx_raw) != 1:
            raise LedgerValidationError(f"[{event_id}] 本币记账 fx_to_base 必须为 1")
        fx = Decimal(1)
    else:
        if raw.get("fx_to_base") in (None, ""):
            raise LedgerValidationError(f"[{event_id}] 外币 {currency} 记账必须提供 fx_to_base（1 {currency} = X {base}）")
        fx = parse_fx(raw.get("fx_to_base"))
    fx_str = fx_to_str(fx)
    base_amount = convert_minor(amt, currency, fx_str, base)

    source = str(raw.get("source") or "manual").strip().lower()
    if source not in EVENT_SOURCES:
        raise LedgerValidationError(f"[{event_id}] source 必须是 {'/'.join(EVENT_SOURCES)}")

    reverses = str(raw.get("reverses_event_id") or "").strip()
    if kind == "refund" and not reverses:
        raise LedgerValidationError(f"[{event_id}] 退款必须通过 reverses_event_id 指向原支出")
    if kind == "expense" and reverses:
        raise LedgerValidationError(f"[{event_id}] 支出不能携带 reverses_event_id")

    return {
        "event_id": event_id,
        "ts": str(raw.get("ts") or "").strip()[:40],
        "kind": kind,
        "amount_minor": amt,
        "currency": currency,
        "fx_to_base": fx_str,
        "base_currency": base,
        "base_amount_minor": base_amount,
        "category": _norm_category(raw.get("category")),
        "note": str(raw.get("note") or "").strip()[:200],
        "linked_entity_id": str(raw.get("linked_entity_id") or "").strip()[:128],
        "reverses_event_id": reverses,
        "source": source,
    }


def _canonical(event: dict[str, Any]) -> str:
    return json.dumps({k: event.get(k) for k in _EVENT_FIELDS}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _extract_events(incoming: Any) -> tuple[list[Any], str, str]:
    if isinstance(incoming, dict):
        evs = incoming.get("events")
        if not isinstance(evs, list):
            raise LedgerValidationError("草稿 JSON 缺少 events 数组")
        return (
            evs,
            str(incoming.get("base_currency") or "").strip().upper(),
            str(incoming.get("trip_id") or "").strip(),
        )
    if isinstance(incoming, (list, tuple)):
        return list(incoming), "", ""
    raise LedgerValidationError("incoming_events 必须是事件数组或含 events 的草稿对象")


def _load_trip_identity(trip_dir: str | Path) -> TripIdentity | None:
    tdir = Path(trip_dir)
    for fname in ("trip.json", "行程.json"):
        cand = tdir / fname
        if cand.is_file():
            try:
                raw = json.loads(cand.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    return resolve_trip_identity(raw, tdir)
            except (OSError, ValueError):
                break
    return None


def _resolve_target_identity(
    trip_dir: str | Path,
    ledger: dict[str, Any],
    expected_trip_id: str | None,
) -> TripIdentity | None:
    """Four-way trip identity check (current trip, caller expected_trip_id, existing ledger).

    Incoming draft trip_id is then verified against the returned ``TripIdentity`` in ``_plan()``.
    Never skips existing-ledger verification when ``expected_trip_id`` is provided (P0-02).
    """
    trip_ident = _load_trip_identity(trip_dir)
    stored = str((ledger or {}).get("trip_id") or "").strip()
    exp = str(expected_trip_id or "").strip() if expected_trip_id is not None else ""

    if trip_ident is not None:
        if exp and not trip_ident.accepts(exp):
            raise LedgerValidationError(
                f"预期行程 ID（{exp}）与当前行程（{trip_ident.trip_id}）不匹配，拒绝跨行程写入。"
            )
        if stored and not trip_ident.accepts(stored):
            raise LedgerValidationError(
                f"已有账本行程 ID（{stored}）与当前行程（{trip_ident.trip_id}）不匹配，拒绝跨行程写入。"
            )
        return trip_ident

    if exp and stored and exp != stored:
        raise LedgerValidationError(
            f"已有账本行程 ID（{stored}）与预期行程 ID（{exp}）不匹配，拒绝跨行程写入。"
        )
    if exp:
        return TripIdentity(trip_id=exp, legacy_ids=(), source="trip_id")
    if stored:
        return TripIdentity(trip_id=stored, legacy_ids=(), source="trip_id")
    return None


def _resolve_trip_id(trip_dir: str | Path, ledger: dict[str, Any], expected_trip_id: str | None) -> str:
    ident = _resolve_target_identity(trip_dir, ledger, expected_trip_id)
    return ident.trip_id if ident is not None else ""


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def ledger_path(trip_dir: str | Path) -> Path:
    return Path(trip_dir) / "private" / "ledger.json"


def _ops_dir(trip_dir: str | Path) -> Path:
    return Path(trip_dir) / "private" / ".ops"


def _check_private_root_safe(
    trip_dir: str | Path,
    *,
    allow_cache: bool | None = None,
    create: bool = False,
) -> Path:
    """Validate ``<trip_dir>/private`` using ``boundary.assert_private_dir_safe`` (reusing the
    exact same symlink/junction guards even for isolated temp dirs outside the workspace)."""
    tdir = Path(trip_dir)
    raw_abs = Path(os.path.abspath(str(tdir)))
    resolved_trip = real_path(tdir)
    if is_within(resolved_trip, PROJECT_ROOT):
        eff_cache = is_within(resolved_trip, CACHE_ROOT) if allow_cache is None else bool(allow_cache)
        return assert_private_dir_safe(tdir, allow_cache=eff_cache, create=create)
    if _is_link_or_junction(raw_abs):
        raise BoundaryError("私密区越界：行程目录本身不得为符号链接或目录联接。")
    raw_priv = raw_abs / "private"
    if _is_link_or_junction(raw_priv):
        raise BoundaryError("私密区越界：private 目录不得为符号链接或目录联接。")
    if create and not raw_priv.exists():
        raw_priv.mkdir(parents=False, exist_ok=True)
    if raw_priv.exists() and not raw_priv.is_dir():
        raise BoundaryError("私密区异常：private 必须是目录而非文件。")
    for sub in (".ops", "vouchers"):
        cand = raw_priv / sub
        if _is_link_or_junction(cand):
            raise BoundaryError(f"私密区越界：private/{sub} 不得为符号链接或目录联接。")
        if cand.exists() and not cand.is_dir():
            raise BoundaryError(f"私密区异常：private/{sub} 必须是目录而非文件。")
    return real_path(raw_priv)


def _assert_inside_private(
    trip_dir: str | Path,
    target: Path,
    *,
    allow_cache: bool | None = None,
) -> Path:
    root = _check_private_root_safe(trip_dir, allow_cache=allow_cache)
    raw_target = Path(os.path.abspath(str(target)))
    if _is_link_or_junction(raw_target):
        raise BoundaryError(f"私密区越界：目标文件 {raw_target.name} 不得为符号链接或目录联接。")
    raw_parent = raw_target.parent
    if _is_link_or_junction(raw_parent):
        raise BoundaryError(f"私密区越界：目录 {raw_parent.name} 不得为符号链接或目录联接。")
    resolved = real_path(raw_target)
    if resolved == root or not is_within(resolved, root):
        raise BoundaryError(f"账本路径越界：{raw_target.name} 不在当前行程 private/ 目录内")
    return resolved


def empty_ledger(trip_id: str = "", base_currency: str = "CNY") -> dict[str, Any]:
    base = _norm_currency(base_currency, "base_currency")
    minor_factor(base)
    return {"schema": LEDGER_SCHEMA, "trip_id": str(trip_id or ""), "base_currency": base, "events": [], "updated_at": ""}


def _assert_ledger_identity(
    ledger_data: dict[str, Any] | None,
    *,
    trip: dict[str, Any] | None = None,
    expected_trip_id: str | None = None,
    trip_dir: str | Path | None = None,
    context: str = "账本",
) -> None:
    """Verify a loaded/summarized ledger belongs to ``trip`` / ``expected_trip_id`` (P0-C1)."""
    stored_tid = str((ledger_data or {}).get("trip_id") or "").strip()
    exp = str(expected_trip_id or "").strip() if expected_trip_id is not None else ""
    target_ident: TripIdentity | None = None

    if isinstance(trip, dict) and (trip.get("trip_id") or trip.get("title") or trip.get("destination")):
        target_ident = resolve_trip_identity(trip, trip_dir)
        if exp and not target_ident.accepts(exp):
            raise LedgerValidationError(
                f"预期行程 ID（{exp}）与当前行程（{target_ident.trip_id}）不匹配，拒绝跨行程操作。"
            )
    elif trip_dir is not None:
        trip_ident = _load_trip_identity(trip_dir)
        if trip_ident is not None:
            if exp and not trip_ident.accepts(exp):
                raise LedgerValidationError(
                    f"预期行程 ID（{exp}）与当前行程（{trip_ident.trip_id}）不匹配，拒绝跨行程操作。"
                )
            target_ident = trip_ident
        elif exp:
            target_ident = TripIdentity(trip_id=exp, legacy_ids=(), source="trip_id")
    elif exp:
        target_ident = TripIdentity(trip_id=exp, legacy_ids=(), source="trip_id")

    if target_ident is not None and stored_tid and not target_ident.accepts(stored_tid):
        raise LedgerValidationError(
            f"{context}行程 ID（{stored_tid}）与当前行程（{target_ident.trip_id}）不匹配，拒绝跨行程读取或归档。"
        )


def load_ledger(
    trip_dir: str | Path,
    *,
    expected_trip_id: str | None = None,
    trip: dict[str, Any] | None = None,
    allow_cache: bool | None = None,
) -> dict[str, Any]:
    """Read-only load; returns an empty CNY ledger ONLY when the file does not exist yet.

    Reuses the private-root symlink/junction guard unconditionally (even before checking
    existence), raises ``CorruptStateError`` on unreadable / malformed JSON, and enforces
    trip ownership when ``expected_trip_id`` or ``trip`` is provided (P0-C1).
    """
    _check_private_root_safe(trip_dir, allow_cache=allow_cache)
    path = ledger_path(trip_dir)
    _assert_inside_private(trip_dir, path, allow_cache=allow_cache)
    data = read_json_strict_or_missing(path, default_factory=None, expect_type=dict)
    if data is None:
        return empty_ledger()
    if not isinstance(data.get("events"), list):
        raise CorruptStateError(f"账本文件结构损坏：{path.name}", path=path, reason="bad_structure")
    data.setdefault("schema", LEDGER_SCHEMA)
    data.setdefault("base_currency", "CNY")
    if expected_trip_id is not None or trip is not None:
        _assert_ledger_identity(data, trip=trip, expected_trip_id=expected_trip_id, trip_dir=trip_dir, context="私密账本")
    return data


def _ledger_text(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _current_sha(trip_dir: str | Path) -> str:
    path = ledger_path(trip_dir)
    return _sha256_text(path.read_text(encoding="utf-8")) if path.is_file() else ""


def _atomic_write_text(path: Path, text: str) -> None:
    # Wrapper retained so unit tests can mock ledger._atomic_write_text for crash simulation.
    atomic_write_text(path, text, newline="\n")


# ---------------------------------------------------------------------------
# Merge planning
# ---------------------------------------------------------------------------

def _plan(
    ledger: dict[str, Any],
    incoming: Any,
    base_currency: str,
    *,
    target_trip_id: str = "",
    target_identity: TripIdentity | None = None,
) -> dict[str, Any]:
    raw_events, draft_base, draft_trip_id = _extract_events(incoming)
    if target_identity is not None:
        if draft_trip_id:
            try:
                assert_same_trip(target_identity, draft_trip_id, context="账本草稿")
            except TripIdentityError as exc:
                raise LedgerValidationError(str(exc)) from exc
        resolved_tid = target_identity.trip_id
    else:
        if draft_trip_id and target_trip_id and draft_trip_id != target_trip_id:
            raise LedgerValidationError(f"草稿行程 ID（{draft_trip_id}）与目标行程（{target_trip_id}）不匹配，拒绝跨行程合并")
        resolved_tid = target_trip_id or draft_trip_id
    base = _norm_currency(ledger.get("base_currency") or base_currency, "base_currency")
    if draft_base and draft_base != base:
        raise LedgerValidationError(f"草稿本币 {draft_base} 与账本本币 {base} 不一致")

    known: dict[str, dict[str, Any]] = {}
    refunded: dict[str, int] = {}
    for ev in ledger.get("events") or []:
        if isinstance(ev, dict) and ev.get("event_id"):
            known[str(ev["event_id"])] = ev
            if ev.get("kind") == "refund":
                rid = str(ev.get("reverses_event_id") or "")
                refunded[rid] = refunded.get(rid, 0) + int(ev.get("amount_minor") or 0)

    to_add: list[dict[str, Any]] = []
    skipped: list[str] = []
    conflicts: list[dict[str, str]] = []
    errors: list[str] = []
    for idx, raw in enumerate(raw_events):
        try:
            ev = normalize_event(raw, base_currency=base)
        except LedgerValidationError as exc:
            errors.append(f"#{idx + 1}: {exc}")
            continue
        prior = known.get(ev["event_id"])
        if prior is not None:
            if _canonical(prior) == _canonical(ev):
                skipped.append(ev["event_id"])
            else:
                conflicts.append({"event_id": ev["event_id"], "reason": "同一 event_id 已存在但内容不同"})
            continue
        if ev["kind"] == "refund":
            target = known.get(ev["reverses_event_id"])
            if target is None or target.get("kind") != "expense":
                errors.append(f"#{idx + 1}: [{ev['event_id']}] reverses_event_id 必须指向已存在的支出：{ev['reverses_event_id']}")
                continue
            if target.get("currency") != ev["currency"]:
                errors.append(f"#{idx + 1}: [{ev['event_id']}] 退款币种 {ev['currency']} 必须与原支出 {target.get('currency')} 一致")
                continue
            already = refunded.get(ev["reverses_event_id"], 0)
            if already + ev["amount_minor"] > int(target.get("amount_minor") or 0):
                errors.append(
                    f"#{idx + 1}: [{ev['event_id']}] 累计退款 {already + ev['amount_minor']} 超过原支出 {target.get('amount_minor')}（{ev['currency']} 最小单位）"
                )
                continue
            origin_linked = str(target.get("linked_entity_id") or "").strip()
            if ev["linked_entity_id"] and origin_linked and ev["linked_entity_id"] != origin_linked:
                errors.append(
                    f"#{idx + 1}: [{ev['event_id']}] 退款关联实体 {ev['linked_entity_id']} 与原支出关联实体 {origin_linked} 不一致"
                )
                continue
            refunded[ev["reverses_event_id"]] = already + ev["amount_minor"]
        known[ev["event_id"]] = ev
        to_add.append(ev)
    return {
        "base_currency": base,
        "resolved_trip_id": resolved_tid,
        "to_add": to_add,
        "skipped": skipped,
        "conflicts": conflicts,
        "errors": errors,
    }


def _operation_id(base_sha: str, to_add: list[dict[str, Any]]) -> str:
    seed = base_sha + "\n" + "\n".join(_canonical(e) for e in to_add)
    return "op-" + _sha256_text(seed)[:20]


def _ledger_for(trip_dir: str | Path, base_currency: str, *, allow_cache: bool | None = None) -> dict[str, Any]:
    _check_private_root_safe(trip_dir, allow_cache=allow_cache)
    if ledger_path(trip_dir).is_file():
        return load_ledger(trip_dir, allow_cache=allow_cache)
    return empty_ledger(base_currency=base_currency)


def preview_merge_ledger(
    trip_dir: str | Path,
    incoming_events: Any,
    *,
    base_currency: str = "CNY",
    expected_trip_id: str | None = None,
    allow_cache: bool | None = None,
) -> dict[str, Any]:
    """Dry-run merge: never writes. Returns the deterministic operation_id to pass to apply."""
    ledger = _ledger_for(trip_dir, base_currency, allow_cache=allow_cache)
    target_ident = _resolve_target_identity(trip_dir, ledger, expected_trip_id)
    plan = _plan(
        ledger,
        incoming_events,
        base_currency,
        target_trip_id=target_ident.trip_id if target_ident else "",
        target_identity=target_ident,
    )
    projected = dict(ledger, events=list(ledger.get("events") or []) + plan["to_add"])
    return {
        "ok": not plan["conflicts"] and not plan["errors"],
        "operation_id": _operation_id(_current_sha(trip_dir), plan["to_add"]),
        "base_currency": plan["base_currency"],
        "trip_id": plan["resolved_trip_id"],
        "to_add": plan["to_add"],
        "skipped_duplicates": plan["skipped"],
        "conflicts": plan["conflicts"],
        "errors": plan["errors"],
        "projected_summary": summarize_ledger(projected),
    }


_KNOWN_PEER_OP_SCHEMAS: frozenset[str] = frozenset({
    "travel.booking_import_op/v1",
    "travel.home_pack_op/v1",
})


def recover_pending_operations(
    trip_dir: str | Path,
    *,
    expected_trip_id: str | None = None,
    allow_cache: bool | None = None,
) -> list[dict[str, str]]:
    """Replay or verify ledger journals left by a crash. Caller should hold ``trip_write_lock``.

    Scans every ``*.json`` under ``private/.ops/``. Corrupt, unreadable, or unknown-schema
    journals are NEVER deleted: they stay byte-for-byte intact and raise ``CorruptStateError``
    to block further writes. Known peer subsystem journals are left untouched.
    Verifies journal/payload ``trip_id`` against the target trip BEFORE any write or unlink (P0-C2).
    """
    _check_private_root_safe(trip_dir, allow_cache=allow_cache)
    ops = _ops_dir(trip_dir)
    if not ops.is_dir():
        return []

    trip_ident = _load_trip_identity(trip_dir)
    exp = str(expected_trip_id or "").strip() if expected_trip_id is not None else ""
    if trip_ident is not None:
        if exp and not trip_ident.accepts(exp):
            raise LedgerValidationError(
                f"预期行程 ID（{exp}）与当前行程（{trip_ident.trip_id}）不匹配，已保留待恢复日志并拒绝写入。"
            )
    elif exp:
        trip_ident = TripIdentity(trip_id=exp, legacy_ids=(), source="trip_id")

    existing_tid = ""
    lpath = ledger_path(trip_dir)
    if lpath.is_file():
        _assert_inside_private(trip_dir, lpath, allow_cache=allow_cache)
        cur_doc = read_json_strict_or_missing(lpath, default_factory=None, expect_type=dict)
        if isinstance(cur_doc, dict):
            existing_tid = str(cur_doc.get("trip_id") or "").strip()
            if trip_ident is not None and existing_tid and not trip_ident.accepts(existing_tid):
                raise LedgerValidationError(
                    f"已有账本行程 ID（{existing_tid}）与当前行程（{trip_ident.trip_id}）不匹配，已保留待恢复日志并拒绝写入。"
                )

    results: list[dict[str, str]] = []
    for jpath in sorted(ops.glob("*.json")):
        _assert_inside_private(trip_dir, jpath, allow_cache=allow_cache)
        journal = read_json_strict_or_missing(jpath, default_factory=None, expect_type=dict)
        if journal is None:
            continue
        schema = journal.get("schema")
        if not isinstance(schema, str) or not schema:
            raise CorruptStateError(
                f"账本事务日志缺少有效 schema：{jpath.name}（原文件已保留，已阻断写入）",
                path=jpath,
                reason="missing_schema",
            )
        if schema in _KNOWN_PEER_OP_SCHEMAS:
            continue  # valid journal belonging to a known peer subsystem; leave untouched
        if schema != LEDGER_OP_SCHEMA:
            raise CorruptStateError(
                f"事务日志版本未知：{jpath.name}（schema={schema!r}，原文件已保留，已阻断写入）",
                path=jpath,
                reason="unknown_schema",
            )
        new_text = journal.get("new_ledger_text")
        new_sha = journal.get("new_sha256")
        base_sha = journal.get("base_sha256")
        if (
            not isinstance(new_text, str)
            or not new_text
            or not isinstance(new_sha, str)
            or not isinstance(base_sha, str)
            or _sha256_text(new_text) != new_sha
        ):
            raise CorruptStateError(
                f"账本事务日志校验和或内容损坏：{jpath.name}（原文件已保留，已阻断写入）",
                path=jpath,
                reason="corrupt_journal",
            )
        # P0-C2: parse new_ledger_text and verify trip ownership BEFORE writing ledger or deleting journal!
        try:
            parsed_new = json.loads(new_text)
        except ValueError:
            raise CorruptStateError(
                f"账本事务日志载荷 JSON 损坏：{jpath.name}（原文件已保留，已阻断写入）",
                path=jpath,
                reason="corrupt_journal",
            ) from None
        if not isinstance(parsed_new, dict) or not isinstance(parsed_new.get("events"), list):
            raise CorruptStateError(
                f"账本事务日志载荷结构损坏：{jpath.name}（原文件已保留，已阻断写入）",
                path=jpath,
                reason="corrupt_journal",
            )
        journal_tid = str(journal.get("trip_id") or "").strip()
        payload_tid = str(parsed_new.get("trip_id") or "").strip()
        if journal_tid and payload_tid and journal_tid != payload_tid:
            raise CorruptStateError(
                f"账本事务日志 trip_id 与载荷不一致：{jpath.name}（原文件已保留，已阻断写入）",
                path=jpath,
                reason="trip_id_mismatch",
            )
        rec_tid = payload_tid or journal_tid
        if trip_ident is not None and rec_tid and not trip_ident.accepts(rec_tid):
            raise LedgerValidationError(
                f"待恢复账本事务日志属于其他行程（{rec_tid} ≠ {trip_ident.trip_id}），已保留原日志并拒绝写入。"
            )
        if trip_ident is None and existing_tid and rec_tid and rec_tid != existing_tid:
            raise LedgerValidationError(
                f"待恢复账本事务日志行程 ID（{rec_tid}）与已有账本（{existing_tid}）不匹配，已保留原日志并拒绝写入。"
            )

        cur = _current_sha(trip_dir)
        if cur == new_sha:
            action = "already-committed"
        elif cur == base_sha:
            _atomic_write_text(_assert_inside_private(trip_dir, ledger_path(trip_dir), allow_cache=allow_cache), new_text)
            action = "replayed"
        else:
            raise CorruptStateError(
                f"检测到未完成账本事务之后 ledger.json 已变更：{jpath.name}（原文件已保留，请人工核对）",
                path=jpath,
                reason="base_mismatch",
            )
        jpath.unlink(missing_ok=True)
        results.append({"operation_id": str(journal.get("operation_id") or jpath.stem), "action": action})
    return results


def apply_merge_ledger(
    trip_dir: str | Path,
    incoming_events: Any,
    *,
    base_currency: str = "CNY",
    operation_id: str | None = None,
    expected_trip_id: str | None = None,
    allow_cache: bool | None = None,
    _already_locked: bool = False,
) -> dict[str, Any]:
    """Atomic append under ``.trip.lock`` with a ``private/.ops/`` journal for crash recovery.

    Pass ``_already_locked=True`` ONLY when the caller already holds ``trip_write_lock(trip_dir)``
    (e.g. ``booking_import.apply_booking_import`` committing schedule + ledger in one transaction).
    """
    trip_dir = Path(trip_dir)
    _check_private_root_safe(trip_dir, allow_cache=allow_cache, create=True)
    lock_ctx = nullcontext() if _already_locked else trip_write_lock(trip_dir)
    with lock_ctx:
        recovered = recover_pending_operations(trip_dir, expected_trip_id=expected_trip_id, allow_cache=allow_cache)
        ledger = _ledger_for(trip_dir, base_currency, allow_cache=allow_cache)
        target_ident = _resolve_target_identity(trip_dir, ledger, expected_trip_id)
        plan = _plan(
            ledger,
            incoming_events,
            base_currency,
            target_trip_id=target_ident.trip_id if target_ident else "",
            target_identity=target_ident,
        )
        if plan["conflicts"]:
            ids = ", ".join(c["event_id"] for c in plan["conflicts"])
            raise LedgerConflictError(f"event_id 冲突（同 ID 不同内容）：{ids}")
        if plan["errors"]:
            raise LedgerValidationError("；".join(plan["errors"]))
        base_sha = _current_sha(trip_dir)
        computed_op_id = _operation_id(base_sha, plan["to_add"])
        is_external_tx = bool(_already_locked and operation_id and not _PREVIEW_OP_RE.match(str(operation_id)))
        if operation_id and not is_external_tx and operation_id != computed_op_id:
            raise LedgerConflictError(f"账本自预览后已变化（预览 {operation_id} ≠ 当前 {computed_op_id}），请重新 --dry-run")
        returned_op_id = str(operation_id) if is_external_tx else computed_op_id
        if not plan["to_add"]:
            return {
                "status": "noop",
                "operation_id": returned_op_id,
                "added": [],
                "skipped_duplicates": plan["skipped"],
                "recovered": recovered,
                "summary": summarize_ledger(ledger),
            }
        new_ledger = dict(ledger)
        new_ledger["schema"] = LEDGER_SCHEMA
        if plan["resolved_trip_id"]:
            # Upgrade legacy alias stored in ledger to canonical trip_id when identity matches
            if not new_ledger.get("trip_id") or (target_ident and target_ident.accepts(new_ledger.get("trip_id"))):
                new_ledger["trip_id"] = plan["resolved_trip_id"]
        new_ledger["base_currency"] = plan["base_currency"]
        new_ledger["events"] = list(ledger.get("events") or []) + plan["to_add"]
        new_ledger["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        new_text = _ledger_text(new_ledger)
        journal: dict[str, Any] = {
            "schema": LEDGER_OP_SCHEMA,
            "operation_id": computed_op_id,
            "trip_id": str(new_ledger.get("trip_id") or ""),
            "status": "pending",
            "base_sha256": base_sha,
            "new_sha256": _sha256_text(new_text),
            "added_event_ids": [e["event_id"] for e in plan["to_add"]],
            "new_ledger_text": new_text,
        }
        if is_external_tx:
            journal["parent_operation_id"] = str(operation_id)
        jpath = _assert_inside_private(trip_dir, _ops_dir(trip_dir) / f"{computed_op_id}.json", allow_cache=allow_cache)
        _atomic_write_text(jpath, json.dumps(journal, ensure_ascii=False))
        _atomic_write_text(_assert_inside_private(trip_dir, ledger_path(trip_dir), allow_cache=allow_cache), new_text)
        jpath.unlink(missing_ok=True)
        return {
            "status": "applied",
            "operation_id": returned_op_id,
            "added": [e["event_id"] for e in plan["to_add"]],
            "skipped_duplicates": plan["skipped"],
            "recovered": recovered,
            "summary": summarize_ledger(new_ledger),
        }


# ---------------------------------------------------------------------------
# Summary & tax/FX rules
# ---------------------------------------------------------------------------

_RANGE_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def parse_budget_range(trip: dict[str, Any] | None) -> dict[str, Any]:
    budget = (trip or {}).get("budget") if isinstance(trip, dict) else None
    if not isinstance(budget, dict):
        return {"currency": "", "raw": str(budget or ""), "min_minor": None, "max_minor": None}
    cur = str(budget.get("currency") or "").strip().upper()
    raw = str(budget.get("range") or "").strip()
    head = re.split(r"[（(]", raw, maxsplit=1)[0]
    nums = _RANGE_NUM_RE.findall(head)
    out: dict[str, Any] = {"currency": cur, "raw": raw, "min_minor": None, "max_minor": None}
    if cur in MINOR_UNITS and nums:
        try:
            lo = parse_amount_minor(nums[0], cur)
            hi = parse_amount_minor(nums[1], cur) if len(nums) > 1 else lo
            out["min_minor"], out["max_minor"] = min(lo, hi), max(lo, hi)
        except LedgerValidationError:
            pass
    return out


def summarize_ledger(
    ledger_data: dict[str, Any],
    *,
    trip: dict[str, Any] | None = None,
    expected_trip_id: str | None = None,
    trip_dir: str | Path | None = None,
) -> dict[str, Any]:
    if trip is not None or expected_trip_id is not None or trip_dir is not None:
        _assert_ledger_identity(
            ledger_data,
            trip=trip,
            expected_trip_id=expected_trip_id,
            trip_dir=trip_dir,
            context="待汇总账本",
        )
    ledger_trip_id = str((ledger_data or {}).get("trip_id") or "").strip()
    base = str((ledger_data or {}).get("base_currency") or "CNY").upper()
    events = [e for e in ((ledger_data or {}).get("events") or []) if isinstance(e, dict)]
    by_id = {str(e.get("event_id")): e for e in events}
    spent = refunded = 0
    by_cat: dict[str, dict[str, int]] = {}
    by_cur: dict[str, dict[str, int]] = {}
    rows: list[dict[str, Any]] = []
    for ev in events:
        kind = ev.get("kind")
        b_amt = int(ev.get("base_amount_minor") or 0)
        amt = int(ev.get("amount_minor") or 0)
        cur = str(ev.get("currency") or base)
        cat = str(ev.get("category") or "其他")
        linked = str(ev.get("linked_entity_id") or "").strip()
        if kind == "refund":
            origin = by_id.get(str(ev.get("reverses_event_id") or ""))
            if origin is not None:
                cat = str(origin.get("category") or cat)
                if not linked:
                    linked = str(origin.get("linked_entity_id") or "").strip()
        c_bucket = by_cat.setdefault(cat, {"spent_base_minor": 0, "refunded_base_minor": 0, "net_base_minor": 0})
        u_bucket = by_cur.setdefault(cur, {"spent_minor": 0, "refunded_minor": 0, "net_minor": 0})
        if kind == "refund":
            refunded += b_amt
            c_bucket["refunded_base_minor"] += b_amt
            u_bucket["refunded_minor"] += amt
            sign = -1
        else:
            spent += b_amt
            c_bucket["spent_base_minor"] += b_amt
            u_bucket["spent_minor"] += amt
            sign = 1
        c_bucket["net_base_minor"] = c_bucket["spent_base_minor"] - c_bucket["refunded_base_minor"]
        u_bucket["net_minor"] = u_bucket["spent_minor"] - u_bucket["refunded_minor"]
        rows.append({
            "event_id": ev.get("event_id"),
            "ts": ev.get("ts", ""),
            "kind": kind,
            "category": cat,
            "amount_minor": amt,
            "signed_amount_minor": sign * amt,
            "currency": cur,
            "fx_to_base": ev.get("fx_to_base", "1"),
            "base_amount_minor": b_amt,
            "signed_base_minor": sign * b_amt,
            "note": ev.get("note", ""),
            "linked_entity_id": linked,
            "reverses_event_id": ev.get("reverses_event_id", ""),
            "source": ev.get("source", "manual"),
        })
    for cur, bucket in by_cur.items():
        bucket["net_display"] = format_minor(bucket["net_minor"], cur)  # type: ignore[assignment]
    net = spent - refunded
    budget = parse_budget_range(trip)
    if budget.get("currency") == base and budget.get("max_minor"):
        budget["used_pct"] = round(net * 100 / budget["max_minor"], 1)
    return {
        "trip_id": ledger_trip_id,
        "base_currency": base,
        "budget_range": budget,
        "spent_base_minor": spent,
        "refunded_base_minor": refunded,
        "net_base_minor": net,
        "spent_display": format_minor(spent, base),
        "refunded_display": format_minor(refunded, base),
        "net_display": format_minor(net, base),
        "by_category": by_cat,
        "by_currency": by_cur,
        "events_count": len(events),
        "events": rows,
    }


_REGION_DEFAULTS: tuple[tuple[tuple[str, ...], dict[str, Any]], ...] = (
    (("japan", "日本", "东京", "大阪", "京都", "北海道", "札幌", "冲绳", "福冈", "名古屋", "tokyo", "osaka", "kyoto"),
     {"local_currency": "JPY", "tax_free_threshold_minor": 5500, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "10", "handling_fee_pct": "1.55",
      "tipping_rule": "日本无小费习惯，餐厅账单一般不需另付小费",
      "tipping_rule_en": "No tipping culture in Japan; restaurant bills do not require extra tips",
      "note": "2026-11-01 起日本免税改为「先含税付款、离境海关确认后退税」，以门店/官方现行规则为准",
      "note_en": "From Nov 1, 2026, Japan tax-free switches to pay tax-inclusive upfront and refund after departure customs confirmation; verify current store/official rules"}),
    (("korea", "韩国", "首尔", "釜山", "济州", "seoul", "busan"),
     {"local_currency": "KRW", "tax_free_threshold_minor": 15000, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "10", "handling_fee_pct": "0",
      "tipping_rule": "韩国一般无需小费",
      "tipping_rule_en": "Tipping is generally not expected in South Korea"}),
    (("taiwan", "台湾", "台北", "高雄", "台中", "taipei"),
     {"local_currency": "TWD", "tax_free_threshold_minor": 2000, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "5", "handling_fee_pct": "0",
      "tipping_rule": "台湾一般无需小费（部分餐厅含 10% 服务费）",
      "tipping_rule_en": "Tipping is generally not expected in Taiwan (some restaurants add 10% service charge)"}),
    (("thailand", "泰国", "曼谷", "清迈", "普吉", "bangkok"),
     {"local_currency": "THB", "tax_free_threshold_minor": 200000, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "7", "handling_fee_pct": "0",
      "tipping_rule": "泰国小费随意，按摩/酒店常见 20–100 THB",
      "tipping_rule_en": "Tipping is optional in Thailand (20–100 THB is common for massage/hotel staff)"}),
    (("singapore", "新加坡"),
     {"local_currency": "SGD", "tax_free_threshold_minor": 10000, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "9", "handling_fee_pct": "0",
      "tipping_rule": "新加坡一般无需小费（账单多含 10% 服务费）",
      "tipping_rule_en": "Tipping is generally not expected in Singapore (bills often include 10% service charge)"}),
    (("hong kong", "香港", "hongkong"),
     {"local_currency": "HKD", "tax_free_threshold_minor": 0, "threshold_basis": "tax_inclusive",
      "tax_rate_pct": "0", "handling_fee_pct": "0",
      "tipping_rule": "香港餐厅通常已含 10% 服务费",
      "tipping_rule_en": "Hong Kong restaurants typically include a 10% service charge"}),
)
_DEFAULT_FX_TO_CNY = {
    "JPY": "0.048", "KRW": "0.0052", "TWD": "0.22", "VND": "0.00028", "THB": "0.21", "SGD": "5.4",
    "HKD": "0.92", "USD": "7.2", "EUR": "7.8", "GBP": "9.2", "AUD": "4.7", "CNY": "1",
}
_FX_TEXT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([A-Z]{3})\s*[=≈＝]\s*(\d[\d,]*(?:\.\d+)?)\s*([A-Z]{3})")


def _pct_str(value: Any, default: str) -> str:
    if value in (None, "") or isinstance(value, bool):
        return default
    try:
        dec = Decimal(str(value).strip().rstrip("%"))
    except (InvalidOperation, ValueError):
        return default
    if not dec.is_finite() or dec < 0 or dec > 100:
        return default
    return fx_to_str(dec)


def _fx_from_text(trip: dict[str, Any], local: str, base: str) -> str:
    budget = trip.get("budget") if isinstance(trip.get("budget"), dict) else {}
    hay = " ".join(str(budget.get(k) or "") for k in ("scope", "note", "range"))
    for a, ca, b, cb in _FX_TEXT_RE.findall(hay):
        try:
            qa, qb = Decimal(a.replace(",", "")), Decimal(b.replace(",", ""))
        except InvalidOperation:
            continue
        if qa <= 0 or qb <= 0:
            continue
        if ca == local and cb == base:
            return fx_to_str(qb / qa)
        if ca == base and cb == local:
            return fx_to_str((qa / qb).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP))
    return ""


_INLINE_URL_RE = re.compile(r"https?://[^\s<>\"'（）()【】\[\]]+")


def _sanitize_public_source(raw: Any, *, max_len: int = 200) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    low = text.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return sanitize_public_url(text)[:max_len]
    return sanitize_public_text_urls(text, allow_nav_query=False)[:max_len]


def resolve_base_currency(trip: dict[str, Any] | None) -> str:
    """Unified default base currency: ``tax_fx_rules.base_currency`` -> ``budget.currency`` -> ``CNY``."""
    if not isinstance(trip, dict):
        return "CNY"
    explicit = trip.get("tax_fx_rules") if isinstance(trip.get("tax_fx_rules"), dict) else {}
    budget = trip.get("budget") if isinstance(trip.get("budget"), dict) else {}
    for raw in (explicit.get("base_currency"), budget.get("currency")):
        cur = str(raw or "").strip().upper()
        if cur in MINOR_UNITS:
            return cur
    return "CNY"


def normalize_tax_fx_rules(trip: dict[str, Any]) -> dict[str, Any]:
    """Explicit ``trip.tax_fx_rules`` wins; otherwise infer region defaults (``inferred: true``).

    Never silently defaults a foreign currency pair without a verified/inferred FX rate to ``"1"``:
    when no rate is known, ``fx_rate`` is ``""``, ``fx_available`` is ``False``, and ``fx_source`` is ``"unavailable"``.
    """
    trip = trip if isinstance(trip, dict) else {}
    explicit = trip.get("tax_fx_rules") if isinstance(trip.get("tax_fx_rules"), dict) else {}
    hay = " ".join(str(trip.get(k) or "") for k in ("region", "destination", "title")).lower()
    region_defaults: dict[str, Any] = {}
    for keys, defaults in _REGION_DEFAULTS:
        if any(k in hay for k in keys):
            region_defaults = defaults
            break
    budget = trip.get("budget") if isinstance(trip.get("budget"), dict) else {}
    budget_cur = str(budget.get("currency") or "").strip().upper()

    def pick_cur(value: Any, fallback: str) -> str:
        cur = str(value or "").strip().upper()
        return cur if cur in MINOR_UNITS else fallback

    base = resolve_base_currency(trip)
    local_fallback = region_defaults.get("local_currency") or (budget_cur if budget_cur in MINOR_UNITS and budget_cur != base else base)
    local = pick_cur(explicit.get("local_currency"), local_fallback)

    fx_source = "explicit"
    fx_str = ""
    if explicit.get("fx_rate") not in (None, ""):
        try:
            fx_str = fx_to_str(parse_fx(explicit.get("fx_rate")))
        except LedgerValidationError:
            fx_str = ""
    if not fx_str:
        fx_str = _fx_from_text(trip, local, base)
        fx_source = "budget_text" if fx_str else ""
    if not fx_str:
        if local == base:
            fx_str = "1"
            fx_source = "same_currency"
        elif base == "CNY" and local in _DEFAULT_FX_TO_CNY:
            fx_str = _DEFAULT_FX_TO_CNY[local]
            fx_source = "default_table"
        elif local == "CNY" and base in _DEFAULT_FX_TO_CNY:
            fx_str = fx_to_str((Decimal(1) / Decimal(_DEFAULT_FX_TO_CNY[base])).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
            fx_source = "default_table"
        else:
            fx_str = ""
            fx_source = "unavailable"

    thr = explicit.get("tax_free_threshold_minor")
    if isinstance(thr, bool) or not isinstance(thr, int) or thr < 0:
        thr = int(region_defaults.get("tax_free_threshold_minor") or 0)
    explicit_keys = {"fx_rate", "tax_free_threshold_minor", "tax_rate_pct", "handling_fee_pct"}
    verified = bool(explicit.get("verified_at")) and bool(fx_str) and explicit_keys.issubset(explicit.keys())
    is_en = str(trip.get("lang") or "").strip().lower().startswith("en")
    default_tipping = region_defaults.get("tipping_rule_en" if is_en else "tipping_rule") or region_defaults.get("tipping_rule") or ""
    default_note = region_defaults.get("note_en" if is_en else "note") or region_defaults.get("note") or ""
    return {
        "base_currency": base,
        "local_currency": local,
        "base_minor_factor": MINOR_UNITS[base],
        "local_minor_factor": MINOR_UNITS[local],
        "fx_rate": fx_str,
        "fx_available": bool(fx_str),
        "fx_direction": f"1 {local} = {fx_str} {base}" if fx_str else "",
        "fx_source": fx_source,
        "fx_as_of": str(explicit.get("fx_as_of") or "").strip()[:32],
        "tax_free_threshold_minor": thr,
        "threshold_basis": str(explicit.get("threshold_basis") or region_defaults.get("threshold_basis") or "tax_inclusive"),
        "tax_rate_pct": _pct_str(explicit.get("tax_rate_pct"), str(region_defaults.get("tax_rate_pct") or "0")),
        "handling_fee_pct": _pct_str(explicit.get("handling_fee_pct"), str(region_defaults.get("handling_fee_pct") or "0")),
        "tipping_rule": str(explicit.get("tipping_rule") or default_tipping).strip()[:120],
        "source": _sanitize_public_source(explicit.get("source"), max_len=200),
        "verified_at": str(explicit.get("verified_at") or "").strip()[:32],
        "note": str(explicit.get("note") or default_note).strip()[:200],
        "inferred": not verified,
    }


def ledger_client_meta(trip: dict[str, Any]) -> dict[str, Any]:
    """Zero-PII metadata for the offline handbook drawer (storage key + budget range in minor units)."""
    trip = trip if isinstance(trip, dict) else {}
    identity = resolve_trip_identity(trip)
    tid = identity.trip_id
    budget = parse_budget_range(trip)
    return {
        "trip_id": tid,
        "legacy_trip_ids": list(identity.legacy_ids),
        "storage_key": f"travel:{tid}:solo-ledger:v1",
        "draft_schema": DRAFT_SCHEMA,
        "minor_units": MINOR_UNITS,
        "categories": list(CATEGORIES),
        "budget": {k: budget.get(k) for k in ("currency", "min_minor", "max_minor")},
    }


def iter_event_ids(ledger_data: dict[str, Any]) -> Iterable[str]:
    for ev in (ledger_data or {}).get("events") or []:
        if isinstance(ev, dict) and ev.get("event_id"):
            yield str(ev["event_id"])
