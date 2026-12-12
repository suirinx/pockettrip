"""v5.0 foundation tests: io_primitives, flight_utils, trip_identity and boundary hardening."""
from __future__ import annotations

from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import boundary  # noqa: E402
from boundary import (  # noqa: E402
    CACHE_ROOT,
    BoundaryError,
    assert_exact_file_target,
    assert_lock_file,
    assert_not_private_source,
    assert_ops_dir,
    assert_private_dir_safe,
    assert_private_output,
    assert_safe_cleanup_target,
    assert_safe_output_subdir,
    resolve_library_root,
    safe_copy_file,
    sanitize_public_text,
    sanitize_public_text_urls,
    sanitize_public_url,
    trip_lock_path,
)
from flight_utils import (  # noqa: E402
    AmbiguousFlightError,
    AmbiguousTimeError,
    FlightNotFoundError,
    eta_delta_minutes,
    flight_key,
    merge_status_fields,
    normalize_flight_code,
    parse_eta,
    public_status_links,
    resolve_flight,
    resolve_flight_ref,
)
from io_primitives import (  # noqa: E402
    CorruptStateError,
    LockTimeoutError,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    file_write_lock,
    is_lock_held,
    read_json_strict_or_missing,
)
from trip_identity import (  # noqa: E402
    TripIdentity,
    TripIdentityError,
    assert_same_trip,
    derive_legacy_ledger_id,
    resolve_trip_identity,
)


def _make_dir_link(link: Path, target: Path) -> bool:
    """Create a directory symlink, falling back to a Windows junction. False if not permitted."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
        )
        return res.returncode == 0 and link.exists()
    return False


def _make_file_link(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link)
        return True
    except (OSError, NotImplementedError):
        return False


def _remove_link(path: Path) -> None:
    try:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            if path.is_dir() and os.name == "nt":
                os.rmdir(path)
            else:
                os.unlink(path)
    except OSError:
        pass


class _CacheDirCase(unittest.TestCase):
    def setUp(self) -> None:
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="v5-io-", dir=CACHE_ROOT))
        self.links: list[Path] = []

    def tearDown(self) -> None:
        for link in self.links:
            _remove_link(link)
        shutil.rmtree(self.root, ignore_errors=True)

    def dir_link(self, link: Path, target: Path) -> None:
        if not _make_dir_link(link, target):
            self.skipTest("当前系统不允许创建符号链接/目录联接")
        self.links.append(link)


# ---------------------------------------------------------------------------
# io_primitives
# ---------------------------------------------------------------------------

_LOCK_CHILD = textwrap.dedent(
    """
    import sys, time
    sys.path.insert(0, sys.argv[1])
    from io_primitives import file_write_lock
    with file_write_lock(sys.argv[2], timeout_s=10):
        print("LOCKED", flush=True)
        time.sleep(float(sys.argv[3]))
    print("RELEASED", flush=True)
    """
)


class FileWriteLockTests(_CacheDirCase):
    def _spawn_holder(self, lock: Path, hold_s: float) -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", _LOCK_CHILD, str(SCRIPTS_DIR), str(lock), str(hold_s)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        line = proc.stdout.readline().strip()
        self.assertEqual(line, "LOCKED", proc.stderr.read() if line != "LOCKED" else "")
        return proc

    def test_cross_process_exclusion_and_file_kept(self):
        lock = self.root / ".trip.lock"
        proc = self._spawn_holder(lock, 1.5)
        try:
            with self.assertRaises(LockTimeoutError):
                with file_write_lock(lock, timeout_s=0.3):
                    pass
            t0 = time.monotonic()
            with file_write_lock(lock, timeout_s=10) as got:
                self.assertEqual(got, lock)
                waited = time.monotonic() - t0
            self.assertGreater(waited, 0.3)
        finally:
            proc.wait(timeout=20)
            proc.stdout.close()
            proc.stderr.close()
        self.assertTrue(lock.exists(), "固定锁文件绝不删除")
        with file_write_lock(lock, timeout_s=1):
            pass

    def test_hard_killed_holder_releases(self):
        lock = self.root / ".quotes.lock"
        proc = self._spawn_holder(lock, 30)
        proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()
        with file_write_lock(lock, timeout_s=5):
            self.assertTrue(is_lock_held(lock))
        self.assertFalse(is_lock_held(lock))

    def test_reentrant_same_thread_and_already_locked(self):
        lock = self.root / ".trip.lock"
        with file_write_lock(lock, timeout_s=1):
            with file_write_lock(lock, timeout_s=0.2):
                with file_write_lock(lock, _already_locked=True):
                    self.assertTrue(is_lock_held(lock))
            self.assertTrue(is_lock_held(lock))
        self.assertFalse(is_lock_held(lock))

    def test_other_thread_is_excluded(self):
        lock = self.root / ".trip.lock"
        result: dict[str, object] = {}

        def worker():
            try:
                with file_write_lock(lock, timeout_s=0.3):
                    result["got"] = True
            except LockTimeoutError:
                result["timeout"] = True

        with file_write_lock(lock, timeout_s=1):
            t = threading.Thread(target=worker)
            t.start()
            t.join(5)
        self.assertTrue(result.get("timeout"))

    def test_compatible_with_schema_model_trip_write_lock(self):
        from schema_model import trip_write_lock

        trip = self.root / "trip"
        trip.mkdir()
        with file_write_lock(trip / ".trip.lock", timeout_s=1):
            proc = subprocess.run(
                [
                    sys.executable, "-X", "utf8", "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]);"
                    "from schema_model import trip_write_lock\n"
                    "try:\n"
                    "    with trip_write_lock(__import__('pathlib').Path(sys.argv[2]), timeout=0.3): print('GOT')\n"
                    "except TimeoutError: print('TIMEOUT')",
                    str(SCRIPTS_DIR), str(trip),
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.stdout.strip(), "TIMEOUT", proc.stderr)
        with trip_write_lock(trip, timeout=1):
            pass

    def test_missing_parent_rejected(self):
        with self.assertRaises(FileNotFoundError):
            with file_write_lock(self.root / "nope" / ".trip.lock"):
                pass

    def test_link_lock_rejected_mocked_and_real(self):
        import io_primitives
        from unittest import mock

        lock = self.root / ".trip.lock"
        with mock.patch.object(io_primitives, "_is_link_or_junction", return_value=True):
            with self.assertRaises(PermissionError):
                with file_write_lock(lock):
                    pass
        target = self.root / "real.lock"
        target.write_text("", encoding="utf-8")
        if not _make_file_link(lock, target):
            self.skipTest("当前系统不允许创建文件符号链接")
        self.links.append(lock)
        with self.assertRaises(PermissionError):
            with file_write_lock(lock):
                pass


class AtomicWriteTests(_CacheDirCase):
    def test_roundtrip_and_no_temp_left(self):
        p = self.root / "sub" / "state.json"
        atomic_write_json(p, {"名": "东京", "n": 1})
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"名": "东京", "n": 1})
        raw = p.read_bytes()
        self.assertIn("东京".encode("utf-8"), raw)
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r\n", raw)
        atomic_write_text(p, "a\r\nb\n")
        self.assertEqual(p.read_bytes(), b"a\nb\n")
        atomic_write_text(p, "a\r\nb", newline=None)
        self.assertEqual(p.read_bytes(), b"a\r\nb")
        atomic_write_bytes(p, b"\x00\x01")
        self.assertEqual(p.read_bytes(), b"\x00\x01")
        self.assertEqual([x.name for x in p.parent.iterdir()], ["state.json"])

    def test_unserialisable_never_truncates(self):
        p = self.root / "state.json"
        atomic_write_json(p, {"ok": True})
        before = p.read_bytes()
        with self.assertRaises(TypeError):
            atomic_write_json(p, {"bad": object()})
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_replace_failure_cleans_temp_and_keeps_original(self):
        import io_primitives

        p = self.root / "state.json"
        p.write_text('{"v": 1}', encoding="utf-8")
        orig = io_primitives._replace_with_retry

        def boom(src, dst):
            raise PermissionError("locked")

        io_primitives._replace_with_retry = boom
        try:
            with self.assertRaises(PermissionError):
                atomic_write_json(p, {"v": 2})
        finally:
            io_primitives._replace_with_retry = orig
        self.assertEqual(p.read_text(encoding="utf-8"), '{"v": 1}')
        self.assertEqual([x.name for x in self.root.iterdir()], ["state.json"])

    def test_windows_replace_retry(self):
        import io_primitives

        calls = {"n": 0}
        real_replace = os.replace

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("busy")
            return real_replace(src, dst)

        p = self.root / "state.json"
        io_primitives.os.replace = flaky  # type: ignore[attr-defined]
        try:
            if os.name == "nt":
                atomic_write_json(p, {"v": 3})
                self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"v": 3})
                self.assertEqual(calls["n"], 3)
            else:
                with self.assertRaises(PermissionError):
                    atomic_write_json(p, {"v": 3})
        finally:
            io_primitives.os.replace = real_replace  # type: ignore[attr-defined]

    def test_refuses_dir_and_mocked_link_targets(self):
        import io_primitives
        from unittest import mock

        d = self.root / "adir"
        d.mkdir()
        with self.assertRaises(IsADirectoryError):
            atomic_write_text(d, "x")
        p = self.root / "f.json"
        with mock.patch.object(io_primitives, "_is_link_or_junction", return_value=True):
            with self.assertRaises(PermissionError):
                atomic_write_text(p, "{}")

    def test_refuses_real_file_link_target(self):
        target = self.root / "real.json"
        target.write_text("{}", encoding="utf-8")
        link = self.root / "link.json"
        if not _make_file_link(link, target):
            self.skipTest("当前系统不允许创建文件符号链接")
        self.links.append(link)
        with self.assertRaises(PermissionError):
            atomic_write_text(link, "{}")
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_refuses_ancestor_junction_and_dotdot_before_writing(self):
        outside = Path(tempfile.mkdtemp(prefix="v5-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        hijacked = self.root / ".review"
        self.dir_link(hijacked, outside)
        with self.assertRaises(PermissionError):
            atomic_write_json(hijacked / "receipt.json", {"ok": True})
        self.assertEqual(list(outside.iterdir()), [], "绝不得向联接指向的外部目录落盘")
        with self.assertRaises(PermissionError):
            atomic_write_bytes(self.root / "sub" / ".." / "escape.bin", b"x")
        with self.assertRaises(PermissionError):
            with file_write_lock(hijacked / ".trip.lock"):
                pass


class StrictReadTests(_CacheDirCase):
    def test_missing_returns_default_only(self):
        p = self.root / "missing.json"
        self.assertEqual(read_json_strict_or_missing(p, dict), {})
        self.assertEqual(read_json_strict_or_missing(p, list, expect_type=list), [])
        self.assertIsNone(read_json_strict_or_missing(p, None))
        self.assertFalse(p.exists())

    def test_corrupt_variants_raise_and_keep_file(self):
        cases = {
            "bad.json": b'{"events": [1, 2',
            "empty.json": b"",
            "spaces.json": b"   \n",
            "list.json": b"[1, 2]",
            "gbk.json": "{\"a\": \"东京\"}".encode("gbk"),
        }
        reasons = {}
        for name, data in cases.items():
            p = self.root / name
            p.write_bytes(data)
            with self.assertRaises(CorruptStateError) as cm:
                read_json_strict_or_missing(p, dict)
            reasons[name] = cm.exception.reason
            self.assertEqual(p.read_bytes(), data, f"{name} 必须原样保留")
            self.assertNotIn(str(self.root), str(cm.exception), "错误信息不得回显绝对路径")
            self.assertNotIsInstance(cm.exception, (ValueError, OSError))
        self.assertEqual(reasons["bad.json"], "bad_json")
        self.assertEqual(reasons["empty.json"], "empty")
        self.assertEqual(reasons["list.json"], "wrong_root_type")
        self.assertEqual(reasons["gbk.json"], "bad_encoding")

    def test_directory_in_place_of_file(self):
        d = self.root / "state.json"
        d.mkdir()
        with self.assertRaises(CorruptStateError):
            read_json_strict_or_missing(d, dict)

    def test_bom_and_expect_type(self):
        p = self.root / "bom.json"
        p.write_bytes(b"\xef\xbb\xbf" + b'{"a": 1}')
        self.assertEqual(read_json_strict_or_missing(p, dict), {"a": 1})
        p.write_text("[1]", encoding="utf-8")
        self.assertEqual(read_json_strict_or_missing(p, list, expect_type=(list, dict)), [1])
        self.assertEqual(read_json_strict_or_missing(p, list, expect_type=None), [1])


# ---------------------------------------------------------------------------
# flight_utils
# ---------------------------------------------------------------------------

FLIGHTS = [
    {"flight_id": "flt-out", "carrier": "MU", "flight_no": "523", "dep_iata": "PVG", "arr_iata": "NRT",
     "dep_local": "2027-04-10 08:30", "arr_local": "2027-04-10 12:20",
     "official_manage_url": "https://www.ceair.com/manage?pnr=ABC123&lastName=ZHANG&lang=zh"},
    {"carrier": "MU", "flight_no": "MU524", "dep_iata": "NRT", "arr_iata": "PVG",
     "dep_local": "2027-04-14 13:50", "arr_local": "2027-04-14 16:20"},
    {"carrier": "MU", "flight_no": "524", "dep_iata": "NRT", "arr_iata": "PVG",
     "dep_local": "2027-04-17 13:50", "arr_local": "2027-04-17 16:20"},
]


class FlightResolveTests(unittest.TestCase):
    def test_flight_id_primary_and_not_reinterpreted(self):
        self.assertIs(resolve_flight(FLIGHTS, flight_id="flt-out"), FLIGHTS[0])
        with self.assertRaises(FlightNotFoundError):
            resolve_flight(FLIGHTS, flight_id="MU523")

    def test_same_number_disambiguated_by_local_date(self):
        with self.assertRaises(AmbiguousFlightError) as cm:
            resolve_flight(FLIGHTS, flight_no="mu 524")
        self.assertEqual(set(cm.exception.candidates), {"MU524@2027-04-14", "MU524@2027-04-17"})
        self.assertIs(resolve_flight(FLIGHTS, flight_no="MU524", local_date="2027-04-17"), FLIGHTS[2])
        self.assertIs(resolve_flight(FLIGHTS, flight_no="524", local_date="2027-04-14", origin="nrt"), FLIGHTS[1])
        with self.assertRaises(FlightNotFoundError):
            resolve_flight(FLIGHTS, flight_no="MU524", local_date="2027-04-15")
        with self.assertRaises(FlightNotFoundError):
            resolve_flight(FLIGHTS, flight_no="MU524", local_date="2027-04-14", origin="HND")

    def test_ref_and_keys(self):
        self.assertIs(resolve_flight_ref(FLIGHTS, "flt-out"), FLIGHTS[0])
        self.assertIs(resolve_flight_ref(FLIGHTS, "MU523"), FLIGHTS[0])
        self.assertIs(resolve_flight_ref(FLIGHTS, "MU524@2027-04-17"), FLIGHTS[2])
        self.assertEqual(flight_key(FLIGHTS[0]), "flt-out")
        self.assertEqual(flight_key(FLIGHTS[1]), "MU524@2027-04-14")
        self.assertEqual(flight_key({"carrier": "JL", "flight_no": "5", "dep_local": "TBD"}), "JL5@TBD")
        self.assertEqual(normalize_flight_code({"carrier": "9c", "flight_no": "8501"}), "9C8501")

    def test_duplicate_flight_id_is_ambiguous(self):
        dup = [{"flight_id": "x", "flight_no": "1"}, {"flight_id": "x", "flight_no": "2"}]
        with self.assertRaises(AmbiguousFlightError):
            resolve_flight(dup, flight_id="x")


class PublicLinksTests(unittest.TestCase):
    def test_no_manage_url_leak(self):
        links = public_status_links(FLIGHTS[0])
        self.assertEqual(links["airline_official"], "https://www.ceair.com/")
        for url in links.values():
            self.assertNotIn("pnr", url.lower())
            self.assertNotIn("ABC123", url)
            self.assertNotIn("ZHANG", url)
            self.assertNotIn("lang=zh", url)
            self.assertNotIn("manage", url)
        self.assertNotIn("?", links["airline_official"])
        self.assertIn("MU523", links["flightaware"])
        self.assertIn("date=2027-04-10", links["umetrip"])
        self.assertTrue(set(links) >= {"umetrip", "variflight", "flightaware", "google_search"})

    def test_unknown_carrier_and_garbage(self):
        links = public_status_links({"carrier": "ZZ", "flight_no": "12", "official_manage_url": "https://evil/?t=1"})
        self.assertNotIn("airline_official", links)
        self.assertIn("ZZ12", links["flightaware"])
        bad = public_status_links({"flight_no": "<script>?pnr=1", "official_manage_url": "https://x/?pnr=1"})
        self.assertEqual(bad, {"umetrip": "https://www.umetrip.com/", "variflight": "https://www.variflight.com/"})
        self.assertEqual(public_status_links(None), {})  # type: ignore[arg-type]


class EtaTests(unittest.TestCase):
    TZ = "Asia/Tokyo"

    def test_cross_midnight_plus_one_day(self):
        eta = parse_eta("00:20+1d", scheduled_local_iso="2027-04-10 23:40", tz=self.TZ)
        self.assertEqual(eta.isoformat(), "2027-04-11T00:20:00+09:00")
        self.assertEqual(eta_delta_minutes(eta, scheduled_local_iso="2027-04-10 23:40", tz=self.TZ), 40)
        for alt in ("00:20+1", "00:20(+1)", "00:20+1日", "次日 00:20", "2027-04-11 00:20", "2027-04-11T00:20+09:00"):
            self.assertEqual(parse_eta(alt, scheduled_local_iso="2027-04-10 23:40", tz=self.TZ), eta, alt)

    def test_bare_cross_midnight_rejected(self):
        with self.assertRaises(AmbiguousTimeError) as cm:
            parse_eta("00:20", scheduled_local_iso="2027-04-10 23:40", tz=self.TZ)
        msg = str(cm.exception)
        self.assertIn("00:20+1d", msg)
        self.assertIn("2027-04-11 00:20", msg)
        with self.assertRaises(AmbiguousTimeError):
            parse_eta("23:50", scheduled_local_iso="2027-04-11 00:10", tz=self.TZ)
        early = parse_eta("23:50-1d", scheduled_local_iso="2027-04-11 00:10", tz=self.TZ)
        self.assertEqual(eta_delta_minutes(early, scheduled_local_iso="2027-04-11 00:10", tz=self.TZ), -20)

    def test_bare_same_day_ok_and_12h_cap(self):
        eta = parse_eta("14:05", scheduled_local_iso="2027-04-10 12:20", tz=self.TZ)
        self.assertEqual(eta_delta_minutes(eta, scheduled_local_iso="2027-04-10 12:20", tz=self.TZ), 105)
        early = parse_eta("11:50", scheduled_local_iso="2027-04-10 12:20", tz=self.TZ)
        self.assertEqual(eta_delta_minutes(early, scheduled_local_iso="2027-04-10 12:20", tz=self.TZ), -30)
        with self.assertRaises(AmbiguousTimeError):
            parse_eta("23:59", scheduled_local_iso="2027-04-10 08:00", tz=self.TZ)
        ok = parse_eta("19:59", scheduled_local_iso="2027-04-10 08:00", tz=self.TZ)
        self.assertEqual(ok.hour, 19)

    def test_malformed_and_dst(self):
        for bad in ("", "25:00", "abc", "00:20+5d", "12:61"):
            with self.assertRaises(ValueError):
                parse_eta(bad, scheduled_local_iso="2027-04-10 23:40", tz=self.TZ)
        # Europe/Berlin spring-forward 2026-03-29 02:00 -> 03:00 (02:30 does not exist)
        with self.assertRaises(AmbiguousTimeError):
            parse_eta("02:30", scheduled_local_iso="2026-03-29 01:50", tz="Europe/Berlin")
        # autumn fold 2026-10-25 02:30 occurs twice
        with self.assertRaises(AmbiguousTimeError):
            parse_eta("02:30", scheduled_local_iso="2026-10-25 01:50", tz="Europe/Berlin")
        explicit = parse_eta("2026-10-25 02:30+01:00", scheduled_local_iso="2026-10-25 01:50", tz="Europe/Berlin")
        self.assertEqual(explicit.utcoffset(), timedelta(hours=1))
        # DST-safe delta: 01:50 CEST(+2) -> 03:10 CET(+1) is 2h20m real time
        late = parse_eta("03:10", scheduled_local_iso="2026-10-25 01:50", tz="Europe/Berlin")
        self.assertEqual(eta_delta_minutes(late, scheduled_local_iso="2026-10-25 01:50", tz="Europe/Berlin"), 140)
        self.assertTrue(issubclass(AmbiguousTimeError, ValueError))

    def test_merge_status_fields(self):
        prev = {"delay_min": 45, "estimated_arr": "2027-04-11T00:20+09:00", "terminal": "T1"}
        only_gate = merge_status_fields(prev, {"gate": "B12", "delay_min": None, "terminal": None})
        self.assertEqual(only_gate, {**prev, "gate": "B12"})
        back_on_time = merge_status_fields(prev, {"delay_min": 0})
        self.assertEqual(back_on_time["delay_min"], 0)
        cleared = merge_status_fields(prev, {"delay_min": 0}, clear=("estimated_arr",))
        self.assertNotIn("estimated_arr", cleared)
        self.assertEqual(prev["delay_min"], 45, "输入不被修改")


# ---------------------------------------------------------------------------
# trip_identity
# ---------------------------------------------------------------------------

class TripIdentityTests(unittest.TestCase):
    def test_legacy_rule_matches_old_ledger_meta(self):
        import ledger

        trip = {"title": "东京 5 天", "destination": "东京"}
        ident = resolve_trip_identity(trip, Path("trips/whatever"))
        self.assertEqual(ident.source, "derived_legacy")
        self.assertEqual(ident.trip_id, derive_legacy_ledger_id(trip))
        self.assertEqual(ident.trip_id, ledger.ledger_client_meta(trip)["trip_id"])
        self.assertTrue(ident.trip_id.startswith("t-") and len(ident.trip_id) == 12)
        # directory name never participates
        self.assertEqual(resolve_trip_identity(trip, Path("trips/other")).trip_id, ident.trip_id)

    def test_explicit_trip_id_and_recorded_aliases_only(self):
        trip = {"trip_id": "trp_abc12345", "title": "东京 5 天", "destination": "东京",
                "legacy_trip_ids": ["t-1111111111", "trp_abc12345", " "], "legacy_trip_id": "t-2222222222"}
        ident = resolve_trip_identity(trip)
        self.assertEqual(ident, TripIdentity("trp_abc12345", ("t-1111111111", "t-2222222222"), "trip_id"))
        self.assertEqual(assert_same_trip(ident, "t-2222222222", context="账本草稿"), "trp_abc12345")
        self.assertEqual(assert_same_trip(ident, " trp_abc12345 ", context="回家包"), "trp_abc12345")
        # derived legacy hash is NOT an implicit alias once a trip_id exists
        with self.assertRaises(TripIdentityError):
            assert_same_trip(ident, derive_legacy_ledger_id(trip), context="账本草稿")
        with self.assertRaises(TripIdentityError):
            assert_same_trip(ident, "TRP_ABC12345", context="回家包")
        with self.assertRaises(TripIdentityError):
            assert_same_trip(ident, "trp_other", context="回家包内层账本")

    def test_missing_claim_and_bad_types(self):
        ident = resolve_trip_identity({"trip_id": "trp_1"})
        with self.assertRaises(TripIdentityError):
            assert_same_trip(ident, "", context="回家包")
        self.assertEqual(assert_same_trip(ident, None, context="旧草稿", allow_missing=True), "trp_1")
        with self.assertRaises(TripIdentityError):
            assert_same_trip(ident, 123, context="回家包")
        with self.assertRaises(TripIdentityError):
            resolve_trip_identity({"trip_id": "trp_1", "legacy_trip_ids": "t-1"})
        with self.assertRaises(TripIdentityError):
            resolve_trip_identity({"trip_id": "bad id with spaces"})
        with self.assertRaises(TripIdentityError):
            resolve_trip_identity({"trip_id": "trp_1", "legacy_trip_ids": [{"x": 1}]})


# ---------------------------------------------------------------------------
# boundary hardening
# ---------------------------------------------------------------------------

class BoundaryV5Tests(_CacheDirCase):
    def _trip(self, name: str = "trip-a") -> Path:
        d = self.root / name
        (d / "private" / ".ops").mkdir(parents=True)
        (d / "trip.json").write_text("{}", encoding="utf-8")
        return d

    def test_exact_file_target_happy_and_mismatch(self):
        trip = self._trip()
        out = assert_exact_file_target(trip / "intake_draft.json", trip, "intake_draft.json", allow_cache=True)
        self.assertEqual(out, boundary.real_path(trip) / "intake_draft.json")
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "trip.json", trip, "intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "x" / ".." / "intake_draft.json", trip, "intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "intake_draft.json", trip, "intake_draft.json")  # default allow_cache=False
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "intake_draft.json", trip, "../intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "private", trip, "private", allow_cache=True)  # directory
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(trip / "missing.json", trip, "missing.json", allow_cache=True, must_exist=True)

    def test_exact_file_target_rejects_ancestor_junction(self):
        trip = self._trip()
        other = self._trip("trip-b")
        link = self.root / "alias"
        self.dir_link(link, other)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(link / "intake_draft.json", other, "intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(link / "intake_draft.json", link, "intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(other / "intake_draft.json", link, "intake_draft.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            boundary.assert_trip_file(link / "trip.json", allow_cache=True)
        with self.assertRaises(BoundaryError):
            boundary.assert_trip_dir_output(link / "out.html", other, allow_cache=True)
        self.assertTrue(trip.exists())

    def test_exact_file_target_rejects_file_link(self):
        trip = self._trip()
        victim = trip / "trip.json"
        link = trip / "intake_draft.json"
        if not _make_file_link(link, victim):
            self.skipTest("当前系统不允许创建文件符号链接")
        self.links.append(link)
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(link, trip, "intake_draft.json", allow_cache=True)

    def test_private_dir_safe_and_ops(self):
        trip = self._trip()
        priv = assert_private_dir_safe(trip, allow_cache=True)
        self.assertEqual(priv, boundary.real_path(trip / "private"))
        self.assertEqual(assert_ops_dir(trip, allow_cache=True), priv / ".ops")
        with self.assertRaises(BoundaryError):
            assert_private_dir_safe(trip)  # cache without allow_cache
        fresh = self.root / "trip-new"
        fresh.mkdir()
        p = assert_private_dir_safe(fresh, allow_cache=True)
        self.assertFalse(p.exists())
        ops = assert_ops_dir(fresh, allow_cache=True, create=True)
        self.assertTrue(ops.is_dir())

    def test_private_dir_rejects_linked_ops_and_trip(self):
        trip = self._trip()
        outside = self.root / "outside"
        outside.mkdir()
        shutil.rmtree(trip / "private" / ".ops")
        self.dir_link(trip / "private" / ".ops", outside)
        with self.assertRaises(BoundaryError):
            assert_private_dir_safe(trip, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_ops_dir(trip, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_private_output(trip / "private" / ".ops" / "op.json", trip, allow_cache=True)
        other = self._trip("trip-b")
        (other / "private" / "secret.eml").write_text("x", encoding="utf-8")
        alias = self.root / "trip-alias"
        self.dir_link(alias, other)
        with self.assertRaises(BoundaryError):
            assert_private_dir_safe(alias, allow_cache=True)
        with self.assertRaises(BoundaryError):
            boundary.assert_private_input(alias / "private" / "secret.eml", alias, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_private_output(alias / "private" / "out.json", alias, allow_cache=True)

    def test_library_write_lock_delegates_and_is_reentrant(self):
        lib = self.root / "lib-reentrant"
        with boundary.library_write_lock(lib, timeout=1.0, allow_cache=True) as lp:
            self.assertTrue(is_lock_held(lp))
            with boundary.library_write_lock(lib, timeout=0.2, allow_cache=True) as lp2:
                self.assertEqual(lp, lp2)
                self.assertTrue(is_lock_held(lp))
            with boundary.library_write_lock(lib, timeout=0.2, allow_cache=True, _already_locked=True):
                self.assertTrue(is_lock_held(lp))
        self.assertFalse(is_lock_held(lp))
        self.assertTrue(lp.exists())

    def test_lock_paths(self):
        trip = self._trip()
        lp = trip_lock_path(trip, ".quotes.lock", allow_cache=True)
        self.assertEqual(lp.name, ".quotes.lock")
        self.assertEqual(assert_lock_file(trip / ".trip.lock", allow_cache=True).name, ".trip.lock")
        with self.assertRaises(BoundaryError):
            trip_lock_path(trip, "evil.lock", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_lock_file(trip / "private" / ".trip.lock", allow_cache=True)
        with self.assertRaises(BoundaryError):
            trip_lock_path(trip, allow_cache=False)
        lib = self.root / "lib"
        lib.mkdir()
        self.assertEqual(assert_lock_file(lib / ".archive.lock", allow_cache=True).name, ".archive.lock")
        with file_write_lock(lp, timeout_s=1):
            pass

    def test_lock_file_link_rejected(self):
        trip = self._trip()
        target = self.root / "elsewhere.lock"
        target.write_text("", encoding="utf-8")
        link = trip / ".trip.lock"
        if not _make_file_link(link, target):
            self.skipTest("当前系统不允许创建文件符号链接")
        self.links.append(link)
        with self.assertRaises(BoundaryError):
            trip_lock_path(trip, allow_cache=True)

    def test_library_root_ancestor_junction_rejected(self):
        real_parent = self.root / "realparent"
        (real_parent / "lib").mkdir(parents=True)
        self.assertEqual(resolve_library_root(real_parent / "lib", allow_cache=True), boundary.real_path(real_parent / "lib"))
        alias = self.root / "aliasparent"
        self.dir_link(alias, real_parent)
        with self.assertRaises(BoundaryError):
            resolve_library_root(alias / "lib", allow_cache=True)

    def test_not_private_source(self):
        trip = self._trip()
        ok = self.root / "raw.txt"
        ok.write_text("x", encoding="utf-8")
        self.assertEqual(assert_not_private_source(ok), boundary.real_path(ok))
        secret = trip / "private" / "notes.txt"
        secret.write_text("PNR", encoding="utf-8")
        with self.assertRaises(BoundaryError):
            assert_not_private_source(secret)
        with self.assertRaises(BoundaryError):
            assert_not_private_source(trip / "private")
        with self.assertRaises(BoundaryError):
            assert_not_private_source(self.root / "missing.txt")
        alias = self.root / "inbox"
        self.dir_link(alias, trip / "private")
        with self.assertRaises(BoundaryError):
            assert_not_private_source(alias / "notes.txt")

    def test_safe_output_subdir_and_cleanup_block_junction_escape(self):
        # Astra P1-12 counterexample: hijacked 定稿/插画路线图 or 定稿/详细执行图 junction
        trip = self._trip()
        out_dir = assert_safe_output_subdir(trip / "定稿", trip, allow_cache=True, create=True)
        xhs_dir = assert_safe_output_subdir(out_dir / "插画路线图", trip, allow_cache=True, create=True)
        stale_png = xhs_dir / "stale.png"
        stale_png.write_bytes(b"png")
        checked = assert_safe_cleanup_target(stale_png, xhs_dir, suffix=".png", allow_cache=True)
        self.assertEqual(checked, boundary.real_path(stale_png))

        # Suffix mismatch, dir-vs-file mismatch, sensitive dir, and cache without allow_cache
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(stale_png, xhs_dir, suffix=".pdf", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(xhs_dir, out_dir, allow_dir=False, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(stale_png, xhs_dir, allow_dir=True, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(stale_png, xhs_dir, suffix=".png", allow_cache=False)
        with self.assertRaises(BoundaryError):
            assert_safe_output_subdir(trip, trip, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_output_subdir(trip / "private", trip, allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_output_subdir(trip / "定稿", trip, allow_cache=False)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(trip / "private" / "x.png", trip / "private", allow_cache=True)

        # Outside directory pointed to by a junction replacing 插画路线图
        outside = Path(tempfile.mkdtemp(prefix="v5-p112-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        victim_png = outside / "victim.png"
        victim_png.write_bytes(b"precious")

        shutil.rmtree(xhs_dir)
        self.dir_link(xhs_dir, outside)
        with self.assertRaises(BoundaryError):
            assert_safe_output_subdir(out_dir / "插画路线图", trip, allow_cache=True, create=True)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(xhs_dir / "victim.png", xhs_dir, suffix=".png", allow_cache=True)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(xhs_dir, out_dir, allow_dir=True, allow_cache=True)
        self.assertTrue(victim_png.exists())

        # Nested junction inside a real 详细执行图 directory blocks rmtree cleanup
        exec_dir = assert_safe_output_subdir(out_dir / "详细执行图", trip, allow_cache=True, create=True)
        (exec_dir / "day1.png").write_bytes(b"ok")
        self.assertEqual(
            assert_safe_cleanup_target(exec_dir, out_dir, allow_dir=True, allow_cache=True),
            boundary.real_path(exec_dir),
        )
        nested_junc = exec_dir / "nested"
        self.dir_link(nested_junc, outside)
        with self.assertRaises(BoundaryError):
            assert_safe_cleanup_target(exec_dir, out_dir, allow_dir=True, allow_cache=True)
        self.assertTrue(victim_png.exists())

    def test_exact_file_target_rejects_dangling_symlink_and_junction(self):
        import stat as stat_mod
        from unittest import mock

        trip = self._trip()
        # Real dangling directory junction (works unprivileged on Windows)
        gone_dir = self.root / "gone-target"
        gone_dir.mkdir()
        dangling_junc = trip / "poster.png"
        self.dir_link(dangling_junc, gone_dir)
        gone_dir.rmdir()
        self.assertFalse(dangling_junc.exists())
        with self.assertRaises(BoundaryError):
            assert_exact_file_target(dangling_junc, trip, "poster.png", allow_cache=True)

        # Mocked dangling file symlink (os.lstat returns S_IFLNK while path.exists() is False)
        fake_link = trip / "dangling_mock.png"
        self.assertFalse(fake_link.exists())
        fake_st = os.stat_result((stat_mod.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        real_lstat = os.lstat

        def _fake_lstat(p, *a, **kw):
            if os.path.normcase(os.path.abspath(str(p))) == os.path.normcase(os.path.abspath(str(fake_link))):
                return fake_st
            return real_lstat(p, *a, **kw)

        with mock.patch("boundary.os.lstat", side_effect=_fake_lstat):
            with self.assertRaises(BoundaryError):
                assert_exact_file_target(fake_link, trip, "dangling_mock.png", allow_cache=True)

        # Real dangling file symlink when permitted by OS
        real_dangling = trip / "dangling_real.png"
        if _make_file_link(real_dangling, self.root / "does_not_exist.png"):
            self.links.append(real_dangling)
            self.assertFalse(real_dangling.exists())
            with self.assertRaises(BoundaryError):
                assert_exact_file_target(real_dangling, trip, "dangling_real.png", allow_cache=True)

    def test_safe_copy_file_happy_and_link_guards(self):
        import stat as stat_mod
        from unittest import mock

        trip = self._trip()
        cache_dir = assert_safe_output_subdir(trip / ".render-cache", trip, allow_cache=True, create=True)
        out_dir = assert_safe_output_subdir(trip / "定稿", trip, allow_cache=True, create=True)
        xhs_dir = assert_safe_output_subdir(out_dir / "插画路线图", trip, allow_cache=True, create=True)

        src = cache_dir / "xhs-map-abc.png"
        payload = b"\x89PNG\r\n\x1a\nFAKE_POSTER_BYTES"
        src.write_bytes(payload)
        dst = xhs_dir / "01_D1_Tokyo_01_纯地图.png"

        copied = safe_copy_file(src, dst, parent_dir=xhs_dir, allow_cache=True)
        self.assertEqual(copied, boundary.real_path(dst))
        self.assertEqual(copied.read_bytes(), payload)
        self.assertEqual([p.name for p in xhs_dir.iterdir()], [dst.name])

        # Copy onto self is a safe no-op
        self.assertEqual(safe_copy_file(dst, dst, parent_dir=xhs_dir, allow_cache=True), copied)
        self.assertEqual(copied.read_bytes(), payload)

        # Production default (allow_cache=False) rejects .travel-cache
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, dst, parent_dir=xhs_dir, allow_cache=False)

        # Destination outside parent_dir, traversal, or sensitive paths rejected
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, out_dir / "escape.png", parent_dir=xhs_dir, allow_cache=True)
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, xhs_dir / ".." / "escape.png", parent_dir=xhs_dir, allow_cache=True)
        secret_src = trip / "private" / "voucher.png"
        secret_src.write_bytes(b"secret")
        with self.assertRaises(BoundaryError):
            safe_copy_file(secret_src, xhs_dir / "leak.png", parent_dir=xhs_dir, allow_cache=True)
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, trip / "private" / "out.png", parent_dir=trip / "private", allow_cache=True)

        # Missing or directory src rejected
        with self.assertRaises(BoundaryError):
            safe_copy_file(cache_dir / "missing.png", dst, parent_dir=xhs_dir, allow_cache=True)
        with self.assertRaises(BoundaryError):
            safe_copy_file(cache_dir, dst, parent_dir=xhs_dir, allow_cache=True)

        # Ancestor junction on src or dst/parent_dir rejected; outside dir stays untouched
        outside = Path(tempfile.mkdtemp(prefix="v5-p0g2-outside-"))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "outside.png").write_bytes(b"outside")
        src_alias = trip / "cache_alias"
        self.dir_link(src_alias, cache_dir)
        with self.assertRaises(BoundaryError):
            safe_copy_file(src_alias / src.name, dst, parent_dir=xhs_dir, allow_cache=True)

        dst_alias = out_dir / "hijacked_xhs"
        self.dir_link(dst_alias, outside)
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, dst_alias / "01.png", parent_dir=dst_alias, allow_cache=True)
        self.assertFalse((outside / "01.png").exists())

        # Dangling junction sitting at dst file path rejected
        gone = self.root / "gone-dst"
        gone.mkdir()
        dangling_dst = xhs_dir / "dangling_target.png"
        self.dir_link(dangling_dst, gone)
        gone.rmdir()
        with self.assertRaises(BoundaryError):
            safe_copy_file(src, dangling_dst, parent_dir=xhs_dir, allow_cache=True)

        # Mocked symlink at dst or src rejected
        mock_link_dst = xhs_dir / "symlink_target.png"
        fake_st = os.stat_result((stat_mod.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        real_lstat = os.lstat

        def _lstat_dst(p, *a, **kw):
            if os.path.normcase(os.path.abspath(str(p))) == os.path.normcase(os.path.abspath(str(mock_link_dst))):
                return fake_st
            return real_lstat(p, *a, **kw)

        with mock.patch("boundary.os.lstat", side_effect=_lstat_dst):
            with self.assertRaises(BoundaryError):
                safe_copy_file(src, mock_link_dst, parent_dir=xhs_dir, allow_cache=True)

        def _lstat_src(p, *a, **kw):
            if os.path.normcase(os.path.abspath(str(p))) == os.path.normcase(os.path.abspath(str(src))):
                return fake_st
            return real_lstat(p, *a, **kw)

        with mock.patch("boundary.os.lstat", side_effect=_lstat_src):
            with self.assertRaises(BoundaryError):
                safe_copy_file(src, xhs_dir / "fresh.png", parent_dir=xhs_dir, allow_cache=True)

        # Real file symlink target / src when OS permits
        victim = outside / "victim_target.png"
        victim.write_bytes(b"PRE_EXISTING")
        real_link_dst = xhs_dir / "real_symlink.png"
        if _make_file_link(real_link_dst, victim):
            self.links.append(real_link_dst)
            with self.assertRaises(BoundaryError):
                safe_copy_file(src, real_link_dst, parent_dir=xhs_dir, allow_cache=True)
            self.assertEqual(victim.read_bytes(), b"PRE_EXISTING")
            with self.assertRaises(BoundaryError):
                safe_copy_file(real_link_dst, xhs_dir / "copy_from_link.png", parent_dir=xhs_dir, allow_cache=True)


class PublicUrlSanitizerTests(unittest.TestCase):
    def test_reexport_and_default_strips_query_fragment_userinfo(self):
        import flight_utils

        self.assertIs(flight_utils.sanitize_public_url, sanitize_public_url)
        self.assertIs(flight_utils.sanitize_public_text_urls, sanitize_public_text_urls)
        self.assertIs(flight_utils.sanitize_public_text, sanitize_public_text)
        # Astra P0-06 counterexample 1: tax_fx_rules.source with private query
        self.assertEqual(
            sanitize_public_url("https://customs.go.jp/taxfree?token=SECRET_MARKER_1#frag"),
            "https://customs.go.jp/taxfree",
        )
        # Userinfo and default ports stripped; non-default port kept
        self.assertEqual(
            sanitize_public_url("https://user:pass@www.jnto.go.jp:443/info?sid=ABC#top"),
            "https://www.jnto.go.jp/info",
        )
        self.assertEqual(
            sanitize_public_url("https://example.jp:8443/guide?key=SECRET"),
            "https://example.jp:8443/guide",
        )

    def test_nav_query_whitelist_only_on_map_hosts(self):
        # Astra P0-06 counterexample 2: stop.place_url with private query params
        g_dirty = "https://www.google.com/maps/dir/?api=1&destination=35.7,139.8&travelmode=transit&token=SECRET_2&pnr=ABC123#hash"
        self.assertEqual(
            sanitize_public_url(g_dirty, allow_nav_query=True),
            "https://www.google.com/maps/dir/?api=1&destination=35.7%2C139.8&travelmode=transit",
        )
        self.assertEqual(
            sanitize_public_url(g_dirty, allow_nav_query=False),
            "https://www.google.com/maps/dir/",
        )
        amap_dirty = (
            "https://uri.amap.com/navigation?to=116.4,39.9,Spot&mode=bus&src=travel-workflow"
            "&coordinate=gaode&callnative=1&key=LEAK&token=LEAK"
        )
        self.assertEqual(
            sanitize_public_url(amap_dirty, allow_nav_query=True),
            "https://uri.amap.com/navigation?to=116.4%2C39.9%2CSpot&mode=bus&src=travel-workflow&coordinate=gaode&callnative=1",
        )
        apple_dirty = "https://maps.apple.com/?ll=35.7,139.8&q=Sensoji&t=m&pnr=LEAK"
        self.assertEqual(
            sanitize_public_url(apple_dirty, allow_nav_query=True),
            "https://maps.apple.com/?ll=35.7%2C139.8&q=Sensoji&t=m",
        )
        # Non-map host must STILL drop even whitelisted nav param names like q= / name=
        self.assertEqual(
            sanitize_public_url("https://example.jp/spot?q=SECRET&name=ZHANG&token=LEAK", allow_nav_query=True),
            "https://example.jp/spot",
        )

    def test_booking_and_order_paths_reduced_or_dropped(self):
        # Trusted domains reduce to curated homepage with zero path/query
        self.assertEqual(
            sanitize_public_url("https://www.booking.com/myreservations.html?bn=1234567890"),
            "https://www.booking.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.agoda.com/account/bookings/987654321"),
            "https://www.agoda.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.trip.com/orders/20270410998877"),
            "https://www.trip.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.ceair.com/manage/PNR8899?last=ZHANG"),
            "https://www.ceair.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://secure.booking.com/confirmation/ABC123XYZ"),
            "https://www.booking.com/",
        )
        # Untrusted domains with booking/order/reservation codes are dropped
        for bad in (
            "https://hotel.example.jp/orders/987654321",
            "https://hotel.example.jp/booking/ORD-998877",
            "https://hotel.example.jp/reservation/CONF98765",
            "https://hotel.example.jp/ticket/12345678",
            "https://hotel.example.jp/pnr=ABC123",
            "https://hotel.example.jp/orders%2F987654321",
            "https://hotel.example.jp/book/550e8400-e29b-41d4-a716-446655440000",
        ):
            self.assertEqual(sanitize_public_url(bad), "", bad)
        # Normal public pages stay intact (query still stripped)
        self.assertEqual(
            sanitize_public_url("https://www.booking.com/hotel/jp/hostel-tokyo.html?aid=123"),
            "https://www.booking.com/hotel/jp/hostel-tokyo.html",
        )
        self.assertEqual(
            sanitize_public_url("https://www.shibuya-scramble-square.com/sky/ticket/?utm=1"),
            "https://www.shibuya-scramble-square.com/sky/ticket/",
        )
        self.assertEqual(
            sanitize_public_url("https://example.jp/book/sensoji?token=SECRET"),
            "https://example.jp/book/sensoji",
        )

    def test_order_view_pdf_and_private_paths_hardened(self):
        # Astra R3 P0-E counterexample: /order/view/ABCDEF.pdf and all private booking path prefixes
        for bad in (
            "https://hotel.example.jp/order/view/ABCDEF.pdf",
            "https://hotel.example.jp/ORDER/View/AbCdEf.PDF",
            "https://hotel.example.jp/%6frder/view/ABCDEF.pdf",
            "https://hotel.example.jp/%256frder%252Fview%252FABCDEF.pdf",
            "https://hotel.example.jp/en/order/view/ABCDEF.pdf",
            "https://hotel.example.jp/order/download/receipt",
            "https://hotel.example.jp/orders/my-stay",
            "https://hotel.example.jp/voucher/download/stay.pdf",
            "https://hotel.example.jp/VOUCHER/tokyo-hotel",
            "https://hotel.example.jp/itinerary/tokyo-dec",
            "https://hotel.example.jp/itinerary/view/ABCDEF.pdf",
            "https://hotel.example.jp/reservation/confirm",
            "https://hotel.example.jp/reservation/view/stay.pdf",
            "https://hotel.example.jp/manage/stay",
            "https://hotel.example.jp/booking/details",
            "https://hotel.example.jp/pnr/view",
            "https://hotel.example.jp/ticket/view/ABCDEF.pdf",
            "https://hotel.example.jp/book/ABCDEF.pdf",
        ):
            self.assertEqual(sanitize_public_url(bad, allow_nav_query=False), "", bad)
            self.assertEqual(sanitize_public_url(bad, allow_nav_query=True), "", bad)

        # Curated trusted domains reduce to safe homepage with zero order path
        self.assertEqual(
            sanitize_public_url("https://www.trip.com/order/view/ABCDEF.pdf"),
            "https://www.trip.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.booking.com/voucher/download/STAY123.pdf"),
            "https://www.booking.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.agoda.com/itinerary/view/998877.pdf"),
            "https://www.agoda.com/",
        )
        self.assertEqual(
            sanitize_public_url("https://www.ceair.com/pnr/ABC123"),
            "https://www.ceair.com/",
        )

    def test_sanitize_public_text_urls_drops_private_links_and_keeps_safe(self):
        # Standalone rejected private URLs are omitted completely (never echoed as plain text)
        self.assertEqual(
            sanitize_public_text_urls("https://hotel.example.jp/order/view/ABCDEF.pdf"),
            "",
        )
        self.assertEqual(
            sanitize_public_text_urls("  https://evil.example/manage?pnr=ABC123  "),
            "",
        )
        # Private URLs inside prose are completely removed; safe URLs are sanitized in-place
        prose = (
            "官网 https://customs.go.jp/taxfree?token=SECRET_1 与 "
            "https://hotel.example.jp/order/view/ABCDEF.pdf 以及 "
            "https://evil.example/voucher/V9988.pdf 核实"
        )
        cleaned = sanitize_public_text_urls(prose)
        self.assertEqual(cleaned, "官网 https://customs.go.jp/taxfree 与 以及 核实")
        self.assertNotIn("ABCDEF.pdf", cleaned)
        self.assertNotIn("hotel.example.jp", cleaned)
        self.assertNotIn("V9988", cleaned)
        self.assertNotIn("SECRET_1", cleaned)

        # Trusted private URL inside prose reduces to curated homepage
        self.assertEqual(
            sanitize_public_text_urls("航司 https://www.ceair.com/manage/PNR8899?last=ZHANG 官网"),
            "航司 https://www.ceair.com/ 官网",
        )
        # Markdown links & balanced parentheses handled cleanly without leaking private URLs
        md = "[确认单](https://evil.example/order/view/ABCDEF.pdf) / [指南](https://www.jnto.go.jp/info?sid=SECRET)"
        self.assertEqual(
            sanitize_public_text_urls(md),
            "[确认单]() / [指南](https://www.jnto.go.jp/info)",
        )
        self.assertEqual(
            sanitize_public_text_urls("参考 https://en.wikipedia.org/wiki/Tokyo_(disambiguation)?utm=1。"),
            "参考 https://en.wikipedia.org/wiki/Tokyo_(disambiguation)。",
        )
        # Map URL with commas in query is not truncated at comma
        nav_prose = "导航 https://www.google.com/maps/dir/?api=1&destination=35.7,139.8&token=SECRET_NAV"
        self.assertEqual(
            sanitize_public_text_urls(nav_prose, allow_nav_query=True),
            "导航 https://www.google.com/maps/dir/?api=1&destination=35.7%2C139.8",
        )
        self.assertEqual(
            sanitize_public_text_urls(nav_prose, allow_nav_query=False),
            "导航 https://www.google.com/maps/dir/",
        )
        # Multiline markdown keeps line breaks & indentation
        multiline = "- 公开来源 https://example.jp/guide?k=SECRET\n  - 私密 https://evil.example/pnr/XYZ999\n- 结尾"
        self.assertEqual(
            sanitize_public_text_urls(multiline),
            "- 公开来源 https://example.jp/guide\n  - 私密\n- 结尾",
        )
        # Plain text without URLs and empty/None inputs
        self.assertEqual(sanitize_public_text_urls("日本观光局 2026 核实"), "日本观光局 2026 核实")
        self.assertEqual(sanitize_public_text_urls(""), "")
        self.assertEqual(sanitize_public_text_urls(None), "")  # type: ignore[arg-type]

    def test_sanitize_public_text_redacts_labeled_secrets_and_private_urls(self):
        # Astra sign-off P0-E counterexamples: plain-text Chinese order ID + private order URL + PNR/passport
        self.assertEqual(sanitize_public_text("订单编号：998875544112"), "")
        self.assertEqual(
            sanitize_public_text("https://ota.example/order/view/ABCDEF.pdf?token=MARKER7"),
            "",
        )
        self.assertEqual(sanitize_public_text("PNR: AB12CD"), "")
        self.assertEqual(sanitize_public_text("Passport: E12345678"), "")

        mixed = (
            "09:30 窗口取票，订单编号：998875544112，"
            "详情 https://ota.example/order/view/ABCDEF.pdf?token=MARKER7 "
            "（PNR: AB12CD），票价 ¥1,200，紧急电话 110 / 119"
        )
        cleaned = sanitize_public_text(mixed)
        for leak in ("998875544112", "ABCDEF.pdf", "MARKER7", "ota.example", "AB12CD"):
            self.assertNotIn(leak, cleaned)
        for keep in ("09:30", "窗口取票", "¥1,200", "110", "119"):
            self.assertIn(keep, cleaned)

        # Cover all Chinese & English sensitive labels and separators (: / ： / # / space)
        labeled_cases = [
            ("订单编号：998875544112", "998875544112"),
            ("订单号: 20270410998877", "20270410998877"),
            ("预订号 #BK998877", "BK998877"),
            ("预约编号：RES-887766", "RES-887766"),
            ("确认码：AB12CD", "AB12CD"),
            ("确认号 88776655", "88776655"),
            ("票号：781-2345678901", "781-2345678901"),
            ("电子客票：781-2345678901", "781-2345678901"),
            ("护照号：E12345678", "E12345678"),
            ("护照编号: EA1234567", "EA1234567"),
            ("身份证号：11010119900101123X", "11010119900101123X"),
            ("证件号：G12345678", "G12345678"),
            ("Booking ref: AB12CD", "AB12CD"),
            ("Booking reference (PNR): QX7K2P", "QX7K2P"),
            ("Reservation: 998875544112", "998875544112"),
            ("Reservation ref #XY78ZW", "XY78ZW"),
            ("Confirmation: AB12CD", "AB12CD"),
            ("Confirmation code: X9Y8Z7", "X9Y8Z7"),
            ("PNR AB12CD", "AB12CD"),
            ("PNR: ABCDEF", "ABCDEF"),
            ("E-ticket: 781-2345678901", "781-2345678901"),
            ("Ticket no. 781-2345678901", "781-2345678901"),
            ("Passport: E12345678", "E12345678"),
            ("Order ID: ORD-2026-9988", "ORD-2026-9988"),
            ("Order No.: #998875544112", "998875544112"),
            ("客票 781-2345678901 已出票", "781-2345678901"),
        ]
        for raw, secret in labeled_cases:
            out = sanitize_public_text(raw)
            self.assertNotIn(secret, out, f"leaked {secret!r} from {raw!r} -> {out!r}")

        # Normal prices, times, dates, emergency phones, flight numbers, and prose are preserved intact
        safe_samples = [
            "门票 ¥1,200，09:30 入场，日期 2027-04-10，报警 110 / 急救 119",
            "Reservation 09:30 / 2027-04-10, Passport required for tax-free",
            "Confirmation email sent, Reservation recommended, Passport control at T3",
            "E-ticket NH968 2027-04-10 08:30 ¥1,200",
            "日本观光局 2026 核实，领事保护 +86-10-12308，紧急电话 110 / 119",
        ]
        for sample in safe_samples:
            self.assertEqual(sanitize_public_text(sample), sample, repr(sample))

        # allow_nav_query forwarding works together with secret redaction
        nav_and_secret = (
            "导航 https://www.google.com/maps/dir/?api=1&destination=35.7,139.8&token=SECRET_NAV "
            "（PNR: AB12CD）"
        )
        self.assertEqual(
            sanitize_public_text(nav_and_secret, allow_nav_query=True),
            "导航 https://www.google.com/maps/dir/?api=1&destination=35.7%2C139.8",
        )
        self.assertEqual(
            sanitize_public_text(nav_and_secret, allow_nav_query=False),
            "导航 https://www.google.com/maps/dir/",
        )
        self.assertEqual(sanitize_public_text(""), "")
        self.assertEqual(sanitize_public_text(None), "")  # type: ignore[arg-type]

    def test_invalid_schemes_and_local_hosts_rejected(self):
        for bad in (
            "",
            None,
            "trip_stop",
            "javascript:alert(1)",
            "data:text/html,hi",
            "file:///etc/passwd",
            "http://localhost:8080/x",
            "http://127.0.0.1/x",
            "https://example.com/a\nb",
            "https://example.com/a b",
        ):
            self.assertEqual(sanitize_public_url(bad), "", repr(bad))


if __name__ == "__main__":
    unittest.main()
