# 视觉规范与分级出图参考（仅设计/渲染维护时读取）

> **加载范围**：常规旅行规划**无需**读取本文件或 `DESIGN.md`（常规规划看 `SKILL.md` 第 4 节视觉红线摘要即可）。制作或打磨**小红书一图流与购物图鉴**请直接读 [xhs-poster-guide.md](xhs-poster-guide.md)（含完整 `bottom_groups` 模板、避坑清单与参考图）。仅在修订样式、渲染脚本或生成定制插画时加载本文件与根目录 [DESIGN.md](../../../../DESIGN.md)。

## 1. 双轨协调视觉体系
- **离线总手册（`定稿/行程总规划.html`）**：严格遵循 [DESIGN.md](../../../../DESIGN.md)「2+3 珊瑚暖阳 × 森系抹茶」白底画廊系统（浅色 `#F6FAF8`/`#FFFFFF`，深色 `#0F1513`/`#17201D`，商品图与手绘地图框深色下恒为 `#FFFFFF`）；内嵌 `Figtree` + `JetBrains Mono`（`tabular-nums`）与统一 `1.85px` 描边 SVG 图标。
- **手绘 PNG 与 V1 PDF**：巴黎画册风质感，通过 `assets/theme-palettes.json` 按目的地自适应点缀色板：
  - `tokyo-autumn`（`#1E3246` / `#B93B2C`）、`kyoto-moss`（`#243D33` / `#C4552D`）、`coastal-azure`（`#194A63` / `#C96A42`）、`europe-stone`（`#2B3A4A` / `#B54834`）、`china-ink`（`#243B4A` / `#B83B2E`）、`editorial`（`#1F363D` / `#C04830`）。

## 2. 三档分级出图（默认 `curated`）

| 档位 | 生图范围 | 适用场景 |
|---|---|---|
| `fast` | 0 张 AI 图；OpenFreeMap 静音底图 + 矢量编号 | 极速出稿、纯路线执行 |
| `curated`（默认） | 每日 1 张城市天际线 + 3–5 个核心地标水粉小图 | 颜值与效率平衡（按天缓存） |
| `deluxe` | 每日主要站点全套定制地标手绘 + 天际线 | 重要长假收藏分享 |

- **插画生图提示词骨架**：为【城市与地标、经典视角】绘制轻盈现代旅行画册水粉插图，细腻哑光平涂与版画质感，干净通透，保留建筑辨识度；**严禁文字、数字、路牌字样、图钉、边框或水印**。
- 存放：`trips/<slug>/assets/art/<stop_id>.webp`（站点 `art`）与 `assets/art/skyline-<city>.webp`（日 `skyline_art`）。

## 3. 回国好物实拍包装图（`assets/shopping/*.webp`）
- **只用真实官方包装图，禁 AI 假包装**：取官网/免税店/权威零售正面包装图（干净浅底），Pillow 裁边转 WebP（长边 ≤ 600px，质量 82–86），填入 `image` 与 `clerk_note`。
- 编译时经 `handbook_media.py` 按内容 SHA-256 去重进 `appData.media` 并缓存编码结果至 `.render-cache/webp/`，整包保持约 3.5–5.5 MB。
