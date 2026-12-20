"""Modern Magazine Editorial 1280px Worth-Buying Shopping Guide Poster Renderer (值得购物清单.png).

Renders a crisp, publication-grade 1280px PNG organized by route area & visit timing,
featuring bilingual local store/item names, prices, tags, tax-free redlines, and city skyline.
"""
from __future__ import annotations

from html import escape
from typing import Any

from boundary import sanitize_public_text


def _e(v: Any) -> str:
    return escape(sanitize_public_text(str(v if v is not None else "")), quote=True)


def _tag_class(tag: str) -> str:
    t = str(tag or "")
    low = t.lower()
    if any(k in t for k in ("必买", "核心", "首推", "硬核")) or any(k in low for k in ("must-buy", "must buy", "core", "top pick", "hero")):
        return "tag-must"
    if any(k in t for k in ("限定", "新开", "抢", "独家")) or any(k in low for k in ("limited", "exclusive", "tokyo only")):
        return "tag-ltd"
    if any(k in t for k in ("伴手礼", "免提", "24h", "机场", "点心")) or any(k in low for k in ("gift", "duty-free", "airport", "24h", "snack", "carry")):
        return "tag-gift"
    return "tag-pick"


def render_shopping_poster(trip: dict[str, Any], ctx: dict[str, Any]) -> str:
    """Render standalone 1280px editorial shopping list PNG HTML markup."""
    groups = [g for g in (trip.get("shopping") or []) if isinstance(g, dict) and g.get("items")]
    if not groups:
        return ""

    is_en = str(trip.get("lang") or "zh").strip().lower() == "en"
    pal = ctx.get("palette") or trip.get("_palette") or {}
    primary = pal.get("primary", "#1E3246")
    accent = pal.get("accent", "#B93B2C")
    paper = pal.get("paper", "#FAF8F4")
    surface = pal.get("surface", "#FFFFFF")
    ink = pal.get("ink", "#17191C")
    ink_soft = pal.get("ink_soft", "#474B52")
    muted = pal.get("muted", "#767A82")
    hairline = pal.get("hairline", "#E5DFD6")

    meta = trip.get("shopping_meta") if isinstance(trip.get("shopping_meta"), dict) else {}
    default_title = f"{trip.get('title', 'Trip')} · Shopping Guide" if is_en else f"{trip.get('title', '旅行')} · 值得购物清单"
    default_sub = (
        "Organized by route & stop timing · local packaging names, indicative prices & tax-free carry-on notes"
        if is_en
        else "按行程动线顺路分区 · 含当地店招对照、参考价与带货/退税要点"
    )
    title = str(meta.get("title") or default_title).strip()
    subtitle = str(meta.get("subtitle") or default_sub).strip()
    local_script = str(meta.get("local") or "Shopping Picks").strip()
    tax_tip = str(meta.get("tax_free_tip") or "").strip()
    carry_tip = str(meta.get("carry_tip") or "").strip()

    total_items = sum(len(g.get("items") or []) for g in groups)

    # Skyline from first day that has skyline_art
    skyline_uri = ""
    art_fn = ctx.get("art")
    if art_fn:
        for d in trip.get("days") or []:
            if isinstance(d, dict) and d.get("skyline_art"):
                try:
                    skyline_uri = art_fn({"art": d["skyline_art"]})
                    if skyline_uri:
                        break
                except Exception:
                    pass
    sky_html = (
        f'<img class="skyline" src="{_e(skyline_uri)}" alt="">'
        if skyline_uri
        else f'<span class="edition-tag">{_e(trip.get("title", ""))} · {_e(trip.get("revision", "v1"))}</span>'
    )

    banner_parts: list[str] = []
    if tax_tip:
        tax_pill = "🛂 Tax-Free" if is_en else "🛂 退税红线"
        banner_parts.append(
            f'<div class="banner-box warn"><span class="b-pill warn">{tax_pill}</span><p>{_e(tax_tip)}</p></div>'
        )
    if carry_tip:
        carry_pill = "🎒 Carry-On" if is_en else "🎒 轻装带货"
        banner_parts.append(
            f'<div class="banner-box carry"><span class="b-pill carry">{carry_pill}</span><p>{_e(carry_tip)}</p></div>'
        )
    banner_html = f'<section class="top-banners">{"".join(banner_parts)}</section>' if banner_parts else ""

    area_tones = ("#246D92", "#9A443F", "#276C6E", "#6B4E8A", "#A65A2A", "#1E3246")
    cards_html: list[str] = []
    for gi, grp in enumerate(groups):
        tone = str(grp.get("color") or area_tones[gi % len(area_tones)])
        raw_icon = str(grp.get("icon") or "")
        icon = "" if raw_icon.isascii() else raw_icon
        area = str(grp.get("area") or f"分类 {gi + 1}").strip()
        when = str(grp.get("when") or "").strip()
        tf_note = str(grp.get("tax_free_note") or "").strip()

        rows_html: list[str] = []
        for it in grp.get("items") or []:
            if not isinstance(it, dict) or not str(it.get("name") or "").strip():
                continue
            nm = str(it.get("name") or "").strip()
            loc = str(it.get("local") or "").strip()
            tag = str(it.get("tag") or "").strip()
            price = str(it.get("price") or "").strip()
            store = sanitize_public_text(str(it.get("buy_at") or it.get("store") or "")).strip()
            note = sanitize_public_text(str(it.get("clerk_note") or it.get("note") or "")).strip()
            img_uri = ""
            if art_fn and (it.get("image") or it.get("art")):
                try:
                    img_uri = art_fn(it)
                except Exception:
                    img_uri = ""

            tag_h = f'<span class="it-tag {_tag_class(tag)}">{_e(tag)}</span>' if tag else ""
            price_h = f'<span class="it-price">{_e(price)}</span>' if price else ""
            local_lbl = "Local Sign" if is_en else "当地对照"
            loc_h = (
                f'<div class="it-local"><em>{local_lbl}</em>{_e(loc)}</div>'
                if loc and loc != nm
                else ""
            )
            where_prefix = f"Where: {store}" if (store and is_en) else (f"购买点：{store}" if store else "")
            sub_parts = [x for x in (where_prefix, note) if x]
            sub_h = f'<p class="it-note">{" · ".join(_e(x) for x in sub_parts)}</p>' if sub_parts else ""
            thumb_h = f'<div class="it-thumb"><img src="{_e(img_uri)}" alt=""></div>' if img_uri else ""
            rows_html.append(f"""
            <div class="shop-item{' has-thumb' if img_uri else ''}">
              {thumb_h}
              <div class="it-body">
                <div class="it-top">
                  <div class="it-title"><strong>{_e(nm)}</strong>{tag_h}</div>
                  {price_h}
                </div>
                {loc_h}
                {sub_h}
              </div>
            </div>
            """)

        tf_h = f'<div class="area-tf">{_e(tf_note)}</div>' if tf_note else ""
        icon_h = f'<span>{_e(icon)}</span>' if icon else '<span class="area-dot"></span>'
        cards_html.append(f"""
        <article class="area-card" style="--tone:{_e(tone)}">
          <div class="area-head">
            <div class="area-title">{icon_h}<h2>{_e(area)}</h2></div>
            {f'<span class="area-when">{_e(when)}</span>' if when else ''}
          </div>
          {tf_h}
          <div class="item-list">{"".join(rows_html)}</div>
        </article>
        """)

    # Balance 2-column grid cleanly; if odd count >= 3, span last card full-width when it fits neatly
    grid_cls = "shop-grid cols-1" if len(cards_html) == 1 else "shop-grid"
    if len(cards_html) > 2 and len(cards_html) % 2 == 1:
        cards_html[-1] = cards_html[-1].replace('<article class="area-card"', '<article class="area-card span-2"', 1)

    html_lang = "en" if is_en else "zh-CN"
    badge_sub = "Take-Home" if is_en else "值得买清单"
    count_txt = f"{len(groups)} Categories · {total_items} Real Picks" if is_en else f"{len(groups)} 大品类 · {total_items} 款实拍单品"
    footer_hint = (
        "Offline checklist · 1-tap copy local name · tap photo for fullscreen Show-Staff card in Offline Handbook HTML"
        if is_en
        else "离线打勾记已买 / 一键复制日文名 / 点图全屏问店员，见 行程总规划.html「带回国」页签"
    )

    return f"""<!doctype html>
<html lang="{html_lang}">
<head>
<meta charset="utf-8">
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: 1280px; min-height: 0; height: auto; background: {paper}; color: {ink}; font-family: "PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans SC",sans-serif; -webkit-print-color-adjust: exact; }}
.sheet {{ width: 1280px; padding: 20px 32px 24px; background: {paper}; }}

.masthead {{ display: flex; align-items: center; gap: 18px; padding-bottom: 14px; border-bottom: 2px solid {primary}; }}
.badge-box {{ flex: none; width: 132px; height: 78px; border-radius: 12px; background: {primary}; color: #fff; display: flex; flex-direction: column; align-items: center; justify-content: center; box-shadow: 0 5px 16px rgba(16,56,84,0.14); }}
.badge-box b {{ font: 700 26px/1 Georgia, serif; letter-spacing: 0.04em; }}
.badge-box span {{ font-size: 13px; letter-spacing: 0.08em; opacity: 0.92; margin-top: 5px; font-weight: 700; }}
.title-col {{ flex: 1; min-width: 0; }}
.title-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: nowrap; }}
.title-col h1 {{ font-family: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif; font-size: 31px; line-height: 1.15; font-weight: 700; color: {ink}; letter-spacing: -0.02em; }}
.count-pill {{ flex: none; font-size: 12.5px; font-weight: 800; padding: 3px 11px; border-radius: 999px; background: {pal.get("accent_soft", "#FDF0EE")}; color: {accent}; }}
.title-col p {{ font-size: 14.5px; line-height: 1.38; color: {ink_soft}; margin-top: 5px; font-weight: 500; }}
.local-script {{ flex: none; font: italic 30px/1.1 Georgia, serif; color: {primary}; opacity: 0.25; text-align: right; max-width: 240px; }}

.top-banners {{ margin-top: 14px; display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 12px; }}
.banner-box {{ display: flex; align-items: flex-start; gap: 10px; border-radius: 12px; padding: 10px 14px; font-size: 13.4px; line-height: 1.48; font-weight: 600; }}
.banner-box.warn {{ background: #FDF1EF; border: 1.2px solid #EBC4BD; color: #7C221A; }}
.banner-box.carry {{ background: #EEF5F7; border: 1.2px solid #C8DDE4; color: #194054; }}
.b-pill {{ flex: none; color: #fff; font-size: 11.8px; font-weight: 800; padding: 2px 9px; border-radius: 6px; white-space: nowrap; margin-top: 1px; }}
.b-pill.warn {{ background: #B8342A; }}
.b-pill.carry {{ background: #246D92; }}

.shop-grid {{ margin-top: 14px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: stretch; }}
.shop-grid.cols-1 {{ grid-template-columns: 1fr; }}
.area-card {{ background: {surface}; border: 1.2px solid #D9D2C6; border-top: 4px solid var(--tone); border-radius: 14px; padding: 14px 16px 12px; box-shadow: 0 6px 18px rgba(16,56,84,0.045); }}
.area-card.span-2 {{ grid-column: span 2; }}
.area-card.span-2 .item-list {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 16px; }}
.area-card.span-2 .shop-item {{ border-bottom: none; background: #FAF8F4; border: 1px solid #EAE4D9; border-radius: 10px; padding: 10px 12px; }}
.area-head {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; padding-bottom: 9px; border-bottom: 1.2px solid {hairline}; }}
.area-title {{ display: flex; align-items: center; gap: 7px; min-width: 0; }}
.area-title span {{ font-size: 19px; }}
.area-dot {{ width: 11px; height: 11px; border-radius: 50%; background: var(--tone); flex: none; display: inline-block; }}
.area-title h2 {{ font-family: "Songti SC","Noto Serif SC","STZhongsong",Georgia,serif; font-size: 19.5px; font-weight: 700; color: {ink}; line-height: 1.22; }}
.area-when {{ flex: none; font-size: 11px; font-weight: 700; color: #fff; background: var(--tone); padding: 3px 10px; border-radius: 999px; font-variant-numeric: tabular-nums; max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.area-tf {{ margin-top: 8px; background: #F7F5F0; border-radius: 8px; padding: 6px 10px; font-size: 12.2px; line-height: 1.44; color: #2A3F4D; font-weight: 600; }}

.item-list {{ display: flex; flex-direction: column; margin-top: 6px; }}
.shop-item {{ padding: 10px 2px; border-bottom: 1px dashed #E5DFD6; display: flex; flex-direction: row; align-items: flex-start; gap: 11px; }}
.shop-item:last-child {{ border-bottom: none; padding-bottom: 2px; }}
.it-thumb {{ flex: none; width: 78px; height: 78px; border-radius: 10px; background: #FFFFFF; border: 1px solid #E5DFD6; padding: 4px; display: flex; align-items: center; justify-content: center; overflow: hidden; }}
.it-thumb img {{ max-width: 100%; max-height: 100%; object-fit: contain; display: block; }}
.it-body {{ flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }}
.it-top {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; }}
.it-title {{ display: flex; align-items: center; gap: 7px; flex-wrap: wrap; min-width: 0; }}
.it-title strong {{ font-size: 15.2px; font-weight: 800; color: #122E44; line-height: 1.3; }}
.it-tag {{ flex: none; font-size: 11px; font-weight: 800; padding: 1px 7px; border-radius: 5px; white-space: nowrap; }}
.tag-must {{ background: #FDECE9; color: #B42E25; }}
.tag-ltd {{ background: #E9F0F6; color: #1E4466; }}
.tag-gift {{ background: #FBF1E3; color: #9A551F; }}
.tag-pick {{ background: #E8F4EE; color: #245C45; }}
.it-price {{ flex: none; font-size: 13px; font-weight: 800; color: #A65A2A; background: #F9EFE2; padding: 2px 9px; border-radius: 999px; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.it-local {{ display: inline-flex; align-items: center; gap: 6px; align-self: flex-start; font-size: 12.2px; font-weight: 600; color: #3D4E5E; background: #F4F1EB; border: 1px solid #E5DFD3; border-radius: 6px; padding: 2px 8px; max-width: 100%; }}
.it-local em {{ flex: none; white-space: nowrap; font-style: normal; font-size: 10.5px; font-weight: 800; color: {primary}; background: #E4EDF5; padding: 1px 6px; border-radius: 4px; }}
.it-note {{ font-size: 12.8px; line-height: 1.48; color: {ink_soft}; }}

.footer-bar {{ margin-top: 16px; padding-top: 13px; min-height: 54px; display: flex; align-items: center; gap: 14px; border-top: 1.2px solid {hairline}; }}
.html-hint {{ font-size: 12.8px; font-weight: 700; color: {primary}; background: #EDF3F7; border: 1px solid #D5E2EC; padding: 4px 12px; border-radius: 999px; }}
.skyline {{ height: 46px; max-width: 340px; object-fit: contain; margin-left: auto; mix-blend-mode: multiply; opacity: 0.90; }}
.edition-tag {{ margin-left: auto; font-size: 13px; color: {muted}; font-weight: 600; }}
</style>
</head>
<body>
  <div class="sheet">
    <header class="masthead">
      <div class="badge-box"><b>SHOP</b><span>{badge_sub}</span></div>
      <div class="title-col">
        <div class="title-row"><h1>{_e(title)}</h1><span class="count-pill">{count_txt}</span></div>
        <p>{_e(subtitle)}</p>
      </div>
      <div class="local-script">{_e(local_script)}</div>
    </header>
    {banner_html}
    <section class="{grid_cls}">{"".join(cards_html)}</section>
    <footer class="footer-bar">
      <span class="html-hint">{footer_hint}</span>
      {sky_html}
    </footer>
  </div>
</body>
</html>
"""
