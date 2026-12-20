---
name: travel-planner
description: >-
  Project-scoped PocketTrip offline travel planning, itinerary editing, price comparison,
  on-trip rescue, and post-trip archival workflow (Skeleton Alignment -> V1 Draft -> DIGEST v3
  Confirmation -> Final Single-HTML Handbook -> 4-Viewport Offline Verify -> Optional KML/ICS/Drive Sync;
  always audits for better routes before editing). Supports English ("lang": "en") and Chinese ("lang": "zh").
---

# PocketTrip Travel Planner — Offline Travel Workflow (v5.0.1)

Applies strictly inside this PocketTrip workspace. All file writes are guarded by `boundary.py` + `io_primitives.py`. Define a short CLI helper first:

```bash
# Bash / zsh
pockettrip() { uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py "$@"; }
```
```powershell
# Windows PowerShell 5.1+
function Invoke-PocketTrip { uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py @args }
```

## 1. Load-Only-What-You-Need Index
- **Routine planning**: Read `preferences.md` (or `preferences.example.md`) + this file only (skip `DESIGN.md`).
- **Schema fields / advanced commands**: Read [references/schema-and-cli.md](references/schema-and-cli.md) on demand.
- **Validation codes / QA rules**: Read [references/research-and-qa.md](references/research-and-qa.md) on demand.
- **Xiaohongshu One-Image Route & Shopping Posters (小红书一图流 / 购物图鉴)**: Read [references/xhs-poster-guide.md](references/xhs-poster-guide.md) and inspect the matching language visual references (`docs/screenshots/xhs-daily-poster-reference-en.png` & `xhs-shopping-poster-reference-en.png` for `"lang": "en"`, or `xhs-daily-poster-reference.png` & `xhs-shopping-poster-reference.png` for `"lang": "zh"`) BEFORE authoring poster fields or generating art.
- **Styling / renderer edits only**: Read `DESIGN.md` + [references/editorial-design.md](references/editorial-design.md).
- **Editing an existing trip**: Read only the relevant day/entity slice of `trip.json`; never re-read derived `itinerary.md` afterward.

## 2. Five-Phase Workflow & Stop Gates
1. **Phase 0 · Route & Scope**: Read `preferences.md`, lock booked anchors. For 3+ day / multi-city trips, align a lightweight skeleton first (route flow + stay areas + daily themes); for 1–2 day city breaks, proceed directly to Phase 1. Before editing an existing trip, audit for backtracking/closures and confirm first.
2. **Phase 1 · Research & Author `trip.json`**: Set `"lang": "en"` for English UI or `"lang": "zh"` for Simplified Chinese UI. Verify opening hours, closures, booking windows, and last trains against official sources (`sources[]`); put unknowns in `assumptions[]` with Plan B fallbacks. Tag optional stops with `optional` + `bypass_legs[]`; keep `short_name` concise (<=14 chars) with local-language `local`; include 2–4 meal picks per meal; pair key shopping items with real packaging images (`assets/shopping/*.webp`); never put PNRs or query tokens in `flights[]`. Compare flights and stays separately via `offers` (writes volatile `quotes.json` only).
3. **Phase 2 · V1 Review Bundle**: Run `validate` (0 ERROR) → `draft` (writes DIGEST v3 receipt + syncs `itinerary.md` + builds `初稿/` PDF, overview PNG, and interactive map). Present open choices and **stop for user confirmation**.
4. **Phase 3 · Final Offline Package**: After confirmation, run `prepare-basemaps` if needed → `final --confirmed --decision "..."` (WebP deduplication + render cache + SHA-256 build manifest; optionally `export-extras --formats kml,ics,xlsx` for Organic Maps offline pins, calendar alerts, and budget workbook).
5. **Phase 4 · Mandatory Offline Verify**: Always run `verify` (airplane-mode 4-viewport `360/390/412/1440px` full tab sweep + hotspot coord parity + privacy scan + manifest digest verification, exit code `0`). Run unit tests when modifying scripts.
6. **Phase 5 · Sync, Road & Home**: Optionally upload `定稿/行程总规划.html` to Google Drive (remind mobile users to **download locally and open in Safari/Chrome**). On the road use `late` / `flight-delay` / `recheck` (`--brief` saves 50%+ tokens); back home run `home <trip> trip-pack.json` (preview first, add `--apply` to persist).

## 3. Daily 9-Command Cheat Sheet (15 Advanced Commands in `schema-and-cli.md`)
```bash
pockettrip validate     <trip>                                       # 1. Schema & logic check (read-only)
pockettrip offers       <trip> --summary                             # 2. Separate flight/stay comparison (quotes.json)
pockettrip draft        <trip>                                       # 3. V1 review bundle (derived render)
pockettrip final        <trip> --confirmed --decision "Confirmed"    # 4. Final single-HTML handbook
pockettrip verify       <trip>                                       # 5. Offline 4-viewport & tamper check
pockettrip recheck      <trip> --window T-1 --brief                  # 6. Pre-trip weather & delay check (read-only)
pockettrip late         <trip> --delay-min 45 --brief                # 7. Running late rescue (read-only)
pockettrip flight-delay <trip> MU523 --eta "00:20+1d" --brief [--apply] # 8. Cross-midnight flight delay impact
pockettrip home         <trip> trip-pack.json --brief [--apply]      # 9. Merge phone trip-pack & archive
```

## 4. Visual & Interactive Guardrails (12 Rules — Replaces `DESIGN.md` During Planning)
1. **Matcha & Coral Holiday Gallery**: Fixed handbook palette (Light `#F6FAF8`/`#FFFFFF`, Dark `#0F1513`/`#17201D`); destination-tinted illustrated PNGs.
2. **Semantic Colors**: Matcha `#137554` (navigate / Next-Up / done), Coral `#D42E4C` (primary CTA / meals / must-buy / deadlines), Warm Apricot `#994E0C` (price), Sky `#186491` (optional).
3. **Clean Hierarchy**: No eyebrows above headers; no nested cards; consistent `1.85px` stroke SVGs.
4. **Screen-1 Ready & Zero Overflow**: Mobile `#day-1` keeps map collapsed so Stop #1 lands on Screen 1; 0 horizontal overflow across `360/390/412/1440px`.
5. **Dark Mode Image Frames**: Product photos and illustrated map frames always stay on `#FFFFFF` in dark mode.
6. **Current-Location Primary Nav (Region-Smart)**: Every stop, meal, hotspot, Next-Up, and rescue CTA uses `from_me_url` (current GPS → destination): **Overseas (incl. HK/MO/TW)** prioritizes **Google Maps / Apple Maps**; **Mainland China** prioritizes **Amap (高德地图) / Apple Maps** (set `"nav_provider": "apple"` on a trip or stop to make Apple Maps primary).
7. **Meals & Check-Ins**: 2–4 picks per meal; picking one hides the rest with a quick Swap toggle; 2+ consecutive done items auto-fold.
8. **Shopping & Cabin Weight**: `assets/shopping/*.webp` real packaging photos + fullscreen Show-Staff lightbox; `weight_g` + `return_flight_id` activates live weight bar.
9. **Optional Skip Stop**: Shown only on optional stops; advances Next-Up, displays `bypass_legs`, exports `state:"skipped"`.
10. **Hotel & Airport Rescue Card**: Topbar button opens oversized local-language stay address card + return terminal & cutoff.
11. **Opt-In Silence**: Queue timer, exit cards, pass break-even, and weight bar stay hidden whenever data is absent.
12. **Zero Keys & Fail-Closed Privacy**: Fonts, Leaflet, and JS are embedded offline; all public outputs scrub private URLs, query tokens, PNR/order IDs, and raster image EXIF/GPS metadata.

## 5. Xiaohongshu One-Image Route & Shopping Posters (小红书一图流出图规范)
When the user wants shareable daily route posters (`定稿/插画路线图/*_完整长图.png`, `*_纯地图.png`) or a souvenir visual sheet (`定稿/插画路线图/值得购物清单.png`):
1. **NEVER hand-code custom HTML/SVG/Pillow posters** — always use PocketTrip's built-in `xhs_poster.py` + `atlas.py` + `shopping_poster.py` via `prepare-basemaps` → `final`.
2. **Follow the 5-ingredient recipe in [references/xhs-poster-guide.md](references/xhs-poster-guide.md)**:
   - Run `prepare-basemaps` (never ship `--no-basemaps` blank grids in final posters).
   - Provide pure `#FFFFFF` white-background, zero-text/zero-border gouache landmark miniatures (`assets/art/*.webp`, 3–5 key stops/day under `curated` tier) + `day.skyline_art`.
   - Populate clean `mode` + short `line` (≤12 chars) on `day.route_legs[]` (zero gray `"交通待定"` pills).
   - Author balanced 2–3 column `day.bottom_groups[]` (`short_title` ≤10 CJK chars, 2–3 `anchors`, 1-line `callout`, equal count of 2–3 `tips` per column — zero `…` truncation).
   - For shopping posters, use real clean-background retail packaging photos (`assets/shopping/*.webp`, never AI fake packaging) plus `shopping_meta` tax-free & carry-on callouts.
3. **Visual QA Gate**: Always inspect the rendered `定稿/插画路线图/*.png` visually against the matching language references (`docs/screenshots/xhs-daily-poster-reference-en.png` / `xhs-shopping-poster-reference-en.png` for EN, or `xhs-daily-poster-reference.png` / `xhs-shopping-poster-reference.png` for ZH) and verify zero PII/private stay details before sharing.
