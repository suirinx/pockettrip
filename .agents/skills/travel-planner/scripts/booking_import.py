"""v4.0 booking-confirmation importer (solo extreme-backpacker edition).

Parses ONE explicitly chosen private voucher (``.eml`` / ``.pdf`` / ``.pkpass`` under
``trips/<slug>/private/``) or ONE structured Gmail payload JSON (prepared by the agent's
``gmail`` CLI; this module never scans a mailbox), and back-fills ONLY sanitized, non-PII
schedule fields into ``trip.json`` (``flights[]`` / ``stays[]``).

Invariants
----------
* Strict 4-state separation: Confirmed bookings land in ``trip.json`` + the private
  ``private/vouchers_index.json``; real spend is NEVER written here. ``suggested_ledger_events``
  is non-empty only for explicit ``paid`` evidence (or ``record_payment=True``) and is meant to
  be fed into ``ledger.apply_merge_ledger()`` by ``travel_cli.py``. Pay-at-property,
  pre-auth holds and boarding-pass-only PKPass files produce ``[]``.
* 3-layer dedup: source artifact (sha256 / gmail message id) -> normalized business booking
  key -> trip entity + linked ledger event ids. EML + PDF + PKPass of the same order resolve
  to exactly one booking.
* Crash-safe two-phase commit under ``schema_model.trip_write_lock``:
  ``private/.ops/<operation_id>.json`` (pending) -> trip.json -> vouchers_index.json ->
  op committed. Re-running after a crash rolls forward idempotently.
* Errors are typed and NEVER echo raw email text, PNR / ticket numbers, private URLs or local
  absolute paths.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
import email
from email import policy as email_policy
import hashlib
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import unicodedata
from typing import Any
import zipfile
import zlib

from boundary import (
    BoundaryError,
    assert_ops_dir,
    assert_private_dir_safe,
    assert_private_input,
    assert_private_output,
    assert_trip_file,
)
from io_primitives import (
    CorruptStateError,
    atomic_write_bytes as _io_atomic_write_bytes,
    atomic_write_json as _io_atomic_write_json,
    read_json_strict_or_missing,
)
from schema_model import trip_write_lock
import time_calc

__all__ = [
    "BookingImportError",
    "CorruptVoucherError",
    "OversizedVoucherError",
    "BaselineConflictError",
    "VoucherBoundaryError",
    "MINOR_UNITS",
    "INDEX_FILENAME",
    "vouchers_index_path",
    "load_vouchers_index",
    "parse_voucher_bytes",
    "recover_pending_booking_ops",
    "preview_booking_import",
    "apply_booking_import",
]

INDEX_SCHEMA = "travel.vouchers_index/v1"
OP_SCHEMA = "travel.booking_import_op/v1"
INDEX_FILENAME = "vouchers_index.json"
OPS_DIRNAME = ".ops"

MAX_VOUCHER_BYTES = 15 * 1024 * 1024
MAX_GMAIL_PAYLOAD_BYTES = 5 * 1024 * 1024
PKPASS_MAX_ENTRIES = 100
PKPASS_MAX_TOTAL_UNCOMPRESSED = 10 * 1024 * 1024
PKPASS_MAX_PASS_JSON = 1 * 1024 * 1024
PKPASS_MAX_RATIO = 200
PDF_MAX_STREAM_DECOMPRESSED = 8 * 1024 * 1024
PDF_MAX_TOTAL_DECOMPRESSED = 32 * 1024 * 1024
MAX_TEXT_CHARS = 2 * 1024 * 1024

# Aligned with ledger.MINOR_UNITS (integer minor units per 1 major unit).
MINOR_UNITS: dict[str, int] = {
    "JPY": 1, "KRW": 1, "TWD": 1, "VND": 1,
    "CNY": 100, "USD": 100, "EUR": 100, "GBP": 100, "HKD": 100, "SGD": 100, "AUD": 100, "THB": 100,
}
_EXTRA_CURRENCIES = {"CHF", "CAD", "NZD", "MYR", "PHP", "IDR", "INR", "MOP"}
_KNOWN_CURRENCIES = set(MINOR_UNITS) | _EXTRA_CURRENCIES

PAYMENT_STATES = ("paid", "pay_at_property", "preauth", "unknown")
_PAYMENT_RANK = {"unknown": 0, "pay_at_property": 1, "preauth": 2, "paid": 3}


# --------------------------------------------------------------------------------------
# Typed errors (fixed, authored messages only - never interpolate parsed/raw content)
# --------------------------------------------------------------------------------------
class BookingImportError(ValueError):
    """Base error. Message text is always a fixed, sanitized Chinese sentence."""

    code = "BOOKING_IMPORT_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class CorruptVoucherError(BookingImportError):
    code = "CORRUPT_VOUCHER"


class OversizedVoucherError(BookingImportError):
    code = "OVERSIZED_VOUCHER"


class BaselineConflictError(BookingImportError):
    code = "BASELINE_CONFLICT"


class VoucherBoundaryError(BookingImportError):
    code = "PRIVATE_BOUNDARY"


# --------------------------------------------------------------------------------------
# Small utils
# --------------------------------------------------------------------------------------
def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, obj: Any) -> None:
    _io_atomic_write_json(path, obj, ensure_ascii=False, indent=2)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    # Wrapper retained so tests can mock booking_import._atomic_write_bytes for crash simulation.
    _io_atomic_write_bytes(path, data)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm_name(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", "", text)[:64]


def _clip(text: str, limit: int = 160) -> str:
    text = re.sub(r"\s+", " ", text).strip(" \t-–—|:：,;")
    return text[:limit].rstrip()


# --------------------------------------------------------------------------------------
# Boundary wrappers (path-free messages)
# --------------------------------------------------------------------------------------
def _guard_trip(trip_path: str | Path, allow_cache: bool) -> Path:
    try:
        resolved = assert_trip_file(trip_path, allow_cache=allow_cache)
    except BoundaryError:
        raise VoucherBoundaryError("行程文件路径越界、属于敏感目录或不存在（仅允许 trips/<行程目录>/trip.json）。") from None
    return resolved


def _guard_private_input(path: str | Path, trip_dir: Path, allow_cache: bool) -> Path:
    try:
        return assert_private_input(path, trip_dir, allow_cache=allow_cache)
    except BoundaryError as exc:  # private guards are authored path-free
        raise VoucherBoundaryError(str(exc)) from None


def _guard_private_output(path: Path, trip_dir: Path, allow_cache: bool) -> Path:
    try:
        return assert_private_output(path, trip_dir, allow_cache=allow_cache)
    except BoundaryError as exc:
        raise VoucherBoundaryError(str(exc)) from None


def vouchers_index_path(trip_dir: Path) -> Path:
    return Path(trip_dir) / "private" / INDEX_FILENAME


def _ops_dir(trip_dir: Path) -> Path:
    return Path(trip_dir) / "private" / OPS_DIRNAME


def _empty_index() -> dict[str, Any]:
    return {"schema": INDEX_SCHEMA, "sources": {}, "bookings": {}, "aliases": {}}


def load_vouchers_index(trip_dir: str | Path, *, allow_cache: bool = False) -> dict[str, Any]:
    """Read-only load of ``private/vouchers_index.json`` (empty skeleton ONLY if absent).

    Raises ``CorruptStateError`` on unreadable / malformed JSON, unknown schema, or wrong
    sub-table / record types (never silently drops or resets corrupt sections).
    """
    trip_dir = Path(trip_dir)
    try:
        assert_private_dir_safe(trip_dir, allow_cache=allow_cache)
    except BoundaryError as exc:
        raise VoucherBoundaryError(str(exc), code="BOUNDARY") from None
    path = vouchers_index_path(trip_dir)
    if not path.exists():
        return _empty_index()
    resolved = _guard_private_input(path, trip_dir, allow_cache)
    data = read_json_strict_or_missing(resolved, default_factory=None, expect_type=dict)
    if data is None:
        return _empty_index()
    schema = data.get("schema")
    if schema not in (None, INDEX_SCHEMA):
        raise CorruptStateError(
            f"私密去重索引版本未知：{resolved.name}（schema={schema!r}，原文件已保留）",
            path=resolved,
            reason="unknown_schema",
        )
    base = _empty_index()
    for key in ("sources", "bookings", "aliases"):
        val = data.get(key)
        if not isinstance(val, dict):
            raise CorruptStateError(
                f"私密去重索引子表 {key} 缺失或类型错误：{resolved.name}（原文件已保留）",
                path=resolved,
                reason="bad_structure",
            )
        if key in ("sources", "bookings"):
            for k, rec in val.items():
                if not isinstance(k, str) or not k.strip() or not isinstance(rec, dict):
                    raise CorruptStateError(
                        f"私密去重索引 {key} 条目损坏：{resolved.name}（原文件已保留）",
                        path=resolved,
                        reason="bad_record",
                    )
        else:
            for k, target_bkey in val.items():
                if not isinstance(k, str) or not k.strip() or not isinstance(target_bkey, str) or not target_bkey.strip():
                    raise CorruptStateError(
                        f"私密去重索引 aliases 条目损坏：{resolved.name}（原文件已保留）",
                        path=resolved,
                        reason="bad_record",
                    )
        base[key] = dict(val)
    return base


# --------------------------------------------------------------------------------------
# Low-level parsers
# --------------------------------------------------------------------------------------
class _HTMLText(HTMLParser):
    _BLOCK = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "td", "th"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n" if tag not in ("td", "th") else " ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "head"):
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK and tag not in ("td", "th"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _html_to_text(markup: str) -> str:
    parser = _HTMLText()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 - malformed html must not echo content
        raise CorruptVoucherError("确认单 HTML 正文结构损坏，无法安全解析。") from None
    text = "".join(parser.parts)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _parse_eml(data: bytes) -> str:
    try:
        msg = email.message_from_bytes(data, policy=email_policy.default)
    except Exception:  # noqa: BLE001
        raise CorruptVoucherError("EML 确认单结构损坏，无法解析。") from None
    if not list(msg.keys()) or msg.defects and not msg.get_payload():
        raise CorruptVoucherError("EML 确认单缺少有效邮件头，疑似非邮件文件。")
    plains: list[str] = []
    htmls: list[str] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        if part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            content = part.get_content()
        except Exception:  # noqa: BLE001 - unknown charset / broken CTE
            payload = part.get_payload(decode=True) or b""
            content = payload.decode("utf-8", errors="replace")
        if not isinstance(content, str):
            continue
        (plains if ctype == "text/plain" else htmls).append(content)
    try:
        subject = str(msg.get("subject") or "")
    except Exception:  # noqa: BLE001
        subject = ""
    body = "\n".join(plains) if plains else "\n".join(_html_to_text(h) for h in htmls)
    text = (subject + "\n" + body).strip()
    if not body.strip():
        raise CorruptVoucherError("EML 确认单中没有可读取的文本正文。")
    return text[:MAX_TEXT_CHARS]


_PDF_STREAM_RE = re.compile(rb"stream\r?\n")
_PDF_TOKEN_RE = re.compile(
    rb"\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)"  # literal string (1 nesting level)
    rb"|<[0-9A-Fa-f\s]*>"  # hex string
    rb"|\[|\]"
    rb"|[A-Za-z'\"*]+"  # operators
    rb"|-?\d*\.?\d+"
    rb"|/[^\s/\[\]()<>]+"
)
_PDF_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}


def _pdf_decode_literal(raw: bytes) -> str:
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i:i + 1]
        if ch == b"\\" and i + 1 < len(body):
            nxt = body[i + 1:i + 2]
            if nxt in _PDF_ESCAPES:
                out += _PDF_ESCAPES[nxt]
                i += 2
                continue
            if nxt in (b"\r", b"\n"):
                i += 2
                if nxt == b"\r" and body[i:i + 1] == b"\n":
                    i += 1
                continue
            m = re.match(rb"[0-7]{1,3}", body[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
                continue
            i += 1
            continue
        out += ch
        i += 1
    return _pdf_bytes_to_str(bytes(out))


def _pdf_bytes_to_str(data: bytes) -> str:
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    return data.decode("latin-1")


def _pdf_decode_hex(raw: bytes) -> str:
    hexs = re.sub(rb"\s+", b"", raw[1:-1])
    if len(hexs) % 2:
        hexs += b"0"
    try:
        return _pdf_bytes_to_str(bytes.fromhex(hexs.decode("ascii")))
    except ValueError:
        return ""


def _pdf_content_text(content: bytes) -> list[str]:
    lines: list[str] = []
    for block in re.finditer(rb"\bBT\b(.*?)\bET\b", content, re.S):
        current: list[str] = []
        pending: list[str] = []
        for tok in _PDF_TOKEN_RE.findall(block.group(1)):
            if tok.startswith(b"("):
                pending.append(_pdf_decode_literal(tok))
            elif tok.startswith(b"<"):
                pending.append(_pdf_decode_hex(tok))
            elif tok in (b"Tj", b"TJ"):
                current.append("".join(pending))
                pending = []
            elif tok in (b"'", b'"'):
                if current:
                    lines.append("".join(current))
                current = ["".join(pending)]
                pending = []
            elif tok in (b"Td", b"TD", b"T*", b"Tm"):
                if current:
                    lines.append("".join(current))
                current = []
        if current:
            lines.append("".join(current))
    return lines


def _pdf_try_library(data: bytes) -> str:
    try:  # optional dependency, never required
        import pypdf  # type: ignore
    except Exception:  # noqa: BLE001
        return ""
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:50])
    except Exception:  # noqa: BLE001
        return ""


def _parse_pdf(data: bytes) -> str:
    if b"%PDF-" not in data[:1024]:
        raise CorruptVoucherError("文件不是有效的 PDF（缺少 PDF 文件头）。")
    if b"%%EOF" not in data[-2048:]:
        raise CorruptVoucherError("PDF 文件已截断或损坏（缺少结尾标记）。")
    text = _pdf_try_library(data)
    if text.strip():
        return text[:MAX_TEXT_CHARS]
    lines: list[str] = []
    total = 0
    pos = 0
    while True:
        m = _PDF_STREAM_RE.search(data, pos)
        if not m:
            break
        end = data.find(b"endstream", m.end())
        if end < 0:
            raise CorruptVoucherError("PDF 内容流未正确结束，文件已损坏。")
        head = data[max(0, m.start() - 1024):m.start()]
        obj_at = head.rfind(b" obj")
        if obj_at >= 0:
            head = head[obj_at:]
        raw = data[m.end():end].rstrip(b"\r\n")
        pos = end + 9
        if any(marker in head for marker in (b"/Image", b"/FontFile", b"/Length1", b"/ObjStm", b"/XRef", b"/Metadata")):
            continue
        if b"/FlateDecode" in head:
            try:
                dec = zlib.decompressobj()
                content = dec.decompress(raw, PDF_MAX_STREAM_DECOMPRESSED + 1)
            except zlib.error:
                continue
            if len(content) > PDF_MAX_STREAM_DECOMPRESSED:
                raise OversizedVoucherError("PDF 内容流解压后超过安全上限（疑似压缩炸弹）。")
        elif b"/Filter" in head:
            continue  # unsupported filter (DCT/LZW/...): no text layer we can read safely
        else:
            content = raw
        total += len(content)
        if total > PDF_MAX_TOTAL_DECOMPRESSED:
            raise OversizedVoucherError("PDF 解压总量超过安全上限（疑似压缩炸弹）。")
        lines.extend(_pdf_content_text(content))
    text = "\n".join(line for line in lines if line.strip())
    if not text.strip():
        raise CorruptVoucherError("PDF 中没有可提取的文本层（损坏或为扫描件，请先 OCR）。")
    return text[:MAX_TEXT_CHARS]


def _parse_pkpass(data: bytes) -> tuple[str, dict[str, Any]]:
    buf = io.BytesIO(data)
    if not zipfile.is_zipfile(buf):
        raise CorruptVoucherError("PKPass 不是有效的 ZIP 归档。")
    try:
        zf = zipfile.ZipFile(buf)
        infos = zf.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError, OSError):
        raise CorruptVoucherError("PKPass 归档结构损坏。") from None
    if len(infos) > PKPASS_MAX_ENTRIES:
        raise OversizedVoucherError("PKPass 归档条目数超过安全上限（疑似压缩炸弹）。")
    total = 0
    pass_info = None
    for info in infos:
        name = info.filename.replace("\\", "/")
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
            raise CorruptVoucherError("PKPass 归档包含路径穿越条目，已拒绝。")
        if info.flag_bits & 0x1:
            raise CorruptVoucherError("PKPass 归档包含加密条目，无法安全解析。")
        total += max(0, int(info.file_size))
        if total > PKPASS_MAX_TOTAL_UNCOMPRESSED:
            raise OversizedVoucherError("PKPass 解压总量超过安全上限（疑似压缩炸弹）。")
        if info.file_size > 1024 * 1024 and info.file_size > max(1, info.compress_size) * PKPASS_MAX_RATIO:
            raise OversizedVoucherError("PKPass 条目压缩比异常（疑似压缩炸弹）。")
        if name == "pass.json":
            pass_info = info
    if pass_info is None:
        raise CorruptVoucherError("PKPass 缺少 pass.json。")
    if pass_info.file_size > PKPASS_MAX_PASS_JSON:
        raise OversizedVoucherError("PKPass 的 pass.json 超过安全上限。")
    try:
        with zf.open(pass_info) as fh:
            raw = fh.read(PKPASS_MAX_PASS_JSON + 1)
    except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, NotImplementedError, OSError, ValueError):
        raise CorruptVoucherError("PKPass 的 pass.json 读取失败（归档损坏）。") from None
    if len(raw) > PKPASS_MAX_PASS_JSON:
        raise OversizedVoucherError("PKPass 的 pass.json 超过安全上限。")
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise CorruptVoucherError("PKPass 的 pass.json 不是有效 JSON。") from None
    if not isinstance(doc, dict):
        raise CorruptVoucherError("PKPass 的 pass.json 结构无效。")

    fields: list[dict[str, str]] = []
    style = next((s for s in ("boardingPass", "eventTicket", "generic", "storeCard", "coupon") if isinstance(doc.get(s), dict)), "")
    section_doc = doc.get(style) if style else {}
    for section in ("headerFields", "primaryFields", "secondaryFields", "auxiliaryFields", "backFields"):
        for fld in (section_doc or {}).get(section) or []:
            if isinstance(fld, dict):
                fields.append({
                    "key": str(fld.get("key") or ""),
                    "label": str(fld.get("label") or ""),
                    "value": str(fld.get("value") if fld.get("value") is not None else ""),
                })
    secrets: set[str] = set()
    for key in ("serialNumber", "authenticationToken", "webServiceURL"):
        if doc.get(key):
            secrets.add(str(doc[key]))
    barcodes = list(doc.get("barcodes") or []) + ([doc["barcode"]] if isinstance(doc.get("barcode"), dict) else [])
    for bc in barcodes:
        if isinstance(bc, dict) and bc.get("message"):
            msg = str(bc["message"])
            secrets.add(msg)
            secrets.update(tok for tok in re.split(r"\s+", msg) if len(tok) >= 5)
    struct = {
        "style": style,
        "transit_type": str((section_doc or {}).get("transitType") or ""),
        "relevant_date": str(doc.get("relevantDate") or ""),
        "fields": fields,
        "secrets": secrets,
    }
    text = "\n".join(f"{f['label'] or f['key']}: {f['value']}" for f in fields if f["value"])
    return text[:MAX_TEXT_CHARS], struct


# --------------------------------------------------------------------------------------
# Field extraction
# --------------------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<!\d)(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"), "ymd"),
    (re.compile(r"(?i)(?<!\d)(\d{1,2})\s*" + _MON + r",?\s*(20\d{2})(?!\d)"), "dmy"),
    (re.compile(r"(?i)\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})(?!\d)"), "mdy"),
]
_TIME_RE = re.compile(r"(?<![\d:])([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d])")


def _find_date(text: str) -> tuple[date, int, int] | None:
    best: tuple[date, int, int] | None = None
    for pattern, order in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            g = m.groups()
            try:
                if order == "ymd":
                    d = date(int(g[0]), int(g[1]), int(g[2]))
                elif order == "dmy":
                    d = date(int(g[2]), _MONTHS[g[1][:3].lower()], int(g[0]))
                else:
                    d = date(int(g[2]), _MONTHS[g[0][:3].lower()], int(g[1]))
            except (ValueError, KeyError):
                continue
            if best is None or m.start() < best[1]:
                best = (d, m.start(), m.end())
            break
    return best


def _find_dt(text: str) -> tuple[date | None, tuple[int, int] | None]:
    found = _find_date(text)
    d = found[0] if found else None
    search_from = found[2] if found else 0
    m = _TIME_RE.search(text, search_from) or _TIME_RE.search(text)
    hm = (int(m.group(1)), int(m.group(2))) if m else None
    return d, hm


_SECRET_LABEL_RE = re.compile(
    r"(?:"
    r"(?i:\b(?:pnr|booking[ \t]*(?:reference|ref\.?|number|no\.?|code|id)|confirmation[ \t]*(?:number|no\.?|code|#|id)"
    r"|reservation[ \t]*(?:reference|ref\.?|number|no\.?|code|id)|record[ \t]*locator|order[ \t]*(?:number|no\.?|id)"
    r"|e-?ticket[ \t]*(?:number|no\.?|#)|ticket[ \t]*(?:number|no\.?|#)|itinerary[ \t]*(?:number|no\.?|#)"
    r"|transaction[ \t]*(?:id|no\.?|number)|payment[ \t]*(?:id|ref(?:erence)?)|pin[ \t]*code"
    r"|(?:access|check-?in|door|entry|secret)[ \t]*code|passcode|password)"
    r"|订单号|订单编号|确认号|确认码|预订号|预订编号|票号|电子客票号|取票码|入住码|门禁码|密码)"
    r"(?:[ \t]*\([^)\n]{0,12}\))?[ \t]*[:：#]?[ \t]*"
    r"|(?i:\b(?:e-?ticket|pin|confirmation|reservation|ref\.?)\b|电子客票)(?:[ \t]*\([^)\n]{0,12}\))?[ \t]*[:：#][ \t]*"
    r")(?P<v>[A-Za-z0-9][A-Za-z0-9\-]{3,})"
)
_BOOKING_REF_LABEL_RE = re.compile(
    r"(?:"
    r"(?i:\b(?:pnr|booking[ \t]*(?:reference|ref\.?|number|no\.?|code|id)|confirmation[ \t]*(?:number|no\.?|code|#|id)"
    r"|reservation[ \t]*(?:reference|ref\.?|number|no\.?|code|id)|record[ \t]*locator|order[ \t]*(?:number|no\.?|id))"
    r"|订单号|订单编号|确认号|确认码|预订号|预订编号)"
    r"(?:[ \t]*\([^)\n]{0,12}\))?[ \t]*[:：#]?[ \t]*"
    r"|(?i:\b(?:confirmation|reservation|ref\.?)\b)(?:[ \t]*\([^)\n]{0,12}\))?[ \t]*[:：#][ \t]*"
    r")(?P<v>[A-Za-z0-9][A-Za-z0-9\-]{3,})"
)
_ETICKET_NUM_RE = re.compile(r"(?i)(?:\be-?ticket\b|电子客票)[ \t]+(?P<v>\d{3}-\d{6,13}|\d{9,15})\b")
_ISO_DATE_TOKEN_RE = re.compile(r"^20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}$")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_LONG_DIGITS_RE = re.compile(r"(?<![\d.:\-])\d{9,}(?![\d.:\-])")
_SECRET_STOPWORDS = {
    "confirmed", "confirmation", "pending", "cancelled", "canceled", "booked", "received",
    "completed", "successful", "approved", "verified", "valid", "invalid", "none", "null",
    "hotel", "hostel", "flight", "stay", "room", "night", "nights", "guest", "guests",
    "adult", "adults", "total", "price", "amount", "paid", "unpaid", "free", "email",
    "receipt", "itinerary", "summary", "details", "property", "arrival", "departure",
    "terminal", "gate", "seat", "class", "economy", "standard", "single", "double", "twin",
    "please", "thank", "thanks", "online", "card", "cash", "credit", "debit", "status",
    "tokyo", "shanghai", "osaka", "kyoto", "japan", "china", "airport", "station",
}
_SCRUB_TRUNCATE_RE = re.compile(
    r"[\(\[\{（【\-–—|/,;:\s]*(?:"
    r"(?i:\b(?:pnr|booking[ \t]*(?:ref(?:erence)?|number|no\.?|code|id|#)"
    r"|confirmation[ \t]*(?:number|no\.?|code|#|id|(?=[ \t]*[:：]))"
    r"|reservation[ \t]*(?:reference|ref\.?|number|no\.?|code|id|#|(?=[ \t]*[:：]))"
    r"|record[ \t]*locator|order[ \t]*(?:number|no\.?|id|#)"
    r"|e-?ticket(?:[ \t]*(?:number|no\.?|#|(?=[ \t]*[:：])))"
    r"|ticket[ \t]*(?:number|no\.?|#)|itinerary[ \t]*(?:number|no\.?|#)"
    r"|transaction[ \t]*(?:id|no\.?|number)|payment[ \t]*(?:id|ref(?:erence)?)"
    r"|pin(?:[ \t]*code|(?=[ \t]*[:：#]))"
    r"|(?:access|check-?in|door|entry|ref(?:erence)?|secret)[ \t]*code"
    r"|(?:ref\.?|code)[ \t]*[:：#]"
    r"|passcode|password|secret|token|guest[ \t]*name|passenger[ \t]*name|phone|tel\.?|mobile)\b)"
    r"|订单号|订单编号|确认号|确认码|预订号|预订编号|票号|电子客票号?|取票码|密码|入住码|门禁码|入住人|乘客|旅客|手机号|电话"
    r")"
)
_AMBIGUOUS_CODE_RE = re.compile(r"\b(?:[A-Z0-9]{6,}|(?=[A-Za-z]*[a-z])(?=[A-Za-z]*[A-Z])[A-Za-z0-9]{6,})\b")


def _is_suspicious_public_code(tok: str) -> bool:
    if len(tok) < 6 or _ISO_DATE_TOKEN_RE.fullmatch(tok):
        return False
    if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
        return True
    transitions = sum(1 for a, b in zip(tok, tok[1:]) if a.isalpha() and b.isalpha() and a.islower() != b.islower())
    return transitions >= 3


def _looks_like_code(v: str) -> bool:
    if _ISO_DATE_TOKEN_RE.fullmatch(v) or v.lower() in _SECRET_STOPWORDS:
        return False
    if any(c.isdigit() for c in v):
        return True
    if len(v) >= 5 and v.isupper():
        return True
    if len(v) >= 5 and any(c.isupper() for c in v) and any(c.islower() for c in v):
        return True
    return False


def _collect_secrets(text: str) -> set[str]:
    secrets: set[str] = set()
    for m in _SECRET_LABEL_RE.finditer(text):
        v = m.group("v")
        if _looks_like_code(v):
            secrets.add(v)
    for m in _ETICKET_NUM_RE.finditer(text):
        secrets.add(m.group("v"))
    secrets.update(_EMAIL_RE.findall(text))
    secrets.update(_URL_RE.findall(text))
    secrets.update(_LONG_DIGITS_RE.findall(text))
    return {s for s in secrets if len(s) >= 4 and not _ISO_DATE_TOKEN_RE.fullmatch(s)}


def _collect_booking_refs(text: str, struct: dict[str, Any] | None) -> list[str]:
    refs: set[str] = set()
    for m in _BOOKING_REF_LABEL_RE.finditer(text):
        v = m.group("v")
        if _looks_like_code(v):
            norm = re.sub(r"[^A-Z0-9]+", "", v.upper())
            if len(norm) >= 4:
                refs.add(norm)
    if struct:
        for fld in struct.get("fields") or []:
            tag = ((fld.get("key") or "") + " " + (fld.get("label") or "")).lower()
            val = str(fld.get("value") or "").strip()
            if val and re.search(r"pnr|booking|confirm|reserv|locator|order|确认|预订|订单", tag):
                if _looks_like_code(val):
                    norm = re.sub(r"[^A-Z0-9]+", "", val.upper())
                    if len(norm) >= 4:
                        refs.add(norm)
    return sorted(refs)


def _hash_booking_refs(etype: str, refs: list[str], public_ci: set[str]) -> list[str]:
    hashes: set[str] = set()
    for r in refs:
        if r.lower() in public_ci:
            continue
        hashes.add("ref:" + _sha256_text(f"{etype}|{r}")[:24])
    return sorted(hashes)


def _scrub(value: str, secrets: set[str], limit: int = 160, *, tainted_out: set[str] | None = None) -> tuple[str, bool]:
    """Sanitize a free-text public field (hotel name / address).

    Immediately truncates at any confirmation / booking / reservation / PNR / code / PII label
    and strips/holds back any suspicious unlabeled confirmation-code tokens so codes can never
    leak into preview or ``trip.json``.
    Returns ``(cleaned_text, was_truncated_or_ambiguous)``.
    """
    flagged = False
    text = value
    m = _SCRUB_TRUNCATE_RE.search(text)
    if m:
        text = text[:m.start()]
        flagged = True
    if _URL_RE.search(text) or _EMAIL_RE.search(text):
        flagged = True
    text = _URL_RE.sub("", text)
    text = _EMAIL_RE.sub("", text)
    for secret in sorted(secrets, key=len, reverse=True):
        if secret and secret in text:
            text = text.replace(secret, "")
            flagged = True
    cleaned = _clip(text, limit)
    # Strip trailing unmatched opening brackets left after truncation
    cleaned = re.sub(r"[\(\[\{（【]+$", "", cleaned).strip(" \t-–—|:：,;")
    if cleaned and _AMBIGUOUS_CODE_RE.search(cleaned):
        suspicious = [tok for tok in _AMBIGUOUS_CODE_RE.findall(cleaned) if _is_suspicious_public_code(tok)]
        if suspicious:
            flagged = True
            for tok in sorted(set(suspicious), key=len, reverse=True):
                if tainted_out is not None:
                    tainted_out.add(tok)
                esc = re.escape(tok)
                # Prefer removing an enclosing parenthetical/bracketed code segment cleanly
                cleaned = re.sub(rf"\s*[\(\[（【][^)\]）】]*?\b{esc}\b[^)\]）】]*[\)\]）】]", "", cleaned)
                cleaned = re.sub(rf"(?:[\s\-–—|/,;:#]*)\b{esc}\b", "", cleaned)
            cleaned = re.sub(r"\(\s*\)|（\s*）|\[\s*\]", "", cleaned)
            cleaned = re.sub(r"[\(\[\{（【]+$", "", _clip(cleaned, limit)).strip(" \t-–—|:：,;")
    return cleaned, flagged


def _redact_obj(obj: Any, secrets: set[str]) -> Any:
    """Defensive leak guard: strip any detected secret from every string in an output object."""
    if not secrets:
        return obj
    if isinstance(obj, dict):
        return {k: _redact_obj(v, secrets) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_obj(v, secrets) for v in obj]
    if isinstance(obj, str):
        out = obj
        for secret in sorted(secrets, key=len, reverse=True):
            if len(secret) >= 4 and secret in out:
                out = out.replace(secret, "***")
        return out
    return obj


_BULLET = r"^\s*[-*•·>]?\s*"
_DEP_LABEL = re.compile(
    _BULLET + r"(?P<new>(?:new|revised|updated|rescheduled)\s+|新的?|变更后的?)?(?:scheduled\s+)?"
    r"(?:departure|departs|depart|departing|dep\.?|起飞|出发)"
    r"(?:\s*(?P<sfx>time|date\s*/\s*time|date|airport|terminal|时间|日期|机场|航站楼))?\s*[:：]\s*(?P<rest>.*)$",
    re.I,
)
_ARR_LABEL = re.compile(
    _BULLET + r"(?P<new>(?:new|revised|updated|rescheduled)\s+|新的?|变更后的?)?(?:scheduled\s+)?"
    r"(?:arrival|arrives|arrive|arriving|arr\.?|到达|抵达)"
    r"(?:\s*(?P<sfx>time|date\s*/\s*time|date|airport|terminal|时间|日期|机场|航站楼))?\s*[:：]\s*(?P<rest>.*)$",
    re.I,
)
_FLIGHT_RE = re.compile(
    r"(?:(?i:\bflight)(?:\s*(?i:no\.?|number|#))?|航班号?)\s*[:：#]?\s*"
    r"(?P<car>[A-Z]{2}|[A-Z]\d|\d[A-Z])\s?-?(?P<num>\d{1,4})(?![\d])"
)
_TERMINAL_RE = re.compile(r"(?i)\bterminal\s*[:：]?\s*(T?\d{1,2}[A-Z]?|[A-Z])\b|\b(T\d{1,2})\b|(T?\d{1,2})\s*号?航站楼")
_ROUTE_RE = re.compile(r"\b([A-Z]{3})\s*(?:→|->|—|–|-|>|to|至)\s*([A-Z]{3})\b")
_IATA_PAREN_RE = re.compile(r"\(([A-Z]{3})\)")
_IATA_BARE_RE = re.compile(r"\b([A-Z]{3})\b")
_NOT_AIRPORTS = {"UTC", "GMT", "PNR", "CNY", "JPY", "USD", "EUR", "GBP", "HKD", "KRW", "THE", "AND", "FOR", "VIA", "PDF", "ETA", "ETD", "STD", "STA", "RMB", "NEW", "YEN"}
_DELAY_RE = re.compile(r"(?i)delay(?:ed)?\s*(?:by\s*)?(?:of\s*)?\+?\s*(\d{1,4})\s*(?:min|mins|minutes|m\b)|延误\s*\+?\s*(\d{1,4})\s*分钟|\+\s*(\d{1,4})\s*min")
_CANCEL_RE = re.compile(
    r"(?i)\b(?:has\s+been|was|is\s+now|been)\s+cancell?ed\b|\b(?:booking|reservation|flight|order|stay)\s+(?:is\s+)?cancell?ed\b"
    r"|\bcancell?ation\s+(?:confirmed|confirmation|notice)\b|已取消|取消成功|航班取消|订单取消"
)
_CHANGE_RE = re.compile(
    r"(?i)\bschedule\s+change\b|\breschedul|\bdelayed\b|\bdelay\s+(?:of|by)\b|\btime\s+change\b|\bnew\s+(?:departure|arrival|time|dates?|check)"
    r"|\brevised\b|\bdates?\s+(?:have\s+been\s+|were\s+)?(?:changed|modified|updated)\b|航班变更|行程变更|已变更|延误|改期|日期已更改"
)
_PAY_AT_RE = re.compile(
    r"(?i)\bpay(?:ment)?\s+(?:at|in)\s+(?:the\s+)?(?:property|hotel|hostel|accommodation|reception|front\s+desk)\b"
    r"|\bpay\s+(?:on|upon)\s+arrival\b|\bno\s+prepayment\b|\bpay\s+when\s+you\s+stay\b|\bpayment\s+(?:is\s+)?due\s+at\s+(?:check-?in|the\s+property)\b"
    r"|到店付|到店支付|前台(?:付款|支付)|现付|入住时(?:付款|支付)|无需预付"
)
_PREAUTH_RE = re.compile(r"(?i)\bpre-?authori[sz](?:ation|ed)\b|\bauthori[sz]ation\s+hold\b|\bdeposit\s+hold\b|\bhold\s+on\s+your\s+card\b|预授权|冻结")
_FULL_PAID_RE = re.compile(
    r"(?i)\bpaid\s+in\s+full\b|\bpayment\s+(?:received|successful|confirmed|completed)\b"
    r"|\bfully\s+paid\b|\bprepaid\b|\bcharged\s+to\s+your\s+(?:card|account)\b|\byou(?:'ve|\s+have)\s+been\s+charged\b"
    r"|已支付|已付款|付款成功|支付成功|已全额付款"
)
_PAID_AMOUNT_LINE_RE = re.compile(
    r"(?i)\b(?:amount\s+paid|total\s+paid|paid\s+amount|paid\s+today|paid\s+now|paid\s+in\s+full"
    r"|prepaid(?:\s+amount)?|charged(?:\s+amount)?|payment\s+(?:received|amount)|already\s+paid|paid)\b"
    r"|实付(?:金额)?|已付(?:金额)?|已支付(?:金额)?|实际支付|扣款(?:金额)?"
)
_UNPAID_DUE_LINE_RE = re.compile(
    r"(?i)\b(?:to\s+be\s+paid|remaining(?:\s+balance)?|balance\s+due|amount\s+due|total\s+due"
    r"|payable|due\s+at|not\s+paid|unpaid|pay\s+at)\b|待付|应付|未付|到店付|余额"
)
_PAYABLE_LINE_RE = re.compile(
    r"(?i)\b(?:total(?:\s+(?:price|amount|cost|fare|due|charges?|paid))?|grand\s+total"
    r"|amount\s+due|payable|price|fare|room\s+rate|cost|balance\s+due)\b|总价|总额|合计|应付|房费|票价|金额"
)
_CLAUSE_SPLIT_RE = re.compile(r"\s*[;|；]\s*|,\s+(?=(?i:amount|total|paid|balance|due|price|实付|已付|应付|总价))")
_NOT_CHARGED_RE = re.compile(r"(?i)\b(?:won't|will\s+not|haven't|have\s+not|not)\s+(?:yet\s+)?(?:be(?:en)?\s+)?charged\b|\bno\s+charge\b")
_QUOTE_ONLY_RE = re.compile(
    r"(?i)\b(?:price\s+quote|quotation|quote\s+only|fare\s+quote|rate\s+quote|hotel\s+quote"
    r"|not\s+(?:yet\s+)?(?:confirmed|booked)|unconfirmed|booking\s+inquiry|enquiry|inquiry"
    r"|wish\s*list|saved\s+(?:search|itinerary|trip)|price\s+alert|estimate(?:d)?\s+(?:price|total))\b"
    r"|报价单?|仅报价|价格参考|待下单|未确认|未预订|询价|心愿单|收藏夹|降价提醒"
)
_STRONG_CONFIRMED_RE = re.compile(
    r"(?i)\b(?:e-?ticket\s*(?:number|no\.?|#|issued)|itinerary\s+receipt|boarding\s+pass"
    r"|booking\s*(?:ref(?:erence)?|number|no\.?|code|id)|reservation\s*(?:number|no\.?|code|id)"
    r"|record\s*locator|pnr|order\s*(?:number|no\.?|id)|paid\s+in\s+full"
    r"|payment\s+(?:received|confirmed|successful|completed)|total\s+paid|amount\s+paid)\b"
    r"|已出票|出票成功|确认号|确认码|订单号|订单编号|预订号|预订编号|预订成功|下单成功|已付款|已支付|付款成功|支付成功"
)
_WEAK_CONFIRMED_RE = re.compile(
    r"(?i)(?<!not\s)(?<!not\syet\s)(?<!un)\b(?:confirmed|booked)\b"
    r"|\bconfirmation\b(?!\s+(?:pending|required|needed))"
    r"|\b(?:receipt|invoice|prepaid)\b"
    r"|\bpay(?:ment)?\s+(?:at|in)\s+(?:the\s+)?(?:property|hotel|hostel|accommodation)\b"
    r"|\bpre-?authori[sz]"
    r"|已确认|确认单|行程单|登机牌|到店付|到店支付|预授权"
)
_AMOUNT_LABEL_RE = re.compile(r"(?i)total|amount|price|charged|paid|总价|总额|金额|合计|实付|应付|房费|票价")
_MONEY_RE = re.compile(
    r"(?P<c1>JP¥|CN¥|RMB|[A-Z]{3}|[¥￥$€£])\s*(?P<n1>\d[\d,]*(?:\.\d{1,2})?)"
    r"|(?P<n2>\d[\d,]*(?:\.\d{1,2})?)\s*(?P<c2>RMB|[A-Z]{3}(?![A-Za-z])|元|円|日元|(?i:yen)\b)"
)
_FREE_CANCEL_RE = re.compile(
    r"(?i)(?:free\s+cancell?ation|cancel\s+(?:for\s+free|free\s+of\s+charge))\s*(?:until|before|by)?\s*[:：]?\s*(?P<rest>.*)$"
    r"|免费取消(?:截止)?(?:时间|日期)?\s*[:：]?\s*(?P<rest2>.*)$"
)
_HOTEL_LABEL = re.compile(
    _BULLET + r"(?:hotel|hostel|property|accommodation|guest\s*house|ryokan|capsule\s+hotel|酒店|旅馆|青旅|青年旅舍|住宿|民宿)"
    r"(?:\s*(?:name|名称))?\s*[:：]\s*(?P<rest>.+)$",
    re.I,
)
_HOTEL_SUBJECT_RE = re.compile(r"(?i)(?:confirmed|confirmation|reservation|booking|quote|quotation)\s+(?:at|for)\s+(?P<n>[^|\n\-–—]{3,80})")
_CHECKIN_LABEL = re.compile(
    _BULLET + r"(?P<new>(?:new|revised|updated)\s+|新的?|变更后的?)?(?:check[\s-]?in|arrival\s+date|入住)"
    r"(?:\s*(?:date|time|日期|时间))?\s*[:：]?\s*(?P<rest>.*)$",
    re.I,
)
_CHECKOUT_LABEL = re.compile(
    _BULLET + r"(?P<new>(?:new|revised|updated)\s+|新的?|变更后的?)?(?:check[\s-]?out|departure\s+date|退房|离店)"
    r"(?:\s*(?:date|time|日期|时间))?\s*[:：]?\s*(?P<rest>.*)$",
    re.I,
)
_ADDRESS_LABEL = re.compile(_BULLET + r"(?:address|地址|酒店地址)\s*[:：]\s*(?P<rest>.+)$", re.I)


def _valid_iata(code: str) -> bool:
    return code not in _NOT_AIRPORTS and time_calc.lookup_airport(code) is not None


def _find_iata(text: str) -> str:
    for m in _IATA_PAREN_RE.finditer(text):
        if _valid_iata(m.group(1)):
            return m.group(1)
    for m in _IATA_BARE_RE.finditer(text):
        if _valid_iata(m.group(1)):
            return m.group(1)
    return ""


_VALID_TERMINAL_RE = re.compile(r"^(?:T?\d{1,2}[A-Z]?|[A-Z])$")


def _norm_terminal(value: str) -> str:
    v = str(value or "").strip().upper().replace(" ", "")
    if not v or not _VALID_TERMINAL_RE.fullmatch(v):
        return ""
    if v.isdigit():
        return f"T{int(v)}"
    return v


def _find_terminal(text: str) -> str:
    m = _TERMINAL_RE.search(text)
    if not m:
        return ""
    return _norm_terminal(next(g for g in m.groups() if g))


def _labelled(lines: list[str], pattern: re.Pattern[str]) -> list[tuple[bool, str, str]]:
    out: list[tuple[bool, str, str]] = []
    for line in lines:
        m = pattern.match(line)
        if m:
            out.append((bool(m.groupdict().get("new")), (m.groupdict().get("sfx") or "").lower(), m.group("rest") or ""))
    if any(is_new for is_new, _, _ in out):
        out = [row for row in out if row[0]]
    return out


def _currency_from_token(tok: str, text: str) -> str:
    tok = tok.strip()
    upper = tok.upper()
    if upper in ("RMB", "CN¥", "元"):
        return "CNY"
    if upper in ("JP¥", "円", "日元", "YEN"):
        return "JPY"
    if tok == "$":
        return "USD"
    if tok == "€":
        return "EUR"
    if tok == "£":
        return "GBP"
    if tok in ("¥", "￥"):
        if re.search(r"JPY|円|日元", text):
            return "JPY"
        if re.search(r"CNY|RMB|人民币|元", text):
            return "CNY"
        return "CNY" if re.search(r"[\u4e00-\u9fff]", text) and not re.search(r"[\u3040-\u30ff]", text) else "JPY"
    return upper if upper in _KNOWN_CURRENCIES else ""


def _to_minor(number: str, currency: str) -> int | None:
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation:
        return None
    factor = MINOR_UNITS.get(currency, 100)
    return int((value * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


_LABEL_BOUNDARY_RE = re.compile(r"[\(\)\[\]（）【】,，;；|/\—–·]")


def _adjacent_label(line: str, start: int, end: int, prev_end: int, next_start: int) -> str:
    """Return the label immediately governing the money token at ``line[start:end]``."""
    raw_pre = line[prev_end:start]
    segs = [s.strip() for s in _LABEL_BOUNDARY_RE.split(raw_pre) if s.strip()]
    for seg in reversed(segs):
        if _AMOUNT_LABEL_RE.search(seg) or _UNPAID_DUE_LINE_RE.search(seg):
            return seg
    if segs:
        # Check entire raw_pre only when no closer boundary segment held a label and no prior money matched
        if prev_end == 0 and (_AMOUNT_LABEL_RE.search(raw_pre) or _UNPAID_DUE_LINE_RE.search(raw_pre)):
            return raw_pre.strip()
    # Postfix form like "CNY 0 paid" or "¥100 已付"
    raw_post = line[end:next_start]
    post_seg = _LABEL_BOUNDARY_RE.split(raw_post, 1)[0].strip()
    if post_seg and (_AMOUNT_LABEL_RE.search(post_seg) or _UNPAID_DUE_LINE_RE.search(post_seg)):
        return post_seg
    return ""


def _find_amounts(lines: list[str], full_text: str) -> dict[str, Any]:
    """Separately extract explicit paid amount (preserving 0!) and payable total.

    Each monetary token is bound strictly to its immediately adjacent label so same-line
    combinations like ``Total: CNY 100 (Amount paid: CNY 0)`` never misclassify ``Total`` as paid.
    """
    paid_cands: list[tuple[int, int, str]] = []
    payable_cands: list[tuple[int, int, str]] = []
    for line in lines:
        matches = list(_MONEY_RE.finditer(line))
        if not matches:
            continue
        for idx, m in enumerate(matches):
            prev_end = matches[idx - 1].end() if idx > 0 else 0
            next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(line)
            label = _adjacent_label(line, m.start(), m.end(), prev_end, next_start)
            if not label:
                continue
            tok = m.group("c1") or m.group("c2") or ""
            num = m.group("n1") or m.group("n2") or ""
            cur = _currency_from_token(tok, full_text)
            if not cur or not num:
                continue
            minor = _to_minor(num, cur)
            if minor is None or minor < 0:
                continue
            is_unpaid = bool(_UNPAID_DUE_LINE_RE.search(label))
            is_paid = bool(_PAID_AMOUNT_LINE_RE.search(label)) and not is_unpaid
            is_payable = bool(_PAYABLE_LINE_RE.search(label))
            if is_paid:
                prio = 2 if re.search(r"(?i)amount\s+paid|total\s+paid|paid\s+amount|paid\s+today|paid\s+now|charged|实付|已付|已支付", label) else 1
                paid_cands.append((prio, minor, cur))
                if is_payable and minor > 0 and re.search(r"(?i)total|总价|合计|总额", label):
                    payable_cands.append((2, minor, cur))
            elif is_payable or is_unpaid:
                if minor > 0:
                    prio = 2 if re.search(r"(?i)\btotal\b|grand\s+total|amount\s+due|payable|总价|合计|总额|应付", label) and not re.search(r"(?i)balance\s+due|remaining", label) else 1
                    payable_cands.append((prio, minor, cur))
    # Conservative tie-break: at equal priority, explicit 0 paid wins over ambiguous positive
    paid_best = max(paid_cands, key=lambda c: (c[0], 1 if c[1] == 0 else 0)) if paid_cands else None
    payable_best = max(payable_cands, key=lambda c: c[0]) if payable_cands else None
    return {
        "paid_amount_minor": paid_best[1] if paid_best else None,
        "paid_currency": paid_best[2] if paid_best else "",
        "payable_amount_minor": payable_best[1] if payable_best else None,
        "payable_currency": payable_best[2] if payable_best else "",
    }


def _detect_payment(text: str, amounts: dict[str, Any]) -> tuple[str, int | None, str]:
    """Return ``(payment_state, effective_paid_minor, effective_paid_currency)``.

    Explicit ``paid_amount_minor == 0`` is NEVER discarded and NEVER falls back to payable total.
    """
    pay_at = bool(_PAY_AT_RE.search(text))
    preauth = bool(_PREAUTH_RE.search(text))
    full_paid = bool(_FULL_PAID_RE.search(text))
    if full_paid and _NOT_CHARGED_RE.search(text) and not re.search(r"(?i)paid\s+in\s+full|已全额付款", text):
        full_paid = False

    paid_minor = amounts["paid_amount_minor"]
    paid_cur = amounts["paid_currency"]
    payable_minor = amounts["payable_amount_minor"]
    payable_cur = amounts["payable_currency"]

    if pay_at:
        # Invariant: pay-at-property NEVER becomes an automatic paid expense
        if paid_minor == 0:
            return "pay_at_property", 0, paid_cur
        return "pay_at_property", None, ""
    if paid_minor is not None:
        if paid_minor == 0:
            return ("preauth" if preauth else "unknown"), 0, paid_cur
        return "paid", paid_minor, paid_cur
    if preauth and not full_paid:
        return "preauth", None, ""
    if full_paid:
        if payable_minor is not None and payable_minor > 0 and payable_cur:
            return "paid", payable_minor, payable_cur
        return "paid", None, ""
    return "unknown", None, ""


def _detect_status(text: str, kind: str) -> str:
    if kind == "pkpass":
        return "booked"
    if _CANCEL_RE.search(text):
        return "cancelled"
    if _CHANGE_RE.search(text):
        return "changed"
    if _QUOTE_ONLY_RE.search(text) and not _STRONG_CONFIRMED_RE.search(text):
        return "planned"
    if _STRONG_CONFIRMED_RE.search(text) or _WEAK_CONFIRMED_RE.search(text):
        return "booked"
    return "planned"


def _iso_local(d: date, hm: tuple[int, int], iata: str) -> tuple[str, str]:
    res = time_calc.parse_local_datetime(f"{d.isoformat()}T{hm[0]:02d}:{hm[1]:02d}", None, iata=iata or None)
    tz_name = time_calc.airport_timezone(iata) or res.tz_name or ""
    if res.ok and res.local_dt is not None and res.local_dt.tzinfo is not None:
        return res.local_dt.isoformat(timespec="minutes"), tz_name
    return f"{d.isoformat()}T{hm[0]:02d}:{hm[1]:02d}", tz_name


def _parse_iso_any(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _deadline_text(rest: str) -> str:
    d, hm = _find_dt(rest)
    if not d:
        return ""
    return f"{d.isoformat()}T{hm[0]:02d}:{hm[1]:02d}" if hm else d.isoformat()


def _extract_flight(text: str, lines: list[str], struct: dict[str, Any] | None) -> dict[str, Any] | None:
    carrier = flight_no = ""
    dep_iata = arr_iata = dep_term = arr_term = ""
    dep_d: date | None = None
    dep_hm = arr_hm = None
    arr_d: date | None = None
    dep_iso_direct = arr_iso_direct = ""

    if struct:
        for fld in struct.get("fields") or []:
            key = (fld.get("key") or "").lower()
            label = (fld.get("label") or "").lower()
            val = fld.get("value") or ""
            tag = key + " " + label
            if not carrier:
                m = re.fullmatch(r"\s*([A-Z]{2}|[A-Z]\d|\d[A-Z])\s?-?(\d{1,4})\s*", val)
                if m and re.search(r"flight|航班", tag):
                    carrier, flight_no = m.group(1), str(int(m.group(2)))
            if re.search(r"\b(origin|from|depart\w*|dep)\b|出发|起飞", tag) and not re.search(r"time|date|terminal|gate", tag):
                code = _find_iata(val) if len(val) != 3 else (val.upper() if _valid_iata(val.upper()) else "")
                if code and not dep_iata:
                    dep_iata = code
            elif re.search(r"\b(destination|to|arriv\w*|arr)\b|到达|目的", tag) and not re.search(r"time|date|terminal|gate", tag):
                code = _find_iata(val) if len(val) != 3 else (val.upper() if _valid_iata(val.upper()) else "")
                if code and not arr_iata:
                    arr_iata = code
            if re.search(r"terminal|航站楼", tag):
                term = _norm_terminal(re.sub(r"(?i)terminal", "", val))
                if re.search(r"arr|到达", tag):
                    arr_term = arr_term or term
                else:
                    dep_term = dep_term or term
            if re.search(r"depart\w*\s*time|departs|departure|std|起飞时间", tag) and _parse_iso_any(val):
                dep_iso_direct = dep_iso_direct or val
            if re.search(r"arriv\w*\s*time|arrives|arrival|sta|到达时间", tag) and _parse_iso_any(val):
                arr_iso_direct = arr_iso_direct or val

    if not carrier:
        m = _FLIGHT_RE.search(text)
        if m:
            carrier, flight_no = m.group("car"), str(int(m.group("num")))
    if not carrier:
        return None

    dep_rows = _labelled(lines, _DEP_LABEL)
    arr_rows = _labelled(lines, _ARR_LABEL)
    for _, sfx, rest in dep_rows:
        if sfx in ("terminal", "航站楼"):
            dep_term = dep_term or _norm_terminal(rest.split()[0] if rest.split() else "")
            continue
        d, hm = _find_dt(rest)
        dep_d = dep_d or d
        dep_hm = dep_hm or hm
        dep_iata = dep_iata or _find_iata(rest)
        dep_term = dep_term or _find_terminal(rest)
    for _, sfx, rest in arr_rows:
        if sfx in ("terminal", "航站楼"):
            arr_term = arr_term or _norm_terminal(rest.split()[0] if rest.split() else "")
            continue
        d, hm = _find_dt(rest)
        arr_d = arr_d or d
        arr_hm = arr_hm or hm
        arr_iata = arr_iata or _find_iata(rest)
        arr_term = arr_term or _find_terminal(rest)
    if not (dep_iata and arr_iata):
        for m in _ROUTE_RE.finditer(text):
            if _valid_iata(m.group(1)) and _valid_iata(m.group(2)):
                dep_iata = dep_iata or m.group(1)
                arr_iata = arr_iata or m.group(2)
                break
    if not (dep_iata and arr_iata) or dep_iata == arr_iata:
        return None

    dep_local = arr_local = ""
    dep_tz = time_calc.airport_timezone(dep_iata) or ""
    arr_tz = time_calc.airport_timezone(arr_iata) or ""
    if dep_iso_direct:
        dt = _parse_iso_any(dep_iso_direct)
        if dt is not None:
            if dt.tzinfo is not None and dep_tz:
                dt = dt.astimezone(time_calc.parse_timezone(dep_tz, allow_iata=False) or dt.tzinfo)
            dep_d, dep_hm = dt.date(), (dt.hour, dt.minute)
    if arr_iso_direct:
        dt = _parse_iso_any(arr_iso_direct)
        if dt is not None:
            if dt.tzinfo is not None and arr_tz:
                dt = dt.astimezone(time_calc.parse_timezone(arr_tz, allow_iata=False) or dt.tzinfo)
            arr_d, arr_hm = dt.date(), (dt.hour, dt.minute)
    if dep_d is None and struct and struct.get("relevant_date"):
        rd = _parse_iso_any(struct["relevant_date"])
        if rd is not None:
            if rd.tzinfo is not None and dep_tz:
                rd = rd.astimezone(time_calc.parse_timezone(dep_tz, allow_iata=False) or rd.tzinfo)
            dep_d = rd.date()  # boarding-time relevantDate: use the DATE only, never as departure time
    if dep_d is None:
        found = _find_date(text)
        dep_d = found[0] if found else None
    if dep_d is None:
        return None
    if dep_hm:
        dep_local, dep_tz = _iso_local(dep_d, dep_hm, dep_iata)
    if arr_hm:
        arr_local, arr_tz = _iso_local(arr_d or dep_d, arr_hm, arr_iata)
        if not arr_d and dep_local:
            a_dt, d_dt = _parse_iso_any(arr_local), _parse_iso_any(dep_local)
            if a_dt and d_dt and a_dt.tzinfo and d_dt.tzinfo and a_dt <= d_dt:
                arr_local, arr_tz = _iso_local(dep_d + timedelta(days=1), arr_hm, arr_iata)

    free_cancel = ""
    for line in lines:
        m = _FREE_CANCEL_RE.search(line)
        if m:
            free_cancel = _deadline_text(m.group("rest") or m.group("rest2") or "")
            if free_cancel:
                break
    delay = None
    m = _DELAY_RE.search(text)
    if m:
        delay = int(next(g for g in m.groups() if g))
    return {
        "type": "flight",
        "carrier": carrier,
        "flight_no": flight_no,
        "dep_iata": dep_iata,
        "arr_iata": arr_iata,
        "dep_date": dep_d.isoformat(),
        "dep_local": dep_local,
        "dep_tz": dep_tz,
        "arr_local": arr_local,
        "arr_tz": arr_tz,
        "dep_terminal": dep_term,
        "arr_terminal": arr_term,
        "free_cancel_until": free_cancel,
        "delay_min": delay,
    }


def _extract_stay(text: str, lines: list[str], secrets: set[str]) -> dict[str, Any] | None:
    name = ""
    raw_name_present = False
    scrub_warnings: list[str] = []
    for line in lines:
        m = _HOTEL_LABEL.match(line)
        if m:
            raw_name_present = True
            name, flagged = _scrub(m.group("rest"), secrets, 120, tainted_out=secrets)
            if flagged:
                scrub_warnings.append("住宿名称字段含确认码或疑似敏感标签，已自动截断/移除脱敏，请人工复核确认。")
            if name:
                break
    if not name:
        m = _HOTEL_SUBJECT_RE.search(lines[0] if lines else "")
        if m:
            raw_name_present = True
            name, flagged = _scrub(m.group("n"), secrets, 120, tainted_out=secrets)
            if flagged:
                scrub_warnings.append("邮件主题中的住宿名称含确认码或疑似敏感标签，已自动截断/移除脱敏，请人工复核确认。")
    ci_rows = _labelled(lines, _CHECKIN_LABEL)
    co_rows = _labelled(lines, _CHECKOUT_LABEL)
    ci_d = co_d = None
    ci_hm = co_hm = None
    for _, _, rest in ci_rows:
        d, hm = _find_dt(rest)
        ci_d = ci_d or d
        ci_hm = ci_hm or hm
    for _, _, rest in co_rows:
        d, hm = _find_dt(rest)
        co_d = co_d or d
        co_hm = co_hm or hm
    if not name and raw_name_present and ci_d and co_d and co_d > ci_d:
        name = "待核对住宿（原名称含疑似确认码已拦截）"
        scrub_warnings.append("原住宿名称仅含疑似确认码无法安全分离，已用占位名替代，请人工复核。")
    if not (name and ci_d and co_d) or co_d <= ci_d:
        return None
    address = ""
    for line in lines:
        m = _ADDRESS_LABEL.match(line)
        if m:
            address, flagged = _scrub(m.group("rest"), secrets, 160, tainted_out=secrets)
            if flagged:
                scrub_warnings.append("住宿地址字段含门禁/确认码等敏感标签，已自动截断/移除脱敏，请人工复核确认。")
            break
    free_cancel = ""
    for line in lines:
        m = _FREE_CANCEL_RE.search(line)
        if m:
            free_cancel = _deadline_text(m.group("rest") or m.group("rest2") or "")
            if free_cancel:
                break
    return {
        "type": "stay",
        "name": name,
        "norm_name": _norm_name(name),
        "check_in_date": ci_d.isoformat(),
        "check_out_date": co_d.isoformat(),
        "check_in_time": f"{ci_hm[0]:02d}:{ci_hm[1]:02d}" if ci_hm else "",
        "check_out_time": f"{co_hm[0]:02d}:{co_hm[1]:02d}" if co_hm else "",
        "address": address,
        "free_cancel_until": free_cancel,
        "_warnings": scrub_warnings,
    }


def parse_voucher_bytes(data: bytes, kind: str) -> dict[str, Any]:
    """Parse raw voucher bytes (``eml`` | ``pdf`` | ``pkpass``) into sanitized extracted fields.

    Returns ``{"extracted": {...}, "secret_count": int}`` plus an internal ``_secrets`` set
    (callers must never serialize it).
    """
    struct = None
    if kind == "eml":
        text = _parse_eml(data)
    elif kind == "pdf":
        text = _parse_pdf(data)
    elif kind == "pkpass":
        text, struct = _parse_pkpass(data)
    else:
        raise BookingImportError("不支持的确认单类型（仅支持 .eml / .pdf / .pkpass / Gmail 载荷 JSON）。", code="UNSUPPORTED_VOUCHER")
    return _extract_all(text, struct, kind)


def _public_non_secret_tokens(extracted: dict[str, Any]) -> set[str]:
    """Tokens that are legitimate public schedule fields and must never be redacted as secrets."""
    tokens: set[str] = set()
    if extracted.get("type") == "flight":
        car = str(extracted.get("carrier") or "").strip().upper()
        fno = str(extracted.get("flight_no") or "").strip()
        if car and fno:
            des = _flight_designator(car, fno)
            tokens.update({des, f"{car}{fno}", f"{car}-{fno}"})
            if fno.isdigit():
                num = int(fno)
                for width in (3, 4):
                    tokens.add(f"{car}{num:0{width}d}")
                    tokens.add(f"{car}-{num:0{width}d}")
        dep_iata = str(extracted.get("dep_iata") or "").strip().upper()
        arr_iata = str(extracted.get("arr_iata") or "").strip().upper()
        if dep_iata and arr_iata:
            tokens.update({f"{dep_iata}-{arr_iata}", f"{dep_iata}{arr_iata}"})
        for key in ("dep_date", "dep_local", "arr_local", "free_cancel_until"):
            val = str(extracted.get(key) or "").strip()
            if val:
                tokens.add(val)
                if len(val) >= 10:
                    tokens.add(val[:10])
    elif extracted.get("type") == "stay":
        for key in ("check_in_date", "check_out_date", "free_cancel_until"):
            val = str(extracted.get(key) or "").strip()
            if val:
                tokens.add(val)
                if len(val) >= 10:
                    tokens.add(val[:10])
    return {t.lower() for t in tokens if t}


def _extract_all(text: str, struct: dict[str, Any] | None, kind: str) -> dict[str, Any]:
    secrets = _collect_secrets(text)
    raw_refs = _collect_booking_refs(text, struct)
    if struct:
        secrets |= set(struct.get("secrets") or set())
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    extracted = _extract_flight(text, lines, struct)
    if extracted is None:
        extracted = _extract_stay(text, lines, secrets)
    if extracted is None:
        raise BookingImportError("未能从确认单中识别出航班（航班号 + 起降机场 + 日期）或住宿（名称 + 入住/退房日期）。", code="UNRECOGNIZED_VOUCHER")
    public_ci = _public_non_secret_tokens(extracted)
    secrets = {s for s in secrets if s.lower() not in public_ci and not _ISO_DATE_TOKEN_RE.fullmatch(s)}
    ref_hashes = _hash_booking_refs(extracted["type"], raw_refs, public_ci)
    status = _detect_status(text, kind)
    if kind == "pkpass":
        payment_state = "unknown"  # boarding pass proves nothing about money
        paid_minor, paid_cur = None, ""
        payable_minor, payable_cur = None, ""
    else:
        amounts = _find_amounts(lines, text)
        payment_state, paid_minor, paid_cur = _detect_payment(text, amounts)
        payable_minor, payable_cur = amounts["payable_amount_minor"], amounts["payable_currency"]
        if status == "planned" and payment_state == "paid":
            # A real paid receipt with explicit paid evidence confirms the booking
            status = "booked"
    if paid_minor is not None:
        compat_amount, compat_currency = paid_minor, paid_cur
    else:
        compat_amount, compat_currency = payable_minor, payable_cur
    extracted["status"] = status
    extracted["payment_state"] = payment_state
    extracted["paid_amount_minor"] = paid_minor
    extracted["paid_currency"] = paid_cur
    extracted["payable_amount_minor"] = payable_minor
    extracted["payable_currency"] = payable_cur
    extracted["amount_minor"] = compat_amount
    extracted["currency"] = compat_currency
    return {
        "extracted": extracted,
        "secret_count": len(secrets),
        "ref_hashes": ref_hashes,
        "_secrets": secrets,
    }


# --------------------------------------------------------------------------------------
# Source loading
# --------------------------------------------------------------------------------------
_GMAIL_ID_RE = re.compile(r"^[A-Za-z0-9_\-.<>@+=]{1,256}$")


def _load_source(trip_dir: Path, file_path: Any, gmail_payload_path: Any, allow_cache: bool) -> dict[str, Any]:
    if bool(file_path) == bool(gmail_payload_path):
        raise BookingImportError("必须且只能指定一个确认单来源：file_path 或 gmail_payload_path。", code="BAD_ARGUMENTS")
    src_path = _guard_private_input(file_path or gmail_payload_path, trip_dir, allow_cache)
    limit = MAX_GMAIL_PAYLOAD_BYTES if gmail_payload_path else MAX_VOUCHER_BYTES
    try:
        size = src_path.stat().st_size
        if size > limit:
            raise OversizedVoucherError("确认单文件超过安全大小上限。")
        data = src_path.read_bytes()
    except OversizedVoucherError:
        raise
    except OSError:
        raise BookingImportError("确认单文件无法读取。", code="READ_FAILED") from None
    if len(data) > limit:
        raise OversizedVoucherError("确认单文件超过安全大小上限。")
    source_sha = _sha256_bytes(data)

    if gmail_payload_path:
        try:
            payload = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            raise CorruptVoucherError("Gmail 载荷不是有效 JSON。") from None
        if not isinstance(payload, dict):
            raise CorruptVoucherError("Gmail 载荷结构无效。")
        msg_id = str(payload.get("message_id") or "").strip()
        body = payload.get("body_text")
        if not msg_id or not _GMAIL_ID_RE.fullmatch(msg_id) or not isinstance(body, str) or not body.strip():
            raise CorruptVoucherError("Gmail 载荷缺少有效的 message_id 或 body_text。")
        attachments = payload.get("attachments_meta") or []
        if not isinstance(attachments, list) or len(attachments) > 50:
            raise CorruptVoucherError("Gmail 载荷的 attachments_meta 结构无效。")
        raw_sha = _sha256_text(body)
        declared = str(payload.get("raw_sha256") or "").strip().lower()
        if declared and declared != raw_sha and not re.fullmatch(r"[0-9a-f]{64}", declared):
            raise CorruptVoucherError("Gmail 载荷的 raw_sha256 格式无效。")
        bound_sha = declared or raw_sha
        if re.search(r"(?i)<(?:html|body|div|table|p|br)\b", body):
            body = _html_to_text(body)
        text = (str(payload.get("subject") or "") + "\n" + body)[:MAX_TEXT_CHARS]
        parsed = _extract_all(text, None, "gmail")
        parsed["_secrets"] |= {str(payload.get("from") or "")} - {""}
        return {
            "kind": "gmail",
            "source_key": f"gmail:{msg_id}",
            "source_ref": "gmail:" + _sha256_text(msg_id)[:16],
            "source_sha256": source_sha,
            "raw_sha256": bound_sha,
            "gmail_msg_id": msg_id,
            **parsed,
        }

    ext = src_path.suffix.lower()
    kind = {".eml": "eml", ".pdf": "pdf", ".pkpass": "pkpass"}.get(ext)
    if not kind:
        raise BookingImportError("不支持的确认单类型（仅支持 .eml / .pdf / .pkpass / Gmail 载荷 JSON）。", code="UNSUPPORTED_VOUCHER")
    parsed = parse_voucher_bytes(data, kind)
    return {
        "kind": kind,
        "source_key": f"sha256:{source_sha}",
        "source_ref": "sha256:" + source_sha[:16],
        "source_sha256": source_sha,
        "raw_sha256": source_sha,
        "gmail_msg_id": "",
        **parsed,
    }


# --------------------------------------------------------------------------------------
# Dedup & planning
# --------------------------------------------------------------------------------------
def _flight_designator(carrier: Any, flight_no: Any) -> str:
    car = str(carrier or "").strip().upper().replace(" ", "")
    fno = str(flight_no or "").strip().upper().replace(" ", "").replace("-", "")
    if car and fno.startswith(car):
        fno = fno[len(car):]
    elif not car:
        m = re.match(r"^([A-Z]{2}|[A-Z]\d|\d[A-Z])(\d+)", fno)
        if m:
            car, fno = m.group(1), m.group(2)
    m = re.match(r"\d+", fno)
    return f"{car}{int(m.group(0))}" if (car and m) else ""


def _business_key(ext: dict[str, Any]) -> str:
    if ext["type"] == "flight":
        return f"flight:{_flight_designator(ext['carrier'], ext['flight_no'])}:{ext['dep_date']}:{ext['dep_iata']}-{ext['arr_iata']}"
    return f"hotel:{ext['norm_name']}:{ext['check_in_date']}:{ext['check_out_date']}"


def _instant(value: Any, tz: Any = None, iata: Any = None) -> datetime | None:
    if not value:
        return None
    res = time_calc.parse_local_datetime(value, tz or None, iata=iata or None)
    if res.ok and res.utc_dt is not None:
        return res.utc_dt
    return None


def _local_date(value: Any, tz: Any = None, iata: Any = None) -> str:
    if not value:
        return ""
    res = time_calc.parse_local_datetime(value, tz or None, iata=iata or None)
    if res.ok and res.local_dt is not None:
        return res.local_dt.date().isoformat()
    return ""


def _nights(ci: str, co: str) -> list[str]:
    start, end = date.fromisoformat(ci), date.fromisoformat(co)
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]


def _days_apart(a: str, b: str) -> int:
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except ValueError:
        return 999


def _find_entity(raw: dict[str, Any], etype: str, eid: str) -> dict[str, Any] | None:
    coll = raw.get("flights") if etype == "flight" else raw.get("stays")
    key = "flight_id" if etype == "flight" else "id"
    for ent in coll or []:
        if isinstance(ent, dict) and str(ent.get(key) or "") == eid:
            return ent
    return None


def _is_cancelled_entry(entry: dict[str, Any] | None, entity: dict[str, Any] | None) -> bool:
    for val in ((entry or {}).get("status"), (entity or {}).get("status")):
        s = str(val or "").strip().lower()
        if s in ("cancelled", "canceled") or s.startswith("已取消"):
            return True
    return False


def _unique_booking_key(base_key: str, ref_hashes: list[str], existing: dict[str, Any]) -> str:
    if base_key not in existing:
        return base_key
    suffix = ref_hashes[0][4:12] if ref_hashes else "2"
    cand = f"{base_key}#{suffix}"
    n = 2
    while cand in existing:
        cand = f"{base_key}#{suffix}-{n}"
        n += 1
    return cand


def _match_existing(
    raw: dict[str, Any],
    index: dict[str, Any],
    ext: dict[str, Any],
    key: str,
    ref_hashes: list[str] | None = None,
) -> tuple[str | None, str | None, str]:
    """Return ``(canonical_booking_key or None, entity_id or None, matched_by)``.

    Strict anti-swallow & cancel-rebook rules:
    1. Compare explicit ``ref_hashes`` FIRST before falling back to same-property+same-date.
    2. Never merge an active rebooking into a ``cancelled`` entity or across distinct ``ref_hashes``.
    3. Non-overlapping return visits to the same hostel on different dates NEVER auto-merge.
    """
    etype = ext["type"]
    ref_set = set(ref_hashes or [])

    # 1. Explicit booking/order reference hash match FIRST
    if ref_set:
        for bkey, entry in index["bookings"].items():
            if entry.get("entity_type") != etype:
                continue
            entry_refs = set(entry.get("ref_hashes") or [])
            if not (ref_set & entry_refs):
                continue
            parts = bkey.split("#", 1)[0].split(":")
            if etype == "stay" and len(parts) == 4 and parts[1] == ext["norm_name"]:
                same_dates = (parts[2] == ext["check_in_date"] and parts[3] == ext["check_out_date"])
                if same_dates or ext["status"] in ("changed", "cancelled"):
                    return bkey, entry.get("entity_id"), "booking_ref"
            elif etype == "flight" and len(parts) == 4:
                same_flight = (
                    parts[1] == _flight_designator(ext["carrier"], ext["flight_no"])
                    and parts[3] == f"{ext['dep_iata']}-{ext['arr_iata']}"
                )
                if same_flight and (parts[2] == ext["dep_date"] or ext["status"] in ("changed", "cancelled")):
                    return bkey, entry.get("entity_id"), "booking_ref"

    # 2. Exact base business key fallback (ONLY active bookings without conflicting explicit ref_hashes)
    cand_keys: list[str] = []
    aliased = index["aliases"].get(key)
    if aliased and aliased in index["bookings"]:
        cand_keys.append(aliased)
    if key in index["bookings"] and key not in cand_keys:
        cand_keys.append(key)
    for bkey in index["bookings"]:
        if bkey not in cand_keys and bkey.split("#", 1)[0] == key:
            cand_keys.append(bkey)

    for bkey in cand_keys:
        entry = index["bookings"][bkey]
        if entry.get("entity_type") != etype:
            continue
        ent = _find_entity(raw, etype, str(entry.get("entity_id") or ""))
        entry_refs = set(entry.get("ref_hashes") or [])
        if ref_set and entry_refs and ref_set.isdisjoint(entry_refs):
            continue  # distinct explicit booking ref -> NEVER merge
        if _is_cancelled_entry(entry, ent) and ext["status"] != "cancelled":
            continue  # never merge a new active rebooking into a cancelled booking
        return bkey, entry.get("entity_id"), "exact_key"

    # 3. Cross-midnight flight reschedule/cancel match ONLY when explicit reschedule/cancel wording is present
    if etype == "flight" and ext["status"] in ("changed", "cancelled"):
        des = _flight_designator(ext["carrier"], ext["flight_no"])
        route = f"{ext['dep_iata']}-{ext['arr_iata']}"
        for bkey, entry in index["bookings"].items():
            if entry.get("entity_type") != "flight":
                continue
            ent = _find_entity(raw, "flight", str(entry.get("entity_id") or ""))
            if _is_cancelled_entry(entry, ent) and ext["status"] != "cancelled":
                continue
            parts = bkey.split("#", 1)[0].split(":")
            if len(parts) == 4 and parts[1] == des and parts[3] == route and _days_apart(parts[2], ext["dep_date"]) <= 2:
                entry_refs = set(entry.get("ref_hashes") or [])
                if not (ref_set and entry_refs and ref_set.isdisjoint(entry_refs)):
                    return bkey, entry.get("entity_id"), "reschedule_flight"

    # 4. Unindexed manual entries already in trip.json: skip indexed entities & cancelled entities
    indexed_ids = {
        str(e.get("entity_id") or "")
        for e in index["bookings"].values()
        if e.get("entity_type") == etype and e.get("entity_id")
    }
    if etype == "flight":
        des = _flight_designator(ext["carrier"], ext["flight_no"])
        max_gap = 2 if ext["status"] in ("changed", "cancelled") else 0
        for flt in raw.get("flights") or []:
            if not isinstance(flt, dict) or _flight_designator(flt.get("carrier"), flt.get("flight_no")) != des:
                continue
            fid = str(flt.get("flight_id") or "")
            if not fid or fid in indexed_ids:
                continue
            if _is_cancelled_entry(None, flt) and ext["status"] != "cancelled":
                continue
            if flt.get("dep_iata") and str(flt["dep_iata"]).upper() != ext["dep_iata"]:
                continue
            if flt.get("arr_iata") and str(flt["arr_iata"]).upper() != ext["arr_iata"]:
                continue
            d = _local_date(flt.get("dep_local"), flt.get("dep_tz"), flt.get("dep_iata"))
            if d and _days_apart(d, ext["dep_date"]) > max_gap:
                continue
            return None, fid, "manual_exact"
    else:
        want = set(_nights(ext["check_in_date"], ext["check_out_date"]))
        vn = ext["norm_name"]
        for st in raw.get("stays") or []:
            if not isinstance(st, dict):
                continue
            sid = str(st.get("id") or "")
            if not sid or sid in indexed_ids:
                continue
            if _is_cancelled_entry(None, st) and ext["status"] != "cancelled":
                continue
            sn = _norm_name(f"{st.get('name') or ''}{st.get('local') or ''}")
            if len(vn) < 4 or vn not in sn:
                continue
            nights = {str(n) for n in st.get("nights") or []}
            if nights and nights == want:
                return None, sid, "manual_exact"
    return None, None, ""


def _unique_entity_id(raw: dict[str, Any], etype: str, base: str) -> str:
    coll = raw.get("flights") if etype == "flight" else raw.get("stays")
    key = "flight_id" if etype == "flight" else "id"
    used = {str(e.get(key)) for e in coll or [] if isinstance(e, dict) and e.get(key)}
    cand, n = base, 2
    while cand in used:
        cand = f"{base}-{n}"
        n += 1
    return cand


def _stay_status(ext: dict[str, Any], payment_state: str) -> str:
    if ext["status"] == "cancelled":
        return "已取消（确认单回填）"
    if ext["status"] == "planned":
        return "待确认 · 仅报价/参考（未锁定、未计入实付）"
    label = {
        "paid": "已确认 · 已预付",
        "pay_at_property": "已确认 · 到店付（未计入实付）",
        "preauth": "已确认 · 预授权冻结（未计入实付）",
        "unknown": "已确认 · 付款状态待核",
    }[payment_state]
    return ("已变更 · " + label[4:]) if ext["status"] == "changed" else label


def _flight_fields(ext: dict[str, Any]) -> dict[str, Any]:
    return {
        "carrier": ext["carrier"],
        "flight_no": ext["flight_no"],
        "dep_iata": ext["dep_iata"],
        "arr_iata": ext["arr_iata"],
        "dep_local": ext["dep_local"],
        "dep_tz": ext["dep_tz"],
        "arr_local": ext["arr_local"],
        "arr_tz": ext["arr_tz"],
        "dep_terminal": ext["dep_terminal"],
        "arr_terminal": ext["arr_terminal"],
        "free_cancel_until": ext["free_cancel_until"],
    }


def _shift_iso(value: str, minutes: int) -> str:
    dt = _parse_iso_any(value)
    if dt is None:
        return value
    return (dt + timedelta(minutes=minutes)).isoformat(timespec="minutes")


def _linked_day_ids(raw: dict[str, Any], dates: set[str]) -> list[str]:
    out = []
    for idx, day in enumerate(raw.get("days") or [], 1):
        if isinstance(day, dict) and str(day.get("date") or "") in dates:
            out.append(str(day.get("day_id") or f"d{idx}"))
    return out


def _plan_flight(raw: dict[str, Any], ext: dict[str, Any], cur: dict[str, Any] | None, entity_id: str) -> dict[str, Any]:
    fields = _flight_fields(ext)
    changed: list[str] = []
    conflicts: list[str] = []
    warnings: list[str] = []
    if cur is None:
        if ext["status"] == "cancelled":
            return {"action": "noop", "entity": None, "old": None, "changed": [], "conflicts": [], "warnings": ["取消通知未匹配到任何已有预订，未改动 trip.json。"]}
        ent = {"flight_id": entity_id}
        ent.update({k: v for k, v in fields.items() if v})
        if ext["status"] == "planned":
            ent["status"] = "planned"
            warnings.append("未检测到明确预订确认或出票凭据（疑似仅报价/参考），已按 planned 处理，未计入实付。")
        else:
            ent["status"] = "changed" if ext["status"] == "changed" else "booked"
        dates = {ext["dep_date"]}
        arr_d = _local_date(ext["arr_local"], ext["arr_tz"], ext["arr_iata"])
        if arr_d:
            dates.add(arr_d)
        linked = _linked_day_ids(raw, dates)
        if linked:
            ent["linked_day_ids"] = linked
        return {"action": "create", "entity": ent, "old": None, "changed": sorted(k for k in ent if k != "flight_id"), "conflicts": [], "warnings": warnings}

    new = dict(cur)
    old = dict(cur)
    cur_status = str(cur.get("status") or "")
    if ext["status"] == "cancelled":
        if cur_status != "cancelled":
            new["status"] = "cancelled"
            changed.append("status")
        return {"action": "cancel" if changed else "merge", "entity": new, "old": old, "changed": changed, "conflicts": [], "warnings": []}

    times_differ = False
    for key, tz_key, iata_key in (("dep_local", "dep_tz", "dep_iata"), ("arr_local", "arr_tz", "arr_iata")):
        if fields[key] and cur.get(key):
            a = _instant(fields[key], fields[tz_key], fields[iata_key])
            b = _instant(cur.get(key), cur.get(tz_key), cur.get(iata_key))
            if a is not None and b is not None and a != b:
                times_differ = True
    delay_only = ext["status"] == "changed" and not times_differ and ext.get("delay_min") and not (fields["dep_local"] or fields["arr_local"])
    is_reschedule = (times_differ and (ext["status"] == "changed" or cur_status != "changed")) or bool(delay_only)

    if is_reschedule:
        if delay_only:
            mins = int(ext["delay_min"])
            for key in ("dep_local", "arr_local"):
                if cur.get(key):
                    new[key] = _shift_iso(str(cur[key]), mins)
                    changed.append(key)
            if not changed:
                warnings.append("延误通知缺少可平移的原起降时刻，仅标记航班状态为 changed。")
        else:
            for key in ("dep_local", "dep_tz", "arr_local", "arr_tz"):
                if fields[key] and fields[key] != cur.get(key):
                    new[key] = fields[key]
                    changed.append(key)
        for key in ("dep_terminal", "arr_terminal", "free_cancel_until"):
            if fields[key] and fields[key] != cur.get(key):
                new[key] = fields[key]
                changed.append(key)
        if cur_status != "changed":
            new["status"] = "changed"
            changed.append("status")
        return {"action": "reschedule", "entity": new, "old": old, "changed": changed, "conflicts": [], "warnings": warnings}

    for key, val in fields.items():
        if not val:
            continue
        existing = cur.get(key)
        if existing in (None, ""):
            new[key] = val
            changed.append(key)
        elif key in ("dep_local", "arr_local"):
            continue  # same instant (or stale voucher after a change) -> keep current
        elif key in ("dep_terminal", "arr_terminal"):
            if _norm_terminal(str(existing)) != _norm_terminal(val):
                conflicts.append(key)
        elif key in ("carrier", "dep_iata", "arr_iata"):
            if str(existing).upper() != str(val).upper():
                conflicts.append(key)
        elif key == "flight_no":
            continue
        elif str(existing) != str(val):
            conflicts.append(key)
    if times_differ:
        conflicts.append("dep_local/arr_local")
        warnings.append("确认单时刻与当前（已变更）航班时刻不一致，判定为过期凭证，未覆盖。")
    if cur_status in ("", "planned") and ext["status"] != "planned":
        new["status"] = "booked"
        changed.append("status")
    elif ext["status"] == "planned":
        warnings.append("未检测到明确预订确认或出票凭据（疑似仅报价/参考），保留原状态，未计入实付。")
    if not cur.get("linked_day_ids"):
        dates = {ext["dep_date"]}
        arr_d = _local_date(new.get("arr_local"), new.get("arr_tz"), new.get("arr_iata"))
        if arr_d:
            dates.add(arr_d)
        linked = _linked_day_ids(raw, dates)
        if linked:
            new["linked_day_ids"] = linked
            changed.append("linked_day_ids")
    return {"action": "merge", "entity": new, "old": old, "changed": changed, "conflicts": conflicts, "warnings": warnings}


def _plan_stay(
    raw: dict[str, Any],
    ext: dict[str, Any],
    cur: dict[str, Any] | None,
    entity_id: str,
    payment_state: str,
    *,
    matched_by: str = "",
) -> dict[str, Any]:
    nights = _nights(ext["check_in_date"], ext["check_out_date"])
    ci = ext["check_in_date"] + (f" {ext['check_in_time']} 起" if ext["check_in_time"] else "")
    co = ext["check_out_date"] + (f" {ext['check_out_time']} 前" if ext["check_out_time"] else "")
    warnings: list[str] = []
    if ext["status"] == "planned":
        warnings.append("未检测到明确预订确认凭据（疑似仅报价/参考），已按待确认 planned 处理，未计入实付。")
    if cur is None:
        if ext["status"] == "cancelled":
            return {"action": "noop", "entity": None, "old": None, "changed": [], "conflicts": [], "warnings": ["取消通知未匹配到任何已有住宿，未改动 trip.json。"]}
        ent = {"id": entity_id, "nights": nights, "name": ext["name"]}
        if ext["address"]:
            ent["location"] = ext["address"]
        ent["status"] = _stay_status(ext, payment_state)
        ent["check_in"] = ci
        ent["check_out"] = co
        if ext["free_cancel_until"]:
            ent["free_cancel_until"] = ext["free_cancel_until"]
        return {"action": "create", "entity": ent, "old": None, "changed": sorted(k for k in ent if k != "id"), "conflicts": [], "warnings": warnings}

    new, old = dict(cur), dict(cur)
    changed: list[str] = []
    conflicts: list[str] = []
    if ext["status"] == "cancelled":
        status = _stay_status(ext, payment_state)
        if cur.get("status") != status:
            new["status"] = status
            changed.append("status")
        return {"action": "cancel" if changed else "merge", "entity": new, "old": old, "changed": changed, "conflicts": [], "warnings": []}
    cur_nights = [str(n) for n in cur.get("nights") or []]
    if cur_nights and cur_nights != nights:
        if ext["status"] == "changed" and matched_by == "booking_ref":
            new["nights"] = nights
            new["check_in"] = ci
            new["check_out"] = co
            new["status"] = "已变更 · " + _stay_status(dict(ext, status="booked"), payment_state)[4:]
            changed += ["nights", "check_in", "check_out", "status"]
            if ext["free_cancel_until"] and ext["free_cancel_until"] != cur.get("free_cancel_until"):
                new["free_cancel_until"] = ext["free_cancel_until"]
                changed.append("free_cancel_until")
            return {"action": "reschedule", "entity": new, "old": old, "changed": changed, "conflicts": [], "warnings": []}
        return {
            "action": "merge",
            "entity": old,
            "old": old,
            "changed": [],
            "conflicts": ["nights"],
            "warnings": warnings + ["住宿日期与已有预订不同且未检测到匹配订单号的改期凭据，未覆盖原入住日期。"],
        }
    fill = {"nights": nights, "name": ext["name"], "location": ext["address"], "check_in": ci, "check_out": co, "free_cancel_until": ext["free_cancel_until"]}
    for key, val in fill.items():
        if not val:
            continue
        existing = cur.get(key)
        if existing in (None, "", []):
            new[key] = val
            changed.append(key)
    if not cur.get("status"):
        new["status"] = _stay_status(ext, payment_state)
        changed.append("status")
    return {"action": "merge", "entity": new, "old": old, "changed": changed, "conflicts": conflicts, "warnings": warnings}


def _impacted(raw: dict[str, Any], etype: str, old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    dates: set[str] = set()
    linked: set[str] = set()
    delay: dict[str, int] = {}
    entity_ids: list[str] = []
    for ent in (old, new):
        if not ent:
            continue
        if etype == "flight":
            for key, tz_key, iata_key in (("dep_local", "dep_tz", "dep_iata"), ("arr_local", "arr_tz", "arr_iata")):
                d = _local_date(ent.get(key), ent.get(tz_key), ent.get(iata_key))
                if d:
                    dates.add(d)
            linked.update(str(x) for x in ent.get("linked_day_ids") or [])
        else:
            nights = [str(n) for n in ent.get("nights") or []]
            dates.update(nights)
            if nights:
                try:
                    dates.add((date.fromisoformat(nights[-1]) + timedelta(days=1)).isoformat())
                except ValueError:
                    pass
    if etype == "flight" and old and new:
        for key, tz_key, iata_key, label in (("dep_local", "dep_tz", "dep_iata", "dep"), ("arr_local", "arr_tz", "arr_iata", "arr")):
            a = _instant(old.get(key), old.get(tz_key), old.get(iata_key))
            b = _instant(new.get(key), new.get(tz_key), new.get(iata_key))
            if a is not None and b is not None and a != b:
                delay[f"{label}_shift_min"] = int(round((b - a).total_seconds() / 60))
    day_ids: list[str] = []
    legs: list[dict[str, Any]] = []
    for idx, day in enumerate(raw.get("days") or [], 1):
        if not isinstance(day, dict):
            continue
        did = str(day.get("day_id") or f"d{idx}")
        if str(day.get("date") or "") not in dates and did not in linked:
            continue
        day_ids.append(did)
        for l_idx, leg in enumerate(day.get("route_legs") or [], 1):
            if not isinstance(leg, dict):
                continue
            legs.append({
                "day_id": did,
                "leg_id": str(leg.get("leg_id") or f"{did}:leg{l_idx:02d}"),
                "from": str(leg.get("from_stop_id") or leg.get("from") or ""),
                "to": str(leg.get("to_stop_id") or leg.get("to") or ""),
                "anchor_kind": str(leg.get("anchor_kind") or ""),
            })
    near: set[str] = set(dates)
    for d in list(dates):
        try:
            near.add((date.fromisoformat(d) - timedelta(days=1)).isoformat())
        except ValueError:
            pass
    stays: list[str] = []
    for st in raw.get("stays") or []:
        if not isinstance(st, dict) or not st.get("id"):
            continue
        nights = {str(n) for n in st.get("nights") or []}
        if etype == "flight":
            hit = bool(nights & near)
        else:
            hit = bool(nights & dates) or (new is not None and st.get("id") == new.get("id"))
        if hit:
            stays.append(str(st["id"]))
    for d in day_ids:
        for day in raw.get("days") or []:
            if isinstance(day, dict) and str(day.get("day_id") or "") == d and day.get("stay_id") and str(day["stay_id"]) not in stays:
                stays.append(str(day["stay_id"]))
    if new:
        entity_ids.append(str(new.get("flight_id") or new.get("id") or ""))
    return {
        "dates": sorted(dates),
        "days": day_ids,
        "route_legs": legs,
        "stays": stays,
        "flights": entity_ids if etype == "flight" else [],
        **delay,
    }


def _base_currency(raw: dict[str, Any]) -> str:
    rules = raw.get("tax_fx_rules") if isinstance(raw.get("tax_fx_rules"), dict) else {}
    budget = raw.get("budget") if isinstance(raw.get("budget"), dict) else {}
    cur = str(rules.get("base_currency") or budget.get("currency") or "CNY").strip().upper()
    return cur if re.fullmatch(r"[A-Z]{3}", cur) else "CNY"


def _ledger_events(raw: dict[str, Any], ext: dict[str, Any], booking_key: str, entity_id: str, payment_state: str, record_payment: bool) -> tuple[list[dict[str, Any]], list[str]]:
    if ext["status"] == "cancelled":
        return [], (["取消通知不生成支出事件（退款请凭退款回执另行记账）。"] if (payment_state == "paid" or record_payment) else [])
    if ext["status"] == "planned":
        return [], (["仅报价/未确认状态不生成支出事件。"] if record_payment else [])
    paid_minor, paid_cur = ext.get("paid_amount_minor"), ext.get("paid_currency") or ""
    payable_minor, payable_cur = ext.get("payable_amount_minor"), ext.get("payable_currency") or ""
    if payment_state == "paid":
        if paid_minor is None or paid_minor <= 0 or not paid_cur:
            return [], ["确认单未识别到可靠的实付金额与币种，未生成支出事件，请手动记账。"]
        amount, currency = paid_minor, paid_cur
    elif record_payment:
        if paid_minor is not None and paid_minor > 0 and paid_cur:
            amount, currency = paid_minor, paid_cur
        elif payable_minor is not None and payable_minor > 0 and payable_cur:
            amount, currency = payable_minor, payable_cur
        else:
            return [], ["确认单未识别到可靠的结算金额与币种，未生成支出事件，请手动记账。"]
    else:
        return [], []
    base = _base_currency(raw)
    if currency not in MINOR_UNITS or base not in MINOR_UNITS:
        return [], ["确认单币种不在个人账本支持范围内，未生成支出事件，请手动记账。"]
    warnings: list[str] = []
    fx: str | None = None
    base_minor: int | None = None
    if currency == base:
        fx, base_minor = "1", int(amount)
    else:
        rate_text = ""
        rules = raw.get("tax_fx_rules") if isinstance(raw.get("tax_fx_rules"), dict) else {}
        if str(rules.get("local_currency") or "").upper() == currency and rules.get("fx_rate") not in (None, ""):
            rate_text = str(rules["fx_rate"])
        else:
            try:  # reuse the ledger's region defaults (marked inferred) when the trip has no explicit rule
                import ledger as _ledger  # local import: optional sibling module

                inferred = _ledger.normalize_tax_fx_rules(raw)
                if str(inferred.get("local_currency") or "").upper() == currency and str(inferred.get("base_currency") or base).upper() == base and inferred.get("fx_rate"):
                    rate_text = str(inferred["fx_rate"])
                    warnings.append("外币支出汇率取自推断默认值（非实时），入账前请核对 tax_fx_rules.fx_rate。")
            except Exception:  # noqa: BLE001
                rate_text = ""
        if rate_text:
            try:
                rate = Decimal(rate_text)
                if rate <= 0:
                    raise InvalidOperation
                major = Decimal(int(amount)) / Decimal(MINOR_UNITS[currency])
                base_minor = int((major * rate * MINOR_UNITS[base]).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                fx = rate_text
            except (InvalidOperation, ValueError):
                fx, base_minor = None, None
        if fx is None:
            return [], ["缺少该外币到本币的汇率（tax_fx_rules.fx_rate），未生成支出事件，请补充汇率后重试或手动记账。"]
    if ext["type"] == "flight":
        service_date = ext["dep_date"]
        note = f"确认单回填 · 航班 {_flight_designator(ext['carrier'], ext['flight_no'])} {ext['dep_iata']}→{ext['arr_iata']}"
        category = "交通"
    else:
        service_date = ext["check_in_date"]
        note = f"确认单回填 · 住宿 {ext['check_in_date']}→{ext['check_out_date']}"
        category = "住宿"
    event_id = "evt-bk-" + _sha256_text(f"{booking_key}|{currency}|{int(amount)}")[:20]
    return [{
        "event_id": event_id,
        "ts": service_date,
        "kind": "expense",
        "amount_minor": int(amount),
        "currency": currency,
        "fx_to_base": fx,
        "base_currency": base,
        "base_amount_minor": base_minor,
        "category": category,
        "note": note,
        "linked_entity_id": entity_id,
        "reverses_event_id": None,
        "source": "booking_import",
    }], warnings


def _apply_entity(raw: dict[str, Any], etype: str, entity: dict[str, Any]) -> None:
    key_name = "flights" if etype == "flight" else "stays"
    id_key = "flight_id" if etype == "flight" else "id"
    coll = raw.get(key_name)
    if not isinstance(coll, list):
        coll = []
        raw[key_name] = coll
    for i, ent in enumerate(coll):
        if isinstance(ent, dict) and str(ent.get(id_key) or "") == entity[id_key]:
            coll[i] = entity
            return
    coll.append(entity)


def _sanitized_preview(ext: dict[str, Any], action: str, payment_state: str, changed: list[str], conflicts: list[str], secret_count: int) -> dict[str, Any]:
    if ext["type"] == "flight":
        when = ext["dep_local"] or ext["dep_date"]
        title = f"航班 {_flight_designator(ext['carrier'], ext['flight_no'])} {ext['dep_iata']}→{ext['arr_iata']} · {when}"
        if ext["arr_local"]:
            title += f" → {ext['arr_local']}"
    else:
        title = f"住宿 {ext['name']} · {ext['check_in_date']}→{ext['check_out_date']}"
    action_zh = {"create": "新建预订", "merge": "合并到已有预订", "noop": "已导入过/无需改动", "reschedule": "改期/延误更新", "cancel": "取消预订"}[action]
    if ext.get("paid_amount_minor") == 0 and payment_state != "pay_at_property":
        pay_zh = "已付金额为 0（未计入实付）"
    else:
        pay_zh = {"paid": "已付（有明确付款凭据）", "pay_at_property": "到店付（不记实付）", "preauth": "预授权冻结（不记实付）", "unknown": "付款状态未知（不记实付）"}[payment_state]
    return {
        "title": title,
        "action": action_zh,
        "payment": pay_zh,
        "status": ext["status"],
        "changed_fields": changed,
        "conflicts": conflicts,
        "redacted_secret_count": secret_count,
        "note": "预览不含原文、订单号、票号、邮箱或链接；仅以上非敏感字段会写入 trip.json。",
    }


def _public_extracted(ext: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ext.items() if not k.startswith("_")}


def _plan(raw: dict[str, Any], index: dict[str, Any], source: dict[str, Any], *, record_payment: bool) -> dict[str, Any]:
    ext = source["extracted"]
    extract_warnings = list(ext.get("_warnings") or [])
    key = _business_key(ext)
    payment_state = ext["payment_state"]
    known = index["sources"].get(source["source_key"])
    if known and source["kind"] == "gmail" and known.get("raw_sha256") and known["raw_sha256"] != source["raw_sha256"]:
        raise BookingImportError("同一 Gmail message_id 的内容摘要与已导入记录不一致，已拒绝（请重新导出载荷核对）。", code="GMAIL_BINDING_MISMATCH")
    canonical, entity_id, matched_by = _match_existing(raw, index, ext, key, source.get("ref_hashes"))
    etype = ext["type"]
    if known:
        canonical = known.get("booking_key") or canonical
        entity_id = (index["bookings"].get(canonical) or {}).get("entity_id") or entity_id
        cur = _find_entity(raw, etype, entity_id) if entity_id else None
        events, ev_warn = _ledger_events(raw, ext, canonical or key, entity_id or "", payment_state, record_payment)
        return {
            "action": "noop", "booking_key": canonical or key, "entity_type": etype, "entity_id": entity_id,
            "entity": cur, "old": cur, "changed": [], "conflicts": [],
            "warnings": extract_warnings + ["该确认单已导入过（同一来源摘要），本次不做任何改动。"] + ev_warn,
            "events": events, "impacted": {}, "payment_state": payment_state, "trip_changed": False,
        }
    if not entity_id:
        if etype == "flight":
            base_id = f"flt-{_flight_designator(ext['carrier'], ext['flight_no']).lower()}-{ext['dep_date'].replace('-', '')}"
        else:
            slug = re.sub(r"[^a-z0-9]+", "", ext["norm_name"])[:20] or _sha256_text(ext["norm_name"])[:8]
            base_id = f"stay-{slug}-{ext['check_in_date'].replace('-', '')}"
        entity_id = _unique_entity_id(raw, etype, base_id)
        cur = None
    else:
        cur = _find_entity(raw, etype, entity_id)
    if canonical is not None:
        booking_key = canonical
        alias_key = key if (key != booking_key and key not in index["bookings"]) else None
    else:
        booking_key = _unique_booking_key(key, list(source.get("ref_hashes") or []), index["bookings"])
        alias_key = None
    if etype == "flight":
        sub = _plan_flight(raw, ext, cur, entity_id)
    else:
        prev_state = (index["bookings"].get(booking_key) or {}).get("payment_state", "unknown")
        eff_state = payment_state if _PAYMENT_RANK.get(payment_state, 0) >= _PAYMENT_RANK.get(prev_state, 0) else prev_state
        sub = _plan_stay(raw, ext, cur, entity_id, eff_state, matched_by=matched_by)
    trip_changed = sub["entity"] is not None and sub["entity"] != sub["old"]
    impacted = _impacted(raw, etype, sub["old"], sub["entity"]) if sub["action"] in ("reschedule", "cancel") else {}
    events, ev_warn = _ledger_events(raw, ext, booking_key, entity_id, payment_state, record_payment)
    return {
        "action": sub["action"], "booking_key": booking_key, "alias_key": alias_key,
        "entity_type": etype, "entity_id": entity_id, "entity": sub["entity"], "old": sub["old"],
        "changed": sub["changed"], "conflicts": sub["conflicts"], "warnings": extract_warnings + sub["warnings"] + ev_warn,
        "events": events, "impacted": impacted, "payment_state": payment_state, "trip_changed": trip_changed,
    }


def _operation_id(source: dict[str, Any], base_trip_sha: str, *, record_payment: bool = False) -> str:
    seed = f"{source['source_key']}|{source['source_sha256']}|{base_trip_sha}"
    if record_payment:
        seed += "|rp"
    return "bkimp-" + _sha256_text(seed)[:20]


def _read_trip(trip_file: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        data = trip_file.read_bytes()
        raw = json.loads(data.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise BookingImportError("trip.json 无法读取或不是有效 JSON。", code="TRIP_INVALID") from None
    if not isinstance(raw, dict):
        raise BookingImportError("trip.json 顶层必须是对象。", code="TRIP_INVALID")
    return data, raw


def _data_revision(raw: dict[str, Any]) -> int | None:
    rev = raw.get("data_revision")
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else None


def _index_patch(plan: dict[str, Any], source: dict[str, Any], index: dict[str, Any], op_id: str) -> dict[str, Any]:
    bkey = plan["booking_key"]
    prev = dict(index["bookings"].get(bkey) or {})
    source_keys = list(prev.get("source_keys") or [])
    if source["source_key"] not in source_keys:
        source_keys.append(source["source_key"])
    event_ids = list(prev.get("ledger_event_ids") or [])
    for ev in plan["events"]:
        if ev["event_id"] not in event_ids:
            event_ids.append(ev["event_id"])
    ref_hashes = sorted(set(prev.get("ref_hashes") or []) | set(source.get("ref_hashes") or []))
    prev_state = prev.get("payment_state", "unknown")
    state = plan["payment_state"] if _PAYMENT_RANK.get(plan["payment_state"], 0) >= _PAYMENT_RANK.get(prev_state, 0) else prev_state
    status = (plan["entity"] or {}).get("status") if plan["entity_type"] == "flight" else plan["extracted_status"]
    booking_entry = {
        "entity_type": plan["entity_type"],
        "entity_id": plan["entity_id"],
        "source_keys": source_keys,
        "ref_hashes": ref_hashes,
        "ledger_event_ids": event_ids,
        "payment_state": state,
        "status": status or prev.get("status") or "booked",
        "last_action": plan["action"],
        "updated_at": _now_iso(),
    }
    prev_src = dict(index["sources"].get(source["source_key"]) or {})
    src_event_ids = list(prev_src.get("ledger_event_ids") or [])
    for ev in plan["events"]:
        if ev["event_id"] not in src_event_ids:
            src_event_ids.append(ev["event_id"])
    source_entry = {
        "kind": source["kind"],
        "source_sha256": source["source_sha256"],
        "raw_sha256": source["raw_sha256"],
        "booking_key": bkey,
        "operation_id": op_id,
        "action": plan["action"],
        "payment_state": plan["payment_state"],
        "ledger_event_ids": src_event_ids,
        "imported_at": prev_src.get("imported_at") or _now_iso(),
    }
    if source["gmail_msg_id"]:
        source_entry["gmail_msg_id"] = source["gmail_msg_id"]
    patch: dict[str, Any] = {"sources": {source["source_key"]: source_entry}, "bookings": {bkey: booking_entry}, "aliases": {}}
    if plan.get("alias_key"):
        patch["aliases"][plan["alias_key"]] = bkey
    return patch


def _merge_index(index: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = {"schema": INDEX_SCHEMA, "sources": dict(index["sources"]), "bookings": dict(index["bookings"]), "aliases": dict(index["aliases"])}
    for section in ("sources", "bookings", "aliases"):
        merged[section].update(patch.get(section) or {})
    return merged


def _commit_index(trip_dir: Path, patch: dict[str, Any], allow_cache: bool) -> None:
    """Merge an index patch into private/vouchers_index.json atomically (idempotent)."""
    index = load_vouchers_index(trip_dir, allow_cache=allow_cache)
    target = _guard_private_output(vouchers_index_path(trip_dir), trip_dir, allow_cache)
    _atomic_write_json(target, _merge_index(index, patch))


def _commit_ledger(
    trip_dir: Path,
    events: list[dict[str, Any]],
    *,
    base_currency: str,
    payment_state: str,
    op_id: str,
    allow_cache: bool,
) -> dict[str, Any]:
    """Persist suggested ledger events atomically inside the caller's ``trip_write_lock``."""
    if not events:
        return {
            "status": "skipped",
            "reason": f"无实付证据（payment_state={payment_state}），不记入个人账本",
        }
    import ledger as ledger_mod

    _guard_private_output(ledger_mod.ledger_path(trip_dir), trip_dir, allow_cache)
    base = str(events[0].get("base_currency") or base_currency or "CNY")
    led = ledger_mod.apply_merge_ledger(
        trip_dir,
        events,
        base_currency=base,
        operation_id=f"{op_id}-ledger",
        allow_cache=allow_cache,
        _already_locked=True,
    )
    return {
        "status": led["status"],
        "operation_id": led["operation_id"],
        "added": list(led["added"]),
        "skipped_duplicates": list(led["skipped_duplicates"]),
        "summary": led["summary"],
    }


def _precheck_ledger(trip_dir: Path, events: list[dict[str, Any]], *, base_currency: str) -> None:
    """Read-only preflight before touching trip.json so invalid/conflicting ledger events abort early."""
    if not events:
        return
    import ledger as ledger_mod

    base = str(events[0].get("base_currency") or base_currency or "CNY")
    prev = ledger_mod.preview_merge_ledger(trip_dir, events, base_currency=base)
    if prev.get("conflicts"):
        raise ledger_mod.LedgerConflictError("个人账本存在同 event_id 冲突，已中止确认单回填。")
    if prev.get("errors"):
        raise ledger_mod.LedgerValidationError("个人账本校验失败，已中止确认单回填。")


def _write_op(trip_dir: Path, op: dict[str, Any], allow_cache: bool) -> None:
    target = _guard_private_output(_ops_dir(trip_dir) / f"{op['operation_id']}.json", trip_dir, allow_cache)
    _atomic_write_json(target, op)


def _write_trip(trip_file: Path, raw: dict[str, Any]) -> bytes:
    data = (json.dumps(raw, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(trip_file, data)
    return data


_KNOWN_PEER_OP_SCHEMAS: frozenset[str] = frozenset({
    "solo-ledger-op/v1",
    "travel.home_pack_op/v1",
})


def _pending_ops(trip_dir: Path, *, allow_cache: bool = False) -> list[dict[str, Any]]:
    """Scan ``private/.ops/*.json`` strictly.

    Corrupt, unreadable, or unknown-schema journals are NEVER skipped or deleted: they stay
    byte-for-byte intact and raise ``CorruptStateError`` to block writes until inspected.
    """
    try:
        ops_dir = assert_ops_dir(trip_dir, allow_cache=allow_cache)
    except BoundaryError as exc:
        raise VoucherBoundaryError(str(exc), code="BOUNDARY") from None
    if not ops_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(ops_dir.glob("*.json")):
        op = read_json_strict_or_missing(path, default_factory=None, expect_type=dict)
        if op is None:
            continue
        schema = op.get("schema")
        if not isinstance(schema, str) or not schema:
            raise CorruptStateError(
                f"事务日志缺少有效 schema：{path.name}（原文件已保留，已阻断写入）",
                path=path,
                reason="missing_schema",
            )
        if schema in _KNOWN_PEER_OP_SCHEMAS:
            continue
        if schema != OP_SCHEMA:
            raise CorruptStateError(
                f"事务日志版本未知：{path.name}（schema={schema!r}，原文件已保留，已阻断写入）",
                path=path,
                reason="unknown_schema",
            )
        status = str(op.get("status") or "").strip().lower()
        if status not in ("pending", "committed", "aborted"):
            raise CorruptStateError(
                f"确认单事务日志状态非法：{path.name}（status={status!r}，原文件已保留）",
                path=path,
                reason="bad_status",
            )
        if status == "pending":
            if not op.get("operation_id") or not isinstance(op.get("index_patch"), dict):
                raise CorruptStateError(
                    f"确认单事务日志缺少必要恢复字段：{path.name}（原文件已保留）",
                    path=path,
                    reason="corrupt_journal",
                )
            out.append(op)
    return out


def _result_from_op(op: dict[str, Any], *, replayed: bool, recovered_ops: list[str] | None = None) -> dict[str, Any]:
    out = {
        "ok": True,
        "operation_id": op["operation_id"],
        "applied_action": op["applied_action"],
        "data_revision": op["result_data_revision"],
        "updated_entity_ids": list(op.get("updated_entity_ids") or []),
        "impacted_entities": op.get("impacted_entities") or {},
        "payment_state": op["payment_state"],
        "suggested_ledger_events": list(op.get("suggested_ledger_events") or []),
        "ledger": op.get("ledger") or {
            "status": "skipped",
            "reason": f"无实付证据（payment_state={op['payment_state']}），不记入个人账本",
        },
        "booking_key": op.get("booking_key"),
        "replayed": replayed,
        "trip_changed": bool(op.get("trip_changed")),
        "warnings": list(op.get("warnings") or []),
    }
    if recovered_ops is not None:
        out["recovered_ops"] = list(recovered_ops)
    return out


def _resolve_trip_in_dir(trip_dir: Path, trip_path: str | Path | None, allow_cache: bool) -> Path:
    if trip_path is not None:
        return _guard_trip(trip_path, allow_cache)
    for name in ("trip.json", "行程.json"):
        cand = trip_dir / name
        if cand.is_file():
            return _guard_trip(cand, allow_cache)
    return _guard_trip(trip_dir / "trip.json", allow_cache)


def recover_pending_booking_ops(
    trip_dir: str | Path,
    *,
    trip_path: str | Path | None = None,
    allow_cache: bool = False,
    _already_locked: bool = False,
) -> list[dict[str, Any]]:
    """Roll forward or abort pending ``private/.ops/bkimp-*.json`` journals left by a crash.

    Safe to call at the start of any ``apply_booking_import()`` (even when importing a
    different voucher). Completes index + ledger writes atomically inside ``trip_write_lock``.
    """
    trip_dir_p = Path(trip_dir)
    trip_file = _resolve_trip_in_dir(trip_dir_p, trip_path, allow_cache)

    def _run() -> list[dict[str, Any]]:
        pending = _pending_ops(trip_dir_p, allow_cache=allow_cache)
        if not pending:
            return []
        data, raw = _read_trip(trip_file)
        cur_sha = _sha256_bytes(data)
        results: list[dict[str, Any]] = []
        for op in pending:
            if op.get("result_trip_sha256") == cur_sha:
                _commit_index(trip_dir_p, op["index_patch"], allow_cache)
                led = _commit_ledger(
                    trip_dir_p,
                    list(op.get("suggested_ledger_events") or []),
                    base_currency=str(op.get("base_currency") or _base_currency(raw)),
                    payment_state=str(op.get("payment_state") or "unknown"),
                    op_id=str(op["operation_id"]),
                    allow_cache=allow_cache,
                )
                op["ledger"] = led
                op["status"] = "committed"
                op["recovered_at"] = _now_iso()
                _write_op(trip_dir_p, op, allow_cache)
                results.append({
                    "operation_id": op["operation_id"],
                    "action": "rolled_forward",
                    "source_key": op.get("source_key"),
                    "record_payment": bool(op.get("record_payment", False)),
                    "op": op,
                })
            elif op.get("base_trip_sha256") == cur_sha:
                op["status"] = "aborted"  # trip.json was never written: safe to discard and redo
                op["recovered_at"] = _now_iso()
                _write_op(trip_dir_p, op, allow_cache)
                results.append({
                    "operation_id": op["operation_id"],
                    "action": "aborted",
                    "source_key": op.get("source_key"),
                })
            else:
                raise BaselineConflictError("检测到未完成的导入事务之后 trip.json 又被修改，已阻断；请人工核对后重新预览。")
        return results

    if _already_locked:
        return _run()
    with trip_write_lock(trip_dir_p):
        return _run()


# --------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------
def preview_booking_import(
    trip_path: str | Path,
    *,
    file_path: str | Path | None = None,
    gmail_payload_path: str | Path | None = None,
    record_payment: bool = False,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """Read-only ``--dry-run``: parse, dedup and plan without writing anything."""
    trip_file = _guard_trip(trip_path, allow_cache)
    trip_dir = trip_file.parent
    source = _load_source(trip_dir, file_path, gmail_payload_path, allow_cache)
    data, raw = _read_trip(trip_file)
    index = load_vouchers_index(trip_dir, allow_cache=allow_cache)
    plan = _plan(raw, index, source, record_payment=record_payment)
    trip_sha = _sha256_bytes(data)
    ext = source["extracted"]
    pending = _pending_ops(trip_dir, allow_cache=allow_cache)
    has_settle_amt = bool(
        (ext.get("paid_amount_minor") is not None and ext["paid_amount_minor"] > 0 and ext.get("paid_currency"))
        or (ext.get("payable_amount_minor") is not None and ext["payable_amount_minor"] > 0 and ext.get("payable_currency"))
    )
    result = {
        "ok": True,
        "dry_run": True,
        "operation_id": _operation_id(source, trip_sha, record_payment=record_payment),
        "source_kind": source["kind"],
        "source_ref": source["source_ref"],
        "source_sha256": source["source_sha256"],
        "base_data_revision": _data_revision(raw),
        "trip_sha256": trip_sha,
        "booking_key": plan["booking_key"],
        "entity_id": plan["entity_id"],
        "extracted": _public_extracted(ext),
        "dedup_action": plan["action"],
        "payment_state": plan["payment_state"],
        "record_payment": bool(record_payment),
        "suggested_ledger_events": plan["events"],
        "record_payment_available": ext["status"] not in ("cancelled", "planned") and has_settle_amt,
        "impacted_entities": plan["impacted"],
        "changed_fields": plan["changed"],
        "conflicts": plan["conflicts"],
        "warnings": plan["warnings"],
        "pending_recovery": bool(pending),
        "sanitized_preview": _sanitized_preview(ext, plan["action"], plan["payment_state"], plan["changed"], plan["conflicts"], source["secret_count"]),
    }
    return _redact_obj(result, source["_secrets"])


def apply_booking_import(
    trip_path: str | Path,
    *,
    file_path: str | Path | None = None,
    gmail_payload_path: str | Path | None = None,
    expected_base_revision: int | None = None,
    expected_trip_sha256: str | None = None,
    expected_source_sha256: str | None = None,
    record_payment: bool = False,
    allow_cache: bool = False,
) -> dict[str, Any]:
    """``--apply``: unified crash-safe commit of one voucher into trip.json + index + ledger.

    Executes inside a single OS-level ``trip_write_lock`` and ``private/.ops/<op_id>.json``
    transaction: ``pending`` -> ``trip.json`` -> ``private/vouchers_index.json`` ->
    ``private/ledger.json`` (via ``ledger.apply_merge_ledger(..., _already_locked=True)``) ->
    ``committed``. Any pending ops left by an earlier crash are recovered first.
    """
    trip_file = _guard_trip(trip_path, allow_cache)
    trip_dir = trip_file.parent
    source = _load_source(trip_dir, file_path, gmail_payload_path, allow_cache)
    secrets = source["_secrets"]

    if expected_source_sha256 is not None and str(expected_source_sha256).strip().lower() != source["source_sha256"]:
        raise BaselineConflictError("确认单源文件摘要已变化（预览后文件被替换或修改），请重新执行 --dry-run 预览。")

    with trip_write_lock(trip_dir):
        data, raw = _read_trip(trip_file)
        cur_sha = _sha256_bytes(data)
        cur_rev = _data_revision(raw)

        # Pre-check caller baseline against any matching pending op before rolling it forward
        for op in _pending_ops(trip_dir, allow_cache=allow_cache):
            if op.get("source_key") == source["source_key"] and op.get("result_trip_sha256") == cur_sha:
                if expected_trip_sha256 is not None and str(expected_trip_sha256).strip().lower() not in (op.get("base_trip_sha256"), cur_sha):
                    raise BaselineConflictError("预览基线与待恢复事务不一致，请重新执行 --dry-run 预览。")
                if expected_base_revision is not None and expected_base_revision not in (op.get("base_data_revision"), cur_rev):
                    raise BaselineConflictError("预览基线 data_revision 与待恢复事务不一致，请重新执行 --dry-run 预览。")

        recovered = recover_pending_booking_ops(trip_dir, trip_path=trip_file, allow_cache=allow_cache, _already_locked=True)
        recovered_ids = [r["operation_id"] for r in recovered if r.get("action") == "rolled_forward"]
        for r in recovered:
            if (
                r.get("action") == "rolled_forward"
                and r.get("source_key") == source["source_key"]
                and (bool(r.get("record_payment")) == bool(record_payment) or not record_payment)
            ):
                return _redact_obj(_result_from_op(r["op"], replayed=True, recovered_ops=recovered_ids), secrets)

        # --- baseline validation ------------------------------------------------------------
        data, raw = _read_trip(trip_file)
        cur_sha = _sha256_bytes(data)
        cur_rev = _data_revision(raw)
        if expected_base_revision is not None and expected_base_revision != cur_rev:
            raise BaselineConflictError("trip.json 的 data_revision 已变化（预览后被修改），请重新执行 --dry-run 预览。")
        if expected_trip_sha256 is not None and str(expected_trip_sha256).strip().lower() != cur_sha:
            raise BaselineConflictError("trip.json 内容摘要已变化（预览后被手动修改），请重新执行 --dry-run 预览。")

        index = load_vouchers_index(trip_dir, allow_cache=allow_cache)
        plan = _plan(raw, index, source, record_payment=record_payment)
        plan["extracted_status"] = source["extracted"]["status"]
        op_id = _operation_id(source, cur_sha, record_payment=record_payment)
        base_cur = _base_currency(raw)

        # Already imported source: skip transaction unless new settlement ledger events are being added
        if plan["action"] == "noop" and source["source_key"] in index["sources"]:
            prev_ev_ids = set(index["sources"][source["source_key"]].get("ledger_event_ids") or [])
            new_events = [ev for ev in plan["events"] if ev["event_id"] not in prev_ev_ids]
            if not new_events:
                led_res = _commit_ledger(
                    trip_dir,
                    plan["events"],
                    base_currency=base_cur,
                    payment_state=plan["payment_state"],
                    op_id=op_id,
                    allow_cache=allow_cache,
                )
                return _redact_obj({
                    "ok": True,
                    "operation_id": op_id,
                    "applied_action": "noop",
                    "data_revision": cur_rev,
                    "updated_entity_ids": [],
                    "impacted_entities": {},
                    "payment_state": plan["payment_state"],
                    "suggested_ledger_events": plan["events"],
                    "ledger": led_res,
                    "booking_key": plan["booking_key"],
                    "replayed": False,
                    "trip_changed": False,
                    "warnings": plan["warnings"],
                    "recovered_ops": recovered_ids,
                }, secrets)

        # Phase 0: preflight ledger before touching trip.json
        _precheck_ledger(trip_dir, plan["events"], base_currency=base_cur)

        new_raw = json.loads(json.dumps(raw, ensure_ascii=False))
        updated_ids: list[str] = []
        if plan["trip_changed"]:
            _apply_entity(new_raw, plan["entity_type"], plan["entity"])
            new_raw["data_revision"] = (cur_rev or 0) + 1
            updated_ids.append(plan["entity_id"])
        new_raw = _redact_obj(new_raw, {s for s in secrets if s not in data.decode("utf-8-sig", errors="ignore")})
        new_data = (json.dumps(new_raw, ensure_ascii=False, indent=2) + "\n").encode("utf-8") if plan["trip_changed"] else data
        result_sha = _sha256_bytes(new_data)
        op = {
            "schema": OP_SCHEMA,
            "operation_id": op_id,
            "status": "pending",
            "source_key": source["source_key"],
            "source_sha256": source["source_sha256"],
            "booking_key": plan["booking_key"],
            "applied_action": plan["action"],
            "record_payment": bool(record_payment),
            "base_currency": base_cur,
            "trip_changed": plan["trip_changed"],
            "base_trip_sha256": cur_sha,
            "base_data_revision": cur_rev,
            "result_trip_sha256": result_sha,
            "result_data_revision": _data_revision(new_raw),
            "updated_entity_ids": updated_ids,
            "impacted_entities": plan["impacted"],
            "payment_state": plan["payment_state"],
            "suggested_ledger_events": plan["events"],
            "warnings": plan["warnings"],
            "index_patch": _index_patch(plan, source, index, op_id),
            "created_at": _now_iso(),
        }
        op = _redact_obj(op, secrets)
        _write_op(trip_dir, op, allow_cache)  # phase 1: intent
        if plan["trip_changed"]:
            _atomic_write_bytes(trip_file, new_data)  # phase 2a: public schedule fields
        _commit_index(trip_dir, op["index_patch"], allow_cache)  # phase 2b: private dedup index
        led_res = _commit_ledger(
            trip_dir,
            op["suggested_ledger_events"],
            base_currency=base_cur,
            payment_state=plan["payment_state"],
            op_id=op_id,
            allow_cache=allow_cache,
        )  # phase 2c: private personal ledger (single lock!)
        op["ledger"] = led_res
        op["status"] = "committed"
        op["committed_at"] = _now_iso()
        _write_op(trip_dir, op, allow_cache)  # phase 3: commit marker
        return _redact_obj(_result_from_op(op, replayed=False, recovered_ops=recovered_ids), secrets)
