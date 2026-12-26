# Schema 与 CLI 速查契约（v1.0.0）

根目录直接运行：`uv run --frozen pockettrip <subcommand> ...`（支持全局前置参数 `--workspace <dir>` 或环境变量 `POCKETTRIP_HOME`；Windows 下 `--add-json` 优先传行程目录内 JSON 文件）。

## 1. 三类写盘边界
- **只读**：`doctor`、`status`、`inspect`、`validate`、`ledger`、`advise-route`、`late`、`serve`、`recheck`（默认不写缓存，加 `--write-cache` 才写）、`city-cards --query`、`offers --summary/--links` 及所有 `--dry-run`。
- **派生渲染**：`draft`（含纯 Python `--html-only`）、`final`（含纯 Python `--html-only`）、`export-extras`（仅写 `初稿/` 或 `draft/`、`定稿/` 或 `final/`、`扩展导出/` 或 `exports/`、`itinerary.md`、`.review/`、`.render-cache/`；公开 XLSX 仅在显式传 `--include-spend-summary` 时才读 `private/ledger.json`）。
- **事实源/状态修改**：其余写盘命令均默认 `--dry-run` 预览，**显式 `--apply` 落盘**（含 `init`、`setup-renderer`、`cache-prune`）；例外：`offers` 直写易变 `quotes.json`（不改 `trip.json`），`prepare-basemaps`（及 `draft` 自动补底图）补丁写 `trip.json` 底图字段。

## 2. 日常核心命令（省略 `uv run --frozen pockettrip` 与 `"trips/<slug>/trip.json"`）
| 命令 | 关键参数与说明 |
|---|---|
| `init <slug>` | `[--template minimal\|standard] [--lang zh\|en] [--layout zh\|portable] [--interactive] [--apply]`；生成可立即校验的新行程骨架，绝不覆盖已有 `trip.json` |
| `status <trip>` | `[--brief]`；只读汇总 validate / draft / final / verify 状态并给出准确 `next_action` 与 `next_command` |
| `inspect <trip>` | `[--summary \| --day d2 \| --stop d2-s01 \| --pending] [--brief]`；低 token 结构化切片查看行程 |
| `validate <trip>` | `[--json] [--strict-schema]`；枚举/拼写检查 + Draft 2020-12 严格 Schema 校验；ERROR 阻断，WARN 提示 |
| `offers <trip>` | `--mode flight\|hotel`、`--add-json`、`--select <id>`、`--summary`、`--filter-currency JPY`、`--links`、`--live-fli`、`--include-checked-bag`；机酒永不捆绑 |
| `draft <trip>` | `[--layout zh\|portable] [--html-only] [--no-basemaps] [--no-markdown]`；V1 三件套 + DIGEST v4 收据（`--html-only` 零 Node 纯 Python 初稿） |
| `final <trip>` | `--confirmed [--decision "..."] [--option "..."] [--layout] [--html-only] [--embed-posters both\|map-only\|svg-only] [--art-tier] [--no-cache] [--with-bookings-pdf] [--with-exec-cards] [--with-kml] [--prune-cache]`；默认 `both` 双图，写 SHA-256 构建清单 |
| `verify <trip>` | `[--html <path>]`；验前/验后/签发三核清单与源摘要（漂移退出码 `5`）；断网 4 视口（`360/390/412/1440px`）+ EN 泄漏门禁 + `@media print`（含暗色/全本）+ 隐私扫描 |
| `serve <trip>` | `[--host 0.0.0.0] [--port 0] [--once] [--download] [--qr \| --no-qr] [--timeout N]`；严格只读单文件传输，支持终端二维码与附件下载 |
| `recheck <trip>` | `[--window T-7\|T-3\|T-1] [--flight-delay SPEC] [--offline] [--write-cache] [--brief]`；天气按 `(date,lat,lon)` 缓存，默认不写缓存 |
| `late <trip>` | `[--delay-min 45] [--day d1] [--from-stop <id>] [--brief]`；只读；硬/软约束分离、无依据失败封闭报「未知」；`--brief` 省 50%–71% token |
| `flight-delay <trip> <flt>` | `[--eta "00:20+1d"] [--delay-min N] [--terminal] [--gate] [--offline] [--brief] [--apply]`；跨午夜须写 `+1d` 或完整日期；默认预览 |
| `home <trip> <pack.json>` | `[--library-dir] [--brief] [--apply]`；消费 `trip-pack/v1`（含可选脱敏 `field_notes[]`），按实体合并实访、按航段快照绑定实飞；`.trip.lock → .archive.lock` 幂等提交 |

## 3. `trip.json` 核心字段（v1.0.0 全可选，向下兼容 v2/v3/v4）
| 层级 | 关键字段 | 规则 |
|---|---|---|
| 顶层身份 | `schema_version`(2/3), `trip_id`, `legacy_trip_ids[]`, `data_revision`, `legacy_key_map`, `lang`(`zh`\|`en`), `output_layout`(`zh`\|`portable`), `nav_provider`(`google`\|`apple`\|`amap`), `theme`, `art_tier` | `migrate-ids` 固化；跨行程串账一律拒绝；导航默认**海外优先 Google/Apple Maps、中国大陆优先高德/Apple Maps**（设 `nav_provider:"apple"` 将 Apple 地图置首） |
| `flights[]` | `flight_id`, `carrier`, `flight_no`, `dep/arr_iata`, `dep/arr_local/tz`, `dep/arr_terminal`, `baggage:{cabin_kg}`, `free_cancel_until`, `status`, `linked_day_ids[]` | 禁写 PNR/票号/查询参数；驱动顶栏「去机场」与 `#shopping` 称重 |
| `stays[]`/`bookings[]` | `id`, `name`, `local`, `address`, `nights[]`, `late_checkin_until`, `status`; `bookings[].action_by` | 驱动顶栏「回酒店」大字地址卡；`late_checkin_until`/`action_by` 纳入 DIGEST v4 |
| `transit_passes[]` | `pass_id`, `name`, `price_minor`, `currency`, `valid_from/until`(带偏移 ISO), `covered_legs:[{day_id,leg_id}]` | 对比满配线 vs 核心线回本；缺价/跨币种/缺桥接不虚报 |
| `shopping_meta`/`shopping[]` | `return_flight_id`; 单品 `item_id`, `name`, `local`, `image`, `clerk_note`, `weight_g`(整数克) | `image` 仅放官网包装 WebP；正式行程缺图报软 WARN |
| `days[]` | `day_id`, `date`, `city`, `local`, `zone`, `stay_id`, `tab_label`, `route_caption`, `skyline_art`, `basemap`, `basemap_art`, `atlas_basemaps`, `atlas_pages`, `bottom_groups[]`, `stops[]`, `meals[]`, `route_legs[]`, `bypass_legs[]`, `alternatives[]` | `bypass_legs[]` 供删站/手机跳过/通票核心线桥接；单日离线底图自动叠加到 `#map-view`；`bottom_groups[]`/`skyline_art`/`atlas_basemaps` 驱动小红书一图流（详见 [xhs-poster-guide.md](xhs-poster-guide.md)） |
| `stops[]` | `stop_id`, `name`(CJK≤14/拉丁≤28), `short_name`, `local`, `art`, `start/end`, `lat/lon`, `optional`, `hard_end`, `min_dwell_min`, `queue_service_min`, `closed_days[]`, `booking_ids[]`, `deadline`(仅展示), `deadline_iso`(硬截止) | `optional` 站手机端显示「跳过」；支持折叠 1 行现场备忘（`field_notes[]`）；`queue_service_min` 纳入 DIGEST v4 |
| `meals[]` | `meal_id`, `meal`, `time`, `before_stop`/`after_stop`, `picks[{cand_id,name,local,price,specialty,lat,lon}]` | 建议 2–4 家；显式与派生 `cand_id` 碰撞报 `DUPLICATE_CAND_ID` ERROR |
| `route_legs[]` | `leg_id`, `from/to_stop_id`, `mode`, `duration_min`, `buffer_min`, `basis`, `arrive_by`, `anchor_kind`, `last_departure`, `fare_minor`, `currency`, `exit_card:{exit_local,landmark,rejoin,image?}` | 多页地图无法解析目的站直接阻断；缺 `basis` 硬预约报「未知」 |
| 顶层辅助 | `tax_fx_rules`, `destination_brief`, `assumptions[]`, `packing[]`, `checklist[]`, `sources[]` | `destination_brief` 仅 `#prep` 渲染，多号码拆 `tel:`；全渠道公开输出统一脱敏（单源规则 `assets/privacy_rules.json`） |

## 4. 报价、回家包、门禁与退出码
- **`quotes.json`**：`flights[]`（免托运）、`hotels[]`（可选 `overnight` 单次交通费+睡眠+入住风险）、`watches[]`（跨轮同口径，核心费未知或入住不可能禁授最低总价）。
- **`trip-pack/v1`**：`schema`, `trip_id`, `data_revision`, `exported_at`, `ledger`(`solo-ledger-draft/v1`), `checkins[{day_id,stop_id,state:"visited"|"skipped",visited_at?}]`, `meal_choices[]`, `purchases[]`, `flown_flight_ids[]`, `flown_flights[{flight_id,origin,destination,dep_date,flight_no}]`, 可选 `field_notes[{day_id,stop_id,note}]`。损坏账本禁导伪空包，仅允许原始备份。
- **门禁与锁**：DIGEST v4 覆盖日期/站序/硬时刻/`queue_service_min`/`late_checkin_until`/leg `basis`/住宿/预约/航班/预算；`draft --html-only` 写 2 角色收据仅允许 `final --html-only`（完整 `final` 仍严守 3 角色收据）；三固定 OS 锁（`.trip.lock`/`.quotes.lock`/`.archive.lock`）。
- **退出码**：`0` 成功；`1` 一般错误/越界/损坏；`2` 校验失败/预览冲突；`3` 未确认；`4` 收据失效；`5` 清单或源摘要漂移；`6` 基线/偏好 SHA/账本冲突。

## 5. 附录：高级与维护命令（写盘默认 `--dry-run` 须加 `--apply`）
- `doctor [--smoke]`：环境与离线资源自检；`setup-renderer [--apply]`：Wheel 安装后将 `playwright-core` 安装至用户级受信任缓存；
- `prepare-basemaps <trip> [--strict]`：拉底图并补丁回写 `trip.json`；
- `export-extras <trip> [--formats ics,kml,xlsx] [--include-spend-summary] [--private-ledger-detail]`：导 `.ics`/`.kml`（~10KB Organic Maps 分目录标点包）/`.xlsx`；
- `migrate-ids <trip> [--apply]`：幂等固化 `trip_id`/稳定 ID/`data_revision`/`legacy_trip_ids`；
- `import-booking <trip> (--file|--gmail-payload) [--record-payment] [--expected-*] [--apply]`：确认单 3 层去重回填（到店付记 0）；
- `watch <trip> (--add-flight|--add-hotel|--run|--list|--schedule-hint) [--apply]`：同条件 `live_quote` 盯盘（仅写 `quotes.json`）；
- `sync-calendar <trip> [--calendar-id] [--account] [--fallback-ics] [--apply]`：可选日历同步（仅事件级 404/410 重建，优先 `.ics`）；
- `merge-ledger <trip> <draft.json> [--operation-id] [--apply]`：手机账本按 `event_id` 合并至 `private/ledger.json`；`ledger <trip> [--summary]`：只读看账本；
- `advise-route <trip> [--day] [--scenario late|rain|queue|optimize] [--delay-min] [--brief]`：全场景现场应变（只读）；
- `flight-status <trip> (--flight <id> ... [--apply] | --list)`：航班快照与官方直链；
- `intake <raw_file> --trip-dir <dir> [--apply]`：粗攻略转 `intake_draft.json`（禁读 `private/`，不覆 `trip.json`）；
- `city-cards (--query <city> | --archive <trip> [--apply])`：城市情报卡查询/归档（`library/city_cards/`，90 天复核）；
- `archive <trip> [--cards] [--recap] [--checkins] [--propose-prefs] [--apply-prefs <IDS> --expected-prefs-sha <SHA>] [--apply]`：归档与受控偏好反哺（仅改根 `preferences.md`）；
- `cache-prune <trip> [--keep-builds 2] [--prune-basemaps] [--apply]`：受控清理 `.render-cache/` 过期缓存及无主历史底图（保留当前清单+近 N 版与被引底图，不删链接）。
