/* Meal single-select state machine (ensures unselecting resets label AND navUrl cleanly). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.meal = factory();
})(function () {
  function assignCandidateIds(picks, mealKey) {
    const list = Array.isArray(picks) ? picks : [];
    const prefix = String(mealKey || "meal").trim();
    const used = new Set();
    for (const pk of list) {
      const explicit = String((pk && (pk.cand_id || pk.candId || pk.id)) || "").trim();
      if (explicit) used.add(explicit);
    }
    return list.map((pk, idx) => {
      const explicit = String((pk && (pk.cand_id || pk.candId || pk.id)) || "").trim();
      if (explicit) return explicit;
      let seq = idx + 1;
      let cand = `${prefix}-c${String(seq).padStart(2, "0")}`;
      while (used.has(cand)) {
        seq += 1;
        cand = `${prefix}-c${String(seq).padStart(2, "0")}`;
      }
      used.add(cand);
      return cand;
    });
  }

  function resolveMealSelection(rows, rawChoice) {
    const list = Array.isArray(rows) ? rows : [];
    let chosenIdx = -1;
    if (typeof rawChoice === "string" && rawChoice) {
      const matches = [];
      for (let i = 0; i < list.length; i++) {
        if (list[i] && list[i].candId && list[i].candId === rawChoice) matches.push(i);
      }
      if (matches.length === 1) {
        chosenIdx = matches[0];
      } else if (matches.length > 1) {
        // Ambiguous duplicate candId in malformed legacy DOM -> refuse mis-binding to wrong pick
        chosenIdx = -1;
      }
      if (chosenIdx < 0 && /^\d+$/.test(rawChoice) && list[Number(rawChoice)]) {
        chosenIdx = Number(rawChoice);
      }
    } else if (typeof rawChoice === "number" && list[rawChoice]) {
      chosenIdx = rawChoice;
    }
    return chosenIdx >= 0 && list[chosenIdx] ? chosenIdx : -1;
  }

  function computeMealCardState(cardMeta, rows, rawChoice, showingAlts, lang) {
    const list = Array.isArray(rows) ? rows : [];
    const isEn = String(lang || (cardMeta && cardMeta.lang) || "").trim().toLowerCase().startsWith("en");
    const baseLabel = String((cardMeta && cardMeta.baseLabel) || "");
    const baseNavUrl = String((cardMeta && cardMeta.baseNavUrl) || (list[0] && list[0].pickNav) || "");
    const chosenIdx = resolveMealSelection(list, rawChoice);
    const hasChoice = chosenIdx >= 0;

    if (hasChoice) {
      const chosen = list[chosenIdx];
      const pName = String(chosen.pickName || "");
      const pNav = String(chosen.pickNav || baseNavUrl);
      const mealPrefix = baseLabel.split(" · ")[0] || baseLabel;
      const alts = Math.max(0, list.length - 1);
      return {
        hasChoice: true,
        chosenIdx,
        showingAlts: Boolean(showingAlts),
        hint: isEn ? "Picked" : "已选定",
        label: `${mealPrefix} · ${pName}`,
        compactName: `${mealPrefix} · ${pName}`,
        navUrl: pNav,
        showSwapBtn: alts > 0,
        swapText: showingAlts
          ? (isEn ? "Hide other picks" : "收起其他备选")
          : (isEn ? `Swap (${alts} more)` : `换一家（其余 ${alts} 家）`),
      };
    }

    return {
      hasChoice: false,
      chosenIdx: -1,
      showingAlts: false,
      hint: isEn ? `${list.length} Picks` : `${list.length} 选 1`,
      label: baseLabel,
      compactName: baseLabel,
      navUrl: baseNavUrl,
      showSwapBtn: false,
      swapText: "",
    };
  }

  function toggleMealChoice(mealChoices, mealKey, pickIdx, candId) {
    const next = Object.assign({}, mealChoices || {});
    const cid = String(candId || "");
    const storeVal = cid || pickIdx;
    const curVal = next[mealKey];
    const wasSame =
      curVal !== undefined &&
      curVal !== null &&
      ((cid && curVal === cid) ||
        (typeof curVal === "number" && curVal === pickIdx) ||
        String(curVal) === String(pickIdx));
    if (wasSame) {
      delete next[mealKey];
      return { mealChoices: next, selected: false };
    }
    next[mealKey] = storeVal;
    return { mealChoices: next, selected: true };
  }

  return { assignCandidateIds, resolveMealSelection, computeMealCardState, toggleMealChoice };
});
