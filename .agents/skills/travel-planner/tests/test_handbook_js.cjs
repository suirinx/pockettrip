const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const JS_DIR = path.resolve(__dirname, "..", "assets", "handbook_js");
const media = require(path.join(JS_DIR, "media.js"));
const clock = require(path.join(JS_DIR, "clock.js"));
const checkin = require(path.join(JS_DIR, "checkin.js"));
const meal = require(path.join(JS_DIR, "meal.js"));
const luggage = require(path.join(JS_DIR, "luggage.js"));
const ledger = require(path.join(JS_DIR, "ledger.js"));

function makeMemStorage(init = {}) {
  const map = new Map(Object.entries(init));
  return {
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) { map.set(k, String(v)); },
    removeItem(k) { map.delete(k); },
    _dump() { return Object.fromEntries(map.entries()); },
  };
}

function makeFakeWebLocks() {
  const tails = new Map();
  return {
    request(name, _opts, cb) {
      const prev = tails.get(name) || Promise.resolve();
      const next = prev.then(() => cb());
      tails.set(name, next.catch(() => {}));
      return next;
    },
  };
}

test("media: hydrateMedia resolves img, SVG <image>, and download links from single table", () => {
  const table = { m1: "data:image/webp;base64,AAA", m2: "data:image/webp;base64,BBB" };
  const imgEl = { dataset: { mediaId: "m1" }, src: "placeholder" };
  const svgAttrs = {};
  const svgEl = {
    getAttribute: (k) => (k === "data-media-id" ? "m2" : svgAttrs[k] || ""),
    setAttribute: (k, v) => { svgAttrs[k] = v; },
    setAttributeNS: (_ns, k, v) => { svgAttrs[k] = v; },
  };
  const aAttrs = {};
  const aEl = {
    dataset: { mediaHref: "m1" },
    setAttribute: (k, v) => { aAttrs[k] = v; },
  };
  const root = {
    querySelectorAll(sel) {
      if (sel === "img[data-media-id]") return [imgEl];
      if (sel === "image[data-media-id]") return [svgEl];
      if (sel === "a[data-media-href]") return [aEl];
      return [];
    },
  };
  const res = media.hydrateMedia(root, table);
  assert.equal(res.hydrated, 3);
  assert.equal(imgEl.src, table.m1);
  assert.equal(svgAttrs.href, table.m2);
  assert.equal(svgAttrs["xlink:href"], table.m2);
  assert.equal(aAttrs.href, table.m1);
});

test("clock: findNowTarget matches cross-midnight tail across day pages using [start, end)", () => {
  // Day 1: 2027-04-10 Asia/Tokyo (+09:00), late stop 23:50 -> next day 00:40 (UTC 14:50 -> 15:40)
  // Day 2: 2027-04-11 Asia/Tokyo (+09:00), morning stop 08:00 -> 09:00 (UTC 23:00 -> 00:00)
  const items = [
    { id: "stop-d1-1", dayKey: "day-1", dayNo: "1", label: "深夜拉面", startUtc: "2027-04-10T14:50:00Z", endUtc: "2027-04-10T15:40:00Z" },
    { id: "stop-d2-1", dayKey: "day-2", dayNo: "2", label: "早起出发", startUtc: "2027-04-10T23:00:00Z", endUtc: "2027-04-11T00:00:00Z" },
  ];
  const datedPages = [
    { id: "day-1", date: "2027-04-10", day: "1", zone: "Asia/Tokyo" },
    { id: "day-2", date: "2027-04-11", day: "2", zone: "Asia/Tokyo" },
  ];
  // User is viewing day-2 at 00:15 JST (2027-04-10T15:15:00Z) -> must switch back to day-1 late stop!
  const hit = clock.findNowTarget(items, Date.parse("2027-04-10T15:15:00Z"), {
    currentDayKey: "day-2",
    datedPages,
    currentZone: "Asia/Tokyo",
  });
  assert.equal(hit.item.id, "stop-d1-1");
  assert.equal(hit.dayKey, "day-1");
  assert.equal(hit.switchedDayNo, "1");
  assert.equal(hit.mode, "utc-active");

  // Half-open end boundary: exactly 15:40:00Z is NOT in stop-d1-1 -> matches upcoming stop-d2-1
  const atEnd = clock.findNowTarget(items, Date.parse("2027-04-10T15:40:00Z"), {
    currentDayKey: "day-1",
    datedPages,
    currentZone: "Asia/Tokyo",
  });
  assert.equal(atEnd.item.id, "stop-d2-1");
  assert.equal(atEnd.mode, "utc-upcoming");
});

test("clock: computeQueueMargin handles ok, tight, and negative overdue", () => {
  const cutoff = "2027-04-10T06:35:00Z";
  const ok = clock.computeQueueMargin(cutoff, Date.parse("2027-04-10T06:10:00Z"));
  assert.equal(ok.remainingMin, 25);
  assert.equal(ok.overdue, false);
  assert.equal(ok.state, "ok");

  const tight = clock.computeQueueMargin(cutoff, Date.parse("2027-04-10T06:28:00Z"));
  assert.equal(tight.remainingMin, 7);
  assert.equal(tight.state, "tight");

  const over = clock.computeQueueMargin(cutoff, Date.parse("2027-04-10T06:40:00Z"));
  assert.equal(over.overdue, true);
  assert.equal(over.state, "overdue");
  assert.match(over.text, /已超时/);
});

test("clock: isBriefStale recomputes against destination local date", () => {
  // 2027-04-10T16:00:00Z is already 2027-04-11 01:00 in Asia/Tokyo!
  const instant = new Date("2027-04-10T16:00:00Z");
  assert.equal(clock.isBriefStale("2027-04-10", "Asia/Tokyo", instant), true);
  assert.equal(clock.isBriefStale("2027-04-10", "UTC", instant), false);
  assert.equal(clock.isBriefStale("2027-04-11", "Asia/Tokyo", instant), false);
});

test("checkin: legacy boolean never fabricates visited_at; new toggle records timestamp", () => {
  const legacy = checkin.normalizeCheckinEntry(true);
  assert.deepEqual(legacy, { state: "visited" });
  assert.equal("visited_at" in legacy, false);

  const t1 = checkin.toggleStopDone({}, "d1-s01", "2027-04-10T09:30:00+09:00");
  assert.equal(t1.nowDone, true);
  assert.deepEqual(t1.doneMap["d1-s01"], { state: "visited", visited_at: "2027-04-10T09:30:00+09:00" });

  const t2 = checkin.toggleStopDone(t1.doneMap, "d1-s01", "2027-04-10T09:35:00+09:00");
  assert.equal(t2.nowDone, false);
  assert.equal(t2.doneMap["d1-s01"], undefined);
});

test("meal: selecting 2nd restaurant updates navUrl, unselecting resets navUrl to baseNavUrl", () => {
  const rows = [
    { candId: "c01", pickName: "一兰拉面", pickNav: "https://maps.google.com/?destination=ichiran" },
    { candId: "c02", pickName: "无敌家", pickNav: "https://maps.google.com/?destination=mutekiya" },
  ];
  const meta = { baseLabel: "午餐 · 新宿", baseNavUrl: rows[0].pickNav };

  const sel = meal.toggleMealChoice({}, "d1-m01", 1, "c02");
  const st2 = meal.computeMealCardState(meta, rows, sel.mealChoices["d1-m01"], false);
  assert.equal(st2.hasChoice, true);
  assert.equal(st2.navUrl, rows[1].pickNav);

  const unsel = meal.toggleMealChoice(sel.mealChoices, "d1-m01", 1, "c02");
  const stReset = meal.computeMealCardState(meta, rows, unsel.mealChoices["d1-m01"], false);
  assert.equal(stReset.hasChoice, false);
  assert.equal(stReset.navUrl, rows[0].pickNav);
  assert.equal(stReset.label, "午餐 · 新宿");
});

test("luggage: exact 6999/7000/7001g boundaries, qty & unknown-weight rule", () => {
  const items = [
    { pid: "sh-1", name: "点心盒", weight_g: 999 },
    { pid: "sh-2", name: "抹茶粉", weight_g: 1 },
    { pid: "sh-3", name: "手办", weight_g: null },
  ];
  // 6000 + 999 = 6999g vs 7000g
  const s6999 = luggage.computeCarryOnState(items, { "sh-1": 1 }, { cabinLimitKg: 7, baseBagG: 6000 });
  assert.equal(s6999.totalKnownG, 6999);
  assert.equal(s6999.remainingG, 1);
  assert.equal(s6999.isOverweight, false);

  // 6000 + 999 + 1 = 7000g vs 7000g
  const s7000 = luggage.computeCarryOnState(items, { "sh-1": 1, "sh-2": 1 }, { cabinLimitKg: 7, baseBagG: 6000 });
  assert.equal(s7000.totalKnownG, 7000);
  assert.equal(s7000.remainingG, 0);
  assert.equal(s7000.isOverweight, false);

  // 6000 + 999 + 2 = 7001g vs 7000g
  const s7001 = luggage.computeCarryOnState(items, { "sh-1": 1, "sh-2": 2 }, { cabinLimitKg: 7, baseBagG: 6000 });
  assert.equal(s7001.totalKnownG, 7001);
  assert.equal(s7001.overweightG, 1);
  assert.equal(s7001.isOverweight, true);
  assert.equal(s7001.heaviest.pid, "sh-1");

  // Unknown weight item bought -> remainingG MUST be null (never fake safe margin)
  const sUnk = luggage.computeCarryOnState(items, { "sh-1": 1, "sh-3": 1 }, { cabinLimitKg: 7, baseBagG: 1000 });
  assert.equal(sUnk.unknownCount, 1);
  assert.equal(sUnk.remainingG, null);
  assert.equal(sUnk.status, "unknown");
});

test("ledger: Web Locks serializes two-tab commits, prevents over-refund & no resurrection", async () => {
  const storage = makeMemStorage();
  const locks = makeFakeWebLocks();
  const key = "travel:trp_test:solo-ledger:v1";
  const cfg = { tripId: "trp_test", baseCurrency: "CNY" };

  const ev1 = { event_id: "m-exp1", ts: "2027-04-10T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", base_amount_minor: 5000, category: "餐饮", note: "拉面", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };
  const ev2 = { event_id: "m-exp2", ts: "2027-04-10T02:00:00Z", kind: "expense", amount_minor: 500, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", base_amount_minor: 2500, category: "交通", note: "地铁", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };

  // Two tabs concurrently add ev1 & ev2
  const [r1, r2] = await Promise.all([
    ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: ev1 }, { locks }),
    ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: ev2 }, { locks }),
  ]);
  assert.equal(r1.ok, true);
  assert.equal(r2.ok, true);
  assert.equal(r1.degraded, false);
  const afterBoth = ledger.loadStateFromStorage(storage, key, cfg);
  assert.equal(afterBoth.events.length, 2);

  // Two tabs concurrently try to refund 600 JPY each on 1000 JPY ev1 -> only 1st can succeed!
  const refA = { ...ev1, event_id: "m-refA", kind: "refund", amount_minor: 600, reverses_event_id: "m-exp1" };
  const refB = { ...ev1, event_id: "m-refB", kind: "refund", amount_minor: 600, reverses_event_id: "m-exp1" };
  const [rrA, rrB] = await Promise.all([
    ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: refA }, { locks }),
    ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: refB }, { locks }),
  ]);
  assert.equal(rrA.ok, true);
  assert.equal(rrB.ok, false);

  // Undo ev2 -> tombstoned; re-adding ev2 is blocked (never resurrected)
  const u2 = await ledger.commitLedgerMutation(storage, key, cfg, { type: "undo", eventId: "m-exp2" }, { locks });
  assert.equal(u2.ok, true);
  const resAdd = await ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: ev2 }, { locks });
  assert.equal(resAdd.ok, false);

  // Degraded mode when Web Locks unsupported
  const deg = await ledger.commitLedgerMutation(storage, key, cfg, { type: "add", event: { ...ev2, event_id: "m-exp3" } }, { locks: null });
  assert.equal(deg.ok, true);
  assert.equal(deg.degraded, true);
  assert.ok(deg.degradedReason.length > 5);
});

test("ledger: legacy_trip_ids migration & trip-pack/v1 contract §6", () => {
  const oldKey = "travel:t-7817802690:solo-ledger:v1";
  const newKey = "travel:trp_abc123:solo-ledger:v1";
  const ev = { event_id: "m-old1", ts: "2027-04-10T01:00:00Z", kind: "expense", amount_minor: 800, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", base_amount_minor: 4000, category: "餐饮", note: "寿司", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };
  const storage = makeMemStorage({
    [oldKey]: JSON.stringify({ schema: "solo-ledger-draft/v1", trip_id: "t-7817802690", base_currency: "CNY", events: [ev] }),
    [oldKey + ":fx"]: JSON.stringify({ rate: "0.048", as_of: "2027-04-10" }),
  });

  const mig = ledger.migrateLedgerKeys(storage, {
    tripId: "trp_abc123",
    storageKey: newKey,
    baseCurrency: "CNY",
    legacyTripIds: ["t-7817802690"],
  });
  assert.equal(mig.migrated, true);
  assert.equal(mig.mergedEvents, 1);
  assert.equal(mig.fxMigrated, true);

  const state = ledger.loadStateFromStorage(storage, newKey, { tripId: "trp_abc123", baseCurrency: "CNY" });
  const pack = ledger.buildTripPack({
    tripId: "trp_abc123",
    dataRevision: 3,
    exportedAt: "2027-04-14T03:00:00Z",
    baseCurrency: "CNY",
    ledgerState: state,
    checkins: [
      { day_id: "d1", stop_id: "s01", state: "visited", visited_at: "2027-04-10T09:30:00+09:00" },
      { day_id: "d1", stop_id: "s02", state: "visited" },
    ],
    mealChoices: [{ day_id: "d1", meal_id: "m01", cand_id: "c02" }],
    purchases: [{ item_id: "sh-01", qty: 2 }],
    flownFlightIds: ["flt-01"],
  });
  assert.equal(pack.schema, "trip-pack/v1");
  assert.equal(pack.trip_id, "trp_abc123");
  assert.equal(pack.data_revision, 3);
  assert.equal(pack.ledger.schema, "solo-ledger-draft/v1");
  assert.equal("deleted_ids" in pack.ledger, false);
  assert.equal(pack.ledger.events.length, 1);
  assert.equal(pack.checkins.length, 2);
  assert.equal("visited_at" in pack.checkins[1], false);
  assert.deepEqual(pack.meal_choices, [{ day_id: "d1", meal_id: "m01", cand_id: "c02" }]);
  assert.deepEqual(pack.purchases, [{ item_id: "sh-01", qty: 2 }]);
  assert.deepEqual(pack.flown_flight_ids, ["flt-01"]);
});

test("P0-01 ledger: refuses writes on corrupt JSON, currency mismatch, or trip_id mismatch & preserves raw bytes", async () => {
  const locks = makeFakeWebLocks();
  const key = "travel:trp_A:solo-ledger:v1";
  const cfgA = { tripId: "trp_A", baseCurrency: "CNY" };
  const newEv = { event_id: "m-new", ts: "2027-04-10T03:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", base_amount_minor: 500, category: "餐饮", note: "新", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };

  // Repro 1: truncated JSON
  const rawTrunc = '{"schema":"solo-ledger-draft/v1","events":[{"event_id":"m-1"';
  const st1 = makeMemStorage({ [key]: rawTrunc });
  const r1 = await ledger.commitLedgerMutation(st1, key, cfgA, { type: "add", event: newEv }, { locks });
  assert.equal(r1.ok, false);
  assert.equal(r1.blocked, true);
  assert.equal(r1.code, "corrupt_json");
  assert.equal(r1.rawBackup, rawTrunc);
  assert.equal(st1.getItem(key), rawTrunc);

  // Repro 2: existing USD ledger vs current CNY config
  const rawUsd = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_A",
    base_currency: "USD",
    events: [{ event_id: "m-usd1", ts: "2027-04-10T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "USD", fx_to_base: "1", base_currency: "USD", base_amount_minor: 1000, category: "餐饮", note: "", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" }],
  });
  const st2 = makeMemStorage({ [key]: rawUsd });
  const r2 = await ledger.commitLedgerMutation(st2, key, cfgA, { type: "add", event: newEv }, { locks });
  assert.equal(r2.ok, false);
  assert.equal(r2.blocked, true);
  assert.equal(r2.code, "currency_mismatch");
  assert.equal(st2.getItem(key), rawUsd);

  // Repro 3: existing ledger owned by trip B vs current trip A
  const rawB = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_B",
    base_currency: "CNY",
    events: [{ event_id: "m-b1", ts: "2027-04-10T01:00:00Z", kind: "expense", amount_minor: 800, currency: "CNY", fx_to_base: "1", base_currency: "CNY", base_amount_minor: 800, category: "交通", note: "", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" }],
  });
  const st3 = makeMemStorage({ [key]: rawB });
  const r3 = await ledger.commitLedgerMutation(st3, key, cfgA, { type: "add", event: newEv }, { locks });
  assert.equal(r3.ok, false);
  assert.equal(r3.blocked, true);
  assert.equal(r3.code, "trip_id_mismatch");
  assert.equal(st3.getItem(key), rawB);

  // Repro 4: migrateLedgerKeysLocked uses Web Lock and refuses to clobber corrupt canonical storage
  let lockUsed = "";
  const spyLocks = {
    request(name, opts, cb) { lockUsed = name; return locks.request(name, opts, cb); },
  };
  const migBlocked = await ledger.migrateLedgerKeysLocked(
    st1,
    { tripId: "trp_A", storageKey: key, baseCurrency: "CNY", legacyTripIds: ["t-legacy1"] },
    { locks: spyLocks }
  );
  assert.equal(lockUsed, "travel-ledger:" + key);
  assert.equal(migBlocked.blocked, true);
  assert.equal(st1.getItem(key), rawTrunc);
});

test("P1-03 & P2: composite entity keys isolate D1/D2 same stop_id & formatLocalIso preserves Tokyo local date", () => {
  const k1 = checkin.makeEntityKey("d1", "stop", "hotel");
  const k2 = checkin.makeEntityKey("d2", "stop", "hotel");
  const km = checkin.makeEntityKey("d1", "meal", "hotel");
  assert.notEqual(k1, k2);
  assert.notEqual(k1, km);

  // 2027-04-09T23:00:00Z is 2027-04-10 08:00:00+09:00 in Asia/Tokyo (must NOT become 2027-04-09!)
  const localIso = clock.formatLocalIso("Asia/Tokyo", new Date("2027-04-09T23:00:00Z"));
  assert.equal(localIso, "2027-04-10T08:00:00+09:00");
});

test("P0-C3 ledger: duplicate event_id is blocked (1 undo NEVER deletes 2 events) & corrupt state refuses draft/trip-pack export", async () => {
  const locks = makeFakeWebLocks();
  const key = "travel:trp_C3:solo-ledger:v1";
  const cfg = { tripId: "trp_C3", baseCurrency: "CNY" };

  // Astra counterexample 1: two events share the exact same event_id (400 & 900 cents)
  const dupEv1 = { event_id: "m-dup-01", ts: "2027-04-10T01:00:00Z", kind: "expense", amount_minor: 400, currency: "CNY", fx_to_base: "1", base_currency: "CNY", base_amount_minor: 400, category: "餐饮", note: "早餐", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };
  const dupEv2 = { event_id: "m-dup-01", ts: "2027-04-10T02:00:00Z", kind: "expense", amount_minor: 900, currency: "CNY", fx_to_base: "1", base_currency: "CNY", base_amount_minor: 900, category: "交通", note: "地铁", linked_entity_id: "", reverses_event_id: "", source: "mobile_draft" };
  const rawDup = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_C3",
    base_currency: "CNY",
    events: [dupEv1, dupEv2],
  });
  const storage = makeMemStorage({ [key]: rawDup });

  const inspected = ledger.inspectStorageState(storage, key, cfg);
  assert.equal(inspected.ok, false);
  assert.equal(inspected.code, "duplicate_event_id");
  assert.equal(inspected.raw, rawDup);

  // Attempting undo via commitLedgerMutation MUST be blocked and leave storage byte-identical
  const undoRes = await ledger.commitLedgerMutation(storage, key, cfg, { type: "undo", eventId: "m-dup-01" }, { locks });
  assert.equal(undoRes.ok, false);
  assert.equal(undoRes.blocked, true);
  assert.equal(undoRes.code, "duplicate_event_id");
  assert.equal(storage.getItem(key), rawDup);

  // Defense-in-depth: direct applyLedgerOp with duplicate event_id also refuses undo
  const directUndo = ledger.applyLedgerOp({ events: [dupEv1, dupEv2], deleted_ids: [] }, { type: "undo", eventId: "m-dup-01" }, cfg);
  assert.equal(directUndo.ok, false);
  assert.equal(directUndo.blocked, true);

  // Astra counterexample 2: corrupt/blocked state MUST NEVER export fake empty ledger draft or trip-pack/v1
  const corruptState = ledger.loadStateFromStorage(storage, key, cfg);
  assert.equal(ledger.isStateBlocked(corruptState), true);
  assert.equal(corruptState._corruptRaw, rawDup);
  assert.throws(
    () => ledger.exportLedgerDraft(corruptState, cfg),
    (err) => Boolean(err && err.blocked === true && err.code === "duplicate_event_id")
  );
  assert.throws(
    () =>
      ledger.buildTripPack({
        tripId: "trp_C3",
        dataRevision: 1,
        baseCurrency: "CNY",
        ledgerState: corruptState,
        checkins: [],
        mealChoices: [],
        purchases: [],
        flownFlightIds: [],
      }),
    (err) => Boolean(err && err.blocked === true)
  );
});

test("P1 meal: assignCandidateIds avoids explicit vs derived cand_id collision", () => {
  // Astra counterexample: pick #1 has explicit "lunch-c02", pick #2 has no ID
  const ids = meal.assignCandidateIds(
    [
      { cand_id: "lunch-c02", name: "A店" },
      { name: "B店" },
      { name: "C店" },
    ],
    "lunch"
  );
  assert.deepEqual(ids, ["lunch-c02", "lunch-c03", "lunch-c04"]);
  assert.equal(new Set(ids).size, ids.length);

  // Also works when pick #1 has no ID and pick #2 explicitly claims "lunch-c01"
  const ids2 = meal.assignCandidateIds(
    [
      { name: "A店" },
      { cand_id: "lunch-c01", name: "B店" },
    ],
    "lunch"
  );
  assert.deepEqual(ids2, ["lunch-c02", "lunch-c01"]);
  assert.equal(new Set(ids2).size, ids2.length);
});

test("Micro-feature 1 checkin: toggleStopSkipped advances Next-Up and exports state=skipped without visited_at", () => {
  const items = [
    { stopKey: "d1:stop:d1-s01", label: "S1" },
    { stopKey: "d1:stop:d1-s02", label: "S2 (optional)" },
    { stopKey: "d1:stop:d1-s03", label: "S3" },
  ];
  let dm = {};
  dm = checkin.toggleStopDone(dm, "d1:stop:d1-s01", "2027-04-10T09:00:00+09:00").doneMap;
  assert.equal(checkin.findNextUpItem(items, dm).stopKey, "d1:stop:d1-s02");

  // Skip optional stop S2 -> Next-Up immediately advances to S3
  const sk = checkin.toggleStopSkipped(dm, "d1:stop:d1-s02");
  dm = sk.doneMap;
  assert.equal(sk.nowSkipped, true);
  assert.deepEqual(dm["d1:stop:d1-s02"], { state: "skipped" });
  assert.equal("visited_at" in dm["d1:stop:d1-s02"], false);
  assert.equal(checkin.getStopState(dm, "d1:stop:d1-s02"), "skipped");
  assert.equal(checkin.findNextUpItem(items, dm).stopKey, "d1:stop:d1-s03");

  // Switching skipped -> visited cleanly records visited_at
  const vis = checkin.toggleStopDone(dm, "d1:stop:d1-s02", "2027-04-10T10:30:00+09:00");
  assert.equal(vis.state, "visited");
  assert.equal(vis.doneMap["d1:stop:d1-s02"].visited_at, "2027-04-10T10:30:00+09:00");

  // Clear restores pending
  const clr = checkin.clearStopState(dm, "d1:stop:d1-s02");
  assert.equal(clr.doneMap["d1:stop:d1-s02"], undefined);
  assert.equal(checkin.findNextUpItem(items, clr.doneMap).stopKey, "d1:stop:d1-s02");

  // trip-pack/v1 preserves state:"skipped"
  const pack = ledger.buildTripPack({
    tripId: "trp_skip",
    dataRevision: 1,
    baseCurrency: "CNY",
    ledgerState: ledger.freshState({ tripId: "trp_skip", baseCurrency: "CNY" }),
    checkins: [
      { day_id: "d1", stop_id: "d1-s01", state: "visited", visited_at: "2027-04-10T09:00:00+09:00" },
      { day_id: "d1", stop_id: "d1-s02", state: "skipped" },
    ],
    mealChoices: [],
    purchases: [],
    flownFlightIds: [],
  });
  assert.deepEqual(pack.checkins[1], { day_id: "d1", stop_id: "d1-s02", state: "skipped" });
});

test("P0-D ledger: buildTripPack exports flown_flights route snapshots alongside flown_flight_ids", () => {
  const pack = ledger.buildTripPack({
    tripId: "trp_flt",
    dataRevision: 3,
    baseCurrency: "CNY",
    ledgerState: ledger.freshState({ tripId: "trp_flt", baseCurrency: "CNY" }),
    checkins: [],
    mealChoices: [],
    purchases: [],
    flownFlightIds: ["flt-01"],
    flownFlights: [
      { flight_id: "flt-01", origin: "pvg", destination: "hnd", dep_date: "2027-04-10", flight_no: "nh920" },
    ],
  });
  assert.deepEqual(pack.flown_flight_ids, ["flt-01"]);
  assert.deepEqual(pack.flown_flights, [
    { flight_id: "flt-01", origin: "PVG", destination: "HND", dep_date: "2027-04-10", flight_no: "NH920" },
  ]);
});
