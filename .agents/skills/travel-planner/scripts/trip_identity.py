"""Single trip-identity resolver (v5.0).

Before v5 three rules co-existed:

* ``ledger.ledger_client_meta`` -- ``trip_id`` or, if missing, ``t-<sha256(title|destination)[:10]>``
  (this is the id the offline phone ledger has been writing into drafts / localStorage);
* ``schema_model.migrate_trip_ids`` -- assigns a persistent ``trp_<sha8>`` on migration;
* ``handbook`` -- uses ``trip_id`` or the EMPTY string for legacy trips.

v5 rule (everyone must call :func:`resolve_trip_identity`):

1. ``trip.json`` has a non-empty ``trip_id`` -> that is the canonical id.
2. Otherwise (legacy, un-migrated) -> canonical id is the derived ledger id
   ``t-<sha10>`` (:func:`derive_legacy_ledger_id`), so existing phone ledgers keep matching.
   The directory name is NEVER used: renaming a folder must not change identity.
3. Legacy aliases are accepted ONLY when explicitly recorded in ``trip.json`` under
   ``legacy_trip_ids: [...]`` (or the single-string ``legacy_trip_id``).  Aliases are never
   inferred from title similarity, and the derived ``t-`` hash of a migrated trip is NOT an
   implicit alias -- migration must write it into ``legacy_trip_ids`` explicitly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re
from typing import Any, Mapping

from stop_policy import safe_public_trip_token

__all__ = [
    "TripIdentity",
    "TripIdentityError",
    "derive_legacy_ledger_id",
    "resolve_trip_identity",
    "assert_same_trip",
]

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")


class TripIdentityError(ValueError):
    """Claimed trip id does not belong to the target trip (cross-trip data)."""


@dataclass(frozen=True)
class TripIdentity:
    """Resolved identity of one trip.

    ``trip_id``    canonical id (never empty).
    ``legacy_ids`` explicitly recorded aliases (tuple, de-duplicated, canonical excluded).
    ``source``     ``"trip_id"`` (explicit field) or ``"derived_legacy"`` (``t-<sha10>`` fallback).
    """

    trip_id: str
    legacy_ids: tuple[str, ...] = field(default_factory=tuple)
    source: str = "trip_id"

    @property
    def public_trip_id(self) -> str:
        return safe_public_trip_token(self.trip_id)

    @property
    def public_legacy_ids(self) -> tuple[str, ...]:
        seen: list[str] = []
        pub_main = self.public_trip_id
        for alias in self.legacy_ids:
            tok = safe_public_trip_token(alias)
            if tok and tok != pub_main and tok not in seen:
                seen.append(tok)
        return tuple(seen)

    @property
    def all_ids(self) -> tuple[str, ...]:
        return (self.trip_id, *self.legacy_ids)

    def accepts(self, claimed_id: Any) -> bool:
        text = str(claimed_id or "").strip()
        if not text:
            return False
        if text in self.all_ids:
            return True
        return text == self.public_trip_id or text in self.public_legacy_ids


def derive_legacy_ledger_id(trip: Mapping[str, Any]) -> str:
    """Exact replica of the pre-v5 ``ledger.ledger_client_meta`` fallback: ``t-<sha10>``."""
    trip = trip if isinstance(trip, Mapping) else {}
    seed = f"{trip.get('title', 'trip')}|{trip.get('destination', '')}"
    return "t-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]


def _recorded_aliases(trip: Mapping[str, Any]) -> list[str]:
    raw: list[Any] = []
    many = trip.get("legacy_trip_ids")
    if isinstance(many, (list, tuple)):
        raw.extend(many)
    elif many not in (None, ""):
        raise TripIdentityError("trip.json 的 legacy_trip_ids 必须是字符串数组。")
    one = trip.get("legacy_trip_id")
    if isinstance(one, str):
        raw.append(one)
    elif one not in (None, ""):
        raise TripIdentityError("trip.json 的 legacy_trip_id 必须是字符串。")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TripIdentityError("trip.json 的旧行程别名必须是字符串。")
        text = item.strip()
        if not text:
            continue
        if not _ID_RE.fullmatch(text):
            raise TripIdentityError(f"trip.json 中的旧行程别名格式非法：{text[:40]!r}")
        if text not in out:
            out.append(text)
    return out


def resolve_trip_identity(trip: Mapping[str, Any], trip_dir: str | Path | None = None) -> TripIdentity:
    """Resolve the canonical identity (+ explicit legacy aliases) of ``trip``.

    ``trip_dir`` is accepted for call-site symmetry / future diagnostics but is deliberately
    NOT part of the identity.
    """
    if not isinstance(trip, Mapping):
        raise TripIdentityError("trip 必须是 JSON 对象。")
    tid_raw = trip.get("trip_id")
    if tid_raw not in (None, "") and not isinstance(tid_raw, str):
        raise TripIdentityError("trip.json 的 trip_id 必须是字符串。")
    tid = str(tid_raw or "").strip()
    if tid and not _ID_RE.fullmatch(tid):
        raise TripIdentityError(f"trip.json 的 trip_id 格式非法：{tid[:40]!r}")
    source = "trip_id"
    if not tid:
        tid = derive_legacy_ledger_id(trip)
        source = "derived_legacy"
    aliases = tuple(a for a in _recorded_aliases(trip) if a != tid)
    return TripIdentity(trip_id=tid, legacy_ids=aliases, source=source)


def assert_same_trip(
    identity: TripIdentity,
    claimed_id: Any,
    *,
    context: str,
    allow_missing: bool = False,
) -> str:
    """Verify that data claiming ``claimed_id`` belongs to ``identity``; return the CANONICAL id.

    * exact match with ``identity.trip_id`` or an explicitly recorded alias -> ok;
    * empty / missing ``claimed_id`` -> ok only with ``allow_missing=True`` (legacy drafts
      that never carried an id), else ``TripIdentityError``;
    * anything else -> ``TripIdentityError`` naming ``context`` (e.g. ``"回家包外层"``,
      ``"账本草稿"``).  Comparison is exact (case-sensitive, whitespace-trimmed).
    """
    if not isinstance(identity, TripIdentity):
        raise TypeError("identity 必须是 resolve_trip_identity() 的返回值。")
    if claimed_id is not None and not isinstance(claimed_id, str):
        raise TripIdentityError(f"{context}：trip_id 必须是字符串。")
    text = str(claimed_id or "").strip()
    if not text:
        if allow_missing:
            return identity.trip_id
        raise TripIdentityError(f"{context}：缺少 trip_id，无法确认属于当前行程，已拒绝。")
    if identity.accepts(text):
        return identity.trip_id
    raise TripIdentityError(
        f"{context}：行程 ID（{text[:40]}）与当前行程（{identity.trip_id}）不匹配，拒绝跨行程写入。"
        "如确为本行程旧 ID，请在 trip.json 的 legacy_trip_ids 中显式登记后重试。"
    )
