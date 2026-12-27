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
const i18n = require(path.join(JS_DIR, "i18n.js"));
const storage = require(path.join(JS_DIR, "storage.js"));
const router = require(path.join(JS_DIR, "router.js"));
const tripPack = require(path.join(JS_DIR, "trip_pack.js"));
const search = require(path.join(JS_DIR, "search.js"));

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

test("v5.1 router: #day-1/#day-2 resolve to exact pages and #main-content never blanks active page", () => {
  const pages = ["overview", "day-1", "day-2", "map-view", "shopping", "prep"];
  assert.deepEqual(router.resolveHashTarget("#day-1", pages), { pageId: "day-1", scrollTargetId: null, isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#day-2", pages), { pageId: "day-2", scrollTargetId: null, isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#overview", pages), { pageId: "overview", scrollTargetId: null, isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#main-content", pages), { pageId: null, scrollTargetId: "main-content", isSkipLink: true });
  assert.deepEqual(router.resolveHashTarget("#stop-d2-3", pages), { pageId: "day-2", scrollTargetId: "stop-d2-3", isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#d2-alts", pages), { pageId: "day-2", scrollTargetId: "d2-alts", isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#prep-flights", pages), { pageId: "prep", scrollTargetId: "prep-flights", isSkipLink: false });
  assert.deepEqual(router.resolveHashTarget("#nonexistent-anchor", pages), { pageId: "overview", scrollTargetId: null, isSkipLink: false });
});

test("v5.1 storage: handles throwing getter (session-only) and QuotaExceededError without silently dropping dirty edits", () => {
  // 1) Restricted window.localStorage getter throwing SecurityError
  const statuses = [];
  const restricted = storage.createSafeStorage(
    () => {
      const err = new Error("Access is denied");
      err.name = "SecurityError";
      throw err;
    },
    { onStatusChange: (s) => statuses.push(s.status) }
  );
  assert.equal(restricted.getStatus().status, "session-only");
  assert.equal(restricted.isBackingAvailable(), false);
  const wRes = restricted.setItem("k1", JSON.stringify({ done: true }));
  assert.equal(wRes.persisted, false);
  assert.equal(restricted.getItem("k1"), JSON.stringify({ done: true }));

  // 2) QuotaExceededError on write: dirty memory value MUST win over stale backing store on read
  const raw = makeMemStorage({ stops: '{"d1:stop:s1":"done"}' });
  let failWrites = false;
  const quotaStore = {
    getItem: (k) => raw.getItem(k),
    removeItem: (k) => raw.removeItem(k),
    setItem: (k, v) => {
      if (failWrites) {
        const err = new Error("Quota exceeded");
        err.name = "QuotaExceededError";
        throw err;
      }
      raw.setItem(k, v);
    },
  };
  const safe = storage.createSafeStorage(quotaStore);
  assert.equal(safe.getStatus().status, "saved");
  failWrites = true;
  const qRes = safe.setItem("stops", '{"d1:stop:s1":"done","d1:stop:s2":"done"}');
  assert.equal(qRes.ok, false);
  assert.equal(qRes.status, "quota-exceeded");
  assert.equal(safe.hasDirtyKeys(), true);
  // Reading back MUST return the dirty in-memory edit, NOT the stale underlying storage value!
  assert.equal(safe.getItem("stops"), '{"d1:stop:s1":"done","d1:stop:s2":"done"}');
});

test("v5.1 storage: strict ledger adapter prevents multi-tab quota data loss & blocks unreadable storage", async () => {
  // 1) Two-tab quota recovery: Tab A hits quota adding A -> Tab B commits B -> space frees -> Tab A commits C.
  //    Resulting durable ledger MUST contain B and C (never lose Tab B's commit!).
  const backing = new Map();
  let tabAQuotaFail = true;
  const tabARaw = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => {
      if (tabAQuotaFail) {
        const err = new Error("Quota exceeded");
        err.name = "QuotaExceededError";
        throw err;
      }
      backing.set(k, String(v));
    },
    removeItem: (k) => backing.delete(k),
  };
  const tabBRaw = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => backing.set(k, String(v)),
    removeItem: (k) => backing.delete(k),
  };

  const tabAStatuses = [];
  const tabAStorage = storage.createStrictLedgerStorage(() => tabARaw, {
    onStatusChange: (s) => tabAStatuses.push(s.status),
  });
  const tabBStorage = storage.createStrictLedgerStorage(() => tabBRaw);

  let lockChain = Promise.resolve();
  const sharedLocks = {
    request: (_name, _opts, fn) => {
      const next = lockChain.then(() => fn());
      lockChain = next.catch(() => {});
      return next;
    },
  };
  const cfg = { tripId: "trp_2tab", baseCurrency: "USD" };
  const key = "travel:trp_2tab:solo-ledger:v1";
  const mkEv = (id, amt) => ({
    event_id: id,
    ts: "2027-04-10T10:00:00Z",
    kind: "expense",
    amount_minor: amt,
    currency: "USD",
    fx_to_base: "1",
    base_currency: "USD",
    base_amount_minor: amt,
    category: "Food",
    note: id,
  });

  // Tab A fails with QuotaExceededError -> MUST propagate storageError:true and NOT leave dirty shadow
  const rA1 = await ledger.commitLedgerMutation(tabAStorage, key, cfg, { type: "add", event: mkEv("ev_A", 500) }, { locks: sharedLocks });
  assert.equal(rA1.ok, false);
  assert.equal(rA1.storageError, true);
  assert.ok(tabAStatuses.includes("quota-exceeded"));

  // Tab B durably commits event B
  const rB = await ledger.commitLedgerMutation(tabBStorage, key, cfg, { type: "add", event: mkEv("ev_B", 900) }, { locks: sharedLocks });
  assert.equal(rB.ok, true);

  // Quota clears; Tab A commits event C -> MUST reconcile live durable state [B] -> [B, C]
  tabAQuotaFail = false;
  const rC = await ledger.commitLedgerMutation(tabAStorage, key, cfg, { type: "add", event: mkEv("ev_C", 700) }, { locks: sharedLocks });
  assert.equal(rC.ok, true);
  const persisted = JSON.parse(backing.get(key));
  assert.deepEqual(
    persisted.events.map((e) => e.event_id),
    ["ev_B", "ev_C"]
  );

  // 2) Unreadable storage (getItem throws SecurityError) MUST block ledger writes (never treat as empty!)
  let writeAttempted = false;
  const unreadableRaw = {
    getItem: () => {
      const err = new Error("Read denied");
      err.name = "SecurityError";
      throw err;
    },
    setItem: () => {
      writeAttempted = true;
    },
  };
  const unreadableStorage = storage.createStrictLedgerStorage(() => unreadableRaw);
  const rBlock = await ledger.commitLedgerMutation(unreadableStorage, key, cfg, { type: "add", event: mkEv("ev_X", 100) }, { locks: sharedLocks });
  assert.equal(rBlock.ok, false);
  assert.equal(rBlock.blocked, true);
  assert.equal(rBlock.code, "storage_unreadable");
  assert.equal(writeAttempted, false);
});

test("v5.1 trip_pack: full checkin -> export -> import -> getStopState -> re-export round-trip + strict identity validation", () => {
  // Start from real checkin module state
  let doneMap = {};
  doneMap = checkin.toggleStopDone(doneMap, "d1:stop:d1-s01", "2027-04-10T09:15:00+09:00").doneMap;
  doneMap = checkin.toggleStopSkipped(doneMap, "d1:stop:d1-s02").doneMap;

  const toCheckinsList = (dm) => [
    { day_id: "d1", stop_id: "d1-s01", ...checkin.normalizeCheckinEntry(dm["d1:stop:d1-s01"]) },
    { day_id: "d1", stop_id: "d1-s02", ...checkin.normalizeCheckinEntry(dm["d1:stop:d1-s02"]) },
  ];

  const exported = ledger.buildTripPack({
    tripId: "trp_roundtrip",
    dataRevision: 2,
    baseCurrency: "USD",
    ledgerState: {
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_roundtrip",
      base_currency: "USD",
      events: [{ event_id: "ev_1", kind: "expense", amount_minor: 1500, currency: "USD", category: "food" }],
    },
    checkins: toCheckinsList(doneMap),
    mealChoices: [{ day_id: "d1", meal_id: "d1-m01", cand_id: "d1-m01-c02" }],
    purchases: [{ item_id: "shop-01", qty: 2 }],
    flownFlightIds: ["flt-01"],
  });

  const parsed = tripPack.parseImportPayload(JSON.stringify(exported), { tripId: "trp_roundtrip", baseCurrency: "USD" });
  assert.equal(parsed.ok, true);
  assert.equal(parsed.kind, "trip-pack");
  assert.equal(parsed.ledgerEvents.length, 1);
  assert.equal(parsed.checkins.length, 2);

  // Restore into empty doneMap -> MUST interoperate with checkin.getStopState & re-export cleanly!
  const ci = tripPack.mergeRestoredCheckins({}, parsed.checkins);
  assert.equal(ci.applied, 2);
  assert.deepEqual(ci.doneMap["d1:stop:d1-s01"], { state: "visited", visited_at: "2027-04-10T09:15:00+09:00" });
  assert.deepEqual(ci.doneMap["d1:stop:d1-s02"], { state: "skipped" });
  assert.equal(checkin.getStopState(ci.doneMap, "d1:stop:d1-s01"), "visited");
  assert.equal(checkin.getStopState(ci.doneMap, "d1:stop:d1-s02"), "skipped");

  // Re-export after restore preserves both check-ins intact
  const reExported = ledger.buildTripPack({
    tripId: "trp_roundtrip",
    dataRevision: 2,
    baseCurrency: "USD",
    ledgerState: exported.ledger,
    checkins: toCheckinsList(ci.doneMap),
  });
  assert.deepEqual(reExported.checkins, exported.checkins);

  // Legacy state='done' in external payload also normalizes to 'visited'
  const legCi = tripPack.mergeRestoredCheckins({}, [{ day_id: "d1", stop_id: "d1-s03", state: "done", visited_at: "2027-04-10T11:00:00+09:00" }]);
  assert.equal(checkin.getStopState(legCi.doneMap, "d1:stop:d1-s03"), "visited");

  const ml = tripPack.mergeRestoredMeals({}, parsed.mealChoices);
  assert.equal(ml.applied, 1);
  assert.equal(ml.mealChoices["d1:meal:d1-m01"], "d1-m01-c02");

  const pu = tripPack.mergeRestoredPurchases({}, parsed.purchases);
  assert.equal(pu.applied, 1);
  assert.equal(pu.shopBought["shop-01"], 2);

  // Strict outer + nested identity & currency rejections
  const badTid = tripPack.parseImportPayload(JSON.stringify(exported), { tripId: "trp_other", baseCurrency: "USD" });
  assert.equal(badTid.ok, false);
  assert.equal(badTid.code, "trip_id_mismatch");

  const badCur = tripPack.parseImportPayload(JSON.stringify(exported), { tripId: "trp_roundtrip", baseCurrency: "CNY" });
  assert.equal(badCur.ok, false);
  assert.equal(badCur.code, "currency_mismatch");

  // Outer trip_id matches, but nested ledger.trip_id belongs to another trip -> MUST REJECT!
  const crossLedgerPack = JSON.parse(JSON.stringify(exported));
  crossLedgerPack.ledger.trip_id = "trp_other_trip";
  const badInner = tripPack.parseImportPayload(JSON.stringify(crossLedgerPack), { tripId: "trp_roundtrip", baseCurrency: "USD" });
  assert.equal(badInner.ok, false);
  assert.equal(badInner.code, "trip_id_mismatch");

  // Missing outer trip_id -> MUST REJECT!
  const missingOuter = JSON.parse(JSON.stringify(exported));
  delete missingOuter.trip_id;
  const badMissingOuter = tripPack.parseImportPayload(JSON.stringify(missingOuter), { tripId: "trp_roundtrip", baseCurrency: "USD" });
  assert.equal(badMissingOuter.ok, false);
  assert.equal(badMissingOuter.code, "trip_id_mismatch");

  // Missing inner ledger.trip_id -> MUST REJECT!
  const missingInner = JSON.parse(JSON.stringify(exported));
  delete missingInner.ledger.trip_id;
  const badMissingInner = tripPack.parseImportPayload(JSON.stringify(missingInner), { tripId: "trp_roundtrip", baseCurrency: "USD" });
  assert.equal(badMissingInner.ok, false);
  assert.equal(badMissingInner.code, "trip_id_mismatch");
});

test("v5.1 i18n & clock: English queue margin and provider label localization", () => {
  const tEn = i18n.createTranslator("en");
  assert.equal(tEn("copied", { text: "Shibuya" }), "Copied: Shibuya");
  assert.equal(i18n.localizeProviderLabel("Google 地图", "en"), "Google Maps");
  assert.equal(i18n.localizeProviderLabel("高德地图", "en"), "Amap");
  assert.equal(i18n.localizeProviderLabel("Google 地图", "zh"), "Google 地图");

  const now = Date.parse("2027-04-10T03:00:00Z");
  assert.equal(clock.computeQueueMargin("2027-04-10T03:25:00Z", now, "en").text, "25m queue margin");
  assert.equal(clock.computeQueueMargin("2027-04-10T02:50:00Z", now, "en").text, "Overdue by 10m");
  assert.equal(clock.computeQueueMargin("2027-04-10T03:25:00Z", now, "zh").text, "还能排队 25 分钟");

  // Poster, hotspot, luggage, and progress-only Trip Pack EN keys contain zero CJK
  const cjk = /[\u4e00-\u9fff]/;
  for (const key of [
    "poster_btn_to_full", "poster_hint_map", "leg_nav_to", "leg_jump_card",
    "lug_stat_over", "lug_note_over", "lug_note_unknown", "lug_note_empty",
    "export_pack_progress_only_ok", "import_done_pack_progress_only", "import_persist_warn",
  ]) {
    const val = tEn(key, { n: 2, dest: "Senso-ji", known: "6.5kg", limit: 7, over: "500g", count: 1, checkins: 1, meals: 1, purchases: 1 });
    assert.equal(cjk.test(val), false, `EN key ${key} leaked CJK: ${val}`);
  }
});

test("Astra R2 P0 #4: two-tab trip-pack import live-merges all 4 progress types, skips empty sections & propagates write errors", async () => {
  const backing = new Map();
  const writes = [];
  const rawStore = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => {
      writes.push(k);
      backing.set(k, String(v));
    },
    removeItem: (k) => backing.delete(k),
  };
  let lockChain = Promise.resolve();
  const sharedLocks = {
    request: (_name, _opts, fn) => {
      const next = lockChain.then(() => fn());
      lockChain = next.catch(() => {});
      return next;
    },
  };
  const keys = {
    doneKey: "chk-stops",
    mealChoiceKey: "chk-meals",
    shopKey: "chk-shop",
    flownKey: "chk-flown",
    lockName: "travel-progress:test",
  };

  // Tab A boots with empty local maps; Tab B later commits check-in, meal, purchase & flown flight to shared durable storage!
  const tabAStaleMaps = { doneStops: {}, mealChoices: {}, shopSaved: {}, flownSaved: {} };
  backing.set(keys.doneKey, JSON.stringify({ "d1:stop:s2": { state: "visited", visited_at: "2027-04-10T11:00:00+09:00" } }));
  backing.set(keys.mealChoiceKey, JSON.stringify({ "d1:meal:m1": "m1-c2" }));
  backing.set(keys.shopKey, JSON.stringify({ "sh-02": 3 }));
  backing.set(keys.flownKey, JSON.stringify({ "flt-01": { flight_id: "flt-01", origin: "PVG", destination: "HND" } }));

  // 1) Tab A imports a valid trip-pack with EMPTY progress sections -> ZERO rewrites, Tab B edits 100% preserved!
  const emptyParsed = tripPack.parseImportPayload(
    JSON.stringify({
      schema: "trip-pack/v1",
      trip_id: "trp_2tab",
      ledger: { schema: "solo-ledger-draft/v1", trip_id: "trp_2tab", base_currency: "USD", events: [] },
      checkins: [],
      meal_choices: [],
      purchases: [],
      flown_flight_ids: [],
      flown_flights: [],
    }),
    { tripId: "trp_2tab", baseCurrency: "USD" }
  );
  assert.equal(emptyParsed.ok, true);
  const resEmpty = await tripPack.commitProgressRestoreLocked(rawStore, keys, emptyParsed, {
    locks: sharedLocks,
    currentMaps: tabAStaleMaps,
  });
  assert.equal(resEmpty.ok, true);
  assert.equal(writes.length, 0, "Empty imported sections MUST NOT rewrite durable storage keys");
  assert.equal(checkin.getStopState(resEmpty.doneMap, "d1:stop:s2"), "visited");
  assert.equal(resEmpty.mealChoices["d1:meal:m1"], "m1-c2");
  assert.equal(resEmpty.shopBought["sh-02"], 3);
  assert.ok(resEmpty.flownSaved["flt-01"]);

  // 2) Tab A imports a pack with non-empty check-in s1 + purchase sh-01 -> merges WITH Tab B's s2 & sh-02!
  const partialParsed = tripPack.parseImportPayload(
    JSON.stringify({
      schema: "trip-pack/v1",
      trip_id: "trp_2tab",
      ledger: null,
      ledger_omitted_reason: "storage_unreadable",
      checkins: [{ day_id: "d1", stop_id: "s1", state: "visited", visited_at: "2027-04-10T09:00:00+09:00" }],
      meal_choices: [],
      purchases: [{ item_id: "sh-01", qty: 1 }],
      flown_flight_ids: [],
      flown_flights: [],
    }),
    { tripId: "trp_2tab", baseCurrency: "USD" }
  );
  assert.equal(partialParsed.ok, true);
  assert.equal(partialParsed.ledgerOmitted, true);
  const resMerged = await tripPack.commitProgressRestoreLocked(rawStore, keys, partialParsed, {
    locks: sharedLocks,
    currentMaps: tabAStaleMaps,
  });
  assert.equal(resMerged.ok, true);
  assert.deepEqual(writes.sort(), [keys.doneKey, keys.shopKey].sort());
  const durableDone = JSON.parse(backing.get(keys.doneKey));
  assert.equal(checkin.getStopState(durableDone, "d1:stop:s1"), "visited");
  assert.equal(checkin.getStopState(durableDone, "d1:stop:s2"), "visited");
  const durableShop = JSON.parse(backing.get(keys.shopKey));
  assert.equal(durableShop["sh-01"], true);
  assert.equal(durableShop["sh-02"], 3);

  // 3) Persistence failure MUST propagate ok=false, persisted=false, persistErrors non-empty!
  const failingSafe = storage.createSafeStorage(() => {
    const err = new Error("Access denied");
    err.name = "SecurityError";
    throw err;
  });
  const resFail = await tripPack.commitProgressRestoreLocked(failingSafe, keys, partialParsed, {
    locks: sharedLocks,
    currentMaps: tabAStaleMaps,
  });
  assert.equal(resFail.ok, false);
  assert.equal(resFail.persisted, false);
  assert.ok(resFail.persistErrors.length >= 2);
});

test("Astra R2 P0 #5: restricted storage allows progress-only Trip Pack export/restore while genuine corrupt ledger stays blocked", () => {
  const brokenStrict = storage.createStrictLedgerStorage(() => {
    const err = new Error("SecurityError");
    err.name = "SecurityError";
    throw err;
  });
  const unreadableState = ledger.loadStateFromStorage(brokenStrict, "travel:trp_res:solo-ledger:v1", {
    tripId: "trp_res",
    baseCurrency: "CNY",
  });
  assert.equal(unreadableState._corrupt, true);
  assert.equal(unreadableState._corruptCode, "storage_unreadable");

  // Progress-only Trip Pack succeeds ONLY with allowOmittedLedger=true and emits explicit ledger: null (never fake events: [])
  const pack = ledger.buildTripPack({
    tripId: "trp_res",
    dataRevision: 2,
    baseCurrency: "CNY",
    ledgerState: unreadableState,
    allowOmittedLedger: true,
    checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", visited_at: "2027-04-10T10:00:00+09:00" }],
    mealChoices: [{ day_id: "d1", meal_id: "d1-m01", cand_id: "c1" }],
    purchases: [{ item_id: "sh-01", qty: 2 }],
    flownFlightIds: ["flt-01"],
  });
  assert.equal(pack.ledger, null);
  assert.equal(pack.ledger_omitted_reason, "storage_unreadable");
  assert.equal(pack.checkins.length, 1);

  const parsed = tripPack.parseImportPayload(JSON.stringify(pack), { tripId: "trp_res", baseCurrency: "CNY" });
  assert.equal(parsed.ok, true);
  assert.equal(parsed.kind, "trip-pack");
  assert.equal(parsed.ledgerOmitted, true);
  assert.equal(parsed.ledgerOmittedReason, "storage_unreadable");
  assert.equal(parsed.checkins.length, 1);

  // Genuine corrupt ledger on disk MUST STILL THROW even if allowOmittedLedger=true!
  const corruptRaw = makeMemStorage({ "travel:trp_res:solo-ledger:v1": "{broken-json" });
  const corruptState = ledger.loadStateFromStorage(corruptRaw, "travel:trp_res:solo-ledger:v1", {
    tripId: "trp_res",
    baseCurrency: "CNY",
  });
  assert.equal(corruptState._corruptCode, "corrupt_json");
  assert.throws(
    () =>
      ledger.buildTripPack({
        tripId: "trp_res",
        baseCurrency: "CNY",
        ledgerState: corruptState,
        allowOmittedLedger: true,
        checkins: [],
      }),
    /corrupt|异常|损坏|禁止/i
  );
});

test("Astra R2 P1 #22: combineStorageStatuses keeps warning visible when UI has dirty keys after ledger save", () => {
  const combined1 = storage.combineStorageStatuses(
    { status: "quota-exceeded", error: "QuotaExceededError", dirtyCount: 1 },
    { status: "saved", error: "", dirtyCount: 0 }
  );
  assert.equal(combined1.status, "quota-exceeded");
  assert.equal(combined1.dirtyCount, 1);

  // Even if UI status somehow reported saved with dirtyCount > 0, combined status cannot hide warning
  const combined2 = storage.combineStorageStatuses(
    { status: "saved", error: "", dirtyCount: 2 },
    { status: "saved", error: "", dirtyCount: 0 }
  );
  assert.notEqual(combined2.status, "saved");

  // Corrupt ledger overrides quota-exceeded UI
  const combined3 = storage.combineStorageStatuses(
    { status: "quota-exceeded", error: "quota", dirtyCount: 1 },
    { status: "corrupt", error: "corrupt_json", dirtyCount: 0 }
  );
  assert.equal(combined3.status, "corrupt");
});

test("Astra R2 P1 #19: verify_handbook.cjs scanPublicTextSecrets matches Python boundary corpus (redacted)", () => {
  const { scanPublicTextSecrets } = require(path.join(__dirname, "..", "scripts", "verify_handbook.cjs"));
  const positives = [
    ["Order ID: FAKE42", "FAKE42"],
    ["PNR=AB1234", "AB1234"],
    ["PNR AB1234", "AB1234"],
    ["Booking Ref #Xy9876", "Xy9876"],
    ["Reservation: aB12cD34", "aB12cD34"],
    ["Ticket No: 123-4567890123", "123-4567890123"],
    ["Bare e-ticket 1234567890123 here", "1234567890123"],
    ["订单号：ORD-998877", "ORD-998877"],
  ];
  for (const [sample, rawSecret] of positives) {
    const hits = scanPublicTextSecrets("test", sample);
    assert.ok(hits.length >= 1, `Expected secret hit for: ${sample}`);
    for (const h of hits) {
      assert.equal(h.includes(rawSecret), false, `Secret output must be redacted, leaked ${rawSecret} in ${h}`);
    }
  }
  const negatives = [
    "Reservation Required before 09:30 on 2027-04-10",
    "Passport control takes 30 min; fee ¥1,200",
    "Confirmation email arrives in 2027",
    "Emergency call 110 or 119",
  ];
  for (const clean of negatives) {
    assert.deepEqual(scanPublicTextSecrets("test", clean), [], `False positive on: ${clean}`);
  }
});

test("Astra R3 P0 #7: quota-dirty createSafeStorage never shadows Tab B durable purchase & unreadable storage blocks persistence", async () => {
  const backing = new Map();
  let failWrites = true;
  let failReads = false;
  const rawBacking = {
    getItem(k) {
      if (failReads) {
        const e = new Error("SecurityError");
        e.name = "SecurityError";
        throw e;
      }
      return backing.has(k) ? backing.get(k) : null;
    },
    setItem(k, v) {
      if (failWrites) {
        const e = new Error("QuotaExceededError");
        e.name = "QuotaExceededError";
        throw e;
      }
      backing.set(k, String(v));
    },
    removeItem(k) {
      backing.delete(k);
    },
  };

  const tabAStorage = storage.createSafeStorage(rawBacking);
  const keys = {
    doneKey: "travel-chk-r3-stops",
    mealChoiceKey: "travel-chk-r3-meals",
    shopKey: "travel-chk-r3-shop",
    flownKey: "travel-chk-r3-flown",
    lockName: "travel-progress:r3",
  };
  const pendingDeltas = Object.create(null);

  // 1) Tab A tries to buy item-q while quota is full -> recorded in pendingDeltas & dirtyKeys
  const failedEdit = await tripPack.mutateProgressSectionLocked(
    tabAStorage,
    keys.lockName,
    keys.shopKey,
    (live) => {
      live["item-q"] = 1;
      return { map: live, entryDeltas: { "item-q": { op: "set", value: 1 } } };
    },
    { pendingDeltas, fallbackMap: {} }
  );
  assert.equal(failedEdit.ok, false);
  assert.equal(failedEdit.persisted, false);
  assert.equal(tabAStorage.hasDirtyKeys(), true);

  // 2) Quota frees up; Tab B writes item-b directly to durable backing storage
  failWrites = false;
  backing.set(keys.shopKey, JSON.stringify({ "item-b": 2 }));

  // 3) Tab A imports a Trip Pack with item-a -> MUST preserve Tab B's item-b + Tab A's item-q + imported item-a!
  const restoreRes = await tripPack.commitProgressRestoreLocked(
    tabAStorage,
    keys,
    {
      checkins: [],
      mealChoices: [],
      purchases: [{ item_id: "item-a", qty: 1 }],
      flownFlights: [],
      flownFlightIds: [],
    },
    { pendingDeltas, currentMaps: { shopSaved: { "item-q": 1 } } }
  );
  assert.equal(restoreRes.ok, true);
  assert.equal(restoreRes.persisted, true);
  const durableShop = JSON.parse(backing.get(keys.shopKey));
  assert.equal(durableShop["item-b"], 2, "Tab B's durable purchase MUST NOT be shadowed by dirty cache");
  assert.equal(durableShop["item-q"], 1, "Tab A's quota-deferred entry delta MUST be replayed");
  assert.equal(durableShop["item-a"], true, "Imported purchase MUST be merged");

  // 4) Unreadable backing storage MUST block persistence (never silently claim ok:true / persisted:true)
  failReads = true;
  const blockedRes = await tripPack.commitProgressRestoreLocked(
    tabAStorage,
    keys,
    {
      checkins: [],
      mealChoices: [],
      purchases: [{ item_id: "item-c", qty: 1 }],
      flownFlights: [],
      flownFlightIds: [],
    },
    { pendingDeltas, currentMaps: { shopSaved: durableShop } }
  );
  assert.equal(blockedRes.ok, false);
  assert.equal(blockedRes.persisted, false);
  assert.ok(blockedRes.persistErrors.length >= 1);
  // Backing store remains intact (item-c NOT written over untrusted read)
  failReads = false;
  assert.equal(JSON.parse(backing.get(keys.shopKey))["item-c"], undefined);
});

test("Astra R3 P0 #8: interleaved ordinary progress edit and Trip Pack restore share exclusive lock with zero clobber", async () => {
  const backing = new Map();
  const rawStore = {
    getItem: (k) => (backing.has(k) ? backing.get(k) : null),
    setItem: (k, v) => backing.set(k, String(v)),
    removeItem: (k) => backing.delete(k),
  };
  let chain = Promise.resolve();
  const sharedLocks = {
    request(_name, _opts, cb) {
      const next = chain.then(() => cb());
      chain = next.catch(() => {});
      return next;
    },
  };
  const keys = {
    doneKey: "travel-chk-race-stops",
    mealChoiceKey: "travel-chk-race-meals",
    shopKey: "travel-chk-race-shop",
    flownKey: "travel-chk-race-flown",
    lockName: "travel-progress:race",
  };

  // Tab A restores item-a; Tab B concurrently checks item-b BEFORE receiving any storage event (stale fallbackMap: {})
  const [resA, resB] = await Promise.all([
    tripPack.commitProgressRestoreLocked(
      rawStore,
      keys,
      {
        checkins: [],
        mealChoices: [],
        purchases: [{ item_id: "item-a", qty: 1 }],
        flownFlights: [],
        flownFlightIds: [],
      },
      { locks: sharedLocks, currentMaps: { shopSaved: {} } }
    ),
    tripPack.mutateProgressSectionLocked(
      rawStore,
      keys.lockName,
      keys.shopKey,
      (live) => {
        live["item-b"] = 1;
        return { map: live, entryDeltas: { "item-b": { op: "set", value: 1 } } };
      },
      { locks: sharedLocks, fallbackMap: {} }
    ),
  ]);
  assert.equal(resA.ok, true);
  assert.equal(resB.ok, true);
  const finalShop = JSON.parse(backing.get(keys.shopKey));
  assert.equal(finalShop["item-a"], true, "Restored item-a MUST survive concurrent ordinary edit");
  assert.equal(finalShop["item-b"], 1, "Ordinary edit item-b MUST survive concurrent restore");
});

test("Astra R3 P1 #17 & #18 & P2 #23: exact day_id restore (no bare fallback), malformed section rejection, and EN ledger category labels", () => {
  // 1) Explicit day_id MUST NOT fall back to bare stop_id/meal_id when removed
  const stopLookup = (k) => (k === "d1:stop:s1" || k === "s1" ? "d1:stop:s1" : null);
  const ck = tripPack.mergeRestoredCheckins(
    { "d1:stop:s1": { state: "visited", visited_at: "2027-04-10T09:00" } },
    [
      { day_id: "d2", stop_id: "s1", state: "skipped" },
      { day_id: "d1", stop_id: "s1", state: "bogus_state" },
    ],
    stopLookup
  );
  assert.equal(ck.doneMap["d1:stop:s1"].state, "visited", "Removed d2:s1 MUST NOT overwrite d1:s1");
  assert.equal(ck.applied, 0);
  assert.equal(ck.unresolved.length, 1);
  assert.equal(ck.invalid, 1);

  const mealLookup = (k) => (k === "d1:meal:m1" || k === "m1" ? "d1:meal:m1" : null);
  const ml = tripPack.mergeRestoredMeals(
    { "d1:meal:m1": "c-orig" },
    [{ day_id: "d2", meal_id: "m1", cand_id: "c-wrong" }],
    mealLookup
  );
  assert.equal(ml.mealChoices["d1:meal:m1"], "c-orig", "Removed d2:m1 MUST NOT overwrite d1:m1");
  assert.equal(ml.applied, 0);
  assert.equal(ml.unresolved.length, 1);

  // Legacy bare-ID record (no day_id) works ONLY when uniquely resolved
  const ckLegacy = tripPack.mergeRestoredCheckins({}, [{ stop_id: "s1", state: "done" }], stopLookup);
  assert.equal(ckLegacy.applied, 1);
  assert.equal(ckLegacy.doneMap["d1:stop:s1"].state, "visited");

  // 2) Malformed non-array progress sections are rejected up front
  for (const badSec of ["checkins", "meal_choices", "purchases", "flown_flights", "flown_flight_ids"]) {
    const payload = {
      schema: "trip-pack/v1",
      trip_id: "trp_r3",
      base_currency: "USD",
      ledger: { schema: "solo-ledger-draft/v1", trip_id: "trp_r3", base_currency: "USD", events: [] },
      [badSec]: "not-an-array",
    };
    const parsed = tripPack.parseImportPayload(JSON.stringify(payload), { tripId: "trp_r3", baseCurrency: "USD" });
    assert.equal(parsed.ok, false);
    assert.equal(parsed.code, "malformed_progress_section");
    assert.equal(parsed.section, badSec);
  }

  // 3) English ledger category localization keeps canonical persisted values while displaying English labels
  assert.equal(i18n.localizeLedgerCategory("餐饮", "en"), "Dining");
  assert.equal(i18n.localizeLedgerCategory("交通", "en"), "Transit");
  assert.equal(i18n.localizeLedgerCategory("住宿", "en"), "Lodging");
  assert.equal(i18n.localizeLedgerCategory("门票", "en"), "Tickets");
  assert.equal(i18n.localizeLedgerCategory("购物", "en"), "Shopping");
  assert.equal(i18n.localizeLedgerCategory("其他", "en"), "Other");
  assert.equal(i18n.localizeLedgerCategory("餐饮", "zh"), "餐饮");
});

test("v5.2 optimizations: EN meal labels, EN ledger validation errors, search filter, and field_notes trip-pack round-trip", async () => {
  // 1) meal.js English labels
  const mealRows = [
    { candId: "c1", pickName: "Gion Soba", pickNav: "https://maps.google.com/?q=1" },
    { candId: "c2", pickName: "Kamo Udon", pickNav: "https://maps.google.com/?q=2" },
    { candId: "c3", pickName: "Ramen Shop", pickNav: "https://maps.google.com/?q=3" },
  ];
  const stUnpickedEn = meal.computeMealCardState({ baseLabel: "Lunch · Gion" }, mealRows, "", false, "en");
  assert.equal(stUnpickedEn.hint, "3 Picks");
  const stPickedEn = meal.computeMealCardState({ baseLabel: "Lunch · Gion" }, mealRows, "c2", false, "en");
  assert.equal(stPickedEn.hint, "Picked");
  assert.equal(stPickedEn.swapText, "Swap (2 more)");
  const stAltsEn = meal.computeMealCardState({ baseLabel: "Lunch · Gion" }, mealRows, "c2", true, "en");
  assert.equal(stAltsEn.swapText, "Hide other picks");
  const stPickedZh = meal.computeMealCardState({ baseLabel: "午餐 · 祇园" }, mealRows, "c1", false, "zh");
  assert.equal(stPickedZh.hint, "已选定");

  // 2) ledger.js English validation error messages
  const mem = makeMemStorage();
  const locks = makeFakeWebLocks();
  const key = "travel:trp_en_opt:solo-ledger:v1";
  const enCfg = { tripId: "trp_en_opt", baseCurrency: "USD", lang: "en" };
  const badAmt = await ledger.commitLedgerMutation(
    mem, key, enCfg,
    { type: "add", event: { event_id: "m-bad1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 0, currency: "USD", fx_to_base: "1", base_currency: "USD", base_amount_minor: 0, category: "餐饮" } },
    { locks }
  );
  assert.equal(badAmt.ok, false);
  assert.equal(/[\u4e00-\u9fff]/.test(badAmt.error), false, `EN ledger error leaked Chinese: ${badAmt.error}`);

  const badRef = await ledger.commitLedgerMutation(
    mem, key, enCfg,
    { type: "add", event: { event_id: "m-bad2", ts: "2027-05-01T01:00:00Z", kind: "refund", amount_minor: 100, currency: "USD", fx_to_base: "1", base_currency: "USD", base_amount_minor: 100, category: "餐饮", reverses_event_id: "missing-id" } },
    { locks }
  );
  assert.equal(badRef.ok, false);
  assert.equal(/[\u4e00-\u9fff]/.test(badRef.error), false, `EN refund error leaked Chinese: ${badRef.error}`);

  // 3) search.js filterSearchHits
  const hits = search.filterSearchHits([
    { title: "Fushimi Inari", hay: "fushimi inari shrine kyoto" },
    { title: "Kiyomizu-dera", hay: "kiyomizu dera temple" },
  ], "SHRINE");
  assert.equal(hits.length, 1);
  assert.equal(hits[0].title, "Fushimi Inari");

  // 4) trip-pack/v1 optional field_notes round-trip (omitted when empty)
  const state = ledger.loadStateFromStorage(mem, key, enCfg);
  const packEmpty = ledger.buildTripPack({
    tripId: "trp_en_opt",
    dataRevision: 1,
    exportedAt: "2027-05-03T10:00:00Z",
    baseCurrency: "USD",
    ledgerState: state,
    fieldNotes: [],
  });
  assert.equal("field_notes" in packEmpty, false);

  const packWithNotes = ledger.buildTripPack({
    tripId: "trp_en_opt",
    dataRevision: 1,
    exportedAt: "2027-05-03T10:00:00Z",
    baseCurrency: "USD",
    ledgerState: state,
    fieldNotes: [
      { day_id: "d1", stop_id: "d1-s01", note: "Arrive before 07:30" },
      { day_id: "d1", stop_id: "d1-s02", note: "   " },
    ],
  });
  assert.equal(packWithNotes.field_notes.length, 1);
  assert.equal(packWithNotes.field_notes[0].note, "Arrive before 07:30");

  const parsed = tripPack.parseImportPayload(JSON.stringify(packWithNotes), {
    tripId: "trp_en_opt",
    baseCurrency: "USD",
  });
  assert.equal(parsed.ok, true);
  assert.equal(parsed.fieldNotes.length, 1);
  assert.equal(parsed.fieldNotes[0].stop_id, "d1-s01");

  const badNotesPack = Object.assign({}, packWithNotes, { field_notes: "bad" });
  const parsedBad = tripPack.parseImportPayload(JSON.stringify(badNotesPack), {
    tripId: "trp_en_opt",
    baseCurrency: "USD",
  });
  assert.equal(parsedBad.ok, true);
  assert.equal(parsedBad.fieldNotesMalformed, true);
  assert.equal(parsedBad.fieldNotes.length, 0);

  // 5) Round-1 review regressions: EN Web Locks degradedReason has 0 CJK, commitProgressRestoreLocked validates & persists fieldNotes, app.js has 0 undeclared safeStorage refs
  const degEn = await ledger.commitLedgerMutation(
    mem, key, enCfg,
    { type: "add", event: { event_id: "m-en-ok1", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 500, currency: "USD", fx_to_base: "1", base_currency: "USD", base_amount_minor: 500, category: "餐饮" } },
    { locks: null }
  );
  assert.equal(degEn.ok, true);
  assert.equal(degEn.degraded, true);
  assert.equal(/[\u4e00-\u9fff]/.test(degEn.degradedReason), false, `EN degradedReason leaked Chinese: ${degEn.degradedReason}`);

  const progMem = makeMemStorage();
  const restoreRes = await tripPack.commitProgressRestoreLocked(
    progMem,
    {
      doneKey: "k-done",
      mealChoiceKey: "k-meal",
      shopKey: "k-shop",
      flownKey: "k-flown",
      fieldNotesKey: "k-notes",
      lockName: "travel-progress:test-notes",
    },
    {
      fieldNotes: [
        { day_id: "d1", stop_id: "d1-s01", note: "East gate faster" },
        { day_id: "d9", stop_id: "missing-stop", note: "Should be unresolved" },
        "bad-row",
      ],
    },
    {
      locks,
      resolveStopKey: (k) => (k === "d1:stop:d1-s01" ? k : null),
      currentMaps: {},
    }
  );
  assert.equal(restoreRes.ok, true);
  assert.equal(restoreRes.applied.fieldNotes, 1);
  assert.equal(restoreRes.unresolved.fieldNotes.length, 1);
  assert.equal(restoreRes.invalid.fieldNotes, 1);
  assert.equal(restoreRes.fieldNotesSaved["d1:stop:d1-s01"], "East gate faster");
  assert.equal(JSON.parse(progMem.getItem("k-notes"))["d1:stop:d1-s01"], "East gate faster");

  const fs = require("node:fs");
  const allJsSrc = fs
    .readdirSync(JS_DIR)
    .filter((f) => f.endsWith(".js"))
    .map((f) => fs.readFileSync(path.join(JS_DIR, f), "utf8"))
    .join("\n");
  assert.equal(/\bsafeStorage\b/.test(allJsSrc), false, "handbook_js modules must never reference undeclared safeStorage");
  assert.match(allJsSrc, /lbVerBtn\.hidden\s*=\s*!asset\.hasFull/, "syncPosterLightbox must hide #lb-ver-toggle in map-only mode");
  assert.equal(/liveNotes\[k\]\s*\|\|\s*inp\.value/.test(allJsSrc), false, "collectCurrentTripPack must not fall back to stale inp.value");

  // 6) Round-2 regression: buildTripPack passes lang to assertStateExportable (EN duplicate error has 0 CJK)
  assert.throws(
    () =>
      ledger.buildTripPack({
        tripId: "trp_en_opt",
        baseCurrency: "USD",
        lang: "en",
        ledgerState: {
          events: [
            { event_id: "dup-1", kind: "expense" },
            { event_id: "dup-1", kind: "expense" },
          ],
        },
      }),
    (err) => err && !/[\u4e00-\u9fff]/.test(String(err.message || ""))
  );
});

test("v1.0.1 FIX-1: third-currency refund inherits original expense FX and supports manual settlement override", () => {
  // CNY base + JPY local (0.05) + imported USD 100 expense at FX 7 (= 700 CNY)
  const usdExpense = {
    event_id: "exp-usd-1",
    kind: "expense",
    amount_minor: 10000,
    currency: "USD",
    fx_to_base: "7",
    base_currency: "CNY",
    base_amount_minor: 70000,
    category: "住宿",
  };
  const qDefault = ledger.resolveRefundQuote(usdExpense, 10000, "CNY", ledger.DEFAULT_MINOR, "0.05", null);
  assert.equal(qDefault.ok, true);
  assert.equal(qDefault.currency, "USD");
  assert.equal(qDefault.fx_to_base, "7");
  assert.equal(qDefault.base_amount_minor, 70000);
  assert.equal(qDefault.fx_diff_minor, 0);

  // Manual bank settlement override: actual credited 690.00 CNY -> implied FX 6.9, diff = -10.00 CNY
  const qOverride = ledger.resolveRefundQuote(usdExpense, 10000, "CNY", ledger.DEFAULT_MINOR, "0.05", 69000);
  assert.equal(qOverride.ok, true);
  assert.equal(qOverride.fx_to_base, "6.9");
  assert.equal(qOverride.base_amount_minor, 69000);
  assert.equal(qOverride.fx_diff_minor, -1000);
  assert.equal(ledger.convMinor(10000, "USD", qOverride.fx_to_base, "CNY", ledger.DEFAULT_MINOR), 69000);
});

test("v1.0.1 FIX-2: legacy raw trip_id matches public token for Trip Pack import and non-destructive localStorage read", async () => {
  // Bit-exact parity with Python stop_policy.safe_public_trip_token
  assert.equal(ledger.safePublicTripToken("CUSTOM-2027"), "trip-3b59d4dd384e");
  assert.equal(ledger.safePublicTripToken("tokyo"), "trip-80620e555462");
  assert.equal(ledger.safePublicTripToken("trip-demo"), "trip-demo");
  assert.equal(ledger.isAllowedTripId("CUSTOM-2027", "trip-3b59d4dd384e", []), true);
  assert.equal(ledger.isAllowedTripId("tokyo", "trip-80620e555462", []), true);
  assert.equal(ledger.isAllowedTripId("other-trip", "trip-3b59d4dd384e", []), false);

  // Old Trip Pack carrying raw CUSTOM-2027 imports cleanly against tokenized trip-3b59d4dd384e
  const oldPack = JSON.stringify({
    schema: "trip-pack/v1",
    trip_id: "CUSTOM-2027",
    base_currency: "CNY",
    ledger: { schema: "solo-ledger-draft/v1", trip_id: "CUSTOM-2027", base_currency: "CNY", events: [] },
    checkins: [],
  });
  const parsed = tripPack.parseImportPayload(oldPack, {
    tripId: "trip-3b59d4dd384e",
    legacyTripIds: [],
    baseCurrency: "CNY",
    isAllowedTripId: ledger.isAllowedTripId,
  });
  assert.equal(parsed.ok, true);

  // Non-destructive localStorage fallback: old key stays untouched even after reading & adding a new event
  const oldKey = "travel:CUSTOM-2027:solo-ledger:v1";
  const newKey = "travel:trip-3b59d4dd384e:solo-ledger:v1";
  const oldRaw = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "CUSTOM-2027",
    base_currency: "CNY",
    events: [
      {
        event_id: "m-old-1",
        ts: "2027-04-10T01:00:00Z",
        kind: "expense",
        amount_minor: 500,
        currency: "CNY",
        fx_to_base: "1",
        base_currency: "CNY",
        base_amount_minor: 500,
        category: "餐饮",
      },
    ],
    deleted_ids: [],
  });
  const mem = makeMemStorage({ [oldKey]: oldRaw });
  const cfg = { tripId: "trip-3b59d4dd384e", baseCurrency: "CNY" };
  const loaded = ledger.loadStateFromStorage(mem, newKey, cfg);
  assert.equal(loaded.events.length, 1);
  assert.equal(loaded.events[0].event_id, "m-old-1");
  assert.equal(mem.getItem(oldKey), oldRaw, "old localStorage key must NEVER be deleted or mutated");

  const locks = makeFakeWebLocks();
  const addRes = await ledger.commitLedgerMutation(
    mem,
    newKey,
    cfg,
    {
      type: "add",
      event: {
        event_id: "m-new-2",
        ts: "2027-04-10T02:00:00Z",
        kind: "expense",
        amount_minor: 300,
        currency: "CNY",
        fx_to_base: "1",
        base_currency: "CNY",
        base_amount_minor: 300,
        category: "交通",
      },
    },
    { locks }
  );
  assert.equal(addRes.ok, true);
  assert.equal(addRes.state.events.length, 2);
  assert.equal(mem.getItem(oldKey), oldRaw, "old localStorage key must remain intact after commit to new key");
});

test("v1.0.1 FIX-3 & FIX-4: imap composite day:stop_id prevents cross-day collision and renders optional dashed bypass lines", async () => {
  const imapMod = require(path.join(JS_DIR, "imap.js"));
  const markers = [];
  const polylines = [];
  let pannedTo = null;
  const fakeLayer = {
    clearLayers() {
      markers.length = 0;
      polylines.length = 0;
    },
    addTo() { return this; },
  };
  const fakeMap = {
    on() {},
    createPane() { return { style: {} }; },
    addLayer() {},
    panTo(ll) { pannedTo = ll; },
    fitBounds() {},
    invalidateSize() {},
    hasLayer() { return false; },
    removeLayer() {},
  };
  global.L = {
    map() { return fakeMap; },
    layerGroup() { return fakeLayer; },
    divIcon(opts) { return opts; },
    marker(ll) {
      const m = {
        ll,
        handlers: {},
        opened: false,
        bindPopup() { return this; },
        addTo() { markers.push(this); return this; },
        on(ev, fn) { this.handlers[ev] = fn; return this; },
        getLatLng() { return this.ll; },
        openPopup() { this.opened = true; },
      };
      return m;
    },
    polyline(pts, opts) {
      const pl = { pts, opts, addTo() { polylines.push(this); return this; } };
      return pl;
    },
    tileLayer() { return { on() { return this; }, addTo() { return this; } }; },
    imageOverlay() { return { on() { return this; }, addTo() { return this; } }; },
    control: {
      layers() { return { addTo() { return this; } }; },
      scale() { return { addTo() { return this; } }; },
    },
  };
  const pillsEl = { innerHTML: "" };
  const listEl = { innerHTML: "" };
  const sumEl = { textContent: "" };
  const canvasEl = { innerHTML: "" };
  const prevDoc = global.document;
  const prevWin = global.window;
  global.window = { L: global.L, addEventListener() {} };
  global.document = {
    getElementById(id) {
      if (id === "imap-canvas") return canvasEl;
      if (id === "imap-day-pills") return pillsEl;
      if (id === "imap-stop-list") return listEl;
      if (id === "imap-summary") return sumEl;
      return null;
    },
    querySelectorAll() { return []; },
  };
  try {
    const ctrl = imapMod.createImapController({
      appLang: "en",
      appData: {
        imap: {
          days: [
            {
              day_index: 1,
              color: "#C04830",
              stops: [
                { index: 1, stop_id: "s1", name: "Day1 Main", time: "09:00", lat: 36, lon: 140, optional: false, nav: { primary_label: "Google Maps", secondary_label: "Apple Maps", from_me_url: "#", primary_url: "#", secondary_url: "#" } },
                { index: 2, stop_id: "s2", name: "Day1 Opt", time: "10:00", lat: 36.1, lon: 140.1, optional: true, link_from: "1", rejoin: 3, nav: { primary_label: "Google Maps", secondary_label: "Apple Maps", from_me_url: "#", primary_url: "#", secondary_url: "#" } },
                { index: 3, stop_id: "s3", name: "Day1 End", time: "11:00", lat: 36.2, lon: 140.2, optional: false, nav: { primary_label: "Google Maps", secondary_label: "Apple Maps", from_me_url: "#", primary_url: "#", secondary_url: "#" } },
              ],
            },
            {
              day_index: 2,
              color: "#2A5A78",
              stops: [
                { index: 1, stop_id: "s1", name: "Day2 Main", time: "09:00", lat: 37, lon: 141, optional: false, nav: { primary_label: "Google Maps", secondary_label: "Apple Maps", from_me_url: "#", primary_url: "#", secondary_url: "#" } },
              ],
            },
          ],
        },
      },
      i18nMod: i18n,
      t: i18n.createTranslator("en"),
      esc: (s) => String(s || ""),
      resolveMedia: () => "",
      adaptMobileMapLinks: () => {},
      mapLinkHref: (u) => u,
      mapLinkTarget: "",
      prefersReducedMotion: () => true,
      showToast: () => {},
    });
    ctrl.initImapIfNeeded();
    // Both Day 1 s1 and Day 2 s1 must remain independently addressable
    ctrl.selectImapStop("1:s1", true);
    assert.deepEqual(pannedTo, [36, 140]);
    ctrl.selectImapStop("2:s1", true);
    assert.deepEqual(pannedTo, [37, 141]);
    // Optional stop s2 with link_from="1" (string) and rejoin=3 (number) must draw 2 dashed bypass polylines
    const dashed = polylines.filter((p) => p.opts && p.opts.dashArray);
    assert.equal(dashed.length, 2);
    await new Promise((r) => setTimeout(r, 110));
  } finally {
    delete global.L;
    global.document = prevDoc;
    if (prevWin === undefined) delete global.window;
    else global.window = prevWin;
  }
});

test("v1.0.1 G4: playwright_env accepts relative POCKETTRIP_NODE_MODULES and symlinked/junctioned package dirs", () => {
  const fs = require("node:fs");
  const os = require("node:os");
  const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), "pt-pw-rel-"));
  const realPkg = path.join(tmpBase, "store", "playwright-core");
  const linkedNm = path.join(tmpBase, "linked-nm");
  fs.mkdirSync(realPkg, { recursive: true });
  fs.mkdirSync(linkedNm, { recursive: true });
  fs.writeFileSync(path.join(realPkg, "package.json"), JSON.stringify({ name: "playwright-core", main: "index.js" }));
  fs.writeFileSync(path.join(realPkg, "index.js"), "module.exports = { chromium: { __mock: true } };");
  const linkTarget = path.join(linkedNm, "playwright-core");
  fs.symlinkSync(realPkg, linkTarget, process.platform === "win32" ? "junction" : "dir");
  const prevEnv = process.env.POCKETTRIP_NODE_MODULES;
  const envModPath = path.resolve(__dirname, "..", "scripts", "playwright_env.cjs");
  try {
    process.env.POCKETTRIP_NODE_MODULES = path.relative(process.cwd(), linkedNm);
    delete require.cache[require.resolve(envModPath)];
    const pwEnv = require(envModPath);
    const ch = pwEnv.playwrightRuntime();
    assert.equal(ch.__mock, true);
  } finally {
    if (prevEnv === undefined) delete process.env.POCKETTRIP_NODE_MODULES;
    else process.env.POCKETTRIP_NODE_MODULES = prevEnv;
    delete require.cache[require.resolve(envModPath)];
    fs.rmSync(tmpBase, { recursive: true, force: true });
  }
});

test("v1.0.1 FIX-6: field_notes preserves multi-line >160-char notes and stop_name snapshot", async () => {
  const longNote = "Line 1: Buy tickets at counter B.\n" + "A".repeat(220) + "\nLine 3: Exit west.";
  const mem = makeMemStorage();
  const cfg = { tripId: "trp_notes", baseCurrency: "USD" };
  const state = ledger.loadStateFromStorage(mem, "travel:trp_notes:solo-ledger:v1", cfg);
  const pack = ledger.buildTripPack({
    tripId: "trp_notes",
    dataRevision: 1,
    baseCurrency: "USD",
    ledgerState: state,
    fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", stop_name: "Sensoji Temple", note: longNote }],
  });
  assert.equal(pack.field_notes.length, 1);
  assert.equal(pack.field_notes[0].note, longNote);
  assert.equal(pack.field_notes[0].stop_name, "Sensoji Temple");
  assert.ok(pack.field_notes[0].note.length > 200);
});

test("v1.0.1 review fixes: adaptive VND implied FX, 3rd-currency missing FX guard, colon IDs, corrupt legacy propagation, deleted_ids tombstones & stop_name preservation", async () => {
  // 1) Adaptive implied FX precision: 200,000,000 VND -> 5,560,001 CNY fen must round-trip EXACTLY (zero 1-cent drift!)
  const vndExp = {
    event_id: "exp-vnd-1",
    kind: "expense",
    amount_minor: 200000000,
    currency: "VND",
    fx_to_base: "0.000278",
    base_currency: "CNY",
    base_amount_minor: 5560000,
    category: "住宿",
  };
  const qVnd = ledger.resolveRefundQuote(vndExp, 200000000, "CNY", ledger.DEFAULT_MINOR, "0.05", 5560001, "JPY");
  assert.equal(qVnd.ok, true);
  assert.equal(qVnd.base_amount_minor, 5560001);
  assert.equal(ledger.convMinor(200000000, "VND", qVnd.fx_to_base, "CNY", ledger.DEFAULT_MINOR), 5560001);

  // 2) Third-currency expense WITHOUT fx_to_base MUST NOT inherit JPY destination fallbackFx
  const usdNoFx = {
    event_id: "exp-usd-nofx",
    kind: "expense",
    amount_minor: 10000,
    currency: "USD",
    fx_to_base: "",
    base_currency: "CNY",
    category: "购物",
  };
  const qMiss = ledger.resolveRefundQuote(usdNoFx, 10000, "CNY", ledger.DEFAULT_MINOR, "0.05", null, "JPY");
  assert.equal(qMiss.ok, false);
  assert.equal(qMiss.errorCode, "missing_fx");
  // Supplying manual actual credited CNY succeeds cleanly even when target lacked fx_to_base
  const qManual = ledger.resolveRefundQuote(usdNoFx, 10000, "CNY", ledger.DEFAULT_MINOR, "0.05", 71000, "JPY");
  assert.equal(qManual.ok, true);
  assert.equal(qManual.base_amount_minor, 71000);

  // 3) Colon-containing legacy trip_id discovery & empty-string token parity
  assert.equal(ledger.safePublicTripToken(""), "trip-9390b48c");
  const colonPub = ledger.safePublicTripToken("US:2027");
  const colonMem = makeMemStorage({
    "travel:US:2027:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "US:2027",
      base_currency: "CNY",
      events: [],
      deleted_ids: ["ev-undone-1"],
    }),
    "travel:US:2027:solo-ledger:v1:fx": JSON.stringify({ rate: "7.2", updated_at: "2027-01-01" }),
  });
  assert.deepEqual(ledger.findMatchingLegacyTripIds(colonMem, colonPub, []), ["US:2027"]);

  // 4) Tombstone preservation across migration (undone event in alias MUST NOT resurrect!) + FX reset stays reset
  const aliasPub = "trip-alias-1";
  colonMem.setItem(
    `travel:${aliasPub}:solo-ledger:v1`,
    JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: aliasPub,
      base_currency: "CNY",
      events: [
        {
          event_id: "ev-undone-1",
          ts: "2027-01-01T00:00:00Z",
          kind: "expense",
          amount_minor: 500,
          currency: "CNY",
          fx_to_base: "1",
          base_currency: "CNY",
          base_amount_minor: 500,
          category: "餐饮",
        },
      ],
      deleted_ids: [],
    })
  );
  const canonKey = `travel:${colonPub}:solo-ledger:v1`;
  const migRes = ledger.migrateLedgerKeys(colonMem, {
    tripId: colonPub,
    storageKey: canonKey,
    baseCurrency: "CNY",
    legacyTripIds: [aliasPub],
  });
  assert.equal(migRes.migrated, true);
  assert.equal(migRes.fxMigrated, true);
  const migratedState = JSON.parse(colonMem.getItem(canonKey));
  assert.equal(migratedState.events.length, 0, "tombstoned event must NOT resurrect during alias migration");
  assert.ok(migratedState.deleted_ids.includes("ev-undone-1"));
  // Simulate user clicking Reset FX -> re-running migration must NOT resurrect old FX
  colonMem.removeItem(canonKey + ":fx");
  const migRes2 = ledger.migrateLedgerKeys(colonMem, {
    tripId: colonPub,
    storageKey: canonKey,
    baseCurrency: "CNY",
    legacyTripIds: [aliasPub],
  });
  assert.equal(migRes2.fxMigrated, false);
  assert.equal(colonMem.getItem(canonKey + ":fx"), null);

  // 5) Corrupt legacy ledger propagates corrupt status & sourceKey instead of returning empty ledger
  const corruptPub = ledger.safePublicTripToken("BROKEN-2027");
  const corruptMem = makeMemStorage({ "travel:BROKEN-2027:solo-ledger:v1": "{not-valid-json" });
  const loadedCorrupt = ledger.loadStateFromStorage(corruptMem, `travel:${corruptPub}:solo-ledger:v1`, {
    tripId: corruptPub,
    baseCurrency: "CNY",
  });
  assert.equal(loadedCorrupt._corrupt, true);
  assert.equal(loadedCorrupt._corruptCode, "corrupt_json");
  assert.equal(loadedCorrupt._corruptSourceKey, "travel:BROKEN-2027:solo-ledger:v1");
  assert.equal(loadedCorrupt._corruptRaw, "{not-valid-json");

  // 6) trip_pack preserves stop_name & data_revision on restored field_notes and counts malformed section + non-string notes
  const tpMem = makeMemStorage();
  const locks = makeFakeWebLocks();
  const parsedBadSection = tripPack.parseImportPayload(
    JSON.stringify({
      schema: "trip-pack/v1",
      trip_id: "trp_tp",
      base_currency: "CNY",
      data_revision: 1,
      ledger: null,
      field_notes: { bad: true },
    }),
    { tripId: "trp_tp", baseCurrency: "CNY" }
  );
  const resBad = await tripPack.commitProgressRestoreLocked(
    tpMem,
    { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "f", fieldNotesKey: "n", lockName: "lk-bad" },
    parsedBadSection,
    { locks, currentMaps: {} }
  );
  assert.equal(resBad.invalid.fieldNotes, 1);

  const resMeta = await tripPack.commitProgressRestoreLocked(
    tpMem,
    { doneKey: "d2", mealChoiceKey: "m2", shopKey: "s2", flownKey: "f2", fieldNotesKey: "n2", lockName: "lk-meta" },
    {
      dataRevision: 1,
      fieldNotes: [
        { day_id: "d1", stop_id: "d1-s01", stop_name: "Museum", note: "Old note" },
        { day_id: "d1", stop_id: "d1-s02", note: 12345 },
      ],
    },
    { locks, currentMaps: {} }
  );
  assert.equal(resMeta.applied.fieldNotes, 1);
  assert.equal(resMeta.invalid.fieldNotes, 1);
  assert.deepEqual(resMeta.fieldNotesSaved["d1:stop:d1-s01"], {
    note: "Old note",
    stop_name: "Museum",
    data_revision: 1,
  });
});

test("v1.0.1 round-2 review fixes: migration lossless & restore-safe, corrupt primary precedence, suffix IDs, record-level data_revision, imap exact card match", async () => {
  // 1) Unicode whitespace parity on safePublicTripToken (\ufeff NOT stripped, \x85 & \x1c-\x1f stripped)
  assert.notEqual(ledger.safePublicTripToken("\ufeffUS:2027"), ledger.safePublicTripToken("US:2027"));
  assert.equal(ledger.safePublicTripToken("\x85US:2027"), ledger.safePublicTripToken("US:2027"));
  assert.equal(ledger.safePublicTripToken("\x1fUS:2027\x1c"), ledger.safePublicTripToken("US:2027"));

  // 2) Suffix-ending raw trip IDs (e.g. CUSTOM-2027-shop) discovered cleanly in findMatchingLegacyTripIds
  const shopSuffixPub = ledger.safePublicTripToken("CUSTOM-2027-shop");
  const shopSuffixMem = makeMemStorage({
    "travel-chk-CUSTOM-2027-shop": JSON.stringify({ "pack-1": true }),
    "travel-chk-CUSTOM-2027-shop-stops": JSON.stringify({ "d1:stop:d1-s01": { state: "visited" } }),
  });
  assert.deepEqual(ledger.findMatchingLegacyTripIds(shopSuffixMem, shopSuffixPub, []), ["CUSTOM-2027-shop"]);

  // 3) Lossless primary migration (preserves legacy 3rd-currency event without fx_to_base)
  //    + allowRestoreDeleted survives subsequent migrations + alias tombstone NEVER deletes active primary event
  const migPub = ledger.safePublicTripToken("MIXED-FX-2027");
  const aliasId = "trip-alias-99";
  const canonKey = `travel:${migPub}:solo-ledger:v1`;
  const migMem = makeMemStorage({
    "travel:MIXED-FX-2027:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "MIXED-FX-2027",
      base_currency: "CNY",
      events: [
        { event_id: "ev-cny-1", ts: "2027-01-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
        { event_id: "ev-usd-nofx", ts: "2027-01-01T02:00:00Z", kind: "expense", amount_minor: 5000, currency: "USD", fx_to_base: "", base_currency: "CNY", category: "购物" },
      ],
      deleted_ids: ["ev-undone-old"],
    }),
    [`travel:${aliasId}:solo-ledger:v1`]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: aliasId,
      base_currency: "CNY",
      events: [
        { event_id: "ev-undone-old", ts: "2027-01-01T00:00:00Z", kind: "expense", amount_minor: 300, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" },
        { event_id: "ev-alias-ok", ts: "2027-01-01T03:00:00Z", kind: "expense", amount_minor: 800, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "门票" },
      ],
      deleted_ids: ["ev-cny-1"],
    }),
  });
  const migCfg = { tripId: migPub, storageKey: canonKey, baseCurrency: "CNY", legacyTripIds: [aliasId] };
  const mig1 = ledger.migrateLedgerKeys(migMem, migCfg);
  assert.equal(mig1.migrated, true);
  const st1 = ledger.loadStateFromStorage(migMem, canonKey, migCfg);
  const ids1 = st1.events.map((e) => e.event_id).sort();
  assert.deepEqual(ids1, ["ev-alias-ok", "ev-cny-1", "ev-usd-nofx"]);

  // Explicitly restore ev-undone-old via allowRestoreDeleted=true -> next migration MUST NOT re-delete it!
  const restRes = await ledger.commitLedgerMutation(
    migMem,
    canonKey,
    migCfg,
    {
      type: "import",
      allowRestoreDeleted: true,
      events: [
        { event_id: "ev-undone-old", ts: "2027-01-01T00:00:00Z", kind: "expense", amount_minor: 300, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" },
      ],
    },
    { locks: makeFakeWebLocks() }
  );
  assert.equal(restRes.ok, true);
  assert.ok(restRes.state.events.some((e) => e.event_id === "ev-undone-old"));

  const mig2 = ledger.migrateLedgerKeys(migMem, migCfg);
  assert.equal(mig2.migrated, false);
  const st2 = ledger.loadStateFromStorage(migMem, canonKey, migCfg);
  assert.ok(st2.events.some((e) => e.event_id === "ev-undone-old"), "restored event must NOT be re-deleted on next migration");

  // 4) Corrupt primary raw-ID takes precedence over healthy alias in BOTH inspectStorageState AND migrateLedgerKeys
  const cpPub = ledger.safePublicTripToken("CORRUPT-PRIMARY-2027");
  const cpAlias = "trip-healthy-alias";
  const cpMem = makeMemStorage({
    "travel:CORRUPT-PRIMARY-2027:solo-ledger:v1": "{corrupt-primary",
    [`travel:${cpAlias}:solo-ledger:v1`]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: cpAlias,
      base_currency: "CNY",
      events: [],
      deleted_ids: [],
    }),
  });
  const cpCanon = `travel:${cpPub}:solo-ledger:v1`;
  const cpCfg = { tripId: cpPub, storageKey: cpCanon, baseCurrency: "CNY", legacyTripIds: [cpAlias] };
  const cpInspect = ledger.inspectStorageState(cpMem, cpCanon, cpCfg);
  assert.equal(cpInspect.ok, false);
  assert.equal(cpInspect.sourceKey, "travel:CORRUPT-PRIMARY-2027:solo-ledger:v1");
  const cpMig = ledger.migrateLedgerKeys(cpMem, cpCfg);
  assert.equal(cpMig.blocked, true);
  assert.equal(cpMig.sourceKey, "travel:CORRUPT-PRIMARY-2027:solo-ledger:v1");
  assert.equal(cpMem.getItem(cpCanon), null);

  // 5) Checkin & tripPack & buildTripPack preserve record-level stop_name & data_revision
  const chkRes = checkin.toggleStopDone({}, "d1:stop:d1-s01", "2027-04-10T10:00:00+09:00", {
    stop_name: "Museum",
    data_revision: 1,
  });
  assert.equal(chkRes.doneMap["d1:stop:d1-s01"].stop_name, "Museum");
  assert.equal(chkRes.doneMap["d1:stop:d1-s01"].data_revision, 1);

  const tpMem2 = makeMemStorage();
  const restPack = await tripPack.commitProgressRestoreLocked(
    tpMem2,
    { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "f", fieldNotesKey: "n", lockName: "lk-rev" },
    {
      dataRevision: 1,
      checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "Museum" }],
      fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Old note", stop_name: "Museum" }],
    },
    { locks: makeFakeWebLocks(), currentMaps: {} }
  );
  assert.equal(restPack.doneMap["d1:stop:d1-s01"].stop_name, "Museum");
  assert.equal(restPack.doneMap["d1:stop:d1-s01"].data_revision, 1);

  const builtPack = ledger.buildTripPack({
    tripId: "trp_rev",
    dataRevision: 2,
    baseCurrency: "CNY",
    ledgerState: ledger.freshState({ tripId: "trp_rev", baseCurrency: "CNY" }),
    checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "Museum", data_revision: 1 }],
    fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Old note", stop_name: "Museum", data_revision: 1 }],
  });
  assert.equal(builtPack.data_revision, 2);
  assert.equal(builtPack.checkins[0].data_revision, 1);
  assert.equal(builtPack.checkins[0].stop_name, "Museum");
  assert.equal(builtPack.field_notes[0].data_revision, 1);
  assert.equal(builtPack.field_notes[0].stop_name, "Museum");

  // 6) imap.selectImapStop checks exact card match BEFORE raw fallback and never uses suffix matching
  const imapMod = require(path.join(JS_DIR, "imap.js"));
  const openedPopups = [];
  const fakeCards = [
    { dataset: { imstop: "1:x", rawStopId: "x" }, classList: { _s: new Set(), toggle(c, on) { if (on) this._s.add(c); else this._s.delete(c); } } },
    { dataset: { imstop: "2:1:x", rawStopId: "1:x" }, classList: { _s: new Set(), toggle(c, on) { if (on) this._s.add(c); else this._s.delete(c); } } },
  ];
  const origDoc = global.document;
  const origWin = global.window;
  const origL = global.L;
  try {
    const fakeEl = { innerHTML: "", textContent: "", style: {}, addEventListener() {}, clientWidth: 400, clientHeight: 400 };
    global.document = {
      getElementById: () => fakeEl,
      querySelectorAll: (sel) => (sel === ".im-card" ? fakeCards : []),
    };
    const layerStub = { addTo() { return this; }, clearLayers() {} };
    global.L = {
      map: () => ({
        createPane: () => ({ style: {} }),
        hasLayer: () => false,
        removeLayer() {},
        on() {},
        invalidateSize() {},
        fitBounds() {},
        panTo() {},
      }),
      tileLayer: () => ({ on() {}, addTo() {} }),
      layerGroup: () => layerStub,
      divIcon: () => ({}),
      marker: (_ll) => ({
        bindPopup() { return this; },
        addTo() { return this; },
        on() { return this; },
        getLatLng: () => [0, 0],
        openPopup() { openedPopups.push("2:1:x"); },
      }),
      polyline: () => ({ addTo() {} }),
    };
    global.window = { L: global.L };
    const ctrl = imapMod.createImapController({
      appData: {
        imap: {
          days: [
            { day_index: 1, color: "#c00", stops: [{ index: 1, stop_id: "x", name: "NoCoord", time: "09:00", lat: null, lon: null, nav: { primary_label: "G", secondary_label: "A", from_me_url: "#", primary_url: "#", secondary_url: "#" } }] },
            { day_index: 2, color: "#00c", stops: [{ index: 1, stop_id: "1:x", name: "HasCoord", time: "10:00", lat: 35.6, lon: 139.7, nav: { primary_label: "G", secondary_label: "A", from_me_url: "#", primary_url: "#", secondary_url: "#" } }] },
          ],
        },
      },
      appLang: "en",
      i18nMod: { localizeProviderLabel: (x) => x },
      t: (k) => k,
      esc: (s) => String(s || ""),
      resolveMedia: () => "",
      mapLinkHref: (u) => u,
      mapLinkTarget: "",
      adaptMobileMapLinks() {},
      prefersReducedMotion: () => true,
    });
    ctrl.initImapIfNeeded();
    ctrl.selectImapStop("1:x", true);
    assert.equal(fakeCards[0].classList._s.has("selected"), true);
    assert.equal(fakeCards[1].classList._s.has("selected"), false);
    assert.deepEqual(openedPopups, [], "exact card 1:x without coords must NEVER open marker 2:1:x");
    await new Promise((r) => setTimeout(r, 120));
  } finally {
    global.document = origDoc;
    global.window = origWin;
    global.L = origL;
  }
});

test("v1.0.1 round-3 review fixes: deterministic alias tombstone order, cross-TZ refund topology, prototype-safe event_id, missing-FX recovery/set_fx, cross-rev restore guard & meal cand typo", async () => {
  // 1) Enumeration-order-independent alias tombstone precedence:
  //    OLD-RAW still has exp-1, while its newer public token oldPub undid exp-1.
  //    Regardless of key insertion order in localStorage, exp-1 MUST stay undone!
  const targetPub = ledger.safePublicTripToken("NEW-TRIP-2027");
  const oldPub = ledger.safePublicTripToken("OLD-RAW-2027");
  const canonKey = `travel:${targetPub}:solo-ledger:v1`;
  const rawPayload = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "OLD-RAW-2027",
    base_currency: "CNY",
    events: [
      { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
      { event_id: "exp-keep", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 900, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" },
    ],
    deleted_ids: [],
  });
  const pubPayload = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: oldPub,
    base_currency: "CNY",
    events: [],
    deleted_ids: ["exp-1"],
  });
  for (const entries of [
    [[`travel:OLD-RAW-2027:solo-ledger:v1`, rawPayload], [`travel:${oldPub}:solo-ledger:v1`, pubPayload]],
    [[`travel:${oldPub}:solo-ledger:v1`, pubPayload], [`travel:OLD-RAW-2027:solo-ledger:v1`, rawPayload]],
  ]) {
    const mem = makeMemStorage(Object.fromEntries(entries));
    const cfg = { tripId: targetPub, storageKey: canonKey, baseCurrency: "CNY", legacyTripIds: [oldPub] };
    ledger.migrateLedgerKeys(mem, cfg);
    const st = ledger.loadStateFromStorage(mem, canonKey, cfg);
    assert.deepEqual(st.events.map((e) => e.event_id), ["exp-keep"]);
    assert.ok(st.deleted_ids.includes("exp-1"));
  }

  // 2) Cross-timezone expense (+09:00) + refund (Z): refund MUST NEVER sort ahead of its expense!
  const tzPub = ledger.safePublicTripToken("TZ-TOPO-2027");
  const tzCanon = `travel:${tzPub}:solo-ledger:v1`;
  const tzMem = makeMemStorage({
    "travel:TZ-TOPO-2027:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "TZ-TOPO-2027",
      base_currency: "CNY",
      events: [
        { event_id: "exp-tz", ts: "2027-05-01T10:30:00+09:00", kind: "expense", amount_minor: 1000, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮" },
        { event_id: "ref-tz", ts: "2027-05-01T02:00:00Z", kind: "refund", reverses_event_id: "exp-tz", amount_minor: 500, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮" },
      ],
      deleted_ids: [],
    }),
  });
  const tzCfg = { tripId: tzPub, storageKey: tzCanon, baseCurrency: "CNY", legacyTripIds: [] };
  ledger.migrateLedgerKeys(tzMem, tzCfg);
  const tzState = ledger.loadStateFromStorage(tzMem, tzCanon, tzCfg);
  const tzDraft = ledger.exportLedgerDraft(tzState, tzCfg);
  assert.deepEqual(tzDraft.events.map((e) => e.event_id), ["exp-tz", "ref-tz"]);

  // 3) Prototype property names as event_id ("constructor", "toString") MUST NOT collide with Object.prototype
  const protoPub = ledger.safePublicTripToken("PROTO-2027");
  const protoCanon = `travel:${protoPub}:solo-ledger:v1`;
  const protoMem = makeMemStorage({
    "travel:PROTO-2027:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "PROTO-2027",
      base_currency: "CNY",
      events: [
        { event_id: "constructor", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 400, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
        { event_id: "toString", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 600, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" },
      ],
      deleted_ids: [],
    }),
  });
  const protoCfg = { tripId: protoPub, storageKey: protoCanon, baseCurrency: "CNY", legacyTripIds: [] };
  ledger.migrateLedgerKeys(protoMem, protoCfg);
  const protoSt = ledger.loadStateFromStorage(protoMem, protoCanon, protoCfg);
  assert.deepEqual(protoSt.events.map((e) => e.event_id), ["constructor", "toString"]);
  const undoProto = ledger.applyLedgerOp(protoSt, { type: "undo", eventId: "constructor" }, protoCfg);
  assert.equal(undoProto.ok, true);
  assert.deepEqual(undoProto.state.events.map((e) => e.event_id), ["toString"]);

  // 4) Legacy missing-FX recovery from trustworthy base_amount_minor + explicit set_fx op
  const fxState = {
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_fx",
    base_currency: "CNY",
    events: [
      { event_id: "exp-recoverable", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 10000, currency: "USD", fx_to_base: "", base_currency: "CNY", base_amount_minor: 72000, category: "购物" },
      { event_id: "exp-unresolved", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 5000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "餐饮" },
    ],
    deleted_ids: [],
  };
  const expDraft = ledger.exportLedgerDraft(fxState, { tripId: "trp_fx", baseCurrency: "CNY" });
  assert.equal(expDraft.events[0].fx_to_base, "7.2");
  assert.equal(ledger.findMissingFxEvents({ events: expDraft.events, base_currency: "CNY" }, "CNY").length, 1);
  const setFxRes = ledger.applyLedgerOp(fxState, { type: "set_fx", eventId: "exp-unresolved", fx_to_base: "7.8" }, { baseCurrency: "CNY" });
  assert.equal(setFxRes.ok, true);
  assert.equal(setFxRes.event.base_amount_minor, 39000);

  // 5) tripPack passes { rec, dataRevision } to resolveStopKey + resolveMealCand upgrades typographic cand_id
  const tpMem = makeMemStorage({
    d: JSON.stringify({ "d1:stop:d1-s01": { state: "skipped", stop_name: "Airport", data_revision: 2 } }),
    n: JSON.stringify({ "d1:stop:d1-s01": { note: "V2 airport note", stop_name: "Airport", data_revision: 2 } }),
  });
  const resGuard = await tripPack.commitProgressRestoreLocked(
    tpMem,
    { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "f", fieldNotesKey: "n", lockName: "lk-guard" },
    {
      dataRevision: 1,
      checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "Museum" }],
      mealChoices: [{ day_id: "d1", meal_id: "m1", cand_id: "c'Foo" }],
      fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Old note", stop_name: "Museum" }],
    },
    {
      locks: makeFakeWebLocks(),
      currentMaps: {
        doneStops: { "d1:stop:d1-s01": { state: "skipped", stop_name: "Airport", data_revision: 2 } },
        fieldNotesSaved: { "d1:stop:d1-s01": { note: "V2 airport note", stop_name: "Airport", data_revision: 2 } },
      },
      resolveStopKey: (k, ctx) => (ctx && ctx.dataRevision === 1 && ctx.rec && ctx.rec.stop_name !== "Airport" ? null : k),
      resolveMealKey: (k) => k,
      resolveMealCand: (_mk, cid) => (cid === "c'Foo" ? "c\u2019Foo" : cid),
    }
  );
  assert.equal(resGuard.unresolved.checkins.length, 1);
  assert.equal(resGuard.unresolved.fieldNotes.length, 1);
  assert.equal(resGuard.doneMap["d1:stop:d1-s01"].state, "skipped", "existing v2 stop state MUST NOT be overwritten");
  assert.equal(resGuard.fieldNotesSaved["d1:stop:d1-s01"].note, "V2 airport note", "existing v2 note MUST NOT be overwritten");
  assert.equal(resGuard.mealChoices["d1:meal:m1"], "c\u2019Foo");
});

test("v1.0.1 round-4 review fixes: chained rename migrated_sources inheritance, cross-alias orphan refund prevention, order-independent read fallback, numeric ID compat, canonical implied FX, set_fx CAS & local/0 snapshot", async () => {
  // 1) Chained rename: OLD-RAW undid exp-1 -> migrated to oldPub -> restored via allowRestoreDeleted=true -> renamed to newPub
  const oldPub = ledger.safePublicTripToken("CHAIN-OLD-2027");
  const newPub = ledger.safePublicTripToken("CHAIN-NEW-2027");
  const mem1 = makeMemStorage({
    "travel:CHAIN-OLD-2027:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "CHAIN-OLD-2027",
      base_currency: "CNY",
      events: [],
      deleted_ids: ["exp-1"],
    }),
  });
  const oldCfg = { tripId: oldPub, storageKey: `travel:${oldPub}:solo-ledger:v1`, baseCurrency: "CNY", legacyTripIds: [] };
  ledger.migrateLedgerKeys(mem1, oldCfg);
  const restored = await ledger.commitLedgerMutation(
    mem1,
    oldCfg.storageKey,
    oldCfg,
    {
      type: "import",
      allowRestoreDeleted: true,
      events: [{ event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" }],
    },
    { locks: makeFakeWebLocks() }
  );
  assert.equal(restored.ok, true);
  const newCfg = { tripId: newPub, storageKey: `travel:${newPub}:solo-ledger:v1`, baseCurrency: "CNY", legacyTripIds: [oldPub] };
  ledger.migrateLedgerKeys(mem1, newCfg);
  const stNew = ledger.loadStateFromStorage(mem1, newCfg.storageKey, newCfg);
  assert.deepEqual(stNew.events.map((e) => e.event_id), ["exp-1"], "restored event MUST survive chained rename");
  assert.equal(stNew.deleted_ids.includes("exp-1"), false);

  // 2) Cross-alias-group tombstone MUST NOT leave orphan refund (trip-a has exp+ref, trip-b deletes exp)
  const orphPub = ledger.safePublicTripToken("ORPHAN-GUARD-2027");
  const orphMem = makeMemStorage({
    "travel:trip-a:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trip-a",
      base_currency: "CNY",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
        { event_id: "ref-1", ts: "2027-05-01T02:00:00Z", kind: "refund", reverses_event_id: "exp-1", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
      ],
      deleted_ids: [],
    }),
    "travel:trip-b:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trip-b",
      base_currency: "CNY",
      events: [],
      deleted_ids: ["exp-1"],
    }),
  });
  const orphCfg = { tripId: orphPub, storageKey: `travel:${orphPub}:solo-ledger:v1`, baseCurrency: "CNY", legacyTripIds: ["trip-a", "trip-b"] };
  ledger.migrateLedgerKeys(orphMem, orphCfg);
  const orphSt = ledger.loadStateFromStorage(orphMem, orphCfg.storageKey, orphCfg);
  assert.deepEqual(orphSt.events, [], "orphan refund must NOT survive when its expense is tombstoned by another alias");

  // 3) Read-only fallback (when canonical missing / quota fails) is enumeration-order-independent
  const roPub = ledger.safePublicTripToken("RO-NEW-2027");
  const roOldPub = ledger.safePublicTripToken("RO-OLD-2027");
  const roRaw = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: "RO-OLD-2027",
    base_currency: "CNY",
    events: [
      { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
      { event_id: "keep-1", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 800, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" },
    ],
    deleted_ids: [],
  });
  const roPubData = JSON.stringify({
    schema: "solo-ledger-draft/v1",
    trip_id: roOldPub,
    base_currency: "CNY",
    events: [],
    deleted_ids: ["exp-1"],
  });
  for (const pairs of [
    [["travel:RO-OLD-2027:solo-ledger:v1", roRaw], [`travel:${roOldPub}:solo-ledger:v1`, roPubData]],
    [[`travel:${roOldPub}:solo-ledger:v1`, roPubData], ["travel:RO-OLD-2027:solo-ledger:v1", roRaw]],
  ]) {
    const roMem = makeMemStorage(Object.fromEntries(pairs));
    const roRes = ledger.inspectStorageState(roMem, `travel:${roPub}:solo-ledger:v1`, {
      tripId: roPub,
      baseCurrency: "CNY",
      legacyTripIds: [roOldPub],
    });
    assert.equal(roRes.ok, true);
    assert.deepEqual(roRes.state.events.map((e) => e.event_id), ["keep-1"]);
  }

  // 4) Legacy numeric event_id=123 normalized to string "123": cross-import dedupes cleanly without corrupting storage
  const numKey = "travel:trp_num:solo-ledger:v1";
  const numMem = makeMemStorage({
    [numKey]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_num",
      base_currency: "CNY",
      events: [{ event_id: 123, ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" }],
      deleted_ids: [],
    }),
  });
  const numCfg = { tripId: "trp_num", baseCurrency: "CNY" };
  const numImp = await ledger.commitLedgerMutation(
    numMem,
    numKey,
    numCfg,
    {
      type: "import",
      events: [{ event_id: "123", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" }],
    },
    { locks: makeFakeWebLocks() }
  );
  assert.equal(numImp.ok, true);
  assert.equal(numImp.stats.added, 0);
  assert.equal(numImp.stats.skipped, 1);
  assert.equal(ledger.inspectStorageState(numMem, numKey, numCfg).ok, true);

  // 5) Canonical read recovers implied FX from trustworthy base_amount_minor -> refund matches export identically
  const fxCanonKey = "travel:trp_fxcanon:solo-ledger:v1";
  const fxCanonMem = makeMemStorage({
    [fxCanonKey]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_fxcanon",
      base_currency: "CNY",
      events: [{ event_id: "exp-jpy", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "JPY", fx_to_base: "", base_currency: "CNY", base_amount_minor: 5000, category: "餐饮" }],
      deleted_ids: [],
    }),
  });
  const fxCanonState = ledger.loadStateFromStorage(fxCanonMem, fxCanonKey, { tripId: "trp_fxcanon", baseCurrency: "CNY" });
  assert.equal(fxCanonState.events[0].fx_to_base, "0.05");
  const refQ = ledger.resolveRefundQuote(fxCanonState.events[0], 1000, "CNY", ledger.DEFAULT_MINOR, "0.04", null, "JPY");
  assert.equal(refQ.base_amount_minor, 5000, "refund must use recovered 0.05 (5000 fen), NOT default 0.04");

  // 6) Two-tab set_fx CAS guard: Tab B stale dialog cannot overwrite Tab A's committed FX
  const casKey = "travel:trp_cas:solo-ledger:v1";
  const casMem = makeMemStorage({
    [casKey]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_cas",
      base_currency: "CNY",
      events: [{ event_id: "exp-eur", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "购物" }],
      deleted_ids: [],
    }),
  });
  const casCfg = { tripId: "trp_cas", baseCurrency: "CNY" };
  const casLocks = makeFakeWebLocks();
  const cas1 = await ledger.commitLedgerMutation(casMem, casKey, casCfg, { type: "set_fx", eventId: "exp-eur", fx_to_base: "7.2", expected_fx_to_base: "" }, { locks: casLocks });
  assert.equal(cas1.ok, true);
  const cas2 = await ledger.commitLedgerMutation(casMem, casKey, casCfg, { type: "set_fx", eventId: "exp-eur", fx_to_base: "7.8", expected_fx_to_base: "" }, { locks: casLocks });
  assert.equal(cas2.ok, false);
  assert.equal(cas2.conflict, true);
  assert.equal(cas2.code, "fx_already_set");
  assert.equal(ledger.loadStateFromStorage(casMem, casKey, casCfg).events[0].fx_to_base, "7.2");
  const casSame = await ledger.commitLedgerMutation(casMem, casKey, casCfg, { type: "set_fx", eventId: "exp-eur", fx_to_base: "7.2", expected_fx_to_base: "" }, { locks: casLocks });
  assert.equal(casSame.ok, true);

  // 7) tripPack preserves local & numeric 0 snapshots and rejects ambiguous meal candidate without clobbering
  const tpSnapMem = makeMemStorage({ m: JSON.stringify({ "d1:meal:m1": "cand-b" }) });
  const snapRes = await tripPack.commitProgressRestoreLocked(
    tpSnapMem,
    { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "f", fieldNotesKey: "n", lockName: "lk-snap" },
    {
      dataRevision: 1,
      checkins: [
        { day_id: "d1", stop_id: "d1-s01", state: "visited", local: "空港" },
        { day_id: "d1", stop_id: "d1-s02", state: "visited", stop_name: 0 },
      ],
      mealChoices: [{ day_id: "d1", meal_id: "m1", cand_id: "c'Foo" }],
      fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Note", local: "空港" }],
    },
    {
      locks: makeFakeWebLocks(),
      currentMaps: { mealChoices: { "d1:meal:m1": "cand-b" } },
      resolveMealKey: (k) => k,
      resolveMealCand: () => null,
    }
  );
  assert.equal(snapRes.doneMap["d1:stop:d1-s01"].stop_name, "空港");
  assert.equal(snapRes.doneMap["d1:stop:d1-s02"].stop_name, "0");
  assert.equal(snapRes.fieldNotesSaved["d1:stop:d1-s01"].stop_name, "空港");
  assert.equal(snapRes.unresolved.meals.length, 1);
  assert.equal(snapRes.mealChoices["d1:meal:m1"], "cand-b", "ambiguous meal cand MUST NOT overwrite existing choice");
});

test("v1.0.1 round-5 review fixes: dual stop_name+local snapshot, successor FX precedence, existing-canonical quota fallback & numeric set_fx idempotence", async () => {
  // 1) Checkin & field_note preserve BOTH stop_name AND local across restore & buildTripPack
  const locMem = makeMemStorage();
  const locRes = await tripPack.commitProgressRestoreLocked(
    locMem,
    { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "f", fieldNotesKey: "n", lockName: "lk-loc" },
    {
      dataRevision: 1,
      checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "机场", local: "空港" }],
      fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Gate 5", stop_name: "机场", local: "空港" }],
    },
    { locks: makeFakeWebLocks(), currentMaps: {} }
  );
  assert.equal(locRes.doneMap["d1:stop:d1-s01"].stop_name, "机场");
  assert.equal(locRes.doneMap["d1:stop:d1-s01"].local, "空港");
  assert.equal(locRes.fieldNotesSaved["d1:stop:d1-s01"].stop_name, "机场");
  assert.equal(locRes.fieldNotesSaved["d1:stop:d1-s01"].local, "空港");
  const normLoc = checkin.normalizeCheckinEntry(locRes.doneMap["d1:stop:d1-s01"]);
  assert.equal(normLoc.local, "空港");
  const packedLoc = ledger.buildTripPack({
    tripId: "trp_loc",
    dataRevision: 2,
    baseCurrency: "CNY",
    ledgerState: ledger.freshState({ tripId: "trp_loc", baseCurrency: "CNY" }),
    checkins: [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "机场", local: "空港", data_revision: 1 }],
    fieldNotes: [{ day_id: "d1", stop_id: "d1-s01", note: "Gate 5", stop_name: "机场", local: "空港", data_revision: 1 }],
  });
  assert.equal(packedLoc.checkins[0].local, "空港");
  assert.equal(packedLoc.field_notes[0].local, "空港");

  // 2) Successor alias FX enrichment: trip-a lacks FX, trip-b migrated from trip-a & set FX 7.2,
  //    trip-c lists BOTH trip-b and trip-a -> successor FX 7.2 / 7200 MUST win!
  const memSucc = makeMemStorage({
    "travel:trip-a:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trip-a",
      base_currency: "CNY",
      events: [{ event_id: "exp-eur-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "购物" }],
      deleted_ids: [],
    }),
    "travel:trip-b:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trip-b",
      base_currency: "CNY",
      events: [{ event_id: "exp-eur-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.2", base_currency: "CNY", base_amount_minor: 7200, category: "购物" }],
      deleted_ids: [],
      migrated_sources: { "travel:trip-a:solo-ledger:v1": { deleted_ids: [] } },
    }),
  });
  const cfgC = { tripId: "trip-c", storageKey: "travel:trip-c:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trip-b", "trip-a"] };
  const roC = ledger.inspectStorageState(memSucc, cfgC.storageKey, cfgC);
  assert.equal(roC.ok, true);
  assert.equal(roC.state.events[0].fx_to_base, "7.2");
  assert.equal(roC.state.events[0].base_amount_minor, 7200);
  ledger.migrateLedgerKeys(memSucc, cfgC);
  const stC = ledger.loadStateFromStorage(memSucc, cfgC.storageKey, cfgC);
  assert.equal(stC.events[0].fx_to_base, "7.2");
  assert.equal(stC.events[0].base_amount_minor, 7200);

  // 3) Existing canonical key + unmigrated alias (quota failed on write): inspectStorageState still returns BOTH events
  const qMem = makeMemStorage({
    "travel:trp_qnew:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_qnew",
      base_currency: "CNY",
      events: [{ event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" }],
      deleted_ids: [],
    }),
    "travel:trp_qold:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_qold",
      base_currency: "CNY",
      events: [{ event_id: "keep-1", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 2000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" }],
      deleted_ids: [],
    }),
  });
  const qRes = ledger.inspectStorageState(qMem, "travel:trp_qnew:solo-ledger:v1", {
    tripId: "trp_qnew",
    baseCurrency: "CNY",
    legacyTripIds: ["trp_qold"],
  });
  assert.equal(qRes.ok, true);
  assert.deepEqual(qRes.state.events.map((e) => e.event_id), ["exp-1", "keep-1"]);

  // 4) set_fx numeric decimal idempotence: "7.2" == "7.20" succeeds without false conflict
  const eqState = {
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_eq",
    base_currency: "CNY",
    events: [{ event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.2", base_currency: "CNY", base_amount_minor: 7200, category: "购物" }],
    deleted_ids: [],
  };
  const eqRes = ledger.applyLedgerOp(
    eqState,
    { type: "set_fx", eventId: "exp-1", fx_to_base: "7.20", expected_fx_to_base: "" },
    { baseCurrency: "CNY" }
  );
  assert.equal(eqRes.ok, true);
  assert.equal(eqRes.alreadySet, true);
});

test("v1.0.1 round-6 review fixes: flight snapshot/rev restore guard, alt name + zero buildTripPack, primary-corrupt isolation, refund provenance/excluded memory & FX reset chain", async () => {
  // 1) trip_pack flight restore rejects cross-rev bare ID and mismatched snapshot (never retried via bare array, never clobbers confirmed)
  const fltMem = makeMemStorage({
    "travel-chk-t1-flown": JSON.stringify({
      "flt-01": { flight_id: "flt-01", origin: "HND", destination: "KIX", dep_date: "2027-04-10", flight_no: "NH202" },
    }),
  });
  const resolveFlight = (id, ctx) => {
    const target = id === "flt-old-tok" ? "flt-01" : id === "flt-01" ? "flt-01" : "";
    if (!target) return { ok: false, target: "", reason: "missing_flight" };
    if (ctx && ctx.hasSnapshot && ctx.snapshot) {
      const ok =
        ctx.snapshot.origin === "HND" &&
        ctx.snapshot.destination === "KIX" &&
        ctx.snapshot.dep_date === "2027-04-10" &&
        ctx.snapshot.flight_no === "NH202";
      return { ok, target, reason: ok ? "" : "flight_snapshot_mismatch" };
    }
    if (ctx && ctx.packRevision !== 2) return { ok: false, target, reason: "flight_revision_mismatch" };
    return { ok: true, target, reason: "" };
  };
  const badSnapRes = await tripPack.commitProgressRestoreLocked(
    fltMem,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "travel-chk-t1-flown", fieldNotesKey: "k-n" },
    {
      dataRevision: 2,
      flownFlights: [{ flight_id: "flt-old-tok", origin: "LAX", destination: "JFK", dep_date: "2027-04-10", flight_no: "AA1" }],
      flownFlightIds: ["flt-old-tok", "flt-01"],
    },
    { resolveFlightKey: resolveFlight }
  );
  assert.equal(badSnapRes.applied.flown, 0);
  assert.equal(badSnapRes.flownSaved["flt-01"].origin, "HND");

  const bareCrossRevMem = makeMemStorage();
  const bareRes = await tripPack.commitProgressRestoreLocked(
    bareCrossRevMem,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "travel-chk-t2-flown", fieldNotesKey: "k-n" },
    { dataRevision: 1, flownFlights: [], flownFlightIds: ["flt-01"] },
    { resolveFlightKey: resolveFlight }
  );
  assert.equal(bareRes.applied.flown, 0);
  assert.equal(bareRes.unresolved.flown.length, 1);

  // 2) Dual stop_name + name + local preservation & buildTripPack numeric 0 / boolean rejection
  const altRest = tripPack.mergeRestoredCheckins(
    {},
    [{ day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: "机场", name: "Airport", local: "空港" }],
    null,
    { packDataRevision: 1 }
  );
  assert.equal(altRest.doneMap["d1:stop:d1-s01"].stop_name, "机场");
  assert.equal(altRest.doneMap["d1:stop:d1-s01"].name, "Airport");
  assert.equal(altRest.doneMap["d1:stop:d1-s01"].local, "空港");
  const normAlt = checkin.normalizeCheckinEntry(altRest.doneMap["d1:stop:d1-s01"]);
  assert.equal(normAlt.name, "Airport");

  const numPack = ledger.buildTripPack({
    tripId: "trp_zero",
    baseCurrency: "CNY",
    ledgerState: { schema: "solo-ledger-draft/v1", trip_id: "trp_zero", base_currency: "CNY", events: [], deleted_ids: [] },
    checkins: [
      { day_id: "d1", stop_id: "d1-s01", state: "visited", stop_name: 0, local: 0 },
      { day_id: "d1", stop_id: "d1-s02", state: "visited", stop_name: true, name: "Airport", local: false },
    ],
    fieldNotes: [
      { day_id: "d1", stop_id: "d1-s01", note: "Zero gate", stop_name: 0, local: 0 },
      { day_id: "d1", stop_id: "d1-s02", note: "Alt name", stop_name: "机场", name: "Airport" },
    ],
  });
  assert.equal(numPack.checkins[0].stop_name, "0");
  assert.equal(numPack.checkins[1].stop_name, undefined);
  assert.equal(numPack.checkins[1].name, "Airport");
  assert.equal(numPack.field_notes[0].stop_name, "0");
  assert.equal(numPack.field_notes[1].name, "Airport");

  // 3) Healthy canonical + corrupt raw primary + healthy alias: inspectStorageState keeps canonical, reports legacyBlocked, excludes alias
  const rawPri = "MY-RAW-TRIP-99";
  const pubPri = ledger.safePublicTripToken(rawPri);
  const pCorruptMem = makeMemStorage({
    [`travel:${pubPri}:solo-ledger:v1`]: JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: pubPri,
      base_currency: "CNY",
      events: [{ event_id: "can-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" }],
      deleted_ids: [],
    }),
    [`travel:${rawPri}:solo-ledger:v1`]: "{corrupt-json",
    "travel:trp_alias99:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_alias99",
      base_currency: "CNY",
      events: [{ event_id: "al-1", ts: "2027-05-01T02:00:00Z", kind: "expense", amount_minor: 900, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "交通" }],
      deleted_ids: [],
    }),
  });
  const pInspect = ledger.inspectStorageState(pCorruptMem, `travel:${pubPri}:solo-ledger:v1`, {
    tripId: pubPri,
    baseCurrency: "CNY",
    legacyTripIds: ["trp_alias99"],
  });
  assert.equal(pInspect.ok, true);
  assert.equal(pInspect.legacyBlocked, true);
  assert.deepEqual(pInspect.state.events.map((e) => e.event_id), ["can-1"]);

  // 4) Conflicting same-ID expenses never borrow FX and never attach conflicting-source refund; excluded over-refund stays excluded after undo
  const confMem = makeMemStorage({
    "travel:trp_newc:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_newc",
      base_currency: "CNY",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "购物", linked_entity_id: "stop-b" },
        { event_id: "exp-2", ts: "2027-05-01T03:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
        { event_id: "ref-a", ts: "2027-05-01T04:00:00Z", kind: "refund", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", reverses_event_id: "exp-2" },
      ],
      deleted_ids: [],
    }),
    "travel:trp_oldc:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_oldc",
      base_currency: "CNY",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "购物", linked_entity_id: "stop-a" },
        { event_id: "ref-bad", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 1000, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", reverses_event_id: "exp-1", linked_entity_id: "stop-a" },
        { event_id: "exp-2", ts: "2027-05-01T03:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" },
        { event_id: "ref-b", ts: "2027-05-01T05:00:00Z", kind: "refund", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", reverses_event_id: "exp-2" },
      ],
      deleted_ids: [],
    }),
  });
  const confCfg = { tripId: "trp_newc", storageKey: "travel:trp_newc:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_oldc"] };
  ledger.migrateLedgerKeys(confMem, confCfg);
  const stAfterMig = ledger.loadStateFromStorage(confMem, confCfg.storageKey, confCfg);
  const exp1After = stAfterMig.events.find((e) => e.event_id === "exp-1");
  assert.equal(exp1After.fx_to_base, "");
  assert.equal(stAfterMig.events.some((e) => e.event_id === "ref-bad"), false);
  assert.equal(stAfterMig.events.some((e) => e.event_id === "ref-b"), false);

  const undoRes = await ledger.commitLedgerMutation(confMem, confCfg.storageKey, confCfg, { type: "undo", eventId: "ref-a" }, { locks: null });
  assert.equal(undoRes.ok, true);
  const stAfterUndo = ledger.loadStateFromStorage(confMem, confCfg.storageKey, confCfg);
  assert.equal(stAfterUndo.events.some((e) => e.event_id === "ref-b"), false);

  // 5) Chained FX reset survival across A -> B -> reset B -> C (even with reverse legacyTripIds and ZERO ledger entries)
  const fxChainMem = makeMemStorage({
    "travel:trp_fxa:solo-ledger:v1:fx": JSON.stringify({ rate: "7.2", as_of: "2027-04-01" }),
  });
  ledger.migrateLedgerKeys(fxChainMem, {
    tripId: "trp_fxb",
    storageKey: "travel:trp_fxb:solo-ledger:v1",
    baseCurrency: "CNY",
    legacyTripIds: ["trp_fxa"],
  });
  assert.equal(JSON.parse(fxChainMem.getItem("travel:trp_fxb:solo-ledger:v1:fx")).rate, "7.2");
  // Simulate user resetting B's FX override (preserving migrated_from)
  const prevBMeta = JSON.parse(fxChainMem.getItem("travel:trp_fxb:solo-ledger:v1:fx:migrated"));
  fxChainMem.removeItem("travel:trp_fxb:solo-ledger:v1:fx");
  fxChainMem.setItem(
    "travel:trp_fxb:solo-ledger:v1:fx:migrated",
    JSON.stringify({ v: 1, reset: true, migrated_from: prevBMeta.migrated_from })
  );
  // Rename B -> C passing legacyTripIds in reverse order ["trp_fxa", "trp_fxb"]
  ledger.migrateLedgerKeys(fxChainMem, {
    tripId: "trp_fxc",
    storageKey: "travel:trp_fxc:solo-ledger:v1",
    baseCurrency: "CNY",
    legacyTripIds: ["trp_fxa", "trp_fxb"],
  });
  assert.equal(fxChainMem.getItem("travel:trp_fxc:solo-ledger:v1:fx"), null);
  assert.equal(JSON.parse(fxChainMem.getItem("travel:trp_fxc:solo-ledger:v1:fx:migrated")).reset, true);
});

test("v1.0.1 round-7 review fixes: import linked_entity/parent conflict, refund FX guard, id-alias & covered bare flight skip, legacyBlocked diagnostics, parent-fp re-eval, duplicate provenance & FX quota stop", async () => {
  // 1) applyLedgerOp import rejects refund belonging to conflicting expense or mismatched linked_entity_id
  const impState = {
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_imp",
    base_currency: "CNY",
    events: [
      { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮", linked_entity_id: "stop-b" },
    ],
    deleted_ids: [],
  };
  const impRes = ledger.applyLedgerOp(
    impState,
    {
      type: "import",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮", linked_entity_id: "stop-a" },
        { event_id: "ref-1", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 1000, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮", reverses_event_id: "exp-1", linked_entity_id: "stop-a" },
      ],
    },
    { baseCurrency: "CNY" }
  );
  assert.equal(impRes.ok, true);
  assert.equal(impRes.stats.added, 0);
  assert.equal(impRes.stats.conflicts, 2);

  // 2) Duplicate refund FX enrichment skips when source parent conflicts; parent-fp re-evaluation accepts refund once source parent is fixed
  const rfxMem = makeMemStorage({
    "travel:trp_rfx_new:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_rfx_new",
      base_currency: "CNY",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "购物", linked_entity_id: "stop-b" },
        { event_id: "ref-dup", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 500, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "购物", reverses_event_id: "exp-1" },
      ],
      deleted_ids: [],
    }),
    "travel:trp_rfx_old:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1",
      trip_id: "trp_rfx_old",
      base_currency: "CNY",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "购物", linked_entity_id: "stop-a" },
        { event_id: "ref-dup", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 500, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "购物", reverses_event_id: "exp-1" },
        { event_id: "ref-extra", ts: "2027-05-01T03:00:00Z", kind: "refund", amount_minor: 200, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "购物", reverses_event_id: "exp-1" },
      ],
      deleted_ids: [],
    }),
  });
  const rfxCfg = { tripId: "trp_rfx_new", storageKey: "travel:trp_rfx_new:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_rfx_old"] };
  const rfxMig = ledger.migrateLedgerKeys(rfxMem, rfxCfg);
  assert.ok(Array.isArray(rfxMig.conflicts) && rfxMig.conflicts.length >= 2);
  const rfxSt1 = ledger.loadStateFromStorage(rfxMem, rfxCfg.storageKey, rfxCfg);
  assert.equal(rfxSt1.events.find((e) => e.event_id === "ref-dup").fx_to_base, "");
  assert.equal(rfxSt1.events.some((e) => e.event_id === "ref-extra"), false);

  // Fixing old source expense from stop-a -> stop-b lets ref-extra be reconsidered and merged!
  const fixedOld = JSON.parse(rfxMem.getItem("travel:trp_rfx_old:solo-ledger:v1"));
  fixedOld.events[0].linked_entity_id = "stop-b";
  rfxMem.setItem("travel:trp_rfx_old:solo-ledger:v1", JSON.stringify(fixedOld));
  const rfxSt2 = ledger.loadStateFromStorage(rfxMem, rfxCfg.storageKey, rfxCfg);
  assert.equal(rfxSt2.events.some((e) => e.event_id === "ref-extra"), true);

  // 3) trip_pack handles `id` alias in flownFlights AND skips already-covered canonical flight in bare flownFlightIds without false unresolved
  const fltMem2 = makeMemStorage();
  const resolveFlt2 = (id, ctx) => {
    const target = id === "flt-old" || id === "flt-01" ? "flt-01" : "";
    if (!target) return { ok: false, target: "", reason: "missing_flight" };
    if (ctx && ctx.hasSnapshot) {
      const ok = ctx.snapshot.origin === "HND" && ctx.snapshot.destination === "KIX";
      return { ok, target, reason: ok ? "" : "flight_snapshot_mismatch" };
    }
    if (ctx && ctx.packRevision !== 2) return { ok: false, target, reason: "flight_revision_mismatch" };
    return { ok: true, target, reason: "", snapshot: { flight_id: target, origin: "HND", destination: "KIX", dep_date: "2027-04-10", flight_no: "NH202" } };
  };
  const crossOk = await tripPack.commitProgressRestoreLocked(
    fltMem2,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    {
      dataRevision: 1,
      flownFlights: [{ id: "flt-old", origin: "HND", destination: "KIX", dep_date: "2027-04-10", flight_no: "NH202" }],
      flownFlightIds: ["flt-old", "flt-01"],
    },
    { resolveFlightKey: resolveFlt2 }
  );
  assert.equal(crossOk.applied.flown, 1);
  assert.equal(crossOk.unresolved.flown.length, 0);

  const badIdAlias = await tripPack.commitProgressRestoreLocked(
    makeMemStorage(),
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f2", fieldNotesKey: "k-n" },
    {
      dataRevision: 2,
      flownFlights: [{ id: "flt-old", origin: "LAX", destination: "JFK", dep_date: "2027-04-10", flight_no: "AA1" }],
      flownFlightIds: ["flt-old", "flt-01"],
    },
    { resolveFlightKey: resolveFlt2 }
  );
  assert.equal(badIdAlias.applied.flown, 0);

  // 4) loadStateFromStorage propagates non-enumerable _legacyBlocked diagnostics without polluting JSON.stringify
  const rawId7 = "RAW-PRI-R7";
  const pubId7 = ledger.safePublicTripToken(rawId7);
  const diagMem = makeMemStorage({
    [`travel:${pubId7}:solo-ledger:v1`]: JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: pubId7, base_currency: "CNY", events: [], deleted_ids: [],
    }),
    [`travel:${rawId7}:solo-ledger:v1`]: "{bad",
  });
  const diagSt = ledger.loadStateFromStorage(diagMem, `travel:${pubId7}:solo-ledger:v1`, {
    tripId: pubId7, baseCurrency: "CNY", legacyTripIds: [],
  });
  assert.equal(diagSt._legacyBlocked, true);
  assert.equal(diagSt._legacyCorruptKey, `travel:${rawId7}:solo-ledger:v1`);
  assert.equal(JSON.parse(JSON.stringify(diagSt))._legacyBlocked, undefined);

  // 5) Duplicate-only migration records source provenance so reverse-order rename C keeps B's FX 7.8 over A's 7.1
  const dupMem = makeMemStorage({
    "travel:trp_dupa:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_dupa", base_currency: "CNY",
      events: [{ event_id: "e1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.1", base_currency: "CNY", category: "餐饮" }],
      deleted_ids: [],
    }),
    "travel:trp_dupb:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_dupb", base_currency: "CNY",
      events: [{ event_id: "e1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "餐饮" }],
      deleted_ids: [],
    }),
  });
  ledger.migrateLedgerKeys(dupMem, { tripId: "trp_dupb", storageKey: "travel:trp_dupb:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_dupa"] });
  ledger.migrateLedgerKeys(dupMem, { tripId: "trp_dupc", storageKey: "travel:trp_dupc:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_dupa", "trp_dupb"] });
  const dupC = ledger.loadStateFromStorage(dupMem, "travel:trp_dupc:solo-ledger:v1", { tripId: "trp_dupc", baseCurrency: "CNY", legacyTripIds: ["trp_dupa", "trp_dupb"] });
  assert.equal(dupC.events[0].fx_to_base, "7.8");

  // 6) FX persistence quota failure stops without falling through to shorter stale predecessor
  let fxCapBytes = 36;
  const fxQuotaRaw = new Map([
    ["travel:trp_qfx_b:solo-ledger:v1:fx", JSON.stringify({ rate: "7.812345", as_of: "2027-05-02" })],
    ["travel:trp_qfx_a:solo-ledger:v1:fx", JSON.stringify({ rate: "7.2", as_of: "2027-05-01" })],
  ]);
  const fxQuotaStorage = {
    get length() { return fxQuotaRaw.size; },
    key(i) { return [...fxQuotaRaw.keys()][i] ?? null; },
    getItem(k) { return fxQuotaRaw.has(k) ? fxQuotaRaw.get(k) : null; },
    setItem(k, v) {
      if (k.endsWith(":fx") && String(v).length > fxCapBytes) {
        const err = new Error("QuotaExceededError");
        err.name = "QuotaExceededError";
        throw err;
      }
      fxQuotaRaw.set(k, String(v));
    },
    removeItem(k) { fxQuotaRaw.delete(k); },
  };
  const qfxCfg = { tripId: "trp_qfx_c", storageKey: "travel:trp_qfx_c:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_qfx_b", "trp_qfx_a"] };
  ledger.migrateLedgerKeys(fxQuotaStorage, qfxCfg);
  assert.equal(fxQuotaStorage.getItem("travel:trp_qfx_c:solo-ledger:v1:fx"), null);
  fxCapBytes = 1000;
  ledger.migrateLedgerKeys(fxQuotaStorage, qfxCfg);
  assert.equal(JSON.parse(fxQuotaStorage.getItem("travel:trp_qfx_c:solo-ledger:v1:fx")).rate, "7.812345");

  // 7) Round-8 P1 #2: import records conflicting parent BEFORE missing-FX early return so dependent manually-settled refund is rejected
  const impMissFxState = {
    schema: "solo-ledger-draft/v1",
    trip_id: "trp_impmissfx",
    base_currency: "CNY",
    events: [
      { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "7.5", base_currency: "CNY", category: "餐饮", linked_entity_id: "stop-b" },
    ],
    deleted_ids: [],
  };
  const impMissFxRes = ledger.applyLedgerOp(
    impMissFxState,
    {
      type: "import",
      events: [
        { event_id: "exp-1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "EUR", fx_to_base: "", base_currency: "CNY", category: "餐饮", linked_entity_id: "stop-a" },
        { event_id: "ref-m", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 500, currency: "EUR", fx_to_base: "7.8", base_currency: "CNY", category: "餐饮", reverses_event_id: "exp-1" },
      ],
    },
    { baseCurrency: "CNY" }
  );
  assert.equal(impMissFxRes.ok, true);
  assert.equal(impMissFxRes.stats.added, 0);
  assert.equal(impMissFxRes.stats.invalid, 1);
  assert.equal(impMissFxRes.stats.conflicts, 1);

  // 8) Round-8 P1 #1: refreshRefundTargets keeps empty selection across repeated background refreshes (never auto-retargets)
  const ledgerUiSrcR8 = require("node:fs").readFileSync(path.join(JS_DIR, "ledger_ui.js"), "utf8");
  assert.match(ledgerUiSrcR8, /if\s*\(\s*preserveExisting\s*&&\s*\(\s*!prevId\s*\|\|\s*!opts\.some\(/);
});

test("v1.1.0 Stage 2: deferred P2s (flight snapshot bind, ledger legacyBlocked & excluded_events canon_parent_fp, FX _migrated_from) + Wave 1/2 (media, clock today, search 1-tap nav & pending & notes)", async () => {
  const searchMod = require(path.join(JS_DIR, "search.js"));
  const tripPackMod = require(path.join(JS_DIR, "trip_pack.js"));

  // 1) P2: trip_pack binds resolved.snapshot over existing unbound boolean true & rejects conflicting route object
  const memFlt = makeMemStorage({ "k-f": JSON.stringify({ "flt-01": true }) });
  const resBind = await tripPackMod.commitProgressRestoreLocked(
    memFlt,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    {
      dataRevision: 1,
      flownFlightIds: ["flt-01"],
    },
    {
      resolveFlightKey: (raw) =>
        raw === "flt-01"
          ? { ok: true, target: "flt-01", reason: "", snapshot: { flight_id: "flt-01", origin: "PVG", destination: "HND", dep_date: "2027-04-10", flight_no: "NH968" } }
          : { ok: false, target: "", reason: "missing_flight" },
    }
  );
  assert.equal(resBind.applied.flown, 1);
  const storedFlt = JSON.parse(memFlt.getItem("k-f"));
  assert.equal(typeof storedFlt["flt-01"], "object");
  assert.equal(storedFlt["flt-01"].origin, "PVG");

  const resConflict = await tripPackMod.commitProgressRestoreLocked(
    memFlt,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    {
      dataRevision: 1,
      flownFlightIds: ["flt-01"],
    },
    {
      resolveFlightKey: (raw) =>
        raw === "flt-01"
          ? { ok: true, target: "flt-01", reason: "", snapshot: { flight_id: "flt-01", origin: "LAX", destination: "JFK", dep_date: "2027-04-10", flight_no: "AA1" } }
          : { ok: false, target: "", reason: "missing_flight" },
    }
  );
  assert.equal(resConflict.applied.flown, 0);
  assert.equal(resConflict.unresolved.flown.length, 1);
  assert.equal(resConflict.unresolved.flown[0].reason, "flight_snapshot_mismatch");

  // 2) P2: commitLedgerMutation preserves non-enumerable _legacyBlocked diagnostics after healthy canonical commit
  const rawDiagId = "RAW-STAGE2-P2";
  const pubDiagId = ledger.safePublicTripToken(rawDiagId);
  const diagMem = makeMemStorage({
    [`travel:${pubDiagId}:solo-ledger:v1`]: JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: pubDiagId, base_currency: "CNY", events: [], deleted_ids: [],
    }),
    [`travel:${rawDiagId}:solo-ledger:v1`]: "{corrupt",
  });
  const mutRes = await ledger.commitLedgerMutation(
    diagMem,
    `travel:${pubDiagId}:solo-ledger:v1`,
    { tripId: pubDiagId, baseCurrency: "CNY", legacyTripIds: [] },
    { type: "add", event: { event_id: "ev-s2-1", ts: "2027-04-10T10:00:00Z", kind: "expense", amount_minor: 500, currency: "CNY", fx_to_base: "1", base_currency: "CNY", category: "餐饮" } }
  );
  assert.equal(mutRes.ok, true);
  assert.equal(mutRes.state._legacyBlocked, true);
  assert.equal(mutRes.state._legacyCorruptKey, `travel:${rawDiagId}:solo-ledger:v1`);

  // 3) P2: excluded_events retains canon_parent_fp so fixing canonical parent re-evaluates excluded alias refund
  const exMem = makeMemStorage({
    "travel:trp_ex_a:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_ex_a", base_currency: "CNY",
      events: [
        { event_id: "p1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮" },
        { event_id: "r1", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 500, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮", reverses_event_id: "p1" },
      ],
      deleted_ids: [],
    }),
    "travel:trp_ex_b:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_ex_b", base_currency: "CNY",
      events: [
        { event_id: "p1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 1000, currency: "USD", fx_to_base: "7.0", base_currency: "CNY", category: "餐饮" },
      ],
      deleted_ids: [],
    }),
  });
  ledger.migrateLedgerKeys(exMem, { tripId: "trp_ex_b", storageKey: "travel:trp_ex_b:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_ex_a"] });
  const storedB = JSON.parse(exMem.getItem("travel:trp_ex_b:solo-ledger:v1"));
  const exRec = storedB.migrated_sources && storedB.migrated_sources["travel:trp_ex_a:solo-ledger:v1"] && storedB.migrated_sources["travel:trp_ex_a:solo-ledger:v1"].excluded_events && storedB.migrated_sources["travel:trp_ex_a:solo-ledger:v1"].excluded_events.r1;
  assert.ok(exRec && exRec.canon_parent_fp);
  // Fixing canonical parent p1 to match JPY causes r1 to be re-evaluated and merged on next read!
  storedB.events[0].currency = "JPY";
  storedB.events[0].fx_to_base = "0.05";
  exMem.setItem("travel:trp_ex_b:solo-ledger:v1", JSON.stringify(storedB));
  const afterFixB = ledger.loadStateFromStorage(exMem, "travel:trp_ex_b:solo-ledger:v1", { tripId: "trp_ex_b", baseCurrency: "CNY", legacyTripIds: ["trp_ex_a"] });
  assert.equal(afterFixB.events.some((e) => e.event_id === "r1"), true);

  // 4) Wave 1: media.hydrateDownloads hydrates download links without hydrating img elements
  const dlA = { dataset: { mediaHref: "m1" }, href: "#", setAttribute(k, v) { this[k] = v; } };
  const imgEl = { dataset: { mediaId: "m1" }, src: "blank" };
  const fakeRoot = {
    querySelectorAll(sel) {
      if (sel.includes("a[data-media-href]")) return [dlA];
      if (sel.includes("img[data-media-id]")) return [imgEl];
      return [];
    },
  };
  media.hydrateDownloads(fakeRoot, { m1: "data:image/webp;base64,AAA" });
  assert.equal(dlA.href, "data:image/webp;base64,AAA");
  assert.equal(imgEl.src, "blank");

  // 5) Wave 2: clock.findTodayDayPage matches destination timezone date across UTC midnight
  // 2027-04-09T16:30:00Z is 2027-04-10 01:30 in Asia/Tokyo!
  const todayHit = clock.findTodayDayPage(
    [
      { id: "day-1", date: "2027-04-09", day: "1", zone: "Asia/Tokyo" },
      { id: "day-2", date: "2027-04-10", day: "2", zone: "Asia/Tokyo" },
    ],
    Date.parse("2027-04-09T16:30:00Z")
  );
  assert.ok(todayHit);
  assert.equal(todayHit.id, "day-2");

  // 6) Wave 2: search.filterSearchHits merges dynamic field notes & applies pendingOnly filter
  const baseIdx = [
    { kind: "stop", tag: "D1 #1", title: "Sensoji", sub: "", hay: "sensoji temple", page: "day-1", target: "stop-d1-1" },
    { kind: "stop", tag: "D1 #2", title: "Ueno", sub: "", hay: "ueno park", page: "day-1", target: "stop-d1-2" },
    { kind: "shop", tag: "Snacks", title: "Matcha", sub: "", hay: "matcha kitkat", page: "shopping", target: "shop-item-1" },
  ];
  const noteExtra = [
    { kind: "note", tag: "D1 Note", title: "Sensoji", sub: "Buy omamori at east gate", hay: "buy omamori at east gate sensoji", page: "day-1", target: "stop-d1-1", focusFieldNote: "d1:stop:d1-s01" },
  ];
  const noteHits = searchMod.filterSearchHits(baseIdx, "omamori", { extraItems: noteExtra });
  assert.equal(noteHits.length, 1);
  assert.equal(noteHits[0].kind, "note");
  const pendHits = searchMod.filterSearchHits(baseIdx, "", {
    extraItems: noteExtra,
    pendingOnly: true,
    isItemPending: (it) => it.target === "stop-d1-2" || it.target === "shop-item-1",
  });
  assert.deepEqual(pendHits.map((h) => h.target), ["stop-d1-2", "shop-item-1"]);
});

test("v1.1.0 Stage 2 Round 1 review regressions: viewPosKey isolation, legacy excluded_events upgrade, explicit flight conflict & idempotent true->true, Today/FieldNote/Shopping/Meal/export.cjs contracts", async () => {
  const fs = require("node:fs");
  const tripPackMod = require(path.join(JS_DIR, "trip_pack.js"));

  // 1) P0: viewPosKey uses dedicated travel-viewpos:v1: namespace (never collides with travel-chk-<id>-viewpos)
  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.match(appSrc, /const\s+viewPosKey\s*=\s*["']travel-viewpos:v1:["']/);
  assert.doesNotMatch(appSrc, /const\s+viewPosKey\s*=\s*storageKey\s*\+\s*["']-viewpos["']/);

  // 2) P1: Stage 1 legacy excluded_events (real fp/parent_fp schema, missing canon_parent_fp) re-evaluates once after canonical parent is fixed, while over_refund stays excluded even with ample budget
  const legUpMem = makeMemStorage({
    "travel:trp_up_a:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_up_a", base_currency: "CNY",
      events: [
        { event_id: "p1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 5000, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮" },
        { event_id: "p2", ts: "2027-05-01T01:30:00Z", kind: "expense", amount_minor: 1000, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮" },
        { event_id: "r1", ts: "2027-05-01T02:00:00Z", kind: "refund", amount_minor: 500, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮", reverses_event_id: "p1" },
        { event_id: "r_still", ts: "2027-05-01T02:30:00Z", kind: "refund", amount_minor: 300, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮", reverses_event_id: "p2" },
        { event_id: "r_over", ts: "2027-05-01T03:00:00Z", kind: "refund", amount_minor: 1200, currency: "JPY", fx_to_base: "0.05", base_currency: "CNY", category: "餐饮", reverses_event_id: "p1" },
      ],
      deleted_ids: [],
    }),
    "travel:trp_up_b:solo-ledger:v1": JSON.stringify({
      schema: "solo-ledger-draft/v1", trip_id: "trp_up_b", base_currency: "CNY",
      events: [
        { event_id: "p1", ts: "2027-05-01T01:00:00Z", kind: "expense", amount_minor: 5000, currency: "USD", fx_to_base: "7.0", base_currency: "CNY", category: "餐饮" },
        { event_id: "p2", ts: "2027-05-01T01:30:00Z", kind: "expense", amount_minor: 1000, currency: "USD", fx_to_base: "7.0", base_currency: "CNY", category: "餐饮" },
      ],
      deleted_ids: [],
    }),
  });
  // First produce genuine excluded_events with real fp & parent_fp
  ledger.migrateLedgerKeys(legUpMem, { tripId: "trp_up_b", storageKey: "travel:trp_up_b:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_up_a"] });
  const persistedUp = JSON.parse(legUpMem.getItem("travel:trp_up_b:solo-ledger:v1"));
  const exMap = persistedUp.migrated_sources["travel:trp_up_a:solo-ledger:v1"].excluded_events;
  assert.ok(exMap && exMap.r1 && exMap.r1.fp && exMap.r1.parent_fp);
  assert.ok(exMap.r_still && exMap.r_still.fp && exMap.r_still.parent_fp);
  // Strip canon_parent_fp to construct exact Stage 1 persisted format & simulate over_refund with real fp
  delete exMap.r1.canon_parent_fp;
  delete exMap.r_still.canon_parent_fp;
  exMap.r_over = { fp: exMap.r_over.fp, parent_fp: exMap.r_over.parent_fp, reason: "over_refund" };
  // Fix canonical p1 to JPY 5000 (matches source p1 with ample budget 5000 >= 500 + 1200); keep p2 conflicting in USD!
  persistedUp.events[0].currency = "JPY";
  persistedUp.events[0].fx_to_base = "0.05";
  legUpMem.setItem("travel:trp_up_b:solo-ledger:v1", JSON.stringify(persistedUp));
  const upgradedSt = ledger.loadStateFromStorage(legUpMem, "travel:trp_up_b:solo-ledger:v1", {
    tripId: "trp_up_b", baseCurrency: "CNY", legacyTripIds: ["trp_up_a"],
  });
  assert.equal(upgradedSt.events.some((e) => e.event_id === "r1"), true);
  assert.equal(upgradedSt.events.some((e) => e.event_id === "r_over"), false);
  assert.equal(upgradedSt.events.some((e) => e.event_id === "r_still"), false);
  // Persisted migration backfills canon_parent_fp on still-conflicting r_still!
  ledger.migrateLedgerKeys(legUpMem, { tripId: "trp_up_b", storageKey: "travel:trp_up_b:solo-ledger:v1", baseCurrency: "CNY", legacyTripIds: ["trp_up_a"] });
  const afterBackfill = JSON.parse(legUpMem.getItem("travel:trp_up_b:solo-ledger:v1"));
  assert.ok(afterBackfill.migrated_sources["travel:trp_up_a:solo-ledger:v1"].excluded_events.r_still.canon_parent_fp);

  // 3) P1: explicit flownFlights + flownFlightIds preserves local bound route snapshot on conflict
  const boundLocal = { "flt-01": { flight_id: "flt-01", origin: "HND", destination: "PVG", dep_date: "2027-04-10", flight_no: "NH967" } };
  const conflictMem = makeMemStorage({ "k-f": JSON.stringify(boundLocal) });
  const expConf = await tripPackMod.commitProgressRestoreLocked(
    conflictMem,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    {
      dataRevision: 1,
      flownFlights: [{ flight_id: "flt-01", origin: "LAX", destination: "JFK", dep_date: "2027-04-10", flight_no: "AA1" }],
      flownFlightIds: ["flt-01"],
    },
    {
      resolveFlightKey: (raw) =>
        raw === "flt-01"
          ? { ok: true, target: "flt-01", reason: "", snapshot: { flight_id: "flt-01", origin: "LAX", destination: "JFK", dep_date: "2027-04-10", flight_no: "AA1" } }
          : { ok: false, target: "", reason: "missing_flight" },
    }
  );
  assert.equal(expConf.applied.flown, 0);
  assert.equal(expConf.unresolved.flown.length, 1);
  assert.equal(expConf.unresolved.flown[0].reason, "flight_snapshot_mismatch");
  assert.deepEqual(JSON.parse(conflictMem.getItem("k-f")), boundLocal);

  // 4) P1: legacy string/no resolver repeating bare flownFlightIds over existing `true` performs ZERO writes even under quota failure
  const roMap = new Map([["k-f", JSON.stringify({ "flt-01": true, "flt-02": true })]]);
  let roWrites = 0;
  const roQuotaStore = {
    getItem: (k) => (roMap.has(k) ? roMap.get(k) : null),
    setItem: () => {
      roWrites++;
      const err = new Error("QuotaExceededError");
      err.name = "QuotaExceededError";
      throw err;
    },
    removeItem: () => {},
  };
  const idemNoRes = await tripPackMod.commitProgressRestoreLocked(
    roQuotaStore,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    { dataRevision: 1, flownFlightIds: ["flt-01", "flt-02"] },
    {}
  );
  assert.equal(idemNoRes.ok, true);
  assert.equal(idemNoRes.applied.flown, 0);
  assert.equal(roWrites, 0);

  const idemStrRes = await tripPackMod.commitProgressRestoreLocked(
    roQuotaStore,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    { dataRevision: 1, flownFlightIds: ["flt-01", "flt-02"] },
    { resolveFlightKey: (raw) => raw }
  );
  assert.equal(idemStrRes.ok, true);
  assert.equal(idemStrRes.applied.flown, 0);
  assert.equal(roWrites, 0);

  // 5) P1/P2 contracts in app.js, shopping.js, poster.js & export.cjs
  // Today jump stays on todayPage & refreshes across visibility/pageshow/focus
  assert.match(appSrc, /datedPages:\s*\[\s*todayPage\s*\]/);
  assert.match(appSrc, /visibilitychange/);
  assert.match(appSrc, /pageshow/);
  // Field-note jump opens peek-open + outer .stop-more + inner .field-note-fold, and reveals filtered shopping cards
  assert.match(appSrc, /el\.classList\.add\(["']peek-open["']\)/);
  assert.match(appSrc, /el\.querySelector\(["']\.stop-more["']\)/);
  assert.match(appSrc, /shoppingCtrl\.revealProductCard\(el\)/);
  // Single-pick meal pending check does not require altCount > 0
  assert.doesNotMatch(appSrc, /altCount\s*>\s*0/);
  const shopSrc = fs.readFileSync(path.join(JS_DIR, "shopping.js"), "utf8");
  assert.match(shopSrc, /function\s+revealProductCard\(/);
  const posterSrc = fs.readFileSync(path.join(JS_DIR, "poster.js"), "utf8");
  assert.match(posterSrc, /hydratePagePosters/);
  assert.match(posterSrc, /hydrateAllPosters/);
  // export.cjs tracks tmpCreated and uses randomBytes before unlinkSync
  const exportSrc = fs.readFileSync(path.resolve(__dirname, "..", "scripts", "export.cjs"), "utf8");
  assert.match(exportSrc, /let\s+tmpCreated\s*=\s*false/);
  assert.match(exportSrc, /crypto\.randomBytes\(6\)/);
  assert.match(exportSrc, /if\s*\(\s*tmpCreated\s*\)\s*\{/);

  // 6) Round 2 P1 #1: route-less legacy flight object {"flt-01":{"flight_id":"flt-01"}} upgrades via explicit snapshot AND bare ID
  const legacyObjMem1 = makeMemStorage({ "k-f": JSON.stringify({ "flt-01": { flight_id: "flt-01" } }) });
  const r2Exp = await tripPackMod.commitProgressRestoreLocked(
    legacyObjMem1,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    {
      dataRevision: 2,
      flownFlights: [{ flight_id: "flt-01", origin: "PVG", destination: "HND", dep_date: "2027-04-10", flight_no: "NH968" }],
      flownFlightIds: ["flt-01"],
    },
    {
      resolveFlightKey: (raw) =>
        raw === "flt-01"
          ? { ok: true, target: "flt-01", reason: "", snapshot: { flight_id: "flt-01", origin: "PVG", destination: "HND", dep_date: "2027-04-10", flight_no: "NH968" } }
          : { ok: false, target: "", reason: "missing_flight" },
    }
  );
  assert.equal(r2Exp.ok, true);
  assert.equal(r2Exp.applied.flown, 1);
  assert.equal(r2Exp.unresolved.flown.length, 0);
  assert.equal(JSON.parse(legacyObjMem1.getItem("k-f"))["flt-01"].origin, "PVG");

  const legacyObjMem2 = makeMemStorage({ "k-f": JSON.stringify({ "flt-01": { flight_id: "flt-01" } }) });
  const r2Bare = await tripPackMod.commitProgressRestoreLocked(
    legacyObjMem2,
    { doneKey: "k-d", mealChoiceKey: "k-m", shopKey: "k-s", flownKey: "k-f", fieldNotesKey: "k-n" },
    { dataRevision: 2, flownFlightIds: ["flt-01"] },
    {
      resolveFlightKey: (raw) =>
        raw === "flt-01"
          ? { ok: true, target: "flt-01", reason: "", snapshot: { flight_id: "flt-01", origin: "PVG", destination: "HND", dep_date: "2027-04-10", flight_no: "NH968" } }
          : { ok: false, target: "", reason: "missing_flight" },
    }
  );
  assert.equal(r2Bare.applied.flown, 1);
  assert.equal(JSON.parse(legacyObjMem2.getItem("k-f"))["flt-01"].destination, "HND");

  // 7) Round 2 P2 #3: pendingOnly empty query returns ALL >30 items across stops, meals & shopping (zero silent truncation)
  const bigIdx = [
    ...Array.from({ length: 25 }, (_, i) => ({ kind: "stop", tag: `D1 #${i + 1}`, title: `Stop ${i + 1}`, sub: "", hay: `stop ${i + 1}`, page: "day-1", target: `stop-${i + 1}` })),
    ...Array.from({ length: 18 }, (_, i) => ({ kind: "meal", tag: `D1 Meal`, title: `Meal ${i + 1}`, sub: "", hay: `meal ${i + 1}`, page: "day-1", target: `meal-${i + 1}` })),
    ...Array.from({ length: 4 }, (_, i) => ({ kind: "shop", tag: "Shop", title: `Item ${i + 1}`, sub: "", hay: `item ${i + 1}`, page: "shopping", target: `shop-${i + 1}` })),
  ];
  const allPending = search.filterSearchHits(bigIdx, "", { pendingOnly: true, isItemPending: () => true });
  assert.equal(allPending.length, 47);
  assert.equal(allPending.filter((x) => x.kind === "shop").length, 4);
  const kwLimited = search.filterSearchHits(bigIdx, "stop", {});
  assert.equal(kwLimited.length, 24);

  // 8) Round 2 P2 #4 & #5: syncFromHash shares revealTargetElement & poster.js clears stale thumb on missing sheet thumb
  assert.match(appSrc, /function\s+revealTargetElement\(/);
  assert.match(appSrc, /syncFromHash[\s\S]*revealTargetElement\(targetEl\)/);
  assert.match(posterSrc, /delete\s+thumb\.dataset\.lazyPosterSrc;\s*delete\s+thumb\.dataset\.mediaId;\s*delete\s+thumb\.dataset\.mediaHydrated;/);
});

test("v1.2.0 Phase A: softer flight merge, unusable legacy overwrite, quota fallbacks, and search whitespace", async () => {
  const tripPack = require(path.join(JS_DIR, "trip_pack.js"));
  const search = require(path.join(JS_DIR, "search.js"));
  const ledger = require(path.join(JS_DIR, "ledger.js"));

  // 1) T1: compatible partial local flight record merges cleanly; genuine contradiction still vetoes
  const _m1 = new Map();
  const store1 = {
    getItem: (k) => (_m1.has(k) ? _m1.get(k) : null),
    setItem: (k, v) => { _m1.set(k, String(v)); },
    removeItem: (k) => _m1.delete(k),
  };
  const keys1 = { doneKey: "d", mealChoiceKey: "m", shopKey: "s", flownKey: "fl" };
  store1.setItem("fl", JSON.stringify({
    f1: { flight_id: "f1", origin: "PVG" },
    f2: { flight_id: "f2", origin: "PVG", destination: "HND" },
    f3: "1",
  }));
  const pack1 = {
    schema: "trip-pack/v1",
    tripId: "trp_a",
    flownFlights: [
      { flight_id: "f1", origin: "PVG", destination: "HND", dep_date: "2027-05-01", flight_no: "NH968" },
      { flight_id: "f2", origin: "PVG", destination: "KIX", dep_date: "2027-05-01", flight_no: "NH970" },
      { flight_id: "f3", origin: "HND", destination: "PVG", dep_date: "2027-05-05", flight_no: "NH967" },
    ],
  };
  const r1 = await tripPack.commitProgressRestoreLocked(store1, keys1, pack1, {
    expectedTripId: "trp_a",
    locks: null,
  });
  assert.equal(r1.ok, true);
  const savedFl = JSON.parse(store1.getItem("fl"));
  assert.equal(savedFl.f1.destination, "HND");
  assert.equal(savedFl.f1.flight_no, "NH968");
  assert.equal(savedFl.f2.destination, "HND"); // contradictory import kept local
  assert.equal(r1.unresolved.flown.length, 1);
  assert.equal(r1.unresolved.flown[0].flight_id, "f2");
  assert.equal(r1.unresolved.flown[0].reason, "flight_snapshot_mismatch");
  assert.equal(savedFl.f3.destination, "PVG"); // B3: unusable legacy "1" overwritten

  // 2) B11: repeat bare-ID enrichment over existing `true` is best-effort under full storage
  const rawMap = new Map([["fl", JSON.stringify({ f1: true })]]);
  const fullStorage = {
    getItem: (k) => (rawMap.has(k) ? rawMap.get(k) : null),
    setItem: () => { throw new Error("QuotaExceededError"); },
    removeItem: (k) => rawMap.delete(k),
  };
  const r2 = await tripPack.commitProgressRestoreLocked(fullStorage, keys1, {
    schema: "trip-pack/v1",
    tripId: "trp_a",
    flownFlightIds: ["f1"],
  }, {
    expectedTripId: "trp_a",
    locks: null,
    resolveFlightKey: () => ({ ok: true, target: "f1", snapshot: { origin: "PVG", destination: "HND" } }),
  });
  assert.equal(r2.ok, true);
  assert.equal(r2.persistErrors.length, 0);

  // 3) B11 FX quota fallback: when _migrated_from exceeds limit, compact rate still migrates
  const fxMap = new Map([["travel:trp_old:solo-ledger:v1:fx", JSON.stringify({ rate: "0.05" })]]);
  const tightFxStorage = {
    getItem: (k) => (fxMap.has(k) ? fxMap.get(k) : null),
    setItem: (k, v) => {
      if (String(v).length > 25) throw new Error("QuotaExceededError");
      fxMap.set(k, String(v));
    },
    removeItem: (k) => fxMap.delete(k),
  };
  const fxRes = ledger.migrateLedgerKeys(tightFxStorage, {
    storageKey: "travel:trp_new:solo-ledger:v1",
    legacyTripIds: ["trp_old"],
    tripId: "trp_new",
    baseCurrency: "CNY",
  });
  assert.equal(fxRes.fxMigrated, true);
  assert.equal(JSON.parse(fxMap.get("travel:trp_new:solo-ledger:v1:fx")).rate, "0.05");

  // 4) R1: whitespace-collapsed query matches collapsed index
  const hits = search.filterSearchHits([{ title: "Gate B", hay: "gate b" }], "Gate   B", {});
  assert.equal(hits.length, 1);
});
