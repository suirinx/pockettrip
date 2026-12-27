"""Three-tier Python test runner: unit (read-only fast, ~0.3s), integration (default fast), full (all).

Usage:
    python tests/run_fast_tests.py                  # default: integration tier (skips 3 heavy E2E modules)
    python tests/run_fast_tests.py --tier unit      # fast pure-Python unit classes (read-only bundled assets, zero disk writes, zero subprocesses)
    python tests/run_fast_tests.py --tier full      # complete CI / release unittest discovery
"""
from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
SLOW_MODULES = frozenset({
    "test_workflow",
    "test_v51_hardening",
    "test_handbook_v5",
})
UNIT_TARGETS: tuple[str, ...] = (
    "test_io_primitives.FlightResolveTests",
    "test_io_primitives.PublicLinksTests",
    "test_io_primitives.EtaTests",
    "test_io_primitives.TripIdentityTests",
    "test_io_primitives.PublicUrlSanitizerTests",
    "test_url_boundaries.UrlBoundaryGoldenTests",
    "test_ledger.TestLedgerMoney",
    "test_ledger.TestTaxFxRules",
    "test_ledger.TestHandbookDrawer",
    "test_v101_compat_and_bugs.ValidatorCompatibilityTests",
    "test_v101_compat_and_bugs.NavigationAndRankingTests",
    "test_v101_compat_and_bugs.ExecutionCardLanguageTests",
    "test_v110_stage2.Stage2HandbookWave2MarkupAndP2Tests",
    "test_v45_road.RouteAdviceTests",
    "test_v5_core.AnchorAndRouteAdviceV5Tests",
    "test_v5_core.RouteLegsAndTimeCalcV5Tests",
    "test_v5_core.TransitCalcV5Tests",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PocketTrip 3-tier Python test runner")
    parser.add_argument(
        "--tier",
        choices=("unit", "integration", "full"),
        default="integration",
        help="unit=fast read-only unit classes (no writes/subprocesses) | integration=default fast suite | full=all test_*.py",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose unittest output")
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        print(f"[WARN] run_fast_tests.py ignoring unrecognized options: {' '.join(unknown)}", file=sys.stderr)

    for p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    if args.tier == "unit":
        for target in UNIT_TARGETS:
            loaded = loader.loadTestsFromName(target)
            if loaded.countTestCases() <= 0:
                raise RuntimeError(f"Unit test target resolved 0 tests: {target}")
            suite.addTests(loaded)
    else:
        for path in sorted(TESTS_DIR.glob("test_*.py")):
            if args.tier == "integration" and path.stem in SLOW_MODULES:
                continue
            suite.addTests(loader.loadTestsFromName(path.stem))
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
