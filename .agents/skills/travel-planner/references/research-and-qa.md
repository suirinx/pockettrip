# 调研核实、导航分流与验收清单（v5.0.1）

## 1. 机械校验（`validator.py`）
- **阻断 `ERROR`**：路径越界/符号链接/触碰 `private/`；经纬未成对/越界/写反；重复 `day_id`/`stop_id`/`meal_id`/`cand_id`（含显式与派生碰撞 `DUPLICATE_CAND_ID`）；断裂或冲突的 `route_legs`/`atlas_pages[].route_legs`（`LEG_REF_CONFLICT`）/`bypass_legs`/`stay_id`/`booking_ids`；`MISSING_ASSET_FILE`；已核实 `closed_days` 命中主线日；硬预约冲突、DST 春跳、非法偏移或非跨夜时间倒序。
- **提醒 `WARN`**：距日集群 >80km（非机场/高铁）或 >148° 且前后 ≥1.2km 锐角折返；`MISSING_BILINGUAL_LOCAL`；`OVERLONG_STOP_NAME`；`BROKEN_MEAL_ANCHOR`；`ENTITY_ID_COLLISION`；正式行程内容提醒 `INSUFFICIENT_MEAL_PICKS`（餐选 <2 家）与 `MISSING_SHOPPING_IMAGE`（商品缺实拍图）；`TBD`/缺 `sources`/`assumptions` 过期或待核实。

## 2. 坐标纠偏与主导航红线（`geo_nav.py`）
- `trip.json` 存原坐标 + `coord_system`（默认 `wgs84`，高德/腾讯标 `gcj02`）；加载转 WGS-84 绘图，高德导航反转 GCJ-02。内地默认高德 URI（附 Google），港澳台/境外默认 Google URI（附 Apple）。
- **主导航红线（`from_me_url`）**：全部站点、餐厅、下一项、手绘热区弹窗、互动地图弹窗与「回酒店/去机场」应急卡一律省略起点，实时 GPS 直达目的地；禁「本站 → 下一站」。多页热区无法解析即阻断，严禁退回全日序号，并携带原始目标坐标供独立核验。

## 3. 交付前强制验收
1. **数据自检**：`validate` 0 ERROR；`stays[]` 逐晚完整、`bookings[]` 仅真实订单标「已订」、每餐 2–4 家候选、重点商品配齐官方包装 WebP。
2. **V1 抽检**：`方案.pdf` 排版、`总路线图.png` 标签无重叠、`路线互动图.html` 切换单日正常。
3. **Final 断网自动验收（必跑 `verify`）**：拦截全部 `http(s)` 并输出 `"ok": true`：
   - **四视口全页签 0 溢出（4 次加载）**：`360/390/412/1440px` 遍历全部实际页签 ID（东京 `24/24`、样板 `32/32`），`scrollWidth <= clientWidth`、可见图片 `naturalWidth > 0`、零 JS 报错；
   - **必检项全显式 PASS**：`viewport_sweep`、`nav_from_current_location`、`mobile_day1_screen1`、`meal_single_select`、`done_auto_group`、`dark_mode_toggle`、`offline_map`、`source_digest` 全部存在且通过（空 `checks` 或缺视口即失败）；
   - **导航与隐私硬检**：零固定 `origin=`/`from=`、热区坐标独立一致、正文及 JSON 零私密链接/订单路径（日志仅报字段/域名/原因，不回显原 URL）；
   - **交互完好**：首屏 `#day-1` 地图收起第 1 站距顶 `<560px`；选餐隐藏其余与「换一家」；连续打卡折叠；非必去站「跳过此站」；顶栏「回酒店/去机场」弹窗四视口 0 溢出；购物灯箱与深色模式正常。
4. **PNG 抽检**：`定稿/插画路线图/` 产出 `*_纯地图.png`、`*_完整长图.png`、`值得购物清单.png` 版面无裁切。
