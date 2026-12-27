# Changelog

All notable changes to PocketTrip are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.1] - 2026-12-28

> 中文摘要：将 URL 边界扫描重构为独立模块 `url_boundary.py`（候选正则快路径 + 清晰边界规则，URL 拆分继续交给 `urllib.parse`），补齐 42 组参数化金标准测试表，行为与 `v1.2.0` 逐字节一致。

### Changed
- Extracted URL token boundary detection from `boundary.py` into a dedicated `scripts/url_boundary.py` module using a single candidate-span regex fast path plus focused delimiter/trimming helpers (`urllib.parse.urlsplit` / `urlunsplit` continue handling all URL parsing and component splitting).
- Added a 42-case parameterized golden-table test suite (`tests/test_url_boundaries.py`, included in `--tier unit`) verified 100% identical to `v1.2.0` across synthetic edge cases, demo strings, 100,000+ differential fuzz cases, and bit-for-bit identical HTML SHA-256 hashes on all 3 demo handbooks.

## [1.2.0] - 2026-12-28

> 中文摘要：新增 CLI 行程名简写（如 `pockettrip status demo-minimal-1d`）、升级 GitHub Actions 至 Node 24 原生主版本并补齐 CHANGELOG/README、修复 v1.1.0 审计发现的 URL 查询参数尾段泄露/中文正文误吞及若干边角 Bug。

### Added
- **CLI trip-name shorthand**: commands taking a trip argument now also accept a trip directory (`trips/demo-minimal-1d`) or a bare trip folder name (`demo-minimal-1d`) when no existing file matches; explicit paths (`./foo`, `foo/`) and `boundary.py` workspace guards remain untouched.
- **Node 20 compatibility job in CI**: keeps Node 20+ syntax and frontend unit test coverage alongside the primary Node 24 LTS test matrix.
- **`CHANGELOG.md`** and expanded binary rules in `.gitattributes` (`gif`, `ico`, `avif`, `woff`, `ttf`, `otf`, `mp4`, `zip`).

### Changed
- Upgraded GitHub Actions across `ci.yml`, `pages.yml`, and `release.yml` to Node 24 native majors (`actions/checkout@v7`, `actions/setup-node@v7`, `actions/setup-python@v7`, `astral-sh/setup-uv@v10.4.2`, `actions/upload-pages-artifact@v5` with `include-hidden-files: true`, `actions/deploy-pages@v5`) and primary CI Node runtime from `20` to `24`.
- Relaxed Trip Pack flight-snapshot merge so compatible partial local records merge cleanly instead of blocking; only genuinely contradictory routes surface as unresolved.
- Added bare-host fallback titles for URL-only search entries, source row indices (`source_row`) on Home Pack unmatched-flight diagnostics, and `stderr` warnings when a corrupt poster is skipped.

### Fixed
- **URL boundary scrubbing (`boundary.py`)**: fixed unmatched `)` and nested `(...)` / `[...]` CJK queries leaking trailing parameters, fixed quoted query values (`?token='...'`) leaking into public output, and preserved trailing CJK directions / adjacent quoted labels / Markdown links.
- **Handbook & media edge cases**: preserved RGBA alpha in PNG poster fallback; validated art cache dimensions and capped WebP height to `<= 16383` in `balanced`/`compact` modes; restored poster map fallback when thumbnail generation fails; scoped pending-only hiding to `@media screen` so full print includes completed stops; resolved IATA/UTC-offset zones to browser-safe `data-zone` labels; matched local theme palettes & defaults case-insensitively; inserted the icon sprite structurally so user titles cannot hijack it; made storage-quota fallback graceful on Trip Pack/ledger enrichment; loaded palettes lazily in `validator.py`; normalized whitespace in search queries; accepted unknown wrapper flags with a warning in `run_fast_tests.py`.

## [1.1.0] - 2026-12-27

> 中文摘要：新增媒体画质档位（`--media-quality balanced|compact`）、全画作磁盘缓存、图标雪碧图去重与并发截图池；上线搜索一键导航、今日跳转、自动恢复浏览位置、多行可检索现场笔记、未完成筛选与动态主题系统；完成 CSS / JS / CLI 渐进模块化拆分。

### Added
- **Media quality presets** (`final --media-quality original|balanced|compact`): opt-in `-17%` (`balanced`) and `-35%` (`compact`) HTML reduction while keeping standalone PNG posters lossless and `original` as default.
- **On-trip handbook UX (ZH & EN)**: one-tap navigation in offline search results, "Today" quick-jump pill with live refresh, automatic last-tab & scroll restore (`travel-viewpos:v1:`), multiline searchable `field_notes`, one-tap "Pending / Incomplete" filter, and dynamic themes via `assets/theme-palettes.json` + optional `theme-palettes.local.json` + per-trip `theme_override`.
- **Three-tier fast test runner** (`tests/run_fast_tests.py --tier unit|integration|full`).

### Changed
- **Performance**: full art disk cache, SVG icon sprite deduplication, parallel Chromium render pool in `export.cjs`, and single-pass `status` manifest/HTML inspection (~40% faster warm `final`, ~33% faster `status`).
- **Modular architecture**: split monolithic `handbook.css` into 12 stylesheets (`assets/handbook_css/`), split `app.js` into 21 JS modules (`assets/handbook_js/`), and split `travel_cli.py` into 13 cohesive CLI modules behind a lazy-loading facade. *(Note: modular `assets/handbook_css/` now takes precedence over any legacy `assets/handbook.css`.)*

## [1.0.1] - 2026-12-27

> 中文摘要：恢复原有工作流兼容性（动态主题与枚举 WARN、历史 v3 行程 `ready` 展示、Playwright 相对路径与符号链接支持），并修复跨币种退款汇率、旧 `trip_id` 兼容、跨天地图碰撞等 7 项核心 Bug。

### Fixed
- Restored workflow compatibility across validator dynamic themes/enums/timezones, `verify_handbook.cjs` advisory EN UI gate & print checks, `playwright_env.cjs` relative paths / symlinks / Windows junctions, historical v3 verified trip status, Unicode `init` slugs & >30-day trips, multiline `field_notes`, and legacy `trip_id` browser storage reads.
- Fixed third-currency refund FX inheritance, composite `day:stop_id` interactive map keys, optional bypass route lines, and multi-tab Trip Pack / ledger merge edge cases.

## [1.0.0] - 2026-12-26

> 中文摘要：首个公开版本，提供单文件离线旅行手册完整流水线（含零 Node 纯 Python 初稿/定稿、局域网二维码传手机、双语手绘路线海报与 4 视口断网验收）。

### Added
- Full local-first offline travel handbook workflow: `init`, `validate`, `prepare-basemaps`, `draft` (incl. `--html-only`), `final` (incl. `--html-only`, `--embed-posters`), `verify` (360/390/412/1440px offline QA + DIGEST v4), `serve` (QR + `--download`), `export-extras` (`.kml`/`.ics`/`.xlsx`), `offers`, `recheck`, `late`, `flight-delay`, `home`, and `archive`.
