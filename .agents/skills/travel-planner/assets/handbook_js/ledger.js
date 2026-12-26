/* Solo offline ledger: BigInt math, Web Locks serialized commits, tombstones, legacy migration & trip-pack/v1. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.ledger = factory();
})(function () {
  const DEFAULT_MINOR = {
    JPY: 1, KRW: 1, TWD: 1, VND: 1,
    CNY: 100, USD: 100, EUR: 100, GBP: 100,
    HKD: 100, SGD: 100, AUD: 100, THB: 100,
  };
  const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$/;

  function digitsOf(minorMap, cur) {
    const m = minorMap || DEFAULT_MINOR;
    return String(m[cur] || 100).length - 1;
  }

  function parseDec(str) {
    const t = String(str ?? "").replace(/[,\s\uFF0C]/g, "").trim();
    if (!/^\d+(\.\d+)?$/.test(t)) return null;
    const parts = t.split(".");
    const f = parts[1] || "";
    return { n: BigInt(parts[0] + f), s: f.length };
  }

  const pow10 = (k) => 10n ** BigInt(k);
  const divRound = (num, den) => (num * 2n + den) / (den * 2n);

  function toMinor(str, cur, minorMap) {
    const d = parseDec(str);
    if (!d) return null;
    const k = digitsOf(minorMap, cur);
    if (d.s > k) {
      const div = pow10(d.s - k);
      if (d.n % div !== 0n) return null;
      return Number(d.n / div);
    }
    return Number(d.n * pow10(k - d.s));
  }

  function convMinor(amountMinor, cur, fxStr, base, minorMap) {
    if (cur === base) return amountMinor;
    const fx = parseDec(fxStr);
    if (!fx || amountMinor <= 0) return 0;
    return Number(
      divRound(
        BigInt(amountMinor) * fx.n * pow10(digitsOf(minorMap, base)),
        pow10(fx.s + digitsOf(minorMap, cur))
      )
    );
  }

  function pctOf(amountMinor, pctStr) {
    const p = parseDec(pctStr);
    if (!p || amountMinor <= 0) return 0;
    return Number(divRound(BigInt(amountMinor) * p.n, 100n * pow10(p.s)));
  }

  function fmt(minor, cur, minorMap) {
    const k = digitsOf(minorMap, cur);
    const v = Math.abs(minor) / Math.pow(10, k);
    return (
      (minor < 0 ? "\u2212" : "") +
      cur +
      " " +
      v.toLocaleString("en-US", { minimumFractionDigits: k, maximumFractionDigits: k })
    );
  }

  function plainMajor(minor, cur, minorMap) {
    const k = digitsOf(minorMap, cur);
    return (minor / Math.pow(10, k)).toFixed(k);
  }

  function validEvent(ev, base, minorMap) {
    const m = minorMap || DEFAULT_MINOR;
    return Boolean(
      ev &&
      typeof ev === "object" &&
      ID_RE.test(String(ev.event_id || "")) &&
      (ev.kind === "expense" || ev.kind === "refund") &&
      Number.isInteger(ev.amount_minor) &&
      ev.amount_minor > 0 &&
      Object.prototype.hasOwnProperty.call(m, ev.currency) &&
      (!ev.base_currency || ev.base_currency === base) &&
      (ev.kind === "expense" || ID_RE.test(String(ev.reverses_event_id || "")))
    );
  }

  function freshState(cfg) {
    const c = cfg || {};
    return {
      schema: String(c.draftSchema || "solo-ledger-draft/v1"),
      trip_id: String(c.tripId || ""),
      base_currency: String(c.baseCurrency || "CNY"),
      events: [],
      deleted_ids: [],
    };
  }

  /**
   * Strictly inspect localStorage ledger state.
   * ONLY initializes empty when the storage key is genuinely absent (null/undefined).
   * Any existing corrupt JSON, currency mismatch, trip_id mismatch, or invalid event returns {ok: false}
   * with raw bytes preserved for backup export — callers MUST refuse writes.
   */
  function _lmsg(cfg, zh, en) {
    return String((cfg && cfg.lang) || "").trim().toLowerCase().startsWith("en") ? en : zh;
  }

  function inspectStorageState(storage, key, cfg) {
    const c = cfg || {};
    const base = String(c.baseCurrency || "CNY");
    const minorMap = c.minorUnits || DEFAULT_MINOR;
    const expectedTripId = String(c.tripId || "").trim();
    const legacyIds = Array.isArray(c.legacyTripIds) ? c.legacyTripIds.map(String) : [];

    let raw = null;
    try {
      raw = storage && storage.getItem ? storage.getItem(key) : null;
    } catch (_) {
      return {
        ok: false,
        missing: false,
        code: "storage_unreadable",
        raw: null,
        error: _lmsg(
          c,
          "本机浏览器存储无法读取，已停止写入以防覆盖旧账。",
          "Local browser storage cannot be read; ledger writes are paused to prevent data loss."
        ),
        state: freshState(c),
      };
    }

    if (raw === null || raw === undefined) {
      return { ok: true, missing: true, raw: null, state: freshState(c) };
    }

    let s;
    try {
      if (typeof raw !== "string" || !raw.trim()) throw new Error("empty");
      s = JSON.parse(raw);
    } catch (_) {
      return {
        ok: false,
        missing: false,
        code: "corrupt_json",
        raw,
        error: _lmsg(
          c,
          "本机账本存储已损坏（JSON 解析失败），已拒写以防覆盖旧账；请先点击「导出原始备份」保留现场数据。",
          "Local ledger storage is corrupt (invalid JSON). Writes paused — export a Raw Backup first."
        ),
        state: freshState(c),
      };
    }

    if (!s || typeof s !== "object" || Array.isArray(s) || !Array.isArray(s.events)) {
      return {
        ok: false,
        missing: false,
        code: "corrupt_structure",
        raw,
        error: _lmsg(
          c,
          "本机账本存储结构异常（缺少合法 events 数组），已拒写以防覆盖旧账；请先点击「导出原始备份」。",
          "Local ledger structure is invalid (missing events array). Writes paused — export a Raw Backup first."
        ),
        state: freshState(c),
      };
    }

    const storedBase = String(s.base_currency || "").trim();
    if (storedBase && storedBase !== base) {
      return {
        ok: false,
        missing: false,
        code: "currency_mismatch",
        raw,
        error: _lmsg(
          c,
          `本机存量账本本币（${storedBase}）与当前行程（${base}）不符，已拒写以防丢账；请先点击「导出原始备份」。`,
          `Stored ledger base currency (${storedBase}) does not match current trip (${base}). Writes paused — export a Raw Backup first.`
        ),
        state: freshState(c),
      };
    }

    const storedTid = String(s.trip_id || "").trim();
    if (storedTid && expectedTripId && !isAllowedTripId(storedTid, expectedTripId, legacyIds)) {
      return {
        ok: false,
        missing: false,
        code: "trip_id_mismatch",
        raw,
        error: _lmsg(
          c,
          `本机存量账本归属行程（${storedTid}）与当前行程（${expectedTripId}）不符，已拒写以防串账；请先点击「导出原始备份」。`,
          `Stored ledger trip_id (${storedTid}) does not match current trip (${expectedTripId}). Writes paused — export a Raw Backup first.`
        ),
        state: freshState(c),
      };
    }

    if (s.deleted_ids !== undefined && !Array.isArray(s.deleted_ids)) {
      return {
        ok: false,
        missing: false,
        code: "corrupt_structure",
        raw,
        error: _lmsg(
          c,
          "本机账本删除标记损坏，已拒写以防复活已撤销记录；请先点击「导出原始备份」。",
          "Stored ledger tombstones are corrupt. Writes paused — export a Raw Backup first."
        ),
        state: freshState(c),
      };
    }
    const deleted = Array.isArray(s.deleted_ids)
      ? [...new Set(s.deleted_ids.map((x) => String(x)).filter((x) => ID_RE.test(x)))]
      : [];

    const seenIds = new Set();
    for (const ev of s.events) {
      if (!validEvent(ev, base, minorMap)) {
        return {
          ok: false,
          missing: false,
          code: "corrupt_event",
          raw,
          error: _lmsg(
            c,
            "本机存量账本含异常或币种不符的记录，已拒写以防静默丢账；请先点击「导出原始备份」。",
            "Stored ledger contains a malformed or mismatched-currency entry. Writes paused — export a Raw Backup first."
          ),
          state: freshState(c),
        };
      }
      const eid = String(ev.event_id);
      if (seenIds.has(eid)) {
        return {
          ok: false,
          missing: false,
          code: "duplicate_event_id",
          raw,
          error: _lmsg(
            c,
            `本机存量账本存在重复事件 ID（${eid}），已拒写并禁止撤销以防误删多笔；请先点击「导出原始备份」。`,
            `Duplicate event_id (${eid}) detected in local ledger. Writes and undo paused — export a Raw Backup first.`
          ),
          state: freshState(c),
        };
      }
      seenIds.add(eid);
    }

    const deletedSet = new Set(deleted);
    const events = s.events.filter((ev) => !deletedSet.has(ev.event_id));
    return {
      ok: true,
      missing: false,
      raw,
      state: {
        schema: String(s.schema || c.draftSchema || "solo-ledger-draft/v1"),
        trip_id: expectedTripId || storedTid,
        base_currency: base,
        events,
        deleted_ids: deleted,
      },
    };
  }

  function loadStateFromStorage(storage, key, cfg) {
    const inspected = inspectStorageState(storage, key, cfg);
    if (inspected.ok) return inspected.state;
    const stub = freshState(cfg);
    stub._corrupt = true;
    stub._corruptCode = inspected.code;
    stub._corruptError = inspected.error;
    stub._corruptRaw = inspected.raw;
    return stub;
  }

  function refundedOfEvents(events, id) {
    return (events || [])
      .filter((e) => e.kind === "refund" && e.reverses_event_id === id)
      .reduce((a, e) => a + e.amount_minor, 0);
  }

  function canonEvent(e, base) {
    return JSON.stringify([
      e.event_id,
      e.kind,
      e.amount_minor,
      e.currency,
      e.currency === base ? "1" : String(e.fx_to_base),
      e.category,
      e.note || "",
      e.reverses_event_id || "",
    ]);
  }

  function baseOfEvent(ev, base, minorMap) {
    if (ev.currency === base) return ev.amount_minor;
    const d = parseDec(ev.fx_to_base);
    if (!d || d.n === 0n) return null;
    return convMinor(ev.amount_minor, ev.currency, ev.fx_to_base, base, minorMap);
  }

  /**
   * Apply a single atomic operation against freshly-read ledger state (runs inside Web Lock).
   * Never resurrects tombstoned events on concurrent tab mutations, and re-verifies refund caps.
   */
  function applyLedgerOp(fresh, op, cfg) {
    const c = cfg || {};
    if (!fresh || fresh._corrupt) {
      return {
        ok: false,
        blocked: true,
        code: (fresh && fresh._corruptCode) || "corrupt_state",
        error: (fresh && fresh._corruptError) || _lmsg(
          c,
          "本机账本存储异常，已停止写入；请先点击「导出原始备份」。",
          "Local ledger storage is corrupt; writes paused — export a Raw Backup first."
        ),
      };
    }
    const base = String(c.baseCurrency || "CNY");
    const minorMap = c.minorUnits || DEFAULT_MINOR;
    const seenIds = new Set();
    for (const e of fresh.events || []) {
      const eid = String((e && e.event_id) || "");
      if (seenIds.has(eid)) {
        return {
          ok: false,
          blocked: true,
          code: "duplicate_event_id",
          error: _lmsg(
            c,
            `本机存量账本存在重复事件 ID（${eid}），已拒绝操作以防误删多笔；请先点击「导出原始备份」。`,
            `Duplicate event_id (${eid}) detected in local ledger; action blocked — export a Raw Backup first.`
          ),
        };
      }
      seenIds.add(eid);
    }
    const byId = Object.fromEntries(fresh.events.map((e) => [e.event_id, e]));
    const deletedSet = new Set(fresh.deleted_ids || []);

    if (op.type === "add") {
      const ev = op.event;
      if (!validEvent(ev, base, minorMap)) {
        return { ok: false, error: _lmsg(c, "无效记账事件", "Invalid ledger entry") };
      }
      if (deletedSet.has(ev.event_id)) {
        return { ok: false, error: _lmsg(c, "该记录已被撤销，禁止重复写入", "This entry was already undone and cannot be re-added") };
      }
      if (byId[ev.event_id]) {
        return { ok: true, state: fresh, duplicate: true };
      }
      if (ev.kind === "refund") {
        const target = byId[ev.reverses_event_id];
        if (!target || target.kind !== "expense") {
          return { ok: false, error: _lmsg(c, "原支出已被其他标签页撤销或不存在，已刷新明细", "Original expense was undone in another tab or no longer exists") };
        }
        if (target.currency !== ev.currency) {
          return { ok: false, error: _lmsg(c, "退款币种与原支出不一致", "Refund currency does not match original expense") };
        }
        const remain = target.amount_minor - refundedOfEvents(fresh.events, target.event_id);
        if (ev.amount_minor > remain) {
          return {
            ok: false,
            error: _lmsg(
              c,
              `退款不能超过原支出当前剩余 ${fmt(remain, target.currency, minorMap)}（已按最新明细复核）`,
              `Refund cannot exceed remaining ${fmt(remain, target.currency, minorMap)} (re-checked against latest ledger)`
            ),
          };
        }
      }
      fresh.events.push(ev);
      return { ok: true, state: fresh, event: ev };
    }

    if (op.type === "undo") {
      const id = String(op.eventId || "");
      if (!byId[id]) {
        if (deletedSet.has(id)) {
          return { ok: true, state: fresh, alreadyDeleted: true };
        }
        return { ok: false, error: _lmsg(c, "该记录不存在或已被其他标签页撤销", "Entry does not exist or was already undone in another tab") };
      }
      if (fresh.events.some((x) => x.kind === "refund" && x.reverses_event_id === id)) {
        return { ok: false, error: _lmsg(c, "该支出已存在关联退款，无法直接撤销，请先撤销退款", "This expense has linked refunds; undo the refund(s) first") };
      }
      fresh.events = fresh.events.filter((x) => x.event_id !== id);
      deletedSet.add(id);
      fresh.deleted_ids = [...deletedSet];
      return { ok: true, state: fresh, deletedId: id };
    }

    if (op.type === "import") {
      const incoming = op.events || [];
      let added = 0, skipped = 0, conflicts = 0, invalid = 0;
      const ordered = incoming
        .filter((e) => e && e.kind === "expense")
        .concat(incoming.filter((e) => e && e.kind !== "expense"));
      for (const raw of ordered) {
        if (!validEvent(raw, base, minorMap)) {
          invalid++;
          continue;
        }
        const ev = Object.assign(
          { ts: "", note: "", category: "其他", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" },
          raw,
          { base_currency: base }
        );
        ev.fx_to_base = ev.currency === base ? "1" : String(ev.fx_to_base || "");
        const fxDec = parseDec(ev.fx_to_base);
        if (ev.currency !== base && (!fxDec || fxDec.n === 0n)) {
          invalid++;
          continue;
        }
        ev.base_amount_minor = baseOfEvent(ev, base, minorMap);
        const prior = byId[ev.event_id];
        if (prior) {
          if (canonEvent(prior, base) === canonEvent(ev, base)) skipped++;
          else conflicts++;
          continue;
        }
        if (!op.allowRestoreDeleted && deletedSet.has(ev.event_id)) {
          skipped++;
          continue;
        }
        if (ev.kind === "refund") {
          const target = byId[ev.reverses_event_id];
          if (
            !target ||
            target.kind !== "expense" ||
            target.currency !== ev.currency ||
            refundedOfEvents(fresh.events, target.event_id) + ev.amount_minor > target.amount_minor
          ) {
            invalid++;
            continue;
          }
        }
        if (op.allowRestoreDeleted) deletedSet.delete(ev.event_id);
        fresh.events.push(ev);
        byId[ev.event_id] = ev;
        added++;
      }
      fresh.deleted_ids = [...deletedSet];
      fresh.events.sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
      return { ok: true, state: fresh, stats: { added, skipped, conflicts, invalid } };
    }

    return { ok: false, error: _lmsg(c, "未知账本操作", "Unknown ledger operation") };
  }

  /**
   * Commit a ledger mutation serialized via Web Locks API when available.
   * Falls back to explicit degraded mode (with warning flag) when Web Locks is unsupported/blocked.
   */
  async function commitLedgerMutation(storage, key, cfg, op, opts) {
    const o = opts || {};
    const locks =
      o.locks !== undefined
        ? o.locks
        : typeof navigator !== "undefined" && navigator && navigator.locks
        ? navigator.locks
        : null;
    const lockName = "travel-ledger:" + key;

    const runCritical = () => {
      const inspected = inspectStorageState(storage, key, cfg);
      if (!inspected.ok) {
        const stub = freshState(cfg);
        stub._corrupt = true;
        stub._corruptCode = inspected.code;
        stub._corruptError = inspected.error;
        stub._corruptRaw = inspected.raw;
        return {
          ok: false,
          blocked: true,
          code: inspected.code,
          error: inspected.error,
          rawBackup: inspected.raw,
          state: stub,
          storageError: false,
        };
      }
      const fresh = inspected.state;
      const res = applyLedgerOp(fresh, op, cfg);
      if (!res.ok) {
        return Object.assign({}, res, { state: fresh });
      }
      try {
        const wr = storage.setItem(key, JSON.stringify(res.state));
        if (wr && typeof wr === "object" && (wr.ok === false || wr.persisted === false)) {
          throw wr.error || new Error(wr.status || "storage_write_failed");
        }
        return Object.assign({}, res, { storageError: false });
      } catch (e) {
        return {
          ok: false,
          storageError: true,
          state: loadStateFromStorage(storage, key, cfg),
          error: _lmsg(
            cfg,
            "本机浏览器存储写入失败（隐私模式或容量已满）：当前输入已保留且未保存，请点击下方「导出草稿 JSON」备份已有记录。",
            "Browser storage write failed (private mode or quota full): your input is kept unsaved; tap 'Export Ledger JSON' below to back up."
          ),
        };
      }
    };

    if (locks && typeof locks.request === "function") {
      try {
        const result = await locks.request(lockName, { mode: "exclusive" }, async () => runCritical());
        return Object.assign({}, result, { degraded: false });
      } catch (err) {
        const name = err && err.name ? String(err.name) : "";
        if (name !== "SecurityError" && name !== "NotSupportedError" && name !== "TypeError") {
          throw err;
        }
        // Web Locks blocked on file:// or restricted WebView -> explicit degraded fallback
      }
    }

    const result = runCritical();
    return Object.assign({}, result, {
      degraded: true,
      degradedReason: _lmsg(
        cfg,
        "当前离线查看器不支持 Web Locks 并发锁，已降级为单标签页安全读写；请避免同时在两个标签页编辑账本。",
        "This offline viewer does not support Web Locks; running in single-tab safe mode — avoid editing the ledger in two tabs simultaneously."
      ),
    });
  }

  /**
   * Core migration routine (caller MUST hold the ledger Web Lock via migrateLedgerKeysLocked).
   * Only migrates from explicitly recorded legacy_trip_ids (never by title guessing).
   * Refuses to overwrite corrupt or mismatched canonical storage.
   */
  function _migrateLedgerKeysUnlocked(storage, cfg) {
    if (!storage || !storage.getItem || !storage.setItem) return { migrated: false, mergedEvents: 0 };
    const c = cfg || {};
    const canonicalKey = String(c.storageKey || "");
    const canonicalFxKey = canonicalKey + ":fx";
    const legacyIds = Array.isArray(c.legacyTripIds) ? c.legacyTripIds.filter(Boolean).map(String) : [];
    if (!canonicalKey || legacyIds.length === 0) return { migrated: false, mergedEvents: 0 };

    const base = String(c.baseCurrency || "CNY");
    const canonicalCheck = inspectStorageState(storage, canonicalKey, c);
    if (!canonicalCheck.ok) {
      return {
        migrated: false,
        blocked: true,
        code: canonicalCheck.code,
        error: canonicalCheck.error,
        mergedEvents: 0,
      };
    }

    let cur = canonicalCheck.state;
    let mergedEvents = 0;
    let fxMigrated = false;

    for (const lid of legacyIds) {
      const oldKey = `travel:${lid}:solo-ledger:v1`;
      if (oldKey !== canonicalKey) {
        const oldCheck = inspectStorageState(
          storage,
          oldKey,
          Object.assign({}, c, { tripId: lid, legacyTripIds: [String(c.tripId || ""), ...legacyIds] })
        );
        if (oldCheck.ok && !oldCheck.missing && oldCheck.state.events.length > 0) {
          const res = applyLedgerOp(cur, { type: "import", events: oldCheck.state.events, allowRestoreDeleted: false }, c);
          if (res.ok && res.stats && res.stats.added > 0) {
            cur = res.state;
            mergedEvents += res.stats.added;
          }
        }
      }
      const oldFxKey = oldKey + ":fx";
      if (oldFxKey !== canonicalFxKey && !storage.getItem(canonicalFxKey)) {
        const rawFx = storage.getItem(oldFxKey);
        if (rawFx) {
          try {
            const o = JSON.parse(rawFx);
            if (o && parseDec(o.rate) && parseDec(o.rate).n > 0n) {
              storage.setItem(canonicalFxKey, JSON.stringify(o));
              fxMigrated = true;
            }
          } catch (_) {}
        }
      }
    }

    if (mergedEvents > 0) {
      cur.trip_id = String(c.tripId || cur.trip_id || "");
      try {
        storage.setItem(canonicalKey, JSON.stringify(cur));
      } catch (_) {
        return { migrated: false, mergedEvents: 0, fxMigrated };
      }
    }
    return { migrated: mergedEvents > 0 || fxMigrated, mergedEvents, fxMigrated };
  }

  async function migrateLedgerKeysLocked(storage, cfg, opts) {
    const c = cfg || {};
    const canonicalKey = String(c.storageKey || "");
    if (!canonicalKey) return { migrated: false, mergedEvents: 0, degraded: false };
    const o = opts || {};
    const locks =
      o.locks !== undefined
        ? o.locks
        : typeof navigator !== "undefined" && navigator && navigator.locks
        ? navigator.locks
        : null;
    const lockName = "travel-ledger:" + canonicalKey;
    if (locks && typeof locks.request === "function") {
      try {
        const res = await locks.request(lockName, { mode: "exclusive" }, async () =>
          _migrateLedgerKeysUnlocked(storage, c)
        );
        return Object.assign({}, res, { degraded: false });
      } catch (err) {
        const name = err && err.name ? String(err.name) : "";
        if (name !== "SecurityError" && name !== "NotSupportedError" && name !== "TypeError") throw err;
      }
    }
    return Object.assign({}, _migrateLedgerKeysUnlocked(storage, c), { degraded: true });
  }

  function migrateLedgerKeys(storage, cfg) {
    return _migrateLedgerKeysUnlocked(storage, cfg);
  }

  function isStateBlocked(state) {
    return Boolean(state && state._corrupt);
  }

  function assertStateExportable(state, cfg) {
    if (state && state._corrupt) {
      const err = new Error(
        state._corruptError ||
          _lmsg(
            cfg,
            "本机账本存储异常，已禁止常规导出；请仅使用「导出原始备份」。",
            "Local ledger storage is corrupted; standard export is blocked — use 'Raw Backup' only."
          )
      );
      err.code = state._corruptCode || "corrupt_state";
      err.blocked = true;
      throw err;
    }
    const seen = new Set();
    for (const e of Array.isArray(state && state.events) ? state.events : []) {
      const eid = String((e && e.event_id) || "");
      if (eid && seen.has(eid)) {
        const err = new Error(
          _lmsg(
            cfg,
            `本机账本存在重复事件 ID（${eid}），已禁止常规导出；请先使用「导出原始备份」。`,
            `Duplicate event ID (${eid}) detected in local ledger; standard export is blocked — use 'Raw Backup' first.`
          )
        );
        err.code = "duplicate_event_id";
        err.blocked = true;
        throw err;
      }
      if (eid) seen.add(eid);
    }
  }

  /**
   * Export clean solo-ledger-draft/v1 object (strips internal deleted_ids).
   * Refuses blocked/corrupt or duplicate-ID states so fake empty ledgers are NEVER exported.
   */
  function exportLedgerDraft(state, cfg, exportedAt) {
    assertStateExportable(state, cfg);
    const c = cfg || {};
    return {
      schema: String(c.draftSchema || "solo-ledger-draft/v1"),
      trip_id: String(c.tripId || (state && state.trip_id) || ""),
      base_currency: String(c.baseCurrency || (state && state.base_currency) || "CNY"),
      exported_at: exportedAt || new Date().toISOString(),
      events: Array.isArray(state && state.events) ? state.events.slice() : [],
    };
  }

  /**
   * Build `trip-pack/v1` home-coming bundle per ASTRA_V5_CONTRACTS §6.
   * Refuses genuinely corrupt ledger states so fake empty packs are NEVER exported.
   * When `allowOmittedLedger: true` and ledger storage is strictly unreadable (`storage_unreadable`),
   * explicitly emits `ledger: null` + `ledger_omitted_reason: "storage_unreadable"` instead of
   * misrepresenting an unreadable ledger as `events: []`.
   */
  function buildTripPack(params) {
    const p = params || {};
    const tripId = String(p.tripId || "").trim();
    const exportedAt = p.exportedAt || new Date().toISOString();
    const baseCurrency = String(p.baseCurrency || "CNY");
    const isUnreadable = Boolean(
      p.allowOmittedLedger &&
        p.ledgerState &&
        p.ledgerState._corrupt &&
        p.ledgerState._corruptCode === "storage_unreadable"
    );
    let ledger = null;
    if (!isUnreadable) {
      const exportCfg = {
        tripId,
        baseCurrency,
        draftSchema: p.draftSchema || "solo-ledger-draft/v1",
        lang: p.lang,
      };
      assertStateExportable(p.ledgerState, exportCfg);
      ledger = exportLedgerDraft(p.ledgerState, exportCfg, exportedAt);
      delete ledger.exported_at; // inner ledger follows contract §6 shape
    }

    const checkins = [];
    for (const c of Array.isArray(p.checkins) ? p.checkins : []) {
      if (!c || !c.day_id || !c.stop_id) continue;
      if (c.state !== "visited" && c.state !== "skipped") continue;
      const rec = { day_id: String(c.day_id), stop_id: String(c.stop_id), state: c.state };
      if (typeof c.visited_at === "string" && c.visited_at.trim()) {
        rec.visited_at = c.visited_at.trim();
      }
      checkins.push(rec);
    }

    const mealChoices = [];
    for (const m of Array.isArray(p.mealChoices) ? p.mealChoices : []) {
      if (!m || !m.day_id || !m.meal_id || !m.cand_id) continue;
      mealChoices.push({
        day_id: String(m.day_id),
        meal_id: String(m.meal_id),
        cand_id: String(m.cand_id),
      });
    }

    const purchases = [];
    for (const item of Array.isArray(p.purchases) ? p.purchases : []) {
      if (!item || !item.item_id) continue;
      const qty = Math.floor(Number(item.qty) || 0);
      if (qty <= 0) continue;
      purchases.push({ item_id: String(item.item_id), qty });
    }

    const flownFlightIds = [
      ...new Set(
        (Array.isArray(p.flownFlightIds) ? p.flownFlightIds : [])
          .map((x) => String(x || "").trim())
          .filter(Boolean)
      ),
    ];

    const flownFlights = [];
    const seenSnapIds = new Set();
    for (const flt of Array.isArray(p.flownFlights) ? p.flownFlights : []) {
      if (!flt || typeof flt !== "object") continue;
      const fid = String(flt.flight_id || "").trim();
      if (!fid || seenSnapIds.has(fid)) continue;
      seenSnapIds.add(fid);
      flownFlights.push({
        flight_id: fid,
        origin: String(flt.origin || "").trim().toUpperCase(),
        destination: String(flt.destination || "").trim().toUpperCase(),
        dep_date: String(flt.dep_date || "").trim(),
        flight_no: String(flt.flight_no || "").trim().toUpperCase(),
      });
      if (!flownFlightIds.includes(fid)) flownFlightIds.push(fid);
    }

    const fieldNotes = [];
    for (const fn of Array.isArray(p.fieldNotes) ? p.fieldNotes : []) {
      if (!fn || !fn.day_id || !fn.stop_id) continue;
      const txt = String(fn.note || "").trim().slice(0, 160);
      if (!txt) continue;
      fieldNotes.push({
        day_id: String(fn.day_id),
        stop_id: String(fn.stop_id),
        note: txt,
      });
    }

    const pack = {
      schema: "trip-pack/v1",
      trip_id: tripId,
      data_revision: Number.isInteger(p.dataRevision) ? p.dataRevision : 1,
      exported_at: exportedAt,
      ledger,
      checkins,
      meal_choices: mealChoices,
      purchases,
      flown_flight_ids: flownFlightIds,
      flown_flights: flownFlights,
    };
    if (fieldNotes.length) pack.field_notes = fieldNotes;
    if (isUnreadable) {
      pack.base_currency = baseCurrency;
      pack.ledger_omitted_reason = "storage_unreadable";
    }
    return pack;
  }

  function isAllowedTripId(claimedId, canonicalId, legacyTripIds) {
    const cid = String(claimedId || "").trim();
    const expected = String(canonicalId || "").trim();
    if (!cid || !expected) return true;
    if (cid === expected) return true;
    const legacies = Array.isArray(legacyTripIds) ? legacyTripIds.map(String) : [];
    return legacies.includes(cid);
  }

  return {
    DEFAULT_MINOR,
    ID_RE,
    digitsOf,
    parseDec,
    pow10,
    divRound,
    toMinor,
    convMinor,
    pctOf,
    fmt,
    plainMajor,
    validEvent,
    freshState,
    inspectStorageState,
    loadStateFromStorage,
    refundedOfEvents,
    canonEvent,
    baseOfEvent,
    applyLedgerOp,
    commitLedgerMutation,
    migrateLedgerKeys,
    migrateLedgerKeysLocked,
    exportLedgerDraft,
    buildTripPack,
    isStateBlocked,
    assertStateExportable,
    isAllowedTripId,
  };
});
