/* Multi-Line Stop Field Notes controller (persisted locally, searchable offline, exported in trip-pack/v1). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.fieldNotes = factory();
})(function () {
  function createFieldNotesController(ctx) {
    const { localStorage, fieldNotesKey, curDataRev, t, progressCtrl, renderStorageBanner } = ctx;
    const { isStopRecordValidForCard, readEffectiveMap, enqueueProgressMutation, pendingProgressDeltas } = progressCtrl;

    let fieldNotesSaved = readEffectiveMap(fieldNotesKey, {});

    // Upgrade unambiguous historical typography-converted field note keys -> raw composite keys
    (() => {
      try {
        const typoCounts = Object.create(null);
        const allInputs = [...document.querySelectorAll(".field-note-input[data-field-note]")];
        const allCurrentNoteKeys = new Set(allInputs.map((inp) => inp.dataset.fieldNote).filter(Boolean));
        allInputs.forEach((inp) => {
          const tk = inp.dataset.typoLegacyKey;
          if (tk) typoCounts[tk] = (typoCounts[tk] || 0) + 1;
        });
        let changed = false;
        allInputs.forEach((inp) => {
          const tk = inp.dataset.typoLegacyKey;
          const ck = inp.dataset.fieldNote;
          if (
            tk && ck && tk !== ck && !allCurrentNoteKeys.has(tk) && typoCounts[tk] === 1 &&
            Object.prototype.hasOwnProperty.call(fieldNotesSaved, tk) && !Object.prototype.hasOwnProperty.call(fieldNotesSaved, ck)
          ) {
            fieldNotesSaved[ck] = fieldNotesSaved[tk];
            delete fieldNotesSaved[tk];
            changed = true;
          }
        });
        if (changed) localStorage.setItem(fieldNotesKey, JSON.stringify(fieldNotesSaved));
      } catch (_) {}
    })();

    const _noteTextOf = (entry) => {
      if (typeof entry === "string") return entry;
      if (entry && typeof entry === "object" && typeof entry.note === "string") return entry.note;
      return "";
    };
    const _noteStopNameOf = (entry) =>
      entry && typeof entry === "object" && entry.stop_name !== undefined && entry.stop_name !== null && typeof entry.stop_name !== "boolean"
        ? String(entry.stop_name).trim()
        : "";
    const _noteAltNameOf = (entry) =>
      entry && typeof entry === "object" && entry.name !== undefined && entry.name !== null && typeof entry.name !== "boolean"
        ? String(entry.name).trim()
        : "";
    const _noteLocalOf = (entry) =>
      entry && typeof entry === "object" && entry.local !== undefined && entry.local !== null && typeof entry.local !== "boolean"
        ? String(entry.local).trim()
        : "";
    const _noteRevOf = (entry) =>
      entry && typeof entry === "object" && Number.isInteger(entry.data_revision) ? entry.data_revision : null;

    function syncFieldNotesUI() {
      document.querySelectorAll(".field-note-input[data-field-note]").forEach((inp) => {
        const k = inp.dataset.fieldNote;
        const entry = fieldNotesSaved[k];
        const val = isStopRecordValidForCard(entry, inp) ? _noteTextOf(entry) : "";
        if (inp.value !== val) inp.value = val;
        const fold = inp.closest(".field-note-fold");
        if (fold) fold.classList.toggle("has-note", Boolean(val.trim()));
      });
    }
    syncFieldNotesUI();

    document.addEventListener("input", (e) => {
      const inp = e.target.closest && e.target.closest(".field-note-input[data-field-note]");
      if (!inp) return;
      const k = inp.dataset.fieldNote;
      const val = String(inp.value || "");
      const stopName = inp.dataset.stopName || "";
      const stopLocal = inp.dataset.stopLocal || "";
      const storedVal = { note: val, data_revision: curDataRev };
      if (stopName) storedVal.stop_name = stopName;
      if (stopLocal && stopLocal !== stopName) storedVal.local = stopLocal;
      if (val.trim()) fieldNotesSaved[k] = storedVal;
      else delete fieldNotesSaved[k];
      const fold = inp.closest(".field-note-fold");
      if (fold) fold.classList.toggle("has-note", Boolean(val.trim()));
      if (!pendingProgressDeltas[fieldNotesKey]) pendingProgressDeltas[fieldNotesKey] = Object.create(null);
      pendingProgressDeltas[fieldNotesKey][k] = val.trim() ? { op: "set", value: storedVal } : { op: "delete" };
      enqueueProgressMutation(
        fieldNotesKey,
        () => fieldNotesSaved,
        (liveMap) => {
          const next = Object.assign({}, liveMap);
          if (val.trim()) {
            next[k] = storedVal;
            return { map: next, entryDeltas: { [k]: { op: "set", value: storedVal } } };
          }
          delete next[k];
          return { map: next, entryDeltas: { [k]: { op: "delete" } } };
        },
        (commitRes) => {
          if (commitRes && commitRes.map) {
            fieldNotesSaved = commitRes.map;
          }
          renderStorageBanner();
        }
      );
    });

    function getDynamicSearchItems() {
      const items = [];
      document.querySelectorAll(".field-note-input[data-field-note]").forEach((inp) => {
        const k = inp.dataset.fieldNote;
        const entry = fieldNotesSaved[k];
        const val = isStopRecordValidForCard(entry, inp) ? _noteTextOf(entry) : "";
        const trimmed = val.trim();
        if (!trimmed) return;
        const card = inp.closest(".tl-item");
        const pg = inp.closest(".page");
        if (!card || !pg) return;
        const dayNo = pg.dataset.day || pg.id.replace(/^day-/, "");
        const stopTitle = inp.dataset.stopName || card.dataset.stopName || card.dataset.label || "";
        items.push({
          kind: "note",
          tag: t("search_note_tag", { day: dayNo }),
          title: stopTitle,
          sub: trimmed.replace(/\s+/g, " ").slice(0, 120),
          hay: `${trimmed} ${stopTitle} note 备忘`.toLowerCase(),
          page: pg.id,
          target: card.id,
          focusFieldNote: k,
        });
      });
      return items;
    }

    function collectFieldNotesOut() {
      const liveNotes = readEffectiveMap(fieldNotesKey, fieldNotesSaved);
      const fieldNotesOut = [];
      document.querySelectorAll(".field-note-input[data-field-note]").forEach((inp) => {
        const k = inp.dataset.fieldNote;
        const entry = liveNotes[k];
        const noteTxt = _noteTextOf(entry).trim();
        if (!noteTxt) return;
        const rec = {
          day_id: inp.dataset.dayId || "",
          stop_id: inp.dataset.stopId || "",
          note: noteTxt,
        };
        const preservedRev = _noteRevOf(entry);
        const isForeignRev = Number.isInteger(preservedRev) && preservedRev !== curDataRev;
        const preservedName = _noteStopNameOf(entry) || (isForeignRev ? "" : (inp.dataset.stopName || ""));
        const preservedLocal = _noteLocalOf(entry) || (isForeignRev ? "" : (inp.dataset.stopLocal || ""));
        const rawAlt = _noteAltNameOf(entry);
        const preservedAlt = rawAlt && rawAlt !== preservedName && rawAlt !== preservedLocal ? rawAlt : "";
        if (preservedName) rec.stop_name = preservedName;
        if (preservedAlt) rec.name = preservedAlt;
        if (preservedLocal && preservedLocal !== preservedName) rec.local = preservedLocal;
        if (Number.isInteger(preservedRev)) rec.data_revision = preservedRev;
        fieldNotesOut.push(rec);
      });
      return fieldNotesOut;
    }

    function syncFromStorage(k) {
      if (k === null || k === fieldNotesKey) {
        fieldNotesSaved = readEffectiveMap(fieldNotesKey, fieldNotesSaved);
        syncFieldNotesUI();
      }
    }

    return {
      getFieldNotesSaved: () => fieldNotesSaved,
      setFieldNotesSaved: (next) => { fieldNotesSaved = next; },
      syncFieldNotesUI,
      getDynamicSearchItems,
      collectFieldNotesOut,
      syncFromStorage,
    };
  }

  return { createFieldNotesController };
});
