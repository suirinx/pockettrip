/* Trip-Pack/v1 & legacy solo-ledger-draft/v1 portable restore parser for phone/device switching. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.tripPack = factory();
})(function () {
  /**
   * Parse an imported JSON file: supports BOTH full `trip-pack/v1` (ledger + checkins + meals +
   * purchases + flown flights) AND legacy `solo-ledger-draft/v1` (events[]).
   */
  function parseImportPayload(rawText, cfg) {
    const c = cfg || {};
    const expectedTripId = String(c.tripId || "").trim();
    const legacyIds = Array.isArray(c.legacyTripIds) ? c.legacyTripIds.map(String) : [];
    const expectedBase = String(c.baseCurrency || "CNY").trim().toUpperCase();
    const isAllowed =
      typeof c.isAllowedTripId === "function"
        ? c.isAllowedTripId
        : (got, exp, leg) => !exp || !got || got === exp || (Array.isArray(leg) && leg.includes(got));

    let data;
    try {
      data = JSON.parse(String(rawText || ""));
    } catch (_) {
      return { ok: false, code: "bad_json" };
    }

    // Case 1: Full trip-pack/v1 (exported by exportTripPack)
    if (data && !Array.isArray(data) && (data.schema === "trip-pack/v1" || (data.ledger && Array.isArray(data.ledger.events)))) {
      const outerTid = typeof data.trip_id === "string" ? data.trip_id.trim() : "";
      if (!outerTid) {
        return { ok: false, code: "trip_id_mismatch", got: "", expected: expectedTripId };
      }
      if (!isAllowed(outerTid, expectedTripId, legacyIds)) {
        return { ok: false, code: "trip_id_mismatch", got: outerTid, expected: expectedTripId };
      }
      const outerBase = data.base_currency ? String(data.base_currency).trim().toUpperCase() : "";
      if (outerBase && expectedBase && outerBase !== expectedBase) {
        return { ok: false, code: "currency_mismatch", got: outerBase, expected: expectedBase };
      }
      if (data.ledger !== undefined && data.ledger !== null) {
        if (typeof data.ledger !== "object" || Array.isArray(data.ledger)) {
          return { ok: false, code: "missing_data" };
        }
        const innerTid = typeof data.ledger.trip_id === "string" ? data.ledger.trip_id.trim() : "";
        if (!innerTid || innerTid !== outerTid || !isAllowed(innerTid, expectedTripId, legacyIds)) {
          return { ok: false, code: "trip_id_mismatch", got: innerTid, expected: outerTid || expectedTripId };
        }
        const innerBase = data.ledger.base_currency ? String(data.ledger.base_currency).trim().toUpperCase() : "";
        if (innerBase && expectedBase && innerBase !== expectedBase) {
          return { ok: false, code: "currency_mismatch", got: innerBase, expected: expectedBase };
        }
        if (outerBase && innerBase && outerBase !== innerBase) {
          return { ok: false, code: "currency_mismatch", got: innerBase, expected: outerBase };
        }
        if (data.ledger.events !== undefined && !Array.isArray(data.ledger.events)) {
          return { ok: false, code: "missing_data" };
        }
      }
      const ledgerOmitted = data.ledger === null || data.ledger === undefined;
      const ledgerOmittedReason =
        ledgerOmitted && typeof data.ledger_omitted_reason === "string"
          ? data.ledger_omitted_reason.trim()
          : "";
      const ledgerEvents = !ledgerOmitted && Array.isArray(data.ledger && data.ledger.events) ? data.ledger.events : [];
      for (const secName of ["checkins", "meal_choices", "purchases", "flown_flights", "flown_flight_ids"]) {
        if (data[secName] !== undefined && data[secName] !== null && !Array.isArray(data[secName])) {
          return { ok: false, code: "malformed_progress_section", section: secName };
        }
      }
      const fieldNotesMalformed =
        data.field_notes !== undefined && data.field_notes !== null && !Array.isArray(data.field_notes);
      const checkins = Array.isArray(data.checkins) ? data.checkins : [];
      const mealChoices = Array.isArray(data.meal_choices) ? data.meal_choices : [];
      const purchases = Array.isArray(data.purchases) ? data.purchases : [];
      const flownFlights = Array.isArray(data.flown_flights) ? data.flown_flights : [];
      const flownFlightIds = Array.isArray(data.flown_flight_ids) ? data.flown_flight_ids : [];
      const fieldNotes = Array.isArray(data.field_notes) ? data.field_notes : [];
      return {
        ok: true,
        kind: "trip-pack",
        dataRevision: Number.isInteger(data.data_revision) ? data.data_revision : null,
        ledgerOmitted,
        ledgerOmittedReason,
        ledgerEvents,
        checkins,
        mealChoices,
        purchases,
        flownFlights,
        flownFlightIds,
        fieldNotes,
        fieldNotesMalformed,
      };
    }

    // Case 2: Legacy solo-ledger-draft/v1 or bare events array
    const incoming = Array.isArray(data) ? data : data && Array.isArray(data.events) ? data.events : null;
    if (!incoming) {
      return { ok: false, code: "missing_data" };
    }
    const draftTid = data && !Array.isArray(data) && data.trip_id != null ? String(data.trip_id).trim() : "";
    if (!isAllowed(draftTid, expectedTripId, legacyIds)) {
      return { ok: false, code: "trip_id_mismatch", got: draftTid, expected: expectedTripId };
    }
    const draftBase = data && !Array.isArray(data) && data.base_currency ? String(data.base_currency).trim().toUpperCase() : "";
    if (draftBase && expectedBase && draftBase !== expectedBase) {
      return { ok: false, code: "currency_mismatch", got: draftBase, expected: expectedBase };
    }
    return {
      ok: true,
      kind: "ledger-draft",
      ledgerEvents: incoming,
      checkins: [],
      mealChoices: [],
      purchases: [],
      flownFlights: [],
      flownFlightIds: [],
      fieldNotes: [],
    };
  }

  /**
   * Merge imported trip-pack check-ins into the local doneMap keyed by composite `day_id:stop:stop_id`.
   * - When `day_id` is supplied and `knownKeyLookup` is provided, requires an EXACT match (NEVER falls back to bare `stop_id`).
   * - Bare-ID fallback is allowed ONLY for legacy records omitting `day_id` when a unique target exists.
   * - Reports invalid and unresolved records explicitly.
   */
  function _cleanSnapField(v) {
    if (v === null || v === undefined || typeof v === "boolean") return "";
    return String(v).trim();
  }

  function _extractSnapshotFields(rec) {
    if (!rec || typeof rec !== "object") return { stopName: "", altName: "", localName: "" };
    const rawStopName = _cleanSnapField(rec.stop_name);
    const rawName = _cleanSnapField(rec.name);
    const localName = _cleanSnapField(rec.local);
    const stopName = rawStopName || rawName || localName;
    const altName = rawName && rawName !== stopName && rawName !== localName ? rawName : "";
    return {
      stopName,
      altName,
      localName,
    };
  }

  function mergeRestoredCheckins(currentDoneMap, checkins, knownKeyLookup, opts) {
    const next = Object.assign({}, currentDoneMap || {});
    const packRev = opts && Number.isInteger(opts.packDataRevision) ? opts.packDataRevision : null;
    let applied = 0;
    let invalid = 0;
    const unresolved = [];
    for (const rec of checkins || []) {
      if (!rec || typeof rec !== "object" || Array.isArray(rec)) {
        invalid++;
        continue;
      }
      const sid = String(rec.stop_id || "").trim();
      const did = String(rec.day_id || "").trim();
      const st = String(rec.state || "").trim().toLowerCase();
      if (!sid || (st !== "skipped" && st !== "done" && st !== "visited")) {
        invalid++;
        continue;
      }
      const composite = did ? `${did}:stop:${sid}` : sid;
      const recRev = Number.isInteger(rec.data_revision) ? rec.data_revision : packRev;
      let targetKey = composite;
      if (typeof knownKeyLookup === "function") {
        targetKey = did
          ? knownKeyLookup(composite, { rec, dataRevision: recRev })
          : knownKeyLookup(sid, { rec, dataRevision: recRev });
        if (!targetKey) {
          unresolved.push({ day_id: did, stop_id: sid, reason: did ? "missing_exact_target" : "unresolved_or_ambiguous" });
          continue;
        }
      }
      const snap = _extractSnapshotFields(rec);
      const entry = st === "skipped" ? { state: "skipped" } : { state: "visited" };
      if (st !== "skipped") {
        const visitedAt = typeof rec.visited_at === "string" ? rec.visited_at.trim() : "";
        if (visitedAt) entry.visited_at = visitedAt;
      }
      if (snap.stopName) entry.stop_name = snap.stopName;
      if (snap.altName) entry.name = snap.altName;
      if (snap.localName && snap.localName !== snap.stopName) entry.local = snap.localName;
      if (recRev !== null) entry.data_revision = recRev;
      next[targetKey] = entry;
      applied++;
    }
    return { doneMap: next, applied, invalid, unresolved };
  }

  /**
   * Merge imported trip-pack meal choices into mealChoices map.
   * Requires exact match when `day_id` is supplied; reports invalid and unresolved records.
   */
  function mergeRestoredMeals(currentMeals, mealChoices, knownMealLookup, opts) {
    const next = Object.assign({}, currentMeals || {});
    const resolveCand = opts && typeof opts.resolveMealCand === "function" ? opts.resolveMealCand : null;
    let applied = 0;
    let invalid = 0;
    const unresolved = [];
    for (const rec of mealChoices || []) {
      if (!rec || typeof rec !== "object" || Array.isArray(rec)) {
        invalid++;
        continue;
      }
      const mid = String(rec.meal_id || "").trim();
      const did = String(rec.day_id || "").trim();
      const cid = String(rec.cand_id || "").trim();
      if (!mid || !cid) {
        invalid++;
        continue;
      }
      const composite = did ? `${did}:meal:${mid}` : mid;
      let targetKey = composite;
      if (typeof knownMealLookup === "function") {
        targetKey = did ? knownMealLookup(composite, { rec }) : knownMealLookup(mid, { rec });
        if (!targetKey) {
          unresolved.push({ day_id: did, meal_id: mid, reason: did ? "missing_exact_target" : "unresolved_or_ambiguous" });
          continue;
        }
      }
      const targetCand = resolveCand ? resolveCand(targetKey, cid) : cid;
      if (resolveCand && !targetCand) {
        unresolved.push({ day_id: did, meal_id: mid, cand_id: cid, reason: "ambiguous_candidate_id" });
        continue;
      }
      next[targetKey] = targetCand;
      applied++;
    }
    return { mealChoices: next, applied, invalid, unresolved };
  }

  /**
   * Merge imported trip-pack shopping purchases into shopBought map.
   */
  function mergeRestoredPurchases(currentShop, purchases, knownItemLookup) {
    const next = Object.assign({}, currentShop || {});
    let applied = 0;
    let invalid = 0;
    const unresolved = [];
    for (const rec of purchases || []) {
      if (!rec || typeof rec !== "object" || Array.isArray(rec)) {
        invalid++;
        continue;
      }
      const iid = String(rec.item_id || "").trim();
      if (!iid) {
        invalid++;
        continue;
      }
      if (rec.qty !== undefined && rec.qty !== null) {
        const qn = Number(rec.qty);
        if (!Number.isInteger(qn) || qn < 1) {
          invalid++;
          continue;
        }
      }
      let targetId = iid;
      if (typeof knownItemLookup === "function") {
        targetId = knownItemLookup(iid);
        if (!targetId) {
          unresolved.push({ item_id: iid, reason: "missing_item" });
          continue;
        }
      }
      const qty = Number(rec.qty);
      next[targetId] = Number.isInteger(qty) && qty > 1 ? qty : true;
      applied++;
    }
    return { shopBought: next, applied, invalid, unresolved };
  }

  function _applyPendingDeltas(baseMap, sectionDeltas) {
    const out = Object.assign({}, baseMap || {});
    if (!sectionDeltas || typeof sectionDeltas !== "object") return out;
    if (sectionDeltas instanceof Map) {
      for (const [k, d] of sectionDeltas.entries()) {
        if (!d || typeof d !== "object") continue;
        if (d.op === "delete") delete out[k];
        else if (d.op === "set") out[k] = d.value;
      }
      return out;
    }
    for (const [k, d] of Object.entries(sectionDeltas)) {
      if (!d || typeof d !== "object") continue;
      if (d.op === "delete") delete out[k];
      else if (d.op === "set") out[k] = d.value;
    }
    return out;
  }

  function _readDurableMapStrict(storage, key) {
    if (!storage || !key) {
      return { ok: false, map: {}, status: "storage_unreadable", error: "storage_unavailable" };
    }
    let raw = null;
    if (typeof storage.readDurableRaw === "function") {
      const r = storage.readDurableRaw(key);
      if (!r || !r.ok) {
        return {
          ok: false,
          map: {},
          status: (r && (r.reason || r.status)) || "storage_unreadable",
          error: (r && r.error) || "storage_unreadable",
        };
      }
      raw = r.value;
    } else if (typeof storage.getItem === "function") {
      try {
        raw = storage.getItem(key);
      } catch (err) {
        return {
          ok: false,
          map: {},
          status: "storage_unreadable",
          error: String(err && err.message ? err.message : err),
        };
      }
    } else {
      return { ok: false, map: {}, status: "storage_unreadable", error: "storage_unavailable" };
    }
    if (raw === null || raw === undefined || raw === "") {
      return { ok: true, map: {} };
    }
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return { ok: true, map: Object.assign({}, parsed) };
      }
      return { ok: false, map: {}, status: "corrupt_progress_map", error: "not_an_object" };
    } catch (err) {
      return {
        ok: false,
        map: {},
        status: "corrupt_progress_map",
        error: String(err && err.message ? err.message : "bad_json"),
      };
    }
  }

  function _writeDurableMap(storage, key, obj, persistErrors) {
    if (!storage || !key) {
      persistErrors.push({ key, status: "write_failed", error: "storage_unavailable" });
      return false;
    }
    const serialized = JSON.stringify(obj);
    if (typeof storage.writeDurableRaw === "function") {
      const wr = storage.writeDurableRaw(key, serialized);
      if (!wr || !wr.ok || wr.persisted === false) {
        persistErrors.push({ key, status: (wr && wr.status) || "write_failed", error: wr && wr.error });
        return false;
      }
      return true;
    }
    if (typeof storage.setItem !== "function") {
      persistErrors.push({ key, status: "write_failed", error: "storage_unavailable" });
      return false;
    }
    try {
      const wr = storage.setItem(key, serialized);
      if (wr && typeof wr === "object" && (wr.ok === false || wr.persisted === false)) {
        persistErrors.push({ key, status: wr.status || "write_failed", error: wr.error });
        return false;
      }
      return true;
    } catch (err) {
      persistErrors.push({ key, status: "write_failed", error: String(err && err.message ? err.message : err) });
      return false;
    }
  }

  function _removeDurableMap(storage, key, persistErrors) {
    if (!storage || !key) {
      persistErrors.push({ key, status: "remove_failed", error: "storage_unavailable" });
      return false;
    }
    if (typeof storage.removeDurableRaw === "function") {
      const wr = storage.removeDurableRaw(key);
      if (!wr || !wr.ok || wr.persisted === false) {
        persistErrors.push({ key, status: (wr && wr.status) || "remove_failed", error: wr && wr.error });
        return false;
      }
      return true;
    }
    if (typeof storage.removeItem === "function") {
      try {
        const wr = storage.removeItem(key);
        if (wr && typeof wr === "object" && (wr.ok === false || wr.persisted === false)) {
          persistErrors.push({ key, status: wr.status || "remove_failed", error: wr.error });
          return false;
        }
        return true;
      } catch (err) {
        persistErrors.push({ key, status: "remove_failed", error: String(err && err.message ? err.message : err) });
        return false;
      }
    }
    return _writeDurableMap(storage, key, {}, persistErrors);
  }

  async function _withProgressLock(locks, lockName, fn) {
    if (locks && typeof locks.request === "function") {
      try {
        const res = await locks.request(lockName, { mode: "exclusive" }, async () => fn());
        return Object.assign({}, res, { degraded: false });
      } catch (err) {
        const name = err && err.name ? String(err.name) : "";
        if (name !== "SecurityError" && name !== "NotSupportedError" && name !== "TypeError") {
          throw err;
        }
      }
    }
    return Object.assign({}, fn(), { degraded: true });
  }

  /**
   * Read the authoritative effective progress map for export/inspection:
   * reads durable storage strictly (never shadowed by stale whole-map dirtyKeys) and replays
   * only this tab's unpersisted entry-level pendingDeltas on top.
   */
  function readEffectiveProgressMap(storage, key, pendingDeltas, fallbackMap) {
    const secDeltas = pendingDeltas && pendingDeltas[key];
    const dur = _readDurableMapStrict(storage, key);
    if (dur.ok) {
      return _applyPendingDeltas(dur.map, secDeltas);
    }
    return _applyPendingDeltas(fallbackMap || {}, secDeltas);
  }

  /**
   * Apply a single-section entry-level progress mutation under the SAME per-trip exclusive Web Lock
   * used by Trip Pack restoration so ordinary edits NEVER clobber concurrent tabs or restored records.
   *
   * `mutator(liveMap)` returns `{ map, entryDeltas?, clearSection? }`.
   */
  async function mutateProgressSectionLocked(storage, lockName, sectionKey, mutator, opts) {
    const o = opts || {};
    const pendingDeltas = o.pendingDeltas || null;
    const fallbackMap = o.fallbackMap || {};
    const locks =
      o.locks !== undefined
        ? o.locks
        : typeof navigator !== "undefined" && navigator && navigator.locks
        ? navigator.locks
        : null;

    return _withProgressLock(locks, String(lockName || "travel-progress:default"), () => {
      const persistErrors = [];
      const dur = _readDurableMapStrict(storage, sectionKey);
      const secPending = pendingDeltas && pendingDeltas[sectionKey];
      const baseMap = dur.ok ? _applyPendingDeltas(dur.map, secPending) : _applyPendingDeltas(fallbackMap, secPending);
      const outcome = typeof mutator === "function" ? mutator(Object.assign({}, baseMap)) || {} : {};
      const nextMap = outcome.map && typeof outcome.map === "object" ? outcome.map : baseMap;
      const entryDeltas = outcome.entryDeltas && typeof outcome.entryDeltas === "object" ? outcome.entryDeltas : null;
      const clearSection = Boolean(outcome.clearSection);

      const recordPending = () => {
        if (!pendingDeltas) return;
        if (clearSection) {
          delete pendingDeltas[sectionKey];
          return;
        }
        if (entryDeltas) {
          if (!pendingDeltas[sectionKey]) pendingDeltas[sectionKey] = Object.create(null);
          for (const [ek, delta] of Object.entries(entryDeltas)) {
            pendingDeltas[sectionKey][ek] = delta;
          }
        }
      };

      if (!dur.ok) {
        recordPending();
        persistErrors.push({ key: sectionKey, status: dur.status || "storage_unreadable", error: dur.error });
        return {
          ok: false,
          persisted: false,
          map: nextMap,
          persistErrors,
          result: outcome.result,
        };
      }

      const wrote = clearSection
        ? _removeDurableMap(storage, sectionKey, persistErrors)
        : _writeDurableMap(storage, sectionKey, nextMap, persistErrors);
      if (wrote) {
        if (pendingDeltas) delete pendingDeltas[sectionKey];
        return {
          ok: true,
          persisted: true,
          map: nextMap,
          persistErrors: [],
          result: outcome.result,
        };
      }
      recordPending();
      return {
        ok: false,
        persisted: false,
        map: nextMap,
        persistErrors,
        result: outcome.result,
      };
    });
  }

  /**
   * Commit trip-pack progress restoration under coordinated exclusive locking (Web Locks when available).
   * - Reads durable storage STRICTLY (never shadowed by stale dirty whole-map caches) inside the lock.
   * - Replays this tab's entry-level pendingDeltas before merging imported records so neither Tab B's
   *   durable writes nor Tab A's quota-deferred entry edits are ever lost.
   * - Blocks persistence whenever the durable read cannot be trusted (unreadable or corrupt).
   * - Skips writing sections whose imported array is absent/empty.
   * - Returns exact applied, invalid, and unresolved counts across all 4 sections.
   */
  async function commitProgressRestoreLocked(storage, keys, parsed, opts) {
    const k = keys || {};
    const p = parsed || {};
    const o = opts || {};
    const cur = o.currentMaps || {};
    const pendingDeltas = o.pendingDeltas || null;
    const locks =
      o.locks !== undefined
        ? o.locks
        : typeof navigator !== "undefined" && navigator && navigator.locks
        ? navigator.locks
        : null;
    const lockName = String(k.lockName || "travel-progress:default");

    const runCritical = () => {
      const persistErrors = [];

      const loadSection = (secKey, fallbackObj, hasIncoming) => {
        const dur = _readDurableMapStrict(storage, secKey);
        const secPending = pendingDeltas && pendingDeltas[secKey];
        if (!dur.ok) {
          if (hasIncoming) {
            persistErrors.push({ key: secKey, status: dur.status || "storage_unreadable", error: dur.error });
          }
          return {
            canPersist: false,
            map: _applyPendingDeltas(fallbackObj || {}, secPending),
          };
        }
        return {
          canPersist: true,
          map: _applyPendingDeltas(dur.map, secPending),
        };
      };

      const hasInCheckins = Array.isArray(p.checkins) && p.checkins.length > 0;
      const doneSec = loadSection(k.doneKey, cur.doneStops, hasInCheckins);
      let liveDone = doneSec.map;
      let ckApplied = 0, ckInvalid = 0;
      let ckUnresolved = [];
      if (hasInCheckins) {
        const ckRes = mergeRestoredCheckins(liveDone, p.checkins, o.resolveStopKey, {
          packDataRevision: Number.isInteger(p.dataRevision) ? p.dataRevision : null,
        });
        ckApplied = ckRes.applied;
        ckInvalid = ckRes.invalid;
        ckUnresolved = ckRes.unresolved;
        if (ckApplied > 0) {
          liveDone = ckRes.doneMap;
          if (doneSec.canPersist) {
            if (_writeDurableMap(storage, k.doneKey, liveDone, persistErrors) && pendingDeltas) {
              delete pendingDeltas[k.doneKey];
            }
          }
        }
      }

      const hasInMeals = Array.isArray(p.mealChoices) && p.mealChoices.length > 0;
      const mealSec = loadSection(k.mealChoiceKey, cur.mealChoices, hasInMeals);
      let liveMeals = mealSec.map;
      let mlApplied = 0, mlInvalid = 0;
      let mlUnresolved = [];
      if (hasInMeals) {
        const mlRes = mergeRestoredMeals(liveMeals, p.mealChoices, o.resolveMealKey, {
          resolveMealCand: o.resolveMealCand,
        });
        mlApplied = mlRes.applied;
        mlInvalid = mlRes.invalid;
        mlUnresolved = mlRes.unresolved;
        if (mlApplied > 0) {
          liveMeals = mlRes.mealChoices;
          if (mealSec.canPersist) {
            if (_writeDurableMap(storage, k.mealChoiceKey, liveMeals, persistErrors) && pendingDeltas) {
              delete pendingDeltas[k.mealChoiceKey];
            }
          }
        }
      }

      const hasInShop = Array.isArray(p.purchases) && p.purchases.length > 0;
      const shopSec = loadSection(k.shopKey, cur.shopSaved, hasInShop);
      let liveShop = shopSec.map;
      let shApplied = 0, shInvalid = 0;
      let shUnresolved = [];
      if (hasInShop) {
        const shRes = mergeRestoredPurchases(liveShop, p.purchases, o.resolveItemKey);
        shApplied = shRes.applied;
        shInvalid = shRes.invalid;
        shUnresolved = shRes.unresolved;
        if (shApplied > 0) {
          liveShop = shRes.shopBought;
          if (shopSec.canPersist) {
            if (_writeDurableMap(storage, k.shopKey, liveShop, persistErrors) && pendingDeltas) {
              delete pendingDeltas[k.shopKey];
            }
          }
        }
      }

      const inFlights = Array.isArray(p.flownFlights) ? p.flownFlights : [];
      const inFlightIds = Array.isArray(p.flownFlightIds) ? p.flownFlightIds : [];
      const hasInFlown = inFlights.length > 0 || inFlightIds.length > 0;
      const flownSec = loadSection(k.flownKey, cur.flownSaved, hasInFlown);
      let liveFlown = flownSec.map;
      let flApplied = 0, flInvalid = 0;
      const flUnresolved = [];
      if (hasInFlown) {
        const nextFlown = Object.assign({}, liveFlown);
        const packRev = Number.isInteger(p.dataRevision) ? p.dataRevision : null;
        const invokeFlightResolver = (fid, ctx) => {
          if (typeof o.resolveFlightKey !== "function") return { ok: true, target: fid, reason: "", snapshot: null };
          const res = o.resolveFlightKey(fid, ctx);
          if (typeof res === "string") return { ok: Boolean(res), target: res, reason: res ? "" : "missing_flight", snapshot: null };
          if (res && typeof res === "object") {
            return {
              ok: Boolean(res.ok && res.target),
              target: String(res.target || ""),
              reason: String(res.reason || "missing_flight"),
              snapshot: res.snapshot && typeof res.snapshot === "object" ? res.snapshot : null,
            };
          }
          return { ok: false, target: "", reason: "missing_flight", snapshot: null };
        };
        const normFlightSnap = (f) => {
          const depRaw = String(f.dep_date || f.dep_local || "").trim();
          const depDate = depRaw.length >= 10 ? depRaw.slice(0, 10) : depRaw;
          return {
            origin: String(f.origin || f.dep_iata || "").trim().toUpperCase(),
            destination: String(f.destination || f.arr_iata || "").trim().toUpperCase(),
            dep_date: depDate,
            flight_no: String(f.flight_no || "").trim().toUpperCase(),
          };
        };
        const _hasFlightRoute = (v) =>
          Boolean(
            v &&
              typeof v === "object" &&
              !Array.isArray(v) &&
              (v.origin || v.destination || v.dep_date || v.flight_no || v.dep_iata || v.arr_iata || v.dep_local)
          );
        const _FLIGHT_SNAP_FIELDS = ["origin", "destination", "dep_date", "flight_no"];
        // Compare field by field: a field missing on either side is compatible; only two non-empty
        // different values for the same field are a genuine route contradiction.
        const _flightSnapRelation = (existingObj, incomingObj) => {
          const ex = normFlightSnap(existingObj);
          const inc = normFlightSnap(incomingObj);
          let incomingAddsField = false;
          for (const key of _FLIGHT_SNAP_FIELDS) {
            if (ex[key] && inc[key] && ex[key] !== inc[key]) return "conflict";
            if (!ex[key] && inc[key]) incomingAddsField = true;
          }
          return incomingAddsField ? "extends" : "same";
        };
        const _isPlainFlownObject = (v) => Boolean(v) && typeof v === "object" && !Array.isArray(v);
        let flConfirmApplied = 0;
        const applyFlightEntry = (targetFid, diagFid, incomingObj) => {
          const existingFlown = nextFlown[targetFid];
          const hasExistingRoute = _hasFlightRoute(existingFlown);
          const hasIncomingRoute = _hasFlightRoute(incomingObj);
          if (hasExistingRoute) {
            if (hasIncomingRoute) {
              const relation = _flightSnapRelation(existingFlown, incomingObj);
              if (relation === "conflict") {
                flUnresolved.push({ flight_id: diagFid, reason: "flight_snapshot_mismatch" });
                rejectedSnapshotTargets.add(targetFid);
                return false;
              }
              if (relation === "extends") {
                // Compatible but incomplete local record: merge the missing route fields.
                // If the local record lacked both (origin+destination) and flight_no, completing it is a real confirmation.
                const exNorm = normFlightSnap(existingFlown);
                const inNorm = normFlightSnap(incomingObj);
                const existingComplete = Boolean(exNorm.origin && exNorm.destination && exNorm.dep_date && exNorm.flight_no);
                const merged = Object.assign({}, incomingObj, existingFlown, { flight_id: targetFid });
                for (const key of _FLIGHT_SNAP_FIELDS) merged[key] = exNorm[key] || inNorm[key];
                nextFlown[targetFid] = merged;
                flApplied++;
                if (!existingComplete) flConfirmApplied++;
              }
            }
            coveredSnapshotTargets.add(targetFid);
            return true;
          }
          if (existingFlown === true || _isPlainFlownObject(existingFlown)) {
            // Valid unbound confirmation: binding a route snapshot is best-effort enrichment.
            if (hasIncomingRoute) {
              nextFlown[targetFid] = Object.assign({}, incomingObj, { flight_id: targetFid });
              flApplied++;
            }
            coveredSnapshotTargets.add(targetFid);
            return true;
          }
          // Missing, or a legacy value the checkbox cannot read ("1", 1, arrays, ...): apply the import
          // as a real confirmation (HEAD c3c42d9 overwrote such values with the imported entry).
          nextFlown[targetFid] = hasIncomingRoute ? Object.assign({}, incomingObj, { flight_id: targetFid }) : true;
          flApplied++;
          flConfirmApplied++;
          coveredSnapshotTargets.add(targetFid);
          return true;
        };

        const rejectedSnapshotFids = new Set();
        const rejectedSnapshotTargets = new Set();
        const coveredSnapshotTargets = new Set();
        const acceptedSnapByTarget = new Map();
        const stagedFlown = new Map();
        for (const f of inFlights) {
          const rawFid = f && typeof f === "object" && !Array.isArray(f) ? String(f.flight_id || f.id || "").trim() : "";
          if (!rawFid) {
            flInvalid++;
            continue;
          }
          const fid = rawFid;
          const snap = normFlightSnap(f);
          const resolved = invokeFlightResolver(fid, {
            snapshot: snap,
            rawSnapshot: f,
            packRevision: packRev,
            hasSnapshot: true,
          });
          if (!resolved.ok || !resolved.target) {
            rejectedSnapshotFids.add(fid);
            if (resolved.target) rejectedSnapshotTargets.add(resolved.target);
            flUnresolved.push({ flight_id: fid, reason: resolved.reason || "missing_flight" });
            continue;
          }
          const targetFid = resolved.target;
          const snapSig = JSON.stringify(snap);
          if (acceptedSnapByTarget.has(targetFid) && acceptedSnapByTarget.get(targetFid) !== snapSig) {
            flInvalid++;
            stagedFlown.delete(targetFid);
            rejectedSnapshotFids.add(fid);
            rejectedSnapshotTargets.add(targetFid);
            continue;
          }
          acceptedSnapByTarget.set(targetFid, snapSig);
          stagedFlown.set(targetFid, { diagFid: fid, val: Object.assign({}, f, snap, { flight_id: targetFid }) });
        }
        for (const [targetFid, staged] of stagedFlown.entries()) {
          if (rejectedSnapshotTargets.has(targetFid)) continue;
          applyFlightEntry(targetFid, staged.diagFid, staged.val);
        }
        for (const rawFid of inFlightIds) {
          const fid = typeof rawFid === "string" ? rawFid.trim() : "";
          if (!fid) {
            flInvalid++;
            continue;
          }
          if (rejectedSnapshotFids.has(fid)) continue;
          const resolved = invokeFlightResolver(fid, {
            snapshot: null,
            packRevision: packRev,
            hasSnapshot: false,
          });
          if (resolved.target && (coveredSnapshotTargets.has(resolved.target) || rejectedSnapshotTargets.has(resolved.target))) {
            continue;
          }
          if (!resolved.ok || !resolved.target) {
            flUnresolved.push({ flight_id: fid, reason: resolved.reason || "missing_flight" });
            continue;
          }
          applyFlightEntry(resolved.target, fid, resolved.snapshot || null);
        }
        if (flApplied > 0) {
          if (flownSec.canPersist) {
            // Route-binding enrichment of already-valid confirmations is best-effort: if storage is full,
            // keep the previous (still valid) records instead of turning a repeat import into an error.
            const flWriteErrors = [];
            if (_writeDurableMap(storage, k.flownKey, nextFlown, flWriteErrors)) {
              liveFlown = nextFlown;
              if (pendingDeltas) delete pendingDeltas[k.flownKey];
            } else if (flConfirmApplied > 0) {
              liveFlown = nextFlown;
              for (const e of flWriteErrors) persistErrors.push(e);
            } else {
              flApplied = 0;
            }
          } else {
            liveFlown = nextFlown;
          }
        }
      }

      const hasInNotes = Array.isArray(p.fieldNotes) && p.fieldNotes.length > 0 && Boolean(k.fieldNotesKey);
      const notesSec = k.fieldNotesKey
        ? loadSection(k.fieldNotesKey, cur.fieldNotesSaved, hasInNotes)
        : { map: Object.assign({}, cur.fieldNotesSaved || {}), canPersist: false };
      let liveNotes = notesSec.map;
      let fnApplied = 0, fnInvalid = p.fieldNotesMalformed ? 1 : 0;
      const fnUnresolved = [];
      if (hasInNotes) {
        const nextNotes = Object.assign({}, liveNotes);
        const packRev = Number.isInteger(p.dataRevision) ? p.dataRevision : null;
        for (const rec of p.fieldNotes) {
          if (!rec || typeof rec !== "object" || Array.isArray(rec)) {
            fnInvalid++;
            continue;
          }
          if (typeof rec.note !== "string") {
            fnInvalid++;
            continue;
          }
          const did = String(rec.day_id || "").trim();
          const sid = String(rec.stop_id || "").trim();
          const noteTxt = rec.note.trim();
          if (!sid || !noteTxt) {
            fnInvalid++;
            continue;
          }
          const composite = did ? `${did}:stop:${sid}` : sid;
          const recRev = Number.isInteger(rec.data_revision) ? rec.data_revision : packRev;
          let targetKey = composite;
          if (typeof o.resolveStopKey === "function") {
            targetKey = did
              ? o.resolveStopKey(composite, { rec, dataRevision: recRev })
              : o.resolveStopKey(sid, { rec, dataRevision: recRev });
            if (!targetKey) {
              fnUnresolved.push({ day_id: did, stop_id: sid, reason: did ? "missing_exact_target" : "unresolved_or_ambiguous" });
              continue;
            }
          }
          const snap = _extractSnapshotFields(rec);
          if (snap.stopName || snap.altName || snap.localName || recRev !== null) {
            const stored = { note: noteTxt };
            if (snap.stopName) stored.stop_name = snap.stopName;
            if (snap.altName) stored.name = snap.altName;
            if (snap.localName && snap.localName !== snap.stopName) stored.local = snap.localName;
            if (recRev !== null) stored.data_revision = recRev;
            nextNotes[targetKey] = stored;
          } else {
            nextNotes[targetKey] = noteTxt;
          }
          fnApplied++;
        }
        if (fnApplied > 0) {
          liveNotes = nextNotes;
          if (notesSec.canPersist) {
            if (_writeDurableMap(storage, k.fieldNotesKey, liveNotes, persistErrors) && pendingDeltas) {
              delete pendingDeltas[k.fieldNotesKey];
            }
          }
        }
      }

      const invalidTotal = ckInvalid + mlInvalid + shInvalid + flInvalid + fnInvalid;
      const unresolvedTotal = ckUnresolved.length + mlUnresolved.length + shUnresolved.length + flUnresolved.length + fnUnresolved.length;
      return {
        ok: persistErrors.length === 0,
        persisted: persistErrors.length === 0,
        persistErrors,
        doneMap: liveDone,
        mealChoices: liveMeals,
        shopBought: liveShop,
        flownSaved: liveFlown,
        fieldNotesSaved: liveNotes,
        applied: {
          checkins: ckApplied,
          meals: mlApplied,
          purchases: shApplied,
          flown: flApplied,
          fieldNotes: fnApplied,
        },
        invalid: {
          checkins: ckInvalid,
          meals: mlInvalid,
          purchases: shInvalid,
          flown: flInvalid,
          fieldNotes: fnInvalid,
          total: invalidTotal,
        },
        unresolved: {
          checkins: ckUnresolved,
          meals: mlUnresolved,
          purchases: shUnresolved,
          flown: flUnresolved,
          fieldNotes: fnUnresolved,
          total: unresolvedTotal,
        },
      };
    };

    return _withProgressLock(locks, lockName, runCritical);
  }

  return {
    parseImportPayload,
    mergeRestoredCheckins,
    mergeRestoredMeals,
    mergeRestoredPurchases,
    readEffectiveProgressMap,
    mutateProgressSectionLocked,
    commitProgressRestoreLocked,
  };
});
