# PocketTrip 项目协作规则（v5.0.1 · 单人极限背包客自用）

仅适用于当前 PocketTrip 工作区（复制到本地即可使用）。详细流程与命令见 [.agents/skills/travel-planner/SKILL.md](.agents/skills/travel-planner/SKILL.md)。

## 1. 四档分流与按需加载
| 请求类型 | 路径 |
| :--- | :--- |
| **正式新行程（≥3天/跨城）** | 读 `preferences.md` + `SKILL.md` → 对话对「路线走向+住宿片区+每日主题」骨架 → V1 → 确认 → Final → `verify`。 |
| **短途新行程（1–2天单城）** | 跳过骨架，读 `preferences.md` + `SKILL.md` 直接 V1 → 确认 → Final → `verify`。 |
| **灵感 / 单点问答** | 直接答复，按需记 `wishlist.md`，不跑流水线。 |
| **既有行程微调 / 改线** | 先审更优解 → **按天切片读 `trip.json`（禁在读 `trip.json` 后再读派生 `itinerary.md`）** → 局部改并复跑 `verify`。 |

- **设计规范按需读**：常规规划看 `SKILL.md` 视觉摘要即可，**无需**读完整 [DESIGN.md](DESIGN.md) 或 `editorial-design.md`（仅改样式/渲染脚本时读取）。

## 2. 红线与三类写盘边界
- **单人自用**：遵循 `preferences.md`（首次使用可由 [preferences.example.md](preferences.example.md) 复制改写）（满配+非必去分级、无托运、机酒分开比价、低价床位优先、零多人 AA、仅交付单一 `定稿/行程总规划.html`）。
- **时效不编造**：营业/闭馆/放票/末班/签证查官方并写 `sources[]`；未知写 `assumptions[]` + B 方案。
- **三类命令边界**：
  1. **只读**：`doctor`/`validate`/`ledger`/`advise-route`/`late`/`recheck`（默认不写缓存，加 `--write-cache` 才写）及全部 `--dry-run`（路上优先 `--brief`）；
  2. **派生渲染**：`draft`/`final`/`export-extras`（仅写 `初稿/`、`定稿/`、`扩展导出/`、`itinerary.md`、`.review/`、`.render-cache/`）；
  3. **事实源/状态修改**：其余写盘命令默认 `--dry-run` 预览，**加 `--apply` 落盘**；例外：`offers` 直写易变 `quotes.json`（不改 `trip.json`），`prepare-basemaps`（及 `draft` 自动补底图）补丁写 `trip.json` 底图字段。
- **交付与隐私**：主导航一律 `from_me_url`（当前位置 → 目的地）；交付必跑 `verify`（`360/390/412/1440px` 四视口 + DIGEST v3 清单防篡改，漂移退出码 `5`）；禁代下单付款；含证件/PNR/订单号的凭证仅入 `trips/<slug>/private/`（`.gitignore`），**禁入 HTML/PDF/PNG/KML 或 `library/`**；写盘走 `io_primitives.py` 文件锁与 `boundary.py` 防护；`archive` 仅改工作区根 `preferences.md` 且验基线 SHA 与提案 ID。

## 3. 修改前先判断更优解
改动既有 `trip.json` 前先排查回头路、赶车、闭馆冲突、换酒店折腾与更优走法；有隐患或更优解先汇报反问确认，确认后再改（用户明示“直接改不用确认”除外）。

## 4. 单一事实源
正式行程位于 `trips/YYYY-MM-目的地/`（未定用 `TBD-目的地`），`trip.json` 为唯一事实源，`quotes.json` 存易变报价（规格见 [docs/ROADMAP_SPEC.md](docs/ROADMAP_SPEC.md)）；`itinerary.md` 与初稿/定稿单向派生；`notes.md` 与 `private/` 归用户所有，脚本与 AI 绝不覆写。
