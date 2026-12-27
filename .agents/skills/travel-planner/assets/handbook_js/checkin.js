/* Stop & meal check-in state helpers (supports v5 {state, visited_at} & legacy boolean without fabricating timestamps). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.checkin = factory();
})(function () {
  function makeEntityKey(dayId, kind, entityId) {
    const d = String(dayId || "").trim();
    const k = String(kind || "stop").trim();
    const e = String(entityId || "").trim();
    return d ? `${d}:${k}:${e}` : `${k}:${e}`;
  }

  function isDoneEntry(val) {
    if (val === true) return true;
    if (val && typeof val === "object") {
      return val.state === "visited" || val.state === "skipped";
    }
    return false;
  }

  function getDoneEntry(doneMap, compositeKey, legacyKey) {
    const m = doneMap && typeof doneMap === "object" ? doneMap : {};
    if (compositeKey && Object.prototype.hasOwnProperty.call(m, compositeKey)) {
      return m[compositeKey];
    }
    if (legacyKey && legacyKey !== compositeKey && Object.prototype.hasOwnProperty.call(m, legacyKey)) {
      return m[legacyKey];
    }
    return undefined;
  }

  function _cleanTextMeta(val) {
    if (val === null || val === undefined || typeof val === "boolean") return "";
    return String(val).trim();
  }

  function normalizeCheckinEntry(val) {
    if (val === true) {
      // Legacy boolean check-in: preserve visited state, NEVER fabricate visited_at.
      return { state: "visited" };
    }
    if (val && typeof val === "object") {
      const st = val.state === "skipped" ? "skipped" : val.state === "visited" ? "visited" : "";
      if (!st) return null;
      const out = { state: st };
      if (typeof val.visited_at === "string" && val.visited_at.trim()) {
        out.visited_at = val.visited_at.trim();
      }
      const sname = _cleanTextMeta(val.stop_name);
      if (sname) out.stop_name = sname;
      const sloc = _cleanTextMeta(val.local);
      if (sloc) out.local = sloc;
      const altName = _cleanTextMeta(val.name);
      if (altName && altName !== sname && altName !== sloc) out.name = altName;
      if (Number.isInteger(val.data_revision)) {
        out.data_revision = val.data_revision;
      }
      return out;
    }
    return null;
  }

  function getStopState(doneMap, stopKey) {
    const norm = normalizeCheckinEntry((doneMap || {})[stopKey]);
    return norm ? norm.state : null;
  }

  function clearStopState(doneMap, stopKey) {
    const next = Object.assign({}, doneMap || {});
    delete next[stopKey];
    return { doneMap: next, nowDone: false, nowSkipped: false, state: null };
  }

  function _attachCheckinMeta(entry, meta) {
    if (!meta || typeof meta !== "object") return entry;
    const sname = _cleanTextMeta(meta.stop_name);
    if (sname) entry.stop_name = sname;
    const sloc = _cleanTextMeta(meta.local);
    if (sloc) entry.local = sloc;
    const altName = _cleanTextMeta(meta.name);
    if (altName && altName !== sname && altName !== sloc) entry.name = altName;
    if (Number.isInteger(meta.data_revision)) {
      entry.data_revision = meta.data_revision;
    }
    return entry;
  }

  function toggleStopDone(doneMap, stopKey, nowIso, meta) {
    const next = Object.assign({}, doneMap || {});
    const curState = getStopState(next, stopKey);
    if (curState === "visited") {
      delete next[stopKey];
      return { doneMap: next, nowDone: false, state: null };
    }
    const entry = { state: "visited" };
    if (typeof nowIso === "string" && nowIso.trim()) {
      entry.visited_at = nowIso.trim();
    }
    _attachCheckinMeta(entry, meta);
    next[stopKey] = entry;
    return { doneMap: next, nowDone: true, state: "visited" };
  }

  function toggleStopSkipped(doneMap, stopKey, meta) {
    const next = Object.assign({}, doneMap || {});
    const curState = getStopState(next, stopKey);
    if (curState === "skipped") {
      delete next[stopKey];
      return { doneMap: next, nowSkipped: false, nowDone: false, state: null };
    }
    // Skipped state NEVER fabricates visited_at.
    next[stopKey] = _attachCheckinMeta({ state: "skipped" }, meta);
    return { doneMap: next, nowSkipped: true, nowDone: true, state: "skipped" };
  }

  function computeDoneGroupRuns(items, doneMap) {
    const runs = [];
    const arr = Array.isArray(items) ? items : [];
    let i = 0;
    let ordinal = 0;
    while (i < arr.length) {
      if (!isDoneEntry((doneMap || {})[arr[i].stopKey])) {
        i++;
        continue;
      }
      let j = i;
      while (j < arr.length && isDoneEntry((doneMap || {})[arr[j].stopKey])) j++;
      if (j - i >= 2) {
        runs.push({
          ordinal: ordinal++,
          startIndex: i,
          endIndex: j,
          items: arr.slice(i, j),
        });
      }
      i = j;
    }
    return runs;
  }

  function findNextUpItem(items, doneMap) {
    const arr = Array.isArray(items) ? items : [];
    return arr.find((it) => !isDoneEntry((doneMap || {})[it.stopKey])) || null;
  }

  return {
    makeEntityKey,
    isDoneEntry,
    getDoneEntry,
    getStopState,
    normalizeCheckinEntry,
    clearStopState,
    toggleStopDone,
    toggleStopSkipped,
    computeDoneGroupRuns,
    findNextUpItem,
  };
});
