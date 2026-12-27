"""Comprehensive automated tests for the project-scoped travel planning workflow."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from boundary import BoundaryError, CACHE_ROOT, PROJECT_ROOT, assert_trip_asset, assert_trip_dir_output, assert_trip_file
from extras_export import export_ics, export_kml, export_xlsx
from gate import plan_digest, record_draft_receipt, verify_draft_receipt
from geo_nav import directions_url, gcj02_to_wgs84, is_mainland_china, place_nav_links, wgs84_to_gcj02
from markdown_export import render_itinerary_markdown
from route_legs import build_legs
from schema_model import normalize_trip
from validator import validate_trip


def _sample_trip() -> dict:
    return {
        "title": "测试两日东京",
        "subtitle": "单元与门禁测试样本",
        "revision": "v1",
        "region": "Japan",
        "budget": {"currency": "JPY", "range": "20,000-30,000", "scope": "人均"},
        "stays": [
            {
                "id": "sample-inn",
                "nights": ["2027-04-10"],
                "name": "浅草示范青旅",
                "status": "待订",
            }
        ],
        "bookings": [
            {
                "id": "sky",
                "name": "SHIBUYA SKY 日落场",
                "when": "04/11 15:40",
                "scope": "主线",
                "requirement": "必须提前",
                "status": "待订",
                "action_by": "提前14天官网抢票",
                "action": "携带护照核验",
                "url": "https://www.shibuya-scramble-square.com/sky/",
                "checked": "2027-04-05",
            }
        ],
        "packing": [
            {
                "category": "证件与随身必带",
                "icon": "🪪",
                "items": [{"item": "护照原件", "essential": True, "note": "入场与免税核验"}],
            }
        ],
        "checklist": [
            {"due": "2027-04-05", "priority": "P0", "task": "抢 SHIBUYA SKY 门票", "note": "日落场"}
        ],
        "shopping_meta": {
            "title": "测试东京值得购物清单",
            "local": "Tokyo Shopping",
            "subtitle": "按顺路片区整理的测试购物清单",
            "tax_free_tip": "护照退税须带齐商品机场核验。",
            "carry_tip": "大盒留机场免税店提货。",
        },
        "shopping": [
            {
                "area": "银座与筑地片区",
                "day": 1,
                "when": "D1 · 上午",
                "icon": "🛍️",
                "color": "#246D92",
                "tax_free_note": "满 ¥5,000 凭护照办退税",
                "items": [
                    {
                        "name": "博品馆限定多美卡车模",
                        "local": "博品館TOY PARK 銀座本店",
                        "tag": "必买 · 限定",
                        "price": "¥1,200",
                        "store": "银座八丁目",
                        "note": "轻便小件不占地",
                    }
                ],
            }
        ],
        "sources": [{"title": "东京地铁官网", "url": "https://www.tokyometro.jp/", "checked": "2027-04-05"}],
        "days": [
            {
                "date": "2027-04-10",
                "city": "东京",
                "local": "Tokyo",
                "zone": "Asia/Tokyo",
                "stay_id": "sample-inn",
                "title": "海滨清晨 → 筑地早市 → 新宿御苑 → 明治神宫 → 涩谷街区 → 银座与滨离宫 → 港湾夜景 → 东京塔与六本木灯海",
                "summary": "顺时针湾岸观景",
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
                        "leg": {"mode": "步行", "detail": "南行入大手门", "duration": "8m"},
                    },
                    {
                        "stop_id": "hamarikyu",
                        "name": "滨离宫恩赐庭园",
                        "local": "Hamarikyu Gardens",
                        "start": "09:40",
                        "end": "10:50",
                        "lat": 35.6599,
                        "lon": 139.7637,
                        "action": "大手门入、中之御门出",
                        "deadline": "10:50 离园",
                        "booking_ids": ["sky"],
                    },
                ],
                "route_legs": [
                    {
                        "from": "tsukiji",
                        "to": "hamarikyu",
                        "mode": "walk",
                        "steps": [{"text": "步行过大手门桥", "origin": "筑地场外市场", "destination": "滨离宫恩赐庭园", "mode": "walk"}],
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
                        "area": "筑地场外市场",
                        "picks": [
                            {
                                "name": "狐狸屋（きつねや）",
                                "local": "きつねや 築地",
                                "specialty": "味噌牛杂盖饭",
                                "price": "¥1,000",
                                "pay": "仅收现金",
                                "note": "06:30 起营业",
                            },
                            {
                                "name": "筑地菅野（つきじかんの）",
                                "local": "海鮮問屋 つきじかんの",
                                "specialty": "三色海鲜丼",
                                "price": "¥2,000",
                                "pay": "现金/刷卡",
                                "note": "04:30 起营业",
                            }
                        ],
                    }
                ],
                "alternatives": [
                    {
                        "when": "雨天室内切换",
                        "replace": "滨离宫露天段",
                        "route": "08:40 筑地 → 09:35 银座地下连廊 → 10:30 汐留室内展望",
                        "timeline": [
                            {"time": "08:40–09:25", "stop": "筑地室内早餐", "note": "避雨"},
                            {"time": "09:35–10:30", "stop": "银座地下连廊", "note": "直通汐留"},
                        ],
                        "plan": "中雨时跳过露天园直入室内。",
                    }
                ],
            }
        ],
    }


class TestTravelWorkflow(unittest.TestCase):
    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.test_dir = Path(tempfile.mkdtemp(prefix="unit-test-trip-", dir=CACHE_ROOT))
        self.addCleanup(shutil.rmtree, self.test_dir, True)

    def tearDown(self):
        if self.test_dir.exists():
            shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_boundary_blocks_escape_and_private(self):
        outside = PROJECT_ROOT.parent / "outside.json"
        with self.assertRaises(BoundaryError):
            assert_trip_file(outside, allow_cache=True)

        priv_dir = self.test_dir / "private"
        priv_dir.mkdir(parents=True, exist_ok=True)
        priv_file = priv_dir / "passport.png"
        priv_file.write_bytes(b"secret")
        with self.assertRaises(BoundaryError):
            assert_trip_asset(self.test_dir, "private/passport.png")
        with self.assertRaises(BoundaryError):
            assert_trip_asset(self.test_dir, "../../preferences.md")
        with self.assertRaises(BoundaryError):
            assert_trip_dir_output(PROJECT_ROOT / "trips" / "other-trip", self.test_dir, allow_cache=True)

    def test_geo_nav_gcj02_and_china_overseas_split(self):
        # Beijing Tiananmen WGS-84 roundtrip precision
        w_lat, w_lon = 39.908722, 116.397499
        g_lat, g_lon = wgs84_to_gcj02(w_lat, w_lon)
        self.assertGreater(abs(g_lat - w_lat) + abs(g_lon - w_lon), 0.001)
        back_lat, back_lon = gcj02_to_wgs84(g_lat, g_lon)
        self.assertLess(abs(back_lat - w_lat), 1e-5)
        self.assertLess(abs(back_lon - w_lon), 1e-5)

        # Mainland China -> Amap; Hong Kong & Tokyo -> Google
        self.assertTrue(is_mainland_china(lat=30.6586, lon=104.0648, city="成都"))
        self.assertFalse(is_mainland_china(lat=22.2855, lon=114.1577, city="香港"))
        self.assertFalse(is_mainland_china(lat=35.6762, lon=139.6503, city="东京"))

        cd_nav = place_nav_links(name="宽窄巷子", city="成都", lat=30.6635, lon=104.0531)
        self.assertEqual(cd_nav["provider"], "amap")
        self.assertIn("uri.amap.com", cd_nav["primary_url"])
        self.assertEqual(cd_nav["secondary_label"], "Apple 地图")
        self.assertIn("maps.apple.com", cd_nav["secondary_url"])

        cd_apple = place_nav_links(name="宽窄巷子", city="成都", lat=30.6635, lon=104.0531, nav_provider="apple")
        self.assertEqual(cd_apple["provider"], "apple")
        self.assertIn("maps.apple.com", cd_apple["from_me_url"])
        self.assertEqual(cd_apple["secondary_label"], "高德地图")
        self.assertIn("uri.amap.com", cd_apple["secondary_url"])

        tk_nav = place_nav_links(name="浅草寺", city="东京", lat=35.7148, lon=139.7967)
        self.assertEqual(tk_nav["provider"], "google")
        self.assertIn("google.com/maps", tk_nav["primary_url"])
        self.assertEqual(tk_nav["secondary_label"], "Apple 地图")
        self.assertIn("maps.apple.com", tk_nav["secondary_url"])

        tk_apple = place_nav_links(name="浅草寺", city="东京", lat=35.7148, lon=139.7967, nav_provider="apple")
        self.assertEqual(tk_apple["provider"], "apple")
        self.assertIn("maps.apple.com", tk_apple["from_me_url"])
        self.assertEqual(tk_apple["secondary_label"], "Google 地图")
        self.assertIn("google.com/maps", tk_apple["secondary_url"])

        dir_cd = directions_url(origin_text="春熙路", dest_text="宽窄巷子", mode="metro", city="成都", dest_lat=30.6635, dest_lon=104.0531)
        self.assertEqual(dir_cd["provider"], "amap")
        dir_ap = directions_url(origin_text="Shibuya", dest_text="Tokyo Tower", mode="metro", city="Tokyo", dest_lat=35.6586, dest_lon=139.7454, nav_provider="apple")
        self.assertEqual(dir_ap["provider"], "apple")
        self.assertIn("maps.apple.com", dir_ap["url"])

    def test_schema_tbd_dates_and_stable_ids(self):
        raw = _sample_trip()
        raw["days"][0]["date"] = "TBD"
        trip = normalize_trip(raw)
        self.assertTrue(trip["days"][0]["is_tbd_date"])
        self.assertEqual(trip["days"][0]["route_legs"][0]["from"], 1)
        self.assertEqual(trip["days"][0]["route_legs"][0]["to"], 2)
        self.assertEqual(trip["_palette"]["id"], "tokyo-autumn")

    def test_validator_errors_and_warnings(self):
        trip = normalize_trip(_sample_trip())
        rep = validate_trip(trip)
        self.assertTrue(rep.ok)

        # Trigger verified closure collision on Monday 2027-04-12
        bad = _sample_trip()
        bad["days"][0]["date"] = "2027-04-12"
        bad["days"][0]["stops"][0]["closed_days"] = ["周一"]
        rep_bad = validate_trip(normalize_trip(bad))
        self.assertFalse(rep_bad.ok)
        self.assertTrue(any(e.code == "CLOSURE_COLLISION" for e in rep_bad.errors))

        # Trigger swapped coords error
        swap = _sample_trip()
        swap["days"][0]["stops"][0]["lat"] = 139.77
        swap["days"][0]["stops"][0]["lon"] = 35.66
        rep_swap = validate_trip(normalize_trip(swap))
        self.assertFalse(rep_swap.ok)
        self.assertTrue(any(e.code == "SWAPPED_COORDS" for e in rep_swap.errors))

        # Trigger missing bilingual local warning on stop & shopping item
        no_loc = _sample_trip()
        no_loc["days"][0]["stops"][0]["local"] = ""
        rep_loc = validate_trip(normalize_trip(no_loc))
        self.assertTrue(rep_loc.ok)
        self.assertTrue(any(w.code == "MISSING_BILINGUAL_LOCAL" for w in rep_loc.warnings))

        no_shop_loc = _sample_trip()
        no_shop_loc["shopping"][0]["items"][0]["local"] = ""
        rep_shop_loc = validate_trip(normalize_trip(no_shop_loc))
        self.assertTrue(rep_shop_loc.ok)
        self.assertTrue(any(w.code == "MISSING_BILINGUAL_LOCAL" and "shopping" in w.location for w in rep_shop_loc.warnings))

        # Trigger overlong stop name warning
        long_nm = _sample_trip()
        long_nm["days"][0]["stops"][0]["name"] = "这是一个超过十四个字符的超级长站点名称示例用于触发告警"
        rep_long = validate_trip(normalize_trip(long_nm))
        self.assertTrue(rep_long.ok)
        self.assertTrue(any(w.code == "OVERLONG_STOP_NAME" for w in rep_long.warnings))

        # Trigger broken booking ref
        bk = _sample_trip()
        bk["days"][0]["stops"][0]["booking_ids"] = ["non-existent"]
        rep_bk = validate_trip(normalize_trip(bk))
        self.assertFalse(rep_bk.ok)
        self.assertTrue(any(e.code == "BROKEN_BOOKING_REF" for e in rep_bk.errors))

        # Trigger missing local asset error when trip_dir is provided
        miss_img = _sample_trip()
        miss_img["shopping"][0]["items"][0]["image"] = "assets/shopping/does-not-exist.webp"
        rep_img = validate_trip(normalize_trip(miss_img), trip_dir=self.test_dir)
        self.assertFalse(rep_img.ok)
        self.assertTrue(any(e.code == "MISSING_ASSET_FILE" for e in rep_img.errors))

        # Trigger broken meal anchor warning
        bad_meal = _sample_trip()
        bad_meal["days"][0]["meals"][0]["after_stop"] = "unknown-stop-id"
        rep_meal = validate_trip(normalize_trip(bad_meal))
        self.assertTrue(rep_meal.ok)
        self.assertTrue(any(w.code == "BROKEN_MEAL_ANCHOR" for w in rep_meal.warnings))

    def test_route_legs_deadline_calculation(self):
        trip = normalize_trip(_sample_trip())
        day = trip["days"][0]
        from atlas_data import atlas_pages_for
        pages = atlas_pages_for(day)
        legs = build_legs(day, pages[0], 1, region="Japan")
        self.assertEqual(len(legs), 1)
        dl = legs[0]["deadline"]
        self.assertEqual(dl["status"], "calculated")
        # 09:40 - 12m (upper bound) - 5m (buffer) = 09:23
        self.assertEqual(dl["latest"], "09:23")
        self.assertEqual(dl["verification_type"], "estimated_backcalc")

    def test_tiered_gate_allows_visual_and_typo_tweaks_but_blocks_route_change(self):
        trip = normalize_trip(_sample_trip())
        f_pdf = self.test_dir / "初稿" / "方案.pdf"
        f_png = self.test_dir / "初稿" / "总路线图.png"
        f_map = self.test_dir / "初稿" / "路线互动图.html"
        f_pdf.parent.mkdir(parents=True, exist_ok=True)
        for p in (f_pdf, f_png, f_map):
            p.write_bytes(b"stub-content")

        record_draft_receipt(self.test_dir, trip, {"proposal_pdf": f_pdf, "overview_png": f_png, "interactive_map_html": f_map})
        ok, _, _ = verify_draft_receipt(self.test_dir, trip)
        self.assertTrue(ok)

        # Typo / theme / revision tweak -> receipt MUST stay valid!
        tweaked = _sample_trip()
        tweaked["revision"] = "v1.1"
        tweaked["theme"] = "kyoto-moss"
        tweaked["days"][0]["summary"] = "润色文案"
        ok2, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(tweaked))
        self.assertTrue(ok2)

        # Changing stop order or hard deadline -> MUST invalidate receipt!
        changed = _sample_trip()
        changed["days"][0]["stops"][1]["deadline"] = "11:30 离园"
        ok3, _, _ = verify_draft_receipt(self.test_dir, normalize_trip(changed))
        self.assertFalse(ok3)

    def test_markdown_and_extras_exports(self):
        trip = normalize_trip(_sample_trip())
        md = render_itinerary_markdown(trip)
        self.assertIn("提前预约与购买清单", md)
        self.assertIn("SHIBUYA SKY", md)

        ics = export_ics(trip, self.test_dir / "test.ics")
        kml = export_kml(trip, self.test_dir / "test.kml")
        xlsx = export_xlsx(trip, self.test_dir / "test.xlsx")
        self.assertIn("BEGIN:VCALENDAR", ics.read_text(encoding="utf-8"))
        self.assertIn("<kml", kml.read_text(encoding="utf-8"))
        self.assertTrue(xlsx.is_file() and xlsx.stat().st_size > 1000)

    def test_cli_end_to_end_draft_final_and_cache(self):
        trip_file = self.test_dir / "trip.json"
        trip_file.write_text(json.dumps(_sample_trip(), ensure_ascii=False, indent=2), encoding="utf-8")
        notes_file = self.test_dir / "notes.md"
        notes_file.write_text("我的个人随手记，严禁覆盖\n", encoding="utf-8")

        cli = str(SCRIPTS_DIR / "travel_cli.py")
        # 0. optional separate flight quote -> draft must pick up quotes.json into V1 comparison tables
        (self.test_dir / "offer_flight.json").write_text(json.dumps({
            "airline": "春秋航空", "flight_no": "9C6217", "origin": "PVG", "destination": "NRT",
            "depart_local": "2027-04-09T23:30+08:00", "arrive_local": "2027-04-10T03:20+09:00",
            "baggage_policy": "personal_item_only", "base_fare": 900, "taxes_fees": {"amount": 180, "status": "extra"},
        }, ensure_ascii=False), encoding="utf-8")
        r0 = subprocess.run([sys.executable, "-X", "utf8", cli, "offers", str(trip_file), "--mode", "flight", "--add-json", "offer_flight.json", "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r0.returncode, 0, r0.stderr + r0.stdout)
        r1 = subprocess.run([sys.executable, "-X", "utf8", cli, "validate", str(trip_file), "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        # 2. final before draft must fail
        r_blk = subprocess.run([sys.executable, "-X", "utf8", cli, "final", str(trip_file), "--confirmed", "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r_blk.returncode, 0)
        # 3. draft -> 3-piece V1
        r2 = subprocess.run([sys.executable, "-X", "utf8", cli, "draft", str(trip_file), "--allow-cache", "--no-basemaps"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        self.assertEqual(json.loads(r2.stdout)["quotes"], {"flights": 1, "hotels": 0})
        self.assertTrue((self.test_dir / "初稿" / "方案.pdf").is_file())
        self.assertTrue((self.test_dir / "初稿" / "总路线图.png").is_file())
        self.assertTrue((self.test_dir / "初稿" / "路线互动图.html").is_file())
        # 4. final without --confirmed must fail
        r_nc = subprocess.run([sys.executable, "-X", "utf8", cli, "final", str(trip_file), "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r_nc.returncode, 0)
        # 5. final --confirmed -> full Final deliverables
        r3 = subprocess.run([sys.executable, "-X", "utf8", cli, "final", str(trip_file), "--confirmed", "--decision", "测试确认", "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r3.returncode, 0, r3.stderr + r3.stdout)
        final_dir = self.test_dir / "定稿"
        self.assertTrue((final_dir / "行程总规划.html").is_file())
        # Build Manifest binds the exact Final handbook bytes (trip-relative path + SHA-256)
        from gate import build_manifest_path, file_sha256, verify_receipt_path
        manifest_file = build_manifest_path(self.test_dir, "full")
        self.assertTrue(manifest_file.is_file())
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        self.assertEqual(manifest["files"]["handbook_html"]["path"], "定稿/行程总规划.html")
        self.assertEqual(manifest["files"]["handbook_html"]["sha256"], file_sha256(final_dir / "行程总规划.html"))
        self.assertNotIn(json.dumps(str(PROJECT_ROOT))[1:-1], manifest_file.read_text(encoding="utf-8"))
        self.assertNotIn(str(PROJECT_ROOT).replace("\\", "/"), manifest_file.read_text(encoding="utf-8"))
        map_posters = sorted((final_dir / "插画路线图").glob("*_纯地图.png"))
        full_posters = sorted((final_dir / "插画路线图").glob("*_完整长图.png"))
        self.assertEqual(len(map_posters), 1)
        self.assertEqual(len(full_posters), 1)
        shop_poster = final_dir / "插画路线图" / "值得购物清单.png"
        self.assertTrue(shop_poster.is_file())
        from PIL import Image
        with Image.open(map_posters[0]) as im_map:
            mw, mh = im_map.size
        with Image.open(full_posters[0]) as im_full:
            pw, ph = im_full.size
        with Image.open(shop_poster) as im_shop:
            sw, sh = im_shop.size
        self.assertEqual(mw, 1280)
        self.assertGreaterEqual(mh, 1150)
        self.assertLessEqual(mh, 1400)
        self.assertEqual(pw, 1280)
        self.assertGreaterEqual(ph, 1600)
        self.assertLessEqual(ph, 2200)
        self.assertGreater(ph, mh)
        self.assertEqual(sw, 1280)
        self.assertGreaterEqual(sh, 380)
        # Plan A lean Final: no redundant standalone HTML shells, PDF, or phone exec cards by default
        self.assertFalse((final_dir / "每日小红书行程.html").exists())
        self.assertFalse((final_dir / "每日图册.html").exists())
        self.assertFalse((final_dir / "路线互动图.html").exists())
        self.assertFalse((final_dir / "提前预约与购买清单.pdf").exists())
        self.assertFalse((final_dir / "详细执行图").exists())
        handbook_txt = (final_dir / "行程总规划.html").read_text(encoding="utf-8")
        self.assertIn(f'viewBox="0 0 {mw} {mh}"', handbook_txt)
        self.assertIn("https://www.google.com/maps/dir/?api=1&amp;destination=35.665500%2C139.770700&amp;travelmode=transit", handbook_txt)
        self.assertIn("https://www.google.com/maps/dir/?api=1&amp;destination=35.659900%2C139.763700&amp;travelmode=transit", handbook_txt)
        self.assertIn("必带行李与随身物品清单", handbook_txt)
        self.assertIn("护照原件", handbook_txt)
        self.assertIn("id=\"map-view\"", handbook_txt)
        self.assertIn("id=\"shopping\"", handbook_txt)
        self.assertIn("shop-poster-img", handbook_txt)
        self.assertIn("保存购物清单图", handbook_txt)
        self.assertIn("博品馆限定多美卡车模", handbook_txt)
        self.assertIn("poster-stage", handbook_txt)
        self.assertIn("poster-ver-switch", handbook_txt)
        self.assertIn("保存纯地图", handbook_txt)
        self.assertIn("保存完整长图", handbook_txt)
        self.assertIn("poster-inner", handbook_txt)
        self.assertNotIn("mode-toggle", handbook_txt)
        self.assertNotIn("day-two-col", handbook_txt)
        self.assertNotIn("brand-badge", handbook_txt)
        self.assertNotIn("tile.openstreetmap.org", handbook_txt)
        self.assertNotIn("cdn.jsdelivr.net/npm/leaflet", handbook_txt)
        self.assertIn("World_Street_Map", handbook_txt)
        self.assertIn("data-jump-now", handbook_txt)
        self.assertIn("data-toggle-cards", handbook_txt)
        self.assertIn("stop-more", handbook_txt)
        self.assertNotIn("一键去下一站", handbook_txt)
        self.assertNotIn("导航到下一站", handbook_txt)
        self.assertNotIn("去下一站", handbook_txt)
        self.assertIn("导航到此站", handbook_txt)
        # Automated Playwright regression: 390px mobile zero-overflow + offline Leaflet pins/lines + zero nav-pill ellipsis
        node_exe = shutil.which("node")
        pw_core_dir = (PROJECT_ROOT / "node_modules" / "playwright-core").resolve().as_posix()
        if node_exe and (PROJECT_ROOT / "node_modules" / "playwright-core").exists():
            check_js = (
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
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await page.route(/^https?:\/\//i, r => r.abort());
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(200);
  const overviewRes = await page.evaluate(() => {
    const folioRect = document.querySelector(".folio-card")?.getBoundingClientRect();
    return {
      overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      folioWidth: folioRect ? Math.round(folioRect.width) : 0,
      viewportWidth: document.documentElement.clientWidth,
    };
  });
  await page.click('.nav-pill[data-view="day-1"]');
  await page.waitForTimeout(200);
  const mobileRes = await page.evaluate(() => {
    const firstStopRect = document.querySelector("#stop-d1-1")?.getBoundingClientRect();
    const mapCollapsed = document.querySelector("#d1-map")?.classList.contains("is-collapsed");
    return {
      overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      navEllipsis: [...document.querySelectorAll(".nav-pill")].some(el => el.textContent.includes("…")),
      closedCards: [...document.querySelectorAll("#day-1 .stop-more")].every(d => !d.open),
      closedHeroSum: !document.querySelector("#day-1 .hero-summary-fold")?.open,
      firstStopTop: firstStopRect ? Math.round(firstStopRect.top) : 9999,
      mapCollapsed,
    };
  });
  // Test inline meal single-select auto-hide & swap-back
  await page.click('#meal-d1-1 .meal-pick-btn[data-pick-idx="0"]');
  await page.waitForTimeout(80);
  const mealSel = await page.evaluate(() => {
    const rows = [...document.querySelectorAll("#meal-d1-1 .meal-pick-row")];
    return {
      hasChoice: document.querySelector("#meal-d1-1")?.classList.contains("has-choice"),
      visibleCount: rows.filter(r => getComputedStyle(r).display !== "none").length,
      swapVisible: !document.querySelector('#meal-d1-1 [data-toggle-meal-alts]')?.hidden,
    };
  });
  // Test done-stop auto-collapse + consecutive done grouping
  await page.click('#stop-d1-1 .stop-done-btn');
  await page.click('#meal-d1-1 .stop-done-btn');
  await page.waitForTimeout(80);
  const doneCollapse = await page.evaluate(() => ({
    s1Visited: document.querySelector("#stop-d1-1")?.classList.contains("visited"),
    m1Visited: document.querySelector("#meal-d1-1")?.classList.contains("visited"),
    groupBarCount: document.querySelectorAll("#d1-timeline .done-group-bar").length,
    groupedHiddenCount: document.querySelectorAll("#d1-timeline .tl-item.grouped-hidden").length,
    hasTakeHome: Boolean(document.getElementById("d1-takehome")),
  }));
  // Test dark mode toggle
  await page.click('#btn-theme-toggle');
  await page.waitForTimeout(50);
  const darkTheme = await page.evaluate(() => document.documentElement.getAttribute("data-theme"));
  await page.click('.nav-pill[data-view="map-view"]');
  await page.waitForTimeout(450);
  const offlineMap = await page.evaluate(() => ({
    hasLeaflet: typeof window.L === "object",
    markers: document.querySelectorAll("#imap-canvas .leaflet-marker-icon").length,
    polylines: document.querySelectorAll("#imap-canvas path.leaflet-interactive").length,
  }));
  await page.click('.nav-pill[data-view="shopping"]');
  await page.waitForTimeout(250);
  await page.click('#shopping .copy-pill');
  await page.waitForTimeout(100);
  const copyDidNotToggle = await page.evaluate(() => !document.querySelector('#shopping input[data-shop-chk]').checked);
  await page.click('#shopping input[data-shop-chk]');
  await page.waitForTimeout(100);
  const shopRes = await page.evaluate(() => ({
    overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
    dockCount: document.querySelectorAll("#mobile-bar button").length,
    hasPoster: Boolean(document.querySelector("#shop-poster-img")?.complete && document.querySelector("#shop-poster-img")?.naturalWidth > 0),
    progressTxt: document.getElementById("shop-progress-txt")?.textContent || "",
  }));
  await page.click('.nav-pill[data-view="prep"]');
  await page.waitForTimeout(150);
  const prepOverflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  console.log(JSON.stringify({ errors, overviewRes, mobileRes, mealSel, doneCollapse, darkTheme, offlineMap, copyDidNotToggle, shopRes, prepOverflow }));
  await browser.close();
})();
""")
            pw_run = subprocess.run(
                [node_exe, "-e", check_js, str(final_dir / "行程总规划.html")],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(pw_run.returncode, 0, pw_run.stderr + pw_run.stdout)
            pw_data = json.loads(pw_run.stdout.strip().splitlines()[-1])
            self.assertEqual(pw_data["errors"], [])
            self.assertFalse(pw_data["overviewRes"]["overflow"])
            self.assertLessEqual(pw_data["overviewRes"]["folioWidth"], pw_data["overviewRes"]["viewportWidth"])
            self.assertFalse(pw_data["prepOverflow"])
            self.assertFalse(pw_data["mobileRes"]["overflow"])
            self.assertFalse(pw_data["mobileRes"]["navEllipsis"])
            self.assertTrue(pw_data["mobileRes"]["closedCards"])
            self.assertTrue(pw_data["mobileRes"]["mapCollapsed"])
            self.assertLess(pw_data["mobileRes"]["firstStopTop"], 560)
            self.assertTrue(pw_data["mealSel"]["hasChoice"])
            self.assertEqual(pw_data["mealSel"]["visibleCount"], 1)
            self.assertTrue(pw_data["mealSel"]["swapVisible"])
            self.assertTrue(pw_data["doneCollapse"]["s1Visited"])
            self.assertTrue(pw_data["doneCollapse"]["m1Visited"])
            self.assertEqual(pw_data["doneCollapse"]["groupBarCount"], 1)
            self.assertEqual(pw_data["doneCollapse"]["groupedHiddenCount"], 2)
            self.assertTrue(pw_data["doneCollapse"]["hasTakeHome"])
            self.assertEqual(pw_data["darkTheme"], "dark")
            self.assertTrue(pw_data["offlineMap"]["hasLeaflet"])
            self.assertGreaterEqual(pw_data["offlineMap"]["markers"], 2)
            self.assertGreaterEqual(pw_data["offlineMap"]["polylines"], 1)
            self.assertTrue(pw_data["copyDidNotToggle"])
            self.assertFalse(pw_data["shopRes"]["overflow"])
            self.assertEqual(pw_data["shopRes"]["dockCount"], 5)
            self.assertTrue(pw_data["shopRes"]["hasPoster"])
            self.assertIn("1 / 1", pw_data["shopRes"]["progressTxt"])
        self.assertIn("id=\"search-modal\"", handbook_txt)
        self.assertIn("day-jump-bar", handbook_txt)
        self.assertIn("stop-done-btn", handbook_txt)
        self.assertIn("copy-pill", handbook_txt)
        self.assertIn("id=\"fab-top\"", handbook_txt)
        self.assertIn("当地对照", handbook_txt)
        self.assertIn("当地店招", handbook_txt)
        self.assertIn("狐狸屋", handbook_txt)
        self.assertIn("旅途收官 · 推荐带回国好物", handbook_txt)
        self.assertIn("就吃这家", handbook_txt)
        self.assertIn("弹性开关与备选路线", handbook_txt)
        self.assertIn("银座地下连廊", handbook_txt)
        md_txt = (self.test_dir / "itinerary.md").read_text(encoding="utf-8")
        self.assertIn("狐狸屋", md_txt)
        self.assertIn("银座地下连廊", md_txt)
        self.assertIn("值得购物清单", md_txt)
        self.assertIn("博品馆限定多美卡车模", md_txt)
        self.assertEqual(notes_file.read_text(encoding="utf-8"), "我的个人随手记，严禁覆盖\n")
        # 6. second final run hits per-day cache (0 new PNGs rendered!)
        r4 = subprocess.run([sys.executable, "-X", "utf8", cli, "final", str(trip_file), "--confirmed", "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r4.returncode, 0, r4.stderr + r4.stdout)
        info4 = json.loads(r4.stdout)
        self.assertEqual(info4["rendered_new_pngs"], 0)
        # 7. doctor reports offline fonts & Leaflet ready; verify runs offline 360/390/1440px QA gate cleanly
        r_doc = subprocess.run([sys.executable, "-X", "utf8", cli, "doctor"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r_doc.returncode, 0, r_doc.stderr + r_doc.stdout)
        doc_info = json.loads(r_doc.stdout)
        self.assertTrue(all(doc_info["offline_assets"].values()))
        self.assertTrue(doc_info["offline_assets"]["airports_min_json"])
        r_ver = subprocess.run([sys.executable, "-X", "utf8", cli, "verify", str(trip_file), "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r_ver.returncode, 0, r_ver.stderr + r_ver.stdout)
        ver_info = json.loads(r_ver.stdout)
        self.assertTrue(ver_info["ok"], ver_info)
        # 8. verify is bound to the Build Manifest before & after the audit, and writes a sanitized receipt
        self.assertEqual(ver_info["build_manifest"]["pre_check"], "PASS")
        self.assertEqual(ver_info["build_manifest"]["post_check"], "PASS")
        receipt_file = verify_receipt_path(self.test_dir, "full")
        self.assertTrue(receipt_file.is_file())
        receipt_txt = receipt_file.read_text(encoding="utf-8")
        receipt = json.loads(receipt_txt)
        self.assertTrue(receipt["ok"])
        self.assertTrue(receipt["manifest_matched"])
        self.assertEqual(receipt["html_sha256"], manifest["files"]["handbook_html"]["sha256"])
        self.assertNotIn(json.dumps(str(PROJECT_ROOT))[1:-1], receipt_txt)
        self.assertNotIn(str(PROJECT_ROOT).replace("\\", "/"), receipt_txt)
        self.assertNotIn("://", receipt_txt)
        # 9. tampering a single byte of the Final handbook MUST be blocked by the manifest pre-check
        hb = final_dir / "行程总规划.html"
        hb.write_bytes(hb.read_bytes() + b" ")
        r_tamper = subprocess.run([sys.executable, "-X", "utf8", cli, "verify", str(trip_file), "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r_tamper.returncode, 5, r_tamper.stderr + r_tamper.stdout)
        tamper_info = json.loads(r_tamper.stdout)
        self.assertFalse(tamper_info["ok"])
        self.assertEqual(tamper_info["build_manifest"]["pre_check"], "FAIL")
        self.assertFalse(json.loads(receipt_file.read_text(encoding="utf-8"))["ok"])

    def test_cli_migrate_ids_dry_run_apply_idempotent(self):
        raw = _sample_trip()
        raw["revision"] = "2027-04-14 最终版"
        for stop in raw["days"][0]["stops"]:
            stop.pop("stop_id", None)
        raw["days"][0]["route_legs"][0]["from"] = 1
        raw["days"][0]["route_legs"][0]["to"] = 2
        raw["days"][0]["stops"][0]["coord_system"] = "gcj02"
        raw["days"][0]["stops"][0]["lat"] = 35.668123
        raw["days"][0]["stops"][0]["lon"] = 139.774456
        trip_file = self.test_dir / "行程.json"
        trip_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        original_bytes = trip_file.read_bytes()
        cli = str(SCRIPTS_DIR / "travel_cli.py")

        def run(*extra: str) -> dict:
            r = subprocess.run([sys.executable, "-X", "utf8", cli, "migrate-ids", str(trip_file), *extra, "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            return json.loads(r.stdout)

        # default / --dry-run never writes
        dry = run("--dry-run")
        self.assertTrue(dry["dry_run"])
        self.assertTrue(dry["changed"])
        self.assertEqual(trip_file.read_bytes(), original_bytes)
        self.assertNotIn(json.dumps(str(PROJECT_ROOT))[1:-1], json.dumps(dry, ensure_ascii=False))
        # --apply patches raw JSON once
        first = run("--apply")
        self.assertFalse(first["dry_run"])
        self.assertTrue(first["changed"])
        self.assertTrue(first["trip_id"].startswith("trp_"))
        self.assertEqual(first["trip_id"], dry["trip_id"])
        after_first = trip_file.read_bytes()
        patched = json.loads(after_first.decode("utf-8"))
        stop0 = patched["days"][0]["stops"][0]
        self.assertEqual((stop0["lat"], stop0["lon"], stop0["coord_system"]), (35.668123, 139.774456, "gcj02"))
        self.assertEqual(patched["revision"], "2027-04-14 最终版")
        self.assertEqual(patched["data_revision"], 1)
        self.assertTrue(all(s.get("stop_id") for s in patched["days"][0]["stops"]))
        self.assertTrue(all(p.get("cand_id") for p in patched["days"][0]["meals"][0]["picks"]))
        leg = patched["days"][0]["route_legs"][0]
        self.assertEqual(leg["from_stop_id"], patched["days"][0]["stops"][0]["stop_id"])
        self.assertEqual(leg["to_stop_id"], patched["days"][0]["stops"][1]["stop_id"])
        self.assertEqual(patched["legacy_key_map"]["old_title_prefix"], raw["title"][:24])
        # second --apply is a byte-identical no-op
        second = run("--apply")
        self.assertFalse(second["changed"])
        self.assertEqual(second["data_revision"], 1)
        self.assertEqual(trip_file.read_bytes(), after_first)
        # OS-level lock file is intentionally preserved (gitignored fixed inode) and released immediately
        from schema_model import trip_write_lock
        with trip_write_lock(self.test_dir, timeout=0.5):
            pass
        # migrated trip still validates cleanly (0 ERROR)
        r_val = subprocess.run([sys.executable, "-X", "utf8", cli, "validate", str(trip_file), "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r_val.returncode, 0, r_val.stderr + r_val.stdout)

    def test_cli_offers_separate_flight_carry_on_and_hostel_cheapest(self):
        trip_file = self.test_dir / "trip.json"
        trip_file.write_text(json.dumps(_sample_trip(), ensure_ascii=False, indent=2), encoding="utf-8")
        trip_bytes = trip_file.read_bytes()
        cli = str(SCRIPTS_DIR / "travel_cli.py")

        def run(*extra: str) -> dict:
            r = subprocess.run([sys.executable, "-X", "utf8", cli, "offers", str(trip_file), *extra, "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            return json.loads(r.stdout)

        flights = [
            {  # red-eye, carry-on only, fully priced
                "airline": "春秋航空", "flight_no": "9C6217", "origin": "PVG", "destination": "NRT",
                "depart_local": "2027-04-09T23:30+08:00", "arrive_local": "2027-04-10T03:20+09:00",
                "baggage_policy": "personal_item_only", "base_fare": 900, "taxes_fees": {"amount": 180, "status": "extra"},
            },
            {  # cheaper fare but unknown taxes -> must NEVER be awarded 最低总价
                "airline": "乐桃航空", "flight_no": "MM080", "origin": "PVG", "destination": "NRT",
                "depart_local": "2027-04-10T08:00+08:00", "arrive_local": "2027-04-10T11:40+09:00",
                "baggage_policy": "carry_on_included", "base_fare": 500, "taxes_fees": "unknown",
            },
        ]
        hotels = {
            "hotels": [
                {"name": "平价商务宾馆", "property_type": "budget_hotel", "checkin": "2027-04-10", "checkout": "2027-04-12",
                 "nightly_rate": 260, "taxes_fees": "included", "transit_min_to_hub": 3, "free_cancel_until": "2027-04-08T23:59", "free_cancel_tz": "Asia/Tokyo"},
                {"name": "银座青旅", "property_type": "hostel_dorm", "checkin": "2027-04-10", "checkout": "2027-04-12",
                 "nightly_rate": 120, "taxes_fees": "included", "city_tax": {"amount": 10, "status": "extra", "per_night": True}, "transit_min_to_hub": 12},
                {"name": "新桥胶囊", "property_type": "capsule", "checkin": "2027-04-10", "checkout": "2027-04-12",
                 "nightly_rate": 150, "taxes_fees": "included", "transit_min_to_hub": 6},
            ]
        }
        (self.test_dir / "flights.json").write_text(json.dumps(flights, ensure_ascii=False), encoding="utf-8")
        (self.test_dir / "hotels.json").write_text(json.dumps(hotels, ensure_ascii=False), encoding="utf-8")

        added_f = run("--mode", "flight", "--add-json", "flights.json")
        self.assertEqual(len(added_f["added"]), 2)
        self.assertTrue(all(a["mode"] == "flight" for a in added_f["added"]))
        added_h = run("--add-json", str(self.test_dir / "hotels.json"))
        self.assertEqual(len(added_h["added"]), 3)
        self.assertTrue(all(a["mode"] == "hotel" for a in added_h["added"]))

        summ = run("--summary")["summary"]
        fl = summ["flight"]
        self.assertEqual(fl["total_candidates"], 2)
        self.assertEqual(len(fl["picks"]), 2)  # never pads to 3
        by_no = {o["flight_no"]: o for o in fl["ranked"]}
        self.assertEqual(by_no["9C6217"]["baggage_badge"], "仅随身小包")
        self.assertEqual(by_no["MM080"]["baggage_badge"], "含手提登机箱")
        self.assertFalse(by_no["9C6217"]["checked_bag_needed"])
        self.assertEqual(by_no["9C6217"]["total_cash"], 1080.0)
        self.assertTrue(by_no["MM080"]["has_unknown_core_fee"])
        self.assertIsNone(by_no["MM080"]["total_cash"])
        cheapest_f = next(p for p in fl["picks"] if p["pick_key"] == "cheapest")
        self.assertEqual(cheapest_f["observation_id"], by_no["9C6217"]["observation_id"])

        ht = summ["hotel"]
        self.assertEqual(ht["total_candidates"], 3)
        self.assertEqual([o["name"] for o in ht["ranked"]], ["银座青旅", "新桥胶囊", "平价商务宾馆"])
        self.assertEqual(ht["ranked"][0]["total_cash"], 260.0)  # (120 + 10 city tax) x 2 nights
        self.assertEqual(ht["ranked"][0]["property_type_badge"], "青旅床位")
        cheapest_h = next(p for p in ht["picks"] if p["pick_key"] == "cheapest")
        self.assertEqual(cheapest_h["observation_id"], ht["ranked"][0]["observation_id"])

        # select freezes the hostel snapshot; a later refresh never overwrites it
        hostel_id = ht["ranked"][0]["observation_id"]
        sel = run("--mode", "hotel", "--select", hostel_id)
        self.assertEqual(sel["selected"]["observation_id"], hostel_id)
        self.assertEqual(sel["selected"]["status"], "selected")
        run("--mode", "hotel", "--add-json", "hotels.json")
        after = run("--summary", "--mode", "hotel")
        self.assertEqual(after["selections"]["hotel"]["observation_id"], hostel_id)
        self.assertEqual(after["summary"]["hotel"]["total_candidates"], 6)
        self.assertNotIn("flight", after["summary"])  # modes evaluated separately

        # link_only search links never pollute price history
        import quotes as quotes_mod
        hist_before = len(quotes_mod.load_quotes(self.test_dir)["price_history"])
        links = run("--mode", "flight", "--links", "--origin", "PVG", "--destination", "NRT", "--depart", "2027-04-09")
        self.assertEqual(links["links"]["flight"]["capability"], "link_only")
        self.assertEqual(len(quotes_mod.load_quotes(self.test_dir)["price_history"]), hist_before)

        # adding an offer without an explicit mode is rejected (flights & stays never bundled)
        (self.test_dir / "nomode.json").write_text(json.dumps({"name": "x", "nightly_rate": 1}), encoding="utf-8")
        r_bad = subprocess.run([sys.executable, "-X", "utf8", cli, "offers", str(trip_file), "--add-json", "nomode.json", "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r_bad.returncode, 0)

        # quotes live in quotes.json only: trip.json bytes untouched; fixed OS lock file is released immediately
        self.assertEqual(trip_file.read_bytes(), trip_bytes)
        self.assertTrue((self.test_dir / "quotes.json").is_file())
        from io_primitives import file_write_lock
        with file_write_lock(self.test_dir / ".quotes.lock", timeout_s=0.5):
            pass

    def test_optional_non_mandatory_stop_labels_end_to_end(self):
        raw = _sample_trip()
        raw["days"][0]["stops"].append({
            "stop_id": "caretta",
            "name": "Caretta 汐留",
            "subtitle": "46F 免费高空夜景展望",
            "local": "カレッタ汐留 · Caretta Shiodome 46F",
            "start": "11:00",
            "end": "11:25",
            "lat": 35.6644,
            "lon": 139.7616,
            "optional": "赶时间或阴天可直接跳过，省 25 分钟",
            "link_from": 2,
            "action": "免费高空眺望湾岸与滨离宫全景",
        })
        trip = normalize_trip(raw)
        rep = validate_trip(trip)
        self.assertTrue(rep.ok, rep.errors)
        # The fixture's free-form "提前14天官网抢票" is advisory. Optional stops add no warnings.
        self.assertEqual([(w.code, w.location) for w in rep.warnings], [("INVALID_BOOKING_DEADLINE", "trip.bookings[1].action_by")])

        md = render_itinerary_markdown(trip)
        self.assertIn("[非必去 · 备选] Caretta 汐留", md)
        self.assertIn("赶时间或阴天可直接跳过，省 25 分钟", md)

        # Also check status-based "非必去·可选" detection in validator & atlas_data
        from atlas_data import atlas_pages_for
        raw2 = _sample_trip()
        raw2["days"][0]["stops"][1]["status"] = "非必去·可选"
        trip2 = normalize_trip(raw2)
        pages = atlas_pages_for(trip2["days"][0])
        self.assertTrue(pages[0]["points"][1].get("optional"))
        # Handbook HTML should render the opt-pill & opt-note-bar cleanly
        from handbook import render_handbook
        html_txt = render_handbook(trip, {"palette": trip.get("_palette") or {}, "art": lambda _: ""})
        self.assertIn("非必去 · 备选", html_txt)
        self.assertIn("择优调整", html_txt)
        self.assertIn("赶时间或阴天可直接跳过，省 25 分钟", html_txt)

    def test_step_destination_not_hijacked_and_markdown_table_intact(self):
        raw = _sample_trip()
        raw["days"][0]["city"] = "东京 · 测试长副标题不应拼进导航"
        raw["days"][0]["stops"][1]["action"] = "第一行说明\n第二行换乘\n第三行免税"
        raw["days"][0]["route_legs"][0]["steps"] = [
            {
                "text": "神线赴羽田 T3",
                "origin": "東京駅",
                "origin_lat": 35.681236,
                "origin_lon": 139.767125,
                "destination": "羽田空港第3ターミナル駅",
                "dest_lat": 35.544632,
                "dest_lon": 139.767598,
                "mode": "transit",
            }
        ]
        trip = normalize_trip(raw)
        from atlas_data import atlas_pages_for
        pages = atlas_pages_for(trip["days"][0])
        legs = build_legs(trip["days"][0], pages[0], 1, region="Japan")
        step_url = legs[0]["steps"][0]["url"]
        self.assertIn("destination=35.544632%2C139.767598", step_url)
        self.assertNotIn("35.659900", step_url)  # must NOT hijack with dst stop (Hamarikyu) coords!
        self.assertNotIn("测试长副标题", step_url)

        md = render_itinerary_markdown(trip)
        self.assertIn("第一行说明<br>第二行换乘<br>第三行免税", md)
        stop_rows = [ln for ln in md.splitlines() if ln.startswith("| 01 |") or ln.startswith("| 02 |")]
        self.assertEqual(len(stop_rows), 2)
        for row in stop_rows:
            self.assertEqual(row.count("|"), 6)

    def test_google_maps_url_encoding_and_android_mobile_handoff(self):
        from urllib.parse import unquote
        # 1. Coordinates must encode comma as %2C per Google Maps URLs spec
        tk_nav = place_nav_links(name="海滨栈道", local="晴海ふ頭公園", city="东京 · 港湾晨景", lat=35.6624, lon=139.7751)
        self.assertIn("35.662400%2C139.775100", tk_nav["google_url"])
        self.assertIn("35.662400%2C139.775100", tk_nav["from_me_url"])
        self.assertNotIn("35.662400,139.775100", tk_nav["google_url"])
        self.assertNotIn("35.662400,139.775100", tk_nav["from_me_url"])

        # 2. Text-only meal links must NOT append day subtitle or bilingual middle-dot garbage
        meal_nav = place_nav_links(
            name="狐狸屋",
            local="きつねや 築地 · Kitsuneya Tsukiji",
            city="东京 · 西区名园二次元、银座与港湾夜景",
            region="Japan",
        )
        decoded_meal = unquote(meal_nav["from_me_url"])
        self.assertNotIn("西区名园", decoded_meal)
        self.assertNotIn("·", decoded_meal)
        self.assertIn("きつねや", decoded_meal)

        # 3. Rendered handbook HTML must strip target=_blank on Android Chrome & WebView,
        # use intent:// ONLY on Android Chrome (with fallback), keep https:// on WebView/WeChat,
        # and show viewer-warn banner in restricted WebView/WeChat.
        trip = normalize_trip(_sample_trip())
        from handbook import render_handbook
        html_path = self.test_dir / "android_nav_check.html"
        html_path.write_text(render_handbook(trip, {"palette": trip.get("_palette") or {}, "art": lambda _: ""}), encoding="utf-8")
        node_exe = shutil.which("node")
        pw_core_dir = (PROJECT_ROOT / "node_modules" / "playwright-core").resolve().as_posix()
        if node_exe and (PROJECT_ROOT / "node_modules" / "playwright-core").exists():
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
  async function probe(ua, isMobile) {
    const ctx = await browser.newContext({ viewport: isMobile ? { width: 390, height: 844 } : { width: 1280, height: 800 }, userAgent: ua, isMobile, hasTouch: isMobile });
    const page = await ctx.newPage();
    await page.route(/^https?:\/\//i, r => r.abort());
    await page.goto(url, { waitUntil: "domcontentloaded" });
    await page.click('.nav-pill[data-view="day-1"]');
    await page.waitForTimeout(150);
    const res = await page.evaluate(() => {
      const links = [...document.querySelectorAll('#day-1 a[href*="google.com/maps"], #day-1 a[href^="intent://"]')];
      const warn = document.getElementById("viewer-warn-banner");
      return {
        count: links.length,
        anyBlankTarget: links.some(a => a.getAttribute("target") === "_blank"),
        firstHref: links[0]?.getAttribute("href") || "",
        warnVisible: Boolean(warn && getComputedStyle(warn).display !== "none"),
      };
    });
    await ctx.close();
    return res;
  }
  const desktop = await probe("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", false);
  const androidChrome = await probe("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", true);
  const androidWebView = await probe("Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/UQ1A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36", true);
  const wechat = await probe("Mozilla/5.0 (Linux; Android 14; V2309A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/126.0.0.0 Mobile Safari/537.36 MicroMessenger/8.0.50", true);
  console.log(JSON.stringify({ desktop, androidChrome, androidWebView, wechat }));
  await browser.close();
})();
""")
            pr = subprocess.run([node_exe, "-e", js, str(html_path)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(pr.returncode, 0, pr.stderr + pr.stdout)
            out = json.loads(pr.stdout.strip().splitlines()[-1])
            self.assertTrue(out["desktop"]["anyBlankTarget"])
            self.assertFalse(out["desktop"]["warnVisible"])
            self.assertFalse(out["androidChrome"]["anyBlankTarget"])
            self.assertTrue(out["androidChrome"]["firstHref"].startswith("intent://www.google.com/maps/"))
            self.assertIn("S.browser_fallback_url=", out["androidChrome"]["firstHref"])
            self.assertFalse(out["androidChrome"]["warnVisible"])
            self.assertFalse(out["androidWebView"]["anyBlankTarget"])
            self.assertTrue(out["androidWebView"]["firstHref"].startswith("https://www.google.com/maps/"))
            self.assertTrue(out["androidWebView"]["warnVisible"])
            self.assertFalse(out["wechat"]["anyBlankTarget"])
            self.assertTrue(out["wechat"]["firstHref"].startswith("https://www.google.com/maps/"))
            self.assertTrue(out["wechat"]["warnVisible"])


# ------------------------------------------------------------------------------------------
# v4.0 solo backpacker CLI integration (import-booking / watch / recheck / sync-calendar / ledger)
# ------------------------------------------------------------------------------------------
_V4_FLIGHT_EML_BODY = "\n".join([
    "您的机票已出票。",
    "Booking reference (PNR): QX7K2P",
    "E-ticket number: 2052345678901",
    "Flight: NH 968",
    "Departure: 2027-04-09 21:30 Shanghai Pudong (PVG) Terminal 2",
    "Arrival: 2027-04-10 01:00 Tokyo Haneda (HND)",
    "Total paid: CNY 1,280.00",
])
_V4_FLIGHT_PDF_LINES = [
    "Itinerary Receipt",
    "Flight No: NH0968",
    "Departure: 09 Apr 2027 21:30 Shanghai Pudong (PVG)",
    "Arrival: 10 Apr 2027 01:00 Tokyo Haneda (HND) Terminal 3",
    "Booking ref: QX7K2P",
    "Total paid: CNY 1,280.00",
]
_V4_HOSTEL_PAY_AT_BODY = "\n".join([
    "Thanks! Your booking is confirmed.",
    "Hostel: Sakura Hostel Asakusa",
    "Check-in: 2027-04-11 from 15:00",
    "Check-out: 2027-04-12 until 11:00",
    "Booking reference: 4817263951",
    "Total price: JPY 3,600",
    "Payment: You will pay at the property. No prepayment needed - you won't be charged now.",
])


def _v4_eml(subject: str, body: str) -> bytes:
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "Example <noreply@example.com>"
    msg["To"] = "solo.traveler@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 06 Apr 2027 10:00:00 +0800"
    msg.set_content(body, charset="utf-8")
    return msg.as_bytes()


def _v4_pdf(lines: list[str]) -> bytes:
    import zlib

    ops = ["BT", "/F1 11 Tf", "72 760 Td"]
    for i, line in enumerate(lines):
        esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if i:
            ops.append("0 -16 Td")
        ops.append(f"({esc}) Tj")
    ops.append("ET")
    content = zlib.compress("\n".join(ops).encode("latin-1"))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


class TestV4SoloCli(unittest.TestCase):
    CLI = str(SCRIPTS_DIR / "travel_cli.py")

    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.test_dir = Path(tempfile.mkdtemp(prefix="unit-test-v4-", dir=CACHE_ROOT))
        self.addCleanup(shutil.rmtree, self.test_dir, True)
        raw = _sample_trip()
        raw["trip_id"] = "trp_v4clitest"
        raw["data_revision"] = 1
        raw["tax_fx_rules"] = {
            "base_currency": "CNY", "local_currency": "JPY", "fx_rate": "0.0478", "fx_as_of": "2027-04-01",
            "tax_free_threshold_minor": 5000, "tax_rate_pct": 10, "handling_fee_pct": "1.55",
            "tipping_rule": "日本无需小费", "source": "测试样本", "verified_at": "2027-04-01",
        }
        self.trip_file = self.test_dir / "trip.json"
        self.trip_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        self.vouchers = self.test_dir / "private" / "vouchers"
        self.vouchers.mkdir(parents=True)

    def run_cli(self, *argv: str, expect: int = 0, check_leak: bool = True) -> dict:
        r = subprocess.run([sys.executable, "-X", "utf8", self.CLI, *argv, "--allow-cache"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, expect, r.stderr + r.stdout)
        if check_leak:
            self.assertNotIn(json.dumps(str(self.test_dir))[1:-1], r.stdout, "v4.0 CLI JSON must not leak absolute local paths")
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def ledger_events(self) -> list[dict]:
        path = self.test_dir / "private" / "ledger.json"
        return json.loads(path.read_text(encoding="utf-8"))["events"] if path.is_file() else []

    def test_import_booking_dry_run_apply_dedup_and_ledger_once(self):
        trip = str(self.trip_file)
        eml = self.vouchers / "nh968.eml"
        eml.write_bytes(_v4_eml("E-ticket receipt NH968", _V4_FLIGHT_EML_BODY))
        pdf = self.vouchers / "nh968.pdf"
        pdf.write_bytes(_v4_pdf(_V4_FLIGHT_PDF_LINES))
        hostel = self.vouchers / "hostel.eml"
        hostel.write_bytes(_v4_eml("Booking confirmed at Sakura Hostel Asakusa", _V4_HOSTEL_PAY_AT_BODY))
        before = self.trip_file.read_bytes()

        # default = dry-run: sanitized preview, nothing written anywhere
        dry = self.run_cli("import-booking", trip, "--file", "private/vouchers/nh968.eml")
        self.assertEqual(dry["mode"], "dry-run")
        self.assertEqual(dry["dedup_action"], "create")
        self.assertEqual(dry["payment_state"], "paid")
        self.assertNotIn("QX7K2P", json.dumps(dry, ensure_ascii=False))
        self.assertNotIn("2052345678901", json.dumps(dry, ensure_ascii=False))
        self.assertEqual(self.trip_file.read_bytes(), before)
        self.assertFalse((self.test_dir / "private" / "vouchers_index.json").exists())
        self.assertFalse((self.test_dir / "private" / "ledger.json").exists())

        # --apply: flight back-filled once + paid receipt lands once in private/ledger.json
        a1 = self.run_cli("import-booking", trip, "--file", str(eml), "--apply")
        self.assertEqual(a1["applied_action"], "create")
        self.assertEqual(a1["ledger"]["status"], "applied")
        self.assertEqual(len(a1["ledger"]["added"]), 1)
        a2 = self.run_cli("import-booking", trip, "--file", str(pdf), "--apply")
        self.assertEqual(a2["applied_action"], "merge")
        self.assertIn(a2["ledger"]["status"], ("noop", "skipped"))
        events = self.ledger_events()
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["amount_minor"], events[0]["currency"], events[0]["source"]), (128000, "CNY", "booking_import"))
        flights = json.loads(self.trip_file.read_text(encoding="utf-8"))["flights"]
        self.assertEqual(len(flights), 1, "EML + PDF of the same order -> exactly one flight")
        self.assertNotIn("QX7K2P", self.trip_file.read_text(encoding="utf-8"))

        # pay-at-property hostel: stay back-filled, ZERO spend recorded
        h = self.run_cli("import-booking", trip, "--file", str(hostel), "--apply")
        self.assertEqual(h["payment_state"], "pay_at_property")
        self.assertEqual(h["ledger"]["status"], "skipped")
        self.assertEqual(len(self.ledger_events()), 1)

        # identical re-apply is a no-op everywhere
        trip_after = self.trip_file.read_bytes()
        again = self.run_cli("import-booking", trip, "--file", str(eml), "--apply")
        self.assertEqual(again["applied_action"], "noop")
        self.assertEqual(self.trip_file.read_bytes(), trip_after)
        self.assertEqual(len(self.ledger_events()), 1)

        # vouchers outside private/ are refused; --dry-run + --apply together is refused
        (self.test_dir / "loose.eml").write_bytes(_v4_eml("x", _V4_FLIGHT_EML_BODY))
        self.run_cli("import-booking", trip, "--file", "loose.eml", expect=1)
        self.run_cli("import-booking", trip, "--file", str(eml), "--dry-run", "--apply", expect=1)

        # pre-departure recheck: offline + manual +120 delay on the imported flight (read-only on trip.json)
        rc = self.run_cli("recheck", trip, "--window", "T-1", "--offline", "--as-of", "2027-04-08", "--flight-delay", "NH968=+120")
        self.assertEqual(rc["window"], "T-1")
        self.assertTrue(rc["offline"])
        self.assertEqual(len(rc["flight_delays"]), 1)
        self.assertEqual(rc["unmatched_delays"], [])
        self.assertFalse(rc["trip_json_touched"])
        self.assertEqual(self.trip_file.read_bytes(), trip_after)
        self.run_cli("recheck", trip, "--offline", "--flight-delay", "NH968=soon", expect=1)

        # calendar: dry-run plans without writing state; --apply --fallback-ics writes a valid .ics
        sc = self.run_cli("sync-calendar", trip)
        self.assertEqual(sc["mode"], "dry-run")
        self.assertGreaterEqual(sc["milestones"], 1)
        self.assertGreaterEqual(sc["counts"]["create"], 1)
        self.assertFalse((self.test_dir / ".review" / "calendar-sync-state.json").exists())
        ap = self.run_cli("sync-calendar", trip, "--apply", "--fallback-ics")
        self.assertEqual(ap["result"]["mode"], "fallback_ics")
        ics = self.test_dir / ap["result"]["ics_path"]
        self.assertTrue(ics.is_file())
        ics_text = ics.read_text(encoding="utf-8")
        self.assertIn("BEGIN:VCALENDAR", ics_text)
        self.assertNotIn("QX7K2P", ics_text)
        self.assertEqual(self.trip_file.read_bytes(), trip_after)

    def test_watch_add_run_fixture_and_schedule_hint(self):
        trip = str(self.trip_file)
        before = self.trip_file.read_bytes()
        # v5.0: default preview writes nothing to quotes.json
        preview_add = self.run_cli("watch", trip, "--add-flight", "--origin", "PVG", "--destination", "HND", "--depart", "2027-03-01",
                                   "--target-price", "1000", "--expires-on", "2027-02-28", "--label", "PVG-HND")
        self.assertEqual(preview_add["mode"], "dry-run")
        self.assertFalse((self.test_dir / "quotes.json").exists())

        added = self.run_cli("watch", trip, "--add-flight", "--origin", "PVG", "--destination", "HND", "--depart", "2027-03-01",
                             "--target-price", "1000", "--expires-on", "2027-02-28", "--label", "PVG-HND", "--apply")
        wid = added["added"]["watch_id"]
        self.assertTrue(wid.startswith("wch_"))
        self.assertEqual(added["added"]["capability"], "live_quote")
        # same terms -> same watch (idempotent)
        self.assertEqual(self.run_cli("watch", trip, "--add-flight", "--origin", "PVG", "--destination", "HND", "--depart", "2027-03-01",
                                      "--target-price", "1000", "--expires-on", "2027-02-28", "--apply")["added"]["watch_id"], wid)
        # hotels must name a live_quote adapter; link_only adapters are refused
        self.run_cli("watch", trip, "--add-hotel", "--destination", "Tokyo", "--checkin", "2027-03-01", "--checkout", "2027-03-02", "--target-price", "200", "--apply", expect=1)

        fixture = {"ok": True, "capability": "live_quote", "fetched_at": "2027-04-16T00:00:00+00:00", "offers": [{
            "adapter": "fli", "capability": "live_quote", "currency": "CNY", "airline": "MU", "flight_no": "MU523",
            "origin": "PVG", "destination": "HND", "depart_local": "2027-03-01T17:30", "baggage_policy": "personal_item_only",
            "fees": {"base_fare": {"amount": 880.0, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"}},
        }]}
        (self.test_dir / "watch-fixture.json").write_text(json.dumps(fixture), encoding="utf-8")
        # default --run without --apply is preview-only (0 fetches, 0 observations)
        prev_run = self.run_cli("watch", trip, "--run", "--force", "--fixture", "watch-fixture.json")
        self.assertEqual(prev_run["mode"], "dry-run")
        self.assertEqual(prev_run["run"]["evaluated"], 0)
        self.assertEqual(self.run_cli("watch", trip, "--list")["watches"][0]["observations"], 0)

        run1 = self.run_cli("watch", trip, "--run", "--force", "--fixture", "watch-fixture.json", "--apply")
        self.assertEqual(run1["run"]["evaluated"], 1)
        self.assertEqual(len(run1["run"]["alerts"]), 1)
        self.assertFalse(run1["run"]["trip_json_touched"])
        run2 = self.run_cli("watch", trip, "--run", "--force", "--fixture", "watch-fixture.json", "--apply")
        self.assertEqual(run2["run"]["alerts"], [], "same price same day -> alert deduped")

        # offline run never invents a price point
        listed_before = self.run_cli("watch", trip, "--list")["watches"][0]["observations"]
        self.run_cli("watch", trip, "--run", "--force", "--offline", "--apply")
        listed = self.run_cli("watch", trip, "--list")["watches"]
        self.assertEqual(listed[0]["observations"], listed_before)
        self.assertEqual(listed[0]["best_price"], 880.0)

        hint = self.run_cli("watch", trip, "--schedule-hint")["schedule_hint"]
        self.assertIn("watch", hint["command"])
        self.assertIn("--run", hint["command"])
        self.assertIn("--apply", hint["command"])
        self.assertTrue(hint["slash_command"].startswith("/schedule"))
        self.assertEqual(self.trip_file.read_bytes(), before, "watch never touches trip.json")
        from io_primitives import file_write_lock
        with file_write_lock(self.test_dir / ".quotes.lock", timeout_s=0.5):
            pass

    def test_merge_ledger_dry_run_apply_idempotent_and_xlsx_summary(self):
        trip = str(self.trip_file)
        draft = {"base_currency": "CNY", "events": [
            {"event_id": "m-001", "ts": "2027-04-10T08:50", "kind": "expense", "amount_minor": 1280, "currency": "JPY",
             "fx_to_base": "0.0478", "category": "餐饮", "note": "筑地早餐", "source": "mobile_draft"},
            {"event_id": "m-002", "ts": "2027-04-10T09:10", "kind": "refund", "amount_minor": 280, "currency": "JPY",
             "fx_to_base": "0.0478", "category": "餐饮", "reverses_event_id": "m-001", "source": "mobile_draft"},
        ]}
        (self.test_dir / "solo-ledger-draft.json").write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        before = self.trip_file.read_bytes()

        dry = self.run_cli("merge-ledger", trip, "solo-ledger-draft.json")
        self.assertEqual(dry["mode"], "dry-run")
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["to_add"], ["m-001", "m-002"])
        self.assertEqual(dry["projected_summary"]["net_base_minor"], 4780)  # 1000 JPY x 0.0478
        self.assertFalse((self.test_dir / "private" / "ledger.json").exists())

        first = self.run_cli("merge-ledger", trip, "solo-ledger-draft.json", "--apply", "--operation-id", dry["operation_id"])
        self.assertEqual(first["status"], "applied")
        self.assertEqual(first["added"], ["m-001", "m-002"])
        self.assertEqual(first["summary"]["spent_base_minor"], 6118)
        self.assertEqual(first["summary"]["refunded_base_minor"], 1338)
        self.assertEqual(first["summary"]["net_base_minor"], 4780)
        second = self.run_cli("merge-ledger", trip, "solo-ledger-draft.json", "--apply")
        self.assertEqual(second["status"], "noop")
        self.assertEqual(sorted(second["skipped_duplicates"]), ["m-001", "m-002"])
        self.assertEqual(len(self.ledger_events()), 2)
        self.assertFalse(any((self.test_dir / "private" / ".ops").glob("op-*.json")))
        # OS-level lock file is intentionally preserved (gitignored fixed inode) and released immediately
        from schema_model import trip_write_lock
        with trip_write_lock(self.test_dir, timeout=0.5):
            pass

        # same event_id with different payload -> conflict (exit 6), nothing written
        bad = json.loads(json.dumps(draft))
        bad["events"][0]["amount_minor"] = 9999
        (self.test_dir / "bad-draft.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        self.run_cli("merge-ledger", trip, "bad-draft.json", expect=2)
        self.run_cli("merge-ledger", trip, "bad-draft.json", "--apply", expect=6)
        self.assertEqual(len(self.ledger_events()), 2)

        summ = self.run_cli("ledger", trip, "--summary")
        self.assertTrue(summ["ledger_exists"])
        self.assertEqual(summ["summary"]["events_count"], 2)
        self.assertNotIn("events", summ)
        self.assertEqual(summ["tax_fx_rules"]["fx_rate"], "0.0478")

        # Fail-closed default: public 扩展导出/ XLSX does NOT pull private/ledger.json unless --include-spend-summary is passed
        ex_pub = self.run_cli("export-extras", trip, "--formats", "xlsx", check_leak=False)
        self.assertNotIn("ledger", ex_pub)
        self.assertNotIn("private_xlsx", ex_pub["files"])
        from openpyxl import load_workbook

        wb_pub = load_workbook(self.test_dir / "扩展导出" / Path(ex_pub["files"]["xlsx"]).name)
        self.assertNotIn("个人实付明细", wb_pub.sheetnames)
        pub_cells = [str(c.value) for row in wb_pub["预算明细"].iter_rows() for c in row if c.value is not None]
        self.assertFalse(any("个人实付" in c for c in pub_cells), "default public XLSX must not inject private ledger spend")
        self.assertFalse(any("筑地早餐" in c for c in pub_cells), "public XLSX must not leak private event notes")

        # Explicit opt-in --include-spend-summary adds aggregated numeric totals only (never per-event notes or detail sheet)
        ex = self.run_cli("export-extras", trip, "--formats", "xlsx", "--include-spend-summary", check_leak=False)
        self.assertEqual(ex["ledger"]["events_count"], 2)
        self.assertTrue(ex["ledger"]["included_in_public_xlsx"])
        self.assertNotIn("private_xlsx", ex["files"])
        wb = load_workbook(self.test_dir / "扩展导出" / Path(ex["files"]["xlsx"]).name)
        self.assertNotIn("个人实付明细", wb.sheetnames, "public 扩展导出/ XLSX must not dump private per-event detail sheet")
        cells = [str(c.value) for row in wb["预算明细"].iter_rows() for c in row if c.value is not None]
        self.assertTrue(any("个人实付" in c for c in cells))
        self.assertTrue(any("净支出" in c for c in cells))
        self.assertFalse(any("筑地早餐" in c for c in cells), "public XLSX must not leak private event notes")

        # Opt-in --private-ledger-detail writes detailed sheet strictly inside private/ without injecting spend into public XLSX
        ex_priv = self.run_cli("export-extras", trip, "--formats", "xlsx", "--private-ledger-detail", check_leak=False)
        self.assertIn("private_xlsx", ex_priv["files"])
        self.assertNotIn("ledger", ex_priv)
        self.assertTrue(ex_priv["files"]["private_xlsx"].startswith("private/"))
        priv_wb = load_workbook(self.test_dir / ex_priv["files"]["private_xlsx"])
        self.assertIn("个人实付明细", priv_wb.sheetnames)
        self.assertEqual(self.trip_file.read_bytes(), before, "ledger never touches trip.json")

        # Cross-trip draft trip_id mismatch is rejected on both dry-run and apply
        wrong_tid = dict(draft, trip_id="trp_other_trip")
        (self.test_dir / "wrong-trip-draft.json").write_text(json.dumps(wrong_tid, ensure_ascii=False), encoding="utf-8")
        self.run_cli("merge-ledger", trip, "wrong-trip-draft.json", expect=1)
        self.run_cli("merge-ledger", trip, "wrong-trip-draft.json", "--apply", expect=1)

    def test_p0_p1_regressions_manifest_missing_gate_pages_and_preview_binding(self):
        from gate import build_manifest_path, record_verify_receipt, verify_receipt_path

        trip = str(self.trip_file)
        # 1) [P0-6] verify MUST fail closed with exit 5 when Build Manifest is missing; receipt ok must be False
        final_dir = self.test_dir / "定稿"
        final_dir.mkdir(parents=True, exist_ok=True)
        html_path = final_dir / "行程总规划.html"
        html_path.write_text("<html><body>stub</body></html>", encoding="utf-8")
        self.assertFalse(build_manifest_path(self.test_dir, "full").exists())
        r_miss = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "verify", trip, "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_miss.returncode, 5, r_miss.stderr + r_miss.stdout)
        miss_info = json.loads(r_miss.stdout)
        self.assertFalse(miss_info["ok"])
        self.assertEqual(miss_info["failures"], ["BUILD_MANIFEST_MISSING"])
        self.assertFalse(miss_info["build_manifest"]["present"])
        self.assertEqual(miss_info["build_manifest"]["pre_check"], "FAIL")
        rec_data = json.loads(verify_receipt_path(self.test_dir, "full").read_text(encoding="utf-8"))
        self.assertFalse(rec_data["ok"])
        self.assertFalse(rec_data["manifest_matched"])
        # Direct record_verify_receipt(ok=True) with missing manifest STILL enforces ok=False
        direct_rec = json.loads(record_verify_receipt(self.test_dir, None, html_path, True, {"dummy": True}).read_text(encoding="utf-8"))
        self.assertFalse(direct_rec["ok"])
        self.assertFalse(direct_rec["manifest_matched"])

        # 2) [P1-2] gate.plan_digest covers atlas_pages[].route_legs override, day.stay_id, and stay cutoffs
        base_trip = _sample_trip()
        base_digest = plan_digest(normalize_trip(json.loads(json.dumps(base_trip))))
        t_page = json.loads(json.dumps(base_trip))
        t_page["days"][0]["atlas_pages"] = [{
            "page": 1,
            "route_legs": [{"from": 1, "to": 2, "arrive_by": "09:20", "anchor_kind": "booked", "duration_min": [8, 12], "buffer_min": 5}],
        }]
        self.assertNotEqual(plan_digest(normalize_trip(t_page)), base_digest, "page-level route_legs override must invalidate V1 digest")
        t_stay_id = json.loads(json.dumps(base_trip))
        t_stay_id["days"][0]["stay_id"] = "other-stay"
        self.assertNotEqual(plan_digest(normalize_trip(t_stay_id)), base_digest, "day.stay_id mutation must invalidate V1 digest")
        t_cutoff = json.loads(json.dumps(base_trip))
        t_cutoff["stays"][0]["free_cancel_until"] = "2027-04-08T23:59+09:00"
        self.assertNotEqual(plan_digest(normalize_trip(t_cutoff)), base_digest, "stay free_cancel_until must invalidate V1 digest")
        t_ci = json.loads(json.dumps(base_trip))
        t_ci["stays"][0]["check_in_until"] = "23:00"
        self.assertNotEqual(plan_digest(normalize_trip(t_ci)), base_digest, "stay check_in_until must invalidate V1 digest")

        # 3) [P0-3 & P1-1] import-booking apply_guard + preview binding (--expected-*-sha) -> exit 6, path-free stderr
        hostel = self.vouchers / "hostel-bind.eml"
        hostel.write_bytes(_v4_eml("Booking confirmed at Sakura Hostel Asakusa", _V4_HOSTEL_PAY_AT_BODY))
        prev_rp = self.run_cli("import-booking", trip, "--file", "private/vouchers/hostel-bind.eml", "--record-payment")
        self.assertTrue(prev_rp["record_payment"])
        self.assertEqual(len(prev_rp["suggested_ledger_events"]), 1)
        guard = prev_rp["apply_guard"]
        self.assertEqual(guard["expected_base_revision"], prev_rp["base_data_revision"])
        self.assertEqual(guard["expected_trip_sha256"], prev_rp["trip_sha256"])
        self.assertEqual(guard["expected_source_sha256"], prev_rp["source_sha256"])
        self.assertTrue(guard["record_payment"])
        # Mutating source or passing stale expected sha MUST block with exit 6
        r_stale_src = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "import-booking", trip, "--file", "private/vouchers/hostel-bind.eml",
             "--apply", "--expected-source-sha", "0" * 64, "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_stale_src.returncode, 6, r_stale_src.stderr + r_stale_src.stdout)
        self.assertNotIn(str(self.test_dir), r_stale_src.stderr)
        # Passing exact apply_guard fields succeeds cleanly
        ok_guard = self.run_cli(
            "import-booking", trip, "--file", "private/vouchers/hostel-bind.eml", "--apply",
            "--expected-base-revision", str(guard["expected_base_revision"]),
            "--expected-trip-sha", guard["expected_trip_sha256"],
            "--expected-source-sha", guard["expected_source_sha256"],
            "--record-payment",
        )
        self.assertEqual(ok_guard["applied_action"], "create")
        self.assertEqual(ok_guard["ledger"]["status"], "applied")
        # Boundary escape on private command prints path-free stderr (no local drive path leak)
        r_esc = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "import-booking", str(PROJECT_ROOT.parent / "outside.json"),
             "--file", "private/vouchers/hostel-bind.eml", "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_esc.returncode, 1)
        self.assertNotIn(str(PROJECT_ROOT), r_esc.stderr)
        self.assertNotIn(str(PROJECT_ROOT).replace("\\", "/"), r_esc.stderr)

        # 4) [P0-6] Receipt-signing race: tamper HTML between post-check and receipt signing -> CLI exits 5 & ok=False
        import argparse
        import contextlib
        import io
        from unittest import mock
        import gate as gate_mod
        from gate import record_build_manifest, record_verify_receipt_checked
        import travel_cli

        from schema_model import load_trip_with_context
        live_trip, _, _ = load_trip_with_context(self.trip_file, allow_cache=True)
        record_build_manifest(self.test_dir, live_trip, variant="full", files={"handbook_html": html_path})
        fake_proc = subprocess.CompletedProcess(["node"], 0, stdout=json.dumps({"ok": True, "failures": [], "checks": {}}), stderr="")

        def tamper_before_sign(*a, **kw):
            html_path.write_text("<html><body>tampered-at-signing</body></html>", encoding="utf-8")
            return record_verify_receipt_checked(*a, **kw)

        stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
        args = argparse.Namespace(trip=self.trip_file, html=None, allow_cache=True)
        with mock.patch.object(travel_cli.subprocess, "run", return_value=fake_proc), \
             mock.patch.object(gate_mod, "record_verify_receipt_checked", side_effect=tamper_before_sign), \
             contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc_race = travel_cli.cmd_verify(args)
        self.assertEqual(rc_race, 5, stderr_buf.getvalue() + stdout_buf.getvalue())
        race_out = json.loads(stdout_buf.getvalue())
        self.assertFalse(race_out["ok"])
        self.assertEqual(race_out["build_manifest"]["post_check"], "FAIL")
        self.assertIn("BUILD_MANIFEST_MISMATCH", race_out["failures"])
        race_rec = json.loads(verify_receipt_path(self.test_dir, "full").read_text(encoding="utf-8"))
        self.assertFalse(race_rec["ok"])
        self.assertFalse(race_rec["manifest_matched"])


# ------------------------------------------------------------------------------------------
# v4.5 solo backpacker CLI integration (advise-route / flight-status / intake / city-cards / archive)
# ------------------------------------------------------------------------------------------
def _v45_sample_trip() -> dict:
    raw = _sample_trip()
    raw["trip_id"] = "trp_v45clitest"
    raw["data_revision"] = 1
    raw["destination"] = "东京"
    raw["flights"] = [
        {
            "flight_id": "flt_nh968",
            "carrier": "NH",
            "flight_no": "NH968",
            "dep_iata": "PVG",
            "arr_iata": "HND",
            "dep_local": "2027-04-09T20:00+08:00",
            "dep_tz": "Asia/Shanghai",
            "arr_local": "2027-04-09T23:30+09:00",
            "arr_tz": "Asia/Tokyo",
            "arr_terminal": "T3",
            "baggage_summary": "仅随身小包 + 登机箱（无托运）",
            "status": "booked",
            "linked_day_ids": ["d1"],
            "official_manage_url": "https://www.ana.co.jp/en/jp/",
        }
    ]
    raw["stays"][0]["check_in_until"] = "23:55"
    raw["stays"][0]["price_note"] = "青旅床位 ¥220/晚"
    raw["tax_fx_rules"] = {
        "base_currency": "CNY",
        "local_currency": "JPY",
        "fx_rate": "0.048",
        "fx_as_of": "2027-04-01",
        "tax_free_threshold_minor": 5000,
        "tax_rate_pct": 10,
        "handling_fee_pct": "1.55",
        "tipping_rule": "日本无需小费",
        "source": "测试样本",
        "verified_at": "2027-04-01",
    }
    raw["destination_brief"] = {
        "visa_rule": "单次旅游电子签，入境前填写 Visit Japan Web",
        "emergency_numbers": [
            {"label": "报警", "number": "110"},
            {"label": "急救/火警", "number": "119"},
        ],
        "embassy_contact": {"name": "中国驻日本大使馆", "phone": "+81-3-6450-2195"},
        "power_plug_voltage": "A 型两孔扁脚 · 100V 50Hz",
        "payment_ratio": "刷卡/Suica 80% + 现金 20%",
        "sim_esim_note": "提前购 eSIM 落地即用",
        "source": "官方旅游局测试样本",
        "verified_at": "2027-04-01",
        "valid_until": "2027-06-01",
    }
    day0 = raw["days"][0]
    day0["day_id"] = "d1"
    # Insert a low-priority optional stop in the same zone BEFORE a hard-booked stop
    day0["stops"] = [
        {
            "stop_id": "tsukiji",
            "name": "筑地场外市场",
            "local": "Tsukiji Outer Market",
            "start": "08:30",
            "end": "09:15",
            "lat": 35.6655,
            "lon": 139.7707,
            "action": "早餐与海鲜丼",
        },
        {
            "stop_id": "tsukiji_shrine_opt",
            "name": "波除稻荷神社",
            "local": "Namiyoke Inari Shrine",
            "start": "09:20",
            "end": "10:05",
            "lat": 35.6648,
            "lon": 139.7695,
            "optional": "非必去：起晚或排队可直接跳过，省 45 分钟",
            "priority": "p4",
            "action": "顺路祈福打卡",
        },
        {
            "stop_id": "hamarikyu",
            "name": "滨离宫恩赐庭园",
            "local": "Hamarikyu Gardens",
            "start": "10:15",
            "end": "11:20",
            "lat": 35.6599,
            "lon": 139.7637,
            "hard_end": True,
            "min_dwell_min": 50,
            "deadline": "11:20 离园",
            "booking_ids": ["sky"],
            "action": "预约场次核心站",
        },
    ]
    day0["route_legs"] = [
        {
            "from": "tsukiji",
            "to": "tsukiji_shrine_opt",
            "mode": "walk",
            "duration_min": [4, 5],
            "buffer_min": 2,
            "basis": "实测步行",
        },
        {
            "from": "tsukiji_shrine_opt",
            "to": "hamarikyu",
            "mode": "walk",
            "arrive_by": "10:15",
            "anchor_label": "预约场次",
            "anchor_kind": "booked",
            "duration_min": [8, 10],
            "buffer_min": 5,
            "basis": "实测步行",
        },
    ]
    return raw


def _v45_make_docx(paragraphs: list[str]) -> bytes:
    import io
    from xml.sax.saxutils import escape as xml_escape
    import zipfile

    body = "".join(f"<w:p><w:r><w:t>{xml_escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


class TestV45SoloCli(unittest.TestCase):
    CLI = str(SCRIPTS_DIR / "travel_cli.py")

    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.work_root = Path(tempfile.mkdtemp(prefix="unit-test-v45-", dir=CACHE_ROOT))
        self.addCleanup(shutil.rmtree, self.work_root, True)
        self.test_dir = self.work_root / "trip-tokyo"
        self.test_dir.mkdir(parents=True)
        self.lib_dir = self.work_root / "library"
        self.trip_file = self.test_dir / "trip.json"
        self.trip_file.write_text(json.dumps(_v45_sample_trip(), ensure_ascii=False, indent=2), encoding="utf-8")
        # Isolated temp copy of preferences.md (NEVER mutate real preferences.md)
        self.prefs_copy = self.work_root / "preferences.md"
        self.prefs_copy.write_text(
            "# 个人旅行偏好（测试副本）\n\n"
            "## 旅行风格与节奏\n- 满配不留白\n\n"
            "## 住宿与餐饮\n- 青旅床位低价优先\n\n"
            "## 预算与预订习惯\n- 单人轻装无托运\n\n"
            "## 交通偏好\n- 公共交通优先\n",
            encoding="utf-8",
        )

    def run_cli(self, *argv: str, expect: int = 0, check_leak: bool = True) -> dict:
        r = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, *argv, "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r.returncode, expect, r.stderr + r.stdout)
        if check_leak:
            self.assertNotIn(json.dumps(str(self.work_root))[1:-1], r.stdout, "v4.5 CLI JSON must not leak absolute local paths")
            self.assertNotIn(str(self.work_root).replace("\\", "/"), r.stdout, "v4.5 CLI JSON must not leak POSIX local paths")
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def test_advise_route_cli_late_rain_optimize_and_read_only(self):
        trip = str(self.trip_file)
        before = self.trip_file.read_bytes()

        late = self.run_cli("advise-route", trip, "--day", "d1", "--scenario", "late", "--delay-min", "45")
        self.assertEqual(late["stage"], "advise-route")
        self.assertTrue(late["ok"])
        self.assertFalse(late["trip_json_touched"])
        plan = late["recommended_plan"]
        dropped_ids = [s.get("stop_id") for s in plan["dropped_stops"]]
        locked_ids = [s.get("stop_id") for s in plan["kept_locked_anchors"]]
        self.assertIn("tsukiji_shrine_opt", dropped_ids)
        self.assertIn("hamarikyu", locked_ids)
        self.assertNotIn("hamarikyu", dropped_ids)
        self.assertTrue(plan["summary_steps"])

        rain = self.run_cli("advise-route", trip, "--day", "d1", "--scenario", "rain")
        self.assertTrue(rain["ok"])
        self.assertGreaterEqual(len(rain["recommended_plan"]["matched_alternatives"]), 1)

        opt = self.run_cli("advise-route", trip, "--day", "d1", "--scenario", "optimize")
        self.assertTrue(opt["ok"])
        self.assertEqual(opt["scenario"], "optimize")
        self.assertEqual(self.trip_file.read_bytes(), before, "advise-route must never mutate trip.json")

    def test_flight_status_cli_record_cascade_and_list(self):
        trip = str(self.trip_file)
        before = self.trip_file.read_bytes()

        # v5.0: default preview computes cascade without writing .review/flight-status.json
        prev = self.run_cli(
            "flight-status", trip,
            "--flight", "NH968",
            "--delay-min", "120",
            "--terminal", "T3",
            "--gate", "108",
            "--source", "manual",
            "--offline",
            "--as-of", "2027-04-08",
        )
        self.assertEqual(prev["stage"], "flight-status")
        self.assertEqual(prev["mode"], "dry-run")
        self.assertFalse((self.test_dir / ".review" / "flight-status.json").exists())

        rec = self.run_cli(
            "flight-status", trip,
            "--flight", "NH968",
            "--delay-min", "120",
            "--terminal", "T3",
            "--gate", "108",
            "--source", "manual",
            "--offline",
            "--as-of", "2027-04-08",
            "--apply",
        )
        self.assertEqual(rec["stage"], "flight-status")
        self.assertEqual(rec["mode"], "apply")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["delay_min"], 120)
        self.assertEqual(rec["status_path"], ".review/flight-status.json")
        self.assertTrue((self.test_dir / ".review" / "flight-status.json").is_file())
        self.assertIn("umetrip", rec["links"])
        self.assertIn("flightaware", rec["links"])
        self.assertGreaterEqual(len(rec["cascade_diffs"]), 1)
        self.assertFalse(rec["trip_json_touched"])
        self.assertEqual(self.trip_file.read_bytes(), before, "flight-status must never mutate trip.json")

        listed = self.run_cli("flight-status", trip, "--list")
        self.assertEqual(listed["mode"], "list")
        self.assertIn("flt_nh968", listed["snapshots"])
        self.assertEqual(listed["snapshots"]["flt_nh968"]["gate"], "108")
        self.assertIn("flt_nh968", listed["official_links"])

    def test_intake_cli_md_and_docx_never_overwrites_trip_json(self):
        before = self.trip_file.read_bytes()
        md_guide = self.work_root / "rough_kansai.md"
        md_guide.write_text(
            "# 关西 2 日速刷笔记\n"
            "目的地：大阪 / 京都\n"
            "## Day 1 2027-04-15 大阪\n"
            "- 09:00 大阪城公园 -> 黑门市场\n"
            "- 午餐：道顿堀拉面\n"
            "- 住宿：难波胶囊旅馆\n",
            encoding="utf-8",
        )
        # v5.0: default preview parses without writing intake_draft.json
        prev_md = self.run_cli("intake", str(md_guide), "--trip-dir", str(self.test_dir), "--title", "关西草案", "--destination", "大阪")
        self.assertEqual(prev_md["mode"], "dry-run")
        self.assertFalse((self.test_dir / "intake_draft.json").exists())

        out_md = self.run_cli("intake", str(md_guide), "--trip-dir", str(self.test_dir), "--title", "关西草案", "--destination", "大阪", "--apply")
        self.assertEqual(out_md["stage"], "intake")
        self.assertEqual(out_md["mode"], "apply")
        self.assertTrue(out_md["ok"])
        self.assertEqual(out_md["draft_path"], "intake_draft.json")
        self.assertTrue(out_md["existing_trip_json_preserved"])
        self.assertFalse(out_md["trip_json_touched"])
        self.assertEqual(out_md["status"], "待核实")
        self.assertTrue(out_md["needs_verification"])
        self.assertEqual(out_md["coord_status"], "missing")
        self.assertEqual(self.trip_file.read_bytes(), before, "intake must NEVER overwrite existing trip.json")

        draft_doc = json.loads((self.test_dir / "intake_draft.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(draft_doc["stats"]["stops"], 1)
        self.assertTrue(all(s["status"] == "待核实" and s["coord_status"] == "missing" for s in draft_doc["candidate_stops"]))

        docx_guide = self.work_root / "rough_kyoto.docx"
        docx_guide.write_bytes(_v45_make_docx([
            "京都一日备忘",
            "Day 1 清水寺 -> 二年坂 -> 伏见稻荷大社",
            "晚餐：先斗町荞麦面",
        ]))
        out_docx = self.run_cli("intake", str(docx_guide), "--trip-dir", str(self.test_dir), "--apply")
        self.assertTrue(out_docx["ok"])
        self.assertEqual(out_docx["source_file"], "rough_kyoto.docx")
        self.assertEqual(self.trip_file.read_bytes(), before)

    def test_city_cards_and_archive_cli_idempotent_and_sha_guarded_prefs(self):
        import contextlib
        import io
        from unittest import mock
        import travel_cli

        trip = str(self.trip_file)
        real_prefs = PROJECT_ROOT / "preferences.md"
        real_prefs_before = real_prefs.read_bytes() if real_prefs.is_file() else None
        real_lib = PROJECT_ROOT / "library"
        real_lib_existed = real_lib.exists()

        # Seed a real solo ledger inside temp trip's private/ so spend_archive & prefs proposals have data
        draft_ledger = {"trip_id": "trp_v45clitest", "base_currency": "CNY", "events": [
            {"event_id": "v45-001", "ts": "2027-04-10T09:00", "kind": "expense", "amount_minor": 3000, "currency": "JPY",
             "fx_to_base": "0.048", "category": "餐饮", "note": "筑地早餐", "source": "mobile_draft"},
        ]}
        (self.test_dir / "ledger-draft.json").write_text(json.dumps(draft_ledger, ensure_ascii=False), encoding="utf-8")
        self.run_cli("merge-ledger", trip, "ledger-draft.json", "--apply")

        # 1) city-cards --archive: default preview writes nothing; --apply writes idempotently
        cc_prev = self.run_cli("city-cards", "--archive", trip, "--visited-date", "2027-04-10", "--library-dir", str(self.lib_dir))
        self.assertEqual(cc_prev["mode"], "dry-run")
        self.assertFalse((self.lib_dir / "city_cards").exists())

        cc1 = self.run_cli("city-cards", "--archive", trip, "--visited-date", "2027-04-10", "--library-dir", str(self.lib_dir), "--apply")
        self.assertEqual(cc1["stage"], "city-cards")
        self.assertEqual(cc1["mode"], "archive")
        self.assertGreater(cc1["added"], 0)
        cc2 = self.run_cli("city-cards", "--archive", trip, "--visited-date", "2027-04-10", "--library-dir", str(self.lib_dir), "--apply")
        self.assertEqual(cc2["added"], 0)
        self.assertEqual(cc2["updated"], 0)

        q_fresh = self.run_cli("city-cards", "--query", "东京", "--as-of", "2027-04-25", "--library-dir", str(self.lib_dir))
        self.assertGreater(q_fresh["count"], 0)
        self.assertEqual(q_fresh["stale_count"], 0)

        q_stale = self.run_cli("city-cards", "--query", "东京", "--as-of", "2027-08-05", "--library-dir", str(self.lib_dir))
        self.assertGreater(q_stale["count"], 0)
        self.assertEqual(q_stale["stale_count"], q_stale["count"])
        self.assertTrue(all(c["needs_reverify"] for c in q_stale["cards"]))

        # 2) Production CLI must refuse --prefs-path (only workspace-root preferences.md is ever allowed)
        r_no_prefs_flag = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "archive", trip, "--propose-prefs", "--prefs-path", str(self.prefs_copy), "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_no_prefs_flag.returncode, 2, r_no_prefs_flag.stderr)

        # 3) archive --recap --checkins (attributed to trip_id + day_id): default preview writes nothing
        checkins = {
            "trip_id": "trp_v45clitest",
            "checkins": [
                {"day_id": "d1", "stop_id": "tsukiji", "state": "visited", "visited_at": "2027-04-10T08:40:00+09:00"},
                {"day_id": "d1", "stop_id": "hamarikyu", "state": "visited", "visited_at": "2027-04-10T10:20:00+09:00"},
            ],
        }
        (self.test_dir / "checkins.json").write_text(json.dumps(checkins), encoding="utf-8")

        ar_prev = self.run_cli("archive", trip, "--recap", "--checkins", "checkins.json", "--library-dir", str(self.lib_dir))
        self.assertEqual(ar_prev["mode"], "dry-run")
        self.assertFalse((self.test_dir / "recap.md").exists())
        self.assertFalse((self.lib_dir / "flights_archive.json").exists())

        # Helper to run cmd_archive in-process with _production_prefs_path pointed to isolated self.prefs_copy
        def run_archive_inproc(*argv: str, expect: int = 0) -> dict:
            parser = travel_cli.build_parser()
            ns = parser.parse_args(["archive", *argv, "--allow-cache"])
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with mock.patch.object(travel_cli, "_production_prefs_path", return_value=self.prefs_copy), \
                 contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = travel_cli.cmd_archive(ns)
            self.assertEqual(rc, expect, err_buf.getvalue() + out_buf.getvalue())
            return json.loads(out_buf.getvalue()) if out_buf.getvalue().strip() else {}

        prefs_before = self.prefs_copy.read_bytes()

        # 4) Combined --recap --apply-prefs with bad SHA OR unknown proposal ID (even with valid SHA!) -> exit 6, ZERO archive writes
        prefs_sha_current = hashlib.sha256(prefs_before).hexdigest()
        run_archive_inproc(
            trip, "--recap", "--checkins", "checkins.json",
            "--apply-prefs", "P-deadbeef0000", "--expected-prefs-sha", "0" * 64,
            "--library-dir", str(self.lib_dir), "--apply",
            expect=6,
        )
        run_archive_inproc(
            trip, "--recap", "--checkins", "checkins.json",
            "--apply-prefs", "P-000000000000", "--expected-prefs-sha", prefs_sha_current,
            "--library-dir", str(self.lib_dir), "--apply",
            expect=6,
        )
        self.assertFalse((self.test_dir / "recap.md").exists(), "failed --apply-prefs must block recap.md write")
        self.assertFalse((self.lib_dir / "flights_archive.json").exists(), "failed --apply-prefs must block library writes")
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before)

        # 5) --recap --apply + --propose-prefs (propose is read-only; unflown booked flight counts 0 flown km)
        ar1 = run_archive_inproc(
            trip, "--recap", "--checkins", "checkins.json", "--propose-prefs",
            "--library-dir", str(self.lib_dir), "--apply",
        )
        self.assertEqual(ar1["stage"], "archive")
        self.assertEqual(ar1["mode"], "apply")
        self.assertEqual(ar1["archive"]["flights_archive"]["total_flights"], 1)
        self.assertEqual(ar1["archive"]["flights_archive"]["total_distance_km"], 0.0, "booked (unflown) flight must not add flown km")
        self.assertEqual(ar1["archive"]["spend_archive"]["trips_count"], 1)
        self.assertGreaterEqual(ar1["archive"]["visits_archive"]["checked_in_count"], 1)
        self.assertTrue((self.test_dir / "recap.md").is_file())
        self.assertTrue((self.lib_dir / "flights_archive.json").is_file())
        self.assertTrue((self.lib_dir / "spend_archive.json").is_file())
        self.assertTrue((self.lib_dir / "visits_archive.json").is_file())
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before, "--propose-prefs must be strictly read-only")

        props = ar1["preferences_proposals"]
        self.assertTrue(props["read_only"])
        self.assertGreaterEqual(len(props["proposals"]), 2)
        p_id0 = props["proposals"][0]["proposal_id"]
        self.assertRegex(p_id0, r"^P-[0-9a-f]{12}$")
        sha = props["prefs_sha256"]

        # 2nd archive run is idempotent
        ar2 = self.run_cli(
            "archive", trip, "--recap", "--checkins", "checkins.json",
            "--library-dir", str(self.lib_dir), "--apply",
        )
        self.assertEqual(ar2["archive"]["flights_archive"]["added"], 0)
        self.assertEqual(ar2["archive"]["flights_archive"]["updated"], 0)
        self.assertEqual(ar2["archive"]["spend_archive"]["added"], 0)
        self.assertEqual(ar2["archive"]["spend_archive"]["updated"], 0)

        # 6) --apply-prefs without SHA or with wrong SHA -> exit 6 & untouched temp preferences.md
        run_archive_inproc(trip, "--apply-prefs", p_id0, "--apply", expect=6)
        run_archive_inproc(trip, "--apply-prefs", p_id0, "--expected-prefs-sha", "0" * 64, "--apply", expect=6)
        self.assertEqual(self.prefs_copy.read_bytes(), prefs_before)

        # 7) --apply-prefs with matching SHA applies ONLY p_id0 (not p_id1) and leaves real files untouched
        ap = run_archive_inproc(
            trip, "--checkins", "checkins.json",
            "--apply-prefs", p_id0, "--expected-prefs-sha", sha,
            "--library-dir", str(self.lib_dir), "--apply",
        )
        self.assertEqual(ap["preferences_applied"]["applied_ids"], [p_id0])
        self.assertTrue(ap["preferences_applied"]["changed"])
        updated_prefs = self.prefs_copy.read_text(encoding="utf-8")
        self.assertIn(props["proposals"][0]["marker"], updated_prefs)
        self.assertNotIn(props["proposals"][1]["marker"], updated_prefs)

        # Verify real preferences.md and real library/ were never touched
        if real_prefs_before is not None:
            self.assertEqual(real_prefs.read_bytes(), real_prefs_before)
        if not real_lib_existed:
            self.assertFalse(real_lib.exists())


# ------------------------------------------------------------------------------------------
# v5.0 schema validator, synthetic sample matrix & everyday shortcuts (late / flight-delay / home)
# ------------------------------------------------------------------------------------------

class TestV5SchemaValidatorAndShortcuts(unittest.TestCase):
    CLI = str(SCRIPTS_DIR / "travel_cli.py")
    SAMPLE_TRIP = PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"

    def setUp(self):
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.work_root = Path(tempfile.mkdtemp(prefix="unit-test-v5cli-", dir=CACHE_ROOT))
        self.addCleanup(shutil.rmtree, self.work_root, True)
        self.trip_dir = self.work_root / "trip-sample"
        shutil.copytree(self.SAMPLE_TRIP.parent, self.trip_dir)
        for gen_dir in ("初稿", "定稿", ".review", ".render-cache"):
            p_gen = self.trip_dir / gen_dir
            if p_gen.exists():
                shutil.rmtree(p_gen, ignore_errors=True)
        self.trip_file = self.trip_dir / "trip.json"
        self.lib_dir = self.work_root / "library"

    def run_cli(self, *argv: str, expect: int = 0) -> dict:
        r = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, *argv, "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r.returncode, expect, r.stderr + r.stdout)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def test_v5_sample_validates_and_parameterized_edge_variants(self):
        raw = json.loads(self.trip_file.read_text(encoding="utf-8"))
        rep = validate_trip(normalize_trip(raw), trip_dir=self.trip_dir)
        self.assertTrue(rep.ok, rep.errors)
        self.assertEqual(rep.stats["days"], 4)
        # Check MANAGE_URL_HAS_QUERY warning on an in-memory copy
        t_q = json.loads(json.dumps(raw, ensure_ascii=False))
        if t_q.get("flights"):
            t_q["flights"][0]["official_manage_url"] = "https://airline.example/manage?pnr=TEST99"
            rep_q = validate_trip(normalize_trip(t_q), trip_dir=self.trip_dir)
            self.assertIn("MANAGE_URL_HAS_QUERY", {w.code for w in rep_q.warnings})

        def mut(fn) -> tuple[set[str], set[str]]:
            c = json.loads(json.dumps(raw))
            fn(c)
            r = validate_trip(normalize_trip(c), trip_dir=self.trip_dir)
            return {e.code for e in r.errors}, {w.code for w in r.warnings}

        # Parameterized edge variants across contracts §1-§6
        cases = [
            ("neg_queue", lambda t: t["days"][0]["stops"][1].update({"queue_service_min": -5}), "INVALID_QUEUE_SERVICE_MIN"),
            ("bad_exit_card", lambda t: t["days"][0]["route_legs"][2].update({"exit_card": {"landmark": "x"}}), "INVALID_EXIT_CARD"),
            ("missing_exit_img", lambda t: t["days"][1]["route_legs"][0]["exit_card"].update({"image": "assets/exits/nope.webp"}), "MISSING_ASSET_FILE"),
            ("fare_no_currency", lambda t: t["days"][0]["route_legs"][0].pop("currency"), "INVALID_CURRENCY"),
            ("neg_fare", lambda t: t["days"][0]["route_legs"][0].update({"fare_minor": -10}), "INVALID_FARE"),
            ("broken_pass_ref", lambda t: t["transit_passes"][0]["covered_legs"].append({"day_id": "d1", "leg_id": "no-such-leg"}), "BROKEN_PASS_LEG_REF"),
            ("pass_bad_window", lambda t: t["transit_passes"][0].update({"valid_until": "2027-04-10T05:00:00+09:00"}), "INVALID_PASS_WINDOW"),
            ("bad_bypass_ref", lambda t: t["days"][0]["bypass_legs"].append({"from": "d1-s01", "to": "nope"}), "BROKEN_BYPASS_REF"),
            ("bad_cabin_kg", lambda t: t["flights"][1].update({"baggage": {"cabin_kg": 0}}), "INVALID_CABIN_KG"),
            ("bad_return_fid", lambda t: t["shopping_meta"].update({"return_flight_id": "flt-missing"}), "BROKEN_RETURN_FLIGHT_REF"),
            ("neg_weight", lambda t: t["shopping"][0]["items"][0].update({"weight_g": -1}), "INVALID_WEIGHT"),
            ("dup_legacy_id", lambda t: t.update({"legacy_trip_ids": ["trp_demo_tyo4d"]}), "INVALID_LEGACY_TRIP_IDS"),
            # R2 P1-03: duplicate day_id, meal_id, cand_id
            ("dup_day_id", lambda t: t["days"][1].update({"day_id": "d1"}), "DUPLICATE_DAY_ID"),
            ("dup_meal_id", lambda t: t["days"][0]["meals"][1].update({"meal_id": "d1-m01"}), "DUPLICATE_MEAL_ID"),
            ("dup_cand_id", lambda t: t["days"][0]["meals"][0]["picks"][1].update({"cand_id": "d1-m01-c01"}), "DUPLICATE_CAND_ID"),
            # R2 P1-11: page-local from/to conflicts with explicit to_stop_id (Astra counterexample: page [C,D], 1->2 with to_stop_id=B)
            ("page_leg_id_conflict", lambda t: t["days"][0].update({
                "atlas_pages": [{
                    "points": [
                        {"stop_id": "d1-s03", "name": "待乳山圣天"},
                        {"stop_id": "d1-s04", "name": "晴空塔天望甲板"},
                    ],
                    "route_legs": [
                        {"from": 1, "to": 2, "from_stop_id": "d1-s03", "to_stop_id": "d1-s02", "mode": "walk"},
                    ],
                }]
            }), "LEG_REF_CONFLICT"),
        ]
        for label, fn, expected_err in cases:
            with self.subTest(case=label):
                errs, _ = mut(fn)
                self.assertIn(expected_err, errs)

        # R2 P1-03: meal_id colliding with stop_id on same day -> ENTITY_ID_COLLISION WARN
        _, warns_coll = mut(lambda t: t["days"][0]["meals"][0].update({"meal_id": "d1-s01"}))
        self.assertIn("ENTITY_ID_COLLISION", warns_coll)

    def test_v5_shortcuts_late_and_flight_delay_and_verify_source_tamper(self):
        trip = str(self.trip_file)
        before = self.trip_file.read_bytes()

        # 1) late shortcut: thin read-only wrapper over advise-route
        late = self.run_cli("late", trip, "--day", "d1", "--delay-min", "45")
        self.assertEqual(late["stage"], "late")
        self.assertEqual(late["delegated_to"], "advise-route")
        self.assertTrue(late["ok"])
        self.assertFalse(late["trip_json_touched"])
        self.assertEqual(self.trip_file.read_bytes(), before)

        # 2) flight-delay shortcut: default preview writes nothing; cross-midnight +1d works; --apply commits
        fd_prev = self.run_cli("flight-delay", trip, "MU523", "--eta", "00:20+1d", "--offline")
        self.assertEqual(fd_prev["stage"], "flight-delay")
        self.assertEqual(fd_prev["mode"], "dry-run")
        self.assertFalse((self.trip_dir / ".review" / "flight-status.json").exists())

        fd_app = self.run_cli("flight-delay", trip, "MU523", "--eta", "00:20+1d", "--gate", "42", "--offline", "--apply")
        self.assertEqual(fd_app["mode"], "apply")
        self.assertTrue((self.trip_dir / ".review" / "flight-status.json").is_file())
        self.assertEqual(self.trip_file.read_bytes(), before)

        # 3) verify source-digest check: editing trip.json after manifest creation exits 5
        from gate import record_build_manifest
        final_dir = self.trip_dir / "定稿"
        final_dir.mkdir(parents=True, exist_ok=True)
        html_path = final_dir / "行程总规划.html"
        html_path.write_text("<html><body>stub</body></html>", encoding="utf-8")
        raw = json.loads(self.trip_file.read_text(encoding="utf-8"))
        record_build_manifest(self.trip_dir, normalize_trip(raw), variant="full", files={"handbook_html": html_path})
        raw["title"] = "篡改后的标题"
        self.trip_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        r_tamper = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "verify", trip, "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_tamper.returncode, 5, r_tamper.stderr + r_tamper.stdout)
        out_t = json.loads(r_tamper.stdout)
        self.assertFalse(out_t["ok"])
        self.assertEqual(out_t["build_manifest"]["source_pre_check"], "FAIL")

    def test_v5_shortcut_home_preview_apply_idempotent_and_cross_trip_rejected(self):
        trip = str(self.trip_file)
        pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_demo_tyo4d",
            "data_revision": 1,
            "exported_at": "2027-04-14T03:00:00Z",
            "ledger": {
                "schema": "solo-ledger-draft/v1",
                "trip_id": "trp_demo_tyo4d",
                "base_currency": "CNY",
                "events": [
                    {"event_id": "hp-001", "ts": "2027-04-10T08:00", "kind": "expense", "amount_minor": 1000,
                     "currency": "JPY", "fx_to_base": "0.0478", "category": "餐饮", "note": "浅草饭团", "source": "mobile_draft"},
                ],
            },
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "visited_at": "2027-04-10T07:00:00+09:00"},
                {"day_id": "d1", "stop_id": "d1-s03", "state": "skipped"},
            ],
            "meal_choices": [{"day_id": "d1", "meal_id": "d1-m01", "cand_id": "d1-m01-c01"}],
            "purchases": [{"item_id": "sh-01", "qty": 1}],
            "flown_flight_ids": ["flt-out"],
        }
        pack_file = self.trip_dir / "trip-pack.json"
        pack_file.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")

        prev = self.run_cli("home", trip, "trip-pack.json", "--library-dir", str(self.lib_dir))
        self.assertEqual(prev["stage"], "home")
        self.assertEqual(prev["mode"], "dry-run")
        self.assertTrue(prev["ok"])
        self.assertFalse((self.trip_dir / "private" / "ledger.json").exists())
        self.assertFalse((self.lib_dir / "visits_archive.json").exists())

        app1 = self.run_cli("home", trip, "trip-pack.json", "--library-dir", str(self.lib_dir), "--apply")
        self.assertEqual(app1["mode"], "apply")
        self.assertTrue(app1["ok"])
        self.assertTrue((self.trip_dir / "private" / "ledger.json").is_file())
        self.assertTrue((self.lib_dir / "visits_archive.json").is_file())

        # Re-importing the exact same pack is idempotent (0 new ledger events)
        app2 = self.run_cli("home", trip, "trip-pack.json", "--library-dir", str(self.lib_dir), "--apply")
        self.assertTrue(app2["ok"])
        self.assertEqual(len(app2["ledger"].get("added") or []), 0)

        # Cross-trip pack is rejected
        bad_pack = json.loads(json.dumps(pack))
        bad_pack["trip_id"] = "trp_wrong_trip"
        bad_pack["ledger"]["trip_id"] = "trp_wrong_trip"
        (self.trip_dir / "wrong-pack.json").write_text(json.dumps(bad_pack), encoding="utf-8")
        r_bad = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "home", trip, "wrong-pack.json", "--library-dir", str(self.lib_dir), "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertNotEqual(r_bad.returncode, 0)

    def test_r2_p1_12_final_blocks_junction_output_subdir_cleanup(self):
        """R2 P1-12: if 定稿/插画路线图 is a Windows junction to an external folder, final must refuse and never delete victim PNGs."""
        if sys.platform != "win32":
            self.skipTest("NTFS junction check is Windows-specific")
        from gate import record_draft_receipt

        victim_dir = self.work_root / "victim-outside"
        victim_dir.mkdir(parents=True)
        victim_png = victim_dir / "keep-me.png"
        victim_png.write_bytes(b"PNG-VICTIM")

        # Create minimal valid draft receipt so final reaches output-dir handling
        draft_dir = self.trip_dir / "初稿"
        draft_dir.mkdir(parents=True, exist_ok=True)
        pdf_p, png_p, html_p = draft_dir / "方案.pdf", draft_dir / "总路线图.png", draft_dir / "路线互动图.html"
        for p in (pdf_p, png_p, html_p):
            p.write_bytes(b"stub")
        raw = json.loads(self.trip_file.read_text(encoding="utf-8"))
        record_draft_receipt(
            self.trip_dir,
            normalize_trip(raw),
            {"proposal_pdf": pdf_p, "overview_png": png_p, "interactive_map_html": html_p},
        )

        final_dir = self.trip_dir / "定稿"
        final_dir.mkdir(parents=True, exist_ok=True)
        junc = final_dir / "插画路线图"
        mk = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(victim_dir)], capture_output=True, text=True)
        if mk.returncode != 0:
            self.skipTest(f"mklink /J unavailable: {mk.stderr}")
        self.addCleanup(lambda: subprocess.run(["cmd", "/c", "rmdir", str(junc)], capture_output=True) if junc.exists() else None)

        r = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "final", str(self.trip_file), "--confirmed", "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertNotEqual(r.returncode, 0, "final must refuse junction output subdir")
        self.assertTrue(victim_png.is_file(), "victim PNG outside trip_dir must NEVER be deleted")
        self.assertEqual(victim_png.read_bytes(), b"PNG-VICTIM")

    def test_r2_p0_02_merge_ledger_blocks_existing_other_trip_ledger_and_p0_03_archive_preserves_home(self):
        """R2 P0-02 (existing ledger belongs to trip B) + P0-03 (plain archive preserves home flown/visited facts)."""
        trip = str(self.trip_file)
        # P0-02: existing private/ledger.json belongs to trip B; draft & trip belong to trp_v5sample -> refuse preview & apply!
        priv_dir = self.trip_dir / "private"
        priv_dir.mkdir(parents=True, exist_ok=True)
        other_ledger = {
            "schema": "solo-ledger/v1",
            "trip_id": "trp_other_trip_B",
            "base_currency": "CNY",
            "events": [
                {"event_id": "b-001", "ts": "2026-11-01T10:00", "kind": "expense", "amount_minor": 5000,
                 "currency": "CNY", "fx_to_base": "1", "base_currency": "CNY", "base_amount_minor": 5000,
                 "category": "餐饮", "note": "B trip meal", "source": "manual"},
            ],
        }
        led_path = priv_dir / "ledger.json"
        led_path.write_text(json.dumps(other_ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        led_before = led_path.read_bytes()

        draft_a = {
            "schema": "solo-ledger-draft/v1",
            "trip_id": "trp_demo_tyo4d",
            "base_currency": "CNY",
            "events": [
                {"event_id": "a-001", "ts": "2027-04-10T08:00", "kind": "expense", "amount_minor": 1000,
                 "currency": "JPY", "fx_to_base": "0.0478", "category": "餐饮", "note": "A trip meal", "source": "mobile_draft"},
            ],
        }
        (self.trip_dir / "draft-a.json").write_text(json.dumps(draft_a, ensure_ascii=False), encoding="utf-8")
        for extra in ([], ["--apply"]):
            r_cross = subprocess.run(
                [sys.executable, "-X", "utf8", self.CLI, "merge-ledger", trip, "draft-a.json", *extra, "--allow-cache"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertNotEqual(r_cross.returncode, 0, f"merge-ledger {extra} must refuse existing ledger belonging to another trip")
        self.assertEqual(led_path.read_bytes(), led_before)

        # Clean foreign ledger so P0-03 home -> plain archive test starts fresh
        led_path.unlink()

        # P0-03: home --apply confirms flown flight + visited city; plain archive --recap --apply MUST preserve them!
        pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_demo_tyo4d",
            "data_revision": 1,
            "exported_at": "2027-04-14T03:00:00Z",
            "ledger": {"schema": "solo-ledger-draft/v1", "trip_id": "trp_demo_tyo4d", "base_currency": "CNY", "events": []},
            "checkins": [
                {"day_id": "d1", "stop_id": "d1-s01", "state": "visited", "visited_at": "2027-04-10T07:00:00+09:00"},
            ],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": ["flt-out"],
        }
        (self.trip_dir / "pack-p03.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
        h1 = self.run_cli("home", trip, "pack-p03.json", "--library-dir", str(self.lib_dir), "--apply")
        self.assertTrue(h1["ok"])
        km_after_home = h1["archive"]["flights_archive"]["total_distance_km"]
        checked_after_home = h1["archive"]["visits_archive"]["checked_in_count"]
        self.assertGreater(km_after_home, 1000)
        self.assertGreaterEqual(checked_after_home, 1)

        # Now run plain archive --recap --apply with NO --checkins -> must preserve flown km & visited cities!
        ar = self.run_cli("archive", trip, "--recap", "--library-dir", str(self.lib_dir), "--apply")
        self.assertEqual(ar["archive"]["flights_archive"]["total_distance_km"], km_after_home)
        self.assertEqual(ar["archive"]["visits_archive"]["checked_in_count"], checked_after_home)

    def test_v501_validator_cand_id_collision_and_formal_soft_warns(self):
        """v5.0.1 P1: explicit vs derived cand_id collision -> ERROR; formal <2 meal picks / missing shopping image -> WARN; the Tokyo demo stays error-free."""
        # 1) Explicit vs derived cand_id collision (both orders)
        t_col1 = _sample_trip()
        t_col1["days"][0]["meals"][0]["meal_id"] = "lunch"
        t_col1["days"][0]["meals"][0]["picks"][0]["cand_id"] = "lunch-c02"
        t_col1["days"][0]["meals"][0]["picks"][1].pop("cand_id", None)
        rep1 = validate_trip(normalize_trip(t_col1))
        self.assertFalse(rep1.ok)
        self.assertIn("DUPLICATE_CAND_ID", {e.code for e in rep1.errors})

        t_col2 = _sample_trip()
        t_col2["days"][0]["meals"][0]["meal_id"] = "lunch"
        t_col2["days"][0]["meals"][0]["picks"][0].pop("cand_id", None)
        t_col2["days"][0]["meals"][0]["picks"][1]["cand_id"] = "lunch-c01"
        rep2 = validate_trip(normalize_trip(t_col2))
        self.assertFalse(rep2.ok)
        self.assertIn("DUPLICATE_CAND_ID", {e.code for e in rep2.errors})

        # 2) Formal trip (<2 meal picks, missing shopping image) -> soft WARNs
        t_formal = _sample_trip()
        day2 = json.loads(json.dumps(t_formal["days"][0]))
        day2["day_id"] = "d2"
        day2["date"] = "2027-04-11"
        day2["meals"][0]["picks"] = day2["meals"][0]["picks"][:1]
        t_formal["days"].append(day2)
        rep_f = validate_trip(normalize_trip(t_formal))
        self.assertTrue(rep_f.ok, rep_f.errors)
        wcodes = {w.code for w in rep_f.warnings}
        self.assertIn("INSUFFICIENT_MEAL_PICKS", wcodes)
        self.assertIn("MISSING_SHOPPING_IMAGE", wcodes)

        # 3) Demo showcase trip stays 0 ERROR
        demo_path = PROJECT_ROOT / "trips" / "demo-tokyo-yokohama-4d" / "trip.json"
        if demo_path.is_file():
            from schema_model import load_trip_with_context

            dm_trip, _, dm_res = load_trip_with_context(demo_path)
            rep_dm = validate_trip(dm_trip, trip_dir=dm_res.parent)
            self.assertTrue(rep_dm.ok, rep_dm.errors)
            self.assertEqual(len(rep_dm.errors), 0)

    def test_v501_verify_blocks_empty_checks_and_help_mentions_412(self):
        """v5.0.1 P0-G1 + P2: empty checks:{} MUST exit non-zero in cmd_verify; verify --help includes 412."""
        import io
        from unittest import mock
        import travel_cli

        parser = travel_cli.build_parser()
        r_help = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "verify", "--help"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r_help.returncode, 0)
        self.assertIn("412", r_help.stdout)

        # Build a valid draft + final handbook in scratch dir
        trip = str(self.trip_file)
        self.run_cli("draft", trip, "--no-basemaps")
        self.run_cli("final", trip, "--confirmed", "--decision", "v501-verify-test")

        fake_empty = subprocess.CompletedProcess(
            args=["node"], returncode=0, stdout=json.dumps({"ok": True, "checks": {}}), stderr=""
        )
        ns = parser.parse_args(["verify", trip, "--allow-cache"])
        buf = io.StringIO()
        with mock.patch.object(travel_cli.subprocess, "run", return_value=fake_empty), \
             mock.patch("sys.stdout", buf):
            rc = travel_cli.cmd_verify(ns)
        self.assertNotEqual(rc, 0, "cmd_verify must reject empty checks:{}")
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertTrue(any("MISSING_CHECK:" in f for f in payload.get("failures") or []))

    def test_v501_manifest_only_png_cleanup_and_render_cache_prune(self):
        """v5.0.1 P0-G2 + cache-prune: final preserves user-placed PNGs, deletes only stale manifest PNGs, and cache-prune keeps active + last N builds."""
        import os
        import time

        trip = str(self.trip_file)
        self.run_cli("draft", trip, "--no-basemaps")
        self.run_cli("final", trip, "--confirmed", "--decision", "build-1")

        xhs_dir = self.trip_dir / "定稿" / "插画路线图"
        user_png = xhs_dir / "user-hand-drawn-bonus.png"
        user_png.write_bytes(b"\x89PNG\r\n\x1a\nUSER-PNG")

        # Register a synthetic stale PNG inside previous build manifest to verify ONLY registered stale PNGs are cleaned
        mf_path = self.trip_dir / ".review" / "build-manifest-full.json"
        mf_data = json.loads(mf_path.read_text(encoding="utf-8"))
        stale_png = xhs_dir / "99_stale_registered_纯地图.png"
        stale_png.write_bytes(b"\x89PNG\r\n\x1a\nSTALE")
        mf_data["files"]["xhs_map_posters[99]"] = {
            "path": "定稿/插画路线图/99_stale_registered_纯地图.png",
            "sha256": hashlib.sha256(stale_png.read_bytes()).hexdigest(),
            "bytes": stale_png.stat().st_size,
        }
        mf_path.write_text(json.dumps(mf_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # Re-run final -> user PNG MUST stay, manifest-registered stale PNG MUST be removed
        self.run_cli("final", trip, "--confirmed", "--decision", "build-2")
        self.assertTrue(user_png.is_file(), "final MUST NOT delete user-placed PNG not in previous manifest")
        self.assertEqual(user_png.read_bytes(), b"\x89PNG\r\n\x1a\nUSER-PNG")
        self.assertFalse(stale_png.exists(), "final MUST clean stale PNG registered in previous manifest")

        # Seed 3 old legacy build clusters in .render-cache/ plus a non-cache file
        cache_dir = self.trip_dir / ".render-cache"
        now = time.time()
        old_files = []
        for age_idx, age_sec in enumerate((3600, 7200, 10800), 1):
            p = cache_dir / f"xhs-map-legacy00000000000{age_idx}.png"
            p.write_bytes(b"\x89PNG\r\n\x1a\n" + (b"X" * (1024 * age_idx)))
            os.utime(p, (now - age_sec, now - age_sec))
            old_files.append(p)
        keep_note = cache_dir / "README.txt"
        keep_note.write_text("keep me", encoding="utf-8")

        # Dry-run preview deletes nothing
        prev = self.run_cli("cache-prune", trip, "--keep-builds", "2", "--brief")
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["mode"], "dry-run")
        self.assertEqual(prev["deleted_count"], 0)
        self.assertGreaterEqual(prev["candidate_count"], 2)
        for p in old_files:
            self.assertTrue(p.is_file())

        # Apply deletes expired legacy PNGs while preserving active manifest PNGs & README.txt
        applied = self.run_cli("cache-prune", trip, "--keep-builds", "2", "--apply")
        self.assertTrue(applied["ok"])
        self.assertEqual(applied["mode"], "apply")
        self.assertGreaterEqual(applied["deleted_count"], 2)
        self.assertGreater(applied["reclaimed_bytes"], 0)
        self.assertTrue(keep_note.is_file(), "non-cache file must never be deleted")
        # Re-running cache-prune is idempotent
        again = self.run_cli("cache-prune", trip, "--keep-builds", "2", "--apply")
        self.assertEqual(again["deleted_count"], 0)

    def test_v501_export_cjs_blocks_escape_target(self):
        """v5.0.1 P0-G2: export.cjs refuses screenshot targets escaping allowedRoot."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node missing")
        export_cjs = SCRIPTS_DIR / "export.cjs"
        src_html = self.trip_dir / "tiny.html"
        src_html.write_text("<html><body>hi</body></html>", encoding="utf-8")
        escape_target = self.trip_dir.parent / "escaped-shot.png"
        jobs_file = self.trip_dir / "bad-jobs.json"
        jobs_file.write_text(
            json.dumps([{
                "url": src_html.as_uri(),
                "target": str(escape_target),
                "allowedRoot": str(self.trip_dir),
                "width": 320,
                "height": 200,
                "kind": "poster",
            }]),
            encoding="utf-8",
        )
        proc = subprocess.run([node, str(export_cjs), str(jobs_file)], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(proc.returncode, 0, "export.cjs must refuse target escaping allowedRoot")
        self.assertFalse(escape_target.exists())

    def test_v501_lazy_imports_brief_flags_and_kml_export(self):
        """v5.0.1: lazy imports keep startup lean, --brief trims output on 5 commands, and export-extras wires KML."""
        # 1) Verify lazy import count in a clean subprocess
        probe = (
            "import json, sys; from pathlib import Path; "
            f"sd = {str(SCRIPTS_DIR)!r}; sys.path.insert(0, sd); "
            "import travel_cli; "
            "mods = sorted(m for m, mod in sys.modules.items() if getattr(mod, '__file__', None) and sd.lower() in str(mod.__file__).lower()); "
            "print(json.dumps(mods))"
        )
        r_lazy = subprocess.run([sys.executable, "-X", "utf8", "-c", probe], capture_output=True, text=True, encoding="utf-8", check=True)
        loaded_mods = json.loads(r_lazy.stdout)
        self.assertLessEqual(len(loaded_mods), 5, f"Expected lazy CLI startup <= 5 project modules, got {loaded_mods}")
        for heavy in ("booking_import", "calendar_sync", "quotes", "recap", "handbook", "route_advice", "recheck"):
            self.assertNotIn(heavy, loaded_mods)

        # 2) --brief on late, advise-route, recheck --offline, flight-delay, home
        trip = str(self.trip_file)
        late_full = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "late", trip, "--day", "d1", "--delay-min", "45", "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
        late_brief_raw = subprocess.run(
            [sys.executable, "-X", "utf8", self.CLI, "late", trip, "--day", "d1", "--delay-min", "45", "--brief", "--allow-cache"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout
        self.assertLess(len(late_brief_raw), len(late_full) * 0.7)
        self.assertTrue(json.loads(late_brief_raw).get("brief"))

        ar_b = self.run_cli("advise-route", trip, "--day", "d1", "--scenario", "late", "--delay-min", "45", "--brief")
        self.assertTrue(ar_b.get("brief"))

        rc_b = self.run_cli("recheck", trip, "--offline", "--brief")
        self.assertTrue(rc_b.get("brief"))
        self.assertFalse((self.trip_dir / ".review" / "recheck-cache.json").exists(), "standalone recheck must not write cache by default")

        fd_b = self.run_cli("flight-delay", trip, "flt-out", "--delay-min", "60", "--offline", "--brief")
        self.assertTrue(fd_b.get("brief"))
        self.assertNotIn("official_links", fd_b)

        pack = {
            "schema": "trip-pack/v1",
            "trip_id": "trp_demo_tyo4d",
            "data_revision": 1,
            "exported_at": "2027-04-14T03:00:00Z",
            "ledger": {"schema": "solo-ledger-draft/v1", "trip_id": "trp_demo_tyo4d", "base_currency": "CNY", "events": []},
            "checkins": [],
            "meal_choices": [],
            "purchases": [],
            "flown_flight_ids": [],
        }
        (self.trip_dir / "pack-brief.json").write_text(json.dumps(pack), encoding="utf-8")
        hm_b = self.run_cli("home", trip, "pack-brief.json", "--library-dir", str(self.lib_dir), "--brief")
        self.assertTrue(hm_b.get("brief"))

        # 3) KML export wired via export-extras
        ex = self.run_cli("export-extras", trip, "--formats", "kml")
        kml_path = Path(ex["files"]["kml"])
        self.assertTrue(kml_path.is_file())
        kml_txt = kml_path.read_text(encoding="utf-8")
        self.assertIn("<kml", kml_txt)
        self.assertIn("<Folder>", kml_txt)

    def test_v501_signoff_p0g_verify_blocks_missing_covered_pairs_tab_ids_and_flat_pass(self):
        """Astra sign-off P0-G: deleting coveredPairs, deleting tabIds+coveredPairs, or sending flat PASS MUST fail cmd_verify."""
        import io
        from unittest import mock
        import travel_cli

        trip = str(self.trip_file)
        self.run_cli("draft", trip, "--no-basemaps")
        self.run_cli("final", trip, "--confirmed", "--decision", "signoff-p0g")
        parser = travel_cli.build_parser()

        full_checks = {
            "viewportSweep": {
                "total": 32,
                "passed": 32,
                "widthsTested": [360, 390, 412, 1440],
                "tabIds": ["overview", "day-1", "day-2", "day-3", "day-4", "map-view", "shopping", "prep"],
                "tabCount": 8,
            },
            "mobileDay1Screen1": {"hasPosterStage": True, "mapCollapsed": True, "firstItemTop": 400},
            "navFromCurrentLocation": {"badOrigin": [], "badMissingOrEmpty": [], "badHotspotTarget": [], "badHotspotCoords": []},
            "mealSingleSelect": {"hasChoice": True, "visibleRows": 1, "swapVisible": True},
            "doneAutoGroup": {"groupBarCount": 1, "groupedHiddenCount": 2},
            "darkModeToggle": "dark",
            "offlineMap": {"hasLeaflet": True, "markers": 1, "polylines": 1, "badMapCardNav": []},
        }

        # Case 1: coveredPairs deleted, 32/32 counts kept
        case1 = {"ok": True, "checks": json.loads(json.dumps(full_checks))}
        # Case 2: both tabIds and coveredPairs deleted
        case2_checks = json.loads(json.dumps(full_checks))
        case2_checks["viewportSweep"].pop("tabIds", None)
        case2 = {"ok": True, "checks": case2_checks}
        # Case 3: flat PASS fields with no structured checks object
        case3 = {
            "ok": True,
            "viewport_sweep": "PASS",
            "nav_from_current_location": "PASS",
            "mobile_day1_screen1": "PASS",
            "meal_single_select": "PASS",
            "done_auto_group": "PASS",
            "dark_mode_toggle": "PASS",
            "offline_map": "PASS",
            "source_digest": "PASS",
        }

        for label, report_obj in (("missing-coveredPairs", case1), ("missing-tabIds-and-coveredPairs", case2), ("flat-pass", case3)):
            fake_proc = subprocess.CompletedProcess(["node"], 0, stdout=json.dumps(report_obj), stderr="")
            ns = parser.parse_args(["verify", trip, "--allow-cache"])
            buf = io.StringIO()
            with mock.patch.object(travel_cli.subprocess, "run", return_value=fake_proc), mock.patch("sys.stdout", buf):
                rc = travel_cli.cmd_verify(ns)
            self.assertNotEqual(rc, 0, f"P0-G must fail non-zero for {label}")
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"], f"P0-G output ok must be False for {label}")
            rec = json.loads((self.trip_dir / ".review" / "verify-receipt-full.json").read_text(encoding="utf-8"))
            self.assertFalse(rec["ok"], f"P0-G receipt ok must be False for {label}")

    def test_v501_signoff_p1_final_preserves_manual_files_in_exec_dir(self):
        """Astra sign-off P1: final without --with-exec-cards must NEVER rmtree manual user files inside 定稿/详细执行图/."""
        trip = str(self.trip_file)
        self.run_cli("draft", trip, "--no-basemaps")
        self.run_cli("final", trip, "--confirmed", "--decision", "signoff-p1-base")

        exec_dir = self.trip_dir / "定稿" / "详细执行图"
        exec_dir.mkdir(parents=True, exist_ok=True)
        manual_png = exec_dir / "manual-user-card.png"
        manual_png.write_bytes(b"\x89PNG\r\n\x1a\nMANUAL-EXEC")
        gen_png = exec_dir / "01_generated_exec.png"
        gen_png.write_bytes(b"\x89PNG\r\n\x1a\nGEN-EXEC")

        # Register ONLY gen_png in previous Build Manifest
        mf_path = self.trip_dir / ".review" / "build-manifest-full.json"
        mf_data = json.loads(mf_path.read_text(encoding="utf-8"))
        mf_data["files"]["exec_cards[1]"] = {
            "path": "定稿/详细执行图/01_generated_exec.png",
            "sha256": hashlib.sha256(gen_png.read_bytes()).hexdigest(),
            "bytes": gen_png.stat().st_size,
        }
        mf_path.write_text(json.dumps(mf_data, ensure_ascii=False, indent=2), encoding="utf-8")

        # Re-run final WITHOUT --with-exec-cards -> gen_png removed, manual_png preserved!
        self.run_cli("final", trip, "--confirmed", "--decision", "signoff-p1-rebuild")
        self.assertFalse(gen_png.exists(), "manifest-registered stale exec card should be cleaned")
        self.assertTrue(manual_png.is_file(), "manual user PNG in 详细执行图/ must NEVER be deleted")
        self.assertEqual(manual_png.read_bytes(), b"\x89PNG\r\n\x1a\nMANUAL-EXEC")

        # If manual file is removed and only a manifest-registered exec card remains, empty dir is cleaned cleanly
        manual_png.unlink()
        gen_png.write_bytes(b"\x89PNG\r\n\x1a\nGEN-EXEC-2")
        mf_data = json.loads(mf_path.read_text(encoding="utf-8"))
        mf_data["files"]["exec_cards[1]"] = {
            "path": "定稿/详细执行图/01_generated_exec.png",
            "sha256": hashlib.sha256(gen_png.read_bytes()).hexdigest(),
            "bytes": gen_png.stat().st_size,
        }
        mf_path.write_text(json.dumps(mf_data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.run_cli("final", trip, "--confirmed", "--decision", "signoff-p1-empty-dir")
        self.assertFalse(exec_dir.exists(), "empty 详细执行图/ should be removed after cleaning manifest-registered files")

    def test_v501_signoff_p0e_draft_interactive_map_scrubs_order_url_and_order_id(self):
        """Astra sign-off P0-E: V1 interactive map HTML must contain zero order PDF URL/token and zero labeled order ID."""
        raw = json.loads(self.trip_file.read_text(encoding="utf-8"))
        raw["days"][0]["stops"][0]["action"] = (
            "取票入场 https://ota.example/order/view/ABCDEF.pdf?token=MARKER7 订单编号：998875544112"
        )
        self.trip_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        self.run_cli("draft", str(self.trip_file), "--no-basemaps")
        imap_html = (self.trip_dir / "初稿" / "路线互动图.html").read_text(encoding="utf-8")
        self.assertNotIn("ABCDEF.pdf", imap_html)
        self.assertNotIn("MARKER7", imap_html)
        self.assertNotIn("998875544112", imap_html)


if __name__ == "__main__":
    unittest.main()
