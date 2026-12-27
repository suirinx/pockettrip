/* Resilient browser storage wrapper: lazy probe, 4 explicit states, in-memory overlay on write failure. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.storage = factory();
})(function () {
  function _resolveRaw(rawOrGetter) {
    try {
      const s = typeof rawOrGetter === "function" ? rawOrGetter() : rawOrGetter;
      if (!s || typeof s.getItem !== "function" || typeof s.setItem !== "function") return null;
      return s;
    } catch (_) {
      return null;
    }
  }

  function _isQuotaError(err) {
    if (!err) return false;
    const name = String(err.name || "");
    const code = Number(err.code || 0);
    return (
      name === "QuotaExceededError" ||
      name === "NS_ERROR_DOM_QUOTA_REACHED" ||
      code === 22 ||
      code === 1014 ||
      /quota/i.test(String(err.message || ""))
    );
  }

  /**
   * Wrap localStorage so:
   * 1. Accessing a restricted `window.localStorage` getter never crashes boot.
   * 2. Failed writes (QuotaExceededError / SecurityError / private file:// mode) keep latest
   *    data in memory (`dirtyKeys`) AND surface status ("saved" | "session-only" | "quota-exceeded" | "corrupt")
   *    instead of silently dropping check-ins on export.
   */
  function createSafeStorage(rawOrGetter, opts) {
    const o = opts || {};
    const onStatus = typeof o.onStatusChange === "function" ? o.onStatusChange : null;
    const raw = _resolveRaw(rawOrGetter);
    const mem = new Map();
    const dirtyKeys = new Set();
    let status = raw ? "saved" : "session-only";
    let lastError = raw ? "" : "storage_unavailable";

    function notify(nextStatus, errMsg) {
      const changed = nextStatus !== status || (errMsg && errMsg !== lastError);
      status = nextStatus;
      if (errMsg !== undefined) lastError = String(errMsg || "");
      if (changed && onStatus) {
        try { onStatus({ status, error: lastError, dirtyCount: dirtyKeys.size }); } catch (_) {}
      }
    }

    // Probe write capability non-destructively once when storage is present
    if (raw) {
      const probeKey = "__pt_probe__";
      try {
        raw.setItem(probeKey, "1");
        raw.removeItem(probeKey);
      } catch (err) {
        if (_isQuotaError(err)) notify("quota-exceeded", String(err && err.message ? err.message : "quota"));
        else notify("session-only", String(err && err.message ? err.message : "restricted"));
      }
    }

    function getItem(key) {
      const k = String(key);
      // Unpersisted dirty memory edits ALWAYS win over stale underlying storage!
      if (dirtyKeys.has(k)) {
        return mem.has(k) ? mem.get(k) : null;
      }
      if (raw) {
        try {
          const val = raw.getItem(k);
          if (val !== null && val !== undefined) {
            mem.set(k, val);
            return val;
          }
          mem.delete(k);
          return null;
        } catch (err) {
          notify("session-only", String(err && err.message ? err.message : "read_failed"));
        }
      }
      return mem.has(k) ? mem.get(k) : null;
    }

    function setItem(key, value) {
      const k = String(key);
      const v = String(value);
      mem.set(k, v);
      if (!raw) {
        dirtyKeys.add(k);
        notify("session-only", "storage_unavailable");
        return { ok: false, status, persisted: false };
      }
      try {
        raw.setItem(k, v);
        dirtyKeys.delete(k);
        if (dirtyKeys.size === 0 && status !== "corrupt") {
          notify("saved", "");
        }
        return { ok: true, status, persisted: true };
      } catch (err) {
        dirtyKeys.add(k);
        const nextSt = _isQuotaError(err) ? "quota-exceeded" : "session-only";
        notify(nextSt, String(err && err.message ? err.message : "write_failed"));
        return { ok: false, status: nextSt, persisted: false, error: err };
      }
    }

    function removeItem(key) {
      const k = String(key);
      mem.delete(k);
      if (!raw) {
        dirtyKeys.add(k);
        return { ok: false, status };
      }
      try {
        raw.removeItem(k);
        dirtyKeys.delete(k);
        return { ok: true, status };
      } catch (err) {
        dirtyKeys.add(k);
        notify("session-only", String(err && err.message ? err.message : "remove_failed"));
        return { ok: false, status, error: err };
      }
    }

    function readJson(key, fallback) {
      const rawStr = getItem(key);
      if (rawStr == null || rawStr === "") return fallback;
      try {
        const parsed = JSON.parse(rawStr);
        return parsed && typeof parsed === "object" ? parsed : fallback;
      } catch (_) {
        return fallback;
      }
    }

    function writeJson(key, obj) {
      return setItem(key, JSON.stringify(obj));
    }

    function markCorrupt(reason) {
      notify("corrupt", reason || "corrupt_storage");
    }

    /**
     * Strictly read directly from backing durable storage, NEVER shadowed by `mem` or `dirtyKeys`.
     * Used inside Web-Lock-coordinated progress commits and Trip Pack restoration so stale dirty
     * memory snapshots never hide concurrent edits from other tabs.
     */
    function readDurableRaw(key) {
      const k = String(key);
      if (!raw) {
        notify("session-only", "storage_unavailable");
        return { ok: false, value: null, status: "session-only", reason: "storage_unreadable", error: "storage_unavailable" };
      }
      try {
        const val = raw.getItem(k);
        return { ok: true, value: val === undefined ? null : val, status };
      } catch (err) {
        const msg = String(err && err.message ? err.message : "read_failed");
        notify("session-only", msg);
        return { ok: false, value: null, status: "session-only", reason: "storage_unreadable", error: msg };
      }
    }

    function writeDurableRaw(key, value) {
      const k = String(key);
      const v = String(value);
      if (!raw) {
        mem.set(k, v);
        dirtyKeys.add(k);
        notify("session-only", "storage_unavailable");
        return { ok: false, persisted: false, status: "session-only", error: "storage_unavailable" };
      }
      try {
        raw.setItem(k, v);
        mem.set(k, v);
        dirtyKeys.delete(k);
        if (dirtyKeys.size === 0 && status !== "corrupt") {
          notify("saved", "");
        }
        return { ok: true, persisted: true, status };
      } catch (err) {
        mem.set(k, v);
        dirtyKeys.add(k);
        const nextSt = _isQuotaError(err) ? "quota-exceeded" : "session-only";
        const msg = String(err && err.message ? err.message : "write_failed");
        notify(nextSt, msg);
        return { ok: false, persisted: false, status: nextSt, error: msg };
      }
    }

    function removeDurableRaw(key) {
      const k = String(key);
      mem.delete(k);
      if (!raw) {
        dirtyKeys.add(k);
        notify("session-only", "storage_unavailable");
        return { ok: false, persisted: false, status: "session-only", error: "storage_unavailable" };
      }
      try {
        raw.removeItem(k);
        dirtyKeys.delete(k);
        if (dirtyKeys.size === 0 && status !== "corrupt") {
          notify("saved", "");
        }
        return { ok: true, persisted: true, status };
      } catch (err) {
        dirtyKeys.add(k);
        const nextSt = _isQuotaError(err) ? "quota-exceeded" : "session-only";
        const msg = String(err && err.message ? err.message : "remove_failed");
        notify(nextSt, msg);
        return { ok: false, persisted: false, status: nextSt, error: msg };
      }
    }

    function listKeys() {
      const out = new Set(mem.keys());
      if (raw) {
        try {
          if (typeof raw.length === "number" && typeof raw.key === "function") {
            for (let i = 0; i < raw.length; i++) {
              const k = raw.key(i);
              if (k != null) out.add(String(k));
            }
          } else if (typeof raw._dump === "function") {
            for (const k of Object.keys(raw._dump() || {})) out.add(String(k));
          }
        } catch (_) {}
      }
      return [...out];
    }

    return {
      getItem,
      setItem,
      removeItem,
      readJson,
      writeJson,
      markCorrupt,
      readDurableRaw,
      writeDurableRaw,
      removeDurableRaw,
      listKeys,
      getStatus: () => ({ status, error: lastError, dirtyCount: dirtyKeys.size }),
      hasDirtyKeys: () => dirtyKeys.size > 0,
      isBackingAvailable: () => Boolean(raw),
    };
  }

  function _resolveRawStrict(rawOrGetter) {
    const s = typeof rawOrGetter === "function" ? rawOrGetter() : rawOrGetter;
    if (!s || typeof s.getItem !== "function" || typeof s.setItem !== "function") {
      throw new Error("storage_unavailable");
    }
    return s;
  }

  /**
   * Strict durable storage adapter for multi-tab transactional ledger commits.
   * Unlike createSafeStorage (which keeps a single-tab in-memory overlay for UI prefs/check-ins),
   * this adapter NEVER shadows backing storage with dirty keys and ALWAYS propagates read/write
   * failures so ledger.js blocks writes on unreadable storage and reconciles live durable state
   * under Web Locks instead of clobbering concurrent tabs.
   */
  function createStrictLedgerStorage(rawOrGetter, opts) {
    const o = opts || {};
    const onStatus = typeof o.onStatusChange === "function" ? o.onStatusChange : null;
    let status = "saved";
    let lastError = "";
    const notify = (nextStatus, err) => {
      status = nextStatus || "saved";
      lastError = err ? String(err && err.message ? err.message : err) : "";
      if (!onStatus) return;
      try {
        onStatus({
          status,
          error: lastError,
          dirtyCount: 0,
        });
      } catch (_) {}
    };

    function getItem(key) {
      let raw;
      try {
        raw = _resolveRawStrict(rawOrGetter);
      } catch (err) {
        notify("session-only", err);
        throw err;
      }
      try {
        return raw.getItem(String(key));
      } catch (err) {
        notify("session-only", err);
        throw err;
      }
    }

    function setItem(key, value) {
      let raw;
      try {
        raw = _resolveRawStrict(rawOrGetter);
      } catch (err) {
        notify("session-only", err);
        throw err;
      }
      try {
        raw.setItem(String(key), String(value));
        notify("saved", "");
      } catch (err) {
        const nextSt = _isQuotaError(err) ? "quota-exceeded" : "session-only";
        notify(nextSt, err);
        throw err;
      }
    }

    function removeItem(key) {
      let raw;
      try {
        raw = _resolveRawStrict(rawOrGetter);
      } catch (err) {
        notify("session-only", err);
        throw err;
      }
      try {
        if (typeof raw.removeItem === "function") raw.removeItem(String(key));
      } catch (err) {
        notify("session-only", err);
        throw err;
      }
    }

    function markCorrupt(reason) {
      notify("corrupt", reason || "corrupt_storage");
    }

    function listKeys() {
      let raw;
      try {
        raw = _resolveRawStrict(rawOrGetter);
      } catch (_) {
        return [];
      }
      const out = [];
      try {
        if (typeof raw.length === "number" && typeof raw.key === "function") {
          for (let i = 0; i < raw.length; i++) {
            const k = raw.key(i);
            if (k != null) out.push(String(k));
          }
        } else if (typeof raw._dump === "function") {
          for (const k of Object.keys(raw._dump() || {})) out.push(String(k));
        }
      } catch (_) {}
      return out;
    }

    return {
      getItem,
      setItem,
      removeItem,
      markCorrupt,
      listKeys,
      getStatus: () => ({ status, error: lastError, dirtyCount: 0 }),
      isStrictDurable: true,
    };
  }

  const _STATUS_RANK = { saved: 0, "session-only": 1, "quota-exceeded": 2, corrupt: 3 };

  /**
   * Combine independent UI and strict ledger adapter statuses without last-writer-wins hiding warnings.
   * Priority: corrupt > quota-exceeded > session-only > saved. Any unsaved dirty UI keys prevent "saved".
   */
  function combineStorageStatuses(uiInfo, ledgerInfo) {
    const ui = uiInfo && typeof uiInfo === "object" ? uiInfo : { status: "saved", error: "", dirtyCount: 0 };
    const lg = ledgerInfo && typeof ledgerInfo === "object" ? ledgerInfo : { status: "saved", error: "", dirtyCount: 0 };
    const dirtyCount = Math.max(0, Number(ui.dirtyCount || 0)) + Math.max(0, Number(lg.dirtyCount || 0));
    let uiSt = ui.status || "saved";
    if (dirtyCount > 0 && uiSt === "saved") {
      uiSt = /quota/i.test(String(ui.error || "")) ? "quota-exceeded" : "session-only";
    }
    const lgSt = lg.status || "saved";
    const uiRank = _STATUS_RANK[uiSt] || 0;
    const lgRank = _STATUS_RANK[lgSt] || 0;
    const status = lgRank > uiRank ? lgSt : uiSt;
    const error = lgRank > uiRank ? (lg.error || ui.error || "") : (ui.error || lg.error || "");
    return {
      status,
      error,
      dirtyCount,
      uiStatus: uiSt,
      ledgerStatus: lgSt,
    };
  }

  return { createSafeStorage, createStrictLedgerStorage, combineStorageStatuses };
});
