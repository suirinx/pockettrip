"""Design-system stylesheet for the offline travel handbook (行程总规划.html).

Implements the Matcha & Coral Holiday system (Airbnb pure-white gallery clarity
fused with light, healing Matcha Emerald & joyful Coral Rose vacation tones):
- Pure white studio surfaces on whisper-light morning mist (#F6FAF8)
- Matcha Emerald (#137554) for navigation, live Next-Up breeze card, and completions
- Coral Rose (#D42E4C) for joyful hero CTAs, dining highlights, and active mobile nav
- Self-hosted Figtree humanist sans + JetBrains Mono tabular clocks & prices
- Cozy nocturnal pine-slate Dark Mode preserving pure-white retail product frames
- Zero transition: all, WCAG AA contrast, prefers-reduced-motion, full browser chrome theming.
"""
from __future__ import annotations

_CSS_TEMPLATE = r"""
__FONT_CSS__
:root {
  color-scheme: light;
  --bg: #F6FAF8;
  --surface: #FFFFFF;
  --surface-2: #EEF5F1;
  --surface-hover: #F2F8F5;
  --ink: #1D2925;
  --ink-2: #4A5B54;
  --muted: #5A6C64;
  --border: rgba(25, 65, 50, 0.09);
  --border-strong: rgba(25, 65, 50, 0.17);
  --hairline: rgba(25, 65, 50, 0.08);
  --primary: __PRIMARY__;
  --accent: __ACCENT__;
  --matcha: #137554;
  --matcha-deep: #0E6044;
  --matcha-soft: #E6F5EE;
  --matcha-border: rgba(19, 117, 84, 0.24);
  --on-accent: #FFFFFF;
  --on-coral: #FFFFFF;
  --coral: #D42E4C;
  --coral-hover: #BE2340;
  --coral-soft: #FFF5F7;
  --coral-border: rgba(212, 46, 76, 0.24);
  --btn-primary: #137554;
  --btn-primary-fg: #FFFFFF;
  --primary-soft: #E6F5EE;
  --accent-soft: #FFF5F7;
  --accent-border: rgba(212, 46, 76, 0.24);
  --danger: #C52743;
  --meal: #D42E4C;
  --meal-soft: #FFF7F8;
  --meal-border: rgba(212, 46, 76, 0.22);
  --price: #994E0C;
  --price-soft: #FFF5E8;
  --done: #137554;
  --done-soft: #E6F5EE;
  --done-border: rgba(19, 117, 84, 0.28);
  --opt: #186491;
  --opt-soft: #ECF6FC;
  --opt-border: rgba(24, 100, 145, 0.30);
  --spine: rgba(19, 117, 84, 0.26);
  --next-grad: linear-gradient(135deg, #137554 0%, #1B8762 100%);
  --next-done-grad: linear-gradient(135deg, #D42E4C 0%, #E0584B 100%);
  --shadow-card: 0 2px 10px rgba(20, 52, 40, 0.04), 0 1px 2px rgba(20, 52, 40, 0.03);
  --shadow-lift: 0 10px 28px rgba(20, 52, 40, 0.08), 0 2px 6px rgba(20, 52, 40, 0.04);
  --shadow-next: 0 10px 26px rgba(18, 42, 34, 0.14);
  --shadow-overlay: 0 28px 72px rgba(14, 30, 24, 0.36);
  --topbar-bg: rgba(255, 255, 255, 0.88);
  --dock-bg: rgba(255, 255, 255, 0.94);
  --radius-xs: 8px;
  --radius-sm: 12px;
  --radius-md: 18px;
  --radius-lg: 22px;
  --ease: cubic-bezier(0.22, 1, 0.36, 1);
  --display: "Figtree", -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans SC", "Hiragino Sans GB", "Microsoft YaHei UI", system-ui, sans-serif;
  --sans: "Figtree", -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans SC", "Hiragino Sans GB", "Microsoft YaHei UI", system-ui, sans-serif;
  --mono: "JetBrains Mono", "SF Mono", "Cascadia Mono", ui-monospace, monospace;
}

html[data-theme="dark"] {
  color-scheme: dark;
  --bg: #0F1513;
  --surface: #17201D;
  --surface-2: #202C28;
  --surface-hover: #25332E;
  --ink: #F2F7F5;
  --ink-2: #C2D1CB;
  --muted: #93A69E;
  --border: rgba(220, 242, 232, 0.10);
  --border-strong: rgba(220, 242, 232, 0.20);
  --hairline: rgba(220, 242, 232, 0.08);
  --matcha: #35BE8E;
  --matcha-deep: #29A87B;
  --matcha-soft: rgba(53, 190, 142, 0.14);
  --matcha-border: rgba(53, 190, 142, 0.30);
  --on-accent: #0D1A15;
  --on-coral: #1C0A0E;
  --coral: #FF6B81;
  --coral-hover: #FF526C;
  --coral-soft: rgba(255, 107, 129, 0.15);
  --coral-border: rgba(255, 107, 129, 0.32);
  --btn-primary: #35BE8E;
  --btn-primary-fg: #0D1A15;
  --primary-soft: rgba(53, 190, 142, 0.14);
  --accent-soft: rgba(255, 107, 129, 0.15);
  --accent-border: rgba(255, 107, 129, 0.32);
  --danger: #FF7A8E;
  --meal: #FF7A8E;
  --meal-soft: rgba(255, 107, 129, 0.12);
  --meal-border: rgba(255, 107, 129, 0.28);
  --price: #F5B258;
  --price-soft: rgba(245, 178, 88, 0.14);
  --done: #35BE8E;
  --done-soft: rgba(53, 190, 142, 0.14);
  --done-border: rgba(53, 190, 142, 0.30);
  --opt: #6BC0F2;
  --opt-soft: rgba(107, 192, 242, 0.14);
  --opt-border: rgba(107, 192, 242, 0.32);
  --spine: rgba(53, 190, 142, 0.30);
  --next-grad: linear-gradient(135deg, #176F51 0%, #22926C 100%);
  --next-done-grad: linear-gradient(135deg, #B8354B 0%, #D95B4A 100%);
  --shadow-card: 0 2px 12px rgba(0, 0, 0, 0.24);
  --shadow-lift: 0 12px 28px rgba(0, 0, 0, 0.38);
  --shadow-next: 0 12px 30px rgba(0, 0, 0, 0.38);
  --topbar-bg: rgba(15, 21, 19, 0.88);
  --dock-bg: rgba(23, 32, 29, 0.94);
}

*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
[hidden] { display: none !important; }
.sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}

.skip-link {
  position: fixed; left: 16px; top: 14px; z-index: 3000;
  transform: translateY(-200%);
  background: var(--matcha); color: var(--on-accent);
  padding: 10px 18px; border-radius: 999px; font-size: 13px; font-weight: 700;
  text-decoration: none; transition: transform 160ms var(--ease);
}
.skip-link:focus-visible { transform: translateY(0); }

html {
  scroll-behavior: smooth;
  scroll-padding-top: 118px;
  overflow-x: clip;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
  scrollbar-color: var(--border-strong) transparent;
  scrollbar-width: thin;
}
body {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 15px;
  line-height: 1.62;
  overflow-x: clip;
  caret-color: var(--matcha);
  -webkit-font-smoothing: antialiased;
  padding-bottom: calc(108px + env(safe-area-inset-bottom));
  transition: background-color 200ms var(--ease), color 200ms var(--ease);
}
::selection { background: rgba(19, 117, 84, 0.18); color: var(--ink); }
:focus-visible { outline: 2px solid var(--matcha); outline-offset: 2px; border-radius: 8px; }
.next-up-bar :focus-visible, .plb-clerk-card :focus-visible { outline-color: #FFFFFF; }
.notice-summary:focus-visible,
.hero-summary-fold summary:focus-visible,
.fold-card summary:focus-visible,
.sc-photo-btn:focus-visible,
.th-photo:focus-visible,
.im-top-btn:focus-visible { outline-offset: -2px; }
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 999px; }
button, a, summary, label {
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}
.ic { flex: none; display: inline-block; vertical-align: middle; }
.page, .sec-block, .tl-item, .shop-section, .takehome-recap, .fold-card, .shop-card, #main-content {
  scroll-margin-top: 118px;
}

/* ---------- Sticky Airy Frosted Top Header ---------- */
.topbar {
  position: sticky; top: 0; z-index: 1200;
  padding-top: env(safe-area-inset-top);
  backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
  background: var(--topbar-bg);
  border-bottom: 1px solid var(--border);
}
.topbar-in {
  max-width: 1200px; margin: 0 auto;
  padding: 10px max(28px, env(safe-area-inset-right)) 6px max(28px, env(safe-area-inset-left));
  display: flex; align-items: center; gap: 12px;
}
.brand {
  display: inline-flex; align-items: center; gap: 10px;
  font-family: var(--display); font-size: 17px; font-weight: 700;
  color: var(--ink); letter-spacing: -0.015em;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  min-width: 0;
}
.brand-glyph {
  width: 32px; height: 32px; border-radius: 10px; flex: none;
  background: var(--matcha-soft); color: var(--matcha);
  display: grid; place-items: center;
}
.brand-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.top-acts { margin-left: auto; display: flex; align-items: center; gap: 8px; flex: none; }
.search-trigger, .theme-btn {
  height: 38px; border: 1px solid var(--border-strong);
  background: var(--surface); color: var(--ink-2);
  font-family: var(--sans); font-size: 13px; font-weight: 600;
  border-radius: 999px; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; gap: 7px;
  box-shadow: var(--shadow-card);
  transition: border-color 160ms var(--ease), color 160ms var(--ease), background-color 160ms var(--ease);
}
.search-trigger { padding: 0 15px; }
.theme-btn { width: 38px; padding: 0; }
.search-trigger:hover, .theme-btn:hover {
  border-color: var(--matcha-border); color: var(--matcha); background: var(--surface-hover);
}
.search-trigger kbd {
  font-family: var(--mono); font-size: 12px; font-weight: 500;
  color: var(--muted); background: var(--surface-2);
  padding: 2px 7px; border-radius: 999px;
}
html[data-theme="light"] .icon-sun { display: none; }
html[data-theme="dark"] .icon-moon { display: none; }

.subnav {
  max-width: 1200px; margin: 0 auto;
  padding: 3px max(28px, env(safe-area-inset-right)) 11px max(28px, env(safe-area-inset-left));
  display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none;
}
.subnav::-webkit-scrollbar { display: none; }
.nav-pill {
  flex: none; text-decoration: none;
  font-size: 13.5px; font-weight: 600; color: var(--ink-2);
  background: transparent; border: 1px solid transparent;
  border-radius: 999px; padding: 6px 15px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.nav-pill:hover { background: var(--surface-2); color: var(--ink); }
.nav-pill.active {
  background: var(--matcha); color: var(--on-accent); font-weight: 700;
}
.nav-pill b { font-family: var(--mono); font-weight: 700; margin-right: 4px; font-variant-numeric: tabular-nums; }

/* Restricted Viewer Warning */
.viewer-warn {
  display: none; max-width: 1200px; margin: 12px auto 0;
  padding: 12px 18px; background: var(--price-soft);
  border: 1px solid var(--border); border-radius: var(--radius-md);
  color: var(--ink); font-size: 13px; line-height: 1.55;
  align-items: flex-start; gap: 12px;
}
.viewer-warn.show { display: flex; }
.viewer-warn button {
  flex: none; margin-left: auto; border: 1px solid var(--border-strong);
  background: var(--surface); color: var(--ink);
  border-radius: 999px; padding: 5px 12px; font-size: 12px; font-weight: 600; cursor: pointer;
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease), color 160ms var(--ease);
}
.viewer-warn button:hover { background: var(--surface-2); border-color: var(--matcha-border); color: var(--matcha); }

/* Main Holiday Canvas */
.wrap {
  max-width: 1200px; width: 100%; margin: 0 auto;
  padding: 22px max(28px, env(safe-area-inset-right)) 0 max(28px, env(safe-area-inset-left));
}
.wrap:has(#map-view.active) { max-width: 1320px; }
.page { display: none; max-width: 100%; min-width: 0; }
.page.active { display: block; }

/* Friendly Humanist Typography */
h1 {
  font-family: var(--display);
  font-size: clamp(1.75rem, 3.1vw, 2.35rem);
  font-weight: 700; line-height: 1.22; letter-spacing: -0.02em;
  color: var(--ink); text-wrap: balance;
}
h2, h3 { text-wrap: balance; }
.lede {
  font-size: 15px; color: var(--ink-2); margin-top: 10px;
  line-height: 1.66; max-width: 64ch; text-wrap: pretty;
}
.sec-block { margin-top: 30px; }
.sec-chapters { margin-top: 24px; }
.sec-h {
  font-family: var(--display); font-size: 20px; font-weight: 700;
  letter-spacing: -0.015em; color: var(--ink); margin-bottom: 14px;
}

/* Pure-White Soft Cushion Surfaces */
.surface-box, .surface-pad, .surface-list, .info-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
}
.surface-box { overflow: hidden; }
.surface-pad { padding: 22px 24px; }
.box-head {
  display: flex; justify-content: space-between; align-items: center; gap: 12px;
  padding: 14px 20px; border-bottom: 1px solid var(--hairline); font-size: 14.5px;
}
.hair-div { height: 1px; background: var(--hairline); margin: 16px 0; }

/* Soft Pill Buttons & Chips */
.btn-solid, .btn-ghost, .chip-btn, .copy-pill {
  display: inline-flex; align-items: center; justify-content: center; gap: 7px;
  font-family: var(--sans); font-weight: 600; text-decoration: none;
  cursor: pointer; white-space: nowrap;
  transition: background-color 180ms var(--ease), border-color 180ms var(--ease), color 180ms var(--ease), transform 180ms var(--ease), box-shadow 180ms var(--ease);
}
.btn-solid {
  background: var(--btn-primary); color: var(--btn-primary-fg);
  border: 1px solid transparent; padding: 10px 20px; border-radius: 999px; font-size: 14px;
}
.btn-solid.sm { padding: 8px 16px; font-size: 13px; }
.btn-solid:hover { background: var(--matcha-deep); transform: translateY(-1px); box-shadow: var(--shadow-lift); }
.btn-ghost {
  background: var(--surface); color: var(--ink);
  border: 1px solid var(--border-strong); padding: 9px 17px; border-radius: 999px; font-size: 13.5px;
}
.btn-ghost:hover { background: var(--surface-2); border-color: var(--matcha-border); color: var(--matcha); }
.chip-btn {
  background: var(--surface); color: var(--ink-2);
  border: 1px solid var(--border-strong); padding: 6px 14px; border-radius: 999px; font-size: 12.5px;
}
.chip-btn:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.chip-btn.primary-soft { background: var(--matcha-soft); color: var(--matcha); border-color: transparent; }
.chip-btn.primary-soft:hover { background: var(--matcha); color: var(--on-accent); }
.chip-btn.accent-soft { background: var(--coral-soft); color: var(--coral); border-color: transparent; }
.chip-btn.accent-soft:hover { background: var(--coral); color: var(--on-coral); border-color: transparent; }
.chip-btn[aria-expanded="true"] { background: var(--matcha-soft); color: var(--matcha); border-color: var(--matcha-border); }
.copy-pill {
  background: var(--surface-2); color: var(--ink-2);
  border: 1px solid transparent; padding: 6px 13px; border-radius: 999px; font-size: 12.5px;
}
.copy-pill:hover { background: var(--matcha-soft); color: var(--matcha); }
.inline-link {
  color: var(--matcha); font-weight: 600; font-size: 13px;
  text-decoration: none; text-underline-offset: 3px;
}
.inline-link:hover { text-decoration: underline; }

/* ---------- Overview Page: Pure-White Airbnb Hero + Joyful Pastel Gate Chapters ---------- */
.ov-hero {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 24px;
  padding: 32px 36px;
  box-shadow: var(--shadow-card);
  display: grid; gap: 36px;
  max-width: 100%; min-width: 0;
}
.ov-hero.has-cover {
  grid-template-columns: minmax(0, 1.04fr) minmax(min(360px, 100%), 0.96fr);
  align-items: center;
}
.ov-hero-body { min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
.ov-telemetry {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-family: var(--mono); font-size: 12.5px; font-weight: 600;
  color: var(--matcha); font-variant-numeric: tabular-nums;
  margin-top: 14px;
}
.tel-sep { color: var(--border-strong); }
.tel-budget {
  background: var(--price-soft); color: var(--price);
  padding: 3px 10px; border-radius: 999px;
}
.ov-route-line {
  display: flex; align-items: center; gap: 8px; margin-top: 14px;
  padding-top: 13px; border-top: 1px solid var(--hairline);
  font-size: 13.5px; font-weight: 500; color: var(--ink-2);
  min-width: 0; overflow-wrap: anywhere;
}
.ov-route-line .ic { color: var(--matcha); }
.ov-actions {
  display: flex; flex-wrap: wrap; gap: 10px; margin-top: 20px;
}
/* Joyful Coral Rose primary hero CTA */
.ov-hero .btn-solid {
  background: var(--coral); color: var(--on-coral);
  box-shadow: var(--shadow-lift);
}
.ov-hero .btn-solid:hover { background: var(--coral-hover); color: var(--on-coral); }
.ov-cover {
  border-radius: 18px; overflow: hidden;
  box-shadow: var(--shadow-lift);
  background: var(--surface-2);
}
.ov-cover img {
  width: 100%; height: auto; aspect-ratio: 16 / 10;
  object-fit: cover; display: block;
}

/* Cheerful Day Chapter Cards (Alternating Matcha Mint & Coral Blush) */
.folio-grid {
  list-style: none;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-columns: repeat(auto-fit, minmax(min(360px, 100%), 1fr));
  gap: 16px;
  max-width: 100%; min-width: 0;
}
@media (min-width: 820px) {
  .folio-grid.cols-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.folio-grid > li { min-width: 0; max-width: 100%; }
.folio-card {
  display: flex; align-items: center; gap: 18px;
  width: 100%; max-width: 100%; min-width: 0; overflow: hidden;
  padding: 20px 22px;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); text-decoration: none; color: inherit;
  box-shadow: var(--shadow-card);
  transition: border-color 180ms var(--ease), transform 180ms var(--ease), box-shadow 180ms var(--ease);
}
.folio-card:hover {
  border-color: var(--matcha-border);
  transform: translateY(-2px);
  box-shadow: var(--shadow-lift);
}
.folio-num {
  width: 54px; height: 54px; border-radius: 16px; flex: none;
  background: var(--matcha-soft); color: var(--matcha);
  font-family: var(--display); font-size: 26px; font-weight: 700; line-height: 1;
  font-variant-numeric: tabular-nums;
  display: grid; place-items: center;
  transition: background-color 180ms var(--ease), color 180ms var(--ease);
}
.folio-grid li:nth-child(even) .folio-num {
  background: var(--coral-soft); color: var(--coral);
}
.folio-card:hover .folio-num { background: var(--matcha); color: var(--on-accent); }
.folio-grid li:nth-child(even) .folio-card:hover .folio-num { background: var(--coral); color: var(--on-coral); }
.folio-main { flex: 1; min-width: 0; max-width: 100%; overflow: hidden; }
.folio-main strong {
  display: block; font-family: var(--display); font-size: 17.5px; font-weight: 700;
  color: var(--ink); line-height: 1.32; overflow-wrap: anywhere;
}
.folio-sub {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; white-space: normal; overflow-wrap: anywhere;
  font-size: 13px; color: var(--ink-2); margin-top: 3px; line-height: 1.48;
}
.folio-meta {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-family: var(--mono); font-size: 12px; color: var(--muted);
  font-variant-numeric: tabular-nums; margin-top: 6px;
}
.folio-arrow { color: var(--muted); flex: none; }

/* Gentle Single-Line Pre-Trip Notice Drawer */
.notice-fold {
  margin-top: 18px;
  background: var(--surface);
  border: 1px solid var(--coral-border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-card);
  overflow: hidden;
}
.notice-summary {
  list-style: none; cursor: pointer; user-select: none;
  padding: 13px 18px;
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  transition: background-color 160ms var(--ease);
}
.notice-summary::-webkit-details-marker { display: none; }
.notice-summary:hover { background: var(--coral-soft); }
.notice-badge {
  display: inline-flex; align-items: center; gap: 6px;
  color: var(--coral); font-size: 13.5px; font-weight: 700; flex: none;
}
.notice-scopes {
  flex: 1; min-width: 0; font-size: 13px; color: var(--ink-2);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.notice-chev {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 12.5px; font-weight: 600; color: var(--coral); flex: none;
}
.notice-fold[open] .fold-chev { transform: rotate(180deg); }
.notice-body {
  border-top: 1px solid var(--coral-border);
  background: var(--coral-soft);
  padding: 14px 20px 16px;
}
.notice-body ul {
  padding-left: 18px; font-size: 13.5px; color: var(--ink-2);
  display: flex; flex-direction: column; gap: 8px; line-height: 1.62;
}
.notice-body li strong { color: var(--ink); }
.notice-body li span { margin-left: 6px; color: var(--muted); }

.map-inner { padding: 14px; }
.map-inner svg { display: block; width: 100%; height: auto; }

/* Structured Prose */
.sp-stack { display: flex; flex-direction: column; gap: 10px; }
.sp-lead { font-size: 14.5px; color: var(--ink-2); line-height: 1.66; text-wrap: pretty; }
.sp-lead.compact { font-size: 13.5px; }
.sp-row {
  display: flex; flex-direction: column; gap: 5px;
  padding: 11px 0; border-bottom: 1px solid var(--hairline);
}
.sp-row:last-child { border-bottom: 0; padding-bottom: 4px; }
.sp-row.sp-tip { flex-direction: column; align-items: flex-start; gap: 5px; }
.sp-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sp-badge {
  color: #FFFFFF; font-family: var(--mono); font-size: 12px; font-weight: 700;
  padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.sp-meta { font-size: 13px; font-weight: 600; color: var(--ink); }
.sp-pill {
  font-size: 12px; font-weight: 700; color: var(--matcha);
  background: var(--matcha-soft); padding: 3px 10px; border-radius: 999px; white-space: nowrap;
}
.sp-body { font-size: 13.5px; line-height: 1.62; color: var(--ink-2); text-wrap: pretty; }

.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(310px, 100%), 1fr)); gap: 14px; }
.info-card { padding: 20px 22px; display: flex; flex-direction: column; gap: 8px; }
.info-meta {
  display: flex; align-items: center; gap: 7px; flex-wrap: wrap;
  font-size: 12.5px; color: var(--muted); font-weight: 600;
}
.info-meta em { font-style: normal; margin-left: auto; color: var(--muted); }
.info-card h3 { font-size: 16px; font-weight: 700; color: var(--ink); line-height: 1.38; }
.info-card p { font-size: 13.5px; color: var(--ink-2); line-height: 1.64; text-wrap: pretty; }
.meta-chip {
  display: inline-block; align-self: flex-start;
  font-family: var(--mono); font-size: 12.5px; font-weight: 600;
  color: var(--price); background: var(--price-soft);
  padding: 4px 11px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.act-by { color: var(--coral) !important; font-weight: 600; }
.clean-ul { padding-left: 18px; display: flex; flex-direction: column; gap: 7px; font-size: 13.5px; color: var(--ink-2); }
.card-foot-acts { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 6px; }

/* ---------- Daily Page: Airy Two-Column Layout (Desktop) + Screen-1 Stream (Mobile) ---------- */
.day-head { margin-bottom: 20px; }
.day-head-row {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; flex-wrap: wrap;
}
.day-head-row h1 { flex: 1; min-width: min(260px, 100%); }
.day-head-meta {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  margin-top: 8px; font-size: 13px; color: var(--muted); font-weight: 600;
}
.day-date-txt { font-family: var(--mono); font-size: 13px; color: var(--matcha); font-weight: 600; font-variant-numeric: tabular-nums; }
.day-stay-txt { display: inline-flex; align-items: center; gap: 5px; color: var(--ink-2); font-weight: 500; }
.day-map-link {
  flex: none; display: inline-flex; align-items: center; gap: 6px;
  color: var(--matcha); text-decoration: none; font-size: 12.5px; font-weight: 600;
  padding: 7px 14px; border-radius: 999px;
  background: var(--surface); border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-card);
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease);
}
.day-map-link:hover { background: var(--matcha-soft); border-color: var(--matcha-border); }

.day-cockpit {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 30px;
  align-items: start;
}
.day-main-col { grid-column: 1; grid-row: 1; min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.day-side-rail {
  grid-column: 2; grid-row: 1;
  position: sticky; top: 96px;
  display: flex; flex-direction: column; gap: 16px;
}

/* SIGNATURE MOVE: Breezy Matcha-Emerald Live Vacation Next-Up Card */
.next-up-bar {
  background: var(--next-grad);
  color: #FFFFFF;
  border-radius: var(--radius-lg);
  padding: 20px 20px;
  display: flex; flex-direction: column; gap: 15px;
  box-shadow: var(--shadow-next);
}
.nu-left { display: flex; align-items: center; gap: 13px; min-width: 0; }
.nu-glyph {
  width: 42px; height: 42px; border-radius: 50%; flex: none;
  background: rgba(255, 255, 255, 0.22); color: #FFFFFF;
  display: grid; place-items: center;
}
.nu-text { min-width: 0; flex: 1; }
.nu-text small {
  display: block; font-family: var(--mono); font-size: 12px;
  color: rgba(255, 255, 255, 0.92); font-weight: 600; font-variant-numeric: tabular-nums;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.nu-text strong {
  display: block; margin-top: 2px;
  font-family: var(--display); font-size: 17px; font-weight: 700; color: #FFFFFF;
  line-height: 1.32; overflow: hidden; text-overflow: ellipsis;
}
.nu-acts { display: flex; align-items: center; gap: 8px; flex: none; }
.nu-nav-btn {
  flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  background: #FFFFFF; color: var(--matcha-deep);
  text-decoration: none; font-size: 13.5px; font-weight: 700;
  padding: 10px 16px; border-radius: 999px;
  transition: transform 160ms var(--ease), box-shadow 160ms var(--ease);
}
.nu-nav-btn:hover { transform: translateY(-1px); box-shadow: 0 6px 16px rgba(0, 0, 0, 0.12); }
.nu-jump-btn {
  border: 1px solid rgba(255, 255, 255, 0.42); background: rgba(255, 255, 255, 0.14); color: #FFFFFF;
  font-family: var(--sans); font-size: 13px; font-weight: 600;
  padding: 9px 15px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease);
}
.nu-jump-btn:hover { background: rgba(255, 255, 255, 0.26); }
.next-up-bar.all-done { background: var(--next-done-grad); }
.next-up-bar.all-done .nu-nav-btn { display: none; }

/* Soft Day Strategy Brief in Side Rail */
.hero-summary-fold {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-card); overflow: hidden;
}
.hero-summary-fold summary {
  list-style: none; cursor: pointer; font-size: 13.5px; font-weight: 600;
  color: var(--ink); display: flex; align-items: center; gap: 8px;
  padding: 14px 18px; user-select: none;
  transition: background-color 160ms var(--ease);
}
.hero-summary-fold summary:hover { background: var(--surface-hover); }
.hero-summary-fold summary::-webkit-details-marker { display: none; }
.hero-summary-fold summary .fold-chev { margin-left: auto; color: var(--muted); }
.hero-summary-fold[open] .fold-chev { transform: rotate(180deg); }
.fold-chev { transition: transform 180ms var(--ease); }
.hero-sum-body {
  border-top: 1px solid var(--hairline);
  padding: 6px 18px 14px;
}

/* Progress & Control Strip above Timeline */
.day-jump-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
  padding-bottom: 12px; border-bottom: 1px solid var(--hairline);
}
.day-prog-meta { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 170px; }
.day-prog-txt {
  font-family: var(--mono); font-size: 12.5px; font-weight: 600;
  color: var(--ink-2); white-space: nowrap; font-variant-numeric: tabular-nums;
}
.day-prog-track {
  flex: 1; max-width: 190px; height: 6px;
  background: var(--surface-2); border-radius: 999px; overflow: hidden;
}
.day-prog-fill {
  height: 100%; width: 100%; background: var(--matcha); border-radius: 999px;
  transform-origin: left center; transform: scaleX(0);
  transition: transform 260ms var(--ease);
}
.day-bar-acts { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }

/* Collapsible Hand-Drawn Map Preview Card */
.poster-stage {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-card); overflow: hidden;
}
.map-preview-bar {
  display: flex; flex-direction: column; gap: 11px; padding: 14px 16px 16px;
}
.mp-preview-trigger {
  width: 100%; border: 0; background: transparent; padding: 0; cursor: pointer;
  display: flex; flex-direction: column; gap: 10px; text-align: left; color: inherit;
}
.mp-thumb-wrap {
  width: 100%; aspect-ratio: 16 / 10; border-radius: var(--radius-sm);
  overflow: hidden; background: var(--surface-2); border: 1px solid var(--hairline);
  display: block;
}
.mp-thumb {
  width: 100%; height: 100%; object-fit: cover; display: block;
  transition: transform 240ms var(--ease);
}
.mp-preview-trigger:hover .mp-thumb { transform: scale(1.025); }
.mp-info { display: block; min-width: 0; }
.mp-info strong { display: block; font-size: 14.5px; font-weight: 700; color: var(--ink); }
.mp-info small {
  display: block; margin-top: 2px; font-size: 12.5px; color: var(--muted); line-height: 1.45;
}
.mp-btns { display: flex; align-items: center; gap: 8px; }
.mp-btns .chip-btn { flex: 1; }
.poster-stage.is-collapsed .poster-collapsible { display: none; }
.poster-stage:not(.is-collapsed) .poster-expand-toggle .ic { transform: rotate(180deg); }
.poster-collapsible { border-top: 1px solid var(--hairline); }

.poster-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 10px 14px; border-bottom: 1px solid var(--hairline); flex-wrap: wrap;
}
.poster-ver-switch { display: inline-flex; background: var(--surface-2); border-radius: 999px; padding: 3px; gap: 2px; }
.pv-btn {
  border: 0; background: transparent; color: var(--ink-2);
  font-size: 12px; font-weight: 600; padding: 5px 12px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.pv-btn:hover { color: var(--ink); background: var(--surface-hover); }
.pv-btn.active { background: var(--surface); color: var(--matcha); box-shadow: var(--shadow-card); }
.poster-acts { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.p-btn {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-size: 12px; font-weight: 600; padding: 6px 12px; border-radius: 999px;
  cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 5px;
  transition: border-color 160ms var(--ease), color 160ms var(--ease), background-color 160ms var(--ease);
}
.p-btn:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.p-btn.p-save { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.p-btn.p-save:hover { background: var(--matcha-deep); color: var(--on-accent); border-color: transparent; }
.sheet-switch { display: flex; gap: 6px; padding: 10px 14px 0; }
.sh-btn {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-size: 12px; font-weight: 600; padding: 5px 12px; border-radius: 999px; cursor: pointer;
  transition: border-color 160ms var(--ease), color 160ms var(--ease), background-color 160ms var(--ease);
}
.sh-btn:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.sh-btn.active { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.poster-body { padding: 12px 14px 14px; }
.poster-canvas { position: relative; border-radius: var(--radius-sm); overflow: hidden; background: var(--surface-2); }
.poster-canvas.map-focus { aspect-ratio: 1280 / 1148; }
.poster-inner { position: relative; width: 100%; }
.poster-inner img { display: block; width: 100%; height: auto; user-select: none; }
.hit-svg { position: absolute; inset: 0; width: 100%; height: 100%; cursor: pointer; }
.hit-svg .hit-shape { fill: transparent; stroke: transparent; stroke-width: 32; vector-effect: non-scaling-stroke; transition: fill 140ms ease; }
.hit-svg .hit-shape:hover { fill: rgba(25, 135, 97, 0.22); }
.poster-focus-hint {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  margin-top: 10px; padding: 10px 12px; background: var(--surface-2);
  border-radius: var(--radius-sm); font-size: 12.5px; color: var(--ink-2);
}
.hint-expand-btn { border: 0; background: transparent; color: var(--matcha); font-size: 12.5px; font-weight: 700; cursor: pointer; text-underline-offset: 3px; }
.hint-expand-btn:hover { text-decoration: underline; }
.poster-legs { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.leg-chip {
  border: 1px solid var(--border); background: var(--surface); color: var(--ink-2);
  border-radius: 999px; padding: 5px 11px; font-family: var(--mono);
  font-size: 12px; font-weight: 500; cursor: pointer; font-variant-numeric: tabular-nums;
}
.leg-chip:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.leg-chip.has-dl { background: var(--coral-soft); border-color: transparent; color: var(--coral); }
.map-fallback-fold { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-md); overflow: hidden; }
.map-fallback-fold summary { list-style: none; padding: 12px 16px; font-size: 13.5px; font-weight: 600; display: flex; align-items: center; gap: 8px; cursor: pointer; }
.map-fallback-fold summary::-webkit-details-marker { display: none; }

/* ---------- Gentle Holiday Timeline Spine + Auto-Collapse Done Items ---------- */
.timeline {
  list-style: none; position: relative;
  display: flex; flex-direction: column; gap: 14px;
  min-width: 0; width: 100%; max-width: 100%;
}
.timeline::before {
  content: ""; position: absolute;
  left: 42px; top: 30px; bottom: 30px; width: 2px;
  background: var(--spine); z-index: 0;
  pointer-events: none;
}
.tl-item {
  position: relative; z-index: 1;
  min-width: 0; width: 100%; max-width: 100%;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-card);
  transition: opacity 200ms var(--ease), border-color 180ms var(--ease), background-color 180ms var(--ease), box-shadow 180ms var(--ease);
}
.tl-item:hover { box-shadow: var(--shadow-lift); }
.tl-item.optional { border-style: dashed; border-color: var(--opt-border); }
.tl-item.meal-card {
  border-color: var(--coral-border);
  background: linear-gradient(180deg, var(--meal-soft) 0%, var(--surface) 76px);
}
.tl-item.meal-card.has-choice {
  border-color: var(--done-border);
  background: linear-gradient(180deg, var(--done-soft) 0%, var(--surface) 72px);
}
.tl-card-main { display: grid; grid-template-columns: 62px minmax(0, 1fr); gap: 16px; padding: 18px 20px; }

/* Completed State -> Soft Mint-Tinted Single-Line Row */
.done-compact-bar {
  display: none; align-items: center; gap: 10px; padding: 10px 16px;
  min-width: 0; max-width: 100%; overflow: hidden;
  color: var(--muted); font-size: 13px; cursor: pointer;
}
.tl-item.visited { background: var(--surface-2); border-color: transparent; box-shadow: none; }
.tl-item.visited .done-compact-bar { display: flex; }
.tl-item.visited:not(.peek-open) .tl-card-main { display: none; }
.tl-item.visited.peek-open .tl-card-main { border-top: 1px solid var(--hairline); opacity: 0.85; }
.tl-item.grouped-hidden { display: none !important; }
.dc-check {
  width: 22px; height: 22px; border-radius: 50%; flex: none;
  background: var(--done); color: var(--on-accent);
  display: grid; place-items: center;
}
.dc-time { font-family: var(--mono); font-size: 12.5px; font-weight: 500; font-variant-numeric: tabular-nums; flex: none; }
.dc-num { font-family: var(--mono); font-size: 12px; font-weight: 600; color: var(--muted); font-variant-numeric: tabular-nums; flex: none; }
.dc-num.meal-tag { font-family: var(--sans); color: var(--meal); }
.dc-name {
  flex: 1; min-width: 0; font-size: 13.5px; font-weight: 600; color: var(--muted);
  text-decoration: line-through; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.dc-acts { display: flex; align-items: center; gap: 6px; flex: none; }
.dc-btn {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-size: 12px; font-weight: 600; padding: 4px 11px; border-radius: 999px; cursor: pointer;
}
.dc-btn:hover { color: var(--matcha); border-color: var(--matcha-border); }
.dc-undo:hover { color: var(--coral); border-color: var(--coral-border); }

/* Consecutive Done Group Drawer Row */
.done-group-bar { position: relative; z-index: 1; list-style: none; }
.done-group-btn {
  width: 100%; text-align: left; font-family: var(--sans);
  background: var(--surface-2); border: 1px solid var(--matcha-border);
  border-radius: var(--radius-md); padding: 11px 16px;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  cursor: pointer; color: var(--muted); font-size: 13px;
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease);
}
.done-group-btn:hover { background: var(--surface); border-color: var(--matcha); color: var(--ink); }
.dgb-left { flex: 1; display: flex; align-items: center; gap: 10px; min-width: 0; }
.dgb-badge {
  flex: none; display: inline-flex; align-items: center; gap: 4px;
  background: var(--matcha-soft); color: var(--matcha);
  font-size: 12px; font-weight: 700; padding: 3px 11px; border-radius: 999px;
  font-variant-numeric: tabular-nums;
}
.dgb-range { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 13px; font-weight: 500; }
.dgb-toggle { flex: none; display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; font-weight: 600; color: var(--matcha); }
.done-group-bar[data-expanded="true"] .dgb-toggle .ic { transform: rotate(180deg); }

/* Cheerful Stop Waypoints & Card Internals */
.stop-rail { display: flex; flex-direction: column; align-items: center; gap: 7px; text-align: center; }
.stop-dot {
  width: 36px; height: 36px; border-radius: 50%;
  background: var(--matcha); color: var(--on-accent);
  font-family: var(--mono); font-size: 13.5px; font-weight: 700;
  display: grid; place-items: center; font-variant-numeric: tabular-nums;
  box-shadow: 0 0 0 4px var(--surface);
}
.tl-item.optional .stop-dot {
  background: var(--opt-soft); color: var(--opt); border: 1.5px dashed var(--opt);
}
.stop-dot.meal-dot { background: var(--coral) !important; color: var(--on-coral) !important; }
.meal-card.has-choice .stop-dot.meal-dot { background: var(--matcha) !important; color: var(--on-accent) !important; }
.stop-time b {
  display: block; font-family: var(--mono); font-size: 13px; font-weight: 600;
  color: var(--ink); font-variant-numeric: tabular-nums;
}
.stop-time small {
  display: block; font-family: var(--mono); font-size: 12px;
  color: var(--muted); font-variant-numeric: tabular-nums;
}
.stop-content { min-width: 0; }
.stop-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.stop-title-col { flex: 1; min-width: 180px; }
.stop-top h3 {
  font-family: var(--display); font-size: 17.5px; font-weight: 700; color: var(--ink);
  line-height: 1.32; letter-spacing: -0.01em;
}
.stop-sub { font-size: 13.5px; color: var(--ink-2); margin-top: 3px; line-height: 1.5; }
.local-sub {
  display: flex; align-items: baseline; gap: 7px; flex-wrap: wrap;
  font-size: 13px; color: var(--muted); margin-top: 5px; line-height: 1.45;
}
.local-sub b { font-weight: 600; color: var(--ink-2); }
.loc-tag {
  font-size: 12px; font-weight: 600; color: var(--muted);
  white-space: nowrap; flex: none;
}
.stop-top-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.status-pill {
  font-size: 12px; font-weight: 600; color: var(--ink-2);
  background: var(--surface-2); padding: 4px 11px; border-radius: 999px;
}
.pill-opt {
  font-size: 12px; font-weight: 600; color: var(--opt);
  background: var(--opt-soft); padding: 4px 11px; border-radius: 999px;
}
.stop-done-btn {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-family: var(--sans); font-size: 12.5px; font-weight: 600;
  padding: 5px 13px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease), color 160ms var(--ease);
}
.stop-done-btn:hover { border-color: var(--done); color: var(--done); background: var(--done-soft); }
.tl-item.visited .stop-done-btn { background: var(--done); border-color: var(--done); color: var(--on-accent); }

.opt-note-bar {
  margin-top: 10px; background: var(--opt-soft); color: var(--opt);
  font-size: 13px; line-height: 1.55; padding: 9px 13px; border-radius: var(--radius-sm);
}
.deadline-bar {
  margin-top: 10px; background: var(--coral-soft); color: var(--danger);
  font-size: 13px; font-weight: 600; padding: 9px 13px; border-radius: var(--radius-sm);
  display: flex; align-items: flex-start; gap: 8px; line-height: 1.52;
}
.deadline-bar .ic { margin-top: 3px; }

.nav-pills { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; align-items: center; }
.nav-pills a {
  font-size: 13px; font-weight: 600; color: var(--ink-2); text-decoration: none;
  background: var(--surface-2); padding: 7px 14px; border-radius: 999px;
  display: inline-flex; align-items: center; gap: 6px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease), transform 160ms var(--ease);
}
.nav-pills a:hover { background: var(--matcha-soft); color: var(--matcha); }
.nav-pills a.nav-primary {
  background: var(--matcha); color: var(--on-accent);
  padding: 8px 16px; border-radius: 999px; font-weight: 700;
}
.nav-pills a.nav-primary:hover { background: var(--matcha-deep); color: var(--on-accent); transform: translateY(-1px); }
.nav-pills.nav-sec { margin-top: 10px; }
.nav-pills.nav-sec a { font-size: 12.5px; padding: 5px 12px; }

.transit-strip {
  margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--hairline);
  font-size: 13px; color: var(--ink-2); display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap;
}
.strip-tag {
  flex: none; font-size: 12px; font-weight: 700; color: var(--matcha);
  background: var(--matcha-soft); padding: 2px 9px; border-radius: 999px;
}
.transit-txt { flex: 1; min-width: 160px; }

.stop-more { margin-top: 10px; border-top: 1px solid var(--hairline); padding-top: 10px; }
.stop-more summary {
  list-style: none; cursor: pointer; font-size: 13px; font-weight: 600; color: var(--matcha);
  display: inline-flex; align-items: center; gap: 5px; user-select: none;
}
.stop-more summary::-webkit-details-marker { display: none; }
.sum-chev { transition: transform 160ms var(--ease); }
.stop-more[open] .sum-chev { transform: rotate(90deg); }
.action-p {
  font-size: 14px; color: var(--ink-2); margin-top: 8px;
  line-height: 1.66; white-space: pre-line; text-wrap: pretty; max-width: 66ch;
}

/* ---------- Integrated Meal Card (Joyful Coral Blush Compare -> Calm Matcha Locked) ---------- */
.meal-count-hint {
  display: inline-block; font-size: 12px; font-weight: 700;
  color: var(--coral); background: var(--coral-soft);
  padding: 2px 10px; border-radius: 999px; margin-left: 7px; vertical-align: 1px;
}
.meal-card.has-choice .meal-count-hint { color: var(--matcha); background: var(--matcha-soft); }
.meal-swap-btn {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-family: var(--sans); font-size: 12.5px; font-weight: 600;
  padding: 5px 13px; border-radius: 999px; cursor: pointer;
}
.meal-swap-btn:hover { color: var(--coral); border-color: var(--coral-border); background: var(--coral-soft); }

.meal-picks-list {
  margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--hairline);
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px;
}
.meal-card.has-choice:not(.showing-alts) .meal-picks-list { grid-template-columns: minmax(0, 1fr); padding-top: 10px; }
.meal-pick-row {
  min-width: 0;
  background: var(--surface-2); border: 0;
  border-radius: 12px; padding: 13px 15px;
  display: flex; flex-direction: column;
  transition: opacity 180ms var(--ease), background-color 180ms var(--ease);
}
.meal-pick-row.is-chosen { background: var(--matcha-soft); }
.meal-card.has-choice:not(.showing-alts) .meal-pick-row.is-chosen {
  background: transparent; border-radius: 0; padding: 4px 0 2px;
}
.meal-card.has-choice:not(.showing-alts) .meal-pick-row:not(.is-chosen) { display: none; }
.meal-card.has-choice.showing-alts .meal-pick-row:not(.is-chosen) { opacity: 0.86; }
.mp-row-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; flex-wrap: wrap; }
.mp-row-title { flex: 1; min-width: 150px; }
.mp-name-line { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.mp-name-line strong { font-size: 15px; font-weight: 700; color: var(--ink); line-height: 1.35; }
.mp-chosen-badge {
  display: none; align-items: center; gap: 4px;
  font-size: 12px; font-weight: 700; color: var(--matcha); background: var(--matcha-soft);
  padding: 2px 10px; border-radius: 999px;
}
.meal-pick-row.is-chosen .mp-chosen-badge { display: inline-flex; }
.mp-local {
  display: flex; align-items: baseline; gap: 6px; font-size: 12.5px; color: var(--muted);
  margin-top: 4px;
}
.meal-pick-btn {
  border: 1px solid var(--coral-border); background: var(--coral-soft); color: var(--coral);
  font-family: var(--sans); font-size: 12.5px; font-weight: 700;
  padding: 5px 14px; border-radius: 999px; cursor: pointer; white-space: nowrap;
  transition: background-color 160ms var(--ease), color 160ms var(--ease), border-color 160ms var(--ease);
}
.meal-pick-btn:hover { background: var(--coral); color: var(--on-coral); border-color: var(--coral); }
.meal-pick-row.is-chosen .meal-pick-btn {
  background: transparent; color: var(--muted); border-color: var(--border-strong); font-weight: 600;
}
.meal-pick-row.is-chosen .meal-pick-btn:hover { color: var(--ink); background: var(--surface-2); }
.mp-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.mp-price {
  font-family: var(--mono); font-size: 12px; font-weight: 600;
  color: var(--price); background: var(--price-soft);
  padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.mp-tag {
  font-family: var(--mono); font-size: 12px; font-weight: 500;
  color: var(--ink-2); background: var(--surface);
  padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.mp-pay {
  font-size: 12px; font-weight: 600; color: var(--coral); background: var(--coral-soft);
  padding: 3px 10px; border-radius: 999px;
}
.mp-spec { font-size: 13px; font-weight: 600; color: var(--ink); margin-top: 8px; }
.mp-note { font-size: 13px; color: var(--ink-2); margin-top: 4px; line-height: 1.55; text-wrap: pretty; }
.mp-row-foot { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: auto; padding-top: 10px; }
.mp-nav-link {
  display: inline-flex; align-items: center; gap: 5px; text-decoration: none;
  font-size: 12.5px; font-weight: 600; color: var(--matcha); background: var(--matcha-soft);
  padding: 6px 13px; border-radius: 999px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.mp-nav-link:hover { background: var(--matcha); color: var(--on-accent); }
.meal-pick-row.is-chosen .mp-nav-link { background: var(--matcha); color: var(--on-accent); }
.meal-pick-row.is-chosen .mp-nav-link:hover { background: var(--matcha-deep); color: var(--on-accent); }

/* ---------- End-of-Trip Take-Home Visual Shelf (Direct on Mist Ground — Zero Nested Cards) ---------- */
.takehome-recap {
  margin-top: 12px; padding: 22px 0 4px;
  border-top: 1px solid var(--hairline);
  background: transparent; border-radius: 0; box-shadow: none;
}
.th-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 16px; }
.th-head h2 { font-family: var(--display); font-size: 20px; font-weight: 700; color: var(--ink); }
.th-head p { font-size: 13.5px; color: var(--ink-2); margin-top: 4px; }
.th-head .btn-solid { background: var(--coral); color: var(--on-coral); }
.th-head .btn-solid:hover { background: var(--coral-hover); color: var(--on-coral); }
.th-shelf { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 13px; }
.th-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 16px;
  box-shadow: var(--shadow-card);
  overflow: hidden; display: flex; flex-direction: column;
  transition: border-color 180ms var(--ease), transform 180ms var(--ease), box-shadow 180ms var(--ease);
}
.th-card:hover { border-color: var(--matcha-border); transform: translateY(-2px); box-shadow: var(--shadow-lift); }
.th-photo {
  position: relative; width: 100%; border: 0; aspect-ratio: 4 / 3; background: #FFFFFF;
  display: flex; align-items: center; justify-content: center; padding: 10px;
  cursor: pointer; border-bottom: 1px solid var(--hairline);
}
.th-photo img { max-width: 100%; max-height: 100%; width: auto; height: auto; object-fit: contain; display: block; transition: transform 200ms var(--ease); }
.th-photo:hover img { transform: scale(1.03); }
.th-noimg { color: var(--muted); cursor: default; }
.th-zoom-hint {
  position: absolute; right: 8px; bottom: 8px;
  width: 28px; height: 28px; border-radius: 999px;
  background: rgba(19, 117, 84, 0.92); color: #FFFFFF;
  display: grid; place-items: center;
}
.th-body { padding: 11px 12px 12px; display: flex; flex-direction: column; gap: 4px; flex: 1; }
.th-body strong {
  font-size: 13.5px; font-weight: 700; color: var(--ink); line-height: 1.38;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.th-cat { font-size: 12px; font-weight: 600; color: var(--matcha); margin-top: 1px; }
.th-meta { margin-top: auto; padding-top: 6px; display: flex; flex-direction: column; gap: 2px; }
.th-price { font-family: var(--mono); font-size: 12.5px; font-weight: 600; color: var(--price); font-variant-numeric: tabular-nums; }
.th-where { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

/* Alternatives & Day Footer */
.fold-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-card); overflow: hidden;
}
.fold-card summary {
  list-style: none; padding: 14px 18px; font-size: 14.5px; font-weight: 700;
  cursor: pointer; color: var(--ink); display: flex; align-items: center; gap: 9px;
}
.fold-card summary::-webkit-details-marker { display: none; }
.fold-card summary .fold-chev { margin-left: auto; color: var(--muted); }
.fold-card[open] summary .fold-chev { transform: rotate(180deg); }
.fold-body { border-top: 1px solid var(--hairline); padding: 16px 18px; display: flex; flex-direction: column; gap: 16px; }
.alt-item { padding-bottom: 16px; border-bottom: 1px solid var(--hairline); display: flex; flex-direction: column; gap: 9px; }
.alt-item:last-child { border-bottom: 0; padding-bottom: 0; }
.alt-item-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.alt-item-head strong { font-size: 14.5px; color: var(--ink); }
.rep-tag { font-size: 12px; color: var(--coral); background: var(--coral-soft); padding: 3px 10px; border-radius: 999px; font-weight: 600; }
.h-alt-route { display: flex; align-items: flex-start; gap: 8px; background: var(--surface-2); border-radius: var(--radius-sm); padding: 10px 12px; }
.h-alt-rlbl { flex: none; font-size: 12px; font-weight: 700; color: var(--matcha); background: var(--matcha-soft); padding: 2px 9px; border-radius: 999px; }
.h-alt-chain { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 7px; }
.h-alt-node { font-size: 12.5px; font-weight: 600; color: var(--ink); background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 3px 9px; }
.h-alt-arr { font-size: 12.5px; color: var(--muted); }
.h-alt-tl { display: flex; flex-direction: column; gap: 6px; }
.h-alt-tl-row { display: flex; align-items: baseline; gap: 9px; flex-wrap: wrap; font-size: 13.5px; }
.h-alt-t {
  flex: none; min-width: 88px; text-align: center; font-family: var(--mono);
  font-size: 12px; font-weight: 600; color: var(--matcha); background: var(--matcha-soft);
  padding: 3px 9px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.h-alt-tl-row small { color: var(--ink-2); font-size: 13px; }
.h-alt-plan { font-size: 13px; color: var(--ink-2); line-height: 1.55; }
.day-foot-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(290px, 100%), 1fr)); gap: 14px; }

/* ---------- Shopping Visual Photo Catalog Page (Gallery-First Above-the-Fold Layout) ---------- */
.page-head { margin-bottom: 14px; }
.page-head-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.shop-head { margin-bottom: 12px; }
.shop-head h1 { font-size: clamp(1.5rem, 2.3vw, 1.95rem); }
.shop-head .lede { font-size: 13.5px; margin-top: 4px; line-height: 1.5; }
.shop-head-tools { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.shop-drawer {
  margin-bottom: 14px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); box-shadow: var(--shadow-card); overflow: hidden;
}
.shop-alerts {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr)); gap: 12px;
  padding: 14px 16px;
}
.shop-alert { border-radius: var(--radius-sm); padding: 12px 14px; font-size: 13px; line-height: 1.58; background: var(--surface-2); }
.shop-alert strong { display: inline-flex; align-items: center; gap: 6px; font-size: 13.5px; margin-bottom: 4px; }
.shop-alert.warn strong { color: var(--coral); }
.shop-alert.carry strong { color: var(--matcha); }
.shop-alert p { color: var(--ink-2); text-wrap: pretty; }

.progress-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); padding: 13px 16px; margin-bottom: 14px; box-shadow: var(--shadow-card);
}
#shop-progress-card { padding: 11px 16px; margin-bottom: 14px; border-radius: var(--radius-md); }
.prog-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 9px; }
#shop-progress-card .prog-top { margin-bottom: 8px; }
.prog-top strong { font-family: var(--mono); font-size: 13px; color: var(--ink); font-variant-numeric: tabular-nums; }
.prog-filters { display: flex; gap: 6px; flex-wrap: wrap; }
.pf-btn {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  font-family: var(--sans); font-size: 12px; font-weight: 600;
  padding: 5px 12px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease), color 160ms var(--ease), border-color 160ms var(--ease);
}
.pf-btn:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.pf-btn.active { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.pf-reset { color: var(--coral); background: var(--coral-soft); border-color: transparent; }
.pf-reset:hover { background: var(--coral); color: var(--on-coral); border-color: transparent; }
.prog-track { width: 100%; height: 5px; background: var(--surface-2); border-radius: 999px; overflow: hidden; }
.prog-bar {
  height: 100%; width: 100%; background: var(--matcha); border-radius: 999px;
  transform-origin: left center; transform: scaleX(0);
  transition: transform 260ms var(--ease);
}
.cat-filter-row { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 9px; padding-top: 9px; border-top: 1px solid var(--hairline); }

.spf-body { padding: 14px 16px 16px; }
.spf-bar { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }
.spf-body img { width: 100%; height: auto; border-radius: var(--radius-sm); display: block; }
.empty-state {
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-md);
  padding: 28px 20px; text-align: center; color: var(--muted); font-size: 14px;
}

.shop-sections-stack { display: flex; flex-direction: column; gap: 22px; }
.shop-section.sec-hidden { display: none; }
.shop-sec-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.shop-sec-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sec-dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.shop-sec-title h2 { font-family: var(--display); font-size: 18px; font-weight: 700; color: var(--ink); }
.shop-sec-title small { font-size: 12.5px; color: var(--muted); }
.shop-sec-right { display: flex; align-items: center; gap: 8px; }
.shop-day-link {
  font-size: 12px; font-weight: 600; color: var(--matcha); text-decoration: none;
  background: var(--matcha-soft); padding: 4px 12px; border-radius: 999px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.shop-day-link:hover { background: var(--matcha); color: var(--on-accent); }
.shop-sec-note { font-size: 12.5px; color: var(--ink-2); margin-bottom: 10px; max-width: 78ch; line-height: 1.5; }

.shop-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.shop-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); overflow: hidden; box-shadow: var(--shadow-card);
  display: flex; flex-direction: column;
  transition: opacity 180ms var(--ease), border-color 180ms var(--ease), transform 180ms var(--ease), box-shadow 180ms var(--ease);
}
.shop-card:hover { border-color: var(--matcha-border); transform: translateY(-2px); box-shadow: var(--shadow-lift); }
.shop-card.done { opacity: 0.56; }
.shop-card.done .sc-title-lbl strong { text-decoration: line-through; color: var(--muted); }
.shop-card.filtered-out { display: none; }
.sc-photo-btn {
  position: relative; width: 100%; height: 176px; overflow: hidden;
  background: #FFFFFF; border: 0; border-bottom: 1px solid var(--hairline);
  padding: 10px 14px; cursor: pointer; display: flex; align-items: center; justify-content: center;
}
.sc-photo-btn img {
  max-width: 100%; max-height: 100%; width: auto; height: 100%;
  object-fit: contain; display: block;
  transition: transform 220ms var(--ease);
}
.sc-photo-btn:hover img { transform: scale(1.03); }
.sc-photo-empty {
  height: 176px; background: var(--surface-2); color: var(--muted);
  display: grid; place-items: center; border-bottom: 1px solid var(--hairline);
}
.sc-zoom-badge {
  position: absolute; right: 10px; bottom: 8px;
  display: inline-flex; align-items: center; gap: 5px;
  background: rgba(19, 117, 84, 0.92); color: #FFFFFF;
  font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 999px;
}
.sc-body { padding: 11px 14px 12px; display: flex; flex-direction: column; gap: 5px; flex: 1; }
.sc-title-row { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.sc-top-meta { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.sc-tag { font-size: 12px; font-weight: 700; padding: 2px 9px; border-radius: 999px; }
.sc-tag.tag-must { background: var(--coral-soft); color: var(--coral); }
.sc-tag.tag-norm { background: var(--surface-2); color: var(--ink-2); }
.sc-airport { font-size: 12px; font-weight: 700; color: var(--matcha); background: var(--matcha-soft); padding: 2px 9px; border-radius: 999px; }
.price-pill {
  flex: none; font-family: var(--mono); font-size: 13px; font-weight: 700;
  color: var(--price); font-variant-numeric: tabular-nums; white-space: nowrap;
}
.sc-title-lbl { cursor: pointer; display: block; min-width: 0; }
.sc-title-lbl strong {
  font-size: 14.5px; font-weight: 700; color: var(--ink); line-height: 1.32;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.sc-where { display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; color: var(--matcha); font-weight: 600; }
.sc-clue {
  font-size: 12px; color: var(--ink-2); background: var(--surface-2);
  padding: 5px 9px; border-radius: 8px; line-height: 1.42;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.shop-item-note {
  font-size: 12px; color: var(--ink-2); line-height: 1.45; text-wrap: pretty;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.sc-foot { margin-top: auto; padding-top: 7px; border-top: 1px solid var(--hairline); display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.sc-chk-pill {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer;
  font-size: 12.5px; font-weight: 600; color: var(--ink);
  background: var(--surface-2); padding: 5px 12px; border-radius: 999px; user-select: none;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.sc-chk-pill:hover { background: var(--matcha-soft); color: var(--matcha); }
.sc-chk-pill:focus-within { outline: 2px solid var(--matcha); outline-offset: 2px; }
.sc-chk-pill input { width: 15px; height: 15px; accent-color: var(--matcha); cursor: pointer; }
.shop-card.done .sc-chk-pill { background: var(--matcha-soft); color: var(--matcha); }

/* ---------- Interactive Map Tab (#map-view) ---------- */
.imap-shell {
  display: grid; grid-template-columns: 360px minmax(0, 1fr); height: calc(100vh - 156px); min-height: 540px;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card); overflow: hidden;
}
.imap-side { display: flex; flex-direction: column; border-right: 1px solid var(--border); background: var(--bg); overflow: hidden; }
.imap-head { padding: 16px 18px 14px; border-bottom: 1px solid var(--border); background: var(--surface); display: flex; flex-direction: column; gap: 10px; }
.imap-head h1, .imap-head h2 { font-family: var(--display); font-size: 18.5px; font-weight: 700; line-height: 1.3; }
.imap-pills { display: flex; gap: 6px; flex-wrap: wrap; }
.imap-pill {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2);
  border-radius: 999px; padding: 5px 12px; font-size: 12.5px; font-weight: 600;
  cursor: pointer; display: inline-flex; align-items: center; gap: 5px;
  transition: border-color 160ms var(--ease), color 160ms var(--ease), background-color 160ms var(--ease);
}
.imap-pill:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.imap-pill.active { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.imap-pill .dot { width: 8px; height: 8px; border-radius: 50%; }
.imap-sub { display: flex; align-items: center; justify-content: space-between; font-size: 12.5px; color: var(--muted); font-variant-numeric: tabular-nums; }
.imap-list {
  flex: 1; overflow-y: auto; overscroll-behavior: contain;
  padding: 12px; display: flex; flex-direction: column; gap: 9px;
}
.im-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 14px; padding: 12px 14px;
  transition: border-color 160ms var(--ease), background-color 160ms var(--ease);
}
.im-card:hover { border-color: var(--matcha-border); background: var(--surface-hover); }
.im-card.selected { border-color: var(--matcha); background: var(--matcha-soft); }
.im-card.optional { border-style: dashed; }
.im-top-btn {
  width: 100%; border: 0; background: transparent; padding: 0; text-align: left;
  display: flex; align-items: center; gap: 9px; cursor: pointer; font-family: var(--sans);
}
.im-num {
  flex: none; width: 24px; height: 24px; border-radius: 50%; color: #FFFFFF;
  font-family: var(--mono); font-size: 12px; font-weight: 700; display: grid; place-items: center;
}
.im-title { flex: 1; min-width: 0; font-size: 13.5px; font-weight: 600; color: var(--ink); overflow-wrap: break-word; }
.im-time { flex: none; font-family: var(--mono); font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.im-nav { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 9px; }
.im-nav a {
  font-size: 12px; font-weight: 600; color: var(--ink-2); text-decoration: none;
  background: var(--surface-2); padding: 5px 11px; border-radius: 999px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.im-nav a:hover { background: var(--matcha-soft); color: var(--matcha); }
.im-nav a.im-go { background: var(--matcha); color: var(--on-accent); }
.im-nav a.im-go:hover { background: var(--matcha-deep); color: var(--on-accent); }
.imap-stage { position: relative; background: #EDF3F0; }
html[data-theme="dark"] .imap-stage { background: #131B18; }
.leaflet-container { font-family: var(--sans); }
#imap-canvas { width: 100%; height: 100%; }
.imap-tiles {
  position: absolute; top: 12px; right: 12px; z-index: 500; display: flex; gap: 3px;
  background: rgba(255, 255, 255, 0.94); backdrop-filter: blur(8px);
  padding: 4px; border-radius: 999px; border: 1px solid rgba(25, 65, 50, 0.12);
}
html[data-theme="dark"] .imap-tiles { background: rgba(23, 32, 29, 0.94); border-color: var(--border-strong); }
.it-btn {
  border: 0; background: transparent; color: #4A5B54; font-size: 12px; font-weight: 600;
  padding: 5px 11px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.it-btn:hover { background: rgba(19, 117, 84, 0.12); color: #137554; }
html[data-theme="dark"] .it-btn { color: var(--ink-2); }
html[data-theme="dark"] .it-btn:hover { background: var(--matcha-soft); color: var(--matcha); }
.it-btn.active { background: #137554; color: #FFFFFF; }
html[data-theme="dark"] .it-btn.active { background: var(--matcha); color: #0D1A15; }
.imap-offline {
  display: none; position: absolute; top: 58px; right: 12px; z-index: 500; max-width: 290px;
  pointer-events: none;
  background: rgba(29, 41, 37, 0.92); color: #FFFFFF; font-size: 12px; padding: 8px 12px; border-radius: var(--radius-sm);
}
html[data-theme="dark"] .imap-offline { background: rgba(15, 21, 19, 0.94); border: 1px solid var(--border-strong); }
.imap-legend {
  position: absolute; left: 12px; bottom: 12px; z-index: 500;
  pointer-events: none;
  background: rgba(255, 255, 255, 0.94); padding: 6px 13px; border-radius: 999px;
  font-size: 12px; color: #4A5B54; border: 1px solid rgba(25, 65, 50, 0.12);
}
html[data-theme="dark"] .imap-legend { background: rgba(23, 32, 29, 0.94); color: var(--ink-2); border-color: var(--border-strong); }
.pin-dot {
  width: 26px; height: 26px; border-radius: 50%; border: 2.5px solid #FFFFFF;
  display: grid; place-items: center; font: 700 12px/1 var(--mono);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.24);
}
.pin-dot.opt { background: #FFFFFF !important; border-style: dashed; }

/* ---------- Prep & Packing Tab ---------- */
.prep-jumps { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.prep-jumps a {
  font-size: 13px; font-weight: 600; color: var(--ink-2); text-decoration: none;
  background: var(--surface); border: 1px solid var(--border-strong);
  padding: 6px 14px; border-radius: 999px;
}
.prep-jumps a:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.prep-jump-tool {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer;
  font-family: var(--sans); font-size: 13px; font-weight: 600; color: var(--matcha);
  background: var(--matcha-soft); border: 1px solid transparent;
  padding: 6px 14px; border-radius: 999px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.prep-jump-tool:hover { background: var(--matcha); color: var(--on-accent); }

/* Destination Quick-Reference Brief & Public Flight Status Strip (#prep only) */
.brief-sec-head {
  display: flex; align-items: center; justify-content: space-between;
  gap: 10px; flex-wrap: wrap; margin-bottom: 14px;
}
.brief-sec-head .sec-h { margin-bottom: 0; }
.brief-stale-badge {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 12.5px; font-weight: 700; line-height: 1.35;
  color: var(--price); background: var(--price-soft);
  padding: 5px 12px; border-radius: 999px;
}
.brief-card { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.brief-sos {
  background: var(--coral-soft); border-radius: 14px; padding: 13px 15px;
  display: flex; flex-direction: column; gap: 9px; min-width: 0;
}
.brief-sos .brief-tile-head { color: var(--coral); }
.brief-tel-row { display: flex; flex-wrap: wrap; gap: 8px; min-width: 0; }
.brief-tel-pill {
  display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
  max-width: 100%; text-decoration: none;
  background: var(--surface); color: var(--ink);
  border: 1px solid var(--coral-border); border-radius: 999px;
  padding: 6px 13px; font-size: 13px; font-weight: 600;
  transition: background-color 160ms var(--ease), color 160ms var(--ease), border-color 160ms var(--ease);
}
.brief-tel-pill:hover { background: var(--coral); color: var(--on-coral); border-color: transparent; }
.brief-tel-pill:hover b, .brief-tel-pill:hover small { color: inherit; }
.brief-tel-pill.is-embassy { border-color: var(--matcha-border); }
.brief-tel-pill.is-embassy:hover { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.brief-tel-pill b { font-family: var(--mono); font-weight: 700; font-variant-numeric: tabular-nums; color: var(--coral); overflow-wrap: anywhere; }
.brief-tel-pill.is-embassy b { color: var(--matcha); }
.brief-tel-pill small { font-size: 12px; font-weight: 500; color: var(--muted); }
.brief-tel-pill.is-static { cursor: default; }
.brief-tel-pill.is-static:hover { background: var(--surface); color: var(--ink); border-color: var(--coral-border); }
.brief-sos-note { font-size: 13px; color: var(--ink-2); line-height: 1.55; overflow-wrap: anywhere; }
.brief-grid {
  display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px; min-width: 0;
}
.brief-tile {
  background: var(--surface-2); border-radius: 14px; padding: 13px 15px;
  display: flex; flex-direction: column; gap: 6px; min-width: 0;
}
.brief-tile-head {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 13px; font-weight: 700; color: var(--matcha);
}
.brief-tile p { font-size: 13.5px; color: var(--ink-2); line-height: 1.6; overflow-wrap: anywhere; text-wrap: pretty; }
.brief-meta {
  padding-top: 11px; border-top: 1px solid var(--hairline);
  font-size: 12px; color: var(--muted); line-height: 1.55; overflow-wrap: anywhere;
}
.flights-strip { display: flex; flex-direction: column; gap: 0; min-width: 0; }
.flight-row {
  display: flex; align-items: center; justify-content: space-between;
  gap: 12px; flex-wrap: wrap; padding: 12px 0;
  border-bottom: 1px solid var(--hairline); min-width: 0;
}
.flight-row:first-child { padding-top: 2px; }
.flight-row:last-of-type { border-bottom: 0; }
.flt-info { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 240px; }
.flt-title { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; color: var(--matcha); }
.flt-title strong { font-family: var(--mono); font-size: 14.5px; font-weight: 700; color: var(--ink); font-variant-numeric: tabular-nums; }
.flt-status {
  font-family: var(--mono); font-size: 11.5px; font-weight: 700;
  background: var(--matcha-soft); color: var(--matcha);
  padding: 2px 9px; border-radius: 999px;
}
.flt-meta { font-size: 13px; color: var(--ink-2); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.flt-links { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.flights-tip {
  margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--hairline);
  font-size: 12px; color: var(--muted); line-height: 1.55; overflow-wrap: anywhere;
}
.flights-tip code {
  font-family: var(--mono); font-size: 11.5px;
  background: var(--surface-2); color: var(--ink); padding: 1px 6px; border-radius: 6px;
}
.table-card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg); overflow-x: auto; padding: 6px 8px; box-shadow: var(--shadow-card); }
.table-card table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
.table-card th, .table-card td { padding: 12px 16px; border-bottom: 1px solid var(--hairline); text-align: left; }
.table-card tr:last-child td { border-bottom: 0; }
.table-card th { background: var(--surface-2); font-size: 12.5px; color: var(--muted); font-weight: 600; }
.table-card .num { text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; font-weight: 600; white-space: nowrap; color: var(--price); }
.chk-list { overflow: hidden; }
.chk-row {
  display: flex; align-items: flex-start; gap: 12px; padding: 13px 18px;
  cursor: pointer; border-bottom: 1px solid var(--hairline);
  transition: opacity 160ms var(--ease), background-color 160ms var(--ease);
}
.chk-row:hover { background: var(--surface-hover); }
.chk-row:focus-within { outline: 2px solid var(--matcha); outline-offset: -2px; }
.chk-row > div { min-width: 0; flex: 1; overflow-wrap: break-word; }
.chk-row:last-child { border-bottom: 0; }
.chk-row input { margin-top: 3px; width: 17px; height: 17px; flex: none; accent-color: var(--matcha); cursor: pointer; }
.chk-row strong { display: block; font-size: 14px; line-height: 1.45; color: var(--ink); }
.chk-row small { display: block; font-size: 12.5px; color: var(--muted); margin-top: 3px; line-height: 1.5; }
.chk-row.done { opacity: 0.56; }
.chk-row.done strong { text-decoration: line-through; color: var(--muted); }
.chk-row.filtered-out { display: none; }
.prio-tag {
  display: inline-block; font-family: var(--mono); font-size: 12px; font-weight: 700;
  padding: 2px 9px; border-radius: 999px; margin-right: 7px; vertical-align: 1px;
}
.prio-p0 { background: var(--coral-soft); color: var(--coral); }
.prio-p1 { background: var(--matcha-soft); color: var(--matcha); }
.pack-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(310px, 100%), 1fr)); gap: 14px; }
.pack-card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg); overflow: hidden; box-shadow: var(--shadow-card); }
.pack-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 14px 18px; border-bottom: 1px solid var(--hairline); }
.pack-head h3 { font-size: 15px; font-weight: 700; color: var(--ink); }
.pack-stat {
  font-family: var(--mono); font-size: 12px; font-weight: 600;
  color: var(--matcha); background: var(--matcha-soft);
  padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.src-ol { padding-left: 20px; display: flex; flex-direction: column; gap: 8px; font-size: 13.5px; }
.src-ol a { color: var(--matcha); text-decoration: none; font-weight: 600; text-underline-offset: 3px; overflow-wrap: anywhere; }
.src-ol a:hover { text-decoration: underline; }
.src-ol small { color: var(--muted); }

/* ---------- Airy Frosted-White Mobile Dock (Active Soft Coral Pill) & Modals ---------- */
.mobile-bar {
  display: none; position: fixed; left: 0; right: 0; bottom: 0; z-index: 1250;
  background: var(--dock-bg); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
  border-top: 1px solid var(--border);
  padding: 6px max(10px, env(safe-area-inset-right)) calc(6px + env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
  grid-template-columns: repeat(4, 1fr); gap: 5px;
}
.mobile-bar.has-5 { grid-template-columns: repeat(5, 1fr); }
.mobile-bar button {
  border: 0; background: transparent; color: var(--muted);
  font-family: var(--sans); font-size: 12px; font-weight: 600;
  padding: 6px 2px; border-radius: 12px;
  display: flex; flex-direction: column; align-items: center; gap: 3px; cursor: pointer;
  transition: background-color 150ms var(--ease), color 150ms var(--ease);
}
.mobile-bar button:hover { background: var(--surface-2); color: var(--ink); }
.mobile-bar button.active {
  background: var(--coral-soft); color: var(--coral);
}

dialog.app-modal {
  margin: auto; border: 1px solid var(--border); border-radius: 24px; padding: 0;
  background: var(--surface); color: var(--ink); box-shadow: var(--shadow-overlay);
  overflow: hidden; overscroll-behavior: contain;
}
dialog.app-modal::backdrop { background: rgba(15, 25, 22, 0.46); backdrop-filter: blur(6px); }
dialog#leg-modal, dialog#product-lightbox { width: min(540px, calc(100vw - 24px)); max-height: 90vh; }
dialog#product-lightbox[open] { display: flex; flex-direction: column; }
dialog#map-modal, dialog#poster-lightbox { width: min(1000px, 94vw); max-height: 92vh; }
dialog#search-modal { width: min(620px, calc(100vw - 24px)); max-height: 82vh; }

/* Solo 2-in-1 offline drawer: 记一笔 + 汇率退税 (single traveler only) */
dialog#solo-tools-modal { width: min(560px, calc(100vw - 24px)); max-width: calc(100vw - 24px); max-height: 88vh; }
dialog#solo-tools-modal[open] { display: flex; flex-direction: column; }
.solo-tabs {
  flex: none; display: flex; gap: 3px; margin: 12px 18px 0; padding: 3px;
  background: var(--surface-2); border-radius: 999px;
}
.solo-tab {
  flex: 1 1 0; min-width: 0; border: 0; background: transparent; color: var(--ink-2);
  font-family: var(--sans); font-size: 13.5px; font-weight: 600; line-height: 1;
  padding: 9px 12px; border-radius: 999px; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  transition: background-color 160ms var(--ease), color 160ms var(--ease);
}
.solo-tab:hover { color: var(--ink); }
.solo-tab[aria-selected="true"] { background: var(--surface); color: var(--matcha); box-shadow: var(--shadow-card); }
.solo-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; overflow-x: hidden; overscroll-behavior: contain; padding: 14px 18px 20px; }
.solo-panel { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.sl-sum { background: var(--matcha-soft); border-radius: 16px; padding: 13px 15px; display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.sl-sum-top { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; min-width: 0; }
.sl-sum-label { font-size: 12.5px; font-weight: 600; color: var(--ink-2); }
.sl-net { font-family: var(--mono); font-size: 22px; font-weight: 700; color: var(--matcha); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; min-width: 0; }
.sl-sub { font-size: 12.5px; color: var(--ink-2); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.sl-bar { height: 6px; background: var(--surface); border-radius: 999px; overflow: hidden; }
.sl-bar > i { display: block; height: 100%; width: 0; background: var(--matcha); border-radius: 999px; transition: width 200ms var(--ease); }
.sl-bar.over > i { background: var(--coral); }
.sl-form { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.sl-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; min-width: 0; }
.solo-input {
  flex: 1 1 140px; min-width: 0; width: 100%;
  font-family: var(--mono); font-size: 16px; font-weight: 600; line-height: 1.25;
  padding: 9px 13px; border: 1px solid var(--border-strong); border-radius: 12px;
  background: var(--bg); color: var(--ink); font-variant-numeric: tabular-nums;
}
.solo-input.txt { font-family: var(--sans); font-weight: 500; }
.solo-input::placeholder { color: var(--muted); font-weight: 500; }
.solo-input:focus-visible { border-color: var(--matcha); outline: 2px solid var(--matcha); outline-offset: 1px; }
.seg { display: inline-flex; flex: none; max-width: 100%; padding: 3px; gap: 2px; background: var(--surface-2); border-radius: 999px; }
.seg button {
  border: 0; background: transparent; color: var(--ink-2); cursor: pointer; white-space: nowrap;
  font-family: var(--sans); font-size: 12.5px; font-weight: 600; line-height: 1;
  padding: 8px 11px; border-radius: 999px;
}
.seg button[aria-pressed="true"] { background: var(--surface); color: var(--matcha); box-shadow: var(--shadow-card); }
.seg button[data-kind="refund"][aria-pressed="true"] { color: var(--coral); }
.seg button:disabled { cursor: not-allowed; opacity: 0.55; }
.sl-cats-pick, .tip-chips, .sl-breakdown, .sl-io { display: flex; flex-wrap: wrap; gap: 6px; min-width: 0; }
.sl-cat {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2); cursor: pointer;
  font-family: var(--sans); font-size: 12.5px; font-weight: 600; line-height: 1;
  padding: 8px 12px; border-radius: 999px;
  transition: background-color 150ms var(--ease), color 150ms var(--ease), border-color 150ms var(--ease);
}
.sl-cat:hover { border-color: var(--matcha-border); color: var(--matcha); }
.sl-cat[aria-checked="true"], .sl-cat[aria-pressed="true"] { background: var(--matcha); color: var(--on-accent); border-color: transparent; }
.sl-err { font-size: 12.5px; font-weight: 600; color: var(--danger); }
.sl-err:empty { display: none; }
.sl-storage-warn {
  font-size: 12.5px; font-weight: 600; line-height: 1.5; color: var(--coral);
  background: var(--coral-soft); border: 1px solid var(--coral-border);
  border-radius: 12px; padding: 9px 12px;
}
.sl-section-h { font-size: 13.5px; font-weight: 700; color: var(--ink); display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 2px; }
.sl-section-h small { font-family: var(--mono); font-size: 12px; font-weight: 600; color: var(--muted); margin-left: 4px; }
.sl-chip { font-size: 12px; font-weight: 600; color: var(--ink-2); background: var(--surface-2); padding: 4px 10px; border-radius: 999px; font-variant-numeric: tabular-nums; }
.sl-list { list-style: none; display: flex; flex-direction: column; min-width: 0; }
.sl-item {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 10px; align-items: center;
  padding: 10px 0; border-bottom: 1px solid var(--hairline);
}
.sl-item:last-child { border-bottom: 0; }
.sl-item-main { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.sl-item-main strong { font-size: 13.5px; font-weight: 700; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sl-item-main small { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sl-amt { text-align: right; font-family: var(--mono); font-size: 13.5px; font-weight: 700; color: var(--price); font-variant-numeric: tabular-nums; white-space: nowrap; }
.sl-amt small { display: block; font-size: 11.5px; font-weight: 500; color: var(--muted); }
.sl-item.is-refund .sl-amt { color: var(--matcha); }
.sl-item-acts { grid-column: 1 / -1; display: flex; gap: 6px; flex-wrap: wrap; }
.sl-mini {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink-2); cursor: pointer;
  font-family: var(--sans); font-size: 12px; font-weight: 600; line-height: 1;
  padding: 6px 11px; border-radius: 999px;
  transition: background-color 150ms var(--ease), color 150ms var(--ease), border-color 150ms var(--ease);
}
.sl-mini:hover { border-color: var(--matcha-border); color: var(--matcha); background: var(--matcha-soft); }
.sl-mini.danger:hover { border-color: var(--coral-border); color: var(--coral); background: var(--coral-soft); }
.sl-mini:disabled { opacity: 0.5; cursor: default; }
.sl-empty { font-size: 13px; color: var(--muted); padding: 8px 0; }
.fx-rate-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13.5px; font-weight: 600; color: var(--ink); min-width: 0; }
.fx-rate-row .solo-input { flex: 1 1 110px; max-width: 200px; }
.fx-meta { font-size: 12px; color: var(--muted); line-height: 1.5; margin-top: -4px; }
.fx-pair { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 8px; align-items: end; }
.fx-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.fx-field label { font-family: var(--mono); font-size: 12px; font-weight: 600; color: var(--ink-2); }
.fx-swap { color: var(--muted); display: grid; place-items: center; height: 42px; }
.tf-status { font-size: 13px; font-weight: 700; padding: 8px 12px; border-radius: 12px; background: var(--surface-2); color: var(--ink-2); }
.tf-status.met { background: var(--matcha-soft); color: var(--matcha); }
.tf-status.short { background: var(--coral-soft); color: var(--coral); }
.tf-result {
  display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 7px 12px; align-items: baseline;
  background: var(--surface-2); border-radius: 16px; padding: 12px 14px; font-size: 13px;
}
.tf-result dt { color: var(--ink-2); white-space: nowrap; }
.tf-result dd { text-align: right; font-family: var(--mono); font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; min-width: 0; }
.tf-result dd.tf-strong { color: var(--matcha); font-size: 15px; font-weight: 700; }
.tf-rule { font-size: 12px; color: var(--muted); line-height: 1.55; }
.tf-rule:empty { display: none; }
.tip-out { font-family: var(--mono); font-size: 13.5px; font-weight: 600; color: var(--ink); overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.modal-head {
  flex: none;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 15px 20px; border-bottom: 1px solid var(--hairline); background: var(--surface);
}
.modal-head strong, .modal-head span { font-size: 14.5px; font-weight: 700; color: var(--ink); }
.modal-close {
  width: 34px; height: 34px; border: 1px solid var(--border-strong); background: var(--surface-2);
  color: var(--ink-2); border-radius: 50%; cursor: pointer; display: grid; place-items: center;
  transition: color 160ms var(--ease), border-color 160ms var(--ease), background-color 160ms var(--ease);
}
.modal-close:hover { color: var(--coral); border-color: var(--coral-border); background: var(--coral-soft); }
.modal-body { padding: 18px 20px; overflow-y: auto; overscroll-behavior: contain; max-height: calc(86vh - 60px); }
.modal-title { font-family: var(--display); font-size: 20px; font-weight: 700; line-height: 1.3; margin-bottom: 12px; }
.dl-card { background: var(--coral-soft); border-radius: 14px; padding: 12px 15px; margin-bottom: 12px; }
.dl-card strong { font-size: 14.5px; color: var(--coral); display: block; }
.dl-card small { font-size: 12.5px; color: var(--ink-2); display: block; margin-top: 4px; line-height: 1.5; }
.step-list { display: flex; flex-direction: column; gap: 9px; margin: 12px 0; }
.step-card { background: var(--surface-2); border-radius: 12px; padding: 11px 14px; font-size: 13.5px; line-height: 1.58; }
.step-nav {
  display: inline-block; margin-top: 7px; font-size: 12.5px; font-weight: 600;
  color: var(--matcha); text-decoration: none; background: var(--surface);
  border: 1px solid var(--border-strong); padding: 5px 12px; border-radius: 999px;
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease);
}
.step-nav:hover { background: var(--matcha-soft); border-color: var(--matcha-border); }
.modal-acts { display: flex; flex-wrap: wrap; gap: 9px; margin-top: 12px; align-items: center; }
.primary-nav-btn {
  display: inline-flex; align-items: center; gap: 6px;
  background: var(--matcha); color: var(--on-accent);
  text-decoration: none; padding: 10px 18px; border-radius: 999px; font-size: 13.5px; font-weight: 700;
  transition: background-color 160ms var(--ease), transform 160ms var(--ease);
}
.primary-nav-btn:hover { background: var(--matcha-deep); transform: translateY(-1px); }
.sec-jump-btn {
  border: 1px solid var(--border-strong); background: var(--surface); color: var(--ink);
  font-size: 13px; font-weight: 600; padding: 9px 15px; border-radius: 999px; cursor: pointer;
  transition: background-color 160ms var(--ease), border-color 160ms var(--ease), color 160ms var(--ease);
}
.sec-jump-btn:hover { background: var(--surface-2); border-color: var(--matcha-border); color: var(--matcha); }

/* Product Fullscreen "Show Clerk" Lightbox */
.plb-stage {
  flex: none;
  background: #FFFFFF; padding: 18px; display: flex; align-items: center; justify-content: center;
  border-bottom: 1px solid var(--hairline); max-height: 42vh;
}
.plb-stage img { max-width: 100%; max-height: 36vh; width: auto; height: auto; object-fit: contain; display: block; }
.plb-info { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 18px 20px 20px; display: flex; flex-direction: column; gap: 9px; }
.plb-clerk-card {
  background: var(--next-grad); color: #FFFFFF;
  border-radius: 16px; padding: 14px 16px; text-align: center;
}
.plb-clerk-card strong { display: block; font-size: 18px; font-weight: 700; color: #FFFFFF; letter-spacing: 0.01em; }
.plb-clerk-card small { display: block; font-size: 12.5px; color: rgba(255, 255, 255, 0.88); margin-top: 4px; }
.plb-local { font-size: 16.5px; font-weight: 700; color: var(--ink); }
.plb-zh { font-size: 14px; color: var(--ink-2); }
.plb-clue { font-size: 13px; color: var(--ink-2); background: var(--surface-2); padding: 10px 13px; border-radius: 12px; }
.plb-acts { display: flex; gap: 9px; flex-wrap: wrap; margin-top: 4px; }

/* Poster Lightbox */
.lb-viewport {
  overflow: auto; overscroll-behavior: contain; max-height: calc(92vh - 116px);
  background: var(--surface-2); display: flex; justify-content: center; align-items: flex-start; padding: 14px;
}
.lb-wrap { position: relative; display: inline-block; }
.lb-wrap img { display: block; width: 100%; height: auto; }
.lb-dock {
  display: flex; align-items: center; justify-content: center; gap: 9px;
  padding: 10px 16px; border-top: 1px solid var(--hairline); background: var(--surface); flex-wrap: wrap;
}

/* Search Dialog */
.search-input-wrap { padding: 14px 18px; border-bottom: 1px solid var(--hairline); }
.search-input-wrap input {
  width: 100%; font-size: 15px; font-family: var(--sans); padding: 11px 16px;
  border: 1px solid var(--border-strong); border-radius: 999px;
  background: var(--bg); color: var(--ink);
}
.search-input-wrap input:focus-visible { border-color: var(--matcha); outline: 2px solid var(--matcha); outline-offset: 1px; }
.search-results {
  padding: 12px 16px 16px; max-height: 54vh; overflow-y: auto; overscroll-behavior: contain;
  display: flex; flex-direction: column; gap: 8px;
}
.sr-item {
  text-align: left; width: 100%; border: 1px solid var(--border); background: var(--surface);
  border-radius: 14px; padding: 11px 14px; cursor: pointer; display: flex; flex-direction: column; gap: 4px;
  transition: border-color 150ms var(--ease), background-color 150ms var(--ease);
}
.sr-item:hover { border-color: var(--matcha-border); background: var(--surface-hover); }
.sr-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sr-tag { font-family: var(--mono); font-size: 12px; font-weight: 700; color: var(--on-accent); background: var(--matcha); padding: 2px 9px; border-radius: 999px; }
.sr-tag.meal { background: var(--coral); color: var(--on-coral); }
.sr-tag.shop { background: var(--price); color: var(--on-accent); }
.sr-tag.alt { background: var(--opt); color: var(--on-accent); }
.sr-tag.prep { background: var(--muted); color: var(--on-accent); }
.sr-item strong { font-size: 14px; color: var(--ink); }
.sr-item small { font-size: 12.5px; color: var(--muted); line-height: 1.48; }

.flash-hit { outline: 2px solid var(--matcha); outline-offset: 2px; animation: flashPulse 1.1s var(--ease); }
@keyframes flashPulse {
  0% { transform: scale(1); opacity: 1; }
  30% { transform: scale(1.008); opacity: 0.92; }
  100% { transform: scale(1); opacity: 1; }
}

.fab-top {
  position: fixed; right: max(20px, env(safe-area-inset-right)); bottom: calc(28px + env(safe-area-inset-bottom)); z-index: 45;
  width: 44px; height: 44px; border: 1px solid var(--border-strong);
  background: var(--surface); color: var(--matcha); border-radius: 50%; cursor: pointer;
  display: grid; place-items: center; box-shadow: var(--shadow-lift);
  opacity: 0; pointer-events: none; transform: translateY(8px);
  transition: opacity 200ms var(--ease), transform 200ms var(--ease), background-color 160ms var(--ease), border-color 160ms var(--ease);
}
.fab-top:hover { background: var(--matcha-soft); border-color: var(--matcha-border); }
.fab-top.show { opacity: 1; pointer-events: auto; transform: none; }
.copy-toast {
  position: fixed; left: 50%; top: calc(12px + env(safe-area-inset-top)); transform: translateX(-50%) translateY(-10px);
  z-index: 2000; background: #1D2925; color: #FFFFFF;
  font-size: 13px; font-weight: 600; padding: 8px 18px; border-radius: 999px;
  box-shadow: var(--shadow-lift);
  opacity: 0; pointer-events: none;
  transition: opacity 180ms var(--ease), transform 180ms var(--ease);
  max-width: calc(100vw - 32px); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
html[data-theme="dark"] .copy-toast { background: #F2F7F5; color: #0F1513; }
.copy-toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

/* ---------- v5.0 On-Demand Components ("有数才显、平时收起") ---------- */
.nu-queue-pill {
  display: inline-flex; align-items: center; gap: 5px;
  margin-top: 5px; padding: 2px 9px; border-radius: 999px;
  font-family: var(--mono); font-size: 11.5px; font-weight: 700;
  font-variant-numeric: tabular-nums;
  background: rgba(255, 255, 255, 0.22); color: #FFFFFF;
  max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.nu-queue-pill.is-tight { background: rgba(251, 191, 36, 0.28); color: #FEF3C7; }
.nu-queue-pill.is-overdue { background: rgba(239, 68, 68, 0.88); color: #FFFFFF; }
.nu-queue-pill[hidden] { display: none; }

.exit-card-fold {
  margin: 12px 0; border: 1px solid var(--matcha-border);
  border-radius: 14px; background: var(--matcha-soft); overflow: hidden;
}
.exit-card-fold summary {
  list-style: none; cursor: pointer; user-select: none;
  padding: 10px 14px; display: flex; align-items: center; gap: 8px;
  font-size: 13px; font-weight: 700; color: var(--matcha);
}
.exit-card-fold summary::-webkit-details-marker { display: none; }
.exit-card-fold summary .fold-chev { margin-left: auto; transition: transform 160ms var(--ease); }
.exit-card-fold[open] summary .fold-chev { transform: rotate(180deg); }
.exit-card-body {
  padding: 0 14px 13px; display: flex; flex-direction: column; gap: 8px;
  border-top: 1px solid var(--hairline); background: var(--surface);
}
.exit-local-big {
  margin-top: 10px; padding: 10px 12px; border-radius: 10px;
  background: var(--matcha); color: var(--on-accent);
  font-family: var(--display); font-size: 20px; font-weight: 800; line-height: 1.25;
  letter-spacing: -0.01em; overflow-wrap: anywhere;
}
.exit-kv { font-size: 13px; color: var(--ink-2); line-height: 1.55; overflow-wrap: anywhere; }
.exit-kv strong { color: var(--ink); font-weight: 700; margin-right: 4px; }
.exit-img { width: 100%; height: auto; border-radius: 10px; border: 1px solid var(--border); display: block; margin-top: 4px; }

.pass-fold {
  margin-top: 12px; background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); box-shadow: var(--shadow-card); overflow: hidden;
}
.pass-fold summary {
  list-style: none; cursor: pointer; user-select: none;
  padding: 11px 16px; display: flex; align-items: center; gap: 9px; flex-wrap: wrap;
  font-size: 13.5px; font-weight: 700; color: var(--ink);
}
.pass-fold summary::-webkit-details-marker { display: none; }
.pass-fold summary .fold-chev { margin-left: auto; color: var(--muted); transition: transform 160ms var(--ease); }
.pass-fold[open] summary .fold-chev { transform: rotate(180deg); }
.pass-fold-body {
  padding: 0 16px 14px; border-top: 1px solid var(--hairline);
  display: flex; flex-direction: column; gap: 10px;
}
.pass-item {
  padding-top: 10px; display: flex; flex-direction: column; gap: 6px; min-width: 0;
}
.pass-item + .pass-item { border-top: 1px solid var(--hairline); }
.pass-item-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pass-item-head strong { font-size: 14px; color: var(--ink); }
.pass-price-chip {
  font-family: var(--mono); font-size: 12px; font-weight: 700;
  background: var(--price-soft); color: var(--price);
  padding: 2px 8px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.pass-verdict {
  font-size: 12px; font-weight: 700; padding: 2px 9px; border-radius: 999px;
}
.pass-verdict.is-worth { background: var(--matcha-soft); color: var(--matcha); }
.pass-verdict.is-loss { background: var(--coral-soft); color: var(--coral); }
.pass-verdict.is-unknown { background: var(--surface-2); color: var(--ink-2); }
.pass-compare-row {
  display: flex; flex-wrap: wrap; gap: 8px 16px; font-size: 12.5px; color: var(--ink-2);
  font-family: var(--mono); font-variant-numeric: tabular-nums;
}
.pass-note { font-size: 12px; color: var(--muted); line-height: 1.5; }

.luggage-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 9px 14px; margin-bottom: 10px;
  box-shadow: var(--shadow-card); display: flex; flex-direction: column; gap: 6px;
  min-width: 0; max-width: 100%;
}
.lug-top {
  display: flex; align-items: center; justify-content: space-between; gap: 8px 12px; flex-wrap: wrap;
}
.lug-title { display: inline-flex; align-items: center; gap: 6px; font-size: 13.5px; font-weight: 700; color: var(--ink); }
.lug-stat {
  font-family: var(--mono); font-size: 12.5px; font-weight: 700; font-variant-numeric: tabular-nums;
  color: var(--matcha);
}
.lug-stat.is-tight { color: var(--price); }
.lug-stat.is-over { color: var(--coral); }
.lug-stat.is-unknown { color: var(--ink-2); }
.lug-track { height: 5px; border-radius: 999px; background: var(--surface-2); overflow: hidden; }
.lug-fill {
  height: 100%; width: 0%; border-radius: 999px; background: var(--matcha);
  transition: width 180ms var(--ease), background-color 180ms var(--ease);
}
.lug-fill.is-tight { background: var(--price); }
.lug-fill.is-over { background: var(--coral); }
.lug-controls {
  display: flex; align-items: center; gap: 6px 10px; flex-wrap: wrap; font-size: 12px; color: var(--ink-2);
}
.lug-base-field { display: inline-flex; align-items: center; gap: 4px; }
.lug-base-input {
  width: 58px; padding: 2px 7px; border-radius: 8px;
  border: 1px solid var(--border-strong); background: var(--bg); color: var(--ink);
  font-family: var(--mono); font-size: 12px; font-variant-numeric: tabular-nums;
}
.lug-hint { font-size: 12px; color: var(--ink-2); line-height: 1.4; margin-left: auto; }
.lug-hint.is-over { color: var(--coral); font-weight: 600; }
.shop-wt-pill {
  font-family: var(--mono); font-size: 11.5px; font-weight: 600;
  color: var(--muted); background: var(--surface-2);
  padding: 2px 7px; border-radius: 999px; font-variant-numeric: tabular-nums;
}
.sc-qty-wrap {
  display: inline-flex; align-items: center; gap: 4px;
  background: var(--surface-2); border-radius: 999px; padding: 2px 6px; font-size: 12px;
}
.sc-qty-btn {
  width: 22px; height: 22px; border: 0; border-radius: 50%;
  background: var(--surface); color: var(--ink); font-weight: 700; cursor: pointer;
  display: inline-grid; place-items: center; line-height: 1;
}
.sc-qty-num { min-width: 18px; text-align: center; font-family: var(--mono); font-weight: 700; font-size: 12px; }
.flt-flown-lbl {
  display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600;
  color: var(--ink-2); cursor: pointer; padding: 4px 9px; border-radius: 999px;
  border: 1px solid var(--border-strong); background: var(--surface);
}
.flt-flown-lbl input { accent-color: var(--matcha); }

/* ---------- v5.0.1 Phone Micro-Features: 「跳过此站」 & 「回酒店/去机场」 Rescue Card ---------- */
.stop-skip-btn {
  border: 1px solid var(--opt-border); background: var(--opt-soft); color: var(--opt);
  font-family: var(--sans); font-size: 12px; font-weight: 600;
  padding: 5px 10px; border-radius: 999px; cursor: pointer;
  display: inline-flex; align-items: center; gap: 4px;
  transition: background-color 150ms var(--ease), color 150ms var(--ease), border-color 150ms var(--ease);
}
.stop-skip-btn:hover { background: var(--opt); color: var(--on-accent); border-color: var(--opt); }
.tl-item.is-skipped .stop-skip-btn { background: var(--opt); color: var(--on-accent); border-color: var(--opt); }
.tl-item.is-skipped .stop-done-btn { background: var(--surface); border-color: var(--border-strong); color: var(--ink-2); }
.tl-item.is-skipped { background: var(--opt-soft); border-color: var(--opt-border); }
.tl-item.is-skipped .dc-check { background: var(--opt); }
.skip-bridge-strip {
  display: none; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 0 16px 10px 48px; font-size: 12.5px; color: var(--ink-2); line-height: 1.48;
  overflow-wrap: anywhere;
}
.tl-item.is-skipped:not(.grouped-hidden) .skip-bridge-strip { display: flex; }
.skip-tag {
  font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px;
  background: var(--opt); color: var(--on-accent); flex: none;
}

.rescue-btn:hover { border-color: var(--coral-border); color: var(--coral); background: var(--coral-soft); }
dialog#rescue-modal { width: min(560px, calc(100vw - 24px)); max-width: calc(100vw - 24px); max-height: 88vh; }
dialog#rescue-modal[open] { display: flex; flex-direction: column; }
.rescue-body {
  flex: 1 1 auto; min-height: 0; overflow-y: auto; overflow-x: hidden;
  padding: 14px 18px 20px; display: flex; flex-direction: column; gap: 16px;
}
.rescue-sec { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
.rescue-sec + .rescue-sec { padding-top: 15px; border-top: 1px solid var(--hairline); }
.rescue-sec-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.rescue-tag {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 12px; font-weight: 700; padding: 3px 10px; border-radius: 999px;
}
.rescue-tag.is-hotel { background: var(--matcha-soft); color: var(--matcha); }
.rescue-tag.is-airport { background: var(--coral-soft); color: var(--coral); }
.rescue-status {
  font-family: var(--mono); font-size: 12px; font-weight: 600; color: var(--muted);
  font-variant-numeric: tabular-nums; overflow-wrap: anywhere;
}
.rescue-name { font-family: var(--display); font-size: 16.5px; font-weight: 700; color: var(--ink); line-height: 1.32; overflow-wrap: anywhere; }
.rescue-sub { font-size: 13px; color: var(--ink-2); line-height: 1.5; overflow-wrap: anywhere; }
.rescue-taxi-card {
  background: #FFFFFF; color: #12201B; border: 2px solid var(--matcha);
  border-radius: 16px; padding: 13px 15px; display: flex; flex-direction: column; gap: 5px;
  min-width: 0; box-shadow: var(--shadow-card);
}
.rescue-taxi-card.is-airport { border-color: var(--coral); }
.rescue-taxi-lbl { font-size: 11.5px; font-weight: 700; color: #4A5B54; letter-spacing: 0.01em; }
.rescue-taxi-txt {
  font-family: var(--display); font-size: 19px; font-weight: 800; line-height: 1.34;
  color: #0E1B16; overflow-wrap: anywhere; word-break: break-word;
}
.rescue-meta-pill {
  display: inline-flex; align-items: flex-start; gap: 6px;
  font-size: 12.5px; color: var(--ink-2); background: var(--surface-2);
  padding: 6px 11px; border-radius: 12px; line-height: 1.45; overflow-wrap: anywhere;
}
.rescue-cutoff {
  display: flex; align-items: flex-start; gap: 6px;
  font-size: 12.5px; font-weight: 700; color: var(--coral); background: var(--coral-soft);
  border: 1px solid var(--coral-border); padding: 8px 12px; border-radius: 12px;
  line-height: 1.45; overflow-wrap: anywhere;
}
.rescue-route {
  display: flex; align-items: flex-start; gap: 6px;
  font-size: 12.5px; color: var(--ink-2); line-height: 1.52; overflow-wrap: anywhere;
}
.rescue-route .ic, .rescue-cutoff .ic, .rescue-meta-pill .ic { margin-top: 2px; flex: none; }
.rescue-acts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 2px; }
.rescue-nav-btn { flex: 1 1 150px; justify-content: center; }
.rescue-nav-btn.is-coral { background: var(--coral); color: var(--on-coral); }
.rescue-nav-btn.is-coral:hover { background: var(--coral-hover); }
.sl-io button:disabled, #sl-add:disabled { opacity: 0.45; cursor: not-allowed; pointer-events: none; }

/* ---------- Responsive: Tablet & Mobile (<1080px collapses Cockpit to Screen-1 Stream) ---------- */
@media (max-width: 1079px) {
  .topbar-in, .subnav, .wrap { padding-inline: max(18px, env(safe-area-inset-left)); }
  .day-cockpit { display: flex; flex-direction: column; align-items: stretch; gap: 11px; min-width: 0; }
  .day-main-col, .day-side-rail { width: 100%; max-width: 100%; min-width: 0; }
  .day-side-rail { position: static; gap: 9px; }
  .next-up-bar {
    flex-direction: column; align-items: stretch; gap: 10px;
    padding: 13px 15px; border-radius: 16px;
  }
  .nu-glyph { display: none; }
  .nu-text small { font-size: 12px; }
  .nu-text strong {
    font-size: 15.5px; line-height: 1.32;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  }
  .nu-acts { display: flex; align-items: center; gap: 8px; }
  .nu-nav-btn { flex: 1; padding: 8px 14px; font-size: 13px; }
  .nu-jump-btn { flex: none; padding: 8px 14px; font-size: 12.5px; }
  .map-preview-bar {
    flex-direction: row; align-items: center; gap: 10px; padding: 9px 12px;
  }
  .mp-preview-trigger { flex-direction: row; align-items: center; gap: 11px; flex: 1; min-width: 0; }
  .mp-thumb-wrap { width: 52px; height: 40px; aspect-ratio: auto; flex: none; }
  .mp-btns { flex: none; }
  .mp-btns .chip-btn { flex: none; }
  .shop-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 820px) {
  .ov-hero.has-cover { grid-template-columns: minmax(0, 1fr); }
  .ov-cover { order: -1; }
}

@media (max-width: 720px) {
  html { scroll-padding-top: 102px; scroll-padding-bottom: 84px; }
  .topbar-in { padding: 8px max(14px, env(safe-area-inset-right)) 5px max(14px, env(safe-area-inset-left)); }
  .brand { font-size: 15.5px; }
  .brand-glyph { width: 28px; height: 28px; }
  .search-trigger span, .search-trigger kbd { display: none; }
  .search-trigger { width: 36px; height: 36px; padding: 0; }
  .theme-btn { width: 36px; height: 36px; }
  .subnav { padding: 2px max(14px, env(safe-area-inset-right)) 8px max(14px, env(safe-area-inset-left)); gap: 4px; }
  .nav-pill { padding: 5px 11px; font-size: 12.5px; }
  .wrap { padding: 12px max(14px, env(safe-area-inset-right)) 0 max(14px, env(safe-area-inset-left)); }
  .ov-hero { padding: 18px; gap: 18px; border-radius: 20px; }
  .ov-hero.has-cover { grid-template-columns: minmax(0, 1fr); }
  .ov-cover { order: -1; }
  .folio-grid { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .folio-card { align-items: flex-start; padding: 14px 15px; gap: 12px; }
  .folio-num { width: 44px; height: 44px; font-size: 20px; border-radius: 13px; }
  .folio-main strong { font-size: 16px; }
  .folio-sub {
    white-space: normal; overflow: hidden;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    line-height: 1.48; margin-top: 4px;
  }
  .folio-meta { margin-top: 5px; font-size: 12px; line-height: 1.45; }
  .folio-arrow { margin-top: 11px; }
  .notice-summary { padding: 11px 14px; gap: 8px; flex-wrap: nowrap; }
  .notice-scopes { font-size: 12.5px; }
  .day-head { margin-bottom: 10px; }
  .day-head-row { align-items: center; gap: 8px; }
  .day-head h1 { font-size: 20px; line-height: 1.24; }
  .day-head-meta { margin-top: 4px; font-size: 12.5px; }
  .day-stay-txt { display: none; }
  .day-map-link { padding: 5px 11px; font-size: 12px; }
  .day-cockpit { gap: 9px; }
  .day-side-rail { gap: 8px; }
  .next-up-bar { padding: 11px 13px; gap: 8px; }
  .nu-text strong { font-size: 15px; }
  .nu-nav-btn, .nu-jump-btn { padding: 7px 13px; font-size: 12.5px; }
  .hero-summary-fold summary { padding: 10px 14px; font-size: 13px; }
  .day-jump-bar { padding-bottom: 6px; gap: 6px; }
  .day-bar-acts { gap: 5px; }
  .day-bar-acts .chip-btn { padding: 4px 10px; font-size: 12px; }
  .done-group-btn { padding: 8px 12px; font-size: 12.5px; }
  .timeline { gap: 9px; }
  .timeline::before { left: 30px; }
  .tl-card-main { grid-template-columns: 46px minmax(0, 1fr); gap: 10px; padding: 11px 13px; }
  .stop-dot { width: 32px; height: 32px; font-size: 12.5px; }
  .stop-top { gap: 7px; }
  .stop-top h3 { font-size: 15.5px; }
  .stop-sub, .local-sub { font-size: 12.5px; }
  .nav-pills { margin-top: 9px; gap: 7px; }
  .nav-pills a.nav-primary { padding: 7px 13px; font-size: 12.5px; line-height: 1.35; }
  .copy-pill { padding: 5px 11px; font-size: 12px; }
  .meal-picks-list { grid-template-columns: minmax(0, 1fr); margin-top: 8px; padding-top: 8px; }
  .meal-card.has-choice:not(.showing-alts) .meal-picks-list { padding-top: 7px; }
  .th-shelf { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px; }
  .shop-grid { grid-template-columns: minmax(0, 1fr); }
  .mp-info small { display: none; }
  .copy-toast { top: auto; bottom: calc(68px + env(safe-area-inset-bottom)); padding: 6px 14px; font-size: 12px; line-height: 1.35; transform: translateX(-50%) translateY(8px); }
  .imap-shell { grid-template-columns: minmax(0, 1fr); height: auto; min-height: 0; }
  .imap-stage { height: 55vh; min-height: 340px; order: -1; }
  .imap-side { max-height: 44vh; border-right: 0; border-top: 1px solid var(--border); }
  .mobile-bar { display: grid; }
  .fab-top { bottom: calc(76px + env(safe-area-inset-bottom)); right: max(14px, env(safe-area-inset-right)); }
  .viewer-warn { margin: 10px 14px 0; }
  dialog#solo-tools-modal, dialog#rescue-modal {
    width: 100%; max-width: 100%; margin: auto 0 0; max-height: 90vh;
    border-radius: 22px 22px 0 0; border-bottom: 0;
    padding-bottom: env(safe-area-inset-bottom);
  }
  .rescue-body { padding: 12px 14px 18px; }
  .rescue-taxi-txt { font-size: 17.5px; }
  .skip-bridge-strip { padding: 0 13px 9px 13px; }
  .solo-tabs { margin: 10px 14px 0; }
  .solo-body { padding: 12px 14px 18px; }
  .fx-pair { grid-template-columns: minmax(0, 1fr); }
  .fx-swap { display: none; }
  .brief-grid { grid-template-columns: minmax(0, 1fr); }
  .brief-card, .flights-strip { padding: 15px 14px; }
  .flight-row { flex-direction: column; align-items: flex-start; gap: 8px; }
}

@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}

@media print {
  .topbar, .mobile-bar, .no-print, .prep-jumps, .pf-btn, .fab-top, .copy-toast, dialog, .skip-link { display: none !important; }
  body { background: #fff; color: #111; padding: 0; }
  .page { display: none !important; }
  #prep { display: block !important; }
  .pack-card, .info-card, .chk-row, .brief-card, .flights-strip { break-inside: avoid; box-shadow: none; }
}
"""


def render_handbook_css(p_primary: str, p_accent: str, font_css: str) -> str:
    return (
        _CSS_TEMPLATE
        .replace("__FONT_CSS__", font_css)
        .replace("__PRIMARY__", p_primary)
        .replace("__ACCENT__", p_accent)
    )
