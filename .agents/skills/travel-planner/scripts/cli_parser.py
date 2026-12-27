"""Argparse subcommand builder, UTF-8 stdio setup, and workspace-relative CLI path resolution."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
from typing import Any

from boundary import RAW_PROJECT_ROOT, is_within, real_path
from cli_layout import _ADVISE_SCENARIOS, _cli_attr


class _TripPathAction(argparse.Action):
    """Store trip path as ``Path`` while preserving the raw argv string for shorthand resolution."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: Any, option_string: str | None = None) -> None:
        raw = str(values)
        setattr(namespace, self.dest, Path(raw))
        setattr(namespace, f"_raw_{self.dest}", raw)



def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="travel_cli", description="Travel workspace workflow CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="环境自检（uv依赖/Playwright/浏览器/边界根）")
    p_doc.add_argument("--smoke", action="store_true", help="真正启动无头 Chromium 做一次端到端渲染冒烟测试")

    p_sr = sub.add_parser("setup-renderer", help="将 playwright-core 安装到用户级受信任缓存目录（Wheel 独立安装后启用 PDF/PNG/verify，默认预览）")
    p_sr.add_argument("--dry-run", action="store_true", help="仅预览安装目标路径与命令（默认行为）")
    p_sr.add_argument("--apply", action="store_true", help="执行 npm install 将 playwright-core 安装至用户级缓存目录")

    p_init = sub.add_parser("init", help="创建可立即校验的 trips/<slug>/trip.json 起步骨架（默认预览，加 --apply 落盘）")
    p_init.add_argument("slug", help="新行程目录名（如 2026-10-京都，支持 Unicode）")
    p_init.add_argument("--template", choices=["minimal", "standard"], default="minimal", help="minimal=1天2站极简骨架 / standard=含备选站与选餐骨架")
    p_init.add_argument("--interactive", action="store_true", help="交互式问答引导填写目的地、语言、天数与输出布局")
    p_init.add_argument("--lang", choices=["en", "zh"], default="zh", help="行程语言（en / zh）")
    p_init.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（zh=中文目录 / portable=ASCII 英文目录）")
    p_init.add_argument("--region", choices=["overseas", "mainland"], default="overseas", help="导航分流区域（overseas=Google/Apple / mainland=高德/Apple）")
    p_init.add_argument("--title", default="", help="行程标题")
    p_init.add_argument("--destination", default="", help="目的地名称")
    p_init.add_argument("--days", type=int, default=None, help="行程天数（默认 minimal=1 / standard=3）")
    p_init.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_init.add_argument("--apply", action="store_true", help="确认创建 trips/<slug>/trip.json（绝不覆盖已有文件）")
    p_init.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_init.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_st = sub.add_parser("status", help="只读检查行程工作流状态（validate / draft / final / verify 及下一步建议）")
    p_st.add_argument("trip", action=_TripPathAction)
    p_st.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_st.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ins = sub.add_parser("inspect", help="低 token 只读切片查看行程（--summary / --day / --stop / --pending）")
    p_ins.add_argument("trip", action=_TripPathAction)
    ins_grp = p_ins.add_mutually_exclusive_group()
    ins_grp.add_argument("--summary", action="store_true", help="查看行程与每日概览（默认）")
    ins_grp.add_argument("--day", default=None, help="按 day_id（d1）、序号（1）或日期（YYYY-MM-DD）切片查看单日")
    ins_grp.add_argument("--stop", default=None, help="按 stop_id 或站名切片查看单站详情与策略")
    ins_grp.add_argument("--pending", action="store_true", help="查看待确认预约、待确认住宿、待核假设与缺失坐标")
    p_ins.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_ins.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_srv = sub.add_parser("serve", help="严格只读单文件 HTTP 服务，仅传输定稿 HTML 便于手机 Safari/Chrome 保存离线手册")
    p_srv.add_argument("trip", action=_TripPathAction)
    p_srv.add_argument("--html", type=Path, default=None, help="可选：显式指定定稿 HTML 路径")
    p_srv.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1；手机同 Wi-Fi 传输可设 0.0.0.0）")
    p_srv.add_argument("--port", type=int, default=0, help="监听端口（默认 0 自动分配可用端口）")
    p_srv.add_argument("--timeout", type=float, default=0, help="可选：自动停止秒数（0 表示持续运行至 Ctrl+C）")
    p_srv.add_argument("--once", action="store_true", help="服务一次完整 GET 下载后自动退出")
    p_srv.add_argument("--download", action="store_true", help="以 Content-Disposition: attachment 触发手机/浏览器直接下载保存 HTML 文件")
    srv_qr_grp = p_srv.add_mutually_exclusive_group()
    srv_qr_grp.add_argument("--qr", action="store_true", help="向 stderr 打印终端二维码（LAN 模式下交互终端默认自动开启）")
    srv_qr_grp.add_argument("--no-qr", action="store_true", help="禁用终端二维码打印")
    p_srv.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_val = sub.add_parser("validate", help="机械校验 trip.json（ERROR阻断 / WARN提示）")
    p_val.add_argument("trip", action=_TripPathAction)
    p_val.add_argument("--json", action="store_true")
    p_val.add_argument("--strict-schema", action="store_true", help="额外按 templates/trip.schema.json（Draft 2020-12）执行严格 Schema 校验")
    p_val.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_bm = sub.add_parser("prepare-basemaps", help="下载并渲染 OpenFreeMap 静音编辑风街区底图")
    p_bm.add_argument("trip", action=_TripPathAction)
    p_bm.add_argument("--strict", action="store_true", help="离线时直接报错而非降级")
    p_bm.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_dr = sub.add_parser("draft", help="生成 V1 初稿三件套（方案PDF + 总路线图PNG + 互动地图HTML）并写审阅收据")
    p_dr.add_argument("trip", action=_TripPathAction)
    p_dr.add_argument("--out", type=Path)
    p_dr.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_dr.add_argument("--html-only", action="store_true", help="纯 Python 零浏览器初稿：输出 proposal.html + interactive-map.html 并写 html-only 确认收据（可直接配合 final --confirmed --html-only）")
    p_dr.add_argument("--no-markdown", action="store_true")
    p_dr.add_argument("--no-basemaps", action="store_true", help="跳过自动拉取 OpenFreeMap 街区底图")
    p_dr.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fn = sub.add_parser("final", help="验证确认门禁后生成 Final 全套离线杂志与小红书每日图")
    p_fn.add_argument("trip", action=_TripPathAction)
    p_fn.add_argument("--confirmed", action="store_true", help="旅行者已审阅 V1 并明确确认")
    p_fn.add_argument("--decision", default="", help="记录确认摘要")
    p_fn.add_argument("--option", default="", help="记录选中的 V1 备选方案")
    p_fn.add_argument("--art-tier", choices=["fast", "curated", "deluxe"], default=None)
    p_fn.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_fn.add_argument("--html-only", action="store_true", help="纯 Python 快速定稿：仅输出单文件离线 HTML（内置 SVG 路线图，零 Node/Playwright/Chrome 依赖）")
    p_fn.add_argument("--embed-posters", choices=["both", "map-only", "svg-only"], default="both", help="单文件 HTML 内嵌手绘海报策略：both=默认同时内嵌纯地图+完整长图 / map-only=仅嵌纯地图，瘦身约 30%–45%，视海报数量而定 / svg-only=仅用轻量化SVG（独立PNG海报仍保留在目录）")
    p_fn.add_argument("--media-quality", choices=["original", "balanced", "compact"], default="original", help="单文件 HTML 内嵌图片画质分级：original=默认原高清 / balanced=同尺寸轻压缩（-15%）/ compact=紧凑缩放并同步缩放热区（-32%）")
    p_fn.add_argument("--out", type=Path)
    p_fn.add_argument("--no-cache", action="store_true")
    p_fn.add_argument("--with-bookings-pdf", action="store_true", help="按需额外导出独立《提前预约与购买清单.pdf》（默认关闭，HTML 内已自带预约清单与打印样式）")
    p_fn.add_argument("--with-exec-cards", action="store_true", help="按需额外生成 1080×1920 手机版执行图（默认关闭）")
    p_fn.add_argument("--with-kml", action="store_true", help="按需顺手导出 Organic Maps .kml 离线标点包至 扩展导出/")
    p_fn.add_argument("--prune-cache", action="store_true", help="定稿后自动按 keep_builds=2 清理 .render-cache 过期 PNG（保留当前清单与近 2 版）")
    p_fn.add_argument("--no-markdown", action="store_true")
    p_fn.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_vf = sub.add_parser(
        "verify",
        help="断网多视口（360/390/412/1440px）自动验收定稿 行程总规划.html",
        description="断网多视口（360/390/412/1440px）自动验收定稿 行程总规划.html",
    )
    p_vf.add_argument("trip", action=_TripPathAction)
    p_vf.add_argument("--html", type=Path, help="可选：覆盖待验收 HTML 路径（默认按构建清单或 output_layout 自动定位）")
    p_vf.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ex = sub.add_parser("export-extras", help="按需导出 .ics 日历 / .kml 离线地图 / .xlsx 预算表")
    p_ex.add_argument("trip", action=_TripPathAction)
    p_ex.add_argument("--formats", default="ics,kml,xlsx")
    p_ex.add_argument("--layout", choices=["zh", "portable"], default=None, help="输出目录布局（默认取 trip.json output_layout 或 zh）")
    p_ex.add_argument("--out", type=Path)
    p_ex.add_argument("--include-spend-summary", action="store_true", help="显式将 private/ledger.json 聚合净支出汇总写入公开 XLSX（默认严格不引入私密账本数据）")
    p_ex.add_argument("--private-ledger-detail", action="store_true", help="可选：额外向当前行程 private/ 输出含个人实付明细页的私密 XLSX")
    p_ex.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_cp = sub.add_parser("cache-prune", help="v5.0.1 受控清理 .render-cache 过期 PNG（默认预览，保留当前清单与最近 N 版）")
    p_cp.add_argument("trip", action=_TripPathAction)
    p_cp.add_argument("--keep-builds", type=int, default=2, help="保留最近构建版本数（默认 2，含当前构建清单）")
    p_cp.add_argument("--prune-basemaps", action="store_true", help="同步扫描并清理 assets/basemaps/ 中未被 trip.json 引用的历史孤儿底图")
    p_cp.add_argument("--dry-run", action="store_true", help="仅预览可清理文件，不删除（默认行为）")
    p_cp.add_argument("--apply", action="store_true", help="确认清理过期缓存 PNG（绝不删当前清单或符号链接）")
    p_cp.add_argument("--brief", action="store_true", help="输出紧凑 JSON")
    p_cp.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_mg = sub.add_parser("migrate-ids", help="一次性幂等固化 trip_id / 稳定实体 ID / data_revision / legacy_key_map（默认仅预览）")
    p_mg.add_argument("trip", action=_TripPathAction)
    p_mg.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_mg.add_argument("--apply", action="store_true", help="在 .trip.lock 下补丁式原子写回原始 JSON")
    p_mg.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_of = sub.add_parser("offers", help="极限背包客独立比价：机票（默认免托运）与青旅/胶囊/平价住宿（低价优先）分开评估")
    p_of.add_argument("trip", action=_TripPathAction)
    p_of.add_argument("--mode", choices=["flight", "hotel"], default=None, help="flight=机票 / hotel=住宿（二者永不捆绑）")
    p_of.add_argument("--add-json", default=None, help="新增报价：行程目录内 JSON 文件或内联 JSON（对象/数组/含 flights、hotels 数组）")
    p_of.add_argument("--select", default=None, metavar="OBS_ID", help="冻结所选 observation_id（需配合 --mode）")
    p_of.add_argument("--links", action="store_true", help="生成官方公开比价直链（link_only，不写价格历史）")
    p_of.add_argument("--live-fli", action="store_true", help="可选免 Key fli 实时查价（缺包/离线自动降级为直链）")
    p_of.add_argument("--summary", action="store_true", help="输出排序结果与 Top-3 差异化推荐")
    p_of.add_argument("--include-checked-bag", action="store_true", help="机票总价计入托运行李费（默认不计，极限背包客免托运）")
    p_of.add_argument("--origin", default="")
    p_of.add_argument("--destination", default="")
    p_of.add_argument("--depart", default="", help="出发日期 YYYY-MM-DD")
    p_of.add_argument("--return", dest="return_date", default="", help="返程日期 YYYY-MM-DD")
    p_of.add_argument("--checkin", default="")
    p_of.add_argument("--checkout", default="")
    p_of.add_argument("--guests", type=int, default=1)
    p_of.add_argument("--currency", default="CNY")
    p_of.add_argument("--filter-currency", default=None, help="可选：将排序与最低总价评选筛选到单一币种（如 JPY / USD / CNY）")
    p_of.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v4.0 solo backpacker: vouchers, price watch, recheck, calendar, personal ledger ----
    p_ib = sub.add_parser("import-booking", help="v4.0 确认单回填：private/ 内 EML/PDF/PKPass 或选定 Gmail 载荷解析去重（默认仅预览）")
    p_ib.add_argument("trip", action=_TripPathAction)
    src_grp = p_ib.add_mutually_exclusive_group(required=True)
    src_grp.add_argument("--file", default=None, help="当前行程 private/ 内的确认单文件（.eml/.pdf/.pkpass/.txt）")
    src_grp.add_argument("--gmail-payload", default=None, help="当前行程 private/ 内已选定的 Gmail 导出 JSON 载荷")
    p_ib.add_argument("--dry-run", action="store_true", help="仅脱敏预览不写盘（默认行为）")
    p_ib.add_argument("--apply", action="store_true", help="在单一 .trip.lock 事务内回填 trip.json 非敏感决策字段 + private/vouchers_index.json + 实付账本")
    p_ib.add_argument("--expected-base-revision", type=int, default=None, help="可选：绑定预览返回的 base_data_revision，trip.json 已变则阻断（退出码 6）")
    p_ib.add_argument("--expected-trip-sha", default=None, help="可选：绑定预览返回的 trip_sha256，trip.json 已变则阻断（退出码 6）")
    p_ib.add_argument("--expected-source-sha", default=None, help="可选：绑定预览返回的 source_sha256，确认单原文件已变则阻断（退出码 6）")
    p_ib.add_argument("--record-payment", action="store_true", help="显式声明已实付结算（仅限已确认预订；到店付默认记 0，仅在本人结清后显式启用；纯询价单无效）")
    p_ib.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_wt = sub.add_parser("watch", help="v4.0 同条件 live_quote 定时扫价（仅写 quotes.json，告警去重、到期停机）")
    p_wt.add_argument("trip", action=_TripPathAction)
    p_wt.add_argument("--add-flight", action="store_true", help="新增机票降价监控（需 --origin/--destination/--depart）")
    p_wt.add_argument("--add-hotel", action="store_true", help="新增住宿降价监控（需 --destination/--checkin/--checkout + --adapter）")
    p_wt.add_argument("--list", action="store_true", help="列出全部监控")
    p_wt.add_argument("--run", action="store_true", help="执行一次扫价（配合 /schedule 定时）")
    p_wt.add_argument("--schedule-hint", action="store_true", help="输出可直接粘贴的 /schedule 定时口令")
    p_wt.add_argument("--target-price", type=float, default=None)
    p_wt.add_argument("--drop-pct", type=float, default=None, help="较首次观测基准价下降百分比告警")
    p_wt.add_argument("--currency", default="CNY")
    p_wt.add_argument("--expires-on", default="", help="监控截止日 YYYY-MM-DD（或出行日已过自动停机）")
    p_wt.add_argument("--label", default="")
    p_wt.add_argument("--timezone", default="Asia/Shanghai")
    p_wt.add_argument("--adapter", default="", help="live_quote 适配器（机票默认 fli）")
    p_wt.add_argument("--origin", default="")
    p_wt.add_argument("--destination", default="")
    p_wt.add_argument("--depart", default="")
    p_wt.add_argument("--return", dest="return_date", default="")
    p_wt.add_argument("--checkin", default="")
    p_wt.add_argument("--checkout", default="")
    p_wt.add_argument("--cron", default="", help="自定义 /schedule cron（默认每 6 小时错峰）")
    p_wt.add_argument("--force", action="store_true", help="忽略失败退避窗口立即扫价")
    p_wt.add_argument("--offline", action="store_true", help="离线运行：不联网、不记录任何价格点")
    p_wt.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_wt.add_argument("--apply", action="store_true", help="确认写入 quotes.json（--add-* / --run 需带此项才落盘）")
    p_wt.add_argument("--fixture", default="", help=argparse.SUPPRESS)
    p_wt.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_rc = sub.add_parser("recheck", help="v4.0/v5.0.1 行前复检：Open-Meteo 天气 + 过期假设 + 航班晚点连锁（只读 trip.json，默认不写天气缓存）")
    p_rc.add_argument("trip", action=_TripPathAction)
    p_rc.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-7")
    p_rc.add_argument("--flight-delay", action="append", default=[], metavar="SPEC", help="航班晚点，如 NH967=+90 / flt_01=+1h30m（可重复）")
    p_rc.add_argument("--offline", action="store_true", help="不联网：天气改用 .review/recheck-cache.json 缓存并标注 stale")
    p_rc.add_argument("--write-cache", action="store_true", help="显式将联网天气快照写入 .review/recheck-cache.json（默认不写盘）")
    p_rc.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 AI 上下文 token）")
    p_rc.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_rc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_sc = sub.add_parser("sync-calendar", help="v4.0 抢票/取消死线按逻辑键幂等同步 Google 日历（默认仅预览，离线退 .ics）")
    p_sc.add_argument("trip", action=_TripPathAction)
    p_sc.add_argument("--dry-run", action="store_true", help="仅预览（默认行为）")
    p_sc.add_argument("--apply", action="store_true", help="写入 Google 日历（gcalendar 不可用时自动输出 .ics）")
    p_sc.add_argument("--calendar-id", default="primary")
    p_sc.add_argument("--account", default="", help="可选 gcalendar 账号（AGY_ACCOUNT）")
    p_sc.add_argument("--fallback-ics", action="store_true", help="不连 Google，直接导出 扩展导出/<slug>-calendar-sync.ics")
    p_sc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ml = sub.add_parser("merge-ledger", help="v4.0 手机端个人实付草稿按 event_id 幂等合并至 private/ledger.json（默认仅预览）")
    p_ml.add_argument("trip", action=_TripPathAction)
    p_ml.add_argument("draft", help="手机导出的 solo-ledger-draft.json（行程目录或 private/ 内）")
    p_ml.add_argument("--dry-run", action="store_true", help="仅预览（默认行为）")
    p_ml.add_argument("--apply", action="store_true", help="在 .trip.lock + private/.ops 日志下原子追加")
    p_ml.add_argument("--operation-id", default="", help="可选：绑定预览输出的 operation_id，账本已变则拒绝")
    p_ml.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_lg = sub.add_parser("ledger", help="v4.0 查看个人单人账本（预算 vs 实付/退款/净支出）")
    p_lg.add_argument("trip", action=_TripPathAction)
    p_lg.add_argument("--summary", action="store_true", help="仅输出汇总（不列事件明细）")
    p_lg.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v4.5 solo backpacker: on-trip advice, flight snapshot, intake, city cards, archive ----
    p_ar = sub.add_parser("advise-route", help="v4.5 现场应变（起晚/下雨/排队）与受约束同片区路线微调（只读 trip.json）")
    p_ar.add_argument("trip", action=_TripPathAction)
    p_ar.add_argument("--day", default=None, help="目标日程（day_id 如 d1、序号 1 或日期 YYYY-MM-DD；默认第 1 天）")
    p_ar.add_argument("--scenario", choices=list(_ADVISE_SCENARIOS), default="late", help="场景：late / rain / queue / optimize")
    p_ar.add_argument("--delay-min", type=int, default=45, help="延误/压缩分钟数（默认 45）")
    p_ar.add_argument("--from-stop", default=None, help="当前所在或起始评估站点 stop_id")
    p_ar.add_argument("--blocked-stop", default=None, help="遇阻/排长队站点 stop_id")
    p_ar.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 50%–71% token）")
    p_ar.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fs = sub.add_parser("flight-status", help="v4.5/v5.0 航班动态快照（默认预览；--apply 写 .review/flight-status.json + 官方直链 + 晚点连锁重算）")
    p_fs.add_argument("trip", action=_TripPathAction)
    fs_mode = p_fs.add_mutually_exclusive_group()
    fs_mode.add_argument("--flight", default=None, help="要记录快照的航班 flight_id 或航班号（如 NH968）")
    fs_mode.add_argument("--list", action="store_true", help="只读查看已保存的航班快照与官方直链")
    p_fs.add_argument("--estimated-arr", default=None, help="预计到达时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fs.add_argument("--estimated-dep", default=None, help="预计起飞时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fs.add_argument("--delay-min", type=int, default=None, help="手动延误分钟数（正数晚点、0=准点、负数提前）")
    p_fs.add_argument("--terminal", default=None, help="变更后的航站楼")
    p_fs.add_argument("--gate", default=None, help="登机口")
    p_fs.add_argument("--status", default=None, help="航班状态（如 delayed / on_time / boarding）")
    p_fs.add_argument("--source", default="manual", help="快照来源（默认 manual）")
    p_fs.add_argument("--offline", action="store_true", help="连锁重算时不联网拉取天气")
    p_fs.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_fs.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-1")
    p_fs.add_argument("--dry-run", action="store_true", help="仅预览合并后快照与晚点连锁，不写盘（默认行为）")
    p_fs.add_argument("--apply", action="store_true", help="确认写入 .review/flight-status.json")
    p_fs.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_in = sub.add_parser("intake", help="v4.5/v5.0 攻略/备忘录导入草案（默认预览；--apply 写 intake_draft.json，绝不覆盖 trip.json）")
    p_in.add_argument("raw_file", type=Path, help="原始攻略文件（.txt / .md / .docx；严禁读取 private/）")
    p_in.add_argument("--trip-dir", type=Path, required=True, help="目标行程目录（如 trips/2026-10-kansai）")
    p_in.add_argument("--title", default="", help="可选：覆盖草案标题")
    p_in.add_argument("--destination", default="", help="可选：覆盖目的地名称")
    p_in.add_argument("--dry-run", action="store_true", help="仅预览解析统计不写盘（默认行为）")
    p_in.add_argument("--apply", action="store_true", help="确认写入 intake_draft.json")
    p_in.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_cc = sub.add_parser("city-cards", help="v4.5/v5.0 个人城市情报卡归档（默认预览）与查询（library/city_cards/，超 90 天自动标需复核）")
    cc_mode = p_cc.add_mutually_exclusive_group(required=True)
    cc_mode.add_argument("--query", default=None, metavar="CITY", help="按城市名/slug 查询已归档情报卡")
    cc_mode.add_argument("--archive", action=_TripPathAction, default=None, metavar="TRIP", help="从指定 trip.json 幂等归档城市情报卡（默认预览，加 --apply 落盘）")
    p_cc.add_argument("--category", default=None, help="可选分类过滤：stay / meal / poi")
    p_cc.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）评估 90 天新鲜度与 valid_until")
    p_cc.add_argument("--stale-days", type=int, default=90, help="过期复核阈值天数（默认 90）")
    p_cc.add_argument("--visited-date", default="", help="归档时记录实际到访日期（YYYY-MM-DD）")
    p_cc.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_cc.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_cc.add_argument("--apply", action="store_true", help="确认写入 library/city_cards/")
    p_cc.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_ac = sub.add_parser("archive", help="v4.5/v5.0 个人旅行档案馆（默认预览；仅允许写工作区根 preferences.md）")
    p_ac.add_argument("trip", action=_TripPathAction)
    p_ac.add_argument("--cards", action="store_true", help="归档城市情报卡至 library/city_cards/")
    p_ac.add_argument("--recap", action="store_true", help="生成旅后复盘并幂等归档航段/实付/足迹/recap.md 与城市卡")
    p_ac.add_argument("--checkins", default=None, help="可选：手机端导出的打卡记录 JSON（行程目录内）")
    p_ac.add_argument("--visited-date", default="", help="可选：标记实际到访日期（YYYY-MM-DD）")
    p_ac.add_argument("--propose-prefs", action="store_true", help="只读生成 preferences.md 候选更新与基线 SHA-256（绝不写盘）")
    p_ac.add_argument("--apply-prefs", default=None, metavar="IDS", help="应用选中的提案 ID（如 P-<sha12>；必须配合 --expected-prefs-sha 与 --apply）")
    p_ac.add_argument("--expected-prefs-sha", default="", metavar="SHA", help="与 --apply-prefs 配套的 preferences.md 基线 SHA-256（不匹配返回退出码 6）")
    p_ac.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_ac.add_argument("--dry-run", action="store_true", help="仅预览不写盘（默认行为）")
    p_ac.add_argument("--apply", action="store_true", help="确认写入 library/、recap.md 或工作区根 preferences.md")
    p_ac.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    # ---- v5.0 everyday shortcuts (thin wrappers over existing services) ----
    p_late = sub.add_parser("late", help="v5.0 快捷动作「我晚了」：薄封装 advise-route --scenario late（只读）")
    p_late.add_argument("trip", action=_TripPathAction)
    p_late.add_argument("--delay-min", type=int, default=45, help="延误分钟数（默认 45）")
    p_late.add_argument("--day", default=None, help="目标日程（默认自动匹配今日，未命中则第 1 天）")
    p_late.add_argument("--from-stop", default=None, help="当前所在或起始评估站点 stop_id")
    p_late.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON（省 50%–71% token）")
    p_late.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_fd = sub.add_parser("flight-delay", help="v5.0 快捷动作「这班机晚了」：薄封装 flight-status + recheck（默认预览，加 --apply 写快照）")
    p_fd.add_argument("trip", action=_TripPathAction)
    p_fd.add_argument("flight", help="航班 flight_id 或航班号（同号跨日可写 MU523@YYYY-MM-DD）")
    p_fd.add_argument("--eta", default=None, help="新的预计到达时刻（YYYY-MM-DD HH:MM、HH:MM+1d 或无歧义 HH:MM）")
    p_fd.add_argument("--estimated-dep", default=None, help="可选：新的预计起飞时刻")
    p_fd.add_argument("--delay-min", type=int, default=None, help="可选：直接指定延误分钟数（0=恢复准点）")
    p_fd.add_argument("--terminal", default=None, help="变更后的航站楼")
    p_fd.add_argument("--gate", default=None, help="变更后的登机口")
    p_fd.add_argument("--status", default=None, help="航班状态（如 delayed / on_time）")
    p_fd.add_argument("--source", default="manual", help="快照来源（默认 manual）")
    p_fd.add_argument("--offline", action="store_true", help="连锁重算时不联网拉取天气")
    p_fd.add_argument("--as-of", default="", help="按指定日期（YYYY-MM-DD）模拟复检")
    p_fd.add_argument("--window", choices=["T-7", "T-3", "T-1"], default="T-1")
    p_fd.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON")
    p_fd.add_argument("--dry-run", action="store_true", help="仅预览晚点连锁，不写快照（默认行为）")
    p_fd.add_argument("--apply", action="store_true", help="确认写入 .review/flight-status.json")
    p_fd.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)

    p_hm = sub.add_parser("home", help="v5.0 快捷动作「我回来了」：消费手机导出的旅途回家包 JSON（默认预览，加 --apply 幂等入库）")
    p_hm.add_argument("trip", action=_TripPathAction)
    p_hm.add_argument("pack", help="手机离线手册导出的 trip-pack/v1 JSON（行程目录或 private/ 内）")
    p_hm.add_argument("--library-dir", type=Path, default=None, help="可选：覆盖个人档案馆目录（默认 library/）")
    p_hm.add_argument("--brief", action="store_true", help="输出精简紧凑 JSON")
    p_hm.add_argument("--dry-run", action="store_true", help="仅预览账本/打卡/归档变更，不写盘（默认行为）")
    p_hm.add_argument("--apply", action="store_true", help="确认按 .trip.lock -> .archive.lock 事务幂等入库")
    p_hm.add_argument("--allow-cache", action="store_true", help=argparse.SUPPRESS)
    return p


def _ensure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _resolve_trip_shorthand(
    val: Any,
    raw_str: str | None,
    *,
    eff_raw_root: Path,
    explicit_home: bool,
) -> Any:
    """Relaxed trip selector: keep existing files unchanged; resolve dir/trip.json or bare trips/<name>/trip.json.

    Uses the original raw CLI spelling (``_raw_trip`` / ``_raw_archive``) so explicit paths like
    ``./foo`` or ``foo/`` never silently fall back to ``trips/foo/trip.json``. Leaves non-matching
    values untouched so ``boundary.assert_trip_file`` keeps its exact boundary checks and errors.
    """
    if val is None or isinstance(val, bool) or not isinstance(val, (Path, str)) or val == "":
        return val
    is_path = isinstance(val, Path)
    raw = str(raw_str) if raw_str is not None else str(val)
    p = val if is_path else Path(val)

    def _wrap(res: Path) -> Any:
        return res if is_path else str(res)

    # 1. Existing file (direct or workspace-anchored) always wins untouched.
    if p.is_absolute():
        if p.is_file():
            return val
        if p.is_dir() and (p / "trip.json").is_file():
            return _wrap(p / "trip.json")
        return val

    ws_cand = eff_raw_root / p
    if explicit_home:
        if ws_cand.is_file():
            return _wrap(ws_cand)
        if ws_cand.is_dir() and (ws_cand / "trip.json").is_file():
            return _wrap(ws_cand / "trip.json")
    else:
        if p.is_file():
            return val
        if ws_cand.is_file():
            return _wrap(ws_cand)
        if p.is_dir() and (p / "trip.json").is_file():
            return _wrap(p / "trip.json")
        if ws_cand.is_dir() and (ws_cand / "trip.json").is_file():
            return _wrap(ws_cand / "trip.json")

    # 2. Genuinely bare trip name (no separators, no leading '.', no drive/colon): try trips/<name>/trip.json.
    if raw and "/" not in raw and "\\" not in raw and not raw.startswith(".") and ":" not in raw:
        trip_cand = eff_raw_root / "trips" / raw / "trip.json"
        if trip_cand.is_file():
            return _wrap(trip_cand)

    # 3. No match: preserve existing anchoring behaviour so boundary.assert_trip_file reports unchanged errors.
    if explicit_home:
        return _wrap(ws_cand)
    return val


def _resolve_workspace_path_args(args: argparse.Namespace) -> None:
    """Anchor workspace-relative CLI path arguments to RAW_PROJECT_ROOT when POCKETTRIP_HOME / --workspace is active."""
    explicit_home = bool(os.environ.get("POCKETTRIP_HOME", "").strip())
    eff_raw_root = _cli_attr("RAW_PROJECT_ROOT", RAW_PROJECT_ROOT)
    eff_real_path = _cli_attr("real_path", real_path)
    eff_is_within = _cli_attr("is_within", is_within)

    def _resolve_one(val: Any, *, require_existing: bool = False, trip_base: Path | None = None) -> Any:
        if val is None or isinstance(val, bool) or not isinstance(val, (Path, str)) or val == "":
            return val
        if isinstance(val, str) and val.lstrip().startswith(("{", "[")):
            return val
        is_path = isinstance(val, Path)
        p = val if is_path else Path(val)
        if p.is_absolute():
            return val
        ws_cand = eff_raw_root / p
        if explicit_home:
            if not require_existing or ws_cand.exists():
                return ws_cand if is_path else str(ws_cand)
            if trip_base is not None:
                trip_cand = trip_base / p
                try:
                    if eff_is_within(eff_real_path(trip_cand), eff_real_path(eff_raw_root)) and trip_cand.exists():
                        return trip_cand if is_path else str(trip_cand)
                except Exception:
                    pass
            # Always anchor inside the explicit workspace (NEVER fall back to an unrelated process CWD!)
            return ws_cand if is_path else str(ws_cand)
        if not p.exists() and ws_cand.exists():
            return ws_cand if is_path else str(ws_cand)
        return val

    for attr in ("trip", "archive"):
        if hasattr(args, attr):
            raw_val = getattr(args, f"_raw_{attr}", None)
            setattr(
                args,
                attr,
                _resolve_trip_shorthand(
                    getattr(args, attr),
                    raw_val,
                    eff_raw_root=eff_raw_root,
                    explicit_home=explicit_home,
                ),
            )

    for attr in ("out", "html", "library_dir", "trip_dir"):
        if hasattr(args, attr):
            setattr(args, attr, _resolve_one(getattr(args, attr), require_existing=False))

    trip_base: Path | None = None
    for t_attr in ("trip_dir", "trip"):
        t_val = getattr(args, t_attr, None)
        if isinstance(t_val, (Path, str)) and str(t_val).strip():
            tp = Path(t_val)
            trip_base = tp.parent if tp.suffix.lower() == ".json" else tp
            break

    for attr in ("raw_file", "pack", "draft", "file", "gmail_payload", "checkins", "add_json", "fixture"):
        if hasattr(args, attr):
            setattr(args, attr, _resolve_one(getattr(args, attr), require_existing=True, trip_base=trip_base))
