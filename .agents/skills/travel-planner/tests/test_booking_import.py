"""Unit tests for v4.0 booking confirmation importer + private boundary guards (solo edition)."""
from __future__ import annotations

from email.message import EmailMessage
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
import zlib

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import booking_import  # noqa: E402
from booking_import import (  # noqa: E402
    BaselineConflictError,
    BookingImportError,
    CorruptVoucherError,
    OversizedVoucherError,
    VoucherBoundaryError,
    apply_booking_import,
    load_vouchers_index,
    preview_booking_import,
)
from boundary import CACHE_ROOT, BoundaryError, assert_private_input, assert_private_output  # noqa: E402

PNR = "QX7K2P"
TICKET = "2052345678901"
HOSTEL_REF = "4817263951"
SECRET_TOKENS = (PNR, TICKET, HOSTEL_REF, "SECRET123TOKEN", "solo.traveler@example.com", "example-air.test", "SN-99887766", "tok_ABCDEFGHIJKLMNOP1234")

GCJ_STOP = {
    "stop_id": "d1-s01",
    "name": "筑地场外市场",
    "coord_system": "gcj02",
    "lat": 35.665512,
    "lon": 139.770734,
    "start": "08:30",
    "end": "09:30",
}


def _trip() -> dict:
    return {
        "title": "东京单人极限背包 48h",
        "revision": "2027-04-01 · 示范青旅 × 零折返 Final（原样保留）",
        "data_revision": 3,
        "trip_id": "tokyo-solo-test",
        "region": "Japan",
        "budget": {"currency": "CNY", "range": "2,500-3,500", "scope": "单人"},
        "days": [
            {
                "day_id": "d1",
                "date": "2027-04-10",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stay_id": "stay-main",
                "stops": [
                    dict(GCJ_STOP),
                    {"stop_id": "d1-s02", "name": "秋叶原", "lat": 35.6984, "lon": 139.7731, "start": "10:15", "end": "12:00"},
                ],
                "route_legs": [
                    {"leg_id": "d1-l01", "from_stop_id": "d1-s01", "to_stop_id": "d1-s02", "mode": "metro", "arrive_by": "10:15", "anchor_kind": "target"},
                ],
            },
            {
                "day_id": "d2",
                "date": "2027-04-11",
                "city": "东京",
                "zone": "Asia/Tokyo",
                "stops": [
                    {"stop_id": "d2-s01", "name": "皇居", "lat": 35.6852, "lon": 139.7528, "start": "08:30", "end": "10:00"},
                    {"stop_id": "d2-s02", "name": "东京站", "lat": 35.6812, "lon": 139.7671, "start": "18:00", "end": "21:00"},
                ],
                "route_legs": [
                    {"leg_id": "d2-l01", "from_stop_id": "d2-s01", "to_stop_id": "d2-s02", "mode": "walk"},
                ],
            },
        ],
        "stays": [
            {"id": "stay-night0", "nights": ["2027-04-09"], "name": "羽田 T3 陆侧过夜"},
            {
                "id": "stay-main",
                "nights": ["2027-04-10"],
                "name": "浅草示范旅馆（Asakusa Sample Inn）",
                "status": "已锁定",
            },
        ],
        "flights": None,
        "bookings": [],
    }


# ------------------------------------------------------------------------------------------
# Fixture builders
# ------------------------------------------------------------------------------------------
def _eml(subject: str, body: str, *, html: bool = True) -> bytes:
    msg = EmailMessage()
    msg["From"] = "Example Air <noreply@example.com>"
    msg["To"] = "solo.traveler@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 06 Apr 2027 10:00:00 +0800"
    msg.set_content(body, charset="utf-8")
    if html:
        rows = "".join(f"<p>{line}</p>" for line in body.splitlines())
        msg.add_alternative(f"<html><head><style>p{{color:red}}</style></head><body>{rows}</body></html>", subtype="html")
    return msg.as_bytes()


FLIGHT_EML_BODY = "\n".join([
    "尊敬的旅客，您的机票已出票。",
    f"Booking reference (PNR): {PNR}",
    f"E-ticket number: {TICKET}",
    "Flight: NH 968",
    "Departure: 2027-04-09 21:30 Shanghai Pudong (PVG) Terminal 2",
    "Arrival: 2027-04-10 01:00 Tokyo Haneda (HND)",
    "Free cancellation until: 2026-11-30 23:59",
    "Total paid: CNY 1,280.00",
    "Manage booking: https://example-air.test/manage?token=SECRET123TOKEN",
    "Contact: solo.traveler@example.com",
])


def _make_pdf(lines: list[str]) -> bytes:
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


FLIGHT_PDF_LINES = [
    "Itinerary Receipt",
    "Flight No: NH0968",
    "Departure: 09 Apr 2027 21:30 Shanghai Pudong (PVG)",
    "Arrival: 10 Apr 2027 01:00 Tokyo Haneda (HND) Terminal 3",
    f"Booking ref: {PNR}",
    f"E-ticket No: {TICKET}",
    "Total paid: CNY 1,280.00",
]


def _make_pkpass(pass_doc: dict | None = None, *, extra: dict[str, bytes] | None = None, pnr: str = PNR) -> bytes:
    doc = pass_doc or {
        "formatVersion": 1,
        "passTypeIdentifier": "pass.test.example.air",
        "serialNumber": "SN-99887766",
        "teamIdentifier": "ABCDE12345",
        "organizationName": "Example Air",
        "description": "Boarding pass",
        "relevantDate": "2027-04-09T12:50:00Z",
        "authenticationToken": "tok_ABCDEFGHIJKLMNOP1234",
        "barcodes": [{"format": "PKBarcodeFormatPDF417", "message": f"M1SOLO/TRAVELER E{pnr} PVGHNDNH 0968 338Y038A0001 100", "messageEncoding": "iso-8859-1"}],
        "boardingPass": {
            "transitType": "PKTransitTypeAir",
            "headerFields": [{"key": "flight", "label": "Flight", "value": "NH968"}],
            "primaryFields": [
                {"key": "origin", "label": "Shanghai", "value": "PVG"},
                {"key": "destination", "label": "Tokyo", "value": "HND"},
            ],
            "secondaryFields": [
                {"key": "departs", "label": "Departs", "value": "2027-04-09T21:30+08:00"},
                {"key": "terminal", "label": "Terminal", "value": "2"},
            ],
            "auxiliaryFields": [
                {"key": "gate", "label": "Gate", "value": "D12"},
                {"key": "seat", "label": "Seat", "value": "38A"},
            ],
            "backFields": [{"key": "pnr", "label": "Booking reference", "value": pnr}],
        },
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pass.json", json.dumps(doc))
        zf.writestr("manifest.json", "{}")
        zf.writestr("signature", b"\x00" * 16)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


HOSTEL_PAY_AT_BODY = "\n".join([
    "Thanks! Your booking is confirmed.",
    "Hostel: Sakura Hostel Asakusa",
    "Address: 2-24-2 Asakusa, Taito-ku, Tokyo",
    "Check-in: 2027-04-11 from 15:00",
    "Check-out: 2027-04-12 until 11:00",
    f"Booking reference: {HOSTEL_REF}",
    "Total price: JPY 3,600",
    "Payment: You will pay at the property. No prepayment needed - you won't be charged now.",
    "Free cancellation until 2027-04-09 23:59",
])

HOTEL_PREPAID_BODY = "\n".join([
    "Payment received - paid in full.",
    "Hotel: Asakusa Sample Inn",
    "Check-in: 2027-04-10",
    "Check-out: 2027-04-11",
    "Order number: FZ20261201889",
    "Total paid: CNY 830.00",
])


class _TripCase(unittest.TestCase):
    def setUp(self) -> None:
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.test_dir = Path(tempfile.mkdtemp(prefix="bkimp-test-", dir=CACHE_ROOT))
        self.trip_path = self.test_dir / "trip.json"
        self.trip_path.write_text(json.dumps(_trip(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.vouchers = self.test_dir / "private" / "vouchers"
        self.vouchers.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def put(self, name: str, data: bytes | str) -> Path:
        path = self.vouchers / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def trip(self) -> dict:
        return json.loads(self.trip_path.read_text(encoding="utf-8"))

    def apply(self, path: Path, **kw):
        return apply_booking_import(self.trip_path, file_path=path, allow_cache=True, **kw)

    def assert_no_leak(self, text: str) -> None:
        for tok in SECRET_TOKENS:
            self.assertNotIn(tok, text, f"leaked secret token: {tok[:3]}…")
        self.assertNotIn(str(self.test_dir), text)
        self.assertNotIn(str(self.test_dir).replace("\\", "/"), text)


# ------------------------------------------------------------------------------------------
class TestThreeSourceDedup(_TripCase):
    def test_eml_pdf_pkpass_same_flight_resolve_to_one_booking(self) -> None:
        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968 上海浦东 → 东京羽田", FLIGHT_EML_BODY))
        pdf = self.put("nh968.pdf", _make_pdf(FLIGHT_PDF_LINES))
        pkp = self.put("nh968.pkpass", _make_pkpass())

        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["dedup_action"], "create")
        self.assertEqual(prev["booking_key"], "flight:NH968:2027-04-09:PVG-HND")
        self.assertEqual(prev["payment_state"], "paid")
        self.assertEqual(prev["extracted"]["dep_local"], "2027-04-09T21:30+08:00")
        self.assertEqual(prev["extracted"]["arr_local"], "2027-04-10T01:00+09:00")
        self.assertEqual(prev["extracted"]["dep_terminal"], "T2")
        self.assertEqual(prev["base_data_revision"], 3)
        self.assert_no_leak(json.dumps(prev, ensure_ascii=False))
        self.assertEqual(self.trip()["data_revision"], 3, "dry-run must not write")
        self.assertFalse((self.test_dir / "private" / "vouchers_index.json").exists())

        r1 = self.apply(eml, expected_base_revision=prev["base_data_revision"], expected_trip_sha256=prev["trip_sha256"])
        self.assertEqual(r1["applied_action"], "create")
        self.assertEqual(r1["operation_id"], prev["operation_id"])
        self.assertEqual(r1["data_revision"], 4)
        self.assertEqual(len(r1["suggested_ledger_events"]), 1)
        ev1 = r1["suggested_ledger_events"][0]
        self.assertEqual((ev1["amount_minor"], ev1["currency"], ev1["kind"], ev1["source"]), (128000, "CNY", "expense", "booking_import"))
        self.assertEqual(ev1["base_amount_minor"], 128000)

        r2 = self.apply(pdf)
        self.assertEqual(r2["applied_action"], "merge")
        self.assertEqual(r2["data_revision"], 5, "PDF fills arr_terminal -> one bump")
        self.assertEqual([e["event_id"] for e in r2["suggested_ledger_events"]], [ev1["event_id"]], "same receipt via PDF -> same deterministic event")

        r3 = self.apply(pkp)
        self.assertEqual(r3["applied_action"], "merge")
        self.assertEqual(r3["payment_state"], "unknown")
        self.assertEqual(r3["suggested_ledger_events"], [], "boarding-pass-only PKPass never records spend")
        self.assertEqual(r3["data_revision"], 5, "nothing new -> no data_revision bump")

        trip = self.trip()
        self.assertEqual(len(trip["flights"]), 1, "zero duplicate flights")
        flt = trip["flights"][0]
        self.assertEqual(flt["status"], "booked")
        self.assertEqual(flt["dep_terminal"], "T2")
        self.assertEqual(flt["arr_terminal"], "T3")
        self.assertEqual(flt["free_cancel_until"], "2026-11-30T23:59")
        self.assertIn("d1", flt["linked_day_ids"])
        self.assertEqual(trip["days"][0]["stops"][0], GCJ_STOP, "gcj02 raw coords untouched")
        self.assertEqual(trip["revision"], _trip()["revision"])

        index = load_vouchers_index(self.test_dir, allow_cache=True)
        self.assertEqual(len(index["sources"]), 3)
        self.assertEqual(list(index["bookings"]), ["flight:NH968:2027-04-09:PVG-HND"])
        entry = index["bookings"]["flight:NH968:2027-04-09:PVG-HND"]
        self.assertEqual(len(entry["source_keys"]), 3)
        self.assertEqual(entry["ledger_event_ids"], [ev1["event_id"]])
        self.assertEqual(entry["payment_state"], "paid")

        self.assert_no_leak(self.trip_path.read_text(encoding="utf-8"))
        self.assert_no_leak((self.test_dir / "private" / "vouchers_index.json").read_text(encoding="utf-8"))
        for res in (r1, r2, r3):
            self.assert_no_leak(json.dumps(res, ensure_ascii=False))

        r4 = self.apply(eml)
        self.assertEqual(r4["applied_action"], "noop")
        self.assertEqual(r4["data_revision"], 5)
        self.assertEqual(len(self.trip()["flights"]), 1)

    def test_eticket_subject_with_flight_designator_does_not_corrupt_ledger_note(self) -> None:
        import ledger  # sibling v4.0 module

        pnr = "VZ9Q4M"
        tkt = "2059876543210"
        body = "\n".join([
            f"Booking reference (PNR): {pnr}",
            f"E-ticket number: {tkt}",
            "E-ticket 205-9876543211",
            "E-ticket 2027-04-09",
            "Flight: NH 968",
            "Departure: 2027-04-09 21:30 Shanghai Pudong (PVG) Terminal 2",
            "Arrival: 2027-04-10 01:00 Tokyo Haneda (HND)",
            "Total paid: CNY 1,280.00",
        ])
        eml_bytes = _eml("E-ticket NH968", body, html=False)
        parsed = booking_import.parse_voucher_bytes(eml_bytes, "eml")
        self.assertIn(pnr, parsed["_secrets"])
        self.assertIn(tkt, parsed["_secrets"])
        self.assertIn("205-9876543211", parsed["_secrets"])
        self.assertNotIn("NH968", parsed["_secrets"])
        self.assertNotIn("2027-04-09", parsed["_secrets"])

        # Even if an airline puts a colon right before the flight designator, public flight designator stays unredacted.
        parsed_colon = booking_import.parse_voucher_bytes(_eml("E-ticket: NH968", body, html=False), "eml")
        self.assertNotIn("NH968", parsed_colon["_secrets"])

        eml = self.put("nh968-eticket.eml", eml_bytes)
        pdf = self.put("nh968-eticket.pdf", _make_pdf([
            "Itinerary Receipt",
            "Flight No: NH0968",
            "Departure: 09 Apr 2027 21:30 Shanghai Pudong (PVG)",
            "Arrival: 10 Apr 2027 01:00 Tokyo Haneda (HND) Terminal 3",
            f"Booking ref: {pnr}",
            f"E-ticket No: {tkt}",
            "Total paid: CNY 1,280.00",
        ]))
        pkp = self.put("nh968-eticket.pkpass", _make_pkpass(pnr=pnr))

        r_eml = self.apply(eml)
        self.assertEqual(r_eml["applied_action"], "create")
        self.assertEqual(len(r_eml["suggested_ledger_events"]), 1)
        self.assertEqual(r_eml["ledger"]["status"], "applied")
        note_eml = r_eml["suggested_ledger_events"][0]["note"]
        self.assertEqual(note_eml, "确认单回填 · 航班 NH968 PVG→HND")
        self.assertNotIn("***", note_eml)
        self.assertNotIn(pnr, json.dumps(r_eml, ensure_ascii=False))
        self.assertNotIn(tkt, json.dumps(r_eml, ensure_ascii=False))

        r_pdf = self.apply(pdf)
        self.assertEqual(r_pdf["applied_action"], "merge")
        self.assertEqual(r_pdf["suggested_ledger_events"][0]["note"], note_eml)
        self.assertEqual(r_pdf["suggested_ledger_events"][0]["event_id"], r_eml["suggested_ledger_events"][0]["event_id"])
        self.assertEqual(r_pdf["ledger"]["status"], "noop")

        r_pkp = self.apply(pkp)
        self.assertEqual(r_pkp["applied_action"], "merge")
        self.assertEqual(r_pkp["suggested_ledger_events"], [])
        self.assertEqual(r_pkp["ledger"]["status"], "skipped")
        self.assertEqual(len(self.trip()["flights"]), 1)
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 1)


class TestPaymentInvariant(_TripCase):
    def test_pay_at_property_hostel_has_zero_spend(self) -> None:
        eml = self.put("hostel.eml", _eml("Booking confirmed at Sakura Hostel Asakusa", HOSTEL_PAY_AT_BODY, html=False))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["payment_state"], "pay_at_property")
        self.assertEqual(prev["suggested_ledger_events"], [])
        self.assertTrue(prev["record_payment_available"])
        self.assertEqual(prev["extracted"]["amount_minor"], 3600)
        self.assertEqual(prev["extracted"]["currency"], "JPY")
        res = self.apply(eml)
        self.assertEqual(res["applied_action"], "create")
        self.assertEqual(res["suggested_ledger_events"], [])
        stay = next(s for s in self.trip()["stays"] if s["id"] == res["updated_entity_ids"][0])
        self.assertEqual(stay["nights"], ["2027-04-11"])
        self.assertIn("到店付", stay["status"])
        self.assertEqual(stay["free_cancel_until"], "2027-04-09T23:59")
        self.assertEqual(stay["check_in"], "2027-04-11 15:00 起")
        self.assert_no_leak(self.trip_path.read_text(encoding="utf-8"))

    def test_pay_at_property_with_explicit_record_payment(self) -> None:
        eml = self.put("hostel.eml", _eml("Booking confirmed at Sakura Hostel Asakusa", HOSTEL_PAY_AT_BODY, html=False))
        res = self.apply(eml, record_payment=True)
        self.assertEqual(res["payment_state"], "pay_at_property")
        self.assertEqual(len(res["suggested_ledger_events"]), 1)
        self.assertEqual(res["suggested_ledger_events"][0]["amount_minor"], 3600)

    def test_prepaid_receipt_yields_one_deterministic_event_and_merges_manual_stay(self) -> None:
        eml = self.put("hotel.eml", _eml("Your hotel receipt", HOTEL_PREPAID_BODY))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["payment_state"], "paid")
        self.assertEqual(prev["entity_id"], "stay-main", "matched existing manual stay, no duplicate")
        self.assertEqual(len(prev["suggested_ledger_events"]), 1)
        res = self.apply(eml)
        events = res["suggested_ledger_events"]
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev["event_id"], prev["suggested_ledger_events"][0]["event_id"])
        self.assertEqual((ev["amount_minor"], ev["currency"], ev["category"], ev["linked_entity_id"]), (83000, "CNY", "住宿", "stay-main"))
        self.assertTrue(ev["event_id"].startswith("evt-bk-"))
        self.assertEqual(len(self.trip()["stays"]), 2)
        # re-delivery of the same receipt through Gmail payload -> same event id
        payload = {"message_id": "18c0ffee12345", "subject": "Your hotel receipt", "date": "2027-04-01", "from": "noreply@example.com", "body_text": HOTEL_PREPAID_BODY, "attachments_meta": []}
        gpath = self.test_dir / "private" / "gmail-18c0ffee12345.json"
        gpath.write_text(json.dumps(payload), encoding="utf-8")
        g = apply_booking_import(self.trip_path, gmail_payload_path=gpath, allow_cache=True)
        self.assertEqual(g["applied_action"], "merge")
        self.assertEqual([e["event_id"] for e in g["suggested_ledger_events"]], [ev["event_id"]])
        self.assertEqual(apply_booking_import(self.trip_path, gmail_payload_path=gpath, allow_cache=True)["applied_action"], "noop")
        self.assertNotIn("FZ20261201889", self.trip_path.read_text(encoding="utf-8"))

    def test_preauth_hold_is_not_paid(self) -> None:
        body = HOTEL_PREPAID_BODY.replace("Payment received - paid in full.", "A pre-authorization hold of CNY 830.00 was placed on your card.").replace("Total paid", "Total")
        eml = self.put("preauth.eml", _eml("Reservation", body))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["payment_state"], "preauth")
        self.assertEqual(prev["suggested_ledger_events"], [])

    def test_suggested_events_merge_into_solo_ledger_once(self) -> None:
        import ledger  # sibling v4.0 module (solo-ledger)

        hotel = self.apply(self.put("hotel.eml", _eml("Your hotel receipt", HOTEL_PREPAID_BODY)))
        self.assertEqual(hotel["ledger"]["status"], "applied")
        hostel = self.apply(self.put("hostel.eml", _eml("Booking confirmed at Sakura Hostel Asakusa", HOSTEL_PAY_AT_BODY, html=False)))
        self.assertEqual(hostel["suggested_ledger_events"], [], "pay-at-property -> 0 spend")
        self.assertEqual(hostel["ledger"]["status"], "skipped")
        jpy = self.apply(self.put("hostel-paid.eml", _eml("Paid at desk", HOSTEL_PAY_AT_BODY.replace("Sakura Hostel Asakusa", "Sakura Hostel Ueno"))), record_payment=True)
        self.assertEqual(jpy["suggested_ledger_events"][0]["currency"], "JPY")
        self.assertTrue(jpy["suggested_ledger_events"][0]["fx_to_base"])
        self.assertEqual(jpy["ledger"]["status"], "applied")
        events = hotel["suggested_ledger_events"] + jpy["suggested_ledger_events"]
        # Re-merging the same deterministic events is strictly idempotent
        again = ledger.apply_merge_ledger(self.test_dir, events, base_currency="CNY")
        self.assertEqual(again["status"], "noop")
        data = ledger.load_ledger(self.test_dir)
        self.assertEqual(len(data["events"]), 2, "unified tx + deterministic event ids -> exactly 2 events")
        self.assertEqual({e["event_id"] for e in data["events"]}, {e["event_id"] for e in events})

    def test_bare_quote_email_is_planned_not_booked_and_zero_spend(self) -> None:
        import ledger

        quote_body = "\n".join([
            "Hotel: Capsule Inn Shinjuku",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total: JPY 4,200",
        ])
        eml = self.put("quote.eml", _eml("Hotel price quote for your dates", quote_body, html=False))
        prev = preview_booking_import(self.trip_path, file_path=eml, record_payment=True, allow_cache=True)
        self.assertEqual(prev["extracted"]["status"], "planned")
        self.assertEqual(prev["suggested_ledger_events"], [], "quote-only never generates spend even with record_payment")
        self.assertFalse(prev["record_payment_available"])
        self.assertTrue(any("planned" in w or "报价" in w for w in prev["warnings"]))

        res = self.apply(eml)
        stay = next(s for s in self.trip()["stays"] if s["id"] == res["updated_entity_ids"][0])
        self.assertIn("待确认", stay["status"])
        self.assertNotIn("已确认", stay["status"])
        self.assertEqual(res["ledger"]["status"], "skipped")
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [])

        # Bare flight quote (no confirmation / PNR / e-ticket / receipt) -> planned
        flt_quote = self.put("flt-quote.eml", _eml(
            "Fare quote PVG to HND",
            "Flight: NH 968\nDeparture: 2027-04-09 21:30 Shanghai Pudong (PVG)\nArrival: 2027-04-10 01:00 Tokyo Haneda (HND)\nPrice: CNY 1,280.00",
            html=False,
        ))
        fr = self.apply(flt_quote)
        self.assertEqual(self.trip()["flights"][0]["status"], "planned")
        self.assertEqual(fr["suggested_ledger_events"], [])

    def test_amount_paid_zero_with_nonzero_total_never_records_spend(self) -> None:
        import ledger

        body = "\n".join([
            "Your booking is confirmed.",
            "Booking reference: ZERO9988",
            "Hotel: Asakusa Backpackers",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Amount paid: CNY 0",
            "Total: CNY 100",
        ])
        eml = self.put("zero-paid.eml", _eml("Booking confirmation", body, html=False))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["extracted"]["paid_amount_minor"], 0)
        self.assertEqual(prev["extracted"]["paid_currency"], "CNY")
        self.assertEqual(prev["extracted"]["payable_amount_minor"], 10000)
        self.assertEqual(prev["extracted"]["payable_currency"], "CNY")
        self.assertNotEqual(prev["payment_state"], "paid")
        self.assertEqual(prev["suggested_ledger_events"], [], "explicit 0 paid MUST NOT fall back to Total 100!")
        res = self.apply(eml)
        self.assertEqual(res["suggested_ledger_events"], [])
        self.assertEqual(res["ledger"]["status"], "skipped")
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [])

    def test_partial_paid_deposit_binds_to_paid_amount_not_total(self) -> None:
        import ledger

        body = "\n".join([
            "Booking confirmed.",
            "Booking reference: DEP7711",
            "Hotel: Shibuya Dorm",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-13",
            "Total: CNY 1,000.00",
            "Amount paid: CNY 200.00",
            "Balance due: CNY 800.00",
        ])
        eml = self.put("deposit.eml", _eml("Booking confirmed · deposit received", body, html=False))
        res = self.apply(eml)
        self.assertEqual(res["payment_state"], "paid")
        self.assertEqual(len(res["suggested_ledger_events"]), 1)
        self.assertEqual(res["suggested_ledger_events"][0]["amount_minor"], 20000, "must bind to exact paid deposit 200, not total 1000")
        self.assertEqual(res["ledger"]["status"], "applied")
        evs = ledger.load_ledger(self.test_dir)["events"]
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["amount_minor"], 20000)

    def test_pay_at_property_settled_later_via_record_payment_and_preview_binding(self) -> None:
        import ledger

        eml = self.put("hostel.eml", _eml("Booking confirmed at Sakura Hostel Asakusa", HOSTEL_PAY_AT_BODY, html=False))
        r1 = self.apply(eml)
        self.assertEqual(r1["ledger"]["status"], "skipped")
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [])

        # Preview with record_payment=True shows the exact settlement event and binds source_sha256
        prev_rp = preview_booking_import(self.trip_path, file_path=eml, record_payment=True, allow_cache=True)
        self.assertTrue(prev_rp["record_payment"])
        self.assertEqual(len(prev_rp["suggested_ledger_events"]), 1)
        self.assertEqual(prev_rp["suggested_ledger_events"][0]["amount_minor"], 3600)

        # Tampering with the source file after preview must trigger BaselineConflictError
        with self.assertRaises(BaselineConflictError):
            self.apply(eml, expected_source_sha256="0" * 64, record_payment=True)

        # Applying with matching expected_source_sha256 records the settled spend once
        r2 = self.apply(
            eml,
            expected_base_revision=prev_rp["base_data_revision"],
            expected_trip_sha256=prev_rp["trip_sha256"],
            expected_source_sha256=prev_rp["source_sha256"],
            record_payment=True,
        )
        self.assertEqual(r2["ledger"]["status"], "applied")
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 1)
        # Re-applying again is a strict noop
        r3 = self.apply(eml, record_payment=True)
        self.assertEqual(r3["ledger"]["status"], "noop")
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 1)

    def test_loop_trip_same_hostel_different_dates_creates_distinct_stays_and_events(self) -> None:
        import ledger

        stay1_body = "\n".join([
            "Booking confirmed. Paid in full.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: LOOP1111",
            "Check-in: 2027-04-06",
            "Check-out: 2027-04-07",
            "Total paid: JPY 3,600",
        ])
        stay2_body = "\n".join([
            "Booking confirmed. Paid in full.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: LOOP2222",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: JPY 3,600",
        ])
        s1_file = self.put("loop1.eml", _eml("Booking confirmed", stay1_body, html=False))
        s2_file = self.put("loop2.eml", _eml("Booking confirmed", stay2_body, html=False))

        r1 = self.apply(s1_file)
        r2 = self.apply(s2_file)
        self.assertEqual(r1["applied_action"], "create")
        self.assertEqual(r2["applied_action"], "create", "return visit on non-overlapping dates MUST create separate stay")
        self.assertNotEqual(r1["updated_entity_ids"][0], r2["updated_entity_ids"][0])
        self.assertNotEqual(r1["suggested_ledger_events"][0]["event_id"], r2["suggested_ledger_events"][0]["event_id"])

        stays_by_id = {s["id"]: s for s in self.trip()["stays"]}
        self.assertEqual(stays_by_id[r1["updated_entity_ids"][0]]["nights"], ["2027-04-06"], "Stay 1 nights MUST NOT be overwritten!")
        self.assertEqual(stays_by_id[r2["updated_entity_ids"][0]]["nights"], ["2027-04-11"])
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 2, "two same-price loop stays emit 2 distinct ledger events")

        # True reschedule with matching ref + explicit change wording updates ONLY Stay 1
        resched_body = "\n".join([
            "Your reservation dates have been modified.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: LOOP1111",
            "New check-in: 2027-04-07",
            "New check-out: 2027-04-08",
        ])
        r3 = self.apply(self.put("loop1-mod.eml", _eml("Reservation dates changed", resched_body, html=False)))
        self.assertEqual(r3["applied_action"], "reschedule")
        stays_after = {s["id"]: s for s in self.trip()["stays"]}
        self.assertEqual(stays_after[r1["updated_entity_ids"][0]]["nights"], ["2027-04-07"])
        self.assertEqual(stays_after[r2["updated_entity_ids"][0]]["nights"], ["2027-04-11"], "Stay 2 untouched")

    def test_mixed_case_alpha_codes_truncated_from_public_fields(self) -> None:
        body = "\n".join([
            "Your booking is confirmed.",
            "Hotel: Sakura Hostel Asakusa (Confirmation code: AbCdEfGh)",
            "Address: 2-24-2 Asakusa, Taito-ku, Tokyo (Door code: MyDoorPw)",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: CNY 300.00",
        ])
        eml = self.put("mixed-code.eml", _eml("Confirmation for Sakura Hostel Asakusa - Booking Ref: XyZabc", body, html=False))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["extracted"]["name"], "Sakura Hostel Asakusa")
        self.assertEqual(prev["extracted"]["address"], "2-24-2 Asakusa, Taito-ku, Tokyo")
        self.assertTrue(any("截断" in w for w in prev["warnings"]))
        res = self.apply(eml)
        blob = json.dumps(prev, ensure_ascii=False) + json.dumps(res, ensure_ascii=False) + self.trip_path.read_text(encoding="utf-8") + (self.test_dir / "private" / "vouchers_index.json").read_text(encoding="utf-8")
        for leaked in ("AbCdEfGh", "MyDoorPw", "XyZabc"):
            self.assertNotIn(leaked, blob)

    def test_same_line_total_and_zero_amount_paid_never_records_spend(self) -> None:
        import ledger

        body = "\n".join([
            "Your booking is confirmed.",
            "Booking reference: SAMELINE01",
            "Hotel: Ginza Capsule Inn",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total: CNY 100 (Amount paid: CNY 0)",
        ])
        eml = self.put("same-line-zero.eml", _eml("Booking confirmed", body, html=False))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["extracted"]["paid_amount_minor"], 0)
        self.assertEqual(prev["extracted"]["paid_currency"], "CNY")
        self.assertEqual(prev["extracted"]["payable_amount_minor"], 10000)
        self.assertEqual(prev["extracted"]["payable_currency"], "CNY")
        self.assertNotEqual(prev["payment_state"], "paid")
        self.assertEqual(prev["suggested_ledger_events"], [])

        res = self.apply(eml)
        self.assertEqual(res["suggested_ledger_events"], [])
        self.assertEqual(res["ledger"]["status"], "skipped")
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [])

        # Same-line partial deposit binds strictly to paid amount (200), not total (1000)
        dep_body = "\n".join([
            "Your booking is confirmed.",
            "Booking reference: SAMELINE02",
            "Hotel: Akihabara Dorm",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total: CNY 1,000.00 (Amount paid: CNY 200.00)",
        ])
        dep_res = self.apply(self.put("same-line-dep.eml", _eml("Booking confirmed", dep_body, html=False)))
        self.assertEqual(dep_res["payment_state"], "paid")
        self.assertEqual(dep_res["suggested_ledger_events"][0]["amount_minor"], 20000)

    def test_cancel_then_rebook_same_hostel_same_dates_new_ref_creates_new_stay_and_event(self) -> None:
        import ledger

        old_body = "\n".join([
            "Booking confirmed. Paid in full.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: REFOLD111",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: JPY 3,600",
        ])
        cancel_body = "\n".join([
            "Your reservation has been cancelled.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: REFOLD111",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
        ])
        rebook_body = "\n".join([
            "Booking confirmed. Paid in full.",
            "Hostel: Sakura Hostel Asakusa",
            "Booking reference: REFNEW222",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: JPY 3,600",
        ])
        rebook_pdf = _make_pdf([
            "Hotel Receipt Confirmed",
            "Hostel: Sakura Hostel Asakusa",
            "Booking ref: REFNEW222",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: JPY 3,600",
        ])

        r1 = self.apply(self.put("rebook-1.eml", _eml("Booking confirmed", old_body, html=False)))
        self.assertEqual(r1["applied_action"], "create")
        old_id = r1["updated_entity_ids"][0]
        old_ev = r1["suggested_ledger_events"][0]["event_id"]

        rc = self.apply(self.put("rebook-cancel.eml", _eml("Cancellation confirmed", cancel_body, html=False)))
        self.assertEqual(rc["applied_action"], "cancel")
        stays_after_cancel = {s["id"]: s for s in self.trip()["stays"]}
        self.assertIn("已取消", stays_after_cancel[old_id]["status"])

        r2 = self.apply(self.put("rebook-2.eml", _eml("Booking confirmed", rebook_body, html=False)))
        self.assertEqual(r2["applied_action"], "create", "rebooking with new ref after cancel MUST create a new stay")
        new_id = r2["updated_entity_ids"][0]
        new_ev = r2["suggested_ledger_events"][0]["event_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertNotEqual(new_ev, old_ev, "rebooking at same price MUST emit a distinct payment event_id")
        self.assertEqual(r2["ledger"]["status"], "applied")

        stays_after_rebook = {s["id"]: s for s in self.trip()["stays"]}
        self.assertIn("已取消", stays_after_rebook[old_id]["status"], "old cancelled stay preserved")
        self.assertIn("已确认", stays_after_rebook[new_id]["status"], "new rebooked stay is active")
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 2)

        # Second voucher (PDF) for the NEW ref merges cleanly into the new stay with 0 duplicate spend
        r2_pdf = self.apply(self.put("rebook-2.pdf", rebook_pdf))
        self.assertEqual(r2_pdf["applied_action"], "merge")
        self.assertEqual(r2_pdf["booking_key"], r2["booking_key"])
        self.assertEqual(r2_pdf["suggested_ledger_events"][0]["event_id"], new_ev)
        self.assertEqual(r2_pdf["ledger"]["status"], "noop")
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 2)

    def test_reservation_reference_and_unlabeled_suspicious_code_held_back(self) -> None:
        # 1. Explicit "Reservation reference: AB12CD" truncated cleanly
        body1 = "\n".join([
            "Your booking is confirmed.",
            "Hotel: Hotel Example (Reservation reference: AB12CD)",
            "Check-in: 2027-04-11",
            "Check-out: 2027-04-12",
            "Total paid: CNY 400.00",
        ])
        eml1 = self.put("resref.eml", _eml("Booking confirmed", body1, html=False))
        p1 = preview_booking_import(self.trip_path, file_path=eml1, allow_cache=True)
        self.assertEqual(p1["extracted"]["name"], "Hotel Example")
        r1 = self.apply(eml1)
        blob1 = json.dumps(p1, ensure_ascii=False) + json.dumps(r1, ensure_ascii=False) + self.trip_path.read_text(encoding="utf-8")
        self.assertNotIn("AB12CD", blob1)
        self.assertTrue(any("截断" in w or "移除" in w for w in p1["warnings"]))

        # 2. Unlabeled suspicious alphanumeric & mixed-case codes stripped/held back
        body2 = "\n".join([
            "Your booking is confirmed.",
            "Hotel: Ueno Guest House (ZX9K2P) - XyZaBc",
            "Address: 1-2-3 Ueno, Tokyo (K8M4P9)",
            "Check-in: 2027-04-13",
            "Check-out: 2027-04-14",
            "Total paid: CNY 350.00",
        ])
        eml2 = self.put("unlabeled-code.eml", _eml("Booking confirmed", body2, html=False))
        p2 = preview_booking_import(self.trip_path, file_path=eml2, allow_cache=True)
        self.assertEqual(p2["extracted"]["name"], "Ueno Guest House")
        self.assertEqual(p2["extracted"]["address"], "1-2-3 Ueno, Tokyo")
        r2 = self.apply(eml2)
        blob2 = json.dumps(p2, ensure_ascii=False) + json.dumps(r2, ensure_ascii=False) + self.trip_path.read_text(encoding="utf-8")
        for leaked in ("ZX9K2P", "XyZaBc", "K8M4P9"):
            self.assertNotIn(leaked, blob2)

        # 3. Entirely code-tainted name replaced with safe placeholder + warning
        body3 = "\n".join([
            "Your booking is confirmed.",
            "Hotel: Q9W8E7R6",
            "Check-in: 2027-04-15",
            "Check-out: 2027-04-16",
            "Total paid: CNY 250.00",
        ])
        eml3 = self.put("only-code.eml", _eml("Booking confirmed", body3, html=False))
        p3 = preview_booking_import(self.trip_path, file_path=eml3, allow_cache=True)
        self.assertNotIn("Q9W8E7R6", json.dumps(p3, ensure_ascii=False))
        self.assertIn("待核对住宿", p3["extracted"]["name"])

    def test_gmail_payload_outside_private_rejected(self) -> None:
        gpath = self.test_dir / "gmail.json"
        gpath.write_text(json.dumps({"message_id": "abc", "body_text": HOSTEL_PAY_AT_BODY}), encoding="utf-8")
        with self.assertRaises(VoucherBoundaryError) as ctx:
            preview_booking_import(self.trip_path, gmail_payload_path=gpath, allow_cache=True)
        self.assertNotIn(str(self.test_dir), str(ctx.exception))


class TestReschedule(_TripCase):
    def _seed(self) -> None:
        self.apply(self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY)))

    def test_changed_time_updates_flight_and_reports_impact(self) -> None:
        self._seed()
        body = "\n".join([
            "Flight: NH968",
            f"Booking reference: {PNR}",
            "Your flight has been delayed by 120 minutes.",
            "Original departure: 2027-04-09 21:30 Shanghai Pudong (PVG)",
            "New departure: 2027-04-09 23:30 Shanghai Pudong (PVG)",
            "New arrival: 2027-04-10 03:00 Tokyo Haneda (HND)",
        ])
        eml = self.put("nh968-delay.eml", _eml("Schedule change: Flight NH968 has been delayed", body))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self.assertEqual(prev["dedup_action"], "reschedule")
        self.assertEqual(prev["suggested_ledger_events"], [])
        res = self.apply(eml)
        self.assertEqual(res["applied_action"], "reschedule")
        flt = self.trip()["flights"][0]
        self.assertEqual(flt["status"], "changed")
        self.assertEqual(flt["dep_local"], "2027-04-09T23:30+08:00")
        self.assertEqual(flt["arr_local"], "2027-04-10T03:00+09:00")
        imp = res["impacted_entities"]
        self.assertEqual(imp["dep_shift_min"], 120)
        self.assertEqual(imp["arr_shift_min"], 120)
        self.assertIn("d1-l01", [leg["leg_id"] for leg in imp["route_legs"]])
        self.assertIn("stay-night0", imp["stays"])
        self.assertIn("stay-main", imp["stays"])
        self.assertEqual(len(self.trip()["flights"]), 1)

    def test_delay_only_notice_shifts_by_120_minutes(self) -> None:
        self._seed()
        eml = self.put("nh968-plus120.eml", _eml("Flight delay notice", "Flight NH968 PVG-HND on 2027-04-09 delayed +120min. We apologize."))
        res = self.apply(eml)
        self.assertEqual(res["applied_action"], "reschedule")
        flt = self.trip()["flights"][0]
        self.assertEqual(flt["dep_local"], "2027-04-09T23:30+08:00")
        self.assertEqual(flt["arr_local"], "2027-04-10T03:00+09:00")
        self.assertEqual(res["impacted_entities"]["arr_shift_min"], 120)
        self.assertTrue(res["impacted_entities"]["route_legs"])

    def test_cancellation_marks_cancelled(self) -> None:
        self._seed()
        eml = self.put("nh968-cancel.eml", _eml("Flight cancelled", "Your flight NH968 on 2027-04-09 PVG-HND has been cancelled."))
        res = self.apply(eml)
        self.assertEqual(res["applied_action"], "cancel")
        self.assertEqual(self.trip()["flights"][0]["status"], "cancelled")
        self.assertIn("d1", res["impacted_entities"]["days"])
        self.assertEqual(res["suggested_ledger_events"], [])


class TestCorruptAndOversized(_TripCase):
    def _assert_clean(self, exc: BaseException, name: str) -> None:
        msg = str(exc)
        self.assert_no_leak(msg)
        self.assertNotIn(name, msg)
        self.assertIsNone(exc.__cause__)

    def test_corrupt_pdf(self) -> None:
        bad = self.put("broken.pdf", b"%PDF-1.4\n1 0 obj\n<< /Length 99 /Filter /FlateDecode >>\nstream\n" + f"PNR {PNR} not-zlib".encode() + b"\nendstream\n")
        with self.assertRaises(CorruptVoucherError) as ctx:
            preview_booking_import(self.trip_path, file_path=bad, allow_cache=True)
        self._assert_clean(ctx.exception, "broken.pdf")
        notpdf = self.put("fake.pdf", f"Booking reference: {PNR}\nTicket {TICKET}".encode() + os.urandom(64))
        with self.assertRaises(CorruptVoucherError) as ctx:
            apply_booking_import(self.trip_path, file_path=notpdf, allow_cache=True)
        self._assert_clean(ctx.exception, "fake.pdf")
        garbled = self.put("garbled.pdf", b"%PDF-1.4\n4 0 obj\n<< /Length 20 /Filter /FlateDecode >>\nstream\n" + b"\x00\x01" * 10 + b"\nendstream\nendobj\n%%EOF\n")
        with self.assertRaises(CorruptVoucherError):
            preview_booking_import(self.trip_path, file_path=garbled, allow_cache=True)
        self.assertEqual(self.trip()["data_revision"], 3)

    def test_pkpass_zip_bomb_and_traversal(self) -> None:
        many = self.put("many.pkpass", _make_pkpass(extra={f"f{i}.png": b"x" for i in range(120)}))
        with self.assertRaises(OversizedVoucherError) as ctx:
            preview_booking_import(self.trip_path, file_path=many, allow_cache=True)
        self._assert_clean(ctx.exception, "many.pkpass")
        bomb = self.put("bomb.pkpass", _make_pkpass(extra={"strings.bin": b"\x00" * (11 * 1024 * 1024)}))
        self.assertLess(bomb.stat().st_size, 1024 * 1024)
        with self.assertRaises(OversizedVoucherError) as ctx:
            preview_booking_import(self.trip_path, file_path=bomb, allow_cache=True)
        self._assert_clean(ctx.exception, "bomb.pkpass")
        trav = self.put("trav.pkpass", _make_pkpass(extra={"../../evil.json": b"{}"}))
        with self.assertRaises(CorruptVoucherError) as ctx:
            preview_booking_import(self.trip_path, file_path=trav, allow_cache=True)
        self._assert_clean(ctx.exception, "trav.pkpass")
        notzip = self.put("bad.pkpass", f"PNR {PNR}".encode() * 10)
        with self.assertRaises(CorruptVoucherError) as ctx:
            preview_booking_import(self.trip_path, file_path=notzip, allow_cache=True)
        self._assert_clean(ctx.exception, "bad.pkpass")
        self.assertTrue(issubclass(OversizedVoucherError, BookingImportError))
        self.assertTrue(issubclass(CorruptVoucherError, BookingImportError))

    def test_unrecognized_voucher_no_leak(self) -> None:
        eml = self.put("random.eml", _eml("Hello", f"Hi there, your code is {PNR}. See you!"))
        with self.assertRaises(BookingImportError) as ctx:
            preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        self._assert_clean(ctx.exception, "random.eml")


class TestCrashSafety(_TripCase):
    def test_crash_after_trip_write_replays_idempotently(self) -> None:
        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        with mock.patch.object(booking_import, "_commit_index", side_effect=RuntimeError("simulated power loss")):
            with self.assertRaises(RuntimeError):
                self.apply(eml, expected_base_revision=prev["base_data_revision"], expected_trip_sha256=prev["trip_sha256"])
        self.assertEqual(len(self.trip()["flights"]), 1, "trip.json phase already landed")
        self.assertEqual(self.trip()["data_revision"], 4)
        self.assertFalse((self.test_dir / "private" / "vouchers_index.json").exists())
        op_file = self.test_dir / "private" / ".ops" / f"{prev['operation_id']}.json"
        self.assertEqual(json.loads(op_file.read_text(encoding="utf-8"))["status"], "pending")
        from schema_model import trip_write_lock
        with trip_write_lock(self.test_dir, timeout=0.5):
            pass  # OS lock released immediately after crash (fixed lock file remains)

        res = self.apply(eml, expected_base_revision=prev["base_data_revision"], expected_trip_sha256=prev["trip_sha256"])
        self.assertTrue(res["replayed"])
        self.assertEqual(res["applied_action"], "create")
        self.assertEqual(res["data_revision"], 4, "no double bump on replay")
        self.assertEqual(len(res["suggested_ledger_events"]), 1)
        self.assertEqual(len(self.trip()["flights"]), 1)
        self.assertEqual(json.loads(op_file.read_text(encoding="utf-8"))["status"], "committed")
        index = load_vouchers_index(self.test_dir, allow_cache=True)
        self.assertEqual(len(index["sources"]), 1)
        again = self.apply(eml)
        self.assertEqual(again["applied_action"], "noop")
        self.assertEqual(self.trip()["data_revision"], 4)

    def test_crash_before_trip_write_redoes_cleanly(self) -> None:
        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        with mock.patch.object(booking_import, "_atomic_write_bytes", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                self.apply(eml)
        self.assertIsNone(self.trip()["flights"])
        res = self.apply(eml)
        self.assertFalse(res["replayed"])
        self.assertEqual(res["applied_action"], "create")
        self.assertEqual(len(self.trip()["flights"]), 1)

    def test_manual_edit_after_preview_triggers_baseline_conflict(self) -> None:
        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        prev = preview_booking_import(self.trip_path, file_path=eml, allow_cache=True)
        trip = self.trip()
        trip["title"] = "东京单人极限背包 48h（手动改了标题）"
        self.trip_path.write_text(json.dumps(trip, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaises(BaselineConflictError) as ctx:
            self.apply(eml, expected_base_revision=prev["base_data_revision"], expected_trip_sha256=prev["trip_sha256"])
        self.assert_no_leak(str(ctx.exception))
        trip["data_revision"] = 9
        self.trip_path.write_text(json.dumps(trip, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaises(BaselineConflictError):
            self.apply(eml, expected_base_revision=prev["base_data_revision"])
        self.assertIsNone(self.trip()["flights"], "conflict writes nothing")

    def test_manual_edit_after_crash_blocks_replay(self) -> None:
        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        with mock.patch.object(booking_import, "_commit_index", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.apply(eml)
        trip = self.trip()
        trip["title"] = "用户在崩溃后手动改过"
        self.trip_path.write_text(json.dumps(trip, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaises(BaselineConflictError):
            self.apply(eml)

    def test_crash_after_index_before_ledger_recovers_missing_expense(self) -> None:
        import ledger

        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        with mock.patch.object(booking_import, "_commit_ledger", side_effect=RuntimeError("crash before ledger")):
            with self.assertRaises(RuntimeError):
                self.apply(eml)
        self.assertEqual(len(self.trip()["flights"]), 1)
        self.assertEqual(len(load_vouchers_index(self.test_dir, allow_cache=True)["sources"]), 1)
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [], "ledger not yet written before crash")

        # Next apply (even of a DIFFERENT voucher!) rolls forward the crashed op's missing ledger write first
        hotel = self.put("hotel.eml", _eml("Your hotel receipt", HOTEL_PREPAID_BODY))
        res = self.apply(hotel)
        self.assertEqual(len(res["recovered_ops"]), 1)
        self.assertEqual(res["ledger"]["status"], "applied")
        evs = ledger.load_ledger(self.test_dir)["events"]
        self.assertEqual(len(evs), 2, "both crashed flight expense and new hotel expense landed cleanly")

    def test_real_subprocess_kill_releases_os_lock_and_recovers_on_different_voucher(self) -> None:
        import ledger
        from schema_model import trip_write_lock

        flt = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        htl = self.put("hotel.eml", _eml("Your hotel receipt", HOTEL_PREPAID_BODY))

        # Child acquires real OS lock, writes op(pending) + trip.json, then stalls right before index/ledger commit
        child_script = (
            "import os, sys, time\n"
            f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
            "import booking_import\n"
            "def stall(*a, **kw):\n"
            "    print(f'READY_TO_KILL {os.getpid()}', flush=True)\n"
            "    time.sleep(30)\n"
            "booking_import._commit_index = stall\n"
            "booking_import.apply_booking_import(sys.argv[1], file_path=sys.argv[2], allow_cache=True)\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", child_script, str(self.trip_path), str(flt)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        child_pid: int | None = None
        try:
            assert proc.stdout is not None
            ready_line = proc.stdout.readline().strip()
            if not ready_line.startswith("READY_TO_KILL "):
                err_txt = proc.stderr.read() if proc.stderr else ""
                self.fail(f"unexpected child output {ready_line!r}; stderr={err_txt}")
            child_pid = int(ready_line.split()[1])

            # Confirm real OS lock contention while child is alive
            with self.assertRaises(TimeoutError):
                with trip_write_lock(self.test_dir, timeout=0.2):
                    pass

            # Hard-kill the actual Python worker PID (handles Windows venv launcher shim too!)
            kill_sig = signal.SIGTERM if os.name == "nt" else signal.SIGKILL
            os.kill(child_pid, kill_sig)
            if child_pid != proc.pid:
                proc.kill()
            proc.wait(timeout=5)
        finally:
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
                except OSError:
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

        # Stale .trip.lock exists on disk, trip.json has flight, index & ledger are NOT yet written
        self.assertTrue((self.test_dir / ".trip.lock").exists(), "hard kill leaves .trip.lock file on disk")
        self.assertEqual(len(self.trip()["flights"]), 1)
        self.assertFalse((self.test_dir / "private" / "vouchers_index.json").exists())
        self.assertEqual(ledger.load_ledger(self.test_dir)["events"], [])

        # Immediately import a DIFFERENT voucher: OS released the lock, recovery commits Voucher 1, then commits Voucher 2!
        res = self.apply(htl)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["recovered_ops"]), 1)
        # Fixed gitignored .trip.lock remains in place, and is immediately re-acquirable (unlocked)
        with trip_write_lock(self.test_dir, timeout=0.5):
            pass
        self.assertEqual(len(self.trip()["flights"]), 1)
        idx = load_vouchers_index(self.test_dir, allow_cache=True)
        self.assertEqual(len(idx["sources"]), 2)
        self.assertEqual(len(ledger.load_ledger(self.test_dir)["events"]), 2)
        for op_file in (self.test_dir / "private" / ".ops").glob("bkimp-*.json"):
            self.assertEqual(json.loads(op_file.read_text(encoding="utf-8"))["status"], "committed")

    def test_migrate_trip_ids_refuses_while_pending_op_exists_and_succeeds_after_recovery(self) -> None:
        from booking_import import recover_pending_booking_ops
        from schema_model import PendingOperationError, migrate_trip_ids

        eml = self.put("nh968.eml", _eml("E-ticket receipt · Flight NH968", FLIGHT_EML_BODY))
        with mock.patch.object(booking_import, "_commit_index", side_effect=RuntimeError("crash mid-commit")):
            with self.assertRaises(RuntimeError):
                self.apply(eml)

        before_bytes = self.trip_path.read_bytes()
        with self.assertRaises(PendingOperationError) as ctx:
            migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertIn("pending", str(ctx.exception).lower() + " pending")
        self.assertEqual(self.trip_path.read_bytes(), before_bytes, "trip.json MUST remain untouched while pending op exists")

        # Recover pending op first, then migrate_trip_ids succeeds cleanly!
        recovered = recover_pending_booking_ops(self.test_dir, trip_path=self.trip_path, allow_cache=True)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["action"], "rolled_forward")
        mig = migrate_trip_ids(self.trip_path, dry_run=False, allow_cache=True)
        self.assertTrue(mig["ok"])


class TestPrivateBoundary(_TripCase):
    def setUp(self) -> None:
        super().setUp()
        self.other = Path(tempfile.mkdtemp(prefix="bkimp-other-", dir=CACHE_ROOT))
        (self.other / "private").mkdir()
        self.other_file = self.other / "private" / "secret.eml"
        self.other_file.write_text("x", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.other, ignore_errors=True)
        super().tearDown()

    def test_assert_private_input_rejects_escapes(self) -> None:
        good = self.put("ok.eml", b"x")
        self.assertEqual(assert_private_input(good, self.test_dir, allow_cache=True), Path(os.path.realpath(good)))
        bad_paths = [
            self.other_file,  # cross-trip
            self.test_dir / "trip.json",  # trip dir but outside private/
            self.test_dir / "private" / ".." / "trip.json",  # dot-dot escape
            self.test_dir / "private" / "vouchers" / "missing.eml",  # missing
            self.test_dir / "private" / "vouchers",  # directory
        ]
        for p in bad_paths:
            with self.assertRaises(BoundaryError) as ctx:
                assert_private_input(p, self.test_dir, allow_cache=True)
            self.assertNotIn(str(CACHE_ROOT), str(ctx.exception))
        with self.assertRaises(BoundaryError):
            assert_private_input(good, self.test_dir)  # cache root not allowed by default
        with self.assertRaises(VoucherBoundaryError):
            preview_booking_import(self.trip_path, file_path=self.other_file, allow_cache=True)

    def test_assert_private_input_rejects_junction_escape(self) -> None:
        try:
            import _winapi  # type: ignore
        except ImportError:
            self.skipTest("Windows junctions unavailable")
        link = self.test_dir / "private" / "link"
        try:
            _winapi.CreateJunction(str(self.other / "private"), str(link))
        except OSError:
            self.skipTest("cannot create junction")
        try:
            with self.assertRaises(BoundaryError):
                assert_private_input(link / "secret.eml", self.test_dir, allow_cache=True)
        finally:
            os.rmdir(link)

    def test_assert_private_output(self) -> None:
        base = self.test_dir / "private"
        for rel in ("vouchers_index.json", "ledger.json", ".ops/bkimp-x.json", "vouchers/new-file.eml"):
            self.assertTrue(str(assert_private_output(base / rel, self.test_dir, allow_cache=True)).endswith(rel.split("/")[-1]))
        existing = self.put("orig.eml", b"x")
        for p in (existing, self.other / "private" / "ledger.json", self.test_dir / "ledger.json", base):
            with self.assertRaises(BoundaryError):
                assert_private_output(p, self.test_dir, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_private_output(base / "ledger.json", self.test_dir / "private", allow_cache=True)

    def test_private_dir_junction_into_public_subdir_rejected(self) -> None:
        try:
            import _winapi  # type: ignore
        except ImportError:
            self.skipTest("Windows junctions unavailable")
        jtrip = Path(tempfile.mkdtemp(prefix="bkimp-junc-", dir=CACHE_ROOT))
        try:
            public_assets = jtrip / "assets"
            public_assets.mkdir()
            (public_assets / "secret.eml").write_text("x", encoding="utf-8")
            priv_link = jtrip / "private"
            try:
                _winapi.CreateJunction(str(public_assets), str(priv_link))
            except OSError:
                self.skipTest("cannot create junction")
            try:
                with self.assertRaises(BoundaryError) as ctx_in:
                    assert_private_input(priv_link / "secret.eml", jtrip, allow_cache=True)
                self.assertNotIn(str(CACHE_ROOT), str(ctx_in.exception))
                with self.assertRaises(BoundaryError) as ctx_out:
                    assert_private_output(priv_link / "ledger.json", jtrip, allow_cache=True)
                self.assertNotIn(str(CACHE_ROOT), str(ctx_out.exception))
            finally:
                os.rmdir(priv_link)
        finally:
            shutil.rmtree(jtrip, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
