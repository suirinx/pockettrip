/* Thin offline handbook orchestrator — wires modular __HB controllers cleanly with zero bundler. */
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

    // Parse #app-data ONCE for the entire app
    let appData = {};
    try {
      appData = JSON.parse(document.getElementById("app-data")?.textContent || "{}");
    } catch (_) {
      appData = {};
    }

    const appLang = String(appData.lang || document.documentElement.lang || "zh").trim();
    const isEn = i18nMod.isEnLang(appLang);
    const t = i18nMod.createTranslator(appLang, appData.i18n);
    const catLabel = (c) =>
      typeof i18nMod.localizeLedgerCategory === "function"
        ? i18nMod.localizeLedgerCategory(c, appLang)
        : String(c || "");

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

    // Lazy media hydration: downloads globally + active page images only; print hydrates all
    if (typeof mediaMod.hydrateDownloads === "function") {
      mediaMod.hydrateDownloads(document, mediaTable);
    }
    const initActivePage = document.querySelector(".page.active");
    if (initActivePage) mediaMod.hydrateMedia(initActivePage, mediaTable, prodImgs);
    let posterCtrl = null;
    const hydrateAllMediaForPrint = () => {
      mediaMod.hydrateMedia(document, mediaTable, prodImgs);
      if (posterCtrl && typeof posterCtrl.hydrateAllPosters === "function") {
        posterCtrl.hydrateAllPosters();
      } else {
        document.querySelectorAll(".poster-stage img[data-lazy-poster-src]").forEach((im) => {
          if (im.dataset.lazyPosterSrc) {
            im.src = im.dataset.lazyPosterSrc;
            delete im.dataset.lazyPosterSrc;
          }
        });
      }
    };
    window.addEventListener("beforeprint", hydrateAllMediaForPrint);

    const pages = [...document.querySelectorAll(".page")];
    const pills = [...document.querySelectorAll(".nav-pill")];
    const mobBtns = [...document.querySelectorAll("#mobile-bar button[data-jump]")];
    const storageKey = String(appData.storage_key || "travel-chk-trip");
    const canonicalTripId = String(appData.trip_id || (appData.solo_ledger && appData.solo_ledger.trip_id) || "");
    const legacyTripIds = Array.isArray(appData.legacy_trip_ids) ? appData.legacy_trip_ids : [];
    const legacyFlightIdMap =
      appData.legacy_flight_id_map && typeof appData.legacy_flight_id_map === "object"
        ? appData.legacy_flight_id_map
        : {};
    const fieldNotesKey = canonicalTripId ? "travel-chk-" + canonicalTripId + "-notes" : storageKey + "-notes";
    const flownKey = canonicalTripId ? "travel-chk-" + canonicalTripId + "-flown" : storageKey + "-flown";
    const curDataRev = Number.isInteger(appData.data_revision) ? appData.data_revision : 1;

    // 1. Progress lock/queue & one-time legacy migrations (runs before UI controllers read storage)
    const progressCtrl = HB.progress.createProgressController({
      localStorage,
      ledgerStorage,
      appData,
      storageKey,
      canonicalTripId,
      legacyTripIds,
      legacyFlightIdMap,
      fieldNotesKey,
      flownKey,
      curDataRev,
      ledgerMod,
      tripPackMod,
      renderStorageBanner,
    });
    progressCtrl.runLegacyMigrations();

    let lastDayId = "day-1";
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
          '<svg class="ic" width="13" height="13" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-alert"/></svg>' +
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
      const el = document.getElementById("copy-toast");
      if (!el) return;
      el.textContent = msg;
      el.classList.add("show");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => el.classList.remove("show"), 2000);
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
    function copyText(txt) {
      if (!txt) return;
      const ok = () => showToast(t("copied", { text: txt }));
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(ok).catch(() => fallbackCopy(txt, ok));
      } else {
        fallbackCopy(txt, ok);
      }
    }

    // 2. Domain Controllers (Poster, Timeline/Meals, Interactive Map, Field Notes, Shopping/Prep)
    posterCtrl = HB.poster.createPosterController({
      appData,
      t,
      esc,
      isEn,
      resolveMedia,
      adaptMobileMapLinks,
      openDialog,
    });

    // Dedicated view-position namespace (isolated from travel-chk-<tripId> prep checklist keys)
    const viewPosKey = "travel-viewpos:v1:" + (canonicalTripId || storageKey);
    const pageById = new Map(pages.map((p) => [p.id, p]));
    let currentPageId = (pages.find((p) => p.classList.contains("active")) || pages[0] || {}).id || "overview";
    function saveViewPos(pageId, scrollY) {
      try {
        localStorage.setItem(
          viewPosKey,
          JSON.stringify({
            pageId: String(pageId || "overview"),
            scrollY: Math.max(0, Math.round(Number(scrollY) || 0)),
          })
        );
      } catch (_) {}
    }

    const imapCtrl = HB.imap.createImapController({
      appData,
      appLang,
      i18nMod,
      t,
      esc,
      resolveMedia,
      mapLinkHref,
      mapLinkTarget: _mapLinkTarget,
      adaptMobileMapLinks,
      prefersReducedMotion,
    });

    function showPage(id, opts = {}) {
      const target = pageById.get(id) || pages[0];
      if (!target) return;
      clearTimeout(toastTimer);
      document.getElementById("copy-toast")?.classList.remove("show");
      currentPageId = target.id;
      if (target.id.startsWith("day-")) lastDayId = target.id;
      pages.forEach((p) => p.classList.toggle("active", p === target));
      mediaMod.hydrateMedia(target, mediaTable, prodImgs);
      if (posterCtrl && typeof posterCtrl.hydratePagePosters === "function") {
        posterCtrl.hydratePagePosters(target);
      }
      pills.forEach((a) => {
        const active = a.dataset.view === target.id;
        a.classList.toggle("active", active);
        if (active) {
          a.setAttribute("aria-current", "page");
          const nav = a.parentElement;
          if (nav && nav.scrollWidth > nav.clientWidth) {
            nav.scrollLeft = Math.max(0, a.offsetLeft - (nav.clientWidth - a.offsetWidth) / 2);
          }
        } else {
          a.removeAttribute("aria-current");
        }
      });
      mobBtns.forEach((b) => {
        const hit = (b.dataset.jump === "day-1" && target.id.startsWith("day-")) || b.dataset.jump === target.id;
        b.classList.toggle("active", hit);
        if (hit) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
      });
      if (target.id === "map-view") {
        if (opts.mapDay) imapCtrl.setActiveDay(opts.mapDay);
        imapCtrl.initImapIfNeeded();
        if (opts.mapDay) imapCtrl.renderImap();
      }
      if (target.id === "prep") refreshBriefStaleness();
      const restoreY =
        typeof opts.restoreScrollY === "number" && Number.isFinite(opts.restoreScrollY) && opts.restoreScrollY >= 0
          ? opts.restoreScrollY
          : null;
      if (restoreY !== null) {
        requestAnimationFrame(() => window.scrollTo({ top: restoreY, behavior: "instant" }));
      } else if (!opts.preserveScroll) {
        window.scrollTo({ top: 0, behavior: "instant" });
      }
      if (!opts.skipSavePos) saveViewPos(target.id, restoreY !== null ? restoreY : 0);
    }

    let timelineCtrl = null;
    let shoppingCtrl = null;
    function revealTargetElement(el) {
      if (!el) return;
      if (shoppingCtrl && typeof shoppingCtrl.revealProductCard === "function") {
        shoppingCtrl.revealProductCard(el);
      }
      if (timelineCtrl) {
        timelineCtrl.clearPendingFilterIfHidden(el);
        timelineCtrl.expandDoneGroupsIfHidden(el);
      }
    }
    function jumpToTarget(pageId, elemId, opts = {}) {
      if (pageId) {
        const nextHash = "#" + (elemId || pageId);
        if (location.hash !== nextHash) history.pushState(null, "", nextHash);
        showPage(pageId);
      }
      setTimeout(() => {
        const el = document.getElementById(elemId);
        if (!el) return;
        revealTargetElement(el);
        if (opts.focusFieldNote) {
          if (el.classList.contains("visited") && !el.classList.contains("peek-open")) {
            el.classList.add("peek-open");
            const pk = el.querySelector("[data-peek-stop]");
            if (pk) pk.textContent = t("peek_close");
          }
          const outerMore = el.querySelector(".stop-more");
          if (outerMore) outerMore.open = true;
          const fold = el.querySelector(".field-note-fold");
          if (fold) fold.open = true;
        }
        el.scrollIntoView({ behavior: smoothScrollMode(), block: "center" });
        el.classList.remove("flash-hit");
        requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("flash-hit")));
        if (opts.focusFieldNote) {
          const inp = el.querySelector(".field-note-input");
          if (inp) setTimeout(() => inp.focus(), 60);
        }
      }, 80);
    }

    timelineCtrl = HB.timeline.createTimelineController({
      localStorage,
      appData,
      appLang,
      isEn,
      t,
      esc,
      storageKey,
      curDataRev,
      checkinMod,
      mealMod,
      clockMod,
      progressCtrl,
      mapLinkHref,
      isMobileUA,
      showToast,
      jumpToTarget,
      refreshBriefStaleness,
    });

    const fieldNotesCtrl = HB.fieldNotes.createFieldNotesController({
      localStorage,
      fieldNotesKey,
      curDataRev,
      t,
      progressCtrl,
      renderStorageBanner,
    });

    shoppingCtrl = HB.shopping.createShoppingController({
      localStorage,
      appData,
      storageKey,
      flownKey,
      curDataRev,
      t,
      esc,
      luggageMod,
      progressCtrl,
      resolveMedia,
      openDialog,
      showToast,
      copyText,
    });

    // Global delegated clicks
    document.addEventListener("click", (e) => {
      const closeBtn = e.target.closest("[data-close-modal]");
      if (closeBtn) { closeDialog(closeBtn.dataset.closeModal); return; }

      const cp = e.target.closest("[data-copy]");
      if (cp) { e.preventDefault(); e.stopPropagation(); copyText(cp.dataset.copy); return; }

      const prodBtn = e.target.closest("[data-open-product]");
      if (prodBtn) { e.preventDefault(); shoppingCtrl.openProductLightbox(prodBtn.dataset.openProduct); return; }

      if (posterCtrl.handlePosterClick(e)) return;
      if (timelineCtrl.handleTimelineClick(e)) return;

      const jc = e.target.closest("[data-jump-card]");
      if (jc) {
        closeDialog("leg-modal"); closeDialog("poster-lightbox"); closeDialog("search-modal");
        jumpToTarget(jc.dataset.jumpPage, jc.dataset.jumpCard, {
          focusFieldNote: Boolean(jc.dataset.focusNote),
        });
        return;
      }

      const imDayBtn = e.target.closest(".imap-pill");
      if (imDayBtn) {
        imapCtrl.setActiveDay(imDayBtn.dataset.imday === "all" ? "all" : Number(imDayBtn.dataset.imday));
        imapCtrl.renderImap();
        return;
      }
      const imCard = e.target.closest(".im-card");
      if (imCard && !e.target.closest("a")) { imapCtrl.selectImapStop(imCard.dataset.imstop, true); return; }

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
      const nextShow = imapCtrl.toggleOptional();
      e.currentTarget.classList.toggle("active", nextShow);
      e.currentTarget.setAttribute("aria-pressed", String(nextShow));
      imapCtrl.renderImap();
    });
    ["leg-modal", "poster-lightbox", "map-modal", "search-modal", "product-lightbox", "rescue-modal"].forEach((id) => {
      document.getElementById(id)?.addEventListener("click", (e) => { if (e.target.id === id) closeDialog(id); });
    });

    // Offline Rescue Card, Print buttons & Scroll Position Persistence
    HB.rescue.initRescue({
      appData,
      t,
      mapLinkHref,
      isMobileUA,
      adaptMobileMapLinks,
      openDialog,
      getLastDayId: () => lastDayId,
    });
    document.getElementById("btn-print-prep")?.addEventListener("click", () => {
      document.body.classList.remove("print-all");
      window.print();
    });
    document.getElementById("btn-print-all")?.addEventListener("click", () => {
      document.body.classList.add("print-all");
      const mql = window.matchMedia ? window.matchMedia("print") : null;
      let cleaned = false;
      const cleanup = () => {
        if (cleaned) return;
        if (mql && mql.matches) return;
        cleaned = true;
        document.body.classList.remove("print-all");
        window.removeEventListener("afterprint", cleanup);
        window.removeEventListener("focus", cleanup);
        if (mql && typeof mql.removeEventListener === "function") mql.removeEventListener("change", onMedia);
      };
      const onMedia = (ev) => { if (!ev.matches) cleanup(); };
      window.addEventListener("afterprint", cleanup);
      window.addEventListener("focus", cleanup);
      if (mql && typeof mql.addEventListener === "function") mql.addEventListener("change", onMedia);
      try { window.print(); } catch (_) { cleanup(); }
    });

    const fabTop = document.getElementById("fab-top");
    let viewPosTimer = null;
    window.addEventListener("scroll", () => {
      if (fabTop) fabTop.classList.toggle("show", window.scrollY > 440);
      clearTimeout(viewPosTimer);
      viewPosTimer = setTimeout(() => {
        if (currentPageId) saveViewPos(currentPageId, window.scrollY);
      }, 220);
    }, { passive: true });
    window.addEventListener("pagehide", () => {
      if (currentPageId) saveViewPos(currentPageId, window.scrollY);
    });
    fabTop?.addEventListener("click", () => window.scrollTo({ top: 0, behavior: smoothScrollMode() }));

    // Offline Quick Search (1-tap nav, pending filter & live multi-line field notes)
    HB.search.initSearch({
      t,
      esc,
      openDialog,
      openLegModal: posterCtrl.openLegModal,
      mapLinkHref,
      isMobileUA,
      getDynamicSearchItems: fieldNotesCtrl.getDynamicSearchItems,
      resolveNavUrl: (it) => {
        if (!it || !it.target) return "";
        const el = document.getElementById(it.target);
        if (!el) return "";
        if (it.kind === "meal") {
          if (it.pick_idx !== undefined && it.pick_idx !== "") {
            const pickRow = el.querySelector(`.meal-pick-row[data-pick-idx="${CSS.escape(String(it.pick_idx))}"]`);
            if (pickRow && pickRow.dataset.pickNav) return pickRow.dataset.pickNav;
          }
          const rows = el.querySelectorAll(".meal-pick-row");
          for (const row of rows) {
            if (row.dataset.pickName === it.title && row.dataset.pickNav) return row.dataset.pickNav;
          }
          return el.dataset.navUrl || "";
        }
        if (it.kind === "stop" || it.kind === "note") {
          return el.dataset.navUrl || "";
        }
        return "";
      },
      isItemPending: (it) => {
        if (!it || !it.target) return false;
        const el = document.getElementById(it.target);
        if (!el) return false;
        if (it.kind === "stop") return timelineCtrl.getEffectiveStopState(el) === null;
        if (it.kind === "meal") {
          return timelineCtrl.getEffectiveStopState(el) === null && !el.classList.contains("has-choice");
        }
        if (it.kind === "shop") {
          const cb = el.querySelector("input[data-shop-chk]");
          return Boolean(cb && !cb.checked);
        }
        return false;
      },
    });

    // Solo 2-in-1 Drawer (Ledger, FX/Tax-Free/Tip & Trip-Pack Export/Import)
    HB.ledgerUi.initLedgerUi({
      localStorage,
      ledgerStorage,
      appData,
      appLang,
      t,
      esc,
      catLabel,
      ledgerMod,
      tripPackMod,
      checkinMod,
      mealMod,
      luggageMod,
      packUiMod: HB.packUi,
      progressCtrl,
      timelineCtrl,
      shoppingCtrl,
      fieldNotesCtrl,
      canonicalTripId,
      legacyTripIds,
      legacyFlightIdMap,
      fieldNotesKey,
      flownKey,
      curDataRev,
      renderStorageBanner,
      showToast,
    });

    // Cross-tab progress synchronization via storage events
    window.addEventListener("storage", (e) => {
      const k = e ? e.key : null;
      timelineCtrl.syncFromStorage(k);
      shoppingCtrl.syncFromStorage(k);
      fieldNotesCtrl.syncFromStorage(k);
    });

    // "Today" Quick Jump (stays strictly on today's page & refreshes across visibility/pageshow/midnight)
    (() => {
      const todayBtn = document.getElementById("btn-jump-today");
      const getDatedPages = () =>
        [...document.querySelectorAll('.page[data-tab="itinerary"]')].map((p) => ({
          id: p.id,
          date: p.dataset.date || "",
          day: p.dataset.day || "",
          zone: p.dataset.zone || "",
        }));
      let currentTodayPage = null;

      function refreshTodayJump() {
        const datedPages = getDatedPages();
        const todayPage =
          clockMod && typeof clockMod.findTodayDayPage === "function"
            ? clockMod.findTodayDayPage(datedPages, Date.now())
            : null;
        currentTodayPage = todayPage;
        document.querySelectorAll("#subnav .nav-pill.is-today").forEach((el) => {
          if (!todayPage || el.dataset.view !== todayPage.id) el.classList.remove("is-today");
        });
        if (!todayPage) {
          if (todayBtn) {
            todayBtn.hidden = true;
            delete todayBtn.dataset.jumpToday;
          }
          return null;
        }
        const matchingPill = document.querySelector(`#subnav .nav-pill[data-view="${todayPage.id}"]`);
        if (matchingPill) matchingPill.classList.add("is-today");
        if (todayBtn) {
          todayBtn.textContent = t("today_pill", { day: todayPage.day || todayPage.id.replace(/^day-/, "") });
          todayBtn.dataset.jumpToday = todayPage.id;
          todayBtn.hidden = false;
        }
        return todayPage;
      }

      refreshTodayJump();
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) refreshTodayJump();
      });
      window.addEventListener("pageshow", () => refreshTodayJump());
      window.addEventListener("focus", () => refreshTodayJump());
      setInterval(() => {
        if (!document.hidden) refreshTodayJump();
      }, 60000);

      todayBtn?.addEventListener("click", () => {
        const todayPage = refreshTodayJump() || currentTodayPage;
        if (!todayPage || !todayPage.id) return;
        const dk = todayPage.id;
        if (location.hash !== "#" + dk) history.pushState(null, "", "#" + dk);
        showPage(dk);
        // Locate current/upcoming stop strictly within TODAY's page (never jump to tomorrow!)
        const sec = document.getElementById(dk);
        const dayItems = [...(sec ? sec.querySelectorAll(".tl-item") : [])].map((c) => ({
          id: c.id,
          dayKey: dk,
          dayNo: todayPage.day || "",
          label: c.dataset.label || c.querySelector("h3")?.textContent.trim() || "",
          startUtc: c.dataset.startUtc || "",
          endUtc: c.dataset.endUtc || "",
          startMin: c.dataset.startMin !== undefined ? Number(c.dataset.startMin) : NaN,
          endMin: c.dataset.endMin !== undefined ? Number(c.dataset.endMin) : NaN,
        }));
        const res =
          dayItems.length && clockMod && typeof clockMod.findNowTarget === "function"
            ? clockMod.findNowTarget(dayItems, Date.now(), {
                currentDayKey: dk,
                datedPages: [todayPage],
                currentZone: todayPage.zone || "",
              })
            : null;
        if (res && res.item) {
          jumpToTarget(null, res.item.id);
          showToast(t("now_located", { md: res.clk.md, label: res.clk.label, title: res.item.label || "" }));
        }
      });
    })();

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
        setTimeout(() => {
          const targetEl = document.getElementById(sid);
          if (!targetEl) return;
          revealTargetElement(targetEl);
          targetEl.scrollIntoView({ behavior: smoothScrollMode(), block: "start" });
        }, 60);
      }
    }
    window.addEventListener("hashchange", syncFromHash);
    if (location.hash) {
      syncFromHash();
    } else {
      try {
        const savedPos = JSON.parse(localStorage.getItem(viewPosKey) || "null");
        if (savedPos && typeof savedPos.pageId === "string" && pageIds.includes(savedPos.pageId)) {
          const sy = Number(savedPos.scrollY);
          showPage(savedPos.pageId, { restoreScrollY: Number.isFinite(sy) && sy >= 0 ? sy : 0, skipSavePos: true });
        }
      } catch (_) {}
    }
  }

  return { initHandbook };
});
