"""v4.5 personal travel archive (boundary, city_cards, recap, guarded preferences) & #prep destination_brief tests."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import boundary  # noqa: E402
from boundary import (  # noqa: E402
    CACHE_ROOT,
    LIBRARY_ROOT,
    PROJECT_ROOT,
    BoundaryError,
    assert_library_path,
    library_write_lock,
)
import city_cards  # noqa: E402
from city_cards import archive_city_cards, extract_city_cards, query_city_cards  # noqa: E402
from handbook import render_handbook  # noqa: E402
from ledger import apply_merge_ledger, load_ledger, summarize_ledger  # noqa: E402
import recap as recap_mod  # noqa: E402
from recap import (  # noqa: E402
    BaselineConflictError,
    apply_preference_updates,
    archive_trip_to_library,
    build_trip_recap,
    propose_preference_updates,
    render_recap_markdown,
)
from schema_model import load_trip_with_context, normalize_trip  # noqa: E402


def _sample_trip() -> dict:
    return {
        "schema_version": 3,
        "trip_id": "trp_v45demo01",
        "title": "东京大阪背包独行测试",
        "destination": "东京",
        "region": "Japan",
        "budget": {
            "currency": "CNY",
            "range": "1,200–2,000（单人落地）",
            "items": [
                {"category": "住宿", "estimate": "400", "amount": 400},
                {"category": "餐饮", "estimate": "500", "amount": 500},
            ],
        },
        "flights": [
            {
                "flight_id": "flt-01",
                "carrier": "ANA",
                "flight_no": "NH968",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T01:30",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T05:15",
                "arr_tz": "Asia/Tokyo",
                "dep_terminal": "T2",
                "arr_terminal": "T3",
                "baggage_summary": "仅随身背包 7kg",
                "status": "booked",
                "official_manage_url": "https://www.ana.co.jp/zh/cn/",
                # Poisoned private fields that MUST NEVER leak into library/
                "pnr": "ZX9K2P",
                "ticket_no": "205-1234567890",
            }
        ],
        "stays": [
            {
                "id": "stay-tokyo-hostel",
                "nights": ["2027-04-10"],
                "name": "浅草背包客青旅 (Booking Ref: AB12CD)",
                "local": "Asakusa Backpackers Hostel",
                "property_type": "hostel_dorm",
                "location": "浅草站步行 3 分钟",
                "access": "都营浅草线直达羽田机场 38 分钟",
                "price": "JPY 3,800/晚",
                "note": "含免费耳塞，PNR: SECRET99 不可泄露",
                "lat": 35.712,
                "lon": 139.796,
                "verified_at": "2027-04-01",
                "valid_until": "2027-05-06",
            }
        ],
        "assumptions": [
            {
                "scope": "返程末班车",
                "item": "东京站往羽田夜间直达巴士已停运，21:05 必须改走电车",
                "status": "已核实",
            }
        ],
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京 · 浅草与秋叶原",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "place_key": "tokyo-sensoji",
                        "name": "浅草寺",
                        "local": "浅草寺 Senso-ji",
                        "start": "08:00",
                        "end": "09:30",
                        "lat": 35.7148,
                        "lon": 139.7967,
                        "highlight": "清晨免人挤人，免费入场",
                        "verified_at": "2027-04-01",
                    },
                    {
                        "stop_id": "d1-s02",
                        "place_key": "tokyo-akihabara",
                        "name": "秋叶原无线电会馆",
                        "local": "秋葉原ラジオ会館",
                        "start": "13:00",
                        "end": "16:00",
                        "lat": 35.6980,
                        "lon": 139.7720,
                        "highlight": "二次元手办与卡牌核心楼",
                        "verified_at": "2027-04-01",
                    },
                    {
                        "stop_id": "d1-s03",
                        "name": "隅田公园顺路散步",
                        "start": "16:30",
                        "end": "17:00",
                        "optional": True,
                        "highlight": "非必去备选",
                    },
                ],
                "meals": [
                    {
                        "meal_id": "d1-m01",
                        "meal": "午餐",
                        "time": "12:00",
                        "selected_cand_id": "d1-m01-p02",
                        "picks": [
                            {"cand_id": "d1-m01-p01", "name": "未选候选面馆", "price": "JPY 900"},
                            {
                                "cand_id": "d1-m01-p02",
                                "name": "秋叶原牛排饭",
                                "local": "秋葉原ステーキ",
                                "price": "JPY 1,280",
                                "specialty": "厚切牛肉盖饭",
                                "note": "11:30 错峰不排队，Confirmation: XY7788",
                                "verified_at": "2027-04-01",
                            },
                        ],
                    }
                ],
            },
            {
                "day_id": "d2",
                "date": "2027-04-11",
                "city": "大阪 · 难波",
                "stops": [
                    {
                        "stop_id": "d2-s01",
                        "place_key": "osaka-dotonbori",
                        "name": "道顿堀",
                        "local": "道頓堀",
                        "start": "10:00",
                        "end": "12:00",
                        "lat": 34.6687,
                        "lon": 135.5013,
                        "verified_at": "2027-04-01",
                    }
                ],
                "meals": [],
            },
        ],
    }


class TestLibraryBoundary(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v45-boundary-", dir=CACHE_ROOT))
        self.lib_dir = self.tmp_root / "library"
        self.lib_dir.mkdir()
        self.outside_dir = Path(tempfile.mkdtemp(prefix="v45-outside-"))

    def tearDown(self):
        # Remove any junctions/symlinks safely before rmtree
        for candidate in (self.lib_dir / "city_cards", self.tmp_root / "lib_junction"):
            if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                try:
                    os.rmdir(candidate)
                except OSError:
                    try:
                        candidate.unlink()
                    except OSError:
                        pass
        shutil.rmtree(self.tmp_root, ignore_errors=True)
        shutil.rmtree(self.outside_dir, ignore_errors=True)

    def test_allowlist_and_sensitive_tokens(self):
        self.assertEqual(LIBRARY_ROOT, Path(os.path.realpath(PROJECT_ROOT / "library")))

        # Valid allowlisted paths inside temp cache library
        for rel in (
            "city_cards/tokyo.json",
            "flights_archive.json",
            "spend_archive.json",
            "visits_archive.json",
            "recaps/trp_12345678.md",
            ".archive.lock",
        ):
            resolved = assert_library_path(self.lib_dir / rel, library_root=self.lib_dir, allow_cache=True)
            self.assertTrue(str(resolved).startswith(str(self.lib_dir)))

        # Disallow cache override when allow_cache=False
        with self.assertRaises(BoundaryError):
            assert_library_path(self.lib_dir / "flights_archive.json", library_root=self.lib_dir, allow_cache=False)

        # Reject non-allowlisted filenames & extensions
        for bad in (
            "notes.txt",
            "city_cards/tokyo.txt",
            "city_cards/.hidden.json",
            "recaps/trp_1.json",
            "sub/flights_archive.json",
            "../escape.json",
        ):
            with self.assertRaises(BoundaryError, msg=f"Should reject {bad}"):
                assert_library_path(self.lib_dir / bad, library_root=self.lib_dir, allow_cache=True)

        # Reject sensitive tokens (passport / ticket / confirmation / booking / pnr / .env)
        for sens in (
            "city_cards/passport.json",
            "city_cards/my_pnr.json",
            "city_cards/air_ticket.json",
            "city_cards/hotel_booking.json",
            "city_cards/confirmation_copy.json",
            "recaps/pnr_dump.md",
            ".env",
        ):
            with self.assertRaises(BoundaryError, msg=f"Should reject sensitive path {sens}"):
                assert_library_path(self.lib_dir / sens, library_root=self.lib_dir, allow_cache=True)

    def test_blocks_junction_or_symlink_escape(self):
        escape_link = self.lib_dir / "city_cards"
        created = False
        if os.name == "nt":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(escape_link), str(self.outside_dir)],
                capture_output=True,
                text=True,
            )
            created = res.returncode == 0
        else:
            os.symlink(self.outside_dir, escape_link, target_is_directory=True)
            created = True
        self.assertTrue(created, "Failed to create directory junction/symlink for boundary test")

        with self.assertRaises(BoundaryError):
            assert_library_path(escape_link / "tokyo.json", library_root=self.lib_dir, allow_cache=True)

    def test_library_write_lock_fixed_inode_reacquirable(self):
        with library_write_lock(self.lib_dir, timeout=1.0, allow_cache=True) as lock_path:
            self.assertEqual(lock_path.name, ".archive.lock")
            self.assertTrue(lock_path.is_file())
        # Fixed .archive.lock remains in place and is immediately re-acquirable
        self.assertTrue((self.lib_dir / ".archive.lock").is_file())
        with library_write_lock(self.lib_dir, timeout=0.5, allow_cache=True):
            pass


class TestCityCards(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v45-cards-", dir=CACHE_ROOT))
        self.lib_dir = self.tmp_root / "library"

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_extract_sanitizes_pnr_and_double_archive_idempotent(self):
        trip = normalize_trip(_sample_trip())
        cards = extract_city_cards(trip, visited_date="2027-04-11")
        cats = {c["category"] for c in cards}
        self.assertEqual(cats, {"stay", "meal", "poi"})

        # Only selected meal pick (秋叶原牛排饭) should be extracted, not unselected pick
        meal_names = [c["name"] for c in cards if c["category"] == "meal"]
        self.assertEqual(meal_names, ["秋叶原牛排饭"])

        # Non-visited optional stop should not clutter key POIs
        poi_names = {c["name"] for c in cards if c["category"] == "poi"}
        self.assertIn("浅草寺", poi_names)
        self.assertIn("秋叶原无线电会馆", poi_names)
        self.assertNotIn("隅田公园顺路散步", poi_names)

        # Zero PNRs / booking codes / confirmation refs anywhere in serialized cards
        dumped = json.dumps(cards, ensure_ascii=False)
        for secret in ("AB12CD", "SECRET99", "XY7788", "ZX9K2P", "1234567890"):
            self.assertNotIn(secret, dumped)

        # First archive
        res1 = archive_city_cards(trip, library_root=self.lib_dir, visited_date="2027-04-11", allow_cache=True)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["added"], len(cards))
        self.assertEqual(res1["updated"], 0)
        self.assertIn("tokyo", res1["cities"])
        self.assertIn("osaka", res1["cities"])
        tokyo_file = self.lib_dir / "city_cards" / "tokyo.json"
        self.assertTrue(tokyo_file.is_file())
        bytes_after_first = tokyo_file.read_bytes()

        # Second identical archive -> 100% idempotent
        res2 = archive_city_cards(trip, library_root=self.lib_dir, visited_date="2027-04-11", allow_cache=True)
        self.assertEqual(res2["added"], 0)
        self.assertEqual(res2["updated"], 0)
        self.assertEqual(res2["unchanged"], len(cards))
        self.assertEqual(tokyo_file.read_bytes(), bytes_after_first)

    def test_query_city_cards_90_day_staleness_and_valid_until(self):
        trip = normalize_trip(_sample_trip())
        archive_city_cards(trip, library_root=self.lib_dir, visited_date="2027-04-11", allow_cache=True)

        # Within 90 days AND before valid_until (2027-04-25): all fresh
        q_fresh = query_city_cards("东京", library_root=self.lib_dir, as_of="2027-04-25", allow_cache=True)
        self.assertGreaterEqual(q_fresh["count"], 3)
        self.assertEqual(q_fresh["stale_count"], 0)
        self.assertTrue(all(not c["needs_reverify"] for c in q_fresh["cards"]))

        # Within 90 days (2027-05-15) BUT stay has valid_until="2027-05-05" -> stay flagged stale!
        q_valid = query_city_cards("Tokyo", category="stay", library_root=self.lib_dir, as_of="2027-05-15", allow_cache=True)
        self.assertEqual(q_valid["count"], 1)
        self.assertTrue(q_valid["cards"][0]["needs_reverify"])
        self.assertIn("valid_until", q_valid["cards"][0]["reverify_reason"])

        # >90 days later (2027-08-05 = 116 days after 2027-04-11) -> all Tokyo cards flagged needs_reverify=True
        q_old = query_city_cards("东京", library_root=self.lib_dir, as_of="2027-08-05", allow_cache=True)
        self.assertEqual(q_old["stale_count"], q_old["count"])
        for c in q_old["cards"]:
            self.assertTrue(c["needs_reverify"])
            self.assertIn("90", c["reverify_reason"])


class TestRecapAndArchive(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(tempfile.mkdtemp(prefix="v45-recap-", dir=CACHE_ROOT))
        self.trip_dir = self.tmp_root / "2027-04-demo"
        self.trip_dir.mkdir()
        self.lib_dir = self.tmp_root / "library"
        self.prefs_copy = self.tmp_root / "preferences.md"
        shutil.copyfile(PROJECT_ROOT / "preferences.example.md", self.prefs_copy)

    def tearDown(self):
        shutil.rmtree(self.tmp_root, ignore_errors=True)

    def test_recap_archive_idempotency_and_guarded_prefs(self):
        trip = normalize_trip(_sample_trip())
        # Record solo expenses + partial refund in temp trip private/ledger.json
        apply_merge_ledger(
            self.trip_dir,
            [
                {
                    "event_id": "ev-stay-1",
                    "ts": "2027-04-10T08:00:00Z",
                    "kind": "expense",
                    "amount_minor": 3800,
                    "currency": "JPY",
                    "fx_to_base": "0.048",
                    "category": "住宿",
                    "linked_entity_id": "stay-tokyo-hostel",
                    "source": "manual",
                },
                {
                    "event_id": "ev-food-1",
                    "ts": "2027-04-10T12:30:00Z",
                    "kind": "expense",
                    "amount_minor": 120000,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "category": "餐饮",
                    "note": "拉面与和牛",
                    "source": "mobile_draft",
                },
                {
                    "event_id": "ev-food-r1",
                    "ts": "2027-04-10T13:00:00Z",
                    "kind": "refund",
                    "amount_minor": 20000,
                    "currency": "CNY",
                    "fx_to_base": "1",
                    "reverses_event_id": "ev-food-1",
                    "source": "manual",
                },
            ],
            expected_trip_id=trip["trip_id"],
        )
        ledger_sum = summarize_ledger(load_ledger(self.trip_dir), trip=trip)

        # Mobile checkins (v5 trip-owned format): visited 2 stops in Tokyo, explicitly skipped 2 stops
        checkins = {
            "schema": "trip-pack/v1",
            "trip_id": trip["trip_id"],
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "visited_at": "2027-04-10T08:30:00+09:00"},
                {"day_id": "d1", "stop_id": "d1-s02", "state": "visited", "visited_at": "2027-04-10T13:30:00+09:00"},
                {"day_id": "d1", "stop_id": "d1-s03", "state": "skipped"},
                {"day_id": "d2", "stop_id": "d2-s01", "state": "skipped"},
            ],
        }
        recap = build_trip_recap(
            trip,
            trip_dir=self.trip_dir,
            checkins_data=checkins,
            ledger_summary=ledger_sum,
            takeaways={"notes": ["早起逛浅草寺体验最佳"]},
        )
        pva = recap["plan_vs_actual"]
        self.assertTrue(pva["has_checkins"])
        self.assertEqual(pva["planned_stops"], 4)
        self.assertEqual(pva["visited_count"], 2)
        self.assertEqual(pva["skipped_count"], 2)
        self.assertEqual(pva["completion_pct"], 50.0)
        self.assertEqual(recap["spend"]["net_base_minor"], ledger_sum["net_base_minor"])
        self.assertIn("best_bed", recap["top_takeaways"])
        self.assertIn("transit_pitfall", recap["top_takeaways"])
        self.assertIn("over_budget_category", recap["top_takeaways"])

        md = render_recap_markdown(recap)
        self.assertIn("旅后复盘：东京大阪背包独行测试", md)
        self.assertIn("道顿堀", md)
        self.assertIn("Top-3 单人复盘心得", md)

        # Archive to library (1st time) with explicit flown confirmation for flt-01
        arch1 = archive_trip_to_library(
            trip,
            trip_dir=self.trip_dir,
            recap=recap,
            ledger_summary=ledger_sum,
            checkins_data=checkins,
            flown_flight_ids=["flt-01"],
            library_root=self.lib_dir,
            allow_cache=True,
        )
        self.assertTrue(arch1["ok"])
        self.assertTrue(Path(arch1["recap_library_path"]).is_file())
        self.assertTrue(Path(arch1["recap_trip_path"]).is_file())

        # Check flights_archive.json: PVG->HND distance_km computed (~1750 km) because flown, ZERO PNR/ticket
        f_doc = json.loads((self.lib_dir / "flights_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(f_doc["total_flights"], 1)
        self.assertEqual(f_doc["flown_flights"], 1)
        flt = f_doc["flights"][0]
        self.assertEqual((flt["dep_iata"], flt["arr_iata"]), ("PVG", "HND"))
        self.assertTrue(flt["flown"])
        self.assertIsNotNone(flt["distance_km"])
        self.assertTrue(1650 < flt["distance_km"] < 1900)
        f_raw = json.dumps(f_doc, ensure_ascii=False)
        self.assertNotIn("ZX9K2P", f_raw)
        self.assertNotIn("1234567890", f_raw)

        # Check spend_archive.json
        s_doc = json.loads((self.lib_dir / "spend_archive.json").read_text(encoding="utf-8"))
        self.assertEqual(s_doc["trips_count"], 1)
        self.assertEqual(s_doc["trips"][0]["net_base_minor"], ledger_sum["net_base_minor"])
        self.assertIn("餐饮", s_doc["trips"][0]["by_category"])

        # Check visits_archive.json split: planned has Tokyo + Osaka; checked_in & recap_confirmed have ONLY Tokyo!
        v_doc = json.loads((self.lib_dir / "visits_archive.json").read_text(encoding="utf-8"))
        self.assertEqual({x["city_slug"] for x in v_doc["planned"]}, {"tokyo", "osaka"})
        self.assertEqual({x["city_slug"] for x in v_doc["checked_in"]}, {"tokyo"})
        self.assertEqual({x["city_slug"] for x in v_doc["recap_confirmed"]}, {"tokyo"})

        # Archive 2nd time -> 100% idempotent
        arch2 = archive_trip_to_library(
            trip,
            trip_dir=self.trip_dir,
            recap=recap,
            ledger_summary=ledger_sum,
            checkins_data=checkins,
            flown_flight_ids=["flt-01"],
            library_root=self.lib_dir,
            allow_cache=True,
        )
        self.assertEqual(arch2["flights_archive"]["added"], 0)
        self.assertEqual(arch2["flights_archive"]["updated"], 0)
        self.assertEqual(arch2["spend_archive"]["added"], 0)
        self.assertEqual(arch2["visits_archive"]["added"], 0)
        self.assertEqual(arch2["city_cards"]["added"], 0)

        # Guarded preferences.md feedback on temp copy (NEVER real preferences.md)
        orig_bytes = self.prefs_copy.read_bytes()
        orig_sha = hashlib.sha256(orig_bytes).hexdigest()
        prop = propose_preference_updates(trip, recap, prefs_path=self.prefs_copy)
        self.assertEqual(prop["prefs_sha256"], orig_sha)
        self.assertGreaterEqual(len(prop["proposals"]), 2)
        p0_id = prop["proposals"][0]["proposal_id"]
        p1_id = prop["proposals"][1]["proposal_id"]
        self.assertRegex(p0_id, r"^P-[0-9a-f]{12}$")
        self.assertRegex(p1_id, r"^P-[0-9a-f]{12}$")
        # Strictly read-only!
        self.assertEqual(self.prefs_copy.read_bytes(), orig_bytes)

        # Missing or mismatched SHA-256 MUST fail with BaselineConflictError (subclass of ValueError)
        with self.assertRaises(BaselineConflictError):
            apply_preference_updates([p0_id], prop, prefs_path=self.prefs_copy, expected_prefs_sha256="")
        with self.assertRaises(ValueError):
            apply_preference_updates([p0_id], prop, prefs_path=self.prefs_copy, expected_prefs_sha256="deadbeef" * 8)
        self.assertEqual(self.prefs_copy.read_bytes(), orig_bytes)

        # Apply ONLY first proposal with matching SHA -> only first appended, second NOT appended
        res_apply = apply_preference_updates(
            [p0_id], prop, prefs_path=self.prefs_copy, expected_prefs_sha256=orig_sha
        )
        self.assertTrue(res_apply["changed"])
        self.assertEqual(res_apply["applied_ids"], [p0_id])
        updated_text = self.prefs_copy.read_text(encoding="utf-8")
        self.assertIn(prop["proposals"][0]["marker"], updated_text)
        self.assertNotIn(prop["proposals"][1]["marker"], updated_text)

        # Stale orig_sha now fails; re-applying first proposal with fresh SHA is idempotent noop
        with self.assertRaises(BaselineConflictError):
            apply_preference_updates([p1_id], prop, prefs_path=self.prefs_copy, expected_prefs_sha256=orig_sha)
        res_noop = apply_preference_updates(
            [p0_id], prop, prefs_path=self.prefs_copy, expected_prefs_sha256=res_apply["after_sha256"]
        )
        self.assertFalse(res_noop["changed"])
        self.assertEqual(res_noop["skipped_ids"], [p0_id])


class TestHandbookDestinationBrief(unittest.TestCase):
    def test_handbook_prep_brief_and_zero_regression(self):
        demo_path = PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"
        trip, ctx, _ = load_trip_with_context(demo_path)
        trip.pop("destination_brief", None)
        trip.pop("flights", None)

        # 1. Without destination_brief / flights: zero regression
        html_base = render_handbook(trip, ctx, as_of=date(2026, 12, 1))
        self.assertNotIn('id="prep-brief"', html_base)
        self.assertNotIn('id="prep-flights"', html_base)

        # 2. With fresh destination_brief & flights
        trip_with = json.loads(json.dumps(trip, ensure_ascii=False))
        trip_with["destination_brief"] = {
            "visa_rule": "单次/多次日本贴纸签，提前填妥 Visit Japan Web 截好离线二维码",
            "emergency_numbers": [
                {"label": "报警", "number": "110", "note": "支持英语"},
                {"label": "火警/急救", "number": "119"},
            ],
            "embassy_contact": {
                "name": "中国驻日本大使馆领保",
                "phone": "+81-3-6450-2195",
                "note": "24 小时领事保护热线",
            },
            "power_plug_voltage": "双扁插 A 型 · 100V 50Hz（手机/相机宽电压直插无需转换器）",
            "payment_ratio": "约 80% 刷卡 / Mobile Suica，小店拉面与神社准备 JPY 10,000 现金",
            "sim_esim_note": "提前购 3 日日本 eSIM（Docomo/KDDI 频段），落地开漫游即连",
            "source": "https://www.cn.emb-japan.go.jp/",
            "verified_at": "2026-11-20",
            "valid_until": "2027-06-30",
        }
        trip_with["flights"] = [
            {
                "flight_id": "flt-01",
                "carrier": "ANA",
                "flight_no": "NH968",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T01:30",
                "arr_local": "2027-04-10T05:15",
                "dep_terminal": "T2",
                "arr_terminal": "T3",
                "baggage_summary": "仅随身小包+登机箱",
                "status": "booked",
                "official_manage_url": "https://www.ana.co.jp/zh/cn/",
            }
        ]
        html_fresh = render_handbook(trip_with, ctx, as_of=date(2026, 12, 1))
        self.assertIn('id="prep-brief" data-brief-stale="false"', html_fresh)
        self.assertNotIn('data-brief-stale-badge="1"', html_fresh)
        self.assertIn('href="tel:110"', html_fresh)
        self.assertIn('href="tel:119"', html_fresh)
        self.assertIn('href="tel:+81364502195"', html_fresh)
        self.assertIn('id="prep-flights"', html_fresh)
        self.assertIn("NH968", html_fresh)
        self.assertIn("https://www.umetrip.com/", html_fresh)

        # Confirm brief sits ONLY inside #prep (not inside #day-1 or #shopping)
        prep_pos = html_fresh.index('id="prep"')
        brief_pos = html_fresh.index('id="prep-brief"')
        self.assertGreater(brief_pos, prep_pos)

        # 3. With expired valid_until -> amber stale badge rendered
        trip_with["destination_brief"]["valid_until"] = "2026-11-01"
        html_stale = render_handbook(trip_with, ctx, as_of=date(2026, 12, 1))
        self.assertIn('id="prep-brief" data-brief-stale="true"', html_stale)
        self.assertIn('data-brief-stale-badge="1"', html_stale)
        self.assertIn("信息已过有效期", html_stale)


if __name__ == "__main__":
    unittest.main()
