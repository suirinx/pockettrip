/* Trip-Pack/v1 & Solo Ledger Draft Export / Backup / Import-Restore UI controller. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.packUi = factory();
})(function () {
  function createPackUiController(ctx) {
    const {
      localStorage,
      ledgerStorage,
      appData,
      appLang,
      BASE,
      KEY,
      DRAFT_SCHEMA,
      ledgerCfg,
      curDataRev,
      legacyTripIds,
      legacyFlightIdMap,
      fieldNotesKey,
      flownKey,
      t,
      ledgerMod,
      tripPackMod,
      checkinMod,
      mealMod,
      luggageMod,
      progressCtrl,
      timelineCtrl,
      shoppingCtrl,
      fieldNotesCtrl,
      getState,
      setState,
      setDegradedWarnText,
      isStorageUnreadableState,
      syncCorruptBanner,
      showStorageWarn,
      setErr,
      renderLedger,
      refreshRefundTargetsIfNeeded,
      renderStorageBanner,
      showToast,
    } = ctx;

    const { isStopRecordValidForCard, readEffectiveMap, runInProgressChain, pendingProgressDeltas, progressLockName } = progressCtrl;
    const { doneKey, mealChoiceKey } = timelineCtrl;
    const { shopKey, shopBoxes, flightSnapshotFromEl } = shoppingCtrl;

    function triggerDownloadJson(obj, filename) {
      const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
    }

    function exportDraft() {
      const st = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      setState(st);
      syncCorruptBanner();
      if (ledgerMod.isStateBlocked(st)) {
        const msg = st._corruptError || t("storage_corrupt");
        setErr(msg);
        showToast(t("ledger_corrupt_export_toast"));
        return;
      }
      const payload = ledgerMod.exportLedgerDraft(st, ledgerCfg);
      triggerDownloadJson(payload, "solo-ledger-draft.json");
      const missingFx = typeof ledgerMod.findMissingFxEvents === "function" ? ledgerMod.findMissingFxEvents({ events: payload.events, base_currency: BASE }, BASE) : [];
      if (missingFx.length > 0) {
        const warnMsg = t("ledger_missing_fx_export_warn", { n: missingFx.length });
        setErr(warnMsg);
        showToast(warnMsg);
      } else {
        showToast(t("ledger_export_ok", { n: st.events.length }));
      }
    }

    function exportRawBackup() {
      const st = getState();
      let raw = "";
      const srcKey =
        (st && st._corrupt && st._corruptSourceKey) ||
        (st && st._legacyBlocked && st._legacyCorruptKey) ||
        KEY;
      const fallbackRaw =
        (st && st._corrupt && st._corruptRaw != null ? st._corruptRaw : null) ??
        (st && st._legacyBlocked && st._legacyRaw != null ? st._legacyRaw : "");
      try { raw = ledgerStorage.getItem(srcKey) || fallbackRaw || ""; } catch (_) { raw = fallbackRaw || ""; }
      const blob = new Blob([String(raw)], { type: "text/plain;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "solo-ledger-raw-backup.txt";
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
      showToast(t("ledger_raw_backup_ok"));
    }

    function collectCurrentTripPack() {
      const st = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      setState(st);
      const latestDone = readEffectiveMap(doneKey, timelineCtrl.getDoneStops());
      const latestMeals = readEffectiveMap(mealChoiceKey, timelineCtrl.getMealChoices());
      const latestShop = readEffectiveMap(shopKey, shoppingCtrl.getShopSaved());
      const latestFlown = readEffectiveMap(flownKey, shoppingCtrl.getFlownSaved());

      const checkins = [];
      document.querySelectorAll('.tl-item[data-item-kind="stop"]').forEach((card) => {
        const sk = card.dataset.stopKey;
        const norm = checkinMod.normalizeCheckinEntry(latestDone[sk]);
        if (!norm) return;
        const rec = {
          day_id: card.dataset.dayId || "",
          stop_id: card.dataset.stopId || "",
          state: norm.state,
        };
        if (norm.visited_at) rec.visited_at = norm.visited_at;
        const isForeignRev = Number.isInteger(norm.data_revision) && norm.data_revision !== curDataRev;
        const preservedStopName = norm.stop_name || (isForeignRev ? "" : (card.dataset.stopName || ""));
        const preservedLocal = norm.local || (isForeignRev ? "" : (card.dataset.stopLocal || ""));
        const preservedAltName = norm.name && norm.name !== preservedStopName && norm.name !== preservedLocal ? norm.name : "";
        if (preservedStopName) rec.stop_name = preservedStopName;
        if (preservedAltName) rec.name = preservedAltName;
        if (preservedLocal && preservedLocal !== preservedStopName) rec.local = preservedLocal;
        if (Number.isInteger(norm.data_revision)) rec.data_revision = norm.data_revision;
        checkins.push(rec);
      });

      const mealOut = [];
      document.querySelectorAll(".meal-card[data-meal-key]").forEach((card) => {
        const mk = card.dataset.mealKey;
        const raw = latestMeals[mk];
        if (raw === undefined || raw === null || raw === "") return;
        const rows = [...card.querySelectorAll(".meal-pick-row")].map((r) => ({
          candId: r.dataset.candId || "",
          pickIdx: r.dataset.pickIdx || "",
        }));
        const chosenIdx = mealMod.resolveMealSelection(rows, raw);
        if (chosenIdx < 0) return;
        const candId = rows[chosenIdx].candId || String(chosenIdx);
        mealOut.push({
          day_id: card.dataset.dayId || "",
          meal_id: card.dataset.mealId || "",
          cand_id: candId,
        });
      });

      const purchases = [];
      for (const [pid, rawQty] of Object.entries(latestShop || {})) {
        const q = luggageMod.normalizeQty(rawQty);
        if (q > 0) purchases.push({ item_id: pid, qty: q });
      }

      const flownIds = [];
      const flownFlights = [];
      for (const [k, v] of Object.entries(latestFlown || {})) {
        if (!v) continue;
        if (v && typeof v === "object" && (v.origin || v.destination || v.dep_date || v.flight_no || v.dep_iata || v.arr_iata || v.dep_local)) {
          const depRaw = String(v.dep_date || v.dep_local || "").trim();
          const depDate = depRaw.length >= 10 ? depRaw.slice(0, 10) : depRaw;
          flownIds.push(k);
          flownFlights.push({
            flight_id: String(v.flight_id || k).trim(),
            origin: String(v.origin || v.dep_iata || "").trim().toUpperCase(),
            destination: String(v.destination || v.arr_iata || "").trim().toUpperCase(),
            dep_date: depDate,
            flight_no: String(v.flight_no || "").trim().toUpperCase(),
          });
        } else if (v === true && curDataRev <= 1) {
          flownIds.push(k);
        }
      }

      const fieldNotesOut = fieldNotesCtrl.collectFieldNotesOut();

      return ledgerMod.buildTripPack({
        tripId: ledgerCfg.tripId,
        dataRevision: Number.isInteger(appData.data_revision) ? appData.data_revision : 1,
        baseCurrency: BASE,
        draftSchema: DRAFT_SCHEMA,
        lang: appLang,
        ledgerState: st,
        allowOmittedLedger: isStorageUnreadableState(st),
        checkins,
        mealChoices: mealOut,
        purchases,
        flownFlightIds: flownIds,
        flownFlights,
        fieldNotes: fieldNotesOut,
      });
    }

    function exportTripPack() {
      const st = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      setState(st);
      syncCorruptBanner();
      const storageUnreadable = isStorageUnreadableState(st);
      if (ledgerMod.isStateBlocked(st) && !storageUnreadable) {
        const msg = st._corruptError || t("export_pack_blocked");
        setErr(msg);
        showToast(t("export_pack_blocked"));
        return;
      }
      const pack = collectCurrentTripPack();
      triggerDownloadJson(pack, pack.ledger === null ? "trip-pack-progress.json" : "trip-pack.json");
      const missingFxPack =
        pack.ledger && Array.isArray(pack.ledger.events) && typeof ledgerMod.findMissingFxEvents === "function"
          ? ledgerMod.findMissingFxEvents({ events: pack.ledger.events, base_currency: BASE }, BASE)
          : [];
      if (missingFxPack.length > 0) {
        const warnMsg = t("ledger_missing_fx_export_warn", { n: missingFxPack.length });
        setErr(warnMsg);
        showToast(warnMsg);
      } else if (pack.ledger === null) {
        showToast(
          t("export_pack_progress_only_ok", {
            checkins: pack.checkins.length,
            meals: pack.meal_choices.length,
            purchases: pack.purchases.length,
          })
        );
      } else {
        showToast(
          t("export_pack_ok", {
            events: pack.ledger.events.length,
            checkins: pack.checkins.length,
            meals: pack.meal_choices.length,
            purchases: pack.purchases.length,
          })
        );
      }
    }

    async function importDraft(text) {
      const parsed = tripPackMod
        ? tripPackMod.parseImportPayload(text, {
            tripId: ledgerCfg.tripId,
            legacyTripIds,
            baseCurrency: BASE,
            isAllowedTripId: ledgerMod.isAllowedTripId,
          })
        : null;
      if (!parsed || !parsed.ok) {
        const code = parsed ? parsed.code : "bad_json";
        let msg = t("import_bad_json");
        if (code === "missing_data") msg = t("import_missing_data");
        else if (code === "malformed_progress_section") msg = t("import_malformed_progress", { section: parsed.section || "" });
        else if (code === "trip_id_mismatch") msg = t("import_tid_mismatch", { got: parsed.got, expected: parsed.expected });
        else if (code === "currency_mismatch") msg = t("import_cur_mismatch", { got: parsed.got, expected: parsed.expected });
        setErr(msg);
        showToast(msg);
        return { ok: false, error: msg, code };
      }
      const skipLedgerCommit = parsed.kind === "trip-pack" && Boolean(parsed.ledgerOmitted);
      let st = { added: 0, skipped: 0, conflicts: 0, invalid: 0 };
      if (!skipLedgerCommit) {
        const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, {
          type: "import",
          events: parsed.ledgerEvents,
          allowRestoreDeleted: true,
        });
        setState(res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg));
        if (res.degraded && res.degradedReason) setDegradedWarnText(res.degradedReason);
        syncCorruptBanner();
        if (res.blocked || res.storageError) {
          showStorageWarn(res.error);
          setErr(res.error || t("import_blocked"));
          renderLedger();
          return { ok: false, error: res.error || t("import_blocked") };
        }
        showStorageWarn("");
        setErr("");
        renderLedger();
        refreshRefundTargetsIfNeeded();
        st = res.stats || st;
      } else {
        setErr("");
      }

      if (parsed.kind === "trip-pack") {
        const knownStopCards = new Map();
        const stopTypoCounts = Object.create(null);
        const stopTypoCard = Object.create(null);
        const stopBareCounts = Object.create(null);
        const stopBareCard = Object.create(null);
        document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
          const sk = c.dataset.stopKey;
          const sid = c.dataset.stopId;
          const tk = c.dataset.typoLegacyKey;
          if (sk) knownStopCards.set(sk, c);
          if (tk) {
            stopTypoCounts[tk] = (stopTypoCounts[tk] || 0) + 1;
            stopTypoCard[tk] = c;
          }
          if (sid) {
            stopBareCounts[sid] = (stopBareCounts[sid] || 0) + 1;
            stopBareCard[sid] = c;
          }
        });
        const resolveStopKey = (k, rctx) => {
          let card = null;
          if (knownStopCards.has(k)) {
            card = knownStopCards.get(k);
          } else if (stopTypoCounts[k] === 1) {
            card = stopTypoCard[k];
          } else if ((!rctx || !rctx.rec || !String(rctx.rec.day_id || "").trim()) && stopBareCounts[k] === 1) {
            card = stopBareCard[k];
          }
          if (!card) return null;
          const recRev = rctx && Number.isInteger(rctx.dataRevision) ? rctx.dataRevision : null;
          const probe = Object.assign({}, (rctx && rctx.rec) || {}, recRev !== null ? { data_revision: recRev } : {});
          if (!isStopRecordValidForCard(probe, card)) return null;
          return card.dataset.stopKey || null;
        };

        const knownMealCards = new Map();
        const mealTypoCounts = Object.create(null);
        const mealTypoCard = Object.create(null);
        const mealBareCounts = Object.create(null);
        const mealBareCard = Object.create(null);
        document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => {
          const mk = c.dataset.mealKey;
          const mid = c.dataset.mealId;
          const tk = c.dataset.typoLegacyKey;
          if (mk) knownMealCards.set(mk, c);
          if (tk) {
            mealTypoCounts[tk] = (mealTypoCounts[tk] || 0) + 1;
            mealTypoCard[tk] = c;
          }
          if (mid) {
            mealBareCounts[mid] = (mealBareCounts[mid] || 0) + 1;
            mealBareCard[mid] = c;
          }
        });
        const resolveMealKey = (k, rctx) => {
          if (knownMealCards.has(k)) return k;
          if (mealTypoCounts[k] === 1) return mealTypoCard[k].dataset.mealKey || null;
          if ((!rctx || !rctx.rec || !String(rctx.rec.day_id || "").trim()) && mealBareCounts[k] === 1) {
            return mealBareCard[k].dataset.mealKey || null;
          }
          return null;
        };
        const resolveMealCand = (mealKey, cid) => {
          const card = knownMealCards.get(mealKey);
          if (!card) return cid;
          const rows = [...card.querySelectorAll(".meal-pick-row")];
          const curCands = new Set(rows.map((r) => r.dataset.candId).filter(Boolean));
          if (curCands.has(cid)) return cid;
          const typoCandCounts = Object.create(null);
          const typoCandTarget = Object.create(null);
          rows.forEach((r) => {
            const tc = r.dataset.typoCandId;
            const cc = r.dataset.candId;
            if (tc && cc && !curCands.has(tc)) {
              typoCandCounts[tc] = (typoCandCounts[tc] || 0) + 1;
              typoCandTarget[tc] = cc;
            }
          });
          if (typoCandCounts[cid] === 1) return typoCandTarget[cid];
          if (typoCandCounts[cid] > 1) return null;
          return cid;
        };

        const knownItems = new Set(shopBoxes.map((cb) => cb.dataset.shopChk).filter(Boolean));
        const resolveItemKey = knownItems.size ? (id) => (knownItems.has(id) ? id : null) : null;
        const knownFlightEls = new Map();
        document.querySelectorAll('input[data-flown-flight]').forEach((cb) => {
          if (cb.dataset.flownFlight) knownFlightEls.set(cb.dataset.flownFlight, cb);
        });
        const resolveFlightKey = (id, rctx) => {
          if (!knownFlightEls.size) return { ok: false, target: "", reason: "missing_flight" };
          let target = "";
          if (knownFlightEls.has(id)) {
            target = id;
          } else {
            const mapped = Object.prototype.hasOwnProperty.call(legacyFlightIdMap, id) ? legacyFlightIdMap[id] : "";
            if (mapped && knownFlightEls.has(mapped)) target = mapped;
          }
          if (!target) return { ok: false, target: "", reason: "missing_flight" };
          const cb = knownFlightEls.get(target);
          if (rctx && rctx.hasSnapshot && rctx.snapshot) {
            const s = rctx.snapshot;
            const depRaw = String(s.dep_date || "").trim();
            const depDate = depRaw.length >= 10 ? depRaw.slice(0, 10) : depRaw;
            const matchesRoute =
              String(s.origin || "").trim().toUpperCase() === String(cb.dataset.flightOrigin || "").trim().toUpperCase() &&
              String(s.destination || "").trim().toUpperCase() === String(cb.dataset.flightDest || "").trim().toUpperCase() &&
              depDate === String(cb.dataset.flightDepDate || "").trim() &&
              String(s.flight_no || "").trim().toUpperCase() === String(cb.dataset.flightNo || "").trim().toUpperCase();
            if (!matchesRoute) {
              return { ok: false, target, reason: "flight_snapshot_mismatch" };
            }
            return { ok: true, target, reason: "" };
          }
          const packRev = rctx && Number.isInteger(rctx.packRevision) ? rctx.packRevision : null;
          const revMismatch = packRev !== null ? packRev !== curDataRev : curDataRev > 1;
          if (revMismatch) {
            return { ok: false, target, reason: "flight_revision_mismatch" };
          }
          return { ok: true, target, reason: "", snapshot: flightSnapshotFromEl(cb) };
        };

        const progRes = await runInProgressChain(() =>
          tripPackMod.commitProgressRestoreLocked(
            localStorage,
            {
              doneKey,
              mealChoiceKey,
              shopKey,
              flownKey,
              fieldNotesKey,
              lockName: progressLockName,
            },
            parsed,
            {
              resolveStopKey,
              resolveMealKey,
              resolveMealCand,
              resolveItemKey,
              resolveFlightKey,
              pendingDeltas: pendingProgressDeltas,
              currentMaps: {
                doneStops: timelineCtrl.getDoneStops(),
                mealChoices: timelineCtrl.getMealChoices(),
                shopSaved: shoppingCtrl.getShopSaved(),
                flownSaved: shoppingCtrl.getFlownSaved(),
                fieldNotesSaved: fieldNotesCtrl.getFieldNotesSaved(),
              },
            }
          )
        );

        timelineCtrl.setDoneStops(progRes.doneMap);
        document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
          timelineCtrl.syncStopCardVisual(c, timelineCtrl.getEffectiveStopState(c));
        });

        timelineCtrl.setMealChoices(progRes.mealChoices);
        document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => timelineCtrl.applyMealState(c.dataset.mealKey));

        shoppingCtrl.setShopSaved(progRes.shopBought);
        shoppingCtrl.syncShopUI();

        shoppingCtrl.setFlownSaved(progRes.flownSaved);
        shoppingCtrl.syncFlownCheckboxesUI();

        if (progRes.fieldNotesSaved) {
          fieldNotesCtrl.setFieldNotesSaved(progRes.fieldNotesSaved);
          fieldNotesCtrl.syncFieldNotesUI();
        }

        timelineCtrl.updateDayProgress();
        renderStorageBanner();

        const progInvTotal = (progRes.invalid && progRes.invalid.total) || 0;
        const progUnresTotal = (progRes.unresolved && progRes.unresolved.total) || 0;
        const totalInvalid = (st.invalid || 0) + progInvTotal;
        const totalConflicts = st.conflicts || 0;
        const totalDuplicates = st.skipped || 0;
        const partial = Boolean(totalConflicts > 0 || totalInvalid > 0 || progUnresTotal > 0);
        const summaryStats = {
          added: st.added || 0,
          duplicates: totalDuplicates,
          skipped: totalDuplicates,
          conflicts: totalConflicts,
          invalid: totalInvalid,
          ledgerInvalid: st.invalid || 0,
          progressInvalid: progInvTotal,
          unresolved: progUnresTotal,
          unresolvedDetails: progRes.unresolved || { checkins: [], meals: [], purchases: [], flown: [], fieldNotes: [], total: 0 },
          checkins: progRes.applied.checkins,
          meals: progRes.applied.meals,
          purchases: progRes.applied.purchases,
          flown: progRes.applied.flown,
          fieldNotes: progRes.applied.fieldNotes || 0,
        };

        if (!progRes.persisted) {
          const warnMsg = t("import_persist_warn");
          showStorageWarn(warnMsg);
          setErr(warnMsg);
          showToast(warnMsg);
          return {
            ok: false,
            storageError: true,
            partial: true,
            kind: "trip-pack",
            ledgerOmitted: skipLedgerCommit,
            error: warnMsg,
            persistErrors: progRes.persistErrors,
            added: summaryStats.added,
            duplicates: summaryStats.duplicates,
            conflicts: summaryStats.conflicts,
            invalid: summaryStats.invalid,
            unresolved: summaryStats.unresolved,
            checkins: summaryStats.checkins,
            meals: summaryStats.meals,
            purchases: summaryStats.purchases,
            flown: summaryStats.flown,
            stats: summaryStats,
          };
        }

        let toastMsg;
        if (skipLedgerCommit) {
          toastMsg = partial
            ? t("import_partial_pack_progress_only", summaryStats)
            : t("import_done_pack_progress_only", summaryStats);
        } else if (partial) {
          toastMsg = t("import_partial_pack", summaryStats);
        } else {
          toastMsg = t("import_done_pack", summaryStats);
        }
        if (partial) setErr(toastMsg);
        else setErr("");
        showToast(toastMsg);
        return {
          ok: true,
          partial,
          kind: "trip-pack",
          ledgerOmitted: skipLedgerCommit,
          added: summaryStats.added,
          duplicates: summaryStats.duplicates,
          conflicts: summaryStats.conflicts,
          invalid: summaryStats.invalid,
          unresolved: summaryStats.unresolved,
          checkins: summaryStats.checkins,
          meals: summaryStats.meals,
          purchases: summaryStats.purchases,
          flown: summaryStats.flown,
          stats: summaryStats,
        };
      }
      const draftPartial = Boolean((st.conflicts || 0) > 0 || (st.invalid || 0) > 0);
      const draftStats = {
        added: st.added || 0,
        duplicates: st.skipped || 0,
        skipped: st.skipped || 0,
        conflicts: st.conflicts || 0,
        invalid: st.invalid || 0,
        unresolved: 0,
      };
      const draftMsg = draftPartial ? t("import_partial_draft", draftStats) : t("import_done_draft", draftStats);
      if (draftPartial) setErr(draftMsg);
      showToast(draftMsg);
      return {
        ok: true,
        partial: draftPartial,
        kind: "ledger-draft",
        added: draftStats.added,
        duplicates: draftStats.duplicates,
        conflicts: draftStats.conflicts,
        invalid: draftStats.invalid,
        unresolved: 0,
        stats: draftStats,
      };
    }

    return {
      triggerDownloadJson,
      exportDraft,
      exportRawBackup,
      collectCurrentTripPack,
      exportTripPack,
      importDraft,
    };
  }

  return { createPackUiController };
});
