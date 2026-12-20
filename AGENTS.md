# PocketTrip AI Agent Collaboration Rules (v5.0.1)

Applies strictly inside this PocketTrip workspace. Full procedure and CLI reference: [`.agents/skills/travel-planner/SKILL.md`](.agents/skills/travel-planner/SKILL.md). Both English and Chinese user prompts are supported (`"lang": "en"` or `"lang": "zh"` in `trip.json`).

## 1. Four-Tier Request Routing (Load Only What You Need)

| Request Type | Path |
| :--- | :--- |
| **Multi-day / multi-city trip (3+ days)** | Read `preferences.md` + `SKILL.md` → align skeleton (*route flow + stay areas + daily themes*) → V1 draft → user confirmation → Final → `verify`. |
| **Short city break (1–2 days)** | Skip skeleton; read `preferences.md` + `SKILL.md` → build V1 draft directly → confirmation → Final → `verify`. |
| **Quick question / trip idea** | Answer directly and optionally append to `wishlist.md`; do not run the build pipeline. |
| **Editing an existing trip** | Audit for a better route first → read only the relevant day slice of `trip.json` (never re-read derived `itinerary.md` after reading `trip.json`) → apply targeted edit → re-run `verify`. |

- **Design docs on demand**: Routine trip planning only needs `SKILL.md`. Do not load full [`DESIGN.md`](DESIGN.md) or `editorial-design.md` unless editing visual styles or render scripts.
- **Xiaohongshu one-image route & shopping posters (小红书一图流 / 值得购物清单)**: **NEVER** hand-code ad-hoc HTML/SVG/Canvas posters from scratch. Always read [`.agents/skills/travel-planner/references/xhs-poster-guide.md`](.agents/skills/travel-planner/references/xhs-poster-guide.md), inspect the visual reference PNGs in `docs/screenshots/`, populate `art` / `skyline_art` / `bottom_groups` / `route_legs` in `trip.json`, run `prepare-basemaps` + `final`, and visually inspect the rendered `定稿/插画路线图/*.png` before delivery.

## 2. Hard Guardrails & Three Write-Boundary Classes
- **Local-first personal workflow**: Follow [`preferences.example.md`](preferences.example.md) (or your local `preferences.md`): zero-backtracking routes with `optional` stops tagged, flights and stays compared separately on honest door-to-door totals, single portable offline HTML handbook (`定稿/行程总规划.html`).
- **Never fabricate time-sensitive facts**: Verify opening hours, closed days, ticket releases, last trains, and visa/tax rules against official sources and record `sources[]`; list unknowns in `assumptions[]` with Plan B fallbacks.
- **Three explicit command write classes**:
  1. **Read-only**: `doctor` / `validate` / `ledger` / `advise-route` / `late` / `recheck` (no cache write unless `--write-cache`) and all `--dry-run` previews (`--brief` preferred on the road);
  2. **Derived renders**: `draft` / `final` / `export-extras` (only writes `初稿/`, `定稿/`, `扩展导出/`, `itinerary.md`, `.review/`, `.render-cache/`);
  3. **Fact-source / state mutations**: Default to `--dry-run` preview and require `--apply` to persist. Documented exceptions: `offers` writes volatile `quotes.json` (never edits `trip.json`), and `prepare-basemaps` (plus `draft` auto-basemap) patches basemap fields on `trip.json`.
- **Delivery & privacy**:
  - Primary navigation links always use `from_me_url` (**current location → destination**) with strict region-based map routing: **Overseas (incl. HK/MO/TW)** prioritizes **Google Maps** (primary) and **Apple Maps** (secondary, or primary when `nav_provider: "apple"`); **Mainland China** prioritizes **Amap / 高德地图** (primary) and **Apple Maps** (secondary, or primary when `nav_provider: "apple"`, never Google Maps).
  - Always run `verify` (`360/390/412/1440px` 4-viewport offline QA + DIGEST v3 manifest integrity; exit code `5` on drift).
  - Never place orders or process payments on the user's behalf.
  - Raw vouchers, PNRs, passport numbers, and personal ledgers belong strictly inside `trips/<slug>/private/` (`.gitignore`d) — **never** inside HTML, PDF, PNG, KML, ICS, XLSX, or `library/`.
  - All mutations go through `io_primitives.py` OS file locks and `boundary.py` path/symlink guards; `archive` only edits workspace-root `preferences.md` with baseline SHA and proposal ID checks.

## 3. Better-Route Check Before Editing
Before modifying an existing `trip.json`, check for backtracking, tight transfers, closed-day clashes, unnecessary hotel hops, or cleaner ordering. Report risks or better options and confirm first (unless the user explicitly says "apply directly without asking").

## 4. Single Source of Truth
Formal trips live under `trips/YYYY-MM-destination/` (or `TBD-destination` before dates are set). `trip.json` is the single source of truth; `quotes.json` stores volatile price snapshots (see [`docs/ROADMAP_SPEC.md`](docs/ROADMAP_SPEC.md)); `itinerary.md` and `初稿/` / `定稿/` are strictly one-way derived artifacts; `notes.md` and `private/` belong solely to the user and are never overwritten.
