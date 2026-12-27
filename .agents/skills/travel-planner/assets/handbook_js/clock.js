/* Unified UTC-instant clock matching, runtime brief staleness & live queue margin. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.clock = factory();
})(function () {
  function getZoneNow(tz, nowDate) {
    const dt = nowDate instanceof Date ? nowDate : new Date(nowDate != null ? nowDate : Date.now());
    try {
      const opts = {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      };
      if (tz) opts.timeZone = tz;
      const parts = new Intl.DateTimeFormat("en-GB", opts).formatToParts(dt);
      const yr = parts.find((p) => p.type === "year")?.value || "0000";
      const mo = parts.find((p) => p.type === "month")?.value || "00";
      const da = parts.find((p) => p.type === "day")?.value || "00";
      const hh = Number(parts.find((p) => p.type === "hour")?.value || 0) % 24;
      const mm = Number(parts.find((p) => p.type === "minute")?.value || 0);
      return {
        dateStr: `${yr}-${mo}-${da}`,
        md: `${mo}/${da}`,
        mins: hh * 60 + mm,
        label: `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`,
        epochMs: dt.getTime(),
      };
    } catch (_) {
      const mo = String(dt.getMonth() + 1).padStart(2, "0");
      const da = String(dt.getDate()).padStart(2, "0");
      return {
        dateStr: `${dt.getFullYear()}-${mo}-${da}`,
        md: `${mo}/${da}`,
        mins: dt.getHours() * 60 + dt.getMinutes(),
        label: `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`,
        epochMs: dt.getTime(),
      };
    }
  }

  function parseUtcMs(iso) {
    if (!iso || typeof iso !== "string") return NaN;
    const ms = Date.parse(iso);
    return Number.isFinite(ms) ? ms : NaN;
  }

  /**
   * Find the active or next timeline item across ALL day pages using half-open [start_utc, end_utc).
   * Falls back to current-day wall-clock minutes when dates are TBD or UTC instants are absent.
   *
   * @param {Array<{id:string, dayKey:string, dayNo:number|string, label:string, startUtc?:string, endUtc?:string, startMin?:number, endMin?:number}>} allItems
   * @param {number} nowMs
   * @param {{currentDayKey:string, datedPages?:Array<{id:string, date:string, day:string|number, zone?:string}>, currentZone?:string}} opts
   */
  function findNowTarget(allItems, nowMs, opts) {
    const items = Array.isArray(allItems) ? allItems : [];
    const o = opts || {};
    const currentDayKey = String(o.currentDayKey || "day-1");
    const datedPages = Array.isArray(o.datedPages) ? o.datedPages : [];
    const clk = getZoneNow(o.currentZone || "", new Date(nowMs));

    // 1. Cross-day UTC interval matching: [start_utc, end_utc)
    const utcItems = [];
    for (const it of items) {
      const sMs = parseUtcMs(it.startUtc);
      const eMs = parseUtcMs(it.endUtc);
      if (Number.isFinite(sMs)) {
        const effEnd = Number.isFinite(eMs) && eMs > sMs ? eMs : sMs + 45 * 60000;
        utcItems.push({ item: it, sMs, eMs: effEnd });
      }
    }

    if (utcItems.length > 0) {
      // Exact half-open active match across ALL days (handles cross-midnight tail on previous day!)
      const active = utcItems.find((u) => nowMs >= u.sMs && nowMs < u.eMs);
      if (active) {
        const targetDayKey = active.item.dayKey;
        const page = datedPages.find((p) => p.id === targetDayKey);
        const dayClk = getZoneNow((page && page.zone) || o.currentZone || "", new Date(nowMs));
        return {
          item: active.item,
          dayKey: targetDayKey,
          switchedDayNo: targetDayKey !== currentDayKey ? active.item.dayNo : null,
          notTripDay: false,
          mode: "utc-active",
          clk: dayClk,
        };
      }

      // If within the trip UTC span (between earliest start - 4h and latest end), pick the earliest upcoming stop
      const sorted = utcItems.slice().sort((a, b) => a.sMs - b.sMs);
      const tripMin = sorted[0].sMs;
      const tripMax = Math.max(...sorted.map((u) => u.eMs));
      if (nowMs >= tripMin - 4 * 3600000 && nowMs < tripMax) {
        const upcoming = sorted.find((u) => u.sMs >= nowMs);
        if (upcoming) {
          const targetDayKey = upcoming.item.dayKey;
          const page = datedPages.find((p) => p.id === targetDayKey);
          const dayClk = getZoneNow((page && page.zone) || o.currentZone || "", new Date(nowMs));
          return {
            item: upcoming.item,
            dayKey: targetDayKey,
            switchedDayNo: targetDayKey !== currentDayKey ? upcoming.item.dayNo : null,
            notTripDay: false,
            mode: "utc-upcoming",
            clk: dayClk,
          };
        }
      }
    }

    // 2. Fallback: match by destination date if available, else wall-clock minutes on current day
    let dk = currentDayKey;
    let switchedDayNo = null;
    let notTripDay = false;
    const todayPage = datedPages.find((p) => {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(p.date || "")) return false;
      const pClk = getZoneNow(p.zone || o.currentZone || "", new Date(nowMs));
      return p.date === pClk.dateStr;
    });
    if (todayPage) {
      if (todayPage.id !== dk) {
        dk = todayPage.id;
        switchedDayNo = todayPage.day;
      }
    } else if (datedPages.some((p) => /^\d{4}-\d{2}-\d{2}$/.test(p.date || ""))) {
      notTripDay = true;
    }

    const dayItems = items.filter((it) => it.dayKey === dk);
    const activePage = datedPages.find((p) => p.id === dk);
    const effClk = getZoneNow((activePage && activePage.zone) || o.currentZone || "", new Date(nowMs));
    let target = dayItems.find((it) => {
      const s = Number(it.startMin);
      const en = Number(it.endMin);
      return Number.isFinite(s) && effClk.mins >= s && effClk.mins < (Number.isFinite(en) && en > s ? en : s + 60);
    });
    if (!target) {
      target =
        dayItems.find((it) => Number.isFinite(Number(it.startMin)) && Number(it.startMin) >= effClk.mins) ||
        dayItems[dayItems.length - 1] ||
        null;
    }
    return {
      item: target,
      dayKey: dk,
      switchedDayNo,
      notTripDay,
      mode: "wall-fallback",
      clk: effClk,
    };
  }

  /**
   * Compute live queue margin against an explicit UTC cutoff instant.
   * Negative delta => 已超时.
   */
  function computeQueueMargin(maxQueueUntilUtc, nowMs, lang) {
    const cutoffMs = parseUtcMs(maxQueueUntilUtc);
    if (!Number.isFinite(cutoffMs)) return null;
    const isEn = String(lang || "").trim().toLowerCase().startsWith("en");
    const diffMs = cutoffMs - nowMs;
    if (diffMs < 0) {
      const overdueMin = Math.max(1, Math.ceil(-diffMs / 60000));
      return {
        remainingMin: -overdueMin,
        overdue: true,
        state: "overdue",
        text: isEn ? `Overdue by ${overdueMin}m` : `已超时 ${overdueMin} 分钟`,
      };
    }
    const remMin = Math.floor(diffMs / 60000);
    return {
      remainingMin: remMin,
      overdue: false,
      state: remMin <= 10 ? "tight" : "ok",
      text:
        remMin === 0
          ? (isEn ? "<1m queue margin" : "排队余量 <1 分钟")
          : (isEn ? `${remMin}m queue margin` : `还能排队 ${remMin} 分钟`),
    };
  }

  /**
   * Runtime staleness evaluation for destination_brief.valid_until (YYYY-MM-DD) in destination timezone.
   */
  function isBriefStale(validUntilIso, tz, nowDate) {
    const v = String(validUntilIso || "").trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) return false;
    const todayStr = getZoneNow(tz || "", nowDate).dateStr;
    return v < todayStr;
  }

  /**
   * Format a Date as ISO-8601 with explicit local timezone offset (e.g. 2027-04-10T08:00:00+09:00)
   * so check-ins never drift to UTC date (e.g. Tokyo 08:00 JST becoming previous UTC date).
   */
  function formatLocalIso(tz, nowDate) {
    const dt = nowDate instanceof Date ? nowDate : new Date(nowDate != null ? nowDate : Date.now());
    if (Number.isNaN(dt.getTime())) return "";
    const pad2 = (n) => String(Math.floor(Math.abs(n))).padStart(2, "0");
    if (tz) {
      try {
        const parts = new Intl.DateTimeFormat("en-GB", {
          timeZone: tz,
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hour12: false,
        }).formatToParts(dt);
        const get = (t) => parts.find((p) => p.type === t)?.value || "00";
        const yr = Number(get("year"));
        const mo = Number(get("month"));
        const da = Number(get("day"));
        const hh = Number(get("hour")) % 24;
        const mm = Number(get("minute"));
        const ss = Number(get("second"));
        const asUtcMs = Date.UTC(yr, mo - 1, da, hh, mm, ss);
        const realMs = Math.floor(dt.getTime() / 1000) * 1000;
        const offMin = Math.round((asUtcMs - realMs) / 60000);
        const sign = offMin >= 0 ? "+" : "-";
        const oh = pad2(Math.abs(offMin) / 60);
        const om = pad2(Math.abs(offMin) % 60);
        return `${String(yr).padStart(4, "0")}-${pad2(mo)}-${pad2(da)}T${pad2(hh)}:${pad2(mm)}:${pad2(ss)}${sign}${oh}:${om}`;
      } catch (_) {}
    }
    const offMin = -dt.getTimezoneOffset();
    const sign = offMin >= 0 ? "+" : "-";
    const oh = pad2(Math.abs(offMin) / 60);
    const om = pad2(Math.abs(offMin) % 60);
    return `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}T${pad2(dt.getHours())}:${pad2(dt.getMinutes())}:${pad2(dt.getSeconds())}${sign}${oh}:${om}`;
  }

  /**
   * Find the day page whose ISO date (YYYY-MM-DD) matches today's local date in that day's timezone.
   */
  function findTodayDayPage(datedPages, nowMs) {
    const pages = Array.isArray(datedPages) ? datedPages : [];
    const dt = new Date(nowMs != null ? nowMs : Date.now());
    for (const p of pages) {
      if (!p || !/^\d{4}-\d{2}-\d{2}$/.test(String(p.date || ""))) continue;
      const clk = getZoneNow(p.zone || "", dt);
      if (String(p.date) === clk.dateStr) return p;
    }
    return null;
  }

  return { getZoneNow, parseUtcMs, findNowTarget, findTodayDayPage, computeQueueMargin, isBriefStale, formatLocalIso };
});
