# Contributing to PocketTrip

Thank you for helping make PocketTrip calmer, safer, and more reliable for independent travelers!

## Local Setup

Prerequisites:
- Python 3.12+ with [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+ and local Chrome / Edge / Chromium (optional for `--html-only`, required for PDF/PNG posters and 4-viewport `verify`)

```bash
uv sync --frozen
npm ci
uv run --frozen pockettrip doctor --smoke
```

## Running Tests & Quality Gates

All pull requests must pass:

```bash
# 1. Lockfile integrity
uv lock --check

# 2. Frontend JavaScript unit tests
node --test .agents/skills/travel-planner/tests/test_handbook_js.cjs

# 3. Python unit, schema (Draft 2020-12), security & integration tests
uv run --frozen python -X utf8 -m unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py" -v

# 4. End-to-end demo build & 4-viewport offline verification
uv run --frozen pockettrip validate trips/demo-tokyo-yokohama-4d-en/trip.json
uv run --frozen pockettrip draft trips/demo-tokyo-yokohama-4d-en/trip.json --no-basemaps
uv run --frozen pockettrip final trips/demo-tokyo-yokohama-4d-en/trip.json --confirmed --decision "PR check"
uv run --frozen pockettrip verify trips/demo-tokyo-yokohama-4d-en/trip.json
```

## Privacy & Security Rules for Contributors

1. **Synthetic data only**: Never commit real personal trips, booking confirmations, PNRs, passport numbers, emails, phone numbers, or GPS/EXIF-bearing personal photos.
2. **Respect write boundaries**: Read-only commands must never write files; state-mutating commands must default to `--dry-run` and require `--apply`; all file writes must go through `boundary.py` and `io_primitives.py`.
3. **Zero external runtime CDN dependencies**: Finalized handbooks must stay 100% interactive in airplane mode with bundled fonts, Leaflet 1.9.4, and strict SHA-256 CSP.
4. **Update both languages when changing UI chrome**: Add English translations in `.agents/skills/travel-planner/assets/locales/en.json` and runtime JS messages in `assets/handbook_js/i18n.js`, and verify zero CJK UI leaks in `test_v51_hardening.py`.

## Code Style & Architecture

- Keep `travel_cli.py` startup fast (lazy-import heavy subcommands inside `cmd_*`; enforced by automated lazy-import regression tests).
- Shared stop-optionality and status rules live exclusively in `.agents/skills/travel-planner/scripts/stop_policy.py` — do not duplicate heuristics across modules.
- Frontend JS modules live under `.agents/skills/travel-planner/assets/handbook_js/` using UMD-compatible pure helpers so every module is directly unit-testable in Node.js without a bundler.
