<div align="center">

# ✈️ PocketTrip

**Your entire trip, tucked neatly into one offline HTML file.**

*Stop juggling 14 browser tabs, messy notes, and dead roaming data in a foreign subway station. Plan with AI, pack your maps, food picks, check-ins, budget, and local-language cards into one calm, portable file on your phone — zero servers, zero signal needed, zero travel stress.*

<sub>🇨🇳 把一整趟旅行装进一个离线网页，装进口袋轻装出发（零服务器 · 飞行模式可用 · 离线地图 · 美食单选 · 机酒真实总价对比 · 原生支持中英双语界面）</sub>

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v5.0.1-137554.svg)](https://github.com/suirinx/pockettrip)
[![License: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![Offline First](https://img.shields.io/badge/Offline-100%25%20Single%20HTML-137554.svg)](#why-pockettrip)

[English](README.md) · [简体中文](README.zh-CN.md) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白使用指南 (ZH)](旅行工作流小白指南.md) · [Design System](DESIGN.md) · [Security & Privacy](SECURITY.md)

</div>

---

## Preview (100% Offline, Synthetic 4-Day Tokyo–Yokohama Demo)

<p align="center">
  <img src="docs/screenshots/desktop-overview.png" alt="PocketTrip Desktop Overview (English UI)" width="64%" />
  <img src="docs/screenshots/mobile-day1.png" alt="PocketTrip Mobile Day 1 (English UI)" width="28%" />
</p>

> Generated directly from [`trips/demo-tokyo-yokohama-4d-en/trip.json`](trips/demo-tokyo-yokohama-4d-en/trip.json) (`"lang": "en"`, with Simplified Chinese `"lang": "zh"` also built in) — self-hosted Figtree & JetBrains Mono fonts, embedded Leaflet 1.9.4 + deduplicated WebP maps, Light & Dark modes, verified offline across 4 viewports (`360 / 390 / 412 / 1440px`).

### Editorial Route Poster & Shopping Guide Showcase

<p align="center">
  <img src="docs/screenshots/xhs-daily-poster-reference-en.png" alt="PocketTrip Editorial Daily Route Poster Reference (English)" width="48%" />
  <img src="docs/screenshots/xhs-shopping-poster-reference-en.png" alt="PocketTrip Editorial Souvenir Shopping Guide Poster Reference (English)" width="48%" />
</p>

> Built directly by PocketTrip's deterministic 1280px bilingual (`"lang": "en"` / `"zh"`) poster engine (`xhs_poster.py` + `atlas.py` + `shopping_poster.py` via `prepare-basemaps` → `final`). **Using Codex / Claude Code / Antigravity to generate shareable route posters?** Follow [`.agents/skills/travel-planner/references/xhs-poster-guide.md`](.agents/skills/travel-planner/references/xhs-poster-guide.md) (5-ingredient recipe, illustration prompts, `bottom_groups` character budgets & anti-pattern checklist) — never hand-code ad-hoc HTML/SVG posters from scratch. *(Chinese poster previews are shown in [`README.zh-CN.md`](README.zh-CN.md).)*

---

## Why PocketTrip?

Ever stood underground in Tokyo, Paris, or Seoul with zero cell signal, trying to remember which station exit to take, where that ramen shop was, and when the last train leaves?

Most travel tools ask you to spin up a Docker stack, pay for a cloud subscription, or stay glued to mobile roaming. **PocketTrip** was built for **independent travelers who want calm, effortless days on the road**:

- **Zero Servers, Zero API Keys, One File in Your Pocket**: One clean `trip.json` compiles into a single self-contained offline HTML handbook. AirDrop it, USB-copy it, or drop it in Google Drive — open it in Safari or Chrome even in airplane mode.
- **Designed for Real Streets, Not Spreadsheets**:
  - **Navigate from where you stand (Region-Smart Maps)**: Every primary CTA routes from **your current GPS location → that stop** — automatically prioritizing **Google Maps / Apple Maps** for overseas trips (including HK/MO/TW) and **Amap / Apple Maps** for Mainland China trips (set `"nav_provider": "apple"` to make Apple Maps primary).
  - **Check off and clear the clutter**: Mark a stop done and it folds neatly into a slim bar; 2+ consecutive done stops group together so your next highlight always stays at the top of your screen.
  - **Curated food choices without decision fatigue**: Each meal holds 2–4 nearby picks. Tap **Pick This** to hide the rest — or tap **Swap** if there's a 40-minute line.
- **5 Thoughtful Field Tools** *(strictly opt-in — stay hidden until your trip uses them)*:
  1. **"Should I stay in this line?" (Live Queue Margin)**: Automatically counts down how long you can comfortably wait without risking your next timed entry or last train.
  2. **Never get lost in mega-stations (Last-300m Exit Card)**: Tucked inside transit popups — oversized local-script exit sign, first landmark you'll spot outside, and a quick recovery path if you surface at the wrong exit.
  3. **Is that transit pass actually worth it?**: Compares single-ride totals (both full plan and with optional stops skipped) right against 24h/48h pass prices.
  4. **Stress-free souvenir shopping & carry-on tracker**: Real product packaging photos + fullscreen **"Show Staff"** helper card + live cabin-bag weight deduction so you never get hit with surprise gate fees.
  5. **Honest flight & stay comparison**: Compares flights and stays separately on true door-to-door totals — factoring in late-night transit, check-in cutoffs, and how many hours you'll actually get to sleep.
- **3 Everyday Road Rescues**:
  - **One-Tap "Skip Stop"**: Feeling tired or lingering at a cafe? Tap Skip on any optional stop to advance cleanly with pre-planned connecting transit.
  - **One-Tap Hotel & Airport Rescue Card**: Topbar emergency button displaying an oversized local-language taxi address card for your stay, plus your return terminal and cutoff.
  - **10 KB Offline KML Pin Pack**: Export clean WGS-84 folders (`Day 1..N`, food, stays) for 1-tap import into free offline **Organic Maps**.
- **Built-In Offline Ledger, FX/Tax-Free & Post-Trip Archive**: Track spending and tax-free refunds with zero signal, export a `trip-pack/v1` JSON when you get home, and archive city tips into your private local `library/`.
- **AI-Agent Native Skill (EN & ZH)**: Ships with ready-to-use `AGENTS.md` + `.agents/skills/travel-planner/SKILL.md` so AI assistants verify real official hours, protect you from backtracking, and pass automated browser QA before handing over your guide.

---

## How PocketTrip Compares

| Feature | **PocketTrip** | Self-Hosted Apps (TREK / AdventureLog) | Cloud Docs (Notion / Google Docs) |
|---|---|---|---|
| **Setup & hosting** | **Zero server** (one portable `.html` file) | Docker + DB + Auth | Cloud account required |
| **Works in airplane mode** | **100% interactive** (maps, search, ledger, dark mode) | Limited / PWA cache | Read-only or broken |
| **Bilingual UI & AI Skill** | Built-in `en` / `zh` UI + `AGENTS.md` + `SKILL.md` | MCP / manual | Manual copy-paste |
| **On-the-street helpers** | Queue margin, exit cards, pass check, carry-on weight, taxi rescue | General trip planning | Manual tables |
| **Offline GPS export** | 10 KB KML 2.2 → **Organic Maps** | GPX / web map | None |
| **Privacy model** | Strict local `private/` + fail-closed public sanitizer | Server DB | Cloud hosted |

---

## Architecture

```text
pockettrip/
├── AGENTS.md                         # Concise AI collaboration rules & privacy guardrails
├── BEGINNER_GUIDE.md                 # Plain-English step-by-step guide (+ Chinese version)
├── DESIGN.md                         # "Matcha & Coral Holiday" design system specification
├── preferences.example.md            # Copy to preferences.md locally (gitignored)
├── wishlist.example.md               # Copy to wishlist.md locally (gitignored)
├── templates/trip.schema.json        # Formal JSON Schema for trip.json (supports lang: en|zh)
├── trips/
│   ├── demo-tokyo-yokohama-4d-en/    # 100% synthetic 4-day English demo trip
│   └── demo-tokyo-yokohama-4d/       # 100% synthetic 4-day Chinese demo trip
└── .agents/skills/travel-planner/
    ├── SKILL.md                      # 5-phase AI travel planning workflow
    ├── references/                   # On-demand CLI, QA & visual design references
    ├── assets/                       # Offline Leaflet 1.9.4, WOFF2 fonts, airports, modular JS
    ├── scripts/                      # Python CLI, time/route engine, i18n renderer, Playwright QA
    └── tests/                        # 310 Python unittest cases + 15 Node.js frontend tests
```

### Workflow Pipeline

```mermaid
flowchart LR
    A["1. Align Skeleton<br/>(preferences.md)"] --> B["2. Research & Author<br/>trip.json"]
    B --> C["3. validate + draft<br/>V1 PDF / Map / DIGEST v3"]
    C --> D{"Looks<br/>Good?"}
    D -- "Tweak" --> B
    D -- "Finalize" --> E["4. final --confirmed<br/>Single Offline HTML (+ optional KML)"]
    E --> F["5. verify<br/>4-Viewport Offline QA"]
    F --> G["6. On the Road & Home<br/>late / flight-delay / home"]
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

### 2. Build & Verify the 4-Day English Demo

```bash
# Bash / zsh helper function
pockettrip() {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py "$@"
}

# 1. Validate schema & route logic
pockettrip validate trips/demo-tokyo-yokohama-4d-en/trip.json

# 2. Fetch muted watercolor basemaps (recommended for magazine-grade posters; omit only when offline)
pockettrip prepare-basemaps trips/demo-tokyo-yokohama-4d-en/trip.json

# 3. Generate V1 review bundle (PDF + route map + interactive map + DIGEST v3 receipt)
pockettrip draft trips/demo-tokyo-yokohama-4d-en/trip.json --no-basemaps

# 4. Build Final single-file offline handbook + 1280px editorial route/shopping posters
pockettrip final trips/demo-tokyo-yokohama-4d-en/trip.json --confirmed --decision "Demo verified"

# 5. Run 4-viewport offline Playwright QA (360 / 390 / 412 / 1440px, 32/32 tab checks)
pockettrip verify trips/demo-tokyo-yokohama-4d-en/trip.json

# 6. Export offline KML 2.2 pin pack for Organic Maps (plus .ics / .xlsx)
pockettrip export-extras trips/demo-tokyo-yokohama-4d-en/trip.json --formats kml,ics,xlsx
```

On Windows PowerShell 5.1+:

```powershell
function Invoke-PocketTrip {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py @args
}
Invoke-PocketTrip validate trips/demo-tokyo-yokohama-4d-en/trip.json
```

Open `trips/demo-tokyo-yokohama-4d-en/定稿/行程总规划.html` directly in any browser! *(For the Chinese UI demo, run the same commands with `trips/demo-tokyo-yokohama-4d/trip.json`.)*

---

## Daily 9-Command CLI Cheat Sheet

Write boundaries follow 3 explicit classes (matching [`AGENTS.md`](AGENTS.md)): **read-only** (`validate`, `late`, `recheck` without `--write-cache`), **derived renders** (`draft`, `final`, `export-extras`), and **state mutations** (default `--dry-run` preview, require `--apply`, except volatile `offers` → `quotes.json` and `prepare-basemaps` basemap patch).

| Command | Purpose |
|---|---|
| `validate <trip>` | Schema, time, coordinate, ID-collision & soft-quality checks (read-only) |
| `offers <trip> --summary` | Separate flight vs stay true door-to-door cost & sleep-hours comparison |
| `draft <trip>` | V1 review bundle + DIGEST v3 confirmation receipt |
| `final <trip> --confirmed` | Single-file offline HTML handbook with WebP deduplication & build cache |
| `verify <trip>` | 4-viewport (`360/390/412/1440px`) offline QA + hotspot coord parity + privacy scan |
| `recheck <trip> --window T-1 --brief` | Pre-trip weather, assumption expiry & flight-delay cascade check (read-only by default) |
| `late <trip> --delay-min 45 --brief` | Instant on-trip delay rescue (protects bookings & last trains, suggests optional stops to drop) |
| `flight-delay <trip> <flt> --eta "00:20+1d" [--apply]` | Cross-midnight flight delay snapshot + last-train/check-in cutoff check |
| `home <trip> <trip-pack.json> [--apply]` | Merge phone ledger, check-ins, flown flights & city cards into local `library/` |

> 15 additional advanced/maintenance commands (`doctor`, `prepare-basemaps`, `export-extras`, `migrate-ids`, `import-booking`, `watch`, `sync-calendar`, `merge-ledger`, `ledger`, `advise-route`, `flight-status`, `intake`, `city-cards`, `archive`, `cache-prune`) are documented in [`.agents/skills/travel-planner/references/schema-and-cli.md`](.agents/skills/travel-planner/references/schema-and-cli.md).

---

## Running Tests

```bash
# Frontend JS unit tests (15 tests)
node --test .agents/skills/travel-planner/tests/test_handbook_js.cjs

# Full Python unit & integration suite (310 tests)
uv run --frozen python -X utf8 -m unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py" -v
```

---

## Privacy & Safety Guarantees

- **Physical separation**: Booking vouchers, PNRs, passport notes, and `private/ledger.json` live strictly under `trips/<slug>/private/` (`.gitignore`d and enforced by `boundary.py`).
- **Fail-closed public sanitizer**: Every public HTML, PDF, poster, Markdown, KML, ICS, XLSX, calendar description, and city-card export strips private booking URLs, query tokens, and labeled order/PNR/passport identifiers. Embedded local raster images are re-encoded without EXIF/GPS/XMP metadata.
- **Tamper-evident builds & OS locks**: Cross-platform OS file locks (`io_primitives.py`), crash-recoverable `.ops/` journals, corrupt-JSON fail-closed loaders, and SHA-256 Build Manifest verification.

See [SECURITY.md](SECURITY.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

---

## License

MIT © PocketTrip Contributors — see [LICENSE](LICENSE).
