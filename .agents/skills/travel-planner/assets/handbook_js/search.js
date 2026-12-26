/* Offline Quick Search controller (minimal whitelisted #trip-data payload). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.search = factory();
})(function () {
  function filterSearchHits(searchIndex, query) {
    const list = Array.isArray(searchIndex) ? searchIndex : [];
    const kw = String(query || "").trim().toLowerCase();
    return kw ? list.filter((it) => String((it && it.hay) || "").includes(kw)).slice(0, 20) : list.slice(0, 10);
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
    function renderSearch(q) {
      if (!searchRes) return;
      const hits = filterSearchHits(searchIndex, q);
      if (!hits.length) {
        searchRes.innerHTML = `<div style="padding:18px;text-align:center;color:var(--muted);font-size:13px">${ctx.esc(ctx.t("search_no_match_hint"))}</div>`;
        return;
      }
      searchRes.innerHTML = hits
        .map(
          (it) =>
            `<button type="button" class="sr-item" data-jump-page="${ctx.esc(it.page)}" data-jump-card="${ctx.esc(it.target)}">` +
            `<div class="sr-top"><span class="sr-tag ${ctx.esc(it.kind)}">${ctx.esc(it.tag)}</span><strong>${ctx.esc(it.title)}</strong></div>` +
            (it.sub ? `<small>${ctx.esc(String(it.sub).slice(0, 120))}</small>` : "") +
            `</button>`
        )
        .join("");
    }
    function openSearch() {
      ctx.openDialog("search-modal");
      renderSearch(searchInput?.value || "");
      setTimeout(() => searchInput?.focus(), 40);
    }
    document.getElementById("btn-open-search")?.addEventListener("click", openSearch);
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
