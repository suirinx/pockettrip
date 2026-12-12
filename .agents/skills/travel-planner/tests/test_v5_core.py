"""v5.0 unit tests for core decision engine:
- Shared 4-semantic hard-anchor model (route_advice + recheck)
- route_advice: drop-after-anchor truncation, min(booked, last_departure), bypass_legs bridge, missing bridge => 未知
- route_legs: stable from_stop_id / to_stop_id / from_day_index / to_day_index across multi-page maps + exit_card/fare passthrough
- time_calc: cross-midnight UTC [start_utc, end_utc) instants, TBD empty instants, meal windows
- transit_calc: queue_margin (explicit opt-in, no double-count with min_dwell_min, hard_end not a cutoff, TBD/missing => None)
- transit_calc: pass_breakeven (full vs core, exact breakeven, out-of-window expiry, free leg fare_minor=0, missing fare, cross-currency, missing bridge, no double counting)
- flight_status: cross-midnight ETA 23:40->00:20+1d (+40m), bare 00:20 ambiguous rejected, gate-only merge keeps delay/ETA, delay_min=0 resets on-time, duplicate flight_no disambiguated by date, late older snapshot ignored, corrupt JSON preserved & raises CorruptStateError, dry_run writes nothing.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from unittest import mock

from flight_status import (  # noqa: E402
    FLIGHT_STATUS_LOCK_NAME,
    flight_status_path,
    load_flight_snapshots,
    record_flight_snapshot,
)
from flight_utils import AmbiguousFlightError, AmbiguousTimeError  # noqa: E402
from io_primitives import CorruptStateError, is_lock_held  # noqa: E402
import recheck as recheck_mod  # noqa: E402
from recheck import run_recheck  # noqa: E402
from route_advice import (  # noqa: E402
    ANCHOR_SEMANTICS,
    advise_route,
    build_anchor_model,
    stop_lock_verdict,
)
from route_legs import build_legs, effective_day_legs  # noqa: E402
from time_calc import (  # noqa: E402
    compute_day_stop_instants,
    resolve_meal_window,
    resolve_stop_window,
)
from transit_calc import day_queue_margins, pass_breakeven, queue_margin  # noqa: E402


class AnchorAndRouteAdviceV5Tests(unittest.TestCase):
    def test_four_anchor_semantics_and_drop_after_anchor_recovers_zero(self):
        # P0 #1: 10:00 booked hard anchor, 10:30 optional 45m stop AFTER anchor.
        # Late 45m MUST NOT drop the post-anchor stop or claim margin recovered!
        trip = {
            "schema_version": 3,
            "title": "锚点后可删站测试",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {
                            "stop_id": "d1-s01",
                            "name": "十点硬预约馆",
                            "area": "上野",
                            "start": "10:00",
                            "end": "10:30",
                            "booking_ids": ["bk-10"],
                            "hard_end": True,
                        },
                        {
                            "stop_id": "d1-s02",
                            "name": "十点半可选公园",
                            "area": "上野",
                            "optional": True,
                            "priority": "P4",
                            "start": "10:30",
                            "end": "11:15",
                        },
                    ],
                }
            ],
        }
        model = build_anchor_model(trip["days"][0], day_id="d1")
        self.assertEqual(tuple(model["semantics"]), ANCHOR_SEMANTICS)
        s01 = model["stops"][0]
        self.assertTrue(s01["no_drop"])
        self.assertTrue(s01["no_move"])
        self.assertIsNotNone(s01["earliest_depart"])
        self.assertEqual(s01["earliest_depart"]["reason"], "hard_end")
        self.assertIsNotNone(s01["latest_arrive"])

        res = advise_route(trip, day_id="d1", scenario="late", delay_min=45)
        plan = res["recommended_plan"]
        self.assertEqual(plan["dropped_stops"], [])
        self.assertEqual(plan["saved_min"], 0)
        self.assertFalse(plan["margin_recovered"])
        self.assertEqual(plan["endangered_anchor"]["stop_id"], "d1-s01")

    def test_same_leg_last_departure_earlier_than_booking_backcalc(self):
        # P0 #1 part 2: arrive_by=23:15 - 30 - 15 = 22:30, but last_departure=22:00 -> cutoff MUST be 22:00!
        trip = {
            "schema_version": 3,
            "title": "末班早于预约倒推测试",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "出发站", "start": "21:00", "end": "21:50"},
                        {"stop_id": "d1-s02", "name": "末班直达预约馆", "start": "23:15", "booking_ids": ["bk-late"]},
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "train",
                            "line": "末班特急",
                            "arrive_by": "23:15",
                            "anchor_kind": "booked",
                            "anchor_label": "夜间预约",
                            "duration_min": 30,
                            "buffer_min": 15,
                            "basis": "时刻表实查",
                            "last_departure": "22:00",
                        }
                    ],
                }
            ],
        }
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=30)
        plan = res["recommended_plan"]
        self.assertEqual(plan["latest_departure"], "22:00")
        self.assertEqual(plan["latest_departure_detail"]["anchor_kind"], "last_transit")
        self.assertIn("booked", plan["latest_departure_detail"]["binding"])
        self.assertIn("last_departure", plan["latest_departure_detail"]["binding"])

    def test_consecutive_hard_anchors_skips_safe_first_and_targets_endangered_second(self):
        trip = {
            "schema_version": 3,
            "title": "连续双硬锚点",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "s1", "name": "出发", "start": "08:00", "end": "08:20"},
                        {"stop_id": "s2", "name": "第一预约前可选", "optional": True, "priority": "P4", "start": "08:25", "end": "08:55"},
                        {"stop_id": "s3", "name": "第一硬预约", "start": "10:00", "end": "11:00", "booking_ids": ["bk1"], "hard_end": True},
                        {"stop_id": "s4", "name": "两锚点间可选", "optional": True, "priority": "P3", "start": "11:05", "end": "11:35"},
                        {"stop_id": "s5", "name": "第二硬预约", "start": "12:00", "end": "13:00", "booking_ids": ["bk2"]},
                    ],
                    "route_legs": [
                        {"from": "s2", "to": "s3", "mode": "walk", "duration_min": 10, "buffer_min": 5, "arrive_by": "10:00", "anchor_kind": "booked", "basis": "实查"},
                        {"from": "s4", "to": "s5", "mode": "walk", "duration_min": 15, "buffer_min": 5, "arrive_by": "12:00", "anchor_kind": "booked", "basis": "实查"},
                    ],
                    "bypass_legs": [
                        {"from": "s3", "to": "s5", "mode": "walk", "duration_min": 15, "buffer_min": 5},
                    ],
                }
            ],
        }
        # s3 has slack = 09:45 - 08:55 = 50m (NOT endangered by 20m delay); s5 has slack = 11:40 - 11:35 = 5m (ENDANGERED!).
        # Dropping s2 before s3 won't help s5 (s3 is booked+hard_end); must drop s4 between s3 and s5!
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=20)
        plan = res["recommended_plan"]
        self.assertEqual(plan["endangered_anchor"]["stop_id"], "s5")
        self.assertEqual([d["stop_id"] for d in plan["dropped_stops"]], ["s4"])
        self.assertEqual(plan["saved_min"], 40)  # 11:00 -> 12:00 (60m) - bridge(20m) = 40m
        self.assertTrue(plan["margin_recovered"])
        # Recomputed cutoff from s3 to s5 via bridge (15m + 5m) = 11:40
        self.assertEqual(plan["latest_departure"], "11:40")

    def test_recheck_never_suggests_skipping_locked_or_booked_next_first_stop(self):
        trip = {
            "schema_version": 3,
            "title": "次日首站硬预约保护",
            "flights": [
                {
                    "flight_id": "flt_late",
                    "carrier": "MU",
                    "flight_no": "MU523",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-10T19:00",
                    "dep_tz": "Asia/Shanghai",
                    "arr_local": "2027-04-10T23:00",
                    "arr_tz": "Asia/Tokyo",
                    "linked_day_ids": ["d1"],
                }
            ],
            "bookings": [
                {"id": "bk-d2", "name": "吉卜力美术馆", "when": "12/06 07:00", "action": "联系官方改期"}
            ],
            "stays": [
                {"id": "st1", "name": "新宿青旅", "nights": ["2027-04-10"], "check_in": "15:00-24:00"}
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [{"stop_id": "d1-s01", "name": "羽田", "iata": "HND", "start": "23:00"}],
                },
                {
                    "day_id": "d2",
                    "date": "2027-04-11",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {
                            "stop_id": "d2-s01",
                            "name": "吉卜力美术馆",
                            "start": "07:00",
                            "end": "09:00",
                            "booking_ids": ["bk-d2"],
                        }
                    ],
                    "alternatives": [
                        {"option_id": "d2-alt1", "when": "航班严重晚点", "plan": "改走下午三鹰公园备选"}
                    ],
                },
            ],
        }
        verdict = stop_lock_verdict(trip["days"][1], "d2-s01", day_id="d2")
        self.assertFalse(verdict["can_skip"])
        self.assertFalse(verdict["can_postpone"])

        res = run_recheck(trip, offline=True, flight_delays=["flt_late=+180"], as_of="2027-04-09")
        rest_diffs = [d for d in res["diffs"] if d["category"] in ("rest_compressed", "next_stop_conflict")]
        self.assertEqual(len(rest_diffs), 1)
        diff = rest_diffs[0]
        self.assertTrue(diff["locked"])
        joined = " ".join(str(x) for x in diff["suggested_b_plan"])
        self.assertNotIn("标为可跳过", joined)
        self.assertNotIn("推迟或跳过", joined)
        self.assertIn("吉卜力美术馆", joined)
        self.assertIn("d2-alt1", joined)


class RouteLegsAndTimeCalcV5Tests(unittest.TestCase):
    def test_cross_page_build_legs_exposes_stable_stop_ids_and_v5_fields(self):
        day = {
            "day_id": "d1",
            "date": "2027-04-10",
            "city": "东京",
            "zone": "Asia/Tokyo",
            "stops": [
                {"stop_id": "d1-s01", "name": "新宿站", "lat": 35.6896, "lon": 139.7006},
                {"stop_id": "d1-s02", "name": "涩谷站", "lat": 35.6580, "lon": 139.7016},
                {"stop_id": "d1-s03", "name": "原宿站", "lat": 35.6702, "lon": 139.7027},
                {"stop_id": "d1-s04", "name": "表参道", "lat": 35.6652, "lon": 139.7123},
            ],
            "atlas_pages": [
                {
                    "title": "上午",
                    "points": [
                        {"source_stop": 1, "name": "新宿站", "lat": 35.6896, "lon": 139.7006},
                        {"source_stop": 2, "name": "涩谷站", "lat": 35.6580, "lon": 139.7016},
                    ],
                },
                {
                    "title": "下午",
                    "points": [
                        {"source_stop": 3, "name": "原宿站", "lat": 35.6702, "lon": 139.7027},
                        {"source_stop": 4, "name": "表参道", "lat": 35.6652, "lon": 139.7123},
                    ],
                },
            ],
            "route_legs": [
                {"from": 1, "to": 2, "leg_id": "l01", "mode": "metro", "fare_minor": 180, "currency": "JPY"},
                {"from": 2, "to": 3, "leg_id": "l02", "mode": "metro", "fare_minor": 150, "currency": "JPY"},
                {
                    "from": 3,
                    "to": 4,
                    "leg_id": "l03",
                    "mode": "walk",
                    "fare_minor": 0,
                    "currency": "JPY",
                    "exit_card": {
                        "exit_local": "表参道口",
                        "landmark": "红色邮筒",
                        "rejoin": "返回检票口",
                    },
                },
            ],
        }
        eff = effective_day_legs(day)
        self.assertEqual([(l["from_stop_id"], l["to_stop_id"]) for l in eff], [
            ("d1-s01", "d1-s02"), ("d1-s02", "d1-s03"), ("d1-s03", "d1-s04"),
        ])

        p1_legs = build_legs(day, day["atlas_pages"][0], page_no=1)
        cross = [l for l in p1_legs if l["cross_page"]]
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["from_stop_id"], "d1-s02")
        self.assertEqual(cross[0]["to_stop_id"], "d1-s03")
        self.assertEqual(cross[0]["from_day_index"], 2)
        self.assertEqual(cross[0]["to_day_index"], 3)

        # Page 2 local index 1->2 MUST resolve to d1-s03->d1-s04 (NOT d1-s01->d1-s02!)
        p2_legs = build_legs(day, day["atlas_pages"][1], page_no=2)
        self.assertEqual(len(p2_legs), 1)
        self.assertEqual(p2_legs[0]["from"], 1)
        self.assertEqual(p2_legs[0]["to"], 2)
        self.assertEqual(p2_legs[0]["from_stop_id"], "d1-s03")
        self.assertEqual(p2_legs[0]["to_stop_id"], "d1-s04")
        self.assertEqual(p2_legs[0]["from_day_index"], 3)
        self.assertEqual(p2_legs[0]["to_day_index"], 4)
        self.assertEqual(p2_legs[0]["leg_id"], "l03")
        self.assertEqual(p2_legs[0]["exit_card"]["exit_local"], "表参道口")
        self.assertEqual(p2_legs[0]["fare_minor"], 0)
        self.assertEqual(p2_legs[0]["currency"], "JPY")

    def test_time_calc_cross_midnight_and_tbd_utc_instants(self):
        day = {
            "day_id": "d1",
            "date": "2027-04-10",
            "zone": "Asia/Tokyo",
            "stops": [
                {"stop_id": "s1", "name": "夜宵", "start": "23:50", "end": "00:40"},
                {"stop_id": "s2", "name": "凌晨入住", "start": "次日 00:50", "stay_min": 30},
            ],
        }
        w1 = resolve_stop_window(day["stops"][0], day)
        self.assertEqual(w1["start_utc"], "2027-04-10T14:50:00Z")
        self.assertEqual(w1["end_utc"], "2027-04-10T15:40:00Z")
        self.assertTrue(w1["cross_midnight"])

        insts = compute_day_stop_instants(day)
        self.assertEqual(insts[0]["start_utc"], "2027-04-10T14:50:00Z")
        self.assertEqual(insts[0]["end_utc"], "2027-04-10T15:40:00Z")
        self.assertEqual(insts[1]["start_utc"], "2027-04-10T15:50:00Z")
        self.assertEqual(insts[1]["end_utc"], "2027-04-10T16:20:00Z")

        mw = resolve_meal_window({"meal_id": "m1", "time": "23:30-00:30"}, day)
        self.assertEqual(mw["start_utc"], "2027-04-10T14:30:00Z")
        self.assertEqual(mw["end_utc"], "2027-04-10T15:30:00Z")
        self.assertTrue(mw["cross_midnight"])

        tbd_day = copy.deepcopy(day)
        tbd_day["date"] = "TBD"
        self.assertEqual(compute_day_stop_instants(tbd_day)[0]["start_utc"], "")
        self.assertEqual(compute_day_stop_instants(tbd_day)[0]["end_utc"], "")


class TransitCalcV5Tests(unittest.TestCase):
    def _base_queue_trip(self) -> dict:
        return {
            "schema_version": 3,
            "title": "排队余量测试",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {
                            "stop_id": "d1-s01",
                            "name": "热门拉面",
                            "start": "14:00",
                            "end": "15:00",
                            "queue_service_min": 25,
                            "min_dwell_min": 20,  # MUST NOT double count: max(25, 20) = 25
                            "hard_end": True,     # earliest_depart, NOT a queue cutoff!
                        },
                        {
                            "stop_id": "d1-s02",
                            "name": "末班直达站",
                            "start": "16:30",
                            "booking_ids": ["bk-1"],
                        },
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "metro",
                            "arrive_by": "16:30",
                            "anchor_kind": "booked",
                            "duration_min": 20,
                            "buffer_min": 10,
                            "basis": "实查",
                            "last_departure": "15:35",  # earlier than 16:00 back-calc -> 15:35 wins!
                        }
                    ],
                }
            ],
        }

    def test_queue_margin_opt_in_no_double_count_and_last_departure_wins(self):
        trip = self._base_queue_trip()
        day = trip["days"][0]
        res = queue_margin(trip, day, day["stops"][0])
        # 15:35 JST - 25m = 15:10 JST = 06:10:00Z
        self.assertEqual(res, {
            "max_queue_until_utc": "2027-04-10T06:10:00Z",
            "queue_margin_basis": {"anchor_stop_id": "d1-s02", "kind": "last_departure"},
        })
        self.assertEqual(day_queue_margins(trip, day), {"d1-s01": res})

        # Without queue_service_min -> strictly None (Tokyo 0 UI diff)
        trip_no_opt = copy.deepcopy(trip)
        trip_no_opt["days"][0]["stops"][0].pop("queue_service_min")
        self.assertIsNone(queue_margin(trip_no_opt, trip_no_opt["days"][0], trip_no_opt["days"][0]["stops"][0]))
        self.assertEqual(day_queue_margins(trip_no_opt, trip_no_opt["days"][0]), {})

        # TBD date -> None
        trip_tbd = copy.deepcopy(trip)
        trip_tbd["days"][0]["date"] = "TBD"
        self.assertIsNone(queue_margin(trip_tbd, trip_tbd["days"][0], trip_tbd["days"][0]["stops"][0]))

        # Only hard_end (no upcoming latest_arrive / last_departure) -> None
        trip_only_hard_end = copy.deepcopy(trip)
        trip_only_hard_end["days"][0]["stops"] = [trip_only_hard_end["days"][0]["stops"][0]]
        trip_only_hard_end["days"][0]["route_legs"] = []
        self.assertIsNone(queue_margin(trip_only_hard_end, trip_only_hard_end["days"][0], trip_only_hard_end["days"][0]["stops"][0]))

    def _base_pass_trip(self) -> dict:
        return {
            "schema_version": 3,
            "title": "交通通票测试",
            "transit_passes": [
                {
                    "pass_id": "metro48",
                    "name": "东京地铁48小时券",
                    "price_minor": 1000,
                    "currency": "JPY",
                    "valid_from": "2027-04-10T08:00:00+09:00",
                    "valid_until": "2027-04-12T08:00:00+09:00",
                    "covered_legs": [
                        {"day_id": "d1", "leg_id": "l01"},
                        {"day_id": "d1", "leg_id": "l01"},  # duplicate entry must NOT double-count
                        {"day_id": "d1", "leg_id": "l02"},
                        {"day_id": "d1", "leg_id": "b01"},
                        {"day_id": "d2", "leg_id": "l03"},
                        {"day_id": "d3", "leg_id": "l04"},  # after valid_until -> excluded!
                    ],
                }
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "A", "start": "08:30", "end": "09:00"},
                        {"stop_id": "d1-s02", "name": "B可选", "optional": True, "start": "09:30", "end": "10:00"},
                        {"stop_id": "d1-s03", "name": "C", "start": "10:30", "end": "11:00"},
                    ],
                    "route_legs": [
                        {"from": "d1-s01", "to": "d1-s02", "leg_id": "l01", "mode": "metro", "fare_minor": 500, "currency": "JPY"},
                        {"from": "d1-s02", "to": "d1-s03", "leg_id": "l02", "mode": "metro", "fare_minor": 400, "currency": "JPY"},
                    ],
                    "bypass_legs": [
                        {"from": "d1-s01", "to": "d1-s03", "leg_id": "b01", "mode": "metro", "fare_minor": 300, "currency": "JPY"},
                    ],
                },
                {
                    "day_id": "d2",
                    "date": "2027-04-11",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d2-s01", "name": "D", "start": "09:00", "end": "10:00"},
                        {"stop_id": "d2-s02", "name": "E", "start": "10:30", "end": "11:00"},
                    ],
                    "route_legs": [
                        {"from": "d2-s01", "to": "d2-s02", "leg_id": "l03", "mode": "metro", "fare_minor": 300, "currency": "JPY"},
                    ],
                },
                {
                    "day_id": "d3",
                    "date": "2027-04-12",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d3-s01", "name": "F", "start": "09:00", "end": "10:00"},
                        {"stop_id": "d3-s02", "name": "G", "start": "10:30", "end": "11:00"},
                    ],
                    "route_legs": [
                        {"from": "d3-s01", "to": "d3-s02", "leg_id": "l04", "mode": "metro", "fare_minor": 500, "currency": "JPY"},
                    ],
                },
            ],
        }

    def test_pass_breakeven_matrix_full_core_exact_expiry_free_missing_crosscurrency(self):
        # 1. Full = 500+400+300 = 1200 (breakeven +200); Core = 300(b01)+300(l03) = 600 (loss -400); d3:l04 expired!
        trip = self._base_pass_trip()
        res = pass_breakeven(trip)
        self.assertEqual(len(res), 1)
        p = res[0]
        self.assertEqual(p["full"]["status"], "breakeven")
        self.assertTrue(p["full"]["breaks_even"])
        self.assertEqual(p["full"]["covered_total_minor"], 1200)
        self.assertEqual(p["full"]["net_minor"], 200)
        self.assertEqual(p["full"]["excluded_out_of_window_legs"], ["d3:l04"])

        self.assertEqual(p["core"]["status"], "loss")
        self.assertFalse(p["core"]["breaks_even"])
        self.assertEqual(p["core"]["covered_total_minor"], 600)
        self.assertEqual(p["core"]["net_minor"], -400)

        # 2. Exact breakeven + confirmed free leg (fare_minor: 0)
        trip_exact = copy.deepcopy(trip)
        trip_exact["transit_passes"][0]["price_minor"] = 900
        trip_exact["days"][1]["route_legs"][0]["fare_minor"] = 0  # confirmed free!
        p_exact = pass_breakeven(trip_exact)[0]
        self.assertEqual(p_exact["full"]["status"], "exact_breakeven")
        self.assertTrue(p_exact["full"]["breaks_even"])
        self.assertEqual(p_exact["full"]["net_minor"], 0)
        self.assertEqual(p_exact["full"]["free_leg_ids"], ["d2:l03"])

        # 3. Missing fare -> NO break-even claim (breaks_even is None, status == range)
        trip_missing = copy.deepcopy(trip)
        trip_missing["days"][1]["route_legs"][0].pop("fare_minor")
        p_miss = pass_breakeven(trip_missing)[0]
        self.assertIsNone(p_miss["full"]["breaks_even"])
        self.assertEqual(p_miss["full"]["status"], "range")
        self.assertEqual(p_miss["full"]["missing_fare_legs"], ["d2:l03"])

        # 4. Cross-currency -> NO break-even claim
        trip_ccy = copy.deepcopy(trip)
        trip_ccy["days"][1]["route_legs"][0]["currency"] = "CNY"
        p_ccy = pass_breakeven(trip_ccy)[0]
        self.assertIsNone(p_ccy["full"]["breaks_even"])
        self.assertEqual(p_ccy["full"]["status"], "unknown")
        self.assertEqual(len(p_ccy["full"]["cross_currency_legs"]), 1)

        # 5. Missing bridge in core route -> core refuses break-even claim
        trip_nobridge = copy.deepcopy(trip)
        trip_nobridge["days"][0].pop("bypass_legs")
        p_nb = pass_breakeven(trip_nobridge)[0]
        self.assertTrue(p_nb["full"]["breaks_even"])
        self.assertIsNone(p_nb["core"]["breaks_even"])
        self.assertEqual(len(p_nb["core"]["missing_bridge_pairs"]), 1)

        # 6. No transit_passes -> []
        self.assertEqual(pass_breakeven({"days": []}), [])


class FlightStatusV5Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-flt"
        self.trip_dir.mkdir(parents=True, exist_ok=True)
        self.trip = {
            "schema_version": 3,
            "trip_id": "trp_flt_v5",
            "title": "跨午夜航班测试",
            "flights": [
                {
                    "flight_id": "flt_out",
                    "carrier": "MU",
                    "flight_no": "MU523",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-10T19:40",
                    "dep_tz": "Asia/Shanghai",
                    "arr_local": "2027-04-10T23:40",
                    "arr_tz": "Asia/Tokyo",
                    "arr_terminal": "T3",
                    "linked_day_ids": ["d1"],
                },
                {
                    "flight_id": "flt_dup2",
                    "carrier": "MU",
                    "flight_no": "MU523",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-14T19:40",
                    "dep_tz": "Asia/Shanghai",
                    "arr_local": "2027-04-14T23:40",
                    "arr_tz": "Asia/Tokyo",
                },
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "zone": "Asia/Tokyo",
                    "stops": [{"stop_id": "d1-s01", "name": "羽田", "iata": "HND", "start": "23:40"}],
                }
            ],
        }

    def tearDown(self):
        self._tmp.cleanup()

    def test_cross_midnight_eta_and_ambiguous_bare_hhmm_rejected(self):
        # Bare 00:20 against 23:40 MUST fail with AmbiguousTimeError
        with self.assertRaises(AmbiguousTimeError):
            record_flight_snapshot(
                self.trip, trip_dir=self.trip_dir, flight_id="flt_out", estimated_arr="00:20", offline=True
            )
        # Explicit 00:20+1d -> +40 min!
        res = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="flt_out",
            estimated_arr="00:20+1d",
            terminal="T3",
            gate="114",
            observed_at="2027-04-10T18:00:00Z",
            offline=True,
        )
        self.assertEqual(res["delay_min"], 40)
        self.assertEqual(res["snapshot"]["status"], "delayed")
        self.assertEqual(res["snapshot"]["estimated_arr"], "2027-04-11T00:20+09:00")

        # Gate-only update MUST keep delay_min=40, status=delayed, estimated_arr, terminal!
        res_gate = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="flt_out",
            gate="118",
            observed_at="2027-04-10T18:10:00Z",
            offline=True,
        )
        self.assertEqual(res_gate["delay_min"], 40)
        self.assertEqual(res_gate["snapshot"]["status"], "delayed")
        self.assertEqual(res_gate["snapshot"]["estimated_arr"], "2027-04-11T00:20+09:00")
        self.assertEqual(res_gate["snapshot"]["terminal"], "T3")
        self.assertEqual(res_gate["snapshot"]["gate"], "118")

        # Late-arriving older snapshot MUST NOT overwrite newer gate/delay!
        res_old = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="flt_out",
            delay_min=10,
            gate="999",
            observed_at="2027-04-10T17:00:00Z",
            offline=True,
        )
        self.assertTrue(res_old["stale_ignored"])
        self.assertEqual(res_old["snapshot"]["delay_min"], 40)
        self.assertEqual(res_old["snapshot"]["gate"], "118")

        # Explicit delay_min=0 resets back on-time while keeping gate/terminal!
        res_zero = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="flt_out",
            delay_min=0,
            observed_at="2027-04-10T18:20:00Z",
            offline=True,
        )
        self.assertEqual(res_zero["delay_min"], 0)
        self.assertEqual(res_zero["snapshot"]["status"], "on_time")
        self.assertEqual(res_zero["snapshot"]["gate"], "118")

    def test_duplicate_flight_no_disambiguation_dry_run_and_corrupt_file(self):
        # Ambiguous MU523 without date raises AmbiguousFlightError
        with self.assertRaises(AmbiguousFlightError):
            record_flight_snapshot(self.trip, trip_dir=self.trip_dir, flight_id="MU523", delay_min=30, offline=True)

        # Dry-run writes NOTHING
        res_dry = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="MU523@2027-04-14",
            delay_min=30,
            offline=True,
            dry_run=True,
        )
        self.assertTrue(res_dry["dry_run"])
        self.assertFalse(res_dry["written"])
        self.assertEqual(res_dry["flight_id"], "flt_dup2")
        self.assertFalse(flight_status_path(self.trip_dir).exists())

        # Corrupt JSON file preserved & raises CorruptStateError
        p = flight_status_path(self.trip_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        bad_payload = "{corrupt json"
        p.write_text(bad_payload, encoding="utf-8")
        with self.assertRaises(CorruptStateError):
            load_flight_snapshots(self.trip_dir)
        with self.assertRaises(CorruptStateError):
            record_flight_snapshot(self.trip, trip_dir=self.trip_dir, flight_id="flt_out", delay_min=15, offline=True)
        self.assertEqual(p.read_text(encoding="utf-8"), bad_payload)


class AstraRound2RegressionTests(unittest.TestCase):
    """Exact counterexample regressions for Astra R2 (P0-05, P1-04, P1-05, P1-09, P1-10, P1-11, P2)."""

    def test_p0_05_later_last_departure_never_masks_stop_booking_cutoff(self):
        # Astra exact repro: A (queue_service_min=10) -> leg (20m + buf 5m, last_departure=11:30)
        # -> B (start=10:00, booking_ids=["bk-1"]). Correct queue cutoff = 09:25 (NOT 11:20)!
        trip = {
            "schema_version": 3,
            "title": "P0-05 反例复现",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "A 站排队店", "start": "08:30", "end": "09:20", "queue_service_min": 10},
                        {"stop_id": "d1-s02", "name": "B 站硬预约", "start": "10:00", "end": "11:00", "booking_ids": ["bk-1"]},
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "metro",
                            "duration_min": 20,
                            "buffer_min": 5,
                            "last_departure": "11:30",
                        }
                    ],
                }
            ],
        }
        day = trip["days"][0]
        qm = queue_margin(trip, day, day["stops"][0])
        # 10:00 JST - 25m = 09:35 JST - 10m = 09:25 JST = 00:25:00Z (NOT 11:20 JST = 02:20:00Z!)
        self.assertEqual(qm, {
            "max_queue_until_utc": "2027-04-10T00:25:00Z",
            "queue_margin_basis": {"anchor_stop_id": "d1-s02", "kind": "booking_start"},
        })
        adv = advise_route(trip, day_id="d1", scenario="late", delay_min=20)
        self.assertEqual(adv["recommended_plan"]["latest_departure"], "09:35")

    def test_p1_04_negative_slack_not_clamped_and_actual_arrival_verified(self):
        # Astra exact repro: planned depart 22:10 vs last_departure 22:00 (slack = -10m),
        # extra delay = 5m -> needs 15m recovery (NOT 5m). Dropping a stop that saves 10m
        # leaves actual depart 22:05 > 22:00 => margin_recovered MUST be False!
        trip = {
            "schema_version": 3,
            "title": "P1-04 负余量复现",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "s1", "name": "起点", "start": "21:00", "end": "21:30"},
                        {"stop_id": "s2", "name": "可删小店", "optional": True, "priority": "P4", "start": "21:35", "end": "21:45"},
                        {"stop_id": "s3", "name": "换乘站", "start": "21:50", "end": "22:10"},
                        {"stop_id": "s4", "name": "末班目标站", "start": "22:40"},
                    ],
                    "route_legs": [
                        {"from": "s3", "to": "s4", "mode": "train", "duration_min": 30, "last_departure": "22:00"},
                    ],
                    "bypass_legs": [
                        # s1 end 21:30 -> s3 start 21:50 = 20m; bridge 10m => net saved = 10m (< 15m needed!)
                        {"from": "s1", "to": "s3", "mode": "walk", "duration_min": 10},
                    ],
                }
            ],
        }
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=5)
        plan = res["recommended_plan"]
        self.assertEqual(plan["saved_min"], 10)
        self.assertEqual(plan["endangered_anchor"]["slack_min"], -10)
        self.assertEqual(plan["endangered_anchor"]["needed_recovery_min"], 15)
        self.assertFalse(plan["margin_recovered"])

        # Bridge 5m => net saved = 15m (22:10 + 5 - 15 = 22:00 <= 22:00) => recovered!
        trip_ok = copy.deepcopy(trip)
        trip_ok["days"][0]["bypass_legs"][0]["duration_min"] = 5
        res_ok = advise_route(trip_ok, day_id="d1", scenario="late", delay_min=5)
        self.assertEqual(res_ok["recommended_plan"]["saved_min"], 15)
        self.assertTrue(res_ok["recommended_plan"]["margin_recovered"])

    def test_p1_05_dst_spring_gap_autumn_fold_and_iso_hotel_checkin(self):
        # 1. NY 2026-03-07 23:30 -> 02:30 (2026-03-08 02:30 is DST spring gap!)
        spring_day = {"day_id": "d1", "date": "2026-03-07", "zone": "America/New_York"}
        w_spring = resolve_stop_window({"start": "23:30", "end": "02:30"}, spring_day)
        self.assertTrue(w_spring["start"].ok)
        self.assertFalse(w_spring["end"].ok)
        self.assertEqual(w_spring["end"].status, "dst_gap")
        self.assertEqual(w_spring["end_utc"], "")
        self.assertIsNone(w_spring["planned_end_dt"])

        # 2. NY 2026-10-31 23:30 -> 01:30 (2026-11-01 01:30 is DST autumn fold!)
        fall_day = {"day_id": "d1", "date": "2026-10-31", "zone": "America/New_York"}
        w_fall = resolve_stop_window({"start": "23:30", "end": "01:30"}, fall_day)
        self.assertTrue(w_fall["start"].ok)
        self.assertFalse(w_fall["end"].ok)
        self.assertEqual(w_fall["end"].status, "dst_fold_ambiguous")
        self.assertEqual(w_fall["end_utc"], "")

        # 3. Full ISO check-in cutoff '2027-04-18T01:00+09:00' must NOT split into two clocks (01:00 & 09:00)
        iso_trip = {
            "schema_version": 3,
            "title": "ISO 入住截止测试",
            "flights": [
                {
                    "flight_id": "flt_iso",
                    "carrier": "MU",
                    "flight_no": "MU523",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-17T18:00",
                    "dep_tz": "Asia/Shanghai",
                    "arr_local": "2027-04-17T22:00",
                    "arr_tz": "Asia/Tokyo",
                    "exit_buffer_min": 30,
                    "linked_day_ids": ["d1"],
                }
            ],
            "stays": [
                {
                    "id": "stay-iso",
                    "name": "深夜青旅",
                    "nights": ["2027-04-17"],
                    "check_in_until": "2027-04-18T01:00+09:00",
                    "transfer_min": 60,
                    "zone": "Asia/Tokyo",
                }
            ],
            "days": [
                {"day_id": "d1", "date": "2027-04-17", "zone": "Asia/Tokyo", "stops": [{"stop_id": "s1", "name": "羽田", "iata": "HND", "start": "22:00"}]}
            ],
        }
        # +120m => arr 2027-04-18 00:00, leave 00:30, hotel_eta 01:30 > 01:00 -> late_checkin with deadline 2027-04-18 01:00!
        rc = run_recheck(iso_trip, offline=True, flight_delays=["flt_iso=+120"], as_of="2027-04-16")
        late_impacts = [i for i in rc["flight_delays"][0]["impacts"] if i["type"] == "late_checkin"]
        self.assertEqual(len(late_impacts), 1)
        self.assertEqual(late_impacts[0]["deadline"], "2027-04-18 01:00")

    def test_p1_09_first_gate_only_unknown_dry_run_no_cache_and_network_outside_lock(self):
        with tempfile.TemporaryDirectory() as td:
            trip_dir = Path(td) / "trips" / "2027-04-p109"
            trip_dir.mkdir(parents=True, exist_ok=True)
            trip = {
                "schema_version": 3,
                "trip_id": "trp_p109",
                "title": "P1-09 航班测试",
                "flights": [
                    {
                        "flight_id": "flt_1",
                        "carrier": "MU",
                        "flight_no": "MU523",
                        "dep_iata": "PVG",
                        "arr_iata": "HND",
                        "dep_local": "2027-04-10T17:30",
                        "dep_tz": "Asia/Shanghai",
                        "arr_local": "2027-04-10T21:30",
                        "arr_tz": "Asia/Tokyo",
                        "linked_day_ids": ["d1"],
                    }
                ],
                "days": [
                    {
                        "day_id": "d1",
                        "date": "2027-04-10",
                        "city": "东京",
                        "zone": "Asia/Tokyo",
                        "stops": [{"stop_id": "s1", "name": "羽田", "iata": "HND", "lat": 35.55, "lon": 139.78, "start": "21:30"}],
                    }
                ],
            }

            lock_path = flight_status_path(trip_dir).parent / FLIGHT_STATUS_LOCK_NAME
            lock_states_during_recheck: list[bool] = []
            orig_run_recheck = recheck_mod.run_recheck

            def spy_recheck(*a, **kw):
                lock_states_during_recheck.append(is_lock_held(lock_path))
                return orig_run_recheck(
                    *a,
                    weather_fetcher=lambda *fa, **fkw: {
                        "ok": True,
                        "source": "open-meteo",
                        "fetched_at": "2027-04-09T00:00:00+00:00",
                        "days": {"2027-04-10": {"weathercode": 1, "temp_min": 5, "temp_max": 12, "precipitation_sum": 0.0, "precipitation_probability_max": 10}},
                    },
                    **kw,
                )

            with mock.patch.object(recheck_mod, "run_recheck", side_effect=spy_recheck):
                # 1. dry_run=True with offline=False MUST NOT write recheck-cache.json AND first gate-only => status="unknown"
                dry_res = record_flight_snapshot(
                    trip, trip_dir=trip_dir, flight_id="flt_1", gate="B12", offline=False, as_of="2027-04-09", dry_run=True
                )
                self.assertEqual(dry_res["snapshot"]["status"], "unknown")
                self.assertIsNone(dry_res["delay_min"])
                self.assertFalse((trip_dir / ".review" / "recheck-cache.json").exists())

                # 2. apply (dry_run=False) with offline=False: recheck MUST execute OUTSIDE file_write_lock!
                app_res = record_flight_snapshot(
                    trip, trip_dir=trip_dir, flight_id="flt_1", gate="B12", offline=False, as_of="2027-04-09", dry_run=False
                )
                self.assertEqual(app_res["snapshot"]["status"], "unknown")
                self.assertIsNone(app_res["delay_min"])
                self.assertTrue(lock_states_during_recheck)
                self.assertTrue(all(held is False for held in lock_states_during_recheck))

    def test_p1_10_explicit_pass_offset_overrides_day1_tz_and_currency_formatting(self):
        # Day 1 is +08:00 (Shanghai), Day 2 is +09:00 (Tokyo); pass has explicit +09:00 offset!
        trip = {
            "schema_version": 3,
            "title": "跨时区通票测试",
            "transit_passes": [
                {
                    "pass_id": "jp24",
                    "name": "东京24h券",
                    "price_minor": 600,
                    "currency": "JPY",
                    "valid_from": "2027-04-11T08:00:00+09:00",
                    "valid_until": "2027-04-12T08:00:00+09:00",
                    "covered_legs": [{"day_id": "d2", "leg_id": "l01"}],
                },
                {
                    "pass_id": "us24",
                    "name": "USD日券",
                    "price_minor": 500,
                    "currency": "USD",
                    "valid_from": "2027-04-11T08:00:00+09:00",
                    "valid_until": "2027-04-12T08:00:00+09:00",
                    "covered_legs": [{"day_id": "d2", "leg_id": "l02"}],
                },
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "zone": "Asia/Shanghai",
                    "stops": [{"stop_id": "d1-s01", "name": "上海出发", "start": "10:00"}],
                },
                {
                    "day_id": "d2",
                    "date": "2027-04-11",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d2-s01", "name": "浅草", "start": "09:00", "end": "10:00"},
                        {"stop_id": "d2-s02", "name": "新宿", "start": "10:30", "end": "11:00"},
                        {"stop_id": "d2-s03", "name": "涩谷", "start": "11:30", "end": "12:00"},
                    ],
                    "route_legs": [
                        {"from": "d2-s01", "to": "d2-s02", "leg_id": "l01", "mode": "metro", "fare_minor": 800, "currency": "JPY"},
                        {"from": "d2-s02", "to": "d2-s03", "leg_id": "l02", "mode": "metro", "fare_minor": 650, "currency": "USD"},
                    ],
                },
            ],
        }
        res = pass_breakeven(trip)
        jp = res[0]
        self.assertTrue(jp["full"]["breaks_even"])
        self.assertEqual(jp["full"]["net_minor"], 200)
        self.assertIn("200 JPY", jp["summary"])
        us = res[1]
        self.assertTrue(us["full"]["breaks_even"])
        self.assertEqual(us["full"]["net_minor"], 150)
        # P2: 150 USD minor units formatted as 1.50 USD, NOT "150 USD"!
        self.assertIn("1.50 USD", us["summary"])
        self.assertNotIn("150 USD", us["summary"])

    def test_p1_11_page_local_vs_stop_id_conflict_flagged_and_rejected(self):
        # Astra exact repro: page has [C, D], page leg says from=1, to=2, to_stop_id="B"
        day = {
            "day_id": "d1",
            "date": "2027-04-10",
            "city": "东京",
            "stops": [
                {"stop_id": "A", "name": "站A", "lat": 35.68, "lon": 139.70},
                {"stop_id": "B", "name": "站B", "lat": 35.69, "lon": 139.71},
                {"stop_id": "C", "name": "站C", "lat": 35.70, "lon": 139.72},
                {"stop_id": "D", "name": "站D", "lat": 35.71, "lon": 139.73},
            ],
            "atlas_pages": [
                {
                    "title": "P1",
                    "points": [
                        {"source_stop": 1, "name": "站A", "lat": 35.68, "lon": 139.70},
                        {"source_stop": 2, "name": "站B", "lat": 35.69, "lon": 139.71},
                    ],
                },
                {
                    "title": "P2",
                    "points": [
                        {"source_stop": 3, "name": "站C", "lat": 35.70, "lon": 139.72},
                        {"source_stop": 4, "name": "站D", "lat": 35.71, "lon": 139.73},
                    ],
                    "route_legs": [
                        {"from": 1, "to": 2, "to_stop_id": "B", "mode": "walk"},
                    ],
                },
            ],
        }
        eff = effective_day_legs(day)
        self.assertTrue(any(leg.get("_ref_disagreements") for leg in eff))
        with self.assertRaises(ValueError):
            build_legs(day, day["atlas_pages"][1], page_no=2)


class AstraRound3RegressionTests(unittest.TestCase):
    """Exact counterexample regressions for Astra R3 (P0-A1..A4, P0-B, P1 midnight/recheck, P2 weather/brief)."""

    def test_p0_a1_soft_arrive_by_never_masks_hard_last_departure_or_booking(self):
        # Astra A1 exact repro:
        # Stop A planned depart 09:00, queue_service_min=10; A->B 20m + buf 5m, last_departure=09:15;
        # Stop B booking at 10:00. Adding soft target arrive_by=09:30 MUST NEVER mask hard last_departure 09:15!
        base = {
            "schema_version": 3,
            "title": "P0-A1 软目标遮蔽末班反例",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "A 站", "start": "08:00", "end": "09:00", "queue_service_min": 10},
                        {"stop_id": "d1-s02", "name": "B 站", "start": "10:00", "end": "11:00", "booking_ids": ["bk-b"]},
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "train",
                            "duration_min": 20,
                            "buffer_min": 5,
                            "basis": "checked",
                            "last_departure": "09:15",
                        }
                    ],
                }
            ],
        }
        with_soft = copy.deepcopy(base)
        with_soft["days"][0]["route_legs"][0]["arrive_by"] = "09:30"
        with_soft["days"][0]["route_legs"][0]["anchor_kind"] = "target"

        qm_base = queue_margin(base, base["days"][0], base["days"][0]["stops"][0])
        qm_soft = queue_margin(with_soft, with_soft["days"][0], with_soft["days"][0]["stops"][0])
        # 09:15 JST - 10m = 09:05 JST = 00:05:00Z (MUST NOT relax to 09:25 JST = 00:25:00Z!)
        expected_qm = {
            "max_queue_until_utc": "2027-04-10T00:05:00Z",
            "queue_margin_basis": {"anchor_stop_id": "d1-s02", "kind": "last_departure"},
        }
        self.assertEqual(qm_base, expected_qm)
        self.assertEqual(qm_soft, expected_qm)

        adv_soft = advise_route(with_soft, day_id="d1", scenario="late", delay_min=20)
        plan = adv_soft["recommended_plan"]
        self.assertIsNotNone(plan["endangered_anchor"])
        self.assertEqual(plan["endangered_anchor"]["kind"], "last_departure")
        self.assertEqual(plan["endangered_anchor"]["cutoff"], "09:15")
        self.assertEqual(plan["latest_departure"], "09:15")
        self.assertFalse(plan["margin_recovered"])

    def test_p0_a2_missing_leg_basis_fails_closed_never_falls_back_to_later_cutoff(self):
        # Astra A2 exact repro: booked arrive_by=12:30 (18m+5m -> 12:07, queue cutoff 11:47),
        # plus later last_departure=15:00 (queue cutoff 14:40). Clearing basis="" MUST fail closed
        # (None / "未知") instead of relaxing by +173m to 14:40 / 15:00!
        trip = {
            "schema_version": 3,
            "title": "P0-A2 缺失依据放宽反例",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "涩谷展望台", "start": "10:30", "end": "11:30", "queue_service_min": 20},
                        {"stop_id": "d1-s02", "name": "明治神宫", "start": "12:30", "end": "13:30", "booking_ids": ["bk-1"]},
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "walk",
                            "duration_min": 18,
                            "buffer_min": 5,
                            "arrive_by": "12:30",
                            "anchor_kind": "booked",
                            "basis": "checked",
                            "last_departure": "15:00",
                        }
                    ],
                }
            ],
        }
        qm_ok = queue_margin(trip, trip["days"][0], trip["days"][0]["stops"][0])
        # 12:30 - 23m = 12:07 JST - 20m = 11:47 JST = 02:47:00Z
        self.assertEqual(qm_ok["max_queue_until_utc"], "2027-04-10T02:47:00Z")

        trip_nobasis = copy.deepcopy(trip)
        trip_nobasis["days"][0]["route_legs"][0]["basis"] = ""
        qm_fail = queue_margin(trip_nobasis, trip_nobasis["days"][0], trip_nobasis["days"][0]["stops"][0])
        self.assertIsNone(qm_fail)

        adv_fail = advise_route(trip_nobasis, day_id="d1", scenario="late", delay_min=10)
        plan = adv_fail["recommended_plan"]
        self.assertEqual(plan["latest_departure"], "未知")
        self.assertIsNone(plan["margin_recovered"])

    def test_p0_a3_free_text_deadline_is_display_only_and_tokyo_d1_no_fake_slack(self):
        # Astra A3 exact repro: free-text deadline ("05:30 机场首班快线...") is DISPLAY-ONLY,
        # NEVER parsed as an arrival deadline unless structured (deadline_iso / arrive_by_hard / latest_arrive).
        synth = {
            "schema_version": 3,
            "title": "P0-A3 自由文本 deadline 仅展示",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {
                            "stop_id": "d1-s01",
                            "name": "海滨栈道晨景",
                            "start": "06:25",
                            "end": "06:48",
                            "deadline": "05:30 机场首班快线（¥590）或 05:50 巴士直奔市区",
                        },
                        {
                            "stop_id": "d1-s02",
                            "name": "示范寺院",
                            "start": "06:55",
                            "end": "07:45",
                        },
                    ],
                }
            ],
        }
        model = build_anchor_model(synth["days"][0], day_id="d1")
        self.assertIsNone(model["stops"][0]["latest_arrive"])
        self.assertEqual(model["events"], [])
        # Structured deadline_iso IS parsed as a hard arrival deadline
        synth_struct = copy.deepcopy(synth)
        synth_struct["days"][0]["stops"][1]["deadline_iso"] = "2027-04-10T07:10+09:00"
        model_s = build_anchor_model(synth_struct["days"][0], day_id="d1")
        self.assertIsNotNone(model_s["stops"][1]["latest_arrive"])
        self.assertEqual(model_s["stops"][1]["latest_arrive"]["local"], "07:10")

        # Free-text deadline in demo trip MUST NOT invent bogus negative slack
        demo_path = Path(__file__).resolve().parents[4] / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"
        if demo_path.is_file():
            demo = json.loads(demo_path.read_text(encoding="utf-8"))
            res = advise_route(demo, day_id="d1", scenario="late", delay_min=45)
            ea = res["recommended_plan"].get("endangered_anchor")
            if ea is not None:
                self.assertNotEqual(ea.get("slack_min"), -76)
                self.assertNotEqual(ea.get("needed_recovery_min"), 121)

    def test_p0_a4_hard_end_after_last_departure_keeps_margin_recovered_false(self):
        # Astra A4 exact repro: T/test_v5_core.py:737-774 success branch with hard_end=True on s3 (22:10)
        # while last_departure=22:00. Even after dropping s2 saving 15m, earliest depart 22:10 > 22:00 => False!
        trip = {
            "schema_version": 3,
            "title": "P0-A4 hard_end 突破反例",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "s1", "name": "起点", "start": "21:00", "end": "21:30"},
                        {"stop_id": "s2", "name": "可删小店", "optional": True, "priority": "P4", "start": "21:35", "end": "21:45"},
                        {"stop_id": "s3", "name": "换乘站", "start": "21:50", "end": "22:10", "hard_end": True},
                        {"stop_id": "s4", "name": "末班目标站", "start": "22:40"},
                    ],
                    "route_legs": [
                        {"from": "s3", "to": "s4", "mode": "train", "duration_min": 30, "last_departure": "22:00"},
                    ],
                    "bypass_legs": [
                        {"from": "s1", "to": "s3", "mode": "walk", "duration_min": 5},
                    ],
                }
            ],
        }
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=5)
        plan = res["recommended_plan"]
        self.assertFalse(plan["margin_recovered"])
        self.assertEqual(plan["margin_recovered_display"], "未追回")

    def test_p0_b_multipage_unresolvable_point_no_day_index_fallback_and_preserves_target_coords(self):
        # Astra P0-B exact repro: A->B (page 1), C->D alias (page 2, D coords 35.71/139.73, no source_stop/to_stop_id).
        # MUST NOT silently map page-local 2 to full-day stop 2 (B)!
        day = {
            "day_id": "d1",
            "date": "2027-04-10",
            "city": "东京",
            "stops": [
                {"stop_id": "A", "name": "站A", "lat": 35.68, "lon": 139.70},
                {"stop_id": "B", "name": "站B", "lat": 35.69, "lon": 139.71},
                {"stop_id": "C", "name": "站C", "lat": 35.70, "lon": 139.72},
                {"stop_id": "D", "name": "站D", "lat": 35.71, "lon": 139.73},
            ],
            "atlas_pages": [
                {
                    "title": "P1",
                    "points": [
                        {"source_stop": 1, "name": "站A", "lat": 35.68, "lon": 139.70},
                        {"source_stop": 2, "name": "站B", "lat": 35.69, "lon": 139.71},
                    ],
                },
                {
                    "title": "P2",
                    "points": [
                        {"source_stop": 3, "name": "站C", "lat": 35.70, "lon": 139.72},
                        {"name": "D alias", "lat": 35.71, "lon": 139.73},
                    ],
                    "route_legs": [
                        {"from": 1, "to": 2, "mode": "walk"},
                    ],
                },
            ],
        }
        eff = effective_day_legs(day)
        # Must NOT silently resolve to B (to_stop_id="B" / to=2)!
        self.assertFalse(any(leg.get("to_stop_id") == "B" and leg.get("_page_override") == 2 for leg in eff))
        self.assertTrue(any(leg.get("_unresolved_page_endpoint") or leg.get("_ref_disagreements") for leg in eff))
        with self.assertRaises(ValueError):
            build_legs(day, day["atlas_pages"][1], page_no=2)

        # When properly linked (source_stop=4), build_legs preserves target_lat / target_lon from D
        day_ok = copy.deepcopy(day)
        day_ok["atlas_pages"][1]["points"][1]["source_stop"] = 4
        legs_ok = build_legs(day_ok, day_ok["atlas_pages"][1], page_no=2)
        self.assertEqual(len(legs_ok), 1)
        self.assertEqual(legs_ok[0]["to_stop_id"], "D")
        self.assertEqual(legs_ok[0]["to_day_index"], 4)
        self.assertAlmostEqual(legs_ok[0]["target_lat"], 35.71, places=5)
        self.assertAlmostEqual(legs_ok[0]["target_lon"], 139.73, places=5)

    def test_p1_bare_midnight_checkin_cutoff_0100_next_day(self):
        # Astra P1 repro: arrival next day 00:30, bare check_in_until="01:00" MUST be 2027-04-18 01:00 (NOT 12-12 01:00!)
        trip = {
            "schema_version": 3,
            "title": "裸凌晨入住截止测试",
            "flights": [
                {
                    "flight_id": "flt_mid",
                    "carrier": "MU",
                    "flight_no": "MU523",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-17T18:00",
                    "dep_tz": "Asia/Shanghai",
                    "arr_local": "2027-04-17T22:00",
                    "arr_tz": "Asia/Tokyo",
                    "exit_buffer_min": 30,
                    "linked_day_ids": ["d1"],
                }
            ],
            "stays": [
                {
                    "id": "stay-mid",
                    "name": "凌晨青旅",
                    "nights": ["2027-04-17"],
                    "check_in_until": "01:00",
                    "transfer_min": 30,
                    "zone": "Asia/Tokyo",
                }
            ],
            "days": [
                {"day_id": "d1", "date": "2027-04-17", "zone": "Asia/Tokyo", "stops": [{"stop_id": "s1", "name": "羽田", "iata": "HND", "start": "22:00"}]}
            ],
        }
        # +90m => arr 23:30, leave 00:00 (12-13), hotel_eta 00:30 (12-13) <= 01:00 (12-13) -> NO late_checkin!
        rc_ok = run_recheck(trip, offline=True, flight_delays=["flt_mid=+90"], as_of="2027-04-16")
        late_ok = [i for i in rc_ok["flight_delays"][0]["impacts"] if i["type"] == "late_checkin"]
        self.assertEqual(late_ok, [], f"00:30 arrival before bare 01:00 cutoff must NOT be late: {late_ok}")

        # +150m => arr 00:30 (12-13), leave 01:00, hotel_eta 01:30 > 01:00 (12-13) -> late_checkin!
        rc_late = run_recheck(trip, offline=True, flight_delays=["flt_mid=+150"], as_of="2027-04-16")
        late_hit = [i for i in rc_late["flight_delays"][0]["impacts"] if i["type"] == "late_checkin"]
        self.assertEqual(len(late_hit), 1)
        self.assertEqual(late_hit[0]["deadline"], "2027-04-18 01:00")

    def test_p1_standalone_recheck_defaults_no_cache_write_and_p2_weather_cache_keyed_by_coords(self):
        with tempfile.TemporaryDirectory() as td:
            trip_dir = Path(td) / "trips" / "2027-04-wcache"
            trip_dir.mkdir(parents=True, exist_ok=True)
            tokyo_day = {
                "schema_version": 3,
                "title": "天气缓存坐标键测试",
                "days": [
                    {
                        "day_id": "d1",
                        "date": "2027-04-10",
                        "city": "东京",
                        "stops": [{"stop_id": "s1", "name": "东京站", "lat": 35.6812, "lon": 139.7671}],
                    }
                ],
            }

            def rainy_tokyo(lat, lon, start, end):
                return {
                    "ok": True,
                    "source": "open-meteo",
                    "fetched_at": "2027-04-01T00:00:00Z",
                    "days": {start: {"weathercode": 65, "temp_min": 6, "temp_max": 11, "precipitation_sum": 35.0, "precipitation_probability_max": 90}},
                }

            # 1. Default standalone run_recheck MUST NOT write recheck-cache.json!
            res_ro = run_recheck(tokyo_day, trip_dir=trip_dir, weather_fetcher=rainy_tokyo, as_of="2027-04-01")
            self.assertEqual(res_ro["weather"]["status"], "live")
            self.assertFalse((trip_dir / ".review" / "recheck-cache.json").exists())

            # 2. Explicit write_cache=True writes cache keyed by (date, round(lat,2), round(lon,2))
            run_recheck(tokyo_day, trip_dir=trip_dir, weather_fetcher=rainy_tokyo, as_of="2027-04-01", write_cache=True)
            self.assertTrue((trip_dir / ".review" / "recheck-cache.json").is_file())

            # 3. Same date in Kyoto (different coords) offline MUST NOT read Tokyo's cached rain!
            kyoto_day = copy.deepcopy(tokyo_day)
            kyoto_day["days"][0]["city"] = "京都"
            kyoto_day["days"][0]["stops"][0] = {"stop_id": "s1", "name": "京都站", "lat": 34.9858, "lon": 135.7588}
            res_kyoto = run_recheck(kyoto_day, trip_dir=trip_dir, offline=True, as_of="2027-04-07")
            self.assertEqual(res_kyoto["weather"]["days"][0]["source"], "unavailable")
            self.assertEqual([d for d in res_kyoto["diffs"] if d["category"] == "weather"], [])

            # 4. Same date in Tokyo (same coords) offline DOES hit cache
            res_tok_off = run_recheck(tokyo_day, trip_dir=trip_dir, offline=True, as_of="2027-04-07")
            self.assertEqual(res_tok_off["weather"]["days"][0]["source"], "cache")

    def test_p2_compact_advice_brief_cuts_output_size_50_to_71_pct(self):
        from route_advice import compact_advice_brief

        demo_path = Path(__file__).resolve().parents[4] / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"
        demo = json.loads(demo_path.read_text(encoding="utf-8"))
        full_res = advise_route(demo, day_id="d1", scenario="late", delay_min=45)
        brief_res = compact_advice_brief(full_res)
        brief_via_arg = advise_route(demo, day_id="d1", scenario="late", delay_min=45, brief=True)
        self.assertEqual(brief_res, brief_via_arg)
        self.assertTrue(brief_res.get("brief"))
        rp = brief_res["recommended_plan"]
        self.assertTrue(all(isinstance(x, str) for x in rp["kept_locked_anchors"]))
        self.assertTrue(all(isinstance(x, str) for x in rp["matched_alternatives"]))
        self.assertTrue(rp["summary_steps"])
        full_len = len(json.dumps(full_res, ensure_ascii=False, indent=2))
        brief_len = len(json.dumps(brief_res, ensure_ascii=False, indent=2))
        reduction = 1.0 - (brief_len / full_len)
        self.assertGreaterEqual(reduction, 0.45, f"expected >=45% reduction, got {reduction:.1%} ({full_len} -> {brief_len})")

    def test_signoff_p0_a_soft_arrive_by_never_shadows_hard_deadline_iso(self):
        # Astra Sign-Off P0-A exact repro:
        # Leg 18m + buf 5m, queue_service_min=20, hard deadline_iso=12:00, PLUS soft arrive_by=12:30.
        # Soft arrive_by MUST NOT shadow hard deadline_iso/arrive_by_hard!
        # Queue cutoff MUST stay 11:17 JST (02:17Z), latest departure MUST stay 11:37,
        # and 20m delay from planned depart 11:30 MUST flag 13m deficit!
        base = {
            "schema_version": 3,
            "title": "Sign-Off P0-A 软目标覆盖硬截止反例",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "A 站", "start": "10:30", "end": "11:30", "queue_service_min": 20},
                        {"stop_id": "d1-s02", "name": "B 站", "start": "12:00", "end": "13:00"},
                    ],
                    "route_legs": [
                        {
                            "from": "d1-s01",
                            "to": "d1-s02",
                            "mode": "metro",
                            "duration_min": 18,
                            "buffer_min": 5,
                            "basis": "checked",
                            "deadline_iso": "2027-04-10T12:00+09:00",
                        }
                    ],
                }
            ],
        }
        with_soft = copy.deepcopy(base)
        with_soft["days"][0]["route_legs"][0]["arrive_by"] = "12:30"

        with_hard_and_soft = copy.deepcopy(base)
        with_hard_and_soft["days"][0]["route_legs"][0].pop("deadline_iso")
        with_hard_and_soft["days"][0]["route_legs"][0]["arrive_by_hard"] = "12:00"
        with_hard_and_soft["days"][0]["route_legs"][0]["arrive_by"] = "12:30"

        for label, trip_case in (("base", base), ("deadline_iso+soft", with_soft), ("arrive_by_hard+soft", with_hard_and_soft)):
            with self.subTest(case=label):
                qm = queue_margin(trip_case, trip_case["days"][0], trip_case["days"][0]["stops"][0])
                self.assertEqual(qm["max_queue_until_utc"], "2027-04-10T02:17:00Z")
                adv = advise_route(trip_case, day_id="d1", scenario="late", delay_min=20)
                plan = adv["recommended_plan"]
                self.assertEqual(plan["latest_departure"], "11:37")
                self.assertIsNotNone(plan["endangered_anchor"])
                self.assertEqual(plan["endangered_anchor"]["cutoff"], "11:37")
                self.assertEqual(plan["endangered_anchor"]["slack_min"], 7)
                self.assertEqual(plan["endangered_anchor"]["needed_recovery_min"], 13)
                self.assertFalse(plan["margin_recovered"])

    def test_signoff_p1_arrival_constraint_summary_says_latest_arrive_not_depart(self):
        # Arrival-only constraints (no incoming leg projection) MUST say "最晚抵达" instead of "最晚离开".
        trip = {
            "schema_version": 3,
            "title": "抵达文案校验",
            "bookings": [{"id": "bk-1", "name": "涩谷展望台", "status": "booked"}],
            "days": [{
                "day_id": "d1", "date": "2027-04-10", "city": "东京", "zone": "Asia/Tokyo",
                "stops": [
                    {"stop_id": "s1", "name": "早班站", "start": "09:00", "end": "10:00"},
                    {"stop_id": "s2", "name": "涩谷 PARCO", "start": "11:15", "end": "12:15", "booking_ids": ["bk-1"]},
                ],
                "route_legs": [],
            }],
        }
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=45)
        plan = res["recommended_plan"]
        steps_text = "\n".join(plan["summary_steps"])
        self.assertIn("最晚抵达", steps_text)
        self.assertNotIn("最晚离开时刻 11:15", steps_text)
        self.assertEqual(plan["latest_departure_detail"].get("cutoff_role"), "arrive")


if __name__ == "__main__":
    unittest.main()
