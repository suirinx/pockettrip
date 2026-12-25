"""v4.0 solo personal ledger, tax/FX rules, xlsx ledger export, and offline handbook drawer tests."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ledger  # noqa: E402
from ledger import (  # noqa: E402
    LedgerConflictError,
    LedgerValidationError,
    apply_merge_ledger,
    convert_minor,
    empty_ledger,
    ledger_path,
    load_ledger,
    normalize_event,
    normalize_tax_fx_rules,
    preview_merge_ledger,
    resolve_base_currency,
    summarize_ledger,
)


def _exp(eid: str, amount: int, cur: str = "JPY", fx: str = "0.0475", **kw) -> dict:
    ev = {"event_id": eid, "ts": "2027-04-10T10:00:00Z", "kind": "expense", "amount_minor": amount,
          "currency": cur, "fx_to_base": fx, "category": "餐饮", "note": "", "source": "mobile_draft"}
    ev.update(kw)
    return ev


def _ref(eid: str, target: str, amount: int, cur: str = "JPY", fx: str = "0.0475", **kw) -> dict:
    ev = {"event_id": eid, "ts": "2027-04-10T12:00:00Z", "kind": "refund", "amount_minor": amount,
          "currency": cur, "fx_to_base": fx, "reverses_event_id": target, "source": "manual"}
    ev.update(kw)
    return ev


class TestLedgerMoney(unittest.TestCase):
    def test_minor_units_and_decimal_fx_zero_float_drift(self):
        # 1,234 JPY * 0.0475 = 58.615 CNY -> 5861.5 fen -> ROUND_HALF_UP 5862
        self.assertEqual(convert_minor(1234, "JPY", "0.0475", "CNY"), 5862)
        # 0.1 + 0.2 style trap: 3 x CNY 0.10 must stay exact at base CNY
        self.assertEqual(convert_minor(10, "CNY", "1", "CNY") * 3, 30)
        # CNY -> JPY with a 1 CNY = 21.05 JPY rate: 12.34 CNY -> 259.757 -> 260 JPY
        self.assertEqual(convert_minor(1234, "CNY", "21.05", "JPY"), 260)
        # Float input is routed through repr, never binary: 0.1 * 3 JPY units
        self.assertEqual(convert_minor(3, "JPY", 0.1, "CNY"), 30)
        ev = normalize_event(_exp("e1", 11000, fx="0.04750"), base_currency="CNY")
        self.assertEqual(ev["fx_to_base"], "0.0475")
        self.assertEqual(ev["base_amount_minor"], 52250)
        self.assertEqual(ledger.format_minor(52250, "CNY"), "CNY 522.50")
        self.assertEqual(ledger.format_minor(11000, "JPY"), "JPY 11,000")
        self.assertEqual(ledger.parse_amount_minor("1,234.50", "CNY"), 123450)
        with self.assertRaises(LedgerValidationError):
            ledger.parse_amount_minor("12.5", "JPY")

    def test_event_validation(self):
        with self.assertRaises(LedgerValidationError):
            normalize_event(_exp("e1", 12.5), base_currency="CNY")  # float minor units
        with self.assertRaises(LedgerValidationError):
            normalize_event(_exp("e1", 100, fx=""), base_currency="CNY")  # missing fx for foreign
        with self.assertRaises(LedgerValidationError):
            normalize_event(_exp("e1", 100, cur="CNY", fx="7.1"), base_currency="CNY")  # base fx != 1
        with self.assertRaises(LedgerValidationError):
            normalize_event(_exp("bad id!", 100), base_currency="CNY")
        with self.assertRaises(LedgerValidationError):
            normalize_event(_exp("e1", 100, fx="-1"), base_currency="CNY")
        ok = normalize_event(_exp("e1", 500, cur="CNY", fx=None, category="food"), base_currency="CNY")
        self.assertEqual((ok["fx_to_base"], ok["base_amount_minor"], ok["category"]), ("1", 500, "餐饮"))


class TestLedgerMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="solo-ledger-"))
        self.trip_dir = self.tmp / "TBD-test"
        self.trip_dir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_partial_and_over_refund(self):
        apply_merge_ledger(self.trip_dir, [_exp("e1", 10000), _exp("e2", 3000, category="交通")])
        res = apply_merge_ledger(self.trip_dir, [_ref("r1", "e1", 4000)])  # partial
        self.assertEqual(res["status"], "applied")
        apply_merge_ledger(self.trip_dir, [_ref("r2", "e1", 6000)])  # completes full refund
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, [_ref("r3", "e1", 1)])  # over-refund
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, [_ref("r4", "e2", 3001)])  # over-refund in one shot
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, [_ref("r5", "nope", 10)])  # missing expense
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, [_ref("r6", "r1", 10)])  # refund of a refund
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, [_ref("r7", "e2", 10, cur="CNY", fx="1")])  # currency mismatch
        # Same-batch over-refund is caught too
        prev = preview_merge_ledger(self.trip_dir, [_ref("r8", "e2", 2000), _ref("r9", "e2", 2000)])
        self.assertFalse(prev["ok"])
        self.assertEqual([e["event_id"] for e in prev["to_add"]], ["r8"])
        full = apply_merge_ledger(self.trip_dir, [_ref("r10", "e2", 3000)])
        s = full["summary"]
        self.assertEqual(s["spent_base_minor"], convert_minor(10000, "JPY", "0.0475", "CNY") + convert_minor(3000, "JPY", "0.0475", "CNY"))
        self.assertEqual(s["net_base_minor"], 0)
        self.assertEqual(s["by_currency"]["JPY"]["net_minor"], 0)
        self.assertEqual(s["by_category"]["交通"]["net_base_minor"], 0)
        # OS-level lock file stays in place (gitignored fixed inode) and is immediately re-acquirable
        from schema_model import trip_write_lock
        with trip_write_lock(self.trip_dir, timeout=0.5):
            pass

    def test_event_id_idempotency_and_conflict(self):
        first = apply_merge_ledger(self.trip_dir, {"base_currency": "CNY", "events": [_exp("e1", 1500)]})
        self.assertEqual(first["added"], ["e1"])
        again = apply_merge_ledger(self.trip_dir, [_exp("e1", 1500, fx="0.04750")])  # canonical-equal payload
        self.assertEqual(again["status"], "noop")
        self.assertEqual(again["skipped_duplicates"], ["e1"])
        prev = preview_merge_ledger(self.trip_dir, [_exp("e1", 1600)])
        self.assertEqual(prev["conflicts"][0]["event_id"], "e1")
        self.assertFalse(prev["ok"])
        with self.assertRaises(LedgerConflictError):
            apply_merge_ledger(self.trip_dir, [_exp("e1", 1600)])
        # In-batch duplicate: same payload twice -> second skipped
        dup = preview_merge_ledger(self.trip_dir, [_exp("e2", 100), _exp("e2", 100)])
        self.assertEqual([e["event_id"] for e in dup["to_add"]], ["e2"])
        self.assertEqual(dup["skipped_duplicates"], ["e2"])
        self.assertEqual(len(load_ledger(self.trip_dir)["events"]), 1)

    def test_preview_writes_nothing_and_operation_id_guard(self):
        prev = preview_merge_ledger(self.trip_dir, [_exp("e1", 2000)])
        self.assertFalse(ledger_path(self.trip_dir).exists())
        self.assertEqual(prev["projected_summary"]["events_count"], 1)
        self.assertTrue(prev["operation_id"].startswith("op-"))
        apply_merge_ledger(self.trip_dir, [_exp("e0", 10)])  # ledger moves on after preview
        with self.assertRaises(LedgerConflictError):
            apply_merge_ledger(self.trip_dir, [_exp("e1", 2000)], operation_id=prev["operation_id"])
        fresh = preview_merge_ledger(self.trip_dir, [_exp("e1", 2000)])
        ok = apply_merge_ledger(self.trip_dir, [_exp("e1", 2000)], operation_id=fresh["operation_id"])
        self.assertEqual(ok["status"], "applied")

    def test_crash_recovery_replays_journal(self):
        apply_merge_ledger(self.trip_dir, [_exp("e1", 1000)])
        real_write = ledger._atomic_write_text

        def crash_on_ledger(path, text):
            if Path(path).name == "ledger.json":
                raise OSError("simulated power loss")
            return real_write(path, text)

        with mock.patch.object(ledger, "_atomic_write_text", side_effect=crash_on_ledger):
            with self.assertRaises(OSError):
                apply_merge_ledger(self.trip_dir, [_exp("e2", 2000)])
        journals = list((self.trip_dir / "private" / ".ops").glob("op-*.json"))
        self.assertEqual(len(journals), 1)
        self.assertEqual([e["event_id"] for e in load_ledger(self.trip_dir)["events"]], ["e1"])
        # Next apply (even a no-op) recovers the pending journal first, then skips the duplicate
        res = apply_merge_ledger(self.trip_dir, [_exp("e2", 2000)])
        self.assertEqual(res["recovered"][0]["action"], "replayed")
        self.assertEqual(res["status"], "noop")
        self.assertEqual([e["event_id"] for e in load_ledger(self.trip_dir)["events"]], ["e1", "e2"])
        self.assertEqual(list((self.trip_dir / "private" / ".ops").glob("op-*.json")), [])
        summary = summarize_ledger(load_ledger(self.trip_dir), trip={"budget": {"currency": "CNY", "range": "1,449–2,365（备注）"}})
        self.assertEqual(summary["events_count"], 2)
        self.assertEqual(summary["net_base_minor"], 14250)  # 3000 JPY * 0.0475 = 142.50 CNY
        self.assertEqual(summary["net_display"], "CNY 142.50")
        self.assertEqual(summary["budget_range"]["min_minor"], 144900)
        self.assertEqual(summary["budget_range"]["max_minor"], 236500)
        self.assertEqual(summary["by_category"]["餐饮"]["spent_base_minor"], 14250)

    def test_base_currency_mismatch_rejected(self):
        apply_merge_ledger(self.trip_dir, [_exp("e1", 1000)])
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, {"base_currency": "USD", "events": [_exp("e9", 1)]})
        self.assertEqual(empty_ledger("t1", "jpy")["base_currency"], "JPY")

    def test_already_locked_inside_trip_write_lock_and_external_op_id(self):
        from schema_model import trip_write_lock

        ops_dir = self.trip_dir / "private" / ".ops"
        ops_dir.mkdir(parents=True, exist_ok=True)
        other_op = ops_dir / "bkimp-abc123.json"
        other_op.write_text(json.dumps({"schema": "travel.booking_import_op/v1", "status": "pending"}), encoding="utf-8")
        other_op2 = ops_dir / "home-peer00000000000000.json"
        other_op2.write_text(json.dumps({"schema": "travel.home_pack_op/v1", "status": "pending"}), encoding="utf-8")

        with trip_write_lock(self.trip_dir):
            res = apply_merge_ledger(
                self.trip_dir,
                [_exp("evt-bk-1", 5000)],
                base_currency="CNY",
                operation_id="bkimp-abc123-ledger",
                _already_locked=True,
            )
            self.assertEqual(res["status"], "applied")
            self.assertEqual(res["operation_id"], "bkimp-abc123-ledger")
            # Repeat idempotently while still locked
            res2 = apply_merge_ledger(
                self.trip_dir,
                [_exp("evt-bk-1", 5000)],
                base_currency="CNY",
                operation_id="bkimp-abc123-ledger",
                _already_locked=True,
            )
            self.assertEqual(res2["status"], "noop")
        # Non-ledger op journals must stay untouched
        self.assertTrue(other_op.is_file())
        self.assertTrue(other_op2.is_file())
        self.assertEqual(len(load_ledger(self.trip_dir)["events"]), 1)

    def test_trip_id_draft_guard_blocks_cross_trip_merge(self):
        (self.trip_dir / "trip.json").write_text(
            json.dumps({"trip_id": "trp_tokyo_01", "title": "东京行"}, ensure_ascii=False),
            encoding="utf-8",
        )
        bad_draft = {"trip_id": "trp_osaka_99", "base_currency": "CNY", "events": [_exp("e1", 1000)]}
        with self.assertRaises(LedgerValidationError):
            preview_merge_ledger(self.trip_dir, bad_draft)
        with self.assertRaises(LedgerValidationError):
            apply_merge_ledger(self.trip_dir, bad_draft)
        good_draft = {"trip_id": "trp_tokyo_01", "base_currency": "CNY", "events": [_exp("e1", 1000)]}
        prev = preview_merge_ledger(self.trip_dir, good_draft)
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["trip_id"], "trp_tokyo_01")
        res = apply_merge_ledger(self.trip_dir, good_draft, operation_id=prev["operation_id"])
        self.assertEqual(res["status"], "applied")
        self.assertEqual(load_ledger(self.trip_dir)["trip_id"], "trp_tokyo_01")
        # Explicit expected_trip_id override also blocks mismatch
        with self.assertRaises(LedgerValidationError):
            preview_merge_ledger(self.trip_dir, good_draft, expected_trip_id="trp_other")


class TestTaxFxRules(unittest.TestCase):
    def test_infer_japan_defaults(self):
        rules = normalize_tax_fx_rules({"region": "Japan", "budget": {"currency": "CNY", "scope": "汇率 100 JPY = 4.19 CNY"}})
        self.assertEqual(rules["local_currency"], "JPY")
        self.assertEqual(rules["base_currency"], "CNY")
        self.assertEqual(rules["tax_free_threshold_minor"], 5500)
        self.assertEqual(rules["tax_rate_pct"], "10")
        self.assertEqual(rules["handling_fee_pct"], "1.55")
        self.assertEqual(rules["fx_rate"], "0.0419")
        self.assertEqual(rules["fx_source"], "budget_text")
        self.assertTrue(rules["fx_available"])
        self.assertTrue(rules["inferred"])

    def test_explicit_rules_win(self):
        rules = normalize_tax_fx_rules({"region": "Japan", "tax_fx_rules": {
            "base_currency": "CNY", "local_currency": "JPY", "fx_rate": "0.0480", "fx_as_of": "2027-04-01",
            "tax_free_threshold_minor": 5000, "tax_rate_pct": 10, "handling_fee_pct": "0",
            "verified_at": "2027-04-01", "source": "https://www.mlit.go.jp/kankocho/tax-free/"}})
        self.assertEqual((rules["fx_rate"], rules["tax_free_threshold_minor"], rules["handling_fee_pct"]), ("0.048", 5000, "0"))
        self.assertFalse(rules["inferred"])
        self.assertTrue(rules["fx_available"])
        self.assertEqual(rules["fx_as_of"], "2027-04-01")

    def test_unified_base_currency_and_no_silent_fx_one(self):
        # Priority: tax_fx_rules.base_currency -> budget.currency -> CNY
        self.assertEqual(resolve_base_currency({}), "CNY")
        self.assertEqual(resolve_base_currency({"budget": {"currency": "USD"}}), "USD")
        self.assertEqual(
            resolve_base_currency({"budget": {"currency": "USD"}, "tax_fx_rules": {"base_currency": "EUR"}}),
            "EUR",
        )
        # Foreign pair (USD base, JPY local) with no explicit/text FX must NEVER silently default to "1"
        rules = normalize_tax_fx_rules({"region": "Japan", "budget": {"currency": "USD"}})
        self.assertEqual(rules["base_currency"], "USD")
        self.assertEqual(rules["local_currency"], "JPY")
        self.assertEqual(rules["fx_rate"], "")
        self.assertFalse(rules["fx_available"])
        self.assertEqual(rules["fx_source"], "unavailable")
        self.assertTrue(rules["inferred"])


class TestLedgerXlsxAndIcs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="solo-xlsx-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_xlsx_default_omits_detail_sheet_and_reports_confirmed_unpaid(self):
        import openpyxl
        from decimal import Decimal
        from extras_export import export_xlsx

        trip_dir = self.tmp / "TBD-x"
        trip_dir.mkdir()
        apply_merge_ledger(trip_dir, [
            _exp("e1", 10000, note="=CMD()|' /C calc'!A0"),
            _exp("e2", 5000, cur="CNY", fx="1", category="住宿", note="+SUM(A1)", linked_entity_id="stay-paid"),
            _ref("r1", "e1", 4000, note="@evil"),
        ])
        trip = {
            "title": "x",
            "region": "Japan",
            "tax_fx_rules": {"base_currency": "CNY", "local_currency": "JPY", "fx_rate": "0.05"},
            "budget": {"currency": "CNY", "range": "1,000–2,000", "items": [{"category": "=HYPERLINK()", "amount": 10}]},
            "stays": [
                # Confirmed pay-at-property with known JPY amount: 10,000 JPY * 0.05 = CNY 500.00
                {"id": "stay-due-known", "name": "Hostel A", "status": "已确认 · 到店付（未计入实付）", "payment_state": "pay_at_property", "amount_minor": 10000, "currency": "JPY"},
                # Confirmed pay-at-property with UNKNOWN amount -> must be counted separately, NOT 0!
                {"id": "stay-due-unknown", "name": "Hostel B", "status": "已确认 · 到店付（未计入实付）", "payment_state": "pay_at_property"},
                # Cancelled stay -> MUST NOT be included in unpaid!
                {"id": "stay-cancelled", "name": "Hostel C", "status": "已取消（确认单回填）", "payment_state": "pay_at_property", "amount_minor": 99999, "currency": "JPY"},
                # Planned / unconfirmed -> MUST NOT be included!
                {"id": "stay-planned", "name": "Hostel D", "status": "待订", "amount_minor": 8888, "currency": "JPY"},
                # Already paid in ledger -> MUST NOT be included!
                {"id": "stay-paid", "name": "Hostel E", "status": "已确认 · 到店付", "amount_minor": 5000, "currency": "CNY"},
            ],
        }
        summary = summarize_ledger(load_ledger(trip_dir), trip=trip)

        # Default (include_detail_sheet=False): public workbook contains ONLY aggregated numeric totals!
        pub_out = export_xlsx(trip, self.tmp / "public.xlsx", ledger_summary=summary)
        wb_pub = openpyxl.load_workbook(pub_out)
        self.assertNotIn("个人实付明细", wb_pub.sheetnames)
        all_pub_text = "\n".join(
            str(c.value) for s in wb_pub.worksheets for r in s.iter_rows() for c in r if c.value is not None
        )
        self.assertNotIn("=CMD()", all_pub_text)
        self.assertNotIn("e1", all_pub_text)
        ws = wb_pub["预算明细"]
        rows = {r[0].value: r for r in ws.iter_rows() if r[0].value}
        self.assertEqual(Decimal(str(rows["实付"][1].value)), Decimal("525.00"))
        self.assertEqual(Decimal(str(rows["退款"][1].value)), Decimal("190.00"))
        self.assertEqual(Decimal(str(rows["净支出"][1].value)), Decimal("335.00"))
        self.assertEqual(Decimal(str(rows["已确认到店待付"][1].value)), Decimal("500.00"))
        self.assertEqual(rows["未知金额的已确认待付项"][1].value, 1)
        self.assertEqual(ws["A2"].value, "'=HYPERLINK()")
        self.assertTrue(str(rows["分类合计"][1].value).startswith("=SUM("))

        # Unknown-only unpaid stay must NOT display 0 as unpaid total!
        trip_unk = dict(trip, stays=[{"id": "s-unk", "name": "Hostel U", "status": "已确认 · 到店付（未计入实付）", "payment_state": "pay_at_property"}])
        wb_unk = openpyxl.load_workbook(export_xlsx(trip_unk, self.tmp / "unk.xlsx", ledger_summary=summary))
        rows_unk = {r[0].value: r for r in wb_unk["预算明细"].iter_rows() if r[0].value}
        self.assertNotEqual(rows_unk["已确认到店待付"][1].value, 0)
        self.assertEqual(rows_unk["未知金额的已确认待付项"][1].value, 1)

        # Opt-in private detail sheet (include_detail_sheet=True): includes neutralized events
        priv_out = export_xlsx(trip, self.tmp / "private.xlsx", ledger_summary=summary, include_detail_sheet=True)
        wb_priv = openpyxl.load_workbook(priv_out)
        detail = wb_priv["个人实付明细"]
        notes = [r[7].value for r in detail.iter_rows(min_row=2) if r[7].value]
        self.assertIn("'=CMD()|' /C calc'!A0", notes)
        self.assertIn("'+SUM(A1)", notes)
        self.assertIn("'@evil", notes)
        for r in detail.iter_rows(min_row=2):
            for c in r:
                if isinstance(c.value, str) and c.value.startswith("="):
                    self.assertTrue(c.value.startswith("=SUM(G2:G"), c.value)
        # Backwards compatible default without ledger_summary
        plain_trip = {"title": "x", "budget": {"currency": "CNY", "items": [{"category": "餐饮", "amount": 10}]}}
        plain = openpyxl.load_workbook(export_xlsx(plain_trip, self.tmp / "p.xlsx"))
        self.assertNotIn("个人实付明细", plain.sheetnames)

    def test_ics_binary_crlf_timestamped_free_cancel_and_flight_dedup(self):
        from extras_export import export_ics
        import re

        trip = {
            "trip_id": "trp_ics_01",
            "title": "ICS 核验测试",
            "flights": [
                {
                    "flight_id": "flt-01",
                    "carrier": "NH",
                    "flight_no": "NH968",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-09T21:00",
                    "arr_local": "2027-04-10T01:00",
                    "free_cancel_until": "2027-04-01T23:59+09:00",
                    "status": "booked",
                },
                # Duplicate flight entry with different flight_id -> must NOT emit duplicate departure VEVENT
                {
                    "flight_id": "flt-01-dup",
                    "carrier": "NH",
                    "flight_no": "NH968",
                    "dep_iata": "PVG",
                    "arr_iata": "HND",
                    "dep_local": "2027-04-09T21:00",
                    "arr_local": "2027-04-10T01:00",
                    "free_cancel_until": "2027-04-01T23:59+09:00",
                    "status": "booked",
                },
            ],
            "days": [
                {
                    "day_id": "d1",
                    "date": "2027-04-09",
                    "city": "上海",
                    "zone": "Asia/Shanghai",
                    "stops": [
                        # Pre-departure check-in (2.5h before departure) -> preserved!
                        {"stop_id": "s-checkin", "name": "浦东值机 NH968", "start": "18:30", "deadline": "19:30 截载"},
                        # Same departure instant as NH968 -> deduplicated!
                        {"stop_id": "s-dep-dup", "flight_id": "flt-01", "name": "NH968 起飞", "start": "21:00", "status": "已订"},
                    ],
                }
            ],
        }
        ics_path = export_ics(trip, self.tmp / "out.ics")
        raw = ics_path.read_bytes()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\r\r\n", raw)
        txt = raw.decode("utf-8")
        # Timestamped free_cancel_until (+09:00 on a PVG/+08:00 flight) exported cleanly as UTC
        self.assertIn("DTSTART:20270401T145900Z", txt)
        self.assertEqual(len(re.findall(r"^SUMMARY:免费取消截止", txt, re.M)), 1)
        # Exactly 1 flight departure VEVENT (not 2 or 3!)
        self.assertEqual(len(re.findall(r"^SUMMARY:航班 NH NH968", txt, re.M)), 1)
        self.assertNotIn("NH968 起飞", txt)
        # Pre-departure check-in stop preserved with opaque deterministic UID (non-internal slug hashed)
        from stop_policy import safe_public_entity_token
        self.assertIn("SUMMARY:上海 · 浦东值机 NH968", txt)
        self.assertIn(f"UID:trp_ics_01:{safe_public_entity_token('trp_ics_01', 's-checkin')}:stop@travel.local", txt)


class TestHandbookDrawer(unittest.TestCase):
    def test_handbook_embeds_tax_fx_and_solo_drawer(self):
        from schema_model import normalize_trip
        from handbook import render_handbook

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_workflow import _sample_trip

        raw = _sample_trip()
        raw["budget"]["currency"] = "CNY"
        trip = normalize_trip(raw)
        html_txt = render_handbook(trip, {"palette": trip.get("_palette") or {}, "art": lambda _: ""})
        app_raw = html_txt.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        app = json.loads(app_raw)
        self.assertEqual(app["tax_fx"]["base_currency"], "CNY")
        self.assertEqual(app["tax_fx"]["local_currency"], "JPY")
        self.assertEqual(app["tax_fx"]["tax_free_threshold_minor"], 5500)
        self.assertTrue(app["solo_ledger"]["storage_key"].endswith(":solo-ledger:v1"))
        self.assertTrue(app["solo_ledger"]["storage_key"].startswith("travel:"))
        for hook in (
            'id="btn-open-solo-tools"', 'aria-label="记账与汇率退税"', 'id="solo-tools-modal"',
            'id="solo-tab-ledger"', 'id="solo-tab-fx"', 'id="solo-panel-ledger"', 'id="solo-panel-fx"',
            'id="sl-storage-warn"', 'id="sl-amount"', 'id="sl-cur-local"', 'id="sl-cur-base"',
            'id="sl-kind-expense"', 'id="sl-kind-refund"',
            'data-cat="交通"', 'id="sl-add"', 'id="sl-net-base"', 'id="sl-list"', 'id="sl-export"',
            'id="sl-import-file"', 'id="fx-rate"', 'id="fx-reset"', 'id="fx-local"', 'id="fx-base"',
            'id="tf-price"', 'id="tf-mode-incl"', 'id="tf-status"', 'id="tf-refund"', 'id="tf-net"',
            'data-tip="18"', 'id="tip-out"', "solo-ledger-draft.json", "data-open-solo-tools",
        ):
            self.assertIn(hook, html_txt, hook)
        drawer = html_txt.split('<dialog class="app-modal" id="solo-tools-modal"', 1)[1].split("</dialog>", 1)[0]
        js = html_txt.split("const dlg = document.getElementById(\"solo-tools-modal\")", 1)[1]
        js = js.split("</script>", 1)[0]
        for bad in ("AA", "分摊", "participants", "人均", "多人", "settle"):
            self.assertNotIn(bad, drawer, bad)
            self.assertNotIn(bad, js, bad)
        self.assertNotIn("split", drawer)
        self.assertNotIn("participants", html_txt)
        # Drawer adds no navigation links (keeps from_me_url verification untouched)
        self.assertNotIn("<a ", drawer)
        # No ledger PII embedded: the handbook never reads private/ledger.json
        self.assertNotIn("ledger.json", app_raw)
        # Unconvertible foreign pair embeds fx_rate="" and fx_available=False (never silent FX=1)
        raw_usd = _sample_trip()
        raw_usd["budget"]["currency"] = "USD"
        html_usd = render_handbook(normalize_trip(raw_usd), {"palette": {}, "art": lambda _: ""})
        app_usd = json.loads(html_usd.split('<script id="app-data" type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(app_usd["tax_fx"]["base_currency"], "USD")
        self.assertEqual(app_usd["tax_fx"]["local_currency"], "JPY")
        self.assertEqual(app_usd["tax_fx"]["fx_rate"], "")
        self.assertFalse(app_usd["tax_fx"]["fx_available"])


if __name__ == "__main__":
    unittest.main()
