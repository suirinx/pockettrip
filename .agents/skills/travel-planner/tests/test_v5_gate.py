"""v5.0 Gate tests: DIGEST_VERSION=3 reminder fields, one-time v2->v3 upgrade,
strict --option membership, frozen source digest vs render-param mutations,
and receipt path boundary/corrupt-file safety.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
import uuid

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from boundary import CACHE_ROOT, TRIPS_ROOT  # noqa: E402
from gate import (  # noqa: E402
    DIGEST_VERSION,
    LEGACY_DIGEST_VERSION,
    SourceDigestError,
    build_manifest_path,
    check_option_membership,
    check_source_against_manifest,
    check_v2_upgrade,
    file_sha256,
    freeze_source_digest,
    legacy_build_input_digest_v2,
    legacy_plan_digest_v2,
    plan_digest,
    receipt_path,
    record_build_manifest,
    record_confirmation,
    record_draft_receipt,
    record_verify_receipt_checked,
    render_params_from,
    upgrade_v2_receipt,
    verify_draft_receipt,
    verify_receipt_path,
)
from schema_model import load_trip_with_context, normalize_trip  # noqa: E402


def _make_raw_trip() -> dict:
    return {
        "schema_version": 3,
        "trip_id": "trp_v5gate001",
        "title": "v5 门禁回归行程",
        "destination": "东京",
        "revision": "2027-04-01 · 审阅初稿",
        "art_tier": "deluxe",
        "budget": {"currency": "CNY", "range": "3000-4000", "scope": "单人"},
        "stays": [
            {
                "id": "stay-1",
                "name": "浅草胶囊旅馆",
                "nights": ["2027-04-10"],
                "status": "booked",
                "free_cancel_until": "2027-04-07T23:59",
                "free_cancel_tz": "Asia/Tokyo",
                "check_in": "15:00",
                "check_in_until": "23:00",
                "check_out": "10:00",
            }
        ],
        "bookings": [
            {
                "id": "bk-museum",
                "name": "吉卜力美术馆",
                "when": "2027-04-10 10:00",
                "requirement": "提前实名抢票",
                "action_by": "2026-11-10 09:00 官网放票抢购",
                "deadline": "2026-11-10 09:30",
                "zone": "Asia/Tokyo",
                "status": "待抢票",
            }
        ],
        "flights": [
            {
                "flight_id": "flt-out",
                "carrier": "9C",
                "flight_no": "9C8515",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-09T21:00",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10T01:00",
                "arr_tz": "Asia/Tokyo",
                "free_cancel_until": "2027-04-01",
                "checkin_opens": "2027-04-08T21:00",
                "status": "booked",
                "quote_price": 880,
                "eta_local": "2027-04-10T01:00",
            }
        ],
        "options": [
            {"option_id": "opt-a", "name": "方案A · 常规线", "tradeoff": "主线"},
            {"option_id": "opt-b", "name": "方案B · 雨天室内", "tradeoff": "全室内"},
        ],
        "days": [
            {
                "date": "2027-04-10",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stay_id": "stay-1",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "浅草寺",
                        "start": "08:00",
                        "end": "09:15",
                        "lat": 35.71476,
                        "lon": 139.79665,
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "秋叶原",
                        "start": "10:00",
                        "end": "13:00",
                        "lat": 35.69838,
                        "lon": 139.77307,
                    },
                ],
                "route_legs": [
                    {
                        "from": 1,
                        "to": 2,
                        "from_stop_id": "d1-s01",
                        "to_stop_id": "d1-s02",
                        "mode": "地铁",
                        "duration_min": [12, 18],
                        "buffer_min": 5,
                    }
                ],
            }
        ],
    }


class TestV5Gate(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = CACHE_ROOT / f"test-v5-gate-{uuid.uuid4().hex[:10]}"
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.trip_path = self.test_dir / "trip.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _write_roles(self) -> dict[str, Path]:
        draft_dir = self.test_dir / "初稿"
        draft_dir.mkdir(parents=True, exist_ok=True)
        roles = {
            "proposal_pdf": draft_dir / "方案.pdf",
            "overview_png": draft_dir / "总路线图.png",
            "interactive_map_html": draft_dir / "路线互动图.html",
        }
        for k, p in roles.items():
            p.write_bytes(f"stub-{k}".encode("utf-8"))
        return roles

    def _setup_v2_bundle(self, raw: dict) -> tuple[dict, Path, Path, Path, Path]:
        """Materialize a complete legacy v2 (draft receipt + manifest + verify receipt) fixture."""
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)
        roles = self._write_roles()
        v2_digest = legacy_plan_digest_v2(trip)
        review_dir = self.test_dir / ".review"
        review_dir.mkdir(parents=True, exist_ok=True)

        v2_receipt = {
            "schema": 3,
            "kind": "draft_receipt",
            "digest_version": LEGACY_DIGEST_VERSION,
            "trip_id": trip.get("trip_id", ""),
            "plan_digest": v2_digest,
            "revision": trip.get("revision", ""),
            "title": trip.get("title", ""),
            "created_at": "2027-04-16T10:00:00+00:00",
            "roles": {
                role: {
                    "path": os.path.relpath(p, self.test_dir).replace("\\", "/"),
                    "sha256": file_sha256(p),
                }
                for role, p in roles.items()
            },
            "options": [
                {"option_id": "opt-a", "name": "方案A · 常规线", "content_hash": "stub-a"},
            ],
            "confirmation": {
                "confirmed_at": "2027-04-16T10:05:00+00:00",
                "decision_note": "old v2 confirmed",
                "selected_option": "",
                "revision": trip.get("revision", ""),
            },
        }
        old_receipt_path = receipt_path(self.test_dir, v2_digest)
        old_receipt_path.write_text(json.dumps(v2_receipt, ensure_ascii=False, indent=2), encoding="utf-8")

        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text("<html><body>v2 final handbook</body></html>", encoding="utf-8")
        html_sha = file_sha256(html_path)

        src_snap = freeze_source_digest(self.trip_path)
        manifest = {
            "schema": 1,
            "kind": "build_manifest",
            "digest_version": LEGACY_DIGEST_VERSION,
            "trip_id": trip.get("trip_id", ""),
            "plan_digest": v2_digest,
            "build_input_digest": legacy_build_input_digest_v2(trip),
            "data_revision": trip.get("data_revision"),
            "revision": str(trip.get("revision") or ""),
            "variant": "full",
            "created_at": "2027-04-16T10:06:00+00:00",
            "source": src_snap,
            "files": {
                "handbook_html": {
                    "path": "定稿/行程总规划.html",
                    "sha256": html_sha,
                    "bytes": html_path.stat().st_size,
                }
            },
        }
        m_path = build_manifest_path(self.test_dir, "full")
        m_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        m_sha = file_sha256(m_path)

        full_hist_codes = {
            "viewport_sweep": "PASS",
            "nav_from_current_location": "PASS",
            "mobile_day1_screen1": "PASS",
            "meal_single_select": "NA",
            "done_auto_group": "PASS",
            "dark_mode_toggle": "PASS",
            "offline_map": "PASS",
            "source_digest": "PASS",
        }
        verify_rec = {
            "schema": 1,
            "kind": "verify_receipt",
            "ok": True,
            "trip_id": trip.get("trip_id", ""),
            "plan_digest": v2_digest,
            "variant": "full",
            "verified_at": "2027-04-16T10:07:00+00:00",
            "html_rel": "定稿/行程总规划.html",
            "html_sha256": html_sha,
            "manifest_rel": ".review/build-manifest-full.json",
            "manifest_sha256": m_sha,
            "manifest_matched": True,
            "source_matched": True,
            "summary": {"failure_count": 0, "check_codes": full_hist_codes, "counts": {}},
        }
        v_path = verify_receipt_path(self.test_dir, "full")
        v_path.write_text(json.dumps(verify_rec, ensure_ascii=False, indent=2), encoding="utf-8")
        return trip, old_receipt_path, m_path, v_path, html_path

    # 1. DIGEST_VERSION=4 covers v3 reminder fields + v4 effective optionality & bypass_legs
    def test_digest_v3_covers_action_by_and_reminder_hard_moments(self) -> None:
        self.assertEqual(DIGEST_VERSION, 4)
        raw = _make_raw_trip()
        base = normalize_trip(copy.deepcopy(raw))
        base_d = plan_digest(base)

        # Changing action_by 09:00 -> 08:00 MUST change v3 digest (while v2 digest stays identical!)
        mut_ab = copy.deepcopy(raw)
        mut_ab["bookings"][0]["action_by"] = "2026-11-10 08:00 官网放票抢购"
        t_ab = normalize_trip(mut_ab)
        self.assertEqual(legacy_plan_digest_v2(t_ab), legacy_plan_digest_v2(base))
        self.assertNotEqual(plan_digest(t_ab), base_d)

        # Booking deadline / booked_at / zone / cancelled status flip all change v3 digest
        for field, val in (
            ("deadline", "2026-11-10 08:30"),
            ("booked_at", "2027-04-10T10:00+09:00"),
            ("zone", "Asia/Shanghai"),
            ("status", "cancelled"),
        ):
            mut = copy.deepcopy(raw)
            mut["bookings"][0][field] = val
            self.assertNotEqual(plan_digest(normalize_trip(mut)), base_d, f"bookings[].{field} must change v3 digest")

        # Non-cancelled free-text booking status (e.g. import-booking confirmation note) stays stable
        mut_ok = copy.deepcopy(raw)
        mut_ok["bookings"][0]["status"] = "已出票确认"
        self.assertEqual(plan_digest(normalize_trip(mut_ok)), base_d)

        # Flight checkin_opens & stay free_cancel_tz change v3 digest
        mut_ci = copy.deepcopy(raw)
        mut_ci["flights"][0]["checkin_opens"] = "2027-04-08T18:00"
        self.assertNotEqual(plan_digest(normalize_trip(mut_ci)), base_d)

        mut_stz = copy.deepcopy(raw)
        mut_stz["stays"][0]["free_cancel_tz"] = "Asia/Shanghai"
        self.assertNotEqual(plan_digest(normalize_trip(mut_stz)), base_d)

    # 2. One-time v2 -> v3 upgrade happy path (old receipt kept untouched, new v3 carries provenance)
    def test_v2_to_v3_upgrade_happy_path_and_provenance(self) -> None:
        raw = _make_raw_trip()
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        old_bytes = old_path.read_bytes()
        old_sha = file_sha256(old_path)
        v2_d = legacy_plan_digest_v2(trip)
        v3_d = plan_digest(trip)
        self.assertNotEqual(v2_d, v3_d)

        # Pure read-only check does not write v3 receipt
        ok_chk, reason_chk, payload_chk = check_v2_upgrade(self.test_dir, trip)
        self.assertTrue(ok_chk, reason_chk)
        self.assertIsNotNone(payload_chk)
        self.assertFalse(receipt_path(self.test_dir, v3_d).exists())

        # verify_draft_receipt performs the one-time upgrade and writes new v3 receipt
        ok, reason, rec = verify_draft_receipt(self.test_dir, trip)
        self.assertTrue(ok, reason)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["digest_version"], DIGEST_VERSION)
        self.assertEqual(rec["plan_digest"], v3_d)
        prov = rec["upgraded_from"]
        self.assertEqual(prov["digest_version"], 2)
        self.assertEqual(prov["digest"], v2_d)
        self.assertEqual(prov["receipt_rel"], f".review/{v2_d}.json")
        self.assertEqual(prov["receipt_sha256"], old_sha)
        self.assertEqual(prov["build_manifest_sha256"], file_sha256(m_path))
        self.assertEqual(prov["verify_receipt_sha256"], file_sha256(v_path))
        self.assertEqual(prov["original_confirmed_at"], "2027-04-16T10:05:00+00:00")

        # Old v2 receipt file must remain untouched byte-for-byte
        self.assertEqual(old_path.read_bytes(), old_bytes)
        self.assertTrue(receipt_path(self.test_dir, v3_d).is_file())

        # Subsequent verify succeeds directly via v3 receipt (even with allow_v2_upgrade=False)
        ok2, reason2, _ = verify_draft_receipt(self.test_dir, trip, allow_v2_upgrade=False)
        self.assertTrue(ok2, reason2)

    # 3. Each of the 3 failure conditions falls back to V1 (never accepts v2 unconditionally)
    def test_v2_upgrade_failure_conditions_fall_back_to_v1(self) -> None:
        # (a1) Missing original confirmation -> reject
        raw = _make_raw_trip()
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        v3_path = receipt_path(self.test_dir, plan_digest(trip))
        old_doc = json.loads(old_path.read_text(encoding="utf-8"))
        old_doc["confirmation"] = None
        old_path.write_text(json.dumps(old_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, msg, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok)
        self.assertIn("回到 V1", msg)
        self.assertFalse(v3_path.exists())

        # (a2) Role file tampered (3-role SHA mismatch) -> reject
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        (self.test_dir / "初稿" / "方案.pdf").write_bytes(b"tampered-pdf")
        ok, msg, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok)
        self.assertIn("回到 V1", msg)
        self.assertFalse(receipt_path(self.test_dir, plan_digest(trip)).exists())

        # (b) action_by modified AFTER v2 final: v2 digest STILL matches, but legacy build_input_digest differs -> reject!
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        edited = copy.deepcopy(raw)
        edited["bookings"][0]["action_by"] = "2026-11-10 08:00 官网放票抢购"
        t_edited = normalize_trip(edited)
        self.assertEqual(legacy_plan_digest_v2(t_edited), legacy_plan_digest_v2(trip))
        ok, msg, _ = verify_draft_receipt(self.test_dir, t_edited)
        self.assertFalse(ok)
        self.assertIn("构建输入摘要", msg)
        self.assertFalse(receipt_path(self.test_dir, plan_digest(t_edited)).exists())

        # (c1) Missing verify receipt -> reject
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        v_path.unlink()
        ok, msg, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok)
        self.assertIn("验收收据", msg)
        self.assertFalse(receipt_path(self.test_dir, plan_digest(trip)).exists())

        # (c2) Failed verify receipt (ok=False) -> reject
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        vdoc = json.loads(v_path.read_text(encoding="utf-8"))
        vdoc["ok"] = False
        v_path.write_text(json.dumps(vdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, msg, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok)
        self.assertIn("回到 V1", msg)
        self.assertFalse(receipt_path(self.test_dir, plan_digest(trip)).exists())

        # (c3) Manifest SHA drift vs verify receipt -> reject
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, _ = self._setup_v2_bundle(raw)
        vdoc = json.loads(v_path.read_text(encoding="utf-8"))
        vdoc["manifest_sha256"] = "0" * 64
        v_path.write_text(json.dumps(vdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, msg, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok)
        self.assertFalse(receipt_path(self.test_dir, plan_digest(trip)).exists())

        # (c4) Astra R2 P0 #8: empty check_codes, source_matched=False, missing manifest.source, missing/tampered HTML -> ALL REJECT!
        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, html_path = self._setup_v2_bundle(raw)
        vdoc = json.loads(v_path.read_text(encoding="utf-8"))
        vdoc["summary"]["check_codes"] = {}
        v_path.write_text(json.dumps(vdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, _, _ = check_v2_upgrade(self.test_dir, trip)
        self.assertFalse(ok, "Empty historical check_codes must not upgrade v2")

        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, html_path = self._setup_v2_bundle(raw)
        vdoc = json.loads(v_path.read_text(encoding="utf-8"))
        vdoc["source_matched"] = False
        v_path.write_text(json.dumps(vdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, _, _ = check_v2_upgrade(self.test_dir, trip)
        self.assertFalse(ok, "source_matched=False must not upgrade v2")

        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, html_path = self._setup_v2_bundle(raw)
        mdoc = json.loads(m_path.read_text(encoding="utf-8"))
        mdoc.pop("source", None)
        m_path.write_text(json.dumps(mdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        vdoc = json.loads(v_path.read_text(encoding="utf-8"))
        vdoc["manifest_sha256"] = file_sha256(m_path)
        v_path.write_text(json.dumps(vdoc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, _, _ = check_v2_upgrade(self.test_dir, trip)
        self.assertFalse(ok, "Missing manifest.source must not upgrade v2")

        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, html_path = self._setup_v2_bundle(raw)
        html_path.write_text("<html>tampered</html>", encoding="utf-8")
        ok, _, _ = check_v2_upgrade(self.test_dir, trip)
        self.assertFalse(ok, "Tampered on-disk HTML must not upgrade v2")

        shutil.rmtree(self.test_dir / ".review")
        trip, old_path, m_path, v_path, html_path = self._setup_v2_bundle(raw)
        html_path.unlink()
        ok, _, _ = check_v2_upgrade(self.test_dir, trip)
        self.assertFalse(ok, "Missing on-disk HTML must not upgrade v2")

    # 4. Strict --option membership
    def test_strict_option_membership(self) -> None:
        raw = _make_raw_trip()
        trip = normalize_trip(raw)
        roles = self._write_roles()
        record_draft_receipt(self.test_dir, trip, roles)

        # Valid reviewed option id or name passes
        ok_id, msg_id, _ = verify_draft_receipt(self.test_dir, trip, selected_option="opt-a")
        self.assertTrue(ok_id, msg_id)
        ok_name, msg_name, _ = verify_draft_receipt(self.test_dir, trip, selected_option="方案B · 雨天室内")
        self.assertTrue(ok_name, msg_name)

        # Non-existent option MUST fail
        ok_bad, msg_bad, _ = verify_draft_receipt(self.test_dir, trip, selected_option="non-existent-opt")
        self.assertFalse(ok_bad)
        self.assertIn("不存在", msg_bad)

        # record_confirmation MUST also reject bogus option
        with self.assertRaises(ValueError):
            record_confirmation(self.test_dir, trip, selected_option="non-existent-opt")

        # Option added to trip.options AFTER draft (not in reviewed receipt) MUST fail
        raw_extra = copy.deepcopy(raw)
        raw_extra["options"].append({"option_id": "opt-unreviewed", "name": "新增未审阅选项"})
        trip_extra = normalize_trip(raw_extra)
        ok_unrev, msg_unrev, _ = verify_draft_receipt(self.test_dir, trip_extra, selected_option="opt-unreviewed")
        self.assertFalse(ok_unrev)
        self.assertIn("未经审阅", msg_unrev)

        # Direct helper check
        ok_h, _ = check_option_membership(trip, "", [])
        self.assertTrue(ok_h)

    # 5. Frozen source digest before render-time mutations vs post-final edits
    def test_frozen_source_digest_vs_render_overrides_and_post_final_edit(self) -> None:
        raw = _make_raw_trip()
        # Add a basemap JSON file so load_trip_with_context expands day["basemap"] in memory
        bm_dir = self.test_dir / "assets"
        bm_dir.mkdir(parents=True, exist_ok=True)
        (bm_dir / "d1_bm.json").write_text(json.dumps({"bbox": [139.7, 35.6, 139.8, 35.8]}), encoding="utf-8")
        raw["days"][0]["basemap"] = "assets/d1_bm.json"
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

        # Freeze source BEFORE any load/render-time mutation
        frozen = freeze_source_digest(self.test_dir)
        self.assertEqual(frozen["file"], "trip.json")
        self.assertEqual(len(frozen["raw_sha256"]), 64)
        self.assertEqual(len(frozen["data_digest"]), 64)

        # Simulate travel_cli final mutations: basemap expansion + art_tier override + revision rewrite
        trip, _, _ = load_trip_with_context(self.trip_path, allow_cache=True)
        self.assertIsInstance(trip["days"][0]["basemap"], dict)  # expanded in memory!
        src_art, src_rev = trip.get("art_tier"), trip.get("revision")
        trip["art_tier"] = "curated"  # --art-tier override
        trip["revision"] = str(trip["revision"]).replace("审阅初稿", "Final 定稿")
        rparams = render_params_from(trip, source_trip={"art_tier": src_art, "revision": src_rev})
        self.assertTrue(rparams["art_tier_overridden"])
        self.assertTrue(rparams["revision_rewritten"])

        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text("<html><body>rendered handbook</body></html>", encoding="utf-8")

        m_path = record_build_manifest(
            self.test_dir,
            trip,
            variant="full",
            files={"handbook_html": html_path},
            source=frozen,
            render_params=rparams,
        )
        manifest = json.loads(m_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["source"]["data_digest"], frozen["data_digest"])
        self.assertEqual(manifest["render_params"]["art_tier"], "curated")
        self.assertIn("Final 定稿", manifest["render_params"]["revision"])

        # Pre/post source check MUST PASS despite art_tier/revision/basemap render mutations!
        self.assertEqual(check_source_against_manifest(self.test_dir, manifest, frozen=frozen), [])
        _tabs6 = ["overview", "day-1", "day-2", "map-view", "shopping", "prep"]
        full_valid_summary = {
            "ok": True,
            "checks": {
                "viewportSweep": {
                    "total": 24,
                    "passed": 24,
                    "widthsTested": [360, 390, 412, 1440],
                    "tabCount": 6,
                    "tabIds": _tabs6,
                    "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in _tabs6],
                },
                "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                "darkModeToggle": "dark",
                "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
            },
            "failures": [],
        }
        _, vrec_ok = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            full_valid_summary,
            expected_source=frozen,
        )
        self.assertTrue(vrec_ok["ok"])
        self.assertTrue(vrec_ok["source_matched"])
        self.assertEqual(vrec_ok["source_data_digest"], frozen["data_digest"])

        # Now edit trip.json AFTER final -> source check MUST FAIL & verify receipt MUST enforce ok=False!
        edited = copy.deepcopy(raw)
        edited["days"][0]["stops"][0]["name"] = "浅草寺（定稿后被改名）"
        self.trip_path.write_text(json.dumps(edited, ensure_ascii=False, indent=2), encoding="utf-8")

        errs = check_source_against_manifest(self.test_dir, m_path, frozen=frozen)
        self.assertIn("SOURCE_DIGEST_MISMATCH", errs)
        self.assertIn("SOURCE_DRIFT_DURING_CHECK", errs)

        _, vrec_bad = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {"viewportSweep": True},
            expected_source=frozen,
        )
        self.assertFalse(vrec_bad["ok"])
        self.assertFalse(vrec_bad["source_matched"])
        self.assertEqual(vrec_bad["summary"]["check_codes"]["source_digest"], "FAIL")

        # Editing trip.json DURING render (between freeze and record_build_manifest) raises SourceDigestError
        with self.assertRaises(SourceDigestError):
            record_build_manifest(
                self.test_dir,
                trip,
                variant="full",
                files={"handbook_html": html_path},
                source=frozen,
            )

        # Legacy manifest without `source` fails source check
        legacy_m = dict(manifest)
        legacy_m.pop("source", None)
        self.assertEqual(check_source_against_manifest(self.test_dir, legacy_m), ["SOURCE_DIGEST_MISSING"])

    # 6. Receipt role path traversal / symlink & corrupt receipt preservation
    def test_receipt_path_escape_and_corrupt_receipt_preserved(self) -> None:
        raw = _make_raw_trip()
        trip = normalize_trip(raw)
        roles = self._write_roles()
        r_path = record_draft_receipt(self.test_dir, trip, roles)

        # Traversal in roles path MUST be rejected
        doc = json.loads(r_path.read_text(encoding="utf-8"))
        doc["roles"]["proposal_pdf"]["path"] = "../outside.pdf"
        r_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok_esc, msg_esc, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertFalse(ok_esc)
        self.assertIn("不安全", msg_esc)

        # Corrupt receipt JSON MUST fail AND preserve the file untouched
        corrupt_text = "{not-valid-json"
        r_path.write_text(corrupt_text, encoding="utf-8")
        ok_cor, msg_cor, _ = verify_draft_receipt(self.test_dir, trip, allow_v2_upgrade=False)
        self.assertFalse(ok_cor)
        self.assertIn("损坏", msg_cor)
        self.assertEqual(r_path.read_text(encoding="utf-8"), corrupt_text)

    # 7. Astra R2 P0-08 & P1-01: 4 required viewport widths + stop booking_ids/zone in v3 + internal plan_digest check
    def test_p0_08_four_widths_and_p1_01_booking_ids_zone_and_internal_digest(self) -> None:
        raw = _make_raw_trip()
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)
        base_dig = plan_digest(trip)

        # P1-01: adding/removing booking_ids or changing stop zone/start_offset MUST change v3 plan_digest
        trip_bk = copy.deepcopy(trip)
        trip_bk["days"][0]["stops"][0]["booking_ids"] = ["bk-parco"]
        self.assertNotEqual(plan_digest(trip_bk), base_dig)

        trip_tz = copy.deepcopy(trip)
        trip_tz["days"][0]["stops"][0]["zone"] = "Asia/Shanghai"
        self.assertNotEqual(plan_digest(trip_tz), base_dig)

        trip_off = copy.deepcopy(trip)
        trip_off["days"][0]["stops"][0]["start_offset"] = "+08:00"
        self.assertNotEqual(plan_digest(trip_off), base_dig)

        # P1-01: receipt file whose internal plan_digest doesn't match filename/current digest MUST FAIL
        roles = self._write_roles()
        r_path = record_draft_receipt(self.test_dir, trip, roles)
        doc = json.loads(r_path.read_text(encoding="utf-8"))
        doc["plan_digest"] = "000000000000000000000000"
        r_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        ok_mis, msg_mis, _ = verify_draft_receipt(self.test_dir, trip, allow_v2_upgrade=False)
        self.assertFalse(ok_mis)
        self.assertIn("plan_digest", msg_mis)

        # P0-08: verify receipt MUST reject missing 412px width & accept full 4 widths [360,390,412,1440]
        frozen = freeze_source_digest(self.trip_path)
        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text("<html><body>ok</body></html>", encoding="utf-8")
        m_path = record_build_manifest(self.test_dir, trip, variant="full", files={"handbook_html": html_path}, source=frozen)

        _, vrec_3w = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {"checks": {"viewportSweep": {"total": 18, "passed": 18, "widthsTested": [360, 390, 1440], "tabCount": 6}}},
            expected_source=frozen,
        )
        self.assertFalse(vrec_3w["ok"])
        self.assertEqual(vrec_3w["summary"]["check_codes"]["viewport_sweep"], "FAIL")

        _tabs6_4w = ["overview", "day-1", "day-2", "map-view", "shopping", "prep"]
        _, vrec_4w = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "checks": {
                    "viewportSweep": {
                        "total": 24,
                        "passed": 24,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 6,
                        "tabIds": _tabs6_4w,
                        "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in _tabs6_4w],
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                    "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                    "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
                }
            },
            expected_source=frozen,
        )
        self.assertTrue(vrec_4w["ok"])
        self.assertEqual(vrec_4w["summary"]["check_codes"]["viewport_sweep"], "PASS")
        self.assertEqual(vrec_4w["summary"]["widths_tested"], [360, 390, 412, 1440])

        _, vrec_dest = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "checks": {
                    "viewportSweep": {"total": 24, "passed": 24, "widthsTested": [360, 390, 412, 1440], "tabCount": 6},
                    "navFromCurrentLocation": {"badOrigin": [], "badMissingOrEmpty": [], "badHotspotDest": ["d1-s03!=d1-s02"]},
                }
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_dest["ok"])
        self.assertEqual(vrec_dest["summary"]["check_codes"]["nav_from_current_location"], "FAIL")

        # Symlink role file (best-effort; skip symlink sub-check if OS denies privilege)
        r_path = record_draft_receipt(self.test_dir, trip, roles)
        outside = CACHE_ROOT / f"outside-{uuid.uuid4().hex[:8]}.pdf"
        outside.write_bytes(b"outside-secret")
        try:
            link_pdf = self.test_dir / "初稿" / "link.pdf"
            try:
                os.symlink(outside, link_pdf)
            except (OSError, NotImplementedError):
                return
            doc2 = json.loads(r_path.read_text(encoding="utf-8"))
            doc2["roles"]["proposal_pdf"] = {"path": "初稿/link.pdf", "sha256": file_sha256(outside)}
            r_path.write_text(json.dumps(doc2, ensure_ascii=False, indent=2), encoding="utf-8")
            ok_sym, msg_sym, _ = verify_draft_receipt(self.test_dir, trip)
            self.assertFalse(ok_sym)
            self.assertIn("不安全", msg_sym)
        finally:
            outside.unlink(missing_ok=True)

    # 8. Astra R3 P0-G1 + P1-01 + P1 double-read race
    def test_p0_g1_mandatory_checks_and_cartesian_tab_coverage(self) -> None:
        raw = _make_raw_trip()
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)
        frozen = freeze_source_digest(self.trip_path)
        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(
            '<html><body><nav class="subnav" id="subnav">'
            '<a class="nav-pill" data-view="overview">总览</a>'
            '<a class="nav-pill" data-view="day-1">D1</a>'
            '<a class="nav-pill" data-view="map-view">地图</a>'
            '<a class="nav-pill" data-view="prep">行前</a>'
            "</nav></body></html>",
            encoding="utf-8",
        )
        m_path = record_build_manifest(self.test_dir, trip, variant="full", files={"handbook_html": html_path}, source=frozen)

        # Counterexample 1: {"ok": true, "checks": {}} MUST fail with ok=False!
        _, vrec_empty = record_verify_receipt_checked(
            self.test_dir, m_path, html_path, True, {"ok": True, "checks": {}}, expected_source=frozen
        )
        self.assertFalse(vrec_empty["ok"])

        # Counterexample 2: 4-width x 1-tab (4/4) MUST fail with ok=False!
        _, vrec_4x1 = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {"total": 4, "passed": 4, "widthsTested": [360, 390, 412, 1440], "tabCount": 1, "tabIds": ["overview"]},
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                },
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_4x1["ok"])
        self.assertEqual(vrec_4x1["summary"]["check_codes"]["viewport_sweep"], "FAIL")

        # Counterexample 3: missing one mandatory check (offlineMap omitted) MUST fail!
        _, vrec_miss = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {
                        "total": 16,
                        "passed": 16,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 4,
                        "tabIds": ["overview", "day-1", "map-view", "prep"],
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                },
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_miss["ok"])

        # Counterexample 4: coveredPairs missing (412, "prep") MUST fail!
        tabs = ["overview", "day-1", "map-view", "prep"]
        pairs_incomplete = [[w, t] for w in (360, 390, 412, 1440) for t in tabs if not (w == 412 and t == "prep")]
        _, vrec_pair = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {
                        "total": 16,
                        "passed": 16,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 4,
                        "tabIds": tabs,
                        "coveredPairs": pairs_incomplete,
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                },
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_pair["ok"])
        self.assertEqual(vrec_pair["summary"]["check_codes"]["viewport_sweep"], "FAIL")

        # Complete Cartesian coverage + all 8 checks PASS -> ok=True!
        pairs_full = [[w, t] for w in (360, 390, 412, 1440) for t in tabs]
        _, vrec_good = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {
                        "total": 16,
                        "passed": 16,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 4,
                        "tabIds": tabs,
                        "coveredPairs": pairs_full,
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                    "privacy": {"ok": True, "leakCount": 0, "leaks": []},
                    "hashRouting": {"ok": True, "day1Active": ["day-1"], "skipActive": ["day-1"], "overviewActive": ["overview"]},
                },
            },
            expected_source=frozen,
        )
        self.assertTrue(vrec_good["ok"], vrec_good)

        # Sign-Off P0-G counterexample 5: deleting entire coveredPairs while keeping 16/16 count MUST FAIL!
        _, vrec_no_pairs = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {
                        "total": 16,
                        "passed": 16,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 4,
                        "tabIds": tabs,
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                },
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_no_pairs["ok"])
        self.assertEqual(vrec_no_pairs["summary"]["check_codes"]["viewport_sweep"], "FAIL")

        # Sign-Off P0-G counterexample 6: deleting BOTH tabIds and coveredPairs MUST FAIL!
        _, vrec_no_both = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "checks": {
                    "viewportSweep": {
                        "total": 16,
                        "passed": 16,
                        "widthsTested": [360, 390, 412, 1440],
                        "tabCount": 4,
                    },
                    "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                    "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                    "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                    "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                    "darkModeToggle": "dark",
                    "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
                },
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_no_both["ok"])
        self.assertEqual(vrec_no_both["summary"]["check_codes"]["viewport_sweep"], "FAIL")

        # Sign-Off P0-G counterexample 7: flat PASS dict with NO checks detail MUST FAIL!
        _, vrec_flat = record_verify_receipt_checked(
            self.test_dir,
            m_path,
            html_path,
            True,
            {
                "ok": True,
                "viewport_sweep": "PASS",
                "nav_from_current_location": "PASS",
                "mobile_day1_screen1": "PASS",
                "meal_single_select": "PASS",
                "done_auto_group": "PASS",
                "dark_mode_toggle": "PASS",
                "offline_map": "PASS",
                "source_digest": "PASS",
            },
            expected_source=frozen,
        )
        self.assertFalse(vrec_flat["ok"])

    def test_p1_01_v3_digest_covers_queue_service_late_checkin_basis_and_tokyo_v2_upgrade_ok(self) -> None:
        raw = _make_raw_trip()
        trip = normalize_trip(raw)
        base_dig = plan_digest(trip)

        # queue_service_min mutation changes v3 digest
        t_q = copy.deepcopy(trip)
        t_q["days"][0]["stops"][0]["queue_service_min"] = 20
        d_q20 = plan_digest(t_q)
        self.assertNotEqual(d_q20, base_dig)
        t_q["days"][0]["stops"][0]["queue_service_min"] = 80
        self.assertNotEqual(plan_digest(t_q), d_q20)

        # late_checkin_until mutation changes v3 digest
        t_lc = copy.deepcopy(trip)
        t_lc["stays"][0]["late_checkin_until"] = "23:00"
        d_lc23 = plan_digest(t_lc)
        self.assertNotEqual(d_lc23, base_dig)
        t_lc["stays"][0]["late_checkin_until"] = "21:00"
        self.assertNotEqual(plan_digest(t_lc), d_lc23)

        # leg basis mutation (checked vs "") changes v3 digest
        t_b = copy.deepcopy(trip)
        t_b["days"][0]["route_legs"][0]["basis"] = "checked"
        d_bc = plan_digest(t_b)
        self.assertNotEqual(d_bc, base_dig)
        t_b["days"][0]["route_legs"][0]["basis"] = ""
        self.assertNotEqual(plan_digest(t_b), d_bc)

    def test_p1_html_hash_double_read_race_eliminated(self) -> None:
        from unittest import mock
        import gate as gate_mod

        raw = _make_raw_trip()
        self.trip_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        trip = normalize_trip(raw)
        frozen = freeze_source_digest(self.trip_path)
        html_path = self.test_dir / "定稿" / "行程总规划.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text("<html><body>ok</body></html>", encoding="utf-8")
        m_path = record_build_manifest(self.test_dir, trip, variant="full", files={"handbook_html": html_path}, source=frozen)
        good_sha = file_sha256(html_path)
        bad_sha = "f" * 64

        html_calls = {"n": 0}
        real_sha = gate_mod.file_sha256

        def flaky_sha(p: Path) -> str:
            if Path(p).resolve() == html_path.resolve():
                html_calls["n"] += 1
                return bad_sha if html_calls["n"] == 1 else good_sha
            return real_sha(p)

        _tabs4_dr = ["overview", "day-1", "map-view", "prep"]
        full_summary = {
            "ok": True,
            "checks": {
                "viewportSweep": {
                    "total": 16,
                    "passed": 16,
                    "widthsTested": [360, 390, 412, 1440],
                    "tabCount": 4,
                    "tabIds": _tabs4_dr,
                    "coveredPairs": [[w, t] for w in (360, 390, 412, 1440) for t in _tabs4_dr],
                },
                "mobileDay1Screen1": {"mapCollapsed": True, "firstItemTop": 220, "itemCount": 2},
                "navFromCurrentLocation": {"stopCardCount": 2, "stopPrimaryLinkCount": 2, "badOrigin": [], "badMissingOrEmpty": []},
                "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
                "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
                "darkModeToggle": "dark",
                "offlineMap": {"hasLeaflet": True, "markers": 2, "polylines": 1, "badMapCardNav": []},
            },
        }
        with mock.patch.object(gate_mod, "file_sha256", side_effect=flaky_sha):
            _, vrec = record_verify_receipt_checked(
                self.test_dir, m_path, html_path, True, full_summary, expected_source=frozen
            )
        # HTML must be hashed ONLY ONCE -> bad_sha caught -> manifest_matched=False & ok=False!
        self.assertEqual(html_calls["n"], 1)
        self.assertFalse(vrec["ok"])
        self.assertFalse(vrec["manifest_matched"])
        self.assertEqual(vrec["html_sha256"], bad_sha)


if __name__ == "__main__":
    unittest.main()
