"""Fast pure-unit Python test runner (skips slow subprocess/Chromium integration files).

Runs 12 fast unit test modules (~260+ tests) in a few seconds for rapid TDD feedback.
For full CI / release verification, run `unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py"`.
"""
from __future__ import annotations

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


def main() -> int:
    for p in (str(SCRIPTS_DIR), str(TESTS_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        if path.stem in SLOW_MODULES:
            continue
        suite.addTests(loader.loadTestsFromName(path.stem))
    verbosity = 2 if "-v" in sys.argv else 1
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
