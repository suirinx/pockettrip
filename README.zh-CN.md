<div align="center">

# ✈️ PocketTrip

**把一整趟旅行装进一个离线网页，轻装出发，安心看世界。**

*不用搭服务器，不怕国外没信号，告别出发前翻不完的攻略收藏夹和聊天记录。让 AI 帮你核对好营业时间、挑好顺路美食、备齐离线地图与伴手礼图鉴，生成一份揣在手机里的精致旅行手册——把精力留给风景本身。*

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![版本](https://img.shields.io/badge/release-v1.2.1-137554.svg)](https://github.com/suirinx/pockettrip/releases)
[![协议: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![纯离线](https://img.shields.io/badge/离线体验-100%25%20单文件%20HTML-137554.svg)](#核心亮点)

[English](README.md) · [简体中文](README.zh-CN.md) · [更新日志](CHANGELOG.md) · [在线试玩 Demo](https://suirinx.github.io/pockettrip/) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白一看就懂完整指南](旅行工作流小白指南.md) · [AI Agent 兼容指南](docs/AGENT_COMPATIBILITY.md) · [隐私与安全说明](SECURITY.md)

</div>

---

## 效果预览（纯合成 4 日东京–横滨示范行程 · 中文界面）

<p align="center">
  <img src="docs/screenshots/zh-desktop-overview.png" alt="PocketTrip 电脑端总览（中文界面）" width="64%" />
  <img src="docs/screenshots/zh-mobile-day1.png" alt="PocketTrip 手机端每日时间轴（中文界面）" width="28%" />
</p>

> 由 [`trips/demo-tokyo-yokohama-4d/trip.json`](trips/demo-tokyo-yokohama-4d/trip.json) 生成（同步原生支持英文界面 [`trips/demo-tokyo-yokohama-4d-en/trip.json`](trips/demo-tokyo-yokohama-4d-en/trip.json) 与 1 日极简起步模板 [`trips/demo-minimal-1d/trip.json`](trips/demo-minimal-1d/trip.json)）——100% 离线单文件、内嵌字体与 Leaflet 1.9.4 地图、严格 SHA-256 CSP、WebP 同图去重、浅色/深色双模式，通过 `360 / 390 / 412 / 1440px` 四档视口断网验收。

### 小红书一图流与回国好物图鉴（1280px 标杆效果）

<p align="center">
  <img src="docs/screenshots/xhs-daily-poster-reference.png" alt="PocketTrip 小红书每日一图流路线海报标杆" width="48%" />
  <img src="docs/screenshots/xhs-shopping-poster-reference.png" alt="PocketTrip 回国必买好物图鉴海报标杆" width="48%" />
</p>

> 由内置 `xhs_poster.py` + `atlas.py` + `shopping_poster.py` 确定性渲染（`prepare-basemaps` → `final`），绝非手写拼图。右图展示 12 款完整编辑风伴手礼排版效果（4 日起步示范工程内置 4 款轻量占位商品）。**使用 Antigravity / Codex / Claude Code 复用出图时**，请先让 Agent 阅读 [小红书一图流出图指南](.agents/skills/travel-planner/references/xhs-poster-guide.md)。

---

## 最新版本亮点（v1.2.0）

- **单文件体积分级（`--media-quality`）**：`final` 支持 `--media-quality balanced`（瘦身约 17%）与 `compact`（瘦身约 35%），独立 PNG 海报仍保持原图无损（默认维持 `original`）。
- **路上高频体验升级**：离线搜索结果**一键直达导航**、顶部**「今日」一键跳转** + 自动记忆上次浏览页面与滚动位置、一键筛选**「未完成事项」**、多行可检索**现场笔记 `field_notes`**、以及动态主题配色（`assets/theme-palettes.json` + 可选 `theme-palettes.local.json` + 单行程 `theme_override`）。
- **更快出稿与命令简写**：全画作磁盘缓存 + SVG 图标雪碧图 + 并发渲染池（热构建提速约 40%）；支持直接传行程名（如 `pockettrip status demo-tokyo-yokohama-4d --brief`，原有 `trips/<slug>/trip.json` 写法完全兼容）。
- 完整变更历史见 [`CHANGELOG.md`](CHANGELOG.md)。

---

## 核心亮点

与需要部署 Docker 和数据库的自托管应用不同，**PocketTrip** 为每一位热爱**自由行、轻装出行与独立探索**的旅人打磨：

- **零服务器、零 API Key、一份文件装进口袋**：唯一事实源 `trip.json` 一键编译成单个离线网页 `定稿/行程总规划.html`（或 `--layout portable` 导出纯 ASCII `final/handbook.html`），支持严格 SHA-256 CSP、`localStorage` 降级提示与 `trip-pack/v1` 跨设备完整备份/恢复。
- **真正顺手的街头交互**：
  - **点哪里，就从脚下直达哪里（境内外自动分流）**：全站主导航一律为「当前位置 → 目标地点」——**海外行程（含港澳台）优先跳转 Google 地图 / Apple 地图**，**中国大陆行程优先跳转高德地图 / Apple 地图**（设 `"nav_provider": "apple"` 可将 Apple 地图设为首跳）。
  - **逛完一站，画面自动变清爽**：打卡后立刻缩窄收起，连续完成 ≥2 项自动归并，让下一站永远稳居首屏。
  - **吃饭不纠结**：每餐精选 **2–4 家顺路口碑小店**，点「就吃这家」自动收起其余；现场排长队点「换一家」秒切备选。
- **5 个贴心按需小工具**（严格**「有数才显、平时收起」**，不填数据界面零干扰）：
  1. **这碗拉面还值不值得继续排？**（顶部实时排队余量倒计时，自动反推下一场预约与末班车，缺依据老实报「未知」）。
  2. **大站不再找出口迷路**（折叠在交通弹窗里的最后 300 米出口卡：大号当地文字出口名 + 出站第一眼地标 + 走错回接提示）。
  3. **交通通票到底划不划算？**（并排对比全线与跳过备选站后的单程总价 vs 24h/48h 通票价格）。
  4. **买伴手礼不怕超重、不怕问不出口**（官网实拍包装图 + 全屏「指给店员看」当地语卡片 + 随身登机包实时称重条）。
  5. **看清机票与住宿的真实总成本**（机票与住宿分开比价，支持 `--filter-currency` 币种筛选，自动算进夜间交通费、最晚入住风险与实际可睡小时数）。
- **3 个省心路上救场功能**：
  - **手机端一键「跳过此站」**：走累了点跳过备选站点立刻平滑接续下一站（若该站挂有预约或硬截止时间会自动弹出二次确认）。
  - **顶部一键「回酒店 / 去机场」保命卡**：迷路或打车时亮出超大号当地语酒店地址卡，外加返程航站楼与截载提醒。
  - **10 KB `.kml` 离线点位包**：一键导入免费开源离线地图 **Organic Maps**，国外无流量照样 GPS 步行导航。
- **原生多 Agent 支持**：提供 `AGENTS.md`、`CLAUDE.md`、`.agents/skills/travel-planner/SKILL.md` 及低 token 命令 `pockettrip status` / `inspect` / `init`，Antigravity / Codex / Claude Code / Cursor 开箱即用。

---

## 快速上手

### 环境要求
- **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)（仅装 Python 即可端到端跑通 `init` / `validate` / `status` / `inspect` / `draft --html-only` / `final --html-only` / `export-extras` / `serve` / 路上命令）
- **Node.js 20+** *（CI 覆盖 Node 24 LTS 与 Node 20；可选——生成 V1 PDF/手绘海报与断网四视口 `verify` 时需要；Wheel 独立安装后可运行 `pockettrip setup-renderer --apply` 一键配置用户级渲染依赖）*

### 安装与体验示范行程

```bash
git clone https://github.com/suirinx/pockettrip.git
cd pockettrip

uv sync --frozen
npm ci                                        # 若仅使用纯 Python `draft --html-only` + `final --html-only` 可跳过
uv run --frozen pockettrip doctor --smoke     # 环境与无头浏览器冒烟自检

# 复制个人偏好模板（已默认加入 .gitignore，绝不会误传 GitHub）
cp preferences.example.md preferences.md
cp wishlist.example.md wishlist.md
```

运行 5 步完整流水线（中文示范用 `demo-tokyo-yokohama-4d`，英文示范用 `demo-tokyo-yokohama-4d-en`，1 日极简示范用 `demo-minimal-1d`）：

```bash
uv run --frozen pockettrip validate      trips/demo-tokyo-yokohama-4d/trip.json --strict-schema
uv run --frozen pockettrip draft         trips/demo-tokyo-yokohama-4d/trip.json --no-basemaps
uv run --frozen pockettrip final         trips/demo-tokyo-yokohama-4d/trip.json --confirmed --decision "Demo confirmed"
uv run --frozen pockettrip verify        trips/demo-tokyo-yokohama-4d/trip.json
uv run --frozen pockettrip export-extras trips/demo-tokyo-yokohama-4d/trip.json --formats kml,ics,xlsx
```

想快速新建自己的行程、全程纯 Python 零浏览器出稿，或给 7–14 天长行程瘦身 HTML？

```bash
uv run --frozen pockettrip init 2027-06-kyoto --template standard --lang zh --interactive --apply
uv run --frozen pockettrip status trips/2027-06-kyoto/trip.json --brief
# 零 Node/Chromium 纯 Python 端到端出稿（支持 V1 初稿 + 确认门禁 + Final 单文件 HTML）：
uv run --frozen pockettrip draft trips/demo-minimal-1d/trip.json --html-only --no-basemaps --layout portable
uv run --frozen pockettrip final trips/demo-minimal-1d/trip.json --confirmed --html-only --layout portable
# 长行程瘦身 HTML（默认 both 同时内嵌纯地图+长图；map-only 减重约 40%，独立 PNG 海报仍完整保留）：
uv run --frozen pockettrip final trips/demo-tokyo-yokohama-4d/trip.json --confirmed --embed-posters map-only
```

### 手机端离线打开建议（避开微信/iOS 文件预览坑）

> **注意**：在微信内置浏览器或 iPhone「文件 App 快速预览（QuickLook）」里直接点开 `.html`，系统会限制 JS 或本地存储。

- **iPhone（真正断网可用的保存方式）**：电脑与手机连同一 Wi-Fi，执行 `uv run --frozen pockettrip serve trips/<slug>/trip.json --host 0.0.0.0 --once`（手机相机直接扫描终端二维码在 **Safari** 打开），点击 **分享 → 选项 → 网页归档（Web Archive）→ 存储到“文件”**（或加入已开启「自动离线存储」的 Safari 阅读列表）。*(避坑提示：局域网 `http://` 直接点「添加到主屏幕」只会生成在线书签，离开 Wi-Fi 会白屏；如需主屏幕离线图标请托管到个人 HTTPS 如 GitHub Pages，或加 `--download` 下载到本地 HTML 阅读器打开。)*
- **Android**：运行 `pockettrip serve ... --host 0.0.0.0 --once --download`（或通过 USB / 网盘）下载到本地，再用 **Chrome / Firefox** 直接打开即可。
- **跨设备迁移**：钱包抽屉支持直接导出与导入完整 **`trip-pack/v1`** JSON（同时恢复账本、打卡、选餐与购物勾选）。

详细的大白话教程请直接阅读 [**小白一看就懂完整指南 (ZH)**](旅行工作流小白指南.md)（英文版见 [**Beginner's Guide (EN)**](BEGINNER_GUIDE.md)）。

---

## 隐私与安全设计

- **物理隔离与默认封闭**：机票/酒店确认单、护照信息、个人实付账本仅存 `trips/<slug>/private/`，默认 `.gitignore` 阻断并受 `boundary.py` 强制防护。公开 `export-extras --formats xlsx` 默认**绝不**拉取 `private/ledger.json`，需显式传入 `--include-spend-summary` 才输出聚合净支出。
- **全渠道统一脱敏与严格 CSP**：HTML、V1 PDF、互动地图、手绘海报、Markdown、KML、ICS、XLSX 与城市卡片统一剔除私密订单链接、查询 Token 与带标签订单号/PNR/证件号；内嵌本地图片自动剥离 EXIF/GPS/XMP 元数据；离线手册自带严格 SHA-256 CSP 且缺本地 Leaflet 时失败封闭（绝不静默回退 CDN）。
- **内核级文件锁与防损机制**：跨平台 OS 文件锁、Windows NTFS Junction 防护（CI 双平台实测）、坏 JSON 阻断写入、DIGEST v4 + SHA-256 构建清单防篡改。详见 [SECURITY.md](SECURITY.md)、[CONTRIBUTING.md](CONTRIBUTING.md) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 开源协议

基于 [MIT License](LICENSE) 开源。
