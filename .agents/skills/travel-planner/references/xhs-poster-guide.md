# 小红书一图流与购物图鉴出图指南 / Xiaohongshu One-Image Poster & Shopping Guide

> **面向所有 AI Agent（Codex / Claude Code / Cursor / Antigravity）与人工维护者**：
> 凡涉及生成或优化**每日小红书一图流（`定稿/插画路线图/*_完整长图.png`、`*_纯地图.png`）**或**回国好物图鉴（`定稿/插画路线图/值得购物清单.png`）**，**先读完本指南并打开参考图查看标杆效果**，再动笔写 `trip.json` 与素材。

---

## 0. 第一铁律：严禁手写临时 HTML / SVG 海报

- **绝对禁止**绕过 PocketTrip 内置渲染器去手写临时 HTML、SVG、Canvas 或 Pillow 拼图脚本。手写版式极易出现中文字体回退错位、地图坐标漂移、标签遮挡和信息拥挤。
- **唯一正确路径**：把结构化字段写进 `trip.json` → 备齐底图与插画素材 → 运行内置 CLI：
  1. `prepare-basemaps <trip>`（拉取静音水彩底图并写入 `day.atlas_basemaps`）
  2. `validate <trip>`（0 ERROR）
  3. `final <trip> --confirmed --decision "..."`（自动调用 `xhs_poster.py`、`atlas.py`、`shopping_poster.py` 与 `export.cjs` 输出 `1280px` 高清 PNG，并同步写入离线手册）
  4. **肉眼检查成品 PNG**（确认零遮挡、零截断、零个人隐私泄漏后再交付）。

---

## 1. 视觉标杆参考图（先看图再开工）

首次出图或跨 Agent 复用前，请先查看仓库内置的 100% 脱敏视觉标杆：

| 海报类型 | 中文版标杆（`"lang": "zh"`） | 英文版标杆（`"lang": "en"`） | 规格与观感标准 |
| :--- | :--- | :--- | :--- |
| **每日路线一图流** | [`docs/screenshots/xhs-daily-poster-reference.png`](../../../../docs/screenshots/xhs-daily-poster-reference.png) | [`docs/screenshots/xhs-daily-poster-reference-en.png`](../../../../docs/screenshots/xhs-daily-poster-reference-en.png) | `1280px` 宽（`1216×1020` 锁像素地图 + 行程顺序条 + 三栏视觉步骤卡）；暖米纸静音水彩底图、白底无字地标水粉小图、清晰交通色线与短胶囊、三栏等高无 `…` 截断、右下角城市天际线 |
| **回国必买好物图鉴** | [`docs/screenshots/xhs-shopping-poster-reference.png`](../../../../docs/screenshots/xhs-shopping-poster-reference.png) | [`docs/screenshots/xhs-shopping-poster-reference-en.png`](../../../../docs/screenshots/xhs-shopping-poster-reference-en.png) | `1280px` 宽（顶部退税/带货双提示条 + 2 列均衡分类卡片）；官方实拍白底包装图（非 AI 假图）、双语当地店名/商品名对照、清晰价格区间与购买点提示 |

---

## 2. 出版级小红书一图流的 5 大必选要素

以下 5 项缺一不可；任意一项偷懒都会导致成品退化成“灰格子 + 圆点 + 省略号”：

### 要素 ①：真实静音水彩地理底图（严禁拿 `--no-basemaps` 空网格交终稿）
- `draft --no-basemaps` 仅用于断网快速测逻辑；**出正式海报前务必执行**：
  ```bash
  uv run --frozen python -X utf8 .agents/skills/travel-planner/scripts/travel_cli.py prepare-basemaps trips/<slug>/trip.json
  ```
- 若目标站点坐标正确，底图会自动渲染水系、绿地、街道与暖米纸质感，并由 `atlas_basemaps` 绑定到每日分幅。

### 要素 ②：纯白底无字地标水粉小图 + 城市天际线（`assets/art/*.webp`）
- 渲染器使用 `mix-blend-mode: multiply` 将插画与米色纸底融合：
  - **必须纯白背景（`#FFFFFF`）**；任何灰底、米黄底、照片框、阴影矩形都会在海报上露出明显方框贴片。
  - **严禁出现任何文字、数字、路牌字样、图钉、边框或水印**（编号与地名由 `atlas.py` 精确排版，避免重影）。
- **推荐档位**：默认 `art_tier: "curated"`（每日 **3–5 个核心地标小图** + **1 张城市天际线**）；重点分享日可用 `deluxe`。
- **可直接复用的标准生图 Prompt（适配 Nano Banana / GPT Image / Ideogram）**：
  - **地标水粉小图**（生成 1:1 或 4:3，裁去多余白边并转为 WebP，长边 ≤ 420px，存 `assets/art/<landmark>.webp`）：
    ```text
    Minimalist modern editorial travel gouache and watercolor miniature illustration of [Landmark Name, City], classic recognizable architectural angle, warm muted matte pigments, airy Parisian travel-atlas aesthetic, isolated vignette cleanly fading into a pure solid #FFFFFF white background. STRICTLY NO text, NO letters, NO numbers, NO street signs, NO map pins, NO borders, NO frames, NO watermarks, NO drop shadows.
    ```
  - **页脚城市天际线**（宽幅 5:1，转 WebP 宽 ≤ 900px，存 `assets/art/skyline-<city>.webp`，填入 `day.skyline_art`）：
    ```text
    Minimalist horizontal watercolor skyline illustration of [City] featuring 4 to 5 iconic silhouettes arranged in one airy panoramic strip on a pure solid #FFFFFF white background, muted ink-blue and terracotta gouache accents, editorial travel magazine footer style. STRICTLY NO text, NO borders, NO frames, NO watermarks.
    ```

### 要素 ③：完整交通方式与简洁线路胶囊（零 `"交通待定"`）
- 在 `day.route_legs[]`（v5 标准）或 `stop.leg` 中为每一段相邻站点写清 `mode`（`walk` / `metro` / `train` / `bus` / `ferry` / `taxi`）和简短 `line`：
  - 路线会自动映射语义色（步行虚线蓝 `#207AB5`、地铁深蓝 `#265590`、铁路靛蓝 `#535B93`、巴士青绿 `#187B84`、备选虚线玫红 `#B44777`）。
  - `line` 控制在 **≤ 12 字符**（如 `银座线 G01→G09`、`JR山手线`、`京急线`），不要塞整段换乘说明，避免地图中点胶囊过宽遮挡地标。

### 要素 ④：手工打磨均衡 2–3 栏 `day.bottom_groups[]`（消灭 `…` 截断与长短脚）
自动回退生成的底栏往往标题过长被截断且三栏高度失衡。**正式海报务必在每天的 `trip.json` 显式编写 `bottom_groups[]`**，并严格遵守下表字数预算：

| 字段 | 数量 / 位置 | 严格字数预算 | 写法规范 |
| :--- | :--- | :--- | :--- |
| `day.city` | 顶栏主标题 | ≤ 16 汉字 | 城市 + 当日主题（如 `东京 · 浅草晴空塔与上野谷中`） |
| `day.local` | 顶栏右上角斜体副标 | ≤ 24 字符 | 简短英文或当地语片区名（如 `Asakusa, Skytree & Ueno`） |
| `day.route_caption` | 顶栏副标题（最多 2 行） | 30–56 汉字 | 用 `→` 串联全天节奏与高光 |
| `bottom_groups` | 底部专栏数组 | **2–3 栏** | ≥6 站用 **3 栏**，3–5 站用 **2 栏**；每站仅归属 1 栏 |
| `short_title` | 栏顶标题 | **6–10 汉字** | 节奏短语（如 `浅草晨光 · 名店巡礼`），**绝不超长出 `…`** |
| `anchors[]` | 栏内插画节点 | 每栏 **2–3 个** | 优先挑选已配 `art` 插画的核心站；`name` **≤ 5 汉字**，`tag` **2–5 字符**（如 `06:30避人潮`、`15:40日落`、`非必去`） |
| `callout` | 虚线焦点单行 | **16–24 汉字** | 以 `🍜` / `⏰` / `🛍️` 开头，含 `HH:MM` 会自动高亮 |
| `tips[]` | 底部彩条提示列表 | 每栏统一 **2–3 条** | **三栏条数尽量一致**（视觉齐平）；每条 `{badge, text, kind}`：`badge` **2–5 汉字**，`text` **14–22 汉字**，`kind` 取 `warn`(红) / `opt`(粉) / `transit`(蓝) / `step`(绿) |

### 要素 ⑤：回国好物图鉴（`值得购物清单.png`）
- 仅在 `trip.json` 填写了 `shopping[]` 时自动生成。
- **严禁 AI 伪造商品包装**：务必从品牌官网、机场免税店或权威零售页获取正面清晰浅底实拍图，裁边转 WebP（长边 ≤ 600px，质量 82–86），存 `assets/shopping/<item>.webp` 并填入 `image`。
- `shopping_meta` 建议补全 `title`、`subtitle`、`local`、`tax_free_tip`、`carry_tip`；`shopping[]` 分 **2–4 个均衡大类**，每类 3–5 件代表单品，单品写清 `local`（当地包装名/店招）、`price`、`buy_at`、`clerk_note`。

---

## 3. 可直接复制的 `trip.json` 视觉字段模板

```json
{
  "theme": "tokyo-autumn",
  "art_tier": "curated",
  "days": [
    {
      "day_id": "d1",
      "date": "2027-04-10",
      "city": "东京 · 浅草晴空塔与上野谷中",
      "local": "Asakusa, Skytree & Ueno",
      "route_caption": "浅草寺晨光 → 浅草名店 → 待乳山圣天(选) → 晴空塔 & 墨田水族馆 → 上野博物馆 → 谷中银座夕阳",
      "skyline_art": "assets/art/skyline-tokyo.webp",
      "stops": [
        {
          "stop_id": "d1-s01",
          "name": "浅草寺晨光",
          "short_name": "浅草寺",
          "local": "浅草寺 · Senso-ji",
          "start": "06:30",
          "end": "07:30",
          "lat": 35.7148,
          "lon": 139.7967,
          "art": "assets/art/asakusa.webp"
        }
      ],
      "route_legs": [
        {
          "leg_id": "d1-l01",
          "from": "d1-s01",
          "to": "d1-s02",
          "mode": "metro",
          "line": "浅草线",
          "duration_min": [10, 12]
        }
      ],
      "bottom_groups": [
        {
          "title": "清晨 · 浅草寺晨光与周边名店",
          "short_title": "浅草晨光 · 名店巡礼",
          "points": ["d1-s01", "d1-s02", "d1-s03"],
          "anchors": [
            { "stop": "d1-s01", "name": "浅草寺", "tag": "06:30避人潮" },
            { "stop": "d1-s02", "name": "浅草名店", "tag": "排队余量" },
            { "stop": "d1-s03", "name": "待乳山圣天", "tag": "非必去" }
          ],
          "callout": "🍜 07:40 浅草早餐（浅草饭团 / 浅草咖啡，二选一）",
          "tips": [
            { "badge": "浅草线", "text": "起晚可跳过 #03 待乳山圣天，直赴晴空塔", "kind": "opt" },
            { "badge": "排队余量", "text": "手机端看实时排队倒计时，守住 10:00 预约", "kind": "step" },
            { "badge": "大站出口", "text": "晴空塔站正面口直出，走错押上站走 B3", "kind": "transit" }
          ]
        }
      ]
    }
  ]
}
```

> **色板 `theme` 速选**：`tokyo-autumn`（墨蓝 × 朱红）、`kyoto-moss`（苔绿 × 陶橘）、`coastal-azure`（海蓝 × 暖橙）、`europe-stone`（石板灰蓝 × 砖红）、`china-ink`（黛青 × 印泥红）、`editorial`（通用杂志绿灰 × 暖红）。

---

## 4. 外部 Agent 常见 6 大翻车点（避坑清单）

| 翻车现象（"惨不忍睹"） | 真实根因 | 正确修法 |
| :--- | :--- | :--- |
| **1. 版式畸形、字体丑陋、卡片挤成一团** | Agent 绕过 `xhs_poster.py` 自己从零手写 HTML/SVG/Pillow | 严禁手写海报；只改 `trip.json` + 跑 `travel_cli.py final` |
| **2. 地图背景是大片空白灰格子** | 跑了 `--no-basemaps` 或从未运行 `prepare-basemaps` | 终稿前必跑 `prepare-basemaps <trip>` |
| **3. 地图上满屏灰色线或 `"交通待定"`** | 站点未填 `mode`/`line` 且 `route_legs[]` 缺失交通方式 | 在 `route_legs[]` 补全 `mode` 与简洁 `line` |
| **4. 底部全是单调彩色大圆球，没有插画感** | 所有站点均未配置 `art`，也未配置 `skyline_art` | 按第 2 节 Prompt 生成 3–5 张纯白底水粉小图 + 1 张天际线 |
| **5. 插画带难看的灰/白方框贴片或奇怪乱码字** | 生图 Prompt 未禁用文字/边框，或背景非纯白 `#FFFFFF` | 重绘并严格附带 `pure solid #FFFFFF white background` 与 `STRICTLY NO text/pins/borders` |
| **6. 底栏标题全是 `…` 且三栏高低极不齐** | 未写 `bottom_groups[]` 放任自动拼接长地名，或各栏 `tips` 数量悬殊 | 手工写 `bottom_groups[]`，守住 `short_title ≤ 10 字` 且每栏等量 `2–3` 条 `tips` |

---

## 5. 交稿前 6 项视觉与隐私自检（必过）

生成 `定稿/插画路线图/*.png` 后，**必须实际打开图片逐张检查**，全部打勾才算合格：
1. **底图与坐标**：真实地理底图已渲染，站点编号与路线方向箭头清晰，无明显跨海/飞点错误；
2. **交通与标注**：无 `"交通待定"` 灰色杂标，无文字严重互压或超出画框；
3. **插画融合**：水粉小图与页脚天际线均无缝融入暖米纸底，无硬边色块、无 AI 错字/水印；
4. **底栏排版**：`short_title` 与 `anchors[].name` **零 `…` 截断**，2–3 栏底部高度基本齐平；
5. **购物图鉴**（如有）：全部单品为真实官方包装图，当地语对照与价格完整不溢出；
6. **公开隐私脱敏**：拟发小红书或开源仓库的图片中，**不含**个人真实入住酒店/青旅具体信息、私人航班 PNR/订单号、证件号或不想公开的真实出行日期。
