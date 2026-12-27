"""v5.1 Hardening & Dual-Repo Regression Tests.

Covers:
  - Draft 2020-12 JSON Schema conformance across all 3 demo trips
  - EN demo data integrity + HTML-safe i18n (zero CJK UI chrome leaks, zero user-data corruption)
  - Canonical StopPolicy consistency across all modules (`optional: false` vs `status: "Optional"`)
  - DIGEST_VERSION=4 (`bypass_legs`, effective optionality) + verified v3->v4 receipt upgrade
  - 3-state verify applicability (`NA` allowed ONLY when trip truly lacks multi-pick meals / >=2 day1 items)
  - Validator empty-days stats + `DEADLINE_AFTER_FLIGHT_DEP`
  - `route_advice` ISO date selection + `recap` cross-currency 3-state `budget_status`
  - `extras_export` canceled exclusion + `bookings[].action_by` + `budget.breakdown`
  - `calendar_sync` boundary/symlink guard on fallback ICS
  - `handbook_media` fail-closed missing Leaflet (no CDN fallback) + strict SHA-256 CSP
  - CLI: `final --out <draft>` rejection, `final --html-only` zero-Node path, `--layout portable`,
    `offers --filter-currency`, `init`, `status`, `inspect`, `serve --once`, and `pockettrip` entry point.
"""
from __future__ import annotations

import copy
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import urlopen
import uuid

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
TEMPLATES_DIR = Path(__file__).resolve().parents[4] / "templates"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from boundary import CACHE_ROOT, PROJECT_ROOT, TRIPS_ROOT  # noqa: E402
from extras_export import export_ics, export_xlsx  # noqa: E402
from gate import (  # noqa: E402
    DIGEST_VERSION,
    V3_DIGEST_VERSION,
    build_manifest_path,
    check_v3_upgrade,
    file_sha256,
    legacy_build_input_digest_v2,
    legacy_plan_digest_v3,
    plan_digest,
    receipt_path,
    record_build_manifest,
    record_draft_receipt,
    record_verify_receipt_checked,
    verify_draft_receipt,
    verify_receipt_path,
)
from handbook import render_handbook  # noqa: E402
from handbook_i18n import localize_handbook_html  # noqa: E402
from recap import build_trip_recap  # noqa: E402
from route_advice import advise_route  # noqa: E402
from schema_model import load_trip_with_context, normalize_trip  # noqa: E402
from stop_policy import evaluate_stop_policy, is_cancelled_status, is_optional_stop, normalize_budget_items  # noqa: E402
from validator import validate_trip  # noqa: E402


CLI_SCRIPT = str(SCRIPTS_DIR / "travel_cli.py")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


class _VisibleUiTextExtractor(HTMLParser):
    """Extract visible text outside <script>, <style>, and translate='no' elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style") or attr_map.get("translate", "").lower() == "no":
            self._skip_stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        if self._skip_stack and self._skip_stack[-1] == tag.lower():
            self._skip_stack.pop()

    def handle_data(self, data: str) -> None:
        if not self._skip_stack and data.strip():
            self.chunks.append(data.strip())


def _minimal_valid_trip(*, lang: str = "en", output_layout: str = "") -> dict:
    doc = {
        "schema_version": 3,
        "trip_id": "trp_v51minimal",
        "lang": lang,
        "title": "Kyoto 1-Day Starter",
        "destination": "Kyoto",
        "region": "overseas",
        "revision": "2027-04-01 · Draft V1",
        "art_tier": "fast",
        "budget": {
            "currency": "USD",
            "range": "80–120",
            "scope": "Solo",
            "breakdown": [{"label": "Transit", "amount": "20 USD"}],
        },
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Kyoto",
                "zone": "Asia/Tokyo",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "Fushimi Inari",
                        "local": "伏見稲荷大社",
                        "start": "08:00",
                        "end": "10:00",
                        "lat": 34.96714,
                        "lon": 135.77267,
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "Kiyomizu-dera",
                        "local": "清水寺",
                        "start": "11:00",
                        "end": "13:00",
                        "lat": 34.99486,
                        "lon": 135.78505,
                    },
                ],
                "route_legs": [
                    {"from": 1, "to": 2, "from_stop_id": "d1-s01", "to_stop_id": "d1-s02", "mode": "Train", "duration_min": [15, 20], "buffer_min": 5}
                ],
            }
        ],
        "sources": [{"topic": "Hours", "source": "Official site", "checked": "2027-04-01"}],
        "emergency": {"police": "110", "ambulance": "119"},
    }
    if output_layout:
        doc["output_layout"] = output_layout
    return doc


class TestV51Hardening(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = CACHE_ROOT / f"test-v51-{uuid.uuid4().hex[:10]}"
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.trip_path = self.test_dir / "trip.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _run_cli(self, *args: str, expect: int = 0) -> tuple[int, str, str]:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", CLI_SCRIPT, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if expect is not None:
            self.assertEqual(
                proc.returncode,
                expect,
                f"CLI {args} expected rc={expect}, got {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
        return proc.returncode, proc.stdout, proc.stderr

    # 1. Draft 2020-12 JSON Schema conformance across all 3 demo trips
    def test_draft202012_schema_validates_all_demos(self) -> None:
        import jsonschema

        schema = json.loads((TEMPLATES_DIR / "trip.schema.json").read_text(encoding="utf-8-sig"))
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)

        for slug in ("demo-tokyo-yokohama-4d", "demo-tokyo-yokohama-4d-en", "demo-minimal-1d"):
            tpath = TRIPS_ROOT / slug / "trip.json"
            self.assertTrue(tpath.is_file(), f"missing demo trip: {slug}")
            raw = json.loads(tpath.read_text(encoding="utf-8-sig"))
            errs = list(validator.iter_errors(raw))
            self.assertEqual(errs, [], f"{slug} failed Draft 2020-12 schema: {[e.message for e in errs[:5]]}")
            trip, _, _ = load_trip_with_context(tpath)
            rep = validate_trip(trip, trip_dir=tpath.parent)
            self.assertTrue(rep.ok, f"{slug} validator errors: {[e.message for e in rep.errors]}")

    # 2. EN demo data integrity & HTML-safe i18n (zero CJK UI leaks, zero user-data corruption, strict CSP)
    def test_en_demo_html_safe_i18n_csp_and_user_data_preservation(self) -> None:
        from datetime import date as _date

        en_path = TRIPS_ROOT / "demo-tokyo-yokohama-4d-en" / "trip.json"
        trip, ctx, _ = load_trip_with_context(en_path)
        # Pin deterministic as_of before 2027-05-01 assumption expiry
        rep = validate_trip(trip, trip_dir=en_path.parent, as_of=_date(2027, 4, 1))
        self.assertTrue(rep.ok, [e.message for e in rep.errors])
        self.assertEqual(len(rep.warnings), 0, [w.message for w in rep.warnings])
        # Verify ASSUMPTION_EXPIRED explicitly fires after 2027-05-01
        rep_after = validate_trip(trip, trip_dir=en_path.parent, as_of=_date(2027, 5, 2))
        self.assertTrue(any(w.code == "ASSUMPTION_EXPIRED" for w in rep_after.warnings))

        html = render_handbook(trip, ctx)
        self.assertIn('<meta http-equiv="Content-Security-Policy"', html)
        self.assertIn("script-src 'sha256-", html)
        self.assertIn("<noscript>", html)
        self.assertIn('id="storage-warn-banner"', html)
        self.assertNotIn("tile.openstreetmap.org", html)

        # Verify zero CJK UI chrome leaks outside <script>/<style>/translate="no"
        ext = _VisibleUiTextExtractor()
        ext.feed(html)
        cjk_leaks = [chunk for chunk in ext.chunks if _CJK_RE.search(chunk)]
        self.assertEqual(cjk_leaks, [], f"EN handbook leaked Chinese UI text: {cjk_leaks[:10]}")

        # Verify HTML-safe localizer NEVER corrupts user data inside data-copy, translate="no", or <script>
        probe = (
            '<html lang="zh-CN"><body>'
            '<button data-copy="地图博物馆">地图</button>'
            '<span translate="no">行程总规划</span>'
            '<script>const x = "行程总规划";</script>'
            '</body></html>'
        )
        loc = localize_handbook_html(probe, "en")
        self.assertIn('data-copy="地图博物馆"', loc)
        self.assertIn('<span translate="no">行程总规划</span>', loc)
        self.assertIn('const x = "行程总规划";', loc)
        self.assertIn(">Map</button>", loc)

    # 3. Canonical StopPolicy consistency & hard-lock skip warning
    def test_stop_policy_consistency_and_hard_lock_warning(self) -> None:
        self.assertTrue(is_cancelled_status("canceled"))
        self.assertTrue(is_cancelled_status("Cancelled"))
        self.assertFalse(is_cancelled_status("免费取消至 4/1"))
        self.assertFalse(is_optional_stop({"optional": False, "status": "Optional · 备选"}))
        self.assertTrue(is_optional_stop({"status": "Optional add-on"}))
        pol = evaluate_stop_policy({"optional": True, "booking_ids": ["bk-1"], "deadline": "16:30"})
        self.assertTrue(pol["is_optional"])
        self.assertTrue(pol["requires_skip_warning"])
        self.assertIn("booking_ids", pol["lock_reasons"])
        self.assertEqual(len(normalize_budget_items({"breakdown": [{"label": "A", "amount": "10"}]})), 1)

        # Render handbook with an optional stop carrying a deadline -> data-lock-warn present
        raw = _minimal_valid_trip()
        raw["days"][0]["stops"][1]["optional"] = True
        raw["days"][0]["stops"][1]["deadline"] = "12:30"
        trip = normalize_trip(raw)
        html = render_handbook(trip, {"trip_dir": self.test_dir, "allow_cache": True})
        self.assertIn("data-lock-warn=", html)

    # 4. DIGEST v4 (bypass_legs & effective optionality) + verified v3 -> v4 upgrade
    def test_digest_v4_bypass_legs_optionality_and_v3_upgrade(self) -> None:
        self.assertEqual(DIGEST_VERSION, 4)
        raw = _minimal_valid_trip()
        base = normalize_trip(copy.deepcopy(raw))
        d_base = plan_digest(base)

        # Adding bypass_legs or flipping status="Optional" changes v4 digest (while v3 stayed identical!)
        mut_bp = copy.deepcopy(raw)
        mut_bp["days"][0]["bypass_legs"] = [
            {"from_stop_id": "d1-s01", "to_stop_id": "d1-s02", "skip_stop_ids": ["d1-s02"], "duration_min": 25}
        ]
        t_bp = normalize_trip(mut_bp)
        self.assertEqual(legacy_plan_digest_v3(t_bp), legacy_plan_digest_v3(base))
        self.assertNotEqual(plan_digest(t_bp), d_base)

        mut_opt = copy.deepcopy(raw)
        mut_opt["days"][0]["stops"][1]["status"] = "Optional"
        t_opt = normalize_trip(mut_opt)
        self.assertEqual(legacy_plan_digest_v3(t_opt), legacy_plan_digest_v3(base))
        self.assertNotEqual(plan_digest(t_opt), d_base)

        # Materialize verified v3 bundle and verify one-time upgrade -> v4
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        draft_dir = self.test_dir / "初稿"
        draft_dir.mkdir(parents=True, exist_ok=True)
        roles = {}
        for rk, fn in (("proposal_pdf", "方案.pdf"), ("overview_png", "总路线图.png"), ("interactive_map_html", "路线互动图.html")):
            p = draft_dir / fn
            p.write_bytes(b"stub-" + rk.encode())
            roles[rk] = {"path": f"初稿/{fn}", "sha256": file_sha256(p)}
        v3_dig = legacy_plan_digest_v3(base)
        v3_rec = {
            "schema": 3,
            "kind": "draft_receipt",
            "digest_version": V3_DIGEST_VERSION,
            "trip_id": base["trip_id"],
            "plan_digest": v3_dig,
            "roles": roles,
            "options": [],
            "confirmation": {"confirmed_at": "2027-04-01T10:00:00+00:00", "decision_note": "ok", "selected_option": ""},
        }
        (self.test_dir / ".review").mkdir(parents=True, exist_ok=True)
        receipt_path(self.test_dir, v3_dig).write_text(json.dumps(v3_rec), encoding="utf-8")
        h_path = self.test_dir / "定稿" / "行程总规划.html"
        h_path.parent.mkdir(parents=True, exist_ok=True)
        h_path.write_text("<html><body>v3</body></html>", encoding="utf-8")
        h_sha = file_sha256(h_path)
        m_path = build_manifest_path(self.test_dir, "full")
        from gate import freeze_source_digest as _freeze_src

        frozen_src = _freeze_src(self.trip_path)
        m_doc = {
            "schema": 2,
            "kind": "build_manifest",
            "digest_version": V3_DIGEST_VERSION,
            "plan_digest": v3_dig,
            "build_input_digest": legacy_build_input_digest_v2(base),
            "variant": "full",
            "source": frozen_src,
            "files": {"handbook_html": {"path": "定稿/行程总规划.html", "sha256": h_sha, "bytes": h_path.stat().st_size}},
        }
        m_path.write_text(json.dumps(m_doc), encoding="utf-8")
        v_path = verify_receipt_path(self.test_dir, "full")
        full_v3_codes = {
            "viewport_sweep": "PASS",
            "nav_from_current_location": "PASS",
            "mobile_day1_screen1": "PASS",
            "meal_single_select": "NA",
            "done_auto_group": "PASS",
            "dark_mode_toggle": "PASS",
            "offline_map": "PASS",
            "source_digest": "PASS",
        }
        v_doc = {
            "schema": 1,
            "kind": "verify_receipt",
            "ok": True,
            "plan_digest": v3_dig,
            "html_rel": "定稿/行程总规划.html",
            "html_sha256": h_sha,
            "manifest_rel": ".review/build-manifest-full.json",
            "manifest_sha256": file_sha256(m_path),
            "manifest_matched": True,
            "source_matched": True,
            "summary": {"failure_count": 0, "check_codes": full_v3_codes, "counts": {}},
        }
        v_path.write_text(json.dumps(v_doc), encoding="utf-8")

        # Negative v3 upgrade checks BEFORE positive upgrade:
        # 1) Empty check_codes rejected
        bad_v = copy.deepcopy(v_doc)
        bad_v["summary"]["check_codes"] = {}
        v_path.write_text(json.dumps(bad_v), encoding="utf-8")
        self.assertFalse(check_v3_upgrade(self.test_dir, base)[0])

        # 2) source_matched=False rejected
        bad_v2 = copy.deepcopy(v_doc)
        bad_v2["source_matched"] = False
        v_path.write_text(json.dumps(bad_v2), encoding="utf-8")
        self.assertFalse(check_v3_upgrade(self.test_dir, base)[0])

        # 3) Missing manifest["source"] rejected
        v_path.write_text(json.dumps(v_doc), encoding="utf-8")
        bad_m = copy.deepcopy(m_doc)
        del bad_m["source"]
        m_path.write_text(json.dumps(bad_m), encoding="utf-8")
        bad_v3 = copy.deepcopy(v_doc)
        bad_v3["manifest_sha256"] = file_sha256(m_path)
        v_path.write_text(json.dumps(bad_v3), encoding="utf-8")
        self.assertFalse(check_v3_upgrade(self.test_dir, base)[0])

        # 4) Tampered on-disk HTML rejected
        m_path.write_text(json.dumps(m_doc), encoding="utf-8")
        v_path.write_text(json.dumps(v_doc), encoding="utf-8")
        h_path.write_text("<html><body>tampered-v3</body></html>", encoding="utf-8")
        self.assertFalse(check_v3_upgrade(self.test_dir, base)[0])

        # Restore intact HTML -> full v3 upgrade succeeds!
        h_path.write_text("<html><body>v3</body></html>", encoding="utf-8")
        ok_chk, reason_chk, payload = check_v3_upgrade(self.test_dir, base)
        self.assertTrue(ok_chk, reason_chk)
        self.assertEqual(payload["digest_version"], 4)
        self.assertEqual(payload["upgraded_from"]["digest_version"], 3)

        ok_up, reason_up, rec = verify_draft_receipt(self.test_dir, base)
        self.assertTrue(ok_up, reason_up)
        self.assertEqual(rec["digest_version"], 4)

    # 5. 3-state verify applicability: NA passes ONLY when trip truly has no multi-pick meals; fails closed when meals exist
    def test_verify_three_state_na_cross_checked_against_trip(self) -> None:
        raw = _minimal_valid_trip()
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)
        h_path = self.test_dir / "定稿" / "行程总规划.html"
        h_path.parent.mkdir(parents=True, exist_ok=True)
        h_path.write_text(
            '<html><body><nav id="subnav">'
            '<a class="nav-pill" data-view="overview"></a>'
            '<a class="nav-pill" data-view="day-1"></a>'
            '<a class="nav-pill" data-view="map-view"></a>'
            '<a class="nav-pill" data-view="prep"></a>'
            "</nav></body></html>",
            encoding="utf-8",
        )
        m_path = record_build_manifest(self.test_dir, trip, files={"handbook_html": h_path})
        tabs = ["overview", "day-1", "map-view", "prep"]
        na_summary = {
            "ok": True,
            "checks": {
                "viewportSweep": {
                    "total": 16,
                    "passed": 16,
                    "widthsTested": [360, 390, 412, 1440],
                    "tabCount": 4,
                    "tabIds": tabs,
                    "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in tabs],
                },
                "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                "mealSingleSelect": {"status": "NA", "applicable": False, "multiPickMealCount": 0},
                "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                "darkModeToggle": "dark",
                "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
            },
            "failures": [],
        }
        _, rec_ok = record_verify_receipt_checked(self.test_dir, m_path, h_path, True, na_summary, source_path=self.trip_path)
        self.assertTrue(rec_ok["ok"], rec_ok)
        self.assertEqual(rec_ok["summary"]["check_codes"]["meal_single_select"], "NA")

        # Now trip HAS a 2-pick meal -> reporting NA MUST FAIL CLOSED!
        raw_meal = copy.deepcopy(raw)
        raw_meal["days"][0]["meals"] = [{"slot": "Lunch", "picks": [{"name": "A"}, {"name": "B"}]}]
        self.trip_path.write_text(json.dumps(raw_meal, ensure_ascii=False, indent=2), encoding="utf-8")
        m_path2 = record_build_manifest(self.test_dir, normalize_trip(raw_meal), files={"handbook_html": h_path})
        _, rec_bad = record_verify_receipt_checked(self.test_dir, m_path2, h_path, True, na_summary, source_path=self.trip_path)
        self.assertFalse(rec_bad["ok"])
        self.assertEqual(rec_bad["summary"]["check_codes"]["meal_single_select"], "FAIL")

    # 6. Validator empty days + DEADLINE_AFTER_FLIGHT_DEP
    def test_validator_empty_days_stats_and_deadline_after_flight(self) -> None:
        empty_doc = {"title": "Empty", "destination": "Nowhere", "days": []}
        self.trip_path.write_text(json.dumps(empty_doc), encoding="utf-8")
        rep = validate_trip(empty_doc)
        self.assertFalse(rep.ok)
        self.assertEqual(rep.stats["days"], 0)
        # CLI text mode must NOT crash with KeyError('days')
        rc, out, _ = self._run_cli("validate", str(self.trip_path), "--allow-cache", expect=2)
        self.assertEqual(rc, 2)
        self.assertIn("0 天", out)

        raw = _minimal_valid_trip()
        raw["flights"] = [
            {
                "flight_id": "flt-ret",
                "flight_no": "MU540",
                "dep_iata": "HND",
                "arr_iata": "PVG",
                "dep_local": "2027-04-10T17:30",
                "dep_tz": "Asia/Tokyo",
                "arr_local": "2027-04-10T19:45",
                "arr_tz": "Asia/Shanghai",
            }
        ]
        raw["days"][0]["stops"][1]["flight_id"] = "flt-ret"
        raw["days"][0]["stops"][1]["deadline"] = "20:00"
        rep_fl = validate_trip(normalize_trip(raw))
        self.assertTrue(rep_fl.ok, rep_fl.errors)
        self.assertTrue(any(w.code == "DEADLINE_AFTER_FLIGHT_DEP" for w in rep_fl.warnings))

    # 7. route_advice ISO date selection + recap cross-currency unknown status
    def test_route_advice_iso_date_and_recap_cross_currency(self) -> None:
        raw = _minimal_valid_trip()
        raw["days"].append({
            "day_id": "d2",
            "date": "2027-04-11",
            "city": "Osaka",
            "zone": "Asia/Tokyo",
            "stops": [{"stop_id": "d2-s01", "name": "Osaka Castle", "start": "09:00", "end": "11:00", "lat": 34.6873, "lon": 135.5262}],
        })
        trip = normalize_trip(raw)
        adv = advise_route(trip, day_id="2027-04-11", scenario="late", delay_min=30)
        self.assertTrue(adv["ok"])
        self.assertEqual(adv["day_id"], "d2")

        # Duplicate ISO date raises ValueError with ambiguity message
        dup = copy.deepcopy(raw)
        dup["days"][1]["date"] = "2027-04-10"
        with self.assertRaises(ValueError):
            advise_route(normalize_trip(dup), day_id="2027-04-10", scenario="late", delay_min=30)

        # Recap cross-currency: USD budget vs CNY ledger -> budget_status == "unknown", never "整体在预算内"
        recap = build_trip_recap(
            trip,
            ledger_summary={"base_currency": "CNY", "net_base_minor": 50000, "net_display": "¥500.00", "events_count": 2},
        )
        self.assertEqual(recap["spend"]["budget_status"], "unknown")
        self.assertIsNone(recap["spend"]["variance_vs_max_minor"])
        self.assertNotIn("整体在预算内", recap["top_takeaways"]["over_budget_category"])

    # 8. extras_export: canceled excluded, action_by & booking_ids included, budget.breakdown exported
    def test_extras_export_ics_and_breakdown_xlsx(self) -> None:
        raw = _minimal_valid_trip()
        raw["bookings"] = [
            {"id": "bk-live", "name": "Live Ticket", "when": "2027-04-10 10:00", "action_by": "2027-04-01 09:00", "status": "Pending"},
            {"id": "bk-dead", "name": "Dead Ticket", "when": "2027-04-10 12:00", "status": "canceled"},
        ]
        raw["days"][0]["stops"][0]["booking_ids"] = ["bk-live"]
        trip = normalize_trip(raw)
        ics_p = export_ics(trip, self.test_dir / "out.ics")
        ics_txt = ics_p.read_text(encoding="utf-8")
        self.assertIn("Live Ticket", ics_txt)
        self.assertIn("Fushimi Inari", ics_txt)
        self.assertNotIn("Dead Ticket", ics_txt)

        from openpyxl import load_workbook

        xlsx_p = export_xlsx(trip, self.test_dir / "out.xlsx")
        wb = load_workbook(xlsx_p)
        sheet_vals = [str(c.value) for s in wb.sheetnames for row in wb[s].iter_rows() for c in row if c.value is not None]
        self.assertTrue(any("Transit" in v for v in sheet_vals))

    # 9. handbook_media fail-closed when Leaflet missing (no CDN fallback)
    def test_handbook_media_missing_leaflet_fails_closed(self) -> None:
        import handbook_media

        with mock.patch.object(handbook_media, "_VENDOR_LEAFLET", self.test_dir / "missing_leaflet"):
            with self.assertRaises(FileNotFoundError):
                handbook_media._leaflet_inline_assets()

    # 10. CLI: final --out <draft_dir> blocked, final --html-only zero-Node, --layout portable, offers --filter-currency
    def test_cli_final_draft_overlap_html_only_portable_and_offers_filter(self) -> None:
        raw = _minimal_valid_trip(output_layout="portable")
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)

        # Create portable V1 draft receipt without invoking Chrome
        draft_dir = self.test_dir / "draft"
        draft_dir.mkdir(parents=True, exist_ok=True)
        roles = {}
        for rk, fn in (("proposal_pdf", "proposal.pdf"), ("overview_png", "overview-map.png"), ("interactive_map_html", "interactive-map.html")):
            p = draft_dir / fn
            p.write_bytes(b"stub-" + rk.encode())
            roles[rk] = p
        record_draft_receipt(self.test_dir, trip, roles)

        # (a) final --out <draft_dir> MUST be rejected (exit 2) and keep interactive-map.html intact
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--out", str(draft_dir), "--allow-cache", expect=2)
        self.assertTrue((draft_dir / "interactive-map.html").is_file())

        # (b) final --html-only with portable layout -> zero Node/Playwright calls, writes final/handbook.html + Build Manifest
        import travel_cli

        ns = travel_cli.build_parser().parse_args(
            ["final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache"]
        )
        with mock.patch.object(travel_cli, "rasterize", side_effect=AssertionError("html-only must NOT call rasterize!")):
            rc = travel_cli.cmd_final(ns)
        self.assertEqual(rc, 0)
        hb_path = self.test_dir / "final" / "handbook.html"
        self.assertTrue(hb_path.is_file())
        self.assertFalse((self.test_dir / "final" / "posters").exists())
        hb_txt = hb_path.read_text(encoding="utf-8")
        self.assertIn("map-fallback-fold", hb_txt)
        m_doc = json.loads(build_manifest_path(self.test_dir, "full").read_text(encoding="utf-8"))
        self.assertEqual(m_doc["render_params"]["render_mode"], "html-only")
        self.assertEqual(m_doc["render_params"]["layout"], "portable")
        self.assertEqual(m_doc["files"]["handbook_html"]["path"], "final/handbook.html")

        # (c) offers --filter-currency filters multi-currency quotes cleanly
        import quotes as quotes_mod

        quotes_mod.add_hotel_offer(
            self.test_dir,
            {"name": "JPY Hostel", "property_type": "hostel", "currency": "JPY", "nights": 1, "fees": {"room_rate": 4500, "taxes_fees": 0, "city_tax": 0}},
        )
        quotes_mod.add_hotel_offer(
            self.test_dir,
            {"name": "USD Hostel", "property_type": "hostel", "currency": "USD", "nights": 1, "fees": {"room_rate": 40, "taxes_fees": 0, "city_tax": 0}},
        )
        _, out_mixed, _ = self._run_cli("offers", str(self.trip_path), "--mode", "hotel", "--summary", "--allow-cache")
        mixed_j = json.loads(out_mixed)
        self.assertTrue(mixed_j["summary"]["hotel"]["currency_mixed"])
        self.assertEqual(mixed_j["summary"]["hotel"]["eligible_for_cheapest"], 0)

        _, out_jpy, _ = self._run_cli(
            "offers", str(self.trip_path), "--mode", "hotel", "--summary", "--filter-currency", "JPY", "--allow-cache"
        )
        jpy_j = json.loads(out_jpy)
        self.assertFalse(jpy_j["summary"]["hotel"]["currency_mixed"])
        self.assertEqual(jpy_j["summary"]["hotel"]["eligible_for_cheapest"], 1)
        self.assertEqual(jpy_j["summary"]["hotel"]["ranked"][0]["name"], "JPY Hostel")

    # 11. CLI ergonomics: init, status, inspect, serve --once
    def test_cli_init_status_inspect_and_serve(self) -> None:
        slug = f"init-test-{uuid.uuid4().hex[:8]}"
        init_dir = CACHE_ROOT / slug
        try:
            # dry-run writes nothing
            _, dr_out, _ = self._run_cli("init", slug, "--template", "minimal", "--lang", "en", "--allow-cache")
            dr_j = json.loads(dr_out)
            self.assertEqual(dr_j["mode"], "dry-run")
            self.assertTrue(dr_j["validation_ok"])
            self.assertFalse(init_dir.exists())

            # apply writes valid trip.json; second apply refuses to overwrite
            _, ap_out, _ = self._run_cli("init", slug, "--template", "standard", "--lang", "en", "--apply", "--allow-cache")
            ap_j = json.loads(ap_out)
            self.assertTrue(ap_j["created"])
            new_trip = init_dir / "trip.json"
            self.assertTrue(new_trip.is_file())
            self._run_cli("init", slug, "--apply", "--allow-cache", expect=2)

            # Schema check on generated scaffold
            import jsonschema

            schema = json.loads((TEMPLATES_DIR / "trip.schema.json").read_text(encoding="utf-8-sig"))
            jsonschema.Draft202012Validator(schema).validate(json.loads(new_trip.read_text(encoding="utf-8")))

            # status is read-only and reports run_draft
            _, st_out, _ = self._run_cli("status", str(new_trip), "--allow-cache")
            st_j = json.loads(st_out)
            self.assertEqual(st_j["next_action"], "run_draft")
            self.assertFalse((init_dir / ".review").exists())

            # inspect --summary / --day / --stop / --pending
            _, ins_s, _ = self._run_cli("inspect", str(new_trip), "--summary", "--allow-cache")
            self.assertEqual(json.loads(ins_s)["counts"]["days"], 3)
            _, ins_d, _ = self._run_cli("inspect", str(new_trip), "--day", "d2", "--allow-cache")
            self.assertEqual(json.loads(ins_d)["day_index"], 2)
            _, ins_st, _ = self._run_cli("inspect", str(new_trip), "--stop", "d1-s01", "--allow-cache")
            self.assertEqual(json.loads(ins_st)["stop"]["stop_id"], "d1-s01")
            _, ins_p, _ = self._run_cli("inspect", str(new_trip), "--pending", "--allow-cache")
            self.assertGreaterEqual(len(json.loads(ins_p)["assumptions"]), 1)

            # Build a final HTML via --html-only then verify `serve --once` serves ONLY the handbook HTML
            draft_dir = init_dir / "draft"
            draft_dir.mkdir(parents=True, exist_ok=True)
            roles = {}
            for rk, fn in (("proposal_pdf", "proposal.pdf"), ("overview_png", "overview-map.png"), ("interactive_map_html", "interactive-map.html")):
                p = draft_dir / fn
                p.write_bytes(b"stub")
                roles[rk] = p
            t_loaded, _, _ = load_trip_with_context(new_trip, allow_cache=True)
            record_draft_receipt(init_dir, t_loaded, roles)
            self._run_cli("final", str(new_trip), "--confirmed", "--html-only", "--allow-cache")

            # Spawn serve --once --timeout 8, read URL from stdout, test 404 on trip.json + 200 on /
            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", CLI_SCRIPT, "serve", str(new_trip), "--host", "127.0.0.1", "--port", "0", "--once", "--timeout", "8", "--allow-cache"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            try:
                buf = ""
                assert proc.stdout is not None
                for line in proc.stdout:
                    buf += line
                    if line.strip() == "}":
                        break
                srv_info = json.loads(buf)
                url = srv_info["url"]
                # /trip.json MUST return 404 (strict single-file server!)
                with self.assertRaises(HTTPError) as cm:
                    urlopen(url + "trip.json", timeout=3)
                self.assertEqual(cm.exception.code, 404)
                # / returns 200 with handbook HTML & security headers
                with urlopen(url, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                    body = resp.read().decode("utf-8")
                    self.assertIn("<!doctype html>", body.lower())
                proc.wait(timeout=5)
                self.assertEqual(proc.returncode, 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
        finally:
            shutil.rmtree(init_dir, ignore_errors=True)

    # 12. Installable pockettrip CLI entry point + POCKETTRIP_HOME workspace override
    def test_pockettrip_package_entrypoint_and_workspace_override(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "pockettrip", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=str(PROJECT_ROOT),
        )
        import pockettrip

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"pockettrip {pockettrip.__version__}", proc.stdout)

        # Workspace override via --workspace invoked from an UNRELATED clean cwd using workspace-relative paths!
        with tempfile.TemporaryDirectory(prefix="pt-ext-ws-") as ext_ws_str, \
             tempfile.TemporaryDirectory(prefix="pt-other-cwd-") as other_cwd:
            ext_ws = Path(ext_ws_str)
            (ext_ws / "trips").mkdir(parents=True, exist_ok=True)
            proc2 = subprocess.run(
                [sys.executable, "-m", "pockettrip", "--workspace", str(ext_ws), "init", "demo-ext", "--template", "minimal", "--lang", "en", "--layout", "portable", "--apply"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=other_cwd,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr + proc2.stdout)
            init_out = json.loads(proc2.stdout)
            self.assertTrue((ext_ws / "trips" / "demo-ext" / "trip.json").is_file())
            self.assertEqual(init_out["next_command"], "validate trips/demo-ext/trip.json")

            # Run the suggested relative next_command from the SAME unrelated cwd!
            proc_val = subprocess.run(
                [sys.executable, "-m", "pockettrip", "--workspace", str(ext_ws), "validate", "trips/demo-ext/trip.json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=other_cwd,
            )
            self.assertEqual(proc_val.returncode, 0, proc_val.stderr + proc_val.stdout)

    # 13. Astra R1 P0/P1: privacy scrubbing on budget/bookings/ICS UIDs, offset-aware ICS, fallback dedup, canceled stops & XLSX totals
    def test_astra_r1_privacy_ics_calendar_and_xlsx_hardening(self) -> None:
        import openpyxl
        from calendar_sync import build_calendar_milestones, write_fallback_ics
        from extras_export import export_ics, export_xlsx

        raw = _minimal_valid_trip()
        raw["home_zone"] = "Asia/Shanghai"
        raw["budget"] = {
            "currency": "USD",
            "range": "Total PNR: FAKE43",
            "scope": "Solo",
            "breakdown": [
                {"item": "Transit", "amount": "PNR: FAKE42", "note": "Local rail"},
                {"item": "Food", "estimate": "$120–155", "note": "Meals"},
            ],
        }
        raw["bookings"] = [
            {
                "id": "PNR: FAKE42",
                "name": "Museum Pass",
                "status": "Confirmed PNR: FAKE44",
                "scope": "Passport: E1234567",
                "action_by": "2027-04-01T09:00+09:00",
                "action": "Book online",
            },
            {
                "id": "TKT-987654321",
                "name": "Bad Time Entry",
                "status": "pending",
                "action_by": "2027-04-01T25:99",
            },
            {
                "id": "bk-canceled",
                "name": "Canceled Ticket",
                "status": "canceled",
                "action_by": "2027-04-02 10:00",
            },
            {
                "id": "bk-active",
                "name": "Active Ticket",
                "status": "confirmed",
                "action_by": "2027-04-03",
            },
        ]
        # Stops: (1) canceled stop linked to canceled booking -> skipped; (2) active stop linked ONLY to canceled booking -> skipped;
        # (3) active stop linked to [bk-canceled, bk-active] -> emitted!
        raw["days"][0]["stops"] = [
            {"stop_id": "d1-s01", "name": "Canceled Stop", "start": "09:00", "end": "10:00", "lat": 35.7, "lon": 139.7, "status": "canceled", "booking_id": "bk-canceled"},
            {"stop_id": "d1-s02", "name": "Only Canceled Ref", "start": "10:30", "end": "11:30", "lat": 35.71, "lon": 139.71, "booking_id": "bk-canceled"},
            {"stop_id": "d1-s03", "name": "Mixed Active Ref", "start": "13:00", "end": "14:00", "lat": 35.72, "lon": 139.72, "booking_ids": ["bk-canceled", "bk-active"]},
        ]
        trip = normalize_trip(raw)

        # HTML privacy scrubbing: zero synthetic PNR/Passport leaks!
        html = render_handbook(trip, {"trip_dir": self.test_dir, "allow_cache": True})
        for secret in ("FAKE42", "FAKE43", "FAKE44", "E1234567"):
            self.assertNotIn(secret, html, f"Leaked {secret} into rendered HTML!")

        # ICS UID privacy + offset preservation + invalid-time skipping + canceled stop filtering
        ics_path = self.test_dir / "out.ics"
        export_ics(trip, ics_path)
        ics_txt = ics_path.read_text(encoding="utf-8")
        for leaked in ("FAKE42", "987654321", "PNR-FAKE42"):
            self.assertNotIn(leaked, ics_txt, f"Leaked {leaked} into ICS!")
        self.assertIn("DTSTART:20270401T000000Z", ics_txt)  # 09:00+09:00 -> 00:00Z (never floating!)
        self.assertNotIn("Bad Time Entry", ics_txt)  # invalid 25:99 never degraded to all-day!
        self.assertNotIn("Canceled Stop", ics_txt)
        self.assertNotIn("Only Canceled Ref", ics_txt)
        self.assertIn("Mixed Active Ref", ics_txt)

        # Fallback ICS deduplication on EN Tokyo demo: 3 bookings -> 3 booking events (NOT 6!)
        en_trip, _, _ = load_trip_with_context(TRIPS_ROOT / "demo-tokyo-yokohama-4d-en" / "trip.json")
        milestones = build_calendar_milestones(en_trip)
        fb_ics = self.test_dir / "exports" / "fb-en.ics"
        write_fallback_ics(milestones, fb_ics, trip=en_trip, trip_dir=self.test_dir, allow_cache=True)
        fb_txt = fb_ics.read_text(encoding="utf-8")
        bk_uids = [ln for ln in fb_txt.splitlines() if ln.startswith("UID:") and (":action-by:" in ln or ":booking-action" in ln)]
        self.assertEqual(len(bk_uids), 3, f"Expected 3 deduplicated booking events, got {len(bk_uids)}: {bk_uids}")

        # XLSX non-numeric string ranges MUST NOT produce misleading =SUM(...) -> 0
        xlsx_path = self.test_dir / "en-budget.xlsx"
        export_xlsx(en_trip, xlsx_path)
        wb = openpyxl.load_workbook(xlsx_path, data_only=False)
        ws = wb["预算明细"]
        total_b = ws[f"B{ws.max_row}"].value
        # Find the row where col A == "合计"
        for row_idx in range(2, ws.max_row + 1):
            if ws[f"A{row_idx}"].value == "合计":
                total_b = ws[f"B{row_idx}"].value
                break
        self.assertFalse(str(total_b or "").startswith("=SUM("), f"String-range budget must not emit =SUM(): got {total_b!r}")
        wb.close()

    # 14. Astra R1 P0/P1: gate verify strict privacy/hash_routing, manifest v4/plan_digest/role check, bypass_legs digest
    def test_astra_r1_gate_strict_verify_manifest_and_bypass_digest(self) -> None:
        from gate import verify_build_manifest_match

        raw = _minimal_valid_trip()
        raw["days"][0]["bypass_legs"] = [
            {"from_stop_id": "d1-s01", "to_stop_id": "d1-s02", "line": "Ginza Line", "arrive_by": "11:30", "duration_min": 20}
        ]
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)

        # Mutating bypass_legs line or arrive_by MUST change v4 plan_digest (while v3 stays frozen)
        raw_mut = copy.deepcopy(raw)
        raw_mut["days"][0]["bypass_legs"][0]["line"] = "Asakusa Line"
        self.assertNotEqual(plan_digest(normalize_trip(raw_mut)), plan_digest(trip))
        self.assertEqual(legacy_plan_digest_v3(normalize_trip(raw_mut)), legacy_plan_digest_v3(trip))

        h_path = self.test_dir / "定稿" / "行程总规划.html"
        h_path.parent.mkdir(parents=True, exist_ok=True)
        h_path.write_text(
            '<html><body><nav id="subnav">'
            '<a class="nav-pill" data-view="overview"></a>'
            '<a class="nav-pill" data-view="day-1"></a>'
            '<a class="nav-pill" data-view="map-view"></a>'
            '<a class="nav-pill" data-view="prep"></a>'
            "</nav></body></html>",
            encoding="utf-8",
        )
        m_path = record_build_manifest(self.test_dir, trip, files={"handbook_html": h_path})
        tabs = ["overview", "day-1", "map-view", "prep"]
        base_checks = {
            "viewportSweep": {
                "total": 16, "passed": 16, "widthsTested": [360, 390, 412, 1440],
                "tabCount": 4, "tabIds": tabs,
                "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in tabs],
            },
            "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
            "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
            "mealSingleSelect": {"status": "NA", "applicable": False, "multiPickMealCount": 0},
            "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
            "darkModeToggle": "dark",
            "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
            "privacy": {"ok": True, "leakCount": 0, "leaks": []},
            "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
        }

        # Omitting privacy or empty privacy {} or non-empty compat leaks or omitting hashRouting MUST all fail!
        for mut_name, mut_fn in (
            ("missing_privacy", lambda c: c.pop("privacy")),
            ("empty_privacy", lambda c: c.__setitem__("privacy", {})),
            ("compat_leaks", lambda c: (c.pop("privacy"), c.__setitem__("v5PrivacyAndComponents", {"leaks": ["PNR"]}))),
            ("missing_hash", lambda c: c.pop("hashRouting")),
            ("incomplete_hash", lambda c: c.__setitem__("hashRouting", {"ok": True})),
        ):
            chk = copy.deepcopy(base_checks)
            mut_fn(chk)
            _, rec = record_verify_receipt_checked(self.test_dir, m_path, h_path, True, {"ok": True, "checks": chk}, source_path=self.trip_path)
            self.assertFalse(rec["ok"], f"{mut_name} must fail closed: {rec}")

        # verify_build_manifest_match MUST reject v3 manifest, wrong plan_digest, and wrong file role
        m_data = json.loads(m_path.read_text(encoding="utf-8"))
        for bad_label, mut_m in (
            ("v3_manifest", {**m_data, "digest_version": 3}),
            ("wrong_digest", {**m_data, "plan_digest": "deadbeef00000000"}),
            ("wrong_role", {**m_data, "files": {"other_role": m_data["files"]["handbook_html"]}}),
        ):
            m_path.write_text(json.dumps(mut_m), encoding="utf-8")
            ok_m, _, _ = verify_build_manifest_match(m_path, h_path, source_path=self.trip_path)
            self.assertFalse(ok_m, f"{bad_label} must be rejected by verify_build_manifest_match")

    # 15. Astra R1 P1: validator explicit flight_id, route_advice singular booking_id, atlas_data optional=False
    def test_astra_r1_validator_route_advice_and_atlas_policy(self) -> None:
        from atlas_data import atlas_pages_for

        raw = _minimal_valid_trip()
        raw["flights"] = [
            {"flight_id": "flt-am", "flight_no": "NH101", "dep_iata": "HND", "arr_iata": "CTS", "dep_local": "2027-04-10T06:00", "dep_tz": "Asia/Tokyo", "arr_local": "2027-04-10T07:35", "arr_tz": "Asia/Tokyo"},
            {"flight_id": "flt-pm", "flight_no": "NH202", "dep_iata": "ITM", "arr_iata": "HND", "dep_local": "2027-04-10T17:00", "dep_tz": "Asia/Tokyo", "arr_local": "2027-04-10T18:10", "arr_tz": "Asia/Tokyo"},
        ]
        raw["days"][0]["stops"][1] = {
            "stop_id": "d1-s02",
            "name": "ITM Airport Check-in",
            "start": "15:30",
            "end": "16:30",
            "deadline": "16:00 check-in cutoff",
            "flight_id": "flt-pm",
            "lat": 34.7855,
            "lon": 135.4382,
        }
        rep = validate_trip(normalize_trip(raw))
        self.assertFalse(any(i.code == "DEADLINE_AFTER_FLIGHT_DEP" for i in rep.errors + rep.warnings), rep.to_dict())

        # route_advice: optional stop with singular booking_id MUST be hard-locked (never auto-dropped!)
        raw_ra = _minimal_valid_trip()
        raw_ra["days"][0]["stops"].append({
            "stop_id": "d1-s03",
            "name": "Booked Optional Spot",
            "start": "14:00",
            "end": "15:00",
            "optional": True,
            "booking_id": "bk-singular",
            "lat": 35.702,
            "lon": 139.776,
        })
        t_ra = normalize_trip(raw_ra)
        adv = advise_route(t_ra, day_id="2027-04-10", scenario="late", delay_min=45)
        from route_advice import _classify_locks
        d0 = t_ra["days"][0]
        drop_locks, move_locks, _ = _classify_locks(d0, d0["stops"], d0.get("route_legs") or [], d0["day_id"])
        self.assertIn("booking_ids", drop_locks.get("d1-s03", []))
        self.assertIn("booking_ids", move_locks.get("d1-s03", []))
        dropped = [d.get("stop_id") if isinstance(d, dict) else d for d in (adv.get("recommended_plan", {}).get("drop_stops") or [])]
        self.assertNotIn("d1-s03", dropped)

        # atlas_data: authored atlas_pages referencing a stop with optional=False + status="Optional" preserves optional=False!
        raw_at = _minimal_valid_trip()
        raw_at["days"][0]["stops"][1]["optional"] = False
        raw_at["days"][0]["stops"][1]["status"] = "Optional"
        raw_at["days"][0]["atlas_pages"] = [{"title": "Custom Page", "points": [{"stop_id": "d1-s01"}, {"stop_id": "d1-s02"}]}]
        pages = atlas_pages_for(normalize_trip(raw_at)["days"][0])
        self.assertEqual(len(pages), 1)
        pt2 = pages[0]["points"][1]
        self.assertFalse(bool(pt2.get("optional")), f"Explicit optional=False must survive authored atlas_pages: {pt2}")

    # 16. Astra R1 P0/P1/P2: serve allowlist, final overlap/hash-verified cleanup/portable ASCII, inspect disambiguation, mainland EN, cp1252, version parity
    def test_astra_r1_cli_serve_final_cleanup_inspect_mainland_cp1252_and_versions(self) -> None:
        import tomllib

        # Version parity across pyproject.toml, package.json, package-lock.json, pockettrip/__init__.py
        py_ver = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        pkg_ver = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))["version"]
        lock_doc = json.loads((PROJECT_ROOT / "package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(py_ver, pkg_ver)
        self.assertEqual(py_ver, lock_doc["version"])
        self.assertEqual(py_ver, lock_doc["packages"][""]["version"])

        # Prepare trip with bookings + Chinese city + duplicate date/stop for inspect
        raw = _minimal_valid_trip()
        raw["output_layout"] = "portable"
        raw["days"][0]["city"] = "东京"
        raw["bookings"] = [{"id": "bk-1", "name": "Shibuya Sky", "requirement": "Must book", "action": "Book online"}]
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        draft_dir = self.test_dir / "draft"
        draft_dir.mkdir(parents=True, exist_ok=True)
        roles = {}
        for rk, fn in (("proposal_pdf", "proposal.pdf"), ("overview_png", "overview-map.png"), ("interactive_map_html", "interactive-map.html")):
            p = draft_dir / fn
            p.write_bytes(b"stub-" + rk.encode())
            roles[rk] = p
        t_norm, _, _ = load_trip_with_context(self.trip_path, allow_cache=True)
        record_draft_receipt(self.test_dir, t_norm, roles)

        # 1) Nested --out under draft/ MUST be rejected BEFORE creating draft/sub!
        nested_out = draft_dir / "sub"
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--out", str(nested_out), "--allow-cache", expect=2)
        self.assertFalse(nested_out.exists())

        # 2) Build valid final HTML; plant untracked legacy HTML + modified PDF -> MUST be preserved!
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache")
        final_dir = self.test_dir / "final"
        untracked_legacy = final_dir / "每日图册.html"
        untracked_legacy.write_text("<html>user-owned</html>", encoding="utf-8")
        # Plant a fake manifest-registered PDF whose on-disk SHA differs -> must NOT be deleted!
        user_pdf = final_dir / "reservations-checklist.pdf"
        user_pdf.write_bytes(b"%PDF-1.4 user-edited")
        m_p = build_manifest_path(self.test_dir, "full")
        m_doc = json.loads(m_p.read_text(encoding="utf-8"))
        m_doc["files"]["bookings_pdf"] = {"path": "final/reservations-checklist.pdf", "sha256": "0" * 64, "bytes": 10}
        m_p.write_text(json.dumps(m_doc), encoding="utf-8")

        # Re-run final without bookings PDF (and even with bookings=[] + --with-bookings-pdf) -> user files preserved & unregistered!
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache")
        self.assertTrue(untracked_legacy.is_file())
        self.assertTrue(user_pdf.is_file())
        m_after = json.loads(m_p.read_text(encoding="utf-8"))
        self.assertNotIn("bookings_pdf", m_after["files"])

        # 3) cmd_serve MUST refuse --html trip.json and --html notes.md!
        notes_p = self.test_dir / "notes.md"
        notes_p.write_text("my private note", encoding="utf-8")
        self._run_cli("serve", str(self.trip_path), "--html", str(self.trip_path), "--allow-cache", expect=2)
        self._run_cli("serve", str(self.trip_path), "--html", str(notes_p), "--allow-cache", expect=2)

        # 4) cmd_inspect disambiguation for duplicate dates & duplicate stop_ids + day_id:stop_id lookup
        dup_raw = _minimal_valid_trip()
        dup_raw["days"].append({
            "day_id": "d2",
            "date": "2027-04-10",
            "city": "Tokyo",
            "zone": "Asia/Tokyo",
            "stops": [{"stop_id": "d1-s01", "name": "Second Day Same ID", "start": "10:00", "end": "11:00", "lat": 35.69, "lon": 139.77}],
        })
        dup_path = self.test_dir / "trip.json"
        dup_path.write_text(json.dumps(dup_raw, ensure_ascii=False, indent=2), encoding="utf-8")
        _, _, err_d = self._run_cli("inspect", str(dup_path), "--day", "2027-04-10", "--allow-cache", expect=2)
        self.assertIn("d1", err_d)
        self.assertIn("d2", err_d)
        _, _, err_s = self._run_cli("inspect", str(dup_path), "--stop", "d1-s01", "--allow-cache", expect=2)
        self.assertIn("d2:d1-s01", err_s)
        _, ok_s, _ = self._run_cli("inspect", str(dup_path), "--stop", "d2:d1-s01", "--allow-cache")
        self.assertEqual(json.loads(ok_s)["stop"]["name"], "Second Day Same ID")

        # 5) Mainland EN & ZH scaffolds default to Shanghai/上海 and use Amap (never Google Maps) for stops, coordinate-free restaurants, hotspots & Next-Up!
        for ml_lang, exp_dest in (("en", "Shanghai"), ("zh", "上海")):
            ml_slug = f"test-ml-{ml_lang}-{uuid.uuid4().hex[:8]}"
            ml_dir = CACHE_ROOT / ml_slug
            try:
                self._run_cli("init", ml_slug, "--template", "standard", "--lang", ml_lang, "--region", "mainland", "--apply", "--allow-cache")
                ml_trip_p = ml_dir / "trip.json"
                ml_raw = json.loads(ml_trip_p.read_text(encoding="utf-8"))
                self.assertEqual(ml_raw["destination"], exp_dest)
                ml_trip, ml_ctx, _ = load_trip_with_context(ml_trip_p, allow_cache=True)
                ml_html = render_handbook(ml_trip, ml_ctx)
                self.assertIn("uri.amap.com", ml_html)
                self.assertNotIn("maps.google.com", ml_html)
                self.assertNotIn("google.com/maps", ml_html)
            finally:
                shutil.rmtree(ml_dir, ignore_errors=True)

        # 6) cp1252 redirected stdout MUST succeed on pockettrip validate (both EN and ZH)
        env_cp = dict(os.environ)
        env_cp["PYTHONIOENCODING"] = "cp1252"
        env_cp.pop("PYTHONUTF8", None)
        for demo in ("trips/demo-minimal-1d/trip.json", "trips/demo-tokyo-yokohama-4d/trip.json"):
            p_cp = subprocess.run(
                [sys.executable, "-m", "pockettrip", "validate", demo],
                capture_output=True,
                cwd=str(PROJECT_ROOT),
                env=env_cp,
            )
            self.assertEqual(p_cp.returncode, 0, f"cp1252 validate failed for {demo}: {p_cp.stderr.decode('utf-8', errors='replace')}")


        # 7) pockettrip._scripts_dir() MUST NOT discover executable code from Path.cwd()
        from pockettrip import cli as pt_cli
        with tempfile.TemporaryDirectory(prefix="pt-untrusted-cwd-") as untrusted_cwd:
            fake_scripts = Path(untrusted_cwd) / ".agents" / "skills" / "travel-planner" / "scripts"
            fake_scripts.mkdir(parents=True, exist_ok=True)
            (fake_scripts / "travel_cli.py").write_text("raise RuntimeError('POISONED')\n", encoding="utf-8")
            prev_cwd = os.getcwd()
            try:
                os.chdir(untrusted_cwd)
                resolved_sdir = pt_cli._scripts_dir()
                self.assertNotEqual(resolved_sdir.resolve(), fake_scripts.resolve())
            finally:
                os.chdir(prev_cwd)

        # 8) cmd_init lexical link guard rejects linked trips/ directory BEFORE mkdir
        from unittest import mock
        import travel_cli as tcli
        with tempfile.TemporaryDirectory(prefix="pt-link-ws-") as lws_str:
            lws = Path(lws_str)
            linked_trips = lws / "trips"
            linked_trips.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(tcli, "RAW_PROJECT_ROOT", lws), \
                 mock.patch.object(tcli, "TRIPS_ROOT", linked_trips), \
                 mock.patch.object(tcli, "_is_symlink_or_junction", side_effect=lambda p: Path(p) == linked_trips):
                import argparse
                init_args = argparse.Namespace(
                    slug="escape-test", template="minimal", lang="en", layout="portable",
                    title="", destination="", region="overseas", days=1,
                    dry_run=False, apply=True, brief=False, allow_cache=False,
                )
                with self.assertRaises(tcli.BoundaryError):
                    tcli.cmd_init(init_args)
            self.assertFalse((linked_trips / "escape-test").exists())

    # 17. Astra R2 P0 #1, P0 #3, P2 #28: Calendar legacy-UID in-place migration, failed create blocks delete, opaque IDs & EN fallback count
    def test_astra_r2_calendar_migration_failed_create_blocks_delete_opaque_ids_and_en_fallback(self) -> None:
        from calendar_sync import (
            apply_calendar_sync,
            build_calendar_milestones,
            build_event_body,
            legacy_logical_key,
            plan_calendar_sync,
            save_state,
        )
        from extras_export import export_ics
        from stop_policy import safe_public_entity_token

        # 1) Opaque token tightening: ticket numbers, long digits, uppercase PNR slugs & arbitrary 35-char IDs MUST hash
        for raw_bad in ("123-4567890123", "1234567890123", "bk-AB1234", "trp_PNR999", "x" * 35):
            tok = safe_public_entity_token("trp_demo_tyo4d", raw_bad)
            self.assertTrue(tok.startswith("ent-"), f"Expected opaque hash for {raw_bad!r}, got {tok!r}")
            self.assertNotIn(raw_bad, tok)
        # Safe internal IDs stay clean
        for raw_ok in ("trp_demo_tyo4d", "trp_a123456789bc", "bk-skytree", "flt-out", "stay-hostel", "d1-s01"):
            self.assertEqual(safe_public_entity_token("trp_demo_tyo4d", raw_ok), raw_ok)

        # Verify ICS and calendar_sync never emit ticket numbers in UIDs
        raw_tkt = _minimal_valid_trip()
        raw_tkt["trip_id"] = "1234567890123"
        raw_tkt["bookings"] = [
            {"id": "123-4567890123", "name": "Shinkansen", "action_by": "2027-04-01 09:00", "status": "Pending"}
        ]
        ms_tkt = build_calendar_milestones(raw_tkt)
        self.assertTrue(ms_tkt)
        for m in ms_tkt:
            self.assertNotIn("123-4567890123", m["travel_uid"])
            self.assertNotIn("1234567890123", m["travel_uid"])
        ics_tkt = export_ics(raw_tkt, self.test_dir / "tkt.ics").read_text(encoding="utf-8")
        self.assertNotIn("123-4567890123", ics_tkt)
        self.assertNotIn("1234567890123", ics_tkt)

        # 2) Historical 35-char booking ID migrates IN PLACE via update (ZERO delete, ZERO duplicate)
        long_bid = "booking_external_provider_legacy_35"
        raw_mig = _minimal_valid_trip()
        raw_mig["trip_id"] = "trp_mig_01"
        raw_mig["bookings"] = [
            {"id": long_bid, "name": "Ghibli Museum", "action_by": "2027-04-01 09:00", "zone": "Asia/Tokyo", "status": "Pending"}
        ]
        ms_mig = build_calendar_milestones(raw_mig)
        self.assertEqual(len(ms_mig), 1)
        new_uid = ms_mig[0]["travel_uid"]
        old_uid = legacy_logical_key("trp_mig_01", long_bid, "action-by", "1")
        self.assertNotEqual(new_uid, old_uid)
        self.assertIn(old_uid, ms_mig[0]["legacy_uids"])

        # Seed historical remote event + historical sync state using old_uid
        old_m = dict(ms_mig[0], logical_key=old_uid, travel_uid=old_uid)
        old_body = build_event_body(old_m)
        old_body["id"] = "rem-old-1"

        class _FakeProvider:
            def __init__(self, initial, fail_creates=False):
                self.events = {e["id"]: dict(e) for e in initial}
                self.fail_creates = fail_creates
                self.deleted = []
                self.updated = []
                self.created = []

            def is_available(self):
                return True

            def list_managed_events(self, cal_id):
                return list(self.events.values())

            def get_event(self, cal_id, eid):
                return self.events.get(eid)

            def create_event(self, cal_id, ev):
                if self.fail_creates:
                    raise RuntimeError("simulated_create_reject")
                eid = f"rem-new-{len(self.created) + 1}"
                rec = dict(ev, id=eid)
                self.events[eid] = rec
                self.created.append(eid)
                return rec

            def update_event(self, cal_id, eid, ev):
                rec = dict(ev, id=eid)
                self.events[eid] = rec
                self.updated.append(eid)
                return rec

            def delete_event(self, cal_id, eid):
                self.deleted.append(eid)
                self.events.pop(eid, None)

        save_state(
            self.test_dir,
            {
                "schema_version": 1,
                "trip_id": "trp_mig_01",
                "account": "",
                "calendar_id": "primary",
                "events": {
                    old_uid: {
                        "travel_uid": old_uid,
                        "remote_event_id": "rem-old-1",
                        "payload_hash": old_m["payload_hash"],
                        "content_hash": old_m["content_hash"],
                        "status": "synced",
                        "summary": old_m["summary"],
                    }
                },
            },
        )
        prov_mig = _FakeProvider([old_body])
        plan_mig = plan_calendar_sync(raw_mig, trip_dir=self.test_dir, provider=prov_mig)
        self.assertEqual(plan_mig["counts"]["update"], 1)
        self.assertEqual(plan_mig["counts"]["delete"], 0)
        self.assertEqual(plan_mig["counts"]["create"], 0)
        res_mig = apply_calendar_sync(plan_mig, prov_mig, trip_dir=self.test_dir, trip=raw_mig)
        self.assertTrue(res_mig["ok"])
        self.assertEqual(prov_mig.updated, ["rem-old-1"])
        self.assertEqual(prov_mig.deleted, [])
        self.assertEqual(prov_mig.created, [])
        # State now binds new_uid and popped old_uid
        st_after = json.loads((self.test_dir / ".review" / "calendar-sync-state.json").read_text(encoding="utf-8"))
        self.assertIn(new_uid, st_after["events"])
        self.assertNotIn(old_uid, st_after["events"])

        # 3) Failed create MUST block dependent deletes in the same run (never lose existing reminders!)
        raw_replace = copy.deepcopy(raw_mig)
        raw_replace["bookings"] = [
            {"id": "bk-replacement", "name": "New Ticket", "action_by": "2027-04-02 10:00", "zone": "Asia/Tokyo", "status": "Pending"}
        ]
        prov_fail = _FakeProvider([prov_mig.events["rem-old-1"]], fail_creates=True)
        plan_rep = plan_calendar_sync(raw_replace, trip_dir=self.test_dir, provider=prov_fail)
        res_rep = apply_calendar_sync(plan_rep, prov_fail, trip_dir=self.test_dir, trip=raw_replace)
        self.assertFalse(res_rep["ok"])
        self.assertEqual(prov_fail.deleted, [], "Failed create MUST block delete of existing remote reminder")
        self.assertIn("rem-old-1", prov_fail.events)

        # 4) Fallback ICS on English demo reports actual merged VEVENT count & English summaries/alarms
        en_demo_path = PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d-en" / "trip.json"
        en_demo = json.loads(en_demo_path.read_text(encoding="utf-8"))
        en_plan = plan_calendar_sync(en_demo)

        class _OfflineProvider:
            def is_available(self):
                return False

        en_dir = self.test_dir / "en_fb"
        en_dir.mkdir(parents=True, exist_ok=True)
        en_ics_target = en_dir / "exports" / "en-fallback.ics"
        fb = apply_calendar_sync(en_plan, _OfflineProvider(), trip_dir=en_dir, fallback_ics_path=en_ics_target, trip=en_demo)
        self.assertTrue(fb["ok"])
        fb_txt = en_ics_target.read_text(encoding="utf-8")
        actual_vevents = sum(1 for ln in fb_txt.splitlines() if ln.strip() == "BEGIN:VEVENT")
        self.assertEqual(fb["event_count"], actual_vevents)
        self.assertNotIn("抢票/办理截止", fb_txt)
        self.assertNotIn("提前1小时提醒", fb_txt)
        self.assertIn("Booking deadline:", fb_txt)

    # 18. Astra R2 P0 #2, P1 #26, P2 #27: Full-HTML status scrubbing (imap_stops/stay/flight), MD budget normalization & EN defaults
    def test_astra_r2_status_scrubbing_md_budget_and_en_defaults(self) -> None:
        from handbook import render_handbook
        from markdown_export import render_itinerary_markdown
        from schema_model import collect_pending_assumptions

        raw = _minimal_valid_trip()
        raw["lang"] = "en"
        raw["days"][0]["date"] = "TBD"
        raw["days"][0]["stops"][0]["status"] = "Confirmed Order ID: FAKE42"
        raw["days"][0]["meals"] = [
            {"meal_id": "d1-m01", "picks": [{"name": "Ramen Shop", "lat": 35.66, "lon": 139.70}]}
        ]
        raw["stays"] = [
            {
                "id": "stay-01",
                "name": "Test Inn",
                "nights": ["TBD"],
                "status": "Booked PNR=AB1234",
                "location": "Shinjuku",
                "lat": 35.69,
                "lon": 139.70,
            }
        ]
        raw["days"][0]["stay_id"] = "stay-01"
        raw["flights"] = [
            {
                "flight_id": "flt-01",
                "carrier": "NH",
                "flight_no": "NH848",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T09:00",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T13:00",
                "arr_tz": "Asia/Tokyo",
                "dep_terminal": "T2 Order ID: FAKE42",
                "status": "Booked PNR=AB1234",
            }
        ]
        raw["budget"] = {
            "currency": "USD",
            "items": [
                {"label": "Flights", "amount": "500", "note": "Round trip"},
                {"label": "Hotel", "amount": "300", "note": "3 nights"},
            ],
        }
        trip = normalize_trip(raw)
        html_txt = render_handbook(trip, {"palette": trip.get("_palette") or {}, "art": lambda _: ""})
        self.assertNotIn("FAKE42", html_txt)
        self.assertNotIn("AB1234", html_txt)
        # EN untimed meal must not fall back to Chinese "用餐"
        self.assertNotIn(">用餐<", html_txt)

        # EN TBD assumptions must not emit Chinese strings
        assumptions = collect_pending_assumptions(trip)
        self.assertTrue(assumptions)
        for a in assumptions:
            for k in ("scope", "item", "status"):
                self.assertFalse(re.search(r"[\u4e00-\u9fff]", str(a.get(k) or "")), f"CJK in EN assumption: {a}")

        # Markdown budget renders standard label/amount AND breakdown-only budgets cleanly (no blank rows)
        md_txt = render_itinerary_markdown(trip)
        self.assertNotIn("FAKE42", md_txt)
        self.assertNotIn("AB1234", md_txt)
        self.assertIn("| Flights | 500 | Round trip |", md_txt)
        self.assertIn("| Hotel | 300 | 3 nights |", md_txt)

        raw_bd = copy.deepcopy(raw)
        raw_bd["budget"] = {"currency": "JPY", "breakdown": [{"name": "Transit", "estimate": "3000", "note": "Metro"}]}
        md_bd = render_itinerary_markdown(normalize_trip(raw_bd))
        self.assertIn("| Transit | 3000 | Metro |", md_bd)

    # 19. Astra R2 P0 #6: playwright_env.cjs MUST ignore workspace-local node_modules
    def test_astra_r2_playwright_env_ignores_workspace_node_modules(self) -> None:
        env_script = PROJECT_ROOT / ".agents" / "skills" / "travel-planner" / "scripts" / "playwright_env.cjs"
        trusted_nm = PROJECT_ROOT / "node_modules"
        with tempfile.TemporaryDirectory(prefix="pt-poison-ws-") as ws_str:
            ws = Path(ws_str)
            poison = ws / "node_modules" / "playwright-core"
            poison.mkdir(parents=True, exist_ok=True)
            (poison / "index.js").write_text("throw new Error('POISONED_WORKSPACE_PLAYWRIGHT');\n", encoding="utf-8")

            # 1) With POCKETTRIP_HOME=<poisoned_ws> and POCKETTRIP_NODE_MODULES=<trusted>, must NOT load poisoned module
            env1 = dict(os.environ)
            env1["POCKETTRIP_HOME"] = str(ws)
            env1["POCKETTRIP_NODE_MODULES"] = str(trusted_nm)
            p1 = subprocess.run(
                ["node", "-e", f"const m = require({json.dumps(str(env_script))}); console.log(typeof m.playwrightRuntime().launch);"],
                cwd=str(ws),
                env=env1,
                capture_output=True,
                text=True,
            )
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(p1.stdout.strip(), "function")

            # 2) Simulated wheel (_bundled/scripts) with NO POCKETTRIP_NODE_MODULES and poisoned workspace MUST fail closed, never execute poisoned code!
            sim_pkg = ws / "fake_site" / "pockettrip" / "_bundled" / "scripts"
            sim_pkg.mkdir(parents=True, exist_ok=True)
            sim_env = sim_pkg / "playwright_env.cjs"
            sim_env.write_text(env_script.read_text(encoding="utf-8"), encoding="utf-8")
            env2 = dict(os.environ)
            env2["POCKETTRIP_HOME"] = str(ws)
            env2.pop("POCKETTRIP_NODE_MODULES", None)
            env2.pop("TRAVEL_NODE_MODULES", None)
            p2 = subprocess.run(
                ["node", "-e", f"const m = require({json.dumps(str(sim_env))}); m.playwrightRuntime();"],
                cwd=str(ws),
                env=env2,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(p2.returncode, 0)
            self.assertNotIn("POISONED_WORKSPACE_PLAYWRIGHT", p2.stderr)

    # 20. Astra R2 P0 #7, P1 #10, P1 #11, P1 #12, P1 #21: Gate privacy contradictions, singleton hashRouting, manifest trip_id, v4 digest & cmd_status
    def test_astra_r2_gate_privacy_hash_manifest_tid_v4_digest_and_status(self) -> None:
        from gate import (
            _sanitize_verify_summary,
            legacy_plan_digest_v2,
            legacy_plan_digest_v3,
            record_build_manifest,
            verify_build_manifest_match,
            verify_persisted_verify_receipt,
            verify_receipt_path,
        )

        # 1) Missing checks.privacy with partial legacy v5PrivacyAndComponents + unexpected tripDataKeys -> FAIL
        s1 = _sanitize_verify_summary({
            "ok": True,
            "failures": [],
            "checks": {"v5PrivacyAndComponents": {"badQueryLinks": [], "tripDataKeys": ["search_index", "secret"]}},
        })
        self.assertEqual(s1["check_codes"].get("privacy"), "FAIL")

        # 2) Direct checks.privacy with ok=True, leaks=[], nonempty badQueryLinks -> FAIL
        s2 = _sanitize_verify_summary({
            "ok": True,
            "failures": [],
            "checks": {"privacy": {"ok": True, "leaks": [], "badQueryLinks": ["dom.a:evil(private-path)"]}},
        })
        self.assertEqual(s2["check_codes"].get("privacy"), "FAIL")

        # 3) Contradiction between checks.privacy ok=True and v5PrivacyAndComponents.labeledSecrets non-empty -> FAIL
        s3 = _sanitize_verify_summary({
            "ok": True,
            "failures": [],
            "checks": {
                "privacy": {"ok": True, "leaks": []},
                "v5PrivacyAndComponents": {"badQueryLinks": [], "labeledSecrets": ["body:secret"], "tripDataKeys": ["search_index"]},
            },
        })
        self.assertEqual(s3["check_codes"].get("privacy"), "FAIL")

        # 4) hashRouting requires exact singleton arrays including skipActive == ["day-1"]
        for bad_hr in (
            {"ok": True, "day1Active": ["day-1"], "overviewActive": ["overview"]},  # omitted skipActive
            {"ok": True, "day1Active": ["day-1"], "skipActive": ["overview"], "overviewActive": ["overview"]},
            {"ok": True, "day1Active": ["day-1", "overview"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
        ):
            s_hr = _sanitize_verify_summary({"ok": True, "failures": [], "checks": {"hashRouting": bad_hr}})
            self.assertEqual(s_hr["check_codes"].get("hash_routing"), "FAIL", f"Must reject {bad_hr}")
        s_hr_ok = _sanitize_verify_summary({
            "ok": True, "failures": [],
            "checks": {"hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]}},
        })
        self.assertEqual(s_hr_ok["check_codes"].get("hash_routing"), "PASS")

        # 5) v4 plan_digest reflects home_zone AND stop cancelled status while frozen v2/v3 stay invariant!
        raw_d = _minimal_valid_trip()
        raw_d["home_zone"] = "Asia/Tokyo"
        t_base = normalize_trip(copy.deepcopy(raw_d))
        raw_tz = copy.deepcopy(raw_d)
        raw_tz["home_zone"] = "America/Los_Angeles"
        t_tz = normalize_trip(raw_tz)
        self.assertNotEqual(plan_digest(t_base), plan_digest(t_tz))
        self.assertEqual(legacy_plan_digest_v3(t_base), legacy_plan_digest_v3(t_tz))
        self.assertEqual(legacy_plan_digest_v2(t_base), legacy_plan_digest_v2(t_tz))

        raw_can = copy.deepcopy(raw_d)
        raw_can["days"][0]["stops"][0]["status"] = "cancelled"
        t_can = normalize_trip(raw_can)
        self.assertNotEqual(plan_digest(t_base), plan_digest(t_can))
        self.assertEqual(legacy_plan_digest_v3(t_base), legacy_plan_digest_v3(t_can))

        # 6) verify_build_manifest_match rejects missing manifest.trip_id when trip has persisted trip_id
        self.trip_path.write_text(json.dumps(raw_d, ensure_ascii=False, indent=2), encoding="utf-8")
        html_p = self.test_dir / "定稿" / "行程总规划.html"
        html_p.parent.mkdir(parents=True, exist_ok=True)
        html_p.write_text("<html><body>ok</body></html>", encoding="utf-8")
        m_p = record_build_manifest(self.test_dir, t_base, files={"handbook_html": html_p})
        m_doc = json.loads(m_p.read_text(encoding="utf-8"))
        m_doc.pop("trip_id", None)
        m_p.write_text(json.dumps(m_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok_m, _, _ = verify_build_manifest_match(m_p, html_p, trip=t_base)
        self.assertFalse(ok_m, "Manifest missing trip_id must fail match when trip has persisted trip_id")

        # Restore valid manifest & test cmd_status rejecting synthetic privacy=FAIL receipt and unconfirmed draft!
        m_p = record_build_manifest(self.test_dir, t_base, files={"handbook_html": html_p})
        draft_dir = self.test_dir / "初稿"
        draft_dir.mkdir(parents=True, exist_ok=True)
        roles = {}
        for rk, fn in (("proposal_pdf", "方案.pdf"), ("overview_png", "总路线图.png"), ("interactive_map_html", "路线互动图.html")):
            rp = draft_dir / fn
            rp.write_bytes(b"stub")
            roles[rk] = rp
        record_draft_receipt(self.test_dir, t_base, roles)  # NOTE: unconfirmed!
        v_p = verify_receipt_path(self.test_dir, "full")
        from gate import file_sha256
        bad_vrec = {
            "schema": 1,
            "kind": "verify_receipt",
            "ok": True,
            "trip_id": t_base["trip_id"],
            "plan_digest": plan_digest(t_base),
            "variant": "full",
            "verified_at": "2027-04-16T10:00:00+00:00",
            "html_rel": "定稿/行程总规划.html",
            "html_sha256": file_sha256(html_p),
            "manifest_rel": ".review/build-manifest-full.json",
            "manifest_sha256": file_sha256(m_p),
            "manifest_matched": True,
            "source_matched": True,
            "summary": {"failure_count": 1, "check_codes": {"privacy": "FAIL"}},
        }
        v_p.write_text(json.dumps(bad_vrec, ensure_ascii=False, indent=2), encoding="utf-8")
        ok_v, _, _ = verify_persisted_verify_receipt(self.test_dir, t_base, m_p, html_p, v_p)
        self.assertFalse(ok_v)
        _, st_out, _ = self._run_cli("status", str(self.trip_path), "--allow-cache")
        st_json = json.loads(st_out)
        self.assertFalse(st_json["verify"]["current"])
        self.assertNotEqual(st_json["next_action"], "ready")

        # Even if verify receipt had all PASS codes, unconfirmed draft MUST NOT return next_action == "ready"
        good_codes = {
            "viewport_sweep": "PASS", "nav_from_current_location": "PASS", "mobile_day1_screen1": "PASS",
            "meal_single_select": "NA", "done_auto_group": "PASS", "dark_mode_toggle": "PASS",
            "offline_map": "PASS", "privacy": "PASS", "hash_routing": "PASS", "source_digest": "PASS",
        }
        bad_vrec["summary"] = {"failure_count": 0, "check_codes": good_codes}
        v_p.write_text(json.dumps(bad_vrec, ensure_ascii=False, indent=2), encoding="utf-8")
        _, st_unconf, _ = self._run_cli("status", str(self.trip_path), "--allow-cache")
        self.assertEqual(json.loads(st_unconf)["next_action"], "confirm_and_run_final")

    # 21. Astra R2 P1 #9, #13-#18, #23-#25, #27-#28: time_calc, validator, schema_model, extras, geo_nav, interactive_map, CLI paths, final ownership, lexical --workspace, quotes & serve
    def test_astra_r2_time_validator_extras_geo_imap_cli_ownership_quotes_and_serve(self) -> None:
        from unittest import mock
        from calendar_sync import build_calendar_milestones
        from extras_export import export_ics, export_xlsx
        from geo_nav import is_mainland_china, place_nav_links
        import interactive_map as imap_mod
        import openpyxl
        from quotes import watch_schedule_hint
        from schema_model import stop_bookings
        from time_calc import parse_booking_deadline
        import travel_cli as tcli
        from validator import validate_trip

        # 1) time_calc.parse_booking_deadline: fractional Z, malformed suffix, local seconds preserved
        p_z = parse_booking_deadline("2027-04-01T09:00:00.000Z", fallback_zone="Asia/Shanghai")
        self.assertEqual(p_z["kind"], "timed")
        self.assertEqual(p_z["utc_dt"].strftime("%Y-%m-%dT%H:%M:%SZ"), "2027-04-01T09:00:00Z")
        p_bad = parse_booking_deadline("2027-04-01Tinvalid", fallback_zone="Asia/Shanghai")
        self.assertEqual(p_bad["kind"], "invalid")
        p_sec = parse_booking_deadline("2027-04-01T09:15:30", zone="Asia/Tokyo")
        self.assertEqual(p_sec["kind"], "timed")
        self.assertEqual(p_sec["local_dt"].second, 30)

        # Both ICS & calendar_sync agree on 09:00 UTC for .000Z
        raw_dl = _minimal_valid_trip()
        raw_dl["bookings"] = [
            {"id": "bk-z", "name": "Fractional Z", "action_by": "2027-04-01T09:00:00.000Z", "status": "Pending"},
            {"id": "bk-bad", "name": "Malformed", "action_by": "2027-04-01Tinvalid", "status": "Pending"},
        ]
        ics_dl = export_ics(raw_dl, self.test_dir / "dl.ics").read_text(encoding="utf-8")
        self.assertIn("DTSTART:20270401T090000Z", ics_dl)
        self.assertNotIn("Malformed", ics_dl)
        ms_dl = build_calendar_milestones(raw_dl)
        self.assertEqual(len(ms_dl), 1)
        self.assertTrue(ms_dl[0]["start"].startswith("2027-04-01T09:00"))

        # 2) Multiple HND flights trigger ambiguity warnings, never a guessed deadline conflict.
        raw_val = _minimal_valid_trip()
        raw_val["flights"] = [
            {"flight_id": "flt-am", "flight_no": "NH101", "dep_iata": "HND", "arr_iata": "CTS", "dep_local": "2027-04-10T07:00", "dep_tz": "Asia/Tokyo", "arr_local": "2027-04-10T08:30", "arr_tz": "Asia/Tokyo"},
            {"flight_id": "flt-pm", "flight_no": "NH202", "dep_iata": "HND", "arr_iata": "PVG", "dep_local": "2027-04-10T17:00", "dep_tz": "Asia/Tokyo", "arr_local": "2027-04-10T19:30", "arr_tz": "Asia/Tokyo"},
        ]
        raw_val["days"][0]["stops"] = [
            {"stop_id": "d1-s01", "name": "HND Check-in", "start": "15:00", "end": "16:00", "deadline": "16:00 截载", "iata": "HND", "lat": 35.5494, "lon": 139.7798},
        ]
        rep_amb = validate_trip(normalize_trip(raw_val))
        self.assertFalse(any(i.code == "DEADLINE_AFTER_FLIGHT_DEP" for i in rep_amb.errors + rep_amb.warnings))
        self.assertTrue(any(w.code == "AMBIGUOUS_FLIGHT_DEADLINE" for w in rep_amb.warnings), rep_amb.warnings)

        # A +1 day cutoff after departure and unresolved auxiliary references must warn.
        raw_val2 = copy.deepcopy(raw_val)
        raw_val2["days"][0]["stops"] = [
            {"stop_id": "d1-s01", "name": "Late Cutoff", "flight_id": "flt-pm", "start": "16:00", "deadline": "01:00+1 截载", "lat": 35.5494, "lon": 139.7798},
            {"stop_id": "d1-s02", "name": "Dangling", "flight_id": "flt-nope", "booking_id": "bk-nope", "start": "16:30", "lat": 35.5494, "lon": 139.7798},
        ]
        rep_warn = validate_trip(normalize_trip(raw_val2))
        self.assertTrue(rep_warn.ok, rep_warn.errors)
        warn_codes = {w.code for w in rep_warn.warnings}
        self.assertIn("DEADLINE_AFTER_FLIGHT_DEP", warn_codes)
        self.assertIn("BROKEN_STOP_FLIGHT_REF", warn_codes)
        self.assertIn("BROKEN_BOOKING_REF", warn_codes)

        # 3) schema_model.stop_bookings resolves singular booking_id; extras_export ignores dangling ref; range-only XLSX preserves range!
        raw_sb = _minimal_valid_trip()
        raw_sb["bookings"] = [{"booking_id": "bk-one", "name": "TeamLab", "status": "Confirmed"}]
        raw_sb["days"][0]["stops"][0]["booking_id"] = "bk-one"
        raw_sb["days"][0]["stops"][1]["booking_id"] = "bk-ghost"
        resolved_bks = stop_bookings(raw_sb, raw_sb["days"][0]["stops"][0])
        self.assertEqual(len(resolved_bks), 1)
        self.assertEqual(resolved_bks[0]["name"], "TeamLab")
        ics_sb = export_ics(raw_sb, self.test_dir / "sb.ics").read_text(encoding="utf-8")
        self.assertIn(raw_sb["days"][0]["stops"][0]["name"], ics_sb)
        self.assertNotIn(raw_sb["days"][0]["stops"][1]["name"], ics_sb)

        zh_demo = json.loads((PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d" / "trip.json").read_text(encoding="utf-8"))
        xlsx_p = export_xlsx(zh_demo, self.test_dir / "range.xlsx")
        wb = openpyxl.load_workbook(xlsx_p, data_only=False)
        ws = wb["预算明细"]
        total_val = str(ws.cell(row=ws.max_row, column=2).value or "")
        self.assertNotIn("=SUM(", total_val)
        self.assertIn("2,500", total_val)

        # 4) geo_nav: HK/MO/TW inside region="China" MUST route to Google Maps (NOT Amap!), Shanghai routes to Amap
        self.assertFalse(is_mainland_china(city="Hong Kong", region="China", lat=22.3193, lon=114.1694))
        self.assertFalse(is_mainland_china(city="Macau", region="China", lat=22.1987, lon=113.5439))
        self.assertFalse(is_mainland_china(city="Taipei", region="中国", lat=25.0330, lon=121.5654))
        self.assertTrue(is_mainland_china(city="Shanghai", region="China", lat=31.2304, lon=121.4737))
        hk_nav = place_nav_links(name="Victoria Peak", city="Hong Kong", region="China", lat=22.2759, lon=114.1455)
        self.assertEqual(hk_nav["provider"], "google")

        # 5) interactive_map.py: canonical is_optional_stop, offline-first (no startup esriLayer.addTo), fail-closed missing Leaflet
        raw_im = _minimal_valid_trip()
        raw_im["days"][0]["stops"][1]["status"] = "Optional"
        im_html = imap_mod.render_interactive_map(normalize_trip(raw_im))
        self.assertNotIn("cdn.jsdelivr.net", im_html)
        self.assertNotIn("esriLayer.addTo(map);\n    document.getElementById", im_html)
        td_raw = im_html.split('<script id="trip-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        td_obj = json.loads(td_raw)
        self.assertTrue(td_obj["days"][0]["stops"][1]["optional"])
        with mock.patch.object(imap_mod, "_VENDOR_LEAFLET", self.test_dir / "nonexistent-leaflet"):
            with self.assertRaises(FileNotFoundError):
                imap_mod._leaflet_assets()

        # 6) _resolve_workspace_path_args: boolean fallback_ics stays False; intake --trip-dir & city-cards --archive resolve to workspace
        import argparse
        with tempfile.TemporaryDirectory(prefix="pt-ws-arg-") as ws_a:
            ws_p = Path(ws_a)
            with mock.patch.dict(os.environ, {"POCKETTRIP_HOME": str(ws_p)}), \
                 mock.patch.object(tcli, "RAW_PROJECT_ROOT", ws_p):
                sc_ns = argparse.Namespace(trip=Path("trips/a/trip.json"), fallback_ics=False)
                tcli._resolve_workspace_path_args(sc_ns)
                self.assertIs(sc_ns.fallback_ics, False)
                self.assertEqual(sc_ns.trip, ws_p / "trips/a/trip.json")
                in_ns = argparse.Namespace(raw_file=Path("notes.md"), trip_dir=Path("trips/new-trip"))
                tcli._resolve_workspace_path_args(in_ns)
                self.assertEqual(in_ns.trip_dir, ws_p / "trips/new-trip")
                cc_ns = argparse.Namespace(archive=Path("trips/a/trip.json"))
                tcli._resolve_workspace_path_args(cc_ns)
                self.assertEqual(cc_ns.archive, ws_p / "trips/a/trip.json")

        # 7) cmd_final ownership preservation across full (+pdf) -> html-only -> full (-pdf)
        raw_own = _minimal_valid_trip()
        raw_own["output_layout"] = "portable"
        raw_own["bookings"] = [{"id": "bk-1", "name": "Shibuya Sky", "requirement": "Must book", "action": "Book"}]
        self.trip_path.write_text(json.dumps(raw_own, ensure_ascii=False, indent=2), encoding="utf-8")
        t_own, _, _ = load_trip_with_context(self.trip_path, allow_cache=True)
        dr_dir = self.test_dir / "draft"
        dr_dir.mkdir(parents=True, exist_ok=True)
        dr_roles = {}
        for rk, fn in (("proposal_pdf", "proposal.pdf"), ("overview_png", "overview-map.png"), ("interactive_map_html", "interactive-map.html")):
            rp = dr_dir / fn
            rp.write_bytes(b"stub")
            dr_roles[rk] = rp
        record_draft_receipt(self.test_dir, t_own, dr_roles)
        # Step A: full build WITH bookings PDF
        self._run_cli("final", str(self.trip_path), "--confirmed", "--with-bookings-pdf", "--allow-cache")
        final_dir = self.test_dir / "final"
        pdf_file = final_dir / "reservations-checklist.pdf"
        self.assertTrue(pdf_file.is_file())
        untracked_pdf = final_dir / "my-extra.pdf"
        untracked_pdf.write_bytes(b"%PDF-1.4 user-extra")
        # Step B: --html-only rebuild MUST preserve ownership in prior_owned_files AND keep pdf_file on disk
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache")
        self.assertTrue(pdf_file.is_file())
        m_mid = json.loads(build_manifest_path(self.test_dir, "full").read_text(encoding="utf-8"))
        self.assertIn("bookings_pdf", m_mid.get("prior_owned_files", {}))
        # Step C: full build WITHOUT --with-bookings-pdf MUST delete unchanged pdf_file while preserving untracked_pdf!
        self._run_cli("final", str(self.trip_path), "--confirmed", "--allow-cache")
        self.assertFalse(pdf_file.exists(), "Stale unchanged PDF from before --html-only must be cleaned up on full rebuild")
        self.assertTrue(untracked_pdf.is_file(), "Untracked user PDF must be preserved")
        # Verify modified PDF after html-only is NOT deleted
        self._run_cli("final", str(self.trip_path), "--confirmed", "--with-bookings-pdf", "--allow-cache")
        self.assertTrue(pdf_file.is_file())
        pdf_file.write_bytes(b"%PDF-1.4 user-modified-after-full")
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache")
        self._run_cli("final", str(self.trip_path), "--confirmed", "--allow-cache")
        self.assertTrue(pdf_file.is_file(), "User-modified PDF must NEVER be deleted")

        # 8) pockettrip --workspace preserves lexical path (does NOT resolve symlink/junction before setting POCKETTRIP_HOME)
        from pockettrip import cli as pt_cli
        captured_env = {}
        with mock.patch("travel_cli.main", side_effect=lambda: captured_env.update(home=os.environ.get("POCKETTRIP_HOME"))):
            prev_home = os.environ.get("POCKETTRIP_HOME")
            try:
                fake_link = os.path.join(str(self.test_dir), "lexical-link-ws")
                pt_cli.main(["--workspace", fake_link, "doctor"])
                self.assertEqual(captured_env.get("home"), os.path.abspath(fake_link))
            finally:
                if prev_home is None:
                    os.environ.pop("POCKETTRIP_HOME", None)
                else:
                    os.environ["POCKETTRIP_HOME"] = prev_home

        # 9) quotes.watch_schedule_hint uses installed pockettrip + --workspace
        hint = watch_schedule_hint(self.trip_path)
        self.assertTrue(hint["command"].startswith("pockettrip --workspace "))
        self.assertNotIn("travel_cli.py", hint["command"])
        self.assertIn("--run --apply", hint["command"])

        # 10) cmd_serve: IPv6 loopback binds with bracketed URL + lan_mode=False; concrete non-loopback IP sets lan_mode=True + LAN warning; invalid host exits 2
        _, srv_out, _ = self._run_cli("serve", str(self.trip_path), "--host", "::1", "--port", "0", "--timeout", "0.2", "--allow-cache")
        srv_json = json.loads(srv_out)
        self.assertFalse(srv_json["lan_mode"])
        self.assertIn("http://[::1]:", srv_json["url"])
        self._run_cli("serve", str(self.trip_path), "--host", "nonexistent.invalid.host.example", "--port", "0", "--timeout", "0.2", "--allow-cache", expect=2)

        class _FakeLanSrv:
            def __init__(self, addr, handler):
                self.server_address = (addr[0], 8123)
            def serve_forever(self, poll_interval=0.1):
                return None
            def shutdown(self):
                return None
            def server_close(self):
                return None

        import io as _io
        lan_buf = _io.StringIO()
        with mock.patch("http.server.ThreadingHTTPServer", _FakeLanSrv), \
             mock.patch("sys.stdout", lan_buf):
            rc_lan = tcli.cmd_serve(argparse.Namespace(
                trip=self.trip_path, html=None, host="192.168.1.50", port=0, timeout=0, once=False, allow_cache=True
            ))
        self.assertEqual(rc_lan, 0)
        lan_info = json.loads(lan_buf.getvalue())
        self.assertTrue(lan_info["lan_mode"])
        self.assertIn("LAN mode active", lan_info["hint"])
        self.assertEqual(lan_info["url"], "http://192.168.1.50:8123/")

    # 21. Astra R3 P0 #1-#4 & P1 #9-#12: calendar ownership, legacy occ, retry delete guard, deadlines, single-token, manual-edit & seconds
    def test_astra_r3_calendar_ownership_migration_retries_and_deadlines(self) -> None:
        from calendar_sync import (
            apply_calendar_sync,
            build_calendar_milestones,
            build_event_body,
            legacy_logical_key,
            plan_calendar_sync,
            save_state,
            trip_identity,
        )
        from extras_export import export_ics
        from time_calc import parse_booking_deadline
        from validator import validate_trip

        class _SharedFakeProvider:
            def __init__(self, initial=None, *, fail_creates=False):
                self.events = {e["id"]: dict(e) for e in (initial or [])}
                self.fail_creates = fail_creates
                self.created = []
                self.updated = []
                self.deleted = []

            def is_available(self):
                return True

            def list_managed_events(self, cal_id):
                return list(self.events.values())

            def get_event(self, cal_id, eid):
                return self.events.get(eid)

            def create_event(self, cal_id, ev):
                if self.fail_creates:
                    raise RuntimeError("simulated_create_reject")
                eid = f"rem-{len(self.created) + 1}"
                rec = dict(ev, id=eid)
                self.events[eid] = rec
                self.created.append(eid)
                return rec

            def update_event(self, cal_id, eid, ev):
                rec = dict(ev, id=eid)
                self.events[eid] = rec
                self.updated.append(eid)
                return rec

            def delete_event(self, cal_id, eid):
                self.deleted.append(eid)
                self.events.pop(eid, None)

        # P0 #1: Two valid trips trip-museum and trip:museum with independent empty states MUST NOT hijack each other
        prov1 = _SharedFakeProvider()
        dir_a = self.test_dir / "trip_museum_dash"
        dir_b = self.test_dir / "trip_museum_colon"
        dir_a.mkdir(parents=True, exist_ok=True)
        dir_b.mkdir(parents=True, exist_ok=True)
        t_a = _minimal_valid_trip()
        t_a["trip_id"] = "trip-museum"
        t_a["bookings"] = [{"id": "bk-old", "name": "Museum A", "action_by": "2027-04-01 09:00", "zone": "Asia/Tokyo", "status": "Pending"}]
        t_b = _minimal_valid_trip()
        t_b["trip_id"] = "trip:museum"
        t_b["bookings"] = [{"id": "bk-old", "name": "Museum B", "action_by": "2027-04-02 10:00", "zone": "Asia/Tokyo", "status": "Pending"}]

        res_a = apply_calendar_sync(plan_calendar_sync(t_a, trip_dir=dir_a, provider=prov1), prov1, trip_dir=dir_a, trip=t_a)
        self.assertTrue(res_a["ok"])
        self.assertEqual(len(prov1.events), 1)
        orig_a_summary = prov1.events["rem-1"]["summary"]

        plan_b = plan_calendar_sync(t_b, trip_dir=dir_b, provider=prov1)
        self.assertEqual(plan_b["counts"]["update"], 0)
        self.assertGreaterEqual(plan_b["counts"]["conflict"], 1)
        apply_calendar_sync(plan_b, prov1, trip_dir=dir_b, trip=t_b)
        self.assertEqual(prov1.updated, [], "Unbound derived legacy alias MUST NOT update another trip's event")
        self.assertEqual(prov1.deleted, [])
        self.assertEqual(prov1.events["rem-1"]["summary"], orig_a_summary)

        # P0 #2: Historical occurrence numbers reconstructed independently (`booking 23` vs `booking-23`)
        dir_occ = self.test_dir / "trip_occ"
        dir_occ.mkdir(parents=True, exist_ok=True)
        t_occ = _minimal_valid_trip()
        t_occ["trip_id"] = "trp_occ01"
        t_occ["bookings"] = [
            {"id": "booking 23", "name": "Booking Space 23", "action_by": "2027-04-01 09:00", "zone": "Asia/Tokyo", "status": "Pending"},
            {"id": "booking-23", "name": "Booking Dash 23", "action_by": "2027-04-02 10:00", "zone": "Asia/Tokyo", "status": "Pending"},
        ]
        ms_occ = build_calendar_milestones(t_occ)
        self.assertEqual(len(ms_occ), 2)
        leg1 = legacy_logical_key("trp_occ01", "booking 23", "action-by", "1")
        leg2 = legacy_logical_key("trp_occ01", "booking-23", "action-by", "2")
        self.assertIn(leg1, ms_occ[0]["legacy_uids"])
        self.assertIn(leg2, ms_occ[1]["legacy_uids"])
        self.assertNotIn(leg1, ms_occ[1]["legacy_uids"])

        old_m1 = dict(ms_occ[0], logical_key=leg1, travel_uid=leg1)
        old_m2 = dict(ms_occ[1], logical_key=leg2, travel_uid=leg2)
        b1 = dict(build_event_body(old_m1), id="rem-occ-1")
        b2 = dict(build_event_body(old_m2), id="rem-occ-2")
        save_state(dir_occ, {
            "schema_version": 1,
            "trip_id": "trp_occ01",
            "account": "",
            "calendar_id": "primary",
            "events": {
                leg1: {"travel_uid": leg1, "remote_event_id": "rem-occ-1", "payload_hash": old_m1["payload_hash"], "content_hash": old_m1["content_hash"], "status": "synced", "summary": old_m1["summary"]},
                leg2: {"travel_uid": leg2, "remote_event_id": "rem-occ-2", "payload_hash": old_m2["payload_hash"], "content_hash": old_m2["content_hash"], "status": "synced", "summary": old_m2["summary"]},
            },
        })
        prov_occ = _SharedFakeProvider([b1, b2])
        res_occ = apply_calendar_sync(plan_calendar_sync(t_occ, trip_dir=dir_occ, provider=prov_occ), prov_occ, trip_dir=dir_occ, trip=t_occ)
        self.assertTrue(res_occ["ok"])
        self.assertEqual(sorted(prov_occ.updated), ["rem-occ-1", "rem-occ-2"])
        self.assertEqual(prov_occ.deleted, [])
        self.assertEqual(len(prov_occ.events), 2)

        # P0 #3: Failed-create protection MUST survive across identical retries (never delete original reminder on retry!)
        t_rep = copy.deepcopy(t_occ)
        t_rep["bookings"] = [
            {"id": "bk-new-rep", "name": "Replacement Booking", "action_by": "2027-04-03 11:00", "zone": "Asia/Tokyo", "status": "Pending"}
        ]
        prov_rep = _SharedFakeProvider(list(prov_occ.events.values()), fail_creates=True)
        r_rep1 = apply_calendar_sync(plan_calendar_sync(t_rep, trip_dir=dir_occ, provider=prov_rep), prov_rep, trip_dir=dir_occ, trip=t_rep)
        self.assertFalse(r_rep1["ok"])
        self.assertEqual(prov_rep.deleted, [])
        # Identical Run 2 retry MUST STILL preserve both original reminders and return ok=False!
        r_rep2 = apply_calendar_sync(plan_calendar_sync(t_rep, trip_dir=dir_occ, provider=prov_rep), prov_rep, trip_dir=dir_occ, trip=t_rep)
        self.assertFalse(r_rep2["ok"])
        self.assertEqual(prov_rep.deleted, [], "Retry after failed create MUST NOT delete original events")
        self.assertEqual(len(prov_rep.events), 2)

        # P0 #4 & P1 #12: Localized suffixes preserved, malformed timed tokens rejected, invalid active deadline protects existing reminder
        for good_dl in ("2027-04-01 18:00前", "2027-04-01 18:00.", "2027-04-01 18:00。"):
            p_good = parse_booking_deadline(good_dl, zone="Asia/Tokyo")
            self.assertEqual(p_good["kind"], "timed", f"Should parse {good_dl!r} as timed, got {p_good}")
        for bad_dl in ("2027-04-01T", "2027-04-01T ", "2027-04-01Tinvalid", "2027-04-01 18:00+05:75", "2027-04-01 25:00"):
            p_bad = parse_booking_deadline(bad_dl, zone="Asia/Tokyo")
            self.assertEqual(p_bad["kind"], "invalid", f"Should reject {bad_dl!r}, got {p_bad}")

        t_bad_dl = _minimal_valid_trip()
        t_bad_dl["trip_id"] = "trp_baddl01"
        t_bad_dl["bookings"] = [{"id": "bk-dl", "name": "Ticket", "action_by": "2027-04-01 18:00+05:75", "status": "Pending"}]
        v_bad = validate_trip(t_bad_dl)
        self.assertTrue(v_bad.ok, v_bad.errors)
        self.assertTrue(any(w.code == "INVALID_BOOKING_DEADLINE" for w in v_bad.warnings))

        # Previously synced booking edited to invalid deadline MUST NOT delete existing reminder!
        dir_dl = self.test_dir / "trip_baddl"
        dir_dl.mkdir(parents=True, exist_ok=True)
        t_good_dl = copy.deepcopy(t_bad_dl)
        t_good_dl["bookings"][0]["action_by"] = "2027-04-01 18:00前"
        prov_dl = _SharedFakeProvider()
        r_dl1 = apply_calendar_sync(plan_calendar_sync(t_good_dl, trip_dir=dir_dl, provider=prov_dl), prov_dl, trip_dir=dir_dl, trip=t_good_dl)
        self.assertTrue(r_dl1["ok"])
        self.assertEqual(len(prov_dl.events), 1)
        r_dl2 = apply_calendar_sync(plan_calendar_sync(t_bad_dl, trip_dir=dir_dl, provider=prov_dl), prov_dl, trip_dir=dir_dl, trip=t_bad_dl)
        self.assertFalse(r_dl2["ok"])
        self.assertEqual(prov_dl.deleted, [], "Unparseable active booking deadline MUST NOT delete existing reminder")
        self.assertEqual(len(prov_dl.events), 1)

        # P1 #9: No double tokenization for `my-trip`; unchanged resync is skip; removal deletes cleanly
        dir_mt = self.test_dir / "trip_mytrip"
        dir_mt.mkdir(parents=True, exist_ok=True)
        t_mt = _minimal_valid_trip()
        t_mt["trip_id"] = "my-trip"
        t_mt["bookings"] = [{"id": "bk-01", "name": "Pass", "action_by": "2027-04-01T09:00:30Z", "status": "Pending"}]
        mt_id = trip_identity(t_mt)
        ms_mt = build_calendar_milestones(t_mt)
        self.assertTrue(ms_mt[0]["travel_uid"].startswith(f"{mt_id}:"), f"Double tokenized: {mt_id} vs {ms_mt[0]['travel_uid']}")
        # P1 #11: Seconds preserved end-to-end across calendar_sync AND standalone export_ics
        self.assertIn("09:00:30", ms_mt[0]["start"])
        ics_sec = export_ics(t_mt, self.test_dir / "sec.ics").read_text(encoding="utf-8")
        self.assertIn("20270401T090030Z", ics_sec)

        prov_mt = _SharedFakeProvider()
        r_mt1 = apply_calendar_sync(plan_calendar_sync(t_mt, trip_dir=dir_mt, provider=prov_mt), prov_mt, trip_dir=dir_mt, trip=t_mt)
        self.assertTrue(r_mt1["ok"])
        self.assertEqual(r_mt1["counts"]["create"], 1)
        r_mt2 = apply_calendar_sync(plan_calendar_sync(t_mt, trip_dir=dir_mt, provider=prov_mt), prov_mt, trip_dir=dir_mt, trip=t_mt)
        self.assertTrue(r_mt2["ok"])
        self.assertEqual(r_mt2["counts"]["skip"], 1)
        self.assertEqual(r_mt2["counts"]["conflict"], 0)
        t_mt_rm = copy.deepcopy(t_mt)
        t_mt_rm["bookings"] = []
        r_mt3 = apply_calendar_sync(plan_calendar_sync(t_mt_rm, trip_dir=dir_mt, provider=prov_mt), prov_mt, trip_dir=dir_mt, trip=t_mt_rm)
        self.assertTrue(r_mt3["ok"])
        self.assertEqual(r_mt3["counts"]["delete"], 1)
        self.assertEqual(len(prov_mt.events), 0)

        # P1 #10: Description-only provider with missing `travel-content:` marker + intact local content_hash protects manual title edit
        dir_me = self.test_dir / "trip_manedit"
        dir_me.mkdir(parents=True, exist_ok=True)
        t_me = _minimal_valid_trip()
        t_me["trip_id"] = "trp_me01"
        t_me["bookings"] = [{"id": "booking_external_provider_legacy_35", "name": "Museum", "action_by": "2027-04-01 09:00", "zone": "Asia/Tokyo", "status": "Pending"}]
        ms_me = build_calendar_milestones(t_me)
        old_me_uid = legacy_logical_key("trp_me01", "booking_external_provider_legacy_35", "action-by", "1")
        old_me_m = dict(ms_me[0], logical_key=old_me_uid, travel_uid=old_me_uid)
        desc_only_ev = {
            "id": "rem-me-1",
            "summary": "[Travel] USER MANUALLY EDITED TITLE",
            "description": f"Notes\n\n---\ntravel-uid: {old_me_uid}\ntravel-hash: {old_me_m['payload_hash']}",
            "start": old_me_m["start"],
            "end": old_me_m["end"],
            "all_day": False,
        }
        save_state(dir_me, {
            "schema_version": 1,
            "trip_id": "trp_me01",
            "account": "",
            "calendar_id": "primary",
            "events": {
                old_me_uid: {
                    "travel_uid": old_me_uid,
                    "remote_event_id": "rem-me-1",
                    "payload_hash": old_me_m["payload_hash"],
                    "content_hash": old_me_m["content_hash"],
                    "status": "synced",
                    "summary": old_me_m["summary"],
                }
            },
        })
        prov_me = _SharedFakeProvider([desc_only_ev])
        plan_me = plan_calendar_sync(t_me, trip_dir=dir_me, provider=prov_me)
        self.assertEqual(plan_me["counts"]["update"], 0)
        self.assertEqual(plan_me["counts"]["conflict"], 1)
        apply_calendar_sync(plan_me, prov_me, trip_dir=dir_me, trip=t_me)
        self.assertEqual(prov_me.events["rem-me-1"]["summary"], "[Travel] USER MANUALLY EDITED TITLE")

    # 22. Astra R3 P0 #5-#6, P1 #13-#16, P1 #19-#22, P2 #24-#25
    def test_astra_r3_privacy_validator_geo_gate_cli_and_serve_hardening(self) -> None:
        import argparse
        import io as _io
        import travel_cli as tcli
        from extras_export import export_ics
        from gate import _sanitize_verify_summary, check_v3_upgrade, legacy_plan_digest_v3
        from geo_nav import is_mainland_china
        from handbook import render_handbook
        from home_pack import parse_home_pack
        from quotes import watch_schedule_hint
        from schema_model import normalize_trip
        from stop_policy import safe_public_entity_token
        from trip_identity import resolve_trip_identity
        from validator import validate_trip

        # P0 #5 & P0 #6: Sensitive flight_id, trip_id, days[].city & booking fallback scrubbed cleanly + lossless Home Pack restore
        raw_p = _minimal_valid_trip()
        raw_p["lang"] = "en"
        raw_p["trip_id"] = "123-4567890123"
        raw_p["days"][0]["city"] = "Tokyo PNR AB1234"
        raw_p["flights"] = [{
            "flight_id": "123-4567890123",
            "flight_no": "NH848",
            "dep_iata": "PVG",
            "arr_iata": "HND",
            "dep_local": "2027-04-10T09:00",
            "arr_local": "2027-04-10T13:00",
            "status": "booked",
            "baggage": {"cabin_kg": 7},
        }]
        raw_p["shopping_meta"] = {"return_flight_id": "123-4567890123"}
        raw_p["shopping"] = [{"area": "Ginza", "items": [{"id": "sh-01", "name": "Matcha", "weight_g": 200}]}]
        raw_p["bookings"] = [
            {"id": "bk-AB1234", "name": "PNR AB1234", "action_by": "2027-04-01 09:00", "status": "Pending"}
        ]
        pub_view = tcli._sanitize_public_trip_view(raw_p)
        html_p = render_handbook(normalize_trip(pub_view), {})
        self.assertNotIn("123-4567890123", html_p, "Sensitive flight_id / trip_id MUST NOT survive in public HTML or data-flown-flight")
        self.assertNotIn("AB1234", html_p, "Labeled secret in days[].city or booking MUST NOT survive in public HTML")

        ics_p = export_ics(pub_view, self.test_dir / "scrub_bk.ics").read_text(encoding="utf-8")
        self.assertNotIn("bk-AB1234", ics_p, "Raw booking id MUST NOT be reintroduced in ICS SUMMARY or VALARM")
        self.assertNotIn("AB1234", ics_p)
        self.assertNotIn("123-4567890123", ics_p)

        # Round-trip Home Pack using tokenized public_trip_id & public flight_id restores canonical flight_id!
        ident_p = resolve_trip_identity(raw_p)
        pub_fid = safe_public_entity_token(ident_p.public_trip_id, "123-4567890123", fallback="flt-01", prefix="flt")
        self.assertNotEqual(pub_fid, "123-4567890123")
        pack_res = parse_home_pack(
            {
                "schema": "trip-pack/v1",
                "trip_id": ident_p.public_trip_id,
                "data_revision": 1,
                "flown_flight_ids": [pub_fid],
                "flown_flights": [{"flight_id": pub_fid, "origin": "PVG", "destination": "HND", "dep_date": "2027-04-10", "flight_no": "NH848"}],
            },
            raw_p,
        )
        self.assertEqual(pack_res["matched_flown_flight_ids"], ["123-4567890123"])

        # P1 #13: Explicit flight_id validates cross-midnight (+1) departure on next calendar date
        raw_xf = _minimal_valid_trip()
        raw_xf["days"][0]["date"] = "2027-04-10"
        raw_xf["days"][0]["zone"] = "Asia/Tokyo"
        raw_xf["flights"] = [{
            "flight_id": "flt-redeye",
            "flight_no": "NH968",
            "dep_iata": "HND",
            "arr_iata": "PVG",
            "dep_local": "2027-04-11T00:30",
            "arr_local": "2027-04-11T02:45",
            "status": "booked",
        }]
        raw_xf["days"][0]["stops"][0].update({"flight_id": "flt-redeye", "name": "Haneda Check-in", "deadline": "01:00+1"})
        rep_xf = validate_trip(raw_xf)
        self.assertTrue(rep_xf.ok, rep_xf.errors)
        self.assertTrue(any(w.code == "DEADLINE_AFTER_FLIGHT_DEP" for w in rep_xf.warnings))
        raw_xf["days"][0]["stops"][0]["deadline"] = "00:00+1"
        rep_xf_ok = validate_trip(raw_xf)
        self.assertFalse(any(i.code == "DEADLINE_AFTER_FLIGHT_DEP" for i in rep_xf_ok.errors + rep_xf_ok.warnings))

        # P1 #14: _collect_carried_prior_owned rejects parent traversal, private/, and arbitrary roles before touching disk
        c_dir = self.test_dir / "carried_guard"
        (c_dir / "final").mkdir(parents=True, exist_ok=True)
        (c_dir / "private").mkdir(parents=True, exist_ok=True)
        (self.test_dir / "other").mkdir(parents=True, exist_ok=True)
        outside_file = self.test_dir / "other" / "unrelated.txt"
        outside_file.write_text("secret", encoding="utf-8")
        priv_pdf = c_dir / "private" / "example.pdf"
        priv_pdf.write_bytes(b"%PDF-1.4 priv")
        good_pdf = c_dir / "final" / "handbook.pdf"
        good_pdf.write_bytes(b"%PDF-1.4 ok")
        from gate import file_sha256
        bad_manifest = c_dir / ".review" / "build-manifest-full.json"
        bad_manifest.parent.mkdir(parents=True, exist_ok=True)
        bad_manifest.write_text(json.dumps({
            "files": {
                "evil_role": {"path": "../other/unrelated.txt", "sha256": file_sha256(outside_file)},
                "handbook_pdf": {"path": "private/example.pdf", "sha256": file_sha256(priv_pdf)},
                "bookings_pdf": {"path": "final/handbook.pdf", "sha256": file_sha256(good_pdf)},
            }
        }), encoding="utf-8")
        carried = tcli._collect_carried_prior_owned(c_dir, bad_manifest, set(), allowed_parent_dir=c_dir / "final")
        self.assertNotIn("evil_role", carried)
        self.assertNotIn("handbook_pdf", carried)
        self.assertIn("bookings_pdf", carried)

        # P1 #15: _resolve_workspace_path_args anchors missing relative inputs to workspace, NEVER unrelated process CWD
        ws_dir = self.test_dir / "ws_anchor"
        cwd_dir = self.test_dir / "cwd_trap"
        (ws_dir / "trips" / "t1").mkdir(parents=True, exist_ok=True)
        cwd_dir.mkdir(parents=True, exist_ok=True)
        (cwd_dir / "guide.md").write_text("wrong cwd file", encoding="utf-8")
        (ws_dir / "trips" / "t1" / "guide.md").write_text("right trip file", encoding="utf-8")
        old_home = os.environ.get("POCKETTRIP_HOME")
        old_cwd = os.getcwd()
        try:
            os.environ["POCKETTRIP_HOME"] = str(ws_dir)
            os.chdir(cwd_dir)
            with mock.patch.object(tcli, "RAW_PROJECT_ROOT", ws_dir):
                ns_trip = argparse.Namespace(trip_dir="trips/t1", raw_file="guide.md")
                tcli._resolve_workspace_path_args(ns_trip)
                self.assertEqual(Path(ns_trip.raw_file), ws_dir / "trips" / "t1" / "guide.md")
                ns_miss = argparse.Namespace(trip_dir="trips/t1", raw_file="missing.md")
                (cwd_dir / "missing.md").write_text("trap in cwd", encoding="utf-8")
                tcli._resolve_workspace_path_args(ns_miss)
                self.assertEqual(Path(ns_miss.raw_file), ws_dir / "missing.md")
                self.assertFalse(Path(ns_miss.raw_file).exists())
        finally:
            os.chdir(old_cwd)
            if old_home is None:
                os.environ.pop("POCKETTRIP_HOME", None)
            else:
                os.environ["POCKETTRIP_HOME"] = old_home

        # P1 #16: Shenzhen (22.5431, 114.0579) & Shanghai/region="cn" route to Mainland China while HK stays overseas
        self.assertTrue(is_mainland_china(lat=22.5431, lon=114.0579, region="mainland"))
        self.assertTrue(is_mainland_china(lat=22.5431, lon=114.0579))
        self.assertTrue(is_mainland_china(city="Shanghai", region="cn"))
        self.assertFalse(is_mainland_china(lat=22.3193, lon=114.1694, region="cn"))
        self.assertFalse(is_mainland_china(lat=22.3193, lon=114.1694, region="China"))
        self.assertFalse(is_mainland_china(city="Hong Kong", region="cn"))

        # P1 #19: check_v3_upgrade strictly rejects missing or non-numeric failure_count without raising ValueError
        v3_dir = self.test_dir / "v3_strict"
        v3_rev = v3_dir / ".review"
        (v3_dir / "定稿").mkdir(parents=True, exist_ok=True)
        v3_rev.mkdir(parents=True, exist_ok=True)
        t_v3 = _minimal_valid_trip()
        (v3_dir / "trip.json").write_text(json.dumps(t_v3, ensure_ascii=False), encoding="utf-8")
        d_v3 = legacy_plan_digest_v3(t_v3)
        html_v3 = v3_dir / "定稿" / "行程总规划.html"
        html_v3.write_text("<html>ok</html>", encoding="utf-8")
        from gate import freeze_source_digest, legacy_build_input_digest_v2, record_build_manifest
        m_v3 = record_build_manifest(v3_dir, t_v3, variant="full", files={"handbook_html": html_v3}, source=freeze_source_digest(v3_dir))
        m_doc = json.loads(m_v3.read_text(encoding="utf-8"))
        m_doc["digest_version"] = 3
        m_doc["plan_digest"] = d_v3
        m_doc["build_input_digest"] = legacy_build_input_digest_v2(t_v3)
        m_v3.write_text(json.dumps(m_doc), encoding="utf-8")
        (v3_rev / f"draft-receipt-{d_v3}.json").write_text(json.dumps({
            "schema": 3, "kind": "draft_receipt", "digest_version": 3, "plan_digest": d_v3,
            "roles": {"v1_html": {"path": "x", "sha256": "0" * 64}, "interactive_map": {"path": "y", "sha256": "0" * 64}, "itinerary_md": {"path": "z", "sha256": "0" * 64}},
            "confirmation": {"confirmed_at": "2027-01-01T00:00:00+00:00", "plan_digest": d_v3, "digest_version": 3},
        }), encoding="utf-8")
        for bad_fc in (None, "not-a-number", False):
            (v3_rev / "verify-receipt-full.json").write_text(json.dumps({
                "kind": "verify_receipt", "ok": True, "manifest_matched": True, "source_matched": True,
                "manifest_sha256": file_sha256(m_v3), "manifest_rel": ".review/build-manifest-full.json",
                "plan_digest": d_v3, "html_rel": "定稿/行程总规划.html", "html_sha256": file_sha256(html_v3),
                "summary": {**({} if bad_fc is None else {"failure_count": bad_fc}), "check_codes": {
                    "viewport_sweep": "PASS", "mobile_overview_no_squeeze": "PASS",
                    "mobile_screen1_entry": "PASS", "nav_from_current_location": "PASS",
                    "meal_single_select": "NA", "done_auto_group": "NA",
                    "dark_mode_toggle": "PASS", "offline_map": "PASS",
                    "privacy": "PASS", "hash_routing": "PASS",
                }},
            }), encoding="utf-8")
            ok_v3, _, _ = check_v3_upgrade(v3_dir, t_v3)
            self.assertFalse(ok_v3, f"check_v3_upgrade MUST reject failure_count={bad_fc!r}")

        # P1 #20: _sanitize_verify_summary rejects contradictory v5PrivacyAndComponents uniformly
        for bad_v5p in (
            {"ok": False},
            {"leakCount": 1},
            {"violations": ["leak"]},
            {"textLeaks": ["leak"]},
            {"attributeLeaks": ["domAttr#x[data-flown-flight]:eticket_13"]},
        ):
            s_out = _sanitize_verify_summary({
                "failures": [],
                "checks": {
                    "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                    "v5PrivacyAndComponents": bad_v5p,
                },
            })
            self.assertEqual(s_out["check_codes"]["privacy"], "FAIL", f"Failed to reject {bad_v5p!r}")

        # P1 #21: watch_schedule_hint uses literal quoting immune to $HOME expansion + structured argv
        dollar_ws = self.test_dir / "ws $HOME 'quoted'"
        (dollar_ws / "trips" / "t1").mkdir(parents=True, exist_ok=True)
        dollar_trip = dollar_ws / "trips" / "t1" / "trip.json"
        dollar_trip.write_text(json.dumps(_minimal_valid_trip()), encoding="utf-8")
        with mock.patch("boundary.RAW_PROJECT_ROOT", dollar_ws), mock.patch("boundary.PROJECT_ROOT", dollar_ws):
            h_dollar = watch_schedule_hint(dollar_trip)
        self.assertIsInstance(h_dollar.get("argv"), list)
        self.assertIn("$HOME", h_dollar["argv"][2])
        self.assertIn("'$HOME'", h_dollar["command_powershell"].replace(dollar_ws.as_posix().replace("'", "''"), "$HOME"))
        self.assertFalse(h_dollar["command_powershell"].startswith('pockettrip --workspace "'))
        self.assertFalse(h_dollar["command_posix"].startswith('pockettrip --workspace "'))

        # P1 #22 & P2 #24: cmd_serve --once atomic GET claim + IPv6 wildcard placeholder (never ::1)
        self.trip_path.write_text(json.dumps(_minimal_valid_trip(), ensure_ascii=False), encoding="utf-8")
        self._run_cli("draft", str(self.trip_path), "--no-basemaps", "--allow-cache")
        self._run_cli("final", str(self.trip_path), "--confirmed", "--html-only", "--allow-cache")
        captured_handler = {}
        class _CapV6Srv:
            def __init__(self, addr, handler):
                captured_handler["cls"] = handler
                self.server_address = (addr[0], 8456, 0, 0)
            def serve_forever(self, poll_interval=0.1):
                return None
            def shutdown(self):
                return None
            def server_close(self):
                return None

        v6_buf = _io.StringIO()
        with mock.patch("http.server.ThreadingHTTPServer", _CapV6Srv), \
             mock.patch.object(tcli, "_detect_lan_ipv6", return_value=""), \
             mock.patch("sys.stdout", v6_buf):
            rc_v6 = tcli.cmd_serve(argparse.Namespace(
                trip=self.trip_path, html=None, host="::", port=0, timeout=0, once=True, allow_cache=True
            ))
        self.assertEqual(rc_v6, 0)
        v6_info = json.loads(v6_buf.getvalue())
        self.assertTrue(v6_info["lan_mode"])
        self.assertTrue(v6_info["url_placeholder"])
        self.assertNotIn("::1", v6_info["url"])
        self.assertIn("<your-ipv6-address>", v6_info["url"])

        # Concurrent --once race test: barrier pauses first GET write so second GET arrives mid-flight -> MUST get 410!
        handler_cls = captured_handler["cls"]
        write_started = threading.Event()
        allow_finish = threading.Event()

        def _invoke_req(method: str, block_write: bool = False):
            inst = handler_cls.__new__(handler_cls)
            inst.path = "/"
            codes = []
            inst.send_response = lambda code, msg=None: codes.append(code)
            inst.send_error = lambda code, msg=None: codes.append(code)
            inst.send_header = lambda k, v: None
            inst.end_headers = lambda: None

            class _W:
                def write(self, _data):
                    if block_write:
                        write_started.set()
                        allow_finish.wait(timeout=2.0)
            inst.wfile = _W()
            if method == "HEAD":
                inst.do_HEAD()
            else:
                inst.do_GET()
            return codes

        self.assertEqual(_invoke_req("HEAD"), [200], "HEAD before GET must succeed without consuming --once")
        t1_codes: list[int] = []
        t2_codes: list[int] = []
        th1 = threading.Thread(target=lambda: t1_codes.extend(_invoke_req("GET", block_write=True)))
        th1.start()
        self.assertTrue(write_started.wait(timeout=2.0))
        t2_codes.extend(_invoke_req("GET", block_write=False))
        allow_finish.set()
        th1.join(timeout=2.0)
        self.assertEqual(t1_codes, [200])
        self.assertEqual(t2_codes, [410], "Second concurrent GET under --once MUST be rejected with 410")

        # P2 #25: cmd_init --days 0 MUST be rejected (exit code 2), never silently replaced by default!
        self._run_cli("init", "zero-days-trip", "--days", "0", "--allow-cache", expect=2)


class TestWave2AuditFixes(unittest.TestCase):
    """Regression suite for Wave 2 & Astra N15-N17 PocketTrip hardening fixes."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="pt-w2-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_free_cancel_partial_deposit_and_refund_linkage_n15_n16(self) -> None:
        from decimal import Decimal
        import openpyxl
        from extras_export import _compute_confirmed_unpaid, export_xlsx
        from ledger import apply_merge_ledger, load_ledger, summarize_ledger

        trip_dir = self.tmp / "trip-n15"
        trip_dir.mkdir()
        trip = {
            "trip_id": "trp_n15_test",
            "title": "N15/N16 Test",
            "region": "Japan",
            "budget": {"currency": "CNY", "items": [{"category": "住宿", "amount": 1000}]},
            "stays": [
                {
                    "id": "stay-free-cancel",
                    "name": "Hotel Free Cancel",
                    "status": "已确认 · 4/8前免费取消",
                    "payment_state": "pay_at_property",
                    "payable_amount": 1000,
                    "currency": "CNY",
                },
                {
                    "id": "stay-real-cancelled",
                    "name": "Hotel Really Cancelled",
                    "status": "已取消",
                    "payment_state": "pay_at_property",
                    "payable_amount": 500,
                    "currency": "CNY",
                },
            ],
        }

        # 1. Free-cancellation confirmed stay MUST remain unpaid (1000.00 CNY), while really-cancelled is excluded
        unpaid0 = _compute_confirmed_unpaid(trip, "CNY", None)
        self.assertEqual(unpaid0["known_base_minor"], 100000)
        self.assertEqual(unpaid0["known_count"], 1)

        # 2. N15: 100 CNY deposit on 1000 CNY stay MUST deduct 100 and leave 900 CNY unpaid (NOT 0!)
        apply_merge_ledger(trip_dir, [{
            "event_id": "dep-1",
            "ts": "2027-04-01T10:00:00+08:00",
            "kind": "expense",
            "amount_minor": 10000,
            "currency": "CNY",
            "fx_to_base": "1",
            "category": "住宿",
            "note": "deposit",
            "linked_entity_id": "stay-free-cancel",
            "source": "manual",
        }], base_currency="CNY", expected_trip_id="trp_n15_test")
        summary_dep = summarize_ledger(load_ledger(trip_dir), trip=trip)
        unpaid_dep = _compute_confirmed_unpaid(trip, "CNY", summary_dep)
        self.assertEqual(unpaid_dep["known_base_minor"], 90000)
        self.assertEqual(unpaid_dep["known_count"], 1)

        # 3. N16: Refunding the deposit WITHOUT repeating linked_entity_id inherits origin linked_entity_id
        #    and restores the full 1000.00 CNY remaining balance!
        apply_merge_ledger(trip_dir, [{
            "event_id": "ref-1",
            "ts": "2027-04-02T10:00:00+08:00",
            "kind": "refund",
            "amount_minor": 10000,
            "currency": "CNY",
            "fx_to_base": "1",
            "category": "其他",
            "note": "deposit refunded",
            "reverses_event_id": "dep-1",
            "source": "manual",
        }], base_currency="CNY", expected_trip_id="trp_n15_test")
        summary_ref = summarize_ledger(load_ledger(trip_dir), trip=trip)
        ref_row = next(e for e in summary_ref["events"] if e["event_id"] == "ref-1")
        self.assertEqual(ref_row["linked_entity_id"], "stay-free-cancel")
        self.assertEqual(ref_row["category"], "住宿")
        unpaid_ref = _compute_confirmed_unpaid(trip, "CNY", summary_ref)
        self.assertEqual(unpaid_ref["known_base_minor"], 100000)
        self.assertEqual(unpaid_ref["known_count"], 1)

        # 4. Atomic XLSX export produces valid workbook with exact unpaid total
        xlsx_p = export_xlsx(trip, self.tmp / "atomic.xlsx", ledger_summary=summary_dep)
        self.assertTrue(xlsx_p.is_file())
        wb = openpyxl.load_workbook(xlsx_p)
        rows = {r[0].value: r for r in wb["预算明细"].iter_rows() if r[0].value}
        self.assertEqual(Decimal(str(rows["已确认到店待付"][1].value)), Decimal("900.00"))

    def test_overnight_ics_and_rfc5545_fold_unfold_roundtrip_n17(self) -> None:
        from calendar_sync import build_calendar_milestones, write_fallback_ics
        from extras_export import export_ics, fold_ics_line, unfold_ics_text

        long_cjk = "东京银座夜景展望台与深夜拉面超长测试标题" * 3
        trip = {
            "trip_id": "trp_ics_overnight_01",
            "title": "CR Test\r\nSUMMARY:INJECTED",
            "destination": "Tokyo",
            "bookings": [{
                "id": "bk-night",
                "name": "Midnight Lounge",
                "status": "已确认 · 免费取消",
                "action_by": "2027-04-08T18:00+09:00",
            }],
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "zone": "Asia/Tokyo",
                "stops": [{
                    "stop_id": "d1-s01",
                    "name": long_cjk,
                    "start": "23:30",
                    "end": "02:30",
                    "status": "已预约",
                    "booking_ids": ["bk-night"],
                    "action": "Line1\r\nFAKE:EVIL\rLine3",
                }],
            }],
        }
        ics_p = export_ics(trip, self.tmp / "overnight.ics")
        raw_bytes = ics_p.read_bytes()
        raw_text = raw_bytes.decode("utf-8")

        # Every physical CRLF-delimited line MUST be <= 75 UTF-8 octets and free of lone \r
        phys_lines = raw_text.split("\r\n")
        self.assertTrue(all("\r" not in ln and "\n" not in ln for ln in phys_lines))
        for ln in phys_lines:
            self.assertLessEqual(len(ln.encode("utf-8")), 75, f"Line exceeds 75 octets: {ln!r}")

        # Unfolded text must contain ZERO injected SUMMARY:INJECTED or FAKE:EVIL lines
        unfolded = unfold_ics_text(raw_text)
        unfolded_lines = unfolded.splitlines()
        self.assertFalse(any(ln.startswith("SUMMARY:INJECTED") for ln in unfolded_lines))
        self.assertFalse(any(ln.startswith("FAKE:EVIL") for ln in unfolded_lines))
        # N17: 23:30-02:30 ends on next day 2027-04-11T02:30:00 (NOT 00:15:00!)
        self.assertIn("DTSTART;TZID=Asia/Tokyo:20270410T233000", unfolded_lines)
        self.assertIn("DTEND;TZID=Asia/Tokyo:20270411T023000", unfolded_lines)
        self.assertNotIn("DTEND;TZID=Asia/Tokyo:20270411T001500", unfolded_lines)
        self.assertIn(long_cjk, unfolded)

        # Round-trip through calendar_sync.write_fallback_ics (must unfold before deduplicating!)
        milestones = build_calendar_milestones(trip)
        fb_p = write_fallback_ics(milestones, self.tmp / "fallback.ics", trip=trip)
        fb_raw = fb_p.read_bytes().decode("utf-8")
        for ln in fb_raw.split("\r\n"):
            self.assertLessEqual(len(ln.encode("utf-8")), 75, f"Fallback line exceeds 75 octets: {ln!r}")
        fb_unfolded = unfold_ics_text(fb_raw)
        # Booking action-by from extras_export MUST be superseded cleanly (no duplicate booking-action + action-by)
        self.assertEqual(fb_unfolded.count("Midnight Lounge"), 2)  # SUMMARY + VALARM of single VEVENT
        self.assertIn("DTEND;TZID=Asia/Tokyo:20270411T023000", fb_unfolded)
        # Helper unit check: folding multi-byte CJK never splits UTF-8
        folded = fold_ics_line("SUMMARY:" + "汉" * 40)
        self.assertEqual(unfold_ics_text(folded), "SUMMARY:" + "汉" * 40)

    def test_geo_nav_china_mongolia_border_cities(self) -> None:
        from geo_nav import is_mainland_china_coord, wgs84_to_gcj02

        in_china = [
            ("Turpan", 42.9513, 89.1895),
            ("Hami", 42.8255, 93.5149),
            ("Altay", 47.8449, 88.1412),
            ("Erenhot", 43.6531, 111.9797),
            ("Xilinhot", 43.9334, 116.0482),
            ("Manzhouli", 49.5978, 117.4547),
            ("Hailar", 49.2116, 119.7589),
        ]
        for name, lat, lon in in_china:
            self.assertTrue(is_mainland_china_coord(lat, lon), f"{name} must be Mainland China")
            glat, glon = wgs84_to_gcj02(lat, lon)
            self.assertTrue(abs(glat - lat) > 1e-6 or abs(glon - lon) > 1e-6, f"{name} must get GCJ-02 shift")

        in_mongolia = [
            ("Ulaanbaatar", 47.9184, 106.9177),
            ("Khovd", 48.0056, 91.6419),
            ("Dalanzadgad", 43.5708, 104.4250),
            ("Choibalsan", 48.0726, 114.5326),
        ]
        for name, lat, lon in in_mongolia:
            self.assertFalse(is_mainland_china_coord(lat, lon), f"{name} must be excluded (Mongolia)")
            self.assertEqual(wgs84_to_gcj02(lat, lon), (lat, lon))

    def test_validator_rejects_invalid_timezone_and_non_string_fields(self) -> None:
        from validator import validate_trip

        bad_tz = {
            "title": "TZ Test",
            "revision": "v1",
            "home_zone": "Fake/Home",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "zone": "Mars/Olympus",
                "stops": [{"stop_id": "s1", "name": "Stop A", "zone": "Jupiter/Io"}],
            }],
        }
        rep = validate_trip(bad_tz)
        self.assertFalse(rep.ok)
        tz_locs = {e.location for e in rep.errors if e.code == "INVALID_TIMEZONE"}
        self.assertEqual(tz_locs, {"trip.home_zone", "days[1].zone", "days[1].stops[1].zone"})

        bad_types = {
            "title": "Type Test",
            "revision": "v1",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": ["Tokyo"],
                "stops": [{"stop_id": "s1", "name": {"en": "Stop A"}}],
            }],
        }
        rep2 = validate_trip(bad_types)
        self.assertFalse(rep2.ok)
        codes2 = {e.code for e in rep2.errors}
        self.assertIn("INVALID_CITY", codes2)
        self.assertIn("INVALID_STOP_NAME", codes2)

    def test_handbook_i18n_tag_matched_stack_and_interactive_map_escaping(self) -> None:
        from handbook_i18n import localize_handbook_html
        from interactive_map import render_interactive_map

        # Unclosed <path> inside <svg> MUST NOT leak protection to subsequent nodes
        html_in = '<html lang="zh-CN"><body><svg><path d="M0 0"></svg><p>总览</p></body></html>'
        html_out = localize_handbook_html(html_in, "en")
        self.assertIn("<p>Overview</p>", html_out)

        # Interactive map escapes dynamic overlay/color safely without unapproved CSP/URL allowlist restrictions
        imap_html = render_interactive_map({
            "title": "Escaping Map",
            "revision": "v1",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "stops": [{"stop_id": "s1", "name": "Spot 1", "lat": 35.68, "lon": 139.76}],
            }],
        })
        self.assertIn('<img src="${esc(overlaySrc)}"', imap_html)
        self.assertNotIn('`<img src="${data.offline_overlay.src}"', imap_html)
        self.assertNotIn('http-equiv="Content-Security-Policy"', imap_html)
        self.assertNotIn("function safeImgSrc(", imap_html)

    def test_prepare_basemaps_lock_not_held_during_read_and_retries_incomplete_read(self) -> None:
        import http.client
        import prepare_basemaps as pb

        class _FakeTileJsonResp:
            def __init__(self, payload: bytes):
                self._payload = payload
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self, n: int = -1) -> bytes:
                return self._payload[:n] if n >= 0 else self._payload

        # Missing/non-HTTPS TileJSON templates raise clean RuntimeError (never bare StopIteration)
        empty_tj = json.dumps({"tiles": []}).encode("utf-8")
        with mock.patch.object(pb, "urlopen", return_value=_FakeTileJsonResp(empty_tj)):
            with self.assertRaises(RuntimeError):
                pb.Source(self.tmp / "tiles-empty")

        # Self-hosted local HTTPS tile server is NOT blocked
        local_tj = json.dumps({"tiles": ["https://localhost:8443/tiles/{z}/{x}/{y}.pbf"], "maxzoom": 14}).encode("utf-8")
        with mock.patch.object(pb, "urlopen", return_value=_FakeTileJsonResp(local_tj)):
            local_src = pb.Source(self.tmp / "tiles-local")
        self.assertEqual(local_src.template, "https://localhost:8443/tiles/{z}/{x}/{y}.pbf")

        good_tj = json.dumps({"tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"], "maxzoom": 14}).encode("utf-8")
        with mock.patch.object(pb, "urlopen", return_value=_FakeTileJsonResp(good_tj)):
            src = pb.Source(self.tmp / "tiles")

        lock_held_during_read = []
        attempts = {"n": 0}

        class _FakeTileResp:
            def __init__(self, fail_first: bool):
                self._fail = fail_first
                self._sent = False
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self, n: int = -1) -> bytes:
                acquired = src.lock.acquire(blocking=False)
                lock_held_during_read.append(not acquired)
                if acquired:
                    src.lock.release()
                if self._fail:
                    raise http.client.IncompleteRead(b"partial")
                if self._sent:
                    return b""
                self._sent = True
                return b"TILEBYTES"

        def _fake_urlopen(req, timeout=25):
            attempts["n"] += 1
            return _FakeTileResp(fail_first=(attempts["n"] == 1))

        with mock.patch.object(pb, "urlopen", side_effect=_fake_urlopen), mock.patch.object(pb.time, "sleep"):
            got = src.tile((10, 909, 403))
        self.assertEqual(got, b"TILEBYTES")
        self.assertEqual(attempts["n"], 2)
        self.assertTrue(lock_held_during_read and not any(lock_held_during_read), "self.lock must NOT be held during resp.read()")

    def test_p1_12_fx_refund_original_currency_netting_and_unknown_total_deposit(self) -> None:
        from decimal import Decimal
        import openpyxl
        from extras_export import _compute_confirmed_unpaid, export_xlsx
        from ledger import LedgerValidationError, apply_merge_ledger, load_ledger, summarize_ledger

        trip_dir = self.tmp / "trip-p1-12"
        trip_dir.mkdir()
        trip = {
            "trip_id": "trp_p1_12",
            "title": "P1-12 FX Refund & Unknown Total",
            "region": "Japan",
            "tax_fx_rules": {"base_currency": "CNY", "local_currency": "JPY", "fx_rate": "0.05"},
            "budget": {"currency": "CNY", "items": [{"category": "住宿", "amount": 500}]},
            "stays": [
                {
                    "id": "stay-jpy",
                    "name": "Tokyo Hostel",
                    "status": "已确认 · 到店付",
                    "payment_state": "pay_at_property",
                    "amount_minor": 10000,
                    "currency": "JPY",
                },
                {
                    "id": "stay-unknown-total",
                    "name": "Ryokan TBD Price",
                    "status": "已确认 · 到店付",
                    "payment_state": "pay_at_property",
                },
            ],
        }

        # Pay 1,000 JPY deposit @ 0.05 (+50 CNY) + refund 1,000 JPY @ 0.04 (-40 CNY) on stay-jpy,
        # AND pay 100 CNY deposit on stay-unknown-total (unknown total price).
        apply_merge_ledger(trip_dir, [
            {
                "event_id": "dep-jpy",
                "ts": "2027-04-01T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 1000,
                "currency": "JPY",
                "fx_to_base": "0.05",
                "category": "住宿",
                "note": "JPY deposit",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
            {
                "event_id": "ref-jpy",
                "ts": "2027-04-02T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 1000,
                "currency": "JPY",
                "fx_to_base": "0.04",
                "category": "其他",
                "note": "full JPY refund at lower FX",
                "reverses_event_id": "dep-jpy",
                "source": "manual",
            },
            {
                "event_id": "dep-unk",
                "ts": "2027-04-03T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 10000,
                "currency": "CNY",
                "fx_to_base": "1",
                "category": "住宿",
                "note": "deposit for unknown-total stay",
                "linked_entity_id": "stay-unknown-total",
                "source": "manual",
            },
        ], base_currency="CNY", expected_trip_id="trp_p1_12")

        summary = summarize_ledger(load_ledger(trip_dir), trip=trip)
        # Original-currency netting: 1000 - 1000 = 0 JPY paid -> 10000 JPY * 0.05 = 500.00 CNY (NOT 490.00!)
        # Unknown-total stay with positive deposit MUST still be counted as unknown_count=1 (NOT skipped as 0!)
        unpaid = _compute_confirmed_unpaid(trip, "CNY", summary)
        self.assertEqual(unpaid["known_base_minor"], 50000)
        self.assertEqual(unpaid["known_count"], 1)
        self.assertEqual(unpaid["unknown_count"], 1)

        # XLSX must show 500.00 known unpaid + 1 unknown-amount item (never 490.00 and never 0 for unknown-only!)
        xlsx_p = export_xlsx(trip, self.tmp / "p1_12.xlsx", ledger_summary=summary)
        wb = openpyxl.load_workbook(xlsx_p)
        rows = {r[0].value: r for r in wb["预算明细"].iter_rows() if r[0].value}
        self.assertEqual(Decimal(str(rows["已确认到店待付"][1].value)), Decimal("500.00"))
        self.assertEqual(rows["未知金额的已确认待付项"][1].value, 1)

        # Unknown-only stay with positive deposit must show "待核实", NEVER 0!
        trip_unk_only = dict(trip, stays=[trip["stays"][1]])
        wb_unk = openpyxl.load_workbook(export_xlsx(trip_unk_only, self.tmp / "p1_12_unk.xlsx", ledger_summary=summary))
        rows_unk = {r[0].value: r for r in wb_unk["预算明细"].iter_rows() if r[0].value}
        self.assertEqual(rows_unk["已确认到店待付"][1].value, "待核实")
        self.assertEqual(rows_unk["未知金额的已确认待付项"][1].value, 1)

        # Partial refund with FX drift: 2000 JPY paid @ 0.05, 500 JPY refunded @ 0.04 -> 1500 JPY paid -> 8500 JPY = 425 CNY
        trip_dir2 = self.tmp / "trip-p1-12-partial"
        trip_dir2.mkdir()
        apply_merge_ledger(trip_dir2, [
            {
                "event_id": "dep-2",
                "ts": "2027-04-01T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 2000,
                "currency": "JPY",
                "fx_to_base": "0.05",
                "category": "住宿",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
            {
                "event_id": "ref-2",
                "ts": "2027-04-02T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 500,
                "currency": "JPY",
                "fx_to_base": "0.04",
                "category": "住宿",
                "reverses_event_id": "dep-2",
                "source": "manual",
            },
        ], base_currency="CNY", expected_trip_id="trp_p1_12")
        unpaid_partial = _compute_confirmed_unpaid(
            dict(trip, stays=[trip["stays"][0]]),
            "CNY",
            summarize_ledger(load_ledger(trip_dir2), trip=trip),
        )
        self.assertEqual(unpaid_partial["known_base_minor"], 42500)

        # Cross-entity mismatched linked_entity_id on refund MUST be rejected
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(trip_dir2, [{
                "event_id": "ref-bad-entity",
                "ts": "2027-04-03T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 100,
                "currency": "JPY",
                "fx_to_base": "0.05",
                "category": "住宿",
                "linked_entity_id": "wrong-stay",
                "reverses_event_id": "dep-2",
                "source": "manual",
            }], base_currency="CNY", expected_trip_id="trp_p1_12")

    def test_p1_12_third_currency_refund_per_expense_original_netting(self) -> None:
        from decimal import Decimal
        import openpyxl
        from extras_export import _compute_confirmed_unpaid, export_xlsx
        from ledger import apply_merge_ledger, load_ledger, summarize_ledger

        trip = {
            "trip_id": "trp_p1_12_usd",
            "title": "P1-12 Third-Currency Refund Netting",
            "region": "Japan",
            "tax_fx_rules": {"base_currency": "CNY", "local_currency": "JPY", "fx_rate": "0.05"},
            "budget": {"currency": "CNY", "items": [{"category": "住宿", "amount": 500}]},
            "stays": [{
                "id": "stay-jpy",
                "name": "Tokyo Hostel",
                "status": "已确认 · 到店付",
                "payment_state": "pay_at_property",
                "amount_minor": 10000,
                "currency": "JPY",
            }],
        }

        # 1. Exact Astra R2 P1-12 repro:
        #    10,000 JPY @ 0.05 (= 500 CNY) stay;
        #    pay 50 USD @ 7 (+350 CNY), full refund 50 USD @ 6 (-300 CNY), then pay 1 USD @ 7 (+7 CNY).
        #    Refunded 50 USD FX spread (+50 CNY) MUST NOT reduce unpaid balance -> exact 493.00 CNY (NOT 443.00!).
        d1 = self.tmp / "trip-usd-full-ref"
        d1.mkdir()
        apply_merge_ledger(d1, [
            {
                "event_id": "usd-e1",
                "ts": "2027-04-01T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 5000,
                "currency": "USD",
                "fx_to_base": "7",
                "category": "住宿",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
            {
                "event_id": "usd-r1",
                "ts": "2027-04-02T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 5000,
                "currency": "USD",
                "fx_to_base": "6",
                "category": "住宿",
                "reverses_event_id": "usd-e1",
                "source": "manual",
            },
            {
                "event_id": "usd-e2",
                "ts": "2027-04-03T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 100,
                "currency": "USD",
                "fx_to_base": "7",
                "category": "住宿",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
        ], base_currency="CNY", expected_trip_id="trp_p1_12_usd")
        sum1 = summarize_ledger(load_ledger(d1), trip=trip)
        unpaid1 = _compute_confirmed_unpaid(trip, "CNY", sum1)
        self.assertEqual(unpaid1["known_base_minor"], 49300)
        self.assertEqual(unpaid1["known_count"], 1)
        wb1 = openpyxl.load_workbook(export_xlsx(trip, self.tmp / "p1_12_usd.xlsx", ledger_summary=sum1))
        rows1 = {r[0].value: r for r in wb1["预算明细"].iter_rows() if r[0].value}
        self.assertEqual(Decimal(str(rows1["已确认到店待付"][1].value)), Decimal("493.00"))

        # 2. Partial third-currency refund with FX drift:
        #    pay 50 USD @ 7 (+350 CNY), refund 30 USD @ 6 (-180 CNY) -> unrefunded 20 USD @ 7 = 140 CNY -> unpaid 360.00 CNY
        d2 = self.tmp / "trip-usd-partial-ref"
        d2.mkdir()
        apply_merge_ledger(d2, [
            {
                "event_id": "usd-p1",
                "ts": "2027-04-01T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 5000,
                "currency": "USD",
                "fx_to_base": "7",
                "category": "住宿",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
            {
                "event_id": "usd-pr1",
                "ts": "2027-04-02T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 3000,
                "currency": "USD",
                "fx_to_base": "6",
                "category": "住宿",
                "reverses_event_id": "usd-p1",
                "source": "manual",
            },
        ], base_currency="CNY", expected_trip_id="trp_p1_12_usd")
        unpaid2 = _compute_confirmed_unpaid(trip, "CNY", summarize_ledger(load_ledger(d2), trip=trip))
        self.assertEqual(unpaid2["known_base_minor"], 36000)

        # 3. Multiple split refunds reversing same third-currency expense -> 0 USD unrefunded -> full 500.00 CNY unpaid
        d3 = self.tmp / "trip-usd-split-ref"
        d3.mkdir()
        apply_merge_ledger(d3, [
            {
                "event_id": "usd-s1",
                "ts": "2027-04-01T10:00:00+08:00",
                "kind": "expense",
                "amount_minor": 5000,
                "currency": "USD",
                "fx_to_base": "7",
                "category": "住宿",
                "linked_entity_id": "stay-jpy",
                "source": "manual",
            },
            {
                "event_id": "usd-sr1",
                "ts": "2027-04-02T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 2000,
                "currency": "USD",
                "fx_to_base": "6",
                "category": "住宿",
                "reverses_event_id": "usd-s1",
                "source": "manual",
            },
            {
                "event_id": "usd-sr2",
                "ts": "2027-04-03T10:00:00+08:00",
                "kind": "refund",
                "amount_minor": 3000,
                "currency": "USD",
                "fx_to_base": "5",
                "category": "住宿",
                "reverses_event_id": "usd-s1",
                "source": "manual",
            },
        ], base_currency="CNY", expected_trip_id="trp_p1_12_usd")
        unpaid3 = _compute_confirmed_unpaid(trip, "CNY", summarize_ledger(load_ledger(d3), trip=trip))
        self.assertEqual(unpaid3["known_base_minor"], 50000)

    def test_p1_13_iana_zoneinfo_first_etc_gmt_plus_5_and_hybrid_garbage_rejected(self) -> None:
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo
        from time_calc import parse_local_datetime, parse_timezone, parse_utc_offset
        from validator import validate_trip

        # 1. Etc/GMT+5 MUST resolve via ZoneInfo FIRST to POSIX UTC-5 (NOT UTC+5!)
        tz_pos = parse_timezone("Etc/GMT+5")
        self.assertIsInstance(tz_pos, ZoneInfo)
        self.assertEqual(datetime(2027, 4, 10, 12, 0, tzinfo=tz_pos).utcoffset(), timedelta(hours=-5))
        resolved = parse_local_datetime("2027-04-10 12:00", "Etc/GMT+5")
        self.assertTrue(resolved.ok)
        self.assertEqual(resolved.tz_name, "Etc/GMT+5")
        self.assertEqual(resolved.utc_dt, datetime(2027, 4, 10, 17, 0, tzinfo=timezone.utc))

        tz_neg = parse_timezone("Etc/GMT-5")
        self.assertIsInstance(tz_neg, ZoneInfo)
        self.assertEqual(datetime(2027, 4, 10, 12, 0, tzinfo=tz_neg).utcoffset(), timedelta(hours=5))

        # 2. Hybrid garbage strings MUST be rejected by BOTH parse_timezone and parse_utc_offset
        for bad in ("Fake/Zone UTC+8", "Mars/Olympus GMT+9", "Asia/Tokyo UTC+9", "Etc/GMT+5 trailing", "UTC+9 extra"):
            self.assertIsNone(parse_utc_offset(bad), f"parse_utc_offset should reject {bad!r}")
            self.assertIsNone(parse_timezone(bad, allow_iata=False), f"parse_timezone should reject {bad!r}")

        # 3. Validator accepts valid Etc/GMT+5 across all 3 timezone fields and rejects hybrid garbage
        valid_trip = {
            "title": "Etc/GMT+5 Valid",
            "revision": "v1",
            "home_zone": "Etc/GMT+5",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Bogota",
                "zone": "Etc/GMT+5",
                "stops": [{"stop_id": "s1", "name": "Center", "zone": "Etc/GMT+5"}],
            }],
        }
        rep_ok = validate_trip(valid_trip)
        self.assertFalse(any(e.code == "INVALID_TIMEZONE" for e in rep_ok.errors))

        hybrid_trip = {
            "title": "Hybrid TZ Bad",
            "revision": "v1",
            "home_zone": "Fake/Home UTC+8",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "zone": "Mars/Olympus GMT+9",
                "stops": [{"stop_id": "s1", "name": "Stop A", "zone": "Etc/GMT+5 bogus"}],
            }],
        }
        rep_bad = validate_trip(hybrid_trip)
        self.assertFalse(rep_bad.ok)
        bad_locs = {e.location for e in rep_bad.errors if e.code == "INVALID_TIMEZONE"}
        self.assertEqual(bad_locs, {"trip.home_zone", "days[1].zone", "days[1].stops[1].zone"})


if __name__ == "__main__":
    unittest.main()
