"""Shopping catalog, take-home shelf selection, and carry-on luggage bar renderer."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from handbook_media import (
    _TRANSPARENT_GIF,
    _MediaStore,
    _e,
    _e_safe,
    _ic,
    _sanitize_text_urls,
    poster_data_uri,
)
from stop_policy import safe_public_entity_token
from trip_identity import resolve_trip_identity


def collect_shopping_catalog(
    trip: dict[str, Any],
    day_colors: list[str],
    art_fn: Any,
    media: _MediaStore,
) -> dict[str, Any]:
    """Collect, sanitize, and deduplicate shopping SKUs for both Final-Day Shelf and #shopping."""
    shopping_groups = [g for g in (trip.get("shopping") or []) if isinstance(g, dict) and g.get("items")]
    has_shopping = bool(shopping_groups)
    prod_meta_map: dict[str, dict[str, Any]] = {}
    shopping_catalog: list[dict[str, Any]] = []
    shopping_categories: list[str] = []
    luggage_items: list[dict[str, Any]] = []
    has_luggage_weights = False
    s_idx_global = 0

    for gi, grp in enumerate(shopping_groups):
        grp_cat = str(grp.get("category") or grp.get("short") or grp.get("area") or f"分类 {gi + 1}").strip()
        if grp_cat not in shopping_categories:
            shopping_categories.append(grp_cat)
        grp_items_out: list[dict[str, Any]] = []
        for it in grp.get("items") or []:
            if not isinstance(it, dict) or not str(it.get("name") or "").strip():
                continue
            s_idx_global += 1
            pid = str(it.get("item_id") or it.get("id") or f"sh-{s_idx_global}").strip()
            img_mid = ""
            if it.get("image") or it.get("art"):
                try:
                    uri = art_fn(it)
                    if uri:
                        img_mid = media.register(uri)
                except Exception:
                    img_mid = ""
            raw_wg = it.get("weight_g")
            weight_g = raw_wg if (type(raw_wg) is int and raw_wg > 0) else None
            if weight_g is not None:
                has_luggage_weights = True
            it_cat = str(it.get("category") or grp_cat).strip()
            if it_cat not in shopping_categories:
                shopping_categories.append(it_cat)
            tag = str(it.get("tag") or "").strip()
            tag_low = tag.lower()
            is_must = any(k in tag for k in ("必买", "核心", "首推", "限定", "硬核")) or any(
                k in tag_low for k in ("must", "core", "top pick", "limited", "essential")
            )
            loc_blob = tag + str(it.get("store") or "") + str(grp.get("area") or "")
            loc_low = loc_blob.lower()
            is_airport = (
                bool(it.get("airport_duty_free"))
                or any(k in loc_blob for k in ("机场", "免税店", "TIAT", "羽田", "安检后"))
                or any(k in loc_low for k in ("airport", "duty-free", "duty free", "haneda", "narita", "airside"))
            )
            is_take_home = bool(it.get("take_home", True))
            rec = {
                "pid": pid,
                "idx": s_idx_global,
                "group_idx": gi,
                "name": _sanitize_text_urls(it.get("name") or "").strip(),
                "local": _sanitize_text_urls(it.get("local") or "").strip(),
                "category": it_cat,
                "tag": tag,
                "price": str(it.get("price") or "").strip(),
                "store": _sanitize_text_urls(it.get("store") or "").strip(),
                "buy_at": _sanitize_text_urls(it.get("buy_at") or it.get("store") or grp.get("short") or grp.get("area") or "").strip(),
                "note": _sanitize_text_urls(it.get("note") or "").strip(),
                "clerk_note": _sanitize_text_urls(it.get("clerk_note") or "").strip(),
                "media_id": img_mid,
                "weight_g": weight_g,
                "is_must": is_must,
                "is_airport": is_airport,
                "is_take_home": is_take_home,
                "day": grp.get("day"),
                "area": _sanitize_text_urls(grp.get("area") or "").strip(),
            }
            luggage_items.append({"pid": pid, "name": rec["name"], "weight_g": weight_g})
            prod_meta_map[pid] = {
                "pid": pid,
                "name": rec["name"],
                "local": rec["local"] or rec["name"],
                "price": rec["price"],
                "buy_at": rec["buy_at"],
                "clerk_note": rec["clerk_note"],
                "note": rec["note"],
                "media_id": img_mid,
            }
            grp_items_out.append(rec)
        shopping_catalog.append({
            "group_idx": gi,
            "area": _sanitize_text_urls(grp.get("area") or f"分类 {gi + 1}").strip(),
            "category": grp_cat,
            "short": str(grp.get("short") or grp_cat).strip(),
            "when": str(grp.get("when") or "").strip(),
            "day": grp.get("day"),
            "color": str(grp.get("color") or day_colors[gi % len(day_colors)]),
            "tax_free_note": _sanitize_text_urls(grp.get("tax_free_note") or "").strip(),
            "items": grp_items_out,
        })

    # Featured take-home items for the End-of-Trip shelf at the end of the final day (balanced across categories)
    take_home_featured: list[dict[str, Any]] = []
    if has_shopping:
        by_cat: dict[str, list[dict[str, Any]]] = {}
        for grp in shopping_catalog:
            for rec in grp["items"]:
                if rec["is_take_home"]:
                    by_cat.setdefault(rec["category"], []).append(rec)
        cat_keys = list(by_cat.keys())
        round_i = 0
        while len(take_home_featured) < 8:
            added = False
            for ck in cat_keys:
                lst = by_cat[ck]
                if round_i < len(lst) and len(take_home_featured) < 8:
                    take_home_featured.append(lst[round_i])
                    added = True
            if not added:
                break
            round_i += 1

    return {
        "has_shopping": has_shopping,
        "prod_meta_map": prod_meta_map,
        "shopping_catalog": shopping_catalog,
        "shopping_categories": shopping_categories,
        "luggage_items": luggage_items,
        "has_luggage_weights": has_luggage_weights,
        "s_idx_global": s_idx_global,
        "take_home_featured": take_home_featured,
    }


def render_shopping_page(
    trip: dict[str, Any],
    days: list[dict[str, Any]],
    shop_bundle: dict[str, Any],
    *,
    media: _MediaStore,
    shopping_png: Path | None = None,
    trip_dir: Path | None = None,
    allow_cache: bool = False,
    media_quality: str = "original",
    use_cache: bool = True,
) -> tuple[str, dict[str, Any] | None]:
    """Render #shopping tab HTML and optional carry-on luggage weight payload."""
    if not shop_bundle["has_shopping"]:
        return "", None

    shopping_catalog = shop_bundle["shopping_catalog"]
    shopping_categories = shop_bundle["shopping_categories"]
    luggage_items = shop_bundle["luggage_items"]
    has_luggage_weights = shop_bundle["has_luggage_weights"]
    s_idx_global = shop_bundle["s_idx_global"]

    s_meta = trip.get("shopping_meta") if isinstance(trip.get("shopping_meta"), dict) else {}
    s_title = _sanitize_text_urls(s_meta.get("title") or "值得买与回国伴手礼图鉴").strip()
    s_sub = _sanitize_text_urls(
        s_meta.get("subtitle") or "附真实商品包装图，点击放大可直接亮屏问店员；支持按品类/机场免税筛选与离线记已买。"
    ).strip()
    s_tax = _sanitize_text_urls(s_meta.get("tax_free_tip") or "").strip()
    s_carry = _sanitize_text_urls(s_meta.get("carry_tip") or "").strip()

    s_banner_bits: list[str] = []
    if s_tax:
        s_banner_bits.append(f'<div class="shop-alert warn"><strong>{_ic("alert", 14)}退税核验要点</strong><p>{_e(s_tax)}</p></div>')
    if s_carry:
        s_banner_bits.append(f'<div class="shop-alert carry"><strong>{_ic("luggage", 14)}轻装带货策略</strong><p>{_e(s_carry)}</p></div>')
    shop_head_tools: list[str] = []
    s_banner_html = ""
    if s_banner_bits:
        shop_head_tools.append(
            f'<button type="button" class="chip-btn" id="btn-toggle-shop-tips" aria-expanded="false" aria-controls="shop-tips-panel">'
            f'{_ic("alert", 13)}<span>退税与轻装提示</span></button>'
        )
        s_banner_html = f'<div class="shop-drawer" id="shop-tips-panel" hidden><div class="shop-alerts">{"".join(s_banner_bits)}</div></div>'

    shop_poster_html = ""
    if shopping_png and shopping_png.is_file():
        s_uri, sw, sh = poster_data_uri(
            shopping_png,
            trip_dir=trip_dir,
            allow_cache=allow_cache,
            use_cache=use_cache,
            write_cache=use_cache,
            media_quality=media_quality,
        )
        if s_uri:
            s_mid = media.register(s_uri)
            s_dl_ext = ".png" if s_uri.startswith("data:image/png") else ".webp"
            s_dl_name = shopping_png.stem + s_dl_ext
            shop_head_tools.append(
                f'<button type="button" class="chip-btn" id="btn-toggle-shop-poster" aria-expanded="false" aria-controls="shop-poster-panel">'
                f'{_ic("layers", 13)}<span>1280 长图</span></button>'
            )
            shop_head_tools.append(
                f'<a class="chip-btn primary-soft" href="#" data-media-href="{_e(s_mid)}" download="{_e(s_dl_name)}">'
                f'{_ic("download", 13)}<span>保存购物清单图</span></a>'
            )
            shop_poster_html = f"""
            <div class="shop-drawer" id="shop-poster-panel" hidden>
              <div class="spf-body">
                <div class="spf-bar">
                  <button type="button" class="chip-btn" id="btn-zoom-shop-poster">{_ic("expand", 13)}<span>全屏放大</span></button>
                  <a class="chip-btn primary-soft" href="#" data-media-href="{_e(s_mid)}" download="{_e(s_dl_name)}">{_ic("download", 13)}<span>保存购物清单图</span></a>
                </div>
                <img id="shop-poster-img" src="{_TRANSPARENT_GIF}" data-media-id="{_e(s_mid)}" width="{sw}" height="{sh}" alt="值得购物清单高清图片">
              </div>
            </div>
            """

    luggage_bar_html = ""
    luggage_payload = None
    if has_luggage_weights:
        pub_tid = resolve_trip_identity(trip).public_trip_id
        ret_fid = str(s_meta.get("return_flight_id") or "").strip()
        pub_ret_fid = safe_public_entity_token(pub_tid, ret_fid, fallback="", prefix="flt") if ret_fid else ""
        default_cabin_kg: float | int = 7
        cabin_source_txt = "默认 7 kg"
        if ret_fid:
            for flt in trip.get("flights") or []:
                if isinstance(flt, dict) and str(flt.get("flight_id") or flt.get("id") or "").strip() == ret_fid:
                    bag_obj = flt.get("baggage")
                    if isinstance(bag_obj, dict) and isinstance(bag_obj.get("cabin_kg"), (int, float)) and bag_obj["cabin_kg"] > 0:
                        default_cabin_kg = bag_obj["cabin_kg"]
                        fno_lbl = _sanitize_text_urls(str(flt.get("flight_no") or "")).strip() or pub_ret_fid or "航班"
                        cabin_source_txt = f"返程 {fno_lbl} 限 {default_cabin_kg} kg"
                    break
        limit_choices = [7, 10]
        if default_cabin_kg not in limit_choices:
            limit_choices = [default_cabin_kg, *limit_choices]
        lim_btns = "".join(
            f'<button type="button" class="pf-btn{" active" if lim == default_cabin_kg else ""}" data-lug-limit="{lim}">{lim} kg</button>'
            for lim in limit_choices
        )
        luggage_payload = {
            "default_cabin_kg": default_cabin_kg,
            "return_flight_id": pub_ret_fid,
            "items": luggage_items,
        }
        luggage_bar_html = f"""
            <div class="luggage-card no-print" id="shop-luggage-bar" data-luggage-bar="1">
              <div class="lug-top">
                <span class="lug-title">{_ic("luggage", 15)}<span>返程随身行李称重</span><small style="font-weight:500;color:var(--muted)">({_e(cabin_source_txt)})</small></span>
                <span class="lug-stat" id="lug-stat">计算中…</span>
              </div>
              <div class="lug-track" aria-hidden="true"><div class="lug-fill" id="lug-fill"></div></div>
              <div class="lug-controls">
                <label class="lug-base-field" for="lug-base-kg"><span>基础背包</span><input class="lug-base-input" id="lug-base-kg" type="text" inputmode="decimal" value="0" aria-label="基础背包重量（千克）"><span>kg</span></label>
                <span>限重：</span>
                {lim_btns}
                <span class="lug-hint" id="lug-hint">勾选已买商品即可实时扣减随身行李余量</span>
              </div>
            </div>
            """

    cat_pills = ['<button type="button" class="pf-btn active" data-scat="all">全部品类</button>']
    for cat in shopping_categories:
        cat_pills.append(f'<button type="button" class="pf-btn" data-scat="{_e(cat)}">{_e(cat)}</button>')

    s_sections: list[str] = []
    for grp in shopping_catalog:
        gi = grp["group_idx"]
        cards_html: list[str] = []
        for rec in grp["items"]:
            pid = rec["pid"]
            copy_txt = rec["local"] or rec["name"]
            tag_cls = "tag-must" if rec["is_must"] else "tag-norm"
            photo_block = (
                f'<button type="button" class="sc-photo-btn" data-open-product="{pid}" aria-label="放大查看 {_e(rec["name"])} 包装图">'
                f'<img src="{_TRANSPARENT_GIF}" width="360" height="225" data-media-id="{rec["media_id"]}" alt="{_e(rec["name"])}">'
                f'<span class="sc-zoom-badge">{_ic("zoom", 12)}<span>指给店员看</span></span>'
                f'</button>'
                if rec["media_id"]
                else f'<div class="sc-photo-empty">{_ic("gift", 26)}</div>'
            )
            wt_pill_h = f'<span class="shop-wt-pill">{rec["weight_g"]} g</span>' if rec["weight_g"] else ""
            qty_ctrl_h = (
                f'<span class="sc-qty-wrap">'
                f'<button type="button" class="sc-qty-btn" data-qty-pid="{pid}" data-qty-delta="-1" aria-label="减少购买数量">−</button>'
                f'<span class="sc-qty-num" data-qty-val="{pid}">1</span>'
                f'<button type="button" class="sc-qty-btn" data-qty-pid="{pid}" data-qty-delta="1" aria-label="增加购买数量">+</button>'
                f'</span>'
                if has_luggage_weights
                else ""
            )
            clerk_h = f'<div class="sc-clue"><strong>认货特征：</strong>{_e(rec["clerk_note"])}</div>' if rec["clerk_note"] else ""
            loc_h = (
                f'<div class="local-sub"><span class="loc-tag">当地对照</span><b translate="no">{_e(rec["local"])}</b></div>'
                if rec["local"] and rec["local"] != rec["name"]
                else ""
            )
            meta_tags_h = (
                '<div class="sc-top-meta">'
                + (f'<span class="sc-tag {tag_cls}">{_e(rec["tag"])}</span>' if rec["tag"] else "")
                + ('<span class="sc-airport">机场免税</span>' if rec["is_airport"] else "")
                + "</div>"
                if (rec["tag"] or rec["is_airport"])
                else ""
            )
            cards_html.append(f"""
                <article class="shop-row shop-card" id="shop-item-{rec['idx']}" data-shop-group="sg-{gi}" data-shop-cat="{_e(rec['category'])}" data-shop-must="{"1" if rec['is_must'] else "0"}" data-shop-airport="{"1" if rec['is_airport'] else "0"}">
                  {photo_block}
                  <div class="sc-body">
                    <div class="sc-title-row">
                      <label class="sc-title-lbl" for="shop-chk-{rec['idx']}">
                        <strong>{_e(rec["name"])}</strong>
                      </label>
                      {f'<span class="price-pill">{_e(rec["price"])}</span>' if rec["price"] else ''}
                    </div>
                    {meta_tags_h}
                    {loc_h}
                    {f'<div class="sc-where">{_ic("pin", 12)}<span>{_e(rec["buy_at"])}</span></div>' if rec["buy_at"] else ''}
                    {clerk_h}
                    {f'<p class="shop-item-note">{_e(rec["note"])}</p>' if rec["note"] else ''}
                    <div class="sc-foot">
                      <label class="sc-chk-pill">
                        <input type="checkbox" id="shop-chk-{rec['idx']}" data-shop-chk="{pid}">
                        <span>已买</span>
                      </label>
                      {qty_ctrl_h}
                      {wt_pill_h}
                      <button type="button" class="copy-pill" data-copy="{_e(copy_txt)}" title="复制当地商品名">{_ic("copy", 12)}<span>复制</span></button>
                      {f'<button type="button" class="copy-pill" data-open-product="{pid}">{_ic("zoom", 12)}<span>大图</span></button>' if rec["media_id"] else ''}
                    </div>
                  </div>
                </article>
                """)

        day_link = grp["day"]
        day_btn_h = (
            f'<a class="shop-day-link" href="#day-{int(day_link)}" data-view="day-{int(day_link)}">看 D{int(day_link)} 行程 →</a>'
            if isinstance(day_link, int) and 1 <= day_link <= len(days)
            else ""
        )
        s_sections.append(f"""
            <section class="shop-section" id="shop-g-{gi}" data-shop-sec="sg-{gi}">
              <div class="shop-sec-head">
                <div class="shop-sec-title">
                  <span class="sec-dot" style="background:{_e(grp['color'])}"></span>
                  <h2>{_e(grp["area"])}</h2>
                  {f'<small>{_e(grp["when"])}</small>' if grp["when"] else ''}
                </div>
                <div class="shop-sec-right">
                  <span class="pack-stat" data-shop-stat="sg-{gi}">0/{len(cards_html)}</span>
                  {day_btn_h}
                </div>
              </div>
              {f'<div class="shop-sec-note">{_e_safe(grp["tax_free_note"])}</div>' if grp["tax_free_note"] else ''}
              <div class="shop-grid">{"".join(cards_html)}</div>
            </section>
            """)

    shopping_page = f"""
        <section id="shopping" class="page" data-tab="shopping">
          <header class="page-head shop-head">
            <div class="page-head-row">
              <div>
                <h1>{_e(s_title)}</h1>
                <p class="lede">{_e(s_sub)}</p>
              </div>
              {f'<div class="shop-head-tools no-print">{"".join(shop_head_tools)}</div>' if shop_head_tools else ''}
            </div>
          </header>
          {s_banner_html}
          {shop_poster_html}
          {luggage_bar_html}
          <div class="progress-card no-print" id="shop-progress-card">
            <div class="prog-top">
              <strong id="shop-progress-txt">购物进度：0 / {s_idx_global} 件已买（0%）</strong>
              <div class="prog-filters">
                <button type="button" class="pf-btn active" data-sfilter="all">全部</button>
                <button type="button" class="pf-btn" data-sfilter="todo">仅看未买</button>
                <button type="button" class="pf-btn" data-sfilter="airport">仅看机场免税</button>
                <button type="button" class="pf-btn" data-sfilter="must">仅看必买</button>
                <button type="button" class="pf-btn pf-reset" id="shop-reset-btn">清空已买</button>
              </div>
            </div>
            <div class="prog-track"><div class="prog-bar" id="shop-progress-bar"></div></div>
            <div class="cat-filter-row">{"".join(cat_pills)}</div>
          </div>
          <div class="empty-state" id="shop-empty-state" hidden>当前筛选条件下暂无商品，试试切换「全部」或「全部品类」。</div>
          <div class="shop-sections-stack">{"".join(s_sections)}</div>
        </section>
        """
    return shopping_page, luggage_payload
