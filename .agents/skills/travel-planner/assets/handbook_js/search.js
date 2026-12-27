/* Offline Quick Search controller (minimal whitelisted #trip-data payload + live field notes & 1-tap nav). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.search = factory();
})(function () {
  function filterSearchHits(searchIndex, query, opts) {
    const o = opts && typeof opts === "object" ? opts : {};
    const base = Array.isArray(searchIndex) ? searchIndex : [];
    const extra = Array.isArray(o.extraItems) ? o.extraItems : [];
    const combined = extra.length ? base.concat(extra) : base;
    // Collapse whitespace on both sides so queries match the whitespace-normalised index (and live notes).
    const kw = String(query || "").trim().toLowerCase().replace(/\s+/g, " ");
    const pendingOnly = Boolean(o.pendingOnly);
    const isPending = typeof o.isItemPending === "function" ? o.isItemPending : null;
    const limit = Number.isFinite(o.limit) ? o.limit : (kw ? 24 : pendingOnly ? Infinity : 12);
    const out = [];
    for (const it of combined) {
      if (!it || typeof it !== "object") continue;
      if (pendingOnly && isPending && !isPending(it)) continue;
      if (kw && !String(it.hay || "").toLowerCase().replace(/\s+/g, " ").includes(kw)) continue;
      out.push(it);
      if (out.length >= limit) break;
    }
    return out;
  }

  function initSearch(ctx) {
    let searchIndex = [];
    try {
      const td = JSON.parse(document.getElementById("trip-data")?.textContent || "{}");
      if (Array.isArray(td.search_index)) searchIndex = td.search_index;
    } catch (_) {
      searchIndex = [];
    }

    const searchInput = document.getElementById("search-input");
    const searchRes = document.getElementById("search-results");
    const filterBar = document.getElementById("search-filter-bar");
    let srFilter = "all";

    function syncFilterButtons() {
      if (!filterBar) return;
      filterBar.querySelectorAll("[data-sr-filter]").forEach((btn) => {
        const active = btn.dataset.srFilter === srFilter;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
    }

    function renderSearch(q) {
      if (!searchRes) return;
      const extraItems = typeof ctx.getDynamicSearchItems === "function" ? ctx.getDynamicSearchItems() : [];
      const hits = filterSearchHits(searchIndex, q, {
        extraItems,
        pendingOnly: srFilter === "pending",
        isItemPending: ctx.isItemPending,
      });
      if (!hits.length) {
        const emptyKey = srFilter === "pending" && !String(q || "").trim() ? "search_no_pending_hint" : "search_no_match_hint";
        searchRes.innerHTML = `<div style="padding:18px;text-align:center;color:var(--muted);font-size:13px">${ctx.esc(ctx.t(emptyKey))}</div>`;
        return;
      }
      const navLabel = ctx.t("search_nav_btn");
      const targetAttr = ctx.isMobileUA ? "" : ' target="_blank" rel="noopener"';
      searchRes.innerHTML = hits
        .map((it) => {
          const rawNav = typeof ctx.resolveNavUrl === "function" ? String(ctx.resolveNavUrl(it) || "") : "";
          const safeNav = /^https:\/\//i.test(rawNav) ? rawNav : "";
          const hrefNav = safeNav && typeof ctx.mapLinkHref === "function" ? ctx.mapLinkHref(safeNav) : safeNav;
          const focusAttr = it.focusFieldNote ? ` data-focus-note="${ctx.esc(it.focusFieldNote)}"` : "";
          const navBtn = safeNav
            ? `<a class="sr-nav-btn" href="${ctx.esc(hrefNav)}" data-web-url="${ctx.esc(safeNav)}"${targetAttr} aria-label="${ctx.esc(navLabel + ": " + (it.title || ""))}">` +
              `<svg class="ic" width="13" height="13" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-nav"/></svg><span>${ctx.esc(navLabel)}</span></a>`
            : "";
          return (
            `<div class="sr-row">` +
            `<button type="button" class="sr-item" data-jump-page="${ctx.esc(it.page)}" data-jump-card="${ctx.esc(it.target)}"${focusAttr}>` +
            `<div class="sr-top"><span class="sr-tag ${ctx.esc(it.kind)}">${ctx.esc(it.tag)}</span><strong>${ctx.esc(it.title)}</strong></div>` +
            (it.sub ? `<small>${ctx.esc(String(it.sub).slice(0, 120))}</small>` : "") +
            `</button>` +
            navBtn +
            `</div>`
          );
        })
        .join("");
    }

    function openSearch(opts) {
      if (opts && (opts.filter === "all" || opts.filter === "pending")) {
        srFilter = opts.filter;
      }
      syncFilterButtons();
      ctx.openDialog("search-modal");
      renderSearch(searchInput?.value || "");
      setTimeout(() => searchInput?.focus(), 40);
    }

    filterBar?.addEventListener("click", (e) => {
      const btn = e.target.closest && e.target.closest("[data-sr-filter]");
      if (!btn) return;
      srFilter = btn.dataset.srFilter === "pending" ? "pending" : "all";
      syncFilterButtons();
      renderSearch(searchInput?.value || "");
    });
    document.getElementById("btn-open-search")?.addEventListener("click", () => openSearch());
    searchInput?.addEventListener("input", () => renderSearch(searchInput.value));
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openSearch();
        return;
      }
      if (e.key === "Enter" || e.key === " ") {
        const hitEl = e.target.closest && e.target.closest(".hit-shape[data-leg][data-day]");
        if (hitEl) {
          e.preventDefault();
          ctx.openLegModal(hitEl.dataset.day, Number(hitEl.dataset.leg));
        }
      }
    });
    return { openSearch, renderSearch };
  }

  return { filterSearchHits, initSearch };
});
