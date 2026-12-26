# Travel 工作流演进架构与分期实施规格书（v5.1.0 · 开源双语加固版）

> **文档状态**：v5.1.0 稳定演进版（**v3.5 / v4.0 / v4.5 / v5.0 / v5.0.1 / v5.1.0 全阶段实施完成**；核心产品边界稳定，聚焦可靠性、双语体验、离线打包与工程维护性）
> **生效范围**：严格仅限当前 PocketTrip 项目工作区（及 `POCKETTRIP_HOME` / `--workspace` 指定工作区），不向全局配置扩散
> **基线版本**：v3 → v4.5（142 测）→ v5.0（263 测）→ v5.0.1 → v5.1.0（340+ Python 测 + 28+ Node 测 · 中英双语 + 便携布局 + 严格 SHA-256 CSP + DIGEST v4 + 4 视口验收）
> **演进状态**：**v3.5 ✅ → v4.0 ✅ → v4.5 ✅ → v5.0 ✅ → v5.0.1 ✅ → v5.1.0 ✅**

---

## 1. 核心定位与 6 项已锁定设计原则

本工作区面向 **100% 个人单人极限背包客自用**，所有架构演进遵循「轻巧、离线可靠、低价优先、零冗余」原则：

| 决策项 | 已锁定口径 | 核心工程约束 |
|---|---|---|
| **D1 · 单人自用与轻量隐私隔离** | **纯个人自用，仅保留单一 `定稿/行程总规划.html`（或 `portable` 布局下 `final/handbook.html`）**；不构建三级受众投影（`companion/public/personal`）、多人 AA 或同行精简版；v5.1 起内嵌本地光栅图由原始像素重编码剥离 EXIF/GPS/XMP 元数据 | 沿用现有 `boundary.py` + `.gitignore` + `private/` 物理隔离（证件/订单原件/私密账本留 `private/`，绝不嵌进可转发产物；公开 XLSX 默认不读 `private/ledger.json`） |
| **D2 · 机票与住宿分开独立比价** | **机票与住宿永远分开评估（`mode="flight"` vs `mode="hotel"`），绝不强制捆绑打包** | **机票默认无托运行李（`checked_bag_needed=False`）**，明确展示行李政策徽章（`仅随身小包 / 含手提登机箱 / 含托运 / 行李政策未知`）；**住宿涵盖青旅床位（Hostel）、胶囊旅馆、平价宾馆、机场免费过夜，按真实含税总价越便宜越好排序** |
| **D3 · 零自建服务器轻接入比价** | 免 Key 国际源（可选 `fli` / Google Flights）+ 官方公开搜索直链（Google Flights / Skyscanner / 携程 / 飞猪 / Booking / Agoda / Hostelworld）+ 手录兜底；v4.0 用 `/schedule` 定时扫价 | 不建 Docker/Postgres，不纳入里程积分；每项费用显式标注 `included / confirmed_zero / extra / unknown`，绝不重复计税，**任一核心费用为 `unknown` 绝不授予「最低总价」**；`link_only` 绝不伪造价格历史；行情全部存 `quotes.json`，刷新不碰 `trip.json` |
| **D4 · 统一时钟、稳定 ID 与防篡改验收** | 单一 UTC/IANA/DST/跨午夜时钟引擎（`time_calc.py` + `assets/airports.min.json`）驱动展示、校验与本地 ICS；显式一次性 `migrate-ids` 固化稳定 ID；构建清单绑定 `final` 与 `verify` 精确 SHA-256 | 保留 `revision` 字符串与 `meals[].picks[]` / `stays[].id` / `bookings[].id` 100% 向下兼容；软目标（`anchor_kind=="target"`）保留 `WARN` 且仍输出 `latest`，硬预约（`booked`）冲突阻断 `ERROR`；`TBD` 日期绝不产虚假时刻提醒 |
| **D5 · 凭证回填与个人实付账本（v4.0）** | 本地 `private/vouchers/`（EML/PDF/PKPass）+ 显式触发 `gmail` 扫单（先脱敏预览确认再落盘）；抢票/取消死线同步 `gcalendar`（离线退 `.ics`）；手机端内置**单人预算 vs 实付追踪 + 离线汇率/退税/小费速算器** | 严格四态分离（到店付酒店不自动记已付）；原币整数最小单位 + 明确方向十进制汇率 + 退款冲销上限校验；跨入口 `event_id` 幂等去重；**零多人 AA 逻辑** |
| **D6 · 应变建议与个人旅行档案馆（v4.5）** | 受约束局部路线微调与起晚/下雨/排队应变分支、多源航班动态快照、简表 Intake 安全草案、目的地行前速查卡、受控 `library/` 个人旅行档案馆（城市情报卡/历史航段与个人支出曲线/旅后复盘与确认后反哺 `preferences.md`） | 舍弃 GPX 海拔引擎与城市 GTFS 实时班表；`library/` 加入 `.gitignore`；**全局 MCP 工具增量 = 0**，全部收口 `travel_cli.py` |

---

## 2. 不可违背的架构不变量（Architecture Invariants）

### 2.1 四态严格状态机（Observed → Selected → Confirmed → Paid/Refunded）

> **防错原则**：严禁把「选中外链」当「已订」，严禁把「已订」自动记成「已付」（到店付青旅/宾馆、预授权、仅含登机信息的 PKPass 均不代表款项已实际支付）。

| 状态 | 存储落点 | 触发条件 | 写入规则与不变量 |
|---|---|---|---|
| **1. Observed（报价观测）** | `trips/<slug>/quotes.json` | `offers` 手录或 `live_quote` 取价 | 分配不可变 `observation_id`，记录 `fetched_at`、币种、费用项状态（`included / confirmed_zero / extra / unknown`）；**绝不改动 `trip.json` 或递增 `data_revision`** |
| **2. Selected（选中候选）** | `trips/<slug>/quotes.json`（`selections`） | 用户显式执行 `offers --select` | 冻结所选机票或住宿报价快照（`selections.flight` / `selections.hotel` 相互独立）；**刷新行情绝不覆盖已冻结选择**；**严禁 Agent 代为占座、下单、付款或退改** |
| **3. Confirmed（已订确认）** | `trips/<slug>/trip.json` + `private/vouchers_index.json` | v4.0 `import-booking` 经 `--dry-run` 预览确认，或手工写入 `flights[]`/`stays[]`/`bookings[]` | 同一订单的 EML + PDF + PKPass 三层去重仅落实 **1 份预订**；仅写非敏感决策字段至 `trip.json`，不自动写实付支出 |
| **4. Paid / Refunded（个人实付/退款）** | `trips/<slug>/private/ledger.json` | 真实付款/退款回执，或个人手动记账/草稿合并 | 仅追加不可变事件（`event_id` 跨入口去重）；到店付自动入账为 `0`；退款以 `reverses_event_id` 冲销且累计退款不超过原支出 |

### 2.2 并发锁与安全写盘协议

所有行程写者遵循作用域文件锁 + 原子替换（临时文件写入后 `os.replace`）：
1. **三类独立作用域锁**：
   - 计划/私密区锁：`trips/<slug>/.trip.lock`
   - 行情快照锁：`trips/<slug>/.quotes.lock`（与计划完全解耦，行情刷新不碰 `data_revision`）
   - 个人档案馆锁：`library/.archive.lock`（v4.5）
2. **显式只读与补丁式迁移**：
   - `normalize_trip()` 永远保持纯只读，绝不写盘或每次随机生成 UUID。
   - `migrate-ids` 仅对原始 JSON 做补丁式写入，**绝不回写归一化后的坐标**（防止 `gcj02` 被二次纠偏）。
3. **跨文件事务可恢复（v4.0 起）**：涉及同时写 `trip.json` 与 `private/*` 的命令（如 `import-booking`、`merge-ledger`）按 `--dry-run` 校验 `base_data_revision` + SHA-256，在 `private/.ops/<operation_id>.json` 记录 `pending → committed` 保障崩溃重放幂等。
4. **核心红线不退化**：保留所有站点/餐饮/弹窗/地图的 `from_me_url`（当前位置 → 该目的地）直达导航、100% 兼容现有 v2 `trip.json` 与旧版 `行程.json`、保留全部既有单测与 360/390/412/1440px 断网四视口 `verify`。

---

## 3. 工作区目录拓扑与边界契约

```text
pockettrip/
├── .agents\skills\travel-planner\
│   └── assets\airports.min.json    # 随 Skill 发行的开源静态机场库（< 450 KiB）
├── trips\<slug>\
│   ├── trip.json                   # 唯一计划事实源（不含证件号/PNR/票号）
│   ├── quotes.json                 # 独立机票 & 住宿比价快照与冻结选择（纯公开行情）
│   ├── intake_draft.json           # v4.5 简表导入待审草案（绝不覆盖已有 trip.json）
│   ├── itinerary.md                # 单向派生纯文本路书
│   ├── notes.md                    # 用户随手记（脚本与 AI 永不覆写）
│   ├── assets\                     # 手绘图与回国好物实拍 WebP
│   ├── 初稿\                        # V1 初稿三件套（方案.pdf + 总路线图.png + 路线互动图.html）
│   ├── 定稿\                        # 单人自用 Final 交付区
│   │   ├── 行程总规划.html          # 全能离线交互总手册（珊瑚暖阳 × 森系抹茶）
│   │   └── 插画路线图\*.png         # 每日双版本 1280px 手绘海报 + 值得购物清单.png
│   ├── 扩展导出\                    # 按需 .ics / .kml / .xlsx
│   ├── private\                    # 本地敏感私密区（.gitignore 忽略，脚本渲染绝不读取）
│   │   ├── vouchers\               # 原始 .eml / .pdf / .pkpass 确认单
│   │   ├── vouchers_index.json     # v4.0 三层去重索引
│   │   ├── ledger.json             # v4.0 个人单人实付账本事件流
│   │   └── .ops\                   # v4.0 跨文件提交恢复日志
│   └── .review\                    # V1 三角色审阅收据 + Final 构建清单 + 脱敏 verify 回执
├── library\                        # v4.5 个人旅行档案馆（.gitignore 忽略）
│   ├── .archive.lock               # 档案馆并发写锁
│   ├── city_cards\                 # 按城市沉淀的美食/青旅/POI 情报卡
│   ├── flights_archive.json        # 个人历史航段汇总
│   ├── spend_archive.json          # 个人历史分类实付曲线
│   └── visits_archive.json         # 已去国家/城市足迹
└── .travel-cache\                  # 公开共享地图瓦片缓存（.gitignore 忽略）
```

`.gitignore` 保持隔离：`private/`、`.review/`、`.render-cache/`、`trips/**/.trip.lock`、`trips/**/.quotes.lock`、`library/`、`.travel-cache/`。

---

## 4. 数据模型演进（`trip.json` v3 · 100% 向下兼容 v2 与旧版 `行程.json`）

1. **零破坏兼容约定**：
   - 保留顶层字符串 **`revision`**（如 `"2027-04-14 最终版"`），新增顶层整型 **`data_revision`**（初始 `1`）用于乐观锁。
   - 保留既有 **`meals[].picks[]`**、**`stays[].id`**、**`bookings[].id`**，不改名、不破坏旧模板与既有单测。
2. **v3.5 可选增量字段**：
   - 顶层：`schema_version`（支持 `2` / `3`）、`trip_id`（不可变短 ID 如 `trp_8f3a9c12`）、`data_revision`、`legacy_key_map`（记录旧标题前 24 字及位置键 → 新稳定 ID 映射，供手机端一次性自动迁移 `localStorage`）。
   - `flights[]`（顶层，已选定/锚定航班，不含 PNR/票号）：`flight_id`, `carrier`, `flight_no`, `dep_iata`, `arr_iata`, `dep_local`, `dep_tz`, `arr_local`, `arr_tz`, `dep_terminal`, `arr_terminal`, `baggage_summary`, `refundable_rule`, `free_cancel_until`, `status` (`planned | booked | changed | cancelled`), `linked_quote_id`, `linked_day_ids[]`, `official_manage_url`。
   - `stops[]` 扩展：`min_dwell_min`（最小必须停留分钟数）、`hard_end`（布尔，`end` 是否为不可压缩硬结束）、`place_key`（跨程地点指纹）。
   - `meals[]` 扩展：`meal_id`、`picks[].cand_id`；`shopping[].items[]` 可选 `item_id`。
   - `assumptions[]` 扩展：支持对象项带 `valid_until`、`verified_at`、`entity_ids[]`、`recheck_policy`、`fallback_option_id`。
3. **v4.0 / v4.5 预留顶层可选字段**：
   - v4.0 `tax_fx_rules`：`base_currency`, `local_currency`, `fx_rate`（十进制字符串 `1 local = X base`）, `fx_as_of`, `tax_free_threshold_minor`, `tax_rate_pct`, `handling_fee_pct`, `tipping_rule`, `source`, `verified_at`。
   - v4.5 `destination_brief`：`visa_rule`, `emergency_numbers[]`, `embassy_contact`, `power_plug_voltage`, `payment_ratio`, `sim_esim_note`。

---

## 5. 分阶段实施规格（v3.5 → v4.0 → v4.5）

### 阶段一：v3.5 ·「可信排期，独立比价」（✅ 已完成）

> **阶段目标**：打牢统一跨日/时区/夏令时时钟、稳定 ID 与本地存储平滑迁移、三角色收据与构建/验收哈希绑定，并交付面向极限背包客的「无托运优先机票 + 低价优先青旅/平价住宿」独立比价闭环。

| 模块 / 文件 | 改动类型 | 精确职责与硬契约 |
|---|---|---|
| `assets/airports.min.json` + `time_calc.py` | **新增** | 1. 静态开源机场表（未压缩 `< 450 KiB`，`_meta` 标明来源与许可）+ `ZoneInfo` UTC/IANA 时钟引擎，供 `route_legs.py`、`validator.py`、`extras_export.py` 共用。<br>2. 准确处理跨午夜红眼、跨时区、DST 春跳（`ERROR`）与秋叠（需显式偏移消歧）。<br>3. 严格区分计划 `end` 与 `hard_end`/`min_dwell_min`：软目标 `anchor_kind == "target"` 冲突报 `WARN` 且保留输出 `latest`（兼容 `test_workflow.py` 09:30 vs 09:23 断言）；硬预约 `anchor_kind == "booked"` 冲突阻断 `ERROR`；`TBD` 日期绝不产虚假时刻事件或硬冲突。 |
| `schema_model.py` | 修改 | 支持 v3 可选字段；`normalize_trip()` 纯只读；导出 `migrate_trip_ids(trip_path, *, dry_run=True)` 在 `.trip.lock` 下仅补丁式修改原始 JSON（保 `gcj02` 坐标与字符串 `revision`），二次执行 100% 幂等。 |
| `route_legs.py` & `validator.py` | 修改 | 统一调用 `time_calc.py`；`route_legs` 同时给 `from_stop_id`/`to_stop_id` 与 1-based `from`/`to` 且矛盾时阻断 `ERROR`；校验 `flights[]` 与 `assumptions[].valid_until` 过期 `WARN`；既有最小合法样本保持 0 ERROR / 0 WARN。 |
| `extras_export.py` | 修改 | 接入 `time_calc.py`：确定性稳定 ICS UID（`{trip_id}:{entity_id}:{milestone_kind}@travel.local`）、IANA `TZID`、跨日事件、全天 `VALUE=DATE`、跳过 `TBD` 定时提醒；XLSX 外来文本以 `= / + / - / @` 开头时按字面文本转义防公式注入，保留合计公式。 |
| `gate.py` | 修改 | 1. `verify_draft_receipt()` 默认必需三角色 `("proposal_pdf", "overview_png", "interactive_map_html")`，记录 `digest_version: 2` 与已审 `options` 哈希（切未变既定备选免重审）。<br>2. `_approval_snapshot()` 纳入 `flights[]` 决策字段（航司/航班号/起降机场与时刻时区/免费取消死线/状态），排除行情刷新与预估波动。<br>3. 新增 `record_build_manifest()`、`verify_build_manifest_match()` 与 `record_verify_receipt()`，将 `final` 产出与 `verify` 前后校验绑定精确 SHA-256（回执仅含脱敏检查码与计数，不含本机绝对路径）。 |
| `handbook.py` | 微调 | 仅升级 `localStorage` 键前缀优先用 `trip.trip_id`（无则回退 `title[:24]`）+ 首次打开按 `legacy_key_map`/旧前缀自动迁移打卡与餐饮选择，不改动现有视觉布局、CSS 与 `from_me_url` 导航。 |
| `quotes.py` + `proposal.py` | **新增** / 修改 | 1. 机票与住宿**独立建表与排行**（存入 `quotes.json`，受 `.quotes.lock` 原子保护）：<br>   - **机票（`mode="flight"`）**：默认 `checked_bag_needed=False`（免托运），显式行李政策徽章，核算真实含税现金总价（含税不重复加，`unknown` 项禁止授予最低总价），给出至多 Top-3（最低总价 / 最省时 / 时段最顺；仅 2 项则只返 2 项）。<br>   - **住宿（`mode="hotel"`）**：显式支持 `hostel_dorm`（青旅床位）/ `capsule`（胶囊）/ `budget_hotel`（平价宾馆）/ `airport_sleep`（机场过夜），按真实含税总价**低价优先**，给出至多 Top-3（最低总价 / 交通最顺 / 免费取消最灵活）。<br>2. 适配器声明能力：`manual`（离线可用）、`fli`（免 Key 可选，缺包/离线优雅降级返 `fallback_links`）、`link_only`（官方公开比价直链，绝不写价格历史）。<br>3. `select_offer()` 冻结选中快照，后续行情刷新不覆盖选择也不改 `trip.json`。<br>4. `proposal.py` 接收可选 `quotes=None`，有数据时在 V1 `方案.pdf` 渲染两张独立比价表。 |
| `travel_cli.py` + 文档与 Schema | 修改 | 新增 `migrate-ids`、`offers` 子命令；`draft` 自动加载可选 `quotes.json` 传给 `proposal`；`final` 生成 HTML 后写 Build Manifest；`verify` 验前验后核对 Manifest 哈希并写脱敏 Verify Receipt；`doctor` 增加 `airports.min.json` 检查。 |

**v3.5 验收硬标准**：
- [x] 全套单测（`test_workflow.py`、`test_time_gate.py`、`test_quotes.py`）100% PASS。
- [x] `travel_cli.py doctor` 返回 `ok: true` 且检测到 `assets/airports.min.json`。
- [x] `trips/demo-tokyo-yokohama-4d/trip.json` 跑通 `validate`（0 ERROR / 0 WARN）→ `draft` → `final --confirmed` → `verify`（18/18 视口 0px 溢出、`from_me_url` 直达、Build Manifest & Verify Receipt SHA-256 匹配且回执无绝对路径）。
- [x] `migrate-ids` 对含 `gcj02` 坐标旧行程连续执行两次完全幂等；篡改定稿 HTML 1 字节后 `verify` 前检阻断。
- [x] `offers` 独立机票（免托运行李徽章、`unknown` 禁评最低价、2 候选返 2 项）与青旅/胶囊/平价宾馆（低价优先、含城市税、`select` 冻结不受刷新影响）全部通过。

---

### 阶段二：v4.0 ·「凭证回填与个人实旅闭环」（✅ 已完成）

> **阶段目标**：打通本人下单后的确认单解析回填、日历死线同步、定时降价与行前天气/手动晚点复检，以及手机离线端「单人预算 vs 实付记账 + 汇率/退税速算器」。

| 模块 / 文件 | 改动类型 | 精确职责与硬契约 |
|---|---|---|
| `booking_import.py` | **新增** | 解析 `private/vouchers/`（`.eml` / `.pdf` / `.pkpass`）及显式指定的单条 `gmail_msg_id` 载荷；`--dry-run` 脱敏预览确认后再经 `.trip.lock` + `private/.ops/` 事务落盘；三层去重索引确保同订单只建 1 份预订、到店付不记实付；异常/超限文件返类型化错误且不回显原件隐私。 |
| `calendar_sync.py` | **新增** | 按稳定逻辑键（`trip_id + entity_id + milestone_kind`）与已连 `gcalendar` 幂等同步抢票/免费取消/值机死线，仅管理本项目标记事件；离线/未连时自动回退本地 `.ics`。 |
| `quotes.py` (`watch`) & `recheck.py` | **新增** | 1. `watch`：仅对 `live_quote` 适配器按同条件扫价（配合 `/schedule`），目标价告警去重、到期停机、漏跑不补造假历史。<br>2. `recheck --window T-7\|T-3\|T-1 [--flight-delay <id>=<+min>]`：免 Key Open-Meteo 逐日天气 + 过期 `assumptions` 复检 + 手动航班晚点连锁重算（调用 `time_calc.py` 评估末班车/最晚入住/次日首站影响并给出已有 B 方案）。 |
| `ledger.py` + `handbook.py` | **新增** / 修改 | **纯个人单人账本（零多人 AA）**：原币整数最小单位、十进制汇率、退款冲销上限校验、`event_id` 跨入口幂等去重；在离线手册内以轻量抽屉形式提供「单人实付速记 & 预算进度（支持 JSON 草稿导出与 `merge-ledger` 幂等合并）」与「离线汇率/退税/小费速算器」（读 `tax_fx_rules`）；`extras_export.py` 同步输出 XLSX 预算/实付/待付/退款/净支出列。 |

---

### 阶段三：v4.5 ·「智能应变与个人旅行档案馆」（✅ 已完成）

> **阶段目标**：补齐受约束局部路线微调、航班动态快照、安全简表 Intake、目的地行前速查卡与跨行程个人旅行档案馆。

| 模块 / 文件 | 改动类型 | 精确职责与硬契约 |
|---|---|---|
| `route_advice.py` | **新增** | 锁定硬预约、`deadline`、营业窗与必去核心站，仅对同片区可交换站提出省时建议（无耗时依据一律标「未知」）并生成「起晚 / 排队 / 下雨」一键切换分支。 |
| `flight_status.py` | **新增** | 承接 v4.0 手动晚点重算，扩展结构化航班动态快照与航司/航旅纵横直达入口（零付费实时推送依赖）。 |
| `intake.py` | **新增** | 将 `.txt`/`.md`/`.docx` 攻略或备忘录解析为 `trips/<slug>/intake_draft.json`（全量标 `status: "待核实"`），**绝不直接覆写已有 `trip.json`**。 |
| `handbook.py` | 修改 | 渲染 `destination_brief` 行前安全/签证/插座/现金刷卡比例/SIM 速查卡，继续通过 360/390/1440px 断网 `verify`。 |
| `city_cards.py` & `recap.py` | **新增** | 在受控 `library/`（`.gitignore` + `.archive.lock`）沉淀按 `trip_id + place_key` 幂等归档的城市美食/青旅/POI 情报卡（超 90 天或过期强制复核）、个人历史航段与支出曲线、国家/城市足迹，以及旅后复盘；对 `preferences.md` 的反哺须经用户逐条确认且校验基线 SHA。 |

---

### 阶段四：v5.0 ·「现场五利器、无损瘦身与安全事务闭环」（✅ 已完成）

> **阶段目标**：修复全部 P0/P1/P2 审计缺陷，抽离公共 IO/航班/身份原语，实现离线总手册同图去重无损瘦身与前端 JS 模块化，按「有数才显、平时收起」交付 5 项单人极限背包客新工具与 3 个日常快捷动作，统一写盘默认预览契约并建立 4 天合成全功能验收样板 `trips/TBD-v5-sample/`。

| 模块 / 文件 | 改动类型 | 精确职责与硬契约 |
|---|---|---|
| `io_primitives.py` / `flight_utils.py` / `trip_identity.py` / `boundary.py` | **新增** / 加固 | 统一 OS 内核文件锁（固定锁文件不删）、原子写、`read_json_strict_or_missing`（坏文件抛 `CorruptStateError` 绝不当空库）、航班主键解析与跨午夜 `parse_eta` / 纯公开直链、统一 `TripIdentity`（仅认显式 `legacy_trip_ids`）、祖先联接与精准目标文件校验。 |
| `route_advice.py` / `recheck.py` / `flight_status.py` / `transit_calc.py` / `route_legs.py` / `time_calc.py` | 修改 / **新增** | 四语义统一硬锚点（禁删/禁移/最早离站 `hard_end`/最迟到达）；按下一受威胁锚点截断删站候选、同段取 `min(预约倒推, last_departure)`、支持 `days[].bypass_legs[]`（无桥接报「未知」）；新增 `queue_margin`（显式 `queue_service_min` 才启用）与 `pass_breakeven`（满配 vs 核心线）；`route_legs` 稳定 `from_stop_id`/`to_stop_id` 与 `time_calc` 跨午夜 UTC 区间；`flight_status` 同锁字段合并与跨午夜 ETA。 |
| `gate.py` / `prepare_basemaps.py` / `schema_model.py` / `calendar_sync.py` | 修改 | `DIGEST_VERSION = 3`（覆盖 `bookings[].action_by` + 一次性无硬编码 v2 升级路径 + 严格 `--option` + 冻结源数据摘要供 `verify` 校验）；`prepare_basemaps` 在 `.trip.lock` 下按稳定足迹补丁回写；损坏 `.ops/` 原样保留并阻断；`calendar_sync` 先解析绑定账号再建 provider、已知远端 ID 精确查找。 |
| `quotes.py` / `proposal.py` / `intake.py` / `city_cards.py` / `recap.py` / `ledger.py` / `booking_import.py` / `home_pack.py` | 修改 / **新增** | 住宿 `overnight` 真实过夜成本（整次住宿单次交通费、可睡分钟与入住风险，绝不按晚倍乘）；`watch` 校验响应证据与时间序；`intake` 拒读 `private/`；归档先全量校验再落盘、逐实体凭证据记录实访/实飞、`P-<sha12>` 稳定提案 ID；新增 `home_pack.py` 消费 `trip-pack/v1`（锁顺序 `.trip.lock → library/.archive.lock` 可恢复幂等提交）。 |
| `handbook.py` / `handbook_styles.py` / `maps.py` / `interactive_map.py` / `assets/handbook_js/*.js` / `verify_handbook.cjs` | 修改 / **新增** | 同图 SHA-256 去重进 `appData.media`（东京无损减重 ~1.3 MB）；模块化内联 JS；修手机总览页窄屏溢出、多号码拆 `tel:`、运行时重算过期徽章、跨午夜 `Now`、取消二号餐厅还原导航、Web Locks 账本并发提交、零查询参数外泄；新增「导出旅途回家包」与 4 个有数才显的页面组件。 |
| `travel_cli.py` / `validator.py` / `trip.schema.json` / `trips/TBD-v5-sample/` / 文档 | 修改 / **新增** | 删除死代码 `xhs_guide.py`；生产 `archive` 移除 `--prefs-path` 且先验偏好基线再归档；写盘命令统一默认 `--dry-run` / `--apply`；新增 `late` / `flight-delay` / `home` 三个薄封装快捷动作；建立 4 天合成全功能验收样板 `trips/TBD-v5-sample/`。 |

---

## 6. CLI 命令总览（全局 MCP 增量 = 0，全部收口 `travel_cli.py`）

| 阶段 | 新增 / 升级命令 | 职责摘要 |
|---|---|---|
| v3.5 | `travel_cli.py migrate-ids <trip> [--dry-run \| --apply]` | 补丁式写入原始 JSON，固化 `trip_id`、稳定实体 ID、`data_revision` 与 `legacy_key_map` |
| v3.5 | `travel_cli.py offers <trip> --mode flight\|hotel [--add-json ...] [--select <id>] [--links] [--live-fli] [--summary]` | 独立机票（免托运优先）与住宿（青旅/胶囊/平价宾馆低价优先）比价、冻结选择与直链/实时查询 |
| v3.5 | `travel_cli.py draft <trip>` | 自动载入可选 `quotes.json` 渲染 V1 独立机票/住宿比价表，写 3 角色审阅收据 |
| v3.5 | `travel_cli.py final <trip> --confirmed` | 产出单人全能离线手册与双版本海报，并写入绑定产物 SHA-256 的 Build Manifest |
| v3.5 | `travel_cli.py verify <trip>` | 验前验后双核 Build Manifest 哈希 + 断网四视口（360/390/412/1440px）自动验收 + 写入脱敏 Verify Receipt |
| v3.5 | `travel_cli.py doctor` | 增加 `assets/airports.min.json` 静态机场库就绪检查 |
| v3.5 | `travel_cli.py export-extras <trip> --formats ics,kml,xlsx` | 统一时钟稳定 UID/TZID 本地 `.ics`、防公式注入 `.xlsx` 与 `.kml` |
| v4.0 | `travel_cli.py import-booking <trip> (--file <private/...> \| --gmail-payload <...>) [--dry-run \| --apply]` | EML/PDF/PKPass/选定 Gmail 脱敏解析、三层去重索引与确认回填 |
| v4.0 | `travel_cli.py watch <trip> (--add-flight\|--add-hotel\|--run\|--list\|--schedule-hint) [--apply]` | 同条件 `live_quote` 定时扫价、告警去重与到期停机 |
| v4.0 | `travel_cli.py recheck <trip> --window T-7\|T-3\|T-1 [--flight-delay <id>=<+min>]` | Open-Meteo 天气 + 过期假设 + 手动航班晚点连锁重算 |
| v4.0 | `travel_cli.py sync-calendar <trip> [--dry-run \| --apply]` | 逻辑键幂等日历同步（离线回退 `.ics`） |
| v4.0 | `travel_cli.py merge-ledger <trip> <draft.json> [--dry-run \| --apply]` | 手机端个人实付草稿按 `event_id` 幂等合并至 `private/ledger.json` |
| v4.5 | `travel_cli.py advise-route <trip> [--day d1] [--scenario late\|rain\|queue\|optimize]` | 受约束局部路线微调与现场应变分支（只读 `trip.json`） |
| v4.5 | `travel_cli.py flight-status <trip> (--flight <id> [--delay-min N] [--offline] \| --list)` | 轻量航班动态快照（`.review/flight-status.json`）+ 官方/航旅纵横直链 + 复用 `recheck` 晚点连锁 |
| v4.5 | `travel_cli.py intake <raw_file> --trip-dir trips/<slug>` | 攻略/备忘录（`.txt/.md/.docx`）解析为 `intake_draft.json`（全量「待核实」，绝不覆写已有 `trip.json`） |
| v4.5 | `travel_cli.py city-cards (--query <city> \| --archive <trip>)` | 个人城市情报卡归档与查询（`library/city_cards/`，超 90 天或过期自动标需复核） |
| v4.5 | `travel_cli.py archive <trip> [--cards] [--recap] [--propose-prefs] [--apply-prefs IDs --expected-prefs-sha SHA] [--apply]` | 沉淀旅后复盘、历史航段/实付/足迹、城市情报卡与受基线 SHA 保护的工作区根 `preferences.md` 反哺（默认预览） |
| v5.0 | `travel_cli.py late <trip> --delay-min 45 [--day d1]` | 日常快捷动作「我晚了」（薄封装 `advise-route --scenario late`，只读） |
| v5.0 | `travel_cli.py flight-delay <trip> <flight> --eta "00:20+1d" [--apply]` | 日常快捷动作「这班机晚了」（薄封装 `flight-status` + `recheck` 晚点连锁，默认预览） |
| v5.0 | `travel_cli.py home <trip> <trip-pack.json> [--brief] [--apply]` | 日常快捷动作「我回来了」（消费手机「旅途回家包 JSON」，跨锁事务幂等入库，默认预览） |
| v5.0.1 | `travel_cli.py cache-prune <trip> [--keep-builds 2] [--prune-basemaps] [--apply]` | 受控清理 `.render-cache/` 过期缓存与无主历史底图（默认预览，保留当前构建清单、最近 N 版与被引底图，绝不删符号链接） |
| v5.1.0 | `pockettrip init / status / inspect / serve / setup-renderer` | 交互/模板建项（`--interactive`）、低 token 状态与切片、局域网单文件传输（`--download` / `--qr` / `--no-qr`）、Wheel 用户级渲染器配置；`validate --strict-schema`、`draft --html-only`、`final --html-only --embed-posters` |

### 阶段五：v5.0.1 → v5.1.0 ·「可靠性收口、双语打包与开源加固」（✅ 已完成）
- **全部 Astra R3 P0/P1 清零**：硬/软时间约束分离 + 自由文本 `deadline` 仅展示 + 缺 `basis` 失败封闭 + 删站后重验 `hard_end`；多页地图禁止退回全日序号且独立校验热区目标坐标；账本/恢复统一行程归属与 `event_id` 唯一性、损坏态仅允许导出原始备份；实访按实体合并 + 实飞按航段快照绑定；公开输出统一脱敏且拒绝链接直接省略；日历仅认事件级 404/410 且失响应转 `conflict`；`verify` 强制全部必检项显式通过；PNG 目标逐文件安全复制与仅清理上次清单登记文件；显式/派生 `cand_id` 碰撞报错 + 正式行程内容完整度软 WARN。
- **v5.1.0 开源双语与工程加固**：可安装 `pockettrip` 包入口（`--workspace` / `POCKETTRIP_HOME`）与 `init` / `status` / `inspect` / `serve` 子命令；原生中英双语（`"lang": "en" | "zh"`）与便携 ASCII 布局（`"output_layout": "portable"`）；DIGEST v4 确认收据与严格 SHA-256 CSP + 4 视口（`360/390/412/1440px`）断网验收 + EN 模式中文泄漏门禁 + `@media print` 当前页/全本打印支持 + 内嵌光栅图 EXIF 剥离。
- **架构轻量化与提速**：`render_handbook()` 拆分为 `handbook_media/day/atlas/shopping/prep`；`.render-cache/webp/` 跨次编码缓存；`verify_handbook.cjs` 8→4 次加载提速；`travel_cli.py` 延迟加载重模块 + `--brief` 精简输出；规划热文档按需分层瘦身超 60%。
- **3 项轻量微功能**：手机非必去站「跳过此站」、顶栏一键「回酒店 / 去机场」应急卡、`export-extras --formats kml` 10 KB Organic Maps 分目录离线标点包。

---

## 7. `/swarm` 零冲突并行切分（v3.5 单人精简版）

| 工位 | 独占可写文件 | 核心交付 |
|---|---|---|
| **`integrator`** | `docs/ROADMAP_SPEC.md`、`preferences.md`、`.gitignore`、`templates/trip.schema.json`、`travel_cli.py`、`AGENTS.md`、`SKILL.md`、`references/schema-and-cli.md`、`tests/test_workflow.py`（独立 `mkdtemp` 夹具 + CLI 集成测试） | 规格定版、CLI 接线、文档同步与全套回归守护 |
| **`clock-gate`** | `assets/airports.min.json`、`time_calc.py`、`schema_model.py`、`route_legs.py`、`validator.py`、`extras_export.py`、`gate.py`、`handbook.py`、`tests/test_time_gate.py` | 统一时钟、本地 ICS、幂等 `migrate-ids`、3 角色收据 + Build Manifest / Verify Receipt、`trip_id` 存储迁移 |
| **`quotes-engine`** | `quotes.py`、`proposal.py`、`tests/test_quotes.py` | 独立机票（免托运徽章）+ 青旅/胶囊/平价宾馆（低价优先）比价引擎与 V1 双独立比价表 |
| **`verifier`** | **只读，零源码写权限** | 全量单测、`doctor`、`demo-tokyo-yokohama-4d` 全流程 + Manifest/Receipt 校验、独立临时目录 `offers` / `migrate-ids` 复验 |
