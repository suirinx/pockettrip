# Security & Privacy Policy

## Local-First Privacy Architecture

PocketTrip is designed as a **zero-server, local-first personal travel workbench**:

- **No telemetry, no cloud database, no mandatory third-party API keys.**
- **Physical isolation (`private/`):** Raw booking vouchers (`.eml`, `.pdf`, `.pkpass`), passport/ID notes, personal expense ledgers (`private/ledger.json`), and crash-recovery transaction journals (`private/.ops/`) live strictly inside `trips/<slug>/private/`, blocked by `.gitignore` and enforced by `boundary.py`. Public `export-extras --formats xlsx` never reads `private/ledger.json` unless `--include-spend-summary` is explicitly passed.
- **Fail-closed public sanitization & strict CSP:** Every public deliverable (single-file offline HTML handbook, V1 proposal PDF, interactive map, hand-drawn posters, Markdown, KML/ICS/XLSX exports, cloud calendar descriptions, and `library/city_cards/`) runs through `boundary.sanitize_public_url` and `boundary.sanitize_public_text` to strip query tokens, private booking/order URLs, and labeled PNR / ticket / order / passport identifiers. Local raster images embedded into handbooks are re-encoded from raw pixels without EXIF/GPS/XMP metadata. Final HTML handbooks include a strict SHA-256 `<meta http-equiv="Content-Security-Policy">` header, fail closed if bundled offline Leaflet assets are missing (never falling back to external CDNs), and `pockettrip serve` exposes strictly the single finalized HTML file (404 on every other path, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`).
- **No automated purchasing:** PocketTrip never submits orders, modifies bookings, or executes payments on your behalf.
- **OS-level file locking & symlink/junction guards:** All state mutations use kernel locks (`io_primitives.file_write_lock`) and strict raw-ancestor link/junction validation (`boundary.py`).

## Transparent Network Behavior (Opt-In / Documented)

Generated single-file HTML handbooks operate **100% offline** in airplane mode (self-hosted fonts, embedded Leaflet 1.9.4, local JS, deduplicated WebP maps/photos). Optional online behaviors occur **only** in the following documented cases:

| Feature | Network Endpoint | How to Disable / Stay Offline |
|---|---|---|
| `prepare-basemaps` (or `draft` auto-basemaps) | OpenFreeMap vector tiles | Pass `--no-basemaps` to `draft` |
| `recheck` / `flight-delay` pre-trip weather check | Open-Meteo API (city coords rounded to 2–4 decimals + trip dates) | Pass `--offline` |
| `sync-calendar` optional cloud calendar sync | Google Calendar API (only when explicitly invoked with a configured calendar provider) | Omit `sync-calendar` or export local `.ics` via `export-extras --formats ics` |
| `offers --live-fli` / `watch --run` | Public flight search adapter (`fli`) | Omit `--live-fli` (use `--add-json` / `--links` / manual quotes) |
| Interactive map online tile layer (opt-in) | Esri ArcGIS World Street Map tiles (when embedded offline basemap is present, Offline Mode is the default; online tiles load only when toggled online) | Keep the default **Offline / 离线** layer or open in airplane mode |
| On-demand external navigation taps | Google Maps / Amap / Apple Maps deep links (`from_me_url`) | Only triggered on explicit user tap |

*(Zero analytics, zero telemetry, and zero credentials are ever sent to any of these services.)*

## Reporting a Security or Privacy Issue

If you discover a privacy leak, path-traversal bypass, or data-integrity bug:

1. Please **do not** include real PNR codes, passport details, or booking confirmations in public issues.
2. Open a GitHub Security Advisory (preferred) or file a minimal synthetic reproduction issue at https://github.com/suirinx/pockettrip/issues.
