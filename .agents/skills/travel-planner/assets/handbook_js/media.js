/* Deduplicated offline media table hydration (imgs, SVG <image>, download links). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.media = factory();
})(function () {
  const XLINK_NS = "http://www.w3.org/1999/xlink";

  function resolveMedia(mediaTable, idOrSrc) {
    if (!idOrSrc) return "";
    const s = String(idOrSrc);
    if (s.startsWith("data:") || s.startsWith("blob:") || s.startsWith("http://") || s.startsWith("https://")) {
      return s;
    }
    if (mediaTable && typeof mediaTable === "object" && Object.prototype.hasOwnProperty.call(mediaTable, s)) {
      return String(mediaTable[s] || "");
    }
    return "";
  }

  function hydrateDownloads(root, mediaTable) {
    if (!root || !root.querySelectorAll) return { hydrated: 0 };
    const table = mediaTable && typeof mediaTable === "object" ? mediaTable : {};
    let hydrated = 0;
    root.querySelectorAll("a[data-media-href]").forEach((a) => {
      if (a.dataset && a.dataset.mediaHydrated === "1") return;
      const src = resolveMedia(table, a.dataset.mediaHref);
      if (src) {
        a.setAttribute("href", src);
        if (a.dataset) a.dataset.mediaHydrated = "1";
        hydrated++;
      }
    });
    return { hydrated };
  }

  function hydrateMedia(root, mediaTable, legacyProdImgs) {
    if (!root || !root.querySelectorAll) return { hydrated: 0 };
    const table = mediaTable && typeof mediaTable === "object" ? mediaTable : {};
    const prodImgs = legacyProdImgs && typeof legacyProdImgs === "object" ? legacyProdImgs : {};
    let hydrated = 0;

    root.querySelectorAll("img[data-media-id]").forEach((img) => {
      if (img.dataset && img.dataset.mediaHydrated === "1") return;
      const src = resolveMedia(table, img.dataset.mediaId);
      if (src) {
        img.src = src;
        if (img.dataset) img.dataset.mediaHydrated = "1";
        hydrated++;
      }
    });

    root.querySelectorAll("img[data-pimg]").forEach((img) => {
      if (img.dataset && img.dataset.mediaHydrated === "1") return;
      const src = resolveMedia(table, img.dataset.pimg) || prodImgs[img.dataset.pimg] || "";
      if (src) {
        img.src = src;
        if (img.dataset) img.dataset.mediaHydrated = "1";
        hydrated++;
      }
    });

    root.querySelectorAll("image[data-media-id]").forEach((svgImg) => {
      if (svgImg.getAttribute("data-media-hydrated") === "1") return;
      const mid = svgImg.getAttribute("data-media-id");
      const src = resolveMedia(table, mid);
      if (src) {
        svgImg.setAttribute("href", src);
        try {
          svgImg.setAttributeNS(XLINK_NS, "xlink:href", src);
        } catch (_) {
          /* ignore in non-SVG DOM */
        }
        svgImg.setAttribute("data-media-hydrated", "1");
        hydrated++;
      }
    });

    hydrated += hydrateDownloads(root, table).hydrated;

    return { hydrated };
  }

  return { resolveMedia, hydrateMedia, hydrateDownloads };
});
