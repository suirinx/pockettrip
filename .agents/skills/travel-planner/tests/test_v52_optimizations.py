"""Comprehensive regression suite for PocketTrip v5.1+ optimization wave (Batches 1-3)."""
from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from urllib.request import urlopen

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _sample_en_trip() -> dict:
    return {
        "schema_version": 3,
        "trip_id": "trp_opt_test01",
        "data_revision": 1,
        "lang": "en",
        "output_layout": "portable",
        "title": "Kyoto Test Walk",
        "subtitle": "Optimization test fixture",
        "revision": "v1",
        "destination": "Kyoto",
        "region": "Japan",
        "theme": "kyoto-moss",
        "budget": {"currency": "USD", "range": "100-150", "items": [{"category": "Transit", "estimate": "$15"}]},
        "tax_fx_rules": {
            "base_currency": "USD",
            "local_currency": "JPY",
            "fx_rate": "0.0067",
            "tax_free_threshold_minor": 5500,
            "tax_rate_pct": "10",
        },
        "days": [
            {
                "day_id": "d1",
                "date": "2027-05-01",
                "city": "Kyoto",
                "zone": "Asia/Tokyo",
                "title": "Shrines & Walk",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "Fushimi Inari",
                        "local": "伏見稲荷大社",
                        "start": "08:00",
                        "end": "09:30",
                        "lat": 34.9671,
                        "lon": 135.7727,
                        "status": "Core",
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "Kiyomizu-dera",
                        "local": "清水寺",
                        "start": "10:15",
                        "end": "12:00",
                        "lat": 34.9949,
                        "lon": 135.7850,
                        "status": "Optional",
                        "optional": True,
                    },
                ],
                "meals": [
                    {
                        "meal_id": "d1-m01",
                        "meal": "Lunch",
                        "time": "12:15-13:15",
                        "area": "Gion",
                        "picks": [
                            {"cand_id": "c1", "name": "Gion Soba", "local": "祇園そば", "price": "¥1200"},
                            {"cand_id": "c2", "name": "Kamo Udon", "local": "鴨うどん", "price": "¥1100"},
                        ],
                    }
                ],
            },
            {
                "day_id": "d2",
                "date": "2027-05-02",
                "city": "Kyoto",
                "zone": "Asia/Tokyo",
                "title": "Arashiyama",
                "stops": [
                    {
                        "stop_id": "d2-s01",
                        "name": "Bamboo Grove",
                        "local": "竹林の小径",
                        "start": "08:30",
                        "end": "10:00",
                        "lat": 35.0168,
                        "lon": 135.6713,
                        "status": "Core",
                    }
                ],
            },
        ],
        "sources": [{"title": "Official Kyoto Guide", "url": "https://kyoto.travel/en/", "checked": "2027-04-01"}],
    }


class OptimizationWaveTests(unittest.TestCase):
    def setUp(self) -> None:
        from boundary import CACHE_ROOT

        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test-opt-", dir=CACHE_ROOT))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_qr_ascii_versions_and_bounds(self) -> None:
        from qr_ascii import encode_qr_matrix, render_terminal_qr

        for sample in ("http://10.0.0.1/", "http://192.168.100.42:54321/", "http://[fd00::1]:8080/handbook.html"):
            mat = encode_qr_matrix(sample)
            sz = len(mat)
            self.assertTrue(all(len(row) == sz for row in mat))
            # Verify 7x7 finder corners
            self.assertEqual(mat[0][:7], [1, 1, 1, 1, 1, 1, 1])
            self.assertEqual(mat[6][:7], [1, 1, 1, 1, 1, 1, 1])
            # ISO/IEC 18004 Figure 25: Copy 1 format bits MUST match Copy 2 format bits 1:1 (incl. bits 7 & 8!)
            copy1 = (
                [mat[i][8] for i in range(6)]
                + [mat[7][8], mat[8][8], mat[8][7]]
                + [mat[8][5 - k] for k in range(6)]
            )
            copy2 = (
                [mat[8][sz - 1 - i] for i in range(6)]
                + [mat[8][sz - 7], mat[8][sz - 8], mat[sz - 7][8]]
                + [mat[sz - 6 + k][8] for k in range(6)]
            )
            self.assertEqual(copy1, copy2, f"QR Copy 1 vs Copy 2 format bits diverged for {sample!r}")

        art = render_terminal_qr("http://192.168.1.5:8080/")
        # V2 (25) + 2*quiet(4) = 33 rows -> 17 half-block lines
        self.assertGreaterEqual(len(art.splitlines()), 16)
        art_ansi = render_terminal_qr("http://192.168.1.5:8080/", ansi=True)
        self.assertIn("\x1b[30;47m", art_ansi)
        with self.assertRaises(ValueError):
            encode_qr_matrix("x" * 200)

    def test_validator_enums_typos_and_strict_schema(self) -> None:
        from validator import validate_trip

        bad = _sample_en_trip()
        bad["lang"] = "english"
        bad["output_layout"] = "ascii"
        bad["nav_provider"] = "google_maps"
        bad["theme"] = "neon-pink"
        bad["art_tier"] = "ultra"
        bad["navProvider"] = "apple"  # typo key
        bad["days"][0]["stops"][0]["nav_provider"] = "baidu"

        rep = validate_trip(bad)
        warn_codes = {w.code for w in rep.warnings}
        self.assertTrue(rep.ok, rep.errors)
        for expected in ("INVALID_LANG", "INVALID_OUTPUT_LAYOUT", "INVALID_NAV_PROVIDER", "INVALID_THEME", "INVALID_ART_TIER"):
            self.assertIn(expected, warn_codes)
        self.assertIn("UNKNOWN_TOP_LEVEL_KEY", warn_codes)
        strict = validate_trip(bad, strict_schema=True)
        self.assertEqual(
            {e.location for e in strict.errors if e.code == "SCHEMA_VIOLATION"},
            {"lang", "output_layout", "nav_provider", "days.0.stops.0.nav_provider", "art_tier"},
        )

        good = _sample_en_trip()
        rep_good = validate_trip(good, strict_schema=True)
        self.assertTrue(rep_good.ok, rep_good.errors)

    def test_geo_nav_and_markdown_en_localization(self) -> None:
        from geo_nav import directions_url, place_nav_links
        from markdown_export import render_itinerary_markdown

        nav_en = place_nav_links(name="Shibuya", city="Tokyo", region="Japan", lat=35.659, lon=139.700, lang="en")
        self.assertEqual(nav_en["primary_label"], "Google Maps")
        self.assertEqual(nav_en["secondary_label"], "Apple Maps")
        dir_en = directions_url(origin_text="A", dest_text="B", city="Tokyo", region="Japan", lang="en")
        self.assertEqual(dir_en["label"], "Google Maps")

        md = render_itinerary_markdown(_sample_en_trip())
        self.assertIn("## 1. Trip Overview", md)
        self.assertIn("## 3. Daily Itinerary", md)
        self.assertIn("[Optional] Kiyomizu-dera", md)
        self.assertNotIn("## 1. 行程概览", md)

    def test_handbook_css_extraction_print_forced_colors_and_day_overlays(self) -> None:
        from handbook import render_handbook
        from handbook_media import _minify_inline_css, _trim_inline_js
        from handbook_styles import render_handbook_css

        css = render_handbook_css("#137554", "#D42E4C", "")
        self.assertIn(".page.active { display: block !important; }", css)
        self.assertIn("body.print-all .page", css)
        self.assertIn("@media (forced-colors: active)", css)
        self.assertIn(".day-pager", css)

        min_css = _minify_inline_css("/* note */\n.a { color: red; background: url('data:image/png;base64,a/*b*/c'); }\n")
        self.assertNotIn("/* note */", min_css)
        self.assertIn("a/*b*/c", min_css)

        trimmed = _trim_inline_js("  // comment\n  const u = 'https://example.com';\n  const tpl = `line1\n  // keep inside tpl\nline2`;\n")
        self.assertNotIn("\n// comment", trimmed)
        self.assertIn("https://example.com", trimmed)
        self.assertIn("// keep inside tpl", trimmed)

        trip = _sample_en_trip()
        trip["days"][0]["basemap"] = {"art": "assets/basemaps/d1.webp", "bounds": [135.7, 34.95, 135.8, 35.02]}
        ctx = {
            "palette": {"primary": "#137554", "accent": "#D42E4C"},
            "art": lambda obj: "data:image/webp;base64,UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=" if obj.get("art") else "",
        }
        html = render_handbook(trip, ctx, embed_posters="svg-only")
        self.assertIn('"day_overlays": {"1":', html)
        self.assertIn("Send to Ledger", html)
        self.assertIn("Print Full Trip", html)
        self.assertIn("Next Day", html)
        self.assertIn("Field Note", html)
        # Ensure zero Chinese UI leaks in EN search index
        self.assertNotIn("目的地行前速查", html)

    def test_orphan_basemap_pruner_dry_run_and_apply(self) -> None:
        from cli_cache import prune_orphan_basemaps

        tdir = self.tmp_dir / "bm-trip"
        bm_dir = tdir / "assets" / "basemaps"
        bm_dir.mkdir(parents=True)
        (bm_dir / "kept.webp").write_bytes(b"RIFF0000WEBP")
        (bm_dir / "orphan1.webp").write_bytes(b"RIFF1111WEBP")
        (bm_dir / "orphan2.webp").write_bytes(b"RIFF2222WEBP")
        trip = _sample_en_trip()
        trip["overview_basemap"] = {"art": "assets/basemaps/kept.webp", "bounds": [135.7, 34.95, 135.8, 35.02]}
        (tdir / "trip.json").write_text(json.dumps(trip), encoding="utf-8")

        preview = prune_orphan_basemaps(tdir, dry_run=True, allow_cache=True)
        self.assertEqual(preview["referenced_count"], 1)
        self.assertEqual(preview["orphan_count"], 2)
        self.assertEqual(preview["deleted_count"], 0)
        self.assertTrue((bm_dir / "orphan1.webp").exists())

        applied = prune_orphan_basemaps(tdir, dry_run=False, allow_cache=True)
        self.assertEqual(applied["deleted_count"], 2)
        self.assertTrue((bm_dir / "kept.webp").exists())
        self.assertFalse((bm_dir / "orphan1.webp").exists())
        self.assertFalse((bm_dir / "orphan2.webp").exists())

    def test_zero_node_draft_html_only_to_final_html_only_and_serve_download_qr(self) -> None:
        import threading
        import travel_cli

        tdir = self.tmp_dir / "zero-node"
        tdir.mkdir(parents=True)
        tp = tdir / "trip.json"
        tp.write_text(json.dumps(_sample_en_trip(), ensure_ascii=False, indent=2), encoding="utf-8")

        # 1. Pure-Python draft --html-only
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = travel_cli.cmd_draft(argparse.Namespace(
                trip=tp, out=None, layout="portable", html_only=True,
                no_markdown=False, no_basemaps=True, allow_cache=True,
            ))
        self.assertEqual(rc, 0)
        d_out = json.loads(buf.getvalue())
        self.assertEqual(d_out["draft_mode"], "html-only")
        self.assertTrue(Path(d_out["files"]["proposal_html"]).is_file())
        self.assertTrue(Path(d_out["files"]["interactive_map_html"]).is_file())

        # 2. Status recommends --html-only final
        buf_st = io.StringIO()
        with redirect_stdout(buf_st):
            rc_st = travel_cli.cmd_status(argparse.Namespace(trip=tp, brief=True, allow_cache=True))
        self.assertEqual(rc_st, 0)
        st_out = json.loads(buf_st.getvalue())
        self.assertTrue(st_out["draft"]["valid"])
        self.assertIn("--html-only", st_out["next_command"])

        # 3. Upgrading to full final still requires explicit confirmation (success covered in test_v101).
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_reject = travel_cli.cmd_final(argparse.Namespace(
                trip=tp, confirmed=False, decision="try full", option="",
                art_tier=None, layout="portable", html_only=False, embed_posters="both",
                out=None, no_cache=False, with_bookings_pdf=False, with_exec_cards=False,
                with_kml=False, prune_cache=False, no_markdown=True, allow_cache=True,
            ))
        self.assertEqual(rc_reject, 3)

        # 4. Pure-Python final --confirmed --html-only succeeds
        buf_fn = io.StringIO()
        with redirect_stdout(buf_fn):
            rc_fn = travel_cli.cmd_final(argparse.Namespace(
                trip=tp, confirmed=True, decision="zero-node ok", option="",
                art_tier=None, layout="portable", html_only=True, embed_posters="both",
                out=None, no_cache=False, with_bookings_pdf=False, with_exec_cards=False,
                with_kml=False, prune_cache=False, no_markdown=True, allow_cache=True,
            ))
        self.assertEqual(rc_fn, 0)
        fn_out = json.loads(buf_fn.getvalue())
        self.assertTrue(Path(fn_out["files"]["handbook_html"]).is_file())

        # 5. serve --download --qr --once returns Content-Disposition attachment & prints QR to stderr
        srv_out = io.StringIO()
        srv_err = io.StringIO()
        url_holder: list[str] = []

        def _run_srv():
            with redirect_stdout(srv_out), redirect_stderr(srv_err):
                travel_cli.cmd_serve(argparse.Namespace(
                    trip=tp, html=None, host="127.0.0.1", port=0, timeout=5.0,
                    once=True, download=True, qr=True, no_qr=False, allow_cache=True,
                ))

        th = threading.Thread(target=_run_srv, daemon=True)
        th.start()
        import time
        deadline = time.time() + 4.0
        while time.time() < deadline:
            txt = srv_out.getvalue().strip()
            if txt.endswith("}"):
                info = json.loads(txt)
                url_holder.append(info["url"])
                self.assertTrue(info["download_mode"])
                self.assertTrue(info["qr_printed"])
                break
            time.sleep(0.05)
        self.assertTrue(url_holder, "serve did not print startup JSON")
        with urlopen(url_holder[0], timeout=3) as resp:
            cd = resp.headers.get("Content-Disposition") or ""
            self.assertIn("attachment", cd)
            self.assertIn("handbook.html", cd)
            _ = resp.read()
        th.join(timeout=3.0)
        self.assertIn("Scan QR to open", srv_err.getvalue())

    def test_home_pack_parses_and_sanitizes_field_notes(self) -> None:
        from home_pack import parse_home_pack

        trip = _sample_en_trip()
        pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_opt_test01",
            "data_revision": 1,
            "exported_at": "2027-05-03T10:00:00+09:00",
            "ledger": {"schema": "solo-ledger-draft/v1", "trip_id": "trp_opt_test01", "base_currency": "USD", "events": []},
            "checkins": [{"day_id": "d1", "stop_id": "d1-s01", "state": "visited"}],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
            "field_notes": [
                {"day_id": "d1", "stop_id": "d1-s01", "note": "Arrive before 07:30 for empty torii gates; PNR: ABC123"},
                {"day_id": "d9", "stop_id": "nonexistent", "note": "Should be ignored"},
            ],
        }
        parsed = parse_home_pack(pack, trip)
        notes = parsed["matched_field_notes"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["stop_id"], "d1-s01")
        self.assertIn("Arrive before 07:30", notes[0]["note"])
        self.assertNotIn("ABC123", notes[0]["note"])

    def test_setup_renderer_dry_run(self) -> None:
        import travel_cli

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = travel_cli.cmd_setup_renderer(argparse.Namespace(dry_run=True, apply=False))
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["stage"], "setup-renderer")
        self.assertEqual(out["mode"], "dry-run")
        self.assertIn("playwright-core", out["command"])

    def test_round1_review_regressions(self) -> None:
        from cli_cache import prune_orphan_basemaps
        from geo_nav import stop_to_next_nav
        from handbook import render_handbook
        from handbook_media import _minify_inline_css, _trim_inline_js
        from handbook_shopping import collect_shopping_catalog
        from home_pack import parse_home_pack
        from markdown_export import render_itinerary_markdown

        # 1) Orphan basemap pruner MUST fail closed on corrupt/missing trip.json (never wipe basemaps!)
        bad_dir = self.tmp_dir / "corrupt-bm"
        (bad_dir / "assets" / "basemaps").mkdir(parents=True)
        kept_bm = bad_dir / "assets" / "basemaps" / "active.webp"
        kept_bm.write_bytes(b"RIFF0000WEBP")
        (bad_dir / "trip.json").write_text("{bad json", encoding="utf-8")
        with self.assertRaises(ValueError):
            prune_orphan_basemaps(bad_dir, dry_run=False, allow_cache=True)
        self.assertTrue(kept_bm.exists())

        # 2) CSS/JS minifier lexer edge cases (1px/*c*/solid, unquoted url(), regex + multiline tpl, nested tpl)
        self.assertIn("1px solid", _minify_inline_css(".x { border: 1px/*c*/solid red; }"))
        self.assertIn("url(data:image/png;base64,a/*b*/c)", _minify_inline_css(".x{bg:url(data:image/png;base64,a/*b*/c)}"))
        js_edge = (
            "const r = /'/;\n"
            "const s = `hello\n"
            "  // must keep inside tpl\n"
            "world`;\n"
            "const nested = `outer ${`inner\n"
            "  // keep nested\n"
            "`}`;\n"
        )
        trimmed = _trim_inline_js(js_edge)
        self.assertIn("// must keep inside tpl", trimmed)
        self.assertIn("// keep nested", trimmed)

        # 3) day_overlays picks atlas_pages[].basemap_art even when atlas_basemaps is empty, and rejects NaN/inverted bounds
        trip = _sample_en_trip()
        trip["days"][0]["atlas_basemaps"] = {}
        trip["days"][0]["atlas_pages"] = [
            {
                "points": [{"name": "Fushimi Inari", "lat": 34.9671, "lon": 135.7727}],
                "basemap_art": {"art": "assets/basemaps/p1.webp", "bounds": [135.7, 34.95, 135.8, 35.02]},
            }
        ]
        trip["days"][1]["basemap"] = {"art": "assets/basemaps/bad.webp", "bounds": [135.9, 35.0, 135.7, 35.1]}  # w > e invalid
        ctx = {
            "palette": {"primary": "#137554", "accent": "#D42E4C"},
            "art": lambda obj: "data:image/webp;base64,UklGRh4AAABXRUJQVlA4TBEAAAAvAAAAAAfQ//73v/+BiOh/AAA=" if obj.get("art") else "",
        }
        html = render_handbook(trip, ctx, embed_posters="svg-only")
        self.assertIn('"day_overlays": {"1":', html)
        self.assertNotIn('"2":', html.split('"day_overlays":')[1].split("}")[0])

        # 4) Shopping EN filters recognize Must-Buy and Airport Duty-Free
        trip_shop = _sample_en_trip()
        trip_shop["shopping"] = [
            {
                "area": "Haneda Airport Terminal 3",
                "items": [
                    {"name": "Matcha KitKat", "tag": "Must-Buy", "store": "Duty-Free Shop"},
                ],
            }
        ]
        from handbook_media import _MediaStore

        shop = collect_shopping_catalog(trip_shop, ["#137554"], lambda _: "", _MediaStore())
        self.assertTrue(shop["shopping_catalog"][0]["items"][0]["is_must"])
        self.assertTrue(shop["shopping_catalog"][0]["items"][0]["is_airport"])

        # 5) EN Markdown uses English dates, preserves round-trip city flow, and numbers Sources as ## 8.
        trip_rt = _sample_en_trip()
        trip_rt["days"].append({
            "day_id": "d3",
            "date": "2027-05-03",
            "city": "Kyoto",
            "zone": "Asia/Tokyo",
            "stops": [{"stop_id": "d3-s01", "name": "Kyoto Station", "local": "京都駅", "start": "09:00", "end": "10:00", "lat": 34.9858, "lon": 135.7588}],
        })
        trip_rt["days"][1]["city"] = "Osaka"
        md = render_itinerary_markdown(trip_rt)
        self.assertIn("Kyoto → Osaka → Kyoto", md)
        self.assertIn("Sat, May 1, 2027", md)
        self.assertNotIn("2027年", md)
        self.assertIn("## 8. Verified Official Sources", md)

        # 6) geo_nav stop_to_next_nav EN labels
        nav_next = stop_to_next_nav(
            [
                {"name": "Fushimi Inari", "lat": 34.9671, "lon": 135.7727},
                {"name": "Kiyomizu-dera", "lat": 34.9949, "lon": 135.7850},
            ],
            0,
            city="Kyoto",
            region="Japan",
            lang="en",
        )
        self.assertIsNotNone(nav_next)
        assert nav_next is not None
        self.assertEqual(nav_next["label"], "Google Maps to Next Stop")
        self.assertEqual(nav_next["mode_label"], "Transit")

        # 7) home_pack field_notes: sanitize long notes and report non-dict rows without rejecting the pack
        long_secret_note = ("x" * 150) + " PNR: ZX9876543210 secret tail"
        pack_sec = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_opt_test01",
            "data_revision": 1,
            "exported_at": "2027-05-03T10:00:00+09:00",
            "ledger": {"schema": "solo-ledger-draft/v1", "trip_id": "trp_opt_test01", "base_currency": "USD", "events": []},
            "checkins": [],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
            "field_notes": [{"day_id": "d1", "stop_id": "d1-s01", "note": long_secret_note}],
        }
        parsed_sec = parse_home_pack(pack_sec, trip)
        self.assertNotIn("ZX9876", parsed_sec["matched_field_notes"][0]["note"])

        bad_pack = dict(pack_sec, field_notes=["not-a-dict"])
        parsed_bad = parse_home_pack(bad_pack, trip)
        self.assertEqual(parsed_bad["matched_field_notes"], [])
        self.assertEqual(len(parsed_bad["unmatched_field_notes"]), 1)
        self.assertTrue(parsed_bad["warnings"])

    def test_round2_review_regressions(self) -> None:
        from handbook_atlas import build_day_posters_and_stage
        from handbook_i18n import localize_handbook_html
        from handbook_media import _MediaStore, _trim_inline_js
        from qr_ascii import _penalty

        # 1) Multi-reason EN pass-note translation leaves ZERO CJK characters
        raw_pass_html = (
            '<html lang="zh-CN"><body>'
            '<div class="pass-note">通票缺少有效起止时间（valid_from/valid_until）或币种，无法计算回本线</div>'
            '<div class="pass-note">通票缺少有效价格 price_minor</div>'
            '<div class="pass-note">缺少票价或币种：d1:l1；存在跨币种路段：d1:l2(USD)；'
            '路段时刻未知无法核对有效期：d2:l3；删去非必去站后缺少直达桥接路段（bypass_legs）：d1:s1→s3</div>'
            "</body></html>"
        )
        en_pass_html = localize_handbook_html(raw_pass_html, "en")
        self.assertNotRegex(en_pass_html, r"[\u4e00-\u9fff]")
        self.assertIn("Missing fare or currency: d1:l1", en_pass_html)
        self.assertIn("Cross-currency legs: d1:l2(USD)", en_pass_html)
        self.assertIn("Missing direct bypass legs after skipping optional stops: d1:s1→s3", en_pass_html)

        # 2) map-only with empty png_map works AND EN steps[].nav_label / booked deadline explanation have 0 CJK
        from PIL import Image

        map_png = self.tmp_dir / "d1_map.png"
        Image.new("RGB", (64, 62), (250, 250, 248)).save(map_png)
        day_en = {
            "day_id": "d1",
            "date": "2027-05-01",
            "city": "Kyoto",
            "zone": "Asia/Tokyo",
            "stops": [
                {"stop_id": "d1-s01", "name": "Fushimi Inari", "local": "伏見稲荷大社", "start": "08:00", "end": "09:30", "lat": 34.9671, "lon": 135.7727},
                {"stop_id": "d1-s02", "name": "Kiyomizu-dera", "local": "清水寺", "start": "10:30", "end": "12:00", "lat": 34.9949, "lon": 135.7850},
            ],
            "route_legs": [
                {
                    "leg_id": "d1-l01",
                    "from": 1,
                    "to": 2,
                    "from_stop_id": "d1-s01",
                    "to_stop_id": "d1-s02",
                    "mode": "地铁",
                    "line": "Keihan Line",
                    "duration_min": [20, 25],
                    "buffer_min": 10,
                    "basis": "official",
                    "arrive_by": "10:30",
                    "anchor_kind": "booked",
                    "steps": [{"text": "Board Keihan train", "origin": "Fushimi Inari", "destination": "Kiyomizu-Gojo"}],
                }
            ],
        }
        sheets, stage_html = build_day_posters_and_stage(
            day_en,
            idx=1,
            day_id="d1",
            day_stops=day_en["stops"],
            stop_by_id={s["stop_id"]: (i, s) for i, s in enumerate(day_en["stops"], 1)},
            pal={"primary": "#137554", "accent": "#D42E4C"},
            region="Japan",
            nav_provider="google",
            art_fn=lambda _: "",
            media=_MediaStore(),
            png_map={},
            map_png_map={(1, 1): map_png},
            xhs_rel_map={},
            xhs_map_rel_map={1: ["posters/d1_map.png"]},
            trip_dir=self.tmp_dir,
            allow_cache=True,
            lang="en",
            embed_posters="map-only",
        )
        self.assertEqual(len(sheets), 1)
        self.assertFalse(sheets[0]["has_full_poster"])
        self.assertIn("纯地图版", stage_html)
        leg0 = sheets[0]["legs"][0]
        self.assertEqual(leg0["steps"][0]["nav_label"], "Google Maps")
        self.assertEqual(leg0["deadline"]["anchor_label"], "Booked arrival")
        self.assertNotRegex(leg0["deadline"]["explanation"], r"[\u4e00-\u9fff]")

        # 3) _trim_inline_js fail-safe on exotic regex after ')'
        exotic = "if (ok) /`/.test(s);\nconst t = `line1\n  // keep\nline2`;\n"
        self.assertIn("// keep", _trim_inline_js(exotic))

        # 4) QR penalty Rule 4 is symmetric at 40% vs 60% dark on 10x10 grid
        g40 = [[1 if (r * 10 + c) < 40 else 0 for c in range(10)] for r in range(10)]
        g60 = [[1 - v for v in row] for row in g40]
        self.assertEqual(_penalty(g40), _penalty(g60))


if __name__ == "__main__":
    unittest.main()
