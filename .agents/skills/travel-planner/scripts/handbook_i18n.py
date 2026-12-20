"""English UI localization layer for PocketTrip offline HTML handbooks (`lang: "en"`).

Default language remains `"zh"` so existing Chinese itineraries and tests are 100% unaffected.
When a trip sets `"lang": "en"`, `localize_handbook_html()` translates HTML chrome, dates,
counters, and ARIA labels cleanly while leaving `<script>` JSON payloads and SVG/data URIs intact.
"""
from __future__ import annotations

import re

_EN_MONTHS = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}
_EN_WEEKDAYS = {
    "周一": "Mon", "周二": "Tue", "周三": "Wed", "周四": "Thu",
    "周五": "Fri", "周六": "Sat", "周日": "Sun",
}

# Ordered longest-first so compound phrases translate before sub-phrases.
_EXACT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ('<html lang="zh-CN"', '<html lang="en"'),
    (" · 离线旅行指南</title>", " · Offline Pocket Guide</title>"),
    ("跳到正文内容", "Skip to content"),
    ("搜站点 / 美食 / 商品", "Search stops, food, items"),
    ("搜景点、餐厅、伴手礼、药妆、免税或酒店…", "Search stops, restaurants, souvenirs, hotels…"),
    ("按当地当前时刻定位", "Jump to current stop (local time)"),
    ("一键应急：回酒店 / 去机场", "Quick Rescue: Hotel / Airport"),
    ("回酒店或去机场应急卡", "Hotel & Airport Rescue Card"),
    ("记账与汇率退税", "Budget & FX / Tax-Free"),
    ("随身工具：记一笔 / 汇率退税", "Pocket Tools: Expenses & FX / Tax-Free"),
    ("切换浅色/深色模式", "Toggle light / dark theme"),
    ("切换浅色或深色主题", "Toggle light or dark theme"),
    ("当前处于微信或内置查看器预览，地图跳转可能被拦截", "Opened inside an in-app preview — map deep links may be blocked"),
    ("进入 Day 1", "Start Day 1"),
    ("逐日行程目录", "Daily Itinerary"),
    ("全程路线总览", "Full Route Overview"),
    ("全屏放大", "Fullscreen"),
    ("主线策略与节奏", "Route Strategy & Rhythm"),
    ("住宿方案与核验", "Stays & Check-In Details"),
    ("手绘交互路线图", "Illustrated Route Map"),
    ("本日手绘互动路线图", "Route Map"),
    ("点图上站号查换乘与最晚离开 · 纯地图 / 长图可切", "Tap pins for transit & cutoff tips · Map / Poster switch"),
    ("当前为「纯地图版」· 点图上圆点或路段可查离线换乘与最晚离开", "Clean Map View · Tap any pin or leg for offline transit details"),
    ("本日定位、天气与节奏要点", "Theme & Weather"),
    ("本日适用通票", "Day Transit Pass"),
    ("张通票回本线", "pass check"),
    ("交通通票回本线", "Transit Pass Break-Even"),
    ("展开地图", "Open"),
    ("收起地图", "Hide"),
    ("展开详情", "Details"),
    ("收起详情", "Compact"),
    ("Google 导航到此站", "Navigate with Google Maps"),
    ("Apple 导航到此站", "Navigate with Apple Maps"),
    ("高德导航到此站", "Navigate with Amap"),
    ("Google 导航到下一站", "Google Maps to Next Stop"),
    ("Apple 导航到下一站", "Apple Maps to Next Stop"),
    ("高德导航到下一站", "Amap to Next Stop"),
    ("Google 地图定位", "Google Maps Pin"),
    ("Apple 地图定位", "Apple Maps Pin"),
    ("高德地图定位", "Amap Pin"),
    ("Google 地图", "Google Maps"),
    ("Apple 地图", "Apple Maps"),
    ("高德地图", "Amap"),
    ("详细攻略 · 更多地图", "Tips & More Maps"),
    ("更多地图入口", "More map apps"),
    ("复制当地商品名", "Copy local name"),
    ("复制当地地名", "Copy local name"),
    ("复制地名", "Copy Name"),
    ("复制店名", "Copy Name"),
    ("复制地址", "Copy Address"),
    ("当地对照", "Local"),
    ("当地店招", "Local Sign"),
    ("就吃这家", "Pick This"),
    ("导航去吃", "Directions"),
    ("跳过此站", "Skip Stop"),
    ("已跳过", "Skipped"),
    ("非必去", "Optional"),
    ("弹性开关与备选路线", "Flexible Plan B Options"),
    ("套精准方案", "backup plans"),
    ("当日避坑与提醒", "Heads-Up & Local Tips"),
    ("当晚住宿", "Tonight's Stay"),
    ("住宿与当日提醒", "Stay & Daily Notes"),
    ("展开已打卡", "Show completed"),
    ("实线为主线 · 虚线为可选支线 · 点击标点直跳导航", "Solid = core route · Dashed = optional · Tap pins to navigate"),
    ("互动路线地图", "Interactive Route Map"),
    ("互动地图", "Map"),
    ("离线地图", "Offline Map"),
    ("值得买与回国伴手礼图鉴", "Souvenir & Shopping Guide"),
    ("附真实商品包装图，点击放大可直接亮屏问店员；支持按品类/机场免税筛选与离线记已买。", "Real product photos — tap any photo for a fullscreen 'Show Staff' card with live cabin-bag weight tracking."),
    ("返程随身行李称重", "Carry-On Weight Tracker"),
    ("勾选已买商品即可实时扣减随身行李余量", "Check off bought items to track remaining cabin-bag allowance live"),
    ("基础背包重量（千克）", "Base bag weight (kg)"),
    ("基础背包", "Base bag"),
    ("退税与轻装提示", "Tax-Free & Packing Tips"),
    ("轻装带货策略", "Light Packing Strategy"),
    ("退税核验要点", "Tax-Free Checklist"),
    ("指给店员看", "Show Staff"),
    ("认货特征：", "Look for: "),
    ("仅看必买", "Must-Buy"),
    ("仅看未买", "Remaining"),
    ("仅看机场免税", "Airport Duty-Free"),
    ("全部品类", "All Categories"),
    ("清空已买", "Reset"),
    ("保存购物清单图", "Save Shopping Poster"),
    ("行前清单", "Pre-Trip"),
    ("出行前必核", "Pre-Trip Verify"),
    ("展开核对", "Review"),
    ("今晚住宿 · 回酒店", "Tonight's Stay · Back to Hotel"),
    ("返程机场 · 去机场", "Return Flight · To Airport"),
    ("勾选状态实时保存在本机浏览器中（完全离线可用）。", "Saved locally in your browser — works 100% offline."),
    ("仅看必带", "Essentials"),
    ("仅看未勾", "Unpacked"),
    ("分项预算", "Budget Breakdown"),
    ("入境与签证要点", "Entry & Visa Essentials"),
    ("使领馆领保", "Embassy & Consular"),
    ("SIM / eSIM 与联网", "SIM / eSIM & Connectivity"),
    ("保存完整长图", "Save Poster"),
    ("保存纯地图", "Save Map"),
    ("切换完整长图版", "Switch to Poster View"),
    ("切换完整长图", "Switch to Poster"),
    ("完整长图", "Full Poster"),
    ("纯地图", "Clean Map"),
    ("在线导航", "Open Maps"),
    ("保存当前图", "Save Image"),
    ("回到顶部", "Back to top"),
    ("底部主导航", "Bottom navigation"),
    ("主导航", "Main navigation"),
    ("备选方案", "Plan B"),
    ("下一项", "Next Up"),
    ("下一程", "Next Leg"),
    ("已完成", "Done"),
    ("免税店", "Duty-Free"),
    ("机场免税", "Airport Duty-Free"),
    ("带回国", "Shopping"),
    ("总览", "Overview"),
    ("每日", "Days"),
    ("地图", "Map"),
    ("行前", "Prep"),
    ("导航", "Navigate"),
    ("定位", "Locate"),
    ("现在", "Now"),
    ("全屏", "Full"),
    ("打卡", "Done"),
    ("已吃", "Eaten"),
    ("已买", "Bought"),
    ("必买", "Must-Buy"),
    ("限定", "Limited"),
    ("免费", "Free"),
    ("关闭", "Close"),
    ("全部", "All"),
    ("Breakfast推荐", "Breakfast Picks"),
    ("Lunch推荐", "Lunch Picks"),
    ("Dinner推荐", "Dinner Picks"),
    ("Late-Night推荐", "Late-Night Picks"),
    ("Meal推荐", "Food Picks"),
    ("早餐推荐", "Breakfast Picks"),
    ("午餐推荐", "Lunch Picks"),
    ("晚餐推荐", "Dinner Picks"),
    ("宵夜推荐", "Late-Night Picks"),
    ("下午茶推荐", "Coffee & Snack Picks"),
    ("美食推荐", "Food Picks"),
    ("计算中…", "Calculating…"),
    ("加载中…", "Loading…"),
    ("待定", "TBD"),
)


def _localize_fragment(frag: str) -> str:
    # 1. Dates like "2027年4月10日 · 周六" -> "Apr 10, 2027 · Sat"
    def _rep_date(m: re.Match[str]) -> str:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        wd = m.group(4)
        base = f"{_EN_MONTHS.get(mo, str(mo))} {d}, {y}"
        if wd:
            return f"{base} · {_EN_WEEKDAYS.get(wd, wd)}"
        return base

    frag = re.sub(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:\s*·\s*(周[一二三四五六日]))?", _rep_date, frag)
    # 2. Counters & dynamic labels
    frag = re.sub(r"(\d+)\s*天\s*·\s*(\d+)\s*站", r"\1 Days · \2 Stops", frag)
    frag = re.sub(r"(\d+)\s*站\s*·\s*(\d+)\s*餐", lambda m: f"{m.group(1)} Stops · {m.group(2)} {'Meal' if m.group(2) == '1' else 'Meals'}", frag)
    frag = re.sub(r"(\d+)\s*选\s*1", r"\1 Picks", frag)
    frag = re.sub(r"(\d+)\s*选\s*(\d+)", r"\1 Picks", frag)
    frag = re.sub(r"换一家（其余\s*(\d+)\s*家）", r"Swap (\1 more)", frag)
    frag = re.sub(r"带回国\s*\((\d+)\)", r"Shopping (\1)", frag)
    frag = re.sub(r"出行前必核\s*(\d+)\s*项", r"Pre-Trip Checks (\1)", frag)
    frag = re.sub(r"购物进度：0\s*/\s*(\d+)\s*件已买（0%）", r"Bought: 0 / \1 items (0%)", frag)
    frag = re.sub(r"（(\d+)\s*张通票回本线）", r" (\1 pass break-even)", frag)
    frag = re.sub(r"（(\d+)\s*套精准方案）", r" (\1 backup plans)", frag)
    frag = re.sub(r"含缓冲\s*(\d+)\s*分", r"incl. \1m buffer", frag)
    frag = re.sub(r"(\d+)\s*–\s*(\d+)\s*分钟", r"\1–\2 min", frag)
    frag = re.sub(r"(\d+)\s*分钟", r"\1 min", frag)
    frag = re.sub(r"看\s*D(\d+)\s*行程\s*→", r"View Day \1 →", frag)
    frag = re.sub(r"返程\s*([A-Z0-9]+)\s*限\s*([0-9.]+)\s*kg", r"Return \1 limit \2 kg", frag)
    # 3. Exact phrase dictionary
    for src, dst in _EXACT_REPLACEMENTS:
        if src in frag:
            frag = frag.replace(src, dst)
    return frag


def localize_handbook_html(html: str, lang: str | None) -> str:
    """Return localized HTML when `lang` starts with `'en'`; untouched for default `'zh'`."""
    if not str(lang or "").strip().lower().startswith("en"):
        return html
    # Split out <script>...</script> and <style>...</style> blocks so JSON payloads & CSS stay intact
    parts = re.split(r"(<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>)", html, flags=re.S | re.I)
    for i in range(0, len(parts), 2):
        parts[i] = _localize_fragment(parts[i])
    return "".join(parts)
