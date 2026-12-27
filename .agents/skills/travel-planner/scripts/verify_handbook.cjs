/**
 * Project-local offline browser QA verifier for Final 行程总规划.html (v5.0.1).
 * Blocks all external HTTP(S) traffic and verifies in 4 HTML loads (down from 8):
 * - Zero page errors offline across 360 / 390 / 412 / 1440px on every #subnav tab
 * - Merged mobile overview anti-squeeze & unclipped overflow check (360 / 390 / 412px)
 * - Rescue Card (#rescue-modal) zero-overflow check across all 4 viewports when present
 * - Independent hotspot nav destination coordinate parity (P0-B)
 * - Full privacy audit across DOM links, visible body text, #trip-data & #app-data with redacted logs (P0-E/P2)
 * - Mobile Screen-1 entry, meal single-select, optional skip-stop, done auto-collapse, dark mode, offline Leaflet, shopping
 */
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { PROJECT_ROOT, playwrightRuntime, browserLocation } = require("./playwright_env.cjs");

const _PRIVACY_RULES = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "..", "assets", "privacy_rules.json"), "utf8")
);
const _CN_SECRET_LABELS = _PRIVACY_RULES.cn_secret_labels.join("|");
const _EN_STRICT_SECRET_LABELS = _PRIVACY_RULES.en_strict_secret_labels.join("|");
const _EN_BROAD_SECRET_LABELS = _PRIVACY_RULES.en_broad_secret_labels.join("|");
const _LABELED_SECRET_RE = new RegExp(
  "(?:" +
    `(?<cn_label>${_CN_SECRET_LABELS})` +
    "(?:\\s*[\\(（](?:PNR|Ref\\.?|Code|No\\.?|ID|编号|号)[\\)）])?" +
    "(?<cn_sep>[ \\t]*(?:[:：#=][ \\t]*(?:#[ \\t]*)?|[ \\t]*))" +
    "|" +
    "(?<![A-Za-z0-9_])(?:" +
    `(?<en_strict>${_EN_STRICT_SECRET_LABELS})|(?<en_broad>${_EN_BROAD_SECRET_LABELS})` +
    ")\\.?" +
    "(?:\\s*[\\(（](?:PNR|Ref\\.?|Code|No\\.?|ID|编号|号)[\\)）])?" +
    "(?<en_sep>[ \\t]*[:：#=][ \\t]*(?:#[ \\t]*)?|[ \\t]+)" +
  ")" +
  "(?<val>[A-Za-z0-9][A-Za-z0-9_\\-/]{2,62}[A-Za-z0-9])" +
  "(?![A-Za-z0-9])",
  "gi"
);
const _ETICKET_13_RE = /(?<![+\dA-Za-z])\d{3}[ \t-]?\d{10}(?![\dA-Za-z])/g;
const _DATE_LIKE_VAL_RE = /^(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?$/;
const _YEAR_4_RE = /^(?:19|20)\d{2}$/;
const _PROSE_STOPWORDS = new Set(_PRIVACY_RULES.prose_stopwords_upper);

function _isSensitiveSecretMatch(m, fullText) {
  const g = m.groups || {};
  const val = String(g.val || "");
  if (!val || _DATE_LIKE_VAL_RE.test(val)) return false;
  const endIdx = m.index + m[0].length;
  const after = fullText.slice(endIdx, endIdx + 3);
  if (after.startsWith(":") && after.length >= 2 && /\d/.test(after[1])) return false;
  if (/^\d+$/.test(val) && val.length <= 4 && after.length && "年月日元円块%".includes(after[0])) return false;
  const sep = g.cn_label ? String(g.cn_sep || "") : String(g.en_sep || "");
  const hasExplicitSep = /[:：#=]/.test(sep);
  const digitCount = (val.match(/\d/g) || []).length;
  const hasDigit = digitCount > 0;
  const alphaOnly = val.replace(/[_\-/]/g, "");
  const isAlphaOnly = /^[A-Za-z]+$/.test(alphaOnly);
  const isUpperAlpha = /^[A-Z]+$/.test(alphaOnly);
  if (g.en_broad) {
    const lowLabel = String(g.en_broad).toLowerCase().replace(/-/g, "");
    if (_YEAR_4_RE.test(val)) return false;
    if (lowLabel === "eticket") return digitCount >= 6;
    if (hasDigit) return val.length >= (hasExplicitSep ? 4 : 5);
    if (isUpperAlpha && alphaOnly.length >= 5 && alphaOnly.length <= 12 && !_PROSE_STOPWORDS.has(alphaOnly)) {
      return hasExplicitSep || alphaOnly.length === 6;
    }
    return false;
  }
  if (hasDigit) {
    if (_YEAR_4_RE.test(val) && !hasExplicitSep) return false;
    return val.length >= 4;
  }
  if (isAlphaOnly) {
    if (_PROSE_STOPWORDS.has(alphaOnly.toUpperCase())) return false;
    if (isUpperAlpha && alphaOnly.length >= 5) return true;
    if (hasExplicitSep && alphaOnly.length >= 5) return true;
  }
  return false;
}

/**
 * Redacted secret scanner aligned 1:1 with Python boundary.sanitize_public_text.
 * NEVER includes raw secret values in returned findings.
 */
function scanPublicTextSecrets(field, text) {
  const out = [];
  if (!text || typeof text !== "string") return out;
  let m;
  _LABELED_SECRET_RE.lastIndex = 0;
  while ((m = _LABELED_SECRET_RE.exec(text)) !== null) {
    if (!_isSensitiveSecretMatch(m, text)) continue;
    const g = m.groups || {};
    const lbl = String(g.cn_label || g.en_strict || g.en_broad || "secret").replace(/\s+/g, "_");
    out.push(`${field}:labeled-secret(${lbl})`);
  }
  _ETICKET_13_RE.lastIndex = 0;
  while ((m = _ETICKET_13_RE.exec(text)) !== null) {
    out.push(`${field}:labeled-secret(eticket_13)`);
  }
  return out;
}

async function waitPageReady(page) {
  await page.evaluate(async () => {
    if (document.fonts && document.fonts.ready) {
      try { await document.fonts.ready; } catch (_) {}
    }
    const visibleImgs = [...document.querySelectorAll(".page.active img")].filter((img) => {
      const st = getComputedStyle(img);
      return st.display !== "none" && st.visibility !== "hidden" && !img.closest("[hidden]");
    });
    await Promise.all(
      visibleImgs.map((img) => {
        if (img.complete) return Promise.resolve();
        return new Promise((resolve) => {
          const done = () => resolve();
          img.addEventListener("load", done, { once: true });
          img.addEventListener("error", done, { once: true });
          setTimeout(done, 400);
        });
      })
    );
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  });
}

async function switchTabAndWait(page, tab) {
  await page.click(`#subnav .nav-pill[data-view="${tab}"]`);
  await page.waitForFunction(
    (t) => {
      const el = document.getElementById(t);
      return Boolean(el && el.classList.contains("active"));
    },
    tab,
    { timeout: 3000 }
  );
  await waitPageReady(page);
}

async function nextFrames(page) {
  await page.evaluate(
    () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  );
}

async function runViewportSweep(browser, url, vp, { keepOpen = false } = {}) {
  const ctx = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    isMobile: vp.isMobile,
    hasTouch: vp.isMobile,
    locale: "zh-CN",
  });
  const page = await ctx.newPage();
  const pageErrors = [];
  const externalRequests = [];
  page.on("pageerror", (e) => pageErrors.push(e.message));
  await page.route(/^https?:\/\//i, (route) => {
    const u = String(route.request().url() || "");
    externalRequests.push({ vp: vp.name, url: u.split("?")[0] });
    return route.abort();
  });
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await waitPageReady(page);

  const tabs = await page.evaluate(() =>
    [...document.querySelectorAll("#subnav .nav-pill[data-view]")].map((a) => a.dataset.view)
  );

  const sweepResults = [];
  const vpFailures = [];
  let overviewAudit = null;
  let desktopShoppingFold = null;
  let rescueCheck = null;

  for (const tab of tabs) {
    await switchTabAndWait(page, tab);
    const res = await page.evaluate(() => {
      const cw = document.documentElement.clientWidth;
      const sw = document.documentElement.scrollWidth;
      const brokenImgs = [...document.querySelectorAll(".page.active img")]
        .filter((img) => {
          const st = getComputedStyle(img);
          if (st.display === "none" || st.visibility === "hidden" || img.closest("[hidden]")) return false;
          return !img.complete || img.naturalWidth === 0;
        })
        .map((img) => img.alt || img.id || "img");
      const unhydratedSvgImgs = [...document.querySelectorAll(".page.active svg image[data-media-id]")]
        .filter((im) => {
          const h = im.getAttribute("href") || "";
          return !h || h.includes("R0lGODlhAQAB");
        })
        .map((im) => im.getAttribute("data-media-id"));
      return { cw, sw, overflow: sw > cw, brokenImgs, unhydratedSvgImgs };
    });
    sweepResults.push({ viewport: vp.name, width: vp.width, tab, ...res });
    if (res.overflow) {
      vpFailures.push(`${vp.name} #${tab} 横向溢出（scrollWidth=${res.sw} > clientWidth=${res.cw}）`);
    }
    if (res.brokenImgs.length) {
      vpFailures.push(`${vp.name} #${tab} 存在未加载图片：${res.brokenImgs.join(", ")}`);
    }
    if (res.unhydratedSvgImgs.length) {
      vpFailures.push(`${vp.name} #${tab} SVG 底图未注入：${res.unhydratedSvgImgs.join(", ")}`);
    }

    // Merged mobile overview anti-squeeze & unclipped overflow check (360 / 390 / 412 px)
    if (vp.isMobile && tab === "overview") {
      const ores = await page.evaluate(() => {
        const styleEl = document.createElement("style");
        styleEl.id = "__verify_unclip";
        styleEl.textContent = "html, body { overflow-x: visible !important; }";
        document.head.appendChild(styleEl);
        try {
          const cw = document.documentElement.clientWidth;
          const sw = document.documentElement.scrollWidth;
          const hero = document.querySelector("#overview .ov-hero");
          const heroW = hero ? Math.round(hero.getBoundingClientRect().width) : 0;
          const folios = [...document.querySelectorAll("#overview .folio-card")].map((el) => {
            const r = el.getBoundingClientRect();
            const sub = el.querySelector(".folio-sub");
            return {
              w: Math.round(r.width),
              right: Math.round(r.right),
              subWhiteSpace: sub ? getComputedStyle(sub).whiteSpace : "",
            };
          });
          const offenders = [];
          for (const el of document.querySelectorAll("#overview *")) {
            if (el.closest("svg") && el.tagName.toLowerCase() !== "svg") continue;
            const st = getComputedStyle(el);
            if (st.display === "none" || st.visibility === "hidden" || el.closest("[hidden]") || el.closest(".table-card")) continue;
            const b = el.getBoundingClientRect();
            if (b.width > 0 && b.height > 0 && b.right > cw + 1) {
              offenders.push(`${el.tagName.toLowerCase()}.${String(el.className || "").split(" ")[0]}:${Math.round(b.right)}`);
            }
          }
          return { cw, sw, heroW, folios, offenders: offenders.slice(0, 6) };
        } finally {
          styleEl.remove();
        }
      });
      overviewAudit = { width: vp.width, ...ores };
      if (ores.sw > ores.cw || ores.offenders.length > 0) {
        vpFailures.push(`mobile-${vp.width} #overview 去裁剪后横向溢出（sw=${ores.sw} > cw=${ores.cw}, offenders=${ores.offenders.join(",")}）`);
      }
      if (ores.heroW > 0 && ores.heroW < ores.cw * 0.85) {
        vpFailures.push(`mobile-${vp.width} #overview Hero 卡片被挤压过窄（heroW=${ores.heroW} < 85% of ${ores.cw}）`);
      }
      for (const f of ores.folios) {
        if (f.right > ores.cw + 1 || (ores.heroW > 0 && Math.abs(f.w - ores.heroW) > 8)) {
          vpFailures.push(`mobile-${vp.width} #overview 逐日目录卡片宽度异常（folioW=${f.w}, right=${f.right}, heroW=${ores.heroW}）`);
        }
        if (f.subWhiteSpace === "nowrap") {
          vpFailures.push(`mobile-${vp.width} #overview .folio-sub 仍为 nowrap，存在撑宽风险`);
        }
      }
    }

    // Desktop 1440x900: check shopping Row-1 above the fold right during the #shopping tab pass
    if (vp.name === "desktop-1440" && tab === "shopping") {
      const shopFold = await page.evaluate(() => {
        const firstCard = document.querySelector("#shopping .shop-card");
        const rect = firstCard ? firstCard.getBoundingClientRect() : null;
        return {
          hasCards: Boolean(firstCard),
          firstCardBottom: rect ? Math.round(rect.bottom) : 0,
          viewportHeight: window.innerHeight,
        };
      });
      desktopShoppingFold = shopFold;
      if (shopFold.hasCards && shopFold.firstCardBottom > shopFold.viewportHeight + 20) {
        vpFailures.push(`desktop-1440 #shopping 第一行商品卡底边超出首屏（bottom=${shopFold.firstCardBottom}px > ${shopFold.viewportHeight}px）`);
      }
    }
  }

  // Rescue Card (#rescue-modal) overflow & nav audit across ALL 4 viewports when present
  const hasRescueBtn = await page.evaluate(() => Boolean(document.getElementById("btn-open-rescue")));
  if (hasRescueBtn) {
    await page.click("#btn-open-rescue");
    await nextFrames(page);
    const rRes = await page.evaluate(() => {
      const dlg = document.getElementById("rescue-modal");
      const cw = document.documentElement.clientWidth;
      const sw = document.documentElement.scrollWidth;
      const dRect = dlg ? dlg.getBoundingClientRect() : null;
      const body = dlg ? dlg.querySelector(".rescue-body") : null;
      const bodyOverflow = body ? body.scrollWidth > body.clientWidth + 1 : false;
      const navLinks = dlg
        ? [...dlg.querySelectorAll("a.rescue-nav-btn")].map((a) => (a.dataset.webUrl || a.getAttribute("href") || "").trim())
        : [];
      const badNav = navLinks.filter((u) => !u || u === "#" || /[?&](origin|from)=/i.test(u));
      const taxiCards = dlg ? [...dlg.querySelectorAll(".rescue-taxi-txt")].map((el) => el.textContent.trim()).filter(Boolean) : [];
      // P0-H: if #rescue-airport-nav is rendered, ensure its destination coords are NOT a non-airport sightseeing stop!
      let airportNavMismatch = false;
      const airNav = dlg ? dlg.querySelector("#rescue-airport-nav") : null;
      if (airNav) {
        const airHref = (airNav.dataset.webUrl || airNav.getAttribute("href") || "").trim();
        let airLat = null, airLon = null;
        try {
          const u = new URL(airHref);
          const d = u.searchParams.get("destination") || u.searchParams.get("daddr") || "";
          const gm = d.match(/^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$/);
          if (gm) { airLat = Number(gm[1]); airLon = Number(gm[2]); }
          const to = u.searchParams.get("to") || "";
          const am = to.match(/^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/);
          if (am && u.hostname.toLowerCase().includes("amap")) { airLat = Number(am[2]); airLon = Number(am[1]); }
        } catch (_) {}
        if (airLat !== null && airLon !== null) {
          let appData = {};
          try { appData = JSON.parse(document.getElementById("app-data")?.textContent || "{}"); } catch (_) {}
          const airRe = /(?:机场|空港|羽田|成田|关西|新千岁|浦东|虹桥|白云|首都|大兴|Airport|Terminal|\b(?:HND|NRT|KIX|ICN|SIN|HKG|TPE|PVG|PEK|PKX|CAN)\b|\bT[1-5]\b)/i;
          for (const day of (appData.imap && appData.imap.days) || []) {
            for (const s of day.stops || []) {
              if (typeof s.lat !== "number" || typeof s.lon !== "number") continue;
              const isAirStop = airRe.test(String(s.name || "")) || airRe.test(String(s.local || ""));
              if (!isAirStop && Math.abs(s.lat - airLat) < 0.001 && Math.abs(s.lon - airLon) < 0.001) {
                airportNavMismatch = true;
              }
            }
          }
        }
      }
      return {
        open: Boolean(dlg && dlg.open),
        cw,
        sw,
        modalRight: dRect ? Math.round(dRect.right) : 0,
        bodyOverflow,
        navCount: navLinks.length,
        badNavCount: badNav.length,
        taxiCardCount: taxiCards.length,
        airportNavMismatch,
      };
    });
    rescueCheck = { width: vp.width, ...rRes };
    if (!rRes.open) {
      vpFailures.push(`${vp.name} 应急卡 #rescue-modal 未能打开`);
    }
    if (rRes.sw > rRes.cw || rRes.modalRight > rRes.cw + 1 || rRes.bodyOverflow) {
      vpFailures.push(`${vp.name} 应急卡 #rescue-modal 横向溢出（sw=${rRes.sw}, cw=${rRes.cw}, modalRight=${rRes.modalRight}, bodyOverflow=${rRes.bodyOverflow}）`);
    }
    if (rRes.badNavCount > 0) {
      vpFailures.push(`${vp.name} 应急卡 #rescue-modal 存在非法或固定起点导航链接`);
    }
    if (rRes.airportNavMismatch) {
      vpFailures.push(`${vp.name} 应急卡「去机场」导航坐标误指向非机场景点（P0-H）`);
    }
    await page.evaluate(() => document.getElementById("rescue-modal")?.close());
    await nextFrames(page);
  }

  if (pageErrors.length) {
    vpFailures.push(`${vp.name} JS 运行错误：${pageErrors.join("; ")}`);
  }

  if (!keepOpen) {
    await ctx.close();
    return { tabs, sweepResults, vpFailures, overviewAudit, desktopShoppingFold, rescueCheck, externalRequests };
  }
  return { tabs, sweepResults, vpFailures, overviewAudit, desktopShoppingFold, rescueCheck, externalRequests, ctx, page, pageErrors };
}

async function run() {
  const t0 = Date.now();
  const htmlPath = path.resolve(process.argv[2] || "");
  if (!htmlPath || !fs.existsSync(htmlPath)) {
    throw new Error(`找不到待验收 HTML 文件：${htmlPath}`);
  }
  const url = pathToFileURL(htmlPath).href;
  const chromium = playwrightRuntime();
  const executablePath = browserLocation(chromium);
  const launchArgs = ["--disable-gpu"];
  if (process.platform === "linux") launchArgs.push("--no-sandbox");
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: launchArgs,
  });

  const failures = [];
  const warnings = [];
  const checks = {};
  let mCtx = null;

  try {
    // 1. Multi-viewport overflow & image integrity sweep across all 4 required widths (4 HTML loads total, 2 concurrent lanes)
    const vp360 = { name: "mobile-360", width: 360, height: 800, isMobile: true };
    const vp390 = { name: "mobile-390", width: 390, height: 844, isMobile: true };
    const vp412 = { name: "mobile-412", width: 412, height: 915, isMobile: true };
    const vp1440 = { name: "desktop-1440", width: 1440, height: 900, isMobile: false };

    const laneA = async () => {
      const r360 = await runViewportSweep(browser, url, vp360);
      const r412 = await runViewportSweep(browser, url, vp412);
      return [r360, r412];
    };
    const laneB = async () => {
      const r1440 = await runViewportSweep(browser, url, vp1440);
      // Keep 390px page open & reuse for interactive checks (0 extra HTML loads!)
      const r390 = await runViewportSweep(browser, url, vp390, { keepOpen: true });
      return [r1440, r390];
    };

    const [[r360, r412], [r1440, r390]] = await Promise.all([laneA(), laneB()]);
    mCtx = r390.ctx;
    const mPage = r390.page;
    const mErrors = r390.pageErrors;

    const allVpRuns = [r360, r390, r412, r1440];
    const sweepResults = allVpRuns.flatMap((r) => r.sweepResults);
    for (const r of allVpRuns) failures.push(...r.vpFailures);

    const canonicalTabIds = r390.tabs.length ? r390.tabs : r1440.tabs;
    const widthsTested = [vp360.width, vp390.width, vp412.width, vp1440.width];

    checks.viewportSweep = {
      total: sweepResults.length,
      passed: sweepResults.filter((r) => !r.overflow && !r.brokenImgs.length && !r.unhydratedSvgImgs.length).length,
      widthsTested,
      tabIds: canonicalTabIds,
      tabCount: canonicalTabIds.length,
      coveredPairs: sweepResults.map((r) => ({
        width: r.width,
        tab: r.tab,
        ok: !r.overflow && !r.brokenImgs.length && !r.unhydratedSvgImgs.length,
      })),
    };
    checks.mobileOverview = [r360.overviewAudit, r390.overviewAudit, r412.overviewAudit].filter(Boolean);
    if (r1440.desktopShoppingFold) checks.desktopShoppingFold = r1440.desktopShoppingFold;
    const rescueChecks = allVpRuns.map((r) => r.rescueCheck).filter(Boolean);
    if (rescueChecks.length) checks.rescueCard = rescueChecks;

    // 1b. Static raw-HTML media dedupe audit
    const rawHtml = fs.readFileSync(htmlPath, "utf8");
    const rasterUris = rawHtml.match(/data:image\/(?:webp|png|jpeg);base64,[A-Za-z0-9+/=]+/g) || [];
    const uniqueRaster = new Set(rasterUris);
    const dupUriCount = rasterUris.length - uniqueRaster.size;
    checks.mediaDedupe = {
      htmlBytes: Buffer.byteLength(rawHtml, "utf8"),
      rasterUriCount: rasterUris.length,
      uniqueRasterCount: uniqueRaster.size,
      duplicateRasterCount: dupUriCount,
    };
    if (dupUriCount > 0) {
      failures.push(`HTML 存在 ${dupUriCount} 处重复图片 Data URI（未完全去重）`);
    }

    // 2. Functional mobile interaction verification reusing the 390x844 page (clean localStorage state)
    await mPage.evaluate(() => {
      try { localStorage.clear(); } catch (_) {}
      document.documentElement.setAttribute("data-theme", "light");
    });
    await switchTabAndWait(mPage, "day-1");

    const d1Screen1 = await mPage.evaluate(() => {
      const mapEl = document.getElementById("d1-map");
      const firstItem = document.querySelector("#d1-timeline > .tl-item");
      const rect = firstItem ? firstItem.getBoundingClientRect() : null;
      return {
        hasPosterStage: Boolean(mapEl && mapEl.classList.contains("poster-stage")),
        mapCollapsed: Boolean(!mapEl || !mapEl.classList.contains("poster-stage") || mapEl.classList.contains("is-collapsed")),
        firstItemTop: rect ? Math.round(rect.top) : 9999,
        itemCount: document.querySelectorAll("#d1-timeline > .tl-item").length,
      };
    });
    checks.mobileDay1Screen1 = d1Screen1;
    if (!d1Screen1.mapCollapsed) failures.push("mobile-390 #day-1 手绘地图默认未收起");
    if (d1Screen1.itemCount > 0 && d1Screen1.firstItemTop >= 560) {
      failures.push(`mobile-390 #day-1 首站距顶 ${d1Screen1.firstItemTop}px >= 560px，未进入首屏`);
    }

    // Comprehensive primary navigation audit + P0-B independent hotspot destination coordinate parity
    const navOriginCheck = await mPage.evaluate(() => {
      const hasFixedOrigin = (u) => /[?&](origin|from)=/i.test(u);
      const isRealNavUrl = (u) => {
        if (!u || u === "#") return false;
        return /^(https?:\/\/|geo:|maps:|comgooglemaps:|amapuri:|baidumap:)/i.test(u.trim());
      };
      const hasDestination = (u) => {
        const s = u.trim();
        return /[?&](destination|daddr|to|q|query|dname|tname)=[^&]+/i.test(s) || /^https:\/\/maps\.apple\.com\/.*[?&]daddr=/i.test(s) || /^https?:\/\/(www\.)?google\.com\/maps\/dir\//i.test(s);
      };
      const parseNavDestCoords = (raw) => {
        try {
          const u = new URL(raw);
          const host = u.hostname.toLowerCase();
          // Google Maps: destination=LAT,LON
          const dest = u.searchParams.get("destination") || u.searchParams.get("daddr") || "";
          const gm = dest.match(/^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$/);
          if (gm) return { lat: Number(gm[1]), lon: Number(gm[2]), isAmap: false };
          // Amap: to=LON,LAT,Name
          const to = u.searchParams.get("to") || "";
          const am = to.match(/^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/);
          if (am && host.includes("amap")) return { lat: Number(am[2]), lon: Number(am[1]), isAmap: true };
        } catch (_) {}
        return null;
      };

      const badOrigin = [];
      const badMissingOrEmpty = [];
      const inspectUrl = (surface, raw) => {
        const u = (raw || "").trim();
        if (!isRealNavUrl(u) || !hasDestination(u)) {
          badMissingOrEmpty.push(`${surface}:${u ? "<invalid>" : "<empty>"}`);
          return;
        }
        if (hasFixedOrigin(u)) {
          badOrigin.push(`${surface}:fixed-origin`);
        }
      };

      // 1) Timeline stops
      const stopCards = [...document.querySelectorAll('.tl-item[data-item-kind="stop"]')];
      const stopPrimaryLinks = [...document.querySelectorAll('.tl-item[data-item-kind="stop"] a.nav-primary')];
      for (const a of stopPrimaryLinks) {
        inspectUrl("stop.nav-primary", a.dataset.webUrl || a.getAttribute("href") || "");
      }
      const tlNavItems = [...document.querySelectorAll(".tl-item[data-nav-url]")];
      for (const li of tlNavItems) {
        inspectUrl("tl-item.data-nav-url", li.dataset.navUrl || "");
      }

      // 2) Top "next-up" bar navigation button
      const activeNextUpBars = [...document.querySelectorAll(".next-up-bar:not(.all-done)")];
      const nextUpBtns = [];
      for (const bar of activeNextUpBars) {
        const btn = bar.querySelector("a.nu-nav-btn");
        if (btn) {
          nextUpBtns.push(btn);
          inspectUrl("next-up.nu-nav-btn", btn.dataset.webUrl || btn.getAttribute("href") || "");
        } else {
          badMissingOrEmpty.push("next-up:missing-nu-nav-btn");
        }
      }

      // 3) Meal pick cards
      const mealRows = [...document.querySelectorAll(".meal-pick-row")];
      const mealNavLinks = [...document.querySelectorAll(".meal-pick-row a.mp-nav-link")];
      for (const row of mealRows) {
        inspectUrl("meal.data-pick-nav", row.dataset.pickNav || "");
      }
      for (const a of mealNavLinks) {
        inspectUrl("meal.mp-nav-link", a.dataset.webUrl || a.getAttribute("href") || "");
      }

      // 4) Atlas hotspot legs & 5) Interactive map data from embedded app-data
      let appData = {};
      try {
        appData = JSON.parse(document.getElementById("app-data")?.textContent || "{}");
      } catch {
        appData = {};
      }

      const stopByDayAndId = new Map();
      let imapStopCount = 0;
      let imapGeoStopCount = 0;
      let imapExpectedRouteDays = 0;
      for (const day of (appData.imap && appData.imap.days) || []) {
        let dayMainGeo = 0;
        let dayOptLinkedGeo = 0;
        const dk = `day-${day.day_index}`;
        const byIdx = new Map((day.stops || []).map((s) => [s.index, s]));
        for (const s of day.stops || []) {
          imapStopCount++;
          if (s.stop_id) stopByDayAndId.set(`${dk}:${s.stop_id}`, s);
          inspectUrl(`imap.d${day.day_index}.s${s.index}`, (s.nav && s.nav.from_me_url) || "");
          if (s.lat != null && s.lon != null) {
            imapGeoStopCount++;
            if (!s.optional) dayMainGeo++;
            else {
              const lf = byIdx.get(s.link_from);
              const rj = byIdx.get(s.rejoin);
              if ((lf && lf.lat != null) || (rj && rj.lat != null)) dayOptLinkedGeo++;
            }
          }
        }
        if (dayMainGeo >= 2 || dayOptLinkedGeo > 0) imapExpectedRouteDays++;
      }

      let hotspotLegCount = 0;
      let hotspotCoordChecked = 0;
      const badHotspotTarget = [];
      const badHotspotCoords = [];
      for (const [dk, sheets] of Object.entries(appData.posters || {})) {
        for (const sh of sheets || []) {
          for (const leg of sh.legs || []) {
            hotspotLegCount++;
            const actualUrl = (leg.to_from_me_url || leg.url || "").trim();
            inspectUrl(`hotspot.${dk}.${leg.from}->${leg.to}`, actualUrl);
            const toSid = String(leg.to_stop_id || "").trim();
            const fromSid = String(leg.from_stop_id || "").trim();
            if (!toSid || !fromSid) {
              badHotspotTarget.push(`${dk}.${leg.from}->${leg.to}:missing-stop-id`);
              continue;
            }
            const targetStop = stopByDayAndId.get(`${dk}:${toSid}`);
            if (!targetStop) {
              badHotspotTarget.push(`${dk}.${leg.from}->${leg.to}:unknown-to_stop_id(${toSid})`);
              continue;
            }
            const expectedUrl = String((targetStop.nav && targetStop.nav.from_me_url) || "").trim();
            if (expectedUrl && actualUrl !== expectedUrl) {
              badHotspotTarget.push(`${dk}.${toSid}:nav-mismatch`);
            }
            if (leg.to_day_index != null && Number(leg.to_day_index) !== Number(targetStop.index)) {
              badHotspotTarget.push(`${dk}.${toSid}:day-index-mismatch(${leg.to_day_index}!=${targetStop.index})`);
            }
            // P0-B independent coordinate parity check:
            // Compare actual nav URL destination coords against BOTH leg.target_lat/lon AND targetStop.lat/lon
            const navCoords = parseNavDestCoords(actualUrl);
            const hasLegCoords = typeof leg.target_lat === "number" && typeof leg.target_lon === "number";
            const hasStopCoords = typeof targetStop.lat === "number" && typeof targetStop.lon === "number";
            if (hasLegCoords && hasStopCoords) {
              if (Math.abs(leg.target_lat - targetStop.lat) > 0.015 || Math.abs(leg.target_lon - targetStop.lon) > 0.015) {
                badHotspotCoords.push(`${dk}.${toSid}:leg-vs-stop-coord-mismatch`);
              }
            }
            if (navCoords && (hasLegCoords || hasStopCoords)) {
              hotspotCoordChecked++;
              const tol = navCoords.isAmap ? 0.012 : 0.002;
              if (hasLegCoords && (Math.abs(navCoords.lat - leg.target_lat) > tol || Math.abs(navCoords.lon - leg.target_lon) > tol)) {
                badHotspotCoords.push(`${dk}.${toSid}:nav-vs-leg-coord-mismatch`);
              }
              if (hasStopCoords && (Math.abs(navCoords.lat - targetStop.lat) > tol || Math.abs(navCoords.lon - targetStop.lon) > tol)) {
                badHotspotCoords.push(`${dk}.${toSid}:nav-vs-stop-coord-mismatch`);
              }
            } else if (hasStopCoords && !hasLegCoords) {
              badHotspotCoords.push(`${dk}.${toSid}:missing-leg-target-coords`);
            }
          }
        }
      }

      return {
        stopCardCount: stopCards.length,
        stopPrimaryLinkCount: stopPrimaryLinks.length,
        tlNavItemCount: tlNavItems.length,
        activeNextUpCount: activeNextUpBars.length,
        nextUpBtnCount: nextUpBtns.length,
        mealRowCount: mealRows.length,
        mealNavLinkCount: mealNavLinks.length,
        hotspotLegCount,
        hotspotCoordChecked,
        badHotspotTarget,
        badHotspotCoords,
        imapStopCount,
        imapGeoStopCount,
        imapExpectedRouteDays,
        badOrigin,
        badMissingOrEmpty,
      };
    });

    // Live-test opening first atlas hotspot modal if a leg-chip exists on day-1
    const hasD1Chip = await mPage.evaluate(() => Boolean(document.querySelector("#day-1 .leg-chip")));
    if (hasD1Chip) {
      const wasCollapsed = await mPage.evaluate(() =>
        Boolean(document.querySelector("#d1-map.poster-stage.is-collapsed"))
      );
      if (wasCollapsed) {
        const expBtn = await mPage.$("#d1-map .poster-expand-toggle");
        if (expBtn) {
          await expBtn.click();
          await nextFrames(mPage);
        }
      }
      const firstChip = await mPage.$("#day-1 .leg-chip");
      if (firstChip && (await firstChip.isVisible())) {
        await firstChip.scrollIntoViewIfNeeded().catch(() => {});
        await firstChip.click();
        await nextFrames(mPage);
        const modalNav = await mPage.evaluate(() => {
          const dlg = document.getElementById("leg-modal");
          const a = dlg ? dlg.querySelector("a.primary-nav-btn") : null;
          const u = a ? (a.dataset.webUrl || a.getAttribute("href") || "").trim() : "";
          const toSid = a ? (a.dataset.toStopId || "").trim() : "";
          const targetCard = toSid ? document.querySelector(`.tl-item[data-day-key="day-1"][data-stop-id="${CSS.escape(toSid)}"]`) : null;
          const expectedHref = targetCard ? (targetCard.dataset.navUrl || "").trim() : "";
          return { open: Boolean(dlg && dlg.open), href: u, toStopId: toSid, matchesTarget: !expectedHref || u === expectedHref };
        });
        navOriginCheck.hotspotModalLive = modalNav;
        if (!modalNav.open || !modalNav.href || /[?&](origin|from)=/i.test(modalNav.href) || !modalNav.matchesTarget) {
          failures.push(`手绘热区弹窗主导航异常：open=${modalNav.open}, toStopId=${modalNav.toStopId}, matchesTarget=${modalNav.matchesTarget}`);
        }
        await mPage.evaluate(() => document.getElementById("leg-modal")?.close());
        await nextFrames(mPage);
      }
      if (wasCollapsed) {
        const expBtn = await mPage.$("#d1-map .poster-expand-toggle");
        if (expBtn) {
          await expBtn.click();
          await nextFrames(mPage);
        }
      }
    }

    checks.navFromCurrentLocation = navOriginCheck;
    if (navOriginCheck.stopCardCount > 0 && navOriginCheck.stopPrimaryLinkCount !== navOriginCheck.stopCardCount) {
      failures.push(`站点主导航数量不匹配：${navOriginCheck.stopCardCount} 个站点卡片仅匹配 ${navOriginCheck.stopPrimaryLinkCount} 个主导航链接`);
    }
    if (navOriginCheck.mealRowCount > 0 && navOriginCheck.mealNavLinkCount !== navOriginCheck.mealRowCount) {
      failures.push(`餐厅导航数量不匹配：${navOriginCheck.mealRowCount} 个餐厅选项仅匹配 ${navOriginCheck.mealNavLinkCount} 个餐厅导航链接`);
    }
    if (navOriginCheck.activeNextUpCount > 0 && navOriginCheck.nextUpBtnCount !== navOriginCheck.activeNextUpCount) {
      failures.push(`顶部下一项导航按钮数量不匹配：${navOriginCheck.activeNextUpCount} 栏仅匹配 ${navOriginCheck.nextUpBtnCount} 按钮`);
    }
    if (navOriginCheck.badMissingOrEmpty.length) {
      failures.push(`存在空值或缺少目的地的导航链接：${navOriginCheck.badMissingOrEmpty.slice(0, 5).join(", ")}`);
    }
    if (navOriginCheck.badOrigin.length) {
      failures.push(`存在非当前位置出发的主导航链接：${navOriginCheck.badOrigin.slice(0, 5).join(", ")}`);
    }
    if (navOriginCheck.badHotspotTarget && navOriginCheck.badHotspotTarget.length) {
      failures.push(`地图热区目的站 ID 与导航目标不一致：${navOriginCheck.badHotspotTarget.slice(0, 5).join(", ")}`);
    }
    if (navOriginCheck.badHotspotCoords && navOriginCheck.badHotspotCoords.length) {
      failures.push(`地图热区独立坐标交叉核对失败：${navOriginCheck.badHotspotCoords.slice(0, 5).join(", ")}`);
    }

    // Meal single-select auto-hide + 2nd-restaurant select->cancel resets Next-Up navUrl check
    const multiMealSel = await mPage.evaluate(() => {
      const card = [...document.querySelectorAll(".meal-card")].find(
        (c) => c.querySelectorAll(".meal-pick-row").length >= 2
      );
      return card ? { id: card.id, dayId: card.dataset.dayKey } : null;
    });
    if (multiMealSel) {
      if (multiMealSel.dayId !== "day-1") {
        await switchTabAndWait(mPage, multiMealSel.dayId);
      }
      const prepMealNav = await mPage.evaluate((id) => {
        const c = document.getElementById(id);
        const rows = [...c.querySelectorAll(".meal-pick-row")];
        const siblings = [...c.parentElement.querySelectorAll(":scope > .tl-item")];
        return {
          baseNav: c.dataset.navUrl || "",
          pick0Nav: rows[0]?.dataset.pickNav || "",
          pick1Nav: rows[1]?.dataset.pickNav || "",
          priorIds: siblings.slice(0, siblings.indexOf(c)).map((li) => li.id),
        };
      }, multiMealSel.id);
      for (const pid of prepMealNav.priorIds) {
        await mPage.click(`#${pid} .stop-done-btn`);
      }
      await nextFrames(mPage);

      await mPage.click(`#${multiMealSel.id} .meal-pick-btn[data-pick-idx="1"]`);
      await nextFrames(mPage);
      const mealSel2 = await mPage.evaluate(({ id, dayId }) => {
        const c = document.getElementById(id);
        const rows = [...c.querySelectorAll(".meal-pick-row")];
        const nu = document.querySelector(`[data-nu-nav="${dayId}"]`);
        return {
          hasChoice: c.classList.contains("has-choice"),
          visibleRows: rows.filter((r) => getComputedStyle(r).display !== "none").length,
          swapVisible: !c.querySelector("[data-toggle-meal-alts]")?.hidden,
          cardNav: c.dataset.navUrl || "",
          nextUpNav: nu ? (nu.dataset.webUrl || nu.getAttribute("href") || "") : "",
        };
      }, multiMealSel);
      await mPage.click(`#${multiMealSel.id} .meal-pick-btn[data-pick-idx="1"]`);
      await nextFrames(mPage);
      const mealCancel = await mPage.evaluate(({ id, dayId }) => {
        const c = document.getElementById(id);
        const rows = [...c.querySelectorAll(".meal-pick-row")];
        const nu = document.querySelector(`[data-nu-nav="${dayId}"]`);
        return {
          hasChoice: c.classList.contains("has-choice"),
          visibleRows: rows.filter((r) => getComputedStyle(r).display !== "none").length,
          cardNav: c.dataset.navUrl || "",
          nextUpNav: nu ? (nu.dataset.webUrl || nu.getAttribute("href") || "") : "",
        };
      }, multiMealSel);
      const expDoneBtn = await mPage.$(`[data-expand-all-done="${multiMealSel.dayId}"]`);
      if (expDoneBtn && (await expDoneBtn.isVisible())) {
        await expDoneBtn.click();
        await nextFrames(mPage);
      }
      for (const pid of prepMealNav.priorIds.slice().reverse()) {
        await mPage.click(`#${pid} .dc-undo`);
      }
      await nextFrames(mPage);
      checks.mealSingleSelect = { ...mealSel2, select2nd: mealSel2, afterCancel: mealCancel };
      if (!mealSel2.hasChoice || mealSel2.visibleRows !== 1 || !mealSel2.swapVisible) {
        failures.push(`餐厅单选自动隐藏校验未通过：hasChoice=${mealSel2.hasChoice}, visibleRows=${mealSel2.visibleRows}`);
      }
      if (prepMealNav.pick1Nav && mealSel2.nextUpNav !== prepMealNav.pick1Nav) {
        failures.push("选中第二家餐厅后顶部下一项未更新导航目标");
      }
      if (mealCancel.hasChoice || mealCancel.cardNav !== prepMealNav.baseNav || mealCancel.nextUpNav !== prepMealNav.baseNav) {
        failures.push("取消第二家餐厅后顶部下一项未重置导航目标");
      }
      if (multiMealSel.dayId !== "day-1") {
        await switchTabAndWait(mPage, "day-1");
      }
    } else {
      checks.mealSingleSelect = {
        status: "NA",
        applicable: false,
        multiPickMealCount: 0,
        reason: "no_multi_pick_meal",
      };
    }

    // Optional 「跳过此站」 check when optional stops exist (handles locked-stop confirm dialog)
    const firstOpt = await mPage.evaluate(() => {
      const card = document.querySelector('.tl-item[data-optional="1"]');
      if (!card) return null;
      const btn = card.querySelector(".stop-skip-btn");
      return {
        id: card.id,
        dayKey: card.dataset.dayKey,
        stopId: card.dataset.stopId,
        hasLockWarn: Boolean(btn && btn.dataset.lockWarn),
      };
    });
    if (firstOpt) {
      if (firstOpt.dayKey !== "day-1") await switchTabAndWait(mPage, firstOpt.dayKey);
      let lockConfirmTested = false;
      let dismissedPreservedState = true;
      if (firstOpt.hasLockWarn) {
        lockConfirmTested = true;
        let sawDismissDialog = false;
        mPage.once("dialog", async (d) => {
          sawDismissDialog = true;
          await d.dismiss();
        });
        await mPage.click(`#${firstOpt.id} .stop-skip-btn`);
        await nextFrames(mPage);
        const stillUnskipped = await mPage.evaluate(({ id }) => {
          const c = document.getElementById(id);
          return Boolean(c && !c.classList.contains("is-skipped"));
        }, firstOpt);
        dismissedPreservedState = sawDismissDialog && stillUnskipped;
        if (!dismissedPreservedState) {
          failures.push(`锁定时段可选站取消确认弹窗后状态被误改（sawDialog=${sawDismissDialog}, stillUnskipped=${stillUnskipped}）`);
        }
        mPage.once("dialog", async (d) => {
          await d.accept();
        });
      }
      await mPage.click(`#${firstOpt.id} .stop-skip-btn`);
      await nextFrames(mPage);
      const skipRes = await mPage.evaluate(({ id, stopId }) => {
        const c = document.getElementById(id);
        const strip = c ? c.querySelector(".skip-bridge-strip") : null;
        const pack = typeof window.__travelExportTripPack === "function" ? window.__travelExportTripPack() : null;
        const rec = pack && Array.isArray(pack.checkins) ? pack.checkins.find((x) => x.stop_id === stopId) : null;
        return {
          isSkipped: Boolean(c && c.classList.contains("is-skipped")),
          bridgeVisible: Boolean(strip && getComputedStyle(strip).display !== "none"),
          exportedState: rec ? rec.state : null,
          hasVisitedAt: Boolean(rec && "visited_at" in rec),
        };
      }, firstOpt);
      checks.optionalSkipStop = {
        ...skipRes,
        hasLockWarn: firstOpt.hasLockWarn,
        lockConfirmTested,
        dismissedPreservedState,
      };
      if (!skipRes.isSkipped || !skipRes.bridgeVisible || skipRes.exportedState !== "skipped" || skipRes.hasVisitedAt) {
        failures.push(`可选站「跳过此站」校验未通过：${JSON.stringify(skipRes)}`);
      }
      await mPage.click(`#${firstOpt.id} .dc-undo`);
      await nextFrames(mPage);
      if (firstOpt.dayKey !== "day-1") await switchTabAndWait(mPage, "day-1");
    }

    // Consecutive done-item auto-collapse + grouping check
    if (d1Screen1.itemCount >= 2) {
      const firstTwoBtns = await mPage.evaluate(() =>
        [...document.querySelectorAll("#d1-timeline > .tl-item")]
          .slice(0, 2)
          .map((li) => li.id)
      );
      for (const liId of firstTwoBtns) {
        await mPage.click(`#${liId} .stop-done-btn`);
      }
      await nextFrames(mPage);
      const doneRes = await mPage.evaluate(() => ({
        groupBarCount: document.querySelectorAll("#d1-timeline .done-group-bar").length,
        groupedHiddenCount: document.querySelectorAll("#d1-timeline .tl-item.grouped-hidden").length,
      }));
      checks.doneAutoGroup = doneRes;
      if (doneRes.groupBarCount < 1 || doneRes.groupedHiddenCount < 2) {
        failures.push(`连续打卡自动归组未生效：${JSON.stringify(doneRes)}`);
      }
    } else {
      checks.doneAutoGroup = {
        status: "NA",
        applicable: false,
        day1ItemCount: d1Screen1.itemCount,
        reason: "fewer_than_2_day1_items",
      };
    }

    // Hash deep-link & accessibility skip-link check (#day-1 must not route to overview; #main-content must not blank page)
    const hashRes = await mPage.evaluate(() => {
      const checkHash = (h) => {
        location.hash = h;
        window.dispatchEvent(new HashChangeEvent("hashchange"));
        const activeIds = [...document.querySelectorAll(".page.active")].map((p) => p.id);
        return activeIds;
      };
      const aDay1 = checkHash("#day-1");
      const aSkip = checkHash("#main-content");
      const aOv = checkHash("#overview");
      return {
        day1Active: aDay1,
        skipActive: aSkip,
        overviewActive: aOv,
        ok:
          aDay1.length === 1 &&
          aDay1[0] === "day-1" &&
          aSkip.length === 1 &&
          aSkip[0] === "day-1" &&
          aOv.length === 1 &&
          aOv[0] === "overview",
      };
    });
    checks.hashRouting = hashRes;
    if (!hashRes.ok) {
      failures.push(`Hash 深链接或跳到正文路由异常：${JSON.stringify(hashRes)}`);
    }

    // Dark mode toggle check
    await mPage.click("#btn-theme-toggle");
    await nextFrames(mPage);
    const themeAfter = await mPage.evaluate(() => document.documentElement.getAttribute("data-theme"));
    checks.darkModeToggle = themeAfter;
    if (themeAfter !== "dark") failures.push(`深色模式切换失败（data-theme=${themeAfter}）`);

    // Offline Leaflet map check (require non-empty markers/polylines + ZERO unsolicited external traffic from page.goto through every viewport & map open)
    await switchTabAndWait(mPage, "map-view");
    if (navOriginCheck.imapGeoStopCount > 0) {
      await mPage.waitForFunction(
        () => {
          const canvas = document.getElementById("imap-canvas");
          const mk = document.querySelector("#imap-canvas .leaflet-marker-icon");
          if (!canvas || !mk) return false;
          const cr = canvas.getBoundingClientRect();
          const mr = mk.getBoundingClientRect();
          return (
            mr.width > 0 &&
            mr.height > 0 &&
            mr.left >= cr.left - 10 &&
            mr.right <= cr.right + 10 &&
            mr.top >= cr.top - 10 &&
            mr.bottom <= cr.bottom + 10
          );
        },
        null,
        { timeout: 2500 }
      ).catch(() => {});
    }
    await nextFrames(mPage);
    const mapRes = await mPage.evaluate(() => {
      const goLinks = [...document.querySelectorAll("#imap-stop-list a.im-go")];
      const badGo = [];
      for (const a of goLinks) {
        const u = (a.dataset.webUrl || a.getAttribute("href") || "").trim();
        if (!u || u === "#" || /[?&](origin|from)=/i.test(u)) badGo.push("bad-map-card-nav");
      }
      return {
        hasLeaflet: typeof window.L === "object",
        markers: document.querySelectorAll("#imap-canvas .leaflet-marker-icon").length,
        polylines: document.querySelectorAll("#imap-canvas path.leaflet-interactive").length,
        mapCardNavCount: goLinks.length,
        badMapCardNav: badGo,
      };
    });
    const firstMarker = await mPage.$("#imap-canvas .leaflet-marker-icon");
    if (firstMarker) {
      await firstMarker.scrollIntoViewIfNeeded().catch(() => {});
      await firstMarker.click({ force: true });
      await mPage.waitForSelector("#imap-canvas .leaflet-popup-content a", { timeout: 1500 }).catch(() => {});
      const popupNav = await mPage.evaluate(() => {
        const a = document.querySelector("#imap-canvas .leaflet-popup-content a");
        const u = a ? (a.dataset.webUrl || a.getAttribute("href") || "").trim() : "";
        return { found: Boolean(a), hasHref: Boolean(u), badOrigin: /[?&](origin|from)=/i.test(u) };
      });
      mapRes.firstPopupNav = popupNav;
      if (!popupNav.found || !popupNav.hasHref || popupNav.badOrigin) {
        failures.push(`互动地图标记弹窗导航链接异常：${JSON.stringify(popupNav)}`);
      }
    }
    const allExternalReqs = allVpRuns.flatMap((r) => r.externalRequests || []);
    mapRes.unsolicitedExternalRequests = allExternalReqs.length;
    checks.offlineMap = mapRes;
    if (!mapRes.hasLeaflet) failures.push("离线 Leaflet 未加载");
    if (allExternalReqs.length > 0) {
      failures.push(`离线加载或首访互动地图时未经用户切换即发起 ${allExternalReqs.length} 次外部网络请求（违背离线隐私承诺）`);
    }
    if (navOriginCheck.imapGeoStopCount > 0 && mapRes.markers < navOriginCheck.imapGeoStopCount) {
      failures.push(`互动地图存在 ${navOriginCheck.imapGeoStopCount} 个坐标站点，但实际仅渲染 ${mapRes.markers} 个标记（拒绝空地图假通过）`);
    }
    if (navOriginCheck.imapExpectedRouteDays > 0 && mapRes.polylines < navOriginCheck.imapExpectedRouteDays) {
      failures.push(`互动地图存在 ${navOriginCheck.imapExpectedRouteDays} 天连续路线坐标，但实际仅渲染 ${mapRes.polylines} 条折线`);
    }
    if (navOriginCheck.imapStopCount > 0 && mapRes.mapCardNavCount !== navOriginCheck.imapStopCount) {
      failures.push(`互动地图卡片导航数量不匹配：${navOriginCheck.imapStopCount} 个站点仅匹配 ${mapRes.mapCardNavCount} 个卡片导航链接`);
    }
    if (mapRes.badMapCardNav.length) {
      failures.push(`互动地图卡片存在异常导航链接（${mapRes.badMapCardNav.length} 处）`);
    }

    // Shopping & clerk lightbox check (if tab exists)
    const hasShopTab = await mPage.evaluate(() => Boolean(document.getElementById("shopping")));
    if (hasShopTab) {
      await switchTabAndWait(mPage, "shopping");
      const shopInfo = await mPage.evaluate(() => {
        const photoBtn = document.querySelector("#shopping .sc-photo-btn");
        const dayPages = [...document.querySelectorAll('.page[data-tab="itinerary"]')];
        const lastDay = dayPages[dayPages.length - 1];
        return {
          cardCount: document.querySelectorAll("#shopping .shop-card").length,
          hasPhotoBtn: Boolean(photoBtn),
          hasFinalTakehome: Boolean(lastDay && lastDay.querySelector(".takehome-recap")),
          hasPosterImg: Boolean(
            !document.getElementById("shop-poster-img") ||
              (document.getElementById("shop-poster-img").complete &&
                document.getElementById("shop-poster-img").naturalWidth > 0)
          ),
        };
      });
      if (shopInfo.hasPhotoBtn) {
        await mPage.click("#shopping .sc-photo-btn");
        await nextFrames(mPage);
        shopInfo.lightboxOpen = await mPage.evaluate(() => {
          const dlg = document.getElementById("product-lightbox");
          return Boolean(dlg && dlg.open && document.getElementById("plb-clerk-local")?.textContent?.trim());
        });
        if (!shopInfo.lightboxOpen) failures.push("商品图「指图问店员」灯箱未能正常弹出");
        await mPage.evaluate(() => {
          const dlg = document.getElementById("product-lightbox");
          if (dlg) {
            if (typeof dlg.close === "function" && dlg.open) dlg.close();
            else dlg.removeAttribute("open");
          }
        });
        await nextFrames(mPage);
      }
      checks.shopping = shopInfo;
      if (!shopInfo.hasFinalTakehome) failures.push("最后一天缺少「旅途收官 · 推荐带回国好物」货架");
      if (!shopInfo.hasPosterImg) failures.push("购物清单 1280 长图未正确解码");
    }

    // Privacy / hidden trip-data & app-data / ALL DOM links / visible body text URLs / multi-tel / media download audit (P0-E + P2 redaction)
    const v5Audit = await mPage.evaluate(() => {
      const tripDataText = document.getElementById("trip-data")?.textContent || "{}";
      let tripDataObj = {};
      try { tripDataObj = JSON.parse(tripDataText); } catch { tripDataObj = {}; }
      const tripDataKeys = Object.keys(tripDataObj);
      const appDataText = document.getElementById("app-data")?.textContent || "{}";
      const appDataHasManageUrl = /official_manage_url/i.test(appDataText);
      let appDataObj = {};
      try { appDataObj = JSON.parse(appDataText); } catch { appDataObj = {}; }

      const NAV_HOSTS = new Set([
        "maps.google.com", "maps.app.goo.gl", "maps.apple.com",
        "uri.amap.com", "ditu.amap.com", "surl.amap.com",
      ]);
      const NAV_PARAM_ALLOWLIST = new Set([
        "api", "origin", "destination", "travelmode", "query", "q",
        "from", "to", "mode", "callnative", "src", "name", "t",
        "ll", "saddr", "daddr", "dirflg", "position", "coordinate", "keyword",
        "center", "zoom", "z", "map_action", "basemap", "layer",
      ]);
      const ALLOWED_PUBLIC_FLIGHT_QUERY = /^https:\/\/www\.umetrip\.com\/mskyweb\/fs\/fc\.do\?flightNo=[A-Za-z0-9]+(&date=\d{4}-\d{2}-\d{2})?$/i;
      const PRIVATE_PATH_RE = /(?:^|\/)(?:manage|mybooking|my-booking|mybookings|my-trips|mytrips|my-orders|myorders|myreservations|account|profile|voucher|vouchers|pnr|eticket|e-ticket|receipt|invoice|boardingpass|boarding-pass|check-in|order|orders|reservation|reservations|booking|bookings|itinerary)(?:\/|$|\.)/i;
      const INLINE_SECRET_RE = /(?:^|[-_/])(?:pnr|conf|ord|order|bk|booking|res|ticket|etkt|token|auth|locator)[=_-][A-Za-z0-9]{4,}/i;
      const ORDER_CODE_SEG_RE = /(?:^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^\d{5,}$|^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9_-]{5,}$|^[A-Z][A-Z0-9_-]{5,}$)/;

      function decodeIter(s) {
        let cur = String(s || "");
        for (let i = 0; i < 3; i++) {
          try {
            const nxt = decodeURIComponent(cur);
            if (nxt === cur) break;
            cur = nxt;
          } catch {
            break;
          }
        }
        return cur;
      }

      function classifyPublicUrlIssue(rawUrl) {
        if (!rawUrl) return null;
        let u;
        try {
          u = new URL(rawUrl);
        } catch {
          return { host: "<invalid>", reason: "malformed-url" };
        }
        const host = (u.hostname || "<unknown>").toLowerCase();
        const decodedPath = decodeIter(u.pathname || "");
        const segs = decodedPath.split("/").filter(Boolean);
        let sawOrderStem = false;
        for (const seg of segs) {
          const stem = seg.replace(/\.(?:html?|php|aspx?|jsp|do|pdf|png|jpe?g|webp|txt|csv|ics|pkpass|docx?)$/i, "");
          if (INLINE_SECRET_RE.test(seg)) return { host, reason: "inline-secret-path" };
          if (PRIVATE_PATH_RE.test("/" + seg)) {
            if (/^(?:manage|mybooking|my-booking|mybookings|my-trips|mytrips|my-orders|myorders|myreservations|account|profile|voucher|vouchers|pnr|eticket|e-ticket|receipt|invoice|boardingpass|boarding-pass|check-in)$/i.test(stem)) {
              return { host, reason: "private-path" };
            }
            sawOrderStem = true;
            continue;
          }
          if (sawOrderStem && (ORDER_CODE_SEG_RE.test(stem) || /\.pdf$/i.test(seg))) {
            return { host, reason: "order-code-path" };
          }
        }
        if (!/\?/.test(rawUrl)) return null;
        if (ALLOWED_PUBLIC_FLIGHT_QUERY.test(rawUrl)) return null;
        const isNav = NAV_HOSTS.has(host) || ((host === "google.com" || host === "www.google.com") && u.pathname.startsWith("/maps"));
        if (!isNav) return { host, reason: "disallowed-query" };
        for (const [k] of u.searchParams.entries()) {
          if (!NAV_PARAM_ALLOWLIST.has(k.toLowerCase())) {
            return { host, reason: "disallowed-nav-param" };
          }
        }
        return null;
      }

      // P2 redaction: NEVER record raw URL or secret strings; only field, label/host, reason!
      const badQueryLinks = [];
      const textEntries = [];
      const recordIssue = (field, issue) => {
        if (!issue) return;
        badQueryLinks.push(`${field}:${issue.host}(${issue.reason})`);
      };

      const urlRe = /https?:\/\/[^\s"'<>）)】\]，,；;]+/gi;

      // 1) Scan all DOM a[href]
      for (const a of document.querySelectorAll("a[href]")) {
        const href = (a.dataset.webUrl || a.getAttribute("href") || "").trim();
        if (!/^https?:\/\//i.test(href)) continue;
        recordIssue("dom.a", classifyPublicUrlIssue(href));
      }

      // 2) P0-E: Collect ALL visible & hidden body text nodes (excluding script/style) for plain-text URL & secret scan!
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const pTag = node.parentElement ? node.parentElement.tagName.toLowerCase() : "";
        if (pTag === "script" || pTag === "style") continue;
        const txt = node.nodeValue || "";
        if (!txt.trim()) continue;
        const secId = node.parentElement?.closest("[id]")?.id || pTag || "body";
        textEntries.push([`bodyText#${secId}`, txt]);
        if (!/https?:\/\//i.test(txt)) continue;
        const ms = txt.match(urlRe);
        if (!ms) continue;
        for (const m of ms) {
          recordIssue(`bodyText#${secId}`, classifyPublicUrlIssue(m));
        }
      }

      // 2b) Scan relevant DOM attributes across all elements for sensitive IDs / labeled secrets / leaky URLs
      const _SCAN_ATTR_NAMES = new Set(["aria-label", "title", "alt", "placeholder", "value"]);
      const _SKIP_DATA_ATTRS = new Set(["data-media-id", "data-media-href", "data-media-src"]);
      for (const el of document.querySelectorAll("*")) {
        const tag = el.tagName ? el.tagName.toLowerCase() : "";
        if (tag === "script" || tag === "style") continue;
        const secId = el.id || el.closest("[id]")?.id || tag || "dom";
        for (const attr of el.attributes || []) {
          const name = String(attr.name || "").toLowerCase();
          if (!name) continue;
          if (_SKIP_DATA_ATTRS.has(name)) continue;
          if (!(name.startsWith("data-") || _SCAN_ATTR_NAMES.has(name))) continue;
          const val = String(attr.value || "").trim();
          if (!val || val.startsWith("data:image/")) continue;
          textEntries.push([`domAttr#${secId}[${name}]`, val]);
          if (/https?:\/\//i.test(val)) {
            const ms = val.match(urlRe) || [];
            for (const m of ms) {
              recordIssue(`domAttr#${secId}[${name}]`, classifyPublicUrlIssue(m));
            }
          }
        }
      }

      // 3) Collect #trip-data for URL & secret scan
      textEntries.push(["tripData", tripDataText]);
      const tdUrls = tripDataText.match(urlRe) || [];
      let tripDataHasLeakyUrl = false;
      for (const m of tdUrls) {
        const iss = classifyPublicUrlIssue(m);
        if (iss) {
          tripDataHasLeakyUrl = true;
          recordIssue("tripData", iss);
        }
      }

      // 4) Recursively collect every string in #app-data (excluding media data URIs)
      const walkApp = (val, p) => {
        if (p === "media") return;
        if (typeof val === "string") {
          if (val.trim()) textEntries.push([`appData.${p}`, val]);
          const ms = val.match(urlRe);
          if (ms) {
            for (const m of ms) {
              recordIssue(`appData.${p}`, classifyPublicUrlIssue(m));
            }
          }
        } else if (Array.isArray(val)) {
          for (let i = 0; i < val.length; i++) walkApp(val[i], `${p}[${i}]`);
        } else if (val && typeof val === "object") {
          for (const [k, v] of Object.entries(val)) walkApp(v, p ? `${p}.${k}` : k);
        }
      };
      walkApp(appDataObj, "");

      const telLinks = [...document.querySelectorAll('a.brief-tel-pill[href^="tel:"]')];
      const badTelLinks = telLinks
        .map((a) => a.getAttribute("href") || "")
        .filter((h) => !/^tel:\+?\d{3,16}$/.test(h));

      const unhydratedDownloads = [...document.querySelectorAll("a[data-media-href]")]
        .filter((a) => {
          const h = a.getAttribute("href") || "";
          return !h.startsWith("data:image/");
        })
        .map((a) => a.dataset.mediaHref);

      const hasLuggageBar = Boolean(document.getElementById("shop-luggage-bar"));
      const hasLuggageData = Boolean(appDataObj.luggage);
      const hasPassFold = Boolean(document.querySelector("[data-pass-breakeven]"));
      const hasQueuePill = Boolean(document.querySelector("[data-nu-queue]"));
      const hasQueueData = Boolean(document.querySelector(".tl-item[data-max-queue-utc]"));

      return {
        tripDataKeys,
        tripDataHasQueryUrl: tripDataHasLeakyUrl,
        appDataHasManageUrl,
        badQueryLinks,
        textEntries,
        telCount: telLinks.length,
        badTelLinks,
        unhydratedDownloads,
        hasLuggageBar,
        hasLuggageData,
        hasPassFold,
        hasQueuePill,
        hasQueueData,
      };
    });
    const labeledSecrets = [];
    const attributeLeaks = [];
    for (const [field, txt] of v5Audit.textEntries || []) {
      const hits = scanPublicTextSecrets(field, txt);
      if (hits.length) {
        labeledSecrets.push(...hits);
        if (field.startsWith("domAttr#")) attributeLeaks.push(...hits);
      }
    }
    delete v5Audit.textEntries;
    v5Audit.labeledSecrets = labeledSecrets;
    v5Audit.attributeLeaks = attributeLeaks;
    checks.v5PrivacyAndComponents = v5Audit;
    const privLeaks = [
      ...(v5Audit.badQueryLinks || []),
      ...(v5Audit.labeledSecrets || []),
      ...(v5Audit.tripDataHasQueryUrl ? ["tripData:queryUrl"] : []),
      ...(v5Audit.appDataHasManageUrl ? ["appData:official_manage_url"] : []),
      ...(v5Audit.tripDataKeys.filter((k) => k !== "search_index").map((k) => `tripData:${k}`)),
    ];
    checks.privacy = {
      ok: privLeaks.length === 0,
      leakCount: privLeaks.length,
      leaks: privLeaks,
    };
    if (v5Audit.tripDataKeys.some((k) => k !== "search_index") || v5Audit.tripDataHasQueryUrl) {
      failures.push(`隐藏 trip-data 未最小化或含敏感链接：keys=${v5Audit.tripDataKeys.join(",")}`);
    }
    if (v5Audit.appDataHasManageUrl) {
      failures.push("app-data 中存在未清理的 official_manage_url 字段");
    }
    if (v5Audit.badQueryLinks.length) {
      failures.push(`检测到敏感或非公开外链（已脱敏）：${v5Audit.badQueryLinks.slice(0, 5).join(", ")}`);
    }
    if (v5Audit.labeledSecrets.length) {
      failures.push(`检测到正文或数据中残留敏感编号标签（已脱敏）：${v5Audit.labeledSecrets.slice(0, 5).join(", ")}`);
    }
    if (v5Audit.badTelLinks.length) {
      failures.push(`存在畸形或拼接的 tel: 拨号链接：${v5Audit.badTelLinks.join(", ")}`);
    }
    if (v5Audit.unhydratedDownloads.length) {
      failures.push(`媒体下载链接未注入真实 Data URI：${v5Audit.unhydratedDownloads.join(", ")}`);
    }
    if (v5Audit.hasLuggageBar !== v5Audit.hasLuggageData) {
      failures.push("随身行李称重条未遵守「有数才显」规则");
    }
    if (v5Audit.hasQueuePill && !v5Audit.hasQueueData) {
      failures.push("排队余量胶囊在无数据时被渲染");
    }

    // If transit pass folds exist, expand them on mobile 390 and confirm 0 horizontal overflow
    if (v5Audit.hasPassFold) {
      await switchTabAndWait(mPage, "prep");
      const passOver = await mPage.evaluate(() => {
        document.querySelectorAll('#prep details[data-pass-breakeven]').forEach((d) => d.setAttribute("open", ""));
        return { cw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth };
      });
      checks.expandedPassFoldOverflow = passOver;
      if (passOver.sw > passOver.cw) {
        failures.push(`mobile-390 展开通票回本线后横向溢出（sw=${passOver.sw} > cw=${passOver.cw}）`);
      }
    }

    // EN UI Leak Diagnostic (non-blocking warning so legitimate bilingual user content never blocks verify)
    const enAudit = await mPage.evaluate(() => {
      const htmlLang = (document.documentElement.lang || "").toLowerCase();
      let appObj = {};
      let tripObj = {};
      try { appObj = JSON.parse(document.getElementById("app-data")?.textContent || "{}"); } catch (_) {}
      try { tripObj = JSON.parse(document.getElementById("trip-data")?.textContent || "{}"); } catch (_) {}
      const isEn = htmlLang.startsWith("en") || String(appObj.lang || "").toLowerCase().startsWith("en");
      if (!isEn) return { applicable: false, leaks: [] };
      const leakRe = /(手绘地图预览|手绘路线图|放大查看|包装图|减少购买数量|增加购买数量|纯地图|完整长图|1280\s*长图|值得购物清单高清图片|Google\s*地图|Apple\s*地图|高德地图|高德导航|Google\s*导航|Apple\s*导航|按耗时上界倒推|最晚离开待核实|已核实班次时刻|目的地行前速查|带回国|打印\s*\/\s*存\s*PDF|打印当前页|打印全本行程|拨打|关闭应急卡|仅勾选已实际乘飞|随身行李限重|最晚发车|暂无法判断是否回本|恰好持平|不好意思，请问这个商品|轻装直飞返程|当日返程|酒店官方信息|按需切换|离线旅行指南|·\s*路程|·\s*缓冲|预约到达|计划到达|通票缺少有效|缺少票价或币种|存在跨币种路段|路段时刻未知|删去非必去站后缺少|航班请按航司|导航起终点待核实|D\d+\s*(?:美食|备选))/;
      const cjkDurRe = /\d+\s*分钟?/;
      const leaks = [];
      if (document.title && leakRe.test(document.title)) {
        leaks.push(`title:${document.title.slice(0, 60)}`);
      }
      const skipCls = new Set([
        "stop-local", "local-sign", "it-local", "pick-local", "plb-local", "dc-name",
        "action-p", "stop-sub", "pick-spec", "rescue-local", "stop-title-col",
        "folio-main", "info-card", "transit-txt", "opt-note",
      ]);
      for (const el of document.querySelectorAll("*")) {
        const tag = el.tagName ? el.tagName.toLowerCase() : "";
        if (tag === "script" || tag === "style" || tag === "svg") continue;
        const isProtected =
          el.closest('[translate="no"]') ||
          [...(el.classList || [])].some((c) => skipCls.has(c)) ||
          Boolean(el.closest(".stop-title-col, .folio-main, .info-card, .transit-txt"));
        if (!isProtected) {
          for (const attr of ["aria-label", "alt", "title", "placeholder"]) {
            const val = el.getAttribute(attr);
            if (val && leakRe.test(val)) leaks.push(`attr[${attr}]:${val.slice(0, 60)}`);
          }
          for (const nd of el.childNodes) {
            if (nd.nodeType === 3) {
              const txt = (nd.nodeValue || "").trim();
              if (txt && leakRe.test(txt)) leaks.push(`text[${tag}]:${txt.slice(0, 60)}`);
            }
          }
        }
      }
      if (appObj.clerk_phrase && leakRe.test(String(appObj.clerk_phrase.zh || ""))) {
        leaks.push(`clerk_phrase.zh:${String(appObj.clerk_phrase.zh).slice(0, 50)}`);
      }
      for (const it of tripObj.search_index || []) {
        if (it && typeof it.tag === "string" && leakRe.test(it.tag)) leaks.push(`search.tag:${it.tag}`);
      }
      for (const d of (appObj.imap && appObj.imap.days) || []) {
        for (const s of d.stops || []) {
          const nav = s && s.nav;
          if (nav && (leakRe.test(String(nav.primary_label || "")) || leakRe.test(String(nav.secondary_label || "")))) {
            leaks.push(`imap.nav:${nav.primary_label}/${nav.secondary_label}`);
          }
        }
      }
      for (const sheets of Object.values(appObj.posters || {})) {
        for (const sh of sheets || []) {
          for (const leg of sh.legs || []) {
            if (leakRe.test(String(leg.nav_label || ""))) leaks.push(`poster.nav_label:${leg.nav_label}`);
            if (leakRe.test(String(leg.navigation_note || ""))) leaks.push(`poster.navigation_note:${leg.navigation_note}`);
            if (cjkDurRe.test(String(leg.duration || ""))) leaks.push(`poster.duration:${leg.duration}`);
            for (const st of leg.steps || []) {
              if (st && leakRe.test(String(st.nav_label || ""))) leaks.push(`poster.step.nav_label:${st.nav_label}`);
            }
            const dl = leg.deadline;
            if (dl && typeof dl === "object") {
              if (leakRe.test(String(dl.display || ""))) leaks.push(`poster.deadline.display:${dl.display}`);
              if (leakRe.test(String(dl.anchor_label || ""))) leaks.push(`poster.deadline.anchor:${dl.anchor_label}`);
              if (leakRe.test(String(dl.verification_badge || ""))) leaks.push(`poster.deadline.badge:${dl.verification_badge}`);
              if (leakRe.test(String(dl.explanation || ""))) leaks.push(`poster.deadline.explanation:${String(dl.explanation).slice(0, 60)}`);
            }
          }
        }
      }
      return { applicable: true, leaks: [...new Set(leaks)].slice(0, 20) };
    });
    checks.enUiLeakGate = enAudit;
    if (enAudit.applicable && enAudit.leaks.length) {
      warnings.push(`EN 模式疑似中文 UI 文案（非阻断提示）：${enAudit.leaks.slice(0, 6).join(", ")}`);
    }

    // Print Media Check: active page prints (not forced to #prep), print-all shows pages, Dark Mode uses dark readable ink (no hardcoded exact hex values)
    await switchTabAndWait(mPage, "day-1");
    await mPage.setViewportSize({ width: 1280, height: 900 });
    await mPage.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
    await mPage.emulateMedia({ media: "print" });
    const printCheck = await mPage.evaluate(() => {
      const d1 = document.getElementById("day-1");
      const prep = document.getElementById("prep");
      const cockpit = d1 ? d1.querySelector(".day-cockpit") : null;
      const rail = d1 ? d1.querySelector(".day-side-rail") : null;
      const bodyColor = getComputedStyle(document.body).color;
      const rgbMatch = bodyColor.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
      const luma = rgbMatch
        ? 0.2126 * Number(rgbMatch[1]) + 0.7152 * Number(rgbMatch[2]) + 0.0722 * Number(rgbMatch[3])
        : 0;
      const singleOk = {
        day1Visible: d1 ? getComputedStyle(d1).display !== "none" : false,
        prepHidden: prep ? getComputedStyle(prep).display === "none" : true,
        cockpitStacked: cockpit ? getComputedStyle(cockpit).display !== "grid" : true,
        railStatic: rail ? getComputedStyle(rail).position !== "sticky" && getComputedStyle(rail).position !== "fixed" : true,
        darkInkReset: luma < 128,
        bodyColor,
      };
      document.body.classList.add("print-all");
      const ov = document.getElementById("overview");
      const mv = document.getElementById("map-view");
      const printAllOk = {
        allPagesVisible: Boolean((!ov || getComputedStyle(ov).display !== "none") && (!d1 || getComputedStyle(d1).display !== "none") && (!prep || getComputedStyle(prep).display !== "none")),
        mapHidden: mv ? getComputedStyle(mv).display === "none" : true,
      };
      document.body.classList.remove("print-all");
      return Object.assign(singleOk, printAllOk);
    });
    await mPage.emulateMedia({ media: "screen" });
    await mPage.evaluate(() => document.documentElement.removeAttribute("data-theme"));
    checks.printMediaActivePage = printCheck;
    if (!printCheck.day1Visible || !printCheck.prepHidden || !printCheck.darkInkReset || !printCheck.allPagesVisible) {
      failures.push(`@media print 异常（${JSON.stringify(printCheck)}）`);
    }

    if (mErrors.length) failures.push(`mobile-390 JS 运行错误：${mErrors.join("; ")}`);
    await mCtx.close();
    mCtx = null;
  } finally {
    if (mCtx) await mCtx.close().catch(() => {});
    await browser.close();
  }

  checks.verifyTiming = {
    htmlLoadCount: 4,
    elapsedMs: Date.now() - t0,
  };

  const out = {
    ok: failures.length === 0,
    target: htmlPath,
    checks,
    warnings,
    failures,
  };
  console.log(JSON.stringify(out, null, 2));
  if (!out.ok) process.exitCode = 1;
}

module.exports = { scanPublicTextSecrets };

if (require.main === module) {
  run().catch((err) => {
    console.error(err.message || err);
    process.exitCode = 1;
  });
}
