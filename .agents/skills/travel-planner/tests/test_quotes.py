"""Unit tests for solo extreme-backpacker quotes engine & V1 proposal comparison tables."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gate import plan_digest
from io_primitives import LockTimeoutError
from proposal import render_proposal, render_quotes_section
from quotes import (
    QUOTES_LOCK_NAME,
    _parse_fli_results,
    _quotes_lock,
    add_flight_offer,
    add_hotel_offer,
    add_watch,
    build_search_links,
    compute_overnight,
    empty_quotes,
    fetch_live_fli_offers,
    list_watches,
    load_quotes,
    quotes_path,
    rank_flight_offers,
    rank_hotel_offers,
    run_watches,
    select_offer,
    summarize_quotes,
    watch_schedule_hint,
)
from schema_model import normalize_trip


def _minimal_trip() -> dict:
    return {
        "title": "东京单人极限背包 48h",
        "subtitle": "机票与青旅独立比价测试",
        "revision": "v1",
        "region": "Japan",
        "budget": {"currency": "CNY", "range": "2,500-3,500", "scope": "单人"},
        "sources": [{"title": "羽田机场官网", "url": "https://tokyo-haneda.com/", "checked": "2027-04-01"}],
        "days": [
            {
                "date": "2027-04-10",
                "city": "东京",
                "local": "Tokyo",
                "zone": "Asia/Tokyo",
                "title": "筑地与秋叶原",
                "summary": "顺时针轻装探索",
                "stops": [
                    {
                        "stop_id": "tsukiji",
                        "name": "筑地场外市场",
                        "local": "Tsukiji Outer Market",
                        "start": "08:30",
                        "end": "09:30",
                        "lat": 35.6655,
                        "lon": 139.7707,
                        "action": "早市海鲜早餐",
                    },
                    {
                        "stop_id": "akiba",
                        "name": "秋叶原电器街",
                        "local": "Akihabara",
                        "start": "10:15",
                        "end": "13:00",
                        "lat": 35.6984,
                        "lon": 139.7731,
                        "action": "无线电会馆与复古游戏",
                    },
                ],
            }
        ],
    }


class TestQuotesEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="travel-quotes-test-")
        self.trip_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_flight_ranking_carry_on_default_baggage_badges_and_unknown_exclusion(self) -> None:
        # 1. LCC red-eye with personal item only & extra checked bag fee (should NOT be added by default!)
        f_lcc = add_flight_offer(self.trip_dir, {
            "airline": "春秋航空",
            "flight_no": "9C8515",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-09T21:00+08:00",
            "arrive_local": "2027-04-10T01:00+09:00",
            "stops": 0,
            "baggage_policy": "personal_item_only",
            "baggage_detail": "仅 7kg 随身小包，不含登机箱/托运",
            "fees": {
                "base_fare": {"amount": 850, "status": "extra"},
                "taxes_fees": {"amount": 320, "status": "extra"},
                "extra_bag_fee": {"amount": 280, "status": "extra"},
            },
            "airport_transit_note": "01:00 机场航站楼公共区过夜，衔接 05:30 首班机场线",
            "airport_transit_cost": 25,
        })
        # 2. Full-service daytime flight where taxes_fees is INCLUDED (MUST NOT double-count 360!)
        f_full = add_flight_offer(self.trip_dir, {
            "airline": "全日空 ANA",
            "flight_no": "NH968",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-10T09:15+08:00",
            "arrive_local": "2027-04-10T13:00+09:00",
            "stops": 0,
            "baggage_policy": "checked_included",
            "baggage_detail": "含 23kg 托运 + 10kg 手提登机箱",
            "fees": {
                "base_fare": {"amount": 1520, "status": "extra"},
                "taxes_fees": {"amount": 360, "status": "included"},
            },
            "airport_transit_note": "白天京急快特直达市区",
            "airport_transit_cost": 22,
        })
        # 3. Ultra-low headline fare with UNKNOWN taxes (MUST be disqualified from cheapest!)
        f_unknown = add_flight_offer(self.trip_dir, {
            "airline": "未知廉航",
            "flight_no": "XX101",
            "origin": "PVG",
            "destination": "NRT",
            "depart_local": "2027-04-10T07:30+08:00",
            "arrive_local": "2027-04-10T11:20+09:00",
            "stops": 0,
            "baggage_policy": "carry_on_included",
            "fees": {
                "base_fare": {"amount": 599, "status": "extra"},
                "taxes_fees": {"amount": None, "status": "unknown"},
            },
        })
        # 4. Mid-range carry-on flight with faster duration (160m)
        f_fast = add_flight_offer(self.trip_dir, {
            "airline": "日本航空 JAL",
            "flight_no": "JL082",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-10T14:00+08:00",
            "arrive_local": "2027-04-10T17:40+09:00",
            "duration_min": 160,
            "stops": 0,
            "baggage_policy": "carry_on_included",
            "fees": {
                "base_fare": {"amount": 1390, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "confirmed_zero"},
                "extra_bag_fee": {"amount": None, "status": "unknown"},
            },
        })

        # Verify default carry-on calculation & no double counting
        self.assertEqual(f_lcc["total_cash"], 1170.0)  # 850 + 320; 280 checked bag NOT added; 25 transit NOT bundled!
        self.assertEqual(f_lcc["total_cash_with_checked_bag"], 1450.0)
        self.assertEqual(f_lcc["duration_min"], 180)  # auto-derived across +08:00 -> +09:00
        self.assertEqual(f_lcc["baggage_badge"], "仅随身小包")

        self.assertEqual(f_full["total_cash"], 1520.0)  # included 360 tax NEVER double-counted!
        self.assertEqual(f_full["baggage_badge"], "含托运")

        self.assertIsNone(f_unknown["total_cash"])
        self.assertEqual(f_unknown["known_cash_total"], 599.0)
        self.assertTrue(f_unknown["has_unknown_core_fee"])
        self.assertEqual(f_unknown["baggage_badge"], "含手提登机箱")

        self.assertEqual(f_fast["total_cash"], 1390.0)
        self.assertFalse(f_fast["has_unknown_core_fee"])  # unknown checked-bag fee ignored in default carry-on mode!

        q = load_quotes(self.trip_dir)
        ranked = rank_flight_offers(q)  # default include_checked_bag=False
        self.assertEqual(ranked["total_candidates"], 4)
        self.assertEqual(ranked["eligible_for_cheapest"], 3)

        # Unknown-fee flight MUST sort after known-fee flights and NEVER get cheapest
        self.assertEqual(ranked["ranked"][0]["observation_id"], f_lcc["observation_id"])
        self.assertEqual(ranked["ranked"][-1]["observation_id"], f_unknown["observation_id"])

        picks_by_key = {p["pick_key"]: p for p in ranked["picks"]}
        self.assertEqual(len(ranked["picks"]), 3)
        self.assertEqual(picks_by_key["cheapest"]["observation_id"], f_lcc["observation_id"])
        self.assertEqual(picks_by_key["cheapest"]["pick_label"], "最低总价")
        self.assertEqual(picks_by_key["fastest"]["observation_id"], f_fast["observation_id"])
        self.assertEqual(picks_by_key["fastest"]["pick_label"], "最省时")
        self.assertEqual(picks_by_key["best_timing"]["observation_id"], f_full["observation_id"])
        self.assertEqual(picks_by_key["best_timing"]["pick_label"], "时段最顺")
        self.assertNotIn(f_unknown["observation_id"], {p["observation_id"] for p in ranked["picks"]})

        # Explicitly requesting checked bag flips f_fast to unknown-core-fee & adds 280 to f_lcc
        ranked_with_bag = rank_flight_offers(q, include_checked_bag=True)
        by_id = {o["observation_id"]: o for o in ranked_with_bag["ranked"]}
        self.assertEqual(by_id[f_lcc["observation_id"]]["total_cash"], 1450.0)
        self.assertEqual(by_id[f_full["observation_id"]]["total_cash"], 1520.0)
        self.assertTrue(by_id[f_fast["observation_id"]]["has_unknown_core_fee"])
        self.assertIsNone(by_id[f_fast["observation_id"]]["total_cash"])

        # Fixed OS kernel lock file persists and is immediately re-acquirable after writes
        self.assertTrue((self.trip_dir / QUOTES_LOCK_NAME).exists())
        with _quotes_lock(self.trip_dir, timeout=0.5):
            pass

    def test_flight_two_candidates_returns_two_never_pads_three(self) -> None:
        add_flight_offer(self.trip_dir, {
            "airline": "乐桃航空",
            "flight_no": "MM898",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-09T23:55+08:00",
            "arrive_local": "2027-04-10T03:55+09:00",
            "baggage_policy": "unknown",
            "fees": {
                "base_fare": {"amount": 920, "status": "extra"},
                "taxes_fees": {"amount": 200, "status": "extra"},
            },
        })
        add_flight_offer(self.trip_dir, {
            "airline": "东方航空",
            "flight_no": "MU537",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-10T09:10+08:00",
            "arrive_local": "2027-04-10T13:30+09:00",
            "baggage_policy": "含托运",
            "fees": {
                "base_fare": {"amount": 1680, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "included"},
            },
        })
        ranked = rank_flight_offers(load_quotes(self.trip_dir))
        self.assertEqual(len(ranked["picks"]), 2)
        self.assertEqual(ranked["ranked"][0]["baggage_badge"], "行李政策未知")
        self.assertEqual(ranked["ranked"][1]["baggage_badge"], "含托运")
        self.assertEqual({p["pick_key"] for p in ranked["picks"]}, {"cheapest", "best_timing"})

    def test_all_unknown_fees_never_award_cheapest_for_flight_or_hotel(self) -> None:
        add_flight_offer(self.trip_dir, {
            "airline": "未知税航司A",
            "flight_no": "UA1",
            "duration_min": 180,
            "fees": {"base_fare": {"amount": 500, "status": "extra"}},  # taxes_fees omitted -> unknown!
        })
        add_hotel_offer(self.trip_dir, {
            "name": "未知税青旅A",
            "property_type": "hostel_dorm",
            "nights": 1,
            "fees": {"room_rate": {"amount": 120, "status": "extra"}},  # taxes_fees omitted -> unknown!
            "transit_min_to_hub": 10,
        })
        q = load_quotes(self.trip_dir)
        rf = rank_flight_offers(q)
        rh = rank_hotel_offers(q)
        self.assertEqual(rf["eligible_for_cheapest"], 0)
        self.assertEqual(rh["eligible_for_cheapest"], 0)
        self.assertNotIn("cheapest", {p["pick_key"] for p in rf["picks"]})
        self.assertNotIn("cheapest", {p["pick_key"] for p in rh["picks"]})
        # Also verify mismatched nights vs checkin/checkout raises ValueError
        with self.assertRaises(ValueError):
            add_hotel_offer(self.trip_dir, {
                "name": "日期冲突青旅",
                "checkin": "2027-04-10",
                "checkout": "2027-04-12",
                "nights": 1,
                "fees": {"room_rate": {"amount": 150, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
            })

    def test_invalid_fee_status_raises(self) -> None:
        with self.assertRaises(ValueError):
            add_flight_offer(self.trip_dir, {
                "airline": "Test",
                "fees": {
                    "base_fare": {"amount": 500, "status": "bogus_status"},
                    "taxes_fees": {"amount": 0, "status": "included"},
                },
            })

    def test_hotel_ranking_hostel_capsule_budget_airport_cheapest_first(self) -> None:
        # 1. Budget hotel (more expensive, super flexible free cancel)
        h_budget = add_hotel_offer(self.trip_dir, {
            "name": "浅草示范青旅平价酒店",
            "property_type": "budget_hotel",
            "area": "新桥",
            "checkin": "2027-04-10",
            "checkout": "2027-04-12",
            "currency": "CNY",
            "fees": {
                "room_rate": {"amount": 920, "status": "extra"},
                "taxes_fees": {"amount": 92, "status": "included"},  # must NOT double-count!
                "city_tax": {"amount": 20, "status": "extra"},
            },
            "transit_min_to_hub": 12,
            "transit_note": "山手线/银座线步行 3 分钟",
            "free_cancel_until": "2027-04-09T23:59+09:00",
            "free_cancel_tz": "Asia/Tokyo",
        })
        # 2. Capsule hotel (mid price, fastest transit to Day 1 hub)
        h_capsule = add_hotel_offer(self.trip_dir, {
            "name": "Nine Hours 滨松町胶囊",
            "property_type": "capsule",
            "area": "滨松町",
            "checkin": "2027-04-10",
            "checkout": "2027-04-12",
            "currency": "CNY",
            "fees": {
                "room_rate": {"amount": 480, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "included"},
                "city_tax": {"amount": 20, "status": "extra"},
            },
            "transit_min_to_hub": 5,
            "transit_note": "羽田单轨直达站步行 2 分钟",
            "is_free_cancel": False,
        })
        # 3. Hostel dorm (cheapest paid option with extra city tax included in real cash total)
        h_hostel = add_hotel_offer(self.trip_dir, {
            "name": "Nui. HOSTEL 藏前青旅床位",
            "property_type": "hostel_dorm",
            "area": "浅草/藏前",
            "checkin": "2027-04-10",
            "checkout": "2027-04-12",
            "currency": "CNY",
            "fees": {
                "room_rate": {"amount": 320, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "included"},
                "city_tax": {"amount": 20, "status": "extra"},
            },
            "transit_min_to_hub": 18,
            "transit_note": "都营浅草线藏前站步行 3 分钟",
            "free_cancel_until": "2027-04-07T18:00+09:00",
            "free_cancel_tz": "Asia/Tokyo",
        })
        # 4. Super cheap headline hostel with UNKNOWN city_tax -> MUST be excluded from cheapest!
        h_unknown = add_hotel_offer(self.trip_dir, {
            "name": "某特价青旅（税费未明）",
            "property_type": "hostel_dorm",
            "area": "浅草",
            "checkin": "2027-04-10",
            "checkout": "2027-04-12",
            "currency": "CNY",
            "fees": {
                "room_rate": {"amount": 180, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "included"},
                "city_tax": {"amount": None, "status": "unknown"},
            },
            "transit_min_to_hub": 22,
            "is_free_cancel": False,
        })

        self.assertEqual(h_hostel["nights"], 2)
        self.assertEqual(h_hostel["total_cash"], 340.0)  # 320 + 20 extra city tax
        self.assertEqual(h_hostel["nightly_cash"], 170.0)
        self.assertEqual(h_hostel["property_type_badge"], "青旅床位")

        self.assertEqual(h_capsule["total_cash"], 500.0)
        self.assertEqual(h_capsule["property_type_badge"], "胶囊")

        self.assertEqual(h_budget["total_cash"], 940.0)  # 920 + 20; 92 included tax NOT double-counted!
        self.assertEqual(h_budget["property_type_badge"], "平价宾馆")

        self.assertTrue(h_unknown["has_unknown_core_fee"])
        self.assertIsNone(h_unknown["total_cash"])

        ranked = rank_hotel_offers(load_quotes(self.trip_dir))
        order_ids = [o["observation_id"] for o in ranked["ranked"]]
        # Cheapest known first: hostel (340) -> capsule (500) -> budget (940) -> unknown (disqualified last)
        self.assertEqual(
            order_ids,
            [
                h_hostel["observation_id"],
                h_capsule["observation_id"],
                h_budget["observation_id"],
                h_unknown["observation_id"],
            ],
        )

        picks = {p["pick_key"]: p for p in ranked["picks"]}
        self.assertEqual(len(ranked["picks"]), 3)
        self.assertEqual(picks["cheapest"]["observation_id"], h_hostel["observation_id"])
        self.assertEqual(picks["cheapest"]["pick_label"], "最低总价")
        self.assertEqual(picks["best_transit"]["observation_id"], h_capsule["observation_id"])
        self.assertEqual(picks["best_transit"]["pick_label"], "交通最顺")
        self.assertEqual(picks["best_flex"]["observation_id"], h_budget["observation_id"])
        self.assertEqual(picks["best_flex"]["pick_label"], "免费取消最灵活")

        # Adding airport_sleep (0 cash) becomes the absolute cheapest option
        h_airport = add_hotel_offer(self.trip_dir, {
            "name": "羽田 T3 2F 陆侧长椅过夜",
            "property_type": "airport_sleep",
            "area": "羽田机场 T3",
            "nights": 1,
            "currency": "CNY",
            "transit_min_to_hub": 30,
            "transit_note": "05:30 首班机场快线进城",
        })
        self.assertEqual(h_airport["total_cash"], 0.0)
        self.assertEqual(h_airport["property_type_badge"], "机场过夜")
        self.assertFalse(h_airport["has_unknown_core_fee"])
        ranked2 = rank_hotel_offers(load_quotes(self.trip_dir))
        self.assertEqual(ranked2["ranked"][0]["observation_id"], h_airport["observation_id"])
        picks2 = {p["pick_key"]: p for p in ranked2["picks"]}
        self.assertEqual(picks2["cheapest"]["observation_id"], h_airport["observation_id"])

    def test_select_offer_freeze_survives_refresh_and_preserves_trip_digest(self) -> None:
        trip_file = self.trip_dir / "trip.json"
        raw_trip = _minimal_trip()
        trip_bytes = json.dumps(raw_trip, ensure_ascii=False, indent=2).encode("utf-8")
        trip_file.write_bytes(trip_bytes)
        digest_before = plan_digest(normalize_trip(copy.deepcopy(raw_trip)))

        f1 = add_flight_offer(self.trip_dir, {
            "airline": "春秋航空",
            "flight_no": "9C8515",
            "origin": "PVG",
            "destination": "HND",
            "baggage_policy": "personal_item_only",
            "fees": {"base_fare": {"amount": 850, "status": "extra"}, "taxes_fees": {"amount": 320, "status": "extra"}},
        })
        h1 = add_hotel_offer(self.trip_dir, {
            "name": "藏前青旅床位",
            "property_type": "hostel_dorm",
            "nights": 1,
            "fees": {"room_rate": {"amount": 180, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })

        sel_f = select_offer(self.trip_dir, "flight", f1["observation_id"])
        sel_h = select_offer(self.trip_dir, "hotel", h1["observation_id"])
        self.assertEqual(sel_f["status"], "selected")  # NEVER auto-booked!
        self.assertEqual(sel_f["frozen_offer"]["total_cash"], 1170.0)
        self.assertEqual(sel_h["frozen_offer"]["total_cash"], 180.0)

        # Simulate subsequent market price refresh (same flight jumps to 1590, hotel drops to 160)
        add_flight_offer(self.trip_dir, {
            "airline": "春秋航空",
            "flight_no": "9C8515",
            "origin": "PVG",
            "destination": "HND",
            "baggage_policy": "personal_item_only",
            "fees": {"base_fare": {"amount": 1270, "status": "extra"}, "taxes_fees": {"amount": 320, "status": "extra"}},
        })
        add_hotel_offer(self.trip_dir, {
            "name": "藏前青旅床位",
            "property_type": "hostel_dorm",
            "nights": 1,
            "fees": {"room_rate": {"amount": 160, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })

        q_after = load_quotes(self.trip_dir)
        self.assertEqual(len(q_after["flights"]), 2)
        self.assertEqual(len(q_after["hotels"]), 2)
        self.assertEqual(len(q_after["price_history"]), 4)
        # Frozen selections MUST survive intact!
        self.assertEqual(q_after["selections"]["flight"]["observation_id"], f1["observation_id"])
        self.assertEqual(q_after["selections"]["flight"]["frozen_offer"]["total_cash"], 1170.0)
        self.assertEqual(q_after["selections"]["hotel"]["observation_id"], h1["observation_id"])
        self.assertEqual(q_after["selections"]["hotel"]["frozen_offer"]["total_cash"], 180.0)

        # trip.json bytes and gate.plan_digest MUST be completely untouched!
        self.assertEqual(trip_file.read_bytes(), trip_bytes)
        digest_after = plan_digest(normalize_trip(json.loads(trip_file.read_text(encoding="utf-8"))))
        self.assertEqual(digest_before, digest_after)

        # summarize_quotes keeps flight and hotel completely separate
        summary = summarize_quotes(q_after)
        self.assertEqual(summary["flight"]["mode"], "flight")
        self.assertEqual(summary["hotel"]["mode"], "hotel")
        self.assertEqual(summary["price_history_count"], 4)

    def test_link_only_never_writes_price_history_and_fli_degrades_cleanly(self) -> None:
        fl_links = build_search_links(
            "flight",
            origin="PVG",
            destination="HND",
            depart_date="2027-04-09",
            return_date="2027-04-12",
        )
        self.assertEqual(fl_links["capability"], "link_only")
        adapters_f = {x["adapter"] for x in fl_links["links"]}
        self.assertTrue({"google_flights", "skyscanner", "trip_com", "fliggy"}.issubset(adapters_f))
        self.assertTrue(all(x["capability"] == "link_only" and x["url"].startswith("https://") for x in fl_links["links"]))

        ht_links = build_search_links(
            "hotel",
            destination="Tokyo",
            checkin="2027-04-10",
            checkout="2027-04-11",
            guests=1,
        )
        self.assertEqual(ht_links["capability"], "link_only")
        adapters_h = {x["adapter"] for x in ht_links["links"]}
        self.assertTrue({"hostelworld", "booking", "agoda", "trip_com", "fliggy"}.issubset(adapters_h))
        # build_search_links must NOT create quotes.json or write price history
        self.assertFalse(quotes_path(self.trip_dir).exists())

        # Even if a link_only placeholder record is added, price_history MUST stay empty
        add_flight_offer(self.trip_dir, {
            "adapter": "google_flights",
            "capability": "link_only",
            "airline": "仅直链参考",
            "baggage_policy": "unknown",
            "fees": {"base_fare": {"amount": 1000, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        q = load_quotes(self.trip_dir)
        self.assertEqual(len(q["price_history"]), 0)

        # Missing fli package + CLI -> clean structured fallback, never crashes
        with mock.patch("quotes.importlib.util.find_spec", return_value=None), mock.patch("quotes.shutil.which", return_value=None):
            res_missing = fetch_live_fli_offers(origin="PVG", destination="HND", depart_date="2027-04-09")
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["capability"], "link_only")
        self.assertEqual(res_missing["offers"], [])
        self.assertTrue(len(res_missing["fallback_links"]) >= 1)
        self.assertTrue(bool(res_missing["error"]))

        # Offline / CLI error -> clean structured fallback, never crashes
        with mock.patch("quotes.importlib.util.find_spec", return_value=None), \
             mock.patch("quotes.shutil.which", return_value="/fake/fli"), \
             mock.patch("quotes.subprocess.run", side_effect=OSError("Network unreachable")):
            res_offline = fetch_live_fli_offers(origin="PVG", destination="HND", depart_date="2027-04-09")
        self.assertFalse(res_offline["ok"])
        self.assertEqual(res_offline["capability"], "link_only")
        self.assertIn("Network unreachable", res_offline["error"])

        # Mocked working fli CLI -> structured live_quote offers
        fake_stdout = json.dumps([
            {
                "price": 1280,
                "duration": 185,
                "stops": 0,
                "legs": [
                    {
                        "airline": "ANA",
                        "flight_number": "NH968",
                        "departure_datetime": "2027-04-09T21:00+08:00",
                        "arrival_datetime": "2027-04-10T01:05+09:00",
                    }
                ],
            }
        ])
        fake_proc = mock.MagicMock(returncode=0, stdout=fake_stdout, stderr="")
        with mock.patch("quotes.importlib.util.find_spec", return_value=None), \
             mock.patch("quotes.shutil.which", return_value="/fake/fli"), \
             mock.patch("quotes.subprocess.run", return_value=fake_proc):
            res_live = fetch_live_fli_offers(origin="PVG", destination="HND", depart_date="2027-04-09")
        self.assertTrue(res_live["ok"])
        self.assertEqual(res_live["capability"], "live_quote")
        self.assertEqual(len(res_live["offers"]), 1)
        self.assertEqual(res_live["offers"][0]["airline"], "ANA")
        self.assertEqual(res_live["offers"][0]["fees"]["base_fare"]["amount"], 1280.0)

    def test_proposal_renders_both_tables_when_quotes_present_and_unchanged_when_none(self) -> None:
        trip = normalize_trip(_minimal_trip())
        ctx = {"palette": trip.get("_palette") or {}, "art": lambda _: ""}

        # 1. quotes=None and empty quotes -> 100% identical to legacy 2-arg render_proposal
        html_legacy = render_proposal(trip, ctx)
        html_none = render_proposal(trip, ctx, quotes=None)
        html_empty = render_proposal(trip, ctx, quotes=empty_quotes())
        self.assertEqual(html_legacy, html_none)
        self.assertEqual(html_legacy, html_empty)
        self.assertNotIn("待选机票独立比价", html_legacy)
        self.assertNotIn("青旅 / 平价住宿独立比价", html_legacy)
        self.assertEqual(render_quotes_section(None), "")

        # 2. Populate both flight & hotel candidates, freeze one flight, and render proposal
        f_pick = add_flight_offer(self.trip_dir, {
            "airline": "春秋航空",
            "flight_no": "9C8515",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-09T21:00+08:00",
            "arrive_local": "2027-04-10T01:00+09:00",
            "baggage_policy": "personal_item_only",
            "baggage_detail": "仅 7kg 随身小包",
            "fees": {"base_fare": {"amount": 850, "status": "extra"}, "taxes_fees": {"amount": 320, "status": "extra"}},
            "airport_transit_note": "羽田 T3 免费过夜接首班单轨",
        })
        add_flight_offer(self.trip_dir, {
            "airline": "全日空 ANA",
            "flight_no": "NH968",
            "origin": "PVG",
            "destination": "HND",
            "depart_local": "2027-04-10T09:15+08:00",
            "arrive_local": "2027-04-10T13:00+09:00",
            "baggage_policy": "checked_included",
            "fees": {"base_fare": {"amount": 1520, "status": "extra"}, "taxes_fees": {"amount": 360, "status": "included"}},
        })
        select_offer(self.trip_dir, "flight", f_pick["observation_id"])

        add_hotel_offer(self.trip_dir, {
            "name": "Nui. HOSTEL 藏前",
            "property_type": "hostel_dorm",
            "area": "藏前",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "fees": {
                "room_rate": {"amount": 180, "status": "extra"},
                "taxes_fees": {"amount": 0, "status": "included"},
                "city_tax": {"amount": 10, "status": "extra"},
            },
            "transit_min_to_hub": 18,
            "transit_note": "浅草线直达",
            "free_cancel_until": "2027-04-08T23:59+09:00",
            "free_cancel_tz": "Asia/Tokyo",
        })
        add_hotel_offer(self.trip_dir, {
            "name": "Nine Hours 滨松町",
            "property_type": "capsule",
            "area": "滨松町",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "fees": {"room_rate": {"amount": 250, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
            "transit_min_to_hub": 5,
            "is_free_cancel": False,
        })

        q = load_quotes(self.trip_dir)
        html_with_quotes = render_proposal(trip, ctx, quotes=q)
        self.assertIn("待选机票独立比价（极限背包客 · 标明行李政策）", html_with_quotes)
        self.assertIn("青旅 / 平价住宿独立比价（按低价排序）", html_with_quotes)
        self.assertIn("仅随身小包", html_with_quotes)
        self.assertIn("含托运", html_with_quotes)
        self.assertIn("CNY 1,170", html_with_quotes)
        self.assertIn("CNY 1,520", html_with_quotes)
        self.assertIn("★ 已选冻结", html_with_quotes)
        self.assertIn("青旅床位", html_with_quotes)
        self.assertIn("胶囊", html_with_quotes)
        self.assertIn("CNY 190", html_with_quotes)
        self.assertIn("含额外城市税", html_with_quotes)
        self.assertIn("2027-04-08T23:59+09:00 (Asia/Tokyo)", html_with_quotes)
        # Cheapest hostel row must appear before pricier capsule row
        self.assertLess(html_with_quotes.index("Nui. HOSTEL 藏前"), html_with_quotes.index("Nine Hours 滨松町"))
        # Without overnight blocks, no overnight column or badges are rendered
        self.assertNotIn("过夜总成本 / 睡眠", html_with_quotes)
        self.assertNotIn("入住稳妥", html_with_quotes)

    def test_quotes_lock_kernel_mutual_exclusion_and_persistence(self) -> None:
        # Hold .quotes.lock in a real child subprocess so OS kernel lock exclusivity is proven
        holder_code = (
            "import sys\n"
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
            "from quotes import _quotes_lock\n"
            "with _quotes_lock(sys.argv[1], timeout=5.0):\n"
            "    print('LOCKED', flush=True)\n"
            "    sys.stdin.readline()\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", holder_code, str(self.trip_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            line = proc.stdout.readline().strip() if proc.stdout else ""
            if line != "LOCKED":
                err = proc.stderr.read() if proc.stderr else ""
                self.fail(f"lock holder failed to acquire: stdout={line!r} stderr={err!r}")
            lock_file = self.trip_dir / QUOTES_LOCK_NAME
            self.assertTrue(lock_file.exists())
            # Second acquirer MUST block and raise LockTimeoutError (subclass of TimeoutError)
            with self.assertRaises((LockTimeoutError, TimeoutError)):
                with _quotes_lock(self.trip_dir, timeout=0.15):
                    pass
        finally:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.write("release\n")
                    proc.stdin.flush()
                    proc.stdin.close()
            except OSError:
                pass
            proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        # Fixed lock file persists after release AND is immediately re-acquirable
        self.assertTrue((self.trip_dir / QUOTES_LOCK_NAME).exists())
        with _quotes_lock(self.trip_dir, timeout=0.5):
            pass
        self.assertTrue((self.trip_dir / QUOTES_LOCK_NAME).exists())

    def test_watch_rejects_mismatched_route_date_baggage_nights_and_missing_evidence(self) -> None:
        # 1) _parse_fli_results MUST NOT back-fill request origin/destination into response
        parsed_no_route = _parse_fli_results(
            [{"price": 800, "currency": "CNY", "duration": 180, "legs": [{"airline": "MU", "flight_number": "MU523"}]}],
            origin="PVG",
            destination="HND",
            currency="CNY",
            fetched_at="2026-11-01T00:00:00+00:00",
            max_results=5,
        )
        self.assertEqual(len(parsed_no_route), 1)
        self.assertEqual(parsed_no_route[0]["origin"], "")
        self.assertEqual(parsed_no_route[0]["destination"], "")
        self.assertEqual(parsed_no_route[0]["requested_origin"], "PVG")

        # 2) Flight watch PVG->HND on 2027-04-10 (carry-on default)
        add_watch(
            self.trip_dir,
            mode="flight",
            target_price=1000,
            currency="CNY",
            query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"},
            expires_on="2027-04-09",
        )
        bad_payloads = [
            # Wrong route (KIX->CTS) & wrong date (2026-03-01) — the exact v4.5 audit repro!
            ("route_mismatch", {
                "origin": "KIX", "destination": "CTS", "depart_local": "2026-03-01T10:00+09:00",
                "baggage_policy": "personal_item_only",
            }),
            # Right route, wrong date
            ("date_mismatch", {
                "origin": "PVG", "destination": "HND", "depart_local": "2027-04-11T10:00+08:00",
                "baggage_policy": "personal_item_only",
            }),
            # Missing route evidence (no back-fill from request!)
            ("missing_route_evidence", {
                "depart_local": "2027-04-10T10:00+08:00", "baggage_policy": "personal_item_only",
            }),
            # Checked bag bundled into carry-on watch
            ("baggage_mismatch", {
                "origin": "PVG", "destination": "HND", "depart_local": "2027-04-10T10:00+08:00",
                "baggage_policy": "checked_included", "checked_bag_needed": True,
            }),
        ]
        for expected_reason, extra in bad_payloads:
            offer = {
                "adapter": "fli",
                "capability": "live_quote",
                "currency": "CNY",
                "airline": "XX",
                "flight_no": "XX180",
                "fees": {
                    "base_fare": {"amount": 180.0, "status": "extra"},
                    "taxes_fees": {"amount": 0.0, "status": "included"},
                    "extra_bag_fee": {"amount": 0.0, "status": "included"},
                },
                **extra,
            }
            payload = {"ok": True, "capability": "live_quote", "fetched_at": "2026-11-01T00:00:00+00:00", "offers": [offer]}
            res = run_watches(self.trip_dir, fetcher=lambda _w, p=payload: p, now="2026-11-01T01:00:00+00:00", force=True)
            self.assertEqual(res["alerts"], [], f"{expected_reason} must not alert")
            self.assertEqual(res["results"][0]["status"], "rejected")
            self.assertIn(expected_reason, res["results"][0]["reject_reasons"])
        w = list_watches(self.trip_dir)[0]
        self.assertEqual(w["observations"], [])
        self.assertIsNone(w["last_price"])

        # 3) Hotel watch Tokyo 2027-04-10 -> 2027-04-12 (2 nights)
        add_watch(
            self.trip_dir,
            mode="hotel",
            target_price=500,
            currency="CNY",
            query={"adapter": "mock_hotel_live", "destination": "Tokyo", "checkin": "2027-04-10", "checkout": "2027-04-12"},
            expires_on="2027-04-09",
        )
        bad_hotels = [
            # Wrong destination (Osaka)
            ("destination_mismatch", {"destination": "Osaka", "checkin": "2027-04-10", "checkout": "2027-04-12"}),
            # Missing destination evidence
            ("missing_destination_evidence", {"checkin": "2027-04-10", "checkout": "2027-04-12"}),
            # Wrong nights (1 night instead of 2)
            ("date_mismatch", {"destination": "Tokyo", "checkin": "2027-04-10", "checkout": "2027-04-11"}),
        ]
        for expected_reason, extra in bad_hotels:
            offer = {
                "adapter": "mock_hotel_live",
                "capability": "live_quote",
                "currency": "CNY",
                "name": "Cheap Hostel",
                "property_type": "hostel_dorm",
                "fees": {"room_rate": {"amount": 150.0, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
                **extra,
            }
            payload = {"ok": True, "capability": "live_quote", "fetched_at": "2026-11-01T00:00:00+00:00", "offers": [offer]}

            def _fetch(watch, p=payload):
                if watch["mode"] == "hotel":
                    return p
                return {"ok": False, "error": "skip"}

            res = run_watches(self.trip_dir, fetcher=_fetch, now="2026-11-01T02:00:00+00:00", force=True)
            hotel_res = [r for r in res["results"] if r["watch_id"] != w["watch_id"]][0]
            self.assertEqual(hotel_res["status"], "rejected")
            self.assertIn(expected_reason, hotel_res["reject_reasons"])
        hw = [x for x in list_watches(self.trip_dir) if x["mode"] == "hotel"][0]
        self.assertEqual(hw["observations"], [])
        self.assertIsNone(hw["last_price"])

    def test_watch_replay_preserves_observed_at_source_and_late_older_never_overwrites(self) -> None:
        add_watch(
            self.trip_dir,
            mode="flight",
            target_price=1000,
            currency="CNY",
            query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"},
            expires_on="2027-04-09",
        )

        def _make_payload(price: float, observed_at: str, *, source: str = "fli_archive", replay: bool = True) -> dict:
            return {
                "ok": True,
                "capability": "live_quote",
                "replay": replay,
                "source": source,
                "observed_at": observed_at,
                "offers": [{
                    "adapter": "fli",
                    "capability": "live_quote",
                    "currency": "CNY",
                    "airline": "MU",
                    "flight_no": "MU523",
                    "origin": "PVG",
                    "destination": "HND",
                    "depart_local": "2027-04-10T17:30+08:00",
                    "baggage_policy": "personal_item_only",
                    "fees": {"base_fare": {"amount": price, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
                }],
            }

        # Replay without observed_at/fetched_at MUST be rejected
        no_ts = _make_payload(900.0, "", replay=True)
        no_ts.pop("observed_at")
        r_bad = run_watches(self.trip_dir, fetcher=lambda _w: no_ts, now="2026-11-10T12:00:00+00:00")
        self.assertEqual(r_bad["results"][0]["status"], "rejected")
        self.assertEqual(list_watches(self.trip_dir)[0]["observations"], [])

        # Newer observation at T2 = 11-05 08:00Z, price = 1100 (above target)
        p_t2 = _make_payload(1100.0, "2026-11-05T08:00:00+00:00", source="fixture_s1", replay=True)
        r_t2 = run_watches(self.trip_dir, fetcher=lambda _w: p_t2, now="2026-11-10T12:00:00+00:00")
        self.assertEqual(r_t2["results"][0]["status"], "ok")
        w1 = list_watches(self.trip_dir)[0]
        self.assertEqual(len(w1["observations"]), 1)
        # Replay MUST keep original observed_at and source (never stamped with now=11-10)
        self.assertEqual(w1["observations"][0]["observed_at"], "2026-11-05T08:00:00+00:00")
        self.assertEqual(w1["observations"][0]["source"], "fixture_s1")
        self.assertTrue(w1["observations"][0]["replay"])
        self.assertEqual(w1["last_price"], 1100.0)
        self.assertEqual(w1["last_observed_at"], "2026-11-05T08:00:00+00:00")

        # Replaying the exact same evidence again is idempotent (no duplicate observation)
        r_dup = run_watches(self.trip_dir, fetcher=lambda _w: p_t2, now="2026-11-10T13:00:00+00:00")
        self.assertTrue(r_dup["results"][0]["deduped"])
        self.assertEqual(len(list_watches(self.trip_dir)[0]["observations"]), 1)

        # Late-arriving OLDER observation at T1 = 11-03 08:00Z with cheaper price 850 MUST NOT overwrite T2 or fire alert!
        p_t1 = _make_payload(850.0, "2026-11-03T08:00:00+00:00", source="fixture_old", replay=True)
        r_t1 = run_watches(self.trip_dir, fetcher=lambda _w: p_t1, now="2026-11-10T14:00:00+00:00")
        self.assertEqual(r_t1["alerts"], [])
        self.assertTrue(r_t1["results"][0]["late_arrival"])
        w2 = list_watches(self.trip_dir)[0]
        self.assertEqual(w2["last_price"], 1100.0)
        self.assertEqual(w2["last_observed_at"], "2026-11-05T08:00:00+00:00")
        # Chronological order preserved: oldest first, newest last
        self.assertEqual([o["observed_at"] for o in w2["observations"]], [
            "2026-11-03T08:00:00+00:00",
            "2026-11-05T08:00:00+00:00",
        ])
        self.assertTrue(w2["observations"][0]["late_arrival"])

    def test_watch_dry_run_and_schedule_hint_apply(self) -> None:
        # dry_run on add_watch returns would-be record without writing quotes.json or lock
        preview = add_watch(
            self.trip_dir,
            mode="flight",
            target_price=1000,
            currency="CNY",
            query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"},
            expires_on="2027-04-09",
            dry_run=True,
        )
        self.assertTrue(preview["watch_id"].startswith("wch_"))
        self.assertFalse(quotes_path(self.trip_dir).exists())

        # Actually add it, then run_watches(dry_run=True) must NOT call fetcher
        add_watch(
            self.trip_dir,
            mode="flight",
            target_price=1000,
            currency="CNY",
            query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"},
            expires_on="2027-04-09",
        )
        called = {"n": 0}

        def _boom(_w):
            called["n"] += 1
            raise AssertionError("fetcher must not be called during dry_run")

        dr = run_watches(self.trip_dir, fetcher=_boom, now="2026-11-01T00:00:00+00:00", dry_run=True)
        self.assertEqual(called["n"], 0)
        self.assertTrue(dr["dry_run"])
        self.assertEqual(dr["evaluated"], 0)
        self.assertEqual(dr["results"][0]["status"], "due")

        # schedule hint must include --apply
        hint = watch_schedule_hint(self.trip_dir / "trip.json")
        self.assertIn("--run --apply", hint["command"])

    def test_hotel_overnight_real_cost_matrix(self) -> None:
        # 1) Two-night stay with ONE 580 to_stay transit fee (even if per_night=True is passed, counted ONCE!)
        h_two_night = add_hotel_offer(self.trip_dir, {
            "name": "藏前青旅两晚",
            "property_type": "hostel_dorm",
            "area": "藏前",
            "checkin": "2027-04-10",
            "checkout": "2027-04-12",
            "currency": "JPY",
            "fees": {
                "room_rate": {"amount": 4000, "status": "extra", "per_night": True},  # 8000 for 2 nights
                "taxes_fees": {"amount": 0, "status": "included"},
            },
            "transit_min_to_hub": 25,
            "overnight": {
                "to_stay": {"status": "extra", "amount": 580, "per_night": True},  # MUST NOT multiply by 2!
                "from_stay": {"status": "confirmed_zero", "amount": 0},
                "arrive_at": "2027-04-10T23:30:00+09:00",
                "latest_checkin_at": "2027-04-11T00:00:00+09:00",
                "sleep_from": "2027-04-11T00:10:00+09:00",
                "wake_by": "2027-04-11T05:40:00+09:00",
            },
        })
        self.assertEqual(h_two_night["nights"], 2)
        self.assertEqual(h_two_night["total_cash"], 8000.0)  # lodging total preserved
        self.assertEqual(h_two_night["overnight_total_cash"], 8580.0)  # 8000 + 580 ONCE (NOT 9160!)
        self.assertEqual(h_two_night["sleep_min"], 330)  # 00:10 -> 05:40 = 5h30m
        self.assertEqual(h_two_night["checkin_risk"], "ok")  # 30m margin

        # 2) Past-cutoff check-in (cheaper cash, but arrive_at > latest_checkin_at => impossible, NEVER cheapest!)
        h_late_cutoff = add_hotel_offer(self.trip_dir, {
            "name": "早关门超便宜胶囊",
            "property_type": "capsule",
            "area": "大井町",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "currency": "JPY",
            "fees": {"room_rate": {"amount": 2000, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
            "transit_min_to_hub": 10,
            "is_free_cancel": True,
            "overnight": {
                "to_stay": {"status": "confirmed_zero", "amount": 0},
                "from_stay": {"status": "confirmed_zero", "amount": 0},
                "arrive_at": "2027-04-11T00:15:00+09:00",
                "latest_checkin_at": "2027-04-11T00:00:00+09:00",
                "sleep_from": "2027-04-11T00:30:00+09:00",
                "wake_by": "2027-04-11T06:00:00+09:00",
            },
        })
        self.assertEqual(h_late_cutoff["checkin_risk"], "impossible")
        self.assertEqual(h_late_cutoff["overnight_total_cash"], 2000.0)

        # 3) Unknown transit fee (cheaper lodging, but to_stay unknown => NO cheapest badge!)
        h_unknown_transit = add_hotel_offer(self.trip_dir, {
            "name": "深夜打车费未知青旅",
            "property_type": "hostel_dorm",
            "area": "蒲田",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "currency": "JPY",
            "fees": {"room_rate": {"amount": 2500, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
            "transit_min_to_hub": 15,
            "overnight": {
                "to_stay": {"status": "unknown", "amount": None},
                "from_stay": {"status": "confirmed_zero", "amount": 0},
                "arrive_at": "2027-04-10T23:50:00+09:00",
                "latest_checkin_at": "2027-04-11T00:00:00+09:00",
                "sleep_from": "2027-04-11T00:00:00+09:00",
                "wake_by": "2027-04-11T05:30:00+09:00",
            },
        })
        self.assertIsNone(h_unknown_transit["overnight_total_cash"])
        self.assertTrue(h_unknown_transit["overnight_has_unknown"])
        self.assertEqual(h_unknown_transit["checkin_risk"], "tight")  # 10m < 30m

        ranked1 = rank_hotel_offers(load_quotes(self.trip_dir))
        self.assertTrue(ranked1["overnight_mode"])
        picks1 = {p["pick_key"]: p["observation_id"] for p in ranked1["picks"]}
        # Only h_two_night is eligible for cheapest (h_late_cutoff is impossible, h_unknown_transit has unknown transit!)
        self.assertEqual(picks1.get("cheapest"), h_two_night["observation_id"])
        self.assertNotIn(h_late_cutoff["observation_id"], set(picks1.values()))

        # 4) Airport free sleep (confirmed_zero for both transit legs) becomes cheapest at 0 JPY
        h_airport = add_hotel_offer(self.trip_dir, {
            "name": "机场航站楼公共区过夜",
            "property_type": "airport_sleep",
            "area": "羽田 T3",
            "nights": 1,
            "currency": "JPY",
            "transit_min_to_hub": 30,
            "overnight": {
                "to_stay": {"status": "confirmed_zero", "amount": 0},
                "from_stay": {"status": "confirmed_zero", "amount": 0},
                "arrive_at": "2027-04-11T01:10:00+09:00",
                "latest_checkin_at": "2027-04-11T05:00:00+09:00",
                "sleep_from": "2027-04-11T01:30:00+09:00",
                "wake_by": "2027-04-11T05:00:00+09:00",
            },
        })
        self.assertEqual(h_airport["total_cash"], 0.0)
        self.assertEqual(h_airport["overnight_total_cash"], 0.0)
        self.assertEqual(h_airport["sleep_min"], 210)  # 3h30m
        self.assertEqual(h_airport["checkin_risk"], "ok")

        # Flights stay 100% separate (no bundling with hotel overnight cost)
        add_flight_offer(self.trip_dir, {
            "airline": "春秋", "flight_no": "9C8515", "origin": "PVG", "destination": "HND",
            "currency": "JPY", "baggage_policy": "personal_item_only",
            "fees": {"base_fare": {"amount": 20000, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        q = load_quotes(self.trip_dir)
        summary = summarize_quotes(q)
        self.assertEqual(summary["flight"]["ranked"][0]["total_cash"], 20000.0)
        picks2 = {p["pick_key"]: p["observation_id"] for p in summary["hotel"]["picks"]}
        self.assertEqual(picks2["cheapest"], h_airport["observation_id"])

        # Proposal V1 table shows overnight total, sleep hours, and check-in risk when present
        html = render_quotes_section(q)
        self.assertIn("过夜总成本 / 睡眠", html)
        self.assertIn("JPY 8,580", html)
        self.assertIn("可睡 5h 30m", html)
        self.assertIn("无法入住", html)
        self.assertIn("入住偏紧", html)
        self.assertIn("入住稳妥", html)
        self.assertIn("过入住截止", html)

        # Standalone compute_overnight returns {} when overnight absent
        self.assertEqual(compute_overnight({"total_cash": 100.0}), {})

    def test_r2_watch_hotel_overnight_eligibility_and_corrupt_store(self) -> None:
        from io_primitives import CorruptStateError

        # P1-06 Astra repro: bed 150 + transit 200 + past latest_checkin (impossible) MUST NOT alert on target 200!
        add_watch(
            self.trip_dir,
            mode="hotel",
            target_price=200.0,
            currency="CNY",
            query={
                "adapter": "hotel_live_demo",
                "destination": "东京",
                "checkin": "2027-04-10",
                "checkout": "2027-04-11",
                "nights": 1,
            },
            expires_on="2027-04-09",
        )
        impossible_offer = {
            "capability": "live_quote",
            "name": "过截止廉价床位",
            "property_type": "hostel_dorm",
            "destination": "东京",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "nights": 1,
            "currency": "CNY",
            "fees": {"room_rate": {"amount": 150.0, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
            "overnight": {
                "to_stay": {"status": "extra", "amount": 200.0},
                "from_stay": {"status": "confirmed_zero", "amount": 0.0},
                "arrive_at": "2027-04-11T00:30:00+09:00",
                "latest_checkin_at": "2027-04-11T00:00:00+09:00",
            },
        }
        r_imp = run_watches(
            self.trip_dir,
            fetcher=lambda _w: {"ok": True, "observed_at": "2026-11-10T01:00:00+00:00", "offers": [impossible_offer]},
            now="2026-11-10T01:00:00+00:00",
        )
        self.assertEqual(r_imp["alerts"], [])
        self.assertEqual(r_imp["results"][0]["status"], "rejected")
        self.assertEqual(r_imp["results"][0]["reject_reasons"].get("checkin_impossible"), 1)

        # Feasible offer with bed 150 + transit 200 -> effective price 350 > target 200 => NO alert, last_price == 350!
        feasible_offer = dict(impossible_offer)
        feasible_offer["name"] = "可达床位但交通贵"
        feasible_offer["overnight"] = {
            "to_stay": {"status": "extra", "amount": 200.0},
            "from_stay": {"status": "confirmed_zero", "amount": 0.0},
            "arrive_at": "2027-04-10T23:00:00+09:00",
            "latest_checkin_at": "2027-04-11T00:00:00+09:00",
        }
        r_ok = run_watches(
            self.trip_dir,
            fetcher=lambda _w: {"ok": True, "observed_at": "2026-11-10T02:00:00+00:00", "offers": [feasible_offer]},
            now="2026-11-10T02:00:00+00:00",
        )
        self.assertEqual(r_ok["alerts"], [])
        self.assertEqual(list_watches(self.trip_dir)[0]["last_price"], 350.0)

        # P1-07: corrupt sub-table (hotels is dict instead of list) raises CorruptStateError instead of normalizing to []
        qp = quotes_path(self.trip_dir)
        bad_raw = json.dumps({"schema_version": 1, "flights": [], "hotels": {"bad": 1}}).encode("utf-8")
        qp.write_bytes(bad_raw)
        with self.assertRaises(CorruptStateError):
            load_quotes(self.trip_dir)
        self.assertEqual(qp.read_bytes(), bad_raw)

        # Duplicate observation_id raises CorruptStateError
        dup_raw = json.dumps({
            "schema_version": 1,
            "flights": [{"observation_id": "dup1"}, {"observation_id": "dup1"}],
            "hotels": [],
        }).encode("utf-8")
        qp.write_bytes(dup_raw)
        with self.assertRaises(CorruptStateError):
            load_quotes(self.trip_dir)
        self.assertEqual(qp.read_bytes(), dup_raw)

    def test_r3_strict_subtable_null_missing_observation_id_and_consistent_watch_basis(self) -> None:
        from io_primitives import CorruptStateError

        # 1) P1 strict sub-table validation: hotels:null, flights:null, hotels:[{}], missing observation_id -> CorruptStateError
        qp = quotes_path(self.trip_dir)
        for bad_payload in (
            {"schema_version": 1, "flights": [], "hotels": None},
            {"schema_version": 1, "flights": None, "hotels": []},
            {"schema_version": 1, "flights": [], "hotels": [{}]},
            {"schema_version": 1, "flights": [{"airline": "NH"}], "hotels": []},
        ):
            raw_bytes = json.dumps(bad_payload).encode("utf-8")
            qp.write_bytes(raw_bytes)
            with self.assertRaises(CorruptStateError, msg=f"Should reject {bad_payload}"):
                load_quotes(self.trip_dir)
            self.assertEqual(qp.read_bytes(), raw_bytes)
        qp.unlink()

        # 2) P1 consistent watch pricing basis across rounds:
        # Round 1: bed 150 + overnight transit 200 = 350 -> establishes overnight_total basis!
        # Round 2: missing overnight (raw bed 150) -> MUST be rejected, ZERO alerts, last_price stays 350!
        add_watch(
            self.trip_dir,
            mode="hotel",
            target_price=200.0,
            drop_pct=20.0,
            currency="CNY",
            query={
                "adapter": "hotel_live_demo",
                "destination": "东京",
                "checkin": "2027-04-10",
                "checkout": "2027-04-11",
                "nights": 1,
            },
            expires_on="2027-04-09",
        )
        round1_offer = {
            "capability": "live_quote",
            "name": "过夜全口径青旅",
            "property_type": "hostel_dorm",
            "destination": "东京",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "nights": 1,
            "currency": "CNY",
            "fees": {"room_rate": {"amount": 150.0, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
            "overnight": {
                "to_stay": {"status": "extra", "amount": 200.0},
                "from_stay": {"status": "confirmed_zero", "amount": 0.0},
                "arrive_at": "2027-04-10T23:00:00+09:00",
                "latest_checkin_at": "2027-04-11T00:00:00+09:00",
            },
        }
        r1 = run_watches(
            self.trip_dir,
            fetcher=lambda _w: {"ok": True, "observed_at": "2026-11-10T01:00:00+00:00", "offers": [round1_offer]},
            now="2026-11-10T01:00:00+00:00",
        )
        self.assertEqual(r1["alerts"], [])
        self.assertEqual(list_watches(self.trip_dir)[0]["last_price"], 350.0)

        round2_missing_overnight = {
            "capability": "live_quote",
            "name": "缺过夜交通口径青旅",
            "property_type": "hostel_dorm",
            "destination": "东京",
            "checkin": "2027-04-10",
            "checkout": "2027-04-11",
            "nights": 1,
            "currency": "CNY",
            "fees": {"room_rate": {"amount": 150.0, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
        }
        r2 = run_watches(
            self.trip_dir,
            fetcher=lambda _w: {"ok": True, "observed_at": "2026-11-10T03:00:00+00:00", "offers": [round2_missing_overnight]},
            now="2026-11-10T03:00:00+00:00",
            force=True,
        )
        self.assertEqual(r2["alerts"], [], "Missing overnight must NEVER trigger false alert at raw bed price 150")
        self.assertEqual(r2["results"][0]["status"], "rejected")
        w_after = list_watches(self.trip_dir)[0]
        self.assertEqual(w_after["last_price"], 350.0)
        self.assertEqual(w_after["best_price"], 350.0)
        self.assertEqual(len(w_after["observations"]), 1)


if __name__ == "__main__":
    unittest.main()
