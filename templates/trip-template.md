# YYYY-MM 目的地名称 旅行规划（路书结构参考）

> 正式行程以 `trips/<slug>/trip.json` 为唯一事实源（Schema 见 `templates/trip.schema.json`）；本文档仅作规划要素速查清单，所有 HTML/PDF/PNG 与 `itinerary.md` 均由 `trip.json` 单向派生。

## 1. 行程概览
- **时间**：YYYY-MM-DD 至 YYYY-MM-DD（共 X 天 X 晚）
- **出发/返回城市**：
- **同行人数**：
- **核心主题与节奏**：（默认极致背包客满配 + 非必去分级标注，零回头路闭环）
- **预算口径与目标**：（注明币种及「人均 / 总计」，例如：CNY 人均 3,000–4,500）
- **信息核实基准日**：YYYY-MM-DD（开放时间、闭馆日、预约放票窗与核心交通务必标明官方来源与核实日）

## 2. 总体路线串联与住宿锚点
- **路线走向**：`片区A -> 片区B -> 片区C -> 返程`
- **逐晚住宿 (`stays[]`)**：酒店名 + 当地官方名对照（`local`）+ 交通出口 + 订单状态（已订 / 待订）

## 3. 每日详细行程（`days[]`）
### Day 1（日期 · `tab_label` 5–7 字短名）：主题
- **核心定位与节奏要点 (`summary`)**：分点换行书写，严禁大坨文字墙
- **顺路站点 (`stops[]`)**：
  - 每站含 `stop_id`、≤ 12 字短名 `name`、看点副标题 `subtitle`、当地双语对照 `local`、起止时刻 `start/end`、WGS-84 坐标 `lat/lon`、`action`、下一程 `leg`
  - 可按体力/天气跳过的站点标 `optional: "跳站条件与省时收益"`
- **每餐多选推荐 (`meals[]`)**：
  - 早/午/晚每餐配 **2–4 家候选餐厅**（含 `local` 当地店招、`specialty`、`price`、`hours`、`pay`、`note`），配 `before_stop` / `after_stop` 锚点融入时间轴（HTML 支持点击「就吃这家」单选自动隐藏其余候选）
- **最晚离开倒推 (`route_legs[]`)**：赶预约/末班车/起飞节点写明 `arrive_by`、`duration_min`、`buffer_min`、`basis`
- **弹性开关与备选路线 (`alternatives[]`)**：写清触发条件 `when`、替代区间 `replace`、箭链路线 `route` 与逐节点 `timeline[]`

## 4. 离境回国好物与实拍包装图鉴（`shopping[]` + `shopping_meta`）
- **退税与轻装策略 (`shopping_meta`)**：`tax_free_tip` + `carry_tip`
- **按品类/片区分组单品**：
  - 每件填写 `name`、`local`（当地包装名）、`category`、`tag`、`price`、`buy_at`、`airport_duty_free`、`take_home`、`clerk_note`（一眼认货特征）、`note`
  - 重点单品配官方真实包装图压缩为 WebP 放入 `assets/shopping/<slug>.webp` 并填入 `image`（驱动末日收官货架、「带回国」图鉴与全屏「指图问店员」灯箱）

## 5. 提前预约（`bookings[]`）、必带行李（`packing[]`）、倒计时（`checklist[]`）与预算（`budget`）
> 严禁在 `trip.json` 或任何可转发成品中粘贴真实证件号或完整订单号；原始确认单统一存入 `trips/<slug>/private/`。

- **提前预约**：区分 `必须提前 / 建议提前 / 当天办理 / 待核实`，通过 `stop.booking_ids[]` 双向关联，附官方链接与核实日
- **分类必带行李与行前倒计时**：区分 `P0`（必带/必办）与 `P1`，在离线 HTML「行前」页签本地勾选追踪
- **官方核实来源 (`sources[]`)** 与 **显式假设 (`assumptions[]`)**：标明核实日与兜底 B 方案
