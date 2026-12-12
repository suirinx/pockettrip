"""Safe rough-guide intake parser for Travel Workflow v4.5 (solo edition).

Parses `.txt`, `.md`, or `.docx` rough travel notes into `trips/<slug>/intake_draft.json`:
- Uses stdlib `zipfile` + `xml.etree.ElementTree` for `.docx` with strict zip-bomb caps:
  max 200 archive entries, max 15 MiB uncompressed size (both header sum and streaming read),
  rejecting `..` path traversal, absolute entry paths, and XML DOCTYPE/ENTITY declarations.
- Marks EVERY extracted day, candidate stop, meal hint, and stay hint with:
  `status: "待核实"`, `needs_verification: True`, `coord_status: "missing"`,
  plus provenance `source_excerpt` and `source_line`.
- Writes strictly to `trips/<slug>/intake_draft.json` (validated via `boundary.assert_trip_dir_output`)
  and NEVER touches or overwrites an existing `trip.json`.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from boundary import (
    BoundaryError,
    CACHE_ROOT,
    TRIPS_ROOT,
    assert_exact_file_target,
    assert_not_private_source,
    assert_trip_dir_output,
    is_sensitive_path,
    real_path,
)
from io_primitives import atomic_write_json

DOCX_MAX_ENTRIES = 200
DOCX_MAX_UNCOMPRESSED_BYTES = 15 * 1024 * 1024  # 15 MiB
TEXT_MAX_BYTES = 15 * 1024 * 1024  # 15 MiB
_CHUNK_BYTES = 64 * 1024
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".txt", ".md", ".docx")
INTAKE_DRAFT_FILENAME = "intake_draft.json"
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_DAY_HEADER_RE = re.compile(
    r"^(?:#{1,4}\s*)?(?:Day\s*(\d+)|D\s*(\d+)|第\s*([0-9一二三四五六七八九十]+)\s*天)"
    r"(?:\s*[:：\-—·|（(]|\s+|$)(.*)$",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_DEST_HINT_RE = re.compile(r"^(?:目的地|城市|destination|city)\s*[:：]\s*(.+)$", re.IGNORECASE)
_STAY_RE = re.compile(
    r"(?i)(?:^|\b|[\s\-•*·:：])(住宿|酒店|青旅|青年旅舍|民宿|胶囊|宾馆|旅馆|入住|过夜|hostel|hotel|capsule|stay|lodging|check[\s_-]?in)"
)
_MEAL_RE = re.compile(
    r"(?i)(?:^|\b|[\s\-•*·:：])(早餐|午餐|晚餐|早饭|午饭|晚饭|夜宵|下午茶|美食|餐厅|小吃|拉面|寿司|烤肉|火锅|咖啡|甜品|"
    r"breakfast|lunch|dinner|brunch|meal|food|restaurant|cafe|ramen|sushi)"
)
_TIME_PREFIX_RE = re.compile(
    r"^(?:(\d{1,2}:\d{2}(?:\s*[-–—~～]\s*\d{1,2}:\d{2})?)|(清晨|早上|上午|中午|午后|下午|傍晚|晚上|深夜))\s*[:：\-—·]?\s*(.+)$"
)
_BULLET_RE = re.compile(r"^(?:[-*•·▪▸►]+|\d+[.、)）])\s*")
_ARROW_SPLIT_RE = re.compile(r"\s*(?:->|→|➡|➜|=>|—>)\s*")
_DOCTYPE_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


class IntakeError(ValueError):
    """Raised when a raw guide file cannot be safely parsed."""


class DocxSecurityError(IntakeError):
    """Raised when a .docx archive violates zip-bomb, traversal, or XML safety limits."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_cn_or_int(raw: str) -> int | None:
    text = str(raw or "").strip()
    if text.isdigit():
        return int(text)
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if len(text) == 2 and text[0] == "十" and text[1] in _CN_DIGITS:
        return 10 + _CN_DIGITS[text[1]]
    if len(text) == 2 and text[1] == "十" and text[0] in _CN_DIGITS:
        return _CN_DIGITS[text[0]] * 10
    return None


def _validate_docx_entry_name(name: str) -> str:
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        raise DocxSecurityError(f"DOCX 压缩包包含非法绝对路径条目：{name!r}")
    parts = PurePosixPath(norm).parts
    if any(part == ".." for part in parts):
        raise DocxSecurityError(f"DOCX 压缩包包含目录穿越条目（..）：{name!r}")
    return norm


def _read_zip_member_bounded(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as stream:
        while True:
            chunk = stream.read(_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise DocxSecurityError(
                    f"DOCX 解压内容超出安全上限（>{max_bytes // (1024 * 1024)} MiB，疑似压缩炸弹）。"
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _extract_paragraph_text(elem: ET.Element) -> str:
    parts: list[str] = []
    for node in elem.iter():
        tag = node.tag
        if tag == f"{_WORD_NS}t" or tag.endswith("}t"):
            if node.text:
                parts.append(node.text)
        elif tag == f"{_WORD_NS}tab" or tag.endswith("}tab"):
            parts.append(" ")
        elif tag in (f"{_WORD_NS}br", f"{_WORD_NS}cr") or tag.endswith("}br") or tag.endswith("}cr"):
            parts.append("\n")
    return "".join(parts)


def _parse_docx_lines(path: Path) -> list[dict[str, Any]]:
    try:
        zf_ctx = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise IntakeError(f"无法打开 DOCX 文件（不是合法的 ZIP/DOCX 归档）：{path.name}") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > DOCX_MAX_ENTRIES:
            raise DocxSecurityError(
                f"DOCX 压缩包条目数 {len(infos)} 超过安全上限 {DOCX_MAX_ENTRIES}（拒绝解析）。"
            )
        declared_total = 0
        doc_info: zipfile.ZipInfo | None = None
        for info in infos:
            norm = _validate_docx_entry_name(info.filename)
            if info.file_size < 0:
                raise DocxSecurityError(f"DOCX 条目大小异常：{norm}")
            declared_total += info.file_size
            if declared_total > DOCX_MAX_UNCOMPRESSED_BYTES:
                raise DocxSecurityError(
                    f"DOCX 压缩包声明解压总大小 {declared_total} 字节超过安全上限 {DOCX_MAX_UNCOMPRESSED_BYTES} 字节（拒绝解析）。"
                )
            if norm.lower() == "word/document.xml":
                doc_info = info

        if doc_info is None:
            raise IntakeError(f"DOCX 文件缺少 word/document.xml：{path.name}")

        xml_bytes = _read_zip_member_bounded(zf, doc_info, DOCX_MAX_UNCOMPRESSED_BYTES)

    if _DOCTYPE_RE.search(xml_bytes):
        raise DocxSecurityError("DOCX word/document.xml 包含被禁止的 DOCTYPE/ENTITY 声明。")

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise IntakeError(f"DOCX word/document.xml XML 解析失败：{exc}") from exc

    body = root.find(f"{_WORD_NS}body")
    container = body if body is not None else root

    raw_lines: list[str] = []
    for child in container:
        local_tag = child.tag.rsplit("}", 1)[-1]
        if local_tag == "p":
            txt = _extract_paragraph_text(child)
            for sub in txt.splitlines():
                cleaned = sub.strip()
                if cleaned:
                    raw_lines.append(cleaned)
        elif local_tag == "tbl":
            for tr in child.findall(f"{_WORD_NS}tr"):
                cells: list[str] = []
                for tc in tr.findall(f"{_WORD_NS}tc"):
                    cell_txt = " ".join(
                        _extract_paragraph_text(p).strip()
                        for p in tc.findall(f"{_WORD_NS}p")
                        if _extract_paragraph_text(p).strip()
                    )
                    if cell_txt:
                        cells.append(cell_txt)
                if cells:
                    raw_lines.append(" | ".join(cells))

    return [{"line": i, "text": text} for i, text in enumerate(raw_lines, 1)]


def _parse_text_lines(path: Path) -> list[dict[str, Any]]:
    size = path.stat().st_size
    if size > TEXT_MAX_BYTES:
        raise IntakeError(
            f"文本文件过大（{size} 字节 > 上限 {TEXT_MAX_BYTES} 字节），请精简后导入。"
        )
    raw_bytes = path.read_bytes()
    text: str
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw_bytes.decode("gb18030")
        except UnicodeDecodeError:
            text = raw_bytes.decode("utf-8", errors="replace")

    lines: list[dict[str, Any]] = []
    for idx, raw_line in enumerate(text.splitlines(), 1):
        cleaned = raw_line.strip()
        if cleaned:
            lines.append({"line": idx, "text": cleaned})
    return lines


def parse_raw_guide(source_path: str | Path) -> dict[str, Any]:
    """Safely read a `.txt`, `.md`, or `.docx` rough travel note into numbered text lines.

    Refuses reading from any ``private/`` or sensitive path (including via symlink/junction)
    so raw vouchers, passports or credentials can never leak into public ``intake_draft.json``.
    """
    raw_path = Path(source_path)
    if is_sensitive_path(raw_path):
        raise BoundaryError("安全拦截：禁止从私密或敏感路径读取公开攻略输入文件。")
    resolved = assert_not_private_source(raw_path)
    if is_sensitive_path(resolved):
        raise BoundaryError("安全拦截：禁止从私密或敏感路径读取公开攻略输入文件。")
    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise IntakeError(f"不支持的文件格式 {ext!r}，仅支持 {', '.join(SUPPORTED_EXTENSIONS)}。")

    lines = _parse_docx_lines(resolved) if ext == ".docx" else _parse_text_lines(resolved)
    return {
        "source_name": resolved.name,
        "source_ext": ext,
        "line_count": len(lines),
        "raw_text": "\n".join(row["text"] for row in lines),
        "lines": lines,
    }


def _clean_item_name(text: str) -> str:
    cleaned = _BULLET_RE.sub("", text).strip()
    cleaned = re.sub(r"^[#>*\s]+", "", cleaned).strip()
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__(.+?)__", r"\1", cleaned)
    cleaned = re.sub(r"`(.+?)`", r"\1", cleaned)
    return cleaned.strip(" ：:·-—|")


def _extract_time_and_body(text: str) -> tuple[str, str]:
    m = _TIME_PREFIX_RE.match(text)
    if m:
        time_hint = (m.group(1) or m.group(2) or "").strip()
        body = (m.group(3) or "").strip()
        return time_hint, body
    return "", text


def _draft_item(
    *,
    kind: str,
    item_id: str,
    day_id: str,
    name: str,
    source_line: int,
    source_excerpt: str,
    time_hint: str = "",
    note: str = "",
) -> dict[str, Any]:
    return {
        "id": item_id,
        "kind": kind,
        "day_id": day_id,
        "name": name,
        "time_hint": time_hint,
        "note": note,
        "status": "待核实",
        "needs_verification": True,
        "coord_status": "missing",
        "lat": None,
        "lon": None,
        "source_excerpt": source_excerpt[:240],
        "source_line": source_line,
    }


def build_intake_draft(
    source_path: str | Path,
    *,
    title: str | None = "",
    destination: str | None = "",
) -> dict[str, Any]:
    """Extract day sections, candidate stops, meal hints, and stay hints as an unverified draft."""
    parsed = parse_raw_guide(source_path)
    lines: list[dict[str, Any]] = parsed["lines"]

    inferred_title = str(title or "").strip()
    inferred_dest = str(destination or "").strip()

    days: list[dict[str, Any]] = []
    current_day: dict[str, Any] | None = None
    all_stops: list[dict[str, Any]] = []
    all_meals: list[dict[str, Any]] = []
    all_stays: list[dict[str, Any]] = []
    unparsed_lines: list[dict[str, Any]] = []

    def ensure_day(line_no: int, excerpt: str) -> dict[str, Any]:
        nonlocal current_day
        if current_day is None:
            current_day = {
                "day_id": "d1",
                "day_number": 1,
                "date": "TBD",
                "title": "Day 1（待拆分）",
                "status": "待核实",
                "needs_verification": True,
                "coord_status": "missing",
                "source_excerpt": excerpt[:240],
                "source_line": line_no,
                "stops": [],
                "meal_hints": [],
                "stay_hints": [],
            }
            days.append(current_day)
        return current_day

    for row in lines:
        line_no = int(row["line"])
        raw = str(row["text"]).strip()
        if not raw:
            continue

        # Markdown H1 title
        if raw.startswith("# ") and not _DAY_HEADER_RE.match(raw):
            cand_title = _clean_item_name(raw)
            if not inferred_title and cand_title:
                inferred_title = cand_title
            continue

        # Destination metadata line
        m_dest = _DEST_HINT_RE.match(raw)
        if m_dest:
            if not inferred_dest:
                inferred_dest = m_dest.group(1).strip()
            continue

        # Day header
        m_day = _DAY_HEADER_RE.match(raw)
        if m_day:
            num_raw = m_day.group(1) or m_day.group(2) or m_day.group(3) or ""
            day_num = _parse_cn_or_int(num_raw) or (len(days) + 1)
            rest = (m_day.group(4) or "").strip(" ：:·-—()（）")
            m_iso = _ISO_DATE_RE.search(raw)
            iso_date = m_iso.group(1) if m_iso else "TBD"
            day_id = f"d{day_num}"
            # Avoid duplicate day_id if notes repeat Day 1
            existing_ids = {d["day_id"] for d in days}
            if day_id in existing_ids:
                day_id = f"d{len(days) + 1}"
            current_day = {
                "day_id": day_id,
                "day_number": day_num,
                "date": iso_date,
                "title": rest or f"Day {day_num}",
                "status": "待核实",
                "needs_verification": True,
                "coord_status": "missing",
                "source_excerpt": raw[:240],
                "source_line": line_no,
                "stops": [],
                "meal_hints": [],
                "stay_hints": [],
            }
            days.append(current_day)
            continue

        # Skip generic sub-headings like "## 餐饮" or "## 行程" without erasing title
        if re.match(r"^#{2,6}\s+", raw):
            heading_clean = _clean_item_name(raw)
            if not inferred_title and not days and heading_clean:
                inferred_title = heading_clean
            continue

        # If first plain line before any day/bullet looks like a doc title (e.g. .txt/.docx line 1)
        if (
            not inferred_title
            and not days
            and line_no == 1
            and not _BULLET_RE.match(raw)
            and not _TIME_PREFIX_RE.match(raw)
            and not _ARROW_SPLIT_RE.search(raw)
            and not _STAY_RE.search(raw)
            and not _MEAL_RE.search(raw)
            and len(raw) <= 60
        ):
            inferred_title = _clean_item_name(raw)
            continue

        day = ensure_day(line_no, raw)
        stripped = _BULLET_RE.sub("", raw).strip()
        time_hint, body = _extract_time_and_body(stripped)

        # Stay hint
        if _STAY_RE.search(body) and not _ARROW_SPLIT_RE.search(body):
            stay_name = re.sub(
                r"(?i)^(?:住宿|酒店|青旅|民宿|胶囊|宾馆|旅馆|入住|过夜|hostel|hotel|stay)\s*[:：\-—]?\s*",
                "",
                body,
            ).strip() or body
            item = _draft_item(
                kind="stay",
                item_id=f"{day['day_id']}-stay{len(day['stay_hints']) + 1:02d}",
                day_id=day["day_id"],
                name=_clean_item_name(stay_name),
                source_line=line_no,
                source_excerpt=raw,
                time_hint=time_hint,
            )
            day["stay_hints"].append(item)
            all_stays.append(item)
            continue

        # Meal hint
        if _MEAL_RE.search(body) and not _ARROW_SPLIT_RE.search(body):
            meal_name = re.sub(
                r"(?i)^(?:早餐|午餐|晚餐|早饭|午饭|晚饭|夜宵|下午茶|美食|餐厅|breakfast|lunch|dinner|meal)\s*[:：\-—]?\s*",
                "",
                body,
            ).strip() or body
            item = _draft_item(
                kind="meal",
                item_id=f"{day['day_id']}-meal{len(day['meal_hints']) + 1:02d}",
                day_id=day["day_id"],
                name=_clean_item_name(meal_name),
                source_line=line_no,
                source_excerpt=raw,
                time_hint=time_hint,
            )
            day["meal_hints"].append(item)
            all_meals.append(item)
            continue

        # Candidate stop(s): arrow-separated chain or bullet/timed/plain entry
        segments = _ARROW_SPLIT_RE.split(body) if _ARROW_SPLIT_RE.search(body) else [body]
        added_any = False
        for seg in segments:
            seg_time, seg_body = _extract_time_and_body(seg.strip())
            eff_time = seg_time or (time_hint if len(segments) == 1 else "")
            # Split optional inline note after "（...）" only lightly; keep full stop name clear
            name = _clean_item_name(seg_body)
            if not name:
                continue
            stop_idx = len(day["stops"]) + 1
            item = _draft_item(
                kind="stop",
                item_id=f"{day['day_id']}-s{stop_idx:02d}",
                day_id=day["day_id"],
                name=name,
                source_line=line_no,
                source_excerpt=raw,
                time_hint=eff_time,
            )
            day["stops"].append(item)
            all_stops.append(item)
            added_any = True

        if not added_any:
            unparsed_lines.append({"line": line_no, "text": raw[:240]})

    if not inferred_title:
        inferred_title = Path(source_path).stem

    return {
        "schema_version": 1,
        "kind": "intake_draft",
        "status": "待核实",
        "needs_verification": True,
        "coord_status": "missing",
        "title": inferred_title,
        "destination": inferred_dest,
        "source_file": parsed["source_name"],
        "source_ext": parsed["source_ext"],
        "generated_at": _utc_now_iso(),
        "warning": (
            "本文件仅为简表导入草案，所有日程、站点、餐饮与住宿均标记为「待核实」且缺少经纬度；"
            "请先核实开放时间、闭馆日与经纬度后再手动合入 trip.json。"
        ),
        "days": days,
        "candidate_stops": all_stops,
        "meal_hints": all_meals,
        "stay_hints": all_stays,
        "unparsed_lines": unparsed_lines,
        "stats": {
            "days": len(days),
            "stops": len(all_stops),
            "meals": len(all_meals),
            "stays": len(all_stays),
            "lines": parsed["line_count"],
        },
    }


def write_intake_draft(
    source_path: str | Path,
    trip_dir: str | Path,
    *,
    title: str | None = "",
    destination: str | None = "",
    allow_cache: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Parse `source_path` and write strictly to `trips/<slug>/intake_draft.json`.

    Validates `trip_dir` via `boundary.assert_trip_dir_output` AND re-validates the exact target
    via `boundary.assert_exact_file_target` right before writing (blocking same-dir symlink
    redirection to `trip.json` or any other file). Never touches or overwrites `trip.json`.
    When ``dry_run=True``, validates and parses without writing any file.
    """
    tdir = Path(trip_dir)
    resolved_tdir = real_path(tdir)
    if resolved_tdir == real_path(TRIPS_ROOT) or (allow_cache and resolved_tdir == real_path(CACHE_ROOT)):
        raise BoundaryError("行程目录必须是 trips/<slug>/ 子目录，禁止直接写入根目录。")

    target = tdir / INTAKE_DRAFT_FILENAME
    validated_target = assert_trip_dir_output(target, tdir, allow_cache=allow_cache)
    exact_target = assert_exact_file_target(
        target, tdir, INTAKE_DRAFT_FILENAME, allow_cache=allow_cache
    )
    if os.path.normcase(str(validated_target)) != os.path.normcase(str(exact_target)):
        raise BoundaryError("安全拦截：intake_draft.json 路径解析不一致，已拒绝写入。")

    draft = build_intake_draft(source_path, title=title, destination=destination)

    if not dry_run:
        # Final exact-target recheck immediately before atomic write
        final_target = assert_exact_file_target(
            target, tdir, INTAKE_DRAFT_FILENAME, allow_cache=allow_cache
        )
        atomic_write_json(final_target, draft, indent=2)
    else:
        final_target = exact_target

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "draft_path": str(final_target),
        "existing_trip_json_preserved": (final_target.parent / "trip.json").is_file(),
        "trip_json_touched": False,
        "stats": draft["stats"],
        "draft": draft,
    }
