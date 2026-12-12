<div align="center">

# 🎒 PocketTrip

**揣进口袋的纯离线单文件 HTML 旅行手册 & AI 自由行 / 背包客规划工作流**

*零服务器、零 Docker、零云端绑定。让 AI 帮你查官网排线 → 编译成一份直接发到手机的离线单文件 HTML 路书 → 飞行模式也能导航、打卡、选餐、称重、记账、亮屏问路。*

[![CI](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml/badge.svg)](https://github.com/suirinx/pockettrip/actions/workflows/ci.yml)
[![版本](https://img.shields.io/badge/release-v5.0.1-137554.svg)](https://github.com/suirinx/pockettrip)
[![协议: MIT](https://img.shields.io/badge/License-MIT-D42E4C.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-186491.svg)](pyproject.toml)
[![纯离线](https://img.shields.io/badge/离线体验-100%25%20单文件%20HTML-137554.svg)](#核心亮点)

[English](README.md) · [简体中文](README.zh-CN.md) · [Beginner's Guide (EN)](BEGINNER_GUIDE.md) · [小白一看就懂完整指南](旅行工作流小白指南.md) · [视觉设计规范](DESIGN.md) · [隐私与安全说明](SECURITY.md)

</div>

---

## 效果预览（纯合成 4 日东京–横滨示范行程）

<p align="center">
  <img src="docs/screenshots/desktop-overview.png" alt="PocketTrip 电脑端总览" width="64%" />
  <img src="docs/screenshots/mobile-day1.png" alt="PocketTrip 手机端每日时间轴" width="28%" />
</p>

> 由 [`trips/demo-tokyo-yokohama-4d/trip.json`](trips/demo-tokyo-yokohama-4d/trip.json) 生成——100% 离线单文件、内嵌字体与 Leaflet 1.9.4 地图、WebP 同图去重、浅色/深色双模式，通过 `360 / 390 / 412 / 1440px` 四档视口断网验收。

---

## 核心亮点

与需要部署 Docker / 数据库的在线旅行系统（如 TREK / AdventureLog）不同，**PocketTrip** 专为**单人自由行、特种兵旅行与无托运背包客本地自用**打磨：

- **零服务器、零 API Key、单文件带走**：唯一事实源 `trip.json` 一键编译为单个离线网页 `定稿/行程总规划.html`，传到手机用浏览器直接打开，飞行模式照样全功能可用。
- **街头一秒操作体验**：
  - 全站主导航一律为**「当前位置 → 本站」**（`from_me_url`，自动适配 Google Maps / 高德 / Apple 地图），彻底告别「上一站去下一站」。
  - 站点打卡完成自动折叠省空间，连续完成 ≥2 项自动归并，让「下一项」永远稳居首屏。
  - 每餐内置 **2–4 家候选**，点「就吃这家」自动收起其余、随时可点「换一家」。
- **5 个极限背包客实战工具**（严格**「有数才显、平时收起」**，不填数据零干扰）：
  1. **排队还能等几分钟**：顶部绿条实时倒计时，从下一硬预约/末班车反推，缺依据老实报「未知」。
  2. **大站最后 300 米出口卡**：折叠在交通弹窗里，大号当地文字出口名 + 地面第一地标 + 走错回接点。
  3. **交通通票回本线**：并排对比「满配线」与「删掉非必去后核心线」票价，出门前一眼看清买券值不值。
  4. **廉航随身行李称重条**：置于「带回国」购物页顶部，配合官网商品实拍图 + 全屏「指图问店员」灯箱，勾选已买自动扣 7kg / 10kg 随身限重。
  5. **低价床位真实过夜成本与可睡时长**：机票与青旅/平价宾馆**永远分开比价**，自动计入到店/次晨单次交通费、最晚入住风险与实际睡眠小时数。
- **3 个零依赖路上救命小功能**：
  - **手机端「跳过此站」**：仅在「非必去」站点出现，一点切下一项并亮出预置绕行衔接路线。
  - **顶部一键「回酒店 / 去机场」保命卡**：随时亮出大字当地语出租车地址卡 + 航站楼/末班提醒 + 一键导航。
  - **10 KB `.kml` 离线点位包**：统一 WGS-84 坐标，一键导入免费开源地图 **Organic Maps**，国外断网照样 GPS 步行导航。
- **离线记账、汇率退税与旅途回家包**：内置双标签页防覆盖 Web Locks 个人账本 + 汇率/免税/小费速算器；回家导出 `trip-pack/v1`，电脑端一条 `home` 命令汇总归档到个人 `library/`。
- **原生 AI Agent Skill**：内置按需加载的 `.agents/skills/travel-planner/` 协作规则与技能（常规规划核心 5 文档约 23 KB，与设计/开发文档物理分离），支持 Antigravity / Codex 等 AI 工具开箱即用。

---

## 和主流旅行规划工具有何不同？

| 对比维度 | **PocketTrip** | 自托管应用（TREK / AdventureLog） | 云端文档（Notion / 飞书） |
|---|---|---|---|
| **部署门槛** | **零服务器**（1 份离线 `.html` 揣手机） | 需 Docker + 数据库 + 域名 | 依赖联网账号 |
| **国外断网/飞行模式** | **100% 全交互**（地图、搜索、记账、换餐、深色模式） | 依赖缓存 | 易打不开或只读 |
| **AI 智能体协作** | 原生内置 `AGENTS.md` + `SKILL.md` + 防改漏门禁 | MCP / 手动录入 | 手动复制粘贴 |
| **极限背包客实战工具** | 排队倒计时、大站出口卡、通票回本线、7kg 称重条、青旅真实过夜成本 | 偏通用多人协作 | 全靠手写表格 |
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

运行 5 步完整流水线：

```bash
# Bash / zsh
pockettrip() {
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py "$@"
}

pockettrip validate      trips/demo-tokyo-yokohama-4d/trip.json
pockettrip draft         trips/demo-tokyo-yokohama-4d/trip.json --no-basemaps
pockettrip final         trips/demo-tokyo-yokohama-4d/trip.json --confirmed --decision "Demo confirmed"
pockettrip verify        trips/demo-tokyo-yokohama-4d/trip.json
pockettrip export-extras trips/demo-tokyo-yokohama-4d/trip.json --formats kml,ics,xlsx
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
- **全渠道统一脱敏**：HTML、V1 PDF、互动地图、手绘海报、Markdown、KML 与城市卡片统一剔除私密订单链接、查询 Token 与带标签订单号/PNR/证件号。
- **内核级文件锁与防损机制**：跨平台 OS 文件锁、坏 JSON 阻断写入（绝不当空库覆盖历史）、DIGEST v3 防篡改清单。详见 [SECURITY.md](SECURITY.md) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 开源协议

基于 [MIT License](LICENSE) 开源。
