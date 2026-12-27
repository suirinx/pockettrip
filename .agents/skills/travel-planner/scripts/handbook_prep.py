"""Preparation page, destination brief (P0-E), flights, pass breakeven, solo tools, and Rescue Card."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
import re
from typing import Any

from boundary import sanitize_public_text, sanitize_public_url
from flight_utils import public_status_links
from geo_nav import place_nav_links
from handbook_media import (
    _ASSETS_DIR,
    _e,
    _e_safe,
    _ic,
    _sanitize_text_urls,
    _strip_url_query,
)
from schema_model import day_stay
from stop_policy import normalize_budget_items, safe_public_entity_token
from time_calc import parse_iso_date
from trip_identity import resolve_trip_identity

_PHONE_EXTRACT_RE = re.compile(r"(?:\+\d{1,3}[\s\-]?)?(?:\(?\d{1,4}\)?[\s\-]?){1,4}\d{2,4}|\b\d{3,4}\b")
_PHONE_SPLIT_RE = re.compile(r"\s*(?:/|／|、|,|，|;|；|\||或|\bor\b)\s*", re.I)
_PHONE_AMBIGUOUS_RE = re.compile(r"(?:转|分机|内线|ext\.?|extension|#|按\s*\d)", re.I)
_SINGLE_PHONE_STRICT_RE = re.compile(r"^\+?[0-9][0-9\s\-()]{1,22}[0-9]$|^\d{3,4}$")

_AIRPORT_KW_RE = re.compile(r"(?:机场|空港|羽田|成田|关西|新千岁|浦东|虹桥|白云|首都|大兴|Airport|Terminal|\b(?:HND|NRT|KIX|ICN|SIN|HKG|TPE|PVG|PEK|PKX|CAN)\b|\bT[1-5]\b)", re.I)
_DEPARTURE_STAY_RE = re.compile(r"(?:免回酒店|直赴|直飞|候机飞|无住宿|返程直达|归国)")
_AIRPORT_NAME_TO_IATA: tuple[tuple[str, str], ...] = (
    ("羽田", "HND"), ("haneda", "HND"),
    ("成田", "NRT"), ("narita", "NRT"),
    ("关西", "KIX"), ("関西", "KIX"), ("kansai", "KIX"),
    ("新千岁", "CTS"), ("新千歳", "CTS"), ("chitose", "CTS"),
    ("福冈机场", "FUK"), ("福岡空港", "FUK"),
    ("中部国际", "NGO"), ("中部国際", "NGO"),
    ("那霸机场", "OKA"), ("那覇空港", "OKA"),
    ("仁川", "ICN"), ("incheon", "ICN"),
    ("金浦", "GMP"), ("gimpo", "GMP"),
    ("樟宜", "SIN"), ("changi", "SIN"),
    ("桃园", "TPE"), ("桃園", "TPE"), ("taoyuan", "TPE"),
    ("香港国际机场", "HKG"), ("香港國際機場", "HKG"),
    ("浦东", "PVG"), ("pudong", "PVG"),
    ("虹桥", "SHA"), ("hongqiao", "SHA"),
    ("大兴", "PKX"), ("daxing", "PKX"),
    ("首都国际机场", "PEK"), ("首都机场", "PEK"),
    ("白云机场", "CAN"), ("白雲", "CAN"),
    ("天府机场", "TFU"), ("双流机场", "CTU"),
)
_AIRPORTS_CATALOG_CACHE: dict[str, dict[str, Any]] | None = None


def _load_airports_catalog() -> dict[str, dict[str, Any]]:
    global _AIRPORTS_CATALOG_CACHE
    if _AIRPORTS_CATALOG_CACHE is None:
        p = _ASSETS_DIR / "airports.min.json"
        try:
            raw = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
            _AIRPORTS_CATALOG_CACHE = raw if isinstance(raw, dict) else {}
        except Exception:
            _AIRPORTS_CATALOG_CACHE = {}
    return _AIRPORTS_CATALOG_CACHE


def _infer_iata_from_text(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    catalog = _load_airports_catalog()
    low = raw.lower()
    for kw, code in _AIRPORT_NAME_TO_IATA:
        if kw in low and code in catalog:
            return code
    for m in re.finditer(r"\b([A-Z]{3})\b", raw):
        code = m.group(1)
        if code in catalog:
            return code
    return ""


def _flight_dep_date(f: dict[str, Any]) -> str:
    raw_d = str(f.get("dep_date") or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_d):
        return raw_d
    dep_l = str(f.get("dep_local") or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", dep_l)
    return m.group(1) if m else ""


def _flight_dep_sort_key(f: dict[str, Any], idx: int) -> tuple[int, float, int]:
    dep_l = str(f.get("dep_local") or "").strip()
    if dep_l:
        try:
            dt = datetime.fromisoformat(dep_l.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (2, dt.timestamp(), idx)
        except ValueError:
            pass
    dd = _flight_dep_date(f)
    if dd:
        try:
            dt = datetime.fromisoformat(dd + "T00:00:00+00:00")
            return (1, dt.timestamp(), idx)
        except ValueError:
            pass
    return (0, 0.0, idx)


def _finite_coord(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def _single_tel_href(raw: Any) -> str:
    txt = str(raw or "").strip()
    if not txt or _PHONE_AMBIGUOUS_RE.search(txt):
        return ""
    if not _SINGLE_PHONE_STRICT_RE.match(txt):
        return ""
    cleaned = re.sub(r"[^0-9+]", "", txt)
    if cleaned.count("+") > 1 or ("+" in cleaned and not cleaned.startswith("+")):
        return ""
    digits_only = re.sub(r"\D", "", cleaned)
    if not (3 <= len(digits_only) <= 16):
        return ""
    return f"tel:{cleaned}"


def _split_tel_candidates(raw: Any) -> list[tuple[str, str]]:
    """Split multi-number strings like '110 / 119' into independent (display, tel:href) pairs.

    Ambiguous strings (extensions like '03-1234-5678 转 102' or free prose) return [] so callers
    render them as static non-clickable text instead of concatenating digits into a broken tel: URI.
    """
    txt = str(raw or "").strip()
    if not txt or _PHONE_AMBIGUOUS_RE.search(txt):
        return []
    parts = [p.strip() for p in _PHONE_SPLIT_RE.split(txt) if p.strip()]
    if not parts:
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for part in parts:
        href = _single_tel_href(part)
        if not href:
            return []
        if href not in seen:
            seen.add(href)
            out.append((part, href))
    return out


def _tel_href(raw: Any) -> str:
    """Return a single unambiguous tel: URI, or '' for multi-number / ambiguous inputs."""
    cands = _split_tel_candidates(raw)
    return cands[0][1] if len(cands) == 1 else ""


def solo_tools_dialog(tax_fx: dict[str, Any]) -> str:
    """Solo 2-in-1 offline drawer: 「记一笔」 personal ledger + 「汇率退税」 calculator (zero PII, zero split)."""
    local = _e(tax_fx.get("local_currency") or "CNY")
    base = _e(tax_fx.get("base_currency") or "CNY")
    same = local == base
    cats = "".join(
        f'<button type="button" class="sl-cat" role="radio" aria-checked="{"true" if c == "餐饮" else "false"}" '
        f'tabindex="{"0" if c == "餐饮" else "-1"}" data-cat="{c}">{c}</button>'
        for c in ("餐饮", "交通", "住宿", "门票", "购物", "其他")
    )
    tips = "".join(
        f'<button type="button" class="sl-cat tip-chip" data-tip="{p}" aria-pressed="{"true" if p == 0 else "false"}">{p}%</button>'
        for p in (0, 10, 15, 18, 20)
    )
    cur_seg = "" if same else (
        '<div class="seg" role="group" aria-label="记账币种">'
        f'<button type="button" id="sl-cur-local" data-cur="local" aria-pressed="true">{local} 当地币</button>'
        f'<button type="button" id="sl-cur-base" data-cur="base" aria-pressed="false">{base} 本币</button></div>'
    )
    return f"""<dialog class="app-modal" id="solo-tools-modal" aria-labelledby="solo-tools-title">
  <div class="modal-head"><strong id="solo-tools-title">随身工具</strong><button type="button" class="modal-close" id="solo-tools-close" data-close-modal="solo-tools-modal" aria-label="关闭随身工具">{_ic("close", 15)}</button></div>
  <div class="solo-tabs" role="tablist" aria-label="随身工具分页">
    <button type="button" class="solo-tab" role="tab" id="solo-tab-ledger" aria-selected="true" aria-controls="solo-panel-ledger" tabindex="0">{_ic("wallet", 14)}<span>记一笔</span></button>
    <button type="button" class="solo-tab" role="tab" id="solo-tab-fx" aria-selected="false" aria-controls="solo-panel-fx" tabindex="-1">{_ic("swap", 14)}<span>汇率退税</span></button>
  </div>
  <div class="solo-body">
    <section class="solo-panel" role="tabpanel" id="solo-panel-ledger" aria-labelledby="solo-tab-ledger">
      <div class="sl-storage-warn" id="sl-storage-warn" role="alert" hidden></div>
      <button type="button" class="btn-ghost" id="sl-export-raw" hidden>{_ic("download", 13)}<span>导出原始备份</span></button>
      <div class="sl-sum" id="sl-summary" aria-live="polite">
        <div class="sl-sum-top"><span class="sl-sum-label">净支出</span><span class="sl-net" id="sl-net-base">{base} 0</span></div>
        <div class="sl-sub" id="sl-net-local"></div>
        <div class="sl-bar" id="sl-budget-bar" aria-hidden="true"><i></i></div>
        <div class="sl-sub" id="sl-budget-txt"></div>
      </div>
      <form class="sl-form" id="sl-form" novalidate>
        <div class="sl-row">
          <input class="solo-input" id="sl-amount" name="amount" type="text" inputmode="decimal" autocomplete="off" placeholder="金额" aria-label="金额" aria-describedby="sl-error">
          {cur_seg}
        </div>
        <div class="sl-row">
          <div class="seg kind" role="group" aria-label="收支类型">
            <button type="button" id="sl-kind-expense" data-kind="expense" aria-pressed="true">支出</button>
            <button type="button" id="sl-kind-refund" data-kind="refund" aria-pressed="false">退款</button>
          </div>
          <select class="solo-input txt" id="sl-refund-target" aria-label="退款对应的原支出" hidden></select>
        </div>
        <div class="sl-row" id="sl-refund-fx-row" hidden>
          <span class="sl-chip" id="sl-refund-cur-badge"></span>
          <input class="solo-input txt" id="sl-refund-base-actual" name="refund_base_actual" type="text" inputmode="decimal" autocomplete="off" placeholder="实际到账本币（可选，默认按原汇率）" aria-label="实际到账本币（可选）">
        </div>
        <p class="sl-sub" id="sl-refund-fx-hint" hidden></p>
        <div class="sl-cats-pick" id="sl-cats-pick" role="radiogroup" aria-label="分类">{cats}</div>
        <div class="sl-row">
          <input class="solo-input txt" id="sl-note" name="note" type="text" maxlength="60" autocomplete="off" placeholder="备注（可选）" aria-label="备注">
          <button type="submit" class="btn-solid sm" id="sl-add">{_ic("check", 14)}<span>记一笔</span></button>
        </div>
        <p class="sl-err" id="sl-error" role="alert"></p>
      </form>
      <div class="sl-breakdown" id="sl-cats"></div>
      <div class="sl-section-h"><span>明细 <small id="sl-count">0</small></span></div>
      <ul class="sl-list" id="sl-list"></ul>
      <div class="sl-io">
        <button type="button" class="btn-ghost" id="sl-export">{_ic("download", 13)}<span>导出草稿 JSON</span></button>
        <button type="button" class="btn-ghost" id="sl-export-pack">{_ic("luggage", 13)}<span>导出旅途回家包</span></button>
        <button type="button" class="btn-ghost" id="sl-import">{_ic("layers", 13)}<span>导入 / 恢复草稿</span></button>
        <input type="file" id="sl-import-file" accept="application/json,.json" hidden>
      </div>
      <p class="tf-rule">仅存本机浏览器；草稿 solo-ledger-draft.json 可用 merge-ledger 并入，完整回家包 trip-pack.json 可用 travel_cli.py home 一键复盘归档。</p>
    </section>
    <section class="solo-panel" role="tabpanel" id="solo-panel-fx" aria-labelledby="solo-tab-fx" hidden>
      <div class="fx-rate-row">
        <label for="fx-rate">1 {local} =</label>
        <input class="solo-input" id="fx-rate" type="text" inputmode="decimal" autocomplete="off" placeholder="请输入汇率" aria-describedby="fx-asof">
        <span>{base}</span>
        <button type="button" class="sl-mini" id="fx-reset">恢复默认</button>
      </div>
      <p class="fx-meta" id="fx-asof"></p>
      <div class="fx-pair">
        <div class="fx-field"><label for="fx-local">{local}</label><input class="solo-input" id="fx-local" type="text" inputmode="decimal" autocomplete="off" placeholder="0"></div>
        <span class="fx-swap" aria-hidden="true">{_ic("swap", 16)}</span>
        <div class="fx-field"><label for="fx-base">{base}</label><input class="solo-input" id="fx-base" type="text" inputmode="decimal" autocomplete="off" placeholder="0"></div>
      </div>
      <h3 class="sl-section-h">免税实际到手价</h3>
      <div class="sl-row">
        <input class="solo-input" id="tf-price" type="text" inputmode="decimal" autocomplete="off" placeholder="货架价 {local}" aria-label="货架价（{local}）">
        <div class="seg" role="group" aria-label="标价是否含税">
          <button type="button" id="tf-mode-incl" data-tfmode="incl" aria-pressed="true">含税价</button>
          <button type="button" id="tf-mode-excl" data-tfmode="excl" aria-pressed="false">未税价</button>
        </div>
      </div>
      <p class="tf-status" id="tf-status" aria-live="polite">输入货架价即可判断是否达免税门槛</p>
      <dl class="tf-result" id="tf-result">
        <dt>含税价</dt><dd id="tf-incl">—</dd>
        <dt>消费税</dt><dd id="tf-tax">—</dd>
        <dt>手续费</dt><dd id="tf-fee">—</dd>
        <dt>实际退税</dt><dd id="tf-refund">—</dd>
        <dt>实际到手价</dt><dd class="tf-strong" id="tf-net">—</dd>
      </dl>
      <p class="tf-rule" id="tf-rule"></p>
      <h3 class="sl-section-h">小费 / 服务费速算</h3>
      <div class="sl-row">
        <input class="solo-input" id="tip-bill" type="text" inputmode="decimal" autocomplete="off" placeholder="账单 {local}" aria-label="账单金额（{local}）">
      </div>
      <div class="tip-chips" role="group" aria-label="小费比例">{tips}</div>
      <p class="tip-out" id="tip-out" aria-live="polite">—</p>
      <p class="tf-rule" id="tip-rule"></p>
      <div class="sl-io" style="margin-top:10px">
        <button type="button" class="btn-solid sm" id="fx-to-ledger">{_ic("wallet", 13)}<span>填入记一笔</span></button>
      </div>
    </section>
  </div>
</dialog>"""


def render_destination_brief(trip: dict[str, Any], *, as_of: date | None = None) -> str:
    """Render optional compact offline destination quick-reference card inside #prep (P0-E hardened)."""
    brief = trip.get("destination_brief")
    if not isinstance(brief, dict):
        return ""

    visa_rule = _sanitize_text_urls(brief.get("visa_rule") or "").strip()
    power_plug = _sanitize_text_urls(brief.get("power_plug_voltage") or "").strip()
    payment_ratio = _sanitize_text_urls(brief.get("payment_ratio") or "").strip()
    sim_note = _sanitize_text_urls(brief.get("sim_esim_note") or "").strip()
    emergencies = brief.get("emergency_numbers") if isinstance(brief.get("emergency_numbers"), list) else []
    embassy = brief.get("embassy_contact")

    if not any((visa_rule, power_plug, payment_ratio, sim_note, emergencies, embassy)):
        return ""

    today_d = as_of if isinstance(as_of, date) else date.today()
    valid_until_raw = str(brief.get("valid_until") or "").strip()
    valid_until_d = parse_iso_date(valid_until_raw)
    is_stale = bool(valid_until_d is not None and valid_until_d < today_d)
    days = trip.get("days") or []
    brief_zone = str(brief.get("zone") or (days[0].get("zone") if days and isinstance(days[0], dict) else "") or "").strip()

    stale_badge = (
        f'<span class="brief-stale-badge" data-brief-stale-badge="1">'
        f'{_ic("alert", 13)}<span>信息已过有效期（至 {_e(valid_until_d.isoformat())}）· 出行前请复核</span></span>'
        if is_stale
        else ""
    )

    sos_pills: list[str] = []
    embassy_notes: list[str] = []
    for item in emergencies:
        if isinstance(item, dict):
            label = _sanitize_text_urls(item.get("label") or item.get("name") or "急救").strip()
            num = str(item.get("number") or item.get("tel") or item.get("phone") or "").strip()
            note = _sanitize_text_urls(item.get("note") or "").strip()
            cands = _split_tel_candidates(num)
            if cands:
                note_h = f' <small>{_e(note)}</small>' if note else ""
                for idx_c, (disp_num, href) in enumerate(cands):
                    pill_note = note_h if idx_c == len(cands) - 1 else ""
                    sos_pills.append(
                        f'<a class="brief-tel-pill" href="{_e(href)}" aria-label="拨打 {_e(label)} {_e(disp_num)}">'
                        f'{_ic("phone", 13)}<span>{_e(label)}</span><b translate="no">{_e(disp_num)}</b>{pill_note}</a>'
                    )
            elif label or num:
                text_static = " ".join(filter(None, (label, _sanitize_text_urls(num), note)))
                sos_pills.append(f'<span class="brief-tel-pill is-static">{_ic("phone", 13)}<span>{_e(text_static)}</span></span>')
        elif isinstance(item, str) and item.strip():
            raw_s = _sanitize_text_urls(item).strip()
            if not raw_s:
                continue
            direct_cands = _split_tel_candidates(raw_s)
            if direct_cands:
                for disp_num, href in direct_cands:
                    sos_pills.append(
                        f'<a class="brief-tel-pill" href="{_e(href)}" aria-label="拨打急救电话 {_e(disp_num)}">'
                        f'{_ic("phone", 13)}<span>急救</span><b translate="no">{_e(disp_num)}</b></a>'
                    )
            elif _PHONE_AMBIGUOUS_RE.search(raw_s):
                sos_pills.append(f'<span class="brief-tel-pill is-static">{_ic("phone", 13)}<span>{_e(raw_s)}</span></span>')
            else:
                m_tail = re.match(r"^(.*?)\s*([+0-9][0-9\s\-()\/／、,;；|]+)$", raw_s)
                tail_cands = _split_tel_candidates(m_tail.group(2)) if m_tail else []
                if m_tail and tail_cands:
                    lbl = m_tail.group(1).strip(" ：:-·()（）") or "急救"
                    for disp_num, href in tail_cands:
                        sos_pills.append(
                            f'<a class="brief-tel-pill" href="{_e(href)}" aria-label="拨打 {_e(lbl)} {_e(disp_num)}">'
                            f'{_ic("phone", 13)}<span>{_e(lbl)}</span><b translate="no">{_e(disp_num)}</b></a>'
                        )
                else:
                    sos_pills.append(f'<span class="brief-tel-pill is-static">{_ic("phone", 13)}<span>{_e(raw_s)}</span></span>')

    if isinstance(embassy, dict):
        ename = _sanitize_text_urls(embassy.get("name") or "使领馆领保").strip()
        ephone = str(embassy.get("phone") or embassy.get("tel") or embassy.get("number") or "").strip()
        eaddr = _sanitize_text_urls(embassy.get("address") or "").strip()
        enote = _sanitize_text_urls(embassy.get("note") or "").strip()
        ecands = _split_tel_candidates(ephone)
        if ecands:
            for disp_num, href in ecands:
                sos_pills.append(
                    f'<a class="brief-tel-pill is-embassy" href="{_e(href)}" aria-label="拨打 {_e(ename)} {_e(disp_num)}">'
                    f'{_ic("phone", 13)}<span>{_e(ename)}</span><b translate="no">{_e(disp_num)}</b></a>'
                )
        elif ephone:
            sos_pills.append(
                f'<span class="brief-tel-pill is-embassy is-static">{_ic("phone", 13)}'
                f'<span>{_e(ename)} {_e(_sanitize_text_urls(ephone))}</span></span>'
            )
        extra = " · ".join(filter(None, (eaddr, enote)))
        if extra:
            embassy_notes.append(f"{ename}：{extra}")
        elif not ephone and ename:
            embassy_notes.append(ename)
    elif isinstance(embassy, str) and embassy.strip():
        es = _sanitize_text_urls(embassy).strip()
        if es:
            if not _PHONE_AMBIGUOUS_RE.search(es):
                seen_nums: set[str] = set()
                for m in _PHONE_EXTRACT_RE.finditer(es):
                    num = m.group(0).strip()
                    href = _single_tel_href(num)
                    if href and href not in seen_nums:
                        seen_nums.add(href)
                        sos_pills.append(
                            f'<a class="brief-tel-pill is-embassy" href="{_e(href)}" aria-label="拨打使领馆电话 {_e(num)}">'
                            f'{_ic("phone", 13)}<span>使领馆</span><b translate="no">{_e(num)}</b></a>'
                        )
            embassy_notes.append(es)

    sos_block = ""
    if sos_pills or embassy_notes:
        note_html = "".join(f'<p class="brief-sos-note">{_e(n)}</p>' for n in embassy_notes)
        sos_block = (
            '<div class="brief-sos" id="prep-brief-sos">'
            f'<div class="brief-tile-head">{_ic("phone", 14)}<span>急救与使领馆一键拨号</span></div>'
            + (f'<div class="brief-tel-row">{"".join(sos_pills)}</div>' if sos_pills else "")
            + note_html
            + "</div>"
        )

    tiles: list[str] = []
    for icon, label, val in (
        ("shield", "入境与签证要点", visa_rule),
        ("plug", "插座与电压", power_plug),
        ("credit-card", "现金 / 刷卡比例", payment_ratio),
        ("wifi", "SIM / eSIM 与联网", sim_note),
    ):
        if val:
            tiles.append(
                f'<div class="brief-tile">'
                f'<div class="brief-tile-head">{_ic(icon, 14)}<span>{label}</span></div>'
                f'<p>{_e(val)}</p></div>'
            )

    source_raw = str(brief.get("source") or "").strip()
    verified_at = str(brief.get("verified_at") or "").strip()
    meta_bits: list[str] = []
    if source_raw:
        # P0-E: NEVER echo rejected private URLs as plain text!
        src_url = sanitize_public_url(source_raw, allow_nav_query=False)
        if src_url:
            meta_bits.append(f'来源：<a href="{_e(src_url)}" target="_blank" rel="noopener" class="inline-link">{_e(src_url)} ↗</a>')
        else:
            cleaned_src = sanitize_public_text(source_raw, allow_nav_query=False).strip()
            if cleaned_src:
                meta_bits.append(f"来源：{_e(cleaned_src)}")
    if verified_at:
        meta_bits.append(f"核实日：{_e(verified_at)}")
    if valid_until_raw:
        meta_bits.append(f"有效期至：{_e(valid_until_raw)}")
    meta_html = f'<div class="brief-meta">{" · ".join(meta_bits)}</div>' if meta_bits else ""

    vu_attr = f' data-valid-until="{_e(valid_until_d.isoformat())}"' if valid_until_d else ""
    zn_attr = f' data-brief-zone="{_e(brief_zone)}"' if brief_zone else ""
    return (
        f'<section class="sec-block" id="prep-brief" data-brief-stale="{"true" if is_stale else "false"}"{vu_attr}{zn_attr}>'
        f'<div class="brief-sec-head"><h2 class="sec-h">目的地行前速查</h2>{stale_badge}</div>'
        f'<div class="surface-pad brief-card">'
        f"{sos_block}"
        + (f'<div class="brief-grid">{"".join(tiles)}</div>' if tiles else "")
        + f"{meta_html}"
        f"</div></section>"
    )


def render_prep_flights(trip: dict[str, Any]) -> str:
    """Render compact public flight status quick-links strip inside #prep via flight_utils (zero query leakage)."""
    flights = [
        f for f in (trip.get("flights") or [])
        if isinstance(f, dict) and (f.get("flight_no") or f.get("dep_iata") or f.get("arr_iata"))
    ]
    if not flights:
        return ""

    pub_tid = resolve_trip_identity(trip).public_trip_id
    rows: list[str] = []
    for f_idx, f in enumerate(flights, 1):
        raw_fid = str(f.get("flight_id") or f.get("id") or f"flt-{f_idx:02d}").strip()
        fid = safe_public_entity_token(pub_tid, raw_fid, fallback=f"flt-{f_idx:02d}", prefix="flt")
        fno = _sanitize_text_urls(str(f.get("flight_no") or "")).strip().upper()
        carrier = _sanitize_text_urls(str(f.get("carrier") or "")).strip()
        dep_iata = str(f.get("dep_iata") or "").strip().upper()
        arr_iata = str(f.get("arr_iata") or "").strip().upper()
        dep_local = str(f.get("dep_local") or "").strip()
        arr_local = str(f.get("arr_local") or "").strip()
        dep_t = _sanitize_text_urls(f.get("dep_terminal") or "").strip()
        arr_t = _sanitize_text_urls(f.get("arr_terminal") or "").strip()
        bag = _sanitize_text_urls(f.get("baggage_summary") or "").strip()
        if not bag and isinstance(f.get("baggage"), dict) and f["baggage"].get("cabin_kg"):
            bag = f"随身行李限重 {f['baggage']['cabin_kg']} kg"
        status = _sanitize_text_urls(f.get("status") or "").strip()

        route_str = f"{dep_iata}{(' ' + dep_t) if dep_t else ''} → {arr_iata}{(' ' + arr_t) if arr_t else ''}".strip(" →")
        time_str = " → ".join(filter(None, (dep_local, arr_local)))
        head_title = " · ".join(filter(None, (fno or "航班", carrier)))

        pub = public_status_links(f)
        links: list[str] = []
        if pub.get("airline_official"):
            links.append(f'<a class="chip-btn primary-soft" href="{_e(pub["airline_official"])}" target="_blank" rel="noopener">航司官网 ↗</a>')
        if pub.get("flightaware"):
            links.append(f'<a class="chip-btn" href="{_e(pub["flightaware"])}" target="_blank" rel="noopener">FlightAware ↗</a>')
        if pub.get("umetrip"):
            links.append(f'<a class="chip-btn" href="{_e(pub["umetrip"])}" target="_blank" rel="noopener">航旅纵横 ↗</a>')
        if pub.get("variflight"):
            links.append(f'<a class="chip-btn" href="{_e(pub["variflight"])}" target="_blank" rel="noopener">飞常准 ↗</a>')

        sub_bits = [b for b in (route_str, time_str, bag) if b]
        status_chip = f'<span class="flt-status">{_e_safe(status)}</span>' if status else ""
        dep_date = _flight_dep_date(f)
        flown_chk = (
            f'<label class="flt-flown-lbl no-print" title="仅勾选已实际乘飞的航段，导出旅途回家包时计入实飞记录">'
            f'<input type="checkbox" data-flown-flight="{_e(fid)}" '
            f'data-flight-origin="{_e(dep_iata)}" data-flight-dest="{_e(arr_iata)}" '
            f'data-flight-dep-date="{_e(dep_date)}" data-flight-no="{_e(fno)}"><span>已实飞</span></label>'
        )
        rows.append(
            '<div class="flight-row">'
            '<div class="flt-info">'
            f'<div class="flt-title">{_ic("plane", 14)}<strong translate="no">{_e(head_title)}</strong>{status_chip}{flown_chk}</div>'
            + (f'<div class="flt-meta">{_e(" · ".join(sub_bits))}</div>' if sub_bits else "")
            + "</div>"
            f'<div class="flt-links">{"".join(links)}</div>'
            "</div>"
        )

    return (
        '<section class="sec-block" id="prep-flights">'
        '<h2 class="sec-h">航班与官方动态直达</h2>'
        '<div class="surface-pad flights-strip">'
        f'{"".join(rows)}'
        '<p class="flights-tip">仅含公开航班动态入口（不含 PNR/票号）。若遇延误或改签，可用本地 <code>travel_cli.py flight-delay</code> 或 <code>recheck --flight-delay</code> 重算末班车与入住衔接。</p>'
        "</div></section>"
    )


def _fmt_pass_money(minor: int | None, currency: str) -> str:
    if minor is None:
        return "未知"
    cur = str(currency or "").upper()
    zero_dec = {"JPY", "KRW", "TWD", "VND"}
    if cur in zero_dec:
        return f"{cur} {minor:,}"
    return f"{cur} {minor / 100:,.2f}"


def _pass_status_badge(side: dict[str, Any], label: str, cur: str) -> tuple[str, str]:
    st = str(side.get("status") or "unknown")
    if st in ("breakeven", "exact_breakeven"):
        net = side.get("net_minor")
        txt = f"{label}：回本" + (f"（省 {_fmt_pass_money(net, cur)}）" if isinstance(net, int) and net > 0 else "（恰好持平）")
        return "is-worth", txt
    if st == "loss":
        net = side.get("net_minor")
        txt = f"{label}：不划算" + (f"（亏 {_fmt_pass_money(abs(net), cur)}）" if isinstance(net, int) else "")
        return "is-loss", txt
    if st == "range":
        mn = side.get("min_covered_minor")
        txt = f"{label}：至少覆盖 {_fmt_pass_money(mn, cur)}（部分路段缺票价，待核实）"
        return "is-unknown", txt
    return "is-unknown", f"{label}：暂无法判断是否回本"


def render_pass_breakeven_fold(
    passes: list[dict[str, Any]],
    *,
    scope_id: str,
    title: str,
    extra_cls: str = "",
) -> str:
    """Render collapsed-by-default transit pass break-even card (renders NOTHING when passes empty)."""
    if not passes:
        return ""
    items_html: list[str] = []
    for p in passes:
        cur = str(p.get("currency") or "")
        price_str = _fmt_pass_money(p.get("price_minor"), cur)
        full_s = p.get("full") or {}
        core_s = p.get("core") or {}
        f_cls, f_txt = _pass_status_badge(full_s, "满配线", cur)
        c_cls, c_txt = _pass_status_badge(core_s, "核心线", cur)
        full_cov = _fmt_pass_money(full_s.get("covered_total_minor") if full_s.get("covered_total_minor") is not None else full_s.get("min_covered_minor"), cur)
        core_cov = _fmt_pass_money(core_s.get("covered_total_minor") if core_s.get("covered_total_minor") is not None else core_s.get("min_covered_minor"), cur)
        reasons = list(dict.fromkeys([*(full_s.get("reasons") or []), *(core_s.get("reasons") or [])]))
        items_html.append(
            '<div class="pass-item">'
            f'<div class="pass-item-head"><strong>{_e(p.get("name", "通票"))}</strong>'
            f'<span class="pass-price-chip">票价 {_e(price_str)}</span>'
            f'<span class="pass-verdict {f_cls}">{_e(f_txt)}</span>'
            f'<span class="pass-verdict {c_cls}">{_e(c_txt)}</span></div>'
            f'<div class="pass-compare-row"><span>满配线覆盖单程合计：{_e(full_cov)}</span><span>核心线覆盖单程合计：{_e(core_cov)}</span></div>'
            + (f'<div class="pass-note">{_e("；".join(reasons))}</div>' if reasons else "")
            + "</div>"
        )
    cls = f"pass-fold {extra_cls}".strip()
    return (
        f'<details class="{cls}" id="{_e(scope_id)}" data-pass-breakeven="1">'
        f'<summary>{_ic("route", 14)}<span>{_e(title)}（{len(passes)} 张通票回本线）</span>{_ic("chevron-down", 14, "fold-chev")}</summary>'
        f'<div class="pass-fold-body">{"".join(items_html)}</div>'
        f"</details>"
    )


def render_prep_page(
    trip: dict[str, Any],
    all_passes: list[dict[str, Any]],
    *,
    as_of: date | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Render #prep page (brief, flights, passes, packing, countdown, bookings, budget, sources)."""
    budget = trip.get("budget")
    budget_rows = ""
    norm_budget_items = normalize_budget_items(budget)
    if isinstance(budget, dict) and norm_budget_items:
        cur = budget.get("currency", "CNY")
        trs = "".join(
            f'<tr><td>{_e_safe(i.get("category", ""))}</td><td class="num">{_e_safe(i.get("estimate", ""))}</td><td>{_e_safe(i.get("note", ""))}</td></tr>'
            for i in norm_budget_items
        )
        budget_rows = (
            f'<section class="sec-block" id="prep-budget"><h2 class="sec-h">分项预算（{_e_safe(cur)} · {_e_safe(budget.get("scope", ""))}）</h2>'
            f'<div class="table-card"><table><thead><tr><th>项目</th><th class="num">预估</th><th>备注</th></tr></thead><tbody>{trs}</tbody></table></div></section>'
        )

    chk_items = trip.get("checklist") or []
    chk_html = ""
    if chk_items:
        rows = []
        for i, c in enumerate(chk_items):
            if not isinstance(c, dict):
                continue
            prio = str(c.get("priority") or "P1").upper()
            note_clean = _sanitize_text_urls(c.get("note") or "").strip()
            note_bit = f" · {_e(note_clean)}" if note_clean else ""
            rows.append(
                f'<label class="chk-row" data-prio="{_e(prio)}"><input type="checkbox" data-chk="c-{i}">'
                f'<div><strong><span class="prio-tag prio-{_e(prio.lower())}">{_e(prio)}</span>{_e_safe(c.get("task", ""))}</strong>'
                f'<small>{_e_safe(c.get("due", ""))}{note_bit}</small></div></label>'
            )
        chk_html = f'<section class="sec-block" id="prep-timeline"><h2 class="sec-h">行前倒计时办理</h2><div class="surface-list chk-list">{"".join(rows)}</div></section>'

    packing_groups = [g for g in (trip.get("packing") or []) if isinstance(g, dict) and g.get("items")]
    packing_html = ""
    if packing_groups:
        g_cards = []
        for gi, grp in enumerate(packing_groups):
            cat = grp.get("category") or f"分类 {gi + 1}"
            p_rows = []
            for ii, it in enumerate(grp.get("items") or []):
                if isinstance(it, str):
                    it = {"item": it}
                if not isinstance(it, dict) or not it.get("item"):
                    continue
                is_p0 = bool(it.get("essential")) or str(it.get("priority", "")).upper() == "P0"
                prio = "P0" if is_p0 else "P1"
                badge = '<span class="prio-tag prio-p0">必带</span>' if is_p0 else ""
                note_clean = _sanitize_text_urls(it.get("note") or "").strip()
                note_h = f'<small>{_e(note_clean)}</small>' if note_clean else ""
                p_rows.append(
                    f'<label class="chk-row pack-item" data-prio="{prio}" data-group="g-{gi}">'
                    f'<input type="checkbox" data-chk="p-{gi}-{ii}">'
                    f'<div><strong>{badge}{_e_safe(it["item"])}</strong>{note_h}</div></label>'
                )
            if p_rows:
                g_cards.append(
                    f'<article class="pack-card" data-pack-group="g-{gi}">'
                    f'<div class="pack-head"><h3>{_e_safe(cat)}</h3><span class="pack-stat" data-stat="g-{gi}">0/{len(p_rows)}</span></div>'
                    f'<div class="pack-list">{"".join(p_rows)}</div></article>'
                )
        if g_cards:
            packing_html = f'<section class="sec-block" id="prep-packing"><h2 class="sec-h">必带行李与随身物品清单</h2><div class="pack-grid">{"".join(g_cards)}</div></section>'

    bookings_list = [b for b in (trip.get("bookings") or []) if isinstance(b, dict)]
    bookings_html = ""
    if bookings_list:
        bcards = []
        for b in bookings_list:
            meta = " · ".join(
                filter(
                    None,
                    (
                        _sanitize_text_urls(b.get("when") or "").strip(),
                        _sanitize_text_urls(b.get("scope") or "").strip(),
                        _sanitize_text_urls(b.get("status") or "").strip(),
                    ),
                )
            )
            b_clean_url = _strip_url_query(b.get("url"))
            url_btn = f'<div class="card-foot-acts"><a href="{_e(b_clean_url)}" target="_blank" rel="noopener" class="inline-link">官方预约/购票入口 ↗</a></div>' if b_clean_url else ""
            bcards.append(
                f'<article class="info-card">'
                f'<div class="info-meta"><span class="prio-tag prio-p0">{_e_safe(b.get("requirement", "待核实"))}</span><em>{_e_safe(b.get("checked", ""))}</em></div>'
                f'<h3>{_e_safe(b.get("name", ""))}</h3>'
                f'<div class="meta-chip">{_e(meta)}</div>'
                f'<p>{_e_safe(b.get("action", ""))}</p>'
                + (f'<p class="act-by">办理时机：{_e_safe(b["action_by"])}</p>' if b.get("action_by") else "")
                + url_btn + "</article>"
            )
        bookings_html = f'<section class="sec-block" id="prep-bookings"><h2 class="sec-h">提前预约与购买清单</h2><div class="grid-2">{"".join(bcards)}</div></section>'

    sources = trip.get("sources") or []
    src_html = ""
    if sources:
        sli_parts: list[str] = []
        for s in sources:
            if not isinstance(s, dict):
                continue
            s_clean_url = _strip_url_query(s.get("url"))
            s_title = _sanitize_text_urls(s.get("title") or "").strip()
            s_label = s_title or s_clean_url
            if not s_label:
                continue
            sli_parts.append(
                '<li>'
                + (f'<a href="{_e(s_clean_url)}" target="_blank" rel="noopener">{_e(s_label)} ↗</a>' if s_clean_url else _e(s_label))
                + (f' <small>核实日：{_e(s["checked"])}</small>' if s.get("checked") else "")
                + '</li>'
            )
        if sli_parts:
            src_html = f'<section class="sec-block" id="prep-sources"><h2 class="sec-h">官方核实来源</h2><div class="surface-pad"><ol class="src-ol">{"".join(sli_parts)}</ol></div></section>'

    brief_html = render_destination_brief(trip, as_of=as_of)
    flights_html = render_prep_flights(trip)
    prep_passes_html = (
        f'<section class="sec-block" id="prep-passes">'
        f'<h2 class="sec-h">交通通票回本线</h2>'
        f'{render_pass_breakeven_fold(all_passes, scope_id="prep-pass-fold", title="展开查看全程通票回本对比")}'
        f"</section>"
        if all_passes
        else ""
    )

    prep_page = f"""
    <section id="prep" class="page" data-tab="prep">
      <header class="page-head">
        <div class="page-head-row">
          <h1>行前准备、必带行李与预约</h1>
          <div class="no-print" style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="btn-solid sm" id="btn-print-prep">{_ic("print", 14)}<span>打印当前页</span></button>
            <button type="button" class="btn-ghost sm" id="btn-print-all">{_ic("print", 14)}<span>打印全本行程</span></button>
          </div>
        </div>
        <p class="lede">勾选状态实时保存在本机浏览器中（完全离线可用）。</p>
        <div class="prep-jumps no-print">
          {'<a href="#prep-brief">目的地速查</a>' if brief_html else ''}
          {'<a href="#prep-flights">航班动态</a>' if flights_html else ''}
          {'<a href="#prep-passes">通票回本</a>' if prep_passes_html else ''}
          {'<a href="#prep-packing">必带行李</a>' if packing_html else ''}
          {'<a href="#prep-timeline">行前倒计时</a>' if chk_html else ''}
          {'<a href="#prep-bookings">提前预约</a>' if bookings_html else ''}
          {'<a href="#prep-budget">分项预算</a>' if budget_rows else ''}
          {'<a href="#prep-sources">官方来源</a>' if src_html else ''}
          <button type="button" class="prep-jump-tool" data-open-solo-tools aria-haspopup="dialog" aria-controls="solo-tools-modal">{_ic("wallet", 13)}<span>随身记账 · 汇率退税</span></button>
        </div>
      </header>
      <div class="progress-card no-print" id="prep-progress-card">
        <div class="prog-top">
          <strong id="prep-progress-txt">准备进度：加载中…</strong>
          <div class="prog-filters">
            <button type="button" class="pf-btn active" data-pfilter="all">全部</button>
            <button type="button" class="pf-btn" data-pfilter="todo">仅看未勾</button>
            <button type="button" class="pf-btn" data-pfilter="p0">仅看必带</button>
            <button type="button" class="pf-btn pf-reset" id="prep-reset-btn">清空勾选</button>
          </div>
        </div>
        <div class="prog-track"><div class="prog-bar" id="prep-progress-bar"></div></div>
      </div>
      <div class="empty-state" id="prep-empty-state" hidden>当前筛选条件下暂无待办项，试试切换「全部」。</div>
      {brief_html}
      {flights_html}
      {prep_passes_html}
      {packing_html}
      {chk_html}
      {bookings_html}
      {budget_rows}
      {src_html}
    </section>
    """
    return prep_page, bookings_list


# ---------------------------------------------------------------------------
# Micro-Feature ②: Phone 「回酒店 / 去机场」 Offline Rescue Card
# ---------------------------------------------------------------------------

def _is_departure_stay(stay: dict[str, Any]) -> bool:
    blob = " ".join(str(stay.get(k) or "") for k in ("name", "location", "status", "id"))
    return bool(_DEPARTURE_STAY_RE.search(blob))


def _is_airport_sleep_stay(stay: dict[str, Any]) -> bool:
    blob = " ".join(str(stay.get(k) or "") for k in ("name", "location", "status"))
    return bool(_AIRPORT_KW_RE.search(blob) and any(k in blob for k in ("小憩", "公共区", "0 房费", "到达", "过夜")))


def _extract_airport_part(text: str) -> str:
    raw = str(text or "").strip()
    if "→" in raw:
        parts = [p.strip() for p in raw.split("→") if p.strip()]
        for p in reversed(parts):
            if _AIRPORT_KW_RE.search(p):
                return p
    return raw


def build_rescue_data(trip: dict[str, Any], region: str) -> dict[str, Any]:
    """Extract offline hotel-return & airport-departure rescue card data from existing trip fields."""
    days = [d for d in (trip.get("days") or []) if isinstance(d, dict)]
    default_city = str(trip.get("destination") or (days[0].get("city") if days else "") or "").strip()

    # 1. Stays (prefer trip.stays[], fallback to trip.hotels[])
    raw_stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict) and str(s.get("name") or "").strip()]
    if not raw_stays:
        for hi, h in enumerate(trip.get("hotels") or [], 1):
            if isinstance(h, dict) and str(h.get("name") or "").strip():
                raw_stays.append({
                    "id": f"hotel-{hi}",
                    "name": h.get("name", ""),
                    "location": h.get("area", ""),
                    "local": h.get("local") or h.get("address") or h.get("name", ""),
                    "status": h.get("nights", ""),
                    "access": h.get("reason", ""),
                })

    stays_by_id: dict[str, dict[str, Any]] = {}
    stay_records: list[dict[str, Any]] = []
    departure_stay_obj: dict[str, Any] | None = None

    for si, st in enumerate(raw_stays, 1):
        sid = str(st.get("stay_id") or st.get("id") or f"stay-{si}").strip()
        is_dep = _is_departure_stay(st)
        is_air_nap = _is_airport_sleep_stay(st)
        if is_dep and departure_stay_obj is None:
            departure_stay_obj = st
        name_clean = _sanitize_text_urls(st.get("name") or "").strip()
        local_clean = _sanitize_text_urls(st.get("local") or st.get("address") or st.get("location") or name_clean).strip()
        loc_clean = _sanitize_text_urls(st.get("location") or "").strip()
        access_clean = _sanitize_text_urls(st.get("access") or "").strip()
        status_clean = _sanitize_text_urls(st.get("status") or "").strip()
        cutoff_raw = str(st.get("late_checkin_until") or st.get("check_in_until") or st.get("check_in") or "").strip()
        cutoff_clean = _sanitize_text_urls(cutoff_raw).strip()
        nav_name = name_clean
        nav_local = local_clean
        if is_dep:
            nav_name = _extract_airport_part(name_clean) or name_clean
            nav_local = _extract_airport_part(local_clean) or local_clean
        nav = place_nav_links(
            name=nav_name,
            local=nav_local,
            city=default_city,
            region=region,
            lat=st.get("lat"),
            lon=st.get("lon"),
            coord_system="wgs84",
            nav_provider=str(st.get("nav_provider") or trip.get("nav_provider") or ""),
        )
        rec = {
            "id": sid,
            "name": name_clean,
            "local": local_clean,
            "location": loc_clean,
            "access": access_clean,
            "status": status_clean,
            "checkin_cutoff": cutoff_clean,
            "from_me_url": nav["from_me_url"],
            "is_departure_only": is_dep,
            "is_airport_nap": is_air_nap,
            "nights": [str(n) for n in (st.get("nights") or []) if n],
        }
        stays_by_id[sid] = rec
        stay_records.append(rec)

    # Map each day-{idx} to its stay ID
    day_stay_map: dict[str, str] = {}
    linked_hotel_id = ""
    for d_idx, day in enumerate(days, 1):
        st_obj = day_stay(trip, day)
        if isinstance(st_obj, dict):
            sid = str(st_obj.get("stay_id") or st_obj.get("id") or "").strip()
            if sid in stays_by_id:
                day_stay_map[f"day-{d_idx}"] = sid
                if not linked_hotel_id and not stays_by_id[sid]["is_departure_only"] and not stays_by_id[sid]["is_airport_nap"]:
                    linked_hotel_id = sid

    # Pick default hotel stay (prefer real linked hotel over airport nap or departure-only)
    default_stay: dict[str, Any] | None = None
    if linked_hotel_id:
        default_stay = stays_by_id[linked_hotel_id]
    else:
        for rec in stay_records:
            if not rec["is_departure_only"] and not rec["is_airport_nap"]:
                default_stay = rec
                break
        if default_stay is None:
            for rec in stay_records:
                if not rec["is_departure_only"]:
                    default_stay = rec
                    break

    # 2. Departure Airport & Terminal (P0-H hardened: explicit return_flight_id -> latest dep_local,
    # NEVER match sightseeing stops by subtitle/deadline, verified airport coords only!)
    flights = [f for f in (trip.get("flights") or []) if isinstance(f, dict) and (f.get("dep_iata") or f.get("flight_no"))]
    dep_flight: dict[str, Any] | None = None
    if flights:
        s_meta = trip.get("shopping_meta") if isinstance(trip.get("shopping_meta"), dict) else {}
        ret_fid = str(s_meta.get("return_flight_id") or "").strip()
        if ret_fid:
            for flt in flights:
                if str(flt.get("flight_id") or flt.get("id") or "").strip() == ret_fid:
                    dep_flight = flt
                    break
        if dep_flight is None:
            dep_flight = max(
                enumerate(flights),
                key=lambda pair: _flight_dep_sort_key(pair[1], pair[0]),
            )[1]

    flight_dep_iata = str((dep_flight or {}).get("dep_iata") or "").strip().upper()
    airport_stop: dict[str, Any] | None = None
    airport_stop_day: dict[str, Any] | None = None
    airport_leg_cutoff = ""
    for day in reversed(days):
        stops = [s for s in (day.get("stops") or []) if isinstance(s, dict)]
        for s_idx in range(len(stops) - 1, -1, -1):
            st = stops[s_idx]
            st_type = str(st.get("type") or st.get("category") or "").strip().lower()
            primary_name = str(st.get("name") or "").strip()
            primary_local = str(st.get("local") or "").strip()
            # P0-H: ONLY match an airport stop on explicit type or its OWN primary name/local (NEVER subtitle/deadline!)
            is_explicit_air = st_type in {"airport", "flight", "departure_airport"} or bool(
                _AIRPORT_KW_RE.search(primary_name) or _AIRPORT_KW_RE.search(primary_local)
            )
            if not is_explicit_air:
                continue
            # If we have a known departure flight IATA, skip a stop that clearly names a different airport
            stop_air_text = _extract_airport_part(primary_name) + " " + _extract_airport_part(primary_local)
            stop_iata = _infer_iata_from_text(stop_air_text)
            if flight_dep_iata and stop_iata and stop_iata != flight_dep_iata:
                continue
            airport_stop = st
            airport_stop_day = day
            sid = str(st.get("stop_id") or st.get("id") or "").strip()
            for lg in day.get("route_legs") or []:
                if not isinstance(lg, dict):
                    continue
                if (sid and str(lg.get("to_stop_id") or lg.get("to") or "").strip() == sid) or lg.get("to") == s_idx + 1:
                    ld = str(lg.get("last_departure") or "").strip()
                    if ld:
                        airport_leg_cutoff = f"最晚发车 {ld}"
            break
        if airport_stop is not None:
            break

    airport_rec: dict[str, Any] | None = None
    if dep_flight or airport_stop or departure_stay_obj:
        catalog = _load_airports_catalog()
        dep_iata = flight_dep_iata
        arr_iata = str((dep_flight or {}).get("arr_iata") or "").strip().upper()
        dep_term = _sanitize_text_urls((dep_flight or {}).get("dep_terminal") or "").strip()
        fno = str((dep_flight or {}).get("flight_no") or "").strip().upper()
        dep_local_time = str((dep_flight or {}).get("dep_local") or "").strip()

        raw_stop_name = str((airport_stop or {}).get("name") or "").strip()
        raw_stop_local = str((airport_stop or {}).get("local") or "").strip()
        stop_is_compound = "→" in raw_stop_name or "→" in raw_stop_local

        air_name = ""
        air_local = ""
        if airport_stop:
            air_name = _extract_airport_part(raw_stop_name) if stop_is_compound else raw_stop_name
            air_local = _extract_airport_part(raw_stop_local) if stop_is_compound else raw_stop_local
        if not air_local and departure_stay_obj:
            air_local = _extract_airport_part(str(departure_stay_obj.get("local") or departure_stay_obj.get("location") or ""))
        if not air_name and departure_stay_obj:
            air_name = _extract_airport_part(str(departure_stay_obj.get("location") or departure_stay_obj.get("name") or ""))

        inferred_iata = dep_iata or _infer_iata_from_text(f"{air_name} {air_local}")
        cat_entry = catalog.get(inferred_iata) if inferred_iata else None

        if not air_name and dep_iata:
            cat_nm = str(cat_entry.get("name") or "").strip() if isinstance(cat_entry, dict) else ""
            air_name = f"{dep_iata}{(' ' + dep_term) if dep_term else ''}{(' · ' + cat_nm) if cat_nm else ' 机场'}"
        if not air_local:
            cat_nm = str(cat_entry.get("name") or "").strip() if isinstance(cat_entry, dict) else ""
            if cat_nm:
                air_local = f"{cat_nm}{(' ' + dep_term) if dep_term else ''} · {inferred_iata}".strip()
            else:
                air_local = f"{dep_iata} {dep_term}".strip() if dep_iata else air_name

        if dep_term and dep_term.upper() not in air_name.upper():
            air_name = f"{air_name} {dep_term}".strip()

        flight_summary_bits = []
        if fno:
            flight_summary_bits.append(fno)
        if dep_iata and arr_iata:
            flight_summary_bits.append(f"{dep_iata}{(' ' + dep_term) if dep_term else ''} → {arr_iata}")
        if dep_local_time:
            flight_summary_bits.append(dep_local_time.replace("T", " ")[:16])
        if not flight_summary_bits and departure_stay_obj and departure_stay_obj.get("status"):
            flight_summary_bits.append(_sanitize_text_urls(departure_stay_obj["status"]).strip())

        cutoff_bits: list[str] = []
        if airport_leg_cutoff:
            cutoff_bits.append(airport_leg_cutoff)
        if airport_stop and airport_stop.get("deadline"):
            cutoff_bits.append(_sanitize_text_urls(airport_stop["deadline"]).strip())
        cutoff_text = " · ".join(dict.fromkeys(b for b in cutoff_bits if b))

        route_note = ""
        if departure_stay_obj and departure_stay_obj.get("access"):
            route_note = _sanitize_text_urls(departure_stay_obj["access"]).strip()
        elif airport_stop and isinstance(airport_stop.get("leg"), dict):
            lg = airport_stop["leg"]
            route_note = _sanitize_text_urls(" · ".join(str(lg[k]) for k in ("mode", "line", "detail", "duration") if lg.get(k))).strip()

        # P0-H: Verified airport coordinates ONLY (catalog IATA coords, or explicit non-compound airport stop
        # consistent with catalog when catalog exists). If unverified, hide nav button while keeping flight text!
        verified_lat: float | None = None
        verified_lon: float | None = None
        cat_lat = _finite_coord(cat_entry.get("lat")) if isinstance(cat_entry, dict) else None
        cat_lon = _finite_coord(cat_entry.get("lon")) if isinstance(cat_entry, dict) else None
        stop_lat = _finite_coord((airport_stop or {}).get("lat")) if (airport_stop and not stop_is_compound) else None
        stop_lon = _finite_coord((airport_stop or {}).get("lon")) if (airport_stop and not stop_is_compound) else None

        if cat_lat is not None and cat_lon is not None:
            if (
                stop_lat is not None
                and stop_lon is not None
                and abs(stop_lat - cat_lat) <= 0.05
                and abs(stop_lon - cat_lon) <= 0.05
            ):
                verified_lat, verified_lon = stop_lat, stop_lon
            else:
                verified_lat, verified_lon = cat_lat, cat_lon
        elif stop_lat is not None and stop_lon is not None:
            verified_lat, verified_lon = stop_lat, stop_lon

        air_from_me_url = ""
        if verified_lat is not None and verified_lon is not None:
            air_city = str((airport_stop_day or {}).get("city") or (cat_entry.get("city") if isinstance(cat_entry, dict) else "") or default_city).strip()
            air_nav = place_nav_links(
                name=_sanitize_text_urls(air_name).strip(),
                local=_sanitize_text_urls(air_local).strip(),
                city=air_city,
                region=region,
                lat=verified_lat,
                lon=verified_lon,
                coord_system="wgs84",
                nav_provider=str(trip.get("nav_provider") or ""),
            )
            air_from_me_url = air_nav["from_me_url"]

        airport_rec = {
            "name": _sanitize_text_urls(air_name).strip(),
            "local": _sanitize_text_urls(air_local).strip(),
            "flight_summary": _sanitize_text_urls(" · ".join(flight_summary_bits)).strip(),
            "cutoff": cutoff_text,
            "route_note": route_note,
            "from_me_url": air_from_me_url,
            "verified_lat": verified_lat,
            "verified_lon": verified_lon,
        }

    has_any = bool(default_stay or airport_rec or stay_records)
    return {
        "has_any": has_any,
        "default_stay": default_stay,
        "stays_by_id": stays_by_id,
        "day_stay_map": day_stay_map,
        "airport": airport_rec,
    }


def render_rescue_dialog(rescue_data: dict[str, Any]) -> str:
    """Render offline 「回酒店 / 去机场」 rescue modal dialog (returns '' when trip has neither)."""
    if not rescue_data or not rescue_data.get("has_any"):
        return ""

    default_stay = rescue_data.get("default_stay")
    airport = rescue_data.get("airport")

    stay_block = ""
    if isinstance(default_stay, dict):
        cutoff_h = (
            f'<div class="rescue-meta-pill" id="rescue-stay-cutoff">{_ic("clock", 13)}<span>{_e(default_stay["checkin_cutoff"])}</span></div>'
            if default_stay.get("checkin_cutoff")
            else '<div class="rescue-meta-pill" id="rescue-stay-cutoff" hidden></div>'
        )
        loc_h = (
            f'<p class="rescue-sub" id="rescue-stay-loc">{_e(default_stay["location"])}</p>'
            if default_stay.get("location")
            else '<p class="rescue-sub" id="rescue-stay-loc" hidden></p>'
        )
        acc_h = (
            f'<p class="rescue-route" id="rescue-stay-access">{_ic("route", 13)}<span>{_e(default_stay["access"])}</span></p>'
            if default_stay.get("access")
            else '<p class="rescue-route" id="rescue-stay-access" hidden></p>'
        )
        stay_block = f"""
        <section class="rescue-sec" id="rescue-stay-sec">
          <div class="rescue-sec-head">
            <span class="rescue-tag is-hotel">{_ic("bed", 13)}<span id="rescue-stay-badge">今晚住宿 · 回酒店</span></span>
            {f'<span class="rescue-status" id="rescue-stay-status">{_e_safe(default_stay["status"])}</span>' if default_stay.get("status") else '<span class="rescue-status" id="rescue-stay-status" hidden></span>'}
          </div>
          <h3 class="rescue-name" id="rescue-stay-name">{_e(default_stay["name"])}</h3>
          {loc_h}
          <div class="rescue-taxi-card" id="rescue-stay-taxi">
            <span class="rescue-taxi-lbl">当地语言地址 · 亮屏给司机 / 路人看</span>
            <strong class="rescue-taxi-txt" id="rescue-stay-local" translate="no">{_e(default_stay["local"])}</strong>
          </div>
          {cutoff_h}
          {acc_h}
          <div class="rescue-acts">
            <a class="btn-solid sm rescue-nav-btn" id="rescue-stay-nav" href="{_e(default_stay["from_me_url"])}" target="_blank" rel="noopener">{_ic("nav", 13)}<span>导航回酒店</span></a>
            <button type="button" class="btn-ghost sm" id="rescue-stay-copy" data-copy="{_e(default_stay["local"])}">{_ic("copy", 13)}<span>复制地址</span></button>
          </div>
        </section>
        """

    airport_block = ""
    if isinstance(airport, dict):
        flt_h = (
            f'<span class="rescue-status" translate="no">{_e(airport["flight_summary"])}</span>'
            if airport.get("flight_summary")
            else ""
        )
        cut_h = (
            f'<div class="rescue-cutoff">{_ic("clock", 13)}<span>{_e(airport["cutoff"])}</span></div>'
            if airport.get("cutoff")
            else ""
        )
        rt_h = (
            f'<p class="rescue-route">{_ic("route", 13)}<span>{_e(airport["route_note"])}</span></p>'
            if airport.get("route_note")
            else ""
        )
        air_nav_btn = (
            f'<a class="btn-solid sm rescue-nav-btn is-coral" id="rescue-airport-nav" href="{_e(airport["from_me_url"])}" target="_blank" rel="noopener">{_ic("nav", 13)}<span>导航去机场</span></a>'
            if airport.get("from_me_url")
            else ""
        )
        airport_block = f"""
        <section class="rescue-sec" id="rescue-airport-sec">
          <div class="rescue-sec-head">
            <span class="rescue-tag is-airport">{_ic("plane", 13)}<span>返程离境 · 去机场</span></span>
            {flt_h}
          </div>
          <h3 class="rescue-name">{_e(airport["name"])}</h3>
          <div class="rescue-taxi-card is-airport">
            <span class="rescue-taxi-lbl">当地机场与航站楼 · 亮屏给司机 / 路人看</span>
            <strong class="rescue-taxi-txt" translate="no">{_e(airport["local"])}</strong>
          </div>
          {cut_h}
          {rt_h}
          <div class="rescue-acts">
            {air_nav_btn}
            <button type="button" class="btn-ghost sm" data-copy="{_e(airport["local"])}">{_ic("copy", 13)}<span>复制机场</span></button>
          </div>
        </section>
        """

    return f"""<dialog class="app-modal" id="rescue-modal" aria-labelledby="rescue-modal-title">
  <div class="modal-head"><strong id="rescue-modal-title">回酒店 / 去机场 · 离线应急卡</strong><button type="button" class="modal-close" id="rescue-modal-close" data-close-modal="rescue-modal" aria-label="关闭应急卡">{_ic("close", 15)}</button></div>
  <div class="rescue-body">
    {stay_block}
    {airport_block}
  </div>
</dialog>"""
