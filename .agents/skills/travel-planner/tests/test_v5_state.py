"""v5.0 state, archive, intake, ledger/booking_import .ops, and homecoming-pack tests."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import booking_import  # noqa: E402
from boundary import BoundaryError, CACHE_ROOT, PROJECT_ROOT  # noqa: E402
from city_cards import archive_city_cards, extract_city_cards, query_city_cards  # noqa: E402
import home_pack  # noqa: E402
from home_pack import (  # noqa: E402
    HomePackConflictError,
    HomePackIdentityError,
    HomePackValidationError,
    apply_home,
    preview_home,
)
from intake import parse_raw_guide, write_intake_draft  # noqa: E402
from io_primitives import CorruptStateError  # noqa: E402
import ledger as ledger_mod  # noqa: E402
import recap as recap_mod  # noqa: E402
from recap import (  # noqa: E402
    BaselineConflictError,
    CheckinOwnershipError,
    apply_preference_updates,
    archive_trip_to_library,
    build_trip_recap,
    check_preference_apply,
    propose_preference_updates,
)
from schema_model import normalize_trip  # noqa: E402
from trip_identity import derive_legacy_ledger_id  # noqa: E402


def _make_junction(link_path: Path, target_dir: Path) -> bool:
    if os.name == "nt":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            capture_output=True,
            text=True,
        )
        return res.returncode == 0
    os.symlink(target_dir, link_path, target_is_directory=True)
    return True


def _remove_link(link_path: Path) -> None:
    if link_path.is_symlink() or (hasattr(link_path, "is_junction") and link_path.is_junction()):
        try:
            os.rmdir(link_path)
        except OSError:
            try:
                link_path.unlink()
            except OSError:
                pass


def _v5_trip(trip_id: str = "trp_v5state01", legacy_ids: list[str] | None = None) -> dict:
    trip: dict = {
        "schema_version": 3,
        "trip_id": trip_id,
        "data_revision": 3,
        "title": "大阪京都独行样板",
        "destination": "大阪",
        "region": "Japan",
        "budget": {"currency": "CNY", "range": "2,000–3,000（单人）"},
        "flights": [
            {
                "flight_id": "flt-out",
                "carrier": "Spring",
                "flight_no": "9C8589",
                "dep_iata": "PVG",
                "arr_iata": "KIX",
                "dep_local": "2027-04-10T08:30",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T11:45",
                "arr_tz": "Asia/Tokyo",
                "status": "booked",
            },
            {
                "flight_id": "flt-back",
                "carrier": "Spring",
                "flight_no": "9C8590",
                "dep_iata": "KIX",
                "arr_iata": "PVG",
                "dep_local": "2027-04-12T19:00",
                "dep_tz": "Asia/Tokyo",
                "arr_local": "2027-04-12T20:40",
                "arr_tz": "Asia/Shanghai",
                "status": "booked",
            },
        ],
        "stays": [
            {
                "id": "stay-namba",
                "nights": ["2027-04-10", "2027-04-11"],
                "name": "难波胶囊床位",
                "local": "Namba Capsule",
                "city": "大阪",
                "price": "JPY 3,200/晚",
                "source": "https://example.com/capsule/123?token=SECRET_Q&pnr=ABC999#top",
                "verified_at": "2027-04-01",
            }
        ],
        "shopping": [
            {
                "group": "药妆",
                "items": [
                    {"item_id": "sh-01", "name": "眼药水", "weight_g": 45},
                ],
            }
        ],
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "大阪",
                "stops": [
                    {
                        "stop_id": "s01",
                        "name": "大阪城公园",
                        "local": "大阪城公園",
                        "start": "14:00",
                        "end": "16:00",
                        "url": "https://osakacastle.example/info?booking_ref=ZX999",
                        "verified_at": "2027-04-01",
                    },
                    {
                        "stop_id": "s02",
                        "name": "道顿堀夜市",
                        "local": "道頓堀",
                        "start": "18:00",
                        "end": "20:00",
                        "optional": True,
                    },
                ],
                "meals": [
                    {
                        "meal_id": "m01",
                        "meal": "晚餐",
                        "time": "18:30",
                        "picks": [
                            {"cand_id": "c01", "name": "一兰拉面", "price": "JPY 1,000", "verified_at": "2027-04-01"},
                            {
                                "cand_id": "c02",
                                "name": "章鱼烧老店",
                                "price": "JPY 700",
                                "url": "https://takoyaki.example/menu?session=SECRET_SESS",
                                "verified_at": "2027-04-01",
                            },
                        ],
                    }
                ],
            },
            {
                "day_id": "d2",
                "date": "2027-04-11",
                "city": "京都",
                "stops": [
                    {
                        "stop_id": "s01",  # Intentionally same stop_id as d1 to verify day_id+stop_id disambiguation!
                        "name": "伏见稻荷大社",
                        "local": "伏見稲荷大社",
                        "start": "07:30",
                        "end": "09:30",
                        "verified_at": "2027-04-01",
                    }
                ],
                "meals": [],
            },
        ],
    }
    if legacy_ids is not None:
        trip["legacy_trip_ids"] = list(legacy_ids)
    return trip


class TestIntakeSecurityAndDryRun(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v5-intake-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-demo"
        self.trip_dir.mkdir()
        (self.trip_dir / "trip.json").write_text('{"title":"orig"}\n', encoding="utf-8")

    def tearDown(self):
        _remove_link(self.tmp_root / "alias_priv")
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_refuses_reading_private_and_sensitive_paths(self):
        priv_dir = self.trip_dir / "private"
        priv_dir.mkdir()
        priv_note = priv_dir / "voucher_note.md"
        priv_note.write_text("# Day 1\n- 浅草寺 PNR: SECRET123\n", encoding="utf-8")

        with self.assertRaises(BoundaryError):
            parse_raw_guide(priv_note)
        with self.assertRaises(BoundaryError):
            write_intake_draft(priv_note, self.trip_dir, allow_cache=True)

        # Sensitive filename outside private/ also refused
        sens_file = self.tmp_root / "passport_notes.txt"
        sens_file.write_text("Day 1\n- 景点A\n", encoding="utf-8")
        with self.assertRaises(BoundaryError):
            parse_raw_guide(sens_file)

        # Junction pointing into private/ must also be refused
        alias = self.tmp_root / "alias_priv"
        if _make_junction(alias, priv_dir):
            with self.assertRaises(BoundaryError):
                parse_raw_guide(alias / "voucher_note.md")

    def test_dry_run_and_exact_target_blocks_symlink_redirect(self):
        pub_note = self.tmp_root / "rough.md"
        pub_note.write_text("Day 1\n- 浅草寺\n- 秋叶原\n", encoding="utf-8")

        prev = write_intake_draft(pub_note, self.trip_dir, allow_cache=True, dry_run=True)
        self.assertTrue(prev["ok"])
        self.assertTrue(prev["dry_run"])
        self.assertFalse((self.trip_dir / "intake_draft.json").exists())

        # Simulate intake_draft.json being a symlink -> assert_exact_file_target blocks write
        with mock.patch("boundary._is_link_or_junction", side_effect=lambda p: Path(p).name == "intake_draft.json"):
            with self.assertRaises(BoundaryError):
                write_intake_draft(pub_note, self.trip_dir, allow_cache=True)
        self.assertEqual((self.trip_dir / "trip.json").read_text(encoding="utf-8"), '{"title":"orig"}\n')


class TestArchiveEvidenceAndCorruption(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v5-archive-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-demo"
        self.trip_dir.mkdir()
        self.lib_dir = self.tmp_root / "library"
        self.prefs_copy = self.tmp_root / "preferences.md"
        shutil.copyfile(PROJECT_ROOT / "preferences.example.md", self.prefs_copy)

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_legacy_hotels_only_no_typeerror_and_query_params_stripped(self):
        legacy_trip = {
            "title": "旧版行程",
            "destination": "大阪",
            "hotels": [
                {
                    "name": "旧版青旅",
                    "area": "难波",
                    "price": "CNY 120",
                    "reason": "近地铁",
                    "url": "https://hotel.example/room?token=SUPERSECRET&pnr=AB12CD#book",
                    "verified_at": "2027-04-01",
                }
            ],
            "days": [],
        }
        cards = extract_city_cards(legacy_trip)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["source"], "https://hotel.example/room")
        self.assertNotIn("SUPERSECRET", json.dumps(cards, ensure_ascii=False))
        self.assertEqual(cards[0]["last_visited"], "")
        self.assertEqual(cards[0]["status"], "verified")

        trip = _v5_trip()
        cards2 = extract_city_cards(trip, visited_date="2027-04-12")
        dumped = json.dumps(cards2, ensure_ascii=False)
        self.assertNotIn("SECRET_Q", dumped)
        self.assertNotIn("SECRET_SESS", dumped)
        self.assertNotIn("booking_ref", dumped)
        # No per-entity check-in evidence -> ZERO cards stamped with last_visited!
        self.assertTrue(all(c["last_visited"] == "" for c in cards2))

    def test_future_plan_date_no_negative_age_and_unflown_zero_km(self):
        trip = _v5_trip()
        trip["days"][0]["date"] = "2027-05-21"
        trip["days"][1]["date"] = "2027-01-16"
        for s in trip["stays"]:
            s["verified_at"] = ""
        for d in trip["days"]:
            for st in d["stops"]:
                st["verified_at"] = ""
            for m in d["meals"]:
                for p in m["picks"]:
                    p["verified_at"] = ""

        # Dry-run writes nothing
        dr = archive_trip_to_library(trip, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True, dry_run=True)
        self.assertTrue(dr["dry_run"])
        self.assertFalse(self.lib_dir.exists())

        # Actual archive without flown_flight_ids: booked flights must contribute 0.0 km!
        res = archive_trip_to_library(trip, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertEqual(res["flights_archive"]["flown_flights"], 0)
        self.assertEqual(res["flights_archive"]["total_distance_km"], 0.0)
        f_doc = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertTrue(all(f["flown"] is False and f["distance_km"] is None for f in f_doc["flights"]))

        # Querying on 2027-04-17 before future 2027-05-21 plan date: never negative age_days!
        q = query_city_cards("大阪", library_root=self.lib_dir, as_of="2027-04-17", allow_cache=True)
        self.assertGreater(q["count"], 0)
        for c in q["cards"]:
            self.assertIsNone(c["age_days"])
            self.assertTrue(c["needs_reverify"])

    def test_corrupt_archive_file_blocks_all_writes_and_preserves_history(self):
        trip = _v5_trip()
        # Plant a corrupt city card file BEFORE any other archive file exists
        cc_dir = self.lib_dir / "city_cards"
        cc_dir.mkdir(parents=True)
        corrupt_path = cc_dir / "osaka.json"
        corrupt_bytes = b"{BROKEN_JSON_DO_NOT_WIPE"
        corrupt_path.write_bytes(corrupt_bytes)

        with self.assertRaises(CorruptStateError):
            archive_trip_to_library(trip, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)

        # Corrupt file is untouched AND no partial flights/spend/visits files were written!
        self.assertEqual(corrupt_path.read_bytes(), corrupt_bytes)
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())
        self.assertFalse((self.lib_dir / "spend_archive.json").exists())
        self.assertFalse((self.lib_dir / "visits_archive.json").exists())
        self.assertFalse((self.trip_dir / "recap.md").exists())

        with self.assertRaises(CorruptStateError):
            query_city_cards("大阪", library_root=self.lib_dir, allow_cache=True)

    def test_custom_category_folded_and_content_addressed_pref_ids_stable(self):
        trip = _v5_trip()
        # Write a ledger event with a sensitive custom category name
        ledger_mod.apply_merge_ledger(
            self.trip_dir,
            [{
                "event_id": "ev-secret-cat",
                "ts": "2027-04-10T10:00:00Z",
                "kind": "expense",
                "amount_minor": 10000,
                "currency": "CNY",
                "fx_to_base": "1",
                "category": "护照续签SECRET99",
                "source": "manual",
            }],
            expected_trip_id=trip["trip_id"],
            allow_cache=True,
        )
        lsum = ledger_mod.summarize_ledger(ledger_mod.load_ledger(self.trip_dir, allow_cache=True), trip=trip)
        rec = build_trip_recap(trip, trip_dir=self.trip_dir, ledger_summary=lsum)
        self.assertNotIn("SECRET99", json.dumps(rec, ensure_ascii=False))
        self.assertIn("其他", rec["spend"]["by_category"])

        # Proposal IDs are P-<sha12>; adding another expense changes spend ID but keeps stay ID stable!
        p1 = propose_preference_updates(trip, rec, prefs_path=self.prefs_copy)
        by_kind_1 = {p["kind"]: p["proposal_id"] for p in p1["proposals"]}
        self.assertRegex(by_kind_1["spend"], r"^P-[0-9a-f]{12}$")
        self.assertRegex(by_kind_1["stay"], r"^P-[0-9a-f]{12}$")

        # Add another expense -> spend proposal text & ID change, stay ID stays identical
        ledger_mod.apply_merge_ledger(
            self.trip_dir,
            [{
                "event_id": "ev-extra",
                "ts": "2027-04-10T14:00:00Z",
                "kind": "expense",
                "amount_minor": 50000,
                "currency": "CNY",
                "fx_to_base": "1",
                "category": "餐饮",
                "source": "manual",
            }],
            expected_trip_id=trip["trip_id"],
            allow_cache=True,
        )
        rec2 = build_trip_recap(trip, trip_dir=self.trip_dir)
        p2 = propose_preference_updates(trip, rec2, prefs_path=self.prefs_copy)
        by_kind_2 = {p["kind"]: p["proposal_id"] for p in p2["proposals"]}
        self.assertNotEqual(by_kind_1["spend"], by_kind_2["spend"])
        self.assertEqual(by_kind_1["stay"], by_kind_2["stay"])

        # Old spend ID is REJECTED against new recap even with matching prefs SHA!
        with self.assertRaises(ValueError):
            check_preference_apply(
                [by_kind_1["spend"]], (trip, rec2), prefs_path=self.prefs_copy, expected_prefs_sha256=p2["prefs_sha256"]
            )
        # Validating stay ID succeeds read-only
        chk = check_preference_apply(
            [by_kind_1["stay"]], (trip, rec2), prefs_path=self.prefs_copy, expected_prefs_sha256=p2["prefs_sha256"]
        )
        self.assertTrue(chk["ok"])
        # Applying stay ID writes under lock
        ap = apply_preference_updates(
            [by_kind_1["stay"]], (trip, rec2), prefs_path=self.prefs_copy, expected_prefs_sha256=p2["prefs_sha256"]
        )
        self.assertTrue(ap["changed"])
        self.assertEqual(ap["applied_ids"], [by_kind_1["stay"]])

    def test_unattributed_and_cross_trip_checkins_rejected(self):
        trip = _v5_trip()
        with self.assertRaises(CheckinOwnershipError):
            build_trip_recap(trip, checkins_data=["s01"])
        with self.assertRaises(CheckinOwnershipError):
            build_trip_recap(trip, checkins_data={"checked_stop_ids": ["s01"]})
        with self.assertRaises(CheckinOwnershipError):
            build_trip_recap(trip, checkins_data={"trip_id": "trp_other", "checkins": []})


class TestLedgerAndBookingImportHardening(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v5-ops-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "trip-a"
        self.other_dir = self.tmp_root / "trip-b"
        self.trip_dir.mkdir()
        self.other_dir.mkdir()

    def tearDown(self):
        _remove_link(self.trip_dir / "private")
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_load_ledger_blocks_private_junction(self):
        victim_priv = self.other_dir / "private"
        victim_priv.mkdir()
        (victim_priv / "ledger.json").write_text(
            json.dumps(ledger_mod.empty_ledger("trp_other", "CNY")), encoding="utf-8"
        )
        link = self.trip_dir / "private"
        if not _make_junction(link, victim_priv):
            self.skipTest("OS did not permit directory junction creation")
        with self.assertRaises(BoundaryError):
            ledger_mod.load_ledger(self.trip_dir, allow_cache=True)

    def test_ledger_accepts_only_recorded_legacy_alias(self):
        trip = _v5_trip("trp_migrated01")
        legacy_id = derive_legacy_ledger_id(trip)
        # Without legacy_trip_ids -> rejected!
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")
        draft = {
            "schema": "solo-ledger-draft/v1",
            "trip_id": legacy_id,
            "base_currency": "CNY",
            "events": [{
                "event_id": "ev-leg-1",
                "ts": "2027-04-10T10:00:00Z",
                "kind": "expense",
                "amount_minor": 1200,
                "currency": "CNY",
                "fx_to_base": "1",
                "category": "餐饮",
                "source": "mobile_draft",
            }],
        }
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.preview_merge_ledger(self.trip_dir, draft, allow_cache=True)

        # With explicit legacy_trip_ids -> accepted and canonicalized to trp_migrated01!
        trip["legacy_trip_ids"] = [legacy_id]
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")
        prev = ledger_mod.preview_merge_ledger(self.trip_dir, draft, allow_cache=True)
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["trip_id"], "trp_migrated01")
        res = ledger_mod.apply_merge_ledger(self.trip_dir, draft, operation_id=prev["operation_id"], allow_cache=True)
        self.assertEqual(res["status"], "applied")
        self.assertEqual(ledger_mod.load_ledger(self.trip_dir, allow_cache=True)["trip_id"], "trp_migrated01")

    def test_corrupt_ops_preserved_and_blocks_in_ledger_and_booking_import(self):
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True)
        bad_ledger_op = ops_dir / "op-corrupt00000000000000.json"
        raw_bad = b"{corrupt ledger journal"
        bad_ledger_op.write_bytes(raw_bad)

        with self.assertRaises(CorruptStateError):
            ledger_mod.apply_merge_ledger(
                self.trip_dir,
                [{
                    "event_id": "ev-1",
                    "ts": "2027-04-10T10:00:00Z",
                    "kind": "expense",
                    "amount_minor": 100,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "source": "manual",
                }],
                allow_cache=True,
            )
        # MUST NOT be deleted or modified!
        self.assertTrue(bad_ledger_op.is_file())
        self.assertEqual(bad_ledger_op.read_bytes(), raw_bad)

        # Corrupt non-op-*.json AND unknown-schema .ops file also block ledger & stay intact!
        bad_ledger_op.unlink()
        for fname, content in (
            ("corrupt.json", b"{broken arbitrary name"),
            ("op-unknown.json", json.dumps({"schema": "solo-ledger-op/v99", "status": "pending"}).encode("utf-8")),
        ):
            fp = ops_dir / fname
            fp.write_bytes(content)
            with self.assertRaises(CorruptStateError):
                ledger_mod.recover_pending_operations(self.trip_dir, allow_cache=True)
            self.assertEqual(fp.read_bytes(), content)
            fp.unlink()

        # Same for booking_import: corrupt bkimp-*.json is preserved & blocks!
        (self.trip_dir / "trip.json").write_text(json.dumps(_v5_trip(), ensure_ascii=False), encoding="utf-8")
        bad_bkimp = ops_dir / "bkimp-corrupt.json"
        raw_bk = b"not valid json"
        bad_bkimp.write_bytes(raw_bk)
        with self.assertRaises(CorruptStateError):
            booking_import.recover_pending_booking_ops(self.trip_dir, allow_cache=True)
        self.assertTrue(bad_bkimp.is_file())
        self.assertEqual(bad_bkimp.read_bytes(), raw_bk)


class TestHomePackTransaction(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v5-home-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-kansai"
        self.trip_dir.mkdir()
        self.lib_dir = self.tmp_root / "library"
        self.prefs_copy = self.tmp_root / "preferences.md"
        shutil.copyfile(PROJECT_ROOT / "preferences.example.md", self.prefs_copy)
        self.trip = _v5_trip("trp_kansai01")
        self.legacy_id = derive_legacy_ledger_id(self.trip)
        self.trip["legacy_trip_ids"] = [self.legacy_id]
        (self.trip_dir / "trip.json").write_text(
            json.dumps(self.trip, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def _sample_pack(self, *, trip_id: str | None = None, inner_trip_id: str | None = None, revision: int = 3) -> dict:
        outer = trip_id or self.trip["trip_id"]
        inner = inner_trip_id if inner_trip_id is not None else outer
        return {
            "schema": "trip-pack/v1",
            "trip_id": outer,
            "data_revision": revision,
            "exported_at": "2027-04-13T03:00:00Z",
            "ledger": {
                "schema": "solo-ledger-draft/v1",
                "trip_id": inner,
                "base_currency": "CNY",
                "events": [
                    {
                        "event_id": "mob-1",
                        "ts": "2027-04-10T18:45:00+09:00",
                        "kind": "expense",
                        "amount_minor": 700,
                        "currency": "JPY",
                        "fx_to_base": "0.048",
                        "category": "餐饮",
                        "note": "章鱼烧现付",
                        "source": "mobile_draft",
                    }
                ],
            },
            "checkins": [
                {"day_id": "d1", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-10T14:20:00+09:00"},
                {"day_id": "d1", "stop_id": "s02", "state": "skipped"},
                {"day_id": "d2", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-11T08:00:00+09:00"},
            ],
            "meal_choices": [{"day_id": "d1", "meal_id": "m01", "cand_id": "c02"}],
            "purchases": [{"item_id": "sh-01", "qty": 2}],
            "flown_flight_ids": ["flt-out"],
            "flown_flights": [
                {
                    "flight_id": "flt-out",
                    "origin": "PVG",
                    "destination": "KIX",
                    "dep_date": "2027-04-10",
                    "flight_no": "9C8589",
                }
            ],
        }

    def test_identity_and_schema_rejections(self):
        # Cross-trip ID rejected
        p_other = self.tmp_root / "other.json"
        p_other.write_text(json.dumps(self._sample_pack(trip_id="trp_wrong")), encoding="utf-8")
        with self.assertRaises(HomePackIdentityError):
            preview_home(self.trip_dir, p_other, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        # Outer vs inner ID mismatch rejected (even if inner is canonical and outer is alias!)
        p_mismatch = self.tmp_root / "mismatch.json"
        p_mismatch.write_text(
            json.dumps(self._sample_pack(trip_id=self.legacy_id, inner_trip_id=self.trip["trip_id"])),
            encoding="utf-8",
        )
        with self.assertRaises(HomePackIdentityError):
            preview_home(self.trip_dir, p_mismatch, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        # Bad schema & bad checkin state rejected
        bad = self._sample_pack()
        bad["schema"] = "trip-pack/v99"
        p_bad = self.tmp_root / "bad.json"
        p_bad.write_text(json.dumps(bad), encoding="utf-8")
        with self.assertRaises(HomePackValidationError):
            preview_home(self.trip_dir, p_bad, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        bad2 = self._sample_pack()
        bad2["checkins"][0]["state"] = "maybe"
        p_bad2 = self.tmp_root / "bad2.json"
        p_bad2.write_text(json.dumps(bad2), encoding="utf-8")
        with self.assertRaises(HomePackValidationError):
            preview_home(self.trip_dir, p_bad2, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

    def test_preview_apply_idempotent_legacy_alias_and_crash_recovery(self):
        # Pack carrying explicitly recorded legacy alias (outer == inner == legacy_id)
        pack = self._sample_pack(trip_id=self.legacy_id, inner_trip_id=self.legacy_id, revision=2)
        # Add an unmatched stop after revision drift -> must be reported and NOT auto-archived
        pack["checkins"].append({"day_id": "d1", "stop_id": "removed-s99", "state": "visited"})
        pack_file = self.tmp_root / "trip-pack.json"
        pack_file.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
        prefs_before = self.prefs_copy.read_bytes()

        # 1) Preview is strictly read-only
        prev = preview_home(self.trip_dir, pack_file, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertTrue(prev["ok"])
        self.assertTrue(prev["dry_run"])
        self.assertTrue(prev["used_legacy_alias"])
        self.assertTrue(prev["revision_mismatch"])
        self.assertEqual(len(prev["unmatched_entities"]["checkins"]), 1)
        self.assertEqual(prev["ledger"]["to_add_count"], 1)
        self.assertEqual(prev["checkins"]["visited_count"], 2)
        self.assertEqual(prev["checkins"]["skipped_count"], 1)
        self.assertFalse((self.trip_dir / "private" / "ledger.json").exists())
        self.assertFalse(self.lib_dir.exists())
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before)

        # 2) Simulate crash right before library archive step (after raw pack + ledger committed)
        real_archive = recap_mod.archive_trip_to_library

        def _crash_on_real_archive(*args, **kwargs):
            if kwargs.get("dry_run"):
                return real_archive(*args, **kwargs)
            raise RuntimeError("simulated mid-commit crash")

        with mock.patch.object(recap_mod, "archive_trip_to_library", side_effect=_crash_on_real_archive):
            with self.assertRaises(RuntimeError):
                apply_home(self.trip_dir, pack_file, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        # Pending home journal exists; ledger was already committed
        pending_ops = list((self.trip_dir / "private" / ".ops").glob("home-*.json"))
        self.assertEqual(len(pending_ops), 1)
        self.assertEqual(len(ledger_mod.load_ledger(self.trip_dir, allow_cache=True)["events"]), 1)
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())

        # 3) Re-run apply_home -> recovers pending op, completes library, zero duplicate ledger events!
        res1 = apply_home(self.trip_dir, pack_file, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertTrue(res1["ok"])
        self.assertFalse(res1["dry_run"])
        self.assertEqual(res1["recovered_ops"]["home"][0]["action"], "rolled_forward")
        self.assertEqual(list((self.trip_dir / "private" / ".ops").glob("home-*.json")), [])
        self.assertEqual(len(ledger_mod.load_ledger(self.trip_dir, allow_cache=True)["events"]), 1)
        self.assertEqual(ledger_mod.load_ledger(self.trip_dir, allow_cache=True)["trip_id"], "trp_kansai01")

        # Only flt-out was flown (1 flown flight), flt-back has 0 km; city cards have per-entity visited dates!
        f_doc = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f_doc["flown_flights"], 1)
        self.assertGreater(f_doc["total_distance_km"], 1000)
        osaka_cards = json.loads((self.lib_dir / "city_cards" / "osaka.json").read_text(encoding="utf-8"))["cards"]
        by_name = {c["name"]: c for c in osaka_cards}
        self.assertEqual(by_name["大阪城公园"]["last_visited"], "2027-04-10")
        self.assertEqual(by_name["大阪城公园"]["status"], "visited")
        self.assertIn("章鱼烧老店", by_name)  # phone meal_choice c02 selected!
        self.assertNotIn("一兰拉面", by_name)

        # Raw pack copy is ONLY under private/home_packs/, NEVER inside library/; preferences.md untouched!
        self.assertTrue((self.trip_dir / "private" / res1["raw_pack_private_rel"]).is_file())
        self.assertFalse((self.lib_dir / "home_packs").exists())
        self.assertNotIn("mob-1", (self.lib_dir / "spend_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before)

        # 4) Re-importing the exact same pack -> ZERO new records!
        res2 = apply_home(self.trip_dir, pack_file, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertFalse(res2["raw_pack_written"])
        self.assertEqual(res2["ledger"]["status"], "noop")
        self.assertEqual(res2["ledger"]["added"], [])
        self.assertEqual(res2["archive"]["flights_archive"]["added"], 0)
        self.assertEqual(res2["archive"]["flights_archive"]["updated"], 0)
        self.assertEqual(res2["archive"]["spend_archive"]["added"], 0)
        self.assertEqual(res2["archive"]["spend_archive"]["updated"], 0)
        self.assertEqual(res2["archive"]["visits_archive"]["added"], 0)
        self.assertEqual(res2["archive"]["city_cards"]["added"], 0)
        self.assertEqual(res2["archive"]["city_cards"]["updated"], 0)

        # 5) Baseline pack SHA mismatch raises HomePackConflictError
        with self.assertRaises(HomePackConflictError):
            apply_home(
                self.trip_dir,
                pack_file,
                library_root=self.lib_dir,
                prefs_path=self.prefs_copy,
                expected_pack_sha256="0" * 64,
                allow_cache=True,
            )

        # 6) Corrupt / unknown-schema .ops journals are preserved and block apply_home / recover_pending_home_ops
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        for fname, raw_content in (
            ("home-corrupt00000000000000.json", b"{broken home journal"),
            ("corrupt.json", b"{broken non-home name"),
            ("weird.json", json.dumps({"schema": "unknown.op/v99", "status": "pending"}).encode("utf-8")),
        ):
            bad_op = ops_dir / fname
            bad_op.write_bytes(raw_content)
            with self.assertRaises(CorruptStateError):
                home_pack.recover_pending_home_ops(self.trip_dir, library_root=self.lib_dir, allow_cache=True)
            self.assertTrue(bad_op.is_file())
            self.assertEqual(bad_op.read_bytes(), raw_content)
            bad_op.unlink()

        # 7) Path traversal in pending home journal raw_pack_rel is rejected by private boundary
        esc_op = ops_dir / "home-escape00000000000000.json"
        esc_op.write_text(
            json.dumps({
                "schema": home_pack.HOME_PACK_OP_SCHEMA,
                "operation_id": "home-escape00000000000000",
                "status": "pending",
                "pack_sha256": "a" * 64,
                "raw_pack_rel": "../trip.json",
                "steps": {"raw_pack": False, "ledger": False, "library": False},
            }),
            encoding="utf-8",
        )
        with self.assertRaises(BoundaryError):
            home_pack.recover_pending_home_ops(self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        esc_op.unlink()


class TestAstraR2StateRegressions(unittest.TestCase):
    """Exact counterexamples from R2 audit checklist (P0-02/03/04/06, P1-02/07/08, P2)."""

    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v5-r2-state-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-r2"
        self.trip_dir.mkdir()
        self.lib_dir = self.tmp_root / "library"
        self.prefs_copy = self.tmp_root / "preferences.md"
        shutil.copyfile(PROJECT_ROOT / "preferences.example.md", self.prefs_copy)

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_p0_02_merge_ledger_rejects_mismatched_existing_ledger_even_with_expected_id(self):
        # Target trip A, caller expected_trip_id=A, draft A, BUT existing private/ledger.json belongs to B!
        trip_a = _v5_trip("trp_trip_A")
        (self.trip_dir / "trip.json").write_text(json.dumps(trip_a, ensure_ascii=False), encoding="utf-8")
        priv = self.trip_dir / "private"
        priv.mkdir(parents=True, exist_ok=True)
        orig_ledger = ledger_mod.empty_ledger("trp_trip_B", "CNY")
        orig_ledger["events"] = [{
            "event_id": "b-ev-1",
            "ts": "2027-04-01T10:00:00Z",
            "kind": "expense",
            "amount_minor": 5000,
            "currency": "CNY",
            "fx_to_base": "1",
            "base_currency": "CNY",
            "base_amount_minor": 5000,
            "category": "餐饮",
            "note": "B trip",
            "linked_entity_id": "",
            "reverses_event_id": "",
            "source": "manual",
        }]
        lpath = priv / "ledger.json"
        lpath.write_text(json.dumps(orig_ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        before_bytes = lpath.read_bytes()

        draft_a = {
            "schema": "solo-ledger-draft/v1",
            "trip_id": "trp_trip_A",
            "base_currency": "CNY",
            "events": [{
                "event_id": "a-ev-1",
                "ts": "2027-04-10T10:00:00Z",
                "kind": "expense",
                "amount_minor": 1000,
                "currency": "CNY",
                "fx_to_base": "1",
                "category": "餐饮",
                "source": "mobile_draft",
            }],
        }
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.preview_merge_ledger(self.trip_dir, draft_a, expected_trip_id="trp_trip_A", allow_cache=True)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.apply_merge_ledger(self.trip_dir, draft_a, expected_trip_id="trp_trip_A", allow_cache=True)
        self.assertEqual(lpath.read_bytes(), before_bytes)

    def test_p0_03_plain_archive_preserves_flown_and_checkins_and_ledger_only_pack_does_not_confirm_visits(self):
        trip = _v5_trip("trp_two_cities")
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")

        # 1) Ledger-only trip-pack (NO checkins, NO flown_flight_ids) MUST NOT mark cities visited!
        pack_ledger_only = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_two_cities",
            "data_revision": 3,
            "exported_at": "2027-04-13T01:00:00Z",
            "ledger": {
                "schema": "solo-ledger-draft/v1",
                "trip_id": "trp_two_cities",
                "base_currency": "CNY",
                "events": [{
                    "event_id": "lo-1",
                    "ts": "2027-04-10T10:00:00Z",
                    "kind": "expense",
                    "amount_minor": 1500,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "category": "餐饮",
                    "source": "mobile_draft",
                }],
            },
            "checkins": [],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
        }
        p_lo = self.tmp_root / "pack-ledger-only.json"
        p_lo.write_text(json.dumps(pack_ledger_only, ensure_ascii=False), encoding="utf-8")
        apply_home(self.trip_dir, p_lo, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        v_lo = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual({x["city_slug"] for x in v_lo["planned"]}, {"osaka", "kyoto"})
        self.assertEqual(v_lo["checked_in"], [])
        self.assertEqual(v_lo["recap_confirmed"], [])

        # 2) Home pack confirms 1 flown flight + Osaka-only check-in
        pack_full = dict(pack_ledger_only)
        pack_full["checkins"] = [
            {"day_id": "d1", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-10T14:20:00+09:00"},
        ]
        pack_full["flown_flight_ids"] = ["flt-out"]
        p_full = self.tmp_root / "pack-full.json"
        p_full.write_text(json.dumps(pack_full, ensure_ascii=False), encoding="utf-8")
        apply_home(self.trip_dir, p_full, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        f1 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        v1 = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f1["flown_flights"], 1)
        km_before = f1["total_distance_km"]
        self.assertGreater(km_before, 1000)
        self.assertEqual({x["city_slug"] for x in v1["checked_in"]}, {"osaka"})
        self.assertEqual({x["city_slug"] for x in v1["recap_confirmed"]}, {"osaka"})

        # 3) Plain archive --recap --apply WITHOUT checkins or flown_flight_ids MUST preserve prior facts!
        archive_trip_to_library(trip, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        f2 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        v2 = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f2["flown_flights"], 1)
        self.assertEqual(f2["total_distance_km"], km_before)
        self.assertEqual({x["city_slug"] for x in v2["checked_in"]}, {"osaka"})
        self.assertEqual({x["city_slug"] for x in v2["recap_confirmed"]}, {"osaka"})

    def test_p0_04_home_pack_single_read_and_partial_commit_missing_backup_blocks(self):
        trip = _v5_trip("trp_p004")
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")
        pack_a = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_p004",
            "data_revision": 3,
            "exported_at": "2027-04-13T01:00:00Z",
            "ledger": {
                "schema": "solo-ledger-draft/v1",
                "trip_id": "trp_p004",
                "base_currency": "CNY",
                "events": [{
                    "event_id": "ev-A",
                    "ts": "2027-04-10T10:00:00Z",
                    "kind": "expense",
                    "amount_minor": 1100,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "category": "餐饮",
                    "source": "mobile_draft",
                }],
            },
            "checkins": [],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
        }
        pack_b = json.loads(json.dumps(pack_a))
        pack_b["ledger"]["events"][0]["event_id"] = "ev-B"
        pfile = self.tmp_root / "race-pack.json"
        pfile.write_text(json.dumps(pack_a, ensure_ascii=False), encoding="utf-8")

        # Swap file on disk immediately AFTER first read_bytes() -> single read means BOTH backup & ledger get A!
        real_read_bytes = Path.read_bytes
        swapped = {"done": False, "reads": 0}

        def _swap_after_first_read(self_p: Path) -> bytes:
            data = real_read_bytes(self_p)
            if self_p.resolve() == pfile.resolve():
                swapped["reads"] += 1
                if not swapped["done"]:
                    swapped["done"] = True
                    pfile.write_text(json.dumps(pack_b, ensure_ascii=False), encoding="utf-8")
            return data

        with mock.patch.object(Path, "read_bytes", _swap_after_first_read):
            res = apply_home(self.trip_dir, pfile, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        self.assertEqual(swapped["reads"], 1, "pack file must be read exactly ONCE")
        self.assertEqual(res["ledger"]["added"], ["ev-A"])
        saved_raw = (self.trip_dir / "private" / res["raw_pack_private_rel"]).read_text(encoding="utf-8")
        self.assertIn("ev-A", saved_raw)
        self.assertNotIn("ev-B", saved_raw)

        # Partial commit journal (ledger=True) with missing backup file -> MUST keep journal & raise CorruptStateError!
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        jpath = ops_dir / "home-partial00000000000000.json"
        jdoc = {
            "schema": home_pack.HOME_PACK_OP_SCHEMA,
            "operation_id": "home-partial00000000000000",
            "status": "pending",
            "trip_id": "trp_p004",
            "pack_sha256": "b" * 64,
            "raw_pack_rel": "home_packs/missing_backup.json",
            "library_root_key": home_pack._lib_root_key(self.lib_dir),
            "steps": {"raw_pack": True, "ledger": True, "library": False},
        }
        jbytes = json.dumps(jdoc, ensure_ascii=False).encode("utf-8")
        jpath.write_bytes(jbytes)
        with self.assertRaises(CorruptStateError):
            home_pack.recover_pending_home_ops(self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertTrue(jpath.is_file())
        self.assertEqual(jpath.read_bytes(), jbytes)

        # Mismatched library_root_key also blocks and keeps journal!
        other_lib = self.tmp_root / "other_library"
        with self.assertRaises(CorruptStateError):
            home_pack.recover_pending_home_ops(self.trip_dir, library_root=other_lib, allow_cache=True)
        self.assertTrue(jpath.is_file())
        jpath.unlink()

    def test_p0_06_url_sanitization_in_tax_fx_and_city_cards(self):
        rules = ledger_mod.normalize_tax_fx_rules({
            "region": "Japan",
            "tax_fx_rules": {
                "fx_rate": "0.048",
                "source": "https://fx.example/rates?token=FX_SECRET_999&pnr=AB12CD#frag",
            },
        })
        self.assertEqual(rules["source"], "https://fx.example/rates")
        self.assertNotIn("FX_SECRET_999", rules["source"])

        trip = _v5_trip("trp_p006")
        trip["stays"][0]["source"] = "https://unknown-ota.example/orders/987654321?token=TOK"
        trip["stays"][0]["url"] = "https://booking.com/myreservations/ORD-998877?token=TOK2"
        cards = extract_city_cards(trip)
        blob = json.dumps(cards, ensure_ascii=False)
        for secret in ("987654321", "ORD-998877", "TOK", "TOK2"):
            self.assertNotIn(secret, blob)

    def test_p1_02_legacy_trip_pack_matches_all_meals_cands_and_items_zero_unmatched(self):
        legacy_trip = {
            "schema_version": 2,
            "title": "示范两日游",
            "destination": "东京",
            "days": [
                {
                    "day_id": "d1", "date": "2027-04-10", "city": "东京", "zone": "Asia/Tokyo",
                    "stops": [{"stop_id": "d1-s01", "name": "浅草寺", "lat": 35.7148, "lon": 139.7967}],
                    "meals": [
                        {"meal": "早餐", "picks": [{"name": "店A1"}, {"name": "店A2"}, {"name": "店A3"}]},
                        {"meal": "午餐", "picks": [{"name": "店B1"}, {"name": "店B2"}, {"name": "店B3"}, {"name": "店B4"}]},
                        {"meal": "晚餐", "picks": [{"name": "店C1"}, {"name": "店C2"}, {"name": "店C3"}, {"name": "店C4"}]},
                    ],
                },
                {
                    "day_id": "d2", "date": "2027-04-11", "city": "东京", "zone": "Asia/Tokyo",
                    "stops": [{"stop_id": "d2-s01", "name": "银座", "lat": 35.6717, "lon": 139.7649}],
                    "meals": [
                        {"meal": "早餐", "picks": [{"name": "店D1"}, {"name": "店D2"}, {"name": "店D3"}, {"name": "店D4"}]},
                        {"meal": "午餐", "picks": [{"name": "店E1"}, {"name": "店E2"}, {"name": "店E3"}, {"name": "店E4"}]},
                        {"meal": "晚餐", "picks": [{"name": "店F1"}, {"name": "店F2"}, {"name": "店F3"}, {"name": "店F4"}]},
                    ],
                },
            ],
            "shopping": [{"category": "带回国", "items": [{"name": f"手信{i}"} for i in range(1, 18)]}],
        }
        legacy_tid = derive_legacy_ledger_id(legacy_trip)

        meal_choices = []
        cand_total = 0
        for d_idx, day in enumerate(legacy_trip["days"], 1):
            did = str(day.get("day_id") or f"d{d_idx}")
            m_idx = 0
            for meal in day.get("meals") or []:
                picks = [p for p in (meal.get("picks") or []) if isinstance(p, dict) and str(p.get("name") or "").strip()]
                if not picks:
                    continue
                m_idx += 1
                mid = f"{did}-m{m_idx:02d}"
                for p_idx in range(1, len(picks) + 1):
                    cand_total += 1
                    meal_choices.append({"day_id": did, "meal_id": mid, "cand_id": f"{mid}-c{p_idx:02d}"})
        purchases = [{"item_id": f"sh-{i}", "qty": 1} for i in range(1, 18)]
        self.assertEqual(cand_total, 23)
        pack = {
            "schema": "trip-pack/v1",
            "trip_id": legacy_tid,
            "exported_at": "2027-04-13T03:00:00Z",
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "visited_at": "2027-04-09T23:00:00Z"},
            ],
            "meal_choices": meal_choices,
            "purchases": purchases,
            "flown_flight_ids": [],
        }
        parsed = home_pack.parse_home_pack(pack, legacy_trip)
        self.assertEqual(parsed["unmatched_entities"], {
            "checkins": [], "meal_choices": [], "purchases": [], "flown_flight_ids": []
        })
        self.assertEqual(len(parsed["matched_meal_choices"]), 6)
        self.assertEqual(len(parsed["matched_purchases"]), 17)

    def test_p1_07_strict_corrupt_subtables_and_duplicate_keys_in_archive_and_vouchers_index(self):
        trip = _v5_trip("trp_p107")
        # 1) city_cards with duplicate (trip_id, place_key) -> CorruptStateError, file intact
        cc_dir = self.lib_dir / "city_cards"
        cc_dir.mkdir(parents=True)
        dup_cc = cc_dir / "osaka.json"
        dup_cc_bytes = json.dumps({
            "schema": "solo-city-cards/v1",
            "city": "大阪",
            "city_slug": "osaka",
            "cards": [
                {"trip_id": "t1", "place_key": "poi:osaka:a", "name": "A", "city": "大阪", "category": "poi"},
                {"trip_id": "t1", "place_key": "poi:osaka:a", "name": "A2", "city": "大阪", "category": "poi"},
            ],
        }, ensure_ascii=False).encode("utf-8")
        dup_cc.write_bytes(dup_cc_bytes)
        with self.assertRaises(CorruptStateError):
            archive_city_cards(trip, library_root=self.lib_dir, allow_cache=True)
        self.assertEqual(dup_cc.read_bytes(), dup_cc_bytes)
        dup_cc.unlink()

        # 2) flights_archive with duplicate (trip_id, flight_id) -> CorruptStateError, file intact
        fa = self.lib_dir / "flights_archive.json"
        fa_bytes = json.dumps({
            "schema": "solo-flights-archive/v1",
            "flights": [
                {"trip_id": "t1", "flight_id": "f1"},
                {"trip_id": "t1", "flight_id": "f1"},
            ],
        }).encode("utf-8")
        fa.write_bytes(fa_bytes)
        with self.assertRaises(CorruptStateError):
            archive_trip_to_library(trip, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertEqual(fa.read_bytes(), fa_bytes)
        fa.unlink()

        # 3) vouchers_index with sources=[] (wrong type) -> CorruptStateError, file intact
        priv = self.trip_dir / "private"
        priv.mkdir(parents=True, exist_ok=True)
        vi = priv / "vouchers_index.json"
        vi_bytes = json.dumps({"schema": "travel.vouchers_index/v1", "sources": [], "bookings": {}, "aliases": {}}).encode("utf-8")
        vi.write_bytes(vi_bytes)
        with self.assertRaises(CorruptStateError):
            booking_import.load_vouchers_index(self.trip_dir, allow_cache=True)
        self.assertEqual(vi.read_bytes(), vi_bytes)

    def test_p1_08_combined_locked_archive_and_apply_preferences_blocks_before_archive_write(self):
        trip = _v5_trip("trp_p108")
        rec = build_trip_recap(trip, trip_dir=self.trip_dir)
        prop = propose_preference_updates(trip, rec, prefs_path=self.prefs_copy)
        sha = prop["prefs_sha256"]
        valid_id = prop["proposals"][0]["proposal_id"]
        prefs_before = self.prefs_copy.read_bytes()

        # Unknown proposal ID -> UnknownProposalError (subclass of BaselineConflictError), ZERO archive writes!
        with self.assertRaises(recap_mod.UnknownProposalError):
            recap_mod.archive_and_apply_preferences(
                trip,
                selected_ids=["P-000000000000"],
                expected_prefs_sha256=sha,
                trip_dir=self.trip_dir,
                library_root=self.lib_dir,
                prefs_path=self.prefs_copy,
                allow_cache=True,
            )
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before)

        # Wrong SHA -> BaselineConflictError, ZERO archive writes!
        with self.assertRaises(BaselineConflictError):
            recap_mod.archive_and_apply_preferences(
                trip,
                selected_ids=[valid_id],
                expected_prefs_sha256="0" * 64,
                trip_dir=self.trip_dir,
                library_root=self.lib_dir,
                prefs_path=self.prefs_copy,
                allow_cache=True,
            )
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())

        # Valid SHA + valid ID -> commits BOTH archive and preferences.md cleanly
        res = recap_mod.archive_and_apply_preferences(
            trip,
            selected_ids=[valid_id],
            expected_prefs_sha256=sha,
            trip_dir=self.trip_dir,
            library_root=self.lib_dir,
            prefs_path=self.prefs_copy,
            allow_cache=True,
        )
        self.assertTrue(res["ok"])
        self.assertTrue((self.lib_dir / "flights_archive.json").is_file())
        self.assertEqual(res["preferences_applied"]["applied_ids"], [valid_id])

    def test_p2_utc_visited_at_converted_to_local_tz_date(self):
        # 2027-04-09T23:00:00Z is 2027-04-10 08:00 in Asia/Tokyo (+09:00) -> last_visited MUST be 2027-04-10!
        trip = _v5_trip("trp_tzdate")
        trip["days"][0]["tz"] = "Asia/Tokyo"
        cards = extract_city_cards(
            trip,
            visit_evidence={("d1", "s01"): {"state": "visited", "visited_at": "2027-04-09T23:00:00Z"}},
        )
        by_name = {c["name"]: c for c in cards}
        self.assertEqual(by_name["大阪城公园"]["last_visited"], "2027-04-10")
        self.assertEqual(by_name["大阪城公园"]["status"], "visited")


class TestAstraR3StateRegressions(unittest.TestCase):
    """Astra R3 counterexample regressions: P0-C1/C2, P0-D, P0-E, P1s, and Micro-Feature 3 KML."""

    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v501-r3-state-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-r3"
        self.trip_dir.mkdir()
        self.lib_dir = self.tmp_root / "library"
        self.prefs_copy = self.tmp_root / "preferences.md"
        shutil.copyfile(PROJECT_ROOT / "preferences.example.md", self.prefs_copy)

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_p0_c1_plain_archive_and_summarize_refuse_foreign_ledger_b(self):
        trip_a = _v5_trip("trp_r3_trip_A")
        (self.trip_dir / "trip.json").write_text(json.dumps(trip_a, ensure_ascii=False), encoding="utf-8")
        priv = self.trip_dir / "private"
        priv.mkdir(parents=True, exist_ok=True)
        ledger_b = ledger_mod.empty_ledger("trp_r3_trip_B", "CNY")
        ledger_b["events"] = [{
            "event_id": "b-ev-12345",
            "ts": "2027-04-10T10:00:00Z",
            "kind": "expense",
            "amount_minor": 12345,
            "currency": "CNY",
            "fx_to_base": "1",
            "base_currency": "CNY",
            "base_amount_minor": 12345,
            "category": "餐饮",
            "note": "Foreign B spend",
            "linked_entity_id": "",
            "reverses_event_id": "",
            "source": "manual",
        }]
        (priv / "ledger.json").write_text(json.dumps(ledger_b, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.summarize_ledger(ledger_b, trip=trip_a)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.summarize_ledger(ledger_b, expected_trip_id="trp_r3_trip_A")
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.load_ledger(self.trip_dir, expected_trip_id="trp_r3_trip_A", allow_cache=True)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            ledger_mod.load_ledger(self.trip_dir, trip=trip_a, allow_cache=True)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            build_trip_recap(trip_a, trip_dir=self.trip_dir)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            archive_trip_to_library(trip_a, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertFalse((self.lib_dir / "spend_archive.json").exists())

        # Pre-summarized foreign ledger_summary passed into archive must also be rejected!
        foreign_sum = ledger_mod.summarize_ledger(ledger_b)
        with self.assertRaises(ledger_mod.LedgerValidationError):
            archive_trip_to_library(
                trip_a,
                trip_dir=self.trip_dir,
                ledger_summary=foreign_sum,
                library_root=self.lib_dir,
                allow_cache=True,
            )
        self.assertFalse((self.lib_dir / "spend_archive.json").exists())

    def test_p0_c2_recover_pending_operations_verifies_trip_id_before_write_or_delete(self):
        trip_a = _v5_trip("trp_r3_rec_A")
        (self.trip_dir / "trip.json").write_text(json.dumps(trip_a, ensure_ascii=False), encoding="utf-8")
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)

        ledger_b = ledger_mod.empty_ledger("trp_r3_rec_B", "CNY")
        ledger_b["events"] = [{
            "event_id": "b-rec-1",
            "ts": "2027-04-10T10:00:00Z",
            "kind": "expense",
            "amount_minor": 12345,
            "currency": "CNY",
            "fx_to_base": "1",
            "base_currency": "CNY",
            "base_amount_minor": 12345,
            "category": "餐饮",
            "note": "Foreign B recovery",
            "linked_entity_id": "",
            "reverses_event_id": "",
            "source": "manual",
        }]
        new_text = ledger_mod._ledger_text(ledger_b)
        jpath = ops_dir / "op-foreign00000000000000.json"
        jdoc = {
            "schema": ledger_mod.LEDGER_OP_SCHEMA,
            "operation_id": "op-foreign00000000000000",
            "status": "pending",
            "base_sha256": "",
            "new_sha256": ledger_mod._sha256_text(new_text),
            "added_event_ids": ["b-rec-1"],
            "new_ledger_text": new_text,
        }
        jbytes = json.dumps(jdoc, ensure_ascii=False).encode("utf-8")
        jpath.write_bytes(jbytes)

        writes: list[Path] = []
        real_write = ledger_mod._atomic_write_text

        def _spy_write(path: Path, text: str) -> None:
            writes.append(Path(path))
            real_write(path, text)

        with mock.patch.object(ledger_mod, "_atomic_write_text", side_effect=_spy_write):
            with self.assertRaises(ledger_mod.LedgerValidationError):
                ledger_mod.recover_pending_operations(self.trip_dir, allow_cache=True)
            self.assertEqual(writes, [], "Foreign ledger B must NEVER be written during crash recovery")
            self.assertFalse(ledger_mod.ledger_path(self.trip_dir).exists())
            self.assertTrue(jpath.is_file(), "Foreign journal must NEVER be deleted")
            self.assertEqual(jpath.read_bytes(), jbytes)

            # Same when triggered via apply_merge_ledger
            draft_a = {
                "schema": "solo-ledger-draft/v1",
                "trip_id": "trp_r3_rec_A",
                "base_currency": "CNY",
                "events": [{
                    "event_id": "a-1",
                    "ts": "2027-04-10T11:00:00Z",
                    "kind": "expense",
                    "amount_minor": 500,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "category": "餐饮",
                    "source": "mobile_draft",
                }],
            }
            with self.assertRaises(ledger_mod.LedgerValidationError):
                ledger_mod.apply_merge_ledger(self.trip_dir, draft_a, expected_trip_id="trp_r3_rec_A", allow_cache=True)
            self.assertEqual(writes, [])
            self.assertFalse(ledger_mod.ledger_path(self.trip_dir).exists())
            self.assertTrue(jpath.is_file())

    def test_p0_d_partial_older_pack_preserves_kyoto_and_edited_flight_does_not_inherit_flown(self):
        trip = _v5_trip("trp_r3_p0d")
        trip["days"][0]["city"] = "东京"
        trip["days"][1]["city"] = "京都"
        trip["flights"] = [{
            "flight_id": "flt-01",
            "carrier": "ANA",
            "flight_no": "NH968",
            "dep_iata": "PVG",
            "arr_iata": "HND",
            "dep_local": "2027-04-10T08:30",
            "dep_tz": "Asia/Shanghai",
            "arr_local": "2027-04-10T12:15",
            "arr_tz": "Asia/Tokyo",
            "status": "booked",
        }]
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")

        # 1) Full home pack checks in BOTH Tokyo and Kyoto, and confirms PVG->HND flown
        pack_both = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_r3_p0d",
            "data_revision": 3,
            "exported_at": "2027-04-13T02:00:00Z",
            "checkins": [
                {"day_id": "d1", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-10T14:20:00+09:00"},
                {"day_id": "d2", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-11T08:00:00+09:00"},
            ],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": ["flt-01"],
        }
        p_both = self.tmp_root / "pack-both.json"
        p_both.write_text(json.dumps(pack_both, ensure_ascii=False), encoding="utf-8")
        apply_home(self.trip_dir, p_both, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        v1 = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual({x["city_slug"] for x in v1["checked_in"]}, {"tokyo", "kyoto"})
        self.assertEqual({x["city_slug"] for x in v1["recap_confirmed"]}, {"tokyo", "kyoto"})
        f1 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f1["flown_flights"], 1)
        self.assertAlmostEqual(f1["total_distance_km"], 1736.8, delta=50.0)

        # 2) Older/partial pack ONLY has Tokyo -> MUST keep Kyoto in checked_in & recap_confirmed!
        pack_tokyo_only = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_r3_p0d",
            "data_revision": 3,
            "exported_at": "2027-04-11T01:00:00Z",
            "checkins": [
                {"day_id": "d1", "stop_id": "s01", "state": "visited", "visited_at": "2027-04-10T14:20:00+09:00"},
            ],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
        }
        p_tokyo = self.tmp_root / "pack-tokyo-only.json"
        p_tokyo.write_text(json.dumps(pack_tokyo_only, ensure_ascii=False), encoding="utf-8")
        apply_home(self.trip_dir, p_tokyo, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)

        v2 = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual({x["city_slug"] for x in v2["checked_in"]}, {"tokyo", "kyoto"})
        self.assertEqual({x["city_slug"] for x in v2["recap_confirmed"]}, {"tokyo", "kyoto"})
        kyoto_cards = json.loads((self.lib_dir / "city_cards" / "kyoto.json").read_text(encoding="utf-8"))["cards"]
        self.assertTrue(any(c["status"] == "visited" and c["last_visited"] == "2027-04-11" for c in kyoto_cards))

        # 3) Edit PVG->HND to PVG->LAX keeping same flight_id="flt-01" -> MUST NOT inherit flown / 10,415 km!
        trip_edited = json.loads(json.dumps(trip))
        trip_edited["flights"][0]["arr_iata"] = "LAX"
        trip_edited["flights"][0]["status"] = "booked"
        archive_trip_to_library(trip_edited, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        f2 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f2["flown_flights"], 0)
        self.assertEqual(f2["total_distance_km"], 0.0)
        self.assertFalse(f2["flights"][0]["flown"])
        self.assertIsNone(f2["flights"][0]["distance_km"])

        # 4) Explicit fresh confirmation of PVG->LAX DOES mark it flown with ~10,415 km
        archive_trip_to_library(
            trip_edited,
            trip_dir=self.trip_dir,
            flown_flight_ids=["flt-01"],
            library_root=self.lib_dir,
            allow_cache=True,
        )
        f3 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f3["flown_flights"], 1)
        self.assertGreater(f3["total_distance_km"], 10000.0)

    def test_p0_e_city_cards_proposal_and_markdown_zero_private_url_leak(self):
        from markdown_export import render_itinerary_markdown
        from proposal import render_bookings_pdf, render_proposal

        trip = _v5_trip("trp_r3_p0e")
        trip["days"][0]["stops"][0]["place_url"] = "https://ota.example/order/view/ABCDEF.pdf"
        trip["days"][0]["stops"][0]["action"] = "入园参考 https://ota.example/voucher/VOUCH99.pdf?token=TOK_ACT 现场核验"
        trip["stays"][0]["url"] = "https://ota.example/manage/MY_ORDER_123?auth=ZZZ"
        trip["stays"][0]["note"] = "前台订单 https://ota.example/pnr/PNR777 请勿泄露"
        trip["sources"] = [
            {"title": "羽田官网", "url": "https://tokyo-haneda.com/", "checked": "2027-04-01"},
            {"title": "官方购票", "url": "https://ota.example/orders/987654?token=SRC_SECRET", "checked": "2027-04-01"},
            {"url": "https://ota.example/order/view/ONLYURL.pdf"},
        ]
        trip["bookings"] = [
            {
                "name": "晴空塔门票",
                "requirement": "必须提前",
                "when": "Day 1",
                "status": "已订",
                "url": "https://booking.example/reservation/BK_SECRET_88?sig=SIG1",
                "action": "查看 https://ota.example/itinerary/ITIN_SECRET 入口",
            }
        ]

        cards_blob = json.dumps(extract_city_cards(trip), ensure_ascii=False)
        prop_html = render_proposal(normalize_trip(json.loads(json.dumps(trip))), {})
        book_html = render_bookings_pdf(normalize_trip(json.loads(json.dumps(trip))))
        md_text = render_itinerary_markdown(trip)

        secrets = (
            "ABCDEF.pdf", "VOUCH99", "TOK_ACT", "MY_ORDER_123", "ZZZ",
            "PNR777", "987654", "SRC_SECRET", "ONLYURL.pdf", "BK_SECRET_88", "SIG1", "ITIN_SECRET",
        )
        for label, content in (
            ("city_cards", cards_blob),
            ("proposal_html", prop_html),
            ("bookings_pdf_html", book_html),
            ("itinerary_md", md_text),
        ):
            for sec in secrets:
                self.assertNotIn(sec, content, f"Private URL token {sec!r} leaked in {label}")

        # Safe public URLs remain intact
        self.assertIn("https://tokyo-haneda.com/", prop_html)
        self.assertIn("https://tokyo-haneda.com/", md_text)

    def test_p1_home_pack_swapped_positional_ids_and_strict_journal_recovery(self):
        # 1) Trip with NO explicit meal_id/cand_id/item_id, data_revision bumped to 2 after swapping A/B and X/Y
        trip = {
            "schema_version": 3,
            "trip_id": "trp_r3_pos",
            "data_revision": 2,
            "title": "无稳定 ID 重排测试",
            "destination": "东京",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京",
                "stops": [{"name": "浅草寺", "start": "09:00", "end": "10:00"}],
                "meals": [{
                    "meal": "午餐",
                    "time": "12:00",
                    "picks": [
                        {"name": "餐厅B", "price": "JPY 1,200"},
                        {"name": "餐厅A", "price": "JPY 900"},
                    ],
                }],
            }],
            "shopping": [{
                "group": "伴手礼",
                "items": [
                    {"name": "商品Y"},
                    {"name": "商品X"},
                ],
            }],
        }
        # Old pack from data_revision=1 without names -> positional IDs d1-m01-c01 & sh-1 MUST be unmatched!
        pack_old_no_name = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_r3_pos",
            "data_revision": 1,
            "exported_at": "2027-04-11T01:00:00Z",
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited"}],
            "meal_choices": [{"day_id": "d1", "meal_id": "d1-m01", "cand_id": "d1-m01-c01"}],
            "purchases": [{"item_id": "sh-1", "qty": 1}],
            "flown_flight_ids": [],
        }
        parsed_no_name = home_pack.parse_home_pack(pack_old_no_name, trip)
        self.assertEqual(parsed_no_name["matched_meal_choices"], {})
        self.assertEqual(parsed_no_name["matched_purchases"], [])
        self.assertEqual(len(parsed_no_name["unmatched_entities"]["meal_choices"]), 1)
        self.assertEqual(len(parsed_no_name["unmatched_entities"]["purchases"]), 1)
        self.assertEqual(len(parsed_no_name["unmatched_entities"]["checkins"]), 1)

        # Old pack with mismatched entity names ("餐厅A" at pos 1 where "餐厅B" now sits) -> unmatched!
        pack_old_wrong_name = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_r3_pos",
            "data_revision": 1,
            "exported_at": "2027-04-11T01:00:00Z",
            "checkins": [],
            "meal_choices": [{"day_id": "d1", "meal_id": "d1-m01", "cand_id": "d1-m01-c01", "name": "餐厅A"}],
            "purchases": [{"item_id": "sh-1", "qty": 1, "name": "商品X"}],
            "flown_flight_ids": [],
        }
        parsed_wrong = home_pack.parse_home_pack(pack_old_wrong_name, trip)
        self.assertEqual(parsed_wrong["matched_meal_choices"], {})
        self.assertEqual(parsed_wrong["matched_purchases"], [])
        self.assertEqual(len(parsed_wrong["unmatched_entities"]["meal_choices"]), 1)
        self.assertEqual(len(parsed_wrong["unmatched_entities"]["purchases"]), 1)

        # Old pack carrying matching entity names -> verified & matched!
        pack_old_same_name = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_r3_pos",
            "data_revision": 1,
            "exported_at": "2027-04-11T01:00:00Z",
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "name": "浅草寺"}],
            "meal_choices": [{"day_id": "d1", "meal_id": "d1-m01", "cand_id": "d1-m01-c01", "name": "餐厅B"}],
            "purchases": [{"item_id": "sh-1", "qty": 2, "name": "商品Y"}],
            "flown_flight_ids": [],
        }
        parsed_ok = home_pack.parse_home_pack(pack_old_same_name, trip)
        self.assertEqual(parsed_ok["matched_meal_choices"], {("d1", "d1-m01"): "d1-m01-c01"})
        self.assertEqual(parsed_ok["matched_purchases"], [{"item_id": "sh-1", "qty": 2}])
        self.assertEqual(len(parsed_ok["matched_checkins"]), 1)

        # 2) recover_pending_home_ops: missing library_root_key OR empty steps with missing raw pack -> KEEP journal & raise!
        (self.trip_dir / "trip.json").write_text(json.dumps(trip, ensure_ascii=False), encoding="utf-8")
        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)

        # Case A: missing library_root_key
        j_nolib = ops_dir / "home-nolibkey0000000000.json"
        j_nolib_bytes = json.dumps({
            "schema": home_pack.HOME_PACK_OP_SCHEMA,
            "operation_id": "home-nolibkey0000000000",
            "status": "pending",
            "trip_id": "trp_r3_pos",
            "pack_sha256": "a" * 64,
            "raw_pack_rel": "home_packs/missing.json",
            "steps": {"raw_pack": False, "ledger": False, "library": False},
        }).encode("utf-8")
        j_nolib.write_bytes(j_nolib_bytes)
        with self.assertRaises(CorruptStateError):
            home_pack.recover_pending_home_ops(self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertTrue(j_nolib.is_file(), "Journal missing library_root_key must NEVER be deleted")
        self.assertEqual(j_nolib.read_bytes(), j_nolib_bytes)
        j_nolib.unlink()

        # Case B: empty steps {} with missing raw pack
        j_emptysteps = ops_dir / "home-emptysteps00000000.json"
        j_emptysteps_bytes = json.dumps({
            "schema": home_pack.HOME_PACK_OP_SCHEMA,
            "operation_id": "home-emptysteps00000000",
            "status": "pending",
            "trip_id": "trp_r3_pos",
            "pack_sha256": "b" * 64,
            "raw_pack_rel": "home_packs/missing.json",
            "library_root_key": home_pack._lib_root_key(self.lib_dir),
            "steps": {},
        }).encode("utf-8")
        j_emptysteps.write_bytes(j_emptysteps_bytes)
        with self.assertRaises(CorruptStateError):
            home_pack.recover_pending_home_ops(self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        self.assertTrue(j_emptysteps.is_file(), "Journal with empty steps must NEVER be deleted")
        self.assertEqual(j_emptysteps.read_bytes(), j_emptysteps_bytes)
        j_emptysteps.unlink()

    def test_p1_city_cards_dedup_same_hotel_across_days_prefers_visited(self):
        trip = {
            "schema_version": 3,
            "trip_id": "trp_r3_hotel_dedup",
            "title": "跨日同酒店打卡测试",
            "destination": "东京",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "stops": [
                        {"stop_id": "s-hotel", "name": "浅草示范旅馆", "local": "Asakusa Sample Inn", "start": "22:00"},
                    ],
                },
                {
                    "day_id": "d2",
                    "date": "2027-04-11",
                    "city": "东京",
                    "stops": [
                        {"stop_id": "s-hotel", "name": "浅草示范旅馆", "local": "Asakusa Sample Inn", "start": "07:50"},
                    ],
                },
            ],
        }
        # Only Day 2 is checked in -> deduplicated card MUST upgrade from planned -> visited!
        cards = extract_city_cards(
            trip,
            visit_evidence={("d2", "s-hotel"): {"state": "visited", "visited_at": "2027-04-11T07:55:00+09:00"}},
        )
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["status"], "visited")
        self.assertEqual(cards[0]["visit_basis"], "checkin")
        self.assertEqual(cards[0]["last_visited"], "2027-04-11")

    def test_p1_recap_external_prefs_edit_causes_zero_archive_writes(self):
        trip = _v5_trip("trp_r3_prefs_race")
        rec = build_trip_recap(trip, trip_dir=self.trip_dir)
        prop = propose_preference_updates(trip, rec, prefs_path=self.prefs_copy)
        sha = prop["prefs_sha256"]
        valid_id = prop["proposals"][0]["proposal_id"]

        # Simulate an external editor modifying preferences.md RIGHT AFTER Step 1's dry_run read
        real_read_bytes = Path.read_bytes
        reads = {"count": 0}

        def _external_edit_between_reads(self_p: Path) -> bytes:
            data = real_read_bytes(self_p)
            if self_p.resolve() == self.prefs_copy.resolve():
                reads["count"] += 1
                if reads["count"] == 1:
                    # External editor mutates preferences.md while lock doesn't stop non-cooperating editors
                    self.prefs_copy.write_bytes(data + b"\n- external editor change\n")
            return data

        archive_writes: list[Path] = []
        real_write_json = recap_mod._atomic_write_json

        def _spy_write_json(path: Path, payload: dict) -> None:
            archive_writes.append(Path(path))
            real_write_json(path, payload)

        with (
            mock.patch.object(Path, "read_bytes", _external_edit_between_reads),
            mock.patch.object(recap_mod, "_atomic_write_json", side_effect=_spy_write_json),
        ):
            with self.assertRaises(BaselineConflictError):
                recap_mod.archive_and_apply_preferences(
                    trip,
                    selected_ids=[valid_id],
                    expected_prefs_sha256=sha,
                    trip_dir=self.trip_dir,
                    library_root=self.lib_dir,
                    prefs_path=self.prefs_copy,
                    allow_cache=True,
                )

        self.assertEqual(archive_writes, [], "ZERO archive writes allowed when external editor modifies preferences.md")
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())
        self.assertFalse((self.lib_dir / "spend_archive.json").exists())
        self.assertFalse((self.lib_dir / "visits_archive.json").exists())

    def test_micro_feature_3_kml_offline_pin_pack_folders_and_privacy(self):
        import xml.etree.ElementTree as ET
        from extras_export import export_kml

        trip = _v5_trip("trp_r3_kml")
        trip["stays"][0]["lat"] = 34.6655
        trip["stays"][0]["lon"] = 135.5008
        trip["stays"][0]["note"] = "近难波站 PNR: SECRET77 https://ota.example/order/view/ABCDEF.pdf"
        trip["flights"][0]["pnr"] = "ZX9K2P"
        trip["flights"][0]["ticket_no"] = "205-1234567890"
        trip["days"][0]["stops"][0]["lat"] = 34.6873
        trip["days"][0]["stops"][0]["lon"] = 135.5262
        trip["days"][0]["stops"][0]["action"] = "早起登城 https://ota.example/voucher/V123.pdf"
        trip["days"][0]["stops"][1]["lat"] = 34.6687
        trip["days"][0]["stops"][1]["lon"] = 135.5013
        trip["days"][0]["meals"][0]["picks"][0]["lat"] = 34.6690
        trip["days"][0]["meals"][0]["picks"][0]["lon"] = 135.5020
        trip["days"][1]["stops"][0]["lat"] = 34.9671
        trip["days"][1]["stops"][0]["lon"] = 135.7727

        kml_path = export_kml(trip, self.tmp_root / "demo-route.kml")
        self.assertTrue(kml_path.is_file())
        xml_text = kml_path.read_text(encoding="utf-8")
        root = ET.fromstring(xml_text)
        ns = {"kml": "http://www.opengis.net/kml/2.2"}
        folder_names = [f.findtext("kml:name", "", ns) for f in root.findall(".//kml:Folder", ns)]
        self.assertTrue(any(n.startswith("Day 1") for n in folder_names), folder_names)
        self.assertTrue(any(n.startswith("Day 2") for n in folder_names), folder_names)
        self.assertIn("餐饮备选", folder_names)
        self.assertIn("住宿与交通", folder_names)
        # Zero private leaks
        for secret in ("SECRET77", "ABCDEF.pdf", "ZX9K2P", "1234567890", "V123.pdf"):
            self.assertNotIn(secret, xml_text)

        # Also test read-only on demo trip.json -> compact (~10KB), valid XML, trip.json SHA unchanged
        demo_path = PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"
        sha_before = hashlib.sha256(demo_path.read_bytes()).hexdigest()
        demo_trip = normalize_trip(json.loads(demo_path.read_text(encoding="utf-8-sig")))
        demo_kml = export_kml(demo_trip, self.tmp_root / "demo-route.kml")
        demo_xml = demo_kml.read_text(encoding="utf-8")
        ET.fromstring(demo_xml)
        self.assertLess(demo_kml.stat().st_size, 40_000)
        self.assertGreater(demo_kml.stat().st_size, 1_500)
        self.assertEqual(hashlib.sha256(demo_path.read_bytes()).hexdigest(), sha_before)

    def test_signoff_p0_d_reimporting_old_v3_pack_cannot_confirm_edited_v4_flight(self):
        # Astra v5.0.1 sign-off P0-D exact counterexample:
        # 1) v3 confirm flt-01 PVG->HND (1,736.8 km)
        trip_v3 = _v5_trip("trp_signoff_p0d")
        trip_v3["data_revision"] = 3
        trip_v3["flights"] = [{
            "flight_id": "flt-01",
            "carrier": "ANA",
            "flight_no": "NH968",
            "dep_iata": "PVG",
            "arr_iata": "HND",
            "dep_local": "2027-04-10T08:30",
            "dep_tz": "Asia/Shanghai",
            "arr_local": "2027-04-10T12:15",
            "arr_tz": "Asia/Tokyo",
            "status": "booked",
        }]
        (self.trip_dir / "trip.json").write_text(json.dumps(trip_v3, ensure_ascii=False), encoding="utf-8")

        pack_v3_bare = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_signoff_p0d",
            "data_revision": 3,
            "exported_at": "2027-04-13T01:00:00Z",
            "checkins": [],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": ["flt-01"],
        }
        p_v3_bare = self.tmp_root / "pack-v3-bare.json"
        p_v3_bare.write_text(json.dumps(pack_v3_bare, ensure_ascii=False), encoding="utf-8")
        apply_home(self.trip_dir, p_v3_bare, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        f1 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f1["flown_flights"], 1)
        self.assertAlmostEqual(f1["total_distance_km"], 1736.8, delta=50.0)

        # 2) v4 edit flt-01 keeping flight_id, changing route PVG->LAX -> plain archive gives 0 km
        trip_v4 = json.loads(json.dumps(trip_v3))
        trip_v4["data_revision"] = 4
        trip_v4["flights"][0]["arr_iata"] = "LAX"
        (self.trip_dir / "trip.json").write_text(json.dumps(trip_v4, ensure_ascii=False), encoding="utf-8")
        archive_trip_to_library(trip_v4, trip_dir=self.trip_dir, library_root=self.lib_dir, allow_cache=True)
        f2 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f2["flown_flights"], 0)
        self.assertEqual(f2["total_distance_km"], 0.0)

        # 3a) Re-import original v3 bare-ID pack into v4 trip -> MUST reject bare ID & remain 0 km!
        res_bare = apply_home(self.trip_dir, p_v3_bare, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertEqual(res_bare["flown_flight_ids"], [])
        self.assertEqual(len(res_bare["unmatched_entities"]["flown_flight_ids"]), 1)
        f3 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f3["flown_flights"], 0)
        self.assertEqual(f3["total_distance_km"], 0.0)

        # 3b) Pack carrying v3 route snapshot (PVG->HND) even with matching revision=4 -> snapshot mismatch, 0 km!
        pack_v3_snap = dict(pack_v3_bare)
        pack_v3_snap["data_revision"] = 4
        pack_v3_snap["flown_flights"] = [{
            "flight_id": "flt-01",
            "origin": "PVG",
            "destination": "HND",
            "dep_date": "2027-04-10",
            "flight_no": "NH968",
        }]
        p_v3_snap = self.tmp_root / "pack-v3-snap.json"
        p_v3_snap.write_text(json.dumps(pack_v3_snap, ensure_ascii=False), encoding="utf-8")
        res_snap = apply_home(self.trip_dir, p_v3_snap, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertEqual(res_snap["flown_flight_ids"], [])
        self.assertEqual(len(res_snap["unmatched_entities"]["flown_flight_ids"]), 1)
        f4 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f4["flown_flights"], 0)
        self.assertEqual(f4["total_distance_km"], 0.0)

        # 4) Fresh v4 pack with matching PVG->LAX snapshot DOES confirm flown
        pack_v4_ok = dict(pack_v3_bare)
        pack_v4_ok["data_revision"] = 3  # even across revisions, exact route snapshot matches!
        pack_v4_ok["flown_flights"] = [{
            "flight_id": "flt-01",
            "origin": "PVG",
            "destination": "LAX",
            "dep_date": "2027-04-10",
            "flight_no": "NH968",
        }]
        p_v4_ok = self.tmp_root / "pack-v4-ok.json"
        p_v4_ok.write_text(json.dumps(pack_v4_ok, ensure_ascii=False), encoding="utf-8")
        res_ok = apply_home(self.trip_dir, p_v4_ok, library_root=self.lib_dir, prefs_path=self.prefs_copy, allow_cache=True)
        self.assertEqual(res_ok["flown_flight_ids"], ["flt-01"])
        f5 = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f5["flown_flights"], 1)
        self.assertGreater(f5["total_distance_km"], 10000.0)

    def test_signoff_p0_e_kml_and_city_cards_scrub_order_no_and_private_url(self):
        from extras_export import export_kml

        trip = _v5_trip("trp_signoff_p0e")
        trip["stays"][0]["lat"] = 34.6655
        trip["stays"][0]["lon"] = 135.5008
        trip["stays"][0]["note"] = "前台核对 订单编号：998875544112 https://ota.example/order/view/ABCDEF.pdf?token=MARKER7 房费 ¥3,200"
        trip["days"][0]["stops"][0]["lat"] = 34.6873
        trip["days"][0]["stops"][0]["lon"] = 135.5262
        trip["days"][0]["stops"][0]["action"] = "09:30 入园 订单编号：998875544112 https://ota.example/order/view/ABCDEF.pdf?token=MARKER7 票价 ¥600"
        trip["days"][0]["meals"][0]["picks"][0]["lat"] = 34.6690
        trip["days"][0]["meals"][0]["picks"][0]["lon"] = 135.5020
        trip["days"][0]["meals"][0]["picks"][0]["note"] = "确认码：CONF8899 人均 JPY 1,000"

        kml_text = export_kml(trip, self.tmp_root / "signoff-p0e.kml").read_text(encoding="utf-8")
        cards_text = json.dumps(extract_city_cards(trip), ensure_ascii=False)

        for label, blob in (("kml", kml_text), ("city_cards", cards_text)):
            for secret in ("998875544112", "ABCDEF.pdf", "MARKER7", "CONF8899"):
                self.assertNotIn(secret, blob, f"Secret {secret!r} leaked in {label}")
        # Normal prices/times stay intact
        self.assertIn("09:30", kml_text)
        self.assertIn("¥600", kml_text)

    def test_signoff_p1_kml_unifies_wgs84_across_gcj02_stops_meals_stays(self):
        import xml.etree.ElementTree as ET
        from extras_export import export_kml
        from geo_nav import haversine_km

        gcj_lat, gcj_lon = 31.2304, 121.4737  # Shanghai GCJ-02 (~480m offset from WGS-84)
        raw_trip = {
            "schema_version": 3,
            "trip_id": "trp_signoff_gcj02",
            "title": "上海 GCJ-02 坐标统一测试",
            "destination": "上海",
            "coord_system": "gcj02",
            "stays": [{
                "id": "stay-sh",
                "name": "人民广场青旅",
                "nights": ["2027-04-10"],
                "lat": gcj_lat,
                "lon": gcj_lon,
            }],
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "上海",
                "stops": [{
                    "stop_id": "s01",
                    "name": "人民广场",
                    "start": "09:00",
                    "end": "10:00",
                    "lat": gcj_lat,
                    "lon": gcj_lon,
                }],
                "meals": [{
                    "meal_id": "m01",
                    "meal": "午餐",
                    "picks": [{
                        "cand_id": "c01",
                        "name": "生煎老店",
                        "lat": gcj_lat,
                        "lon": gcj_lon,
                    }],
                }],
            }],
        }

        ns = {"k": "http://www.opengis.net/kml/2.2"}
        for tag, tr in (("normalized", normalize_trip(json.loads(json.dumps(raw_trip)))), ("raw", raw_trip)):
            kml_path = export_kml(tr, self.tmp_root / f"gcj02-{tag}.kml")
            root = ET.fromstring(kml_path.read_text(encoding="utf-8"))
            coords_by_name: dict[str, tuple[float, float]] = {}
            for pm in root.findall(".//k:Placemark", ns):
                pt = pm.find("k:Point/k:coordinates", ns)
                if pt is not None and pt.text:
                    lon_s, lat_s, *_ = pt.text.strip().split(",")
                    coords_by_name[pm.findtext("k:name", "", ns)] = (float(lat_s), float(lon_s))
            self.assertEqual(len(coords_by_name), 3, f"{tag}: {coords_by_name}")
            pts = list(coords_by_name.values())
            # Must be converted to WGS-84 (NOT raw GCJ-02)
            self.assertGreater(haversine_km(gcj_lat, gcj_lon, pts[0][0], pts[0][1]) * 1000.0, 100.0)
            # Stop, meal, and stay MUST have 0.0 m drift from each other!
            for other in pts[1:]:
                drift_m = haversine_km(pts[0][0], pts[0][1], other[0], other[1]) * 1000.0
                self.assertLess(drift_m, 1.0, f"{tag}: KML GCJ-02 drift {drift_m:.1f}m between {coords_by_name}")


if __name__ == "__main__":
    unittest.main()
