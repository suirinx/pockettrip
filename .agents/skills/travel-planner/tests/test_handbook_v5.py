"""v5.0 Offline Handbook (handbook.py / handbook_styles.py / maps.py / handbook_js/*.js / verify_handbook.cjs) tests."""
from __future__ import annotations

import base64
from datetime import date
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
TESTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import handbook  # noqa: E402
import maps  # noqa: E402


def _make_png(path: Path, color: tuple[int, int, int] = (30, 120, 90), size: tuple[int, int] = (120, 90)) -> Path:
    im = Image.new("RGB", size, color)
    im.save(path, "PNG")
    return path


def _make_webp_uri(color: tuple[int, int, int] = (30, 120, 90), size: tuple[int, int] = (80, 60)) -> str:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "WEBP", quality=80)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _base_trip() -> dict:
    return {
        "trip_id": "trp_v5test01",
        "legacy_trip_ids": ["t-0123456789"],
        "data_revision": 4,
        "title": "东京 v5 样板测试",
        "subtitle": "跨页热区 + 排队余量 + 出口卡 + 通票 + 随身称重",
        "destination": "东京",
        "region": "Japan",
        "budget": {"currency": "CNY", "range": "2000-3000"},
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "zone": "Asia/Tokyo",
                "city": "东京 · 新宿与涉谷",
                "title": "第一天很长的副标题用来验证手机端总览卡片不会撑宽溢出导致英雄卡片被挤压成窄列",
                "stops": [
                    {
                        "stop_id": "d1-s01",
                        "name": "新宿御苑",
                        "local": "新宿御苑",
                        "start": "09:00",
                        "end": "10:00",
                        "lat": 35.6852,
                        "lon": 139.7100,
                        "status": "必去",
                    },
                    {
                        "stop_id": "d1-s02",
                        "name": "涩谷展望台",
                        "local": "SHIBUYA SKY",
                        "start": "10:30",
                        "end": "11:30",
                        "lat": 35.6584,
                        "lon": 139.7022,
                        "status": "已预约",
                        "queue_service_min": 20,
                    },
                    {
                        "stop_id": "d1-s03",
                        "name": "明治神宫",
                        "local": "明治神宮",
                        "start": "12:30",
                        "end": "13:30",
                        "lat": 35.6764,
                        "lon": 139.6993,
                        "optional": True,
                    },
                    {
                        "stop_id": "d1-s04",
                        "name": "浅草寺",
                        "local": "浅草寺",
                        "start": "15:00",
                        "end": "16:30",
                        "lat": 35.7148,
                        "lon": 139.7967,
                        "status": "已预约",
                        "booking_ids": ["bk-sensoji"],
                    },
                ],
                "meals": [
                    {
                        "meal_id": "d1-m01",
                        "meal": "午餐",
                        "time": "11:35–12:25",
                        "area": "涩谷站",
                        "after_stop": "d1-s02",
                        "picks": [
                            {"cand_id": "c01", "name": "一兰拉面", "local": "一蘭 渋谷", "price": "¥1200", "lat": 35.6610, "lon": 139.7010},
                            {"cand_id": "c02", "name": "美登利寿司", "local": "梅丘寿司の美登利", "price": "¥2200", "lat": 35.6580, "lon": 139.6990},
                        ],
                    }
                ],
                "atlas_pages": [
                    {
                        "city": "新宿·涩谷",
                        "points": [
                            {"source_stop": 1, "name": "新宿御苑", "lat": 35.6852, "lon": 139.7100, "x": 300, "y": 400},
                            {"source_stop": 2, "name": "涩谷展望台", "lat": 35.6584, "lon": 139.7022, "x": 700, "y": 600},
                        ],
                    },
                    {
                        "city": "明治·浅草",
                        "points": [
                            {"source_stop": 3, "name": "明治神宫", "lat": 35.6764, "lon": 139.6993, "x": 320, "y": 420},
                            {"source_stop": 4, "name": "浅草寺", "lat": 35.7148, "lon": 139.7967, "x": 820, "y": 540},
                        ],
                    },
                ],
                "route_legs": [
                    {
                        "leg_id": "l01",
                        "from": 1,
                        "to": 2,
                        "mode": "metro",
                        "line": "副都心线",
                        "duration": "15分钟",
                        "duration_min": 15,
                        "fare_minor": 210,
                        "currency": "JPY",
                    },
                    {
                        "leg_id": "l02",
                        "from": 2,
                        "to": 3,
                        "mode": "walk",
                        "duration": "18分钟",
                        "duration_min": 18,
                        "fare_minor": 0,
                        "currency": "JPY",
                    },
                    {
                        "leg_id": "l03",
                        "from": 3,
                        "to": 4,
                        "mode": "metro",
                        "line": "银座线",
                        "duration": "32分钟",
                        "duration_min": 32,
                        "fare_minor": 250,
                        "currency": "JPY",
                        "exit_card": {
                            "exit_local": "1番出口（雷門方面）",
                            "landmark": "出闸直走看到红色雷门灯笼",
                            "rejoin": "走错出口请返回银座线浅草站中央检票口",
                        },
                    },
                ],
            }
        ],
        "bookings": [
            {
                "booking_id": "bk-sensoji",
                "name": "浅草文化体验",
                "requirement": "已预约",
                "when": "2027-04-10 15:00",
                "status": "booked",
                "url": "https://example.jp/book/sensoji?token=SECRET_PNR_XYZ999&user=abc",
            }
        ],
    }


class TestHandbookV5(unittest.TestCase):
    def test_node_js_unit_tests(self):
        proc = subprocess.run(
            ["node", "--test", str(TESTS_DIR / "test_handbook_js.cjs")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)

    def test_multi_tel_and_ambiguous_static(self):
        self.assertEqual(handbook._split_tel_candidates("110 / 119"), [("110", "tel:110"), ("119", "tel:119")])
        self.assertEqual(handbook._tel_href("110 / 119"), "")
        self.assertEqual(handbook._tel_href("03-1234-5678 转 102"), "")
        self.assertEqual(handbook._split_tel_candidates("03-1234-5678 ext. 201"), [])
        self.assertEqual(handbook._tel_href("+81-3-6450-2195"), "tel:+81364502195")

        trip = _base_trip()
        trip["destination_brief"] = {
            "visa_rule": "电子签",
            "valid_until": "2027-01-01",
            "emergency_numbers": [
                {"label": "报警/急救", "number": "110 / 119"},
                {"label": "旅游热线", "number": "03-1234-5678 转 102"},
            ],
            "source": "https://www.jnto.go.jp/info?secret=SECRET_PNR_XYZ999",
        }
        html = handbook.render_handbook(trip, {"art": lambda _: ""}, as_of=date(2026, 12, 1))
        self.assertIn('href="tel:110"', html)
        self.assertIn('href="tel:119"', html)
        self.assertNotIn("tel:110119", html)
        self.assertIn("brief-tel-pill is-static", html)
        self.assertNotIn("tel:0312345678102", html)
        self.assertIn('data-valid-until="2027-01-01"', html)
        self.assertNotIn("SECRET_PNR_XYZ999", html)

    def test_privacy_zero_query_leakage_and_minimal_trip_data(self):
        sentinel = "SECRET_PNR_XYZ999"
        trip = _base_trip()
        trip["flights"] = [
            {
                "flight_id": "flt-out",
                "flight_no": "NH920",
                "carrier": "ANA",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "dep_local": "2027-04-10T08:00:00+08:00",
                "arr_local": "2027-04-10T11:30:00+09:00",
                "official_manage_url": f"https://www.ana.co.jp/manage?pnr={sentinel}&last=ZHANG",
                "baggage": {"cabin_kg": 10},
            }
        ]
        trip["stays"] = [
            {
                "stay_id": "st-1",
                "name": "浅草示范旅馆",
                "url": f"https://hotel.example.jp/res?conf={sentinel}",
            }
        ]
        trip["days"][0]["stay_id"] = "st-1"
        trip["days"][0]["stops"][0]["place_url"] = f"https://www.google.com/maps/place/Shinjuku?query=Shinjuku&token={sentinel}"
        trip["days"][0]["stops"][1]["place_url"] = f"https://example.jp/spot/sky?secret={sentinel}"
        trip["tax_fx_rules"] = {
            "base_currency": "CNY",
            "local_currency": "JPY",
            "fx_rate": "0.048",
            "source": f"https://www.nta.go.jp/tax?pnr={sentinel}",
        }
        trip["sources"] = [
            {"title": "官方公告", "url": f"https://gov.example.jp/notice?sid={sentinel}"}
        ]
        html = handbook.render_handbook(trip, {"art": lambda _: ""}, as_of=date(2026, 12, 1))
        self.assertNotIn(sentinel, html)
        self.assertNotIn("official_manage_url", html)
        app = json.loads(html.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertNotIn(sentinel, json.dumps(app, ensure_ascii=False))
        # Compliant nav query param preserved on Google Maps place_url while token stripped
        self.assertIn("query=Shinjuku", app["imap"]["days"][0]["stops"][0]["nav"]["primary_url"])
        td = json.loads(html.split('<script id="trip-data" type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(list(td.keys()), ["search_index"])
        # Single app-data parse
        self.assertEqual(html.count('getElementById("app-data")'), 1)

    def test_media_dedupe_and_svg_standalone_compat(self):
        shared_uri = _make_webp_uri((20, 110, 80))
        trip = _base_trip()
        trip["art"] = "shared"
        trip["overview_basemap"] = {"art": "shared", "bounds": [139.68, 35.64, 139.82, 35.73]}
        trip["shopping"] = [
            {
                "area": "药妆",
                "items": [
                    {"item_id": "sh-1", "name": "眼药水", "art": "shared"},
                    {"item_id": "sh-2", "name": "护手霜", "art": "shared"},
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as td:
            p_full = _make_png(Path(td) / "d1.png", (40, 100, 90))
            p_shop = _make_png(Path(td) / "shop.png", (180, 90, 70))
            html = handbook.render_handbook(
                trip,
                {"art": lambda _: shared_uri},
                png_map={(1, 1): p_full, (1, 2): p_full},
                map_png_map={(1, 1): p_full, (1, 2): p_full},
                shopping_png=p_shop,
            )
            uris = re.findall(r"data:image/(?:webp|png|jpeg);base64,[A-Za-z0-9+/=]+", html)
            self.assertEqual(len(uris), len(set(uris)), "Every identical raster data URI must be stored only once")
            app = json.loads(html.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0])
            self.assertIn("media", app)
            self.assertIn(shared_uri, app["media"].values())
            self.assertIn("data-media-href=", html)
            self.assertIn("data-media-id=", html)

        # Standalone maps.route_map without media_register keeps inline href unchanged
        standalone_svg = maps.route_map(
            [dict(trip["days"][0], _overview_day=1)],
            basemap_art=trip["overview_basemap"],
            art_fn=lambda _: shared_uri,
        )
        self.assertIn(f'href="{shared_uri}"', standalone_svg)
        self.assertNotIn("data-media-id=", standalone_svg)

    def test_cross_page_hotspot_stop_id_and_ondemand_components(self):
        trip_plain = _base_trip()
        del trip_plain["days"][0]["stops"][1]["queue_service_min"]
        del trip_plain["days"][0]["route_legs"][2]["exit_card"]
        html_plain = handbook.render_handbook(trip_plain, {"art": lambda _: ""})
        body_plain = html_plain.split("<body>", 1)[1].split('<script id="trip-data"', 1)[0]
        self.assertNotIn("data-nu-queue=", body_plain)
        self.assertNotIn("data-pass-breakeven=", body_plain)
        self.assertNotIn('id="shop-luggage-bar"', body_plain)

        # Full-feature trip with all 4 on-demand components + cross-page sheet 2
        trip = _base_trip()
        trip["flights"] = [
            {"flight_id": "flt-out", "flight_no": "NH920", "carrier": "ANA", "dep_iata": "PVG", "arr_iata": "HND", "baggage": {"cabin_kg": 10}},
            {"flight_id": "flt-ret", "flight_no": "MM899", "carrier": "Peach", "dep_iata": "HND", "arr_iata": "PVG", "baggage": {"cabin_kg": 7}},
        ]
        trip["transit_passes"] = [
            {
                "pass_id": "metro24",
                "name": "东京地铁24小时券",
                "price_minor": 400,
                "currency": "JPY",
                "valid_from": "2027-04-10T08:00:00+09:00",
                "valid_until": "2027-04-11T08:00:00+09:00",
                "covered_legs": [
                    {"day_id": "d1", "leg_id": "l01"},
                    {"day_id": "d1", "leg_id": "l03"},
                ],
            }
        ]
        trip["shopping_meta"] = {"return_flight_id": "flt-ret"}
        trip["shopping"] = [
            {
                "area": "伴手礼",
                "items": [
                    {"item_id": "sh-01", "name": "点心礼盒", "price": "¥1500", "weight_g": 450, "art": "prod"},
                    {"item_id": "sh-02", "name": "限定挂件", "price": "¥800"},
                ],
            }
        ]
        trip["destination_brief"] = {
            "visa_rule": "电子签",
            "valid_until": "2027-01-01",
            "emergency_numbers": [{"label": "报警/急救", "number": "110 / 119"}],
        }

        prod_uri = _make_webp_uri((210, 90, 70))
        with tempfile.TemporaryDirectory() as td:
            p1 = _make_png(Path(td) / "p1.png", (30, 120, 90))
            p2 = _make_png(Path(td) / "p2.png", (90, 60, 140))
            html = handbook.render_handbook(
                trip,
                {"art": lambda obj: prod_uri if (isinstance(obj, dict) and obj.get("art") == "prod") else ""},
                png_map={(1, 1): p1, (1, 2): p2},
                map_png_map={(1, 1): p1, (1, 2): p2},
                as_of=date(2026, 12, 1),
            )
            app = json.loads(html.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0])
            # Sheet 2 leg (3 -> 4) MUST point to d1-s04 (浅草寺 35.7148,139.7967), NOT stop #2 (涩谷展望台)!
            sh2_legs = app["posters"]["day-1"][1]["legs"]
            self.assertEqual(len(sh2_legs), 1)
            self.assertEqual(sh2_legs[0]["to_stop_id"], "d1-s04")
            self.assertEqual(sh2_legs[0]["to_day_index"], 4)
            self.assertIn("35.7148", sh2_legs[0]["to_from_me_url"])
            self.assertNotIn("35.6584", sh2_legs[0]["to_from_me_url"])
            self.assertIn("exit_card", sh2_legs[0])
            self.assertEqual(sh2_legs[0]["exit_card"]["exit_local"], "1番出口（雷門方面）")
            # Luggage uses return_flight_id -> 7kg (NOT 10kg)
            self.assertEqual(app["luggage"]["default_cabin_kg"], 7)
            self.assertIn('id="shop-luggage-bar"', html)
            self.assertIn('data-pass-breakeven="1"', html)
            self.assertIn('data-nu-queue="day-1"', html)

            # Run full offline Playwright verify_handbook.cjs on this synthetic full-feature HTML!
            out_html = Path(td) / "full_v5.html"
            out_html.write_text(html, encoding="utf-8", newline="\n")
            vproc = subprocess.run(
                ["node", str(SCRIPTS_DIR / "verify_handbook.cjs"), str(out_html)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(vproc.returncode, 0, msg=vproc.stdout + "\n" + vproc.stderr)
            vdata = json.loads(vproc.stdout)
            self.assertTrue(vdata["ok"], msg=vdata.get("failures"))
            self.assertEqual(vdata["checks"]["viewportSweep"]["widthsTested"], [360, 390, 412, 1440])
            self.assertEqual(vdata["checks"]["viewportSweep"]["passed"], vdata["checks"]["viewportSweep"]["total"])
            self.assertEqual(vdata["checks"]["viewportSweep"]["tabCount"], len(vdata["checks"]["viewportSweep"]["tabIds"]))
            self.assertEqual(vdata["checks"]["verifyTiming"]["htmlLoadCount"], 4)
            self.assertEqual(vdata["checks"]["navFromCurrentLocation"]["badHotspotTarget"], [])
            self.assertEqual(vdata["checks"]["navFromCurrentLocation"]["badHotspotCoords"], [])
            self.assertGreater(vdata["checks"]["navFromCurrentLocation"]["hotspotCoordChecked"], 0)
            self.assertTrue(vdata["checks"]["v5PrivacyAndComponents"]["hasLuggageBar"])
            self.assertTrue(vdata["checks"]["v5PrivacyAndComponents"]["hasPassFold"])
            self.assertTrue(vdata["checks"]["v5PrivacyAndComponents"]["hasQueuePill"])
            self.assertEqual(vdata["checks"]["optionalSkipStop"]["exportedState"], "skipped")
            self.assertFalse(vdata["checks"]["optionalSkipStop"]["hasVisitedAt"])

    def test_p0_b_multipage_unresolvable_raises_and_verify_catches_coord_mismatch(self):
        # Astra P0-B counterexample: page 2 point 2 deletes source_stop & to_stop_id and uses alias name "D alias"
        trip = _base_trip()
        trip["days"][0]["atlas_pages"][1]["points"][1] = {
            "name": "浅草寺 alias",
            "lat": 35.7148,
            "lon": 139.7967,
            "x": 820,
            "y": 540,
        }
        trip["days"][0]["route_legs"] = []
        with tempfile.TemporaryDirectory() as td:
            p1 = _make_png(Path(td) / "p1.png", (30, 120, 90))
            p2 = _make_png(Path(td) / "p2.png", (90, 60, 140))
            with self.assertRaises(ValueError):
                handbook.render_handbook(
                    trip,
                    {"art": lambda _: ""},
                    png_map={(1, 1): p1, (1, 2): p2},
                )

        # Tamper test: valid multi-page HTML whose hotspot nav URL is mutated to stop #2 coords -> verify MUST fail badHotspotCoords!
        trip_ok = _base_trip()
        with tempfile.TemporaryDirectory() as td:
            p1 = _make_png(Path(td) / "p1.png", (30, 120, 90))
            p2 = _make_png(Path(td) / "p2.png", (90, 60, 140))
            html = handbook.render_handbook(
                trip_ok,
                {"art": lambda _: ""},
                png_map={(1, 1): p1, (1, 2): p2},
            )
            # Mutate the destination coords inside sh2's to_from_me_url from 35.7148,139.7967 -> 35.6584,139.7022 (stop B)
            m_app = html.split('<script id="app-data" type="application/json">', 1)
            app_json, tail = m_app[1].split("</script>", 1)
            app = json.loads(app_json)
            leg = app["posters"]["day-1"][1]["legs"][0]
            self.assertAlmostEqual(leg["target_lat"], 35.7148, places=4)
            self.assertAlmostEqual(leg["target_lon"], 139.7967, places=4)
            leg["to_from_me_url"] = leg["to_from_me_url"].replace("35.714800", "35.658400").replace("139.796700", "139.702200")
            tampered_html = m_app[0] + '<script id="app-data" type="application/json">' + json.dumps(app, ensure_ascii=False) + "</script>" + tail
            out_html = Path(td) / "tampered_coords.html"
            out_html.write_text(tampered_html, encoding="utf-8", newline="\n")
            vproc = subprocess.run(
                ["node", str(SCRIPTS_DIR / "verify_handbook.cjs"), str(out_html)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(vproc.returncode, 0)
            vdata = json.loads(vproc.stdout)
            self.assertFalse(vdata["ok"])
            self.assertTrue(vdata["checks"]["navFromCurrentLocation"]["badHotspotCoords"])

    def test_p0_e_rejected_private_url_never_echoed_and_verify_redacts_raw_url(self):
        # Astra P0-E counterexamples: destination_brief.source private URL & place_url /order/view/ABCDEF.pdf
        trip = _base_trip()
        trip["destination_brief"] = {
            "visa_rule": "免签或电子签，切勿泄漏 https://booking.example.jp/order/view/ABCDEF.pdf 订单链接",
            "valid_until": "2027-01-01",
            "source": "https://airline.example.jp/manage/ABCDEF?pnr=SECRET_PNR_999",
        }
        trip["days"][0]["stops"][0]["place_url"] = "https://hotel.example.jp/order/view/ABCDEF.pdf"
        html = handbook.render_handbook(trip, {"art": lambda _: ""}, as_of=date(2026, 12, 1))
        self.assertNotIn("ABCDEF.pdf", html)
        self.assertNotIn("SECRET_PNR_999", html)
        self.assertNotIn("airline.example.jp/manage", html)
        self.assertNotIn("booking.example.jp/order", html)

        # Adversarial verify_handbook.cjs check: inject raw private URL in visible body text -> MUST fail AND redact raw token!
        sentinel_tok = "TOPSECRET_ORDER_TOKEN_777"
        injected = html.replace(
            "免签或电子签",
            f"免签或电子签 https://leak-host.example.jp/order/view/{sentinel_tok}.pdf",
        )
        with tempfile.TemporaryDirectory() as td:
            out_html = Path(td) / "leaked_body.html"
            out_html.write_text(injected, encoding="utf-8", newline="\n")
            vproc = subprocess.run(
                ["node", str(SCRIPTS_DIR / "verify_handbook.cjs"), str(out_html)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(vproc.returncode, 0)
            self.assertNotIn(sentinel_tok, vproc.stdout, "P2 redaction: raw offending URL/token must NOT appear in logs!")
            vdata = json.loads(vproc.stdout)
            self.assertFalse(vdata["ok"])
            self.assertTrue(any("leak-host.example.jp" in x for x in vdata["checks"]["v5PrivacyAndComponents"]["badQueryLinks"]))

    def test_p1_meal_candidate_id_collision_avoided(self):
        trip = _base_trip()
        trip["days"][0]["meals"] = [
            {
                "meal_id": "lunch",
                "meal": "午餐",
                "time": "12:00–13:00",
                "area": "新宿",
                "picks": [
                    {"cand_id": "lunch-c02", "name": "第一家显式c02", "lat": 35.690, "lon": 139.700},
                    {"name": "第二家缺ID", "lat": 35.691, "lon": 139.701},
                    {"name": "第三家缺ID", "lat": 35.692, "lon": 139.702},
                ],
            }
        ]
        html = handbook.render_handbook(trip, {"art": lambda _: ""})
        body = html.split("<body>", 1)[1].split('<script id="trip-data"', 1)[0]
        cand_ids = re.findall(r'data-cand-id="([^"]+)"', body)
        self.assertEqual(cand_ids, ["lunch-c02", "lunch-c03", "lunch-c04"])
        self.assertEqual(len(cand_ids), len(set(cand_ids)))

    def test_webp_encode_cache_byte_identical_and_disabled_when_none(self):
        import hashlib
        import shutil
        import boundary
        import handbook_media

        trip = _base_trip()
        scratch_dir = boundary.CACHE_ROOT / "_unittest_webp_cache_v501"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir, ignore_errors=True)
        try:
            scratch_dir.mkdir(parents=True, exist_ok=True)
            p1 = _make_png(scratch_dir / "p1.png", (30, 120, 90), size=(240, 180))
            p2 = _make_png(scratch_dir / "p2.png", (90, 60, 140), size=(240, 180))

            # Render with trip_dir=None (cache disabled)
            html_nocache = handbook.render_handbook(
                trip, {"art": lambda _: ""}, png_map={(1, 1): p1, (1, 2): p2}, trip_dir=None
            )
            # 1st render with workspace scratch trip_dir (cold cache -> populates .render-cache/webp/)
            html_cold = handbook.render_handbook(
                trip,
                {"art": lambda _: "", "trip_dir": scratch_dir, "allow_cache": True},
                png_map={(1, 1): p1, (1, 2): p2},
            )
            webp_files = list((scratch_dir / ".render-cache" / "webp").glob("*.webp"))
            self.assertGreaterEqual(len(webp_files), 4)  # 2 full + 2 thumb

            # 2nd render (warm cache hit -> MUST be byte-identical to cold & no-cache!)
            html_warm = handbook.render_handbook(
                trip,
                {"art": lambda _: "", "trip_dir": scratch_dir, "allow_cache": True},
                png_map={(1, 1): p1, (1, 2): p2},
            )
            self.assertEqual(
                hashlib.sha256(html_nocache.encode("utf-8")).hexdigest(),
                hashlib.sha256(html_cold.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(
                hashlib.sha256(html_cold.encode("utf-8")).hexdigest(),
                hashlib.sha256(html_warm.encode("utf-8")).hexdigest(),
            )
            self.assertIsNone(handbook_media.resolve_webp_cache_dir(None))
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_microfeatures_skip_stop_and_rescue_card(self):
        # 1) Optional stop with bypass_legs vs without bypass_legs
        trip = _base_trip()
        trip["days"][0]["bypass_legs"] = [
            {"leg_id": "b01", "from": "d1-s02", "to": "d1-s04", "mode": "metro", "duration_min": [20, 25], "buffer_min": 5}
        ]
        trip["stays"] = [
            {
                "id": "st-main",
                "name": "浅草酒店",
                "local": "浅草ホテル · Asakusa Hotel（東京都台東区浅草1-1-1）",
                "location": "台东区浅草 1-1-1",
                "check_in_until": "23:30",
            }
        ]
        trip["days"][0]["stay_id"] = "st-main"
        trip["flights"] = [
            {
                "flight_id": "flt-ret",
                "flight_no": "NH920",
                "dep_iata": "HND",
                "arr_iata": "PVG",
                "dep_terminal": "T3",
                "dep_local": "2027-04-10T22:30+09:00",
            }
        ]
        html = handbook.render_handbook(trip, {"art": lambda _: ""})
        body = html.split("<body>", 1)[1].split('<script id="trip-data"', 1)[0]
        # Only 1 optional stop (d1-s03) -> exactly 1 skip button!
        self.assertEqual(body.count('class="stop-skip-btn"'), 1)
        app = json.loads(html.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0])
        bp = app["bypass"]["d1:stop:d1-s03"]
        self.assertTrue(bp["has_bridge"])
        self.assertIn("约省", bp["saved_text"])
        # Rescue button & modal rendered with big local address + HND T3 + from_me_url
        self.assertIn('id="btn-open-rescue"', body)
        self.assertIn('id="rescue-modal"', body)
        self.assertIn("浅草ホテル", body)
        self.assertIn("HND T3", body)

        # 2) Trip with NO stays/hotels/flights/airport stops renders NO rescue button
        plain = _base_trip()
        html_no_rescue = handbook.render_handbook(plain, {"art": lambda _: ""})
        body_nr = html_no_rescue.split("<body>", 1)[1].split('<script id="trip-data"', 1)[0]
        self.assertNotIn('id="btn-open-rescue"', body_nr)
        self.assertNotIn('id="rescue-modal"', body_nr)

    def test_p0_h_airport_rescue_never_binds_sightseeing_subtitle_or_swapped_flights(self):
        import handbook_prep

        # Counterexample 1a: Sensoji stop with subtitle mentioning Haneda T3, NO flights -> MUST NOT invent airport card!
        trip1 = _base_trip()
        trip1["days"][0]["stops"][-1]["subtitle"] = "游览结束后前往羽田机场 T3"
        r1 = handbook_prep.build_rescue_data(trip1, "Japan")
        self.assertIsNone(r1["airport"])

        # Counterexample 1b: same Sensoji stop WITH real HND T3 -> PVG flight -> MUST point to verified HND coords, NEVER Sensoji (35.7148)!
        trip2 = _base_trip()
        trip2["days"][0]["stops"][-1]["subtitle"] = "游览结束后前往羽田机场 T3"
        trip2["flights"] = [
            {
                "flight_id": "flt-ret",
                "flight_no": "MU540",
                "dep_iata": "HND",
                "arr_iata": "PVG",
                "dep_terminal": "T3",
                "dep_local": "2027-04-13T17:30+09:00",
            },
            {
                "flight_id": "flt-out",
                "flight_no": "MU523",
                "dep_iata": "PVG",
                "arr_iata": "HND",
                "arr_terminal": "T3",
                "dep_local": "2027-04-09T20:00+08:00",
            },
        ]
        # Swapped flights[] order without return_flight_id -> picks latest dep_local (flt-ret MU540 HND->PVG)!
        r2 = handbook_prep.build_rescue_data(trip2, "Japan")
        air2 = r2["airport"]
        self.assertIsNotNone(air2)
        self.assertIn("MU540", air2["flight_summary"])
        self.assertNotIn("浅草寺", air2["name"])
        self.assertNotIn("浅草寺", air2["local"])
        self.assertIn("35.5494", air2["from_me_url"])
        self.assertNotIn("35.7148", air2["from_me_url"])

        # Explicit shopping_meta.return_flight_id takes priority even when flights[] order is swapped
        trip2["shopping_meta"] = {"return_flight_id": "flt-ret"}
        r2b = handbook_prep.build_rescue_data(trip2, "Japan")
        self.assertIn("MU540", r2b["airport"]["flight_summary"])

        # Counterexample 3: unknown airport code ZZZ with no verified coords -> keeps flight text, HIDES nav button!
        trip3 = _base_trip()
        trip3["flights"] = [
            {
                "flight_id": "flt-unk",
                "flight_no": "XX999",
                "dep_iata": "ZZZ",
                "arr_iata": "PVG",
                "dep_terminal": "T1",
                "dep_local": "2027-04-13T17:30+09:00",
            }
        ]
        r3 = handbook_prep.build_rescue_data(trip3, "Japan")
        self.assertEqual(r3["airport"]["from_me_url"], "")
        dlg3 = handbook_prep.render_rescue_dialog(r3)
        self.assertIn("XX999", dlg3)
        self.assertNotIn('id="rescue-airport-nav"', dlg3)

    def test_p0_e_interactive_map_and_posters_scrub_urls_and_order_numbers(self):
        import atlas_data
        import interactive_map
        import shopping_poster
        import xhs_poster

        trip = _base_trip()
        secret_url = "https://ota.example/order/view/ABCDEF.pdf?token=MARKER7"
        secret_order = "订单编号：998875544112"
        trip["days"][0]["stops"][0]["action"] = f"凭票入场 {secret_url} {secret_order} 门票 ¥1,200"
        trip["days"][0]["stops"][0]["highlight"] = f"亮点 {secret_url} {secret_order}"
        trip["shopping"] = [
            {
                "area": "药妆",
                "items": [
                    {
                        "item_id": "sh-1",
                        "name": "眼药水",
                        "price": "¥800",
                        "note": f"凭 {secret_order} 与 {secret_url} 取货",
                    }
                ],
            }
        ]
        ctx = {"art": lambda _: "", "palette": {}}

        imap_html = interactive_map.render_interactive_map(trip, ctx)
        pages_d1 = atlas_data.atlas_pages_for(trip["days"][0])
        xhs_html = xhs_poster.render_xhs_poster(trip, trip["days"][0], pages_d1[0], ctx, day_no=1, page_no=1, map_only=False)
        shop_html = shopping_poster.render_shopping_poster(trip, ctx)
        hb_html = handbook.render_handbook(trip, ctx)

        for label, out in (("interactive_map", imap_html), ("xhs_poster", xhs_html), ("shopping_poster", shop_html), ("handbook", hb_html)):
            self.assertNotIn("ABCDEF.pdf", out, msg=f"{label} leaked order pdf")
            self.assertNotIn("MARKER7", out, msg=f"{label} leaked query token")
            self.assertNotIn("998875544112", out, msg=f"{label} leaked order number")

    def test_p1_skip_stop_ignores_freetext_duration_and_p2_webp_cache_rejects_corrupt_bytes(self):
        import hashlib
        import shutil
        import boundary
        import handbook_day
        import handbook_media

        # P1: bypass_legs with free-text "1小时20分钟" and NO structured duration_min -> MUST be "未知" (NEVER 95 min!)
        day = {
            "day_id": "d1",
            "stops": [
                {"stop_id": "s1", "name": "A站", "start": "09:00", "end": "10:00"},
                {"stop_id": "s2", "name": "B站", "start": "10:20", "end": "11:20", "optional": True},
                {"stop_id": "s3", "name": "C站", "start": "12:00", "end": "13:00"},
            ],
            "bypass_legs": [
                {"from": "s1", "to": "s3", "mode": "train", "duration": "1小时20分钟", "buffer_min": 5},
            ],
        }
        bp = handbook_day.compute_optional_stop_bypass(day, "d1", day["stops"], 2)
        self.assertTrue(bp["has_bridge"])
        self.assertIsNone(bp["saved_min"])
        self.assertEqual(bp["saved_text"], "未知")

        # P2: corrupted WebP bytes with valid RIFF....WEBP magic header MUST be rejected and re-encoded cleanly!
        scratch_dir = boundary.CACHE_ROOT / "_unittest_webp_corrupt_v501"
        if scratch_dir.exists():
            shutil.rmtree(scratch_dir, ignore_errors=True)
        try:
            scratch_dir.mkdir(parents=True, exist_ok=True)
            p1 = _make_png(scratch_dir / "p1.png", (30, 120, 90), size=(120, 90))
            uri_good, w, h = handbook_media.poster_data_uri(p1, trip_dir=scratch_dir, allow_cache=True)
            webp_files = list((scratch_dir / ".render-cache" / "webp").glob("*.webp"))
            self.assertEqual(len(webp_files), 1)
            # Corrupt the cached file while keeping the RIFF....WEBP magic bytes!
            webp_files[0].write_bytes(b"RIFF\x10\x00\x00\x00WEBPVP8 \x00\x00\x00\x00corrupt")
            uri_rebuilt, w2, h2 = handbook_media.poster_data_uri(p1, trip_dir=scratch_dir, allow_cache=True)
            self.assertEqual((w2, h2), (w, h))
            self.assertEqual(
                hashlib.sha256(uri_good.encode("utf-8")).hexdigest(),
                hashlib.sha256(uri_rebuilt.encode("utf-8")).hexdigest(),
            )
        finally:
            shutil.rmtree(scratch_dir, ignore_errors=True)

    def test_p1_02_tokyo_legacy_ids_and_p1_03_composite_keys(self):
        # P1-03: same stop_id="hotel" on D1 & D2 + same meal_id="hotel" produce distinct composite keys
        trip = _base_trip()
        trip["days"][0]["stops"][0]["stop_id"] = "hotel"
        trip["days"][0]["meals"][0]["meal_id"] = "hotel"
        d2 = json.loads(json.dumps(trip["days"][0]))
        d2["day_id"] = "d2"
        d2["date"] = "2027-04-11"
        d2["meals"] = []
        trip["days"].append(d2)
        html = handbook.render_handbook(trip, {"art": lambda _: ""})
        self.assertIn('data-stop-key="d1:stop:hotel"', html)
        self.assertIn('data-stop-key="d2:stop:hotel"', html)
        self.assertIn('data-meal-key="d1:meal:hotel"', html)
        self.assertNotIn('data-cand-id=""', html)

        # P1-02: Legacy trip without cand_id/item_id emits deterministic non-empty cand_ids & sh-1..sh-N item_ids
        legacy_trip = _base_trip()
        legacy_trip.pop("trip_id", None)
        for d in legacy_trip["days"]:
            for s in d["stops"]:
                s.pop("optional", None)
            for m in d.get("meals", []):
                m.pop("meal_id", None)
                for pk in m.get("picks", []):
                    pk.pop("cand_id", None)
        legacy_trip["stays"] = [{
            "id": "stay-sample",
            "name": "浅草示范旅馆",
            "local": "Asakusa Sample Inn",
            "address": "Taito-ku, Tokyo",
            "lat": 35.712, "lon": 139.796,
            "nights": ["2027-04-10"],
        }]
        legacy_trip["flights"] = [{
            "flight_id": "flt-return",
            "carrier": "ANA",
            "flight_no": "NH968",
            "dep_iata": "HND",
            "arr_iata": "PVG",
            "dep_terminal": "T3",
            "dep_local": "2027-04-11T22:00",
            "dep_tz": "Asia/Tokyo",
            "arr_local": "2027-04-12T00:30",
            "arr_tz": "Asia/Shanghai",
            "status": "planned",
        }]
        legacy_trip["shopping"] = [{"category": "手信", "items": [
            {"name": f"示范手信 {i}", "local": f"Sample Item {i}", "price": "¥1,000"} for i in range(1, 5)
        ]}]
        html_tk = handbook.render_handbook(legacy_trip, {"art": lambda _: ""})
        body_tk = html_tk.split("<body>", 1)[1].split('<script id="trip-data"', 1)[0]
        self.assertNotIn('data-cand-id=""', body_tk)
        cand_ids = re.findall(r'data-cand-id="([^"]+)"', body_tk)
        self.assertGreaterEqual(len(cand_ids), 2)
        self.assertIn("d1-m01-c01", cand_ids)
        item_ids = re.findall(r'data-shop-chk="([^"]+)"', body_tk)
        self.assertEqual(item_ids, ["sh-1", "sh-2", "sh-3", "sh-4"])
        self.assertEqual(body_tk.count('class="stop-skip-btn"'), 0)
        self.assertIn('id="btn-open-rescue"', body_tk)
        self.assertIn('id="rescue-modal"', body_tk)
        self.assertIn("Asakusa Sample Inn", body_tk)
        m_air = re.search(r'id="rescue-airport-nav"[^>]*href="([^"]+)"', body_tk)
        self.assertIsNotNone(m_air)
        self.assertNotIn("origin=", m_air.group(1))

    def test_v5_route_legs_hydrate_atlas_and_stop_id_bottom_groups(self):
        """Ensure v5 day.route_legs hydrate transit modes/lines (zero '交通待定') and stop_id bottom_groups resolve."""
        import atlas_data
        import xhs_poster

        trip = _base_trip()
        day = trip["days"][0]
        day.pop("atlas_pages", None)
        day["stops"] = [
            {"stop_id": "d1-s01", "name": "浅草寺", "start": "06:30", "end": "07:30", "lat": 35.7148, "lon": 139.7967},
            {"stop_id": "d1-s02", "name": "晴空塔", "start": "10:00", "end": "11:00", "lat": 35.7101, "lon": 139.8107},
            {"stop_id": "d1-s03", "name": "上野公园", "start": "13:00", "end": "14:30", "lat": 35.7140, "lon": 139.7741},
        ]
        day["route_legs"] = [
            {"leg_id": "l1", "from": "d1-s01", "to": "d1-s02", "mode": "metro", "line": "东武线", "duration_min": [10, 12]},
            {"leg_id": "l2", "from": "d1-s02", "to": "d1-s03", "mode": "train", "line": "JR山手线", "duration_min": [18, 22]},
        ]
        day["bottom_groups"] = [
            {
                "title": "上午段",
                "short_title": "浅草 · 晴空塔",
                "points": ["d1-s01", "d1-s02"],
                "anchors": [{"stop": "d1-s01", "name": "浅草寺", "tag": "06:30避人潮"}],
                "callout": "⏰ 10:00 晴空塔预约场",
                "tips": [{"badge": "东武线", "text": "浅草直达晴空塔", "kind": "transit"}],
            },
            {
                "title": "午后段",
                "short_title": "上野文博",
                "points": ["d1-s03"],
                "anchors": [{"stop": "d1-s03", "name": "上野公园", "tag": "午后慢逛"}],
                "callout": "🍜 12:30 上野午餐",
                "tips": [{"badge": "JR山手线", "text": "直达上野站公园口", "kind": "transit"}],
            },
        ]
        pages = atlas_data.atlas_pages_for(day)
        self.assertEqual(len(pages), 1)
        pts = pages[0]["points"]
        self.assertEqual(pts[0]["mode"], "metro")
        self.assertEqual(pts[0]["line"], "东武线")
        self.assertEqual(pts[1]["mode"], "train")
        self.assertEqual(pts[1]["line"], "JR山手线")
        self.assertEqual(pages[0]["bottom_groups"][0]["points"], [1, 2])
        self.assertEqual(pages[0]["bottom_groups"][0]["anchors"][0]["stop"], 1)

        html = xhs_poster.render_xhs_poster(trip, day, pages[0], {"art": lambda _: ""}, day_no=1, page_no=1, map_only=False)
        self.assertNotIn("交通待定", html)
        self.assertIn("东武线", html)
        self.assertIn("JR山手线", html)
        self.assertIn("浅草 · 晴空塔", html)
        # Transit badge pills must be emitted after all route stroke lines so lines never slice across badges
        last_route_stroke_idx = html.rfind('stroke="#FFFDF8" stroke-width="10.2"')
        pill_idx = html.find(">JR山手线</text>")
        self.assertGreater(last_route_stroke_idx, 0)
        self.assertGreater(pill_idx, last_route_stroke_idx)

        # Bilingual English mode ("lang": "en") renders English poster chrome with zero Chinese UI chrome
        import shopping_poster

        trip_en = json.loads(json.dumps(trip))
        trip_en["lang"] = "en"
        day_en = trip_en["days"][0]
        day_en["city"] = "Tokyo"
        day_en["stops"][0]["name"] = "Senso-ji"
        day_en["stops"][1]["name"] = "Skytree"
        day_en["stops"][2]["name"] = "Ueno Park"
        day_en["route_legs"][0]["line"] = "Tobu Line"
        day_en["route_legs"][1]["line"] = "JR Yamanote"
        day_en["bottom_groups"][0]["short_title"] = "Asakusa · Skytree"
        day_en["bottom_groups"][0]["anchors"][0] = {"stop": "d1-s01", "name": "Senso-ji", "tag": "06:30"}
        day_en["bottom_groups"][0]["callout"] = "⏰ 10:00 Skytree Slot"
        day_en["bottom_groups"][0]["tips"] = [{"badge": "Tobu", "text": "Direct train", "kind": "transit"}]
        day_en["bottom_groups"][1]["short_title"] = "Ueno Park"
        day_en["bottom_groups"][1]["anchors"][0] = {"stop": "d1-s03", "name": "Ueno", "tag": "Walk"}
        day_en["bottom_groups"][1]["callout"] = "🍜 12:30 Lunch"
        day_en["bottom_groups"][1]["tips"] = [{"badge": "JR", "text": "Park Exit", "kind": "transit"}]
        pages_en = atlas_data.atlas_pages_for(day_en)
        html_en = xhs_poster.render_xhs_poster(trip_en, day_en, pages_en[0], {"art": lambda _: ""}, day_no=1, page_no=1, map_only=False)
        self.assertIn('<html lang="en">', html_en)
        self.assertIn("ROUTE ORDER", html_en)
        self.assertIn("Arrows show route order", html_en)
        self.assertNotIn("行程顺序", html_en)
        self.assertNotIn("箭头表示游览顺序", html_en)

        trip_en["shopping_meta"] = {"title": "Tokyo Souvenirs", "tax_free_tip": "Over ¥5,000", "carry_tip": "7 kg limit"}
        trip_en["shopping"] = [{"area": "Sweets", "items": [{"name": "Cookie Box", "local": "白い恋人", "buy_at": "Airport"}]}]
        shop_en = shopping_poster.render_shopping_poster(trip_en, {"art": lambda _: ""})
        self.assertIn('<html lang="en">', shop_en)
        self.assertIn("Take-Home", shop_en)
        self.assertIn("Local Sign", shop_en)
        self.assertNotIn("值得买清单", shop_en)
        self.assertNotIn("当地对照", shop_en)


if __name__ == "__main__":
    unittest.main()
