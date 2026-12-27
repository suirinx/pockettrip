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

  const _GENERATED_TRP_HEX_RE = /^(?:trp_[0-9a-f]{8,12}|t-[0-9a-f]{10})$/;
  const _SAFE_INTERNAL_ID_RE =
    /^(?:trp_[a-z0-9][a-z0-9_-]{3,27}|t-[0-9a-f]{10}|d\d{1,3}(?:-(?:s|m|l|b)\d{1,3}(?:__s\d{1,3})?)?|(?:bk|flt|stay|chk|leg|stop|meal|shop|opt|day|trip|ent)[-_](?:[a-z][a-z0-9_-]{0,20}|\d{1,4}))$/;
  const _LONG_DIGITS_RE = /\d{5,}/;
  const _AIRLINE_TICKET_RE = /\b\d{3}-\d{8,12}\b/;
  const _SENSITIVE_ID_RE =
    /(?:pnr|passport|etkt|eticket|locator|voucher|secret|token|auth|passwd|ticket|tkt|conf(?:irm)?|order|resv|booking[-_]?(?:ref|code|no|id)|(?:^|[-_])(?:ord|ref|code|num|no)(?:$|[-_\d]))/i;
  const _OPAQUE_TRIP_TOKEN_RE = /^trip-(?=[0-9a-f]*[a-f])[0-9a-f]{8}(?:[0-9a-f]{4})?$/;
  // Exact Python str.strip() Unicode whitespace set (includes \x1c-\x1f, \x85; excludes \ufeff BOM)
  const _PY_STRIP_RE =
    /^[\t-\r \x1c-\x1f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\t-\r \x1c-\x1f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g;
  function _pyStrip(val) {
    return String(val || "").replace(_PY_STRIP_RE, "");
  }

  const _SHA256_K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ];

  function _utf8Bytes(str) {
    if (typeof TextEncoder !== "undefined") return Array.from(new TextEncoder().encode(str));
    const out = [];
    for (let i = 0; i < str.length; i++) {
      let c = str.charCodeAt(i);
      if (c < 0x80) out.push(c);
      else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
      else if (c >= 0xd800 && c <= 0xdbff && i + 1 < str.length) {
        const c2 = str.charCodeAt(++i);
        const cp = 0x10000 + (((c & 0x3ff) << 10) | (c2 & 0x3ff));
        out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
      } else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
    }
    return out;
  }

  function _sha256Hex(str) {
    const bytes = _utf8Bytes(String(str || ""));
    const bitLen = bytes.length * 8;
    bytes.push(0x80);
    while ((bytes.length % 64) !== 56) bytes.push(0);
    const hi = Math.floor(bitLen / 0x100000000);
    const lo = bitLen >>> 0;
    bytes.push((hi >>> 24) & 255, (hi >>> 16) & 255, (hi >>> 8) & 255, hi & 255);
    bytes.push((lo >>> 24) & 255, (lo >>> 16) & 255, (lo >>> 8) & 255, lo & 255);
    let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
    let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
    const w = new Int32Array(64);
    for (let off = 0; off < bytes.length; off += 64) {
      for (let i = 0; i < 16; i++) {
        w[i] = (bytes[off + i * 4] << 24) | (bytes[off + i * 4 + 1] << 16) | (bytes[off + i * 4 + 2] << 8) | bytes[off + i * 4 + 3];
      }
      for (let i = 16; i < 64; i++) {
        const s0 = ((w[i - 15] >>> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >>> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >>> 3);
        const s1 = ((w[i - 2] >>> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >>> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
      for (let i = 0; i < 64; i++) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const ch = (e & f) ^ (~e & g);
        const t1 = (h + S1 + ch + _SHA256_K[i] + w[i]) | 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const maj = (a & b) ^ (a & c) ^ (b & c);
        const t2 = (S0 + maj) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0;
        d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h0 = (h0 + a) | 0; h1 = (h1 + b) | 0; h2 = (h2 + c) | 0; h3 = (h3 + d) | 0;
      h4 = (h4 + e) | 0; h5 = (h5 + f) | 0; h6 = (h6 + g) | 0; h7 = (h7 + h) | 0;
    }
    return [h0, h1, h2, h3, h4, h5, h6, h7].map((v) => (v >>> 0).toString(16).padStart(8, "0")).join("");
  }

  /** Bit-exact JS parity with Python stop_policy.safe_public_trip_token(). */
  function safePublicTripToken(rawTripId, fallbackSeed) {
    const tid = _pyStrip(rawTripId);
    if (!tid) {
      return "trip-" + _sha256Hex(String(fallbackSeed || "trip|")).slice(0, 8);
    }
    if (_OPAQUE_TRIP_TOKEN_RE.test(tid)) return tid;
    const allowLongHex = _GENERATED_TRP_HEX_RE.test(tid);
    if (
      tid.length <= 32 &&
      _SAFE_INTERNAL_ID_RE.test(tid) &&
      (allowLongHex || !_LONG_DIGITS_RE.test(tid)) &&
      !_AIRLINE_TICKET_RE.test(tid) &&
      !_SENSITIVE_ID_RE.test(tid)
    ) {
      return tid;
    }
    return "trip-" + _sha256Hex(`${tid}:${tid}`).slice(0, 12);
  }

  function _listStorageKeys(storage) {
    if (!storage) return [];
    if (typeof storage.listKeys === "function") {
      try { return storage.listKeys() || []; } catch (_) { return []; }
    }
    const out = [];
    try {
      if (typeof storage.length === "number" && typeof storage.key === "function") {
        for (let i = 0; i < storage.length; i++) {
          const k = storage.key(i);
          if (k != null) out.push(String(k));
        }
      } else if (typeof storage._dump === "function") {
        for (const k of Object.keys(storage._dump() || {})) out.push(String(k));
      }
    } catch (_) {}
    return out;
  }

  /**
   * Discover existing legacy localStorage keys whose raw trip_id hashes to canonicalTripId
   * (or any legacyTripIds). Strictly read-only: NEVER deletes or mutates old keys.
   */
  function findMatchingLegacyTripIds(storage, canonicalTripId, legacyTripIds) {
    const expected = _pyStrip(canonicalTripId);
    if (!expected) return [];
    const legacies = Array.isArray(legacyTripIds) ? legacyTripIds.map(String) : [];
    const primaryMatches = [];
    const aliasMatches = [];
    const seen = new Set();
    const LEDGER_PREFIX = "travel:";
    const LEDGER_SUFFIXES = [":solo-ledger:v1:fx:migrated", ":solo-ledger:v1:migrated", ":solo-ledger:v1:fx", ":solo-ledger:v1"];
    const CHK_PREFIX = "travel-chk-";
    const CHK_SUFFIXES = [
      "-migrated-raw-token-v1",
      "-migrated-v5",
      "-stops",
      "-meals",
      "-flown",
      "-notes",
      "-theme",
      "-shop",
    ];
    for (const k of _listStorageKeys(storage)) {
      const cands = [];
      if (k.startsWith(LEDGER_PREFIX)) {
        for (const suf of LEDGER_SUFFIXES) {
          if (k.endsWith(suf)) {
            cands.push(k.slice(LEDGER_PREFIX.length, k.length - suf.length));
            break;
          }
        }
      } else if (k.startsWith(CHK_PREFIX)) {
        const rest = k.slice(CHK_PREFIX.length);
        if (rest) cands.push(rest);
        for (const suf of CHK_SUFFIXES) {
          if (rest.endsWith(suf) && rest.length > suf.length) {
            cands.push(rest.slice(0, rest.length - suf.length));
            break;
          }
        }
      }
      for (const cand of cands) {
        if (!cand || cand === expected || seen.has(cand)) continue;
        if (isAllowedTripId(cand, expected, legacies)) {
          seen.add(cand);
          const pubCand = safePublicTripToken(cand);
          if (pubCand === expected) primaryMatches.push(cand);
          else aliasMatches.push(cand);
        }
      }
    }
    return [...primaryMatches, ...aliasMatches];
  }

  function computeImpliedFx(amountMinor, cur, actualBaseMinor, base, minorMap) {
    if (cur === base) return "1";
    if (!Number.isInteger(amountMinor) || amountMinor <= 0 || !Number.isInteger(actualBaseMinor) || actualBaseMinor <= 0) {
      return "";
    }
    const scale = Math.max(12, String(amountMinor).length + digitsOf(minorMap, base) + 6);
    const num = BigInt(actualBaseMinor) * pow10(digitsOf(minorMap, cur) + scale);
    const den = BigInt(amountMinor) * pow10(digitsOf(minorMap, base));
    const scaled = divRound(num, den);
    if (scaled <= 0n) return "";
    const s = scaled.toString().padStart(scale + 1, "0");
    const intPart = s.slice(0, s.length - scale);
    const fracPart = s.slice(s.length - scale).replace(/0+$/, "");
    return fracPart ? `${intPart}.${fracPart}` : intPart;
  }

  /**
   * Resolve refund currency, FX rate, base amount, and FX settlement delta for a target expense.
   * Always inherits target.currency & target.fx_to_base by default (fixes 3rd-currency bug!),
   * only falls back to destination fallbackFx when cur === localCurrency,
   * and allows optional manual actualBaseMinorOverride to record real bank settlement & FX diff.
   */
  function resolveRefundQuote(target, refundAmountMinor, base, minorMap, fallbackFx, actualBaseMinorOverride, localCurrency) {
    if (!target || typeof target !== "object") return { ok: false, errorCode: "missing_target" };
    const cur = String(target.currency || base);
    let origFx = cur === base ? "1" : String(target.fx_to_base || "").trim();
    const hasOrigFx = cur === base || Boolean(parseDec(origFx) && parseDec(origFx).n > 0n);
    if (!hasOrigFx && localCurrency && cur === localCurrency) {
      const fb = String(fallbackFx || "").trim();
      if (parseDec(fb) && parseDec(fb).n > 0n) origFx = fb;
    }
    const validOrigFx = cur === base || Boolean(parseDec(origFx) && parseDec(origFx).n > 0n);
    const hasOverride = cur !== base && actualBaseMinorOverride !== null && actualBaseMinorOverride !== undefined;
    if (hasOverride) {
      if (!Number.isInteger(actualBaseMinorOverride) || actualBaseMinorOverride <= 0) {
        return { ok: false, errorCode: "invalid_fx_override", currency: cur };
      }
      const implied = computeImpliedFx(refundAmountMinor, cur, actualBaseMinorOverride, base, minorMap);
      if (!implied) {
        return { ok: false, errorCode: "invalid_fx_override", currency: cur };
      }
      const baseAmountMinor = convMinor(refundAmountMinor, cur, implied, base, minorMap);
      const origBaseMinor = validOrigFx ? convMinor(refundAmountMinor, cur, origFx, base, minorMap) : baseAmountMinor;
      return {
        ok: true,
        currency: cur,
        fx_to_base: implied,
        orig_fx_to_base: validOrigFx ? origFx : implied,
        orig_base_minor: origBaseMinor,
        base_amount_minor: baseAmountMinor,
        fx_diff_minor: validOrigFx ? baseAmountMinor - origBaseMinor : 0,
      };
    }
    if (!validOrigFx) {
      return { ok: false, errorCode: "missing_fx", currency: cur };
    }
    const origBaseMinor = convMinor(refundAmountMinor, cur, origFx, base, minorMap);
    return {
      ok: true,
      currency: cur,
      fx_to_base: origFx,
      orig_fx_to_base: origFx,
      orig_base_minor: origBaseMinor,
      base_amount_minor: origBaseMinor,
      fx_diff_minor: 0,
    };
  }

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
      // Non-destructive deterministic legacy-key read fallback: shares the EXACT same
      // priority, tombstone, and orphan-refund rules as _migrateLedgerKeysUnlocked so read
      // fallback, migration, and quota-failed exports are 100% order-independent and identical.
      if (c.allowLegacyFallback !== false && expectedTripId) {
        const merged = _computeMergedLegacyLedger(
          storage,
          key,
          c,
          { ok: true, missing: true, raw: null, state: freshState(c) }
        );
        if (!merged.ok) return merged.corruptResult;
        if (!merged.missing) {
          return {
            ok: true,
            missing: false,
            raw: merged.primaryRaw || null,
            loadedFromLegacyKey: merged.sourceKey || "",
            sourceKey: merged.sourceKey || "",
            state: merged.state,
          };
        }
      }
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
    const events = s.events
      .map((ev) => _normalizeStoredEvent(ev, base, minorMap))
      .filter((ev) => !deletedSet.has(ev.event_id));
    const stateObj = {
      schema: String(s.schema || c.draftSchema || "solo-ledger-draft/v1"),
      trip_id: expectedTripId || storedTid,
      base_currency: base,
      events,
      deleted_ids: deleted,
    };
    if (s.migrated_sources && typeof s.migrated_sources === "object" && !Array.isArray(s.migrated_sources)) {
      const cleanedSources = {};
      for (const [srcK, meta] of Object.entries(s.migrated_sources)) {
        if (meta && typeof meta === "object" && !Array.isArray(meta)) {
          const entry = {};
          if (Array.isArray(meta.deleted_ids)) {
            entry.deleted_ids = [...new Set(meta.deleted_ids.map((x) => String(x)).filter((x) => ID_RE.test(x)))];
          }
          if (meta.excluded_events && typeof meta.excluded_events === "object" && !Array.isArray(meta.excluded_events)) {
            const cleanedEx = {};
            for (const [eid, rec] of Object.entries(meta.excluded_events)) {
              if (!ID_RE.test(String(eid))) continue;
              if (typeof rec === "string" && rec.trim()) {
                cleanedEx[String(eid)] = rec;
              } else if (rec && typeof rec === "object" && !Array.isArray(rec) && typeof rec.fp === "string" && rec.fp.trim()) {
                const item = { fp: rec.fp, reason: String(rec.reason || "") };
                if (typeof rec.parent_fp === "string" && rec.parent_fp.trim()) item.parent_fp = rec.parent_fp;
                if (typeof rec.canon_parent_fp === "string" && rec.canon_parent_fp.trim()) item.canon_parent_fp = rec.canon_parent_fp;
                cleanedEx[String(eid)] = item;
              }
            }
            if (Object.keys(cleanedEx).length) entry.excluded_events = cleanedEx;
          }
          if (entry.deleted_ids || entry.excluded_events) cleanedSources[srcK] = entry;
        }
      }
      if (Object.keys(cleanedSources).length) stateObj.migrated_sources = cleanedSources;
    }
    const baseRes = {
      ok: true,
      missing: false,
      raw,
      state: stateObj,
    };
    if (c.allowLegacyFallback !== false && expectedTripId) {
      const merged = _computeMergedLegacyLedger(storage, key, c, baseRes, { ignoreCorruptAlias: true });
      if (!merged.ok && merged.primaryCorrupt) {
        // Keep the healthy canonical ledger available independently, retain the recovery
        // diagnostic, and exclude lower-priority alias merging until primary is resolved.
        return Object.assign({}, baseRes, {
          legacyBlocked: true,
          legacyCode: merged.corruptResult.code,
          legacyError: merged.corruptResult.error,
          legacyCorruptKey: merged.corruptResult.sourceKey,
          legacyRaw: merged.corruptResult.raw != null ? merged.corruptResult.raw : null,
        });
      }
      if (merged.ok && (merged.mergedEvents > 0 || merged.mergedDeleted > 0 || merged.migMetaChanged)) {
        return {
          ok: true,
          missing: false,
          raw,
          state: merged.state,
          conflicts: merged.conflicts || [],
        };
      }
    }
    return baseRes;
  }

  function _trySetLedgerState(storage, key, state) {
    try {
      const wr = storage.setItem(key, JSON.stringify(state));
      return !(wr && typeof wr === "object" && (wr.ok === false || wr.persisted === false));
    } catch (_) {
      return false;
    }
  }

  // Returns a copy of ``state`` without optional migration metadata (``canon_parent_fp`` on excluded
  // refund records), or null when there is nothing optional to drop. Used only as a quota fallback.
  function _compactLedgerStateForQuota(state) {
    const ms = state && state.migrated_sources;
    if (!ms || typeof ms !== "object") return null;
    let dropped = false;
    const nextMs = {};
    for (const [k, v] of Object.entries(ms)) {
      if (!v || typeof v !== "object" || !v.excluded_events || typeof v.excluded_events !== "object") {
        nextMs[k] = v;
        continue;
      }
      const ex = {};
      for (const [eid, entry] of Object.entries(v.excluded_events)) {
        if (entry && typeof entry === "object" && Object.prototype.hasOwnProperty.call(entry, "canon_parent_fp")) {
          const copy = Object.assign({}, entry);
          delete copy.canon_parent_fp;
          ex[eid] = copy;
          dropped = true;
        } else {
          ex[eid] = entry;
        }
      }
      nextMs[k] = Object.assign({}, v, { excluded_events: ex });
    }
    return dropped ? Object.assign({}, state, { migrated_sources: nextMs }) : null;
  }

  function _attachLegacyDiagnostics(st, inspected) {
    if (!st || typeof st !== "object" || !inspected) return st;
    if (inspected.legacyBlocked) {
      // Non-enumerable diagnostics: available to UI & Raw Backup without polluting JSON.stringify or exports.
      Object.defineProperties(st, {
        _legacyBlocked: { value: true, enumerable: false, configurable: true, writable: true },
        _legacyCode: { value: inspected.legacyCode || "", enumerable: false, configurable: true, writable: true },
        _legacyError: { value: inspected.legacyError || "", enumerable: false, configurable: true, writable: true },
        _legacyCorruptKey: { value: inspected.legacyCorruptKey || "", enumerable: false, configurable: true, writable: true },
        _legacyRaw: { value: inspected.legacyRaw != null ? inspected.legacyRaw : null, enumerable: false, configurable: true, writable: true },
      });
    }
    if (Array.isArray(inspected.conflicts) && inspected.conflicts.length) {
      Object.defineProperty(st, "_migrationConflicts", {
        value: inspected.conflicts,
        enumerable: false,
        configurable: true,
        writable: true,
      });
    }
    return st;
  }

  function loadStateFromStorage(storage, key, cfg) {
    const inspected = inspectStorageState(storage, key, cfg);
    if (inspected.ok) {
      return _attachLegacyDiagnostics(inspected.state, inspected);
    }
    const stub = freshState(cfg);
    stub._corrupt = true;
    stub._corruptCode = inspected.code;
    stub._corruptError = inspected.error;
    stub._corruptRaw = inspected.raw;
    stub._corruptSourceKey = inspected.sourceKey || key;
    return stub;
  }

  function refundedOfEvents(events, id) {
    const sid = String(id || "");
    return (events || [])
      .filter((e) => e.kind === "refund" && String(e.reverses_event_id || "") === sid)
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
      String(e.linked_entity_id || ""),
      e.reverses_event_id || "",
    ]);
  }

  function baseOfEvent(ev, base, minorMap) {
    if (ev.currency === base) return ev.amount_minor;
    const d = parseDec(ev.fx_to_base);
    if (!d || d.n === 0n) return null;
    return convMinor(ev.amount_minor, ev.currency, ev.fx_to_base, base, minorMap);
  }

  function _eventEpochMs(ev) {
    const ms = Date.parse(String((ev && ev.ts) || ""));
    return Number.isFinite(ms) ? ms : null;
  }

  /**
   * Ensure every refund appears AFTER its reversed expense (required by Python ledger._plan),
   * optionally sorting by actual epoch timestamp without breaking expense->refund topology.
   */
  function _ensureRefundsAfterExpenses(events, sortByTime) {
    const list = (Array.isArray(events) ? events : []).map((ev, idx) => ({ ev, idx }));
    if (sortByTime) {
      list.sort((a, b) => {
        const ta = _eventEpochMs(a.ev);
        const tb = _eventEpochMs(b.ev);
        if (ta !== null && tb !== null && ta !== tb) return ta - tb;
        if (ta !== null && tb === null) return -1;
        if (ta === null && tb !== null) return 1;
        const ka = a.ev && a.ev.kind === "refund" ? 1 : 0;
        const kb = b.ev && b.ev.kind === "refund" ? 1 : 0;
        if (ka !== kb) return ka - kb;
        return a.idx - b.idx;
      });
    }
    const expIds = new Set();
    for (const { ev } of list) {
      if (ev && ev.kind === "expense") expIds.add(ev.event_id);
    }
    const emitted = new Set();
    const deferredByTarget = new Map();
    const out = [];
    for (const { ev } of list) {
      if (!ev) continue;
      if (ev.kind === "refund" && expIds.has(ev.reverses_event_id) && !emitted.has(ev.reverses_event_id)) {
        if (!deferredByTarget.has(ev.reverses_event_id)) deferredByTarget.set(ev.reverses_event_id, []);
        deferredByTarget.get(ev.reverses_event_id).push(ev);
        continue;
      }
      out.push(ev);
      emitted.add(ev.event_id);
      if (deferredByTarget.has(ev.event_id)) {
        for (const refEv of deferredByTarget.get(ev.event_id)) {
          out.push(refEv);
          emitted.add(refEv.event_id);
        }
        deferredByTarget.delete(ev.event_id);
      }
    }
    for (const rest of deferredByTarget.values()) {
      for (const refEv of rest) out.push(refEv);
    }
    return out;
  }

  function _maybeRecoverImpliedFx(ev, base, minorMap) {
    if (!ev || typeof ev !== "object" || ev.currency === base) return ev;
    const fxDec = parseDec(ev.fx_to_base);
    if (fxDec && fxDec.n > 0n) return ev;
    if (Number.isInteger(ev.base_amount_minor) && ev.base_amount_minor > 0) {
      const imp = computeImpliedFx(ev.amount_minor, ev.currency, ev.base_amount_minor, base, minorMap);
      if (imp) {
        return Object.assign({}, ev, { fx_to_base: imp });
      }
    }
    return ev;
  }

  /** Normalize event_id / reverses_event_id to strings and recover trustworthy implied FX non-destructively. */
  function _normalizeStoredEvent(raw, base, minorMap) {
    const ev = Object.assign({}, raw, { event_id: String(raw.event_id) });
    if (ev.reverses_event_id !== undefined && ev.reverses_event_id !== null && ev.reverses_event_id !== "") {
      ev.reverses_event_id = String(ev.reverses_event_id);
    }
    return _maybeRecoverImpliedFx(ev, base, minorMap);
  }

  function findMissingFxEvents(state, base) {
    const b = String(base || (state && state.base_currency) || "CNY");
    const out = [];
    for (const ev of Array.isArray(state && state.events) ? state.events : []) {
      if (!ev || ev.currency === b) continue;
      const fxDec = parseDec(ev.fx_to_base);
      if (!fxDec || fxDec.n === 0n) out.push(ev);
    }
    return out;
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
    const byId = new Map(fresh.events.map((e) => [String(e.event_id), e]));
    const deletedSet = new Set((fresh.deleted_ids || []).map((x) => String(x)));

    if (op.type === "add") {
      if (!validEvent(op.event, base, minorMap)) {
        return { ok: false, error: _lmsg(c, "无效记账事件", "Invalid ledger entry") };
      }
      const ev = _normalizeStoredEvent(op.event, base, minorMap);
      if (deletedSet.has(ev.event_id)) {
        return { ok: false, error: _lmsg(c, "该记录已被撤销，禁止重复写入", "This entry was already undone and cannot be re-added") };
      }
      if (byId.has(ev.event_id)) {
        return { ok: true, state: fresh, duplicate: true };
      }
      if (ev.kind === "refund") {
        const target = byId.get(ev.reverses_event_id);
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

    if (op.type === "set_fx") {
      const id = String(op.eventId || "");
      const target = byId.get(id);
      if (!target) {
        return { ok: false, error: _lmsg(c, "找不到目标记录", "Target entry not found") };
      }
      if (target.currency === base) {
        return { ok: true, state: fresh, event: target };
      }
      const cleanFx = String(op.fx_to_base || "").replace(/[,\s\uFF0C]/g, "").trim();
      const fxDec = parseDec(cleanFx);
      if (!fxDec || fxDec.n === 0n) {
        return { ok: false, error: _lmsg(c, "请输入大于 0 的有效汇率", "Enter a valid positive FX rate") };
      }
      const curFx = String(target.fx_to_base || "").trim();
      const decEqual = (a, b) => {
        const da = parseDec(a);
        const db = parseDec(b);
        if (!da || !db) return false;
        const maxS = Math.max(da.s, db.s);
        return da.n * pow10(maxS - da.s) === db.n * pow10(maxS - db.s);
      };
      if (op.expected_fx_to_base !== undefined) {
        const expFx = String(op.expected_fx_to_base || "").trim();
        const curMatchesExp = (!curFx && !expFx) || curFx === expFx || decEqual(curFx, expFx);
        if (curFx && !curMatchesExp) {
          if (curFx === cleanFx || decEqual(curFx, cleanFx)) {
            return { ok: true, state: fresh, event: target, alreadySet: true };
          }
          return {
            ok: false,
            conflict: true,
            code: "fx_already_set",
            error: _lmsg(
              c,
              `该笔支出汇率已由其他标签页补录（${curFx}），已保留最新值并刷新明细`,
              `FX rate for this entry was already set in another tab (${curFx}); kept existing value`
            ),
          };
        }
      }
      target.fx_to_base = cleanFx;
      target.base_currency = base;
      target.base_amount_minor = convMinor(target.amount_minor, target.currency, cleanFx, base, minorMap);
      return { ok: true, state: fresh, event: target };
    }

    if (op.type === "undo") {
      const id = String(op.eventId || "");
      if (!byId.has(id)) {
        if (deletedSet.has(id)) {
          return { ok: true, state: fresh, alreadyDeleted: true };
        }
        return { ok: false, error: _lmsg(c, "该记录不存在或已被其他标签页撤销", "Entry does not exist or was already undone in another tab") };
      }
      if (fresh.events.some((x) => x.kind === "refund" && String(x.reverses_event_id || "") === id)) {
        return { ok: false, error: _lmsg(c, "该支出已存在关联退款，无法直接撤销，请先撤销退款", "This expense has linked refunds; undo the refund(s) first") };
      }
      fresh.events = fresh.events.filter((x) => String(x.event_id) !== id);
      deletedSet.add(id);
      fresh.deleted_ids = [...deletedSet];
      return { ok: true, state: fresh, deletedId: id };
    }

    if (op.type === "import") {
      const incoming = op.events || [];
      let added = 0, skipped = 0, conflicts = 0, invalid = 0;
      const conflictingParents = new Set();
      const decEqualImport = (a, b) => {
        const da = parseDec(a);
        const db = parseDec(b);
        if (!da || !db) return false;
        const maxS = Math.max(da.s, db.s);
        return da.n * pow10(maxS - da.s) === db.n * pow10(maxS - db.s);
      };
      const ordered = incoming
        .filter((e) => e && e.kind === "expense")
        .concat(incoming.filter((e) => e && e.kind !== "expense"));
      for (const raw of ordered) {
        if (!validEvent(raw, base, minorMap)) {
          invalid++;
          continue;
        }
        const ev = _normalizeStoredEvent(
          Object.assign(
            { ts: "", note: "", category: "其他", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" },
            raw,
            { base_currency: base }
          ),
          base,
          minorMap
        );
        ev.fx_to_base = ev.currency === base ? "1" : String(ev.fx_to_base || "");
        const prior = byId.get(ev.event_id);
        if (prior && ev.kind === "expense" && !_sameNonFxEvent(prior, ev, base)) {
          // Record conflicting parent identity BEFORE the missing-FX early return so dependent
          // manually-settled refunds from the same source can never attach to an unrelated expense.
          conflictingParents.add(ev.event_id);
        }
        const fxDec = parseDec(ev.fx_to_base);
        if (ev.currency !== base && (!fxDec || fxDec.n === 0n)) {
          invalid++;
          continue;
        }
        ev.base_amount_minor = baseOfEvent(ev, base, minorMap);
        if (prior) {
          const sameFx =
            ev.currency === base ||
            String(prior.fx_to_base || "") === String(ev.fx_to_base || "") ||
            decEqualImport(prior.fx_to_base, ev.fx_to_base);
          const sameBase = baseOfEvent(prior, base, minorMap) === ev.base_amount_minor;
          if (_sameNonFxEvent(prior, ev, base) && sameFx && sameBase) {
            skipped++;
          } else {
            conflicts++;
            if (ev.kind === "expense") conflictingParents.add(ev.event_id);
          }
          continue;
        }
        if (!op.allowRestoreDeleted && deletedSet.has(ev.event_id)) {
          skipped++;
          continue;
        }
        if (ev.kind === "refund") {
          if (conflictingParents.has(ev.reverses_event_id)) {
            conflicts++;
            continue;
          }
          const target = byId.get(ev.reverses_event_id);
          if (
            !target ||
            target.kind !== "expense" ||
            target.currency !== ev.currency ||
            refundedOfEvents(fresh.events, target.event_id) + ev.amount_minor > target.amount_minor
          ) {
            invalid++;
            continue;
          }
          const targetLinked = String(target.linked_entity_id || "").trim();
          const evLinked = String(ev.linked_entity_id || "").trim();
          if (evLinked && targetLinked && evLinked !== targetLinked) {
            conflicts++;
            continue;
          }
        }
        if (op.allowRestoreDeleted) deletedSet.delete(ev.event_id);
        fresh.events.push(ev);
        byId.set(ev.event_id, ev);
        added++;
      }
      fresh.deleted_ids = [...deletedSet];
      fresh.events = _ensureRefundsAfterExpenses(fresh.events, true);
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
        return Object.assign({}, res, { state: _attachLegacyDiagnostics(fresh, inspected) });
      }
      try {
        const wr = storage.setItem(key, JSON.stringify(res.state));
        if (wr && typeof wr === "object" && (wr.ok === false || wr.persisted === false)) {
          throw wr.error || new Error(wr.status || "storage_write_failed");
        }
        return Object.assign({}, res, { state: _attachLegacyDiagnostics(res.state, inspected), storageError: false });
      } catch (e) {
        // Quota fallback: retry once without optional migration metadata (canon_parent_fp) so the
        // user's new entry is still saved; excluded refunds are simply re-evaluated later.
        const compact = _compactLedgerStateForQuota(res.state);
        if (compact && _trySetLedgerState(storage, key, compact)) {
          return Object.assign({}, res, { state: _attachLegacyDiagnostics(compact, inspected), storageError: false });
        }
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
  /**
   * Pure read-only deterministic merger shared by BOTH `inspectStorageState` (when canonical key is
   * absent or quota blocks writes) and `_migrateLedgerKeysUnlocked`.
   * - Primary raw-ID keys ALWAYS take precedence (a corrupt primary immediately blocks).
   * - Inherits `migrated_sources` from newer public-token alias keys so tombstones already consumed &
   *   restored via `allowRestoreDeleted=true` are NEVER replayed on a subsequent trip rename.
   * - Aggregates ALL alias-group tombstones BEFORE merging expenses and refunds across all alias groups,
   *   guaranteeing zero orphan refunds and complete enumeration-order independence.
   */
  function _readFxMeta(storage, fxKey) {
    let raw = null;
    try { raw = storage && storage.getItem ? storage.getItem(fxKey + ":migrated") : null; } catch (_) {}
    let embeddedFrom = [];
    try {
      const fxValRaw = storage && storage.getItem ? storage.getItem(fxKey) : null;
      if (fxValRaw) {
        const parsedVal = JSON.parse(fxValRaw);
        if (parsedVal && typeof parsedVal === "object" && Array.isArray(parsedVal._migrated_from)) {
          embeddedFrom = parsedVal._migrated_from.map((x) => String(x || "").trim()).filter(Boolean);
        }
      }
    } catch (_) {}
    if (!raw) {
      return {
        migrated: embeddedFrom.length > 0,
        reset: false,
        migratedFrom: [...new Set(embeddedFrom)],
        metaWritten: false,
      };
    }
    const text = String(raw).trim();
    if (text === "1") return { migrated: true, reset: false, migratedFrom: [...new Set(embeddedFrom)], metaWritten: true };
    try {
      const parsed = JSON.parse(text);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const fromList = Array.isArray(parsed.migrated_from)
          ? parsed.migrated_from.map((x) => String(x || "").trim()).filter(Boolean)
          : parsed.source
          ? [String(parsed.source).trim()].filter(Boolean)
          : [];
        return {
          migrated: true,
          reset: Boolean(parsed.reset),
          migratedFrom: [...new Set([...fromList, ...embeddedFrom])],
          metaWritten: true,
        };
      }
    } catch (_) {}
    return { migrated: true, reset: false, migratedFrom: [...new Set(embeddedFrom)], metaWritten: true };
  }

  function _sameNonFxEvent(a, b, base) {
    if (!a || !b) return false;
    return (
      String(a.event_id || "") === String(b.event_id || "") &&
      String(a.kind || "") === String(b.kind || "") &&
      a.amount_minor === b.amount_minor &&
      String(a.currency || "") === String(b.currency || "") &&
      String(a.base_currency || base || "") === String(b.base_currency || base || "") &&
      String(a.category || "其他") === String(b.category || "其他") &&
      String(a.note || "") === String(b.note || "") &&
      String(a.linked_entity_id || "") === String(b.linked_entity_id || "") &&
      String(a.reverses_event_id || "") === String(b.reverses_event_id || "") &&
      String(a.ts || "") === String(b.ts || "") &&
      String(a.source || "mobile_draft") === String(b.source || "mobile_draft")
    );
  }

  function _eventFingerprint(ev, base) {
    return JSON.stringify([
      String(ev.event_id || ""),
      String(ev.kind || ""),
      Number(ev.amount_minor || 0),
      String(ev.currency || ""),
      String(ev.base_currency || base || ""),
      String(ev.fx_to_base || ""),
      ev.base_amount_minor == null ? null : Number(ev.base_amount_minor),
      String(ev.category || "其他"),
      String(ev.note || ""),
      String(ev.linked_entity_id || ""),
      String(ev.reverses_event_id || ""),
      String(ev.ts || ""),
      String(ev.source || "mobile_draft"),
    ]);
  }

  function _computeMergedLegacyLedger(storage, canonicalKey, cfg, canonicalCheck, opts) {
    const c = cfg || {};
    const ignoreCorruptAlias = Boolean(opts && (opts.ignoreCorruptAlias || opts.ignoreCorruptLegacy));
    const expectedTripId = _pyStrip(c.tripId);
    const base = String(c.baseCurrency || "CNY");
    const minorMap = c.minorUnits || DEFAULT_MINOR;
    const legacyIds = Array.isArray(c.legacyTripIds) ? c.legacyTripIds.filter(Boolean).map(String) : [];
    const discoveredRawIds = findMatchingLegacyTripIds(storage, expectedTripId, legacyIds);
    const allLegacyIds = [...new Set([...discoveredRawIds, ...legacyIds])];
    if (!canonicalKey || allLegacyIds.length === 0) {
      return {
        ok: true,
        missing: canonicalCheck.missing,
        state: canonicalCheck.state,
        allSources: [],
        mergedEvents: 0,
        mergedDeleted: 0,
        migMetaChanged: false,
        conflicts: [],
        sourceKey: "",
        primaryRaw: null,
      };
    }

    const declaredPubOrder = new Map();
    for (let i = 0; i < legacyIds.length; i++) {
      const pub = safePublicTripToken(legacyIds[i]);
      if (pub && pub !== expectedTripId && !declaredPubOrder.has(pub)) {
        declaredPubOrder.set(pub, i);
      }
    }
    const comparePubOrder = (a, b) => {
      const pa = declaredPubOrder.has(a) ? declaredPubOrder.get(a) : 1e9;
      const pb = declaredPubOrder.has(b) ? declaredPubOrder.get(b) : 1e9;
      if (pa !== pb) return pa - pb;
      return a.localeCompare(b);
    };

    const primaryIds = allLegacyIds
      .filter((lid) => expectedTripId && safePublicTripToken(lid) === expectedTripId)
      .sort((a, b) => a.localeCompare(b));
    const aliasGroupsMap = new Map();
    for (const lid of allLegacyIds) {
      if (expectedTripId && safePublicTripToken(lid) === expectedTripId) continue;
      const pub = safePublicTripToken(lid);
      if (!aliasGroupsMap.has(pub)) aliasGroupsMap.set(pub, []);
      aliasGroupsMap.get(pub).push(lid);
    }
    const aliasGroups = [...aliasGroupsMap.entries()]
      .sort((a, b) => comparePubOrder(a[0], b[0]))
      .map(([pub, ids]) => ({
        pub,
        ids: ids.sort((a, b) => {
          const aIsPub = a === pub ? 0 : 1;
          const bIsPub = b === pub ? 0 : 1;
          if (aIsPub !== bIsPub) return aIsPub - bIsPub;
          return a.localeCompare(b);
        }),
      }));

    const inspectSource = (lid, isPrimary) => {
      const oldKey = `travel:${lid}:solo-ledger:v1`;
      let oldCheck = null;
      if (oldKey !== canonicalKey) {
        oldCheck = inspectStorageState(
          storage,
          oldKey,
          Object.assign({}, c, {
            allowLegacyFallback: false,
            tripId: lid,
            legacyTripIds: [expectedTripId, ...legacyIds].filter(Boolean),
          })
        );
      }
      return { lid, oldKey, isPrimary, oldCheck };
    };

    const primarySources = [];
    for (const lid of primaryIds) {
      const src = inspectSource(lid, true);
      if (src.oldCheck && !src.oldCheck.ok) {
        // Primary corruption ALWAYS takes precedence over lower-priority alias merging.
        return {
          ok: false,
          blocked: true,
          primaryCorrupt: true,
          corruptResult: Object.assign({}, src.oldCheck, { sourceKey: src.oldKey }),
        };
      }
      primarySources.push(src);
    }

    let firstAliasCorrupt = null;
    const rawInspectedAliasGroups = aliasGroups.map((g) => ({
      pub: g.pub,
      sources: g.ids.map((lid) => {
        const src = inspectSource(lid, false);
        if (src.oldCheck && !src.oldCheck.ok && !firstAliasCorrupt) {
          firstAliasCorrupt = Object.assign({}, src.oldCheck, { sourceKey: src.oldKey });
        }
        return src;
      }),
    }));

    // Topologically order alias groups so any successor group whose ledger migrated_sources OR
    // FX provenance references keys in a predecessor group ALWAYS sorts BEFORE its predecessor
    // (ties broken by declared legacy_trip_ids order, then lexical pub order).
    const keyToGroupPub = new Map();
    for (const g of rawInspectedAliasGroups) {
      for (const s of g.sources) {
        keyToGroupPub.set(s.oldKey, g.pub);
        keyToGroupPub.set(s.oldKey + ":fx", g.pub);
      }
    }
    const groupByPub = new Map(rawInspectedAliasGroups.map((g) => [g.pub, g]));
    const successorsBefore = new Map(rawInspectedAliasGroups.map((g) => [g.pub, new Set()]));
    const inDegree = new Map(rawInspectedAliasGroups.map((g) => [g.pub, 0]));
    const addOrderEdge = (succPub, predPub) => {
      if (predPub && predPub !== succPub && !successorsBefore.get(succPub).has(predPub)) {
        successorsBefore.get(succPub).add(predPub);
        inDegree.set(predPub, (inDegree.get(predPub) || 0) + 1);
      }
    };
    for (const g of rawInspectedAliasGroups) {
      for (const s of g.sources) {
        const ms = s.oldCheck && s.oldCheck.ok && s.oldCheck.state && s.oldCheck.state.migrated_sources;
        if (ms && typeof ms === "object") {
          for (const refKey of Object.keys(ms)) {
            addOrderEdge(g.pub, keyToGroupPub.get(refKey));
          }
        }
        const fxMeta = _readFxMeta(storage, s.oldKey + ":fx");
        for (const refFxKey of fxMeta.migratedFrom) {
          addOrderEdge(g.pub, keyToGroupPub.get(refFxKey));
        }
      }
    }
    const readyPubs = [...inDegree.entries()].filter(([, d]) => d === 0).map(([p]) => p).sort(comparePubOrder);
    const orderedPubs = [];
    while (readyPubs.length > 0) {
      const p = readyPubs.shift();
      orderedPubs.push(p);
      for (const predPub of successorsBefore.get(p) || []) {
        const nextDeg = (inDegree.get(predPub) || 1) - 1;
        inDegree.set(predPub, nextDeg);
        if (nextDeg === 0) {
          readyPubs.push(predPub);
          readyPubs.sort(comparePubOrder);
        }
      }
    }
    for (const g of rawInspectedAliasGroups) {
      if (!orderedPubs.includes(g.pub)) orderedPubs.push(g.pub);
    }
    const inspectedAliasGroups = orderedPubs.map((p) => groupByPub.get(p));

    const allSources = [
      ...primarySources,
      ...inspectedAliasGroups.flatMap((g) => g.sources),
    ];
    const anyValidLegacy = allSources.some((s) => s.oldCheck && s.oldCheck.ok && !s.oldCheck.missing);
    if (canonicalCheck.missing && !anyValidLegacy) {
      if (firstAliasCorrupt && !ignoreCorruptAlias) {
        return { ok: false, blocked: true, corruptResult: firstAliasCorrupt };
      }
      return {
        ok: true,
        missing: true,
        state: freshState(c),
        allSources,
        mergedEvents: 0,
        mergedDeleted: 0,
        migMetaChanged: false,
        conflicts: [],
        sourceKey: "",
        primaryRaw: null,
      };
    }

    // Deep-copy starting state so read-only calls never mutate callers' state
    const cur = {
      schema: canonicalCheck.state.schema,
      trip_id: expectedTripId || canonicalCheck.state.trip_id || "",
      base_currency: base,
      events: canonicalCheck.state.events.map((ev) => _normalizeStoredEvent(ev, base, minorMap)),
      deleted_ids: [...(canonicalCheck.state.deleted_ids || []).map((x) => String(x))],
    };
    const curDeleted = new Set(cur.deleted_ids);
    const migSources = {};
    const ensureMigSource = (k) => {
      if (!migSources[k]) migSources[k] = { deleted_ids: [] };
      if (!Array.isArray(migSources[k].deleted_ids)) migSources[k].deleted_ids = [];
      return migSources[k];
    };
    if (canonicalCheck.state.migrated_sources && typeof canonicalCheck.state.migrated_sources === "object") {
      for (const [k, v] of Object.entries(canonicalCheck.state.migrated_sources)) {
        if (v && typeof v === "object") {
          const entry = {};
          if (Array.isArray(v.deleted_ids)) entry.deleted_ids = [...new Set(v.deleted_ids.map(String))];
          else entry.deleted_ids = [];
          if (v.excluded_events && typeof v.excluded_events === "object" && !Array.isArray(v.excluded_events)) {
            entry.excluded_events = Object.assign({}, v.excluded_events);
          }
          migSources[k] = entry;
        }
      }
    }

    const inheritMigratedSources = (srcState) => {
      if (!srcState || !srcState.migrated_sources || typeof srcState.migrated_sources !== "object") return;
      for (const [mk, mv] of Object.entries(srcState.migrated_sources)) {
        if (!mv || typeof mv !== "object") continue;
        const dst = ensureMigSource(mk);
        if (Array.isArray(mv.deleted_ids)) {
          const prev = dst.deleted_ids;
          const mergedSet = new Set([...prev, ...mv.deleted_ids.map(String)]);
          if (mergedSet.size !== prev.length) {
            dst.deleted_ids = [...mergedSet];
            migMetaChanged = true;
          }
        }
        if (mv.excluded_events && typeof mv.excluded_events === "object" && !Array.isArray(mv.excluded_events)) {
          for (const [eid, rec] of Object.entries(mv.excluded_events)) {
            const validStr = typeof rec === "string" && rec.trim();
            const validObj = rec && typeof rec === "object" && !Array.isArray(rec) && typeof rec.fp === "string" && rec.fp.trim();
            if (!validStr && !validObj) continue;
            if (!dst.excluded_events) dst.excluded_events = {};
            if (!Object.prototype.hasOwnProperty.call(dst.excluded_events, eid)) {
              dst.excluded_events[eid] = validObj ? Object.assign({}, rec) : rec;
              migMetaChanged = true;
            }
          }
        }
      }
    };

    const protectedIds = new Set(cur.events.map((e) => e.event_id));
    let mergedEvents = 0;
    let mergedDeleted = 0;
    let migMetaChanged = false;
    let initializedFromPrimary = false;
    let mergedMultipleSources = !canonicalCheck.missing;
    let firstValidSourceKey = "";
    let firstValidRaw = null;
    const conflicts = [];

    const recordFirstValid = (src) => {
      if (!firstValidSourceKey && src.oldCheck && src.oldCheck.ok && !src.oldCheck.missing) {
        firstValidSourceKey = src.oldKey;
        firstValidRaw = src.oldCheck.raw || null;
      }
    };

    const recordExcludedEvent = (sourceKey, eventId, fp, reason, parentFp, canonParentFp) => {
      if (!sourceKey || !eventId || !fp) return;
      const dst = ensureMigSource(sourceKey);
      if (!dst.excluded_events) dst.excluded_events = {};
      const entry = { fp, reason: String(reason || "") };
      if (parentFp) entry.parent_fp = String(parentFp);
      if (canonParentFp) entry.canon_parent_fp = String(canonParentFp);
      const prev = dst.excluded_events[eventId];
      if (!prev || JSON.stringify(prev) !== JSON.stringify(entry)) {
        dst.excluded_events[eventId] = entry;
        migMetaChanged = true;
      }
    };

    const _isExcludedMatch = (prev, fp, srcParentFp, canonParentFp) => {
      if (!prev) return false;
      if (typeof prev === "string") return prev === fp;
      if (typeof prev === "object" && prev.fp === fp) {
        if (prev.reason === "conflicting_parent_expense" || prev.reason === "linked_entity_mismatch") {
          const sameSrc = String(prev.parent_fp || "") === String(srcParentFp || "");
          // Legacy Stage 1 excluded records lack canon_parent_fp; re-evaluate once so fixing
          // the canonical parent recovers the refund, or re-records both fingerprints if still conflicting.
          const sameCanon =
            typeof prev.canon_parent_fp === "string" &&
            prev.canon_parent_fp.length > 0 &&
            String(prev.canon_parent_fp) === String(canonParentFp || "");
          return sameSrc && sameCanon;
        }
        return true;
      }
      return false;
    };

    const mergeValidatedLocalEvents = (targetState, taggedEvents) => {
      const activeById = new Map(targetState.events.map((e) => [e.event_id, e]));
      const conflictingExpenseBySource = new Map();
      const sourceExpenseFpByKey = new Map();
      const ordered = taggedEvents
        .filter((it) => it && it.ev && it.ev.kind === "expense")
        .concat(taggedEvents.filter((it) => it && it.ev && it.ev.kind !== "expense"));
      let added = 0;
      for (const item of ordered) {
        const sourceKey = String(item.sourceKey || "");
        const raw = item.ev;
        if (!validEvent(raw, base, minorMap)) continue;
        const ev = _normalizeStoredEvent(
          Object.assign(
            { ts: "", note: "", category: "其他", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" },
            raw,
            { base_currency: base }
          ),
          base,
          minorMap
        );
        if (ev.currency === base) {
          ev.fx_to_base = "1";
          ev.base_amount_minor = ev.amount_minor;
        } else {
          ev.fx_to_base = String(ev.fx_to_base || "");
          ev.base_amount_minor = baseOfEvent(ev, base, minorMap);
        }
        const fp = _eventFingerprint(ev, base);
        if (ev.kind === "expense" && sourceKey) {
          if (!sourceExpenseFpByKey.has(sourceKey)) sourceExpenseFpByKey.set(sourceKey, new Map());
          sourceExpenseFpByKey.get(sourceKey).set(ev.event_id, fp);
        }
        if (activeById.has(ev.event_id)) {
          const existing = activeById.get(ev.event_id);
          // Check source-parent compatibility BEFORE enriching a duplicate refund's missing FX.
          const parentConflicted =
            ev.kind === "refund" &&
            Boolean(sourceKey && conflictingExpenseBySource.get(sourceKey)?.has(ev.reverses_event_id));
          if (parentConflicted) {
            conflicts.push({ sourceKey, event_id: ev.event_id, reason: "conflicting_parent_expense" });
            continue;
          }
          if (_sameNonFxEvent(existing, ev, base)) {
            if (ev.currency !== base) {
              const existingFx = parseDec(existing.fx_to_base);
              const incomingFx = parseDec(ev.fx_to_base);
              if ((!existingFx || existingFx.n === 0n) && incomingFx && incomingFx.n > 0n) {
                existing.fx_to_base = ev.fx_to_base;
                existing.base_amount_minor = baseOfEvent(existing, base, minorMap);
                added++;
              }
            }
          } else {
            conflicts.push({ sourceKey, event_id: ev.event_id, reason: "conflicting_event_content" });
            if (ev.kind === "expense" && sourceKey) {
              if (!conflictingExpenseBySource.has(sourceKey)) {
                conflictingExpenseBySource.set(sourceKey, new Set());
              }
              conflictingExpenseBySource.get(sourceKey).add(ev.event_id);
            }
          }
          continue;
        }
        if (curDeleted.has(ev.event_id)) continue;
        if (ev.kind === "refund") {
          const srcParentFp = (sourceKey && sourceExpenseFpByKey.get(sourceKey)?.get(ev.reverses_event_id)) || "";
          const canonParent = activeById.get(ev.reverses_event_id);
          const canonParentFp = canonParent ? _eventFingerprint(canonParent, base) : "";
          const prevExcluded =
            sourceKey &&
            migSources[sourceKey] &&
            migSources[sourceKey].excluded_events &&
            migSources[sourceKey].excluded_events[ev.event_id];
          if (_isExcludedMatch(prevExcluded, fp, srcParentFp, canonParentFp)) continue;

          if (sourceKey && conflictingExpenseBySource.get(sourceKey)?.has(ev.reverses_event_id)) {
            conflicts.push({ sourceKey, event_id: ev.event_id, reason: "conflicting_parent_expense" });
            recordExcludedEvent(sourceKey, ev.event_id, fp, "conflicting_parent_expense", srcParentFp, canonParentFp);
            continue;
          }
          const target = canonParent;
          if (!target || target.kind !== "expense" || target.currency !== ev.currency) {
            continue;
          }
          const targetLinked = String(target.linked_entity_id || "").trim();
          const evLinked = String(ev.linked_entity_id || "").trim();
          if (evLinked && targetLinked && evLinked !== targetLinked) {
            conflicts.push({ sourceKey, event_id: ev.event_id, reason: "linked_entity_mismatch" });
            recordExcludedEvent(sourceKey, ev.event_id, fp, "linked_entity_mismatch", srcParentFp, canonParentFp);
            continue;
          }
          if (refundedOfEvents(targetState.events, target.event_id) + ev.amount_minor > target.amount_minor) {
            conflicts.push({ sourceKey, event_id: ev.event_id, reason: "over_refund" });
            recordExcludedEvent(sourceKey, ev.event_id, fp, "over_refund", "", "");
            continue;
          }
        }
        targetState.events.push(ev);
        activeById.set(ev.event_id, ev);
        if (sourceKey && migSources[sourceKey] && migSources[sourceKey].excluded_events) {
          if (Object.prototype.hasOwnProperty.call(migSources[sourceKey].excluded_events, ev.event_id)) {
            delete migSources[sourceKey].excluded_events[ev.event_id];
            if (!Object.keys(migSources[sourceKey].excluded_events).length) {
              delete migSources[sourceKey].excluded_events;
            }
            migMetaChanged = true;
          }
        }
        added++;
      }
      return added;
    };

    const applyTombstonesForSource = (oldKey, oldDel) => {
      const isNewSource = !Object.prototype.hasOwnProperty.call(migSources, oldKey);
      const dst = ensureMigSource(oldKey);
      const seenOldDeleted = new Set(dst.deleted_ids);
      let metaUpdated = false;
      for (const rawDid of oldDel) {
        const did = String(rawDid);
        if (seenOldDeleted.has(did)) continue;
        seenOldDeleted.add(did);
        metaUpdated = true;
        if (!protectedIds.has(did)) {
          if (!curDeleted.has(did)) {
            curDeleted.add(did);
            mergedDeleted++;
          }
        }
      }
      if (isNewSource || metaUpdated) {
        dst.deleted_ids = [...seenOldDeleted];
        migMetaChanged = true;
      }
    };

    // Phase 1: Primary raw-ID sources (lossless baseline copy when canonical is missing)
    for (const src of primarySources) {
      const { oldKey, oldCheck } = src;
      if (oldCheck && oldCheck.ok && !oldCheck.missing) {
        recordFirstValid(src);
        inheritMigratedSources(oldCheck.state);
        const oldDel = Array.isArray(oldCheck.state.deleted_ids) ? oldCheck.state.deleted_ids : [];
        if (
          canonicalCheck.missing &&
          !initializedFromPrimary &&
          cur.events.length === 0 &&
          curDeleted.size === 0
        ) {
          cur.events = _ensureRefundsAfterExpenses(
            oldCheck.state.events.map((ev) => _normalizeStoredEvent(Object.assign({}, ev, { base_currency: base }), base, minorMap)),
            false
          );
          for (const ev of cur.events) protectedIds.add(ev.event_id);
          for (const did of oldDel) curDeleted.add(String(did));
          cur.deleted_ids = [...curDeleted];
          mergedEvents += cur.events.length;
          mergedDeleted += curDeleted.size;
          initializedFromPrimary = true;
          const dst = ensureMigSource(oldKey);
          dst.deleted_ids = [...new Set([...dst.deleted_ids, ...oldDel.map(String)])];
          migMetaChanged = true;
        } else {
          mergedMultipleSources = true;
          applyTombstonesForSource(oldKey, oldDel);
          if (oldCheck.state.events.length > 0) {
            const added = mergeValidatedLocalEvents(
              cur,
              oldCheck.state.events.map((ev) => ({ sourceKey: oldKey, ev }))
            );
            if (added > 0) {
              mergedEvents += added;
              for (const ev of cur.events) protectedIds.add(ev.event_id);
            }
          }
        }
      }
    }

    // Phase 2: ALL alias groups in three deterministic sub-passes:
    // (a) Inherit migrated_sources from all valid alias sources first (preserves prior allowRestoreDeleted & excluded_events across renames)
    // (b) Aggregate ALL new non-protected tombstones across ALL alias groups before merging any alias event
    // (c) Merge ALL alias expenses first, then ALL alias refunds with source provenance (zero cross-alias orphan/conflicting refunds!)
    const validAliasSrcs = inspectedAliasGroups.flatMap((g) =>
      g.sources.filter((s) => s.oldCheck && s.oldCheck.ok && !s.oldCheck.missing)
    );
    for (const src of validAliasSrcs) {
      recordFirstValid(src);
      inheritMigratedSources(src.oldCheck.state);
    }
    for (const src of validAliasSrcs) {
      const oldDel = Array.isArray(src.oldCheck.state.deleted_ids) ? src.oldCheck.state.deleted_ids : [];
      applyTombstonesForSource(src.oldKey, oldDel);
    }
    const allAliasExpenses = [];
    const allAliasRefunds = [];
    for (const src of validAliasSrcs) {
      if (src.oldCheck.state.events.length > 0) {
        if (initializedFromPrimary || cur.events.length > 0 || validAliasSrcs.length > 1) {
          mergedMultipleSources = true;
        }
        for (const ev of src.oldCheck.state.events) {
          if (ev && ev.kind === "refund") allAliasRefunds.push({ sourceKey: src.oldKey, ev });
          else if (ev) allAliasExpenses.push({ sourceKey: src.oldKey, ev });
        }
      }
    }
    if (allAliasExpenses.length > 0 || allAliasRefunds.length > 0) {
      const added = mergeValidatedLocalEvents(cur, [...allAliasExpenses, ...allAliasRefunds]);
      if (added > 0) mergedEvents += added;
    }

    if (mergedEvents > 0 || mergedDeleted > 0 || migMetaChanged) {
      if (mergedEvents > 0) {
        cur.events = _ensureRefundsAfterExpenses(cur.events, mergedMultipleSources);
      }
      cur.trip_id = expectedTripId || cur.trip_id || "";
      cur.deleted_ids = [...curDeleted];
      if (Object.keys(migSources).length) cur.migrated_sources = migSources;
    }

    return {
      ok: true,
      missing: false,
      state: cur,
      allSources,
      mergedEvents,
      mergedDeleted,
      migMetaChanged,
      conflicts,
      sourceKey: firstValidSourceKey,
      primaryRaw: firstValidRaw,
    };
  }

  function _migrateLedgerKeysUnlocked(storage, cfg) {
    if (!storage || !storage.getItem || !storage.setItem) return { migrated: false, mergedEvents: 0 };
    const c = cfg || {};
    const canonicalKey = String(c.storageKey || "");
    const canonicalFxKey = canonicalKey + ":fx";
    const fxMigFlag = canonicalFxKey + ":migrated";
    if (!canonicalKey) return { migrated: false, mergedEvents: 0 };

    const canonicalCheck = inspectStorageState(storage, canonicalKey, Object.assign({}, c, { allowLegacyFallback: false }));
    if (!canonicalCheck.ok) {
      return {
        migrated: false,
        blocked: true,
        code: canonicalCheck.code,
        error: canonicalCheck.error,
        sourceKey: canonicalKey,
        mergedEvents: 0,
      };
    }

    const merged = _computeMergedLegacyLedger(storage, canonicalKey, c, canonicalCheck);
    if (!merged.ok) {
      return {
        migrated: false,
        blocked: true,
        code: merged.corruptResult.code,
        error: merged.corruptResult.error,
        sourceKey: merged.corruptResult.sourceKey,
        mergedEvents: 0,
      };
    }

    let fxMigrated = false;
    const canonicalFxMeta = _readFxMeta(storage, canonicalFxKey);
    let hasCanonicalFx = false;
    try { hasCanonicalFx = Boolean(storage.getItem(canonicalFxKey)); } catch (_) {}
    if (!canonicalFxMeta.migrated && !hasCanonicalFx) {
      for (const src of merged.allSources) {
        const oldFxKey = src.oldKey + ":fx";
        if (oldFxKey === canonicalFxKey) continue;
        const oldFxMeta = _readFxMeta(storage, oldFxKey);
        let rawFx = null;
        try { rawFx = storage.getItem(oldFxKey); } catch (_) {}
        let validFxObj = null;
        if (rawFx) {
          try {
            const parsed = JSON.parse(rawFx);
            if (parsed && parseDec(parsed.rate) && parseDec(parsed.rate).n > 0n) {
              validFxObj = parsed;
            }
          } catch (_) {}
        }
        if (validFxObj) {
          // Separate persistence from parsing and embed provenance alongside the migrated value
          // so even if the separate :fx:migrated write hits quota, provenance remains recoverable.
          const chain = [...new Set([oldFxKey, ...oldFxMeta.migratedFrom])];
          const toWrite = Object.assign({}, validFxObj, { _migrated_from: chain });
          // Quota fallback: if the provenance-carrying value does not fit, persist the compact original
          // rate object (HEAD c3c42d9 shape); the separate :fx:migrated marker still records provenance.
          for (const candidate of [toWrite, validFxObj]) {
            try {
              const wrFx = storage.setItem(canonicalFxKey, JSON.stringify(candidate));
              if (!(wrFx && typeof wrFx === "object" && (wrFx.ok === false || wrFx.persisted === false))) {
                fxMigrated = true;
                break;
              }
            } catch (_) {}
          }
          if (fxMigrated) {
            try {
              storage.setItem(fxMigFlag, JSON.stringify({ v: 1, reset: false, migrated_from: chain }));
            } catch (_) {}
          }
          break;
        } else if (!rawFx && (oldFxMeta.reset || oldFxMeta.migrated)) {
          // Successor explicitly reset its FX override (or migrated then cleared it): honor reset
          // and propagate provenance without consulting older predecessors!
          const chain = [...new Set([oldFxKey, ...oldFxMeta.migratedFrom])];
          try {
            storage.setItem(fxMigFlag, JSON.stringify({ v: 1, reset: true, migrated_from: chain }));
          } catch (_) {}
          break;
        }
      }
    } else if (hasCanonicalFx && !canonicalFxMeta.metaWritten && canonicalFxMeta.migratedFrom.length > 0) {
      // Safely retry incomplete :fx:migrated metadata write without overwriting user FX edits.
      try {
        storage.setItem(fxMigFlag, JSON.stringify({ v: 1, reset: false, migrated_from: canonicalFxMeta.migratedFrom }));
      } catch (_) {}
    }

    if (merged.mergedEvents > 0 || merged.mergedDeleted > 0 || merged.migMetaChanged) {
      if (!_trySetLedgerState(storage, canonicalKey, merged.state)) {
        const compact = _compactLedgerStateForQuota(merged.state);
        if (!(compact && _trySetLedgerState(storage, canonicalKey, compact))) {
          return { migrated: false, mergedEvents: 0, fxMigrated, conflicts: merged.conflicts || [] };
        }
      }
    }
    return {
      migrated: merged.mergedEvents > 0 || merged.mergedDeleted > 0 || fxMigrated,
      mergedEvents: merged.mergedEvents,
      mergedDeleted: merged.mergedDeleted,
      fxMigrated,
      conflicts: merged.conflicts || [],
    };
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
    const base = String(c.baseCurrency || (state && state.base_currency) || "CNY");
    const minorMap = c.minorUnits || DEFAULT_MINOR;
    const rawEvents = Array.isArray(state && state.events) ? state.events : [];
    const safeEvents = _ensureRefundsAfterExpenses(
      rawEvents.map((ev) => _maybeRecoverImpliedFx(Object.assign({}, ev), base, minorMap)),
      false
    );
    return {
      schema: String(c.draftSchema || "solo-ledger-draft/v1"),
      trip_id: String(c.tripId || (state && state.trip_id) || ""),
      base_currency: base,
      exported_at: exportedAt || new Date().toISOString(),
      events: safeEvents,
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

    const _cleanSnapField = (v) =>
      v === null || v === undefined || typeof v === "boolean" ? "" : String(v).trim();

    const checkins = [];
    for (const c of Array.isArray(p.checkins) ? p.checkins : []) {
      if (!c || !c.day_id || !c.stop_id) continue;
      if (c.state !== "visited" && c.state !== "skipped") continue;
      const rec = { day_id: String(c.day_id), stop_id: String(c.stop_id), state: c.state };
      if (typeof c.visited_at === "string" && c.visited_at.trim()) {
        rec.visited_at = c.visited_at.trim();
      }
      const sName = _cleanSnapField(c.stop_name);
      const sLocal = _cleanSnapField(c.local);
      const sAlt = _cleanSnapField(c.name);
      if (sName) rec.stop_name = sName;
      if (sAlt && sAlt !== sName && sAlt !== sLocal) rec.name = sAlt;
      if (sLocal && sLocal !== sName) rec.local = sLocal;
      if (Number.isInteger(c.data_revision)) {
        rec.data_revision = c.data_revision;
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
      const txt = String(fn.note || "").trim();
      if (!txt) continue;
      const rec = {
        day_id: String(fn.day_id),
        stop_id: String(fn.stop_id),
        note: txt,
      };
      const fnName = _cleanSnapField(fn.stop_name);
      const fnLocal = _cleanSnapField(fn.local);
      const fnAlt = _cleanSnapField(fn.name);
      if (fnName) rec.stop_name = fnName;
      if (fnAlt && fnAlt !== fnName && fnAlt !== fnLocal) rec.name = fnAlt;
      if (fnLocal && fnLocal !== fnName) rec.local = fnLocal;
      if (Number.isInteger(fn.data_revision)) {
        rec.data_revision = fn.data_revision;
      }
      fieldNotes.push(rec);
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
    const cid = _pyStrip(claimedId);
    const expected = _pyStrip(canonicalId);
    if (!cid || !expected) return true;
    if (cid === expected) return true;
    const legacies = Array.isArray(legacyTripIds) ? legacyTripIds.map(String) : [];
    if (legacies.includes(cid)) return true;
    const pubCid = safePublicTripToken(cid);
    if (pubCid && (pubCid === expected || legacies.includes(pubCid))) return true;
    const pubExp = safePublicTripToken(expected);
    if (pubExp && (cid === pubExp || pubCid === pubExp)) return true;
    return false;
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
    findMissingFxEvents,
    computeImpliedFx,
    resolveRefundQuote,
    safePublicTripToken,
    findMatchingLegacyTripIds,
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
