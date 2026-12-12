---
name: Matcha & Coral Holiday Gallery
description: Sunlit pure-white Airbnb gallery clarity fused with breezy Matcha Emerald and joyful Coral Rose warmth for offline single-file travel handbooks.
colors:
  matcha-emerald: "#137554"
  matcha-deep: "#0E6044"
  matcha-soft: "#E6F5EE"
  matcha-dark: "#35BE8E"
  coral-rose: "#D42E4C"
  coral-hover: "#BE2340"
  coral-soft: "#FFF5F7"
  coral-dark: "#FF6B81"
  apricot-price: "#994E0C"
  apricot-soft: "#FFF5E8"
  apricot-dark: "#F5B258"
  sky-optional: "#186491"
  sky-soft: "#ECF6FC"
  sky-dark: "#6BC0F2"
  mist-canvas: "#F6FAF8"
  studio-white: "#FFFFFF"
  sage-tint: "#EEF5F1"
  ink-pine: "#1D2925"
  ink-moss: "#4A5B54"
  ink-muted: "#5A6C64"
  night-canvas: "#0F1513"
  night-surface: "#17201D"
  night-elevated: "#202C28"
  night-ink: "#F2F7F5"
  night-muted: "#93A69E"
typography:
  display:
    fontFamily: "Figtree, -apple-system, BlinkMacSystemFont, PingFang SC, Noto Sans SC, Hiragino Sans GB, Microsoft YaHei UI, system-ui, sans-serif"
    fontSize: "clamp(1.75rem, 3.1vw, 2.35rem)"
    fontWeight: 700
    lineHeight: 1.22
    letterSpacing: "-0.02em"
  headline:
    fontFamily: "Figtree, -apple-system, BlinkMacSystemFont, PingFang SC, Noto Sans SC, Hiragino Sans GB, Microsoft YaHei UI, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  title:
    fontFamily: "Figtree, -apple-system, BlinkMacSystemFont, PingFang SC, Noto Sans SC, Hiragino Sans GB, Microsoft YaHei UI, system-ui, sans-serif"
    fontSize: "1.09375rem"
    fontWeight: 700
    lineHeight: 1.32
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Figtree, -apple-system, BlinkMacSystemFont, PingFang SC, Noto Sans SC, Hiragino Sans GB, Microsoft YaHei UI, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.62
    letterSpacing: "0em"
  tabular:
    fontFamily: "JetBrains Mono, SF Mono, Cascadia Mono, ui-monospace, monospace"
    fontSize: "0.8125rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "0em"
    fontFeature: "tnum"
rounded:
  xs: "8px"
  sm: "12px"
  md: "18px"
  lg: "22px"
  hero: "24px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "22px"
  xl: "30px"
components:
  button-matcha:
    backgroundColor: "{colors.matcha-emerald}"
    textColor: "{colors.studio-white}"
    rounded: "{rounded.pill}"
    padding: "10px 20px"
  button-coral:
    backgroundColor: "{colors.coral-rose}"
    textColor: "{colors.studio-white}"
    rounded: "{rounded.pill}"
    padding: "10px 20px"
  button-ghost:
    backgroundColor: "{colors.studio-white}"
    textColor: "{colors.ink-pine}"
    rounded: "{rounded.pill}"
    padding: "9px 17px"
  next-up-breeze:
    backgroundColor: "{colors.matcha-emerald}"
    textColor: "{colors.studio-white}"
    rounded: "{rounded.lg}"
    padding: "20px 20px"
  timeline-stop:
    backgroundColor: "{colors.studio-white}"
    textColor: "{colors.ink-pine}"
    rounded: "{rounded.md}"
    padding: "18px 20px"
  product-card:
    backgroundColor: "{colors.studio-white}"
    textColor: "{colors.ink-pine}"
    rounded: "{rounded.md}"
    padding: "11px 14px 12px"
---

# Design System: Matcha & Coral Holiday Gallery

## Overview

**Creative North Star: "Sunlit Matcha & Coral Holiday Gallery"**

This design system gives offline single-file travel handbooks (`行程总规划.html`) the breezy, joyful lightness of a holiday gallery paired with crisp Airbnb-style photography clarity. Pure white studio surfaces float gently over a whisper-light morning mist canvas, letting watercolor route artwork, hand-drawn maps, and real retail product packaging carry the visual joy while every on-the-street utility—live Next-Up navigation, auto-collapsing completed stops, single-select meal locking, and clerk-facing shopping prompts—remains one tap away.

The system explicitly rejects heavy yellow-black airport signage (too tense and urgent for leisure travel), warm antique cream-and-serif clichés, and generic gray SaaS dashboards. Instead, calm botanical green guides navigation and progress, joyful coral rose celebrates primary actions and dining highlights, and nocturnal pine-slate Dark Mode keeps evening browsing restful without compromising white-backed retail packaging recognition.

**Key Characteristics:**
- Pure white studio surfaces floating over morning-mist green-white light ground, shifting to cozy nocturnal pine-slate in Dark Mode while preserving pure white frames behind product packaging photos.
- Self-hosted variable `Figtree` humanist sans paired with native CJK sans and `JetBrains Mono` tabular numerals for timestamps, budgets, and progress counters.
- Gallery-first above-the-fold framing on both Overview and `#shopping`, paired with a two-column desktop daily cockpit that collapses cleanly to a Screen-1 mobile timeline.
- Gentle diffused elevation, pill-shaped interactive controls, continuous botanical sage timeline spine, zero nested card-in-card boxes, zero eyebrows above headings, and unified 1.85px stroke SVG icons.

## Colors

A sunlit botanical palette pairing calm Matcha Emerald with joyful Coral Rose and Warm Apricot over pure white and morning mist. Note: light-mode semantic accents were calibrated slightly deeper than initial exploratory swatches (`#137554`, `#D42E4C`, `#994E0C`) so every label, chip, and button meets WCAG AA contrast (≥4.5:1) on both pure white and pastel tint surfaces.

### Primary
- **Matcha Emerald** (`colors.matcha-emerald` in Light; `colors.matcha-dark` in Dark): Anchors active navigation pills, the signature Next-Up breeze card gradient, primary current-location-to-stop navigation buttons, numbered waypoint markers, completion badges, and interactive focus rings. Supported by **Matcha Deep** for hover reinforcement and **Matcha Soft** for completed rows and calm secondary chips.

### Secondary
- **Coral Rose** (`colors.coral-rose` in Light; `colors.coral-dark` in Dark): Highlights joyful hero CTAs (`进入 Day 1`, `查看全部图鉴`), unselected dining recommendation cards and `就吃这家` selection triggers, must-buy badges, urgent departure deadlines, even-numbered day chapter tiles, and the active mobile bottom-dock indicator. Supported by **Coral Hover** and **Coral Soft** blush fills.

### Tertiary
- **Apricot Price** (`colors.apricot-price` in Light; `colors.apricot-dark` in Dark): Dedicated strictly to budgets, restaurant price bands, and souvenir price tags alongside **Apricot Soft** pills.
- **Sky Optional** (`colors.sky-optional` in Light; `colors.sky-dark` in Dark): Reserved exclusively for non-mandatory dashed optional waypoints (`非必去 · 备选`) and flexibility notes.

### Neutral
- **Morning Mist Canvas** (`colors.mist-canvas`) and **Studio White** (`colors.studio-white`) form the light-mode gallery ground and lifted card surfaces, joined by **Sage Tint** (`colors.sage-tint`) for subtle inset strips, completed rows, and borderless meal comparison tiles.
- **Pine Ink** (`colors.ink-pine`), **Moss Ink** (`colors.ink-moss`), and **Muted Sage** (`colors.ink-muted`) provide crisp typographic hierarchy with botanical undertones rather than dead gray.
- **Nocturnal Pine-Slate** (`colors.night-canvas`, `colors.night-surface`, `colors.night-elevated`) with **Night Ink** (`colors.night-ink`) and **Night Muted** (`colors.night-muted`) power Dark Mode; bright accent fills automatically flip button ink to high-contrast dark tokens (`#0D1A15` on Matcha, `#1C0A0E` on Coral).

### Named Rules
**The Semantic Holiday Lane Rule.** Matcha Emerald means movement, active navigation, and completion; Coral Rose means joyful focal CTAs, food choices, and deadlines; Warm Apricot means money; Sky Blue means optional detours. Never swap roles across modules.
**The Pure-White Packaging Frame Rule.** Product packaging stages (`#shopping` cards, take-home shelves, and the fullscreen clerk lightbox) always stay pure `#FFFFFF` in both Light and Dark themes so travelers and store clerks recognize real retail box colors instantly.

## Typography

**Display Font:** `Figtree` (with `-apple-system, BlinkMacSystemFont, PingFang SC, Noto Sans SC, Hiragino Sans GB, Microsoft YaHei UI, system-ui, sans-serif`)
**Body Font:** `Figtree` (same native CJK humanist sans fallback stack)
**Label/Mono Font:** `JetBrains Mono` (with `SF Mono, Cascadia Mono, ui-monospace, monospace`)

**Character:** Friendly, open geometric-humanist proportions keep travel headings warm and approachable across Chinese and Latin copy, while self-hosted `JetBrains Mono` gives departure clocks, budgets, and stop indices crisp tabular alignment without drifting into industrial cockpit heaviness.

### Hierarchy
- **Display** (`700`, `clamp(1.75rem, 3.1vw, 2.35rem)`, `line-height: 1.22`, `-0.02em`, `text-wrap: balance`): Hero trip title, daily chapter titles, and top-level catalog headers.
- **Headline** (`700`, `1.25rem`, `line-height: 1.3`, `-0.015em`): Section titles (`逐日行程目录`, `旅途收官 · 推荐带回国好物`, shopping zone headings).
- **Title** (`700`, `1.09375rem` / `17.5px`, `line-height: 1.32`): Chapter cards, waypoint names, and dining section headings.
- **Body** (`400`, `0.9375rem` / `15px`, `line-height: 1.62`, `max-width: 64–66ch`, `text-wrap: pretty`): Strategy prose, stop guides, and product clues.
- **Tabular Instrument** (`600`, `0.8125rem` / `13px`, `font-variant-numeric: tabular-nums`): Timestamps, budgets, prices, day counts, and progress counters.

### Named Rules
**The Heading-First Rule.** Headings always lead directly at the top of heroes, pages, chapters, and product cards. Metadata, dates, telemetry, and categories sit beneath the heading—never above it as uppercase eyebrows or kickers.
**The Untranslated Local Signage Rule.** Every local-language place name, restaurant sign (`当地对照` / `当地店招`), clerk phrase, and keyboard shortcut carries `translate="no"` so browser auto-translators never mangle on-the-ground signage.

## Layout

- **Max Canvas**: `1200px` centered workspace (`1320px` when the split interactive Leaflet map `#map-view` is active), with `28px` desktop inline gutters (respecting `env(safe-area-inset-*)`) tightening to `18px` below `1080px` and `14px` below `720px`.
- **Overview First Viewport**: Pure-white split hero card (`1.04fr` copy beside `0.96fr` `16:10` watercolor artwork) above a 2-column alternating Matcha/Coral chapter directory and a single-line collapsed pre-trip notice drawer.
- **Daily Cockpit (`≥1080px`) vs. Mobile Stream (`<1080px`)**: Desktop arranges the continuous botanical sage timeline spine (`rgba(19, 117, 84, 0.26)` light / `rgba(53, 190, 142, 0.30)` dark) and 2-column dining compare cards on the left (`1fr`) alongside a `360px` sticky right rail (`Next-Up` card → collapsible watercolor map preview → strategy fold). Below `1080px`, the rail stacks above the timeline with the hand-drawn map collapsed by default so Stop #01 opens cleanly on Screen 1 above the frosted bottom dock.
- **Gallery-First Shopping (`#shopping`)**: Utility tools (`退税与轻装提示`, `1280 长图`, `保存购物清单图`) sit inline beside `<h1>` with expandable drawers so a compact single filter toolbar leads straight into the 3-column product photo grid (`176px` `object-fit: contain` stage) with the entire first row visible above a `900px` fold.
- **Sticky Clearance**: `html` applies `scroll-padding-top: 118px` (`102px` on mobile) and section/card anchors carry `scroll-margin-top: 118px` so anchor jumps and `#d2-takehome` never clip beneath the frosted sticky topbar.

### Named Rules
**The Screen-1 Entry Rule.** On mobile daily pages, Stop #01 must begin visible above the fold without scrolling past expanded maps or prose; on desktop `#shopping`, the first complete row of product cards (photo, title, price, store, and bought control) must sit above the 900px fold.

## Elevation & Depth

Surfaces rely on a calm hybrid of soft botanical hairlines (`rgba(25, 65, 50, 0.09)` light / `rgba(220, 242, 232, 0.10)` dark) and gentle, diffused neutral-pine shadows rather than harsh outlines or colored neon glows. Resting cards float quietly above the mist canvas; interactive hover raises cards subtly by `-2px` with expanded ambient lift.

### Shadow Vocabulary
- **Card Rest** (`0 2px 10px rgba(20, 52, 40, 0.04), 0 1px 2px rgba(20, 52, 40, 0.03)`): Whisper-light base depth for pure-white cards and header search pills.
- **Interactive Lift** (`0 10px 28px rgba(20, 52, 40, 0.08), 0 2px 6px rgba(20, 52, 40, 0.04)`): Hover elevation for chapter cards, timeline cards, product tiles, primary CTA hover, and floating controls.
- **Next-Up Anchor** (`0 10px 26px rgba(18, 42, 34, 0.14)`): Neutral diffused anchor shadow under the gradient Matcha Next-Up breeze card (zero colored glow halo).
- **Modal Overlay** (`0 28px 72px rgba(14, 30, 24, 0.36)`): Native `<dialog>` elevation paired with `backdrop-filter: blur(6px)`.

### Named Rules
**The No-Nested-Card Rule.** Never place bordered rounded cards inside another bordered rounded card. Final-day take-home shelves float directly on the mist canvas under a subtle top hairline; locked restaurants render flush and borderless inside their meal timeline item, and comparison candidates use borderless tonal fills.

## Shapes

- **Soft Humanist Corners**: Every interactive control uses full pill geometry (`999px`); small inset chips and thumbnails use `8px–12px`; timeline items and product cards use `18px`; major panels and side-rail containers use `22px`; the overview hero and modal dialogs use `24px`.
- **Continuous Circular Waypoints**: `36px` (`32px` on mobile) circular numbered stop markers and circular dining badges sit centered along the `2px` vertical botanical sage spine, ringed by `4px` of surface color so the spine flows cleanly behind every waypoint.
- **Zero One-Sided Accent Bars**: Cards distinguish states through full hairline borders, soft top gradients (dining cards), or dashed sky outlines (optional stops)—never vertical left accent stripes.

## Components

### Buttons
- **Shape:** Full pill (`999px`) across every button and link pill.
- **Primary (Matcha):** `Matcha Emerald` fill (`#137554`) with white text (`#0D1A15` in Dark Mode), `10px 20px` padding (`8px 16px` for `.sm`); shifts to `Matcha Deep` with `-1px` lift on hover without opacity-dimming contrast.
- **Hero / Celebration Primary (Coral):** `Coral Rose` fill (`#D42E4C`) with white text (`#1C0A0E` in Dark Mode) for `进入 Day 1` and `查看全部图鉴`, shifting to `Coral Hover` (`#BE2340`).
- **Ghost & Utility Chips:** `Studio White` fill, `1px` botanical border, `9px 17px` (ghost) or `6px 14px` (chip); shifts to `Matcha Soft` + `Matcha Emerald` on hover.

### Chips
- **Style:** Pill-shaped (`999px`) filter pills, status pills, price pills (`Apricot Soft`), and copy pills (`Sage Tint`), with explicit `:hover` and `:focus-visible` states (`2px solid` Matcha ring).
- **State:** Active filters fill solid `Matcha Emerald` with high-contrast inverted text; reset pills use `Coral Soft` flipping solid `Coral Rose` on hover.

### Cards / Containers
- **Corner Style:** `18px` (timeline items, product cards) to `22px` (overview/side-rail panels).
- **Background:** `Studio White` (`#FFFFFF` light / `#17201D` dark); completed stops collapse into single-line `Sage Tint` rows (`#EEF5F1`), and 2+ consecutive done stops merge into a single expandable mint drawer.
- **Shadow Strategy:** `Card Rest` at rest, `Interactive Lift` on hover.
- **Border:** `1px solid` botanical hairline; dashed `Sky Optional` border for non-mandatory stops.
- **Internal Padding:** `18px 20px` on desktop timeline cards (`11px 13px` on mobile), `11px 14px 12px` on `#shopping` catalog cards.

### Inputs / Fields
- **Style:** Pill-shaped (`999px`) search input inside the `Ctrl K` dialog with `1px` strong botanical border and `Morning Mist` background; checkboxes use native `accent-color: var(--matcha)` inside pill labels with `:focus-within` rings.
- **Focus:** `2px solid var(--matcha)` ring with `2px` offset (or `-2px` inset inside `overflow: hidden` containers; white ring inside gradient dark/Matcha banners).

### Navigation
- **Desktop Sticky Topbar:** Frosted translucent white (`rgba(255, 255, 255, 0.88)` / `rgba(15, 21, 19, 0.88)` dark) with `backdrop-filter: blur(18px)`, airplane glyph + title, `Ctrl K` search trigger, Light/Dark toggle, and 1-row pill subnav syncing `aria-current="page"`.
- **Mobile Bottom Dock (`≤720px`):** Fixed 5-slot frosted white bar respecting `env(safe-area-inset-bottom)`; active destination glows soft `Coral Soft` + `Coral Rose`.
- **Non-Blocking Feedback Toast:** Desktop centers cleanly in open topbar whitespace; mobile anchors as a compact bottom snackbar (`68px` above bottom edge) so neither the sticky brand header nor the locked meal title is ever obscured, and `showPage()` dismisses stale toasts immediately on view change.

### Live Next-Up Breeze Card
- **Signature Component:** `linear-gradient(135deg, #137554 0%, #1B8762 100%)` card pinned atop the desktop right rail and mobile daily top stream (shifting to warm Coral Rose gradient upon completing all daily items). Displays live next-item time range and title (never truncated on mobile, glyph omitted below `1080px` for full text measure) with a crisp white `导航` pill and frosted `定位` pill.

## Do's and Don'ts

### Do:
- **Do** self-host `Figtree` and `JetBrains Mono` variable WOFF2 fonts inline and keep all icons drawn as unified `1.85px` stroke SVGs so the single HTML file works identically 100% offline.
- **Do** keep pure `#FFFFFF` frames behind retail packaging photos and watercolor maps in Dark Mode, and pair dark-mode bright accent buttons with dark ink tokens (`#0D1A15` / `#1C0A0E`) for WCAG AA contrast.
- **Do** animate only compositor-friendly properties (`transform`, `opacity`) for progress bars (`scaleX`), skip-link reveal, and scroll-target flashes, honoring `prefers-reduced-motion` in both CSS and JS scrolling.
- **Do** clear active status toasts during view switches and preserve browser Back/Forward history (`pushState` + `hashchange`) and keyboard accessibility (`tabindex`/`role="button"` on SVG hotspots, explicit `<button>` controls).

### Don't:
- **Don't** revert to gloomy yellow-black terminal signage, antique beige/cream serif templates, cold SaaS gray cards, or purple-blue gradients.
- **Don't** place eyebrows/kickers (`DAY 01`, telemetry bars, category tags) above headings or nest bordered cards inside outer bordered cards.
- **Don't** stack multiple full-width disclosure banners above the `#shopping` product grid or expand daily maps/prose by default on mobile Screen 1.
- **Don't** use raw Unicode checkmarks (`✓`) or emojis as UI icons, `transition: all`, opacity-dimming button hovers, or interactive links nested inside `<summary>`.
