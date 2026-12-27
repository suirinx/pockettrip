/* Daily Timeline Controller: done/skip check-ins, auto-grouping, queue pills, meals & pending filter. */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.timeline = factory();
})(function () {
  function createTimelineController(ctx) {
    const {
      localStorage,
      appData,
      appLang,
      isEn,
      t,
      esc,
      storageKey,
      curDataRev,
      checkinMod,
      mealMod,
      clockMod,
      progressCtrl,
      mapLinkHref,
      isMobileUA,
      showToast,
      jumpToTarget,
      refreshBriefStaleness,
    } = ctx;

    const { isStopRecordValidForCard, readEffectiveMap, enqueueProgressMutation } = progressCtrl;

    const doneKey = storageKey + "-stops";
    let doneStops = {};
    try { doneStops = JSON.parse(localStorage.getItem(doneKey) || "{}"); } catch (_) {}

    // One-time safe upgrade of unambiguous legacy bare/typography-converted stop/meal keys -> composite day:kind:id keys
    (() => {
      try {
        const counts = Object.create(null);
        const typoCounts = Object.create(null);
        const items = [...document.querySelectorAll(".tl-item[data-legacy-key]")];
        const allCurrentStopKeys = new Set(items.map((el) => el.dataset.stopKey).filter(Boolean));
        items.forEach((el) => {
          const lk = el.dataset.legacyKey;
          if (lk) counts[lk] = (counts[lk] || 0) + 1;
          const tk = el.dataset.typoLegacyKey;
          if (tk) typoCounts[tk] = (typoCounts[tk] || 0) + 1;
        });
        let changed = false;
        items.forEach((el) => {
          const lk = el.dataset.legacyKey;
          const tk = el.dataset.typoLegacyKey;
          const ck = el.dataset.stopKey;
          if (
            tk && ck && tk !== ck && !allCurrentStopKeys.has(tk) && typoCounts[tk] === 1 &&
            Object.prototype.hasOwnProperty.call(doneStops, tk) && !Object.prototype.hasOwnProperty.call(doneStops, ck)
          ) {
            doneStops[ck] = doneStops[tk];
            delete doneStops[tk];
            changed = true;
          } else if (
            lk && ck && lk !== ck && !allCurrentStopKeys.has(lk) && counts[lk] === 1 &&
            Object.prototype.hasOwnProperty.call(doneStops, lk) && !Object.prototype.hasOwnProperty.call(doneStops, ck)
          ) {
            doneStops[ck] = doneStops[lk];
            delete doneStops[lk];
            changed = true;
          }
        });
        if (changed) localStorage.setItem(doneKey, JSON.stringify(doneStops));
      } catch (_) {}
    })();

    const expandedDoneGroups = new Set();
    const pendingOnlyByDay = Object.create(null);

    function buildEffectiveDoneMap(items) {
      const view = Object.create(null);
      for (const el of items || []) {
        const sk = el && el.dataset ? el.dataset.stopKey : "";
        if (!sk || !Object.prototype.hasOwnProperty.call(doneStops, sk)) continue;
        const entry = doneStops[sk];
        if (isStopRecordValidForCard(entry, el)) view[sk] = entry;
      }
      return view;
    }

    function getEffectiveStopState(cardEl) {
      if (!cardEl || !cardEl.dataset) return null;
      const sk = cardEl.dataset.stopKey;
      const entry = sk ? doneStops[sk] : undefined;
      if (!isStopRecordValidForCard(entry, cardEl)) return null;
      return checkinMod.getStopState(doneStops, sk);
    }

    function syncDayPendingEmpty(dk) {
      const ol = document.querySelector(`ol[data-day-timeline="${dk}"]`);
      const emptyEl = document.querySelector(`[data-pending-empty="${dk}"]`);
      const btn = document.querySelector(`[data-filter-pending="${dk}"]`);
      const active = Boolean(pendingOnlyByDay[dk]);
      if (ol) ol.classList.toggle("filter-pending-only", active);
      if (btn) {
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
        btn.textContent = active ? t("pending_filter_all") : t("pending_filter_on");
      }
      if (emptyEl && ol) {
        const items = [...ol.querySelectorAll(":scope > .tl-item")];
        const remaining = items.filter((c) => !c.classList.contains("visited")).length;
        emptyEl.hidden = !(active && items.length > 0 && remaining === 0);
      }
    }

    function syncDoneGroups(dayKey) {
      const ol = document.querySelector(`ol[data-day-timeline="${dayKey}"]`);
      if (!ol) return;
      ol.querySelectorAll(".done-group-bar").forEach((el) => el.remove());
      const items = [...ol.querySelectorAll(":scope > .tl-item")];
      items.forEach((it) => it.classList.remove("grouped-hidden"));

      const effDone = buildEffectiveDoneMap(items);
      const runs = checkinMod.computeDoneGroupRuns(
        items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
        effDone
      );
      const activeGids = new Set(runs.map((r) => `${dayKey}-grp-${r.ordinal}`));
      for (const oldGid of [...expandedDoneGroups]) {
        if (oldGid.startsWith(`${dayKey}-grp-`) && !activeGids.has(oldGid)) {
          expandedDoneGroups.delete(oldGid);
        }
      }
      for (const run of runs) {
        const gid = `${dayKey}-grp-${run.ordinal}`;
        const isOpen = expandedDoneGroups.has(gid);
        const firstLbl = run.items[0].el.dataset.label || "";
        const lastLbl = run.items[run.items.length - 1].el.dataset.label || "";
        const bar = document.createElement("li");
        bar.className = "done-group-bar";
        bar.dataset.groupId = gid;
        bar.dataset.dayKey = dayKey;
        bar.dataset.expanded = String(isOpen);
        bar.innerHTML =
          `<button type="button" class="done-group-btn" aria-expanded="${isOpen}">` +
          `<span class="dgb-left"><span class="dgb-badge"><svg class="ic" width="12" height="12" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-check"/></svg><span>${isEn ? `Done (${run.items.length})` : `已完成 ${run.items.length} 项`}</span></span>` +
          `<span class="dgb-range">${esc(firstLbl)} ～ ${esc(lastLbl)}</span></span>` +
          `<span class="dgb-toggle"><span>${isOpen ? (isEn ? "Hide" : "收起") : (isEn ? "Show" : "展开查看")}</span>` +
          `<svg class="ic" width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><use href="#hb-ic-chevron-down"/></svg></span>` +
          `</button>`;
        ol.insertBefore(bar, run.items[0].el);
        if (!isOpen) run.items.forEach((r) => r.el.classList.add("grouped-hidden"));
      }
    }

    function updateQueuePillForBar(dk, nextItem) {
      const qEl = document.querySelector(`[data-nu-queue="${dk}"]`);
      if (!qEl) return;
      const cutoff = nextItem && nextItem.dataset ? nextItem.dataset.maxQueueUtc : "";
      if (!cutoff) {
        qEl.hidden = true;
        qEl.textContent = "";
        qEl.classList.remove("is-tight", "is-overdue");
        return;
      }
      const res = clockMod.computeQueueMargin(cutoff, Date.now(), appLang);
      if (!res) {
        qEl.hidden = true;
        return;
      }
      qEl.hidden = false;
      qEl.textContent = res.text;
      qEl.classList.toggle("is-tight", res.state === "tight");
      qEl.classList.toggle("is-overdue", res.state === "overdue");
    }

    function updateDayProgress() {
      document.querySelectorAll("[data-day-timeline]").forEach((ol) => {
        const dk = ol.dataset.dayTimeline;
        const items = [...ol.querySelectorAll(":scope > .tl-item")];
        const total = items.length;
        const effDone = buildEffectiveDoneMap(items);
        const doneCount = items.filter((c) => checkinMod.isDoneEntry(effDone[c.dataset.stopKey])).length;
        const skippedCount = items.filter((c) => checkinMod.getStopState(effDone, c.dataset.stopKey) === "skipped").length;
        const visitedCount = doneCount - skippedCount;
        const pct = total ? Math.round((doneCount / total) * 100) : 0;

        const txtEl = document.querySelector(`[data-day-prog-txt="${dk}"]`);
        const fillEl = document.querySelector(`[data-day-prog-fill="${dk}"]`);
        if (txtEl) {
          txtEl.textContent = skippedCount > 0
            ? (isEn ? `Done ${visitedCount} · Skipped ${skippedCount} / ${total}` : `已完成 ${visitedCount} · 跳过 ${skippedCount} / ${total}`)
            : (isEn ? `Done ${doneCount} / ${total}` : `已完成 ${doneCount} / ${total}`);
        }
        if (fillEl) fillEl.style.transform = `scaleX(${pct / 100})`;

        const expBtn = document.querySelector(`[data-expand-all-done="${dk}"]`);
        if (expBtn) expBtn.hidden = doneCount < 2;

        const nextWrap = checkinMod.findNextUpItem(
          items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
          effDone
        );
        const nextItem = nextWrap ? nextWrap.el : null;
        const bar = document.querySelector(`[data-next-bar="${dk}"]`);
        const nuStatus = document.querySelector(`[data-nu-status="${dk}"]`);
        const nuTitle = document.querySelector(`[data-nu-title="${dk}"]`);
        const nuNav = document.querySelector(`[data-nu-nav="${dk}"]`);
        if (bar && nuStatus && nuTitle) {
          if (total === 0) {
            bar.classList.remove("all-done");
            nuStatus.textContent = isEn ? "Flexible Day" : "自由安排";
            nuTitle.textContent = isEn ? "No fixed stops scheduled today" : "本日暂无固定站点";
            if (nuNav) nuNav.style.display = "none";
          } else if (!nextItem) {
            bar.classList.add("all-done");
            nuStatus.textContent = isEn ? `${total} / ${total} completed today` : `本日 ${total} / ${total} 项已全部完成`;
            nuTitle.textContent = isEn ? "All done for today" : "今日行程圆满收官";
          } else {
            bar.classList.remove("all-done");
            nuStatus.textContent = `${isEn ? "Next Up" : "下一项"} · ${nextItem.dataset.time || ""}`;
            nuTitle.textContent = nextItem.dataset.label || "";
            if (nuNav) {
              const rawUrl = nextItem.dataset.navUrl || "";
              if (rawUrl) {
                nuNav.style.display = "inline-flex";
                nuNav.dataset.webUrl = rawUrl;
                nuNav.setAttribute("href", mapLinkHref(rawUrl));
                if (isMobileUA) nuNav.removeAttribute("target");
              } else {
                nuNav.style.display = "none";
              }
            }
          }
          updateQueuePillForBar(dk, nextItem);
        }
        syncDoneGroups(dk);
        syncDayPendingEmpty(dk);
      });
    }

    function syncStopCardVisual(card, st) {
      if (!card) return;
      const isDone = st === "visited" || st === "skipped";
      const isSkipped = st === "skipped";
      card.classList.toggle("visited", isDone);
      card.classList.toggle("is-skipped", isSkipped);
      const isMeal = card.dataset.itemKind === "meal";
      const mainBtn = card.querySelector(".stop-done-btn");
      if (mainBtn) {
        const sp = mainBtn.querySelector("span");
        if (sp) sp.textContent = isEn
          ? (st === "visited" ? (isMeal ? "Eaten" : "Done") : (isMeal ? "Eat" : "Done"))
          : (st === "visited" ? (isMeal ? "已吃" : "已打卡") : (isMeal ? "已吃" : "打卡"));
        mainBtn.setAttribute("aria-pressed", String(st === "visited"));
      }
      const skipBtn = card.querySelector(".stop-skip-btn");
      if (skipBtn) {
        const sp = skipBtn.querySelector("span");
        if (sp) sp.textContent = isSkipped ? (isEn ? "Skipped" : "已跳过") : (isEn ? "Skip" : "跳过");
        skipBtn.setAttribute("aria-pressed", String(isSkipped));
      }
    }

    document.querySelectorAll(".tl-item[data-stop-key]").forEach((card) => {
      syncStopCardVisual(card, getEffectiveStopState(card));
    });

    if (document.querySelector(".tl-item[data-max-queue-utc]")) {
      const refreshAllQueuePills = () => {
        document.querySelectorAll("[data-day-timeline]").forEach((ol) => {
          const dk = ol.dataset.dayTimeline;
          const items = [...ol.querySelectorAll(":scope > .tl-item")];
          const nextWrap = checkinMod.findNextUpItem(
            items.map((el) => ({ el, stopKey: el.dataset.stopKey })),
            buildEffectiveDoneMap(items)
          );
          updateQueuePillForBar(dk, nextWrap ? nextWrap.el : null);
        });
      };
      setInterval(refreshAllQueuePills, 15000);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) { refreshAllQueuePills(); refreshBriefStaleness(); }
      });
    } else {
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) refreshBriefStaleness();
      });
    }

    // Integrated Meal Single-Select Auto-Hide
    const mealChoiceKey = storageKey + "-meals";
    let mealChoices = {};
    try { mealChoices = JSON.parse(localStorage.getItem(mealChoiceKey) || "{}"); } catch (_) {}
    (() => {
      try {
        const counts = Object.create(null);
        const typoCounts = Object.create(null);
        const cards = [...document.querySelectorAll(".meal-card[data-legacy-key]")];
        const allCurrentMealKeys = new Set(cards.map((c) => c.dataset.mealKey).filter(Boolean));
        cards.forEach((c) => {
          const lk = c.dataset.legacyKey;
          if (lk) counts[lk] = (counts[lk] || 0) + 1;
          const tk = c.dataset.typoLegacyKey;
          if (tk) typoCounts[tk] = (typoCounts[tk] || 0) + 1;
        });
        let changed = false;
        cards.forEach((c) => {
          const lk = c.dataset.legacyKey;
          const tk = c.dataset.typoLegacyKey;
          const ck = c.dataset.mealKey;
          if (
            tk && ck && tk !== ck && !allCurrentMealKeys.has(tk) && typoCounts[tk] === 1 &&
            Object.prototype.hasOwnProperty.call(mealChoices, tk) && !Object.prototype.hasOwnProperty.call(mealChoices, ck)
          ) {
            mealChoices[ck] = mealChoices[tk];
            delete mealChoices[tk];
            changed = true;
          } else if (
            lk && ck && lk !== ck && !allCurrentMealKeys.has(lk) && counts[lk] === 1 &&
            Object.prototype.hasOwnProperty.call(mealChoices, lk) && !Object.prototype.hasOwnProperty.call(mealChoices, ck)
          ) {
            mealChoices[ck] = mealChoices[lk];
            delete mealChoices[lk];
            changed = true;
          }
          if (ck && Object.prototype.hasOwnProperty.call(mealChoices, ck) && typeof mealChoices[ck] === "string") {
            const rows = [...c.querySelectorAll(".meal-pick-row")];
            const curCands = new Set(rows.map((r) => r.dataset.candId).filter(Boolean));
            const curVal = mealChoices[ck];
            if (!curCands.has(curVal)) {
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
              if (typoCandCounts[curVal] === 1) {
                mealChoices[ck] = typoCandTarget[curVal];
                changed = true;
              }
            }
          }
        });
        if (changed) localStorage.setItem(mealChoiceKey, JSON.stringify(mealChoices));
      } catch (_) {}
    })();

    function applyMealState(mealKey) {
      const card = document.querySelector(`.meal-card[data-meal-key="${mealKey}"]`);
      if (!card) return;
      const rowEls = [...card.querySelectorAll(".meal-pick-row")];
      const swapBtn = card.querySelector(`[data-toggle-meal-alts="${mealKey}"]`);
      const hint = card.querySelector(`[data-meal-hint="${mealKey}"]`);
      const compactName = card.querySelector(`[data-meal-compact-name="${mealKey}"]`);
      const rowsMeta = rowEls.map((r) => ({
        candId: r.dataset.candId || "",
        pickName: r.dataset.pickName || "",
        pickNav: r.dataset.pickNav || "",
      }));
      const st = mealMod.computeMealCardState(
        {
          baseLabel: card.dataset.baseLabel || card.dataset.label || "",
          baseNavUrl: card.dataset.baseNavUrl || (rowsMeta[0] && rowsMeta[0].pickNav) || "",
          lang: appLang,
        },
        rowsMeta,
        mealChoices[mealKey],
        card.classList.contains("showing-alts"),
        appLang
      );

      card.classList.toggle("has-choice", st.hasChoice);
      if (!st.hasChoice) card.classList.remove("showing-alts");
      rowEls.forEach((row, idx) => {
        const isChosen = st.hasChoice && idx === st.chosenIdx;
        row.classList.toggle("is-chosen", isChosen);
        const btn = row.querySelector(".meal-pick-btn");
        if (btn) {
          if (isChosen) btn.textContent = isEn ? "Unpick" : "取消选定";
          else if (st.hasChoice) btn.textContent = isEn ? "Switch" : "改选这家";
          else btn.textContent = isEn ? "Pick This" : "就吃这家";
        }
      });

      if (hint) hint.textContent = isEn ? String(st.hint || "").replace(/(\d+)\s*选\s*1/, "$1 Picks").replace("已选定", "Picked").replace("已选 1 家", "Picked") : st.hint;
      if (compactName) compactName.textContent = st.compactName;
      card.dataset.label = st.label;
      if (st.navUrl) card.dataset.navUrl = st.navUrl;
      if (swapBtn) {
        swapBtn.hidden = !st.showSwapBtn;
        const sp = swapBtn.querySelector("span");
        if (sp && st.swapText) sp.textContent = st.swapText;
      }
    }
    document.querySelectorAll(".meal-card[data-meal-key]").forEach((c) => applyMealState(c.dataset.mealKey));
    updateDayProgress();

    function syncDensityBtn(dk) {
      const btn = document.querySelector(`[data-toggle-cards="${dk}"]`);
      if (!btn) return;
      const boxes = [...document.querySelectorAll(`#${dk} .stop-more`)];
      btn.textContent = boxes.some((b) => b.open) ? (isEn ? "Compact" : "紧凑速览") : (isEn ? "Details" : "展开详情");
    }
    if (window.matchMedia && window.matchMedia("(max-width: 1079px)").matches) {
      document.querySelectorAll(".hero-summary-fold, .stop-more, .shop-tips-fold").forEach((d) => d.removeAttribute("open"));
    }
    document.querySelectorAll("[data-toggle-cards]").forEach((b) => syncDensityBtn(b.dataset.toggleCards));

    function handleTimelineClick(e) {
      const grpBar = e.target.closest(".done-group-bar");
      if (grpBar) {
        const gid = grpBar.dataset.groupId;
        if (expandedDoneGroups.has(gid)) expandedDoneGroups.delete(gid);
        else expandedDoneGroups.add(gid);
        syncDoneGroups(grpBar.dataset.dayKey);
        return true;
      }

      const expAllDone = e.target.closest("[data-expand-all-done]");
      if (expAllDone) {
        const dk = expAllDone.dataset.expandAllDone;
        const bars = [...document.querySelectorAll(`.done-group-bar[data-day-key="${dk}"]`)];
        const anyClosed = bars.some((b) => !expandedDoneGroups.has(b.dataset.groupId));
        bars.forEach((b) => { if (anyClosed) expandedDoneGroups.add(b.dataset.groupId); else expandedDoneGroups.delete(b.dataset.groupId); });
        expAllDone.textContent = anyClosed ? t("done_expand_all_hide") : t("done_expand_all_show");
        syncDoneGroups(dk);
        return true;
      }

      const peekBtn = e.target.closest("[data-peek-stop]");
      if (peekBtn) {
        e.stopPropagation();
        const card = peekBtn.closest(".tl-item");
        if (card) {
          const open = card.classList.toggle("peek-open");
          peekBtn.textContent = open ? t("peek_close") : t("peek_open");
        }
        return true;
      }

      const compactBar = e.target.closest(".done-compact-bar");
      if (compactBar && !e.target.closest("button")) {
        const card = compactBar.closest(".tl-item");
        const pk = compactBar.querySelector("[data-peek-stop]");
        if (card) {
          const open = card.classList.toggle("peek-open");
          if (pk) pk.textContent = open ? t("peek_close") : t("peek_open");
        }
        return true;
      }

      const clrBtn = e.target.closest("[data-clear-stop]");
      if (clrBtn) {
        e.stopPropagation();
        const sk = clrBtn.dataset.clearStop;
        const card = clrBtn.closest(".tl-item");
        const clearedOpt = checkinMod.clearStopState(doneStops, sk);
        doneStops = clearedOpt.doneMap;
        if (card) {
          syncStopCardVisual(card, null);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        showToast(t("restored_pending"));
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const res = checkinMod.clearStopState(liveMap, sk);
            return { map: res.doneMap, entryDeltas: { [sk]: { op: "delete" } } };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, getEffectiveStopState(c));
              });
              updateDayProgress();
            }
          }
        );
        return true;
      }

      const skipBtn = e.target.closest("[data-skip-stop]");
      if (skipBtn) {
        e.stopPropagation();
        const sk = skipBtn.dataset.skipStop;
        const card = skipBtn.closest(".tl-item");
        const curSt = getEffectiveStopState(card);
        if (curSt !== "skipped" && skipBtn.dataset.lockWarn && typeof window.confirm === "function") {
          if (!window.confirm(t("skip_lock_confirm"))) return true;
        }
        const skipMeta = {
          stop_name: (card && card.dataset.stopName) || "",
          local: (card && card.dataset.stopLocal) || "",
          data_revision: curDataRev,
        };
        const skipBase = isStopRecordValidForCard(doneStops[sk], card) ? doneStops : Object.assign({}, doneStops, { [sk]: undefined });
        const toggledOpt = checkinMod.toggleStopSkipped(skipBase, sk, skipMeta);
        doneStops = toggledOpt.doneMap;
        const targetEntry = Object.prototype.hasOwnProperty.call(doneStops, sk) ? doneStops[sk] : null;
        if (card) {
          syncStopCardVisual(card, toggledOpt.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        if (toggledOpt.nowSkipped) {
          const bp = (appData.bypass && appData.bypass[sk]) || null;
          if (bp && bp.has_bridge) {
            showToast(t("skipped_bridge", { route: bp.route_text, saved: bp.saved_text }));
          } else {
            showToast(t("skipped_unknown"));
          }
        } else {
          showToast(t("restored_pending"));
        }
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetEntry) next[sk] = targetEntry;
            else delete next[sk];
            return {
              map: next,
              entryDeltas: { [sk]: targetEntry ? { op: "set", value: targetEntry } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, getEffectiveStopState(c));
              });
              updateDayProgress();
            }
          }
        );
        return true;
      }

      const dn = e.target.closest("[data-done-stop]");
      if (dn) {
        e.stopPropagation();
        const sk = dn.dataset.doneStop;
        const card = dn.closest(".tl-item");
        const tz = (card && card.dataset.stopZone) || card?.closest(".page")?.dataset.zone || "";
        const localIso = clockMod.formatLocalIso(tz, new Date());
        const doneMeta = {
          stop_name: (card && card.dataset.stopName) || "",
          local: (card && card.dataset.stopLocal) || "",
          data_revision: curDataRev,
        };
        const doneBase = isStopRecordValidForCard(doneStops[sk], card) ? doneStops : Object.assign({}, doneStops, { [sk]: undefined });
        const toggledOpt = checkinMod.toggleStopDone(doneBase, sk, localIso, doneMeta);
        doneStops = toggledOpt.doneMap;
        const nowDone = toggledOpt.nowDone;
        const targetEntry = Object.prototype.hasOwnProperty.call(doneStops, sk) ? doneStops[sk] : null;
        if (card) {
          syncStopCardVisual(card, toggledOpt.state);
          card.classList.remove("peek-open");
          const pk = card.querySelector("[data-peek-stop]");
          if (pk) pk.textContent = t("peek_open");
        }
        updateDayProgress();
        showToast(nowDone ? t("done_collapsed") : t("restored_pending"));
        enqueueProgressMutation(
          doneKey,
          () => doneStops,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetEntry) next[sk] = targetEntry;
            else delete next[sk];
            return {
              map: next,
              entryDeltas: { [sk]: targetEntry ? { op: "set", value: targetEntry } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              doneStops = commitRes.map;
              document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
                syncStopCardVisual(c, getEffectiveStopState(c));
              });
              updateDayProgress();
            }
          }
        );
        return true;
      }

      const selMeal = e.target.closest("[data-select-meal]");
      if (selMeal) {
        const mk = selMeal.dataset.selectMeal;
        const pIdx = Number(selMeal.dataset.pickIdx);
        const card = document.querySelector(`.meal-card[data-meal-key="${mk}"]`);
        const chosenRow = card?.querySelector(`.meal-pick-row[data-pick-idx="${pIdx}"]`);
        const candId = chosenRow?.dataset.candId || "";
        const res = mealMod.toggleMealChoice(mealChoices, mk, pIdx, candId);
        mealChoices = res.mealChoices;
        const targetChoice = Object.prototype.hasOwnProperty.call(mealChoices, mk) ? mealChoices[mk] : undefined;
        if (card) card.classList.remove("showing-alts");
        if (res.selected) {
          const shortPick = (chosenRow?.dataset.pickName || t("meal_default_name")).split("（")[0].trim();
          showToast(t("meal_picked_name", { name: shortPick }));
        } else {
          showToast(t("meal_cleared"));
        }
        applyMealState(mk);
        updateDayProgress();
        enqueueProgressMutation(
          mealChoiceKey,
          () => mealChoices,
          (liveMap) => {
            const next = Object.assign({}, liveMap);
            if (targetChoice !== undefined) next[mk] = targetChoice;
            else delete next[mk];
            return {
              map: next,
              entryDeltas: { [mk]: targetChoice !== undefined ? { op: "set", value: targetChoice } : { op: "delete" } },
            };
          },
          (commitRes) => {
            if (commitRes && commitRes.map) {
              mealChoices = commitRes.map;
              document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => applyMealState(c.dataset.mealKey));
              updateDayProgress();
            }
          }
        );
        return true;
      }

      const swapMeal = e.target.closest("[data-toggle-meal-alts]");
      if (swapMeal) {
        const mk = swapMeal.dataset.toggleMealAlts;
        const card = document.querySelector(`.meal-card[data-meal-key="${mk}"]`);
        if (card) {
          card.classList.toggle("showing-alts");
          applyMealState(mk);
        }
        return true;
      }

      const pendBtn = e.target.closest("[data-filter-pending]");
      if (pendBtn) {
        const dk = pendBtn.dataset.filterPending;
        pendingOnlyByDay[dk] = !pendingOnlyByDay[dk];
        syncDayPendingEmpty(dk);
        return true;
      }

      const tc = e.target.closest("[data-toggle-cards]");
      if (tc) {
        const dk = tc.dataset.toggleCards;
        const boxes = [...document.querySelectorAll(`#${dk} .stop-more`)];
        const shouldOpen = !boxes.some((b) => b.open);
        boxes.forEach((b) => { if (shouldOpen) b.setAttribute("open", ""); else b.removeAttribute("open"); });
        syncDensityBtn(dk);
        return true;
      }

      const jnow = e.target.closest("[data-jump-now]");
      if (jnow) {
        const dk = jnow.dataset.jumpNow;
        const sec = document.getElementById(dk);
        const dayPagesAll = [...document.querySelectorAll('.page[data-tab="itinerary"]')];
        const datedPages = dayPagesAll.map((p) => ({
          id: p.id,
          date: p.dataset.date || "",
          day: p.dataset.day || "",
          zone: p.dataset.zone || "",
        }));
        const allItems = [...document.querySelectorAll(".tl-item")].map((c) => {
          const parentPage = c.closest(".page");
          return {
            id: c.id,
            dayKey: c.dataset.dayKey || (parentPage ? parentPage.id : dk),
            dayNo: parentPage ? parentPage.dataset.day : "",
            label: c.dataset.label || c.querySelector("h3")?.textContent.trim() || "",
            startUtc: c.dataset.startUtc || "",
            endUtc: c.dataset.endUtc || "",
            startMin: c.dataset.startMin !== undefined ? Number(c.dataset.startMin) : NaN,
            endMin: c.dataset.endMin !== undefined ? Number(c.dataset.endMin) : NaN,
          };
        });
        const res = clockMod.findNowTarget(allItems, Date.now(), {
          currentDayKey: dk,
          datedPages,
          currentZone: sec?.dataset.zone || "",
        });
        if (res && res.item) {
          jumpToTarget(res.switchedDayNo ? res.dayKey : null, res.item.id);
          const title = res.item.label || "";
          if (res.switchedDayNo) showToast(t("now_switched", { md: res.clk.md, label: res.clk.label, day: res.switchedDayNo, title }));
          else if (res.notTripDay) showToast(t("now_not_trip_day", { label: res.clk.label, title }));
          else showToast(t("now_located", { md: res.clk.md, label: res.clk.label, title }));
        }
        return true;
      }

      const jn = e.target.closest("[data-jump-next]");
      if (jn) {
        const dk = jn.dataset.jumpNext;
        const cards = [...document.querySelectorAll(`.tl-item[data-day-key="${dk}"]`)];
        const effDone = buildEffectiveDoneMap(cards);
        const nextCard = cards.find((c) => !checkinMod.isDoneEntry(effDone[c.dataset.stopKey])) || cards[0];
        if (nextCard) jumpToTarget(null, nextCard.id);
        return true;
      }

      return false;
    }

    function clearPendingFilterIfHidden(el) {
      const dk = el && el.dataset ? el.dataset.dayKey : "";
      if (dk && pendingOnlyByDay[dk] && el.classList.contains("visited")) {
        pendingOnlyByDay[dk] = false;
        syncDayPendingEmpty(dk);
      }
    }

    function expandDoneGroupsIfHidden(el) {
      if (el && el.classList.contains("grouped-hidden")) {
        const dk = el.dataset.dayKey;
        if (dk) {
          document.querySelectorAll(`.done-group-bar[data-day-key="${dk}"]`).forEach((b) => expandedDoneGroups.add(b.dataset.groupId));
          syncDoneGroups(dk);
        }
      }
    }

    function syncFromStorage(k) {
      if (k === null || k === doneKey) {
        doneStops = readEffectiveMap(doneKey, doneStops);
        document.querySelectorAll('.tl-item[data-stop-key]').forEach((c) => {
          syncStopCardVisual(c, getEffectiveStopState(c));
        });
        updateDayProgress();
      }
      if (k === null || k === mealChoiceKey) {
        mealChoices = readEffectiveMap(mealChoiceKey, mealChoices);
        document.querySelectorAll('.meal-card[data-meal-key]').forEach((c) => applyMealState(c.dataset.mealKey));
        updateDayProgress();
      }
    }

    return {
      doneKey,
      mealChoiceKey,
      getDoneStops: () => doneStops,
      setDoneStops: (next) => { doneStops = next; },
      getMealChoices: () => mealChoices,
      setMealChoices: (next) => { mealChoices = next; },
      buildEffectiveDoneMap,
      getEffectiveStopState,
      syncStopCardVisual,
      syncDoneGroups,
      syncDayPendingEmpty,
      updateDayProgress,
      applyMealState,
      syncDensityBtn,
      handleTimelineClick,
      clearPendingFilterIfHidden,
      expandDoneGroupsIfHidden,
      syncFromStorage,
    };
  }

  return { createTimelineController };
});
