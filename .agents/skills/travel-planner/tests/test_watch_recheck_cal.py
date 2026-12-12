"""v4.0 tests: quotes.py price watches, recheck.py pre-departure recheck, calendar_sync.py idempotent sync."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import calendar_sync  # noqa: E402
from calendar_sync import (  # noqa: E402
    CalendarListIncompleteError,
    CalendarResponseLost,
    CalendarUnsupportedUpdateError,
    GCalendarCLIProvider,
    apply_calendar_sync,
    build_calendar_milestones,
    event_travel_uid,
    load_state,
    logical_key,
    plan_calendar_sync,
)
from proposal import render_quotes_section  # noqa: E402
from quotes import (  # noqa: E402
    add_flight_offer,
    add_hotel_offer,
    add_watch,
    fetch_live_fli_offers,
    list_watches,
    load_quotes,
    quotes_path,
    rank_flight_offers,
    rank_hotel_offers,
    run_watches,
    save_quotes,
    watch_schedule_hint,
)
from recheck import parse_flight_delays, parse_open_meteo_payload, run_recheck  # noqa: E402
from route_legs import effective_day_legs  # noqa: E402
from schema_model import normalize_trip  # noqa: E402
from time_calc import is_tbd_date  # noqa: E402
from validator import validate_trip  # noqa: E402


def make_trip() -> dict:
    return {
        "schema_version": 2,
        "trip_id": "trp_test01",
        "title": "东京极限背包测试",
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
                "status": "booked",
                "free_cancel_until": "2027-04-01",
                "linked_day_ids": ["d1"],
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
        "bookings": [
            {"id": "bk-ghibli", "name": "吉卜力美术馆", "action_by": "2026-11-10 10:00 放票", "zone": "Asia/Tokyo"},
            {"id": "bk-tbd", "name": "待定预约", "action_by": "出发前一周"},
        ],
        "assumptions": [
            {
                "topic": "浅草寺开放时间",
                "detail": "06:30 开门",
                "valid_until": "2026-11-20",
                "entity_ids": ["d2-s01"],
                "fallback_option_id": "d2-alt-rain",
                "fallback": "改走室内线",
            },
            {"topic": "Suica 余额", "recheck_policy": "T-3"},
            {"topic": "还新鲜的假设", "valid_until": "2027-09-01"},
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
                    {"from": "d1-s01", "to": "d1-s02", "mode": "train", "line": "京急线直通浅草线", "duration_min": [35, 40], "last_departure": "23:59"}
                ],
                "alternatives": [
                    {"option_id": "d1-alt-delay", "when": "航班晚点错过末班车", "plan": "羽田 T3 2F 过夜，05:26 首班京急出发"}
                ],
            },
            {
                "day_id": "d2",
                "date": "2027-04-11",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stops": [
                    {"stop_id": "d2-s01", "name": "浅草寺", "start": "06:30", "end": "08:30", "lat": 35.7148, "lon": 139.7967},
                    {"stop_id": "d2-s02", "name": "teamLab", "start": "10:00", "lat": 35.6491, "lon": 139.7898},
                ],
                "route_legs": [
                    {"from": "d2-s01", "to": "d2-s02", "mode": "metro", "arrive_by": "10:00", "anchor_kind": "booked",
                     "anchor_label": "teamLab 预约入场", "duration_min": 30, "buffer_min": 10, "basis": "官方换乘时刻"}
                ],
                "alternatives": [
                    {"option_id": "d2-alt-rain", "when": "下雨", "plan": "改去室内 teamLab + 上野博物馆"},
                    {"option_id": "d2-alt-late", "when": "体力不支", "plan": "睡到 9 点"},
                ],
            },
            {
                "day_id": "d3",
                "date": "D3",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stops": [{"stop_id": "d3-s01", "name": "待定站", "start": "09:00", "lat": 35.68, "lon": 139.76}],
            },
        ],
    }


def write_trip(trip_dir: Path, trip: dict) -> Path:
    trip_dir.mkdir(parents=True, exist_ok=True)
    p = trip_dir / "trip.json"
    p.write_text(json.dumps(trip, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# quotes.py watches
# ---------------------------------------------------------------------------

def fli_result(price: float, *, unknown_taxes_price: float | None = None, capability: str = "live_quote") -> dict:
    offers = [{
        "adapter": "fli", "capability": "live_quote", "currency": "CNY", "airline": "MU", "flight_no": "MU523",
        "origin": "PVG", "destination": "HND", "depart_local": "2027-04-10T17:30",
        "baggage_policy": "unknown",
        "fees": {"base_fare": {"amount": price, "status": "extra"}, "taxes_fees": {"amount": 0.0, "status": "included"},
                 "extra_bag_fee": {"amount": None, "status": "unknown"}},
    }]
    if unknown_taxes_price is not None:
        offers.append({
            "adapter": "fli", "capability": "live_quote", "currency": "CNY", "airline": "XX", "flight_no": "XX1",
            "origin": "PVG", "destination": "HND", "depart_local": "2027-04-10T17:30",
            "baggage_policy": "unknown",
            "fees": {"base_fare": {"amount": unknown_taxes_price, "status": "extra"}, "taxes_fees": {"amount": None, "status": "unknown"}},
        })
    return {"ok": True, "capability": capability, "fetched_at": "2026-11-01T00:00:00+00:00", "offers": offers, "error": ""}


class CountingFetcher:
    def __init__(self, result=None, exc: Exception | None = None):
        self.result = result
        self.exc = exc
        self.calls = 0

    def __call__(self, watch):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return copy.deepcopy(self.result)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-demo-city"
        self.trip_path = write_trip(self.trip_dir, make_trip())
        self.trip_sha = sha(self.trip_path)

    def tearDown(self):
        self._tmp.cleanup()

    def _add(self, **kw):
        params = dict(mode="flight", target_price=1000, query={"origin": "pvg", "destination": "HND", "depart_date": "2027-04-10"},
                      expires_on="2027-04-01", label="上海→羽田")
        params.update(kw)
        return add_watch(self.trip_dir, **params)

    def test_add_watch_stable_id_and_idempotent(self):
        w1 = self._add()
        self.assertTrue(w1["watch_id"].startswith("wch_"))
        self.assertTrue(w1["terms_fingerprint"].startswith("sha256:"))
        self.assertEqual(w1["status"], "active")
        self.assertEqual(w1["alert_history"], [])
        self.assertEqual(w1["capability"], "live_quote")
        w2 = self._add(target_price=900)
        self.assertEqual(w1["watch_id"], w2["watch_id"])
        self.assertEqual(len(list_watches(self.trip_dir)), 1)
        self.assertEqual(list_watches(self.trip_dir)[0]["target_price"], 900.0)
        # v3.5 offer APIs keep watches intact (normalize preserves watches[])
        data = load_quotes(self.trip_dir)
        save_quotes(self.trip_dir, data)
        self.assertEqual(len(list_watches(self.trip_dir)), 1)

    def test_target_alert_triggers_once_and_dedups(self):
        self._add()
        fetch = CountingFetcher(fli_result(950, unknown_taxes_price=500))
        r1 = run_watches(self.trip_dir, fetcher=fetch, now="2026-11-01T01:00:00+00:00")
        self.assertEqual(len(r1["alerts"]), 1)
        self.assertEqual(r1["alerts"][0]["price"], 950.0)  # unknown-tax 500 candidate ignored
        r2 = run_watches(self.trip_dir, fetcher=fetch, now="2026-11-01T07:00:00+00:00")
        self.assertEqual(r2["alerts"], [])
        self.assertTrue(r2["results"][0]["deduped"])
        w = list_watches(self.trip_dir)[0]
        self.assertEqual(len(w["alert_history"]), 1)
        self.assertEqual(w["observations"][0]["ignored_unknown_fee"], 1)
        self.assertEqual(w["last_price"], 950.0)
        self.assertEqual(sha(self.trip_path), self.trip_sha)

    def test_drop_pct_alert(self):
        self._add(target_price=None, drop_pct=10)
        run_watches(self.trip_dir, fetcher=CountingFetcher(fli_result(1200)), now="2026-11-01T01:00:00+00:00")
        r = run_watches(self.trip_dir, fetcher=CountingFetcher(fli_result(1000)), now="2026-11-02T01:00:00+00:00")
        self.assertEqual(len(r["alerts"]), 1)
        self.assertEqual(list_watches(self.trip_dir)[0]["baseline_price"], 1200.0)

    def test_expired_watch_stops_fetching(self):
        self._add()
        fetch = CountingFetcher(fli_result(950))
        r = run_watches(self.trip_dir, fetcher=fetch, now="2027-04-08T00:00:00+00:00")
        self.assertEqual(fetch.calls, 0)
        self.assertEqual(r["expired"], [list_watches(self.trip_dir)[0]["watch_id"]])
        self.assertEqual(list_watches(self.trip_dir)[0]["status"], "expired")
        run_watches(self.trip_dir, fetcher=fetch, now="2027-04-09T00:00:00+00:00")
        self.assertEqual(fetch.calls, 0)

    def test_link_only_rejected_and_never_in_history(self):
        with self.assertRaises(ValueError):
            self._add(query={"adapter": "google_flights", "origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"})
        # A hand-edited link_only watch is skipped by run_watches without any price point
        data = load_quotes(self.trip_dir)
        data["watches"] = [{"watch_id": "wch_link", "mode": "flight", "adapter": "skyscanner", "capability": "link_only",
                            "status": "active", "query": {}, "currency": "CNY", "target_price": 9999, "timezone": "Asia/Shanghai",
                            "observations": [], "alert_history": []}]
        save_quotes(self.trip_dir, data)
        fetch = CountingFetcher(fli_result(100))
        r = run_watches(self.trip_dir, fetcher=fetch, now="2026-11-01T00:00:00+00:00")
        self.assertEqual(fetch.calls, 0)
        self.assertEqual(r["results"][0]["status"], "skipped")
        w = list_watches(self.trip_dir)[0]
        self.assertEqual(w["observations"], [])
        self.assertEqual(w["alert_history"], [])
        # A live watch whose adapter degrades to link_only records nothing either
        self._add()
        r2 = run_watches(self.trip_dir, fetcher=CountingFetcher(fli_result(100, capability="link_only")), now="2026-11-01T00:00:00+00:00")
        live = [w for w in list_watches(self.trip_dir) if w["watch_id"] != "wch_link"][0]
        self.assertEqual(live["observations"], [])
        self.assertEqual(r2["alerts"], [])
        self.assertEqual(live["consecutive_failures"], 1)

    def test_missed_run_no_backfill_and_backoff(self):
        self._add(target_price=500)
        run_watches(self.trip_dir, fetcher=CountingFetcher(fli_result(950)), now="2026-11-01T00:00:00+00:00")
        # PC asleep for 3 days -> exactly one new observation, no fabricated points
        run_watches(self.trip_dir, fetcher=CountingFetcher(fli_result(940)), now="2026-11-04T00:00:00+00:00")
        w = list_watches(self.trip_dir)[0]
        self.assertEqual(len(w["observations"]), 2)
        self.assertEqual(w["observations"][1]["gap_minutes_since_last_success"], 3 * 24 * 60)
        self.assertEqual(w["last_success_at"], "2026-11-04T00:00:00+00:00")
        # failure -> backoff recorded; immediate re-run is skipped without fetching
        boom = CountingFetcher(exc=ConnectionError("offline"))
        run_watches(self.trip_dir, fetcher=boom, now="2026-11-04T06:00:00+00:00")
        w = list_watches(self.trip_dir)[0]
        self.assertEqual(w["consecutive_failures"], 1)
        self.assertEqual(w["backoff_minutes"], 30)
        self.assertIn("offline", w["last_error"])
        self.assertEqual(len(w["observations"]), 2)
        r = run_watches(self.trip_dir, fetcher=boom, now="2026-11-04T06:10:00+00:00")
        self.assertEqual(boom.calls, 1)
        self.assertEqual(r["results"][0]["status"], "backoff")
        self.assertEqual(sha(self.trip_path), self.trip_sha)
        # v5.0: fixed OS kernel lock file persists (gitignored) and is released immediately
        from io_primitives import file_write_lock
        with file_write_lock(self.trip_dir / ".quotes.lock", timeout_s=0.5):
            pass

    def test_schedule_hint(self):
        self._add()
        hint = watch_schedule_hint(self.trip_path)
        self.assertIn("watch", hint["command"])
        self.assertIn("--run", hint["command"])
        self.assertEqual(len(hint["cron"].split()), 5)
        self.assertEqual(hint["active_watch_count"], 1)
        self.assertTrue(hint["slash_command"].startswith("/schedule"))
        self.assertTrue(quotes_path(self.trip_dir).is_file())


# ---------------------------------------------------------------------------
# recheck.py
# ---------------------------------------------------------------------------

def rainy_fetcher(calls: list):
    def fetch(lat, lon, start, end):
        calls.append(start)
        wet = start == "2027-04-11"
        return parse_open_meteo_payload(
            {"timezone": "Asia/Tokyo", "daily": {
                "time": [start], "weathercode": [63 if wet else 1], "temperature_2m_max": [11.0], "temperature_2m_min": [4.0],
                "precipitation_sum": [12.5 if wet else 0.0], "precipitation_probability_max": [85 if wet else 10]}},
            lat=lat, lon=lon, fetched_at="2026-11-30T00:00:00+00:00")
    return fetch


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-demo-city"
        self.trip_path = write_trip(self.trip_dir, make_trip())
        self.trip_sha = sha(self.trip_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_parse_flight_delays(self):
        self.assertEqual(parse_flight_delays(["flt_01=+120", "NH967=+90", "MU1=+1h30m", "X=-15"]),
                         {"flt_01": 120, "NH967": 90, "MU1": 90, "X": -15})
        self.assertEqual(parse_flight_delays({"a": 30}), {"a": 30})
        self.assertEqual(parse_flight_delays(None), {})
        with self.assertRaises(ValueError):
            parse_flight_delays(["flt_01"])

    def test_rainy_forecast_flags_day_and_recommends_b_plan(self):
        calls: list = []
        res = run_recheck(make_trip(), trip_dir=self.trip_dir, weather_fetcher=rainy_fetcher(calls), as_of="2027-04-05", write_cache=True)
        self.assertEqual(res["weather"]["status"], "live")
        self.assertIn("d3", res["weather"]["skipped_tbd"])
        self.assertNotIn("D3", calls)
        self.assertEqual(sorted(calls), ["2027-04-10", "2027-04-11"])
        rain = [d for d in res["diffs"] if d["category"] == "weather"]
        self.assertEqual(len(rain), 1)
        self.assertEqual(rain[0]["affected_days"], ["d2"])
        self.assertEqual([b["option_id"] for b in rain[0]["suggested_b_plan"]], ["d2-alt-rain"])
        self.assertTrue((self.trip_dir / ".review" / "recheck-cache.json").is_file())
        self.assertEqual(sha(self.trip_path), self.trip_sha)

    def test_offline_fallback_returns_cached_snapshot(self):
        run_recheck(make_trip(), trip_dir=self.trip_dir, weather_fetcher=rainy_fetcher([]), as_of="2027-04-05", write_cache=True)

        def must_not_fetch(*a, **k):
            raise AssertionError("offline mode must not fetch")

        res = run_recheck(make_trip(), trip_dir=self.trip_dir, weather_fetcher=must_not_fetch, offline=True, as_of="2027-04-06")
        w = res["weather"]
        self.assertEqual(w["status"], "stale_cache")
        self.assertTrue(w["stale"])
        self.assertTrue(w["cached_at"])
        self.assertTrue(all(d["source"] == "cache" for d in w["days"]))
        rain = [d for d in res["diffs"] if d["category"] == "weather"]
        self.assertTrue(rain and rain[0]["stale"])
        # fetch failure (not offline) also falls back to cache
        res2 = run_recheck(make_trip(), trip_dir=self.trip_dir, weather_fetcher=lambda *a: {"ok": False, "error": "dns"}, as_of="2027-04-06")
        self.assertEqual(res2["weather"]["status"], "stale_cache")
        self.assertTrue(res2["weather"]["errors"])

    def test_flight_delay_cascade(self):
        base = run_recheck(make_trip(), offline=True, flight_delays=["flt_01=+0"], as_of="2026-11-30")
        self.assertFalse([d for d in base["diffs"] if d["category"] in ("missed_last_transit", "late_checkin")])

        res = run_recheck(make_trip(), offline=True, flight_delays=["flt_01=+120"], as_of="2026-11-30")
        cats = {d["category"]: d for d in res["diffs"]}
        self.assertIn("missed_last_transit", cats)
        miss = cats["missed_last_transit"]
        self.assertEqual(miss["severity"], "high")
        self.assertIn("d1", miss["affected_days"])
        self.assertIn("flt_01", miss["affected_entities"])
        self.assertTrue(any(isinstance(b, dict) and b["option_id"] == "d1-alt-delay" for b in miss["suggested_b_plan"]))
        self.assertIn("late_checkin", cats)
        self.assertEqual(cats["late_checkin"]["severity"], "high")
        self.assertIn("stay-1", cats["late_checkin"]["affected_entities"])
        self.assertIn("rest_compressed", cats)
        self.assertIn("d2-s01", cats["rest_compressed"]["affected_entities"])
        rep = res["flight_delays"][0]
        self.assertEqual(rep["new_arr"], "2027-04-10 23:30")
        self.assertEqual(rep["earliest_leave_airport"], "2027-04-11 00:15")
        self.assertFalse(res["ok"])
        # match by flight_no as well
        res_no = run_recheck(make_trip(), offline=True, flight_delays=["MU523=+120"], as_of="2026-11-30")
        self.assertTrue(any(d["category"] == "missed_last_transit" for d in res_no["diffs"]))

    def test_expired_assumptions_reported(self):
        res = run_recheck(make_trip(), offline=True, window="T-3", as_of="2027-04-07")
        titles = {a["title"]: a for a in res["assumptions"]}
        self.assertTrue(titles["浅草寺开放时间"]["expired"])
        self.assertIn("Suica 余额", titles)  # recheck_policy matches window
        self.assertNotIn("还新鲜的假设", titles)
        diff = next(d for d in res["diffs"] if d["category"] == "assumption" and d.get("expired"))
        self.assertEqual(diff["severity"], "high")
        self.assertEqual(diff["affected_entities"], ["d2-s01"])
        self.assertEqual(diff["affected_days"], ["d2"])
        self.assertTrue(any(isinstance(b, dict) and b.get("option_id") == "d2-alt-rain" for b in diff["suggested_b_plan"]))


# ---------------------------------------------------------------------------
# calendar_sync.py
# ---------------------------------------------------------------------------

class MockProvider:
    """In-memory calendar. list_managed_events deliberately returns EVERY event so the
    sync engine itself must filter unmanaged personal events."""

    def __init__(self, events: list[dict] | None = None):
        self.events: dict[str, dict] = {e["id"]: copy.deepcopy(e) for e in (events or [])}
        self.n = 0
        self.lose_next_create_response = False
        self.creates = self.updates = self.deletes = 0

    def is_available(self) -> bool:
        return True

    def list_managed_events(self, calendar_id):
        return [copy.deepcopy(e) for e in self.events.values()]

    def create_event(self, calendar_id, event):
        self.n += 1
        self.creates += 1
        eid = f"evt{self.n:03d}"
        self.events[eid] = dict(copy.deepcopy(event), id=eid)
        if self.lose_next_create_response:
            self.lose_next_create_response = False
            raise CalendarResponseLost("socket timeout after server committed")
        return {"id": eid}

    def update_event(self, calendar_id, event_id, event):
        self.updates += 1
        assert event_id in self.events
        self.events[event_id] = dict(copy.deepcopy(event), id=event_id)
        return {"id": event_id}

    def delete_event(self, calendar_id, event_id):
        self.deletes += 1
        del self.events[event_id]

    def managed(self):
        return [e for e in self.events.values() if event_travel_uid(e)]


PERSONAL = {"id": "personal-1", "summary": "牙医复诊", "start": "2027-04-10T10:00:00+08:00", "end": "2027-04-10T11:00:00+08:00", "description": "私人"}
FAKE_MARKER = {"id": "personal-2", "summary": "[Travel] 我自己手建的提醒", "start": "2027-04-06", "end": "2027-04-07", "all_day": True, "description": "no uid line"}


class CalendarSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2027-04-demo-city"
        self.trip = make_trip()
        self.trip_path = write_trip(self.trip_dir, self.trip)
        self.trip_sha = sha(self.trip_path)

    def tearDown(self):
        self._tmp.cleanup()

    def test_logical_key_and_milestones_skip_tbd(self):
        uid = logical_key("trp_test01", "flt_01", "departure")
        self.assertEqual(uid, "trp_test01:flt_01:departure:1@travel.local")
        ms = build_calendar_milestones(self.trip)
        kinds = {(m["entity_id"], m["milestone_kind"]) for m in ms}
        self.assertIn(("bk-ghibli", "action-by"), kinds)
        self.assertIn(("flt_01", "departure"), kinds)
        self.assertIn(("flt_01", "checkin"), kinds)
        self.assertIn(("flt_01", "free-cancel"), kinds)
        self.assertIn(("stay-1", "check-in"), kinds)
        self.assertTrue(any(k == "leave-by" for _, k in kinds))
        self.assertFalse(any(e == "bk-tbd" or e.startswith("d3") for e, _ in kinds))
        dep = next(m for m in ms if m["milestone_kind"] == "departure")
        self.assertEqual(dep["start"], "2027-04-10T17:30+08:00")
        leave = next(m for m in ms if m["milestone_kind"] == "leave-by")
        self.assertEqual(leave["start"], "2027-04-11T09:20+09:00")
        ghibli = next(m for m in ms if m["entity_id"] == "bk-ghibli")
        self.assertEqual(ghibli["start"], "2026-11-10T10:00+09:00")
        self.assertTrue(all(m["summary"].startswith("[Travel]") for m in ms))
        # deterministic
        self.assertEqual([m["payload_hash"] for m in ms], [m["payload_hash"] for m in build_calendar_milestones(make_trip())])

    def test_dry_run_writes_nothing(self):
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, remote_events=[PERSONAL])
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["counts"]["create"], len(plan["milestones"]))
        self.assertEqual(plan["unmanaged_untouched"], 1)
        self.assertFalse((self.trip_dir / ".review" / "calendar-sync-state.json").exists())

    def test_double_apply_idempotent_and_personal_untouched(self):
        prov = MockProvider([PERSONAL, FAKE_MARKER])
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir)
        n = len(plan["milestones"])
        r1 = apply_calendar_sync(plan, prov, trip_dir=self.trip_dir)
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(r1["counts"]["create"], n)
        self.assertEqual(len(prov.managed()), n)
        r2 = apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertEqual(r2["counts"]["create"], 0)
        self.assertEqual(r2["counts"]["skip"], n)
        self.assertEqual(prov.creates, n)
        self.assertEqual(len(prov.managed()), n)
        self.assertEqual(prov.events["personal-1"], PERSONAL)
        self.assertEqual(prov.events["personal-2"], FAKE_MARKER)
        self.assertEqual(r2["unmanaged_untouched"], 2)
        state = load_state(self.trip_dir)
        self.assertEqual(state["calendar_id"], "primary")
        self.assertEqual(len(state["events"]), n)
        self.assertTrue(all(v["remote_event_id"] and v["status"] == "synced" for v in state["events"].values()))
        self.assertEqual(sha(self.trip_path), self.trip_sha)

    def test_create_response_lost_retry_no_duplicates(self):
        prov = MockProvider([PERSONAL])
        prov.lose_next_create_response = True
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir)
        n = len(plan["milestones"])
        r = apply_calendar_sync(plan, prov, trip_dir=self.trip_dir)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["outcomes"].get("adopted_after_lost_response"), 1)
        self.assertEqual(len(prov.managed()), n)
        uids = [event_travel_uid(e) for e in prov.managed()]
        self.assertEqual(len(uids), len(set(uids)))
        # crash before state was written: lost state must still not duplicate (lookup by travel_uid)
        (self.trip_dir / ".review" / "calendar-sync-state.json").unlink()
        r2 = apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertEqual(r2["counts"]["create"], 0)
        self.assertEqual(len(prov.managed()), n)

    def test_reschedule_updates_and_cancel_deletes(self):
        prov = MockProvider([PERSONAL])
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        n = len(prov.managed())
        moved = make_trip()
        moved["flights"][0]["dep_local"] = "2027-04-10T19:00"
        moved["flights"][0]["arr_local"] = "2027-04-10T23:00"
        r = apply_calendar_sync(plan_calendar_sync(moved, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertEqual(r["counts"]["update"], 2)  # departure + derived check-in reminder
        self.assertEqual(r["counts"]["create"], 0)
        dep_uid = logical_key("trp_test01", "flt_01", "departure")
        dep_ev = next(e for e in prov.managed() if event_travel_uid(e) == dep_uid)
        self.assertEqual(dep_ev["start"], "2027-04-10T19:00+08:00")
        self.assertEqual(len(prov.managed()), n)

        cancelled = copy.deepcopy(moved)
        cancelled["flights"][0]["status"] = "cancelled"
        plan = plan_calendar_sync(cancelled, trip_dir=self.trip_dir, remote_events=prov.list_managed_events("primary"))
        self.assertEqual(plan["counts"]["delete"], 3)
        r2 = apply_calendar_sync(plan, prov, trip_dir=self.trip_dir)
        self.assertEqual(r2["counts"]["delete"], 3)
        self.assertEqual(len(prov.managed()), n - 3)
        self.assertFalse(any(event_travel_uid(e).startswith("trp_test01:flt_01:") for e in prov.managed()))
        self.assertEqual(prov.events["personal-1"], PERSONAL)
        state = load_state(self.trip_dir)
        self.assertEqual(state["events"][dep_uid]["status"], "deleted")

    def test_other_trip_managed_events_untouched(self):
        other = {"id": "other-1", "summary": "[Travel] 别的行程", "start": "2027-01-01", "end": "2027-01-02", "all_day": True,
                 "extendedProperties": {"private": {"travelUid": "trp_other:x:y:1@travel.local"}}}
        prov = MockProvider([other])
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertIn("other-1", prov.events)

    def test_offline_fallback_writes_ics(self):
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir)
        unavailable = GCalendarCLIProvider(binary="definitely-not-gcalendar-xyz")
        self.assertFalse(unavailable.is_available())
        r = apply_calendar_sync(plan, unavailable, trip_dir=self.trip_dir)
        self.assertEqual(r["mode"], "fallback_ics")
        ics = Path(r["ics_path"])
        self.assertTrue(ics.is_file())
        text = ics.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("BEGIN:VCALENDAR"))
        self.assertTrue(text.rstrip().endswith("END:VCALENDAR"))
        for m in plan["milestones"]:
            self.assertIn(f"UID:{m['travel_uid']}", text)
        self.assertNotIn("D3", text)

        class OfflineProvider(MockProvider):
            def list_managed_events(self, calendar_id):
                raise OSError("network unreachable")

        target = self.trip_dir / "扩展导出" / "custom.ics"
        r2 = apply_calendar_sync(plan, OfflineProvider(), trip_dir=self.trip_dir, fallback_ics_path=target)
        self.assertEqual(r2["mode"], "fallback_ics")
        self.assertTrue(target.is_file())
        self.assertFalse((self.trip_dir / ".review" / "calendar-sync-state.json").exists())

    def test_binding_mismatch_refused(self):
        prov = MockProvider()
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir, calendar_id="calendar-test@example.com")
        self.assertTrue(plan["binding_mismatch"])
        r = apply_calendar_sync(plan, prov, trip_dir=self.trip_dir)
        self.assertFalse(r["ok"])
        self.assertIn("已绑定", r["error"])

    def test_missing_trip_id_refuses_remote_apply_but_allows_fallback_ics(self):
        legacy = make_trip()
        legacy.pop("trip_id", None)
        plan = plan_calendar_sync(legacy, trip_dir=self.trip_dir)
        self.assertFalse(plan["has_persisted_trip_id"])
        self.assertTrue(plan["requires_migrate_ids"])
        self.assertTrue(any("migrate-ids" in w for w in plan["warnings"]))

        prov = MockProvider()
        r_remote = apply_calendar_sync(plan, prov, trip_dir=self.trip_dir)
        self.assertFalse(r_remote["ok"])
        self.assertTrue(r_remote.get("requires_migrate_ids"))
        self.assertEqual(prov.creates, 0)
        self.assertEqual(prov.deletes, 0)

        # Offline / fallback .ics still works cleanly and emits exact binary UTF-8 CRLF (no \r\r\n)
        unavailable = GCalendarCLIProvider(binary="definitely-not-gcalendar-xyz")
        r_ics = apply_calendar_sync(plan, unavailable, trip_dir=self.trip_dir)
        self.assertTrue(r_ics["ok"])
        self.assertEqual(r_ics["mode"], "fallback_ics")
        raw_bytes = Path(r_ics["ics_path"]).read_bytes()
        self.assertIn(b"\r\n", raw_bytes)
        self.assertNotIn(b"\r\r\n", raw_bytes)

    def test_cancelled_stays_skipped_while_non_refundable_kept(self):
        t = make_trip()
        t["stays"].append({
            "id": "stay-cancel-en",
            "name": "已退订青旅",
            "nights": ["2027-04-11"],
            "status": "cancelled",
            "check_in": "15:00",
            "free_cancel_until": "2027-04-09",
        })
        t["stays"].append({
            "id": "stay-cancel-zh",
            "name": "取消胶囊",
            "nights": ["2027-04-11"],
            "status": "已取消（已退款）",
            "check_in": "16:00",
            "free_cancel_until": "2027-04-09",
        })
        t["stays"].append({
            "id": "stay-nonref",
            "name": "浅草示范旅馆",
            "nights": ["2027-04-11"],
            "status": "已订（非免费取消）",
            "check_in": "21:55",
        })
        ms = build_calendar_milestones(t)
        entities = {m["entity_id"] for m in ms}
        self.assertNotIn("stay-cancel-en", entities)
        self.assertNotIn("stay-cancel-zh", entities)
        self.assertIn("stay-nonref", entities)

    def test_delete_requires_all_four_factors_and_blocks_manual_edit_or_unbound(self):
        prov = MockProvider([PERSONAL])
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        dep_uid = logical_key("trp_test01", "flt_01", "departure")
        ci_uid = logical_key("trp_test01", "flt_01", "checkin")

        # 1) User manually edited the flight departure event on Google Calendar
        for ev in prov.events.values():
            if event_travel_uid(ev) == dep_uid:
                ev["summary"] = "[Travel] 我手动改过的航班备注"
        # 2) Inject an unbound remote event carrying our trip_id prefix (never recorded in local state)
        prov.events["evt-unbound"] = {
            "id": "evt-unbound",
            "summary": "[Travel] 未知残留事件",
            "start": "2027-04-10T12:00+09:00",
            "end": "2027-04-10T12:30+09:00",
            "extendedProperties": {"private": {"travelUid": "trp_test01:ghost:check-in:1@travel.local"}},
        }

        cancelled = make_trip()
        cancelled["flights"][0]["status"] = "cancelled"
        r = apply_calendar_sync(plan_calendar_sync(cancelled, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertTrue(r["ok"])
        # Manually edited departure + unbound ghost MUST be kept and flagged as conflict!
        remaining_uids = {event_travel_uid(e) for e in prov.managed()}
        self.assertIn(dep_uid, remaining_uids)
        self.assertIn("trp_test01:ghost:check-in:1@travel.local", remaining_uids)
        # Unedited locally-bound check-in & free-cancel deleted cleanly
        self.assertNotIn(ci_uid, remaining_uids)
        self.assertGreaterEqual(r["counts"]["conflict"], 2)
        self.assertEqual(prov.events["personal-1"], PERSONAL)

    def test_gcalendar_incomplete_or_truncated_list_aborts_sync(self):
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir)

        def run_truncated(cmd, **kw):
            if "--version" in cmd:
                return mock.MagicMock(returncode=0, stdout="gcalendar 1.0\n", stderr="")
            return mock.MagicMock(returncode=0, stdout='[{"id": "e1", "summary": "broken', stderr="")

        prov_trunc = GCalendarCLIProvider(runner=run_truncated)
        with self.assertRaises(CalendarListIncompleteError):
            prov_trunc.list_managed_events("primary")
        self.assertTrue(prov_trunc.list_incomplete)
        r_trunc = apply_calendar_sync(plan, prov_trunc, trip_dir=self.trip_dir)
        self.assertFalse(r_trunc["ok"])
        self.assertTrue(r_trunc.get("list_incomplete"))
        self.assertEqual(r_trunc["counts"]["create"], 0)
        self.assertEqual(r_trunc["counts"]["delete"], 0)

        # Page-limit hit (>= max_results) must also abort instead of duplicating/deleting
        def run_limit(cmd, **kw):
            if "--version" in cmd:
                return mock.MagicMock(returncode=0, stdout="gcalendar 1.0\n", stderr="")
            payload = [{"id": f"e{i}", "summary": "x", "description": ""} for i in range(250)]
            return mock.MagicMock(returncode=0, stdout=json.dumps(payload), stderr="")

        prov_limit = GCalendarCLIProvider(runner=run_limit)
        r_limit = apply_calendar_sync(plan, prov_limit, trip_dir=self.trip_dir)
        self.assertFalse(r_limit["ok"])
        self.assertTrue(r_limit.get("list_incomplete"))
        self.assertEqual(r_limit["counts"]["create"], 0)

    def test_description_manual_edit_detected_and_preserved_on_cancel(self):
        prov = MockProvider([PERSONAL])
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        dep_uid = logical_key("trp_test01", "flt_01", "departure")
        # User manually appends a note to the event description (leaving summary & start/end untouched!)
        for ev in prov.events.values():
            if event_travel_uid(ev) == dep_uid:
                ev["description"] = "我手动补充的登机口与行李柜备注\n\n" + ev["description"]

        cancelled = make_trip()
        cancelled["flights"][0]["status"] = "cancelled"
        r = apply_calendar_sync(plan_calendar_sync(cancelled, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertTrue(r["ok"])
        remaining_uids = {event_travel_uid(e) for e in prov.managed()}
        self.assertIn(dep_uid, remaining_uids)
        self.assertEqual(r["counts"]["conflict"], 1)
        dep_act = next(a for a in r["applied"] if a["travel_uid"] == dep_uid)
        self.assertEqual(dep_act["action"], "conflict")
        self.assertEqual(dep_act["outcome"], "left_untouched")

    def test_all_day_update_never_blind_deletes_in_gcalendar_cli_provider(self):
        # 1) Direct GCalendarCLIProvider.update_event on all_day raises CalendarUnsupportedUpdateError and never calls delete
        cli_calls: list[list[str]] = []

        def recorder(cmd, **kw):
            cli_calls.append(list(cmd))
            if "--version" in cmd:
                return mock.MagicMock(returncode=0, stdout="gcalendar 1.0\n", stderr="")
            return mock.MagicMock(returncode=0, stdout="[]", stderr="")

        cli_prov = GCalendarCLIProvider(runner=recorder)
        with self.assertRaises(CalendarUnsupportedUpdateError):
            cli_prov.update_event("primary", "evt-allday-1", {"summary": "[Travel] X", "description": "", "start": "2027-04-07", "end": "2027-04-08", "all_day": True})
        self.assertFalse(any("delete" in c for c in cli_calls), f"must never call delete on all-day update: {cli_calls}")

        # 2) End-to-end apply_calendar_sync with a provider whose supports_all_day_update=False preserves the original event as conflict
        prov = MockProvider([PERSONAL])
        prov.supports_all_day_update = False
        apply_calendar_sync(plan_calendar_sync(self.trip, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        fcu_uid = logical_key("trp_test01", "flt_01", "free-cancel")
        orig_ev = copy.deepcopy(next(e for e in prov.managed() if event_travel_uid(e) == fcu_uid))
        deletes_before = prov.deletes

        moved = make_trip()
        moved["flights"][0]["free_cancel_until"] = "2027-04-07"  # all-day date changed
        r = apply_calendar_sync(plan_calendar_sync(moved, trip_dir=self.trip_dir), prov, trip_dir=self.trip_dir)
        self.assertTrue(r["ok"])
        self.assertEqual(prov.deletes, deletes_before)
        after_ev = next(e for e in prov.managed() if event_travel_uid(e) == fcu_uid)
        self.assertEqual(after_ev, orig_ev)
        fcu_act = next(a for a in r["applied"] if a["travel_uid"] == fcu_uid)
        self.assertEqual(fcu_act["action"], "conflict")
        self.assertEqual(fcu_act["outcome"], "left_untouched")

    def test_fallback_ics_deduplicates_flight_departure_and_cancel_vevents(self):
        plan = plan_calendar_sync(self.trip, trip_dir=self.trip_dir)
        unavailable = GCalendarCLIProvider(binary="definitely-not-gcalendar-xyz")
        r = apply_calendar_sync(plan, unavailable, trip_dir=self.trip_dir)
        self.assertEqual(r["mode"], "fallback_ics")
        raw_bytes = Path(r["ics_path"]).read_bytes()
        self.assertIn(b"\r\n", raw_bytes)
        self.assertNotIn(b"\r\r\n", raw_bytes)
        text = raw_bytes.decode("utf-8")
        vevents = text.split("BEGIN:VEVENT")[1:]
        dep_events = [v for v in vevents if "MU523" in v and ("航班 MU523" in v)]
        self.assertEqual(len(dep_events), 1, f"Expected exactly 1 departure VEVENT for MU523, got {len(dep_events)}")
        fcu_events = [v for v in vevents if "免费取消截止" in v and "MU523" in v]
        self.assertEqual(len(fcu_events), 1, f"Expected exactly 1 free-cancel VEVENT for MU523, got {len(fcu_events)}")
        # Make sure the kept departure VEVENT is calendar_sync's deterministic travel_uid
        self.assertIn(f"UID:{logical_key('trp_test01', 'flt_01', 'departure')}", dep_events[0])


class P1ClockQuotesAndRecheckFixTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.trip_dir = Path(self._tmp.name) / "trips" / "2026-11-nyc"
        self.trip_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_is_tbd_date_distinguishes_iso_datetimes_and_malformed_from_tbd(self):
        self.assertTrue(is_tbd_date(""))
        self.assertTrue(is_tbd_date(None))
        self.assertTrue(is_tbd_date("TBD"))
        self.assertTrue(is_tbd_date("D1"))
        self.assertTrue(is_tbd_date("第2天"))
        self.assertFalse(is_tbd_date("2027-04-01"))
        self.assertFalse(is_tbd_date("2027-04-01T23:59+09:00"))
        self.assertFalse(is_tbd_date("2027-04-01T23:59:00Z"))
        self.assertFalse(is_tbd_date("not-a-date"))

    def test_dst_autumn_fold_utc_shift_in_recheck_and_validator(self):
        # 2026-11-01 is America/New_York autumn fall-back (02:00 EDT -> 01:00 EST)
        dst_trip = {
            "schema_version": 2,
            "trip_id": "trp_dst01",
            "title": "纽约秋叠夏令时测试",
            "destination": "New York",
            "revision": "v1",
            "flights": [
                {
                    "flight_id": "flt_nyc",
                    "carrier": "UA",
                    "flight_no": "UA100",
                    "dep_iata": "SFO",
                    "arr_iata": "JFK",
                    "dep_local": "2026-10-31T16:30",
                    "dep_tz": "America/Los_Angeles",
                    "arr_local": "2026-11-01T00:30",
                    "arr_tz": "America/New_York",
                    "status": "booked",
                    "linked_day_ids": ["d1"],
                }
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2026-11-01",
                    "city": "New York",
                    "zone": "America/New_York",
                    "stops": [
                        {
                            "stop_id": "d1-s01",
                            "name": "JFK 机场",
                            "local": "JFK Airport",
                            "iata": "JFK",
                            "start": "01:30",
                            "start_offset": "-04:00",
                            "end": "01:15",
                            "end_offset": "-05:00",
                            "lat": 40.6413,
                            "lon": -73.7781,
                        },
                        {
                            "stop_id": "d1-s02",
                            "name": "曼哈顿青旅",
                            "local": "Manhattan Hostel",
                            "start": "01:20",
                            "start_offset": "-05:00",
                            "end": "02:30",
                            "lat": 40.7580,
                            "lon": -73.9855,
                        },
                    ],
                }
            ],
            "sources": [{"label": "Official", "url": "https://example.com"}],
        }
        # 1) Validator: 01:30-04:00 (05:30Z) -> 01:15-05:00 (06:15Z) is +45m forward, NOT TIME_INVERTED!
        #    And 01:20-05:00 (06:20Z) after 01:15-05:00 (06:15Z) is NOT TIME_OVERLAP!
        rep = validate_trip(normalize_trip(dst_trip))
        self.assertFalse(any(e.code == "TIME_INVERTED" for e in rep.errors), rep.errors)
        self.assertFalse(any(w.code == "TIME_OVERLAP" for w in rep.warnings), rep.warnings)

        # 2) Recheck: +120 elapsed minutes from 00:30 EDT (-04:00 = 04:30Z) MUST land at 01:30 EST (-05:00 = 06:30Z), NOT 02:30!
        res = run_recheck(dst_trip, offline=True, flight_delays=["flt_nyc=+120"], as_of="2026-10-25")
        rep_f = res["flight_delays"][0]
        self.assertEqual(rep_f["new_arr_iso"], "2026-11-01T01:30-05:00")
        self.assertEqual(rep_f["earliest_leave_airport"], "2026-11-01 02:15")

    def test_effective_day_legs_merges_atlas_page_override_and_validator_enforces_it(self):
        raw = {
            "schema_version": 2,
            "trip_id": "trp_page01",
            "title": "分页硬死线覆盖测试",
            "destination": "Tokyo",
            "revision": "v1",
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-10",
                    "city": "Tokyo",
                    "zone": "Asia/Tokyo",
                    "stops": [
                        {"stop_id": "d1-s01", "name": "浅草寺", "local": "Sensoji", "start": "09:00", "end": "10:00", "lat": 35.7148, "lon": 139.7967},
                        {"stop_id": "d1-s02", "name": "晴空塔", "local": "Skytree", "start": "11:00", "end": "12:00", "lat": 35.7101, "lon": 139.8107},
                    ],
                    "route_legs": [
                        {"from": 1, "to": 2, "arrive_by": "11:00", "anchor_kind": "target", "duration_min": 20, "buffer_min": 10, "basis": "浅草线"}
                    ],
                    "atlas_pages": [
                        {
                            "points": [
                                {"source_stop": 1, "name": "浅草寺"},
                                {"source_stop": 2, "name": "晴空塔"},
                            ],
                            "route_legs": [
                                {"from": 1, "to": 2, "arrive_by": "09:10", "anchor_kind": "booked", "anchor_label": "晴空塔预约票", "duration_min": 30, "buffer_min": 10, "basis": "预约入场"}
                            ],
                        }
                    ],
                }
            ],
            "sources": [{"label": "Official", "url": "https://example.com"}],
        }
        trip = normalize_trip(raw)
        eff = effective_day_legs(trip["days"][0])
        self.assertEqual(len(eff), 1)
        self.assertEqual(eff[0]["anchor_kind"], "booked")
        self.assertEqual(eff[0]["arrive_by"], "09:10")
        self.assertEqual(eff[0]["_page_override"], 1)

        rep = validate_trip(trip)
        self.assertFalse(rep.ok)
        self.assertTrue(any(e.code == "HARD_DEADLINE_CONFLICT" and "atlas_pages[1].route_legs[1]" in e.location for e in rep.errors), rep.errors)

    def test_mixed_currency_suppresses_cheapest_and_proposal_warns(self):
        add_flight_offer(self.trip_dir, {
            "airline": "ANA", "flight_no": "NH1", "currency": "USD", "baggage_policy": "carry_on_included",
            "duration_min": 180,
            "fees": {"base_fare": {"amount": 200, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        add_flight_offer(self.trip_dir, {
            "airline": "MU", "flight_no": "MU1", "currency": "CNY", "baggage_policy": "carry_on_included",
            "duration_min": 190,
            "fees": {"base_fare": {"amount": 900, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        add_hotel_offer(self.trip_dir, {
            "name": "USD Hostel", "property_type": "hostel_dorm", "currency": "USD", "nights": 1,
            "fees": {"room_rate": {"amount": 35, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        add_hotel_offer(self.trip_dir, {
            "name": "CNY Hostel", "property_type": "hostel_dorm", "currency": "CNY", "nights": 1,
            "fees": {"room_rate": {"amount": 180, "status": "extra"}, "taxes_fees": {"amount": 0, "status": "included"}},
        })
        q = load_quotes(self.trip_dir)
        rf = rank_flight_offers(q)
        rh = rank_hotel_offers(q)
        self.assertTrue(rf["currency_mixed"])
        self.assertTrue(rh["currency_mixed"])
        self.assertNotIn("cheapest", {p["pick_key"] for p in rf["picks"]})
        self.assertNotIn("cheapest", {p["pick_key"] for p in rh["picks"]})
        self.assertEqual(rf["eligible_for_cheapest"], 0)
        self.assertEqual(rh["eligible_for_cheapest"], 0)
        # Single-currency filter restores cheapest cleanly
        rf_cny = rank_flight_offers(q, currency="CNY")
        self.assertFalse(rf_cny["currency_mixed"])
        self.assertIn("cheapest", {p["pick_key"] for p in rf_cny["picks"]})

        html = render_quotes_section(q)
        self.assertIn("多币种", html)
        self.assertNotIn("最低总价</span>", html)

    def test_fli_unverified_currency_excluded_from_cheapest_and_watch_alert(self):
        fake_no_curr = json.dumps([{"price": 120, "duration": 180, "stops": 0, "legs": [{"airline": "ANA", "flight_number": "NH968"}]}])
        fake_proc = mock.MagicMock(returncode=0, stdout=fake_no_curr, stderr="")
        with mock.patch("quotes.importlib.util.find_spec", return_value=None), \
             mock.patch("quotes.shutil.which", return_value="/fake/fli"), \
             mock.patch("quotes.subprocess.run", return_value=fake_proc):
            res = fetch_live_fli_offers(origin="PVG", destination="HND", depart_date="2027-04-10", currency="CNY")
        self.assertTrue(res["ok"])
        self.assertTrue(res["currency_unverified"])
        self.assertEqual(res["offers"][0]["currency"], "UNKNOWN")
        self.assertTrue(res["offers"][0]["currency_unverified"])

        # Excluded from rank_flight_offers cheapest
        rf = rank_flight_offers({"flights": res["offers"]})
        self.assertEqual(rf["eligible_for_cheapest"], 0)
        self.assertNotIn("cheapest", {p["pick_key"] for p in rf["picks"]})

        # Excluded from watch alert (even though 120 <= 1000 target!)
        add_watch(self.trip_dir, mode="flight", target_price=1000, currency="CNY",
                  query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"})
        rw = run_watches(self.trip_dir, fetcher=lambda _w: res, now="2026-11-01T00:00:00+00:00")
        self.assertEqual(rw["alerts"], [])
        self.assertIsNone(list_watches(self.trip_dir)[0]["last_price"])

    def test_concurrent_run_watches_deduplicates_alert_under_lock(self):
        add_watch(self.trip_dir, mode="flight", target_price=1000, currency="CNY",
                  query={"origin": "PVG", "destination": "HND", "depart_date": "2027-04-10"})
        barrier = threading.Barrier(2, timeout=5.0)
        outputs: list[dict] = []
        errors: list[Exception] = []

        def concurrent_fetcher(_w):
            barrier.wait()  # force both sweeps to fetch concurrently BEFORE hitting .quotes.lock
            return fli_result(900)

        def worker():
            try:
                outputs.append(run_watches(self.trip_dir, fetcher=concurrent_fetcher, now="2026-11-01T01:00:00+00:00"))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(outputs), 2)
        total_emitted = sum(len(o["alerts"]) for o in outputs)
        self.assertEqual(total_emitted, 1, f"Concurrent sweeps must emit alert exactly once, got {outputs}")
        self.assertEqual(len(list_watches(self.trip_dir)[0]["alert_history"]), 1)
        # v5.0: fixed OS kernel lock file persists and can be re-acquired immediately after sweeps exit
        from io_primitives import file_write_lock
        with file_write_lock(self.trip_dir / ".quotes.lock", timeout_s=0.5):
            pass


if __name__ == "__main__":
    unittest.main()
