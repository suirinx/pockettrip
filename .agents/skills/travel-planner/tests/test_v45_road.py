"""v4.5 unit tests: route_advice.py, flight_status.py, and intake.py (solo backpacker edition)."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import uuid
import zipfile

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from boundary import BoundaryError, CACHE_ROOT  # noqa: E402
from flight_status import (  # noqa: E402
    flight_status_path,
    load_flight_snapshots,
    official_flight_links,
    record_flight_snapshot,
)
from intake import (  # noqa: E402
    DOCX_MAX_ENTRIES,
    DocxSecurityError,
    IntakeError,
    build_intake_draft,
    parse_raw_guide,
    write_intake_draft,
)
from route_advice import advise_route  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_docx(path: Path, paragraphs: list[str], *, extra_entries: dict[str, bytes] | None = None) -> Path:
    body_xml = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body>"
        "</w:document>"
    ).encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", b"<Types/>")
        zf.writestr("word/document.xml", doc_xml)
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
    return path


def _make_advice_trip() -> dict:
    return {
        "schema_version": 3,
        "trip_id": "trp_v45_road",
        "title": "东京单人背包应变测试",
        "destination": "东京",
        "revision": "v1",
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "浅草寺早逛",
                        "area": "浅草",
                        "start": "08:00",
                        "end": "08:45",
                        "lat": 35.7148,
                        "lon": 139.7967,
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "隅田公园河岸散步",
                        "area": "浅草",
                        "optional": True,
                        "priority": "P3",
                        "start": "08:50",
                        "end": "09:40",
                        "lat": 35.7120,
                        "lon": 139.8030,
                    },
                    {
                        "stop_id": "d1-s03",
                        "name": "浅草文化中心观景咖啡",
                        "area": "浅草",
                        "optional": True,
                        "priority": "P2",
                        "start": "09:45",
                        "end": "10:15",
                        "lat": 35.7105,
                        "lon": 139.7964,
                    },
                    {
                        "stop_id": "d1-s04",
                        "name": "teamLab 预约入场",
                        "area": "丰洲",
                        "start": "11:00",
                        "end": "12:30",
                        "booking_ids": ["bk-teamlab"],
                        "min_dwell_min": 60,
                        "lat": 35.6491,
                        "lon": 139.7898,
                    },
                    {
                        "stop_id": "d1-s05",
                        "name": "台场海滨日落",
                        "area": "台场",
                        "start": "16:00",
                        "end": "17:00",
                        "deadline": "16:28 日落黄金时刻",
                        "lat": 35.6274,
                        "lon": 139.7717,
                    },
                    {
                        "stop_id": "d1-s06",
                        "name": "秋叶原自由逛街 A",
                        "area": "秋叶原",
                        "optional": True,
                        "priority": "P4",
                        "start": "17:30",
                        "end": "18:00",
                        "lat": 35.6984,
                        "lon": 139.7731,
                    },
                ],
                "route_legs": [
                    {
                        "from": "d1-s03",
                        "to": "d1-s04",
                        "mode": "metro",
                        "arrive_by": "11:00",
                        "anchor_kind": "booked",
                        "anchor_label": "teamLab 硬预约入场",
                        "duration_min": 30,
                        "buffer_min": 15,
                        "basis": "浅草至新丰洲实查时刻",
                    }
                ],
                "alternatives": [
                    {
                        "option_id": "d1-alt-rain",
                        "when": "下雨/强降水",
                        "replace": "隅田公园河岸散步",
                        "route": "浅草地下街 -> teamLab 室内 -> 台场 DiverCity 室内",
                        "plan": "跳过户外河岸，直走全室内动线",
                    },
                    {
                        "option_id": "d1-alt-queue",
                        "when": "浅草或热门展馆排队超 40 分钟",
                        "replace": "隅田公园河岸散步",
                        "plan": "压缩非必去外景，优先保 teamLab 预约场次",
                    },
                ],
            }
        ],
    }


def _make_flight_trip() -> dict:
    return {
        "schema_version": 3,
        "trip_id": "trp_v45_flt",
        "title": "东京航班快照测试",
        "destination": "东京",
        "revision": "v1",
        "flights": [
            {
                "flight_id": "flt_01",
                "carrier": "MU",
                "flight_no": "MU523",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T17:30",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T21:30",
                "arr_tz": "Asia/Tokyo",
                "arr_terminal": "T3",
                "status": "booked",
                "linked_day_ids": ["d1"],
                "official_manage_url": "https://www.ceair.com/manage?pnr=SECRET123&ticket=7819999&lang=zh",
            }
        ],
        "stays": [
            {
                "id": "stay-1",
                "name": "浅草青旅床位",
                "nights": ["2027-04-10"],
                "check_in": "15:00-24:00",
                "note": "24h 自助入住码需提前邮件索取",
            }
        ],
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stay_id": "stay-1",
                "stops": [
                    {"stop_id": "d1-s01", "name": "羽田机场", "iata": "HND", "start": "21:30", "lat": 35.5494, "lon": 139.7798},
                    {"stop_id": "d1-s02", "name": "浅草青旅", "stay_id": "stay-1", "lat": 35.7148, "lon": 139.7967},
                ],
                "route_legs": [
                    {
                        "from": "d1-s01",
                        "to": "d1-s02",
                        "mode": "train",
                        "line": "京急线直通浅草线",
                        "duration_min": [35, 40],
                        "last_departure": "23:59",
                    }
                ],
                "alternatives": [
                    {"option_id": "d1-alt-delay", "when": "航班晚点错过末班车", "plan": "羽田 T3 2F 过夜，次日首班车出发"}
                ],
            }
        ],
    }


class RouteAdviceTests(unittest.TestCase):
    def test_late_45m_drops_lowest_priority_optional_in_same_zone_and_protects_anchors(self):
        trip = _make_advice_trip()
        snap_before = json.dumps(trip, ensure_ascii=False, sort_keys=True)

        res = advise_route(trip, day_id="d1", scenario="late", delay_min=45, from_stop_id="d1-s01")
        self.assertTrue(res["ok"])
        self.assertFalse(res["trip_json_touched"])
        self.assertEqual(json.dumps(trip, ensure_ascii=False, sort_keys=True), snap_before)

        plan = res["recommended_plan"]
        dropped_ids = [s["stop_id"] for s in plan["dropped_stops"]]
        # d1-s02 is P3 in same zone "浅草" before the booked anchor d1-s04 -> dropped first;
        # d1-s03 (P2) & d1-s06 (after anchor / different zone) kept.
        # Without bridge evidence (days[].bypass_legs[] for d1-s01 -> d1-s03), net savings and recovery MUST be "未知".
        self.assertEqual(dropped_ids, ["d1-s02"])
        self.assertIsNone(plan["saved_min"])
        self.assertEqual(plan["saved_min_display"], "未知")
        self.assertIsNone(plan["margin_recovered"])
        self.assertEqual(plan["margin_recovered_display"], "未知")
        self.assertEqual(plan["latest_departure"], "10:15")  # 11:00 - 30 - 15 via time_calc
        self.assertEqual(plan["rejoin_stop"]["stop_id"], "d1-s03")

        # With explicit bypass_legs bridge d1-s01 -> d1-s03 (5 min): 08:45 -> 09:45 is 60 min, net = 55 min >= 45 min!
        trip_bridged = copy.deepcopy(trip)
        trip_bridged["days"][0]["bypass_legs"] = [
            {"from": "d1-s01", "to": "d1-s03", "mode": "walk", "duration_min": 5}
        ]
        res_b = advise_route(trip_bridged, day_id="d1", scenario="late", delay_min=45, from_stop_id="d1-s01")
        plan_b = res_b["recommended_plan"]
        self.assertEqual([s["stop_id"] for s in plan_b["dropped_stops"]], ["d1-s02"])
        self.assertEqual(plan_b["saved_min"], 55)
        self.assertEqual(plan_b["saved_min_display"], "55 分钟")
        self.assertTrue(plan_b["margin_recovered"])

        anchor_ids = {a["stop_id"] for a in plan["kept_locked_anchors"]}
        # Hard booked leg (d1-s04), sunset (d1-s05), and mandatory (d1-s01) all preserved!
        self.assertTrue({"d1-s01", "d1-s04", "d1-s05"}.issubset(anchor_ids))
        self.assertNotIn("d1-s04", dropped_ids)
        self.assertNotIn("d1-s05", dropped_ids)
        self.assertTrue(len(plan["summary_steps"]) >= 2)

    def test_rain_surfaces_matching_indoor_b_plan(self):
        trip = _make_advice_trip()
        res = advise_route(trip, day_id="d1", scenario="rain", delay_min=30, from_stop_id="d1-s01")
        plan = res["recommended_plan"]
        self.assertTrue(any(a["option_id"] == "d1-alt-rain" for a in plan["matched_alternatives"]))
        dropped_ids = [s["stop_id"] for s in plan["dropped_stops"]]
        self.assertIn("d1-s02", dropped_ids)  # outdoor optional dropped
        self.assertNotIn("d1-s04", dropped_ids)
        self.assertNotIn("d1-s05", dropped_ids)

    def test_queue_on_locked_anchor_never_drops_anchor(self):
        trip = _make_advice_trip()
        res = advise_route(trip, day_id="d1", scenario="queue", delay_min=40, from_stop_id="d1-s01", blocked_stop_id="d1-s04")
        plan = res["recommended_plan"]
        dropped_ids = [s["stop_id"] for s in plan["dropped_stops"]]
        self.assertNotIn("d1-s04", dropped_ids)
        self.assertTrue(any(a["stop_id"] == "d1-s04" for a in plan["kept_locked_anchors"]))
        self.assertTrue(any("d1-alt-queue" == a["option_id"] for a in plan["matched_alternatives"]))

    def test_missing_duration_basis_reports_unknown_never_fabricated(self):
        trip = _make_advice_trip()
        # Strip end time (and ensure no stay_min) on optional stop d1-s02
        trip["days"][0]["stops"][1].pop("end", None)
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=45, from_stop_id="d1-s01")
        plan = res["recommended_plan"]
        self.assertEqual([s["stop_id"] for s in plan["dropped_stops"]], ["d1-s02"])
        self.assertIsNone(plan["saved_min"])
        self.assertEqual(plan["saved_min_display"], "未知")
        self.assertEqual(plan["dropped_stops"][0]["saved_min_display"], "未知")

    def test_optimize_never_moves_locked_anchors_and_checks_verified_basis(self):
        trip = {
            "schema_version": 3,
            "title": "同片区重排测试",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "东京",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "s1", "name": "酒店出发", "area": "浅草", "stay_id": "st1", "start": "08:00"},
                        {"stop_id": "s2", "name": "景点 B", "area": "浅草", "start": "08:30", "end": "09:15"},
                        {"stop_id": "s3", "name": "景点 C", "area": "浅草", "start": "09:30", "end": "10:15"},
                        {"stop_id": "s4", "name": "硬预约馆", "area": "浅草", "booking_ids": ["bk1"], "start": "11:00", "hard_end": True, "end": "12:00"},
                    ],
                    "route_legs": [
                        {"from": "s1", "to": "s2", "mode": "walk", "duration_min": 20, "transfers": 0},
                        {"from": "s2", "to": "s3", "mode": "walk", "duration_min": 15, "transfers": 0},
                        {"from": "s3", "to": "s4", "mode": "metro", "duration_min": 20, "transfers": 1, "arrive_by": "11:00", "anchor_kind": "booked", "buffer_min": 10, "basis": "实查"},
                    ],
                    "transit_matrix": {
                        "s1->s3": {"duration_min": 8, "transfers": 0},
                        "s3->s2": {"duration_min": 12, "transfers": 0},
                        "s2->s4": {"duration_min": 15, "transfers": 0},
                    },
                }
            ],
        }
        before = copy.deepcopy(trip)
        res = advise_route(trip, day_id="d1", scenario="optimize")
        self.assertEqual(trip, before)  # never mutated
        # Original s1->s2->s3->s4 = 20+15+20 = 55m (1 transfer); swapped s1->s3->s2->s4 = 8+12+15 = 35m (0 transfers)
        self.assertEqual(res["time_delta_min"], -20)
        self.assertEqual(res["transfer_delta"], -1)
        plan = res["recommended_plan"]
        self.assertEqual(plan["kept_stop_ids"], ["s1", "s3", "s2", "s4"])
        # Locked anchors s1 & s4 stay strictly in position 0 and position 3
        self.assertEqual(plan["kept_stop_ids"][0], "s1")
        self.assertEqual(plan["kept_stop_ids"][-1], "s4")

        # Without transit_matrix (missing swapped basis) -> must report "未知" and keep original order
        trip_no_basis = copy.deepcopy(trip)
        trip_no_basis["days"][0].pop("transit_matrix")
        res_unk = advise_route(trip_no_basis, day_id="d1", scenario="optimize")
        self.assertEqual(res_unk["time_delta_min"], "未知")
        self.assertEqual(res_unk["recommended_plan"]["kept_stop_ids"], ["s1", "s2", "s3", "s4"])

    def test_optional_stop_with_hard_end_or_min_dwell_is_still_locked(self):
        trip = _make_advice_trip()
        trip["days"][0]["stops"][1]["hard_end"] = True
        res = advise_route(trip, day_id="d1", scenario="late", delay_min=30, from_stop_id="d1-s01")
        plan = res["recommended_plan"]
        dropped_ids = [s["stop_id"] for s in plan["dropped_stops"]]
        # d1-s02 now has hard_end=True so it is protected; d1-s03 (next lowest optional in same zone) is dropped instead!
        self.assertNotIn("d1-s02", dropped_ids)
        self.assertEqual(dropped_ids, ["d1-s03"])
        self.assertTrue(any(a["stop_id"] == "d1-s02" and "hard_end" in a["lock_reasons"] for a in plan["kept_locked_anchors"]))
        with self.assertRaises(ValueError):
            advise_route(trip, day_id="d1", scenario="teleport")


class FlightStatusTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-demo-city"
        self.trip_dir.mkdir(parents=True, exist_ok=True)
        self.trip = _make_flight_trip()
        self.trip_path = self.trip_dir / "trip.json"
        self.trip_path.write_text(json.dumps(self.trip, ensure_ascii=False, indent=2), encoding="utf-8")
        self.trip_sha = _sha256(self.trip_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_official_links_strip_private_tokens_and_include_public_sources(self):
        links = official_flight_links(self.trip["flights"][0])
        self.assertIn("airline_official", links)
        self.assertNotIn("SECRET123", links["airline_official"])
        self.assertNotIn("7819999", links["airline_official"])
        # v5.0: airline_official is built strictly from carrier curated homepage, NEVER passes through official_manage_url query params
        self.assertNotIn("?", links["airline_official"])
        self.assertNotIn("lang=zh", links["airline_official"])
        self.assertIn("flightaware", links)
        self.assertIn("MU523", links["flightaware"])
        self.assertIn("google_search", links)
        self.assertIn("umetrip", links)
        self.assertIn("MU523", links["umetrip"])
        self.assertIn("variflight", links)

    def test_record_snapshot_plus_120min_triggers_recheck_cascade_and_preserves_trip_json(self):
        res = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="flt_01",
            estimated_arr="2027-04-10T23:30",
            terminal="T3",
            gate="114",
            source="manual",
            observed_at="2027-04-10T18:00:00+00:00",
            offline=True,
            as_of="2027-04-10",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["delay_min"], 120)
        self.assertEqual(res["delay_basis"], "estimated_arr_utc")
        self.assertFalse(res["trip_json_touched"])

        # Snapshot persisted atomically in .review/flight-status.json
        status_file = flight_status_path(self.trip_dir)
        self.assertTrue(status_file.is_file())
        loaded = load_flight_snapshots(self.trip_dir)
        self.assertIn("flt_01", loaded["snapshots"])
        self.assertEqual(loaded["snapshots"]["flt_01"]["delay_min"], 120)
        self.assertEqual(loaded["snapshots"]["flt_01"]["gate"], "114")
        self.assertIn("umetrip", loaded["snapshots"]["flt_01"]["links"])

        # Cascade diffs come directly from recheck.run_recheck!
        diff_cats = {d["category"] for d in res["cascade_diffs"]}
        self.assertIn("missed_last_transit", diff_cats)
        self.assertIn("late_checkin", diff_cats)

        # trip.json byte-for-byte untouched!
        self.assertEqual(_sha256(self.trip_path), self.trip_sha)

    def test_dst_spring_forward_utc_delay_calculation(self):
        # US DST starts 2026-03-08 02:00 America/New_York (clocks jump 01:59 EST -> 03:00 EDT).
        # 01:30 EST (-05:00 = 06:30Z) -> 04:30 EDT (-04:00 = 08:30Z) is EXACTLY 120 real minutes (not 180)!
        dst_trip = copy.deepcopy(self.trip)
        dst_trip["flights"] = [
            {
                "flight_id": "flt_dst",
                "carrier": "UA",
                "flight_no": "UA88",
                "dep_iata": "NRT",
                "arr_iata": "JFK",
                "dep_local": "2026-03-07T17:00",
                "dep_tz": "Asia/Tokyo",
                "arr_local": "2026-03-08T01:30",
                "arr_tz": "America/New_York",
                "status": "booked",
                "linked_day_ids": ["d1"],
            }
        ]
        dst_trip["days"][0]["date"] = "2026-03-08"
        dst_trip["days"][0]["zone"] = "America/New_York"
        dst_trip["days"][0]["stops"][0]["iata"] = "JFK"
        dst_trip["days"][0]["route_legs"][0]["last_departure"] = "04:00"
        dst_trip["stays"][0]["nights"] = ["2026-03-07"]
        dst_trip["stays"][0]["zone"] = "America/New_York"

        res = record_flight_snapshot(
            dst_trip,
            trip_dir=self.trip_dir,
            flight_id="UA88",
            estimated_arr="2026-03-08T04:30",
            offline=True,
            as_of="2026-03-07",
        )
        self.assertEqual(res["delay_min"], 120)
        self.assertEqual(res["recheck"]["flight_delays"][0]["new_arr"], "2026-03-08 04:30")
        self.assertEqual(_sha256(self.trip_path), self.trip_sha)

    def test_manual_delay_min_without_estimated_arr_and_unknown_flight_error(self):
        res = record_flight_snapshot(
            self.trip,
            trip_dir=self.trip_dir,
            flight_id="MU523",
            delay_min=120,
            offline=True,
            as_of="2027-04-10",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["flight_id"], "flt_01")
        self.assertEqual(res["delay_min"], 120)
        self.assertEqual(res["delay_basis"], "manual_delay_min")
        self.assertEqual(res["snapshot"]["estimated_arr"], "2027-04-10T23:30+09:00")
        self.assertTrue(any(d["category"] == "missed_last_transit" for d in res["cascade_diffs"]))
        self.assertEqual(_sha256(self.trip_path), self.trip_sha)

        with self.assertRaises(ValueError):
            record_flight_snapshot(self.trip, trip_dir=self.trip_dir, flight_id="ZZ999", delay_min=30, offline=True)


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self._src_tmp = tempfile.TemporaryDirectory()
        self.src_dir = Path(self._src_tmp.name)
        self.cache_trip_dir = CACHE_ROOT / f"test-intake-{uuid.uuid4().hex[:8]}"
        self.cache_trip_dir.mkdir(parents=True, exist_ok=True)
        self.existing_trip = self.cache_trip_dir / "trip.json"
        self.existing_trip.write_text(
            json.dumps({"schema_version": 3, "title": "DO NOT OVERWRITE", "days": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.existing_sha = _sha256(self.existing_trip)

    def tearDown(self):
        self._src_tmp.cleanup()
        shutil.rmtree(self.cache_trip_dir, ignore_errors=True)

    def test_md_intake_writes_draft_only_and_preserves_existing_trip_json(self):
        md_file = self.src_dir / "tokyo_notes.md"
        md_file.write_text(
            "# 东京穷游草稿\n"
            "目的地：东京\n"
            "## Day 1 2027-04-10 浅草与秋叶原\n"
            "- 08:30 浅草寺 -> 仲见世通 -> 晴空塔\n"
            "- 午餐：浅草拉面小店\n"
            "- 住宿：浅草胶囊青旅\n"
            "## Day 2 上野与台场\n"
            "- 09:00 上野公园\n"
            "- 晚餐：台场拉面国技馆\n",
            encoding="utf-8",
        )
        res = write_intake_draft(md_file, self.cache_trip_dir, allow_cache=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["existing_trip_json_preserved"])
        self.assertFalse(res["trip_json_touched"])

        draft_path = Path(res["draft_path"])
        self.assertEqual(draft_path.name, "intake_draft.json")
        self.assertTrue(draft_path.is_file())

        # Existing trip.json MUST be 100% byte-for-byte unchanged
        self.assertEqual(_sha256(self.existing_trip), self.existing_sha)

        draft = json.loads(draft_path.read_text(encoding="utf-8"))
        self.assertEqual(draft["title"], "东京穷游草稿")
        self.assertEqual(draft["destination"], "东京")
        self.assertEqual(draft["status"], "待核实")
        self.assertEqual(len(draft["days"]), 2)
        self.assertEqual(draft["days"][0]["date"], "2027-04-10")
        self.assertEqual(len(draft["candidate_stops"]), 4)
        self.assertEqual(len(draft["meal_hints"]), 2)
        self.assertEqual(len(draft["stay_hints"]), 1)

        # EVERY extracted item must carry 待核实, needs_verification=True, coord_status=missing, provenance
        for item in draft["days"] + draft["candidate_stops"] + draft["meal_hints"] + draft["stay_hints"]:
            self.assertEqual(item["status"], "待核实")
            self.assertTrue(item["needs_verification"])
            self.assertEqual(item["coord_status"], "missing")
            self.assertGreaterEqual(item["source_line"], 1)
            self.assertTrue(item["source_excerpt"])

    def test_docx_intake_and_zip_bomb_security_caps(self):
        good_docx = _make_docx(
            self.src_dir / "kyoto.docx",
            [
                "京都两日背包攻略",
                "目的地：京都",
                "Day 1 伏见稻荷与清水寺",
                "07:30 伏见稻荷大社 → 清水寺",
                "午餐：锦市场小吃",
                "住宿：京都站青旅床位",
            ],
        )
        draft = build_intake_draft(good_docx)
        self.assertEqual(draft["title"], "京都两日背包攻略")
        self.assertEqual(draft["destination"], "京都")
        self.assertEqual(len(draft["candidate_stops"]), 2)
        self.assertEqual(len(draft["meal_hints"]), 1)
        self.assertEqual(len(draft["stay_hints"]), 1)
        for item in draft["candidate_stops"] + draft["meal_hints"] + draft["stay_hints"]:
            self.assertEqual(item["status"], "待核实")
            self.assertTrue(item["needs_verification"])
            self.assertEqual(item["coord_status"], "missing")

        # 1. Zip-bomb: uncompressed size > 15 MiB (highly compressible zeros -> tiny file on disk!)
        big_payload = b"<w:p><w:r><w:t>" + (b"A" * (16 * 1024 * 1024)) + b"</w:t></w:r></w:p>"
        bomb_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            + big_payload
            + b"</w:body></w:document>"
        )
        bomb_size_docx = self.src_dir / "bomb_size.docx"
        with zipfile.ZipFile(bomb_size_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("word/document.xml", bomb_xml)
        with self.assertRaises(DocxSecurityError):
            parse_raw_guide(bomb_size_docx)

        # 2. Zip-bomb: too many entries (> 200)
        bomb_entries_docx = _make_docx(
            self.src_dir / "bomb_entries.docx",
            ["Day 1 test"],
            extra_entries={f"word/media/f{i:03d}.txt": b"x" for i in range(DOCX_MAX_ENTRIES + 5)},
        )
        with self.assertRaises(DocxSecurityError):
            parse_raw_guide(bomb_entries_docx)

        # 3. Zip path traversal (..)
        traversal_docx = _make_docx(
            self.src_dir / "traversal.docx",
            ["Day 1 test"],
            extra_entries={"../evil.txt": b"pwn"},
        )
        with self.assertRaises(DocxSecurityError):
            parse_raw_guide(traversal_docx)

        # 4. XML DOCTYPE / ENTITY injection
        xxe_docx = self.src_dir / "xxe.docx"
        with zipfile.ZipFile(xxe_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "word/document.xml",
                b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><w:document/>',
            )
        with self.assertRaises(DocxSecurityError):
            parse_raw_guide(xxe_docx)

    def test_write_intake_draft_blocks_outside_workspace(self):
        txt = self.src_dir / "note.txt"
        txt.write_text("Day 1\n- 浅草寺\n", encoding="utf-8")
        with self.assertRaises(BoundaryError):
            write_intake_draft(txt, self.src_dir / "outside_trip", allow_cache=False)

        bad_ext = self.src_dir / "bad.exe"
        bad_ext.write_bytes(b"MZ")
        with self.assertRaises(IntakeError):
            parse_raw_guide(bad_ext)


if __name__ == "__main__":
    unittest.main()
