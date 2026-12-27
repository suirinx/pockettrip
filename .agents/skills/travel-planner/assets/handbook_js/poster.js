/* Collapsible Hand-Drawn Route Poster, Interactive SVG Hotspots, Leg Modal & Poster Lightbox. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.poster = factory();
})(function () {
  function createPosterController(ctx) {
    const { appData, t, esc, isEn, resolveMedia, adaptMobileMapLinks, openDialog } = ctx;
    const activeSheetByDay = {};
    const activeVerByDay = {};

    const _extForUri = (uri) => {
      const s = String(uri || "");
      if (/^data:image\/png/i.test(s)) return ".png";
      if (/^data:image\/jpe?g/i.test(s)) return ".jpg";
      return ".webp";
    };

    function getActivePosterAsset(sh, ver) {
      const mapSrc = resolveMedia(sh.map_media_id || sh.map_src);
      const fullSrc = resolveMedia(sh.media_id || sh.src);
      const hasFull = sh.has_full_poster !== false;
      const effVer = !hasFull && ver === "full" ? "map" : ver === "full" ? "full" : "map";
      const useMap = (effVer !== "full" && sh.has_map_only && mapSrc) || !hasFull;
      return {
        ver: effVer,
        hasFull,
        src: useMap ? (mapSrc || fullSrc) : fullSrc,
        mapSrc: mapSrc || fullSrc,
        fullSrc: hasFull ? fullSrc : "",
        width: useMap ? (sh.map_width || 1280) : (sh.width || 1280),
        height: useMap ? (sh.map_height || 1240) : (sh.height || 1600),
        file: useMap ? (sh.map_file || sh.file) : sh.file,
        useCssCrop: effVer !== "full" && !sh.has_map_only && hasFull,
      };
    }

    function renderPosterHotspots(dayKey, sheetIdx, verOverride) {
      const sheets = (appData.posters && appData.posters[dayKey]) || [];
      const sh = sheets[sheetIdx];
      if (!sh) return;
      activeSheetByDay[dayKey] = sheetIdx;
      const hasFull = sh.has_full_poster !== false;
      const reqVer = verOverride || activeVerByDay[dayKey] || "map";
      const ver = !hasFull ? "map" : reqVer;
      activeVerByDay[dayKey] = ver;
      const asset = getActivePosterAsset(sh, ver);
      const stage = document.querySelector(`.poster-stage[data-day-key="${dayKey}"]`);
      if (!stage) return;
      const thumb = stage.querySelector(`img[data-poster-thumb="${dayKey}"]`);
      // HEAD c3c42d9 fell back to the current sheet's map when no separate thumbnail exists.
      const thumbSrc = resolveMedia(sh.thumb_media_id || sh.map_thumb) || asset.mapSrc;
      const pageEl = stage.closest(".page");
      const isPageActive = Boolean(pageEl && pageEl.classList.contains("active"));
      if (thumb) {
        if (thumbSrc) {
          if (isPageActive) {
            thumb.src = thumbSrc;
            delete thumb.dataset.lazyPosterSrc;
          } else {
            thumb.dataset.lazyPosterSrc = thumbSrc;
          }
        } else {
          thumb.src = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
          delete thumb.dataset.lazyPosterSrc;
          delete thumb.dataset.mediaId;
          delete thumb.dataset.mediaHydrated;
        }
      }
      const canvas = document.getElementById("poster-canvas-" + dayKey);
      const hint = document.getElementById("poster-hint-" + dayKey);
      const imgEl = stage.querySelector(".poster-canvas img");
      const svgEl = stage.querySelector(`svg[data-hit-day="${dayKey}"]`);
      const legsEl = stage.querySelector(`.poster-legs[data-legs-day="${dayKey}"]`);
      const saveMapEl = stage.querySelector(".p-save-map");
      const saveFullEl = stage.querySelector(".p-save");
      const verSwitchEl = stage.querySelector(".poster-ver-switch");
      if (imgEl && asset.src) {
        imgEl.width = asset.width;
        imgEl.height = asset.height;
        if (stage.classList.contains("is-collapsed")) {
          imgEl.dataset.lazyPosterSrc = asset.src;
        } else {
          imgEl.src = asset.src;
          delete imgEl.dataset.lazyPosterSrc;
        }
      }
      if (canvas) canvas.classList.toggle("map-focus", asset.useCssCrop);
      if (verSwitchEl) verSwitchEl.hidden = !asset.hasFull;
      if (saveMapEl) {
        saveMapEl.href = asset.mapSrc || "#";
        const extM = _extForUri(asset.mapSrc);
        saveMapEl.download = (sh.map_file || sh.file || "map" + extM).replace(/\.(?:png|webp|jpe?g)$/i, extM);
      }
      if (saveFullEl) {
        saveFullEl.hidden = !asset.hasFull;
        saveFullEl.href = asset.fullSrc || "#";
        const extF = _extForUri(asset.fullSrc);
        saveFullEl.download = (sh.file || "poster" + extF).replace(/\.(?:png|webp|jpe?g)$/i, extF);
      }
      stage.querySelectorAll(".sh-btn").forEach((b, bi) => b.classList.toggle("active", bi === sheetIdx));
      stage.querySelectorAll(".pv-btn").forEach((b) => b.classList.toggle("active", b.dataset.posterVer === asset.ver));
      if (hint) {
        const hb = hint.querySelector(".hint-expand-btn");
        const sp = hint.querySelector("span");
        if (hb) {
          hb.hidden = !asset.hasFull;
          hb.textContent = asset.ver === "map" ? t("poster_btn_to_full") : t("poster_btn_to_map");
        }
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
        `${sh.label} · #${fromNo} → #${toNo}${leg.optional ? " · " + t("leg_opt_branch") : ""}`;
      const parts = [
        `<h3 style="font-family:var(--display);font-size:18px;margin-bottom:4px">${esc(leg.origin)} → ${esc(leg.destination)}</h3>`,
        `<div style="font-size:13px;font-weight:700;color:var(--primary);margin-bottom:10px">${esc([leg.mode, leg.line].filter(Boolean).join(" · "))}</div>`,
      ];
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
            `<svg class="ic fold-chev" width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-chevron-down"/></svg></summary>` +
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
        const ext = _extForUri(asset.src);
        lbSave.download = (asset.file || "poster" + ext).replace(/\.(?:png|webp|jpe?g)$/i, ext);
        lbSave.textContent = asset.ver === "map" ? t("poster_save_map") : t("poster_save_full");
      }
      const lbVerBtn = document.getElementById("lb-ver-toggle");
      if (lbVerBtn) {
        lbVerBtn.hidden = !asset.hasFull;
        lbVerBtn.textContent = asset.ver === "map" ? t("poster_lb_to_full") : t("poster_lb_to_map");
      }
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

    function handlePosterClick(e) {
      const lbBtn = e.target.closest("[data-open-lightbox]");
      if (lbBtn) { e.stopPropagation(); openPosterLightbox(lbBtn.dataset.openLightbox); return true; }

      const togglePoster = e.target.closest("[data-toggle-poster]");
      if (togglePoster) {
        const dk = togglePoster.dataset.togglePoster;
        const stage = document.querySelector(`.poster-stage[data-day-key="${dk}"]`);
        if (stage) {
          const collapsed = stage.classList.toggle("is-collapsed");
          if (!collapsed) {
            const lazyImg = stage.querySelector(".poster-canvas img[data-lazy-poster-src]");
            if (lazyImg && lazyImg.dataset.lazyPosterSrc) {
              lazyImg.src = lazyImg.dataset.lazyPosterSrc;
              delete lazyImg.dataset.lazyPosterSrc;
            }
          }
          stage.querySelectorAll("[data-toggle-poster]").forEach((el) => el.setAttribute("aria-expanded", String(!collapsed)));
          const btn = stage.querySelector(".poster-expand-toggle");
          if (btn) {
            const sp = btn.querySelector("span");
            if (sp) sp.textContent = collapsed ? t("poster_expand") : t("poster_collapse");
          }
        }
        return true;
      }

      const hitEl = e.target.closest("[data-leg][data-day]");
      if (hitEl) { openLegModal(hitEl.dataset.day, Number(hitEl.dataset.leg)); return true; }

      const shBtn = e.target.closest(".sh-btn");
      if (shBtn) { renderPosterHotspots(shBtn.dataset.dayKey, Number(shBtn.dataset.sheetIdx)); return true; }

      const pvBtn = e.target.closest(".pv-btn[data-poster-ver]");
      if (pvBtn) { renderPosterHotspots(pvBtn.dataset.dayKey, activeSheetByDay[pvBtn.dataset.dayKey] || 0, pvBtn.dataset.posterVer); return true; }

      const expBtn = e.target.closest("[data-expand-poster]");
      if (expBtn) {
        const dk = expBtn.dataset.expandPoster;
        renderPosterHotspots(dk, activeSheetByDay[dk] || 0, (activeVerByDay[dk] || "map") === "map" ? "full" : "map");
        return true;
      }
      return false;
    }

    function hydratePagePosters(pageEl) {
      if (!pageEl || !pageEl.querySelectorAll) return;
      pageEl.querySelectorAll("img[data-poster-thumb][data-lazy-poster-src]").forEach((im) => {
        if (im.dataset.lazyPosterSrc) {
          im.src = im.dataset.lazyPosterSrc;
          delete im.dataset.lazyPosterSrc;
        }
      });
    }

    function hydrateAllPosters() {
      document.querySelectorAll(".poster-stage img[data-lazy-poster-src]").forEach((im) => {
        if (im.dataset.lazyPosterSrc) {
          im.src = im.dataset.lazyPosterSrc;
          delete im.dataset.lazyPosterSrc;
        }
      });
    }

    return {
      renderPosterHotspots,
      openLegModal,
      openPosterLightbox,
      handlePosterClick,
      hydratePagePosters,
      hydrateAllPosters,
    };
  }

  return { createPosterController };
});
