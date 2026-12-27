/* Progress lock/queue, cross-revision stop record validation & one-time legacy localStorage migration. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.progress = factory();
})(function () {
  function createProgressController(ctx) {
    const {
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
    } = ctx;

    const normEntityName = (v) =>
      v == null || typeof v === "boolean" ? "" : String(v).trim().toLowerCase().replace(/\s+/g, " ");

    function isStopRecordValidForCard(entry, cardEl) {
      if (!entry || !cardEl || typeof entry !== "object") return true;
      const recRev = Number.isInteger(entry.data_revision) ? entry.data_revision : null;
      if (recRev === null || recRev === curDataRev) return true;
      const isExplicit =
        cardEl.dataset.explicitId === "1" ||
        (cardEl.dataset.explicitId === undefined && !/^d\d+-s\d+$/.test(cardEl.dataset.stopId || ""));
      if (isExplicit) return true;
      const expectedNames = new Set(
        [normEntityName(cardEl.dataset.stopName), normEntityName(cardEl.dataset.stopLocal)].filter(Boolean)
      );
      const candNames = [
        normEntityName(entry.stop_name),
        normEntityName(entry.name),
        normEntityName(entry.local),
      ].filter(Boolean);
      return Boolean(expectedNames.size && candNames.some((n) => expectedNames.has(n)));
    }

    const progressLockName = "travel-progress:" + storageKey;
    const pendingProgressDeltas = Object.create(null);
    let progressCommitChain = Promise.resolve();

    function readEffectiveMap(secKey, fallbackMap) {
      if (tripPackMod && typeof tripPackMod.readEffectiveProgressMap === "function") {
        return tripPackMod.readEffectiveProgressMap(localStorage, secKey, pendingProgressDeltas, fallbackMap);
      }
      try {
        const parsed = JSON.parse(localStorage.getItem(secKey) || "null");
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
      } catch (_) {}
      return Object.assign({}, fallbackMap || {});
    }

    function runInProgressChain(fn) {
      const p = progressCommitChain.then(fn, fn);
      progressCommitChain = p.catch(() => {});
      return p;
    }

    function enqueueProgressMutation(secKey, fallbackGetter, mutator, onSettled) {
      const run = async () => {
        if (tripPackMod && typeof tripPackMod.mutateProgressSectionLocked === "function") {
          const res = await tripPackMod.mutateProgressSectionLocked(
            localStorage,
            progressLockName,
            secKey,
            mutator,
            {
              pendingDeltas: pendingProgressDeltas,
              fallbackMap: typeof fallbackGetter === "function" ? fallbackGetter() : {},
            }
          );
          if (typeof onSettled === "function") onSettled(res);
          renderStorageBanner();
          return res;
        }
        const cur = typeof fallbackGetter === "function" ? Object.assign({}, fallbackGetter()) : {};
        const out = mutator(cur) || {};
        const nextMap = out.map || cur;
        try {
          if (out.clearSection) localStorage.removeItem(secKey);
          else localStorage.setItem(secKey, JSON.stringify(nextMap));
        } catch (_) {}
        const fallbackRes = { ok: true, persisted: true, map: nextMap, persistErrors: [] };
        if (typeof onSettled === "function") onSettled(fallbackRes);
        renderStorageBanner();
        return fallbackRes;
      };
      return runInProgressChain(run);
    }
    window.__travelFlushProgressQueue = () => progressCommitChain;

    // One-time localStorage migration: legacy title-prefix, positional keys, AND explicit legacy_trip_ids
    function runLegacyMigrations() {
      try {
        const dstKeyForSuffix = (suf) =>
          suf === "-notes" ? fieldNotesKey : suf === "-flown" ? flownKey : storageKey + suf;
        const setItemPersisted = (k, v) => {
          try {
            const r = localStorage.setItem(k, v);
            if (r && typeof r === "object" && (r.ok === false || r.persisted === false)) return false;
            return true;
          } catch (_) {
            return false;
          }
        };
        const readMigProgress = (flagKey) => {
          const raw = localStorage.getItem(flagKey);
          if (raw === "1") return { allDone: true, done: {} };
          if (!raw) return { allDone: false, done: {} };
          try {
            const o = JSON.parse(raw);
            if (o && typeof o === "object" && o.done && typeof o.done === "object") {
              return { allDone: false, done: Object.assign({}, o.done) };
            }
          } catch (_) {}
          return { allDone: false, done: {} };
        };
        const saveMigProgress = (flagKey, doneMapObj, allSuffixes) => {
          if (allSuffixes.every((s) => doneMapObj[s])) {
            setItemPersisted(flagKey, "1");
          } else if (Object.keys(doneMapObj).length > 0) {
            setItemPersisted(flagKey, JSON.stringify({ done: doneMapObj }));
          }
        };

        const V5_BASE_SUFFIXES = ["", "-stops", "-meals", "-shop", "-theme"];
        const NOTES_FLOWN_SUFFIXES = ["-notes", "-flown"];
        const rawExactIds = [];
        if (ledgerMod && typeof ledgerMod.findMatchingLegacyTripIds === "function") {
          for (const rawLid of ledgerMod.findMatchingLegacyTripIds(localStorage, canonicalTripId, legacyTripIds)) {
            if (rawLid) rawExactIds.push(String(rawLid));
          }
        }
        for (const lid of legacyTripIds) {
          if (lid) rawExactIds.push(String(lid));
        }
        const toPubTok = (id) =>
          ledgerMod && typeof ledgerMod.safePublicTripToken === "function" ? ledgerMod.safePublicTripToken(id) : id;
        const declaredGroupOrder = new Map();
        for (let i = 0; i < legacyTripIds.length; i++) {
          const pub = toPubTok(String(legacyTripIds[i] || ""));
          if (pub && pub !== canonicalTripId && !declaredGroupOrder.has(pub)) {
            declaredGroupOrder.set(pub, i + 1);
          }
        }
        const uniqueExactIds = [...new Set(rawExactIds.filter(Boolean))];
        const orderedExactIds = uniqueExactIds.sort((a, b) => {
          const pubA = toPubTok(a);
          const pubB = toPubTok(b);
          const aPri = pubA === canonicalTripId ? 0 : declaredGroupOrder.has(pubA) ? declaredGroupOrder.get(pubA) : 1e9;
          const bPri = pubB === canonicalTripId ? 0 : declaredGroupOrder.has(pubB) ? declaredGroupOrder.get(pubB) : 1e9;
          if (aPri !== bPri) return aPri - bPri;
          if (pubA !== pubB) return pubA.localeCompare(pubB);
          const aIsPub = a === pubA ? 0 : 1;
          const bIsPub = b === pubB ? 0 : 1;
          if (aIsPub !== bIsPub) return aIsPub - bIsPub;
          return a.localeCompare(b);
        });
        const exactIdBases = orderedExactIds.map((id) => "travel-chk-" + id);
        const exactIdOldKeys = [...new Set(exactIdBases.filter(Boolean))];

        const migFlag = storageKey + "-migrated-v5";
        const v5Prog = readMigProgress(migFlag);
        if (!v5Prog.allDone) {
          const lmap = appData.legacy_key_map && typeof appData.legacy_key_map === "object" ? appData.legacy_key_map : {};
          const candidates = [...exactIdBases];
          if (lmap.old_storage_key) candidates.push(String(lmap.old_storage_key));
          if (lmap.old_title_prefix) candidates.push("travel-chk-" + String(lmap.old_title_prefix).slice(0, 24));
          if (appData.legacy_storage_key) candidates.push(String(appData.legacy_storage_key));
          const oldKeys = [...new Set(candidates.filter(Boolean))];
          const stopMap = lmap.stops && typeof lmap.stops === "object" ? lmap.stops : {};
          const mealMap = lmap.meals && typeof lmap.meals === "object" ? lmap.meals : {};
          const pickMap = lmap.meal_picks && typeof lmap.meal_picks === "object" ? lmap.meal_picks : {};
          const shopMap = lmap.shopping && typeof lmap.shopping === "object" ? lmap.shopping : {};
          const doneMap = Object.assign({}, stopMap, mealMap);

          const remapEntries = (obj, keyMap, valueMapper) => {
            const out = {};
            for (const [k, v] of Object.entries(obj)) {
              const nk = keyMap && keyMap[k] ? keyMap[k] : k;
              out[nk] = valueMapper ? valueMapper(nk, v) : v;
            }
            return out;
          };
          const mapMealPickVal = (newMealKey, val) => {
            if (typeof val === "number" || (typeof val === "string" && /^\d+$/.test(val))) {
              const cand = pickMap[`${newMealKey}:${val}`];
              if (cand) return cand;
            }
            return val;
          };
          const migrateSection = (bases, suf, keyMap, valueMapper) => {
            if (v5Prog.done[suf]) return;
            const dstKey = dstKeyForSuffix(suf);
            let ok = true;
            if (!localStorage.getItem(dstKey)) {
              for (const oldBase of bases) {
                const srcKey = oldBase + suf;
                if (srcKey === dstKey) continue;
                const raw = localStorage.getItem(srcKey);
                if (!raw) continue;
                if (suf === "-theme") {
                  if (raw === "dark" || raw === "light") {
                    ok = setItemPersisted(dstKey, raw);
                    break;
                  }
                  continue;
                }
                try {
                  const parsed = JSON.parse(raw);
                  if (!parsed || typeof parsed !== "object") continue;
                  ok = setItemPersisted(dstKey, JSON.stringify(remapEntries(parsed, keyMap, valueMapper)));
                  break;
                } catch (_) {}
              }
            }
            if (ok && keyMap && (Object.keys(keyMap).length || (suf === "-meals" && Object.keys(pickMap).length))) {
              const raw = localStorage.getItem(dstKey);
              if (raw) {
                try {
                  const parsed = JSON.parse(raw);
                  if (parsed && typeof parsed === "object") {
                    const next = remapEntries(parsed, keyMap, valueMapper);
                    if (JSON.stringify(next) !== JSON.stringify(parsed)) {
                      ok = setItemPersisted(dstKey, JSON.stringify(next));
                    }
                  }
                } catch (_) {}
              }
            }
            if (ok) v5Prog.done[suf] = 1;
          };

          migrateSection(oldKeys, "", null, null);
          migrateSection(oldKeys, "-stops", doneMap, null);
          migrateSection(oldKeys, "-meals", mealMap, mapMealPickVal);
          migrateSection(oldKeys, "-shop", shopMap, null);
          migrateSection(oldKeys, "-theme", null, null);
          saveMigProgress(migFlag, v5Prog.done, V5_BASE_SUFFIXES);
        }

        const notesFlownMigFlag = canonicalTripId
          ? "travel-chk-" + canonicalTripId + "-migrated-notes-flown-v1"
          : storageKey + "-migrated-notes-flown-v1";
        const nfProg = readMigProgress(notesFlownMigFlag);
        const isFlownRouteMatch = (fv, cb) => {
          if (!fv || !cb || typeof fv !== "object" || Array.isArray(fv)) return false;
          const depRaw = String(fv.dep_date || fv.dep_local || "").trim();
          const depDate = depRaw.length >= 10 ? depRaw.slice(0, 10) : depRaw;
          return (
            String(fv.origin || fv.dep_iata || "").trim().toUpperCase() === String(cb.dataset.flightOrigin || "").trim().toUpperCase() &&
            String(fv.destination || fv.arr_iata || "").trim().toUpperCase() === String(cb.dataset.flightDest || "").trim().toUpperCase() &&
            depDate === String(cb.dataset.flightDepDate || "").trim() &&
            String(fv.flight_no || "").trim().toUpperCase() === String(cb.dataset.flightNo || "").trim().toUpperCase()
          );
        };
        if (!nfProg.allDone) {
          const remapFlownPayload = (rawJson) => {
            try {
              const parsed = JSON.parse(rawJson);
              if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return rawJson;
              const remapped = {};
              for (const [fk, fv] of Object.entries(parsed)) {
                const targetFk = Object.prototype.hasOwnProperty.call(legacyFlightIdMap, fk)
                  ? legacyFlightIdMap[fk]
                  : fk;
                if (fv && typeof fv === "object" && !Array.isArray(fv)) {
                  if (fv.origin || fv.destination || fv.dep_date || fv.flight_no || fv.dep_iata || fv.arr_iata || fv.dep_local) {
                    const cb = document.querySelector(`input[data-flown-flight="${CSS.escape(targetFk)}"]`);
                    if (cb && !isFlownRouteMatch(fv, cb)) continue;
                  }
                  remapped[targetFk] = Object.assign({}, fv, { flight_id: targetFk });
                } else {
                  remapped[targetFk] = fv;
                }
              }
              return JSON.stringify(remapped);
            } catch (_) {
              return rawJson;
            }
          };
          for (const suf of NOTES_FLOWN_SUFFIXES) {
            if (nfProg.done[suf]) continue;
            const dstKey = dstKeyForSuffix(suf);
            let ok = true;
            if (!localStorage.getItem(dstKey)) {
              for (const oldBase of exactIdOldKeys) {
                const srcKey = oldBase + suf;
                if (srcKey === dstKey) continue;
                const oldVal = localStorage.getItem(srcKey);
                if (oldVal) {
                  const valToWrite = suf === "-flown" ? remapFlownPayload(oldVal) : oldVal;
                  ok = setItemPersisted(dstKey, valToWrite);
                  break;
                }
              }
            }
            if (ok) nfProg.done[suf] = 1;
          }
          saveMigProgress(notesFlownMigFlag, nfProg.done, NOTES_FLOWN_SUFFIXES);
        }

        const rawTokMigFlag = storageKey + "-migrated-raw-token-v1";
        const rawProg = readMigProgress(rawTokMigFlag);
        if (!rawProg.allDone && ledgerMod && typeof ledgerMod.findMatchingLegacyTripIds === "function" && canonicalTripId) {
          const rawLegacyIds = ledgerMod
            .findMatchingLegacyTripIds(localStorage, canonicalTripId, [])
            .filter(
              (rid) =>
                rid &&
                rid !== canonicalTripId &&
                !legacyTripIds.includes(rid) &&
                ledgerMod.safePublicTripToken(rid) === canonicalTripId
            );
          for (const suf of V5_BASE_SUFFIXES) {
            if (rawProg.done[suf]) continue;
            const dstKey = dstKeyForSuffix(suf);
            let ok = true;
            if (!localStorage.getItem(dstKey)) {
              for (const rawLid of rawLegacyIds) {
                const srcKey = "travel-chk-" + String(rawLid) + suf;
                if (srcKey === dstKey) continue;
                const oldVal = localStorage.getItem(srcKey);
                if (oldVal) {
                  ok = setItemPersisted(dstKey, oldVal);
                  break;
                }
              }
            }
            if (ok) rawProg.done[suf] = 1;
          }
          saveMigProgress(rawTokMigFlag, rawProg.done, V5_BASE_SUFFIXES);
        }
      } catch (_) {}

      // Migrate solo-ledger & FX keys using explicit legacy_trip_ids inside the same Web Lock (async)
      try {
        const meta = appData.solo_ledger || {};
        const tf = appData.tax_fx || {};
        const migPromise = ledgerMod.migrateLedgerKeysLocked(ledgerStorage, {
          tripId: canonicalTripId || String(meta.trip_id || ""),
          storageKey: String(meta.storage_key || ""),
          baseCurrency: String(tf.base_currency || "CNY"),
          minorUnits: meta.minor_units || ledgerMod.DEFAULT_MINOR,
          draftSchema: String(meta.draft_schema || "solo-ledger-draft/v1"),
          legacyTripIds,
        });
        if (migPromise && typeof migPromise.then === "function") {
          migPromise
            .then((migRes) => {
              if (typeof window.__travelRefreshLedgerUI === "function") window.__travelRefreshLedgerUI(migRes);
            })
            .catch(() => {});
        }
      } catch (_) {}
    }

    return {
      normEntityName,
      isStopRecordValidForCard,
      readEffectiveMap,
      runInProgressChain,
      enqueueProgressMutation,
      pendingProgressDeltas,
      progressLockName,
      runLegacyMigrations,
    };
  }

  return { createProgressController };
});
