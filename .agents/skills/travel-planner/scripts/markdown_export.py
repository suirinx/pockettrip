"""Unidirectional Markdown roadbook exporter derived from trip.json.

Produces clean human-readable itinerary.md strictly from trip.json without ever
touching the user's personal notes.md or private/ folder.
"""
from __future__ import annotations

from typing import Any

from boundary import sanitize_public_text, sanitize_public_url
from schema_model import collect_pending_assumptions, format_day_date
from stop_policy import is_optional_stop, normalize_budget_items, optional_reason


def _pub_text(val: Any) -> str:
    if val is None:
        return ""
    return sanitize_public_text(str(val), allow_nav_query=False)


def _pub_url(val: Any) -> str:
    return sanitize_public_url(val, allow_nav_query=False) if val else ""


def render_itinerary_markdown(trip: dict[str, Any]) -> str:
    lines: list[str] = []
    title = trip.get("title", "旅行路书")
    subtitle = trip.get("subtitle", "")
    revision = trip.get("revision", "v1")
    days = trip.get("days") or []

    lines.append(f"# {title}")
    if subtitle:
        lines.append(f"\n> **{subtitle}** · 版本 `{revision}`（由 `trip.json` 自动同步派生；个人随手记请写入同目录 `notes.md`，含订单号/证件号的凭证请放入 `private/`）\n")
    else:
        lines.append(f"\n> 版本 `{revision}`（由 `trip.json` 自动同步派生；个人随手记请写入 `notes.md`）\n")

    # 1. Overview
    lines.append("## 1. 行程概览\n")
    date_span = f"{days[0].get('date', 'TBD')} 至 {days[-1].get('date', 'TBD')}" if days else "待定"
    cities = " → ".join(dict.fromkeys(_pub_text(d.get("city", "")) for d in days if d.get("city")))
    lines.append(f"- **日期与天数**：{date_span}（共 {len(days)} 天）")
    if cities:
        lines.append(f"- **路线走向**：`{cities}`")
    if trip.get("travelers"):
        lines.append(f"- **同行人员**：{trip['travelers']}")
    budget = trip.get("budget")
    if isinstance(budget, dict):
        parts = [str(budget.get(k)) for k in ("currency", "range", "scope", "note") if budget.get(k)]
        if parts:
            lines.append(f"- **预算口径**：{' · '.join(parts)}")
    elif budget:
        lines.append(f"- **预算口径**：{budget}")
    if trip.get("recommendation"):
        lines.append(f"- **推荐核心理由**：{trip['recommendation']}")
    if trip.get("pace_note"):
        lines.append(f"- **节奏与最紧路段提示**：{trip['pace_note']}")
    lines.append("")

    # Explicit assumptions & pending verifications banner
    assumptions = collect_pending_assumptions(trip)
    if assumptions:
        lines.append("### ⚠️ 待官方复核与显式假设（已贯穿至所有产物）\n")
        lines.append("| 范围 | 待复核/假设事项 | 状态 | 兜底备选 / 截止 |")
        lines.append("| --- | --- | --- | --- |")
        for a in assumptions:
            fb = _pub_text(" / ".join(filter(None, (a.get("fallback"), a.get("deadline")))) or "出行前按官方渠道核实").replace("|", "/")
            lines.append(f"| {_pub_text(a.get('scope', '全程'))} | {_pub_text(a.get('item', '')).replace('|', '/')} | {_pub_text(a.get('status', '待复核'))} | {fb} |")
        lines.append("")

    # Hotels & Route Options
    hotels = trip.get("hotels") or []
    if hotels:
        lines.append("## 2. 住宿片区建议\n")
        lines.append("| 片区 / 晚数 | 推荐酒店 / 档位 | 参考价位 | 选址理由与行李衔接 |")
        lines.append("| --- | --- | --- | --- |")
        for h in hotels:
            if isinstance(h, dict):
                area = " · ".join(filter(None, (h.get("area"), h.get("nights"))))
                name = " · ".join(filter(None, (h.get("name"), h.get("tier"))))
                lines.append(f"| {area} | {name} | {h.get('price', '-')} | {h.get('reason', '-')} |")
        lines.append("")

    options = trip.get("options") or []
    if options:
        lines.append("### 路线取舍与核心备选对比\n")
        for opt in options:
            if isinstance(opt, dict):
                lines.append(f"- **{opt.get('name', '备选方案')}**：{opt.get('tradeoff', '')}")
            else:
                lines.append(f"- {opt}")
        lines.append("")

    # Structured Stays (per local night)
    stays = [s for s in (trip.get("stays") or []) if isinstance(s, dict)]
    if stays:
        lines.append("### 逐晚住宿与过夜核算\n")
        lines.append("| 间夜 | 住宿 / 过夜方案 | 状态 | 位置、交通与提醒 |")
        lines.append("| --- | --- | --- | --- |")
        for s in stays:
            n_str = " / ".join(s.get("nights") or []) or "-"
            s_name = _pub_text(s.get("name", ""))
            s_local_raw = _pub_text(s.get("local", ""))
            s_local = f" (`{s_local_raw}`)" if s_local_raw and s_local_raw != s_name else ""
            det = _pub_text(" · ".join(filter(None, (s.get("location"), s.get("access"), s.get("check_in"), s.get("check_out"), s.get("note")))))
            lines.append(f"| {n_str} | **{s_name}**{s_local} | {_pub_text(s.get('status', '-'))} | {det.replace('|', '/')} |")
        lines.append("")

    # 3. Daily Details
    lines.append("## 3. 每日详细行程\n")
    for idx, day in enumerate(days, 1):
        dlabel = format_day_date(day, idx)
        city = _pub_text(day.get("city", ""))
        title_d = _pub_text(day.get("title", ""))
        lines.append(f"### Day {idx}（{dlabel}）· {city}" + (f"：{title_d}" if title_d else ""))
        lines.append("")
        if day.get("summary"):
            lines.append(f"> {day['summary']}\n")
        meta = []
        if day.get("overnight"):
            meta.append(f"**住宿**：{day['overnight']}")
        if day.get("zone"):
            meta.append(f"**时区**：{day['zone']}")
        if day.get("transport_summary"):
            meta.append(f"**当日交通脉络**：{day['transport_summary']}")
        if meta:
            lines.append("- " + " ｜ ".join(meta))
            lines.append("")

        lines.append("| 序号 | 时间 | 站点（含当地名） | 状态 / 截止 | 现场执行与下程衔接 |")
        lines.append("| :---: | --- | --- | --- | --- |")
        for s_idx, stop in enumerate(day.get("stops") or [], 1):
            t_str = "–".join(str(stop[k]) for k in ("start", "end") if stop.get(k)) or "弹性"
            name = _pub_text(stop.get("name", ""))
            sub = _pub_text(stop.get("subtitle") or "").strip()
            local_clean = _pub_text(stop.get("local") or "").strip()
            local = f" (`{local_clean}`)" if local_clean and local_clean != name else ""
            st_raw = _pub_text(stop.get("status") or "").strip()
            is_opt = is_optional_stop(stop)
            opt_note = _pub_text(optional_reason(stop)).strip()
            if is_opt:
                name = f"[非必去 · 备选] {name}"
            dl_clean = _pub_text(stop.get("deadline") or "").strip()
            status_parts = [x for x in (st_raw, f"截止：{dl_clean}" if dl_clean else "") if x]
            status_str = "<br>".join(status_parts) or "-"
            body_parts = []
            if sub:
                body_parts.append(f"*{sub}*")
            if stop.get("action") or stop.get("highlight"):
                body_parts.append(_pub_text(stop.get("action") or stop.get("highlight")))
            if opt_note and opt_note != st_raw:
                body_parts.append(f"💡 *择优调整*：{opt_note}")
            leg = stop.get("leg") if isinstance(stop.get("leg"), dict) else {}
            leg_text = _pub_text(" · ".join(str(leg[k]) for k in ("mode", "line", "detail", "duration") if leg.get(k)))
            if leg_text:
                body_parts.append(f"→ *下程*：{leg_text}")
            def _cell(val: str) -> str:
                return val.replace("\r\n", "\n").replace("\n", "<br>").replace("|", "\\|")

            status_str = _cell("<br>".join(status_parts) or "-")
            body_str = _cell("<br>".join(body_parts))
            name_cell = _cell(f"**{name}**{local}")
            lines.append(f"| {s_idx:02d} | {t_str} | {name_cell} | {status_str} | {body_str} |")
        lines.append("")

        meals = [m for m in (day.get("meals") or []) if isinstance(m, dict) and m.get("picks")]
        if meals:
            lines.append("**🍽️ 本日三餐 · 周边高口碑顺路美食推荐**：\n")
            lines.append("| 餐次与时段 | 顺路片区 | 推荐店铺（含招牌、人均与支付/营业提醒） |")
            lines.append("| --- | --- | --- |")
            for m in meals:
                m_col = " · ".join(filter(None, (m.get("meal"), m.get("time"))))
                a_col = str(m.get("area") or "-")
                p_items = []
                for pk in m.get("picks") or []:
                    if not isinstance(pk, dict) or not pk.get("name"):
                        continue
                    meta_bits = [x for x in (pk.get("specialty"), pk.get("price"), pk.get("hours"), pk.get("pay"), pk.get("note")) if x]
                    pk_loc = f" (`{pk['local']}`)" if pk.get("local") and pk["local"] != pk["name"] else ""
                    p_items.append(f"**{pk['name']}**{pk_loc}" + (f"（{' · '.join(meta_bits)}）" if meta_bits else ""))
                lines.append(f"| {m_col} | {a_col} | {'<br>'.join(p_items).replace('|', '/')} |")
            lines.append("")

        alts = day.get("alternatives") or []
        if alts:
            lines.append("**🔀 弹性开关与备选路线（含精准路线图与时间点）**：\n")
            for alt in alts:
                if isinstance(alt, dict):
                    when = alt.get("when") or "按需触发"
                    rep = f"（调整：{alt['replace']}）" if alt.get("replace") else ""
                    lines.append(f"- **{when}**{rep}")
                    if alt.get("route"):
                        lines.append(f"  - **备选路线图**：`{alt['route']}`")
                    if alt.get("plan"):
                        lines.append(f"  - **执行说明**：{alt['plan']}")
                    tl = [t for t in (alt.get("timeline") or []) if isinstance(t, dict) and t.get("stop")]
                    if tl:
                        lines.append("")
                        lines.append("  | 时间点 | 节点 | 关键动作 / 衔接 |")
                        lines.append("  | --- | --- | --- |")
                        for row in tl:
                            lines.append(
                                f"  | `{row.get('time', '-')}` | **{str(row.get('stop', '')).replace('|', '/')}** | {str(row.get('note', '')).replace('|', '/')} |"
                            )
                        lines.append("")
            lines.append("")

        notes = day.get("notes") or []
        if notes:
            lines.append("**当日避坑与提醒**：\n")
            for n in notes:
                lines.append(f"- {n}")
            lines.append("")

    # 4. Budget Breakdown (canonical normalization for items[] label/amount, category/estimate, or breakdown[])
    budget_rows = normalize_budget_items(budget) if isinstance(budget, dict) else []
    if budget_rows:
        lines.append("## 4. 分项预算明细\n")
        cur = _pub_text(budget.get("currency", "CNY"))
        lines.append(f"| 类别 | 预估费用（{cur}） | 备注 |")
        lines.append("| --- | ---: | --- |")
        for item in budget_rows:
            cat = _pub_text(item.get("label") or item.get("category") or "").replace("|", "/")
            est = _pub_text(item.get("amount") if item.get("amount") not in (None, "") else item.get("estimate", "")).replace("|", "/")
            note = _pub_text(item.get("note") or "").replace("|", "/")
            lines.append(f"| {cat} | {est} | {note} |")
        lines.append("")

    # 4.5 Advance Bookings & Purchases
    bookings = [b for b in (trip.get("bookings") or []) if isinstance(b, dict)]
    if bookings:
        lines.append("## 5. 提前预约与购买清单\n")
        lines.append("| 需求等级 | 项目 | 适用时段 / 范围 | 办理时机与说明 | 状态 |")
        lines.append("| :---: | --- | --- | --- | --- |")
        for b in bookings:
            sc = _pub_text(" · ".join(filter(None, (b.get("when"), b.get("scope")))))
            desc = _pub_text(" · ".join(filter(None, (b.get("action_by"), b.get("action"))))).replace("|", "/")
            bname = _pub_text(b.get("name", ""))
            burl = _pub_url(b.get("url"))
            name = f"[{bname}]({burl})" if burl else bname
            lines.append(f"| {_pub_text(b.get('requirement', '待核实'))} | {name} | {sc} | {desc} | {_pub_text(b.get('status', '-'))} |")
        lines.append("")

    # 5. Pre-trip Checklist & Packing List
    packing = [g for g in (trip.get("packing") or []) if isinstance(g, dict) and g.get("items")]
    if packing:
        lines.append("## 6. 必带行李与随身物品清单\n")
        for grp in packing:
            icon = grp.get("icon") or "🎒"
            lines.append(f"### {icon} {grp.get('category', '行李分类')}\n")
            for it in grp.get("items") or []:
                if isinstance(it, str):
                    lines.append(f"- [ ] {it}")
                elif isinstance(it, dict) and it.get("item"):
                    tag = " **[必带]**" if (it.get("essential") or str(it.get("priority", "")).upper() == "P0") else ""
                    note = f" — {it['note']}" if it.get("note") else ""
                    lines.append(f"- [ ] **{it['item']}**{tag}{note}")
            lines.append("")

    checklist = trip.get("checklist") or []
    if checklist:
        lines.append("## 7. 行前准备倒计时清单\n")
        lines.append("| 截止节点 | 优先级 | 待办事项 | 备注 |")
        lines.append("| --- | :---: | --- | --- |")
        for row in checklist:
            if isinstance(row, dict):
                lines.append(f"| {row.get('due', '-')} | {row.get('priority', 'P1')} | [ ] {row.get('task', '')} | {row.get('note', '')} |")
        lines.append("")

    # 5.5 Worth-Buying Shopping Guide
    shopping_groups = [g for g in (trip.get("shopping") or []) if isinstance(g, dict) and g.get("items")]
    if shopping_groups:
        lines.append("## 🛍️ 值得购物清单（按顺路片区）\n")
        s_meta = trip.get("shopping_meta") if isinstance(trip.get("shopping_meta"), dict) else {}
        if s_meta.get("tax_free_tip"):
            lines.append(f"> **退税红线**：{s_meta['tax_free_tip']}\n")
        if s_meta.get("carry_tip"):
            lines.append(f"> **轻装带货**：{s_meta['carry_tip']}\n")
        for grp in shopping_groups:
            raw_icon = str(grp.get("icon") or "")
            icon = "" if raw_icon.isascii() else (raw_icon + " ")
            when = f"（{grp['when']}）" if grp.get("when") else ""
            lines.append(f"### {icon}{grp.get('area', '购物片区')}{when}\n")
            if grp.get("tax_free_note"):
                lines.append(f"- *退税/营业提示*：{grp['tax_free_note']}")
            for it in grp.get("items") or []:
                if not isinstance(it, dict) or not it.get("name"):
                    continue
                loc = f" (`{it['local']}`)" if it.get("local") and it["local"] != it["name"] else ""
                tag = f" `[{it['tag']}]`" if it.get("tag") else ""
                meta_bits = [x for x in (it.get("price"), it.get("store"), it.get("note")) if x]
                desc = f" — {' · '.join(meta_bits)}" if meta_bits else ""
                lines.append(f"- [ ] **{it['name']}**{loc}{tag}{desc}")
            lines.append("")

    # 6. Sources
    sources = trip.get("sources") or []
    if sources:
        src_lines: list[str] = []
        for s in sources:
            if not isinstance(s, dict):
                continue
            u = _pub_url(s.get("url"))
            t = _pub_text(s.get("title") or "").strip()
            if not u and not t:
                continue  # Rejected private URL with no separate public title: omit completely
            label = t or u
            chk = f"（核实日：{_pub_text(s['checked'])}）" if s.get("checked") else ""
            src_lines.append(f"- [{label}]({u}){chk}" if u else f"- {label}{chk}")
        if src_lines:
            lines.append("## 6. 官方信息核实来源\n")
            lines.extend(src_lines)
            lines.append("")

    # Final pass: scrub any inline private URLs inside prose/notes/stays/stops/meals/checklist
    return "\n".join(_pub_text(line) for line in lines).rstrip() + "\n"
