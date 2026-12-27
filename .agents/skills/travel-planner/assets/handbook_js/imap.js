/* Embedded Interactive Leaflet Map controller with per-day offline street basemap overlays. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.imap = factory();
})(function () {
  function createImapController(ctx) {
    let imap = null,
      imapLayer = null,
      imapInitDone = false;
    let imapActiveDay = "all",
      imapShowOpt = true,
      imapSelectedId = null;
    let imapLastBounds = null,
      imapNeedsFit = false;
    let activeBaseMode = "offline";
    let overviewOfflineLayer = null;
    let activeDayOfflineLayer = null;
    const dayOfflineLayers = new Map();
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

    function hasActiveOfflineVisual() {
      return Boolean(overviewOfflineLayer || (imapActiveDay !== "all" && dayOfflineLayers.has(String(imapActiveDay))));
    }

    function setOfflineBannerMsg(hasEmbedded) {
      const offlineBanner = document.getElementById("imap-offline-banner");
      if (!offlineBanner) return;
      offlineBanner.textContent = hasEmbedded
        ? ctx.t("imap_offline_embedded")
        : ctx.t("imap_offline_schematic");
      offlineBanner.style.display = "block";
    }

    function syncOfflineDayOverlay() {
      if (!imap) return;
      if (activeDayOfflineLayer && imap.hasLayer(activeDayOfflineLayer)) {
        imap.removeLayer(activeDayOfflineLayer);
      }
      activeDayOfflineLayer = null;
      if (activeBaseMode !== "offline") return;
      if (imapActiveDay !== "all") {
        const dl = dayOfflineLayers.get(String(imapActiveDay));
        if (dl) {
          dl.addTo(imap);
          activeDayOfflineLayer = dl;
        }
      }
      setOfflineBannerMsg(hasActiveOfflineVisual());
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
      const imapData = (ctx.appData && ctx.appData.imap) || { days: [] };
      const canvas = document.getElementById("imap-canvas");
      const offlineBanner = document.getElementById("imap-offline-banner");
      const overlaySrc = imapData.offline_overlay
        ? ctx.resolveMedia(imapData.offline_overlay.media_id || imapData.offline_overlay.src)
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
        const dayPane = imap.createPane("offlineDayUnderlay");
        dayPane.style.zIndex = 155;
        dayPane.style.pointerEvents = "none";

        if (overlaySrc && imapData.offline_overlay && imapData.offline_overlay.bounds) {
          const [w, s, e, n] = imapData.offline_overlay.bounds;
          overviewOfflineLayer = L.imageOverlay(overlaySrc, [[s, w], [n, e]], {
            opacity: 1.0,
            pane: "offlineUnderlay",
          });
          overviewOfflineLayer.addTo(imap);
        }
        // P3-1: Mount higher-zoom per-day offline basemap overlays when present in appData.imap.day_overlays
        const rawDayOverlays = imapData.day_overlays || {};
        for (const [dKey, ov] of Object.entries(rawDayOverlays)) {
          if (!ov || !Array.isArray(ov.bounds) || ov.bounds.length !== 4) continue;
          const dSrc = ctx.resolveMedia(ov.media_id || ov.src);
          if (!dSrc) continue;
          const [dw, ds, de, dn] = ov.bounds;
          dayOfflineLayers.set(
            String(dKey),
            L.imageOverlay(dSrc, [[ds, dw], [dn, de]], { opacity: 1.0, pane: "offlineDayUnderlay" })
          );
        }

        let activeBase = overviewOfflineLayer || esriGroup,
          errs = 0,
          sErrs = 0;
        const switchToOfflineBase = () => {
          [esriGroup, streetLayer].forEach((l) => {
            if (imap.hasLayer(l)) imap.removeLayer(l);
          });
          activeBaseMode = "offline";
          activeBase = overviewOfflineLayer;
          if (overviewOfflineLayer && !imap.hasLayer(overviewOfflineLayer)) {
            overviewOfflineLayer.addTo(imap);
          }
          syncOfflineDayOverlay();
          document.querySelectorAll("#imap-tile-switch .it-btn").forEach((b) =>
            b.classList.toggle("active", b.dataset.layer === "offline")
          );
        };
        esriBase.on("tileload", () => { errs = 0; });
        streetLayer.on("tileload", () => { sErrs = 0; });
        esriBase.on("tileerror", () => {
          errs++;
          if (errs >= 3 && activeBase === esriGroup) switchToOfflineBase();
        });
        streetLayer.on("tileerror", () => {
          sErrs++;
          if (sErrs >= 3 && activeBase === streetLayer) switchToOfflineBase();
        });
        switchToOfflineBase();

        document.getElementById("imap-tile-switch")?.addEventListener("click", (e) => {
          const btn = e.target.closest(".it-btn");
          if (!btn) return;
          const mode = btn.dataset.layer;
          document.querySelectorAll(".it-btn").forEach((b) => b.classList.toggle("active", b === btn));
          [esriGroup, streetLayer].forEach((l) => {
            if (imap.hasLayer(l)) imap.removeLayer(l);
          });
          if (mode !== "offline" && overviewOfflineLayer && imap.hasLayer(overviewOfflineLayer)) {
            imap.removeLayer(overviewOfflineLayer);
          }
          if (activeDayOfflineLayer && imap.hasLayer(activeDayOfflineLayer)) {
            imap.removeLayer(activeDayOfflineLayer);
            activeDayOfflineLayer = null;
          }
          if (offlineBanner) offlineBanner.style.display = "none";
          activeBaseMode = mode;
          errs = 0;
          sErrs = 0;
          if (mode === "esri") {
            esriGroup.addTo(imap);
            activeBase = esriGroup;
          } else if (mode === "osm") {
            streetLayer.addTo(imap);
            activeBase = streetLayer;
          } else if (mode === "offline") {
            switchToOfflineBase();
          }
        });
        imapLayer = L.layerGroup().addTo(imap);
        imap.on("popupopen", (ev) =>
          ctx.adaptMobileMapLinks(ev.popup && ev.popup.getElement ? ev.popup.getElement() : null)
        );
      } else {
        if (offlineBanner) offlineBanner.style.display = "block";
        if (overlaySrc && canvas) {
          canvas.innerHTML = `<img src="${ctx.esc(overlaySrc)}" width="1020" height="560" style="width:100%;height:100%;object-fit:contain;background:var(--bg)" alt="${ctx.esc(ctx.t("poster_overview_zoom"))}">`;
        }
      }
      renderImap();
    }

    function renderImap() {
      const imapData = (ctx.appData && ctx.appData.imap) || { days: [] };
      const pillsEl = document.getElementById("imap-day-pills");
      const listEl = document.getElementById("imap-stop-list");
      const sumEl = document.getElementById("imap-summary");
      if (!pillsEl || !listEl) return;
      pillsEl.innerHTML = [
        `<button type="button" class="imap-pill ${imapActiveDay === "all" ? "active" : ""}" data-imday="all">${ctx.esc(ctx.t("all_days", { n: imapData.days.length }))}</button>`,
        ...imapData.days.map(
          (d) =>
            `<button type="button" class="imap-pill ${imapActiveDay === d.day_index ? "active" : ""}" data-imday="${d.day_index}"><span class="dot" style="background:${d.color}"></span>D${d.day_index}</button>`
        ),
      ].join("");
      syncOfflineDayOverlay();
      const visible =
        imapActiveDay === "all" ? imapData.days : imapData.days.filter((d) => d.day_index === imapActiveDay);
      if (imapLayer) imapLayer.clearLayers();
      imapMarkers.clear();
      const bounds = [];
      let count = 0;
      const cards = [];
      function _resolveStopRef(byIdx, ref) {
        if (ref === null || ref === undefined || ref === "") return undefined;
        const direct = byIdx.get(ref);
        if (direct) return direct;
        const sRef = String(ref).trim();
        if (byIdx.has(sRef)) return byIdx.get(sRef);
        if (/^\d+$/.test(sRef)) {
          const n = Number(sRef);
          if (byIdx.has(n)) return byIdx.get(n);
        }
        return undefined;
      }

      for (const day of visible) {
        const stops = day.stops.filter((s) => imapShowOpt || !s.optional);
        const mainCoords = [];
        const byIdx = new Map();
        for (const s of day.stops) {
          byIdx.set(s.index, s);
          byIdx.set(String(s.index), s);
          if (s.stop_id) byIdx.set(s.stop_id, s);
        }
        for (const s of stops) {
          count++;
          const compositeId = `${day.day_index}:${s.stop_id || s.index}`;
          const priLabel = ctx.i18nMod.localizeProviderLabel(s.nav.primary_label, ctx.appLang);
          const secLabel = ctx.i18nMod.localizeProviderLabel(s.nav.secondary_label, ctx.appLang);
          cards.push(`
            <article class="im-card ${s.optional ? "optional" : ""} ${imapSelectedId === compositeId ? "selected" : ""}" data-imstop="${ctx.esc(compositeId)}" data-raw-stop-id="${ctx.esc(s.stop_id || "")}">
              <button type="button" class="im-top-btn" data-select-imstop="${ctx.esc(compositeId)}">
                <span class="im-num" style="background:${day.color}">${s.index}</span>
                <span class="im-title">${s.optional ? ctx.esc(ctx.t("opt_prefix")) : ""}${ctx.esc(s.name)}</span>
                <span class="im-time">${ctx.esc(s.time)}</span>
              </button>
              <div class="im-nav">
                <a class="im-go" href="${ctx.esc(s.nav.from_me_url)}" target="_blank" rel="noopener">${ctx.esc(ctx.t("nav_here"))}</a>
                <a href="${ctx.esc(s.nav.primary_url)}" target="_blank" rel="noopener">${ctx.esc(ctx.t("map_pin", { label: priLabel }))}</a>
                <a href="${ctx.esc(s.nav.secondary_url)}" target="_blank" rel="noopener">${ctx.esc(secLabel)}</a>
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
            const popupHtml = `<div style="min-width:200px"><div style="font-size:11px;color:#767A82;font-weight:700">DAY ${day.day_index} · #${s.index} ${ctx.esc(s.time)}</div><div style="font-size:14px;font-weight:700;margin:3px 0 6px">${ctx.esc(s.name)}</div><div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center"><a href="${ctx.esc(ctx.mapLinkHref(s.nav.from_me_url))}"${ctx.mapLinkTarget} style="font-size:12px;font-weight:700;color:#fff;background:${day.color};padding:4px 10px;border-radius:7px;text-decoration:none">${ctx.esc(ctx.t("nav_here"))} ↗</a><a href="${ctx.esc(ctx.mapLinkHref(s.nav.primary_url))}"${ctx.mapLinkTarget} style="font-size:12px;font-weight:700;color:${day.color};text-decoration:none">${ctx.esc(ctx.t("map_pin", { label: priLabel }))} ↗</a></div></div>`;
            const mk = L.marker(ll, { icon }).bindPopup(popupHtml).addTo(imapLayer);
            mk.on("click", () => selectImapStop(compositeId, false));
            imapMarkers.set(compositeId, mk);
          }
        }
        if (imap) {
          if (mainCoords.length >= 2) {
            L.polyline(mainCoords, { color: "#fff", weight: 7, opacity: 0.85 }).addTo(imapLayer);
            L.polyline(mainCoords, { color: day.color, weight: 3.4, opacity: 0.94 }).addTo(imapLayer);
          }
          for (const s of stops) {
            if (!s.optional || s.lat == null || s.lon == null) continue;
            const lf = _resolveStopRef(byIdx, s.link_from);
            if (lf && lf.lat != null)
              L.polyline([[lf.lat, lf.lon], [s.lat, s.lon]], {
                color: day.color,
                weight: 2.4,
                dashArray: "7 6",
                opacity: 0.8,
              }).addTo(imapLayer);
            const rj = _resolveStopRef(byIdx, s.rejoin);
            if (rj && rj.lat != null)
              L.polyline([[s.lat, s.lon], [rj.lat, rj.lon]], {
                color: day.color,
                weight: 2.4,
                dashArray: "7 6",
                opacity: 0.8,
              }).addTo(imapLayer);
          }
        }
      }
      listEl.innerHTML = cards.length ? cards.join("") : `<div class="empty-state">${ctx.esc(ctx.t("imap_empty"))}</div>`;
      ctx.adaptMobileMapLinks(listEl);
      if (sumEl) sumEl.textContent = ctx.t("imap_summary", { days: visible.length, stops: count });
      if (imap && bounds.length) {
        imapLastBounds = bounds.slice();
        imapNeedsFit = true;
        setTimeout(fitImapBoundsSafe, 80);
      }
    }

    function selectImapStop(id, pan) {
      let resolvedId = id;
      const allCards = [...document.querySelectorAll(".im-card")];
      const hasExactCard = allCards.some((el) => el.dataset.imstop === resolvedId);
      if (!hasExactCard && !imapMarkers.has(resolvedId)) {
        const cardMatches = allCards.filter((el) => el.dataset.rawStopId === id);
        if (cardMatches.length === 1 && cardMatches[0].dataset.imstop) {
          resolvedId = cardMatches[0].dataset.imstop;
        }
      }
      imapSelectedId = resolvedId;
      allCards.forEach((el) => {
        el.classList.toggle("selected", el.dataset.imstop === resolvedId);
      });
      const mk = imapMarkers.get(resolvedId);
      if (mk && imap) {
        if (pan) imap.panTo(mk.getLatLng(), { animate: !ctx.prefersReducedMotion() });
        mk.openPopup();
      }
    }

    return {
      initImapIfNeeded,
      renderImap,
      selectImapStop,
      setActiveDay(dayVal) {
        imapActiveDay = dayVal;
      },
      toggleOptional() {
        imapShowOpt = !imapShowOpt;
        return imapShowOpt;
      },
    };
  }

  return { createImapController };
});
