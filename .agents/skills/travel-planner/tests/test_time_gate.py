"""Automated unit tests for Travel Workflow v3.5 unified clock, stable IDs, ICS/XLSX, gate & handbook migration."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from atlas_data import atlas_pages_for
from boundary import CACHE_ROOT
from extras_export import export_ics, export_xlsx
from gate import (
    DIGEST_VERSION,
    plan_digest,
    record_build_manifest,
    record_draft_receipt,
    record_verify_receipt,
    verify_build_manifest_match,
    verify_draft_receipt,
)
from handbook import render_handbook
from route_legs import build_legs
from schema_model import migrate_trip_ids, normalize_trip
from time_calc import (
    AIRPORTS_FILE,
    airports_meta,
    compute_leg_deadline,
    evaluate_flight,
    load_airports,
    lookup_airport,
    parse_local_datetime,
)
from validator import validate_trip


def _base_trip() -> dict:
    return {
        "title": "时钟与门禁测试行程",
        "subtitle": "v3.5 单元测试样本",
        "revision": "v1",
        "region": "Japan",
        "budget": {
            "currency": "JPY",
            "range": "20,000-30,000",
            "scope": "单人",
            "items": [
                {"category": "交通", "amount": 5000, "note": "Suica"},
                {"category": "住宿", "amount": 8000, "note": "青旅"},
            ],
        },
        "checklist": [
            {"id": "chk-visa", "due": "2026-11-30", "priority": "P0", "task": "核对签证与护照", "note": "确认有效期"}
        ],
        "sources": [{"title": "官方时刻表", "url": "https://example.com/transit", "checked": "2026-11-30"}],
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京",
                "local": "Tokyo",
                "zone": "Asia/Tokyo",
                "stops": [
                    {
                        "stop_id": "tsukiji",
                        "name": "筑地场外市场",
                        "local": "Tsukiji Outer Market",
                        "start": "08:40",
                        "end": "09:30",
                        "lat": 35.6655,
                        "lon": 139.7707,
                        "action": "早餐与海鲜丼",
                    },
                    {
                        "stop_id": "hamarikyu",
                        "name": "滨离宫恩赐庭园",
                        "local": "Hamarikyu Gardens",
                        "start": "09:40",
                        "end": "10:50",
                        "lat": 35.6599,
                        "lon": 139.7637,
                        "deadline": "10:50 离园",
                        "action": "大手门入",
                    },
                ],
                "route_legs": [
                    {
                        "from": "tsukiji",
                        "to": "hamarikyu",
                        "mode": "walk",
                        "arrive_by": "09:40",
                        "anchor_label": "开园入场",
                        "anchor_kind": "target",
                        "duration_min": [8, 12],
                        "buffer_min": 5,
                        "basis": "按实测步行距离估算",
                    }
                ],
                "meals": [
                    {
                        "meal": "早餐",
                        "time": "08:40–09:30",
                        "area": "筑地",
                        "picks": [
                            {"name": "狐狸屋", "local": "きつねや", "price": "¥1,000"},
                            {"name": "筑地菅野", "local": "つきじかんの", "price": "¥2,000"},
                        ],
                    }
                ],
            }
        ],
    }


class TestTimeClockAndGate(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.test_dir = Path(tempfile.mkdtemp(prefix="time-gate-test-", dir=CACHE_ROOT))

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_airports_asset_coverage_validity_and_size(self):
        self.assertTrue(AIRPORTS_FILE.is_file())
        raw_bytes = AIRPORTS_FILE.read_bytes()
        self.assertLess(len(raw_bytes), 450 * 1024, "airports.min.json must be < 450 KiB uncompressed")

        meta = airports_meta()
        self.assertTrue(meta.get("license"))
        self.assertTrue(meta.get("sources"))

        airports = load_airports()
        self.assertGreaterEqual(len(airports), 250)
        for code in ("PVG", "PEK", "PKX", "HND", "NRT", "KIX", "ICN", "SIN", "LHR", "CDG", "FRA", "JFK", "LAX", "SYD"):
            ap = lookup_airport(code.lower())
            self.assertIsNotNone(ap, f"Missing major airport {code}")
            self.assertIn("tz", ap)
            ZoneInfo(ap["tz"])
            self.assertTrue(-90 <= ap["lat"] <= 90)
            self.assertTrue(-180 <= ap["lon"] <= 180)
        self.assertIsNone(lookup_airport("ZZZ"))
        self.assertIsNone(lookup_airport("_meta"))

    def test_cross_midnight_redeye_and_cross_timezone_clock(self):
        # 1. Cross-midnight red-eye: 23:30 -> next day 01:00 (45m + 15m buffer -> latest 次日 00:00)
        raw = _base_trip()
        raw["days"][0]["stops"] = [
            {
                "stop_id": "s1",
                "name": "羽田航站楼",
                "local": "Haneda T3",
                "start": "23:30",
                "end": "23:55",
                "lat": 35.5494,
                "lon": 139.7798,
            },
            {
                "stop_id": "s2",
                "name": "夜班巴士总站",
                "local": "Night Bus Terminal",
                "start": "01:00+1",
                "end": "01:30+1",
                "lat": 35.6812,
                "lon": 139.7671,
            },
        ]
        raw["days"][0]["route_legs"] = [
            {
                "from": "s1",
                "to": "s2",
                "mode": "bus",
                "arrive_by": "01:00+1",
                "anchor_label": "深夜接驳末班",
                "anchor_kind": "booked",
                "duration_min": 45,
                "buffer_min": 15,
                "basis": "机场深夜巴士官方时刻",
            }
        ]
        trip = normalize_trip(raw)
        rep = validate_trip(trip)
        self.assertTrue(rep.ok, rep.errors)
        pages = atlas_pages_for(trip["days"][0])
        legs = build_legs(trip["days"][0], pages[0], 1, region="Japan")
        self.assertEqual(legs[0]["deadline"]["status"], "calculated")
        self.assertEqual(legs[0]["deadline"]["latest"], "次日 00:00")
        self.assertEqual(legs[0]["deadline"]["arrive_by"], "次日 01:00")

        # 2. Cross-midnight booked conflict: stop starts 23:30, arrive_by 00:20+1 minus 60m = 23:20 < 23:30 -> ERROR
        raw_bad = json.loads(json.dumps(raw))
        raw_bad["days"][0]["route_legs"][0]["arrive_by"] = "00:20+1"
        rep_bad = validate_trip(normalize_trip(raw_bad))
        self.assertFalse(rep_bad.ok)
        self.assertTrue(any(e.code == "HARD_DEADLINE_CONFLICT" for e in rep_bad.errors))

        # 3. Cross-timezone red-eye flight via IATA lookup (PVG Asia/Shanghai -> HND Asia/Tokyo)
        flt = {
            "flight_id": "flt-pvg-hnd",
            "carrier": "9C",
            "flight_no": "9C8515",
            "dep_iata": "PVG",
            "arr_iata": "HND",
            "dep_local": "2027-04-09T21:00",
            "arr_local": "2027-04-10T01:00",
            "status": "booked",
        }
        ev = evaluate_flight(flt)
        self.assertTrue(ev["ok"], ev["errors"])
        self.assertEqual(ev["duration_min"], 180)  # 21:00+08 (=13:00Z) -> 01:00+09 (=16:00Z) = 180m
        self.assertTrue(ev["cross_midnight"])
        self.assertEqual(ev["dep"].tz_name, "Asia/Shanghai")
        self.assertEqual(ev["arr"].tz_name, "Asia/Tokyo")

    def test_dst_spring_gap_error_and_autumn_fold_disambiguation(self):
        # Spring forward gap in America/New_York: 2026-03-08 02:30 does not exist -> ERROR
        gap_res = parse_local_datetime("2026-03-08T02:30", "America/New_York")
        self.assertEqual(gap_res.status, "dst_gap")
        self.assertEqual(gap_res.error_code, "DST_SPRING_GAP")

        raw_gap = _base_trip()
        raw_gap["region"] = "USA"
        raw_gap["days"][0]["date"] = "2026-03-08"
        raw_gap["days"][0]["city"] = "纽约"
        raw_gap["days"][0]["zone"] = "America/New_York"
        raw_gap["days"][0]["stops"][0]["start"] = "01:00"
        raw_gap["days"][0]["stops"][0]["end"] = "01:30"
        raw_gap["days"][0]["stops"][1]["start"] = "03:30"
        raw_gap["days"][0]["stops"][1]["end"] = "04:30"
        raw_gap["days"][0]["route_legs"][0]["arrive_by"] = "02:30"
        rep_gap = validate_trip(normalize_trip(raw_gap))
        self.assertFalse(rep_gap.ok)
        self.assertTrue(any(e.code == "DST_SPRING_GAP" for e in rep_gap.errors))

        # Autumn fall-back fold in America/New_York: 2026-11-01 01:30 occurs twice!
        fold_amb = parse_local_datetime("2026-11-01T01:30", "America/New_York")
        self.assertEqual(fold_amb.status, "dst_fold_ambiguous")
        self.assertEqual(fold_amb.error_code, "DST_FOLD_AMBIGUOUS")

        raw_fold = _base_trip()
        raw_fold["region"] = "USA"
        raw_fold["days"][0]["date"] = "2026-11-01"
        raw_fold["days"][0]["city"] = "纽约"
        raw_fold["days"][0]["zone"] = "America/New_York"
        raw_fold["days"][0]["stops"][0]["start"] = "00:10"
        raw_fold["days"][0]["stops"][0]["end"] = "00:40"
        raw_fold["days"][0]["stops"][1]["start"] = "01:30"
        raw_fold["days"][0]["stops"][1]["end"] = "02:30"
        raw_fold["days"][0]["route_legs"][0]["arrive_by"] = "01:30"
        trip_fold = normalize_trip(raw_fold)
        dl_amb = compute_leg_deadline(
            trip_fold["days"][0]["route_legs"][0],
            trip_fold["days"][0],
            ("纽约", "纽约"),
            (trip_fold["days"][0]["stops"][0], trip_fold["days"][0]["stops"][1]),
            "walk",
        )
        self.assertEqual(dl_amb["status"], "insufficient")
        self.assertEqual(dl_amb["error_code"], "DST_FOLD_AMBIGUOUS")
        rep_fold = validate_trip(trip_fold)
        self.assertTrue(any(w.code == "DST_FOLD_AMBIGUOUS" for w in rep_fold.warnings))

        # Explicit UTC offsets disambiguate the autumn fold cleanly (EDT -04:00 vs EST -05:00 differ by 1h)
        fold_edt = parse_local_datetime("2026-11-01T01:30-04:00", "America/New_York")
        fold_est = parse_local_datetime("2026-11-01T01:30-05:00", "America/New_York")
        self.assertTrue(fold_edt.ok and fold_est.ok)
        self.assertEqual((fold_est.utc_dt - fold_edt.utc_dt).total_seconds(), 3600)

        raw_fold["days"][0]["stops"][1]["start_offset"] = "-04:00"
        raw_fold["days"][0]["route_legs"][0]["arrive_offset"] = "-04:00"
        trip_disamb = normalize_trip(raw_fold)
        dl_ok = compute_leg_deadline(
            trip_disamb["days"][0]["route_legs"][0],
            trip_disamb["days"][0],
            ("纽约", "纽约"),
            (trip_disamb["days"][0]["stops"][0], trip_disamb["days"][0]["stops"][1]),
            "walk",
        )
        self.assertEqual(dl_ok["status"], "calculated")
        self.assertEqual(dl_ok["latest"], "01:13")
        rep_disamb = validate_trip(trip_disamb)
        self.assertTrue(rep_disamb.ok)
        self.assertFalse(any(w.code == "DST_FOLD_AMBIGUOUS" for w in rep_disamb.warnings))

    def test_min_dwell_hard_conflict_and_soft_target_preservation(self):
        # 1. Existing minimal _base_trip() soft target 09:30 vs 09:23 (no hard_end/min_dwell) -> PASS + 0 WARN + latest="09:23"
        base = normalize_trip(_base_trip())
        rep_base = validate_trip(base)
        self.assertTrue(rep_base.ok, rep_base.errors)
        self.assertEqual(len(rep_base.warnings), 0, rep_base.warnings)
        legs_base = build_legs(base["days"][0], atlas_pages_for(base["days"][0])[0], 1, region="Japan")
        self.assertEqual(legs_base[0]["deadline"]["latest"], "09:23")

        # 2. Soft target against required dwell/hard_end (09:30 vs 09:23) -> PASS + WARN + latest="09:23"
        soft_hard = _base_trip()
        soft_hard["days"][0]["stops"][0]["hard_end"] = True
        trip_soft = normalize_trip(soft_hard)
        rep_soft = validate_trip(trip_soft)
        self.assertTrue(rep_soft.ok, rep_soft.errors)
        self.assertTrue(any(w.code == "SOFT_DEADLINE_CONFLICT" for w in rep_soft.warnings))
        legs_soft = build_legs(trip_soft["days"][0], atlas_pages_for(trip_soft["days"][0])[0], 1, region="Japan")
        self.assertEqual(legs_soft[0]["deadline"]["latest"], "09:23")

        # 3. Hard min_dwell_min conflict (08:45 + 60m = 09:45 vs booked latest 09:23) -> ERROR
        hard_dwell = _base_trip()
        hard_dwell["days"][0]["stops"][0]["start"] = "08:45"
        hard_dwell["days"][0]["stops"][0]["end"] = "09:45"
        hard_dwell["days"][0]["stops"][0]["min_dwell_min"] = 60
        hard_dwell["days"][0]["route_legs"][0]["anchor_kind"] = "booked"
        rep_hard = validate_trip(normalize_trip(hard_dwell))
        self.assertFalse(rep_hard.ok)
        self.assertTrue(any(e.code == "HARD_DEADLINE_CONFLICT" for e in rep_hard.errors))

    def test_validator_leg_ref_conflict_flights_and_assumptions_expiry(self):
        # Disagreement between from_stop_id and 1-based from -> ERROR
        bad_ref = _base_trip()
        bad_ref["days"][0]["route_legs"][0] = {
            "from_stop_id": "tsukiji",
            "from": 2,
            "to_stop_id": "hamarikyu",
            "to": 2,
            "mode": "walk",
        }
        rep_ref = validate_trip(normalize_trip(bad_ref))
        self.assertFalse(rep_ref.ok)
        self.assertTrue(any(e.code == "LEG_REF_CONFLICT" for e in rep_ref.errors))

        # Assumptions valid_until expiry WARN (with deterministic as_of)
        exp = _base_trip()
        exp["assumptions"] = [
            {"item": "羽田单轨时刻", "valid_until": "2026-11-01", "status": "已核实"},
            {"item": "签证政策", "valid_until": "2027-05-06", "status": "已核实"},
        ]
        rep_exp = validate_trip(normalize_trip(exp), as_of=date(2026, 12, 1))
        self.assertTrue(rep_exp.ok)
        expired_warns = [w for w in rep_exp.warnings if w.code == "ASSUMPTION_EXPIRED"]
        self.assertEqual(len(expired_warns), 1)
        self.assertIn("羽田单轨时刻", expired_warns[0].message)

        # Invalid flight IATA -> ERROR
        bad_flt = _base_trip()
        bad_flt["flights"] = [
            {"flight_id": "f1", "dep_iata": "INVALID", "arr_iata": "HND", "dep_local": "2027-04-09T21:00", "arr_local": "2027-04-10T01:00"}
        ]
        rep_flt = validate_trip(normalize_trip(bad_flt))
        self.assertFalse(rep_flt.ok)
        self.assertTrue(any(e.code == "INVALID_FLIGHT_IATA" for e in rep_flt.errors))

    def test_tbd_dates_skipped_in_ics_and_no_hard_deadline_errors(self):
        raw = _base_trip()
        raw["trip_id"] = "trp_tbd12345"
        raw["checklist"] = [{"due": "TBD", "priority": "P0", "task": "待定日期任务"}]
        raw["days"][0]["date"] = "TBD"
        raw["days"][0]["stops"][0]["min_dwell_min"] = 120
        raw["days"][0]["route_legs"][0]["anchor_kind"] = "booked"
        trip = normalize_trip(raw)

        rep = validate_trip(trip)
        self.assertTrue(rep.ok, f"TBD date must not produce hard deadline errors: {rep.errors}")
        self.assertFalse(any(e.code == "HARD_DEADLINE_CONFLICT" for e in rep.errors))

        dl = compute_leg_deadline(
            trip["days"][0]["route_legs"][0],
            trip["days"][0],
            ("东京", "东京"),
            (trip["days"][0]["stops"][0], trip["days"][0]["stops"][1]),
            "walk",
        )
        self.assertTrue(dl["is_tbd_date"])
        self.assertEqual(dl["latest_iso"], "")

        ics_path = export_ics(trip, self.test_dir / "tbd.ics")
        ics_txt = ics_path.read_text(encoding="utf-8")
        self.assertNotIn("BEGIN:VEVENT", ics_txt)
        self.assertNotIn("20260101", ics_txt)

    def test_ics_deterministic_uids_tzid_and_cross_day(self):
        raw = _base_trip()
        raw["trip_id"] = "trp_a1b2c3d4"
        raw["flights"] = [
            {
                "flight_id": "flt-01",
                "carrier": "9C",
                "flight_no": "9C8515",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-09T21:00",
                "arr_local": "2027-04-10T01:00",
                "free_cancel_until": "2027-04-01",
                "status": "booked",
            }
        ]
        raw["days"][0]["stops"].append({
            "stop_id": "redeye-check",
            "name": "羽田红眼值机",
            "local": "Haneda T3 Check-in",
            "start": "23:30",
            "end": "01:00+1",
            "deadline": "01:00 截载",
            "lat": 35.5494,
            "lon": 139.7798,
        })
        trip = normalize_trip(raw)

        from datetime import datetime as _dt, timezone as _tz
        from unittest import mock as _mock
        import extras_export as _ee

        class _StepDateTime(_dt):
            _ticks = iter([_dt(2027, 4, 1, 10, 0, 0, tzinfo=_tz.utc), _dt(2027, 4, 1, 10, 0, 2, tzinfo=_tz.utc)])

            @classmethod
            def now(cls, tz=None):
                nxt = next(cls._ticks, _dt(2027, 4, 1, 10, 0, 4, tzinfo=_tz.utc))
                return nxt.astimezone(tz) if tz is not None else nxt.replace(tzinfo=None)

        with _mock.patch.object(_ee, "datetime", _StepDateTime):
            ics1 = export_ics(trip, self.test_dir / "run1.ics").read_text(encoding="utf-8")
            ics2 = export_ics(trip, self.test_dir / "run2.ics").read_text(encoding="utf-8")

        uids1 = re.findall(r"^UID:(.+)$", ics1, re.M)
        uids2 = re.findall(r"^UID:(.+)$", ics2, re.M)
        self.assertGreaterEqual(len(uids1), 4)
        self.assertEqual(uids1, uids2)
        from stop_policy import safe_public_entity_token

        self.assertIn("trp_a1b2c3d4:chk-visa:due@travel.local", uids1)
        self.assertIn("trp_a1b2c3d4:flt-01:flight@travel.local", uids1)
        # Custom non-internal slugs map deterministically to opaque tokens (no external ID leakage)
        self.assertIn(f"trp_a1b2c3d4:{safe_public_entity_token('trp_a1b2c3d4', 'hamarikyu')}:stop@travel.local", uids1)
        self.assertIn(f"trp_a1b2c3d4:{safe_public_entity_token('trp_a1b2c3d4', 'redeye-check')}:stop@travel.local", uids1)

        # Verify VALUE=DATE, IANA TZID, and cross-day DTEND
        self.assertIn("DTSTART;VALUE=DATE:20261130", ics1)
        self.assertIn("DTSTART;TZID=Asia/Shanghai:20270409T210000", ics1)
        self.assertIn("DTEND;TZID=Asia/Tokyo:20270410T010000", ics1)
        self.assertIn("DTSTART;TZID=Asia/Tokyo:20270410T233000", ics1)
        self.assertIn("DTEND;TZID=Asia/Tokyo:20270411T010000", ics1)

        # Fallback UIDs when trip_id is absent remain deterministic
        raw_no_id = _base_trip()
        t_no_id = normalize_trip(raw_no_id)
        u_a = re.findall(r"^UID:(.+)$", export_ics(t_no_id, self.test_dir / "n1.ics").read_text(encoding="utf-8"), re.M)
        u_b = re.findall(r"^UID:(.+)$", export_ics(t_no_id, self.test_dir / "n2.ics").read_text(encoding="utf-8"), re.M)
        self.assertEqual(u_a, u_b)
        self.assertTrue(all(u.endswith("@travel.local") for u in u_a))

    def test_xlsx_formula_injection_safety(self):
        import openpyxl

        raw = _base_trip()
        raw["budget"]["scope"] = "@SUM(1+1)"
        raw["budget"]["items"] = [
            {"category": "=CMD|' /C calc'!A0", "amount": 100, "note": "+1+1"},
            {"category": "-2+3", "amount": 250, "note": "=HYPERLINK(\"http://evil\",\"click\")"},
        ]
        raw["checklist"] = [{"due": "2026-11-30", "priority": "P0", "task": "=1+1", "note": "-bad"}]
        raw["days"][0]["stops"][0]["name"] = "+恶意站点"
        raw["days"][0]["stops"][0]["action"] = "@EXEC()"

        xlsx_path = export_xlsx(normalize_trip(raw), self.test_dir / "safe.xlsx")
        wb = openpyxl.load_workbook(xlsx_path, data_only=False)

        ws_b = wb["预算明细"]
        self.assertEqual(ws_b["A2"].data_type, "s")
        self.assertEqual(ws_b["A2"].value, "'=CMD|' /C calc'!A0")
        self.assertEqual(ws_b["D2"].value, "'+1+1")
        self.assertEqual(ws_b["A3"].value, "'-2+3")
        self.assertEqual(ws_b["D3"].data_type, "s")
        self.assertTrue(str(ws_b["D3"].value).startswith("'="))
        self.assertEqual(ws_b["D4"].value, "'@SUM(1+1)")
        # Generator-computed SUM formulas MUST remain intact
        self.assertEqual(ws_b["B4"].data_type, "f")
        self.assertEqual(ws_b["B4"].value, "=SUM(B2:B3)")
        self.assertEqual(ws_b["C4"].data_type, "f")
        self.assertEqual(ws_b["C4"].value, "=SUM(C2:C3)")

        ws_c = wb["行前清单"]
        self.assertEqual(ws_c["C2"].data_type, "s")
        self.assertEqual(ws_c["C2"].value, "'=1+1")
        self.assertEqual(ws_c["E2"].value, "'-bad")

        ws_s = wb["每日站点"]
        self.assertEqual(ws_s["E2"].value, "'+恶意站点")
        self.assertEqual(ws_s["G2"].value, "'@EXEC()")

    def test_migrate_trip_ids_double_run_idempotent_on_legacy_gcj02(self):
        legacy = {
            "title": "成都两日旧版GCJ02测试",
            "revision": "2027-04-01 旧版初稿",
            "region": "China",
            "coord_system": "gcj02",
            "stays": [{"name": "春熙路青旅", "nights": ["2027-04-10"]}],
            "bookings": [{"name": "大熊猫基地门票", "when": "12/05 08:00"}],
            "shopping": [
                {"area": "春熙路", "items": [{"name": "张飞牛肉", "local": "张飞牛肉"}]}
            ],
            "days": [
                {
                    "date": "2027-04-10",
                    "city": "成都",
                    "zone": "Asia/Shanghai",
                    "stops": [
                        {"name": "春熙路", "local": "Chunxi Rd", "start": "09:00", "end": "10:00", "lat": 30.656212, "lon": 104.081523},
                        {"name": "宽窄巷子", "local": "Kuanzhai Alley", "start": "10:30", "end": "12:00", "lat": 30.663511, "lon": 104.053188},
                    ],
                    "route_legs": [{"from": 1, "to": 2, "mode": "metro"}],
                    "meals": [
                        {"meal": "午餐", "time": "12:00–13:00", "picks": [{"name": "陈麻婆豆腐", "local": "Chen Mapo"}]}
                    ],
                }
            ],
        }
        legacy_path = self.test_dir / "行程.json"
        orig_text = json.dumps(legacy, ensure_ascii=False, indent=2)
        legacy_path.write_text(orig_text, encoding="utf-8")

        # 0. dry_run must NOT modify file on disk
        dry = migrate_trip_ids(legacy_path, dry_run=True, allow_cache=True)
        self.assertTrue(dry["changed"])
        self.assertEqual(legacy_path.read_text(encoding="utf-8"), orig_text)
        self.assertFalse((self.test_dir / ".trip.lock").exists())

        # 1. First real apply
        res1 = migrate_trip_ids(legacy_path, dry_run=False, allow_cache=True)
        self.assertTrue(res1["changed"])
        self.assertEqual(res1["schema_version"], 3)
        self.assertEqual(res1["data_revision"], 1)
        self.assertTrue(res1["trip_id"].startswith("trp_"))
        self.assertEqual(res1["trip_id"], dry["trip_id"])
        # OS-level lock file stays in place (gitignored fixed inode) and is immediately re-acquirable
        from schema_model import trip_write_lock
        with trip_write_lock(self.test_dir, timeout=0.5):
            pass
        text_after_1 = legacy_path.read_text(encoding="utf-8")
        data1 = json.loads(text_after_1)

        # Raw GCJ-02 coords & Chinese string revision MUST remain untouched!
        self.assertEqual(data1["revision"], "2027-04-01 旧版初稿")
        self.assertEqual(data1["coord_system"], "gcj02")
        self.assertEqual(data1["days"][0]["stops"][0]["lat"], 30.656212)
        self.assertEqual(data1["days"][0]["stops"][0]["lon"], 104.081523)
        self.assertEqual(data1["days"][0]["stops"][1]["lat"], 30.663511)
        self.assertEqual(data1["days"][0]["stops"][1]["lon"], 104.053188)
        self.assertEqual(data1["days"][0]["route_legs"][0]["from_stop_id"], "d1-s01")
        self.assertEqual(data1["days"][0]["route_legs"][0]["to_stop_id"], "d1-s02")
        self.assertEqual(data1["days"][0]["meals"][0]["meal_id"], "d1-m01")
        self.assertEqual(data1["days"][0]["meals"][0]["picks"][0]["cand_id"], "d1-m01-p01")
        self.assertEqual(data1["legacy_key_map"]["old_title_prefix"], "成都两日旧版GCJ02测试")
        self.assertEqual(data1["legacy_key_map"]["stops"]["d1-s01"], "d1-s01")

        # 2. Second consecutive apply -> 100% idempotent (changed=False, identical bytes/coords/IDs/leg refs)
        res2 = migrate_trip_ids(legacy_path, dry_run=False, allow_cache=True)
        self.assertFalse(res2["changed"])
        self.assertEqual(res2["trip_id"], res1["trip_id"])
        self.assertEqual(res2["data_revision"], 1)
        self.assertEqual(res2["base_sha256"], res2["result_sha256"])
        self.assertEqual(legacy_path.read_text(encoding="utf-8"), text_after_1)

        # 3. normalize_trip remains pure read-only (converts GCJ-02 to WGS-84 in memory only)
        norm = normalize_trip(data1)
        self.assertNotAlmostEqual(norm["days"][0]["stops"][0]["lat"], 30.656212, places=4)
        self.assertEqual(json.loads(legacy_path.read_text(encoding="utf-8"))["days"][0]["stops"][0]["lat"], 30.656212)

    def test_gate_3role_receipt_options_flights_manifest_and_verify_receipt(self):
        raw = _base_trip()
        raw["trip_id"] = "trp_gate1234"
        raw["flights"] = [
            {
                "flight_id": "flt-1",
                "carrier": "9C",
                "flight_no": "9C8515",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-09T21:00",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T01:00",
                "arr_tz": "Asia/Tokyo",
                "free_cancel_until": "2027-04-01",
                "status": "booked",
                "quote_price": 850,
                "fetched_at": "2026-11-20T10:00:00Z",
                "eta_local": "2027-04-10T01:00",
                "actual_spend": 0,
            }
        ]
        alt_days = json.loads(json.dumps(raw["days"]))
        alt_days[0]["stops"][1]["name"] = "东京室内博物馆（雨天B方案）"
        raw["options"] = [
            {"option_id": "opt-rain", "name": "雨天备选B", "tradeoff": "改全室内", "days": alt_days},
        ]
        trip = normalize_trip(raw)

        f_pdf = self.test_dir / "初稿" / "方案.pdf"
        f_png = self.test_dir / "初稿" / "总路线图.png"
        f_map = self.test_dir / "初稿" / "路线互动图.html"
        f_pdf.parent.mkdir(parents=True, exist_ok=True)
        for p in (f_pdf, f_png, f_map):
            p.write_bytes(b"v1-stub")

        # Missing interactive_map_html must be rejected by default 3-role gate
        record_draft_receipt(self.test_dir, trip, {"proposal_pdf": f_pdf, "overview_png": f_png})
        ok_2role, msg_2role, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok_2role)
        self.assertIn("interactive_map_html", msg_2role)

        # Full 3-role receipt passes and stores digest_version=3 + reviewed options
        r_path = record_draft_receipt(
            self.test_dir,
            trip,
            {"proposal_pdf": f_pdf, "overview_png": f_png, "interactive_map_html": f_map},
        )
        r_data = json.loads(r_path.read_text(encoding="utf-8"))
        self.assertEqual(r_data["digest_version"], DIGEST_VERSION)
        self.assertEqual(r_data["options"][0]["option_id"], "opt-rain")
        ok3, _, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertTrue(ok3)

        # Volatile flight fields (quote_price / fetched_at / eta_local / actual_spend) MUST NOT invalidate approval
        vol = json.loads(json.dumps(raw))
        vol["flights"][0]["quote_price"] = 999
        vol["flights"][0]["fetched_at"] = "2026-11-29T12:00:00Z"
        vol["flights"][0]["eta_local"] = "2027-04-10T01:45"
        vol["flights"][0]["actual_spend"] = 850
        self.assertEqual(plan_digest(normalize_trip(vol)), plan_digest(trip))
        ok_vol, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(vol))
        self.assertTrue(ok_vol)

        # Decision flight field mutation (flight_no / dep_local / status) MUST invalidate approval
        mut_flt = json.loads(json.dumps(raw))
        mut_flt["flights"][0]["flight_no"] = "MU537"
        self.assertNotEqual(plan_digest(normalize_trip(mut_flt)), plan_digest(trip))
        ok_mut, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(mut_flt))
        self.assertFalse(ok_mut)

        # Switching to unchanged reviewed V1 option preserves approval!
        sw = json.loads(json.dumps(raw))
        sw["days"] = alt_days
        ok_sw, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(sw), selected_option="opt-rain")
        self.assertTrue(ok_sw)

        # Mutating that reviewed option's content invalidates approval!
        sw_mod = json.loads(json.dumps(sw))
        sw_mod["options"][0]["tradeoff"] = "暗中篡改了选项内容"
        ok_sw_mod, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(sw_mod), selected_option="opt-rain")
        self.assertFalse(ok_sw_mod)

        # Build Manifest + 1-byte tamper detection + sanitized Verify Receipt
        (self.test_dir / "trip.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text("<html><body>hello handbook</body></html>", encoding="utf-8")

        m_path = record_build_manifest(self.test_dir, trip, variant="full", files={"handbook_html": html_path})
        m_ok, _, m_det = verify_build_manifest_match(m_path, html_path)
        self.assertTrue(m_ok, m_det)

        # Write sanitized verify receipt with noisy absolute paths & URLs in raw summary
        _tabs6_tg = ["overview", "day-1", "day-2", "map-view", "shopping", "prep"]
        noisy_summary = {
            "ok": True,
            "target": str(html_path),
            "checks": {
                "viewportSweep": {
                    "total": 24,
                    "passed": 24,
                    "widthsTested": [360, 390, 412, 1440],
                    "tabCount": 6,
                    "tabIds": _tabs6_tg,
                    "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in _tabs6_tg],
                },
                "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 240, "itemCount": 2},
                "navFromCurrentLocation": {
                    "stopCardCount": 2,
                    "stopPrimaryLinkCount": 2,
                    "badOrigin": [],
                    "badMissingOrEmpty": [],
                    "hotspotModalLive": {"open": True, "href": "https://www.google.com/maps/dir/?api=1&destination=35,139", "matchesTarget": True},
                },
                "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                "darkModeToggle": "dark",
                "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
            },
            "failures": [],
        }
        v_path = record_verify_receipt(self.test_dir, m_path, html_path, True, noisy_summary)
        v_text = v_path.read_text(encoding="utf-8")
        v_data = json.loads(v_text)
        self.assertTrue(v_data["ok"])
        self.assertTrue(v_data["manifest_matched"])
        self.assertEqual(v_data["summary"]["counts"]["viewport_passed"], 24)
        self.assertEqual(v_data["summary"]["check_codes"]["viewport_sweep"], "PASS")
        self.assertNotIn(str(self.test_dir), v_text)
        self.assertNotIn(":\\", v_text)
        self.assertNotIn("https://", v_text)
        self.assertNotIn("http://", v_text)

        # Flip 1 byte of HTML -> Build Manifest MUST detect tamper!
        html_path.write_text("<html><body>hello handbooX</body></html>", encoding="utf-8")
        m_ok2, m_msg2, _ = verify_build_manifest_match(m_path, html_path)
        self.assertFalse(m_ok2)
        self.assertIn("SHA-256", m_msg2)

    def test_handbook_trip_id_localstorage_migration_survives_rename_and_reorder(self):
        raw = _base_trip()
        raw["title"] = "旧标题东京两日游"
        trip_path = self.test_dir / "trip.json"
        trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        mig = migrate_trip_ids(trip_path, dry_run=False, allow_cache=True)
        migrated = json.loads(trip_path.read_text(encoding="utf-8"))

        # Now RENAME title, REORDER stops, and REORDER meal picks!
        migrated["title"] = "重命名后的全新东京行程"
        migrated["days"][0]["stops"].reverse()
        migrated["days"][0]["meals"][0]["picks"].reverse()
        migrated["days"][0]["route_legs"] = []  # avoid reversed leg order in this UI test

        trip = normalize_trip(migrated)
        html = render_handbook(trip, {"palette": trip["_palette"], "art": lambda _: ""})
        self.assertIn(f"travel-chk-{mig['trip_id']}", html)

        node_exe = shutil.which("node")
        pw_core_dir = (Path(__file__).resolve().parents[4] / "node_modules" / "playwright-core").resolve().as_posix()
        if not node_exe or not (Path(__file__).resolve().parents[4] / "node_modules" / "playwright-core").exists():
            return
        html_path = self.test_dir / "migrated_handbook.html"
        html_path.write_text(html, encoding="utf-8")
        old_base = migrated["legacy_key_map"]["old_storage_key"]
        new_base = f"travel-chk-{mig['trip_id']}"

        js = (
            f'const {{ chromium }} = require({json.dumps(pw_core_dir)});\n'
            r"""const fs = require("node:fs");
const { pathToFileURL } = require("node:url");
function findChrome() {
  const cands = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].filter(Boolean);
  return cands.find(p => fs.existsSync(p));
}
(async () => {
  const exe = findChrome();
  const browser = await chromium.launch({
    ...(exe ? { executablePath: exe } : {}),
    headless: true,
    args: ["--no-sandbox"],
  });
  const url = pathToFileURL(process.argv[1]).href;
  const oldBase = process.argv[2];
  const newBase = process.argv[3];
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await page.route(/^https?:\/\//i, r => r.abort());
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  // Pre-seed legacy localStorage before script runs
  await page.addInitScript(({ ob }) => {
    if (!window.__seeded) {
      localStorage.setItem(ob + "-stops", JSON.stringify({ "d1-s01": true }));
      localStorage.setItem(ob + "-meals", JSON.stringify({ "d1-m01": 0 }));
      localStorage.setItem(ob + "-theme", "dark");
      window.__seeded = true;
    }
  }, { ob: oldBase });
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.click('.nav-pill[data-view="day-1"]');
  await page.waitForTimeout(150);
  const res = await page.evaluate((nb) => {
    const tsukiji = document.querySelector('.tl-item[data-stop-id="tsukiji"]');
    const hamarikyu = document.querySelector('.tl-item[data-stop-id="hamarikyu"]');
    const chosenRow = document.querySelector('#meal-d1-1 .meal-pick-row.is-chosen');
    return {
      theme: document.documentElement.getAttribute("data-theme"),
      tsukijiVisited: Boolean(tsukiji && tsukiji.classList.contains("visited")),
      hamarikyuVisited: Boolean(hamarikyu && hamarikyu.classList.contains("visited")),
      chosenPickName: chosenRow ? chosenRow.dataset.pickName : "",
      newStopsRaw: localStorage.getItem(nb + "-stops"),
      newMealsRaw: localStorage.getItem(nb + "-meals"),
    };
  }, newBase);
  console.log(JSON.stringify({ errors, res }));
  await browser.close();
})();
""")
        pr = subprocess.run([node_exe, "-e", js, str(html_path), old_base, new_base], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(pr.returncode, 0, pr.stderr + pr.stdout)
        out = json.loads(pr.stdout.strip().splitlines()[-1])
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["res"]["theme"], "dark")
        # Tsukiji was originally d1-s01; after reversing stops it is now #2 in DOM, yet STILL checked!
        self.assertTrue(out["res"]["tsukijiVisited"])
        self.assertFalse(out["res"]["hamarikyuVisited"])
        # 狐狸屋 was originally pick 0; after reversing picks it is now index 1, yet STILL chosen via cand_id!
        self.assertEqual(out["res"]["chosenPickName"], "狐狸屋")


if __name__ == "__main__":
    unittest.main()
