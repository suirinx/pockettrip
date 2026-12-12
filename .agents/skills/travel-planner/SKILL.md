---
name: travel-planner
description: >-
  仅用于 PocketTrip 旅行工作区的正式旅行规划、行程升级、比价、路上应变与归档导出
  （骨架对齐 → V1 初稿 → DIGEST v3 确认 → Final 离线手册与手绘地图 → 断网四视口 verify → 可选 Drive/日历同步；修改前必做更优解体检）。
---

# PocketTrip Travel Planner — 项目专属离线规划与交付工作流（v5.0.1）

仅在当前 PocketTrip 工作区生效，写盘受 `boundary.py` + `io_primitives.py` 保护。命令前缀统一简写：
```powershell
function Invoke-PocketTrip { uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py @args }
```

## 1. 按需加载索引
- **常规规划**：仅读 `preferences.md` + 本文件（无需读 `DESIGN.md`）。
- **查字段 / 高级命令**：按需读 [references/schema-and-cli.md](references/schema-and-cli.md)。
- **查校验码 / 验收细节**：按需读 [references/research-and-qa.md](references/research-and-qa.md)。
- **仅改样式/渲染/出图脚本**：读 `DESIGN.md` + [references/editorial-design.md](references/editorial-design.md)。
- **改既有行程**：**按天/按实体切片读 `trip.json`**，严禁同时读派生的 `itinerary.md`。

## 2. 阶段与停靠条件
1. **Phase 0 · 分流**：读 `preferences.md`，锁死已订锚点。≥3 天/跨城先对骨架；1–2 天直入 Phase 1；改旧行程先审更优解并确认。
2. **Phase 1 · 调研与 `trip.json`**：官方核实营业/闭馆/放票/末班写 `sources[]`，未知写 `assumptions[]` + B 方案。满配塞满 + 非必去标 `optional` 与 `bypass_legs[]`；短站名（≤12 字）全配双语 `local`；每餐 **2–4 家**候选；重点商品配官网包装图 `assets/shopping/*.webp`；`flights[]` 禁写 PNR/查询参数。机酒比价用 `offers`（仅写 `quotes.json`，永不捆绑）。
3. **Phase 2 · V1 初稿**：`validate`（0 ERROR）→ `draft`（不出耗时 AI 图，写 DIGEST v3 收据 + 同步 `itinerary.md`）。交付 `初稿/` 三件套与未决项，**停等用户确认**。
4. **Phase 3 · Final 定稿**：确认后按需 `prepare-basemaps` → `final --confirmed --decision "..."`（同图去重 + WebP 编码缓存 + 写构建清单；可选 `export-extras --formats kml` 导 10KB Organic Maps 标点包）。
5. **Phase 4 · 强制验收**：必跑 `verify`（断网 4 视口全页签 + 独立热区坐标 + 必检项全绿 + 正文隐私扫描 + 源摘要防篡改，退出码 `0`）；改代码另跑单测。
6. **Phase 5 · 云端与路上**：可选 `gdrive mutate upload "trips/<slug>/定稿/行程总规划.html" --mime-type "text/html" --json`（提醒手机**先下载再用 Chrome/Safari 打开**）。路上用 `late`/`flight-delay`/`recheck`（加 `--brief` 省 50%+ token），回家用 `home` 导入 `trip-pack/v1`（默认预览，加 `--apply` 落盘）。

## 3. 日常 9 个核心命令（15 个高级/维护命令见 `schema-and-cli.md`）
```powershell
Invoke-PocketTrip validate     <trip>                                  # 1. 机械校验（只读）
Invoke-PocketTrip offers       <trip> --summary                        # 2. 机酒比价（写 quotes.json）
Invoke-PocketTrip draft        <trip>                                  # 3. V1 三件套（派生渲染）
Invoke-PocketTrip final        <trip> --confirmed --decision "已确认"   # 4. Final 定稿
Invoke-PocketTrip verify       <trip>                                  # 5. 断网四视口与防篡改验收
Invoke-PocketTrip recheck      <trip> --window T-1 --brief             # 6. 行前复检（默认不写缓存）
Invoke-PocketTrip late         <trip> --delay-min 45 --brief           # 7. 我晚了（只读）
Invoke-PocketTrip flight-delay <trip> MU523 --eta "00:20+1d" --brief [--apply] # 8. 航班晚点
Invoke-PocketTrip home         <trip> trip-pack.json --brief [--apply]         # 9. 我回来了
```

## 4. 视觉与交互红线（12 条摘要，规划期替代 `DESIGN.md`）
1. **双轨画风**：手册固定「珊瑚暖阳 × 森系抹茶」画廊风（浅 `#F6FAF8`/`#FFFFFF`，深 `#0F1513`/`#17201D`）；手绘 PNG 随目的地色板；禁黄黑导视、米黄衬线或冷灰 SaaS。
2. **语义色**：抹茶 `#137554`（导航/下一项/完成）、珊瑚 `#D42E4C`（主按钮/餐饮/必买/死线）、暖杏 `#994E0C`（价格）、天青 `#186491`（非必去）。
3. **无眉标零嵌套**：标题上方禁眉标；禁卡片套卡片；图标统一 `1.85px` SVG（禁 Emoji/`✓`）。
4. **首屏零溢出**：手机 `#day-1` 地图收起第 1 站直入首屏；`360/390/412/1440px` 全页签 0 溢出。
5. **深色护图**：深色下商品实拍图与手绘地图框恒保持 `#FFFFFF`。
6. **主导航红线**：全部站点/餐厅/热区/下一项/应急卡一律 `from_me_url`，禁「本站 → 下一站」。
7. **餐选打卡**：每餐 2–4 家，`就吃这家` 隐藏其余留「换一家」；连续打卡 ≥2 项自动折叠。
8. **购物称重**：`assets/shopping/*.webp` 仅官网包装图，点击进问店员灯箱；`weight_g` + `return_flight_id` 启称重条。
9. **跳过此站**：仅非必去站显示 `跳过`，推「下一项」、显 `bypass_legs`（缺则报「未知」），导 `state:"skipped"`。
10. **回酒店/去机场**：含住宿或航班/机场时顶栏显示应急按钮，弹窗给大字当地语地址、导航与航站楼/末班提醒。
11. **有数才显**：排队余量、出口卡、通票回本、称重条缺数即隐藏，不污染老行程。
12. **零 Key 零隐私**：字体/Leaflet/JS 全离线内嵌；公开输出统一脱敏，拒绝链接直接省略绝不回显。
