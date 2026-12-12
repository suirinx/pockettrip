<div align="center">

# 🎒 PocketTrip

**Offline-First AI Travel Planner & Single-HTML Pocket Itinerary Handbook**

*Zero server, zero Docker, zero cloud lock-in. Plan with an AI agent, pack your entire trip into one portable offline HTML file, and travel anywhere—even in airplane mode.*

<sub>🇨🇳 零服务器、纯离线单文件 HTML 随身旅行手册 & AI 智能体自由行/独行侠/背包客规划工作流（支持离线地图、机酒真实总价对比、廉航称重条、KML 离线点位）</sub>

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v5.0.1-137554.svg)](https://github.com/suirinx/pockettrip)
[![License: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![Offline First](https://img.shields.io/badge/Offline-100%25%20Single%20HTML-137554.svg)](#why-pockettrip)

[English](README.md) · [简体中文](README.zh-CN.md) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白使用指南 (ZH)](旅行工作流小白指南.md) · [Design System](DESIGN.md) · [Security & Privacy](SECURITY.md)

</div>

---

## Preview (100% Synthetic 4-Day Tokyo–Yokohama Demo)

<p align="center">
  <img src="docs/screenshots/desktop-overview.png" alt="PocketTrip Desktop Overview" width="64%" />
  <img src="docs/screenshots/mobile-day1.png" alt="PocketTrip Mobile Day 1" width="28%" />
</p>

> Generated from [`trips/demo-tokyo-yokohama-4d/trip.json`](trips/demo-tokyo-yokohama-4d/trip.json) — 100% offline, self-hosted Figtree & JetBrains Mono fonts, embedded Leaflet 1.9.4 + deduplicated WebP maps, Light & Dark modes, verified across 4 viewports (`360 / 390 / 412 / 1440px`).

---

## Why PocketTrip?

Most travel planners require a self-hosted Docker stack, cloud database, login wall, or constant cellular data. **PocketTrip** takes the opposite path for **solo travelers & carry-on backpackers**:

- **Zero Server, Zero API Keys**: One `trip.json` single source of truth compiles into a single self-contained offline HTML (`行程总规划.html`) you AirDrop or copy onto your phone. Open it directly in Safari / Chrome even in airplane mode.
- **Built for Street-Level Speed**:
  - Every primary navigation CTA routes from **your current GPS location → destination** (`from_me_url` — Google Maps / Amap / Apple Maps, never "previous stop → next stop").
  - Checking off a stop immediately collapses it into a single row; 2+ consecutive completed stops auto-group into a summary drawer so the next action stays on Screen 1.
  - Chronological **single-select meal cards** (2–4 curated restaurants per meal): tap once to lock your choice and hide the rest, or swap anytime.
- **5 Solo-Backpacker Field Tools** (*strictly opt-in — hidden unless data is present*):
  1. **Queue Wait Countdown**: Live remaining queue budget in the Next-Up bar back-calculated from the next hard booking or last train (`"未知"` whenever leg basis is missing).
  2. **Last-300m Mega-Station Exit Card**: Folded inside transit modals — large local-script exit sign, first ground landmark, and wrong-exit recovery.
  3. **Transit Pass Break-Even Line**: Compares full-plan fares vs optional-stops-skipped core fares against 24h/48h pass price.
  4. **LCC Carry-On Weight Margin Bar**: Inside the `#shopping` tab — real product packaging photos + fullscreen *"Show Clerk"* lightbox + live 7 kg / 10 kg cabin weight deduction.
  5. **Hostel True Overnight Cost & Sleep Hours**: Separate flight vs lodging comparison (`quotes.json`) accounting for late-night/early-morning transit fees, check-in cutoffs, and actual sleepable hours (carry-on only by default, never bundled).
- **3 Zero-Dependency Road Micro-Tools**:
  - **One-Tap "Skip Stop" (`跳过此站`)** on optional stops — advances Next-Up, shows pre-planned `bypass_legs`, and records `state: "skipped"`.
  - **One-Tap Stay & Airport Rescue Card (`回酒店 / 去机场`)** — topbar button opening high-contrast local-language taxi cards + departure terminal & cutoff.
  - **Offline KML 2.2 Pin Pack (`.kml`)** — unified WGS-84 folders (`Day 1..N`, food, stays) for 1-tap import into **Organic Maps** when cellular data drops.
- **Local-First Offline Ledger, FX/Tax-Free & Post-Trip Archive**:
  - Two-tab Web Locks serialized personal expense tracker + offline FX / tax-free / tip calculator inside the HTML.
  - Export a versioned `trip-pack/v1` JSON from your phone and run `home` on desktop to merge expenses, verified check-ins, flown flight snapshots, and city cards into a local `library/`.
- **AI-Agent Native Skill Included**: Ships with a token-slimmed `.agents/skills/travel-planner/` workflow (`AGENTS.md` + `SKILL.md` + `references/`), separating hot planning docs (~23 KB across 5 core files) from design/dev references while enforcing official source verification, DIGEST v3 confirmation gates, and fail-closed privacy sanitization.

---

## How PocketTrip Compares

| Feature | **PocketTrip** | Self-Hosted Apps (TREK / AdventureLog) | Cloud Docs (Notion / Google Docs) |
|---|---|---|---|
| **Server / Docker required** | **Zero** (single `.html` file) | Yes (Docker + DB + Auth) | Cloud SaaS account |
| **Works in airplane mode** | **100% full interactivity** (maps, search, ledger, dark mode) | Limited / PWA cache | Read-only or broken |
| **Native AI Agent workflow** | Built-in `AGENTS.md` + `SKILL.md` + DIGEST v3 gate | MCP / manual | Manual copy-paste |
| **Solo backpacker field tools** | Queue timer, exit cards, pass break-even, 7kg weight bar, real hostel cost | General group trip planning | Manual tables |
| **Offline GPS map export** | 10 KB KML 2.2 → **Organic Maps** | GPX / web map | None |
| **Privacy isolation** | Strict local `private/` + fail-closed public sanitizer | Server DB | Cloud hosted |

---

## Architecture

```text
pockettrip/
├── AGENTS.md                         # Concise AI collaboration rules & privacy red lines
├── DESIGN.md                         # "Matcha & Coral Holiday" design system specification
├── preferences.example.md            # Copy to preferences.md locally (gitignored)
├── wishlist.example.md               # Copy to wishlist.md locally (gitignored)
├── templates/trip.schema.json        # Formal JSON Schema for trip.json
├── trips/
│   └── demo-tokyo-yokohama-4d/       # 100% synthetic 4-day showcase trip
└── .agents/skills/travel-planner/
    ├── SKILL.md                      # 5-phase AI travel workflow (token-slimmed)
    ├── references/                   # On-demand CLI, QA & visual design references
    ├── assets/                       # Offline Leaflet 1.9.4, WOFF2 fonts, airports, modular JS
    ├── scripts/                      # Python CLI, time/route engine, renderer, Playwright verifier
    └── tests/                        # 300+ Python unittest cases + 15 Node.js frontend tests
```

### Workflow Pipeline

```mermaid
flowchart LR
    A["1. Align Skeleton<br/>(preferences.md)"] --> B["2. Research & Author<br/>trip.json"]
    B --> C["3. validate + draft<br/>V1 PDF / Map / DIGEST v3"]
    C --> D{"User<br/>Confirms?"}
    D -- "Adjust" --> B
    D -- "Confirmed" --> E["4. final --confirmed<br/>Single Offline HTML (+ optional KML)"]
    E --> F["5. verify<br/>4-Viewport Offline QA"]
    F --> G["6. On-Trip & Home<br/>late / flight-delay / home"]
```

---

## Quick Start

### Prerequisites

- **Python 3.12+** with [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** and local Chrome / Edge / Chromium (for deterministic PDF/PNG rendering & 4-viewport offline Playwright verification)

### 1. Install Dependencies

```bash
git clone https://github.com/suirinx/pockettrip.git
cd pockettrip

uv sync --frozen
npm ci
```

Copy the personal templates locally (both are `.gitignore`d by default):

```bash
cp preferences.example.md preferences.md
cp wishlist.example.md wishlist.md
```

### 2. Build & Verify the Synthetic 4-Day Demo

```bash
# Bash / zsh helper function
pockettrip() {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py "$@"
}

# 1. Validate schema & logic
pockettrip validate trips/demo-tokyo-yokohama-4d/trip.json

# 2. Generate V1 review bundle (PDF + route map + interactive map + DIGEST v3 receipt)
pockettrip draft trips/demo-tokyo-yokohama-4d/trip.json --no-basemaps

# 3. Build Final single-file offline handbook
pockettrip final trips/demo-tokyo-yokohama-4d/trip.json --confirmed --decision "Demo verified"

# 4. Run 4-viewport offline Playwright QA (360 / 390 / 412 / 1440px, 32/32 tab checks)
pockettrip verify trips/demo-tokyo-yokohama-4d/trip.json

# 5. Export offline KML 2.2 pin pack for Organic Maps (plus .ics / .xlsx)
pockettrip export-extras trips/demo-tokyo-yokohama-4d/trip.json --formats kml,ics,xlsx
```

On Windows PowerShell 5.1+:

```powershell
function Invoke-PocketTrip {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py @args
}
Invoke-PocketTrip validate trips/demo-tokyo-yokohama-4d/trip.json
```

Open `trips/demo-tokyo-yokohama-4d/定稿/行程总规划.html` directly in any browser!

---

## Daily 9-Command CLI Cheat Sheet

Write boundaries follow 3 explicit classes (matching [`AGENTS.md`](AGENTS.md)): **read-only** (`validate`, `late`, `recheck` without `--write-cache`), **derived renders** (`draft`, `final`, `export-extras`), and **state mutations** (default `--dry-run` preview, require `--apply`, except volatile `offers` → `quotes.json` and `prepare-basemaps` basemap patch).

| Command | Purpose |
|---|---|
| `validate <trip>` | Schema, time, coordinate, ID-collision & soft-quality checks (read-only) |
| `offers <trip> --summary` | Separate flight (carry-on) vs hostel/hotel real-cost & sleep-hours comparison |
| `draft <trip>` | V1 review bundle (`初稿/`) + DIGEST v3 receipt |
| `final <trip> --confirmed` | Single-file offline HTML (`定稿/行程总规划.html`) with WebP dedupe & cache |
| `verify <trip>` | 4-viewport (`360/390/412/1440px`) offline QA + hotspot coord parity + privacy scan |
| `recheck <trip> --window T-1 --brief` | Pre-trip weather, assumption expiry & flight-delay cascade check (read-only by default) |
| `late <trip> --delay-min 45 --brief` | Instant on-trip delay rescue (hard vs soft constraint separation, drops optional stops first) |
| `flight-delay <trip> <flt> --eta "00:20+1d" [--apply]` | Cross-midnight flight delay snapshot + last-train/check-in cascade |
| `home <trip> <trip-pack.json> [--apply]` | Merge phone ledger, check-ins, flown flight snapshots & city cards into `library/` |

> 15 additional advanced/maintenance commands (`doctor`, `prepare-basemaps`, `export-extras`, `migrate-ids`, `import-booking`, `watch`, `sync-calendar`, `merge-ledger`, `ledger`, `advise-route`, `flight-status`, `intake`, `city-cards`, `archive`, `cache-prune`) are documented in [`.agents/skills/travel-planner/references/schema-and-cli.md`](.agents/skills/travel-planner/references/schema-and-cli.md).

---

## Running Tests

```bash
# Frontend JS unit tests (15 tests)
node --test .agents/skills/travel-planner/tests/test_handbook_js.cjs

# Full Python unit & integration suite (300+ tests)
uv run --frozen python -X utf8 -m unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py" -v
```

---

## Privacy & Safety Guarantees

- **Physical separation**: Sensitive files (vouchers, PNRs, passport info, `private/ledger.json`) live strictly under `trips/<slug>/private/` (blocked by `.gitignore` and enforced by `boundary.py`).
- **Fail-closed public sanitizer**: Every public HTML, PDF, poster, Markdown, KML, and city-card export strips private booking URLs, query tokens, and labeled order/PNR/passport identifiers.
- **Tamper-evident builds & OS locks**: Fixed OS kernel locks (`io_primitives.py`), crash-recoverable `.ops/` journals, corrupt-JSON fail-closed loaders (never overwriting history as empty), and SHA-256 Build Manifest verification.

See [SECURITY.md](SECURITY.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

---

## License

Released under the [MIT License](LICENSE).
