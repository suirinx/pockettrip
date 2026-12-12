"""v5.0 state-I/O regression tests for schema_model, prepare_basemaps, and calendar_sync."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from boundary import CACHE_ROOT  # noqa: E402
from calendar_sync import (  # noqa: E402
    CalendarProviderError,
    CalendarResponseLost,
    GCalendarCLIProvider,
    apply_calendar_sync,
    event_travel_uid,
    load_state,
    logical_key,
    plan_calendar_sync,
    resolve_sync_binding,
    save_state,
    state_path,
)
from io_primitives import CorruptStateError, is_lock_held  # noqa: E402
import prepare_basemaps  # noqa: E402
from schema_model import (  # noqa: E402
    CorruptOperationError,
    PendingOperationError,
    assert_no_pending_ops,
    load_trip_with_context,
    migrate_trip_ids,
    trip_write_lock,
)
from trip_identity import assert_same_trip, derive_legacy_ledger_id, resolve_trip_identity  # noqa: E402


def _make_two_day_trip(*, with_ids: bool = True) -> dict:
    d1 = {
        "date": "2027-04-10",
        "city": "东京",
        "title": "新宿与涩谷",
        "stops": [
            {"name": "新宿站", "lat": 35.6896, "lon": 139.7006},
            {"name": "明治神宫", "lat": 35.6764, "lon": 139.6993},
        ],
    }
    d2 = {
        "date": "2027-04-11",
        "city": "东京",
        "title": "浅草与上野",
        "stops": [
            {"name": "浅草寺", "lat": 35.7148, "lon": 139.7967},
            {"name": "上野公园", "lat": 35.7140, "lon": 139.7741},
        ],
    }
    if with_ids:
        d1["day_id"] = "d1"
        d1["stops"][0]["stop_id"] = "d1-s01"
        d1["stops"][1]["stop_id"] = "d1-s02"
        d2["day_id"] = "d2"
        d2["stops"][0]["stop_id"] = "d2-s01"
        d2["stops"][1]["stop_id"] = "d2-s02"
    trip: dict = {
        "schema_version": 3 if with_ids else 2,
        "title": "东京两日轻行",
        "destination": "东京",
        "revision": "2027-04-01 手工初稿",
        "coord_system": "wgs84",
        "days": [d1, d2],
        "flights": [
            {
                "flight_id": "flt_01",
                "carrier": "NH",
                "flight_no": "NH968",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T17:30",
                "arr_local": "2027-04-10T21:15",
                "dep_tz": "Asia/Shanghai",
                "arr_tz": "Asia/Tokyo",
                "status": "booked",
            }
        ],
        "stays": [],
        "bookings": [],
    }
    if with_ids:
        trip["trip_id"] = "trp_v5state01"
    return trip


class FakeBasemapSource:
    def __init__(self, _cache: Path) -> None:
        self.snapshot = "testsnap0001"
        self.maxzoom = 14
        self.transfer = 1234
        self.requests = 4


class WindowedMockProvider:
    """In-memory calendar where ``list_managed_events`` can hide out-of-window events."""

    def __init__(
        self,
        events: list[dict] | None = None,
        *,
        account: str = "",
        support_get_event: bool = True,
        fail_get_event: bool = False,
    ) -> None:
        self.events: dict[str, dict] = {e["id"]: copy.deepcopy(e) for e in (events or [])}
        self.hidden_from_window: set[str] = set()
        self.account = account
        self._support_get_event = support_get_event
        self._fail_get_event = fail_get_event
        self.list_calls = 0
        self.get_calls: list[str] = []
        self.creates = 0
        self.updates = 0
        self.deletes = 0
        self._seq = 0

    def is_available(self) -> bool:
        return True

    def list_managed_events(self, calendar_id: str) -> list[dict]:
        self.list_calls += 1
        return [
            copy.deepcopy(e)
            for eid, e in self.events.items()
            if eid not in self.hidden_from_window
        ]

    def get_event(self, calendar_id: str, event_id: str) -> dict | None:
        self.get_calls.append(event_id)
        if self._fail_get_event:
            raise CalendarProviderError("temporary 503 during exact get")
        ev = self.events.get(event_id)
        return copy.deepcopy(ev) if ev is not None else None

    def create_event(self, calendar_id: str, event: dict) -> dict:
        self._seq += 1
        self.creates += 1
        eid = f"evt{self._seq:03d}"
        self.events[eid] = dict(copy.deepcopy(event), id=eid)
        return {"id": eid}

    def update_event(self, calendar_id: str, event_id: str, event: dict) -> dict:
        self.updates += 1
        assert event_id in self.events
        self.events[event_id] = dict(copy.deepcopy(event), id=event_id)
        return {"id": event_id}

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self.deletes += 1
        del self.events[event_id]


class NoGetMockProvider:
    """Provider that intentionally does NOT expose ``get_event``."""

    def __init__(self, inner: WindowedMockProvider) -> None:
        self._inner = inner

    def is_available(self) -> bool:
        return True

    def list_managed_events(self, calendar_id: str) -> list[dict]:
        return self._inner.list_managed_events(calendar_id)

    def create_event(self, calendar_id: str, event: dict) -> dict:
        return self._inner.create_event(calendar_id, event)

    def update_event(self, calendar_id: str, event_id: str, event: dict) -> dict:
        return self._inner.update_event(calendar_id, event_id, event)

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        self._inner.delete_event(calendar_id, event_id)


class SchemaModelV5Tests(unittest.TestCase):
    def setUp(self) -> None:
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="v5-stateio-")
        self.trip_dir = Path(self._tmp.name)
        self.trip_path = self.trip_dir / "trip.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_trip_write_lock_reentrant_and_already_locked_and_persistent(self) -> None:
        lock_file = self.trip_dir / ".trip.lock"
        with trip_write_lock(self.trip_dir) as lp1:
            self.assertEqual(lp1, lock_file)
            self.assertTrue(is_lock_held(lock_file))
            # Same-thread nested re-entrancy must not deadlock
            with trip_write_lock(self.trip_dir, timeout=0.2) as lp2:
                self.assertEqual(lp2, lock_file)
                self.assertTrue(is_lock_held(lock_file))
            self.assertTrue(is_lock_held(lock_file))
            # Explicit _already_locked=True
            with trip_write_lock(self.trip_dir, _already_locked=True) as lp3:
                self.assertEqual(lp3, lock_file)
            self.assertTrue(is_lock_held(lock_file))
        self.assertFalse(is_lock_held(lock_file))
        # Fixed lock file stays in place and is immediately re-acquirable
        self.assertTrue(lock_file.is_file())
        with trip_write_lock(self.trip_dir, timeout=0.2):
            pass

    def test_corrupt_ops_journal_is_kept_and_blocks_writes(self) -> None:
        self.trip_path.write_text(json.dumps(_make_two_day_trip(with_ids=False), ensure_ascii=False, indent=2), encoding="utf-8")
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        corrupt_file = ops_dir / "bkimp-corrupt.json"
        corrupt_bytes = b"{not valid json!!!"
        corrupt_file.write_bytes(corrupt_bytes)
        before_trip = self.trip_path.read_bytes()

        with self.assertRaises(CorruptOperationError) as ctx:
            migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertIsInstance(ctx.exception, PendingOperationError)
        self.assertIsInstance(ctx.exception, CorruptStateError)
        # File MUST be kept byte-for-byte in place (never deleted/reset) and trip untouched
        self.assertEqual(corrupt_file.read_bytes(), corrupt_bytes)
        self.assertEqual(self.trip_path.read_bytes(), before_trip)

    def test_unknown_version_ops_journal_is_kept_and_blocks_writes(self) -> None:
        self.trip_path.write_text(json.dumps(_make_two_day_trip(with_ids=False), ensure_ascii=False, indent=2), encoding="utf-8")
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        future_op = ops_dir / "op-future.json"
        future_payload = json.dumps({"schema": "travel.booking_import_op/v99", "status": "committed", "operation_id": "op-future"}).encode("utf-8")
        future_op.write_bytes(future_payload)

        with self.assertRaises(CorruptOperationError):
            migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertEqual(future_op.read_bytes(), future_payload)

        # Also blocks when schema is known but numeric version field is unknown
        future_op.unlink()
        ver_op = ops_dir / "op-v2.json"
        ver_payload = json.dumps({"schema": "solo-ledger-op/v1", "version": 2, "status": "committed"}).encode("utf-8")
        ver_op.write_bytes(ver_payload)
        with self.assertRaises(CorruptOperationError):
            assert_no_pending_ops(self.trip_dir)
        self.assertEqual(ver_op.read_bytes(), ver_payload)

    def test_migrate_ids_records_legacy_trip_ids_idempotently(self) -> None:
        raw = _make_two_day_trip(with_ids=False)
        raw["coord_system"] = "gcj02"
        raw["days"][0]["stops"][0]["lat"] = 30.656212
        raw["days"][0]["stops"][0]["lon"] = 104.081523
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        expected_legacy = derive_legacy_ledger_id(raw)
        self.assertTrue(expected_legacy.startswith("t-"))

        dry = migrate_trip_ids(self.trip_path, dry_run=True, allow_cache=True)
        self.assertTrue(dry["changed"])
        self.assertIn(expected_legacy, dry["legacy_trip_ids"])

        r1 = migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertTrue(r1["changed"])
        self.assertTrue(r1["trip_id"].startswith("trp_"))
        self.assertEqual(r1["legacy_trip_ids"], [expected_legacy])
        bytes_after_1 = self.trip_path.read_bytes()
        data1 = json.loads(bytes_after_1.decode("utf-8"))
        self.assertEqual(data1["legacy_trip_ids"], [expected_legacy])
        self.assertEqual(data1["days"][0]["stops"][0]["lat"], 30.656212)  # GCJ-02 preserved
        self.assertEqual(data1["revision"], "2027-04-01 手工初稿")

        # trip_identity accepts both the new trip_id and the recorded legacy_trip_id
        ident = resolve_trip_identity(data1, self.trip_dir)
        self.assertEqual(ident.trip_id, r1["trip_id"])
        self.assertIn(expected_legacy, ident.legacy_ids)
        self.assertEqual(assert_same_trip(ident, expected_legacy, context="test"), r1["trip_id"])

        # Second --apply is a byte-identical no-op
        r2 = migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertFalse(r2["changed"])
        self.assertEqual(r2["legacy_trip_ids"], [expected_legacy])
        self.assertEqual(self.trip_path.read_bytes(), bytes_after_1)

    def test_load_trip_with_context_basemap_expansion_does_not_mutate_source(self) -> None:
        raw = _make_two_day_trip(with_ids=True)
        bm_rel = "assets/basemaps/d1.json"
        bm_file = self.trip_dir / bm_rel
        bm_file.parent.mkdir(parents=True, exist_ok=True)
        bm_file.write_text(json.dumps({"layers": ["water", "roads"]}, ensure_ascii=False), encoding="utf-8")
        raw["days"][0]["basemap"] = bm_rel
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        on_disk_before = self.trip_path.read_bytes()

        trip, ctx, _ = load_trip_with_context(self.trip_path, allow_cache=True)
        # In-memory normalized copy has expanded basemap + original ref
        self.assertIsInstance(trip["days"][0]["basemap"], dict)
        self.assertEqual(trip["days"][0]["basemap_ref"], bm_rel)
        # Source raw snapshot and on-disk file retain the unexpanded string path
        self.assertEqual(ctx["source_raw"]["days"][0]["basemap"], bm_rel)
        self.assertEqual(self.trip_path.read_bytes(), on_disk_before)


class PrepareBasemapsV5Tests(unittest.TestCase):
    def setUp(self) -> None:
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="v5-basemaps-")
        self.trip_dir = Path(self._tmp.name)
        self.trip_path = self.trip_dir / "trip.json"
        self.trip_path.write_text(json.dumps(_make_two_day_trip(with_ids=True), ensure_ascii=False, indent=2), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _dummy_img(self, width: int = 32, height: int = 32) -> tuple[Image.Image, int, int]:
        return Image.new("RGB", (width, height), "#F3EFE6"), 1, 12

    def test_basemap_commit_skips_when_days_swapped_and_keeps_download_lock_free(self) -> None:
        swapped_once = {"done": False}
        lock_free_verified = {"ok": False}

        def fake_draw(source, bounds, width=prepare_basemaps.W, height=prepare_basemaps.H):
            if not swapped_once["done"]:
                swapped_once["done"] = True
                # Verify download phase does NOT hold .trip.lock: acquire it cleanly in-process & check
                self.assertFalse(is_lock_held(self.trip_dir / ".trip.lock"))
                with trip_write_lock(self.trip_dir, timeout=0.5):
                    cur = json.loads(self.trip_path.read_text(encoding="utf-8"))
                    # Swap Day 1 and Day 2 itineraries while keeping d1/d2 dates
                    cur["days"][0]["stops"], cur["days"][1]["stops"] = cur["days"][1]["stops"], cur["days"][0]["stops"]
                    self.trip_path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
                    lock_free_verified["ok"] = True
            return self._dummy_img()

        with mock.patch.object(prepare_basemaps, "Source", FakeBasemapSource), \
             mock.patch.object(prepare_basemaps, "draw_page", side_effect=fake_draw):
            res = prepare_basemaps.prepare_trip_basemaps(self.trip_path, allow_cache=True, allow_offline_fallback=False)

        self.assertTrue(res["ok"])
        self.assertTrue(lock_free_verified["ok"])
        self.assertEqual(res["applied_patches"], 0)
        # Both daily patches + overview patch skipped due to footprint mismatch
        self.assertEqual(len(res["skipped_patches"]), 3)
        after = json.loads(self.trip_path.read_text(encoding="utf-8"))
        self.assertNotIn("atlas_basemaps", after["days"][0])
        self.assertNotIn("atlas_basemaps", after["days"][1])
        self.assertNotIn("overview_basemap", after)

    def test_basemap_commit_preserves_concurrently_committed_fields(self) -> None:
        injected = {"done": False}

        def fake_draw(source, bounds, width=prepare_basemaps.W, height=prepare_basemaps.H):
            if not injected["done"]:
                injected["done"] = True
                # Simulate a concurrent booking_import committing a stay + bumping data_revision mid-download
                with trip_write_lock(self.trip_dir, timeout=0.5):
                    cur = json.loads(self.trip_path.read_text(encoding="utf-8"))
                    cur["stays"].append({"id": "stay-new", "name": "并发写入胶囊旅馆", "nights": ["2027-04-10"]})
                    cur["data_revision"] = 7
                    self.trip_path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._dummy_img()

        with mock.patch.object(prepare_basemaps, "Source", FakeBasemapSource), \
             mock.patch.object(prepare_basemaps, "draw_page", side_effect=fake_draw):
            res = prepare_basemaps.prepare_trip_basemaps(self.trip_path, allow_cache=True, allow_offline_fallback=False)

        self.assertTrue(res["ok"])
        self.assertEqual(res["applied_patches"], 3)  # d1 + d2 + overview
        self.assertEqual(res["skipped_patches"], [])
        after = json.loads(self.trip_path.read_text(encoding="utf-8"))
        # Concurrent booking fields preserved!
        self.assertEqual(after["data_revision"], 7)
        self.assertEqual(len(after["stays"]), 1)
        self.assertEqual(after["stays"][0]["id"], "stay-new")
        # Basemaps applied cleanly!
        self.assertIn("overview_basemap", after)
        self.assertTrue(after["days"][0].get("atlas_basemaps"))
        self.assertTrue(after["days"][1].get("atlas_basemaps"))

    def test_basemap_commit_refuses_when_pending_or_corrupt_ops_exist(self) -> None:
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        pending_file = ops_dir / "bkimp-1.json"
        pending_file.write_text(
            json.dumps({"schema": "travel.booking_import_op/v1", "operation_id": "bkimp-1", "status": "pending"}),
            encoding="utf-8",
        )
        before_bytes = self.trip_path.read_bytes()

        with mock.patch.object(prepare_basemaps, "Source", FakeBasemapSource), \
             mock.patch.object(prepare_basemaps, "draw_page", side_effect=lambda *a, **kw: self._dummy_img()):
            with self.assertRaises(PendingOperationError):
                prepare_basemaps.prepare_trip_basemaps(self.trip_path, allow_cache=True, allow_offline_fallback=False)
        self.assertEqual(self.trip_path.read_bytes(), before_bytes)


class CalendarSyncV5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-demo-city"
        self.trip_dir.mkdir(parents=True, exist_ok=True)
        self.trip = _make_two_day_trip(with_ids=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_bound_account_resolved_before_provider_and_switch_conflicts(self) -> None:
        prov_a = WindowedMockProvider(account="work")
        plan1 = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, account="work")
        r1 = apply_calendar_sync(plan1, prov_a, trip_dir=self.trip_dir)
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(load_state(self.trip_dir)["account"], "work")

        # 1) Omitting --account resolves to bound account "work" BEFORE constructing provider
        binding = resolve_sync_binding(self.trip_dir, account="", calendar_id="primary", trip_id="trp_v5state01")
        self.assertFalse(binding["conflict"])
        self.assertEqual(binding["account"], "work")
        # If caller passes a provider constructed with empty account (system default), apply refuses BEFORE remote calls!
        prov_default = WindowedMockProvider(account="")
        plan_inherit = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, account="")
        self.assertEqual(plan_inherit["account"], "work")
        r_bad_prov = apply_calendar_sync(plan_inherit, prov_default, trip_dir=self.trip_dir)
        self.assertFalse(r_bad_prov["ok"])
        self.assertTrue(r_bad_prov.get("binding_mismatch"))
        self.assertEqual(prov_default.list_calls, 0)

        # 2) Explicit --account differing from bound => conflict, zero remote calls, no silent switch
        prov_b = WindowedMockProvider(account="personal")
        binding_b = resolve_sync_binding(self.trip_dir, account="personal", calendar_id="primary", trip_id="trp_v5state01")
        self.assertTrue(binding_b["conflict"])
        plan_b = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, account="personal", provider=prov_b)
        self.assertTrue(plan_b["binding_mismatch"])
        self.assertTrue(plan_b["conflict"])
        self.assertEqual(prov_b.list_calls, 0)
        r_b = apply_calendar_sync(plan_b, prov_b, trip_dir=self.trip_dir)
        self.assertFalse(r_b["ok"])
        self.assertTrue(r_b.get("conflict"))
        self.assertEqual(prov_b.list_calls, 0)
        self.assertEqual(prov_b.creates, 0)
        # State stays bound to "work"
        self.assertEqual(load_state(self.trip_dir)["account"], "work")

    def test_out_of_window_known_id_exact_lookup_not_recreated(self) -> None:
        prov = WindowedMockProvider(account="work")
        r1 = apply_calendar_sync(
            plan_calendar_sync(self.trip, trip_dir=self.trip_dir, account="work"),
            prov,
            trip_dir=self.trip_dir,
        )
        self.assertTrue(r1["ok"])
        initial_count = len(prov.events)
        dep_uid = logical_key("trp_v5state01", "flt_01", "departure")
        dep_rid = load_state(self.trip_dir)["events"][dep_uid]["remote_event_id"]

        # Hide dep event from window search (simulates event outside -60/+450d window)
        prov.hidden_from_window.add(dep_rid)

        # Case A: provider supports exact get_event -> finds it, updates in place, NEVER recreates!
        moved = copy.deepcopy(self.trip)
        moved["flights"][0]["dep_local"] = "2027-04-10T19:00"
        moved["flights"][0]["arr_local"] = "2027-04-10T22:45"
        r2 = apply_calendar_sync(
            plan_calendar_sync(moved, trip_dir=self.trip_dir, provider=prov),
            prov,
            trip_dir=self.trip_dir,
        )
        self.assertTrue(r2["ok"])
        self.assertIn(dep_rid, prov.get_calls)
        self.assertEqual(r2["counts"]["create"], 0)
        self.assertEqual(r2["counts"]["update"], 2)  # departure + checkin updated in place
        self.assertEqual(len(prov.events), initial_count)

        # Case B: exact lookup errors / cannot confirm -> returns conflict instead of recreating!
        prov._fail_get_event = True
        r3 = apply_calendar_sync(
            plan_calendar_sync(moved, trip_dir=self.trip_dir),
            prov,
            trip_dir=self.trip_dir,
        )
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["counts"]["create"], 0)
        self.assertEqual(r3["counts"]["conflict"], 1)
        self.assertEqual(len(prov.events), initial_count)

        # Case C: provider has NO get_event method -> returns conflict instead of recreating!
        no_get = NoGetMockProvider(prov)
        r4 = apply_calendar_sync(
            plan_calendar_sync(moved, trip_dir=self.trip_dir),
            no_get,
            trip_dir=self.trip_dir,
        )
        self.assertTrue(r4["ok"])
        self.assertEqual(r4["counts"]["create"], 0)
        self.assertEqual(r4["counts"]["conflict"], 1)
        self.assertEqual(len(prov.events), initial_count)

    def test_corrupt_calendar_state_preserved_and_raises(self) -> None:
        sp = state_path(self.trip_dir)
        sp.parent.mkdir(parents=True, exist_ok=True)
        bad_bytes = b'{"schema_version": 1, "events": '  # truncated JSON
        sp.write_bytes(bad_bytes)

        with self.assertRaises(CorruptStateError):
            load_state(self.trip_dir)
        with self.assertRaises(CorruptStateError):
            resolve_sync_binding(self.trip_dir)
        with self.assertRaises(CorruptStateError):
            plan_calendar_sync(self.trip, trip_dir=self.trip_dir)
        # File MUST remain byte-for-byte untouched
        self.assertEqual(sp.read_bytes(), bad_bytes)

        # Valid JSON with wrong structure (events is a list) also raises and preserves file
        bad_struct = b'{"schema_version": 1, "events": []}'
        sp.write_bytes(bad_struct)
        with self.assertRaises(CorruptStateError):
            load_state(self.trip_dir)
        self.assertEqual(sp.read_bytes(), bad_struct)

    def test_gcalendar_cli_provider_get_event_semantics(self) -> None:
        def runner(cmd, **kw):
            eid = cmd[3]
            if eid == "active-1":
                return mock.MagicMock(
                    returncode=0,
                    stdout=json.dumps({
                        "id": "active-1",
                        "summary": "[Travel] 测试",
                        "description": "travel-uid: trp_v5state01:flt_01:departure:1@travel.local",
                        "start": "2027-04-10T17:30+08:00",
                        "end": "2027-04-10T21:15+09:00",
                    }),
                    stderr="",
                )
            if eid == "gone-404":
                return mock.MagicMock(returncode=1, stdout="", stderr="googleapi: Error 404: Event not found, notFound")
            if eid == "gone-410":
                return mock.MagicMock(returncode=1, stdout="", stderr="googleapi: Error 410: Resource has been deleted, deleted")
            if eid == "proxy-404":
                return mock.MagicMock(returncode=1, stdout="", stderr="proxy HTTP 404 no route to upstream")
            if eid == "bare-http-404":
                return mock.MagicMock(returncode=1, stdout="", stderr="HTTP 404 Not Found")
            if eid == "cancelled-1":
                return mock.MagicMock(returncode=0, stdout=json.dumps({"id": "cancelled-1", "status": "cancelled"}), stderr="")
            if eid == "cli-not-found":
                return mock.MagicMock(returncode=127, stdout="", stderr="gcalendar: command not found: readonly get")
            return mock.MagicMock(returncode=1, stdout="", stderr="unknown subcommand: get")

        prov = GCalendarCLIProvider(account="work", runner=runner)
        ev = prov.get_event("primary", "active-1")
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev["id"], "active-1")
        self.assertEqual(event_travel_uid(ev), "trp_v5state01:flt_01:departure:1@travel.local")
        self.assertIsNone(prov.get_event("primary", "gone-404"))
        self.assertIsNone(prov.get_event("primary", "gone-410"))
        self.assertIsNone(prov.get_event("primary", "cancelled-1"))
        # P0-F: generic proxy/upstream 404 MUST raise CalendarProviderError (NEVER None -> recreate!)
        with self.assertRaises(CalendarProviderError):
            prov.get_event("primary", "proxy-404")
        with self.assertRaises(CalendarProviderError):
            prov.get_event("primary", "bare-http-404")
        with self.assertRaises(CalendarProviderError):
            prov.get_event("primary", "unsupported-cmd")
        # P0-07: CLI 'command not found' MUST raise CalendarProviderError (NEVER return None -> recreate!)
        with self.assertRaises(CalendarProviderError):
            prov.get_event("primary", "cli-not-found")

    def test_p0_07_timeout_with_same_uid_duplicate_marks_conflict_never_rebinds(self) -> None:
        # Astra exact repro: bound event 'evt_bound' is outside window and get_event times out;
        # window contains a DIFFERENT event 'evt_dup' with the same travel_uid.
        # plan_calendar_sync MUST emit conflict and NEVER update evt_dup!
        base_plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[], account="work")
        m0 = base_plan["milestones"][0]
        uid = m0["travel_uid"]
        key = m0["travel_uid"]

        save_state(
            self.trip_dir,
            {
                "schema_version": 1,
                "trip_id": base_plan["trip_id"],
                "account": "work",
                "calendar_id": "primary",
                "updated_at": "2027-04-01T00:00:00Z",
                "events": {
                    key: {
                        "travel_uid": uid,
                        "remote_event_id": "evt_bound",
                        "payload_hash": "old-hash",
                        "status": "synced",
                    }
                },
            },
        )

        class TimeoutWithDupProvider:
            account = "work"

            def list_managed_events(self, calendar_id):
                return [
                    {
                        "id": "evt_dup",
                        "summary": "[Travel] 副本",
                        "description": f"travel-uid: {uid}\npayload-hash: stale",
                        "start": "2027-04-10T17:30+08:00",
                        "end": "2027-04-10T21:15+09:00",
                    }
                ]

            def get_event(self, calendar_id, event_id):
                raise CalendarProviderError("request timed out")

        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, provider=TimeoutWithDupProvider(), account="work")
        acts = [a for a in plan["actions"] if a.get("travel_uid") == uid]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["action"], "conflict")
        self.assertEqual(acts[0]["remote_event_id"], "evt_bound")
        self.assertFalse(any(a["action"] == "update" and a.get("remote_event_id") == "evt_dup" for a in plan["actions"]))

    def test_p0_f_proxy_404_and_lost_create_response_never_duplicate(self) -> None:
        # Astra P0-F counterexample 1: bound event gets "proxy HTTP 404 no route to upstream" -> conflict, NOT create!
        base_plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[], account="work")
        m0 = base_plan["milestones"][0]
        uid = m0["travel_uid"]
        key = m0["logical_key"]

        save_state(
            self.trip_dir,
            {
                "schema_version": 1,
                "trip_id": base_plan["trip_id"],
                "account": "work",
                "calendar_id": "primary",
                "updated_at": "2027-04-01T00:00:00Z",
                "events": {
                    key: {
                        "travel_uid": uid,
                        "remote_event_id": "evt_bound",
                        "payload_hash": m0["payload_hash"],
                        "status": "synced",
                    }
                },
            },
        )

        def proxy_404_runner(cmd, **kw):
            if cmd[1:3] == ["readonly", "search"]:
                return mock.MagicMock(returncode=0, stdout=json.dumps({"events": []}), stderr="")
            if cmd[1:3] == ["readonly", "get"]:
                return mock.MagicMock(returncode=1, stdout="", stderr="proxy HTTP 404 no route to upstream")
            return mock.MagicMock(returncode=0, stdout="1.0.0", stderr="")

        prov_proxy = GCalendarCLIProvider(account="work", runner=proxy_404_runner)
        plan_proxy = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, provider=prov_proxy, account="work")
        acts = [a for a in plan_proxy["actions"] if a.get("logical_key") == key]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["action"], "conflict")

        # Astra P0-F counterexample 2: create_event commits remotely but response is lost AND list window
        # does not yet return it -> MUST call create_event ONLY ONCE, persist pending_create, and return conflict!
        state_path(self.trip_dir).unlink(missing_ok=True)
        single_plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[], account="work")
        single_plan["milestones"] = [single_plan["milestones"][0]]

        class LostCreateNotInWindowProvider:
            account = "work"

            def __init__(self) -> None:
                self.create_calls = 0

            def list_managed_events(self, calendar_id):
                return []

            def create_event(self, calendar_id, event):
                self.create_calls += 1
                raise CalendarResponseLost("connection dropped after server created event")

        prov_lost = LostCreateNotInWindowProvider()
        res = apply_calendar_sync(single_plan, prov_lost, trip_dir=self.trip_dir)
        self.assertEqual(prov_lost.create_calls, 1, "MUST NEVER call create_event() twice on lost response!")
        self.assertFalse(res["ok"])
        self.assertEqual(res["counts"]["conflict"], 1)
        self.assertEqual(res["applied"][0]["action"], "conflict")
        st_after = load_state(self.trip_dir)
        self.assertEqual(st_after["events"][key]["status"], "pending_create")

        # Subsequent sync while still absent from window MUST remain conflict (never auto-create a duplicate!)
        plan_next = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[], account="work")
        acts_next = [a for a in plan_next["actions"] if a.get("logical_key") == key]
        self.assertEqual(acts_next[0]["action"], "conflict")

    def test_signoff_p0_f_lost_create_plus_failed_or_incomplete_lookup_never_duplicates(self) -> None:
        # Astra Sign-Off P0-F exact repro:
        # Round 1: create_event commits remotely but response is lost, AND immediate re-list times out
        # OR returns list_incomplete=True -> pending_create MUST already be persisted before lookup!
        # Round 2: remote list still temporarily misses the event -> MUST stay conflict & NEVER call create_event twice!
        for mode in ("timeout", "list_incomplete"):
            with self.subTest(lookup_failure=mode):
                state_path(self.trip_dir).unlink(missing_ok=True)
                single_plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[], account="work")
                single_plan["milestones"] = [single_plan["milestones"][0]]
                key = single_plan["milestones"][0]["logical_key"]

                class LostCreateAndBadLookupProvider:
                    account = "work"

                    def __init__(self) -> None:
                        self.create_calls = 0
                        self.list_calls = 0
                        self.list_incomplete = False

                    def list_managed_events(self, calendar_id):
                        self.list_calls += 1
                        if self.list_calls == 2:
                            if mode == "timeout":
                                raise TimeoutError("follow-up search timed out")
                            self.list_incomplete = True
                            return []
                        self.list_incomplete = False
                        return []

                    def create_event(self, calendar_id, event):
                        self.create_calls += 1
                        raise CalendarResponseLost("socket dropped after server committed")

                prov = LostCreateAndBadLookupProvider()
                r1 = apply_calendar_sync(single_plan, prov, trip_dir=self.trip_dir)
                self.assertFalse(r1["ok"])
                self.assertEqual(prov.create_calls, 1)
                st1 = load_state(self.trip_dir)
                self.assertEqual(st1["events"][key]["status"], "pending_create")

                # Round 2: remote still doesn't return event -> MUST stay conflict & NOT call create_event again!
                p2 = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, provider=prov, account="work")
                p2["milestones"] = [single_plan["milestones"][0]]
                r2 = apply_calendar_sync(p2, prov, trip_dir=self.trip_dir)
                self.assertEqual(prov.create_calls, 1, f"create_event called twice in mode={mode}!")
                acts2 = [a for a in r2["applied"] if a.get("logical_key") == key]
                self.assertEqual(len(acts2), 1)
                self.assertEqual(acts2[0]["action"], "conflict")


if __name__ == "__main__":
    unittest.main()
