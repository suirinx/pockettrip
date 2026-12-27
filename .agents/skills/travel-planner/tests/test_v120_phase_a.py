"""Regression tests for Phase A (v1.2.0 / v5.3.0): URL leak/prose fixes, CLI trip-name shorthand, and audit fixes."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import boundary  # noqa: E402
import cli_parser  # noqa: E402
import handbook  # noqa: E402
import handbook_media  # noqa: E402
import home_pack  # noqa: E402
import schema_model  # noqa: E402
import time_calc  # noqa: E402
import validator  # noqa: E402
from PIL import Image  # noqa: E402


class PhaseAUrlAndSearchTests(unittest.TestCase):
    def test_unmatched_paren_in_continuing_query_never_leaks_tail(self) -> None:
        raw = "see https://example.org/a?next=abc)def&token=EXAMPLE then go"
        self.assertEqual(boundary.sanitize_public_text_urls(raw), "see https://example.org/a then go")
        self.assertEqual(handbook._clean_search_text(raw), "see then go")

        # Astra/Neon Phase A R1 regressions: continuing CJK query, quoted query value, and Markdown/paren links
        cjk_q = "https://example.org/reservation?q=[JR]東京&token=TEST5678"
        self.assertEqual(boundary.sanitize_public_text_urls(cjk_q), "")
        self.assertEqual(handbook._clean_search_text(cjk_q), "")

        cjk_paren_in_q = "https://example.org/reservation?q=[JR]東京(南口)&token=TEST5678"
        self.assertEqual(boundary.sanitize_public_text_urls(cjk_paren_in_q), "")
        self.assertEqual(handbook._clean_search_text(cjk_paren_in_q), "")

        cjk_nested_q = "https://example.org/reservation?q=Tokyo([JR]東京)&token=TEST5678"
        self.assertEqual(boundary.sanitize_public_text_urls(cjk_nested_q), "")
        self.assertEqual(handbook._clean_search_text(cjk_nested_q), "")

        cjk_paren_q = "https://example.org/reservation?q=abc)東京&token=TEST5678"
        self.assertEqual(boundary.sanitize_public_text_urls(cjk_paren_q), "")
        self.assertEqual(handbook._clean_search_text(cjk_paren_q), "")

        quoted_q = "https://example.org/reservation?token='TEST5678'"
        self.assertEqual(boundary.sanitize_public_text_urls(quoted_q), "")
        self.assertEqual(handbook._clean_search_text(quoted_q), "")

        md_pair = "[A](https://a.example/x?k=1),[B](https://b.example/y?k=2)"
        self.assertEqual(boundary.sanitize_public_text_urls(md_pair), "[A](https://a.example/x),[B](https://b.example/y)")

        paren_pair = "(https://a.example/x?k=1)/(https://b.example/y?k=2)"
        self.assertEqual(boundary.sanitize_public_text_urls(paren_pair), "(https://a.example/x)/(https://b.example/y)")

        md_colon = "[link](https://example.org/a?b=1):details"
        self.assertEqual(boundary.sanitize_public_text_urls(md_colon), "[link](https://example.org/a):details")

    def test_prose_after_balanced_bracket_or_quoted_label_preserved(self) -> None:
        cjk = "看https://example.org/walk?lang=en[map]后从西门进入"
        self.assertEqual(boundary.sanitize_public_text_urls(cjk), "看https://example.org/walk后从西门进入")
        self.assertEqual(handbook._clean_search_text(cjk), "看后从西门进入")

        quoted = "https://example.org/a?b=x'Gate-B' entrance"
        self.assertEqual(boundary.sanitize_public_text_urls(quoted), "https://example.org/a'Gate-B' entrance")
        self.assertEqual(handbook._clean_search_text(quoted), "'Gate-B' entrance")

    def test_url_only_search_title_falls_back_to_bare_host(self) -> None:
        trip = {
            "title": "Test",
            "lang": "en",
            "days": [
                {
                    "day_id": "d1",
                    "stops": [{"name": "https://example.org/reserve?token=SECRET123", "start": "09:00"}],
                }
            ],
        }
        idx = handbook._build_search_index(trip, trip["days"], [], [])
        self.assertEqual(len(idx), 1)
        self.assertEqual(idx[0]["title"], "example.org")
        self.assertIn("example.org", idx[0]["hay"])
        self.assertNotIn("SECRET123", idx[0]["hay"])
        self.assertNotIn("https://", idx[0]["title"])


class PhaseACliShorthandTests(unittest.TestCase):
    def test_shorthand_resolves_bare_name_and_dir_without_hijacking_explicit_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trip_file = root / "trips" / "2027-kyoto" / "trip.json"
            trip_file.parent.mkdir(parents=True)
            trip_file.write_text("{}", encoding="utf-8")

            import travel_cli

            parser = cli_parser.build_parser()
            with (
                mock.patch.object(cli_parser, "RAW_PROJECT_ROOT", root),
                mock.patch.object(travel_cli, "RAW_PROJECT_ROOT", root),
                mock.patch.dict("os.environ", {"POCKETTRIP_HOME": str(root)}),
            ):
                # 1. Bare trip name -> trips/<name>/trip.json
                ns_bare = parser.parse_args(["status", "2027-kyoto"])
                cli_parser._resolve_workspace_path_args(ns_bare)
                self.assertEqual(ns_bare.trip, trip_file)

                # 2. Directory path -> <dir>/trip.json
                ns_dir = parser.parse_args(["status", "trips/2027-kyoto"])
                cli_parser._resolve_workspace_path_args(ns_dir)
                self.assertEqual(ns_dir.trip, trip_file)

                # 3. Explicit ./2027-kyoto and 2027-kyoto/ MUST NOT silently pick trips/2027-kyoto/trip.json
                ns_dot = parser.parse_args(["status", "./2027-kyoto"])
                cli_parser._resolve_workspace_path_args(ns_dot)
                self.assertNotEqual(ns_dot.trip, trip_file)

                ns_slash = parser.parse_args(["status", "2027-kyoto/"])
                cli_parser._resolve_workspace_path_args(ns_slash)
                self.assertNotEqual(ns_slash.trip, trip_file)

                # 4. city-cards --archive supports shorthand too
                ns_cc = parser.parse_args(["city-cards", "--archive", "2027-kyoto"])
                cli_parser._resolve_workspace_path_args(ns_cc)
                self.assertEqual(ns_cc.archive, trip_file)

                # 5. Missing bare name stays unresolved (preserves boundary error path)
                ns_miss = parser.parse_args(["status", "no-such-trip"])
                cli_parser._resolve_workspace_path_args(ns_miss)
                self.assertEqual(ns_miss.trip, root / "no-such-trip")


class PhaseAAuditFixTests(unittest.TestCase):
    def test_browser_zone_label_resolves_iata_and_utc_offsets(self) -> None:
        self.assertEqual(time_calc.browser_zone_label("Asia/Tokyo"), "Asia/Tokyo")
        self.assertEqual(time_calc.browser_zone_label("HND"), "Asia/Tokyo")
        self.assertEqual(time_calc.browser_zone_label("UTC+09:00"), "Etc/GMT-9")
        self.assertEqual(time_calc.browser_zone_label("UTC-5"), "Etc/GMT+5")
        self.assertEqual(time_calc.browser_zone_label("UTC+05:30"), "+05:30")

    def test_local_palettes_case_insensitive_override_and_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / schema_model.LOCAL_PALETTES_FILENAME).write_text(
                json.dumps({
                    "default": "MYTOUR",
                    "palettes": {
                        "Editorial": {"accent": "#224466"},
                        "MyTour": {"accent": "#116633"},
                    },
                }),
                encoding="utf-8",
            )
            loaded = schema_model.load_palettes(workspace_root=root)
            self.assertEqual(loaded["default"], "MyTour")
            self.assertEqual(loaded["palettes"]["Editorial"]["accent"], "#224466")
            self.assertNotIn("editorial", loaded["palettes"])
            resolved = schema_model.resolve_palette({"theme": "editorial"}, workspace_root=root)
            self.assertEqual(resolved["accent"], "#224466")

    def test_validator_lazy_palette_load_when_theme_absent(self) -> None:
        trip = {
            "title": "No Theme Trip",
            "days": [{"day_id": "d1", "date": "2027-05-01", "stops": [{"name": "A", "lat": 35.0, "lon": 135.0}]}],
        }
        with mock.patch.object(schema_model, "load_palettes", side_effect=FileNotFoundError("missing")) as mock_load:
            with mock.patch.object(schema_model, "PROJECT_ROOT", Path(tempfile.gettempdir()) / "nonexistent-pt-root"):
                validator.validate_trip(trip)
        mock_load.assert_not_called()

    def test_home_pack_unmatched_flight_includes_source_row(self) -> None:
        trip = {
            "trip_id": "trp_test_row",
            "title": "Test",
            "flights": [{"flight_id": "flt_real", "flight_no": "NH1", "dep_iata": "HND", "arr_iata": "KIX", "dep_local": "2027-05-01 09:00"}],
            "days": [{"day_id": "d1", "stops": []}],
        }
        pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_test_row",
            "flown_flight_ids": ["UNKNOWN-99999"],
        }
        res = home_pack.parse_home_pack(pack, trip)
        unmatched = res["unmatched_entities"]["flown_flight_ids"]
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(unmatched[0]["source_row"], "flown_flight_ids[#1]")

    def test_poster_rgba_fallback_and_corrupt_stderr_warn_and_tall_webp_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rgba.png"
            Image.new("RGBA", (12, 10), (10, 20, 30, 128)).save(p, format="PNG")
            orig_save = Image.Image.save

            def fail_webp(self_im: Image.Image, fp: object, *a: object, format: str | None = None, **kw: object) -> None:
                if (format or "").upper() == "WEBP" or (a and str(a[0]).upper() == "WEBP"):
                    raise OSError("webp disabled")
                return orig_save(self_im, fp, *a, format=format, **kw)

            with mock.patch.object(Image.Image, "save", new=fail_webp):
                uri, w, h = handbook_media.poster_data_uri(p, use_cache=False, write_cache=False)
            self.assertTrue(uri.startswith("data:image/png;base64,"))
            self.assertEqual((w, h), (12, 10))
            import base64

            raw_png = base64.b64decode(uri.split(",", 1)[1])
            with Image.open(io.BytesIO(raw_png)) as out_im:
                self.assertEqual(out_im.mode, "RGBA")

            bad = Path(td) / "corrupt.png"
            bad.write_bytes(b"not-a-valid-image")
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                uri_bad, _, _ = handbook_media.poster_data_uri(bad, use_cache=False, write_cache=False)
            self.assertEqual(uri_bad, "")
            self.assertIn("[WARN]", err_buf.getvalue())

            # Tall image in balanced mode is capped to WebP limit <= 16383 instead of crashing.
            tall = Path(td) / "tall.png"
            Image.new("RGB", (8, 16500), (40, 80, 120)).save(tall, format="PNG")
            tall_uri = handbook_media.encode_art_data_uri(tall, media_quality="balanced", use_cache=False, write_cache=False)
            self.assertTrue(tall_uri.startswith("data:image/webp;base64,"))

    def test_icon_sprite_not_hijacked_by_title_literal(self) -> None:
        trip = {
            "title": "X __HB_ICON_SPRITE__ Y",
            "lang": "en",
            "days": [{"day_id": "d1", "date": "2027-05-01", "stops": [{"name": "Stop 1", "start": "09:00"}]}],
        }
        norm = schema_model.normalize_trip(trip)
        html = handbook.render_handbook(norm, {"trip_dir": None, "posters": {}, "shopping_poster": None})
        title_part = html.split("</title>", 1)[0]
        self.assertIn("__HB_ICON_SPRITE__", title_part)
        self.assertNotIn('id="hb-ic-', title_part)
        self.assertIn('id="hb-ic-', html.split("<body>", 1)[1])


if __name__ == "__main__":
    unittest.main()
