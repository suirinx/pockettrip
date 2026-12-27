/* Solo 2-in-1 Drawer UI: Web Locks Ledger, Refund FX Override, FX Converter, Tax-Free & Tip Calculators. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.ledgerUi = factory();
})(function () {
  function initLedgerUi(ctx) {
    const {
      localStorage,
      ledgerStorage,
      appData,
      appLang,
      t,
      esc,
      catLabel,
      ledgerMod,
      tripPackMod,
      checkinMod,
      mealMod,
      luggageMod,
      packUiMod,
      progressCtrl,
      timelineCtrl,
      shoppingCtrl,
      fieldNotesCtrl,
      canonicalTripId,
      legacyTripIds,
      legacyFlightIdMap,
      fieldNotesKey,
      flownKey,
      curDataRev,
      renderStorageBanner,
      showToast,
    } = ctx;

    const dlg = document.getElementById("solo-tools-modal");
    if (!dlg) return null;

    const tf = appData.tax_fx || {};
    const meta = appData.solo_ledger || {};
    const MINOR = meta.minor_units || ledgerMod.DEFAULT_MINOR;
    const BASE = String(tf.base_currency || "CNY");
    const LOCAL = String(tf.local_currency || BASE);
    const KEY = String(meta.storage_key || "travel:trip:solo-ledger:v1");
    const FX_KEY = KEY + ":fx";
    const DRAFT_SCHEMA = String(meta.draft_schema || "solo-ledger-draft/v1");
    const ledgerCfg = {
      tripId: canonicalTripId || String(meta.trip_id || ""),
      legacyTripIds,
      baseCurrency: BASE,
      minorUnits: MINOR,
      draftSchema: DRAFT_SCHEMA,
      lang: appLang,
    };
    const $ = (id) => document.getElementById(id);
    const digits = (c) => ledgerMod.digitsOf(MINOR, c);
    const parseDec = ledgerMod.parseDec;
    const toMinor = (s, c) => ledgerMod.toMinor(s, c, MINOR);
    const convMinor = (a, c, fx, b) => ledgerMod.convMinor(a, c, fx, b, MINOR);
    const pctOf = ledgerMod.pctOf;
    const fmt = (m, c) => ledgerMod.fmt(m, c, MINOR);
    const plainMajor = (m, c) => ledgerMod.plainMajor(m, c, MINOR);

    function uuid() {
      try { if (window.crypto && crypto.randomUUID) return crypto.randomUUID(); } catch (_) {}
      const b = new Uint8Array(16);
      (window.crypto || {}).getRandomValues ? crypto.getRandomValues(b) : b.forEach((_, i) => { b[i] = Math.floor(Math.random() * 256); });
      b[6] = (b[6] & 0x0f) | 0x40;
      b[8] = (b[8] & 0x3f) | 0x80;
      const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
      return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
    }

    let fxOverride = null;
    let fxUserEdited = false;
    function loadFxOverrideFromStorage() {
      try {
        const o = JSON.parse(localStorage.getItem(FX_KEY) || "null");
        if (o && parseDec(o.rate) && parseDec(o.rate).n > 0n) fxOverride = o;
        else fxOverride = null;
      } catch (_) {}
    }
    loadFxOverrideFromStorage();
    const fxDefault = LOCAL === BASE ? "1" : parseDec(tf.fx_rate) && parseDec(tf.fx_rate).n > 0n ? String(tf.fx_rate) : "";
    const fxRate = () => (fxOverride ? String(fxOverride.rate) : fxDefault);
    const hasFx = () => LOCAL === BASE || Boolean(parseDec(fxRate()) && parseDec(fxRate()).n > 0n);

    let state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
    let degradedWarnText = "";
    const isStorageUnreadableState = (st) =>
      Boolean(st && st._corrupt && st._corruptCode === "storage_unreadable");

    function showStorageWarn(msg) {
      const w = $("sl-storage-warn");
      if (!w) return;
      const txt =
        msg ||
        (state && state._corrupt ? state._corruptError : "") ||
        (state && state._legacyBlocked ? state._legacyError : "") ||
        degradedWarnText ||
        "";
      w.textContent = txt;
      w.hidden = !txt;
    }

    function syncCorruptBanner() {
      const blocked = ledgerMod.isStateBlocked(state);
      const storageUnreadable = isStorageUnreadableState(state);
      const genuineCorrupt = blocked && !storageUnreadable;
      const rawBtn = $("sl-export-raw");
      const expBtn = $("sl-export");
      const packBtn = $("sl-export-pack");
      const addBtn = $("sl-add");
      const impBtn = $("sl-import");
      if (genuineCorrupt && ledgerStorage && typeof ledgerStorage.markCorrupt === "function") {
        ledgerStorage.markCorrupt(state._corruptCode || "corrupt_ledger");
      }
      if (blocked) {
        showStorageWarn(
          storageUnreadable
            ? t("storage_session_only")
            : state._corruptError || t("storage_corrupt")
        );
        if (rawBtn) rawBtn.hidden = !genuineCorrupt;
      } else if (state && state._legacyBlocked) {
        showStorageWarn(state._legacyError || t("storage_corrupt"));
        if (rawBtn) rawBtn.hidden = false;
      } else {
        if (rawBtn) rawBtn.hidden = true;
      }
      [expBtn, addBtn].forEach((b) => {
        if (!b) return;
        b.disabled = blocked;
        b.setAttribute("aria-disabled", String(blocked));
      });
      [packBtn, impBtn].forEach((b) => {
        if (!b) return;
        b.disabled = genuineCorrupt;
        b.setAttribute("aria-disabled", String(genuineCorrupt));
      });
      renderStorageBanner();
    }

    window.__travelRefreshLedgerUI = () => {
      state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      if (!fxUserEdited) {
        loadFxOverrideFromStorage();
        if (typeof renderFx === "function") {
          renderFx();
          recalcFxConverter();
        }
      }
      syncCorruptBanner();
      renderLedger();
      if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
    };

    const byId = () => new Map(state.events.map((e) => [e.event_id, e]));
    const refundedOf = (id) => ledgerMod.refundedOfEvents(state.events, id);
    const baseOf = (ev) => ledgerMod.baseOfEvent(ev, BASE, MINOR);

    let formCur = LOCAL === BASE ? "base" : "local";
    let formKind = "expense";
    let formCat = "餐饮";
    const curCode = () => (formCur === "local" ? LOCAL : BASE);
    const setPressed = (sel, attr, val) => dlg.querySelectorAll(sel).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset[attr] === val)));
    const setErr = (msg) => { const el = $("sl-error"); if (el) el.textContent = msg || ""; };

    let lastRefundTargetId = "";
    function refreshRefundTargets(preferId, preserveExisting) {
      const sel = $("sl-refund-target");
      if (!sel) return;
      const prevId = preserveExisting ? String(preferId || lastRefundTargetId || "") : "";
      const opts = state.events.filter((e) => e.kind === "expense" && refundedOf(e.event_id) < e.amount_minor).slice().reverse();
      const optHtml = opts
        .map((e) => `<option value="${esc(e.event_id)}">${esc(catLabel(e.category))} · ${esc(fmt(e.amount_minor - refundedOf(e.event_id), e.currency))}${e.note ? " · " + esc(e.note) : ""}</option>`)
        .join("");
      if (preserveExisting && (!prevId || !opts.some((e) => e.event_id === prevId))) {
        const placeholder = opts.length ? t("ledger_err_pick_refund") : t("ledger_no_refund_targets");
        sel.innerHTML = `<option value="" selected>${esc(placeholder)}</option>${optHtml}`;
        sel.value = "";
        if (prevId) setErr(t("ledger_err_pick_refund"));
        syncRefundCurrency();
        return;
      }
      sel.innerHTML = opts.length
        ? optHtml
        : `<option value="">${esc(t("ledger_no_refund_targets"))}</option>`;
      if (preferId && opts.some((e) => e.event_id === preferId)) sel.value = preferId;
      syncRefundCurrency();
    }

    function syncRefundCurrency() {
      const fxRow = $("sl-refund-fx-row");
      const curBadge = $("sl-refund-cur-badge");
      const fxHint = $("sl-refund-fx-hint");
      const baseActualEl = $("sl-refund-base-actual");
      if (formKind !== "refund") {
        lastRefundTargetId = "";
        if (fxRow) fxRow.hidden = true;
        if (fxHint) fxHint.hidden = true;
        return;
      }
      const target = byId().get($("sl-refund-target")?.value || "");
      if (!target) {
        lastRefundTargetId = "";
        if (baseActualEl) baseActualEl.value = "";
        if (fxRow) fxRow.hidden = true;
        if (fxHint) fxHint.hidden = true;
        return;
      }
      if (lastRefundTargetId && lastRefundTargetId !== target.event_id && baseActualEl) {
        baseActualEl.value = "";
      }
      lastRefundTargetId = target.event_id;
      if (target.currency === LOCAL) {
        formCur = "local";
        setPressed("[data-cur]", "cur", formCur);
      } else if (target.currency === BASE) {
        formCur = "base";
        setPressed("[data-cur]", "cur", formCur);
      } else {
        dlg.querySelectorAll("[data-cur]").forEach((b) => b.setAttribute("aria-pressed", "false"));
      }
      const showFx = target.currency !== BASE;
      if (fxRow) fxRow.hidden = !showFx;
      if (curBadge) curBadge.textContent = target.currency;
      if (baseActualEl && !showFx) baseActualEl.value = "";
      if (fxHint) {
        fxHint.hidden = !showFx;
        if (showFx) {
          const origFx = String(target.fx_to_base || (target.currency === LOCAL ? fxRate() : "") || "");
          fxHint.textContent = t("ledger_refund_fx_hint", { cur: target.currency, fx: origFx || "?", base: BASE });
        }
      }
    }

    function setKind(kind, preferId) {
      formKind = kind === "refund" ? "refund" : "expense";
      setPressed("[data-kind]", "kind", formKind);
      const sel = $("sl-refund-target");
      if (sel) sel.hidden = formKind !== "refund";
      $("sl-cats-pick")?.toggleAttribute("hidden", formKind === "refund");
      dlg.querySelectorAll("[data-cur]").forEach((b) => { b.disabled = formKind === "refund"; });
      if (formKind === "refund") {
        const baseActualEl = $("sl-refund-base-actual");
        if (baseActualEl) baseActualEl.value = "";
        refreshRefundTargets(preferId);
      } else {
        syncRefundCurrency();
        setPressed("[data-cur]", "cur", formCur);
      }
      setErr("");
    }

    async function addEvent() {
      let cur = curCode();
      let reverses = "";
      let category = formCat;
      let fx = "";
      let baseAmountMinor = 0;
      let amt = 0;
      if (formKind === "refund") {
        const target = byId().get($("sl-refund-target")?.value || "");
        if (!target) { setErr(t("ledger_err_pick_refund")); return; }
        cur = target.currency;
        reverses = target.event_id;
        category = target.category;
        const amtR = toMinor($("sl-amount").value, cur);
        const remain = target.amount_minor - refundedOf(target.event_id);
        if (!amtR || amtR <= 0) { setErr(t("ledger_err_bad_refund_amount", { cur, digits: digits(cur) })); return; }
        if (amtR > remain) { setErr(t("ledger_err_refund_over", { remain: fmt(remain, cur) })); return; }
        let actualBaseMinor = null;
        const rawActual = String($("sl-refund-base-actual")?.value || "").trim();
        if (cur !== BASE && rawActual) {
          actualBaseMinor = toMinor(rawActual, BASE);
          if (!actualBaseMinor || actualBaseMinor <= 0) {
            setErr(t("ledger_refund_err_bad_base", { base: BASE, digits: digits(BASE) }));
            return;
          }
        }
        const quote = ledgerMod.resolveRefundQuote(
          target,
          amtR,
          BASE,
          MINOR,
          cur === LOCAL ? fxRate() : "",
          actualBaseMinor,
          LOCAL
        );
        if (!quote.ok) {
          setErr(
            quote.errorCode === "invalid_fx_override"
              ? t("ledger_refund_err_bad_fx_override")
              : t("ledger_err_no_fx", { cur, base: BASE })
          );
          return;
        }
        amt = amtR;
        fx = quote.fx_to_base;
        baseAmountMinor = quote.base_amount_minor;
      } else {
        amt = toMinor($("sl-amount").value, cur);
        if (!amt || amt <= 0) { setErr(t("ledger_err_bad_amount", { cur, digits: digits(cur) })); return; }
        fx = cur === BASE ? "1" : fxRate();
        if (cur !== BASE && (!parseDec(fx) || parseDec(fx).n === 0n)) {
          setErr(t("ledger_err_no_fx", { cur, base: BASE }));
          return;
        }
        baseAmountMinor = convMinor(amt, cur, fx, BASE);
      }
      const ev = {
        event_id: "m-" + uuid(),
        ts: new Date().toISOString(),
        kind: formKind,
        amount_minor: amt,
        currency: cur,
        fx_to_base: fx,
        base_currency: BASE,
        base_amount_minor: baseAmountMinor,
        category,
        note: String($("sl-note").value || "").trim().slice(0, 60),
        linked_entity_id: "",
        reverses_event_id: reverses,
        source: "mobile_draft",
      };
      const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, { type: "add", event: ev });
      state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
      syncCorruptBanner();
      if (res.blocked || res.storageError) {
        showStorageWarn(res.error);
        setErr(res.error || t("storage_corrupt"));
        renderLedger();
        return;
      }
      showStorageWarn("");
      if (!res.ok) {
        setErr(res.error || t("ledger_err_save_fail"));
        renderLedger();
        return;
      }
      $("sl-amount").value = "";
      $("sl-note").value = "";
      if ($("sl-refund-base-actual")) $("sl-refund-base-actual").value = "";
      setErr("");
      if (formKind === "refund") setKind("expense");
      renderLedger();
      showToast(ev.kind === "refund" ? t("ledger_saved_refund", { amt: fmt(amt, cur) }) : t("ledger_saved_expense", { amt: fmt(amt, cur) }));
    }

    function renderLedger() {
      let spent = 0, refunded = 0, localNet = 0, unconvCount = 0;
      const cats = {};
      const idx = byId();
      for (const ev of state.events) {
        const b = baseOf(ev);
        const sign = ev.kind === "refund" ? -1 : 1;
        if (ev.currency === LOCAL && LOCAL !== BASE) localNet += sign * ev.amount_minor;
        if (b == null) { unconvCount++; continue; }
        if (sign > 0) spent += b; else refunded += b;
        const cat = ev.kind === "refund" ? ((idx.get(ev.reverses_event_id) || {}).category || ev.category) : ev.category;
        cats[cat] = (cats[cat] || 0) + sign * b;
      }
      const net = spent - refunded;
      $("sl-net-base").textContent = fmt(net, BASE);
      const unconvTxt = unconvCount ? t("ledger_unconv_tail", { n: unconvCount }) : "";
      $("sl-net-local").textContent =
        (LOCAL !== BASE
          ? t("ledger_net_local", { local: fmt(localNet, LOCAL), spent: fmt(spent, BASE), refunded: fmt(refunded, BASE) })
          : t("ledger_net_base_only", { spent: fmt(spent, BASE), refunded: fmt(refunded, BASE) })) + unconvTxt;
      const bud = meta.budget || {};
      const toBase = (v) =>
        v == null ? null : bud.currency === BASE ? v : bud.currency === LOCAL && hasFx() ? convMinor(v, LOCAL, fxRate(), BASE) : null;
      const bMin = toBase(bud.min_minor), bMax = toBase(bud.max_minor);
      const bar = $("sl-budget-bar");
      if (bMax) {
        const pct = Math.max(0, Math.round((net / bMax) * 100));
        bar.hidden = false;
        bar.classList.toggle("over", net > bMax);
        bar.firstElementChild.style.width = Math.min(100, pct) + "%";
        const budRange = `${fmt(bMin || bMax, BASE)}${bMin && bMin !== bMax ? "–" + fmt(bMax, BASE).replace(BASE + " ", "") : ""}`;
        $("sl-budget-txt").textContent = t("ledger_budget_used", { range: budRange, pct }) + (net > bMax ? t("ledger_budget_over") : "");
      } else {
        bar.hidden = true;
        $("sl-budget-txt").textContent = t("ledger_budget_none");
      }
      $("sl-cats").innerHTML = Object.entries(cats).filter(([, v]) => v !== 0).map(([c, v]) => `<span class="sl-chip">${esc(catLabel(c))} ${esc(fmt(v, BASE))}</span>`).join("");
      $("sl-count").textContent = String(state.events.length);
      const list = $("sl-list");
      if (!state.events.length) {
        list.innerHTML = `<li class="sl-empty">${esc(t("ledger_empty"))}</li>`;
        return;
      }
      const referenced = new Set(state.events.filter((e) => e.kind === "refund").map((e) => e.reverses_event_id));
      list.innerHTML = state.events
        .slice()
        .reverse()
        .map((ev) => {
          const isR = ev.kind === "refund";
          const remain = isR ? 0 : ev.amount_minor - refundedOf(ev.event_id);
          const when = (() => {
            const d = new Date(ev.ts);
            return isNaN(d) ? "" : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
          })();
          const rawCat = isR ? ((idx.get(ev.reverses_event_id) || {}).category || ev.category) : ev.category;
          const title = isR ? t("ledger_refund_prefix", { cat: catLabel(rawCat) }) : catLabel(rawCat);
          const sub = [when, ev.note].filter(Boolean).join(" · ");
          const bVal = baseOf(ev);
          let fxDiffTag = "";
          if (isR && ev.currency !== BASE && bVal != null) {
            const origExp = idx.get(ev.reverses_event_id);
            if (origExp && origExp.fx_to_base) {
              const expectedAtOrig = convMinor(ev.amount_minor, ev.currency, origExp.fx_to_base, BASE);
              const diff = bVal - expectedAtOrig;
              if (diff !== 0) {
                const signStr = diff > 0 ? "+" : "";
                fxDiffTag = ` · ${t("ledger_refund_fx_diff", { diff: signStr + fmt(diff, BASE) })}`;
              }
            }
          }
          const baseTxt = ev.currency !== BASE ? `<small>${bVal == null ? esc(t("ledger_no_fx_short")) : "≈ " + esc(fmt(bVal, BASE)) + esc(fxDiffTag)}</small>` : "";
          const acts = [
            ev.currency !== BASE && bVal == null ? `<button type="button" class="sl-mini" data-sl-set-fx="${esc(ev.event_id)}">${esc(t("ledger_set_fx_btn"))}</button>` : "",
            !isR && remain > 0 ? `<button type="button" class="sl-mini" data-sl-refund="${esc(ev.event_id)}">${esc(t("ledger_refund_btn"))}</button>` : "",
            !referenced.has(ev.event_id) ? `<button type="button" class="sl-mini danger" data-sl-undo="${esc(ev.event_id)}">${esc(t("ledger_undo_btn"))}</button>` : "",
          ].join("");
          return (
            `<li class="sl-item${isR ? " is-refund" : ""}"><div class="sl-item-main"><strong>${esc(title)}</strong><small>${esc(sub)}</small></div>` +
            `<div class="sl-amt">${isR ? "−" : ""}${esc(fmt(ev.amount_minor, ev.currency))}${baseTxt}</div>` +
            (acts ? `<div class="sl-item-acts">${acts}</div>` : "") +
            "</li>"
          );
        })
        .join("");
    }

    const packCtrl = packUiMod.createPackUiController({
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
      getState: () => state,
      setState: (next) => { state = next; },
      setDegradedWarnText: (msg) => { degradedWarnText = msg; },
      isStorageUnreadableState,
      syncCorruptBanner,
      showStorageWarn,
      setErr,
      renderLedger,
      refreshRefundTargetsIfNeeded: () => {
        if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
      },
      renderStorageBanner,
      showToast,
    });

    window.__travelExportTripPack = packCtrl.collectCurrentTripPack;
    window.__travelLedgerCommit = (op, opts) =>
      ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, op, opts);
    window.__travelImportPayload = packCtrl.importDraft;

    // FX / tax-free / tip
    function renderFxMeta() {
      const rateEl = $("fx-rate");
      if (rateEl && document.activeElement !== rateEl) rateEl.value = fxRate();
      const m = $("fx-asof");
      if (m) {
        if (fxOverride) {
          m.textContent = fxDefault
            ? t("fx_override_with_def", { date: fxOverride.as_of || "", local: LOCAL, rate: fxDefault, base: BASE })
            : t("fx_override_only", { date: fxOverride.as_of || "" });
        } else if (!fxDefault && LOCAL !== BASE) {
          m.textContent = t("fx_missing", { local: LOCAL, base: BASE });
        } else {
          m.textContent = tf.fx_as_of
            ? (tf.inferred ? t("fx_asof_inferred", { date: tf.fx_as_of }) : t("fx_asof", { date: tf.fx_as_of }))
            : t("fx_inferred_default");
        }
      }
      const reset = $("fx-reset");
      if (reset) reset.disabled = !fxOverride;
    }
    function convLocalToBase() {
      const m = toMinor($("fx-local").value, LOCAL);
      $("fx-base").value = m == null || !hasFx() ? "" : plainMajor(convMinor(m, LOCAL, fxRate(), BASE), BASE);
    }
    function convBaseToLocal() {
      const m = toMinor($("fx-base").value, BASE);
      const fx = parseDec(fxRate());
      if (m == null || !fx || fx.n === 0n) { $("fx-local").value = ""; return; }
      const lm = Number(
        ledgerMod.divRound(
          BigInt(m) * ledgerMod.pow10(fx.s + digits(LOCAL)),
          fx.n * ledgerMod.pow10(digits(BASE))
        )
      );
      $("fx-local").value = plainMajor(lm, LOCAL);
    }
    let tfMode = "incl";
    let lastTfNetMinor = null;
    let lastTipTotalMinor = null;
    let lastFxSource = null;
    let lastConvDir = "local";
    const recalcFxConverter = () => (lastConvDir === "base" ? convBaseToLocal() : convLocalToBase());
    const withBase = (m) => (LOCAL === BASE || !hasFx() ? fmt(m, LOCAL) : `${fmt(m, LOCAL)} ≈ ${fmt(convMinor(m, LOCAL, fxRate(), BASE), BASE)}`);

    function renderTaxFree() {
      const thr = Number(tf.tax_free_threshold_minor || 0);
      const rate = parseDec(tf.tax_rate_pct) || { n: 0n, s: 0 };
      const feePct = String(tf.handling_fee_pct || "0");
      const basisIncl = String(tf.threshold_basis || "tax_inclusive") !== "tax_exclusive";
      const thrTxt = thr
        ? t("tf_thr_min", { amt: fmt(thr, LOCAL), basis: basisIncl ? t("tf_basis_incl") : t("tf_basis_excl") })
        : t("tf_thr_none");
      $("tf-rule").textContent = [
        rate.n > 0n ? t("tf_rule_fmt", { thr: thrTxt, rate: tf.tax_rate_pct, fee: feePct }) : t("tf_no_tax"),
        tf.inferred ? t("tf_inferred") : tf.verified_at ? t("tf_verified", { date: tf.verified_at }) : "",
        tf.note || "",
      ].filter(Boolean).join(" · ");
      const p = toMinor($("tf-price").value, LOCAL);
      const status = $("tf-status");
      const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
      if (!p) {
        lastTfNetMinor = null;
        status.className = "tf-status";
        status.textContent = t("tf_prompt");
        ["tf-incl", "tf-tax", "tf-fee", "tf-refund", "tf-net"].forEach((id) => set(id, "—"));
        return;
      }
      const D = 100n * ledgerMod.pow10(rate.s);
      let incl, excl;
      if (tfMode === "incl") { incl = p; excl = Number(ledgerMod.divRound(BigInt(p) * D, D + rate.n)); }
      else { excl = p; incl = p + Number(ledgerMod.divRound(BigInt(p) * rate.n, D)); }
      const tax = incl - excl;
      const cmp = basisIncl ? incl : excl;
      const met = rate.n > 0n && cmp >= thr;
      const fee = met ? pctOf(incl, feePct) : 0;
      const refund = met ? Math.max(0, tax - fee) : 0;
      lastTfNetMinor = incl - refund;
      if (rate.n === 0n) { status.className = "tf-status short"; status.textContent = t("tf_no_tax_status"); }
      else if (met) { status.className = "tf-status met"; status.textContent = t("tf_met"); }
      else { status.className = "tf-status short"; status.textContent = t("tf_short", { diff: fmt(thr - cmp, LOCAL) }); }
      set("tf-incl", withBase(incl));
      set("tf-tax", fmt(tax, LOCAL));
      set("tf-fee", met ? "−" + fmt(fee, LOCAL) : "—");
      set("tf-refund", withBase(refund));
      set("tf-net", withBase(lastTfNetMinor));
    }

    let tipPct = "0";
    function renderTip() {
      $("tip-rule").textContent = tf.tipping_rule || "";
      const bill = toMinor($("tip-bill").value, LOCAL);
      if (!bill) { lastTipTotalMinor = null; $("tip-out").textContent = "—"; return; }
      const tip = pctOf(bill, tipPct);
      lastTipTotalMinor = bill + tip;
      $("tip-out").textContent = t("tip_out", { tip: fmt(tip, LOCAL), total: withBase(lastTipTotalMinor) });
    }
    function renderFx() { renderFxMeta(); renderTaxFree(); renderTip(); }

    const tabs = [$("solo-tab-ledger"), $("solo-tab-fx")].filter(Boolean);
    function selectTab(tab, focus) {
      tabs.forEach((tb) => {
        const on = tb === tab;
        tb.setAttribute("aria-selected", String(on));
        tb.tabIndex = on ? 0 : -1;
        const panel = $(tb.getAttribute("aria-controls"));
        if (panel) panel.hidden = !on;
      });
      if (focus) tab.focus();
      if (tab.id === "solo-tab-fx") renderFx();
      else {
        renderLedger();
        if (formKind === "refund") syncRefundCurrency();
      }
    }
    tabs.forEach((tb, i) => {
      tb.addEventListener("click", () => selectTab(tb, false));
      tb.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          selectTab(tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length], true);
        } else if (e.key === "Home") { e.preventDefault(); selectTab(tabs[0], true); }
        else if (e.key === "End") { e.preventDefault(); selectTab(tabs[tabs.length - 1], true); }
      });
    });

    let opener = null;
    function openTools(trigger) {
      opener = trigger || document.activeElement;
      state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
      syncCorruptBanner();
      renderLedger();
      if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
      renderFx();
      if (typeof dlg.showModal === "function") { if (!dlg.open) dlg.showModal(); } else dlg.setAttribute("open", "");
      const active = tabs.find((tb) => tb.getAttribute("aria-selected") === "true") || tabs[0];
      setTimeout(() => active && active.focus(), 30);
    }
    function closeTools() {
      if (typeof dlg.close === "function") { if (dlg.open) dlg.close(); } else { dlg.removeAttribute("open"); restoreFocus(); }
    }
    function restoreFocus() { if (opener && typeof opener.focus === "function" && document.contains(opener)) opener.focus(); opener = null; }
    dlg.addEventListener("close", restoreFocus);
    dlg.addEventListener("click", (e) => { if (e.target === dlg) closeTools(); });
    dlg.addEventListener("keydown", (e) => { if (e.key === "Escape" && !dlg.open) closeTools(); });
    $("solo-tools-close")?.addEventListener("click", closeTools);
    document.getElementById("btn-open-solo-tools")?.addEventListener("click", (e) => openTools(e.currentTarget));
    document.querySelectorAll("[data-open-solo-tools]").forEach((b) => b.addEventListener("click", (e) => openTools(e.currentTarget)));

    window.addEventListener("storage", (e) => {
      if (e.key === KEY) {
        state = ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        renderLedger();
        if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
      } else if (e.key === FX_KEY && !fxUserEdited) {
        loadFxOverrideFromStorage();
        if (typeof renderFx === "function") {
          renderFx();
          recalcFxConverter();
        }
        renderLedger();
        if (formKind === "refund") syncRefundCurrency();
      }
    });

    $("sl-form")?.addEventListener("submit", (e) => { e.preventDefault(); addEvent(); });
    dlg.querySelectorAll("[data-cur]").forEach((b) => b.addEventListener("click", () => { formCur = b.dataset.cur; setPressed("[data-cur]", "cur", formCur); }));
    dlg.querySelectorAll("[data-kind]").forEach((b) => b.addEventListener("click", () => setKind(b.dataset.kind)));
    $("sl-refund-target")?.addEventListener("change", syncRefundCurrency);
    const catBtns = [...dlg.querySelectorAll("#sl-cats-pick .sl-cat")];
    catBtns.forEach((b) => {
      if (b.dataset.cat) b.textContent = catLabel(b.dataset.cat);
    });
    function pickCat(btn, focus) {
      formCat = btn.dataset.cat;
      catBtns.forEach((c) => { const on = c === btn; c.setAttribute("aria-checked", String(on)); c.tabIndex = on ? 0 : -1; });
      if (focus) btn.focus();
    }
    catBtns.forEach((b, i) => {
      b.addEventListener("click", () => pickCat(b, false));
      b.addEventListener("keydown", (e) => {
        if (["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(e.key)) {
          e.preventDefault();
          const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : catBtns.length - 1;
          pickCat(catBtns[(i + step) % catBtns.length], true);
        }
      });
    });

    $("sl-list")?.addEventListener("click", async (e) => {
      const fxBtn = e.target.closest("[data-sl-set-fx]");
      if (fxBtn) {
        const target = byId().get(fxBtn.dataset.slSetFx);
        if (!target || typeof window.prompt !== "function") return;
        const entered = window.prompt(t("ledger_set_fx_prompt", { cur: target.currency, base: BASE }), target.fx_to_base || "");
        if (entered == null) return;
        const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, {
          type: "set_fx",
          eventId: target.event_id,
          fx_to_base: entered,
          expected_fx_to_base: String(target.fx_to_base || ""),
        });
        state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        syncCorruptBanner();
        if (!res.ok) {
          setErr(res.error || t("ledger_err_save_fail"));
          renderLedger();
          if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
          return;
        }
        setErr("");
        renderLedger();
        if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
        showToast(t("ledger_set_fx_ok"));
        return;
      }
      const rb = e.target.closest("[data-sl-refund]");
      if (rb) {
        const target = byId().get(rb.dataset.slRefund);
        if (!target) return;
        setKind("refund", target.event_id);
        $("sl-amount").value = plainMajor(target.amount_minor - refundedOf(target.event_id), target.currency);
        $("sl-amount").focus();
        return;
      }
      const ub = e.target.closest("[data-sl-undo]");
      if (ub) {
        const id = ub.dataset.slUndo;
        const res = await ledgerMod.commitLedgerMutation(ledgerStorage, KEY, ledgerCfg, { type: "undo", eventId: id });
        state = res.state || ledgerMod.loadStateFromStorage(ledgerStorage, KEY, ledgerCfg);
        if (res.degraded && res.degradedReason) degradedWarnText = res.degradedReason;
        syncCorruptBanner();
        if (res.blocked || res.storageError) { showStorageWarn(res.error); setErr(res.error || t("ledger_err_undo_blocked")); renderLedger(); return; }
        showStorageWarn("");
        if (!res.ok) {
          setErr(res.error || t("ledger_err_undo_fail"));
          renderLedger();
          if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
          return;
        }
        setErr("");
        renderLedger();
        if (formKind === "refund") refreshRefundTargets($("sl-refund-target")?.value || "", true);
        showToast(t("ledger_undo_ok"));
      }
    });

    $("sl-export")?.addEventListener("click", packCtrl.exportDraft);
    $("sl-export-pack")?.addEventListener("click", packCtrl.exportTripPack);
    $("sl-export-raw")?.addEventListener("click", packCtrl.exportRawBackup);
    $("sl-import")?.addEventListener("click", () => $("sl-import-file")?.click());
    $("sl-import-file")?.addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      const r = new FileReader();
      r.onload = () => { packCtrl.importDraft(String(r.result || "")); e.target.value = ""; };
      r.readAsText(f);
    });

    const writeFxMigMeta = (isReset, fallbackFrom) => {
      try {
        let prevFrom = Array.isArray(fallbackFrom) ? fallbackFrom.map((x) => String(x || "").trim()).filter(Boolean) : [];
        const prevRaw = localStorage.getItem(FX_KEY + ":migrated");
        if (prevRaw && prevRaw !== "1") {
          const parsed = JSON.parse(prevRaw);
          if (parsed && typeof parsed === "object" && Array.isArray(parsed.migrated_from)) {
            prevFrom = [...prevFrom, ...parsed.migrated_from.map((x) => String(x || "").trim()).filter(Boolean)];
          } else if (parsed && parsed.source) {
            prevFrom.push(String(parsed.source).trim());
          }
        }
        const payload = { v: 1, reset: Boolean(isReset) };
        if (prevFrom.length) payload.migrated_from = [...new Set(prevFrom)];
        localStorage.setItem(FX_KEY + ":migrated", JSON.stringify(payload));
      } catch (_) {}
    };
    $("fx-rate")?.addEventListener("input", (e) => {
      const v = String(e.target.value || "").trim();
      const d = parseDec(v);
      if (!d || d.n === 0n) return;
      const prevEmbedded = fxOverride && Array.isArray(fxOverride._migrated_from) ? fxOverride._migrated_from : [];
      const now = new Date();
      fxOverride = {
        rate: v.replace(/[,\s\uFF0C]/g, ""),
        as_of: `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
      };
      if (prevEmbedded.length) fxOverride._migrated_from = prevEmbedded;
      try { localStorage.setItem(FX_KEY, JSON.stringify(fxOverride)); } catch (_) {}
      writeFxMigMeta(false, prevEmbedded);
      renderFxMeta(); recalcFxConverter(); renderTaxFree(); renderTip();
      renderLedger();
      if (formKind === "refund") syncRefundCurrency();
    });
    $("fx-rate")?.addEventListener("input", () => { fxUserEdited = true; });
    $("fx-reset")?.addEventListener("click", () => {
      fxUserEdited = true;
      const prevEmbedded = fxOverride && Array.isArray(fxOverride._migrated_from) ? fxOverride._migrated_from : [];
      fxOverride = null;
      try { localStorage.removeItem(FX_KEY); } catch (_) {}
      writeFxMigMeta(true, prevEmbedded);
      const rateEl = $("fx-rate");
      if (rateEl) rateEl.value = fxDefault;
      renderFx(); recalcFxConverter();
      renderLedger();
      if (formKind === "refund") syncRefundCurrency();
      showToast(fxDefault ? t("fx_reset_default", { local: LOCAL, rate: fxDefault, base: BASE }) : t("fx_cleared"));
    });
    $("fx-local")?.addEventListener("input", () => { lastFxSource = "fx-local"; lastConvDir = "local"; convLocalToBase(); });
    $("fx-base")?.addEventListener("input", () => { lastFxSource = "fx-base"; lastConvDir = "base"; convBaseToLocal(); });
    $("tf-price")?.addEventListener("input", () => { lastFxSource = "tf"; renderTaxFree(); });
    dlg.querySelectorAll("[data-tfmode]").forEach((b) =>
      b.addEventListener("click", () => { lastFxSource = "tf"; tfMode = b.dataset.tfmode; setPressed("[data-tfmode]", "tfmode", tfMode); renderTaxFree(); })
    );
    $("tip-bill")?.addEventListener("input", () => { lastFxSource = "tip"; renderTip(); });
    dlg.querySelectorAll("[data-tip]").forEach((b) =>
      b.addEventListener("click", () => { lastFxSource = "tip"; tipPct = b.dataset.tip; setPressed("[data-tip]", "tip", tipPct); renderTip(); })
    );
    $("fx-to-ledger")?.addEventListener("click", () => {
      const pickFrom = (src) => {
        if (src === "tf" && lastTfNetMinor && lastTfNetMinor > 0) return { amtMinor: lastTfNetMinor, curSlot: "local", suggestedCat: "购物" };
        if (src === "tip" && lastTipTotalMinor && lastTipTotalMinor > 0) return { amtMinor: lastTipTotalMinor, curSlot: "local", suggestedCat: "餐饮" };
        if (src === "fx-base") {
          const fb = toMinor($("fx-base")?.value, BASE);
          if (fb && fb > 0) return { amtMinor: fb, curSlot: "base", suggestedCat: null };
        }
        if (src === "fx-local") {
          const fl = toMinor($("fx-local")?.value, LOCAL);
          if (fl && fl > 0) return { amtMinor: fl, curSlot: "local", suggestedCat: null };
        }
        return null;
      };
      const activeRawVal = (src) => {
        if (src === "tf") return String($("tf-price")?.value || "").trim();
        if (src === "tip") return String($("tip-bill")?.value || "").trim();
        if (src === "fx-base") return String($("fx-base")?.value || "").trim();
        if (src === "fx-local") return String($("fx-local")?.value || "").trim();
        return "";
      };
      const activeInvalid = Boolean(lastFxSource && activeRawVal(lastFxSource) && !pickFrom(lastFxSource));
      const order = [lastFxSource, "tf", "tip", "fx-local", "fx-base"].filter(Boolean);
      let picked = null;
      for (const src of order) {
        picked = pickFrom(src);
        if (picked) break;
      }
      if (!picked) {
        showToast(activeInvalid ? t("fx_invalid_active") : t("fx_nothing_to_send"));
        return;
      }
      const { amtMinor, curSlot, suggestedCat } = picked;
      const targetCur = curSlot === "base" ? BASE : LOCAL;
      setKind("expense");
      formCur = LOCAL === BASE ? "base" : curSlot;
      setPressed("[data-cur]", "cur", formCur);
      if (suggestedCat) {
        const catBtn = catBtns.find((b) => b.dataset.cat === suggestedCat);
        if (catBtn) pickCat(catBtn, false);
      }
      const amtEl = $("sl-amount");
      if (amtEl) amtEl.value = plainMajor(amtMinor, targetCur);
      selectTab($("solo-tab-ledger"), false);
      const bodyEl = dlg.querySelector(".solo-body");
      if (bodyEl) bodyEl.scrollTop = 0;
      $("sl-note")?.focus();
      showToast(
        activeInvalid
          ? t("fx_sent_fallback", { amt: fmt(amtMinor, targetCur) })
          : t("fx_sent_to_ledger", { amt: fmt(amtMinor, targetCur) })
      );
    });

    return { openTools };
  }

  return { initLedgerUi };
});
