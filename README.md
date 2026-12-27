<div align="center">

# ✈️ PocketTrip

**Your entire trip, tucked neatly into one offline HTML file.**

*Stop juggling 14 browser tabs, messy notes, and dead roaming data in a foreign subway station. Plan with AI, pack your maps, food picks, check-ins, budget, and local-language cards into one calm, portable file on your phone — zero servers, zero signal needed, zero travel stress.*

<sub>🇨🇳 把一整趟旅行装进一个离线网页，装进口袋轻装出发（零服务器 · 飞行模式可用 · 离线地图 · 美食单选 · 机酒真实总价对比 · 原生支持中英双语界面）</sub>

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v1.2.1-137554.svg)](https://github.com/suirinx/pockettrip/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![Offline First](https://img.shields.io/badge/Offline-100%25%20Single%20HTML-137554.svg)](#why-pockettrip)

[English](README.md) · [简体中文](README.zh-CN.md) · [Changelog](CHANGELOG.md) · [Live Demo (Pages)](https://suirinx.github.io/pockettrip/) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白使用指南 (ZH)](旅行工作流小白指南.md) · [AI Agents](docs/AGENT_COMPATIBILITY.md) · [Security & Privacy](SECURITY.md)

</div>

---

## Preview (100% Offline, Synthetic 4-Day Tokyo–Yokohama Demo)

<p align="center">
  <img src="docs/screenshots/desktop-overview.png" alt="PocketTrip Desktop Overview (English UI)" width="64%" />
  <img src="docs/screenshots/mobile-day1.png" alt="PocketTrip Mobile Day 1 (English UI)" width="28%" />
</p>

> Generated directly from [`trips/demo-tokyo-yokohama-4d-en/trip.json`](trips/demo-tokyo-yokohama-4d-en/trip.json) (`"lang": "en"`, with Simplified Chinese `"lang": "zh"` and a 1-day minimal starter [`trips/demo-minimal-1d/trip.json`](trips/demo-minimal-1d/trip.json) also built in) — self-hosted Figtree & JetBrains Mono fonts, embedded Leaflet 1.9.4 + deduplicated WebP maps, strict SHA-256 CSP, Light & Dark modes, verified offline across 4 viewports (`360 / 390 / 412 / 1440px`).

### Editorial Route Poster & Shopping Guide Showcase

<p align="center">
  <img src="docs/screenshots/xhs-daily-poster-reference-en.png" alt="PocketTrip Editorial Daily Route Poster Reference (English)" width="48%" />
  <img src="docs/screenshots/xhs-shopping-poster-reference-en.png" alt="PocketTrip Editorial Souvenir Shopping Guide Poster Reference (English)" width="48%" />
</p>

> Built directly by PocketTrip's deterministic 1280px bilingual (`"lang": "en"` / `"zh"`) poster engine (`xhs_poster.py` + `atlas.py` + `shopping_poster.py` via `prepare-basemaps` → `final`). The right image illustrates a full 12-item editorial souvenir layout (the synthetic 4-day starter demo ships with 4 lightweight placeholder items). **Using Antigravity / Codex / Claude Code to generate shareable route posters?** Follow [`.agents/skills/travel-planner/references/xhs-poster-guide.md`](.agents/skills/travel-planner/references/xhs-poster-guide.md) — never hand-code ad-hoc HTML/SVG posters from scratch. *(Chinese previews are in [`README.zh-CN.md`](README.zh-CN.md).)*

---

## What's New (v1.2.0)

- **Media quality presets (`--media-quality`)**: pass `--media-quality balanced` (~17% smaller) or `compact` (~35% smaller) to shrink single-file HTML handbooks while keeping standalone PNG posters lossless (default stays `original`).
- **On-trip handbook UX**: one-tap navigation directly inside offline search results, **"Today"** quick-jump pill with automatic last-tab/scroll restore, one-tap **"Pending / Incomplete"** filter, multiline searchable **`field_notes`**, and dynamic themes (`assets/theme-palettes.json`, optional `theme-palettes.local.json`, per-trip `theme_override`).
- **Faster builds & shorter CLI commands**: full art disk cache + SVG icon sprite + parallel poster pool (~40% faster warm `final`), plus trip-name shorthand (e.g. `pockettrip status demo-tokyo-yokohama-4d-en --brief` alongside full `trips/<slug>/trip.json` paths).
- See full release notes in [`CHANGELOG.md`](CHANGELOG.md).

---

## Why PocketTrip?

Ever stood underground in Tokyo, Paris, or Seoul with zero cell signal, trying to remember which station exit to take, where that ramen shop was, and when the last train leaves?

Most travel tools ask you to spin up a Docker stack, pay for a cloud subscription, or stay glued to mobile roaming. **PocketTrip** was built for **independent travelers who want calm, effortless days on the road**:

- **Zero Servers, Zero API Keys, One File in Your Pocket**: One clean `trip.json` compiles into a single self-contained offline HTML handbook — with strict SHA-256 Content-Security-Policy, progressive `<noscript>` readability, resilient `localStorage` fallback with visible backup warnings, and full `trip-pack/v1` export/restore between devices.
- **Designed for Real Streets, Not Spreadsheets**:
  - **Navigate from where you stand (Region-Smart Maps)**: Every primary CTA routes from **your current GPS location → that stop** — automatically prioritizing **Google Maps / Apple Maps** for overseas trips (including HK/MO/TW) and **Amap / Apple Maps** for Mainland China trips (set `"nav_provider": "apple"` to make Apple Maps primary).
  - **Check off and clear the clutter**: Mark a stop done and it folds neatly into a slim bar; 2+ consecutive done stops group together so your next highlight always stays at the top of your screen.
  - **Curated food choices without decision fatigue**: Each meal holds 2–4 nearby picks. Tap **Pick This** to hide the rest — or tap **Swap** if there's a 40-minute line.
- **5 Thoughtful Field Tools** *(strictly opt-in — stay hidden until your trip uses them)*:
  1. **"Should I stay in this line?" (Live Queue Margin)**: Automatically counts down how long you can comfortably wait without risking your next timed entry or last train.
  2. **Never get lost in mega-stations (Last-300m Exit Card)**: Tucked inside transit popups — oversized local-script exit sign, first landmark you'll spot outside, and a quick recovery path if you surface at the wrong exit.
  3. **Is that transit pass actually worth it?**: Compares single-ride totals (both full plan and with optional stops skipped) right against 24h/48h pass prices.
  4. **Stress-free souvenir shopping & carry-on tracker**: Real product packaging photos + fullscreen **"Show Staff"** helper card + live cabin-bag weight deduction so you never get hit with surprise gate fees.
  5. **Honest flight & stay comparison**: Compares flights and stays separately on true door-to-door totals — factoring in late-night transit, check-in cutoffs, currency filtering (`--filter-currency`), and how many hours you'll actually get to sleep.
- **3 Everyday Road Rescues**:
  - **One-Tap "Skip Stop"**: Tap Skip on any optional stop to advance cleanly with pre-planned connecting transit (warns before skipping stops carrying hard bookings/deadlines).
  - **One-Tap Hotel & Airport Rescue Card**: Topbar emergency button displaying an oversized local-language taxi address card for your stay, plus your return terminal and cutoff.
  - **10 KB Offline KML Pin Pack**: Export clean WGS-84 folders (`Day 1..N`, food, stays) for 1-tap import into free offline **Organic Maps**.
- **AI-Agent Native Skill (EN & ZH)**: Ships with `AGENTS.md`, `CLAUDE.md`, `.agents/skills/travel-planner/SKILL.md`, and low-token `pockettrip status` / `inspect` / `init` commands for Antigravity, Codex CLI, Claude Code, and Cursor. See [`docs/AGENT_COMPATIBILITY.md`](docs/AGENT_COMPATIBILITY.md).

---

## Quick Start

### Prerequisites

- **Python 3.12+** with [`uv`](https://docs.astral.sh/uv/) (enough by itself for `init`, `validate`, `status`, `inspect`, `draft --html-only`, `final --html-only`, `export-extras`, `serve`, `recheck`, `late`, `offers`, and `home`!)
- **Node.js 20+** *(CI-tested on Node 24 LTS and Node 20)* and local Chrome / Edge / Chromium *(optional — required for V1 PDF/PNG posters and 4-viewport headless Playwright `verify`)*

### 1. Install Dependencies

```bash
git clone https://github.com/suirinx/pockettrip.git
cd pockettrip

uv sync --frozen
npm ci                          # required for V1 PDF/PNG `draft`, full `final` posters, and Playwright `verify`
uv run --frozen pockettrip doctor --smoke
```

Copy the personal templates locally (both are `.gitignore`d by default):

```bash
cp preferences.example.md preferences.md
cp wishlist.example.md wishlist.md
```

### 2. Build & Verify a Demo in 60 Seconds

```bash
# 1. Start from the 1-day minimal portable starter (ASCII filenames: draft/, final/handbook.html)
uv run --frozen pockettrip validate trips/demo-minimal-1d/trip.json
uv run --frozen pockettrip draft    trips/demo-minimal-1d/trip.json --no-basemaps
uv run --frozen pockettrip final    trips/demo-minimal-1d/trip.json --confirmed --decision "Minimal demo"
uv run --frozen pockettrip verify   trips/demo-minimal-1d/trip.json

# Or build the full 4-day Tokyo–Yokohama English demo:
uv run --frozen pockettrip validate trips/demo-tokyo-yokohama-4d-en/trip.json
uv run --frozen pockettrip draft    trips/demo-tokyo-yokohama-4d-en/trip.json --no-basemaps
uv run --frozen pockettrip final    trips/demo-tokyo-yokohama-4d-en/trip.json --confirmed --decision "Demo verified"
uv run --frozen pockettrip verify   trips/demo-tokyo-yokohama-4d-en/trip.json
uv run --frozen pockettrip export-extras trips/demo-tokyo-yokohama-4d-en/trip.json --formats kml,ics,xlsx
```

**Zero-Node pure-Python workflow?** Run `draft --html-only` followed by `final --confirmed --html-only` for an end-to-end pure-Python build with inline SVG route maps (zero Node/Chromium required). Installing from a wheel and want PDF/PNG posters or Playwright `verify`? Run `pockettrip setup-renderer --apply` to install `playwright-core` into your user cache.
**Long trip (7–14 days) and want a smaller HTML?** Pass `--embed-posters map-only` (cuts 4-day HTML by ~30–40% while still exporting full 1280px share posters to disk) or `--embed-posters svg-only`. Default remains `both` (~5.8 MB for the full 4-day Tokyo–Yokohama demo with embedded daily street basemaps and dual posters).
**Want portable ASCII folder names (`draft/`, `final/handbook.html`, `exports/`)?** Set `"output_layout": "portable"` in `trip.json` or pass `--layout portable`.
**Starting your own trip?**

```bash
uv run --frozen pockettrip init 2027-06-kyoto --template standard --lang en --layout portable --apply
uv run --frozen pockettrip status trips/2027-06-kyoto/trip.json --brief
```

### 3. Opening Offline on iPhone & Android

> **Important mobile browser tip**: Previewing a local `.html` file inside iOS **Files QuickLook** or a chat app WebView (WeChat, WhatsApp) restricts JavaScript and `localStorage`!

- **iPhone (Safari — truly offline)**: Run `uv run --frozen pockettrip serve trips/<slug>/trip.json --host 0.0.0.0 --once` on the same Wi-Fi (scan the terminal QR code with your iPhone Camera to open in **Safari**), then tap **Share → Options → Web Archive → Save to Files** (or add to **Safari Reading List** with *Automatically Save Offline* enabled). *(Important: tapping "Add to Home Screen" on a LAN `http://192.168.x.x` link only saves a network bookmark, NOT an offline cache — for an offline Home Screen icon, host the file on HTTPS such as GitHub Pages or open the downloaded `.html` in an offline HTML viewer app.)*
- **Android (Chrome / Firefox)**: Run `pockettrip serve ... --host 0.0.0.0 --once --download` (or transfer via USB / Drive) to download the `.html` file locally, then open it directly in **Chrome** or **Firefox**.
- **Device switching & backups**: If a restricted viewer runs in session-only mode, PocketTrip displays a clear top banner (`#storage-warn-banner`). Open the wallet drawer → **Export Trip Pack (`trip-pack/v1`)** and re-import that same JSON file on any device to restore check-ins, meal locks, shopping ticks, and ledger entries.

---

## Architecture & CLI Cheat Sheet

```text
pockettrip/
├── AGENTS.md                         # AI collaboration rules & write boundaries (Antigravity / Codex)
├── CLAUDE.md                         # Thin Claude Code entry pointer -> AGENTS.md + SKILL.md
├── CONTRIBUTING.md                   # Contributor setup, tests & privacy checklist
├── BEGINNER_GUIDE.md                 # Plain-English step-by-step guide (+ Chinese version)
├── DESIGN.md                         # "Matcha & Coral Holiday" design system specification
├── pockettrip/                       # Installable `pockettrip` CLI package (supports --workspace / POCKETTRIP_HOME)
├── templates/trip.schema.json        # Official Draft 2020-12 JSON Schema for trip.json
├── trips/
│   ├── demo-minimal-1d/              # 1-day 2-stop minimal starter (portable ASCII layout)
│   ├── demo-tokyo-yokohama-4d-en/    # 100% synthetic 4-day English demo trip
│   └── demo-tokyo-yokohama-4d/       # 100% synthetic 4-day Chinese demo trip
└── .agents/skills/travel-planner/
    ├── SKILL.md                      # 5-phase AI travel planning workflow
    ├── assets/                       # Offline Leaflet 1.9.4, WOFF2 fonts, locales (en/zh), modular JS
    ├── scripts/                      # Python engine, StopPolicy, HTML-safe i18n, Playwright QA
    └── tests/                        # 340+ Python tests (incl. Draft 2020-12 schema) + 28+ Node.js JS tests
```

| Command | Class | Purpose |
|---|---|---|
| `pockettrip init <slug> [--interactive] [--apply]` | Mutation (dry-run default) | Scaffold a schema-valid `trips/<slug>/trip.json` (`minimal` or `standard`) |
| `pockettrip setup-renderer [--apply]` | User-cache setup (dry-run default) | Install `playwright-core` into trusted user cache for wheel-installed PDF/PNG/`verify` |
| `pockettrip status <trip> [--brief]` | Read-only | Inspect validate/draft/final/verify state & exact `next_action` |
| `pockettrip inspect <trip> --day d2` | Read-only | Low-token structured slicer (`--summary` / `--day` / `--stop` / `--pending`) |
| `pockettrip validate <trip> [--strict-schema]` | Read-only | Schema, enum/typo, time, flight-cutoff, coordinate & route checks |
| `pockettrip offers <trip> --summary` | Volatile (`quotes.json`) | Separate flight/stay true door-to-door ranking (`--filter-currency JPY`) |
| `pockettrip draft <trip> [--html-only]` | Derived render | V1 review bundle + DIGEST v4 confirmation receipt (optional zero-Node `--html-only`) |
| `pockettrip final <trip> --confirmed` | Derived render | Single-file offline HTML (`--html-only`, `--embed-posters both\|map-only\|svg-only`, `--layout portable`) |
| `pockettrip verify <trip>` | Read-only + receipt | 4-viewport (`360/390/412/1440px`) offline QA + print/EN-leak/hash-routing/privacy gates |
| `pockettrip serve <trip> [--download] [--qr\|--no-qr]` | Read-only | Single-file local/LAN HTTP server with terminal QR & direct-download support |
| `pockettrip cache-prune <trip> [--prune-basemaps] [--apply]` | Mutation (dry-run default) | Safely prune stale `.render-cache/` PNGs and unreferenced orphan basemaps |
| `pockettrip export-extras <trip>` | Derived render | Export `.ics`, `.kml`, `.xlsx` (fail-closed private spend unless `--include-spend-summary`) |
| `pockettrip recheck / late / flight-delay / home` | On-trip & archival | Weather/delay cascade, delay rescue, and `trip-pack/v1` post-trip archival |

---

## Running Tests

```bash
uv lock --check
node --test .agents/skills/travel-planner/tests/test_handbook_js.cjs
uv run --frozen python -X utf8 -m unittest discover -s .agents/skills/travel-planner/tests -p "test_*.py" -v
```

---

## Privacy & Safety Guarantees

- **Physical separation**: Booking vouchers, PNRs, passport notes, and `private/ledger.json` live strictly under `trips/<slug>/private/` (`.gitignore`d and enforced by `boundary.py`). Public `export-extras --formats xlsx` never reads `private/ledger.json` unless `--include-spend-summary` is explicitly passed.
- **Fail-closed public sanitizer & strict CSP**: Every public deliverable scrubs private URLs, query tokens, labeled PNR/order/passport identifiers, and raster EXIF/GPS/XMP metadata. Generated handbooks ship with a strict SHA-256 `<meta http-equiv="Content-Security-Policy">` header and fail closed if offline Leaflet assets are missing.
- **Tamper-evident builds & OS locks**: Cross-platform OS file locks (`io_primitives.py`), crash-recoverable `.ops/` journals, corrupt-JSON fail-closed loaders, Windows NTFS Junction guards (tested on Windows CI), and DIGEST v4 + SHA-256 Build Manifest verification.

See [SECURITY.md](SECURITY.md), [CONTRIBUTING.md](CONTRIBUTING.md), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

---

## License

MIT © PocketTrip Contributors — see [LICENSE](LICENSE).
