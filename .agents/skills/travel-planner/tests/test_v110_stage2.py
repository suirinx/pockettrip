"""Unit tests for PocketTrip Stage 2 (v1.1.0 / v5.2.0): media quality, sprite dedupe, art cache, dynamic themes, Wave 2 UX & Stage 1 P2s."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from PIL import Image, PngImagePlugin

import boundary
import cli_inspect
import cli_ops
import gate
import handbook
import handbook_atlas
import handbook_media
import handbook_styles
import home_pack
import schema_model
import travel_cli
import validator


def _make_sample_png(path: Path, size: tuple[int, int] = (1280, 1600), color: tuple[int, int, int] = (40, 110, 90)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    # Add mild gradient detail so WebP compression differs across quality tiers
    px = img.load()
    w, h = size
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            px[x, y] = ((x * 3) % 256, (y * 5) % 256, (x + y) % 256)
    img.save(path, format="PNG")


def _minimal_trip(**extra) -> dict:
    base = {
        "schema_version": 2,
        "trip_id": "trp_stage2demo",
        "title": "Stage 2 Demo Trip",
        "revision": "v1",
        "lang": "en",
        "destination": "Tokyo",
        "region": "Japan",
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "Tokyo",
                "zone": "Asia/Tokyo",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "Sensoji Temple",
                        "local": "浅草寺",
                        "start": "09:00",
                        "end": "10:30",
                        "lat": 35.7148,
                        "lon": 139.7967,
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "Ueno Park",
                        "local": "上野公園",
                        "start": "11:00",
                        "end": "12:30",
                        "lat": 35.7141,
                        "lon": 139.7741,
                    },
                ],
                "meals": [
                    {
                        "meal_id": "d1-m01",
                        "meal": "Lunch",
                        "time": "12:30-13:30",
                        "area": "Ueno",
                        "picks": [
                            {"name": "Ramen Spot A", "local": "ラーメンA", "lat": 35.713, "lon": 139.775},
                            {"name": "Sushi Spot B", "local": "寿司B", "lat": 35.712, "lon": 139.776},
                        ],
                    }
                ],
                "route_legs": [
                    {"from": 1, "to": 2, "mode": "metro", "duration": "15 min", "duration_min": 15}
                ],
            }
        ],
        "flights": [
            {
                "flight_id": "SECRET-PNR-FLT-99",
                "flight_no": "NH968",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10 08:30",
                "dep_tz": "Asia/Shanghai",
                "arr_local": "2027-04-10 12:30",
                "arr_tz": "Asia/Tokyo",
            }
        ],
    }
    base.update(extra)
    return base


class Stage2MediaAndCacheTests(unittest.TestCase):
    def test_media_quality_presets_and_art_disk_cache(self) -> None:
        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-stage2-cache-", dir=str(boundary.CACHE_ROOT)))
        try:
            src = trip_dir / "assets" / "poster.png"
            _make_sample_png(src, size=(1280, 1600))

            u_orig, w_orig, h_orig = handbook_media.poster_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="original", use_cache=True, write_cache=True
            )
            u_bal, w_bal, h_bal = handbook_media.poster_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="balanced", use_cache=True, write_cache=True
            )
            u_cmp, w_cmp, h_cmp = handbook_media.poster_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="compact", use_cache=True, write_cache=True
            )
            self.assertEqual((w_orig, h_orig), (1280, 1600))
            self.assertEqual((w_bal, h_bal), (1280, 1600))
            self.assertLessEqual(w_cmp, 1120)
            self.assertLess(h_cmp, 1600)
            self.assertLess(len(u_cmp), len(u_orig))

            # Full art disk cache creates cached WebP artifact and reuses on second call
            art_src = trip_dir / "assets" / "cover.png"
            _make_sample_png(art_src, size=(1400, 900))
            art_uri_1 = handbook_media.encode_art_data_uri(
                art_src, trip_dir=trip_dir, allow_cache=True, media_quality="balanced", use_cache=True, write_cache=True
            )
            cache_files = list((trip_dir / ".render-cache" / "webp").glob("art-*.webp"))
            self.assertGreaterEqual(len(cache_files), 1)
            art_uri_2 = handbook_media.encode_art_data_uri(
                art_src, trip_dir=trip_dir, allow_cache=True, media_quality="balanced", use_cache=True, write_cache=True
            )
            self.assertEqual(art_uri_1, art_uri_2)

            # use_cache=False bypasses disk cache write
            art_src_nc = trip_dir / "assets" / "nocache.png"
            _make_sample_png(art_src_nc, size=(600, 400))
            before_cnt = len(list((trip_dir / ".render-cache" / "webp").glob("art-*")))
            uri_nc = handbook_media.encode_art_data_uri(
                art_src_nc, trip_dir=trip_dir, allow_cache=True, media_quality="original", use_cache=False, write_cache=False
            )
            self.assertTrue(uri_nc.startswith("data:image/"))
            after_cnt = len(list((trip_dir / ".render-cache" / "webp").glob("art-*")))
            self.assertEqual(before_cnt, after_cnt)
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)

    def test_compact_quality_scales_poster_hotspot_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            trip_dir = Path(td)
            map_png = trip_dir / "xhs-d1-map.png"
            full_png = trip_dir / "xhs-d1.png"
            _make_sample_png(map_png, size=(1280, 1600))
            _make_sample_png(full_png, size=(1280, 1600))
            trip = schema_model.normalize_trip(_minimal_trip())
            day = trip["days"][0]
            day_stops = day["stops"]
            stop_by_id = {s["stop_id"]: (i, s) for i, s in enumerate(day_stops, 1)}
            media_orig = handbook_media._MediaStore()
            sheets_orig, _ = handbook_atlas.build_day_posters_and_stage(
                day, 1, "d1", day_stops, stop_by_id,
                region="Japan",
                pal=trip["_palette"],
                art_fn=lambda _: "",
                media=media_orig,
                png_map={(1, 1): full_png},
                map_png_map={(1, 1): map_png},
                xhs_rel_map={},
                xhs_map_rel_map={},
                trip_dir=trip_dir,
                lang="en",
                media_quality="original",
            )
            media_cmp = handbook_media._MediaStore()
            sheets_cmp, _ = handbook_atlas.build_day_posters_and_stage(
                day, 1, "d1", day_stops, stop_by_id,
                region="Japan",
                pal=trip["_palette"],
                art_fn=lambda _: "",
                media=media_cmp,
                png_map={(1, 1): full_png},
                map_png_map={(1, 1): map_png},
                xhs_rel_map={},
                xhs_map_rel_map={},
                trip_dir=trip_dir,
                lang="en",
                media_quality="compact",
            )
            s_orig = sheets_orig[0]
            s_cmp = sheets_cmp[0]
            self.assertEqual(s_orig["map_width"], 1280)
            self.assertEqual(s_cmp["map_width"], 1120)
            sx = s_cmp["map_width"] / s_orig["map_width"]
            sy = s_cmp["map_height"] / s_orig["map_height"]
            orig_shapes = s_orig["legs"][0]["shapes"]
            cmp_shapes = s_cmp["legs"][0]["shapes"]
            self.assertEqual(len(orig_shapes), len(cmp_shapes))
            for a, b in zip(orig_shapes, cmp_shapes):
                self.assertEqual(a["type"], b["type"])
                if a["type"] == "circle":
                    self.assertAlmostEqual(b["x"], round(a["x"] * sx, 2), places=1)
                    self.assertAlmostEqual(b["y"], round(a["y"] * sy, 2), places=1)
                elif a["type"] == "line":
                    self.assertAlmostEqual(b["x1"], round(a["x1"] * sx, 2), places=1)
                    self.assertAlmostEqual(b["y2"], round(a["y2"] * sy, 2), places=1)

    def test_svg_icon_sprite_dedupe(self) -> None:
        ic_html = handbook_media._ic("nav", 14)
        self.assertIn('href="#hb-ic-nav"', ic_html)
        self.assertNotIn("<polygon", ic_html)
        sprite = handbook_media.render_icon_sprite({"nav", "check"})
        self.assertIn('class="hb-icon-sprite"', sprite)
        self.assertIn('id="hb-ic-nav"', sprite)
        self.assertIn('id="hb-ic-check"', sprite)


class Stage2DynamicThemeTests(unittest.TestCase):
    def test_local_palettes_and_trip_theme_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / schema_model.LOCAL_PALETTES_FILENAME).write_text(
                json.dumps({
                    "palettes": {
                        "sakura-night": {
                            "label": "Sakura Night",
                            "primary": "#2D2A4A",
                            "accent": "#E86A92",
                            "day_colors": ["#E86A92", "#4B6CB7"],
                        }
                    }
                }),
                encoding="utf-8",
            )
            warns: list[str] = []
            loaded = schema_model.load_palettes(workspace_root=ws, warnings=warns)
            self.assertEqual(warns, [])
            self.assertIn("sakura-night", loaded["palettes"])
            self.assertEqual(loaded["palettes"]["sakura-night"]["primary"], "#2D2A4A")
            # Inherits unset tokens like paper from default palette
            self.assertTrue(loaded["palettes"]["sakura-night"]["paper"].startswith("#"))

            # Case-insensitive lookup + per-trip theme_override
            trip_raw = _minimal_trip(
                theme="SAKURA-NIGHT",
                theme_override={"primary": "#1A4D3E", "accent": "#D95D39", "day_colors": ["#D95D39", "#255C8A"]},
            )
            pal = schema_model.resolve_palette(trip_raw, workspace_root=ws)
            self.assertEqual(pal["id"], "sakura-night")
            self.assertEqual(pal["primary"], "#1A4D3E")
            self.assertEqual(pal["accent"], "#D95D39")
            self.assertEqual(pal["day_colors"], ["#D95D39", "#255C8A"])

            # CSS override uses @media screen so print media rules remain unaffected
            css_with_ov = handbook_styles.render_handbook_css("#1A4D3E", "#D95D39", "", theme_override=pal["_override"])
            self.assertIn("@media screen{html[data-theme='light']{", css_with_ov)
            self.assertIn("--matcha:#1A4D3E", css_with_ov)
            css_plain = handbook_styles.render_handbook_css("#1A4D3E", "#D95D39", "")
            self.assertNotIn("@media screen{html[data-theme='light']{", css_plain)

            # day_render_digest unchanged for built-in palettes, invalidates when theme_override changes
            t_builtin = schema_model.normalize_trip(_minimal_trip(theme="editorial"))
            t_ov_a = schema_model.normalize_trip(_minimal_trip(theme="editorial", theme_override={"primary": "#112233"}))
            t_ov_b = schema_model.normalize_trip(_minimal_trip(theme="editorial", theme_override={"primary": "#445566"}))
            d_base = gate.day_render_digest(t_builtin, t_builtin["days"][0], 1)
            d_a = gate.day_render_digest(t_ov_a, t_ov_a["days"][0], 1)
            d_b = gate.day_render_digest(t_ov_b, t_ov_b["days"][0], 1)
            self.assertNotEqual(d_base, d_a)
            self.assertNotEqual(d_a, d_b)

    def test_corrupt_local_palettes_and_bad_theme_override_warn_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / schema_model.LOCAL_PALETTES_FILENAME).write_text("{not valid json", encoding="utf-8")
            warns: list[str] = []
            loaded = schema_model.load_palettes(workspace_root=ws, warnings=warns)
            self.assertIn("editorial", loaded["palettes"])
            self.assertEqual(len(warns), 1)

        bad_trip = schema_model.normalize_trip(
            _minimal_trip(theme_override={"primary": "red; background:url(x)", "unknown_key": "#fff", "day_colors": ["nope"]})
        )
        rep = validator.validate_trip(bad_trip)
        self.assertEqual(rep.errors, [])
        codes = [i.code for i in rep.warnings]
        self.assertIn("INVALID_THEME_OVERRIDE", codes)

    def test_round1_custom_local_palette_combined_with_partial_theme_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / schema_model.LOCAL_PALETTES_FILENAME).write_text(
                json.dumps({
                    "palettes": {
                        "kyoto-moss": {
                            "label": "Kyoto Moss",
                            "primary": "#264638",
                            "paper": "#FBF9F4",
                            "accent": "#C95D42",
                            "hairline": "#D8D2C5",
                        }
                    }
                }),
                encoding="utf-8",
            )
            trip = schema_model.normalize_trip(
                _minimal_trip(theme="kyoto-moss", theme_override={"accent": "#B8336A"})
            )
            pal = schema_model.resolve_palette(trip, workspace_root=ws)
            html = handbook.render_handbook(trip, {"palette": pal, "art": lambda _: ""})
            self.assertIn("--matcha:#264638", html)
            self.assertIn("--bg:#FBF9F4", html)
            self.assertIn("--accent:#B8336A", html)
            self.assertIn("--hairline:#D8D2C5", html)


class Stage2HandbookWave2MarkupAndP2Tests(unittest.TestCase):
    def test_wave2_handbook_markup_en_no_trip_data_urls_and_today_pill_not_nav_pill(self) -> None:
        trip = schema_model.normalize_trip(_minimal_trip())
        ctx = {"palette": trip["_palette"], "art": lambda _: ""}
        html = handbook.render_handbook(trip, ctx)

        # Sprite present
        self.assertIn('class="hb-icon-sprite"', html)
        # Today pill present and NOT .nav-pill[data-view] (keeps verify_handbook.cjs tab sweep clean)
        self.assertIn('id="btn-jump-today"', html)
        self.assertNotRegex(html, r'class="[^"]*nav-pill[^"]*"[^>]*id="btn-jump-today"')
        # Search pending filter bar & day pending filter
        self.assertIn('id="search-filter-bar"', html)
        self.assertIn('data-sr-filter="pending"', html)
        self.assertIn('data-filter-pending="day-1"', html)
        self.assertIn('data-pending-empty="day-1"', html)
        # EN translations applied (zero leaked Chinese for Wave 2 UI controls in rendered DOM)
        dom_html = html.split("<script", 1)[0]
        self.assertIn("Pending Only", dom_html)
        self.assertIn("All items completed today", dom_html)
        self.assertNotIn("仅看未完成", dom_html)
        self.assertNotIn("本日事项已全部完成", dom_html)

        # #trip-data stays strictly whitelisted (only search_index, zero URLs, pick_idx present on meals)
        m = re.search(r'<script id="trip-data" type="application/json">(.*?)</script>', html, flags=re.S)
        self.assertIsNotNone(m)
        td_obj = json.loads(m.group(1))
        self.assertEqual(list(td_obj.keys()), ["search_index"])
        self.assertNotIn("http://", m.group(1))
        self.assertNotIn("https://", m.group(1))
        meal_hits = [it for it in td_obj["search_index"] if it.get("kind") == "meal"]
        self.assertEqual([it.get("pick_idx") for it in meal_hits], ["0", "1"])

    def test_stage1_p2_home_pack_masks_private_canonical_flight_id_in_unmatched_diagnostics(self) -> None:
        trip = schema_model.normalize_trip(_minimal_trip())
        pub_tid = schema_model.resolve_trip_identity(trip).public_trip_id
        # Supply a conflicting route snapshot for private canonical flight ID SECRET-PNR-FLT-99
        raw_pack = {
            "schema": "trip-pack/v1",
            "trip_id": pub_tid,
            "data_revision": 1,
            "flown_flights": [
                {
                    "id": "SECRET-PNR-FLT-99",
                    "flight_no": "XX999",
                    "origin": "LAX",
                    "destination": "JFK",
                    "dep_date": "2027-04-10",
                }
            ],
            "flown_flight_ids": ["SECRET-PNR-FLT-99"],
        }
        parsed = home_pack.parse_home_pack(raw_pack, trip)
        unmatched_json = json.dumps(parsed["unmatched_entities"], ensure_ascii=False)
        self.assertNotIn("SECRET-PNR-FLT-99", unmatched_json)
        self.assertTrue(parsed["unmatched_entities"]["flown_flight_ids"])

    def test_round1_css_baseline_sha256_and_dark_safe_note_tag(self) -> None:
        css_dir = SCRIPTS_DIR.parent / "assets" / "handbook_css"
        base_parts = [p for p in sorted(css_dir.glob("*.css")) if p.name != "95-wave2.css"]
        base_bytes = "".join(p.read_text(encoding="utf-8") for p in base_parts).encode("utf-8")
        self.assertEqual(
            hashlib.sha256(base_bytes).hexdigest(),
            "252c65307cad80ed40d9afe3a3a3c910c9dcbd426c8316c159f90777da65c5a8",
        )
        wave2 = (css_dir / "95-wave2.css").read_text(encoding="utf-8")
        self.assertIn(".sr-tag.note", wave2)
        self.assertIn("var(--surface-2)", wave2)
        self.assertIn("var(--ink)", wave2)

    def test_round1_theme_override_strict_schema_non_blocking_and_all_11_digest_fields(self) -> None:
        # Must NEVER fail --strict-schema for invalid/spaced/empty/unknown theme_override (non-blocking WARN only)
        raw_bad = _minimal_trip(
            theme_override={
                "primary": "red",
                "accent": "  #1A4D3E  ",
                "day_colors": [],
                "unknown_key": "#123456",
            }
        )
        trip_bad = schema_model.normalize_trip(raw_bad)
        rep = validator.validate_trip(trip_bad, strict_schema=True)
        self.assertEqual(rep.errors, [])
        self.assertIn("INVALID_THEME_OVERRIDE", [w.code for w in rep.warnings])
        self.assertEqual(trip_bad["_palette"]["accent"], "#1A4D3E")

        # handbook_styles hex guard blocks CSS injection and emits --hairline
        ov_css = handbook_styles._build_theme_override_css({
            "primary": "#112233",
            "hairline": "#D0D7D2",
            "accent": "red; body{display:none}",
        })
        self.assertIn("--matcha:#112233", ov_css)
        self.assertIn("--hairline:#D0D7D2", ov_css)
        self.assertNotIn("display:none", ov_css)

        # Every single one of the 11 palette color fields invalidates day_render_digest
        t_base = schema_model.normalize_trip(_minimal_trip(theme="editorial"))
        d_base = gate.day_render_digest(t_base, t_base["days"][0], 1)
        for field in (
            "paper", "surface", "surface_soft", "ink", "ink_soft",
            "muted", "hairline", "primary", "accent", "accent_soft", "badge_bg",
        ):
            t_mod = schema_model.normalize_trip(_minimal_trip(theme="editorial", theme_override={field: "#123456"}))
            d_mod = gate.day_render_digest(t_mod, t_mod["days"][0], 1)
            self.assertNotEqual(d_base, d_mod, f"day_render_digest ignored palette field {field}")

    def test_round1_search_index_strips_full_urls_in_free_text(self) -> None:
        raw = _minimal_trip()
        raw["days"][0]["stops"][0]["action"] = "Check https://example.org/walk?lang=en before heading out"
        raw["days"][0]["meals"][0]["picks"][0]["note"] = "Menu at www.sushi-spot.jp/menu#lunch"
        trip = schema_model.normalize_trip(raw)
        html = handbook.render_handbook(trip, {"palette": trip["_palette"], "art": lambda _: ""})
        m = re.search(r'<script id="trip-data" type="application/json">(.*?)</script>', html, flags=re.S)
        self.assertIsNotNone(m)
        td_txt = m.group(1)
        self.assertNotIn("example.org", td_txt)
        self.assertNotIn("sushi-spot.jp", td_txt)
        self.assertNotIn("https://", td_txt)
        self.assertNotIn("www.", td_txt)

    def test_round1_home_pack_masks_private_flight_id_in_deleted_and_duplicate_conflict(self) -> None:
        trip = schema_model.normalize_trip(_minimal_trip())
        pub_tid = schema_model.resolve_trip_identity(trip).public_trip_id
        # 1) Deleted/unknown private flight ID masked in unmatched_entities
        parsed_del = home_pack.parse_home_pack(
            {
                "schema": "trip-pack/v1",
                "trip_id": pub_tid,
                "data_revision": 1,
                "flown_flight_ids": ["SECRET-PNR-FLT-DEL"],
            },
            trip,
        )
        unmatched_str = json.dumps(parsed_del["unmatched_entities"], ensure_ascii=False)
        self.assertNotIn("SECRET-PNR-FLT-DEL", unmatched_str)
        self.assertTrue(parsed_del["unmatched_entities"]["flown_flight_ids"])

        # 2) Duplicate conflicting snapshot for private flight ID masks raw token in ValueError
        with self.assertRaises(ValueError) as ctx:
            home_pack.parse_home_pack(
                {
                    "schema": "trip-pack/v1",
                    "trip_id": pub_tid,
                    "data_revision": 1,
                    "flown_flights": [
                        {"id": "SECRET-PNR-FLT-99", "origin": "PVG", "destination": "HND", "dep_date": "2027-04-10"},
                        {"id": "SECRET-PNR-FLT-99", "origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10"},
                    ],
                },
                trip,
            )
        self.assertNotIn("SECRET-PNR-FLT-99", str(ctx.exception))

    def test_round2_search_index_strips_semicolon_protocol_relative_and_ipv6_urls(self) -> None:
        raw = _minimal_trip()
        raw["days"][0]["stops"][0]["subtitle"] = (
            "Guide www.example.com/reserve;ref?order=R12345 or //venue.example.com/route?x=12 "
            "and https://[2001:db8::1]:8443/path;p=1?tok=SECRET#sec"
        )
        trip = schema_model.normalize_trip(raw)
        html = handbook.render_handbook(trip, {"palette": trip["_palette"], "art": lambda _: ""})
        m = re.search(r'<script id="trip-data" type="application/json">(.*?)</script>', html, flags=re.S)
        self.assertIsNotNone(m)
        td_txt = m.group(1)
        for leaked in ("example.com", ";ref", "order=R12345", "venue.example.com", "2001:db8", "tok=SECRET"):
            self.assertNotIn(leaked, td_txt)

    def test_round3_public_view_then_handbook_strips_ipv6_and_cjk_adjacent_www_urls(self) -> None:
        import cli_layout

        raw = _minimal_trip(
            shopping=[
                {
                    "area": "Shinjuku",
                    "items": [
                        {
                            "item_id": "sh-01",
                            "name": "Matcha Box",
                            "note": (
                                "看'https://example.org/a?k=1'后从南门进入 "
                                "看‘https://example.org/L’Île-Rousse?ref=R12345’后从东门进入 "
                                "看'https://example.org/reserve?city=L'Île-Rousse&ref=R12345&next=/'后从正门进入 "
                                "看'https://example.org/L'Île-Rousse/?ref=R12345'后从后门进入 "
                                "看‘www.example.org’后从西门进入 看‘//example.org’后从北门进入 "
                                "See 'https://example.org/a?k=1','Southgate' entrance "
                                "See 'https://example.org/a?k=1'/'Eastgate' + 'https://example.org/b?k=2'+'Westgate' "
                                "See https://example.org/King’s_Cross?ref=R12345 "
                                "See https://example.org/reserve?time=１２：３０&ref=R12345 "
                                "See https://example.org/reserve?city=东京、横浜&ref=R12345 "
                                "See https://example.org/reserve?qty=２&ref=R12345 "
                                "See https://example.org/reserve?city=ﾄｳｷｮｳ&ref=R12345 "
                                "Tickets https://example.org/St_John's?ref=R12345 "
                                "See https://example.org/booking?order[id]=R12345&items[]=1&items%5B%5D=2 "
                                "官网www.北京.cn/query?order=R12345 官网-www.shop-secret.jp/ref;id=9?order=9988"
                            ),
                            "clerk_note": "看'https://example.org/b'后继续 //cdn.shop-secret.jp/a?k=1 'https://example.org/quoted?k=QSEC'",
                        }
                    ],
                }
            ]
        )
        raw["days"][0]["stops"][0]["subtitle"] = (
            "看'https://example.org/a?k=1'后从南门进入 "
            "看‘https://example.org/L’Île-Rousse?ref=R12345’后从东门进入 "
            "看‘https://example.org/reserve?city=L’Île-Rousse&ref=R12345’后从侧门进入 "
            "看'https://example.org/reserve?city=L'Île-Rousse&ref=R12345&next=/'后从正门进入 "
            "看'https://example.org/L'Île-Rousse/?ref=R12345'后从后门进入 "
            "看‘www.example.org’后从西门进入 看‘//example.org’后从北门进入 "
            "看'https://example.org/St_John's?q=东京&ref=R12345'后从南门进入 "
            "看'https://example.org/St_John's?order[id]=1'后'其他' "
            "See 'https://example.org/a?k=1','https://example.org/b?k=2' "
            "('https://example.org/a?k=1'),('https://example.org/b?k=2') "
            "See 'https://example.org/a?k=1','Southgate' entrance "
            "See 'https://example.org/a?k=1'/'Northgate' & 'https://example.org/a?k=1'+'Eastgate' & 'https://example.org/a?k=1'&'Westgate' "
            "See 'https://example.org/a?k=1'/'https://example.org/c?k=3' "
            "See https://example.org/King’s_Cross?ref=R12345 "
            "See https://example.org/reserve?time=１２：３０&ref=R12345 "
            "See https://example.org/reserve?city=东京、横浜&ref=R12345 "
            "See https://example.org/reserve?qty=２&ref=R12345 "
            "See https://example.org/reserve?city=ﾄｳｷｮｳ&ref=R12345 "
            "Tickets https://example.org/St_John's?ref=R12345 "
            "See https://example.org/booking?order[id]=R12345 "
            "官网www.北京.cn/query?order=R12345 官网-www.example.com/reserve?order=1234 和 "
            "https://[2001:db8::1]:8443/path;p=1?tok=SECRET#sec"
        )
        trip = schema_model.normalize_trip(raw)
        rep = validator.validate_trip(trip, strict_schema=True)
        self.assertEqual(rep.errors, [])
        pub_trip = cli_layout._sanitize_public_trip_view(trip)
        pub_sub = pub_trip["days"][0]["stops"][0]["subtitle"]
        # Public prose MUST preserve text after closing quotes & adjacent quoted URLs/labels!
        self.assertIn("看'https://example.org/a'后从南门进入", pub_sub)
        self.assertIn("看‘https://example.org/L’Île-Rousse’后从东门进入", pub_sub)
        self.assertIn("看‘https://example.org/reserve’后从侧门进入", pub_sub)
        self.assertIn("看'https://example.org/reserve'后从正门进入", pub_sub)
        self.assertIn("看'https://example.org/L'Île-Rousse/'后从后门进入", pub_sub)
        self.assertIn("看‘www.example.org’后从西门进入", pub_sub)
        self.assertIn("看‘//example.org’后从北门进入", pub_sub)
        self.assertIn("看'https://example.org/St_John's'后从南门进入", pub_sub)
        self.assertIn("看'https://example.org/St_John's'后'其他'", pub_sub)
        self.assertIn("'https://example.org/a','https://example.org/b'", pub_sub)
        self.assertIn("('https://example.org/a'),('https://example.org/b')", pub_sub)
        self.assertIn("'https://example.org/a','Southgate' entrance", pub_sub)
        self.assertIn("'https://example.org/a'/'Northgate'", pub_sub)
        self.assertIn("'https://example.org/a'+'Eastgate'", pub_sub)
        self.assertIn("'https://example.org/a'&'Westgate'", pub_sub)
        self.assertIn("'https://example.org/a'/'https://example.org/c'", pub_sub)
        self.assertIn("https://example.org/King’s_Cross", pub_sub)
        for prose_leaked in ("]=R12345", "２&ref=R12345", "ﾄｳｷｮｳ&ref=R12345", "q=东京", "’s_Cross?ref", "１２：３０", "东京、横浜", "ref=R12345", "next=/"):
            self.assertNotIn(prose_leaked, pub_sub)
        pub_note = pub_trip["shopping"][0]["items"][0]["note"]
        self.assertIn("看'https://example.org/a'后从南门进入", pub_note)
        self.assertIn("看‘https://example.org/L’Île-Rousse’后从东门进入", pub_note)
        self.assertIn("看'https://example.org/reserve'后从正门进入", pub_note)
        self.assertIn("看'https://example.org/L'Île-Rousse/'后从后门进入", pub_note)
        self.assertIn("看‘www.example.org’后从西门进入", pub_note)
        self.assertIn("看‘//example.org’后从北门进入", pub_note)
        self.assertIn("'https://example.org/a','Southgate' entrance", pub_note)
        self.assertIn("'https://example.org/a'/'Eastgate'", pub_note)
        self.assertIn("'https://example.org/b'+'Westgate'", pub_note)
        for prose_leaked in ("’s_Cross?ref", "１２：３０", "东京、横浜", "ref=R12345", "next=/"):
            self.assertNotIn(prose_leaked, pub_note)
        html = handbook.render_handbook(pub_trip, {"palette": pub_trip["_palette"], "art": lambda _: ""})
        for kept in ("后从南门进入", "后从东门进入", "后从侧门进入", "后从正门进入", "后从后门进入", "后从西门进入", "后从北门进入", "Southgate", "Northgate", "Eastgate", "Westgate", "后继续"):
            self.assertIn(kept, html)
        m = re.search(r'<script id="trip-data" type="application/json">(.*?)</script>', html, flags=re.S)
        self.assertIsNotNone(m)
        td_txt = m.group(1)
        td_low = td_txt.lower()
        for leaked in (
            "example.com", "example.org", "st_john", "king’s_cross", "île-rousse", "r12345", "]=r12345", "items[]", "items%5b",
            "qty=２", "２&ref", "ﾄｳｷｮｳ", "q=东京", "１２：３０", "东京、横浜", "next=/",
            "北京.cn", "order=r12345", "order=1234", "2001:db8", "tok=secret", "8443/path", "shop-secret.jp", "9988", "qsec",
        ):
            self.assertNotIn(leaked, td_low)
        for kept in ("后从南门进入", "后从东门进入", "后从侧门进入", "后从正门进入", "后从后门进入", "后从西门进入", "后从北门进入", "Southgate", "Northgate", "Eastgate", "Westgate", "后继续", "Tickets", "官网"):
            self.assertIn(kept, td_txt)

    def test_round2_home_pack_preserves_known_public_flight_alias_verbatim(self) -> None:
        from stop_policy import safe_public_entity_token

        trip = schema_model.normalize_trip(_minimal_trip())
        pub_tid = schema_model.resolve_trip_identity(trip).public_trip_id
        pub_alias = safe_public_entity_token(pub_tid, "SECRET-PNR-FLT-99", fallback="flt", prefix="flt")
        self.assertTrue(pub_alias.startswith("flt-"))

        # 1) Mismatched snapshot using known public alias keeps alias verbatim in unmatched_entities
        parsed = home_pack.parse_home_pack(
            {
                "schema": "trip-pack/v1",
                "trip_id": pub_tid,
                "data_revision": 1,
                "flown_flights": [
                    {"id": pub_alias, "origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10"},
                ],
                "flown_flight_ids": [pub_alias],
            },
            trip,
        )
        self.assertEqual(parsed["unmatched_entities"]["flown_flight_ids"][0]["flight_id"], pub_alias)

        # 2) Duplicate conflicting snapshot using known public alias keeps alias verbatim in ValueError
        with self.assertRaises(ValueError) as ctx:
            home_pack.parse_home_pack(
                {
                    "schema": "trip-pack/v1",
                    "trip_id": pub_tid,
                    "data_revision": 1,
                    "flown_flights": [
                        {"id": pub_alias, "origin": "PVG", "destination": "HND", "dep_date": "2027-04-10"},
                        {"id": pub_alias, "origin": "LAX", "destination": "JFK", "dep_date": "2027-04-10"},
                    ],
                },
                trip,
            )
        self.assertIn(pub_alias, str(ctx.exception))
        self.assertNotIn("SECRET-PNR-FLT-99", str(ctx.exception))


class Stage2Round1IntegrationRegressionTests(unittest.TestCase):
    def test_round1_media_rejects_metadata_tainted_cache_and_isolates_cache_boundary_error(self) -> None:
        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-r1-media-", dir=str(boundary.CACHE_ROOT)))
        try:
            src = trip_dir / "assets" / "tainted.png"
            src.parent.mkdir(parents=True, exist_ok=True)
            img = Image.new("RGB", (1280, 1600), (30, 90, 70))
            meta = PngImagePlugin.PngInfo()
            meta.add_text("Comment", "SAMPLE_METADATA_SECRET")
            img.save(src, format="PNG", pnginfo=meta)

            # 1) Populate cache file with metadata-tainted PNG -> must be treated as cache miss & re-encoded clean!
            src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            ck = handbook_media.webp_cache_key(src_sha, "art_original_png", 0, 0, quality=90, method=4)
            cache_dir = trip_dir / ".render-cache" / "webp"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / f"art-{ck}.png").write_bytes(src.read_bytes())

            uri_clean = handbook_media.encode_art_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="original", use_cache=True, write_cache=True
            )
            decoded = __import__("base64").b64decode(uri_clean.split(",", 1)[1])
            self.assertNotIn(b"SAMPLE_METADATA_SECRET", decoded)

            # 2) BoundaryError on optional cache dir must NOT drop valid source asset encoding
            with mock.patch.object(handbook_media, "resolve_webp_cache_dir", side_effect=boundary.BoundaryError("cache blocked")):
                uri_ok = handbook_media.encode_art_data_uri(
                    src, trip_dir=trip_dir, allow_cache=True, media_quality="balanced", use_cache=True, write_cache=True
                )
                self.assertTrue(uri_ok.startswith("data:image/webp;base64,"))
                p_uri, pw, ph = handbook_media.poster_data_uri(
                    src, trip_dir=trip_dir, allow_cache=True, media_quality="compact", use_cache=True, write_cache=True
                )
                self.assertTrue(p_uri.startswith("data:image/webp;base64,"))
                self.assertEqual(pw, 1120)
                self.assertGreater(ph, 0)

            # 3) WebP encode failure in poster_data_uri emits metadata-stripped PNG with matching output (w, h)
            orig_save = Image.Image.save

            def _fail_webp_save(self_im, fp, format=None, *a, **kw):
                fmt = (format or (a[0] if a else "") or "").upper()
                if fmt == "WEBP":
                    raise OSError("simulated webp encoder failure")
                return orig_save(self_im, fp, format, *a, **kw) if format is not None else orig_save(self_im, fp, *a, **kw)

            with mock.patch.object(Image.Image, "save", _fail_webp_save):
                fb_uri, fb_w, fb_h = handbook_media.poster_data_uri(
                    src, trip_dir=trip_dir, allow_cache=True, media_quality="compact", use_cache=False, write_cache=False
                )
            self.assertTrue(fb_uri.startswith("data:image/png;base64,"))
            fb_bytes = __import__("base64").b64decode(fb_uri.split(",", 1)[1])
            self.assertNotIn(b"SAMPLE_METADATA_SECRET", fb_bytes)
            with Image.open(io.BytesIO(fb_bytes)) as fb_im:
                self.assertEqual(fb_im.size, (fb_w, fb_h))
                self.assertEqual(fb_im.size[0], 1120)
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)

    def test_round1_cli_facade_exports_monkeypatch_and_project_root_isolation(self) -> None:
        # 1) __all__ & baseline re-exports
        for sym in ("cmd_status", "build_parser", "assert_trip_file", "file_write_lock", "atomic_write_text", "main"):
            self.assertIn(sym, travel_cli.__all__)
            self.assertIsNotNone(getattr(travel_cli, sym))

        # 2) main() honors monkeypatched build_parser
        called = {"n": 0}
        fake_parser = mock.MagicMock()
        fake_parser.parse_args.side_effect = SystemExit(0)

        def _fake_bp():
            called["n"] += 1
            return fake_parser

        with mock.patch.object(travel_cli, "build_parser", _fake_bp):
            with self.assertRaises(SystemExit) as ex:
                travel_cli.main()
        self.assertEqual(ex.exception.code, 0)
        self.assertEqual(called["n"], 1)

        # 3) Patching travel_cli.PROJECT_ROOT isolates cli_ops._production_prefs_path()
        with tempfile.TemporaryDirectory() as td:
            iso_root = Path(td).resolve()
            with (
                mock.patch.object(travel_cli, "PROJECT_ROOT", iso_root),
                mock.patch.object(boundary, "PROJECT_ROOT", iso_root),
                mock.patch.object(boundary, "RAW_PROJECT_ROOT", iso_root),
            ):
                self.assertEqual(cli_ops._production_prefs_path(), iso_root / "preferences.md")

    def test_round1_status_single_pass_manifest_and_mid_command_html_swap(self) -> None:
        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-r1-status-", dir=str(boundary.CACHE_ROOT)))
        try:
            trip_raw = _minimal_trip(output_layout="portable")
            trip_path = trip_dir / "trip.json"
            trip_path.write_text(json.dumps(trip_raw, ensure_ascii=False, indent=2), encoding="utf-8")
            trip = schema_model.normalize_trip(trip_raw)

            draft_dir = trip_dir / "draft"
            draft_dir.mkdir(parents=True, exist_ok=True)
            prop_path = draft_dir / "proposal.html"
            imap_path = draft_dir / "interactive-map.html"
            prop_path.write_text("<!doctype html><html><body>proposal</body></html>", encoding="utf-8")
            imap_path.write_text("<!doctype html><html><body>imap</body></html>", encoding="utf-8")

            final_dir = trip_dir / "final"
            final_dir.mkdir(parents=True, exist_ok=True)
            hb_path = final_dir / "handbook.html"
            hb_path.write_text("<!doctype html><html><body>ok v1</body></html>", encoding="utf-8")

            gate.record_draft_receipt(
                trip_dir,
                trip,
                {"proposal_html": prop_path, "interactive_map_html": imap_path},
                draft_mode="html-only",
            )
            gate.record_confirmation(trip_dir, trip, decision_note="stage2-test")
            m_path = gate.record_build_manifest(
                trip_dir,
                trip,
                variant="full",
                files={"handbook_html": hb_path},
                render_params={"render_mode": "html-only", "draft_mode": "html-only"},
            )
            m_data = json.loads(m_path.read_text(encoding="utf-8"))
            v_payload = {
                "schema": 1,
                "kind": "verify_receipt",
                "ok": True,
                "trip_id": trip["trip_id"],
                "plan_digest": m_data["plan_digest"],
                "variant": "full",
                "verified_at": "2027-04-01T00:00:00+00:00",
                "html_rel": "final/handbook.html",
                "html_sha256": gate.file_sha256(hb_path),
                "manifest_rel": ".review/build-manifest-full.json",
                "manifest_sha256": gate.file_sha256(m_path),
                "manifest_matched": True,
                "source_matched": True,
                "source_data_digest": m_data["source"]["data_digest"],
                "source_raw_sha256": m_data["source"]["raw_sha256"],
                "summary": {
                    "failure_count": 0,
                    "check_codes": {code: "PASS" for code in gate.REQUIRED_VERIFY_CHECK_CODES},
                    "widths_tested": [360, 390, 412, 1440],
                    "tabs_tested": ["overview", "day-1", "map-view", "prep"],
                },
            }
            gate.verify_receipt_path(trip_dir, "full").write_text(
                json.dumps(v_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            ns = __import__("argparse").Namespace(trip=str(trip_path), allow_cache=True, brief=True)

            # 1) Normal status opens build-manifest-full.json at most once and reports ready
            orig_read_bytes = Path.read_bytes
            orig_read_text = Path.read_text
            m_reads = {"n": 0}

            def _spy_rb(self_p, *a, **kw):
                if self_p.name == "build-manifest-full.json":
                    m_reads["n"] += 1
                return orig_read_bytes(self_p, *a, **kw)

            def _spy_rt(self_p, *a, **kw):
                if self_p.name == "build-manifest-full.json":
                    m_reads["n"] += 1
                return orig_read_text(self_p, *a, **kw)

            buf1 = io.StringIO()
            with mock.patch.object(Path, "read_bytes", _spy_rb), mock.patch.object(Path, "read_text", _spy_rt), mock.patch("sys.stdout", buf1):
                rc1 = cli_inspect.cmd_status(ns)
            self.assertEqual(rc1, 0)
            st1 = json.loads(buf1.getvalue())
            self.assertEqual(st1["next_action"], "ready")
            self.assertEqual(m_reads["n"], 1)

            # 2) Swap handbook.html right after check_source_against_manifest -> MUST detect drift!
            orig_cs = gate.check_source_against_manifest

            def _swap_after_cs(*a, **kw):
                res = orig_cs(*a, **kw)
                hb_path.write_text("<!doctype html><html><body>SWAPPED MID-COMMAND DRIFT</body></html>", encoding="utf-8")
                return res

            buf2 = io.StringIO()
            with mock.patch.object(gate, "check_source_against_manifest", _swap_after_cs), mock.patch("sys.stdout", buf2):
                rc2 = cli_inspect.cmd_status(ns)
            self.assertEqual(rc2, 0)
            st2 = json.loads(buf2.getvalue())
            self.assertNotEqual(st2["next_action"], "ready")
            self.assertFalse(st2["verify"]["current"])
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)

    def test_round2_media_empty_text_chunk_dim_mismatch_and_dual_encode_failure(self) -> None:
        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-r2-media-", dir=str(boundary.CACHE_ROOT)))
        try:
            src = trip_dir / "assets" / "poster.png"
            _make_sample_png(src, size=(1280, 1600))

            # 1) Empty-value PNG text chunk key in cached PNG triggers cache miss & clean re-encode
            src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            ck = handbook_media.webp_cache_key(src_sha, "art_original_png", 0, 0, quality=90, method=4)
            cache_dir = trip_dir / ".render-cache" / "webp"
            cache_dir.mkdir(parents=True, exist_ok=True)
            tainted_empty = Image.new("RGB", (1280, 1600), (20, 40, 60))
            meta = PngImagePlugin.PngInfo()
            meta.add_text("TEST_METADATA_KEY_ONLY", "")
            tainted_empty.save(cache_dir / f"art-{ck}.png", format="PNG", pnginfo=meta)

            uri_clean = handbook_media.encode_art_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="original", use_cache=True, write_cache=True
            )
            dec_clean = __import__("base64").b64decode(uri_clean.split(",", 1)[1])
            self.assertNotIn(b"TEST_METADATA_KEY_ONLY", dec_clean)

            # 2) Dimension-mismatched 32x32 WebP in 1120x1400 compact cache slot is rejected as cache miss
            p_key = handbook_media.webp_cache_key(src_sha, "full_compact", 1120, 1400, quality=80, method=4)
            Image.new("RGB", (32, 32), (10, 10, 10)).save(cache_dir / f"{p_key}.webp", format="WEBP")
            p_uri, pw, ph = handbook_media.poster_data_uri(
                src, trip_dir=trip_dir, allow_cache=True, media_quality="compact", use_cache=True, write_cache=True
            )
            self.assertEqual((pw, ph), (1120, 1400))
            p_bytes = __import__("base64").b64decode(p_uri.split(",", 1)[1])
            with Image.open(io.BytesIO(p_bytes)) as pim:
                self.assertEqual(pim.size, (1120, 1400))

            # 3) Dual WebP + PNG save failure and truncated PNG with tEXt NEVER leak raw bytes
            with mock.patch.object(Image.Image, "save", side_effect=OSError("all encoders failed")):
                empty_uri, _, _ = handbook_media.poster_data_uri(
                    src, trip_dir=trip_dir, allow_cache=True, media_quality="compact", use_cache=False, write_cache=False
                )
            self.assertEqual(empty_uri, "")

            trunc_src = trip_dir / "assets" / "trunc.png"
            buf = io.BytesIO()
            t_meta = PngImagePlugin.PngInfo()
            t_meta.add_text("Secret", "TRUNCATED_TEST_METADATA")
            Image.new("RGB", (64, 64), (80, 90, 100)).save(buf, format="PNG", pnginfo=t_meta)
            raw_trunc = buf.getvalue()[:-24]
            trunc_src.write_bytes(raw_trunc)
            trunc_uri, _, _ = handbook_media.poster_data_uri(
                trunc_src, trip_dir=trip_dir, allow_cache=True, media_quality="original", use_cache=False, write_cache=False
            )
            self.assertEqual(trunc_uri, "")
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)

    def test_round2_status_swap_during_verify_read_and_cli_monkeypatches_and_poster_ctx(self) -> None:
        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-r2-status-", dir=str(boundary.CACHE_ROOT)))
        try:
            trip_raw = _minimal_trip(output_layout="portable")
            trip_path = trip_dir / "trip.json"
            trip_path.write_text(json.dumps(trip_raw, ensure_ascii=False, indent=2), encoding="utf-8")
            trip = schema_model.normalize_trip(trip_raw)

            draft_dir = trip_dir / "draft"
            draft_dir.mkdir(parents=True, exist_ok=True)
            prop_path = draft_dir / "proposal.html"
            imap_path = draft_dir / "interactive-map.html"
            prop_path.write_text("<!doctype html><html><body>p</body></html>", encoding="utf-8")
            imap_path.write_text("<!doctype html><html><body>m</body></html>", encoding="utf-8")
            final_dir = trip_dir / "final"
            final_dir.mkdir(parents=True, exist_ok=True)
            hb_path = final_dir / "handbook.html"
            hb_path.write_text("<!doctype html><html><body>v1</body></html>", encoding="utf-8")

            gate.record_draft_receipt(trip_dir, trip, {"proposal_html": prop_path, "interactive_map_html": imap_path}, draft_mode="html-only")
            gate.record_confirmation(trip_dir, trip, decision_note="r2")
            m_path = gate.record_build_manifest(
                trip_dir, trip, variant="full", files={"handbook_html": hb_path},
                render_params={"render_mode": "html-only", "draft_mode": "html-only"},
            )
            m_data = json.loads(m_path.read_text(encoding="utf-8"))
            v_payload = {
                "schema": 1, "kind": "verify_receipt", "ok": True, "trip_id": trip["trip_id"],
                "plan_digest": m_data["plan_digest"], "variant": "full", "verified_at": "2027-04-01T00:00:00+00:00",
                "html_rel": "final/handbook.html", "html_sha256": gate.file_sha256(hb_path),
                "manifest_rel": ".review/build-manifest-full.json", "manifest_sha256": gate.file_sha256(m_path),
                "manifest_matched": True, "source_matched": True,
                "source_data_digest": m_data["source"]["data_digest"], "source_raw_sha256": m_data["source"]["raw_sha256"],
                "summary": {
                    "failure_count": 0,
                    "check_codes": {code: "PASS" for code in gate.REQUIRED_VERIFY_CHECK_CODES},
                    "widths_tested": [360, 390, 412, 1440],
                    "tabs_tested": ["overview", "day-1", "map-view", "prep"],
                },
            }
            v_path = gate.verify_receipt_path(trip_dir, "full")
            v_path.write_text(json.dumps(v_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            # 1) Swapping handbook.html DURING verify-receipt-full.json read MUST be detected!
            orig_vpvr = gate.verify_persisted_verify_receipt
            swapped = {"done": False}

            def _swap_during_vr(*a, **kw):
                res = orig_vpvr(*a, **kw)
                if not swapped["done"]:
                    swapped["done"] = True
                    hb_path.write_text("<!doctype html><html><body>SWAPPED DURING VERIFY RECEIPT READ!</body></html>", encoding="utf-8")
                return res

            buf = io.StringIO()
            ns = __import__("argparse").Namespace(trip=str(trip_path), allow_cache=True, brief=True)
            with mock.patch.object(gate, "verify_persisted_verify_receipt", _swap_during_vr), mock.patch("sys.stdout", buf):
                cli_inspect.cmd_status(ns)
            st = json.loads(buf.getvalue())
            self.assertNotEqual(st["next_action"], "ready")
            self.assertFalse(st["verify"]["current"])

            # 2) cmd_init honors monkeypatched travel_cli.file_write_lock & atomic_write_text
            lock_hits = {"n": 0}
            write_hits = {"n": 0}
            orig_lock = travel_cli.file_write_lock
            orig_aw = travel_cli.atomic_write_text

            def _spy_lock(*a, **kw):
                lock_hits["n"] += 1
                return orig_lock(*a, **kw)

            def _spy_aw(*a, **kw):
                write_hits["n"] += 1
                return orig_aw(*a, **kw)

            slug = f"pt-r2-init-{trip_dir.name[-6:]}"
            init_ns = __import__("argparse").Namespace(
                slug=slug, template="minimal", lang="en", layout="portable", title="T", destination="Tokyo",
                region="overseas", days=1, allow_cache=True, apply=True, dry_run=False, brief=True,
            )
            init_out_dir = boundary.CACHE_ROOT / slug
            try:
                with (
                    mock.patch.object(travel_cli, "file_write_lock", _spy_lock),
                    mock.patch.object(travel_cli, "atomic_write_text", _spy_aw),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    rc_init = travel_cli.cmd_init(init_ns)
                self.assertEqual(rc_init, 0)
                self.assertEqual(lock_hits["n"], 1)
                self.assertEqual(write_hits["n"], 1)
            finally:
                shutil.rmtree(init_out_dir, ignore_errors=True)

            # 3) cmd_verify honors monkeypatched travel_cli.assert_trip_file & _resolve_handbook_html_path
            v_hits = {"trip": 0, "hb": 0}

            def _spy_atf(*a, **kw):
                v_hits["trip"] += 1
                return trip_path

            def _spy_rhb(*a, **kw):
                v_hits["hb"] += 1
                return trip_dir / "nonexistent-handbook.html"

            ver_ns = __import__("argparse").Namespace(trip=str(trip_path), html=None, allow_cache=True)
            with (
                mock.patch.object(travel_cli, "assert_trip_file", _spy_atf),
                mock.patch.object(travel_cli, "_resolve_handbook_html_path", _spy_rhb),
                mock.patch("sys.stderr", io.StringIO()),
            ):
                rc_v = travel_cli.cmd_verify(ver_ns)
            self.assertEqual(rc_v, 1)
            self.assertEqual(v_hits, {"trip": 1, "hb": 1})

            # 4) Standalone art loader stays original quality when HTML handbook uses compact
            art_file = trip_dir / "assets" / "cover.png"
            _make_sample_png(art_file, size=(1400, 900))
            orig_loader = schema_model.make_art_loader(trip_dir, allow_cache=True, media_quality="original", use_cache=False)
            cmp_loader = schema_model.make_art_loader(trip_dir, allow_cache=True, media_quality="compact", use_cache=False)
            orig_u = orig_loader({"art": "assets/cover.png"})
            cmp_u = cmp_loader({"art": "assets/cover.png"})
            self.assertTrue(orig_u.startswith("data:image/png;base64,"))
            self.assertTrue(cmp_u.startswith("data:image/webp;base64,"))
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)

    def test_round3_status_custom_out_exhausted_drift_and_nested_cli_attr_and_atlas_fallback(self) -> None:
        import artifact_manifest
        import cli_layout

        boundary.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        trip_dir = Path(tempfile.mkdtemp(prefix="pt-r3-all-", dir=str(boundary.CACHE_ROOT)))
        try:
            trip_raw = _minimal_trip(output_layout="portable")
            trip_path = trip_dir / "trip.json"
            trip_path.write_text(json.dumps(trip_raw, ensure_ascii=False, indent=2), encoding="utf-8")
            trip = schema_model.normalize_trip(trip_raw)

            draft_dir = trip_dir / "draft"
            draft_dir.mkdir(parents=True, exist_ok=True)
            prop_path = draft_dir / "proposal.html"
            imap_path = draft_dir / "interactive-map.html"
            prop_path.write_text("<!doctype html><html><body>p</body></html>", encoding="utf-8")
            imap_path.write_text("<!doctype html><html><body>m</body></html>", encoding="utf-8")

            # Custom --out release/handbook.html (NOT default final/)
            rel_dir = trip_dir / "release"
            rel_dir.mkdir(parents=True, exist_ok=True)
            hb_path = rel_dir / "handbook.html"
            hb_path.write_text("<!doctype html><html><body>custom out ok</body></html>", encoding="utf-8")

            gate.record_draft_receipt(trip_dir, trip, {"proposal_html": prop_path, "interactive_map_html": imap_path}, draft_mode="html-only")
            gate.record_confirmation(trip_dir, trip, decision_note="r3")
            m_path = gate.record_build_manifest(
                trip_dir, trip, variant="full", files={"handbook_html": hb_path},
                render_params={"render_mode": "html-only", "draft_mode": "html-only"},
            )
            m_data = json.loads(m_path.read_text(encoding="utf-8"))
            v_payload = {
                "schema": 1, "kind": "verify_receipt", "ok": True, "trip_id": trip["trip_id"],
                "plan_digest": m_data["plan_digest"], "variant": "full", "verified_at": "2027-04-01T00:00:00+00:00",
                "html_rel": "release/handbook.html", "html_sha256": gate.file_sha256(hb_path),
                "manifest_rel": ".review/build-manifest-full.json", "manifest_sha256": gate.file_sha256(m_path),
                "manifest_matched": True, "source_matched": True,
                "source_data_digest": m_data["source"]["data_digest"], "source_raw_sha256": m_data["source"]["raw_sha256"],
                "summary": {
                    "failure_count": 0,
                    "check_codes": {code: "PASS" for code in gate.REQUIRED_VERIFY_CHECK_CODES},
                    "widths_tested": [360, 390, 412, 1440],
                    "tabs_tested": ["overview", "day-1", "map-view", "prep"],
                },
            }
            gate.verify_receipt_path(trip_dir, "full").write_text(json.dumps(v_payload, ensure_ascii=False, indent=2), encoding="utf-8")

            # 1) Custom --out succeeds even if unused default final/ would fail BoundaryError, AND patched resolver called ONCE
            orig_atdo = boundary.assert_trip_dir_output

            def _reject_unused_final(p, *a, **kw):
                if "final" in Path(p).parts:
                    raise boundary.BoundaryError("unused default final dir is junction")
                return orig_atdo(p, *a, **kw)

            buf1 = io.StringIO()
            ns = __import__("argparse").Namespace(trip=str(trip_path), allow_cache=True, brief=True)
            with mock.patch.object(travel_cli, "assert_trip_dir_output", _reject_unused_final), mock.patch("sys.stdout", buf1):
                rc1 = cli_inspect.cmd_status(ns)
            self.assertEqual(rc1, 0)
            st1 = json.loads(buf1.getvalue())
            self.assertEqual(st1["next_action"], "ready")
            self.assertTrue(st1["verify"]["current"])

            res_calls = {"n": 0}
            orig_rhb = cli_layout._resolve_handbook_html_path

            def _count_rhb(*a, **kw):
                res_calls["n"] += 1
                return orig_rhb(*a, **kw)

            with mock.patch.object(travel_cli, "_resolve_handbook_html_path", _count_rhb), mock.patch("sys.stdout", io.StringIO()):
                cli_inspect.cmd_status(ns)
            self.assertEqual(res_calls["n"], 1)

            # 2) Continuous drift across all 3 snapshot attempts (first 2 same-content inode swaps, 3rd changes content)
            #    MUST invalidate final.current, html_matched, verify.current, upgradable_from_legacy & ready!
            orig_vpvr = gate.verify_persisted_verify_receipt
            orig_hb_content = hb_path.read_text(encoding="utf-8")
            bump_i = {"n": 0}

            def _always_drift(*a, **kw):
                res = orig_vpvr(*a, **kw)
                bump_i["n"] += 1
                tmp_swap = rel_dir / f".swap-{bump_i['n']}.html"
                body = orig_hb_content if bump_i["n"] < 3 else "<!doctype html><html><body>FINAL DRIFT CONTENT</body></html>"
                tmp_swap.write_text(body, encoding="utf-8")
                tmp_swap.replace(hb_path)
                return res

            buf2 = io.StringIO()
            with mock.patch.object(gate, "verify_persisted_verify_receipt", _always_drift), mock.patch("sys.stdout", buf2):
                cli_inspect.cmd_status(ns)
            st2 = json.loads(buf2.getvalue())
            self.assertNotEqual(st2["next_action"], "ready")
            self.assertFalse(st2["final"]["current"])
            self.assertFalse(st2["final"]["html_matched"])
            self.assertFalse(st2["draft"]["upgradable_from_legacy"])
            self.assertFalse(st2["verify"]["current"])
            self.assertEqual(st2["verify"]["reason"], "snapshot_drift")

            # 2b) Missing manifest with EXISTING default final/handbook.html resolves ONCE with handbook_exists=True and NO false snapshot_drift
            def_final = trip_dir / "final"
            def_final.mkdir(parents=True, exist_ok=True)
            def_hb = def_final / "handbook.html"
            def_hb.write_text("<!doctype html><html><body>default handbook present</body></html>", encoding="utf-8")
            m_backup = m_path.read_bytes()
            m_path.unlink()
            try:
                miss_calls = {"n": 0}

                def _count_miss_rhb(*a, **kw):
                    miss_calls["n"] += 1
                    return orig_rhb(*a, **kw)

                buf_miss = io.StringIO()
                with mock.patch.object(travel_cli, "_resolve_handbook_html_path", _count_miss_rhb), mock.patch("sys.stdout", buf_miss):
                    cli_inspect.cmd_status(ns)
                st_miss = json.loads(buf_miss.getvalue())
                self.assertEqual(miss_calls["n"], 1)
                self.assertTrue(st_miss["final"]["handbook_exists"])
                self.assertFalse(st_miss["final"]["manifest_present"])
                self.assertNotEqual(st_miss["verify"].get("reason"), "snapshot_drift")
            finally:
                m_path.write_bytes(m_backup)
                shutil.rmtree(def_final, ignore_errors=True)

            # 2c) cli_parser._resolve_workspace_path_args honors patched travel_cli.real_path & is_within
            import cli_parser
            import os as _os

            trip_pack_only = trip_dir / "only-in-trip.json"
            trip_pack_only.write_text("{}", encoding="utf-8")
            ws_rp_hits = {"n": 0}
            ws_iw_hits = {"n": 0}
            orig_rp = boundary.real_path

            def _spy_ws_rp(p):
                ws_rp_hits["n"] += 1
                return orig_rp(p)

            def _reject_ws_iw(_a, _b):
                ws_iw_hits["n"] += 1
                return False

            ws_ns = __import__("argparse").Namespace(trip=str(trip_path), pack="only-in-trip.json")
            with (
                mock.patch.dict(_os.environ, {"POCKETTRIP_HOME": str(boundary.RAW_PROJECT_ROOT)}),
                mock.patch.object(travel_cli, "real_path", _spy_ws_rp),
                mock.patch.object(travel_cli, "is_within", _reject_ws_iw),
            ):
                cli_parser._resolve_workspace_path_args(ws_ns)
            self.assertEqual(ws_rp_hits["n"], 2)
            self.assertEqual(ws_iw_hits["n"], 1)
            self.assertEqual(Path(ws_ns.pack), boundary.RAW_PROJECT_ROOT / "only-in-trip.json")

            # 2d) Historical v3 upgradable_from_legacy=True trip under 3 consecutive drifts after legacy check
            #     MUST clear upgradable_from_legacy, historical_verified, html_matched, verify.current and return run_draft!
            hist_dir = Path(tempfile.mkdtemp(prefix="pt-r6-hist-", dir=str(boundary.CACHE_ROOT)))
            try:
                hist_trip_path = hist_dir / "trip.json"
                hist_trip_path.write_text(json.dumps(trip_raw, ensure_ascii=False, indent=2), encoding="utf-8")
                hist_trip = schema_model.normalize_trip(trip_raw)
                v3_dig = gate.legacy_plan_digest_v3(hist_trip)
                v3_build_dig = gate.legacy_build_input_digest_v2(hist_trip)
                h_draft = hist_dir / "draft"
                h_draft.mkdir(parents=True, exist_ok=True)
                p_pdf = h_draft / "proposal.pdf"
                o_png = h_draft / "overview-map.png"
                i_html = h_draft / "interactive-map.html"
                p_pdf.write_bytes(b"%PDF-1.4 hist")
                o_png.write_bytes(b"\x89PNG\r\n\x1a\nhist")
                i_html.write_text("<!doctype html><html><body>imap</body></html>", encoding="utf-8")
                h_final = hist_dir / "final"
                h_final.mkdir(parents=True, exist_ok=True)
                h_hb = h_final / "handbook.html"
                h_hb_body = "<!doctype html><html><body>hist v3 handbook</body></html>"
                h_hb.write_text(h_hb_body, encoding="utf-8")
                h_rev = hist_dir / ".review"
                h_rev.mkdir(parents=True, exist_ok=True)
                gate.receipt_path(hist_dir, v3_dig).write_text(
                    json.dumps({
                        "schema": 3, "kind": "draft_receipt", "digest_version": gate.V3_DIGEST_VERSION,
                        "trip_id": hist_trip["trip_id"], "plan_digest": v3_dig,
                        "roles": {
                            "proposal_pdf": {"path": "draft/proposal.pdf", "sha256": gate.file_sha256(p_pdf)},
                            "overview_png": {"path": "draft/overview-map.png", "sha256": gate.file_sha256(o_png)},
                            "interactive_map_html": {"path": "draft/interactive-map.html", "sha256": gate.file_sha256(i_html)},
                        },
                        "options": [],
                        "confirmation": {"confirmed_at": "2027-03-01T00:00:00+00:00", "decision_note": "ok"},
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                src_fr = gate.freeze_source_digest(hist_trip_path)
                h_m_path = gate.build_manifest_path(hist_dir, "full")
                h_m_path.write_text(
                    json.dumps({
                        "schema": 1, "kind": "build_manifest", "variant": "full",
                        "digest_version": gate.V3_DIGEST_VERSION, "trip_id": hist_trip["trip_id"],
                        "plan_digest": v3_dig, "build_input_digest": v3_build_dig,
                        "source": src_fr,
                        "files": {
                            "handbook_html": {
                                "path": "final/handbook.html",
                                "sha256": gate.file_sha256(h_hb),
                                "bytes": h_hb.stat().st_size,
                            }
                        },
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                gate.verify_receipt_path(hist_dir, "full").write_text(
                    json.dumps({
                        "schema": 1, "kind": "verify_receipt", "ok": True,
                        "trip_id": hist_trip["trip_id"], "plan_digest": v3_dig, "variant": "full",
                        "verified_at": "2027-03-01T01:00:00+00:00",
                        "html_rel": "final/handbook.html", "html_sha256": gate.file_sha256(h_hb),
                        "manifest_rel": ".review/build-manifest-full.json", "manifest_sha256": gate.file_sha256(h_m_path),
                        "manifest_matched": True, "source_matched": True,
                        "source_data_digest": src_fr["data_digest"], "source_raw_sha256": src_fr["raw_sha256"],
                        "summary": {
                            "failure_count": 0,
                            "check_codes": {code: "PASS" for code in gate.V3_REQUIRED_VERIFY_CHECK_CODES},
                        },
                    }, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                h_ns = __import__("argparse").Namespace(trip=str(hist_trip_path), allow_cache=True, brief=True)
                # Baseline stable run confirms upgradable_from_legacy=True and historical_verified=True!
                h_buf0 = io.StringIO()
                with mock.patch("sys.stdout", h_buf0):
                    cli_inspect.cmd_status(h_ns)
                h_st0 = json.loads(h_buf0.getvalue())
                self.assertTrue(h_st0["draft"]["upgradable_from_legacy"])
                self.assertTrue(h_st0["historical_verified"])
                self.assertEqual(h_st0["next_action"], "ready")

                # Now simulate 3 consecutive drifts right after check_legacy_upgrade_eligibility
                orig_clue = gate.check_legacy_upgrade_eligibility
                h_calls = {"n": 0}

                def _hist_drift(*a, **kw):
                    res = orig_clue(*a, **kw)
                    h_calls["n"] += 1
                    tmp_s = h_final / f".hswap-{h_calls['n']}.html"
                    tmp_s.write_text(
                        h_hb_body if h_calls["n"] < 3 else "<!doctype html><html><body>MUTATED HIST V3</body></html>",
                        encoding="utf-8",
                    )
                    tmp_s.replace(h_hb)
                    return res

                h_buf1 = io.StringIO()
                with mock.patch.object(gate, "check_legacy_upgrade_eligibility", _hist_drift), mock.patch("sys.stdout", h_buf1):
                    cli_inspect.cmd_status(h_ns)
                h_st1 = json.loads(h_buf1.getvalue())
                self.assertEqual(h_calls["n"], 3)
                self.assertFalse(h_st1["draft"]["upgradable_from_legacy"])
                self.assertFalse(h_st1["historical_verified"])
                self.assertFalse(h_st1["final"]["html_matched"])
                self.assertFalse(h_st1["final"]["current"])
                self.assertFalse(h_st1["verify"]["current"])
                self.assertEqual(h_st1["verify"]["reason"], "snapshot_drift")
                self.assertEqual(h_st1["next_action"], "run_draft")
            finally:
                shutil.rmtree(hist_dir, ignore_errors=True)

            # 2e) cli_renderer.cmd_doctor honors patched travel_cli.PROJECT_ROOT & TRIPS_ROOT (and env.setdefault)
            fake_proj = trip_dir / "mock_proj"
            fake_trips = fake_proj / "trips"
            seen_envs: list[dict[str, str]] = []

            class _FakeProc:
                returncode = 0
                stdout = json.dumps({"ok": True})
                stderr = ""

            def _fake_sp_run(_cmd, **kw):
                seen_envs.append(dict(kw.get("env") or {}))
                return _FakeProc()

            clean_env = {k: v for k, v in _os.environ.items() if k != "POCKETTRIP_HOME"}
            doc_buf = io.StringIO()
            with (
                mock.patch.dict(_os.environ, clean_env, clear=True),
                mock.patch("cli_renderer.shutil.which", return_value="node"),
                mock.patch.object(travel_cli, "PROJECT_ROOT", fake_proj),
                mock.patch.object(travel_cli, "TRIPS_ROOT", fake_trips),
                mock.patch.object(travel_cli.subprocess, "run", _fake_sp_run),
                mock.patch("sys.stdout", doc_buf),
            ):
                travel_cli.cmd_doctor(__import__("argparse").Namespace(smoke=False))
            doc_rep = json.loads(doc_buf.getvalue())
            self.assertEqual(doc_rep["project_root"], str(fake_proj))
            self.assertEqual(doc_rep["trips_root"], str(fake_trips))
            self.assertEqual(len(seen_envs), 1)
            self.assertEqual(seen_envs[0].get("POCKETTRIP_HOME"), str(fake_proj))

            # 3) Nested _cli_attr patches in artifact_manifest & cli_layout (incl. real_path!)
            dummy = rel_dir / "old.png"
            dummy.write_bytes(b"pngdata")
            dummy_sha = gate.file_sha256(dummy)
            link_hits = {"n": 0}

            def _fake_is_link(_p):
                link_hits["n"] += 1
                return True

            with mock.patch.object(travel_cli, "_is_symlink_or_junction", _fake_is_link):
                removed = artifact_manifest._unlink_manifest_owned(
                    dummy, rel_dir, trip_dir=trip_dir, expected_rel="release/old.png",
                    expected_sha=dummy_sha, suffix=".png", allow_cache=True,
                )
            self.assertFalse(removed)
            self.assertEqual(link_hits["n"], 1)
            self.assertTrue(dummy.exists())

            rp_hits = {"n": 0}

            def _fail_real_path(_p):
                rp_hits["n"] += 1
                raise OSError("simulated real_path failure")

            with mock.patch.object(travel_cli, "real_path", _fail_real_path):
                removed_rp = artifact_manifest._unlink_manifest_owned(
                    dummy, rel_dir, trip_dir=trip_dir, expected_rel="release/old.png",
                    expected_sha=dummy_sha, suffix=".png", allow_cache=True,
                )
            self.assertFalse(removed_rp)
            self.assertEqual(rp_hits["n"], 1)
            self.assertTrue(dummy.exists())

            out_hits = {"n": 0}

            def _spy_atdo(p, *a, **kw):
                out_hits["n"] += 1
                return orig_atdo(p, *a, **kw)

            with mock.patch.object(travel_cli, "assert_trip_dir_output", _spy_atdo):
                cli_layout._resolve_handbook_html_path(trip_dir, explicit_html=hb_path, allow_cache=True)
            self.assertEqual(out_hits["n"], 1)

            priv_file = trip_dir / "private" / "pack.json"
            priv_file.parent.mkdir(parents=True, exist_ok=True)
            priv_file.write_text("{}", encoding="utf-8")
            priv_hits = {"n": 0}
            orig_api = boundary.assert_private_input

            def _spy_api(p, *a, **kw):
                priv_hits["n"] += 1
                return orig_api(p, *a, **kw)

            with mock.patch.object(travel_cli, "assert_private_input", _spy_api):
                cli_layout._resolve_trip_input("private/pack.json", trip_dir, allow_cache=True)
            self.assertEqual(priv_hits["n"], 1)

            # 4) Corrupt map PNG fallback matches missing-map hotspot coords & produces valid thumb from full PNG
            full_p = trip_dir / "full_1713.png"
            _make_sample_png(full_p, size=(1280, 1713))
            corrupt_m = trip_dir / "corrupt_map_1240.png"
            mbuf = io.BytesIO()
            Image.new("RGB", (1280, 1240), (50, 80, 70)).save(mbuf, format="PNG")
            corrupt_m.write_bytes(mbuf.getvalue()[:-32])

            day = trip["days"][0]
            day_stops = day["stops"]
            stop_by_id = {s["stop_id"]: (i, s) for i, s in enumerate(day_stops, 1)}
            for mq in ("original", "compact"):
                sh_missing, _ = handbook_atlas.build_day_posters_and_stage(
                    day, 1, "d1", day_stops, stop_by_id,
                    region="Japan", pal=trip["_palette"], art_fn=lambda _: "",
                    media=handbook_media._MediaStore(),
                    png_map={(1, 1): full_p}, map_png_map={},
                    xhs_rel_map={}, xhs_map_rel_map={}, trip_dir=trip_dir, lang="en", media_quality=mq,
                )
                sh_corrupt, _ = handbook_atlas.build_day_posters_and_stage(
                    day, 1, "d1", day_stops, stop_by_id,
                    region="Japan", pal=trip["_palette"], art_fn=lambda _: "",
                    media=handbook_media._MediaStore(),
                    png_map={(1, 1): full_p}, map_png_map={(1, 1): corrupt_m},
                    xhs_rel_map={}, xhs_map_rel_map={}, trip_dir=trip_dir, lang="en", media_quality=mq,
                )
                self.assertEqual(sh_corrupt[0]["legs"][0]["shapes"], sh_missing[0]["legs"][0]["shapes"])
                self.assertTrue(sh_corrupt[0]["thumb_media_id"])

            # 5) Multi-sheet mixed degradation (sheet 1 corrupt full + valid map, sheet 2 valid full + valid map) keeps full controls hidden initially
            valid_m1 = trip_dir / "valid_m1.png"
            valid_m2 = trip_dir / "valid_m2.png"
            _make_sample_png(valid_m1, size=(1280, 1240))
            _make_sample_png(valid_m2, size=(1280, 1240))
            corrupt_f1 = trip_dir / "corrupt_f1.png"
            corrupt_f1.write_bytes(mbuf.getvalue()[:-32])
            multi_trip = schema_model.normalize_trip(
                _minimal_trip(
                    days=[
                        {
                            "day_id": "d1", "date": "2027-04-10", "city": "Tokyo", "zone": "Asia/Tokyo",
                            "stops": [
                                {"stop_id": f"d1-s{i:02d}", "name": f"S{i}", "lat": 35.71 + i * 0.002, "lon": 139.79 + i * 0.002}
                                for i in range(1, 5)
                            ],
                            "atlas_pages": [
                                {"city": "Tokyo", "points": [{"name": "S1", "stop_id": "d1-s01"}, {"name": "S2", "stop_id": "d1-s02"}]},
                                {"city": "Yokohama", "points": [{"name": "S3", "stop_id": "d1-s03"}, {"name": "S4", "stop_id": "d1-s04"}]},
                            ],
                            "route_legs": [{"from": 1, "to": 2, "mode": "walk"}],
                        }
                    ]
                )
            )
            m_day = multi_trip["days"][0]
            m_stops = m_day["stops"]
            m_stop_by_id = {s["stop_id"]: (i, s) for i, s in enumerate(m_stops, 1)}
            m_sheets, stage_html = handbook_atlas.build_day_posters_and_stage(
                m_day, 1, "d1", m_stops, m_stop_by_id,
                region="Japan", pal=multi_trip["_palette"], art_fn=lambda _: "",
                media=handbook_media._MediaStore(),
                png_map={(1, 1): corrupt_f1, (1, 2): full_p},
                map_png_map={(1, 1): valid_m1, (1, 2): valid_m2},
                xhs_rel_map={}, xhs_map_rel_map={}, trip_dir=trip_dir, lang="en", media_quality="original",
            )
            self.assertEqual([s["has_full_poster"] for s in m_sheets], [False, True])
            self.assertIn('class="poster-ver-switch"', stage_html)
            self.assertIn('class="p-btn p-save"', stage_html)
            self.assertIn('class="hint-expand-btn"', stage_html)
            self.assertIn(" hidden>", stage_html)
        finally:
            shutil.rmtree(trip_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
