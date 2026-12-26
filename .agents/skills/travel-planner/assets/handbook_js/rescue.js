/* Offline Hotel & Airport Rescue Card controller (Micro-feature ②). */
(function (factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else if (typeof __HB !== "undefined") __HB.rescue = factory();
})(function () {
  function initRescue(ctx) {
    const rBtn = document.getElementById("btn-open-rescue");
    const rDlg = document.getElementById("rescue-modal");
    if (!rBtn || !rDlg) return;
    let rOpener = null;
    const rescueMeta = (ctx.appData && ctx.appData.rescue) || {};
    const staysById = rescueMeta.stays_by_id || {};
    const dayStayMap = rescueMeta.day_stay_map || {};
    const defaultStayId = rescueMeta.default_stay_id || "";

    function syncRescueStayForActiveDay() {
      const activePage = document.querySelector(".page.active");
      const dayKey =
        activePage && activePage.id && activePage.id.startsWith("day-")
          ? activePage.id
          : ctx.getLastDayId();
      const mappedId = dayStayMap[dayKey] || "";
      const mappedStay = mappedId ? staysById[mappedId] : null;
      let chosen = mappedStay;
      let badgeTxt = ctx.t("rescue_stay_tonight");
      if (!chosen || chosen.is_departure_only) {
        chosen = (defaultStayId && staysById[defaultStayId]) || chosen;
        badgeTxt =
          mappedStay && mappedStay.is_departure_only
            ? ctx.t("rescue_stay_airport")
            : ctx.t("rescue_stay_tonight");
      }
      if (!chosen) return;
      const setTxt = (id, txt, hideIfEmpty) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = txt || "";
        if (hideIfEmpty) el.hidden = !txt;
      };
      setTxt("rescue-stay-badge", badgeTxt, false);
      setTxt("rescue-stay-name", chosen.name, false);
      setTxt("rescue-stay-status", chosen.status, true);
      setTxt("rescue-stay-loc", chosen.location, true);
      setTxt("rescue-stay-local", chosen.local, false);
      const cutEl = document.getElementById("rescue-stay-cutoff");
      if (cutEl) {
        const sp = cutEl.querySelector("span") || cutEl;
        sp.textContent = chosen.checkin_cutoff || "";
        cutEl.hidden = !chosen.checkin_cutoff;
      }
      const accEl = document.getElementById("rescue-stay-access");
      if (accEl) {
        const sp = accEl.querySelector("span") || accEl;
        sp.textContent = chosen.access || "";
        accEl.hidden = !chosen.access;
      }
      const navEl = document.getElementById("rescue-stay-nav");
      if (navEl && chosen.from_me_url) {
        navEl.dataset.webUrl = chosen.from_me_url;
        navEl.setAttribute("href", ctx.mapLinkHref(chosen.from_me_url));
        if (ctx.isMobileUA) navEl.removeAttribute("target");
      }
      const cpEl = document.getElementById("rescue-stay-copy");
      if (cpEl) cpEl.dataset.copy = chosen.local || chosen.name || "";
    }

    rDlg.addEventListener("close", () => {
      if (rOpener && typeof rOpener.focus === "function" && document.contains(rOpener)) rOpener.focus();
      rOpener = null;
    });
    rBtn.addEventListener("click", (e) => {
      rOpener = e.currentTarget;
      syncRescueStayForActiveDay();
      ctx.adaptMobileMapLinks(rDlg);
      ctx.openDialog("rescue-modal");
    });
  }

  return { initRescue };
});
