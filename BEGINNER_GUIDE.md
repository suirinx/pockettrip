<div align="center">

# 🧳 PocketTrip · Beginner's Guide (v1.0.0)

[English](BEGINNER_GUIDE.md) · [简体中文](旅行工作流小白指南.md) · [Main README](README.md) · [Security & Privacy](SECURITY.md)

</div>

> **In one sentence:** Tell your AI assistant where you want to go, for how many days, and what you love — **PocketTrip** verifies official opening hours and transit cutoffs, plans a **zero-backtracking** route, compiles everything into a **single portable offline HTML handbook** (plus optional hand-drawn maps & KML pins), runs automated 4-viewport offline QA, and hands you one file to drop straight onto your phone.

---

## 1. The Entire Workflow in One Diagram

```mermaid
flowchart TD
    A["1. Tell AI your trip idea<br/>(where / days / vibe / budget)"] --> B{"Trip length?"}
    B -->|"3+ days or multi-city"| C["2A. Align skeleton first:<br/>route flow + stay area + daily themes"]
    B -->|"1–2 day weekend sprint"| D["2B. Skip skeleton, research directly"]
    C -->|"You approve direction"| D
    D --> E["3. V1 Review Bundle<br/>(Proposal PDF + Route PNG + Interactive Map)"]
    E --> F{"Want changes?"}
    F -->|"Swap stops / adjust order"| G["AI audits first: backtracking, closures,<br/>better order — confirms before editing"]
    G --> E
    F -->|"Looks great — finalize!"| H["4. Build Final Package<br/>(Single Offline HTML + Optional Posters & KML)"]
    H --> I["5. Offline 4-Viewport QA<br/>(360 / 390 / 412 / 1440px, 0 broken links)"]
    I --> J["6. Transfer to your phone<br/>(pockettrip serve + QR / USB) & go!"]
    J --> K["7. Pre-Trip & On-Trip Tools<br/>(vouchers, price watch, recheck, late, flight-delay)"]
    K --> L["8. Back Home Archive<br/>(merge phone trip-pack, city cards & recap)"]
```

---

## 2. Four Ways to Talk to Your AI (Copy & Paste)

No need to memorize CLI flags — just talk naturally and PocketTrip routes your request automatically:

| What you want | Copy-paste prompt | What PocketTrip does |
|---|---|---|
| **Plan a 3+ day or multi-city trip** | *"Plan a 5-day Kansai trip in October (fly into Osaka, out of Kyoto). I love anime, historic shrines, and night views, solo carry-on budget $850."* | Proposes a lightweight skeleton (route flow + stay neighborhood + daily themes) first, then builds the detailed V1 draft after you approve. |
| **Plan a 1–2 day weekend sprint** | *"Plan a packed 48-hour solo weekend in Tokyo arriving Saturday morning and leaving Sunday night — maximize autumn foliage and Akihabara."* | Skips the skeleton step, verifies official hours online, and delivers the V1 review bundle right away. |
| **Edit an existing trip** | *"Drop Meiji Shrine on Day 1, swap in Shibuya shopping, or move it to Day 2."* | **Never edits blindly.** Checks for backtracking, closed days, or better ordering first, reports trade-offs, and only writes once you confirm. |
| **Quick question / save an idea** | *"What time is sunset at Lake Kawaguchiko in winter? Also save Otaru to my wishlist."* | Answers concisely and appends to `wishlist.md` without regenerating trip files. |

---

## 3. From Idea to Departure: 6 Simple Steps

### Step 1: Personal Preferences (Set Once, Reused Forever)
Copy [`preferences.example.md`](preferences.example.md) to local `preferences.md` (already `.gitignore`d so it stays strictly private on your machine):
- **Full-pack with clear priorities**: Packs worthwhile nearby highlights along a zero-backtracking loop while clearly tagging optional stops (`Optional / 非必去`) with estimated time saved if skipped.
- **Built-in Plan B**: Pre-plans rainy-day or low-energy indoor swaps so you never scramble on the street.
- **Your defaults**: Home departure city, carry-on-only rule, budget range, and food preferences apply automatically to every new trip.

### Step 2: V1 Review Bundle (Sanity-Check Before Polishing)
After verifying hours, closure days, ticket booking windows, transit connections, and coordinates, PocketTrip creates `trips/<trip>/初稿/`:
1. **`方案.pdf`**: Clean magazine-style A4 briefing covering daily rhythm, lodging trade-offs, booking deadlines, budget, and verified official sources.
2. **`总路线图.png`**: High-res overview map to spot backtracking at a glance.
3. **`路线互动图.html`**: Interactive browser map to zoom in and toggle individual days.

The AI then pauses and lists every open decision or trade-off for your approval.

### Step 3: Safe Iterations (Better-Route Audit First)
Ask for any tweak — add a museum, start later, switch neighborhoods.
- **Anti-pitfall guard**: Before editing `trip.json`, PocketTrip checks for detours, closure conflicts, missed booking slots, or missed last trains.
- **Two-tier speed gate**:
  - Structural changes (dates, stop order, added/removed stops, stay area) trigger a fresh V1 confirmation.
  - Light polish (typos, wording, picking an existing option, adding product photos) updates the Final handbook immediately.

### Step 4: One-Command Final Offline Package
Once you confirm, PocketTrip compiles `trips/<trip>/定稿/`:

| Output file | What it is | When to use |
|---|---|---|
| **`行程总规划.html`** ⭐ Main file | **All-in-one offline interactive handbook** (mobile + desktop, Light & Dark mode) | **The only file you need on the road — works 100% in airplane mode.** |
| **`插画路线图/*_纯地图.png`** | Clean 1280px daily illustrated route map | Save to phone photos as a quick glance or lock-screen map. |
| **`插画路线图/*_完整长图.png`** | 1280px map + 3-column daily action poster | One-image overview of the entire day. |
| **`插画路线图/值得购物清单.png`** | Illustrated shopping & tax-free guide | Quick reference at drugstores or airport duty-free. |
| **`itinerary.md`** (trip root) | Plain-text Markdown itinerary archive | Easy backup or copy-paste. |

> Need calendar alerts or offline GPS pins? Ask the AI to run `export-extras --formats kml,ics,xlsx` for **`.ics` booking/flight alerts**, a **~10 KB `.kml` pin pack** (1-tap import into free offline **Organic Maps**), and an **`.xlsx` budget & checklist workbook**. For zero-Node pure-Python builds, run `draft --html-only` → `final --confirmed --html-only` (or `pockettrip setup-renderer --apply` after wheel installation to enable PDF/PNG/`verify`). For 7–14 day trips, pass `--embed-posters map-only` to slim the single HTML by ~40% while keeping full PNG posters on disk.

### Step 5: Automated Offline Browser Verification
Before delivery, `verify` opens the single HTML in a real headless Chromium browser with **all external network requests blocked** and verifies:
- Zero horizontal overflow, zero broken images, and zero console errors across `360 / 390 / 412 / 1440px` across every tab;
- Stop #1 appears directly on Screen 1 on mobile;
- **Every primary navigation button routes from your current GPS location → that destination** (`from_me_url`);
- Check-in auto-collapse, single-select meal cards, dark mode, offline map markers, print layout, EN UI leak checks, and the fullscreen *"Show Staff"* lightbox all pass.

### Step 6: Put It on Your Phone
- **On desktop**: Double-click `trips/<trip>/定稿/行程总规划.html` (or `final/handbook.html` if using `"output_layout": "portable"`).
- **On iPhone (Safari — truly offline)**: Run `uv run --frozen pockettrip serve trips/<trip>/trip.json --host 0.0.0.0 --once` on the same Wi-Fi, scan the terminal QR code to open in **Safari**, then tap **Share → Options → Web Archive → Save to Files** (or save to **Safari Offline Reading List**). *(Avoid "Add to Home Screen" on a LAN `http://` link — it only bookmarks the LAN server and fails once you leave Wi-Fi; also avoid iOS Files QuickLook or chat-app WebViews, which disable interactive scripts and `localStorage`.)*
- **On Android**: Run `pockettrip serve ... --host 0.0.0.0 --once --download` (or transfer via USB / Google Drive) to save the `.html` locally, and open directly in **Chrome** or **Firefox**.
- **Switching devices**: Use the wallet button → **Export Trip Pack (`trip-pack/v1`)** and re-import that JSON file on your other device to restore check-ins, meal locks, shopping ticks, and ledger entries.

---

## 4. Best Features on the Street

### 6 Core Mobile Interactions
1. **Tap any stop → navigate straight from where you stand (region-smart maps)**: Every card, meal option, map popup, and the top green **Next-Up** bar links directly from your live GPS location to that destination — prioritizing **Google Maps / Apple Maps** for overseas trips (incl. HK/MO/TW) and **Amap / Apple Maps** for Mainland China trips (set `"nav_provider": "apple"` to make Apple Maps primary), paired with local-script names and 1-tap **Copy Name**.
2. **Check off stops → screen stays clean**: Tapping **Done** collapses a stop to a slim bar; 2+ consecutive done items auto-fold into a single expandable summary pill.
3. **Single-select meal recommendations**: Each breakfast/lunch/dinner lists 2–4 nearby picks. Tap **Pick This** to hide the rest; if there's a huge line, tap **Swap** to switch instantly.
4. **Shopping photos + fullscreen "Show Staff" card**: Real product packaging photos on the **Shopping** tab. Tap any photo to open a fullscreen lightbox with large local-language helper text you can show directly to store staff.
5. **Dark mode, offline instant search (`Ctrl+K`), stop field notes, and "Now" jump**: Switch Light/Dark themes anytime, search every stop/meal/item offline, jot 1-line stop notes (carried home in `trip-pack.json`), or tap **Now** to jump to your current slot in destination local time.
6. **Offline Solo Ledger + FX / Tax-Free / Tip Calculator**: Record cash/card spends or refunds with zero signal, convert prices, calculate net tax-free refunds or tips and tap **Send to Ledger**, and export `trip-pack.json` when you get home.

### 5 Thoughtful On-Trip Helpers *(Hidden Unless Your Trip Uses Them)*
1. **Live Queue Countdown**: When a stop sets `queue_service_min`, the green Next-Up bar shows how many minutes you can safely wait before risking the next booking or last train (honestly shows `"Unknown"` when leg data is missing).
2. **Mega-Station Last-300m Exit Card**: Folded inside transit modals — oversized local exit name, first ground landmark, and wrong-exit recovery instructions.
3. **Transit Pass Break-Even Line**: Compares full-plan vs core-only (optional stops skipped) single-ride totals against 24h/48h pass prices.
4. **Carry-On Cabin Weight Bar**: Set your base backpack weight (7 kg / 10 kg preset or return flight limit) at the top of the Shopping tab; every bought item deducts weight live and flags unweighed items transparently.
5. **Hostel True Overnight Cost & Sleep Hours**: Flights (carry-on only) and budget hostels/hotels are always compared separately in `quotes.json`, factoring in late-night/early-morning transit fees, check-in cutoffs, and actual sleepable hours.

### 3 Everyday Road Shortcuts (No Need to Remember 20 Commands)
1. **Running late (`late`)**: Overslept 45 minutes? Run `late <trip> --delay-min 45 --brief` (read-only) — locks booked tickets and last trains, recommends which optional stop to drop, and shows honest time saved.
2. **Flight delayed (`flight-delay`)**: Airline pushed arrival to `00:20+1d`? Run `flight-delay <trip> MU523 --eta 00:20+1d --brief` to preview missed last-train & check-in cutoff impacts; add `--apply` to save the snapshot.
3. **Back home (`home`)**: Export `trip-pack.json` from the phone handbook and run `home <trip> trip-pack.json` to preview merging your ledger, check-ins, flown flight snapshots, and city cards into `library/`, then add `--apply` to save.

---

## 5. Folder Layout & 3 Safety Guardrails

```text
trips/2027-04-demo-city/
├── trip.json           ← Single source of truth
├── quotes.json         ← Volatile flight & lodging price snapshots (never edits trip.json)
├── intake_draft.json   ← Unverified draft parsed from rough notes/Word docs
├── itinerary.md        ← Auto-generated plain-text itinerary
├── recap.md            ← Post-trip recap (generated by archive)
├── notes.md            ← Your personal notes (never overwritten!)
├── private/            ← Private vault (.gitignore'd, blocked from all HTML/PDF/PNG!)
│   ├── vouchers/       ← Drop raw .eml / .pdf / .pkpass booking confirmations here
│   └── ledger.json     ← Solo personal expense ledger
├── assets/             ← Local illustrations & product packaging WebPs
├── 初稿/               ← V1 review bundle (PDF / overview PNG / interactive map)
└── 定稿/               ← Final departure package (single offline HTML + posters)

library/                ← Personal travel archive (.gitignore'd, zero PNR/passport data)
```

### Three Built-In Guardrails
- **Never buys or pays for you**: PocketTrip compares prices and organizes confirmations only. All core fact-source / state mutations default to `--dry-run` preview and require `--apply` (except volatile `offers` → `quotes.json` and `prepare-basemaps` basemap patches).
- **Fail-closed privacy isolation**: Raw vouchers, PNRs, passport numbers, and personal ledgers stay strictly inside `private/` and are scrubbed across HTML, PDF, PNG, KML, ICS, XLSX, calendar descriptions, and `library/`.
- **No fabricated schedules**: Opening hours, closures, last trains, and visa/tax rules require verified official sources; unknowns are explicitly flagged as assumptions with Plan B fallbacks.

---

## 6. Copy-Paste Prompt Cheat Sheet

- **Start a new trip**: *"Plan a [N]-day solo trip to [destination] in [month] departing from [home city], focusing on [interests], budget [amount]."*
- **Adjust V1 draft**: *"Replace [Stop A] on Day 2 with [Stop B], and check for backtracking or closure conflicts first."*
- **Finalize handbook**: *"V1 looks good — build the Final offline HTML handbook and verify it across all 4 viewports."*
- **Export offline map pins & alerts**: *"Export `.kml` for Organic Maps, `.ics` reminders, and `.xlsx` budget checklist for this trip."*
- **Import booking vouchers**: *"I placed my flight and hostel confirmations in `private/vouchers/`. Preview `import-booking` first before applying."*
- **Pre-trip check & flight delay**: *"Run a T-1 `recheck`, and simulate what happens if flight NH968 is delayed by 120 minutes."*
- **Road delay rescue**: *"I overslept by 45 minutes — run `late` to protect my bookings and see which optional stop to skip."*
- **Post-trip archive**: *"Preview `home` with my exported `trip-pack.json` to merge expenses and check-ins, then archive city cards."*
- **Environment check**: *"Run PocketTrip `doctor` to verify my Python, Node, and browser setup."*
