"""Stage 1 compatibility and regression tests. All writable trips use a temporary cache."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = SCRIPTS.parents[3]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import gate
import schema_model
import travel_cli
import validator
from boundary import CACHE_ROOT


class WorkflowCompatibilityTests(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=CACHE_ROOT, prefix="京都-")
        self.addCleanup(scratch.cleanup)
        self.tdir = Path(scratch.name)
        self.source = self.tdir / "trip.json"
        self.parser = travel_cli.build_parser()

    def cli(self, command, *args, expect=0):
        target = [] if command == "init" else [str(self.source)]
        ns = self.parser.parse_args([command, *target, *args, "--allow-cache"])
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(getattr(travel_cli, f"cmd_{command}")(ns), expect, err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else {}

    def scaffold(self, days=1):
        self.cli("init", self.tdir.name, "--apply", "--days", str(days), "--lang", "en")
        return json.loads(self.source.read_text(encoding="utf-8"))

    def test_unicode_slug_long_trip_and_no_overwrite(self):
        import os

        self.assertEqual(len(self.scaffold(45)["days"]), 45)
        original = self.source.read_bytes()
        self.cli("init", self.tdir.name, "--apply", expect=2)
        self.assertEqual(self.source.read_bytes(), original)
        self.cli("init", "旅の計画", "--days", "0", expect=2)
        always_bad = ("", ".", "..", "a..b", "a/b", "a\\b", "a\x01b", "D:foo", "private", "tickets", "passports")
        for slug in always_bad:
            with self.subTest(slug=slug):
                self.cli("init", slug, expect=2)
        win_dev = ("NUL", "con.txt", "PRN", "aux", "com9", "Lpt1")
        for slug in win_dev:
            with self.subTest(win_device_slug=slug):
                self.cli("init", slug, expect=2 if os.name == "nt" else 0)
        for slug in ("北海道 🗾", "LPT10", "COM0", "假期" * 35):
            self.assertEqual(self.cli("init", slug)["slug"], slug)

    def test_renderer_version_range_including_windows_cmd(self):
        import subprocess

        spec = "playwright-core@" + json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["dependencies"]["playwright-core"]
        spaced_dir = self.tdir / "Program Files" / "nodejs"
        spaced_dir.mkdir(parents=True)
        node = spaced_dir / "node.exe"
        shim = spaced_dir / "npm.cmd"
        shim.write_text("@echo %6\n", encoding="ascii")
        with mock.patch.object(sys, "platform", "win32"):
            cmd, pkg = travel_cli._npm_install_cmd(str(node), str(shim), self.tdir)
            self.assertEqual((cmd[0], cmd[-1], pkg), (str(shim), spec, spec))
            line = travel_cli._npm_command_line(cmd)
            self.assertTrue(line.startswith('cmd.exe /d /s /c "'))
            self.assertIn(f'"{spec}"', line)
            js = spaced_dir / "node_modules" / "npm" / "bin" / "npm-cli.js"
            js.parent.mkdir(parents=True)
            js.touch()
            direct, pkg = travel_cli._npm_install_cmd(str(node), str(shim), self.tdir)
            self.assertEqual((direct[:2], direct[-1], pkg), ([str(node), str(js)], spec, spec))
        if sys.platform == "win32":
            self.assertEqual(subprocess.check_output(line, text=True).strip(), f'"{spec}"')
        with mock.patch.object(sys, "platform", "linux"):
            cmd, pkg = travel_cli._npm_install_cmd("node", "npm", self.tdir)
            self.assertEqual((cmd[-1], pkg), (spec, spec))

    def test_v3_status_checks_source_html_and_receipt_without_requiring_draft(self):
        raw = self.scaffold()
        trip = schema_model.normalize_trip(raw)
        digest = gate.legacy_plan_digest_v3(trip)
        html = self.tdir / "final" / "handbook.html"
        html.parent.mkdir()
        html.write_bytes(b"<html>historical</html>")
        manifest = gate.record_build_manifest(self.tdir, trip, files={"handbook_html": html})
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        doc.update(digest_version=3, plan_digest=digest)
        manifest.write_text(json.dumps(doc), encoding="utf-8")
        receipt = gate.verify_receipt_path(self.tdir)
        record = {
            "kind": "verify_receipt", "ok": True, "variant": "full", "trip_id": trip["trip_id"],
            "manifest_matched": True, "source_matched": True, "plan_digest": digest,
            "manifest_rel": manifest.relative_to(self.tdir).as_posix(), "manifest_sha256": gate.file_sha256(manifest),
            "html_rel": "final/handbook.html", "html_sha256": gate.file_sha256(html),
            "summary": {"failure_count": 0, "check_codes": dict.fromkeys(gate.V3_REQUIRED_VERIFY_CHECK_CODES, "PASS")},
        }
        receipt.write_text(json.dumps(record), encoding="utf-8")

        def files():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.tdir.rglob("*") if p.is_file()}

        before = files()
        result = self.cli("status", "--brief")
        self.assertEqual(before, files())
        self.assertEqual(result["next_action"], "ready")
        self.assertTrue(result["historical_verified"] and result["upgrade_available"])
        self.assertEqual(result["historical_digest_version"], 3)
        self.assertFalse(gate.verify_build_manifest_match(manifest, html, trip=trip)[0])
        for path, data in (
            (html, b"changed"),
            (self.source, json.dumps(dict(raw, title="New title")).encode()),
            (receipt, json.dumps(dict(record, ok=False)).encode()),
            (receipt, json.dumps(dict(record, manifest_sha256="bad")).encode()),
            (receipt, json.dumps(dict(record, summary={"failure_count": 0, "check_codes": {}})).encode()),
            (manifest, before[manifest][1] + b" "),
        ):
            with self.subTest(path=path):
                path.write_bytes(data)
                status = self.cli("status", "--brief")
                self.assertFalse(status["historical_verified"])
                self.assertNotEqual(status["next_action"], "ready")
                path.write_bytes(before[path][1])

    def fake_raster(self, jobs, *args, **kwargs):
        # Exercise the real receipt/cache code without depending on Chromium.
        for markup, target, *_ in jobs:
            target.write_bytes(markup.encode("utf-8"))

    def test_full_and_html_only_receipts_and_confirmation_are_independent(self):
        raw = self.scaffold()
        with mock.patch.object(travel_cli, "rasterize", self.fake_raster):
            full = self.cli("draft", "--no-basemaps")
        path = Path(full["files"]["receipt"])
        self.assertEqual(path.name, full["plan_digest"] + ".json")
        self.cli("final", "--confirmed", "--html-only", "--decision", "Full review")
        confirmed = path.read_bytes()
        self.assertEqual(json.loads(confirmed)["confirmation"]["decision_note"], "Full review")
        raw["title"] = "A new heading for the draft map"
        self.source.write_text(json.dumps(raw), encoding="utf-8")
        html = self.cli("draft", "--no-basemaps", "--html-only")
        self.assertTrue(gate.verify_draft_receipt(self.tdir, schema_model.normalize_trip(raw))[0])
        hpath = Path(html["files"]["receipt"])
        self.assertEqual(hpath.name, full["plan_digest"] + ".html-only.json")
        self.assertEqual(path.read_bytes(), confirmed)
        self.cli("final", "--confirmed", "--html-only", "--decision", "HTML review")
        self.assertEqual(self.cli("status", "--brief")["next_action"], "run_verify")
        hconfirmed = hpath.read_bytes()
        self.assertEqual(json.loads(hconfirmed)["confirmation"]["decision_note"], "HTML review")
        self.assertEqual(path.read_bytes(), confirmed)
        with mock.patch.object(travel_cli, "rasterize", self.fake_raster), mock.patch("handbook.render_handbook", return_value="OK"):
            result = self.cli("final", "--confirmed", "--decision", "Use full")
            self.assertFalse(result.get("upgraded_from_html_only_draft"))
            self.assertEqual(json.loads(path.read_bytes())["confirmation"]["decision_note"], "Use full")
            self.cli("draft", "--no-basemaps")
        self.assertEqual(hpath.read_bytes(), hconfirmed)
        # Both drafts exist, only HTML-only has a confirmation. Follow the actual approval.
        self.cli("final", "--confirmed", "--html-only")
        self.assertEqual(self.cli("status", "--brief")["next_action"], "run_verify")

    def test_option_change_cannot_overwrite_the_other_drafts_map(self):
        raw = self.scaffold()
        with mock.patch.object(travel_cli, "rasterize", self.fake_raster):
            full = self.cli("draft", "--no-basemaps")
        original_map = Path(full["files"]["interactive_map_html"])
        original_bytes = original_map.read_bytes()
        raw.update(title="Changed label", options=[{"option_id": "new", "name": "New option"}], selected_option="new")
        self.source.write_text(json.dumps(raw), encoding="utf-8")
        html = self.cli("draft", "--no-basemaps", "--html-only")
        self.assertEqual(full["plan_digest"], html["plan_digest"])
        self.assertNotEqual(original_map, Path(html["files"]["interactive_map_html"]))
        self.assertEqual(original_map.read_bytes(), original_bytes)

    def test_full_final_from_html_draft_and_title_invalidates_every_card(self):
        raw = self.scaffold(7)
        draft = self.cli("draft", "--no-basemaps", "--html-only")
        path = Path(draft["files"]["receipt"])
        self.assertIsNone(json.loads(path.read_bytes())["confirmation"])
        cards = []

        def raster(jobs, *args, **kwargs):
            cards.extend(markup for markup, _, _, _, kind in jobs if kind == "card")
            self.fake_raster(jobs)

        def build():
            cards.clear()
            with mock.patch.object(travel_cli, "rasterize", raster), mock.patch("handbook.render_handbook", return_value="OK"):
                result = self.cli("final", "--confirmed", "--with-exec-cards")
            self.assertTrue(result["upgraded_from_html_only_draft"])
            self.assertEqual(result["render_mode"], "full")
            self.assertEqual(result["files"]["exec_cards"], 7)
            self.assertTrue(result["files"]["xhs_posters"])
            self.assertTrue(json.loads(path.read_bytes())["confirmation"]["confirmed_at"])

        build()
        self.assertEqual(len(cards), 7)
        build()
        self.assertFalse(cards)
        raw["title"] = "Changed root heading"
        self.source.write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(gate.plan_digest(schema_model.normalize_trip(raw)), draft["plan_digest"])
        build()
        self.assertEqual(len(cards), 7)
        self.assertTrue(all(raw["title"] in card for card in cards))
        self.assertFalse(gate.receipt_path(self.tdir, draft["plan_digest"]).exists())

    def test_legacy_html_only_filename_and_tampered_artifact(self):
        raw = self.scaffold()
        draft = self.cli("draft", "--no-basemaps", "--html-only")
        legacy = gate.receipt_path(self.tdir, draft["plan_digest"])
        Path(draft["files"]["receipt"]).rename(legacy)
        self.assertTrue(gate.check_draft_receipt(self.tdir, schema_model.normalize_trip(raw))[0])
        self.cli("final", "--confirmed", "--html-only")
        self.assertIsNotNone(json.loads(legacy.read_bytes())["confirmation"])
        Path(draft["files"]["proposal_html"]).write_bytes(b"changed")
        self.cli("final", "--confirmed", expect=4)


class ValidatorCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.stop = {"name": "Museum"}
        self.day = {"date": "2027-04-10", "city": "Tokyo", "stops": [self.stop]}
        self.trip = {"title": "Test", "revision": "V1", "days": [self.day]}

    def test_palette_from_assets_unknown_theme_and_enum_warnings(self):
        palettes = schema_model.load_palettes()
        palettes["palettes"]["New-SEASON"] = {"label": "Seasonal"}
        with mock.patch.object(schema_model, "load_palettes", return_value=palettes):
            self.trip["theme"] = " New-Season "
            report = validator.validate_trip(self.trip, strict_schema=True)
            self.assertTrue(report.ok, report.errors)
            self.assertNotIn("INVALID_THEME", {i.code for i in report.warnings})
            self.assertEqual(schema_model.resolve_palette(self.trip)["id"], "New-SEASON")

        report = validator.validate_trip(self.trip, strict_schema=True)
        self.assertTrue(report.ok, report.errors)
        self.assertIn("INVALID_THEME", {i.code for i in report.warnings})
        self.assertIn(schema_model.resolve_palette(self.trip)["id"], schema_model.load_palettes()["palettes"])

        self.trip.update(lang="xx", output_layout="custom", nav_provider="maps", art_tier="high")
        self.stop["nav_provider"] = "maps"
        report = validator.validate_trip(self.trip)
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(
            {(w.code, w.location) for w in report.warnings if w.code.startswith("INVALID_")},
            {
                ("INVALID_THEME", "trip.theme"), ("INVALID_LANG", "trip.lang"),
                ("INVALID_OUTPUT_LAYOUT", "trip.output_layout"), ("INVALID_ART_TIER", "trip.art_tier"),
                ("INVALID_NAV_PROVIDER", "trip.nav_provider"), ("INVALID_NAV_PROVIDER", "days[1].stops[1].nav_provider"),
            },
        )

    def test_zone_forms_and_posix_iana_precedence(self):
        from datetime import datetime, timedelta
        from time_calc import parse_timezone

        for zone in ("UTC+08:00", "-05:30", "HND", "Etc/GMT+5"):
            with self.subTest(zone=zone):
                self.trip["home_zone"] = self.day["zone"] = self.stop["zone"] = zone
                report = validator.validate_trip(self.trip)
                self.assertTrue(report.ok, report.errors)
        self.assertEqual(datetime(2027, 4, 10, tzinfo=parse_timezone("Etc/GMT+5")).utcoffset(), timedelta(hours=-5))

    def test_draft_references_deadline_notes_and_scalar_names(self):
        self.trip["bookings"] = [{"id": "ticket", "name": "Ticket", "deadline": "到店前一天电话确认"}]
        self.trip["flights"] = [{
            "flight_id": "f1", "flight_no": "NH101", "dep_iata": "HND", "arr_iata": "CTS",
            "dep_local": "2027-04-10T07:00", "arr_local": "2027-04-10T08:30",
        }]
        self.day["city"] = 1
        self.stop.update(name=0, lat=35.6, lon=139.7, flight_id="pending", booking_id="later")
        self.day["stops"].extend([
            {"name": "Airport check-in", "deadline": "09:00", "lat": 35.5, "lon": 139.7},
            {"name": "Hotel", "lat": 35.6, "lon": 139.8},
        ])
        report = validator.validate_trip(self.trip)
        self.assertTrue(report.ok, report.errors)
        self.assertTrue({
            "INVALID_CITY", "INVALID_STOP_NAME", "BROKEN_STOP_FLIGHT_REF", "BROKEN_BOOKING_REF",
            "INVALID_BOOKING_DEADLINE", "DEADLINE_AFTER_FLIGHT_DEP",
        }.issubset({w.code for w in report.warnings}), report.warnings)
        self.stop["booking_ids"] = ["later"]
        self.assertIn("BROKEN_BOOKING_REF", {e.code for e in validator.validate_trip(self.trip).errors})


class HomeAndBasemapCompatibilityTests(unittest.TestCase):
    def setUp(self):
        from boundary import CACHE_ROOT

        CACHE_ROOT.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=CACHE_ROOT)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.tdir = self.root / "notes-trip"
        self.tdir.mkdir()
        self.trip = {
            "trip_id": "trp_notes101", "data_revision": 2, "title": "Tokyo",
            "days": [{"city": "Tokyo", "date": "2027-01-01", "stops": [
                {"name": "Museum", "local": "美術館", "lat": 31.2, "lon": 121.5, "coord_system": "gcj02"},
                {"name": "Station", "stop_id": "d1-s02"},
            ]}],
        }
        self.pack = {"schema": "trip-pack/v1", "trip_id": self.trip["trip_id"], "data_revision": 1}
        self.note = {"day_id": "d1", "stop_id": "d1-s01", "note": "Use the side entrance"}

    def test_normalized_derived_stop_requires_name_across_revisions(self):
        from home_pack import parse_home_pack

        normalized = schema_model.normalize_trip(self.trip)
        twice = schema_model.normalize_trip(normalized)
        self.assertEqual(twice, normalized)
        self.assertNotIn("_explicit_stop_id", json.dumps(twice))
        self.assertNotIn("stop_id", self.trip["days"][0]["stops"][0])
        for trip in (self.trip, normalized, twice):
            for attrs, matches in [
                ({}, False), ({"stop_name": "Former stop"}, False),
                ({"stop_name": "Museum"}, True), ({"name": "museum"}, True),
                ({"local": "美術館"}, True), ({"stop_id": "d1-s02"}, True),
            ]:
                with self.subTest(attrs=attrs):
                    pack = dict(self.pack, field_notes=[dict(self.note, **attrs)])
                    parsed = parse_home_pack(pack, trip)
                    self.assertEqual(bool(parsed["matched_field_notes"]), matches)
                    self.assertEqual(bool(parsed["unmatched_field_notes"]), not matches)
            old = dict(self.pack, field_notes=[self.note], data_revision=2)
            self.assertEqual(parse_home_pack(old, trip)["matched_field_notes"], [self.note])

    def test_bad_notes_leave_checkins_and_long_sanitized_notes_intact(self):
        from home_pack import parse_home_pack

        self.pack.update(data_revision=2, checkins=[{"day_id": "d1", "stop_id": "d1-s01", "state": "visited"}])
        for bad in ("broken", None, {}, ["bad"], [{}], [dict(self.note, note=" ")], [dict(self.note, note=[])]):
            with self.subTest(bad=bad):
                parsed = parse_home_pack(dict(self.pack, field_notes=bad), self.trip)
                self.assertEqual(parsed["matched_checkins"], self.pack["checkins"])
                self.assertEqual(len(parsed["unmatched_field_notes"]), 1)
                self.assertTrue(parsed["warnings"])
        note = ("展览" * 120) + "\nAfter lunch\nhttps://example.org/page?token=hidden PNR: ZX9876543210"
        parsed = parse_home_pack(dict(self.pack, field_notes=[None, dict(self.note, note=note)]), self.trip)
        cleaned = parsed["matched_field_notes"][0]["note"]
        self.assertIn(("展览" * 120) + "\nAfter lunch\n", cleaned)
        self.assertNotIn("ZX9876543210", cleaned)
        self.assertNotIn("hidden", cleaned)

    def test_home_brief_and_archive_keep_long_notes_ledger_and_checkins(self):
        import argparse
        from contextlib import redirect_stdout
        import io

        source = self.tdir / "trip.json"
        source.write_text(json.dumps(self.trip), encoding="utf-8")
        original = source.read_bytes()
        text = "好看的展品" * 70 + "\n\nSecond floor"
        self.pack.update(
            field_notes=[{}, dict(self.note, stop_name="Museum", note=text), self.note],
            checkins=[{"day_id": "d1", "stop_id": "d1-s02", "state": "visited"}],
            ledger={"trip_id": self.trip["trip_id"], "base_currency": "JPY", "events": [{
                "event_id": "mob-1", "ts": "2027-01-01T12:00:00+09:00", "kind": "expense",
                "amount_minor": 700, "currency": "JPY", "category": "餐饮", "source": "mobile_draft",
            }]},
        )
        (self.tdir / "pack.json").write_text(json.dumps(self.pack), encoding="utf-8")
        for apply in (False, True):
            args = argparse.Namespace(trip=source, pack="pack.json", library_dir=self.root / "library",
                                      allow_cache=True, brief=True, apply=apply)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(travel_cli.cmd_home(args), 0)
            brief = json.loads(output.getvalue())
            self.assertEqual(brief["field_notes_count"], 1)
            self.assertEqual(len(brief["unmatched_field_notes"]), 2)
            self.assertTrue(brief["warnings"])
        self.assertEqual(source.read_bytes(), original)
        ledger = json.loads((self.tdir / "private" / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["events"]), 1)
        recap = (self.tdir / "recap.md").read_text(encoding="utf-8")
        self.assertIn(text, recap)
        self.assertNotIn(self.note["note"], recap)
        self.assertIn("1 / 2", recap)

    def test_external_basemap_json_and_case_insensitive_paths(self):
        from cli_cache import collect_referenced_basemaps, prune_orphan_basemaps

        bm = self.tdir / "assets" / "basemaps"
        bm.mkdir(parents=True)

        def external(n):
            doc = {"art": f"Assets\\BASEMAPS\\Map{n}.WEBP"}
            (bm / f"{n}.json").write_text(json.dumps(doc), encoding="utf-8-sig")
            (bm / f"map{n}.webp").touch()
            return f"assets/basemaps/{n}.json"

        day = {
            "basemap": external(1), "basemap_art": external(2),
            "atlas_basemaps": {"footprint": external(3)},
            "atlas_pages": [{"basemap": external(4)}, {"basemap_art": external(5)}],
        }
        raw = {"art": external(6), "overview_basemap": external(7), "days": [day]}
        source = self.tdir / "trip.json"
        source.write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(collect_referenced_basemaps(self.tdir), {f"map{i}.webp" for i in range(1, 8)})
        raw["art"] = "ASSETS/BASEMAPS/MAP6.WEBP"
        source.write_text(json.dumps(raw), encoding="utf-8")
        (bm / "orphan.png").touch()
        applied = prune_orphan_basemaps(self.tdir, dry_run=False, allow_cache=True)
        self.assertEqual(applied["deleted"], ["orphan.png"])
        self.assertEqual(len(list(bm.glob("*.webp"))), 7)
        source.unlink()
        with self.assertRaises(FileNotFoundError):
            prune_orphan_basemaps(self.tdir, dry_run=False, allow_cache=True)
        self.assertEqual(len(list(bm.glob("*.webp"))), 7)


class NavigationAndRankingTests(unittest.TestCase):
    def test_amap_long_labels_keep_both_coordinates(self):
        from urllib.parse import parse_qs, urlsplit
        from geo_nav import directions_url

        for name in ("站" * 240, "A&B"):
            with self.subTest(name_length=len(name)):
                route = directions_url(
                    origin_text=name, dest_text=name, mode="walk", coord_system="gcj02",
                    origin_lon=116.4, origin_lat=39.9, dest_lon=116.5, dest_lat=40.1,
                )
                self.assertEqual(route["provider"], "amap")
                self.assertLessEqual(len(route["url"]), 2048)
                parts = urlsplit(route["url"])
                self.assertEqual((parts.scheme, parts.netloc, parts.path), ("https", "uri.amap.com", "/navigation"))
                query = parse_qs(parts.query)
                self.assertEqual(query["mode"], ["walk"])
                for key, coords in (("from", "116.400000,39.900000"), ("to", "116.500000,40.100000")):
                    self.assertEqual(query[key], [coords + "," + name[:40]])

    def test_mixed_currency_ties_ignore_raw_amounts(self):
        from quotes import rank_flight_offers, rank_hotel_offers

        for rank, fee, labels, details in (
            (rank_flight_offers, "base_fare", {"fastest", "best_timing"}, {"duration_min": 90, "stops": 0}),
            (rank_hotel_offers, "room_rate", {"best_transit", "best_flex"},
             {"transit_min_to_hub": 20, "free_cancel_until": "2027-04-10T18:00+09:00"}),
        ):
            with self.subTest(rank=rank.__name__):
                snapshots = []
                for amounts in ((20, 3000, 50), (500, 200, 10)):
                    offers = [
                        dict(details, observation_id=oid, currency=currency,
                             fees={fee: {"amount": amount, "status": "extra"}, "taxes_fees": {"status": "included"}})
                        for (oid, currency), amount in zip((("a", "USD"), ("b", "JPY"), ("c", "USD")), amounts)
                    ]
                    mixed = rank(offers)
                    self.assertTrue(mixed["currency_mixed"])
                    picks = {p["pick_key"]: p["observation_id"] for p in mixed["picks"]}
                    self.assertEqual(set(picks), labels)
                    snapshots.append(picks)
                    usd = rank(offers, currency="USD")
                    self.assertFalse(usd["currency_mixed"])
                    self.assertEqual(usd["picks"][0]["pick_key"], "cheapest")
                    self.assertEqual(usd["picks"][0]["observation_id"], "a" if amounts[0] < amounts[2] else "c")
                self.assertEqual(*snapshots)


class ExecutionCardLanguageTests(unittest.TestCase):
    def test_english_cards_and_gallery_have_no_chinese_ui(self):
        from exec_cards import render_daily_gallery, render_execution_cards_for_day

        day = {
            "city": "Tokyo", "overnight": "Ueno", "date": "2027-04-10",
            "alternatives": [{"when": "Rain", "plan": "Museum"}], "notes": ["Bring a pass"],
            "stops": [{"name": "Gate", "optional": True, "deadline": "12:00", "leg": {"mode": "Walk"}}] * 6,
        }
        trip = {"lang": "en-US", "days": [day], "output_layout": "portable"}
        cards = render_execution_cards_for_day(trip, day, 1, {})
        self.assertEqual(len(cards), 2)
        gallery = render_daily_gallery(trip, {1: ["map.png"]}, {1: ["card.png"]})
        for page in [*cards, gallery]:
            self.assertIn('<html lang="en">', page)
            self.assertNotRegex(page, r"[\u3400-\u9fff]")
        for label in ("Flexible", "[Optional]", "Next leg", "Overnight", "Version", "Deadlines on this page"):
            self.assertIn(label, cards[0])
        self.assertIn("Plan B (Rain)", cards[1])
        self.assertIn("Daily gallery", gallery)
        self.assertIn('href="handbook.html"', gallery)
        self.assertIn("Download", gallery)
        zh = render_execution_cards_for_day({"lang": "zh"}, day, 1, {})
        self.assertIn("下一程", zh[0])
        self.assertIn("备选（Rain）", zh[1])


class Stage1ReviewRegressionTests(unittest.TestCase):
    def test_numeric_zero_stop_name_and_bool_rejection(self):
        raw = {
            "title": "Numeric Stop",
            "revision": "V1",
            "days": [{"date": "2027-04-10", "city": 100, "stops": [{"name": 0}]}],
        }
        rep = validator.validate_trip(raw)
        self.assertTrue(rep.ok, rep.errors)
        norm = schema_model.normalize_trip(raw)
        self.assertEqual(norm["days"][0]["city"], "100")
        self.assertEqual(norm["days"][0]["stops"][0]["name"], "0")

        raw_bool = {
            "title": "Bool Stop",
            "revision": "V1",
            "days": [{"date": "2027-04-10", "city": True, "stops": [{"name": False}]}],
        }
        rep_b = validator.validate_trip(raw_bool)
        self.assertFalse(rep_b.ok)
        self.assertTrue({"INVALID_CITY", "INVALID_STOP_NAME"} <= {e.code for e in rep_b.errors})

    def test_quotes_mixed_case_currency_ranks_cheapest_accurately(self):
        from quotes import rank_flight_offers, rank_hotel_offers

        flts = [
            {"observation_id": "hi", "currency": "USD", "duration_min": 120, "stops": 0,
             "fees": {"base_fare": {"amount": 200, "status": "extra"}, "taxes_fees": {"status": "included"}}},
            {"observation_id": "lo", "currency": "usd", "duration_min": 120, "stops": 0,
             "fees": {"base_fare": {"amount": 10, "status": "extra"}, "taxes_fees": {"status": "included"}}},
        ]
        res_f = rank_flight_offers(flts)
        self.assertFalse(res_f["currency_mixed"])
        self.assertEqual(res_f["picks"][0]["observation_id"], "lo")

        htls = [
            {"observation_id": "hi", "currency": "USD", "transit_min_to_hub": 10,
             "fees": {"room_rate": {"amount": 200, "status": "extra"}, "taxes_fees": {"status": "included"}}},
            {"observation_id": "lo", "currency": "usd", "transit_min_to_hub": 10,
             "fees": {"room_rate": {"amount": 10, "status": "extra"}, "taxes_fees": {"status": "included"}}},
        ]
        res_h = rank_hotel_offers(htls)
        self.assertFalse(res_h["currency_mixed"])
        self.assertEqual(res_h["picks"][0]["observation_id"], "lo")

    def test_cli_cache_expands_geojson_and_extensionless_basemap_refs(self):
        from cli_cache import collect_referenced_basemaps

        CACHE_ROOT.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE_ROOT, prefix="bm-meta-") as td:
            tdir = Path(td)
            bm = tdir / "assets" / "basemaps"
            bm.mkdir(parents=True)
            (bm / "layer.geojson").write_text(json.dumps({"art": "assets/basemaps/used-geo.webp"}), encoding="utf-8")
            (bm / "rawmeta").write_text(json.dumps({"art": "assets/basemaps/used-raw.webp"}), encoding="utf-8")
            raw = {"days": [{"basemap": "assets/basemaps/layer.geojson", "basemap_art": "assets/basemaps/rawmeta"}]}
            (tdir / "trip.json").write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(collect_referenced_basemaps(tdir), {"used-geo.webp", "used-raw.webp"})

    def test_checkins_cross_revision_matches_stop_name_and_blocks_swapped(self):
        import home_pack

        trip = schema_model.normalize_trip({
            "trip_id": "trp_chk", "title": "Chk", "revision": "V2", "data_revision": 2,
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Museum"}]}],
        })
        # Checkin with matching stop_name matches across revision bump even on derived stop_id
        pack_match = {
            "schema": "trip-pack/v1", "trip_id": "trp_chk", "data_revision": 1,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Museum"}],
        }
        p1 = home_pack.parse_home_pack(pack_match, trip)
        self.assertEqual(len(p1["matched_checkins"]), 1)
        # Checkin carrying mismatched stop_name or missing name on swapped revision is unmatched cleanly
        pack_swap = {
            "schema": "trip-pack/v1", "trip_id": "trp_chk", "data_revision": 1,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Airport"}],
        }
        p2 = home_pack.parse_home_pack(pack_swap, trip)
        self.assertEqual(len(p2["matched_checkins"]), 0)
        self.assertEqual(len(p2["unmatched_entities"]["checkins"]), 1)

    def test_handbook_day_stop_name_preserves_typographic_apostrophe(self):
        import handbook_day

        trip = schema_model.normalize_trip({
            "title": "Paris", "revision": "V1",
            "days": [{
                "day_id": "d1", "date": "2027-04-10", "city": "Paris",
                "stops": [
                    {"stop_id": "d\u2019Orsay", "name": "Musée d\u2019Orsay", "local": "Musée d\u2019Orsay"},
                    {"name": "Positional Stop"},
                ],
                "meals": [{
                    "meal_id": "m1", "meal": "Lunch",
                    "picks": [{"cand_id": "c\u2019Foo", "name": "Bistro Foo"}],
                }],
            }],
        })
        from handbook_media import _MediaStore
        html_out, _, _, _ = handbook_day.render_day_pages(
            trip, trip["days"], region="France", pal={}, day_colors=["#C04830"],
            art_fn=lambda _: "", media=_MediaStore(), png_map={}, map_png_map={},
            xhs_rel_map={}, xhs_map_rel_map={}, all_passes=[], take_home_featured={}, s_idx_global=0,
        )
        joined = "".join(html_out)
        self.assertIn('data-stop-name="Musée d\u2019Orsay"', joined)
        self.assertIn('data-stop-local="Musée d\u2019Orsay"', joined)
        self.assertIn('data-stop-id="d\u2019Orsay"', joined)
        self.assertIn('data-explicit-id="1"', joined)
        self.assertIn('data-explicit-id="0"', joined)
        self.assertIn('data-stop-key="d1:stop:d\u2019Orsay"', joined)
        self.assertIn('data-typo-legacy-key="d1:stop:d&#x27;Orsay"', joined)
        self.assertIn('data-cand-id="c\u2019Foo"', joined)
        self.assertIn('data-typo-cand-id="c&#x27;Foo"', joined)

        # Real _sanitize_public_trip_view + render_handbook preserves _explicit_stop_id=False -> data-explicit-id="0"
        pub_trip = travel_cli._sanitize_public_trip_view(trip)
        import handbook

        html_full = handbook.render_handbook(
            pub_trip,
            {"art": lambda _: "", "stop_art": lambda _: "", "trip_dir": Path("."), "palette": pub_trip["_palette"]},
            png_map={},
            map_png_map={},
            xhs_rel_map={},
            xhs_map_rel_map={},
        )
        self.assertIn('data-stop-id="d\u2019Orsay" data-explicit-id="1"', html_full)
        self.assertIn('data-stop-id="d1-s02" data-explicit-id="0"', html_full)

    def _minimal_trip(self):
        return {
            "trip_id": "trp_r2test",
            "title": "Round 2 Test",
            "revision": "V1",
            "region": "Japan",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "Tokyo",
                    "zone": "Asia/Tokyo",
                    "stops": [{"stop_id": "d1-s01", "name": "Shibuya", "lat": 35.6595, "lon": 139.7004}],
                }
            ],
        }

    def test_cmd_verify_preserves_intact_historical_v3_receipt_and_cli_serve_honors_it(self):
        import argparse
        import cli_serve

        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td:
            tdir = Path(td)
            tpath = tdir / "trip.json"
            trip_data = self._minimal_trip()
            tpath.write_text(json.dumps(trip_data, ensure_ascii=False, indent=2), encoding="utf-8")
            norm_trip = schema_model.normalize_trip(trip_data)
            out_dir = tdir / "定稿"
            out_dir.mkdir(parents=True, exist_ok=True)
            html_path = out_dir / "行程总规划.html"
            html_path.write_text("<!doctype html><html><body>v3 handbook</body></html>", encoding="utf-8")
            mpath = gate.record_build_manifest(
                tdir, norm_trip, variant="full", files={"handbook_html": html_path},
            )
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            v3_dig = gate.legacy_plan_digest_v3(norm_trip)
            mdata["digest_version"] = gate.V3_DIGEST_VERSION
            mdata["plan_digest"] = v3_dig
            mpath.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")
            vpath = gate.verify_receipt_path(tdir, "full")
            vpath.write_text(json.dumps({
                "schema": 1,
                "kind": "verify_receipt",
                "trip_id": "trp_r2test",
                "variant": "full",
                "ok": True,
                "manifest_matched": True,
                "source_matched": True,
                "plan_digest": v3_dig,
                "manifest_rel": mpath.relative_to(tdir).as_posix(),
                "manifest_sha256": gate.file_sha256(mpath),
                "html_rel": html_path.relative_to(tdir).as_posix(),
                "html_sha256": gate.file_sha256(html_path),
                "summary": {
                    "failure_count": 0,
                    "check_codes": dict.fromkeys(gate.V3_REQUIRED_VERIFY_CHECK_CODES, "PASS"),
                },
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            orig_bytes = vpath.read_bytes()

            # 1) Direct cmd_verify preserves v3 receipt byte-for-byte even when node is absent or --html is wrong
            verify_args = argparse.Namespace(
                trip=str(tpath), html=str(html_path), allow_cache=True,
                strict=False, report=None,
            )
            with mock.patch.object(shutil, "which", return_value="fake-node"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc = travel_cli.cmd_verify(verify_args)
            self.assertEqual(rc, 5)
            self.assertEqual(vpath.read_bytes(), orig_bytes)

            wrong_html = out_dir / "other.html"
            wrong_html.write_text("<!doctype html><html><body>wrong target</body></html>", encoding="utf-8")
            wrong_args = argparse.Namespace(
                trip=str(tpath), html=str(wrong_html), allow_cache=True,
                strict=False, report=None,
            )
            with mock.patch.object(shutil, "which", return_value="fake-node"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_wrong = travel_cli.cmd_verify(wrong_args)
            self.assertEqual(rc_wrong, 5)
            self.assertEqual(vpath.read_bytes(), orig_bytes)

            # 2) cli_serve allows intact historical v3 handbook (mocking HTTPServer to avoid blocking)
            serve_args = argparse.Namespace(
                trip=str(tpath), html=None, host="127.0.0.1", port=0,
                allow_cache=True, once=False, download=False, no_qr=True,
            )

            import http.server

            class _DummyServer:
                def __init__(self, addr, handler):
                    self.server_address = ("127.0.0.1", 18080)

                def serve_forever(self, poll_interval=0.1):
                    raise KeyboardInterrupt()

                def server_close(self):
                    return None

            with mock.patch.object(http.server, "ThreadingHTTPServer", _DummyServer), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_serve = cli_serve.run_serve(serve_args)
            self.assertEqual(rc_serve, 0)

            # 3) Even when an optional external days[].basemap file is missing AND a stop has a
            #    legacy numeric name (101), intact v3 verify, serve, AND status all stay green!
            trip_data["days"][0]["basemap"] = "assets/basemaps/deleted-aux.json"
            trip_data["days"][0]["stops"][0]["name"] = 101
            tpath.write_text(json.dumps(trip_data, ensure_ascii=False, indent=2), encoding="utf-8")
            norm_aux = schema_model.normalize_trip(trip_data)
            mpath_aux = gate.record_build_manifest(tdir, norm_aux, variant="full", files={"handbook_html": html_path})
            mdata_aux = json.loads(mpath_aux.read_text(encoding="utf-8"))
            # Compute historical pre-coercion v3 digest (raw int 101, as HEAD v3 originally signed)
            v3_compat_trip = gate._v3_scalar_compat_trip(norm_aux)
            self.assertIsNotNone(v3_compat_trip)
            v3_dig_aux = gate.legacy_plan_digest_v3(v3_compat_trip)
            self.assertNotEqual(v3_dig_aux, gate.legacy_plan_digest_v3(norm_aux))
            mdata_aux["digest_version"] = gate.V3_DIGEST_VERSION
            mdata_aux["plan_digest"] = v3_dig_aux
            mpath_aux.write_text(json.dumps(mdata_aux, ensure_ascii=False, indent=2), encoding="utf-8")
            vpath.write_text(json.dumps({
                "schema": 1, "kind": "verify_receipt", "trip_id": "trp_r2test", "variant": "full",
                "ok": True, "manifest_matched": True, "source_matched": True, "plan_digest": v3_dig_aux,
                "manifest_rel": mpath_aux.relative_to(tdir).as_posix(), "manifest_sha256": gate.file_sha256(mpath_aux),
                "html_rel": html_path.relative_to(tdir).as_posix(), "html_sha256": gate.file_sha256(html_path),
                "summary": {"failure_count": 0, "check_codes": dict.fromkeys(gate.V3_REQUIRED_VERIFY_CHECK_CODES, "PASS")},
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            aux_bytes = vpath.read_bytes()
            with mock.patch.object(shutil, "which", return_value="fake-node"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(travel_cli.cmd_verify(verify_args), 5)
            self.assertEqual(vpath.read_bytes(), aux_bytes)
            with mock.patch.object(http.server, "ThreadingHTTPServer", _DummyServer), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cli_serve.run_serve(serve_args), 0)
            status_args = argparse.Namespace(trip=str(tpath), brief=True, allow_cache=True)
            st_buf = io.StringIO()
            with redirect_stdout(st_buf), redirect_stderr(io.StringIO()):
                self.assertEqual(travel_cli.cmd_status(status_args), 0)
            st_out = json.loads(st_buf.getvalue())
            self.assertEqual(st_out["next_action"], "ready")
            self.assertTrue(st_out["historical_verified"])

            # 4) Tampering 1 byte of the v3 HTML causes cli_serve to reject with exit code 5
            html_path.write_text("<!doctype html><html><body>tampered</body></html>", encoding="utf-8")
            with mock.patch.object(http.server, "ThreadingHTTPServer", _DummyServer), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_tampered = cli_serve.run_serve(serve_args)
            self.assertEqual(rc_tampered, 5)

    def test_collect_referenced_basemaps_and_atomic_prepare_commit(self):
        import cli_cache
        import prepare_basemaps

        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td:
            tdir = Path(td)
            bdir = tdir / "assets" / "basemaps"
            bdir.mkdir(parents=True, exist_ok=True)
            for fname in ("day-art.webp", "sky.png", "stop-art.webp", "shop.webp", "exit.png", "orphan.webp"):
                (bdir / fname).write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
            raw_trip = self._minimal_trip()
            raw_trip["overview_basemap"] = {
                "art": "assets/basemaps/day-art.webp",
                "bounds": [139.0, 35.0, 140.0, 36.0],
                "credit": "© OpenMapTiles · © OpenStreetMap contributors · OpenFreeMap",
            }
            (bdir / "map.meta").write_text(
                json.dumps({
                    "art": "assets/basemaps/meta-ok.webp",
                    "credit": "© OpenMapTiles",
                    "points": ["s1", "s2"],
                }),
                encoding="utf-8",
            )
            (bdir / "meta-ok.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
            raw_trip["days"][0]["basemap"] = "assets/basemaps/map.meta"
            raw_trip["days"][0]["art"] = "assets/basemaps/day-art.webp"
            raw_trip["days"][0]["skyline_art"] = "assets/basemaps/sky.png"
            raw_trip["days"][0]["stops"][0]["art"] = "assets/basemaps/stop-art.webp"
            raw_trip["days"][0]["atlas_pages"] = [{"title": "Tokyo Bay", "basemap_art": "data:image/webp;base64,AAAA"}]
            raw_trip["shopping"] = [{"category": "Snacks", "items": [{"name": "Pocky", "image": "assets/basemaps/shop.webp"}]}]
            raw_trip["exit_card"] = {"image": "assets/basemaps/exit.png"}
            (bdir / "map.pdf").write_text(json.dumps({"art": "assets/basemaps/used-pdf.webp"}), encoding="utf-8")
            (bdir / "used-pdf.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
            (bdir / "map.webp").write_text(json.dumps({"art": "assets/basemaps/used-webp.webp"}), encoding="utf-8")
            (bdir / "used-webp.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
            (tdir / "assets" / "skyline").write_text((" " * 300) + '<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
            raw_trip["days"].append({"day_id": "d2", "date": "2027-04-11", "city": "Tokyo", "basemap": "assets/basemaps/map.pdf", "art": "assets/skyline", "stops": []})
            raw_trip["days"].append({"day_id": "d3", "date": "2027-04-12", "city": "Tokyo", "basemap": "assets/basemaps/map.webp", "stops": []})
            tpath = tdir / "trip.json"
            tpath.write_text(json.dumps(raw_trip, ensure_ascii=False, indent=2), encoding="utf-8")

            refs = cli_cache.collect_referenced_basemaps(tdir)
            for keep in ("day-art.webp", "sky.png", "stop-art.webp", "shop.webp", "exit.png", "meta-ok.webp", "used-pdf.webp", "used-webp.webp", "map.webp"):
                self.assertIn(keep, refs)
            self.assertNotIn("orphan.webp", refs)

            # Real repo demo trip with overview_basemap.credit & atlas_basemaps must scan cleanly
            demo_dir = ROOT / "trips" / "demo-tokyo-yokohama-4d"
            if (demo_dir / "trip.json").is_file():
                demo_refs = cli_cache.collect_referenced_basemaps(demo_dir)
                self.assertIsInstance(demo_refs, set)

            # _commit_basemap_patches publishes staged bytes atomically inside lock and skips missing reused files
            norm = schema_model.normalize_trip(raw_trip)
            ov_fp = prepare_basemaps._overview_stable_footprint(raw_trip, norm)
            staged_rel = "assets/basemaps/staged-ov.webp"
            missing_rel = "assets/basemaps/deleted-ov.webp"
            applied_miss, skipped_miss, pub_miss = prepare_basemaps._commit_basemap_patches(
                tpath, [], {"footprint": ov_fp, "data": {"art": missing_rel, "bounds": [0, 0, 1, 1], "credit": "c"}},
            )
            self.assertEqual((applied_miss, pub_miss), (0, 0))
            self.assertEqual(len(skipped_miss), 1)
            self.assertEqual(
                json.loads(tpath.read_text(encoding="utf-8"))["overview_basemap"]["art"],
                "assets/basemaps/day-art.webp",
            )

            applied_ok, skipped_ok, pub_ok = prepare_basemaps._commit_basemap_patches(
                tpath, [], {"footprint": ov_fp, "data": {"art": staged_rel, "bounds": [0, 0, 1, 1], "credit": "c"}},
                pending_images={staged_rel: b"RIFF\x00\x00\x00\x00WEBP"},
            )
            self.assertEqual((applied_ok, len(skipped_ok), pub_ok), (1, 0, 1))
            self.assertTrue((tdir / staged_rel).is_file())

    def test_quotes_currency_filter_trims_whitespace_and_action_by_fallback_unified(self):
        import calendar_sync
        import extras_export
        import quotes

        f_ranked = quotes.rank_flight_offers(
            {
                "flights": [
                    {
                        "observation_id": "f-cheap", "currency": " usd ", "baggage_badge": "含手提登机箱",
                        "fees": {
                            "base_fare": {"amount": 10, "status": "known"},
                            "taxes_fees": {"amount": 0, "status": "included"},
                        },
                    },
                    {
                        "observation_id": "f-exp", "currency": "USD", "baggage_badge": "含手提登机箱",
                        "fees": {
                            "base_fare": {"amount": 200, "status": "known"},
                            "taxes_fees": {"amount": 0, "status": "included"},
                        },
                    },
                ]
            },
            currency=" USD ",
        )
        self.assertEqual(f_ranked["ranked"][0]["observation_id"], "f-cheap")

        h_ranked = quotes.rank_hotel_offers(
            {
                "hotels": [
                    {
                        "observation_id": "h-cheap", "currency": " usd ", "property_type_badge": "Hostel", "nights": 1,
                        "fees": {
                            "base_rate": {"amount": 15, "status": "known"},
                            "taxes_fees": {"amount": 0, "status": "included"},
                            "cleaning_fee": {"amount": 0, "status": "included"},
                        },
                    },
                    {
                        "observation_id": "h-exp", "currency": "USD", "property_type_badge": "Hostel", "nights": 1,
                        "fees": {
                            "base_rate": {"amount": 150, "status": "known"},
                            "taxes_fees": {"amount": 0, "status": "included"},
                            "cleaning_fee": {"amount": 0, "status": "included"},
                        },
                    },
                ]
            },
            currency=" usd ",
        )
        self.assertEqual(h_ranked["ranked"][0]["observation_id"], "h-cheap")

        # Whitespace-only action_by falls back identically to deadline in validator, calendar_sync, extras_export
        trip = self._minimal_trip()
        trip["bookings"] = [
            {"id": "bk-ws", "name": "Museum", "action_by": "   ", "deadline": "2027-04-01 09:00", "zone": "Asia/Tokyo", "status": "Pending"}
        ]
        norm = schema_model.normalize_trip(trip)
        rep = validator.validate_trip(norm)
        self.assertFalse([w for w in rep.warnings if w.code == "INVALID_BOOKING_DEADLINE"])
        milestones = calendar_sync.build_calendar_milestones(norm)
        self.assertTrue(any(m.get("entity_id") == "bk-ws" for m in milestones))
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td_ics:
            ics_path = Path(td_ics) / "trip.ics"
            extras_export.export_ics(norm, ics_path)
            self.assertIn("Museum", ics_path.read_text(encoding="utf-8"))

    def test_entity_token_unicode_compat_pure_python(self):
        import stop_policy

        # Entity token preserves backward compatibility for flt-１ while trip token uses ASCII rules
        self.assertEqual(stop_policy.safe_public_entity_token("trip-demo", "flt-\uff11", prefix="flt"), "flt-\uff11")
        self.assertTrue(stop_policy.safe_public_trip_token("trip-\uff11").startswith("trip-"))
        self.assertNotEqual(stop_policy.safe_public_trip_token("trip-\uff11"), "trip-\uff11")
        self.assertNotEqual(stop_policy.safe_public_trip_token("\ufeffUS:2027"), stop_policy.safe_public_trip_token("US:2027"))
        self.assertEqual(stop_policy.safe_public_trip_token("\x85US:2027"), stop_policy.safe_public_trip_token("US:2027"))

    @unittest.skipUnless(shutil.which("node"), "requires Node.js runtime")
    def test_trip_token_whitespace_parity_with_node(self):
        import stop_policy

        # Verify exact bit-for-bit parity with JS ledger.safePublicTripToken on BOM, NEL, ASCII control whitespace
        vectors = ["\ufeffUS:2027", "\x85US:2027", "\x1cUS:2027", "\x1fUS:2027", "\u3000US:2027", "trip-\uff11", ""]
        js_path = (SCRIPTS.parent / "assets" / "handbook_js" / "ledger.js").as_posix()
        script = (
            f"const L = require({json.dumps(js_path)});"
            f"const vecs = {json.dumps(vectors)};"
            "console.log(JSON.stringify(vecs.map(v => L.safePublicTripToken(v))));"
        )
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
        js_results = json.loads(proc.stdout)
        py_results = [stop_policy.safe_public_trip_token(v) for v in vectors]
        self.assertEqual(js_results, py_results)

    def test_npm_cmd_caret_quoting_and_status_quotes_spaced_paths(self):
        import os

        cmd_line = travel_cli._npm_command_line([r"C:\Program Files\nodejs\npm.cmd", "ci", "--prefix", r"C:\Users\Ab^Cd\Crib"])
        if os.name == "nt":
            self.assertIsInstance(cmd_line, str)
            self.assertTrue(cmd_line.startswith("cmd.exe /d /s /c "))
            self.assertIn(r'"C:\Users\Ab^Cd\Crib"', cmd_line)
            with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td_cmd:
                shim = Path(td_cmd) / "echo_arg.cmd"
                py_exe = sys.executable
                shim.write_text(
                    f'@echo off\r\n"{py_exe}" -c "import sys; print(sys.argv[2])" %*\r\n',
                    encoding="utf-8",
                )
                real_cmd = travel_cli._npm_command_line([str(shim), "--prefix", r"C:\Users\Ab^Cd\Crib"])
                res = subprocess.run(real_cmd, capture_output=True, text=True, check=True)
                self.assertEqual(res.stdout.strip(), r"C:\Users\Ab^Cd\Crib")

        # Literal quoting prevents PowerShell $VAR / backtick / curly-quote hazards and handles spaces
        self.assertEqual(travel_cli._quote_cli_arg("trips/Kyoto East/trip.json", shell="powershell"), "'trips/Kyoto East/trip.json'")
        self.assertEqual(travel_cli._quote_cli_arg("trips/Kyoto $R3CITY/trip.json", shell="powershell"), "'trips/Kyoto $R3CITY/trip.json'")
        self.assertEqual(travel_cli._quote_cli_arg("trips/Kyoto $R3CITY/trip.json", shell="posix"), "'trips/Kyoto $R3CITY/trip.json'")
        self.assertEqual(travel_cli._quote_cli_arg("trips/2027-tokyo/trip.json"), "trips/2027-tokyo/trip.json")
        curly_spaced = "trips/Musée d\u2019Orsay/trip.json"
        curly_bare = "trips/d\u2019Orsay/trip.json"
        q_curly = travel_cli._quote_cli_arg(curly_spaced, shell="powershell")
        q_curly_bare = travel_cli._quote_cli_arg(curly_bare, shell="powershell")
        self.assertEqual(q_curly, "'trips/Musée d\u2019\u2019Orsay/trip.json'")
        self.assertEqual(q_curly_bare, "'trips/d\u2019\u2019Orsay/trip.json'")
        if os.name == "nt" and shutil.which("powershell"):
            ps_res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output {q_curly}"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertEqual(ps_res.stdout.strip(), curly_spaced)

        # Draft full mode stages PDF/PNG in temp scratch before publishing under trip lock
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td_stage:
            tdir = Path(td_stage)
            tpath = tdir / "trip.json"
            tpath.write_text(json.dumps(self._minimal_trip(), ensure_ascii=False, indent=2), encoding="utf-8")
            seen_targets: list[Path] = []

            def spy_raster(jobs, scratch, *a, **kw):
                for markup, target, *_ in jobs:
                    seen_targets.append(Path(target))
                    self.assertTrue(str(Path(target)).startswith(str(scratch)), "rasterize must write to staging dir first")
                    Path(target).write_bytes(markup.encode("utf-8"))

            parser = travel_cli.build_parser()
            ns = parser.parse_args(["draft", str(tpath), "--no-basemaps", "--allow-cache"])
            with mock.patch.object(travel_cli, "rasterize", spy_raster), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(travel_cli.cmd_draft(ns), 0)
            self.assertEqual(len(seen_targets), 2)

        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT)) as td:
            tdir = Path(td)
            rev = tdir / ".review"
            rev.mkdir(parents=True, exist_ok=True)
            map_path = tdir / "初稿" / "互动地图.html"
            map_path.parent.mkdir(parents=True, exist_ok=True)
            map_path.write_text("<html></html>", encoding="utf-8")
            (rev / "legacy-html.json").write_text(
                json.dumps({
                    "draft_mode": "html-only",
                    "roles": {"interactive_map_html": {"path": "初稿/互动地图.html"}},
                }),
                encoding="utf-8",
            )
            self.assertTrue(gate.other_draft_uses_map(tdir, self._minimal_trip(), map_path, html_only=False))

    def test_home_pack_record_level_data_revision_and_zero_name(self):
        import home_pack

        self.assertEqual(home_pack._norm_entity_name(0), "0")
        self.assertEqual(home_pack._norm_entity_name(False), "")

        # v2 trip replaces positional d1-s01 Museum -> Airport
        v2_trip = schema_model.normalize_trip({
            "trip_id": "trp_revcheck",
            "title": "Rev Check",
            "revision": "V2",
            "data_revision": 2,
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Airport"}]}],
        })
        # Re-exported pack from v2 carries pack data_revision=2, but restored records carry record-level data_revision=1 & stop_name=Museum
        reexported_pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_revcheck",
            "data_revision": 2,
            "exported_at": "2027-04-12T10:00:00+09:00",
            "ledger": None,
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Museum", "data_revision": 1},
            ],
            "field_notes": [
                {"day_id": "d1", "stop_id": "d1-s01", "note": "Great exhibit", "stop_name": "Museum", "data_revision": 1},
            ],
        }
        parsed = home_pack.parse_home_pack(reexported_pack, v2_trip)
        self.assertEqual(parsed["matched_checkins"], [])
        self.assertEqual(len(parsed["unmatched_entities"]["checkins"]), 1)
        self.assertEqual(parsed["matched_field_notes"], [])
        self.assertEqual(len(parsed["unmatched_field_notes"]), 1)

        # Trip omitting data_revision defaults to rev 1 (matching handbook.py) when record carries data_revision=2
        revless_trip = schema_model.normalize_trip({
            "trip_id": "trp_revless",
            "title": "Revless",
            "revision": "V1",
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Airport"}]}],
        })
        revless_pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_revless",
            "data_revision": 1,
            "exported_at": "2027-04-12T10:00:00+09:00",
            "ledger": None,
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Museum", "data_revision": 2},
            ],
            "field_notes": [
                {"day_id": "d1", "stop_id": "d1-s01", "note": "Old note", "stop_name": "Museum", "data_revision": 2},
            ],
        }
        parsed_revless = home_pack.parse_home_pack(revless_pack, revless_trip)
        self.assertEqual(parsed_revless["matched_checkins"], [])
        self.assertEqual(parsed_revless["matched_field_notes"], [])

        # Renamed trip flight public token mapping works in both handbook.py and home_pack.py
        import handbook
        import stop_policy

        renamed_trip = schema_model.normalize_trip({
            "trip_id": "trp_abcdef02",
            "legacy_trip_ids": ["trp_abcdef01"],
            "title": "Renamed Flight Trip",
            "revision": "V1",
            "flights": [{
                "flight_id": "outbound", "flight_no": "NH101",
                "dep_iata": "SHA", "arr_iata": "HND", "dep_local": "2027-04-10 09:00",
            }],
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Haneda"}]}],
        })
        old_flt_tok = stop_policy.safe_public_entity_token("trp_abcdef01", "outbound", prefix="flt")
        new_flt_tok = stop_policy.safe_public_entity_token("trp_abcdef02", "outbound", prefix="flt")
        self.assertNotEqual(old_flt_tok, new_flt_tok)
        hb_html = handbook.render_handbook(
            renamed_trip,
            {"art": lambda _: "", "stop_art": lambda _: "", "trip_dir": Path("."), "palette": renamed_trip["_palette"]},
            png_map={}, map_png_map={}, xhs_rel_map={}, xhs_map_rel_map={},
        )
        self.assertIn(f'"{old_flt_tok}": "{new_flt_tok}"', hb_html)
        flt_pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_abcdef02",
            "data_revision": 1,
            "exported_at": "2027-04-12T10:00:00+09:00",
            "ledger": None,
            "flown_flight_ids": [old_flt_tok],
        }
        parsed_flt = home_pack.parse_home_pack(flt_pack, renamed_trip)
        self.assertEqual(parsed_flt["matched_flown_flight_ids"], ["outbound"])

    def test_round6_numeric_v3_upgrade_status_basemap_init_whitespace_local_zero_and_recap_snap(self):
        import argparse
        import copy
        import gate
        import handbook
        import home_pack
        import recap
        import stop_policy

        # 1) Historical v3 trip with numeric city/stop name + external basemap upgrades cleanly & cmd_status matches
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="pt_r6_v3_") as td:
            tdir = Path(td) / "trips" / "r6-v3-num"
            (tdir / "assets" / "basemaps").mkdir(parents=True)
            (tdir / "初稿").mkdir(parents=True)
            (tdir / "定稿").mkdir(parents=True)
            (tdir / ".review").mkdir(parents=True)
            (tdir / "assets" / "basemaps" / "d1.json").write_text(
                json.dumps({"width": 400, "height": 300, "bbox": [139.6, 35.6, 139.9, 35.8], "data_uri": "data:image/png;base64,iVBORw0KGgo="}),
                encoding="utf-8",
            )
            raw_v3 = {
                "schema_version": 2,
                "trip_id": "trp_r6v3num",
                "title": "Numeric V3 Upgrade",
                "destination": "Tokyo",
                "region": "Japan",
                "revision": "V1",
                "days": [{
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": 101,
                    "zone": "Asia/Tokyo",
                    "basemap": "assets/basemaps/d1.json",
                    "stops": [{"name": 0, "lat": 35.7, "lon": 139.7}],
                }],
            }
            trip_path = tdir / "trip.json"
            trip_path.write_text(json.dumps(raw_v3, ensure_ascii=False), encoding="utf-8")

            # Construct authentic HEAD v3 receipt, build manifest, and verify receipt signed on un-coerced numeric scalars
            expanded_raw = copy.deepcopy(raw_v3)
            expanded_raw["days"][0]["basemap_ref"] = "assets/basemaps/d1.json"
            expanded_raw["days"][0]["basemap"] = json.loads((tdir / "assets" / "basemaps" / "d1.json").read_text(encoding="utf-8"))
            norm_exp = schema_model.normalize_trip(expanded_raw)
            v3_compat = gate._v3_scalar_compat_trip(norm_exp)
            self.assertIsNotNone(v3_compat)
            v3_dig = gate.legacy_plan_digest_v3(v3_compat)
            v3_build = gate.legacy_build_input_digest_v2(v3_compat)
            self.assertNotEqual(v3_dig, gate.legacy_plan_digest_v3(norm_exp))
            self.assertNotEqual(v3_build, gate.legacy_build_input_digest_v2(norm_exp))
            draft_files = {
                "proposal_pdf": tdir / "初稿" / "方案.pdf",
                "overview_png": tdir / "初稿" / "总路线图.png",
                "interactive_map_html": tdir / "初稿" / "路线互动图.html",
            }
            role_entries = {}
            for role, p in draft_files.items():
                p.write_bytes(b"ok-" + role.encode("ascii"))
                role_entries[role] = {"path": p.relative_to(tdir).as_posix(), "sha256": gate.file_sha256(p)}
            v3_rec_path = gate.receipt_path(tdir, v3_dig)
            v3_rec_path.write_text(json.dumps({
                "schema": 2,
                "kind": "draft_receipt",
                "digest_version": gate.V3_DIGEST_VERSION,
                "plan_digest": v3_dig,
                "roles": role_entries,
                "options": [],
                "confirmation": {"confirmed_at": "2026-12-12T10:00:00+00:00", "decision": "ok"},
            }), encoding="utf-8")
            hb_path = tdir / "定稿" / "行程总规划.html"
            hb_path.write_text("<html><body>v3</body></html>", encoding="utf-8")
            hb_sha = gate.file_sha256(hb_path)
            m_path = gate.record_build_manifest(tdir, expanded_raw, variant="full", files={"handbook_html": hb_path})
            m_data = json.loads(m_path.read_text(encoding="utf-8"))
            m_data["digest_version"] = gate.V3_DIGEST_VERSION
            m_data["plan_digest"] = v3_dig
            m_data["build_input_digest"] = v3_build
            m_path.write_text(json.dumps(m_data, ensure_ascii=False, indent=2), encoding="utf-8")
            m_sha = gate.file_sha256(m_path)
            v_path = gate.verify_receipt_path(tdir, "full")
            v_path.write_text(json.dumps({
                "schema": 2,
                "kind": "verify_receipt",
                "trip_id": "trp_r6v3num",
                "variant": "full",
                "ok": True,
                "manifest_matched": True,
                "source_matched": True,
                "manifest_rel": f".review/{m_path.name}",
                "manifest_sha256": m_sha,
                "plan_digest": v3_dig,
                "html_rel": "定稿/行程总规划.html",
                "html_sha256": hb_sha,
                "summary": {
                    "failure_count": 0,
                    "check_codes": {code: "PASS" for code in gate.V3_REQUIRED_VERIFY_CHECK_CODES},
                },
            }), encoding="utf-8")

            # cmd_status sees upgradable_from_legacy=True with external basemap intact
            out = io.StringIO()
            with redirect_stdout(out):
                rc = travel_cli.cmd_status(argparse.Namespace(trip=str(trip_path), allow_cache=True, brief=True))
            self.assertEqual(rc, 0)
            st = json.loads(out.getvalue())
            self.assertEqual(st["next_action"], "ready")
            self.assertTrue(st["historical_verified"])
            self.assertTrue(st["draft"]["upgradable_from_legacy"])

            # verify_draft_receipt inherits v3 confirmation cleanly into v4 even with numeric city/stop name
            loaded_trip, _, _ = schema_model.load_trip_with_context(trip_path, allow_cache=True)
            ok_v4, msg_v4, _ = gate.verify_draft_receipt(tdir, loaded_trip, allow_v2_upgrade=True)
            self.assertTrue(ok_v4, msg_v4)

            # Removing optional external basemap still leaves historical v3 status healthy (no crash)
            (tdir / "assets" / "basemaps" / "d1.json").unlink()
            out2 = io.StringIO()
            with redirect_stdout(out2):
                rc2 = travel_cli.cmd_status(argparse.Namespace(trip=str(trip_path), allow_cache=True, brief=True))
            self.assertEqual(rc2, 0)

        # 2) cmd_init trims surrounding whitespace before invalid-char validation (still rejects embedded control chars)
        parser = travel_cli.build_parser()
        ns_ok = parser.parse_args(["init", "\tKyoto\n", "--dry-run"])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(travel_cli.cmd_init(ns_ok), 0)
        ns_bad = parser.parse_args(["init", "Ky\toto", "--dry-run"])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(travel_cli.cmd_init(ns_bad), 2)

        # 3) handbook_day preserves data-stop-local="0" and excludes boolean True
        num_local_trip = schema_model.normalize_trip({
            "trip_id": "trp_numloc",
            "title": "Zero Local",
            "revision": "V1",
            "days": [{
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "stops": [
                    {"name": "Gate Zero", "local": 0},
                    {"name": "Bool Local", "local": True},
                ],
            }],
        })
        hb_loc = handbook.render_handbook(
            num_local_trip,
            {"art": lambda _: "", "stop_art": lambda _: "", "trip_dir": Path("."), "palette": num_local_trip["_palette"]},
            png_map={}, map_png_map={}, xhs_rel_map={}, xhs_map_rel_map={},
        )
        self.assertIn('data-stop-local="0"', hb_loc)
        self.assertNotIn('data-stop-local="True"', hb_loc)

        # 4) Revisionless trip vs pack-level data_revision=2 (row omits data_revision) rejects mismatched derived stop
        revless_trip = schema_model.normalize_trip({
            "trip_id": "trp_revless2",
            "title": "Revless Pack",
            "revision": "V1",
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Airport"}]}],
        })
        pack_rev2_no_row = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_revless2",
            "data_revision": 2,
            "exported_at": "2027-04-12T10:00:00+09:00",
            "ledger": None,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Museum"}],
            "field_notes": [{"day_id": "d1", "stop_id": "d1-s01", "note": "Note", "stop_name": "Museum"}],
        }
        parsed_r2 = home_pack.parse_home_pack(pack_rev2_no_row, revless_trip)
        self.assertEqual(parsed_r2["matched_checkins"], [])
        self.assertEqual(parsed_r2["matched_field_notes"], [])

        # 5) recap._plan_library_archive canonicalizes legacy public flight token keys in flown_flight_snapshots
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="pt_r6_recap_") as td:
            lib_root = Path(td) / "library"
            lib_root.mkdir(parents=True)
            renamed_trip = schema_model.normalize_trip({
                "trip_id": "trp_abcdef02",
                "legacy_trip_ids": ["trp_abcdef01"],
                "title": "Renamed Recap Flight",
                "revision": "V1",
                "flights": [{
                    "flight_id": "outbound", "flight_no": "NH202",
                    "dep_iata": "HND", "arr_iata": "KIX", "dep_local": "2027-04-10 09:00",
                }],
                "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Osaka", "stops": [{"name": "KIX"}]}],
            })
            old_tok = stop_policy.safe_public_entity_token("trp_abcdef01", "outbound", prefix="flt")
            plan = recap._plan_library_archive(
                renamed_trip,
                root=lib_root,
                flown_flight_ids=[old_tok],
                flown_flight_snapshots={
                    old_tok: {"origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10", "flight_no": "AA1"}
                },
                write_recap_md=False,
                allow_cache=True,
            )
            flights_payload = next(p for path, p in plan["json_writes"] if path.name == "flights_archive.json")
            self.assertEqual(flights_payload["flown_flights"], 0)
            self.assertFalse(flights_payload["flights"][0]["flown"])

    def test_round7_non_aborting_conflicts_v2_preserve_status_precedence_and_recap_parity(self):
        import argparse
        import copy
        import gate
        import home_pack
        import recap
        import stop_policy

        # 1) Cross-alias conflicting flight snapshots in home_pack do NOT abort unrelated checkins & never leak raw flight_id
        renamed_trip = schema_model.normalize_trip({
            "trip_id": "trp_abcdef02",
            "legacy_trip_ids": ["trp_abcdef01"],
            "title": "Alias Conflict Non-Abort",
            "revision": "V1",
            "flights": [{
                "flight_id": "PNR_SECRET_FLT01", "flight_no": "NH202",
                "dep_iata": "HND", "arr_iata": "KIX", "dep_local": "2027-04-10 09:00",
            }],
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Osaka", "stops": [{"stop_id": "d1-s01", "name": "Airport"}]}],
        })
        old_tok = stop_policy.safe_public_entity_token("trp_abcdef01", "PNR_SECRET_FLT01", prefix="flt")
        new_tok = stop_policy.safe_public_entity_token("trp_abcdef02", "PNR_SECRET_FLT01", prefix="flt")
        conflict_pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_abcdef02",
            "data_revision": 1,
            "exported_at": "2027-04-12T10:00:00+09:00",
            "ledger": None,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Airport"}],
            "flown_flights": [
                {"flight_id": old_tok, "origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10", "flight_no": "AA1"},
                {"flight_id": new_tok, "origin": "HND", "destination": "KIX", "dep_date": "2027-04-10", "flight_no": "NH202"},
            ],
            "flown_flight_ids": [old_tok, new_tok],
        }
        parsed_c = home_pack.parse_home_pack(conflict_pack, renamed_trip)
        self.assertEqual(len(parsed_c["matched_checkins"]), 1)
        self.assertEqual(parsed_c["matched_flown_flight_ids"], [])
        self.assertNotIn("PNR_SECRET_FLT01", json.dumps(parsed_c["unmatched_entities"], ensure_ascii=False))

        # 2) recap.parse_checkins enforces revision + positional name match on trip-pack/v1 ONLY,
        #    while preserving standalone trip-checkins/v1 and schema-less arrays (HEAD compatibility)
        revless_trip = schema_model.normalize_trip({
            "trip_id": "trp_recaprev",
            "title": "Revless Recap",
            "revision": "V1",
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Airport"}]}],
        })
        chk_res = recap.parse_checkins({
            "schema": "trip-pack/v1",
            "trip_id": "trp_recaprev",
            "data_revision": 2,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "stop_name": "Museum"}],
        }, revless_trip)
        self.assertEqual(chk_res["evidence"], {})
        self.assertEqual(len(chk_res["rejected"]), 1)

        rev2_trip = schema_model.normalize_trip({
            "trip_id": "trp_recaprev2",
            "data_revision": 2,
            "title": "Standalone Checkins Compat",
            "revision": "V1",
            "days": [{"day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "stops": [{"name": "Airport"}]}],
        })
        standalone_v1 = recap.parse_checkins({
            "schema": "trip-checkins/v1",
            "trip_id": "trp_recaprev2",
            "data_revision": 1,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited"}],
        }, rev2_trip)
        self.assertIn(("d1", "d1-s01"), standalone_v1["evidence"])
        schemaless_v1 = recap.parse_checkins({
            "trip_id": "trp_recaprev2",
            "data_revision": 1,
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited"}],
        }, rev2_trip)
        self.assertIn(("d1", "d1-s01"), schemaless_v1["evidence"])

        # 3) recap._plan_library_archive does NOT raise on unused conflicting snapshots, and archive_and_apply_preferences forwards flown_flight_snapshots
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="pt_r7_recap_") as td:
            lib_root = Path(td) / "library"
            lib_root.mkdir(parents=True)
            plan_unused = recap._plan_library_archive(
                renamed_trip,
                root=lib_root,
                flown_flight_ids=[],
                flown_flight_snapshots={
                    old_tok: {"origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10", "flight_no": "AA1"},
                    new_tok: {"origin": "HND", "destination": "KIX", "dep_date": "2027-04-10", "flight_no": "NH202"},
                },
                write_recap_md=False,
                allow_cache=True,
            )
            self.assertEqual(plan_unused["flights_archive"]["flown_flights"], 0)

            prefs_path = Path(td) / "preferences.md"
            prefs_path.write_text("# Preferences\n", encoding="utf-8")
            prefs_sha = gate.file_sha256(prefs_path)
            with mock.patch.object(recap, "_resolve_prefs_path", return_value=prefs_path):
                combo = recap.archive_and_apply_preferences(
                    renamed_trip,
                    selected_ids=[],
                    expected_prefs_sha256=prefs_sha,
                    library_root=lib_root,
                    flown_flight_ids=[old_tok],
                    flown_flight_snapshots={
                        old_tok: {"origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10", "flight_no": "AA1"},
                    },
                    write_recap_md=False,
                    dry_run=True,
                    allow_cache=True,
                )
            self.assertEqual(combo["archive"]["flights_archive"]["flown_flights"], 0)

        # 4) Direct cmd_verify preserves intact historical v2 verify receipt & cmd_status respects invalid v3/v4 receipt precedence
        with tempfile.TemporaryDirectory(dir=str(CACHE_ROOT), prefix="pt_r7_v2_") as td:
            tdir = Path(td) / "trips" / "r7-v2"
            (tdir / "初稿").mkdir(parents=True)
            (tdir / "定稿").mkdir(parents=True)
            (tdir / ".review").mkdir(parents=True)
            raw_v2 = {
                "schema_version": 2,
                "trip_id": "trp_r7v2",
                "title": "V2 Numeric",
                "destination": "Tokyo",
                "region": "Japan",
                "revision": "V1",
                "days": [{"day_id": "d1", "date": "2027-04-10", "city": 101, "zone": "Asia/Tokyo", "stops": [{"name": 0, "lat": 35.7, "lon": 139.7}]}],
            }
            tp = tdir / "trip.json"
            tp.write_text(json.dumps(raw_v2, ensure_ascii=False), encoding="utf-8")
            norm_v2 = schema_model.normalize_trip(copy.deepcopy(raw_v2))
            v2_compat = gate._v3_scalar_compat_trip(norm_v2)
            v2_dig = gate.legacy_plan_digest_v2(v2_compat)
            v2_build = gate.legacy_build_input_digest_v2(v2_compat)
            role_entries = {}
            for role, fn in [("proposal_pdf", "方案.pdf"), ("overview_png", "总路线图.png"), ("interactive_map_html", "路线互动图.html")]:
                p = tdir / "初稿" / fn
                p.write_bytes(b"ok-" + role.encode("ascii"))
                role_entries[role] = {"path": p.relative_to(tdir).as_posix(), "sha256": gate.file_sha256(p)}
            gate.receipt_path(tdir, v2_dig).write_text(json.dumps({
                "schema": 1, "kind": "draft_receipt", "digest_version": gate.LEGACY_DIGEST_VERSION,
                "plan_digest": v2_dig, "roles": role_entries, "options": [],
                "confirmation": {"confirmed_at": "2026-12-01T10:00:00+00:00", "decision": "ok"},
            }), encoding="utf-8")
            hb = tdir / "定稿" / "行程总规划.html"
            hb.write_text("<html><body>v2</body></html>", encoding="utf-8")
            mp = gate.record_build_manifest(tdir, norm_v2, variant="full", files={"handbook_html": hb})
            md = json.loads(mp.read_text(encoding="utf-8"))
            md["digest_version"] = gate.LEGACY_DIGEST_VERSION
            md["plan_digest"] = v2_dig
            md["build_input_digest"] = v2_build
            mp.write_text(json.dumps(md, ensure_ascii=False, indent=2), encoding="utf-8")
            vp = gate.verify_receipt_path(tdir, "full")
            vp.write_text(json.dumps({
                "schema": 1, "kind": "verify_receipt", "trip_id": "trp_r7v2", "variant": "full",
                "ok": True, "manifest_matched": True, "source_matched": True,
                "manifest_rel": f".review/{mp.name}", "manifest_sha256": gate.file_sha256(mp),
                "plan_digest": v2_dig, "html_rel": "定稿/行程总规划.html", "html_sha256": gate.file_sha256(hb),
                "summary": {"failure_count": 0, "check_codes": dict.fromkeys(gate.V3_REQUIRED_VERIFY_CHECK_CODES, "PASS")},
            }), encoding="utf-8")
            orig_v2_bytes = vp.read_bytes()

            with mock.patch.object(shutil, "which", return_value="fake-node"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc_v = travel_cli.cmd_verify(argparse.Namespace(trip=str(tp), html=str(hb), allow_cache=True, strict=False, report=None))
            self.assertEqual(rc_v, 5)
            self.assertEqual(vp.read_bytes(), orig_v2_bytes)

            # Still eligible for upgrade after direct verify
            ok_elig, _, elig_ver = gate.check_legacy_upgrade_eligibility(tdir, norm_v2)
            self.assertTrue(ok_elig)
            self.assertEqual(elig_ver, gate.LEGACY_DIGEST_VERSION)

            # Adding an invalid matching v3 receipt blocks falling through to v2 (matching verify_draft_receipt precedence)
            v3_dig = gate.legacy_plan_digest_v3(norm_v2)
            gate.receipt_path(tdir, v3_dig).write_text(json.dumps({
                "schema": 2, "kind": "draft_receipt", "digest_version": gate.V3_DIGEST_VERSION,
                "plan_digest": v3_dig, "roles": {}, "options": [], "confirmation": None,
            }), encoding="utf-8")
            ok_elig2, _, _ = gate.check_legacy_upgrade_eligibility(tdir, norm_v2)
            self.assertFalse(ok_elig2)


if __name__ == "__main__":
    unittest.main()
