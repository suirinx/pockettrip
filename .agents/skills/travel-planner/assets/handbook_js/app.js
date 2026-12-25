/* Main offline handbook controller — consumes __HB.{media,clock,checkin,meal,luggage,ledger}. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.app = factory();
})(function () {
  function initHandbook(HB) {
    const mediaMod = HB.media;
    const i18nMod = HB.i18n || {
      isEnLang: (l) => String(l || "").toLowerCase().startsWith("en"),
      localizeProviderLabel: (lbl) => String(lbl || ""),
      createTranslator: () => (k) => String(k),
    };
    const storageMod = HB.storage;
    const routerMod = HB.router;
    const clockMod = HB.clock;
    const checkinMod = HB.checkin;
    const mealMod = HB.meal;
    const luggageMod = HB.luggage;
    const ledgerMod = HB.ledger;
    const tripPackMod = HB.tripPack;

    // Parse #app-data ONCE for the entire app (media, posters, imap, products, solo ledger, config)
    let appData = {};
    try {
      appData = JSON.parse(document.getElementById("app-data")?.textContent || "{}");
    } catch (_) {
      appData = {};
    }

    const appLang = String(appData.lang || document.documentElement.lang || "zh").trim();
    const isEn = i18nMod.isEnLang(appLang);
    const t = i18nMod.createTranslator(appLang, appData.i18n);

    let uiStorageState = { status: "saved", error: "", dirtyCount: 0 };
    let ledgerStorageState = { status: "saved", error: "", dirtyCount: 0 };
    function getCombinedStorageStatus() {
      const uiCur = localStorage && typeof localStorage.getStatus === "function" ? localStorage.getStatus() : uiStorageState;
      const lgCur = ledgerStorage && typeof ledgerStorage.getStatus === "function" ? ledgerStorage.getStatus() : ledgerStorageState;
      if (storageMod && typeof storageMod.combineStorageStatuses === "function") {
        return storageMod.combineStorageStatuses(uiCur, lgCur);
      }
      return uiCur;
    }
    function renderStorageBanner(stInfo) {
      const el = document.getElementById("storage-warn-banner");
      const msgEl = document.getElementById("storage-warn-msg");
      if (!el || !msgEl) return;
      const combined = stInfo && stInfo.uiStatus !== undefined ? stInfo : getCombinedStorageStatus();
      const st = combined && combined.status ? combined.status : "saved";
      if (st === "corrupt") {
        msgEl.textContent = t("storage_corrupt");
        el.classList.add("show");
      } else if (st === "quota-exceeded") {
        msgEl.textContent = t("storage_quota");
        el.classList.add("show");
      } else if (st === "session-only") {
        msgEl.textContent = t("storage_session_only");
        el.classList.add("show");
      } else {
        el.classList.remove("show");
      }
    }
    const localStorage = storageMod
      ? storageMod.createSafeStorage(() => window.localStorage, {
          onStatusChange: (info) => {
            uiStorageState = info || uiStorageState;
            renderStorageBanner();
          },
        })
      : window.localStorage;
    const ledgerStorage =
      storageMod && typeof storageMod.createStrictLedgerStorage === "function"
        ? storageMod.createStrictLedgerStorage(() => window.localStorage, {
            onStatusChange: (info) => {
              ledgerStorageState = info || ledgerStorageState;
              renderStorageBanner();
            },
          })
        : window.localStorage;
    if (localStorage && typeof localStorage.getStatus === "function") uiStorageState = localStorage.getStatus();
    if (ledgerStorage && typeof ledgerStorage.getStatus === "function") ledgerStorageState = ledgerStorage.getStatus();
    renderStorageBanner();
    document.getElementById("storage-warn-close")?.addEventListener("click", () => {
      document.getElementById("storage-warn-banner")?.classList.remove("show");
    });
    window.__travelStorageStatus = () => getCombinedStorageStatus();

    const mediaTable = appData.media || {};
    const prodImgs = appData.prod_imgs || {};
    const resolveMedia = (idOrSrc) => mediaMod.resolveMedia(mediaTable, idOrSrc) || prodImgs[idOrSrc] || "";

    // Synchronously hydrate all deduplicated <img>, SVG <image>, and <a data-media-href>
    mediaMod.hydrateMedia(document, mediaTable, prodImgs);

    const pages = [...document.querySelectorAll(".page")];
    const pills = [...document.querySelectorAll(".nav-pill")];
    const mobBtns = [...document.querySelectorAll("#mobile-bar button[data-jump]")];
    const storageKey = String(appData.storage_key || "travel-chk-trip");
    const canonicalTripId = String(appData.trip_id || (appData.solo_ledger && appData.solo_ledger.trip_id) || "");
    const legacyTripIds = Array.isArray(appData.legacy_trip_ids) ? appData.legacy_trip_ids : [];
    const progressLockName = "travel-progress:" + storageKey;
    const pendingProgressDeltas = Object.create(null);
    let progressCommitChain = Promise.resolve();
    const catLabel = (c) =>
      typeof i18nMod.localizeLedgerCategory === "function"
        ? i18nMod.localizeLedgerCategory(c, appLang)
        : String(c || "");

    function readEffectiveMap(secKey, fallbackMap) {
      if (tripPackMod && typeof tripPackMod.readEffectiveProgressMap === "function") {
        return tripPackMod.readEffectiveProgressMap(localStorage, secKey, pendingProgressDeltas, fallbackMap);
      }
      try {
        const parsed = JSON.parse(localStorage.getItem(secKey) || "null");
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
      } catch (_) {}
      return Object.assign({}, fallbackMap || {});
    }

    function enqueueProgressMutation(secKey, fallbackGetter, mutator, onSettled) {
      const run = async () => {
        if (tripPackMod && typeof tripPackMod.mutateProgressSectionLocked === "function") {
          const res = await tripPackMod.mutateProgressSectionLocked(
            localStorage,
            progressLockName,
            secKey,
            mutator,
            {
              pendingDeltas: pendingProgressDeltas,
              fallbackMap: typeof fallbackGetter === "function" ? fallbackGetter() : {},
            }
          );
          if (typeof onSettled === "function") onSettled(res);
          renderStorageBanner();
          return res;
        }
        const cur = typeof fallbackGetter === "function" ? Object.assign({}, fallbackGetter()) : {};
        const out = mutator(cur) || {};
        const nextMap = out.map || cur;
        try {
          if (out.clearSection) localStorage.removeItem(secKey);
          else localStorage.setItem(secKey, JSON.stringify(nextMap));
        } catch (_) {}
        const fallbackRes = { ok: true, persisted: true, map: nextMap, persistErrors: [] };
        if (typeof onSettled === "function") onSettled(fallbackRes);
        renderStorageBanner();
        return fallbackRes;
      };
      const p = progressCommitChain.then(run, run);
      progressCommitChain = p.catch(() => {});
      return p;
    }
    window.__travelFlushProgressQueue = () => progressCommitChain;

    // One-time localStorage migration: legacy title-prefix, positional keys, AND explicit legacy_trip_ids
    (() => {
      try {
        const migFlag = storageKey + "-migrated-v5";
        if (!localStorage.getItem(migFlag)) {
          const lmap = appData.legacy_key_map && typeof appData.legacy_key_map === "object" ? appData.legacy_key_map : {};
          const candidates = [];
          if (lmap.old_storage_key) candidates.push(String(lmap.old_storage_key));
          if (lmap.old_title_prefix) candidates.push("travel-chk-" + String(lmap.old_title_prefix).slice(0, 24));
          if (appData.legacy_storage_key) candidates.push(String(appData.legacy_storage_key));
          for (const lid of legacyTripIds) {
            if (lid) candidates.push("travel-chk-" + String(lid));
          }
          const oldKeys = [...new Set(candidates.filter((k) => k && k !== storageKey))];
          const stopMap = lmap.stops && typeof lmap.stops === "object" ? lmap.stops : {};
          const mealMap = lmap.meals && typeof lmap.meals === "object" ? lmap.meals : {};
          const pickMap = lmap.meal_picks && typeof lmap.meal_picks === "object" ? lmap.meal_picks : {};
          const shopMap = lmap.shopping && typeof lmap.shopping === "object" ? lmap.shopping : {};
          const doneMap = Object.assign({}, stopMap, mealMap);

          const remapEntries = (obj, keyMap, valueMapper) => {
            const out = {};
            for (const [k, v] of Object.entries(obj)) {
              const nk = keyMap && keyMap[k] ? keyMap[k] : k;
              out[nk] = valueMapper ? valueMapper(nk, v) : v;
            }
            return out;
          };
          const mapMealPickVal = (newMealKey, val) => {
            if (typeof val === "number" || (typeof val === "string" && /^\d+$/.test(val))) {
              const cand = pickMap[`${newMealKey}:${val}`];
              if (cand) return cand;
            }
            return val;
          };
          const migrateSuffix = (oldBase, suffix, keyMap, valueMapper) => {
            const dstKey = storageKey + suffix;
            if (localStorage.getItem(dstKey)) return;
            const raw = localStorage.getItem(oldBase + suffix);
            if (!raw) return;
            try {
              const parsed = JSON.parse(raw);
              if (!parsed || typeof parsed !== "object") return;
              localStorage.setItem(dstKey, JSON.stringify(remapEntries(parsed, keyMap, valueMapper)));
            } catch (_) {}
          };
          const remapInPlace = (suffix, keyMap, valueMapper) => {
            const dstKey = storageKey + suffix;
            const raw = localStorage.getItem(dstKey);
            if (!raw) return;
            try {
              const parsed = JSON.parse(raw);
              if (!parsed || typeof parsed !== "object") return;
              const next = remapEntries(parsed, keyMap, valueMapper);
              if (JSON.stringify(next) !== JSON.stringify(parsed)) {
                localStorage.setItem(dstKey, JSON.stringify(next));
              }
            } catch (_) {}
          };

          for (const oldBase of oldKeys) {
            migrateSuffix(oldBase, "", null, null);
            migrateSuffix(oldBase, "-stops", doneMap, null);
            migrateSuffix(oldBase, "-meals", mealMap, mapMealPickVal);
            migrateSuffix(oldBase, "-shop", shopMap, null);
            if (!localStorage.getItem(storageKey + "-theme")) {
              const oldTheme = localStorage.getItem(oldBase + "-theme");
              if (oldTheme === "dark" || oldTheme === "light") {
                localStorage.setItem(storageKey + "-theme", oldTheme);
              }
            }
          }
          if (Object.keys(doneMap).length) remapInPlace("-stops", doneMap, null);
          if (Object.keys(mealMap).length || Object.keys(pickMap).length) remapInPlace("-meals", mealMap, mapMealPickVal);
          if (Object.keys(shopMap).length) remapInPlace("-shop", shopMap, null);
          localStorage.setItem(migFlag, "1");
        }
      } catch (_) {}

      // Migrate solo-ledger & FX keys using explicit legacy_trip_ids inside the same Web Lock (async)
      try {
        const meta = appData.solo_ledger || {};
        const tf = appData.tax_fx || {};
        const migPromise = ledgerMod.migrateLedgerKeysLocked(ledgerStorage, {
          tripId: canonicalTripId || String(meta.trip_id || ""),
          storageKey: String(meta.storage_key || ""),
          baseCurrency: String(tf.base_currency || "CNY"),
          minorUnits: meta.minor_units || ledgerMod.DEFAULT_MINOR,
          draftSchema: String(meta.draft_schema || "solo-ledger-draft/v1"),
          legacyTripIds,
        });
        if (migPromise && typeof migPromise.then === "function") {
          migPromise.then(() => {
            if (typeof window.__travelRefreshLedgerUI === "function") window.__travelRefreshLedgerUI();
          }).catch(() => {});
        }
      } catch (_) {}
    })();

    let lastDayId = "day-1";
    const activeSheetByDay = {};
    const activeVerByDay = {};
    const prefersReducedMotion = () =>
      Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    const smoothScrollMode = () => (prefersReducedMotion() ? "auto" : "smooth");

    function esc(s) {
      return String(s ?? "").replace(/[&<>"']/g, (m) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
      }[m]));
    }

    // Runtime destination_brief.valid_until staleness refresh
    function refreshBriefStaleness() {
      const briefEl = document.getElementById("prep-brief");
      if (!briefEl) return;
      const validUntil = String(briefEl.dataset.validUntil || "").trim();
      if (!/^\d{4}-\d{2}-\d{2}$/.test(validUntil)) return;
      const tz = String(briefEl.dataset.briefZone || "").trim();
      const stale = clockMod.isBriefStale(validUntil, tz, new Date());
      briefEl.setAttribute("data-brief-stale", stale ? "true" : "false");
      const head = briefEl.querySelector(".brief-sec-head");
      const existing = briefEl.querySelector(".brief-stale-badge");
      if (stale && !existing && head) {
        const sp = document.createElement("span");
        sp.className = "brief-stale-badge";
        sp.dataset.briefStaleBadge = "1";
        sp.innerHTML =
          '<svg class="ic" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>' +
          `<span>${esc(t("brief_stale", { date: validUntil }))}</span>`;
        head.appendChild(sp);
      } else if (!stale && existing) {
        existing.remove();
      }
    }
    refreshBriefStaleness();

    // Theme Toggle
    const themeKey = storageKey + "-theme";
    const metaTheme = document.getElementById("meta-theme-color");
    function applyTheme(mode) {
      const m = mode === "dark" ? "dark" : "light";
      document.documentElement.setAttribute("data-theme", m);
      if (metaTheme) metaTheme.setAttribute("content", m === "dark" ? "#0F1513" : "#F6FAF8");
      try { localStorage.setItem(themeKey, m); } catch (_) {}
    }
    try {
      const savedTheme = localStorage.getItem(themeKey);
      if (savedTheme === "dark" || savedTheme === "light") applyTheme(savedTheme);
    } catch (_) {}
    document.getElementById("btn-theme-toggle")?.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    // Mobile map link handoff
    const _ua = navigator.userAgent || "";
    const isRestrictedViewer = /MicroMessenger|QQ\/|Weibo|DingTalk|Lark|; wv\)/i.test(_ua);
    const isMobileUA = /Android|iPhone|iPad|iPod|Mobile/i.test(_ua) || isRestrictedViewer;
    const isAndroidChromium =
      /Android/i.test(_ua) &&
      /Chrome\/|EdgA\//i.test(_ua) &&
      !isRestrictedViewer &&
      !/MiuiBrowser|HuaweiBrowser|HeyTapBrowser|VivoBrowser|Quark|UCBrowser|baiduboxapp/i.test(_ua);
    const _MAP_LINK_RE = /^https:\/\/(www\.google\.com\/maps|maps\.apple\.com|uri\.amap\.com)/i;
    const _mapLinkTarget = isMobileUA ? "" : ' target="_blank" rel="noopener"';
    function mapLinkHref(url) {
      const u = String(url || "");
      if (isAndroidChromium && /^https:\/\/www\.google\.com\/maps\//i.test(u)) {
        return `intent://${u.replace(/^https:\/\//i, "")}#Intent;scheme=https;package=com.google.android.apps.maps;S.browser_fallback_url=${encodeURIComponent(u)};end`;
      }
      return u;
    }
    function adaptMobileMapLinks(root) {
      if (!root || !isMobileUA) return;
      const links = root.querySelectorAll ? root.querySelectorAll("a[href]") : [];
      for (const a of links) {
        const curHref = a.dataset.webUrl || a.getAttribute("href") || "";
        if (!_MAP_LINK_RE.test(curHref)) continue;
        if (!a.dataset.webUrl) a.dataset.webUrl = curHref;
        a.removeAttribute("target");
        const nextHref = mapLinkHref(curHref);
        if (nextHref !== curHref) a.setAttribute("href", nextHref);
      }
    }
    if (isRestrictedViewer) document.getElementById("viewer-warn-banner")?.classList.add("show");
    document.getElementById("viewer-warn-close")?.addEventListener("click", () => {
      document.getElementById("viewer-warn-banner")?.classList.remove("show");
    });
    adaptMobileMapLinks(document);

    function openDialog(id) {
      const d = document.getElementById(id);
      if (!d) return;
      if (typeof d.showModal === "function") { if (!d.open) d.showModal(); } else d.setAttribute("open", "");
    }
    function closeDialog(id) {
      const d = document.getElementById(id);
      if (!d) return;
      if (typeof d.close === "function") { if (d.open) d.close(); } else d.removeAttribute("open");
    }

    // Toast & Copy
    let toastTimer = null;
    function showToast(msg) {
      const t = document.getElementById("copy-toast");
      if (!t) return;
      t.textContent = msg;
      t.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => t.classList.remove("show"), 2000);
    }
    function copyText(txt) {
      if (!txt) return;
      const ok = () => showToast(t("copied", { text: txt }));
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(ok).catch(() => fallbackCopy(txt, ok));
      } else {
        fallbackCopy(txt, ok);
      }
    }
    function fallbackCopy(txt, cb) {
      const ta = document.createElement("textarea");
      ta.value = txt;
      ta.style.cssText = "position:fixed;left:-9999px;top:0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); cb(); } catch (_) { showToast(t("copy_manual", { text: txt })); }
      document.body.removeChild(ta);
    }

    // ---------- 1. Collapsible Hand-Drawn Poster & Hotspots ----------
    function getActivePosterAsset(sh, ver) {
      const mapSrc = resolveMedia(sh.map_media_id || sh.map_src);
      const fullSrc = resolveMedia(sh.media_id || sh.src);
      const useMap = ver !== "full" && sh.has_map_only && mapSrc;
      return {
        ver: ver === "full" ? "full" : "map",
        src: useMap ? mapSrc : fullSrc,
        mapSrc: mapSrc || fullSrc,
        fullSrc,
        width: useMap ? (sh.map_width || 1280) : (sh.width || 1280),
        height: useMap ? (sh.map_height || 1240) : (sh.height || 1600),
        file: useMap ? (sh.map_file || sh.file) : sh.file,
        useCssCrop: ver !== "full" && !sh.has_map_only,
      };
    }

    function renderPosterHotspots(dayKey, sheetIdx, verOverride) {
      const sheets = (appData.posters && appData.posters[dayKey]) || [];
      const sh = sheets[sheetIdx];
      if (!sh) return;
      activeSheetByDay[dayKey] = sheetIdx;
      const ver = verOverride || activeVerByDay[dayKey] || "map";
      activeVerByDay[dayKey] = ver;
      const asset = getActivePosterAsset(sh, ver);
      const stage = document.querySelector(`.poster-stage[data-day-key="${dayKey}"]`);
      if (!stage) return;
      const thumb = stage.querySelector(`img[data-poster-thumb="${dayKey}"]`);
      const thumbSrc = resolveMedia(sh.thumb_media_id || sh.map_thumb) || asset.mapSrc;
      if (thumb && thumbSrc) thumb.src = thumbSrc;
      const canvas = document.getElementById("poster-canvas-" + dayKey);
      const hint = document.getElementById("poster-hint-" + dayKey);
      const imgEl = stage.querySelector(".poster-canvas img");
      const svgEl = stage.querySelector(`svg[data-hit-day="${dayKey}"]`);
      const legsEl = stage.querySelector(`.poster-legs[data-legs-day="${dayKey}"]`);
      const saveMapEl = stage.querySelector(".p-save-map");
      const saveFullEl = stage.querySelector(".p-save");
      if (imgEl && asset.src) {
        imgEl.src = asset.src;
        imgEl.width = asset.width;
        imgEl.height = asset.height;
      }
      if (canvas) canvas.classList.toggle("map-focus", asset.useCssCrop);
      if (saveMapEl) {
        saveMapEl.href = asset.mapSrc || "#";
        saveMapEl.download = (sh.map_file || sh.file || "map.webp").replace(/\.png$/i, ".webp");
      }
      if (saveFullEl) {
        saveFullEl.href = asset.fullSrc || "#";
        saveFullEl.download = (sh.file || "poster.webp").replace(/\.png$/i, ".webp");
      }
      stage.querySelectorAll(".sh-btn").forEach((b, bi) => b.classList.toggle("active", bi === sheetIdx));
      stage.querySelectorAll(".pv-btn").forEach((b) => b.classList.toggle("active", b.dataset.posterVer === asset.ver));
      if (hint) {
        const hb = hint.querySelector(".hint-expand-btn");
        const sp = hint.querySelector("span");
        if (hb) hb.textContent = asset.ver === "map" ? t("poster_btn_to_full") : t("poster_btn_to_map");
        if (sp) {
          sp.textContent = asset.ver === "map" ? t("poster_hint_map") : t("poster_hint_full");
        }
      }
      if (svgEl) {
        svgEl.setAttribute("viewBox", `0 0 ${asset.width} ${asset.height}`);
        const shapes = [];
        (sh.legs || []).forEach((leg, lIdx) => {
          const fromNo = leg.from_day_index || leg.from;
          const toNo = leg.to_day_index || leg.to;
          const lbl = esc(t("poster_hit_aria", { from: fromNo, to: toNo, dest: leg.destination }));
          (leg.shapes || []).forEach((s) => {
            if (s.type === "circle") {
              shapes.push(`<circle class="hit-shape" tabindex="0" role="button" aria-label="${lbl}" data-day="${dayKey}" data-leg="${lIdx}" cx="${s.x}" cy="${s.y}" r="${Math.max(22, s.r)}"/>`);
            } else if (s.type === "line") {
              shapes.push(`<line class="hit-shape" tabindex="0" role="button" aria-label="${lbl}" data-day="${dayKey}" data-leg="${lIdx}" x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}"/>`);
            } else if (s.type === "rect") {
              shapes.push(`<rect class="hit-shape" tabindex="0" role="button" aria-label="${lbl}" data-day="${dayKey}" data-leg="${lIdx}" x="${s.x}" y="${s.y}" width="${s.w}" height="${s.h}" rx="10"/>`);
            }
          });
        });
        svgEl.innerHTML = shapes.join("");
      }
      if (legsEl) {
        legsEl.innerHTML = (sh.legs || [])
          .map((leg, lIdx) => {
            const fromNo = leg.from_day_index || leg.from;
            const toNo = leg.to_day_index || leg.to;
            const ecFlag = leg.exit_card ? " has-exit" : "";
            return `<button type="button" class="leg-chip ${leg.deadline ? "has-dl" : ""}${ecFlag}" data-day="${dayKey}" data-leg="${lIdx}" data-to-stop-id="${esc(leg.to_stop_id || "")}">${fromNo}→${toNo} ${esc(String(leg.destination || "").slice(0, 10))}</button>`;
          })
          .join("");
      }
    }
    Object.keys(appData.posters || {}).forEach((dk) => renderPosterHotspots(dk, 0));

    function openLegModal(dayKey, legIdx) {
      const sh = ((appData.posters && appData.posters[dayKey]) || [])[activeSheetByDay[dayKey] || 0];
      const leg = sh && sh.legs && sh.legs[legIdx];
      if (!leg) return;
      const fromNo = leg.from_day_index || leg.from;
      const toNo = leg.to_day_index || leg.to;
      document.getElementById("leg-modal-kicker").textContent =
        `${leg.mode}${leg.line ? " · " + leg.line : ""}${leg.optional ? " · " + t("leg_opt_branch") : ""}`;
      const parts = [`<h2 class="modal-title">${fromNo} ${esc(leg.origin)} → ${toNo} ${esc(leg.destination)}</h2>`];
      if (leg.deadline) {
        parts.push(`<div class="dl-card"><strong>${esc(leg.deadline.display)}</strong><small>${esc(leg.deadline.explanation)}</small></div>`);
      }
      if (leg.via || leg.duration) {
        parts.push(`<p style="font-size:13.2px;color:var(--ink-2);line-height:1.6;margin-bottom:10px">${esc([leg.via, leg.duration].filter(Boolean).join(" · "))}</p>`);
      }
      if (leg.steps && leg.steps.length) {
        const multi = leg.steps.length > 1;
        parts.push(
          '<div class="step-list">' +
            leg.steps
              .map(
                (st, i) =>
                  `<div class="step-card"><strong>${esc(t("leg_step_n", { n: i + 1 }))}</strong>${isEn ? ": " : "："}${esc(st.text)}${
                    multi && st.url
                      ? `<br><a class="step-nav" href="${esc(st.url)}" target="_blank" rel="noopener">${esc(st.nav_label || t("leg_step_nav"))} ↗</a>`
                      : ""
                  }</div>`
              )
              .join("") +
            "</div>"
        );
      }
      // On-demand folded Last-300m Exit Card (renders NOTHING when exit_card absent)
      const ec = leg.exit_card;
      if (ec && typeof ec === "object" && (ec.exit_local || ec.landmark || ec.rejoin || ec.media_id)) {
        const ecImgSrc = ec.media_id ? resolveMedia(ec.media_id) : "";
        const ecBody = [
          ec.exit_local ? `<div class="exit-local-big" translate="no">${esc(ec.exit_local)}</div>` : "",
          ec.landmark ? `<div class="exit-kv"><strong>${esc(t("leg_exit_landmark"))}</strong>${esc(ec.landmark)}</div>` : "",
          ec.rejoin ? `<div class="exit-kv"><strong>${esc(t("leg_exit_rejoin"))}</strong>${esc(ec.rejoin)}</div>` : "",
          ecImgSrc ? `<img class="exit-img" src="${esc(ecImgSrc)}" alt="${esc(t("leg_exit_alt"))}">` : "",
        ].join("");
        parts.push(
          `<details class="exit-card-fold" id="leg-exit-card">` +
            `<summary><span>${esc(t("leg_exit_title"))}${ec.exit_local ? " · " + esc(ec.exit_local) : ""}</span>` +
            `<svg class="ic fold-chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg></summary>` +
            `<div class="exit-card-body">${ecBody}</div></details>`
        );
      }

      const actBtns = [];
      const destNavUrl = leg.to_from_me_url || leg.url;
      if (destNavUrl) {
        actBtns.push(
          `<a class="primary-nav-btn" data-to-stop-id="${esc(leg.to_stop_id || "")}" href="${esc(destNavUrl)}" target="_blank" rel="noopener">${esc(t("leg_nav_to", { n: toNo, dest: leg.destination }))}</a>`
        );
      }
      const dayNum = dayKey.replace(/^day-/, "");
      const targetCard =
        (leg.to_stop_id && document.querySelector(`.tl-item[data-day-key="${dayKey}"][data-stop-id="${CSS.escape(leg.to_stop_id)}"]`)) ||
        document.getElementById(`stop-d${dayNum}-${toNo}`);
      const targetCardId = targetCard ? targetCard.id : `stop-d${dayNum}-${toNo}`;
      actBtns.push(
        `<button type="button" class="sec-jump-btn" data-jump-card="${esc(targetCardId)}" data-jump-page="${esc(dayKey)}">${esc(t("leg_jump_card", { n: toNo }))}</button>`
      );
      parts.push(`<div class="modal-acts">${actBtns.join("")}</div>`);
      const bodyEl = document.getElementById("leg-modal-body");
      bodyEl.innerHTML = parts.join("");
      adaptMobileMapLinks(bodyEl);
      openDialog("leg-modal");
    }

    // Poster Lightbox
    let lbZoom = 1;
    let lbDayKey = "day-1";
    const lbWrap = document.getElementById("lb-wrap");
    const lbVp = document.getElementById("lb-viewport");
    const lbScale = document.getElementById("lb-scale");
    function applyLbZoom(z) {
      lbZoom = Math.max(0.5, Math.min(2.6, z));
      const baseW = Math.min((lbVp ? lbVp.clientWidth : 720) - 24, 720);
      if (lbWrap) lbWrap.style.width = Math.round(baseW * lbZoom) + "px";
      if (lbScale) lbScale.textContent = Math.round(lbZoom * 100) + "%";
    }
    function syncPosterLightbox() {
      const sh = ((appData.posters && appData.posters[lbDayKey]) || [])[activeSheetByDay[lbDayKey] || 0];
      if (!sh) return;
      const ver = activeVerByDay[lbDayKey] || "map";
      const asset = getActivePosterAsset(sh, ver);
      document.getElementById("lb-title").textContent = `${sh.label} · ${asset.ver === "map" ? t("poster_ver_map") : t("poster_ver_full")}`;
      const lbImg = document.getElementById("lb-img");
      if (lbImg && asset.src) {
        lbImg.src = asset.src;
        lbImg.width = asset.width;
        lbImg.height = asset.height;
      }
      const lbSave = document.getElementById("lb-save");
      if (lbSave) {
        lbSave.href = asset.src || "#";
        lbSave.download = (asset.file || "poster.webp").replace(/\.png$/i, ".webp");
        lbSave.textContent = asset.ver === "map" ? t("poster_save_map") : t("poster_save_full");
      }
      const lbVerBtn = document.getElementById("lb-ver-toggle");
      if (lbVerBtn) lbVerBtn.textContent = asset.ver === "map" ? t("poster_lb_to_full") : t("poster_lb_to_map");
      const srcSvg = document.querySelector(`svg[data-hit-day="${lbDayKey}"]`);
      const lbHit = document.getElementById("lb-hit");
      if (lbHit) {
        lbHit.setAttribute("viewBox", `0 0 ${asset.width} ${asset.height}`);
        lbHit.innerHTML = srcSvg ? srcSvg.innerHTML : "";
      }
    }
    function openPosterLightbox(dayKey) {
      lbDayKey = dayKey;
      syncPosterLightbox();
      openDialog("poster-lightbox");
      setTimeout(() => applyLbZoom(1), 30);
    }
    document.getElementById("lb-ver-toggle")?.addEventListener("click", () => {
      const nextVer = (activeVerByDay[lbDayKey] || "map") === "map" ? "full" : "map";
      renderPosterHotspots(lbDayKey, activeSheetByDay[lbDayKey] || 0, nextVer);
      syncPosterLightbox();
      setTimeout(() => applyLbZoom(1), 20);
    });
    document.getElementById("lb-fit")?.addEventListener("click", () => applyLbZoom(1));
    document.getElementById("lb-plus")?.addEventListener("click", () => applyLbZoom(lbZoom + 0.35));
    document.getElementById("lb-minus")?.addEventListener("click", () => applyLbZoom(lbZoom - 0.35));

    // ---------- 2. Done-Item Auto-Collapse + Smart Grouping + Queue Margin Pill ----------
    const doneKey = storageKey + "-stops";
    let doneStops = {};
    try { doneStops = JSON.parse(localStorage.getItem(doneKey) || "{}"); } catch (_) {}
    // One-time safe upgrade of unambiguous legacy bare stop/meal keys -> composite day:kind:id keys
    (() => {
      try {
        const counts = {};
        const items = [...document.querySelectorAll(".tl-item[data-legacy-key]")];
        items.forEach((el) => {
          const lk = el.dataset.legacyKey;
          if (lk) counts[lk] = (counts[lk] || 0) + 1;
        });
        let changed = false;
        items.forEach((el) => {
          const lk = el.dataset.legacyKey;
          const ck = el.dataset.stopKey;
          if (lk && ck && lk !== ck && counts[lk] === 1 && Object.prototype.hasOwnProperty.call(doneStops, lk) && !Object.prototype.hasOwnProperty.call(doneStops, ck)) {
            doneStops[ck] = doneStops[lk];
            delete doneStops[lk];
            changed = true;
          }
        });
        if (changed) localStorage.setItem(doneKey, JSON.stringify(doneStops));
      } catch (_) {}
    })();
    const expandedDoneGroups = new Set();

    function syncDoneGroups(dayKey) {
      const ol = document.querySelector(`ol[data-day-timeline="${dayKey}"]`);
      if (!ol) return;
      ol.querySelectorAll(".done-group-bar").forEach((el) => el.remove());
      const items = [...ol.querySelectorAll(":scope > .tl-item")];
      items.forEach((it) => it.classList.remove("grouped-hidden"));

      const runs = checkinMod.computeDoneGroupRuns(
        items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
        doneStops
      );
      const activeGids = new Set(runs.map((r) => `${dayKey}-grp-${r.ordinal}`));
      for (const oldGid of [...expandedDoneGroups]) {
        if (oldGid.startsWith(`${dayKey}-grp-`) && !activeGids.has(oldGid)) {
          expandedDoneGroups.delete(oldGid);
        }
      }
      for (const run of runs) {
        const gid = `${dayKey}-grp-${run.ordinal}`;
        const isOpen = expandedDoneGroups.has(gid);
        const firstLbl = run.items[0].el.dataset.label || "";
        const lastLbl = run.items[run.items.length - 1].el.dataset.label || "";
        const bar = document.createElement("li");
        bar.className = "done-group-bar";
        bar.dataset.groupId = gid;
        bar.dataset.dayKey = dayKey;
        bar.dataset.expanded = String(isOpen);
        const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
        bar.innerHTML =
          `<button type="button" class="done-group-btn" aria-expanded="${isOpen}">` +
          `<span class="dgb-left"><span class="dgb-badge"><svg class="ic" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg><span>${_isEn ? `Done (${run.items.length})` : `已完成 ${run.items.length} 项`}</span></span>` +
          `<span class="dgb-range">${esc(firstLbl)} ～ ${esc(lastLbl)}</span></span>` +
          `<span class="dgb-toggle"><span>${isOpen ? (_isEn ? "Hide" : "收起") : (_isEn ? "Show" : "展开查看")}</span>` +
          `<svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg></span>` +
          `</button>`;
        ol.insertBefore(bar, run.items[0].el);
        if (!isOpen) run.items.forEach((r) => r.el.classList.add("grouped-hidden"));
      }
    }

    function updateQueuePillForBar(dk, nextItem) {
      const qEl = document.querySelector(`[data-nu-queue="${dk}"]`);
      if (!qEl) return;
      const cutoff = nextItem && nextItem.dataset ? nextItem.dataset.maxQueueUtc : "";
      if (!cutoff) {
        qEl.hidden = true;
        qEl.textContent = "";
        qEl.classList.remove("is-tight", "is-overdue");
        return;
      }
      const res = clockMod.computeQueueMargin(cutoff, Date.now(), appLang);
      if (!res) {
        qEl.hidden = true;
        return;
      }
      qEl.hidden = false;
      qEl.textContent = res.text;
      qEl.classList.toggle("is-tight", res.state === "tight");
      qEl.classList.toggle("is-overdue", res.state === "overdue");
    }

    function updateDayProgress() {
      document.querySelectorAll("[data-day-timeline]").forEach((ol) => {
        const dk = ol.dataset.dayTimeline;
        const items = [...ol.querySelectorAll(":scope > .tl-item")];
        const total = items.length;
        const doneCount = items.filter((c) => checkinMod.isDoneEntry(doneStops[c.dataset.stopKey])).length;
        const skippedCount = items.filter((c) => checkinMod.getStopState(doneStops, c.dataset.stopKey) === "skipped").length;
        const visitedCount = doneCount - skippedCount;
        const pct = total ? Math.round((doneCount / total) * 100) : 0;

        const txtEl = document.querySelector(`[data-day-prog-txt="${dk}"]`);
        const fillEl = document.querySelector(`[data-day-prog-fill="${dk}"]`);
        if (txtEl) {
          const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
        txtEl.textContent = skippedCount > 0
          ? (_isEn ? `Done ${visitedCount} · Skipped ${skippedCount} / ${total}` : `已完成 ${visitedCount} · 跳过 ${skippedCount} / ${total}`)
          : (_isEn ? `Done ${doneCount} / ${total}` : `已完成 ${doneCount} / ${total}`);
        }
        if (fillEl) fillEl.style.transform = `scaleX(${pct / 100})`;

        const expBtn = document.querySelector(`[data-expand-all-done="${dk}"]`);
        if (expBtn) expBtn.hidden = doneCount < 2;

        const nextWrap = checkinMod.findNextUpItem(
          items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
          doneStops
        );
        const nextItem = nextWrap ? nextWrap.el : null;
        const bar = document.querySelector(`[data-next-bar="${dk}"]`);
        const nuStatus = document.querySelector(`[data-nu-status="${dk}"]`);
        const nuTitle = document.querySelector(`[data-nu-title="${dk}"]`);
        const nuNav = document.querySelector(`[data-nu-nav="${dk}"]`);
        if (bar && nuStatus && nuTitle) {
          if (total === 0) {
            bar.classList.remove("all-done");
            nuStatus.textContent = isEn ? "Flexible Day" : "自由安排";
            nuTitle.textContent = isEn ? "No fixed stops scheduled today" : "本日暂无固定站点";
            if (nuNav) nuNav.style.display = "none";
          } else if (!nextItem) {
            bar.classList.add("all-done");
            nuStatus.textContent = isEn ? `${total} / ${total} completed today` : `本日 ${total} / ${total} 项已全部完成`;
            nuTitle.textContent = isEn ? "All done for today" : "今日行程圆满收官";
          } else {
            bar.classList.remove("all-done");
            const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
      nuStatus.textContent = `${_isEn ? "Next Up" : "下一项"} · ${nextItem.dataset.time || ""}`;
            nuTitle.textContent = nextItem.dataset.label || "";
            if (nuNav) {
              const rawUrl = nextItem.dataset.navUrl || "";
              if (rawUrl) {
                nuNav.style.display = "inline-flex";
                nuNav.dataset.webUrl = rawUrl;
                nuNav.setAttribute("href", mapLinkHref(rawUrl));
                if (isMobileUA) nuNav.removeAttribute("target");
              } else {
                nuNav.style.display = "none";
              }
            }
          }
          updateQueuePillForBar(dk, nextItem);
        }
        syncDoneGroups(dk);
      });
    }

    function syncStopCardVisual(card, st) {
      if (!card) return;
      const isDone = st === "visited" || st === "skipped";
      const isSkipped = st === "skipped";
      card.classList.toggle("visited", isDone);
      card.classList.toggle("is-skipped", isSkipped);
      const isMeal = card.dataset.itemKind === "meal";
      const mainBtn = card.querySelector(".stop-done-btn");
      if (mainBtn) {
        const sp = mainBtn.querySelector("span");
        const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
      if (sp) sp.textContent = _isEn
        ? (st === "visited" ? (isMeal ? "Eaten" : "Done") : (isMeal ? "Eat" : "Done"))
        : (st === "visited" ? (isMeal ? "已吃" : "已打卡") : (isMeal ? "已吃" : "打卡"));
        mainBtn.setAttribute("aria-pressed", String(st === "visited"));
      }
      const skipBtn = card.querySelector(".stop-skip-btn");
      if (skipBtn) {
        const sp = skipBtn.querySelector("span");
        if (sp) sp.textContent = isSkipped ? (isEn ? "Skipped" : "已跳过") : (isEn ? "Skip" : "跳过");
        skipBtn.setAttribute("aria-pressed", String(isSkipped));
      }
    }

    // Apply initial done / skipped states
    document.querySelectorAll(".tl-item[data-stop-key]").forEach((card) => {
      const sk = card.dataset.stopKey;
      syncStopCardVisual(card, checkinMod.getStopState(doneStops, sk));
    });

    // Live countdown refresh ONLY if any item carries queue margin data
    if (document.querySelector(".tl-item[data-max-queue-utc]")) {
      const refreshAllQueuePills = () => {
        document.querySelectorAll("[data-day-timeline]").forEach((ol) => {
          const dk = ol.dataset.dayTimeline;
          const items = [...ol.querySelectorAll(":scope > .tl-item")];
          const nextWrap = checkinMod.findNextUpItem(
            items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
            doneStops
          );
          updateQueuePillForBar(dk, nextWrap ? nextWrap.el : null);
        });
      };
      setInterval(refreshAllQueuePills, 15000);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) { refreshAllQueuePills(); refreshBriefStaleness(); }
      });
    } else {
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) refreshBriefStaleness();
      });
    }

    // ---------- 3. Integrated Meal Single-Select Auto-Hide ----------
    const mealChoiceKey = storageKey + "-meals";
    let mealChoices = {};
    try { mealChoices = JSON.parse(localStorage.getItem(mealChoiceKey) || "{}"); } catch (_) {}
    // Upgrade unambiguous legacy bare meal keys -> composite day:meal:id keys
    (() => {
      try {
        const counts = {};
        const cards = [...document.querySelectorAll(".meal-card[data-legacy-key]")];
        cards.forEach((c) => {
          const lk = c.dataset.legacyKey;
          if (lk) counts[lk] = (counts[lk] || 0) + 1;
        });
        let changed = false;
        cards.forEach((c) => {
          const lk = c.dataset.legacyKey;
          const ck = c.dataset.mealKey;
          if (lk && ck && lk !== ck && counts[lk] === 1 && Object.prototype.hasOwnProperty.call(mealChoices, lk) && !Object.prototype.hasOwnProperty.call(mealChoices, ck)) {
            mealChoices[ck] = mealChoices[lk];
            delete mealChoices[lk];
            changed = true;
          }
        });
        if (changed) localStorage.setItem(mealChoiceKey, JSON.stringify(mealChoices));
      } catch (_) {}
    })();

    function applyMealState(mealKey) {
      const card = document.querySelector(`.meal-card[data-meal-key="${mealKey}"]`);
      if (!card) return;
      const rowEls = [...card.querySelectorAll(".meal-pick-row")];
      const swapBtn = card.querySelector(`[data-toggle-meal-alts="${mealKey}"]`);
      const hint = card.querySelector(`[data-meal-hint="${mealKey}"]`);
      const compactName = card.querySelector(`[data-meal-compact-name="${mealKey}"]`);
      const rowsMeta = rowEls.map((r) => ({
        candId: r.dataset.candId || "",
        pickName: r.dataset.pickName || "",
        pickNav: r.dataset.pickNav || "",
      }));
      const st = mealMod.computeMealCardState(
        {
          baseLabel: card.dataset.baseLabel || card.dataset.label || "",
          baseNavUrl: card.dataset.baseNavUrl || (rowsMeta[0] && rowsMeta[0].pickNav) || "",
        },
        rowsMeta,
        mealChoices[mealKey],
        card.classList.contains("showing-alts")
      );

      card.classList.toggle("has-choice", st.hasChoice);
      if (!st.hasChoice) card.classList.remove("showing-alts");
      const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
      rowEls.forEach((row, idx) => {
        const isChosen = st.hasChoice && idx === st.chosenIdx;
        row.classList.toggle("is-chosen", isChosen);
        const btn = row.querySelector(".meal-pick-btn");
        if (btn) {
          if (isChosen) btn.textContent = _isEn ? "Unpick" : "取消选定";
          else if (st.hasChoice) btn.textContent = _isEn ? "Switch" : "改选这家";
          else btn.textContent = _isEn ? "Pick This" : "就吃这家";
        }
      });

      if (hint) hint.textContent = _isEn ? String(st.hint || "").replace(/(\d+)\s*选\s*1/, "$1 Picks").replace("已选定", "Picked").replace("已选 1 家", "Picked") : st.hint;
      if (compactName) compactName.textContent = st.compactName;
      card.dataset.label = st.label;
      if (st.navUrl) card.dataset.navUrl = st.navUrl;
      if (swapBtn) {
        swapBtn.hidden = !st.showSwapBtn;
        const sp = swapBtn.querySelector("span");
        if (sp && st.swapText) sp.textContent = st.swapText;
      }
    }
    document.querySelectorAll(".meal-card[data-meal-key]").forEach((c) => applyMealState(c.dataset.mealKey));
    updateDayProgress();

    // Compact mobile card details on <= 1079px
    function syncDensityBtn(dk) {
      const btn = document.querySelector(`[data-toggle-cards="${dk}"]`);
      if (!btn) return;
      const boxes = [...document.querySelectorAll(`#${dk} .stop-more`)];
      const _isEn = (document.documentElement.lang || "").toLowerCase().startsWith("en");
      btn.textContent = boxes.some((b) => b.open) ? (_isEn ? "Compact" : "紧凑速览") : (_isEn ? "Details" : "展开详情");
    }
    if (window.matchMedia && window.matchMedia("(max-width: 1079px)").matches) {
      document.querySelectorAll(".hero-summary-fold, .stop-more, .shop-tips-fold").forEach((d) => d.removeAttribute("open"));
    }
    document.querySelectorAll("[data-toggle-cards]").forEach((b) => syncDensityBtn(b.dataset.toggleCards));

    // ---------- 4. Embedded Interactive Leaflet Map ----------
    let imap = null, imapLayer = null, imapInitDone = false;
    let imapActiveDay = "all", imapShowOpt = true, imapSelectedId = null;
    let imapLastBounds = null, imapNeedsFit = false;
    const imapMarkers = new Map();

    function fitImapBoundsSafe() {
      const canvas = document.getElementById("imap-canvas");
      if (!imap || !imapLastBounds || !imapLastBounds.length) return;
      if (!canvas || canvas.clientWidth === 0 || canvas.clientHeight === 0) {
        imapNeedsFit = true;
        return;
      }
      imap.invalidateSize();
      imap.fitBounds(imapLastBounds, { padding: [36, 36], maxZoom: 15 });
      imapNeedsFit = false;
    }

    function initImapIfNeeded() {
      if (imapInitDone) {
        if (imap) {
          setTimeout(() => {
            imap.invalidateSize();
            if (imapNeedsFit) fitImapBoundsSafe();
          }, 60);
        }
        return;
      }
      imapInitDone = true;
      const imapData = appData.imap || { days: [] };
      const canvas = document.getElementById("imap-canvas");
      const offlineBanner = document.getElementById("imap-offline-banner");
      const overlaySrc = imapData.offline_overlay
        ? resolveMedia(imapData.offline_overlay.media_id || imapData.offline_overlay.src)
        : "";
      if (typeof window.L !== "undefined") {
        imap = L.map("imap-canvas", { zoomControl: true });
        const esriBase = L.tileLayer(
          "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
          { attribution: "&copy; Esri &copy; OpenStreetMap", maxZoom: 16 }
        );
        const esriRef = L.tileLayer(
          "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
          { maxZoom: 16, opacity: 0.88 }
        );
        const esriGroup = L.layerGroup([esriBase, esriRef]);
        const streetLayer = L.tileLayer(
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
          { attribution: "&copy; Esri &copy; OpenStreetMap contributors", maxZoom: 18 }
        );
        const underPane = imap.createPane("offlineUnderlay");
        underPane.style.zIndex = 150;
        underPane.style.pointerEvents = "none";
        let offlineLayer = null;
        if (overlaySrc && imapData.offline_overlay && imapData.offline_overlay.bounds) {
          const [w, s, e, n] = imapData.offline_overlay.bounds;
          offlineLayer = L.imageOverlay(overlaySrc, [[s, w], [n, e]], { opacity: 1.0, pane: "offlineUnderlay" });
          offlineLayer.addTo(imap);
        }
        let activeBase = offlineLayer || esriGroup, errs = 0, sErrs = 0;
        const setOfflineBannerMsg = (hasEmbedded) => {
          if (!offlineBanner) return;
          offlineBanner.textContent = hasEmbedded ? t("imap_offline_embedded") : t("imap_offline_schematic");
          offlineBanner.style.display = "block";
        };
        const switchToOfflineBase = () => {
          [esriGroup, streetLayer].forEach((l) => { if (imap.hasLayer(l)) imap.removeLayer(l); });
          activeBase = offlineLayer;
          setOfflineBannerMsg(Boolean(offlineLayer));
          document.querySelectorAll("#imap-tile-switch .it-btn").forEach((b) =>
            b.classList.toggle("active", b.dataset.layer === "offline")
          );
        };
        esriBase.on("tileerror", () => {
          errs++;
          if (errs >= 3 && activeBase === esriGroup) {
            switchToOfflineBase();
          }
        });
        streetLayer.on("tileerror", () => {
          sErrs++;
          if (sErrs >= 3 && activeBase === streetLayer) switchToOfflineBase();
        });
        // Privacy & offline honesty: ALWAYS default to offline base (embedded or schematic) with zero unsolicited network tile requests.
        // External Esri / street tiles activate ONLY when the user explicitly clicks #imap-tile-switch.
        switchToOfflineBase();

        document.getElementById("imap-tile-switch")?.addEventListener("click", (e) => {
          const btn = e.target.closest(".it-btn");
          if (!btn) return;
          const mode = btn.dataset.layer;
          document.querySelectorAll(".it-btn").forEach((b) => b.classList.toggle("active", b === btn));
          [esriGroup, streetLayer].forEach((l) => { if (imap.hasLayer(l)) imap.removeLayer(l); });
          offlineBanner.style.display = "none";
          if (mode === "esri") { esriGroup.addTo(imap); activeBase = esriGroup; }
          else if (mode === "osm") { streetLayer.addTo(imap); activeBase = streetLayer; }
          else if (mode === "offline") { activeBase = offlineLayer; setOfflineBannerMsg(Boolean(offlineLayer)); }
        });
        imapLayer = L.layerGroup().addTo(imap);
        imap.on("popupopen", (ev) => adaptMobileMapLinks(ev.popup && ev.popup.getElement ? ev.popup.getElement() : null));
      } else {
        offlineBanner.style.display = "block";
        if (overlaySrc && canvas) {
          canvas.innerHTML = `<img src="${esc(overlaySrc)}" width="1020" height="560" style="width:100%;height:100%;object-fit:contain;background:var(--bg)" alt="离线路线底图">`;
        }
      }
      renderImap();
    }

    function renderImap() {
      const imapData = appData.imap || { days: [] };
      const pillsEl = document.getElementById("imap-day-pills");
      const listEl = document.getElementById("imap-stop-list");
      const sumEl = document.getElementById("imap-summary");
      if (!pillsEl || !listEl) return;
      pillsEl.innerHTML = [
        `<button type="button" class="imap-pill ${imapActiveDay === "all" ? "active" : ""}" data-imday="all">${esc(t("all_days", { n: imapData.days.length }))}</button>`,
        ...imapData.days.map(
          (d) =>
            `<button type="button" class="imap-pill ${imapActiveDay === d.day_index ? "active" : ""}" data-imday="${d.day_index}"><span class="dot" style="background:${d.color}"></span>D${d.day_index}</button>`
        ),
      ].join("");
      const visible = imapActiveDay === "all" ? imapData.days : imapData.days.filter((d) => d.day_index === imapActiveDay);
      if (imapLayer) imapLayer.clearLayers();
      imapMarkers.clear();
      const bounds = [];
      let count = 0;
      const cards = [];
      for (const day of visible) {
        const stops = day.stops.filter((s) => imapShowOpt || !s.optional);
        const mainCoords = [];
        const byIdx = new Map();
        for (const s of day.stops) {
          byIdx.set(s.index, s);
          if (s.stop_id) byIdx.set(s.stop_id, s);
        }
        for (const s of stops) {
          count++;
          const priLabel = i18nMod.localizeProviderLabel(s.nav.primary_label, appLang);
          const secLabel = i18nMod.localizeProviderLabel(s.nav.secondary_label, appLang);
          cards.push(`
            <article class="im-card ${s.optional ? "optional" : ""} ${imapSelectedId === s.stop_id ? "selected" : ""}" data-imstop="${esc(s.stop_id)}">
              <button type="button" class="im-top-btn" data-select-imstop="${esc(s.stop_id)}">
                <span class="im-num" style="background:${day.color}">${s.index}</span>
                <span class="im-title">${s.optional ? esc(t("opt_prefix")) : ""}${esc(s.name)}</span>
                <span class="im-time">${esc(s.time)}</span>
              </button>
              <div class="im-nav">
                <a class="im-go" href="${esc(s.nav.from_me_url)}" target="_blank" rel="noopener">${esc(t("nav_here"))}</a>
                <a href="${esc(s.nav.primary_url)}" target="_blank" rel="noopener">${esc(t("map_pin", { label: priLabel }))}</a>
                <a href="${esc(s.nav.secondary_url)}" target="_blank" rel="noopener">${esc(secLabel)}</a>
              </div>
            </article>
          `);
          if (imap && s.lat != null && s.lon != null) {
            const ll = [s.lat, s.lon];
            bounds.push(ll);
            if (!s.optional) mainCoords.push(ll);
            const icon = L.divIcon({
              className: "",
              html: `<div class="pin-dot ${s.optional ? "opt" : ""}" style="background:${day.color};border-color:${s.optional ? day.color : "#fff"};color:${s.optional ? day.color : "#fff"}">${s.index}</div>`,
              iconSize: [26, 26],
              iconAnchor: [13, 13],
            });
            const popupHtml = `<div style="min-width:200px"><div style="font-size:11px;color:#767A82;font-weight:700">DAY ${day.day_index} · #${s.index} ${esc(s.time)}</div><div style="font-size:14px;font-weight:700;margin:3px 0 6px">${esc(s.name)}</div><div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center"><a href="${esc(mapLinkHref(s.nav.from_me_url))}"${_mapLinkTarget} style="font-size:12px;font-weight:700;color:#fff;background:${day.color};padding:4px 10px;border-radius:7px;text-decoration:none">${esc(t("nav_here"))} ↗</a><a href="${esc(mapLinkHref(s.nav.primary_url))}"${_mapLinkTarget} style="font-size:12px;font-weight:700;color:${day.color};text-decoration:none">${esc(t("map_pin", { label: priLabel }))} ↗</a></div></div>`;
            const mk = L.marker(ll, { icon }).bindPopup(popupHtml).addTo(imapLayer);
            mk.on("click", () => selectImapStop(s.stop_id, false));
            imapMarkers.set(s.stop_id, mk);
          }
        }
        if (imap) {
          if (mainCoords.length >= 2) {
            L.polyline(mainCoords, { color: "#fff", weight: 7, opacity: 0.85 }).addTo(imapLayer);
            L.polyline(mainCoords, { color: day.color, weight: 3.4, opacity: 0.94 }).addTo(imapLayer);
          }
          for (const s of stops) {
            if (!s.optional || s.lat == null || s.lon == null) continue;
            const lf = byIdx.get(s.link_from);
            if (lf && lf.lat != null) L.polyline([[lf.lat, lf.lon], [s.lat, s.lon]], { color: day.color, weight: 2.4, dashArray: "7 6", opacity: 0.8 }).addTo(imapLayer);
            const rj = byIdx.get(s.rejoin);
            if (rj && rj.lat != null) L.polyline([[s.lat, s.lon], [rj.lat, rj.lon]], { color: day.color, weight: 2.4, dashArray: "7 6", opacity: 0.8 }).addTo(imapLayer);
          }
        }
      }
      listEl.innerHTML = cards.length ? cards.join("") : `<div class="empty-state">${esc(t("imap_empty"))}</div>`;
      adaptMobileMapLinks(listEl);
      sumEl.textContent = t("imap_summary", { days: visible.length, stops: count });
      if (imap && bounds.length) {
        imapLastBounds = bounds.slice();
        imapNeedsFit = true;
        setTimeout(fitImapBoundsSafe, 80);
      }
    }
    function selectImapStop(id, pan) {
      imapSelectedId = id;
      document.querySelectorAll(".im-card").forEach((el) => el.classList.toggle("selected", el.dataset.imstop === id));
      const mk = imapMarkers.get(id);
      if (mk && imap) {
        if (pan) imap.panTo(mk.getLatLng(), { animate: !prefersReducedMotion() });
        mk.openPopup();
      }
    }

    // ---------- 5. Page Navigation, Lightbox & Global Clicks ----------
    const pageById = new Map(pages.map((p) => [p.id, p]));
    function showPage(id, opts = {}) {
      const target = pageById.get(id) || pages[0];
      if (!target) return;
      clearTimeout(toastTimer);
      document.getElementById("copy-toast")?.classList.remove("show");
      if (target.id.startsWith("day-")) lastDayId = target.id;
      pages.forEach((p) => p.classList.toggle("active", p === target));
      pills.forEach((a) => {
        const active = a.dataset.view === target.id;
        a.classList.toggle("active", active);
        if (active) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
      });
      mobBtns.forEach((b) => {
        const hit = (b.dataset.jump === "day-1" && target.id.startsWith("day-")) || b.dataset.jump === target.id;
        b.classList.toggle("active", hit);
        if (hit) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
      });
      if (target.id === "map-view") {
        if (opts.mapDay) imapActiveDay = opts.mapDay;
        initImapIfNeeded();
        if (opts.mapDay) renderImap();
      }
      if (target.id === "prep") refreshBriefStaleness();
      window.scrollTo({ top: 0, behavior: "instant" });
    }

    function jumpToTarget(pageId, elemId) {
      if (pageId) {
        const nextHash = "#" + (elemId || pageId);
        if (location.hash !== nextHash) history.pushState(null, "", nextHash);
        showPage(pageId);
      }
      setTimeout(() => {
        const el = document.getElementById(elemId);
        if (!el) return;
        if (el.classList.contains("grouped-hidden")) {
          const dk = el.dataset.dayKey;
          if (dk) {
            document.querySelectorAll(`.done-group-bar[data-day-key="${dk}"]`).forEach((b) => expandedDoneGroups.add(b.dataset.groupId));
            syncDoneGroups(dk);
          }
        }
        el.scrollIntoView({ behavior: smoothScrollMode(), block: "center" });
        el.classList.remove("flash-hit");
        requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("flash-hit")));
      }, 80);
    }

    // Product Lightbox
    let activePlbPid = null;
    const shopKey = storageKey + "-shop";
    let shopSaved = {};
    try { shopSaved = JSON.parse(localStorage.getItem(shopKey) || "{}"); } catch (_) {}

    function openProductLightbox(pid) {
      const p = (appData.products || {})[pid];
      if (!p) return;
      activePlbPid = pid;
      const imgEl = document.getElementById("plb-img");
      const src = resolveMedia(p.media_id || p.img_id);
      if (imgEl && src) imgEl.src = src;
      document.getElementById("plb-title").textContent = p.buy_at ? `${p.buy_at} · ${p.price}` : p.name;
      document.getElementById("plb-clerk-local").textContent = (appData.clerk_phrase && appData.clerk_phrase.local) || "Excuse me, where can I find this?";
      document.getElementById("plb-clerk-zh").textContent = (appData.clerk_phrase && appData.clerk_phrase.zh) || "";
      document.getElementById("plb-local").textContent = p.local || p.name;
      document.getElementById("plb-zh").textContent = `${p.name}${p.price ? " · " + p.price : ""}`;
      const clueEl = document.getElementById("plb-clue");
      if (clueEl) {
        clueEl.textContent = p.clerk_note ? t("shop_pkg_clue", { clue: p.clerk_note }) : (p.note || "");
        clueEl.style.display = clueEl.textContent ? "block" : "none";
      }
      syncPlbBuyBtn();
      openDialog("product-lightbox");
    }
    function syncPlbBuyBtn() {
      const btn = document.getElementById("plb-toggle-buy");
      if (!btn || !activePlbPid) return;
      const bought = luggageMod.normalizeQty(shopSaved[activePlbPid]) > 0;
      const sp = btn.querySelector("span");
      if (sp) sp.textContent = bought ? t("shop_bought_undo") : t("shop_mark_bought");
    }
    document.getElementById("plb-copy")?.addEventListener("click", () => {
      const p = activePlbPid && (appData.products || {})[activePlbPid];
      if (p) copyText(p.local || p.name);
    });
    document.getElementById("plb-toggle-buy")?.addEventListener("click", () => {
      if (!activePlbPid) return;
      const cb = document.querySelector(`input[data-shop-chk="${activePlbPid}"]`);
      if (cb) {
        cb.checked = !cb.checked;
        cb.dispatchEvent(new Event("change"));
        syncPlbBuyBtn();
        showToast(cb.checked ? t("shop_toast_bought") : t("shop_toast_unbought"));
      }
    });

    document.addEventListener("click", (e) => {
      const closeBtn = e.target.closest("[data-close-modal]");
      if (closeBtn) { closeDialog(closeBtn.dataset.closeModal); return; }

      const cp = e.target.closest("[data-copy]");
      if (cp) { e.preventDefault(); e.stopPropagation(); copyText(cp.dataset.copy); return; }

      const prodBtn = e.target.closest("[data-open-product]");
      if (prodBtn) { e.preventDefault(); openProductLightbox(prodBtn.dataset.openProduct); return; }

      const lbBtn = e.target.closest("[data-open-lightbox]");
      if (lbBtn) { e.stopPropagation(); openPosterLightbox(lbBtn.dataset.openLightbox); return; }

      const togglePoster = e.target.closest("[data-toggle-poster]");
      if (togglePoster) {
        const dk = togglePoster.dataset.togglePoster;
        const stage = document.querySelector(`.poster-stage[data-day-key="${dk}"]`);
        if (stage) {
          const collapsed = stage.classList.toggle("is-collapsed");
          stage.querySelectorAll("[data-toggle-poster]").forEach((el) => el.setAttribute("aria-expanded", String(!collapsed)));
          const btn = stage.querySelector(".poster-expand-toggle");
          if (btn) {
            const sp = btn.querySelector("span");
            if (sp) sp.textContent = collapsed ? t("poster_expand") : t("poster_collapse");
          }
        }
        return;
      }

      const hitEl = e.target.closest("[data-leg][data-day]");
      if (hitEl) { openLegModal(hitEl.dataset.day, Number(hitEl.dataset.leg)); return; }

      const shBtn = e.target.closest(".sh-btn");
      if (shBtn) { renderPosterHotspots(shBtn.dataset.dayKey, Number(shBtn.dataset.sheetIdx)); return; }

      const pvBtn = e.target.closest(".pv-btn[data-poster-ver]");
      if (pvBtn) { renderPosterHotspots(pvBtn.dataset.dayKey, activeSheetByDay[pvBtn.dataset.dayKey] || 0, pvBtn.dataset.posterVer); return; }

      const expBtn = e.target.closest("[data-expand-poster]");
      if (expBtn) {
        const dk = expBtn.dataset.expandPoster;
        renderPosterHotspots(dk, activeSheetByDay[dk] || 0, (activeVerByDay[dk] || "map") === "map" ? "full" : "map");
        return;
      }

      const grpBar = e.target.closest(".done-group-bar");
      if (grpBar) {
        const gid = grpBar.dataset.groupId;
        if (expandedDoneGroups.has(gid)) expandedDoneGroups.delete(gid);
        else expandedDoneGroups.add(gid);
        syncDoneGroups(grpBar.dataset.dayKey);
        return;
      }

      const expAllDone = e.target.closest("[data-expand-all-done]");
      if (expAllDone) {
        const dk = expAllDone.dataset.expandAllDone;
        const bars = [...document.querySelectorAll(`.done-group-bar[data-day-key="${dk}"]`)];
        const anyClosed = bars.some((b) => !expandedDoneGroups.has(b.dataset.groupId));
        bars.forEach((b) => { if (anyClosed) expandedDoneGroups.add(b.dataset.groupId); else expandedDoneGroups.delete(b.dataset.groupId); });
        expAllDone.textContent = anyClosed ? t("done_expand_all_hide") : t("done_expand_all_show");
        syncDoneGroups(dk);
        return;
      }

      const peekBtn = e.target.closest("[data-peek-stop]");
      if (peekBtn) {
        e.stopPropagation();
        const card = peekBtn.closest(".tl-item");
        if (card) {
          const open = card.classList.toggle("peek-open");
          peekBtn.textContent = open ? t("peek_close") : t("peek_open");
        }
        return;
      }

      const compactBar = e.target.closest(".done-compact-bar");
      if (compactBar && !e.target.closest("button")) {
        const card = compactBar.closest(".tl-item");
        const pk = compactBar.querySelector("[data-peek-stop]");
        if (card) {
          const open = card.classList.toggle("peek-open");
          if (pk) pk.textContent = open ? t("peek_close") : t("peek_open");
        }
        return;
      }

      const clrBtn = e.target.closest("[data-clear-stop]");
      if (clrBtn) {
        e.stopPropagation();
        const sk = clrBtn.dataset.clearStop;
        const card = clrBtn.closest(".tl-item");
        const clearedOpt = checkinMod.clearStopState(doneStops, sk);
        doneStops = clearedOpt.doneMap;
        if (card) {
          syncStopCardVisual(card, null);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        showToast(t("restored_pending"));
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const res = checkinMod.clearStopState(liveMap, sk);
            return { map: res.doneMap, entryDeltas: { [sk]: { op: "delete" } } };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, checkinMod.getStopState(doneStops, c.dataset.stopKey));
              });
              updateDayProgress();
            }
          }
        );
        return;
      }

      const skipBtn = e.target.closest("[data-skip-stop]");
      if (skipBtn) {
        e.stopPropagation();
        const sk = skipBtn.dataset.skipStop;
        const card = skipBtn.closest(".tl-item");
        const curSt = checkinMod.getStopState(doneStops, sk);
        if (curSt !== "skipped" && skipBtn.dataset.lockWarn && typeof window.confirm === "function") {
          if (!window.confirm(t("skip_lock_confirm"))) return;
        }
        const toggledOpt = checkinMod.toggleStopSkipped(doneStops, sk);
        doneStops = toggledOpt.doneMap;
        const targetEntry = Object.prototype.hasOwnProperty.call(doneStops, sk) ? doneStops[sk] : null;
        if (card) {
          syncStopCardVisual(card, toggledOpt.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        if (toggledOpt.nowSkipped) {
          const bp = (appData.bypass && appData.bypass[sk]) || null;
          if (bp && bp.has_bridge) {
            showToast(t("skipped_bridge", { route: bp.route_text, saved: bp.saved_text }));
          } else {
            showToast(t("skipped_unknown"));
          }
        } else {
          showToast(t("restored_pending"));
        }
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetEntry) next[sk] = targetEntry;
            else delete next[sk];
            return {
              map: next,
              entryDeltas: { [sk]: targetEntry ? { op: "set", value: targetEntry } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, checkinMod.getStopState(doneStops, c.dataset.stopKey));
              });
              updateDayProgress();
            }
          }
        );
        return;
      }

      const dn = e.target.closest("[data-done-stop]");
      if (dn) {
        e.stopPropagation();
        const sk = dn.dataset.doneStop;
        const card = dn.closest(".tl-item");
        const tz = (card && card.dataset.stopZone) || card?.closest(".page")?.dataset.zone || "";
        const localIso = clockMod.formatLocalIso(tz, new Date());
        const toggledOpt = checkinMod.toggleStopDone(doneStops, sk, localIso);
        doneStops = toggledOpt.doneMap;
        const nowDone = toggledOpt.nowDone;
        const targetEntry = Object.prototype.hasOwnProperty.call(doneStops, sk) ? doneStops[sk] : null;
        if (card) {
          syncStopCardVisual(card, toggledOpt.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        showToast(nowDone ? t("done_collapsed") : t("restored_pending"));
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetEntry) next[sk] = targetEntry;
            else delete next[sk];
            return {
              map: next,
              entryDeltas: { [sk]: targetEntry ? { op: "set", value: targetEntry } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, checkinMod.getStopState(doneStops, c.dataset.stopKey));
              });
              updateDayProgress();
            }
          }
        );
        return;
      }

      const selMeal = e.target.closest("[data-select-meal]");
      if (selMeal) {
        const mk = selMeal.dataset.selectMeal;
        const pIdx = Number(selMeal.dataset.pickIdx);
        const card = document.querySelector(`.meal-card[data-meal-key="${mk}"]`);
        const chosenRow = card?.querySelector(`.meal-pick-row[data-pick-idx="${pIdx}"]`);
        const candId = chosenRow?.dataset.candId || "";
        const res = mealMod.toggleMealChoice(mealChoices, mk, pIdx, candId);
        mealChoices = res.mealChoices;
        const targetChoice = Object.prototype.hasOwnProperty.call(mealChoices, mk) ? mealChoices[mk] : undefined;
        if (card) card.classList.remove("showing-alts");
        if (res.selected) {
          const shortPick = (chosenRow?.dataset.pickName || t("meal_default_name")).split("（")[0].trim();
          showToast(t("meal_picked_name", { name: shortPick }));
        } else {
          showToast(t("meal_cleared"));
        }
        applyMealState(mk);
        updateDayProgress();
        enqueueProgressMutation(
          mealChoiceKey,
          () => mealChoices,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetChoice !== undefined) next[mk] = targetChoice;
            else delete next[mk];
            return {
              map: next,
              entryDeltas: { [mk]: targetChoice !== undefined ? { op: "set", value: targetChoice } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              mealChoices = commitRes.map;
              document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => applyMealState(c.dataset.mealKey));
              updateDayProgress();
            }
          }
        );
        return;
      }

      const swapMeal = e.target.closest("[data-toggle-meal-alts]");
      if (swapMeal) {
        const mk = swapMeal.dataset.toggleMealAlts;
        const card = document.querySelector(`.meal-card[data-meal-key="${mk}"]`);
        if (card) {
          card.classList.toggle("showing-alts");
          applyMealState(mk);
        }
        return;
      }

      const tc = e.target.closest("[data-toggle-cards]");
      if (tc) {
        const dk = tc.dataset.toggleCards;
        const boxes = [...document.querySelectorAll(`#${dk} .stop-more`)];
        const shouldOpen = !boxes.some((b) => b.open);
        boxes.forEach((b) => { if (shouldOpen) b.setAttribute("open", ""); else b.removeAttribute("open"); });
        syncDensityBtn(dk);
        return;
      }

      // Cross-day UTC [start, end) "现在 (Now)" jump
      const jnow = e.target.closest("[data-jump-now]");
      if (jnow) {
        const dk = jnow.dataset.jumpNow;
        const sec = document.getElementById(dk);
        const dayPagesAll = [...document.querySelectorAll('.page[data-tab="itinerary"]')];
        const datedPages = dayPagesAll.map((p) => ({
          id: p.id,
          date: p.dataset.date || "",
          day: p.dataset.day || "",
          zone: p.dataset.zone || "",
        }));
        const allItems = [...document.querySelectorAll(".tl-item")].map((c) => {
          const parentPage = c.closest(".page");
          return {
            id: c.id,
            dayKey: c.dataset.dayKey || (parentPage ? parentPage.id : dk),
            dayNo: parentPage ? parentPage.dataset.day : "",
            label: c.dataset.label || c.querySelector("h3")?.textContent.trim() || "",
            startUtc: c.dataset.startUtc || "",
            endUtc: c.dataset.endUtc || "",
            startMin: c.dataset.startMin !== undefined ? Number(c.dataset.startMin) : NaN,
            endMin: c.dataset.endMin !== undefined ? Number(c.dataset.endMin) : NaN,
          };
        });
        const res = clockMod.findNowTarget(allItems, Date.now(), {
          currentDayKey: dk,
          datedPages,
          currentZone: sec?.dataset.zone || "",
        });
        if (res && res.item) {
          jumpToTarget(res.switchedDayNo ? res.dayKey : null, res.item.id);
          const title = res.item.label || "";
          if (res.switchedDayNo) showToast(t("now_switched", { md: res.clk.md, label: res.clk.label, day: res.switchedDayNo, title }));
          else if (res.notTripDay) showToast(t("now_not_trip_day", { label: res.clk.label, title }));
          else showToast(t("now_located", { md: res.clk.md, label: res.clk.label, title }));
        }
        return;
      }

      const jn = e.target.closest("[data-jump-next]");
      if (jn) {
        const dk = jn.dataset.jumpNext;
        const cards = [...document.querySelectorAll(`.tl-item[data-day-key="${dk}"]`)];
        const nextCard = cards.find((c) => !checkinMod.isDoneEntry(doneStops[c.dataset.stopKey])) || cards[0];
        if (nextCard) jumpToTarget(null, nextCard.id);
        return;
      }

      const jc = e.target.closest("[data-jump-card]");
      if (jc) {
        closeDialog("leg-modal"); closeDialog("poster-lightbox"); closeDialog("search-modal");
        jumpToTarget(jc.dataset.jumpPage, jc.dataset.jumpCard);
        return;
      }

      const imDayBtn = e.target.closest(".imap-pill");
      if (imDayBtn) {
        imapActiveDay = imDayBtn.dataset.imday === "all" ? "all" : Number(imDayBtn.dataset.imday);
        renderImap();
        return;
      }
      const imCard = e.target.closest(".im-card");
      if (imCard && !e.target.closest("a")) { selectImapStop(imCard.dataset.imstop, true); return; }

      const link = e.target.closest("[data-view]");
      if (link) {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        e.preventDefault();
        const id = link.dataset.view;
        const mapDay = link.dataset.mapDay ? Number(link.dataset.mapDay) : null;
        const rawHref = link.getAttribute("href") || "";
        const anchorId = rawHref.startsWith("#") ? rawHref.slice(1) : "";
        const nextHash = "#" + (anchorId || id);
        if (location.hash !== nextHash) history.pushState(null, "", nextHash);
        showPage(id, { mapDay });
        if (anchorId && anchorId !== id) {
          setTimeout(() => document.getElementById(anchorId)?.scrollIntoView({ behavior: smoothScrollMode(), block: "start" }), 60);
        }
        return;
      }

      const mb = e.target.closest("#mobile-bar button[data-jump]");
      if (mb) {
        const id = mb.dataset.jump === "day-1" ? lastDayId : mb.dataset.jump;
        if (location.hash !== "#" + id) history.pushState(null, "", "#" + id);
        showPage(id);
        return;
      }

      const zbtn = e.target.closest(".zoom-map-btn");
      if (zbtn) {
        const svg = zbtn.closest(".surface-box, .map-box")?.querySelector("svg");
        if (svg) {
          const mt = document.getElementById("map-modal-title");
          if (mt) mt.textContent = t("poster_overview_zoom");
          const modalBody = document.getElementById("map-modal-body");
          modalBody.innerHTML = svg.outerHTML;
          mediaMod.hydrateMedia(modalBody, mediaTable, prodImgs);
          openDialog("map-modal");
        }
      }
    });

    document.getElementById("imap-opt-toggle")?.addEventListener("click", (e) => {
      imapShowOpt = !imapShowOpt;
      e.currentTarget.classList.toggle("active", imapShowOpt);
      e.currentTarget.setAttribute("aria-pressed", String(imapShowOpt));
      renderImap();
    });
    ["leg-modal", "poster-lightbox", "map-modal", "search-modal", "product-lightbox", "rescue-modal"].forEach((id) => {
      document.getElementById(id)?.addEventListener("click", (e) => { if (e.target.id === id) closeDialog(id); });
    });

    // Offline 「回酒店 / 去机场」 Rescue Card controller (Micro-feature ②)
    (() => {
      const rBtn = document.getElementById("btn-open-rescue");
      const rDlg = document.getElementById("rescue-modal");
      if (!rBtn || !rDlg) return;
      let rOpener = null;
      const rescueMeta = appData.rescue || {};
      const staysById = rescueMeta.stays_by_id || {};
      const dayStayMap = rescueMeta.day_stay_map || {};
      const defaultStayId = rescueMeta.default_stay_id || "";

      function syncRescueStayForActiveDay() {
        const activePage = document.querySelector(".page.active");
        const dayKey = activePage && activePage.id && activePage.id.startsWith("day-") ? activePage.id : lastDayId;
        const mappedId = dayStayMap[dayKey] || "";
        const mappedStay = mappedId ? staysById[mappedId] : null;
        let chosen = mappedStay;
        let badgeTxt = t("rescue_stay_tonight");
        if (!chosen || chosen.is_departure_only) {
          chosen = (defaultStayId && staysById[defaultStayId]) || chosen;
          badgeTxt = mappedStay && mappedStay.is_departure_only ? t("rescue_stay_airport") : t("rescue_stay_tonight");
        }
        if (!chosen) return;
        const setTxt = (id, txt, hideIfEmpty) => {
          const el = document.getElementById(id);
          if (!el) return;
          el.textContent = txt || "";
          if (hideIfEmpty) el.hidden = !txt;
        };
        setTxt("rescue-stay-badge", badgeTxt, false);
        setTxt("rescue-stay-name", chosen.name, false);
        setTxt("rescue-stay-status", chosen.status, true);
        setTxt("rescue-stay-loc", chosen.location, true);
        setTxt("rescue-stay-local", chosen.local, false);
        const cutEl = document.getElementById("rescue-stay-cutoff");
        if (cutEl) {
          const sp = cutEl.querySelector("span") || cutEl;
          sp.textContent = chosen.checkin_cutoff || "";
          cutEl.hidden = !chosen.checkin_cutoff;
        }
        const accEl = document.getElementById("rescue-stay-access");
        if (accEl) {
          const sp = accEl.querySelector("span") || accEl;
          sp.textContent = chosen.access || "";
          accEl.hidden = !chosen.access;
        }
        const navEl = document.getElementById("rescue-stay-nav");
        if (navEl && chosen.from_me_url) {
          navEl.dataset.webUrl = chosen.from_me_url;
          navEl.setAttribute("href", mapLinkHref(chosen.from_me_url));
          if (isMobileUA) navEl.removeAttribute("target");
        }
        const cpEl = document.getElementById("rescue-stay-copy");
        if (cpEl) cpEl.dataset.copy = chosen.local || chosen.name || "";
      }

      rDlg.addEventListener("close", () => {
        if (rOpener && typeof rOpener.focus === "function" && document.contains(rOpener)) rOpener.focus();
        rOpener = null;
      });
      rBtn.addEventListener("click", (e) => {
        rOpener = e.currentTarget;
        syncRescueStayForActiveDay();
        adaptMobileMapLinks(rDlg);
        openDialog("rescue-modal");
      });
    })();
    document.getElementById("btn-print-prep")?.addEventListener("click", () => window.print());

    // ---------- 6. Offline Quick Search (minimal whitelisted #trip-data payload) ----------
    let searchIndex = [];
    try {
      const td = JSON.parse(document.getElementById("trip-data")?.textContent || "{}");
      if (Array.isArray(td.search_index)) searchIndex = td.search_index;
    } catch (_) {
      searchIndex = [];
    }

    const searchInput = document.getElementById("search-input");
    const searchRes = document.getElementById("search-results");
    function renderSearch(q) {
      if (!searchRes) return;
      const kw = String(q || "").trim().toLowerCase();
      const hits = kw ? searchIndex.filter((it) => String(it.hay || "").includes(kw)).slice(0, 20) : searchIndex.slice(0, 10);
      if (!hits.length) {
        searchRes.innerHTML = `<div style="padding:18px;text-align:center;color:var(--muted);font-size:13px">${esc(t("search_no_match_hint"))}</div>`;
        return;
      }
      searchRes.innerHTML = hits
        .map(
          (it) =>
            `<button type="button" class="sr-item" data-jump-page="${esc(it.page)}" data-jump-card="${esc(it.target)}">` +
            `<div class="sr-top"><span class="sr-tag ${esc(it.kind)}">${esc(it.tag)}</span><strong>${esc(it.title)}</strong></div>` +
            (it.sub ? `<small>${esc(String(it.sub).slice(0, 120))}</small>` : "") +
            `</button>`
        )
        .join("");
    }
    function openSearch() {
      openDialog("search-modal");
      renderSearch(searchInput?.value || "");
      setTimeout(() => searchInput?.focus(), 40);
    }
    document.getElementById("btn-open-search")?.addEventListener("click", openSearch);
    searchInput?.addEventListener("input", () => renderSearch(searchInput.value));
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); return; }
      if (e.key === "Enter" || e.key === " ") {
        const hitEl = e.target.closest && e.target.closest(".hit-shape[data-leg][data-day]");
        if (hitEl) { e.preventDefault(); openLegModal(hitEl.dataset.day, Number(hitEl.dataset.leg)); }
      }
    });

    const fabTop = document.getElementById("fab-top");
    window.addEventListener("scroll", () => { if (fabTop) fabTop.classList.toggle("show", window.scrollY > 440); }, { passive: true });
    fabTop?.addEventListener("click", () => window.scrollTo({ top: 0, behavior: smoothScrollMode() }));

    // ---------- 7. Offline Packing & Prep Persistence ----------
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(storageKey) || "{}"); } catch (_) {}
    const allBoxes = [...document.querySelectorAll(".chk-row input[data-chk]")];
    let activeFilter = "all";
    function updatePrepStats() {
      const total = allBoxes.length;
      const done = allBoxes.filter((cb) => cb.checked).length;
      const pct = total ? Math.round((done / total) * 100) : 0;
      const txtEl = document.getElementById("prep-progress-txt");
      const barEl = document.getElementById("prep-progress-bar");
      if (txtEl) txtEl.textContent = t("prep_progress", { done, total, pct });
      if (barEl) barEl.style.transform = `scaleX(${pct / 100})`;
      document.querySelectorAll(".pack-stat[data-stat]").forEach((st) => {
        const g = st.dataset.stat;
        const gBoxes = allBoxes.filter((cb) => cb.closest(".chk-row")?.dataset.group === g);
        st.textContent = `${gBoxes.filter((cb) => cb.checked).length}/${gBoxes.length}`;
      });
      let visibleCount = 0;
      allBoxes.forEach((cb) => {
        const row = cb.closest(".chk-row");
        if (!row) return;
        const hide = (activeFilter === "todo" && cb.checked) || (activeFilter === "p0" && row.dataset.prio !== "P0");
        row.classList.toggle("filtered-out", hide);
        if (!hide) visibleCount++;
      });
      const prepEmpty = document.getElementById("prep-empty-state");
      if (prepEmpty) prepEmpty.hidden = total === 0 || visibleCount > 0;
    }
    allBoxes.forEach((cb) => {
      if (saved[cb.dataset.chk]) { cb.checked = true; cb.closest(".chk-row")?.classList.add("done"); }
      cb.addEventListener("change", () => {
        saved[cb.dataset.chk] = cb.checked;
        cb.closest(".chk-row")?.classList.toggle("done", cb.checked);
        try { localStorage.setItem(storageKey, JSON.stringify(saved)); } catch (_) {}
        updatePrepStats();
      });
    });
    document.querySelectorAll(".pf-btn[data-pfilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeFilter = btn.dataset.pfilter;
        document.querySelectorAll(".pf-btn[data-pfilter]").forEach((b) => b.classList.toggle("active", b === btn));
        updatePrepStats();
      });
    });
    document.getElementById("prep-reset-btn")?.addEventListener("click", () => {
      if (!confirm(t("prep_reset_confirm"))) return;
      saved = {};
      allBoxes.forEach((cb) => { cb.checked = false; cb.closest(".chk-row")?.classList.remove("done"); });
      try { localStorage.removeItem(storageKey); } catch (_) {}
      updatePrepStats();
    });
    updatePrepStats();

    // Flown flight explicit confirmation persistence with route snapshot (P0-D)
    const flownKey = storageKey + "-flown";
    let flownSaved = {};
    try { flownSaved = JSON.parse(localStorage.getItem(flownKey) || "{}"); } catch (_) {}
    function flightSnapshotFromEl(cb) {
      return {
        flight_id: String(cb.dataset.flownFlight || "").trim(),
        origin: String(cb.dataset.flightOrigin || "").trim().toUpperCase(),
        destination: String(cb.dataset.flightDest || "").trim().toUpperCase(),
        dep_date: String(cb.dataset.flightDepDate || "").trim(),
        flight_no: String(cb.dataset.flightNo || "").trim().toUpperCase(),
      };
    }
    document.querySelectorAll("input[data-flown-flight]").forEach((cb) => {
      const fid = cb.dataset.flownFlight;
      if (flownSaved[fid]) cb.checked = true;
      cb.addEventListener("change", () => {
        const checked = cb.checked;
        const snap = checked ? flightSnapshotFromEl(cb) : null;
        if (checked) flownSaved[fid] = snap;
        else delete flownSaved[fid];
        enqueueProgressMutation(
          flownKey,
          () => flownSaved,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (checked) next[fid] = snap;
            else delete next[fid];
            return {
              map: next,
              entryDeltas: { [fid]: checked ? { op: "set", value: snap } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              flownSaved = commitRes.map;
              document.querySelectorAll("input[data-flown-flight]").forEach((el) => {
                el.checked = Boolean(flownSaved[el.dataset.flownFlight]);
              });
            }
          }
        );
      });
    });

    // ---------- 8. Shopping Persistence, Filters & On-Demand Carry-On Weight Bar ----------
    const shopBoxes = [...document.querySelectorAll(".shop-row input[data-shop-chk]")];
    let shopFilter = "all";
    let shopCat = "all";
    const luggageBarEl = document.getElementById("shop-luggage-bar");
    const luggageKey = storageKey + "-luggage";
    const lugMeta = appData.luggage || null;
    let lugPrefs = {
      baseBagG: 0,
      cabinLimitKg: lugMeta && lugMeta.default_cabin_kg ? Number(lugMeta.default_cabin_kg) : 7,
    };
    if (luggageBarEl) {
      try {
        const storedLug = JSON.parse(localStorage.getItem(luggageKey) || "null");
        if (storedLug && typeof storedLug === "object") {
          if (Number.isFinite(Number(storedLug.baseBagG)) && Number(storedLug.baseBagG) >= 0) {
            lugPrefs.baseBagG = Math.round(Number(storedLug.baseBagG));
          }
          if (Number.isFinite(Number(storedLug.cabinLimitKg)) && Number(storedLug.cabinLimitKg) > 0) {
            lugPrefs.cabinLimitKg = Number(storedLug.cabinLimitKg);
          }
        }
      } catch (_) {}
    }

    function saveLugPrefs() {
      try { localStorage.setItem(luggageKey, JSON.stringify(lugPrefs)); } catch (_) {}
    }

    function updateLuggageBar() {
      if (!luggageBarEl || !lugMeta) return;
      const items = Array.isArray(lugMeta.items) ? lugMeta.items : [];
      const st = luggageMod.computeCarryOnState(items, shopSaved, lugPrefs);
      const statEl = document.getElementById("lug-stat");
      const fillEl = document.getElementById("lug-fill");
      const hintEl = document.getElementById("lug-hint");
      const pct = st.limitG ? Math.min(100, Math.round((st.totalKnownG / st.limitG) * 100)) : 0;

      if (fillEl) {
        fillEl.style.width = pct + "%";
        fillEl.classList.toggle("is-tight", st.status === "tight");
        fillEl.classList.toggle("is-over", st.status === "over");
      }
      if (statEl) {
        statEl.className = "lug-stat" + (st.status === "over" ? " is-over" : st.status === "tight" ? " is-tight" : st.status === "unknown" ? " is-unknown" : "");
        if (st.unknownCount > 0) {
          statEl.textContent = t("lug_stat_unknown", {
            known: luggageMod.formatGrams(st.totalKnownG),
            count: st.unknownCount,
            limit: st.limitKg,
          });
        } else if (st.isOverweight) {
          statEl.textContent = t("lug_stat_over", {
            known: luggageMod.formatGrams(st.totalKnownG),
            limit: st.limitKg,
            over: luggageMod.formatGrams(st.overweightG),
          });
        } else if (st.remainingG !== null) {
          statEl.textContent = t("lug_stat_remain", {
            known: luggageMod.formatGrams(st.totalKnownG),
            limit: st.limitKg,
            remain: luggageMod.formatGrams(st.remainingG),
          });
        } else {
          statEl.textContent = t("lug_stat_measured", { known: luggageMod.formatGrams(st.totalKnownG) });
        }
      }
      if (hintEl) {
        hintEl.classList.toggle("is-over", st.isOverweight);
        const notes = [];
        if (st.isOverweight) {
          notes.push(t("lug_note_over", { over: luggageMod.formatGrams(st.overweightG) }));
          if (st.heaviest) {
            notes.push(t("lug_note_heaviest", { name: st.heaviest.name, weight: luggageMod.formatGrams(st.heaviest.total_g) }));
          }
        }
        if (st.unknownCount > 0) {
          notes.push(t("lug_note_unknown", { count: st.unknownCount }));
        } else if (!st.isOverweight) {
          notes.push(
            st.boughtUnits > 0
              ? t("lug_note_base", { base: luggageMod.formatGrams(st.baseBagG), units: st.boughtUnits })
              : t("lug_note_empty")
          );
        }
        hintEl.textContent = notes.join(" · ");
      }
      document.querySelectorAll("[data-lug-limit]").forEach((b) => {
        b.classList.toggle("active", Number(b.dataset.lugLimit) === Number(lugPrefs.cabinLimitKg));
      });
    }

    if (luggageBarEl) {
      const baseInp = document.getElementById("lug-base-kg");
      if (baseInp) {
        baseInp.value = lugPrefs.baseBagG ? String((lugPrefs.baseBagG / 1000).toFixed(2).replace(/\.?0+$/, "")) : "0";
        baseInp.addEventListener("input", () => {
          const v = Number(String(baseInp.value || "").replace(",", ".").trim());
          lugPrefs.baseBagG = Number.isFinite(v) && v >= 0 ? Math.round(v * 1000) : 0;
          saveLugPrefs();
          updateLuggageBar();
        });
      }
      luggageBarEl.querySelectorAll("[data-lug-limit]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const lim = Number(btn.dataset.lugLimit);
          if (Number.isFinite(lim) && lim > 0) {
            lugPrefs.cabinLimitKg = lim;
            saveLugPrefs();
            updateLuggageBar();
          }
        });
      });
    }

    function wireDrawerToggle(btnId, panelId, otherBtnId, otherPanelId) {
      const btn = document.getElementById(btnId);
      const panel = document.getElementById(panelId);
      if (!btn || !panel) return;
      btn.addEventListener("click", () => {
        const willOpen = panel.hidden;
        if (willOpen && otherPanelId) {
          const ob = document.getElementById(otherBtnId);
          const op = document.getElementById(otherPanelId);
          if (op) op.hidden = true;
          if (ob) ob.setAttribute("aria-expanded", "false");
        }
        panel.hidden = !willOpen;
        btn.setAttribute("aria-expanded", String(willOpen));
      });
    }
    wireDrawerToggle("btn-toggle-shop-tips", "shop-tips-panel", "btn-toggle-shop-poster", "shop-poster-panel");
    wireDrawerToggle("btn-toggle-shop-poster", "shop-poster-panel", "btn-toggle-shop-tips", "shop-tips-panel");

    function updateShopStats() {
      if (!shopBoxes.length) return;
      const total = shopBoxes.length;
      const done = shopBoxes.filter((cb) => cb.checked).length;
      const pct = total ? Math.round((done / total) * 100) : 0;
      const txtEl = document.getElementById("shop-progress-txt");
      const barEl = document.getElementById("shop-progress-bar");
      if (txtEl) txtEl.textContent = t("shop_progress", { done, total, pct });
      if (barEl) barEl.style.transform = `scaleX(${pct / 100})`;
      document.querySelectorAll(".pack-stat[data-shop-stat]").forEach((st) => {
        const g = st.dataset.shopStat;
        const gBoxes = shopBoxes.filter((cb) => cb.closest(".shop-row")?.dataset.shopGroup === g);
        st.textContent = `${gBoxes.filter((cb) => cb.checked).length}/${gBoxes.length}`;
      });
      let visibleCount = 0;
      shopBoxes.forEach((cb) => {
        const row = cb.closest(".shop-row");
        if (!row) return;
        const hideByState =
          (shopFilter === "todo" && cb.checked) ||
          (shopFilter === "must" && row.dataset.shopMust !== "1") ||
          (shopFilter === "airport" && row.dataset.shopAirport !== "1");
        const hideByCat = shopCat !== "all" && row.dataset.shopCat !== shopCat;
        const hidden = hideByState || hideByCat;
        row.classList.toggle("filtered-out", hidden);
        if (!hidden) visibleCount++;
      });
      document.querySelectorAll(".shop-section[data-shop-sec]").forEach((sec) => {
        const anyVis = [...sec.querySelectorAll(".shop-row")].some((r) => !r.classList.contains("filtered-out"));
        sec.classList.toggle("sec-hidden", !anyVis);
      });
      const shopEmpty = document.getElementById("shop-empty-state");
      if (shopEmpty) shopEmpty.hidden = visibleCount > 0;
      updateLuggageBar();
    }

    function syncShopUI() {
      shopBoxes.forEach((cb) => {
        const pid = cb.dataset.shopChk;
        const qty = luggageMod.normalizeQty(shopSaved[pid]);
        cb.checked = qty > 0;
        cb.closest(".shop-row")?.classList.toggle("done", qty > 0);
        const qtySpan = cb.closest(".shop-row")?.querySelector(`[data-qty-val="${pid}"]`);
        if (qtySpan) qtySpan.textContent = String(Math.max(1, qty));
      });
      syncPlbBuyBtn();
      updateShopStats();
    }

    shopBoxes.forEach((cb) => {
      const pid = cb.dataset.shopChk;
      cb.addEventListener("change", () => {
        const checked = cb.checked;
        const curQ = luggageMod.normalizeQty(shopSaved[pid]);
        const targetVal = checked ? (curQ > 0 ? curQ : 1) : null;
        if (checked) shopSaved[pid] = targetVal;
        else delete shopSaved[pid];
        cb.closest(".shop-row")?.classList.toggle("done", checked);
        const qs = cb.closest(".shop-row")?.querySelector(`[data-qty-val="${pid}"]`);
        if (qs) qs.textContent = String(Math.max(1, luggageMod.normalizeQty(shopSaved[pid])));
        updateShopStats();
        enqueueProgressMutation(
          shopKey,
          () => shopSaved,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (checked) {
              const liveQ = luggageMod.normalizeQty(next[pid]);
              const v = liveQ > 0 ? liveQ : targetVal || 1;
              next[pid] = v;
              return { map: next, entryDeltas: { [pid]: { op: "set", value: v } } };
            }
            delete next[pid];
            return { map: next, entryDeltas: { [pid]: { op: "delete" } } };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              shopSaved = commitRes.map;
              syncShopUI();
            }
          }
        );
      });
    });

    document.addEventListener("click", (e) => {
      const qBtn = e.target.closest("[data-qty-delta]");
      if (!qBtn) return;
      const pid = qBtn.dataset.qtyPid;
      const delta = Number(qBtn.dataset.qtyDelta);
      if (!pid || !delta) return;
      const cur = luggageMod.normalizeQty(shopSaved[pid]);
      const nextOpt = Math.max(0, cur + delta);
      const cb = document.querySelector(`input[data-shop-chk="${pid}"]`);
      if (nextOpt === 0) {
        delete shopSaved[pid];
        if (cb) { cb.checked = false; cb.closest(".shop-row")?.classList.remove("done"); }
      } else {
        shopSaved[pid] = nextOpt;
        if (cb) { cb.checked = true; cb.closest(".shop-row")?.classList.add("done"); }
      }
      const qs = document.querySelector(`[data-qty-val="${pid}"]`);
      if (qs) qs.textContent = String(Math.max(1, nextOpt));
      updateShopStats();
      enqueueProgressMutation(
        shopKey,
        () => shopSaved,
        (liveMap) => {
          const next = Object.assign({}, liveMap);
          const liveQ = Math.max(0, luggageMod.normalizeQty(next[pid]) + delta);
          if (liveQ === 0) {
            delete next[pid];
            return { map: next, entryDeltas: { [pid]: { op: "delete" } } };
          }
          next[pid] = liveQ;
          return { map: next, entryDeltas: { [pid]: { op: "set", value: liveQ } } };
        },
        (commitRes) => {
          if (commitRes && commitRes.map) {
            shopSaved = commitRes.map;
            syncShopUI();
          }
        }
      );
    });

    document.querySelectorAll(".pf-btn[data-sfilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        shopFilter = btn.dataset.sfilter;
        document.querySelectorAll(".pf-btn[data-sfilter]").forEach((b) => b.classList.toggle("active", b === btn));
        updateShopStats();
      });
    });
    document.querySelectorAll(".pf-btn[data-scat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        shopCat = btn.dataset.scat;
        document.querySelectorAll(".pf-btn[data-scat]").forEach((b) => b.classList.toggle("active", b === btn));
        updateShopStats();
      });
    });
    document.getElementById("shop-reset-btn")?.addEventListener("click", () => {
      if (!confirm(t("shop_reset_confirm"))) return;
      shopSaved = {};
      syncShopUI();
      enqueueProgressMutation(
        shopKey,
        () => ({}),
        () => ({ map: {}, clearSection: true }),
        (commitRes) => {
          if (commitRes && commitRes.map) {
            shopSaved = commitRes.map;
            syncShopUI();
          }
        }
      );
    });
    document.getElementById("btn-zoom-shop-poster")?.addEventListener("click", () => {
      const img = document.getElementById("shop-poster-img");
      if (!img) return;
      const mt = document.getElementById("map-modal-title");
      if (mt) mt.textContent = t("shop_poster_title");
      const wAttr = img.naturalWidth ? ` width="${img.naturalWidth}" height="${img.naturalHeight}"` : "";
      document.getElementById("map-modal-body").innerHTML =
        `<img src="${img.src}"${wAttr} style="width:100%;height:auto;border-radius:10px;display:block" alt="${esc(t("shop_poster_title"))}">`;
      openDialog("map-modal");
    });
    syncShopUI();

    // ---------- 9. Solo 2-in-1 Drawer (Web Locks Ledger + FX + Trip-Pack/v1 Export) ----------
    (() => {
      const dlg = document.getElementById("solo-tools-modal");
      if (!dlg) return;
      const tf = appData.tax_fx || {};
      const meta = appData.solo_ledger || {};
      const MINOR = meta.minor_units || ledgerMod.DEFAULT_MINOR;
      const BASE = String(tf.base_currency || "CNY");
      const LOCAL = String(tf.local_currency || BASE);
      const KEY = String(meta.storage_key || "travel:trip:solo-ledger:v1");
      const FX_KEY = KEY + ":fx";
      const DRAFT_SCHEMA = String(meta.draft_schema || "solo-ledger-draft/v1");
      const ledgerCfg = {
        tripId: canonicalTripId || String(meta.trip_id || ""),
        legacyTripIds,
        baseCurrency: BASE,
        minorUnits: MINOR,
        draftSchema: DRAFT_SCHEMA,
      };
      const $ = (id) => document.getElementById(id);
      const digits = (c) => ledgerMod.digitsOf(MINOR, c);
      const parseDec = ledgerMod.parseDec;
      const toMinor = (s, c) => ledgerMod.toMinor(s, c, MINOR);
      const convMinor = (a, c, fx, b) => ledgerMod.convMinor(a, c, fx, b, MINOR);
      const pctOf = ledgerMod.pctOf;
      const fmt = (m, c) => ledgerMod.fmt(m, c, MINOR);
      const plainMajor = (m, c) => ledgerMod.plainMajor(m, c, MINOR);

      function uuid() {
        try { if (window.crypto && crypto.randomUUID) return crypto.randomUUID(); } catch (_) {}
        const b = new Uint8Array(16);
        (window.crypto || {}).getRandomValues ? crypto.getRandomValues(b) : b.forEach((_, i) => { b[i] = Math.floor(Math.random() * 256); });
        b[6] = (b[6] & 0x0f) | 0x40;
        b[8] = (b[8] & 0x3f) | 0x80;
        const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
        return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
      }

      let fxOverride = null;
      try {
        const o = JSON.parse(localStorage.getItem(FX_KEY) || "null");
        if (o && parseDec(o.rate) && parseDec(o.rate).n > 0n) fxOverride = o;
      } catch (_) {}
      const fxDefault = LOCAL === BASE ? "1" : parseDec(tf.fx_rate) && parseDec(tf.fx_rate).n > 0n ? String(tf.fx_rate) : "";
      const fxRate = () => (fxOverride ? String(fxOverride.rate) : fxDefault);
      const hasFx = () => LOCAL === BASE || Boolean(parseDec(fxRate()) && parseDec(fxRate()).n > 0n);

      let state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      let degradedWarnText = "";
      const isStorageUnreadableState = (st) =>
        Boolean(st && st._corrupt && st._corruptCode === "storage_unreadable");
      function syncCorruptBanner() {
        const blocked = ledgerMod.isStateBlocked(state);
        const storageUnreadable = isStorageUnreadableState(state);
        const genuineCorrupt = blocked && !storageUnreadable;
        const rawBtn = $("sl-export-raw");
        const expBtn = $("sl-export");
        const packBtn = $("sl-export-pack");
        const addBtn = $("sl-add");
        const impBtn = $("sl-import");
        if (genuineCorrupt && ledgerStorage && typeof ledgerStorage.markCorrupt === "function") {
          ledgerStorage.markCorrupt(state._corruptCode || "corrupt_ledger");
        }
        if (blocked) {
          showStorageWarn(
            storageUnreadable
              ? t("storage_session_only")
              : state._corruptError || t("storage_corrupt")
          );
          if (rawBtn) rawBtn.hidden = !genuineCorrupt;
        } else {
          if (rawBtn) rawBtn.hidden = true;
        }
        // Keep ledger mutations & ledger-only draft export blocked whenever ledger state is unreadable or corrupt;
        // keep Export Trip Pack & Import enabled for progress-only backup/restore when storage is merely unreadable.
        [expBtn, addBtn].forEach((b) => {
          if (!b) return;
          b.disabled = blocked;
          b.setAttribute("aria-disabled", String(blocked));
        });
        [packBtn, impBtn].forEach((b) => {
          if (!b) return;
          b.disabled = genuineCorrupt;
          b.setAttribute("aria-disabled", String(genuineCorrupt));
        });
        renderStorageBanner();
      }
      function showStorageWarn(msg) {
        const w = $("sl-storage-warn");
        if (!w) return;
        const txt = msg || (state && state._corrupt ? state._corruptError : "") || degradedWarnText || "";
        w.textContent = txt;
        w.hidden = !txt;
      }
      window.__travelRefreshLedgerUI = () => {
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        renderLedger();
      };
      const byId = () => Object.fromEntries(state.events.map((e) => [e.event_id, e]));
      const refundedOf = (id) => ledgerMod.refundedOfEvents(state.events, id);
      const baseOf = (ev) => ledgerMod.baseOfEvent(ev, BASE, MINOR);

      let formCur = LOCAL === BASE ? "base" : "local";
      let formKind = "expense";
      let formCat = "餐饮";
      const curCode = () => (formCur === "local" ? LOCAL : BASE);
      const setPressed = (sel, attr, val) => dlg.querySelectorAll(sel).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset[attr] === val)));
      const setErr = (msg) => { const el = $("sl-error"); if (el) el.textContent = msg || ""; };

      function refreshRefundTargets(preferId) {
        const sel = $("sl-refund-target");
        if (!sel) return;
        const opts = state.events.filter((e) => e.kind === "expense" && refundedOf(e.event_id) < e.amount_minor).slice().reverse();
        sel.innerHTML = opts.length
          ? opts.map((e) => `<option value="${esc(e.event_id)}">${esc(catLabel(e.category))} · ${esc(fmt(e.amount_minor - refundedOf(e.event_id), e.currency))}${e.note ? " · " + esc(e.note) : ""}</option>`).join("")
          : `<option value="">${esc(t("ledger_no_refund_targets"))}</option>`;
        if (preferId && opts.some((e) => e.event_id === preferId)) sel.value = preferId;
        syncRefundCurrency();
      }
      function syncRefundCurrency() {
        if (formKind !== "refund") return;
        const target = byId()[$("sl-refund-target")?.value || ""];
        if (target) {
          formCur = target.currency === LOCAL ? "local" : "base";
          setPressed("[data-cur]", "cur", formCur);
        }
      }
      function setKind(kind, preferId) {
        formKind = kind === "refund" ? "refund" : "expense";
        setPressed("[data-kind]", "kind", formKind);
        const sel = $("sl-refund-target");
        if (sel) sel.hidden = formKind !== "refund";
        $("sl-cats-pick")?.toggleAttribute("hidden", formKind === "refund");
        dlg.querySelectorAll("[data-cur]").forEach((b) => { b.disabled = formKind === "refund"; });
        if (formKind === "refund") refreshRefundTargets(preferId);
        setErr("");
      }

      async function addEvent() {
        let cur = curCode();
        let reverses = "";
        let category = formCat;
        if (formKind === "refund") {
          const target = byId()[$("sl-refund-target")?.value || ""];
          if (!target) { setErr(t("ledger_err_pick_refund")); return; }
          cur = target.currency;
          reverses = target.event_id;
          category = target.category;
          const amtR = toMinor($("sl-amount").value, cur);
          const remain = target.amount_minor - refundedOf(target.event_id);
          if (!amtR || amtR <= 0) { setErr(t("ledger_err_bad_refund_amount", { cur, digits: digits(cur) })); return; }
          if (amtR > remain) { setErr(t("ledger_err_refund_over", { remain: fmt(remain, cur) })); return; }
        }
        const amt = toMinor($("sl-amount").value, cur);
        if (!amt || amt <= 0) { setErr(t("ledger_err_bad_amount", { cur, digits: digits(cur) })); return; }
        const fx = cur === BASE ? "1" : fxRate();
        if (cur !== BASE && (!parseDec(fx) || parseDec(fx).n === 0n)) {
          setErr(t("ledger_err_no_fx", { cur, base: BASE }));
          return;
        }
        const ev = {
          event_id: "m-" + uuid(),
          ts: new Date().toISOString(),
          kind: formKind,
          amount_minor: amt,
          currency: cur,
          fx_to_base: fx,
          base_currency: BASE,
          base_amount_minor: convMinor(amt, cur, fx, BASE),
          category,
          note: String($("sl-note").value || "").trim().slice(0, 60),
          linked_entity_id: "",
          reverses_event_id: reverses,
          source: "mobile_draft",
        };
        const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, { type: "add", event: ev });
        state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
        syncCorruptBanner();
        if (res.blocked || res.storageError) {
          showStorageWarn(res.error);
          setErr(res.error || t("storage_corrupt"));
          renderLedger();
          return;
        }
        showStorageWarn("");
        if (!res.ok) {
          setErr(res.error || t("ledger_err_save_fail"));
          renderLedger();
          return;
        }
        $("sl-amount").value = "";
        $("sl-note").value = "";
        setErr("");
        if (formKind === "refund") setKind("expense");
        renderLedger();
        showToast(ev.kind === "refund" ? t("ledger_saved_refund", { amt: fmt(amt, cur) }) : t("ledger_saved_expense", { amt: fmt(amt, cur) }));
      }

      function renderLedger() {
        let spent = 0, refunded = 0, localNet = 0, unconvCount = 0;
        const cats = {};
        const idx = byId();
        for (const ev of state.events) {
          const b = baseOf(ev);
          const sign = ev.kind === "refund" ? -1 : 1;
          if (ev.currency === LOCAL && LOCAL !== BASE) localNet += sign * ev.amount_minor;
          if (b == null) { unconvCount++; continue; }
          if (sign > 0) spent += b; else refunded += b;
          const cat = ev.kind === "refund" ? ((idx[ev.reverses_event_id] || {}).category || ev.category) : ev.category;
          cats[cat] = (cats[cat] || 0) + sign * b;
        }
        const net = spent - refunded;
        $("sl-net-base").textContent = fmt(net, BASE);
        const unconvTxt = unconvCount ? t("ledger_unconv_tail", { n: unconvCount }) : "";
        $("sl-net-local").textContent =
          (LOCAL !== BASE
            ? t("ledger_net_local", { local: fmt(localNet, LOCAL), spent: fmt(spent, BASE), refunded: fmt(refunded, BASE) })
            : t("ledger_net_base_only", { spent: fmt(spent, BASE), refunded: fmt(refunded, BASE) })) + unconvTxt;
        const bud = meta.budget || {};
        const toBase = (v) =>
          v == null ? null : bud.currency === BASE ? v : bud.currency === LOCAL && hasFx() ? convMinor(v, LOCAL, fxRate(), BASE) : null;
        const bMin = toBase(bud.min_minor), bMax = toBase(bud.max_minor);
        const bar = $("sl-budget-bar");
        if (bMax) {
          const pct = Math.max(0, Math.round((net / bMax) * 100));
          bar.hidden = false;
          bar.classList.toggle("over", net > bMax);
          bar.firstElementChild.style.width = Math.min(100, pct) + "%";
          const budRange = `${fmt(bMin || bMax, BASE)}${bMin && bMin !== bMax ? "–" + fmt(bMax, BASE).replace(BASE + " ", "") : ""}`;
          $("sl-budget-txt").textContent = t("ledger_budget_used", { range: budRange, pct }) + (net > bMax ? t("ledger_budget_over") : "");
        } else {
          bar.hidden = true;
          $("sl-budget-txt").textContent = t("ledger_budget_none");
        }
        $("sl-cats").innerHTML = Object.entries(cats).filter(([, v]) => v !== 0).map(([c, v]) => `<span class="sl-chip">${esc(catLabel(c))} ${esc(fmt(v, BASE))}</span>`).join("");
        $("sl-count").textContent = String(state.events.length);
        const list = $("sl-list");
        if (!state.events.length) {
          list.innerHTML = `<li class="sl-empty">${esc(t("ledger_empty"))}</li>`;
          return;
        }
        const referenced = new Set(state.events.filter((e) => e.kind === "refund").map((e) => e.reverses_event_id));
        list.innerHTML = state.events
          .slice()
          .reverse()
          .map((ev) => {
            const isR = ev.kind === "refund";
            const remain = isR ? 0 : ev.amount_minor - refundedOf(ev.event_id);
            const when = (() => {
              const d = new Date(ev.ts);
              return isNaN(d) ? "" : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
            })();
            const rawCat = isR ? ((idx[ev.reverses_event_id] || {}).category || ev.category) : ev.category;
            const title = isR ? t("ledger_refund_prefix", { cat: catLabel(rawCat) }) : catLabel(rawCat);
            const sub = [when, ev.note].filter(Boolean).join(" · ");
            const bVal = baseOf(ev);
            const baseTxt = ev.currency !== BASE ? `<small>${bVal == null ? esc(t("ledger_no_fx_short")) : "≈ " + esc(fmt(bVal, BASE))}</small>` : "";
            const acts = [
              !isR && remain > 0 ? `<button type="button" class="sl-mini" data-sl-refund="${esc(ev.event_id)}">${esc(t("ledger_refund_btn"))}</button>` : "",
              !referenced.has(ev.event_id) ? `<button type="button" class="sl-mini danger" data-sl-undo="${esc(ev.event_id)}">${esc(t("ledger_undo_btn"))}</button>` : "",
            ].join("");
            return (
              `<li class="sl-item${isR ? " is-refund" : ""}"><div class="sl-item-main"><strong>${esc(title)}</strong><small>${esc(sub)}</small></div>` +
              `<div class="sl-amt">${isR ? "−" : ""}${esc(fmt(ev.amount_minor, ev.currency))}${baseTxt}</div>` +
              (acts ? `<div class="sl-item-acts">${acts}</div>` : "") +
              "</li>"
            );
          })
          .join("");
      }

      function triggerDownloadJson(obj, filename) {
        const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
      }

      function exportDraft() {
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        if (ledgerMod.isStateBlocked(state)) {
          const msg = state._corruptError || t("storage_corrupt");
          setErr(msg);
          showToast(t("ledger_corrupt_export_toast"));
          return;
        }
        const payload = ledgerMod.exportLedgerDraft(state, ledgerCfg);
        triggerDownloadJson(payload, "solo-ledger-draft.json");
        showToast(t("ledger_export_ok", { n: state.events.length }));
      }

      function exportRawBackup() {
        let raw = "";
        try { raw = ledgerStorage.getItem(KEY) || ""; } catch (_) { raw = (state && state._corruptRaw) || ""; }
        const blob = new Blob([String(raw)], { type: "text/plain;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "solo-ledger-raw-backup.txt";
        document.body.appendChild(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
        showToast(t("ledger_raw_backup_ok"));
      }

      function collectCurrentTripPack() {
        // Re-read ALL latest durable slices + replay any local pending entry deltas so concurrent tabs are never missed
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        const latestDone = readEffectiveMap(doneKey, doneStops);
        const latestMeals = readEffectiveMap(mealChoiceKey, mealChoices);
        const latestShop = readEffectiveMap(shopKey, shopSaved);
        const latestFlown = readEffectiveMap(flownKey, flownSaved);

        const checkins = [];
        document.querySelectorAll('.tl-item[data-item-kind="stop"]').forEach((card) => {
          const sk = card.dataset.stopKey;
          const norm = checkinMod.normalizeCheckinEntry(latestDone[sk]);
          if (!norm) return;
          const rec = {
            day_id: card.dataset.dayId || "",
            stop_id: card.dataset.stopId || "",
            state: norm.state,
          };
          if (norm.visited_at) rec.visited_at = norm.visited_at;
          checkins.push(rec);
        });

        const mealOut = [];
        document.querySelectorAll(".meal-card[data-meal-key]").forEach((card) => {
          const mk = card.dataset.mealKey;
          const raw = latestMeals[mk];
          if (raw === undefined || raw === null || raw === "") return;
          const rows = [...card.querySelectorAll(".meal-pick-row")].map((r) => ({
            candId: r.dataset.candId || "",
            pickIdx: r.dataset.pickIdx || "",
          }));
          const chosenIdx = mealMod.resolveMealSelection(rows, raw);
          if (chosenIdx < 0) return;
          const candId = rows[chosenIdx].candId || String(chosenIdx);
          mealOut.push({
            day_id: card.dataset.dayId || "",
            meal_id: card.dataset.mealId || "",
            cand_id: candId,
          });
        });

        const purchases = [];
        for (const [pid, rawQty] of Object.entries(latestShop || {})) {
          const q = luggageMod.normalizeQty(rawQty);
          if (q > 0) purchases.push({ item_id: pid, qty: q });
        }

        const flownIds = [];
        const flownFlights = [];
        for (const [k, v] of Object.entries(latestFlown || {})) {
          if (!v) continue;
          flownIds.push(k);
          if (v && typeof v === "object" && (v.origin || v.destination || v.dep_date || v.flight_no)) {
            flownFlights.push({
              flight_id: String(v.flight_id || k).trim(),
              origin: String(v.origin || "").trim().toUpperCase(),
              destination: String(v.destination || "").trim().toUpperCase(),
              dep_date: String(v.dep_date || "").trim(),
              flight_no: String(v.flight_no || "").trim().toUpperCase(),
            });
          } else {
            const cb = document.querySelector(`input[data-flown-flight="${CSS.escape(k)}"]`);
            if (cb) flownFlights.push(flightSnapshotFromEl(cb));
          }
        }

        return ledgerMod.buildTripPack({
          tripId: ledgerCfg.tripId,
          dataRevision: Number.isInteger(appData.data_revision) ? appData.data_revision : 1,
          baseCurrency: BASE,
          draftSchema: DRAFT_SCHEMA,
          ledgerState: state,
          allowOmittedLedger: isStorageUnreadableState(state),
          checkins,
          mealChoices: mealOut,
          purchases,
          flownFlightIds: flownIds,
          flownFlights,
        });
      }

      function exportTripPack() {
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        const storageUnreadable = isStorageUnreadableState(state);
        if (ledgerMod.isStateBlocked(state) && !storageUnreadable) {
          const msg = state._corruptError || t("export_pack_blocked");
          setErr(msg);
          showToast(t("export_pack_blocked"));
          return;
        }
        const pack = collectCurrentTripPack();
        triggerDownloadJson(pack, pack.ledger === null ? "trip-pack-progress.json" : "trip-pack.json");
        if (pack.ledger === null) {
          showToast(
            t("export_pack_progress_only_ok", {
              checkins: pack.checkins.length,
              meals: pack.meal_choices.length,
              purchases: pack.purchases.length,
            })
          );
        } else {
          showToast(
            t("export_pack_ok", {
              events: pack.ledger.events.length,
              checkins: pack.checkins.length,
              meals: pack.meal_choices.length,
              purchases: pack.purchases.length,
            })
          );
        }
      }

      // Expose test hook for Playwright / verify_handbook inspection without polluting UI
      window.__travelExportTripPack = collectCurrentTripPack;
      window.__travelLedgerCommit = (op, opts) =>
        ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, op, opts);

      async function importDraft(text) {
        const parsed = tripPackMod
          ? tripPackMod.parseImportPayload(text, {
              tripId: ledgerCfg.tripId,
              legacyTripIds,
              baseCurrency: BASE,
              isAllowedTripId: ledgerMod.isAllowedTripId,
            })
          : null;
        if (!parsed || !parsed.ok) {
          const code = parsed ? parsed.code : "bad_json";
          let msg = t("import_bad_json");
          if (code === "missing_data") msg = t("import_missing_data");
          else if (code === "malformed_progress_section") msg = t("import_malformed_progress", { section: parsed.section || "" });
          else if (code === "trip_id_mismatch") msg = t("import_tid_mismatch", { got: parsed.got, expected: parsed.expected });
          else if (code === "currency_mismatch") msg = t("import_cur_mismatch", { got: parsed.got, expected: parsed.expected });
          setErr(msg);
          showToast(msg);
          return { ok: false, error: msg, code };
        }
        const skipLedgerCommit = parsed.kind === "trip-pack" && Boolean(parsed.ledgerOmitted);
        let st = { added: 0, skipped: 0, conflicts: 0, invalid: 0 };
        if (!skipLedgerCommit) {
          const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, {
            type: "import",
            events: parsed.ledgerEvents,
            allowRestoreDeleted: true,
          });
          state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
          if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
          syncCorruptBanner();
          if (res.blocked || res.storageError) {
            showStorageWarn(res.error);
            setErr(res.error || t("import_blocked"));
            renderLedger();
            return { ok: false, error: res.error || t("import_blocked") };
          }
          showStorageWarn("");
          setErr("");
          renderLedger();
          st = res.stats || st;
        } else {
          setErr("");
        }

        // Full or progress-only trip-pack/v1 portable restore: coordinated strict durable merge under per-trip lock
        if (parsed.kind === "trip-pack") {
          const knownStopsExact = new Map();
          const stopBareCounts = Object.create(null);
          const stopBareTarget = Object.create(null);
          document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
            const sk = c.dataset.stopKey;
            const sid = c.dataset.stopId;
            if (sk) knownStopsExact.set(sk, sk);
            if (sid) {
              stopBareCounts[sid] = (stopBareCounts[sid] || 0) + 1;
              stopBareTarget[sid] = sk;
            }
          });
          const resolveStopKey = (k) => {
            if (knownStopsExact.has(k)) return knownStopsExact.get(k);
            return stopBareCounts[k] === 1 ? stopBareTarget[k] : null;
          };

          const knownMealsExact = new Map();
          const mealBareCounts = Object.create(null);
          const mealBareTarget = Object.create(null);
          document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => {
            const mk = c.dataset.mealKey;
            const mid = c.dataset.mealId;
            if (mk) knownMealsExact.set(mk, mk);
            if (mid) {
              mealBareCounts[mid] = (mealBareCounts[mid] || 0) + 1;
              mealBareTarget[mid] = mk;
            }
          });
          const resolveMealKey = (k) => {
            if (knownMealsExact.has(k)) return knownMealsExact.get(k);
            return mealBareCounts[k] === 1 ? mealBareTarget[k] : null;
          };

          const knownItems = new Set(shopBoxes.map((cb) => cb.dataset.shopChk).filter(Boolean));
          const resolveItemKey = knownItems.size ? (id) => (knownItems.has(id) ? id : null) : null;
          const knownFlights = new Set(
            [...document.querySelectorAll('input[data-flown-flight]')].map((cb) => cb.dataset.flownFlight).filter(Boolean)
          );
          const resolveFlightKey = knownFlights.size ? (id) => (knownFlights.has(id) ? id : null) : null;

          const runRestore = () =>
            tripPackMod.commitProgressRestoreLocked(
              localStorage,
              {
                doneKey,
                mealChoiceKey,
                shopKey,
                flownKey,
                lockName: progressLockName,
              },
              parsed,
              {
                resolveStopKey,
                resolveMealKey,
                resolveItemKey,
                resolveFlightKey,
                pendingDeltas: pendingProgressDeltas,
                currentMaps: { doneStops, mealChoices, shopSaved, flownSaved },
              }
            );
          const restorePromise = progressCommitChain.then(runRestore, runRestore);
          progressCommitChain = restorePromise.catch(() => {});
          const progRes = await restorePromise;

          doneStops = progRes.doneMap;
          document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
            syncStopCardVisual(c, checkinMod.getStopState(doneStops, c.dataset.stopKey));
          });

          mealChoices = progRes.mealChoices;
          document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => applyMealState(c.dataset.mealKey));

          shopSaved = progRes.shopBought;
          syncShopUI();

          flownSaved = progRes.flownSaved;
          document.querySelectorAll('input[data-flown-flight]').forEach((cb) => {
            cb.checked = Boolean(flownSaved[cb.dataset.flownFlight]);
          });

          updateDayProgress();
          renderStorageBanner();

          const progInvTotal = (progRes.invalid && progRes.invalid.total) || 0;
          const progUnresTotal = (progRes.unresolved && progRes.unresolved.total) || 0;
          const totalInvalid = (st.invalid || 0) + progInvTotal;
          const totalConflicts = st.conflicts || 0;
          const totalDuplicates = st.skipped || 0;
          const partial = Boolean(totalConflicts > 0 || totalInvalid > 0 || progUnresTotal > 0);
          const summaryStats = {
            added: st.added || 0,
            duplicates: totalDuplicates,
            skipped: totalDuplicates,
            conflicts: totalConflicts,
            invalid: totalInvalid,
            ledgerInvalid: st.invalid || 0,
            progressInvalid: progInvTotal,
            unresolved: progUnresTotal,
            unresolvedDetails: progRes.unresolved || { checkins: [], meals: [], purchases: [], flown: [], total: 0 },
            checkins: progRes.applied.checkins,
            meals: progRes.applied.meals,
            purchases: progRes.applied.purchases,
            flown: progRes.applied.flown,
          };

          if (!progRes.persisted) {
            const warnMsg = t("import_persist_warn");
            showStorageWarn(warnMsg);
            setErr(warnMsg);
            showToast(warnMsg);
            return {
              ok: false,
              storageError: true,
              partial: true,
              kind: "trip-pack",
              ledgerOmitted: skipLedgerCommit,
              error: warnMsg,
              persistErrors: progRes.persistErrors,
              added: summaryStats.added,
              duplicates: summaryStats.duplicates,
              conflicts: summaryStats.conflicts,
              invalid: summaryStats.invalid,
              unresolved: summaryStats.unresolved,
              checkins: summaryStats.checkins,
              meals: summaryStats.meals,
              purchases: summaryStats.purchases,
              flown: summaryStats.flown,
              stats: summaryStats,
            };
          }

          let toastMsg;
          if (skipLedgerCommit) {
            toastMsg = partial
              ? t("import_partial_pack_progress_only", summaryStats)
              : t("import_done_pack_progress_only", summaryStats);
          } else if (partial) {
            toastMsg = t("import_partial_pack", summaryStats);
          } else {
            toastMsg = t("import_done_pack", summaryStats);
          }
          if (partial) {
            setErr(toastMsg);
          } else {
            setErr("");
          }
          showToast(toastMsg);
          return {
            ok: true,
            partial,
            kind: "trip-pack",
            ledgerOmitted: skipLedgerCommit,
            added: summaryStats.added,
            duplicates: summaryStats.duplicates,
            conflicts: summaryStats.conflicts,
            invalid: summaryStats.invalid,
            unresolved: summaryStats.unresolved,
            checkins: summaryStats.checkins,
            meals: summaryStats.meals,
            purchases: summaryStats.purchases,
            flown: summaryStats.flown,
            stats: summaryStats,
          };
        }
        const draftPartial = Boolean((st.conflicts || 0) > 0 || (st.invalid || 0) > 0);
        const draftStats = {
          added: st.added || 0,
          duplicates: st.skipped || 0,
          skipped: st.skipped || 0,
          conflicts: st.conflicts || 0,
          invalid: st.invalid || 0,
          unresolved: 0,
        };
        const draftMsg = draftPartial ? t("import_partial_draft", draftStats) : t("import_done_draft", draftStats);
        if (draftPartial) setErr(draftMsg);
        showToast(draftMsg);
        return {
          ok: true,
          partial: draftPartial,
          kind: "ledger-draft",
          added: draftStats.added,
          duplicates: draftStats.duplicates,
          conflicts: draftStats.conflicts,
          invalid: draftStats.invalid,
          unresolved: 0,
          stats: draftStats,
        };
      }
      window.__travelImportPayload = importDraft;

      // FX / tax-free / tip
      function renderFxMeta() {
        const rateEl = $("fx-rate");
        if (rateEl && document.activeElement !== rateEl) rateEl.value = fxRate();
        const m = $("fx-asof");
        if (m) {
          if (fxOverride) {
            m.textContent = fxDefault
              ? t("fx_override_with_def", { date: fxOverride.as_of || "", local: LOCAL, rate: fxDefault, base: BASE })
              : t("fx_override_only", { date: fxOverride.as_of || "" });
          } else if (!fxDefault && LOCAL !== BASE) {
            m.textContent = t("fx_missing", { local: LOCAL, base: BASE });
          } else {
            m.textContent = tf.fx_as_of
              ? (tf.inferred ? t("fx_asof_inferred", { date: tf.fx_as_of }) : t("fx_asof", { date: tf.fx_as_of }))
              : t("fx_inferred_default");
          }
        }
        const reset = $("fx-reset");
        if (reset) reset.disabled = !fxOverride;
      }
      function convLocalToBase() {
        const m = toMinor($("fx-local").value, LOCAL);
        $("fx-base").value = m == null || !hasFx() ? "" : plainMajor(convMinor(m, LOCAL, fxRate(), BASE), BASE);
      }
      function convBaseToLocal() {
        const m = toMinor($("fx-base").value, BASE);
        const fx = parseDec(fxRate());
        if (m == null || !fx || fx.n === 0n) { $("fx-local").value = ""; return; }
        const lm = Number(
          ledgerMod.divRound(
            BigInt(m) * ledgerMod.pow10(fx.s + digits(LOCAL)),
            fx.n * ledgerMod.pow10(digits(BASE))
          )
        );
        $("fx-local").value = plainMajor(lm, LOCAL);
      }
      let tfMode = "incl";
      const withBase = (m) => (LOCAL === BASE || !hasFx() ? fmt(m, LOCAL) : `${fmt(m, LOCAL)} ≈ ${fmt(convMinor(m, LOCAL, fxRate(), BASE), BASE)}`);
      function renderTaxFree() {
        const thr = Number(tf.tax_free_threshold_minor || 0);
        const rate = parseDec(tf.tax_rate_pct) || { n: 0n, s: 0 };
        const feePct = String(tf.handling_fee_pct || "0");
        const basisIncl = String(tf.threshold_basis || "tax_inclusive") !== "tax_exclusive";
        const thrTxt = thr
          ? t("tf_thr_min", { amt: fmt(thr, LOCAL), basis: basisIncl ? t("tf_basis_incl") : t("tf_basis_excl") })
          : t("tf_thr_none");
        $("tf-rule").textContent = [
          rate.n > 0n ? t("tf_rule_fmt", { thr: thrTxt, rate: tf.tax_rate_pct, fee: feePct }) : t("tf_no_tax"),
          tf.inferred ? t("tf_inferred") : tf.verified_at ? t("tf_verified", { date: tf.verified_at }) : "",
          tf.note || "",
        ].filter(Boolean).join(" · ");
        const p = toMinor($("tf-price").value, LOCAL);
        const status = $("tf-status");
        const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
        if (!p) {
          status.className = "tf-status";
          status.textContent = t("tf_prompt");
          ["tf-incl", "tf-tax", "tf-fee", "tf-refund", "tf-net"].forEach((id) => set(id, "—"));
          return;
        }
        const D = 100n * ledgerMod.pow10(rate.s);
        let incl, excl;
        if (tfMode === "incl") { incl = p; excl = Number(ledgerMod.divRound(BigInt(p) * D, D + rate.n)); }
        else { excl = p; incl = p + Number(ledgerMod.divRound(BigInt(p) * rate.n, D)); }
        const tax = incl - excl;
        const cmp = basisIncl ? incl : excl;
        const met = rate.n > 0n && cmp >= thr;
        const fee = met ? pctOf(incl, feePct) : 0;
        const refund = met ? Math.max(0, tax - fee) : 0;
        if (rate.n === 0n) { status.className = "tf-status short"; status.textContent = t("tf_no_tax_status"); }
        else if (met) { status.className = "tf-status met"; status.textContent = t("tf_met"); }
        else { status.className = "tf-status short"; status.textContent = t("tf_short", { diff: fmt(thr - cmp, LOCAL) }); }
        set("tf-incl", withBase(incl));
        set("tf-tax", fmt(tax, LOCAL));
        set("tf-fee", met ? "−" + fmt(fee, LOCAL) : "—");
        set("tf-refund", withBase(refund));
        set("tf-net", withBase(incl - refund));
      }
      let tipPct = "0";
      function renderTip() {
        $("tip-rule").textContent = tf.tipping_rule || "";
        const bill = toMinor($("tip-bill").value, LOCAL);
        if (!bill) { $("tip-out").textContent = "—"; return; }
        const tip = pctOf(bill, tipPct);
        $("tip-out").textContent = t("tip_out", { tip: fmt(tip, LOCAL), total: withBase(bill + tip) });
      }
      function renderFx() { renderFxMeta(); renderTaxFree(); renderTip(); }

      const tabs = [$("solo-tab-ledger"), $("solo-tab-fx")].filter(Boolean);
      function selectTab(tab, focus) {
        tabs.forEach((t) => {
          const on = t === tab;
          t.setAttribute("aria-selected", String(on));
          t.tabIndex = on ? 0 : -1;
          const panel = $(t.getAttribute("aria-controls"));
          if (panel) panel.hidden = !on;
        });
        if (focus) tab.focus();
        if (tab.id === "solo-tab-fx") renderFx(); else renderLedger();
      }
      tabs.forEach((t, i) => {
        t.addEventListener("click", () => selectTab(t, false));
        t.addEventListener("keydown", (e) => {
          if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
            e.preventDefault();
            selectTab(tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length], true);
          } else if (e.key === "Home") { e.preventDefault(); selectTab(tabs[0], true); }
          else if (e.key === "End") { e.preventDefault(); selectTab(tabs[tabs.length - 1], true); }
        });
      });

      let opener = null;
      function openTools(trigger) {
        opener = trigger || document.activeElement;
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        renderLedger();
        renderFx();
        if (typeof dlg.showModal === "function") { if (!dlg.open) dlg.showModal(); } else dlg.setAttribute("open", "");
        const active = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
        setTimeout(() => active && active.focus(), 30);
      }
      function closeTools() {
        if (typeof dlg.close === "function") { if (dlg.open) dlg.close(); } else { dlg.removeAttribute("open"); restoreFocus(); }
      }
      function restoreFocus() { if (opener && typeof opener.focus === "function" && document.contains(opener)) opener.focus(); opener = null; }
      dlg.addEventListener("close", restoreFocus);
      dlg.addEventListener("click", (e) => { if (e.target === dlg) closeTools(); });
      dlg.addEventListener("keydown", (e) => { if (e.key === "Escape" && !dlg.open) closeTools(); });
      $("solo-tools-close")?.addEventListener("click", closeTools);
      document.getElementById("btn-open-solo-tools")?.addEventListener("click", (e) => openTools(e.currentTarget));
      document.querySelectorAll("[data-open-solo-tools]").forEach((b) => b.addEventListener("click", (e) => openTools(e.currentTarget)));

      window.addEventListener("storage", (e) => {
        if (e.key === KEY) {
          state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
          syncCorruptBanner();
          renderLedger();
        }
      });

      $("sl-form")?.addEventListener("submit", (e) => { e.preventDefault(); addEvent(); });
      dlg.querySelectorAll("[data-cur]").forEach((b) => b.addEventListener("click", () => { formCur = b.dataset.cur; setPressed("[data-cur]", "cur", formCur); }));
      dlg.querySelectorAll("[data-kind]").forEach((b) => b.addEventListener("click", () => setKind(b.dataset.kind)));
      $("sl-refund-target")?.addEventListener("change", syncRefundCurrency);
      const catBtns = [...dlg.querySelectorAll("#sl-cats-pick .sl-cat")];
      catBtns.forEach((b) => {
        if (b.dataset.cat) b.textContent = catLabel(b.dataset.cat);
      });
      function pickCat(btn, focus) {
        formCat = btn.dataset.cat;
        catBtns.forEach((c) => { const on = c === btn; c.setAttribute("aria-checked", String(on)); c.tabIndex = on ? 0 : -1; });
        if (focus) btn.focus();
      }
      catBtns.forEach((b, i) => {
        b.addEventListener("click", () => pickCat(b, false));
        b.addEventListener("keydown", (e) => {
          if (["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(e.key)) {
            e.preventDefault();
            const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : catBtns.length - 1;
            pickCat(catBtns[(i + step) % catBtns.length], true);
          }
        });
      });
      $("sl-list")?.addEventListener("click", async (e) => {
        const rb = e.target.closest("[data-sl-refund]");
        if (rb) {
          const target = byId()[rb.dataset.slRefund];
          if (!target) return;
          setKind("refund", target.event_id);
          $("sl-amount").value = plainMajor(target.amount_minor - refundedOf(target.event_id), target.currency);
          $("sl-amount").focus();
          return;
        }
        const ub = e.target.closest("[data-sl-undo]");
        if (ub) {
          const id = ub.dataset.slUndo;
          const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, { type: "undo", eventId: id });
          state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
          if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
          syncCorruptBanner();
          if (res.blocked || res.storageError) { showStorageWarn(res.error); setErr(res.error || t("ledger_err_undo_blocked")); renderLedger(); return; }
          showStorageWarn("");
          if (!res.ok) { setErr(res.error || t("ledger_err_undo_fail")); renderLedger(); return; }
          setErr("");
          renderLedger();
          showToast(t("ledger_undo_ok"));
        }
      });
      $("sl-export")?.addEventListener("click", exportDraft);
      $("sl-export-pack")?.addEventListener("click", exportTripPack);
      $("sl-export-raw")?.addEventListener("click", exportRawBackup);
      $("sl-import")?.addEventListener("click", () => $("sl-import-file")?.click());
      $("sl-import-file")?.addEventListener("change", (e) => {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = () => { importDraft(String(r.result || "")); e.target.value = ""; };
        r.readAsText(f);
      });

      $("fx-rate")?.addEventListener("input", (e) => {
        const v = String(e.target.value || "").trim();
        const d = parseDec(v);
        if (!d || d.n === 0n) return;
        const now = new Date();
        fxOverride = {
          rate: v.replace(/[,\s\uFF0C]/g, ""),
          as_of: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
        };
        try { localStorage.setItem(FX_KEY, JSON.stringify(fxOverride)); } catch (_) {}
        renderFxMeta(); convLocalToBase(); renderTaxFree(); renderTip();
      });
      $("fx-reset")?.addEventListener("click", () => {
        fxOverride = null;
        try { localStorage.removeItem(FX_KEY); } catch (_) {}
        const rateEl = $("fx-rate");
        if (rateEl) rateEl.value = fxDefault;
        renderFx(); convLocalToBase();
        showToast(fxDefault ? t("fx_reset_default", { local: LOCAL, rate: fxDefault, base: BASE }) : t("fx_cleared"));
      });
      $("fx-local")?.addEventListener("input", convLocalToBase);
      $("fx-base")?.addEventListener("input", convBaseToLocal);
      $("tf-price")?.addEventListener("input", renderTaxFree);
      dlg.querySelectorAll("[data-tfmode]").forEach((b) =>
        b.addEventListener("click", () => { tfMode = b.dataset.tfmode; setPressed("[data-tfmode]", "tfmode", tfMode); renderTaxFree(); })
      );
      $("tip-bill")?.addEventListener("input", renderTip);
      dlg.querySelectorAll("[data-tip]").forEach((b) =>
        b.addEventListener("click", () => { tipPct = b.dataset.tip; setPressed("[data-tip]", "tip", tipPct); renderTip(); })
      );
    })();

    // Cross-tab progress synchronization via storage events (preserving any unpersisted local entry deltas)
    window.addEventListener("storage", (e) => {
      const k = e ? e.key : null;
      if (k === null || k === doneKey) {
        doneStops = readEffectiveMap(doneKey, doneStops);
        document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
          syncStopCardVisual(c, checkinMod.getStopState(doneStops, c.dataset.stopKey));
        });
        updateDayProgress();
      }
      if (k === null || k === mealChoiceKey) {
        mealChoices = readEffectiveMap(mealChoiceKey, mealChoices);
        document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => applyMealState(c.dataset.mealKey));
        updateDayProgress();
      }
      if (k === null || k === shopKey) {
        shopSaved = readEffectiveMap(shopKey, shopSaved);
        syncShopUI();
      }
      if (k === null || k === flownKey) {
        flownSaved = readEffectiveMap(flownKey, flownSaved);
        document.querySelectorAll('input[data-flown-flight]').forEach((cb) => {
          cb.checked = Boolean(flownSaved[cb.dataset.flownFlight]);
        });
      }
    });

    // Deep-link hash navigation + Back/Forward (router.js guarantees #day-1/#main-content never blank the page)
    const pageIds = pages.map((p) => p.id);
    function syncFromHash() {
      const resolved = routerMod
        ? routerMod.resolveHashTarget(location.hash, pageIds, (eid) => {
            const el = document.getElementById(eid);
            const pg = el ? el.closest(".page") : null;
            return pg ? pg.id : null;
          })
        : { pageId: pageIds[0] || "overview", scrollTargetId: null, isSkipLink: false };
      if (resolved.isSkipLink) {
        const main = document.getElementById("main-content");
        if (main) {
          if (!main.hasAttribute("tabindex")) main.setAttribute("tabindex", "-1");
          main.focus({ preventScroll: false });
          main.scrollIntoView({ behavior: smoothScrollMode(), block: "start" });
        }
        return;
      }
      if (resolved.pageId) showPage(resolved.pageId);
      if (resolved.scrollTargetId) {
        const sid = resolved.scrollTargetId;
        setTimeout(() => document.getElementById(sid)?.scrollIntoView({ behavior: smoothScrollMode(), block: "start" }), 60);
      }
    }
    window.addEventListener("hashchange", syncFromHash);
    if (location.hash) syncFromHash();
  }

  return { initHandbook };
});
