/* Main offline handbook controller — consumes __HB.{media,clock,checkin,meal,luggage,ledger}. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.app = factory();
})(function () {
  function initHandbook(HB) {
    const mediaMod = HB.media;
    const clockMod = HB.clock;
    const checkinMod = HB.checkin;
    const mealMod = HB.meal;
    const luggageMod = HB.luggage;
    const ledgerMod = HB.ledger;

    // Parse #app-data ONCE for the entire app (media, posters, imap, products, solo ledger, config)
    let appData = {};
    try {
      appData = JSON.parse(document.getElementById("app-data")?.textContent || "{}");
    } catch (_) {
      appData = {};
    }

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
        const migPromise = ledgerMod.migrateLedgerKeysLocked(localStorage, {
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
          `<span>信息已过有效期（至 ${esc(validUntil)}）· 出行前请复核</span>`;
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
      const ok = () => showToast("已复制：" + txt);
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
      try { document.execCommand("copy"); cb(); } catch (_) { showToast("请长按手动复制：" + txt); }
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
        if (hb) hb.textContent = asset.ver === "map" ? "切换完整长图版" : "切回纯地图版";
        if (sp) {
          sp.textContent =
            asset.ver === "map"
              ? "当前为「纯地图版」· 点图上圆点或路段可查离线换乘与最晚离开"
              : "当前为「完整长图版」· 含巴黎画册风三栏速览步骤与注意事项";
        }
      }
      if (svgEl) {
        svgEl.setAttribute("viewBox", `0 0 ${asset.width} ${asset.height}`);
        const shapes = [];
        (sh.legs || []).forEach((leg, lIdx) => {
          const fromNo = leg.from_day_index || leg.from;
          const toNo = leg.to_day_index || leg.to;
          const lbl = esc(`第 ${fromNo} 站到第 ${toNo} 站：${leg.destination}`);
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
        `${leg.mode}${leg.line ? " · " + leg.line : ""}${leg.optional ? " · 可选支线" : ""}`;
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
                  `<div class="step-card"><strong>步骤 ${i + 1}</strong>：${esc(st.text)}${
                    multi && st.url
                      ? `<br><a class="step-nav" href="${esc(st.url)}" target="_blank" rel="noopener">${esc(st.nav_label || "打开此步导航")} ↗</a>`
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
          ec.landmark ? `<div class="exit-kv"><strong>地面第一地标：</strong>${esc(ec.landmark)}</div>` : "",
          ec.rejoin ? `<div class="exit-kv"><strong>走错回接点：</strong>${esc(ec.rejoin)}</div>` : "",
          ecImgSrc ? `<img class="exit-img" src="${esc(ecImgSrc)}" alt="出口实景参考">` : "",
        ].join("");
        parts.push(
          `<details class="exit-card-fold" id="leg-exit-card">` +
            `<summary><span>最后 300 米出口卡${ec.exit_local ? " · " + esc(ec.exit_local) : ""}</span>` +
            `<svg class="ic fold-chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg></summary>` +
            `<div class="exit-card-body">${ecBody}</div></details>`
        );
      }

      const actBtns = [];
      const destNavUrl = leg.to_from_me_url || leg.url;
      if (destNavUrl) {
        actBtns.push(
          `<a class="primary-nav-btn" data-to-stop-id="${esc(leg.to_stop_id || "")}" href="${esc(destNavUrl)}" target="_blank" rel="noopener">导航到 #${toNo} ${esc(leg.destination)} ↗</a>`
        );
      }
      const dayNum = dayKey.replace(/^day-/, "");
      const targetCard =
        (leg.to_stop_id && document.querySelector(`.tl-item[data-day-key="${dayKey}"][data-stop-id="${CSS.escape(leg.to_stop_id)}"]`)) ||
        document.getElementById(`stop-d${dayNum}-${toNo}`);
      const targetCardId = targetCard ? targetCard.id : `stop-d${dayNum}-${toNo}`;
      actBtns.push(
        `<button type="button" class="sec-jump-btn" data-jump-card="${esc(targetCardId)}" data-jump-page="${esc(dayKey)}">定位到下方 #${toNo} 卡片</button>`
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
      document.getElementById("lb-title").textContent = `${sh.label} · ${asset.ver === "map" ? "纯地图版" : "完整长图版"}`;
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
        lbSave.textContent = asset.ver === "map" ? "保存纯地图" : "保存完整长图";
      }
      const lbVerBtn = document.getElementById("lb-ver-toggle");
      if (lbVerBtn) lbVerBtn.textContent = asset.ver === "map" ? "切换完整长图" : "切回纯地图";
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
      const res = clockMod.computeQueueMargin(cutoff, Date.now());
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
            nuStatus.textContent = "自由安排";
            nuTitle.textContent = "本日暂无固定站点";
            if (nuNav) nuNav.style.display = "none";
          } else if (!nextItem) {
            bar.classList.add("all-done");
            nuStatus.textContent = `本日 ${total} / ${total} 项已全部完成`;
            nuTitle.textContent = "今日行程圆满收官";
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
        if (sp) sp.textContent = isSkipped ? "已跳过" : "跳过";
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
        let activeBase = esriGroup, errs = 0, sErrs = 0;
        const switchToOfflineBase = () => {
          [esriGroup, streetLayer].forEach((l) => { if (imap.hasLayer(l)) imap.removeLayer(l); });
          if (offlineLayer) {
            activeBase = offlineLayer;
            offlineBanner.style.display = "block";
            document.querySelectorAll("#imap-tile-switch .it-btn").forEach((b) =>
              b.classList.toggle("active", b.dataset.layer === "offline")
            );
          }
        };
        esriBase.on("tileerror", () => {
          errs++;
          if (errs >= 3 && activeBase === esriGroup) {
            if (offlineLayer) switchToOfflineBase();
            else { imap.removeLayer(esriGroup); streetLayer.addTo(imap); activeBase = streetLayer; }
          }
        });
        streetLayer.on("tileerror", () => {
          sErrs++;
          if (sErrs >= 3 && activeBase === streetLayer && offlineLayer) switchToOfflineBase();
        });
        if (navigator.onLine === false && offlineLayer) switchToOfflineBase();
        else esriGroup.addTo(imap);

        document.getElementById("imap-tile-switch")?.addEventListener("click", (e) => {
          const btn = e.target.closest(".it-btn");
          if (!btn) return;
          const mode = btn.dataset.layer;
          document.querySelectorAll(".it-btn").forEach((b) => b.classList.toggle("active", b === btn));
          [esriGroup, streetLayer].forEach((l) => { if (imap.hasLayer(l)) imap.removeLayer(l); });
          offlineBanner.style.display = "none";
          if (mode === "esri") { esriGroup.addTo(imap); activeBase = esriGroup; }
          else if (mode === "osm") { streetLayer.addTo(imap); activeBase = streetLayer; }
          else if (mode === "offline") { activeBase = offlineLayer; if (!offlineLayer) offlineBanner.style.display = "block"; }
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
        `<button type="button" class="imap-pill ${imapActiveDay === "all" ? "active" : ""}" data-imday="all">全程 (${imapData.days.length}天)</button>`,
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
          cards.push(`
            <article class="im-card ${s.optional ? "optional" : ""} ${imapSelectedId === s.stop_id ? "selected" : ""}" data-imstop="${esc(s.stop_id)}">
              <button type="button" class="im-top-btn" data-select-imstop="${esc(s.stop_id)}">
                <span class="im-num" style="background:${day.color}">${s.index}</span>
                <span class="im-title">${s.optional ? "[备选] " : ""}${esc(s.name)}</span>
                <span class="im-time">${esc(s.time)}</span>
              </button>
              <div class="im-nav">
                <a class="im-go" href="${esc(s.nav.from_me_url)}" target="_blank" rel="noopener">导航到此站</a>
                <a href="${esc(s.nav.primary_url)}" target="_blank" rel="noopener">${esc(s.nav.primary_label)}定位</a>
                <a href="${esc(s.nav.secondary_url)}" target="_blank" rel="noopener">${esc(s.nav.secondary_label)}</a>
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
            const popupHtml = `<div style="min-width:200px"><div style="font-size:11px;color:#767A82;font-weight:700">DAY ${day.day_index} · #${s.index} ${esc(s.time)}</div><div style="font-size:14px;font-weight:700;margin:3px 0 6px">${esc(s.name)}</div><div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center"><a href="${esc(mapLinkHref(s.nav.from_me_url))}"${_mapLinkTarget} style="font-size:12px;font-weight:700;color:#fff;background:${day.color};padding:4px 10px;border-radius:7px;text-decoration:none">导航到此站 ↗</a><a href="${esc(mapLinkHref(s.nav.primary_url))}"${_mapLinkTarget} style="font-size:12px;font-weight:700;color:${day.color};text-decoration:none">${esc(s.nav.primary_label)}定位 ↗</a></div></div>`;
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
      listEl.innerHTML = cards.length ? cards.join("") : '<div class="empty-state">当前筛选条件下暂无地图站点。</div>';
      adaptMobileMapLinks(listEl);
      sumEl.textContent = `当前显示 ${visible.length} 天 · ${count} 站`;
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
    function showPage(id, opts = {}) {
      const target = document.getElementById(id) || pages[0];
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
        clueEl.textContent = p.clerk_note ? `包装辨识：${p.clerk_note}` : (p.note || "");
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
      if (sp) sp.textContent = bought ? "已买（点击取消）" : "记为已买";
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
        showToast(cb.checked ? "已标记为已买" : "已取消已买标记");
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
            if (sp) sp.textContent = collapsed ? "展开地图" : "收起地图";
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
        expAllDone.textContent = anyClosed ? "收起已打卡" : "展开已打卡";
        syncDoneGroups(dk);
        return;
      }

      const peekBtn = e.target.closest("[data-peek-stop]");
      if (peekBtn) {
        e.stopPropagation();
        const card = peekBtn.closest(".tl-item");
        if (card) {
          const open = card.classList.toggle("peek-open");
          peekBtn.textContent = open ? "收起" : "展开";
        }
        return;
      }

      const compactBar = e.target.closest(".done-compact-bar");
      if (compactBar && !e.target.closest("button")) {
        const card = compactBar.closest(".tl-item");
        const pk = compactBar.querySelector("[data-peek-stop]");
        if (card) {
          const open = card.classList.toggle("peek-open");
          if (pk) pk.textContent = open ? "收起" : "展开";
        }
        return;
      }

      const clrBtn = e.target.closest("[data-clear-stop]");
      if (clrBtn) {
        e.stopPropagation();
        const sk = clrBtn.dataset.clearStop;
        const card = clrBtn.closest(".tl-item");
        try {
          const freshDone = JSON.parse(localStorage.getItem(doneKey) || "{}");
          if (freshDone && typeof freshDone === "object") doneStops = freshDone;
        } catch (_) {}
        const cleared = checkinMod.clearStopState(doneStops, sk);
        doneStops = cleared.doneMap;
        try { localStorage.setItem(doneKey, JSON.stringify(doneStops)); } catch (_) {}
        if (card) {
          syncStopCardVisual(card, null);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = "展开";
        }
        updateDayProgress();
        showToast("已恢复到待执行行程");
        return;
      }

      const skipBtn = e.target.closest("[data-skip-stop]");
      if (skipBtn) {
        e.stopPropagation();
        const sk = skipBtn.dataset.skipStop;
        const card = skipBtn.closest(".tl-item");
        try {
          const freshDone = JSON.parse(localStorage.getItem(doneKey) || "{}");
          if (freshDone && typeof freshDone === "object") doneStops = freshDone;
        } catch (_) {}
        const toggled = checkinMod.toggleStopSkipped(doneStops, sk);
        doneStops = toggled.doneMap;
        try { localStorage.setItem(doneKey, JSON.stringify(doneStops)); } catch (_) {}
        if (card) {
          syncStopCardVisual(card, toggled.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = "展开";
        }
        updateDayProgress();
        if (toggled.nowSkipped) {
          const bp = (appData.bypass && appData.bypass[sk]) || null;
          if (bp && bp.has_bridge) {
            showToast(`已跳过 · ${bp.route_text}（${bp.saved_text}）`);
          } else {
            showToast("已跳过此非必去站 · 桥接省时：未知");
          }
        } else {
          showToast("已恢复到待执行行程");
        }
        return;
      }

      const dn = e.target.closest("[data-done-stop]");
      if (dn) {
        e.stopPropagation();
        const sk = dn.dataset.doneStop;
        const card = dn.closest(".tl-item");
        const tz = (card && card.dataset.stopZone) || card?.closest(".page")?.dataset.zone || "";
        const localIso = clockMod.formatLocalIso(tz, new Date());
        // Re-read latest check-ins before toggling so concurrent tabs don't clobber unrelated days
        try {
          const freshDone = JSON.parse(localStorage.getItem(doneKey) || "{}");
          if (freshDone && typeof freshDone === "object") doneStops = freshDone;
        } catch (_) {}
        const toggled = checkinMod.toggleStopDone(doneStops, sk, localIso);
        doneStops = toggled.doneMap;
        const nowDone = toggled.nowDone;
        try { localStorage.setItem(doneKey, JSON.stringify(doneStops)); } catch (_) {}
        if (card) {
          syncStopCardVisual(card, toggled.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = "展开";
        }
        updateDayProgress();
        showToast(nowDone ? "已完成并自动收缩" : "已恢复到待执行行程");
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
        if (card) card.classList.remove("showing-alts");
        if (res.selected) {
          const shortPick = (chosenRow?.dataset.pickName || "餐厅").split("（")[0].trim();
          showToast(`已选定：${shortPick}`);
        } else {
          showToast("已取消选定，展开全部餐厅备选");
        }
        try { localStorage.setItem(mealChoiceKey, JSON.stringify(mealChoices)); } catch (_) {}
        applyMealState(mk);
        updateDayProgress();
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
          if (res.switchedDayNo) showToast(`当地 ${res.clk.md} ${res.clk.label} · 已切至 D${res.switchedDayNo}：${title}`);
          else if (res.notTripDay) showToast(`今日非行程日 · 按 ${res.clk.label} 定位到 ${title}`);
          else showToast(`当地 ${res.clk.md} ${res.clk.label} · 定位到 ${title}`);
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
          if (mt) mt.textContent = "路线总览图放大";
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
        let badgeTxt = "今晚住宿 · 回酒店";
        if (!chosen || chosen.is_departure_only) {
          chosen = (defaultStayId && staysById[defaultStayId]) || chosen;
          badgeTxt = mappedStay && mappedStay.is_departure_only ? "本次住宿 · 今晚直赴机场" : "今晚住宿 · 回酒店";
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
        searchRes.innerHTML = '<div style="padding:18px;text-align:center;color:var(--muted);font-size:13px">未找到匹配项，试试搜：景点、餐厅、伴手礼、药妆、免税或酒店…</div>';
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
      if (txtEl) txtEl.textContent = `行前与携带进度：${done} / ${total}（${pct}%）`;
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
      if (!confirm("确定清空所有已勾选的行前与行李项目吗？")) return;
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
        if (cb.checked) flownSaved[fid] = flightSnapshotFromEl(cb);
        else delete flownSaved[fid];
        try { localStorage.setItem(flownKey, JSON.stringify(flownSaved)); } catch (_) {}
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
          statEl.textContent = `已知 ${luggageMod.formatGrams(st.totalKnownG)} + ${st.unknownCount} 件未称 / 限 ${st.limitKg} kg`;
        } else if (st.isOverweight) {
          statEl.textContent = `${luggageMod.formatGrams(st.totalKnownG)} / ${st.limitKg} kg · 超重 ${luggageMod.formatGrams(st.overweightG)}`;
        } else if (st.remainingG !== null) {
          statEl.textContent = `${luggageMod.formatGrams(st.totalKnownG)} / ${st.limitKg} kg · 余 ${luggageMod.formatGrams(st.remainingG)}`;
        } else {
          statEl.textContent = `已称 ${luggageMod.formatGrams(st.totalKnownG)}`;
        }
      }
      if (hintEl) {
        hintEl.classList.toggle("is-over", st.isOverweight);
        const notes = [];
        if (st.isOverweight) {
          notes.push(`已超随身限重 ${luggageMod.formatGrams(st.overweightG)}`);
          if (st.heaviest) {
            notes.push(`最重已买单品：${st.heaviest.name}（${luggageMod.formatGrams(st.heaviest.total_g)}）`);
          }
        }
        if (st.unknownCount > 0) {
          notes.push(`另有 ${st.unknownCount} 件已买商品无重量数据，暂无法确认安全余量`);
        } else if (!st.isOverweight) {
          notes.push(st.boughtUnits > 0 ? `含基础背包 ${luggageMod.formatGrams(st.baseBagG)} + 已买 ${st.boughtUnits} 件` : "勾选已买商品即可实时扣减随身行李余量");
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
      if (txtEl) txtEl.textContent = `购物进度：${done} / ${total} 件已买（${pct}%）`;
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

    shopBoxes.forEach((cb) => {
      const pid = cb.dataset.shopChk;
      const initQty = luggageMod.normalizeQty(shopSaved[pid]);
      if (initQty > 0) {
        cb.checked = true;
        cb.closest(".shop-row")?.classList.add("done");
      }
      const qtySpan = cb.closest(".shop-row")?.querySelector(`[data-qty-val="${pid}"]`);
      if (qtySpan) qtySpan.textContent = String(Math.max(1, initQty));
      cb.addEventListener("change", () => {
        if (cb.checked) {
          const curQ = luggageMod.normalizeQty(shopSaved[pid]);
          shopSaved[pid] = curQ > 0 ? curQ : 1;
        } else {
          delete shopSaved[pid];
        }
        cb.closest(".shop-row")?.classList.toggle("done", cb.checked);
        const qs = cb.closest(".shop-row")?.querySelector(`[data-qty-val="${pid}"]`);
        if (qs) qs.textContent = String(Math.max(1, luggageMod.normalizeQty(shopSaved[pid])));
        try { localStorage.setItem(shopKey, JSON.stringify(shopSaved)); } catch (_) {}
        updateShopStats();
      });
    });

    document.addEventListener("click", (e) => {
      const qBtn = e.target.closest("[data-qty-delta]");
      if (!qBtn) return;
      const pid = qBtn.dataset.qtyPid;
      const delta = Number(qBtn.dataset.qtyDelta);
      if (!pid || !delta) return;
      const cur = luggageMod.normalizeQty(shopSaved[pid]);
      const next = Math.max(0, cur + delta);
      const cb = document.querySelector(`input[data-shop-chk="${pid}"]`);
      if (next === 0) {
        delete shopSaved[pid];
        if (cb) { cb.checked = false; cb.closest(".shop-row")?.classList.remove("done"); }
      } else {
        shopSaved[pid] = next;
        if (cb) { cb.checked = true; cb.closest(".shop-row")?.classList.add("done"); }
      }
      const qs = document.querySelector(`[data-qty-val="${pid}"]`);
      if (qs) qs.textContent = String(Math.max(1, next));
      try { localStorage.setItem(shopKey, JSON.stringify(shopSaved)); } catch (_) {}
      updateShopStats();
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
      if (!confirm("确定清空所有已勾选的购物清单项目吗？")) return;
      shopSaved = {};
      shopBoxes.forEach((cb) => { cb.checked = false; cb.closest(".shop-row")?.classList.remove("done"); });
      try { localStorage.removeItem(shopKey); } catch (_) {}
      updateShopStats();
    });
    document.getElementById("btn-zoom-shop-poster")?.addEventListener("click", () => {
      const img = document.getElementById("shop-poster-img");
      if (!img) return;
      const mt = document.getElementById("map-modal-title");
      if (mt) mt.textContent = "值得购物清单 · 1280 高清长图";
      const wAttr = img.naturalWidth ? ` width="${img.naturalWidth}" height="${img.naturalHeight}"` : "";
      document.getElementById("map-modal-body").innerHTML =
        `<img src="${img.src}"${wAttr} style="width:100%;height:auto;border-radius:10px;display:block" alt="值得购物清单放大">`;
      openDialog("map-modal");
    });
    updateShopStats();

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

      let state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
      let degradedWarnText = "";
      function syncCorruptBanner() {
        const blocked = ledgerMod.isStateBlocked(state);
        const rawBtn = $("sl-export-raw");
        const expBtn = $("sl-export");
        const packBtn = $("sl-export-pack");
        const addBtn = $("sl-add");
        const impBtn = $("sl-import");
        if (blocked) {
          showStorageWarn(state._corruptError || "本机账本存储异常，已停止写入，请先导出原始备份。");
          if (rawBtn) rawBtn.hidden = false;
        } else {
          if (rawBtn) rawBtn.hidden = true;
        }
        [expBtn, packBtn, addBtn, impBtn].forEach((b) => {
          if (!b) return;
          b.disabled = blocked;
          b.setAttribute("aria-disabled", String(blocked));
        });
      }
      function showStorageWarn(msg) {
        const w = $("sl-storage-warn");
        if (!w) return;
        const txt = msg || (state && state._corrupt ? state._corruptError : "") || degradedWarnText || "";
        w.textContent = txt;
        w.hidden = !txt;
      }
      window.__travelRefreshLedgerUI = () => {
        state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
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
          ? opts.map((e) => `<option value="${esc(e.event_id)}">${esc(e.category)} · ${esc(fmt(e.amount_minor - refundedOf(e.event_id), e.currency))}${e.note ? " · " + esc(e.note) : ""}</option>`).join("")
          : '<option value="">暂无可退款的支出</option>';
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
          if (!target) { setErr("请选择要退款的原支出"); return; }
          cur = target.currency;
          reverses = target.event_id;
          category = target.category;
          const amtR = toMinor($("sl-amount").value, cur);
          const remain = target.amount_minor - refundedOf(target.event_id);
          if (!amtR || amtR <= 0) { setErr(`请输入正确退款金额（${cur} 最多 ${digits(cur)} 位小数）`); return; }
          if (amtR > remain) { setErr(`退款不能超过原支出剩余 ${fmt(remain, cur)}`); return; }
        }
        const amt = toMinor($("sl-amount").value, cur);
        if (!amt || amt <= 0) { setErr(`请输入正确金额（${cur} 最多 ${digits(cur)} 位小数）`); return; }
        const fx = cur === BASE ? "1" : fxRate();
        if (cur !== BASE && (!parseDec(fx) || parseDec(fx).n === 0n)) {
          setErr(`当前缺少 ${cur}→${BASE} 汇率，请先在「汇率退税」页填入汇率后再记外币，或改用 ${BASE} 记账`);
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
        const res = await ledgerMod.commitLedgerMutation(localStorage, KEY, ledgerCfg, { type: "add", event: ev });
        state = res.state || ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
        if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
        syncCorruptBanner();
        if (res.blocked || res.storageError) {
          showStorageWarn(res.error);
          setErr(res.error || "已停止写入以防覆盖旧账");
          renderLedger();
          return;
        }
        showStorageWarn("");
        if (!res.ok) {
          setErr(res.error || "保存失败");
          renderLedger();
          return;
        }
        $("sl-amount").value = "";
        $("sl-note").value = "";
        setErr("");
        if (formKind === "refund") setKind("expense");
        renderLedger();
        showToast(`已记${ev.kind === "refund" ? "退款" : "一笔"}：${fmt(amt, cur)}`);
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
        const unconvTxt = unconvCount ? ` · 另有 ${unconvCount} 笔缺汇率未折算` : "";
        $("sl-net-local").textContent =
          (LOCAL !== BASE
            ? `其中当地币净支出 ${fmt(localNet, LOCAL)} · 实付 ${fmt(spent, BASE)} · 退款 ${fmt(refunded, BASE)}`
            : `实付 ${fmt(spent, BASE)} · 退款 ${fmt(refunded, BASE)}`) + unconvTxt;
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
          $("sl-budget-txt").textContent = `预算 ${fmt(bMin || bMax, BASE)}${bMin && bMin !== bMax ? "–" + fmt(bMax, BASE).replace(BASE + " ", "") : ""} · 已用 ${pct}%${net > bMax ? " · 已超预算" : ""}`;
        } else {
          bar.hidden = true;
          $("sl-budget-txt").textContent = "未设置本币预算区间";
        }
        $("sl-cats").innerHTML = Object.entries(cats).filter(([, v]) => v !== 0).map(([c, v]) => `<span class="sl-chip">${esc(c)} ${esc(fmt(v, BASE))}</span>`).join("");
        $("sl-count").textContent = String(state.events.length);
        const list = $("sl-list");
        if (!state.events.length) {
          list.innerHTML = '<li class="sl-empty">还没有记录，先记一笔吧。</li>';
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
            const title = isR ? `退款 · ${(idx[ev.reverses_event_id] || {}).category || ev.category}` : ev.category;
            const sub = [when, ev.note].filter(Boolean).join(" · ");
            const bVal = baseOf(ev);
            const baseTxt = ev.currency !== BASE ? `<small>${bVal == null ? "缺汇率未折算" : "≈ " + esc(fmt(bVal, BASE))}</small>` : "";
            const acts = [
              !isR && remain > 0 ? `<button type="button" class="sl-mini" data-sl-refund="${esc(ev.event_id)}">退款</button>` : "",
              !referenced.has(ev.event_id) ? `<button type="button" class="sl-mini danger" data-sl-undo="${esc(ev.event_id)}">撤销</button>` : "",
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
        state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        if (ledgerMod.isStateBlocked(state)) {
          const msg = state._corruptError || "本机账本存储异常，已禁止导出常规草稿，请改用「导出原始备份」。";
          setErr(msg);
          showToast("账本异常，已禁止常规导出，请先导出原始备份");
          return;
        }
        const payload = ledgerMod.exportLedgerDraft(state, ledgerCfg);
        triggerDownloadJson(payload, "solo-ledger-draft.json");
        showToast(`已导出 ${state.events.length} 条记录`);
      }

      function exportRawBackup() {
        let raw = "";
        try { raw = localStorage.getItem(KEY) || ""; } catch (_) { raw = (state && state._corruptRaw) || ""; }
        const blob = new Blob([String(raw)], { type: "text/plain;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "solo-ledger-raw-backup.txt";
        document.body.appendChild(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
        showToast("已导出本机原始账本备份");
      }

      function collectCurrentTripPack() {
        // Re-read ALL latest localStorage slices so edits in other tabs are never missed
        state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
        let latestDone = doneStops;
        let latestMeals = mealChoices;
        let latestShop = shopSaved;
        let latestFlown = flownSaved;
        try { const d = JSON.parse(localStorage.getItem(doneKey) || "null"); if (d && typeof d === "object") latestDone = d; } catch (_) {}
        try { const m = JSON.parse(localStorage.getItem(mealChoiceKey) || "null"); if (m && typeof m === "object") latestMeals = m; } catch (_) {}
        try { const s = JSON.parse(localStorage.getItem(shopKey) || "null"); if (s && typeof s === "object") latestShop = s; } catch (_) {}
        try { const f = JSON.parse(localStorage.getItem(flownKey) || "null"); if (f && typeof f === "object") latestFlown = f; } catch (_) {}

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
          checkins,
          mealChoices: mealOut,
          purchases,
          flownFlightIds: flownIds,
          flownFlights,
        });
      }

      function exportTripPack() {
        state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        if (ledgerMod.isStateBlocked(state)) {
          const msg = state._corruptError || "本机账本存储异常，已禁止导出回家包，请改用「导出原始备份」。";
          setErr(msg);
          showToast("账本异常，已禁止导出回家包，请先导出原始备份");
          return;
        }
        const pack = collectCurrentTripPack();
        triggerDownloadJson(pack, "trip-pack.json");
        showToast(
          `已导出回家包：${pack.ledger.events.length} 笔账 · ${pack.checkins.length} 打卡 · ${pack.meal_choices.length} 选餐 · ${pack.purchases.length} 手信`
        );
      }

      // Expose test hook for Playwright / verify_handbook inspection without polluting UI
      window.__travelExportTripPack = collectCurrentTripPack;
      window.__travelLedgerCommit = (op, opts) =>
        ledgerMod.commitLedgerMutation(localStorage, KEY, ledgerCfg, op, opts);

      async function importDraft(text) {
        let data;
        try { data = JSON.parse(text); } catch (_) { setErr("导入失败：不是合法 JSON"); showToast("导入失败：不是合法 JSON"); return; }
        const incoming = Array.isArray(data) ? data : (data && Array.isArray(data.events) ? data.events : null);
        if (!incoming) { setErr("导入失败：缺少 events 数组"); showToast("导入失败：缺少 events 数组"); return; }
        const draftTid = data && !Array.isArray(data) && data.trip_id != null ? String(data.trip_id).trim() : "";
        if (!ledgerMod.isAllowedTripId(draftTid, ledgerCfg.tripId, legacyTripIds)) {
          const msg = `导入失败：草稿行程 ID（${draftTid}）与当前行程（${ledgerCfg.tripId}）不匹配`;
          setErr(msg);
          showToast(msg);
          return;
        }
        if (data && !Array.isArray(data) && data.base_currency && data.base_currency !== BASE) {
          const msg = `导入失败：草稿本币 ${data.base_currency} ≠ ${BASE}`;
          setErr(msg);
          showToast(msg);
          return;
        }
        const res = await ledgerMod.commitLedgerMutation(localStorage, KEY, ledgerCfg, {
          type: "import",
          events: incoming,
          allowRestoreDeleted: true,
        });
        state = res.state || ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
        if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
        syncCorruptBanner();
        if (res.blocked || res.storageError) { showStorageWarn(res.error); setErr(res.error || "导入被阻断"); renderLedger(); return; }
        showStorageWarn("");
        setErr("");
        renderLedger();
        const st = res.stats || { added: 0, skipped: 0, conflicts: 0, invalid: 0 };
        showToast(`导入 ${st.added} 条 · 跳过重复 ${st.skipped} · 冲突 ${st.conflicts} · 无效 ${st.invalid}`);
      }

      // FX / tax-free / tip
      function renderFxMeta() {
        const rateEl = $("fx-rate");
        if (rateEl && document.activeElement !== rateEl) rateEl.value = fxRate();
        const m = $("fx-asof");
        if (m) {
          if (fxOverride) m.textContent = fxDefault ? `已改用本机汇率（设于 ${fxOverride.as_of || ""}）· 默认 1 ${LOCAL} = ${fxDefault} ${BASE}` : `已改用本机汇率（设于 ${fxOverride.as_of || ""}）`;
          else if (!fxDefault && LOCAL !== BASE) m.textContent = `未配置 ${LOCAL}→${BASE} 汇率，请先手动输入 1 ${LOCAL} = ? ${BASE}（不会默认按 1:1 折算）`;
          else m.textContent = tf.fx_as_of ? `汇率日期 ${tf.fx_as_of}${tf.inferred ? " · 参考值，出行前复核" : ""}` : "参考汇率（推算值，出行前请复核；可直接改成当天汇率）";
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
        $("tf-rule").textContent = [
          rate.n > 0n ? `规则：${thr ? "满 " + fmt(thr, LOCAL) + (basisIncl ? "（含税）" : "（未税）") : "无金额门槛"} · 税率 ${tf.tax_rate_pct}% · 手续费 ${feePct}%（按含税价）` : "当地无消费税退税",
          tf.inferred ? "推算规则，以门店与官方现行规定为准" : tf.verified_at ? `核实于 ${tf.verified_at}` : "",
          tf.note || "",
        ].filter(Boolean).join(" · ");
        const p = toMinor($("tf-price").value, LOCAL);
        const status = $("tf-status");
        const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
        if (!p) {
          status.className = "tf-status";
          status.textContent = "输入货架价即可判断是否达免税门槛";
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
        if (rate.n === 0n) { status.className = "tf-status short"; status.textContent = "当地无消费税可退"; }
        else if (met) { status.className = "tf-status met"; status.textContent = "已达免税门槛 · 可申请退税"; }
        else { status.className = "tf-status short"; status.textContent = `还差 ${fmt(thr - cmp, LOCAL)} 达免税门槛`; }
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
        $("tip-out").textContent = `小费 ${fmt(tip, LOCAL)} · 合计 ${withBase(bill + tip)}`;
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
        state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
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
          state = ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
          syncCorruptBanner();
          renderLedger();
        }
      });

      $("sl-form")?.addEventListener("submit", (e) => { e.preventDefault(); addEvent(); });
      dlg.querySelectorAll("[data-cur]").forEach((b) => b.addEventListener("click", () => { formCur = b.dataset.cur; setPressed("[data-cur]", "cur", formCur); }));
      dlg.querySelectorAll("[data-kind]").forEach((b) => b.addEventListener("click", () => setKind(b.dataset.kind)));
      $("sl-refund-target")?.addEventListener("change", syncRefundCurrency);
      const catBtns = [...dlg.querySelectorAll("#sl-cats-pick .sl-cat")];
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
          const res = await ledgerMod.commitLedgerMutation(localStorage, KEY, ledgerCfg, { type: "undo", eventId: id });
          state = res.state || ledgerMod.loadStateFromStorage(localStorage, KEY, ledgerCfg);
          if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
          syncCorruptBanner();
          if (res.blocked || res.storageError) { showStorageWarn(res.error); setErr(res.error || "撤销被阻断"); renderLedger(); return; }
          showStorageWarn("");
          if (!res.ok) { setErr(res.error || "撤销失败"); renderLedger(); return; }
          setErr("");
          renderLedger();
          showToast("已撤销该条（仅本机草稿；已并入账本的请记退款冲正）");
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
        showToast(fxDefault ? `已恢复默认汇率 1 ${LOCAL} = ${fxDefault} ${BASE}` : "已清除自定义汇率");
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

    // Deep-link hash navigation + Back/Forward
    function syncFromHash() {
      const h = (location.hash || "").slice(1);
      if (!h) { showPage("overview"); return; }
      if (h.startsWith("prep-")) {
        showPage("prep");
        setTimeout(() => document.getElementById(h)?.scrollIntoView({ behavior: smoothScrollMode(), block: "start" }), 60);
      } else if (h.startsWith("shop-")) {
        showPage("shopping");
        setTimeout(() => document.getElementById(h)?.scrollIntoView({ behavior: smoothScrollMode(), block: "start" }), 60);
      } else if (h.startsWith("d") && h.includes("-")) {
        const m = h.match(/^d(\d+)-/);
        showPage(m ? `day-${m[1]}` : "overview");
        setTimeout(() => document.getElementById(h)?.scrollIntoView({ behavior: smoothScrollMode(), block: "start" }), 60);
      } else {
        showPage(h);
      }
    }
    window.addEventListener("hashchange", syncFromHash);
    if (location.hash) syncFromHash();
  }

  return { initHandbook };
});
