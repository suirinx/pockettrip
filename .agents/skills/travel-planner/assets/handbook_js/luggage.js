/* Carry-on luggage weight calculator (integer grams, unknown weights never report a fake safe margin). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.luggage = factory();
})(function () {
  function normalizeQty(val) {
    if (val === true) return 1;
    if (typeof val === "number" && Number.isFinite(val) && val > 0) return Math.floor(val);
    if (typeof val === "string" && /^\d+$/.test(val.trim())) return Math.max(0, parseInt(val.trim(), 10));
    return 0;
  }

  function formatGrams(g) {
    const n = Math.round(Number(g) || 0);
    const abs = Math.abs(n);
    const sign = n < 0 ? "-" : "";
    if (abs >= 1000) return `${sign}${(abs / 1000).toFixed(2).replace(/\.?0+$/, "")} kg`;
    return `${sign}${abs} g`;
  }

  /**
   * @param {Array<{pid:string, name:string, weight_g:number|null}>} items
   * @param {Record<string, boolean|number>} purchases
   * @param {{cabinLimitKg?:number|null, baseBagG?:number}} opts
   */
  function computeCarryOnState(items, purchases, opts) {
    const list = Array.isArray(items) ? items : [];
    const bought = purchases && typeof purchases === "object" ? purchases : {};
    const o = opts || {};
    const baseBagG = Math.max(0, Math.round(Number(o.baseBagG) || 0));
    const limitKg = Number(o.cabinLimitKg);
    const limitG = Number.isFinite(limitKg) && limitKg > 0 ? Math.round(limitKg * 1000) : null;

    let knownItemsG = 0;
    let unknownCount = 0;
    let boughtUnits = 0;
    const weightedBought = [];

    for (const it of list) {
      if (!it || !it.pid) continue;
      const qty = normalizeQty(bought[it.pid]);
      if (qty <= 0) continue;
      boughtUnits += qty;
      const wg = it.weight_g;
      if (Number.isInteger(wg) && wg > 0) {
        const sub = wg * qty;
        knownItemsG += sub;
        weightedBought.push({ pid: it.pid, name: it.name || it.pid, weight_g: wg, qty, total_g: sub });
      } else {
        unknownCount += qty;
      }
    }

    weightedBought.sort((a, b) => b.total_g - a.total_g || b.weight_g - a.weight_g);

    const totalKnownG = baseBagG + knownItemsG;
    const overweightG = limitG !== null && totalKnownG > limitG ? totalKnownG - limitG : 0;
    // CRITICAL CONTRACT §4: When unknownCount > 0, NEVER report a safe remaining margin!
    const remainingG = limitG !== null && unknownCount === 0 ? limitG - totalKnownG : null;
    const isOverweight = overweightG > 0;
    const status =
      limitG === null
        ? "no-limit"
        : isOverweight
        ? "over"
        : unknownCount > 0
        ? "unknown"
        : remainingG <= 500
        ? "tight"
        : "ok";

    return {
      baseBagG,
      knownItemsG,
      totalKnownG,
      limitG,
      limitKg: limitG !== null ? limitG / 1000 : null,
      unknownCount,
      boughtUnits,
      remainingG,
      overweightG,
      isOverweight,
      status,
      heaviest: weightedBought[0] || null,
      weightedBought,
    };
  }

  return { normalizeQty, formatGrams, computeCarryOnState };
});
