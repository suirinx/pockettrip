/* Prep/Packing, Flown Flights, Shopping Catalog, Product Lightbox & Carry-On Luggage Weight Bar. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.shopping = factory();
})(function () {
  function createShoppingController(ctx) {
    const {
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
    } = ctx;

    const { readEffectiveMap, enqueueProgressMutation } = progressCtrl;

    // ---------- Product Lightbox ----------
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

    // ---------- Offline Packing & Prep Persistence ----------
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
      try { localStorage.setItem(storageKey, "{}"); } catch (_) {}
      updatePrepStats();
    });
    updatePrepStats();

    // ---------- Flown Flight Explicit Confirmation with Route Snapshot (P0-D) ----------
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

    function isFlownRecordValidForCheckbox(val, cb) {
      if (!val || !cb) return false;
      if (val && typeof val === "object" && !Array.isArray(val)) {
        const hasRoute = Boolean(val.origin || val.destination || val.dep_date || val.flight_no || val.dep_iata || val.arr_iata || val.dep_local);
        if (!hasRoute) return curDataRev <= 1;
        const depRaw = String(val.dep_date || val.dep_local || "").trim();
        const depDate = depRaw.length >= 10 ? depRaw.slice(0, 10) : depRaw;
        return (
          String(val.origin || val.dep_iata || "").trim().toUpperCase() === String(cb.dataset.flightOrigin || "").trim().toUpperCase() &&
          String(val.destination || val.arr_iata || "").trim().toUpperCase() === String(cb.dataset.flightDest || "").trim().toUpperCase() &&
          depDate === String(cb.dataset.flightDepDate || "").trim() &&
          String(val.flight_no || "").trim().toUpperCase() === String(cb.dataset.flightNo || "").trim().toUpperCase()
        );
      }
      return val === true && curDataRev <= 1;
    }

    function syncFlownCheckboxesUI() {
      document.querySelectorAll("input[data-flown-flight]").forEach((el) => {
        el.checked = isFlownRecordValidForCheckbox(flownSaved[el.dataset.flownFlight], el);
      });
    }
    syncFlownCheckboxesUI();

    document.querySelectorAll("input[data-flown-flight]").forEach((cb) => {
      const fid = cb.dataset.flownFlight;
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
              syncFlownCheckboxesUI();
            }
          }
        );
      });
    });

    // ---------- Shopping Persistence, Filters & On-Demand Carry-On Weight Bar ----------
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
        () => ({ map: {} }),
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

    function revealProductCard(el) {
      if (!el || !el.classList || !el.classList.contains("shop-row")) return;
      if (!el.classList.contains("filtered-out")) return;
      let changed = false;
      if (shopFilter !== "all") {
        shopFilter = "all";
        document.querySelectorAll(".pf-btn[data-sfilter]").forEach((b) => b.classList.toggle("active", b.dataset.sfilter === "all"));
        changed = true;
      }
      if (shopCat !== "all" && el.dataset.shopCat !== shopCat) {
        shopCat = "all";
        document.querySelectorAll(".pf-btn[data-scat]").forEach((b) => b.classList.toggle("active", b.dataset.scat === "all"));
        changed = true;
      }
      if (changed) updateShopStats();
    }

    function syncFromStorage(k) {
      if (k === null || k === shopKey) {
        shopSaved = readEffectiveMap(shopKey, shopSaved);
        syncShopUI();
      }
      if (k === null || k === flownKey) {
        flownSaved = readEffectiveMap(flownKey, flownSaved);
        syncFlownCheckboxesUI();
      }
    }

    return {
      shopKey,
      shopBoxes,
      getShopSaved: () => shopSaved,
      setShopSaved: (next) => { shopSaved = next; },
      getFlownSaved: () => flownSaved,
      setFlownSaved: (next) => { flownSaved = next; },
      openProductLightbox,
      syncPlbBuyBtn,
      syncShopUI,
      updateShopStats,
      revealProductCard,
      flightSnapshotFromEl,
      isFlownRecordValidForCheckbox,
      syncFlownCheckboxesUI,
      syncFromStorage,
    };
  }

  return { createShoppingController };
});
