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
  assert.equal(parsedBad.ok, false);
  assert.equal(parsedBad.code, "malformed_progress_section");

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
  const appSrc = fs.readFileSync(path.join(JS_DIR, "app.js"), "utf8");
  assert.equal(/\bsafeStorage\b/.test(appSrc), false, "app.js must never reference undeclared safeStorage");
  assert.match(appSrc, /lbVerBtn\.hidden\s*=\s*!asset\.hasFull/, "syncPosterLightbox must hide #lb-ver-toggle in map-only mode");
  assert.equal(/liveNotes\[k\]\s*\|\|\s*inp\.value/.test(appSrc), false, "collectCurrentTripPack must not fall back to stale inp.value");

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
