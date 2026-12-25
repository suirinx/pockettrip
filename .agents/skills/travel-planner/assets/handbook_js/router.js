/* Deterministic hash router: fixes #day-1/#day-2 misrouting and prevents #main-content / anchor blanking. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.router = factory();
})(function () {
  /**
   * Resolve a URL hash (with or without leading `#`) into a safe page switch + optional scroll target.
   *
   * Guarantees:
   * - Never routes `#day-1` / `#day-2` to `overview`.
   * - Never asks `showPage()` to activate a non-page element like `#main-content` or `#stop-d2-3`.
   * - Always falls back to `pageIds[0]` (typically `"overview"`) for unknown hashes.
   *
   * @param {string} rawHash
   * @param {string[]} pageIds
   * @param {(elemId: string) => string | null} [findClosestPageId]
   */
  function resolveHashTarget(rawHash, pageIds, findClosestPageId) {
    const validPages = Array.isArray(pageIds) && pageIds.length ? pageIds.map(String) : ["overview"];
    const pageSet = new Set(validPages);
    const defaultPage = validPages[0];
    const clean = String(rawHash || "").replace(/^#/, "").trim();

    if (!clean) {
      return { pageId: defaultPage, scrollTargetId: null, isSkipLink: false };
    }

    // 1. Accessibility skip-link (#main-content): keep current active page, only focus/scroll!
    if (clean === "main-content") {
      return { pageId: null, scrollTargetId: "main-content", isSkipLink: true };
    }

    // 2. Exact match against real .page IDs (#overview, #day-1, #day-2, #map-view, #shopping, #prep)
    if (pageSet.has(clean)) {
      return { pageId: clean, scrollTargetId: null, isSkipLink: false };
    }

    // 3. DOM-aware lookup: locate the enclosing `.page` of any sub-anchor (#stop-d2-3, #prep-flights, etc.)
    if (typeof findClosestPageId === "function") {
      const parentPage = findClosestPageId(clean);
      if (parentPage && pageSet.has(parentPage)) {
        return { pageId: parentPage, scrollTargetId: clean, isSkipLink: false };
      }
    }

    // 4. Conventional prefixes when element isn't matched by DOM helper
    if (clean.startsWith("prep-") && pageSet.has("prep")) {
      return { pageId: "prep", scrollTargetId: clean, isSkipLink: false };
    }
    if (clean.startsWith("shop-") && pageSet.has("shopping")) {
      return { pageId: "shopping", scrollTargetId: clean, isSkipLink: false };
    }
    const dayAnchor = clean.match(/^(?:stop-d|meal-d|d)(\d+)-/);
    if (dayAnchor) {
      const cand = `day-${dayAnchor[1]}`;
      if (pageSet.has(cand)) {
        return { pageId: cand, scrollTargetId: clean, isSkipLink: false };
      }
    }

    // 5. Safe fallback to default page
    return { pageId: defaultPage, scrollTargetId: null, isSkipLink: false };
  }

  return { resolveHashTarget };
});
