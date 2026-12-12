"""Modern Travel Magazine A4 Proposal PDF & Master Route Overview PNG renderer.

Complete Monocle / Casa BRUTUS editorial redesign:
- Clean warm-alabaster paper canvas + pure white rounded cards + razor-sharp typography
- Prominent Pending Verification / Explicit Assumptions banner
- Hotel Zone Comparison Cards & Route Tradeoff Cards
- Daily intensity bars, crisp tabular timeline (zero boxy spreadsheet borders),
  highlighted latest-departure cutoffs, Rain/Low-Energy Plan B callouts, and Checked Sources.
"""
from __future__ import annotations

from html import escape
from typing import Any

from atlas_data import atlas_pages_for
from boundary import sanitize_public_text, sanitize_public_url
from maps import overview_batches, route_map
from quotes import rank_flight_offers, rank_hotel_offers
from route_legs import build_legs
from schema_model import collect_pending_assumptions, day_stay, format_day_date, stop_bookings


def _e(v: Any) -> str:
    if v is None:
        return ""
    return escape(sanitize_public_text(str(v), allow_nav_query=False), quote=True)


def _pub_url(v: Any) -> str:
    return sanitize_public_url(v, allow_nav_query=False) if v else ""


def _budget_summary(trip: dict[str, Any]) -> str:
    b = trip.get("budget")
    if isinstance(b, dict):
        parts = [str(b.get(k)) for k in ("currency", "range", "scope") if b.get(k)]
        return " · ".join(parts) if parts else "待核定"
    return str(b or "待核定")


def _route_chain(days: list[dict[str, Any]]) -> str:
    cities = list(dict.fromkeys(str(d.get("city", "")).strip() for d in days if d.get("city")))
    return " → ".join(cities) if cities else "行程规划"


def _day_cutoffs(day: dict[str, Any], region: str = "") -> list[dict[str, Any]]:
    rows = []
    try:
        pages = atlas_pages_for(day)
        for p_idx, page in enumerate(pages, 1):
            for leg in build_legs(day, page, p_idx, region=region):
                dl = leg.get("deadline")
                if dl:
                    rows.append({"leg": f"{leg['origin']} → {leg['destination']}", "deadline": dl})
    except Exception:
        pass
    return rows


def _base_css(pal: dict[str, Any]) -> str:
    return f"""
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
  --badge-bg: {pal.get("badge_bg", "#EDF2F7")};
  --serif: "Songti SC", "Noto Serif SC", "Source Han Serif SC", "STZhongsong", Georgia, serif;
  --sans: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ background: var(--paper); color: var(--ink); font-family: var(--sans); -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.mast {{ display: flex; justify-content: space-between; align-items: center; padding-bottom: 10px; border-bottom: 1.5px solid var(--ink); margin-bottom: 18px; }}
.mast-left {{ display: flex; align-items: center; gap: 10px; font-size: 10.5px; font-weight: 700; letter-spacing: 0.16em; text-transform: uppercase; color: var(--primary); }}
.mast-dot {{ width: 9px; height: 9px; border-radius: 50%; background: var(--accent); }}
.mast-right {{ font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; letter-spacing: 0.04em; }}
.hero-title {{ font-family: var(--serif); font-weight: 700; letter-spacing: -0.025em; color: var(--ink); line-height: 1.15; }}
.hero-sub {{ color: var(--ink-soft); line-height: 1.55; }}
.facts-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 16px 0 18px; }}
.fact-card {{ background: var(--surface); border: 1px solid var(--hairline); border-radius: 10px; padding: 10px 12px; }}
.fact-card span {{ display: block; font-size: 10px; letter-spacing: 0.08em; color: var(--muted); text-transform: uppercase; margin-bottom: 3px; }}
.fact-card strong {{ font-size: 12.5px; font-weight: 700; color: var(--ink); font-variant-numeric: tabular-nums; line-height: 1.35; display: block; }}
.map-card {{ background: var(--surface); border: 1px solid var(--hairline); border-radius: 14px; overflow: hidden; padding: 6px; break-inside: avoid; }}
.map-card svg {{ display: block; width: 100%; height: auto; }}
.section-head {{ display: flex; align-items: baseline; justify-content: space-between; margin: 18px 0 10px; padding-bottom: 6px; border-bottom: 1px solid var(--hairline); break-after: avoid; }}
.section-head h2 {{ font-family: var(--serif); font-size: 18px; color: var(--ink); letter-spacing: -0.01em; }}
.section-head span {{ font-size: 11px; color: var(--muted); }}
.overview-grid {{ display: grid; gap: 8px; margin-top: 12px; }}
.ov-row {{ display: grid; grid-template-columns: 76px 1fr 120px; gap: 12px; align-items: center; background: var(--surface); border: 1px solid var(--hairline); border-radius: 10px; padding: 9px 12px; break-inside: avoid; }}
.ov-day {{ display: flex; flex-direction: column; }}
.ov-day b {{ font-size: 13px; font-weight: 800; font-variant-numeric: tabular-nums; }}
.ov-day small {{ font-size: 10px; color: var(--muted); }}
.ov-main strong {{ font-size: 12.5px; color: var(--ink); display: block; }}
.ov-main p {{ font-size: 11px; color: var(--ink-soft); margin-top: 2px; line-height: 1.45; }}
.ov-meta {{ text-align: right; font-size: 10.5px; color: var(--muted); }}
.intensity {{ display: inline-flex; gap: 2px; margin-top: 4px; }}
.intensity i {{ width: 10px; height: 4px; border-radius: 2px; background: var(--hairline); display: inline-block; }}
.intensity i.on {{ background: var(--accent); }}
.callout-warn {{ background: var(--accent-soft); border: 1px solid rgba(185,59,44,0.25); border-left: 3.5px solid var(--accent); border-radius: 10px; padding: 11px 14px; margin: 12px 0; break-inside: avoid; }}
.callout-warn h3 {{ font-size: 12.5px; color: var(--accent); margin-bottom: 5px; }}
.callout-warn ul {{ padding-left: 16px; font-size: 11.5px; color: var(--ink-soft); line-height: 1.55; }}
.cards-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }}
.info-card {{ background: var(--surface); border: 1px solid var(--hairline); border-radius: 12px; padding: 12px 14px; break-inside: avoid; }}
.info-card .kicker {{ font-size: 10px; font-weight: 700; color: var(--accent); letter-spacing: 0.08em; text-transform: uppercase; margin-bottom: 4px; }}
.info-card h4 {{ font-size: 13px; font-weight: 700; color: var(--ink); margin-bottom: 4px; }}
.info-card p {{ font-size: 11.5px; color: var(--ink-soft); line-height: 1.55; }}
.day-sheet {{ margin-top: 16px; padding-top: 14px; border-top: 1.5px solid var(--hairline); }}
.day-sheet:first-child {{ border-top: 0; margin-top: 6px; padding-top: 0; }}
.day-head {{ display: flex; align-items: flex-start; gap: 14px; margin-bottom: 10px; break-after: avoid; }}
.day-num {{ font-family: var(--serif); font-size: 30px; font-weight: 700; line-height: 1; padding: 4px 10px; border-radius: 10px; color: #fff; font-variant-numeric: tabular-nums; flex: none; }}
.day-head-text h3 {{ font-family: var(--serif); font-size: 17px; color: var(--ink); line-height: 1.25; }}
.day-head-text .meta {{ font-size: 11px; color: var(--muted); margin-top: 3px; }}
.day-head-text .summary {{ font-size: 11.8px; color: var(--ink-soft); margin-top: 5px; line-height: 1.5; }}
.timeline {{ display: flex; flex-direction: column; gap: 7px; }}
.stop-row {{ display: grid; grid-template-columns: 76px 1fr; gap: 12px; background: var(--surface); border: 1px solid var(--hairline); border-radius: 10px; padding: 9px 12px; break-inside: avoid; }}
.stop-row.opt {{ border-style: dashed; background: #FCFBF9; }}
.stop-col-time {{ font-variant-numeric: tabular-nums; font-size: 11.5px; font-weight: 700; color: var(--primary); padding-top: 1px; }}
.stop-col-time .idx {{ display: inline-block; width: 18px; height: 18px; border-radius: 50%; color: #fff; font-size: 10px; text-align: center; line-height: 18px; margin-right: 4px; }}
.stop-head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }}
.stop-head strong {{ font-size: 12.5px; color: var(--ink); }}
.stop-head small {{ font-size: 10.5px; color: var(--muted); }}
.pill {{ font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 999px; background: var(--badge-bg); color: var(--primary); }}
.pill.alert {{ background: var(--accent-soft); color: var(--accent); }}
.stop-body-p {{ font-size: 11.3px; color: var(--ink-soft); line-height: 1.5; margin-top: 4px; }}
.stop-leg {{ font-size: 10.8px; color: var(--muted); margin-top: 5px; padding-top: 5px; border-top: 1px dashed var(--hairline); }}
.stop-deadline {{ font-size: 11px; color: var(--accent); font-weight: 700; margin-top: 4px; }}
.planb-box {{ background: var(--surface-soft); border-radius: 10px; padding: 9px 12px; margin-top: 8px; break-inside: avoid; }}
.planb-box strong {{ font-size: 11px; color: var(--primary); display: block; margin-bottom: 3px; }}
.planb-box ul {{ padding-left: 16px; font-size: 11px; color: var(--ink-soft); line-height: 1.5; }}
.sources-list {{ padding-left: 18px; font-size: 11px; color: var(--ink-soft); line-height: 1.65; }}
.sources-list a {{ color: var(--primary); text-decoration: underline; text-underline-offset: 2px; }}
"""


def _format_money(currency: str, amount: float | None, *, known_subtotal: float = 0.0, has_unknown: bool = False) -> str:
    curr = str(currency or "CNY").strip().upper()
    if has_unknown or amount is None:
        if known_subtotal > 0:
            val = f"{known_subtotal:,.0f}" if float(known_subtotal).is_integer() else f"{known_subtotal:,.2f}"
            return f"{curr} {val}+"
        return f"{curr} 待核"
    if amount == 0:
        return f"{curr} 0（免费）"
    val = f"{amount:,.0f}" if float(amount).is_integer() else f"{amount:,.2f}"
    return f"{curr} {val}"


def _format_duration_min(minutes: Any) -> str:
    if minutes is None or isinstance(minutes, bool):
        return "待核"
    total = int(round(float(minutes)))
    h, m = divmod(total, 60)
    if h and m:
        return f"{h}h {m:02d}m"
    if h:
        return f"{h}h 00m"
    return f"{m}m"


def _compact_local_ts(ts: str) -> str:
    s = str(ts or "").strip()
    if not s:
        return "待定"
    # e.g. 2027-04-09T21:00+08:00 -> 12-04 21:00
    if "T" in s and len(s) >= 16:
        return f"{s[5:10]} {s[11:16]}"
    return s


def _quotes_table_css() -> str:
    return """
.quote-block { margin: 14px 0 16px; }
.quote-warn { background: var(--accent-soft); border: 1px solid rgba(185,59,44,0.22); border-radius: 8px; padding: 7px 11px; margin-bottom: 8px; font-size: 10.8px; color: var(--accent); }
.quote-card { background: var(--surface); border: 1px solid var(--hairline); border-radius: 12px; overflow: hidden; }
.quote-table { width: 100%; border-collapse: collapse; font-size: 10.8px; }
.quote-table thead th { text-align: left; font-size: 9.8px; font-weight: 700; letter-spacing: 0.05em; color: var(--muted); background: var(--surface-soft); padding: 8px 9px; border-bottom: 1px solid var(--hairline); white-space: nowrap; }
.quote-table tbody td { padding: 8px 9px; border-bottom: 1px solid var(--hairline); vertical-align: top; color: var(--ink-soft); line-height: 1.45; }
.quote-table tbody tr { break-inside: avoid; }
.quote-table tbody tr:last-child td { border-bottom: 0; }
.quote-table tbody tr.is-selected { background: #F4F9F6; }
.quote-table .q-main { color: var(--ink); font-weight: 700; font-size: 11.4px; }
.quote-table .q-sub { font-size: 10px; color: var(--muted); margin-top: 2px; }
.quote-table .q-num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.quote-table .q-price { font-variant-numeric: tabular-nums; font-weight: 800; color: var(--ink); font-size: 11.8px; white-space: nowrap; }
.quote-table .q-price.is-unknown { color: var(--accent); }
.q-badge { display: inline-block; font-size: 9.8px; font-weight: 700; padding: 2px 7px; border-radius: 999px; background: var(--badge-bg); color: var(--primary); white-space: nowrap; }
.q-badge.bag-personal { background: #FFF4E5; color: #9A4E0A; }
.q-badge.bag-carry { background: #E6F4EE; color: #136B4E; }
.q-badge.bag-checked { background: #EDF2F7; color: #1E3246; }
.q-badge.bag-unknown { background: var(--accent-soft); color: var(--accent); }
.q-badge.type-dorm { background: #E6F4EE; color: #136B4E; }
.q-badge.type-capsule { background: #EAF2FA; color: #1E4F7A; }
.q-badge.type-budget { background: #F4EFE8; color: #614930; }
.q-badge.type-airport { background: #FFF4E5; color: #9A4E0A; }
.q-badge.pick-cheapest { background: #136B4E; color: #FFFFFF; }
.q-badge.pick-alt { background: var(--primary); color: #FFFFFF; }
.q-badge.pick-selected { background: #B93B2C; color: #FFFFFF; margin-top: 3px; }
.q-badge.pick-unknown { background: var(--accent-soft); color: var(--accent); }
"""


def _flight_fee_note(fees: dict[str, Any]) -> str:
    tx = fees.get("taxes_fees") if isinstance(fees.get("taxes_fees"), dict) else {}
    tx_st = tx.get("status", "unknown")
    if tx_st == "included":
        return "票价已含税费"
    if tx_st == "confirmed_zero":
        return "税费确认 0"
    if tx_st == "extra":
        amt = tx.get("amount")
        return f"含另计税费 {amt:g}" if isinstance(amt, (int, float)) else "含另计税费"
    return "税费未知（不授最低总价）"


def _hotel_fee_note(fees: dict[str, Any], prop_type: str) -> str:
    if prop_type == "airport_sleep":
        return "航站楼免费过夜（核实夜间开放区）"
    parts: list[str] = []
    tx = fees.get("taxes_fees") if isinstance(fees.get("taxes_fees"), dict) else {}
    ct = fees.get("city_tax") if isinstance(fees.get("city_tax"), dict) else {}
    if tx.get("status") == "included":
        parts.append("含税")
    elif tx.get("status") == "extra":
        parts.append(f"另税 {tx.get('amount', 0):g}")
    elif tx.get("status") == "unknown":
        parts.append("税费未知")
    if ct.get("status") == "extra":
        parts.append(f"含额外城市税 {ct.get('amount', 0):g}")
    elif ct.get("status") == "unknown":
        parts.append("城市税未知")
    elif ct.get("status") == "included":
        parts.append("含城市税")
    return " · ".join(parts) if parts else "实付含税总价"


def render_quotes_section(quotes: dict[str, Any] | None, *, include_checked_bag: bool = False) -> str:
    """Render independent Flight & Solo-Backpacker Lodging comparison matrices for V1 PDF."""
    if not isinstance(quotes, dict):
        return ""
    raw_flights = quotes.get("flights") or []
    raw_hotels = quotes.get("hotels") or []
    if not raw_flights and not raw_hotels:
        return ""

    blocks: list[str] = []

    if raw_flights:
        fr = rank_flight_offers(quotes, include_checked_bag=include_checked_bag)
        f_rows: list[str] = []
        bag_cls_map = {
            "personal_item_only": "bag-personal",
            "carry_on_included": "bag-carry",
            "checked_included": "bag-checked",
            "unknown": "bag-unknown",
        }
        for o in fr["ranked"]:
            route_txt = f"{o.get('origin', '')} → {o.get('destination', '')}".strip(" →")
            stops_n = int(o.get("stops") or 0)
            stops_txt = "直飞" if stops_n == 0 else f"中转 {stops_n} 次"
            carrier_line = " ".join(x for x in (o.get("airline"), o.get("flight_no")) if x) or "待定航司"
            time_line = f"{_compact_local_ts(o.get('depart_local', ''))} → {_compact_local_ts(o.get('arrive_local', ''))}"
            bag_cls = bag_cls_map.get(o.get("baggage_policy", "unknown"), "bag-unknown")
            bag_detail = f'<div class="q-sub">{_e(o["baggage_detail"])}</div>' if o.get("baggage_detail") else ""
            curr_unverified = bool(o.get("currency_unverified")) or str(o.get("currency") or "").upper() in ("", "UNKNOWN")
            curr_label = "币种待核" if curr_unverified else str(o.get("currency") or "CNY")
            price_str = _format_money(
                curr_label,
                o.get("total_cash"),
                known_subtotal=float(o.get("known_cash_total") or 0.0),
                has_unknown=bool(o.get("has_unknown_core_fee")),
            )
            price_cls = "q-price is-unknown" if (o.get("has_unknown_core_fee") or curr_unverified) else "q-price"
            fee_note = _flight_fee_note(o.get("fees") or {})
            if curr_unverified:
                fee_note = f"{fee_note} · 币种未确认（不授最低总价）"

            status_parts: list[str] = []
            if o.get("airport_transit_note"):
                t_cost = f"（参考 {o.get('currency', 'CNY')} {o['airport_transit_cost']:g}）" if o.get("airport_transit_cost") is not None else ""
                status_parts.append(f"接驳：{o['airport_transit_note']}{t_cost}")
            if o.get("refundable_rule"):
                status_parts.append(f"退改：{o['refundable_rule']}")
            if o.get("notes"):
                status_parts.append(str(o["notes"]))
            status_html = "<br>".join(_e(p) for p in status_parts) if status_parts else '<span class="q-sub">—</span>'

            tag_pills: list[str] = []
            if o.get("pick_label"):
                p_cls = "pick-cheapest" if o.get("pick_key") == "cheapest" else "pick-alt"
                tag_pills.append(f'<span class="q-badge {p_cls}">{_e(o["pick_label"])}</span>')
            if o.get("has_unknown_core_fee"):
                tag_pills.append('<span class="q-badge pick-unknown">费用待核</span>')
            if curr_unverified:
                tag_pills.append('<span class="q-badge pick-unknown">币种待核</span>')
            if o.get("is_selected"):
                tag_pills.append('<span class="q-badge pick-selected">★ 已选冻结</span>')
            tags_html = "<br>".join(tag_pills) if tag_pills else '<span class="q-sub">备选</span>'

            row_cls = ' class="is-selected"' if o.get("is_selected") else ""
            f_rows.append(
                f"<tr{row_cls}>"
                f'<td><div class="q-main">{_e(carrier_line)}</div><div class="q-sub">{_e(route_txt)} · {_e(stops_txt)}</div></td>'
                f'<td class="q-num">{_e(time_line)}</td>'
                f'<td class="q-num">{_e(_format_duration_min(o.get("duration_min")))}</td>'
                f'<td><span class="q-badge {bag_cls}">{_e(o.get("baggage_badge", "行李政策未知"))}</span>{bag_detail}</td>'
                f'<td><div class="{price_cls}">{_e(price_str)}</div><div class="q-sub">{_e(fee_note)}</div></td>'
                f"<td>{status_html}</td>"
                f"<td>{tags_html}</td>"
                f"</tr>"
            )

        warn_html = "".join(f'<div class="quote-warn">⚠️ {_e(w)}</div>' for w in fr.get("warnings") or [])
        bag_mode_note = "已含托运行李核价" if include_checked_bag else "默认轻装无托运 · 仅机票独立比价（不与住宿捆绑）"
        if fr.get("currency_mixed"):
            bag_mode_note += " · 多币种（不跨币种授最低总价）"
        blocks.append(
            '<div class="quote-block">'
            f'<div class="section-head"><h2>待选机票独立比价（极限背包客 · 标明行李政策）</h2><span>{_e(bag_mode_note)} · 共 {fr["total_candidates"]} 项</span></div>'
            f"{warn_html}"
            '<div class="quote-card"><table class="quote-table">'
            "<thead><tr><th>航司 / 航班</th><th>起降时刻</th><th>耗时</th><th>行李政策</th><th>真实总价</th><th>接驳与备注</th><th>优选标签</th></tr></thead>"
            f'<tbody>{"".join(f_rows)}</tbody>'
            "</table></div></div>"
        )

    if raw_hotels:
        hr = rank_hotel_offers(quotes)
        overnight_mode = bool(hr.get("overnight_mode"))
        h_rows: list[str] = []
        type_cls_map = {
            "hostel_dorm": "type-dorm",
            "capsule": "type-capsule",
            "budget_hotel": "type-budget",
            "airport_sleep": "type-airport",
        }
        risk_meta = {
            "ok": ("type-dorm", "入住稳妥"),
            "tight": ("bag-personal", "入住偏紧"),
            "impossible": ("pick-unknown", "无法入住"),
            "unknown": ("bag-unknown", "入住时间待核"),
        }
        for o in hr["ranked"]:
            p_type = str(o.get("property_type", "budget_hotel"))
            t_cls = type_cls_map.get(p_type, "type-budget")
            room_sub = f'<div class="q-sub">{_e(o["room_type"])}</div>' if o.get("room_type") else ""

            area_parts = [str(o.get("area") or "").strip()]
            if o.get("transit_min_to_hub") is not None:
                area_parts.append(f"距枢纽/D1 约 {o['transit_min_to_hub']}m")
            area_head = " · ".join(p for p in area_parts if p) or "片区待补充"
            transit_sub = f'<div class="q-sub">{_e(o["transit_note"])}</div>' if o.get("transit_note") else ""

            nights_n = int(o.get("nights") or 1)
            span_txt = f"{o['checkin']} → {o['checkout']}" if o.get("checkin") and o.get("checkout") else ""
            nights_html = f'<div class="q-main q-num">{nights_n} 晚</div>' + (f'<div class="q-sub q-num">{_e(span_txt)}</div>' if span_txt else "")

            if o.get("is_free_cancel"):
                tz_s = f" ({o['free_cancel_tz']})" if o.get("free_cancel_tz") else ""
                cancel_txt = f"{_e(o.get('free_cancel_until') or '支持免费取消')}{_e(tz_s)}"
            elif p_type == "airport_sleep":
                cancel_txt = "免预订（现场灵活）"
            else:
                cancel_txt = '<span class="q-sub">不可免费取消</span>'

            curr_unverified = bool(o.get("currency_unverified")) or str(o.get("currency") or "").upper() in ("", "UNKNOWN")
            curr_label = "币种待核" if curr_unverified else str(o.get("currency") or "CNY")
            price_str = _format_money(
                curr_label,
                o.get("total_cash"),
                known_subtotal=float(o.get("known_cash_total") or 0.0),
                has_unknown=bool(o.get("has_unknown_core_fee")),
            )
            nightly_sub = ""
            if o.get("nightly_cash") is not None and not o.get("has_unknown_core_fee") and not curr_unverified and nights_n > 1:
                n_val = o["nightly_cash"]
                n_fmt = f"{n_val:,.0f}" if float(n_val).is_integer() else f"{n_val:,.2f}"
                nightly_sub = f"（均 {curr_label} {n_fmt}/晚）"
            price_cls = "q-price is-unknown" if (o.get("has_unknown_core_fee") or curr_unverified) else "q-price"
            fee_note = _hotel_fee_note(o.get("fees") or {}, p_type)
            if curr_unverified:
                fee_note = f"{fee_note} · 币种未确认（不授最低总价）"

            overnight_td = ""
            if overnight_mode:
                if isinstance(o.get("overnight"), dict):
                    ov_unknown = bool(o.get("overnight_has_unknown")) or curr_unverified
                    ov_price = _format_money(
                        curr_label,
                        o.get("overnight_total_cash"),
                        known_subtotal=float(o.get("overnight_known_cash_total") or 0.0),
                        has_unknown=bool(o.get("overnight_has_unknown")),
                    )
                    ov_cls = "q-price is-unknown" if ov_unknown else "q-price"
                    sleep_min = o.get("sleep_min")
                    sleep_txt = f"可睡 {_format_duration_min(sleep_min)}" if sleep_min is not None else "睡眠时长待核"
                    risk = str(o.get("checkin_risk") or "unknown")
                    r_cls, r_lbl = risk_meta.get(risk, ("bag-unknown", "入住时间待核"))
                    ov_sub = sleep_txt + (" · 交通费未知" if o.get("overnight_has_unknown") else "")
                    overnight_td = (
                        f'<td><div class="{ov_cls}">{_e(ov_price)}</div>'
                        f'<div class="q-sub">{_e(ov_sub)}</div>'
                        f'<div style="margin-top:3px"><span class="q-badge {r_cls}">{_e(r_lbl)}</span></div></td>'
                    )
                else:
                    overnight_td = (
                        f'<td><div class="q-price is-unknown">{_e(curr_label)} 待核</div>'
                        f'<div class="q-sub">未填往返交通/入住时间</div></td>'
                    )

            tag_pills = []
            if o.get("pick_label"):
                p_cls = "pick-cheapest" if o.get("pick_key") == "cheapest" else "pick-alt"
                tag_pills.append(f'<span class="q-badge {p_cls}">{_e(o["pick_label"])}</span>')
            if o.get("checkin_risk") == "impossible":
                tag_pills.append('<span class="q-badge pick-unknown">过入住截止</span>')
            if o.get("has_unknown_core_fee"):
                tag_pills.append('<span class="q-badge pick-unknown">费用待核</span>')
            if curr_unverified:
                tag_pills.append('<span class="q-badge pick-unknown">币种待核</span>')
            if o.get("is_selected"):
                tag_pills.append('<span class="q-badge pick-selected">★ 已选冻结</span>')
            tags_html = "<br>".join(tag_pills) if tag_pills else '<span class="q-sub">备选</span>'

            row_cls = ' class="is-selected"' if o.get("is_selected") else ""
            h_rows.append(
                f"<tr{row_cls}>"
                f'<td><div class="q-main">{_e(o.get("name", "未命名住宿"))}</div><div style="margin-top:3px"><span class="q-badge {t_cls}">{_e(o.get("property_type_badge", "平价宾馆"))}</span></div>{room_sub}</td>'
                f'<td><div class="q-main">{_e(area_head)}</div>{transit_sub}</td>'
                f"<td>{nights_html}</td>"
                f'<td class="q-num">{cancel_txt}</td>'
                f'<td><div class="{price_cls}">{_e(price_str)}</div><div class="q-sub">{_e(fee_note)}{_e(nightly_sub)}</div></td>'
                f"{overnight_td}"
                f"<td>{tags_html}</td>"
                f"</tr>"
            )

        warn_html = "".join(f'<div class="quote-warn">⚠️ {_e(w)}</div>' for w in hr.get("warnings") or [])
        hotel_note = "优先最低含税实付总价 · 支持青旅/胶囊/平价宾馆/机场过夜"
        if overnight_mode:
            hotel_note += " · 含往返交通过夜总成本"
        if hr.get("currency_mixed"):
            hotel_note += " · 多币种（不跨币种授最低总价）"
        overnight_th = "<th>过夜总成本 / 睡眠</th>" if overnight_mode else ""
        blocks.append(
            '<div class="quote-block">'
            f'<div class="section-head"><h2>青旅 / 平价住宿独立比价（按低价排序）</h2><span>{_e(hotel_note)} · 共 {hr["total_candidates"]} 项</span></div>'
            f"{warn_html}"
            '<div class="quote-card"><table class="quote-table">'
            f"<thead><tr><th>住宿名称 &amp; 类型</th><th>片区 / 交通</th><th>间夜</th><th>免费取消死线</th><th>真实总价</th>{overnight_th}<th>优选标签</th></tr></thead>"
            f'<tbody>{"".join(h_rows)}</tbody>'
            "</table></div></div>"
        )

    return "".join(blocks)


def render_proposal(
    trip: dict[str, Any],
    ctx: dict[str, Any],
    quotes: dict[str, Any] | None = None,
) -> str:
    """A4 Editorial Travel Dossier PDF markup."""
    pal = trip.get("_palette") or {}
    day_colors = pal.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C"]
    days = trip.get("days") or []
    region = str(trip.get("region") or trip.get("destination") or "")
    batches = overview_batches(days)
    assumptions = collect_pending_assumptions(trip)

    date_span = f"{format_day_date(days[0], 1, short=True)} – {format_day_date(days[-1], len(days), short=True)}" if days else "待定"
    cover_facts = f"""
    <div class="facts-grid">
      <div class="fact-card"><span>日期与天数</span><strong>{_e(date_span)} · {len(days)} 天</strong></div>
      <div class="fact-card"><span>路线走向</span><strong>{_e(_route_chain(days))}</strong></div>
      <div class="fact-card"><span>预算口径</span><strong>{_e(_budget_summary(trip))}</strong></div>
      <div class="fact-card"><span>审核状态</span><strong>V1 审阅初稿 · 待确认</strong></div>
    </div>
    """

    ov_rows = []
    for idx, d in enumerate(days, 1):
        color = day_colors[(idx - 1) % len(day_colors)]
        n_stops = len([s for s in d.get("stops") or [] if not s.get("optional")])
        level = min(5, max(1, (n_stops + 1) // 2))
        bars = "".join(f'<i class="{"on" if i < level else ""}"></i>' for i in range(5))
        ov_rows.append(f"""
        <div class="ov-row">
          <div class="ov-day"><b style="color:{color}">DAY {idx:02d}</b><small>{_e(format_day_date(d, idx, short=True))}</small></div>
          <div class="ov-main"><strong>{_e(d.get("city", ""))} · {_e(d.get("title", ""))}</strong><p>{_e(d.get("summary", ""))}</p></div>
          <div class="ov-meta"><div>{n_stops} 主线站</div><div class="intensity" title="强度">{bars}</div></div>
        </div>
        """)

    decisions_html = []
    if assumptions:
        li = "".join(
            f'<li><strong>[{_e(a.get("scope"))}] {_e(a.get("item"))}</strong>'
            + (f' — 兜底：{_e(a["fallback"])}' if a.get("fallback") else "")
            + "</li>"
            for a in assumptions
        )
        decisions_html.append(f'<div class="callout-warn"><h3>⚠️ 待出行前官方复核与显式假设（请审阅确认）</h3><ul>{li}</ul></div>')

    if trip.get("recommendation") or trip.get("pace_note"):
        decisions_html.append(
            '<div class="info-card" style="margin-bottom:10px">'
            '<div class="kicker">EDITORIAL NOTE · 规划主线判断</div>'
            + (f'<p style="margin-bottom:4px"><strong>推荐理由：</strong>{_e(trip["recommendation"])}</p>' if trip.get("recommendation") else "")
            + (f'<p><strong>最紧路段提醒：</strong>{_e(trip["pace_note"])}</p>' if trip.get("pace_note") else "")
            + "</div>"
        )

    quotes_html = render_quotes_section(quotes)
    if quotes_html:
        decisions_html.append(quotes_html)

    hotels = trip.get("hotels") or []
    if hotels:
        hcards = []
        for h in hotels:
            if not isinstance(h, dict):
                continue
            p_str = f"（{_e(h['price'])}）" if h.get("price") else ""
            hcards.append(
                f'<div class="info-card"><div class="kicker">{_e(h.get("area", "住宿建议"))} · {_e(h.get("nights", ""))}</div>'
                f'<h4>{_e(h.get("name", ""))} {p_str}</h4>'
                f'<p>{_e(h.get("reason", ""))}</p></div>'
            )
        decisions_html.append(f'<div class="section-head"><h2>住宿片区比选</h2><span>优先减少换酒店折腾</span></div><div class="cards-2">{"".join(hcards)}</div>')

    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict)]
    if stays:
        scards = []
        for s in stays:
            nights_str = " / ".join(s.get("nights") or []) or "按日程"
            details = " ｜ ".join(filter(None, (s.get("location"), s.get("access"), s.get("check_in"), s.get("check_out"), s.get("note"))))
            scards.append(
                f'<div class="info-card"><div class="kicker">LODGING · {_e(nights_str)} · {_e(s.get("status", ""))}</div>'
                f'<h4>{_e(s.get("name", ""))}</h4><p>{_e(details)}</p></div>'
            )
        decisions_html.append(f'<div class="section-head"><h2>逐晚住宿与过夜安排</h2><span>按当地入住日核算间夜</span></div><div class="cards-2">{"".join(scards)}</div>')

    options = trip.get("options") or []
    if options:
        ocards = "".join(
            f'<div class="info-card"><div class="kicker">ALTERNATIVE OPTION</div>'
            f'<h4>{_e(o.get("name") if isinstance(o, dict) else o)}</h4>'
            f'<p>{_e(o.get("tradeoff") if isinstance(o, dict) else "")}</p></div>'
            for o in options
        )
        decisions_html.append(f'<div class="section-head"><h2>路线取舍与可选支线</h2><span>可直接挑选并入定稿</span></div><div class="cards-2">{ocards}</div>')

    day_blocks = []
    for idx, day in enumerate(days, 1):
        color = day_colors[(idx - 1) % len(day_colors)]
        stop_rows = []
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            t_str = "–".join(str(stop[k]) for k in ("start", "end") if stop.get(k)) or "弹性"
            leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
            leg_text = " · ".join(str(leg[k]) for k in ("mode", "line", "detail", "duration") if leg.get(k))
            opt_cls = " opt" if stop.get("optional") else ""
            status_pill = f'<span class="pill">{_e(stop["status"])}</span>' if stop.get("status") else ""
            opt_pill = '<span class="pill alert">虚线备选</span>' if stop.get("optional") else ""
            bks = stop_bookings(trip, stop)
            bk_line = (
                '<div class="stop-leg" style="color:var(--primary)"><strong>预约/购买</strong>：'
                + "；".join(f"{_e(b.get('name'))}（{_e(b.get('requirement') or b.get('status') or '')}）" for b in bks)
                + "</div>"
                if bks
                else ""
            )
            stop_rows.append(f"""
            <div class="stop-row{opt_cls}">
              <div class="stop-col-time"><span class="idx" style="background:{color}">{s_idx}</span>{_e(t_str)}</div>
              <div>
                <div class="stop-head">
                  <div><strong>{_e(stop.get("name", ""))}</strong> {f'<small>{_e(stop["local"])}</small>' if stop.get("local") and stop["local"] != stop.get("name") else ''}</div>
                  <div>{opt_pill} {status_pill}</div>
                </div>
                {f'<p class="stop-body-p">{_e(stop.get("action") or stop.get("highlight"))}</p>' if (stop.get("action") or stop.get("highlight")) else ''}
                {f'<div class="stop-deadline">⏰ 截止：{_e(stop["deadline"])}</div>' if stop.get("deadline") else ''}
                {bk_line}
                {f'<div class="stop-leg">下一程 · {_e(leg_text)}</div>' if leg_text else ''}
              </div>
            </div>
            """)

        cutoffs = _day_cutoffs(day, region=region)
        cutoff_box = ""
        if cutoffs:
            cli = "".join(
                f'<li><strong>{_e(c["leg"])}</strong>：{_e(c["deadline"]["display"])}（{_e(c["deadline"]["explanation"])}）</li>'
                for c in cutoffs
            )
            cutoff_box = f'<div class="callout-warn" style="margin-top:8px"><h3>最晚离开倒推节点</h3><ul>{cli}</ul></div>'

        planb = ""
        alts = day.get("alternatives") or []
        notes = day.get("notes") or []
        if alts or notes:
            items = []
            for a in alts:
                if isinstance(a, dict):
                    items.append(f'<li><strong>{_e(a.get("when", "备选"))}</strong>（替换 {_e(a.get("replace", "对应路段"))}）：{_e(a.get("plan", ""))}</li>')
            for n in notes:
                items.append(f'<li>提醒：{_e(n)}</li>')
            planb = f'<div class="planb-box"><strong>雨天 / 体力不足备选（B 方案）与提醒</strong><ul>{"".join(items)}</ul></div>'

        stay_obj = day_stay(trip, day)
        stay_txt = stay_obj.get("name") if stay_obj else day.get("overnight")
        meta_parts = [x for x in (format_day_date(day, idx), f"住宿：{stay_txt}" if stay_txt else "", day.get("transport_summary")) if x]
        day_blocks.append(f"""
        <section class="day-sheet">
          <div class="day-head">
            <div class="day-num" style="background:{color}">{idx:02d}</div>
            <div class="day-head-text">
              <h3>{_e(day.get("city", ""))} · {_e(day.get("title", ""))}</h3>
              <div class="meta">{_e(" ｜ ".join(meta_parts))}</div>
              {f'<div class="summary">{_e(day["summary"])}</div>' if day.get("summary") else ''}
            </div>
          </div>
          <div class="timeline">{"".join(stop_rows)}</div>
          {cutoff_box}
          {planb}
        </section>
        """)

    bookings_html = render_bookings_section(trip)
    sources = trip.get("sources") or []
    sources_html = ""
    if sources:
        sli_items = []
        for s in sources:
            if not isinstance(s, dict):
                continue
            safe_url = _pub_url(s.get("url"))
            title_clean = sanitize_public_text(str(s.get("title") or ""), allow_nav_query=False).strip()
            if not safe_url and not title_clean:
                continue  # Rejected private URL with no separate public title: omit completely
            label = title_clean or safe_url
            head = f'<a href="{escape(safe_url, quote=True)}">{escape(label, quote=True)}</a>' if safe_url else escape(label, quote=True)
            chk = f' <span style="color:var(--muted)">（核实日：{_e(s["checked"])}）</span>' if s.get("checked") else ""
            sli_items.append(f"<li>{head}{chk}</li>")
        if sli_items:
            sources_html = f'<section style="margin-top:16px"><div class="section-head"><h2>官方资料与核实日期</h2><span>出行前请以官网实时公告为准</span></div><ol class="sources-list">{"".join(sli_items)}</ol></section>'

    print_css = f"""
    @page {{
      size: A4;
      margin: 13mm 14mm 14mm;
      background: {pal.get("paper", "#FAF8F5")};
      @bottom-right {{ content: counter(page) " / " counter(pages); font: 9px system-ui,sans-serif; color: #767A82; }}
    }}
    body {{ font-size: 12px; line-height: 1.5; }}
    .hero-title {{ font-size: 32px; margin-bottom: 6px; }}
    .hero-sub {{ font-size: 13px; }}
    .page-break {{ break-before: page; }}
    @media screen {{ body {{ max-width: 820px; margin: 24px auto; padding: 36px 44px; box-shadow: 0 12px 40px rgba(0,0,0,0.08); border-radius: 16px; }} }}
    """

    quotes_css = _quotes_table_css() if quotes_html else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>{_e(trip.get("title", "旅行方案初稿"))}</title>
<style>{_base_css(pal)}{quotes_css}{print_css}</style></head>
<body>
  <section class="cover">
    <div class="mast">
      <div class="mast-left"><span class="mast-dot"></span><span>TRAVEL DOSSIER · V1 PROPOSAL</span></div>
      <div class="mast-right">版本 {_e(trip.get("revision", "v1"))}</div>
    </div>
    <h1 class="hero-title">{_e(trip.get("title", "旅行方案"))}</h1>
    {f'<p class="hero-sub">{_e(trip["subtitle"])}</p>' if trip.get("subtitle") else ''}
    {cover_facts}
    <div class="map-card">{route_map(batches[0], pal, width=920, height=560, compact=True, basemap_art=trip.get("overview_basemap"), art_fn=ctx.get("art"))}</div>
    <div class="overview-grid">{"".join(ov_rows)}</div>
  </section>

  <section class="page-break">
    {"".join(decisions_html)}
    <div class="section-head" style="margin-top:18px"><h2>逐日详细方案</h2><span>确认后即可进入 Final 离线手册与小红书每日图制作</span></div>
    {"".join(day_blocks)}
    {bookings_html}
    {sources_html}
  </section>
</body>
</html>
"""


def render_bookings_section(trip: dict[str, Any]) -> str:
    bookings = [b for b in (trip.get("bookings") or []) if isinstance(b, dict)]
    if not bookings:
        return ""
    cards = []
    for b in bookings:
        req = str(b.get("requirement") or "待核实")
        cls = "alert" if "必须" in req or "待核实" in req else ""
        meta = " · ".join(filter(None, (b.get("when"), b.get("scope"), b.get("status"))))
        act_by = f'<div class="stop-deadline" style="margin-top:4px">办理时机：{_e(b["action_by"])}</div>' if b.get("action_by") else ""
        safe_url = _pub_url(b.get("url"))
        link = f'<a href="{escape(safe_url, quote=True)}" style="color:var(--primary);font-weight:700">官方入口 ↗</a>' if safe_url else ""
        chk = f'<span style="color:var(--muted)">核对日：{_e(b["checked"])}</span>' if b.get("checked") else ""
        foot = " ｜ ".join(filter(None, (link, chk)))
        cards.append(
            f'<div class="info-card"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px">'
            f'<h4>{_e(b.get("name", ""))}</h4><span class="pill {cls}">{_e(req)}</span></div>'
            f'<p style="color:var(--muted);font-size:10.8px;margin-bottom:4px">{_e(meta)}</p>'
            f'<p>{_e(b.get("action", ""))}</p>{act_by}'
            + (f'<div style="margin-top:6px;font-size:10.8px">{foot}</div>' if foot else "")
            + "</div>"
        )
    return f'<section style="margin-top:16px"><div class="section-head"><h2>提前预约与购买清单</h2><span>合并去重主线与备选预订事项</span></div><div class="cards-2">{"".join(cards)}</div></section>'


def render_bookings_pdf(trip: dict[str, Any]) -> str:
    """Standalone printable A4 Booking & Advance Reservation Checklist PDF."""
    pal = trip.get("_palette") or {}
    print_css = f"""
    @page {{ size: A4; margin: 13mm 14mm 14mm; background: {pal.get("paper", "#FAF8F5")};
      @bottom-right {{ content: counter(page) " / " counter(pages); font: 9px system-ui,sans-serif; color: #767A82; }} }}
    body {{ font-size: 12px; line-height: 1.5; }}
    .hero-title {{ font-size: 28px; margin-bottom: 6px; }}
    """
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict)]
    stay_sec = ""
    if stays:
        scards = "".join(
            f'<div class="info-card"><div class="kicker">{_e(" / ".join(s.get("nights") or []))} · {_e(s.get("status", ""))}</div>'
            f'<h4>{_e(s.get("name", ""))}</h4><p>{_e(" ｜ ".join(filter(None, (s.get("location"), s.get("access"), s.get("note")))))}</p></div>'
            for s in stays
        )
        stay_sec = f'<div class="section-head"><h2>逐晚住宿与过夜核对</h2><span>仅标明已订的才属已有订单</span></div><div class="cards-2">{scards}</div>'
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>提前预约与购买清单 · {_e(trip.get("title", ""))}</title>
<style>{_base_css(pal)}{print_css}</style></head><body>
  <div class="mast"><div class="mast-left"><span class="mast-dot"></span><span>ADVANCE BOOKING CHECKLIST</span></div>
  <div class="mast-right">版本 {_e(trip.get("revision", "v1"))}</div></div>
  <h1 class="hero-title">{_e(trip.get("title", ""))} · 提前预约与购买清单</h1>
  <p class="hero-sub">本清单汇总全部主线与可选支线的住宿、门票、交通和行李寄存事项；价格、放票与退改规则以官方最新页面为准。</p>
  {stay_sec}
  {render_bookings_section(trip) or '<div class="info-card" style="margin-top:14px"><p>已核对，本行程无必须提前预约或预购的限额项目。</p></div>'}
</body></html>"""


def render_overview_poster(trip: dict[str, Any], ctx: dict[str, Any]) -> str:
    """High-resolution 1520px Editorial Master Route Overview PNG for phone & desktop quick glance."""
    pal = trip.get("_palette") or {}
    day_colors = pal.get("day_colors") or ["#C04830", "#2A5A78", "#2E6B52", "#7C4D8C"]
    days = trip.get("days") or []
    batches = overview_batches(days, max_days_per_map=10)

    cards = []
    for idx, d in enumerate(days, 1):
        color = day_colors[(idx - 1) % len(day_colors)]
        main_stops = [s["name"] for s in d.get("stops") or [] if not s.get("optional")]
        chain = " → ".join(main_stops[:6]) + (" …" if len(main_stops) > 6 else "")
        cards.append(f"""
        <div class="ov-card">
          <div class="ov-badge" style="background:{color}">DAY {idx:02d}</div>
          <div class="ov-date">{_e(format_day_date(d, idx, short=True))} · {_e(d.get("city", ""))}</div>
          <h3>{_e(d.get("title", ""))}</h3>
          <p>{_e(chain)}</p>
        </div>
        """)

    extra_css = """
    body { padding: 44px 54px 48px; width: 1520px; }
    .hero-title { font-size: 46px; margin-bottom: 8px; }
    .hero-sub { font-size: 19px; margin-bottom: 18px; }
    .cards-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 16px; margin-top: 22px; }
    .ov-card { background: var(--surface); border: 1px solid var(--hairline); border-radius: 14px; padding: 18px 20px; }
    .ov-badge { display: inline-block; color: #fff; font-size: 12px; font-weight: 800; letter-spacing: 0.08em; padding: 3px 10px; border-radius: 999px; margin-bottom: 8px; }
    .ov-date { font-size: 13px; color: var(--muted); font-weight: 600; margin-bottom: 5px; }
    .ov-card h3 { font-family: var(--serif); font-size: 20px; color: var(--ink); margin-bottom: 7px; line-height: 1.3; }
    .ov-card p { font-size: 13.5px; color: var(--ink-soft); line-height: 1.55; }
    """
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>{_e(trip.get("title", "总路线图"))}</title>
<style>{_base_css(pal)}{extra_css}</style></head>
<body>
  <div class="mast">
    <div class="mast-left"><span class="mast-dot"></span><span>MASTER ROUTE OVERVIEW · 行程总路线图</span></div>
    <div class="mast-right">版本 {_e(trip.get("revision", "v1"))} · {len(days)} 天</div>
  </div>
  <h1 class="hero-title">{_e(trip.get("title", "旅行总路线图"))}</h1>
  {f'<p class="hero-sub">{_e(trip["subtitle"])}</p>' if trip.get("subtitle") else ''}
  <div class="map-card" style="padding:10px">{route_map(batches[0], pal, width=1360, height=860, compact=False, basemap_art=trip.get("overview_basemap"), art_fn=ctx.get("art"))}</div>
  <div class="cards-grid">{"".join(cards)}</div>
</body>
</html>
"""
