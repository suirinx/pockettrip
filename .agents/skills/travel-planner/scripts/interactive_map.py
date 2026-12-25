"""Modern Travel Magazine zero-API-key Leaflet Interactive Route Map HTML generator.

Single source of truth from trip.json:
- Day toggles + dashed optional branches toggle
- Custom numbered editorial pins + directional arrows
- China (Amap) / Overseas (Google + Apple) key-free navigation deep links per stop
- Genuine zero-API-key basemaps (Esri Light Gray + OSM editorial tint + embedded local OpenFreeMap WebP fallback)
- Embeds canonical trip-data JSON inside <script id="trip-data">
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
import json
from pathlib import Path
import re
from typing import Any

from boundary import sanitize_public_text
from geo_nav import place_nav_links, stop_to_next_nav
from schema_model import collect_pending_assumptions, format_day_date
from stop_policy import is_en_lang, is_optional_stop

_VENDOR_LEAFLET = Path(__file__).resolve().parent.parent / "assets" / "vendor" / "leaflet"


def _leaflet_assets() -> tuple[str, str]:
    css_p = _VENDOR_LEAFLET / "leaflet.css"
    js_p = _VENDOR_LEAFLET / "leaflet.js"
    if not css_p.is_file() or not js_p.is_file():
        raise FileNotFoundError(
            f"Missing bundled offline Leaflet assets under {_VENDOR_LEAFLET} "
            "(external CDN fallback is disabled to guarantee offline privacy)."
        )
    css_tag = f"<style>{css_p.read_text(encoding='utf-8')}</style>"
    js_tag = f"<script>{js_p.read_text(encoding='utf-8').replace('</script>', '<\\/script>')}</script>"
    return css_tag, js_tag


def _clean(v: Any) -> str:
    return sanitize_public_text(str(v if v is not None else ""))


def _e(v: Any) -> str:
    return escape(_clean(v), quote=True)


def _scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_public_text(obj)
    if isinstance(obj, list):
        return [_scrub_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _scrub_obj(v) for k, v in obj.items()}
    return obj


def render_interactive_map(trip: dict[str, Any], ctx: dict[str, Any] | None = None) -> str:
    pal = trip.get("_palette") or {}
    day_colors = pal.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C", "#B87A24", "#4A5E78"]
    region = str(trip.get("region") or trip.get("destination") or "")
    art_fn = (ctx or {}).get("art")
    offline_overlay = None
    ov_bm = trip.get("overview_basemap")
    if isinstance(ov_bm, dict) and ov_bm.get("art") and isinstance(ov_bm.get("bounds"), list) and len(ov_bm["bounds"]) == 4 and art_fn:
        try:
            offline_overlay = {"src": art_fn({"art": ov_bm["art"]}), "bounds": ov_bm["bounds"]}
        except Exception:
            offline_overlay = None

    days_payload = []
    for d_idx, day in enumerate(trip.get("days") or [], 1):
        color = day_colors[(d_idx - 1) % len(day_colors)]
        stops_out = []
        day_stops = day.get("stops") or []
        for s_idx, stop in enumerate(day_stops, 1):
            nav = place_nav_links(
                name=str(stop.get("name") or ""),
                local=str(stop.get("local") or ""),
                city=str(day.get("city") or ""),
                region=region,
                lat=stop.get("lat"),
                lon=stop.get("lon"),
                coord_system="wgs84",
                place_url=str(stop.get("place_url") or ""),
                nav_provider=str(stop.get("nav_provider") or trip.get("nav_provider") or ""),
            )
            next_nav = stop_to_next_nav(
                day_stops,
                s_idx - 1,
                city=str(day.get("city") or ""),
                region=region,
                nav_provider=str(stop.get("nav_provider") or trip.get("nav_provider") or ""),
            )
            leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
            stops_out.append({
                "index": s_idx,
                "stop_id": stop.get("stop_id", f"d{d_idx}-s{s_idx:02d}"),
                "name": _clean(stop.get("name", "")),
                "local": _clean(stop.get("local", "")),
                "time": "–".join(str(stop[k]) for k in ("start", "end") if stop.get(k)),
                "status": _clean(stop.get("status", "")),
                "deadline": _clean(stop.get("deadline", "")),
                "action": _clean(stop.get("action") or stop.get("highlight") or ""),
                "optional": is_optional_stop(stop),
                "link_from": _clean(stop.get("link_from")) if isinstance(stop.get("link_from"), str) else stop.get("link_from"),
                "rejoin": _clean(stop.get("rejoin")) if isinstance(stop.get("rejoin"), str) else stop.get("rejoin"),
                "lat": stop.get("lat"),
                "lon": stop.get("lon"),
                "leg": _clean(" · ".join(str(leg[k]) for k in ("mode", "line", "detail", "duration") if leg.get(k))),
                "nav": nav,
                "next_nav": next_nav,
            })
        days_payload.append({
            "day_index": d_idx,
            "date_label": format_day_date(day, d_idx),
            "date_short": format_day_date(day, d_idx, short=True),
            "city": _clean(day.get("city", "")),
            "title": _clean(day.get("title", "")),
            "summary": _clean(day.get("summary", "")),
            "overnight": _clean(day.get("overnight", "")),
            "color": color,
            "stops": stops_out,
            "alternatives": _scrub_obj(day.get("alternatives") or []),
        })

    assumptions = _scrub_obj(collect_pending_assumptions(trip))
    payload_json = json.dumps(
        {
            "title": _clean(trip.get("title", "路线互动地图")),
            "subtitle": _clean(trip.get("subtitle", "")),
            "revision": trip.get("revision", "v1"),
            "days": days_payload,
            "assumptions": assumptions,
            "options": _scrub_obj(trip.get("options") or []),
            "offline_overlay": offline_overlay,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    leaflet_css_tag, leaflet_js_tag = _leaflet_assets()

    inline_js = r"""
(() => {
  const data = JSON.parse(document.getElementById("trip-data").textContent);
  let activeDay = "all";
  let showOptional = true;
  let selectedId = null;

  const pillsEl = document.getElementById("day-pills");
  const listEl = document.getElementById("stop-list");
  const optBtn = document.getElementById("opt-toggle");
  const summaryEl = document.getElementById("route-summary");
  const offlineBanner = document.getElementById("offline-banner");

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, m => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]));
  }
  function safeColor(c) {
    const s = String(c || "").trim();
    return /^#[0-9a-fA-F]{3,8}$/.test(s) ? s : "#1E3246";
  }
  function safeImgSrc(src) {
    const s = String(src || "").trim();
    return /^(?:data:image\/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=]+|https?:\/\/)/i.test(s) ? s : "";
  }

  const hasLeaflet = typeof window.L !== "undefined";
  let map = null, layerGroup = null;
  const markerById = new Map();

  if (hasLeaflet) {
    map = L.map("map", { zoomControl: true });
    // Genuine zero-API-key basemaps (never CartoDB API-key-gated tiles!) + embedded local OpenFreeMap WebP
    const esriBase = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}", {
      attribution: "&copy; Esri &copy; OpenStreetMap",
      maxZoom: 16
    });
    const esriRef = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}", {
      maxZoom: 16,
      opacity: 0.88
    });
    const esriLayer = L.layerGroup([esriBase, esriRef]);
    const streetLayer = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
      attribution: "&copy; Esri &copy; OpenStreetMap contributors",
      maxZoom: 18
    });
    const underPane = map.createPane("offlineUnderlay");
    underPane.style.zIndex = 150;
    underPane.style.pointerEvents = "none";
    let offlineLayer = null;
    const overlaySrc = data.offline_overlay ? safeImgSrc(data.offline_overlay.src) : "";
    if (overlaySrc && Array.isArray(data.offline_overlay.bounds) && data.offline_overlay.bounds.length === 4) {
      const [w, s, e, n] = data.offline_overlay.bounds;
      offlineLayer = L.imageOverlay(overlaySrc, [[s, w], [n, e]], { opacity: 1.0, pane: "offlineUnderlay" });
      offlineLayer.addTo(map);
    }
    let activeBase = offlineLayer;
    if (!offlineLayer) {
      offlineBanner.textContent = "离线示意模式：未嵌入街区底图，当前展示站点与路线示意（联网后可手动切在线详图）";
      offlineBanner.style.display = "block";
    }
    let errCount = 0;
    let streetErrCount = 0;
    esriBase.on("tileerror", () => {
      errCount++;
      if (errCount >= 3 && activeBase === esriLayer) {
        map.removeLayer(esriLayer);
        activeBase = offlineLayer;
        offlineBanner.style.display = "block";
        document.querySelectorAll(".tile-btn").forEach(b => b.classList.toggle("active", b.dataset.layer === "offline"));
      }
    });
    streetLayer.on("tileerror", () => {
      streetErrCount++;
      if (streetErrCount >= 3 && activeBase === streetLayer) {
        map.removeLayer(streetLayer);
        activeBase = offlineLayer;
        offlineBanner.style.display = "block";
        document.querySelectorAll(".tile-btn").forEach(b => b.classList.toggle("active", b.dataset.layer === "offline"));
      }
    });
    // Offline-first startup: ZERO unsolicited online tile requests until the user explicitly selects an online layer.
    document.getElementById("tile-switch")?.addEventListener("click", (e) => {
      const btn = e.target.closest(".tile-btn");
      if (!btn) return;
      const mode = btn.dataset.layer;
      document.querySelectorAll(".tile-btn").forEach(b => b.classList.toggle("active", b === btn));
      [esriLayer, streetLayer].forEach(l => { if (map.hasLayer(l)) map.removeLayer(l); });
      map.getPane("tilePane")?.classList.remove("editorial-tint");
      offlineBanner.style.display = "none";
      if (mode === "esri") { esriLayer.addTo(map); activeBase = esriLayer; }
      else if (mode === "osm") { streetLayer.addTo(map); activeBase = streetLayer; }
      else if (mode === "offline") { activeBase = offlineLayer; if (!offlineLayer) offlineBanner.style.display = "block"; }
    });
    layerGroup = L.layerGroup().addTo(map);
  } else {
    offlineBanner.style.display = "block";
    const overlaySrc = data.offline_overlay ? safeImgSrc(data.offline_overlay.src) : "";
    if (overlaySrc) {
      document.getElementById("map").innerHTML = `<img src="${esc(overlaySrc)}" style="width:100%;height:100%;object-fit:contain;background:#F4F1EA" alt="离线路线底图">`;
    } else {
      document.getElementById("map").innerHTML = '<div style="display:grid;place-items:center;height:100%;color:#767A82;font-size:14px;padding:24px;text-align:center;">离线模式：地图瓦片需联网加载，左侧完整每日行程与站点清单可直接阅读。</div>';
    }
  }

  function renderPills() {
    const all = [`<button type="button" class="pill ${activeDay === "all" ? "active" : ""}" data-day="all">全程 (${Number(data.days.length) || 0}天)</button>`];
    for (const d of data.days) {
      const col = safeColor(d.color);
      const di = Number(d.day_index) || 0;
      all.push(`<button type="button" class="pill ${activeDay === di ? "active" : ""}" data-day="${di}"><span class="dot" style="background:${col}"></span>D${di} ${esc(d.city)}</button>`);
    }
    pillsEl.innerHTML = all.join("");
  }

  function render() {
    const visibleDays = activeDay === "all" ? data.days : data.days.filter(d => d.day_index === activeDay);
    const html = [];
    if (data.assumptions && data.assumptions.length) {
      html.push(`<div class="alert-box"><strong>待出行前官方复核 (${Number(data.assumptions.length) || 0})</strong>${data.assumptions.slice(0, 3).map(a => `• ${esc(a.item)}`).join("<br>")}</div>`);
    }

    if (layerGroup) layerGroup.clearLayers();
    markerById.clear();
    const bounds = [];
    let stopCount = 0;

    for (const day of visibleDays) {
      const dayCol = safeColor(day.color);
      const di = Number(day.day_index) || 0;
      html.push(`<div class="day-header"><h2>Day ${di} · ${esc(day.city)}</h2><span>${esc(day.date_short)}</span></div>`);
      const stops = day.stops.filter(s => showOptional || !s.optional);
      const mainCoords = [];
      const byIdx = new Map();
      for (const s of day.stops) { byIdx.set(s.index, s); if (s.stop_id) byIdx.set(s.stop_id, s); }

      for (const s of stops) {
        stopCount++;
        const sIdx = Number(s.index) || 0;
        const isSel = selectedId === s.stop_id;
        const tags = [];
        if (s.status) tags.push(`<span class="tag status">${esc(s.status)}</span>`);
        if (s.deadline) tags.push(`<span class="tag deadline">截止 · ${esc(s.deadline)}</span>`);
        if (s.leg) tags.push(`<span class="tag leg">下程 · ${esc(s.leg)}</span>`);
        html.push(`
          <article class="stop-card ${s.optional ? "optional" : ""} ${isSel ? "selected" : ""}" data-id="${esc(s.stop_id)}">
            <div class="stop-top">
              <span class="stop-num" style="background:${dayCol}">${sIdx}</span>
              <div class="stop-title-wrap">
                <div class="stop-title">${s.optional ? "[备选] " : ""}${esc(s.name)}</div>
                ${s.local && s.local !== s.name ? `<div class="stop-local">${esc(s.local)}</div>` : ""}
              </div>
              ${s.time ? `<span class="stop-time">${esc(s.time)}</span>` : ""}
            </div>
            ${s.action ? `<div class="stop-desc">${esc(s.action)}</div>` : ""}
            ${tags.length ? `<div class="stop-tags">${tags.join("")}</div>` : ""}
            <div class="nav-row">
              <a class="nav-link" style="background:var(--primary);color:#fff;border-color:var(--primary)" href="${esc(s.nav.from_me_url)}" target="_blank" rel="noopener">🧭 导航到此站 ↗</a>
              <a class="nav-link" href="${esc(s.nav.primary_url)}" target="_blank" rel="noopener">${esc(s.nav.primary_label)}定位 ↗</a>
              <a class="nav-link" href="${esc(s.nav.secondary_url)}" target="_blank" rel="noopener">${esc(s.nav.secondary_label)} ↗</a>
            </div>
          </article>
        `);

        if (hasLeaflet && s.lat != null && s.lon != null) {
          const ll = [s.lat, s.lon];
          bounds.push(ll);
          if (!s.optional) mainCoords.push(ll);
          const icon = L.divIcon({
            className: "",
            html: `<div class="pin-dot ${s.optional ? "opt" : ""}" style="background:${dayCol};border-color:${s.optional ? dayCol : "#fff"};color:${s.optional ? dayCol : "#fff"}">${sIdx}</div>`,
            iconSize: [26, 26],
            iconAnchor: [13, 13]
          });
          const popupHtml = `
            <div style="min-width:210px">
              <div style="font-size:11px;color:#767A82;font-weight:700">DAY ${di} · #${sIdx} ${esc(s.time)}</div>
              <div style="font-size:15px;font-weight:700;margin:3px 0 4px">${esc(s.name)}</div>
              ${s.action ? `<div style="font-size:12.5px;color:#474B52;margin-bottom:8px">${esc(s.action)}</div>` : ""}
              ${s.deadline ? `<div style="font-size:12px;color:#B93B2C;font-weight:700;margin-bottom:6px">⏰ ${esc(s.deadline)}</div>` : ""}
              <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:4px">
                <a href="${esc(mapLinkHref(s.nav.from_me_url))}"${_mapLinkTarget} style="font-size:12px;font-weight:800;color:#fff;background:${dayCol};padding:4px 10px;border-radius:7px;text-decoration:none">🧭 导航到此站 ↗</a>
                <a href="${esc(mapLinkHref(s.nav.primary_url))}"${_mapLinkTarget} style="font-size:12px;color:#474B52;text-decoration:none">${esc(s.nav.primary_label)}定位 ↗</a>
              </div>
            </div>`;
          const mk = L.marker(ll, { icon }).bindPopup(popupHtml).addTo(layerGroup);
          mk.on("click", () => selectStop(s.stop_id, false));
          markerById.set(s.stop_id, mk);
        }
      }

      if (hasLeaflet) {
        if (mainCoords.length >= 2) {
          L.polyline(mainCoords, { color: "#fff", weight: 7, opacity: 0.85 }).addTo(layerGroup);
          L.polyline(mainCoords, { color: dayCol, weight: 3.4, opacity: 0.92 }).addTo(layerGroup);
        }
        for (const s of stops) {
          if (!s.optional || s.lat == null || s.lon == null) continue;
          const lf = byIdx.get(s.link_from);
          if (lf && lf.lat != null) L.polyline([[lf.lat, lf.lon], [s.lat, s.lon]], { color: dayCol, weight: 2.4, dashArray: "7 6", opacity: 0.8 }).addTo(layerGroup);
          const rj = byIdx.get(s.rejoin);
          if (rj && rj.lat != null) L.polyline([[s.lat, s.lon], [rj.lat, rj.lon]], { color: dayCol, weight: 2.4, dashArray: "7 6", opacity: 0.8 }).addTo(layerGroup);
        }
      }
    }

    listEl.innerHTML = html.join("");
    adaptMobileMapLinks(listEl);
    summaryEl.textContent = `当前显示 ${visibleDays.length} 天 · ${stopCount} 个站点`;
    if (hasLeaflet && bounds.length) {
      map.fitBounds(bounds, { padding: [46, 46], maxZoom: 15 });
    }
  }

  function selectStop(id, pan = true) {
    selectedId = id;
    for (const card of listEl.querySelectorAll(".stop-card")) {
      card.classList.toggle("selected", card.dataset.id === id);
    }
    const mk = markerById.get(id);
    if (mk && map) {
      if (pan) map.flyTo(mk.getLatLng(), Math.max(map.getZoom(), 14), { duration: 0.45 });
      mk.openPopup();
    }
  }

  pillsEl.addEventListener("click", (e) => {
    const btn = e.target.closest(".pill");
    if (!btn) return;
    activeDay = btn.dataset.day === "all" ? "all" : Number(btn.dataset.day);
    renderPills();
    render();
  });

  optBtn.addEventListener("click", () => {
    showOptional = !showOptional;
    optBtn.setAttribute("aria-pressed", String(showOptional));
    render();
  });

  listEl.addEventListener("click", (e) => {
    if (e.target.closest("a")) return;
    const card = e.target.closest(".stop-card");
    if (card) selectStop(card.dataset.id, true);
  });

  const _ua = navigator.userAgent || "";
  const isRestrictedViewer = /MicroMessenger|QQ\/|Weibo|DingTalk|Lark|; wv\)/i.test(_ua);
  const isMobileUA = /Android|iPhone|iPad|iPod|Mobile/i.test(_ua) || isRestrictedViewer;
  const isAndroidChromium = /Android/i.test(_ua) && /Chrome\/|EdgA\//i.test(_ua) && !isRestrictedViewer && !/MiuiBrowser|HuaweiBrowser|HeyTapBrowser|VivoBrowser|Quark|UCBrowser|baiduboxapp/i.test(_ua);
  const _MAP_LINK_RE = /^https:\/\/(www\.google\.com\/maps|maps\.apple\.com|uri\.amap\.com)/i;
  const _mapLinkTarget = isMobileUA ? "" : ' target="_blank" rel="noopener"';
  function mapLinkHref(url) {
    const u = String(url || "");
    if (isAndroidChromium && /^https:\/\/www\.google\.com\/maps\//i.test(u)) {
      return `intent://${u.replace(/^https:\/\//i, "")}#Intent;scheme=https;package=com.google.android.apps.maps;S.browser_fallback_url=${encodeURIComponent(u)};end`;
    }
    return u;
  }
  function adaptMobileMapLinks(root) {
    if (!root || !isMobileUA) return;
    for (const a of (root.querySelectorAll ? root.querySelectorAll("a[href]") : [])) {
      const curHref = a.dataset.webUrl || a.getAttribute("href") || "";
      if (!_MAP_LINK_RE.test(curHref)) continue;
      if (!a.dataset.webUrl) a.dataset.webUrl = curHref;
      a.removeAttribute("target");
      const nextHref = mapLinkHref(curHref);
      if (nextHref !== curHref) a.setAttribute("href", nextHref);
    }
  }
  if (map) map.on("popupopen", ev => adaptMobileMapLinks(ev.popup && ev.popup.getElement ? ev.popup.getElement() : null));

  renderPills();
  render();
})();
"""

    def _csp_sha256(script_inner: str) -> str:
        return "sha256-" + base64.b64encode(hashlib.sha256(script_inner.encode("utf-8")).digest()).decode("ascii")

    script_hashes: list[str] = []
    m_leaf = re.match(r"^<script>(.*)</script>$", leaflet_js_tag, flags=re.S)
    if m_leaf:
        script_hashes.append(f"'{_csp_sha256(m_leaf.group(1))}'")
    script_hashes.append(f"'{_csp_sha256(inline_js)}'")
    csp_content = (
        "default-src 'none'; "
        f"script-src {' '.join(script_hashes)}; "
        "style-src 'unsafe-inline'; "
        "img-src 'self' data: blob: https://server.arcgisonline.com; "
        "font-src data:; "
        "connect-src 'none'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="{csp_content.replace('&', '&amp;').replace('"', '&quot;')}">
<title>{_e(trip.get("title", "路线互动图"))} · 互动地图</title>
{leaflet_css_tag}
<style>
:root {{
  --paper: {pal.get("paper", "#FAF8F5")};
  --surface: {pal.get("surface", "#FFFFFF")};
  --surface-soft: {pal.get("surface_soft", "#F3EFEA")};
  --ink: {pal.get("ink", "#17191C")};
  --ink-soft: {pal.get("ink_soft", "#474B52")};
  --muted: {pal.get("muted", "#767A82")};
  --hairline: {pal.get("hairline", "#E5DFD6")};
  --primary: {pal.get("primary", "#1E3246")};
  --accent: {pal.get("accent", "#B93B2C")};
  --accent-soft: {pal.get("accent_soft", "#FDF0EE")};
  --serif: "Songti SC", "Noto Serif SC", "Source Han Serif SC", "STZhongsong", Georgia, serif;
  --sans: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
  --shadow: 0 8px 28px rgba(23, 25, 28, 0.08);
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ height: 100%; width: 100%; overflow: hidden; background: var(--paper); color: var(--ink); font-family: var(--sans); -webkit-font-smoothing: antialiased; }}
.shell {{ display: grid; grid-template-columns: 400px 1fr; height: 100dvh; width: 100vw; }}
.sidebar {{ display: flex; flex-direction: column; height: 100%; background: var(--paper); border-right: 1px solid var(--hairline); z-index: 20; overflow: hidden; }}
.mast {{ padding: 20px 22px 14px; border-bottom: 1px solid var(--hairline); background: var(--surface); }}
.eyebrow {{ display: flex; justify-content: space-between; align-items: center; font-size: 11px; letter-spacing: 0.14em; text-transform: uppercase; color: var(--muted); font-weight: 600; margin-bottom: 6px; }}
.rev-pill {{ background: var(--surface-soft); color: var(--primary); padding: 2px 8px; border-radius: 999px; letter-spacing: 0.04em; font-variant-numeric: tabular-nums; }}
.mast h1 {{ font-family: var(--serif); font-size: 22px; line-height: 1.25; letter-spacing: -0.02em; color: var(--ink); }}
.mast p {{ font-size: 13px; color: var(--ink-soft); margin-top: 5px; line-height: 1.5; }}
.controls {{ padding: 12px 18px; display: flex; flex-direction: column; gap: 10px; border-bottom: 1px solid var(--hairline); background: rgba(255,255,255,0.75); }}
.day-pills {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.pill {{ border: 1px solid var(--hairline); background: var(--surface); color: var(--ink-soft); border-radius: 999px; padding: 5px 12px; font-size: 12.5px; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: all 0.16s ease; }}
.pill:hover {{ border-color: var(--primary); color: var(--ink); }}
.pill.active {{ background: var(--primary); border-color: var(--primary); color: #fff; }}
.pill .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
.toggles {{ display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--muted); }}
.toggle-btn {{ border: 1px solid var(--hairline); background: var(--surface); color: var(--ink-soft); border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; cursor: pointer; }}
.toggle-btn[aria-pressed="true"] {{ background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }}
.list {{ flex: 1; overflow-y: auto; padding: 14px 16px 28px; display: flex; flex-direction: column; gap: 12px; }}
.alert-box {{ background: var(--accent-soft); border: 1px solid rgba(185,59,44,0.22); border-radius: 12px; padding: 10px 13px; font-size: 12px; color: var(--accent); line-height: 1.55; }}
.alert-box strong {{ display: block; margin-bottom: 3px; }}
.day-header {{ display: flex; align-items: baseline; justify-content: space-between; margin-top: 4px; padding: 0 2px; }}
.day-header h2 {{ font-family: var(--serif); font-size: 16px; color: var(--ink); }}
.day-header span {{ font-size: 11.5px; color: var(--muted); }}
.stop-card {{ background: var(--surface); border: 1px solid var(--hairline); border-radius: 14px; padding: 12px 14px; cursor: pointer; transition: transform 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease; }}
.stop-card:hover {{ transform: translateY(-1px); box-shadow: 0 6px 18px rgba(23,25,28,0.06); border-color: #CFC7BA; }}
.stop-card.selected {{ border-color: var(--primary); box-shadow: 0 0 0 2px rgba(30,50,70,0.12); }}
.stop-card.optional {{ border-style: dashed; background: #FCFAF8; }}
.stop-top {{ display: flex; align-items: flex-start; gap: 10px; }}
.stop-num {{ flex: none; width: 24px; height: 24px; border-radius: 50%; color: #fff; font-size: 11.5px; font-weight: 700; display: grid; place-items: center; font-variant-numeric: tabular-nums; margin-top: 1px; }}
.stop-card.optional .stop-num {{ background: #fff !important; border: 1.8px dashed var(--accent); color: var(--accent); }}
.stop-title-wrap {{ flex: 1; min-width: 0; }}
.stop-title {{ font-size: 14px; font-weight: 700; color: var(--ink); line-height: 1.35; }}
.stop-local {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
.stop-time {{ flex: none; font-size: 11.5px; font-weight: 700; color: var(--primary); font-variant-numeric: tabular-nums; background: var(--surface-soft); padding: 2px 7px; border-radius: 6px; }}
.stop-desc {{ font-size: 12.5px; color: var(--ink-soft); line-height: 1.55; margin-top: 8px; }}
.stop-tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
.tag {{ font-size: 11px; padding: 2px 8px; border-radius: 6px; font-weight: 600; }}
.tag.deadline {{ background: var(--accent-soft); color: var(--accent); }}
.tag.status {{ background: var(--surface-soft); color: var(--primary); }}
.tag.leg {{ background: #EEF3F6; color: #274A60; }}
.nav-row {{ display: flex; gap: 8px; margin-top: 9px; }}
.nav-link {{ font-size: 11.5px; font-weight: 600; color: var(--primary); text-decoration: none; background: var(--surface-soft); padding: 4px 10px; border-radius: 8px; }}
.nav-link:hover {{ background: var(--primary); color: #fff; }}
.map-stage {{ position: relative; width: 100%; height: 100%; background: #F4F1EA; }}
#map {{ width: 100%; height: 100%; background: #F4F1EA; }}
.leaflet-tile-pane.editorial-tint {{ filter: saturate(0.52) contrast(0.96) brightness(1.03) sepia(0.08); }}
.tile-switch {{ position: absolute; top: 14px; right: 14px; z-index: 550; display: flex; gap: 5px; background: rgba(255,255,255,0.92); backdrop-filter: blur(10px); border: 1px solid var(--hairline); border-radius: 10px; padding: 4px; box-shadow: var(--shadow); }}
.tile-btn {{ border: 0; background: transparent; color: var(--ink-soft); font-size: 11.5px; font-weight: 700; padding: 5px 10px; border-radius: 7px; cursor: pointer; }}
.tile-btn.active {{ background: var(--primary); color: #fff; }}
.map-note {{ position: absolute; bottom: 16px; left: 16px; z-index: 500; background: rgba(255,255,255,0.92); backdrop-filter: blur(10px); border: 1px solid var(--hairline); border-radius: 10px; padding: 7px 12px; font-size: 11.5px; color: var(--ink-soft); box-shadow: var(--shadow); pointer-events: none; }}
.offline-banner {{ position: absolute; top: 16px; left: 50%; transform: translateX(-50%); z-index: 600; background: rgba(23,25,28,0.88); color: #fff; padding: 8px 16px; border-radius: 999px; font-size: 12px; display: none; }}
.pin-dot {{ width: 26px; height: 26px; border-radius: 50%; color: #fff; font: 700 11px/26px var(--sans); text-align: center; border: 2.5px solid #fff; box-shadow: 0 3px 10px rgba(0,0,0,0.24); }}
.pin-dot.opt {{ background: #fff !important; border-style: dashed; }}
.leaflet-popup-content-wrapper {{ border-radius: 14px !important; box-shadow: var(--shadow) !important; }}
.leaflet-popup-content {{ margin: 13px 15px !important; font-family: var(--sans); line-height: 1.5; }}
@media (max-width: 860px) {{
  .shell {{ grid-template-columns: 1fr; grid-template-rows: 46dvh 54dvh; }}
  .map-stage {{ order: -1; }}
  .sidebar {{ border-right: 0; border-top: 1px solid var(--hairline); }}
  .mast {{ padding: 12px 16px 10px; }}
  .mast h1 {{ font-size: 18px; }}
}}
</style>
</head>
<body>
<div class="shell">
  <aside class="sidebar">
    <header class="mast">
      <div class="eyebrow"><span>INTERACTIVE ROUTE ATLAS</span><span class="rev-pill">{_e(trip.get("revision", "v1"))}</span></div>
      <h1>{_e(trip.get("title", "旅行互动路线图"))}</h1>
      {f'<p>{_e(trip.get("subtitle"))}</p>' if trip.get("subtitle") else ''}
    </header>
    <div class="controls">
      <div class="day-pills" id="day-pills"></div>
      <div class="toggles">
        <span id="route-summary">点击编号查看详情与导航</span>
        <button type="button" class="toggle-btn" id="opt-toggle" aria-pressed="true">显示虚线备选</button>
      </div>
    </div>
    <div class="list" id="stop-list"></div>
  </aside>
  <main class="map-stage">
    <div class="tile-switch" id="tile-switch">
      <button type="button" class="tile-btn active" data-layer="offline">离线底图</button>
      <button type="button" class="tile-btn" data-layer="esri">编辑浅灰 (联网)</button>
      <button type="button" class="tile-btn" data-layer="osm">街道详图 (联网)</button>
    </div>
    <div class="offline-banner" id="offline-banner">当前为本地离线底图（默认零联网；点击右上角可手动切在线瓦片）</div>
    <div id="map"></div>
    <div class="map-note">实线 = 主线站序示意 · 虚线 = 可选支线 · 点击点位可一键跳转高德 / Google 导航</div>
  </main>
</div>
<script id="trip-data" type="application/json">{payload_json}</script>
{leaflet_js_tag}
<script>{inline_js}</script>
</body>
</html>
"""
