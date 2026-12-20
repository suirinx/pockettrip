<div align="center">

# ✈️ PocketTrip

**把一整趟旅行装进一个离线网页，轻装出发，安心看世界。**

*不用搭服务器，不怕国外没信号，告别出发前翻不完的攻略收藏夹和聊天记录。让 AI 帮你核对好营业时间、挑好顺路美食、备齐离线地图与伴手礼图鉴，生成一份揣在手机里的精致旅行手册——把精力留给风景本身。*

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![版本](https://img.shields.io/badge/release-v5.0.1-137554.svg)](https://github.com/suirinx/pockettrip)
[![协议: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![纯离线](https://img.shields.io/badge/离线体验-100%25%20单文件%20HTML-137554.svg)](#核心亮点)

[English](README.md) · [简体中文](README.zh-CN.md) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白一看就懂完整指南](旅行工作流小白指南.md) · [视觉设计规范](DESIGN.md) · [隐私与安全说明](SECURITY.md)

</div>

---

## 效果预览（纯合成 4 日东京–横滨示范行程 · 中文界面）

<p align="center">
  <img src="docs/screenshots/zh-desktop-overview.png" alt="PocketTrip 电脑端总览（中文界面）" width="64%" />
  <img src="docs/screenshots/zh-mobile-day1.png" alt="PocketTrip 手机端每日时间轴（中文界面）" width="28%" />
</p>

> 由 [`trips/demo-tokyo-yokohama-4d/trip.json`](trips/demo-tokyo-yokohama-4d/trip.json) 生成（同步原生支持英文界面 `"lang": "en"`，见 [`trips/demo-tokyo-yokohama-4d-en/trip.json`](trips/demo-tokyo-yokohama-4d-en/trip.json)）——100% 离线单文件、内嵌字体与 Leaflet 1.9.4 地图、WebP 同图去重、浅色/深色双模式，通过 `360 / 390 / 412 / 1440px` 四档视口断网验收。

### 小红书一图流与回国好物图鉴（1280px 标杆效果）

<p align="center">
  <img src="docs/screenshots/xhs-daily-poster-reference.png" alt="PocketTrip 小红书每日一图流路线海报标杆" width="48%" />
  <img src="docs/screenshots/xhs-shopping-poster-reference.png" alt="PocketTrip 回国必买好物图鉴海报标杆" width="48%" />
</p>

> 由内置 `xhs_poster.py` + `atlas.py` + `shopping_poster.py` 确定性渲染（`prepare-basemaps` → `final`），绝非手写拼图。**使用 Codex / Claude Code / Antigravity 复用出图时**，请先让 Agent 阅读 [小红书一图流出图指南（含提示词、字数预算与 6 大翻车避坑）](.agents/skills/travel-planner/references/xhs-poster-guide.md) 并对照上方两张参考图。

---

## 核心亮点

与需要部署 Docker 和数据库的自托管应用不同，**PocketTrip** 为每一位热爱**自由行、轻装出行与独立探索**的旅人打磨：

- **零服务器、零 API Key、一份文件装进口袋**：唯一事实源 `trip.json` 一键编译成单个离线网页 `定稿/行程总规划.html`，传到手机用浏览器直接打开，飞行模式照样丝滑使用。
- **真正顺手的街头交互**：
  - **点哪里，就从脚下直达哪里（境内外自动分流）**：全站主导航一律为「当前位置 → 目标地点」——**海外行程（含港澳台）优先跳转 Google 地图 / Apple 地图**，**中国大陆行程优先跳转高德地图 / Apple 地图**（设 `"nav_provider": "apple"` 可将 Apple 地图设为首跳）。
  - **逛完一站，画面自动变清爽**：打卡后立刻缩窄收起，连续完成 ≥2 项自动归并，让下一站永远稳居首屏。
  - **吃饭不纠结**：每餐精选 **2–4 家顺路口碑小店**，点「就吃这家」自动收起其余；现场排长队点「换一家」秒切备选。
- **5 个贴心按需小工具**（严格**「有数才显、平时收起」**，不填数据界面零干扰）：
  1. **这碗拉面还值不值得继续排？**（顶部实时排队余量倒计时，自动反推下一场预约与末班车，缺依据老实报「未知」）。
  2. **大站不再找出口迷路**（折叠在交通弹窗里的最后 300 米出口卡：大号当地文字出口名 + 出站第一眼地标 + 走错回接提示）。
  3. **交通通票到底划不划算？**（并排对比全线与跳过备选站后的单程总价 vs 24h/48h 通票价格）。
  4. **买伴手礼不怕超重、不怕问不出口**（官网实拍包装图 + 全屏「指给店员看」当地语卡片 + 随身登机包实时称重条）。
  5. **看清机票与住宿的真实总成本**（机票与住宿分开比价，自动算进夜间交通费、最晚入住风险与实际可睡小时数）。
- **3 个省心路上救场功能**：
  - **手机端一键「跳过此站」**：走累了或在咖啡馆想多坐一会儿，点跳过备选站点立刻平滑接续下一站。
  - **顶部一键「回酒店 / 去机场」保命卡**：迷路或打车时亮出超大号当地语酒店地址卡，外加返程航站楼与截载提醒。
  - **10 KB `.kml` 离线点位包**：一键导入免费开源离线地图 **Organic Maps**，国外无流量照样 GPS 步行导航。
- **离线记账、汇率退税与旅行档案**：内置断网记账抽屉与汇率/免税/小费速算器；回家导出 `trip-pack/v1`，一条 `home` 命令归档成你的私人城市情报卡。
- **原生中英双语 AI Agent Skill**：内置 `.agents/skills/travel-planner/` 协作规则与技能，Antigravity / Codex / Claude Code 等 AI 工具开箱即用。

---

## 和主流旅行规划工具有何不同？

| 对比维度 | **PocketTrip** | 自托管应用（TREK / AdventureLog） | 云端文档（Notion / 飞书） |
|---|---|---|---|
| **部署门槛** | **零服务器**（1 份离线 `.html` 揣手机） | 需 Docker + 数据库 + 域名 | 依赖联网账号 |
| **国外断网/飞行模式** | **100% 全交互**（地图、搜索、记账、换餐、深色模式） | 依赖缓存 | 易打不开或只读 |
| **中英双语 + AI 协作** | 原生支持 `en`/`zh` 双语手册 + `AGENTS.md` + `SKILL.md` | MCP / 手动录入 | 手动复制粘贴 |
| **街头贴心工具** | 排队余量、大站出口卡、通票回本线、登机称重条、打车保命卡 | 偏通用行程管理 | 全靠手写表格 |
| **离线 GPS 地图联动** | 一键导出 10 KB KML → **Organic Maps** | GPX / 网页地图 | 无 |

---

## 快速上手

### 环境要求
- **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** 与本机 Chrome / Edge / Chromium

### 安装与体验 4 日示范行程

```bash
git clone https://github.com/suirinx/pockettrip.git
cd pockettrip

uv sync --frozen
npm ci

# 复制个人偏好模板（已默认加入 .gitignore，绝不会误传 GitHub）
cp preferences.example.md preferences.md
cp wishlist.example.md wishlist.md
```

运行 5 步完整流水线（中文示范用 `demo-tokyo-yokohama-4d`，英文示范用 `demo-tokyo-yokohama-4d-en`）：

```bash
# Bash / zsh
pockettrip() {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py "$@"
}

pockettrip validate         trips/demo-tokyo-yokohama-4d/trip.json
pockettrip prepare-basemaps trips/demo-tokyo-yokohama-4d/trip.json   # 拉取静音水彩地理底图（出精美一图流必跑）
pockettrip draft            trips/demo-tokyo-yokohama-4d/trip.json --no-basemaps
pockettrip final            trips/demo-tokyo-yokohama-4d/trip.json --confirmed --decision "Demo confirmed"
pockettrip verify           trips/demo-tokyo-yokohama-4d/trip.json
pockettrip export-extras    trips/demo-tokyo-yokohama-4d/trip.json --formats kml,ics,xlsx
```

Windows PowerShell：

```powershell
function Invoke-PocketTrip {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py @args
}
Invoke-PocketTrip validate trips/demo-tokyo-yokohama-4d/trip.json
```

详细的大白话教程与全部 9 个日常命令请直接阅读 [**小白一看就懂完整指南 (ZH)**](旅行工作流小白指南.md)（英文版见 [**Beginner's Guide (EN)**](BEGINNER_GUIDE.md)）。

---

## 隐私与安全设计

- **物理隔离**：机票/酒店原始确认单、护照信息、个人实付账本仅存 `trips/<slug>/private/`，默认 `.gitignore` 阻断并受 `boundary.py` 强制防护。
- **全渠道统一脱敏**：HTML、V1 PDF、互动地图、手绘海报、Markdown、KML、ICS、XLSX 与城市卡片统一剔除私密订单链接、查询 Token 与带标签订单号/PNR/证件号；内嵌本地图片自动剥离 EXIF/GPS/XMP 元数据。
- **内核级文件锁与防损机制**：跨平台 OS 文件锁、坏 JSON 阻断写入（绝不当空库覆盖历史）、DIGEST v3 防篡改清单。详见 [SECURITY.md](SECURITY.md) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 开源协议

基于 [MIT License](LICENSE) 开源。
